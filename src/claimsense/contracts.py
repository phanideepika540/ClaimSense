"""Typed input/output contracts for the three ClaimSense client systems.

Systems (all synthetic; served by mock services built from the fixtures):
  1. Claims management   GET  /claims/{claim_id}
                         GET  /claims?vehicle_vin=...       (linked-claim summaries)
                         GET  /claims?assigned_adjuster=...  (the adjuster's worklist)
                         GET  /claims/{claim_id}/recommendations
                         POST /claims/{claim_id}/recommendations   <- the co-pilot's write
                         GET  /claims/{claim_id}/decisions
                         POST /claims/{claim_id}/recommendations/{rec_id}/decision  <- the adjuster's
                              confirm/override (R9-R12); never touches claim_status or payments
  2. Policy admin        GET  /policies/{policy_id}
  3. Document store      GET  /claims/{claim_id}/documents
                         GET  /documents/{document_id}

Rules every contract follows
  * Every request carries `Authorization: Bearer <user JWT>` and `X-Request-Id`.
    The co-pilot calls on behalf of the requesting user; it has no standing access.
  * Adapters normalise source formats (M/D/YYYY dates, "Yes"/"No", "N/A") at the
    boundary, so nothing downstream ever parses a raw string.
  * Models are strict (`extra="forbid"`): an unexpected field is an error, not a
    silent pass-through. This is how upstream schema drift gets caught.
  * Data minimisation: fields the pipeline does not need are dropped in the
    adapter (policy holder names are never read past the boundary).

Pydantic v2. Single source of truth: the app, the mock systems, the evals and the data scripts all
import from here. `python scripts/validate_fixtures.py` checks every fixture row and regenerates the
JSON Schemas in M2-design/contracts/schemas/ (documented in M2-design/contracts/contracts.md).

Source: M2 contracts.md (every rule and R1-R12 below); M1 integrations.md (the three systems and join keys);
data-findings.md F1 (stale policy_status), F7 (stated vs evidence), F8 (metadata only); architecture.md flows 3-4.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from enum import Enum
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# --------------------------------------------------------------------------- #
# Shared types
# --------------------------------------------------------------------------- #

ClaimId = Annotated[str, Field(pattern=r"^CLM-\d{4}-\d{4}$", examples=["CLM-2024-1873"])]
PolicyId = Annotated[str, Field(pattern=r"^POL-[A-Z]{3}-\d{5}$", examples=["POL-TXA-88113"])]
DocumentId = Annotated[str, Field(pattern=r"^DOC-\d{5}$", examples=["DOC-00003"])]
Vin = Annotated[str, Field(pattern=r"^[A-HJ-NPR-Z0-9]{17}$", examples=["WBA7J2C09PCK55832"])]
UserId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]{1,31}$", examples=["carol"])]
Usd = Annotated[int, Field(ge=0, description="Whole US dollars. Money is never a float.")]


class Strict(BaseModel):
    """Base for every contract: an unexpected field fails (catches upstream schema drift), values are frozen, and
    strings are trimmed. contracts.md "Strict models"."""
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


def _yes_no(v):
    """"Yes"/"No" from the source systems -> True/False (contracts.md "Normalise at the edge")."""
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in ("yes", "y", "true"):
        return True
    if s in ("no", "n", "false"):
        return False
    raise ValueError(f"expected Yes/No, got {v!r}")


def _us_date(v):
    """Claims system emits incident_date as M/D/YYYY; everything else is ISO."""
    if isinstance(v, date):
        return v
    s = str(v).strip()
    if "/" in s:
        m, d, y = (int(p) for p in s.split("/"))
        return date(y, m, d)
    return date.fromisoformat(s)


def _na_to_none(v):
    """"N/A" (no such coverage) -> None, otherwise an integer dollar amount (contracts.md "Normalise at the edge")."""
    if v is None:
        return None
    return None if str(v).strip().upper() in ("N/A", "NA", "") else int(v)


class ErrorBody(Strict):
    """Returned on every non-2xx. A 403 carries NO claim fields, by contract."""
    code: Literal["unauthenticated", "forbidden", "not_found", "conflict",
                  "rate_limited", "ocr_pending", "upstream_error", "validation_error"]
    message: str = Field(max_length=300)
    request_id: str


# --------------------------------------------------------------------------- #
# 1. Claims management
# --------------------------------------------------------------------------- #

class ClaimStatus(str, Enum):
    """The claims system's own status. Read-only to ClaimSense: nothing here can write it (contracts.md R5)."""
    APPROVED = "Approved"
    UNDER_INVESTIGATION = "Under Investigation"
    PENDING_REVIEW = "Pending Review"
    ESCALATED = "Escalated"


