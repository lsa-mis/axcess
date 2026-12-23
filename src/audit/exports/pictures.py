"""Small copies of a report's saved images, for the rows of an Excel export.

The LSA audit report shows each image with a confirmed problem beside its row,
linked to the original (the developer's request, 2026-12-22). This module makes
the copy, puts it in a cell, and saves the workbook with the pictures' links.

**The copy** (:func:`small_copy`):

* It takes at most 240 by 160 pixels of the sheet. The image issue types are
  about words in an image, and at that size the words of the seven looked at
  could be read. At the image ZIP's 180 by 120 they were hard to.
* It is saved at twice that size, so it stays sharp on a high-density screen
  and when a person enlarges it.
* It is a JPEG, about a third of the size of the same copy as a PNG. The
  image ZIP's own preview (``images_zip._preview``) is not reused for these
  two reasons: it is a PNG, at the size it is shown.
* An image with see-through parts is put on white, as the app shows it, or on
  dark gray when what can be seen of it is mostly light. A white logo on white
  would look like an empty cell.
* It is drawn afresh, so nothing else in the image's file comes along, such as
  where a photo was taken.

**The link** (:func:`save_workbook`). A picture opens the original image. Two
things decide how:

* openpyxl writes the number of a picture's link and leaves out the link
  itself, so it would lead nowhere. The links are added to the saved file. A
  pass that opens the workbook and saves it again, such as the draft notice,
  has to save it here too, or the pictures lose their links. openpyxl does keep
  a link's screen tip, so the address is kept there: it is what Excel shows
  over a linked picture anyway.
* Google Sheets keeps a picture's place, size and alt text, and drops its link
  (tried 2026-12-23). So an image also needs a link in a cell.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, replace

from openpyxl.drawing.fill import Blip
from openpyxl.drawing.geometry import Point2D, PositiveSize2D, PresetGeometry2D, Transform2D
from openpyxl.drawing.image import Image as SheetImage
from openpyxl.drawing.picture import PictureFrame, PictureLocking
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, TwoCellAnchor
from openpyxl.drawing.text import Hyperlink
from openpyxl.packaging.relationship import Relationship, RelationshipList
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter
from openpyxl.utils.units import pixels_to_EMU
from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet
from openpyxl.xml.constants import DRAWING_NS, REL_NS
from openpyxl.xml.functions import fromstring, tostring
from PIL import Image, ImageOps, ImageStat

from audit.blob_store import BlobStore

#: The most a picture takes of the sheet: width and height in pixels, at the
#: 96 to an inch a spreadsheet counts in.
SHOWN_BOX = (240, 160)
#: How many times that size the copy is saved at.
_SHARPNESS = 2
_JPEG_QUALITY = 85
#: From the left edge of the cell, in pixels.
_LEFT = 6
#: Excel's limit for a screen tip. A picture with a longer address has no link.
_SCREEN_TIP_LIMIT = 255
#: A row's height is in points, 72 to an inch.
_POINTS_PER_PIXEL = 0.75
# What :func:`_place_on_sheet` counts with, in points.
_PREVIEW_MARGIN = 8
_PREVIEW_CHARACTER = 6
_DEFAULT_ROW = 15

_WHITE = (255, 255, 255)
_DARK_GRAY = (51, 51, 51)
#: Gray from 0 (black) to 255 (white). What is lighter than this on average is
#: put on dark gray: there it is at least 5.4:1, and on white at most 2.3:1.
_MOSTLY_LIGHT = 170


@dataclass(frozen=True)
class Picture:
    """A small copy of one image, as a JPEG, and the size it is shown at in pixels."""

    jpeg: bytes
    width: int
    height: int

    @property
    def height_in_points(self) -> float:
        """Its height in the unit of a row's height."""
        return self.height * _POINTS_PER_PIXEL

    def within(self, box: tuple[int, int]) -> Picture:
        """The same copy, shown no larger than ``box``, a width and a height in pixels."""
        scale = min(1.0, box[0] / self.width, box[1] / self.height)
        return replace(
            self,
            width=max(1, round(self.width * scale)),
            height=max(1, round(self.height * scale)),
        )


