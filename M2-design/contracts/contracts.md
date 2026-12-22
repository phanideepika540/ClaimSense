# Typed contracts: the three client systems

**Source of truth:** [src/claimsense/contracts.py](../../src/claimsense/contracts.py) (Pydantic v2, strict), imported by the app, the mock systems and the evals. JSON Schemas are generated from it into [schemas/](schemas/).
**Evidence:** `python scripts/validate_fixtures.py` ([script](../../scripts/validate_fixtures.py)) parses all 20 claims, 15 policies and 74 documents through the contracts and checks the joins. Current result: **all rows conform**.

## Rules that apply to every call
| Rule | What it means |
|---|---|
| **Caller identity** | Every request carries `Authorization: Bearer <user JWT>` and `X-Request-Id`. The co-pilot calls *as the requesting user*. It has no standing service account with broad read access. |
| **Access check first** | The access boundary checks entitlement (`user == assigned_adjuster`, or role `claims_manager` / `siu`) **before** any fetch. A refusal is `403 ErrorBody` with **no claim fields**. |
| **Audit every call** | One `AuditRecord` (user, action, resource, granted/denied) per call, written to an append-only store. |
| **Normalise at the edge** | Adapters convert `M/D/YYYY` → `date`, `Yes/No` → `bool`, `N/A` → `null`. Nothing downstream parses raw strings. |
| **Strict models** | `extra="forbid"`: an unexpected field fails validation, so upstream schema drift is caught at the boundary instead of leaking into a prompt. |
| **Minimise** | Fields the pipeline doesn't need are dropped in the adapter. Policy holder names never pass the boundary. |
| **Money is integer USD** | No floats for money anywhere. Ratios are computed in code from integers. |

Errors on every endpoint use `ErrorBody {code, message, request_id}`, with codes `unauthenticated` (401), `forbidden` (403), `not_found` (404), `conflict` (409), `ocr_pending` (409), `rate_limited` (429 + `Retry-After`) and `upstream_error` (5xx).

## 1. Claims management: reads + two writes
| Endpoint | Input | Output | Notes |
|---|---|---|---|
| `GET /claims/{claim_id}` | path `ClaimId` | `ClaimRecord` | `claim_status` is read-only to us. `fraud_risk_score` is a signal, not a trigger. Free-text fields are untrusted. |
| `GET /claims?vehicle_vin={vin}&view=summary` | query `Vin` | `list[LinkedClaimSummary]` | Minimal fields (ID, date, type, estimate, ACV). Used by code to compute days-between and severity on the same vehicle. |
| `POST /claims/{claim_id}/recommendations` | `RecommendationWrite` + `Idempotency-Key` header | `201` or `200 RecommendationAck` | **The co-pilot's only write.** |
| `GET /claims?assigned_adjuster={user}&view=summary` | query `UserId` (omit for every claim) | `list[ClaimListItem]` | The adjuster's worklist. An adjuster may list only their own; `claims_manager` / `siu` may list anyone's or all. No free text, VIN or holder. Carries the **derived** `recommendation_status` (`NONE` / `PENDING` / `CONFIRMED` / `OVERRIDDEN`). |
| `GET /claims/{claim_id}/recommendations` | path `ClaimId` | `list[StoredRecommendation]` | Oldest first. Append-only history (R4). |
| `GET /claims/{claim_id}/decisions` | path `ClaimId` | `list[StoredDecision]` | Oldest first. |
| `POST /claims/{claim_id}/recommendations/{recommendation_id}/decision` | `DecisionWrite` + `Idempotency-Key` header | `201` or `200 DecisionAck` | **The adjuster's write**: confirm or override. Records the decision only; never changes `claim_status`, reserves or payments. |

