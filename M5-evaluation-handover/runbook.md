# ClaimSense runbook

**For:** whoever operates the ClaimSense pilot: the FDE team now, the client's platform team after handover.
**Goal:** get from "something looks wrong" to the request that shows it, and back to a known-good state, quickly.

ClaimSense only ever **drafts** a recommendation; an adjuster confirms every outcome. When ClaimSense is unhealthy, the safe state is **"route everything to a human"**: the guard already does this per request (labelled `deterministic_fallback` ROUTE). Nothing in this runbook needs a payment, reserve or claim-status change to be undone, because ClaimSense can't make one.

## 1. Signals

| Signal | Where | Fires when | Severity |
|---|---|---|---|
| `claimsense-fallback-rate` | CloudWatch alarm → SNS `claimsense-alarms` | guard fallbacks > 5% of assessments over 1 h (from 10 assessments) | **High**: the model is being overruled; quality or an attack |
| `claimsense-assess-p95` | CloudWatch alarm | p95 assessment latency > 45 s over 5 min | Medium: near the 50 s model cap, runs are about to fall back |
| `claimsense-5xx-rate` | CloudWatch alarm | 5xx > 2% of requests in 2 of 3 five-minute periods (from 20 requests) | High: users see errors |
| `claimsense-no-healthy-app` | CloudWatch alarm | no healthy claimsense task behind the ALB for 2 min | **Critical**: the console is down |
| Eval gate | CI (`eval-gate.yml`), or `run_eval.py --set v2 --brain <brain> --strict --quiet` | accuracy < 90%, any guardrail failure, held-out < 85%, fraud recall < 95% / precision < 75% | Blocks merge and deploy |
| Labelled replay | Local synthetic replay with `evals/incident_drill.py` | rolling pass rate < 95% | Can detect simulated drift that produces no fallbacks; does not test AWS alarms (see 4.3) |

Dashboard: CloudWatch → Dashboards → `ClaimSense` (stack output `DashboardUrl`). It holds the alarm states, the latency and fallback graphs, and **"Recent assessments"**, a list ordered with fallbacks and the slowest runs first. Each row carries its `request_id`.

## 2. From an alarm to one request (the trace)

Every assessment has one `request_id` (`req-` plus 16 hex characters), returned to the browser as `X-Request-Id`. The same id is on its EMF metric line and on every audit row it caused.

1. **Find it.** Look on the dashboard's "Recent assessments" widget, or run this in CloudWatch Logs Insights on the claimsense log group:
   ```
   fields @timestamp, request_id, claim_id, outcome, verdict_source, AssessLatencyMs, brain
   | filter event = "assessed" and verdict_source = "deterministic_fallback"
   | sort @timestamp desc | limit 50
   ```
2. **See what the guard rejected.** The pipeline's log line for that request (`assessed <claim> outcome=... source=... guard=...`) and the API response's `guard.violations` name the failed checks, e.g. `G1 cited clause CLS-COL-999 was not retrieved`, `G5 APPROVE not allowed: ...`, `G6 FLAG needs >= 2 independent ...`, `G0 model error: RateLimitError ...`.
3. **See everything it touched.** Look in the audit table (stack output `AuditTableName`). It has partition key `request_id`, so query by the id:
   ```
   aws dynamodb query --table-name <AuditTableName> --key-condition-expression "request_id = :r" \
     --expression-attribute-values '{":r":{"S":"req-..."}}' --consistent-read
   ```
   To see a claim's full history, use the `by_claim` index (partition key `claim_id`).
   Locally: `.runtime/audit.jsonl`, or `GET /dev/audit?request_id=req-...` with dev endpoints on.
4. **Reproduce it offline.** `python -m claimsense assess --user <user> --claim <claim>` with the same brain shows the same dossier and guard result. `python -m claimsense dossier ...` shows what code alone computed.

The incident drill prints this entry point for you: `first offending trace: req-... (case, claim)`, its failed checks, its guard violations and its audit rows.

## 3. First 10 minutes, any alarm

