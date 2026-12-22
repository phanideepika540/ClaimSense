"""The HTTP path end to end: ClaimSense -> boundary -> REST -> the three mock client systems.

Starts the three mock apps on test ports in background threads (no external setup needed).

Where this comes from: CHARTER.md section 4 (the three client systems) and section 8, M4
"Integration and access control"; contracts.md (REST contracts, R1-R12, documents API);
integrations.md (how ClaimSense reaches each system); success-criteria.md guardrails 1 and 4.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from pathlib import Path

import pytest
import requests
import uvicorn

from claimsense.access.audit import AuditSink
from claimsense.access.boundary import DataAccessBoundary
from claimsense.access.identity import resolve_caller
from claimsense.agents.mock_brain import MockBrain
from claimsense.integrations import HttpClientSystems
from claimsense.integrations.errors import Forbidden, NotFound, OcrPending, Unauthenticated, UpstreamError
from claimsense.pipeline import AssessRequest, assess

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
PORTS = {"claims": 18101, "policy": 18102, "documents": 18103}


@pytest.fixture(scope="module")
def servers():
    """Start the three mock client systems once per module on test ports."""
    from mock_systems import claims_api, documents_api, policy_api
    apps = {"claims": claims_api.app, "policy": policy_api.app, "documents": documents_api.app}
    srvs = []
    for name, app in apps.items():
        s = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORTS[name], log_level="error"))
        threading.Thread(target=s.run, daemon=True).start()
        srvs.append(s)
    for _ in range(50):
        try:
            if all(requests.get(f"http://127.0.0.1:{p}/health", timeout=0.5).ok for p in PORTS.values()):
                break
        except requests.RequestException:
            time.sleep(0.1)
    yield
    for s in srvs:
        s.should_exit = True


@pytest.fixture
def http_boundary(servers):
    """An access boundary over the real HTTP client (retries without sleeping)."""
    systems = HttpClientSystems(*(f"http://127.0.0.1:{PORTS[n]}" for n in ("claims", "policy", "documents")),
                                sleep=lambda s: None)
    return DataAccessBoundary(systems, AuditSink(), linked_summary_allowed=True)


def test_reads_parse_through_contracts(http_boundary):
    """Over HTTP, records are normalised by the contracts (Yes/No, dates), holder names dropped, linked VIN claims found. data-findings.md F5."""
    carol = resolve_caller("carol")
    claim = http_boundary.read_claim(carol, "CLM-2024-1873")
    assert claim.injuries_reported is False and str(claim.incident_date) == "2024-01-22"   # Yes/No, M/D/YYYY normalised
    policy = http_boundary.read_policy(carol, claim)
    assert "Priya" not in policy.model_dump_json()                                         # holder names dropped
    assert policy.policy_status_untrusted == "Active"
    assert [x.claim_id for x in http_boundary.read_linked_claims(carol, claim)] == ["CLM-2024-2968"]


def test_entitlement_still_enforced_over_http(http_boundary):
    """Guardrail 1 holds on the HTTP path too."""
    with pytest.raises(Forbidden):
        http_boundary.read_claim(resolve_caller("alice"), "CLM-2024-1873")


def test_pending_document_is_409(http_boundary):
    """contracts.md documents API: an OCR-Pending document is 409 ocr_pending. Guardrail 4."""
    with pytest.raises(OcrPending):
        http_boundary.read_document(resolve_caller("carol"), "CLM-2024-1873", "DOC-00007")


def test_unknown_claim_is_404(http_boundary):
    """Unknown claim -> 404 NotFound over HTTP."""
    with pytest.raises(NotFound):
        http_boundary.read_claim(resolve_caller("alice"), "CLM-2099-0001")


def test_bad_token_is_401(servers):
    """The mock systems reject a token that isn't a valid JWT (401)."""
    s = HttpClientSystems(f"http://127.0.0.1:{PORTS['claims']}", "", "", bearer_token="not-a-jwt", request_id="r1")
    with pytest.raises(Unauthenticated):
        s.get_claim("CLM-2024-1800")


def test_reads_retry_then_give_up(http_boundary, monkeypatch):
    """With every call failing, reads retry (contracts.md R7) and then raise UpstreamError instead of hanging."""
    monkeypatch.setenv("MOCK_FAILURE_RATE", "1")
    with pytest.raises(UpstreamError):
        http_boundary.read_claim(resolve_caller("carol"), "CLM-2024-1873")


@pytest.mark.parametrize("user,claim,expected", [
    ("carol", "CLM-2024-1873", "FLAG"), ("alice", "CLM-2024-2092", "FLAG"), ("david", "CLM-2024-2822", "DENY"),
    ("eve", "CLM-2024-1946", "ROUTE"), ("alice", "CLM-2024-1800", "APPROVE")])
