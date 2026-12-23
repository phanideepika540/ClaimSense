"""ClaimSense on AWS: the three compose services on ECS Fargate, behind CloudFront (HTTPS) and a private ALB.

    browser --https--> CloudFront --VPC origin (AWS network)--> internal ALB :80 --> claimsense :8000
                                                     claimsense --> boundary.claimsense.local:8200
                                                     boundary   --> client-systems.claimsense.local:8101-8103
                                                     boundary   --> DynamoDB audit table (put + query only)

What mirrors compose (DECISIONS.md 2026-12-03 "separate data access boundary service", 2026-12-21 "one audit
trail"): one image, three services, and security groups in place of the two networks. claimsense accepts traffic
only from the ALB; boundary only from claimsense; client-systems only from boundary. So claimsense cannot reach the
client systems, exactly as in compose. Only the boundary holds the client-system URLs and the audit table.

Other choices (pilot, lab account):
  - No public load balancer: CloudFront reaches the ALB through a VPC origin, so tokens never cross the public
    internet in plain HTTP. The ALB's security group admits only CloudFront's origin-facing prefix list.
  - No NAT gateway (cost): tasks sit in public subnets with public IPs for outbound calls (OpenAI, Cognito JWKS,
    ECR, DynamoDB) but admit nothing from the internet; their security groups allow only the hop before them.
  - Sign-in: Cognito access tokens only, dev endpoints off. The AWS console has its own app client whose return
    address is this distribution's https URL.
  - CloudFront waits at most 60 s for the origin, so MODEL_TIMEOUT_S is 50: a slow model run falls back to the
    labelled deterministic ROUTE before CloudFront gives up.
  - Audit table is RETAINed when the stack is destroyed (an audit trail outlives the app); point-in-time recovery
    on. The boundary may PutItem and Query only: no UpdateItem or DeleteItem for anyone in the app.
  - Monitoring (monitoring.py): dashboard "ClaimSense" and four alarms (assessment p95, 5xx rate, guard fallback
    rate, no healthy app) to SNS topic claimsense-alarms; -c alarm_email=... subscribes an address.
  - The mock client systems keep their recommendations/decisions in the task's local disk: lost on restart.
    Fine for the pilot (the real client systems replace them).
"""
from __future__ import annotations

from pathlib import Path

from aws_cdk import Aws, CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_cloudfront as cloudfront
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecr as ecr
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_elasticloadbalancingv2 as elbv2
from aws_cdk import aws_logs as logs
from aws_cdk import aws_secretsmanager as secretsmanager
from constructs import Construct

from .auth_stack import AuthStack, console_client_options
from .monitoring import Monitoring

REPO = Path(__file__).resolve().parents[2]          # the ClaimSense folder: the Dockerfile's build context
NAMESPACE = "claimsense.local"
# com.amazonaws.global.cloudfront.origin-facing in us-east-1; override with -c cloudfront_prefix_list=pl-...
CLOUDFRONT_PREFIX_LIST_US_EAST_1 = "pl-3b927c52"
CLOUDFRONT_MAX_WAIT_S = 60
MODEL_TIMEOUT_S = 50
AUDIT_INDEX = "by_claim"                             # must match claimsense.access.audit.DynamoAuditSink


class AppStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, *, auth: AuthStack, image_directory: Path = REPO,
                 ci_repository: ecr.IRepository | None = None, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)
        brain = self.node.try_get_context("brain") or "mock"
        image_tag = self.node.try_get_context("image_tag")    # a commit SHA that CI pushed after the eval gate
        prefix_list = self.node.try_get_context("cloudfront_prefix_list") or CLOUDFRONT_PREFIX_LIST_US_EAST_1

        # ------------------------------------------------------------------ network
        vpc = ec2.Vpc(
            self, "Vpc", max_azs=2, nat_gateways=0,
            subnet_configuration=[
                ec2.SubnetConfiguration(name="public", subnet_type=ec2.SubnetType.PUBLIC, cidr_mask=24),
                ec2.SubnetConfiguration(name="private", subnet_type=ec2.SubnetType.PRIVATE_ISOLATED, cidr_mask=24),
            ],
        )

        def sg(name: str, description: str, outbound: bool = True) -> ec2.SecurityGroup:
            return ec2.SecurityGroup(self, name, vpc=vpc, description=description, allow_all_outbound=outbound)

        alb_sg = sg("AlbSg", "ClaimSense ALB: only CloudFront (origin-facing prefix list) on 80", outbound=False)
        app_sg = sg("ClaimsenseSg", "claimsense: only the ALB on 8000")
        boundary_sg = sg("BoundarySg", "boundary: only claimsense on 8200")
        clients_sg = sg("ClientSystemsSg", "client-systems: only the boundary on 8101-8103")
        alb_sg.add_ingress_rule(ec2.Peer.prefix_list(prefix_list), ec2.Port.tcp(80), "CloudFront origin-facing")
        app_sg.add_ingress_rule(alb_sg, ec2.Port.tcp(8000), "from the ALB")
        alb_sg.add_egress_rule(app_sg, ec2.Port.tcp(8000), "to claimsense")
        boundary_sg.add_ingress_rule(app_sg, ec2.Port.tcp(8200), "from claimsense")
        clients_sg.add_ingress_rule(boundary_sg, ec2.Port.tcp_range(8101, 8103), "from the boundary")

        # ------------------------------------------------------------------ data
        audit = dynamodb.Table(
            self, "AuditTable",
            partition_key=dynamodb.Attribute(name="request_id", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="sk", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True),
            removal_policy=RemovalPolicy.RETAIN,
        )
        audit.add_global_secondary_index(
            index_name=AUDIT_INDEX,
            partition_key=dynamodb.Attribute(name="claim_id", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="sk", type=dynamodb.AttributeType.STRING),
            projection_type=dynamodb.ProjectionType.KEYS_ONLY,
        )
        openai_key = secretsmanager.Secret(
            self, "OpenAIKey",
            secret_name="claimsense/openai-api-key",
            description="OpenAI API key for the claimsense service. Placeholder until you put the real key.",
            generate_secret_string=secretsmanager.SecretStringGenerator(password_length=16, exclude_punctuation=True),
            removal_policy=RemovalPolicy.DESTROY,
        )

        # ------------------------------------------------------------------ entry: ALB + CloudFront
        alb = elbv2.ApplicationLoadBalancer(
            self, "Alb", vpc=vpc, internet_facing=False, security_group=alb_sg,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
            idle_timeout=Duration.seconds(120),
        )
        listener = alb.add_listener("Http", port=80, open=False)
        cdn = cloudfront.Distribution(
            self, "Cdn",
            comment="ClaimSense pilot console",
            price_class=cloudfront.PriceClass.PRICE_CLASS_100,
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.VpcOrigin.with_application_load_balancer(
                    alb, http_port=80, protocol_policy=cloudfront.OriginProtocolPolicy.HTTP_ONLY,
                    read_timeout=Duration.seconds(CLOUDFRONT_MAX_WAIT_S), vpc_origin_name="claimsense-alb"),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                allowed_methods=cloudfront.AllowedMethods.ALLOW_ALL,
                cache_policy=cloudfront.CachePolicy.CACHING_DISABLED,          # per-user data: never cache
                origin_request_policy=cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,  # keeps Authorization
            ),
        )
        console_url = f"https://{cdn.distribution_domain_name}/"
        cloud_client = cognito.UserPoolClient(
            self, "CloudConsoleClient", user_pool=auth.pool,
            **console_client_options("claimsense-console-aws", [console_url]))

        # ------------------------------------------------------------------ services
        cluster = ecs.Cluster(self, "Cluster", vpc=vpc)
        cluster.add_default_cloud_map_namespace(name=NAMESPACE, vpc=vpc)
        if image_tag:
            # The gated path: run exactly the image CI pushed after tests + eval gate passed.
            if ci_repository is None:
                raise ValueError("image_tag needs the CI repository (ClaimSenseCi)")
            image = ecs.ContainerImage.from_ecr_repository(ci_repository, tag=image_tag)
        else:
            # Fallback (first deploys, labs without CI): build from this checkout during cdk deploy.
            image = ecs.ContainerImage.from_docker_image_asset(ecr_assets.DockerImageAsset(
                self, "Image", directory=str(image_directory), platform=ecr_assets.Platform.LINUX_AMD64))

        common_env = {
            "CLAIMSENSE_AUTH": "cognito",
            "COGNITO_REGION": Aws.REGION,
            "COGNITO_USER_POOL_ID": auth.pool.user_pool_id,
            "COGNITO_CLIENT_ID": cloud_client.user_pool_client_id,
            "COGNITO_DOMAIN": auth.domain.base_url(),
            "CLAIMSENSE_DEV_ENDPOINTS": "false",
            "CLAIMSENSE_RUNTIME_DIR": ".runtime",
        }

        def service(name: str, command: list[str], ports: list[int], security_group: ec2.SecurityGroup,
                    env: dict, cpu: int = 256, memory: int = 512, dns: str | None = None,
                    secrets: dict | None = None) -> tuple[ecs.FargateService, ecs.FargateTaskDefinition, ecs.AwsLogDriver]:
            log_driver = ecs.AwsLogDriver(stream_prefix=name, log_retention=logs.RetentionDays.TWO_WEEKS)
            task = ecs.FargateTaskDefinition(
                self, f"{name}Task", cpu=cpu, memory_limit_mib=memory,
                runtime_platform=ecs.RuntimePlatform(cpu_architecture=ecs.CpuArchitecture.X86_64,
                                                     operating_system_family=ecs.OperatingSystemFamily.LINUX))
            task.add_container(
                name, image=image, command=command, environment={**common_env, **env}, secrets=secrets,
                port_mappings=[ecs.PortMapping(container_port=p) for p in ports],
                logging=log_driver,
                health_check=ecs.HealthCheck(
                    command=["CMD", "python", "-c", "import urllib.request; "
                             f"urllib.request.urlopen('http://127.0.0.1:{ports[0]}/health')"],
                    interval=Duration.seconds(15), retries=3, start_period=Duration.seconds(30)),
            )
            svc = ecs.FargateService(
                self, f"{name}Service", cluster=cluster, task_definition=task, desired_count=1,
                assign_public_ip=True, vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC),
                security_groups=[security_group],
                cloud_map_options=ecs.CloudMapOptions(name=dns) if dns else None,
                circuit_breaker=ecs.DeploymentCircuitBreaker(rollback=True),
                min_healthy_percent=100,
            )
            return svc, task, log_driver

        clients_svc, _, _ = service(
            "client-systems", ["python", "-m", "mock_systems", "--host", "0.0.0.0"], [8101, 8102, 8103],
            clients_sg, {}, dns="client-systems")
        boundary_svc, boundary_task, _ = service(
            "boundary", ["python", "-m", "claimsense.boundary_service", "--host", "0.0.0.0", "--port", "8200"],
            [8200], boundary_sg, dns="boundary", env={
                "CLAIMSENSE_BACKEND": "http",
                "CLAIMS_API_URL": f"http://client-systems.{NAMESPACE}:8101",
                "POLICY_API_URL": f"http://client-systems.{NAMESPACE}:8102",
                "DOCUMENTS_API_URL": f"http://client-systems.{NAMESPACE}:8103",
                "CLAIMSENSE_AUDIT_TABLE": audit.table_name,
            })
        app_svc, _, app_logs = service(
            "claimsense", ["python", "-m", "claimsense.api", "--host", "0.0.0.0", "--port", "8000"],
            [8000], app_sg, cpu=512, memory=1024, env={
                "CLAIMSENSE_BOUNDARY_URL": f"http://boundary.{NAMESPACE}:8200",
                "CLAIMSENSE_BRAIN": brain,
                "MODEL_TIMEOUT_S": str(MODEL_TIMEOUT_S),
                "CLAIMSENSE_METRICS": "emf",            # one EMF line per assessment -> CloudWatch (monitoring.py)
            },
            secrets={"OPENAI_API_KEY": ecs.Secret.from_secrets_manager(openai_key)})
        boundary_svc.node.add_dependency(clients_svc)
        app_svc.node.add_dependency(boundary_svc)

        # Append-only audit: the boundary may add rows and read them back, nothing else.
        audit.grant(boundary_task.task_role, "dynamodb:PutItem", "dynamodb:Query")

        target_group = listener.add_targets(
            "Console", port=8000, protocol=elbv2.ApplicationProtocol.HTTP,
            targets=[app_svc.load_balancer_target(container_name="claimsense", container_port=8000)],
            health_check=elbv2.HealthCheck(path="/health", healthy_http_codes="200", interval=Duration.seconds(15)),
            deregistration_delay=Duration.seconds(10),
        )

        Monitoring(self, "Monitoring", alb=alb, target_group=target_group,
                   services={"claimsense": app_svc, "boundary": boundary_svc, "client-systems": clients_svc},
                   app_log_group=app_logs.log_group, alarm_email=self.node.try_get_context("alarm_email"))

        CfnOutput(self, "ConsoleUrl", value=console_url)
        CfnOutput(self, "AuditTableName", value=audit.table_name)
        CfnOutput(self, "CloudConsoleClientId", value=cloud_client.user_pool_client_id)
        CfnOutput(self, "OpenAIKeySecret", value=openai_key.secret_name)
        CfnOutput(self, "ImageSource", value=f"ECR claimsense:{image_tag} (CI, gated)" if image_tag
                  else "built during cdk deploy (not gated)")