def small_copy(data: bytes) -> Picture | None:
    """A small copy of an image file, or None when it cannot be drawn.

    None for an SVG drawing, which the image library does not draw, and for a
    damaged file. An animation gives its first frame.
    """
    width, height = SHOWN_BOX
    saved_box = (width * _SHARPNESS, height * _SHARPNESS)
    try:
        with Image.open(io.BytesIO(data)) as source:
            source.seek(0)
            # A large JPEG is then read at a fraction of its size, still at
            # least twice the copy's. Other kinds of file ignore it.
            source.draft(None, (saved_box[0] * 2, saved_box[1] * 2))
            # Turned the way a browser shows it.
            image = ImageOps.exif_transpose(source)
            if image.mode.startswith("I"):
                # Gray in 16 bits, which would come out white.
                image = image.point(lambda gray: gray / 256).convert("L")
            image = image.convert("RGBA")
        image.thumbnail(saved_box, Image.Resampling.LANCZOS)
        flat = Image.new("RGB", image.size, _backing(image))
        flat.paste(image, mask=image.getchannel("A"))
        out = io.BytesIO()
        # subsampling=0 keeps every pixel's color. Without it, small colored
        # words blur into what is behind them.
        flat.save(out, format="JPEG", quality=_JPEG_QUALITY, subsampling=0, optimize=True)
    except Exception:
        # A file from any website, and the library has an error of its own for
        # each way one can be broken. None of them may stop the report.
        return None
    scale = min(1.0, width / image.width, height / image.height)
    return Picture(
        jpeg=out.getvalue(),
        width=max(1, round(image.width * scale)),
        height=max(1, round(image.height * scale)),
    )


def _backing(image: Image.Image) -> tuple[int, int, int]:
    """What to put behind an image's see-through parts so the rest can be seen."""
    alpha = image.getchannel("A")
    if alpha.getextrema()[0] == 255:
        return _WHITE  # nothing to see through
    # The pixels that are more there than not.
    seen = ImageStat.Stat(image.convert("L"), mask=alpha.point([0] * 128 + [255] * 128))
    mostly_light = seen.count[0] > 0 and seen.mean[0] > _MOSTLY_LIGHT
    return _DARK_GRAY if mostly_light else _WHITE


class SavedPictures:
    """The small copies one export needs, each image file opened once.

    With no ``blob_store`` there are none. A redacted copy is made that way:
    private details in a picture cannot be found and taken out, as they are in
    text.
    """

    def __init__(self, blob_store: BlobStore | None) -> None:
        self._blob_store = blob_store
        self._made: dict[str, Picture | None] = {}

    def of(self, file: str | None) -> Picture | None:
        """The copy of the image saved as ``file`` (``images.blob_path``), or None."""
        if self._blob_store is None or not file:
            return None
        if file not in self._made:
            data = self._blob_store.read(file)
            self._made[file] = small_copy(data) if data is not None else None
        return self._made[file]


def add_picture(
    ws: Worksheet,
    coordinate: str,
    picture: Picture,
    *,
    alt: str,
    below: float,
    link: str | None = None,
    in_mac_preview: bool = True,
) -> None:
    """Put a picture in a cell, ``below`` points under the cell's top edge.

    Both of its corners are fixed inside that one cell, which Excel calls "Move
    and size with cells". So it keeps its size when the column is made wider,
    goes with its row when a person sorts, and is hidden with its row when they
    filter. Rejected: openpyxl's own anchor, which holds one corner. A filter
    would then leave the hidden rows' pictures on top of the rows that show.

    ``alt`` is the picture's alt text (WCAG 2.2 SC 1.1.1 Non-text Content,
    Level A). openpyxl writes "Picture" for every one. ``link`` is the web
    address it opens.

    ``in_mac_preview`` is for the preview a Mac shows in Finder and Mail
    (:func:`_place_on_sheet`), and asks that every row above the picture has a
    set height. Turn it off where they fit their text: the preview then leaves
    the picture out, where it would show it beside another row.
    """
    row, column = coordinate_to_tuple(coordinate)
    top = round(below / _POINTS_PER_PIXEL)

    def corner(right: int, down: int) -> AnchorMarker:
        return AnchorMarker(
            col=column - 1,
            colOff=pixels_to_EMU(_LEFT + right),
            row=row - 1,
            rowOff=pixels_to_EMU(top + down),
        )

    number = len(ws._images) + 1
    frame = PictureFrame()
    frame.nvPicPr.cNvPr.id = number + 1  # Excel's own numbers start at 2
    frame.nvPicPr.cNvPr.name = f"Picture {number}"
    frame.nvPicPr.cNvPr.descr = alt
    # Dragging a corner keeps its shape.
    frame.nvPicPr.cNvPicPr.picLocks = PictureLocking(noChangeAspect=True)
    # openpyxl fills in which file it shows when it saves.
    frame.blipFill.blip = Blip()
    frame.spPr.prstGeom = PresetGeometry2D(prst="rect")
    frame.spPr.ln = None  # no outline
    if link and len(link) <= _SCREEN_TIP_LIMIT:
        frame.nvPicPr.cNvPr.hlinkClick = Hyperlink(tooltip=link)
    if in_mac_preview:
        left_of_cell, top_of_cell = _place_on_sheet(ws, row, column)
        frame.spPr.xfrm = Transform2D(
            off=Point2D(pixels_to_EMU(left_of_cell + _LEFT), pixels_to_EMU(top_of_cell + top)),
            ext=PositiveSize2D(pixels_to_EMU(picture.width), pixels_to_EMU(picture.height)),
        )

    image = SheetImage(io.BytesIO(picture.jpeg))
    image.anchor = TwoCellAnchor(
        editAs="twoCell",
        _from=corner(0, 0),
        to=corner(picture.width, picture.height),
        pic=frame,
    )
    ws.add_image(image)


