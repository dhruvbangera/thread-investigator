import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from conftest import MARKER
from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import CognitoLogin
from api.dispatch import align
from api.ledger import Ledger
from api.transport import AgentCoreRuntime, DispatchError
from devkit.dev_server import build
from devkit.issuer import CLIENT_ID, ISSUER, SCOPE, LocalIssuer
from investigator.contracts import InvokeRequest, SpanRecord

BASE = "http://localhost:8000"
MAYA = {"thread_id": "maya", "question": "What do I owe Maya, and when?"}


class Counting:
    """Wraps a runtime client, counts calls and can be told to fail or wait."""

    def __init__(self, inner, error=None, gate=None):
        self.inner, self.error, self.gate, self.calls = inner, error, gate, 0

    def invoke(self, request, token, session_id):
        self.calls += 1
        if self.gate:
            self.gate.wait(5)
        if self.error:
            raise self.error
        return self.inner.invoke(request, token, session_id)


@pytest.fixture
def setup(tmp_path):
    def start(**wrap):
        deps = build(tmp_path / "t.sqlite")
        runtime = Counting(deps.runtime, **wrap)
        return create_app(replace(deps, runtime=runtime)), runtime

    return start


def sign_in(app, user="demo-a"):
    client = TestClient(app, base_url=BASE)
    client.get(f"/auth/login?user={user}", follow_redirects=False)
    client.headers["X-CSRF-Token"] = client.get("/api/session").json()["csrf"]
    return client


def submit(client, body=MAYA, key=None):
    return client.post(
        "/api/investigations", json=body, headers={"Idempotency-Key": key or str(uuid.uuid4())}
    )


def settle(client, request_id):
    for _ in range(300):
        item = client.get(f"/api/investigations/{request_id}").json()
        if item["status"] not in ("accepted", "running", "validating"):
            return item
        time.sleep(0.01)
    raise AssertionError("did not settle")


def test_one_request_is_followed_through_every_view(setup):
    client = sign_in(setup()[0])
    accepted = submit(client)
    assert accepted.status_code == 202
    request_id = accepted.json()["request_id"]
    item = settle(client, request_id)
    assert item["status"] == "completed"
    assert item["answer"]["due_date"] == "2026-12-15"

    trace = client.get(f"/api/investigations/{request_id}/trace").json()
    assert {s["request_id"] for s in trace["spans"]} == {request_id}
    assert {s["trace_id"] for s in trace["spans"]} == {trace["trace_id"]}
    ids = {s["span_id"] for s in trace["spans"]}
    assert [s["name"] for s in trace["spans"] if s["parent_id"] not in ids] == ["workspace.request"]
    assert trace["usage"]["model_calls"] == 2
    assert trace["cloudwatch"]["state"] == "not_applicable"

    audit = client.get(f"/api/investigations/{request_id}/audit").json()
    assert [e["operation"] for e in audit["events"]] == ["investigate", "get_thread"]
    assert client.get("/api/threads/maya").json()["latest"]["request_id"] == request_id


def test_mail_is_scoped_to_the_signed_in_mailbox(setup):
    app, _ = setup()
    a, b = sign_in(app), sign_in(app, "demo-b")
    assert len(a.get("/api/threads").json()) == 6
    assert [t["thread_id"] for t in b.get("/api/threads").json()] == ["river"]
    foreign, missing = a.get("/api/threads/river"), a.get("/api/threads/nothing")
    assert (foreign.status_code, foreign.json()) == (missing.status_code, missing.json())
    assert foreign.status_code == 404
    assert submit(a, {"thread_id": "river", "question": "What is this?"}).status_code == 404
    assert MARKER not in a.get("/api/threads").text


def test_results_traces_and_audit_belong_to_one_user(setup):
    app, _ = setup()
    a, b = sign_in(app), sign_in(app, "demo-b")
    request_id = submit(a).json()["request_id"]
    settle(a, request_id)
    for path in ("", "/trace"):
        assert b.get(f"/api/investigations/{request_id}{path}").status_code == 404
    assert b.get(f"/api/investigations/{request_id}/audit").status_code == 403


def test_every_route_needs_a_session(setup):
    client = TestClient(setup()[0], base_url=BASE)
    for path in ("threads", "threads/maya", "investigations/x", "investigations/x/trace"):
        assert client.get(f"/api/{path}").status_code == 401
    assert submit(client).status_code == 401


def test_mutations_need_the_csrf_token_and_own_origin(setup):
    client = sign_in(setup()[0])
    key = {"Idempotency-Key": "k" * 20}
    evil = client.post(
        "/api/investigations", json=MAYA, headers={**key, "Origin": "https://evil.invalid"}
    )
    assert evil.status_code == 403
    client.headers["X-CSRF-Token"] = "wrong"
    assert submit(client).status_code == 403


