"""Repeats: which confirmed problem each one is the same as.

One issue type can hold several different problems: grey words on white in
one place, pale words on navy in another. A person confirms one element of
each, and says of the others which of those they repeat (``repeat_of``, in
:mod:`audit.occurrence_reviews`). What the page inspector, the issue, a save
and the LSA audit report must agree on is worked out here, once:

* :func:`load_facts`: an occurrence's issue type, its kind, its two colors
  when the problem is contrast, and its own words, which name a confirmed
  problem until a person gives it a title.
* :func:`confirmed_problems`, :func:`likeliest_first` and :func:`with_words`: the
  list a person chooses from.
* :func:`doubles` and :func:`count_by_answer`: which answers count once, because
  they are about one element.

**The same kind** is a suggestion, never a decision. The inspector offers to
include elements of the same kind with an answer, and shows which ones before
anyone presses anything. What counts as the same:

* Contrast: the same text color on the same background color, whatever the
  elements are. One fix in the site's colors usually settles all of them.
* Any other check: the same message, about the same tag with the same
  classes. The message alone is too loose: on one site, 52 elements "outside
  any landmark" gave 6 messages for 30 different kinds of element. When the
  scan did not keep all the classes, because the element's code is long, an
  element is like no other: only the same one, on another page or after a
  click, is its kind.
* An image: the same image file.

An element can have results of several kinds, such as an image with several files.
Then the inspector offers those with the same ones, no more and no fewer.

A check that could not tell (axe's "needs review", Alfa's "can't tell", a form that
"may show an error without describing it") says less. "The background is a picture,
so the contrast is not known" is the same message for text on two different pictures,
and a person has to look at each. So there the inspector offers the same kind without
a tick, and a repeat whose problem is taken back never moves to another by itself
(:attr:`Facts.cant_tell`).

Words and page titles here are the page's own text, so they are untrusted.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from audit.analyzer.forms.base import RULE_LEGACY, RULE_UNCLEAR
from audit.db.schema import has_column
from audit.element_words import element_title, image_title, tag_and_classes
from audit.synthesizer.alt_compare import text_shown
from audit.typed_text import typed_findings, typed_images
from audit.web import a11y_queries
from audit.web.image_findings_queries import issue_keys_for_images

if TYPE_CHECKING:
    from audit.evaluation import SavedPage

#: The most confirmed problems that one answer of the server lists.
MAX_CONFIRMED_PROBLEMS = 500

#: The text last read in an image (``images i``), for a query's columns.
TEXT_IN_IMAGE = """(SELECT a.ocr_text FROM analyses a
                 WHERE a.image_id = i.id AND a.ocr_text <> ''
                 ORDER BY a.analyzed_at DESC, a.id DESC LIMIT 1)"""

#: How axe writes the two colors it measured, in what it says is wrong.
_COLORS = re.compile(
    r"foreground color: (#[0-9a-f]{6}), background color: (#[0-9a-f]{6})", re.IGNORECASE
)


@dataclass(frozen=True)
class Facts:
    """What the scan recorded about an occurrence, for grouping and naming it."""

    #: The Issues page's key for its issue type. None for an image the scan
    #: found nothing wrong with.
    issue_key: str | None
    #: The same for two occurrences of one kind (see above), of one issue type.
    kind: str
    #: Text color and background color, when the problem is their contrast.
    colors: tuple[str, str] | None
    #: What the element says, or what it is when it says nothing, or when somebody
    #: typed what it says. "" when nobody asked for it (:func:`load_facts`).
    words: str
    #: The check could not tell if it is a problem (see "The same kind"). Its issue
    #: type does not always say so: the form error check has a rule for each answer.
    cant_tell: bool = False


@dataclass(frozen=True)
class ConfirmedProblem:
    """One element a person confirmed, and how many repeats it has."""

    #: The first of ``review_ids``: its number, where one is shown.
    review_id: int
    #: Every review of this issue type on the element. Nearly always one
    #: (:func:`_element`). A repeat of any of them is a repeat of this problem.
    review_ids: tuple[int, ...]
    page_id: int
    page_url: str
    page_title: str | None
    #: What a person called it, or "" when nobody has.
    title: str
    #: Its own words, which stand in for a missing title. "" until :func:`with_words`.
    words: str
    kind: str
    colors: tuple[str, str] | None
    a11y_finding_ids: tuple[int, ...]
    page_image_ids: tuple[int, ...]
    #: How many elements are marked as its repeats, by the page they are on.
    repeats: Mapping[int, int] = field(default_factory=dict)


def load_facts(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    finding_ids: Collection[int] = (),
    page_image_ids: Collection[int] = (),
    words: bool = True,
    page: SavedPage | None = None,
) -> tuple[dict[int, Facts], dict[int, Facts]]:
    """The facts of these occurrences of one report, by id: rule checks, then images.

    ``words=False`` leaves their words out. Those take the saved copy of each page
    (:mod:`audit.typed_text`), and a save, which a running scan waits for, needs
    only the rest. ``page``: the page they are on, for a caller that reads its copy too.
    """
    checked = conn.execute(
        """
        SELECT id, pipeline, rule_id, engine_outcome, failure_summary,
               target_selector, html_snippet
          FROM page_a11y_findings
         -- "+": by id, never the whole report (as in pages_queries._page_rows).
         WHERE +scan_id = ? AND id IN (SELECT value FROM json_each(?))
        """,
        (scan_id, json.dumps(list(finding_ids))),
    ).fetchall()
    typed = typed_findings(conn, [int(row["id"]) for row in checked], page) if words else set()
    findings = {
        int(row["id"]): _finding_facts(row, words=words, typed=row["id"] in typed)
        for row in checked
    }
    if not page_image_ids:
        return findings, {}
    placed = conn.execute(
        f"""
        SELECT pi.id, pi.image_id, pi.alt_text, pi.context_snippet, i.content_hash,
               i.has_svg_text, {TEXT_IN_IMAGE} AS text_in_image
          FROM page_images pi
          JOIN pages p ON p.id = pi.page_id
          JOIN images i ON i.id = pi.image_id
         WHERE +p.scan_id = ? AND pi.id IN (SELECT value FROM json_each(?))
        """,  # noqa: S608, a fixed column
        (scan_id, json.dumps(list(page_image_ids))),
    ).fetchall()
    typed = typed_images(conn, [int(row["id"]) for row in placed], page) if words else set()
    keys = issue_keys_for_images(conn, scan_id, sorted({int(row["image_id"]) for row in placed}))
    images = {}
    for row in placed:
        key = keys.get(int(row["image_id"]))
        drawing = bool(row["has_svg_text"])
        shown = text_shown(row["text_in_image"], row["context_snippet"], drawing=drawing)
        title = image_title(row["alt_text"], shown, typed=row["id"] in typed)
        images[int(row["id"])] = Facts(
            issue_key=key,
            kind=_kind(key, str(row["content_hash"])),
            colors=None,
            words=title if words else "",
        )
    return findings, images


def _finding_facts(row: Mapping[str, Any], *, words: bool, typed: bool) -> Facts:
    key = a11y_queries.issue_key(row["pipeline"], row["rule_id"], row["engine_outcome"])
    selector, snippet = str(row["target_selector"] or ""), str(row["html_snippet"] or "")
    message = " ".join(str(row["failure_summary"] or "").split())
    measured = _COLORS.search(message)
    colors = (measured[1].lower(), measured[2].lower()) if measured else None
    if colors is not None:
        kind = _kind(key, *colors)
    else:
        kind = _kind(key, message, *(tag_and_classes(selector, snippet) or (selector, snippet)))
    says = element_title(selector, snippet, typed=typed) if words else ""
    unclear = row["engine_outcome"] == "cant_tell" or row["rule_id"] in (RULE_UNCLEAR, RULE_LEGACY)
    return Facts(issue_key=key, kind=kind, colors=colors, words=says, cant_tell=unclear)


def _kind(*parts: str | None) -> str:
    """A short name for what the parts say together: the same for the same parts."""
    joined = "\n".join(part or "" for part in parts)
    return hashlib.sha256(joined.encode("utf-8", errors="replace")).hexdigest()[:16]


def reviews_sql(conn: sqlite3.Connection) -> str:
    """The table of reviews, for a query that reads what migration 0056 added to it.

    New code can run for a while against a database whose migrations are still to
    be applied (:func:`audit.db.schema.has_column`). Its answers show and count all
    the same, and read as 0056 will leave them: no problem has a title yet, and no
    repeat says which problem it is of.
    """
    if has_column(conn, "occurrence_reviews", "repeat_of"):
        return "occurrence_reviews"
    return "(SELECT *, '' AS title, NULL AS repeat_of FROM occurrence_reviews)"


def _reviews(conn: sqlite3.Connection, where: str, *values: Any) -> list[sqlite3.Row]:
    """The reviews that ``where`` picks, oldest first, and what each one's element is."""
    return conn.execute(
        f"""
        SELECT r.id, r.decision, r.repeat_of, r.title, r.a11y_finding_id, r.page_image_id,
               r.page_id, p.url_normalized AS page_url, p.title AS page_title,
               a.pipeline, a.rule_id, a.engine_outcome, a.revealed_state_key,
               a.target_selector, a.html_snippet
          FROM {reviews_sql(conn)} r
          JOIN pages p ON p.id = r.page_id
          LEFT JOIN page_a11y_findings a ON a.id = r.a11y_finding_id
         WHERE {where}
         ORDER BY r.id
        """,  # noqa: S608, a fixed table and clause
        values,
    ).fetchall()


