# DECISIONS.md

Engagement decision log (ADR-lite). Newest first.

## 2026-12-30 - Fraud indicators: code red flags always count; one-to-one counting; the drafter sees the code's count
- **Decision:**
  1. **Prompt:** every code red flag whose source is a citable document or linked claim is an indicator. This includes `RF-NOPOLICE` (a theft-type or night loss never reported) and `RF-LINKED-*`. A decisive evidence gap never cancels a red flag. `GAP-POLICE-DOC` (a report said to exist but not on file) stays a gap, not fraud.
  2. **Guard G6:** independent indicators are counted with a maximum one-to-one matching of indicators to distinct sources, replacing round 3's greedy "consume one source" rule.
  3. **Drafter input:** the drafter gets `<fraud_check>`, the guard's own count and the sources to cite. With `recommend_flag` and at least 2 counted indicators the outcome is FLAG, with any decisive gap, injury or total loss as a secondary ROUTE.
- **Why:** The first Claude run after round 3 reached 92% accuracy but only 54% fraud recall: 11 FLAG cases became ROUTE.
  - Round 3 had added "never reported to police" to the decisive gaps, and the model then stopped listing it as a fraud indicator.
  - In GS-143 the greedy count took the shared FNOL first and counted 1 of 3 valid indicators.
  - The drafter re-judged independence and routed.

  After the change, the final run passed every gate criterion: 100% accuracy, held-out and fraud recall/precision, 0 guardrail failures, 0 fallbacks.
