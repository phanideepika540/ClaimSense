"""Cognito access tokens, verified without AWS: a fake user pool with its own RSA keys.

Proves the verifier accepts exactly one kind of token - an RS256 ACCESS token from our pool and our app client -
and maps `username` / `cognito:groups` to the Caller; that every other token is refused (ID token, other client,
other pool, expired, tampered, foreign key, unknown key id, alg=none, HS256 signed with the public key); and that
with CLAIMSENSE_AUTH=cognito the API, its in-process boundary and the mock client systems all take the Cognito
token and refuse the dev token.

Where this comes from: DECISIONS.md 2026-12-03 ("Cognito issues user JWTs") and 2026-12-22 "Cognito access tokens,
not ID tokens"; architecture.md flows 1-3; contracts.md "Caller identity"; success-criteria.md guardrail 1;
CHARTER.md section 8, M4 "Integration and access control" (token on every route).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import jwt
import pytest
import requests
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from claimsense.access import dev_tokens, tokens
from claimsense.access.tokens import CognitoConfig, CognitoVerifier

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

CFG = CognitoConfig("us-east-1", "us-east-1_TESTPOOL", "testclient123")
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
API_PORT, MOCK_PORT = 18050, 18151


class FakeJwks:
    """Stands in for PyJWKClient: serves the pool's public key for kid 'k1' only."""
    class _K:
        def __init__(self, key):
            self.key = key

    def get_signing_key_from_jwt(self, token):
        kid = jwt.get_unverified_header(token).get("kid")
        if kid != "k1":
            raise jwt.PyJWKClientError(f"no key for kid {kid!r}")
        return self._K(KEY.public_key())


VERIFIER = CognitoVerifier(CFG, jwk_client=FakeJwks())


def claims(**over) -> dict:
    """A valid Cognito access token's claims for carol (adjuster), with `over` applied (None removes a claim)."""
    now = int(time.time())
    c = {"sub": "9f1c-uuid-carol", "username": "carol", "cognito:groups": ["adjuster"], "iss": CFG.issuer,
         "client_id": CFG.client_id, "token_use": "access", "scope": "openid", "iat": now, "exp": now + 3600}
    c.update(over)
    return {k: v for k, v in c.items() if v is not None}


def mint(key=KEY, kid="k1", alg="RS256", **over) -> str:
    """Sign a token the way the pool would (or the way an attacker might)."""
    return jwt.encode(claims(**over), key, algorithm=alg, headers={"kid": kid})


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def hs256_with_public_key() -> str:
    """The alg-confusion attack: an HS256 token whose HMAC secret is the pool's PUBLIC key (which anyone has)."""
    pem = KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": "k1"}).encode())
    body = _b64(json.dumps(claims(**{"cognito:groups": ["claims_manager"]})).encode())
    sig = _b64(hmac.new(pem, f"{head}.{body}".encode(), hashlib.sha256).digest())
    return f"{head}.{body}.{sig}"


# ------------------------------------------------------------------ the verifier
def test_valid_access_token_maps_username_and_groups():
    """username -> user, cognito:groups -> roles (unknown groups dropped)."""
    assert VERIFIER.verify(mint()) == {"sub": "carol", "roles": ["adjuster"]}
    assert VERIFIER.verify(mint(**{"cognito:groups": ["siu", "admins"]}))["roles"] == ["siu"]
    assert VERIFIER.verify(mint(**{"cognito:groups": None}))["roles"] == []


def _tampered() -> str:
    head, body, sig = mint().split(".")
    forged = _b64(json.dumps(claims(**{"cognito:groups": ["claims_manager"]})).encode())
    return f"{head}.{forged}.{sig}"


BAD = {
    "expired": lambda: mint(iat=int(time.time()) - 7200, exp=int(time.time()) - 60),
    "id_token": lambda: mint(token_use="id", aud=CFG.client_id),
    "other_app_client": lambda: mint(client_id="someoneelsesclient"),
    "other_user_pool": lambda: mint(iss="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_OTHERPOOL"),
    "no_username": lambda: mint(username=None),
    "tampered_payload": _tampered,
    "signed_by_foreign_key": lambda: mint(key=OTHER_KEY),
    "unknown_key_id": lambda: mint(kid="k9"),
    "alg_none": lambda: jwt.encode(claims(), None, algorithm="none", headers={"kid": "k1"}),
    "hs256_with_public_key": hs256_with_public_key,
    "dev_token": lambda: dev_tokens.mint("carol", ["claims_manager"]),
}


@pytest.mark.parametrize("name", list(BAD))
def test_every_other_token_is_refused(name):
    """Only our pool's RS256 access tokens for our app client pass; each case here raises (-> 401)."""
    with pytest.raises(jwt.PyJWTError):
        VERIFIER.verify(BAD[name]())


