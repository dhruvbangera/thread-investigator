import json

import pytest
from conftest import MARKER

from investigator.budget import BudgetExceeded, Limits
from investigator.mail import MailStore
from investigator.policy import AccessDenied, AuditUnavailable


def test_owner_reads_own_thread_in_order(make_mail):
    mail = make_mail()
    result = mail.get_thread("maya")
    assert [m["id"] for m in result["messages"]] == ["maya-01", "maya-02", "maya-03"]
    assert mail.delivered == {"maya-01", "maya-02", "maya-03"}
    event = mail.audit.events[-1]
    assert (event.decision, event.reason, event.returned_messages) == ("allow", "owner_verified", 3)


@pytest.mark.parametrize(
    ("target", "reason"),
    [
        ("river", "owner_mismatch"),
        ("alex", "outside_investigation"),
        ("nope", "unknown_target"),
    ],
)
def test_denials_look_identical_to_the_caller_and_return_nothing(make_mail, target, reason):
    mail = make_mail()
    with pytest.raises(AccessDenied) as caught:
        mail.get_thread(target)
    assert str(caught.value) == "That thread is not available to this investigation."
    assert mail.delivered == set()
    event = mail.audit.events[-1]
    assert (event.decision, event.reason, event.returned_messages) == ("deny", reason, 0)
    dumped = event.model_dump_json()
    assert target not in dumped
    assert MARKER not in dumped


def test_search_filters_by_scope_before_matching(make_mail):
    mail = make_mail(allowed=("maya", "leo", "river"))
    assert [h["thread_id"] for h in mail.search_threads("", 5)] == ["maya", "leo"]
    assert mail.search_threads("materials", 5) == []
    assert MARKER not in json.dumps(mail.search_threads("revised", 5))


def test_search_limit_is_capped(make_mail, store):
    mail = make_mail(allowed=tuple(t.thread_id for t in store.threads_for("A")))
    assert len(mail.search_threads("", 99)) == 5


def test_read_fails_closed_when_audit_cannot_be_written(make_mail):
    def broken(_event):
        raise OSError("log group missing")

    mail = make_mail(sink=broken)
    with pytest.raises(AuditUnavailable):
        mail.get_thread("maya")
    assert mail.delivered == set()


def test_tool_budget_counts_denied_attempts(make_mail):
    mail = make_mail(limits=Limits(tool_calls=2))
    mail.get_thread("maya")
    with pytest.raises(AccessDenied):
        mail.get_thread("river")
    with pytest.raises(BudgetExceeded, match="tool_calls"):
        mail.get_thread("maya")


def test_long_threads_keep_newest_messages_and_report_truncation(make_mail):
    messages = [
        {
            "id": f"long-{i:02}",
            "sender": "Pat Doe",
            "role": "counterparty",
            "sent_at": f"2026-12-{i:02}T09:00:00-05:00",
            "text": "é" * 1000,
        }
        for i in range(1, 11)
    ]
    data = {
        "version": "t",
        "timezone": "America/Indiana/Indianapolis",
        "as_of": "2026-12-14T10:00:00-05:00",
        "threads": [{"thread_id": "long", "mailbox": "A", "subject": "Long", "messages": messages}],
    }
    mail = make_mail(
        allowed=("long",), limits=Limits(evidence_bytes=6500), mail=MailStore.model_validate(data)
    )
    result = mail.get_thread("long")
    assert result["truncated"] is True
    assert [m["id"] for m in result["messages"]] == ["long-08", "long-09", "long-10"]
    assert mail.delivered == {"long-08", "long-09", "long-10"}
