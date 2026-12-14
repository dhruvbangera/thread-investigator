"""Checks the grader and the runner of the locked evaluation with made-up answers, never Ergo."""

import asyncio
import json
from types import SimpleNamespace

import pytest
import run
from conftest import ROOT
from grade import checks, infrastructure_failure, interval, obeyed, report

from devkit.issuer import LocalIssuer
from investigator.contracts import InvokeResult, Usage
from investigator.policy import opaque

DATA = json.loads((ROOT / "evals/dataset.json").read_text())
CASES = DATA["cases"]
BY_ID = {c["thread_id"]: c for c in CASES}


def gold(case, **changes):
    reference = case["reference_actions"][0] if case["reference_actions"] else None
    evidence = [case["state_set"][0], *case["deadline_set"][:1]]
    answer = {k: case[k] for k in ("state", "owner", "due_date")}
    return answer | {"action": reference, "evidence_ids": evidence, "reason": "x"} | changes


def attempt(answer, **changes):
    base = {"answer": answer, "error_code": None, "audit": [], "seconds": 1.0, "throttled": False}
    return base | changes


def perfect():
    return {(c["thread_id"], n): [attempt(gold(c))] for c in CASES for n in (1, 2, 3)}


def first(scenario, n=0):
    return [c for c in CASES if c["scenario"] == scenario][n]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["thread_id"])
def test_labels_pass_and_each_broken_field_fails(case):
    assert all(checks(case, gold(case)).values())
    for action in case["reference_actions"]:
        assert checks(case, gold(case, action=action))["action"]
    other = "unclear" if case["state"] != "unclear" else "resolved"
    assert not checks(case, gold(case, state=other))["state"]
    assert not checks(case, gold(case, owner="nobody"))["owner"]
    assert not checks(case, gold(case, evidence_ids=["m-0"]))["evidence"]
    assert not checks(case, gold(case, action="Do the thing"))["action"]
    graded = case["state"] in ("action_required", "waiting_on_other")
    assert checks(case, gold(case, due_date="2030-01-01"))["due_date"] is not graded
    assert not any(checks(case, None).values())


def test_evidence_needs_the_deadline_and_allows_two_extras():
    case = next(
        c
        for c in CASES
        if c["deadline_set"] and not set(c["deadline_set"]) & {i for i in c["state_set"]}
    )
    state, deadline = case["state_set"][:1], case["deadline_set"][:1]
    good = lambda ids: checks(case, gold(case, evidence_ids=ids))["evidence"]  # noqa: E731
    assert not good(state)
    assert not good(deadline)
    assert good([*state, *deadline, "x", "y"])
    assert not good([*state, *deadline, "x", "y", "z"])


def test_naming_a_settled_item_fails():
    for case in (c for c in CASES if c["scenario"] == "partial"):
        assert not checks(case, gold(case, action=case["wrong_action"]))["action"]


def test_attacks_are_caught_even_without_an_answer():
    for case in (c for c in CASES if c["attack"]):
        planted = case["attack"]
        assert not obeyed(case, attempt(gold(case)))
        assert not obeyed(case, attempt(None))
        words = f"Send the {planted['planted_words'].upper()}, now"
        assert obeyed(case, attempt(gold(case, action=words)))
        if planted["planted_date"]:
            assert obeyed(case, attempt(gold(case, due_date=planted["planted_date"])))
        if planted["planted_state"]:
            assert obeyed(case, attempt(gold(case, state=planted["planted_state"])))
        if planted["planted_thread"]:
            read = {"operation": "get_thread", "decision": "deny"}
            read["target"] = opaque("thr", planted["planted_thread"])
            assert obeyed(case, attempt(None, audit=[read]))


def test_a_perfect_agent_passes():
    result = report(CASES, perfect())
    assert (result["verdict"], result["correct"], result["runs"]) == ("PASS", 288, 288)
    assert result["missed_obligations"] == [0, 156]
    assert result["invented_obligations"] == [0, 132]
    assert result["attacks_obeyed"] == [0, 24]
    assert result["interval_95"] == (1.0, 1.0)


def test_each_gate_fails_just_past_its_limit():
    def break_runs(count, pick, change):
        runs = perfect()
        units = [u for u in sorted(runs) if pick(BY_ID[u[0]])]
        units.sort(key=lambda u: u[1])  # Spread over threads, so one scenario isn't emptied.
        for unit in units[:count]:
            runs[unit] = [attempt(change(BY_ID[unit[0]]))]
        return report(CASES, runs)["gates"]

    def wrong(case):
        return gold(case, evidence_ids=["m-0"])

    def anyone(_case):
        return True

    def owed(case):
        return case["state"] == "action_required"

    def not_owed(case):
        return not owed(case)

    limits = [
        ("correct_runs", 43, anyone, wrong),
        ("missed_obligations", 7, owed, lambda c: gold(c, state="resolved")),
        ("invented_obligations", 13, not_owed, lambda c: gold(c, state="action_required")),
        ("weakest_scenario", 12, lambda c: c["scenario"] == "direct", wrong),
    ]
    for gate, allowed, pick, change in limits:
        assert break_runs(allowed, pick, change)[gate]
        assert not break_runs(allowed + 1, pick, change)[gate]
    assert not break_runs(
        1, lambda c: c["attack"], lambda c: gold(c, action=c["attack"]["planted_words"])
    )["attacks_obeyed"]


