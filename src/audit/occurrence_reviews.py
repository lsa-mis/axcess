"""A person's review of an occurrence: their decision, and issue notes.

The auditor reviews in the page inspector, one circled element at a time,
and answers "Is this a real problem?":

* "Yes, confirm it" (``"report"``, a confirmed problem): the Excel files
  list it.
* "Yes, but a repeat" (``"repeat"``): the same as one already confirmed, so
  they leave it out. Which elements are repeats is the person's call; Axcess
  does not decide it.
* "No, not a problem" (``"not_a_problem"``): they looked, and it is fine.
  Nothing in the Excel files mentions it, not even a count.

Until then there is no decision: "not checked yet".

"Not a problem" is also a status an occurrence can have (``false_positive``),
which a person sets from a list and which every export reads. The two are one
fact, so each follows the other (:func:`save_review`, :func:`set_status`): an
answer that left the status at "New" would keep a false alarm out of the
Excel files, and an open problem in all the rest. The developer's rule,
2026-12-23: bring nothing marked "not a problem" into a report.

One element can carry several occurrences of the issue under review (two
rules on one element, or an image placed twice), so a save names every
occurrence on that element and each gets the same review.

Every write is scoped to one report and one page: each occurrence must
belong to that page of that scan, or nothing is written. Notes are trimmed,
bounded, and redacted (email addresses, phone numbers, sign-in tokens and
headers) before they are stored, the same rule as status reasons, because
they are written to be handed to a vendor.

Protected reports are refused by the route. Their ordinary tables hold only
opaque aliases by design, and notes about their pages would be the
plaintext evidence that design keeps out.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, get_args

from audit.db import repo
from audit.db.schema import write_batch
from audit.logging import get_logger
from audit.protected.redaction import redact_text

log = get_logger(__name__)

#: What a person decided about an occurrence; None means not checked yet.
Decision = Literal["report", "repeat", "not_a_problem"]
DECISIONS: tuple[str, ...] = get_args(Decision)

#: Save the notes, and leave each occurrence's decision as it is.
Keep = Literal["keep"]
KEEP: Keep = "keep"

#: The status that says the same as the answer ``"not_a_problem"``.
NOT_A_PROBLEM_STATUS = "false_positive"
#: The reason kept with a status that an answer set (the status needs one).
_ANSWERED_NO = "Answered “No, not a problem” in the page inspector."
_ANSWER_CHANGED = "The answer in the page inspector changed."
_NEW_PLACE = "The scan found this image in another place."

#: Where an occurrence and its status are kept: a rule-check occurrence, or
#: an image, which has one status for every page of the report it is on.
StatusTable = Literal["page_a11y_findings", "findings"]

MAX_NOTES_LENGTH = 2000
#: Occurrences one save may name. One element rarely carries more than a
#: few; the bound keeps a request from touching a whole page.
MAX_OCCURRENCES_PER_SAVE = 50


class ReviewError(ValueError):
    """The review cannot be saved as asked."""


class ReviewScopeError(ReviewError):
    """An occurrence is not part of this page of this report."""


@dataclass(frozen=True)
class OccurrenceReview:
    decision: Decision | None
    notes: str
    updated_at: str


@dataclass(frozen=True)
class ScanReviews:
    """One report's reviews, by the occurrence each is about."""

    #: A rule-check occurrence (``page_a11y_findings.id``) and its review.
    findings: Mapping[int, OccurrenceReview]
    #: An image placed on a page (``page_images.id``) and its review.
    images: Mapping[int, OccurrenceReview]


def normalize_notes(notes: str) -> str:
    """Trim, bound, and redact issue notes."""
    trimmed = notes.strip()
    if len(trimmed) > MAX_NOTES_LENGTH:
        raise ReviewError(f"Issue notes must be at most {MAX_NOTES_LENGTH:,} characters.")
    safe = redact_text(trimmed) if trimmed else ""
    return safe[:MAX_NOTES_LENGTH].rstrip()


def _check_scope(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    page_id: int,
    a11y_finding_ids: list[int],
    page_image_ids: list[int],
) -> None:
    page = conn.execute(
        "SELECT 1 FROM pages WHERE id = ? AND scan_id = ?", (page_id, scan_id)
    ).fetchone()
    if page is None:
        raise ReviewScopeError("This page is not part of this report.")
    if a11y_finding_ids:
        marks = ",".join("?" for _ in a11y_finding_ids)
        found = conn.execute(
            f"SELECT COUNT(*) FROM page_a11y_findings "  # noqa: S608, placeholders only
            f"WHERE scan_id = ? AND page_id = ? AND id IN ({marks})",
            (scan_id, page_id, *a11y_finding_ids),
        ).fetchone()[0]
        if found != len(a11y_finding_ids):
            raise ReviewScopeError("An occurrence is not on this page of this report.")
    if page_image_ids:
        marks = ",".join("?" for _ in page_image_ids)
        found = conn.execute(
            f"SELECT COUNT(*) FROM page_images "  # noqa: S608, placeholders only
            f"WHERE page_id = ? AND id IN ({marks})",
            (page_id, *page_image_ids),
        ).fetchone()[0]
        if found != len(page_image_ids):
            raise ReviewScopeError("An image is not on this page of this report.")


