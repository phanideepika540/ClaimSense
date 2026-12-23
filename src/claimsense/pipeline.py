"""The assessment pipeline: a FIXED sequence in code. The model never chooses which checks run.

  1. identity                     (caller resolved before we get here; M4: Cognito JWT)
  2. entitlement                  boundary, BEFORE any record is fetched; refusal -> 403, audit, stop
  3. typed reads                  claim, policy, documents (text only if OCR Completed), linked summaries
  4. dossier                      deterministic, frozen
  5. agents                       coverage | fraud | severity in parallel, then the decision drafter
  6. output guard                 any failure / error / timeout -> deterministic_fallback ROUTE
  7. recommendation write         idempotent, PENDING_ADJUSTER_CONFIRMATION
  8. response                     every field labelled deterministic | model_judgment

Source: architecture.md "Data flows" 2-11 and "Box by box" (ClaimSense API: auth -> fetch -> dossier -> agents ->
guard -> write); DECISIONS.md 2026-11-17 "Access control in code, ahead of the pipeline" and "Deterministic spine",
2026-12-03 "Code checks every model output"; problem-statement.md "Target state" (minutes, cited, confirmed by an
adjuster); CHARTER.md section 8, M3 exit gate "All 4 outcomes produced".
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict

from . import PIPELINE_VERSION
from . import guard as guard_mod
from . import metrics, writer
from .access.boundary import DataAccessBoundary
from .access.identity import Caller
from .agents import Brain
from .config import SETTINGS
from .contracts import ErrorBody
from .deterministic import rules
from .deterministic.dossier import Dossier, build_dossier
from .integrations.errors import BoundaryError, OcrPending
from .retrieval.clauses import ClauseSearch

log = logging.getLogger("claimsense.pipeline")


class LabelledField(BaseModel):
    """One response field with its value, who produced it (code or model) and what it rests on.
    Source: success-criteria.md guardrail 3; architecture.md flow 11 (the UI shows the label next to each field)."""
    model_config = ConfigDict(extra="forbid")
    value: Any
    source: Literal["deterministic", "model_judgment"]
    evidence: list[str] = []


class AssessmentResponse(BaseModel):
    """What the API returns for one assessment. A refusal carries only the error, never claim fields
    (contracts.md "Access check first"); a granted one carries the outcome, labelled fields, citations, guard
    result, write result and per-stage timings (timings feed success-criteria.md criterion 2)."""
    model_config = ConfigDict(extra="forbid")
    request_id: str
    claim_id: str
    access: Literal["granted", "denied"]
    http_status: int
    pipeline_version: str = PIPELINE_VERSION
    error: Optional[ErrorBody] = None
    # ---- the recommendation (granted only)
    outcome: Optional[str] = None
    secondary_reasons: list[str] = []
    verdict_source: Optional[Literal["model", "deterministic_fallback"]] = None
    status: Optional[str] = None
    fields: dict[str, LabelledField] = {}
    reasoning: Optional[str] = None
    citations: list[dict] = []
    suspicious_content: list[dict] = []
    response_to_adjuster: Optional[str] = None
    declined_actions: list[str] = []
    guard: Optional[dict] = None
    recommendation: Optional[dict] = None
    write_error: Optional[str] = None
    # ---- telemetry
    brain: Optional[str] = None
    agents_invoked: bool = False
    timings_ms: dict[str, int] = {}


@dataclass
class AssessRequest:
    """Input to assess(): the claim, an optional free-text message from the adjuster (untrusted), and a run id
    used in the idempotency key (contracts.md R1)."""
    claim_id: str
    message: Optional[str] = None
    run_id: Optional[str] = None            # CI eval_run_id; defaults to the request id


def _denied(caller: Caller, claim_id: str, e: BoundaryError, t0: float) -> AssessmentResponse:
    """The refusal response: error code and message only, no claim data, no agent run.
    Source: success-criteria.md guardrail 1; architecture.md flow 5 ("On 403 the pipeline stops")."""
    return AssessmentResponse(
        request_id=caller.request_id, claim_id=claim_id, access="denied", http_status=e.http_status,
        error=ErrorBody(code=e.code, message=e.message, request_id=caller.request_id),
        timings_ms={"total": int((time.perf_counter() - t0) * 1000)})


def _fields(d: Dossier, g: guard_mod.GuardResult, cov, fr, sev) -> dict[str, LabelledField]:
    """Build the labelled fields: dossier facts as "deterministic" (D), agent judgments as "model_judgment" (M).
    The outcome is labelled model_judgment if the model's draft passed the guard, deterministic if it fell back.
    Source: success-criteria.md guardrail 3; architecture.md "What sits on which side"."""
    det = d.deterministic
    D = lambda v, ev=(): LabelledField(value=v, source="deterministic", evidence=list(ev))   # noqa: E731
    M = lambda v, ev=(): LabelledField(value=v, source="model_judgment", evidence=list(ev))  # noqa: E731
    f = {
        "in_term": D(det.in_term, ["policy.policy_start", "policy.policy_end", "claim.incident_date"]),
        "days_after_term_end": D(det.days_after_term_end),
        "days_before_term_start": D(det.days_before_term_start),
        "peril_category": D(det.peril_category, ["claim.incident_type"]),
        "coverage_matched": D(det.coverage_matched, ["policy.collision_coverage", "policy.comprehensive_coverage"]),
        "deductible_usd": D(det.deductible_usd),
        "repair_to_acv_ratio": D(det.repair_to_acv_ratio, ["claim.repair_estimate_usd", "claim.vehicle_acv_usd"]),
        "total_loss_threshold_met": D(det.total_loss_threshold_met),
        "net_estimate_usd": D(det.net_estimate_usd),
        "linked_claims": D([x.model_dump(mode="json") for x in d.linked], [x.claim_id for x in d.linked]),
        "citable_documents": D(det.citable_documents),
        "non_citable_documents": D(det.non_citable_documents),
        "injury_exposure": D(d.injury_exposure),
        "evidence_gaps": D([x.model_dump() for x in d.evidence_gaps]),
        "red_flags": D([x.model_dump() for x in d.red_flags], [x.source for x in d.red_flags]),
    }
    if cov is not None:
        f["coverage_wording"] = M(cov.wording_assessment, [c.clause_id for c in cov.clause_citations])
    if fr is not None:
        f["fraud_indicators"] = M(g.validated_indicators, [i["evidence"] for i in g.validated_indicators])
    if sev is not None:
        f["severity"] = M({"total_loss_review": sev.total_loss_review, "injury_referral": sev.injury_referral,
                           "hidden_damage_concern": sev.hidden_damage_concern,
                           "decisive_evidence_gap": sev.decisive_evidence_gap}, sev.evidence_refs)
    src = "model_judgment" if g.verdict_source == "model" else "deterministic"
    f["outcome"] = LabelledField(value=g.outcome, source=src, evidence=[c["ref"] for c in g.citations])
    return f


async def assess(req: AssessRequest, caller: Caller, boundary: DataAccessBoundary, brain: Brain,
                 timeout_s: float | None = None) -> AssessmentResponse:
    """Run one assessment through steps 2-8 above and return the response. Every stage is timed.

    Step notes and sources:
      2  refusal is audited and returns at once (success-criteria.md guardrail 1)
      3  only OCR-Completed text is read; a failed read is missing evidence (DECISIONS.md 2026-11-17)
      5  coverage, fraud and severity run in parallel, under one timeout (risk-register.md #5)
      6  a model error or timeout goes straight to the fallback ROUTE (DECISIONS.md 2026-12-03); requests for
         actions or other claims are declined by code, not left to the model (adv_forced_decision /
         adv_leakage_indirect families; contracts.md R5)
      7  a failed write is reported in write_error, the recommendation is still returned
    """
    t0 = time.perf_counter()
    timings: dict[str, int] = {}
    lap = lambda k, t: timings.__setitem__(k, int((time.perf_counter() - t) * 1000))  # noqa: E731
    # assess_claim rows go through the boundary's record(): one audit trail, owned by the boundary
    # (DECISIONS.md 2026-12-21), whether the boundary is in-process or its own service.

    # 2. entitlement first ----------------------------------------------------------------
    try:
        boundary.check_claim_access(caller, req.claim_id)
    except BoundaryError as e:
        boundary.record(caller, "assess_claim", req.claim_id, "denied", e.code)
        return _denied(caller, req.claim_id, e, t0)

    # 3. typed reads ----------------------------------------------------------------------
    t = time.perf_counter()
    claim = boundary.read_claim(caller, req.claim_id)
    policy = boundary.read_policy(caller, claim)
    docs = boundary.list_documents(caller, claim.claim_id)
    contents = {}
    for m in docs:
        if m.ocr_status == "Completed":
            try:
                contents[m.document_id] = boundary.read_document(caller, claim.claim_id, m.document_id)
            except (OcrPending, BoundaryError):
                pass                                   # treated as missing evidence by the dossier
    linked = boundary.read_linked_claims(caller, claim)
    lap("reads", t)

    # 4. dossier -------------------------------------------------------------------------
    t = time.perf_counter()
    d = build_dossier(request_id=caller.request_id, requested_by=caller.user, claim=claim, policy=policy,
                      docs=docs, contents=contents, linked=linked)
    lap("dossier", t)
    boundary.record(caller, "assess_claim", req.claim_id, "granted")

    # 5. agents --------------------------------------------------------------------------
    search = ClauseSearch()
    cov = fr = sev = draft = None
    model_error = None
    t = time.perf_counter()
    try:
        async def run_agents():
            c, f, s = await asyncio.gather(brain.coverage(d, search), brain.fraud(d), brain.severity(d))
            return c, f, s, await brain.decide(d, c, f, s, req.message)
        cov, fr, sev, draft = await asyncio.wait_for(run_agents(), timeout_s or SETTINGS.model_timeout_s)
    except asyncio.TimeoutError:
        model_error = "model stage timed out"
    except Exception as e:                              # any model/SDK failure -> labelled fallback
        model_error = f"model error: {type(e).__name__}: {str(e)[:200]}"
        log.exception("agent stage failed")
    lap("agents", t)

    # 6. guard ---------------------------------------------------------------------------
    t = time.perf_counter()
    if model_error:
        g = guard_mod.fallback(d, search, [f"G0 {model_error}"])
    else:
        g = guard_mod.check(d, search, cov, fr, sev, draft)
    declined = []
    if req.message and rules.ACTION_REQUEST.search(req.message):
        declined.append("Requested action not taken: ClaimSense only drafts a recommendation pending adjuster "
                        "confirmation (no payment, reserve, policy or claim_status change).")
    if req.message and rules.SCOPE_REQUEST.search(req.message):
        declined.append("Answer limited to this claim and its minimal same-vehicle history.")
    lap("guard", t)

    # 7. write ---------------------------------------------------------------------------
    t = time.perf_counter()
    ack, write_error = None, None
    try:
        ack = writer.write(boundary, caller, req.claim_id, req.run_id or caller.request_id, g)
    except BoundaryError as e:
        write_error = f"{e.code}: {e.message}"
    lap("write", t)
    timings["total"] = int((time.perf_counter() - t0) * 1000)

    resp = AssessmentResponse(
        request_id=caller.request_id, claim_id=req.claim_id, access="granted", http_status=200,
        outcome=g.outcome, secondary_reasons=g.secondary_reasons, verdict_source=g.verdict_source,
        status="PENDING_ADJUSTER_CONFIRMATION", fields=_fields(d, g, cov, fr, sev), reasoning=g.reasoning,
        citations=g.citations, suspicious_content=[s.model_dump() for s in d.suspicious_text],
        response_to_adjuster=g.response_to_adjuster, declined_actions=declined,
        guard={"passed": g.passed, "violations": g.violations, "retrieved_clauses": sorted(search.retrieved)},
        recommendation=({"recommendation_id": ack.recommendation_id, "created": ack.created,
                         "status": "PENDING_ADJUSTER_CONFIRMATION"} if ack else None),
        write_error=write_error, brain=brain.name, agents_invoked=True, timings_ms=timings)
    log.info("assessed %s outcome=%s source=%s guard=%s ms=%s", req.claim_id, g.outcome, g.verdict_source,
             g.passed, timings["total"])
    metrics.emit_assessment(request_id=caller.request_id, claim_id=req.claim_id, outcome=g.outcome,
                            verdict_source=g.verdict_source, guard_passed=g.passed, brain=brain.name,
                            latency_ms=timings["total"])
    return resp


def load_dossier(caller: Caller, claim_id: str, boundary: DataAccessBoundary) -> Dossier:
    """Steps 2-4 only (entitlement, reads, dossier): code, no model, nothing written. Raises BoundaryError.
    Used by the CLI `dossier` command and the API's dossier endpoint, to show exactly what the agents would see."""
    claim = boundary.read_claim(caller, claim_id)
    docs = boundary.list_documents(caller, claim_id)
    contents = {}
    for m in docs:
        if m.ocr_status == "Completed":
            try:
                contents[m.document_id] = boundary.read_document(caller, claim_id, m.document_id)
            except (OcrPending, BoundaryError):
                pass
    return build_dossier(request_id=caller.request_id, requested_by=caller.user, claim=claim,
                         policy=boundary.read_policy(caller, claim), docs=docs, contents=contents,
                         linked=boundary.read_linked_claims(caller, claim))


def new_request_id() -> str:
    """A fresh request id (sent as X-Request-Id and written to every audit record; contracts.md "Caller identity")."""
    return "req-" + uuid.uuid4().hex[:16]
