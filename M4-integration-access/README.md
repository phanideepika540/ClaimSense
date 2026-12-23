# M4: Integration and access control

**Exit gate** (CHARTER.md section 8, week 4): *Two-user test recorded; every call audited.* **Met on AWS**, 2026-12-23.

| Gate evidence | Where it ran | Result |
|---|---|---|
| [two-user-test-20261223T214240Z.md](evidence/two-user-test-20261223T214240Z.md) | AWS: CloudFront → private ALB → Fargate, the **CI-gated image** `claimsense:29cc2b9…`, Cognito sign-in, audit read back from DynamoDB with consistent reads | PASS 11/11 |
| [two-user-test-20261223T192014Z.md](evidence/two-user-test-20261223T192014Z.md) | AWS, first deploy (image built by `cdk deploy`) | PASS 11/11 |
| [two-user-test-20261223T125517Z.md](evidence/two-user-test-20261223T125517Z.md) | local compose, real Cognito access tokens | PASS 11/11 |
| [two-user-test-20261222T175215Z.md](evidence/two-user-test-20261222T175215Z.md), [20261216T223047Z](evidence/two-user-test-20261216T223047Z.md) | local compose, dev tokens (before Cognito) | PASS 11/11 |

Each run has a `.json` transcript next to it. The test (`scripts/two_user_test.py`) sends every request with a known `X-Request-Id`, then reads the audit rows back under that ID and checks them.

## What the two-user test proves
Claim CLM-2024-1873 is assigned to **carol**; **alice** is another adjuster.

- **carol** can list her claims, open the claim, assess it, and confirm the recommendation. Every read is audited as granted.
- **alice** can't see the claim:
  - It isn't in her worklist.
  - `?all=true` is refused.
  - Opening the claim, its dossier, assessing it, or confirming carol's recommendation all return **403 with no claim fields**. Each refusal is audited as **denied**.
  - For the assess attempt, the test also checks that **no agent ran** and no data was read.
- **No token at all** gets 401 before reaching the boundary. It has no audit row, because there is no identity to record (open question below).

## What was built

### 1. The boundary as its own service, reachable only through ClaimSense
- `python -m claimsense.boundary_service` runs on port 8200.
- It re-verifies the token on every route and is the only service holding the client-system URLs and the audit table.
- It refuses before it fetches. On a refusal the pipeline stops, so no agent runs.
- Compose uses two networks (`app`, `data`), so claimsense cannot reach the client systems. On AWS, security groups do the same: the ALB → claimsense → boundary → client systems, each admitting only the hop before it.
- Decisions: DECISIONS.md 2026-12-03 and 2026-12-21.

### 2. A token on every route
- One verifier, `access/tokens.py`, used by the API, the boundary and the mocks. It accepts **Cognito access tokens** only: RS256, issuer, `token_use`, `client_id`. `username` is the user and Cognito groups are the roles.
- One middleware covers every route. `tests/test_auth_every_route.py` walks every API and mock route and expects 401 without a token.
- Dev tokens and `/dev/*` exist only when `CLAIMSENSE_AUTH=dev` (CI and local work); they are off on AWS.
- Decision: DECISIONS.md 2026-12-22.

### 3. Every call audited
- The boundary writes one row per call to DynamoDB: user, action, resource, decision, reason and request ID.
- The app's own `assess_claim` rows go through the boundary too, so there is one trail.
- Every put is conditional, so it never overwrites. The boundary's role may only `PutItem` and `Query`.
- If a row can't be written, the call fails: **no audit, no data**.
- The table keeps point-in-time recovery, is retained when the stack is destroyed, and has a `by_claim` index.
- Tests: `tests/test_dynamo_audit.py`.

### 4. Sign-in (Cognito, stack `ClaimSenseAuth`)
- User pool with 3 groups (adjuster, claims_manager, siu) and 7 synthetic users.
- Hosted login with PKCE. Two app clients: localhost, and the CloudFront URL.
- Passwords are generated into Secrets Manager and set by a narrowly-permissioned Lambda at deploy time, because the lab role can't set Cognito passwords. Passwords are never in the repo or the chat.

