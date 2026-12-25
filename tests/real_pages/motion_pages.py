"""The motion check's labelled real pages (AGENTS.md, "real pages first").

One entry per video that starts by itself: the page, the video's element
locator (CSS selector), what the check should say about it, and why we believe
that. In a slideshow the locator matches the video of every slide, and the one
that showed counts.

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

``limit``: why the check does not look at the video, when that is a limit we
know. It then says nothing about it, whatever the page does:
- ``frame``: the video is in a YouTube or Vimeo frame, and ``selector`` is the
  frame's.
- ``further down``: a silent video that waits until somebody scrolls to it.

The first group was used to build ``pause_control.py``, so it shows that the
check does what it was built for. The second group was chosen later, by what
sources say about the pages. The check saw each of them once before anything
was changed for them, and those first answers are its only independent measure
(``DETECTION_EFFICACY.md``). Three of them then changed the check: ecista,
asalaser and drfz.

Labelled 2026-12-24 by the developer's agent, who looked at a screenshot of
every video, not by accessibility experts: this is evidence, not validation.

Left out, because no video of theirs started by itself for more than five
seconds on that day: aaltokoskicompany.fi, apple.com, barretstown.org,
f-secure.com, halti.fi, harvard.edu, hibikegroningen.nl, lerheu.fr,
mirrorline.se, oumnh.ox.ac.uk, pinecast.com, stadt-umland.at, uwe.ac.uk. Two
design systems (Lehigh, Maryland) show theirs in a frame that holds only an
example; Lehigh's is a copy in ``tests/integration/test_pause_control.py``.
A third one (Western Washington) no longer shows it. ucl.dk lets only people in.
On xaver.com and onepercentfortheplanet.org the videos are further down, and
their buttons could not be tried by keyboard.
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
    limit: str = ""


_LOOKED = "Every control and Tab stop on the page was looked at; none stops it."
_BY_SCRIPT = " A script starts it (no autoplay attribute)."

PAGES: list[RealVideo] = [
    # ================================================ used to build the check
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
    # ============================== seen by the check before it knew them: fail
    RealVideo(
        "landvolk",
        "https://landvolkdienste-vorsorge.de/",
        "video[id^=background-video]",
        "fail",
        "source",
        "Its own statement (German, 2026-10-12) says that the home page's video starts by itself "
        "and cannot be stopped, without a criterion's number: "
        "landvolkdienste-vorsorge.de/erklaerung-barrierefreiheit/.",
    ),
    RealVideo(
        "aarhushf",
        "https://aarhushfogvuc.dk/",
        "video.elementor-background-video-hosted",
        "fail",
        "source",
        "The Danish government's register (2025-05-20) names the video at the top of the home "
        "page, under Pause, Stop, Hide: was.digst.dk/aarhushfogvuc-dk.",
    ),
    RealVideo(
        "museo",
        "https://hotellijaravintolamuseo.fi/",
        "video.hero-video",
        "fail",
        "source",
        "Its own statement (Finnish, 2025-01-09) says that the home page's video cannot be "
        "stopped, without a criterion's number: "
        "hotellijaravintolamuseo.fi/saavutettavuusseloste/.",
    ),
    RealVideo(
        "ecista",
        "https://ecista.com/",
        "video.elementor-background-video-hosted",
        "fail",
        "source",
        "Its own statement (Italian, 2026-10-20) names the background video and 2.2.2: "
        "ecista.com/dichiarazione-di-accessibilita/. It lasts 5.0 seconds and repeats, and the "
        "check missed it at first. Pausa animazioni, in the site's accessibility menu, was not "
        "tried.",
    ),
    RealVideo(
        "roboplast",
        "https://roboplast.com/en",
        "video",
        "fail",
        "source",
        "Its own statement (2025-09-23) names the home page's video and 2.2.2: "
        "roboplast.com/en/accessibility-statement. Bloccare animazioni, in the site's "
        "accessibility menu, was not tried.",
    ),
    RealVideo(
        "marennes",
        "https://www.marenneshiersbrouage.fr/",
        "iframe[src*=youtube]",
        "fail",
        "source",
        "An audit of 2026-10-03 names the video at the top of the home page and 13.8, the French "
        "number for 2.2.2: marenneshiersbrouage.fr/accessibilite/.",
        limit="frame",
    ),
    RealVideo(
        "lemans",
        "https://www.lemansattractivite.fr/",
        "iframe.elementor-background-video-embed",
        "fail",
        "source",
        "An audit of 2026-10-01 names the video in the home page's header and 13.8: "
        "lemansattractivite.fr/accessibilite/.",
        limit="frame",
    ),
    RealVideo(
        "hautstolosans",
        "https://www.hautstolosans.fr/",
        "iframe[src*=youtube]",
        "fail",
        "source",
        "An audit of 2026-07-13 names the home page's video and 13.8: "
        "hautstolosans.fr/accessibilite/.",
        limit="frame",
    ),
    RealVideo(
        "doue",
        "https://www.doue-en-anjou.fr/",
        "iframe[src*=youtube]",
        "fail",
        "source",
        "An audit of 2026-06-30 names the home page's video and 13.8: "
        "doue-en-anjou.fr/accessibilite/.",
        limit="frame",
    ),
    RealVideo(
        "luebecker",
        "https://www.luebecker-bucht-ostsee.de/",
        "iframe[src*=vimeo]",
        "fail",
        "source",
        "Its own statement (German, 2026-01-21) says that the home page's video cannot always be "
        "paused, under Pause, Stop, Hide: luebecker-bucht-ostsee.de/barrierefreiheit.",
        limit="frame",
    ),
    RealVideo(
        "mandarina",
        "https://www.mandarinaduckfragrances.com/",
        "video",
        "fail",
        "source",
        "Its own statement (Italian, 2026-09-29, a PDF under /assets/pdf/it/) says that some "
        "decorative videos last more than five seconds and have no control. This one starts when "
        "it comes into view.",
        limit="further down",
    ),
    # ------------------------------------------------------------- the same: not fail
    RealVideo(
        "hoherhahn",
        "https://hoherhahn.de/",
        "video",
        "not fail",
        "source",
        "Video anhalten, on the video; its own statement (Dutch, 2026-10-16) says that videos "
        "have a button of their own: hoherhahn.de/shh/nl/barrierefreiheit.",
    ),
    RealVideo(
        "zasio",
        "https://zasio.com/",
        "video.mast-video",
        "not fail",
        "source",
        "Pause animation, on the video; its own report (2026-11-07) names it and 2.2.2: "
        "zasio.com/accessibility/conformance-report/." + _BY_SCRIPT,
    ),
    RealVideo(
        "stanford",
        "https://www.stanford.edu/",
        "[data-testid=hero-carousel] video",
        "not fail",
        "seen",
        "Pause video, on the video." + _BY_SCRIPT,
    ),
    RealVideo(
        "utexas",
        "https://www.utexas.edu/",
        "video.ut-video",
        "not fail",
        "seen",
        "Pause button, on the video.",
    ),
    RealVideo(
        "reed",
        "https://www.reed.edu/",
        "video",
        "not fail",
        "seen",
        "Toggle background video, on the video. The name does not say what it does, so the check "
        "says Not sure.",
    ),
    RealVideo(
        "ccicharente",
        "https://www.ccicharente-formation.fr/",
        "iframe[src*=vimeo]",
        "not fail",
        "source",
        "Mettre la vidéo en pause, on the video; its own statement (French) says so too: "
        "ccicharente-formation.fr/accessibilite/.",
        limit="frame",
    ),
    RealVideo(
        "sorbiers",
        "https://www.mairie-sorbiers.fr/",
        "iframe#iframe-spotlight",
        "not fail",
        "seen",
        "Mettre la vidéo en pause, on the video.",
        limit="frame",
    ),
    RealVideo(
        "berklee",
        "https://www.berklee.edu/",
        "iframe[src*=vimeo]",
        "not fail",
        "seen",
        "Pause video, on the video.",
        limit="frame",
    ),
    # ------------------------------------------------ the same: listed, not scored
    RealVideo(
        "asalaser",
        "https://www.asalaser.com/",
        ".slick-slide video",
        "disputed",
        "source",
        "Its own statement (German, 2026-01-19, a PDF) names the home page's video and 2.2.2. "
        "Pause Slide stops the videos of all its slides, by keyboard.",
    ),
    RealVideo(
        "drfz",
        "https://www.drfz.de/",
        "video.hero-slider__image",
        "disputed",
        "source",
        "An audit by the German government (2025-07-09) names the home page's video and found no "
        "control: barrierenwatch.de/gutachten/deutsches-rheuma-forschungszentrum-berlin. It now "
        "has Video pausen / abspielen, which works by keyboard." + _BY_SCRIPT,
    ),
    RealVideo(
        "fecamp",
        "https://www.agglo-fecampcauxlittoral.fr/",
        "iframe.js-iframe-spotlight",
        "disputed",
        "source",
        "An audit of 2026-03-23 says that the home page's video cannot be stopped easily, with "
        "13.8: agglo-fecampcauxlittoral.fr/accessibilite-du-site/. It has Mettre la vidéo en "
        "pause, which works by keyboard.",
        limit="frame",
    ),
]
