"""Plan, deploy, roll back, inventory and remove this project's AWS resources.

Reads credentials from a named local profile. Never prints account numbers or secrets.
"""

import argparse
import base64
import json
import os
import secrets
import string
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

ROOT = Path(__file__).parents[1]
LOCAL = ROOT / ".local"
SETTINGS = LOCAL / "live.json"
HISTORY = LOCAL / "deployments.jsonl"
USERS = LOCAL / "demo-users.json"
PROJECT = "thread-investigator"
STACK = PROJECT
REGION = "us-east-1"
PROFILE = os.environ.get("TI_AWS_PROFILE", "thread-investigator")
MODEL_PROFILE = "us.amazon.ergo-1.0"
EXPECTED_DESTINATIONS = {"us-east-1", "us-east-2"}
DEMO_USERS = {"demo-a": ["inbox-a", "operator"], "demo-b": ["inbox-b"]}
TAGS = [{"Key": "project", "Value": PROJECT}, {"Key": "environment", "Value": "demo"}]

PLAN = f"""\
Region            {REGION} (Ergo requests route to us-east-2 through the US profile)
Budget target     $20 for the week. A target, not a ceiling AWS enforces.

Resource                         Cost basis. Ergo and AgentCore rates were read from the AWS
                                 pages on 2026-12-13. Recheck the others before relying on them.
Cognito user pool, 2 users       Free tier
ECR repository, up to 3 images   $0.10 per GB-month, about $0.03 per month
Log groups: spans 7d, audit 30d  $0.50 per GB ingested, well under $0.01 for this use
6 custom metrics, 2 operations   First 10 free, then $0.30 each per month, prorated hourly
IAM roles: runtime, ops reader   Free
AgentCore runtime                $0.1276 per vCPU-hour and $0.0169 per GB-hour while in use.
                                 Sessions end after 60 idle seconds. Nothing accrues when idle.
Ergo inference                   $1.10 input and $3.30 output per million tokens

Expected spend
  One investigation   about $0.01 to $0.02
  Smoke test          under $0.05
  Load test (48 runs) about $0.50 to $1.00
  Labelled cases (30) about $0.30 to $0.60
  Whole week          about $2 to $5

Not created: VPC, NAT gateway, load balancer, always-on server. No account-wide setting changes.
Teardown: `make destroy` deletes the stack, its images and the runtime's service logs.
"""


def say(message: str = "") -> None:
    print(message, flush=True)


def run(*command: str, **options: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=True, text=True, cwd=ROOT, **options)  # noqa: S603


def connect() -> boto3.Session:
    try:
        session = boto3.Session(profile_name=PROFILE, region_name=REGION)
        identity = session.client("sts").get_caller_identity()
    except (BotoCoreError, ClientError) as error:
        sys.exit(
            f"Cannot use AWS profile '{PROFILE}' ({type(error).__name__}).\n"
            f"Sign in with: aws login --profile {PROFILE} --region {REGION}"
        )
    arn = identity["Arn"]
    say(f"Profile           {PROFILE}")
    say(f"Account           ********{identity['Account'][-4:]}")
    say(f"Identity          {arn.split(':')[-1]}")
    if arn.endswith(":root"):
        say("Warning: this is the account root user. Use an admin IAM user or role instead.")
    return session


def confirm(action: str, assume: str | None) -> None:
    """Costly and destructive steps need the project name, typed or passed with --confirm."""
    say(f"\n{action}")
    typed = assume if assume is not None else input(f"Type {PROJECT} to continue: ")
    if typed != PROJECT:
        sys.exit("Stopped. Nothing was changed.")


def stack(cfn: Any) -> dict[str, Any] | None:
    try:
        found: dict[str, Any] = cfn.describe_stacks(StackName=STACK)["Stacks"][0]
    except ClientError as error:
        if "does not exist" in str(error):
            return None
        raise
    if {"Key": "project", "Value": PROJECT} not in found.get("Tags", []):
        sys.exit(f"A stack named {STACK} exists but is not tagged as this project. Stopped.")
    return found


def outputs(cfn: Any) -> dict[str, str]:
    found = stack(cfn)
    return {o["OutputKey"]: o["OutputValue"] for o in (found or {}).get("Outputs", [])}


