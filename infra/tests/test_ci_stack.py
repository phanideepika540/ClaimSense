"""Checks on ClaimSenseCi (who may push, to what), the gated image path in ClaimSenseApp, and the workflow wiring."""
import sys
from pathlib import Path

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Match, Template

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from claimsense_infra.app_stack import AppStack  # noqa: E402
from claimsense_infra.auth_stack import AuthStack  # noqa: E402
from claimsense_infra.ci_stack import CiStack  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ENV = cdk.Environment(region="us-east-1")


def _ci(**context):
    app = cdk.App(context=context)
    return Template.from_stack(CiStack(app, "Ci", env=ENV))


def test_repository_tags_are_immutable_and_scanned():
    _ci().has_resource_properties("AWS::ECR::Repository", {
        "RepositoryName": "claimsense",
        "ImageTagMutability": "IMMUTABLE",
        "ImageScanningConfiguration": {"ScanOnPush": True},
        "LifecyclePolicy": Match.any_value(),
    })


def test_only_main_of_the_one_repo_may_assume_the_role():
    t = _ci()
    t.has_resource_properties("AWS::IAM::Role", {
        "RoleName": "claimsense-github-ci",
        "AssumeRolePolicyDocument": {"Statement": [Match.object_like({
            "Action": "sts:AssumeRoleWithWebIdentity",
            "Condition": {"StringEquals": {
                "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                "token.actions.githubusercontent.com:sub": "repo:phanideepika540@207281702/ClaimSense@1492084030:ref:refs/heads/main",
            }},
        })]},
    })


def test_role_can_only_push_to_this_repository():
    t = _ci()
    [policy] = t.find_resources("AWS::IAM::Policy").values()
    statements = policy["Properties"]["PolicyDocument"]["Statement"]
    star = [s for s in statements if s["Resource"] == "*"]
    assert [s["Action"] for s in star] == ["ecr:GetAuthorizationToken"]       # the one account-wide ECR call
    scoped = [s for s in statements if s["Resource"] != "*"]
    actions = {a for s in scoped for a in s["Action"]}
    assert "ecr:PutImage" in actions and not any(a.startswith(("iam:", "ecs:", "cloudformation:")) for a in actions)
    assert all(s["Resource"] == {"Fn::GetAtt": [Match.any_value(), "Arn"]} or "Fn::GetAtt" in s["Resource"]
               for s in scoped)


def test_oidc_provider_created_or_reused():
    _ci().has_resource_properties("AWS::IAM::OIDCProvider", {
        "Url": "https://token.actions.githubusercontent.com", "ClientIdList": ["sts.amazonaws.com"]})
    reused = _ci(github_oidc_provider_arn="arn:aws:iam::111122223333:oidc-provider/token.actions.githubusercontent.com")
    reused.resource_count_is("AWS::IAM::OIDCProvider", 0)


def _app(**context):
    app = cdk.App(context=context)
    auth = AuthStack(app, "Auth", env=ENV)
    ci = CiStack(app, "Ci", env=ENV)
    return Template.from_stack(AppStack(app, "App", auth=auth, ci_repository=ci.repository, env=ENV))


def test_image_tag_runs_the_gated_ci_image():
    t = _app(image_tag="abc123")
    images = {str(c["Image"]) for td in t.find_resources("AWS::ECS::TaskDefinition").values()
              for c in td["Properties"]["ContainerDefinitions"]}
    assert len(images) == 1 and "abc123" in images.pop()
    assert t.find_outputs("ImageSource")["ImageSource"]["Value"] == "ECR claimsense:abc123 (CI, gated)"


def test_without_image_tag_it_builds_and_says_not_gated():
    assert _app().find_outputs("ImageSource")["ImageSource"]["Value"] == "built during cdk deploy (not gated)"


def test_image_tag_without_ci_repository_is_refused():
    app = cdk.App(context={"image_tag": "abc123"})
    with pytest.raises(ValueError):
        AppStack(app, "App", auth=AuthStack(app, "Auth", env=ENV), env=ENV)


def test_workflow_pushes_only_after_the_gate_on_main():
    wf = (ROOT / ".github/workflows/eval-gate.yml").read_text(encoding="utf-8")
    job = wf.split("push-image:", 1)[1]
    assert "needs: gate" in job
    assert "github.ref == 'refs/heads/main'" in job and "github.event_name == 'push'" in job
    assert "id-token: write" in job and "aws-access-key-id" not in wf and "AWS_SECRET_ACCESS_KEY" not in wf
    assert '"$REPO:$GITHUB_SHA"' in job
