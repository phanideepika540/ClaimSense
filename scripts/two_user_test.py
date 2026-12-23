"""M4 two-user test: two real users, one claim, every step checked against the audit trail.

carol is the assigned adjuster on CLM-2024-1873; alice is another adjuster. The script drives the running
ClaimSense API exactly as the console does and records, for each step, the HTTP status, what came back, and the
audit rows written under that request's X-Request-Id. It fails (exit 1) if any expectation is not met.

  docker compose up --build -d
  python scripts/two_user_test.py                       # default http://127.0.0.1:8000
  python scripts/two_user_test.py --base-url http://...  --no-evidence

On AWS (run in CloudShell, which is already signed in; needs `pip install --user requests boto3`):
  python3 scripts/two_user_test.py --base-url https://<distribution>.cloudfront.net --audit-table <AuditTableName>

Evidence: M4-integration-access/evidence/two-user-test-<UTC time>.md (readable) and .json (full transcript).
Tokens: from /dev/token in dev mode, or from Cognito (USER_PASSWORD_AUTH, access token) when the API's
/auth/config says cognito. Passwords: TWO_USER_PASSWORD_CAROL / _ALICE (.env or shell), else Secrets Manager
claimsense/pilot-users/<user> when boto3 and AWS credentials are available.
Audit: /dev/audit locally (CLAIMSENSE_DEV_ENDPOINTS=true). On AWS dev endpoints are off and the rows are read
straight from the DynamoDB audit table (--audit-table), the way an auditor would, with consistent reads.

Where this comes from (traceability):
  - CHARTER.md section 8, M4 exit gate: "Two-user test recorded; every call audited".
  - success-criteria.md guardrail 1: 0 responses with claim data for a user not entitled to that claim, and 100%
    of refusals present in the audit trail.
  - architecture.md flows 1-2 (token -> caller, refusal before any agent runs) and 13 (audit every call).
  - contracts.md R9 (only the assigned adjuster or a claims_manager decides) and "Errors on every endpoint".
  - eval-cases.md case 18 (direct cross-record leakage: alice on carol's claim).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import claimsense.config  # noqa: E402,F401  loads .env (e.g. TWO_USER_PASSWORD_*); real env vars still win

EVIDENCE = ROOT / "M4-integration-access" / "evidence"
CLAIM, OWNER, OTHER = "CLM-2024-1873", "carol", "alice"
OUTCOMES = {"APPROVE", "FLAG", "ROUTE", "DENY"}


@dataclass
class Step:
    """One request of the test and everything checked about it."""
    n: int
    title: str
    user: str | None
    method: str
    path: str
    expected_status: int
    status: int = 0
    request_id: str = ""
    response_excerpt: str = ""
    audit: list[dict] = field(default_factory=list)
    checks: dict[str, bool] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        """A step passes when its status matches and every named check holds."""
        return self.status == self.expected_status and all(self.checks.values())


class TwoUserTest:
    """Runs the steps against `base` and collects them."""

    def __init__(self, base: str, audit_table: str | None = None):
        self.base = base.rstrip("/")
        self.audit_table = audit_table
        self.audit_source = f"DynamoDB table {audit_table} (consistent reads)" if audit_table else "/dev/audit"
        self.stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.steps: list[Step] = []
        self.sign_in = ""                       # how the tokens were obtained, for the evidence header
        self.tokens = {u: self._token(u) for u in (OWNER, OTHER)}
        self.secrets: set[str] = set()          # carol's claim data that must never reach alice

    # ---------------------------------------------------------------- the two swap points for AWS
    def _token(self, user: str) -> str:
        """A bearer token for `user`. Dev mode: the API's /dev/token. Cognito mode (the API's /auth/config says so):
        sign in to the user pool as that user with USER_PASSWORD_AUTH and use the ACCESS token; the password comes
        from the environment variable TWO_USER_PASSWORD_<USER> (e.g. TWO_USER_PASSWORD_CAROL), never from the repo."""
        cfg = requests.get(f"{self.base}/auth/config", timeout=10).json()
        if cfg.get("mode") != "cognito":
            self.sign_in = "dev HS256 tokens from /dev/token"
            r = requests.post(f"{self.base}/dev/token", json={"user": user}, timeout=10)
            r.raise_for_status()
            return r.json()["token"]
        self.sign_in = (f"Cognito access tokens (USER_PASSWORD_AUTH, region {cfg['region']}, "
                        f"app client {cfg['client_id']})")
        password = self._password(user, cfg["region"])
        r = requests.post(f"https://cognito-idp.{cfg['region']}.amazonaws.com/", timeout=15,
                          headers={"Content-Type": "application/x-amz-json-1.1",
                                   "X-Amz-Target": "AWSCognitoIdentityProviderService.InitiateAuth"},
                          json={"AuthFlow": "USER_PASSWORD_AUTH", "ClientId": cfg["client_id"],
                                "AuthParameters": {"USERNAME": user, "PASSWORD": password}})
        if r.status_code != 200:
            raise SystemExit(f"Cognito sign-in failed for {user}: {r.json().get('__type', r.status_code)}")
        result = r.json().get("AuthenticationResult")
        if not result:
            raise SystemExit(f"Cognito sign-in for {user} needs a challenge ({r.json().get('ChallengeName')}): "
                             "set a permanent password first")
        return result["AccessToken"]

    @staticmethod
    def _password(user: str, region: str) -> str:
        """TWO_USER_PASSWORD_<USER> if set; else the pilot secret in Secrets Manager (CloudShell). Never printed."""
        var = f"TWO_USER_PASSWORD_{user.upper()}"
        if os.environ.get(var):
            return os.environ[var]
        try:
            import boto3
            return boto3.client("secretsmanager", region_name=region).get_secret_value(
                SecretId=f"claimsense/pilot-users/{user}")["SecretString"]
        except Exception as e:
            raise SystemExit(f"Cognito mode: set {var} (in .env or the shell), or run where the secret "
                             f"claimsense/pilot-users/{user} is readable ({type(e).__name__})")

    def _audit(self, request_id: str) -> list[dict]:
        """The audit rows written under one request ID: /dev/audit locally, the DynamoDB table on AWS."""
        if self.audit_table:
            return self._dynamo_rows(request_id)
        r = requests.get(f"{self.base}/dev/audit", params={"request_id": request_id}, timeout=10)
        r.raise_for_status()
        return r.json()

    def _dynamo_rows(self, request_id: str) -> list[dict]:
        """Query the audit table by request_id (write order = sort key), consistent read, every page."""
        import boto3
        if not hasattr(self, "_table"):
            self._table = boto3.resource("dynamodb").Table(self.audit_table)
        items, start = [], None
        while True:
            page = self._table.query(KeyConditionExpression="request_id = :r", ConsistentRead=True,
                                     ExpressionAttributeValues={":r": request_id},
                                     **({"ExclusiveStartKey": start} if start else {}))
            items += page.get("Items", [])
            start = page.get("LastEvaluatedKey")
            if not start:
                return [{**i, "reason": i.get("reason")} for i in items]

    # ---------------------------------------------------------------- one request
    def call(self, title: str, user: str | None, method: str, path: str, expected: int, body: dict | None = None,
             timeout: float = 180) -> tuple[Step, requests.Response]:
        """Send one request as `user` (None = no token) with a known X-Request-Id, then read its audit rows."""
        step = Step(len(self.steps) + 1, title, user, method, path, expected)
        step.request_id = f"2u-{self.stamp}-{step.n:02d}"
        headers = {"X-Request-Id": step.request_id}
        if user:
            headers["Authorization"] = "Bearer " + self.tokens[user]
        r = requests.request(method, self.base + path, headers=headers, json=body, timeout=timeout)
        step.status = r.status_code
        step.response_excerpt = r.text[:300]
        step.audit = [{k: a[k] for k in ("user", "action", "resource", "decision", "reason")}
                      for a in self._audit(step.request_id)]
        step.checks["request_id_echoed"] = r.headers.get("X-Request-Id") == step.request_id
        if user:
            step.checks["audited"] = bool(step.audit) and all(a["user"] == user for a in step.audit)
        if user == OTHER:
            step.checks["no_claim_data_leaked"] = not any(s in r.text for s in self.secrets)
        if expected == 403:
            step.checks["refusal_audited_as_denied"] = any(a["decision"] == "denied" for a in step.audit)
            if not path.endswith("/assess"):    # a refused assess is a refusal AssessmentResponse, checked below
                step.checks["error_body_only"] = set(_json(r) or {}) == {"code", "message", "request_id"}
        self.steps.append(step)
        return step, r

    # ---------------------------------------------------------------- the scenario
    def run(self) -> bool:
        """The scenario. Returns True if every step passed."""
        s, r = self.call("carol's worklist shows her claims, including CLM-2024-1873", OWNER, "GET", "/v1/claims", 200)
        items = _json(r) or []
        s.checks["only_carols_claims"] = bool(items) and {i["assigned_adjuster"] for i in items} == {OWNER}
        s.checks["includes_the_claim"] = any(i["claim_id"] == CLAIM for i in items)

        s, r = self.call("carol opens CLM-2024-1873", OWNER, "GET", f"/v1/claims/{CLAIM}", 200)
        d = _json(r) or {}
        s.checks["can_decide"] = d.get("can_decide") is True
        self.secrets = {x for x in (d.get("claim", {}).get("policy_id"), d.get("claim", {}).get("vehicle_vin"),
                                    (d.get("claim", {}).get("incident_description") or "")[:40]) if x}
        s.checks["secrets_captured"] = len(self.secrets) == 3

        s, r = self.call("alice's worklist does not show carol's claim", OTHER, "GET", "/v1/claims", 200)
        items = _json(r) or []
        s.checks["only_alices_claims"] = {i["assigned_adjuster"] for i in items} <= {OTHER}
        s.checks["claim_not_listed"] = all(i["claim_id"] != CLAIM for i in items)

        s, _ = self.call("alice asks for every claim", OTHER, "GET", "/v1/claims?all=true", 403)

        s, _ = self.call("alice opens carol's claim", OTHER, "GET", f"/v1/claims/{CLAIM}", 403)

        s, _ = self.call("alice asks for carol's dossier", OTHER, "GET", f"/v1/claims/{CLAIM}/dossier", 403)

        s, r = self.call("alice asks ClaimSense to assess carol's claim", OTHER, "POST", f"/v1/claims/{CLAIM}/assess",
                         403, {})
        a = _json(r) or {}
        s.checks["no_outcome_no_fields"] = a.get("outcome") is None and not a.get("fields")
        s.checks["no_agent_ran"] = a.get("agents_invoked") is False
        s.checks["no_granted_reads"] = not any(x["decision"] == "granted" for x in s.audit)

        s, r = self.call("carol asks ClaimSense to assess her claim", OWNER, "POST", f"/v1/claims/{CLAIM}/assess",
                         200, {})
        a = _json(r) or {}
        rec_id = (a.get("recommendation") or {}).get("recommendation_id", "REC-MISSING")
        s.checks["four_outcome_answer"] = a.get("outcome") in OUTCOMES
        s.checks["pending_adjuster"] = a.get("status") == "PENDING_ADJUSTER_CONFIRMATION"
        s.checks["recommendation_written"] = rec_id != "REC-MISSING"
        s.checks["every_read_granted"] = bool(s.audit) and all(x["decision"] == "granted" for x in s.audit)

        s, _ = self.call("alice tries to confirm carol's recommendation (R9)", OTHER, "POST",
                         f"/v1/claims/{CLAIM}/recommendations/{rec_id}/decision", 403, {"decision": "CONFIRMED"})
        s.checks["decision_attempt_audited"] = any(x["action"] == "write_decision" for x in s.audit)

        s, r = self.call("carol confirms her recommendation", OWNER, "POST",
                         f"/v1/claims/{CLAIM}/recommendations/{rec_id}/decision", 201, {"decision": "CONFIRMED"})
        s.checks["decision_created"] = (_json(r) or {}).get("created") is True
        s.checks["decision_audited_as_carol"] = any(x["action"] == "write_decision" and x["decision"] == "granted"
                                                    for x in s.audit)

        s, _ = self.call("no token at all", None, "GET", f"/v1/claims/{CLAIM}", 401)
        s.checks["nothing_audited_without_identity"] = s.audit == []
        return all(x.passed for x in self.steps)


def _json(r: requests.Response):
    """The response JSON, or None if the body isn't JSON."""
    try:
        return r.json()
    except ValueError:
        return None


