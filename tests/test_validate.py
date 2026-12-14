import pytest
from conftest import EXPECTED
from pydantic import ValidationError

from investigator.contracts import Answer
from investigator.validate import DATE_CUE, problems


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


@pytest.mark.parametrize(
    "text",
    """by Tuesday|by Tue|Thurs at the latest|due Wed.|before noon tomorrow|tonight please|by EOD|COB
end of the month|next week|next month|Dec 18|December 18th|18 December|18 Dec|18th of December
2026-12-18|12/18|18/12/2026|18.12.2026|by the 18th|the 3rd works|in 4 days|in four days
within two weeks|in a fortnight|five working days from now|by 5pm|by 3 p.m.|by 17:00
this afternoon""".replace("\n", "|").split("|"),
)
def test_everyday_deadlines_count_as_dated(text):
    assert DATE_CUE.search(text)


@pytest.mark.parametrize(
    "text",
    [
        "I still need the revised pricing sheet.",
        "We may need 40 units, about 3 per desk.",
        "She sat with the second draft and marked it up.",
        "Version 2 costs 18 dollars, and 5 novels marked 12.",
    ],
)
def test_text_without_a_date_is_not_dated(text):
    assert not DATE_CUE.search(text)
