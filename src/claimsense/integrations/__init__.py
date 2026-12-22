"""Adapters to the three client systems (claims, policy, documents): fixture (in-process) or HTTP.
Source: M1 integrations.md; contracts.md sections 1-3."""
from .base import ClientSystems
from .errors import (BoundaryError, Conflict, Forbidden, NotFound, OcrPending, RateLimited,
                     StaleSupersedes, Unauthenticated, UpstreamError, ValidationFailed)
from .fixture_backend import FixtureClientSystems, load_fixture_universe
from .http_backend import HttpClientSystems

__all__ = ["ClientSystems", "FixtureClientSystems", "HttpClientSystems", "load_fixture_universe",
           "BoundaryError", "Conflict", "Forbidden", "NotFound", "OcrPending", "RateLimited", "StaleSupersedes",
           "Unauthenticated", "UpstreamError", "ValidationFailed"]
