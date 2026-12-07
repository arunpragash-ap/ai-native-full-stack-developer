"""Compute and edge: ECS Fargate (web, api, worker, one-off admin task), ALB, CloudFront, alarms.

Request path: browser -> CloudFront (HTTPS, *.cloudfront.net certificate) -> ALB (HTTP, accepts only
CloudFront's prefix list and only requests carrying the secret origin header) -> /api/* to FastAPI,
everything else to Next.js. Only /_next/static/* is cached; pages and the API are personalized.
"""

from pathlib import Path

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_cloudfront as cf
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_cloudwatch as cw
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_elasticloadbalancingv2 as elbv2
from aws_cdk import aws_iam as iam
from aws_cdk import aws_logs as logs
from aws_cdk import aws_rds as rds
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_secretsmanager as sm
from aws_cdk import aws_sqs as sqs
from aws_cdk.aws_ecr_assets import Platform
from constructs import Construct

ROOT = Path(__file__).resolve().parents[3]
ORIGIN_HEADER = "X-Origin-Verify"
ARM64 = ecs.RuntimePlatform(cpu_architecture=ecs.CpuArchitecture.ARM64,
                            operating_system_family=ecs.OperatingSystemFamily.LINUX)

# Models the deployed app may call (least privilege). The APAC inference profiles route to several
# APAC regions, so their foundation-model ARNs use a region wildcard.
BEDROCK_PROFILES = ["apac.amazon.nova-pro-v1:0", "apac.amazon.nova-micro-v1:0"]
BEDROCK_FOUNDATION = ["amazon.nova-pro-v1:0", "amazon.nova-micro-v1:0"]
EMBEDDING_MODEL = "amazon.titan-embed-text-v2:0"


