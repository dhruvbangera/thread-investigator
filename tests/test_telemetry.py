from opentelemetry import trace

from investigator.telemetry import RequestTrace


def test_only_allowlisted_attributes_are_exported():
    request = RequestTrace("req")
    with request.span("model.call", "bedrock") as span:
        span.set_attributes({"input_tokens": 5, "prompt": "secret", "gen_ai.input.messages": "x"})
    assert request.records[0].attributes == {"input_tokens": 5}


def test_exception_text_is_not_exported():
    request = RequestTrace("req")
    try:
        with request.span("mailbox.read", "mailbox"):
            raise ValueError("secret subject line")
    except ValueError:
        pass
    assert request.records[0].outcome == "error"
    assert "secret" not in request.records[0].model_dump_json()


def test_no_global_provider_so_library_spans_are_never_recorded():
    RequestTrace("req")
    with trace.get_tracer("strands").start_as_current_span("chat") as span:
        assert not span.is_recording()
