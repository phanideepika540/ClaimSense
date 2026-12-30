# ClaimSense: code (M3 build)

## Run it with one command (Docker)
```powershell
docker compose up --build -d      # client-systems :8101-8103, boundary :8200, claimsense (API/page) :8000
docker compose ps                 # all three 'healthy'
docker compose logs -f claimsense # follow the API (or: boundary, client-systems)
docker compose down               # stop everything
```
Three containers, one image (the command picks which process):

| Service | Runs | Can reach |
|---|---|---|
| `claimsense` | adjuster console, API, pipeline, agents, guard (`python -m claimsense.api`) | `boundary` only (network `app`) |
| `boundary` | data access boundary: re-verifies the JWT, entitlement, the one audit trail (`python -m claimsense.boundary_service`) | `client-systems` (network `data`) |
| `client-systems` | the three mock client systems (`python -m mock_systems`) | nothing |

`claimsense` has `CLAIMSENSE_BOUNDARY_URL=http://boundary:8200` and no client-system URLs. It isn't on the `data`
network, so the boundary is the only path to client data (DECISIONS.md 2026-12-03; audit ownership 2026-12-21).
Brain and `OPENAI_API_KEY` come from `.env` at run time, given to `claimsense` only (never baked into the image;
see `.dockerignore`). `.runtime/` is mounted, so audit (`.runtime/audit.jsonl`, written by the boundary) and
recommendations stay visible on the host.

Without `CLAIMSENSE_BOUNDARY_URL` (CLI, pytest, evals, CI) the same `DataAccessBoundary` class runs in-process.

## Run it without Docker
```powershell
python -m venv .venv; .\.venv\Scripts\pip install -r requirements.txt
copy .env.example .env            # set OPENAI_API_KEY and CLAIMSENSE_BRAIN=openai for live runs
$env:PYTHONPATH="src"
.\.venv\Scripts\python -m claimsense assess --user carol --claim CLM-2024-1873
.\.venv\Scripts\python -m claimsense assess --user alice --claim CLM-2024-1873        # 403, audited
.\.venv\Scripts\python -m claimsense dossier --user alice --claim CLM-2024-2092       # code only, no model
.\.venv\Scripts\python -m pytest                                                     # unit tests
.\.venv\Scripts\python evals\run_eval.py --set v1                                    # CI gate (mock)
.\.venv\Scripts\python evals\run_eval.py --set v2 --brain openai --strict            # live readout
.\.venv\Scripts\python evals\run_eval.py --set v2 --brain claude-code --strict       # readout on Claude via the claude CLI (evaluation only; DECISIONS.md 2026-12-30)
```

### Through the three mock client systems (HTTP)
```powershell
.\.venv\Scripts\python -m mock_systems                 # claims :8101, policy :8102, documents :8103 (leave running)
# second terminal; or set CLAIMSENSE_BACKEND=http in .env
$env:PYTHONPATH="src"; $env:CLAIMSENSE_BACKEND="http"
.\.venv\Scripts\python -m claimsense assess --user alice --claim CLM-2024-2092
.\.venv\Scripts\python evals\run_eval.py --set v1 --backend http                    # cases needing overrides are skipped
```
OpenAPI docs for each mock: http://127.0.0.1:8101/docs (and 8102, 8103).

### With the boundary as its own service (the compose shape, without Docker)
```powershell
.\.venv\Scripts\python -m mock_systems                                                  # terminal 1
$env:PYTHONPATH="src"; $env:CLAIMSENSE_BACKEND="http"; .\.venv\Scripts\python -m claimsense.boundary_service   # terminal 2, :8200
$env:PYTHONPATH="src"; $env:CLAIMSENSE_BOUNDARY_URL="http://127.0.0.1:8200"; .\.venv\Scripts\python -m claimsense.api   # terminal 3, :8000
```

