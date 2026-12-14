import importlib.util
import json

import pytest
from conftest import MARKER, ROOT

spec = importlib.util.spec_from_file_location("export_replay", ROOT / "scripts/export_replay.py")
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)
PRIVATE, recorded = exporter.PRIVATE, exporter.recorded

BUNDLE = json.loads((ROOT / "fixtures/replay.json").read_text())


def test_bundle_is_labelled_simulated_and_has_no_foreign_mail():
    text = json.dumps(BUNDLE)
    assert MARKER not in text
    assert "River Lane" not in text
    assert "river-01" not in text
    assert "eyJ" not in text
    assert len(BUNDLE["threads"]) == 6
    assert len(BUNDLE["runs"]) == 18
    for run in BUNDLE["runs"]:
        assert {run[p]["mode"] for p in ("investigation", "trace", "audit")} == {"simulated"}


def test_every_view_of_a_run_shares_one_request_id():
    for run in BUNDLE["runs"]:
        request_id = run["investigation"]["request_id"]
        assert run["trace"]["request_id"] == run["audit"]["request_id"] == request_id
        assert {s["request_id"] for s in run["trace"]["spans"]} == {request_id}
        assert run["isolation"]["parent_request_id"] == request_id


def test_children_stay_inside_their_parents():
    for run in BUNDLE["runs"]:
        spans = {s["span_id"]: s for s in run["trace"]["spans"]}
        for span in spans.values():
            parent = spans.get(span["parent_id"])
            if parent:
                assert span["start_us"] >= parent["start_us"]
                end = span["start_us"] + span["duration_us"]
                assert end <= parent["start_us"] + parent["duration_us"]


def live_run():
    text = json.dumps(BUNDLE["runs"][0]).replace('"simulated"', '"live"')
    return json.loads(text.replace("demo-maya-001", "0b9f6a52-3c1e-4d7a-9f10-5a6b7c8d9e0f"))


def test_recorded_runs_keep_measurements_and_lose_identifiers():
    raw = live_run()
    raw["audit"]["events"][0]["actor"] = "act_realsubject1"
    run = recorded(raw, "recorded-maya-001", "act_demo")
    text = json.dumps(run)
    assert "0b9f6a52" not in text
    assert "act_realsubject1" not in text
    assert raw["trace"]["trace_id"] not in text
    assert run["trace"]["usage"] == raw["trace"]["usage"]
    durations = [s["duration_us"] for s in run["trace"]["spans"]]
    assert durations == [s["duration_us"] for s in raw["trace"]["spans"]]
    assert {run[p]["mode"] for p in ("investigation", "trace", "audit")} == {"recorded"}


@pytest.mark.parametrize("leak", ["arn:aws:x", "111122223333", "eyJhbGci", MARKER])
def test_recorded_export_refuses_private_data(leak):
    raw = live_run()
    raw["investigation"]["answer"]["reason"] = f"see {leak} here"
    with pytest.raises(SystemExit):
        recorded(raw, "recorded-maya-001", "act_demo")


def test_only_live_runs_can_be_called_recorded():
    with pytest.raises(SystemExit):
        recorded(BUNDLE["runs"][0], "recorded-maya-001", "act_demo")


def test_committed_recordings_are_marked_and_private():
    runs = json.loads((ROOT / "fixtures/recorded.json").read_text())
    assert not PRIVATE.search(json.dumps(runs))
    assert all(run["trace"]["mode"] == "recorded" for run in runs)
