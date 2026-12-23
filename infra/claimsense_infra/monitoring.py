"""CloudWatch dashboard and alarms for the ClaimSense pilot (architecture-v2.md "CloudWatch"; base for the M5 drift
drill).

Sources of numbers:
  - claimsense prints one EMF line per assessment (src/claimsense/metrics.py): namespace ClaimSense, dimension
    Service=claimsense, metrics AssessLatencyMs, Assessments, GuardFallbacks.
  - the ALB's own metrics: requests, 5xx (from the targets and from the ALB itself), healthy targets.
  - ECS CPU / memory per service.

Alarms (all to one SNS topic; an email subscription only with -c alarm_email=...):
  assess-p95      p95 assessment latency > 45 s over 5 min. Model runs are capped at 50 s (CloudFront waits at most
                  60 s), so a p95 near 45 s means runs are about to time out into fallbacks. success-criteria.md #2
                  (p95 <= 120 s) is met while this alarm is quiet.
  5xx-rate        (target 5xx + ALB 5xx) / requests > 2% in 2 of 3 five-minute periods, once there are >= 20
                  requests (architecture.md v1 threshold).
  fallback-rate   guard fallbacks / assessments > 5% over 1 hour, once there are >= 10 assessments
                  (risk-register.md #2; DECISIONS.md 2026-12-03 "Revisit when").
  no-healthy-app  no healthy claimsense target behind the ALB for 2 minutes.
"""
from __future__ import annotations

from aws_cdk import Aws, CfnOutput, Duration
from aws_cdk import aws_cloudwatch as cw
from aws_cdk import aws_cloudwatch_actions as cw_actions
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_elasticloadbalancingv2 as elbv2
from aws_cdk import aws_logs as logs
from aws_cdk import aws_sns as sns
from aws_cdk import aws_sns_subscriptions as subs
from constructs import Construct

NAMESPACE = "ClaimSense"                 # must match claimsense.metrics.NAMESPACE
DIMENSIONS = {"Service": "claimsense"}   # must match claimsense.metrics.SERVICE
MODEL_CAP_MS = 50_000
P95_ALARM_MS = 45_000
FIVE_XX_RATE_PCT = 2
FALLBACK_RATE_PCT = 5


def app_metric(name: str, statistic: str, period: Duration = Duration.minutes(5)) -> cw.Metric:
    return cw.Metric(namespace=NAMESPACE, metric_name=name, dimensions_map=DIMENSIONS, statistic=statistic,
                     period=period)


