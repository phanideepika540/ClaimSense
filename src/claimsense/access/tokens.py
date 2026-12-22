"""The one token verifier: dev HS256 tokens or Amazon Cognito access tokens, chosen by CLAIMSENSE_AUTH.

Every service that accepts a user token calls `verify_token`: the ClaimSense API's auth gate and the boundary
service's (both through identity.caller_from_bearer) and the mock client systems' gatekeeper. Switching to
Cognito is therefore one setting, and all three switch together.

Cognito mode accepts only an ACCESS token from our user pool and our app client:
  * signature: RS256 only, with the pool's public key (JWKS, fetched once and cached; the token's `kid` picks the
    key). Only RS256 is allowed, so an HS256 token "signed" with the public key (alg confusion) and alg=none fail.
  * iss == https://cognito-idp.<region>.amazonaws.com/<user pool id>; exp / iat present and valid
  * token_use == "access" (an ID token is refused); client_id == our app client
  * user = the `username` claim (it matches assigned_adjuster: alice, carol, ...); roles = `cognito:groups`,
    keeping only adjuster / claims_manager / siu

Both modes return the same shape, {"sub": user, "roles": [...]}, so nothing downstream knows which ran.

Source: DECISIONS.md 2026-12-03 ("Cognito issues user JWTs") and 2026-12-22 "Cognito access tokens, not ID
tokens"; architecture.md flows 1-3; contracts.md "Caller identity"; CHARTER.md section 8, M4 "Integration and
access control".
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import jwt

from ..config import SETTINGS
from . import dev_tokens

KNOWN_ROLES = ("adjuster", "claims_manager", "siu")


@dataclass(frozen=True)
class CognitoConfig:
    """Which user pool and app client a token must come from."""
    region: str
    user_pool_id: str
    client_id: str

    @property
    def issuer(self) -> str:
        """The pool's issuer URL, the `iss` every token from it carries."""
        return f"https://cognito-idp.{self.region}.amazonaws.com/{self.user_pool_id}"

    @property
    def jwks_url(self) -> str:
        """Where the pool publishes its public signing keys."""
        return self.issuer + "/.well-known/jwks.json"


class CognitoVerifier:
    """Verifies Cognito access tokens. `jwk_client` is injectable so tests can serve their own keys."""

    def __init__(self, cfg: CognitoConfig, jwk_client=None):
        if not (cfg.user_pool_id and cfg.client_id):
            raise ValueError("CLAIMSENSE_AUTH=cognito needs COGNITO_USER_POOL_ID and COGNITO_CLIENT_ID")
        self.cfg = cfg
        self.jwks = jwk_client or jwt.PyJWKClient(cfg.jwks_url, cache_keys=True, lifespan=3600)

    def verify(self, token: str) -> dict:
        """Check the token and return {"sub", "roles"}. Raises jwt.PyJWTError on any failure (-> 401)."""
        key = self.jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=self.cfg.issuer,
                            options={"require": ["exp", "iat", "iss", "token_use", "client_id", "username"],
                                     "verify_aud": False})     # access tokens carry client_id, not aud
        if claims["token_use"] != "access":
            raise jwt.InvalidTokenError("not an access token")
        if claims["client_id"] != self.cfg.client_id:
            raise jwt.InvalidTokenError("token is for another app client")
        roles = [g for g in claims.get("cognito:groups", []) if g in KNOWN_ROLES]
        return {"sub": claims["username"], "roles": roles}


@lru_cache(maxsize=1)
def _cognito() -> CognitoVerifier:
    """The process's Cognito verifier (one JWKS cache per process)."""
    return CognitoVerifier(CognitoConfig(SETTINGS.cognito_region, SETTINGS.cognito_user_pool_id,
                                         SETTINGS.cognito_client_id))


def _dev(token: str) -> dict:
    """The dev HS256 token, same output shape."""
    c = dev_tokens.verify(token)
    return {"sub": c["sub"], "roles": list(c.get("roles", []))}


def _active():
    """The verifier for the configured mode (tests replace this)."""
    return _cognito().verify if SETTINGS.auth == "cognito" else _dev


def ensure_configured() -> None:
    """Fail at startup, not on the first request, if the auth mode is unknown or Cognito settings are missing."""
    if SETTINGS.auth not in ("dev", "cognito"):
        raise ValueError(f"CLAIMSENSE_AUTH must be dev or cognito, not {SETTINGS.auth!r}")
    if SETTINGS.auth == "cognito":
        _cognito()


def verify_token(token: str) -> dict:
    """Verify a bearer token in the configured mode and return {"sub": user, "roles": [...]}.
    Raises jwt.PyJWTError (callers answer 401)."""
    return _active()(token)
