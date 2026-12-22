"""The boundary as its own service: RemoteBoundary -> boundary service -> DataAccessBoundary -> client systems.

Proves the split changes the transport and nothing else: the same reads come back, the same refusals are raised
as the same typed errors, every call lands in the ONE audit trail (the boundary service's), the identity comes
from the token and nothing else, and the two-user scenario passes with the API talking to the boundary service.

Where this comes from: DECISIONS.md 2026-12-03 "separate data access boundary service" and 2026-12-21 "One audit
trail, owned by the boundary service"; architecture.md flow 3 (the boundary re-checks the token) and flows 4-5;
contracts.md "Caller identity", "Access check first", "Audit every call", R1-R12; success-criteria.md guardrail 1;
risk-register.md #3; CHARTER.md section 8, M4 exit gate "Two-user test recorded; every call audited".
"""
from __future__ import annotations

import asyncio
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
import requests
import uvicorn

from claimsense import writer
from claimsense.access.audit import AuditSink
from claimsense.access.boundary import DataAccessBoundary
from claimsense.access.identity import Caller, resolve_caller
from claimsense.access.remote_boundary import RemoteBoundary
from claimsense.agents.mock_brain import MockBrain
from claimsense.boundary_service.server import create_app as create_boundary_app
from claimsense.decisions import decide
from claimsense.guard import GuardResult
from claimsense.integrations import FixtureClientSystems
from claimsense.integrations.errors import (Conflict, Forbidden, NotFound, OcrPending, StaleSupersedes,
                                           UpstreamError, ValidationFailed)
from claimsense.pipeline import AssessRequest, assess

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import two_user_test  # noqa: E402

BOUNDARY_PORT, API_PORT = 18200, 18040
URL = f"http://127.0.0.1:{BOUNDARY_PORT}"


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
def service(universe):
    """The boundary service on a test port, over fixture client systems, with its own (the only) audit sink."""
    core = DataAccessBoundary(FixtureClientSystems.for_case({"fixtures": None, "request": {}}, universe),
                              AuditSink(), linked_summary_allowed=True)
    srv = _serve(create_boundary_app(boundary=core, dev_endpoints=True), BOUNDARY_PORT)
    yield core
    srv.should_exit = True


@pytest.fixture
def remote(service):
    """The client the claimsense container uses (retries without sleeping)."""
    return RemoteBoundary(URL, sleep=lambda s: None)


def _rows(core, request_id):
    """The service's audit rows for one request."""
    return [r for r in core.audit.records if r.request_id == request_id]


def _guard(outcome="APPROVE"):
    """A passing GuardResult to write as a recommendation."""
    return GuardResult(passed=True, outcome=outcome, secondary_reasons=[], verdict_source="model",
                       reasoning="Covered loss; documents consistent with the narrative.",
                       citations=[{"kind": "clause", "ref": "CLS-COL-001", "quote": "q"}])


# ------------------------------------------------------------------ same data, same errors
def test_reads_match_in_process(remote, boundary):
    """Over the service, every read returns exactly what the in-process boundary returns (same contracts)."""
    carol = resolve_caller("carol")
    local_claim, remote_claim = boundary.read_claim(carol, "CLM-2024-1873"), remote.read_claim(carol, "CLM-2024-1873")
    assert remote_claim == local_claim
    assert remote.read_policy(carol, remote_claim) == boundary.read_policy(carol, local_claim)
    assert remote.list_documents(carol, "CLM-2024-1873") == boundary.list_documents(carol, "CLM-2024-1873")
    assert remote.read_document(carol, "CLM-2024-1873", "DOC-00003") == boundary.read_document(carol, "CLM-2024-1873", "DOC-00003")
    assert [x.claim_id for x in remote.read_linked_claims(carol, remote_claim)] == ["CLM-2024-2968"]
    assert "Priya" not in remote.read_policy(carol, remote_claim).model_dump_json()       # holder names dropped


def test_refusal_is_typed_and_audited_in_the_service(remote, service):
    """Guardrail 1 over the service: alice gets Forbidden with no claim data; the denial is in the service's trail."""
    alice = resolve_caller("alice")
    with pytest.raises(Forbidden) as e:
        remote.read_claim(alice, "CLM-2024-1873")
    assert "POL-" not in e.value.message and "WBA" not in e.value.message
    assert [(r.user, r.action, r.decision) for r in _rows(service, alice.request_id)] == [("alice", "read_claim", "denied")]


