"""The small formula calculator the export tests use (``support.sheet_calc``).

Tests trust it to say what a spreadsheet app would show, so its answers are
checked here against what Excel and Google Sheets are documented to give.
"""

from __future__ import annotations

import pytest
from openpyxl import Workbook
from support.sheet_calc import Calculator, SheetError


@pytest.fixture
def calc() -> Calculator:
    book = Workbook()
    ws = book.active
    ws.title = "Main"
    for row in (("apple", 3), ("Pear", None), (None, 4)):
        ws.append(row)
    book.create_sheet("Other page")["B2"].value = "from another sheet"
    return Calculator(book)


@pytest.mark.parametrize(
    ("formula", "shown"),
    [
        ('=IF(D1="","empty","filled")', "empty"),
        # An exact lookup ignores case, as VLOOKUP does.
        ('=VLOOKUP("APPLE",$A$1:$B$3,2,FALSE)', 3),
        ('=IFERROR(VLOOKUP("plum",$A$1:$B$3,2,FALSE),"none")', "none"),
        # An empty cell joined to text is "", where Excel alone shows 0.
        ('=VLOOKUP("pear",$A$1:$B$3,2,FALSE)&""', ""),
        ("=IFERROR(INDEX($A$1:$B$3,1,MATCH(3,$A$1:$B$1,0)),0)", 3),
        ("=COUNTA(A1:A3)", 2),
        ('=COUNTIF(A1:A3,"pear")', 1),
        ('=COUNTIF(B1:B3,"<>")', 2),
        # Only the rows that meet both tests: Pear has nothing beside it.
        ('=COUNTIFS(A1:A3,"apple",B1:B3,"<>")', 1),
        ('=COUNTIFS(A1:A3,"pear",B1:B3,"<>")', 0),
        ('=COUNTIFS(A1:A3,"<>",B1:B3,"<>")', 1),
        ("=B1-SUM(B1:B3)", -4),
        ("=B1/B3", 0.75),
        ("='Other page'!B2", "from another sheet"),
    ],
)
def test_formulas_the_exports_use(calc: Calculator, formula: str, shown: object) -> None:
    calc.book["Main"]["C1"].value = formula
    assert calc.value("Main", "C1") == shown


def test_errors_stay_errors_until_iferror_catches_them(calc: Calculator) -> None:
    ws = calc.book["Main"]
    ws["C1"].value = "=B1/B2"
    assert isinstance(calc.value("Main", "C1"), SheetError)
    ws["C1"].value = '=IFERROR(B1/B2&"","no")'
    assert calc.value("Main", "C1") == "no"
    # COUNTIFS compares ranges place by place, so they must be the same shape.
    ws["C1"].value = '=COUNTIFS(A1:A3,"apple",B1:B2,"<>")'
    assert isinstance(calc.value("Main", "C1"), SheetError)


def test_a_link_shows_its_words_and_keeps_its_address(calc: Calculator) -> None:
    calc.book["Main"]["C1"].value = '=HYPERLINK("https://example.org/","About it")'
    link = calc.value("Main", "C1")
    assert (link, link.url) == ("About it", "https://example.org/")


def test_anything_else_is_refused_not_guessed(calc: Calculator) -> None:
    calc.book["Main"]["C1"].value = "=DIVIDE(1,2)"
    with pytest.raises(NotImplementedError):
        calc.value("Main", "C1")
