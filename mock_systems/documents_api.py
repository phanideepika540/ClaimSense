"""Mock DOCUMENT STORE (read-only).

  GET /claims/{claim_id}/documents  -> document metadata, including ocr_status
  GET /documents/{document_id}      -> text ONLY when OCR is Completed; otherwise 409 ocr_pending

Source: contracts.md section 3; data-findings.md F8 (bodies authored in data/documents); CHARTER.md top risk
"Unreadable evidence" (10 of 74 documents OCR Pending).
"""
from __future__ import annotations

import json

from .common import DOCUMENTS, ApiError, as_json_types, create_app, read_csv

META: dict[str, dict] = {r["document_id"]: as_json_types(r, {"page_count"}) for r in read_csv("claimsense_documents.csv")}
BY_CLAIM: dict[str, list[dict]] = {}
for m in META.values():
    BY_CLAIM.setdefault(m["claim_id"], []).append(m)
BODIES = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in DOCUMENTS.glob("DOC-*.json")}

app = create_app("document-store")


@app.get("/claims/{claim_id}/documents")
def list_documents(claim_id: str):
    """GET /claims/{claim_id}/documents: metadata for the claim's documents, or 404."""
    if claim_id not in BY_CLAIM:
        raise ApiError(404, "not_found", "no documents for this claim")
    return BY_CLAIM[claim_id]


@app.get("/documents/{document_id}")
def get_document(document_id: str):
    """GET /documents/{document_id}: the text, only when OCR is Completed; 409 ocr_pending otherwise."""
    m = META.get(document_id)
    if not m:
        raise ApiError(404, "not_found", "document not found")
    if m["ocr_status"] != "Completed":
        raise ApiError(409, "ocr_pending", f"OCR status is {m['ocr_status']}: text not available")
    body = BODIES.get(document_id)
    if not body:
        raise ApiError(404, "not_found", "document body not available")
    return body
