"""A person's review of an occurrence: their decision, and issue notes.

The auditor reviews in the page inspector, one circled element at a time,
and answers "Is this a real problem?":

* "Yes, confirm it" (``"report"``, a confirmed problem): the Excel files
  list it.
* "Yes, but a repeat of …" (``"repeat"``): the same as one already confirmed,
  so they leave it out. Which elements are repeats, and of which problem, is
  the person's call; Axcess does not decide it.
* "No, not a problem" (``"not_a_problem"``): they looked, and it is fine.
  Nothing in the Excel files mentions it, not even a count.

Until then there is no decision: "not checked yet".

"Not a problem" is also a status an occurrence can have (``false_positive``),
which a person sets from a list and which every export reads. The two are one
fact, so each follows the other (:func:`save_review`, :func:`set_status`): an
answer that left the status at "New" would keep a false alarm out of the
Excel files, and an open problem in all the rest. The developer's rule,
2026-12-23: bring nothing marked "not a problem" into a report.

A repeat names the confirmed problem it is the same as (``repeat_of``, that
problem's review), because one issue type can hold several different problems
and the LSA audit report counts the repeats of each. It names none when nobody
said which: every repeat from before 2026-12-23, and one saved without it.
Repeats follow their problem (:func:`_move_repeats_on`). A confirmed problem
can have a title, a person's words for it in that report and in the list they
choose from. Without one, the element's own words stand in
(:mod:`audit.repeat_groups`); they are the page's, and never stored as a
person's.

One press can change many reviews, so a save says all that it changed, and
:func:`undo_save` puts that back in one step. The page inspector did it with
one save for each review, which wrote over answers given since in another
window (2026-12-23). Each answer has an ID (``answer_id``), because a newer one
can say the same.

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
import re
import sqlite3
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Literal, get_args

from audit.db import repo
from audit.db.schema import MAX_STATUS_CHANGES, has_column, write_batch
from audit.element_words import MAX_TITLE_LENGTH
from audit.logging import get_logger
from audit.protected.redaction import redact_text
from audit.repeat_groups import (
    Facts,
    count_by_answer,
    doubles,
    load_facts,
    on_their_elements,
    reviews_sql,
)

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

#: What a review is about, as its table names it: a rule-check occurrence, or
#: an image in one place on a page.
_Occurrence = tuple[Literal["a11y_finding_id", "page_image_id"], int]

MAX_NOTES_LENGTH = 2000
#: Occurrences one save may name. One element rarely carries more than a
#: few; the bound keeps a request from touching a whole page.
MAX_OCCURRENCES_PER_SAVE = 50
#: Others on the page that one "yes" may include as repeats. A person saw them
#: outlined, and left them ticked.
MAX_REPEATS_PER_SAVE = 500

#: Where a header starts in a title. Not "password:" or "token:", which a title can
#: say of a field ("Sign-in form, password: no label").
_HEADER = re.compile(
    r"(?<![\w-])(?=(?:(?:proxy-)?authorization|(?:set-)?cookie"
    r"|x-(?:api-key|auth-token|csrf-token))\s*[:=])",
    re.IGNORECASE,
)

#: The ID of an answer that is being stored: whatever writes one gives it one.
_NEW_ANSWER = "lower(hex(randomblob(8)))"


class ReviewError(ValueError):
    """The review cannot be saved as asked."""


class ReviewScopeError(ReviewError):
    """An occurrence is not part of this page of this report."""


@dataclass(frozen=True)
class OccurrenceReview:
    id: int
    decision: Decision | None
    notes: str
    #: What a person calls a confirmed problem. "" when nobody has.
    title: str
    #: For a repeat: the review of the confirmed problem it is the same as.
    #: None when nobody said which.
    repeat_of: int | None
    updated_at: str


@dataclass(frozen=True)
class ReviewState:
    """What a review says."""

    decision: Decision | None = None
    title: str = ""
    repeat_of: int | None = None
    #: None in a :class:`ReviewChange` that left them alone.
    notes: str | None = ""


@dataclass(frozen=True)
class ReviewChange:
    """What one save did to one occurrence's review.

    With its notes only when the save changed them. A problem that is taken back
    changes each of its repeats, and never their notes. All of those were in the
    answer, twice: 4 MB for 500 repeats (2026-12-24).
    """

    review_id: int
    page_id: int
    a11y_finding_id: int | None
    page_image_id: int | None
    before: ReviewState
    after: ReviewState
    #: Which answer it has after the save. An undo takes back this one only.
    answer_id: str
    #: For one that was "not a problem", which is a status too: the last change
    #: of its status, after the save. An undo sets that status again only if
    #: nothing has changed it since.
    status_change_id: int | None


@dataclass(frozen=True)
class ToPutBack:
    """What :func:`undo_save` takes for one review that a save changed.

    No more than it needs of a :class:`ReviewChange`: a browser sends one for each of
    them, and one answer can change thousands. With every note from before and after,
    500 repeats came to 2 MB, and a proxy in front of Axcess can refuse that. nginx takes
    1 MB unless it is told otherwise (2026-12-24).
    """

    review_id: int
    #: These two as the save said them.
    answer_id: str
    status_change_id: int | None
    #: The answer from before the save.
    decision: Decision | None
    repeat_of: int | None
    #: The notes from before it. None when it left them alone: they stay as they are.
    notes: str | None


@dataclass(frozen=True)
class ReviewedOccurrence(OccurrenceReview):
    """The review of one occurrence as it is stored now, and which occurrence that is."""

    a11y_finding_id: int | None
    page_image_id: int | None


@dataclass(frozen=True)
class MovedRepeats:
    """Repeats of a problem that a save took back, and what they say now."""

    decision: Decision | None
    #: The problem they repeat now. None for those back to check, and for a
    #: repeat of no problem in particular.
    repeat_of: int | None
    #: How many elements: one with two results counts once, as in the list of
    #: problems and in the LSA audit report.
    elements: int


@dataclass(frozen=True)
class SavedReview(OccurrenceReview):
    """The review as stored: that of the first occurrence the save named.

    ``named`` has one for each of them, changed or not, because they can
    differ: each confirmed problem has a number of its own, and an answer that
    was already there, given in another window, changes nothing.

    ``kept`` has those it was asked to include as repeats and left alone: their
    element got an answer somewhere else after the screen that asks had opened.

    ``changed`` has every review in the report that the save changed. That is
    more than the occurrences it named: those it included as repeats, and the
    repeats that followed a problem somewhere else, also on other pages. A
    screen shows what became of them, and can take it all back
    (:func:`undo_save`).

    ``moved`` counts those that followed, for whoever says so.
    """

    named: tuple[ReviewedOccurrence, ...] = ()
    kept: tuple[ReviewedOccurrence, ...] = ()
    changed: tuple[ReviewChange, ...] = ()
    moved: tuple[MovedRepeats, ...] = ()


@dataclass(frozen=True)
class UndoneSave:
    """What :func:`undo_save` did."""

    #: Every review in the report that it changed.
    changed: tuple[ReviewChange, ...] = ()
    #: Those with a newer answer than that save's, or a newer status. They keep it.
    kept: tuple[ReviewedOccurrence, ...] = ()


@dataclass(frozen=True)
class ScanReviews:
    """One report's reviews, by the occurrence each is about."""

    #: A rule-check occurrence (``page_a11y_findings.id``) and its review.
    findings: Mapping[int, OccurrenceReview]
    #: An image placed on a page (``page_images.id``) and its review.
    images: Mapping[int, OccurrenceReview]
    #: Those that count with an earlier one, because both are about the same
    #: element (:func:`audit.repeat_groups.doubles`). For a whole report only.
    doubles: Mapping[int, int] = field(default_factory=dict)


