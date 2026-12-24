"""A report's screens stay when one refresh fails, and so will the next one.

``hooks/reportRefresh.ts`` names the queries it does this for. A screen drawn
from a query that is not named there would be taken away by one failed refresh,
and nobody would notice until it happened. So each query in the interface is
named there, or here with the ones that need no such care.
"""

from __future__ import annotations

import re
from pathlib import Path

FRONTEND_SRC = Path(__file__).resolve().parents[2] / "src/audit/web/frontend/src"
_QUERY = re.compile(r'queryKey: \["([a-z0-9-]+)"')

NOT_A_REPORT = {
    "ai-install",
    "ai-plan",
    "ai-preferences",
    "ai-runtime",
    "capabilities",
    "coverage-checks",
    "coverage-found",
    "google-sign-in",
    "local-login-scan",
    "local-sign-in",
    "scans",
    "scope-preview",
    "tracking",
}
# When one of these fails, its part of the screen says so or is left out.
A_PART_OF_A_SCREEN = {
    "document-hidden-links",
    "document-link-states",
    "document-on-page",
    "export-options",
    "scan-settings",
    "suggestion-status",
}
# It stays too, but is not loaded again by itself (INSPECTED_PAGE).
THE_INSPECTED_PAGE = {"page-inspection"}


def test_every_query_of_a_report_is_kept_when_a_refresh_fails() -> None:
    rule = (FRONTEND_SRC / "hooks/reportRefresh.ts").read_text(encoding="utf-8")
    names = rule.partition("const REPORT_QUERIES = [")[2].partition("]")[0]
    kept = set(re.findall(r'"([a-z0-9-]+)"', names))
    used = {
        name
        for file in FRONTEND_SRC.rglob("*.ts*")
        for name in _QUERY.findall(file.read_text(encoding="utf-8"))
    }
    assert {"scan", "issues"} <= kept & used, "this test no longer reads the names"
    assert used - kept - NOT_A_REPORT - A_PART_OF_A_SCREEN - THE_INSPECTED_PAGE == set(), (
        "If a report's screen is drawn from it, name it in hooks/reportRefresh.ts; if not, here."
    )