def test_other_errors_keep_their_type(remote, service):
    """404, 409 ocr_pending and a document of another claim come back as the same typed errors."""
    carol = resolve_caller("carol")
    with pytest.raises(NotFound):
        remote.read_claim(carol, "CLM-2099-0001")
    with pytest.raises(OcrPending):
        remote.read_document(carol, "CLM-2024-1873", "DOC-00007")
    with pytest.raises(Forbidden):
        remote.read_document(carol, "CLM-2024-1873", "DOC-00017")              # belongs to CLM-2024-2092
    fake = remote.read_claim(carol, "CLM-2024-1873").model_copy(update={"claim_id": "CLM-2099-0001"})
    with pytest.raises(NotFound):
        remote.read_policy(carol, fake)                                         # policy looked up from the claim
    assert service.audit.find(request_id=carol.request_id, action="read_policy", decision="denied")


def test_identity_comes_from_the_token_only(remote, service):
    """The service ignores who the claimsense side says the caller is: a Caller claiming to be carol (and a
    claims manager) but carrying alice's token is treated as alice. architecture.md flow 3."""
    forged = Caller(user="carol", roles=("claims_manager",), request_id="req-forged-1",
                    token=resolve_caller("alice").token)
    with pytest.raises(Forbidden):
        remote.read_claim(forged, "CLM-2024-1873")
    assert [(r.user, r.roles) for r in _rows(service, "req-forged-1")] == [("alice", ["adjuster"])]


def test_worklist_scope(remote):
    """Own worklist only for adjusters; all claims for a claims manager."""
    bob = resolve_caller("bob")
    assert {i.assigned_adjuster for i in remote.list_claims(bob, "bob")} == {"bob"}
    with pytest.raises(Forbidden):
        remote.list_claims(bob, None)
    assert len(remote.list_claims(resolve_caller("cm_rivera"), None)) == 20


# ------------------------------------------------------------------ the one audit trail
def test_assess_writes_one_trail_in_the_service(remote, service):
    """The whole Assess flow through the service: FLAG for carol's claim, and every row of that request,
    including the app's own assess_claim, is in the service's trail, all as carol. CHARTER M4 "every call audited"."""
    carol = resolve_caller("carol")
    r = asyncio.run(assess(AssessRequest(claim_id="CLM-2024-1873", run_id=f"pytest-remote-{time.time_ns()}"),
                           carol, remote, MockBrain()))
    assert r.outcome == "FLAG" and r.recommendation["status"] == "PENDING_ADJUSTER_CONFIRMATION"
    rows = _rows(service, carol.request_id)
    actions = {x.action for x in rows}
    assert {"read_claim", "read_policy", "list_documents", "read_document", "read_linked_claims",
            "assess_claim", "write_recommendation"} <= actions
    assert all(x.user == "carol" and x.decision == "granted" for x in rows)


def test_refused_assess_is_audited_in_the_service(remote, service):
    """alice's refused Assess: 403, no agents, and the assess_claim denial is in the service's trail."""
    alice = resolve_caller("alice")
    r = asyncio.run(assess(AssessRequest(claim_id="CLM-2024-1873"), alice, remote, MockBrain()))
    assert r.http_status == 403 and not r.agents_invoked and r.outcome is None
    assert service.audit.find(request_id=alice.request_id, action="assess_claim", decision="denied")


def test_app_can_record_only_its_own_actions(remote, service):
    """The claimsense side may add assess_claim rows only; it can't forge a data-access row."""
    carol = resolve_caller("carol")
    with pytest.raises(ValidationFailed):
        remote.record(carol, "read_claim", "CLM-2024-1873", "granted")
    assert not _rows(service, carol.request_id)


def test_audit_body_cannot_name_the_user(service):
    """POST /v1/audit has no user, roles or request-id fields: identity is the verified token's."""
    h = {"Authorization": "Bearer " + resolve_caller("carol").token, "X-Request-Id": "req-audit-body"}
    r = requests.post(URL + "/v1/audit", headers=h, json={"action": "assess_claim", "resource": "CLM-2024-1873",
                                                         "decision": "granted", "user": "bob"})
    assert r.status_code == 422 and r.json()["code"] == "validation_error"
    assert not _rows(service, "req-audit-body")


