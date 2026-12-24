"""The app asks for a reason exactly where the server refuses a status without one.

The dialog (components/StatusReasonDialog.tsx) checks the reason before it is
sent, so it holds the server's rules a second time: which statuses need one,
and how long it can be. A status missing there would be refused by the server
after the person has gone on; a longer limit there would lose them their text.
"""

from __future__ import annotations

import re
from pathlib import Path

from audit.db import repo

FRONTEND = Path(__file__).resolve().parents[2] / "src/audit/web/frontend/src"
DECISION = (FRONTEND / "statusDecision.ts").read_text(encoding="utf-8")
TERMS = (FRONTEND / "lib/terms.ts").read_text(encoding="utf-8")


def _found(pattern: str, source: str) -> str:
    match = re.search(pattern, source, re.DOTALL)
    assert match, f"not found: {pattern}"
    return match[1]


def test_the_same_statuses_need_a_reason_and_each_says_what_a_good_one_holds() -> None:
    asked = _found(r"RATIONALE_REQUIRED_STATUSES = new Set<FindingStatus>\(\[(.*?)\]\)", DECISION)
    hints = _found(r"STATUS_REASON_HINT: [^=]+= \{(.*?)\n\};", TERMS)
    assert set(re.findall(r'"(\w+)"', asked)) == repo._DECISIVE_STATUSES
    assert set(re.findall(r'^  (\w+): "[^"]+",$', hints, re.MULTILINE)) == repo._DECISIVE_STATUSES


def test_the_limit_is_the_servers() -> None:
    limit = _found(r"MAX_RATIONALE_LENGTH = (\d+);", DECISION)
    assert int(limit) == repo.MAX_STATUS_RATIONALE_LENGTH
