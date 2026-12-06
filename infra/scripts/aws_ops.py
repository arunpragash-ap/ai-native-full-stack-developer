"""Operate the deployed stack: migrate + seed, fetch the demo password, show status.

    uv run --project backend python infra/scripts/aws_ops.py seed            # migrations + demo data
    uv run --project backend python infra/scripts/aws_ops.py seed --reset    # wipe and seed again
    uv run --project backend python infra/scripts/aws_ops.py password        # -> .secrets/aws-demo-password
    uv run --project backend python infra/scripts/aws_ops.py status

AWS_PROFILE_DEPLOY selects the CLI profile (default qa-bedrock). The password is written to a git-ignored
file with mode 600 and never printed.
"""

import argparse
import os
import sys
from pathlib import Path

import boto3

REGION = "ap-south-1"
STACK = "QaPlatform-App"
SECRETS = Path(__file__).resolve().parents[2] / ".secrets"


def session() -> boto3.Session:
    return boto3.Session(profile_name=os.environ.get("AWS_PROFILE_DEPLOY", "qa-bedrock"), region_name=REGION)


def outputs(s: boto3.Session) -> dict[str, str]:
    stack = s.client("cloudformation").describe_stacks(StackName=STACK)["Stacks"][0]
    return {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}


def seed(s: boto3.Session, reset: bool) -> int:
    out = outputs(s)
    ecs = s.client("ecs")
    overrides = {}
    if reset:
        overrides = {"containerOverrides": [{"name": "admin", "command": [
            "sh", "-c", "alembic upgrade head && python -m app.seed.main --reset"]}]}
    task = ecs.run_task(
        cluster=out["Cluster"], taskDefinition=out["AdminTaskDef"], launchType="FARGATE", count=1,
        overrides=overrides, networkConfiguration={"awsvpcConfiguration": {
            "subnets": out["PublicSubnets"].split(","), "securityGroups": [out["AppSecurityGroup"]],
            "assignPublicIp": "ENABLED"}})["tasks"][0]
    arn = task["taskArn"]
    print(f"admin task started: {arn.rsplit('/', 1)[-1]} (migrations{' + reset' if reset else ''} + seed)")
    ecs.get_waiter("tasks_stopped").wait(cluster=out["Cluster"], tasks=[arn],
                                         WaiterConfig={"Delay": 10, "MaxAttempts": 120})
    done = ecs.describe_tasks(cluster=out["Cluster"], tasks=[arn])["tasks"][0]
    code = done["containers"][0].get("exitCode")
    stream = f"admin/admin/{arn.rsplit('/', 1)[-1]}"
    try:
        events = s.client("logs").get_log_events(logGroupName=out["LogGroup"], logStreamName=stream,
                                                 startFromHead=False, limit=25)["events"]
        for e in events:
            print("  " + e["message"][:300])
    except s.client("logs").exceptions.ResourceNotFoundException:
        print(f"  (no log stream {stream}; stopped reason: {done.get('stoppedReason')})")
    print(f"admin task exit code: {code}")
    return 0 if code == 0 else 1


def password(s: boto3.Session) -> int:
    out = outputs(s)
    value = s.client("secretsmanager").get_secret_value(SecretId=out["DemoPasswordSecret"])["SecretString"]
    SECRETS.mkdir(mode=0o700, exist_ok=True)
    path = SECRETS / "aws-demo-password"
    path.write_text(value)
    path.chmod(0o600)
    print(f"demo password written to {path} (mode 600, git-ignored)")
    return 0


def status(s: boto3.Session) -> int:
    out = outputs(s)
    print("url:", out["Url"])
    ecs = s.client("ecs")
    arns = ecs.list_tasks(cluster=out["Cluster"])["taskArns"]
    tasks = ecs.describe_tasks(cluster=out["Cluster"], tasks=arns)["tasks"] if arns else []
    for t in tasks:
        print(f"  task {t['group']:<40} {t['lastStatus']:<10} health={t.get('healthStatus')}")
    return 0


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sd = sub.add_parser("seed")
    sd.add_argument("--reset", action="store_true")
    sub.add_parser("password")
    sub.add_parser("status")
    a = p.parse_args()
    s = session()
    sys.exit({"seed": lambda: seed(s, a.reset), "password": lambda: password(s), "status": lambda: status(s)}[a.cmd]())


if __name__ == "__main__":
    main()
