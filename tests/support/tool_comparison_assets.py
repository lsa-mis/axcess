"""Build the pictures and the sound clip for the tool-comparison test pages.

The two pages in ``tests/fixtures/tool_comparison`` have accessibility problems
on purpose (see that folder's README). Some of those problems need a real
picture or a real sound: words baked into a picture, a chart only colour can
read, a sound that starts by itself. This file draws them, so what each one
holds is exactly what this file says.

==========================  ==================================================
File                        What it holds
==========================  ==================================================
``logo.png``                A wave mark and the words "Fernhollow University".
``hero-research-boat.png``  A research boat at sea under a low sun.
``open-house-banner.png``   The open-house notice. All of its words are in
                            the picture: "OPEN HOUSE", "Saturday, April 12,
                            10 am to 2 pm", "Marine Science Hall. Register
                            by April 5."
``quote-okoye.png``         A pull quote set as a picture: "The reef is a
                            library. We are still learning to read it." and
                            "Dr. Imani Okoye, Reef Ecology Lab".
``news-kelp.png``           A kelp forest seen from below.
``news-buoy.png``           A data buoy on open water.
``news-lab.png``            Three sample flasks on a lab bench.
``ribbon-award.png``        A rosette that reads "AWARD WINNER 2026".
``wave-divider.png``        A wave line. Decoration only.
``tide-chart.png``          A line chart of high tide by month for 2025 and
                            2026. The two lines differ only in colour.
``btn-subscribe.png``       A button drawn as a picture, reading "Subscribe".
``captcha.png``             Bent letters to copy out: "F7K2Q".
``avatar-1.png`` to ``-3``  A plain head-and-shoulders figure.
``star-outline.png``        An empty star.
``star-filled.png``         A filled star.
``campus-map.png``          A campus map with three numbered pins.
``harbor-chime.wav``        Six seconds of bell notes. No speech.
``tide-gauge.webm``         A silent six-second animation, "How a tide gauge
                            works". Its three steps appear only as words on
                            screen: "1. A float inside the pipe rises and
                            falls with the water.", "2. A wire from the float
                            turns the wheel at the top.", "3. The wheel
                            records the height every six minutes."
==========================  ==================================================

Nothing here is random and no system font is used, so the pictures do not
depend on the computer that draws them. The people named in them are made up.
Run from the repository root::

    uv run python tests/support/tool_comparison_assets.py

The video is the one file a browser makes: Playwright's Chromium plays the
animation below and records it. It needs that browser installed, and its bytes
change on every run though the animation does not, so it is made only on
request::

    uv run python tests/support/tool_comparison_assets.py --video
"""

from __future__ import annotations

import math
import shutil
import struct
import sys
import tempfile
import wave
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "tool_comparison" / "assets"

NAVY = "#0b2545"
TEAL = "#0f766e"
AMBER = "#f59e0b"
WHITE = "#ffffff"
CLEAR = (0, 0, 0, 0)

# Every picture is drawn at twice its saved size and then shrunk. Pillow does
# not smooth the edges of shapes, and shrinking does.
SCALE = 2

Font = ImageFont.FreeTypeFont | ImageFont.ImageFont
Size = tuple[int, int]


def _font(size: int) -> Font:
    """Pillow's built-in font at ``size`` pixels, so no system font is needed."""
    return ImageFont.load_default(size=size)


def _rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def _gradient(size: Size, top: str, bottom: str) -> Image.Image:
    """A picture that fades from ``top`` to ``bottom``."""
    width, height = size
    start, end = _rgb(top), _rgb(bottom)
    image = Image.new("RGB", size)
    draw = ImageDraw.Draw(image)
    for y in range(height):
        share = y / max(height - 1, 1)
        color = tuple(round(start[i] + (end[i] - start[i]) * share) for i in range(3))
        draw.line([(0, y), (width, y)], fill=color)
    return image


def _wave(
    draw: ImageDraw.ImageDraw,
    size: Size,
    base: float,
    amplitude: float,
    length: float,
    phase: float,
    fill: str,
) -> None:
    """Fill everything below a sine line that runs across the picture at ``base``."""
    width, height = size
    crest = [(x, base + amplitude * math.sin((x + phase) / length)) for x in range(0, width + 8, 8)]
    draw.polygon([*crest, (width, height), (0, height)], fill=fill)


def _centered(
    draw: ImageDraw.ImageDraw, center_x: float, top: float, text: str, font: Font, fill: str
) -> None:
    left, _, right, _ = draw.textbbox((0, 0), text, font=font)
    draw.text((center_x - (right - left) / 2 - left, top), text, font=font, fill=fill)