### 5. AWS deployment as code (stack `ClaimSenseApp`)
- CloudFront (HTTPS) reaches an **internal** ALB through a VPC origin. Behind it run three Fargate services from one image.
- Cloud Map names, no NAT gateway, and no security group admits the internet.
- The OpenAI key comes from Secrets Manager. The model is capped at 50 s, under CloudFront's 60 s.
- Decision and alternatives: DECISIONS.md 2026-12-23 "AWS pilot layout".

### 6. CI → ECR behind the eval gate (stack `ClaimSenseCi`, workflow `eval-gate.yml`)
This also closes M3's "eval gate blocks a failing build" end to end.
- Job `gate` runs on every push. Job `push-image` runs only on `main` and only after `gate` passes.
- GitHub signs in with OIDC, so there are no AWS keys in GitHub. The role trusts only this repository's `main` branch, identified by owner and repository ID, and may only push to repo `claimsense`.
- Tags are immutable, and images are scanned on push.
- The app runs a gated image with `cdk deploy ClaimSenseApp -c image_tag=<sha>`. Its `ImageSource` output shows whether the running image is gated.

### 7. Dashboard and alarms (CloudWatch)
- Each assessment emits one EMF metric line: latency, fallback flag, request ID.
- Dashboard `ClaimSense`.
- Four alarms to SNS `claimsense-alarms`: assessment p95 > 45 s, 5xx > 2%, guard fallbacks > 5% an hour, no healthy app.
- This is the base for M5's drift drill. Thresholds: DECISIONS.md 2026-12-23 "Alarm thresholds".

### Also in M4: the adjuster console
The claimsense service serves the console itself: worklist, open claim by ID, claim detail, assess, confirm or override. Decision rules:
- **R9:** only the assigned adjuster or a claims_manager may decide.
- **R10:** only the latest recommendation can be decided, and only once.
- **R11:** an override needs a reason of at least 20 characters.
- **R12:** the decision is its own record in the claims system.

## Tests
- **App suite:** 609 tests, hermetic: dev auth, mock brain, no AWS.
- **Infra suite:** 44 tests on the synthesized templates. They test the security promises, not just that the stacks synthesize:
  - who may talk to whom, and that nothing admits 0.0.0.0/0
  - append-only audit
  - only the boundary holds the client URLs
  - CloudFront is HTTPS-only, uncached, and forwards `Authorization`
  - the CI role is limited to `main` and push-only
  - the alarms read what the app writes
- **CI:** the eval gate passes 20/20 with the mock brain.

## How it differs from the M2 design
[architecture-v2.md](../M2-design/architecture/architecture-v2.md) has the as-built diagram, data flows 1–16, and a "Changes from v1" table. The main changes:
- The console is served by the app, not a separate S3 site.
- CloudFront reaches a private ALB; the v1 design did not draw the network.
- Adjuster decisions are written to the claims system through the boundary, not to a second DynamoDB table.
- Model runs are capped at 50 s, so the p95 alarm sits at 45 s instead of 120 s.

## Known limits and open items
| Item | Status |
|---|---|
| Unauthenticated (401) requests are not audited | Open question for the CISO: no identity to record; CloudFront/ALB logs could cover it |
| Linked-claim summaries (same VIN, not assigned to the user) | Allowed by default (`LINKED_SUMMARY_ALLOWED`); needs the Approver's sign-off |
| Mock client systems keep recommendations and decisions on the task's disk | Lost on restart; fine for the pilot, replaced by the real systems |
| MFA off, tasks in public subnets without NAT, no WAF, HTTP between CloudFront and ALB inside AWS | Pilot choices with synthetic data; production list in DECISIONS.md 2026-12-23 "Revisit when" |
| Deploy of a gated image is a manual `cdk deploy -c image_tag=<sha>` | CI could deploy with its own role; not needed for the pilot |
| OpenAI-brain quality (v1 set: 74% accuracy, 16% fallback) | Prompt round 3 paused; measured again in M5's 150-case run |
| Lab account | Deploys run from CloudShell (portal sign-in only). `cdk destroy ClaimSenseApp` between sessions; the audit table is kept |

## Reproduce
[BUILD.md](../BUILD.md):
- "Run it with one command (Docker)" covers local.
- "Run it on AWS" covers the deploy, the two-user test against AWS, CI → ECR, and the dashboard and alarms.
