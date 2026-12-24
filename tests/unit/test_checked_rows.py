""" "What was checked" says whether the Focus check, the Motion and reading-order
check and the Document check ran, on how many pages or documents.

Until migration 0058 none of the three had a row: a check that failed on every
page looked like one that found nothing.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

import pytest

from audit.web.server import _methods_used, _scan_method_coverage

_COUNTED = {
    "focus_checks_enabled": True,
    "visual_checks_enabled": True,
    "vlm_enabled": True,
    "linked_files_enabled": True,
    "focus_visual_coverage_version": 1,
}
_BEFORE_THE_COUNTS = {k: v for k, v in _COUNTED.items() if not k.endswith("coverage_version")}
_NOT_RECORDED = ("coverage_unknown", "Coverage not recorded for this older scan")


def _row(
    key: str,
    config: dict[str, Any] = _COUNTED,
    *,
    status: str = "completed",
    coverage: dict[str, int] | None = None,
    **counts: int,
) -> tuple[str, str]:
    """One row's state and result, in a report with two saved pages."""
    scan = {"status": status, "page_count": 2, "config_json": json.dumps(config), **counts}
    pages = {"opened_pages": 2, "rendered_pages": 2, "analyzed_images": 0, "discovered_images": 0}
    rows = {row["key"]: row for row in _methods_used(scan, {**pages, **(coverage or {})})}
    return rows[key]["state"], rows[key]["result"]


@pytest.mark.parametrize(
    ("pages", "expected"),
    [
        (2, ("checked", "2 pages checked")),
        (1, ("partial", "1 of 2 pages checked")),
        (0, ("not_run", "Selected, but no completed checked work recorded")),
    ],
)
def test_a_page_the_focus_check_failed_on_is_not_counted(
    pages: int, expected: tuple[str, str]
) -> None:
    assert _row("focus", focus_pages_checked=pages) == expected


def test_a_focus_check_that_found_something_did_run() -> None:
    """It ran out of time on every page, after it had found hidden focus: the
    Issues table lists that, so the row must not say "Did not run"."""
    found = {"focus_found": 1}
    assert _row("focus", coverage=found) == ("partial", "0 of 2 pages checked")
    assert _row("focus", coverage=found, focus_pages_checked=2) == ("checked", "2 pages checked")


@pytest.mark.parametrize(
    ("motion", "reading_order", "expected"),
    [
        (2, 2, ("checked", "2 pages checked; reading order compared on 2 pages")),
        # The model failed on one page whose motion was checked.
        (2, 1, ("partial", "2 pages checked; reading order compared on 1 page")),
        (2, 0, ("partial", "2 pages checked; reading order compared on 0 pages")),
        (0, 2, ("partial", "0 pages checked for motion; reading order compared on 2 pages")),
        (0, 0, ("not_run", "Selected, but no completed checked work recorded")),
    ],
)
def test_the_motion_check_says_both_its_counts(
    motion: int, reading_order: int, expected: tuple[str, str]
) -> None:
    counts = {"motion_pages_checked": motion, "reading_order_pages_checked": reading_order}
    assert _row("visual", **counts) == expected


def test_the_motion_check_without_the_vision_model_ran_in_full() -> None:
    config = {**_COUNTED, "vlm_enabled": False}
    assert _row("visual", config, motion_pages_checked=2) == (
        "checked",
        "2 pages checked; reading order not compared, because the vision model was off",
    )


@pytest.mark.parametrize("key", ["focus", "visual"])
def test_a_report_from_before_the_counts_says_not_recorded(key: str) -> None:
    """Never 0, and never the count of the later pages alone: a scan begun
    before the counts and continued after them has some pages counted."""
    assert _row(key, _BEFORE_THE_COUNTS) == _NOT_RECORDED
    later = {"focus_pages_checked": 1, "motion_pages_checked": 1}
    assert _row(key, _BEFORE_THE_COUNTS, **later) == _NOT_RECORDED
    # The hosted sign-in service keeps no counts, whatever its settings say.
    hosted = {**_COUNTED, "protected_work_spec": {}}
    assert _row(key, hosted) == (
        "coverage_unknown",
        "This kind of scan does not record which pages it checked",
    )


@pytest.mark.parametrize("key", ["focus", "visual", "documents"])
def test_a_check_that_was_off_or_did_not_exist_was_not_selected(key: str) -> None:
    off = {name: False for name in _COUNTED if name.endswith("_enabled")}
    assert _row(key, off) == ("not_selected", "Not selected")
    assert _row(key, {}) == ("not_selected", "Not selected")


@pytest.mark.parametrize(
    ("coverage", "expected"),
    [
        ({}, ("checked", "No documents found to check")),
        (
            {"documents": 3, "documents_checked": 3},
            ("checked", "3 documents checked; no clear accessibility problems found"),
        ),
        (
            {"documents": 3, "documents_checked": 2, "documents_with_clear_problems": 1},
            ("partial", "2 of 3 documents checked; clear accessibility problems found in 1"),
        ),
        # The check ran, and could open none of them.
        ({"documents": 3}, ("partial", "0 of 3 documents checked")),
        # No page opened, so no links were read.
        ({"opened_pages": 0}, ("not_run", "Selected, but no completed checked work recorded")),
    ],
)
def test_the_document_check_counts_documents(
    coverage: dict[str, int], expected: tuple[str, str]
) -> None:
    assert _row("documents", coverage=coverage) == expected


def test_only_a_page_that_opened_was_looked_through_for_documents(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id = tmp_db.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES ('https://x.test/', 'failed', '')"
    ).lastrowid
    # The site said the page is missing, and the next one never answered.
    for path, status in (("missing", 404), ("silent", None)):
        tmp_db.execute(
            "INSERT INTO pages (scan_id, url_normalized, render_mode, status_code) "
            "VALUES (?, ?, 'js', ?)",
            (scan_id, f"https://x.test/{path}", status),
        )
    coverage = _scan_method_coverage(tmp_db, int(scan_id or 0))
    assert (coverage["pages"], coverage["opened_pages"]) == (2, 0)


def test_the_hosted_sign_in_service_never_runs_the_document_check() -> None:
    assert _row("documents", {**_COUNTED, "protected_work_spec": {}}) == (
        "not_selected",
        "Not selected",
    )


@pytest.mark.parametrize("key", ["focus", "visual"])
def test_a_scan_that_opened_some_pages_in_a_browser_ran_the_browser_checks(key: str) -> None:
    """It read its pages without a browser first, before the counts were kept."""
    static_first = {**_BEFORE_THE_COUNTS, "js_eager": False}
    assert _row(key, static_first) == _NOT_RECORDED
    assert _row(key, static_first, coverage={"rendered_pages": 0}) == (
        "not_selected",
        "Not selected",
    )


def test_a_running_scan_says_how_far_each_check_is() -> None:
    assert _row("focus", status="running", focus_pages_checked=1)[0] == "running"
    assert _row("focus", status="running") == ("waiting", "Selected; waiting to run")
    assert _row("visual", status="running", reading_order_pages_checked=1) == (
        "running",
        "0 pages checked for motion; reading order compared on 1 page",
    )
