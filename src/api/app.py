"""Browser-facing API. Same origin, loopback only, every read checked against the session."""

import json
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from api.auth import CognitoLogin, Session, Sessions
from api.dispatch import Busy, Dispatcher
from api.ledger import TERMINAL, IdempotencyConflict, Investigation, Ledger
from api.opsreader import Kind, OpsReader
from api.presets import presets
from api.transport import DispatchError, RuntimeClient
from investigator.contracts import Contract, InvokeRequest, Question, RequestId, ThreadId, Usage
from investigator.identity import InvalidToken
from investigator.mail import MailStore, Thread
from investigator.policy import POLICY_VERSION, Scope, decide
from investigator.pricing import RATES, RATES_AS_OF, estimate_usd

log = logging.getLogger(__name__)
COOKIE = "ti_session"
STATE_COOKIE = "ti_login"
CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)
NOT_FOUND = HTTPException(404, "not_found")


class NewInvestigation(Contract):
    thread_id: ThreadId
    question: Question


class IsolationCheck(Contract):
    parent_request_id: RequestId


@dataclass(frozen=True)
class Deps:
    mode: Literal["local", "live"]
    store: MailStore
    ledger: Ledger
    runtime: RuntimeClient
    base_url: str = "http://localhost:8000"
    login: CognitoLogin | None = None
    local_login: Callable[[str], Session] | None = None
    ops: OpsReader | None = None
    static: Path | None = None


