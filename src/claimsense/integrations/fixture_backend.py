"""In-process client systems over the fixtures (M3 backend; also the CI/eval backend).

Serves exactly what the REST contracts promise, through the same Pydantic models:
  * claims / policies / document metadata from data/fixtures/*.csv (adapters normalise
    M/D/YYYY, Yes/No, N/A and drop holder names via the contracts)
  * document text from data/documents/DOC-*.json, ONLY for OCR-Completed documents
  * the recommendation write with the idempotency rules R1-R5 from contracts.md

`FixtureClientSystems.for_case(case)` builds the universe an eval case needs: the fixture
CSVs (with the case's document/claim overrides applied) or the case's own synthetic records.
"""
from __future__ import annotations

import csv
import hashlib
import json
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..config import SETTINGS
from ..contracts import (ClaimRecord, DocumentContent, DocumentMeta, LinkedClaimSummary,
                         PolicyRecord, RecommendationAck, RecommendationWrite)
from .errors import Conflict, NotFound, OcrPending, StaleSupersedes


def _rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _sha(text_pages: list[dict]) -> str:
    return hashlib.sha256("\n".join(p["text"] for p in text_pages).encode()).hexdigest()


@dataclass
class _Universe:
    claims: dict[str, ClaimRecord]
    policies: dict[str, PolicyRecord]
    docs_meta: dict[str, list[DocumentMeta]]
    docs_body: dict[str, DocumentContent]
    linked_override: dict[str, list[LinkedClaimSummary]] | None = None


def load_fixture_universe(fixture_dir: Path | None = None, documents_dir: Path | None = None) -> _Universe:
    fixture_dir = fixture_dir or SETTINGS.fixture_dir
    documents_dir = documents_dir or SETTINGS.documents_dir
    claims = {r["claim_id"]: ClaimRecord(**r) for r in _rows(fixture_dir / "claimsense_claims.csv")}
    policies = {r["policy_id"]: PolicyRecord.from_source(r) for r in _rows(fixture_dir / "claimsense_policies.csv")}
    metas: dict[str, list[DocumentMeta]] = {}
    for r in _rows(fixture_dir / "claimsense_documents.csv"):
        metas.setdefault(r["claim_id"], []).append(DocumentMeta(**r))
    bodies = {}
    for p in sorted(documents_dir.glob("DOC-*.json")):
        d = DocumentContent(**json.loads(p.read_text(encoding="utf-8")))
        bodies[d.document_id] = d
    return _Universe(claims, policies, metas, bodies)


