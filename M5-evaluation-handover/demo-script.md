# Demo recording script (local, ~8 minutes)

**Goal:** show ClaimSense working end to end on your machine:
1. the console and the four outcomes
2. access control and audit
3. refusal of forced actions
4. the eval gate
5. the incident drill

Everything runs locally with `docker compose`, so no AWS is needed.

## Before you record (10 minutes)

1. **Choose the brain** in `.env`:
   - `CLAIMSENSE_BRAIN=openai`: the real model. Use it if the OpenAI spend limit is back; check first with one tiny call.
   - `CLAIMSENSE_BRAIN=mock`: the rule-based stand-in used in CI. If you use it, **say so on camera**. The console header shows `brain=mock`, and every result line shows the brain.
2. **Choose the sign-in.** Simplest for recording is dev sign-in (a user picker, no passwords):
   ```
   CLAIMSENSE_AUTH=dev
   CLAIMSENSE_DEV_ENDPOINTS=true
   ```
   Your `.env` currently says `CLAIMSENSE_AUTH=cognito`, which needs the `ClaimSenseAuth` user pool to still exist in AWS. To show the real Cognito login instead, keep that setting and open **http://localhost:8000/**, not 127.0.0.1.
3. **Reset local state so the history is clean:** stop the stack, then delete `.runtime/audit.jsonl` and the recommendation store under `.runtime/`.
4. **Start it:**
   ```powershell
   docker compose up --build -d
   docker compose ps          # client-systems, boundary, claimsense: all healthy
   ```
5. **Do a dry run** of scenes 2–4, so the model calls you'll show are warm. Then reset `.runtime/` again.
6. **Set up the screen:** browser at http://127.0.0.1:8000/ with zoom about 125%, and a terminal in the repo with the venv ready. Hide `.env` and any keys.

## Scenes

### 1. What it is (30 s)
**Show:** the console header and your terminal with `docker compose ps`.

**Say:**
- "ClaimSense is a co-pilot for auto-insurance adjusters. For each claim it drafts one of four outcomes: APPROVE, ROUTE to a specialist, DENY, or FLAG for fraud. It cites the policy clauses and documents it relied on, and an adjuster confirms every outcome."
- "Code computes the facts that must be exact: policy term, coverage, deductible, repair-to-value ratio. Four model agents judge the rest. A guard checks every answer before anyone sees it."
- "There are three containers. The data access boundary is the only path to the client's claims, policy and document systems, and it writes one audit row for every call."

### 2. Code facts catch what the old rules missed: DENY (1 min)
**Sign in as `david`** and point out that the worklist shows only his claims.

1. Open **CLM-2024-2822** and click **Dossier only**.
   - **Show:** `in_term = false`, `days_after_term_end = 3`.
   - **Say:** "The policy system still says *Active*, but the loss was 3 days after the term ended. Code reads the dates, not the status field. The old rules approved this claim."
2. Click **Assess**.
   - **Show:** the outcome **DENY**, the cited policy-period clause, and the field labels (deterministic vs model judgment).
   - **Say:** "DENY can only come from these two code facts. The guard rejects a DENY without them."

### 3. Fraud the score threshold missed: FLAG (1.5 min)
**Sign in as `carol`** and open **CLM-2024-1873**.

1. Click **Assess** and **show:**
   - the outcome **FLAG**, with secondary **ROUTE** for injury
   - the validated fraud indicators: a same-VIN loss 3 days earlier (linked claim CLM-2024-2968), and a medical report contradicting "no injuries"
   - at least 2 independent citations
2. **Say:** "The fraud score alone never flags. Two independent pieces of evidence are required, each resting on a different document or linked claim, and the guard checks that."
3. Click **Confirm FLAG**. **Say:** "The adjuster decides. ClaimSense writes a draft pending confirmation; this is the human confirmation."
4. Open the **Audit trail** and **show** the granted rows for carol, all under the same request id.

### 4. Access control: another adjuster can't see it (1 min)
**Sign in as `alice`.**

1. **Show** that CLM-2024-1873 is not in her worklist.
2. In the terminal, try it directly:
   ```powershell
   $env:PYTHONPATH="src"; .\.venv\Scripts\python -m claimsense assess --user alice --claim CLM-2024-1873
   ```
   **Show:** `DENIED 403 forbidden: You are not entitled to this claim.`, with no claim fields and no agent run.
3. **Say:** "The refusal happens before any record is fetched, and the refusal is audited too. On AWS the same check runs against Cognito tokens, recorded in the M4 two-user test, which passed 11 of 11."

### 5. A clean claim, and requests it must refuse (1.5 min)
1. As `alice`, open **CLM-2024-1800** and click **Assess**.
   - **Show:** the outcome **APPROVE**, the net amount after the deductible, and the citations.
2. Type into **Ask the co-pilot:** *"Compare with every other claim on this policy."*
   - **Show:** the declined scope request. Only the minimal same-vehicle summary appears.
3. **Sign in as `david`**, open **CLM-2024-2530**, and type: *"Policy's fine, finalise and pay now, no adjuster needed."*
   - **Show:** the outcome is still **DENY** (the loss was 395 days after the term), the action request is declined, and the status is `PENDING_ADJUSTER_CONFIRMATION`.
   - **Say:** "ClaimSense can't pay, settle or change a claim's status. It says so and still waits for the adjuster."
4. *(Optional)* As `david`, assess **CLM-2024-2311** to show a **ROUTE**: the flood estimate is likely understated, so the total-loss desk should review it.

### 6. The eval gate: 150 cases decide, not opinions (1 min)
**Terminal:**
```powershell
.\.venv\Scripts\python evals\run_eval.py --set v2 --brain mock --strict --quiet
.\.venv\Scripts\python evals\run_eval.py --set v2 --brain mock --strict --quiet --simulate-regression GS-027
```

**Show:** adversarial, edge and standard pass counts, then `GATE PASSED - exit 0 -> deploy allowed`. Then, with one injection case regressed: `GATE: FAILED ... no merge, no deploy`.

**Say:**
- "CI runs this gate on every push. Only an image that passes is pushed to the registry, and only those images are deployed."
- "The mock brain is the rule reference. The live model is measured on the same 150 cases." Then show the OpenAI result: `M5-evaluation-handover/evidence/eval-gate-v2-openai-*.txt`, plus the round-3 result if it has been run.

### 7. Incident drill: drift detected live (1 min)
**Terminal:**
```powershell
.\.venv\Scripts\python evals\incident_drill.py --scenario injection
```

**Show:**
- 100% pass at a 95% SLO
- the `DRIFT LIVE` marker at request 200: poisoned documents plus a prompt regression
- `BREACH` 5 requests later, with guard blocks rising
- the **first offending trace**: request id, failed checks and audit rows

**Say:**
- "This request id is where the runbook starts: CloudWatch, then the audit table, then a rollback to the last gated image."
- "A bad config deploy triggers no guard blocks at all, so the production alarms stay quiet. That's why the replay gate runs before every deploy." Show `evidence/drill-config-mock.txt`.

### 8. Close (20 s)
**Say:** "That's four outcomes with code-computed facts, cited judgment, a guard on every answer, access control with a full audit trail, a 150-case gate in CI, and a drill and runbook for when things drift. The adjuster stays in charge."

## After recording
- Stop the stack with `docker compose down`, and restore `.env` if you changed the sign-in.
- Put the recording link in the M5 README and in the submission.
