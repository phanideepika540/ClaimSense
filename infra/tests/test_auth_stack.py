"""Checks on the synthesized Cognito template (no AWS account needed).

    cd infra && python -m pytest tests -q
"""
import sys
from pathlib import Path

import aws_cdk as cdk
from aws_cdk.assertions import Match, Template

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from claimsense_infra.auth_stack import GROUPS, AuthStack, pilot_users  # noqa: E402


def _template(**context) -> Template:
    app = cdk.App(context=context)
    return Template.from_stack(AuthStack(app, "T", env=cdk.Environment(region="us-east-1")))


def test_pool_is_admin_only_mfa_off_strong_passwords():
    t = _template()
    t.has_resource_properties("AWS::Cognito::UserPool", {
        "MfaConfiguration": "OFF",
        "AdminCreateUserConfig": {"AllowAdminCreateUserOnly": True},
        "UsernameConfiguration": {"CaseSensitive": False},
        "Policies": {"PasswordPolicy": Match.object_like({"MinimumLength": 12, "RequireSymbols": True})},
    })


def test_console_client_is_public_pkce_code_flow_localhost():
    t = _template()
    t.has_resource_properties("AWS::Cognito::UserPoolClient", {
        "GenerateSecret": False,
        "AllowedOAuthFlows": ["code"],
        "AllowedOAuthFlowsUserPoolClient": True,
        "AllowedOAuthScopes": ["openid"],
        "CallbackURLs": ["http://localhost:8000/"],
        "LogoutURLs": ["http://localhost:8000/"],
        "SupportedIdentityProviders": ["COGNITO"],
        "ExplicitAuthFlows": Match.array_with(["ALLOW_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"]),
        "PreventUserExistenceErrors": "ENABLED",
    })


def test_callback_urls_come_from_context():
    t = _template(callback_urls="http://localhost:8000/, https://claimsense.example.com/")
    t.has_resource_properties("AWS::Cognito::UserPoolClient", {
        "CallbackURLs": ["http://localhost:8000/", "https://claimsense.example.com/"]})


def test_groups_users_and_memberships():
    t = _template()
    users = pilot_users()
    t.resource_count_is("AWS::Cognito::UserPoolGroup", len(GROUPS))
    t.resource_count_is("AWS::Cognito::UserPoolUser", len(users))
    t.resource_count_is("AWS::Cognito::UserPoolUserToGroupAttachment", len(users))
    t.has_resource_properties("AWS::Cognito::UserPoolUserToGroupAttachment",
                              {"Username": "carol", "GroupName": "adjuster"})
    t.has_resource_properties("AWS::Cognito::UserPoolUser",
                              {"Username": "alice", "MessageAction": "SUPPRESS"})
    # each membership is created after its user and its group exist
    for link in t.find_resources("AWS::Cognito::UserPoolUserToGroupAttachment").values():
        deps = link.get("DependsOn", [])
        assert any(d.startswith("User") for d in deps) and any(d.startswith("Group") for d in deps), deps


def test_no_password_in_template():
    users = _template().find_resources("AWS::Cognito::UserPoolUser")
    assert users and all("TemporaryPassword" not in u["Properties"] for u in users.values())


def test_outputs_for_env():
    outs = _template().find_outputs("*")
    assert {"CognitoRegion", "CognitoUserPoolId", "CognitoClientId", "CognitoDomain"} <= set(outs)
