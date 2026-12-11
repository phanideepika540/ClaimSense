"""ClaimSense API: the service the adjuster UI calls. Same pipeline as the CLI.

Kept for M4 (the product API):
  GET  /health
  POST /v1/claims/{claim_id}/assess      body {message?, run_id?}   -> AssessmentResponse (status = http_status)
  GET  /v1/claims/{claim_id}/dossier                                 -> deterministic dossier, no model
  GET  /                                                             -> the test page (static/index.html)

  Every /v1 route: `Authorization: Bearer <JWT>` (401 otherwise); optional `X-Request-Id` (generated if absent).
  The user's token is verified here and forwarded to the client systems (no service account).
  M4: `_caller` verifies the Cognito JWT (JWKS, RS256) instead of the dev HS256 token.

Dev only (CLAIMSENSE_DEV_ENDPOINTS=true; M4 removes them, Cognito hosted login replaces /dev/token):
  GET  /dev/users                         the dev directory (who you can act as)
  POST /dev/token  {user}                 mint a dev token for that user
  GET  /dev/claims                        fixture claim list + assigned adjuster (to pick test cases)
  GET  /dev/audit?request_id=             audit rows this process wrote for one request
"""
from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Optional

import jwt
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .. import PIPELINE_VERSION
from ..access import dev_tokens
from ..access.identity import DEV_DIRECTORY, Caller, resolve_caller
from ..app import build
from ..config import SETTINGS
from ..integrations.errors import BoundaryError
from ..pipeline import AssessRequest, assess, load_dossier, new_request_id

log = logging.getLogger("claimsense.api")
STATIC = Path(__file__).resolve().parent / "static"


class AssessBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: Optional[str] = Field(default=None, max_length=2000)
    run_id: Optional[str] = Field(default=None, max_length=100)


class TokenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user: str


def _error(status: int, code: str, message: str, request_id: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": code, "message": message, "request_id": request_id})


def create_app(brain: str | None = None, dev_endpoints: bool | None = None, persist: bool = True) -> FastAPI:
    core = build(brain, persist=persist)
    dev = SETTINGS.dev_endpoints if dev_endpoints is None else dev_endpoints
    app = FastAPI(title="ClaimSense API", version=PIPELINE_VERSION, docs_url="/docs")
    app.state.core = core

    def _caller(request: Request) -> Caller:
        """PLACEHOLDER (M4: Cognito). Bearer JWT -> Caller; the same token is forwarded downstream."""
        rid = request.headers.get("X-Request-Id") or new_request_id()
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise _AuthError(rid, "missing bearer token")
        token = auth[7:]
        try:
            claims = dev_tokens.verify(token)
        except jwt.PyJWTError as e:
            raise _AuthError(rid, f"invalid token: {type(e).__name__}") from None
        return Caller(user=claims["sub"], roles=tuple(claims.get("roles", [])), request_id=rid, token=token)

    @app.exception_handler(_AuthError)
    async def _auth_error(request: Request, e: "_AuthError"):
        return _error(401, "unauthenticated", e.message, e.request_id)

    @app.get("/health")
    def health():
        return {"status": "ok", "pipeline_version": PIPELINE_VERSION, "brain": core.brain.name,
                "backend": SETTINGS.backend}

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.post("/v1/claims/{claim_id}/assess")
    async def assess_claim(claim_id: str, body: AssessBody, request: Request):
        caller = _caller(request)
        r = await assess(AssessRequest(claim_id=claim_id, message=body.message, run_id=body.run_id),
                         caller, core.boundary, core.brain)
        return JSONResponse(status_code=r.http_status, content=r.model_dump(mode="json"),
                            headers={"X-Request-Id": caller.request_id})

    @app.get("/v1/claims/{claim_id}/dossier")
    def dossier(claim_id: str, request: Request):
        caller = _caller(request)
        try:
            d = load_dossier(caller, claim_id, core.boundary)
        except BoundaryError as e:
            return _error(e.http_status, e.code, e.message, caller.request_id)
        return JSONResponse(content=d.model_dump(mode="json", exclude={"document_texts"}),
                            headers={"X-Request-Id": caller.request_id})

    if dev:
        @app.get("/dev/users", tags=["dev"])
        def dev_users():
            return [{"user": u, "roles": r} for u, r in DEV_DIRECTORY.items()]

        @app.post("/dev/token", tags=["dev"])
        def dev_token(body: TokenBody):
            try:
                c = resolve_caller(body.user)
            except BoundaryError as e:
                raise HTTPException(401, e.message) from None
            return {"user": c.user, "roles": list(c.roles), "token": c.token}

        @app.get("/dev/claims", tags=["dev"])
        def dev_claims():
            with open(SETTINGS.fixture_dir / "claimsense_claims.csv", encoding="utf-8-sig", newline="") as f:
                return [{k: row[k] for k in ("claim_id", "assigned_adjuster", "incident_type", "claim_status",
                                             "repair_estimate_usd")} for row in csv.DictReader(f)]

        @app.get("/dev/audit", tags=["dev"])
        def dev_audit(request_id: str):
            return [r.model_dump(mode="json") for r in core.boundary.audit.find(request_id=request_id)]

    _document_auth(app)
    return app


def _document_auth(app: FastAPI) -> None:
    """Swagger (/docs): Authorize button for /v1 routes and an optional X-Request-Id field. Docs only;
    `_caller` still enforces the token. Get one from POST /dev/token or
    `python -m claimsense.access.dev_tokens carol`."""
    from fastapi.openapi.utils import get_openapi

    def openapi():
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


class _AuthError(Exception):
    def __init__(self, request_id: str, message: str):
        self.request_id, self.message = request_id, message
