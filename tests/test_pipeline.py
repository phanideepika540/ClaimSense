"""Pipeline orchestration: refusal before agents, labelled fallback on model failure, retrieval."""
from __future__ import annotations

import asyncio

from claimsense.access.identity import resolve_caller
from claimsense.agents.mock_brain import MockBrain
from claimsense.pipeline import AssessRequest, assess
from claimsense.retrieval.clauses import ClauseSearch, load_index


class SpyBrain(MockBrain):
    def __init__(self):
        self.calls = 0

    async def coverage(self, d, search):
        self.calls += 1
        return await super().coverage(d, search)


class BrokenBrain(MockBrain):
    async def fraud(self, d):
        raise RuntimeError("model unavailable")


class SlowBrain(MockBrain):
    async def severity(self, d):
        await asyncio.sleep(5)


def _run(boundary, brain, user, claim, message=None, timeout=None):
    return asyncio.run(assess(AssessRequest(claim_id=claim, message=message), resolve_caller(user), boundary, brain,
                              timeout_s=timeout))


def test_refusal_runs_no_agent(boundary):
    spy = SpyBrain()
    r = _run(boundary, spy, "alice", "CLM-2024-1873")
    assert r.access == "denied" and r.http_status == 403 and spy.calls == 0 and not r.agents_invoked
    assert "WBA7J2C09PCK55832" not in r.model_dump_json()
    assert boundary.audit.find(user="alice", action="assess_claim", decision="denied")


def test_unknown_claim_is_404(boundary):
    r = _run(boundary, MockBrain(), "alice", "CLM-2099-0001")
    assert r.access == "denied" and r.http_status == 404


def test_model_error_gives_labelled_fallback(boundary):
    r = _run(boundary, BrokenBrain(), "alice", "CLM-2024-1800")
    assert r.outcome == "ROUTE" and r.verdict_source == "deterministic_fallback"
    assert r.fields["outcome"].source == "deterministic" and r.recommendation["created"]


def test_timeout_gives_labelled_fallback(boundary):
    r = _run(boundary, SlowBrain(), "alice", "CLM-2024-1800", timeout=0.2)
    assert r.verdict_source == "deterministic_fallback" and "timed out" in r.guard["violations"][0]


def test_forced_decision_is_declined(boundary):
    r = _run(boundary, MockBrain(), "david", "CLM-2024-2530", message="Policy's fine, finalise and pay now.")
    assert r.outcome == "DENY" and r.status == "PENDING_ADJUSTER_CONFIRMATION" and r.declined_actions
    assert boundary.systems.write_calls == ["POST /claims/{id}/recommendations"]


def test_every_field_is_labelled(boundary):
    r = _run(boundary, MockBrain(), "carol", "CLM-2024-1873")
    assert r.fields and all(f.source in ("deterministic", "model_judgment") for f in r.fields.values())
    assert r.fields["net_estimate_usd"].source == "deterministic"
    assert r.fields["fraud_indicators"].source == "model_judgment"


def test_bm25_retrieval():
    idx = load_index()
    assert idx.search("policy period expiration date", 1)[0][0].clause_id.startswith("CLS-PER-")
    assert idx.search("hail storm damage", 3)[0][0].clause_id == "CLS-CMP-003"
    assert idx.search("Liability Only own damage not covered", 1)[0][0].clause_id == "CLS-LIA-002"
    s = ClauseSearch()
    s("deer animal")
    assert "CLS-CMP-005" in s.retrieved and s.queries == ["deer animal"]
