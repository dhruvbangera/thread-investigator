"""Deployed entry point. Every setting is required, so a partial configuration fails at startup."""

import os
from functools import partial
from pathlib import Path

import boto3
import uvicorn
from botocore.config import Config
from strands.models import BedrockModel

from investigator.app import create_app
from investigator.budget import Limits
from investigator.cloudwatch import LogWriter, write_audit, write_result
from investigator.handler import Runtime
from investigator.identity import TokenVerifier
from investigator.mail import MailStore

FIXTURES = Path(os.environ.get("TI_FIXTURES", "/app/fixtures/mail.json"))


def bedrock_model(region: str, model_id: str, limits: Limits) -> BedrockModel:
    return BedrockModel(
        model_id=model_id,
        region_name=region,
        max_tokens=limits.output_tokens,
        streaming=False,
        # One HTTP attempt per call. Retries belong to the agent loop, where they are counted.
        boto_client_config=Config(
            connect_timeout=5, read_timeout=limits.seconds, retries={"total_max_attempts": 1}
        ),
    )


def build() -> Runtime:
    env = os.environ
    region, model_id = env["AWS_REGION"], env["TI_MODEL_ID"]
    logs = boto3.client(
        "logs", region_name=region, config=Config(connect_timeout=3, read_timeout=5)
    )
    return Runtime(
        store=MailStore.load(FIXTURES),
        verifier=TokenVerifier.for_cognito(
            env["TI_COGNITO_ISSUER"], env["TI_COGNITO_CLIENT_ID"], env["TI_SCOPE"]
        ),
        build_model=partial(bedrock_model, region, model_id),
        model_id=model_id,
        revision=env["TI_REVISION"],
        audit_sink=partial(write_audit, LogWriter(logs, env["TI_AUDIT_LOG_GROUP"])),
        result_sink=partial(write_result, LogWriter(logs, env["TI_SPAN_LOG_GROUP"])),
    )


if __name__ == "__main__":
    # AgentCore requires the container to listen on all interfaces.
    uvicorn.run(create_app(build()), host="0.0.0.0", port=8080, access_log=False)  # noqa: S104
