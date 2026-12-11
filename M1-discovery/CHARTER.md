# ClaimSense AI: Engagement charter (Milestone 1)

**Client:** motor insurer (synthetic engagement) · **FDE:** _your name_ · **Dated:** 2026-11-17 · **Length:** 5 weeks (course wk 13–17)

## 1. Why we are here
Today a single adjuster acts as the integration layer between three systems that don't talk to each other. Every first pass on a claim takes **hours**, two adjusters can decide the same file differently, and the reasoning lives in an inbox instead of a record. Fraud referral fires on a score threshold (`fraud_risk_score >= 0.5`) rather than a reading of the file.

The client wants **the first pass done in minutes, with the reasoning recorded and a licensed adjuster accountable for every outcome.**

Discovery on the supplied data shows the cost of the status quo. 2 of the 6 claims marked *Approved* are on policies that weren't in force on the loss date (CLM-2024-2822, CLM-2024-2530). One more Approved claim has a contradiction that a score threshold can't see (CLM-2024-2092). See [data-findings.md](data-findings.md).

## 2. What we will deliver
A **claims adjudication co-pilot**. Given a claim, it returns:
- a **first decision**: `APPROVE`, `FLAG` (fraud → SIU), `ROUTE` (specialist desk), or `DENY`
- the **reasoning** in plain language an adjuster and an auditor can check
- **citations**: policy clause IDs actually retrieved, and document IDs relied on

For a user not entitled to the claim, it **refuses and returns no claim data**, and the refusal is audited. **A licensed adjuster confirms every outcome.** The system recommends and never decides.

## 3. Fixed constraints (given, not chosen)
1. **Deterministic operations in code.** Identity, access control, policy dates, coverage-type matching, ratios, deductibles, and money are never delegated to a model.
2. **Judgment in the model, always cited.** Every judgment names the evidence it rests on.
3. **Synthetic data only.** No production or personally identifiable data at any stage.

## 4. The three client systems and their integration points
| System | Fixture | What we need from it | Direction | Integration point |
|---|---|---|---|---|
| **Claims management** | `claimsense_claims.csv` (20 claims) | Loss facts, narrative, estimate, injury and police flags, assigned adjuster, history | Read; **write the recommendation** (idempotent) | `GET /claims/{id}`, `POST /claims/{id}/recommendations` |
| **Policy administration** | `claimsense_policies.csv` (15 policies) | Term dates, coverage flags, deductibles, ACV, limits | Read-only | `GET /policies/{id}` |
| **Document store** | `claimsense_documents.csv` (74 docs) | Document inventory, OCR status, document text | Read-only | `GET /claims/{id}/documents`, `GET /documents/{id}` |

Plus one corpus we author: a **synthetic policy clause corpus** with stable IDs (e.g. `CLS-PER-006` policy period), searchable, for cited coverage. Details are in [integrations.md](integrations.md).

## 5. In scope / out of scope
**In scope:** first-pass recommendation on any claim in the corpus; the four outcomes; cited coverage; fraud, total-loss, and injury assessment; entitlement refusal; audit trail; eval suite with CI gate; AWS deployment, dashboard, runbook.

**Out of scope:** paying or reserving money; final decisions without an adjuster; subrogation and salvage workflows; changes to the client's source systems; real customer data; bodily-injury valuation.

## 6. How we will know it worked
Four quantified criteria, all measured on a versioned, adjuster-labelled eval set: **decision accuracy, pipeline latency, adjuster confirmation rate, and fraud routing accuracy**, plus non-negotiable guardrails. See [success-criteria.md](success-criteria.md).

## 7. People
Approver: Head of Claims. Reviewer of co-pilot output: Claims Manager (senior licensed adjuster). Daily users: adjusters alice, bob, carol, david, eve. Can block rollout: CISO (hard), Compliance (hard), SIU lead (quiet). See [stakeholders.md](stakeholders.md).

## 8. Plan
| Week | Milestone | Exit gate |
|---|---|---|
| 1 | Discovery and scoping | Charter, RACI, criteria, and 20 eval cases signed off by the Approver |
| 2 | SoW, pricing, architecture | SoW signed; code/model boundary on the diagram; **Checkpoint form** |
| 3 | Production agents | All 4 outcomes produced; eval gate blocks a failing build |
| 4 | Integration and access control | Two-user test recorded; every call audited |
| 5 | Evaluation and handover | 150-case suite passes; incident drill; runbook; **Final form** |

## 9. Top risks (full register in M2)
- **Stale source data** (status field says Active after the term ended): mitigated by computing term from dates in code.
- **Unreadable evidence**: 10 of 74 documents (14%) are OCR *Pending*, across 8 of 20 claims. The model may not cite them, and a decision that depends on them routes to a human.
- **Document bodies don't exist yet**: the store holds metadata only, so synthetic document text must be authored before narrative-consistency judgment can be tested.
- **Prompt injection through document text**: covered by an adversarial eval family.

## 10. Sign-off
| Role | Name | Decision | Date |
|---|---|---|---|
| Approver (Head of Claims) | _TBC_ | | |
| Reviewer (Claims Manager) | _TBC_ | | |
| FDE | _your name_ | Submitted | 2026-11-17 |
