"""Dev identity tokens (HS256), used when CLAIMSENSE_AUTH=dev (CI, evals, local runs).

The co-pilot calls the client systems AS the requesting user: the user's token is forwarded on
every call (no standing service account). With CLAIMSENSE_AUTH=cognito the token is the user's
Cognito access token instead (RS256, checked against the pool's JWKS in tokens.py), and these dev
tokens are refused (DECISIONS.md 2026-12-22).

Source: contracts.md "Caller identity" (calls are made as the requesting user, no standing service account);
architecture.md flows 1-3 (Cognito JWT, auth on every route, the boundary re-checks the token).
"""
from __future__ import annotations

import os
import time

import jwt

DEV_JWT_SECRET = os.environ.get("DEV_JWT_SECRET", "claimsense-dev-only-secret-not-for-production")
AUDIENCE = "claimsense-client-systems"
ISSUER = "claimsense-dev-idp"


def mint(user: str, roles: list[str] | tuple[str, ...], ttl_s: int = 3600) -> str:
    """Create a signed dev token for `user` with their roles, valid for ttl_s seconds (default 1 hour)."""
    now = int(time.time())
    return jwt.encode({"sub": user, "roles": list(roles), "iss": ISSUER, "aud": AUDIENCE,
                       "iat": now, "exp": now + ttl_s}, DEV_JWT_SECRET, algorithm="HS256")


def verify(token: str) -> dict:
    """Check a dev token's signature, audience, issuer and expiry, and return its claims (sub, roles, ...).
    Raises if any check fails; callers turn that into 401 (architecture.md flow 2)."""
    return jwt.decode(token, DEV_JWT_SECRET, algorithms=["HS256"], audience=AUDIENCE, issuer=ISSUER)


if __name__ == "__main__":        # python -m claimsense.access.dev_tokens carol   -> paste into Swagger's Authorize
    import sys
    from .identity import DEV_DIRECTORY
    who = sys.argv[1] if len(sys.argv) > 1 else "carol"
    if who not in DEV_DIRECTORY:
        sys.exit(f"unknown dev user {who!r}; one of: {', '.join(DEV_DIRECTORY)}")
    print(mint(who, DEV_DIRECTORY[who]))
