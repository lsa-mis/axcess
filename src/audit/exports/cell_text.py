"""Text from a scanned site goes into a spreadsheet as text, never as a formula.

Every CSV and Excel file Axcess writes holds text the scanned site chose: a
page title, an address, alt text, an element locator, OCR text. A cell that
starts with ``=`` (or ``+``, ``-``, ``@``, a tab or a carriage return) is
read by Excel, LibreOffice and Google Sheets as a formula, so a page titled
``=HYPERLINK("https://attacker.example", "Open")`` would put a working link,
or worse, into the reviewer's spreadsheet (CSV or formula injection, CWE-1236;
review M3, 2026-12-03).

The one place every export forces text (step 3e of
``docs/internal/command-line-and-agents-plan.md``). Until then each export
had its own guard or none: ``pages_csv`` prefixed an apostrophe, the ITS
review and the image list set the cell type, and the findings CSV, the Jira
CSV and the main Excel report did nothing. Redaction then turned a cell the
ITS review had stored as text back into a live formula, because it told a
formula from text by its first character.

* CSV has no cell types, so a value that would be read as a formula gets a
  leading apostrophe (``'=...``): spreadsheets show the text, and the
  apostrophe is visible, which says the value was changed. A value that
  already starts with one is left alone, so writing a CSV twice (the draft
  and redaction columns) does not add a second.
* Excel has cell types. :func:`put_text` writes a string cell, so the value
  is shown exactly, with no apostrophe. Only the formulas an export writes
  itself (the ITS review's info links) are written as formulas.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from typing import Any, Protocol

from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

#: First characters a spreadsheet reads as the start of a formula.
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def csv_text(value: Any) -> Any:
    """``value`` for a CSV cell: a string a spreadsheet would read as a
    formula gets a leading apostrophe; anything else is unchanged."""
    if isinstance(value, str) and value.startswith(FORMULA_STARTS):
        return f"'{value}"
    return value


class _Writer(Protocol):
    def writerow(self, row: Iterable[Any], /) -> Any: ...


class TextCsvWriter:
    """``csv.writer`` whose every cell goes through :func:`csv_text`."""

    def __init__(self, stream: Any, *, lineterminator: str = "\n") -> None:
        self._writer: _Writer = csv.writer(stream, lineterminator=lineterminator)

    def writerow(self, row: Iterable[Any]) -> None:
        self._writer.writerow([csv_text(value) for value in row])

    def writerows(self, rows: Iterable[Iterable[Any]]) -> None:
        for row in rows:
            self.writerow(row)


def clean(value: str) -> str:
    """Drop the control characters a worksheet cell cannot hold."""
    return str(ILLEGAL_CHARACTERS_RE.sub("", value))


def put_text(cell: Any, value: Any) -> None:
    """Write ``value`` into an openpyxl cell; a string is always text.

    openpyxl turns any string that starts with ``=`` into a formula when it
    is assigned, so the cell type is set back to string afterwards.
    Numbers, dates and ``None`` are written as they are.
    """
    if isinstance(value, str):
        cell.value = clean(value)
        cell.data_type = "s"
    else:
        cell.value = value


def text_only(workbook: Any) -> None:
    """Make every formula cell in ``workbook`` text again.

    For a workbook whose export writes no formulas of its own (the main
    Excel report): one pass before saving, so no cell written anywhere in
    it, now or by a later change, can carry a formula from the scanned
    site. An export that writes formulas on purpose (the ITS review) uses
    :func:`put_text` cell by cell instead.
    """
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"
