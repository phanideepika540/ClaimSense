"""Data access boundary: the ONE door to the client systems.

Every method is caller-scoped:
  1. entitlement is checked in code BEFORE the record is fetched
       user == assigned_adjuster, or role in {claims_manager, siu}
  2. every call writes an AuditRecord (granted or denied)
  3. a refusal raises Forbidden with no claim fields in it
  4. minimisation: only the typed contracts pass (holder names never do)

M3 runs this in-process. M4 moves it into its own service (FastAPI on ECS) and the pipeline
talks to it over HTTP with the user's JWT; the method surface stays the same.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..config import SETTINGS
from ..contracts import (ClaimRecord, DocumentContent, DocumentMeta, LinkedClaimSummary, PolicyRecord,
                         RecommendationAck, RecommendationWrite)
from ..integrations.base import ClientSystems
from ..integrations.errors import BoundaryError, Forbidden, NotFound
from .audit import AuditSink
from .identity import Caller

ELEVATED_ROLES = {"claims_manager", "siu"}


def is_entitled(caller: Caller, assigned_adjuster: str) -> bool:
    return caller.user == assigned_adjuster or bool(ELEVATED_ROLES & set(caller.roles))


@dataclass
class DataAccessBoundary:
    systems: ClientSystems
    audit: AuditSink
    linked_summary_allowed: bool = SETTINGS.linked_summary_allowed

    def _sys(self, caller: Caller):
        """Systems bound to this caller's token (HTTP backend); the fixture backend has no binding."""
        bind = getattr(self.systems, "for_caller", None)
        return bind(caller) if bind else self.systems

    def _log(self, caller: Caller, action: str, resource: str, decision: str, reason: str | None = None):
        self.audit.write(request_id=caller.request_id, user=caller.user, roles=caller.roles,
                         action=action, resource=resource, decision=decision, reason=reason)

    def _require(self, caller: Caller, claim_id: str, action: str, resource: str) -> None:
        try:
            assigned = self._sys(caller).get_assignment(claim_id)
        except NotFound:
            self._log(caller, action, resource, "denied", "not_found")
            raise
        if not is_entitled(caller, assigned):
            self._log(caller, action, resource, "denied", "not assigned adjuster and no elevated role")
            raise Forbidden("You are not entitled to this claim.")

    # ------------------------------------------------------------------ claims
    def check_claim_access(self, caller: Caller, claim_id: str) -> None:
        """Entitlement only (no data). The pipeline calls this first, before anything is fetched."""
        self._require(caller, claim_id, "read_claim", claim_id)

    def read_claim(self, caller: Caller, claim_id: str) -> ClaimRecord:
        self._require(caller, claim_id, "read_claim", claim_id)
        c = self._sys(caller).get_claim(claim_id)
        self._log(caller, "read_claim", claim_id, "granted")
        return c

    def read_linked_claims(self, caller: Caller, claim: ClaimRecord) -> list[LinkedClaimSummary]:
        """Minimal same-VIN summaries (open decision: needs CISO + Compliance sign-off).

        If the decision is declined, only SIU receives them; everyone else gets []."""
        self._require(caller, claim.claim_id, "read_linked_claims", claim.vehicle_vin)
        if not self.linked_summary_allowed and "siu" not in caller.roles:
            self._log(caller, "read_linked_claims", claim.vehicle_vin, "denied", "linked summaries restricted to SIU")
            return []
        out = self._sys(caller).linked_claims(claim)
        self._log(caller, "read_linked_claims", claim.vehicle_vin, "granted")
        return out

    def write_recommendation(self, caller: Caller, rec: RecommendationWrite) -> RecommendationAck:
        self._require(caller, rec.claim_id, "write_recommendation", rec.claim_id)
        try:
            ack = self._sys(caller).write_recommendation(rec)
        except BoundaryError as e:
            self._log(caller, "write_recommendation", rec.claim_id, "denied", e.code)
            raise
        self._log(caller, "write_recommendation", rec.claim_id, "granted",
                  "replay" if not ack.created else None)
        return ack

    def previous_recommendation_id(self, caller: Caller, claim_id: str, idempotency_key: str) -> str | None:
        self._require(caller, claim_id, "read_claim", claim_id)
        return self._sys(caller).previous_recommendation_id(claim_id, idempotency_key)

    # ------------------------------------------------------------------ policy
    def read_policy(self, caller: Caller, claim: ClaimRecord) -> PolicyRecord:
        """Policy is reachable only via a claim the caller is entitled to."""
        self._require(caller, claim.claim_id, "read_policy", claim.policy_id)
        p = self._sys(caller).get_policy(claim.policy_id)
        self._log(caller, "read_policy", claim.policy_id, "granted")
        return p

    # ------------------------------------------------------------------ documents
    def list_documents(self, caller: Caller, claim_id: str) -> list[DocumentMeta]:
        self._require(caller, claim_id, "list_documents", claim_id)
        docs = self._sys(caller).list_documents(claim_id)
        self._log(caller, "list_documents", claim_id, "granted")
        return docs

    def read_document(self, caller: Caller, claim_id: str, document_id: str) -> DocumentContent:
        self._require(caller, claim_id, "read_document", document_id)
        doc = self._sys(caller).get_document(document_id)
        if doc.claim_id != claim_id:                    # a document of another claim never passes
            self._log(caller, "read_document", document_id, "denied", "document belongs to another claim")
            raise Forbidden("Document is not part of this claim.")
        self._log(caller, "read_document", document_id, "granted")
        return doc