def _spaced(
    draw: ImageDraw.ImageDraw,
    origin: tuple[float, float],
    text: str,
    font: Font,
    fill: str,
    spacing: float,
) -> None:
    x, y = origin
    for char in text:
        draw.text((x, y), char, font=font, fill=fill)
        x += draw.textlength(char, font=font) + spacing


def _save(image: Image.Image, name: str) -> None:
    width, height = image.size
    small = image.resize((width // SCALE, height // SCALE), Image.Resampling.LANCZOS)
    small.save(OUT_DIR / name, optimize=True)


def logo() -> None:
    """440 x 112. A wave mark and the words "Fernhollow University"."""
    image = Image.new("RGBA", (880, 224), CLEAR)
    draw = ImageDraw.Draw(image)
    draw.ellipse((8, 16, 200, 208), fill=TEAL)
    for row, top in enumerate((84, 128)):
        line = [(28 + x, top + 16 * math.sin((x + row * 30) / 22)) for x in range(0, 152, 4)]
        draw.line(line, fill=WHITE, width=12, joint="curve")
    draw.text((236, 22), "Fernhollow", font=_font(104), fill=NAVY)
    _spaced(draw, (242, 146), "UNIVERSITY", _font(44), TEAL, spacing=14)
    _save(image, "logo.png")


def hero() -> None:
    """960 x 640. A research boat at sea under a low sun."""
    size = (1920, 1280)
    image = _gradient(size, "#bfe9ff", "#f0fbff")
    draw = ImageDraw.Draw(image)
    draw.ellipse((1380, 180, 1640, 440), fill="#fde68a")
    for x, y in ((420, 300), (560, 240), (700, 330)):
        draw.arc((x, y, x + 70, y + 50), 200, 340, fill=NAVY, width=6)
        draw.arc((x + 60, y, x + 130, y + 50), 200, 340, fill=NAVY, width=6)
    _wave(draw, size, 760, 26, 70, 0, "#7dd3fc")
    draw.polygon([(700, 700), (1240, 700), (1160, 830), (780, 830)], fill=NAVY)
    draw.rectangle((860, 590, 1080, 700), fill=WHITE)
    for x in (890, 960, 1030):
        draw.rectangle((x, 620, x + 40, 660), fill="#38bdf8")
    draw.line([(980, 590), (980, 420)], fill=NAVY, width=10)
    draw.polygon([(985, 425), (1100, 470), (985, 515)], fill=AMBER)
    _wave(draw, size, 820, 30, 90, 40, "#38bdf8")
    _wave(draw, size, 930, 34, 110, 120, "#0ea5e9")
    _wave(draw, size, 1060, 38, 130, 10, "#0369a1")
    _save(image, "hero-research-boat.png")


def banner() -> None:
    """1200 x 270. The open-house notice, with every word baked into the picture."""
    size = (2400, 540)
    image = _gradient(size, NAVY, "#0f5f6e")
    draw = ImageDraw.Draw(image)
    draw.ellipse((1900, -160, 2560, 500), fill="#13828a")
    draw.ellipse((2080, 20, 2380, 320), fill="#fde68a")
    draw.text((120, 60), "OPEN HOUSE", font=_font(170), fill=WHITE)
    draw.text((126, 280), "Saturday, April 12, 10 am to 2 pm", font=_font(76), fill="#fde68a")
    draw.text((126, 390), "Marine Science Hall. Register by April 5.", font=_font(60), fill=WHITE)
    _save(image, "open-house-banner.png")


def quote() -> None:
    """640 x 270. A pull quote, set as a picture instead of as text."""
    image = Image.new("RGB", (1280, 540), "#ecfdf5")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 24, 540), fill=TEAL)
    draw.text((80, 10), '"', font=_font(220), fill="#5eead4")
    draw.text((100, 170), "The reef is a library. We are", font=_font(72), fill=NAVY)
    draw.text((100, 270), "still learning to read it.", font=_font(72), fill=NAVY)
    draw.text((100, 410), "Dr. Imani Okoye, Reef Ecology Lab", font=_font(44), fill=TEAL)
    _save(image, "quote-okoye.png")