def normalize_notes(notes: str) -> str:
    """Trim, bound, and redact issue notes."""
    trimmed = notes.strip()
    if len(trimmed) > MAX_NOTES_LENGTH:
        raise ReviewError(f"Issue notes must be at most {MAX_NOTES_LENGTH:,} characters.")
    safe = redact_text(trimmed) if trimmed else ""
    return safe[:MAX_NOTES_LENGTH].rstrip()


def normalize_title(title: str) -> str:
    """A title on one line, trimmed, bounded and redacted as the notes are.

    "Cookie: …" is a header only where a text or a line of it starts. So this redacts it
    while it has its lines, and each part from one header to the next on its own: a
    field for one line puts the lines of pasted text together, and a header among them
    was stored (2026-12-24).
    """
    if len(" ".join(title.split())) > MAX_TITLE_LENGTH:
        raise ReviewError(f"A title must be at most {MAX_TITLE_LENGTH} characters.")
    safe = "".join(map(redact_text, _HEADER.split("\n".join(title.splitlines()))))
    return redact_text(" ".join(safe.split()))[:MAX_TITLE_LENGTH].rstrip()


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
    a11y_finding_ids: Collection[int],
    page_image_ids: Collection[int],
    decision: Decision | Keep | None,
    notes: str | None,
    title: str | None = None,
    repeat_of: int | Collection[int] | None = None,
    repeat_elements: Iterable[tuple[Collection[int], Collection[int]]] = (),
) -> SavedReview:
    """Give every named occurrence this review, all or nothing.

    ``notes=None`` leaves the notes each occurrence has (a new review starts
    with none), so putting an answer back never wipes them.

    ``decision=KEEP`` leaves each occurrence's decision (a new review starts
    with none). The inspector saves notes and titles as they are typed, so an
    answer given in the meantime, here or in a list, must not be taken back by
    them.

    ``title`` names a confirmed problem; "" goes back to the element's own
    words. Anything else has none.

    ``repeat_of`` goes with ``"repeat"``: the review of the confirmed problem
    it is the same as, on any page of the report. An occurrence of another
    issue type on the same element names none. An element can hold two problems
    of one issue type, such as grey and yellow words in one paragraph. Naming
    one is enough (:func:`on_their_elements`): each occurrence repeats the one
    of its own kind, or else the one named here. The inspector names several for
    an image with several files, which nothing but the page itself shows to be one.

    ``repeat_elements`` are others on this page that a "yes" includes, as repeats
    of the problem just confirmed, or of the one ``repeat_of`` names: for each, the
    rule-check occurrences and the images on it. One that has an answer by now stays
    as it is, also when that is for one of its occurrences only, as a list can set it.
    The rest of it was then a repeat, beside a "no" (2026-12-24). One of another issue
    type is refused: it would be a repeat of nothing, which the Excel files leave out,
    though nobody has looked at it.
    """
    named = _occurrences(a11y_finding_ids, page_image_ids)
    elements = [_occurrences(*one) - named for one in repeat_elements]
    others = {one for element in elements for one in element}
    if not named:
        raise ReviewError("Name at least one occurrence to review.")
    if len(named) > MAX_OCCURRENCES_PER_SAVE:
        raise ReviewError(f"One save can cover at most {MAX_OCCURRENCES_PER_SAVE} occurrences.")
    if len(others) > MAX_REPEATS_PER_SAVE:
        raise ReviewError(f"One save can include at most {MAX_REPEATS_PER_SAVE} repeats.")
    if decision is not None and decision != KEEP and decision not in DECISIONS:
        raise ReviewError("Unknown decision.")
    if decision == KEEP and notes is None and title is None:
        raise ReviewError("Give an answer, a title or issue notes to save.")
    repeated = [repeat_of] if isinstance(repeat_of, int) else list(repeat_of or ())
    if repeated and decision != "repeat":
        raise ReviewError("Only a repeat can name the problem that it repeats.")
    if others and decision not in ("report", "repeat"):
        raise ReviewError("Only a problem, or a repeat of one, can include repeats.")
    safe_notes = normalize_notes(notes) if notes is not None else None
    safe_title = normalize_title(title) if title is not None else None

    with write_batch(conn, immediate=True):
        _check_scope(
            conn,
            scan_id=scan_id,
            page_id=page_id,
            a11y_finding_ids=_ids("a11y_finding_id", (*named, *others)),
            page_image_ids=_ids("page_image_id", (*named, *others)),
        )
        # What this can change, as it is now: the occurrences it is about, and
        # the repeats of a problem that it takes back. Not the whole report,
        # which can hold thousands of answers: a scan waits while a save runs.
        before = _stored(conn, *_reviews_of([*named, *others]))
        taken_back = [
            was.id for one, was in before.items() if one in named and was.state.decision == "report"
        ]
        if decision in (KEEP, "report"):
            taken_back = []
        followers = _repeats_of(conn, taken_back)
        before |= followers
        touched = {*named, *others, *before}
        _check_size("save", touched)
        problems: dict[_Occurrence, int] = {}
        if repeated:
            numbers = on_their_elements(conn, scan_id, repeated)
            confirmed = {it.id: one for one, it in _numbered(conn, scan_id, numbers).items()}
            problems = {confirmed[number]: number for number in numbers}
            if not problems:
                raise ReviewError("A repeat must be of a confirmed problem in this report.")
            if not named.isdisjoint(problems):
                raise ReviewError("A problem cannot be a repeat of itself.")
        _write(conn, scan_id, page_id, named, decision=decision, notes=safe_notes)
        if decision == "report":
            problems = {one: now.id for one, now in _stored(conn, *_reviews_of(named)).items()}
        answered = {one for one, was in before.items() if was.state.decision is not None}
        included = {one for element in elements if element.isdisjoint(answered) for one in element}
        _write(conn, scan_id, page_id, included, decision="repeat", notes=None)
        kept = others - included
        new = included | named if decision == "repeat" else included
        repeats = _same_issue_type(conn, scan_id, problems, new)
        if not included <= repeats.keys() or (repeated and named.isdisjoint(repeats)):
            raise ReviewError("A repeat must be of a problem of the same issue type.")
        for (column, occurrence), problem in repeats.items():
            conn.execute(
                f"UPDATE occurrence_reviews SET repeat_of = ? WHERE {column} = ?",  # noqa: S608
                (problem, occurrence),
            )
        if safe_title is not None and not _set_title(conn, named, safe_title):
            raise ReviewError("Only a confirmed problem has a title. Confirm it first.")
        if decision != KEEP:
            _statuses_follow_answers(
                conn,
                scan_id=scan_id,
                a11y_finding_ids=_ids("a11y_finding_id", named),
                page_image_ids=_ids("page_image_id", named),
            )
        _move_repeats_on(conn, scan_id, taken_back)
        after = _stored(conn, *_reviews_of(touched))
        went = count_by_answer(
            conn, [now.id for one, now in after.items() if one in followers and one not in named]
        )
        changed = _changes(conn, scan_id, before, after)
        saved = _read(conn, *_reviews_of(named))
        left_alone = _read(conn, *_reviews_of(kept))
    reviews = saved.findings or saved.images
    return SavedReview(
        **asdict(reviews[min(reviews)]),
        named=_each(saved),
        kept=_each(left_alone),
        changed=changed,
        moved=tuple(MovedRepeats(*to, elements) for to, elements in went.items()),
    )


