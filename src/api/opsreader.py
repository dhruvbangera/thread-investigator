"""Reads this project's two log groups with a role that can do nothing else."""

import time
from typing import Any, Literal

import boto3

Kind = Literal["spans", "audit"]


class OpsReader:
    def __init__(self, session: Any, role_arn: str, groups: dict[Kind, str]) -> None:
        self._session = session
        self._role_arn = role_arn
        self._groups = groups
        self._client: Any = None
        self._expires = 0.0

    def _logs(self) -> Any:
        if time.time() > self._expires - 60:
            credentials = self._session.client("sts").assume_role(
                RoleArn=self._role_arn, RoleSessionName="thread-investigator-ops"
            )["Credentials"]
            self._client = boto3.client(
                "logs",
                region_name=self._session.region_name,
                aws_access_key_id=credentials["AccessKeyId"],
                aws_secret_access_key=credentials["SecretAccessKey"],
                aws_session_token=credentials["SessionToken"],
            )
            self._expires = credentials["Expiration"].timestamp()
        return self._client

    def messages(self, kind: Kind, request_id: str, since: float) -> list[str]:
        """Callers check ownership first. The request ID comes from our ledger, not the URL."""
        pages = self._logs().get_paginator("filter_log_events")
        found = pages.paginate(
            logGroupName=self._groups[kind],
            startTime=int((since - 300) * 1000),
            filterPattern=f'{{ $.request_id = "{request_id}" }}',
            PaginationConfig={"MaxItems": 200},
        )
        return [event["message"] for page in found for event in page["events"]]
