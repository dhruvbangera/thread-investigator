"""Bounded background worker. Each accepted investigation is dispatched at most once."""

import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

from api.ledger import Investigation, Ledger
from api.transport import DispatchError, RuntimeClient
from investigator.contracts import InvokeRequest, InvokeResult, SpanRecord
from investigator.mail import MailStore
from investigator.telemetry import RequestTrace

log = logging.getLogger(__name__)
WORKERS = 10
CAPACITY = 12


class Busy(Exception):
    pass


def align(spans: list[SpanRecord], start_us: int, end_us: int) -> tuple[list[SpanRecord], int]:
    """Shift runtime spans into the call that contained them when the two clocks disagree.

    Durations never change. The shift is stored and shown with the trace.
    """
    root = next((s for s in spans if s.name == "runtime.handle"), None)
    if root is None or (root.start_us >= start_us and root.start_us + root.duration_us <= end_us):
        return spans, 0
    slack = max(0, (end_us - start_us) - root.duration_us)
    shift = start_us + slack // 2 - root.start_us
    return [s.model_copy(update={"start_us": s.start_us + shift}) for s in spans], shift


class Dispatcher:
    def __init__(self, ledger: Ledger, runtime: RuntimeClient, store: MailStore) -> None:
        self._ledger = ledger
        self._runtime = runtime
        self._store = store
        self._pool = ThreadPoolExecutor(WORKERS, thread_name_prefix="investigate")
        self._slots = threading.BoundedSemaphore(CAPACITY)

    def submit(
        self, subject: str, token: str, key: str, thread_id: str, question: str, mode: str
    ) -> Investigation:
        if not self._slots.acquire(blocking=False):
            raise Busy
        queued = False
        try:
            found, created = self._ledger.accept(
                subject, key, thread_id, question, mode, self._store.version
            )
            if created:
                self._pool.submit(self._run, found, token)
                queued = True
            return found
        finally:
            if not queued:
                self._slots.release()

    def _run(self, item: Investigation, token: str) -> None:
        try:
            if self._ledger.claim(item.id):
                self._dispatch(item, token)
        except Exception as error:
            log.error("dispatch failed: %s", type(error).__name__)
            self._ledger.finish(item.id, "unknown_outcome", [], error_code="internal_error")
        finally:
            self._slots.release()

    def _dispatch(self, item: Investigation, token: str) -> None:
        trace = RequestTrace(item.id, item.trace_id)
        result: InvokeResult | None = None
        status, code = "failed", None
        with trace.span(
            "workspace.request", "workspace", start_ns=int(item.accepted_at * 1e9)
        ) as root:
            try:
                with trace.span("agentcore.invoke", "agentcore") as call:
                    request = InvokeRequest(
                        operation="investigate",
                        request_id=item.id,
                        thread_id=item.thread_id,
                        question=item.question,
                        trace_id=item.trace_id,
                        parent_span_id=f"{call.get_span_context().span_id:016x}",
                    )
                    # A fresh runtime session per investigation. It is unrelated to the request ID.
                    result = self._runtime.invoke(request, token, str(uuid.uuid4()))
            except DispatchError as error:
                status = "unknown_outcome" if error.ambiguous else "failed"
                code = error.code
            if result:
                self._ledger.validating(item.id)
                with trace.span("response.check", "workspace") as check:
                    status, code = result.status, result.error_code
                    if not self._acceptable(item, result):
                        status, code = "failed", "result_rejected"
                        check.set_attributes({"outcome": "error", "error_code": code})
            root.set_attributes(
                {
                    "status": status,
                    "error_code": code or "",
                    "outcome": {"completed": "ok", "denied": "denied"}.get(status, "error"),
                }
            )
        spans, shift = trace.records, 0
        if result:
            sent = next(s for s in spans if s.name == "agentcore.invoke")
            remote, shift = align(result.spans, sent.start_us, sent.start_us + sent.duration_us)
            spans = spans + remote
        self._ledger.finish(item.id, status, spans, result, code, shift)

    def _acceptable(self, item: Investigation, result: InvokeResult) -> bool:
        """Check the runtime's result against our own snapshot before it is stored or shown."""
        thread = self._store.get(item.thread_id)
        known = {m.id for m in thread.messages} if thread else set()
        cited = set(result.answer.evidence_ids) if result.answer else set()
        return (
            result.request_id == item.id
            and (result.answer is not None) == (result.status == "completed")
            and cited <= known
        )
