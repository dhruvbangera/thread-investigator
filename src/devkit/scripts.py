"""Authored answers for the seven demo threads, in the order of api.presets.

They drive local development and the simulated replay. They are not model output, and they are
never copied into the deployed image.
"""

import re
from typing import Any

from devkit.model import ScriptedModel, Step

NONE = {"action": None, "owner": None, "due_date": None}
SCRIPTS: dict[str, tuple[dict[str, Any], list[str]]] = {
    "maya": (
        {
            "state": "action_required",
            "action": "Send Maya the revised pricing sheet",
            "owner": "me",
            "due_date": "2026-12-15",
            "evidence_ids": ["maya-02", "maya-03"],
        },
        [
            "Maya moved the deadline and confirmed she already has the proposal.",
            "She has the proposal. The revised pricing sheet is the only item left.",
            "Maya first asked for Friday, then moved it to Tuesday because her review moved up.",
        ],
    ),
    "alex": (
        {"state": "resolved", **NONE, "evidence_ids": ["alex-02"]},
        [
            "Alex found the link and confirmed the design handoff is complete.",
            "Alex is not waiting on anything. The mockups arrived.",
            "Alex never set a deadline, and the request is already closed.",
        ],
    ),
    "nina": (
        {"state": "unclear", **NONE, "evidence_ids": ["nina-01", "nina-02"]},
        [
            "Nina asked the whole team twice. No message shows that anyone accepted.",
            "Nina needs someone to take the checklist, but did not name a person.",
            "Nina gave no deadline, and nobody has accepted the task.",
        ],
    ),
    "leo": (
        {
            "state": "action_required",
            "action": "Send Leo the usage report",
            "owner": "me",
            "due_date": "2026-12-17",
            "evidence_ids": ["leo-01"],
        },
        [
            "Leo needs the usage report by Thursday for the quarterly review.",
            "Leo is waiting for the usage report.",
            "Leo asked for Thursday. No later message changes it.",
        ],
    ),
    "sara": (
        {
            "state": "action_required",
            "action": "Send Sara two workshop dates",
            "owner": "me",
            "due_date": None,
            "evidence_ids": ["sara-02"],
        },
        [
            "Sara booked the venue and still needs two dates. No deadline is stated.",
            "The venue is settled. Sara is waiting for two possible dates.",
            "Sara has not stated a deadline.",
        ],
    ),
    "owen": (
        {"state": "resolved", **NONE, "evidence_ids": ["owen-01"]},
        [
            "Owen received the invoice and said no action is needed.",
            "Owen is not waiting on anything.",
            "There is no deadline. Owen closed the thread.",
        ],
    ),
    "river": (
        {
            "state": "waiting_on_other",
            "action": None,
            "owner": "counterparty",
            "due_date": None,
            "evidence_ids": ["river-01"],
        },
        [
            "River said they will send the revised materials after review.",
            "River is not waiting on you. The next step is theirs.",
            "River gave no date for the materials.",
        ],
    ),
}


def _choose(messages: list[Any], call: int) -> Step:
    prompt = messages[0]["content"][0]["text"]
    found = re.search(r'^Exact thread_id for get_thread: "(\S+)"', prompt, re.MULTILINE)
    thread_id = found.group(1) if found else ""
    if call == 0:
        return {"tool": "get_thread", "input": {"thread_id": thread_id}}
    answer, reasons = SCRIPTS[thread_id]
    question = prompt.splitlines()[0]
    index = 1 if "waiting on" in question else 2 if "deadline" in question else 0
    return {"tool": "Answer", "input": {**answer, "reason": reasons[index]}}


def scripted_model(delay: float = 0.0) -> ScriptedModel:
    return ScriptedModel(_choose, delay)
