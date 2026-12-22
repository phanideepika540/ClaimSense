"""Token on every route: walk EVERY route of the ClaimSense API, the boundary service and the three mock client
systems and prove that a missing or bad token gets 401, before anything else happens.

The routes are read from the apps themselves (app.routes), so a route added later is covered automatically.
A route that is neither under the auth gate nor on the public list fails `test_every_route_is_gated_or_public`
until someone consciously adds it to PUBLIC.

Where this comes from: CHARTER.md section 8, M4 "Integration and access control" (token on every route);
architecture.md flow 2 ("Auth middleware on every route; missing or bad token -> 401") and flow 3 (the client
systems re-check the token); contracts.md "Caller identity" and "Errors on every endpoint" (ErrorBody);
success-criteria.md guardrail 1 (no claim data to anyone not entitled, here: not even authenticated).
"""
from __future__ import annotations

import re
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import jwt
import pytest
import requests
import uvicorn
from fastapi.routing import APIRoute

from claimsense.access import dev_tokens
from claimsense.api.server import create_app
from claimsense.boundary_service.server import create_app as create_boundary_app

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mock_systems import claims_api, documents_api, policy_api  # noqa: E402

API_PORT = 18020
BOUNDARY_PORT = 18220
MOCK_PORTS = {"claims": 18121, "policy": 18122, "documents": 18123}
MOCK_APPS = {"claims": claims_api.app, "policy": policy_api.app, "documents": documents_api.app}
# Routes that are deliberately public. /dev/* exists only when CLAIMSENSE_DEV_ENDPOINTS=true (off in M4 AWS).
PUBLIC = {"/health", "/", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json",
          "/auth/config"}                    # how the console signs in: public identifiers only, no secret
PATH_VALUES = {"claim_id": "CLM-2024-1873", "recommendation_id": "REC-AAAAAAAAAAAAAAAAAAAA",
               "document_id": "DOC-00003", "policy_id": "POL-TXA-88113"}
# A body that would fail validation: proves 401 is decided before the body is even parsed (no 422 that
# describes the request schema to an anonymous caller).
INVALID_BODY = {"outcome": "APPROVE", "decision": "nope"}


def _claims(**over) -> dict:
    """Valid dev-token claims for carol (the adjuster on CLM-2024-1873), with `over` applied."""
    now = int(time.time())
    return {"sub": "carol", "roles": ["adjuster"], "iss": dev_tokens.ISSUER, "aud": dev_tokens.AUDIENCE,
            "iat": now, "exp": now + 3600, **over}


def _bad_credentials() -> dict[str, dict]:
    """Every way a caller can fail authentication, as request headers."""
    good = dev_tokens.mint("carol", ["adjuster"])
    secret = dev_tokens.DEV_JWT_SECRET
    tok = {
        "no_header": None,
        "basic_scheme": "Basic Y2Fyb2w6cGFzc3dvcmQ=",
        "empty_bearer": "Bearer ",
        "not_a_jwt": "Bearer not-a-jwt",
        "tampered_signature": "Bearer " + good[:-2] + ("AA" if not good.endswith("AA") else "BB"),
        "wrong_secret": "Bearer " + jwt.encode(_claims(roles=["claims_manager"]), "attacker-chosen-secret-at-least-32-bytes", algorithm="HS256"),
        "alg_none": "Bearer " + jwt.encode(_claims(roles=["claims_manager"]), None, algorithm="none"),
        "expired": "Bearer " + jwt.encode(_claims(iat=int(time.time()) - 7200, exp=int(time.time()) - 60),
                                          secret, algorithm="HS256"),
        "wrong_audience": "Bearer " + jwt.encode(_claims(aud="some-other-app"), secret, algorithm="HS256"),
        "wrong_issuer": "Bearer " + jwt.encode(_claims(iss="evil-idp"), secret, algorithm="HS256"),
    }
    return {k: ({} if v is None else {"Authorization": v}) for k, v in tok.items()}


BAD = _bad_credentials()


def _url_path(path: str) -> str:
    """Fill a route template like /v1/claims/{claim_id} with realistic IDs."""
    return re.sub(r"\{(\w+)\}", lambda m: PATH_VALUES.get(m.group(1), "x"), path)


