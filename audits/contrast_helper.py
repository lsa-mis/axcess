"""WCAG contrast check for the app's own colours.

Reads the colour tokens from the app's stylesheet, so it cannot drift from
what the app draws, and checks every text colour on every surface it can land
on, in each theme, contrast setting and colour-vision setting.

    python audits/contrast_helper.py            # check every pair; exit 1 if one fails
    python audits/contrast_helper.py --all      # the same, and print every pair
    python audits/contrast_helper.py FG BG      # the ratio for one pair of hex colours

Text must reach 7:1 (SC 1.4.6 Contrast (Enhanced), Level AAA; AA asks 4.5:1).
Field outlines and focus rings must reach 3:1 (SC 1.4.11 Non-text Contrast,
Level AA). Text that scrolls through the shadow of the sidebar or the top bar
must keep 4.5:1 there. Adding a colour means adding its pairs to ``TEXT`` or ``OUTLINES``.
"""

from __future__ import annotations

import re
import sys
from itertools import product
from pathlib import Path
from statistics import NormalDist


def srgb_to_linear(channel_8bit: int) -> float:
    c = channel_8bit / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return 0.2126 * srgb_to_linear(r) + 0.7152 * srgb_to_linear(g) + 0.0722 * srgb_to_linear(b)


def contrast(c1: str, c2: str) -> float:
    l1, l2 = luminance(c1), luminance(c2)
    if l1 < l2:
        l1, l2 = l2, l1
    return (l1 + 0.05) / (l2 + 0.05)


def mix(over: str, alpha: float, under: str) -> str:
    """The solid colour a see-through one makes on top of another."""
    channels = zip(
        (int(over[i : i + 2], 16) for i in (1, 3, 5)),
        (int(under[i : i + 2], 16) for i in (1, 3, 5)),
        strict=True,
    )
    return "#" + "".join(f"{round(a * alpha + b * (1 - alpha)):02X}" for a, b in channels)


def grade(ratio: float, *, large_text: bool = False) -> str:
    """Return AAA / AA / fail label per WCAG 1.4.6 (AAA) and 1.4.3 (AA)."""
    aaa_threshold = 4.5 if large_text else 7.0
    aa_threshold = 3.0 if large_text else 4.5
    if ratio >= aaa_threshold:
        return "AAA"
    if ratio >= aa_threshold:
        return "AA"
    return "FAIL"


STYLES = Path(__file__).resolve().parent.parent / "src/audit/web/frontend/src/styles.css"

SURFACES = ("surface", "surface-subtle", "surface-well", "surface-muted", "surface-raised")
# The page and the two ends of the light on it (--wash). The light only moves
# between these three colours, so text that passes on each passes on all of it.
PAGE = ("page", "wash-cool", "wash-warm")
SURFACES = (*SURFACES, *PAGE)
# Text colour -> the surfaces it lands on.
TEXT: dict[str, tuple[str, ...]] = {
    # A quiet button while pointed at, and the chosen option in Settings.
    "fg": (*SURFACES, "surface-lifted"),
    "fg-muted": SURFACES,
    "fg-subtle": SURFACES,
    "fg-accent": SURFACES,
    "umich-blue": SURFACES,
    "umich-blue-soft": SURFACES,
    "fg-inverse": ("umich-blue", "umich-blue-600"),
    "surface-inverse-fg": ("surface-inverse",),
    "surface-inverse-fg-subtle": ("surface-inverse",),
    "action-fg": ("action", "action-hover"),
    # "3 checked" (ReviewPill, components/ui.tsx). Its line is fg-subtle, and
    # "All 19 checked" is surface-inverse with its own ink.
    "review-ink": ("review",),
    "ok": (*SURFACES, "ok-bg"),
    **{f"sev-{s}": (*SURFACES, f"sev-{s}-bg") for s in ("critical", "major", "minor", "info")},
}
# Outlines and rings that a reader needs in order to find a control.
OUTLINES: dict[str, tuple[str, ...]] = {
    "border-strong": SURFACES,
    "umich-blue": SURFACES,
    "scrollbar": ("surface",),
    "surface-inverse": ("surface",),  # the filled pill, "All 19 checked"
}

# See-through fills: (what is laid on, how strongly, the text colours on it).
# A quiet button, a notice and a tag are a tint over whatever surface they sit
# on.
TINTS: tuple[tuple[str, float, tuple[str, ...], tuple[str, ...]], ...] = (
    ("umich-blue", 0.15, ("fg",), SURFACES),
    # A tag in a table sits on every row colour, the highlighted one too
    # (surface-muted). Blue words on this tint fail there in the dark theme, so
    # only tags and notices that never sit in a row may use them.
    ("umich-blue", 0.10, ("fg",), SURFACES),
    ("umich-blue", 0.10, ("fg-muted", "umich-blue"), ("surface", *PAGE)),
    ("fg", 0.08, ("fg", "fg-muted"), SURFACES),
)

# The shadows of the bars that the page scrolls under or sits beside. They lie
# over the page's own words, darkest at the bar's edge, so every text pair is
# checked there too. It is one or two pixels that words only pass through, so
# the limit is 4.5:1 (SC 1.4.3, Level AA), not the 7:1 they have at rest.
BAR_SHADOWS = ("shadow-sidebar", "shadow-topbar")
SHADOW_LAYER = r"0 0 (\d+)px(?: (\d+)px)? rgb\((\d+) (\d+) (\d+) / ([\d.]+)\)"

