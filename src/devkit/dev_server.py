"""`make dev`: the real BFF and policy with a scripted model and a local test identity."""

import os
from pathlib import Path

import uvicorn

from api.app import Deps, create_app
from api.auth import Session
from api.ledger import Ledger
from api.transport import InProcessRuntime
from devkit.issuer import LocalIssuer
from devkit.scripts import scripted_model
from investigator.handler import Runtime
from investigator.mail import MailStore

ROOT = Path(__file__).parents[2]


def build(db: Path | str, static: Path | None = None, delay: float = 0.0) -> Deps:
    issuer = LocalIssuer()
    verifier = issuer.verifier()
    store = MailStore.load(ROOT / "fixtures/mail.json")
    ledger = Ledger(db)
    ledger.recover()

    def local_login(user: str) -> Session:
        token = issuer.token(user)
        return Session(verifier.access(token), token)

    return Deps(
        mode="local",
        store=store,
        ledger=ledger,
        runtime=InProcessRuntime(
            Runtime(
                store=store,
                verifier=verifier,
                build_model=lambda _limits: scripted_model(delay),
                model_id="scripted",
            )
        ),
        local_login=local_login,
        static=static,
    )


if __name__ == "__main__":
    (ROOT / ".local").mkdir(exist_ok=True)
    port = int(os.environ.get("TI_PORT", "8000"))
    db = os.environ.get("TI_DB", str(ROOT / ".local/dev.sqlite"))
    deps = build(db, ROOT / "web/dist-app", delay=0.6)
    print(f"Local test mode, scripted model: http://localhost:{port}")
    uvicorn.run(create_app(deps), host="127.0.0.1", port=port, access_log=False)
