"""Pictures in an Excel export (``audit.exports.pictures``).

The small copy (its size, what is behind a see-through image, what does not
come along, its number, and files that cannot be drawn or are too large), and a
picture's link: in the file as saved, on more than one sheet, and after the
workbook is read and saved again. What the LSA audit report does with them is in
``test_exports_lsa_report.py``.
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

import pytest
from openpyxl import Workbook
from PIL import Image, features
from support.xlsx_pictures import pictures_in

from audit.blob_store import BlobStore
from audit.exports.pictures import (
    SHOWN_BOX,
    Picture,
    SavedPictures,
    add_picture,
    open_workbook,
    save_workbook,
    small_copy,
)

_NAVY = (0, 39, 76)
_WHITE = (255, 255, 255)


def _file(image: Image.Image, kind: str = "PNG", **options: object) -> bytes:
    out = io.BytesIO()
    image.save(out, format=kind, **options)
    return out.getvalue()


def _copy(data: bytes) -> tuple[Picture, Image.Image]:
    picture = small_copy(data)
    assert picture is not None
    return picture, Image.open(io.BytesIO(picture.jpeg))


def _near(color: object, expected: tuple[int, int, int]) -> bool:
    """A JPEG or a WebP file can be a shade off."""
    assert isinstance(color, tuple)
    return all(abs(a - b) <= 6 for a, b in zip(color, expected, strict=True))


# --- The copy ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("size", "shown", "saved"),
    [
        # As large as fits, with its shape kept, and saved at twice that.
        ((4000, 1000), (240, 60), (480, 120)),
        ((600, 900), (106, 160), (213, 320)),
        # Smaller than the copy would be saved at: its own pixels.
        ((300, 200), (240, 160), (300, 200)),
        # Never made larger than it is.
        ((16, 16), (16, 16), (16, 16)),
        # Too thin to see, and still a picture.
        ((10, 5000), (1, 160), (1, 320)),
    ],
)
def test_a_copy_fits_the_box_and_is_saved_twice_as_sharp(
    size: tuple[int, int], shown: tuple[int, int], saved: tuple[int, int]
) -> None:
    picture, image = _copy(_file(Image.new("RGB", size, _NAVY)))
    assert (picture.width, picture.height) == shown
    assert picture.width <= SHOWN_BOX[0] and picture.height <= SHOWN_BOX[1]
    assert image.size == saved
    assert image.format == "JPEG"


@pytest.mark.parametrize(
    "kind",
    [
        "PNG",
        "JPEG",
        "GIF",
        "WEBP",
        "BMP",
        pytest.param(
            "AVIF",
            marks=pytest.mark.skipif(not features.check("avif"), reason="Pillow built without it"),
        ),
    ],
)
def test_every_kind_of_image_a_site_uses_can_be_shown(kind: str) -> None:
    _picture, image = _copy(_file(Image.new("RGB", (200, 100), _NAVY), kind))
    assert _near(image.getpixel((100, 50)), _NAVY)


def test_a_white_logo_is_put_on_dark_gray_and_a_dark_one_on_white() -> None:
    """On white, a white logo with a see-through background looks like an empty cell."""
    for ink, behind in ((_WHITE, (51, 51, 51)), (_NAVY, _WHITE)):
        logo = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
        logo.paste((*ink, 255), (50, 25, 150, 75))
        _picture, image = _copy(_file(logo))
        assert _near(image.getpixel((5, 5)), behind)
        assert _near(image.getpixel((100, 50)), ink)
    # Nothing to see at all is not an error.
    _picture, image = _copy(_file(Image.new("RGBA", (50, 50), (0, 0, 0, 0))))
    assert _near(image.getpixel((25, 25)), _WHITE)


def test_gray_in_16_bits_is_not_shown_as_white() -> None:
    _picture, image = _copy(_file(Image.new("I;16", (200, 100), 30_000)))
    assert _near(image.getpixel((100, 50)), (117, 117, 117))


def test_an_animation_gives_its_first_frame() -> None:
    first, second = (Image.new("RGB", (60, 40), color) for color in (_NAVY, _WHITE))
    _picture, image = _copy(_file(first, "GIF", save_all=True, append_images=[second]))
    assert _near(image.getpixel((30, 20)), _NAVY)


def test_a_photo_is_turned_the_right_way_and_leaves_its_notes_behind() -> None:
    photo = Image.new("RGB", (900, 600), _NAVY)
    notes = photo.getexif()
    notes[0x0112] = 6  # turned a quarter
    notes[0x010E] = "Taken at a private address"
    data = _file(photo, "JPEG", exif=notes.tobytes(), comment=b"Another note")
    picture, image = _copy(data)
    assert picture.height > picture.width
    assert not image.getexif()
    assert b"private" not in picture.jpeg and b"Another note" not in picture.jpeg


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not an image",
        b'<svg xmlns="http://www.w3.org/2000/svg"><text>Sale</text></svg>',
        # Cut short in the middle of the picture.
        _file(Image.effect_noise((400, 300), 60).convert("RGB"), "JPEG")[:3000],
    ],
)
def test_a_file_that_cannot_be_drawn_has_no_picture(data: bytes) -> None:
    assert small_copy(data) is None


def test_an_image_over_24_million_pixels_has_no_picture() -> None:
    """Its file can be small, and drawing it would take hundreds of megabytes."""
    largest = _file(Image.new("1", (6000, 4000)))
    assert small_copy(largest) is not None
    larger = _file(Image.new("1", (6001, 4000)))
    assert len(larger) < 10_000
    assert small_copy(larger) is None


def test_an_image_as_detailed_as_noise_has_a_picture() -> None:
    """Saved as the smallest JPEG it can be, it was too large for the library."""
    noise = hashlib.shake_256(b"noise").digest(480 * 320 * 3)
    picture, _image = _copy(_file(Image.frombytes("RGB", (480, 320), noise)))
    assert (picture.width, picture.height) == SHOWN_BOX


def test_each_saved_file_is_opened_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = BlobStore(tmp_path)
    _hash, file = store.store(_file(Image.new("RGB", (30, 20), _NAVY)), "image/png")
    opened: list[str] = []
    read = store.read

    def counted(path: str) -> bytes | None:
        opened.append(path)
        return read(path)

    monkeypatch.setattr(store, "read", counted)
    pictures = SavedPictures(store)
    for _time in range(2):
        found = pictures.of(file)
        assert found is not None and (found.width, found.height) == (30, 20)
        assert pictures.of("aa/missing.png") is None
    assert opened == [file, "aa/missing.png"]
    assert pictures.of(None) is None
    # A redacted copy asks for none, whatever is saved.
    assert SavedPictures(None).of(file) is None


# --- The picture's place, alt text and link ---------------------------------------


def _with_pictures() -> Workbook:
    """Two sheets with pictures: three with a link, one without."""
    picture = small_copy(_file(Image.new("RGB", (120, 80), _NAVY)))
    assert picture is not None
    book = Workbook()
    first = book.worksheets[0]
    first.title = "First"
    second = book.create_sheet("Second")
    for ws, coordinate, address in (
        (first, "B2", "https://example.org/a.png?w=1&h=2"),
        (first, "B3", None),
        (second, "A1", "https://example.org/b.png"),
        (second, "A2", "https://example.org/c.png"),
    ):
        add_picture(
            ws, coordinate, picture, alt=f"Picture for {coordinate}", below=21, link=address
        )
    return book


def _seen(data: bytes) -> list[tuple[str, str, str, str | None]]:
    return [(p.sheet, p.cell, p.alt, p.link) for p in pictures_in(data)]


_EXPECTED = [
    ("First", "B2", "Picture for B2", "https://example.org/a.png?w=1&h=2"),
    ("First", "B3", "Picture for B3", None),
    ("Second", "A1", "Picture for A1", "https://example.org/b.png"),
    ("Second", "A2", "Picture for A2", "https://example.org/c.png"),
]


def test_every_picture_has_its_own_link_on_every_sheet() -> None:
    assert _seen(save_workbook(_with_pictures())) == _EXPECTED


def test_links_and_alt_text_last_when_the_workbook_is_saved_again() -> None:
    """The draft notice reads the finished file and saves it again."""
    again = open_workbook(save_workbook(_with_pictures()))
    again.create_sheet("DRAFT NOTICE", 0)
    assert _seen(save_workbook(again)) == _EXPECTED


def test_a_long_address_is_a_link_too() -> None:
    """Addresses over 255 characters lost their link, 404 of 9,321 in real scans."""
    picture = small_copy(_file(Image.new("RGB", (120, 80), _NAVY)))
    assert picture is not None
    book = Workbook()
    address = "https://example.org/".ljust(2000, "a")
    add_picture(book.worksheets[0], "A1", picture, alt="", below=0, link=address)
    data = save_workbook(book)
    for saved in (data, save_workbook(open_workbook(data))):
        assert [found.link for found in pictures_in(saved)] == [address]


def test_an_image_shown_many_times_is_in_the_file_once() -> None:
    """A logo in 3,000 places made a workbook of 55 MB."""

    def image_files(data: bytes) -> int:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            return sum(name.startswith("xl/media/") for name in package.namelist())

    data = save_workbook(_with_pictures())  # the same image four times, on two sheets
    assert len(pictures_in(data)) == 4 and image_files(data) == 1
    # A second image is a second file, and each picture still shows its own.
    book = open_workbook(data)
    other = small_copy(_file(Image.new("RGB", (120, 80), _WHITE)))
    assert other is not None
    add_picture(book["Second"], "A3", other, alt="White", below=0)
    data = save_workbook(book)
    assert image_files(data) == 2
    for found in pictures_in(data):
        expected = _WHITE if found.alt == "White" else _NAVY
        assert _near(found.image.getpixel((60, 40)), expected), found.alt


def test_a_picture_is_the_right_size_inside_its_cell() -> None:
    [first, *_rest] = pictures_in(save_workbook(_with_pictures()))
    assert (first.width, first.height) == (120, 80)
    assert first.preview_size == (120, 80)
    assert first.top == 28  # 21 points


def test_a_copy_can_be_shown_smaller_and_never_larger() -> None:
    picture, _image = _copy(_file(Image.new("RGB", (480, 320), _NAVY)))
    assert (picture.width, picture.height) == (240, 160)
    small = picture.within((210, 90))
    assert (small.width, small.height) == (135, 90)
    assert small.jpeg == picture.jpeg
    assert picture.within((900, 900)) == picture


@pytest.mark.parametrize("size", [(900, 300), (300, 900), (12, 8)])
def test_a_number_stands_at_the_left_of_a_picture(size: tuple[int, int]) -> None:
    """As a list has it ("1."), so a cell with two pictures says which is which."""
    picture, _image = _copy(_file(Image.new("RGB", size, _NAVY)))
    numbers = set()
    for number in (1, 2, 3):
        numbered = picture.numbered(number, (210, 140))
        assert numbered.width <= 210 and numbered.height <= 140
        image = Image.open(io.BytesIO(numbered.jpeg))
        assert image.size == (numbered.width * 2, numbered.height * 2)
        # The image starts right of its number, and goes on to the right edge.
        start = next(x for x in range(image.width) if _near(image.getpixel((x, 4)), _NAVY))
        assert _near(image.getpixel((image.width - 4, 4)), _NAVY)
        beside = image.crop((0, 0, start - 4, 30)).convert("L")
        darkest, lightest = beside.getextrema()
        assert darkest < 30 and lightest > 245  # black on white
        # No part of the number is cut off at the edge.
        assert beside.crop((0, 0, 1, 30)).getextrema()[0] > 230
        numbers.add(beside.tobytes())
    assert len(numbers) == 3


def test_a_macs_preview_is_told_where_the_cell_is() -> None:
    """Finder and Mail read the place written in the picture, not its cell."""
    book = _with_pictures()
    ws = book["First"]
    ws.column_dimensions["A"].width = 10
    ws.row_dimensions[1].height = 30
    picture = small_copy(_file(Image.new("RGB", (120, 80), _NAVY)))
    assert picture is not None
    ws._images.clear()
    add_picture(ws, "B2", picture, alt="Placed", below=21)
    # Under rows whose height is not known, it is told nothing, and shows none.
    add_picture(ws, "B2", picture, alt="Not placed", below=21, in_mac_preview=False)
    found = {p.alt: p for p in pictures_in(save_workbook(book))}
    placed, unplaced = found["Placed"], found["Not placed"]
    # An 8 point margin, then 10 characters of 6 points, and 6 pixels in.
    # Then the same margin, row 1, and 21 points down.
    assert placed.preview_place == (round((8 + 60) / 0.75) + 6, round((8 + 30) / 0.75) + 28)
    assert unplaced.preview_place is None and unplaced.preview_size is None


def test_a_workbook_with_no_linked_picture_is_saved_as_openpyxl_saves_it() -> None:
    book = Workbook()
    book.worksheets[0]["A1"] = "Words"
    plain = io.BytesIO()
    book.save(plain)

    def parts(data: bytes) -> dict[str, bytes]:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            # The time it was saved is the one part that differs.
            return {n: package.read(n) for n in package.namelist() if n != "docProps/core.xml"}

    assert parts(save_workbook(book)) == parts(plain.getvalue())
