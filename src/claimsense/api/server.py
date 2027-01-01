"""ClaimSense API: the service the adjuster UI calls. Same pipeline as the CLI.

Kept for M4 (the product API):
  GET  /health
  POST /v1/claims/{claim_id}/assess      body {message?, run_id?}   -> AssessmentResponse (status = http_status)
  GET  /v1/claims/{claim_id}/dossier                                 -> deterministic dossier, no model
  GET  /v1/claims?assigned_to=&all=                                  -> worklist with derived status
  GET  /v1/claims/{claim_id}                                         -> claim detail + recommendation history
  POST /v1/claims/{claim_id}/recommendations/{rec_id}/decision       -> confirm / override (R9-R12)
  GET  /                                                             -> the adjuster console (static/index.html)
  GET  /auth/config                                                  -> public: dev or Cognito hosted-login settings

  Every /v1 route: `Authorization: Bearer <JWT>` (401 otherwise, checked by one middleware before the body is
  even validated); optional `X-Request-Id` (generated if absent).
  The user's token is verified here and forwarded (no service account): to the boundary service when
  CLAIMSENSE_BOUNDARY_URL is set (it verifies the token again), else to the client systems through the
  in-process boundary. M4: identity.caller_from_bearer verifies the Cognito JWT (JWKS, RS256) instead of the dev
  HS256 token, for this API and the boundary service alike.

Dev only (CLAIMSENSE_DEV_ENDPOINTS=true; M4 removes them, Cognito hosted login replaces /dev/token):
  GET  /dev/users                         the dev directory (who you can act as)
  POST /dev/token  {user}                 mint a dev token for that user
  GET  /dev/claims                        fixture claim list + assigned adjuster (to pick test cases)
  GET  /dev/audit?request_id=|claim_id=   audit rows for one request, or a claim's whole trail
  POST /dev/reset?claim_id=               erase recommendations, decisions and audit rows (one claim or all);
                                          in-process fixture backend + local JSONL audit only (demo re-recording)

Source: architecture.md flows 2, 11, 12 and "Box by box" (ClaimSense API; Web UI = adjuster console); contracts.md
"Caller identity" and R9-R12; success-criteria.md guardrails 1 and 3, criterion 3; CHARTER.md section 8, M4
"Integration and access control" (auth on every route, every call audited).
"""
from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .. import PIPELINE_VERSION
from ..access.audit import AuditSink
from ..access.boundary import DataAccessBoundary
from ..access.identity import DEV_DIRECTORY, Caller, caller_from_bearer, resolve_caller
from ..access.remote_boundary import RemoteBoundary
from ..access.tokens import ensure_configured
from ..app import build
from ..config import SETTINGS
from ..contracts import derive_status
from ..decisions import decide
from ..integrations import FixtureClientSystems
from ..integrations.errors import BoundaryError, Unauthenticated
from ..pipeline import AssessRequest, assess, load_dossier, new_request_id

log = logging.getLogger("claimsense.api")
STATIC = Path(__file__).resolve().parent / "static"


class AssessBody(BaseModel):
    """Body of POST .../assess. Extra fields are rejected (422), so a caller can't smuggle in an "outcome"."""
    model_config = ConfigDict(extra="forbid")
    message: Optional[str] = Field(default=None, max_length=2000)
    run_id: Optional[str] = Field(default=None, max_length=100)


class DecisionBody(BaseModel):
    """Body of POST .../decision: confirm or override, the final outcome, and the override reason (R11)."""
    model_config = ConfigDict(extra="forbid")
    decision: Literal["CONFIRMED", "OVERRIDDEN"]
    final_outcome: Optional[Literal["APPROVE", "FLAG", "ROUTE", "DENY"]] = None
    reason: Optional[str] = Field(default=None, max_length=1000)


class TokenBody(BaseModel):
    """Body of POST /dev/token."""
    model_config = ConfigDict(extra="forbid")
    user: str


