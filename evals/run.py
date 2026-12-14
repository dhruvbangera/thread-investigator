"""Runs the locked evaluation against real Bedrock, by PROTOCOL.md section 7. Costs money.

It shows only progress and spend until every run is finished.
"""

import argparse
import asyncio
import fcntl
import hashlib
import json
import os
import random
import subprocess
import sys
import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError
from grade import REPEATS, SEED, baseline, finished, report

from devkit.issuer import LocalIssuer
from investigator.contracts import InvokeRequest
from investigator.handler import Runtime
from investigator.identity import InvalidToken
from investigator.mail import MailStore
from investigator.main import bedrock_model
from investigator.pricing import estimate_usd

ROOT = Path(__file__).parents[1]
PROJECT = "thread-investigator"
MODEL_ID = "us.amazon.ergo-1.0"
LOG = ROOT / ".local/eval-v1/attempts.jsonl"
RESULT = ROOT / "evals/RESULT.json"
HARNESS = {"evals/grade.py", "evals/run.py"}
PARALLEL, LIMIT_USD, UNKNOWN_USD, WINDOW = 4, 5.00, 0.03, timedelta(hours=48)
ENVIRONMENT = (InvalidToken, BotoCoreError, ClientError, OSError)
Unit = tuple[str, int]


class Paused(Exception):
    pass


def read(path: Path) -> list[dict]:
    entries = []
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # Cut off by a crash.
    return entries


def graded_attempts(entries: list[dict]) -> dict[Unit, list[dict]]:
    void = {i for entry in entries for i in entry.get("void", [])}
    runs: dict[Unit, list[dict]] = defaultdict(list)
    for entry in entries:
        if "answer" in entry and entry["request_id"] not in void:
            runs[entry["thread_id"], entry["run"]].append(entry)
    return runs


def spend(entries: list[dict]) -> float:
    """Every started attempt is charged, even if a crash cut it off."""
    cost = {e["request_id"]: UNKNOWN_USD for e in entries if "started" in e}
    cost |= {e["request_id"]: e["usd"] for e in entries if "usd" in e}
    return sum(cost.values())


def error_streak(entries: list[dict]) -> list[str]:
    streak: list[str] = []
    for entry in entries:
        if "void" in entry:
            streak = []
        elif "answer" in entry:
            streak = [*streak, entry["request_id"]] if entry["error_code"] == "model_error" else []
    return streak


def order(thread_ids: list[str]) -> list[Unit]:
    units = sorted((t, n) for t in thread_ids for n in range(1, REPEATS + 1))
    random.Random(SEED).shuffle(units)  # noqa: S311
    return units


class Evaluation:
    def __init__(self, runtime: Runtime, issuer: LocalIssuer, cases: list[dict], log: Path) -> None:
        self.runtime, self.issuer, self.log = runtime, issuer, log
        self.questions = {c["thread_id"]: c["question"] for c in cases}
        self.units = order(list(self.questions))
        if log.exists() and not log.read_text().endswith("\n"):
            with log.open("a") as file:  # Close a line cut off by a crash.
                file.write("\n")
        self.entries = read(log)
        self.runs = graded_attempts(self.entries)
        self.wait = 20.0
        self.stop = next((e["ended_by"] for e in self.entries if "ended_by" in e), None)
        self.check_limits()

    @property
    def spent(self) -> float:
        return spend(self.entries)

    def save(self, entry: dict) -> None:
        self.entries.append(entry)
        with self.log.open("a") as file:
            file.write(json.dumps(entry) + "\n")
            file.flush()
            os.fsync(file.fileno())

    def end(self, reason: str) -> None:
        """Stop for good. A restart reads this back."""
        self.stop = f"NOT COMPLETED: {reason}"
        self.save({"ended_by": self.stop})

    def check_limits(self) -> None:
        if self.stop:
            return
        begun = next((e["started"] for e in self.entries if "started" in e), None)
        if len(streak := error_streak(self.entries)) >= 5:
            self.save({"void": streak})
            self.runs = graded_attempts(self.entries)
            self.stop = "five model errors in a row"
        elif self.spent >= LIMIT_USD:
            self.end("spend limit")
        elif begun and datetime.now(UTC) - datetime.fromisoformat(begun) > WINDOW:
            self.end("the 48-hour window has passed")

    async def attempt(self, unit: Unit) -> None:
        thread_id, number = unit
        request = InvokeRequest(
            operation="investigate",
            request_id=str(uuid.uuid4()),
            thread_id=thread_id,
            question=self.questions[thread_id],
            trace_id=uuid.uuid4().hex,
            parent_span_id=uuid.uuid4().hex[:16],
        )
        entry = {
            "thread_id": thread_id,
            "run": number,
            "request_id": request.request_id,
        }
        self.save(entry | {"started": datetime.now(UTC).isoformat()})
        started = time.monotonic()
        try:
            result = await self.runtime.handle(request, self.issuer.token("demo-a"))
        except Exception as error:
            name = type(error).__name__
            self.save(entry | {"raised": name, "usd": UNKNOWN_USD})
            if isinstance(error, ENVIRONMENT):
                self.stop = self.stop or f"{name} raised"
            else:
                self.end(f"the agent raised {name}")
            return
        body = result.model_dump(mode="json")
        usd = estimate_usd(result.usage)
        entry |= {
            "ended": datetime.now(UTC).isoformat(),
            "seconds": round(time.monotonic() - started, 3),
            "status": result.status,
            "error_code": result.error_code,
            "answer": body["answer"],
            "usage": body["usage"],
            "usd": UNKNOWN_USD if usd is None else usd,
            "throttled": any(
                s.name == "model.call" and s.attributes.get("error_code") == "throttled"
                for s in result.spans
            ),
            "audit": body["audit"],
            "spans": body["spans"],
        }
        self.save(entry)
        self.runs[unit].append(entry)
        self.check_limits()

    async def finish(self, unit: Unit, gate: asyncio.Semaphore) -> None:
        async with gate:
            while not self.stop and not finished(self.runs[unit]):
                if failed := len(self.runs[unit]):
                    await asyncio.sleep(self.wait * failed)
                    if self.stop:
                        return
                self.check_limits()
                if not self.stop:
                    await self.attempt(unit)
            done = sum(finished(self.runs[u]) for u in self.units)
            if finished(self.runs[unit]) and done % 12 == 0:
                print(f"{done} of {len(self.units)} runs finished, ${self.spent:.2f}", flush=True)

    async def run(self) -> None:
        gate = asyncio.Semaphore(PARALLEL)
        await asyncio.gather(*(self.finish(u, gate) for u in self.units))
        if self.stop:
            raise Paused(self.stop)


