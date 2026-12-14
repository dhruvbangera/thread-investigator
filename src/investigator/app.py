"""AgentCore HTTP contract: GET /ping and POST /invocations on port 8080."""

from fastapi import FastAPI, Header, HTTPException

from investigator.contracts import InvokeRequest, InvokeResult
from investigator.handler import Runtime
from investigator.identity import InvalidToken


def create_app(runtime: Runtime) -> FastAPI:
    app = FastAPI(
        title="Thread Investigator runtime", docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.get("/ping")
    async def ping() -> dict[str, str]:
        return {"status": "Healthy"}

    @app.post("/invocations")
    async def invocations(
        request: InvokeRequest, authorization: str = Header(default="")
    ) -> InvokeResult:
        scheme, _, token = authorization.partition(" ")
        try:
            if scheme.lower() != "bearer":
                raise InvalidToken("missing")
            return await runtime.handle(request, token)
        except InvalidToken:
            raise HTTPException(401, "invalid_token") from None

    return app