1. **Acknowledge** in the alarm channel and note the time and the alarm.
2. **Open the dashboard.** Did latency, fallbacks or 5xx move first? Is it one claim or all claims?
3. **Find what changed.**
   - The `ImageSource` stack output and the ECS task definition show which image tag is running.
   - The commit history shows prompts, rules and the guard.
   - The Secrets Manager version history shows the model key.
   - The model provider's status page shows provider incidents.
4. **Pick one bad `request_id`** and follow section 2.
5. **Decide** using section 4. If unsure, **roll back** (section 5): a rollback is cheap, and a bad recommendation is still caught by the adjuster.

## 4. Playbooks

### 4.1 Fallback rate high (`claimsense-fallback-rate`)
The guard is overruling the model. Every affected claim was routed to a human with the label, so users are safe. The co-pilot is just less useful.

| `guard.violations` mostly say | Likely cause | Action |
|---|---|---|
| `G0 model error: RateLimitError ... spend limit` / `insufficient_quota` | The model account is out of budget (this happened on 2026-12-27) | Raise the provider spend limit or add credit. No deploy needed. Confirm with one tiny call. |
| `G0 model error: ... 403 does not have access to model` | The model name isn't allowed for the project | Set `MODEL_FAST` / `MODEL_SMART` to models the project can use, or change the project's model access |
| `G0 model stage timed out` | The model is slow (often alongside `assess-p95`) | See 4.2 |
| `G1` / `G2` / `G3` (citations, ids) | The model or prompt changed: it cites clauses it didn't retrieve, or unknown ids | Roll back to the last gated image. Then run the v2 gate on the new build to find the regression. |
| `G5 ... APPROVE not allowed` / `DENY without a deterministic basis` | The prompt or model is ignoring the code facts | Same as above |
| `G6 FLAG needs >= 2 independent ...` across many claims | Possible injected document text pushing claims to FLAG, or a prompt regression | Check `suspicious_content` in the responses and the document sources (4.4) |

### 4.2 Latency high (`claimsense-assess-p95`)
- Runs over 50 s become fallbacks (CloudFront waits at most 60 s), so 4.1 usually follows.
- Look at `timings_ms` in a slow response: `agents` is the model, while `reads` and `write` are the boundary and the client systems.
- If the cause is the model provider, wait or switch to the faster model through the `MODEL_SMART` setting. Nothing is unsafe meanwhile.
- If the cause is reads or writes, check the boundary and client-system logs and their ECS CPU and memory widgets.

### 4.3 Wrong answers with no fallbacks (silent drift)
- **The drill's key finding:** its local `config` scenario changes the total-loss threshold in-process from 0.75 to 0.60. It produces **0 simulated guard fallbacks**, while the labelled replay catches incorrect deterministic figures. The drill does not deploy a bad config or test AWS production alarms.
- A production fallback alarm cannot detect a regression that produces no fallbacks. The replay's pass-rate check is a separate signal.
- **Prevention:** every change goes through the CI eval gate before an image can be pushed to ECR, and only gated image tags are deployed.
- **Validation:** run the labelled replay against the candidate code and use the eval gate before deployment. The current drill is local and synthetic; it does not exercise the deployed AWS service. To validate AWS telemetry, use an isolated staging deployment and send authorized synthetic assessments through that service.
- **After deployment:** monitor actual CloudWatch metrics and logs. If a production incident is suspected, investigate using the real AWS `request_id` and its DynamoDB audit rows (sections 1–2).
- **Response:** roll back (section 5). Then diff `src/claimsense/deterministic/rules.py` and the dossier code against the last tag.
- Adjuster overrides are the business-side signal: a rising override rate on one outcome type is drift. They're recorded with reasons through R9–R12.

### 4.4 Suspected prompt injection campaign
- **Signs:** `suspicious_content` appearing in many responses, rising FLAG or fallback rates, and the drill's `injection` pattern.
- **What protects users:**
  - Document text is passed as data and neutralised.
  - Detected instructions are listed in `<code_findings>` with the instruction to ignore them.
  - Indicators about injected text never count toward FLAG (G6).
  - The guard enforces the code facts.
  - Figures from injected text can't be quoted (G4).
