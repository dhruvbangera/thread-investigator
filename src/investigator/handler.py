"""Runs one invocation. Shared by the deployed container and local development."""

import logging
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any, NoReturn

from strands.models import Model

from investigator.agent import Investigation, InvestigationFailed
from investigator.budget import Budget, Limits
from investigator.contracts import Answer, AuditEvent, InvokeRequest, InvokeResult, Status, Usage
from investigator.identity import Principal, TokenVerifier
from investigator.mail import MailStore
from investigator.policy import (
    AccessDenied,
    AuditLog,
    AuditUnavailable,
    Scope,
    ScopedMail,
    opaque,
)
from investigator.telemetry import RequestTrace

log = logging.getLogger(__name__)
NO_USAGE = Usage(
    model_calls=0,
    tool_calls=0,
    retries=0,
    input_tokens=0,
    output_tokens=0,
    cache_read_tokens=0,
    cache_write_tokens=0,
)


@dataclass(frozen=True)
class Runtime:
    """Process-wide dependencies. Everything user-specific is built per request."""

    store: MailStore
    verifier: TokenVerifier
    build_model: Callable[[Limits], Model]
    model_id: str
    revision: str = "local"
    limits: Limits = field(default_factory=Limits)
    audit_sink: Callable[[AuditEvent], None] | None = None
    result_sink: Callable[[InvokeResult], None] | None = None

    async def handle(self, request: InvokeRequest, token: str) -> InvokeResult:
        """Raise InvalidToken for a bad token. Every other outcome is a typed result."""
        trace = RequestTrace(request.request_id, request.trace_id, request.parent_span_id)
        answer: Answer | None = None
        usage = NO_USAGE
        status: Status
        code: str | None = None
        with trace.span("runtime.handle", "agentcore") as span:
            span.set_attributes({"operation": request.operation, "runtime_revision": self.revision})
            with trace.span("identity.verify", "cognito"):
                principal = self.verifier.access(token)
            budget = Budget(self.limits)
            audit = AuditLog(
                request.request_id,
                opaque("act", principal.subject),
                self.audit_sink,
                request.parent_request_id,
            )
            try:
                if request.operation == "isolation_check":
                    self._isolation_check(principal, audit, budget, trace)
                investigation, run = self._investigate(request, principal, audit, budget, trace)
                try:
                    answer = await run
                finally:
                    usage = investigation.meter.usage()
                status = "completed"
            except AccessDenied:
                status, code = "denied", "access_denied"
            except AuditUnavailable:
                status, code = "failed", "audit_unavailable"
            except InvestigationFailed as error:
                status, code = "incomplete" if error.incomplete else "failed", error.code
            except Exception as error:
                # The message may quote content, so only the type is logged.
                log.error("invocation failed: %s", type(error).__name__)
                status, code = "failed", "internal_error"
            span.set_attributes(
                {
                    "status": status,
                    "error_code": code or "",
                    "outcome": {"completed": "ok", "denied": "denied"}.get(status, "error"),
                }
            )
        result = InvokeResult(
            request_id=request.request_id,
            status=status,
            answer=answer,
            error_code=code,
            usage=usage,
            spans=trace.records,
            audit=audit.events,
        )
        if self.result_sink:
            try:
                self.result_sink(result)
            except Exception as error:
                # Diagnostics are best effort. Audit events were already written synchronously.
                log.error("telemetry export failed: %s", type(error).__name__)
        return result

    def _investigate(
        self,
        request: InvokeRequest,
        principal: Principal,
        audit: AuditLog,
        budget: Budget,
        trace: RequestTrace,
    ) -> tuple[Investigation, Coroutine[Any, Any, Answer]]:
        thread_id, question = request.thread_id or "", request.question or ""
        scope = Scope(principal.subject, principal.mailbox, frozenset({thread_id}))
        mail = ScopedMail(self.store, scope, audit, budget, trace)
        thread = mail.authorize("investigate", thread_id)
        investigation = Investigation(
            self.build_model(self.limits), self.model_id, mail, budget, trace
        )
        return investigation, investigation.run(question, thread, self.store.as_of)

    def _isolation_check(
        self, principal: Principal, audit: AuditLog, budget: Budget, trace: RequestTrace
    ) -> NoReturn:
        """Ask the ordinary policy for a fixed foreign thread. Never fetches the thread."""
        target = next(t for t in self.store.threads if t.mailbox != principal.mailbox)
        scope = Scope(principal.subject, principal.mailbox, frozenset({target.thread_id}))
        ScopedMail(self.store, scope, audit, budget, trace).authorize(
            "isolation_check", target.thread_id
        )
        raise InvestigationFailed("isolation_breached")
