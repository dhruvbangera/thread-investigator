import json

from conftest import MARKER, ROOT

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
