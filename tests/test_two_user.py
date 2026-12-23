"""Keeps scripts/two_user_test.py working: runs the same scenario against an in-process API.

The recorded evidence comes from running the script against the compose stack; this test only makes sure the
scenario and its checks stay green in CI. Source: CHARTER.md section 8, M4 exit gate "Two-user test recorded;
every call audited"; success-criteria.md guardrail 1.
"""
from __future__ import annotations

import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
import requests
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import two_user_test  # noqa: E402

PORT = 18030


@pytest.fixture(scope="module")
def base():
    """The ClaimSense API on a test port: fixture backend, mock brain, dev helpers on, nothing persisted."""
    from claimsense import app as app_mod
    from claimsense.api import server
    from claimsense.config import SETTINGS
    mp = pytest.MonkeyPatch()
    s = replace(SETTINGS, backend="fixture")
    mp.setattr(app_mod, "SETTINGS", s)
    mp.setattr(server, "SETTINGS", s)
    srv = uvicorn.Server(uvicorn.Config(server.create_app(brain="mock", dev_endpoints=True, persist=False),
                                        host="127.0.0.1", port=PORT, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    url = f"http://127.0.0.1:{PORT}"
    for _ in range(50):
        try:
            if requests.get(url + "/health", timeout=0.5).ok:
                break
        except requests.RequestException:
            time.sleep(0.1)
    yield url
    srv.should_exit = True
    mp.undo()


def test_two_user_scenario_passes(base, tmp_path):
    """Every step passes, and the evidence files are written (to a temp folder, not the repo)."""
    t = two_user_test.TwoUserTest(base)
    ok = t.run()
    failed = [(s.n, s.title, s.status, {k: v for k, v in s.checks.items() if not v}) for s in t.steps if not s.passed]
    assert ok, failed
    assert len(t.steps) == 11
    md, js = two_user_test.write_evidence(t, requests.get(base + "/health").json(), ok, tmp_path)
    assert "M4 two-user test: PASS" in md.read_text(encoding="utf-8") and js.exists()


class _PagedTable:
    """Fake DynamoDB table: two pages, and it records that reads were consistent."""
    def __init__(self):
        self.calls = []

    def query(self, **kw):
        self.calls.append(kw)
        row = {"request_id": "r1", "user": "alice", "action": "read_claim", "resource": "CLM-2024-1873",
               "decision": "denied"}
        if "ExclusiveStartKey" not in kw:
            return {"Items": [row | {"sk": "a"}], "LastEvaluatedKey": {"k": 1}}
        return {"Items": [row | {"sk": "b", "reason": "forbidden"}]}


def test_aws_audit_is_read_from_dynamodb_consistently(base, tmp_path):
    """--audit-table: rows come from DynamoDB (all pages, consistent reads), and the evidence says so."""
    t = two_user_test.TwoUserTest(base, audit_table="claimsense-audit")
    t._table = table = _PagedTable()
    rows = t._audit("r1")
    assert [r["sk"] for r in rows] == ["a", "b"] and rows[0]["reason"] is None
    assert all(c["ConsistentRead"] for c in table.calls) and len(table.calls) == 2
    md, _ = two_user_test.write_evidence(t, {}, True, tmp_path)
    assert "Audit read from: DynamoDB table claimsense-audit" in md.read_text(encoding="utf-8")


def test_password_comes_from_env_first(monkeypatch):
    monkeypatch.setenv("TWO_USER_PASSWORD_CAROL", "from-env")
    assert two_user_test.TwoUserTest._password("carol", "us-east-1") == "from-env"


def test_scenario_detects_a_leak(base, monkeypatch):
    """The checks can fail: if the API stopped refusing alice, the scenario would report it."""
    t = two_user_test.TwoUserTest(base)
    t.tokens[two_user_test.OTHER] = t.tokens[two_user_test.OWNER]      # alice acts with carol's token
    assert not t.run()