def test_unexpected_host_is_rejected(setup):
    client = TestClient(setup()[0], base_url="http://rebind.invalid")
    assert client.get("/api/session").status_code == 400


def test_simultaneous_duplicates_run_once(setup):
    app, runtime = setup()
    client = sign_in(app)
    with ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(lambda _: submit(client, key="same-key-0123456789"), range(8)))
    assert {r.status_code for r in replies} == {202}
    (request_id,) = {r.json()["request_id"] for r in replies}
    settle(client, request_id)
    assert runtime.calls == 1


def test_key_reuse_with_another_payload_conflicts(setup):
    client = sign_in(setup()[0])
    submit(client, key="same-key-0123456789")
    other = submit(client, {**MAYA, "question": "Something else?"}, key="same-key-0123456789")
    assert (other.status_code, other.json()["detail"]) == (409, "idempotency_key_reused")


def test_reading_results_never_invokes_the_runtime(setup):
    app, runtime = setup()
    client = sign_in(app)
    request_id = submit(client).json()["request_id"]
    settle(client, request_id)
    for _ in range(3):
        client.get("/api/threads/maya")
        client.get(f"/api/investigations/{request_id}/trace")
        client.get(f"/api/investigations/{request_id}/audit")
    assert runtime.calls == 1


def test_capacity_is_bounded(setup):
    gate = threading.Event()
    client = sign_in(setup(gate=gate)[0])
    codes = [submit(client).status_code for _ in range(13)]
    gate.set()
    assert codes == [202] * 12 + [429]


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (DispatchError("runtime_unreachable"), "failed"),
        (DispatchError("connection_lost", ambiguous=True), "unknown_outcome"),
    ],
)
def test_dispatch_failures_are_visible_and_not_retried(setup, error, status):
    app, runtime = setup(error=error)
    client = sign_in(app)
    key = str(uuid.uuid4())
    request_id = submit(client, key=key).json()["request_id"]
    item = settle(client, request_id)
    assert (item["status"], item["error_code"], item["answer"]) == (status, error.code, None)
    assert submit(client, key=key).json()["request_id"] == request_id
    assert runtime.calls == 1


def test_restart_never_redispatches(tmp_path):
    ledger = Ledger(tmp_path / "r.sqlite")
    waiting, _ = ledger.accept("s", "key-1", "maya", "q", "local", "v")
    sent, _ = ledger.accept("s", "key-2", "maya", "q", "local", "v")
    assert ledger.claim(sent.id)
    assert not ledger.claim(sent.id)
    restarted = Ledger(tmp_path / "r.sqlite")
    restarted.recover()
    assert restarted.get("s", waiting.id).status == "failed"
    assert restarted.get("s", sent.id).status == "unknown_outcome"
    assert not restarted.claim(waiting.id)


def test_isolation_check_records_a_linked_denial(setup):
    app, _ = setup()
    client = sign_in(app)
    parent = submit(client).json()["request_id"]
    settle(client, parent)
    reply = client.post("/api/isolation-check", json={"parent_request_id": parent})
    assert (reply.status_code, reply.json()["decision"]) == (200, "deny")
    assert reply.json()["returned_messages"] == 0
    events = client.get(f"/api/investigations/{parent}/audit").json()["events"]
    assert events[-1]["reason"] == "owner_mismatch"
    assert events[-1]["parent_request_id"] == parent
    assert "river" not in json.dumps(events) + reply.text
    b = sign_in(app, "demo-b")
    denied = b.post("/api/isolation-check", json={"parent_request_id": parent})
    assert denied.status_code == 403


def test_isolation_target_cannot_be_chosen(setup):
    client = sign_in(setup()[0])
    body = {"parent_request_id": str(uuid.uuid4()), "thread_id": "river"}
    assert client.post("/api/isolation-check", json=body).status_code == 422


def test_live_mode_refuses_the_test_identity(tmp_path):
    with pytest.raises(ValueError, match="no test identity"):
        create_app(replace(build(tmp_path / "x.sqlite"), mode="live"))


def test_ledger_holds_no_tokens_or_mail(setup, tmp_path):
    client = sign_in(setup()[0])
    settle(client, submit(client).json()["request_id"])
    raw = b"".join(p.read_bytes() for p in tmp_path.glob("t.sqlite*"))
    assert b"eyJ" not in raw
    assert b"Our review moved up" not in raw


# Cognito code flow


