"""Checks on the synthesized ClaimSenseApp template (no AWS account, no Docker build needed).

The security promises are tested, not just "it synthesizes": who may talk to whom, no public load balancer,
append-only audit, no client URLs or audit table in the claimsense container, HTTPS only, nothing cached.
"""
import json
import sys
from pathlib import Path

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Match, Template

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from claimsense_infra.app_stack import (  # noqa: E402
    CLOUDFRONT_MAX_WAIT_S, CLOUDFRONT_PREFIX_LIST_US_EAST_1, MODEL_TIMEOUT_S, AppStack)
from claimsense_infra.auth_stack import AuthStack  # noqa: E402

CACHING_DISABLED = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"            # AWS managed policy ids
ALL_VIEWER_EXCEPT_HOST = "b689b0a8-53d0-40ab-baf2-68738e2966ac"


@pytest.fixture(scope="module")
def stacks():
    app = cdk.App()
    env = cdk.Environment(region="us-east-1")
    auth = AuthStack(app, "Auth", env=env)
    appstack = AppStack(app, "App", auth=auth, env=env)
    return Template.from_stack(appstack), Template.from_stack(auth)


@pytest.fixture(scope="module")
def t(stacks):
    return stacks[0]


def _sg_id(t, description_start):
    [(lid, _)] = [(k, v) for k, v in t.find_resources("AWS::EC2::SecurityGroup").items()
                  if v["Properties"]["GroupDescription"].startswith(description_start)]
    return lid


def _ingress(t, lid):
    """Every ingress rule that targets security group `lid`, inline or as separate resources."""
    rules = list(t.find_resources("AWS::EC2::SecurityGroup")[lid]["Properties"].get("SecurityGroupIngress", []))
    for r in t.find_resources("AWS::EC2::SecurityGroupIngress").values():
        p = r["Properties"]
        if p["GroupId"] == {"Fn::GetAtt": [lid, "GroupId"]}:
            rules.append(p)
    return rules


def _source(rule):
    if "SourceSecurityGroupId" in rule:
        return rule["SourceSecurityGroupId"]["Fn::GetAtt"][0]
    return rule.get("SourcePrefixListId") or rule.get("CidrIp") or rule.get("CidrIpv6")


def _containers(t):
    out = {}
    for td in t.find_resources("AWS::ECS::TaskDefinition").values():
        for c in td["Properties"]["ContainerDefinitions"]:
            out[c["Name"]] = c
    return out


def _env(container):
    return {e["Name"]: e["Value"] for e in container.get("Environment", [])}


# ---------------------------------------------------------------------- network: compose's two networks as SGs
def test_no_nat_gateway_and_load_balancer_is_internal(t):
    t.resource_count_is("AWS::EC2::NatGateway", 0)
    t.has_resource_properties("AWS::ElasticLoadBalancingV2::LoadBalancer", {"Scheme": "internal"})


def test_alb_admits_only_cloudfront(t):
    alb = _sg_id(t, "ClaimSense ALB")
    assert {_source(r) for r in _ingress(t, alb)} == {CLOUDFRONT_PREFIX_LIST_US_EAST_1}
    assert all(r.get("FromPort") == 80 for r in _ingress(t, alb))


def test_each_service_admits_only_the_hop_before_it(t):
    alb, app, boundary, clients = (_sg_id(t, d) for d in
                                   ("ClaimSense ALB", "claimsense:", "boundary:", "client-systems:"))
    assert {_source(r) for r in _ingress(t, app)} == {alb}
    assert {_source(r) for r in _ingress(t, boundary)} == {app}
    assert {_source(r) for r in _ingress(t, clients)} == {boundary}          # claimsense cannot reach them
    assert {(r["FromPort"], r["ToPort"]) for r in _ingress(t, clients)} == {(8101, 8103)}


def test_nothing_admits_the_internet(t):
    for lid in t.find_resources("AWS::EC2::SecurityGroup"):
        assert not any(_source(r) in ("0.0.0.0/0", "::/0") for r in _ingress(t, lid)), lid


# ---------------------------------------------------------------------- services
def test_three_services_one_image_cognito_only_dev_off(t):
    c = _containers(t)
    assert set(c) == {"claimsense", "boundary", "client-systems"}
    assert len({json.dumps(x["Image"], sort_keys=True) for x in c.values()}) == 1
    for name, x in c.items():
        e = _env(x)
        assert e["CLAIMSENSE_AUTH"] == "cognito" and e["CLAIMSENSE_DEV_ENDPOINTS"] == "false", name


