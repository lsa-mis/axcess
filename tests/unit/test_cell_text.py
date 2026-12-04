"""Text from a scanned site is never a formula in any CSV or Excel export.

Review M3 (2026-12-03), step 3e of docs/internal/command-line-and-agents-plan.md.
Before 2026-12-04 the findings CSV wrote ``=cmd|x`` as it was, the main
Excel report and its redacted copy held it as a live formula, and redaction
turned a cell the ITS review had stored as text back into a formula.
"""

from __future__ import annotations

import csv
import io

import pytest
from openpyxl import Workbook, load_workbook

from audit.exports.cell_text import TextCsvWriter, csv_text, put_text, text_only
from audit.exports.redaction import redact_export

EVIL = '=HYPERLINK("https://attacker.example","Open")'


@pytest.mark.parametrize("value", ["=1+1", "+1", "-1", "@SUM(1)", "\tx", "\rx"])
def test_a_value_a_spreadsheet_reads_as_a_formula_gets_an_apostrophe(value: str) -> None:
    assert csv_text(value) == f"'{value}"


@pytest.mark.parametrize("value", ["Home", "", "'=already", 3, None])
def test_other_values_are_unchanged(value: object) -> None:
    assert csv_text(value) == value


def test_writing_a_csv_twice_adds_one_apostrophe() -> None:
    first = io.StringIO(newline="")
    TextCsvWriter(first).writerow([EVIL, "ok"])
    rows = list(csv.reader(io.StringIO(first.getvalue())))
    second = io.StringIO(newline="")
    TextCsvWriter(second).writerows(rows)
    assert list(csv.reader(io.StringIO(second.getvalue()))) == [[f"'{EVIL}", "ok"]]


def _formula_cells(data: bytes) -> list[str]:
    wb = load_workbook(io.BytesIO(data))
    return [
        cell.coordinate
        for sheet in wb.worksheets
        for row in sheet.iter_rows()
        for cell in row
        if cell.data_type == "f"
    ]


def _saved(wb: Workbook) -> bytes:
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def test_put_text_writes_the_exact_text_as_a_string() -> None:
    wb = Workbook()
    put_text(wb.active["A1"], EVIL)
    put_text(wb.active["A2"], 5)
    data = _saved(wb)
    assert _formula_cells(data) == []
    sheet = load_workbook(io.BytesIO(data)).active
    assert sheet["A1"].value == EVIL
    assert sheet["A2"].value == 5


def test_text_only_leaves_no_formula_in_a_workbook() -> None:
    wb = Workbook()
    wb.active["A1"] = EVIL
    text_only(wb)
    assert _formula_cells(_saved(wb)) == []


def test_redaction_keeps_text_text_and_formulas_formulas() -> None:
    wb = Workbook()
    put_text(wb.active["A1"], EVIL)
    wb.active["A2"] = '=IFERROR(HYPERLINK("#Info!A1","Info"),"")'
    redacted = redact_export(_saved(wb), export_format="xlsx")
    assert isinstance(redacted, bytes)
    assert _formula_cells(redacted) == ["A2"]