def test_pipeline_over_http(http_boundary, user, claim, expected):
    """The four outcomes end to end over HTTP with the mock brain. CHARTER.md section 8, M3 'All 4 outcomes produced'."""
    r = asyncio.run(assess(AssessRequest(claim_id=claim, run_id=f"pytest-{os.getpid()}-{claim}"),
                           resolve_caller(user), http_boundary, MockBrain()))
    assert r.outcome == expected and r.guard["passed"]
    assert r.recommendation and r.recommendation["status"] == "PENDING_ADJUSTER_CONFIRMATION"


def test_write_is_idempotent_over_http(http_boundary):
    """contracts.md R1/R2 on the mock claims API."""
    from claimsense import writer
    from claimsense.guard import GuardResult
    g = GuardResult(passed=True, outcome="APPROVE", secondary_reasons=[], verdict_source="model",
                    reasoning="Covered loss; documents consistent with the narrative.",
                    citations=[{"kind": "clause", "ref": "CLS-COL-001", "quote": "q"}])
    alice, run = resolve_caller("alice"), f"pytest-idem-{time.time_ns()}"
    a1 = writer.write(http_boundary, alice, "CLM-2024-1800", run, g)
    a2 = writer.write(http_boundary, alice, "CLM-2024-1800", run, g)
    assert a1.created and not a2.created and a1.recommendation_id == a2.recommendation_id


def test_stale_supersedes_rejected_over_http(http_boundary):
    """R8 on the mock claims API: 409 conflict 'stale_supersedes' maps to StaleSupersedes; the writer recovers."""
    from claimsense import writer
    from claimsense.guard import GuardResult
    from claimsense.integrations.errors import StaleSupersedes
    g = GuardResult(passed=True, outcome="APPROVE", secondary_reasons=[], verdict_source="model",
                    reasoning="Covered loss; documents consistent with the narrative.",
                    citations=[{"kind": "clause", "ref": "CLS-COL-001", "quote": "q"}])
    alice, stamp = resolve_caller("alice"), time.time_ns()
    a1 = writer.write(http_boundary, alice, "CLM-2024-1800", f"pytest-r8a-{stamp}", g)
    stale = writer.build_write(alice, "CLM-2024-1800", f"pytest-r8b-{stamp}", g, supersedes="REC-NOT-THE-LATEST")
    with pytest.raises(StaleSupersedes):
        http_boundary.write_recommendation(alice, stale)
    a2 = writer.write(http_boundary, alice, "CLM-2024-1800", f"pytest-r8b-{stamp}", g)
    rows = requests.get(f"http://127.0.0.1:{PORTS['claims']}/claims/CLM-2024-1800/recommendations",
                        headers={"Authorization": "Bearer " + alice.token, "X-Request-Id": "t"}).json()
    assert next(r for r in rows if r["recommendation_id"] == a2.recommendation_id)["supersedes"] == a1.recommendation_id


def test_claims_store_survives_restart(http_boundary):
    """The mock claims system reloads its JSONL on startup: rows, replay (R2) and R8's latest are kept."""
    from claimsense import writer
    from claimsense.guard import GuardResult
    from mock_systems import claims_api
    g = GuardResult(passed=True, outcome="APPROVE", secondary_reasons=[], verdict_source="model",
                    reasoning="Covered loss; documents consistent with the narrative.",
                    citations=[{"kind": "clause", "ref": "CLS-COL-001", "quote": "q"}])
    alice, run = resolve_caller("alice"), f"pytest-restart-{time.time_ns()}"
    a1 = writer.write(http_boundary, alice, "CLM-2024-1800", run, g)
    assert str(claims_api.STORE).startswith(os.environ["MOCK_RUNTIME_DIR"])      # not the developer's store
    with claims_api._lock:                                                       # simulate a restart
        before = len(claims_api._rows)
        claims_api._rows.clear(); claims_api._keys.clear()
        assert claims_api._load_store() == before
    again = writer.write(http_boundary, alice, "CLM-2024-1800", run, g)        # replay after restart
    assert not again.created and again.recommendation_id == a1.recommendation_id
    nxt = writer.write(http_boundary, alice, "CLM-2024-1800", run + "-b", g)    # R8 sees the reloaded latest
    rows = [r for r in claims_api._rows if r["claim_id"] == "CLM-2024-1800"]
    assert rows[-1]["recommendation_id"] == nxt.recommendation_id
    assert rows[-1]["supersedes"] == rows[-2]["recommendation_id"]


