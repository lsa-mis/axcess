"""Repeats: which confirmed problem each one is the same as, and what it is called.

What counts as the same kind, the list a person chooses from, saving an
answer with its repeats, and what becomes of them when that answer changes.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import pytest
from support.reviews import to_put_back
from support.rich_scan import dom_finding, second_result, seed_rich_scan

from audit import evaluation, occurrence_reviews, repeat_groups
from audit.analyzer.forms.base import RULE_CLEAR, RULE_LEGACY, RULE_UNCLEAR
from audit.db import repo
from audit.db.schema import MAX_STATUS_CHANGES
from audit.element_words import MAX_TITLE_LENGTH
from audit.occurrence_reviews import (
    KEEP,
    MAX_REPEATS_PER_SAVE,
    Decision,
    Keep,
    MovedRepeats,
    ReviewChange,
    ReviewError,
    ReviewScopeError,
    SavedReview,
    ToPutBack,
    UndoneSave,
    reviews_for_scan,
    save_review,
    set_status,
    undo_save,
)
from audit.repeat_groups import (
    ConfirmedProblem,
    confirmed_problems,
    likeliest_first,
    load_facts,
    with_words,
)
from audit.web import a11y_queries, issues

MIGRATIONS = Path(__file__).parents[2] / "src/audit/db/migrations"
CONTRAST = "axe:color-contrast"


def _contrast(text: str = "#a89b86", background: str = "#fcfaf6", size: str = "9.0pt") -> str:
    """What axe says about two colors."""
    return (
        "Fix any of the following:\n  Element has insufficient color contrast of 2.6 "
        f"(foreground color: {text}, background color: {background}, font size: {size} (12px), "
        "font weight: normal). Expected contrast ratio of 4.5:1"
    )


def _to_put_back(changed: Collection[ReviewChange]) -> list[ToPutBack]:
    return [ToPutBack(**one) for one in to_put_back(map(asdict, changed))]


class _Report:
    """A small report: pages, the elements a check flagged on them, and answers."""

    def __init__(self, conn: sqlite3.Connection, site: str = "https://a.test/") -> None:
        self.conn, self.site = conn, site
        self.scan_id = int(
            conn.execute(
                "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'completed', '{}')",
                (site,),
            ).lastrowid
            or 0
        )

    def page(self, title: str) -> int:
        return repo.upsert_page(
            self.conn,
            scan_id=self.scan_id,
            url_normalized=self.site + title.lower(),
            status_code=200,
            title=title,
            render_mode="js",
            html_hash=title,
        )

    def flag(
        self,
        page_id: int,
        words: str,
        *,
        rule: str = "color-contrast",
        message: str | None = None,
        tag: str = "span",
        classes: str = "name",
        code: str | None = None,
        target: str | None = None,
        pipeline: str = "axe",
    ) -> int:
        """Flag one element, and give its occurrence's number."""
        count = self.conn.execute("SELECT COUNT(*) FROM page_a11y_findings").fetchone()[0]
        dom_finding(
            self.conn,
            scan_id=self.scan_id,
            page_id=page_id,
            rule_id=rule,
            help_text=rule,
            target=target or f"main > :nth-child({count + 1})",
            impact="serious",
            pipeline=pipeline,
            failure_summary=_contrast() if message is None else message,
            html_snippet=code or f'<{tag} class="{classes}">{words}</{tag}>',
        )
        return int(self.conn.execute("SELECT MAX(id) FROM page_a11y_findings").fetchone()[0])

    def save(
        self,
        page_id: int,
        findings: Collection[int],
        decision: Decision | Keep | None,
        *,
        include: Collection[int | Collection[int]] = (),
        notes: str | None = None,
        **more: Any,
    ) -> SavedReview:
        """``include``: other elements, each as its occurrence, or all of them."""
        return save_review(
            self.conn,
            scan_id=self.scan_id,
            page_id=page_id,
            a11y_finding_ids=findings,
            page_image_ids=[],
            decision=decision,
            notes=notes,
            repeat_elements=[([one] if isinstance(one, int) else one, ()) for one in include],
            **more,
        )

    def set_status(self, occurrence: int, status: str) -> None:
        """As the lists of results do."""
        set_status(
            self.conn,
            table="page_a11y_findings",
            finding_ids=[occurrence],
            status=status,
            rationale="Looked at in a list.",
        )

    def status(self, occurrence: int) -> str:
        row = self.conn.execute(
            "SELECT status FROM page_a11y_findings WHERE id = ?", (occurrence,)
        ).fetchone()
        return str(row[0])

    def undo(self, changed: Collection[ReviewChange]) -> UndoneSave:
        return undo_save(self.conn, scan_id=self.scan_id, changed=_to_put_back(changed))

    def notes(self) -> dict[int, str]:
        reviews = reviews_for_scan(self.conn, self.scan_id).findings
        return {occurrence: review.notes for occurrence, review in reviews.items()}

    def answers(self) -> dict[int, tuple[Decision, int | None]]:
        """Each occurrence with an answer: the answer, and the problem it repeats."""
        reviews = reviews_for_scan(self.conn, self.scan_id).findings
        return {
            occurrence: (review.decision, review.repeat_of)
            for occurrence, review in reviews.items()
            if review.decision is not None
        }

    def problem(self, occurrence: int) -> int:
        """The number of the problem confirmed on this occurrence."""
        review = reviews_for_scan(self.conn, self.scan_id).findings[occurrence]
        assert review.decision == "report"
        return review.id

    def kinds(self, *occurrences: int) -> list[str]:
        facts, _images = load_facts(self.conn, self.scan_id, finding_ids=occurrences)
        return [facts[one].kind for one in occurrences]


@pytest.fixture
def report(tmp_db: sqlite3.Connection) -> _Report:
    return _Report(tmp_db)


def _listed(report: _Report, issue_key: str = CONTRAST) -> list[ConfirmedProblem]:
    """The whole list, with the elements' own words."""
    problems = confirmed_problems(report.conn, report.scan_id, issue_key)
    return with_words(report.conn, report.scan_id, problems)


# --- What is the same kind -------------------------------------------------------


def test_contrast_is_one_kind_for_each_pair_of_colors(report: _Report) -> None:
    """One change of color settles all of them, whatever the elements are."""
    home, about = report.page("Home"), report.page("About")
    first = report.flag(home, "Partners")
    same = (
        report.flag(home, "Read more", tag="a", classes="more"),
        report.flag(home, "Large words", message=_contrast(size="18.0pt")),
        report.flag(about, "Partners", message=_contrast("#A89B86", "#FCFAF6")),
    )
    others = (
        report.flag(home, "On white", message=_contrast(background="#ffffff")),
        report.flag(home, "Darker", message=_contrast(text="#767676")),
    )
    assert set(report.kinds(*same)) == set(report.kinds(first))
    assert len(set(report.kinds(first, *others))) == 3
    facts, _images = load_facts(report.conn, report.scan_id, finding_ids=[first, same[2]])
    assert {one.colors for one in facts.values()} == {("#a89b86", "#fcfaf6")}


def test_another_check_is_one_kind_for_one_message_tag_and_classes(report: _Report) -> None:
    """The message alone is too loose: one says it of a menu and of a footer."""
    page = report.page("Home")
    outside = "Some page content is not contained by landmarks"

    def flag(message: str = outside, **more: Any) -> int:
        return report.flag(page, "Hi", rule="region", message=message, **more)

    first = flag(classes="card wide")
    same = (
        flag(classes="wide   card"),
        flag(f"  {outside}\n", classes="card wide"),
        flag(code='<SPAN id="offer" class="card wide" data-n="2">Other words</SPAN>'),
    )
    assert set(report.kinds(*same)) == set(report.kinds(first))
    others = (
        flag(classes="card"),
        flag(classes="card wide", tag="div"),
        flag("Another message", classes="card wide"),
        report.flag(page, "Hi", rule="bypass", message=outside, classes="card wide"),
    )
    assert len(set(report.kinds(first, *others))) == 5
    facts, _images = load_facts(report.conn, report.scan_id, finding_ids=[first])
    assert facts[first].colors is None


def test_an_element_cut_off_before_its_classes_is_like_no_other(report: _Report) -> None:
    """Some checks keep only the start of its code. A guess would offer a footer's
    link as a repeat of a menu's, ticked."""
    home, about = report.page("Home"), report.page("About")
    address = "/" + "x" * 300

    def flag(page_id: int, target: str, code: str) -> int:
        message = "This element is wider than the page"
        return report.flag(
            page_id, "", rule="reflow", message=message, target=target, code=code[:240]
        )

    menu = flag(home, "nav > a", f'<a href="{address}" class="menu">')
    footer = flag(home, "footer > a", f'<a href="{address}" class="footer">')
    assert len(set(report.kinds(menu, footer))) == 2
    # The same element on the next page is still its kind.
    assert report.kinds(menu) == report.kinds(
        flag(about, "nav > a", f'<a href="{address}" class="menu">')
    )
    # Classes that come before the cut are known.
    first, second = (
        flag(home, target, f'<a class="more" href="{address}">') for target in ("#a", "#b")
    )
    assert report.kinds(first) == report.kinds(second)


def test_an_alfa_element_is_told_apart_by_what_alfa_recorded(report: _Report) -> None:
    """Alfa names an element with JSON, and saves none of its code."""
    page = report.page("Home")

    def flag(name: str, classes: str, link: str) -> int:
        attributes = [{"name": "class", "value": classes}, {"name": "href", "value": link}]
        target = {"type": "element", "name": name, "attributes": attributes, "path": f"/a[{link}]"}
        return report.flag(
            page,
            "",
            rule="sia-r11",
            pipeline="alfa",
            message="The link has no name.",
            target=json.dumps(target),
            code=" ",
        )

    first, same = flag("a", "icon", "/one"), flag("A", "icon", "/two")
    others = flag("a", "logo", "/one"), flag("button", "icon", "/one")
    assert report.kinds(first) == report.kinds(same)
    assert len(set(report.kinds(first, *others))) == 3