def _check_size(what: Literal["save", "undo"], answers: Collection[Any]) -> None:
    """No more than a running scan can wait for. A save has the limit of its undo.

    A problem that is taken back takes each repeat of it along, and those add up over
    many saves. An undo counts them too: it can take back a problem that got more since.
    It counted only what it was asked to put back (2026-12-24).
    """
    if len(answers) > MAX_STATUS_CHANGES:
        raise ReviewError(
            f"One {what} can change at most {MAX_STATUS_CHANGES:,} answers, and this problem "
            "has too many repeats for that. Give some of them another answer first."
        )


def undo_save(
    conn: sqlite3.Connection, *, scan_id: int, changed: Collection[ToPutBack]
) -> UndoneSave:
    """Put back what one save changed, as that save said it (``changed``), all or nothing.

    Only where the answer is still that save's. One given since, in another
    window, in a list or with the command, is newer, so it stays, also when it
    says the same. So do notes written since, and a title, which is no part of
    an answer. "Not a problem" is a status too, so it does not come back where a
    list has set another status since.

    What was there before may not fit any more: another window can have taken
    back the problem that a repeat names, or made that one a repeat of this
    one. Such a repeat finds a place as any other does
    (:func:`_move_repeats_on`), and so do those that somebody gave, since, to a
    problem that this takes back. One whose problem is not in the report any
    more is back to check. A review that is not there itself is left out.
    """
    wanted = {one.review_id: one for one in changed}
    _check_size("undo", wanted)
    with write_batch(conn, immediate=True):
        now = _numbered(conn, scan_id, wanted)
        if not now:
            raise ReviewError("There is nothing to undo.")
        back = {one: it for one, it in now.items() if it.answer_id == wanted[it.id].answer_id}
        noes = [one for one, it in back.items() if wanted[it.id].decision == "not_a_problem"]
        statuses = _status_changes(conn, scan_id, noes)
        for one in noes:
            if statuses.get(one) != wanted[back[one].id].status_change_id:
                del back[one]
        repeated = _repeated_before(conn, scan_id, {one: wanted[it.id] for one, it in back.items()})
        # Besides the ones it puts back, this can only change the repeats of one that is no
        # confirmed problem then.
        numbers = {it.id: wanted[it.id].decision for it in back.values()}
        gone = [one for one, decision in (repeated | numbers).items() if decision != "report"]
        before = _repeats_of(conn, gone) | now
        _check_size("undo", before)
        for it in back.values():
            was = wanted[it.id]
            there = was.repeat_of is None or was.repeat_of in repeated
            answer = (was.decision, was.repeat_of) if there else (None, None)
            notes = it.state.notes
            if was.notes is not None and it.notes_with_answer:
                notes = normalize_notes(was.notes)
            conn.execute(
                f"UPDATE occurrence_reviews SET decision = ?, repeat_of = ?, notes = ?, "  # noqa: S608
                f"answer_id = {_NEW_ANSWER}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (*answer, notes, it.id),
            )
        _statuses_follow_answers(
            conn,
            scan_id=scan_id,
            a11y_finding_ids=_ids("a11y_finding_id", back),
            page_image_ids=_ids("page_image_id", back),
        )
        # In this order: a repeat that is back can have repeats of its own by
        # now, and they go where it goes.
        _move_repeats_on(conn, scan_id, repeated)
        _move_repeats_on(conn, scan_id, numbers)
        after = _stored(conn, *_reviews_of(before))
        # A newer repeat of a problem that this took back has moved on with the rest.
        newer = {one for one in now.keys() - back.keys() if after[one].state == now[one].state}
        left_alone = _read(conn, *_reviews_of(newer))
        changed_back = _changes(conn, scan_id, before, after)
    return UndoneSave(changed=changed_back, kept=_each(left_alone))


