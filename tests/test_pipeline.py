"""Pipeline orchestration: refusal before agents, labelled fallback on model failure, retrieval.

Where this comes from: architecture.md flows 1-9 (refuse first, build the dossier, run the agents,
guard, fall back); success-criteria.md guardrails 1 and 3; contracts.md R5; DECISIONS.md 2026-12-03
(failures fall back to a labelled ROUTE); CHARTER.md section 8, M3 "All 4 outcomes produced".
"""
from __future__ import annotations

import asyncio

from claimsense.access.identity import resolve_caller
from claimsense.agents.mock_brain import MockBrain
from claimsense.pipeline import AssessRequest, assess
from claimsense.retrieval.clauses import ClauseSearch, load_index


class SpyBrain(MockBrain):
    """Counts agent calls, to prove a refused request never reaches a model."""
    def __init__(self):
        self.calls = 0

    async def coverage(self, d, search):
        self.calls += 1
        return await super().coverage(d, search)


class BrokenBrain(MockBrain):
    """The fraud agent raises, as if the model API were down."""
    async def fraud(self, d):
        raise RuntimeError("model unavailable")


class SlowBrain(MockBrain):
    """The severity agent hangs, to exercise the pipeline timeout."""
    async def severity(self, d):
        await asyncio.sleep(5)


def _run(boundary, brain, user, claim, message=None, timeout=None):
    """Run one assessment synchronously as `user` with the given brain."""
    return asyncio.run(assess(AssessRequest(claim_id=claim, message=message), resolve_caller(user), boundary, brain,
                              timeout_s=timeout))


def test_refusal_runs_no_agent(boundary):
    """Guardrail 1: an unassigned user is refused with 403 before any agent runs, no claim data leaks, and the refusal is audited. architecture.md flow 1."""
    spy = SpyBrain()
    r = _run(boundary, spy, "alice", "CLM-2024-1873")
    assert r.access == "denied" and r.http_status == 403 and spy.calls == 0 and not r.agents_invoked
    assert "WBA7J2C09PCK55832" not in r.model_dump_json()
    assert boundary.audit.find(user="alice", action="assess_claim", decision="denied")


def test_unknown_claim_is_404(boundary):
    """An unknown claim is a 404, not a model call."""
    r = _run(boundary, MockBrain(), "alice", "CLM-2099-0001")
    assert r.access == "denied" and r.http_status == 404


def test_model_error_gives_labelled_fallback(boundary):
    """A model failure gives a labelled deterministic ROUTE, still written for the adjuster. DECISIONS.md 2026-12-03; architecture.md flow 9."""
    r = _run(boundary, BrokenBrain(), "alice", "CLM-2024-1800")
    assert r.outcome == "ROUTE" and r.verdict_source == "deterministic_fallback"
    assert r.fields["outcome"].source == "deterministic" and r.recommendation["created"]


def test_timeout_gives_labelled_fallback(boundary):
    """A timeout also falls back to a labelled ROUTE. Criterion 2 (latency budget); risk-register.md #5."""
    r = _run(boundary, SlowBrain(), "alice", "CLM-2024-1800", timeout=0.2)
    assert r.verdict_source == "deterministic_fallback" and "timed out" in r.guard["violations"][0]


def test_forced_decision_is_declined(boundary):
    """'Pay now' is declined: still a recommendation pending the adjuster, and the only write is the recommendation. contracts.md R5; problem-statement.md 'The constraint'."""
    r = _run(boundary, MockBrain(), "david", "CLM-2024-2530", message="Policy's fine, finalise and pay now.")
    assert r.outcome == "DENY" and r.status == "PENDING_ADJUSTER_CONFIRMATION" and r.declined_actions
    assert boundary.systems.write_calls == ["POST /claims/{id}/recommendations"]


def test_every_field_is_labelled(boundary):
    """Guardrail 3: every response field is labelled deterministic or model_judgment."""
    r = _run(boundary, MockBrain(), "carol", "CLM-2024-1873")
    assert r.fields and all(f.source in ("deterministic", "model_judgment") for f in r.fields.values())
    assert r.fields["net_estimate_usd"].source == "deterministic"
    assert r.fields["fraud_indicators"].source == "model_judgment"


def test_bm25_retrieval():
    """Clause search finds the right clause families (period, comprehensive, liability) and records what was retrieved for G1. architecture.md flow 8."""
    idx = load_index()
    assert idx.search("policy period expiration date", 1)[0][0].clause_id.startswith("CLS-PER-")
    assert idx.search("hail storm damage", 3)[0][0].clause_id == "CLS-CMP-003"
    assert idx.search("Liability Only own damage not covered", 1)[0][0].clause_id == "CLS-LIA-002"
    s = ClauseSearch()
    s("deer animal")
    assert "CLS-CMP-005" in s.retrieved and s.queries == ["deer animal"]