def test_an_image_is_one_kind_for_each_file(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    files = {
        int(row[0]): str(row[1])
        for row in tmp_db.execute(
            "SELECT pi.id, i.content_hash FROM page_images pi "
            "JOIN images i ON i.id = pi.image_id JOIN pages p ON p.id = pi.page_id "
            "WHERE p.scan_id = ?",
            (scan_id,),
        )
    }
    assert len(files) > len(set(files.values())) > 1  # Some are on two pages.
    _findings, images = load_facts(tmp_db, scan_id, page_image_ids=list(files))
    pairs = {(files[one], facts.kind) for one, facts in images.items()}
    assert len(pairs) == len(set(files.values())) == len({kind for _file, kind in pairs})


def test_each_occurrence_has_the_issue_type_the_issues_page_counts_it_in(
    tmp_db: sqlite3.Connection,
) -> None:
    """Every pipeline, both of its outcomes, and images: the same key, the same number."""
    scan_id = seed_rich_scan(tmp_db)
    findings, images = load_facts(
        tmp_db,
        scan_id,
        finding_ids=[
            row[0]
            for row in tmp_db.execute(
                "SELECT id FROM page_a11y_findings WHERE scan_id = ?", (scan_id,)
            )
        ],
        page_image_ids=[
            row[0]
            for row in tmp_db.execute(
                "SELECT pi.id FROM page_images pi JOIN pages p ON p.id = pi.page_id "
                "WHERE p.scan_id = ?",
                (scan_id,),
            )
        ],
    )
    counted = Counter(facts.issue_key for facts in [*findings.values(), *images.values()])
    rows = issues.list_issues(tmp_db, scan_id)
    assert counted == {row.issue_key: row.occurrence_count for row in rows}


@pytest.mark.parametrize(
    ("pipeline", "rule", "outcome", "key"),
    [
        ("axe", "region", "failed", "axe:region"),
        ("axe", "region", "cant_tell", "axe:region:cant_tell"),
        ("alfa", "sia-r2", "failed", "alfa:sia-r2:failed"),
        ("alfa", "sia-r2", "cant_tell", "alfa:sia-r2:cant_tell"),
        ("semantic", "semantic:2.4.4", "failed", "semantic:2.4.4"),
        ("keyboard", "keyboard-trap", "failed", "keyboard:keyboard-trap"),
    ],
)
def test_the_key_of_an_issue_type(pipeline: str, rule: str, outcome: str, key: str) -> None:
    """For one occurrence, and for the group that Issues has it in."""
    for said in (outcome, a11y_queries.outcome_group(pipeline, outcome)):
        assert a11y_queries.issue_key(pipeline, rule, said) == key


def test_facts_are_of_one_report(tmp_db: sqlite3.Connection) -> None:
    ours, theirs = _Report(tmp_db), _Report(tmp_db, "https://b.test/")
    here = ours.flag(ours.page("Home"), "Partners")
    there = theirs.flag(theirs.page("Home"), "Partners")
    findings, images = load_facts(tmp_db, ours.scan_id, finding_ids=[here, there])
    assert list(findings) == [here]
    assert images == {}


def test_page_evidence_says_what_kind_each_occurrence_is(tmp_db: sqlite3.Connection) -> None:
    """The page inspector outlines the same kind, and names a problem by its words."""
    report = _Report(tmp_db)
    page = report.page("Home")
    partners, rotary = report.flag(page, "Partners"), report.flag(page, "Rotary")
    outside = report.flag(page, "Hi", rule="region", message="Outside any landmark")
    clear, unclear = (
        report.flag(page, "Send", rule=rule, pipeline="forms", message="Red only")
        for rule in (RULE_CLEAR, RULE_UNCLEAR)
    )

    evidence = evaluation.get_page_evidence(tmp_db, scan_id=report.scan_id, page_id=page)
    assert evidence is not None
    seen = {finding["id"]: finding for finding in evidence["a11y_findings"]}
    assert [(seen[one]["issue_key"], seen[one]["words"]) for one in (partners, rotary)] == [
        (CONTRAST, "Partners"),
        (CONTRAST, "Rotary"),
    ]
    assert seen[partners]["kind"] == seen[rotary]["kind"] != seen[outside]["kind"]
    assert seen[partners]["colors"] == ("#a89b86", "#fcfaf6")
    assert seen[outside]["colors"] is None
    # The inspector's box starts ticked, but not where the check could not tell.
    assert [seen[one]["cant_tell"] for one in (partners, outside, clear, unclear)] == [
        False,
        False,
        False,
        True,
    ]


# --- The list to choose from -----------------------------------------------------


def test_the_list_holds_this_issue_types_confirmed_problems_oldest_first(
    tmp_db: sqlite3.Connection,
) -> None:
    report, other = _Report(tmp_db), _Report(tmp_db, "https://b.test/")
    home, about = report.page("Home"), report.page("About")
    names = [report.flag(home, words) for words in ("Partners", "Rotary", "Leo")]
    optional = report.flag(home, "(optional)", message=_contrast(background="#ffffff"))
    elsewhere = report.flag(about, "Partners")
    outside = report.flag(home, "Hi", rule="region", message="Outside any landmark")
    theirs = other.flag(other.page("Home"), "Partners")

    first = report.save(home, [names[0]], "report", include=names[1:])
    second = report.save(home, [optional], "report", title="Optional fields")
    report.save(about, [elsewhere], "repeat", repeat_of=first.id)
    report.save(home, [outside], "report")
    other.save(other.page("Home"), [theirs], "report")

    listed = _listed(report)
    assert [
        (one.review_id, one.title, one.words, one.colors, one.page_id, one.repeats)
        for one in listed
    ] == [
        (first.id, "", "Partners", ("#a89b86", "#fcfaf6"), home, {home: 2, about: 1}),
        (second.id, "Optional fields", "(optional)", ("#a89b86", "#ffffff"), home, {}),
    ]
    assert (listed[0].page_url, listed[0].page_title) == ("https://a.test/home", "Home")
    assert (listed[0].a11y_finding_ids, listed[0].page_image_ids) == ((names[0],), ())
    assert listed[0].kind == report.kinds(names[1])[0]
    # The issue type a person has open is the one whose list they get.
    assert [one.words for one in _listed(report, "axe:region")] == ["Hi"]
    assert _listed(report, "axe:link-name") == []


def test_an_alfa_rule_without_its_outcome_has_its_problems(report: _Report) -> None:
    """``axcess issue show`` takes such a key, from before Alfa's issue types had an
    outcome, and it listed none (2026-12-24). An axe rule's is an issue type itself."""
    home = report.page("Home")
    alfa = report.flag(home, "A", rule="sia-r69", pipeline="alfa")
    failed, unsure = report.flag(home, "B"), report.flag(home, "C")
    report.conn.execute(
        "UPDATE page_a11y_findings SET engine_outcome = 'cant_tell' WHERE id = ?", (unsure,)
    )
    for one in (alfa, failed, unsure):
        report.save(home, [one], "report")

    def problems(issue_key: str) -> list[int]:
        return [one.a11y_finding_ids[0] for one in _listed(report, issue_key)]

    assert problems("alfa:sia-r69") == problems("alfa:sia-r69:failed") == [alfa]
    assert problems("alfa:sia-r69:cant_tell") == problems("alfa:sia-r6") == []
    assert (problems(CONTRAST), problems(f"{CONTRAST}:cant_tell")) == ([failed], [unsure])


def test_two_results_on_one_element_count_once(report: _Report) -> None:
    """Alfa can record two elements deep in a page alike, and the inspector takes them
    for one. They were two repeats, here and on the Export panel (2026-12-24)."""
    home, about = report.page("Home"), report.page("About")
    partners, rotary = report.flag(home, "Partners"), report.flag(home, "Rotary")
    here = [
        partners,
        second_result(report.conn, partners, failure_summary=_contrast(background="#ffffff")),
    ]
    again = [rotary, second_result(report.conn, rotary)]
    leo = report.flag(about, "Leo")
    saved = report.save(home, here, "report", title="Names")
    numbers = tuple(report.problem(one) for one in here)
    # Its two results can each name another one of the problem's two.
    for occurrence, number in zip(again, numbers, strict=True):
        report.save(home, [occurrence], "repeat", repeat_of=number)
    report.save(about, [leo], "repeat", repeat_of=numbers[1])

    [problem] = confirmed_problems(report.conn, report.scan_id, CONTRAST)
    assert saved.id == problem.review_id == numbers[0]
    assert (problem.review_ids, problem.a11y_finding_ids) == (numbers, tuple(here))
    # A repeat of either result is a repeat of the element.
    assert (problem.title, problem.repeats) == ("Names", {home: 1, about: 1})
    rows = issues.list_issues(report.conn, report.scan_id)
    counts = issues.review_counts(report.conn, report.scan_id, rows)
    assert counts == {"to_report": 1, "repeats": 2, "not_checked": 0}


@pytest.mark.parametrize(
    ("other", "one_element"),
    [
        ({}, True),
        ({"html_snippet": '<span  class="name">Partners</span>\n'}, True),
        ({"html_snippet": '<span class="name">Rotary</span>'}, False),
        ({"target_selector": "nav > a"}, False),
        ({"revealed_state_key": "menu"}, False),
        ({"rule_id": "link-name"}, False),
    ],
    ids=["nothing", "spaces", "code", "locator", "page state", "issue type"],
)
def test_two_results_are_of_one_element_unless_this_differs(
    report: _Report, other: dict[str, str], one_element: bool
) -> None:
    """As the inspector decides what it shows once (``pageOccurrences`` in repeatGroups.ts)."""
    home = report.page("Home")
    first = report.flag(home, "Partners")
    second = second_result(report.conn, first)
    for column, value in other.items():
        report.conn.execute(
            f"UPDATE page_a11y_findings SET {column} = ? WHERE id = ?",  # noqa: S608
            (value, second),
        )
    earlier, later = (report.save(home, [one], "report").id for one in (first, second))
    said_again = {later: earlier} if one_element else {}
    assert reviews_for_scan(report.conn, report.scan_id).doubles == said_again
    # A list can answer one of the two on its own. Then they do not say the same.
    report.set_status(second, "false_positive")
    assert reviews_for_scan(report.conn, report.scan_id).doubles == {}


def test_two_forms_recorded_alike_are_two(report: _Report) -> None:
    """Each is in a frame of its own, which only the form check's key for it says. The
    second was taken for the first again, so the reports left it out (2026-12-24)."""
    home = report.page("Home")
    form = report.flag(home, "Send", rule=RULE_CLEAR, pipeline="forms")
    forms = [form, second_result(report.conn, form)]
    for one in forms:
        report.save(home, [one], "report")
    problems = _listed(report, f"forms:{RULE_CLEAR}")
    assert [one.a11y_finding_ids for one in problems] == [(one,) for one in forms]
    assert reviews_for_scan(report.conn, report.scan_id).doubles == {}
    rows = issues.list_issues(report.conn, report.scan_id)
    counts = issues.review_counts(report.conn, report.scan_id, rows)
    assert counts == {"to_report": 2, "repeats": 0, "not_checked": 0}


def _reading(report: _Report, ask: Callable[..., Any], *of: Any) -> tuple[Any, int]:
    """What this says of the report, and how many rows it read for that."""
    read: list[Any] = []

    def noting(cursor: sqlite3.Cursor, row: Any) -> sqlite3.Row:
        read.append(row)
        return sqlite3.Row(cursor, row)

    usual, report.conn.row_factory = report.conn.row_factory, noting
    try:
        return ask(report.conn, report.scan_id, *of), len(read)
    finally:
        report.conn.row_factory = usual


def test_an_elements_code_is_read_only_where_two_have_one_locator(report: _Report) -> None:
    """Each load of the Issues page asks which answers say the same. It read the code of
    every element with an answer: 0.7 seconds with 145,000 of them (2026-12-24)."""
    home = report.page("Home")
    flagged = [report.flag(home, words) for words in "ABC"]
    without_answers = _reading(report, repeat_groups.doubles)
    first, *_ = (report.save(home, [one], "report").id for one in flagged)
    assert _reading(report, repeat_groups.doubles) == without_answers
    again = report.save(home, [second_result(report.conn, flagged[0])], "report").id
    assert _reading(report, repeat_groups.doubles) == ({again: first}, without_answers[1] + 2)


def test_the_list_reads_only_the_answers_about_its_issue_type(report: _Report) -> None:
    """The inspector asks for it again after each answer. It read every answer of
    the report, which took 48 ms with 10,000 of them (2026-12-24)."""
    home = report.page("Home")
    first, second = report.flag(home, "A"), report.flag(home, "B")
    report.save(home, [first], "report", include=[second])

    def rows_read() -> int:
        [problem], rows = _reading(report, confirmed_problems, CONTRAST)
        assert problem.repeats == {home: 1}
        return rows

    few = rows_read()
    for decision in ("report", "repeat", "not_a_problem"):
        report.save(home, [report.flag(home, "C", rule="region", message="Out")], decision)
    report.save(home, [report.flag(home, "D")], "not_a_problem")
    assert rows_read() == few


def test_the_list_starts_with_what_a_page_most_likely_repeats(report: _Report) -> None:
    """The inspector shows only its start when it is very long. A repeat on the page
    still has to say what it repeats, however old that problem is."""
    home, about, news = (report.page(title) for title in ("Home", "About", "News"))
    first = report.save(home, [report.flag(home, "First")], "report").id
    for words in ("Second", "Third", "Fourth", "Fifth"):
        include = [report.flag(home, "Again")] if words == "Second" else []
        report.save(home, [report.flag(home, words)], "report", include=include)
    report.save(about, [report.flag(about, "Menu")], "repeat", repeat_of=first)
    report.save(news, [report.flag(news, "Own")], "report")

    def order(page_id: int) -> list[str]:
        return [one.words for one in likeliest_first(_listed(report), page_id)]

    assert order(about) == ["First", "Second", "Own", "Fifth", "Fourth", "Third"]
    assert order(news) == ["Own", "Second", "First", "Fifth", "Fourth", "Third"]
    assert order(home) == ["Second", "First", "Fifth", "Fourth", "Third", "Own"]


@pytest.mark.parametrize("state", ["missing", "before 0033"])
def test_the_list_is_empty_in_a_database_from_before_these_answers(
    report: _Report, state: str
) -> None:
    home = report.page("Home")
    report.save(home, [report.flag(home, "Partners")], "report")
    if state == "missing":
        report.conn.execute("DROP TABLE occurrence_reviews")
    else:
        report.conn.executescript((MIGRATIONS / "0033_review_decision.rollback.sql").read_text())
    assert confirmed_problems(report.conn, report.scan_id, CONTRAST) == []


def test_a_list_that_cannot_be_read_now_is_an_error(report: _Report) -> None:
    """It was an empty one, which says that nobody has confirmed anything (2026-12-24)."""
    home = report.page("Home")
    report.save(home, [report.flag(home, "Partners")], "report")
    # Every query stops, as at a lock that lasts, or a disk that fails.
    report.conn.set_progress_handler(lambda: 1, 1)
    with pytest.raises(sqlite3.OperationalError):
        confirmed_problems(report.conn, report.scan_id, CONTRAST)


def test_answers_from_before_0056_still_show_and_count(report: _Report) -> None:
    """``make run`` applies no migration. Until somebody did, every answer was hidden,
    and the Excel files had no confirmed problem (2026-12-24)."""
    home = report.page("Home")
    problem, repeat, fine = (report.flag(home, words) for words in ("Partners", "Rotary", "Leo"))
    report.save(home, [problem], "report", notes="Too pale.", title="Names", include=[repeat])
    report.save(home, [fine], "not_a_problem")
    report.conn.executescript((MIGRATIONS / "0056_repeat_groups.rollback.sql").read_text())

    assert report.answers() == {
        problem: ("report", None),
        repeat: ("repeat", None),
        fine: ("not_a_problem", None),
    }
    assert report.notes()[problem] == "Too pale."
    evidence = evaluation.get_page_evidence(report.conn, scan_id=report.scan_id, page_id=home)
    assert evidence is not None
    assert [one["review"]["decision"] for one in evidence["a11y_findings"]] == [
        "report",
        "repeat",
        "not_a_problem",
    ]
    [listed] = _listed(report)
    assert (listed.title, listed.words, listed.repeats) == ("", "Partners", {})
    rows = issues.list_issues(report.conn, report.scan_id)
    counts = issues.review_counts(report.conn, report.scan_id, rows)
    assert counts == {"to_report": 1, "repeats": 1, "not_checked": 0}


# --- Saving an answer with its repeats -------------------------------------------


def test_one_yes_can_include_others_as_its_repeats(report: _Report) -> None:
    home = report.page("Home")
    first, second, third, fourth = (report.flag(home, words) for words in "ABCD")

    saved = report.save(home, [first], "report", notes="Too pale.", include=[second, third])

    assert (saved.decision, saved.repeat_of, saved.notes) == ("report", None, "Too pale.")
    assert saved.kept == ()
    assert report.answers() == {
        first: ("report", None),
        second: ("repeat", saved.id),
        third: ("repeat", saved.id),
    }
    # The notes are about the element they were written for.
    reviews = reviews_for_scan(report.conn, report.scan_id).findings
    assert [reviews[one].notes for one in (first, second, third)] == ["Too pale.", "", ""]
    assert [
        (one.a11y_finding_id, one.before.decision, one.after.decision, one.after.repeat_of)
        for one in saved.changed
    ] == [
        (first, None, "report", None),
        (second, None, "repeat", saved.id),
        (third, None, "repeat", saved.id),
    ]
    assert fourth not in report.answers()


def test_an_included_element_repeats_the_problem_of_its_kind(report: _Report) -> None:
    """An element can be two problems. One like it is a repeat of both, and was a
    repeat of the first one twice (2026-12-24)."""
    home, on_white = report.page("Home"), _contrast(background="#ffffff")
    first, like_it = report.flag(home, "A"), report.flag(home, "B", message=on_white)
    here = [first, second_result(report.conn, first, failure_summary=on_white)]
    # A check can give the two in another order.
    there = [like_it, second_result(report.conn, like_it, failure_summary=_contrast())]
    darker = report.flag(home, "C", message=_contrast(text="#767676"))
    report.save(home, here, "report", include=[*there, darker])
    assert report.answers() == {
        here[0]: ("report", None),
        here[1]: ("report", None),
        there[0]: ("repeat", report.problem(here[1])),
        there[1]: ("repeat", report.problem(here[0])),
        # Of neither kind, so it goes with the first.
        darker: ("repeat", report.problem(here[0])),
    }


def test_a_repeat_of_an_element_with_two_problems_is_of_the_one_of_its_kind(
    report: _Report,
) -> None:
    """Grey and yellow words in one paragraph are one element in the inspector. What
    repeated it was all of the grey ones, so it went where they went (2026-12-24)."""
    home = report.page("Home")

    def paragraph(words: str) -> list[int]:
        both = (_contrast(text=color) for color in ("#a89b86", "#ffcc00"))
        return [report.flag(home, words, message=message) for message in both]

    here, again = paragraph("A"), paragraph("B")
    blue = report.flag(home, "C", message=_contrast(text="#99ccff"))
    report.save(home, here, "report")
    grey, yellow = (report.problem(one) for one in here)
    report.save(home, again, "repeat", repeat_of=[yellow, grey], include=[blue])
    assert report.answers() == {
        here[0]: ("report", None),
        here[1]: ("report", None),
        again[0]: ("repeat", grey),
        again[1]: ("repeat", yellow),
        # Of neither kind, so it goes with the older one.
        blue: ("repeat", grey),
    }
    # One that another window took back is passed over, while the other is still there.
    report.save(home, here[:1], None)
    report.save(home, [blue], "repeat", repeat_of=[grey, yellow])
    assert report.answers()[blue] == ("repeat", yellow)


@pytest.mark.parametrize("named", [0, 1])
def test_one_number_is_enough_for_an_element_with_two_problems(report: _Report, named: int) -> None:
    """A list shows them as one, by the first number, and ``--repeat-of`` takes one. So
    the yellow words of a repeat went with the grey ones, and stayed there when the
    yellow problem was taken back (2026-12-24)."""
    home, about, yellow = report.page("Home"), report.page("About"), _contrast(text="#ffcc00")

    def paragraph(page: int, words: str) -> list[int]:
        grey = report.flag(page, words)
        return [grey, second_result(report.conn, grey, failure_summary=yellow)]

    here, again = paragraph(home, "A"), paragraph(about, "B")
    blue = report.flag(about, "C", message=_contrast(text="#99ccff"))
    report.save(home, here, "report")
    numbers = [report.problem(one) for one in here]
    report.save(about, [*again, blue], "repeat", repeat_of=numbers[named])
    said = report.answers()
    assert [said[one] for one in again] == [("repeat", number) for number in numbers]
    # Of neither kind, so it goes with the one that was named.
    assert said[blue] == ("repeat", numbers[named])
    with pytest.raises(ReviewError, match="a repeat of itself"):
        report.save(home, [here[1 - named]], "repeat", repeat_of=numbers[named])

    # Only what is on that element. This one is yellow too, and nobody named it.
    alone, other = report.flag(home, "D"), report.flag(home, "E", message=yellow)
    for one in (alone, other):
        report.save(home, [one], "report")
    report.save(about, again, "repeat", repeat_of=report.problem(alone))
    assert {report.answers()[one] for one in again} == {("repeat", report.problem(alone))}


def test_a_repeat_can_include_others_too(report: _Report) -> None:
    home = report.page("Home")
    first, second, third = (report.flag(home, words) for words in "ABC")
    problem = report.save(home, [first], "report").id
    report.save(home, [second], "repeat", repeat_of=problem, include=[third])
    assert report.answers() == {
        first: ("report", None),
        second: ("repeat", problem),
        third: ("repeat", problem),
    }


def test_a_repeat_can_be_of_a_problem_on_another_page(report: _Report) -> None:
    home, about = report.page("Home"), report.page("About")
    menu, again = report.flag(home, "Menu"), report.flag(about, "Menu")
    problem = report.save(home, [menu], "report").id
    saved = report.save(about, [again], "repeat", repeat_of=problem)
    assert (saved.decision, saved.repeat_of) == ("repeat", problem)


def test_an_answer_someone_gave_is_never_overwritten_by_including_it(report: _Report) -> None:
    """The page can be older than the answer: another window, or a list."""
    home = report.page("Home")
    first, confirmed, rejected, noted = (report.flag(home, words) for words in "ABCD")
    other = report.save(home, [confirmed], "report").id
    report.save(home, [rejected], "not_a_problem")
    report.save(home, [noted], KEEP, notes="Look at this one again.")

    saved = report.save(home, [first], "report", include=[confirmed, rejected, noted])

    assert report.answers() == {
        first: ("report", None),
        confirmed: ("report", None),
        rejected: ("not_a_problem", None),
        noted: ("repeat", saved.id),  # Notes are no answer, and they stay.
    }
    assert report.problem(confirmed) == other
    reviews = reviews_for_scan(report.conn, report.scan_id).findings
    assert reviews[noted].notes == "Look at this one again."
    # The page did not know of these two answers, so it is told.
    assert {one.a11y_finding_id: one.decision for one in saved.kept} == {
        confirmed: "report",
        rejected: "not_a_problem",
    }
    assert [one.a11y_finding_id for one in saved.named] == [first]


def test_an_element_with_an_answer_to_a_part_of_it_is_not_included(report: _Report) -> None:
    """A list can answer for one of its two results. The other was made a repeat beside
    it, so one element was a repeat and "not a problem" (2026-12-24)."""
    home = report.page("Home")
    first, second, third = (report.flag(home, words) for words in "ABC")
    both = [second, second_result(report.conn, second)]
    report.set_status(both[1], "false_positive")

    saved = report.save(home, [first], "report", include=[both, third])

    assert report.answers() == {
        first: ("report", None),
        both[1]: ("not_a_problem", None),
        third: ("repeat", saved.id),
    }
    assert [one.a11y_finding_id for one in saved.kept] == [both[1]]


def test_a_repeat_of_no_problem_in_particular_is_still_one(report: _Report) -> None:
    """Every repeat from before 2026-12-23, and one the axcess command saves without."""
    home = report.page("Home")
    first, second = report.flag(home, "A"), report.flag(home, "B")
    report.save(home, [first], "report")
    saved = report.save(home, [second], "repeat")
    assert (saved.decision, saved.repeat_of) == ("repeat", None)
    # It belongs to no problem, so it stays when that one goes.
    report.save(home, [first], "not_a_problem")
    assert report.answers() == {first: ("not_a_problem", None), second: ("repeat", None)}


def test_another_issue_type_on_the_same_element_repeats_nothing(report: _Report) -> None:
    """One element can break two rules. A repeat of a contrast problem is about contrast."""
    home = report.page("Home")
    pale, unnamed = report.flag(home, "A"), report.flag(home, "A", rule="region", message="Out")
    problem = report.save(home, [report.flag(home, "B")], "report").id
    report.save(home, [pale, unnamed], "repeat", repeat_of=problem)
    assert (report.answers()[pale], report.answers()[unnamed]) == (
        ("repeat", problem),
        ("repeat", None),
    )


def test_an_image_in_another_place_can_be_the_repeat(tmp_db: sqlite3.Connection) -> None:
    scan_id = seed_rich_scan(tmp_db)
    (home, first), (about, second) = tmp_db.execute(
        "SELECT pi.page_id, pi.id FROM page_images pi JOIN images i ON i.id = pi.image_id "
        "JOIN pages p ON p.id = pi.page_id "
        "WHERE p.scan_id = ? AND i.src_url_canonical LIKE '%/banner.png' ORDER BY pi.id",
        (scan_id,),
    ).fetchall()

    def save(page_id: int, place: int, decision: Decision | None, **more: Any) -> int:
        named: dict[str, Any] = {"page_id": page_id, "page_image_ids": [place], **more}
        nothing: dict[str, Any] = {"a11y_finding_ids": [], "notes": None}
        return save_review(tmp_db, scan_id=scan_id, decision=decision, **nothing, **named).id

    problem = save(home, first, "report", title="Banner")
    save(about, second, "repeat", repeat_of=problem)
    problems = confirmed_problems(tmp_db, scan_id, "image:essential_missing")
    [listed] = with_words(tmp_db, scan_id, problems)
    assert (listed.title, listed.words) == ("Banner", "BUY WIDGETS NOW")
    assert (listed.page_image_ids, listed.a11y_finding_ids) == ((first,), ())
    assert listed.repeats == {about: 1}
    # The same file, so the repeat finds nothing else to be the same as.
    save(home, first, None)
    images = reviews_for_scan(tmp_db, scan_id).images
    assert (images[second].decision, images[second].repeat_of) == (None, None)
    # Unless it is confirmed in a third place, beside another image.
    third = tmp_db.execute(
        "INSERT INTO page_images (page_id, image_id, position) "
        "SELECT page_id, image_id, position + 100 FROM page_images WHERE id = ?",
        (first,),
    ).lastrowid
    [other_image] = tmp_db.execute(
        "SELECT pi.id FROM page_images pi JOIN page_images one ON one.id = ? "
        "WHERE pi.page_id = one.page_id AND pi.image_id <> one.image_id LIMIT 1",
        (first,),
    ).fetchone()
    assert third is not None
    save(home, other_image, "report")
    there = save(home, third, "report")
    save(home, first, "report")
    save(about, second, "repeat", repeat_of=problem)
    save(home, first, "not_a_problem")
    images = reviews_for_scan(tmp_db, scan_id).images
    assert (images[second].decision, images[second].repeat_of) == ("repeat", there)


def test_what_cannot_be_saved_changes_nothing(tmp_db: sqlite3.Connection) -> None:
    report, other = _Report(tmp_db), _Report(tmp_db, "https://b.test/")
    home, about = report.page("Home"), report.page("About")
    first, second, third = (report.flag(home, words) for words in "ABC")
    elsewhere = report.flag(about, "D")
    outside = report.flag(home, "E", rule="region", message="Out")
    problem = report.save(home, [first], "report", include=[second]).id
    a_repeat = reviews_for_scan(tmp_db, report.scan_id).findings[second].id
    their_page = other.page("Home")
    theirs = other.flag(their_page, "F")

    def refused(message: str, *args: Any, on: _Report = report, **more: Any) -> None:
        before = report.answers(), other.answers()
        with pytest.raises(ReviewError, match=message):
            on.save(*args, **more)
        assert (report.answers(), other.answers()) == before

    confirmed = "must be of a confirmed problem in this report"
    refused(confirmed, their_page, [theirs], "repeat", on=other, repeat_of=problem)
    refused(confirmed, home, [third], "repeat", repeat_of=a_repeat)
    refused(confirmed, home, [third], "repeat", repeat_of=9999)
    refused("a repeat of itself", home, [first], "repeat", repeat_of=problem)
    refused("the same issue type", home, [outside], "repeat", repeat_of=problem)
    # Nobody looked at what is included. As a repeat of nothing it left the
    # reports, though it is of another issue type (2026-12-24).
    refused("the same issue type", home, [third], "report", include=[outside])
    refused("the same issue type", home, [third], "repeat", repeat_of=problem, include=[outside])
    refused("the same issue type", home, [third], "repeat", include=[outside])
    refused("Only a repeat can name", home, [third], "report", repeat_of=problem)
    refused("Only a repeat can name", home, [third], KEEP, notes="x", repeat_of=problem)
    refused("can include repeats", home, [third], "not_a_problem", include=[second])
    refused("can include repeats", home, [third], None, include=[second])
    refused("an answer, a title or issue notes", home, [third], KEEP)
    refused("not on this page", home, [third], "report", include=[elsewhere])
    refused("Only a confirmed problem has a title", home, [third], KEEP, title="Pale")
    refused("Only a confirmed problem has a title", home, [third], "repeat", title="Pale")
    refused("at most 60", home, [first], KEEP, title="x" * (MAX_TITLE_LENGTH + 1))
    many = range(10_000, 10_001 + MAX_REPEATS_PER_SAVE)
    refused("at most 500 repeats", home, [third], "report", include=many)
    with pytest.raises(ReviewScopeError):
        report.save(home, [third], "report", include=[theirs])


def test_a_save_says_how_each_occurrence_it_names_is_stored_now(report: _Report) -> None:
    """Each confirmed problem has a number of its own, for its repeats to name."""
    home = report.page("Home")
    first, second = report.flag(home, "A"), report.flag(home, "B")
    outside = report.flag(home, "C", rule="region", message="Outside any landmark")

    saved = report.save(home, [second, first], "report", title="Names")
    assert {one.a11y_finding_id: one.id for one in saved.named} == {
        first: report.problem(first),
        second: report.problem(second),
    }
    assert {(one.decision, one.title, one.page_image_id) for one in saved.named} == {
        ("report", "Names", None)
    }
    # Given again, in another window: nothing changes, and it still says all of it.
    again = report.save(home, [first, second], "report")
    assert (again.changed, {one.id for one in again.named}) == ((), {one.id for one in saved.named})
    # They can differ: one of another issue type repeats no problem in particular.
    third = report.flag(home, "D")
    problem = report.problem(first)
    saved = report.save(home, [third, outside], "repeat", repeat_of=problem)
    assert {one.a11y_finding_id: one.repeat_of for one in saved.named} == {
        third: problem,
        outside: None,
    }


def test_a_save_reads_no_more_in_a_report_with_more_answers(report: _Report) -> None:
    """A scan waits while a save runs, and a report can hold thousands of answers. Of
    those it reads the ones on the problem's own page (``on_their_elements``)."""
    home, about = report.page("Home"), report.page("About")
    problem = report.save(home, [report.flag(home, "A")], "report").id

    def steps(occurrence: int) -> int:
        """How much work SQLite did for one answer."""
        done: list[None] = []
        report.conn.set_progress_handler(lambda: done.append(None), 20)
        try:
            report.save(home, [occurrence], "repeat", repeat_of=problem)
        finally:
            report.conn.set_progress_handler(None, 0)
        return len(done)

    few = steps(report.flag(home, "B"))
    for _ in range(200):
        report.save(about, [report.flag(about, "More")], "report")
    assert steps(report.flag(home, "C")) < few * 1.5


def test_a_save_reads_no_saved_copy_of_a_page(report: _Report) -> None:
    """Only a name takes one, and a save names nothing. With a confirmed problem on
    each of 400 pages, a scan waited half a second for one answer (2026-12-24)."""

    def reads_a_copy(work: Callable[[], object]) -> bool:
        queries: list[str] = []
        report.conn.set_trace_callback(queries.append)
        try:
            work()
        finally:
            report.conn.set_trace_callback(None)
        return any("rendered_html" in query for query in queries)

    home, about = report.page("Home"), report.page("About")
    first, second = (report.flag(home, words) for words in "AB")
    report.save(about, [report.flag(about, "C")], "report")
    saves: list[SavedReview] = []
    for decision, include in (("report", [second]), ("not_a_problem", [])):
        more = {"decision": decision, "include": include}
        assert not reads_a_copy(lambda more=more: saves.append(report.save(home, [first], **more)))
    assert not reads_a_copy(lambda: report.undo(saves[-1].changed))
    # Nor does finding the problems, which reads the answers about every image. Only
    # the words of the ones that a list shows take their pages.
    found: list[ConfirmedProblem] = []
    assert not reads_a_copy(
        lambda: found.extend(confirmed_problems(report.conn, report.scan_id, CONTRAST))
    )
    assert found
    assert reads_a_copy(lambda: with_words(report.conn, report.scan_id, found))


def test_repeats_look_for_a_place_only_among_the_same_check(
    report: _Report, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What kind a problem is takes reading its element's code. It was read for
    every confirmed problem of the report, which took 50 ms with 5,000 of them
    (2026-12-23)."""
    home = report.page("Home")
    first, second, other = (report.flag(home, words) for words in "ABC")
    outside = report.flag(home, "D", rule="region", message="Outside any landmark")
    report.save(home, [first], "report", include=[second])
    there = report.save(home, [other], "report").id
    report.save(home, [outside], "report")

    read: list[int] = []

    def noting(*args: Any, finding_ids: list[int], **named: Any) -> Any:
        read.extend(finding_ids)
        return repeat_groups.load_facts(*args, finding_ids=finding_ids, **named)

    monkeypatch.setattr(occurrence_reviews, "load_facts", noting)
    report.save(home, [first], None)
    assert set(read) == {second, other}
    assert report.answers()[second] == ("repeat", there)


# --- Its title -------------------------------------------------------------------


def test_a_title_is_a_persons_words_on_one_line(report: _Report) -> None:
    home = report.page("Home")
    first = report.flag(home, "Partners")
    saved = report.save(home, [first], "report", title="  Names  of\npartners ")
    assert saved.title == "Names of partners"
    # Saved alone, as the inspector does while a person types.
    saved = report.save(home, [first], KEEP, title="Names")
    assert (saved.decision, saved.title) == ("report", "Names")
    assert [(one.before.title, one.after.title) for one in saved.changed] == [
        ("Names of partners", "Names")
    ]
    # Emptied, and the element's own words stand in for it again.
    assert report.save(home, [first], KEEP, title=" ").title == ""
    [problem] = _listed(report)
    assert (problem.title, problem.words) == ("", "Partners")


def test_a_title_is_redacted_as_notes_are(report: _Report) -> None:
    """It goes into a file for a vendor."""
    home = report.page("Home")
    first = report.flag(home, "A")
    saved = report.save(home, [first], "report", title="Ask jo@example.org")
    assert "jo@example.org" not in saved.title
    assert saved.title == report.conn.execute("SELECT title FROM occurrence_reviews").fetchone()[0]
    # A header is one only where a line starts, so it is looked for before the lines
    # become one. It was stored (2026-12-24).
    for end in ("\n", "\r\n", "\r", "\u2028"):
        pasted = f"Menu{end}Authorization: Basic c2VjcmV0"
        title = report.save(home, [first], KEEP, title=pasted).title
        assert title.startswith("Menu Authorization: ")
        assert "c2VjcmV0" not in title
    # And after: a number can go on in the next line.
    assert "4567" not in report.save(home, [first], KEEP, title="Call 555 123\n4567").title


@pytest.mark.parametrize(
    "header",
    [
        "Authorization: Basic ",
        "proxy-authorization: Digest ",
        "Cookie: sid=",
        "Set-Cookie: sid=",
        "X-Api-Key: ",
        "x-auth-token=",
        "X-CSRF-Token : ",
    ],
)
def test_a_header_inside_a_title_is_redacted_too(report: _Report, header: str) -> None:
    """The field for a title is one line: a browser puts the lines of pasted text
    together, so a header among them was no longer at a line's start (2026-12-24)."""
    home = report.page("Home")
    saved = report.save(home, [report.flag(home, "A")], "report", title=f"Menu {header}c2VjcmV0")
    assert saved.title.startswith("Menu ")
    assert "c2VjcmV0" not in saved.title


@pytest.mark.parametrize(
    "title",
    [
        "Sign-in form, password: no label",
        "Search token: grey text",
        "Cookie notice: grey text",
        "Accept cookies: button has no name",
        "Authorization form, 2 fields",
    ],
)
def test_a_title_can_name_what_is_not_a_header(report: _Report, title: str) -> None:
    home = report.page("Home")
    assert report.save(home, [report.flag(home, "A")], "report", title=title).title == title


def test_a_title_waits_for_the_problem_to_be_confirmed_again(report: _Report) -> None:
    """A person who takes an answer back and gives it again typed the title once."""
    home = report.page("Home")
    first = report.flag(home, "Partners")
    report.save(home, [first], "report", title="Names")
    report.save(home, [first], None)
    assert report.save(home, [first], "report").title == "Names"


def test_notes_alone_change_no_answer(report: _Report) -> None:
    home = report.page("Home")
    first, second = report.flag(home, "A"), report.flag(home, "B")
    report.save(home, [first], "report", title="Names", include=[second])
    before = report.answers()
    saved = report.save(home, [first], KEEP, notes="Paler still.")
    assert (saved.title, saved.notes) == ("Names", "Paler still.")
    [changed] = saved.changed
    assert changed.before.notes == ""
    assert changed.after == replace(changed.before, notes="Paler still.")
    assert report.answers() == before


def test_a_save_tells_only_the_notes_that_it_changed(report: _Report) -> None:
    """Taking a problem back changes each of its repeats, and never their notes. All of
    those were in the answer, twice: 4 MB for 500 repeats (2026-12-24)."""
    home = report.page("Home")
    first, second = report.flag(home, "A"), report.flag(home, "B")
    problem = report.save(home, [first], "report", notes="Too pale.").id
    report.save(home, [second], "repeat", repeat_of=problem, notes="Look again.")
    before = report.answers(), report.notes()

    def told(changed: Collection[ReviewChange]) -> dict[int | None, tuple[str | None, str | None]]:
        return {one.a11y_finding_id: (one.before.notes, one.after.notes) for one in changed}

    for notes, was, back in (
        (None, (None, None), (None, None)),
        ("It is a logo.", ("Too pale.", "It is a logo."), ("It is a logo.", "Too pale.")),
    ):
        saved = report.save(home, [first], "not_a_problem", notes=notes)
        assert told(saved.changed) == {first: was, second: (None, None)}
        undone = report.undo(saved.changed)
        assert told(undone.changed) == {first: back, second: (None, None)}
        assert (report.answers(), report.notes()) == before


# --- What becomes of the repeats when the answer changes ---------------------------


@pytest.mark.parametrize("answer", ["not_a_problem", None])
def test_repeats_of_what_is_no_problem_are_back_to_check(
    report: _Report, answer: Decision | None
) -> None:
    """A report must not count repeats of a problem that is not in it."""
    home, about = report.page("Home"), report.page("About")
    first, second, other = (report.flag(home, words) for words in "ABC")
    menu = report.flag(about, "A")
    white = report.flag(home, "W", message=_contrast(background="#ffffff"))
    problem = report.save(home, [first], "report", include=[second]).id
    report.save(about, [menu], "repeat", repeat_of=problem)
    # Another problem, of another kind: nothing moves to it.
    another = report.save(home, [white], "report", include=[other]).id

    saved = report.save(home, [first], answer)

    left = {first: (answer, None)} if answer else {}
    assert report.answers() == {**left, white: ("report", None), other: ("repeat", another)}
    # The save says so, with what each one was, on both pages.
    assert [
        (one.page_id, one.a11y_finding_id, one.before.decision, one.before.repeat_of)
        for one in saved.changed
    ] == [
        (home, first, "report", None),
        (home, second, "repeat", problem),
        (about, menu, "repeat", problem),
    ]
    assert [one.after.decision for one in saved.changed] == [answer, None, None]


def test_repeats_move_to_a_problem_of_their_kind_the_same_page_first(report: _Report) -> None:
    home, about = report.page("Home"), report.page("About")
    menu = report.flag(about, "Menu")
    first, second, third = (report.flag(home, words) for words in "ABC")
    elsewhere = report.save(about, [menu], "report").id
    report.save(home, [first], "report", include=[second])
    here = report.save(home, [third], "report").id

    report.save(home, [first], None)
    assert report.answers()[second] == ("repeat", here)
    # With none left on the page, they go to the one on the other page.
    report.save(home, [third], "not_a_problem")
    assert report.answers()[second] == ("repeat", elsewhere)


def test_a_repeat_goes_on_to_a_problem_of_its_own_kind(report: _Report) -> None:
    """A person can call yellow words a repeat of grey ones. They went on to another
    grey problem, which nobody had said (2026-12-24)."""
    home = report.page("Home")
    first, second, other = (report.flag(home, words) for words in "ABC")
    yellow, like_it = (
        report.flag(home, words, message=_contrast(text="#ffcc00")) for words in "DE"
    )
    problem = report.save(home, [first], "report").id
    report.save(home, [second, yellow], "repeat", repeat_of=problem)
    there = report.save(home, [other], "report").id

    taken_back = report.save(home, [first], None)
    assert report.answers() == {second: ("repeat", there), other: ("report", None)}
    # With yellow words confirmed too, it has a place.
    report.undo(taken_back.changed)
    pale = report.save(home, [like_it], "report").id
    report.save(home, [first], None)
    assert (report.answers()[second], report.answers()[yellow]) == (
        ("repeat", there),
        ("repeat", pale),
    )


def test_a_problem_that_becomes_a_repeat_takes_its_repeats_with_it(report: _Report) -> None:
    home = report.page("Home")
    first, second, third = (report.flag(home, words) for words in "ABC")
    kept = report.save(home, [first], "report").id
    report.save(home, [second], "report", title="Names", include=[third])

    report.save(home, [second], "repeat", repeat_of=kept)

    assert report.answers() == {
        first: ("report", None),
        second: ("repeat", kept),
        third: ("repeat", kept),
    }
    [problem] = confirmed_problems(report.conn, report.scan_id, CONTRAST)
    assert problem.repeats == {home: 2}


def test_a_save_counts_the_elements_that_followed_a_problem(report: _Report) -> None:
    """One with two results was two repeats, on another page and for the axcess
    command (2026-12-24)."""
    home, about = report.page("Home"), report.page("About")
    first, second = report.flag(home, "A"), report.flag(home, "B")
    menu = report.flag(about, "Menu")
    saved = report.save(home, [first], "report", include=[second])
    assert saved.moved == ()
    report.save(about, [menu, second_result(report.conn, menu)], "repeat", repeat_of=saved.id)

    back = report.save(home, [first], None)
    assert back.moved == (MovedRepeats(decision=None, repeat_of=None, elements=2),)
    report.undo(back.changed)
    other = report.save(home, [report.flag(home, "C")], "report").id
    went = MovedRepeats(decision="repeat", repeat_of=other, elements=2)
    for answer in ("not_a_problem", None):
        moved = report.save(home, [first], answer)
        assert moved.moved == (went,)
        report.undo(moved.changed)
    # It becomes a repeat itself, of that one or of none: they go where it goes.
    moved = report.save(home, [first], "repeat", repeat_of=other)
    assert moved.moved == (went,)
    report.undo(moved.changed)
    assert report.save(home, [first], "repeat").moved == (replace(went, repeat_of=None),)


def test_an_element_counts_once_wherever_its_results_go(report: _Report) -> None:
    """Each result went to the one of its own kind, which are two reviews of one
    confirmed element. The save said two repeats, and the list one (2026-12-24)."""
    home = report.page("Home")

    def twice(words: str) -> list[int]:
        on_navy = _contrast(background="#00274c")
        first = report.flag(home, words)
        return [first, second_result(report.conn, first, failure_summary=on_navy)]

    first, other, again = twice("A"), twice("B"), twice("C")
    there = report.save(home, other, "report").id
    report.save(home, first, "report", include=again)
    went = (MovedRepeats(decision="repeat", repeat_of=there, elements=1),)
    saved = report.save(home, first, "not_a_problem")
    answers = report.answers()
    assert answers[again[0]] != answers[again[1]]
    assert saved.moved == went
    [problem] = confirmed_problems(report.conn, report.scan_id, CONTRAST)
    assert (problem.review_id, problem.repeats) == (there, {home: 1})
    # With no place for one of them, a person has to look at the element again.
    report.undo(saved.changed)
    report.save(home, other[1:], None)
    saved = report.save(home, first, "not_a_problem")
    assert again[1] not in report.answers()
    assert saved.moved == (MovedRepeats(decision=None, repeat_of=None, elements=1),)
    # And it can repeat two elements. The first says where it went.
    report.undo(saved.changed)
    report.save(home, twice("D")[1:], "report")
    assert report.save(home, first, "not_a_problem").moved == went


def test_the_repeats_of_an_element_that_is_two_problems_are_counted_for_each(
    report: _Report,
) -> None:
    home = report.page("Home")
    first, pale = report.flag(home, "A"), report.flag(home, "B")
    white = report.flag(home, "C", message=_contrast(background="#ffffff"))
    here = [
        first,
        second_result(report.conn, first, failure_summary=_contrast(background="#ffffff")),
    ]
    report.save(home, here, "report")
    for repeat, problem in ((pale, here[0]), (white, here[1])):
        report.save(home, [repeat], "repeat", repeat_of=report.problem(problem))
    # The one kind has another problem to go to, and the other has none.
    other = report.save(home, [report.flag(home, "D")], "report").id
    assert report.save(home, here, "not_a_problem").moved == (
        MovedRepeats(decision="repeat", repeat_of=other, elements=1),
        MovedRepeats(decision=None, repeat_of=None, elements=1),
    )


def test_not_a_problem_in_a_list_moves_the_repeats_on_too(report: _Report) -> None:
    home = report.page("Home")
    first, second, third = (report.flag(home, words) for words in "ABC")
    report.save(home, [first], "report", include=[second])
    other = report.save(home, [third], "report").id

    report.set_status(first, "false_positive")
    assert report.answers()[second] == ("repeat", other)
    report.set_status(third, "false_positive")
    assert report.answers() == {first: ("not_a_problem", None), third: ("not_a_problem", None)}


def test_a_list_can_take_back_many_problems_at_once(report: _Report) -> None:
    """A running scan waits until all their repeats have a place. Each problem looked
    through all the others for itself, which took 3 seconds for 1,000 (2026-12-24)."""
    home = report.page("Home")
    there = report.save(home, [report.flag(home, "A")], "report").id

    def writes(count: int) -> int:
        """How often a list that takes back this many moves their repeats on."""
        problems, repeats = ([report.flag(home, "B") for _ in range(count)] for _ in range(2))
        for problem, repeat in zip(problems, repeats, strict=True):
            report.save(home, [problem], "report", include=[repeat])
        queries: list[str] = []
        report.conn.set_trace_callback(queries.append)
        try:
            set_status(
                report.conn,
                table="page_a11y_findings",
                finding_ids=problems,
                status="false_positive",
                rationale="Looked at in a list.",
            )
        finally:
            report.conn.set_trace_callback(None)
        assert {report.answers()[one] for one in repeats} == {("repeat", there)}
        return sum("UPDATE occurrence_reviews" in query for query in queries)

    assert writes(12) == writes(2)


@pytest.mark.parametrize(
    ("pipeline", "rule", "outcome"),
    [
        ("axe", "color-contrast", "cant_tell"),
        ("alfa", "sia-r69", "cant_tell"),
        ("forms", RULE_UNCLEAR, "failed"),
        ("forms", RULE_LEGACY, "failed"),
    ],
)
def test_repeats_stay_to_check_where_the_check_could_not_tell(
    report: _Report, pipeline: str, rule: str, outcome: str
) -> None:
    """Text over two pictures is the same message, and says nothing of whether
    both are hard to read. Only a person says that one repeats the other. The form
    error check says it with a rule of its own, and its repeats moved (2026-12-24)."""
    home = report.page("Home")
    over = "Element's background color could not be determined due to a background image"
    first, second, third = (
        report.flag(home, words, message=over, pipeline=pipeline, rule=rule) for words in "ABC"
    )
    report.conn.execute("UPDATE page_a11y_findings SET engine_outcome = ?", (outcome,))
    assert len(set(report.kinds(first, second, third))) == 1
    report.save(home, [first], "report", include=[second])
    other = report.save(home, [third], "report").id

    taken_back = report.save(home, [first], None)
    assert report.answers() == {third: ("report", None)}
    report.undo(taken_back.changed)
    # A person says that all of them are the same as the third.
    report.save(home, [first], "repeat", repeat_of=other)
    assert report.answers() == {
        first: ("repeat", other),
        second: ("repeat", other),
        third: ("report", None),
    }


# --- Undo ------------------------------------------------------------------------


def test_an_undo_puts_back_all_that_a_save_changed(report: _Report) -> None:
    """The answer, its status and notes, and the repeats that moved, on every page."""
    home, about = report.page("Home"), report.page("About")
    first, second = report.flag(home, "A"), report.flag(home, "B")
    menu = report.flag(about, "A")
    problem = report.save(
        home, [first], "report", title="Names", notes="Mine.", include=[second]
    ).id
    report.save(about, [menu], "repeat", repeat_of=problem)
    before = report.answers(), report.notes()

    saved = report.save(home, [first], "not_a_problem", notes="It is a logo.")
    assert report.answers() == {first: ("not_a_problem", None)}
    undone = report.undo(saved.changed)

    assert (report.answers(), report.notes()) == before
    assert {(one.page_id, one.a11y_finding_id) for one in undone.changed} == {
        (home, first),
        (home, second),
        (about, menu),
    }
    assert undone.kept == ()
    assert reviews_for_scan(report.conn, report.scan_id).findings[first].title == "Names"
    assert report.status(first) == "new"


def test_an_undo_leaves_every_newer_answer(report: _Report) -> None:
    """Another window confirmed one that this "yes" had included, and gave it a
    repeat of its own. The undo took both back (2026-12-23)."""
    home = report.page("Home")
    first, second, third, fourth = (report.flag(home, words) for words in "ABCD")
    saved = report.save(home, [first], "report", notes="Suggested.", include=[second, third])
    newer = report.save(home, [second], "report").id
    report.save(home, [fourth], "repeat", repeat_of=newer)

    undone = report.undo(saved.changed)

    assert report.answers() == {second: ("report", None), fourth: ("repeat", newer)}
    assert [(one.a11y_finding_id, one.decision) for one in undone.kept] == [(second, "report")]
    assert {one.a11y_finding_id for one in undone.changed} == {first, third}
    assert report.notes()[first] == ""


def test_an_undo_leaves_a_newer_answer_that_says_the_same(report: _Report) -> None:
    """Another window took it back, and confirmed it again with a repeat of it.
    The undo took all of that for its own (2026-12-23). The same in a list."""
    home = report.page("Home")
    first, second = report.flag(home, "A"), report.flag(home, "B")
    saved = report.save(home, [first], "report")
    report.save(home, [first], None)
    newer = report.save(home, [first], "report").id
    report.save(home, [second], "repeat", repeat_of=newer)

    undone = report.undo(saved.changed)

    assert report.answers() == {first: ("report", None), second: ("repeat", newer)}
    assert undone.changed == ()
    assert [(one.a11y_finding_id, one.decision) for one in undone.kept] == [(first, "report")]

    saved = report.save(home, [first], "not_a_problem")
    for status in ("new", "false_positive"):
        report.set_status(first, status)
    report.undo(saved.changed)
    assert report.answers()[first] == ("not_a_problem", None)


@pytest.mark.parametrize("statuses", [["remediated"], ["remediated", "new"]])
def test_an_undo_leaves_a_status_set_since(report: _Report, statuses: list[str]) -> None:
    """A "no" is a status too, "Not a problem". A list set "Fixed" after the
    "yes", and the undo wrote "Not a problem" over it (2026-12-24)."""
    home = report.page("Home")
    first, second = report.flag(home, "A"), report.flag(home, "B")
    report.save(home, [first], "not_a_problem")
    saved = report.save(home, [first], "report", include=[second])
    # Nothing newer: the answer is back, and its status with it.
    report.undo(saved.changed)
    assert report.answers() == {first: ("not_a_problem", None)}
    assert report.status(first) == "false_positive"

    saved = report.save(home, [first], "report", include=[second])
    for status in statuses:
        report.set_status(first, status)
    undone = report.undo(saved.changed)
    assert (report.answers(), report.status(first)) == ({first: ("report", None)}, statuses[-1])
    assert [one.a11y_finding_id for one in undone.kept] == [first]
    # The one that it included has no newer one.
    assert [one.a11y_finding_id for one in undone.changed] == [second]


def test_an_undo_that_sets_no_status_works_after_one_is_set(report: _Report) -> None:
    """A fix that is in progress does not say whether the "yes" was right."""
    home = report.page("Home")
    first = report.flag(home, "A")
    saved = report.save(home, [first], "report")
    report.set_status(first, "in_progress")
    assert report.undo(saved.changed).kept == ()
    assert (report.answers(), report.status(first)) == ({}, "in_progress")


def test_an_undo_leaves_the_status_of_an_image_set_since(tmp_db: sqlite3.Connection) -> None:
    """An image has one status, "Not a problem" once each place it is in says so."""
    scan_id = seed_rich_scan(tmp_db)
    [image, finding] = tmp_db.execute(
        "SELECT f.image_id, f.id FROM findings f JOIN images i ON i.id = f.image_id "
        "WHERE f.scan_id = ? AND i.src_url_canonical LIKE '%/banner.png'",
        (scan_id,),
    ).fetchone()
    places = tmp_db.execute(
        "SELECT page_id, id FROM page_images WHERE image_id = ? ORDER BY id", (image,)
    ).fetchall()

    def save(place: tuple[int, int], decision: Decision) -> SavedReview:
        page_id, page_image_id = place
        return save_review(
            tmp_db,
            scan_id=scan_id,
            page_id=page_id,
            a11y_finding_ids=[],
            page_image_ids=[page_image_id],
            decision=decision,
            notes=None,
        )

    def now() -> tuple[str, list[str | None]]:
        images = reviews_for_scan(tmp_db, scan_id).images
        [status] = tmp_db.execute("SELECT status FROM findings WHERE id = ?", (finding,)).fetchone()
        return status, [images[one].decision for _, one in places]

    first = places[0]
    for place in places:
        save(place, "not_a_problem")
    saved = save(first, "report")
    set_status(tmp_db, table="findings", finding_ids=[finding], status="reviewing", rationale=None)
    undone = undo_save(tmp_db, scan_id=scan_id, changed=_to_put_back(saved.changed))
    assert now() == ("reviewing", ["report", "not_a_problem"])
    assert [one.page_image_id for one in undone.kept] == [first[1]]
    # That status is older than this "yes", so the "no" from before it is back.
    save(first, "not_a_problem")
    saved = save(first, "report")
    undo_save(tmp_db, scan_id=scan_id, changed=_to_put_back(saved.changed))
    assert now() == ("false_positive", ["not_a_problem", "not_a_problem"])


def test_an_undo_of_the_same_answer_again_takes_back_only_its_notes(report: _Report) -> None:
    """Another window had confirmed it already, and that answer is not this one's."""
    home = report.page("Home")
    first = report.flag(home, "A")
    report.save(home, [first], "report")
    saved = report.save(home, [first], "report", notes="Suggested.")
    report.undo(saved.changed)
    assert (report.answers(), report.notes()) == ({first: ("report", None)}, {first: ""})


def test_an_undo_leaves_notes_and_a_title_written_since(report: _Report) -> None:
    home = report.page("Home")
    first = report.flag(home, "A")
    saved = report.save(home, [first], "report", notes="Suggested.")
    report.save(home, [first], KEEP, notes="My own words.", title="Names")
    report.undo(saved.changed)
    assert (report.answers(), report.notes()) == ({}, {first: "My own words."})
    assert report.save(home, [first], "report").title == "Names"


def test_an_undo_leaves_newer_notes_that_say_the_same(report: _Report) -> None:
    """Another window changed them, and changed them back. They looked like the
    ones that came with the answer, so the undo took them back (2026-12-24)."""
    home = report.page("Home")
    first = report.flag(home, "A")
    saved = report.save(home, [first], "report", notes="Suggested.")
    for notes in ("My own words.", "Suggested."):
        report.save(home, [first], KEEP, notes=notes)
    report.undo(saved.changed)
    assert (report.answers(), report.notes()) == ({}, {first: "Suggested."})
    # Those that did come with an answer go with it, and the older ones are back.
    saved = report.save(home, [first], "report", notes="Paler still.")
    report.undo(saved.changed)
    assert (report.answers(), report.notes()) == ({}, {first: "Suggested."})


def test_a_repeat_that_is_back_finds_a_place_when_its_problem_is_gone(report: _Report) -> None:
    home = report.page("Home")
    first, second, third = (report.flag(home, words) for words in "ABC")
    report.save(home, [first], "report", include=[second])
    saved = report.save(home, [second], "not_a_problem")
    report.save(home, [first], None)
    report.undo(saved.changed)
    assert report.answers() == {}
    # With another problem of its kind by then, it goes there, as it would have.
    report.save(home, [first], "report", include=[second])
    saved = report.save(home, [second], None)
    other = report.save(home, [third], "report").id
    report.save(home, [first], None)
    report.undo(saved.changed)
    assert report.answers() == {second: ("repeat", other), third: ("report", None)}


def test_two_that_would_repeat_each_other_are_back_to_check(report: _Report) -> None:
    """The second was a repeat of the first until it was confirmed itself, and
    another window then made the first a repeat of it. With that undone, each was
    a repeat of the other, and a report had neither (2026-12-23)."""
    home = report.page("Home")
    first, second, third = (report.flag(home, words) for words in "ABC")

    def confirm_the_second() -> SavedReview:
        report.save(home, [first], "report", include=[second])
        saved = report.save(home, [second], "report")
        report.save(home, [first], "repeat", repeat_of=saved.id)
        return saved

    report.undo(confirm_the_second().changed)
    assert report.answers() == {}
    # With another problem of their kind by then, both are repeats of that one.
    saved = confirm_the_second()
    other = report.save(home, [third], "report").id
    report.undo(saved.changed)
    assert report.answers() == {
        first: ("repeat", other),
        second: ("repeat", other),
        third: ("report", None),
    }


def test_an_undo_does_without_what_is_not_there_any_more(report: _Report) -> None:
    """One review that was gone, or one problem, refused all of it (2026-12-23)."""
    home = report.page("Home")
    first, second, third = (report.flag(home, words) for words in "ABC")

    def delete(occurrence: int) -> None:
        report.conn.execute("DELETE FROM page_a11y_findings WHERE id = ?", (occurrence,))

    # The problem that it repeated before.
    report.save(home, [first], "report", include=[second])
    saved = report.save(home, [second], "not_a_problem")
    delete(first)
    report.undo(saved.changed)
    assert report.answers() == {}
    # One of the two that the press answered, then the other one too.
    saved = report.save(home, [second], "report", include=[third])
    delete(third)
    report.undo(saved.changed)
    assert report.answers() == {}
    delete(second)
    with pytest.raises(ReviewError, match="nothing to undo"):
        report.undo(saved.changed)


def test_a_repeat_given_since_goes_when_its_problem_is_undone(report: _Report) -> None:
    home = report.page("Home")
    first, second = report.flag(home, "A"), report.flag(home, "B")
    saved = report.save(home, [first], "report")
    report.save(home, [second], "repeat", repeat_of=saved.id)
    undone = report.undo(saved.changed)
    assert report.answers() == {}
    assert {one.a11y_finding_id for one in undone.changed} == {first, second}


def test_what_cannot_be_undone_changes_nothing(tmp_db: sqlite3.Connection) -> None:
    """The request says what was there before, so each part of it is checked."""
    report, other = _Report(tmp_db), _Report(tmp_db, "https://b.test/")
    home, their_page = report.page("Home"), other.page("Home")
    first, second = report.flag(home, "A"), report.flag(home, "B")
    outside = report.flag(home, "C", rule="region", message="Outside any landmark")
    confirmed = report.save(home, [first], "report")
    of_another_type = report.save(home, [outside], "report").id
    theirs = other.save(their_page, [other.flag(their_page, "D")], "report")
    [noted] = _to_put_back(report.save(home, [second], None, notes="Look again.").changed)

    def refused(message: str, *changed: ToPutBack) -> None:
        before = report.answers(), report.notes(), other.answers()
        with pytest.raises(ReviewError, match=message):
            undo_save(tmp_db, scan_id=report.scan_id, changed=changed)
        assert (report.answers(), report.notes(), other.answers()) == before

    refused("nothing to undo")
    refused("not part of this report", *_to_put_back((*confirmed.changed, *theirs.changed)))
    for number, why in (
        (theirs.id, "not part of this report"),
        (of_another_type, "another problem of the same issue type"),
        (noted.review_id, "another problem of the same issue type"),
    ):
        refused(why, replace(noted, decision="repeat", repeat_of=number))
    refused("Only a repeat can name", replace(noted, decision="report", repeat_of=confirmed.id))
    refused("at most 2,000", replace(noted, notes="x" * 2001))
    many = [replace(noted, review_id=number) for number in range(MAX_STATUS_CHANGES + 1)]
    refused("at most 100,000 answers", *many)


def test_a_save_changes_no_more_than_an_undo_can_put_back(
    report: _Report, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A "no" to a problem with more repeats than that was saved, and its undo was
    refused (2026-12-24)."""
    home = report.page("Home")
    first, second, third = (report.flag(home, words) for words in "ABC")
    report.save(home, [first], "report", include=[second, third])
    before = report.answers()

    monkeypatch.setattr(occurrence_reviews, "MAX_STATUS_CHANGES", 2)
    with pytest.raises(ReviewError, match="at most 2 answers, and this problem has too many"):
        report.save(home, [first], "not_a_problem")
    assert (report.answers(), report.status(first)) == (before, "new")

    # What it says to do first. Now there are as many as an undo can put back.
    report.save(home, [third], "not_a_problem")
    before = report.answers()
    saved = report.save(home, [first], "not_a_problem")
    assert report.answers() == dict.fromkeys((first, third), ("not_a_problem", None))
    report.undo(saved.changed)
    assert report.answers() == before


def test_an_undo_counts_the_repeats_that_move_with_its_problem(
    report: _Report, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It counted only the answers that it was asked to put back. Repeats given since to
    a problem that it takes back change too (2026-12-24)."""
    home = report.page("Home")
    first, second, third = (report.flag(home, words) for words in "ABC")
    confirmed = report.save(home, [first], "report")
    report.save(home, [second, third], "repeat", repeat_of=confirmed.id)
    before = report.answers()

    monkeypatch.setattr(occurrence_reviews, "MAX_STATUS_CHANGES", 2)
    with pytest.raises(ReviewError, match="One undo can change at most 2 answers"):
        report.undo(confirmed.changed)
    assert report.answers() == before
    # The others of a problem that stays confirmed do not change, so they do not count.
    report.undo(report.save(home, [third], "not_a_problem").changed)
    assert report.answers() == before


def test_an_undo_puts_back_every_repeat_that_a_no_changed(report: _Report) -> None:
    """They add up over many saves. With more than 10,000, the undo was refused, and
    all of them had to be checked again (2026-12-24)."""
    home = report.page("Home")
    first = report.flag(home, "Partners")
    problem = report.save(home, [first], "report").id
    report.conn.execute(
        """
        WITH RECURSIVE number(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM number WHERE n <= 10000)
        INSERT INTO page_a11y_findings (page_id, scan_id, pipeline, rule_id, impact, help,
               target_selector, failure_summary, html_snippet, target_hash)
        SELECT page_id, scan_id, pipeline, rule_id, impact, help,
               target_selector || n, failure_summary, html_snippet, target_hash || n
          FROM page_a11y_findings, number
        """
    )
    report.conn.execute(
        """
        INSERT INTO occurrence_reviews
               (scan_id, page_id, a11y_finding_id, decision, repeat_of, answer_id)
        SELECT scan_id, page_id, id, 'repeat', ?, 'x' FROM page_a11y_findings WHERE id != ?
        """,
        (problem, first),
    )
    before = report.answers()
    assert len(before) == 10_002

    taken_back = report.save(home, [first], "not_a_problem")
    assert report.answers() == {first: ("not_a_problem", None)}
    report.undo(taken_back.changed)
    assert report.answers() == before


def test_a_repeat_whose_problem_is_deleted_names_none(report: _Report) -> None:
    """Nothing in Axcess deletes one occurrence today, only whole reports. If
    something does, no repeat may point at what is not there."""
    home, about = report.page("Home"), report.page("About")
    first, menu = report.flag(home, "A"), report.flag(about, "A")
    problem = report.save(home, [first], "report").id
    report.save(about, [menu], "repeat", repeat_of=problem)
    report.conn.execute("DELETE FROM page_a11y_findings WHERE id = ?", (first,))
    assert report.answers() == {menu: ("repeat", None)}


def test_a_repeat_names_only_a_problem_that_is_confirmed(report: _Report) -> None:
    """An older Axcess on the same database changes the answer, and moves nothing on."""
    home = report.page("Home")
    first, second = report.flag(home, "A"), report.flag(home, "B")
    problem = report.save(home, [first], "report", include=[second]).id
    report.conn.execute("UPDATE occurrence_reviews SET decision = NULL WHERE id = ?", (problem,))
    assert report.answers() == {second: ("repeat", None)}


# --- The database change ---------------------------------------------------------


def test_0056_keeps_every_answer_both_ways(report: _Report) -> None:
    home = report.page("Home")
    first, second, third = (report.flag(home, words) for words in "ABC")
    report.save(home, [first], "report", notes="Too pale.", title="Names", include=[second])
    conn = report.conn

    conn.executescript((MIGRATIONS / "0056_repeat_groups.rollback.sql").read_text())
    kept = conn.execute(
        "SELECT a11y_finding_id, decision, notes FROM occurrence_reviews ORDER BY id"
    ).fetchall()
    assert [tuple(row) for row in kept] == [(first, "report", "Too pale."), (second, "repeat", "")]
    columns = {row[1] for row in conn.execute("PRAGMA table_info(occurrence_reviews)")}
    assert not columns & {"title", "repeat_of", "answer_id", "notes_with_answer"}

    conn.executescript((MIGRATIONS / "0056_repeat_groups.sql").read_text())
    # What the older table could not hold is gone, and nothing else.
    assert report.answers() == {first: ("report", None), second: ("repeat", None)}
    reviews = reviews_for_scan(conn, report.scan_id).findings
    assert (reviews[first].notes, reviews[first].title) == ("Too pale.", "")
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    # One review for each occurrence, as before, and a title that fits.
    for occurrence, title, refused in (
        (first, "", "UNIQUE"),
        (third, "x" * (MAX_TITLE_LENGTH + 1), "CHECK"),
    ):
        with pytest.raises(sqlite3.IntegrityError, match=refused):
            conn.execute(
                "INSERT INTO occurrence_reviews (scan_id, page_id, a11y_finding_id, title) "
                "VALUES (?, ?, ?, ?)",
                (report.scan_id, home, occurrence, title),
            )