def _element(review: sqlite3.Row) -> tuple[Any, ...]:
    """The same for two results that are on one element, as far as anyone can tell.

    A check nearly always gives an element one result of an issue type. But
    Alfa cuts a long path, so two elements deep in a page can be recorded alike:
    the same page, page state, locator and code. The inspector and the ITS
    technical review take those for one element, and so does this.

    Two forms recorded alike are two: each is in a frame of its own, which only the
    form error check's key for it says (``FormFinding.target_hash``). Two image
    files are never one, not even when one ``<img>`` names both (``srcset``): the
    tables do not say which element a file is from.
    """
    return (
        *(review[name] for name in ("page_id", "page_image_id", "pipeline", "rule_id")),
        *(review[name] for name in ("engine_outcome", "revealed_state_key", "target_selector")),
        " ".join(str(review["html_snippet"] or "").split()),
        review["a11y_finding_id"] if review["pipeline"] == "forms" else None,
    )


def on_their_elements(
    conn: sqlite3.Connection, scan_id: int, problems: Collection[int]
) -> list[int]:
    """These confirmed problems of a report, then the others on their elements.

    An element with grey and yellow words is two problems, each with a number. Every
    list shows them as one, by the first number (:attr:`ConfirmedProblem.review_ids`),
    so a repeat of either one can be of both. It reads the answers on the problems' own
    pages, not the whole report's: a scan waits while a save runs.
    """
    named = set(problems)
    there = _reviews(
        conn,
        "r.scan_id = ? AND r.decision = 'report' AND r.page_id IN ("
        "SELECT page_id FROM occurrence_reviews WHERE id IN (SELECT value FROM json_each(?)))",
        *(scan_id, json.dumps(list(named))),
    )
    elements = {_element(one) for one in there if one["id"] in named}
    numbers = [int(one["id"]) for one in there if _element(one) in elements]
    return sorted(numbers, key=lambda number: number not in named)