def test_only_the_boundary_holds_client_urls_and_the_audit_table(t):
    c = _containers(t)
    app, boundary = _env(c["claimsense"]), _env(c["boundary"])
    assert not any(k.endswith("_API_URL") or k == "CLAIMSENSE_AUDIT_TABLE" for k in app)
    assert app["CLAIMSENSE_BOUNDARY_URL"] == "http://boundary.claimsense.local:8200"
    assert boundary["CLAIMS_API_URL"] == "http://client-systems.claimsense.local:8101"
    assert "CLAIMSENSE_AUDIT_TABLE" in boundary and boundary["CLAIMSENSE_BACKEND"] == "http"


def test_openai_key_is_a_secret_not_an_env_value(t):
    c = _containers(t)["claimsense"]
    assert "OPENAI_API_KEY" not in _env(c)
    assert [s["Name"] for s in c["Secrets"]] == ["OPENAI_API_KEY"]
    assert _env(c)["CLAIMSENSE_BRAIN"] == "mock"                       # default: no model spend on first deploy


def test_model_gives_up_before_cloudfront_does(t):
    assert int(_env(_containers(t)["claimsense"])["MODEL_TIMEOUT_S"]) == MODEL_TIMEOUT_S < CLOUDFRONT_MAX_WAIT_S


def test_tasks_have_health_checks_and_logs(t):
    for name, x in _containers(t).items():
        assert "/health" in " ".join(x["HealthCheck"]["Command"]), name
        assert x["LogConfiguration"]["LogDriver"] == "awslogs", name


def test_service_discovery_names(t):
    names = {s["Properties"]["Name"] for s in t.find_resources("AWS::ServiceDiscovery::Service").values()}
    assert names == {"boundary", "client-systems"}
    t.has_resource_properties("AWS::ServiceDiscovery::PrivateDnsNamespace", {"Name": "claimsense.local"})


# ---------------------------------------------------------------------- audit: append-only DynamoDB
def test_audit_table_shape_and_retention(t):
    tables = t.find_resources("AWS::DynamoDB::Table")
    [(_, table)] = tables.items()
    assert table["DeletionPolicy"] == "Retain"
    p = table["Properties"]
    assert p["KeySchema"] == [{"AttributeName": "request_id", "KeyType": "HASH"},
                              {"AttributeName": "sk", "KeyType": "RANGE"}]
    assert p["PointInTimeRecoverySpecification"]["PointInTimeRecoveryEnabled"] is True
    [gsi] = p["GlobalSecondaryIndexes"]
    assert gsi["IndexName"] == "by_claim" and gsi["Projection"]["ProjectionType"] == "KEYS_ONLY"


def test_audit_index_name_matches_the_app():
    root = Path(__file__).resolve().parents[2]
    assert 'CLAIM_INDEX = "by_claim"' in (root / "src/claimsense/access/audit.py").read_text(encoding="utf-8")


def test_nobody_may_update_or_delete_audit_rows(t):
    actions = []
    for pol in t.find_resources("AWS::IAM::Policy").values():
        for st in pol["Properties"]["PolicyDocument"]["Statement"]:
            a = st["Action"]
            actions += a if isinstance(a, list) else [a]
    dynamo = {a for a in actions if a.startswith("dynamodb:")}
    assert dynamo == {"dynamodb:PutItem", "dynamodb:Query"}


# ---------------------------------------------------------------------- CloudFront + Cognito
def test_cloudfront_https_only_no_cache_keeps_authorization(t):
    t.has_resource_properties("AWS::CloudFront::Distribution", {"DistributionConfig": Match.object_like({
        "DefaultCacheBehavior": Match.object_like({
            "ViewerProtocolPolicy": "redirect-to-https",
            "CachePolicyId": CACHING_DISABLED,
            "OriginRequestPolicyId": ALL_VIEWER_EXCEPT_HOST,
            "AllowedMethods": Match.array_with(["GET", "POST"]),
        })})})


def test_cloudfront_reaches_the_alb_privately(t):
    t.resource_count_is("AWS::CloudFront::VpcOrigin", 1)
    dist = next(iter(t.find_resources("AWS::CloudFront::Distribution").values()))
    [origin] = dist["Properties"]["DistributionConfig"]["Origins"]
    assert "VpcOriginConfig" in origin and "CustomOriginConfig" not in origin
    assert origin["VpcOriginConfig"]["OriginReadTimeout"] == CLOUDFRONT_MAX_WAIT_S


