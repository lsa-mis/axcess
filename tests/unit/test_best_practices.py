"""The best practices the LSA audit report cites (``rules/best_practices.yaml``).

An issue type with no WCAG criterion takes its Category, its Criterion and its
link from that file. For one that is missing, the report can say only that
there is no WCAG criterion, so these tests name every rule a scan can run that
needs an entry, and fail when an axe upgrade adds one.

They open no page, so they cannot tell whether a page still says what its rule
checks. That takes reading it, last done on the date the file gives.
"""

from __future__ import annotations

import pytest

from audit.analyzer.markup import RULES as MARKUP_RULES
from audit.exports.its_review import reference_sheet
from audit.exports.lsa_report import _practices
from audit.web.coverage_checks import axe_catalog

# W3C's pages about ARIA: the Authoring Practices Guide, and two standards.
_ARIA_PAGES = (
    "https://www.w3.org/WAI/ARIA/apg/",
    "https://www.w3.org/TR/wai-aria-1.2/",
    "https://www.w3.org/TR/html-aria/",
)
# It says that Axcess could not check a frame, which a site cannot break.
_NOT_A_PRACTICE = {"axe:frame-tested"}


def test_every_rule_with_no_wcag_criterion_has_a_best_practice() -> None:
    axe = {
        f"axe:{rule.id}"
        for rule in axe_catalog().rules
        # axe runs neither of these kinds unless asked, and Axcess never asks.
        if not rule.criteria and not rule.tags & {"experimental", "deprecated"}
    }
    markup = {f"markup:{rule.rule_id}" for rule in MARKUP_RULES.values() if not rule.criterion_sc}
    # The rule check (Alfa) runs only rules with a criterion (alfa_runner/rules.mjs),
    # and every other check is about one.
    assert set(_practices()) == (axe | markup | {"image"}) - _NOT_A_PRACTICE


def test_best_practices_are_under_the_forms_categories_in_its_order() -> None:
    """The drop-down lists read a Category's best practices as one block of rows."""
    form = {cell.coordinate: cell.text for cell in reference_sheet().cells}
    categories = [form[f"{letter}4"] for letter in "BCDEFGHIJK"]
    used = [practice.category for practice in _practices().values()]
    assert set(used) <= set(categories)
    assert used == sorted(used, key=categories.index)


@pytest.mark.parametrize("key", list(_practices()))
def test_a_link_says_whose_page_it_opens(key: str) -> None:
    practice = _practices()[key]
    if practice.w3c is not None:
        assert practice.page is practice.w3c
        who, _, subject = practice.w3c.words.partition(": ")
        assert who == ("ARIA" if practice.w3c.url.startswith(_ARIA_PAGES) else "W3C")
        assert practice.w3c.url.startswith("https://www.w3.org/")
        # It has to fit a narrow column (docs/plain-language.md: few words).
        assert subject and len(practice.w3c.words) <= 45
    if not key.startswith("axe:"):
        assert practice.deque is None
        return
    # An axe rule's name and page are axe's own, so an upgrade carries them over.
    rule = axe_catalog().by_id()[key.removeprefix("axe:")]
    assert practice.deque is not None
    assert (practice.name, practice.deque.url) == (rule.help, rule.help_url)
    assert practice.deque.words == f"Deque: {rule.id}"
    assert practice.deque.url.startswith("https://dequeuniversity.com/rules/axe/")


def test_a_name_finds_its_own_row_and_no_other() -> None:
    """Criterion's text is what Info, Impact and Most affects are looked up by.

    A spreadsheet's lookup ignores case, reads ``*``, ``?`` and ``~`` as
    wildcards, and takes 255 characters at most. And no name can pass for a
    WCAG criterion, which starts with its number.
    """
    names = [practice.name for practice in _practices().values()]
    assert len({name.casefold() for name in names}) == len(names)
    for name in names:
        assert len(name) <= 255 and not set(name) & set("*?~"), name
        assert not name[0].isdigit() and not name.startswith("="), name


def test_every_best_practice_says_who_it_affects_and_how() -> None:
    for key, practice in _practices().items():
        assert practice.affects, key
        assert 0 < len(practice.impact) <= 110 and practice.impact.endswith("."), key
