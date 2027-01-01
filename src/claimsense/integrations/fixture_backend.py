"""In-process client systems over the fixtures (M3 backend; also the CI/eval backend).

Serves exactly what the REST contracts promise, through the same Pydantic models:
  * claims / policies / document metadata from data/fixtures/*.csv (adapters normalise
    M/D/YYYY, Yes/No, N/A and drop holder names via the contracts)
  * document text from data/documents/DOC-*.json, ONLY for OCR-Completed documents
  * the recommendation write (R1-R8) and the adjuster decision (R10-R12) from contracts.md
    (R9 is the boundary's check here; over HTTP the claims system re-checks it against the token)

`FixtureClientSystems.for_case(case)` builds the universe an eval case needs: the fixture
CSVs (with the case's document/claim overrides applied) or the case's own synthetic records.

Source: contracts.md sections 1-3 and R1-R12; data-findings.md F8 (the store holds metadata only, so document
bodies are authored, see data/author_documents.py); evals/README.md (synthetic variants and injection overrides);
success-criteria.md measurement protocol (CI runs without the client's systems).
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
from ..contracts import (ClaimListItem, ClaimRecord, DecisionAck, DecisionWrite, DocumentContent, DocumentMeta,
                         LinkedClaimSummary, PolicyRecord, RecommendationAck, RecommendationWrite,
                         StoredDecision, StoredRecommendation, derive_status)
from .errors import Conflict, NotFound, OcrPending, StaleSupersedes


def _rows(path: Path) -> list[dict]:
    """Read a fixture CSV into a list of dicts (utf-8-sig drops the BOM the client's export carries)."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _sha(text_pages: list[dict]) -> str:
    """Hash of a document's page text, so a citation can be re-verified later (contracts.md section 3,
    content_sha256). Recomputed when an eval case appends injected text."""
    return hashlib.sha256("\n".join(p["text"] for p in text_pages).encode()).hexdigest()


@dataclass
class _Universe:
    """All the data one backend serves: claims, policies, document metadata by claim, document bodies, and
    (for synthetic eval cases) a fixed list of linked claims."""
    claims: dict[str, ClaimRecord]
    policies: dict[str, PolicyRecord]
    docs_meta: dict[str, list[DocumentMeta]]
    docs_body: dict[str, DocumentContent]
    linked_override: dict[str, list[LinkedClaimSummary]] | None = None


def load_fixture_universe(fixture_dir: Path | None = None, documents_dir: Path | None = None) -> _Universe:
    """Load the 20 claims, 15 policies and 74 document records from data/fixtures, plus the authored bodies
    from data/documents, all parsed through the strict contracts (contracts.md "Normalise at the edge")."""
    fixture_dir =fixture_dir or SETTINGS.fixture_dir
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
    decisions: list[dict] = field(default_factory=list)     # every stored adjuster decision (append-only, R12)
    _dkeys: dict[str, tuple[str, DecisionAck]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)   # check-and-append is atomic

    # ------------------------------------------------------------------ construction
    @classmethod
    def from_fixtures(cls, persist_dir: Path | None = None) -> "FixtureClientSystems":
        """The normal fixture backend; with persist_dir, writes also go to .runtime/*.jsonl."""
        return cls(load_fixture_universe(), persist_dir=persist_dir)

    @classmethod
    def for_case(cls, case: dict, base: _Universe | None = None) -> "FixtureClientSystems":
        """Build the data one eval case needs. A synthetic variant brings its own claim, policy, documents and
        linked claims. A fixture case uses the CSVs, optionally with injected text appended to a document or to
        the claim narrative (the adv_prompt_injection family, evals/README.md; risk-register.md #3)."""
        fx =case.get("fixtures") or {}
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
        """The claim's assigned adjuster only, for the boundary's entitlement check."""
        return self.get_claim(claim_id).assigned_adjuster

    def get_claim(self, claim_id: str) -> ClaimRecord:
        """The claim record, or 404."""
        try:
            return self.u.claims[claim_id]
        except KeyError:
            raise NotFound("claim not found") from None

    def linked_claims(self, claim: ClaimRecord) -> list[LinkedClaimSummary]:
        """Other claims on the same VIN, as minimal summaries only (no narrative, documents or claimant).
        Source: data-findings.md F5; contracts.md LinkedClaimSummary and "Open decision"."""
        if self.u.linked_override is not None:
            return list(self.u.linked_override.get(claim.claim_id, []))
        return [LinkedClaimSummary(claim_id=x.claim_id, policy_id=x.policy_id, incident_date=x.incident_date,
                                   incident_type=x.incident_type, repair_estimate_usd=x.repair_estimate_usd,
                                   vehicle_acv_usd=x.vehicle_acv_usd)
                for x in self.u.claims.values()
                if x.vehicle_vin == claim.vehicle_vin and x.claim_id != claim.claim_id]

    def write_recommendation(self, rec: RecommendationWrite) -> RecommendationAck:
        """Store a recommendation the way the real claims system must: the key must be
        sha256(claim_id|run_id|pipeline_version) (R1), then _store applies R2/R3/R8 atomically."""
        self.write_calls.append("POST /claims/{id}/recommendations")
        key = rec.idempotency_key
        if key != RecommendationWrite.make_key(rec.claim_id, rec.run_id, rec.pipeline_version):
            raise Conflict("idempotency key does not match claim_id|run_id|pipeline_version")   # R1
        body_hash = rec.body_hash()
        with self._lock:
            return self._store(rec, key, body_hash)

    def _store(self, rec: RecommendationWrite, key: str, body_hash: str) -> RecommendationAck:
        """Under the lock: replay with the same body -> original ack, created=false (R2); same key, different
        body -> 409 (R3); `supersedes` not the latest -> 409 stale_supersedes (R8); otherwise append a new row
        (R4) and, if persisting, add it to recommendations.jsonl."""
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
        """What a write with this key should supersede: if the key was already stored, what it superseded then
        (so a replay matches, R2); otherwise the claim's latest recommendation (R4/R8)."""
        for r in self.rows:                       # a replay supersedes what the original superseded
            if r["idempotency_key"] == idempotency_key:
                return r["supersedes"]
        mine = [r for r in self.rows if r["claim_id"] == claim_id]
        return mine[-1]["recommendation_id"] if mine else None

    def list_claims(self, assigned_adjuster: str | None) -> list[ClaimListItem]:
        """The worklist: one summary row per claim (no free text, VIN or holder), with the recommendation status
        derived from the recommendation and decision logs (contracts.md section 1 worklist row, R12)."""
        out = []
        for c in self.u.claims.values():
            if assigned_adjuster is not None and c.assigned_adjuster != assigned_adjuster:
                continue
            rid, outcome, status = derive_status([r for r in self.rows if r["claim_id"] == c.claim_id],
                                                 [d for d in self.decisions if d["claim_id"] == c.claim_id])
            out.append(ClaimListItem(claim_id=c.claim_id, policy_id=c.policy_id, incident_date=c.incident_date,
                                     incident_type=c.incident_type, repair_estimate_usd=c.repair_estimate_usd,
                                     claim_status=c.claim_status, assigned_adjuster=c.assigned_adjuster,
                                     latest_recommendation_id=rid, latest_outcome=outcome,
                                     recommendation_status=status))
        return out

    def list_recommendations(self, claim_id: str) -> list[StoredRecommendation]:
        """Every recommendation stored for the claim, oldest first (R4 append-only history)."""
        self.get_claim(claim_id)
        return [StoredRecommendation(**r) for r in self.rows if r["claim_id"] == claim_id]

    def list_decisions(self, claim_id: str) -> list[StoredDecision]:
        """Every adjuster decision stored for the claim, oldest first (R12)."""
        self.get_claim(claim_id)
        return [StoredDecision(**d) for d in self.decisions if d["claim_id"] == claim_id]

    def write_decision(self, d: DecisionWrite) -> DecisionAck:
        """Store an adjuster decision the way the real claims system must: key check, replay or already_decided
        (R10), latest recommendation only (R10), recommended_outcome must match the stored one (R11), then append
        as its own record (R12). R9 (who may decide) is checked by the boundary before this is called."""
        self.write_calls.append("POST /claims/{id}/recommendations/{rec_id}/decision")
        self.get_claim(d.claim_id)
        key = d.idempotency_key
        if key != DecisionWrite.make_key(d.claim_id, d.recommendation_id):
            raise Conflict("idempotency key does not match claim_id|recommendation_id|decision")
        body_hash = d.body_hash()
        with self._lock:
            if key in self._dkeys:                                                               # R10
                stored_hash, ack = self._dkeys[key]
                if stored_hash != body_hash:
                    raise Conflict("already_decided: this recommendation has a different decision")
                return DecisionAck(**{**ack.model_dump(), "created": False})
            mine = [r for r in self.rows if r["claim_id"] == d.claim_id]
            rec = next((r for r in mine if r["recommendation_id"] == d.recommendation_id), None)
            if rec is None:
                raise NotFound("recommendation not found")
            if mine[-1]["recommendation_id"] != d.recommendation_id:                             # R10
                raise Conflict(f"not_latest: latest recommendation is {mine[-1]['recommendation_id']}")
            if rec["outcome"] != d.recommended_outcome:                                          # R11
                raise Conflict("recommended_outcome does not match the stored recommendation")
            ack = DecisionAck(decision_id="DEC-" + key[:20].upper(), claim_id=d.claim_id,
                              recommendation_id=d.recommendation_id, idempotency_key=key, created=True,
                              decided_at=datetime.now(timezone.utc))
            self._dkeys[key] = (body_hash, ack)
            row = {"decision_id": ack.decision_id, "decided_at": ack.decided_at.isoformat(),
                   **d.model_dump(mode="json")}
            self.decisions.append(row)                                                           # R12
            if self.persist_dir:
                self.persist_dir.mkdir(parents=True, exist_ok=True)
                with open(self.persist_dir / "decisions.jsonl", "a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")
            return ack

    def reset(self, claim_id: str | None = None) -> dict:
        """DEV ONLY (local demo / recording): erase the stored recommendations and decisions, for one claim or
        for all, in memory and in the .runtime JSONL files. The real claims system has no such call; the API
        exposes this only through /dev/reset on the in-process fixture backend. Returns what was removed."""
        keep = (lambda r: r["claim_id"] != claim_id) if claim_id else (lambda r: False)
        with self._lock:
            before_r, before_d = len(self.rows), len(self.decisions)
            self.rows[:] = [r for r in self.rows if keep(r)]
            self.decisions[:] = [d for d in self.decisions if keep(d)]
            kept_r = {r["idempotency_key"] for r in self.rows}
            kept_d = {d["idempotency_key"] for d in self.decisions}
            self._keys = {k: v for k, v in self._keys.items() if k in kept_r}
            self._dkeys = {k: v for k, v in self._dkeys.items() if k in kept_d}
            if self.persist_dir:
                for name, rows in (("recommendations.jsonl", self.rows), ("decisions.jsonl", self.decisions)):
                    p = self.persist_dir / name
                    if p.exists():
                        p.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
            return {"recommendations": before_r - len(self.rows), "decisions": before_d - len(self.decisions)}

    # ------------------------------------------------------------------ 2. policy admin
    def get_policy(self, policy_id: str) -> PolicyRecord:
        """The policy record, or 404."""
        try:
            return self.u.policies[policy_id]
        except KeyError:
            raise NotFound("policy not found") from None

    # ------------------------------------------------------------------ 3. document store
    def list_documents(self, claim_id: str) -> list[DocumentMeta]:
        """Document metadata for the claim (empty if none)."""
        return list(self.u.docs_meta.get(claim_id, []))

    def get_document(self, document_id: str) -> DocumentContent:
        """Document text, only when OCR is Completed; otherwise 409 ocr_pending (contracts.md section 3).
        data-findings / CHARTER.md: 10 of 74 documents are OCR Pending."""
        meta =next((m for ms in self.u.docs_meta.values() for m in ms if m.document_id == document_id), None)
        if meta is None:
            raise NotFound("document not found")
        if meta.ocr_status != "Completed":
            raise OcrPending("document text is not available until OCR is Completed")
        body = self.u.docs_body.get(document_id)
        if body is None:
            raise NotFound("document body not authored")
        return body