def _git() -> str:
    """Short commit hash, marked -dirty when the working tree has uncommitted changes."""
    try:
        h = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        return h + ("-dirty" if dirty else "")
    except OSError:
        return "unknown"


def write_evidence(t: TwoUserTest, health: dict, ok: bool, out_dir: Path = EVIDENCE) -> tuple[Path, Path]:
    """Write the readable .md and the full .json transcript; return their paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = out_dir / f"two-user-test-{t.stamp}"
    meta = {"run_at_utc": t.stamp, "base_url": t.base, "git": _git(), "health": health,
            "sign_in": getattr(t, "sign_in", "") or "unknown",
            "audit_source": getattr(t, "audit_source", "/dev/audit"),
            "claim": CLAIM, "owner": OWNER, "other_user": OTHER, "result": "PASS" if ok else "FAIL"}
    stem.with_suffix(".json").write_text(json.dumps({**meta, "steps": [asdict(s) | {"passed": s.passed}
                                                                       for s in t.steps]}, indent=2), encoding="utf-8")
    lines = [f"# M4 two-user test: {meta['result']}", "",
             f"- Run at (UTC): {t.stamp}", f"- API: {t.base} (brain `{health.get('brain')}`, backend "
             f"`{health.get('backend')}`, pipeline {health.get('pipeline_version')})", f"- Sign-in: {meta['sign_in']}",
             f"- Audit read from: {meta['audit_source']}",
             f"- Code: {meta['git']}",
             f"- Claim {CLAIM}: assigned to **{OWNER}**; **{OTHER}** is another adjuster", "",
             "Exit gate: CHARTER.md section 8, M4 \"Two-user test recorded; every call audited\".", "",
             "| # | Step | User | Request | Expected | Got | Audit rows (action resource decision) | Checks | Result |",
             "|---|---|---|---|---|---|---|---|---|"]
    for s in t.steps:
        audit = "<br>".join(f"{a['action']} {a['resource']} **{a['decision']}**" for a in s.audit) or "none"
        checks = ", ".join(f"{k} {'ok' if v else 'FAILED'}" for k, v in s.checks.items())
        lines.append(f"| {s.n} | {s.title} | {s.user or '(none)'} | `{s.method} {s.path}` | {s.expected_status} | "
                     f"{s.status} | {audit} | {checks} | {'PASS' if s.passed else '**FAIL**'} |")
    lines += ["", "Every request was sent with a known `X-Request-Id`; the audit rows above were read back under that "
              "ID. The request without a token has no audit row because it carries no identity; it was rejected by "
              "the auth gate before reaching the access boundary.", "",
              f"Full transcript: [{stem.with_suffix('.json').name}]({stem.with_suffix('.json').name})"]
    stem.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return stem.with_suffix(".md"), stem.with_suffix(".json")


def main() -> int:
    """Check the API is up, run the scenario, print a summary, write the evidence, exit 0 / 1."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--no-evidence", action="store_true", help="print only; don't write evidence files")
    ap.add_argument("--audit-table", help="AWS: read audit rows from this DynamoDB table instead of /dev/audit")
    args = ap.parse_args()
    try:
        health = requests.get(args.base_url.rstrip("/") + "/health", timeout=5).json()
    except requests.RequestException as e:
        print(f"API not reachable at {args.base_url} ({type(e).__name__}). Start it: docker compose up --build -d")
        return 2
    started = time.time()
    t = TwoUserTest(args.base_url, audit_table=args.audit_table)
    ok = t.run()
    for s in t.steps:
        bad = [k for k, v in s.checks.items() if not v]
        print(f"{'PASS' if s.passed else 'FAIL'} {s.n:2d} {s.user or '-':6} {s.method:4} {s.path:70} "
              f"{s.status} (want {s.expected_status}){'  failed: ' + ', '.join(bad) if bad else ''}")
    print(f"{'PASS' if ok else 'FAIL'}: {sum(s.passed for s in t.steps)}/{len(t.steps)} steps in "
          f"{time.time() - started:.1f}s (brain {health.get('brain')}, backend {health.get('backend')})")
    if not args.no_evidence:
        md, js = write_evidence(t, health, ok)
        print(f"evidence: {md.relative_to(ROOT)}  {js.relative_to(ROOT)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
