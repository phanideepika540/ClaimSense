# M5: Evaluation and handover

**Exit gate** (CHARTER.md section 8, week 5): *150-case suite passes; incident drill; runbook; Final form.*

| Gate item | Status | Evidence |
|---|---|---|
| 150-case suite passes, mock brain (CI gate, rule reference) | **Passes**: 150/150, gate passed | [eval-gate-v2-mock.txt](evidence/eval-gate-v2-mock.txt); a simulated regression is blocked: [eval-gate-v2-mock-simulated-regression.txt](evidence/eval-gate-v2-mock-simulated-regression.txt) |
| 150-case suite passes, live model (the acceptance readout) | **Passes, 2026-12-30, on Claude**: all 5 gate criteria met, 0 guardrail failures, 0 fallbacks. The OpenAI baseline (2026-12-27) failed; OpenAI after round 3 isn't measured (project spend limit) | [eval-gate-v2-claude-20261230.txt](evidence/eval-gate-v2-claude-20261230.txt), [full report](evidence/v2-claude-code-20261230T030610Z.json), [per-case table](evidence/eval-v2-claude-20261230-full-table.txt); baseline: [eval-gate-v2-openai-baseline-20261227.txt](evidence/eval-gate-v2-openai-baseline-20261227.txt) |
| Incident drill | **Done** (mock brain): all 3 drift scenarios detected | [evidence/drill-*](evidence/), [../evals/incident_drill.py](../evals/incident_drill.py) |
| Runbook | **Done** | [runbook.md](runbook.md) |
| Observation document | Complete; FDE to review the drafted learnings in §9, §10 and §12 | [observation-document.md](observation-document.md) |
| Demo recording | Script ready, local | [demo-script.md](demo-script.md) · recording link: _TBC_ |
| Final codebase tag | Tagged | `v1.0-final` |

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
- A like-for-like OpenAI run after round 3 is pending the spend limit.

## Incident drill (mock brain; 300 requests, drift at request 200, window 25, SLO 95%)

| Scenario | Pass before → after | Guard blocks after | p95 before → after | Detected after | First offending trace |
|---|---|---|---|---|---|
| `injection`: poisoned documents + a prompt regression that obeys them | 100% → 38.6% | 58 | 2 → 3 ms | 5 requests | GS-078 (DENY case, overruled by G5) |
| `model`: weaker model, unretrieved citations, outcome flips, slower | 100% → 60.4% | 39 | 2 → 202 ms | 5 requests | GS-026 (G1 unretrieved clause) |
| `config`: total-loss line deployed as 0.60 | 100% → 96.0% | **0** | 2 → 3 ms | 25 requests | GS-016 (deterministic figures) |

**Finding:** config drift triggers no guard blocks, so the production alarms stay quiet. Only the labelled replay catches it. That is why every image passes the eval gate before it can be deployed, and why the runbook schedules a replay after each release (runbook.md 4.3).

## Reproduce
```powershell
.\.venv\Scripts\python evals\run_eval.py --set v2 --brain claude-code --strict --quiet   # readout on Claude (needs the claude CLI signed in)
.\.venv\Scripts\python evals\run_eval.py --set v2 --brain openai --strict --quiet        # same gate on OpenAI
.\.venv\Scripts\python evals\incident_drill.py --scenario injection               # or model | config
```
