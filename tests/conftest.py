import json
from pathlib import Path

import pytest

from investigator.budget import Budget, Limits
from investigator.mail import MailStore
from investigator.policy import AuditLog, Scope, ScopedMail
from investigator.telemetry import RequestTrace

ROOT = Path(__file__).parent.parent
EXPECTED = json.loads((ROOT / "tests/data/expected.json").read_text())
MARKER = EXPECTED["denied_control"]["forbidden_marker"]


@pytest.fixture(scope="session")
def store() -> MailStore:
    return MailStore.load(ROOT / "fixtures/mail.json")


@pytest.fixture
def make_mail(store):
    """Build request-scoped tools the way the runtime does."""

    def build(mailbox="A", allowed=("maya",), limits=None, sink=None, mail=None):
        trace = RequestTrace("req-test")
        audit = AuditLog(request_id="req-test", actor="act_test", sink=sink)
        scope = Scope(subject="sub-a", mailbox=mailbox, allowed_threads=frozenset(allowed))
        return ScopedMail(mail or store, scope, audit, Budget(limits or Limits()), trace)

    return build
