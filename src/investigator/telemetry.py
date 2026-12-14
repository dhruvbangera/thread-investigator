"""OpenTelemetry spans with an allowlist between the SDK and anything that stores them.

The tracer provider is private to each request and never registered globally. Strands and other
instrumented libraries therefore get OpenTelemetry's no-op tracer, so their prompt and message
attributes are never recorded in the first place.
"""

import secrets
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import get_args

from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.trace import NonRecordingSpan, Span, SpanContext, TraceFlags

from investigator.contracts import Service, SpanRecord

ALLOWED_ATTRIBUTES = frozenset(
    {
        "attempt",
        "cache_read_tokens",
        "cache_write_tokens",
        "decision",
        "error_code",
        "evidence_bytes",
        "input_tokens",
        "limit",
        "model_id",
        "operation",
        "output_tokens",
        "policy_version",
        "reason",
        "returned_messages",
        "runtime_revision",
        "status",
        "stop_reason",
        "truncated",
    }
)
SERVICES = frozenset(get_args(Service))


class AllowlistExporter(SpanExporter):
    def __init__(self, request_id: str) -> None:
        self.request_id = request_id
        self.records: list[SpanRecord] = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        for span in spans:
            raw = dict(span.attributes or {})
            service = raw.get("service")
            if service not in SERVICES or span.start_time is None or span.end_time is None:
                continue
            self.records.append(
                SpanRecord.model_validate(
                    {
                        "request_id": self.request_id,
                        "trace_id": f"{span.context.trace_id:032x}",
                        "span_id": f"{span.context.span_id:016x}",
                        "parent_id": f"{span.parent.span_id:016x}" if span.parent else None,
                        "name": span.name,
                        "service": service,
                        "start_us": span.start_time // 1000,
                        "duration_us": (span.end_time - span.start_time) // 1000,
                        "outcome": raw.get("outcome", "ok"),
                        "attributes": {k: v for k, v in raw.items() if k in ALLOWED_ATTRIBUTES},
                    }
                )
            )
        return SpanExportResult.SUCCESS


class RequestIds(RandomIdGenerator):
    """The request's trace ID, with span IDs from the operating system.

    AgentCore instances can start with the same `random` state, so the SDK's default span IDs
    repeat across them.
    """

    def __init__(self, trace_id: str) -> None:
        self._trace_id = int(trace_id, 16)

    def generate_trace_id(self) -> int:
        return self._trace_id

    def generate_span_id(self) -> int:
        return secrets.randbits(64) or 1


class RequestTrace:
    """All spans for one request in one process.

    A trace ID alone starts the root of that trace. With a parent span ID it continues one that
    began in another process.
    """

    def __init__(
        self, request_id: str, trace_id: str | None = None, parent_span_id: str | None = None
    ) -> None:
        self._exporter = AllowlistExporter(request_id)
        provider = TracerProvider(id_generator=RequestIds(trace_id) if trace_id else None)
        provider.add_span_processor(SimpleSpanProcessor(self._exporter))
        self._tracer = provider.get_tracer("thread-investigator")
        self._remote_parent = None
        if trace_id and parent_span_id:
            parent = SpanContext(
                int(trace_id, 16), int(parent_span_id, 16), True, TraceFlags(TraceFlags.SAMPLED)
            )
            self._remote_parent = trace.set_span_in_context(NonRecordingSpan(parent))

    def start(self, name: str, service: Service, start_ns: int | None = None) -> Span:
        """Start a span under the current one, or under the remote parent at the top."""
        current = trace.get_current_span().get_span_context()
        context = None if current.is_valid else self._remote_parent
        return self._tracer.start_span(
            name, context=context, attributes={"service": service}, start_time=start_ns
        )

    @contextmanager
    def span(self, name: str, service: Service, start_ns: int | None = None) -> Iterator[Span]:
        span = self.start(name, service, start_ns)
        # Exception text can quote content, so only the fact of the error is recorded.
        with trace.use_span(
            span, end_on_exit=True, record_exception=False, set_status_on_exception=False
        ):
            try:
                yield span
            except Exception:
                if "outcome" not in (getattr(span, "attributes", None) or {}):
                    span.set_attribute("outcome", "error")
                raise

    @property
    def records(self) -> list[SpanRecord]:
        return sorted(self._exporter.records, key=lambda s: (s.start_us, -s.duration_us))
