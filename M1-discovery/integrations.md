# Integration inventory

| System | Source | Data provided | Interface | Owner | Tech | Political | Access | Key notes | Milestone |
|---|---|---|---|---|:-:|:-:|---|---|---|
| **Claims management** | `claimsense_claims.csv` (20 claims) | Loss facts, narrative, repair estimate, injury and police flags, `assigned_adjuster`, prior claims, fraud score | REST/JSON | Claims Ops | 2/5 | 3/5 | **Read + one write** | The write is the recommendation, idempotent on `claim_id + eval_run_id`, and never overwrites `claim_status`. `assigned_adjuster` drives entitlement | M2 contract, M4 boundary |
| **Policy administration** | `claimsense_policies.csv` (15 policies) | Term dates, collision/comprehensive flags, deductibles, ACV, liability and medpay limits | REST/JSON | Underwriting IT | 2/5 | 3/5 | **Read-only** | `policy_status` is **not trusted** (stale on POL-TXA-89582), so the term is computed from `policy_start` / `policy_end` in code | M2 |
| **Document store** | `claimsense_documents.csv` (74 docs / 166 pages) | Document inventory, type, `ocr_status`, uploader | REST/JSON | Claims Ops IT | 3/5 | 2/5 | **Read-only** | **10 docs are OCR Pending** and can't be cited. The fixture has **metadata only, no document text**, so synthetic bodies must be authored | M2 data shapes |
| **Policy clause corpus** | Authored by us (synthetic) | Clause text with stable IDs: `CLS-PER-*` period, `CLS-COL-*` collision, `CLS-CMP-*` comprehensive, `CLS-LIA-*` liability, `CLS-TL-*` total loss | Search index | FDE team (Compliance signs off) | 3/5 | 3/5 | Read-only | Coverage output must cite IDs **actually retrieved**. Compliance approves wording | M3 |
| **Identity / auth** | Participant-owned service | Who is asking | Token on every route | CISO | 3/5 | 4/5 | n/a | Access check runs **in code before any agent**. Every call (granted or denied) writes an audit record with user, action, resource | M4 |

*Tech / Political = integration complexity, 1 (easy) to 5 (hard)*

## Join keys
- `claims.policy_id` → `policies.policy_id` (all 20 claims resolve; 5 policies carry 2 claims each)
- `documents.claim_id` → `claims.claim_id` (all 20 claims have 2–5 docs; `uploaded_by` always equals the assigned adjuster)
- `claims.vehicle_vin` = `policies.vehicle_vin` (consistency check in code)

## Data quality issues to raise with the client
| Issue | Count | Handling |
|---|---|---|
| `policy_status` = Active after `policy_end` | 1 (POL-TXA-89582) | Compute term in code |
| Repair amount with no `REPAIR_ESTIMATE` document | 9 of 20 claims | Model notes missing support; ROUTE if decisive |
| `police_report_filed`=Yes with no `POLICE_REPORT` document | 10 of 20 claims | Treated as an evidence gap, not a fact |
| `MEDICAL_REPORT` on file but `injuries_reported`=No | 4 claims (1873, 2092, 2238, 2311) | A contradiction for the model to surface |
| `incident_date` has no time, but the narrative does ("2:14 AM") | 1873 | Narrative is evidence; cite the document |
