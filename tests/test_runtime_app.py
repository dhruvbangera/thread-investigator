import json
import uuid

import boto3
import pytest
from botocore.stub import ANY, Stubber
from fastapi.testclient import TestClient

from devkit.issuer import LocalIssuer
from devkit.model import ScriptedModel
from investigator.app import create_app
from investigator.cloudwatch import LogWriter, write_audit, write_result
from investigator.handler import Runtime

ISSUER = LocalIssuer()
STEPS = [
    {"tool": "get_thread", "input": {"thread_id": "alex"}},
    {
        "tool": "Answer",
        "input": {
            "state": "resolved",
            "action": None,
            "owner": None,
            "due_date": None,
            "evidence_ids": ["alex-02"],
            "reason": "Alex has the link.",
        },
    },
]


def body(**changes):
    base = {
        "operation": "investigate",
        "request_id": str(uuid.uuid4()),
        "thread_id": "alex",
        "question": "What do I owe Alex?",
        "trace_id": "c" * 32,
        "parent_span_id": "d" * 16,
    }
    return base | changes


def client(store, **deps):
    runtime = Runtime(
        store=store,
        verifier=ISSUER.verifier(),
        build_model=lambda _l: ScriptedModel(STEPS),
        model_id="scripted",
        **deps,
    )
    return TestClient(create_app(runtime))


def auth(**claims):
    return {"Authorization": f"Bearer {ISSUER.token(**claims)}"}


def test_ping(store):
    assert client(store).get("/ping").json() == {"status": "Healthy"}


def test_invocation(store):
    response = client(store).post("/invocations", json=body(), headers=auth())
    assert response.status_code == 200
    assert response.json()["answer"]["state"] == "resolved"


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Basic x"}, auth(exp=1)])
def test_unauthenticated_calls_are_rejected(store, headers):
    response = client(store).post("/invocations", json=body(), headers=headers)
    assert (response.status_code, response.json()) == (401, {"detail": "invalid_token"})


@pytest.mark.parametrize(
    "changes",
    [{"mailbox": "B"}, {"subject": "x"}, {"thread_id": None}, {"trace_id": "zz"}, {"question": ""}],
    ids=str,
)
def test_caller_supplied_identity_and_malformed_input_are_rejected(store, changes):
    response = client(store).post("/invocations", json=body(**changes), headers=auth())
    assert response.status_code == 422


def stubbed():
    logs = boto3.client(
        "logs", region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x"
    )
    return logs, Stubber(logs)


def test_audit_and_spans_reach_separate_log_groups(store):
    logs, stub = stubbed()
    sent = []
    logs.meta.events.register(
        "provide-client-params.cloudwatch-logs.PutLogEvents",
        lambda params, **_: sent.append(params),
    )
    for group, count in (("audit", 2), ("spans", 1)):
        stub.add_response("create_log_stream", {}, {"logGroupName": group, "logStreamName": ANY})
        for _ in range(count):
            stub.add_response(
                "put_log_events",
                {},
                {"logGroupName": group, "logStreamName": ANY, "logEvents": ANY},
            )
    audit, spans = LogWriter(logs, "audit"), LogWriter(logs, "spans")
    with stub:
        response = client(
            store,
            audit_sink=lambda e: write_audit(audit, e),
            result_sink=lambda r: write_result(spans, r),
        ).post("/invocations", json=body(), headers=auth())
    stub.assert_no_pending_responses()
    assert response.json()["status"] == "completed"
    assert [p["logGroupName"] for p in sent] == ["audit", "audit", "spans"]
    metric = json.loads(sent[-1]["logEvents"][-1]["message"])
    assert metric["ModelCalls"] == 2
    assert metric["Denied"] == 0


def test_rejected_audit_write_fails_closed(store):
    logs, stub = stubbed()
    stub.add_response("create_log_stream", {}, {"logGroupName": ANY, "logStreamName": ANY})
    stub.add_response("put_log_events", {"rejectedLogEventsInfo": {"tooOldLogEventEndIndex": 1}})
    writer = LogWriter(logs, "audit")
    with stub:
        response = client(store, audit_sink=lambda e: write_audit(writer, e)).post(
            "/invocations", json=body(), headers=auth()
        )
    assert response.json()["error_code"] == "audit_unavailable"


def test_lost_telemetry_does_not_lose_the_answer(store):
    def broken(_result):
        raise OSError

    response = client(store, result_sink=broken).post("/invocations", json=body(), headers=auth())
    assert response.json()["status"] == "completed"