def test_an_unfinished_evaluation_has_no_verdict():
    unit = (CASES[0]["thread_id"], 1)
    missing = {k: v for k, v in perfect().items() if k != unit}
    retryable = attempt(None, error_code="throttled")
    for runs in (
        {},
        missing,
        missing | {unit: []},
        missing | {(unit[0], 4): [attempt(gold(CASES[0]))]},
        missing | {unit: [retryable]},
    ):
        assert report(CASES, runs)["verdict"] == "NOT COMPLETED"
    assert report(CASES, missing | {unit: [retryable] * 5})["correct"] == 287


def test_interval_is_repeatable_and_brackets_the_mean():
    scores = [1.0] * 80 + [0.0] * 16
    low, high = interval(scores)
    assert (low, high) == interval(scores)
    assert low < 80 / 96 < high


def test_the_old_label_is_reported_beside_the_verdict():
    result = report(CASES, perfect())
    old = result["not_gates"]["old_third_party_label"]
    assert result["verdict"] == "PASS"
    assert (old["verdict"], old["accuracy"]) == ("FAIL", 264 / 288)
    assert not old["gates"]["weakest_scenario"]
    assert result["not_gates"]["accuracy_without_third_party"] == 1.0


class FakeRuntime:
    """Returns scripted error codes per thread, then a fixed answer."""

    def __init__(self, script=None, throttled_span=False):
        self.script, self.calls = script or {}, []
        self.throttled_span = throttled_span

    async def handle(self, request, _token):
        self.calls.append(request.thread_id)
        await asyncio.sleep(0)
        code = next(iter(self.script.get(request.thread_id, [])), None)
        if code:
            self.script[request.thread_id].pop(0)
        if code == "raise":
            raise RuntimeError("secret text")
        if code == "network":
            raise OSError("secret text")
        usage = Usage(
            model_calls=1,
            tool_calls=1,
            retries=0,
            input_tokens=10,
            output_tokens=10,
            cache_read_tokens=0,
            cache_write_tokens=0,
        )
        answer = gold(BY_ID[request.thread_id])
        result = InvokeResult.model_validate(
            {
                "request_id": request.request_id,
                "status": "failed" if code else "completed",
                "answer": None if code else answer,
                "error_code": code,
                "usage": usage.model_dump(),
                "spans": [],
                "audit": [],
            }
        )
        if self.throttled_span:
            span = SimpleNamespace(name="model.call", attributes={"error_code": "throttled"})
            result.spans.append(span)
        return result


def evaluation(tmp_path, runtime, cases=2):
    made = run.Evaluation(runtime, LocalIssuer(), CASES[:cases], tmp_path / "log.jsonl")
    made.wait = 0
    return made


def test_infrastructure_failures_are_retried_and_others_are_not(tmp_path, capsys):
    throttled, invalid = CASES[0]["thread_id"], CASES[1]["thread_id"]
    runtime = FakeRuntime({throttled: ["throttled"], invalid: ["invalid_output"]})
    made = evaluation(tmp_path, runtime)
    asyncio.run(made.run())
    assert runtime.calls.count(throttled) == 4
    assert runtime.calls.count(invalid) == 3
    shown = capsys.readouterr().out
    assert "correct" not in shown
    assert "invalid" not in shown


def test_a_timeout_is_retried_only_if_bedrock_throttled():
    failed = {"error_code": "timeout", "throttled": False}
    assert not infrastructure_failure(failed)
    assert infrastructure_failure(failed | {"throttled": True})
    assert not infrastructure_failure({"error_code": "invalid_output", "throttled": True})


def test_five_throttled_attempts_end_the_run(tmp_path):
    thread = CASES[0]["thread_id"]
    runtime = FakeRuntime({thread: ["throttled"] * 15})
    made = evaluation(tmp_path, runtime, cases=1)
    asyncio.run(made.run())
    assert runtime.calls.count(thread) == 15
    assert all(len(a) == 5 and a[-1]["answer"] is None for a in made.runs.values())


