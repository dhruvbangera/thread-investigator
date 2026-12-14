"""The evaluation was fixed before the model was tested. These files must not change."""

import hashlib
import json

from conftest import ROOT

LOCK = json.loads((ROOT / "evals/LOCK.json").read_text())


def test_locked_evaluation_files_are_unchanged():
    changed = [
        name
        for name, digest in (LOCK["evaluation"] | LOCK["harness"]).items()
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest
    ]
    assert changed == []
