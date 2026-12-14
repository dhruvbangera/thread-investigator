"""A local stand-in for Cognito. It signs real JWTs, so the production verifier is exercised."""

import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from investigator.identity import TokenVerifier

ISSUER = "https://devkit.invalid"
CLIENT_ID = "devkit-client"
SCOPE = "thread-investigator/investigate"
USERS = {
    "demo-a": {"sub": "devkit-user-a", "groups": ["inbox-a", "operator"]},
    "demo-b": {"sub": "devkit-user-b", "groups": ["inbox-b"]},
}


class LocalIssuer:
    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def verifier(self) -> TokenVerifier:
        return TokenVerifier(ISSUER, CLIENT_ID, SCOPE, lambda _token: self.key.public_key())

    def token(self, user: str = "demo-a", ttl: int = 3600, **overrides: Any) -> str:
        claims = {
            "iss": ISSUER,
            "sub": USERS[user]["sub"],
            "cognito:groups": USERS[user]["groups"],
            "client_id": CLIENT_ID,
            "scope": f"openid {SCOPE}",
            "token_use": "access",
            "exp": int(time.time()) + ttl,
        }
        claims = {k: v for k, v in (claims | overrides).items() if v is not None}
        return jwt.encode(claims, self.key, algorithm="RS256")
