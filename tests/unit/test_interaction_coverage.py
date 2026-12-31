"""Interaction selection, actual page coverage, and reached states stay distinct."""

import json
import sqlite3
from pathlib import Path

import pytest

from audit.db import repo
from audit.web.server import _methods_used, _scan_method_coverage, _scan_progress


@pytest.mark.parametrize(
    ("selected", "version", "pages", "states", "status", "expected_state", "result"),
    [
        (False, 1, 0, 0, "completed", "not_selected", "Not selected"),
        (
            True,
            0,
            0,
            0,
            "completed",
            "coverage_unknown",
            "Coverage not recorded for this older scan",
        ),
        (True, 1, 0, 0, "completed", "not_run", "Selected, but no page checks were recorded"),
        (True, 1, 0, 0, "running", "waiting", "Selected; waiting to run"),
        (
            True,
            1,
            2,
            0,
            "completed",
            "checked",
            "2 pages checked; 0 page states opened by clicking",
        ),
        (
            True,
            0,
            2,
            5,
            "completed",
            "checked",
            "2 pages checked; 5 page states opened by clicking",
        ),
        (
            True,
            1,
            1,
            1,
            "completed",
            "partial",
            "1 of 2 pages checked; 1 page state opened by clicking",
        ),
        (
            True,
            1,
            1,
            3,
            "running",
            "running",
            "1 page checked so far; 3 page states opened by clicking",
        ),
    ],
)
def test_interaction_coverage_does_not_infer_work_from_selection(
    selected: bool,
    version: int,
    pages: int,
    states: int,
    status: str,
    expected_state: str,
    result: str,
) -> None:
    methods = _methods_used(
        {
            "status": status,
            "page_count": 2,
            "config_json": json.dumps(
                {
                    "interaction_checks_enabled": selected,
                    "interaction_coverage_version": version,
                }
            ),
            "interaction_pages_probed": pages,
            "interaction_states_total": states,
        },
        {"rendered_pages": 2, "analyzed_images": 0, "discovered_images": 0},
    )
    method = next(item for item in methods if item["key"] == "interaction")
    assert method["state"] == expected_state
    assert method["result"] == result


def methods(coverage: dict[str, int], **scan: object) -> dict[str, object]:
    """Build one interaction method row from explicit, recorded counts."""

    row = {
        "status": "completed",
        "page_count": 2,
        "config_json": json.dumps(
            {
                "interaction_checks_enabled": True,
                "interaction_coverage_version": 2,
                "interaction_safety_version": 1,
            }
        ),
        "interaction_pages_probed": 2,
        "interaction_states_total": 3,
        **scan,
    }
    result = _methods_used(
        row,
        {"rendered_pages": 2, "analyzed_images": 0, "discovered_images": 0, **coverage},
    )
    return next(item for item in result if item["key"] == "interaction")


def test_report_states_operated_controls_not_only_discovered_ones() -> None:
    method = methods(
        {
            "interaction_controls": 52,
            "interaction_operated": 37,
            "interaction_blocked": 6,
            "interaction_limited_pages": 1,
        }
    )
    assert method["result"] == (
        "2 pages checked; 3 page states opened by clicking; 37 of 52 controls operated; "
        "6 controls skipped as unsafe; exploration limits reached on 1 page"
    )
    # Controls counted as found were not all operated; the limit says so.
    assert "may not use every control it finds" in method["caveat"]


def test_a_stuck_dialog_is_named_in_the_report_not_folded_into_limits() -> None:
    method = methods(
        {
            "interaction_controls": 12,
            "interaction_operated": 3,
            "interaction_dialogs_stuck": 1,
            "interaction_limited_pages": 1,
        }
    )
    assert "1 dialog would not close, stopping those pages early" in method["result"]
    assert "would not close" in method["caveat"] or "not close" in method["caveat"]