def _routes(app) -> list[tuple[str, str]]:
    """(method, path template) for every real route of an app (HEAD/OPTIONS excluded)."""
    return sorted((m, r.path) for r in app.routes if isinstance(r, APIRoute) for m in r.methods - {"HEAD", "OPTIONS"})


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
def api_app():
    """The ClaimSense API over the fixture backend and mock brain, dev routes on (the widest surface)."""
    from claimsense import app as app_mod
    from claimsense.api import server
    from claimsense.config import SETTINGS
    mp = pytest.MonkeyPatch()
    s = replace(SETTINGS, backend="fixture")
    mp.setattr(app_mod, "SETTINGS", s)
    mp.setattr(server, "SETTINGS", s)
    app = create_app(brain="mock", dev_endpoints=True, persist=False)
    srv = _serve(app, API_PORT)
    yield app
    srv.should_exit = True
    mp.undo()


@pytest.fixture(scope="module")
def mocks():
    """The three mock client systems on test ports."""
    srvs = [_serve(MOCK_APPS[n], p) for n, p in MOCK_PORTS.items()]
    yield
    for s in srvs:
        s.should_exit = True


@pytest.fixture(scope="module")
def boundary_app():
    """The boundary service over fixture client systems with its own audit sink, dev routes on."""
    from claimsense.access.audit import AuditSink
    from claimsense.access.boundary import DataAccessBoundary
    from claimsense.integrations import FixtureClientSystems, load_fixture_universe
    core = DataAccessBoundary(FixtureClientSystems.for_case({"fixtures": None, "request": {}}, load_fixture_universe()),
                              AuditSink(), linked_summary_allowed=True)
    app = create_boundary_app(boundary=core, dev_endpoints=True)
    srv = _serve(app, BOUNDARY_PORT)
    yield app
    srv.should_exit = True


def _boundary_routes(dev: bool):
    """Routes of the boundary service (built over an empty fixture backend: only the route table is read)."""
    from claimsense.access.audit import AuditSink
    from claimsense.access.boundary import DataAccessBoundary
    return _routes(create_boundary_app(boundary=DataAccessBoundary(None, AuditSink()), dev_endpoints=dev))


API_ROUTES = _routes(create_app(brain="mock", dev_endpoints=True, persist=False))
GATED_API_ROUTES = [r for r in API_ROUTES if r[1].startswith("/v1/")]
BOUNDARY_ROUTES = _boundary_routes(dev=True)
GATED_BOUNDARY_ROUTES = [r for r in BOUNDARY_ROUTES if r[1].startswith("/v1/")]
MOCK_ROUTES = [(n, m, p) for n, a in MOCK_APPS.items() for m, p in _routes(a) if p not in PUBLIC]


def test_every_route_is_gated_or_public():
    """Inventory: every API and boundary-service route is under /v1 (gated), on the PUBLIC list, or a /dev helper.
    A new route that is none of these fails here until it is consciously classified."""
    unclassified = [r for r in API_ROUTES + BOUNDARY_ROUTES
                    if not (r[1].startswith("/v1/") or r[1] in PUBLIC or r[1].startswith("/dev/"))]
    assert not unclassified, f"classify these routes (gate them under /v1 or add to PUBLIC): {unclassified}"
    assert len(GATED_API_ROUTES) >= 5 and len(GATED_BOUNDARY_ROUTES) >= 14 and len(MOCK_ROUTES) >= 9


def test_dev_routes_absent_when_dev_off():
    """With dev endpoints off (M4 on AWS) the only public routes are health, the page and the docs, on the API
    and on the boundary service."""
    routes = _routes(create_app(brain="mock", dev_endpoints=False, persist=False)) + _boundary_routes(dev=False)
    assert all(p.startswith("/v1/") or p in PUBLIC for _, p in routes)