def check_lock() -> dict:
    lock = json.loads((ROOT / "evals/LOCK.json").read_text())
    current = {str(p.relative_to(ROOT)) for p in ROOT.glob("src/investigator/*.py")} | {"uv.lock"}
    if current != set(lock["agent"]):
        sys.exit("The agent has files that were not locked.")
    if set(lock["harness"]) != HARNESS:
        sys.exit("The grader and runner are not locked yet. Nothing was sent.")
    for group in ("evaluation", "agent", "harness"):
        for name, digest in lock[group].items():
            if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest:
                sys.exit(f"{name} differs from LOCK.json. Nothing was sent.")
    return lock


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm")
    options = parser.parse_args()
    lock = check_lock()
    if RESULT.exists():
        sys.exit("This evaluation already has a result. It is not run twice.")
    data = json.loads((ROOT / "evals/dataset.json").read_text())
    if baseline(data["cases"], data["mail"]["threads"]) > 0.15 * len(data["cases"]):
        sys.exit("The fixed baseline scores too high. Nothing was sent.")
    print(f"This sends at least 288 paid investigations to Bedrock. Limit ${LIMIT_USD:.2f}.")
    if (options.confirm or input(f"Type {PROJECT} to continue: ")) != PROJECT:
        sys.exit("Stopped. Nothing was sent.")
    os.environ["AWS_PROFILE"] = os.environ.get("TI_AWS_PROFILE", PROJECT)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    running = (LOG.parent / "running").open("w")
    try:
        fcntl.flock(running, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("The evaluation is already running.")
    issuer = LocalIssuer()
    runtime = Runtime(
        MailStore.model_validate(data["mail"]),
        issuer.verifier(),
        partial(bedrock_model, "us-east-2", MODEL_ID),
        MODEL_ID,
    )
    evaluation = Evaluation(runtime, issuer, data["cases"], LOG)
    try:
        asyncio.run(evaluation.run())
    except Paused as pause:
        sys.exit(f"Paused: {pause}. ${evaluation.spent:.2f} spent. No grades were shown.")
    head = subprocess.run(  # noqa: S603
        ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    ).stdout.strip()
    starts = [e["started"] for e in evaluation.entries if "started" in e]
    answered = [e for e in evaluation.entries if "answer" in e]
    kinds = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
    tokens = {k: sum(a["usage"][k] or 0 for a in answered) for k in kinds}
    known = sum(a["usage"]["input_tokens"] is not None for a in answered)
    tokens["attempts_without_usage"] = len(starts) - known
    result = {
        "protocol": lock["version"],
        "model": MODEL_ID,
        "agent_commit": lock["agent_commit"],
        "commit": head,
        "started": min(starts),
        "finished": max(a["ended"] for a in answered),
        "attempts": len(starts),
        "estimated_usd": round(evaluation.spent, 4),
        "tokens": tokens,
        "baseline_correct": baseline(data["cases"], data["mail"]["threads"]),
    } | report(data["cases"], evaluation.runs)
    draft = LOG.parent / "result.json"
    draft.write_text(json.dumps(result, indent=1) + "\n")
    draft.replace(RESULT)
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=1))


if __name__ == "__main__":
    main()