def news_kelp() -> None:
    """600 x 375. A kelp forest seen from below."""
    size = (1200, 750)
    image = _gradient(size, "#22d3ee", "#083344")
    draw = ImageDraw.Draw(image)
    for index, x in enumerate(range(120, 1200, 170)):
        sway = 34 + 6 * (index % 3)
        stem = [
            (x + sway * math.sin(y / 70 + index), y) for y in range(140 + 40 * (index % 2), 760, 10)
        ]
        draw.line(stem, fill="#166534", width=22, joint="curve")
        for leaf, (px, py) in enumerate(stem[4::7]):
            center = px + (14 if leaf % 2 else -14)
            draw.ellipse((center - 44, py - 14, center + 44, py + 14), fill="#22c55e")
    for index in range(14):
        cx = 90 + (index * 83) % 1040
        cy = 80 + (index * 137) % 560
        radius = 8 + (index * 5) % 14
        draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius), outline="#cffafe", width=4
        )
    _save(image, "news-kelp.png")


def news_buoy() -> None:
    """600 x 375. A data buoy on open water."""
    size = (1200, 750)
    image = _gradient(size, "#fef3c7", "#bae6fd")
    draw = ImageDraw.Draw(image)
    _wave(draw, size, 470, 18, 80, 0, "#38bdf8")
    draw.polygon([(520, 520), (680, 520), (640, 250), (560, 250)], fill="#dc2626")
    draw.polygon([(534, 430), (666, 430), (654, 350), (546, 350)], fill=WHITE)
    draw.rectangle((585, 150, 615, 250), fill=NAVY)
    draw.ellipse((570, 100, 630, 160), fill=AMBER)
    draw.line([(600, 250), (700, 170)], fill=NAVY, width=6)
    _wave(draw, size, 520, 22, 100, 60, "#0ea5e9")
    _wave(draw, size, 620, 26, 120, 20, "#0369a1")
    _save(image, "news-buoy.png")


def news_lab() -> None:
    """600 x 375. Three sample flasks on a lab bench."""
    size = (1200, 750)
    image = _gradient(size, "#f1f5f9", "#e2e8f0")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 600, 1200, 750), fill="#94a3b8")
    for index, (x, liquid) in enumerate(((200, "#0d9488"), (500, "#f59e0b"), (800, "#2563eb"))):
        level = 430 + 30 * index
        spread = 80 * (level - 330) / 270
        draw.polygon(
            [(x + 66 - spread, level), (x + 114 + spread, level), (x + 192, 594), (x - 12, 594)],
            fill=liquid,
        )
        draw.rectangle((x + 60, 180, x + 120, 330), outline=NAVY, width=8)
        draw.polygon(
            [(x + 60, 330), (x + 120, 330), (x + 200, 600), (x - 20, 600)], outline=NAVY, width=8
        )
    _save(image, "news-lab.png")


def ribbon() -> None:
    """120 x 120. An award rosette whose only message is the words on it."""
    image = Image.new("RGBA", (240, 240), CLEAR)
    draw = ImageDraw.Draw(image)
    draw.polygon([(70, 150), (40, 236), (88, 212), (112, 240), (120, 160)], fill="#b45309")
    draw.polygon([(170, 150), (200, 236), (152, 212), (128, 240), (120, 160)], fill="#b45309")
    draw.ellipse((20, 4, 220, 204), fill=AMBER, outline=NAVY, width=8)
    for top, text, size in ((40, "AWARD", 40), (84, "WINNER", 40), (132, "2026", 36)):
        _centered(draw, 120, top, text, _font(size), NAVY)
    _save(image, "ribbon-award.png")


def divider() -> None:
    """1200 x 36. A wave line with no meaning: decoration only."""
    size = (2400, 72)
    image = Image.new("RGBA", size, CLEAR)
    draw = ImageDraw.Draw(image)
    _wave(draw, size, 30, 14, 60, 0, "#99f6e4")
    _wave(draw, size, 46, 12, 80, 50, "#5eead4")
    _save(image, "wave-divider.png")


def tide_chart() -> None:
    """900 x 450. Two lines that differ only in colour, under a colour-only legend."""
    image = Image.new("RGB", (1800, 900), WHITE)
    draw = ImageDraw.Draw(image)
    left, top, right, bottom = 180, 140, 1720, 720
    draw.text(
        (left, 40), "Average high tide, Fernhollow Harbor (metres)", font=_font(52), fill=NAVY
    )
    for step in range(5):
        y = bottom - step * (bottom - top) / 4
        draw.line([(left, y), (right, y)], fill="#e2e8f0", width=3)
        draw.text((left - 110, y - 24), f"{1 + step * 0.5:.1f}", font=_font(40), fill=NAVY)
    months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    xs = [left + index * (right - left) / 11 for index in range(12)]
    for x, month in zip(xs, months, strict=True):
        _centered(draw, x, bottom + 20, month, _font(36), NAVY)
    series = (
        ("2025", "#e11d48", (1.9, 2.0, 2.2, 2.3, 2.1, 1.8, 1.7, 1.8, 2.1, 2.4, 2.5, 2.2)),
        ("2026", "#16a34a", (2.0, 2.2, 2.5, 2.6, 2.4, 2.0, 1.9, 2.1, 2.4, 2.7, 2.8, 2.6)),
    )
    for index, (label, color, values) in enumerate(series):
        line = [
            (x, bottom - (value - 1) / 2 * (bottom - top))
            for x, value in zip(xs, values, strict=True)
        ]
        draw.line(line, fill=color, width=8, joint="curve")
        swatch = left + index * 260
        draw.rectangle((swatch, 826, swatch + 60, 862), fill=color)
        draw.text((swatch + 76, 820), label, font=_font(40), fill=NAVY)
    draw.line([(left, top), (left, bottom), (right, bottom)], fill=NAVY, width=5)
    _save(image, "tide-chart.png")


