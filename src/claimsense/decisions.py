"""Adjuster decision: confirm or override a co-pilot recommendation (contracts.md R9-R12).

R9   only the assigned adjuster or a claims manager (boundary checks first; the claims system re-checks)
R10  only the claim's latest recommendation, only once; key = sha256(claim_id | recommendation_id | "decision")
R11  confirm keeps the recommended outcome; override changes it and needs a reason of >= 20 characters
R12  stored as its own record (the recommendation row is never modified); every attempt is audited
Retries like the recommendation write (R7): only on 408/429/5xx, 0.5 s -> 1 s, always the same key.
Records the decision only. Never touches claim_status, reserves or payments.

Source: contracts.md R9-R12; success-criteria.md criterion 3 ("100% of outcomes carry an adjuster confirmation
or override record with user and timestamp"); architecture.md flow 12; problem-statement.md constraint (a
licensed adjuster stays accountable). Gap vs criterion 3: the override reason is free text (>= 20 chars), not a
reason code from a fixed list, and overrides don't yet become new eval cases automatically.
"""
from __future__ import annotations

import time
from typing import Callable, Literal, Optional

from pydantic import ValidationError

from .access.boundary import DataAccessBoundary
from .access.identity import Caller
from .contracts import DecisionAck, DecisionWrite
from .integrations.errors import BoundaryError, NotFound, ValidationFailed

BACKOFF_S = (0.5, 1.0)


def _clean(e: ValidationError) -> str:
    """Turn a Pydantic validation error into a short, readable message for the adjuster and the audit log."""
    msgs = [err["msg"].removeprefix("Value error, ") for err in e.errors()]
    return "; ".join(msgs)[:300]


def decide(boundary: DataAccessBoundary, caller: Caller, claim_id: str, recommendation_id: str,
           decision: Literal["CONFIRMED", "OVERRIDDEN"], final_outcome: Optional[str] = None,
           reason: Optional[str] = None, sleep: Callable[[float], None] = time.sleep) -> DecisionAck:
    """Record an adjuster's CONFIRMED or OVERRIDDEN decision on one recommendation.

    Steps: may this user decide (R9) -> does the recommendation exist -> build and validate the DecisionWrite
    (R10 key, R11 confirm/override rules; a failure is audited and returned as a validation error) -> write it,
    retrying only transient errors with the same key (R7-style). The claims system enforces "latest only, once"
    (R10) and stores the decision as its own record (R12).
    """
    resource =f"{claim_id}/{recommendation_id}"
    boundary.check_may_decide(caller, claim_id, resource)                                    # R9 first
    recs, _ = boundary.read_recommendation_history(caller, claim_id)
    rec = next((r for r in recs if r.recommendation_id == recommendation_id), None)
    if rec is None:
        boundary.log_decision_refused(caller, resource, "not_found: recommendation")
        raise NotFound("recommendation not found")
    try:
        d = DecisionWrite(idempotency_key=DecisionWrite.make_key(claim_id, recommendation_id),
                          claim_id=claim_id, recommendation_id=recommendation_id,
                          recommended_outcome=rec.outcome, decision=decision,
                          final_outcome=final_outcome or (rec.outcome if decision == "CONFIRMED" else None),
                          reason=(reason or "").strip() or None, decided_by=caller.user)
    except ValidationError as e:                                                             # R11
        msg = _clean(e)
        boundary.log_decision_refused(caller, resource, f"validation_error: {msg}")
        raise ValidationFailed(msg) from None
    last: Exception | None = None
    for wait in (0.0,) + BACKOFF_S:
        if wait:
            sleep(wait)
        try:
            return boundary.write_decision(caller, d)
        except BoundaryError as e:
            if not e.retryable:
                raise
            last = e
    raise last  # type: ignore[misc]
