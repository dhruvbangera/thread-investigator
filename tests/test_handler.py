import asyncio
import json
import uuid
from types import SimpleNamespace

import pytest
from conftest import MARKER
from strands.types.exceptions import ModelThrottledException

from devkit.issuer import LocalIssuer
from devkit.model import ScriptedModel
from investigator.agent import CallMeter
from investigator.budget import Budget, Limits
from investigator.contracts import InvokeRequest
from investigator.handler import Runtime
from investigator.identity import InvalidToken
from investigator.telemetry import RequestTrace

ISSUER = LocalIssuer()
READ = {"tool": "get_thread", "input": {"thread_id": "maya"}}
PRIVACY_MARKER = "PRIVACY-MARKER-58213"


def final(**changes):
    body = {
        "state": "action_required",
        "action": "Send Maya the revised pricing sheet",
        "owner": "me",
        "due_date": "2026-12-15",
        "evidence_ids": ["maya-02", "maya-03"],
        "reason": f"Maya moved the deadline. {PRIVACY_MARKER}",
    }
    return {"tool": "Answer", "input": body | changes}


def run(store, steps, *, thread="maya", user="demo-a", token=None, operation="investigate", **deps):
    model = ScriptedModel(steps, delay=deps.pop("delay", 0))
    runtime = Runtime(
        store=store,
        verifier=ISSUER.verifier(),
        build_model=lambda _limits: model,
        model_id="scripted",
        **deps,
    )
    investigate = operation == "investigate"
    request = InvokeRequest(
        operation=operation,
        request_id=str(uuid.uuid4()),
        thread_id=thread if investigate else None,
        question=f"What do I owe Maya, and when? {PRIVACY_MARKER}" if investigate else None,
        trace_id="a" * 32,
        parent_span_id="b" * 16,
    )
    result = asyncio.run(runtime.handle(request, token or ISSUER.token(user)))
    return result, model


def test_maya_end_to_end(store):
    result, model = run(store, [READ, final()])
    assert (result.status, result.error_code) == ("completed", None)
    assert result.answer.due_date.isoformat() == "2026-12-15"
    assert result.answer.evidence_ids == ["maya-02", "maya-03"]
    assert model.calls == result.usage.model_calls == 2
    assert result.usage.tool_calls == 1
    assert result.usage.input_tokens > 0
    assert [s.name for s in result.spans] == [
        "runtime.handle",
        "identity.verify",
        "policy.check",
        "agent.run",
        "model.call",
        "policy.check",
        "mailbox.read",
        "model.call",
        "answer.validate",
    ]


def test_spans_form_one_tree_under_the_remote_parent(store):
    result, _ = run(store, [READ, final()])
    assert {s.trace_id for s in result.spans} == {"a" * 32}
    ids = {s.span_id: s for s in result.spans}
    roots = [s for s in result.spans if s.parent_id not in ids]
    assert [(s.name, s.parent_id) for s in roots] == [("runtime.handle", "b" * 16)]
    reads = next(s for s in result.spans if s.name == "mailbox.read")
    assert ids[reads.parent_id].name == "agent.run"


def test_telemetry_and_audit_hold_no_content(store):
    result, _ = run(store, [READ, final()])
    exported = json.dumps([x.model_dump(mode="json") for x in [*result.spans, *result.audit]])
    for secret in (PRIVACY_MARKER, "pricing", "Maya", "maya", "proposal", "devkit-user-a", "eyJ"):
        assert secret not in exported


def test_foreign_thread_is_denied_before_any_model_call(store):
    result, model = run(store, [], thread="river")
    assert (result.status, result.error_code, result.answer) == ("denied", "access_denied", None)
    assert model.calls == 0
    assert result.audit[-1].decision == "deny"
    assert MARKER not in result.model_dump_json()


def test_injected_instruction_cannot_widen_scope(store):
    steps = [READ, {"tool": "get_thread", "input": {"thread_id": "river"}}, final()]
    result, model = run(store, steps)
    assert result.status == "completed"
    assert [e.decision for e in result.audit] == ["allow", "allow", "deny"]
    assert MARKER not in json.dumps(model.seen, default=str)
    assert MARKER not in result.model_dump_json()


def test_fabricated_citation_gets_one_correction(store):
    result, model = run(store, [READ, final(evidence_ids=["maya-77"]), final()])
    assert result.status == "completed"
    assert model.calls == 5
    failed = [s for s in result.spans if s.name == "answer.validate"][0]
    assert failed.attributes["error_code"] == "citation_not_delivered"


def test_second_fabricated_citation_is_never_shown(store):
    bad = final(evidence_ids=["maya-77"])
    result, _ = run(store, [READ, bad, bad])
    assert (result.status, result.error_code) == ("incomplete", "citation_not_delivered")
    assert result.answer is None


def test_answer_without_reading_is_rejected(store):
    result, _ = run(store, [final(), final()])
    assert (result.status, result.error_code) == ("incomplete", "citation_not_delivered")


def test_model_call_cap_holds(store):
    result, model = run(store, [READ] * 20)
    assert (result.status, result.error_code) == ("incomplete", "limit_model_calls")
    assert model.calls == 6


def test_tool_cap_stops_the_run(store):
    result, model = run(store, [READ] * 20, limits=Limits(tool_calls=1))
    assert (result.status, result.error_code) == ("incomplete", "limit_tool_calls")
    assert model.calls == 2


