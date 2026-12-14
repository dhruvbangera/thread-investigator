"""CloudWatch Logs writer for allowlisted spans, request metrics and audit events."""

import json
import time
import uuid
from typing import Any

from investigator.contracts import AuditEvent, InvokeResult

NAMESPACE = "ThreadInvestigator"


class LogWriter:
    """Synchronous on purpose. An accepted call is the evidence that a decision was recorded."""

    def __init__(self, client: Any, group: str) -> None:
        self._client = client
        self._group = group
        self._stream: str | None = None

    def put(self, records: list[dict[str, Any]]) -> None:
        if self._stream is None:
            stream = f"runtime/{uuid.uuid4().hex}"
            self._client.create_log_stream(logGroupName=self._group, logStreamName=stream)
            self._stream = stream
        now = int(time.time() * 1000)
        response = self._client.put_log_events(
            logGroupName=self._group,
            logStreamName=self._stream,
            logEvents=[{"timestamp": now, "message": json.dumps(r)} for r in records],
        )
        if response.get("rejectedLogEventsInfo"):
            raise RuntimeError("log events rejected")


def write_audit(writer: LogWriter, event: AuditEvent) -> None:
    writer.put([event.model_dump(mode="json")])


def write_result(writer: LogWriter, result: InvokeResult) -> None:
    writer.put([s.model_dump(mode="json") for s in result.spans] + [metrics(result)])


def metrics(result: InvokeResult) -> dict[str, Any]:
    """Embedded metric format. CloudWatch extracts the metrics without an extra API call."""
    root = next(s for s in result.spans if s.name == "runtime.handle")
    values = {
        "DurationMs": root.duration_us / 1000,
        "ModelCalls": result.usage.model_calls,
        "InputTokens": result.usage.input_tokens,
        "OutputTokens": result.usage.output_tokens,
        "Denied": sum(e.decision == "deny" for e in result.audit),
        "Failed": int(result.status == "failed"),
    }
    # Unknown usage is left out so it cannot be read as zero.
    known = {k: v for k, v in values.items() if v is not None}
    units = {"DurationMs": "Milliseconds"}
    return {
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": NAMESPACE,
                    "Dimensions": [["operation"]],
                    "Metrics": [{"Name": k, "Unit": units.get(k, "Count")} for k in known],
                }
            ],
        },
        "operation": root.attributes["operation"],
        "request_id": result.request_id,
        "status": result.status,
        **known,
    }
