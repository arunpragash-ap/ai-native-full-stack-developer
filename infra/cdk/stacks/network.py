"""VPC without NAT gateways and the three security groups.

Fargate tasks run in public subnets with public IPs (outbound to ECR, Bedrock, SQS, S3, Secrets Manager);
they accept traffic only from the load balancer. The database sits in isolated subnets with no route to
the internet and accepts only the app tasks. The load balancer accepts only CloudFront (prefix list).
"""

from aws_cdk import Stack
from aws_cdk import aws_ec2 as ec2
from constructs import Construct


class NetworkStack(Stack):
    def __init__(self, scope: Construct, cid: str, **kw) -> None:
        super().__init__(scope, cid, **kw)
        self.vpc = ec2.Vpc(
            self, "Vpc", max_azs=2, nat_gateways=0, restrict_default_security_group=True,
            subnet_configuration=[
                ec2.SubnetConfiguration(name="public", subnet_type=ec2.SubnetType.PUBLIC, cidr_mask=24),
                ec2.SubnetConfiguration(name="data", subnet_type=ec2.SubnetType.PRIVATE_ISOLATED, cidr_mask=24),
            ],
        )

        self.alb_sg = ec2.SecurityGroup(self, "AlbSg", vpc=self.vpc, description="ALB: CloudFront only")
        cloudfront = ec2.PrefixList.from_lookup(
            self, "CloudFrontOriginFacing", prefix_list_name="com.amazonaws.global.cloudfront.origin-facing")
        self.alb_sg.add_ingress_rule(ec2.Peer.prefix_list(cloudfront.prefix_list_id), ec2.Port.tcp(80),
                                     "CloudFront origin-facing servers")

        self.app_sg = ec2.SecurityGroup(self, "AppSg", vpc=self.vpc, description="Fargate tasks: ALB only")
        self.app_sg.add_ingress_rule(self.alb_sg, ec2.Port.tcp(8000), "ALB to api")
        self.app_sg.add_ingress_rule(self.alb_sg, ec2.Port.tcp(3000), "ALB to web")

        self.db_sg = ec2.SecurityGroup(self, "DbSg", vpc=self.vpc, allow_all_outbound=False,
                                       description="RDS: app tasks only")
        self.db_sg.add_ingress_rule(self.app_sg, ec2.Port.tcp(5432), "App tasks to Postgres")
