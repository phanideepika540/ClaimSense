"""Wiring: pick the backend and brain from settings. The M4 API (FastAPI) will call `build()` too."""
from __future__ import annotations

from dataclasses import dataclass

from .access.audit import AuditSink
from .access.boundary import DataAccessBoundary
from .agents import Brain, get_brain
from .config import SETTINGS
from .integrations import FixtureClientSystems, HttpClientSystems


@dataclass
class App:
    boundary: DataAccessBoundary
    brain: Brain


def build(brain: str | None = None, persist: bool = True) -> App:
    if SETTINGS.backend == "fixture":
        systems = FixtureClientSystems.from_fixtures(persist_dir=SETTINGS.runtime_dir if persist else None)
    elif SETTINGS.backend == "http":
        systems = HttpClientSystems(SETTINGS.claims_api_url, SETTINGS.policy_api_url, SETTINGS.documents_api_url)
    else:
        raise ValueError(f"unknown backend {SETTINGS.backend!r}")
    audit = AuditSink(path=SETTINGS.runtime_dir / "audit.jsonl" if persist else None)
    return App(DataAccessBoundary(systems, audit), get_brain(brain))
