"""Every mailbox read goes through this module. The model cannot reach the store another way."""

import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from investigator.budget import Budget
from investigator.contracts import AuditEvent
from investigator.mail import MailStore, Message, Thread
from investigator.telemetry import RequestTrace

POLICY_VERSION = "2026-12-14.1"
MAX_SEARCH_RESULTS = 5
MAX_MESSAGE_CHARS = 4000

Operation = Literal["investigate", "search_threads", "get_thread", "isolation_check"]
Reason = Literal["owner_verified", "owner_mismatch", "outside_investigation", "unknown_target"]


class AccessDenied(Exception):
    """Carries one fixed message so a caller cannot tell a foreign thread from a missing one."""

    def __init__(self) -> None:
        super().__init__("That thread is not available to this investigation.")


class AuditUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Scope:
    """Trusted request scope, built from verified claims. The model never sees or sets it."""

    subject: str
    mailbox: str
    allowed_threads: frozenset[str]


def opaque(prefix: str, value: str) -> str:
    return f"{prefix}_{hashlib.sha256(value.encode()).hexdigest()[:12]}"


def decide(scope: Scope, thread: Thread | None) -> Reason:
    if thread is None:
        return "unknown_target"
    if thread.mailbox != scope.mailbox:
        return "owner_mismatch"
    if thread.thread_id not in scope.allowed_threads:
        return "outside_investigation"
    return "owner_verified"


class AuditLog:
    """Records decisions. A sink failure stops the read that was being decided."""

    def __init__(
        self,
        request_id: str,
        actor: str,
        sink: Callable[[AuditEvent], None] | None = None,
        parent_request_id: str | None = None,
    ) -> None:
        self.request_id = request_id
        self.actor = actor
        self.parent_request_id = parent_request_id
        self.events: list[AuditEvent] = []
        self._sink = sink

    def record(self, operation: Operation, target: str, reason: Reason, returned: int) -> None:
        event = AuditEvent(
            event_id=f"evt_{uuid.uuid4().hex[:16]}",
            request_id=self.request_id,
            parent_request_id=self.parent_request_id,
            actor=self.actor,
            operation=operation,
            target=opaque("thr", target),
            policy_version=POLICY_VERSION,
            decision="allow" if reason == "owner_verified" else "deny",
            reason=reason,
            returned_messages=returned,
            at=datetime.now(UTC),
        )
        if self._sink:
            try:
                self._sink(event)
            except Exception as error:
                raise AuditUnavailable from error
        self.events.append(event)


class ScopedMail:
    """Read-only mailbox tools bound to one scope, one budget and one trace."""

    def __init__(
        self, store: MailStore, scope: Scope, audit: AuditLog, budget: Budget, trace: RequestTrace
    ) -> None:
        self._store = store
        self._scope = scope
        self.audit = audit
        self._budget = budget
        self._trace = trace
        self.delivered_messages: dict[str, Message] = {}

    @property
    def delivered(self) -> set[str]:
        return set(self.delivered_messages)

    def authorize(self, operation: Operation, thread_id: str) -> Thread:
        """Decide and record. Returns the thread only when the read is allowed."""
        with self._trace.span("policy.check", "policy") as span:
            thread = self._store.get(thread_id)
            reason = decide(self._scope, thread)
            allowed = reason == "owner_verified"
            span.set_attributes(
                {
                    "operation": operation,
                    "decision": "allow" if allowed else "deny",
                    "reason": reason,
                    "policy_version": POLICY_VERSION,
                    "outcome": "ok" if allowed else "denied",
                }
            )
            reads_messages = operation == "get_thread" and allowed and thread is not None
            returned = len(self._fit(thread)[0]) if reads_messages and thread else 0
            self.audit.record(operation, thread_id, reason, returned)
            if not allowed or thread is None:
                raise AccessDenied
            return thread

    def search_threads(self, query: str, limit: int) -> list[dict[str, Any]]:
        self._budget.spend_tool_call()
        # Scope first. Matching, counting and limiting only ever see permitted threads.
        permitted = [t for t in self._store.threads if decide(self._scope, t) == "owner_verified"]
        with self._trace.span("policy.check", "policy") as span:
            span.set_attributes(
                {
                    "operation": "search_threads",
                    "decision": "allow",
                    "reason": "owner_verified",
                    "policy_version": POLICY_VERSION,
                }
            )
            self.audit.record(
                "search_threads", f"mailbox:{self._scope.mailbox}", "owner_verified", 0
            )
        with self._trace.span("mailbox.search", "mailbox") as span:
            words = query.lower().split()
            headers = [t.header() for t in permitted]
            matches = [
                h
                for h in headers
                if all(
                    w in f"{h['subject']} {h['participant']} {h['snippet']}".lower() for w in words
                )
            ]
            span.set_attribute("returned_messages", 0)
            return matches[: max(1, min(limit, MAX_SEARCH_RESULTS))]

    def get_thread(self, thread_id: str) -> dict[str, Any]:
        self._budget.spend_tool_call()
        thread = self.authorize("get_thread", thread_id)
        with self._trace.span("mailbox.read", "mailbox") as span:
            kept, truncated, size = self._fit(thread)
            self._budget.evidence_bytes += size
            self.delivered_messages.update({m.id: m for m in kept})
            span.set_attributes(
                {
                    "returned_messages": len(kept),
                    "evidence_bytes": size,
                    "truncated": truncated,
                }
            )
            return {
                "thread_id": thread.thread_id,
                "subject": thread.subject,
                "truncated": truncated,
                "messages": [m.model_dump(mode="json") for m in kept],
            }

    def _fit(self, thread: Thread) -> tuple[list[Message], bool, int]:
        """Keep the newest messages that fit the remaining evidence budget."""
        kept: list[Message] = []
        size = 0
        truncated = False
        for message in reversed(thread.messages):
            if len(message.text) > MAX_MESSAGE_CHARS:
                message = message.model_copy(update={"text": message.text[:MAX_MESSAGE_CHARS]})
                truncated = True
            cost = len(message.text.encode())
            if size + cost > self._budget.evidence_bytes_left:
                truncated = True
                break
            kept.append(message)
            size += cost
        return kept[::-1], truncated, size
