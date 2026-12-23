"""Wiring: pick the boundary (in-process or the boundary service), the backend and the brain from settings."""
from __future__ import annotations

from dataclasses import dataclass

from .access.audit import AuditSink, DynamoAuditSink
from .access.boundary import DataAccessBoundary
from .access.remote_boundary import RemoteBoundary
from .agents import Brain, get_brain
from .config import SETTINGS
from .integrations import FixtureClientSystems, HttpClientSystems


@dataclass
class App:
    """The two things every entry point needs: the access boundary (the only door to client data) and the
    brain (the agents). Source: architecture.md "Box by box" (ClaimSense API + data access boundary)."""
    boundary: DataAccessBoundary | RemoteBoundary
    brain: Brain


def build_boundary(persist: bool = True) -> DataAccessBoundary:
    """The real boundary: fixture backend (CSV files in-process) or http backend (the three client systems over
    REST), plus the one audit sink. Used in-process by the CLI, tests and evals, and by the boundary service.
    persist=False keeps nothing on disk (tests).

    Source: M1 integrations.md (the three client systems); contracts.md "Audit every call"; DECISIONS.md
    2026-12-03 "Integration topology: point-to-point via the boundary for the pilot" and 2026-12-21 "One audit
    trail, owned by the boundary service".
    """
    if SETTINGS.backend == "fixture":
        systems = FixtureClientSystems.from_fixtures(persist_dir=SETTINGS.runtime_dir if persist else None)
    elif SETTINGS.backend == "http":
        systems = HttpClientSystems(SETTINGS.claims_api_url, SETTINGS.policy_api_url, SETTINGS.documents_api_url)
    else:
        raise ValueError(f"unknown backend {SETTINGS.backend!r}")
    if SETTINGS.audit_table and persist:
        audit = DynamoAuditSink(SETTINGS.audit_table)       # AWS: the boundary's task role may only put + query
    else:
        audit = AuditSink(path=SETTINGS.runtime_dir / "audit.jsonl" if persist else None)
    return DataAccessBoundary(systems, audit)


def build(brain: str | None = None, persist: bool = True) -> App:
    """Wire the app. With CLAIMSENSE_BOUNDARY_URL set (compose, ECS) the boundary is the boundary service, reached
    over HTTP with the user's JWT, and this process holds no client-system URLs and no audit sink. Otherwise the
    boundary runs in this process (CI, evals, CLI, tests).

    Source: DECISIONS.md 2026-12-03 "separate data access boundary service"; architecture.md flows 3-5.
    """
    boundary = RemoteBoundary(SETTINGS.boundary_url) if SETTINGS.boundary_url else build_boundary(persist)
    return App(boundary, get_brain(brain))
