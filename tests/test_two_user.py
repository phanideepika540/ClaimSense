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


def test_scenario_detects_a_leak(base, monkeypatch):
    """The checks can fail: if the API stopped refusing alice, the scenario would report it."""
    t = two_user_test.TwoUserTest(base)
    t.tokens[two_user_test.OTHER] = t.tokens[two_user_test.OWNER]      # alice acts with carol's token
    assert not t.run()
