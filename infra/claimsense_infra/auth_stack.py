"""Cognito user pool for the ClaimSense pilot (DECISIONS.md 2026-12-22).

What the app expects (src/claimsense/access/tokens.py):
  - ACCESS tokens, RS256, from this pool and this app client
  - `username` claim = the claim's assigned_adjuster (alice, carol, ...)
  - `cognito:groups` = adjuster | claims_manager | siu  -> roles

Choices made here:
  - Admin-created users only (no self sign-up); synthetic pilot users from pilot_users.json, no email sent.
  - MFA off for the synthetic pilot; turn on before production (DECISIONS.md "Revisit when").
  - Public app client (no secret): the console is a browser page, so it uses auth code + PKCE.
    USER_PASSWORD_AUTH is also on, for scripts/two_user_test.py only.
  - No passwords in code. After deploy, set each one with admin-set-user-password (BUILD.md).
  - RemovalPolicy.DESTROY: a lab account; the pool holds only synthetic users.
"""
from __future__ import annotations

import json
from pathlib import Path

from aws_cdk import Aws, CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_cognito as cognito
from constructs import Construct

USERS_FILE = Path(__file__).resolve().parent.parent / "pilot_users.json"
GROUPS = {
    "adjuster": "May view and decide claims assigned to them",
    "claims_manager": "May view any claim and decide on any claim",
    "siu": "Special investigations: may view any claim",
}


def pilot_users() -> dict[str, str]:
    """username -> group, from pilot_users.json."""
    return json.loads(USERS_FILE.read_text(encoding="utf-8"))["users"]


class AuthStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        callback_urls = [u.strip() for u in
                         (self.node.try_get_context("callback_urls") or "http://localhost:8000/").split(",")
                         if u.strip()]
        domain_prefix = self.node.try_get_context("domain_prefix") or f"claimsense-{Aws.ACCOUNT_ID}"

        pool = cognito.UserPool(
            self, "Pool",
            user_pool_name="claimsense-pilot",
            self_sign_up_enabled=False,
            sign_in_aliases=cognito.SignInAliases(username=True),
            sign_in_case_sensitive=False,
            mfa=cognito.Mfa.OFF,
            password_policy=cognito.PasswordPolicy(
                min_length=12, require_lowercase=True, require_uppercase=True,
                require_digits=True, require_symbols=True,
                temp_password_validity=Duration.days(3)),
            account_recovery=cognito.AccountRecovery.NONE,
            deletion_protection=False,
            removal_policy=RemovalPolicy.DESTROY,
        )

        domain = pool.add_domain(
            "HostedLogin",
            cognito_domain=cognito.CognitoDomainOptions(domain_prefix=domain_prefix),
        )

        client = pool.add_client(
            "Console",
            user_pool_client_name="claimsense-console",
            generate_secret=False,
            auth_flows=cognito.AuthFlow(user_password=True, user_srp=True),
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(authorization_code_grant=True),
                scopes=[cognito.OAuthScope.OPENID],
                callback_urls=callback_urls,
                logout_urls=callback_urls,
            ),
            supported_identity_providers=[cognito.UserPoolClientIdentityProvider.COGNITO],
            prevent_user_existence_errors=True,
            enable_token_revocation=True,
            access_token_validity=Duration.hours(1),
            id_token_validity=Duration.hours(1),
            refresh_token_validity=Duration.days(1),
        )

        groups = {
            name: cognito.CfnUserPoolGroup(self, f"Group-{name}", user_pool_id=pool.user_pool_id,
                                           group_name=name, description=desc)
            for name, desc in GROUPS.items()
        }

        for username, group in pilot_users().items():
            if group not in groups:
                raise ValueError(f"{username}: unknown group {group!r}")
            user = cognito.CfnUserPoolUser(
                self, f"User-{username}",
                user_pool_id=pool.user_pool_id,
                username=username,
                message_action="SUPPRESS",      # no invitation email; the password is set by an admin
            )
            link = cognito.CfnUserPoolUserToGroupAttachment(
                self, f"Member-{username}",
                user_pool_id=pool.user_pool_id, username=username, group_name=group,
            )
            link.node.add_dependency(user, groups[group])

        # Copy these into .env (BUILD.md "Sign-in: dev tokens or Cognito").
        CfnOutput(self, "CognitoRegion", value=Aws.REGION)
        CfnOutput(self, "CognitoUserPoolId", value=pool.user_pool_id)
        CfnOutput(self, "CognitoClientId", value=client.user_pool_client_id)
        CfnOutput(self, "CognitoDomain", value=domain.base_url())