def test_a_page_swept_to_exhaustion_claims_no_limit_and_no_refusal() -> None:
    method = methods({"interaction_controls": 4, "interaction_operated": 4})
    assert (
        method["result"]
        == "2 pages checked; 3 page states opened by clicking; 4 of 4 controls operated"
    )


def test_a_scan_without_a_ledger_says_less_rather_than_claiming_zero() -> None:
    """An older report has no per-page rows; that is not "0 controls found"."""

    method = methods({})
    assert method["result"] == "2 pages checked; 3 page states opened by clicking"
    assert "controls" not in method["result"]


def test_interaction_ledger_is_scan_scoped_and_replaces_a_reprobed_page(
    tmp_db: sqlite3.Connection,
) -> None:
    scans = [
        int(
            tmp_db.execute(
                "INSERT INTO scans (seed_url, status, config_json) "
                "VALUES ('https://example.test/', 'completed', '{}')"
            ).lastrowid
        )
        for _ in range(2)
    ]
    page_id = repo.upsert_page(
        tmp_db,
        scan_id=scans[0],
        url_normalized="https://example.test/",
        status_code=200,
        title="Home",
        render_mode="js",
        html_hash=None,
    )
    ledger = {
        "controls_found": 9,
        "clicks_attempted": 5,
        "clicks_succeeded": 6,
        "controls_operated": 4,
        "states": 3,
        "blocked_controls": 2,
        "limits": ["clicks", "depth"],
        "dialogs_opened": 3,
        "dialogs_stuck": 1,
        "detail": 'Dialog "Filters" opened by "Refine" did not close (tried Escape).',
    }
    repo.record_interaction_run(tmp_db, scan_id=scans[0], page_id=page_id, **ledger)
    repo.record_interaction_run(
        tmp_db, scan_id=scans[0], page_id=page_id, **{**ledger, "controls_operated": 6}
    )
    with pytest.raises(ValueError, match="does not belong"):
        repo.record_interaction_run(tmp_db, scan_id=scans[1], page_id=page_id, **ledger)

    rows = tmp_db.execute(
        "SELECT clicks_succeeded, controls_operated, limits, dialogs_stuck, detail "
        "FROM scan_interaction_runs"
    ).fetchall()
    # Replays inflate the click count; the ratio the report shows must use
    # distinct controls, so both are stored and only one is the numerator.
    assert [tuple(row) for row in rows] == [
        (
            6,
            6,
            "clicks,depth",
            1,
            'Dialog "Filters" opened by "Refine" did not close (tried Escape).',
        ),
    ]
    assert _scan_method_coverage(tmp_db, scans[0])["interaction_dialogs_stuck"] == 1
    assert _scan_method_coverage(tmp_db, scans[0])["interaction_operated"] == 6
    assert _scan_method_coverage(tmp_db, scans[1])["interaction_operated"] == 0

    migration = Path(__file__).parents[2] / "src/audit/db/migrations/0026_interaction_runs"
    tmp_db.executescript(migration.with_suffix(".rollback.sql").read_text())
    tmp_db.executescript(migration.with_suffix(".sql").read_text())
    assert tmp_db.execute("SELECT COUNT(*) FROM scan_interaction_runs").fetchone()[0] == 0