def _error(status: int, code: str, message: str, request_id: str) -> JSONResponse:
    """An ErrorBody response {code, message, request_id} (contracts.md "Errors on every endpoint")."""
    return JSONResponse(status_code=status, content={"code": code, "message": message, "request_id": request_id},
                        headers={"X-Request-Id": request_id})


def create_app(brain: str | None = None, dev_endpoints: bool | None = None, persist: bool = True) -> FastAPI:
    """Build the FastAPI app with every route listed in the module docstring. The auth gate verifies the bearer
    token on every /v1 path first (401 otherwise); each route then goes through the boundary, so entitlement
    and audit apply."""
    ensure_configured()                                   # bad auth settings fail at startup, not per request
    core = build(brain, persist=persist)
    dev = SETTINGS.dev_endpoints if dev_endpoints is None else dev_endpoints
    app = FastAPI(title="ClaimSense API", version=PIPELINE_VERSION, docs_url="/docs")
    app.state.core = core

    @app.middleware("http")
    async def auth_gate(request: Request, call_next):
        """The one auth check for every /v1 route, run BEFORE routing and body validation, so an
        unauthenticated caller always gets 401 (never a 422 that describes the request schema) and a new
        /v1 route can't forget the check. PLACEHOLDER verifier (M4: Cognito JWT via JWKS, RS256).
        Source: architecture.md flow 2 ("Auth middleware on every route; missing or bad token -> 401");
        contracts.md "Caller identity"; tests/test_auth_every_route.py walks every route."""
        if not request.url.path.startswith("/v1/"):
            return await call_next(request)        # public: /health, /, /docs, /openapi.json, /dev/* (dev only)
        rid = request.headers.get("X-Request-Id") or new_request_id()
        try:
            request.state.caller = caller_from_bearer(request.headers.get("Authorization", ""), rid)
        except Unauthenticated as e:
            return _error(401, "unauthenticated", e.message, rid)
        return await call_next(request)

    def _caller(request: Request) -> Caller:
        """The Caller the auth gate verified for this request; the same token is forwarded downstream."""
        return request.state.caller

    @app.get("/health")
    def health():
        """Liveness check, no auth: used by the compose healthcheck (and the ALB in AWS). `boundary` says whether
        client data goes through the in-process boundary or the boundary service."""
        remote = isinstance(core.boundary, RemoteBoundary)
        return {"status": "ok", "pipeline_version": PIPELINE_VERSION, "brain": core.brain.name,
                "boundary": "service" if remote else "in-process",
                "backend": "via boundary service" if remote else SETTINGS.backend}

    @app.get("/", include_in_schema=False)
    def index():
        """The adjuster console page (architecture.md "Box by box": Web UI)."""
        return FileResponse(STATIC / "index.html")

    @app.get("/auth/config")
    def auth_config():
        """Public: how the console signs in. dev = pick a dev user (/dev/token); cognito = the hosted login page
        (authorization code + PKCE). Only public identifiers: no secret exists (the app client is public)."""
        if SETTINGS.auth != "cognito":
            return {"mode": "dev"}
        return {"mode": "cognito", "region": SETTINGS.cognito_region, "domain": SETTINGS.cognito_domain,
                "client_id": SETTINGS.cognito_client_id, "scope": "openid"}

    @app.post("/v1/claims/{claim_id}/assess")
    async def assess_claim(claim_id: str, body: AssessBody, request: Request):
        """Run the pipeline for one claim and return the labelled recommendation (200) or the refusal (403/404).
        architecture.md flow 2 and 11."""
        caller = _caller(request)
        r = await assess(AssessRequest(claim_id=claim_id, message=body.message, run_id=body.run_id),
                         caller, core.boundary, core.brain)
        return JSONResponse(status_code=r.http_status, content=r.model_dump(mode="json"),
                            headers={"X-Request-Id": caller.request_id})

    @app.get("/v1/claims/{claim_id}/dossier")
    def dossier(claim_id: str, request: Request):
        """The code-computed dossier only, no model (document text left out). DECISIONS.md 2026-11-17 spine."""
        caller = _caller(request)
        try:
            d = load_dossier(caller, claim_id, core.boundary)
        except BoundaryError as e:
            return _error(e.http_status, e.code, e.message, caller.request_id)
        return JSONResponse(content=d.model_dump(mode="json", exclude={"document_texts"}),
                            headers={"X-Request-Id": caller.request_id})

    def _ok(content, caller: Caller, status: int = 200) -> JSONResponse:
        """A JSON response that echoes the X-Request-Id."""
        return JSONResponse(status_code=status, content=content, headers={"X-Request-Id": caller.request_id})

    @app.get("/v1/claims")
    def worklist(request: Request, assigned_to: Optional[str] = None, all: bool = False):
        """Your claims by default. claims_manager / siu: `assigned_to=<user>` or `all=true`.
        Source: contracts.md section 1 worklist; stakeholders.md entitlement model."""
        caller = _caller(request)
        try:
            items = core.boundary.list_claims(caller, None if all else (assigned_to or caller.user))
        except BoundaryError as e:
            return _error(e.http_status, e.code, e.message, caller.request_id)
        return _ok([i.model_dump(mode="json") for i in items], caller)

    @app.get("/v1/claims/{claim_id}")
    def claim_detail(claim_id: str, request: Request):
        """The console's claim page: claim, policy, documents, linked claims and the recommendation history, each
        recommendation marked PENDING / CONFIRMED / OVERRIDDEN / SUPERSEDED, plus whether this user may decide
        (R9). Source: contracts.md R4, R9-R12."""
        caller = _caller(request)
        b = core.boundary
        try:
            claim = b.read_claim(caller, claim_id)
            recs, decs = b.read_recommendation_history(caller, claim_id)
            policy = b.read_policy(caller, claim)
            docs = b.list_documents(caller, claim_id)
            linked = b.read_linked_claims(caller, claim)
        except BoundaryError as e:
            return _error(e.http_status, e.code, e.message, caller.request_id)
        rid, outcome, status = derive_status(recs, decs)
        by_rec = {d.recommendation_id: d for d in decs}
        history = []
        for r in recs:
            d = by_rec.get(r.recommendation_id)
            history.append({**r.model_dump(mode="json", exclude={"idempotency_key"}),
                            "status": d.decision if d else ("PENDING" if r.recommendation_id == rid else "SUPERSEDED"),
                            "decision": d.model_dump(mode="json", exclude={"idempotency_key"}) if d else None})
        return _ok({"claim": claim.model_dump(mode="json"), "policy": policy.model_dump(mode="json"),
                    "documents": [m.model_dump(mode="json") for m in docs],
                    "linked_claims": [x.model_dump(mode="json") for x in linked],
                    "recommendations": history,
                    "latest_recommendation_id": rid, "latest_outcome": outcome, "recommendation_status": status,
                    "can_decide": caller.user == claim.assigned_adjuster or "claims_manager" in caller.roles},
                   caller)

    @app.post("/v1/claims/{claim_id}/recommendations/{recommendation_id}/decision")
    def decision(claim_id: str, recommendation_id: str, body: DecisionBody, request: Request):
        """Confirm or override a recommendation: 201 new, 200 replay. Source: contracts.md R9-R12;
        success-criteria.md criterion 3; architecture.md flow 12."""
        caller = _caller(request)
        try:
            ack = decide(core.boundary, caller, claim_id, recommendation_id, body.decision,
                         body.final_outcome, body.reason)
        except BoundaryError as e:
            return _error(e.http_status, e.code, e.message, caller.request_id)
        return _ok(ack.model_dump(mode="json"), caller, 201 if ack.created else 200)

    if dev and SETTINGS.auth == "dev":                    # with Cognito, a dev token would be refused anyway
        @app.get("/dev/users", tags=["dev"])
        def dev_users():
            """Dev only: the synthetic users and their roles."""
            return [{"user": u, "roles": r} for u, r in DEV_DIRECTORY.items()]

        @app.post("/dev/token", tags=["dev"])
        def dev_token(body: TokenBody):
            """Dev only: mint a token for a dev user (Cognito sign-in replaces this with CLAIMSENSE_AUTH=cognito)."""
            try:
                c = resolve_caller(body.user)
            except BoundaryError as e:
                raise HTTPException(401, e.message) from None
            return {"user": c.user, "roles": list(c.roles), "token": c.token}

    if dev:

        @app.get("/dev/claims", tags=["dev"])
        def dev_claims():
            """Dev only: every fixture claim and its adjuster, to pick allowed / refused test cases (the M4
            two-user test, CHARTER.md section 8)."""
            with open(SETTINGS.fixture_dir / "claimsense_claims.csv", encoding="utf-8-sig", newline="") as f:
                return [{k: row[k] for k in ("claim_id", "assigned_adjuster", "incident_type", "claim_status",
                                             "repair_estimate_usd")} for row in csv.DictReader(f)]

        @app.get("/dev/audit", tags=["dev"])
        def dev_audit(request_id: Optional[str] = None, claim_id: Optional[str] = None):
            """One request's rows, or a claim's whole trail: every request that touched the claim (its policy,
            documents, linked VIN and decisions included). Read from the one audit trail, which the boundary owns
            (in-process, or the boundary service's /dev/audit). Dev only: shows the M4 evidence "every call
            audited" (CHARTER.md section 8; contracts.md "Audit record"; DECISIONS.md 2026-12-21)."""
            try:
                rows = core.boundary.audit_trail(request_id=request_id, claim_id=claim_id)
            except BoundaryError as e:
                raise HTTPException(502, f"audit trail unavailable: {e.message}") from None
            return [r.model_dump(mode="json") for r in rows]

        b = core.boundary
        if (isinstance(b, DataAccessBoundary) and isinstance(b.systems, FixtureClientSystems)
                and isinstance(b.audit, AuditSink)):
            @app.post("/dev/reset", tags=["dev"])
            def dev_reset(claim_id: Optional[str] = None):
                """Dev only, local demo: erase what ClaimSense did (recommendations, decisions and their audit
                rows), for one claim or everything, so a scene can be recorded again. Registered only for the
                in-process fixture backend with the local JSONL audit: never with the boundary service (compose),
                DynamoDB (AWS) or the http backend, where the trail stays append-only."""
                removed = b.systems.reset(claim_id)
                removed["audit_rows"] = b.audit.dev_reset(claim_id)
                log.warning("dev reset (%s): %s", claim_id or "all claims", removed)
                return {"claim_id": claim_id, "removed": removed}

    _document_auth(app)
    return app


def _document_auth(app: FastAPI) -> None:
    """Swagger (/docs): Authorize button for /v1 routes and an optional X-Request-Id field. Docs only;
    the auth gate middleware still enforces the token. Get one from POST /dev/token or
    `python -m claimsense.access.dev_tokens carol`."""
    from fastapi.openapi.utils import get_openapi

    def openapi():
        """Build the OpenAPI schema once, adding bearer auth and the X-Request-Id header to every /v1 route."""
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(title=app.title, version=app.version, routes=app.routes,
                             description="Click **Authorize** and paste a dev token "
                                         "(POST /dev/token, or `python -m claimsense.access.dev_tokens carol`).")
        schema.setdefault("components", {})["securitySchemes"] = {
            "bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}}
        for path, ops in schema.get("paths", {}).items():
            if not path.startswith("/v1/"):
                continue
            for op in ops.values():
                op["security"] = [{"bearerAuth": []}]
                op.setdefault("parameters", []).append(
                    {"name": "X-Request-Id", "in": "header", "required": False,
                     "description": "Correlation id; generated if left empty",
                     "schema": {"type": "string"}})
        app.openapi_schema = schema
        return schema

    app.openapi = openapi
