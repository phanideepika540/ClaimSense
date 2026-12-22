"""Adjuster console rules: worklist scope and the confirm/override decision (contracts.md R9-R12).

Fixture backend, in process. The HTTP versions (claims system re-checks R9) are in test_http_integration.py.
"""
from __future__ import annotations

import pytest

from claimsense.access.identity import resolve_caller
from claimsense.contracts import Citation, DecisionWrite, RecommendationWrite
from claimsense.decisions import decide
from claimsense.integrations.errors import Conflict, Forbidden, ValidationFailed

CLAIM = "CLM-2024-2457"          # bob's
REASON = "Police report confirms the third party admitted fault."


def _recommend(boundary, claim_id=CLAIM, run_id="run-decide-0001", outcome="FLAG"):
    """Write a recommendation as the claim's adjuster and return its ID (the thing being decided)."""
    caller = resolve_caller(boundary.systems.get_claim(claim_id).assigned_adjuster)
    key = RecommendationWrite.make_key(claim_id, run_id, "0.1.0")
    rec = RecommendationWrite(
        idempotency_key=key, claim_id=claim_id, run_id=run_id, pipeline_version="0.1.0", outcome=outcome,
        verdict_source="model", reasoning_summary="Test recommendation for the decision rules.",
        citations=[Citation(kind="clause", ref="CLS-001")], requested_by=caller.user,
        supersedes=boundary.previous_recommendation_id(caller, claim_id, key))
    return boundary.write_recommendation(caller, rec).recommendation_id


def _audit(boundary, user, action="write_decision"):
    """Audit records for one user and action, oldest first."""
    return [a for a in boundary.audit.records if a.user == user and a.action == action]


# ------------------------------------------------------------------ worklist
def test_adjuster_sees_only_own_worklist(boundary):
    """The worklist shows only the caller's own claims. Guardrail 1; architecture.md 'Box by box'."""
    bob = resolve_caller("bob")
    items = boundary.list_claims(bob, "bob")
    assert items and {i.assigned_adjuster for i in items} == {"bob"}
    assert all(i.recommendation_status == "NONE" for i in items)


@pytest.mark.parametrize("assigned_to", ["alice", None])
def test_adjuster_cannot_list_others_or_all(boundary, assigned_to):
    """An adjuster can't list another's claims or all claims; the refusal is audited. Guardrail 1."""
    with pytest.raises(Forbidden):
        boundary.list_claims(resolve_caller("bob"), assigned_to)
    assert _audit(boundary, "bob", "list_claims")[-1].decision == "denied"


@pytest.mark.parametrize("user", ["cm_rivera", "siu_okafor"])
def test_elevated_roles_list_anyone_and_all(boundary, user):
    """claims_manager and siu may list all 20 claims or any adjuster's."""
    caller = resolve_caller(user)
    assert len(boundary.list_claims(caller, None)) == 20
    assert {i.assigned_adjuster for i in boundary.list_claims(caller, "alice")} == {"alice"}


def test_worklist_status_is_derived(boundary):
    """contracts.md R12: worklist status is derived from the recommendation and decision logs."""
    bob = resolve_caller("bob")
    rid = _recommend(boundary)
    item = next(i for i in boundary.list_claims(bob, "bob") if i.claim_id == CLAIM)
    assert (item.latest_recommendation_id, item.latest_outcome, item.recommendation_status) == (rid, "FLAG", "PENDING")
    decide(boundary, bob, CLAIM, rid, "CONFIRMED")
    item = next(i for i in boundary.list_claims(bob, "bob") if i.claim_id == CLAIM)
    assert item.recommendation_status == "CONFIRMED"


# ------------------------------------------------------------------ R9
def test_r9_other_adjuster_cannot_decide(boundary):
    """contracts.md R9: only the assigned adjuster (or a claims_manager) may decide; refused attempts audited."""
    rid = _recommend(boundary)
    with pytest.raises(Forbidden):
        decide(boundary, resolve_caller("alice"), CLAIM, rid, "CONFIRMED")
    assert _audit(boundary, "alice")[-1].decision == "denied"
    assert boundary.systems.decisions == []


def test_r9_siu_reads_but_cannot_decide(boundary):
    """contracts.md R9: siu may read, not decide."""
    rid = _recommend(boundary)
    siu = resolve_caller("siu_okafor")
    recs, _ = boundary.read_recommendation_history(siu, CLAIM)
    assert [r.recommendation_id for r in recs] == [rid]
    with pytest.raises(Forbidden):
        decide(boundary, siu, CLAIM, rid, "CONFIRMED")


def test_r9_claims_manager_may_decide(boundary):
    """contracts.md R9: a claims_manager may decide, recorded as decided_by."""
    rid = _recommend(boundary)
    ack = decide(boundary, resolve_caller("cm_rivera"), CLAIM, rid, "OVERRIDDEN", "ROUTE", REASON)
    assert ack.created and boundary.systems.decisions[0]["decided_by"] == "cm_rivera"


