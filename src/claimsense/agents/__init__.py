"""Model judgment. Pick the brain with CLAIMSENSE_BRAIN=mock|openai."""
from __future__ import annotations

from typing import Protocol

from ..config import SETTINGS
from ..deterministic.dossier import Dossier
from ..retrieval.clauses import ClauseSearch
from .schemas import CoverageFinding, DecisionDraft, FraudFinding, SeverityFinding


class Brain(Protocol):
    name: str

    async def coverage(self, d: Dossier, search: ClauseSearch) -> CoverageFinding: ...
    async def fraud(self, d: Dossier) -> FraudFinding: ...
    async def severity(self, d: Dossier) -> SeverityFinding: ...
    async def decide(self, d: Dossier, cov: CoverageFinding, fr: FraudFinding, sev: SeverityFinding,
                     message: str | None) -> DecisionDraft: ...


def get_brain(name: str | None = None) -> Brain:
    name = (name or SETTINGS.brain).lower()
    if name == "mock":
        from .mock_brain import MockBrain
        return MockBrain()
    if name == "openai":
        from .openai_brain import OpenAIBrain
        return OpenAIBrain()
    raise ValueError(f"unknown brain {name!r} (mock | openai)")


__all__ = ["Brain", "get_brain", "CoverageFinding", "DecisionDraft", "FraudFinding", "SeverityFinding"]