class ClaimRecord(Strict):
    """GET /claims/{claim_id} -> 200 ClaimRecord | 401 | 403 | 404 (ErrorBody)."""
    claim_id: ClaimId
    policy_id: PolicyId
    vehicle_vin: Vin
    vehicle_year: int = Field(ge=1980, le=2030)
    vehicle_make: str = Field(min_length=1, max_length=40)
    vehicle_model: str = Field(min_length=1, max_length=40)
    vehicle_acv_usd: Usd
    incident_date: date
    incident_type: str = Field(min_length=1, max_length=60)
    incident_description: str = Field(max_length=2000, description="Untrusted free text.")
    damage_description: str = Field(max_length=2000, description="Untrusted free text.")
    repair_estimate_usd: Usd = Field(description="As stated on the claim; may lack a supporting estimate document.")
    injuries_reported: bool
    police_report_filed: bool = Field(description="As stated; a POLICE_REPORT document may still be missing.")
    assigned_adjuster: UserId = Field(description="Drives entitlement. Read by code only.")
    prior_claims_12mo: int = Field(ge=0)
    fraud_risk_score: float = Field(ge=0.0, le=1.0, description="One cited signal, never a trigger.")
    claim_status: ClaimStatus = Field(description="Read-only to the co-pilot; never written.")
    created_at: datetime

    @field_validator("incident_date", mode="before")
    @classmethod
    def _norm_date(cls, v):
        """Parse the claims system's M/D/YYYY date."""
        return _us_date(v)

    @field_validator("injuries_reported", "police_report_filed", mode="before")
    @classmethod
    def _norm_bool(cls, v):
        """Parse Yes/No."""
        return _yes_no(v)


class LinkedClaimSummary(Strict):
    """GET /claims?vehicle_vin={vin}&view=summary -> 200 list[LinkedClaimSummary].

    Minimal fields only: enough for code to compute days-between and the
    repair/ACV ratio, never the other claim's narrative or claimant details.
    Exposing this for a claim assigned to someone else is an open decision
    (see contracts.md, 'Linked claims and entitlement')."""
    claim_id: ClaimId
    policy_id: PolicyId
    incident_date: date
    incident_type: str
    repair_estimate_usd: Usd
    vehicle_acv_usd: Usd

    @field_validator("incident_date", mode="before")
    @classmethod
    def _norm_date(cls, v):
        return _us_date(v)


Outcome = Literal["APPROVE", "FLAG", "ROUTE", "DENY"]


class Citation(Strict):
    """One citation stored with a recommendation (problem-statement.md "Judgment isn't recorded": now it is)."""
    kind: Literal["clause", "document", "linked_claim"]
    ref: str = Field(description="Clause ID (CLS-*), document ID (DOC-*) or claim ID (CLM-*).")
    quote: Optional[str] = Field(default=None, max_length=400)