### ClaimSense API + adjuster console
```powershell
.\.venv\Scripts\python -m claimsense.api            # http://127.0.0.1:8000/  (console)   /docs  (OpenAPI)
```
| Route | Kept in M4? |
|---|---|
| `POST /v1/claims/{id}/assess` `{message?, run_id?}` -> AssessmentResponse (HTTP status = `http_status`) | yes |
| `GET /v1/claims/{id}/dossier` (code only, no model, nothing written) | yes |
| `GET /v1/claims?assigned_to=&all=` worklist with derived status (adjuster: own only; claims_manager / siu: anyone's or all) | yes |
| `GET /v1/claims/{id}` claim, policy, documents, linked claims, recommendation history + decisions, `can_decide` | yes |
| `POST /v1/claims/{id}/recommendations/{rec_id}/decision` `{decision: CONFIRMED\|OVERRIDDEN, final_outcome?, reason?}` (R9-R12) | yes |
| `GET /health`, `GET /` (the adjuster console), `GET /auth/config` (public: which sign-in the console uses) | yes |
| `GET /dev/claims`, `GET /dev/audit?request_id=` | **no**: dev only (`CLAIMSENSE_DEV_ENDPOINTS`) |
| `GET /dev/users`, `POST /dev/token` | **no**: only when dev endpoints are on **and** `CLAIMSENSE_AUTH=dev` |

`/v1` routes need `Authorization: Bearer <JWT>`; the same token is forwarded to the client systems. `X-Request-Id` is echoed (generated if absent).

### Sign-in: dev tokens or Cognito
One verifier (`access/tokens.py`) is used by the API, the boundary service and the mock client systems. Set the mode in `.env`:

| Setting | Meaning |
|---|---|
| `CLAIMSENSE_AUTH` | `dev` (default): HS256 tokens from `/dev/token`, for CI, evals and local runs. `cognito`: only Cognito **access** tokens are accepted |
| `COGNITO_REGION` | default `us-east-1` |
| `COGNITO_USER_POOL_ID`, `COGNITO_CLIENT_ID` | required in cognito mode; every service refuses to start without them |
| `COGNITO_DOMAIN` | hosted login domain, e.g. `https://<prefix>.auth.us-east-1.amazoncognito.com` (the console's sign-in page) |

In cognito mode the console redirects to the hosted login (auth code + PKCE) and keeps the access token in `sessionStorage`. Users map as `username` → user and Cognito groups `adjuster` / `claims_manager` / `siu` → roles. Why access tokens: DECISIONS.md 2026-12-22.

#### Create the user pool (`infra/`, AWS CDK in Python)
Stack `ClaimSenseAuth` (us-east-1): user pool (admin-created users only, MFA off, 12+ character passwords), hosted login domain, public console client (auth code + PKCE, plus password sign-in for the two-user test), groups adjuster / claims_manager / siu, and the 7 users from `infra/pilot_users.json`. No passwords in code or template: each user gets a random password generated into Secrets Manager (`claimsense/pilot-users/<user>`), and a small inline Lambda sets it in Cognito during deploy, so the deployer needs no Cognito admin rights. Template tests: `cd infra; python -m pytest tests -q` (no AWS needed).

In AWS CloudShell (already signed in; check the region is us-east-1):
```bash
git clone https://github.com/phanideepika540/ClaimSense.git && cd ClaimSense/infra
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
# CloudShell already has the cdk CLI (npm install -g fails there: no permission, and isn't needed).
# Its home folder is group/other-writable, so the CDK library's cache refuses to run there: turn the cache off.
export JSII_RUNTIME_PACKAGE_CACHE=disabled
cdk bootstrap                      # once per account + region
cdk deploy ClaimSenseAuth          # prints CognitoUserPoolId, CognitoClientId, CognitoDomain
aws secretsmanager get-secret-value --secret-id claimsense/pilot-users/carol --query SecretString --output text
```
(Or Secrets Manager console → `claimsense/pilot-users/carol` → Retrieve secret value.) After `cdk destroy`, Secrets Manager keeps the names reserved for 7–30 days; to redeploy sooner, run `aws secretsmanager delete-secret --secret-id claimsense/pilot-users/<user> --force-delete-without-recovery` for each user.
Copy the outputs into `.env` (`COGNITO_USER_POOL_ID`, `COGNITO_CLIENT_ID`, `COGNITO_DOMAIN`) and set `CLAIMSENSE_AUTH=cognito`. **Open the console at http://localhost:8000/**, not 127.0.0.1: Cognito allows plain http only for `localhost`, and it is the only return address registered. The AWS console doesn't use this client: `ClaimSenseApp` creates its own, with the CloudFront URL as return address. Remove everything: `cdk destroy --all`.

Two-user test in cognito mode: the app client needs `ALLOW_USER_PASSWORD_AUTH`, and the passwords go in your local `.env` only, never in the repo:
```powershell
# .env: TWO_USER_PASSWORD_CAROL=...   TWO_USER_PASSWORD_ALICE=...
.\.venv\Scripts\python scripts\two_user_test.py
```

## Run it on AWS (stack `ClaimSenseApp`)
```
browser --https--> CloudFront --VPC origin--> internal ALB --> claimsense --> boundary --> client-systems
                                                                              boundary --> DynamoDB audit
```
Three Fargate services from one image, security groups in place of compose's two networks (claimsense admits only the ALB, boundary only claimsense, client-systems only the boundary), no public load balancer, no NAT gateway, append-only DynamoDB audit, Cognito sign-in only, dev endpoints off, brain `mock` by default. Why: DECISIONS.md 2026-12-23. Costs roughly $1–2 a day while running; `cdk destroy ClaimSenseApp` between sessions (the audit table is kept).

In CloudShell (Docker is available there; the first deploy builds the image and takes 10–20 minutes, mostly CloudFront):
```bash
cd ~/ClaimSense && git pull
cd infra && source .venv/bin/activate && pip install -q -r requirements.txt
export JSII_RUNTIME_PACKAGE_CACHE=disabled
cdk deploy --all            # prints ConsoleUrl, AuditTableName, CloudConsoleClientId, OpenAIKeySecret, DashboardUrl
```
That first deploy builds the image itself (`ImageSource`: not gated). Once CI is set up (below), deploy only gated images: `cdk deploy ClaimSenseApp -c image_tag=<commit SHA>`.
Open `ConsoleUrl` and sign in (e.g. as carol). Two-user test against AWS, audit read straight from DynamoDB, passwords from Secrets Manager:
```bash
cd ~/ClaimSense && pip install --user -q requests boto3
python3 scripts/two_user_test.py --base-url <ConsoleUrl> --audit-table <AuditTableName>
```
The evidence is written in CloudShell's copy of the repo (`M4-integration-access/evidence/`): download it with Actions → Download file.

### CI → ECR behind the eval gate (stack `ClaimSenseCi`)
On every push to `main`, GitHub Actions runs the tests and eval gates (job `gate`). **Only if they pass**, job `push-image` builds the image and pushes it to ECR repo `claimsense`, tagged with the commit SHA (tags are immutable). GitHub signs in to AWS with its OIDC token and a role that only `main` of this repository may assume and that may only push to this one repository: no AWS keys in GitHub.

One-time setup:
1. CloudShell: `aws iam list-open-id-connect-providers`. If a `token.actions.githubusercontent.com` provider already exists, add `-c github_oidc_provider_arn=<its ARN>` to the next command (an account can hold only one).
2. CloudShell (in `infra`, venv active, `JSII_RUNTIME_PACKAGE_CACHE=disabled`): `cdk deploy ClaimSenseCi`. It prints `CiRoleArn` and `EcrRepositoryUri`.
3. GitHub → repository → Settings → Secrets and variables → Actions → **Variables** tab: add `AWS_CI_ROLE_ARN` and `ECR_REPOSITORY_URI` with those values. They are not secrets.
4. Push to `main` (or re-run the latest workflow). The run summary shows the pushed image and the deploy command.

Deploy a gated image: `cdk deploy ClaimSenseApp -c image_tag=<commit SHA>`. The `ImageSource` output says which kind is running: `ECR claimsense:<sha> (CI, gated)` or `built during cdk deploy (not gated)`.

Live model on AWS: put the real key in the secret (`aws secretsmanager put-secret-value --secret-id claimsense/openai-api-key --secret-string <key>`, or in the console), then `cdk deploy ClaimSenseApp -c brain=openai`. A model run must finish inside 50 s (CloudFront waits at most 60 s); slower runs come back as the labelled fallback ROUTE.

### Dashboard and alarms (CloudWatch)
Each assessment prints one CloudWatch Embedded Metric Format line (`src/claimsense/metrics.py`, on only when `CLAIMSENSE_METRICS=emf`, which the AWS stack sets for claimsense): latency, a fallback flag, the outcome and the `request_id`, no user names or claim content. CloudWatch turns it into metrics `AssessLatencyMs`, `Assessments`, `GuardFallbacks` in namespace `ClaimSense`.

Dashboard `ClaimSense` (output `DashboardUrl`): alarm status, assessment latency p50/p95 against the 45 s alarm and 50 s cap, assessments and fallbacks with the hourly fallback rate, requests and 5xx, healthy targets, CPU and memory per service, and a Logs Insights table of recent assessments (slowest and fallbacks first, each with its `request_id`; look it up in the audit table for the full trail).

| Alarm | Fires when | Why this threshold |
|---|---|---|
| `claimsense-assess-p95` | p95 assessment latency > 45 s over 5 min | Runs are capped at 50 s; near the cap they become fallbacks. Success criterion p95 ≤ 120 s holds while this is quiet |
| `claimsense-5xx-rate` | 5xx (app + load balancer) > 2% of requests in 2 of 3 five-minute periods, from 20 requests | v1 design threshold |
| `claimsense-fallback-rate` | guard fallbacks > 5% of assessments over 1 hour, from 10 assessments | risk-register.md #2 early warning |
| `claimsense-no-healthy-app` | no healthy claimsense task behind the load balancer for 2 minutes | the console is down |

All four notify SNS topic `claimsense-alarms` (output `AlarmTopicArn`), on alarm and on recovery. To get emails: `cdk deploy ClaimSenseApp -c image_tag=<sha> -c alarm_email=<address>`, then confirm the subscription email. Why these thresholds: DECISIONS.md 2026-12-23 "Alarm thresholds".

## Mock client systems (`mock_systems/`)
| System | Port | Endpoints | Behaves like a source system |
|---|---|---|---|
| Claims management | 8101 | `GET /claims/{id}`, `GET /claims?vehicle_vin=&view=summary`, `GET /claims?assigned_adjuster=&view=summary`, `GET/POST /claims/{id}/recommendations`, `GET /claims/{id}/decisions`, `POST /claims/{id}/recommendations/{rec}/decision` | raw `M/D/YYYY` dates and `Yes/No`; idempotent writes R1–R8 and R9–R12 (re-checks R9 against the token); recommendations and decisions reload from `.runtime/mock_systems/*.jsonl`; no endpoint can change `claim_status` |
| Policy admin | 8102 | `GET /policies/{id}` | returns holder names and the stale `policy_status`; ClaimSense's adapter drops / renames them |
| Document store | 8103 | `GET /claims/{id}/documents`, `GET /documents/{id}` | text only for OCR-Completed documents, else `409 ocr_pending` |

All routes need `Authorization: Bearer <JWT>` (401; dev or Cognito, the same verifier as the API) and `X-Request-Id` (400) and answer errors as `ErrorBody`. Dev knobs: `MOCK_FAILURE_RATE` (random 503s, to exercise retries) and `MOCK_LATENCY_MS`. Swap in the client's real systems by changing `CLAIMS_API_URL` / `POLICY_API_URL` / `DOCUMENTS_API_URL`.

## Layout
| Path | What | Side |
|---|---|---|
| `src/claimsense/contracts.py` | typed client-system contracts (Pydantic, strict); the single source for the app, mocks, evals and data scripts. Documented in `M2-design/contracts/contracts.md` | code |
| `src/claimsense/integrations/` | `ClientSystems` seam; `fixture_backend.py` (in-process, CI); `http_backend.py` (REST to the client systems: token forwarding, retries, strict parsing) | code |
| `src/claimsense/access/` | `boundary.py` entitlement + audit before any fetch; `remote_boundary.py` the same methods over HTTP to the boundary service; `identity.py` (`caller_from_bearer`) + `tokens.py` (the one token verifier: dev HS256 or Cognito access tokens) + `dev_tokens.py` dev users; `audit.py` (JSONL file locally, DynamoDB on AWS when `CLAIMSENSE_AUDIT_TABLE` is set) | code |
| `src/claimsense/boundary_service/` | the boundary as its own FastAPI service (`python -m claimsense.boundary_service`, port 8200): re-verifies the JWT on every `/v1` route, wraps `DataAccessBoundary`, owns the one audit trail | code |
| `src/claimsense/deterministic/` | `rules.py` reference rules; `dossier.py` frozen dossier: term, peril, coverage, deductible, ratio, net, linked claims, citable docs, evidence gaps, `red_flags`, injection scan | code |
| `src/claimsense/retrieval/` | BM25 clause search that logs every retrieved ID | code |
| `src/claimsense/agents/` | Coverage, Fraud & consistency, Severity, Decision drafter: `openai_brain.py` (Agents SDK, strict outputs, tracing off) and `mock_brain.py` (CI stand-in) | model |
| `src/claimsense/guard.py` | G1–G7 output checks; any failure → `deterministic_fallback` ROUTE | code |
| `src/claimsense/writer.py` | idempotent recommendation write (R1–R7) | code |
| `src/claimsense/pipeline.py` | fixed orchestration + labelled response | code |
| `src/claimsense/metrics.py` | one CloudWatch EMF line per assessment (latency, fallback, request id); off unless `CLAIMSENSE_METRICS=emf` | code |
| `src/claimsense/api/` | FastAPI service (`server.py`) + adjuster console (`static/index.html`); decisions in `src/claimsense/decisions.py` | code |
| `data/` | fixture CSVs, 64 authored document bodies (`author_documents.py`), 31-clause corpus | data |
| `evals/run_eval.py` | golden-set runner + gate | |
| `infra/` | AWS CDK (Python): `ClaimSenseApp` (Fargate, private ALB, CloudFront, DynamoDB audit; `monitoring.py` dashboard + alarms), `ClaimSenseAuth` Cognito stack and `ClaimSenseCi` (ECR + GitHub OIDC role), `pilot_users.json`, `set_passwords_fn.py` (sets passwords from Secrets Manager); tests in `infra/tests` | infra |
| `scripts/validate_fixtures.py` | checks every fixture row against the contracts; regenerates `M2-design/contracts/schemas/` | |

## What is a placeholder until M4
The production UI. Done in M4: the CloudWatch dashboard and alarms (`infra/claimsense_infra/monitoring.py`), CI pushing images to ECR behind the eval gate (stack `ClaimSenseCi`), the boundary as its own service (compose `boundary`), Cognito access-token verification in code (`CLAIMSENSE_AUTH=cognito`), the Cognito user pool as code (`infra/`, stack `ClaimSenseAuth`), the DynamoDB audit sink (`CLAIMSENSE_AUDIT_TABLE`), and the AWS deployment as code (stack `ClaimSenseApp`).

## Note on mock-brain scores
`mock_brain.py` is a rule stand-in so CI can run without a key. It was written with the golden set in view, so its 100% says the plumbing, guard and writer work, **not** that the product judges well. Decision accuracy is measured with `--brain openai`.
