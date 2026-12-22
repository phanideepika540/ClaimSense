"""RemoteBoundary: the DataAccessBoundary's method surface, over HTTP to the boundary service.

The claimsense container uses this when CLAIMSENSE_BOUNDARY_URL is set (compose, ECS). pipeline.py, writer.py,
decisions.py and api/server.py call it exactly as they call the in-process DataAccessBoundary; only the transport
differs. It holds no client-system URLs and no audit sink: entitlement, audit and the calls to the three client
systems all happen inside the boundary service.

Rules applied here:
  * every call carries the user's own JWT (Authorization: Bearer) and the X-Request-Id; the boundary service
    re-verifies the token and takes the identity from it, never from this side (architecture.md flow 3)
  * responses are parsed through the strict contracts, the same as the HTTP backend does
  * ErrorBody codes come back as the same typed errors (Forbidden, NotFound, StaleSupersedes, ...), so callers
    can't tell a remote boundary from a local one
  * reads retry on connection errors / 408 / 429 / 5xx (max 3 attempts); writes do not retry here: writer.py and
    decisions.py retry them with the same Idempotency-Key (contracts.md R7)

Source: DECISIONS.md 2026-12-03 "separate data access boundary service" and 2026-12-21 "One audit trail, owned by
the boundary service"; architecture.md flows 3-5; contracts.md "Caller identity" and "Errors on every endpoint";
CHARTER.md section 8, M4 "Integration and access control".
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

import requests

from ..contracts import (AuditRecord, ClaimListItem, ClaimRecord, DecisionAck, DecisionWrite, DocumentContent,
                         DocumentMeta, LinkedClaimSummary, PolicyRecord, RecommendationAck, RecommendationWrite,
                         StoredDecision, StoredRecommendation)
from ..integrations.errors import BoundaryError, Unauthenticated, UpstreamError
from ..integrations.http_backend import BACKOFF_S, RETRY_STATUS, _raise_for
from .identity import Caller


@dataclass
class RemoteBoundary:
    """Same public methods as DataAccessBoundary; each one is one HTTP call to the boundary service."""
    base_url: str
    timeout: tuple[float, float] = (3.0, 30.0)                    # connect, read
    sleep: Callable[[float], None] = time.sleep
    session: requests.Session = field(default_factory=requests.Session)

    # ------------------------------------------------------------------ transport
    def _headers(self, caller: Caller) -> dict:
        """The user's token and the request id; no token means no call (401), as in the HTTP backend."""
        if not caller.token:
            raise Unauthenticated("no user token to forward")
        return {"Authorization": f"Bearer {caller.token}", "X-Request-Id": caller.request_id}

    def _call(self, caller: Caller, method: str, path: str, *, params: dict | None = None, body=None):
        """One request to the boundary service. GETs retry transient failures; POSTs make one attempt.
        Error responses become the typed error their ErrorBody code names."""
        url = self.base_url.rstrip("/") + path
        retry = method == "GET"
        last: Exception | None = None
        for wait in ((0.0,) + BACKOFF_S[:2] if retry else (0.0,)):
            if wait:
                self.sleep(wait)
            try:
                r = self.session.request(method, url, params=params, json=body, headers=self._headers(caller),
                                         timeout=self.timeout)
            except requests.RequestException as e:
                last = UpstreamError(f"{type(e).__name__} calling the boundary service")
                continue
            if retry and r.status_code in RETRY_STATUS:
                try:
                    _raise_for(r)
                except BoundaryError as e:
                    last = e
                continue
            if r.status_code >= 400:
                _raise_for(r)
            return r.json() if r.content else None
        raise last  # type: ignore[misc]

    # ------------------------------------------------------------------ the app's own audit rows
    def record(self, caller: Caller, action: str, resource: str, decision: str, reason: str | None = None) -> None:
        """Send an `assess_claim` row to the one audit trail. User, roles and request id are taken by the boundary
        service from the verified token and header, not from this body."""
        self._call(caller, "POST", "/v1/audit", body={"action": action, "resource": resource,
                                                      "decision": decision, "reason": reason})

    def audit_trail(self, request_id: str | None = None, claim_id: str | None = None) -> list[AuditRecord]:
        """Dev only: the boundary service's /dev/audit (no user token; that route exists only with dev endpoints on)."""
        params = {k: v for k, v in (("request_id", request_id), ("claim_id", claim_id)) if v}
        r = self.session.get(self.base_url.rstrip("/") + "/dev/audit", params=params, timeout=self.timeout)
        if r.status_code >= 400:
            _raise_for(r)
        return [AuditRecord(**x) for x in r.json()]

    # ------------------------------------------------------------------ claims
    def check_claim_access(self, caller: Caller, claim_id: str) -> None:
        """Entitlement only (no data): 204 or the refusal."""
        self._call(caller, "GET", f"/v1/claims/{claim_id}/access")

    def read_claim(self, caller: Caller, claim_id: str) -> ClaimRecord:
        """The claim record after the boundary's entitlement check."""
        return ClaimRecord(**self._call(caller, "GET", f"/v1/claims/{claim_id}"))

    def read_linked_claims(self, caller: Caller, claim: ClaimRecord) -> list[LinkedClaimSummary]:
        """Same-VIN summaries. Only the claim id is sent: the service takes the VIN from the claims system."""
        return [LinkedClaimSummary(**x) for x in self._call(caller, "GET", f"/v1/claims/{claim.claim_id}/linked")]

    def write_recommendation(self, caller: Caller, rec: RecommendationWrite) -> RecommendationAck:
        """The co-pilot's only write; one attempt (writer.py retries with the same key)."""
        return RecommendationAck(**self._call(caller, "POST", f"/v1/claims/{rec.claim_id}/recommendations",
                                              body=rec.model_dump(mode="json")))

    def previous_recommendation_id(self, caller: Caller, claim_id: str, idempotency_key: str) -> str | None:
        """The id the next recommendation must supersede (R4/R8)."""
        return self._call(caller, "GET", f"/v1/claims/{claim_id}/recommendations/previous",
                          params={"idempotency_key": idempotency_key})["recommendation_id"]

    # ------------------------------------------------------------------ worklist, history, decisions
    def list_claims(self, caller: Caller, assigned_to: str | None) -> list[ClaimListItem]:
        """The worklist: one adjuster's claims, or every claim when assigned_to is None (elevated roles only)."""
        params = {"assigned_to": assigned_to} if assigned_to else {"all": "true"}
        return [ClaimListItem(**x) for x in self._call(caller, "GET", "/v1/claims", params=params)]

    def read_recommendation_history(self, caller: Caller, claim_id: str
                                    ) -> tuple[list[StoredRecommendation], list[StoredDecision]]:
        """Every recommendation and decision for the claim, oldest first."""
        j = self._call(caller, "GET", f"/v1/claims/{claim_id}/history")
        return ([StoredRecommendation(**x) for x in j["recommendations"]],
                [StoredDecision(**x) for x in j["decisions"]])

    def check_may_decide(self, caller: Caller, claim_id: str, resource: str) -> None:
        """R9 before anything else about a decision: 204 or the refusal."""
        self._call(caller, "POST", f"/v1/claims/{claim_id}/decision-access", body={"resource": resource})

    def log_decision_refused(self, caller: Caller, resource: str, reason: str) -> None:
        """R12: a decision refused before it reached the claims system is still audited."""
        claim_id = resource.split("/", 1)[0]
        self._call(caller, "POST", f"/v1/claims/{claim_id}/decision-refused",
                   body={"resource": resource, "reason": reason[:200]})

    def write_decision(self, caller: Caller, d: DecisionWrite) -> DecisionAck:
        """The adjuster's write; one attempt (decisions.py retries with the same key)."""
        return DecisionAck(**self._call(caller, "POST", f"/v1/claims/{d.claim_id}/decisions",
                                        body=d.model_dump(mode="json")))

    # ------------------------------------------------------------------ policy and documents
    def read_policy(self, caller: Caller, claim: ClaimRecord) -> PolicyRecord:
        """The claim's policy. Only the claim id is sent: the service looks up which policy belongs to it."""
        return PolicyRecord(**self._call(caller, "GET", f"/v1/claims/{claim.claim_id}/policy"))

    def list_documents(self, caller: Caller, claim_id: str) -> list[DocumentMeta]:
        """Document metadata, including OCR status."""
        return [DocumentMeta(**m) for m in self._call(caller, "GET", f"/v1/claims/{claim_id}/documents")]

    def read_document(self, caller: Caller, claim_id: str, document_id: str) -> DocumentContent:
        """One document's text (OCR Completed only); refused if it belongs to another claim."""
        return DocumentContent(**self._call(caller, "GET", f"/v1/claims/{claim_id}/documents/{document_id}"))
