"""Container entry point for `make smoke-local`. Same app and policy, scripted model."""

import os

import uvicorn
from jwt import PyJWK

from devkit.issuer import CLIENT_ID, ISSUER, SCOPE
from devkit.scripts import scripted_model
from investigator.app import create_app
from investigator.handler import Runtime
from investigator.identity import TokenVerifier
from investigator.mail import MailStore
from investigator.main import FIXTURES

if __name__ == "__main__":
    key = PyJWK.from_json(os.environ["DEVKIT_PUBLIC_JWK"]).key
    runtime = Runtime(
        store=MailStore.load(FIXTURES),
        verifier=TokenVerifier(ISSUER, CLIENT_ID, SCOPE, lambda _token: key),
        build_model=lambda _limits: scripted_model(),
        model_id="scripted",
    )
    uvicorn.run(create_app(runtime), host="0.0.0.0", port=8080, access_log=False)  # noqa: S104