def _repeated_before(
    conn: sqlite3.Connection, scan_id: int, back: Mapping[_Occurrence, ToPutBack]
) -> dict[int, Decision | None]:
    """The problems that these were repeats of, each checked as a save checks it, and
    what each is answered as now.

    One that is not in the report any more is left out.
    """
    repeats: dict[int, set[_Occurrence]] = {}
    for one, was in back.items():
        if was.repeat_of is None:
            continue
        if was.decision != "repeat":
            raise ReviewError("Only a repeat can name the problem that it repeats.")
        repeats.setdefault(was.repeat_of, set()).add(one)
    problems = _numbered(conn, scan_id, repeats)
    for problem, it in problems.items():
        its = repeats[it.id]
        if problem in its or _same_issue_type(conn, scan_id, {problem: it.id}, its).keys() != its:
            raise ReviewError("A repeat must be of another problem of the same issue type.")
    return {it.id: it.state.decision for it in problems.values()}


@dataclass(frozen=True)
class _Stored:
    id: int
    page_id: int
    state: ReviewState
    answer_id: str
    #: Whether the notes were last saved with an answer, and not on their own.
    notes_with_answer: bool


def _each(reviews: ScanReviews) -> tuple[ReviewedOccurrence, ...]:
    return (
        *(
            ReviewedOccurrence(**asdict(review), a11y_finding_id=one, page_image_id=None)
            for one, review in reviews.findings.items()
        ),
        *(
            ReviewedOccurrence(**asdict(review), a11y_finding_id=None, page_image_id=one)
            for one, review in reviews.images.items()
        ),
    )