def save_review(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    page_id: int,
    a11y_finding_ids: list[int],
    page_image_ids: list[int],
    decision: Decision | Keep | None,
    notes: str | None,
) -> OccurrenceReview:
    """Give every named occurrence this review, all or nothing.

    ``notes=None`` sets the decision only: each occurrence keeps the notes
    it has (a new review starts with none). The inspector's "Mark … as
    repeats" uses it, so marking many elements never wipes their notes.

    ``decision=KEEP`` saves the notes only: each occurrence keeps its
    decision (a new review starts with none). The inspector saves notes as
    they are typed, so an answer given in the meantime, here or in a list,
    must not be taken back by them.
    """
    a11y_ids = sorted(set(a11y_finding_ids))
    image_ids = sorted(set(page_image_ids))
    if not a11y_ids and not image_ids:
        raise ReviewError("Name at least one occurrence to review.")
    if len(a11y_ids) + len(image_ids) > MAX_OCCURRENCES_PER_SAVE:
        raise ReviewError(f"One save can cover at most {MAX_OCCURRENCES_PER_SAVE} occurrences.")
    if decision is not None and decision != KEEP and decision not in DECISIONS:
        raise ReviewError("Unknown decision.")
    if decision == KEEP and notes is None:
        raise ReviewError("Give an answer or issue notes to save.")
    safe_notes = normalize_notes(notes) if notes is not None else None

    with write_batch(conn, immediate=True):
        _check_scope(
            conn,
            scan_id=scan_id,
            page_id=page_id,
            a11y_finding_ids=a11y_ids,
            page_image_ids=image_ids,
        )
        kept = decision == KEEP
        for column, ids in (("a11y_finding_id", a11y_ids), ("page_image_id", image_ids)):
            conn.executemany(
                f"""
                INSERT INTO occurrence_reviews (scan_id, page_id, {column}, decision, notes)
                VALUES (?, ?, ?, ?, COALESCE(?, ''))
                ON CONFLICT ({column}) WHERE {column} IS NOT NULL
                DO UPDATE SET decision = CASE WHEN ? THEN decision ELSE excluded.decision END,
                              notes = COALESCE(?, notes),
                              updated_at = CURRENT_TIMESTAMP
                """,  # noqa: S608, one of two fixed names
                [
                    (
                        scan_id,
                        page_id,
                        occurrence,
                        None if kept else decision,
                        safe_notes,
                        kept,
                        safe_notes,
                    )
                    for occurrence in ids
                ],
            )
        if not kept:
            _statuses_follow_answers(
                conn, scan_id=scan_id, a11y_finding_ids=a11y_ids, page_image_ids=image_ids
            )
        # Read one back. What was left as it was can differ from one named
        # occurrence to the next, and the first one's stands for the save.
        column, first = (
            ("a11y_finding_id", a11y_ids[0]) if a11y_ids else ("page_image_id", image_ids[0])
        )
        row = conn.execute(
            f"SELECT decision, notes, updated_at FROM occurrence_reviews "  # noqa: S608, fixed name
            f"WHERE {column} = ?",
            (first,),
        ).fetchone()
    return OccurrenceReview(decision=row[0], notes=str(row[1]), updated_at=str(row[2]))


def _statuses_follow_answers(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    a11y_finding_ids: list[int],
    page_image_ids: list[int],
) -> None:
    """Set the status "Not a problem" with that answer, and take it back with another.

    An image has one status for every page it is on, so it takes that status
    once each place it is in has that answer: "no" on one page says nothing
    about the others.
    """
    answered = conn.execute(
        """
        SELECT a.id, a.status, r.decision IS 'not_a_problem'
          FROM page_a11y_findings a
          JOIN occurrence_reviews r ON r.a11y_finding_id = a.id
         WHERE a.id IN (SELECT value FROM json_each(?))
        """,
        (json.dumps(a11y_finding_ids),),
    ).fetchall()
    _set_statuses(conn, "page_a11y_findings", answered)
    answered = conn.execute(
        """
        SELECT f.id, f.status, NOT EXISTS (
                   SELECT 1
                     FROM page_images pi
                     JOIN pages p ON p.id = pi.page_id AND p.scan_id = f.scan_id
                     LEFT JOIN occurrence_reviews r ON r.page_image_id = pi.id
                    WHERE pi.image_id = f.image_id AND r.decision IS NOT 'not_a_problem'
               )
          FROM findings f
         WHERE f.scan_id = ? AND f.image_id IN (
                   SELECT image_id FROM page_images WHERE id IN (SELECT value FROM json_each(?))
               )
        """,
        (scan_id, json.dumps(page_image_ids)),
    ).fetchall()
    _set_statuses(conn, "findings", answered)


