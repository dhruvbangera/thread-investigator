"""Smoke and concurrency checks. Offline by default. Live runs are bounded and need approval."""

import argparse
import html
import json
import math
import os
import re
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import boto3
import httpx
from fastapi.testclient import TestClient

from api.app import Deps, create_app
from investigator.contracts import Usage
from investigator.pricing import estimate_usd

ROOT = Path(__file__).parents[1]
PROJECT = "thread-investigator"
STAGES = (1, 5, 10)
ROUNDS = 3
SMOKE_LIMIT_USD = 0.25
LOAD_LIMIT_USD = 2.00
PRIVATE = ("Maya", "maya", "pricing", "proposal", "eyJ")
DONE = {"completed", "incomplete", "denied", "failed", "unknown_outcome"}


def confirm(action: str, assume: str | None) -> None:
    print(f"\n{action}")
    typed = assume if assume is not None else input(f"Type {PROJECT} to continue: ")
    if typed != PROJECT:
        sys.exit("Stopped. Nothing was sent.")


def check(label: str, passed: bool) -> None:
    print(f"{'ok  ' if passed else 'FAIL'} {label}")
    if not passed:
        sys.exit(1)


def sign_in_live(client: TestClient, user: str) -> None:
    """Drive the real Cognito page with a demo user, so PKCE, state and nonce are exercised."""
    password = json.loads((ROOT / ".local/demo-users.json").read_text())[user]
    start = client.get("/auth/login", follow_redirects=False).headers["location"]
    with httpx.Client(follow_redirects=True, timeout=20) as browser:
        page = browser.get(start)
        form = re.search(r'<form[^>]*action="([^"]+)"', page.text)
        hidden = re.findall(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', page.text)
        if form is None:
            sys.exit("Cognito's sign-in page has changed. Sign in through `make live` instead.")
        reply = browser.post(
            urljoin(str(page.url), html.unescape(form.group(1))),
            data={**dict(hidden), "username": user, "password": password},
            follow_redirects=False,
        )
    target = httpx.URL(reply.headers.get("location", ""))
    client.get(f"/auth/callback?{target.query.decode()}", follow_redirects=False)


def connect(deps: Deps, user: str) -> TestClient:
    client = TestClient(create_app(deps), base_url=deps.base_url)
    if deps.mode == "live":
        sign_in_live(client, user)
    else:
        client.get(f"/auth/login?user={user}", follow_redirects=False)
    session = client.get("/api/session").json()
    check(f"{user} is signed in", session["user"] is not None)
    client.headers["X-CSRF-Token"] = session["csrf"]
    return client


def investigate(client: TestClient, thread: dict[str, Any]) -> dict[str, Any]:
    body = {"thread_id": thread["thread_id"], "question": thread["questions"][0]}
    reply = client.post(
        "/api/investigations", json=body, headers={"Idempotency-Key": str(uuid.uuid4())}
    )
    if reply.status_code != 202:
        return {"status": "rejected", "error_code": reply.json().get("detail"), "seconds": None}
    request_id = reply.json()["request_id"]
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        item: dict[str, Any] = client.get(f"/api/investigations/{request_id}").json()
        if item["status"] in DONE:
            return item | {"seconds": item["completed_at"] - item["accepted_at"]}
        time.sleep(0.25)
    sys.exit(f"{request_id} did not finish")


def cost(client: TestClient, item: dict[str, Any]) -> float | None:
    if "request_id" not in item:
        return 0.0
    usage = client.get(f"/api/investigations/{item['request_id']}/trace").json()["usage"]
    return estimate_usd(Usage.model_validate(usage)) if usage else None


def complete_trace(client: TestClient, item: dict[str, Any]) -> bool:
    """Every model call the runtime counted has a stored span."""
    if "request_id" not in item:
        return True
    trace = client.get(f"/api/investigations/{item['request_id']}/trace").json()
    names = [s["name"] for s in trace["spans"]]
    return not trace["usage"] or names.count("model.call") == trace["usage"]["model_calls"]


def confirmed(client: TestClient, request_id: str, part: str) -> bool:
    """Wait for CloudWatch to hold everything the runtime reported."""
    for wait in (2, 4, 8, 15, 30, 60):
        state = client.get(f"/api/investigations/{request_id}/{part}").json()["cloudwatch"]
        if state["state"] == "confirmed":
            return True
        time.sleep(wait)
    return False


def service_logs(since: float) -> list[str]:
    """AgentCore writes container output, and possibly payloads, to a group of its own."""
    live = json.loads((ROOT / ".local/live.json").read_text())
    profile = os.environ.get("TI_AWS_PROFILE", PROJECT)
    logs = boto3.Session(profile_name=profile, region_name=live["Region"]).client("logs")
    prefix = f"/aws/bedrock-agentcore/runtimes/{live['RuntimeArn'].split('/')[-1]}-"
    return [
        event["message"]
        for group in logs.describe_log_groups(logGroupNamePrefix=prefix)["logGroups"]
        for page in logs.get_paginator("filter_log_events").paginate(
            logGroupName=group["logGroupName"], startTime=int((since - 60) * 1000)
        )
        for event in page["events"]
    ]


def smoke(deps: Deps) -> None:
    client = connect(deps, "demo-a")
    thread = client.get("/api/threads/maya").json()
    item = investigate(client, thread)
    request_id = item["request_id"]
    print(f"     request {request_id}: {item['status']} in {item['seconds']:.1f} s")
    check(f"run completed (error code: {item['error_code']})", item["status"] == "completed")
    answer = item["answer"]
    check("deadline is Tuesday, December 15", answer["due_date"] == "2026-12-15")
    check("the revised deadline is cited", "maya-03" in answer["evidence_ids"])
    check("spans are in CloudWatch", confirmed(client, request_id, "trace"))
    denied = client.post("/api/isolation-check", json={"parent_request_id": request_id})
    check("cross-mailbox read is denied", denied.json().get("decision") == "deny")
    check("audit events are in CloudWatch", confirmed(client, request_id, "audit"))
    if deps.ops:
        since = item["accepted_at"]
        stored = [
            *deps.ops.messages("spans", request_id, since),
            *deps.ops.messages("audit", request_id, since),
        ]
        check("stored telemetry has no content", not any(p in m for m in stored for p in PRIVATE))
        service: list[str] = []
        for wait in (0, 10, 20, 40):
            time.sleep(wait)
            if service := service_logs(since):
                break
        if service:
            clean = not any(p in m for m in service for p in PRIVATE)
            check(f"AgentCore's own logs have no content ({len(service)} lines)", clean)
        else:
            print("???  AgentCore's own logs are empty so far, so their content is not verified")
    b = connect(deps, "demo-b")
    foreign = b.get(f"/api/investigations/{request_id}").status_code
    check("the second user can't read this run", foreign == 404)
    run = {"investigation": client.get(f"/api/investigations/{request_id}").json()}
    for part in ("trace", "audit"):
        run[part] = client.get(f"/api/investigations/{request_id}/{part}").json()
    (ROOT / ".local/smoke.json").write_text(json.dumps(run | {"isolation": denied.json()}))
    print("     saved .local/smoke.json. `make record` turns it into a demo run.")
    spent = cost(client, item)
    print(f"     estimated inference cost: {f'${spent:.5f}' if spent is not None else 'unknown'}")


def percentile(values: list[float], share: float) -> float:
    """Nearest rank, which is honest for small samples."""
    ordered = sorted(values)
    return ordered[math.ceil(len(ordered) * share) - 1]


def load(deps: Deps) -> None:
    clients = [connect(deps, user) for user in ("demo-a", "demo-b")]
    work = [
        (client, client.get(f"/api/threads/{t['thread_id']}").json())
        for client in clients
        for t in client.get("/api/threads").json()
    ]
    known = [{m["id"] for m in thread["messages"]} for _, thread in work]
    total = 0.0
    results = []
    for stage in STAGES:
        runs: list[tuple[int, dict[str, Any]]] = []
        for number in range(ROUNDS):
            picks = [(number * stage + i) % len(work) for i in range(stage)]
            with ThreadPoolExecutor(stage) as pool:
                batch = list(pool.map(lambda i: investigate(*work[i]), picks))
            runs += zip(picks, batch, strict=True)
            for pick, item in runs[-stage:]:
                spent = cost(work[pick][0], item)
                if deps.mode == "live" and spent is None:
                    sys.exit("Usage is unknown for a run, so spend can't be bounded. Stopped.")
                total += spent or 0
            if deps.mode == "live" and total > LOAD_LIMIT_USD:
                sys.exit(f"Estimated spend ${total:.2f} passed ${LOAD_LIMIT_USD:.2f}. Stopped.")
        leaks = sum(
            not set(item["answer"]["evidence_ids"]) <= known[pick]
            for pick, item in runs
            if item.get("answer")
        )
        partial = sum(not complete_trace(work[pick][0], item) for pick, item in runs)
        done = [item["seconds"] for _, item in runs if item["status"] == "completed"]
        row = {
            "concurrency": stage,
            "attempted": len(runs),
            "completed": len(done),
            "throttled": sum(item["error_code"] == "throttled" for _, item in runs),
            "not_completed": len(runs) - len(done),
            "evidence_leaks": leaks,
            "partial_traces": partial,
            "p50_s": round(percentile(done, 0.5), 3) if done else None,
            "p95_s": round(percentile(done, 0.95), 3) if done else None,
        }
        results.append(row)
        print("     " + json.dumps(row))
        check("no evidence crossed sessions", leaks == 0)
        check("every trace is complete", partial == 0)
    report = {
        "mode": deps.mode,
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "stages": results,
        "estimated_inference_usd": round(total, 4) if deps.mode == "live" else None,
        "note": "Accepted to stored, as the browser sees it. Small sample. Not a capacity claim.",
    }
    path = ROOT / ".local" / f"load-{deps.mode}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report, indent=2))
    print(f"     saved {path.relative_to(ROOT)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["smoke", "load"])
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--confirm")
    options = parser.parse_args()
    if options.command == "smoke" or options.live:
        from api.main import build as build_live

        deps = build_live()
        runs = 1 if options.command == "smoke" else sum(STAGES) * ROUNDS
        limit = SMOKE_LIMIT_USD if options.command == "smoke" else LOAD_LIMIT_USD
        action = f"This sends {runs} paid investigation(s) to AWS. Stop limit: ${limit:.2f}."
        confirm(action, options.confirm)
        (smoke if options.command == "smoke" else load)(deps)
        return
    from devkit.dev_server import build as build_local

    with tempfile.TemporaryDirectory() as folder:
        load(build_local(Path(folder) / "load.sqlite", delay=0.05))


if __name__ == "__main__":
    main()