def _changes(
    conn: sqlite3.Connection,
    scan_id: int,
    before: Mapping[_Occurrence, _Stored],
    after: Mapping[_Occurrence, _Stored],
) -> tuple[ReviewChange, ...]:
    noes = [one for one, was in before.items() if was.state.decision == "not_a_problem"]
    statuses = _status_changes(conn, scan_id, noes)
    changed = []
    for (column, occurrence), now in after.items():
        was = before.get((column, occurrence))
        earlier, later = was.state if was else ReviewState(), now.state
        if earlier == later:
            continue
        if earlier.notes == later.notes:
            earlier, later = replace(earlier, notes=None), replace(later, notes=None)
        changed.append(
            ReviewChange(
                review_id=now.id,
                page_id=now.page_id,
                a11y_finding_id=occurrence if column == "a11y_finding_id" else None,
                page_image_id=occurrence if column == "page_image_id" else None,
                before=earlier,
                after=later,
                answer_id=now.answer_id,
                status_change_id=statuses.get((column, occurrence)),
            )
        )
    return tuple(changed)


def _occurrences(
    a11y_finding_ids: Iterable[int], page_image_ids: Iterable[int]
) -> set[_Occurrence]:
    return {("a11y_finding_id", int(one)) for one in a11y_finding_ids} | {
        ("page_image_id", int(one)) for one in page_image_ids
    }


def _ids(column: str, occurrences: Iterable[_Occurrence]) -> list[int]:
    return sorted(one for of, one in occurrences if of == column)


def _reviews_of(occurrences: Collection[_Occurrence]) -> tuple[str, str, str]:
    """Picks the reviews of these occurrences: a clause on ``r``, and its two values."""
    return (
        "r.a11y_finding_id IN (SELECT value FROM json_each(?)) "
        "OR r.page_image_id IN (SELECT value FROM json_each(?))",
        json.dumps(_ids("a11y_finding_id", occurrences)),
        json.dumps(_ids("page_image_id", occurrences)),
    )


def _stored(conn: sqlite3.Connection, where: str, *values: Any) -> dict[_Occurrence, _Stored]:
    """The reviews that ``where`` picks, oldest first, by the occurrence each is about."""
    stored: dict[_Occurrence, _Stored] = {}
    for row in conn.execute(
        f"""
        SELECT r.id, r.page_id, r.a11y_finding_id, r.page_image_id, r.decision, r.title,
               r.repeat_of, r.notes, r.answer_id, r.notes_with_answer
          FROM occurrence_reviews r
         WHERE {where}
         ORDER BY r.id
        """,  # noqa: S608, a fixed clause
        values,
    ):
        one: _Occurrence = (
            ("a11y_finding_id", row[2]) if row[2] is not None else ("page_image_id", row[3])
        )
        stored[one] = _Stored(
            id=row[0],
            page_id=row[1],
            state=ReviewState(decision=row[4], title=row[5], repeat_of=row[6], notes=row[7]),
            answer_id=row[8],
            notes_with_answer=bool(row[9]),
        )
    return stored


def _numbered(
    conn: sqlite3.Connection, scan_id: int, numbers: Iterable[int]
) -> dict[_Occurrence, _Stored]:
    """The reviews with these numbers. One of another report is refused, and one
    that is not there any more is left out."""
    wanted = json.dumps(list(numbers))
    if conn.execute(
        "SELECT 1 FROM occurrence_reviews "
        "WHERE scan_id != ? AND id IN (SELECT value FROM json_each(?))",
        (scan_id, wanted),
    ).fetchone():
        raise ReviewScopeError("An answer is not part of this report.")
    return _stored(conn, "r.id IN (SELECT value FROM json_each(?))", wanted)


def _repeats_of(conn: sqlite3.Connection, problems: Collection[int]) -> dict[_Occurrence, _Stored]:
    return _stored(
        conn, "r.repeat_of IN (SELECT value FROM json_each(?))", json.dumps(list(problems))
    )