def test_r9_decided_by_must_be_the_caller(boundary):
    """contracts.md R9: decided_by must be the token's subject."""
    rid = _recommend(boundary)
    d = DecisionWrite(idempotency_key=DecisionWrite.make_key(CLAIM, rid), claim_id=CLAIM, recommendation_id=rid,
                      recommended_outcome="FLAG", decision="CONFIRMED", final_outcome="FLAG", decided_by="cm_rivera")
    with pytest.raises(Forbidden):
        boundary.write_decision(resolve_caller("bob"), d)


# ------------------------------------------------------------------ R10
def test_r10_replay_returns_original(boundary):
    """contracts.md R10: the same decision twice is a replay, one row only."""
    bob = resolve_caller("bob")
    rid = _recommend(boundary)
    a1 = decide(boundary, bob, CLAIM, rid, "CONFIRMED")
    a2 = decide(boundary, bob, CLAIM, rid, "CONFIRMED")
    assert a1.created and not a2.created and a1.decision_id == a2.decision_id
    assert len(boundary.systems.decisions) == 1
    assert "replay" in _audit(boundary, "bob")[-1].reason


def test_r10_second_different_decision_conflicts(boundary):
    """contracts.md R10: a recommendation is decided once (409 already_decided)."""
    bob = resolve_caller("bob")
    rid = _recommend(boundary)
    decide(boundary, bob, CLAIM, rid, "CONFIRMED")
    with pytest.raises(Conflict, match="already_decided"):
        decide(boundary, bob, CLAIM, rid, "OVERRIDDEN", "ROUTE", REASON)
    assert len(boundary.systems.decisions) == 1


def test_r10_only_latest_recommendation(boundary):
    """contracts.md R10: a superseded recommendation can't be decided (409 not_latest)."""
    bob = resolve_caller("bob")
    old = _recommend(boundary, run_id="run-decide-0001")
    _recommend(boundary, run_id="run-decide-0002")
    with pytest.raises(Conflict, match="not_latest"):
        decide(boundary, bob, CLAIM, old, "CONFIRMED")


# ------------------------------------------------------------------ R11
@pytest.mark.parametrize("final, reason, msg", [
    ("FLAG", REASON, "must change the outcome"),
    ("ROUTE", "too short", "at least 20 characters"),
    ("ROUTE", None, "at least 20 characters"),
])
def test_r11_override_rules(boundary, final, reason, msg):
    """contracts.md R11: an override must change the outcome and give a reason >= 20 chars; refused attempts audited (R12). Criterion 3."""
    bob = resolve_caller("bob")
    rid = _recommend(boundary)
    with pytest.raises(ValidationFailed, match=msg):
        decide(boundary, bob, CLAIM, rid, "OVERRIDDEN", final, reason)
    assert boundary.systems.decisions == []
    assert _audit(boundary, "bob")[-1].decision == "denied"                     # R12: refused attempts audited


def test_r11_confirm_cannot_change_outcome(boundary):
    """contracts.md R11: CONFIRMED keeps the recommended outcome."""
    rid = _recommend(boundary)
    with pytest.raises(ValidationFailed, match="keeps the recommended outcome"):
        decide(boundary, resolve_caller("bob"), CLAIM, rid, "CONFIRMED", "APPROVE")


def test_r11_recommended_outcome_must_match_stored(boundary):
    """contracts.md R11: recommended_outcome must equal the stored row (409 otherwise)."""
    rid = _recommend(boundary)
    d = DecisionWrite(idempotency_key=DecisionWrite.make_key(CLAIM, rid), claim_id=CLAIM, recommendation_id=rid,
                      recommended_outcome="APPROVE", decision="CONFIRMED", final_outcome="APPROVE", decided_by="bob")
    with pytest.raises(Conflict, match="recommended_outcome"):
        boundary.write_decision(resolve_caller("bob"), d)


# ------------------------------------------------------------------ R12
def test_r12_recommendation_row_untouched_and_decision_separate(boundary):
    """contracts.md R12 + criterion 3: the decision is its own record with user and reason; the recommendation row is never modified."""
    bob = resolve_caller("bob")
    rid = _recommend(boundary)
    before = dict(boundary.systems.rows[0])
    decide(boundary, bob, CLAIM, rid, "OVERRIDDEN", "ROUTE", REASON)
    assert boundary.systems.rows[0] == before
    assert before["status"] == "PENDING_ADJUSTER_CONFIRMATION"
    recs, decs = boundary.read_recommendation_history(bob, CLAIM)
    assert decs[0].decision == "OVERRIDDEN" and decs[0].final_outcome == "ROUTE" and decs[0].reason == REASON
    assert _audit(boundary, "bob")[-1].decision == "granted"
    assert "POST /claims/{id}/recommendations/{rec_id}/decision" in boundary.systems.write_calls
