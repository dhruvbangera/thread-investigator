"""Checks the 30 labelled cases themselves and the pipeline around them.

The model is scripted here, so this does not measure whether Ergo answers correctly.
`scripts/evaluate.py` does that against Bedrock once paid calls are approved.
"""

import asyncio
import json
import uuid

import pytest
from conftest import EXPECTED, ROOT

from devkit.issuer import LocalIssuer
from devkit.model import ScriptedModel
from investigator.contracts import InvokeRequest
from investigator.handler import Runtime
from investigator.mail import MailStore

QA = json.loads((ROOT / "tests/data/qa_cases.json").read_text())
SEED = json.loads((ROOT / "fixtures/mail.json").read_text())
CASES = EXPECTED["cases"] + QA["cases"]
STORE = MailStore.model_validate({**SEED, "threads": SEED["threads"] + QA["mail"]["threads"]})
ISSUER = LocalIssuer()


def test_there_are_thirty_distinct_cases():
    assert len({c["thread_id"] for c in CASES}) == len(CASES) == 30


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["thread_id"])
def test_labelled_answer_survives_the_whole_pipeline(case):
    fields = ("state", "action", "owner", "due_date", "evidence_ids")
    answer = {k: case[k] for k in fields} | {"reason": "Labelled."}
    steps = [
        {"tool": "get_thread", "input": {"thread_id": case["thread_id"]}},
        {"tool": "Answer", "input": answer},
    ]
    runtime = Runtime(STORE, ISSUER.verifier(), lambda _limits: ScriptedModel(steps), "scripted")
    request = InvokeRequest(
        operation="investigate",
        request_id=str(uuid.uuid4()),
        thread_id=case["thread_id"],
        question=case["question"],
        trace_id="a" * 32,
        parent_span_id="b" * 16,
    )
    token = ISSUER.token(case["actor"].lower())
    result = asyncio.run(runtime.handle(request, token))
    assert (result.status, result.error_code) == ("completed", None)


def test_the_answer_key_is_not_in_shipped_code():
    shipped = [*ROOT.glob("src/investigator/*.py"), ROOT / "Dockerfile", ROOT / ".dockerignore"]
    text = "\n".join(p.read_text() for p in shipped)
    assert "expected.json" not in text
    assert "qa_cases" not in text
    assert "devkit" not in "\n".join(p.read_text() for p in ROOT.glob("src/investigator/*.py"))


def test_thread_ids_do_not_hint_at_the_answer():
    """The model sees these IDs, so each one is only the other person's first name."""
    for thread in QA["mail"]["threads"]:
        other = next(m["sender"] for m in thread["messages"] if m["role"] != "owner")
        assert thread["thread_id"] == other.split()[0].lower()
        assert all(m["id"].startswith(f"{thread['thread_id']}-") for m in thread["messages"])
