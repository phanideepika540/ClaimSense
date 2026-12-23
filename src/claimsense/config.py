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
    """Read KEY=VALUE lines from .env into the environment, without overriding variables already set.
    Keeps secrets (OPENAI_API_KEY) out of the code and out of the Docker image (architecture.md flow 7:
    in AWS the key comes from Secrets Manager instead)."""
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
    """Read an on/off environment variable ("1", "true", "yes", "on" mean on)."""
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    """Every setting in one frozen object.
      brain / model_*            mock (CI, no key) or openai; DECISIONS.md 2026-12-03 stack choice
      backend / *_api_url        fixture or http; swap in the client's real systems by changing the URLs
      model_timeout_s            a slow model call becomes a fallback ROUTE; risk-register.md #5
      linked_summary_allowed     OPEN decision (DECISIONS.md 2026-12-03, contracts.md "Open decision"):
                                 may an adjuster see minimal same-VIN summaries of claims not assigned to them
      dev_endpoints              /dev/* helpers (dev tokens) on the API; to be off once Cognito replaces dev
                                 tokens in M4 (BUILD.md "What is a placeholder until M4")
      auth / cognito_*           dev (HS256 dev tokens: CI, evals, local) or cognito (the user pool's RS256 access
                                 tokens); DECISIONS.md 2026-12-22 "Cognito access tokens"
    """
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
    auth: str = os.environ.get("CLAIMSENSE_AUTH", "dev")                # dev | cognito
    cognito_region: str = os.environ.get("COGNITO_REGION", "us-east-1")
    cognito_user_pool_id: str = os.environ.get("COGNITO_USER_POOL_ID", "")
    cognito_client_id: str = os.environ.get("COGNITO_CLIENT_ID", "")
    cognito_domain: str = os.environ.get("COGNITO_DOMAIN", "")          # hosted login, https://<prefix>.auth.<region>.amazoncognito.com
    runtime_dir: Path = ROOT / os.environ.get("CLAIMSENSE_RUNTIME_DIR", ".runtime")
    audit_table: str = os.environ.get("CLAIMSENSE_AUDIT_TABLE", "")   # set on AWS: DynamoDB audit, else JSONL file
    metrics: str = os.environ.get("CLAIMSENSE_METRICS", "off")        # off | emf (AWS: CloudWatch metrics; metrics.py)
    fixture_dir: Path = DATA / "fixtures"
    documents_dir: Path = DATA / "documents"
    clauses_path: Path = DATA / "clauses.jsonl"


SETTINGS = Settings()