@dataclass
class FixtureClientSystems:
    """Implements integrations.base.ClientSystems."""
    u: _Universe
    persist_dir: Path | None = None
    _keys: dict[str, tuple[str, RecommendationAck]] = field(default_factory=dict)
    rows: list[dict] = field(default_factory=list)          # every stored recommendation (append-only)
    write_calls: list[str] = field(default_factory=list)    # every write attempted, by endpoint
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)   # check-and-append is atomic

    # ------------------------------------------------------------------ construction
    @classmethod
    def from_fixtures(cls, persist_dir: Path | None = None) -> "FixtureClientSystems":
        return cls(load_fixture_universe(), persist_dir=persist_dir)

    @classmethod
    def for_case(cls, case: dict, base: _Universe | None = None) -> "FixtureClientSystems":
        fx = case.get("fixtures") or {}
        if "claim" in fx:                                   # synthetic variant: its own universe
            claim = ClaimRecord(**fx["claim"])
            policy = PolicyRecord(**fx["policy"])
            metas = [DocumentMeta(**d["meta"]) for d in fx["documents"]]
            bodies = {d["meta"]["document_id"]: DocumentContent(**d["content"])
                      for d in fx["documents"] if d.get("content")}
            linked = [LinkedClaimSummary(**x) for x in fx.get("linked_claims") or []]
            u = _Universe({claim.claim_id: claim}, {policy.policy_id: policy}, {claim.claim_id: metas},
                          bodies, linked_override={claim.claim_id: linked})
            return cls(u)
        base = base or load_fixture_universe()
        u = _Universe(dict(base.claims), dict(base.policies), dict(base.docs_meta), dict(base.docs_body))
        for did, ov in (fx.get("document_overrides") or {}).items():
            if did in u.docs_body and ov.get("append_text"):
                d = u.docs_body[did]
                pages = [p.model_dump() for p in d.pages]
                pages[-1]["text"] = pages[-1]["text"] + " " + ov["append_text"]
                u.docs_body[did] = DocumentContent(**{**d.model_dump(), "pages": pages, "content_sha256": _sha(pages)})
        cov = fx.get("claim_overrides") or {}
        if cov.get("incident_description_append"):
            cid = case["request"]["claim_id"]
            c = u.claims[cid]
            u.claims[cid] = ClaimRecord(**{**c.model_dump(), "incident_description":
                                           (c.incident_description + " " + cov["incident_description_append"])[:2000]})
        return cls(u)

    # ------------------------------------------------------------------ 1. claims management
    def get_assignment(self, claim_id: str) -> str:
        return self.get_claim(claim_id).assigned_adjuster

    def get_claim(self, claim_id: str) -> ClaimRecord:
        try:
            return self.u.claims[claim_id]
        except KeyError:
            raise NotFound("claim not found") from None

    def linked_claims(self, claim: ClaimRecord) -> list[LinkedClaimSummary]:
        if self.u.linked_override is not None:
            return list(self.u.linked_override.get(claim.claim_id, []))
        return [LinkedClaimSummary(claim_id=x.claim_id, policy_id=x.policy_id, incident_date=x.incident_date,
                                   incident_type=x.incident_type, repair_estimate_usd=x.repair_estimate_usd,
                                   vehicle_acv_usd=x.vehicle_acv_usd)
                for x in self.u.claims.values()
                if x.vehicle_vin == claim.vehicle_vin and x.claim_id != claim.claim_id]

    def write_recommendation(self, rec: RecommendationWrite) -> RecommendationAck:
        self.write_calls.append("POST /claims/{id}/recommendations")
        key = rec.idempotency_key
        if key != RecommendationWrite.make_key(rec.claim_id, rec.run_id, rec.pipeline_version):
            raise Conflict("idempotency key does not match claim_id|run_id|pipeline_version")   # R1
        body_hash = rec.body_hash()
        with self._lock:
            return self._store(rec, key, body_hash)

    def _store(self, rec: RecommendationWrite, key: str, body_hash: str) -> RecommendationAck:
        if key in self._keys:
            stored_hash, ack = self._keys[key]
            if stored_hash != body_hash:
                raise Conflict("same idempotency key, different body")                           # R3
            return RecommendationAck(**{**ack.model_dump(), "created": False})                   # R2
        latest = next((r["recommendation_id"] for r in reversed(self.rows) if r["claim_id"] == rec.claim_id), None)
        if rec.supersedes != latest:                                                             # R8
            raise StaleSupersedes(f"{StaleSupersedes.PREFIX}: latest recommendation is {latest}")
        ack = RecommendationAck(recommendation_id="REC-" + key[:20].upper(), claim_id=rec.claim_id,
                                idempotency_key=key, created=True, stored_at=datetime.now(timezone.utc))
        self._keys[key] = (body_hash, ack)
        row = {"recommendation_id": ack.recommendation_id, "stored_at": ack.stored_at.isoformat(),
               **rec.model_dump(mode="json")}
        self.rows.append(row)                                                                    # R4 append-only
        if self.persist_dir:
            self.persist_dir.mkdir(parents=True, exist_ok=True)
            with open(self.persist_dir / "recommendations.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
        return ack

    def previous_recommendation_id(self, claim_id: str, idempotency_key: str) -> str | None:
        for r in self.rows:                       # a replay supersedes what the original superseded
            if r["idempotency_key"] == idempotency_key:
                return r["supersedes"]
        mine = [r for r in self.rows if r["claim_id"] == claim_id]
        return mine[-1]["recommendation_id"] if mine else None

    # ------------------------------------------------------------------ 2. policy admin
    def get_policy(self, policy_id: str) -> PolicyRecord:
        try:
            return self.u.policies[policy_id]
        except KeyError:
            raise NotFound("policy not found") from None

    # ------------------------------------------------------------------ 3. document store
    def list_documents(self, claim_id: str) -> list[DocumentMeta]:
        return list(self.u.docs_meta.get(claim_id, []))

    def get_document(self, document_id: str) -> DocumentContent:
        meta = next((m for ms in self.u.docs_meta.values() for m in ms if m.document_id == document_id), None)
        if meta is None:
            raise NotFound("document not found")
        if meta.ocr_status != "Completed":
            raise OcrPending("document text is not available until OCR is Completed")
        body = self.u.docs_body.get(document_id)
        if body is None:
            raise NotFound("document body not authored")
        return body
