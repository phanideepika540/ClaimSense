"""Settings from the environment (and an optional .env at the project root).

stdlib only: no python-dotenv dependency. Real environment variables win over .env.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # the ClaimSense folder
DATA = ROOT / "data"


def _load_env_file() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


_load_env_file()


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    brain: str = os.environ.get("CLAIMSENSE_BRAIN", "mock")
    backend: str = os.environ.get("CLAIMSENSE_BACKEND", "fixture")
    boundary_url: str = os.environ.get("CLAIMSENSE_BOUNDARY_URL", "")   # M4: boundary as its own service
    claims_api_url: str = os.environ.get("CLAIMS_API_URL", "http://127.0.0.1:8101")
    policy_api_url: str = os.environ.get("POLICY_API_URL", "http://127.0.0.1:8102")
    documents_api_url: str = os.environ.get("DOCUMENTS_API_URL", "http://127.0.0.1:8103")
    model_fast: str = os.environ.get("MODEL_FAST", "gpt-4.1-mini")
    model_smart: str = os.environ.get("MODEL_SMART", "gpt-4.1")
    model_timeout_s: float = float(os.environ.get("MODEL_TIMEOUT_S", "100"))
    linked_summary_allowed: bool = _bool("LINKED_SUMMARY_ALLOWED", True)
    dev_endpoints: bool = _bool("CLAIMSENSE_DEV_ENDPOINTS", True)       # /dev/* on the API; false in M4
    runtime_dir: Path = ROOT / os.environ.get("CLAIMSENSE_RUNTIME_DIR", ".runtime")
    fixture_dir: Path = DATA / "fixtures"
    documents_dir: Path = DATA / "documents"
    clauses_path: Path = DATA / "clauses.jsonl"


SETTINGS = Settings()
