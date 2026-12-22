"""Shared plumbing for the three mock client systems.

These stand in for the INSURER's systems, so they serve data the way a source system would:
raw source formats (M/D/YYYY dates, "Yes"/"No", "N/A"), and the policy system still returns
holder names. Normalising and minimising is ClaimSense's job, at its adapter, per contracts.md.

Every route except /health:
  * requires `Authorization: Bearer <JWT>` (dev HS256 token, or a Cognito access token with
    CLAIMSENSE_AUTH=cognito; the user's own token, forwarded by the boundary)        -> else 401
  * requires `X-Request-Id`                                                       -> else 400
  * answers errors as ErrorBody {code, message, request_id}
Dev-only knobs (env, read per request): MOCK_FAILURE_RATE (0-1, random 503s to exercise retries),
MOCK_LATENCY_MS (added delay).

Source: contracts.md "Rules that apply to every call" (bearer token, X-Request-Id, ErrorBody); data-findings.md
"Shape" (the source formats); risk-register.md #5 (MOCK_FAILURE_RATE / MOCK_LATENCY_MS exercise retries and
latency before the real systems are reachable).
"""
from __future__ import annotations

import csv
import json
import logging
import os
import random
import sys
import time
from pathlib import Path

import jwt
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from claimsense.access.tokens import verify_token  # noqa: E402  same verifier as ClaimSense: one setting switches all

FIXTURES = ROOT / "data" / "fixtures"
DOCUMENTS = ROOT / "data" / "documents"
RUNTIME = Path(os.environ.get("MOCK_RUNTIME_DIR") or ROOT / ".runtime" / "mock_systems")   # tests point this elsewhere


class ApiError(Exception):
    """Raised by a route to answer with an ErrorBody (status, code, message)."""
    def __init__(self, status: int, code: str, message: str, headers: dict | None = None):
        self.status, self.code, self.message, self.headers = status, code, message, headers or {}


def error_response(status: int, code: str, message: str, request_id: str, headers: dict | None = None):
    """An ErrorBody response {code, message, request_id} (contracts.md "Errors on every endpoint")."""
    return JSONResponse(status_code=status, headers=headers or {},
                        content={"code": code, "message": message[:300], "request_id": request_id or "none"})


def read_csv(name: str) -> list[dict]:
    """Read one of the client's fixture CSVs (data/fixtures/) as served by the source system."""
    with open(FIXTURES / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def as_json_types(row: dict, ints: set[str] = frozenset(), floats: set[str] = frozenset()) -> dict:
    """Numbers become JSON numbers; source quirks (Yes/No, M/D/YYYY, N/A) are kept as the source emits them."""
    out = {}
    for k, v in row.items():
        if k in ints and v not in ("N/A", ""):
            out[k] = int(v)
        elif k in floats:
            out[k] = float(v)
        else:
            out[k] = v
    return out


def create_app(name: str) -> FastAPI:
    """A FastAPI app for one mock system, with the gatekeeper middleware (X-Request-Id 400, bearer token 401,
    optional injected latency / 503s), ErrorBody error handling, /health and Swagger auth."""
    app = FastAPI(title=f"Mock {name}", version="1.0", docs_url="/docs")
    log = logging.getLogger(f"mock.{name}")
    from claimsense.access.tokens import ensure_configured
    ensure_configured()                                # bad auth settings fail at startup

    @app.middleware("http")
    async def gatekeeper(request: Request, call_next):
        """Runs before every route: require X-Request-Id and a valid user token (the caller's own, contracts.md
        "Caller identity"), record who is calling, then apply the dev latency / failure knobs."""
        rid =request.headers.get("X-Request-Id", "")
        if request.url.path in ("/health", "/docs", "/openapi.json"):
            return await call_next(request)
        if not rid:
            return error_response(400, "validation_error", "X-Request-Id header is required", "none")
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return error_response(401, "unauthenticated", "missing bearer token", rid)
        try:
            claims = verify_token(auth[7:])            # dev HS256 or Cognito access token (CLAIMSENSE_AUTH)
        except jwt.PyJWTError as e:
            return error_response(401, "unauthenticated", f"invalid token: {type(e).__name__}", rid)
        request.state.user = claims["sub"]
        request.state.roles = list(claims["roles"])
        request.state.request_id = rid
        delay = float(os.environ.get("MOCK_LATENCY_MS", "0") or 0)
        if delay:
            time.sleep(delay / 1000)
        if random.random() < float(os.environ.get("MOCK_FAILURE_RATE", "0") or 0):
            return error_response(503, "upstream_error", "injected failure (MOCK_FAILURE_RATE)", rid)
        resp = await call_next(request)
        resp.headers["X-Request-Id"] = rid
        log.info("%s %s user=%s -> %s", request.method, request.url.path, request.state.user, resp.status_code)
        return resp

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, e: ApiError):
        """Turn an ApiError into its ErrorBody response."""
        return error_response(e.status, e.code, e.message, getattr(request.state, "request_id", ""), e.headers)

    @app.get("/health")
    def health():
        """Liveness check, no auth (compose healthcheck)."""
        return {"status": "ok", "system": name}

    _document_auth(app)
    return app


def _document_auth(app: FastAPI) -> None:
    """Make Swagger (/docs) usable: an Authorize button for the bearer token and a pre-filled X-Request-Id
    on every route but /health. Docs only; the gatekeeper middleware above still enforces both."""
    from fastapi.openapi.utils import get_openapi

    def openapi():
        """Build the OpenAPI schema once, adding bearer auth and a required X-Request-Id to every route."""
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(title=app.title, version=app.version, routes=app.routes,
                             description="Dev only. Click **Authorize** and paste a token from "
                                         "`python -m claimsense.access.dev_tokens carol`.")
        schema.setdefault("components", {})["securitySchemes"] = {
            "bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}}
        for path, ops in schema.get("paths", {}).items():
            if path == "/health":
                continue
            for op in ops.values():
                op["security"] = [{"bearerAuth": []}]
                op.setdefault("parameters", []).append(
                    {"name": "X-Request-Id", "in": "header", "required": True,
                     "description": "Correlation id; appears in the caller's audit rows",
                     "schema": {"type": "string", "default": "req-swagger"}})
        app.openapi_schema = schema
        return schema

    app.openapi = openapi


def append_jsonl(path: Path, row: dict) -> None:
    """Append one row to a JSONL file: the mock's durable, append-only store (contracts.md R4, R6, R12)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
