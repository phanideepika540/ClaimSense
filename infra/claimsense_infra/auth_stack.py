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
  - No passwords in code or in the template. Each user gets a random password generated into Secrets Manager
    (claimsense/pilot-users/<user>); a small inline Lambda (set_passwords_fn.py) sets it in Cognito during
    deploy. The deployer needs no Cognito admin rights (the lab user has none), only secret read to look one up.
  - RemovalPolicy.DESTROY: a lab account; the pool holds only synthetic users.
"""
from __future__ import annotations

import json
import string
from pathlib import Path

from aws_cdk import Aws, CfnOutput, CustomResource, Duration, RemovalPolicy, Stack
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_secretsmanager as secretsmanager
from constructs import Construct

USERS_FILE = Path(__file__).resolve().parent.parent / "pilot_users.json"
SETTER_CODE = Path(__file__).resolve().parent / "set_passwords_fn.py"
SECRET_PREFIX = "claimsense/pilot-users/"
# Cognito needs a symbol; keep only ones that are safe unquoted in .env files and shells.
PASSWORD_SYMBOLS = "-_.+"
EXCLUDED_CHARS = "".join(c for c in string.punctuation if c not in PASSWORD_SYMBOLS)
GROUPS = {
    "adjuster": "May view and decide claims assigned to them",
    "claims_manager": "May view any claim and decide on any claim",
    "siu": "Special investigations: may view any claim",
}


def pilot_users() -> dict[str, str]:
    """username -> group, from pilot_users.json."""
    return json.loads(USERS_FILE.read_text(encoding="utf-8"))["users"]


def console_client_options(name: str, callback_urls: list[str]) -> dict:
    """Settings for a console app client: public (a browser page, so no secret), auth code + PKCE via the hosted
    login, USER_PASSWORD_AUTH for the two-user test script, 1-hour access tokens, revocable."""
    return dict(
        user_pool_client_name=name,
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

        # Local console (compose on localhost). The AWS console gets its own client in ClaimSenseApp, whose
        # return address is the CloudFront URL; same pool, same users, same settings (console_client_options).
        client = pool.add_client("Console", **console_client_options("claimsense-console", callback_urls))
        self.pool, self.domain, self.local_client = pool, domain, client

        groups = {
            name: cognito.CfnUserPoolGroup(self, f"Group-{name}", user_pool_id=pool.user_pool_id,
                                           group_name=name, description=desc)
            for name, desc in GROUPS.items()
        }

        setter = lambda_.Function(
            self, "SetPasswordsFn",
            runtime=lambda_.Runtime.PYTHON_3_13,
            handler="index.handler",
            code=lambda_.Code.from_inline(SETTER_CODE.read_text(encoding="utf-8")),
            timeout=Duration.seconds(60),
            description="Sets ClaimSense pilot users' Cognito passwords from Secrets Manager (never logs them)",
        )
        setter.add_to_role_policy(iam.PolicyStatement(
            actions=["cognito-idp:AdminSetUserPassword"], resources=[pool.user_pool_arn]))

        users, entries = [], []
        for username, group in pilot_users().items():
            if group not in groups:
                raise ValueError(f"{username}: unknown group {group!r}")
            user = cognito.CfnUserPoolUser(
                self, f"User-{username}",
                user_pool_id=pool.user_pool_id,
                username=username,
                message_action="SUPPRESS",      # no invitation email; the password comes from the secret
            )
            link = cognito.CfnUserPoolUserToGroupAttachment(
                self, f"Member-{username}",
                user_pool_id=pool.user_pool_id, username=username, group_name=group,
            )
            link.node.add_dependency(user, groups[group])
            secret = secretsmanager.Secret(
                self, f"Password-{username}",
                secret_name=SECRET_PREFIX + username,
                description=f"Cognito password for ClaimSense pilot user {username} (synthetic)",
                generate_secret_string=secretsmanager.SecretStringGenerator(
                    password_length=24, require_each_included_type=True,
                    exclude_characters=EXCLUDED_CHARS, include_space=False),
                removal_policy=RemovalPolicy.DESTROY,
            )
            secret.grant_read(setter)
            users.append(user)
            entries.append({"Username": username, "SecretArn": secret.secret_arn})

        passwords = CustomResource(
            self, "PilotPasswords",
            service_token=setter.function_arn,
            resource_type="Custom::PilotPasswords",
            properties={"UserPoolId": pool.user_pool_id, "Users": entries},
        )
        passwords.node.add_dependency(*users)

        # Copy these into .env (BUILD.md "Sign-in: dev tokens or Cognito").
        CfnOutput(self, "CognitoRegion", value=Aws.REGION)
        CfnOutput(self, "CognitoUserPoolId", value=pool.user_pool_id)
        CfnOutput(self, "CognitoClientId", value=client.user_pool_client_id)
        CfnOutput(self, "CognitoDomain", value=domain.base_url())
        CfnOutput(self, "PasswordSecrets", value=SECRET_PREFIX + "<user>",
                  description="aws secretsmanager get-secret-value --secret-id claimsense/pilot-users/carol "
                              "--query SecretString --output text")