def apply(session: boto3.Session, image: str | None, revision: str | None) -> dict[str, str]:
    """Create or update the stack. None keeps the current image."""
    cfn = session.client("cloudformation")
    existing = stack(cfn)
    if existing and existing["StackStatus"] == "ROLLBACK_COMPLETE":
        sys.exit("The first creation failed and rolled back. Run `make destroy`, then retry.")
    arn = session.client("sts").get_caller_identity()["Arn"]
    if ":assumed-role/" in arn:
        # Trust the role itself. A session ARN would stop working at the next sign-in.
        role = arn.split("/")[1]
        arn = session.client("iam").get_role(RoleName=role)["Role"]["Arn"]

    def parameter(key: str, value: str | None) -> dict[str, Any]:
        if value is None and existing:
            return {"ParameterKey": key, "UsePreviousValue": True}
        return {
            "ParameterKey": key,
            "ParameterValue": value or ("none" if key == "Revision" else ""),
        }

    arguments = {
        "StackName": STACK,
        "TemplateBody": (ROOT / "infra/template.yaml").read_text(),
        "Capabilities": ["CAPABILITY_IAM"],
        "Tags": TAGS,
        "Parameters": [
            parameter("ImageUri", image),
            parameter("Revision", revision),
            {"ParameterKey": "OpsPrincipalArn", "ParameterValue": arn},
        ],
    }
    try:
        if existing:
            cfn.update_stack(**arguments)
            waiter = "stack_update_complete"
        else:
            cfn.create_stack(**arguments)
            waiter = "stack_create_complete"
    except ClientError as error:
        if "No updates are to be performed" in str(error):
            return outputs(cfn)
        raise
    try:
        cfn.get_waiter(waiter).wait(StackName=STACK, WaiterConfig={"Delay": 5, "MaxAttempts": 180})
    except BotoCoreError:
        for event in cfn.describe_stack_events(StackName=STACK)["StackEvents"]:
            if event["ResourceStatus"].endswith("FAILED"):
                say(f"  {event['LogicalResourceId']}: {event.get('ResourceStatusReason', '')}")
        sys.exit("CloudFormation did not finish. The reasons are listed above.")
    return outputs(cfn)


def push(session: boto3.Session, repository: str, revision: str) -> str:
    """Build for ARM64, push, and return the image pinned by digest."""
    ecr = session.client("ecr")
    found = ecr.batch_get_image(repositoryName=PROJECT, imageIds=[{"imageTag": revision}])
    if not found["images"]:
        target = f"{repository}:{revision}"
        run("docker", "build", "--platform", "linux/arm64", "--provenance=false", "-t", target, ".")
        grant = ecr.get_authorization_token()["authorizationData"][0]
        user, _, password = base64.b64decode(grant["authorizationToken"]).decode().partition(":")
        registry = repository.split("/")[0]
        run("docker", "login", "-u", user, "--password-stdin", registry, input=password)
        try:
            run("docker", "push", target)
        finally:
            run("docker", "logout", registry)
        found = ecr.batch_get_image(repositoryName=PROJECT, imageIds=[{"imageTag": revision}])
    return f"{repository}@{found['images'][0]['imageId']['imageDigest']}"


def ensure_users(session: boto3.Session, pool: str) -> None:
    """Create the two synthetic identities. Passwords stay in an ignored, owner-only file."""
    cognito = session.client("cognito-idp")
    saved: dict[str, str] = json.loads(USERS.read_text()) if USERS.exists() else {}
    alphabet = string.ascii_letters + string.digits
    for name, groups in DEMO_USERS.items():
        try:
            cognito.admin_get_user(UserPoolId=pool, Username=name)
            exists = True
        except cognito.exceptions.UserNotFoundException:
            cognito.admin_create_user(UserPoolId=pool, Username=name, MessageAction="SUPPRESS")
            exists = False
        if not exists or name not in saved:
            saved[name] = "aA1" + "".join(secrets.choice(alphabet) for _ in range(25))
            cognito.admin_set_user_password(
                UserPoolId=pool, Username=name, Password=saved[name], Permanent=True
            )
        for group in groups:
            cognito.admin_add_user_to_group(UserPoolId=pool, Username=name, GroupName=group)
    USERS.touch(mode=0o600)
    USERS.chmod(0o600)
    USERS.write_text(json.dumps(saved, indent=2))


def record(found: dict[str, str], image: str, revision: str) -> None:
    SETTINGS.write_text(json.dumps({**found, "Region": REGION}, indent=2))
    entry = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "revision": revision,
        "image": image,
        "runtime_id": found["RuntimeArn"].split("/")[-1],
        "runtime_version": found["RuntimeVersion"],
    }
    with HISTORY.open("a") as file:
        file.write(json.dumps(entry) + "\n")


def plan(_: argparse.Namespace) -> None:
    say(PLAN)
    if PROFILE not in boto3.Session().available_profiles:
        say(f"No AWS profile named '{PROFILE}' yet, so only the offline plan is shown.")
        return
    session = connect()
    try:
        profile = session.client("bedrock").get_inference_profile(
            inferenceProfileIdentifier=MODEL_PROFILE
        )
        regions = {m["modelArn"].split(":")[3] for m in profile["models"]}
        say(f"Model profile     {MODEL_PROFILE}, {profile['status']}, routes to {sorted(regions)}")
        if not regions <= EXPECTED_DESTINATIONS:
            say("Warning: the template's ModelRegions parameter does not cover these Regions.")
    except ClientError as error:
        say(f"Model profile     not readable ({error.response['Error']['Code']})")
    found = stack(session.client("cloudformation"))
    say(f"Stack             {found['StackStatus'] if found else 'not created'}")