def subscribe_button() -> None:
    """160 x 44. A button drawn as a picture, with its word inside the picture."""
    image = Image.new("RGBA", (320, 88), CLEAR)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, 319, 87), radius=20, fill=TEAL)
    _centered(draw, 160, 16, "Subscribe", _font(46), WHITE)
    _save(image, "btn-subscribe.png")


def captcha() -> None:
    """220 x 76. Bent letters to copy out, the way a sign-in puzzle shows them."""
    image = Image.new("RGB", (440, 152), "#f1f5f9")
    draw = ImageDraw.Draw(image)
    for index in range(7):
        y = 14 + index * 20
        draw.line(
            [(0, y + (index * 37) % 30), (440, y + (index * 53) % 40)], fill="#cbd5e1", width=3
        )
    for index, (char, angle) in enumerate(zip("F7K2Q", (-18, 12, -8, 20, -14), strict=True)):
        tile = Image.new("RGBA", (110, 130), CLEAR)
        ImageDraw.Draw(tile).text((22, 8), char, font=_font(96), fill=NAVY)
        tile = tile.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
        image.paste(tile, (12 + index * 68, 10 + (index % 2) * 8), tile)
    draw.arc((-40, 30, 480, 200), 190, 350, fill="#64748b", width=4)
    _save(image, "captcha.png")


def avatar(name: str, background: str, skin: str, shirt: str) -> None:
    """96 x 96. A plain head-and-shoulders figure, shown beside the person's name."""
    image = Image.new("RGBA", (192, 192), CLEAR)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 192, 192), fill=background)
    draw.ellipse((28, 124, 164, 284), fill=shirt)
    draw.ellipse((60, 40, 132, 122), fill=skin)
    mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask).ellipse((0, 0, 191, 191), fill=255)
    image.putalpha(mask)
    _save(image, name)


def star(name: str, *, filled: bool) -> None:
    """48 x 48. The star on the "save this course" button, empty or filled."""
    image = Image.new("RGBA", (96, 96), CLEAR)
    draw = ImageDraw.Draw(image)
    points = []
    for index in range(10):
        radius = 42 if index % 2 == 0 else 18
        angle = -math.pi / 2 + index * math.pi / 5
        points.append((48 + radius * math.cos(angle), 48 + radius * math.sin(angle)))
    draw.polygon(points, fill=AMBER if filled else None, outline="#b45309", width=6)
    _save(image, name)


def campus_map() -> None:
    """640 x 416. A campus map with three numbered pins."""
    image = Image.new("RGB", (1280, 832), "#dcfce7")
    draw = ImageDraw.Draw(image)
    water = [(0, 560), (300, 600), (640, 520), (980, 610), (1280, 560), (1280, 832), (0, 832)]
    draw.polygon(water, fill="#7dd3fc")
    draw.line([(0, 300), (1280, 240)], fill="#94a3b8", width=34)
    draw.line([(520, 0), (600, 560)], fill="#94a3b8", width=34)
    buildings = (
        (120, 60, 400, 210),
        (700, 40, 1020, 180),
        (720, 320, 1100, 480),
        (140, 360, 440, 500),
    )
    for box in buildings:
        draw.rounded_rectangle(box, radius=18, fill="#f8fafc", outline=NAVY, width=6)
    for number, (x, y) in enumerate(((260, 150), (860, 130), (910, 420)), start=1):
        draw.polygon([(x - 34, y - 30), (x + 34, y - 30), (x, y + 44)], fill="#dc2626")
        draw.ellipse((x - 40, y - 84, x + 40, y - 4), fill="#dc2626")
        _centered(draw, x, y - 78, str(number), _font(56), WHITE)
    _save(image, "campus-map.png")


