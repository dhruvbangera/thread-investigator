"""Runs the container with a scripted model and checks the AgentCore contract over HTTP."""

import subprocess
import sys
import time
import uuid

import httpx
from jwt.algorithms import RSAAlgorithm

from devkit.issuer import LocalIssuer

IMAGE = "thread-investigator:smoke"


def docker(*arguments: str) -> str:
    done = subprocess.run(  # noqa: S603
        ["docker", *arguments],  # noqa: S607
        check=True,
        text=True,
        capture_output=True,
    )
    return done.stdout.strip()


def check(label: str, passed: bool) -> None:
    print(f"{'ok  ' if passed else 'FAIL'} {label}")
    if not passed:
        sys.exit(1)


def main() -> None:
    issuer = LocalIssuer()
    key = RSAAlgorithm.to_jwk(issuer.key.public_key())
    container = docker(
        "run", "--rm", "-d", "--read-only", "--cap-drop=ALL", "--memory=1g",
        "-p", "127.0.0.1::8080", "-e", f"DEVKIT_PUBLIC_JWK={key}", IMAGE,
    )  # fmt: skip
    try:
        url = f"http://{docker('port', container, '8080').splitlines()[0]}"
        for _ in range(60):
            try:
                if httpx.get(f"{url}/ping").status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.5)
        else:
            print(docker("logs", container))
            check("container starts", False)
        check("GET /ping is healthy", httpx.get(f"{url}/ping").json() == {"status": "Healthy"})
        platform = docker("image", "inspect", IMAGE, "--format", "{{.Os}}/{{.Architecture}}")
        check(f"image is linux/arm64 (found {platform})", platform == "linux/arm64")
        check("process is not root", docker("exec", container, "id", "-u") == "10001")
        body = {
            "operation": "investigate",
            "request_id": str(uuid.uuid4()),
            "thread_id": "maya",
            "question": "What do I owe Maya, and when?",
            "trace_id": uuid.uuid4().hex,
            "parent_span_id": uuid.uuid4().hex[:16],
        }
        bearer = {"Authorization": f"Bearer {issuer.token()}"}
        reply = httpx.post(f"{url}/invocations", json=body, headers=bearer, timeout=30)
        answer = reply.json().get("answer") or {}
        check("POST /invocations answers Maya's thread", answer.get("due_date") == "2026-12-15")
        check(
            "missing token is rejected",
            httpx.post(f"{url}/invocations", json=body).status_code == 401,
        )
        foreign = httpx.post(
            f"{url}/invocations", json=body | {"thread_id": "river"}, headers=bearer
        )
        check("foreign thread is denied", foreign.json()["status"] == "denied")
    finally:
        docker("stop", "-t", "2", container)


if __name__ == "__main__":
    main()
