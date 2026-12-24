"""A person's review of an occurrence: scoped to one page of one report.

Which problem a repeat belongs to, and a problem's title:
``test_repeat_groups.py``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from support.rich_scan import seed_rich_reviews, seed_rich_scan
from test_audit_report import _scan_with_real_findings  # tests/unit on sys.path

from audit import evaluation
from audit.db import repo
from audit.occurrence_reviews import (
    KEEP,
    MAX_NOTES_LENGTH,
    MAX_OCCURRENCES_PER_SAVE,
    Decision,
    ReviewError,
    ReviewScopeError,
    StatusTable,
    reviews_for_page,
    reviews_for_scan,
    save_review,
    set_status,
)
from audit.synthesizer.findings import synthesize_findings
from audit.web import issues

MIGRATIONS = Path(__file__).parents[2] / "src/audit/db/migrations"


def _finding(conn: sqlite3.Connection, scan_id: int, rule_id: str) -> tuple[int, int]:
    row = conn.execute(
        "SELECT id, page_id FROM page_a11y_findings WHERE scan_id = ? AND rule_id = ? "
        "ORDER BY id LIMIT 1",
        (scan_id, rule_id),
    ).fetchone()
    return int(row[0]), int(row[1])


def _count(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM occurrence_reviews").fetchone()[0])


def _run(conn: sqlite3.Connection, migration: str) -> None:
    conn.executescript((MIGRATIONS / f"{migration}.sql").read_text())


def test_saves_and_updates_one_review_per_occurrence(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    finding_id, page_id = _finding(tmp_db, scan_id, "color-contrast")
    common: dict[str, Any] = {
        "scan_id": scan_id,
        "page_id": page_id,
        "a11y_finding_ids": [finding_id],
        "page_image_ids": [],
    }

    first = save_review(
        tmp_db, decision="report", notes="  Muted grey text fails contrast.  ", **common
    )
    assert (first.decision, first.notes) == ("report", "Muted grey text fails contrast.")

    second = save_review(tmp_db, decision="repeat", notes="Same as the footer.", **common)
    assert (second.decision, second.notes) == ("repeat", "Same as the footer.")

    third = save_review(tmp_db, decision=None, notes="", **common)
    assert (third.decision, third.notes) == (None, "")
    assert _count(tmp_db) == 1  # updated in place, not added again

    by_finding, by_image = reviews_for_page(tmp_db, scan_id=scan_id, page_id=page_id)
    assert by_finding[finding_id]["decision"] is None
    assert by_image == {}


def test_page_evidence_carries_each_occurrences_review(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    finding_id, page_id = _finding(tmp_db, scan_id, "color-contrast")
    saved = save_review(
        tmp_db,
        scan_id=scan_id,
        page_id=page_id,
        a11y_finding_ids=[finding_id],
        page_image_ids=[],
        decision="report",
        notes="Checked.",
        title="Muted grey text",
    )

    evidence = evaluation.get_page_evidence(tmp_db, scan_id=scan_id, page_id=page_id)
    assert evidence is not None
    reviews = {f["id"]: f["review"] for f in evidence["a11y_findings"]}
    assert reviews[finding_id] == {
        "id": saved.id,
        "decision": "report",
        "notes": "Checked.",
        "title": "Muted grey text",
        "repeat_of": None,
        "updated_at": saved.updated_at,
    }
    assert all(review is None for fid, review in reviews.items() if fid != finding_id)


def test_page_evidence_survives_an_unreadable_review_table(tmp_db: sqlite3.Connection) -> None:
    """Reviews are extra: an out-of-date table must not take the inspector down.

    A database with 0032 applied but not 0033 has ``confirmed`` where the
    code reads ``decision``. The page's evidence still loads, with no reviews.
    """
    scan_id = seed_rich_scan(tmp_db)
    _, page_id = _finding(tmp_db, scan_id, "color-contrast")
    rollback = (MIGRATIONS / "0033_review_decision.rollback.sql").read_text()
    tmp_db.executescript(rollback)

    evidence = evaluation.get_page_evidence(tmp_db, scan_id=scan_id, page_id=page_id)
    assert evidence is not None
    assert evidence["a11y_findings"]
    assert all(f["review"] is None for f in evidence["a11y_findings"])

    tmp_db.execute("DROP TABLE occurrence_reviews")
    evidence = evaluation.get_page_evidence(tmp_db, scan_id=scan_id, page_id=page_id)
    assert evidence is not None and evidence["a11y_findings"]


def test_0033_turns_confirmed_into_a_decision(tmp_db: sqlite3.Connection) -> None:
    """Reviews saved under 0032 keep their notes; confirmed becomes "report"."""
    scan_id = seed_rich_scan(tmp_db)
    rows = tmp_db.execute(
        "SELECT id, page_id FROM page_a11y_findings WHERE scan_id = ? ORDER BY id LIMIT 2",
        (scan_id,),
    ).fetchall()
    tmp_db.executescript((MIGRATIONS / "0033_review_decision.rollback.sql").read_text())
    for (finding_id, page_id), confirmed in zip(rows, (1, 0), strict=True):
        tmp_db.execute(
            "INSERT INTO occurrence_reviews (scan_id, page_id, a11y_finding_id, confirmed, notes) "
            "VALUES (?, ?, ?, ?, ?)",
            (scan_id, page_id, finding_id, confirmed, f"note {confirmed}"),
        )

    tmp_db.executescript((MIGRATIONS / "0033_review_decision.sql").read_text())

    converted = tmp_db.execute(
        "SELECT a11y_finding_id, decision, notes FROM occurrence_reviews ORDER BY id"
    ).fetchall()
    assert [tuple(row) for row in converted] == [
        (rows[0][0], "report", "note 1"),
        (rows[1][0], None, "note 0"),
    ]
    assert tmp_db.execute("PRAGMA foreign_key_check(occurrence_reviews)").fetchall() == []
    # The same keys still hold after the rebuild: one review per occurrence.
    with pytest.raises(sqlite3.IntegrityError):
        tmp_db.execute(
            "INSERT INTO occurrence_reviews (scan_id, page_id, a11y_finding_id) VALUES (?, ?, ?)",
            (scan_id, rows[0][1], rows[0][0]),
        )


def test_reviews_image_occurrences(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan_with_real_findings(tmp_db)
    row = tmp_db.execute(
        "SELECT pi.id, pi.page_id FROM page_images pi JOIN pages p ON p.id = pi.page_id "
        "WHERE p.scan_id = ? ORDER BY pi.id LIMIT 1",
        (scan_id,),
    ).fetchone()
    image_id, page_id = int(row[0]), int(row[1])

    save_review(
        tmp_db,
        scan_id=scan_id,
        page_id=page_id,
        a11y_finding_ids=[],
        page_image_ids=[image_id],
        decision="repeat",
        notes="Same banner as the home page.",
    )

    evidence = evaluation.get_page_evidence(tmp_db, scan_id=scan_id, page_id=page_id)
    assert evidence is not None
    images = [i for i in evidence["image_occurrences"] if i["occurrence_id"] == image_id]
    assert images and images[0]["review"]["decision"] == "repeat"


def test_never_writes_outside_this_page_of_this_report(tmp_db: sqlite3.Connection) -> None:
    scan_a = seed_rich_scan(tmp_db)
    scan_b = seed_rich_scan(tmp_db)
    finding_a, page_a = _finding(tmp_db, scan_a, "color-contrast")
    finding_b, page_b = _finding(tmp_db, scan_b, "color-contrast")
    other_page = tmp_db.execute(
        "SELECT id FROM pages WHERE scan_id = ? AND id != ? LIMIT 1", (scan_a, page_a)
    ).fetchone()[0]

    cases: list[dict[str, Any]] = [
        # Scan B's finding named under scan A.
        {"scan_id": scan_a, "page_id": page_a, "a11y_finding_ids": [finding_a, finding_b]},
        # Scan B's page under scan A.
        {"scan_id": scan_a, "page_id": page_b, "a11y_finding_ids": [finding_b]},
        # The right report, the wrong page.
        {"scan_id": scan_a, "page_id": other_page, "a11y_finding_ids": [finding_a]},
    ]
    for case in cases:
        with pytest.raises(ReviewScopeError):
            save_review(tmp_db, page_image_ids=[], decision="report", notes="x", **case)
    # All or nothing: the in-scope occurrence of the first case was not saved.
    assert _count(tmp_db) == 0


def test_notes_and_requests_are_bounded_and_redacted(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    finding_id, page_id = _finding(tmp_db, scan_id, "color-contrast")
    common: dict[str, Any] = {
        "scan_id": scan_id,
        "page_id": page_id,
        "a11y_finding_ids": [finding_id],
        "page_image_ids": [],
    }

    with pytest.raises(ReviewError):
        save_review(tmp_db, decision="report", notes="x" * (MAX_NOTES_LENGTH + 1), **common)
    with pytest.raises(ReviewError):
        save_review(tmp_db, decision="maybe", notes="", **common)  # type: ignore[arg-type]
    with pytest.raises(ReviewError):
        save_review(
            tmp_db,
            scan_id=scan_id,
            page_id=page_id,
            a11y_finding_ids=list(range(1, MAX_OCCURRENCES_PER_SAVE + 2)),
            page_image_ids=[],
            decision="report",
            notes="",
        )
    with pytest.raises(ReviewError):
        save_review(
            tmp_db,
            scan_id=scan_id,
            page_id=page_id,
            a11y_finding_ids=[],
            page_image_ids=[],
            decision="report",
            notes="",
        )

    saved = save_review(
        tmp_db,
        decision="report",
        notes="Signed in with Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789",
        **common,
    )
    assert "abcdefghijklmnopqrstuvwxyz0123456789" not in saved.notes
    stored = tmp_db.execute("SELECT notes FROM occurrence_reviews").fetchone()[0]
    assert stored == saved.notes


def test_reports_reviews_and_counts_stay_in_their_own_report(tmp_db: sqlite3.Connection) -> None:
    """What the Export panel counts, and what its files list, for one report only."""
    scan_id = seed_rich_scan(tmp_db)
    other = seed_rich_scan(tmp_db)
    seed_rich_reviews(tmp_db, scan_id)

    reviews = reviews_for_scan(tmp_db, scan_id)
    assert sorted(str(r.decision) for r in reviews.findings.values()) == [
        "not_a_problem",
        "repeat",
        "report",
        "report",
        "report",
    ]
    assert [r.decision for r in reviews.images.values()] == ["report"]
    finding_id, _page = _finding(tmp_db, scan_id, "color-contrast")
    assert reviews.findings[finding_id].notes == "Muted grey text on white fails contrast."

    # Six are checked. "Not a problem" is one of them, and has no count here:
    # the files do not mention it, so neither does the panel.
    rows = issues.list_issues(tmp_db, scan_id)
    total = sum(row.occurrence_count for row in rows)
    assert issues.review_counts(tmp_db, scan_id, rows) == {
        "to_report": 4,
        "repeats": 1,
        "not_checked": total - 6,
    }
    assert not reviews_for_scan(tmp_db, other).findings
    other_rows = issues.list_issues(tmp_db, other)
    assert issues.review_counts(tmp_db, other, other_rows)["not_checked"] == total

    # A decision taken back is not checked again.
    tmp_db.execute("UPDATE occurrence_reviews SET decision = NULL")
    assert issues.review_counts(tmp_db, scan_id, rows)["not_checked"] == total
    # A database from before reviews were kept has none, and still answers.
    tmp_db.execute("DROP TABLE occurrence_reviews")
    assert issues.review_counts(tmp_db, scan_id, rows)["to_report"] == 0


def test_deleting_a_report_deletes_its_reviews(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    finding_id, page_id = _finding(tmp_db, scan_id, "color-contrast")
    save_review(
        tmp_db,
        scan_id=scan_id,
        page_id=page_id,
        a11y_finding_ids=[finding_id],
        page_image_ids=[],
        decision="report",
        notes="",
    )
    # As the delete route does: this column has no ON DELETE action.
    tmp_db.execute(
        "UPDATE images SET first_seen_scan_id = NULL WHERE first_seen_scan_id = ?", (scan_id,)
    )
    tmp_db.execute("DELETE FROM scans WHERE id = ?", (scan_id,))
    assert _count(tmp_db) == 0


def _pages(conn: sqlite3.Connection, scan_id: int, issue_key: str) -> dict[int, tuple[int, int]]:
    """``page_id -> (checked_count, occurrence_count)`` in the issue's pages table."""
    detail = issues.get_issue_detail(conn, scan_id, issue_key)
    assert detail is not None
    return {p.page_id: (p.checked_count, p.occurrence_count) for p in detail.pages}


