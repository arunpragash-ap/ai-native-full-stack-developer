"""CDK app: QaPlatform-Network, QaPlatform-Data and QaPlatform-App in ap-south-1.

    cd infra/cdk && cdk deploy --all --profile <profile>

The secret CloudFront origin header is generated once into .secrets/origin-verify (git-ignored) and reused,
so redeploys do not rotate it. It ends up in the CloudFormation template in the account's private CDK
bucket; it is a routing guard against bypassing CloudFront, not a credential.
"""

import os
import secrets
from pathlib import Path

import aws_cdk as cdk

from stacks.app import AppStack
from stacks.data import DataStack
from stacks.network import NetworkStack

REGION = "ap-south-1"
SECRETS = Path(__file__).resolve().parents[2] / ".secrets"


def origin_secret() -> str:
    path = SECRETS / "origin-verify"
    if not path.exists():
        SECRETS.mkdir(mode=0o700, exist_ok=True)
        path.write_text(secrets.token_urlsafe(32))
        path.chmod(0o600)
    return path.read_text().strip()


app = cdk.App()
env = cdk.Environment(account=os.environ.get("CDK_DEFAULT_ACCOUNT"), region=REGION)
cdk.Tags.of(app).add("project", "qa-platform")

net = NetworkStack(app, "QaPlatform-Network", env=env)
data = DataStack(app, "QaPlatform-Data", env=env, vpc=net.vpc, db_sg=net.db_sg)
AppStack(app, "QaPlatform-App", env=env, vpc=net.vpc, alb_sg=net.alb_sg, app_sg=net.app_sg, db=data.db,
         bucket=data.bucket, queue=data.queue, dlq=data.dlq, jwt_secret=data.jwt_secret,
         demo_password=data.demo_password, origin_secret=origin_secret())
app.synth()
