"""Inference cost estimate. Runtime, logs and storage are billed separately."""

from investigator.contracts import Usage

# US cross-Region profile, standard tier, USD per million tokens. Recheck before paid runs:
# https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0.html
RATES_AS_OF = "2026-12-14"
RATES = {"input": 1.10, "output": 3.30, "cache_read": 0.033, "cache_write": 1.375}


def estimate_usd(usage: Usage) -> float | None:
    """Return None when any provider call did not report its tokens."""
    if usage.input_tokens is None or usage.output_tokens is None:
        return None
    return (
        usage.input_tokens * RATES["input"]
        + usage.output_tokens * RATES["output"]
        + (usage.cache_read_tokens or 0) * RATES["cache_read"]
        + (usage.cache_write_tokens or 0) * RATES["cache_write"]
    ) / 1_000_000
