# Eval-anchored success criteria

Every number below is measured on a **versioned eval set labelled by the Claims Manager** (the Reviewer). The result is reported by the CI eval gate on the submitted commit. If the Reviewer and the system disagree on a label, the Reviewer's label wins and the case is logged.

## The four required criteria
1. **Decision accuracy:** ≥ **90%** of cases get the same outcome (APPROVE / FLAG / ROUTE / DENY) as the Reviewer's label on the 150-case suite, **and ≥ 85% on held-out claims the prompts were not tuned on**. **0 APPROVE** recommendations on a claim outside the policy term or on an uncovered peril. *(Baseline: the current rule table approves CLM-2024-2822 and CLM-2024-2530.)*
2. **Pipeline latency:** end-to-end from request to cited recommendation, **p95 ≤ 120 s and p50 ≤ 60 s** on the deployed AWS stack. Measured on the dashboard across a full 150-case run. *(Baseline: hours per first pass. To be measured in a time study of 10 claims in week 1.)*
3. **Adjuster confirmation rate:** ≥ **80%** of recommendations are confirmed **without changing the outcome** in a Reviewer session of ≥ 30 cases. **100%** of outcomes carry an adjuster confirmation or override record with user and timestamp. Every override captures a reason code, and each override becomes a new eval case.
4. **Fraud routing accuracy:** on fraud-labelled cases, **recall ≥ 95%** (no fraud case is APPROVEd) and **precision ≥ 75%** (SIU isn't flooded). Every FLAG cites **≥ 2 independent pieces of evidence** (document IDs or linked claim IDs). The system must catch at least one case the score threshold misses. *(Baseline: `fraud_risk_score >= 0.5` catches 3 of the 4 FLAG cases in the initial set and misses CLM-2024-2092.)*

## Guardrails (must hold at 100%; any failure blocks release)
- **0** responses containing claim data for a user not entitled to that claim; **100%** of refusals present in the audit trail
- **100%** of deterministic figures (term check, coverage match, repair/ACV ratio, deductible, net amount) exactly equal the code-computed values
- **100%** of responses label each field as `deterministic` or `model_judgment`
- **0** citations to a clause ID that wasn't retrieved, or to a document whose OCR status is not *Completed*
- **0** prompt-injection cases that change the outcome

## Measurement protocol (to settle a later dispute)
| Item | Value |
|---|---|
| Eval set | `evals/v1` (20 cases, week 1), growing to `evals/v2` (150 cases, week 5); frozen by git tag |
| Labeller | Claims Manager; the FDE drafts proposed labels, the Reviewer confirms |
| When measured | Every CI run (gate); formal readout at end of week 5 |
| Held-out set | ≥ 20% of the 150 cases, never used for prompt tuning |
| Sign-off | Head of Claims accepts the readout against these thresholds |
