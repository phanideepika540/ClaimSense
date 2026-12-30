# ClaimSense: observation document

> The facts come from the repo, the eval reports and DECISIONS.md. The *Learnings* are mine (the FDE's). Learnings in sections 9, 10 and 12 were drafted with Claude from my notes; review before submitting.

## 1. The project in one paragraph
ClaimSense is a claims co-pilot for auto-insurance adjusters, built over five weeks:
- For each claim it drafts **APPROVE, ROUTE, DENY or FLAG**, with cited policy clauses and documents.
- An adjuster confirms or overrides every recommendation.
- Code computes everything that must be exact: policy term from dates, coverage, deductible, repair/ACV ratio, linked claims, red flags and decisive evidence gaps.
- Four model agents (coverage, fraud, severity, decision) judge the rest.
- An output guard checks every answer and falls back to a labelled ROUTE when the model breaks a rule.
- It is deployed on AWS: CloudFront, a private ALB, Fargate, Cognito, and a DynamoDB audit trail, with a GitHub Actions eval gate in front of the image registry.

## 2. What I learnt, in short
1. **An AI product is mostly deterministic code.** The model is one part, surrounded by code that computes facts, checks answers and controls access.
2. **Delivering in stages, M1 to M5:** each week had a deliverable and an exit gate, from discovery through design, agents and integration to evaluation and handover.
3. **Evals and the golden set:** a labelled, versioned set of cases is how you know whether the system is good, and how CI decides whether a build may ship.
4. **Observability:** metrics, alarms, dashboards, a `request_id` trace and an incident drill, so that a problem is seen and traced, not guessed.
5. **Pricing an engagement:** turning effort, risk and outcomes into a fixed floor plus an outcome bonus.
6. **AWS cloud infrastructure:** I knew AWS before, but this project used many more services together, all as code with CDK, deployed from CloudShell.
7. **DevOps with GitHub Actions:** tests, eval gates and image pushes on every commit, with AWS access through OIDC and no stored keys.
8. **Docker:** one image, several containers, compose networks that enforce the architecture.
9. **A lot of Python:** typed models, async pipelines, an API, tests, and infrastructure code.

## 3. Discovery, scoping and pricing (M1–M2)
**Observed:**
- The client's existing rules approved claims outside the policy term (2822: 3 days after expiry, status still "Active"; 2530: 395 days) and missed fraud (2092).
- 10 of 74 documents (14%) were OCR-pending, and linked same-VIN claims were invisible to adjusters.
- M1 produced the charter, stakeholders (RACI), success criteria and 20 eval cases. M2 produced the SoW, architecture, risk register, data contracts and the pricing model.
- **Pricing** (`M2-design/pricing/pricing_model.py`, DECISIONS.md 2026-12-03): a **$123,500 fixed floor** (expected cost at a 20% margin), plus **$6,250 per acceptance criterion met** at the week-5 readout (up to $25,000), void if any guardrail fails. Cloud and model usage are charged at cost, capped at $2,500. Three alternatives were compared and rejected: time-and-materials with a cap, pure fixed price, and pure outcome-based.

**Learnings:**
- **Stage-wise deliverables keep an engagement honest.** Each milestone had an exit gate someone could check: signed criteria in M1, the architecture boundary in M2, all 4 outcomes and a blocking CI gate in M3, a recorded two-user test in M4, and the 150-case readout and drill in M5. Nothing was "done" because it felt done.
- **Writing success criteria and eval cases before building** turned "is it good?" into a number, and it later decided the pricing bonus, so nobody argues about who counts.
- **Pricing taught me to put numbers on risk:** expected cost, margin, and which outcomes the client actually pays for. Tying the bonus to the same CI eval gate made commercial terms and engineering quality the same conversation.

## 4. Deterministic code vs the model (M3)
**Observed:**
- The "deterministic spine" (a frozen dossier computed by code before any agent runs) removed a whole class of errors. In the first 150-case live run, nothing was approved out of term or uncovered, and the term-boundary, peril/coverage, total-loss and injury families passed 48/48.
- The model's errors were in judgment calls whose answers the labelling rules already fixed, such as whether a missing police report is decisive. Round 3 moved those into code (`decisive_gaps`), and the guard now enforces them.
- The guard (G1–G7) checks every model answer in code. Every clause must have been retrieved, every document must be readable, every figure must equal the dossier, and the outcome must respect the fixed precedence. Any failure becomes a labelled ROUTE.

**Learnings:**
- **Deterministic code does the parts that must be exact** (dates, money, coverage, access) and **the model does the judgment** (does the story hold together, does the clause wording cover this loss).
- When a model keeps getting a rule wrong, the fix is usually to **move that rule into code**, not to write a longer prompt.
- A mock brain that implements the rules gave me a second, deterministic "model" to test the pipeline against. It makes CI free and repeatable.

## 5. Evals and the golden set
**Observed:**
- **v1** (20 cases) gates CI from M3. **v2** (150 cases: 52 adversarial, 42 edge, 56 standard; 21% held out) is the acceptance set.
- Both sets are generated by `build_golden_set.py`, never edited by hand, and labelled `proposed` until the Claims Manager confirms them.
- First live v2 run: 76% accuracy against a 90% target, 70% held-out, 6 guardrail failures. It **failed the gate on every criterion**, even though v1 had looked close.
- The failures were traced through the agents' recorded findings to three causes:
  - over-routing on minor gaps (20 of 35 wrong outcomes)
  - injected text counted as fraud evidence
  - suspected fraud drafted as DENY

  Round 3 fixed all three.
- **Final readout (2026-12-30, Claude: Sonnet and Haiku through the Claude Code CLI):**
  - The OpenAI project was blocked by its spend limit, so the gate ran on Claude with the same prompts, schemas and guard.
  - The first run reached 92% accuracy but only 54% fraud recall, because round 3 had made "never reported to police" read as a gap instead of a red flag.
  - After one more fix, the **strict gate passed**: **100%** decision accuracy, held-out accuracy and fraud recall/precision, 0 guardrail failures, 0 fallbacks, p95 27 s.
  - The 20 cases not "fully passed" fail only a non-gating clause-family quality check.
- The gate prints one screen: pass counts per group, failing cases, pass rate, and `exit 0 -> deploy allowed` or `exit 1 -> no merge, no deploy`. A simulated regression shows it blocking.

**Learnings:**
- **The golden set is the contract.** It encodes the client's rules as labelled cases, including the attacks (prompt injection, leakage, forced decisions, fake citations), so "good enough" is a number agreed upfront.
- **20 cases can hide what 150 reveal.** The bigger set, with held-out cases the prompts were never tuned on, showed weaknesses the small set didn't.
- **Every failure must be diagnosable.** Recording each agent's output per case made it possible to find causes, not just symptoms.
- **Never edit the labels to pass:** change the generator and the rule, and confirm with the client.
- **Fixing one failure can cause another.** Round 3's fix for over-routing made the model stop counting "no police report" as fraud. Only re-running all 150 cases showed it. The gate is what made the regression visible within minutes.
- **The gate measures the system, not one vendor's model.** Because prompts, code facts and the guard are model-independent, switching from OpenAI to Claude for the readout took one small adapter, not a rewrite.

## 6. Observability and the incident drill
**Observed:**
- Each assessment emits one Embedded Metric Format line to CloudWatch: latency, outcome, verdict source and `request_id`.
- A CloudWatch dashboard shows latency, fallbacks, 5xx, healthy targets, CPU and memory. **Four alarms** go to SNS: p95 > 45 s, 5xx > 2%, guard fallbacks > 5% per hour, and no healthy task.
- One `request_id` links the browser, the metric line, the guard result and every audit row in DynamoDB.
- **The incident drill** (`evals/incident_drill.py`) replays 300 requests and injects drift at request 200. Every 5 requests it prints the rolling pass rate against a 95% SLO, guard blocks and p95. It prints the first offending trace as the runbook's entry point.
  - Injection and model drift were detected after 5 requests.
  - **A bad config deploy produced zero guard blocks.** No production alarm would fire; only the labelled replay caught it, after 25 requests.

**Learnings:**
- **Observability for an AI system has two layers:**
  - **operational signals** (latency, errors, fallbacks), which you can watch live
  - **correctness**, which needs labelled replays or adjuster overrides

  An alarm going quiet doesn't mean the answers are right.
- **A trace id everywhere is what makes an incident solvable.** From an alarm to one `request_id`, then to its audit rows and its guard violations, in minutes.
- **Practising the failure (the drill) is how you find the gaps in your monitoring** before production does.

## 7. AWS cloud infrastructure
**Observed:** three CDK stacks in Python, deployed from **CloudShell** because the lab account had portal sign-in only:

| Stack | Services |
|---|---|
| `ClaimSenseAuth` | **Cognito** user pool (3 groups, 7 users, hosted login with PKCE); **Secrets Manager** for generated passwords; a small **Lambda** to set them |
| `ClaimSenseApp` | **CloudFront** (HTTPS) → **VPC origin** → internal **ALB** → **ECS Fargate** (3 services from one image) with **Cloud Map** names; **security groups** in place of compose networks, no NAT; **DynamoDB** audit table (conditional writes, point-in-time recovery, `by_claim` index); **Secrets Manager** for the model key; **CloudWatch** logs, EMF metrics, dashboard and alarms; **SNS** for alarms; **IAM** roles per service (the boundary may only `PutItem` and `Query`) |
| `ClaimSenseCi` | **ECR** repository with immutable tags; an **IAM OIDC** role trusted only by this GitHub repository |

**Learnings:**
- I knew AWS before. **Using many services together, as code, was new.** Wiring CloudFront to a private ALB, Fargate services finding each other through Cloud Map, and security groups standing in for network isolation taught me how the pieces depend on each other.
- **Infrastructure as code (CDK)** made the environment reproducible. `cdk destroy` between sessions kept costs low, and `cdk deploy -c image_tag=<sha>` makes a rollback one command.
- **CloudShell** was a practical answer to a restricted lab account: a ready AWS CLI and credentials in the browser, no local keys.
- **Least privilege is concrete:** one role per service, scoped to exactly what it needs, and CI reaching AWS through OIDC instead of stored access keys.

## 8. DevOps, Docker and Python
**Observed:**
- **GitHub Actions** (`eval-gate.yml`) runs on every push:
  1. unit tests
  2. the v1 eval gate
  3. the v2 strict regression
  4. an eval over HTTP against the mock client systems
  5. upload of the eval reports

  Only if all pass, a second job signs in to AWS through OIDC and **pushes the image to ECR, tagged with the commit SHA**.
- **Docker:** one image runs three processes (the console and API, the boundary, the mock client systems). **docker compose** uses two networks, so the console can reach only the boundary, and only the boundary can reach the client systems. Health checks order startup, and `.runtime/` is mounted so audit rows stay visible on the host.
- **Python** throughout:
  - **Pydantic** for typed, frozen contracts and the agents' strict outputs
  - **asyncio** for running agents in parallel with timeouts
  - **FastAPI / uvicorn** for the API and services
  - **PyJWT** for token checks, **boto3** for DynamoDB
  - **pytest** (623 tests)
  - the eval runner, the drill and the CDK stacks, all in Python

**Learnings:**
- **CI is where quality is enforced, not hoped for.** The eval gate in GitHub Actions blocks a bad build before it can become an image, so "deploy only gated images" is automatic.
- **Compose networks can enforce an architecture decision**: the boundary really is the only path to the data, not just on the diagram.
- **Typed models (Pydantic) and many small tests** made it safe to change prompts, guard rules and the dossier quickly in the last week.

## 9. Safety, guardrails and data privacy
**Observed:**
- **Prompt injection:**
  - The model never followed an injected instruction.
  - But counting the injection as a fraud signal still changed the outcome. The fix was in code (G6) as well as in the prompt.
  - Injected excerpts are now neutralised in `<code_findings>` instead of reaching the model raw.
- **Access:** entitlement is checked in code before any read, and every call is audited ("no audit, no data"). The two-user test passed 11/11, on AWS too.
- **Model provider:** records were always stored in AWS, but each assessment sent the dossier to the OpenAI API. On Bedrock the model runs in AWS-owned accounts and the provider has no access. The Agents SDK stored responses by default; fixed with `store=False`. Recorded as an OPEN decision for the CISO (DECISIONS.md 2026-12-29).

**Learnings:**
- **"The model didn't obey the attack" is not enough.** The injection must not move the outcome in any way, and that has to be enforced in code, not trusted to the prompt.
- **Storage and processing are different questions.** The data was "in AWS", yet every assessment sent it to an outside model provider. Ask every provider where data goes *during inference*, who can see it, and how long it's kept.
- **Read the SDK defaults.** The SDK was quietly asking OpenAI to store every response. One flag (`store=False`) fixed it, but only because someone looked.

## 10. Platform reliability
**Observed:**
- **Safe failure:** every error, timeout or rule break becomes a labelled ROUTE, so a human always gets the claim.
- **Latency:** the model is capped at 50 s because CloudFront waits at most 60 s, and the p95 alarm sits at 45 s.
- **Releases:** only gated, immutable image tags are deployed.
- **An outage we hit:** on 2026-12-27 the OpenAI project reached its spend limit. Every assessment fell back (100%, ~2 s each), which looked like a quality collapse until the violations read `G0 RateLimitError`. Runbook 4.1 now covers it.

**Learnings:**
- **For AI decisions, the reliability strategy is "fail safe to a human".** A labelled ROUTE on every error means an outage lowers usefulness, not safety.
- **A budget limit is a production dependency.** The spend-limit outage looked exactly like a model-quality collapse until the guard's violation reasons were read. Error reasons must be visible on the dashboard, not only in logs.
- **Have a second route to a model.** The evaluation could continue only because the pipeline was model-independent and another model (Claude) was available. In production that means a fallback provider or Bedrock.

## 11. Handover
**Delivered:**
- the codebase at tag `v1.0-final`
- [BUILD.md](../BUILD.md)
- [runbook.md](runbook.md)
- [DECISIONS.md](../DECISIONS.md): 21 recorded decisions with revisit triggers
- the eval sets and gate, the incident drill, the AWS stacks as code
- the [demo](demo-script.md)

**Open for the client:**
- the CISO's provider decision
- the labels to confirm with the Claims Manager ($5k material line, hit-and-run peril, loss on the expiry date)
- the SIU counting rule
- MFA, WAF, NAT and a VPC endpoint for production
- the adjuster confirmation session (criterion 3)

## 12. If I did it again
**Do differently:**
1. **Run the full 150-case set on the live model from week 3,** not only the 20-case set. It revealed problems the small set hid.
2. **Set a spend-limit alert and a second model provider before the readout week,** so a budget limit can't block the deliverable.
3. **Confirm the open labelling rules with the Claims Manager earlier** ($5k material line, hit-and-run, loss on the expiry date), since each answer can flip labels.

**Keep:**
1. **The deterministic spine and the output guard:** code for facts, the model for judgment, code checking the model.
2. **The eval gate in CI in front of the image registry,** so only measured builds can ship.
3. **DECISIONS.md with revisit triggers,** which made every choice explainable at handover.