def _place_on_sheet(ws: Worksheet, row: int, column: int) -> tuple[int, int]:
    """How far a cell is from the sheet's left and top edges, in pixels.

    A spreadsheet app goes by the cell a picture is in. The preview a Mac shows
    in Finder and Mail (Quick Look) does not: it reads the place and the size
    written inside the picture, which Excel also writes and openpyxl leaves
    out, and without them it shows no picture at all. So this counts as that
    preview does (measured on 2026-12-22): a margin around the sheet, then 8
    pixels for each character of a column's width, where Excel has 7. Excel
    takes no notice of it. A row's height is counted only when it is set.
    """
    widths = sum(ws.column_dimensions[get_column_letter(n)].width for n in range(1, column))
    heights = sum(ws.row_dimensions[n].height or _DEFAULT_ROW for n in range(1, row))
    return (
        round((_PREVIEW_MARGIN + widths * _PREVIEW_CHARACTER) / _POINTS_PER_PIXEL),
        round((_PREVIEW_MARGIN + heights) / _POINTS_PER_PIXEL),
    )


def save_workbook(workbook: Workbook) -> bytes:
    """The workbook as an .xlsx file, with the links of its pictures in it.

    Use it in place of ``workbook.save`` wherever a workbook that can hold
    pictures is saved, also when it was read from a file: openpyxl keeps a
    picture's alt text and place, and drops its link (see the module's notes).
    A workbook with no linked picture comes out as ``workbook.save`` writes it.
    """
    links: dict[str, str] = {}  # each linked picture's address, by a key of our own
    for ws in workbook.worksheets:
        for image in ws._images:
            # None for one that openpyxl placed itself, which gives it no link.
            frame = getattr(image.anchor, "pic", None)
            click = frame.nvPicPr.cNvPr.hlinkClick if frame is not None else None
            if click is not None and click.tooltip:
                click.id = f"link{len(links) + 1}"
                links[click.id] = click.tooltip
    out = io.BytesIO()
    workbook.save(out)
    return _add_links(out.getvalue(), links) if links else out.getvalue()


#: A sheet's list of what its pictures point at, beside the pictures' own part.
_PICTURE_LINKS = re.compile(r"(xl/drawings)/_rels/(drawing\d+\.xml)\.rels")


def _add_links(data: bytes, links: Mapping[str, str]) -> bytes:
    """Add to each sheet's pictures the links that :func:`save_workbook` keyed.

    A link's key becomes the next free number after the pictures' own files
    (``rId8`` after seven), which is how Excel numbers one.
    """
    with zipfile.ZipFile(io.BytesIO(data)) as saved:
        parts = {name: saved.read(name) for name in saved.namelist()}
    number = f"{{{REL_NS}}}id"
    for name in list(parts):
        found = _PICTURE_LINKS.fullmatch(name)
        if found is None:
            continue
        drawing = f"{found[1]}/{found[2]}"
        pictures = fromstring(parts[drawing])
        targets = RelationshipList.from_tree(fromstring(parts[name]))
        for click in pictures.iter(f"{{{DRAWING_NS}}}hlinkClick"):
            link = Relationship(
                type="hyperlink", Target=links[click.get(number)], TargetMode="External"
            )
            targets.append(link)  # which numbers it
            click.set(number, link.Id)
        parts[name] = tostring(targets.to_tree())
        parts[drawing] = tostring(pictures)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as linked:
        for name, body in parts.items():
            linked.writestr(name, body)
    return out.getvalue()


__all__ = ["SHOWN_BOX", "Picture", "SavedPictures", "add_picture", "save_workbook", "small_copy"]
