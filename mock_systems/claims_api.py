"""Mock CLAIMS MANAGEMENT system.

  GET  /claims/{claim_id}                               -> raw claim record (source formats)
  GET  /claims?vehicle_vin={vin}&view=summary           -> minimal summaries for that VIN
  GET  /claims?assigned_adjuster={user}&view=summary    -> worklist (own list; claims_manager/siu: anyone's)
  GET  /claims?view=summary                             -> every claim (claims_manager/siu only)
  GET  /claims/{claim_id}/recommendations               -> recommendations stored for the claim
  POST /claims/{claim_id}/recommendations               -> idempotent write (R1-R8 in contracts.md)
  GET  /claims/{claim_id}/decisions                     -> adjuster decisions stored for the claim
  POST /claims/{claim_id}/recommendations/{rec}/decision -> confirm / override (R9-R12)

There is deliberately NO endpoint that changes claim_status, reserves or payments.

Source: contracts.md section 1, R1-R12; problem-statement.md constraint (a licensed adjuster stays accountable);
stakeholders.md entitlement model (worklist and R9 roles). Re-checks R9 against the token, as a real system must.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from threading import Lock

from typing import Optional

from fastapi import Body, Header, Query, Request
from fastapi.responses import JSONResponse

from .common import ROOT, RUNTIME, ApiError, append_jsonl, as_json_types, create_app, read_csv

sys.path.insert(0, str(ROOT / "src"))
from claimsense.contracts import (DecisionWrite, RecommendationWrite,  # noqa: E402  (the server validates the same contract)
                                  derive_status)

INTS = {"vehicle_year", "vehicle_acv_usd", "repair_estimate_usd", "prior_claims_12mo"}
CLAIMS = {r["claim_id"]: as_json_types(r, INTS, {"fraud_risk_score"}) for r in read_csv("claimsense_claims.csv")}

app = create_app("claims-management")
_lock = Lock()
_keys: dict[str, tuple[str, dict]] = {}        # idempotency key -> (body hash, ack)   (R6: survives restarts via STORE)
_rows: list[dict] = []                         # append-only (R4)
STORE = RUNTIME / "claims_recommendations.jsonl"
_SERVER_FIELDS = ("recommendation_id", "stored_at", "written_by")
_dkeys: dict[str, tuple[str, dict]] = {}       # decision idempotency key -> (body hash, ack)
_decisions: list[dict] = []                    # append-only (R12)
DECISION_STORE = RUNTIME / "claims_decisions.jsonl"
ELEVATED = {"claims_manager", "siu"}


def _body_hash(rec: RecommendationWrite) -> str:
    """Hash of the body, to tell a replay (R2) from a conflict (R3)."""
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


def _load_decisions() -> int:
    """Rebuild the decision log and its keys from DECISION_STORE on startup (R10, R12)."""
    if not DECISION_STORE.exists():
        return 0
    for line in DECISION_STORE.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
            d = DecisionWrite(**{k: v for k, v in row.items() if k not in ("decision_id", "decided_at")})
        except Exception:
            continue
        if d.idempotency_key in _dkeys:
            continue
        _dkeys[d.idempotency_key] = (d.body_hash(), _decision_ack(row))
        _decisions.append(row)
    return len(_decisions)


def _decision_ack(row: dict) -> dict:
    """The DecisionAck for a stored decision row."""
    return {"decision_id": row["decision_id"], "claim_id": row["claim_id"],
            "recommendation_id": row["recommendation_id"], "idempotency_key": row["idempotency_key"],
            "created": True, "decided_at": row["decided_at"]}


LOADED = _load_store()
LOADED_DECISIONS = _load_decisions()


def _claim(claim_id: str) -> dict:
    """The raw claim row, or 404."""
    c = CLAIMS.get(claim_id)
    if not c:
        raise ApiError(404, "not_found", "claim not found")
    return c


@app.get("/claims/{claim_id}")
def get_claim(claim_id: str):
    """GET /claims/{claim_id}: the raw claim record in source formats."""
    return _claim(claim_id)


@app.get("/claims")
def list_claims(request: Request, view: str = Query(...), vehicle_vin: Optional[str] = Query(None),
                assigned_adjuster: Optional[str] = Query(None)):
    """GET /claims?view=summary with vehicle_vin (linked-claim summaries, data-findings.md F5) or
    assigned_adjuster (a worklist: your own, or anyone's / all for claims_manager / siu)."""
    if view != "summary":
        raise ApiError(400, "validation_error", "only view=summary is offered")
    if vehicle_vin:
        return [{k: c[k] for k in ("claim_id", "policy_id", "incident_date", "incident_type",
                                   "repair_estimate_usd", "vehicle_acv_usd")}
                for c in CLAIMS.values() if c["vehicle_vin"] == vehicle_vin]
    elevated = bool(ELEVATED & set(getattr(request.state, "roles", [])))
    if assigned_adjuster is None and not elevated:
        raise ApiError(403, "forbidden", "listing every claim needs claims_manager or siu")
    if assigned_adjuster is not None and assigned_adjuster != request.state.user and not elevated:
        raise ApiError(403, "forbidden", "you may list only your own claims")
    out = []
    for c in CLAIMS.values():
        if assigned_adjuster is not None and c["assigned_adjuster"] != assigned_adjuster:
            continue
        rid, outcome, status = derive_status([r for r in _rows if r["claim_id"] == c["claim_id"]],
                                             [d for d in _decisions if d["claim_id"] == c["claim_id"]])
        out.append({**{k: c[k] for k in ("claim_id", "policy_id", "incident_date", "incident_type",
                                          "repair_estimate_usd", "claim_status", "assigned_adjuster")},
                    "latest_recommendation_id": rid, "latest_outcome": outcome, "recommendation_status": status})
    return out


@app.get("/claims/{claim_id}/recommendations")
def list_recommendations(claim_id: str):
    """GET /claims/{claim_id}/recommendations: stored rows, oldest first (R4)."""
    _claim(claim_id)
    return [r for r in _rows if r["claim_id"] == claim_id]


@app.post("/claims/{claim_id}/recommendations")
def write_recommendation(claim_id: str, request: Request, body: dict = Body(...),
                         idempotency_key: str = Header(..., alias="Idempotency-Key")):
    """POST /claims/{claim_id}/recommendations: validate the body against the contract, then apply R1 (key),
    R2 (replay), R3 (conflict), R8 (stale supersedes) and R4 (append-only, persisted) under a lock."""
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


@app.get("/claims/{claim_id}/decisions")
def list_decisions(claim_id: str):
    """GET /claims/{claim_id}/decisions: stored decisions, oldest first (R12)."""
    _claim(claim_id)
    return [d for d in _decisions if d["claim_id"] == claim_id]


@app.post("/claims/{claim_id}/recommendations/{recommendation_id}/decision")
def write_decision(claim_id: str, recommendation_id: str, request: Request, body: dict = Body(...),
                   idempotency_key: str = Header(..., alias="Idempotency-Key")):
    """POST .../recommendations/{rec}/decision: re-check R9 against the token, validate (R11), then under a lock
    apply R10 (replay / already_decided / latest only), R11 (outcome matches the stored row) and R12 (own record)."""
    claim = _claim(claim_id)
    user, roles = request.state.user, set(getattr(request.state, "roles", []))
    if user != claim["assigned_adjuster"] and "claims_manager" not in roles:                          # R9
        raise ApiError(403, "forbidden", "only the assigned adjuster or a claims manager may decide")
    try:
        d = DecisionWrite(**body)
    except Exception as e:                                                                            # incl. R11
        raise ApiError(400, "validation_error", f"body does not match DecisionWrite: {str(e)[:200]}")
    if d.claim_id != claim_id or d.recommendation_id != recommendation_id:
        raise ApiError(400, "validation_error", "claim_id / recommendation_id in body do not match the path")
    if d.idempotency_key != idempotency_key:
        raise ApiError(400, "validation_error", "Idempotency-Key header does not match the body")
    if d.decided_by != user:                                                                          # R9
        raise ApiError(403, "forbidden", "decided_by must be the token subject")
    if idempotency_key != DecisionWrite.make_key(claim_id, recommendation_id):
        raise ApiError(409, "conflict", "idempotency key is not sha256(claim_id|recommendation_id|decision)")
    body_hash = d.body_hash()
    with _lock:
        if idempotency_key in _dkeys:                                                                 # R10
            stored_hash, ack = _dkeys[idempotency_key]
            if stored_hash != body_hash:
                raise ApiError(409, "conflict", "already_decided: this recommendation has a different decision")
            return JSONResponse(status_code=200, content={**ack, "created": False})
        mine = [r for r in _rows if r["claim_id"] == claim_id]
        rec = next((r for r in mine if r["recommendation_id"] == recommendation_id), None)
        if rec is None:
            raise ApiError(404, "not_found", "recommendation not found")
        if mine[-1]["recommendation_id"] != recommendation_id:                                       # R10
            raise ApiError(409, "conflict", f"not_latest: latest recommendation is {mine[-1]['recommendation_id']}")
        if rec["outcome"] != d.recommended_outcome:                                                   # R11
            raise ApiError(409, "conflict", "recommended_outcome does not match the stored recommendation")
        row = {"decision_id": "DEC-" + idempotency_key[:20].upper(),
               "decided_at": datetime.now(timezone.utc).isoformat(), **d.model_dump(mode="json")}
        ack = _decision_ack(row)
        _dkeys[idempotency_key] = (body_hash, ack)
        _decisions.append(row)                                                                        # R12
        append_jsonl(DECISION_STORE, row)
    return JSONResponse(status_code=201, content=ack)
