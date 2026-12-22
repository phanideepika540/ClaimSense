"""Typed errors that mirror ErrorBody codes in contracts.md. Nothing else crosses the seam.

Source: contracts.md "Errors on every endpoint use ErrorBody {code, message, request_id}" (401, 403, 404, 409,
409 ocr_pending, 429, 5xx). `retryable` marks the transient ones that R7 allows to be retried.
"""
from __future__ import annotations


class BoundaryError(Exception):
    """Base error: a wire code, an HTTP status, whether a retry may help, and a message cut to 300 characters."""
    code = "upstream_error"
    http_status = 502
    retryable = False

    def __init__(self, message: str = ""):
        super().__init__(message or self.code)
        self.message = (message or self.code)[:300]


class Unauthenticated(BoundaryError):
    """401: missing, bad or expired token, or an unknown user (architecture.md flow 2)."""
    code, http_status = "unauthenticated", 401


class Forbidden(BoundaryError):
    """403. A refusal carries NO claim fields: callers must not put record data in the message.
    Source: contracts.md "Access check first"; success-criteria.md guardrail 1."""
    code, http_status = "forbidden", 403


class NotFound(BoundaryError):
    """404: the claim, policy, document or recommendation doesn't exist."""
    code, http_status = "not_found", 404


class Conflict(BoundaryError):
    """409: the write clashes with what is stored (same key, different body: R3; not latest / already decided: R10)."""
    code, http_status = "conflict", 409


class StaleSupersedes(Conflict):
    """R8: the write's `supersedes` is no longer the claim's latest recommendation (a concurrent run won).
    Same wire code as any conflict; the message starts with `stale_supersedes`. The writer re-reads and retries."""
    PREFIX = "stale_supersedes"


class ValidationFailed(BoundaryError):
    """The request broke a contract rule (e.g. R11). Nothing was written."""
    code, http_status = "validation_error", 422


class OcrPending(BoundaryError):
    """409: the document's text isn't available because OCR isn't Completed. contracts.md section 3;
    DECISIONS.md 2026-11-17 "Pending-OCR documents are treated as missing evidence"; CHARTER.md top risks."""
    code, http_status = "ocr_pending", 409


class RateLimited(BoundaryError):
    """429: the client system is throttling us. Retryable (contracts.md R7)."""
    code, http_status, retryable = "rate_limited", 429, True


class UpstreamError(BoundaryError):
    """5xx or a connection failure. Retryable (contracts.md R7)."""
    code, http_status, retryable = "upstream_error", 502, True
