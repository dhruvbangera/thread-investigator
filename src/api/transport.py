"""How the BFF reaches the runtime, and what each failure says about a billed call."""

import asyncio
import urllib.parse
from typing import Protocol

import httpx

from investigator.contracts import InvokeRequest, InvokeResult
from investigator.handler import Runtime
from investigator.identity import InvalidToken


class DispatchError(Exception):
    """`ambiguous` means the runtime may have run, so the request must not be sent again."""

    def __init__(self, code: str, *, ambiguous: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.ambiguous = ambiguous


class RuntimeClient(Protocol):
    def invoke(self, request: InvokeRequest, token: str, session_id: str) -> InvokeResult: ...


class InProcessRuntime:
    """Local development. Same handler as the container, without the network hop."""

    def __init__(self, runtime: Runtime) -> None:
        self._runtime = runtime

    def invoke(self, request: InvokeRequest, token: str, session_id: str) -> InvokeResult:
        try:
            return asyncio.run(self._runtime.handle(request, token))
        except InvalidToken:
            raise DispatchError("token_rejected") from None


REJECTED = {
    400: "request_rejected",
    401: "token_rejected",
    402: "quota_exceeded",
    403: "token_rejected",
    404: "runtime_not_found",
    409: "session_conflict",
    422: "request_rejected",
    429: "throttled",
}


class AgentCoreRuntime:
    def __init__(
        self, runtime_arn: str, region: str, transport: httpx.BaseTransport | None = None
    ) -> None:
        arn = urllib.parse.quote(runtime_arn, safe="")
        self._url = (
            f"https://bedrock-agentcore.{region}.amazonaws.com"
            f"/runtimes/{arn}/invocations?qualifier=DEFAULT"
        )
        # Longer than the runtime's own deadline, so the runtime normally reports the timeout.
        self._http = httpx.Client(timeout=httpx.Timeout(75, connect=5), transport=transport)

    def invoke(self, request: InvokeRequest, token: str, session_id: str) -> InvokeResult:
        headers = {
            "Authorization": f"Bearer {token}",
            "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": session_id,
        }
        try:
            response = self._http.post(
                self._url, headers=headers, json=request.model_dump(mode="json")
            )
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise DispatchError("runtime_unreachable") from None
        except httpx.HTTPError:
            raise DispatchError("connection_lost", ambiguous=True) from None
        if response.status_code in REJECTED:
            raise DispatchError(REJECTED[response.status_code])
        if response.status_code != 200:
            raise DispatchError("runtime_error", ambiguous=True)
        try:
            return InvokeResult.model_validate_json(response.content)
        except ValueError:
            raise DispatchError("invalid_response", ambiguous=True) from None
