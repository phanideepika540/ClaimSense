"""Who is asking.

M3: a dev directory of the synthetic users (adjusters from the fixtures + two elevated-role
users used by the eval role controls). M4 replaces `resolve_caller` with Cognito JWT
verification (signature, issuer, audience, expiry) and reads roles from `cognito:groups`.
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
    user: str
    roles: tuple[Role, ...]
    request_id: str = field(default_factory=lambda: "req-" + uuid.uuid4().hex[:16])
    token: str = ""                       # M4: the user's own JWT, forwarded to client systems


def resolve_caller(user: str | None, roles: list[Role] | None = None, request_id: str | None = None,
                   token: str = "") -> Caller:
    """PLACEHOLDER (M4: Cognito). Unknown or missing user -> 401, exactly as a bad token would."""
    if not user:
        raise Unauthenticated("missing identity")
    known = DEV_DIRECTORY.get(user)
    if known is None and not roles:
        raise Unauthenticated("unknown user")
    from .dev_tokens import mint
    r = tuple(roles or known)
    return Caller(user=user, roles=r, request_id=request_id or "req-" + uuid.uuid4().hex[:16],
                  token=token or mint(user, r))


def verify_jwt(token: str) -> Caller:  # pragma: no cover - M4
    raise NotImplementedError("M4: verify the Cognito JWT and map cognito:groups -> roles")
