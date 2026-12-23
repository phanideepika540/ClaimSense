"""ClaimSense infrastructure (AWS CDK, Python), region us-east-1.

Stacks:
  ClaimSenseAuth - Cognito user pool, local console client, groups, pilot users (DECISIONS.md 2026-12-22)
  ClaimSenseCi   - ECR repository `claimsense` + the GitHub Actions role (OIDC, main branch only) that pushes to it
                   after the eval gate passes
  ClaimSenseApp  - the three services on ECS Fargate, private ALB, CloudFront (HTTPS), DynamoDB audit table,
                   the AWS console's Cognito client. Depends on ClaimSenseAuth.

    cd infra
    pip install -r requirements.txt
    cdk bootstrap                                   # once per account + region
    cdk deploy ClaimSenseCi                         # once: ECR repo + CI role
    cdk deploy ClaimSenseApp -c image_tag=<sha>     # run an image CI pushed (gated)
    cdk deploy ClaimSenseApp                        # or build from this checkout (needs Docker; not gated)

Context (cdk.json, or -c on the command line):
  callback_urls           local console return URLs (ClaimSenseAuth). Default http://localhost:8000/
  domain_prefix           hosted-login prefix. Default claimsense-<account id>
  brain                   mock | openai for the AWS claimsense service. Default mock
  cloudfront_prefix_list  CloudFront origin-facing prefix list id. Default: the us-east-1 one
  image_tag               ClaimSenseApp runs claimsense:<image_tag> from the CI repository instead of building
  alarm_email             email address subscribed to the alarm topic claimsense-alarms (ClaimSenseApp). Optional
  github_repo             owner/name shown in the CI role's description (ClaimSenseCi). Default phanideepika540/ClaimSense
  github_subject_repo     owner@id/name@id that GitHub's OIDC token names; only its main branch may push.
                          Default phanideepika540@207281702/ClaimSense@1492084030
  github_oidc_provider_arn  reuse the account's existing GitHub OIDC provider instead of creating one
"""
import aws_cdk as cdk

from claimsense_infra.app_stack import AppStack
from claimsense_infra.auth_stack import AuthStack
from claimsense_infra.ci_stack import CiStack

REGION = "us-east-1"
ENV = cdk.Environment(region=REGION)

app = cdk.App()
auth = AuthStack(
    app, "ClaimSenseAuth", env=ENV,
    description="ClaimSense pilot: Cognito user pool, console app client, groups and synthetic users",
)
ci = CiStack(
    app, "ClaimSenseCi", env=ENV,
    description="ClaimSense CI: ECR repository and the GitHub Actions role that pushes to it after the eval gate",
)
AppStack(
    app, "ClaimSenseApp", auth=auth, ci_repository=ci.repository, env=ENV,
    description="ClaimSense pilot: Fargate services, private ALB, CloudFront, DynamoDB audit",
)
cdk.Tags.of(app).add("Project", "ClaimSense")
app.synth()