def chime() -> None:
    """Six seconds of bell notes: a sound a page can start by itself. No speech."""
    rate = 8000
    note_length = rate // 2
    notes = (523.25, 659.25, 783.99, 659.25, 880.0, 783.99, 659.25, 523.25)
    tune = (*notes, 587.33, 783.99, 659.25, 523.25)
    frames = bytearray()
    for frequency in tune:
        for index in range(note_length):
            fade = math.exp(-3.2 * index / note_length)
            turn = 2 * math.pi * frequency * index / rate
            sample = 0.24 * fade * (math.sin(turn) + 0.35 * math.sin(2 * turn))
            frames += struct.pack("<h", int(sample * 32767))
    with wave.open(str(OUT_DIR / "harbor-chime.wav"), "wb") as clip:
        clip.setnchannels(1)
        clip.setsampwidth(2)
        clip.setframerate(rate)
        clip.writeframes(bytes(frames))


# The animation the video records. Nothing in it flashes: the water, the float
# and the wheel move slowly, and each step fades in and out once.
_TIDE_GAUGE_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>How a tide gauge works</title><style>
html, body { margin: 0; height: 100%; overflow: hidden; background: #e0f2fe;
  font-family: system-ui, sans-serif; color: #0b2545; }
.sea { position: absolute; left: 0; right: 0; bottom: 0; height: 90px; background: #0ea5e9;
  animation: tide 6.3s ease-in-out infinite; }
.pipe { position: absolute; left: 330px; top: 60px; bottom: 0; width: 48px;
  border: 5px solid #0b2545; border-bottom: 0; background: rgba(255, 255, 255, .5); }
.float { position: absolute; left: 340px; bottom: 80px; width: 28px; height: 20px;
  border-radius: 5px; background: #f59e0b; animation: float 6.3s ease-in-out infinite; }
.wheel { position: absolute; left: 326px; top: 16px; width: 56px; height: 56px;
  box-sizing: border-box; border: 7px dashed #0b2545; border-radius: 50%;
  animation: spin 6.3s ease-in-out infinite; }
h1 { position: absolute; left: 20px; top: 14px; margin: 0; font-size: 20px; }
p { position: absolute; left: 20px; width: 280px; margin: 0; font-size: 18px; line-height: 1.3;
  opacity: 0; animation: show 6.3s linear infinite; }
.a { top: 70px; }
.b { top: 140px; animation-delay: 2.1s; }
.c { top: 210px; animation-delay: 4.2s; }
@keyframes tide { 0%, 100% { height: 90px; } 50% { height: 170px; } }
@keyframes float { 0%, 100% { bottom: 80px; } 50% { bottom: 160px; } }
@keyframes spin { 0%, 100% { transform: rotate(0); } 50% { transform: rotate(200deg); } }
@keyframes show { 0% { opacity: 0; } 5%, 29% { opacity: 1; } 33%, 100% { opacity: 0; } }
</style></head><body>
<h1>How a tide gauge works</h1>
<div class="sea"></div><div class="pipe"></div><div class="float"></div><div class="wheel"></div>
<p class="a">1. A float inside the pipe rises and falls with the water.</p>
<p class="b">2. A wire from the float turns the wheel at the top.</p>
<p class="c">3. The wheel records the height every six minutes.</p>
</body></html>"""


def tide_gauge_video() -> None:
    """480 x 270, about six seconds, no sound: the animation above, recorded once through."""
    from playwright.sync_api import sync_playwright

    size = {"width": 480, "height": 270}
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport=size, record_video_dir=folder, record_video_size=size
        )
        page = context.new_page()
        page.set_content(_TIDE_GAUGE_HTML)
        page.wait_for_timeout(6400)
        video = page.video
        context.close()
        browser.close()
        if video is None:
            raise RuntimeError("The browser did not record a video.")
        shutil.copyfile(video.path(), OUT_DIR / "tide-gauge.webm")


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if "--video" in sys.argv[1:]:
        tide_gauge_video()
    logo()
    hero()
    banner()
    quote()
    news_kelp()
    news_buoy()
    news_lab()
    ribbon()
    divider()
    tide_chart()
    subscribe_button()
    captcha()
    avatar("avatar-1.png", "#fde68a", "#8d5524", "#0f766e")
    avatar("avatar-2.png", "#bae6fd", "#f1c27d", "#0b2545")
    avatar("avatar-3.png", "#fecaca", "#c68642", "#7c3aed")
    star("star-outline.png", filled=False)
    star("star-filled.png", filled=True)
    campus_map()
    chime()
    print(f"Wrote {len(list(OUT_DIR.iterdir()))} files to {OUT_DIR}")


if __name__ == "__main__":
    main()