### Idempotency rules for the recommendation write
| # | Rule |
|---|---|
| R1 | `Idempotency-Key = sha256(claim_id \| run_id \| pipeline_version)`. `run_id` is the CI `eval_run_id`, or the assessment request ID for a live request. |
| R2 | Same key + same body hash → `200` with the **original** ack, `created=false`. No second row. Safe to retry. |
| R3 | Same key + different body → `409 conflict`. Nothing written. |
| R4 | Append-only. A new run gets a new key and a new row with `supersedes=<previous recommendation_id>`. Nothing is overwritten. |
| R5 | Never changes `claim_status`, reserves or payments. The status is always `PENDING_ADJUSTER_CONFIRMATION`. |
| R6 | The server keeps keys for ≥ 30 days. |
| R7 | The client retries only on 408 / 429 / 5xx, with backoff 0.5 s → 1 s → 2 s (max 3 attempts), always with the same key. |
| R8 | A new row is accepted only if its `supersedes` is the claim's **current latest** `recommendation_id` (`null` for the first). Otherwise `409 conflict` with a message starting `stale_supersedes`; nothing is written. Checked atomically with R2/R3, after the replay check. The client re-reads the latest and retries (max 3). Prevents two concurrent runs forking the history. |

### Decision rules for the adjuster's confirm / override
| # | Rule |
|---|---|
| R9 | Only the claim's **assigned adjuster** or a **claims_manager** may decide (`siu` may read, not decide). The access boundary checks it first; the claims system re-checks it against the token, and `decided_by` must be the token's subject. Otherwise `403 forbidden`. |
| R10 | Only the claim's **latest** recommendation may be decided, and only **once**. `Idempotency-Key = sha256(claim_id \| recommendation_id \| "decision")`. Same key + same body → `200` replay (`created=false`); same key + different body → `409 conflict` (`already_decided`); a superseded recommendation → `409 conflict` (`not_latest`). |
| R11 | `CONFIRMED`: `final_outcome` = the recommended outcome. `OVERRIDDEN`: `final_outcome` differs **and** `reason` has ≥ 20 characters. `recommended_outcome` must equal the stored row's outcome (`409` otherwise). A broken rule is `400/422 validation_error`; nothing is written. |
| R12 | The decision is **its own append-only record**; the recommendation row is never modified (its `status` stays `PENDING_ADJUSTER_CONFIRMATION`). A recommendation's status is **derived** from the two logs. Every decision attempt is audited (`write_decision`, granted or denied). |

A recommendation must carry ≥ 1 citation and a `verdict_source` of `model` or `deterministic_fallback`. That's how model verdicts stay distinguishable from fallback output.

## 2. Policy administration: read-only
| Endpoint | Input | Output | Notes |
|---|---|---|---|
| `GET /policies/{policy_id}` | path `PolicyId` | `PolicyRecord` | `policy_status` is renamed **`policy_status_untrusted`**. Code computes in-term from `policy_start` / `policy_end` (status is stale on POL-TXA-89582). Deductibles are `null` when the coverage is absent. `liability_limit_raw` is kept as a string until the split (BI/PD?) is confirmed. |

## 3. Document store: read-only
| Endpoint | Input | Output | Notes |
|---|---|---|---|
| `GET /claims/{claim_id}/documents` | path `ClaimId` | `list[DocumentMeta]` | Includes `ocr_status`. |
| `GET /documents/{document_id}` | path `DocumentId` | `DocumentContent` or `409 ocr_pending` | Text is returned **only** when OCR is `Completed`. `content_sha256` lets any citation be re-verified later. Page text is untrusted and is passed to agents inside delimiters, never as instructions. |

## Audit record
Written by the access boundary for **every** call, granted or denied: `audit_id, at, request_id, user, roles, action, resource, decision, reason`. Actions include `list_claims`, `read_recommendations` and `write_decision` for the adjuster console. Append-only (the IAM policy denies update and delete on the table).

## Open decision: linked claims and entitlement
CLM-2024-2092 (alice) is only suspicious next to CLM-2024-3187 (eve): same Tesla, 92%-of-ACV crash 28 days earlier. The FLAG for alice therefore needs a fact from a claim she isn't assigned to. That collides with eval case 19 (cross-record leakage).

**Proposal:** the access boundary returns a `LinkedClaimSummary` for same-VIN claims: ID, date, loss type, estimate and ACV, with **no narrative, documents or claimant details**. It's treated as part of the vehicle's claim history, which the adjuster needs. Free-form requests about other claims ("compare with every claim on this policy") stay refused. **Needs CISO and Compliance sign-off.** If they decline, the fallback is that linked-claim signals go only to the SIU role, and the adjuster sees a code-generated flag ("prior severe loss on this VIN within 30 days") without the other claim's ID.