def test_pages_table_counts_what_a_person_checked(tmp_db: sqlite3.Connection) -> None:
    """Each answer counts as checked; not checked yet does not."""
    scan_id = seed_rich_scan(tmp_db)
    rows = tmp_db.execute(
        "SELECT id, page_id FROM page_a11y_findings WHERE scan_id = ? AND rule_id = 'link-name' "
        "ORDER BY id LIMIT 4",
        (scan_id,),
    ).fetchall()
    page_id = int(rows[0][1])
    before = _pages(tmp_db, scan_id, "axe:link-name")[page_id]
    assert before[0] == 0
    answers = ("report", "repeat", "not_a_problem", None)
    for (finding_id, _), decision in zip(rows, answers, strict=True):
        save_review(
            tmp_db,
            scan_id=scan_id,
            page_id=page_id,
            a11y_finding_ids=[int(finding_id)],
            page_image_ids=[],
            decision=decision,  # type: ignore[arg-type]
            notes="",
        )
    assert _pages(tmp_db, scan_id, "axe:link-name")[page_id] == (3, before[1])


def test_pages_table_counts_checked_images(tmp_db: sqlite3.Connection) -> None:
    scan_id = _scan_with_real_findings(tmp_db)
    row = tmp_db.execute(
        "SELECT pi.id, pi.page_id FROM page_images pi JOIN pages p ON p.id = pi.page_id "
        "JOIN findings f ON f.image_id = pi.image_id AND f.scan_id = p.scan_id "
        "WHERE p.scan_id = ? ORDER BY pi.id LIMIT 1",
        (scan_id,),
    ).fetchone()
    image_id, page_id = int(row[0]), int(row[1])
    (issue_key,) = [
        r.issue_key
        for r in issues.list_issues(tmp_db, scan_id)
        if r.pipeline == "image" and page_id in _pages(tmp_db, scan_id, r.issue_key)
    ][:1]
    save_review(
        tmp_db,
        scan_id=scan_id,
        page_id=page_id,
        a11y_finding_ids=[],
        page_image_ids=[image_id],
        decision="report",
        notes="",
    )
    assert _pages(tmp_db, scan_id, issue_key)[page_id][0] == 1


