"""Validate every fixture row against the typed contracts and export JSON Schemas.

Usage:  python contracts/validate_fixtures.py [path/to/fixtures/dir]
Exit code 0 = every row parses; non-zero = a contract and the data disagree.
"""
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from client_systems import (  # noqa: E402
    AuditRecord, ClaimRecord, DocumentContent, DocumentMeta, ErrorBody,
    LinkedClaimSummary, PolicyRecord, RecommendationAck, RecommendationWrite,
)

HERE = Path(__file__).resolve().parent
FIXTURES = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parents[3]


def rows(name):
    with open(FIXTURES / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def main():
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

    # Linked-claim summaries build from claim records without extra fields.
    for c in claims:
        LinkedClaimSummary(**{k: getattr(c, k) for k in LinkedClaimSummary.model_fields})

    # The write contract: same inputs -> same key (R1).
    k1 = RecommendationWrite.make_key("CLM-2024-1873", "evalrun-0001", "0.1.0")
    k2 = RecommendationWrite.make_key("CLM-2024-1873", "evalrun-0001", "0.1.0")
    assert k1 == k2 and len(k1) == 64

    # Export JSON Schemas (the language-neutral form of the contracts).
    out = HERE / "schemas"
    out.mkdir(exist_ok=True)
    for model in (ClaimRecord, LinkedClaimSummary, RecommendationWrite, RecommendationAck,
                  PolicyRecord, DocumentMeta, DocumentContent, AuditRecord, ErrorBody):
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
