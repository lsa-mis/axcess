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
* An image over 24 million pixels gets none (:data:`_MOST_PIXELS`).

**The file** (:func:`save_workbook`). A picture opens the original image. Three
things decide how it is saved:

* openpyxl writes the number of a picture's link and not where it leads, so the
  link would open nothing. :class:`_Writer` writes both. A pass that adds to a
  finished workbook, such as the draft notice, has to open it with
  :func:`open_workbook` and save it here, or the pictures lose their links.
* openpyxl writes a file for every picture. A logo reported in 3,000 places
  made a 55 MB workbook. Here one file serves every picture of the same image.
* Google Sheets keeps a picture's place, size and alt text, and drops its link
  (tried 2026-12-23). So an image also needs a link in a cell.
"""

from __future__ import annotations

import io
import math
import zipfile
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from itertools import accumulate

from openpyxl import load_workbook
from openpyxl.drawing.fill import Blip
from openpyxl.drawing.geometry import Point2D, PositiveSize2D, PresetGeometry2D, Transform2D
from openpyxl.drawing.image import Image as SheetImage
from openpyxl.drawing.picture import PictureFrame, PictureLocking
from openpyxl.drawing.spreadsheet_drawing import (
    AnchorMarker,
    SpreadsheetDrawing,
    TwoCellAnchor,
)
from openpyxl.drawing.text import Hyperlink
from openpyxl.packaging.relationship import Relationship, get_dependents, get_rels_path
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter
from openpyxl.utils.units import pixels_to_EMU
from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet
from openpyxl.writer.excel import ExcelWriter
from openpyxl.xml.functions import tostring
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageStat

from audit.blob_store import BlobStore

#: The most a picture takes of the sheet: width and height in pixels, at the
#: 96 to an inch a spreadsheet counts in.
SHOWN_BOX = (240, 160)
#: How many times that size the copy is saved at.
_SHARPNESS = 2
_JPEG_QUALITY = 85
#: The most pixels an image can have and get a copy: a photo of 6,000 by 4,000,
#: the largest of 9,550 images that scans had saved (2026-12-23). An image is
#: drawn whole before it is made small, and its file does not say how much that
#: takes: a PNG of 118 KB, 10,000 pixels a side, took 880 MB of memory.
_MOST_PIXELS = 24_000_000
#: From the left edge of the cell, in pixels.
_LEFT = 6
#: The size of a number beside a picture (:meth:`Picture.numbered`), in pixels.
_NUMBER_SIZE = 13
#: A row's height is in points, 72 to an inch.
_POINTS_PER_PIXEL = 0.75
# What :func:`_place_on_sheet` counts with, in points.
_PREVIEW_MARGIN = 8
_PREVIEW_CHARACTER = 6
_DEFAULT_ROW = 15

#: The kinds of pixel that blend when an image is made small. The numbers in a
#: palette do not, for one: they stand for colors.
_SHRINKS_WELL = frozenset({"L", "LA", "RGB", "RGBA"})
_BLACK = (0, 0, 0)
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

    def numbered(self, number: int, box: tuple[int, int]) -> Picture:
        """The copy with a number at its left, as a list has one ("1."), within ``box``.

        For a cell with more than one picture, whose text is about each by
        number. The number is drawn, because a cell's text cannot stand beside
        a picture in it. So the picture's alt text has to say it as well.
        """
        words = f"{number}."
        font = ImageFont.load_default(_NUMBER_SIZE * _SHARPNESS)
        room = math.ceil(font.getlength(words) / _SHARPNESS) + _LEFT
        small = self.within((box[0] - room, box[1]))
        shown = (small.width * _SHARPNESS, small.height * _SHARPNESS)
        # An icon can be less tall than its number.
        height = max(small.height, _NUMBER_SIZE + 2)
        card = Image.new("RGB", (room * _SHARPNESS + shown[0], height * _SHARPNESS), _WHITE)
        with Image.open(io.BytesIO(self.jpeg)) as image:
            card.paste(image.resize(shown, Image.Resampling.LANCZOS), (room * _SHARPNESS, 0))
        # The stroke makes it bold: the library's own font has no bold. It goes
        # outside the letters, so they start one pixel in, or it is cut off.
        ImageDraw.Draw(card).text((_SHARPNESS, 0), words, _BLACK, font, stroke_width=1)
        return Picture(jpeg=_as_jpeg(card), width=room + small.width, height=height)


def _as_jpeg(image: Image.Image) -> bytes:
    """An image as a JPEG that keeps small words sharp.

    subsampling=0 keeps every pixel's color. Without it, small colored words
    blur into what is behind them. Not optimize=True: it saves 3%, and the
    library then fails on an image that is as detailed as noise.
    """
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=_JPEG_QUALITY, subsampling=0)
    return out.getvalue()


def small_copy(data: bytes) -> Picture | None:
    """A small copy of an image file, or None when it cannot be drawn.

    None for an SVG drawing, which the image library does not draw, for a
    damaged file, and for a very large image (:data:`_MOST_PIXELS`). An
    animation gives its first frame.
    """
    width, height = SHOWN_BOX
    saved_box = (width * _SHARPNESS, height * _SHARPNESS)
    try:
        with Image.open(io.BytesIO(data)) as source:
            # Only the size has been read so far.
            if source.width * source.height > _MOST_PIXELS:
                return None
            source.seek(0)
            # A large JPEG is then read at a fraction of its size, still at
            # least twice the copy's. Other kinds of file ignore it.
            source.draft(None, (saved_box[0] * 2, saved_box[1] * 2))
            # Turned the way a browser shows it.
            ImageOps.exif_transpose(source, in_place=True)
            image: Image.Image = source
            if image.mode.startswith("I"):
                # Gray in 16 bits, which would come out white.
                image = image.point(lambda gray: gray / 256).convert("L")
            elif image.mode not in _SHRINKS_WELL or "transparency" in image.info:
                image = image.convert("RGBA")
            # Made small before anything else, so that the rest needs little
            # memory. No reducing_gap: that shortcut can blur small words.
            image.thumbnail(saved_box, Image.Resampling.LANCZOS, reducing_gap=None)
            image = image.convert("RGBA")
        flat = Image.new("RGB", image.size, _backing(image))
        flat.paste(image, mask=image.getchannel("A"))
        jpeg = _as_jpeg(flat)
    except Exception:
        # A file from any website, and the library has an error of its own for
        # each way one can be broken. None of them may stop the report.
        return None
    scale = min(1.0, width / image.width, height / image.height)
    return Picture(
        jpeg=jpeg,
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
    set height by the time the workbook is saved. Turn it off where they fit
    their text: the preview then leaves the picture out, where it would show it
    beside another row.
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
    if link:
        # The address itself. A file has a number here, which _Writer gives it.
        frame.nvPicPr.cNvPr.hlinkClick = Hyperlink(id=link)
    if in_mac_preview:
        # _place_on_sheet adds where it is.
        frame.spPr.xfrm = Transform2D(
            ext=PositiveSize2D(pixels_to_EMU(picture.width), pixels_to_EMU(picture.height))
        )

    image = SheetImage(io.BytesIO(picture.jpeg))
    image.anchor = TwoCellAnchor(
        editAs="twoCell",
        _from=corner(0, 0),
        to=corner(picture.width, picture.height),
        pic=frame,
    )
    ws.add_image(image)


def open_workbook(data: bytes) -> Workbook:
    """An .xlsx file as a workbook, for a pass that adds to it and saves it again.

    openpyxl reads the number of a picture's link and not where it leads, so
    each number is replaced with its address, as :func:`add_picture` has it.
    """
    workbook = load_workbook(io.BytesIO(data))
    with zipfile.ZipFile(io.BytesIO(data)) as file:
        for ws in workbook.worksheets:
            for drawing in ws._rels.find(SpreadsheetDrawing._rel_type):
                listed = get_dependents(file, get_rels_path(drawing.target)).to_dict()
                for link in filter(None, map(_link_of, ws._images)):
                    link.id = listed[link.id].target
    return workbook


def save_workbook(workbook: Workbook) -> bytes:
    """The workbook as an .xlsx file, with where its pictures' links lead in it.

    Use it in place of ``workbook.save`` wherever a workbook that can hold
    pictures is saved (see the module's notes). As with openpyxl's own, a
    workbook that has pictures can be saved once: saving closes their files.
    """
    for ws in workbook.worksheets:
        _place_on_sheet(ws)
    workbook.properties.modified = datetime.now(UTC).replace(tzinfo=None)
    out = io.BytesIO()
    _Writer(workbook, zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED)).save()
    return out.getvalue()


def _link_of(image: SheetImage) -> Hyperlink | None:
    """What a picture opens, or None. One that openpyxl placed itself has no link."""
    frame = getattr(image.anchor, "pic", None)
    return frame.nvPicPr.cNvPr.hlinkClick if frame is not None else None


def _place_on_sheet(ws: Worksheet) -> None:
    """Write where the pictures are, for the preview a Mac shows in Finder and Mail.

    A spreadsheet app goes by the cell a picture is in. That preview (Quick
    Look) does not: it reads the place and the size written inside the picture,
    which Excel also writes and openpyxl leaves out, and without them it shows
    no picture at all. So this counts as that preview does (measured on
    2026-12-22): a margin around the sheet, then 8 pixels for each character of
    a column's width, where Excel has 7. Excel takes no notice of it. A row's
    height is counted only when it is set.

    The rows are added up once for the sheet. Done again for each picture, that
    took longer than saving the workbook when there were 3,000.
    """
    waiting = []
    for image in ws._images:
        frame = getattr(image.anchor, "pic", None)
        if frame is not None and frame.spPr.xfrm is not None and frame.spPr.xfrm.off is None:
            waiting.append((frame.spPr.xfrm, image.anchor._from))
    if not waiting:
        return
    # How far in each column starts, and how far down each row does, in points.
    # A corner's column and row are counted from 0.
    columns = range(1, max(corner.col for _, corner in waiting) + 1)
    rows = range(1, max(corner.row for _, corner in waiting) + 1)
    widths = (ws.column_dimensions[get_column_letter(n)].width for n in columns)
    heights = (ws.row_dimensions[n].height or _DEFAULT_ROW for n in rows)
    left = list(accumulate((w * _PREVIEW_CHARACTER for w in widths), initial=_PREVIEW_MARGIN))
    top = list(accumulate(heights, initial=_PREVIEW_MARGIN))
    for place, corner in waiting:
        place.off = Point2D(
            pixels_to_EMU(round(left[corner.col] / _POINTS_PER_PIXEL)) + corner.colOff,
            pixels_to_EMU(round(top[corner.row] / _POINTS_PER_PIXEL)) + corner.rowOff,
        )


class _Writer(ExcelWriter):  # type: ignore[misc]  # openpyxl has no types
    """openpyxl's writer, with where a picture's link leads, and each image file once.

    It replaces the two steps of openpyxl's that write pictures. They are not
    part of its public interface, so an update of openpyxl can break this:
    ``test_export_pictures.py`` then fails. Rejected: writing the file with
    openpyxl and changing it afterwards, as this module did for a day. That
    writes every copy of an image and reads them all again to leave them out.
    """

    def __init__(self, workbook: Workbook, archive: zipfile.ZipFile) -> None:
        super().__init__(workbook, archive)
        #: Each image file, with the first picture that shows it.
        self._shown_by: dict[bytes, SheetImage] = {}

    def _write_drawing(self, drawing: SpreadsheetDrawing) -> None:
        """One sheet's pictures and charts, then the links of the pictures."""
        self._drawings.append(drawing)
        drawing._id = len(self._drawings)
        for chart in drawing.charts:
            self._charts.append(chart)
            chart._id = len(self._charts)
        links: list[Relationship] = []
        for image in drawing.images:
            first = self._shown_by.setdefault(image._data(), image)
            image._id = len(self._shown_by) if first is image else first._id
            link = _link_of(image)
            if link is not None:
                # openpyxl numbers a sheet's charts and pictures from 1.
                number = len(drawing.charts) + len(drawing.images) + len(links) + 1
                links.append(
                    Relationship(
                        Id=f"rId{number}", type="hyperlink", Target=link.id, TargetMode="External"
                    )
                )
                link.id = f"rId{number}"
        pictures = tostring(drawing._write())
        drawing._rels.extend(links)
        self._archive.writestr(drawing.path[1:], pictures)
        self._archive.writestr(get_rels_path(drawing.path)[1:], tostring(drawing._write_rels()))
        self.manifest.append(drawing)

    def _write_images(self) -> None:
        for data, image in self._shown_by.items():
            self._archive.writestr(image.path[1:], data)


__all__ = [
    "SHOWN_BOX",
    "Picture",
    "SavedPictures",
    "add_picture",
    "open_workbook",
    "save_workbook",
    "small_copy",
]
