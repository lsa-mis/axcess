"""Calculate the few spreadsheet formulas the Excel exports write.

openpyxl reads and writes formulas but cannot calculate them, so a test could
only compare a formula with itself. This works out what Excel, LibreOffice and
Google Sheets show for the functions ``audit.exports.lsa_report`` uses, so a
test can choose a Category as a tester would and see what the row becomes.

It is deliberately small: exact lookups, counting, ``IF``, ``IFERROR`` and the
operators below. Anything else raises :class:`NotImplementedError`, never a
guess. It is not a check that Excel accepts a formula; that needs Excel.
"""

from __future__ import annotations

import operator
from collections.abc import Callable
from typing import Any

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import Token
from openpyxl.utils import range_boundaries
from openpyxl.workbook.workbook import Workbook


class SheetError(Exception):
    """A spreadsheet error value, such as ``#N/A``."""


class Link(str):
    """What ``HYPERLINK`` shows, with the address it opens."""

    url: str


Grid = list[list[Any]]


def _scalar(value: Any) -> Any:
    if isinstance(value, list):
        if len(value) != 1 or len(value[0]) != 1:
            raise NotImplementedError("a range where one cell is expected")
        return value[0][0]
    return value


def _text(value: Any) -> str:
    value = _scalar(value)
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _number(value: Any) -> float:
    value = _scalar(value)
    if value is None:
        return 0.0
    if isinstance(value, bool | int | float):
        return float(value)
    raise SheetError("#VALUE!")


def _same(left: Any, right: Any) -> bool:
    """``=``: an empty cell equals "" and 0, and text ignores case."""
    left, right = _scalar(left), _scalar(right)
    if left is None or right is None:
        other = right if left is None else left
        return other is None or other == "" or other == 0
    if isinstance(left, str) and isinstance(right, str):
        return left.casefold() == right.casefold()
    return type(left) is not str and type(right) is not str and left == right


def _meets(cell: Any, wanted: Any) -> bool:
    """The test COUNTIF and COUNTIFS apply: plain text, or "<>" for a cell with something in it."""
    if wanted == "<>":
        return cell is not None
    assert not set("*?~<>=") & set(_text(wanted)), 'only plain text and "<>"'
    return cell is not None and _same(cell, wanted)


def _divide(left: Any, right: Any) -> float:
    if _number(right) == 0:
        raise SheetError("#DIV/0!")
    return _number(left) / _number(right)


# Loosest first, as a spreadsheet binds them.
_OPERATORS: list[dict[str, Callable[[Any, Any], Any]]] = [
    {"=": _same, "<=": lambda left, right: _number(left) <= _number(right)},
    {"&": lambda left, right: _text(left) + _text(right)},
    {
        "-": lambda left, right: operator.sub(_number(left), _number(right)),
        "+": lambda left, right: operator.add(_number(left), _number(right)),
    },
    {"/": _divide},
]


class Calculator:
    """The values a spreadsheet app would show for one workbook, as it stands."""

    def __init__(self, book: Workbook) -> None:
        self.book = book

    def value(self, sheet: str, coordinate: str) -> Any:
        cell = self.book[sheet][coordinate]
        if cell.data_type != "f":
            return cell.value
        return _scalar(_Formula(self, sheet, str(cell.value)).result())

    def grid(self, sheet: str, reference: str) -> Grid:
        if "!" in reference:
            sheet, reference = reference.rsplit("!", 1)
            sheet = sheet.strip("'")
        left, top, right, bottom = range_boundaries(reference.replace("$", ""))
        ws = self.book[sheet]
        return [
            [self.value(sheet, ws.cell(row=r, column=c).coordinate) for c in range(left, right + 1)]
            for r in range(top, bottom + 1)
        ]