def count_by_answer(
    conn: sqlite3.Connection, reviews: Collection[int]
) -> Counter[tuple[Any, int | None]]:
    """How many elements these reviews are about, by the answer they give: the decision,
    and for a repeat, the problem.

    An element with two results counts once (:func:`_element`), with the answer to the
    first of them. When either is not checked yet, neither is the element.
    """
    picked = "r.id IN (SELECT value FROM json_each(?))"
    these = _reviews(conn, picked, json.dumps(list(reviews)))
    problems = {review["repeat_of"] for review in these if review["repeat_of"] is not None}
    again = _said_again(_reviews(conn, picked, json.dumps(list(problems))))
    said: dict[tuple[Any, ...], tuple[Any, int | None]] = {}
    for review in these:
        element, problem = _element(review), review["repeat_of"]
        if element not in said or review["decision"] is None:
            said[element] = (review["decision"], again.get(problem, problem))
    return Counter(said.values())


def doubles(conn: sqlite3.Connection, scan_id: int) -> dict[int, int]:
    """The reviews that say again what an earlier one says of the same element.

    By ID, each with the ID of that earlier one, for whatever lists or counts
    answers to leave out. Two repeats say the same when they are of the same
    problem.

    Nearly every report has none (:func:`_element`), so an element's code is read only
    where two results have one locator. Reading all of it took 0.7 seconds of each load
    of the Issues page, in a report with 145,000 answers (2026-12-24).
    """
    with_one_locator = """
        r.id IN (SELECT id FROM (
            SELECT r.id, COUNT(*) OVER (
                       PARTITION BY r.page_id, a.pipeline, a.rule_id, a.engine_outcome,
                                    a.revealed_state_key, a.target_selector) AS alike
              FROM occurrence_reviews r JOIN page_a11y_findings a ON a.id = r.a11y_finding_id
             WHERE r.scan_id = ?)
         WHERE alike > 1)
        """
    return _said_again(_reviews(conn, with_one_locator, scan_id))


def _said_again(reviews: list[sqlite3.Row]) -> dict[int, int]:
    found: dict[int, int] = {}
    first: dict[tuple[Any, ...], int] = {}
    # Repeats last: by then it is known which problems are one.
    for review in sorted(reviews, key=lambda one: bool(one["decision"] == "repeat")):
        problem = review["repeat_of"]
        said = (review["decision"], found.get(problem, problem), *_element(review))
        if first.setdefault(said, review["id"]) != review["id"]:
            found[review["id"]] = first[said]
    return found