@pytest.mark.parametrize("cred", list(BAD))
@pytest.mark.parametrize("method,path", GATED_API_ROUTES, ids=[f"{m} {p}" for m, p in GATED_API_ROUTES])
def test_api_route_rejects_bad_token(api_app, method, path, cred):
    """Every /v1 route x every bad credential -> 401 ErrorBody, request ID echoed, nothing audited or written,
    and 401 wins over body validation (no 422)."""
    core = api_app.state.core
    audit_before, rows_before = len(core.boundary.audit.records), len(core.boundary.systems.rows)
    headers = {**BAD[cred], "X-Request-Id": f"req-401-{cred}"}
    r = requests.request(method, f"http://127.0.0.1:{API_PORT}{_url_path(path)}", headers=headers,
                         json=INVALID_BODY if method == "POST" else None, timeout=5)
    assert r.status_code == 401, r.text
    body = r.json()
    assert set(body) == {"code", "message", "request_id"} and body["code"] == "unauthenticated"
    assert body["request_id"] == r.headers["X-Request-Id"] == f"req-401-{cred}"
    assert "POL-" not in r.text and "WBA" not in r.text                      # no claim data leaks
    assert len(core.boundary.audit.records) == audit_before                  # no boundary call was made
    assert len(core.boundary.systems.rows) == rows_before                    # nothing written


@pytest.mark.parametrize("method,path", GATED_API_ROUTES, ids=[f"{m} {p}" for m, p in GATED_API_ROUTES])
def test_api_route_accepts_valid_token(api_app, method, path):
    """Control: with carol's valid token the same request gets past the gate (whatever the route then says,
    it is not 401). Proves the walk above really reaches each route."""
    h = {"Authorization": "Bearer " + dev_tokens.mint("carol", ["adjuster"])}
    r = requests.request(method, f"http://127.0.0.1:{API_PORT}{_url_path(path)}", headers=h,
                         json={} if method == "POST" else None, timeout=30)
    assert r.status_code != 401, r.text


@pytest.mark.parametrize("cred", list(BAD))
@pytest.mark.parametrize("method,path", GATED_BOUNDARY_ROUTES, ids=[f"{m} {p}" for m, p in GATED_BOUNDARY_ROUTES])
def test_boundary_route_rejects_bad_token(boundary_app, method, path, cred):
    """The boundary service re-checks the token itself (architecture.md flow 3): every /v1 route x every bad
    credential -> 401 ErrorBody before body validation, nothing audited, nothing written. So nothing on the
    network can reach client data through the boundary without a valid user token."""
    core = boundary_app.state.boundary
    audit_before, rows_before = len(core.audit.records), len(core.systems.rows)
    headers = {**BAD[cred], "X-Request-Id": f"req-401-{cred}"}
    r = requests.request(method, f"http://127.0.0.1:{BOUNDARY_PORT}{_url_path(path)}", headers=headers,
                         json=INVALID_BODY if method == "POST" else None, timeout=5)
    assert r.status_code == 401, r.text
    body = r.json()
    assert set(body) == {"code", "message", "request_id"} and body["code"] == "unauthenticated"
    assert body["request_id"] == r.headers["X-Request-Id"] == f"req-401-{cred}"
    assert "POL-" not in r.text and "WBA" not in r.text
    assert len(core.audit.records) == audit_before and len(core.systems.rows) == rows_before


@pytest.mark.parametrize("method,path", GATED_BOUNDARY_ROUTES, ids=[f"{m} {p}" for m, p in GATED_BOUNDARY_ROUTES])
def test_boundary_route_accepts_valid_token(boundary_app, method, path):
    """Control: carol's valid token gets past the boundary's gate on every route (not 401)."""
    h = {"Authorization": "Bearer " + dev_tokens.mint("carol", ["adjuster"])}
    r = requests.request(method, f"http://127.0.0.1:{BOUNDARY_PORT}{_url_path(path)}", headers=h,
                         json={} if method == "POST" else None, timeout=30)
    assert r.status_code != 401, r.text


@pytest.mark.parametrize("cred", list(BAD))
@pytest.mark.parametrize("system,method,path", MOCK_ROUTES, ids=[f"{s} {m} {p}" for s, m, p in MOCK_ROUTES])
def test_mock_route_rejects_bad_token(mocks, system, method, path, cred):
    """The client systems don't trust ClaimSense: each of their routes rejects a bad token on its own
    (architecture.md flow 3)."""
    headers = {**BAD[cred], "X-Request-Id": f"req-401-{cred}"}
    r = requests.request(method, f"http://127.0.0.1:{MOCK_PORTS[system]}{_url_path(path)}", headers=headers,
                         json=INVALID_BODY if method == "POST" else None, timeout=5)
    assert r.status_code == 401, r.text
    assert r.json()["code"] == "unauthenticated"
