"""The motion check's labelled real pages (AGENTS.md, "real pages first").

One entry per video that starts by itself: the page, the video's element
locator (CSS selector) as the check reports it, what the check should say
about it, and why we believe that.

``expected``:
- ``fail``: it moves for more than five seconds and nothing on the page stops
  it, so the page fails SC 2.2.2.
- ``not fail``: the page has a pause button of its own. Pressed by keyboard, it
  stopped the video and started it again.
- ``unclear``: there is a control, and whether it is enough is for a person to
  decide. The right answer is Not sure. Listed, not scored.
- ``disputed``: the source and what the page shows disagree. Listed, not
  scored, until an expert decides.

``basis``:
- ``source``: an outside source says so (``note`` has its address), and it was
  seen in the browser too.
- ``seen``: no outside source that could be read. Seen in the browser only: the
  video still moved after six seconds, no control showed under the mouse, and
  no Tab stop was one.

Every page here was used to build ``pause_control.py``, so the set shows that
the check does what it was built for. It is not an independent measure.
Labelled 2026-12-24 by the developer's agent, who looked at a screenshot of
every video, not by accessibility experts: this is evidence, not validation.

Left out, because no video of theirs started by itself for more than five
seconds on that day: aaltokoskicompany.fi, apple.com, barretstown.org,
f-secure.com, halti.fi, harvard.edu, mirrorline.se, oumnh.ox.ac.uk,
pinecast.com, stadt-umland.at. Two design systems (Lehigh, Maryland) show
theirs in a frame, which the check does not look into; Lehigh's is a copy in
``tests/integration/test_pause_control.py``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RealVideo:
    id: str
    url: str
    selector: str
    expected: str
    basis: str
    note: str


_LOOKED = "Every control and Tab stop on the page was looked at; none stops it."
_BY_SCRIPT = " A script starts it (no autoplay attribute), so the check does not look at it."

PAGES: list[RealVideo] = [
    # ------------------------------------------------------------- fail
    RealVideo(
        "americabydesign",
        "https://americabydesign.gov/",
        "video.absolute",
        "fail",
        "source",
        "annaecook.com/writing/2026/2/2/accessible-design-is-digital-infrastructure names this "
        "video and 2.2.2 (2026-02-02).",
    ),
    RealVideo(
        "silmaasema",
        "https://www.silmaasema.fi/",
        "video.header-video",
        "fail",
        "source",
        "Its own statement (Finnish) names the home page's video and 2.2.2: "
        "silmaasema.fi/artikkeli/saavutettavuusseloste.html.",
    ),
    RealVideo(
        "gobelins",
        "https://www.gobelins.fr/",
        "video",
        "fail",
        "source",
        "Its own statement (French) says that this video should have a way to pause it, "
        "without a criterion's number: gobelins.fr/accessibilite.",
    ),
    RealVideo(
        "av360",
        "https://av360.io/",
        "video",
        "fail",
        "source",
        "Its own statement (German) names the video at the top of the home page and 2.2.2, "
        "checked again on 2026-10-30: av360.io/barrierefreiheit.html.",
    ),
    RealVideo(
        "oldvic",
        "https://oldvic.ac.uk/",
        "video",
        "fail",
        "source",
        "Its own statement names the home page's video and 2.2.2: "
        "oldvic.ac.uk/website-accessibility-statement/.",
    ),
    RealVideo(
        "maversystem",
        "https://www.maversystem.com/",
        "video#heroVideo",
        "fail",
        "source",
        "Its own statement (Spanish, 2026-09-21) names the videos behind its page headers and "
        "2.2.2: maversystem.com/maversystem-accesibilidad.html." + _BY_SCRIPT,
    ),
    RealVideo(
        "nanocentre",
        "https://nanocentre.tno.nl/nl/",
        "video.background-video",
        "fail",
        "seen",
        _LOOKED + " The Dutch government's register had it as a 2.2.2 failure in an entry that "
        "has since been replaced.",
    ),
    RealVideo(
        "lsa-hub",
        "https://lsa.umich.edu/opportunityhub",
        "video.hub-video-background",
        "fail",
        "seen",
        _LOOKED,
    ),
    RealVideo(
        "studentsunionucl",
        "https://studentsunionucl.org/",
        "video#bgvideo",
        "fail",
        "seen",
        _LOOKED + " UCL has a statement about this site; its page refused the visit." + _BY_SCRIPT,
    ),
    # --------------------------------------------------------- not fail
    RealVideo(
        "sc-employment",
        "https://sc.edu/about/employment/",
        "video#player1",
        "not fail",
        "seen",
        "Pause Background Video, on the video, a sibling of its box.",
    ),
    RealVideo(
        "sc-admissions",
        "https://sc.edu/admissions-at-sc/undergraduate-admissions/",
        "video#player1",
        "not fail",
        "seen",
        "The same template as sc-employment, so not a second opinion.",
    ),
    RealVideo(
        "olympicfoods",
        "https://www.olympicfoods.co.uk/",
        "video",
        "not fail",
        "source",
        "Pause background video, on the video; its own statement names it and 2.2.2: "
        "olympicfoods.co.uk/accessibility/. Pause slideshow, on the same video, is another "
        "control's. A chat button covers most of the right one in a window 1440 pixels wide.",
    ),
    RealVideo(
        "nasa",
        "https://www.nasa.gov/",
        "video.hds-video-background",
        "not fail",
        "seen",
        "Its button is on the video." + _BY_SCRIPT,
    ),
    RealVideo(
        "github",
        "https://github.com/",
        "video[class*=HeroSequence__video]",
        "not fail",
        "seen",
        "Pause the product walkthrough, under the video." + _BY_SCRIPT,
    ),
    # ------------------------------------------------ listed, not scored
    RealVideo(
        "umdearborn",
        "https://umdearborn.edu/",
        "video",
        "unclear",
        "seen",
        "Pause Background Video is text in a span: it stops the video with the mouse, and no "
        "Tab press of 58 reached it.",
    ),
    RealVideo(
        "kite-surfers",
        "https://www.kite-surfers.de/en",
        r"video#\37 54e2910-287e-c484-8289-26de841fddd6-video",
        "disputed",
        "source",
        "Its own statement (German, 2025-06-24) says that the home page's video cannot be "
        "paused, with 2.2.2: kite-surfers.de/en/barrierefreiheit. It now has Pause background "
        "video, which works by keyboard. The statement looks out of date.",
    ),
]
