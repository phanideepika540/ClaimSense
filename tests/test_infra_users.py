"""The Cognito pilot users (infra/pilot_users.json) must be the same people, with the same roles, as the
dev users the tests and evals use (identity.DEV_DIRECTORY). Otherwise a claim's assigned_adjuster could have
no Cognito login, or a Cognito user could get a role nobody tested."""
import json
from pathlib import Path

from claimsense.access.identity import DEV_DIRECTORY
from claimsense.access.tokens import KNOWN_ROLES

USERS = json.loads((Path(__file__).resolve().parent.parent / "infra" / "pilot_users.json")
                   .read_text(encoding="utf-8"))["users"]


def test_pilot_users_match_dev_directory():
    assert {u: [g] for u, g in USERS.items()} == DEV_DIRECTORY


def test_pilot_groups_are_roles_the_verifier_keeps():
    assert set(USERS.values()) <= set(KNOWN_ROLES)
