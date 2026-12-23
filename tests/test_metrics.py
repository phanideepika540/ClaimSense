"""Assessment metrics for CloudWatch (EMF lines): what the dashboard and alarms in infra/app_stack.py read.

Where this comes from: success-criteria.md #2 (p95 latency on the dashboard), risk-register.md #2 (fallback rate
> 5% is the early warning), architecture-v2.md "CloudWatch". The metric names and namespace must match
infra/claimsense_infra/app_stack.py (checked in infra/tests/test_app_stack.py).
"""
from __future__ import annotations

import asyncio
import dataclasses
import json

from claimsense import metrics
from claimsense.access.identity import resolve_caller
from claimsense.agents.mock_brain import MockBrain
from claimsense.pipeline import AssessRequest, assess


class BrokenBrain(MockBrain):
    """The fraud agent raises, as if the model API were down -> labelled fallback."""
    async def fraud(self, d):
        raise RuntimeError("model unavailable")


def _assess(boundary, brain, user="alice", claim="CLM-2024-1800"):
    return asyncio.run(assess(AssessRequest(claim_id=claim), resolve_caller(user), boundary, brain))


def _emf_on(monkeypatch):
    monkeypatch.setattr(metrics, "SETTINGS", dataclasses.replace(metrics.SETTINGS, metrics="emf"))


def _lines(capsys):
    return [json.loads(ln) for ln in capsys.readouterr().out.splitlines() if ln.startswith('{"_aws"')]


def test_record_is_valid_emf():
    """The document CloudWatch needs: namespace, one dimension set, each metric present as a top-level number."""
    r = metrics.assessment_record(request_id="req-1", claim_id="CLM-1", outcome="ROUTE",
                                  verdict_source="deterministic_fallback", guard_passed=False, brain="mock",
                                  latency_ms=1234, now_ms=1)
    spec = r["_aws"]["CloudWatchMetrics"][0]
    assert spec["Namespace"] == "ClaimSense" and spec["Dimensions"] == [["Service"]] and r["Service"] == "claimsense"
    names = [m["Name"] for m in spec["Metrics"]]
    assert names == ["AssessLatencyMs", "Assessments", "GuardFallbacks"]
    assert all(isinstance(r[n], int) for n in names)
    assert (r["AssessLatencyMs"], r["Assessments"], r["GuardFallbacks"]) == (1234, 1, 1)
    assert r["request_id"] == "req-1" and r["_aws"]["Timestamp"] == 1


def test_model_answer_is_not_a_fallback():
    r = metrics.assessment_record(request_id="r", claim_id="c", outcome="APPROVE", verdict_source="model",
                                  guard_passed=True, brain="mock", latency_ms=5)
    assert r["GuardFallbacks"] == 0


def test_off_by_default_prints_nothing(boundary, capsys):
    """Locally (CLAIMSENSE_METRICS unset) an assessment prints no EMF line."""
    _assess(boundary, MockBrain())
    assert _lines(capsys) == []


def test_assessment_emits_one_line(boundary, capsys, monkeypatch):
    """With emf on, one line per assessment, carrying the request id (joins to the audit table) and no user name."""
    _emf_on(monkeypatch)
    r = _assess(boundary, MockBrain())
    [line] = _lines(capsys)
    assert line["request_id"] == r.request_id and line["claim_id"] == "CLM-2024-1800"
    assert line["outcome"] == r.outcome and line["AssessLatencyMs"] == r.timings_ms["total"]
    assert "alice" not in json.dumps(line)


def test_fallback_is_counted(boundary, capsys, monkeypatch):
    """A model failure is counted as a guard fallback (the >5% alarm)."""
    _emf_on(monkeypatch)
    _assess(boundary, BrokenBrain())
    [line] = _lines(capsys)
    assert line["GuardFallbacks"] == 1 and line["verdict_source"] == "deterministic_fallback"


def test_refusal_emits_nothing(boundary, capsys, monkeypatch):
    """A refused request is not an assessment: no agent ran, so no latency or fallback sample."""
    _emf_on(monkeypatch)
    _assess(boundary, MockBrain(), user="alice", claim="CLM-2024-1873")
    assert _lines(capsys) == []