class AppStack(Stack):
    def __init__(self, scope: Construct, cid: str, *, vpc: ec2.IVpc, alb_sg: ec2.ISecurityGroup,
                 app_sg: ec2.ISecurityGroup, db: rds.DatabaseInstance, bucket: s3.IBucket, queue: sqs.IQueue,
                 dlq: sqs.IQueue, jwt_secret: sm.ISecret, demo_password: sm.ISecret, origin_secret: str,
                 **kw) -> None:
        super().__init__(scope, cid, **kw)
        region, account = Stack.of(self).region, Stack.of(self).account
        public = ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC)

        # ---------- load balancer and CDN ----------
        alb = elbv2.ApplicationLoadBalancer(self, "Alb", vpc=vpc, internet_facing=True, security_group=alb_sg,
                                            vpc_subnets=public, idle_timeout=Duration.seconds(60))
        listener = alb.add_listener("Http", port=80, open=False, default_action=elbv2.ListenerAction.fixed_response(
            403, content_type="text/plain", message_body="Forbidden"))

        origin = origins.HttpOrigin(alb.load_balancer_dns_name, protocol_policy=cf.OriginProtocolPolicy.HTTP_ONLY,
                                    custom_headers={ORIGIN_HEADER: origin_secret}, read_timeout=Duration.seconds(60))
        dynamic = cf.BehaviorOptions(
            origin=origin, viewer_protocol_policy=cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
            allowed_methods=cf.AllowedMethods.ALLOW_ALL, cache_policy=cf.CachePolicy.CACHING_DISABLED,
            origin_request_policy=cf.OriginRequestPolicy.ALL_VIEWER,
            response_headers_policy=cf.ResponseHeadersPolicy.SECURITY_HEADERS)
        dist = cf.Distribution(
            self, "Cdn", default_behavior=dynamic, comment="QA compliance platform",
            price_class=cf.PriceClass.PRICE_CLASS_200, http_version=cf.HttpVersion.HTTP2_AND_3,
            additional_behaviors={
                "/api/*": dynamic,
                "/_next/static/*": cf.BehaviorOptions(  # content-hashed build assets only
                    origin=origin, viewer_protocol_policy=cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                    cache_policy=cf.CachePolicy.CACHING_OPTIMIZED),
            })
        app_url = f"https://{dist.distribution_domain_name}"

        # ---------- shared container settings ----------
        cluster = ecs.Cluster(self, "Cluster", vpc=vpc)
        log_group = logs.LogGroup(self, "Logs", retention=logs.RetentionDays.ONE_WEEK,
                                  removal_policy=RemovalPolicy.DESTROY)
        backend_image = ecs.ContainerImage.from_asset(str(ROOT / "backend"), platform=Platform.LINUX_ARM64)
        web_image = ecs.ContainerImage.from_asset(str(ROOT / "frontend"), platform=Platform.LINUX_ARM64,
                                                  build_args={"API_INTERNAL_URL": "http://localhost:8000"})
        env = {
            "APP_ENV": "aws", "AWS_REGION": region, "BEDROCK_REGION": region,
            "DB_HOST": db.db_instance_endpoint_address, "DB_PORT": db.db_instance_endpoint_port, "DB_NAME": "qa",
            "COOKIE_SECURE": "true", "ALLOWED_ORIGINS": app_url,
            "S3_BUCKET": bucket.bucket_name, "SQS_QUEUE_URL": queue.queue_url, "SQS_DLQ_URL": dlq.queue_url,
            "QUEUE_BACKEND": "sqs", "EMBEDDING_PROVIDER": "bedrock", "EMBEDDING_MODEL_ID": EMBEDDING_MODEL,
            "FORWARDED_ALLOW_IPS": "*",  # uvicorn: trust X-Forwarded-* from the ALB (tasks accept only the ALB)
        }
        secrets = {
            "DB_USER": ecs.Secret.from_secrets_manager(db.secret, "username"),
            "DB_PASSWORD": ecs.Secret.from_secrets_manager(db.secret, "password"),
            "JWT_SECRET": ecs.Secret.from_secrets_manager(jwt_secret),
        }

        def backend_task(name: str, cpu: int, memory: int, command: list[str] | None, port: int | None = None,
                         extra_secrets: dict | None = None) -> ecs.FargateTaskDefinition:
            td = ecs.FargateTaskDefinition(self, f"{name}Task", cpu=cpu, memory_limit_mib=memory,
                                           runtime_platform=ARM64)
            td.add_container(name.lower(), image=backend_image, command=command, environment=env,
                             secrets={**secrets, **(extra_secrets or {})},
                             logging=ecs.LogDrivers.aws_logs(stream_prefix=name.lower(), log_group=log_group),
                             port_mappings=[ecs.PortMapping(container_port=port)] if port else None)
            bucket.grant_read_write(td.task_role, "org/*")
            td.task_role.add_to_principal_policy(iam.PolicyStatement(  # HeadBucket at seed time
                actions=["s3:ListBucket"], resources=[bucket.bucket_arn]))
            queue.grant_send_messages(td.task_role)
            queue.grant_consume_messages(td.task_role)
            dlq.grant_send_messages(td.task_role)
            dlq.grant_consume_messages(td.task_role)  # the worker's sweeper drains poison messages and fails their jobs
            td.task_role.add_to_principal_policy(iam.PolicyStatement(
                actions=["bedrock:InvokeModel"],
                resources=[f"arn:aws:bedrock:{region}:{account}:inference-profile/{p}" for p in BEDROCK_PROFILES]
                + [f"arn:aws:bedrock:*::foundation-model/{m}" for m in BEDROCK_FOUNDATION]
                + [f"arn:aws:bedrock:{region}::foundation-model/{EMBEDDING_MODEL}"]))
            return td

        api_td = backend_task("Api", 256, 1024, None, port=8000)
        worker_td = backend_task("Worker", 256, 1024, ["python", "-m", "app.workers.main"])
        admin_td = backend_task("Admin", 512, 2048, ["sh", "-c", "alembic upgrade head && python -m app.seed.main"],
                                extra_secrets={"SEED_PASSWORD": ecs.Secret.from_secrets_manager(demo_password)})

        web_td = ecs.FargateTaskDefinition(self, "WebTask", cpu=256, memory_limit_mib=512, runtime_platform=ARM64)
        web_td.add_container("web", image=web_image, port_mappings=[ecs.PortMapping(container_port=3000)],
                             logging=ecs.LogDrivers.aws_logs(stream_prefix="web", log_group=log_group))

        def service(name: str, td: ecs.FargateTaskDefinition, grace: int | None = None) -> ecs.FargateService:
            return ecs.FargateService(
                self, f"{name}Service", cluster=cluster, task_definition=td, desired_count=1,
                assign_public_ip=True, vpc_subnets=public, security_groups=[app_sg],
                min_healthy_percent=100, circuit_breaker=ecs.DeploymentCircuitBreaker(rollback=True),
                health_check_grace_period=Duration.seconds(grace) if grace else None)

        api = service("Api", api_td, grace=60)
        web = service("Web", web_td, grace=60)
        service("Worker", worker_td)

        api_tg = elbv2.ApplicationTargetGroup(
            self, "ApiTargets", vpc=vpc, port=8000, protocol=elbv2.ApplicationProtocol.HTTP,
            target_type=elbv2.TargetType.IP, targets=[api], deregistration_delay=Duration.seconds(10),
            health_check=elbv2.HealthCheck(path="/api/health", healthy_http_codes="200"))
        web_tg = elbv2.ApplicationTargetGroup(
            self, "WebTargets", vpc=vpc, port=3000, protocol=elbv2.ApplicationProtocol.HTTP,
            target_type=elbv2.TargetType.IP, targets=[web], deregistration_delay=Duration.seconds(10),
            health_check=elbv2.HealthCheck(path="/login", healthy_http_codes="200-399"))
        from_cdn = elbv2.ListenerCondition.http_header(ORIGIN_HEADER, [origin_secret])
        listener.add_target_groups("Api", priority=10, target_groups=[api_tg],
                                   conditions=[from_cdn, elbv2.ListenerCondition.path_patterns(["/api/*"])])
        listener.add_target_groups("Web", priority=20, target_groups=[web_tg], conditions=[from_cdn])

        # ---------- alarms (no notification target in the demo; visible in the CloudWatch console) ----------
        cw.Alarm(self, "QueueBacklog", alarm_description="Evaluation jobs waiting more than 5 minutes",
                 metric=queue.metric_approximate_number_of_messages_visible(period=Duration.minutes(5)),
                 threshold=20, evaluation_periods=1)
        cw.Alarm(self, "DeadLetters", alarm_description="Evaluation jobs moved to the dead-letter queue",
                 metric=dlq.metric_approximate_number_of_messages_visible(period=Duration.minutes(5)),
                 threshold=1, evaluation_periods=1,
                 comparison_operator=cw.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD)

        # ---------- outputs used by infra/scripts ----------
        for k, v in {"Url": app_url, "AlbDns": alb.load_balancer_dns_name, "Cluster": cluster.cluster_name,
                     "AdminTaskDef": admin_td.task_definition_arn, "AppSecurityGroup": app_sg.security_group_id,
                     "PublicSubnets": ",".join(s.subnet_id for s in vpc.public_subnets),
                     "LogGroup": log_group.log_group_name, "DemoPasswordSecret": demo_password.secret_name,
                     "Bucket": bucket.bucket_name}.items():
            CfnOutput(self, f"Out{k}", value=v, key=k)