def confirmed_problems(
    conn: sqlite3.Connection, scan_id: int, issue_key: str
) -> list[ConfirmedProblem]:
    """The problems a person confirmed for one issue type of a report, oldest first.

    One for each element, and for each image file in each of its places
    (:func:`_element`). It reads the answers about this issue type's check and no
    others: the inspector asks again after each answer, and a report can hold
    thousands. For the same reason it leaves out their words, which take each page's
    saved copy: the answers about every image are read, whatever their issue type.

    An Alfa issue type can be named without its outcome, as links from before it had
    one do. ``axcess issue show`` still takes those.

    Reviews are extra to a report, so a database that has none yet, or none with
    these answers (from before migration 0033), gives none. One that cannot be read is
    an error. It gave none too, as if nobody had confirmed anything (2026-12-24).
    """
    if not has_column(conn, "occurrence_reviews", "decision"):
        return []
    pipeline, _, rule = issue_key.partition(":")
    rule, _, outcome = rule.partition(":")
    any_outcome = pipeline == "alfa" and not outcome
    reviews = _reviews(
        conn,
        "r.scan_id = ? AND r.decision IN ('report', 'repeat') AND CASE WHEN ? = 'image' "
        "THEN r.page_image_id IS NOT NULL "
        "ELSE a.pipeline = ? AND a.rule_id IN (?, 'semantic:' || ?) END",
        *(scan_id, pipeline, pipeline, rule, rule),
    )
    confirmed = [review for review in reviews if review["decision"] == "report"]
    findings, images = load_facts(
        conn,
        scan_id,
        finding_ids=[one["a11y_finding_id"] for one in confirmed if one["a11y_finding_id"]],
        page_image_ids=[one["page_image_id"] for one in confirmed if one["page_image_id"]],
        words=False,
    )
    again = _said_again(reviews)
    elements: dict[int, list[tuple[sqlite3.Row, Facts]]] = defaultdict(list)
    for row in confirmed:
        finding, image = row["a11y_finding_id"], row["page_image_id"]
        facts = findings.get(finding) if finding is not None else images.get(image)
        if facts is None or not (any_outcome or facts.issue_key == issue_key):
            continue
        elements[again.get(row["id"], row["id"])].append((row, facts))
    repeats: dict[int, Counter[int]] = defaultdict(Counter)
    for row in reviews:
        problem = row["repeat_of"]
        if row["decision"] == "repeat" and problem is not None and row["id"] not in again:
            repeats[again.get(problem, problem)][row["page_id"]] += 1
    problems = []
    for review_id, on_it in elements.items():
        first, facts = on_it[0]
        rows = [row for row, _ in on_it]
        problems.append(
            ConfirmedProblem(
                review_id=review_id,
                review_ids=tuple(int(row["id"]) for row in rows),
                page_id=int(first["page_id"]),
                page_url=str(first["page_url"]),
                page_title=first["page_title"],
                title=next((str(row["title"]) for row in rows if row["title"]), ""),
                words=facts.words,
                kind=facts.kind,
                colors=facts.colors,
                a11y_finding_ids=tuple(
                    int(row["a11y_finding_id"]) for row in rows if row["a11y_finding_id"]
                ),
                page_image_ids=tuple(
                    int(row["page_image_id"]) for row in rows if row["page_image_id"]
                ),
                repeats=dict(repeats[review_id]),
            )
        )
    return problems


def likeliest_first(problems: list[ConfirmedProblem], page_id: int) -> list[ConfirmedProblem]:
    """These problems, starting with those that this page most likely has repeats of.

    Those that are on it, or have repeats there, come before all others: what is
    answered there has to say which problem it is of. Then those with repeats on
    other pages, then the rest, each time the latest first.
    """
    return sorted(
        problems,
        key=lambda one: (page_id in {one.page_id, *one.repeats}, bool(one.repeats), one.review_id),
        reverse=True,
    )


def with_words(
    conn: sqlite3.Connection, scan_id: int, problems: list[ConfirmedProblem]
) -> list[ConfirmedProblem]:
    """These problems with their elements' own words, for a list that shows them."""
    findings, images = load_facts(
        conn,
        scan_id,
        finding_ids=[one.a11y_finding_ids[0] for one in problems if one.a11y_finding_ids],
        page_image_ids=[one.page_image_ids[0] for one in problems if one.page_image_ids],
    )
    facts = [
        findings.get(one.a11y_finding_ids[0])
        if one.a11y_finding_ids
        else images.get(one.page_image_ids[0])
        for one in problems
    ]
    return [replace(one, words=its.words) for one, its in zip(problems, facts, strict=True) if its]
