"""Read the pictures of an .xlsx file from its raw parts, as a spreadsheet app does.

openpyxl reads a picture's place and alt text, and not where its link leads. A
test that only asked openpyxl would pass on a file whose links lead nowhere, so
this follows each number in the file to what it stands for, and fails when one
stands for nothing, is used twice, or is never used.
"""

from __future__ import annotations

import io
import posixpath
import zipfile
from dataclasses import dataclass
from typing import Any

from openpyxl.utils import get_column_letter
from openpyxl.xml.functions import fromstring
from PIL import Image

_LINKS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_DRAWN = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_PLACED = "{http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing}"
_SHEETS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_EMU_PER_PIXEL = 9525


@dataclass(frozen=True)
class PlacedPicture:
    """One picture on a sheet. Sizes and distances are in pixels."""

    sheet: str
    #: The one cell both of its corners are in, such as "D6".
    cell: str
    #: From the top of that cell.
    top: float
    width: float
    height: float
    alt: str
    #: The web address it opens, or None.
    link: str | None
    #: The size and place written inside the picture, which a Mac's preview
    #: reads, or None for one that leaves them out.
    preview_size: tuple[float, float] | None
    preview_place: tuple[float, float] | None
    image: Image.Image


def pictures_in(data: bytes) -> list[PlacedPicture]:
    """Every picture of the workbook, by sheet, in the order they were added."""
    pictures: list[PlacedPicture] = []
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        names = package.namelist()
        assert len(names) == len(set(names)), "a part is in the file twice"
        book = "xl/workbook.xml"
        sheets = _relationships(package, book)
        for sheet in fromstring(package.read(book)).iter(f"{_SHEETS}sheet"):
            part = _part(book, sheets[sheet.get(f"{_LINKS}id")])
            for item in _relationships(package, part).values():
                if str(item.get("Type")).endswith("/drawing"):
                    pictures += _on_sheet(package, _part(part, item), str(sheet.get("name")))
    return pictures


def _on_sheet(package: zipfile.ZipFile, drawing: str, sheet: str) -> list[PlacedPicture]:
    items = _relationships(package, drawing)
    used: set[str] = set()
    placed: list[PlacedPicture] = []
    for anchor in fromstring(package.read(drawing)):
        column, row, left, top = _corner(anchor, "from")
        to_column, to_row, right, bottom = _corner(anchor, "to")
        assert (column, row) == (to_column, to_row), "both corners are in one cell"
        shown = str(anchor.find(f".//{_DRAWN}blip").get(f"{_LINKS}embed"))
        used.add(shown)
        click = anchor.find(f".//{_DRAWN}hlinkClick")
        link = None
        if click is not None:
            key = str(click.get(f"{_LINKS}id"))
            used.add(key)
            assert items[key].get("TargetMode") == "External"
            link = str(items[key].get("Target"))
        size = anchor.find(f".//{_DRAWN}ext")
        place = anchor.find(f".//{_DRAWN}off")
        image = Image.open(io.BytesIO(package.read(_part(drawing, items[shown]))))
        image.load()
        placed.append(
            PlacedPicture(
                sheet=sheet,
                cell=f"{get_column_letter(column + 1)}{row + 1}",
                top=top,
                width=right - left,
                height=bottom - top,
                alt=str(anchor.find(f".//{_PLACED}cNvPr").get("descr")),
                link=link,
                preview_size=_pair(size, "cx", "cy"),
                preview_place=_pair(place, "x", "y"),
                image=image,
            )
        )
    assert used == set(items), f"{drawing} lists what no picture uses: {set(items) - used}"
    return placed


def _relationships(package: zipfile.ZipFile, part: str) -> dict[str, Any]:
    """What the numbers in ``part`` stand for."""
    folder, name = posixpath.split(part)
    listed = f"{folder}/_rels/{name}.rels"
    if listed not in package.namelist():
        return {}
    found = [(str(item.get("Id")), item) for item in fromstring(package.read(listed))]
    assert len(dict(found)) == len(found), f"{listed} uses a number twice"
    return dict(found)


def _part(base: str, item: Any) -> str:
    """The part of the file that a relationship of ``base`` points at."""
    target = str(item.get("Target"))
    if target.startswith("/"):
        return target[1:]
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), target))


def _corner(anchor: Any, name: str) -> tuple[int, int, float, float]:
    """One corner: its cell's column and row, counted from 0, and where in the cell."""
    corner = anchor.find(f"{_PLACED}{name}")
    column, row, right, down = (
        corner.find(f"{_PLACED}{part}").text for part in ("col", "row", "colOff", "rowOff")
    )
    return int(column), int(row), _pixels(right), _pixels(down)


def _pair(element: Any, first: str, second: str) -> tuple[float, float] | None:
    if element is None:
        return None
    return _pixels(element.get(first)), _pixels(element.get(second))


def _pixels(emu: Any) -> float:
    return int(emu) / _EMU_PER_PIXEL
