"""POST /dev/reset: the local demo reset (erase recommendations, decisions and audit rows, one claim or all).

Dev only, and only for the in-process fixture backend with the local JSONL audit: the route doesn't exist with
dev endpoints off, with the boundary service (compose) or with the DynamoDB audit (AWS), where the trail stays
append-only (contracts.md "Audit record").
"""
from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from claimsense.api.server import create_app
from claimsense.config import SETTINGS

A, B = "CLM-2024-1873", "CLM-2024-2311"


@pytest.fixture
def client(tmp_path, monkeypatch):
    """The API over the fixture backend, persisting to a temp runtime dir, mock brain, dev endpoints on."""
    s = replace(SETTINGS, backend="fixture", boundary_url="", audit_table="", auth="dev", runtime_dir=tmp_path)
    monkeypatch.setattr("claimsense.app.SETTINGS", s)
    monkeypatch.setattr("claimsense.api.server.SETTINGS", s)
    with TestClient(create_app(brain="mock", dev_endpoints=True, persist=True)) as c:
        c.runtime = tmp_path
        yield c


def _as(c: TestClient, claim_id: str) -> dict:
    """A bearer header for the claim's assigned adjuster."""
    who = next(r["assigned_adjuster"] for r in c.get("/dev/claims").json() if r["claim_id"] == claim_id)
    return {"Authorization": "Bearer " + c.post("/dev/token", json={"user": who}).json()["token"]}


def _assess(c: TestClient, claim_id: str) -> None:
    r = c.post(f"/v1/claims/{claim_id}/assess", json={}, headers=_as(c, claim_id))
    assert r.status_code == 200, r.text


def _state(c: TestClient, claim_id: str) -> tuple[int, int]:
    """(recommendations on the claim, audit rows on the claim)."""
    d = c.get(f"/v1/claims/{claim_id}", headers=_as(c, claim_id)).json()
    return len(d["recommendations"]), len(c.get("/dev/audit", params={"claim_id": claim_id}).json())


def test_reset_one_claim_leaves_the_others(client):
    _assess(client, A)
    _assess(client, B)
    assert _state(client, A)[0] == 1 and _state(client, B)[0] == 1
    r = client.post("/dev/reset", params={"claim_id": A})
    assert r.status_code == 200 and r.json()["removed"]["recommendations"] == 1
    assert r.json()["removed"]["audit_rows"] > 0
    assert _state(client, A)[0] == 0
    assert _state(client, B)[0] == 1 and _state(client, B)[1] > 0
    _assess(client, A)                                  # the claim can be assessed again from scratch
    assert _state(client, A)[0] == 1


def test_reset_all_clears_files(client):
    _assess(client, A)
    _assess(client, B)
    assert client.post("/dev/reset").status_code == 200
    assert _state(client, A)[0] == 0 and _state(client, B)[0] == 0
    assert (client.runtime / "recommendations.jsonl").read_text(encoding="utf-8") == ""
    # only the rows of the reads just made by _state remain
    assert all(row["action"] != "assess_claim" for row in client.get("/dev/audit", params={"claim_id": A}).json())


def test_reset_route_absent_outside_local_fixture(monkeypatch):
    """No /dev/reset with dev endpoints off, with the boundary service, or with the DynamoDB audit."""
    def paths(dev: bool, **kw):
        s = replace(SETTINGS, backend="fixture", auth="dev", **kw)
        monkeypatch.setattr("claimsense.app.SETTINGS", s)
        monkeypatch.setattr("claimsense.api.server.SETTINGS", s)
        return {getattr(r, "path", "") for r in create_app(brain="mock", dev_endpoints=dev, persist=True).routes}

    assert "/dev/reset" in paths(True, boundary_url="", audit_table="")
    assert "/dev/reset" not in paths(False, boundary_url="", audit_table="")
    assert "/dev/reset" not in paths(True, boundary_url="http://boundary:8001", audit_table="")
    monkeypatch.setattr("claimsense.access.audit.DynamoAuditSink.__init__", lambda self, *a, **k: None)
    assert "/dev/reset" not in paths(True, boundary_url="", audit_table="claimsense-audit")
