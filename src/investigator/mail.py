"""Immutable synthetic mail snapshot. Knows nothing about who is asking."""

from datetime import datetime
from pathlib import Path
from typing import Self

from investigator.contracts import Contract


class Message(Contract):
    id: str
    sender: str
    role: str
    sent_at: datetime
    text: str


class Thread(Contract):
    thread_id: str
    mailbox: str
    subject: str
    messages: list[Message]

    def header(self) -> dict[str, str | int]:
        last = self.messages[-1]
        return {
            "thread_id": self.thread_id,
            "subject": self.subject,
            "participant": self.messages[0].sender,
            "last_message_at": last.sent_at.isoformat(),
            "message_count": len(self.messages),
            "snippet": last.text[:120],
        }


class MailStore(Contract):
    version: str
    timezone: str
    as_of: datetime
    threads: list[Thread]

    @classmethod
    def load(cls, path: Path) -> Self:
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

    def get(self, thread_id: str) -> Thread | None:
        return next((t for t in self.threads if t.thread_id == thread_id), None)

    def threads_for(self, mailbox: str) -> list[Thread]:
        return [t for t in self.threads if t.mailbox == mailbox]
