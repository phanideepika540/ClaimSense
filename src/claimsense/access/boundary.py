"""Data access boundary: the ONE door to the client systems.

Every method is caller-scoped:
  1. entitlement is checked in code BEFORE the record is fetched
       read:     user == assigned_adjuster, or role in {claims_manager, siu}
       worklist: your own; claims_manager / siu may list anyone's or all
       decide:   user == assigned_adjuster, or role claims_manager (R9: siu reads, never decides)
  2. every call writes an AuditRecord (granted or denied)
  3. a refusal raises Forbidden with no claim fields in it
  4. minimisation: only the typed contracts pass (holder names never do)

Two ways to run it, same class, same rules:
  * in-process (CI, evals, CLI, tests): the pipeline holds a DataAccessBoundary directly
  * its own service (compose / ECS, CLAIMSENSE_BOUNDARY_URL set): boundary_service/server.py wraps this class
    behind HTTP, re-verifies the user's JWT on every call, and the claimsense container talks to it through
    access/remote_boundary.py, which has the same method surface. The claimsense container then holds no client
    system URLs and no audit sink of its own.

The audit sink lives here and only here: the claimsense container's own `assess_claim` rows come in through
`record()` (DECISIONS.md 2026-12-21 "One audit trail, owned by the boundary service").

Source: DECISIONS.md 2026-11-17 "Access control in code, ahead of the pipeline, keyed on assigned_adjuster" and
2026-12-03 "separate data access boundary service"; contracts.md "Access check first", "Audit every call",
"Minimise"; stakeholders.md "Entitlement model"; architecture.md flows 3-5; success-criteria.md guardrail 1;
risk-register.md #3 (cross-record leakage); CHARTER.md section 8, M4 exit gate "Two-user test recorded; every
call audited". M4 status: runs as its own service in compose (boundary_service); AWS deployment pending.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..config import SETTINGS
from ..contracts import (ClaimListItem, ClaimRecord, DecisionAck, DecisionWrite, DocumentContent, DocumentMeta,
                         LinkedClaimSummary, PolicyRecord, RecommendationAck, RecommendationWrite,
                         StoredDecision, StoredRecommendation)
from ..integrations.base import ClientSystems
from ..integrations.errors import BoundaryError, Forbidden, NotFound, ValidationFailed
from .audit import AuditSink, DynamoAuditSink
from .identity import Caller

ELEVATED_ROLES = {"claims_manager", "siu"}
DECIDING_ROLES = {"claims_manager"}
# Audit actions the claimsense container may record through record(). Every data-access action (read_claim,
# write_decision, ...) is written only by the boundary's own methods, so the app can't forge or hide those rows.
APP_ACTIONS = {"assess_claim"}


def is_entitled(caller: Caller, assigned_adjuster: str) -> bool:
    """May this caller READ the claim? Yes if they are its assigned adjuster or hold claims_manager / siu.
    Source: contracts.md "Access check first"; stakeholders.md entitlement model."""
    return caller.user == assigned_adjuster or bool(ELEVATED_ROLES & set(caller.roles))


def may_decide(caller: Caller, assigned_adjuster: str) -> bool:
    """R9: the assigned adjuster or a claims manager. SIU can read the claim but not decide it."""
    return caller.user == assigned_adjuster or bool(DECIDING_ROLES & set(caller.roles))


@dataclass
class DataAccessBoundary:
    """Wraps the client systems. Every public method checks entitlement first, writes an audit record (granted
    or denied), and returns only typed contract objects."""
    systems: ClientSystems
    audit: AuditSink | DynamoAuditSink
    linked_summary_allowed: bool = SETTINGS.linked_summary_allowed

    def _sys(self, caller: Caller):
        """Systems bound to this caller's token (HTTP backend); the fixture backend has no binding."""
        bind = getattr(self.systems, "for_caller", None)
        return bind(caller) if bind else self.systems

    def _log(self, caller: Caller, action: str, resource: str, decision: str, reason: str | None = None):
        """Write one audit record for this caller (contracts.md "Audit every call")."""
        self.audit.write(request_id=caller.request_id, user=caller.user, roles=caller.roles,
                         action=action, resource=resource, decision=decision, reason=reason)

    def _require(self, caller: Caller, claim_id: str, action: str, resource: str) -> None:
        """The entitlement gate used by every claim-scoped method: look up only the claim's assigned adjuster,
        and if the caller isn't entitled, audit the denial and raise 403 with no claim fields.
        Source: contracts.md "Access check first" (refusal = 403 ErrorBody with no claim fields);
        architecture.md flow 5; success-criteria.md guardrail 1."""
        try:
            assigned = self._sys(caller).get_assignment(claim_id)
        except NotFound:
            self._log(caller, action, resource, "denied", "not_found")
            raise
        if not is_entitled(caller, assigned):
            self._log(caller, action, resource, "denied", "not assigned adjuster and no elevated role")
            raise Forbidden("You are not entitled to this claim.")

    # ------------------------------------------------------------------ the app's own audit rows
    def record(self, caller: Caller, action: str, resource: str, decision: str, reason: str | None = None) -> None:
        """Write an audit row for an action the app itself took (today only `assess_claim`), so one trail holds
        every row of a request. Only APP_ACTIONS are accepted: data-access rows come from this class alone.
        Source: DECISIONS.md 2026-12-21 "One audit trail, owned by the boundary service"; contracts.md "Audit
        every call"; success-criteria.md guardrail 1 (refusals in the audit trail)."""
        if action not in APP_ACTIONS:
            raise ValidationFailed(f"action {action!r} can't be recorded by the app")
        self._log(caller, action, resource, decision, reason)

    def audit_trail(self, request_id: str | None = None, claim_id: str | None = None):
        """The audit rows for one request or one claim (dev /dev/audit and the two-user test)."""
        return self.audit.trail(request_id=request_id, claim_id=claim_id)

    # ------------------------------------------------------------------ claims
    def check_claim_access(self, caller: Caller, claim_id: str) -> None:
        """Entitlement only (no data). The pipeline calls this first, before anything is fetched."""
        self._require(caller, claim_id, "read_claim", claim_id)

    def read_claim(self, caller: Caller, claim_id: str) -> ClaimRecord:
        """Return the claim record after the entitlement check; audited. contracts.md section 1 GET /claims/{id}."""
        self._require(caller, claim_id, "read_claim", claim_id)
        c = self._sys(caller).get_claim(claim_id)
        self._log(caller, "read_claim", claim_id, "granted")
        return c

    def read_linked_claims(self, caller: Caller, claim: ClaimRecord) -> list[LinkedClaimSummary]:
        """Minimal same-VIN summaries (open decision: needs CISO + Compliance sign-off).

        If the decision is declined, only SIU receives them; everyone else gets [].

        Source: contracts.md "Open decision: linked claims and entitlement"; DECISIONS.md 2026-12-03 "OPEN:
        linked-claim summaries across adjusters"; data-findings.md F5 (same-VIN claims are only suspicious
        together: BMW 2968 -> 1873, Tesla 3187 -> 2092); problem-statement.md "Linked claims are invisible"."""
        self._require(caller, claim.claim_id, "read_linked_claims", claim.vehicle_vin)
        if not self.linked_summary_allowed and "siu" not in caller.roles:
            self._log(caller, "read_linked_claims", claim.vehicle_vin, "denied", "linked summaries restricted to SIU")
            return []
        out = self._sys(caller).linked_claims(claim)
        self._log(caller, "read_linked_claims", claim.vehicle_vin, "granted")
        return out

    def write_recommendation(self, caller: Caller, rec: RecommendationWrite) -> RecommendationAck:
        """The co-pilot's only write: POST the recommendation as the caller; audited as granted (or "replay"
        when the same key returns the original ack, R2) or denied with the error code.
        Source: contracts.md section 1 "The co-pilot's only write", R1-R8; architecture.md flow 10."""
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
        """The id the next recommendation must supersede: the claim's latest, or None for the first.
        If this key was already written, the value it used (so a replay sends the same body). contracts.md R4/R8."""
        self._require(caller, claim_id, "read_claim", claim_id)
        return self._sys(caller).previous_recommendation_id(claim_id, idempotency_key)

    # ------------------------------------------------------------------ worklist, history, decisions
    def list_claims(self, caller: Caller, assigned_to: str | None) -> list[ClaimListItem]:
        """An adjuster sees only their own list. claims_manager / siu: anyone's, or all (assigned_to=None).
        The adjuster console's worklist. Source: contracts.md section 1 GET /claims?assigned_adjuster=;
        architecture.md "Box by box" (Web UI = adjuster console); risk-register.md #3 (no seeing other
        adjusters' workloads)."""
        resource = f"assigned_adjuster={assigned_to}" if assigned_to else "all"
        elevated = bool(ELEVATED_ROLES & set(caller.roles))
        if not elevated and assigned_to != caller.user:
            self._log(caller, "list_claims", resource, "denied", "adjusters may list only their own claims")
            raise Forbidden("You may list only your own claims.")
        items = self._sys(caller).list_claims(assigned_to)
        self._log(caller, "list_claims", resource, "granted")
        return items

    def read_recommendation_history(self, caller: Caller, claim_id: str
                                    ) -> tuple[list[StoredRecommendation], list[StoredDecision]]:
        """Every recommendation and every decision stored for the claim, oldest first (the console's history).
        Source: contracts.md section 1 (GET .../recommendations, GET .../decisions), R4, R12."""
        self._require(caller, claim_id, "read_recommendations", claim_id)
        sysm = self._sys(caller)
        recs, decs = sysm.list_recommendations(claim_id), sysm.list_decisions(claim_id)
        self._log(caller, "read_recommendations", claim_id, "granted")
        return recs, decs

    def check_may_decide(self, caller: Caller, claim_id: str, resource: str) -> None:
        """R9, before anything else about a decision is read or validated."""
        try:
            assigned = self._sys(caller).get_assignment(claim_id)
        except NotFound:
            self._log(caller, "write_decision", resource, "denied", "not_found")
            raise
        if not may_decide(caller, assigned):
            self._log(caller, "write_decision", resource, "denied", "not assigned adjuster or claims manager")
            raise Forbidden("Only the assigned adjuster or a claims manager may decide this recommendation.")

    def log_decision_refused(self, caller: Caller, resource: str, reason: str) -> None:
        """R12: a decision refused before it reached the claims system (e.g. R11) is still audited."""
        self._log(caller, "write_decision", resource, "denied", reason[:200])

    def write_decision(self, caller: Caller, d: DecisionWrite) -> DecisionAck:
        """The adjuster's write: confirm or override. Checks R9 (who may decide, and decided_by must be the
        caller), then posts it; audited either way with "CONFIRMED X->Y" (R12).
        Source: contracts.md R9-R12; success-criteria.md criterion 3; architecture.md flow 12."""
        resource =f"{d.claim_id}/{d.recommendation_id}"
        self.check_may_decide(caller, d.claim_id, resource)
        if d.decided_by != caller.user:                                                           # R9
            self._log(caller, "write_decision", resource, "denied", "decided_by is not the caller")
            raise Forbidden("decided_by must be the caller.")
        try:
            ack = self._sys(caller).write_decision(d)
        except BoundaryError as e:
            self._log(caller, "write_decision", resource, "denied", f"{e.code}: {e.message}"[:200])
            raise
        self._log(caller, "write_decision", resource, "granted",                                  # R12
                  f"{d.decision} {d.recommended_outcome}->{d.final_outcome}" + (" (replay)" if not ack.created else ""))
        return ack

    # ------------------------------------------------------------------ policy
    def read_policy(self, caller: Caller, claim: ClaimRecord) -> PolicyRecord:
        """Policy is reachable only via a claim the caller is entitled to. Holder names are already dropped by
        the contract (contracts.md "Minimise"; section 2 policy_status renamed policy_status_untrusted)."""
        self._require(caller, claim.claim_id, "read_policy", claim.policy_id)
        p = self._sys(caller).get_policy(claim.policy_id)
        self._log(caller, "read_policy", claim.policy_id, "granted")
        return p

    # ------------------------------------------------------------------ documents
    def list_documents(self, caller: Caller, claim_id: str) -> list[DocumentMeta]:
        """Document metadata for the claim, including OCR status (contracts.md section 3)."""
        self._require(caller, claim_id, "list_documents", claim_id)
        docs = self._sys(caller).list_documents(claim_id)
        self._log(caller, "list_documents", claim_id, "granted")
        return docs

    def read_document(self, caller: Caller, claim_id: str, document_id: str) -> DocumentContent:
        """One document's text (only exists when OCR is Completed), refused if it belongs to another claim.
        Source: contracts.md section 3; risk-register.md #3; DECISIONS.md 2026-11-17 "Pending-OCR documents are
        treated as missing evidence"."""
        self._require(caller, claim_id, "read_document", document_id)
        doc = self._sys(caller).get_document(document_id)
        if doc.claim_id != claim_id:                    # a document of another claim never passes
            self._log(caller, "read_document", document_id, "denied", "document belongs to another claim")
            raise Forbidden("Document is not part of this claim.")
        self._log(caller, "read_document", document_id, "granted")
        return doc