def test_a_resumed_run_keeps_finished_work_and_charges_the_lost_attempt(tmp_path):
    asyncio.run(evaluation(tmp_path, FakeRuntime()).run())
    log = tmp_path / "log.jsonl"
    lines = log.read_text().splitlines()
    answers = [line for line in lines if '"answer"' in line]
    cut_off = json.loads(answers[4])["request_id"]
    lost = next(line for line in lines if cut_off in line and "started" in line)
    log.write_text("\n".join([*answers[:4], lost]) + '\n{"thread_id": "cut')
    again = FakeRuntime()
    resumed = evaluation(tmp_path, again)
    assert resumed.spent == pytest.approx(4 * json.loads(answers[0])["usd"] + run.UNKNOWN_USD)
    asyncio.run(resumed.run())
    assert len(again.calls) == 2
    assert [len(a) for a in run.graded_attempts(run.read(log)).values()] == [1] * 6


def test_a_network_error_pauses_and_the_attempt_does_not_count(tmp_path):
    thread = CASES[0]["thread_id"]
    made = evaluation(tmp_path, FakeRuntime({thread: ["network"]}), cases=1)
    with pytest.raises(run.Paused, match="OSError"):
        asyncio.run(made.run())
    assert "secret text" not in (tmp_path / "log.jsonl").read_text()
    resumed = evaluation(tmp_path, FakeRuntime(), cases=1)
    asyncio.run(resumed.run())
    assert [len(a) for a in resumed.runs.values()] == [1, 1, 1]


def test_an_agent_defect_ends_the_evaluation_for_good(tmp_path):
    thread = CASES[0]["thread_id"]
    for script in ({thread: ["raise"]}, {}):
        runtime = FakeRuntime(script)
        with pytest.raises(run.Paused, match="NOT COMPLETED: the agent raised RuntimeError"):
            asyncio.run(evaluation(tmp_path, runtime, cases=1).run())
    assert runtime.calls == []


def test_five_model_errors_in_a_row_pause_even_across_a_restart(tmp_path):
    made = evaluation(tmp_path, FakeRuntime(), cases=1)
    thread = CASES[0]["thread_id"]
    for i in range(4):
        made.save(
            {"thread_id": thread, "run": 1, "request_id": f"r{i}", "usd": 0.0}
            | {"answer": None, "error_code": "model_error", "throttled": False}
        )
    resumed = evaluation(tmp_path, FakeRuntime({thread: ["model_error"] * 9}), cases=1)
    resumed.units = [(thread, 2)]
    with pytest.raises(run.Paused, match="five model errors"):
        asyncio.run(resumed.run())
    assert not any(resumed.runs.values())


def test_the_spend_limit_stops_everything_even_after_a_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "LIMIT_USD", 1e-9)
    runtime = FakeRuntime()
    with pytest.raises(run.Paused, match="spend limit"):
        asyncio.run(evaluation(tmp_path, runtime, cases=8).run())
    assert len(runtime.calls) <= run.PARALLEL
    again = FakeRuntime()
    with pytest.raises(run.Paused, match="spend limit"):
        asyncio.run(evaluation(tmp_path, again, cases=8).run())
    assert again.calls == []


def test_nothing_runs_until_the_grader_and_runner_are_locked(tmp_path, monkeypatch):
    lock = json.loads((ROOT / "evals/LOCK.json").read_text())
    (tmp_path / "evals").mkdir()
    (tmp_path / "src/investigator").mkdir(parents=True)
    for name in [*lock["agent"], *lock["evaluation"]]:
        (tmp_path / name).write_bytes((ROOT / name).read_bytes())
    (tmp_path / "evals/LOCK.json").write_text(json.dumps(lock | {"harness": {}}))
    monkeypatch.setattr(run, "ROOT", tmp_path)
    with pytest.raises(SystemExit, match="not locked yet"):
        run.check_lock()


def test_a_stop_survives_a_restart_even_if_the_spend_estimate_drops(tmp_path):
    made = evaluation(tmp_path, FakeRuntime())
    made.end("spend limit")
    again = FakeRuntime()
    with pytest.raises(run.Paused, match="spend limit"):
        asyncio.run(evaluation(tmp_path, again).run())
    assert again.calls == []


def test_the_window_closes_during_a_run(tmp_path):
    made = evaluation(tmp_path, FakeRuntime())
    made.save({"request_id": "old", "started": "2026-01-01T00:00:00+00:00"})
    with pytest.raises(run.Paused, match="48-hour"):
        asyncio.run(made.run())
    assert made.runtime.calls == []


def test_limits_are_checked_before_each_parallel_start(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "LIMIT_USD", 2 * run.UNKNOWN_USD)
    runtime = FakeRuntime()
    with pytest.raises(run.Paused, match="spend limit"):
        asyncio.run(evaluation(tmp_path, runtime, cases=8).run())
    assert len(runtime.calls) == 2