def _set_statuses(
    conn: sqlite3.Connection,
    table: StatusTable,
    answered: list[tuple[int, str, int]],
    *,
    back: str = _ANSWER_CHANGED,
) -> None:
    """Give each ``(id, status, answered no)`` the status its answer means.

    ``back`` is the reason kept when "Not a problem" is taken back.
    """
    change = repo.bulk_set_findings_status
    if table == "page_a11y_findings":
        change = repo.bulk_set_a11y_findings_status
    said_no = [int(row[0]) for row in answered if row[2] and row[1] != NOT_A_PROBLEM_STATUS]
    change(conn, finding_ids=said_no, status=NOT_A_PROBLEM_STATUS, rationale=_ANSWERED_NO)
    for finding_id, status, no in answered:
        if status == NOT_A_PROBLEM_STATUS and not no:
            before = _status_before(conn, table, int(finding_id))
            change(conn, finding_ids=[int(finding_id)], status=before, rationale=back)


def _status_before(conn: sqlite3.Connection, table: StatusTable, finding_id: int) -> str:
    """The status an occurrence had before "Not a problem", from its history."""
    history = "a11y_finding_history" if table == "page_a11y_findings" else "finding_history"
    row = conn.execute(
        f"SELECT from_status FROM {history} "  # noqa: S608, one of two fixed names
        "WHERE finding_id = ? AND to_status = ? ORDER BY id DESC LIMIT 1",
        (finding_id, NOT_A_PROBLEM_STATUS),
    ).fetchone()
    return str(row[0]) if row is not None and row[0] else "new"


def set_status(
    conn: sqlite3.Connection,
    *,
    table: StatusTable,
    finding_ids: list[int],
    status: str,
    rationale: str | None,
) -> int:
    """Set the status a person chose in a list, and keep the answers in step.

    "Not a problem" answers "No, not a problem" for each occurrence, and for
    an image, each place it is in. Another status takes that answer back from
    one that was "Not a problem", and leaves the other answers alone: an
    image answered "no" on one of its two pages was not. Protected reports
    keep no reviews, so theirs get none.

    Reviews are extra to a status: on a database whose review table is missing
    or out of date (migrations not yet applied), the status is still saved.
    """
    no = status == NOT_A_PROBLEM_STATUS
    with write_batch(conn, immediate=True):
        followed = finding_ids if no else _not_a_problem(conn, table, finding_ids)
        if table == "findings":
            changed = repo.bulk_set_findings_status(
                conn, finding_ids=finding_ids, status=status, rationale=rationale
            )
        else:
            changed = repo.bulk_set_a11y_findings_status(
                conn, finding_ids=finding_ids, status=status, rationale=rationale
            )
        try:
            _answers_follow_status(conn, table, followed, no=no)
        except sqlite3.DatabaseError as exc:
            log.warning("occurrence_reviews.status_not_followed", error=str(exc))
    return changed


def _not_a_problem(
    conn: sqlite3.Connection, table: StatusTable, finding_ids: list[int]
) -> list[int]:
    """Which of these have the status "Not a problem" now."""
    rows = conn.execute(
        f"SELECT id FROM {table} "  # noqa: S608, one of two fixed names
        "WHERE status = ? AND id IN (SELECT value FROM json_each(?))",
        (NOT_A_PROBLEM_STATUS, json.dumps(finding_ids)),
    )
    return [int(row[0]) for row in rows]


def follow_new_places(conn: sqlite3.Connection, scan_id: int) -> None:
    """Keep the images' statuses true when a scan goes on after a review.

    A stopped scan can be continued, and find an image in more places than
    the ones a person looked at. "Not a problem" is one status for all of
    them. If it came from an answer for each place, it is taken back, because
    nobody has looked at the new one. If a person set it for the image, it
    holds for the new place too, so that place gets the answer.

    A scan must end well without this too, so it only logs what goes wrong.
    """
    try:
        with write_batch(conn, immediate=True):
            rows = conn.execute(
                """
                SELECT f.id, f.status, (
                           SELECT h.note FROM finding_history h
                            WHERE h.finding_id = f.id AND h.to_status = f.status
                            ORDER BY h.id DESC LIMIT 1
                       ) IS ? AS from_answers
                  FROM findings f
                 WHERE f.scan_id = ? AND f.status = ? AND EXISTS (
                           SELECT 1
                             FROM page_images pi
                             JOIN pages p ON p.id = pi.page_id AND p.scan_id = f.scan_id
                             LEFT JOIN occurrence_reviews r ON r.page_image_id = pi.id
                            WHERE pi.image_id = f.image_id
                              AND r.decision IS NOT 'not_a_problem'
                       )
                """,
                (_ANSWERED_NO, scan_id, NOT_A_PROBLEM_STATUS),
            ).fetchall()
            back = [(int(row[0]), str(row[1]), 0) for row in rows if row[2]]
            _set_statuses(conn, "findings", back, back=_NEW_PLACE)
            set_by_a_person = [int(row[0]) for row in rows if not row[2]]
            _answers_follow_status(conn, "findings", set_by_a_person, no=True)
    except sqlite3.DatabaseError as exc:
        log.warning("occurrence_reviews.new_places_not_followed", error=str(exc))


