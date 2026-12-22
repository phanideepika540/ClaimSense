"""Strict typed outputs for the four agents.

Written for OpenAI structured outputs (strict JSON schema): every field is required, no
defaults, no free-form dicts. The output guard re-checks everything in here.

Source: architecture.md flow 7 ("Strict output schemas"); DECISIONS.md 2026-12-03 ("strict typed outputs").
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict

OutcomeT = Literal["APPROVE", "FLAG", "ROUTE", "DENY"]   # the four outcomes; DECISIONS.md 2026-11-17


class _S(BaseModel):
    """Base for agent outputs: any extra field is an error."""
    model_config = ConfigDict(extra="forbid")


class ClauseCite(_S):
    """A clause the coverage agent relies on, with a short exact quote (guard G1: must have been retrieved)."""
    clause_id: str
    quote: str


class CoverageFinding(_S):
    """Coverage agent: does the clause WORDING cover this loss? Code already decided term and flags.
    Source: problem-statement.md "coverage depends on clause wording"; data-findings.md F2."""
    wording_assessment: Literal["covers", "does_not_cover", "unclear"]
    peril_reading: str
    clause_citations: list[ClauseCite]
    notes: str


class FraudIndicator(_S):
    """One reason for suspicion and the evidence it rests on (guard G6 keeps only document / linked-claim ones)."""
    description: str
    evidence_refs: list[str]          # DOC-*, CLM-* (linked) and/or RF-* ids from the dossier


class FraudFinding(_S):
    """Fraud & consistency agent: starts from the code red flags, adds narrative/document contradictions.
    Source: problem-statement.md "fraud depends on whether the narrative holds together"; data-findings.md F4-F6;
    success-criteria.md criterion 4."""
    indicators: list[FraudIndicator]
    consistency_notes: str
    recommend_flag: bool


class SeverityFinding(_S):
    """Severity agent: does this need a specialist? The ratio comes from the dossier, never recomputed.
    Source: CHARTER.md scope ("total-loss, and injury assessment"); data-findings.md F3, F6, F7;
    architecture.md "Is a total-loss or injury specialist needed beyond the ratio?"."""
    total_loss_review: bool
    injury_referral: bool
    hidden_damage_concern: bool
    decisive_evidence_gap: Optional[str]
    notes: str
    evidence_refs: list[str]


class DraftCitation(_S):
    """A citation in the final draft: a retrieved clause, a readable document, or a linked claim (guard G1/G2)."""
    kind: Literal["clause", "document", "linked_claim"]
    ref: str
    quote: str


class DecisionDraft(_S):
    """Decision drafter: one outcome, reasoning for the adjuster, citations. A DRAFT until the guard passes it.
    Source: architecture.md "Which outcome, with what reasoning (draft only)"; problem-statement.md "Judgment
    isn't recorded" (reasoning + citations are stored with every recommendation)."""
    outcome: OutcomeT
    secondary_reasons: list[OutcomeT]
    reasoning: str
    citations: list[DraftCitation]
    response_to_adjuster: Optional[str]
