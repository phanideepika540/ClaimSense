"""CI → ECR, behind the eval gate (architecture-v2.md flow 16; CHARTER.md section 8, M3 "eval gate blocks a failing
build").

What it creates:
  - ECR repository `claimsense`: tags are immutable (a commit tag always means the same image), scan on push, keeps
    the last 20 images.
  - GitHub's OIDC identity provider (or reuses one: -c github_oidc_provider_arn=...; an account has at most one per
    URL), so GitHub Actions gets short-lived AWS credentials. No AWS keys are stored in GitHub.
  - Role `claimsense-github-ci`: only the `main` branch of the one repository may assume it, and it may only push
    images to this one repository.

The workflow (.github/workflows/eval-gate.yml, job push-image) runs only after the gate job passes, on pushes to main,
and tags the image with the commit SHA. ClaimSenseApp then runs a gated image with -c image_tag=<sha>.
"""
from __future__ import annotations

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_ecr as ecr
from aws_cdk import aws_iam as iam
from constructs import Construct

GITHUB_OIDC_URL = "token.actions.githubusercontent.com"
DEFAULT_REPO = "phanideepika540/ClaimSense"
# GitHub's OIDC subject names the owner and repository with their numeric IDs (owner@id/name@id), as seen in
# CloudTrail. The IDs also mean a deleted-and-recreated repository of the same name cannot assume the role.
DEFAULT_SUBJECT_REPO = "phanideepika540@207281702/ClaimSense@1492084030"
PUSH_ACTIONS = ["ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
                "ecr:CompleteLayerUpload", "ecr:PutImage", "ecr:BatchGetImage", "ecr:DescribeImages"]


class CiStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)
        github_repo = self.node.try_get_context("github_repo") or DEFAULT_REPO
        subject_repo = self.node.try_get_context("github_subject_repo") or DEFAULT_SUBJECT_REPO
        existing_provider = self.node.try_get_context("github_oidc_provider_arn")

        self.repository = ecr.Repository(
            self, "Repository",
            repository_name="claimsense",
            image_tag_mutability=ecr.TagMutability.IMMUTABLE,
            image_scan_on_push=True,
            lifecycle_rules=[ecr.LifecycleRule(description="keep the last 20 images", max_image_count=20)],
            removal_policy=RemovalPolicy.DESTROY,
            empty_on_delete=True,
        )

        if existing_provider:
            provider_arn = existing_provider
        else:
            provider_arn = iam.CfnOIDCProvider(
                self, "GitHubOidc",
                url=f"https://{GITHUB_OIDC_URL}",
                client_id_list=["sts.amazonaws.com"],
            ).attr_arn

        role = iam.Role(
            self, "GitHubCiRole",
            role_name="claimsense-github-ci",
            description=f"GitHub Actions ({github_repo}, main only) may push images to ECR repo claimsense",
            max_session_duration=Duration.hours(1),
            assumed_by=iam.WebIdentityPrincipal(provider_arn, conditions={
                "StringEquals": {
                    f"{GITHUB_OIDC_URL}:aud": "sts.amazonaws.com",
                    f"{GITHUB_OIDC_URL}:sub": f"repo:{subject_repo}:ref:refs/heads/main",
                },
            }),
        )
        role.add_to_policy(iam.PolicyStatement(actions=["ecr:GetAuthorizationToken"], resources=["*"]))  # account-wide by design
        role.add_to_policy(iam.PolicyStatement(actions=PUSH_ACTIONS, resources=[self.repository.repository_arn]))

        CfnOutput(self, "CiRoleArn", value=role.role_arn,
                  description="GitHub repository variable AWS_CI_ROLE_ARN")
        CfnOutput(self, "EcrRepositoryUri", value=self.repository.repository_uri,
                  description="GitHub repository variable ECR_REPOSITORY_URI")
