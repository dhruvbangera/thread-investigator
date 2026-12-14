"""Deterministic checks on the model's answer.

These prove that citations are real and that a deadline has a source. They do not prove that the
model read the thread correctly. Labelled cases cover that separately.
"""

import re
from collections.abc import Mapping

from investigator.contracts import Answer
from investigator.mail import Message

_MONTH = (
    r"(jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|june?|july?|aug(ust)?"
    r"|sept?(ember)?|oct(ober)?|nov(ember)?|dec(ember)?)\b\.?"
)
_COUNT = r"(\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten|couple of|few)"
DATE_CUE = re.compile(
    r"\b(mon|tues?|wed(nes)?|thu(rs?)?|fri|sat(ur)?|sun)day\b|\b(tues?|wed|thu(rs?)?|fri)\b"
    r"|\b(today|tonight|tomorrow|fortnight|eod|eow|eom|cob)\b"
    r"|\bthis (morning|afternoon|evening)\b"
    r"|\b(end|close) of (the )?(day|week|month|business)\b|\bnext (week|month)\b"
    rf"|\b{_MONTH} \d{{1,2}}\b|\b\d{{1,2}} {_MONTH}|\b\d{{1,2}}(st|nd|rd|th)\b"
    r"|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}\b|\b\d{1,2}\.\d{1,2}\.\d{2,4}\b"
    rf"|\b{_COUNT} ((working|business) )?(days?|weeks?)\b"
    r"|\b\d{1,2}(:\d{2})? ?[ap]\.?m\b|\b\d{1,2}:\d{2}\b",
    re.IGNORECASE,
)


def problems(answer: Answer, delivered: Mapping[str, Message]) -> list[str]:
    """Return reason codes. An empty list means the answer is supported by what was read."""
    found = []
    cited = [delivered[i] for i in answer.evidence_ids if i in delivered]
    if len(cited) != len(answer.evidence_ids):
        found.append("citation_not_delivered")
    if not answer.evidence_ids:
        found.append("evidence_missing")

    if answer.state == "action_required":
        if not answer.action:
            found.append("action_missing")
        if answer.owner != "me":
            found.append("owner_missing")
    elif answer.action:
        found.append("resolved_with_action")

    if answer.due_date:
        dated = [m.sent_at.date() for m in cited if DATE_CUE.search(m.text)]
        if not dated:
            found.append("deadline_not_cited")
        elif answer.due_date < min(dated):  # A later reminder may cite a deadline already missed.
            found.append("deadline_before_evidence")
    return found
