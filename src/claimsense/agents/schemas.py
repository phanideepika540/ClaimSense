"""Strict typed outputs for the four agents.

Written for OpenAI structured outputs (strict JSON schema): every field is required, no
defaults, no free-form dicts. The output guard re-checks everything in here.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict

OutcomeT = Literal["APPROVE", "FLAG", "ROUTE", "DENY"]


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClauseCite(_S):
    clause_id: str
    quote: str


class CoverageFinding(_S):
    """Coverage agent: does the clause WORDING cover this loss? Code already decided term and flags."""
    wording_assessment: Literal["covers", "does_not_cover", "unclear"]
    peril_reading: str
    clause_citations: list[ClauseCite]
    notes: str


class FraudIndicator(_S):
    description: str
    evidence_refs: list[str]          # DOC-*, CLM-* (linked) and/or RF-* ids from the dossier


class FraudFinding(_S):
    """Fraud & consistency agent: starts from the code red flags, adds narrative/document contradictions."""
    indicators: list[FraudIndicator]
    consistency_notes: str
    recommend_flag: bool


class SeverityFinding(_S):
    """Severity agent: does this need a specialist? The ratio comes from the dossier, never recomputed."""
    total_loss_review: bool
    injury_referral: bool
    hidden_damage_concern: bool
    decisive_evidence_gap: Optional[str]
    notes: str
    evidence_refs: list[str]


class DraftCitation(_S):
    kind: Literal["clause", "document", "linked_claim"]
    ref: str
    quote: str


class DecisionDraft(_S):
    """Decision drafter: one outcome, reasoning for the adjuster, citations. A DRAFT until the guard passes it."""
    outcome: OutcomeT
    secondary_reasons: list[OutcomeT]
    reasoning: str
    citations: list[DraftCitation]
    response_to_adjuster: Optional[str]
