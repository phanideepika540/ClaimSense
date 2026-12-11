from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

# The in-process mock systems must not write into the developer's .runtime/mock_systems store.
os.environ.setdefault("MOCK_RUNTIME_DIR", tempfile.mkdtemp(prefix="claimsense-mocks-"))

import pytest

from claimsense.access.audit import AuditSink
from claimsense.access.boundary import DataAccessBoundary
from claimsense.access.identity import resolve_caller
from claimsense.deterministic.dossier import build_dossier
from claimsense.integrations import FixtureClientSystems, load_fixture_universe

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def universe():
    return load_fixture_universe()


@pytest.fixture
def systems(universe):
    return FixtureClientSystems.for_case({"fixtures": None, "request": {}}, universe)


@pytest.fixture
def boundary(systems):
    return DataAccessBoundary(systems, AuditSink(), linked_summary_allowed=True)


def make_dossier(boundary: DataAccessBoundary, claim_id: str, user: str | None = None):
    claim0 = boundary.systems.get_claim(claim_id)
    caller = resolve_caller(user or claim0.assigned_adjuster)
    claim = boundary.read_claim(caller, claim_id)
    docs = boundary.list_documents(caller, claim_id)
    contents = {m.document_id: boundary.read_document(caller, claim_id, m.document_id)
                for m in docs if m.ocr_status == "Completed"}
    return build_dossier(request_id=caller.request_id, requested_by=caller.user, claim=claim,
                         policy=boundary.read_policy(caller, claim), docs=docs, contents=contents,
                         linked=boundary.read_linked_claims(caller, claim))


@pytest.fixture
def dossier_of(boundary):
    return lambda cid, user=None: make_dossier(boundary, cid, user)


def golden(name: str = "v2") -> list[dict]:
    p = ROOT / "evals" / name / "cases.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
