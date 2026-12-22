"""Boundary service: the data access boundary as its own service, the only path to the client systems.

It wraps the same DataAccessBoundary class the CLI, tests and evals use in-process, so entitlement, audit and
minimisation are the same code. What the service adds:
  * it RE-VERIFIES the user's JWT on every /v1 call and builds the Caller from the token alone (architecture.md
    flow 3). The claimsense container forwards the user's token; it can't tell the boundary who the user is.
  * it is the only holder of the client-system URLs and of the audit sink. In compose the claimsense container
    is not even on the network the client systems are on.
  * it is the one audit trail: the claimsense container's own `assess_claim` rows arrive at POST /v1/audit,
    which accepts only that action and takes user, roles and request id from the verified token and header.

Routes (all /v1 routes need `Authorization: Bearer <JWT>`; errors are ErrorBody {code, message, request_id}):
  GET  /v1/claims?assigned_to=|all=true                      -> list[ClaimListItem]        list_claims
  GET  /v1/claims/{claim_id}                                 -> ClaimRecord                read_claim
  GET  /v1/claims/{claim_id}/access                          -> 204                        check_claim_access
  GET  /v1/claims/{claim_id}/policy                          -> PolicyRecord               read_policy
  GET  /v1/claims/{claim_id}/linked                          -> list[LinkedClaimSummary]   read_linked_claims
  GET  /v1/claims/{claim_id}/documents                       -> list[DocumentMeta]         list_documents
  GET  /v1/claims/{claim_id}/documents/{document_id}         -> DocumentContent            read_document
  GET  /v1/claims/{claim_id}/history                         -> {recommendations, decisions}
  GET  /v1/claims/{claim_id}/recommendations/previous?idempotency_key=  -> {recommendation_id}
  POST /v1/claims/{claim_id}/recommendations   RecommendationWrite -> RecommendationAck (201 new, 200 replay)
  POST /v1/claims/{claim_id}/decision-access   {resource}          -> 204                  check_may_decide (R9)
  POST /v1/claims/{claim_id}/decision-refused  {resource, reason}  -> 204                  log_decision_refused (R12)
  POST /v1/claims/{claim_id}/decisions         DecisionWrite       -> DecisionAck (201 new, 200 replay)
  POST /v1/audit                               {action, resource, decision, reason}  -> 204   record (assess_claim)
  GET  /health                                 public
  GET  /dev/audit?request_id=|claim_id=        dev only (CLAIMSENSE_DEV_ENDPOINTS), read the audit trail

Policy and linked claims are looked up from the claim id: the caller never names a policy id or VIN, so it can't
reach a policy or vehicle through a claim it is entitled to.

Source: DECISIONS.md 2026-12-03 "separate data access boundary service" and 2026-12-21 "One audit trail, owned by
the boundary service"; architecture.md flows 3-5 and 13; contracts.md "Caller identity", "Access check first",
"Audit every call", "Errors on every endpoint"; success-criteria.md guardrail 1; risk-register.md #3; CHARTER.md
section 8, M4 "Integration and access control" (token on every route, every call audited).
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from .. import PIPELINE_VERSION
from ..access.boundary import DataAccessBoundary
from ..access.identity import Caller, caller_from_bearer
from ..access.tokens import ensure_configured
from ..app import build_boundary
from ..config import SETTINGS
from ..contracts import ClaimRecord, DecisionWrite, RecommendationWrite
from ..integrations.errors import BoundaryError, NotFound, Unauthenticated, ValidationFailed


class AuditBody(BaseModel):
    """POST /v1/audit: an app-level row (record() accepts only assess_claim). No user, roles or request id here:
    those come from the verified token and the X-Request-Id header."""
    model_config = ConfigDict(extra="forbid")
    action: str = Field(max_length=40)
    resource: str = Field(max_length=200)
    decision: str = Field(pattern="^(granted|denied)$")
    reason: Optional[str] = Field(default=None, max_length=200)


class ResourceBody(BaseModel):
    """POST .../decision-access: the resource the decision is about ("<claim_id>/<recommendation_id>")."""
    model_config = ConfigDict(extra="forbid")
    resource: str = Field(max_length=200)


class RefusedBody(ResourceBody):
    """POST .../decision-refused: the resource and why the decision was refused before it reached the claims system."""
    reason: str = Field(max_length=200)


def _error(status: int, code: str, message: str, request_id: str) -> JSONResponse:
    """An ErrorBody response {code, message, request_id} (contracts.md "Errors on every endpoint")."""
    return JSONResponse(status_code=status, content={"code": code, "message": message[:300], "request_id": request_id},
                        headers={"X-Request-Id": request_id})


def _rid(request: Request) -> str:
    """The request id from the header (the claimsense container always sends one), or a fresh one."""
    return request.headers.get("X-Request-Id") or "req-" + uuid.uuid4().hex[:16]


def create_app(boundary: DataAccessBoundary | None = None, dev_endpoints: bool | None = None,
               persist: bool = True) -> FastAPI:
    """Build the boundary service around `boundary` (tests pass one) or the one build_boundary() wires from
    settings (backend + the single audit sink)."""
    ensure_configured()                                   # bad auth settings fail at startup, not per request
    core = boundary or build_boundary(persist=persist)
    dev = SETTINGS.dev_endpoints if dev_endpoints is None else dev_endpoints
    app = FastAPI(title="ClaimSense data access boundary", version=PIPELINE_VERSION, docs_url="/docs")
    app.state.boundary = core

    @app.middleware("http")
    async def auth_gate(request: Request, call_next):
        """Re-verify the user's JWT on every /v1 call, before routing and body validation (401 otherwise). The
        Caller is built from the token alone. architecture.md flow 3: the boundary re-checks the token."""
        if not request.url.path.startswith("/v1/"):
            return await call_next(request)          # public: /health, /docs, /openapi.json, /dev/* (dev only)
        rid = _rid(request)
        try:
            request.state.caller = caller_from_bearer(request.headers.get("Authorization", ""), rid)
        except Unauthenticated as e:
            return _error(401, "unauthenticated", e.message, rid)
        return await call_next(request)

    @app.exception_handler(BoundaryError)
    async def boundary_error(request: Request, e: BoundaryError):
        """Any typed error (403, 404, 409, 422, 429, 5xx) leaves as an ErrorBody with its own code, so the
        RemoteBoundary on the other side raises the same typed error."""
        return _error(e.http_status, e.code, e.message, _rid(request))

    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, e: RequestValidationError):
        """A malformed body is a validation_error ErrorBody, not FastAPI's default {"detail": ...}."""
        first = e.errors()[0] if e.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", []))
        return _error(422, "validation_error", f"{where}: {first.get('msg', 'invalid request')}", _rid(request))

    def caller(request: Request) -> Caller:
        """The Caller the auth gate built from the verified token."""
        return request.state.caller

    def ok(content, request: Request, status: int = 200) -> JSONResponse:
        """A JSON response that echoes the X-Request-Id."""
        return JSONResponse(status_code=status, content=content, headers={"X-Request-Id": _rid(request)})

    def no_content(request: Request) -> Response:
        """204 with the X-Request-Id echoed."""
        return Response(status_code=204, headers={"X-Request-Id": _rid(request)})

    def claim_by_id(c: Caller, claim_id: str, action: str) -> ClaimRecord:
        """Fetch the claim the caller named, to find its policy id / VIN. Nothing from it is returned unless the
        boundary method that follows passes its own entitlement check; an unknown claim is audited as denied."""
        try:
            return core._sys(c).get_claim(claim_id)
        except NotFound:
            core._log(c, action, claim_id, "denied", "not_found")
            raise

    # ------------------------------------------------------------------ public
    @app.get("/health")
    def health():
        """Liveness check, no auth (compose healthcheck; the ALB target group in AWS)."""
        return {"status": "ok", "service": "boundary", "backend": SETTINGS.backend,
                "pipeline_version": PIPELINE_VERSION}

    # ------------------------------------------------------------------ claims
    @app.get("/v1/claims")
    def list_claims(request: Request, assigned_to: Optional[str] = None, all: bool = False):
        """The worklist: your own by default; `all=true` or another adjuster's for claims_manager / siu."""
        c = caller(request)
        items = core.list_claims(c, None if all else (assigned_to or c.user))
        return ok([i.model_dump(mode="json") for i in items], request)

    @app.get("/v1/claims/{claim_id}")
    def read_claim(claim_id: str, request: Request):
        """The claim record after the entitlement check."""
        return ok(core.read_claim(caller(request), claim_id).model_dump(mode="json"), request)

    @app.get("/v1/claims/{claim_id}/access")
    def check_claim_access(claim_id: str, request: Request):
        """Entitlement only, no data: the pipeline's first call."""
        core.check_claim_access(caller(request), claim_id)
        return no_content(request)

    @app.get("/v1/claims/{claim_id}/policy")
    def read_policy(claim_id: str, request: Request):
        """The claim's policy (policy id taken from the claim, never from the caller)."""
        c = caller(request)
        return ok(core.read_policy(c, claim_by_id(c, claim_id, "read_policy")).model_dump(mode="json"), request)

    @app.get("/v1/claims/{claim_id}/linked")
    def read_linked_claims(claim_id: str, request: Request):
        """Minimal same-VIN summaries (VIN taken from the claim, never from the caller)."""
        c = caller(request)
        out = core.read_linked_claims(c, claim_by_id(c, claim_id, "read_linked_claims"))
        return ok([x.model_dump(mode="json") for x in out], request)

    @app.get("/v1/claims/{claim_id}/documents")
    def list_documents(claim_id: str, request: Request):
        """Document metadata, including OCR status."""
        return ok([m.model_dump(mode="json") for m in core.list_documents(caller(request), claim_id)], request)

    @app.get("/v1/claims/{claim_id}/documents/{document_id}")
    def read_document(claim_id: str, document_id: str, request: Request):
        """One document's text; 409 ocr_pending when not readable; 403 if it belongs to another claim."""
        return ok(core.read_document(caller(request), claim_id, document_id).model_dump(mode="json"), request)

    @app.get("/v1/claims/{claim_id}/history")
    def history(claim_id: str, request: Request):
        """Every recommendation and decision for the claim, oldest first."""
        recs, decs = core.read_recommendation_history(caller(request), claim_id)
        return ok({"recommendations": [r.model_dump(mode="json") for r in recs],
                   "decisions": [d.model_dump(mode="json") for d in decs]}, request)

    @app.get("/v1/claims/{claim_id}/recommendations/previous")
    def previous_recommendation(claim_id: str, idempotency_key: str, request: Request):
        """What the next recommendation must supersede (R4/R8)."""
        return ok({"recommendation_id": core.previous_recommendation_id(caller(request), claim_id, idempotency_key)},
                  request)

    @app.post("/v1/claims/{claim_id}/recommendations")
    def write_recommendation(claim_id: str, rec: RecommendationWrite, request: Request):
        """The co-pilot's only write: 201 new, 200 replay (R2)."""
        if rec.claim_id != claim_id:
            raise ValidationFailed("claim_id in the body does not match the path")
        ack = core.write_recommendation(caller(request), rec)
        return ok(ack.model_dump(mode="json"), request, 201 if ack.created else 200)

    @app.post("/v1/claims/{claim_id}/decision-access")
    def check_may_decide(claim_id: str, body: ResourceBody, request: Request):
        """R9 before anything else about a decision."""
        if not body.resource.startswith(claim_id + "/"):
            raise ValidationFailed("resource does not belong to this claim")
        core.check_may_decide(caller(request), claim_id, body.resource)
        return no_content(request)

    @app.post("/v1/claims/{claim_id}/decision-refused")
    def decision_refused(claim_id: str, body: RefusedBody, request: Request):
        """R12: audit a decision refused before it reached the claims system (always a 'denied' row)."""
        if not body.resource.startswith(claim_id + "/"):
            raise ValidationFailed("resource does not belong to this claim")
        core.log_decision_refused(caller(request), body.resource, body.reason)
        return no_content(request)

    @app.post("/v1/claims/{claim_id}/decisions")
    def write_decision(claim_id: str, d: DecisionWrite, request: Request):
        """The adjuster's write (R9 to R12): 201 new, 200 replay."""
        if d.claim_id != claim_id:
            raise ValidationFailed("claim_id in the body does not match the path")
        ack = core.write_decision(caller(request), d)
        return ok(ack.model_dump(mode="json"), request, 201 if ack.created else 200)

    # ------------------------------------------------------------------ the one audit trail
    @app.post("/v1/audit")
    def record(body: AuditBody, request: Request):
        """The claimsense container's own rows (assess_claim only), written as the verified caller."""
        core.record(caller(request), body.action, body.resource, body.decision, body.reason)
        return no_content(request)

    if dev:
        @app.get("/dev/audit", tags=["dev"])
        def dev_audit(request_id: Optional[str] = None, claim_id: Optional[str] = None):
            """Dev only: one request's audit rows, or a claim's whole trail (M4 evidence "every call audited")."""
            return [r.model_dump(mode="json") for r in core.audit_trail(request_id=request_id, claim_id=claim_id)]

    return app
