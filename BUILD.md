# ClaimSense: code (M3 build)

## Run it with one command (Docker)
```powershell
docker compose up --build -d      # mocks :8101-8103 + API/page :8000; waits for health
docker compose ps                 # both 'healthy'
docker compose logs -f api        # follow the API
docker compose down               # stop everything
```
Brain and `OPENAI_API_KEY` come from `.env` at run time (never baked into the image; see `.dockerignore`).
Inside the stack the API reaches the mocks as `http://mocks:8101` etc. `.runtime/` is mounted, so audit and
recommendations stay visible on the host. One image serves every process; the command picks which.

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

### ClaimSense API + test page
```powershell
.\.venv\Scripts\python -m claimsense.api            # http://127.0.0.1:8000/  (page)   /docs  (OpenAPI)
```
| Route | Kept in M4? |
|---|---|
| `POST /v1/claims/{id}/assess` `{message?, run_id?}` -> AssessmentResponse (HTTP status = `http_status`) | yes |
| `GET /v1/claims/{id}/dossier` (code only, no model, nothing written) | yes |
| `GET /health`, `GET /` (the page) | yes |
| `GET /dev/users`, `POST /dev/token`, `GET /dev/claims`, `GET /dev/audit?request_id=` | **no**: dev only (`CLAIMSENSE_DEV_ENDPOINTS`); Cognito login replaces `/dev/token` |

`/v1` routes need `Authorization: Bearer <JWT>`; the same token is forwarded to the client systems. `X-Request-Id` is echoed (generated if absent).

## Mock client systems (`mock_systems/`)
| System | Port | Endpoints | Behaves like a source system |
|---|---|---|---|
| Claims management | 8101 | `GET /claims/{id}`, `GET /claims?vehicle_vin=&view=summary`, `GET/POST /claims/{id}/recommendations` | raw `M/D/YYYY` dates and `Yes/No`; idempotent write R1â€“R6; no endpoint can change `claim_status` |
| Policy admin | 8102 | `GET /policies/{id}` | returns holder names and the stale `policy_status`; ClaimSense's adapter drops / renames them |
| Document store | 8103 | `GET /claims/{id}/documents`, `GET /documents/{id}` | text only for OCR-Completed documents, else `409 ocr_pending` |

All routes need `Authorization: Bearer <dev JWT>` (401) and `X-Request-Id` (400) and answer errors as `ErrorBody`. Dev knobs: `MOCK_FAILURE_RATE` (random 503s, to exercise retries) and `MOCK_LATENCY_MS`. Swap in the client's real systems by changing `CLAIMS_API_URL` / `POLICY_API_URL` / `DOCUMENTS_API_URL`.

## Layout
| Path | What | Side |
|---|---|---|
| `src/claimsense/integrations/` | `ClientSystems` seam; `fixture_backend.py` (in-process, CI); `http_backend.py` (REST to the client systems: token forwarding, retries, strict parsing) | code |
| `src/claimsense/access/` | `boundary.py` entitlement + audit before any fetch; `identity.py` + `dev_tokens.py` dev users and HS256 tokens (**M4: Cognito**); `audit.py` (**M4: DynamoDB**) | code |
| `src/claimsense/deterministic/` | `rules.py` reference rules; `dossier.py` frozen dossier: term, peril, coverage, deductible, ratio, net, linked claims, citable docs, evidence gaps, `red_flags`, injection scan | code |
| `src/claimsense/retrieval/` | BM25 clause search that logs every retrieved ID | code |
| `src/claimsense/agents/` | Coverage, Fraud & consistency, Severity, Decision drafter: `openai_brain.py` (Agents SDK, strict outputs, tracing off) and `mock_brain.py` (CI stand-in) | model |
| `src/claimsense/guard.py` | G1â€“G7 output checks; any failure â†’ `deterministic_fallback` ROUTE | code |
| `src/claimsense/writer.py` | idempotent recommendation write (R1â€“R7) | code |
| `src/claimsense/pipeline.py` | fixed orchestration + labelled response | code |
| `src/claimsense/api/` | FastAPI service (`server.py`) + adjuster test page (`static/index.html`) | code |
| `data/` | fixture CSVs, 64 authored document bodies (`author_documents.py`), 31-clause corpus | data |
| `evals/run_eval.py` | golden-set runner + gate | |

## What is a placeholder until M4
The boundary as its own service, Cognito JWT verification (`api/server.py::_caller`), DynamoDB audit/reviews, the production UI, deploy. The interfaces they plug into are in place.

## Note on mock-brain scores
`mock_brain.py` is a rule stand-in so CI can run without a key. It was written with the golden set in view, so its 100% says the plumbing, guard and writer work, **not** that the product judges well. Decision accuracy is measured with `--brain openai`.
