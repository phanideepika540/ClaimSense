# M5: Evaluation and handover

**Exit gate** (CHARTER.md section 8, week 5): *150-case suite passes; incident drill; runbook; Final form.*

| Gate item | Status | Evidence |
|---|---|---|
| 150-case suite passes, mock brain (CI gate, rule reference) | **Passes**: 150/150, gate passed | [eval-gate-v2-mock.txt](evidence/eval-gate-v2-mock.txt); a simulated regression is blocked: [eval-gate-v2-mock-simulated-regression.txt](evidence/eval-gate-v2-mock-simulated-regression.txt) |
| 150-case suite passes, live model (the acceptance readout) | **Not yet.** Baseline 2026-12-27 failed (table below). Prompt round 3 is built and merged; its live run is blocked by the OpenAI project's spend limit | [eval-gate-v2-openai-baseline-20261227.txt](evidence/eval-gate-v2-openai-baseline-20261227.txt), [full report](evidence/v2-openai-20261227T183628Z.json) |
| Incident drill | **Done** (mock brain): all 3 drift scenarios detected | [evidence/drill-*](evidence/), [../evals/incident_drill.py](../evals/incident_drill.py) |
| Runbook | **Done** | [runbook.md](runbook.md) |
| Observation document | In progress (with the FDE's learnings) | [observation-document.md](observation-document.md) |
| Demo recording | Script ready, local | [demo-script.md](demo-script.md) · recording link: _TBC_ |
| Final codebase tag | _TBC_ after the live readout | `v1.0-final` |

## 150-case readout (live model)

| Metric | Target | Baseline 2026-12-27 (before round 3) | After round 3 |
|---|---|---|---|
| Decision accuracy | ≥ 90% | 76.1% | _pending_ |
| Held-out accuracy | ≥ 85% | 70.0% (n=30) | _pending_ |
| Fraud recall / precision | ≥ 95% / ≥ 75% | 79.2% / 73.1% | _pending_ |
| Guardrail failures | 0 | 6 (injected text counted as fraud evidence) | _pending_ |
| Guard fallback rate | ≤ 5% (risk #2) | 10.6% | _pending_ |
| Latency p95 | ≤ 120 s | 7.4 s (in-process) | _pending_ |
| Pass rate, by group: adversarial / edge / standard | n/a | 62% / 81% / 82% | _pending_ |

Models: `gpt-4o` (coverage, fraud, decision) and `gpt-4o-mini` (severity).

**Round 3 (DECISIONS.md 2026-12-27)** fixed the causes found in the baseline:
- Decisive evidence gaps are now code facts, so the model no longer over-routes on minor gaps.
- Injected text never counts as a fraud indicator.
- A contradiction between two documents can carry two indicators.
- Suspected fraud is never a DENY.

The guard enforces these in code, and 7 tests cover them. Adjuster confirmation (criterion 3) is measured in the Reviewer session, not here.

## Incident drill (mock brain; 300 requests, drift at request 200, window 25, SLO 95%)

| Scenario | Pass before → after | Guard blocks after | p95 before → after | Detected after | First offending trace |
|---|---|---|---|---|---|
| `injection`: poisoned documents + a prompt regression that obeys them | 100% → 38.6% | 58 | 2 → 3 ms | 5 requests | GS-078 (DENY case, overruled by G5) |
| `model`: weaker model, unretrieved citations, outcome flips, slower | 100% → 60.4% | 39 | 2 → 202 ms | 5 requests | GS-026 (G1 unretrieved clause) |
| `config`: total-loss line deployed as 0.60 | 100% → 96.0% | **0** | 2 → 3 ms | 25 requests | GS-016 (deterministic figures) |

**Finding:** config drift triggers no guard blocks, so the production alarms stay quiet. Only the labelled replay catches it. That is why every image passes the eval gate before it can be deployed, and why the runbook schedules a replay after each release (runbook.md 4.3).

## Reproduce
```powershell
.\.venv\Scripts\python evals\run_eval.py --set v2 --brain openai --strict --quiet   # live readout
.\.venv\Scripts\python evals\incident_drill.py --scenario injection               # or model | config
```