def test_a_page_that_did_not_load_is_not_rendered(tmp_db: sqlite3.Connection) -> None:
    """A sign-in scan has only its browser, so it saves such a page as 'js' too."""
    config = json.dumps({"js_eager": True, "axe_enabled": True})
    scan_id = tmp_db.execute(
        "INSERT INTO scans (seed_url, status, page_count, config_json, axe_pages_scanned) "
        "VALUES ('https://example.test/', 'completed', 2, ?, 1)",
        (config,),
    ).lastrowid
    assert scan_id is not None
    for address, status in {"": 200, "too-slow": None}.items():
        repo.upsert_page(
            tmp_db,
            scan_id=scan_id,
            url_normalized=f"https://example.test/{address}",
            status_code=status,
            title=None,
            render_mode="js",
            html_hash=None,
        )
    scan = dict(
        tmp_db.execute(
            "SELECT status, page_count, config_json, axe_pages_scanned FROM scans WHERE id = ?",
            (scan_id,),
        ).fetchone()
    )
    methods = _methods_used(scan, _scan_method_coverage(tmp_db, scan_id))
    said = {method["key"]: method["result"] for method in methods}
    assert said["rendered"] == "1 of 2 pages rendered"
    # The check ran on every page there was to check.
    assert said["axe"] == "1 page checked"
    # The scan's own page, while it runs.
    assert _scan_progress(tmp_db, scan_id)["rendered_pages"] == 1


def _forms_row(counts: dict[str, int] | None = None, **scan: object) -> dict[str, object]:
    """The form error check's row of "What was checked" for one scan."""
    config = {"form_error_checks_enabled": scan.pop("selected", True)}
    version = scan.pop("version", 1)
    if version is not None:
        config["form_check_coverage_version"] = version
    row = {"status": "completed", "page_count": 2, "config_json": json.dumps(config), **scan}
    methods = _methods_used(
        row,
        {"rendered_pages": 2, "analyzed_images": 0, "discovered_images": 0},
        {"forms": counts or {}},
    )
    return next(item for item in methods if item["key"] == "forms")


def test_the_form_error_check_row_says_what_it_did_in_counts() -> None:
    """Pages checked, then forms pressed, not pressed and not judged (migration 0036)."""
    method = _forms_row({"pages": 2, "pressed": 3, "skipped": 1, "not_checked": 1})
    assert method["label"] == "Form error check"
    assert method["state"] == "checked"
    assert method["result"] == (
        "2 pages checked; 3 forms pressed; "
        "1 form not pressed, such as sign-in, payment or search forms; "
        "1 form tried to send itself, so Axcess could not judge it"
    )
    assert "a person confirms each result" in str(method["caveat"])


def test_the_form_error_check_row_off_unknown_and_empty() -> None:
    assert _forms_row(selected=False)["state"] == "not_selected"
    # A scan from before the counts were kept: its zero is not a count.
    assert _forms_row(version=None)["state"] == "coverage_unknown"
    # A scan that kept counts and checked no page says so.
    assert _forms_row()["state"] == "not_run"
    # One of two pages checked, every form skipped: still said in words.
    method = _forms_row({"pages": 1, "skipped": 2})
    assert method["state"] == "partial"
    assert method["result"] == (
        "1 of 2 pages checked; 0 forms pressed; "
        "2 forms not pressed, such as sign-in, payment or search forms"
    )


@pytest.mark.parametrize(
    ("config", "state", "result"),
    [
        # The defaults: text in images is read, the vision model is off.
        ({"ocr_enabled": True, "vlm_enabled": False}, "checked", "3 images analyzed"),
        ({"ocr_enabled": True, "vlm_enabled": True}, "checked", "3 images analyzed"),
        ({"ocr_enabled": False, "vlm_enabled": True}, "not_selected", "Not selected"),
        (
            {"ocr_enabled": True, "image_extraction_enabled": False},
            "not_selected",
            "Not selected",
        ),
        (
            {"ocr_enabled": True, "protected_work_spec": "encrypted"},
            "coverage_unknown",
            "This kind of scan does not record which images it read",
        ),
    ],
)
def test_the_image_check_is_reading_text_with_or_without_the_vision_model(
    config: dict[str, object], state: str, result: str
) -> None:
    methods = _methods_used(
        {"status": "completed", "page_count": 2, "config_json": json.dumps(config)},
        {"rendered_pages": 2, "analyzed_images": 3, "discovered_images": 3},
    )
    image = next(method for method in methods if method["key"] == "image")
    assert (image["state"], image["result"]) == (state, result)
