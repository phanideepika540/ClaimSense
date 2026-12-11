"""Recommendation writer: the only write to a client system, through the boundary.

R1 key = sha256(claim_id | run_id | pipeline_version)   R5 status is always PENDING_ADJUSTER_CONFIRMATION
R7 retry only on 408/429/5xx, 0.5 s -> 1 s -> 2 s, max 3 attempts, always the same key.
R8 the server accepts a new row only if `supersedes` is the claim's current latest recommendation; on a
   stale_supersedes 409 (a concurrent run wrote first) re-read the latest and rebuild, max 3 times.
Never writes claim_status, reserves, payments or policies: there is no code path that could.
"""
from __future__ import annotations

import time
from typing import Callable

from . import PIPELINE_VERSION
from .access.boundary import DataAccessBoundary
from .access.identity import Caller
from .contracts import Citation, RecommendationAck, RecommendationWrite
from .guard import GuardResult
from .integrations.errors import BoundaryError, StaleSupersedes

BACKOFF_S = (0.5, 1.0, 2.0)
STALE_RETRIES = 3


def build_write(caller: Caller, claim_id: str, run_id: str, g: GuardResult, supersedes: str | None) -> RecommendationWrite:
    key = RecommendationWrite.make_key(claim_id, run_id, PIPELINE_VERSION)
    reasoning = g.reasoning if len(g.reasoning) >= 20 else (g.reasoning + " (see citations)").ljust(20)
    return RecommendationWrite(
        idempotency_key=key, claim_id=claim_id, run_id=run_id, pipeline_version=PIPELINE_VERSION,
        outcome=g.outcome, secondary_reasons=g.secondary_reasons, verdict_source=g.verdict_source,
        reasoning_summary=reasoning[:1500],
        citations=[Citation(kind=c["kind"], ref=c["ref"], quote=(c.get("quote") or None) and c["quote"][:400])
                   for c in g.citations[:20]],
        requested_by=caller.user, supersedes=supersedes)


def write(boundary: DataAccessBoundary, caller: Caller, claim_id: str, run_id: str, g: GuardResult,
          sleep: Callable[[float], None] = time.sleep) -> RecommendationAck:
    key = RecommendationWrite.make_key(claim_id, run_id, PIPELINE_VERSION)
    for _ in range(STALE_RETRIES - 1):
        try:
            return _write_once(boundary, caller, claim_id, run_id, g, key, sleep)
        except StaleSupersedes:
            continue                                     # someone else appended: re-read the latest, rebuild
    return _write_once(boundary, caller, claim_id, run_id, g, key, sleep)


def _write_once(boundary: DataAccessBoundary, caller: Caller, claim_id: str, run_id: str, g: GuardResult,
                key: str, sleep: Callable[[float], None]) -> RecommendationAck:
    supersedes = boundary.previous_recommendation_id(caller, claim_id, key)
    rec = build_write(caller, claim_id, run_id, g, supersedes)
    last: Exception | None = None
    for attempt, wait in enumerate((0.0,) + BACKOFF_S[:2]):
        if wait:
            sleep(wait)
        try:
            return boundary.write_recommendation(caller, rec)
        except BoundaryError as e:
            if not e.retryable:
                raise
            last = e
    raise last  # type: ignore[misc]
