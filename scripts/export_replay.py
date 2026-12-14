"""Build the credential-free replay bundle.

Runs the real BFF, policy, Strands loop and validator with the scripted model, then replaces
durations and token counts with authored values. The result is labelled simulated because the
model text, timings and usage are written by hand. The sequence of steps and the access decisions
are what the code actually did.
"""

import argparse
import json
import re
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from api.app import create_app
from devkit.dev_server import build
from investigator.contracts import Usage
from investigator.pricing import estimate_usd

ROOT = Path(__file__).parents[1]
TARGET = ROOT / "fixtures/replay.json"
RECORDED = ROOT / "fixtures/recorded.json"
# Account numbers, ARNs, tokens, links and the other mailbox must never reach the public demo.
PRIVATE = re.compile(r"\b\d{12}\b|arn:|eyJ|https?://|river|SYNTHETIC_ONLY_B", re.IGNORECASE)
# Authored milliseconds: time before the first child step, and time after the last one.
TIMING = {
    "workspace.request": (6, 4),
    "agentcore.invoke": (88, 14),
    "runtime.handle": (4, 3),
    "identity.verify": (18, 0),
    "agent.run": (26, 5),
    "policy.check": (12, 0),
    "answer.validate": (7, 0),
    "response.check": (9, 0),
}


def settle(client: TestClient, request_id: str) -> dict[str, Any]:
    while True:
        item: dict[str, Any] = client.get(f"/api/investigations/{request_id}").json()
        if item["status"] == "completed":
            return item
        if item["status"] not in ("accepted", "running", "validating"):
            sys.exit(f"replay run ended as {item['status']}: {item['error_code']}")
        time.sleep(0.01)


def author(trace: dict[str, Any], messages: int, start_us: int) -> None:
    """Replace measured timings and usage with authored ones, keeping the observed structure."""
    spans = trace["spans"]
    calls = [s for s in spans if s["name"] == "model.call"]
    usage = [(700, 60), (900 + 320 * messages, 290)]
    timing = [420 + 48 * messages, 560 + 82 * messages]
    for span, (tokens_in, tokens_out) in zip(calls, usage, strict=True):
        span["attributes"] |= {
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "model_id": "simulated",
        }

    def lay_out(span: dict[str, Any], at_ms: int) -> int:
        if span["name"] == "model.call":
            before, after = timing[calls.index(span)], 0
        elif span["name"] == "mailbox.read":
            before, after = 45 + 10 * messages, 0
        else:
            before, after = TIMING[span["name"]]
        end = at_ms + before
        for child in [s for s in spans if s["parent_id"] == span["span_id"]]:
            end = lay_out(child, end)
        end += after
        span["start_us"] = start_us + at_ms * 1000
        span["duration_us"] = (end - at_ms) * 1000
        return end

    root = next(s for s in spans if s["name"] == "workspace.request")
    lay_out(root, 0)
    trace["usage"] |= {
        "input_tokens": sum(u[0] for u in usage),
        "output_tokens": sum(u[1] for u in usage),
    }
    trace["estimated_cost_usd"] = estimate_usd(Usage.model_validate(trace["usage"]))


def stable(run: dict[str, Any], label: str) -> dict[str, Any]:
    """Replace random identifiers so the bundle is identical on every build."""
    text = json.dumps(run)
    request_id = run["investigation"]["request_id"]
    check_id = run["isolation"]["request_id"]
    text = text.replace(check_id, f"{label}-isolation").replace(request_id, label)

    def fixed(kind: str, value: str, length: int) -> str:
        return uuid.uuid5(uuid.NAMESPACE_URL, f"{label}/{kind}/{value}").hex[:length]

    text = text.replace(run["trace"]["trace_id"], fixed("trace", "", 32))
    for index, span in enumerate(run["trace"]["spans"]):
        text = text.replace(span["span_id"], fixed("span", str(index), 16))
    for index, event in enumerate(re.findall(r"evt_[0-9a-f]{16}", text)):
        text = text.replace(event, f"evt_{fixed('event', str(index), 16)}")
    result: dict[str, Any] = json.loads(text)
    return result