# ------------------------------------------------------------------ writes (R1-R12) over the service
def test_write_replay_and_stale_supersedes(remote):
    """R2 replay and R8 stale supersedes over the service; the writer recovers exactly as in-process."""
    alice, stamp = resolve_caller("alice"), time.time_ns()
    a1 = writer.write(remote, alice, "CLM-2024-1800", f"pytest-rb-{stamp}", _guard())
    a2 = writer.write(remote, alice, "CLM-2024-1800", f"pytest-rb-{stamp}", _guard())
    assert a1.created and not a2.created and a1.recommendation_id == a2.recommendation_id
    stale = writer.build_write(alice, "CLM-2024-1800", f"pytest-rb-{stamp}-b", _guard(), supersedes="REC-NOT-THE-LATEST")
    with pytest.raises(StaleSupersedes):
        remote.write_recommendation(alice, stale)
    assert writer.write(remote, alice, "CLM-2024-1800", f"pytest-rb-{stamp}-b", _guard()).created


def test_decision_rules_over_the_service(remote, service):
    """R9 (only the assigned adjuster or a claims manager), R11 (override needs a reason), R10 replay and
    already-decided, each audited in the service's trail."""
    bob = resolve_caller("bob")
    rid = writer.write(remote, bob, "CLM-2024-3114", f"pytest-rbd-{time.time_ns()}", _guard("FLAG")).recommendation_id
    alice = resolve_caller("alice")
    with pytest.raises(Forbidden):
        decide(remote, alice, "CLM-2024-3114", rid, "CONFIRMED", sleep=lambda s: None)
    assert service.audit.find(request_id=alice.request_id, action="write_decision", decision="denied")
    with pytest.raises(ValidationFailed):
        decide(remote, bob, "CLM-2024-3114", rid, "OVERRIDDEN", "ROUTE", "short", sleep=lambda s: None)
    assert service.audit.find(request_id=bob.request_id, action="write_decision", decision="denied")
    reason = "Third party admitted fault in the police report."
    a1 = decide(remote, bob, "CLM-2024-3114", rid, "OVERRIDDEN", "ROUTE", reason, sleep=lambda s: None)
    a2 = decide(remote, bob, "CLM-2024-3114", rid, "OVERRIDDEN", "ROUTE", reason, sleep=lambda s: None)
    assert a1.created and not a2.created and a1.decision_id == a2.decision_id
    with pytest.raises(Conflict, match="already_decided"):
        decide(remote, bob, "CLM-2024-3114", rid, "CONFIRMED", sleep=lambda s: None)


def test_unreachable_boundary_is_upstream_error():
    """If the boundary service is down, reads retry and then fail as UpstreamError (no data, no hang)."""
    with pytest.raises(UpstreamError):
        RemoteBoundary("http://127.0.0.1:1", sleep=lambda s: None).read_claim(resolve_caller("carol"), "CLM-2024-1800")


# ------------------------------------------------------------------ the API talking to the boundary service
@pytest.fixture(scope="module")
def api_over_service(service):
    """The ClaimSense API with CLAIMSENSE_BOUNDARY_URL pointing at the boundary service (the compose shape)."""
    from claimsense import app as app_mod
    from claimsense.api import server
    from claimsense.config import SETTINGS
    mp = pytest.MonkeyPatch()
    s = replace(SETTINGS, boundary_url=URL)
    mp.setattr(app_mod, "SETTINGS", s)
    mp.setattr(server, "SETTINGS", s)
    app = server.create_app(brain="mock", dev_endpoints=True, persist=False)
    srv = _serve(app, API_PORT)
    yield f"http://127.0.0.1:{API_PORT}", app
    srv.should_exit = True
    mp.undo()


def test_api_uses_the_boundary_service(api_over_service):
    """The API holds a RemoteBoundary (no client systems, no audit sink of its own) and says so on /health."""
    url, app = api_over_service
    assert isinstance(app.state.core.boundary, RemoteBoundary)
    assert not hasattr(app.state.core.boundary, "audit") and not hasattr(app.state.core.boundary, "systems")
    assert requests.get(url + "/health").json()["boundary"] == "service"


def test_two_user_scenario_through_the_boundary_service(api_over_service, tmp_path):
    """The M4 two-user scenario passes with the API -> boundary service split; /dev/audit reads the service's trail."""
    url, _ = api_over_service
    t = two_user_test.TwoUserTest(url)
    ok = t.run()
    failed = [(s.n, s.title, s.status, {k: v for k, v in s.checks.items() if not v}) for s in t.steps if not s.passed]
    assert ok, failed
