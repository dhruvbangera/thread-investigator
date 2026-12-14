"""Turns a Cognito access token into a trusted principal.

AgentCore validates the same token before the container sees it. The runtime repeats the check so
that its trust in the mailbox claim does not depend on how it was reached.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import jwt

MAILBOX_BY_GROUP = {"inbox-a": "A", "inbox-b": "B"}
OPERATOR_GROUP = "operator"


class InvalidToken(Exception):
    pass


@dataclass(frozen=True)
class Principal:
    subject: str
    mailbox: str
    operator: bool
    expires_at: int


class TokenVerifier:
    def __init__(
        self, issuer: str, client_id: str, scope: str, resolve_key: Callable[[str], Any]
    ) -> None:
        self._issuer = issuer
        self._client_id = client_id
        self._scope = scope
        self._resolve_key = resolve_key

    @classmethod
    def for_cognito(cls, issuer: str, client_id: str, scope: str) -> "TokenVerifier":
        keys = jwt.PyJWKClient(f"{issuer}/.well-known/jwks.json", timeout=5)
        return cls(issuer, client_id, scope, lambda t: keys.get_signing_key_from_jwt(t).key)

    def _decode(self, token: str, **options: Any) -> dict[str, Any]:
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                self._resolve_key(token),
                algorithms=["RS256"],
                issuer=self._issuer,
                options={"require": ["exp", "iss", "sub", "token_use"]},
                **options,
            )
        except jwt.PyJWTError as error:
            raise InvalidToken(type(error).__name__) from error
        return claims

    def access(self, token: str) -> Principal:
        # Cognito access tokens carry client_id instead of aud.
        claims = self._decode(token)
        if claims["token_use"] != "access":
            raise InvalidToken("wrong_token_type")
        if claims.get("client_id") != self._client_id:
            raise InvalidToken("wrong_client")
        if self._scope not in str(claims.get("scope", "")).split():
            raise InvalidToken("missing_scope")
        groups = claims.get("cognito:groups") or []
        mailboxes = [MAILBOX_BY_GROUP[g] for g in groups if g in MAILBOX_BY_GROUP]
        if len(mailboxes) != 1:
            raise InvalidToken("mailbox_not_assigned")
        return Principal(claims["sub"], mailboxes[0], OPERATOR_GROUP in groups, claims["exp"])

    def id_token(self, token: str, nonce: str) -> str:
        """Check the ID token from the code exchange and return its subject."""
        claims = self._decode(token, audience=self._client_id)
        if claims["token_use"] != "id" or claims.get("nonce") != nonce:
            raise InvalidToken("id_token_mismatch")
        return str(claims["sub"])
