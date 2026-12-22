"""The three client systems over REST, per M2-design/contracts/contracts.md.

Runs against the mock systems (`python -m mock_systems`) today and the client's systems (or their
sandbox) later: only the three base URLs change.

  claims management   GET  /claims/{claim_id}                         -> ClaimRecord
                      GET  /claims?vehicle_vin={vin}&view=summary     -> list[LinkedClaimSummary]
                      GET  /claims/{claim_id}/recommendations         -> stored recommendations
                      POST /claims/{claim_id}/recommendations         -> RecommendationAck  (Idempotency-Key)
                      GET  /claims?assigned_adjuster={u}&view=summary -> list[ClaimListItem]
                      GET  /claims/{claim_id}/decisions               -> list[StoredDecision]
                      POST /claims/{claim_id}/recommendations/{rec}/decision -> DecisionAck (Idempotency-Key)
  policy admin        GET  /policies/{policy_id}                      -> PolicyRecord (holder names dropped here)
  document store      GET  /claims/{claim_id}/documents               -> list[DocumentMeta]
                      GET  /documents/{document_id}                   -> DocumentContent | 409 ocr_pending

Rules applied here (the adapter edge):
  * calls AS the user: the caller's bearer token + X-Request-Id on every request (for_caller)
  * ErrorBody codes -> integrations.errors
  * reads retry on connection errors / 408 / 429 / 5xx, max 3 attempts (waits 0.5 s, then 1 s);
    the writes do NOT retry here - writer.py and decisions.py retry them with the same Idempotency-Key (R7)
  * every response is parsed through the strict contracts (extra="forbid" catches drift)

Source: contracts.md "Rules that apply to every call" (caller identity, strict models, normalise at the edge,
minimise), R7, and the ErrorBody codes; M1 integrations.md; architecture.md flows 3-4, 10 and 12.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from typing import Callable

import requests

from ..contracts import (ClaimListItem, ClaimRecord, DecisionAck, DecisionWrite, DocumentContent, DocumentMeta,
                         LinkedClaimSummary, PolicyRecord, RecommendationAck, RecommendationWrite,
                         StoredDecision, StoredRecommendation)
from .errors import (BoundaryError, Conflict, Forbidden, NotFound, OcrPending, RateLimited,
                     StaleSupersedes, Unauthenticated, UpstreamError, ValidationFailed)

_BY_CODE = {"unauthenticated": Unauthenticated, "forbidden": Forbidden, "not_found": NotFound,
            "conflict": Conflict, "ocr_pending": OcrPending, "rate_limited": RateLimited,
            "upstream_error": UpstreamError}
RETRY_STATUS = {408, 429, 500, 502, 503, 504}
BACKOFF_S = (0.5, 1.0, 2.0)


def _raise_for(resp: requests.Response) -> None:
    """Turn an error response's ErrorBody code into the matching typed error (contracts.md ErrorBody codes).
    A conflict whose message starts with stale_supersedes becomes StaleSupersedes (R8); unknown 5xx -> UpstreamError."""
    try:
        body = resp.json()
        code, msg = body.get("code", ""), body.get("message", "")
    except ValueError:
        code, msg = "", resp.text[:200]
    if code == "validation_error":
        raise ValidationFailed(msg)
    if code == "conflict" and msg.startswith(StaleSupersedes.PREFIX):
        raise StaleSupersedes(msg)
    cls = _BY_CODE.get(code) or (UpstreamError if resp.status_code >= 500 else BoundaryError)
    raise cls(msg or f"HTTP {resp.status_code}")


@dataclass
class HttpClientSystems:
    """Implements integrations.base.ClientSystems over REST. One instance per process; `for_caller` makes a
    per-request copy carrying that user's token and request id."""
    claims_url: str
    policy_url: str
    documents_url: str
    bearer_token: str = ""
    request_id: str = ""
    timeout: tuple[float, float] = (3.0, 20.0)                      # connect, read
    sleep: Callable[[float], None] = time.sleep
    session: requests.Session = field(default_factory=requests.Session)
    write_calls: list[str] = field(default_factory=list)            # shared across for_caller copies
    rows: list[dict] = field(default_factory=list)                  # what this process wrote

    def for_caller(self, caller) -> "HttpClientSystems":
        """A view of the systems bound to one user's token. The boundary calls this per request."""
        return replace(self, bearer_token=caller.token, request_id=caller.request_id)

    # ------------------------------------------------------------------ transport
    def _headers(self, extra: dict | None = None) -> dict:
        """Authorization: Bearer <the user's token> and X-Request-Id on every request; no token -> 401.
        Source: contracts.md "Caller identity" (no standing service account); architecture.md flow 3."""
        if not self.bearer_token:
            raise Unauthenticated("no user token to forward")
        return {"Authorization": f"Bearer {self.bearer_token}", "X-Request-Id": self.request_id or "req-none",
                **(extra or {})}

    def _get(self, base: str, path: str, params: dict | None = None):
        """GET with retries, used by every read on all three systems: retry connection errors and
        408/429/5xx, max 3 attempts (waits 0.5 s, 1 s); any other 4xx fails at once as its typed error.
        Source: contracts.md R7 (applied to reads too); risk-register.md #5 (throttling during 150-case runs)."""
        last: Exception | None = None
        for wait in (0.0,) + BACKOFF_S[:2]:
            if wait:
                self.sleep(wait)
            try:
                r = self.session.get(base + path, params=params, headers=self._headers(), timeout=self.timeout)
            except requests.RequestException as e:
                last = UpstreamError(f"{type(e).__name__} calling {base}")
                continue
            if r.status_code in RETRY_STATUS:
                try:
                    _raise_for(r)
                except BoundaryError as e:
                    last = e
                continue
            if r.status_code >= 400:
                _raise_for(r)
            return r.json()
        raise last  # type: ignore[misc]

    # ------------------------------------------------------------------ 1. claims management
    def get_claim(self, claim_id: str) -> ClaimRecord:
        """GET /claims/{claim_id}, parsed through the strict ClaimRecord contract."""
        return ClaimRecord(**self._get(self.claims_url, f"/claims/{claim_id}"))

    def get_assignment(self, claim_id: str) -> str:
        """The claim's assigned adjuster, for the boundary's entitlement check."""
        # The claims API has no assignment-only endpoint; the record is read here, inside the boundary,
        # and nothing from it is released unless the entitlement check passes.
        return self.get_claim(claim_id).assigned_adjuster

    def linked_claims(self, claim: ClaimRecord) -> list[LinkedClaimSummary]:
        """GET /claims?vehicle_vin=&view=summary: other claims on the same VIN (data-findings.md F5)."""
        rows =self._get(self.claims_url, "/claims", {"vehicle_vin": claim.vehicle_vin, "view": "summary"})
        return [LinkedClaimSummary(**x) for x in rows if x["claim_id"] != claim.claim_id]

    def write_recommendation(self, rec: RecommendationWrite) -> RecommendationAck:
        """POST /claims/{id}/recommendations with the Idempotency-Key header, one attempt (writer.py retries).
        The claims system applies R2/R3/R8. Source: contracts.md section 1, R1-R8."""
        self.write_calls.append("POST /claims/{id}/recommendations")
        body = rec.model_dump(mode="json")
        try:
            r = self.session.post(f"{self.claims_url}/claims/{rec.claim_id}/recommendations", json=body,
                                  headers=self._headers({"Idempotency-Key": rec.idempotency_key}),
                                  timeout=self.timeout)
        except requests.RequestException as e:
            raise UpstreamError(f"{type(e).__name__} writing recommendation") from None
        if r.status_code >= 400:
            _raise_for(r)
        ack = RecommendationAck(**r.json())
        if ack.created:
            self.rows.append({"recommendation_id": ack.recommendation_id, **body})
        return ack

    def previous_recommendation_id(self, claim_id: str, idempotency_key: str) -> str | None:
        """What a write with this key should supersede (same logic as the fixture backend; R2, R4, R8)."""
        rows = self._get(self.claims_url, f"/claims/{claim_id}/recommendations")
        for r in rows:
            if r["idempotency_key"] == idempotency_key:
                return r["supersedes"]
        return rows[-1]["recommendation_id"] if rows else None

    def list_claims(self, assigned_adjuster: str | None) -> list[ClaimListItem]:
        """GET /claims?assigned_adjuster=&view=summary (or every claim): the console worklist."""
        params ={"view": "summary", **({"assigned_adjuster": assigned_adjuster} if assigned_adjuster else {})}
        return [ClaimListItem(**x) for x in self._get(self.claims_url, "/claims", params)]

    def list_recommendations(self, claim_id: str) -> list[StoredRecommendation]:
        """GET /claims/{id}/recommendations, oldest first (R4)."""
        return [StoredRecommendation(**x) for x in self._get(self.claims_url, f"/claims/{claim_id}/recommendations")]

    def list_decisions(self, claim_id: str) -> list[StoredDecision]:
        """GET /claims/{id}/decisions, oldest first (R12)."""
        return [StoredDecision(**x) for x in self._get(self.claims_url, f"/claims/{claim_id}/decisions")]

    def write_decision(self, d: DecisionWrite) -> DecisionAck:
        """POST .../recommendations/{rec}/decision with the Idempotency-Key header, one attempt. No retry here:
        decisions.py retries transient errors with the same key. Source: contracts.md R9-R12."""
        self.write_calls.append("POST /claims/{id}/recommendations/{rec_id}/decision")
        try:
            r = self.session.post(f"{self.claims_url}/claims/{d.claim_id}/recommendations/{d.recommendation_id}/decision",
                                  json=d.model_dump(mode="json"),
                                  headers=self._headers({"Idempotency-Key": d.idempotency_key}), timeout=self.timeout)
        except requests.RequestException as e:
            raise UpstreamError(f"{type(e).__name__} writing decision") from None
        if r.status_code >= 400:
            _raise_for(r)
        return DecisionAck(**r.json())

    # ------------------------------------------------------------------ 2. policy admin
    def get_policy(self, policy_id: str) -> PolicyRecord:
        """GET /policies/{id}. from_source drops holder names and renames policy_status to
        policy_status_untrusted (contracts.md section 2; data-findings.md F1: the status field is stale)."""
        return PolicyRecord.from_source(self._get(self.policy_url, f"/policies/{policy_id}"))

    # ------------------------------------------------------------------ 3. document store
    def list_documents(self, claim_id: str) -> list[DocumentMeta]:
        """GET /claims/{id}/documents: metadata including OCR status (contracts.md section 3)."""
        return [DocumentMeta(**m) for m in self._get(self.documents_url, f"/claims/{claim_id}/documents")]

    def get_document(self, document_id: str) -> DocumentContent:
        """GET /documents/{id}: text only when OCR is Completed, else 409 ocr_pending (contracts.md section 3)."""
        return DocumentContent(**self._get(self.documents_url, f"/documents/{document_id}"))
