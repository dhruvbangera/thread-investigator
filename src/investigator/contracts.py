"""Typed contracts shared by the runtime, the BFF and the replay bundle."""

from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

RequestId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{7,63}$")]
ThreadId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]{1,40}$")]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]
Status = Literal["completed", "incomplete", "denied", "failed"]
Service = Literal[
    "workspace", "cognito", "agentcore", "strands", "bedrock", "policy", "mailbox", "validator"
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Answer(Contract):
    """Final answer about what is owed in the thread. Call this once the evidence has been read."""

    state: Literal["action_required", "waiting_on_other", "resolved", "unclear"] = Field(
        description=(
            "action_required: the mailbox owner still owes something. waiting_on_other: the other "
            "person owes the next step. resolved: nothing is outstanding. unclear: the messages do "
            "not establish who owns the task."
        )
    )
    action: str | None = Field(
        max_length=160,
        description="Short imperative naming the person and the deliverable, without the date. "
        "Null unless state is action_required.",
    )
    owner: Literal["me", "counterparty"] | None = Field(
        description="Who owes the next step. Null when resolved or unclear."
    )
    due_date: date | None = Field(
        description="Resolved calendar date. Null when no message states a deadline."
    )
    evidence_ids: list[str] = Field(
        max_length=10,
        description="IDs of the messages that establish the action and the current deadline.",
    )
    reason: str = Field(max_length=280, description="One sentence explaining the evidence.")


class SpanRecord(Contract):
    """One exported span. Only these fields ever leave the process."""

    request_id: str
    trace_id: str
    span_id: str
    parent_id: str | None
    name: str
    service: Service
    start_us: int
    duration_us: int
    outcome: Literal["ok", "denied", "error"]
    attributes: dict[str, int | bool | str]


class AuditEvent(Contract):
    event_id: str
    request_id: str
    parent_request_id: str | None
    actor: str
    operation: Literal["investigate", "search_threads", "get_thread", "isolation_check"]
    target: str
    policy_version: str
    decision: Literal["allow", "deny"]
    reason: Literal["owner_verified", "owner_mismatch", "outside_investigation", "unknown_target"]
    returned_messages: int
    at: datetime


class Usage(Contract):
    """Totals over unique provider calls. Token fields are null when any call did not report."""

    model_calls: int
    tool_calls: int
    retries: int
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_write_tokens: int | None


class InvokeRequest(Contract):
    """Body the BFF sends to the runtime. Carries correlation only, never identity."""

    operation: Literal["investigate", "isolation_check"]
    request_id: RequestId
    parent_request_id: RequestId | None = None
    thread_id: ThreadId | None = None
    question: Question | None = None
    trace_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
    parent_span_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.operation == "investigate" and not (self.thread_id and self.question):
            raise ValueError("investigate needs thread_id and question")
        return self


class InvokeResult(Contract):
    request_id: str
    status: Status
    answer: Answer | None
    error_code: str | None
    usage: Usage
    spans: list[SpanRecord]
    audit: list[AuditEvent]
