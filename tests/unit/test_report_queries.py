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
# A query's key starts with its name. Most are written where they are used, or
# where usePagedQuery is given its ``list``. The others come from a helper or a
# variable. ``invalidateQueries({ queryKey: … })`` is not a query of its own.
_WRITTEN = re.compile(r'\b(?:queryKey|list):\s*\[\s*"([a-z0-9-]+)"')
_MADE = re.compile(r"(?<!Queries\(\{ )\bqueryKey(?::| =)\s*\[?\s*(?:\.\.\.)?([A-Za-z]\w*)")
NO_NAME = {
    "IDENTITY_CONTEXT_QUERY_KEY",  # with the protected ones
    "list",  # usePagedQuery's own: its callers have the name
    "protectedQueryKey",  # a protected report: any failure hides it
    "readonly",  # a type, not a name: useSignIn's callers have the name
}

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
    "program-access",
    "scope-preview",
    "terminal-command",
    "tracking",
}
# When one of these fails, its part of the screen says so or is left out.
A_PART_OF_A_SCREEN = {
    "alt-check-all",
    "confirmed-problems",
    "document-hidden-links",
    "document-link-states",
    "document-on-page",
    "export-options",
    "scan-settings",
    "suggestion",
    "suggestion-status",
}
# It stays too, but is not loaded again by itself (INSPECTED_PAGE).
THE_INSPECTED_PAGE = {"page-inspection"}


def _queries() -> set[str]:
    """The name of every query in the interface."""
    files = [file.read_text(encoding="utf-8") for file in sorted(FRONTEND_SRC.rglob("*.ts*"))]
    names: set[str] = set()
    for text in files:
        names.update(_WRITTEN.findall(text))
        for maker in set(_MADE.findall(text)) - NO_NAME:
            key = re.compile(rf'(?:const|function) {maker}\b[^\[;]*\[\s*"([a-z0-9-]+)"')
            found = key.findall(text) or key.findall("\n".join(files))  # here, or imported
            assert found, f"this test cannot read the key that {maker} makes"
            names.update(found)
    return names


def test_every_query_of_a_report_is_kept_when_a_refresh_fails() -> None:
    rule = (FRONTEND_SRC / "hooks/reportRefresh.ts").read_text(encoding="utf-8")
    names = rule.partition("const REPORT_QUERIES = [")[2].partition("]")[0]
    kept = set(re.findall(r'"([a-z0-9-]+)"', names))
    used = _queries()
    # One written in place, one given to usePagedQuery, two from helpers and one variable.
    read = {"issues", "a11y-drill", "suggestion", "alt-check-all", "terminal-command"}
    assert read <= used, "this test no longer reads the names"
    assert kept <= used, "hooks/reportRefresh.ts names a query that is gone"
    assert used - kept - NOT_A_REPORT - A_PART_OF_A_SCREEN - THE_INSPECTED_PAGE == set(), (
        "If a report's screen is drawn from it, name it in hooks/reportRefresh.ts; if not, here."
    )