class RecommendationWrite(Strict):
    """POST /claims/{claim_id}/recommendations   (the ONLY write to a client system)

    Headers: Authorization, X-Request-Id, Idempotency-Key (= idempotency_key below).

    Idempotency rules
      R1  Key = sha256(claim_id | run_id | pipeline_version). run_id is the CI
          eval_run_id, or the assessment request ID for a live request.
      R2  Same key + same body hash  -> 200 with the ORIGINAL ack (created=false).
          No second row is written. Safe to retry on timeout or 5xx.
      R3  Same key + different body  -> 409 conflict. Nothing is written.
      R4  Writes are append-only. A new run produces a new key and a new row
          that `supersedes` the previous recommendation; nothing is overwritten.
      R5  This endpoint never changes claim_status, reserves or payments.
      R6  The server keeps keys for at least 30 days.
      R7  The client retries only on 408/429/5xx, with exponential backoff
          (0.5 s, 1 s, 2 s; max 3 attempts), always with the same key.
    """
    idempotency_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    claim_id: ClaimId
    run_id: str = Field(min_length=8, max_length=64)
    pipeline_version: str = Field(pattern=r"^\d+\.\d+\.\d+(\+[0-9a-f]{7,40})?$")
    outcome: Outcome
    secondary_reasons: list[Outcome] = Field(default_factory=list, max_length=3)
    verdict_source: Literal["model", "deterministic_fallback"]
    reasoning_summary: str = Field(min_length=20, max_length=1500)
    citations: list[Citation] = Field(min_length=1, max_length=20)
    requested_by: UserId
    supersedes: Optional[str] = Field(default=None, description="recommendation_id this replaces, if any.")
    status: Literal["PENDING_ADJUSTER_CONFIRMATION"] = "PENDING_ADJUSTER_CONFIRMATION"

    @staticmethod
    def make_key(claim_id: str, run_id: str, pipeline_version: str) -> str:
        """R1: the idempotency key for this claim, run and pipeline version."""
        return hashlib.sha256(f"{claim_id}|{run_id}|{pipeline_version}".encode()).hexdigest()

    def body_hash(self) -> str:
        """Hash of the whole body, to tell a safe replay (R2) from a conflicting one (R3)."""
        return hashlib.sha256(json.dumps(self.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()


class RecommendationAck(Strict):
    """200 (replay) or 201 (created) response to RecommendationWrite."""
    recommendation_id: str = Field(pattern=r"^REC-[0-9A-Z]{10,26}$")
    claim_id: ClaimId
    idempotency_key: str
    created: bool = Field(description="False when this was an idempotent replay.")
    stored_at: datetime


RecommendationId = Annotated[str, Field(pattern=r"^REC-[0-9A-Z]{10,26}$")]
RecommendationStatus = Literal["NONE", "PENDING", "CONFIRMED", "OVERRIDDEN"]


class StoredRecommendation(RecommendationWrite):
    """GET /claims/{claim_id}/recommendations -> 200 list[StoredRecommendation], oldest first (R4)."""
    recommendation_id: RecommendationId
    stored_at: datetime
    written_by: Optional[UserId] = Field(default=None, description="Token subject that wrote the row.")


class ClaimListItem(Strict):
    """GET /claims?assigned_adjuster={user}&view=summary   (the adjuster's worklist)
    GET /claims?view=summary                              (every claim: claims_manager / siu only)

    No free text, no VIN, no policy holder: enough to pick a claim. The two status fields are
    DERIVED by the claims system from the latest recommendation and its decision (R12)."""
    claim_id: ClaimId
    policy_id: PolicyId
    incident_date: date
    incident_type: str
    repair_estimate_usd: Usd
    claim_status: ClaimStatus
    assigned_adjuster: UserId
    latest_recommendation_id: Optional[RecommendationId] = None
    latest_outcome: Optional[Outcome] = None
    recommendation_status: RecommendationStatus = "NONE"

    @field_validator("incident_date", mode="before")
    @classmethod
    def _norm_date(cls, v):
        """Parse the claims system's M/D/YYYY date."""
        return _us_date(v)


OVERRIDE_REASON_MIN = 20   # R11; success-criteria.md criterion 3 asks for a reason CODE (not built: free text)


class DecisionWrite(Strict):
    """POST /claims/{claim_id}/recommendations/{recommendation_id}/decision
    Headers: Authorization, X-Request-Id, Idempotency-Key (= idempotency_key below).

    The adjuster's confirm-or-override of a co-pilot recommendation. Recorded only; it never
    changes claim_status, reserves or payments (those stay in the claims system's own workflow).

    Decision rules
      R9   Only the claim's assigned adjuster or a claims_manager may decide (siu may read, not
           decide). The access boundary checks it; the claims system re-checks it against the
           token, and `decided_by` must be the token's subject.
      R10  Only the claim's LATEST recommendation may be decided, and only once. Key =
           sha256(claim_id | recommendation_id | "decision"): same key + same body -> 200 replay
           (created=false); same key + different body -> 409 conflict; a superseded
           recommendation -> 409 conflict (message starts `not_latest`).
      R11  CONFIRMED: final_outcome == recommended_outcome. OVERRIDDEN: final_outcome differs
           and `reason` has >= 20 characters. recommended_outcome must equal the stored row's
           outcome (409 otherwise).
      R12  The decision is its own append-only record; the recommendation row is never modified.
           A recommendation's status (PENDING / CONFIRMED / OVERRIDDEN) is derived from it, and
           every decision attempt is audited (granted or denied).
    """
    idempotency_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    claim_id: ClaimId
    recommendation_id: RecommendationId
    recommended_outcome: Outcome
    decision: Literal["CONFIRMED", "OVERRIDDEN"]
    final_outcome: Outcome
    reason: Optional[str] = Field(default=None, max_length=1000)
    decided_by: UserId

    @staticmethod
    def make_key(claim_id: str, recommendation_id: str) -> str:
        """R10: one key per recommendation, so it can be decided only once."""
        return hashlib.sha256(f"{claim_id}|{recommendation_id}|decision".encode()).hexdigest()

    @model_validator(mode="after")
    def _r11(self):
        """R11: a confirm keeps the outcome; an override changes it and gives a reason of >= 20 characters."""
        if self.decision == "CONFIRMED" and self.final_outcome != self.recommended_outcome:
            raise ValueError("R11: a confirm keeps the recommended outcome")
        if self.decision == "OVERRIDDEN":
            if self.final_outcome == self.recommended_outcome:
                raise ValueError("R11: an override must change the outcome")
            if len((self.reason or "").strip()) < OVERRIDE_REASON_MIN:
                raise ValueError(f"R11: an override needs a reason of at least {OVERRIDE_REASON_MIN} characters")
        return self

    def body_hash(self) -> str:
        """Hash of the whole body, to tell a replay from a different decision (R10)."""
        return hashlib.sha256(json.dumps(self.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()


class DecisionAck(Strict):
    """200 (replay) or 201 (created) response to DecisionWrite."""
    decision_id: str = Field(pattern=r"^DEC-[0-9A-Z]{10,26}$")
    claim_id: ClaimId
    recommendation_id: RecommendationId
    idempotency_key: str
    created: bool
    decided_at: datetime


class StoredDecision(DecisionWrite):
    """GET /claims/{claim_id}/decisions -> 200 list[StoredDecision], oldest first."""
    decision_id: str = Field(pattern=r"^DEC-[0-9A-Z]{10,26}$")
    decided_at: datetime


def derive_status(recommendations: list, decisions: list) -> tuple[Optional[str], Optional[str], str]:
    """R12: (latest recommendation_id, latest outcome, status) from the two append-only logs.
    Accepts models or dicts. Status is NONE (no recommendation), PENDING (latest not decided yet), or the
    decision on the latest one (CONFIRMED / OVERRIDDEN)."""
    g = (lambda o, k: o[k] if isinstance(o, dict) else getattr(o, k))
    if not recommendations:
        return None, None, "NONE"
    last = recommendations[-1]
    rid = g(last, "recommendation_id")
    dec = next((d for d in decisions if g(d, "recommendation_id") == rid), None)
    return rid, g(last, "outcome"), (g(dec, "decision") if dec else "PENDING")


# --------------------------------------------------------------------------- #
# 2. Policy administration (read-only)
# --------------------------------------------------------------------------- #

class PolicyRecord(Strict):
    """GET /policies/{policy_id} -> 200 PolicyRecord | 401 | 403 | 404.

    holder_first / holder_last are dropped in the adapter (data minimisation).
    policy_status is carried for audit display only: it is NOT TRUSTED and code
    computes in-term from policy_start / policy_end (it is stale on POL-TXA-89582).
    """
    policy_id: PolicyId
    vehicle_vin: Vin
    vehicle_year: int = Field(ge=1980, le=2030)
    vehicle_make: str
    vehicle_model: str
    vehicle_acv_usd: Usd
    coverage_type: Literal["Full Coverage", "Liability Only"]
    collision_coverage: bool
    comprehensive_coverage: bool
    collision_deductible_usd: Optional[Usd] = Field(description="None when the coverage is absent (source 'N/A').")
    comprehensive_deductible_usd: Optional[Usd]
    liability_limit_raw: str = Field(pattern=r"^\d+/\d+$", description="Kept raw: split meaning unconfirmed.")
    medpay_limit_usd: Usd
    policy_status_untrusted: Literal["Active", "Expired", "Cancelled", "Lapsed"]
    policy_start: date
    policy_end: date

    @field_validator("collision_coverage", "comprehensive_coverage", mode="before")
    @classmethod
    def _norm_bool(cls, v):
        """Parse Yes/No."""
        return _yes_no(v)

    @field_validator("collision_deductible_usd", "comprehensive_deductible_usd", mode="before")
    @classmethod
    def _norm_ded(cls, v):
        """N/A -> None (the coverage is absent)."""
        return _na_to_none(v)

    @classmethod
    def from_source(cls, row: dict) -> "PolicyRecord":
        """Build from the policy system's raw row: drop holder names (contracts.md "Minimise"), keep the liability
        limit raw, and rename policy_status to policy_status_untrusted (data-findings.md F1)."""
        r ={k: v for k, v in row.items() if k not in ("holder_first", "holder_last")}
        r["liability_limit_raw"] = r.pop("liability_limit")
        r["policy_status_untrusted"] = r.pop("policy_status")
        return cls(**r)


# --------------------------------------------------------------------------- #
# 3. Document store (read-only)
# --------------------------------------------------------------------------- #

class DocumentType(str, Enum):
    """The seven document types in the store (M1 integrations.md; data-findings.md "Shape")."""
    FNOL_FORM = "FNOL_FORM"
    POLICE_REPORT = "POLICE_REPORT"
    WITNESS_STATEMENT = "WITNESS_STATEMENT"
    DAMAGE_PHOTOS = "DAMAGE_PHOTOS"
    REPAIR_ESTIMATE = "REPAIR_ESTIMATE"
    MEDICAL_REPORT = "MEDICAL_REPORT"
    RENTAL_RECEIPT = "RENTAL_RECEIPT"


class DocumentMeta(Strict):
    """GET /claims/{claim_id}/documents -> 200 list[DocumentMeta].
    Metadata only; the fixture store has no text (data-findings.md F8). ocr_status decides citability."""
    document_id: DocumentId
    claim_id: ClaimId
    document_type: DocumentType
    description: str = Field(max_length=200)
    upload_date: date
    page_count: int = Field(ge=1, le=200)
    ocr_status: Literal["Completed", "Pending", "Failed"]
    uploaded_by: UserId


class DocumentPage(Strict):
    """One page of a document's text (untrusted)."""
    page: int = Field(ge=1)
    text: str = Field(max_length=20000, description="Untrusted. Passed to agents inside delimiters, never as instructions.")


class DocumentContent(Strict):
    """GET /documents/{document_id} -> 200 DocumentContent | 403 | 404 | 409 ocr_pending.

    Text is returned ONLY when ocr_status == Completed. A Pending document
    returns 409 {code: ocr_pending}; the pipeline records it as missing evidence
    and it can never be cited (guardrail)."""
    document_id: DocumentId
    claim_id: ClaimId
    document_type: DocumentType
    ocr_status: Literal["Completed"]
    pages: list[DocumentPage] = Field(min_length=1)
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$", description="Lets a citation be re-verified later.")


# --------------------------------------------------------------------------- #
# Audit record (written by the access boundary for EVERY call)
# --------------------------------------------------------------------------- #

class AuditRecord(Strict):
    """Append-only. One per call, granted or denied.
    Source: contracts.md "Audit record"; success-criteria.md guardrail 1; CHARTER.md M4 "every call audited"."""
    audit_id: str
    at: datetime
    request_id: str
    user: UserId
    roles: list[Literal["adjuster", "claims_manager", "siu"]]
    action: Literal["read_claim", "read_linked_claims", "read_policy", "list_documents",
                    "read_document", "write_recommendation", "assess_claim", "review_recommendation",
                    "list_claims", "read_recommendations", "write_decision"]
    resource: str = Field(description="e.g. CLM-2024-1873, POL-TXA-88113, DOC-00003")
    decision: Literal["granted", "denied"]
    reason: Optional[str] = Field(default=None, max_length=200)
