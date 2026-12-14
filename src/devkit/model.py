"""A deterministic model double for the Strands loop. It does not reason about email."""

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterable, Callable
from typing import Any

from strands.models import Model

# A step is a tool call {"tool": name, "input": {...}}, plain text {"text": ...}, or an exception.
Step = dict[str, Any] | Exception
Choose = Callable[[list[Any], int], Step]


class ScriptedModel(Model):
    def __init__(self, choose: Choose | list[Step], delay: float = 0.0) -> None:
        self._choose = (lambda _m, i: choose[i]) if isinstance(choose, list) else choose
        self._delay = delay
        self.calls = 0
        self.seen: list[Any] = []

    def update_config(self, **_: Any) -> None:
        raise NotImplementedError

    def get_config(self) -> dict[str, Any]:
        return {"model_id": "scripted"}

    def structured_output(self, *_: Any, **__: Any) -> AsyncGenerator[dict[str, Any]]:
        raise NotImplementedError

    async def _events(self, messages: list[Any], size: int) -> AsyncGenerator[Any]:
        call, self.calls = self.calls, self.calls + 1
        self.seen = messages
        await asyncio.sleep(self._delay)
        step = self._choose(messages, call)
        if isinstance(step, Exception):
            raise step
        yield {"messageStart": {"role": "assistant"}}
        if "tool" in step:
            body = json.dumps(step["input"])
            start = {"toolUse": {"name": step["tool"], "toolUseId": f"tool-{call}"}}
            yield {"contentBlockStart": {"start": start}}
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": body}}}}
        else:
            body = step["text"]
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": body}}}
        yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "tool_use" if "tool" in step else "end_turn"}}
        tokens = {"inputTokens": size // 4, "outputTokens": len(body) // 4}
        usage = {**tokens, "totalTokens": sum(tokens.values())}
        yield {"metadata": {"usage": usage, "metrics": {"latencyMs": 0}}}

    def stream(
        self, messages: Any, tool_specs: Any = None, system_prompt: Any = None, **_: Any
    ) -> AsyncIterable[Any]:
        size = len(json.dumps([messages, tool_specs, system_prompt], default=str))
        return self._events(messages, size)
