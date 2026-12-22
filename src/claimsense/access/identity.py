"""Who is asking.

A dev directory of the synthetic users (adjusters from the fixtures + two elevated-role users used by the eval
role controls), used by the CLI, tests and evals (`resolve_caller` mints dev tokens). Services take the caller
from the bearer token instead (`caller_from_bearer`): a dev token, or in M4 a Cognito access token whose
`cognito:groups` become the roles (access/tokens.py).

Source: stakeholders.md "Entitlement model (input to M4)" (adjuster, claims_manager, siu); problem-statement.md
(the five fixture adjusters alice..eve); architecture.md flow 1 (roles travel in the token).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from ..integrations.errors import Unauthenticated

Role = str  # "adjuster" | "claims_manager" | "siu"

DEV_DIRECTORY: dict[str, list[Role]] = {
    "alice": ["adjuster"], "bob": ["adjuster"], "carol": ["adjuster"],
    "david": ["adjuster"], "eve": ["adjuster"],
    "cm_rivera": ["claims_manager"],      # role control (eval): may view any claim (assumption to confirm)
    "siu_okafor": ["siu"],
}


@dataclass(frozen=True)
class Caller:
    """The person making this request: user id, roles, a request id (sent as X-Request-Id and written to every
    audit record) and their token, which is forwarded to the client systems (contracts.md "Caller identity")."""
    user: str
    roles: tuple[Role, ...]
    request_id: str = field(default_factory=lambda: "req-" + uuid.uuid4().hex[:16])
    token: str = ""                       # M4: the user's own JWT, forwarded to client systems


def resolve_caller(user: str | None, roles: list[Role] | None = None, request_id: str | None = None,
                   token: str = "") -> Caller:
    """Turn a user name into a Caller with roles and a dev token. PLACEHOLDER (M4: Cognito).
    Unknown or missing user -> 401, exactly as a bad token would (architecture.md flow 2). `roles` lets the
    evals set role-control users (evals/README.md adv_leakage_direct: claims_manager, siu)."""
    if not user:
        raise Unauthenticated("missing identity")
    known = DEV_DIRECTORY.get(user)
    if known is None and not roles:
        raise Unauthenticated("unknown user")
    from .dev_tokens import mint
    r = tuple(roles or known)
    return Caller(user=user, roles=r, request_id=request_id or "req-" + uuid.uuid4().hex[:16],
                  token=token or mint(user, r))


def caller_from_bearer(authorization: str, request_id: str) -> Caller:
    """The one token check, shared by the API's auth gate and the boundary service's: parse
    `Authorization: Bearer <JWT>`, verify it (tokens.verify_token: dev HS256 or Cognito access token, per
    CLAIMSENSE_AUTH), and build the Caller from the token's own claims (never from anything else the request
    says). Raises Unauthenticated (-> 401).
    Source: architecture.md flow 2 (auth on every route) and flow 3 (the boundary re-checks the token);
    contracts.md "Caller identity"; DECISIONS.md 2026-12-22 "Cognito access tokens"."""
    import jwt
    from .tokens import verify_token
    if not authorization.startswith("Bearer "):
        raise Unauthenticated("missing bearer token")
    token = authorization[7:]
    try:
        claims = verify_token(token)
    except jwt.PyJWTError as e:
        raise Unauthenticated(f"invalid token: {type(e).__name__}") from None
    return Caller(user=claims["sub"], roles=tuple(claims["roles"]), request_id=request_id, token=token)
