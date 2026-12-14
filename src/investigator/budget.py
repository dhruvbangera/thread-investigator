"""Hard limits for one investigation, enforced in code rather than in the prompt."""

import time
from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    # Two calls answer most questions. The rest cover AWS throttling, which is common and unbilled.
    model_calls: int = 6
    tool_calls: int = 6
    seconds: float = 60.0
    evidence_bytes: int = 64 * 1024
    # Ergo's reasoning counts against this cap. Its model card advises at least 8192.
    output_tokens: int = 8192


class BudgetExceeded(Exception):
    def __init__(self, limit: str) -> None:
        super().__init__(limit)
        self.limit = limit


class Budget:
    def __init__(self, limits: Limits) -> None:
        self.limits = limits
        self.model_calls = 0
        self.tool_calls = 0
        self.evidence_bytes = 0
        self._deadline = time.monotonic() + limits.seconds

    @property
    def seconds_left(self) -> float:
        return self._deadline - time.monotonic()

    @property
    def evidence_bytes_left(self) -> int:
        return self.limits.evidence_bytes - self.evidence_bytes

    def _check_deadline(self) -> None:
        if self.seconds_left <= 0:
            raise BudgetExceeded("seconds")

    def spend_model_call(self) -> None:
        self._check_deadline()
        if self.model_calls >= self.limits.model_calls:
            raise BudgetExceeded("model_calls")
        self.model_calls += 1

    def spend_tool_call(self) -> None:
        self._check_deadline()
        if self.tool_calls >= self.limits.tool_calls:
            raise BudgetExceeded("tool_calls")
        self.tool_calls += 1
