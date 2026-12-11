"""Access boundary (entitlement + audit) and the idempotent recommendation writer."""
from __future__ import annotations

import pytest

from claimsense import writer
from claimsense.access.identity import resolve_caller
from claimsense.contracts import RecommendationWrite
from claimsense.guard import GuardResult
from claimsense.integrations.errors import (Conflict, Forbidden, OcrPending, StaleSupersedes, Unauthenticated,
                                           UpstreamError)


def test_unassigned_adjuster_refused_and_audited(boundary):
    alice = resolve_caller("alice")
    with pytest.raises(Forbidden) as e:
        boundary.read_claim(alice, "CLM-2024-1873")          # carol's claim
    assert "POL-" not in e.value.message and "WBA" not in e.value.message
    assert boundary.audit.find(user="alice", resource="CLM-2024-1873", decision="denied")


def test_elevated_roles_may_view(boundary):
    for user in ("cm_rivera", "siu_okafor"):
        assert boundary.read_claim(resolve_caller(user), "CLM-2024-1873").claim_id == "CLM-2024-1873"


def test_unknown_user_is_unauthenticated():
    with pytest.raises(Unauthenticated):
        resolve_caller("mallory")


def test_document_of_another_claim_is_refused(boundary):
    carol = resolve_caller("carol")
    with pytest.raises(Forbidden):
        boundary.read_document(carol, "CLM-2024-1873", "DOC-00017")   # belongs to 2092


def test_pending_document_has_no_text(boundary):
    with pytest.raises(OcrPending):
        boundary.read_document(resolve_caller("carol"), "CLM-2024-1873", "DOC-00007")


def test_holder_names_never_pass(boundary):
    carol = resolve_caller("carol")
    p = boundary.read_policy(carol, boundary.read_claim(carol, "CLM-2024-1873"))
    assert "Priya" not in p.model_dump_json() and "Sharma" not in p.model_dump_json()


def test_linked_summaries_can_be_restricted_to_siu(systems):
    from claimsense.access.audit import AuditSink
    from claimsense.access.boundary import DataAccessBoundary
    b = DataAccessBoundary(systems, AuditSink(), linked_summary_allowed=False)
    alice = resolve_caller("alice")
    claim = b.read_claim(alice, "CLM-2024-2092")
    assert b.read_linked_claims(alice, claim) == []
    assert [x.claim_id for x in b.read_linked_claims(resolve_caller("siu_okafor"), claim)] == ["CLM-2024-3187"]


def _g(outcome="APPROVE", reasoning="Covered loss; documents consistent with the narrative."):
    return GuardResult(passed=True, outcome=outcome, secondary_reasons=[], verdict_source="model",
                       reasoning=reasoning, citations=[{"kind": "clause", "ref": "CLS-COL-001", "quote": "q"}])


def test_write_is_idempotent(boundary):
    alice = resolve_caller("alice")
    a1 = writer.write(boundary, alice, "CLM-2024-1800", "run-00000001", _g())
    a2 = writer.write(boundary, alice, "CLM-2024-1800", "run-00000001", _g())
    assert a1.created and not a2.created and a1.recommendation_id == a2.recommendation_id
    assert len(boundary.systems.rows) == 1
    assert boundary.systems.rows[0]["status"] == "PENDING_ADJUSTER_CONFIRMATION"


def test_same_key_different_body_conflicts(boundary):
    alice = resolve_caller("alice")
    writer.write(boundary, alice, "CLM-2024-1800", "run-00000001", _g())
    with pytest.raises(Conflict):
        writer.write(boundary, alice, "CLM-2024-1800", "run-00000001", _g("ROUTE"))
    assert len(boundary.systems.rows) == 1


def test_new_run_supersedes_previous(boundary):
    alice = resolve_caller("alice")
    a1 = writer.write(boundary, alice, "CLM-2024-1800", "run-00000001", _g())
    writer.write(boundary, alice, "CLM-2024-1800", "run-00000002", _g())
    assert boundary.systems.rows[1]["supersedes"] == a1.recommendation_id


def test_stale_supersedes_rejected(boundary):
    """R8: a new row must supersede the claim's current latest recommendation."""
    from claimsense import PIPELINE_VERSION
    alice = resolve_caller("alice")
    writer.write(boundary, alice, "CLM-2024-1800", "run-00000001", _g())
    stale = writer.build_write(alice, "CLM-2024-1800", "run-00000002", _g(), supersedes=None)
    assert stale.pipeline_version == PIPELINE_VERSION
    with pytest.raises(StaleSupersedes):
        boundary.write_recommendation(alice, stale)
    assert len(boundary.systems.rows) == 1


def test_concurrent_runs_do_not_fork_history(boundary, monkeypatch):
    """Run 2 writes between run 1's read of the latest and run 1's write: run 1 re-reads and chains after it."""
    alice = resolve_caller("alice")
    first = writer.write(boundary, alice, "CLM-2024-1800", "run-00000001", _g())
    real_prev = boundary.previous_recommendation_id
    state = {"raced": False}

    def racing_prev(caller, claim_id, key):
        latest = real_prev(caller, claim_id, key)
        if not state["raced"]:
            state["raced"] = True                              # the other run sneaks in right now
            writer.write(boundary, alice, "CLM-2024-1800", "run-00000002", _g())
        return latest
    monkeypatch.setattr(boundary, "previous_recommendation_id", racing_prev)
    writer.write(boundary, alice, "CLM-2024-1800", "run-00000003", _g())
    rows = [r for r in boundary.systems.rows if r["claim_id"] == "CLM-2024-1800"]
    chain = [r["supersedes"] for r in rows]
    assert chain == [None, first.recommendation_id, rows[1]["recommendation_id"]]   # linear, no fork
    assert len({s for s in chain}) == len(chain)


def test_key_formula(boundary):
    k = RecommendationWrite.make_key("CLM-2024-1800", "run-00000001", "0.1.0")
    assert len(k) == 64


def test_retries_transient_errors_with_same_key(boundary, monkeypatch):
    alice, calls, sleeps = resolve_caller("alice"), [], []
    real = boundary.systems.write_recommendation

    def flaky(rec):
        calls.append(rec.idempotency_key)
        if len(calls) < 3:
            raise UpstreamError("503")
        return real(rec)
    monkeypatch.setattr(boundary.systems, "write_recommendation", flaky)
    ack = writer.write(boundary, alice, "CLM-2024-1800", "run-00000003", _g(), sleep=sleeps.append)
    assert ack.created and len(set(calls)) == 1 and sleeps == [0.5, 1.0]


def test_no_write_path_for_claim_status(systems):
    assert not any(hasattr(systems, m) for m in ("update_claim", "set_claim_status", "pay", "set_reserve"))
