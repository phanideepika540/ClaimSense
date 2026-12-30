"""The claude-code evaluation brain: builds the right headless call and validates the structured output.
No CLI, no network: asyncio.create_subprocess_exec is replaced by a fake. Source: DECISIONS.md 2026-12-30."""
import asyncio
import json

import pytest

from claimsense.agents import claude_code_brain as ccb
from claimsense.agents.schemas import SeverityFinding


class FakeProc:
    def __init__(self, body: dict, rc: int = 0):
        self.body, self.returncode = body, rc

    async def communicate(self, stdin: bytes):
        FakeProc.stdin = stdin
        return json.dumps(self.body).encode(), b""


def _brain(monkeypatch, body):
    calls = []

    async def fake_exec(*args, **kw):
        calls.append((args, kw))
        return FakeProc(body)
    monkeypatch.setattr(ccb.shutil, "which", lambda _: "claude")
    monkeypatch.setattr(ccb.asyncio, "create_subprocess_exec", fake_exec)
    return ccb.ClaudeCodeBrain(), calls


def test_call_is_toolless_and_validates_output(monkeypatch):
    out = {"total_loss_review": False, "injury_referral": True, "hidden_damage_concern": False,
           "decisive_evidence_gap": None, "notes": "n", "evidence_refs": []}
    brain, calls = _brain(monkeypatch, {"is_error": False, "subtype": "success", "structured_output": out})
    res = asyncio.run(brain._call("SYSTEM", "INPUT", "haiku", SeverityFinding))
    assert res.injury_referral is True
    args, kw = calls[0]
    assert args[args.index("--tools") + 1] == "" and "--no-session-persistence" in args
    assert args[args.index("--system-prompt") + 1] == "SYSTEM" and "--json-schema" in args
    assert kw["cwd"] == brain.cwd and FakeProc.stdin == b"INPUT"


def test_missing_structured_output_raises(monkeypatch):
    brain, _ = _brain(monkeypatch, {"is_error": True, "subtype": "error_max_turns", "result": "x"})
    with pytest.raises(ccb.ClaudeCodeError):
        asyncio.run(brain._call("S", "I", "haiku", SeverityFinding))
