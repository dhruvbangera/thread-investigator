"""Score the 30 labelled cases against the real model. Each case is one paid investigation."""

import argparse
import asyncio
import json
import os
import sys
import uuid
from functools import partial
from pathlib import Path

from devkit.issuer import LocalIssuer
from investigator.contracts import InvokeRequest
from investigator.handler import Runtime
from investigator.mail import MailStore
from investigator.main import bedrock_model
from investigator.pricing import estimate_usd

ROOT = Path(__file__).parents[1]
PROJECT = "thread-investigator"
MODEL_ID = "us.amazon.ergo-1.0"
LIMIT_USD = 1.00


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm")
    options = parser.parse_args()
    seed = json.loads((ROOT / "fixtures/mail.json").read_text())
    qa = json.loads((ROOT / "tests/data/qa_cases.json").read_text())
    expected = json.loads((ROOT / "tests/data/expected.json").read_text())
    cases = expected["cases"] + qa["cases"]
    store = MailStore.model_validate({**seed, "threads": seed["threads"] + qa["mail"]["threads"]})

    print(f"This sends {len(cases)} paid investigations to Bedrock. Stop limit: ${LIMIT_USD:.2f}.")
    if (options.confirm or input(f"Type {PROJECT} to continue: ")) != PROJECT:
        sys.exit("Stopped. Nothing was sent.")

    os.environ["AWS_PROFILE"] = os.environ.get("TI_AWS_PROFILE", PROJECT)
    issuer = LocalIssuer()
    model = partial(bedrock_model, "us-east-2", MODEL_ID)
    runtime = Runtime(store, issuer.verifier(), model, MODEL_ID)
    rows, spent = [], 0.0
    for case in cases:
        request = InvokeRequest(
            operation="investigate",
            request_id=str(uuid.uuid4()),
            thread_id=case["thread_id"],
            question=case["question"],
            trace_id=uuid.uuid4().hex,
            parent_span_id=uuid.uuid4().hex[:16],
        )
        result = asyncio.run(runtime.handle(request, issuer.token(case["actor"].lower())))
        got = result.answer.model_dump(mode="json") if result.answer else None
        wrong = (
            [k for k in ("state", "owner", "due_date") if got[k] != case[k]]
            + ["evidence"] * (not set(case["evidence_ids"]) <= set(got["evidence_ids"]))
            if got
            else [result.error_code or result.status]
        )
        spans = [s.model_dump(mode="json") for s in result.spans]
        row = {"case": case["thread_id"], "wrong": wrong, "expected": case, "answer": got}
        rows.append(row | {"spans": spans})
        action = f"  action: {got['action']}" if got and got["action"] else ""
        topic = case.get("covers", case["thread_id"])
        print(f"{'ok  ' if not wrong else 'MISS'} {topic} {', '.join(wrong)}{action}")
        cost = estimate_usd(result.usage)
        if cost is None:
            print("Usage is unknown for this run, so spend can't be bounded. Stopped.")
            break
        spent += cost
        if spent > LIMIT_USD:
            print(f"Estimated spend passed ${LIMIT_USD:.2f}. Stopped.")
            break
    right = sum(not row["wrong"] for row in rows)
    print(f"\n{right} of {len(rows)} run match on state, owner, due date and evidence.")
    print(f"{len(cases) - len(rows)} not run. Estimated inference cost ${spent:.4f}.")
    print("Action wording isn't scored. Read the actions above.")
    path = ROOT / ".local/evaluation.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"model": MODEL_ID, "cost_usd": spent, "rows": rows}, indent=2))
    if right < len(cases):
        sys.exit("Not every case ran and matched.")


if __name__ == "__main__":
    main()