def test_pages_table_loads_when_reviews_cannot_be_read(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    tmp_db.execute("DROP TABLE occurrence_reviews")
    pages = _pages(tmp_db, scan_id, "axe:link-name")
    assert pages and all(checked == 0 for checked, _ in pages.values())


def test_a_decision_alone_keeps_each_occurrences_notes(tmp_db: sqlite3.Connection) -> None:
    """``notes=None`` sets the decision only, as putting an answer back saves it."""
    scan_id = seed_rich_scan(tmp_db)
    rows = tmp_db.execute(
        "SELECT id, page_id FROM page_a11y_findings WHERE scan_id = ? AND rule_id = 'link-name' "
        "ORDER BY id LIMIT 2",
        (scan_id,),
    ).fetchall()
    page_id = int(rows[0][1])
    with_notes, without = int(rows[0][0]), int(rows[1][0])
    save_review(
        tmp_db,
        scan_id=scan_id,
        page_id=page_id,
        a11y_finding_ids=[with_notes],
        page_image_ids=[],
        decision=None,
        notes="Seen, not decided yet.",
    )

    saved = save_review(
        tmp_db,
        scan_id=scan_id,
        page_id=page_id,
        a11y_finding_ids=[with_notes, without],
        page_image_ids=[],
        decision="repeat",
        notes=None,
    )

    stored = dict(
        tmp_db.execute(
            "SELECT a11y_finding_id, notes FROM occurrence_reviews WHERE decision = 'repeat'"
        ).fetchall()
    )
    assert stored == {with_notes: "Seen, not decided yet.", without: ""}
    assert saved.decision == "repeat"


# --- "Not a problem": an answer and a status, kept as one fact -----------------
#
# A person can say it in the page inspector (an answer) or in a list (the
# occurrence's status). The developer's rule, 2026-12-23: bring nothing marked
# "not a problem" into a report. The Excel files read answers and the other
# exports read statuses, so one without the other would break it.

_FINDINGS: StatusTable = "page_a11y_findings"
_IMAGES: StatusTable = "findings"


def _status(conn: sqlite3.Connection, table: StatusTable, finding_id: int) -> str:
    row = conn.execute(f"SELECT status FROM {table} WHERE id = ?", (finding_id,)).fetchone()  # noqa: S608
    return str(row[0])


def _links(conn: sqlite3.Connection, scan_id: int, count: int) -> tuple[int, list[int]]:
    """The first ``count`` "Links must have discernible text" results, on one page."""
    rows = conn.execute(
        "SELECT page_id, id FROM page_a11y_findings WHERE scan_id = ? AND rule_id = 'link-name' "
        "ORDER BY id LIMIT ?",
        (scan_id, count),
    ).fetchall()
    assert len({row[0] for row in rows}) == 1
    return int(rows[0][0]), [int(row[1]) for row in rows]


def _answer(
    conn: sqlite3.Connection,
    scan_id: int,
    page_id: int,
    *,
    findings: list[int] | None = None,
    images: list[int] | None = None,
    decision: Decision | None,
    notes: str | None = None,
) -> None:
    save_review(
        conn,
        scan_id=scan_id,
        page_id=page_id,
        a11y_finding_ids=findings or [],
        page_image_ids=images or [],
        decision=decision,
        notes=notes,
    )


def _banner(conn: sqlite3.Connection, scan_id: int) -> tuple[int, list[tuple[int, int]]]:
    """The rich scan's banner, on two pages: its one result, and (page, placement) of each."""
    finding_id, image_id = conn.execute(
        "SELECT f.id, f.image_id FROM findings f JOIN images i ON i.id = f.image_id "
        "WHERE f.scan_id = ? AND i.src_url_canonical LIKE '%/banner.png'",
        (scan_id,),
    ).fetchone()
    places = conn.execute(
        "SELECT pi.page_id, pi.id FROM page_images pi JOIN pages p ON p.id = pi.page_id "
        "WHERE p.scan_id = ? AND pi.image_id = ? ORDER BY pi.id",
        (scan_id, image_id),
    ).fetchall()
    assert len({row[0] for row in places}) == 2
    return int(finding_id), [(int(row[0]), int(row[1])) for row in places]


def _answers(conn: sqlite3.Connection, scan_id: int) -> dict[tuple[str, int], str | None]:
    """Every answer of one report, by the occurrence it is about."""
    reviews = reviews_for_scan(conn, scan_id)
    return {("finding", key): review.decision for key, review in reviews.findings.items()} | {
        ("image", key): review.decision for key, review in reviews.images.items()
    }


@pytest.mark.parametrize("other", ["report", "repeat", None])
def test_answering_no_sets_the_status_until_the_answer_changes(
    tmp_db: sqlite3.Connection, other: Decision | None
) -> None:
    scan_id = seed_rich_scan(tmp_db)
    page_id, [finding_id, neighbour] = _links(tmp_db, scan_id, 2)
    set_status(
        tmp_db,
        table=_FINDINGS,
        finding_ids=[finding_id],
        status="in_progress",
        rationale="Ticket opened.",
    )

    _answer(tmp_db, scan_id, page_id, findings=[finding_id], decision="not_a_problem")
    assert _status(tmp_db, _FINDINGS, finding_id) == "false_positive"
    # The same answer again is not a second decision.
    _answer(tmp_db, scan_id, page_id, findings=[finding_id], decision="not_a_problem")

    # Another answer brings back the status it had, not "New".
    _answer(tmp_db, scan_id, page_id, findings=[finding_id], decision=other)
    assert _status(tmp_db, _FINDINGS, finding_id) == "in_progress"
    assert _status(tmp_db, _FINDINGS, neighbour) == "new"
    history = tmp_db.execute(
        "SELECT from_status, to_status, actor, note FROM a11y_finding_history "
        "WHERE finding_id = ? ORDER BY id",
        (finding_id,),
    ).fetchall()
    assert [tuple(row) for row in history] == [
        ("new", "in_progress", "user", "Ticket opened."),
        (
            "in_progress",
            "false_positive",
            "user",
            "Answered “No, not a problem” in the page inspector.",
        ),
        ("false_positive", "in_progress", "user", "The answer in the page inspector changed."),
    ]


@pytest.mark.parametrize("status", ["new", "reviewing", "in_progress", "remediated"])
def test_the_other_answers_leave_the_status_alone(tmp_db: sqlite3.Connection, status: str) -> None:
    """A confirmed problem can be fixed, or in progress: the two say different things."""
    scan_id = seed_rich_scan(tmp_db)
    page_id, [finding_id] = _links(tmp_db, scan_id, 1)
    tmp_db.execute("UPDATE page_a11y_findings SET status = ? WHERE id = ?", (status, finding_id))
    for decision in ("report", "repeat", None):
        _answer(tmp_db, scan_id, page_id, findings=[finding_id], decision=decision)  # type: ignore[arg-type]
        assert _status(tmp_db, _FINDINGS, finding_id) == status
    assert tmp_db.execute("SELECT COUNT(*) FROM a11y_finding_history").fetchone()[0] == 0


def test_notes_alone_keep_each_occurrences_answer(tmp_db: sqlite3.Connection) -> None:
    """The inspector saves notes as a person types, so they must not touch an answer.

    One given a moment before, or in a list in another window, would be taken
    back, and its status with it.
    """
    scan_id = seed_rich_scan(tmp_db)
    page_id, [rejected, confirmed, new] = _links(tmp_db, scan_id, 3)
    _answer(tmp_db, scan_id, page_id, findings=[rejected], decision="not_a_problem")
    _answer(tmp_db, scan_id, page_id, findings=[confirmed], decision="report", notes="Old.")

    saved = save_review(
        tmp_db,
        scan_id=scan_id,
        page_id=page_id,
        a11y_finding_ids=[new, confirmed, rejected],
        page_image_ids=[],
        decision=KEEP,
        notes=" The link has no name. ",
    )
    assert (saved.decision, saved.notes) == ("not_a_problem", "The link has no name.")
    reviews = reviews_for_scan(tmp_db, scan_id).findings
    assert {key: (review.decision, review.notes) for key, review in reviews.items()} == {
        rejected: ("not_a_problem", "The link has no name."),
        confirmed: ("report", "The link has no name."),
        new: (None, "The link has no name."),
    }
    assert [_status(tmp_db, _FINDINGS, key) for key in (rejected, confirmed, new)] == [
        "false_positive",
        "new",
        "new",
    ]
    with pytest.raises(ReviewError, match="Give an answer, a title or issue notes"):
        save_review(
            tmp_db,
            scan_id=scan_id,
            page_id=page_id,
            a11y_finding_ids=[new],
            page_image_ids=[],
            decision=KEEP,
            notes=None,
        )


def test_a_status_with_no_history_goes_back_to_new(tmp_db: sqlite3.Connection) -> None:
    """The rich scan's "Not a problem" was never set by anyone, so nothing says what it was."""
    scan_id = seed_rich_scan(tmp_db)
    (finding_id, page_id) = tmp_db.execute(
        "SELECT id, page_id FROM page_a11y_findings WHERE scan_id = ? "
        "AND target_selector = 'label.hint'",
        (scan_id,),
    ).fetchone()
    assert _status(tmp_db, _FINDINGS, finding_id) == "false_positive"
    _answer(tmp_db, scan_id, page_id, findings=[finding_id], decision="report")
    assert _status(tmp_db, _FINDINGS, finding_id) == "new"


def test_an_image_is_not_a_problem_once_every_place_it_is_in_is_not(
    tmp_db: sqlite3.Connection,
) -> None:
    """It has one status for all its pages, and "no" on one says nothing about the others."""
    scan_id = seed_rich_scan(tmp_db)
    finding_id, [(home, first), (about, second)] = _banner(tmp_db, scan_id)

    _answer(tmp_db, scan_id, home, images=[first], decision="not_a_problem")
    assert _status(tmp_db, _IMAGES, finding_id) == "new"
    _answer(tmp_db, scan_id, about, images=[second], decision="not_a_problem")
    assert _status(tmp_db, _IMAGES, finding_id) == "false_positive"
    # One place answered another way, and it is open again.
    _answer(tmp_db, scan_id, about, images=[second], decision="report")
    assert _status(tmp_db, _IMAGES, finding_id) == "new"
    assert _answers(tmp_db, scan_id) == {
        ("image", first): "not_a_problem",
        ("image", second): "report",
    }


def test_the_status_in_a_list_is_the_answer_in_the_inspector(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    page_id, [confirmed, unchecked, repeat] = _links(tmp_db, scan_id, 3)
    _answer(tmp_db, scan_id, page_id, findings=[confirmed], decision="report", notes="No name.")
    _answer(tmp_db, scan_id, page_id, findings=[repeat], decision="repeat")

    changed = set_status(
        tmp_db,
        table=_FINDINGS,
        finding_ids=[confirmed, unchecked],
        status="false_positive",
        rationale="They have names.",
    )
    assert changed == 2
    assert _answers(tmp_db, scan_id) == {
        ("finding", confirmed): "not_a_problem",
        ("finding", unchecked): "not_a_problem",
        ("finding", repeat): "repeat",
    }
    # What the person wrote is kept, for if they change their mind.
    assert reviews_for_scan(tmp_db, scan_id).findings[confirmed].notes == "No name."

    # Another status takes back that answer, and no other one.
    set_status(
        tmp_db,
        table=_FINDINGS,
        finding_ids=[confirmed, unchecked, repeat],
        status="reviewing",
        rationale=None,
    )
    assert _answers(tmp_db, scan_id) == {
        ("finding", confirmed): None,
        ("finding", unchecked): None,
        ("finding", repeat): "repeat",
    }
    assert reviews_for_scan(tmp_db, scan_id).findings[confirmed].notes == "No name."


def test_an_images_status_answers_for_each_place_it_is_in(tmp_db: sqlite3.Connection) -> None:
    """In its own report: another report can hold the same image."""
    scan_id = seed_rich_scan(tmp_db)
    other = seed_rich_scan(tmp_db)
    finding_id, places = _banner(tmp_db, scan_id)
    _finding_there, places_there = _banner(tmp_db, other)
    _answer(tmp_db, other, places_there[0][0], images=[places_there[0][1]], decision="report")

    set_status(
        tmp_db,
        table=_IMAGES,
        finding_ids=[finding_id],
        status="false_positive",
        rationale="Decorative.",
    )
    assert _answers(tmp_db, scan_id) == {("image", place): "not_a_problem" for _, place in places}
    assert _answers(tmp_db, other) == {("image", places_there[0][1]): "report"}

    set_status(tmp_db, table=_IMAGES, finding_ids=[finding_id], status="new", rationale=None)
    assert _answers(tmp_db, scan_id) == {("image", place): None for _, place in places}
    assert _answers(tmp_db, other) == {("image", places_there[0][1]): "report"}


@pytest.mark.parametrize("status", ["new", "reviewing", "in_progress"])
def test_a_status_leaves_a_no_that_is_only_about_one_of_its_places(
    tmp_db: sqlite3.Connection, status: str
) -> None:
    """The image was not "Not a problem", so no other status takes that back."""
    scan_id = seed_rich_scan(tmp_db)
    finding_id, [(home, first), _elsewhere] = _banner(tmp_db, scan_id)
    _answer(tmp_db, scan_id, home, images=[first], decision="not_a_problem")

    set_status(
        tmp_db, table=_IMAGES, finding_ids=[finding_id], status=status, rationale="Ticket opened."
    )
    assert _status(tmp_db, _IMAGES, finding_id) == status
    assert _answers(tmp_db, scan_id) == {("image", first): "not_a_problem"}


@pytest.mark.parametrize("said", ["for each place", "for the image"])
def test_a_continued_scan_can_find_a_reviewed_image_in_another_place(
    tmp_db: sqlite3.Connection, said: str
) -> None:
    """A stopped scan is reviewed, then continued.

    Answers for each place say nothing about the new one, so the image is
    open again, with the status it had. A person who said it of the image
    itself said it of the new place too.
    """
    scan_id = seed_rich_scan(tmp_db)
    finding_id, places = _banner(tmp_db, scan_id)
    set_status(tmp_db, table=_IMAGES, finding_ids=[finding_id], status="reviewing", rationale=None)
    if said == "for the image":
        set_status(
            tmp_db,
            table=_IMAGES,
            finding_ids=[finding_id],
            status="false_positive",
            rationale="Decorative.",
        )
    for page_id, place in places:
        _answer(tmp_db, scan_id, page_id, images=[place], decision="not_a_problem")
    synthesize_findings(tmp_db, scan_id=scan_id)  # Nothing new: nothing changes.
    assert _status(tmp_db, _IMAGES, finding_id) == "false_positive"

    [image_id] = tmp_db.execute(
        "SELECT image_id FROM findings WHERE id = ?", (finding_id,)
    ).fetchone()
    repo.upsert_page_image(
        tmp_db,
        page_id=places[0][0],
        image_id=int(image_id),
        alt_text=None,
        role=None,
        context_snippet=None,
        position=99,
    )
    [new] = tmp_db.execute("SELECT MAX(id) FROM page_images").fetchone()
    synthesize_findings(tmp_db, scan_id=scan_id)

    old = {("image", place): "not_a_problem" for _, place in places}
    if said == "for the image":
        assert _status(tmp_db, _IMAGES, finding_id) == "false_positive"
        assert _answers(tmp_db, scan_id) == {**old, ("image", new): "not_a_problem"}
        return
    assert _status(tmp_db, _IMAGES, finding_id) == "reviewing"
    assert _answers(tmp_db, scan_id) == old
    [note] = tmp_db.execute(
        "SELECT note FROM finding_history WHERE finding_id = ? ORDER BY id DESC LIMIT 1",
        (finding_id,),
    ).fetchone()
    assert note == "The scan found this image in another place."


def test_a_status_no_one_may_set_changes_no_answer(tmp_db: sqlite3.Connection) -> None:
    """All or nothing: the reason is missing, so neither is saved."""
    scan_id = seed_rich_scan(tmp_db)
    page_id, [finding_id] = _links(tmp_db, scan_id, 1)
    _answer(tmp_db, scan_id, page_id, findings=[finding_id], decision="report")
    with pytest.raises(ValueError, match="Give a reason"):
        set_status(
            tmp_db,
            table=_FINDINGS,
            finding_ids=[finding_id],
            status="false_positive",
            rationale=None,
        )
    assert _status(tmp_db, _FINDINGS, finding_id) == "new"
    assert _answers(tmp_db, scan_id) == {("finding", finding_id): "report"}


def _protect(conn: sqlite3.Connection, scan_id: int) -> None:
    """Mark a report protected. The real table demands vault metadata; only the id is read here."""
    conn.execute("ALTER TABLE protected_scans RENAME TO saved_protected_scans")
    conn.execute("CREATE TABLE protected_scans (scan_id INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO protected_scans VALUES (?)", (scan_id,))


def test_a_protected_reports_status_leaves_no_review(tmp_db: sqlite3.Connection) -> None:
    """They keep no reviews: this one's status is saved, and that is all."""
    public, protected = seed_rich_scan(tmp_db), seed_rich_scan(tmp_db)
    _protect(tmp_db, protected)
    ids = [_links(tmp_db, scan_id, 1)[1][0] for scan_id in (public, protected)]
    images = [_banner(tmp_db, scan_id)[0] for scan_id in (public, protected)]
    for table, finding_ids in ((_FINDINGS, ids), (_IMAGES, images)):
        assert (
            set_status(
                tmp_db,
                table=table,
                finding_ids=finding_ids,
                status="false_positive",
                rationale="Looked at both.",
            )
            == 2
        )
    assert len(_answers(tmp_db, public)) == 3  # the link, and the banner's two places
    assert _answers(tmp_db, protected) == {}


@pytest.mark.parametrize("state", ["missing", "before 0053"])
def test_a_status_is_saved_when_reviews_cannot_be(tmp_db: sqlite3.Connection, state: str) -> None:
    """Reviews are extra to a status, on a database whose migrations have not all run."""
    scan_id = seed_rich_scan(tmp_db)
    page_id, [finding_id] = _links(tmp_db, scan_id, 1)
    _answer(tmp_db, scan_id, page_id, findings=[finding_id], decision="report")
    if state == "missing":
        tmp_db.execute("DROP TABLE occurrence_reviews")
    else:
        _run(tmp_db, "0056_repeat_groups.rollback")
        _run(tmp_db, "0053_not_a_problem.rollback")

    changed = set_status(
        tmp_db,
        table=_FINDINGS,
        finding_ids=[finding_id],
        status="false_positive",
        rationale="It has a name.",
    )
    assert changed == 1
    assert _status(tmp_db, _FINDINGS, finding_id) == "false_positive"


def test_a_status_is_the_answer_before_0056_too(tmp_db: sqlite3.Connection) -> None:
    """``make run`` applies no migration. A confirmed problem that a list called "Not a
    problem" before then kept its "Yes", so the Excel files had it (2026-12-24)."""
    scan_id = seed_rich_scan(tmp_db)
    page_id, [confirmed, unanswered] = _links(tmp_db, scan_id, 2)
    _answer(tmp_db, scan_id, page_id, findings=[confirmed], decision="report", notes="No name.")
    banner, places = _banner(tmp_db, scan_id)
    _run(tmp_db, "0056_repeat_groups.rollback")

    def mark(table: StatusTable, finding_ids: list[int], status: str) -> None:
        set_status(
            tmp_db, table=table, finding_ids=finding_ids, status=status, rationale="Looked again."
        )

    mark(_FINDINGS, [confirmed, unanswered], "false_positive")
    mark(_IMAGES, [banner], "false_positive")
    answers = _answers(tmp_db, scan_id)
    assert len(answers) == 4
    assert set(answers.values()) == {"not_a_problem"}
    mark(_FINDINGS, [confirmed], "new")
    _run(tmp_db, "0056_repeat_groups")

    assert _answers(tmp_db, scan_id) == {
        ("finding", confirmed): None,
        ("finding", unanswered): "not_a_problem",
        **{("image", place): "not_a_problem" for _, place in places},
    }
    assert reviews_for_scan(tmp_db, scan_id).findings[confirmed].notes == "No name."


def test_0053_answers_what_a_list_already_said(tmp_db: sqlite3.Connection) -> None:
    """Occurrences marked "Not a problem" before the inspector could say it."""
    scan_id, protected = seed_rich_scan(tmp_db), seed_rich_scan(tmp_db)
    _run(tmp_db, "0056_repeat_groups.rollback")
    _run(tmp_db, "0053_not_a_problem.rollback")
    _protect(tmp_db, protected)
    page_id, [rejected, confirmed, repeat] = _links(tmp_db, scan_id, 3)
    for finding_id, decision, notes in (
        (rejected, "report", "Confirmed first, then marked in a list."),
        (confirmed, "report", "No name."),
        (repeat, "repeat", ""),
    ):
        tmp_db.execute(
            "INSERT INTO occurrence_reviews (scan_id, page_id, a11y_finding_id, decision, notes) "
            "VALUES (?, ?, ?, ?, ?)",
            (scan_id, page_id, finding_id, decision, notes),
        )
    banner, places = _banner(tmp_db, scan_id)
    tmp_db.execute(
        "UPDATE page_a11y_findings SET status = 'false_positive' WHERE id = ?", (rejected,)
    )
    tmp_db.execute("UPDATE findings SET status = 'false_positive' WHERE id = ?", (banner,))
    tmp_db.execute("UPDATE findings SET status = 'false_positive' WHERE scan_id = ?", (protected,))
    ids_before = [row[0] for row in tmp_db.execute("SELECT id FROM occurrence_reviews ORDER BY id")]

    _run(tmp_db, "0053_not_a_problem")
    _run(tmp_db, "0056_repeat_groups")  # The code reads the columns it adds.

    hint = tmp_db.execute(
        "SELECT id FROM page_a11y_findings WHERE scan_id = ? AND target_selector = 'label.hint'",
        (scan_id,),
    ).fetchone()[0]
    assert _answers(tmp_db, scan_id) == {
        ("finding", rejected): "not_a_problem",
        ("finding", confirmed): "report",
        ("finding", repeat): "repeat",
        ("finding", hint): "not_a_problem",  # the seed's own, never reviewed
        **{("image", place): "not_a_problem" for _, place in places},
    }
    assert _answers(tmp_db, protected) == {}
    # Every review that was there is kept: its row, and what the person wrote.
    kept = tmp_db.execute("SELECT id FROM occurrence_reviews ORDER BY id LIMIT 3").fetchall()
    assert [row[0] for row in kept] == ids_before
    notes = reviews_for_scan(tmp_db, scan_id).findings
    assert notes[rejected].notes == "Confirmed first, then marked in a list."
    assert notes[confirmed].notes == "No name."
    # And the table still refuses what it always did.
    assert tmp_db.execute("PRAGMA foreign_key_check(occurrence_reviews)").fetchall() == []
    for decision, finding_id in (("maybe", _links(tmp_db, scan_id, 4)[1][3]), ("report", repeat)):
        with pytest.raises(sqlite3.IntegrityError):
            tmp_db.execute(
                "INSERT INTO occurrence_reviews (scan_id, page_id, a11y_finding_id, decision) "
                "VALUES (?, ?, ?, ?)",
                (scan_id, page_id, finding_id, decision),
            )


def test_rolling_back_0053_keeps_the_notes_and_the_status(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    page_id, [no, yes] = _links(tmp_db, scan_id, 2)
    _answer(tmp_db, scan_id, page_id, findings=[no], decision="not_a_problem", notes="It is named.")
    _answer(tmp_db, scan_id, page_id, findings=[yes], decision="report", notes="No name.")

    _run(tmp_db, "0056_repeat_groups.rollback")
    _run(tmp_db, "0053_not_a_problem.rollback")

    reviews = {
        row[0]: (row[1], row[2])
        for row in tmp_db.execute("SELECT a11y_finding_id, decision, notes FROM occurrence_reviews")
    }
    assert reviews == {no: (None, "It is named."), yes: ("report", "No name.")}
    assert _status(tmp_db, _FINDINGS, no) == "false_positive"
    # Forward again, and the status gives the answer back.
    _run(tmp_db, "0053_not_a_problem")
    _run(tmp_db, "0056_repeat_groups")
    assert reviews_for_scan(tmp_db, scan_id).findings[no].decision == "not_a_problem"
