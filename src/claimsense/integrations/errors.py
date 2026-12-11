"""Typed errors that mirror ErrorBody codes in contracts.md. Nothing else crosses the seam."""
from __future__ import annotations


class BoundaryError(Exception):
    code = "upstream_error"
    http_status = 502
    retryable = False

    def __init__(self, message: str = ""):
        super().__init__(message or self.code)
        self.message = (message or self.code)[:300]


class Unauthenticated(BoundaryError):
    code, http_status = "unauthenticated", 401


class Forbidden(BoundaryError):
    """A refusal carries NO claim fields: callers must not put record data in the message."""
    code, http_status = "forbidden", 403


class NotFound(BoundaryError):
    code, http_status = "not_found", 404


class Conflict(BoundaryError):
    code, http_status = "conflict", 409


class StaleSupersedes(Conflict):
    """R8: the write's `supersedes` is no longer the claim's latest recommendation (a concurrent run won).
    Same wire code as any conflict; the message starts with `stale_supersedes`. The writer re-reads and retries."""
    PREFIX = "stale_supersedes"


class OcrPending(BoundaryError):
    code, http_status = "ocr_pending", 409


class RateLimited(BoundaryError):
    code, http_status, retryable = "rate_limited", 429, True


class UpstreamError(BoundaryError):
    code, http_status, retryable = "upstream_error", 502, True