def _write(
    conn: sqlite3.Connection,
    scan_id: int,
    page_id: int,
    occurrences: Iterable[_Occurrence],
    *,
    decision: Decision | Keep | None,
    notes: str | None,
) -> None:
    """Store an answer, notes or both. A new answer repeats nothing yet."""
    kept = decision == KEEP
    with_answer = None if notes is None else not kept
    for column, occurrence in sorted(occurrences):
        conn.execute(
            f"""
            INSERT INTO occurrence_reviews
                   (scan_id, page_id, {column}, decision, notes, notes_with_answer, answer_id)
            VALUES (?, ?, ?, ?, COALESCE(?, ''), COALESCE(?, 0), {_NEW_ANSWER})
            ON CONFLICT ({column}) WHERE {column} IS NOT NULL
            DO UPDATE SET decision = CASE WHEN ? THEN decision ELSE excluded.decision END,
                          repeat_of = CASE WHEN ? THEN repeat_of END,
                          answer_id = CASE WHEN ? THEN answer_id ELSE excluded.answer_id END,
                          notes = COALESCE(?, notes),
                          notes_with_answer = COALESCE(?, notes_with_answer),
                          updated_at = CURRENT_TIMESTAMP
            """,  # noqa: S608, one of two fixed names
            (
                scan_id,
                page_id,
                occurrence,
                None if kept else decision,
                notes,
                with_answer,
                kept,
                kept,
                kept,
                notes,
                with_answer,
            ),
        )


def _set_title(conn: sqlite3.Connection, occurrences: Iterable[_Occurrence], title: str) -> bool:
    """Name the confirmed problem on these occurrences. False if it is not one."""
    named = 0
    for column, occurrence in occurrences:
        named += conn.execute(
            f"UPDATE occurrence_reviews SET title = ?, updated_at = CURRENT_TIMESTAMP "  # noqa: S608
            f"WHERE {column} = ? AND decision = 'report'",
            (title, occurrence),
        ).rowcount
    return named > 0


def _facts(
    conn: sqlite3.Connection, scan_id: int, occurrences: Collection[_Occurrence]
) -> dict[_Occurrence, Facts]:
    findings, images = load_facts(
        conn,
        scan_id,
        finding_ids=_ids("a11y_finding_id", occurrences),
        page_image_ids=_ids("page_image_id", occurrences),
        words=False,
    )
    return {
        **{("a11y_finding_id", one): facts for one, facts in findings.items()},
        **{("page_image_id", one): facts for one, facts in images.items()},
    }


def _same_issue_type(
    conn: sqlite3.Connection,
    scan_id: int,
    problems: Mapping[_Occurrence, int],
    occurrences: Collection[_Occurrence],
) -> dict[_Occurrence, int]:
    """For each occurrence, the review of the first of ``problems`` of its kind, or
    else of its issue type.

    One element can hold two problems of one issue type, and then each has its
    own repeats. An occurrence with no problem of its issue type is left out: a
    repeat of a contrast problem says nothing about another rule that the same
    element breaks.
    """
    if not problems or not occurrences:
        return {}
    facts = _facts(conn, scan_id, [*problems, *occurrences])
    first: dict[str | None, int] = {}
    for one, review_id in problems.items():
        for alike in (facts[one].kind, facts[one].issue_key):
            first.setdefault(alike, review_id)
    return {
        one: first.get(facts[one].kind, first[facts[one].issue_key])
        for one in occurrences
        if facts[one].issue_key in first
    }


def _move_repeats_on(conn: sqlite3.Connection, scan_id: int, gone: Collection[int]) -> None:
    """Find a place for the repeats of those of ``gone`` that are not confirmed.

    A problem that became a repeat takes its repeats with it (:func:`_ends`).
    Each repeat of one that was taken back, or is no problem, goes to the first
    confirmed problem of its own kind, on that one's page if there is one. With
    none it is back to "not checked yet", because what it was the same as is
    not there, and a report must not count it. So is one of a check that could
    not tell, where the same kind says too little (:attr:`Facts.cant_tell`).

    Its own kind, not that of the problem it was of. A person can call yellow
    words a repeat of grey ones. Those then went on to another grey problem,
    which nobody had said (2026-12-24).
    """
    left = _stored(
        conn,
        "r.id IN (SELECT value FROM json_each(?)) AND r.decision IS NOT 'report' AND EXISTS ("
        "SELECT 1 FROM occurrence_reviews its WHERE its.repeat_of = r.id)",
        json.dumps(list(gone)),
    )
    if not left:
        return
    pages = {was.id: was.page_id for was in left.values()}
    ends = _ends(conn, pages)
    repeats = _repeats_of(conn, pages)
    lost = [one for one, was in repeats.items() if was.state.repeat_of not in ends]
    confirmed = _confirmed_like(conn, scan_id, lost)
    facts = _facts(conn, scan_id, [*lost, *confirmed]) if confirmed else {}
    # Looked up here, once for them all. A list can take back thousands of problems
    # in one save, and looking through all the others for each took 3 seconds for
    # 1,000 of them. A running scan waits 5 at most (2026-12-24).
    first: dict[tuple[str, int | None], int] = {}
    for one, now in confirmed.items():
        for page_id in (now.page_id, None):
            first.setdefault((facts[one].kind, page_id), now.id)
    moved: dict[tuple[Decision | None, int | None], list[int]] = defaultdict(list)
    for one, was in repeats.items():
        problem, its = was.state.repeat_of, facts.get(one)
        if problem is None:
            continue  # Never: naming one is how they were found.
        to = ends.get(problem)
        if problem not in ends and its is not None and not its.cant_tell:
            to = first.get((its.kind, pages[problem]), first.get((its.kind, None)))
        moved["repeat" if to or problem in ends else None, to].append(was.id)
    for answer, ids in moved.items():
        conn.execute(
            f"UPDATE occurrence_reviews SET decision = ?, repeat_of = ?, "  # noqa: S608
            f"answer_id = {_NEW_ANSWER}, updated_at = CURRENT_TIMESTAMP "
            f"WHERE decision = 'repeat' AND id IN (SELECT value FROM json_each(?))",
            (*answer, json.dumps(ids)),
        )


