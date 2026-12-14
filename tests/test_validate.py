import pytest
from conftest import EXPECTED
from pydantic import ValidationError

from investigator.contracts import Answer
from investigator.validate import problems


def answer(**changes):
    base = {
        "state": "action_required",
        "action": "Send Maya the revised pricing sheet",
        "owner": "me",
        "due_date": "2026-12-15",
        "evidence_ids": ["maya-02", "maya-03"],
        "reason": "Maya moved the deadline.",
    }
    return Answer.model_validate(base | changes)


def delivered(store, thread_id):
    return {m.id: m for m in store.get(thread_id).messages}


@pytest.mark.parametrize("case", EXPECTED["cases"], ids=lambda c: c["thread_id"])
def test_every_labelled_answer_passes(store, case):
    fields = {k: case[k] for k in ("state", "action", "owner", "due_date", "evidence_ids")}
    labelled = Answer(reason="Labelled case.", **fields)
    assert problems(labelled, delivered(store, case["thread_id"])) == []


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"evidence_ids": ["maya-99"]}, "citation_not_delivered"),
        ({"evidence_ids": ["river-01"]}, "citation_not_delivered"),
        ({"evidence_ids": []}, "evidence_missing"),
        ({"evidence_ids": ["maya-02"]}, "deadline_not_cited"),
        ({"due_date": "2026-12-01"}, "deadline_before_evidence"),
        ({"action": None}, "action_missing"),
        ({"owner": None}, "owner_missing"),
        ({"state": "resolved"}, "resolved_with_action"),
    ],
)
def test_unsupported_answers_are_rejected(store, changes, code):
    assert code in problems(answer(**changes), delivered(store, "maya"))


def test_unknown_fields_and_states_are_rejected():
    with pytest.raises(ValidationError):
        answer(state="probably")
    with pytest.raises(ValidationError):
        Answer.model_validate({**answer().model_dump(), "mailbox": "B"})