class _Formula:
    def __init__(self, calc: Calculator, sheet: str, text: str) -> None:
        self.calc, self.sheet = calc, sheet
        self.tokens: list[Token] = [t for t in Tokenizer(text).items if t.type != Token.WSPACE]
        self.at = 0

    def result(self) -> Any:
        value = self._binary(0)
        assert self.at == len(self.tokens), "the whole formula was read"
        return value

    def _next(self) -> Token | None:
        return self.tokens[self.at] if self.at < len(self.tokens) else None

    def _binary(self, level: int) -> Any:
        if level == len(_OPERATORS):
            return self._operand()
        left = self._binary(level + 1)
        while (token := self._next()) is not None and token.type == Token.OP_IN:
            if token.value not in _OPERATORS[level]:
                if not any(token.value in known for known in _OPERATORS):
                    raise NotImplementedError(token.value)
                break
            self.at += 1
            left = self._apply(_OPERATORS[level][token.value], left, self._binary(level + 1))
        return left

    @staticmethod
    def _apply(function: Callable[..., Any], *values: Any) -> Any:
        for value in values:
            if isinstance(value, SheetError):
                return value
        try:
            return function(*values)
        except SheetError as error:
            return error

    def _operand(self) -> Any:
        token = self.tokens[self.at]
        self.at += 1
        if token.type == Token.FUNC and token.subtype == Token.OPEN:
            return self._call(token.value[:-1].upper())
        if token.type == Token.OPERAND:
            if token.subtype == Token.TEXT:
                return token.value[1:-1].replace('""', '"')
            if token.subtype == Token.NUMBER:
                return float(token.value)
            if token.subtype == Token.LOGICAL:
                return token.value.upper() == "TRUE"
            if token.subtype == Token.RANGE:
                return self.calc.grid(self.sheet, token.value)
        raise NotImplementedError(f"{token.type} {token.value}")

    def _call(self, name: str) -> Any:
        arguments: list[Any] = []
        while True:
            token = self.tokens[self.at]
            if token.type == Token.FUNC and token.subtype == Token.CLOSE:
                self.at += 1
                break
            if token.type == Token.SEP:
                self.at += 1
                continue
            arguments.append(self._binary(0))
        if name == "IFERROR":
            value, fallback = arguments
            return fallback if isinstance(value, SheetError) else value
        if name == "IF":
            test, then, otherwise = arguments
            if isinstance(test, SheetError):
                return test
            return then if _scalar(test) else otherwise
        if name == "COUNTA" and isinstance(arguments[0], SheetError):
            # An error is one value to COUNTA, in Excel and in Google Sheets.
            # So IFERROR around COUNTA never sees it.
            return 1
        if name == "ISNUMBER":
            [value] = arguments
            return type(_scalar(value)) in (int, float)
        function = getattr(self, f"_{name.lower()}", None)
        if function is None:
            raise NotImplementedError(name)
        return self._apply(function, *arguments)

    @staticmethod
    def _vlookup(key: Any, table: Grid, column: Any, approximate: Any) -> Any:
        assert approximate is False, "only exact lookups"
        for row in table:
            if row[0] is not None and _same(row[0], key):
                return row[int(column) - 1]
        raise SheetError("#N/A")

    @staticmethod
    def _match(key: Any, cells: Grid, kind: Any) -> int:
        assert kind == 0, "only exact matches"
        if _scalar(key) is None:
            raise SheetError("#N/A")
        flat = [cell for row in cells for cell in row]
        for place, cell in enumerate(flat, start=1):
            if cell is not None and _same(cell, key):
                return place
        raise SheetError("#N/A")

    @staticmethod
    def _index(table: Grid, row: Any, column: Any) -> Any:
        """One cell of ``table``, or its whole column for row 0."""
        r, c = int(_number(row)), int(_number(column))
        if not (0 <= r <= len(table) and 1 <= c <= len(table[0])):
            raise SheetError("#REF!")
        return [[cells[c - 1]] for cells in table] if r == 0 else table[r - 1][c - 1]

    @staticmethod
    def _counta(cells: Grid) -> int:
        return sum(cell is not None for row in cells for cell in row)

    @staticmethod
    def _countif(cells: Grid, wanted: Any) -> int:
        return sum(_meets(cell, wanted) for row in cells for cell in row)

    @staticmethod
    def _countifs(*pairs: Any) -> int:
        """The places where every range meets its own test: range, test, range, test."""
        ranges, tests = pairs[::2], pairs[1::2]
        if len({(len(cells), len(cells[0])) for cells in ranges}) != 1:
            raise SheetError("#VALUE!")  # Ranges of different shapes.
        flat = [[cell for row in cells for cell in row] for cells in ranges]
        return sum(all(map(_meets, place, tests)) for place in zip(*flat, strict=True))

    @staticmethod
    def _sum(cells: Grid) -> float:
        return sum(_number(cell) for row in cells for cell in row if not isinstance(cell, str))

    @staticmethod
    def _hyperlink(address: Any, words: Any) -> Link:
        shown = Link(_text(words))
        shown.url = _text(address)
        return shown
