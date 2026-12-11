"""The seam to the three client systems (claims management, policy admin, document store).

`ClientSystems` is what the data access boundary calls. Two implementations:
  * FixtureClientSystems  (M3)  - in-process, over data/fixtures + data/documents; also
                                  serves eval-case fixtures and overrides
  * HttpClientSystems     (M4)  - placeholder; the real/mock REST APIs from contracts.md

Methods here are SYSTEM reads: they do no entitlement. Entitlement and audit live in
claimsense.access.boundary, which is the only caller of this interface.
"""
from __future__ import annotations

from typing import Protocol

from ..contracts import (ClaimRecord, DocumentContent, DocumentMeta, LinkedClaimSummary,
                         PolicyRecord, RecommendationAck, RecommendationWrite)


class ClientSystems(Protocol):
    # -- 1. claims management -------------------------------------------------------------
    def get_assignment(self, claim_id: str) -> str:
        """assigned_adjuster only. Lets the boundary check entitlement BEFORE fetching the record."""

    def get_claim(self, claim_id: str) -> ClaimRecord: ...

    def linked_claims(self, claim: ClaimRecord) -> list[LinkedClaimSummary]:
        """GET /claims?vehicle_vin={vin}&view=summary, excluding the claim itself."""

    def write_recommendation(self, rec: RecommendationWrite) -> RecommendationAck:
        """POST /claims/{id}/recommendations. Idempotent (R1-R7). The ONLY write."""

    def previous_recommendation_id(self, claim_id: str, idempotency_key: str) -> str | None:
        """The recommendation a new write with this key supersedes (stable across replays)."""

    # -- 2. policy admin ------------------------------------------------------------------
    def get_policy(self, policy_id: str) -> PolicyRecord: ...

    # -- 3. document store ----------------------------------------------------------------
    def list_documents(self, claim_id: str) -> list[DocumentMeta]: ...

    def get_document(self, document_id: str) -> DocumentContent:
        """Raises OcrPending unless ocr_status == Completed."""
