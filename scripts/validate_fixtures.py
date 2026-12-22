"""Validate every fixture row against the typed contracts and export JSON Schemas.

Usage:  python scripts/validate_fixtures.py [path/to/fixtures/dir]     (default: data/fixtures)
Exit code 0 = every row parses; non-zero = a contract and the data disagree.
Schemas are written to M2-design/contracts/schemas/, next to contracts.md that documents them.

Where this comes from (traceability):
  - contracts.md: the typed contracts for the three client systems and the audit record; this
    script proves the client's real fixture rows fit them and exports the JSON Schemas it links to.
  - data-findings.md "Shape" and F7/F8: 20 claims, 15 policies, 74 documents, OCR-Pending documents,
    Liability Only policies with no collision deductible.
  - CHARTER.md section 4 (the three client systems and their integration points).
"""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from claimsense.contracts import (  # noqa: E402
    AuditRecord, ClaimRecord, DocumentContent, DocumentMeta, ErrorBody,
    LinkedClaimSummary, PolicyRecord, RecommendationAck, RecommendationWrite,
    ClaimListItem, DecisionAck, DecisionWrite, StoredDecision, StoredRecommendation,
)

FIXTURES = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "fixtures"
SCHEMAS = ROOT / "M2-design" / "contracts" / "schemas"


def rows(name):
    """Read one client fixture CSV (utf-8-sig strips the BOM the supplied files carry)."""
    with open(FIXTURES / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def main():
    """Parse every row, check the joins, check the R1 key, export schemas, exit non-zero on any failure.

    Where stated: contracts.md (models, R1 key); data-findings.md "Shape" (the expected row counts);
    architecture.md (the adapters join claim -> policy on policy_id and VIN, and claim -> documents).
    """
    failures = []
    claims, policies, docs = [], {}, []

    for r in rows("claimsense_claims.csv"):
        try:
            claims.append(ClaimRecord(**r))
        except Exception as e:  # noqa: BLE001
            failures.append(("claim", r.get("claim_id"), e))
    for r in rows("claimsense_policies.csv"):
        try:
            p = PolicyRecord.from_source(r)
            policies[p.policy_id] = p
        except Exception as e:  # noqa: BLE001
            failures.append(("policy", r.get("policy_id"), e))
    for r in rows("claimsense_documents.csv"):
        try:
            docs.append(DocumentMeta(**r))
        except Exception as e:  # noqa: BLE001
            failures.append(("document", r.get("document_id"), e))

    # Referential checks the adapters rely on.
    doc_claims = {d.claim_id for d in docs}
    for c in claims:
        if c.policy_id not in policies:
            failures.append(("join", c.claim_id, "policy_id does not resolve"))
        elif policies[c.policy_id].vehicle_vin != c.vehicle_vin:
            failures.append(("join", c.claim_id, "VIN differs between claim and policy"))
        if c.claim_id not in doc_claims:
            failures.append(("join", c.claim_id, "no documents"))

    # Linked-claim summaries build from claim records without extra fields
    # (data-findings.md F5; the minimal summary is DECISIONS.md 2026-12-03, open decision).
    for c in claims:
        LinkedClaimSummary(**{k: getattr(c, k) for k in LinkedClaimSummary.model_fields})

    # The write contract: same inputs -> same key (contracts.md R1).
    k1 = RecommendationWrite.make_key("CLM-2024-1873", "evalrun-0001", "0.1.0")
    k2 = RecommendationWrite.make_key("CLM-2024-1873", "evalrun-0001", "0.1.0")
    assert k1 == k2 and len(k1) == 64

    # Export JSON Schemas (the language-neutral form of the contracts).
    out = SCHEMAS
    out.mkdir(parents=True, exist_ok=True)
    for model in (ClaimRecord, LinkedClaimSummary, RecommendationWrite, RecommendationAck,
                  PolicyRecord, DocumentMeta, DocumentContent, AuditRecord, ErrorBody,
                  ClaimListItem, StoredRecommendation, DecisionWrite, DecisionAck, StoredDecision):
        (out / f"{model.__name__}.json").write_text(
            json.dumps(model.model_json_schema(), indent=2), encoding="utf-8")

    print(f"claims {len(claims)}/20  policies {len(policies)}/15  documents {len(docs)}/74")
    print(f"pending OCR: {sum(d.ocr_status == 'Pending' for d in docs)}  "
          f"policies with no collision deductible: {sum(p.collision_deductible_usd is None for p in policies.values())}")
    print(f"schemas written to {out}")
    if failures:
        for f in failures:
            print("FAIL", *f)
        sys.exit(1)
    print("ALL FIXTURE ROWS CONFORM")


if __name__ == "__main__":
    main()