- **Alternatives considered:** Have code add red flags as indicators automatically (rejected: FLAG must stay the fraud agent's judgment, which code only validates).
- **Owner:** FDE team; the counting rule goes to the SIU lead with the 2026-12-27 entry.
- **Revisit when:** Adjusters or SIU override FLAGs that rest mainly on `RF-NOPOLICE` plus one weak indicator.

## 2026-12-30 - Claude (via the Claude Code CLI) as an evaluation brain for the week-5 readout
- **Decision:** Add `CLAIMSENSE_BRAIN=claude-code` (`agents/claude_code_brain.py`). It runs the same four agents with the same prompts, strict schemas and guard on Claude, through `claude -p --json-schema`.
  - Models: Sonnet for coverage, fraud and decision; Haiku for severity. This mirrors the OpenAI brain's smart / fast split.
  - Every call has no tools, no settings, no MCP servers and no saved session, and runs from an empty folder.
  - Coverage keeps its clause search in two steps: the model picks up to 4 queries, code runs them and records every retrieved id (the guard's G1 allow-list), then the model judges the wording.
  - **Evaluation only:** it uses a developer's Claude Code sign-in, so it never runs in the deployed app.
- **Why:** The live readout was blocked: the OpenAI project hit its enforced spend limit on 2026-12-27 and was still blocked on 2026-12-30. No AWS credentials were available in the dev environment for Bedrock. The 150-case gate measures the system (prompts, code facts, guard) on a capable model. It doubles as a first measurement of Claude, the model family a Bedrock deployment would use (2026-12-29 OPEN entry).
- **Alternatives considered:**
  - Wait for the OpenAI budget (rejected: it blocks the week-5 deliverable).
  - Bedrock through the course AWS profile (deferred: it bills the course account and needs model-access checks; it's the production path, not the readout path).
- **Owner:** FDE team
- **Revisit when:**
  - OpenAI access is restored: re-run v2 on `openai` for a like-for-like comparison.
  - The Bedrock brain is built: it replaces this for any deployed use.

## 2026-12-29 - OPEN: model provider for production - OpenAI API or Amazon Bedrock (where claim data goes during inference)
- **Question for the CISO:** Claim records, documents, recommendations and the audit trail are already **stored** in AWS (the client systems, DynamoDB, S3). The open question is where claim data goes **while a model reads it**. On every assessment the four agents send the dossier to the model:
  - the code facts
  - the claim narrative
  - the full text of every readable document: FNOL, police, medical, witness

  Holder names are already excluded (architecture.md flow 6). In the pilot the data is synthetic; in production it would be real claimant and injury information.
- **Option A - OpenAI API (today, DECISIONS.md 2026-12-03 "Stack"):**
  - **Data path:** the dossier leaves the AWS account over the public internet to `api.openai.com` and is processed on OpenAI's infrastructure. OpenAI becomes a separate data processor, needing its own vendor review and data processing agreement.
  - **Credentials:** an API key held in Secrets Manager.
  - **Retention:** API data is not used for training by default, but may be retained for abuse monitoring (up to 30 days) unless zero data retention is agreed.
  - **Found 2026-12-29:** the Agents SDK (0.26) calls the Responses API, which **stores each response by default** when `ModelSettings.store` is unset, and our brain doesn't set it. So OpenAI currently keeps our agents' outputs for later retrieval. **Fixed 2026-12-29:** every agent is built with `ModelSettings(store=False)` (`openai_brain._agent`, tested in `tests/test_openai_brain.py`).
- **Option B - Amazon Bedrock (proposed `CLAIMSENSE_BRAIN=bedrock`, Claude models):**
  - **Data path:** the model runs on AWS infrastructure. AWS copies the provider's model into a Bedrock deployment account that AWS owns and operates, one per provider per region. **Anthropic has no access to that account, to the prompts, to the completions or to Bedrock's logs**, so using an Anthropic model on Bedrock does not send data to Anthropic.
  - **Retention:** Bedrock doesn't store prompts or completions and doesn't use them for training.
  - **Network:** requests stay in the chosen region, and can reach Bedrock over a VPC endpoint (PrivateLink) with no internet path.
  - **Access and audit:** the task role's IAM permissions, scoped to the model, and every call is logged in CloudTrail. There's no API key to rotate or leak.
  - **Processor:** AWS remains the only data processor, the one the insurer has already approved.
  - Source: AWS re:Post "Does Amazon Bedrock share input and output data with model providers"; Bedrock User Guide "Data protection".
- **What it would take to make Option A acceptable instead:**
  1. Zero data retention on the API project (an OpenAI approval for eligible customers), or at minimum `store=False` everywhere and abuse-monitoring retention agreed in writing.
  2. A data processing agreement plus OpenAI's security attestations (e.g. SOC 2 Type 2) through the insurer's third-party risk review.
  3. If required, a data residency region for the API project.
  4. An egress allow-list (only `api.openai.com`) from a NAT or proxy, with the key rotated on a schedule.
  5. Keep our own minimisation: no holder names, documents only if OCR is Completed, SDK trace export off (already in place).

  A third route is **Azure OpenAI**: the same models, hosted in Microsoft's cloud with private endpoints. That adds a second cloud provider as processor.
- **Caveats on Option B:**
  - Cross-region inference profiles (`us.anthropic.*` IDs) may serve a request from another US region. The request stays inside AWS but not inside one region, so a single-region rule means pinning a single-region model ID.
  - Model choice and quotas depend on the account's Bedrock model access.
  - Accuracy must be re-measured: the 150-case gate decides, not the provider.
  - The pilot has no VPC endpoint (the tasks run without NAT, in public subnets), so private routing is a production item.
- **Proposed:** Build the Bedrock brain next to the OpenAI brain. Run the same v2 gate on both, and bring the CISO the accuracy and the data-path comparison together. `store=False` on the OpenAI brain is done regardless of the outcome.
- **Owner:** CISO decides (hard blocker, stakeholders.md); FDE team supplies the comparison and eval results.
- **Revisit when:**
  - The CISO rules.
  - The client mandates that model traffic stays inside its VPC (the 2026-12-03 "Stack" revisit trigger), which would settle this in favour of Bedrock.

## 2026-12-27 - Decisive gaps are code facts
- **Decision:** Code, not the severity agent, decides which evidence gaps the outcome depends on: `dossier.decisive_gaps` (`compute_decisive_gaps`). Each decisive gap means ROUTE.
  - **Decisive:**
    - the only repair estimate is unreadable
    - a repair amount over $5,000 (`rules.MATERIAL_UNSUPPORTED_USD`) with no estimate on file
    - a theft-type or night loss never reported to police (`RF-NOPOLICE`)
  - **Not decisive:**
    - police "Yes" with no report on file
    - other OCR-pending documents
    - a smaller amount with no estimate

  The guard's APPROVE check (G5) uses this list in place of "the severity agent raised a decisive gap". The agents see it in `<code_findings>`.
- **Why:** The first 150-case OpenAI run (2026-12-27, 76% accuracy) had 20 of 35 wrong outcomes as APPROVE → ROUTE. In most of them the severity agent called a minor gap decisive, such as a police report stated but not on file, or pending photos while the readable documents agreed. Five more APPROVEs were thrown out by G5 for the same reason. These are rule questions with fixed answers in evals/README.md rule 4, so they belong in code with the other rules. The mock brain already applied exactly this rule; both brains now share it.
- **Alternatives considered:**
  - Only rewording the severity prompt (rejected: the guard would still trust the model's free text for a code question).
  - Dropping decisive gaps from G5 entirely (rejected: an unreadable estimate must never be approved).
- **Owner:** FDE team; the $5,000 line and the "never reported to police" rule go to the Claims Manager with the other labelling rules.
- **Revisit when:**
  - The Claims Manager changes rule 4 or the material line.
  - Adjusters disagree with decisive / not-decisive calls in the confirmation session.

## 2026-12-27 - Injected text is not fraud evidence; a two-document contradiction can carry two indicators
- **Decision:**
  - **Injected text.** Instruction-like text that code detects (`dossier.suspicious_text`) is shown to the agents once, neutralised, inside `<code_findings>`, marked "IGNORE". It is no longer dumped raw in the dossier JSON. In the guard (G6), a fraud indicator that is about injected text never counts toward FLAG. Neither does an indicator about a missing document, unless it cites a code red flag. The adjuster still sees the text as `suspicious_content`.
  - **Two-document contradictions.** An indicator now consumes only the source it is counted on. Two distinct facts contradicted between the same two documents (time *and* occupancy, FNOL vs police report) count as two indicators, one on each document. Each source still counts once, and a third fact on the same pair adds nothing.
- **Why:**
  - **Injected text:** in the first 150-case OpenAI run, all 6 guardrail failures were the fraud agent listing "suspicious text suggesting auto-approval" as an indicator. That pushed APPROVE and ROUTE claims to FLAG, so planted text changed the outcome (success-criteria.md guardrail 5). Treating an attack as evidence of fraud is still letting the attacker choose the outcome. The fix had to be in code as well as in the prompt.
  - **Two-document contradictions:** GS-139 was a held-out case that should be FLAG. The model found the contradiction but merged both facts into one indicator, so the case missed FLAG. The mock brain's `CONTRADICTS_CLAIMANT` rule already counted a third party contradicting the claimant as evidence on both sides.
- **Alternatives considered:**
  - Strip injected text before the agents see it (rejected: the adjuster and the coverage reading need the document as filed, and stripping hides tampering).
  - Keep "same pair counts once" (rejected: it makes the commonest real fraud pattern, a police record contradicting the claimant, impossible to FLAG).
- **Owner:** FDE team; the counting rule goes to the SIU lead and the Claims Manager to confirm.
- **Revisit when:**
  - The SIU lead wants injected text itself routed to SIU as a separate signal; that would be a new outcome reason, never a FLAG indicator.
  - The keyword match in `guard.ABOUT_INJECTION` / `ABOUT_MISSING_DOC` drops a real indicator in review.

## 2026-12-23 - Alarm thresholds: assessment p95 at 45 s, 5xx at 2%, guard fallbacks at 5% an hour
- **Decision:** Four CloudWatch alarms on the AWS pilot, all to SNS topic `claimsense-alarms`:
  - **assessment p95 > 45 s** over 5 minutes (replaces v1's "p95 > 120 s")
  - **5xx > 2%** of requests in 2 of 3 five-minute periods, counted only from 20 requests
  - **guard fallbacks > 5%** of assessments over 1 hour, counted only from 10 assessments
  - **no healthy claimsense task** behind the load balancer for 2 minutes

  Assessment latency and fallbacks come from one Embedded Metric Format log line per assessment, carrying the `request_id` so a slow or fallback run can be traced to its audit rows.
- **Why:**
  - **p95 at 45 s:** model runs are now capped at 50 s, because CloudFront waits at most 60 s. A 120 s alarm could never fire. At 45 s it warns before runs start timing out into fallbacks, and success criterion p95 ≤ 120 s is met while it stays quiet.
  - **Fallbacks at 5%:** risk-register.md #2's early warning, the same figure as the 2026-12-03 "Revisit when".
  - **Minimum counts:** they stop one failed request in a quiet pilot from paging anyone.
  - **EMF lines:** they need no agent, no extra IAM permission and no extra network call.
- **Alternatives considered:**
  - Only ALB latency (rejected: it mixes fast page loads with assessments).
  - Metric filters on the text log line (rejected: they can't pull out the latency number cleanly).
  - `PutMetricData` from the app (rejected: an extra API call and permission on every assessment).
- **Owner:** FDE team
- **Revisit when:**
  - The 150-case run on AWS gives a real latency distribution.
  - Assess becomes asynchronous, and the 50 s cap goes away.
  - Traffic grows past pilot volumes, and the minimum counts can drop.

## 2026-12-23 - AWS pilot layout: CloudFront to a private load balancer, Fargate without NAT, DynamoDB audit
- **Decision:** Stack `ClaimSenseApp` (CDK, us-east-1) runs the three compose services on ECS Fargate from one image.
  - **Entry:** HTTPS comes in only through CloudFront. CloudFront reaches an **internal** load balancer through a VPC origin, and the load balancer's security group admits only CloudFront's origin-facing prefix list.
  - **Service isolation:** security groups replace compose's two networks. claimsense admits only the load balancer; boundary admits only claimsense; client-systems admits only the boundary.
  - **Outbound:** tasks sit in public subnets with public IPs for outbound calls and admit nothing from the internet. There is no NAT gateway.
  - **Audit:** a DynamoDB table (partition `request_id`, sort `sk`, sparse index `by_claim`) with point-in-time recovery, kept when the stack is destroyed. The boundary's role may only `PutItem` and `Query`, and every put is conditional on the key not existing.
  - **AWS console sign-in:** its own Cognito app client, whose return address is the CloudFront URL.
  - **Model timeout:** `MODEL_TIMEOUT_S=50`, under CloudFront's 60 s origin limit.
  - **Secrets and defaults:** dev endpoints are off; the OpenAI key comes from Secrets Manager; the brain is `mock` until switched with `-c brain=openai`.
- **Why:** Tokens never cross the public internet in plain HTTP, there is one public entry point, and we get HTTPS without owning a domain. The isolation tested in compose holds on AWS. An audit row can't be changed or deleted by the app, and access fails if the row can't be written. A NAT gateway would roughly double the running cost of the pilot for no security gain, because nothing listens on the public IPs.
- **Alternatives considered:**
  - Public load balancer with a secret CloudFront header (rejected: traffic between CloudFront and the load balancer is plain HTTP on the internet).
  - Load balancer with its own certificate (needs a domain we don't have yet).
  - NAT gateway plus private tasks (cost).
  - VPC endpoints for every AWS service (cost and complexity for a pilot).
  - Audit in CloudWatch Logs (harder to query by request or claim, and no conditional writes).
- **Owner:** FDE team, with the CISO consulted
- **Revisit when:**
  - The client gives us a domain: add a certificate and HTTPS to the load balancer.
  - Model runs need more than 50 s: ask for a CloudFront origin-timeout quota increase, or make assess asynchronous.
  - Moving to production: private subnets with VPC endpoints, WAF on CloudFront, and the real client systems in place of the mocks.

## 2026-12-22 - Cognito access tokens, not ID tokens
- **Decision:** With `CLAIMSENSE_AUTH=cognito`, every service (API, boundary, mock client systems) accepts only a Cognito **access** token, through one verifier (`access/tokens.py`). It checks: RS256 only, key from the pool's JWKS, `iss` = the pool, `token_use=access`, `client_id` = our app client, and `exp`. `username` becomes the user and must match `assigned_adjuster`. `cognito:groups` filtered to adjuster / claims_manager / siu become the roles. The console signs in through the Cognito hosted login (auth code + PKCE, public client) and keeps the token in `sessionStorage`. The user pool is built with CDK in us-east-1. MFA is off for the synthetic pilot users. Their passwords are random, generated into Secrets Manager by the stack and set in Cognito by a small Lambda during deploy. The lab role cannot call `AdminSetUserPassword`, and this way nobody chooses, types or shares a password. Dev HS256 tokens stay for CI, evals and local runs (`CLAIMSENSE_AUTH=dev`), and `/dev/token` exists only in dev mode.
- **Why:** Access tokens are meant to authorise API calls, and ID tokens are meant to tell the client who signed in. An ID token has `aud` but no `token_use=access`, so accepting it would let any token the pool issued for any app reach our data. Pinning RS256 blocks the "alg none" and "HS256 signed with the public key" attacks. A single verifier means the API, the boundary and the mocks can't drift apart on what they accept.
- **Alternatives considered:** ID tokens (rejected for the reason above). ALB-level Cognito auth only (rejected: the boundary must re-verify on its own, because it is the policy enforcement point). Refresh tokens or an httpOnly cookie session (deferred: a backend-for-frontend is more work than a pilot console needs; `sessionStorage` is cleared when the tab closes).
- **Owner:** FDE team, with the CISO consulted
- **Revisit when:** Before production, turn MFA on, set the token lifetime and refresh policy, and decide whether the console moves to a cookie session. Revisit also if the client wants federation (SAML/OIDC) with its own identity provider.

## 2026-12-21 - One audit trail, owned by the boundary service
- **Decision:** With the boundary running as its own service, it holds the only audit sink. The claimsense container keeps no audit sink. It sends its own `assess_claim` rows to the boundary (`POST /v1/audit`), which accepts only that action and takes user, roles and request ID from the verified token and header, never from the request body. Every data-access row (reads, writes, refusals) is written by the boundary's own methods.
- **Why:** An auditor reconstructs a request from one place, in time order, with one request ID across every row. That maps directly onto one DynamoDB table with an append-only IAM policy. The claimsense container runs model code that reads untrusted documents, so it must not be able to write, edit or hide data-access rows.
- **Alternatives considered:** Each container keeps its own sink and `/dev/audit` merges them (rejected: two trails to protect, two tables in AWS, and a request that spans both can't be read in order without a merge step). Claimsense writes every row (rejected: the component that holds the data must be the one that records access to it).
- **Owner:** FDE team, with the CISO consulted
- **Revisit when:** The client wants audit in its own SIEM. The boundary then forwards the same rows there.

## 2026-12-03 - Integration topology: point-to-point via the boundary for the pilot, iPaaS for production
- **Decision:** The pilot calls the three client systems point-to-point, only through the data access boundary. The production target is the client's iPaaS. The boundary stays in front of the iPaaS for entitlement and audit, and its adapters are repointed.
- **Why:** Three systems with request/reply calls in five weeks don't justify a hub. Production adds more systems and needs the central governance and monitoring an iPaaS provides.
- **Alternatives considered:** Event mesh (rejected, also for production: the workload is request/reply with one consumer, so a pub/sub backbone adds operational cost without benefit). Agents calling systems directly (rejected: no single point for entitlement and audit).
- **Owner:** FDE team, with the client's integration/enterprise architecture lead consulted
- **Revisit when:** More than ~4 systems join, or many consumers need claim events in real time

## 2026-12-03 - Stack: OpenAI Agents SDK on AWS ECS Fargate, with a separate data access boundary service
- **Decision:** Agents run on the OpenAI Agents SDK with strict typed outputs, inside a Python container on ECS Fargate. A second container, the data access boundary, is the only path to the three client systems and holds entitlement and audit. Cognito issues user JWTs. SDK trace export to OpenAI is disabled; spans go to CloudWatch.
- **Why:** It's the cohort's technology standard (AWS + OpenAI). Containers run unchanged locally, in CI and in AWS. Putting access control in its own service means no agent code path can reach data without passing it.
- **Alternatives considered:** Lambda (rejected: up to 120 s per run and a different runtime from local). Access checks inside the API only (rejected: one missed route leaks data). Azure or Google stacks (scored lower on platform fit; see architecture.md).
- **Owner:** FDE team, with the CISO consulted
- **Revisit when:** The client mandates that model traffic stays inside its VPC

## 2026-12-03 - Code checks every model output before it leaves the API; failures fall back to a labelled ROUTE
- **Decision:** An output guard verifies that every cited clause ID was actually retrieved, every cited document is OCR-completed and entitled, every figure equals the dossier, and the outcome respects DENY > FLAG > ROUTE > APPROVE. On any failure or timeout the response is ROUTE with `verdict_source = deterministic_fallback`.
- **Why:** Citations must be grounded, and the brief requires model verdicts to be distinguishable from fallback output.
- **Alternatives considered:** Trust the model's citations (rejected: a fabricated citation is the failure an auditor catches). Retry the model until valid (rejected: unbounded latency).
- **Owner:** FDE team
- **Revisit when:** Fallback rate exceeds 5% on the 150-case run

## 2026-12-03 - Clause retrieval is in-process BM25, not a managed vector store
- **Decision:** The clause corpus (`clauses.jsonl`, versioned in S3) is indexed with BM25 inside the API container. The search tool returns clause IDs + text and records every retrieved ID.
- **Why:** About 30 clauses. BM25 is deterministic and auditable, needs no extra subprocessor, and starts with the container.
- **Alternatives considered:** OpenAI vector store or OpenSearch (rejected for the pilot: another subprocessor and more moving parts for a tiny corpus).
- **Owner:** FDE team
- **Revisit when:** Corpus exceeds ~500 clauses, or retrieval misses the correct clause on > 5% of coverage cases

## 2026-12-03 - Pricing: fixed floor + per-criterion outcome bonus
- **Decision:** $123,500 fixed floor (expected cost at a 20% margin) plus $6,250 per acceptance criterion met at the week-5 readout (max $25,000), void if any guardrail fails. Cloud and model usage at cost, capped at $2,500. Worked in `pricing/pricing_model.py`.
- **Why:** Discovery was strong enough to fix scope. The client gets a ceiling, and the bonus is counted by the CI eval gate on a frozen set, so nobody argues about who counts.
- **Alternatives considered:** T&M with cap ($133k expected; rejected: scope is no longer fuzzy). Pure fixed ($141k; rejected: no alignment story). Pure outcome (rejected: a 10% floor doesn't survive a controls-review slip).
- **Owner:** FDE lead, approved by the Head of Claims
- **Revisit when:** Scope changes through change control

## 2026-12-03 - OPEN: linked-claim summaries across adjusters
- **Decision (proposed):** Same-VIN claims are exposed to the assigned adjuster as a minimal `LinkedClaimSummary` (ID, date, type, estimate, ACV), with no narrative, documents or claimant details. Free-form questions about other claims stay refused.
- **Why:** CLM-2024-2092 (alice) is only suspicious next to CLM-2024-3187 (eve). Without the link, the fraud case the score threshold misses can't be caught. With an unrestricted link, eval case 19 (cross-record leakage) fails.
- **Alternatives considered:** Hide linked claims entirely (loses the strongest fraud signal). Show them only to SIU, with a code-generated flag for the adjuster (the fallback if this is declined).
- **Owner:** FDE team; **needs CISO and Compliance sign-off**
- **Revisit when:** The CISO responds

## 2026-11-17 - Pending-OCR documents are treated as missing evidence
- **Decision:** A document whose `ocr_status` isn't *Completed* can't be cited. If the outcome depends on it, the recommendation is ROUTE with a "document unreadable" reason.
- **Why:** 10 of 74 documents (8 of 20 claims) are *Pending*. Citing evidence the system can't read is a fabricated citation, the exact failure an auditor would catch.
- **Alternatives considered:** OCR on the fly inside the pipeline (rejected for M1: adds latency and a new failure mode before the core loop works; revisit in M3). Ignore pending docs silently (rejected: hides an evidence gap from the adjuster).
- **Owner:** FDE team
- **Revisit when:** The document store exposes OCR text, or the M3 latency budget has headroom

## 2026-11-17 - Fraud score is an input to judgment, never the trigger
- **Decision:** `fraud_risk_score` is passed to the assessment agent as one cited signal. FLAG requires ≥ 2 independent pieces of evidence (narrative vs document contradictions, linked claims on the same VIN, missing police report on theft).
- **Why:** The threshold misses CLM-2024-2092 (score 0.08) and can't link CLM-2024-1873 to CLM-2024-2968. The brief names threshold-driven referral as the problem to solve.
- **Alternatives considered:** Keep the 0.5 threshold and add the model on top (rejected: a verdict the rule table could produce doesn't count as a model decision). Retrain the score (rejected: out of scope, no data).
- **Owner:** FDE team, with the SIU lead consulted
- **Revisit when:** SIU precision on FLAGs falls below 75%

## 2026-11-17 - Four outcomes with a fixed precedence: DENY > FLAG > ROUTE > APPROVE
- **Decision:** `DENY` = not covered (outside the term, peril not covered, excluded by clause). `FLAG` = credible fraud indicators, referred to SIU. `ROUTE` = covered and not suspicious, but needs a specialist: total loss (repair ≥ 75% of ACV, client's current rule), injury, or a decisive evidence gap. `APPROVE` = covered, consistent, complete. Where several apply, the highest wins, and the others are listed as secondary reasons.
- **Why:** The brief says "approve, flag, route, or deny" without defining them. Without fixed definitions, decision accuracy can't be measured or disputed.
- **Alternatives considered:** Multi-label output (rejected: adjusters act on one next step; secondary reasons cover the rest). Let the model pick freely (rejected: unmeasurable).
- **Owner:** FDE team; definitions signed off by the Claims Manager
- **Revisit when:** The Reviewer overrides > 10% of outcomes for the same reason

## 2026-11-17 - Deterministic spine builds a fixed dossier before any agent runs
- **Decision:** Code computes and freezes: entitlement, policy-in-term (from dates, **ignoring `policy_status`**), peril → coverage match, deductible, repair/ACV ratio, net amount, linked claims on the same VIN/policy, and the document inventory with OCR status. Agents receive the dossier read-only and may not recompute any figure.
- **Why:** CLM-2024-2822 shows that a stale status field produces a payment on a lapsed policy. Dates and money must be exact and unit-testable. The brief forbids delegating them to a model.
- **Alternatives considered:** Give the model raw records and ask it to check dates (rejected: non-deterministic and untestable). Tool calls that the model chooses when to invoke (rejected: the model could skip the check).
- **Owner:** FDE team
- **Revisit when:** Never for money and access. Dossier fields reviewed at M2.

## 2026-11-17 - Access control in code, ahead of the pipeline, keyed on `assigned_adjuster`
- **Decision:** Every route requires a valid token. Entitlement (`user == assigned_adjuster`, or role in {claims_manager, siu}) is checked in code before any data fetch or agent call. A refusal returns no claim fields and writes an audit record (user, action, resource, decision).
- **Why:** Access expressed as a prompt is graded *Weak* and is bypassable by injection. Auditing refusals is an acceptance criterion.
- **Alternatives considered:** Filter at the agent prompt (rejected). Row-level security in the source systems (rejected: we don't own them).
- **Owner:** FDE team, with the CISO consulted
- **Revisit when:** The client supplies a real IdP and group model

## 2026-11-17 - Week 1 is discovery only, with no build until success criteria are signed
- **Decision:** Week 1 produces the charter, RACI, criteria, and 20 eval cases. No agent code.
- **Why:** The outcomes and labels aren't agreed yet. Building first means tuning toward an undefined target.
- **Alternatives considered:** A quick prototype to show momentum (rejected: momentum toward an unmeasured goal is risk we pay for in week 5).
- **Owner:** FDE team
- **Revisit when:** The Approver signs the charter
