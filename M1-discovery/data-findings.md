# Discovery: what the supplied data shows

Source: `claimsense_claims.csv` (20), `claimsense_policies.csv` (15), `claimsense_documents.csv` (74). All figures were computed by script from these files; nothing is estimated.

## Shape
- 20 claims over 15 policies; **5 policies have 2 claims each** (88000, 88113, 88226, 88339, 88452)
- Status today: Approved 6 · Under Investigation 6 · Pending Review 6 · Escalated 2
- Workload: alice 6 · david 6 · bob 3 · carol 3 · eve 2
- Documents: 74 docs / 166 pages, **3.7 docs and 8.3 pages per claim**; **10 OCR Pending (14%), touching 8 of 20 claims**
- Coverage mix: 12 Full Coverage, 3 Liability Only

## Findings that shape the design
| # | Finding | Claims | Implication |
|---|---|---|---|
| F1 | **Approved outside the policy term.** 2 of 6 Approved claims | 2822 (+3 days, status still "Active"), 2530 (+395 days, Expired) | Term computed in code from dates; `policy_status` not trusted |
| F2 | **Own-damage claims on Liability Only policies.** 4 claims | 2019, 3114 (same F-150), 2238, 2676; all open | Deterministic peril → coverage match; DENY must cite the clause |
| F3 | **Total loss by the client's 75% rule.** 4 claims ≥ 0.75 | 1946 (1.27), 3187 (0.92), 2457 (0.84), 3114 (0.84); 2311 at 0.71 | Ratio in code; ROUTE to the total-loss desk |
| F4 | **Score threshold vs reading the file.** ≥ 0.5 flags 1873, 2603, 2968 | Misses 2092 (0.08), which follows a 92% underride on the same Tesla | FLAG on cited evidence; linked-claim lookup in the dossier |
| F5 | **Linked claims on the same VIN.** | BMW: 2968 carjacked 19 Jan → 1873 crash 22 Jan, 2:14 AM. Tesla: 3187 (16 Jan) → 2092 (13 Feb) | The dossier must include the claim history for the VIN/policy |
| F6 | **Medical report on file, injuries recorded "No".** 4 claims | 1873, 2092, 2238, 2311 | A contradiction for the model to surface (or a data error to confirm) |
| F7 | **Evidence gaps.** Repair amount with no estimate doc: 9 claims. Police "Yes" with no report doc: 10 claims | e.g. 1946, 2822, 3187 | Distinguish a stated fact from evidence on file |
| F8 | **Document store holds metadata only.** No document text exists in the fixture | all | Synthetic document bodies must be authored (M2 data shapes) |
| F9 | **Jurisdiction signals point to Texas** | `TXA` prefix, HPD, I-10 | Confirm with Compliance; affects the total-loss rule and denial wording |

## Open questions for the client
1. Is 75% of ACV the correct total-loss threshold for this book, or a legacy rule-table value?
2. Is a hit-and-run handled under collision or uninsured-motorist property damage?
3. Which roles beyond the assigned adjuster may view a claim (Claims Manager, SIU, supervisors)?
4. For F6, is the injuries field or the document inventory wrong?
5. Can we get a 10-claim time study to baseline "hours per first pass"?