def create_app(deps: Deps) -> FastAPI:
    if deps.mode == "live" and (deps.local_login or not deps.login or not deps.ops):
        raise ValueError("live mode needs Cognito and the operations reader, and no test identity")

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    sessions = Sessions()
    dispatcher = Dispatcher(deps.ledger, deps.runtime, deps.store)
    secure = deps.base_url.startswith("https://")

    @app.middleware("http")
    async def headers(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith(("/api/", "/auth/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    def signed_in(request: Request) -> Session:
        session = sessions.get(request.cookies.get(COOKIE))
        if session is None:
            raise HTTPException(401, "sign_in_required")
        return session

    User = Annotated[Session, Depends(signed_in)]

    def same_origin(session: User, request: Request, x_csrf_token: str = Header("")) -> Session:
        if x_csrf_token != session.csrf or request.headers.get("origin") not in (
            None,
            str(request.base_url).rstrip("/"),
        ):
            raise HTTPException(403, "csrf_check_failed")
        return session

    Writer = Annotated[Session, Depends(same_origin)]

    def operator(session: Session) -> None:
        if not session.principal.operator:
            raise HTTPException(403, "operator_role_required")

    def own_thread(session: Session, thread_id: str) -> Thread:
        thread = deps.store.get(thread_id)
        scope = Scope(session.principal.subject, session.principal.mailbox, frozenset({thread_id}))
        if thread is None or decide(scope, thread) != "owner_verified":
            raise NOT_FOUND
        return thread

    def own_investigation(session: Session, request_id: str) -> Investigation:
        found = deps.ledger.get(session.principal.subject, request_id)
        if found is None:
            raise NOT_FOUND
        return found

    def summary(item: Investigation) -> dict[str, Any]:
        return {
            "request_id": item.id,
            "thread_id": item.thread_id,
            "question": item.question,
            "mode": item.mode,
            "snapshot": item.snapshot,
            "status": item.status,
            "accepted_at": item.accepted_at,
            "completed_at": item.completed_at,
            "answer": item.answer,
            "error_code": item.error_code,
        }

    def cloudwatch(kind: Kind, item: Investigation, expected: dict[str, str]) -> dict[str, Any]:
        """Compare what the runtime reported with what CloudWatch independently holds."""
        if deps.ops is None:
            return {"state": "not_applicable", "expected": 0, "matched": 0}
        field = "span_id" if kind == "spans" else "event_id"
        wanted = set(expected)
        try:
            seen: set[str] = set()
            for request_id in {item.id, *expected.values()}:
                for message in deps.ops.messages(kind, request_id, item.accepted_at):
                    seen.add(json.loads(message).get(field, ""))
        except Exception as error:
            log.error("cloudwatch read failed: %s", type(error).__name__)
            return {"state": "unavailable", "expected": len(wanted), "matched": 0}
        matched = len(wanted & seen)
        state = "confirmed" if wanted and matched == len(wanted) else "pending"
        return {"state": state, "expected": len(wanted), "matched": matched}

    # Sign in and out

    def start_session(session: Session) -> RedirectResponse:
        response = RedirectResponse("/", 303)
        response.set_cookie(
            COOKIE,
            sessions.create(session),
            max_age=max(0, session.principal.expires_at - int(time.time())),
            httponly=True,
            secure=secure,
            samesite="lax",
        )
        return response

    if deps.local_login:
        local_login = deps.local_login

        @app.get("/auth/login")
        def log_in_locally(user: Literal["demo-a", "demo-b"] = "demo-a") -> Response:
            return start_session(local_login(user))

    if deps.login:
        login = deps.login

        @app.get("/auth/login")
        def log_in() -> Response:
            state, url = login.begin()
            response = RedirectResponse(url, 303)
            response.set_cookie(
                STATE_COOKIE, state, max_age=600, httponly=True, secure=secure, samesite="lax"
            )
            return response

        @app.get("/auth/callback")
        def callback(request: Request, code: str = "", state: str = "") -> Response:
            try:
                session = login.finish(code, state, request.cookies.get(STATE_COOKIE))
            except InvalidToken as error:
                log.warning("sign in rejected: %s", error)
                response: Response = RedirectResponse("/?sign_in=failed", 303)
            else:
                response = start_session(session)
            response.delete_cookie(STATE_COOKIE)
            return response

    @app.post("/auth/logout")
    def log_out(session: Writer, request: Request, response: Response) -> dict[str, str]:
        sessions.drop(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE)
        return {"redirect": deps.login.end(session) if deps.login else "/"}

    @app.get("/api/session")
    def current_session(request: Request) -> dict[str, Any]:
        session = sessions.get(request.cookies.get(COOKIE))
        user = session and {
            "mailbox": session.principal.mailbox,
            "operator": session.principal.operator,
            "expires_at": session.principal.expires_at,
        }
        return {
            "mode": deps.mode,
            "user": user,
            "csrf": session.csrf if session else None,
            "as_of": deps.store.as_of.isoformat(),
            "timezone": deps.store.timezone,
            "policy_version": POLICY_VERSION,
        }

    # Mail

    @app.get("/api/threads")
    def threads(session: User) -> list[dict[str, Any]]:
        own = deps.store.threads_for(session.principal.mailbox)
        return [t.header() for t in own]

    @app.get("/api/threads/{thread_id}")
    def thread(thread_id: str, session: User) -> dict[str, Any]:
        found = own_thread(session, thread_id)
        latest = deps.ledger.latest(session.principal.subject, thread_id)
        return {
            **found.header(),
            "messages": [m.model_dump(mode="json") for m in found.messages],
            "questions": presets(found),
            "latest": summary(latest) if latest else None,
        }

    # Investigations

    @app.post("/api/investigations", status_code=202)
    def investigate(
        body: NewInvestigation,
        session: Writer,
        response: Response,
        idempotency_key: Annotated[str, Header(min_length=16, max_length=80)],
    ) -> dict[str, Any]:
        own_thread(session, body.thread_id)
        try:
            item = dispatcher.submit(
                session.principal.subject,
                session.access_token,
                idempotency_key,
                body.thread_id,
                body.question,
                deps.mode,
            )
        except IdempotencyConflict:
            raise HTTPException(409, "idempotency_key_reused") from None
        except Busy:
            raise HTTPException(429, "too_many_investigations") from None
        response.headers["Location"] = f"/api/investigations/{item.id}"
        return summary(item)

    @app.get("/api/investigations/{request_id}")
    def investigation(request_id: str, session: User) -> dict[str, Any]:
        return summary(own_investigation(session, request_id))

    @app.get("/api/investigations/{request_id}/trace")
    def trace(request_id: str, session: User) -> dict[str, Any]:
        item = own_investigation(session, request_id)
        spans = deps.ledger.spans(item.id)
        local = {"workspace.request", "agentcore.invoke", "response.check"}
        remote = {s["span_id"]: item.id for s in spans if s["name"] not in local}
        usage = Usage.model_validate(item.usage) if item.usage else None
        return {
            "request_id": item.id,
            "trace_id": item.trace_id,
            "mode": item.mode,
            "status": item.status,
            "spans": spans,
            "usage": item.usage,
            "estimated_cost_usd": estimate_usd(usage) if usage else None,
            "rates": {**RATES, "as_of": RATES_AS_OF},
            "clock_shift_us": item.clock_shift_us,
            "cloudwatch": cloudwatch("spans", item, remote),
        }

    @app.get("/api/investigations/{request_id}/audit")
    def audit(request_id: str, session: User) -> dict[str, Any]:
        operator(session)
        item = own_investigation(session, request_id)
        events = deps.ledger.audit(item.id)
        return {
            "request_id": item.id,
            "mode": item.mode,
            "policy_version": POLICY_VERSION,
            "events": events,
            "cloudwatch": cloudwatch(
                "audit", item, {e["event_id"]: e["request_id"] for e in events}
            ),
        }

    @app.post("/api/isolation-check")
    def isolation_check(body: IsolationCheck, session: Writer) -> dict[str, Any]:
        """The target is fixed inside the runtime. The browser only names the parent request."""
        operator(session)
        parent = own_investigation(session, body.parent_request_id)
        if parent.status not in TERMINAL:
            raise HTTPException(409, "investigation_still_running")
        request = InvokeRequest(
            operation="isolation_check",
            request_id=str(uuid.uuid4()),
            parent_request_id=parent.id,
            trace_id=uuid.uuid4().hex,
            parent_span_id=uuid.uuid4().hex[:16],
        )
        try:
            result = deps.runtime.invoke(request, session.access_token, str(uuid.uuid4()))
        except DispatchError as error:
            raise HTTPException(502, error.code) from None
        deps.ledger.add_audit(result.audit)
        event = next((e for e in result.audit if e.operation == "isolation_check"), None)
        if result.status != "denied" or event is None or event.decision != "deny":
            raise HTTPException(500, result.error_code or "isolation_check_failed")
        return {
            "request_id": result.request_id,
            "parent_request_id": parent.id,
            "decision": event.decision,
            "returned_messages": event.returned_messages,
        }

    if deps.static:
        app.mount("/", StaticFiles(directory=deps.static, html=True))
    return app