def deploy(options: argparse.Namespace) -> None:
    if run("git", "status", "--porcelain", capture_output=True).stdout.strip():
        sys.exit("Commit your changes first, so the image can be traced to a commit.")
    revision = run("git", "rev-parse", "--short=12", "HEAD", capture_output=True).stdout.strip()
    run("docker", "info", capture_output=True)
    say(PLAN)
    session = connect()
    confirm(f"This creates or updates the stack '{STACK}' from commit {revision}.", options.confirm)
    LOCAL.mkdir(exist_ok=True)
    say("\n1/4 Base resources")
    found = apply(session, None, None)
    say("2/4 ARM64 image")
    image = push(session, found["RepositoryUri"], revision)
    say("3/4 AgentCore runtime")
    found = apply(session, image, revision)
    say("4/4 Demo identities")
    ensure_users(session, found["UserPoolId"])
    record(found, image, revision)
    say(f"\nDeployed runtime version {found['RuntimeVersion']} from {revision}.")
    say("Next: make smoke-live")


def rollback(options: argparse.Namespace) -> None:
    entries = [json.loads(x) for x in HISTORY.read_text().splitlines()] if HISTORY.exists() else []
    current = entries[-1]["image"] if entries else None
    previous = next((e for e in reversed(entries) if e["image"] != current), None)
    if previous is None:
        sys.exit("No earlier deployment is recorded.")
    session = connect()
    confirm(f"This points the runtime back at commit {previous['revision']}.", options.confirm)
    found = apply(session, previous["image"], previous["revision"])
    record(found, previous["image"], previous["revision"])
    say(f"Runtime version {found['RuntimeVersion']} now runs {previous['revision']}.")
    say("Next: make smoke-live")


def runtime_ids(cfn: Any) -> set[str]:
    """Runtimes this project created, from the stack and from earlier deployments."""
    entries = [json.loads(x) for x in HISTORY.read_text().splitlines()] if HISTORY.exists() else []
    arn = outputs(cfn).get("RuntimeArn")
    return {e["runtime_id"] for e in entries} | ({arn.split("/")[-1]} if arn else set())


def service_log_groups(session: boto3.Session, runtimes: set[str]) -> list[str]:
    """AgentCore creates these outside the stack. A similar name alone is not proof of ownership."""
    prefix = "/aws/bedrock-agentcore/runtimes/"
    pages = session.client("logs").get_paginator("describe_log_groups")
    return [
        g["logGroupName"]
        for page in pages.paginate(logGroupNamePrefix=prefix)
        for g in page["logGroups"]
        if any(g["logGroupName"].startswith(f"{prefix}{r}-") for r in runtimes)
    ]


def list_resources(session: boto3.Session, runtimes: set[str]) -> int:
    cfn = session.client("cloudformation")
    count = 0
    if stack(cfn):
        for page in cfn.get_paginator("list_stack_resources").paginate(StackName=STACK):
            for item in page["StackResourceSummaries"]:
                say(
                    f"  {item['ResourceType']:<40} {item['LogicalResourceId']:<18} "
                    f"{item['ResourceStatus']}"
                )
        count += 1
        try:
            images = session.client("ecr").describe_images(repositoryName=PROJECT)["imageDetails"]
        except ClientError as error:  # A rolled-back stack has no repository.
            if error.response["Error"]["Code"] != "RepositoryNotFoundException":
                raise
            images = []
        for image in images:
            size = image["imageSizeInBytes"] / 1e6
            say(f"  {'ECR image':<40} {', '.join(image.get('imageTags', []))} {size:.0f} MB")
    for group in service_log_groups(session, runtimes):
        say(f"  {'Service log group (outside the stack)':<40} {group}")
        count += 1
    return count


def inventory(_: argparse.Namespace) -> None:
    session = connect()
    say(f"Region            {REGION}\n")
    if not list_resources(session, runtime_ids(session.client("cloudformation"))):
        say("No project resources found.")


def destroy(options: argparse.Namespace) -> None:
    session = connect()
    cfn = session.client("cloudformation")
    runtimes = runtime_ids(cfn)  # Read before the stack and its outputs are gone.
    say(f"\nResources that will be deleted in {REGION}:")
    if not list_resources(session, runtimes):
        sys.exit("No project resources found. Nothing to delete.")
    confirm("This permanently deletes everything listed above.", options.confirm)
    if stack(cfn):
        cfn.delete_stack(StackName=STACK)
        cfn.get_waiter("stack_delete_complete").wait(
            StackName=STACK, WaiterConfig={"Delay": 10, "MaxAttempts": 120}
        )
    for group in service_log_groups(session, runtimes):
        session.client("logs").delete_log_group(logGroupName=group)
    time.sleep(3)
    if list_resources(session, runtimes):
        sys.exit("Some resources remain. See the list above.")
    for path in (SETTINGS, USERS):
        path.unlink(missing_ok=True)
    say("Verified: no project resources remain. Billing can lag by a day, so check it tomorrow.")


def main() -> None:
    commands = {
        "plan": plan,
        "deploy": deploy,
        "rollback": rollback,
        "inventory": inventory,
        "destroy": destroy,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=commands)
    parser.add_argument("--confirm", help="Project name, to skip the typed confirmation.")
    options = parser.parse_args()
    commands[options.command](options)


if __name__ == "__main__":
    main()