def _ends(conn: sqlite3.Connection, repeats: Collection[int]) -> dict[int, int | None]:
    """The confirmed problem that each of these repeats, itself or through others.

    None for a repeat of no problem in particular. One that leads to neither is
    left out. An undo can put a repeat back whose problem has become its own
    repeat, in another window: each then named the other, and a report had
    neither of them (2026-12-23).
    """
    return dict(
        conn.execute(
            """
            WITH RECURSIVE trail(start, id) AS (
                SELECT value, value FROM json_each(?)
                -- Not UNION ALL: this is what ends a circle.
                 UNION
                SELECT trail.start, r.repeat_of
                  FROM trail JOIN occurrence_reviews r ON r.id = trail.id
                 WHERE r.decision = 'repeat' AND r.repeat_of IS NOT NULL
            )
            SELECT trail.start, CASE r.decision WHEN 'report' THEN r.id END
              FROM trail JOIN occurrence_reviews r ON r.id = trail.id
             WHERE r.decision = 'report' OR (r.decision = 'repeat' AND r.repeat_of IS NULL)
            """,
            (json.dumps(list(repeats)),),
        ).fetchall()
    )


def _confirmed_like(
    conn: sqlite3.Connection, scan_id: int, occurrences: Collection[_Occurrence]
) -> dict[_Occurrence, _Stored]:
    """The confirmed problems that can be of one kind with any of these, oldest first.

    They are of the same check, or the same image. What makes a kind is read
    from the element's code, and a report can hold thousands of other problems.
    """
    return _stored(
        conn,
        """
        r.scan_id = ? AND r.decision = 'report' AND (
            EXISTS (SELECT 1
                      FROM page_a11y_findings one
                     WHERE one.id = r.a11y_finding_id
                       AND (one.pipeline, one.rule_id) IN (
                               SELECT pipeline, rule_id FROM page_a11y_findings
                                WHERE id IN (SELECT value FROM json_each(?))))
            OR EXISTS (SELECT 1
                         FROM page_images one
                        WHERE one.id = r.page_image_id
                          AND one.image_id IN (
                                  SELECT image_id FROM page_images
                                   WHERE id IN (SELECT value FROM json_each(?)))))
        """,
        scan_id,
        json.dumps(_ids("a11y_finding_id", occurrences)),
        json.dumps(_ids("page_image_id", occurrences)),
    )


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


def _status_changes(
    conn: sqlite3.Connection, scan_id: int, occurrences: Collection[_Occurrence]
) -> dict[_Occurrence, int]:
    """The last change of the status of each of these, by an answer or in a list."""
    if not occurrences:
        return {}
    findings = conn.execute(
        """
        SELECT finding_id, MAX(id)
          FROM a11y_finding_history
         WHERE change_type = 'status_change'
           AND finding_id IN (SELECT value FROM json_each(?))
         GROUP BY finding_id
        """,
        (json.dumps(_ids("a11y_finding_id", occurrences)),),
    )
    images = conn.execute(
        """
        SELECT pi.id, MAX(h.id)
          FROM page_images pi
          JOIN findings f ON f.image_id = pi.image_id AND f.scan_id = ?
          JOIN finding_history h ON h.finding_id = f.id AND h.change_type = 'status_change'
         WHERE pi.id IN (SELECT value FROM json_each(?))
         GROUP BY pi.id
        """,
        (scan_id, json.dumps(_ids("page_image_id", occurrences))),
    )
    return {
        **{("a11y_finding_id", int(one)): int(last) for one, last in findings},
        **{("page_image_id", int(one)): int(last) for one, last in images},
    }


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

    Reviews are extra to a status: on a database that has none yet, or no answer
    "No" (from before migration 0053), the status is still saved.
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
    """Answer "No, not a problem" for these, or take that answer back.

    Each answer is written once, by SQLite itself: one change of status can be
    for 100,000 occurrences, or for an image in even more places, and a running
    scan waits until it is done (``MAX_STATUS_CHANGES``).

    A database that still waits for migration 0056 holds that answer too. No
    repeat in it says which problem it is of, so none has to move on.
    """
    column, occurrences = _REVIEWED_AS[table]
    these = f"{column} IN (SELECT id FROM ({occurrences}))"  # noqa: S608, fixed names and queries
    ids = (json.dumps(finding_ids),)
    since_0056 = has_column(conn, "occurrence_reviews", "repeat_of")
    new_answer = f", answer_id = {_NEW_ANSWER}" if since_0056 else ""
    confirmed: list[sqlite3.Row] = []
    if no and since_0056:
        confirmed = conn.execute(
            f"SELECT scan_id, id FROM occurrence_reviews "  # noqa: S608, the same
            f"WHERE decision = 'report' AND {these}",
            ids,
        ).fetchall()
    if no:
        # "WHERE true", or SQLite would read ON CONFLICT as a part of the FROM.
        conn.execute(
            f"""
            INSERT INTO occurrence_reviews
                   (scan_id, page_id, {column}, decision{", answer_id" if since_0056 else ""})
            SELECT scan_id, page_id, id, 'not_a_problem'{f", {_NEW_ANSWER}" if since_0056 else ""}
              FROM ({occurrences}) WHERE true
                ON CONFLICT ({column}) WHERE {column} IS NOT NULL
                DO UPDATE SET decision = excluded.decision,
                              updated_at = CURRENT_TIMESTAMP{new_answer}
            """,  # noqa: S608, the same
            ids,
        )
    else:
        conn.execute(
            f"UPDATE occurrence_reviews "  # noqa: S608, the same
            f"SET decision = NULL, updated_at = CURRENT_TIMESTAMP{new_answer} "
            f"WHERE decision = 'not_a_problem' AND {these}",
            ids,
        )
    if since_0056:
        # Only the few that were repeats. For every row, with the rest, this
        # column took several times as long as all the others: a foreign key.
        conn.execute(
            f"UPDATE occurrence_reviews SET repeat_of = NULL "  # noqa: S608, the same
            f"WHERE repeat_of IS NOT NULL AND decision IS NOT 'repeat' AND {these}",
            ids,
        )
    for scan_id in {int(row[0]) for row in confirmed}:
        _move_repeats_on(conn, scan_id, {int(row[1]) for row in confirmed if row[0] == scan_id})