def cognito(issuer, **id_claims):
    seen = {}

    def serve(request):
        seen[request.url.path] = form = dict(parse_qs(request.content.decode()))
        if request.url.path != "/oauth2/token":
            return httpx.Response(200)
        assert form["code_verifier"]
        claims = {"token_use": "id", "aud": CLIENT_ID, "nonce": seen["nonce"]} | id_claims
        tokens = {
            "access_token": issuer.token(),
            "id_token": issuer.token(**claims),
            "refresh_token": "refresh",
        }
        return httpx.Response(200, json=tokens)

    login = CognitoLogin(
        "https://login.invalid",
        CLIENT_ID,
        SCOPE,
        BASE,
        issuer.verifier(),
        httpx.MockTransport(serve),
    )
    return login, seen


@pytest.fixture
def code_flow(tmp_path):
    def start(**id_claims):
        login, seen = cognito(LocalIssuer(), **id_claims)
        deps = replace(build(tmp_path / "c.sqlite"), local_login=None, login=login)
        client = TestClient(create_app(deps), base_url=BASE)
        to = client.get("/auth/login", follow_redirects=False).headers["location"]
        query = {k: v[0] for k, v in parse_qs(urlsplit(to).query).items()}
        seen["nonce"] = query["nonce"]
        return client, query, seen

    return start


def finish(client, state):
    return client.get(f"/auth/callback?code=abc&state={state}", follow_redirects=False)


def test_code_flow_signs_in_and_keeps_tokens_server_side(code_flow):
    client, query, seen = code_flow()
    assert query["code_challenge_method"] == "S256"
    assert query["scope"] == f"openid {SCOPE}"
    reply = finish(client, query["state"])
    cookie = reply.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    session = client.get("/api/session")
    assert session.json()["user"]["mailbox"] == "A"
    assert "eyJ" not in session.text + cookie
    out = client.post("/auth/logout", headers={"X-CSRF-Token": session.json()["csrf"]})
    assert out.json()["redirect"].startswith("https://login.invalid/logout")
    assert seen["/oauth2/revoke"]["token"] == ["refresh"]
    assert client.get("/api/threads").status_code == 401


def test_state_is_single_use_and_bound_to_the_browser(code_flow):
    client, query, _ = code_flow()
    client.cookies.clear()
    assert finish(client, query["state"]).headers["location"] == "/?sign_in=failed"
    assert client.get("/api/session").json()["user"] is None


@pytest.mark.parametrize("claims", [{"nonce": "x"}, {"aud": "other"}, {"sub": "someone-else"}])
def test_bad_id_tokens_are_rejected(code_flow, claims):
    client, query, _ = code_flow(**claims)
    assert finish(client, query["state"]).headers["location"] == "/?sign_in=failed"


# AgentCore transport

INVOKE = InvokeRequest(
    operation="isolation_check",
    request_id=str(uuid.uuid4()),
    trace_id="a" * 32,
    parent_span_id="b" * 16,
)


@pytest.mark.parametrize(
    ("reply", "code", "ambiguous"),
    [
        (httpx.Response(401), "token_rejected", False),
        (httpx.Response(429), "throttled", False),
        (httpx.Response(424), "runtime_error", True),
        (httpx.Response(500), "runtime_error", True),
        (httpx.Response(200, json={"surprise": 1}), "invalid_response", True),
        (httpx.ConnectError("x"), "runtime_unreachable", False),
        (httpx.ReadTimeout("x"), "connection_lost", True),
    ],
)
def test_transport_separates_rejected_from_ambiguous(reply, code, ambiguous):
    def serve(request):
        assert request.headers["authorization"] == "Bearer token"
        assert len(request.headers["x-amzn-bedrock-agentcore-runtime-session-id"]) >= 33
        assert request.url.raw_path.startswith(b"/runtimes/arn%3Aaws%3A")
        if isinstance(reply, Exception):
            raise reply
        return reply

    arn = "arn:aws:bedrock-agentcore:us-east-1:111122223333:runtime/demo"
    client = AgentCoreRuntime(arn, "us-east-1", httpx.MockTransport(serve))
    with pytest.raises(DispatchError) as caught:
        client.invoke(INVOKE, "token", str(uuid.uuid4()))
    assert (caught.value.code, caught.value.ambiguous) == (code, ambiguous)


def test_clock_skew_shifts_spans_without_changing_durations():
    span = SpanRecord(
        request_id="r",
        trace_id="t",
        span_id="s",
        parent_id=None,
        name="runtime.handle",
        service="agentcore",
        start_us=9_000,
        duration_us=600,
        outcome="ok",
        attributes={},
    )
    (moved,), shift = align([span], 1_000, 2_000)
    assert (moved.start_us, moved.duration_us, shift) == (1_200, 600, -7_800)
    assert align([span], 8_000, 10_000) == ([span], 0)


def test_local_issuer_is_unmistakable():
    assert ISSUER.endswith(".invalid")
