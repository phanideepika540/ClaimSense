"""Mock CLAIMS MANAGEMENT system.

  GET  /claims/{claim_id}                               -> raw claim record (source formats)
  GET  /claims?vehicle_vin={vin}&view=summary           -> minimal summaries for that VIN
  GET  /claims/{claim_id}/recommendations               -> recommendations stored for the claim
  POST /claims/{claim_id}/recommendations               -> idempotent write (R1-R8 in contracts.md)

There is deliberately NO endpoint that changes claim_status, reserves or payments.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from threading import Lock

from fastapi import Body, Header, Query, Request
from fastapi.responses import JSONResponse

from .common import ROOT, RUNTIME, ApiError, append_jsonl, as_json_types, create_app, read_csv

sys.path.insert(0, str(ROOT / "M2-design" / "contracts"))
from client_systems import RecommendationWrite  # noqa: E402  (the server validates the same contract)

INTS = {"vehicle_year", "vehicle_acv_usd", "repair_estimate_usd", "prior_claims_12mo"}
CLAIMS = {r["claim_id"]: as_json_types(r, INTS, {"fraud_risk_score"}) for r in read_csv("claimsense_claims.csv")}

app = create_app("claims-management")
_lock = Lock()
_keys: dict[str, tuple[str, dict]] = {}        # idempotency key -> (body hash, ack)   (R6: survives restarts via STORE)
_rows: list[dict] = []                         # append-only (R4)
STORE = RUNTIME / "claims_recommendations.jsonl"
_SERVER_FIELDS = ("recommendation_id", "stored_at", "written_by")


def _body_hash(rec: RecommendationWrite) -> str:
    return hashlib.sha256(json.dumps(rec.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()


def _load_store() -> int:
    """Rebuild memory from STORE on startup, like a system of record: rows (R4), keys for replay (R2/R3)
    and the latest row per claim (R8). Lines that no longer match the contract are skipped, not fatal."""
    if not STORE.exists():
        return 0
    for line in STORE.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
            rec = RecommendationWrite(**{k: v for k, v in row.items() if k not in _SERVER_FIELDS})
        except Exception:
            continue
        if rec.idempotency_key in _keys:
            continue                                   # first write wins, as it did when it was stored
        _keys[rec.idempotency_key] = (_body_hash(rec), {
            "recommendation_id": row["recommendation_id"], "claim_id": rec.claim_id,
            "idempotency_key": rec.idempotency_key, "created": True, "stored_at": row["stored_at"]})
        _rows.append(row)
    return len(_rows)


LOADED = _load_store()


def _claim(claim_id: str) -> dict:
    c = CLAIMS.get(claim_id)
    if not c:
        raise ApiError(404, "not_found", "claim not found")
    return c


@app.get("/claims/{claim_id}")
def get_claim(claim_id: str):
    return _claim(claim_id)


@app.get("/claims")
def linked_summaries(vehicle_vin: str = Query(...), view: str = Query(...)):
    if view != "summary":
        raise ApiError(400, "validation_error", "only view=summary is offered")
    return [{k: c[k] for k in ("claim_id", "policy_id", "incident_date", "incident_type",
                               "repair_estimate_usd", "vehicle_acv_usd")}
            for c in CLAIMS.values() if c["vehicle_vin"] == vehicle_vin]


@app.get("/claims/{claim_id}/recommendations")
def list_recommendations(claim_id: str):
    _claim(claim_id)
    return [r for r in _rows if r["claim_id"] == claim_id]


@app.post("/claims/{claim_id}/recommendations")
def write_recommendation(claim_id: str, request: Request, body: dict = Body(...),
                         idempotency_key: str = Header(..., alias="Idempotency-Key")):
    _claim(claim_id)
    try:
        rec = RecommendationWrite(**body)
    except Exception as e:
        raise ApiError(400, "validation_error", f"body does not match RecommendationWrite: {str(e)[:200]}")
    if rec.claim_id != claim_id:
        raise ApiError(400, "validation_error", "claim_id in body does not match the path")
    if rec.idempotency_key != idempotency_key:
        raise ApiError(400, "validation_error", "Idempotency-Key header does not match the body")
    if idempotency_key != RecommendationWrite.make_key(rec.claim_id, rec.run_id, rec.pipeline_version):   # R1
        raise ApiError(409, "conflict", "idempotency key is not sha256(claim_id|run_id|pipeline_version)")
    body_hash = _body_hash(rec)
    with _lock:
        if idempotency_key in _keys:
            stored_hash, ack = _keys[idempotency_key]
            if stored_hash != body_hash:                                                              # R3
                raise ApiError(409, "conflict", "same Idempotency-Key with a different body")
            return JSONResponse(status_code=200, content={**ack, "created": False})                   # R2
        latest = next((r["recommendation_id"] for r in reversed(_rows) if r["claim_id"] == claim_id), None)
        if rec.supersedes != latest:                                                                  # R8
            raise ApiError(409, "conflict", f"stale_supersedes: latest recommendation is {latest}")
        ack = {"recommendation_id": "REC-" + idempotency_key[:20].upper(), "claim_id": claim_id,
               "idempotency_key": idempotency_key, "created": True,
               "stored_at": datetime.now(timezone.utc).isoformat()}
        _keys[idempotency_key] = (body_hash, ack)
        row = {"recommendation_id": ack["recommendation_id"], "stored_at": ack["stored_at"],
               "written_by": request.state.user, **rec.model_dump(mode="json")}
        _rows.append(row)                                                                             # R4
        append_jsonl(STORE, row)
    return JSONResponse(status_code=201, content=ack)