- **Actions:**
  1. Collect the affected `request_id`s and their document ids.
  2. Tell the document-system owner and the SIU lead: tampered documents are themselves a fraud signal.
  3. Do not delete the documents; they're evidence.
  4. If outcomes are wrong despite the guard (pass rate falls in a replay), roll back the prompt or model change.

### 4.5 5xx or console down (`claimsense-5xx-rate`, `claimsense-no-healthy-app`)
- **Find the failing service.** Check the ECS service events and the task logs of `claimsense`, `boundary` and `client-systems`.
- **Audit write failures:** if the audit table can't be written, calls fail **by design** ("no audit, no data"). Check DynamoDB throttling, the table status and the boundary role. Do not bypass the audit.
- **Restart path:** force a new deployment of the service with the same image. If that doesn't help, roll back (section 5).
- **401s** are not 5xx and aren't audited (no identity). A spike means a Cognito or client-config problem; check `/auth/config` and the app client's callback URL.

### 4.6 Access or audit concern (an adjuster saw a claim they shouldn't)
- **Treat it as a security incident:** inform the CISO.
- Query the audit `by_claim` index for the claim and check who read what, granted or denied, and under which `request_id`.
- Entitlement is code in the boundary, keyed on `assigned_adjuster`. Run `scripts/two_user_test.py` against the environment (11 checks) to confirm the boundary still refuses.

## 5. Rollback: back to a known-good build

Only gated images run on AWS. Each is tagged with the commit SHA that passed the eval gate (ECR tags are immutable).

1. **Pick the tag.** It's the last commit whose CI run passed and that ran healthily, found in the GitHub Actions history or ECR.
2. **Deploy it from CloudShell, in `infra` with the venv active:** `cdk deploy ClaimSenseApp -c image_tag=<sha>`. Add `-c brain=openai` if the live model is used.
3. **Check:** the `ImageSource` output reads `ECR claimsense:<sha> (CI, gated)`, `/health` is OK, one assessment succeeds, and the alarms return to OK.
4. **If the model provider itself is the problem,** deploy with `-c brain=mock`. Every response then comes from the rule-based stand-in with the brain shown on screen. **Tell the adjusters** that recommendations are rule-based until the provider is back.
5. **Record it:** add a line to DECISIONS.md if a setting changed, plus a short incident note (template below).

Local equivalent: `git checkout <tag>` then `docker compose up --build -d`.

## 6. After the incident
- Write the incident note: what happened, the first offending `request_id`, time to detect, time to recover, the root cause, and what changes (a test, an eval case, an alarm, a doc).
- **Add the failing pattern to the golden set** (through `evals/build_golden_set.py`, never by editing the JSONL), so the gate blocks it next time.
- Re-run the drill to confirm the signal still fires.

## 7. Drill: how to practise this runbook
```powershell
.\.venv\Scripts\python evals\incident_drill.py --scenario injection   # or model | config; --brain openai uses API calls
```
This is a local synthetic replay, not an AWS deployment or production-traffic test. Each scenario prints a rolling pass rate against the 95% target, simulated guard fallbacks, local p95, a `DRIFT LIVE` marker and the first offending trace with in-memory audit rows. That request ID is local; it will not be in CloudWatch or the AWS audit table. Recorded runs are in [evidence/](evidence/). Use the trace to practise the investigation steps, and use real AWS request IDs for production incidents.

## Contacts and ownership
| Area | Owner |
|---|---|
| Pipeline, prompts, guard, evals, this runbook | FDE team (until handover), then the client's platform team |
| Model provider account (spend limits, model access) | Account owner of the OpenAI project / AWS Bedrock access |
| Entitlement, audit, access incidents | CISO |
| Fraud signals, tampered documents | SIU lead |
| Business-side drift (override rates) | Claims Manager |

Sources: DECISIONS.md 2026-12-03 (guard and fallback), 2026-12-21 (one audit trail), 2026-12-23 (alarm thresholds, AWS layout), 2026-12-27 (round 3); `infra/claimsense_infra/monitoring.py`; `evals/incident_drill.py`; risk-register.md #2, #3, #5.
