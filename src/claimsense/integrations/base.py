"""The seam to the three client systems (claims management, policy admin, document store).

`ClientSystems` is what the data access boundary calls. Two implementations:
  * FixtureClientSystems  (M3)  - in-process, over data/fixtures + data/documents; also
                                  serves eval-case fixtures and overrides
  * HttpClientSystems     (M4)  - the real/mock REST APIs from contracts.md (built; used by compose and the
                                  `--backend http` eval)

Methods here are SYSTEM reads: they do no entitlement. Entitlement and audit live in
claimsense.access.boundary, which is the only caller of this interface.

Source: M1 integrations.md (the three disconnected systems); problem-statement.md ("the adjuster is the
integration layer" across 3 systems); contracts.md sections 1-3 (one method per endpoint below);
DECISIONS.md 2026-12-03 "Integration topology: point-to-point via the boundary for the pilot".
"""
from __future__ import annotations

from typing import Protocol

from ..contracts import (ClaimListItem, ClaimRecord, DecisionAck, DecisionWrite, DocumentContent, DocumentMeta,
                         LinkedClaimSummary, PolicyRecord, RecommendationAck, RecommendationWrite,
                         StoredDecision, StoredRecommendation)


class ClientSystems(Protocol):
    """The interface both backends implement: one method per client-system endpoint in contracts.md."""
    # -- 1. claims management -------------------------------------------------------------
    def get_assignment(self, claim_id: str) -> str:
        """assigned_adjuster only. Lets the boundary check entitlement BEFORE fetching the record."""

    def get_claim(self, claim_id: str) -> ClaimRecord:
        """GET /claims/{claim_id}: the claim record, normalised by the contract."""

    def linked_claims(self, claim: ClaimRecord) -> list[LinkedClaimSummary]:
        """GET /claims?vehicle_vin={vin}&view=summary, excluding the claim itself."""

    def write_recommendation(self, rec: RecommendationWrite) -> RecommendationAck:
        """POST /claims/{id}/recommendations. Idempotent (R1-R8). The co-pilot's only write."""

    def previous_recommendation_id(self, claim_id: str, idempotency_key: str) -> str | None:
        """The recommendation a new write with this key supersedes (stable across replays)."""

    def list_claims(self, assigned_adjuster: str | None) -> list[ClaimListItem]:
        """GET /claims?assigned_adjuster={user}&view=summary (None: every claim). Worklist with derived status."""

    def list_recommendations(self, claim_id: str) -> list[StoredRecommendation]:
        """GET /claims/{claim_id}/recommendations, oldest first."""

    def list_decisions(self, claim_id: str) -> list[StoredDecision]:
        """GET /claims/{claim_id}/decisions, oldest first."""

    def write_decision(self, d: DecisionWrite) -> DecisionAck:
        """POST /claims/{id}/recommendations/{rec_id}/decision. Idempotent (R9-R12). The adjuster's write."""

    # -- 2. policy admin ------------------------------------------------------------------
    def get_policy(self, policy_id: str) -> PolicyRecord:
        """GET /policies/{policy_id}: the policy, with holder names dropped and the status marked untrusted."""

    # -- 3. document store ----------------------------------------------------------------
    def list_documents(self, claim_id: str) -> list[DocumentMeta]:
        """GET /claims/{claim_id}/documents: metadata for each document, including OCR status."""

    def get_document(self, document_id: str) -> DocumentContent:
        """Raises OcrPending unless ocr_status == Completed."""