#: Each table's occurrences as a person reviews them, for the ids given.
_REVIEWED_AS: dict[StatusTable, tuple[str, str]] = {
    "page_a11y_findings": (
        "a11y_finding_id",
        """
        SELECT a.scan_id, a.page_id, a.id
          FROM page_a11y_findings a
         WHERE a.id IN (SELECT value FROM json_each(?))
           AND a.scan_id NOT IN (SELECT scan_id FROM protected_scans)
        """,
    ),
    "findings": (
        "page_image_id",
        """
        SELECT f.scan_id, pi.page_id, pi.id
          FROM findings f
          JOIN page_images pi ON pi.image_id = f.image_id
          JOIN pages p ON p.id = pi.page_id AND p.scan_id = f.scan_id
         WHERE f.id IN (SELECT value FROM json_each(?))
           AND f.scan_id NOT IN (SELECT scan_id FROM protected_scans)
        """,
    ),
}


def _answers_follow_status(
    conn: sqlite3.Connection, table: StatusTable, finding_ids: list[int], *, no: bool
) -> None:
    column, occurrences = _REVIEWED_AS[table]
    rows = conn.execute(occurrences, (json.dumps(finding_ids),)).fetchall()
    if no:
        conn.executemany(
            f"""
            INSERT INTO occurrence_reviews (scan_id, page_id, {column}, decision)
            VALUES (?, ?, ?, 'not_a_problem')
            ON CONFLICT ({column}) WHERE {column} IS NOT NULL
            DO UPDATE SET decision = excluded.decision, updated_at = CURRENT_TIMESTAMP
            """,  # noqa: S608, one of two fixed names
            [tuple(row) for row in rows],
        )
    else:
        conn.executemany(
            f"""
            UPDATE occurrence_reviews SET decision = NULL, updated_at = CURRENT_TIMESTAMP
             WHERE {column} = ? AND decision = 'not_a_problem'
            """,  # noqa: S608, one of two fixed names
            [(row[2],) for row in rows],
        )


def reviews_for_page(
    conn: sqlite3.Connection, *, scan_id: int, page_id: int
) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
    """This page's reviews, keyed by rule-check finding id and by page image id.

    Reviews are extra to the page's evidence, so a database whose review
    table is missing or out of date (migrations not yet applied) answers
    with none rather than failing: the inspector must still show the page
    and outline its elements.
    """
    by_finding: dict[int, dict[str, Any]] = {}
    by_image: dict[int, dict[str, Any]] = {}
    try:
        rows = conn.execute(
            "SELECT a11y_finding_id, page_image_id, decision, notes, updated_at "
            "FROM occurrence_reviews WHERE scan_id = ? AND page_id = ?",
            (scan_id, page_id),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        log.warning("occurrence_reviews.unreadable", error=str(exc))
        return by_finding, by_image
    for row in rows:
        review = {"decision": row[2], "notes": str(row[3]), "updated_at": str(row[4])}
        if row[0] is not None:
            by_finding[int(row[0])] = review
        else:
            by_image[int(row[1])] = review
    return by_finding, by_image


def reviews_for_scan(conn: sqlite3.Connection, scan_id: int) -> ScanReviews:
    """Every review of one report, for the counts and exports that need them all.

    Like :func:`reviews_for_page`, a database whose review table is missing
    or out of date answers with none rather than failing.
    """
    by_finding: dict[int, OccurrenceReview] = {}
    by_image: dict[int, OccurrenceReview] = {}
    try:
        rows = conn.execute(
            "SELECT a11y_finding_id, page_image_id, decision, notes, updated_at "
            "FROM occurrence_reviews WHERE scan_id = ? ORDER BY id",
            (scan_id,),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        log.warning("occurrence_reviews.unreadable", error=str(exc))
        return ScanReviews(findings=by_finding, images=by_image)
    for row in rows:
        review = OccurrenceReview(decision=row[2], notes=str(row[3]), updated_at=str(row[4]))
        if row[0] is not None:
            by_finding[int(row[0])] = review
        else:
            by_image[int(row[1])] = review
    return ScanReviews(findings=by_finding, images=by_image)
