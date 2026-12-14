"""Cleanup rules of the AWS script, against fakes. No AWS calls."""

import argparse
import importlib.util
import json

import pytest
from botocore.exceptions import ClientError
from conftest import ROOT

spec = importlib.util.spec_from_file_location("aws_script", ROOT / "scripts/aws.py")
aws = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aws)

LOGS = "/aws/bedrock-agentcore/runtimes/"
OURS = f"{LOGS}thread_investigator-ours123456-DEFAULT"
OTHER = f"{LOGS}thread_investigator-other98765-DEFAULT"
ARN = "arn:aws:bedrock-agentcore:us-east-2:111122223333:runtime/thread_investigator-ours123456"


class FakeAws:
    """One object plays the session, every client, paginator and waiter."""

    def __init__(self, stack):
        self.stack, self.groups, self.deleted = stack, [OURS, OTHER], []

    def client(self, _name):
        return self

    get_paginator = get_waiter = client

    def get_caller_identity(self):
        return {"Account": "111122223333", "Arn": "arn:aws:iam::111122223333:user/demo"}

    def wait(self, **_):
        pass

    def describe_stacks(self, **_):
        if not self.stack:
            message = {"Error": {"Code": "ValidationError", "Message": "does not exist"}}
            raise ClientError(message, "DescribeStacks")
        return {"Stacks": [self.stack]}

    def paginate(self, **query):
        if "StackName" in query:
            return [{"StackResourceSummaries": []}]
        return [{"logGroups": [{"logGroupName": g} for g in self.groups]}]

    def describe_images(self, **_):
        error = {"Error": {"Code": "RepositoryNotFoundException", "Message": "gone"}}
        raise ClientError(error, "DescribeImages")

    def delete_stack(self, StackName):  # noqa: N803
        self.deleted.append(StackName)
        self.stack = None

    def delete_log_group(self, logGroupName):  # noqa: N803
        self.deleted.append(logGroupName)
        self.groups.remove(logGroupName)


@pytest.fixture
def destroy(monkeypatch, tmp_path):
    for name in ("SETTINGS", "USERS", "HISTORY"):
        monkeypatch.setattr(aws, name, tmp_path / name)
    monkeypatch.setattr(aws.time, "sleep", lambda _: None)

    def run(stack, history=()):
        aws.HISTORY.write_text("".join(json.dumps(h) + "\n" for h in history))
        fake = FakeAws(stack)
        monkeypatch.setattr(aws, "connect", lambda: fake)
        aws.destroy(argparse.Namespace(confirm=aws.PROJECT))
        return fake.deleted

    return run


def stack(status, outputs=()):
    tags = [{"Key": "project", "Value": aws.PROJECT}]
    return {"StackStatus": status, "Tags": tags, "Outputs": list(outputs)}


def test_destroy_removes_a_first_deployment_that_rolled_back(destroy):
    assert destroy(stack("ROLLBACK_COMPLETE")) == [aws.STACK]


def test_destroy_deletes_only_logs_of_this_projects_runtime(destroy):
    live = stack("UPDATE_COMPLETE", [{"OutputKey": "RuntimeArn", "OutputValue": ARN}])
    assert destroy(live) == [aws.STACK, OURS]


def test_destroy_finishes_after_an_interrupted_teardown(destroy):
    assert destroy(None, [{"runtime_id": "thread_investigator-ours123456"}]) == [OURS]
