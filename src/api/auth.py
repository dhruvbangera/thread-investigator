"""Browser sessions and the Cognito authorization code flow. Tokens never leave this process."""

import base64
import contextlib
import hashlib
import secrets
import time
import urllib.parse
from dataclasses import dataclass, field

import httpx

from investigator.identity import InvalidToken, Principal, TokenVerifier

LOGIN_SECONDS = 600


@dataclass(frozen=True)
class Session:
    principal: Principal
    access_token: str = field(repr=False)
    refresh_token: str | None = field(default=None, repr=False)
    csrf: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)


class Sessions:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    def create(self, session: Session) -> str:
        self._sessions = {
            k: s for k, s in self._sessions.items() if s.principal.expires_at > time.time()
        }
        session_id = secrets.token_urlsafe(32)
        self._sessions[session_id] = session
        return session_id

    def get(self, session_id: str | None) -> Session | None:
        session = self._sessions.get(session_id or "")
        if session and session.principal.expires_at <= time.time():
            return None
        return session

    def drop(self, session_id: str | None) -> Session | None:
        return self._sessions.pop(session_id or "", None)


@dataclass(frozen=True)
class PendingLogin:
    verifier: str
    nonce: str
    started: float


class CognitoLogin:
    def __init__(
        self,
        login_url: str,
        client_id: str,
        scope: str,
        base_url: str,
        verifier: TokenVerifier,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._login_url = login_url
        self._client_id = client_id
        self._scope = scope
        self._base_url = base_url.rstrip("/")
        self._verifier = verifier
        self._http = httpx.Client(timeout=10, transport=transport)
        self._pending: dict[str, PendingLogin] = {}

    @property
    def _callback(self) -> str:
        return f"{self._base_url}/auth/callback"

    def begin(self) -> tuple[str, str]:
        """Return the state to bind to this browser, and the URL to send it to."""
        now = time.time()
        self._pending = {k: p for k, p in self._pending.items() if now - p.started < LOGIN_SECONDS}
        state = secrets.token_urlsafe(32)
        login = PendingLogin(secrets.token_urlsafe(64), secrets.token_urlsafe(32), now)
        self._pending[state] = login
        digest = hashlib.sha256(login.verifier.encode()).digest()
        query = {
            "response_type": "code",
            "client_id": self._client_id,
            "redirect_uri": self._callback,
            "scope": f"openid {self._scope}",
            "state": state,
            "nonce": login.nonce,
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }
        return state, f"{self._login_url}/oauth2/authorize?{urllib.parse.urlencode(query)}"

    def finish(self, code: str, state: str, browser_state: str | None) -> Session:
        login = self._pending.pop(state, None)
        if (
            login is None
            or not browser_state
            or not secrets.compare_digest(state, browser_state)
            or time.time() - login.started >= LOGIN_SECONDS
        ):
            raise InvalidToken("state_mismatch")
        try:
            response = self._http.post(
                f"{self._login_url}/oauth2/token",
                data={
                    "grant_type": "authorization_code",
                    "client_id": self._client_id,
                    "code": code,
                    "redirect_uri": self._callback,
                    "code_verifier": login.verifier,
                },
            )
        except httpx.HTTPError:
            raise InvalidToken("exchange_failed") from None
        if response.status_code != 200:
            raise InvalidToken("exchange_failed")
        tokens = response.json()
        principal = self._verifier.access(tokens["access_token"])
        if self._verifier.id_token(tokens["id_token"], login.nonce) != principal.subject:
            raise InvalidToken("subject_mismatch")
        return Session(principal, tokens["access_token"], tokens.get("refresh_token"))

    def end(self, session: Session) -> str:
        """Revoke the refresh token and return the Cognito sign-out URL."""
        if session.refresh_token:
            # Best effort. The local session is already gone and the access token expires anyway.
            with contextlib.suppress(httpx.HTTPError):
                self._http.post(
                    f"{self._login_url}/oauth2/revoke",
                    data={"token": session.refresh_token, "client_id": self._client_id},
                )
        query = {"client_id": self._client_id, "logout_uri": f"{self._base_url}/"}
        return f"{self._login_url}/logout?{urllib.parse.urlencode(query)}"
