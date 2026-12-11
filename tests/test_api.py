"""The ClaimSense API (what the UI calls): auth, assess, refusal, dossier, dev helpers.

Runs the API on a test port in a thread over the fixture backend and the mock brain.
"""
from __future__ import annotations

import threading
import time

import pytest
import requests
import uvicorn

from claimsense.access import dev_tokens
from claimsense.api.server import create_app

PORT = 18000
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture(scope="module")
def api(monkeypatch_module):
    s = _settings()
    monkeypatch_module.setattr("claimsense.app.SETTINGS", s)
    monkeypatch_module.setattr("claimsense.api.server.SETTINGS", s)
    app = create_app(brain="mock", dev_endpoints=True, persist=False)
    s = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="error"))
    threading.Thread(target=s.run, daemon=True).start()
    for _ in range(50):
        try:
            if requests.get(BASE + "/health", timeout=0.5).ok:
                break
        except requests.RequestException:
            time.sleep(0.1)
    yield app
    s.should_exit = True


@pytest.fixture(scope="module")
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


def _settings():
    """Fixture backend, nothing persisted, regardless of the developer's .env."""
    from dataclasses import replace
    from claimsense.config import SETTINGS
    return replace(SETTINGS, backend="fixture")


def _auth(user: str) -> dict:
    tok = requests.post(BASE + "/dev/token", json={"user": user}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_health_and_page(api):
    h = requests.get(BASE + "/health").json()
    assert h["status"] == "ok" and h["brain"] == "mock" and h["backend"] == "fixture"
    assert "ClaimSense" in requests.get(BASE + "/").text


def test_assess_requires_bearer(api):
    r = requests.post(BASE + "/v1/claims/CLM-2024-1873/assess", json={})
    assert r.status_code == 401 and r.json()["code"] == "unauthenticated"
    bad = dev_tokens.mint("carol", ["adjuster"]) + "x"
    r = requests.post(BASE + "/v1/claims/CLM-2024-1873/assess", json={}, headers={"Authorization": "Bearer " + bad})
    assert r.status_code == 401


def test_assess_own_claim(api):
    r = requests.post(BASE + "/v1/claims/CLM-2024-1873/assess", json={}, headers=_auth("carol"))
    b = r.json()
    assert r.status_code == 200 and b["access"] == "granted"
    assert b["outcome"] in {"APPROVE", "ROUTE", "FLAG", "DENY"}
    assert b["status"] == "PENDING_ADJUSTER_CONFIRMATION"
    assert r.headers["X-Request-Id"] == b["request_id"]
    audit = requests.get(BASE + "/dev/audit", params={"request_id": b["request_id"]}).json()
    assert {a["decision"] for a in audit} == {"granted"} and any(a["action"] == "assess_claim" for a in audit)


def test_assess_other_adjusters_claim_is_403_and_audited(api):
    r = requests.post(BASE + "/v1/claims/CLM-2024-1873/assess", json={}, headers=_auth("alice"))
    b = r.json()
    assert r.status_code == 403 and b["access"] == "denied" and b["outcome"] is None and b["fields"] == {}
    audit = requests.get(BASE + "/dev/audit", params={"request_id": b["request_id"]}).json()
    assert audit and {a["decision"] for a in audit} == {"denied"}


def test_request_id_is_echoed(api):
    h = {**_auth("carol"), "X-Request-Id": "req-test-echo"}
    r = requests.get(BASE + "/v1/claims/CLM-2024-1873/dossier", headers=h)
    assert r.status_code == 200 and r.headers["X-Request-Id"] == "req-test-echo"
    assert "deterministic" in r.json() and "document_texts" not in r.json()


def test_dossier_refused_for_other_adjuster(api):
    r = requests.get(BASE + "/v1/claims/CLM-2024-1873/dossier", headers=_auth("alice"))
    assert r.status_code == 403 and r.json()["code"] == "forbidden"


def test_extra_body_fields_rejected(api):
    r = requests.post(BASE + "/v1/claims/CLM-2024-1873/assess", json={"outcome": "APPROVE"}, headers=_auth("carol"))
    assert r.status_code == 422


def test_dev_endpoints_off():
    app = create_app(brain="mock", dev_endpoints=False, persist=False)
    paths = {getattr(r, "path", "") for r in app.routes}
    assert not any(p.startswith("/dev") for p in paths) and "/v1/claims/{claim_id}/assess" in paths


def test_swagger_declares_bearer_and_request_id(api):
    s = requests.get(BASE + "/openapi.json").json()
    assert s["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"
    op = s["paths"]["/v1/claims/{claim_id}/assess"]["post"]
    assert op["security"] == [{"bearerAuth": []}]
    assert any(p["name"] == "X-Request-Id" for p in op["parameters"])
    assert "security" not in s["paths"]["/health"]["get"]


def test_mock_swagger_declares_bearer_and_request_id():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from mock_systems import claims_api
    s = claims_api.app.openapi()
    assert "bearerAuth" in s["components"]["securitySchemes"]
    op = s["paths"]["/claims/{claim_id}/recommendations"]["get"]
    rid = next(p for p in op["parameters"] if p["name"] == "X-Request-Id")
    assert rid["required"] and rid["schema"]["default"] == "req-swagger"