class Monitoring(Construct):
    def __init__(self, scope: Construct, construct_id: str, *, alb: elbv2.ApplicationLoadBalancer,
                 target_group: elbv2.ApplicationTargetGroup, services: dict[str, ecs.FargateService],
                 app_log_group: logs.ILogGroup, alarm_email: str | None = None) -> None:
        super().__init__(scope, construct_id)
        self.topic = sns.Topic(self, "AlarmTopic", topic_name="claimsense-alarms", display_name="ClaimSense alarms")
        if alarm_email:
            self.topic.add_subscription(subs.EmailSubscription(alarm_email))
        action = cw_actions.SnsAction(self.topic)

        five = Duration.minutes(5)
        p50 = app_metric("AssessLatencyMs", "p50")
        p95 = app_metric("AssessLatencyMs", "p95")
        assessments = app_metric("Assessments", "Sum")
        fallbacks = app_metric("GuardFallbacks", "Sum")
        hourly_rate = cw.MathExpression(
            label="fallback rate % (1 h, >= 10 runs)", period=Duration.hours(1),
            expression="IF(n >= 10, 100 * FILL(fb, 0) / n, 0)",
            using_metrics={"n": app_metric("Assessments", "Sum", Duration.hours(1)),
                           "fb": app_metric("GuardFallbacks", "Sum", Duration.hours(1))})
        requests = alb.metrics.request_count(period=five, statistic="Sum")
        target_5xx = alb.metrics.http_code_target(elbv2.HttpCodeTarget.TARGET_5XX_COUNT, period=five, statistic="Sum")
        alb_5xx = alb.metrics.http_code_elb(elbv2.HttpCodeElb.ELB_5XX_COUNT, period=five, statistic="Sum")
        five_xx_rate = cw.MathExpression(
            label="5xx rate % (>= 20 requests)", period=five,
            expression="IF(req >= 20, 100 * (FILL(t5, 0) + FILL(e5, 0)) / req, 0)",
            using_metrics={"req": requests, "t5": target_5xx, "e5": alb_5xx})
        healthy = target_group.metrics.healthy_host_count(period=Duration.minutes(1), statistic="Minimum")

        def alarm(name: str, metric: cw.IMetric, threshold: float, description: str, *, periods: int = 1,
                  datapoints: int | None = None, op=cw.ComparisonOperator.GREATER_THAN_THRESHOLD,
                  missing=cw.TreatMissingData.NOT_BREACHING) -> cw.Alarm:
            a = cw.Alarm(self, name, alarm_name=f"claimsense-{name}", metric=metric, threshold=threshold,
                         evaluation_periods=periods, datapoints_to_alarm=datapoints or periods,
                         comparison_operator=op, treat_missing_data=missing, alarm_description=description)
            a.add_alarm_action(action)
            a.add_ok_action(action)
            return a

        self.alarms = [
            alarm("assess-p95", p95, P95_ALARM_MS,
                  "p95 assessment latency > 45 s (5 min). Model runs are capped at 50 s; near the cap they fall "
                  "back to the labelled ROUTE. Check the model's latency and the fallback widget."),
            alarm("5xx-rate", five_xx_rate, FIVE_XX_RATE_PCT,
                  "5xx > 2% of requests in 2 of 3 five-minute periods. Check the claimsense and boundary logs.",
                  periods=3, datapoints=2),
            alarm("fallback-rate", hourly_rate, FALLBACK_RATE_PCT,
                  "Guard fallbacks > 5% of assessments over 1 hour (risk-register.md #2). The 'Recent assessments' "
                  "widget lists the request ids; the audit table has each one's trail."),
            alarm("no-healthy-app", healthy, 1,
                  "No healthy claimsense task behind the load balancer for 2 minutes: the console is down.",
                  periods=2, op=cw.ComparisonOperator.LESS_THAN_THRESHOLD, missing=cw.TreatMissingData.BREACHING),
        ]

        self.dashboard = cw.Dashboard(self, "Dashboard", dashboard_name="ClaimSense",
                                      default_interval=Duration.hours(3))
        self.dashboard.add_widgets(cw.TextWidget(width=24, height=2, markdown=(
            "## ClaimSense pilot\n"
            f"Assessment p95 alarm at {P95_ALARM_MS // 1000} s (model cap {MODEL_CAP_MS // 1000} s; success "
            f"criterion p95 <= 120 s) · 5xx > {FIVE_XX_RATE_PCT}% · guard fallbacks > {FALLBACK_RATE_PCT}% per "
            "hour · no healthy app. Each assessment line carries its request_id: look it up in the audit table.")))
        self.dashboard.add_widgets(cw.AlarmStatusWidget(title="Alarms", alarms=self.alarms, width=24, height=3))
        self.dashboard.add_widgets(
            cw.GraphWidget(title="Assessment latency (ms)", width=12, left=[p50, p95],
                           left_annotations=[cw.HorizontalAnnotation(value=P95_ALARM_MS, label="p95 alarm"),
                                             cw.HorizontalAnnotation(value=MODEL_CAP_MS, label="model cap",
                                                                     color="#d62728")]),
            cw.GraphWidget(title="Assessments and guard fallbacks", width=12, left=[assessments, fallbacks],
                           right=[hourly_rate],
                           right_annotations=[cw.HorizontalAnnotation(value=FALLBACK_RATE_PCT, label="5%")]),
        )
        self.dashboard.add_widgets(
            cw.GraphWidget(title="Requests and 5xx (ALB)", width=12, left=[requests, target_5xx, alb_5xx],
                           right=[five_xx_rate],
                           right_annotations=[cw.HorizontalAnnotation(value=FIVE_XX_RATE_PCT, label="2%")]),
            cw.GraphWidget(title="Healthy claimsense targets", width=6, left=[healthy]),
            cw.GraphWidget(title="Response time p95 (ALB, s)", width=6,
                           left=[alb.metrics.target_response_time(period=five, statistic="p95")]),
        )
        self.dashboard.add_widgets(
            cw.GraphWidget(title="CPU % per service", width=12,
                           left=[s.metric_cpu_utilization(period=five) for s in services.values()]),
            cw.GraphWidget(title="Memory % per service", width=12,
                           left=[s.metric_memory_utilization(period=five) for s in services.values()]),
        )
        self.dashboard.add_widgets(cw.LogQueryWidget(
            title="Recent assessments (slowest and fallbacks first)", width=24, height=7,
            log_group_names=[app_log_group.log_group_name],
            query_lines=[
                "fields @timestamp, request_id, claim_id, outcome, verdict_source, AssessLatencyMs, brain",
                'filter event = "assessed"',
                "sort GuardFallbacks desc, AssessLatencyMs desc",
                "limit 50",
            ]))

        CfnOutput(scope, "DashboardUrl", value=(f"https://{Aws.REGION}.console.aws.amazon.com/cloudwatch/home"
                                                f"?region={Aws.REGION}#dashboards/dashboard/ClaimSense"))
        CfnOutput(scope, "AlarmTopicArn", value=self.topic.topic_arn)