def test_aws_console_client_returns_to_the_cloudfront_url(t):
    t.has_resource_properties("AWS::Cognito::UserPoolClient", {
        "ClientName": "claimsense-console-aws",
        "GenerateSecret": False,
        "AllowedOAuthFlows": ["code"],
        "CallbackURLs": [{"Fn::Join": ["", ["https://", {"Fn::GetAtt": [Match.any_value(), "DomainName"]}, "/"]]}],
        "ExplicitAuthFlows": Match.array_with(["ALLOW_USER_PASSWORD_AUTH"]),
    })


def test_local_console_client_is_unchanged(stacks):
    """The refactor must not replace the deployed local client (its id is in developers' .env files)."""
    _, auth = stacks
    clients = auth.find_resources("AWS::Cognito::UserPoolClient")
    assert any(k.startswith("PoolConsole") for k in clients), list(clients)
    auth.has_resource_properties("AWS::Cognito::UserPoolClient", {"ClientName": "claimsense-console",
                                                                  "CallbackURLs": ["http://localhost:8000/"]})


def test_outputs(t):
    assert {"ConsoleUrl", "AuditTableName", "CloudConsoleClientId", "OpenAIKeySecret", "DashboardUrl",
            "AlarmTopicArn"} <= set(t.find_outputs("*"))


# ---------------------------------------------------------------------------------------------- monitoring
def _alarms(t):
    return {a["Properties"]["AlarmName"]: a["Properties"] for a in t.find_resources("AWS::CloudWatch::Alarm").values()}


def test_four_alarms_all_notify_the_topic(t):
    alarms = _alarms(t)
    assert set(alarms) == {"claimsense-assess-p95", "claimsense-5xx-rate", "claimsense-fallback-rate",
                           "claimsense-no-healthy-app"}
    [topic] = t.find_resources("AWS::SNS::Topic")
    for name, a in alarms.items():
        assert a["AlarmActions"] == [{"Ref": topic}] and a["OKActions"] == [{"Ref": topic}], name
    t.resource_count_is("AWS::SNS::Subscription", 0)          # email only with -c alarm_email


def test_p95_alarm_sits_under_the_model_cap(t):
    a = _alarms(t)["claimsense-assess-p95"]
    assert a["Threshold"] < MODEL_TIMEOUT_S * 1000
    assert (a["Namespace"], a["MetricName"], a["ExtendedStatistic"]) == ("ClaimSense", "AssessLatencyMs", "p95")
    assert a["Dimensions"] == [{"Name": "Service", "Value": "claimsense"}]


def test_rate_alarms_thresholds(t):
    alarms = _alarms(t)
    assert alarms["claimsense-5xx-rate"]["Threshold"] == 2
    assert alarms["claimsense-fallback-rate"]["Threshold"] == 5
    assert alarms["claimsense-no-healthy-app"]["ComparisonOperator"] == "LessThanThreshold"
    assert alarms["claimsense-no-healthy-app"]["TreatMissingData"] == "breaching"


def test_metric_names_match_the_app():
    """The alarms read what src/claimsense/metrics.py writes."""
    root = Path(__file__).resolve().parents[2]
    src = (root / "src/claimsense/metrics.py").read_text(encoding="utf-8")
    for needle in ('NAMESPACE = "ClaimSense"', 'SERVICE = "claimsense"', '"AssessLatencyMs"', '"Assessments"',
                   '"GuardFallbacks"'):
        assert needle in src, needle


def test_only_claimsense_emits_metrics_and_dashboard_exists(t):
    c = _containers(t)
    assert _env(c["claimsense"])["CLAIMSENSE_METRICS"] == "emf"
    assert "CLAIMSENSE_METRICS" not in _env(c["boundary"])
    t.has_resource_properties("AWS::CloudWatch::Dashboard", {"DashboardName": "ClaimSense"})


def test_alarm_email_subscribes():
    app = cdk.App(context={"alarm_email": "ops@example.com"})
    env = cdk.Environment(region="us-east-1")
    t = Template.from_stack(AppStack(app, "App", auth=AuthStack(app, "Auth", env=env), env=env))
    t.has_resource_properties("AWS::SNS::Subscription", {"Protocol": "email", "Endpoint": "ops@example.com"})
