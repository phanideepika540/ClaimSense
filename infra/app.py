"""ClaimSense infrastructure (AWS CDK, Python), region us-east-1.

Stacks:
  ClaimSenseAuth - Cognito user pool, local console client, groups, pilot users (DECISIONS.md 2026-12-22)
  ClaimSenseApp  - the three services on ECS Fargate, private ALB, CloudFront (HTTPS), DynamoDB audit table,
                   the AWS console's Cognito client. Depends on ClaimSenseAuth.

    cd infra
    pip install -r requirements.txt
    cdk bootstrap                  # once per account + region
    cdk deploy --all               # builds the Docker image (needs Docker), then both stacks

Context (cdk.json, or -c on the command line):
  callback_urls           local console return URLs (ClaimSenseAuth). Default http://localhost:8000/
  domain_prefix           hosted-login prefix. Default claimsense-<account id>
  brain                   mock | openai for the AWS claimsense service. Default mock
  cloudfront_prefix_list  CloudFront origin-facing prefix list id. Default: the us-east-1 one
"""
import aws_cdk as cdk

from claimsense_infra.app_stack import AppStack
from claimsense_infra.auth_stack import AuthStack

REGION = "us-east-1"
ENV = cdk.Environment(region=REGION)

app = cdk.App()
auth = AuthStack(
    app, "ClaimSenseAuth", env=ENV,
    description="ClaimSense pilot: Cognito user pool, console app client, groups and synthetic users",
)
AppStack(
    app, "ClaimSenseApp", auth=auth, env=ENV,
    description="ClaimSense pilot: Fargate services, private ALB, CloudFront, DynamoDB audit",
)
cdk.Tags.of(app).add("Project", "ClaimSense")
app.synth()
