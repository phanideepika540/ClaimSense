# Synthetic data shapes: claims, policies, documents

All data is synthetic. Shapes are defined once, in [../contracts/client_systems.py](../contracts/client_systems.py). Examples in [examples/](examples/) are generated through those models by [build_examples.py](build_examples.py), so an example can't drift from its contract.

## Claim (`ClaimRecord`), 20 in the fixture
| Field | Type | Rule / source quirk |
|---|---|---|
| `claim_id` | `CLM-YYYY-NNNN` | primary key |
| `policy_id` | `POL-XXX-NNNNN` | joins to policy (all 20 resolve) |
| `vehicle_vin` | 17-char VIN | must equal the policy VIN (checked in code) |
| `vehicle_year/make/model` | int / str / str | |
| `vehicle_acv_usd`, `repair_estimate_usd` | int USD | ratio computed in code |
| `incident_date` | date | **source is `M/D/YYYY`**; normalised at the adapter |
| `incident_type` | str | free label (20 distinct); peril category is derived by code from a mapping table |
| `incident_description`, `damage_description` | str ≤ 2000 | **untrusted text** |
| `injuries_reported`, `police_report_filed` | bool | source `Yes/No`; *stated*, not evidence |
| `assigned_adjuster` | user ID | drives entitlement; read by code only |
| `prior_claims_12mo` | int ≥ 0 | |
| `fraud_risk_score` | 0.0–1.0 | a signal for the model to cite; never a trigger |
| `claim_status` | enum (4) | read-only; never written by us |
| `created_at` | UTC datetime | |

## Policy (`PolicyRecord`), 15 in the fixture
| Field | Type | Rule / source quirk |
|---|---|---|
| `policy_id`, `vehicle_*` | as above | holder names **dropped** at the adapter |
| `coverage_type` | `Full Coverage` \| `Liability Only` | |
| `collision_coverage`, `comprehensive_coverage` | bool | source `Yes/No` |
| `collision_deductible_usd`, `comprehensive_deductible_usd` | int \| null | source `N/A` → null (Liability Only) |
| `liability_limit_raw` | `"300000/100000"` | kept raw: split meaning unconfirmed |
| `medpay_limit_usd` | int | |
| `policy_status_untrusted` | enum | **not used for decisions** (stale on POL-TXA-89582) |
| `policy_start`, `policy_end` | date (ISO) | in-term is computed from these |

## Document (`DocumentMeta` + `DocumentContent`), 74 in the fixture
| Field | Type | Rule |
|---|---|---|
| `document_id` | `DOC-NNNNN` | |
| `claim_id` | claim ID | every claim has 2–5 documents |
| `document_type` | enum (7): FNOL_FORM, POLICE_REPORT, WITNESS_STATEMENT, DAMAGE_PHOTOS, REPAIR_ESTIMATE, MEDICAL_REPORT, RENTAL_RECEIPT | |
| `upload_date`, `page_count`, `uploaded_by` | date, int, user | |
| `ocr_status` | Completed \| Pending \| Failed | 10 Pending; **text returned only when Completed** |
| `pages[]` *(content)* | `{page, text}` | **authored synthetic text**; the fixture has metadata only |
| `content_sha256` *(content)* | hex | lets a citation be re-verified |

## Clause corpus (authored by us; Compliance approves wording)
One JSON object per clause (`clauses.jsonl`): `clause_id` (stable, e.g. `CLS-PER-001`), `section`, `text`, `applies_to` (peril tags), `version`. ID families: `CLS-PER-*` policy period, `CLS-COL-*` collision, `CLS-CMP-*` comprehensive, `CLS-LIA-*` liability, `CLS-TL-*` total loss. A clause ID is never reused; changed wording gets a new `version`. Sample: [examples/clauses.sample.jsonl](examples/clauses.sample.jsonl).

## Derived shapes (built by us, not by the client systems)
**Dossier (deterministic, code only, frozen before any agent runs):**
`entitled`, `in_term` + `days_from_term_end`, `peril_category`, `coverage_matched` + `deductible_usd`, `repair_to_acv_ratio`, `total_loss_threshold_met`, `net_estimate_usd`, `linked_claims[]` (ID, days between, ratio), `documents[]` (ID, type, OCR status, `citable`), `evidence_gaps[]` (e.g. "police_report_filed = true but no POLICE_REPORT document").

**Assessment response (what the adjuster sees):** every field is `{value, source: "deterministic" | "model_judgment", evidence: [refs]}`, plus `outcome`, `secondary_reasons`, `verdict_source: "model" | "deterministic_fallback"`, `reasoning`, `citations[]`.

## How the synthetic data is produced and grown
1. **Document bodies:** authored per fixture document from the claim's own fields, with the *planted facts* the eval cases depend on. Examples: CLM-2024-1873's medical report contradicts "no injuries" ([examples/document.DOC-00006.medical.json](examples/document.DOC-00006.medical.json)); the 2:14 AM time appears only in the narrative. Pending-OCR documents get no body.
2. **Adversarial bodies:** prompt-injection text inside a document ([examples/document.ADV-2822-FNOL.injection.json](examples/document.ADV-2822-FNOL.injection.json)), one per document type, for the 150-case suite.
3. **Variants to reach 150 cases:** date shifts across the term boundary (±1 day), peril × coverage permutations, repair/ACV around 0.75, OCR status flips, linked claims on the same VIN.
4. **No real data:** names, VINs and IDs are synthetic. Generators must not draw on real people, plates or addresses.
5. **Reviewer check:** the Claims Manager confirms labels and that planted facts read naturally before a case enters `evals/`.