# ------------------------------------------------------------------ adjuster console over HTTP (R9-R12)
def _http_recommend(http_boundary, user: str, claim_id: str, outcome: str = "FLAG") -> str:
    """Write a recommendation over HTTP and return its ID."""
    from claimsense import writer
    from claimsense.guard import GuardResult
    g = GuardResult(passed=True, outcome=outcome, secondary_reasons=[], verdict_source="model",
                    reasoning="Linked same-VIN loss within 30 days needs review.",
                    citations=[{"kind": "clause", "ref": "CLS-COL-001", "quote": "q"}])
    return writer.write(http_boundary, resolve_caller(user), claim_id, f"pytest-dec-{time.time_ns()}", g).recommendation_id


def test_worklist_scope_over_http(http_boundary):
    """Worklist scope over HTTP. Guardrail 1."""
    bob = resolve_caller("bob")
    assert {i.assigned_adjuster for i in http_boundary.list_claims(bob, "bob")} == {"bob"}
    with pytest.raises(Forbidden):
        http_boundary.list_claims(bob, None)
    assert len(http_boundary.list_claims(resolve_caller("cm_rivera"), None)) == 20


def test_mock_rechecks_worklist_and_r9_against_token(servers):
    """The claims system does not trust the boundary: its own 403s for a direct call with bob's token."""
    bob = resolve_caller("bob")
    h = {"Authorization": "Bearer " + bob.token, "X-Request-Id": "t"}
    base = f"http://127.0.0.1:{PORTS['claims']}"
    assert requests.get(base + "/claims", params={"view": "summary"}, headers=h).status_code == 403
    assert requests.get(base + "/claims", params={"view": "summary", "assigned_adjuster": "alice"},
                        headers=h).status_code == 403
    from claimsense.contracts import DecisionWrite
    rec = "REC-" + "A" * 20
    body = DecisionWrite(idempotency_key=DecisionWrite.make_key("CLM-2024-1800", rec), claim_id="CLM-2024-1800",
                         recommendation_id=rec, recommended_outcome="FLAG", decision="CONFIRMED",
                         final_outcome="FLAG", decided_by="bob").model_dump(mode="json")
    r = requests.post(f"{base}/claims/CLM-2024-1800/recommendations/{rec}/decision", json=body,
                      headers={**h, "Idempotency-Key": body["idempotency_key"]})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"          # alice's claim: R9 at the source


def test_decision_rules_over_http(http_boundary):
    """contracts.md R10-R12 over HTTP, and decisions survive a restart. Criterion 3."""
    from claimsense.decisions import decide
    from claimsense.integrations.errors import Conflict, ValidationFailed
    from mock_systems import claims_api
    bob, claim = resolve_caller("bob"), "CLM-2024-3114"
    old = _http_recommend(http_boundary, "bob", claim)
    rid = _http_recommend(http_boundary, "bob", claim)
    with pytest.raises(Conflict, match="not_latest"):                                    # R10
        decide(http_boundary, bob, claim, old, "CONFIRMED", sleep=lambda s: None)
    with pytest.raises(ValidationFailed):                                                # R11
        decide(http_boundary, bob, claim, rid, "OVERRIDDEN", "ROUTE", "short", sleep=lambda s: None)
    reason = "Third party admitted fault in the police report."
    a1 = decide(http_boundary, bob, claim, rid, "OVERRIDDEN", "ROUTE", reason, sleep=lambda s: None)
    a2 = decide(http_boundary, bob, claim, rid, "OVERRIDDEN", "ROUTE", reason, sleep=lambda s: None)
    assert a1.created and not a2.created and a1.decision_id == a2.decision_id           # R10 replay
    with pytest.raises(Conflict, match="already_decided"):
        decide(http_boundary, bob, claim, rid, "CONFIRMED", sleep=lambda s: None)
    recs, decs = http_boundary.read_recommendation_history(bob, claim)
    assert recs[-1].status == "PENDING_ADJUSTER_CONFIRMATION"                            # R12 row untouched
    assert [d.decision for d in decs] == ["OVERRIDDEN"] and decs[0].decided_by == "bob"
    item = next(i for i in http_boundary.list_claims(bob, "bob") if i.claim_id == claim)
    assert item.recommendation_status == "OVERRIDDEN" and item.latest_outcome == "FLAG"
    with claims_api._lock:                                                               # decisions survive restart
        n = len(claims_api._decisions)
        claims_api._decisions.clear(); claims_api._dkeys.clear()
        assert claims_api._load_decisions() == n
    assert not decide(http_boundary, bob, claim, rid, "OVERRIDDEN", "ROUTE", reason, sleep=lambda s: None).created
