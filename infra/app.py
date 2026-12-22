"""ClaimSense infrastructure (AWS CDK, Python).

Stacks so far:
  ClaimSenseAuth - Cognito user pool for the pilot (DECISIONS.md 2026-12-22)

    cd infra
    pip install -r requirements.txt
    cdk bootstrap                  # once per account + region
    cdk deploy ClaimSenseAuth

Context (cdk.json, or -c on the command line):
  callback_urls  comma-separated sign-in return URLs. Default http://localhost:8000/ ; add the ALB URL in M4.
  domain_prefix  hosted-login prefix. Default claimsense-<account id> (must be unique in the region).
"""
import aws_cdk as cdk

from claimsense_infra.auth_stack import AuthStack

REGION = "us-east-1"

app = cdk.App()
AuthStack(
    app, "ClaimSenseAuth",
    env=cdk.Environment(region=REGION),
    description="ClaimSense pilot: Cognito user pool, console app client, groups and synthetic users",
)
cdk.Tags.of(app).add("Project", "ClaimSense")
app.synth()