def bundle() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as folder:
        deps = build(Path(folder) / "replay.sqlite")
        client = TestClient(create_app(deps), base_url=deps.base_url)
        client.get("/auth/login?user=demo-a", follow_redirects=False)
        session = client.get("/api/session").json()
        client.headers["X-CSRF-Token"] = session["csrf"]
        as_of = datetime.fromisoformat(session["as_of"])
        threads, runs = [], []
        for header in client.get("/api/threads").json():
            thread = client.get(f"/api/threads/{header['thread_id']}").json()
            del thread["latest"]
            threads.append(thread)
            for number, question in enumerate(thread["questions"], 1):
                body = {"thread_id": thread["thread_id"], "question": question}
                key = {"Idempotency-Key": str(uuid.uuid4())}
                reply = client.post("/api/investigations", json=body, headers=key)
                request_id = reply.json()["request_id"]
                run = {"investigation": settle(client, request_id)}
                run["trace"] = client.get(f"/api/investigations/{request_id}/trace").json()
                run["isolation"] = client.post(
                    "/api/isolation-check", json={"parent_request_id": request_id}
                ).json()
                run["audit"] = client.get(f"/api/investigations/{request_id}/audit").json()

                accepted = as_of + timedelta(minutes=len(runs))
                author(run["trace"], thread["message_count"], int(accepted.timestamp() * 1e6))
                spans = run["trace"]["spans"]
                run["investigation"] |= {
                    "accepted_at": accepted.timestamp(),
                    "completed_at": accepted.timestamp() + spans[0]["duration_us"] / 1e6,
                }
                checks = [s for s in spans if s["name"] == "policy.check"]
                *own, isolation = run["audit"]["events"]
                for event, check in zip(own, checks, strict=True):
                    moment = accepted + timedelta(
                        microseconds=check["start_us"] - spans[0]["start_us"]
                    )
                    event["at"] = moment.isoformat(timespec="milliseconds")
                isolation["at"] = (accepted + timedelta(seconds=30)).isoformat(
                    timespec="milliseconds"
                )
                for part in ("investigation", "trace", "audit"):
                    run[part]["mode"] = "simulated"
                runs.append(stable(run, f"demo-{thread['thread_id']}-{number:03}"))
    session |= {"mode": "simulated", "csrf": None}
    session["user"]["expires_at"] = None
    return {"session": session, "threads": threads, "runs": runs}


def recorded(run: dict[str, Any], label: str, actor: str) -> dict[str, Any]:
    """Scrub one live run for the demo. Measured timings, usage and the answer stay as they were."""
    if {run[p]["mode"] for p in ("investigation", "trace", "audit")} != {"live"}:
        sys.exit("Only a live AWS run can be labelled recorded.")
    run = stable(run, label)
    for event in run["audit"]["events"]:
        event["actor"] = actor
    for part in ("investigation", "trace", "audit"):
        run[part]["mode"] = "recorded"
    if found := PRIVATE.search(json.dumps(run)):
        sys.exit(f"Refusing to export: the run contains {found.group()[:4]}...")
    return run


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if the bundle is out of date.")
    parser.add_argument("--record", action="store_true", help="Export the last live smoke run.")
    options = parser.parse_args()
    if options.record:
        source = ROOT / ".local/smoke.json"
        if not source.exists():
            sys.exit("No live run saved. Run `make smoke-live` first.")
        actor = json.loads(TARGET.read_text())["runs"][0]["audit"]["events"][0]["actor"]
        run = recorded(json.loads(source.read_text()), "recorded-maya-001", actor)
        RECORDED.write_text(json.dumps([run], indent=1, ensure_ascii=False) + "\n")
        print(f"wrote {RECORDED.relative_to(ROOT)}. Review it before committing.")
        return
    text = json.dumps(bundle(), indent=1, ensure_ascii=False) + "\n"
    if options.check:
        if text != TARGET.read_text(encoding="utf-8"):
            sys.exit("fixtures/replay.json is out of date. Run: make replay")
        print("replay bundle matches the code")
        return
    TARGET.write_text(text, encoding="utf-8")
    print(f"wrote {TARGET.relative_to(ROOT)} ({len(text) // 1024} KB)")


if __name__ == "__main__":
    main()
