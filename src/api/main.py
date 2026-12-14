"""`make live`: the authenticated client for a deployed runtime. Fails if anything is missing."""

import json
import os
from pathlib import Path

import boto3
import uvicorn

from api.app import Deps, create_app
from api.auth import CognitoLogin
from api.ledger import Ledger
from api.opsreader import OpsReader
from api.transport import AgentCoreRuntime
from investigator.identity import TokenVerifier
from investigator.mail import MailStore

ROOT = Path(__file__).parents[2]


def build() -> Deps:
    settings = ROOT / ".local/live.json"
    if not settings.exists():
        raise SystemExit("No deployment found. Run `make deploy` first. See docs/aws.md.")
    live = json.loads(settings.read_text())
    if not live.get("RuntimeArn"):
        raise SystemExit("The deployment has no runtime yet. Run `make deploy` again.")
    session = boto3.Session(
        profile_name=os.environ.get("TI_AWS_PROFILE", "thread-investigator"),
        region_name=live["Region"],
    )
    base_url = "http://localhost:8000"
    verifier = TokenVerifier.for_cognito(live["Issuer"], live["ClientId"], live["Scope"])
    ledger = Ledger(ROOT / ".local/live.sqlite")
    ledger.recover()
    return Deps(
        mode="live",
        store=MailStore.load(ROOT / "fixtures/mail.json"),
        ledger=ledger,
        runtime=AgentCoreRuntime(live["RuntimeArn"], live["Region"]),
        base_url=base_url,
        login=CognitoLogin(live["LoginUrl"], live["ClientId"], live["Scope"], base_url, verifier),
        ops=OpsReader(
            session,
            live["OpsReaderRoleArn"],
            {"spans": live["SpanLogGroup"], "audit": live["AuditLogGroup"]},
        ),
        static=ROOT / "web/dist-app",
    )


if __name__ == "__main__":
    uvicorn.run(create_app(build()), host="127.0.0.1", port=8000, access_log=False)
