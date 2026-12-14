"""SQLite request ledger for one local host. Holds sanitized results, never tokens or mail."""

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from investigator.contracts import AuditEvent, InvokeResult, SpanRecord

SCHEMA = """
CREATE TABLE IF NOT EXISTS investigations (
  id TEXT PRIMARY KEY, subject TEXT NOT NULL, thread_id TEXT NOT NULL, question TEXT NOT NULL,
  mode TEXT NOT NULL, snapshot TEXT NOT NULL, status TEXT NOT NULL, accepted_at REAL NOT NULL,
  completed_at REAL, trace_id TEXT NOT NULL, answer TEXT, usage TEXT, error_code TEXT,
  clock_shift_us INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS by_owner ON investigations (subject, thread_id, accepted_at);
CREATE TABLE IF NOT EXISTS idempotency (
  subject TEXT NOT NULL, key TEXT NOT NULL, payload_hash TEXT NOT NULL,
  investigation_id TEXT NOT NULL, PRIMARY KEY (subject, key)
);
CREATE TABLE IF NOT EXISTS spans (
  span_id TEXT PRIMARY KEY, request_id TEXT NOT NULL, start_us INTEGER NOT NULL, body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS spans_by_request ON spans (request_id, start_us);
CREATE TABLE IF NOT EXISTS audit (
  event_id TEXT PRIMARY KEY, request_id TEXT NOT NULL, parent_id TEXT NOT NULL, body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_by_parent ON audit (parent_id);
"""
TERMINAL = frozenset({"completed", "incomplete", "denied", "failed", "unknown_outcome"})


class IdempotencyConflict(Exception):
    pass


@dataclass(frozen=True)
class Investigation:
    id: str
    subject: str
    thread_id: str
    question: str
    mode: str
    snapshot: str
    status: str
    accepted_at: float
    completed_at: float | None
    trace_id: str
    answer: dict[str, Any] | None
    usage: dict[str, Any] | None
    error_code: str | None
    clock_shift_us: int


class Ledger:
    def __init__(self, path: Path | str) -> None:
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self._lock = threading.Lock()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _rows(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def recover(self) -> None:
        """Close out work a previous process left behind. Nothing is sent again.

        Tokens are only held in memory, so undispatched work cannot resume after a restart.
        Dispatched work may have reached AWS and been billed, so its outcome stays unknown.
        """
        with self._transaction() as db:
            for before, after, code in (
                ("accepted", "failed", "not_dispatched"),
                ("running", "unknown_outcome", "interrupted"),
                ("validating", "unknown_outcome", "interrupted"),
            ):
                db.execute(
                    "UPDATE investigations SET status=?, error_code=?, completed_at=? "
                    "WHERE status=?",
                    (after, code, time.time(), before),
                )

    def accept(
        self, subject: str, key: str, thread_id: str, question: str, mode: str, snapshot: str
    ) -> tuple[Investigation, bool]:
        """Return the investigation and whether this call created it."""
        payload = hashlib.sha256(json.dumps([thread_id, question]).encode()).hexdigest()
        with self._transaction() as db:
            row = db.execute(
                "SELECT payload_hash, investigation_id FROM idempotency WHERE subject=? AND key=?",
                (subject, key),
            ).fetchone()
            if row and row["payload_hash"] != payload:
                raise IdempotencyConflict
            request_id = row["investigation_id"] if row else str(uuid.uuid4())
            if not row:
                db.execute(
                    "INSERT INTO investigations (id, subject, thread_id, question, mode, snapshot,"
                    " status, accepted_at, trace_id) VALUES (?,?,?,?,?,?,'accepted',?,?)",
                    (
                        request_id,
                        subject,
                        thread_id,
                        question,
                        mode,
                        snapshot,
                        time.time(),
                        uuid.uuid4().hex,
                    ),
                )
                db.execute(
                    "INSERT INTO idempotency VALUES (?,?,?,?)", (subject, key, payload, request_id)
                )
        found = self.get(subject, request_id)
        assert found  # noqa: S101
        return found, row is None

    def claim(self, request_id: str) -> bool:
        """Exactly one worker may dispatch."""
        return self._move(request_id, "accepted", "running")

    def validating(self, request_id: str) -> bool:
        return self._move(request_id, "running", "validating")

    def _move(self, request_id: str, before: str, after: str) -> bool:
        with self._transaction() as db:
            changed = db.execute(
                "UPDATE investigations SET status=? WHERE id=? AND status=?",
                (after, request_id, before),
            )
            return changed.rowcount == 1

    def finish(
        self,
        request_id: str,
        status: str,
        spans: list[SpanRecord],
        result: InvokeResult | None = None,
        error_code: str | None = None,
        clock_shift_us: int = 0,
    ) -> None:
        """Write the terminal state, spans and audit together."""
        answer = result.answer if result else None
        with self._transaction() as db:
            db.execute(
                "UPDATE investigations SET status=?, completed_at=?, answer=?, usage=?,"
                " error_code=?, clock_shift_us=? WHERE id=?",
                (
                    status,
                    time.time(),
                    answer.model_dump_json() if answer and status == "completed" else None,
                    result.usage.model_dump_json() if result else None,
                    error_code,
                    clock_shift_us,
                    request_id,
                ),
            )
            self._insert_spans(db, spans)
            self._insert_audit(db, result.audit if result else [])

    def add_audit(self, events: list[AuditEvent]) -> None:
        with self._transaction() as db:
            self._insert_audit(db, events)

    @staticmethod
    def _insert_spans(db: sqlite3.Connection, spans: list[SpanRecord]) -> None:
        db.executemany(
            "INSERT OR IGNORE INTO spans VALUES (?,?,?,?)",
            [(s.span_id, s.request_id, s.start_us, s.model_dump_json()) for s in spans],
        )

    @staticmethod
    def _insert_audit(db: sqlite3.Connection, events: list[AuditEvent]) -> None:
        db.executemany(
            "INSERT OR IGNORE INTO audit VALUES (?,?,?,?)",
            [
                (e.event_id, e.request_id, e.parent_request_id or e.request_id, e.model_dump_json())
                for e in events
            ],
        )

    def get(self, subject: str, request_id: str) -> Investigation | None:
        """Ownership is part of the query, so a foreign ID looks the same as a missing one."""
        rows = self._rows(
            "SELECT * FROM investigations WHERE id=? AND subject=?", request_id, subject
        )
        return self._investigation(rows[0]) if rows else None

    def latest(self, subject: str, thread_id: str) -> Investigation | None:
        rows = self._rows(
            "SELECT * FROM investigations WHERE subject=? AND thread_id=?"
            " ORDER BY accepted_at DESC LIMIT 1",
            subject,
            thread_id,
        )
        return self._investigation(rows[0]) if rows else None

    @staticmethod
    def _investigation(row: sqlite3.Row) -> Investigation:
        values = dict(row)
        for name in ("answer", "usage"):
            values[name] = json.loads(values[name]) if values[name] else None
        return Investigation(**values)

    def spans(self, request_id: str) -> list[dict[str, Any]]:
        rows = self._rows(
            "SELECT body FROM spans WHERE request_id=? ORDER BY start_us, rowid", request_id
        )
        return [json.loads(r["body"]) for r in rows]

    def audit(self, request_id: str) -> list[dict[str, Any]]:
        rows = self._rows("SELECT body FROM audit WHERE parent_id=? ORDER BY rowid", request_id)
        return [json.loads(r["body"]) for r in rows]
