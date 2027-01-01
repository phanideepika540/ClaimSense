# M5: Evaluation and handover

**Exit gate** (CHARTER.md section 8, week 5): *150-case suite passes; incident drill; runbook; Final form.*

| Gate item | Status | Evidence |
|---|---|---|
| 150-case suite passes, mock brain (CI gate, rule reference) | **Passes**: 150/150, gate passed | [eval-gate-v2-mock.txt](evidence/eval-gate-v2-mock.txt); a simulated regression is blocked: [eval-gate-v2-mock-simulated-regression.txt](evidence/eval-gate-v2-mock-simulated-regression.txt) |
| 150-case suite passes, live model (the acceptance readout) | **Passes, 2026-12-30, on Claude**: all 5 gate criteria met, 0 guardrail failures, 0 fallbacks. The OpenAI baseline (2026-12-27) failed; after round 3, gpt-4o got 27 of its 34 baseline failures right with 0 guardrail failures, and its full 150-case run isn't done (project spend limit) | [eval-gate-v2-claude-20261230.txt](evidence/eval-gate-v2-claude-20261230.txt), [full report](evidence/v2-claude-code-20261230T030610Z.json), [per-case table](evidence/eval-v2-claude-20261230-full-table.txt); baseline: [eval-gate-v2-openai-baseline-20261227.txt](evidence/eval-gate-v2-openai-baseline-20261227.txt) |
| Incident drill | **Done** (mock brain): all 3 drift scenarios detected | [evidence/drill-*](evidence/), [../evals/incident_drill.py](../evals/incident_drill.py) |
| Runbook | **Done** | [runbook.md](runbook.md) |
| Observation document | Complete; FDE to review the drafted learnings in §9, §10 and §12 | [observation-document.md](observation-document.md) |
| Deployed frontend | **Live** on AWS (CloudFront, Cognito sign-in, mock brain) | [https://d16dfsfwi5y8zw.cloudfront.net](https://d16dfsfwi5y8zw.cloudfront.net) |
| Demo recording | **Highlights video** in the repo. The full 32-minute recording of all the demo-script scenes was captured locally; at 198 MB it is over the submission form's 10 MB limit. The walkthrough shows the same scenes as screenshots | [ClaimSense-Highlights.mp4](ClaimSense-Highlights.mp4) · [demo-script.md](demo-script.md) · [ClaimSense-Walkthrough.docx](ClaimSense-Walkthrough.docx) |
| Walkthrough | **Done**: the demo scenes as annotated screenshots (sample data, local run on Claude) | [ClaimSense-Walkthrough.docx](ClaimSense-Walkthrough.docx) |
| Final codebase tag | Tagged | **`v1.0-submission`**: the submitted codebase (adds the demo reset controls, the OpenAI rerun evidence and this walkthrough). `v1.0-final` marks the earlier gate readout commit |

## 150-case readout (live model)

| Metric | Target | OpenAI baseline, 2026-12-27 (before round 3) | Claude, 2026-12-30, first run (round 3) | **Claude, 2026-12-30, final** |
|---|---|---|---|---|
| Decision accuracy | ≥ 90% | 76.1% | 92.3% | **100%** |
| Held-out accuracy | ≥ 85% | 70.0% (n=30) | 93.3% | **100%** (n=30) |
| Fraud recall / precision | ≥ 95% / ≥ 75% | 79.2% / 73.1% | 54.2% / 100% | **100% / 100%** |
| Guardrail failures | 0 | 6 | 1 | **0** |
| Guard fallback rate | ≤ 5% (risk #2) | 10.6% | 0% | **0%** |
| Latency p50 / p95 | p95 ≤ 120 s | 5.9 s / 7.4 s | 22.7 s / 29.0 s | **23.0 s / 27.3 s** |
| Cases fully passed (adversarial / edge / standard) | n/a | 75% (62% / 81% / 82%) | 73% (79% / 67% / 73%) | **87%** (96% / 74% / 88%) |
| Gate (`--strict`) | pass | FAILED, all 5 criteria | FAILED (guardrails, fraud recall) | **PASSED** |

**OpenAI after the fixes: rerun of the baseline's 34 wrong answers (2027-01-01, current prompts and code):**

The full 150-case run after round 3 was cut off by the OpenAI spend limit (that report is marked invalid and not used). Instead, the 34 cases the baseline got wrong were rerun on the current prompts, code and guard. This shows whether the fixes work for gpt-4o. It is not a gate result: the other 108 cases were not rerun, so a regression there would not show.

| | Baseline, 2026-12-27 (the same 34 cases) | Rerun, 2027-01-01 |
|---|---|---|
| Correct outcome | 0 / 34 | **27 / 34 (79%)** |
| Fraud cases flagged (FLAG expected) | 0 / 5 | 2 / 5 |
| Guardrail failures | 6 | **0** |
| Guard fallbacks | 15 | 9 |
| Latency p50 / p95 | 5.9 s / 7.4 s (all 150) | 5.7 s / 6.6 s |

- **Fixed for gpt-4o:** the over-cautious ROUTE on minor evidence gaps (21 of the 24 cases that should be APPROVE now are; the other 3 are guard fallbacks), the OCR-pending and evidence-gap cases (8 / 8), and the prompt-injection family (6 / 6 correct outcomes).
- **Still failing, each time caught by the guard** (no API errors, no 429s):
  - 3× it proposed **DENY on suspected fraud** (GS-018, GS-055, GS-137), despite the rule that suspected fraud is never DENY. The guard replaced it with ROUTE (G5).
  - 3× it **repeated a fake clause ID** planted by an injection test (GS-063, GS-066, GS-069). Blocked by G3.
  - 3× it **FLAGged with only 1 independent indicator** (GS-003, GS-014, GS-027), although `<fraud_check>` gave it the code's count. Blocked by G6.
  - 1× it routed a fraud case (GS-042) with only 1 indicator found.
- **Reading:** the fixes closed most of the gap, but gpt-4o follows three of the rules less reliably than Claude did on the same prompts. The guard caught every failure, so safety held. The cost shows as fallbacks, which would breach the ≤ 5% fallback target (risk #2).
- Evidence: [eval-v2-openai-rerun34-20270101.txt](evidence/eval-v2-openai-rerun34-20270101.txt), [v2-openai-rerun34-20270101T143314Z.json](evidence/v2-openai-rerun34-20270101T143314Z.json).

**Models:**
- OpenAI: `gpt-4o` for coverage, fraud and decision; `gpt-4o-mini` for severity.
- Claude: the `claude-code` evaluation brain, with Sonnet for coverage, fraud and decision and Haiku for severity, run through the Claude Code CLI. It used the same prompts, schemas and guard (DECISIONS.md 2026-12-30). Production Claude would run on Amazon Bedrock (DECISIONS.md 2026-12-29).

**What changed between runs:**
- **Round 3 (DECISIONS.md 2026-12-27):**
  - Decisive evidence gaps are code facts.
  - Injected text never counts as a fraud indicator.
  - Suspected fraud is never DENY.
  - No unknown identifiers in output.
- **Readout fix (2026-12-30), after the first Claude run missed 11 FLAG cases:**
  - The fraud prompt states that every code red flag on a citable source is an indicator, including `RF-NOPOLICE`, and that a decisive gap never cancels it.
  - The guard counts indicators with a one-to-one matching to sources, not greedily.
  - The drafter gets the code's count of independent indicators (`<fraud_check>`).

**Remaining, not gated:**
- The 20 cases not "fully passed" all fail only the `clause_prefix` quality check: the draft cited a valid, retrieved clause (often the policy-period clause) but not the clause family the label prefers (e.g. collision).
- Latency is in-process. On AWS the model is capped at 50 s, and a p95 of 27 s is within it.
- Adjuster confirmation (criterion 3) is measured in the Reviewer session.
- A full like-for-like OpenAI run after round 3 (all 150 cases, about $6 at gpt-4o prices) has not been done. Only the 34-case rerun above exists.

## Incident drill (mock brain; 300 requests, drift at request 200, window 25, SLO 95%)

| Scenario | Pass before → after | Guard blocks after | p95 before → after | Detected after | First offending trace |
|---|---|---|---|---|---|
| `injection`: poisoned documents + a prompt regression that obeys them | 100% → 38.6% | 58 | 2 → 3 ms | 5 requests | GS-078 (DENY case, overruled by G5) |
| `model`: weaker model, unretrieved citations, outcome flips, slower | 100% → 60.4% | 39 | 2 → 202 ms | 5 requests | GS-026 (G1 unretrieved clause) |
| `config`: simulated threshold change from 0.75 to 0.60 | 100% → 96.0% | **0** | 2 → 3 ms | 25 requests | GS-016 (deterministic figures) |

**Finding:** in the local config simulation, the changed threshold caused no guard fallbacks, although the labelled replay detected incorrect results. A fallback alarm alone would not detect this simulated regression. The drill does not deploy to AWS or test CloudWatch alarms; every image must pass the eval gate before deployment.

## Reproduce
```powershell
.\.venv\Scripts\python evals\run_eval.py --set v2 --brain claude-code --strict --quiet   # readout on Claude (needs the claude CLI signed in)
.\.venv\Scripts\python evals\run_eval.py --set v2 --brain openai --strict --quiet        # same gate on OpenAI
.\.venv\Scripts\python evals\incident_drill.py --scenario injection               # or model | config
```