def reviews_for_page(
    conn: sqlite3.Connection, *, scan_id: int, page_id: int
) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
    """This page's reviews, keyed by rule-check finding id and by page image id."""
    reviews = _read(conn, "r.scan_id = ? AND r.page_id = ?", scan_id, page_id)
    return (
        {one: asdict(review) for one, review in reviews.findings.items()},
        {one: asdict(review) for one, review in reviews.images.items()},
    )


def page_reviews(
    conn: sqlite3.Connection, *, scan_id: int, page_id: int
) -> tuple[ReviewedOccurrence, ...]:
    """This page's reviews, for an inspector that already shows the page.

    It asks again after each answer, so not for the page's evidence. That has them too,
    with all else that the scan found there: 40 ms and 62 kB on a middle page of real
    reports, where this takes 3 ms (2026-12-24).
    """
    _check_scope(conn, scan_id=scan_id, page_id=page_id, a11y_finding_ids=[], page_image_ids=[])
    return _each(_read(conn, "r.scan_id = ? AND r.page_id = ?", scan_id, page_id))


def reviews_for_scan(conn: sqlite3.Connection, scan_id: int) -> ScanReviews:
    """Every review of one report, for the counts and exports that need them all."""
    reviews = _read(conn, "r.scan_id = ?", scan_id)
    if not reviews.findings:
        return reviews  # Nothing to look for.
    return replace(reviews, doubles=doubles(conn, scan_id))


def _read(conn: sqlite3.Connection, where: str, *values: Any) -> ScanReviews:
    """The reviews that ``where`` picks, in the order they were first saved.

    A repeat names its problem only while that is a confirmed one. An older
    Axcess on the same database would not have moved it on.

    Reviews are extra to a page's evidence and to a report, so a database that
    has none yet, or none with these answers (from before migration 0033), gives
    none rather than failing: the inspector must still show the page and outline
    its elements.
    """
    by_finding: dict[int, OccurrenceReview] = {}
    by_image: dict[int, OccurrenceReview] = {}
    try:
        rows = conn.execute(
            f"""
            SELECT r.a11y_finding_id, r.page_image_id, r.id, r.decision, r.notes, r.title,
                   CASE WHEN r.decision = 'repeat' THEN problem.id END, r.updated_at
              FROM {reviews_sql(conn)} r
              LEFT JOIN occurrence_reviews problem
                ON problem.id = r.repeat_of AND problem.decision = 'report'
             WHERE {where}
             ORDER BY r.id
            """,  # noqa: S608, a fixed table and clause
            values,
        ).fetchall()
    except sqlite3.OperationalError as exc:
        log.warning("occurrence_reviews.unreadable", error=str(exc))
        return ScanReviews(findings=by_finding, images=by_image)
    for row in rows:
        review = OccurrenceReview(
            id=int(row[2]),
            decision=row[3],
            notes=str(row[4]),
            title=str(row[5]),
            repeat_of=row[6],
            updated_at=str(row[7]),
        )
        if row[0] is not None:
            by_finding[int(row[0])] = review
        else:
            by_image[int(row[1])] = review
    return ScanReviews(findings=by_finding, images=by_image)