THEMES = ("light", "dark")
CONTRASTS = ("default", "more", "high")
VISIONS = ("default", "protan", "deutan", "tritan")


def _attributes(selector: str) -> dict[str, str]:
    return dict(re.findall(r'\[data-([a-z-]+)="([^"]+)"\]', selector))


def read_tokens(css: str, theme: str, contrast_level: str, vision: str) -> dict[str, str]:
    """The colour tokens in force for one combination of settings.

    Applies every ``:root`` rule that matches, the less specific first, as the
    browser does.
    """
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    chosen = {"theme": theme, "contrast": contrast_level, "color-vision": vision}
    rules: list[tuple[int, int, str]] = []
    for order, match in enumerate(re.finditer(r"([^{}]+)\{([^{}]*)\}", css)):
        # An at-rule with no block ("@tailwind utilities;") can come before it.
        for selector in match[1].split(";")[-1].split(","):
            selector = selector.strip()
            if not re.fullmatch(r':root(\[data-[a-z-]+="[^"]+"\])*', selector):
                continue
            wanted = _attributes(selector)
            if all(chosen.get(name) == value for name, value in wanted.items()):
                rules.append((len(wanted), order, match[2]))
    tokens: dict[str, str] = {}
    for _, _, declarations in sorted(rules):
        for name in BAR_SHADOWS:
            if found := re.search(rf"--{name}:([^;]+);", declarations):
                tokens[name] = found[1]
        for name, *rgb in re.findall(r"--c-([a-z0-9-]+):\s*(\d+) (\d+) (\d+)", declarations):
            tokens[name] = "#{:02X}{:02X}{:02X}".format(*map(int, rgb))
    return tokens


def shadow_at_edge(value: str) -> tuple[str, float]:
    """The colour of a bar's shadow and its strength at the bar's edge.

    A blur fades as a normal curve whose deviation is half its radius, and a
    spread moves that curve outwards (CSS Backgrounds and Borders Level 3).
    """
    colour, see_through = "", 1.0
    for blur, spread, red, green, blue, alpha in re.findall(SHADOW_LAYER, value):
        colour = f"#{int(red):02X}{int(green):02X}{int(blue):02X}"
        at_edge = NormalDist().cdf(int(spread or 0) / (int(blur) / 2))
        see_through *= 1 - float(alpha) * at_edge
    if not colour:
        raise ValueError(f"No shadow layer read from {value!r}")
    return colour, 1 - see_through


def check(*, show_all: bool = False) -> int:
    """Print failures (or every pair) and return how many pairs fail."""
    css = STYLES.read_text(encoding="utf-8")
    failures = checked = 0
    lowest: dict[tuple[str, str], tuple[float, str]] = {}
    for theme, level, vision in product(THEMES, CONTRASTS, VISIONS):
        tokens = read_tokens(css, theme, level, vision)
        where = f"{theme}, contrast {level}, colour vision {vision}"
        # (kind, ratio needed, text or outline, its colour, what is behind it, its colour)
        pairs = [
            (kind, needed, ink, tokens[ink], ground, tokens[ground])
            for kind, needed, table in (("text", 7.0, TEXT), ("outline", 3.0, OUTLINES))
            for ink, grounds in table.items()
            for ground in grounds
        ]
        for tint, alpha, inks, grounds in TINTS:
            colour = tokens.get(tint, tint)
            pairs += [
                ("text", 7.0, ink, tokens[ink], f"{tint} {alpha:.0%} over {ground}", behind)
                for ground in grounds
                for behind in [mix(colour, alpha, tokens[ground])]
                for ink in inks
            ]
        at_rest = [pair for pair in pairs if pair[0] == "text"]
        for name in BAR_SHADOWS:
            shade, alpha = shadow_at_edge(tokens[name])
            pairs += [
                (
                    "text in a bar's shadow",
                    4.5,
                    ink,
                    mix(shade, alpha, colour),
                    f"{ground} under {name}",
                    mix(shade, alpha, behind),
                )
                for _, _, ink, colour, ground, behind in at_rest
            ]
        for kind, needed, ink, colour, ground, behind in pairs:
            ratio = contrast(colour, behind)
            checked += 1
            failed = ratio < needed
            failures += failed
            if (theme, kind) not in lowest or ratio < lowest[theme, kind][0]:
                lowest[theme, kind] = (ratio, f"{ink} on {ground} ({where})")
            if failed or show_all:
                mark = "FAIL" if failed else "ok  "
                print(f"{mark} {ratio:5.2f}:1 (needs {needed:g}) {ink} on {ground}: {where}")
    for (theme, kind), (ratio, pair) in lowest.items():
        print(f"Lowest {kind} contrast, {theme}: {ratio:.2f}:1, {pair}")
    print(f"{checked} pairs checked, {failures} failed.")
    return failures


if __name__ == "__main__":
    if len(sys.argv) == 3:
        fg, bg = sys.argv[1], sys.argv[2]
        r = contrast(fg, bg)
        print(f"{fg} on {bg}: {r:.2f}:1, {grade(r)} (normal text)")
        print(f"{fg} on {bg}: {r:.2f}:1, {grade(r, large_text=True)} (large text)")
    else:
        sys.exit(1 if check(show_all="--all" in sys.argv) else 0)
