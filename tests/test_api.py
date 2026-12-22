"""The ClaimSense API (what the UI calls): auth, assess, refusal, dossier, dev helpers.

Runs the API on a test port in a thread over the fixture backend and the mock brain.

Where this comes from: architecture.md flow 1 (bearer token -> caller) and "Box by box" (API and
adjuster console); success-criteria.md guardrail 1; contracts.md R9-R12 (decisions); CHARTER.md
section 8, M4 exit gate "every call audited"; success-criteria.md criterion 3 (confirm / override
record with user and timestamp).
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
    """Start the ClaimSense API once per module on a test port (fixture backend, mock brain, dev endpoints on)."""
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
    """A module-scoped monkeypatch (pytest's built-in one is per test)."""
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


def _settings():
    """Fixture backend, nothing persisted, regardless of the developer's .env."""
    from dataclasses import replace
    from claimsense.config import SETTINGS
    return replace(SETTINGS, backend="fixture")


def _auth(user: str) -> dict:
    """A Bearer header for `user`, minted by the dev token endpoint."""
    tok = requests.post(BASE + "/dev/token", json={"user": user}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_health_and_page(api):
    """Health reports brain and backend; the adjuster console page is served."""
    h = requests.get(BASE + "/health").json()
    assert h["status"] == "ok" and h["brain"] == "mock" and h["backend"] == "fixture"
    assert "ClaimSense" in requests.get(BASE + "/").text


def test_assess_requires_bearer(api):
    """No token or a tampered token -> 401. architecture.md flow 1; DECISIONS.md 2026-12-03."""
    r = requests.post(BASE + "/v1/claims/CLM-2024-1873/assess", json={})
    assert r.status_code == 401 and r.json()["code"] == "unauthenticated"
    bad = dev_tokens.mint("carol", ["adjuster"]) + "x"
    r = requests.post(BASE + "/v1/claims/CLM-2024-1873/assess", json={}, headers={"Authorization": "Bearer " + bad})
    assert r.status_code == 401


def test_assess_own_claim(api):
    """An adjuster's own claim returns a recommendation pending confirmation, and every step is audited under the request ID. CHARTER.md section 8, M4 'every call audited'."""
    r = requests.post(BASE + "/v1/claims/CLM-2024-1873/assess", json={}, headers=_auth("carol"))
    b = r.json()
    assert r.status_code == 200 and b["access"] == "granted"
    assert b["outcome"] in {"APPROVE", "ROUTE", "FLAG", "DENY"}
    assert b["status"] == "PENDING_ADJUSTER_CONFIRMATION"
    assert r.headers["X-Request-Id"] == b["request_id"]
    audit = requests.get(BASE + "/dev/audit", params={"request_id": b["request_id"]}).json()
    assert {a["decision"] for a in audit} == {"granted"} and any(a["action"] == "assess_claim" for a in audit)


def test_assess_other_adjusters_claim_is_403_and_audited(api):
    """Guardrail 1 over the API: 403, no outcome, no fields, and the refusal audited."""
    r = requests.post(BASE + "/v1/claims/CLM-2024-1873/assess", json={}, headers=_auth("alice"))
    b = r.json()
    assert r.status_code == 403 and b["access"] == "denied" and b["outcome"] is None and b["fields"] == {}
    audit = requests.get(BASE + "/dev/audit", params={"request_id": b["request_id"]}).json()
    assert audit and {a["decision"] for a in audit} == {"denied"}


def test_request_id_is_echoed(api):
    """A caller's X-Request-Id is kept end to end (audit correlation); the dossier view hides raw document text."""
    h = {**_auth("carol"), "X-Request-Id": "req-test-echo"}
    r = requests.get(BASE + "/v1/claims/CLM-2024-1873/dossier", headers=h)
    assert r.status_code == 200 and r.headers["X-Request-Id"] == "req-test-echo"
    assert "deterministic" in r.json() and "document_texts" not in r.json()


def test_dossier_refused_for_other_adjuster(api):
    """The dossier route enforces entitlement too. Guardrail 1."""
    r = requests.get(BASE + "/v1/claims/CLM-2024-1873/dossier", headers=_auth("alice"))
    assert r.status_code == 403 and r.json()["code"] == "forbidden"


def test_extra_body_fields_rejected(api):
    """A caller can't smuggle an outcome into the request body (422)."""
    r = requests.post(BASE + "/v1/claims/CLM-2024-1873/assess", json={"outcome": "APPROVE"}, headers=_auth("carol"))
    assert r.status_code == 422


def test_dev_endpoints_off():
    """With dev endpoints off, no /dev route exists. BUILD.md 'What is a placeholder until M4'."""
    app = create_app(brain="mock", dev_endpoints=False, persist=False)
    paths = {getattr(r, "path", "") for r in app.routes}
    assert not any(p.startswith("/dev") for p in paths) and "/v1/claims/{claim_id}/assess" in paths


def test_swagger_declares_bearer_and_request_id(api):
    """The OpenAPI document declares bearer auth and X-Request-Id; /health stays public."""
    s = requests.get(BASE + "/openapi.json").json()
    assert s["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"
    op = s["paths"]["/v1/claims/{claim_id}/assess"]["post"]
    assert op["security"] == [{"bearerAuth": []}]
    assert any(p["name"] == "X-Request-Id" for p in op["parameters"])
    assert "security" not in s["paths"]["/health"]["get"]


def test_mock_swagger_declares_bearer_and_request_id():
    """The mock claims API documents the same auth and request ID as contracts.md."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from mock_systems import claims_api
    s = claims_api.app.openapi()
    assert "bearerAuth" in s["components"]["securitySchemes"]
    op = s["paths"]["/claims/{claim_id}/recommendations"]["get"]
    rid = next(p for p in op["parameters"] if p["name"] == "X-Request-Id")
    assert rid["required"] and rid["schema"]["default"] == "req-swagger"


# ------------------------------------------------------------------ adjuster console routes
def test_worklist_defaults_to_mine(api):
    """Worklist route: own claims by default; all=true only for elevated roles; no token -> 401. Guardrail 1."""
    r = requests.get(BASE + "/v1/claims", headers=_auth("bob"))
    assert r.status_code == 200 and {i["assigned_adjuster"] for i in r.json()} == {"bob"}
    assert requests.get(BASE + "/v1/claims", params={"all": "true"}, headers=_auth("bob")).status_code == 403
    assert len(requests.get(BASE + "/v1/claims", params={"all": "true"}, headers=_auth("cm_rivera")).json()) == 20
    assert requests.get(BASE + "/v1/claims").status_code == 401


def test_claim_detail_and_refusal(api):
    """Claim detail for the owner (no holder names), 403 for others, siu can view but not decide (R9)."""
    r = requests.get(BASE + "/v1/claims/CLM-2024-1873", headers=_auth("carol"))
    b = r.json()
    assert r.status_code == 200 and b["claim"]["claim_id"] == "CLM-2024-1873" and b["can_decide"]
    assert "holder_first" not in b["policy"] and b["documents"]
    r = requests.get(BASE + "/v1/claims/CLM-2024-1873", headers=_auth("alice"))
    assert r.status_code == 403 and set(r.json()) == {"code", "message", "request_id"}
    assert requests.get(BASE + "/v1/claims/CLM-2024-1873", headers=_auth("siu_okafor")).json()["can_decide"] is False


def test_assess_then_decide(api):
    """Full console flow: R9 refusal, R11 validation, confirm (201), replay (200), second decision 409 (R10), refused attempt audited (R12). Criterion 3."""
    a = requests.post(BASE + "/v1/claims/CLM-2024-2676/assess", json={}, headers=_auth("bob")).json()
    rid = a["recommendation"]["recommendation_id"]
    url = f"{BASE}/v1/claims/CLM-2024-2676/recommendations/{rid}/decision"
    other = "ROUTE" if a["outcome"] != "ROUTE" else "FLAG"
    assert requests.post(url, json={"decision": "CONFIRMED"}, headers=_auth("alice")).status_code == 403    # R9
    r = requests.post(url, json={"decision": "OVERRIDDEN", "final_outcome": other, "reason": "short"},
                      headers=_auth("bob"))
    assert r.status_code == 422 and r.json()["code"] == "validation_error"                                # R11
    r = requests.post(url, json={"decision": "CONFIRMED"}, headers=_auth("bob"))
    assert r.status_code == 201 and r.json()["created"]
    assert requests.post(url, json={"decision": "CONFIRMED"}, headers=_auth("bob")).status_code == 200      # replay
    r = requests.post(url, json={"decision": "OVERRIDDEN", "final_outcome": other,
                                 "reason": "Changed my mind after the call."}, headers=_auth("bob"))
    assert r.status_code == 409                                                                           # R10
    d = requests.get(BASE + "/v1/claims/CLM-2024-2676", headers=_auth("bob")).json()
    assert d["recommendation_status"] == "CONFIRMED" and d["recommendations"][-1]["decision"]["decided_by"] == "bob"
    audit = requests.get(BASE + "/dev/audit", params={"request_id": r.headers["X-Request-Id"]}).json()
    assert any(x["action"] == "write_decision" and x["decision"] == "denied" for x in audit)


def test_dev_audit_by_claim(api):
    """Every read of a claim is in the audit with its request ID. CHARTER.md section 8, M4 'every call audited'."""
    r = requests.get(BASE + "/v1/claims/CLM-2024-2603", headers=_auth("carol"))
    rows = requests.get(BASE + "/dev/audit", params={"claim_id": "CLM-2024-2603"}).json()
    assert any(x["request_id"] == r.headers["X-Request-Id"] and x["action"] == "read_policy" for x in rows)
    assert all(x["request_id"] != "" for x in rows)