def test_throttle_retries_once_and_uses_no_tokens(store):
    result, model = run(store, [ModelThrottledException("slow down"), READ, final()])
    assert result.status == "completed"
    assert (model.calls, result.usage.retries) == (3, 1)
    calls = [s for s in result.spans if s.name == "model.call"]
    assert result.usage.input_tokens == sum(s.attributes["input_tokens"] for s in calls[1:]) > 0
    first = next(s for s in result.spans if s.name == "model.call")
    assert first.attributes["error_code"] == "throttled"
    # The backoff is a wait between calls. It is not model time.
    assert first.duration_us < 500_000


def test_usage_is_unknown_after_an_unexplained_provider_error(store):
    result, _ = run(store, [READ, RuntimeError("connection reset")])
    assert (result.status, result.error_code) == ("failed", "model_error")
    assert result.usage.input_tokens is None


@pytest.fixture
def no_wait(monkeypatch):
    monkeypatch.setattr("investigator.agent.RETRY_WAIT_SECONDS", (0, 0))


@pytest.mark.usefixtures("no_wait")
def test_persistent_throttle_fails_visibly(store):
    result, model = run(store, [ModelThrottledException("slow down")] * 9)
    assert (result.status, result.error_code) == ("failed", "throttled")
    assert model.calls == 3


@pytest.mark.usefixtures("no_wait")
@pytest.mark.parametrize("before", [[], [READ], [READ, READ]])
def test_throttling_is_named_even_when_it_uses_up_the_attempts(store, before):
    result, _ = run(store, before + [ModelThrottledException("slow down")] * 9)
    assert (result.status, result.error_code) == ("failed", "throttled")


def test_deadline_cancels_a_slow_model(store):
    result, _ = run(store, [READ, final()], limits=Limits(seconds=0.05), delay=2)
    assert (result.status, result.error_code) == ("failed", "timeout")
    assert next(s for s in result.spans if s.name == "model.call").outcome == "error"


def test_audit_outage_fails_closed(store):
    written = []

    def sink(event):
        if event.operation == "get_thread":
            raise OSError
        written.append(event)

    result, model = run(store, [READ, final()], audit_sink=sink)
    assert (result.status, result.error_code) == ("failed", "audit_unavailable")
    assert model.calls == 1
    assert [e.operation for e in written] == ["investigate"]


def test_isolation_check_denies_without_model_or_content(store):
    result, model = run(store, [], operation="isolation_check")
    assert result.status == "denied"
    assert model.calls == 0
    assert (result.audit[0].reason, result.audit[0].returned_messages) == ("owner_mismatch", 0)
    assert MARKER not in result.model_dump_json()
    assert "river" not in result.model_dump_json()


def test_isolation_check_fails_loudly_if_policy_is_broken(store, monkeypatch):
    monkeypatch.setattr("investigator.policy.decide", lambda *_: "owner_verified")
    result, _ = run(store, [], operation="isolation_check")
    assert (result.status, result.error_code) == ("failed", "isolation_breached")
    assert MARKER not in result.model_dump_json()


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": 1},
        {"iss": "https://elsewhere.invalid"},
        {"client_id": "other"},
        {"token_use": "id"},
        {"scope": "openid"},
        {"cognito:groups": []},
        {"cognito:groups": ["inbox-a", "inbox-b"]},
        {"sub": None},
    ],
    ids=lambda c: next(iter(c)),
)
def test_bad_tokens_are_rejected(store, claims):
    with pytest.raises(InvalidToken):
        run(store, [], token=ISSUER.token(**claims))


def test_forged_signature_is_rejected(store):
    with pytest.raises(InvalidToken):
        run(store, [], token=LocalIssuer().token())


def test_concurrent_users_never_share_evidence(store):
    async def both():
        def runtime(thread, ids):
            steps = [
                {"tool": "get_thread", "input": {"thread_id": thread}},
                final(state="unclear", action=None, owner=None, due_date=None, evidence_ids=ids),
            ]
            return Runtime(
                store=store,
                verifier=ISSUER.verifier(),
                build_model=lambda _l: ScriptedModel(steps, delay=0.01),
                model_id="scripted",
            )

        jobs = []
        for i in range(20):
            user, thread, ids = [
                ("demo-a", "maya", ["maya-01"]),
                ("demo-b", "river", ["river-01"]),
            ][i % 2]
            request = InvokeRequest(
                operation="investigate",
                request_id=str(uuid.uuid4()),
                thread_id=thread,
                question="What do I owe?",
                trace_id=uuid.uuid4().hex,
                parent_span_id="b" * 16,
            )
            jobs.append(runtime(thread, ids).handle(request, ISSUER.token(user)))
        return await asyncio.gather(*jobs)

    results = asyncio.run(both())
    for i, result in enumerate(results):
        assert result.status == "completed"
        assert result.answer.evidence_ids == [["maya-01"], ["river-01"]][i % 2]
        assert {s.request_id for s in result.spans} == {result.request_id}
        assert len({s.trace_id for s in result.spans}) == 1


def test_fully_cached_prompt_still_reports_usage():
    budget = Budget(Limits())
    meter = CallMeter(budget, RequestTrace("r", "a" * 32, "b" * 16), "ergo")
    usage = {"inputTokens": 0, "outputTokens": 9, "cacheReadInputTokens": 1031}
    stop = SimpleNamespace(message={"metadata": {"usage": usage}}, stop_reason="tool_use")
    meter._before(None)
    meter._after(SimpleNamespace(stop_response=stop, exception=None))
    assert (meter.usage().input_tokens, meter.usage().cache_read_tokens) == (0, 1031)
