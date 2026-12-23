"""Shared pytest fixtures: the fixture universe, client systems, the access boundary and dossiers.

Where this comes from (traceability):
  - CHARTER.md section 8, M3 exit gate "eval gate blocks a failing build": these tests run in CI
    next to evals/run_eval.py.
  - architecture.md flows 1-6: tests build dossiers the same way the pipeline does, through the
    access boundary (never straight from the systems), so every read is checked and audited.
  - evals/README.md: `golden()` loads the generated case files so tests can assert on them.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

# The in-process mock systems must not write into the developer's .runtime/mock_systems store.
os.environ.setdefault("MOCK_RUNTIME_DIR", tempfile.mkdtemp(prefix="claimsense-mocks-"))

# Tests are hermetic: the developer's .env (e.g. CLAIMSENSE_AUTH=cognito, CLAIMSENSE_BRAIN=openai, an AWS audit
# table) must not change what they test or cost anything. Set before claimsense.config reads .env; real env vars
# win over .env, so these hold. Tests that need another mode patch SETTINGS themselves (test_cognito.py).
os.environ.update({"CLAIMSENSE_AUTH": "dev", "CLAIMSENSE_BRAIN": "mock", "CLAIMSENSE_BOUNDARY_URL": "",
                   "CLAIMSENSE_AUDIT_TABLE": "", "CLAIMSENSE_METRICS": "off"})

import pytest

from claimsense.access.audit import AuditSink
from claimsense.access.boundary import DataAccessBoundary
from claimsense.access.identity import resolve_caller
from claimsense.deterministic.dossier import build_dossier
from claimsense.integrations import FixtureClientSystems, load_fixture_universe

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def universe():
    """The 20 fixture claims, 15 policies, 74 documents and authored bodies, loaded once per run."""
    return load_fixture_universe()


@pytest.fixture
def systems(universe):
    """Fresh in-memory client systems per test, so a write in one test can't leak into another."""
    return FixtureClientSystems.for_case({"fixtures": None, "request": {}}, universe)


@pytest.fixture
def boundary(systems):
    """The access boundary with a fresh audit sink. linked_summary_allowed=True is the proposed
    answer to the open decision in DECISIONS.md 2026-12-03 (linked-claim summaries)."""
    return DataAccessBoundary(systems, AuditSink(), linked_summary_allowed=True)


def make_dossier(boundary: DataAccessBoundary, claim_id: str, user: str | None = None):
    """Build a claim's dossier exactly as the pipeline does: every read goes through the boundary
    as the assigned adjuster (or `user`) - architecture.md flows 2-6."""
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
    """A factory fixture: `dossier_of("CLM-2024-1800")` returns that claim's dossier."""
    return lambda cid, user=None: make_dossier(boundary, cid, user)


def golden(name: str = "v2") -> list[dict]:
    """Load evals/<name>/cases.jsonl (written by evals/build_golden_set.py)."""
    p = ROOT / "evals" / name / "cases.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
