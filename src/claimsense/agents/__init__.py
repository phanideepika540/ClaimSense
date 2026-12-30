"""Model judgment. Pick the brain with CLAIMSENSE_BRAIN=mock|openai.

Four agents, each answering one question code can't: Coverage (does the clause wording cover this loss?),
Fraud & consistency (does the story hold together?), Severity (is a specialist needed?), Decision drafter (one
cited outcome). Source: architecture.md "What sits on which side" (right column); problem-statement.md "Why
extending the rule table won't fix it"; CHARTER.md section 8, M3 "Production agents".
"""
from __future__ import annotations

from typing import Protocol

from ..config import SETTINGS
from ..deterministic.dossier import Dossier
from ..retrieval.clauses import ClauseSearch
from .schemas import CoverageFinding, DecisionDraft, FraudFinding, SeverityFinding


class Brain(Protocol):
    """The interface both brains implement: one async method per agent, each returning a strict typed finding."""
    name: str

    async def coverage(self, d: Dossier, search: ClauseSearch) -> CoverageFinding: ...
    async def fraud(self, d: Dossier) -> FraudFinding: ...
    async def severity(self, d: Dossier) -> SeverityFinding: ...
    async def decide(self, d: Dossier, cov: CoverageFinding, fr: FraudFinding, sev: SeverityFinding,
                     message: str | None) -> DecisionDraft: ...


def get_brain(name: str | None = None) -> Brain:
    """Return the mock brain (rules, no key: CI) or the OpenAI brain (live model: the accuracy readout).
    Source: DECISIONS.md 2026-12-03 stack choice; success-criteria.md measurement protocol."""
    name =(name or SETTINGS.brain).lower()
    if name == "mock":
        from .mock_brain import MockBrain
        return MockBrain()
    if name == "openai":
        from .openai_brain import OpenAIBrain
        return OpenAIBrain()
    if name == "claude-code":                 # evaluation only: Claude through the developer's Claude Code CLI
        from .claude_code_brain import ClaudeCodeBrain
        return ClaudeCodeBrain()
    raise ValueError(f"unknown brain {name!r} (mock | openai | claude-code)")


__all__ = ["Brain", "get_brain", "CoverageFinding", "DecisionDraft", "FraudFinding", "SeverityFinding"]