def test_missing_settings_fail_at_startup():
    """CLAIMSENSE_AUTH=cognito without a pool or client id is a configuration error, not a silent dev fallback."""
    with pytest.raises(ValueError):
        CognitoVerifier(CognitoConfig("us-east-1", "", ""), jwk_client=FakeJwks())


# ------------------------------------------------------------------ the services in Cognito mode
def _serve(app, port):
    """Run an app on a test port in a daemon thread and wait until /health answers."""
    s = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=s.run, daemon=True).start()
    for _ in range(50):
        try:
            if requests.get(f"http://127.0.0.1:{port}/health", timeout=0.5).ok:
                return s
        except requests.RequestException:
            time.sleep(0.1)
    raise RuntimeError(f"server on {port} did not start")


@pytest.fixture(scope="module")
def cognito_stack():
    """The API (fixture backend, in-process boundary) and the mock claims system, both in Cognito mode with the
    fake pool's verifier."""
    from claimsense import app as app_mod
    from claimsense.api import server
    from claimsense.config import SETTINGS
    from mock_systems import claims_api
    mp = pytest.MonkeyPatch()
    s = replace(SETTINGS, auth="cognito", backend="fixture", boundary_url="", cognito_region=CFG.region,
                cognito_user_pool_id=CFG.user_pool_id, cognito_client_id=CFG.client_id,
                cognito_domain="https://claimsense-test.auth.us-east-1.amazoncognito.com")
    for mod in (app_mod, server, tokens):
        mp.setattr(mod, "SETTINGS", s)
    mp.setattr(tokens, "_active", lambda: VERIFIER.verify)
    tokens._cognito.cache_clear()
    app = server.create_app(brain="mock", dev_endpoints=True, persist=False)
    srvs = [_serve(app, API_PORT), _serve(claims_api.app, MOCK_PORT)]
    yield app
    for x in srvs:
        x.should_exit = True
    mp.undo()
    tokens._cognito.cache_clear()


API = f"http://127.0.0.1:{API_PORT}"


def _get(path, token, base=API):
    return requests.get(base + path, headers={"Authorization": "Bearer " + token, "X-Request-Id": "req-cog"}, timeout=10)


def test_api_entitlement_with_cognito_tokens(cognito_stack):
    """carol's Cognito token opens her claim; alice's is refused (403) and audited; a dev token is 401."""
    assert _get("/v1/claims/CLM-2024-1873", mint()).status_code == 200
    alice = mint(username="alice", sub="uuid-alice")
    assert _get("/v1/claims/CLM-2024-1873", alice).status_code == 403
    assert cognito_stack.state.core.boundary.audit.find(user="alice", resource="CLM-2024-1873", decision="denied")
    assert _get("/v1/claims/CLM-2024-1873", dev_tokens.mint("carol", ["adjuster"])).status_code == 401


def test_groups_become_roles_end_to_end(cognito_stack):
    """A claims_manager group in the token lets that user list every claim (elevated role from cognito:groups)."""
    cm = mint(username="cm_rivera", sub="uuid-cm", **{"cognito:groups": ["claims_manager"]})
    r = _get("/v1/claims?all=true", cm)
    assert r.status_code == 200 and len(r.json()) == 20
    assert _get("/v1/claims?all=true", mint()).status_code == 403            # carol is only an adjuster


def test_console_gets_hosted_login_settings_and_no_dev_tokens(cognito_stack):
    """/auth/config tells the console to use the hosted login; /dev/token and /dev/users don't exist."""
    cfg = requests.get(API + "/auth/config").json()
    assert cfg == {"mode": "cognito", "region": "us-east-1", "domain": "https://claimsense-test.auth.us-east-1.amazoncognito.com",
                   "client_id": CFG.client_id, "scope": "openid"}
    assert requests.post(API + "/dev/token", json={"user": "carol"}).status_code in (404, 405)
    assert requests.get(API + "/dev/users").status_code == 404


def test_client_systems_verify_the_same_cognito_token(cognito_stack):
    """The mock claims system (the end of the forwarded-token chain) accepts carol's Cognito token and refuses
    a dev token, so the user's identity is re-checked at every hop. architecture.md flow 3."""
    base = f"http://127.0.0.1:{MOCK_PORT}"
    assert _get("/claims/CLM-2024-1873", mint(), base).status_code == 200
    assert _get("/claims/CLM-2024-1873", dev_tokens.mint("carol", ["adjuster"]), base).status_code == 401
    assert _get("/claims/CLM-2024-1873", hs256_with_public_key(), base).status_code == 401