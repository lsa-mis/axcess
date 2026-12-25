"""Which control counts as a way to pause a video that plays by itself (``pause_control``).

The script decides from the page's layout and names, so nothing has to play
here: each case is a still page, and every video drawn on it is taken for one
that moves. ``test_visual_probe.py`` plays a real clip.

The "real pages" cases are cut-down copies of the pages in the labelled set
(``tests/real_pages/motion_pages.py``), with their own markup and names, and the
sizes and places the browser gave them at 1440 x 900. The check these replaced
knew only a button with ``aria-controls``. No real page seen has one, so it reported
every one of them, the right ones too.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

import pytest
import pytest_asyncio

from audit.analyzer.visual.pause_control import PAUSE_CONTROL_JS, what_was_found

if TYPE_CHECKING:
    from playwright.async_api import Browser, Page

pytest.importorskip("playwright.async_api")

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]

# Each video that is drawn, then each sound, in page order: "clear", "none", or why
# it is unclear.
_JUDGE = (
    "() => {"
    + PAUSE_CONTROL_JS
    + """
  const every = [...document.querySelectorAll('video, audio')];
  const moving = every.filter(m => m.tagName === 'VIDEO' && m.getBoundingClientRect().width > 2);
  return [...moving, ...every.filter(m => m.tagName === 'AUDIO')].map(m => {
    const found = pauseControl(m, moving.filter(o => o !== m), every, pressable());
    return [found.why || found.answer, found.name || ''];
  });
}"""
)

FILL = "position:absolute;inset:0;width:100%;height:100%"
HIDDEN_TEXT = (
    "position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap"
)


def _hero(inside: str, *, video: str = "autoplay muted loop playsinline", height: int = 500) -> str:
    """A video that fills the top of the page, with ``inside`` lying on it."""
    return (
        f'<section style="position:relative;height:{height}px">'
        f'<video {video} style="{FILL}"></video>{inside}</section>'
    )


@pytest_asyncio.fixture(loop_scope="module")
async def page(browser: Browser) -> AsyncIterator[Page]:
    context = await browser.new_context(viewport={"width": 1440, "height": 900})
    page = await context.new_page()
    yield page
    await context.close()


async def _judge(page: Page, body: str) -> list[list[str]]:
    await page.set_content(
        "<!doctype html><html lang=en><head><style>body{margin:0}</style></head>"
        f"<body>{body}</body></html>"
    )
    found: list[list[str]] = await page.evaluate(_JUDGE)
    return found


# ---------------------------------------------------------- real pages, the ones that do it right

KITE_SURFERS = f"""
<div class="hero-section desktop" style="position:relative;height:500px;margin-top:100px">
  <video autoplay loop muted playsinline data-object-fit="cover" style="{FILL}"></video>
  <button type="button" class="video-pause" aria-label="Pause background video"
    data-state="playing" style="position:absolute;right:16px;bottom:16px;width:44px;height:44px">
  </button>
</div>
<div class="hero-section mobile" style="display:none">
  <video autoplay loop muted playsinline data-object-fit="cover"></video>
  <button type="button" class="video-pause" aria-label="Play background video"
    data-state="paused"></button>
</div>
"""

SC_EMPLOYMENT = f"""
<section><header class="video-bg-wrapper js-video-bg" style="position:relative;height:884px">
  <video class="video-bg" id="player1" autoplay loop playsinline muted
    aria-describedby="bg-video-description" style="position:absolute;top:74px;width:1440px;
    height:810px"></video>
  <button class="video_btn js-video-btn" style="position:absolute;top:179px;right:25px;opacity:.85">
    <svg width="45" height="45" viewBox="0 0 45 45" role="img">
      <g fill="#ECECEC" class="play-icon" style="display:none"><path d="M20 33V15l12 9z"/></g>
      <g fill="#ECECEC" class="pause-icon"><path d="M22 32h-4V16h4v16zm8 0h-4V16h4v16z"/></g>
    </svg><span class="visuallyhidden" style="{HIDDEN_TEXT}">Pause Background Video</span></button>
</header></section>
"""

# The cookie bar and the video's own button at the same place: people send the
# bar away, and the button is there.
OLYMPIC_FOODS_SLIDES = """
  <div class="hero-inner" style="position:absolute;left:400px;top:200px;width:640px">
    <div class="promo-carousel" role="region" aria-label="Olympic Foods product showcase">
      <div class="promo-footer" style="padding-top:532px;text-align:right">
        <button class="promo-pause" id="promoPause" aria-label="Pause slideshow"
          title="Pause slideshow" style="width:30px;height:30px">
          <svg width="10" height="12" aria-hidden="true"><rect width="3" height="12"/></svg>
        </button>
      </div>
    </div>
  </div>
"""
OLYMPIC_FOODS_BUTTON = """
  <button class="hero-vid-pause" id="heroVidPause" aria-label="Pause background video"
    aria-pressed="false" style="position:absolute;right:20px;top:842px;width:38px;height:38px">
    <svg class="hvp-pause" width="11" height="13" aria-hidden="true"><rect width="3" height="12"/>
    </svg>
    <svg class="hvp-play" width="12" height="13" aria-hidden="true" hidden><path d="M1 1v9z"/></svg>
  </button>
"""
OLYMPIC_FOODS_COOKIES = """
<div id="ck-banner" aria-hidden="false" role="dialog" aria-label="Cookie consent"
  style="position:fixed;left:0;right:0;bottom:0;height:74px;background:#fff">
  <p id="ck-desc">We use analytics cookies. <a href="/cookie-policy/">Cookie Policy</a></p>
  <button id="ck-accept" type="button">Accept all</button>
  <button id="ck-manage" type="button">Manage preferences</button>
  <button id="ck-decline" type="button">Decline all</button>
</div>
"""

LEHIGH = f"""
<section class="homepage_hero left"><div class="hero_video"><div id="video"
  style="position:relative;margin-left:720px;width:720px;height:405px">
  <video id="bgvid" autoplay loop muted playsinline style="{FILL}"></video>
  <div class="video-controls" style="position:absolute;top:25px;right:24px">
    <button id="pause-btn" aria-pressed="false">
      <i class="fa fa-play" aria-hidden="true"></i>
      <i class="fa fa-pause" aria-hidden="true"></i>
      <span class="sr-only" style="{HIDDEN_TEXT}">Pause Video</span>
    </button>
  </div>
</div></div></section>
"""

NASA = f"""
<figure class="hds-media-inner hds-media-ratio-cover hds-background-video is-playing"
  style="position:relative;width:608px;height:342px;margin:80px auto">
  <video class="hds-video-background" alt loop muted playsinline preload="metadata"
    style="{FILL}"></video>
  <button type="button" class="hds-background-video__toggle" aria-pressed="true"
    aria-label="Pause background video"
    style="position:absolute;right:32px;bottom:40px;width:50px;height:50px">
    <svg class="hds-background-video__icon--play" aria-hidden="true"><path d="m2 1v22h7z"/></svg>
    <svg class="hds-background-video__icon--pause" aria-hidden="true"><path d="m2 1v22h7z"/></svg>
  </button>
</figure>
"""

# "pausen" is the verb for "pause" in German, next to "pausieren" and "anhalten".
DRFZ = f"""
<section class="hero-slider" style="position:relative;height:662px">
  <div class="hero-slider__heading" aria-hidden="true"><div class="hero-slider__slide">
    Rheuma erforschen. Gesundheit gestalten.</div></div>
  <video class="hero-slider__image" muted loop preload="none" playsinline style="{FILL}"></video>
  <button class="pause f_label" aria-label="Video pausen / abspielen"
    style="position:absolute;right:20px;bottom:68px;width:32px;height:32px">
    <i class="icon icon--play-pause"></i></button>
</section>
"""

# ---------------------------------------------------------- real pages, a control to press first

# Mouse only: people pressed Tab 58 times on the live page and never came to it.
DEARBORN = f"""
<main id="main" role="main" tabindex="-1"><div class="l-lead-region"><div>
  <div class="big-banner-hero banner-size--tall" style="position:relative;height:630px">
    <video playsinline autoplay muted loop style="{FILL}"></video>
    <span class="button-video"
      style="position:absolute;right:30px;bottom:40px;cursor:pointer;padding:10px 28px">
      <span class="pause">Pause Background Video</span>
      <span class="play" style="display:none">Play Background Video</span>
    </span>
  </div>
</div></div></main>
"""

# Two videos of one page. The first has a row of controls 37 pixels under it, and
# a button that says the video's own name, which only screen readers get. The second
# shows its button under the mouse.
GITHUB = f"""
<h2 id="_R_95_" class="visually-hidden" style="{HIDDEN_TEXT}">Product walkthrough</h2>
<div class="Product__media" style="position:relative;width:1138px;margin:0 auto;height:880px">
  <video class="HeroSequence__video" aria-labelledby="_R_95_" muted playsinline
    style="position:absolute;top:0;width:1138px;height:767px"></video>
  <div class="HeroPagination" style="position:absolute;top:804px;left:130px">
    <button type="button" class="HeroPagination__chapters_button">Review changes</button>
    <button type="button" class="HeroPagination__chapters_button" aria-current="step">
      Direct the fix</button>
    <button type="button" class="PlayButton HeroPagination__playback"
      aria-label="Pause the product walkthrough">
      <svg aria-hidden="true" width="16" height="16"><path d="M5 2H6z"/></svg></button>
  </div>
</div>
<div class="Showcase__videoContainer" style="position:relative;width:1054px;height:500px;
  margin:700px auto 0">
  <video class="Showcase__video" aria-label="GitHub Copilot desktop interface" muted playsinline
    style="{FILL}"></video>
  <div class="Showcase__playback" style="position:absolute;right:16px;bottom:16px;opacity:0">
    <button type="button" class="PlayButton" aria-label="Pause video">
      <svg aria-hidden="true" width="16" height="16"><path d="M5 2H6z"/></svg></button>
  </div>
</div>
"""

# One button in the header for every movement on the site, far from the video.
PINECAST = f"""
<header data-above-overlay="true" style="height:120px">
  <button type="button" aria-pressed="false" style="margin:21px 96px;width:36px;height:78px">
    <span style="{HIDDEN_TEXT}">Pause animations</span>
    <svg aria-hidden="true" width="16" height="16"><rect x="6" y="4" width="4" height="16"/></svg>
  </button>
</header>
<div style="height:1200px"></div>
<video muted autoplay loop playsinline style="width:1433px;height:892px"></video>
"""

# ---------------------------------------------------------- real pages, the ones that fail

SILMAASEMA = """
<header style="height:149px"><nav style="padding-top:70px">
  <a href="javascript:void(0);" id="tietoa-silmista" class="nav-link dropdown-toggle" role="button"
    data-toggle="dropdown" aria-haspopup="true" aria-expanded="false">Tietoa silmistä</a>
  <input class="header-search search-field" type="text" name="q" role="combobox"
    aria-label="Syötä avainsana tai tuote nro.">
  <button type="submit" name="search-button" class="fa fa-search pull-right"
    aria-label="Lähetä hakusanat" style="width:15px;height:16px"></button>
  <button class="minicart-total minicart-link minicart-button" title="Ostoskorissa 0 tuotetta"
    aria-haspopup="true"><svg class="silmaasemaminicart-icon fa" width="24" height="32"></svg>
  </button>
</nav></header>
<div role="main" id="maincontent"><div class="hero-section">
  <video class="header-video" loop autoplay muted playsinline preload="metadata"
    style="display:block;margin-left:570px;width:855px;height:481px"></video>
</div></div>
<div id="onetrust-banner-sdk" role="region" aria-label="Eväste banneri"
  style="position:fixed;left:395px;top:90px;width:650px;height:241px;background:#fff">
  <div class="ot-sdk-container" role="dialog" aria-label="Tietoa evästeistä">
    <button id="onetrust-pc-btn-handler">Evästeasetukset</button>
    <button id="onetrust-reject-all-handler">Hyväksy välttämättömät</button>
    <button id="onetrust-accept-btn-handler">Hyväksy kaikki</button>
  </div>
</div>
"""

GOBELINS = f"""
<header id="header" class="header-site" style="position:relative;height:70px">
  <a href="/cinema-animation" style="position:absolute;left:268px;top:14px">
    Cinéma<br>d'animation</a>
  <div class="header-search" role="search" style="position:absolute;left:1281px;top:16px">
    <button id="toggle-search" class="btn-search" type="button" title="Rechercher">
      <span class="sr-only" style="{HIDDEN_TEXT}">Rechercher</span></button>
  </div>
  <button type="button" class="header-burger" style="position:absolute;right:0;height:70px">
    Menu</button>
</header>
<div id="hero" class="hero"><div class="hero__visual" style="position:relative;height:740px">
  <video loop="loop" muted="muted" autoplay data-once="video-switcher" style="{FILL}"></video>
</div></div>
"""

# "Kontakt aufnehmen" is a chat button 23 pixels under the video.
AV360 = f"""
<header style="position:fixed;top:0;z-index:2;height:60px"><nav>
  <a class="site-header__logo" href="/"><img alt="AV Software Solutions 360°" width="60"
    height="24"></a>
  <a href="/loesungen/">Lösungen <svg class="submenu-caret" width="14" height="14"
    aria-hidden="true"></svg></a>
</nav></header>
<main id="main"><section class="hero hero--media hero--video-first">
  <div class="hero-media-bg is-playing" data-hero-video="startseite"
    style="position:relative;height:785px">
    <video loop autoplay playsinline muted aria-hidden="true" tabindex="-1" style="{FILL}"></video>
  </div></section></main>
<button id="fab-toggle" type="button" class="fab" aria-label="Kontakt aufnehmen"
  aria-expanded="false" aria-controls="fab-panel"
  style="position:fixed;right:28px;top:808px;width:64px;height:64px">
  <svg width="28" height="28"></svg></button>
"""

# The header lies over the video, and its logo and its icons say nothing.
OLD_VIC = f"""
<header class="header" role="banner" style="position:absolute;top:0;z-index:2;width:100%">
  <div class="inner-header inner-res">
    <div id="logo"><a href="https://oldvic.ac.uk" rel="nofollow"
      data-title="Bristol Old Vic Theatre School"><img width="186" height="22" alt=""></a></div>
    <nav id="menu" role="navigation"><a href="https://oldvic.ac.uk/shows/">What&rsquo;s On</a></nav>
    <a href="https://www.youtube.com/channel/x/" target="_blank" aria-label="Youtube">
      <svg class="svg-inline--fa fa-youtube" width="20" height="24" aria-hidden="true"></svg></a>
  </div>
</header>
<section class="hero no-padding"><div class="ratio-cover"
  style="position:relative;height:803px"><div class="looping-vid">
  <video autoplay loop muted style="{FILL};z-index:-1"></video></div></div></section>
"""

NANOCENTRE = f"""
<header><nav style="height:132px">
  <a href="#" title="Zoek knop" data-event="prevent-default" role="search" aria-label="Zoek knop"
    class="anchor" style="position:absolute;left:1336px;top:72px">
    <i class="far fa-search"></i></a></nav></header>
<section style="position:relative;height:700px">
  <video loop muted autoplay playsinline class="background-video" style="{FILL}"></video>
  <a href="https://nanocentre.tno.nl/nl/wat-zijn-nanomaterialen/" class="btn btn-secondary local"
    style="position:absolute;left:72px;top:423px">Meer informatie over nanomaterialen</a>
</section>
<div role="dialog" tabindex="-1" aria-modal="true" id="coi-banner-wrapper"
  aria-label="Cookie Information banner" style="position:fixed;left:445px;top:20px;width:550px">
  <button id="coi-details-toggle" type="button" aria-expanded="false"
    aria-controls="coiConsentBannerCategoriesWrapper">Details weergeven</button>
  <button id="declineButton" class="coi-banner__decline">Alles afwijzen</button>
  <button class="coi-banner__close"><svg width="12" height="12" aria-hidden="true"></svg></button>
</div>
"""

# The dots beside the page have no name, and "videovigilancia" is what is for sale.
MAVERSYSTEM = f"""
<nav class="side-dots" aria-hidden="true" style="position:fixed;right:20px;top:390px;z-index:3">
  <a href="#hero" data-dot class="active" style="display:block;width:9px;height:9px"></a>
  <a href="#elige" data-dot style="display:block;width:6px;height:6px"></a></nav>
<main id="main" tabindex="-1"><section class="hero" id="hero"
  style="position:relative;height:836px">
  <video class="hero-video" id="heroVideo" muted loop playsinline preload="none"
    aria-hidden="true" style="{FILL}"></video>
  <a href="maversystem-sistemas-videovigilancia.html" style="position:absolute;left:772px;
    top:37px">Sistemas de videovigilancia</a>
  <a class="btn-primary btn-uc" href="#formulario" style="position:absolute;left:141px;top:632px">
    Quiero mi presupuesto gratis</a>
</section></main>
<button class="ai-chat-toggle" type="button" id="aiChatToggle"
  aria-label="Abrir el asistente virtual Eli" aria-expanded="false"
  style="position:fixed;left:26px;top:816px;width:58px;height:58px"></button>
"""

REAL_PAGES = [
    pytest.param(KITE_SURFERS, ["clear"], id="kite-surfers.de"),
    pytest.param(SC_EMPLOYMENT, ["clear"], id="sc.edu"),
    pytest.param(
        _hero(OLYMPIC_FOODS_SLIDES + OLYMPIC_FOODS_BUTTON, height=914) + OLYMPIC_FOODS_COOKIES,
        ["clear"],
        id="olympicfoods.co.uk",
    ),
    pytest.param(LEHIGH, ["clear"], id="lehigh.edu"),
    pytest.param(NASA, ["clear"], id="nasa.gov"),
    pytest.param(DRFZ, ["clear"], id="drfz.de"),
    pytest.param(DEARBORN, ["keyboard"], id="umdearborn.edu"),
    pytest.param(
        _hero(OLYMPIC_FOODS_SLIDES, height=914),
        ["subject"],
        id="olympicfoods.co.uk without its own button",
    ),
    pytest.param(GITHUB, ["clear", "hidden"], id="github.com"),
    pytest.param(PINECAST, ["elsewhere"], id="pinecast.com"),
    pytest.param(SILMAASEMA, ["none"], id="silmaasema.fi"),
    pytest.param(GOBELINS, ["none"], id="gobelins.fr"),
    pytest.param(AV360, ["none"], id="av360.io"),
    pytest.param(OLD_VIC, ["none"], id="oldvic.ac.uk"),
    pytest.param(NANOCENTRE, ["none"], id="nanocentre.tno.nl"),
    pytest.param(MAVERSYSTEM, ["none"], id="maversystem.com"),
]


@pytest.mark.parametrize(("body", "expected"), REAL_PAGES)
async def test_a_copy_of_a_real_page(page: Page, body: str, expected: list[str]) -> None:
    assert [answer for answer, _name in await _judge(page, body)] == expected


# ---------------------------------------------------------- pages we wrote, one per rule

_ON_IT = "position:absolute;right:16px;bottom:16px"


def _button(name: str, attributes: str = "", style: str = _ON_IT) -> str:
    return f'<button type="button" {attributes} style="{style}">{name}</button>'


def _for_the_mouse(inside: str, attributes: str = "") -> str:
    """Something on the video that shows the hand under the mouse, and that Tab skips."""
    return _hero(f'<div {attributes} style="{_ON_IT};cursor:pointer">{inside}</div>')


def _points_to_it(name: str, attributes: str = "") -> str:
    """A video, and a button under it that points to it."""
    video = _hero("", video='id="v" autoplay muted')
    return f'{video}<button aria-controls="v" {attributes}>{name}</button>'


def _for_the_ear(words: str) -> str:
    return f'<span style="{HIDDEN_TEXT}">{words}</span>'


def _boxed(box: str, button: str = "width:90px;height:30px") -> str:
    """A Pause button in a box with a style of its own, on the video."""
    return _hero(f'<div style="{box}">{_button("Pause", style=button)}</div>')


_FAR = '<div style="height:900px"></div>'
_HELP = '<section id="help">Press the space bar to pause the video.</section>'
_COOKIES = (
    "We use cookies to count visits and to show you videos that you may like. "
    "You can stop this at any time on our cookie page."
)
# A setting in a closed menu of wwu.edu, with its own markup. The page seen has no video.
_SETTING = """
<div style="display:none"><fieldset class="animation-selection">
  <legend><h3 class="no-margin">Motion Animation</h3></legend>
  <div class="radio">
    <input id="animations-on" type="radio" name="animation-select" value="animations-on">
    <label for="animations-on">Animations On</label></div>
  <div class="radio">
    <input id="animations-off" type="radio" name="animation-select" value="animations-off">
    <label for="animations-off">Animations Off</label></div>
</fieldset></div>
"""

_MATCHES = '<input name="matches">'

WRITTEN = [
    # --- the button says which video it is for
    pytest.param(
        _hero("", video='id="v" autoplay muted loop')
        + _FAR
        + '<button aria-controls="v">Pause</button>',
        ["clear"],
        id="points to the video from far away",
    ),
    pytest.param(
        f'<div id="box">{_hero("")}</div>{_FAR}<button aria-controls="box">Pause</button>',
        ["clear"],
        id="points to a box that holds only this video",
    ),
    pytest.param(
        _hero(_button("Pause", 'aria-controls="other"'))
        + _FAR
        + '<video id="other" autoplay muted style="width:300px;height:200px"></video>',
        ["none", "clear"],
        id="lies on one video and points to another",
    ),
    pytest.param(
        _hero(_button("Pause", 'aria-controls="news"')) + '<div id="news">First story</div>',
        ["subject"],
        id="lies on the video and points to a slideshow of text",
    ),
    pytest.param(
        f'<div id="slides" class="swiper">{_hero("")}</div>'
        + _button("Pause", 'aria-controls="slides"', "margin:20px"),
        ["subject"],
        id="points to a slideshow that holds the video",
    ),
    pytest.param(
        _hero(_button("Pause video", 'aria-controls="v" disabled'), video='id="v" autoplay muted'),
        ["keyboard"],
        id="points to the video and is switched off",
    ),
    pytest.param(
        _points_to_it("Pause the product walkthrough"),
        ["clear"],
        id="points to the video, with a name of its own",
    ),
    pytest.param(
        _points_to_it("Pause slideshow"),
        ["subject"],
        id="points to the video, and the name is about a slideshow",
    ),
    pytest.param(
        _points_to_it("How to pause the video"),
        ["shows"],
        id="points to the video, and the name is about help text",
    ),
    pytest.param(
        _points_to_it("Pause the tour about our history"),
        ["clear"],
        id="points to the video, and the name says what it is about",
    ),
    pytest.param(
        _points_to_it("Pause video", 'aria-description="Pause announcements"'),
        ["subject"],
        id="points to the video, and is described as a button for announcements",
    ),
    pytest.param(
        _points_to_it("Pause announcements", 'aria-label="Pause video"'),
        ["subject"],
        id="points to the video, and people read that it pauses announcements",
    ),
    pytest.param(
        _points_to_it("Pause", 'title="Pause announcements"'),
        ["subject"],
        id="points to the video, with a title about announcements",
    ),
    pytest.param(
        _points_to_it("Pause", 'title="Product walkthrough"'),
        ["clear"],
        id="points to the video, with a title that does not say what stops",
    ),
    pytest.param(
        _points_to_it("Pause the product walkthrough", 'aria-description="Stops the walkthrough"'),
        ["clear"],
        id="points to the video, described in the words of its name",
    ),
    pytest.param(
        _points_to_it("Stop sound"),
        ["subject"],
        id="points to the video, and stops a sound",
    ),
    # --- on or beside the video
    pytest.param(
        _hero("") + _button("Pause", style="margin:60px"), ["clear"], id="60 pixels under"
    ),
    pytest.param(_hero("") + _button("Pause", style="margin:70px"), ["none"], id="70 pixels under"),
    pytest.param(
        _hero("") + _button("Pause video", style="margin:70px"),
        ["elsewhere"],
        id="70 pixels under and says video",
    ),
    # --- the keyboard and the eye
    pytest.param(_hero(_button("Pause", 'tabindex="-1"')), ["keyboard"], id="Tab skips it"),
    pytest.param(
        _hero(f"<div inert>{_button('Pause')}</div>"), ["keyboard"], id="in a part that is inert"
    ),
    pytest.param(
        _hero(f'<div role="button" tabindex="0" style="{_ON_IT}">Pause</div>'),
        ["clear"],
        id="a div that is a button",
    ),
    pytest.param(
        _hero(f'<div title="Pause video" style="{_ON_IT};width:20px;height:20px;cursor:pointer">')
        + "</div>",
        ["keyboard"],
        id="a div for the mouse only",
    ),
    pytest.param(
        _hero(
            f'<div style="{_ON_IT};cursor:pointer">Pause '
            '<input type="range" aria-label="Volume"></div>'
        ),
        ["keyboard"],
        id="a div for the mouse only that holds a volume slider",
    ),
    pytest.param(
        _for_the_mouse('<img alt="Pause video" width="20" height="20">'),
        ["keyboard"],
        id="a picture for the mouse only",
    ),
    pytest.param(
        _hero(f'<div onclick="toggle()" style="{_ON_IT}">Pause</div>'),
        ["keyboard"],
        id="for the mouse only, and without the hand",
    ),
    pytest.param(
        _hero(f'<a class="btn" style="{_ON_IT};cursor:pointer">Pause video</a>'),
        ["keyboard"],
        id="an a without a link, which Tab skips",
    ),
    pytest.param(
        _hero(f'<a tabindex="0" style="{_ON_IT};cursor:pointer">Pause video</a>'),
        ["clear"],
        id="an a without a link, which Tab reaches",
    ),
    pytest.param(
        _hero(f'<div tabindex="0" style="{_ON_IT}">Pause</div>'),
        ["clear"],
        id="a div without the hand, which Tab reaches",
    ),
    pytest.param(
        _for_the_mouse("&#9632;", 'title="Stop video"'),
        ["keyboard"],
        id="for the mouse only, and only its title says it",
    ),
    pytest.param(
        _for_the_mouse('<svg width="20" height="20"></svg><span hidden>Pause</span>'),
        ["name"],
        id="for the mouse only, and its words are hidden",
    ),
    pytest.param(_for_the_mouse("Play"), ["name"], id="Play, for the mouse only"),
    pytest.param(
        _for_the_mouse('<svg width="20" height="20"></svg>', 'class="play-button"'),
        ["name"],
        id="for the mouse only, and only its code says it",
    ),
    pytest.param(
        _hero(f'<span class="btn-pause" style="{_ON_IT};cursor:pointer;opacity:0">x</span>'),
        ["hidden"],
        id="for the mouse only, and not visible",
    ),
    pytest.param(
        _hero(
            f'<div style="{_ON_IT}"><input type="checkbox" id="c">'
            '<label for="c" style="cursor:pointer"><b>Pause announcements</b></label></div>'
        ),
        ["subject"],
        id="a label with the hand is a part of its checkbox",
    ),
    pytest.param(
        _hero(_button("<b>Pause announcements</b>", style=f"{_ON_IT};cursor:pointer")),
        ["subject"],
        id="a word in a button is a part of it",
    ),
    pytest.param(
        _for_the_mouse(_button("Pause announcements", style="")),
        ["subject"],
        id="a box around a button that shows the hand",
    ),
    pytest.param(
        _hero(f'<p style="{_ON_IT}">Pause</p>'), ["none"], id="nothing shows that it can be pressed"
    ),
    pytest.param(
        '<div class="video-play" style="cursor:pointer">' + _hero("") + "</div>",
        ["none"],
        id="a box around the video that shows the hand",
    ),
    pytest.param(
        _hero("")
        + '<iframe title="Background video" style="width:300px;height:200px;cursor:pointer">'
        + "</iframe>",
        ["none"],
        id="a frame with another video",
    ),
    pytest.param(
        _for_the_mouse('<h2>Join the band</h2><a href="/band">Play with us</a>'),
        ["none"],
        id="a card that holds a link to another page",
    ),
    pytest.param(
        _hero(
            f'<a href="/film" style="{_ON_IT}"><span class="icon-play" style="cursor:pointer">'
            "Play</span></a>"
        ),
        ["none"],
        id="a sign in a link to another page",
    ),
    pytest.param(
        _for_the_mouse('<h2 class="font-playfair">Our rooms</h2>'),
        ["none"],
        id="a card with the font Playfair",
    ),
    pytest.param(
        _for_the_mouse(
            "Our students play in the marching band, in two orchestras and in more than "
            "thirty small groups."
        ),
        ["none"],
        id="a longer text that shows the hand",
    ),
    pytest.param(_hero(_button("Pause", style=HIDDEN_TEXT)), ["hidden"], id="only for the ear"),
    pytest.param(
        _hero(_button("Pause", style=f"{_ON_IT};visibility:hidden")),
        ["hidden"],
        id="shown only later",
    ),
    pytest.param(
        _hero(_button("Play video", style=f"{_ON_IT};opacity:0")),
        ["hidden"],
        id="Play, shown only under the mouse",
    ),
    pytest.param(
        _hero(_button("", 'class="btn-pause"', f"{_ON_IT};opacity:0")),
        ["hidden"],
        id="only its code says it, and it is not visible",
    ),
    pytest.param(
        _hero(_button("", style=f"{_ON_IT};opacity:0")), ["none"], id="no name, and not visible"
    ),
    pytest.param(
        _hero("") + _button("Play", style="margin:20px;opacity:0"),
        ["hidden"],
        id="Play, under the video and not visible",
    ),
    pytest.param(_hero(_button("Play", "hidden")), ["hidden"], id="Play, with no place"),
    pytest.param(
        f"<div>{_hero('')}{_FAR}{_hero(_button('Play', 'hidden'))}</div>",
        ["none", "hidden"],
        id="Play, with no place, in the box of the second video",
    ),
    pytest.param(
        _hero(_button("", 'class="btn-pause" hidden')),
        ["hidden"],
        id="only its code says it, and it has no place",
    ),
    pytest.param(
        _hero(f"<span hidden>{_button('Menu')}</span>"), ["none"], id="Menu, with no place"
    ),
    pytest.param(
        f"<main>{_hero('')}{_button('Play', 'hidden')}</main>",
        ["none"],
        id="Play, with no place, in the main part of the page",
    ),
    pytest.param(
        _hero(_button("Pause", 'aria-controls="news"', f"{_ON_IT};opacity:0"))
        + '<div id="news">First story</div>',
        ["hidden"],
        id="points to something else, and not visible",
    ),
    pytest.param(
        _hero("") + "<header><button hidden>Pause animations</button></header>",
        ["closed"],
        id="Pause animations, in a closed menu",
    ),
    pytest.param(
        _hero("")
        + "<header><button hidden>Pause animations</button></header>"
        + f"{_FAR}<button>Pause animations</button>",
        ["elsewhere"],
        id="Pause animations, in a closed menu and once more",
    ),
    pytest.param(
        _hero("") + "<header><button hidden>Pause</button></header>",
        ["none"],
        id="Pause, in a closed menu",
    ),
    # --- a setting for every movement
    pytest.param(_hero("") + _SETTING, ["closed"], id="Animations Off, in a closed menu"),
    pytest.param(
        _hero("") + f'{_FAR}<label><input type="radio" name="motion">Animations Off</label>',
        ["elsewhere"],
        id="a radio button in its own label",
    ),
    pytest.param(
        _hero("") + f'{_FAR}<button role="switch" aria-checked="false">Reduce motion</button>',
        ["elsewhere"],
        id="Reduce motion, far from the video",
    ),
    pytest.param(
        _hero(_button("Turn off animations")), ["subject"], id="Turn off animations, on the video"
    ),
    pytest.param(
        _for_the_mouse("Disable animations"),
        ["subject"],
        id="Disable animations, on the video and for the mouse only",
    ),
    pytest.param(
        _hero(_button("Kick-off video")), ["subject"], id="Kick-off video never clears a video"
    ),
    pytest.param(
        _hero(_button("Pause", style=f"{_ON_IT};clip:rect(1px 1px 1px 1px)")),
        ["hidden"],
        id="a clip leaves nothing of it",
    ),
    # --- the boxes around it can leave nothing of it to be seen
    pytest.param(_boxed(f"{_ON_IT};clip:rect(0 0 0 0)"), ["hidden"], id="in a box with a clip"),
    pytest.param(
        _boxed("clip:rect(0 0 0 0)"), ["clear"], id="a clip does nothing to a box in the text"
    ),
    pytest.param(
        _boxed(f"{_ON_IT};clip-path:inset(50% round 8px)"),
        ["hidden"],
        id="in a box with a clip-path",
    ),
    pytest.param(
        _boxed(f"{_ON_IT};clip-path:inset(0 100% 0 0)"),
        ["hidden"],
        id="in a box that opens from the left",
    ),
    pytest.param(
        _boxed(f"{_ON_IT};clip-path:inset(0 round 8px)"),
        ["clear"],
        id="in a box with round corners",
    ),
    pytest.param(
        _boxed(
            "position:absolute;left:0;width:200px;height:60px;clip-path:inset(0)",
            "position:absolute;left:300px",
        ),
        ["hidden"],
        id="a clip-path cuts off what sticks out of the box",
    ),
    pytest.param(
        _boxed(
            "position:absolute;left:0;width:200px;height:60px;clip:rect(auto auto auto auto)",
            "position:absolute;left:300px",
        ),
        ["hidden"],
        id="a clip cuts off what sticks out of the box",
    ),
    pytest.param(
        _boxed(f"{_ON_IT};clip:rect(auto auto auto auto)"),
        ["clear"],
        id="in a box with a loose clip",
    ),
    pytest.param(
        _boxed(f"{_ON_IT};width:200px;height:60px;clip-path:inset(30px 10px)"),
        ["hidden"],
        id="in a box with a clip-path in pixels",
    ),
    pytest.param(
        _boxed("display:contents;clip-path:inset(0)"),
        ["clear"],
        id="a clip-path does nothing to an element without a box",
    ),
    pytest.param(_boxed("height:0;overflow:hidden"), ["hidden"], id="in a closed panel"),
    pytest.param(
        _boxed("height:0;overflow:auto;border:2px solid"),
        ["hidden"],
        id="in a closed panel with a border, that scrolls when it is open",
    ),
    pytest.param(
        _boxed("overflow:hidden", _ON_IT),
        ["clear"],
        id="in a box without height that does not place it",
    ),
    pytest.param(
        _hero(
            f'<span style="position:relative;overflow:hidden">{_button("Pause", style="")}</span>'
        ),
        ["clear"],
        id="overflow does nothing to a span",
    ),
    pytest.param(
        _boxed(
            "position:relative;width:200px;height:60px;overflow:hidden",
            "position:absolute;left:300px",
        ),
        ["hidden"],
        id="on a slide that is not shown",
    ),
    pytest.param(
        _boxed(
            "position:relative;width:200px;height:60px;overflow:auto",
            "position:absolute;left:300px",
        ),
        ["clear"],
        id="in a box that people can scroll",
    ),
    pytest.param(
        _boxed("position:fixed;top:0;right:0;transform:translateX(100%)"),
        ["hidden"],
        id="in a drawer beside the window",
    ),
    pytest.param(
        _boxed("position:absolute;left:-100px;width:100px"),
        ["hidden"],
        id="in a drawer to the left of the page",
    ),
    pytest.param(
        _hero(_button("Pause", style="position:absolute;right:16px;top:1100px"), height=1200)
        + "<style>html,body{height:100%;overflow:hidden}</style>",
        ["clear"],
        id="further down a page that cannot scroll at the moment",
    ),
    pytest.param(
        _hero(
            f'<svg width="200" height="60" style="{_ON_IT}"><foreignObject width="200" height="60">'
            f"{_button('Pause', style='')}</foreignObject></svg>"
        ),
        ["clear"],
        id="in a drawing",
    ),
    # --- the name
    pytest.param(_hero(_button("")), ["name"], id="no name"),
    pytest.param(_hero(_button("Play")), ["name"], id="Play"),
    pytest.param(_hero(_button("Background video")), ["name"], id="the name is the video"),
    pytest.param(
        _hero(_button("&#9208;", 'class="btn-pause"')), ["name"], id="only its code says it"
    ),
    pytest.param(_hero(_button("Play/Pause")), ["clear"], id="Play or pause"),
    pytest.param(_hero(_button("Pause/Resume")), ["clear"], id="Pause or resume"),
    pytest.param(_hero(_button("Un-pause video")), ["name"], id="Un-pause"),
    pytest.param(_hero(_button("&#10074;&#10074;")), ["name"], id="the name is two bars"),
    pytest.param(_hero(_button("Pausar vídeo")), ["clear"], id="Portuguese"),
    pytest.param(_hero(_button("Hintergrundvideo anhalten")), ["clear"], id="German"),
    pytest.param(
        _hero(_button('<img alt="Pause video" width="20" height="20">')),
        ["clear"],
        id="the name is a picture's",
    ),
    pytest.param(
        _hero(_button('<svg width="20" height="20"><title>Pause</title></svg>')),
        ["clear"],
        id="the name is a drawing's",
    ),
    pytest.param(
        _hero(_button('<svg width="20" height="20" aria-label="Pause"></svg>')),
        ["clear"],
        id="the name is a drawing's label",
    ),
    pytest.param(
        _hero(_button('<svg width="60" height="20"><text y="15">Pause</text></svg>')),
        ["name"],
        id="a word that is drawn is no name",
    ),
    pytest.param(
        _hero(_button('<img alt="Pause" width="20" height="20"> announcements')),
        ["subject"],
        id="the name is a picture's and a word",
    ),
    pytest.param(
        _hero(_button('<span role="img" aria-label="Play">Pause</span>')),
        ["name"],
        id="a part of it has a label, which counts for its words",
    ),
    pytest.param(_hero(_button("Play<br>Pause")), ["clear"], id="the name is on two lines"),
    pytest.param(
        _hero(_button('<span style="display:contents">Pause</span>')),
        ["clear"],
        id="the name is in a part without a box",
    ),
    pytest.param(
        _hero(
            f'<input type="checkbox" id="c" style="{HIDDEN_TEXT}">'
            f'<label for="c" style="{_ON_IT}">Pause video</label>'
        ),
        ["clear"],
        id="a checkbox drawn as its label",
    ),
    pytest.param(
        _hero(
            f'<header><input type="checkbox" id="c" style="{_ON_IT}">'
            '<label for="c" hidden>Pause</label></header>'
        ),
        ["name"],
        id="a checkbox whose label is hidden, in the page's header",
    ),
    # --- it stops something else
    pytest.param(_hero(_button("Pause announcements")), ["subject"], id="Pause announcements"),
    pytest.param(
        _hero(_button("Pause the product walkthrough")), ["subject"], id="a name nobody explains"
    ),
    pytest.param(
        _hero(
            _button("Pause the product walkthrough"),
            video='autoplay muted aria-label="Product walkthrough"',
        ),
        ["clear"],
        id="the name of the video",
    ),
    # Its only word for stopping is part of the video's name.
    pytest.param(
        _hero(
            _button("Play How we stop climate change"),
            video='autoplay muted title="How we stop climate change"',
        ),
        ["name"],
        id="play, on a video whose name says stop",
    ),
    pytest.param(
        _hero(_button("Non-stop Berlin"), video='autoplay muted title="Non-stop Berlin"'),
        ["name"],
        id="only the name of a video whose name says stop",
    ),
    pytest.param(
        _hero(
            _button("Pause How we stop climate change"),
            video='autoplay muted title="How we stop climate change"',
        ),
        ["clear"],
        id="pause, on a video whose name says stop",
    ),
    pytest.param(
        _hero("", video='autoplay muted title="Campus tour"')
        + _button("Stop campus tour", style="margin:70px"),
        ["elsewhere"],
        id="the name of the video, from far away",
    ),
    pytest.param(
        _hero("", video='autoplay muted title="Art"')
        + _button("Stop the party", style="margin:70px"),
        ["none"],
        id="only letters of the video's name",
    ),
    pytest.param(
        _hero(
            _button("How to pause the product walkthrough"),
            video='autoplay muted aria-label="Product walkthrough"',
        ),
        ["shows"],
        id="help that says the name of the video",
    ),
    pytest.param(
        _hero(
            _button("Pause the product walkthrough captions"),
            video='autoplay muted aria-label="Product walkthrough"',
        ),
        ["subject"],
        id="something else of the video with that name",
    ),
    pytest.param(
        _hero(
            _button("Play", 'title="Pause the product walkthrough"'),
            video='autoplay muted aria-label="Product walkthrough"',
        ),
        ["name"],
        id="only the title says the name of the video",
    ),
    pytest.param(
        _hero(_button("Pause How we work"), video='autoplay muted title="How we work"'),
        ["clear"],
        id="a video whose name sounds like help",
    ),
    pytest.param(
        _hero(
            _button("Pause How we work", 'title="Pause How we work"'),
            video='autoplay muted title="How we work"',
        ),
        ["clear"],
        id="the same, with the name in the title too",
    ),
    pytest.param(
        _hero(_button("Pause Why work here?"), video='autoplay muted title="Why work here?"'),
        ["clear"],
        id="a video whose name is a question",
    ),
    pytest.param(
        _hero(
            _button("Comment arrêter la vidéo Product walkthrough ?"),
            video='autoplay muted aria-label="Product walkthrough"',
        ),
        ["shows"],
        id="a question that holds the video's name",
    ),
    pytest.param(
        _hero(_button("Pause video of our campus"), video='autoplay muted title="Video"'),
        ["clear"],
        id="a video that is called Video",
    ),
    pytest.param(
        _hero(_button("How to pause the video")), ["shows"], id="a button that opens help text"
    ),
    pytest.param(
        _hero(_button("Comment arrêter la vidéo ?")), ["shows"], id="a question, in French"
    ),
    pytest.param(
        _hero(_button("Pause video: how it works")), ["shows"], id="how it works, after pause"
    ),
    pytest.param(_hero(_button("Pause video help")), ["shows"], id="help, after pause"),
    pytest.param(
        _hero(_button("Pause video: aerial view of the campus")),
        ["clear"],
        id="the name says what the video shows",
    ),
    pytest.param(
        _hero(_button("First stop: watch the video")), ["shows"], id="the first stop of a tour"
    ),
    pytest.param(
        _hero(_button("Menopause: watch the stop smoking video")),
        ["shows"],
        id="a word that ends with pause",
    ),
    pytest.param(_hero(_button("Pause background")), ["clear"], id="Pause background"),
    pytest.param(
        _hero(_button("Pause background music")), ["subject"], id="Pause background music"
    ),
    pytest.param(_hero(_button("Pause music video")), ["clear"], id="Pause music video"),
    pytest.param(_hero(_button("Stop motion")), ["clear"], id="Stop motion"),
    pytest.param(_hero(_button("Stop motion films")), ["shows"], id="Stop motion films"),
    pytest.param(_hero(_button("Stop-motion")), ["shows"], id="Stop-motion"),
    pytest.param(_hero(_button("Stop 5")), ["subject"], id="the fifth stop of a tour"),
    pytest.param(
        _hero(f'<div class="swiper">{_button("Pause")}</div>'),
        ["subject"],
        id="a slideshow's Pause",
    ),
    pytest.param(
        _hero(f'<div aria-label="Campus slideshow">{_button("Pause")}</div>'),
        ["subject"],
        id="a slideshow's Pause, by the label",
    ),
    pytest.param(
        _hero(f'<div id="home-carousel">{_button("Pause")}</div>'),
        ["subject"],
        id="a slideshow's Pause, by the id",
    ),
    pytest.param(
        _hero(f'<div class="sticker">{_button("Pause")}</div>'),
        ["clear"],
        id="a sticker, no ticker",
    ),
    pytest.param(
        _hero(f'<div class="swiper">{_button("Pause background video")}</div>'),
        ["clear"],
        id="a slideshow's button that says video",
    ),
    # --- the title can add a doubt, and never take one away
    pytest.param(
        _hero(_button("Play video", 'title="Pause video"')),
        ["name"],
        id="only the title says pause",
    ),
    pytest.param(_hero(_button("Film", 'title="Play"')), ["name"], id="only the title says Play"),
    pytest.param(
        _hero(_button("Pause", 'title="Pause slideshow"')),
        ["subject"],
        id="the title is about a slideshow",
    ),
    pytest.param(
        _hero(_button("Pause", 'title="Campus news"')),
        ["subject"],
        id="Pause, and only the title says what",
    ),
    pytest.param(
        _hero(_button("Pause", 'title="About the pause button"')),
        ["shows"],
        id="the title is about help text",
    ),
    pytest.param(
        _hero(_button("&#10074;&#10074;", 'title="Pause video"')),
        ["clear"],
        id="the name is two bars, and the title says pause",
    ),
    # --- words in it that are hidden are no name, and can add a doubt
    pytest.param(
        _hero(_button("<span hidden>Pause video</span>")), ["name"], id="its words are hidden"
    ),
    pytest.param(
        _hero(_button('<span style="visibility:hidden">Pause</span> video')),
        ["name"],
        id="the word Pause in it is hidden",
    ),
    pytest.param(
        _hero(f"<header>{_button('<span hidden>Pause</span>')}</header>"),
        ["name"],
        id="its words are hidden, in the page's header",
    ),
    pytest.param(
        _hero(f"<header>{_button('<span hidden>Play</span>')}</header>"),
        ["name"],
        id="its hidden words say Play, in the page's header",
    ),
    pytest.param(
        _hero(f"""<header>{_button('<img alt="Pause" hidden>')}</header>"""),
        ["name"],
        id="its picture is hidden, in the page's header",
    ),
    pytest.param(
        _hero(_button("<svg><title>Play</title></svg>", 'aria-label="Watch the film"')),
        ["none"],
        id="its label counts, not the title of its drawing",
    ),
    pytest.param(
        _hero("") + _FAR + "<button><span hidden>Pause animations</span></button>",
        ["elsewhere"],
        id="its words are hidden, far from the video",
    ),
    pytest.param(
        _hero(_button("<span hidden>II</span>", 'title="Pause video"')),
        ["clear"],
        id="its words are hidden, and the title says pause",
    ),
    pytest.param(
        _hero(_button('<img alt="Pause" hidden><img alt="Play" width="20" height="20">')),
        ["name"],
        id="two pictures, the one named Pause is hidden",
    ),
    pytest.param(
        _hero(
            _button(
                '<svg style="display:none"><title>Pause</title></svg>'
                '<svg width="20" height="20"><title>Play</title></svg>'
            )
        ),
        ["name"],
        id="two drawings, the one named Pause is hidden",
    ),
    pytest.param(
        _hero(_button("", 'aria-labelledby="n"')) + '<p id="n">Play <b hidden>Pause</b></p>',
        ["name"],
        id="named by a text with Pause hidden in it",
    ),
    pytest.param(
        _hero(_button("", 'aria-labelledby="n"')) + '<p id="n" hidden>Pause video</p>',
        ["clear"],
        id="named by a text that is hidden as a whole",
    ),
    pytest.param(
        _hero(_button("", 'aria-labelledby="n"'))
        + '<ul id="n" aria-label="Stories"><li>Stop smoking, the video</li></ul>',
        ["none"],
        id="named by a list that has a name of its own",
    ),
    pytest.param(
        _hero(
            _button(
                '<span style="visibility:hidden">Play '
                '<b style="visibility:visible">Pause</b></span>'
            )
        ),
        ["clear"],
        id="a word that is shown, in a part that is hidden",
    ),
    # --- aria-hidden: people can see these words, and they are no part of the name
    pytest.param(
        _hero(_button(f'<span aria-hidden="true">Pause</span>{_for_the_ear("Play video")}')),
        ["name"],
        id="people see Pause, and its name is Play video",
    ),
    pytest.param(
        _hero(_button(f'<i aria-hidden="true">pause_circle</i>{_for_the_ear("Pause")}')),
        ["clear"],
        id="people see an icon, and its name is Pause",
    ),
    pytest.param(
        _hero(_button(f'<span aria-hidden="true">Slideshow</span>{_for_the_ear("Pause")}')),
        ["subject"],
        id="people see Slideshow, and its name is Pause",
    ),
    pytest.param(
        _hero(_button("Slideshow", 'aria-label="Pause"')),
        ["subject"],
        id="people see only Slideshow, and its name is Pause",
    ),
    pytest.param(
        _hero(_button("Pause announcements", 'aria-label="Pause"')),
        ["subject"],
        id="people see Pause announcements, and its name is Pause",
    ),
    pytest.param(
        _hero(_button("II", 'aria-label="Pause"')),
        ["clear"],
        id="people see two letters as bars, and its name is Pause",
    ),
    pytest.param(
        _hero(_button('<span aria-hidden="true">How to</span> pause video')),
        ["shows"],
        id="people see How to pause video, and its name is pause video",
    ),
    pytest.param(
        _hero(f"<header>{_button('Pause', 'aria-label=Menu')}</header>"),
        ["name"],
        id="people see Pause, and its name is Menu",
    ),
    pytest.param(
        _hero(f"""<header>{_button('<b aria-hidden="true">&#10074;&#10074;</b>')}</header>"""),
        ["name"],
        id="people see two bars, and it has no name, in the page's header",
    ),
    pytest.param(
        _hero(_button("&#10074;&#10074;", 'aria-label="Hareketi duraklat"')),
        ["name"],
        id="people see two bars, and its name is Turkish, which the check cannot read",
    ),
    pytest.param(
        _hero(_button('<svg width="20" height="20" aria-hidden="TRUE"><title>Pause</title></svg>')),
        ["name"],
        id="its drawing is named Pause, and it has no name",
    ),
    pytest.param(
        _hero(_button("", 'aria-labelledby="n"'))
        + '<p id="n">Play <b aria-hidden="true">Pause</b></p>',
        ["name"],
        id="named by a text with an aria-hidden Pause in it",
    ),
    pytest.param(
        _hero(_button("", 'aria-labelledby="n"'))
        + '<div aria-hidden="true"><p id="n">Pause video</p></div>',
        ["clear"],
        id="named by a text in a part that is aria-hidden",
    ),
    pytest.param(
        _hero(
            f'<label style="{_ON_IT}"><input type="checkbox">'
            f'<span aria-hidden="true">Pause</span>{_for_the_ear("Film")}</label>'
        ),
        ["name"],
        id="a checkbox with an aria-hidden Pause in its label",
    ),
    pytest.param(
        _hero(
            f'<input type="checkbox" id="c" style="{_ON_IT}">'
            '<label for="c" aria-hidden="true">Pause video</label>'
        ),
        ["name"],
        id="a checkbox whose label is aria-hidden",
    ),
    # --- a part of it can point to its words, as a button can
    pytest.param(
        _hero(
            f"""<header>{_button('<svg aria-labelledby="n" width="20" height="20"/>')}</header>"""
        )
        + '<p id="n" hidden>Pause video</p>',
        ["clear"],
        id="its drawing points to its words, in the page's header",
    ),
    pytest.param(
        _hero(_button('<svg aria-label="Pause" aria-labelledby="n" width="20" height="20"></svg>'))
        + '<p id="n">Play video</p>',
        ["name"],
        id="its drawing has the label Pause, and points to Play video",
    ),
    pytest.param(
        _hero(
            f'<input type="checkbox" id="c" style="{_ON_IT}">'
            '<label for="c"><i aria-labelledby="n"></i></label>'
        )
        + '<p id="n" hidden>Pause video</p>',
        ["clear"],
        id="a checkbox with a part in its label that points to the words",
    ),
    pytest.param(
        _hero(_button("", 'aria-labelledby="n"'))
        + '<p id="n" aria-labelledby="m">Pause <i aria-labelledby="m"></i></p>'
        + '<p id="m" aria-labelledby="n">announcements</p>',
        ["clear"],
        id="named by a text that points to another, which points back",
    ),
    # --- other names that a browser takes, and one that it does not
    pytest.param(
        _hero(_button('<img role="presentation" alt="Pause video" width="20" height="20">')),
        ["name"],
        id="its picture is for decoration only",
    ),
    pytest.param(
        _hero(_button('<svg role="none" width="20" height="20"><title>Pause</title></svg>')),
        ["name"],
        id="its drawing is for decoration only",
    ),
    pytest.param(
        _hero(_button('<svg title="Pause video" width="20" height="20"></svg>')),
        ["clear"],
        id="its drawing has a title attribute",
    ),
    pytest.param(
        _hero(_button('<svg title="Pause" width="20" height="20"><title>Play</title></svg>')),
        ["name"],
        id="its drawing has the title Play, and another one as an attribute",
    ),
    pytest.param(
        _hero(
            f'<input type="checkbox" id="c" style="{_ON_IT}">'
            '<label for="c" title="Pause video"></label>'
        ),
        ["clear"],
        id="a checkbox whose label has only a title",
    ),
    pytest.param(
        _hero(
            f'<input type="checkbox" id="c" style="{_ON_IT}">'
            '<label for="c" title="Pause video">Play</label>'
        ),
        ["name"],
        id="a checkbox whose label says Play, with another title",
    ),
    pytest.param(
        _hero(f'<input type="reset" value="Pause video" style="{_ON_IT}">'),
        ["clear"],
        id="a reset button",
    ),
    pytest.param(
        _hero(f'<input type="image" alt="Pause video" value="1" style="{_ON_IT}">'),
        ["clear"],
        id="a picture as a button, with a value",
    ),
    pytest.param(
        _hero(f'<input type="button" alt="Pause video" value="Play" style="{_ON_IT}">'),
        ["name"],
        id="a button that is no picture, and has the words for one",
    ),
    # --- a description can add a doubt, and never take one away
    pytest.param(
        _hero(_button("Pause", 'aria-describedby="n"'))
        + '<p id="n" hidden>Pause announcements</p>',
        ["subject"],
        id="described as a button for announcements",
    ),
    pytest.param(
        _hero(_button("Pause video", 'aria-description="Pauses the announcements"')),
        ["subject"],
        id="Pause video, described as a button for announcements",
    ),
    pytest.param(
        _hero(_button("Pause video", 'aria-describedby="n"'))
        + '<p id="n">Pauses the announcements that move across the top of the page, '
        "so that you can read them at your own speed.</p>",
        ["subject"],
        id="Pause video, described by a long text about announcements",
    ),
    pytest.param(
        _hero(_button("Pause video", 'aria-description="Learn how to pause the video"')),
        ["shows"],
        id="described as help text",
    ),
    pytest.param(
        _hero(_button("Pause", 'aria-description="Pauses the video. Read about it below."')),
        ["clear"],
        id="Pause, described as a button for the video",
    ),
    pytest.param(
        _hero(_button("Pause video", 'aria-description="Aerial view of the campus"')),
        ["clear"],
        id="Pause video, described by what the video shows",
    ),
    pytest.param(
        _hero(_button("Pause", 'aria-description="Campus news"')),
        ["subject"],
        id="Pause, and only the description says what",
    ),
    pytest.param(
        _hero(_button("Pause video", 'aria-description="Stops the video slideshow"')),
        ["subject"],
        id="Pause video, described as a button for a slideshow of videos",
    ),
    pytest.param(
        _hero(
            _button("Pause", 'aria-controls="v" aria-description="Stops the slideshow"'),
            video='id="v" autoplay muted loop',
        ),
        ["subject"],
        id="it points to the video, described as a button for a slideshow",
    ),
    pytest.param(
        _hero(
            _button("Pause", 'aria-controls="v" aria-description="Aerial view of the campus"'),
            video='id="v" autoplay muted loop',
        ),
        ["clear"],
        id="it points to the video, described by what the video shows",
    ),
    pytest.param(
        _hero(_button("Pause", 'aria-describedby="n" aria-description="Pause announcements"'))
        + '<p id="n">Pause video</p>',
        ["clear"],
        id="two descriptions, and browsers take the text on the page",
    ),
    pytest.param(
        _hero(_button("&#10074;&#10074;", 'aria-description="Pause video"')),
        ["name"],
        id="the name is two bars, and only the description says pause",
    ),
    pytest.param(
        _hero(_button("Effects", 'aria-description="Stops the video"', _ON_IT + ";opacity:0")),
        ["hidden"],
        id="only the description says stop, and it is not visible",
    ),
    pytest.param(
        _for_the_mouse("Effects", 'aria-description="Stops the video"'),
        ["name"],
        id="for the mouse only, and only the description says stop",
    ),
    pytest.param(
        _hero("") + _FAR + '<button aria-description="Stops the video">Effects</button>',
        ["elsewhere"],
        id="far from the video, and only the description says stop",
    ),
    pytest.param(
        _hero("") + _FAR + '<button aria-description="For the video of the campus">Pause</button>',
        ["elsewhere"],
        id="far from the video, and only the description says video",
    ),
    pytest.param(
        _hero("") + _FAR + f'<button aria-describedby="n">Accept</button><p id="n">{_COOKIES}</p>',
        ["none"],
        id="a cookie button, described by a long text about videos and stopping",
    ),
    # --- it may only show another part of the page
    pytest.param(
        _hero(f'<a href="#help" style="{_ON_IT}">Pause video</a>') + _HELP,
        ["shows"],
        id="a link to help text",
    ),
    pytest.param(
        _hero(f'<a href="#help" role="button" style="{_ON_IT}">Pause video</a>') + _HELP,
        ["shows"],
        id="a link to help text that says it is a button",
    ),
    pytest.param(
        _hero("", video='id="v" autoplay muted')
        + f'{_FAR}<a href="#help" aria-controls="v">Pause video</a>{_HELP}',
        ["shows"],
        id="a link to help text that points to the video",
    ),
    pytest.param(
        _hero(f'<details style="{_ON_IT}"><summary>How to pause the video</summary></details>'),
        ["shows"],
        id="help text that folds out",
    ),
    pytest.param(
        _hero(f'<a href="#" style="{_ON_IT}">Pause video</a>'),
        ["clear"],
        id="a link that leads nowhere",
    ),
    # --- more than one video
    pytest.param(
        '<div style="display:flex;gap:40px">'
        '<div><video autoplay muted style="width:300px;height:200px"></video></div>'
        '<div><video autoplay muted style="width:300px;height:200px"></video>'
        "<br><button>Pause</button></div></div>",
        ["other", "clear"],
        id="between two videos, in the box of one",
    ),
    pytest.param(
        _hero(f'<video autoplay muted style="{FILL}"></video>{_button("Pause")}'),
        ["clear", "clear"],
        id="two videos that lie on each other",
    ),
    # --- what is no control at all
    pytest.param(
        _hero(f'<a href="/pause-cafe" style="{_ON_IT}">Pause Café</a>'), ["none"], id="Pause Café"
    ),
    pytest.param(
        _hero(f'<a href="/one-stop" class="menu__link" style="{_ON_IT}">Student One-Stop</a>'),
        ["none"],
        id="Student One-Stop",
    ),
    pytest.param(
        _hero(_button("Toggle navigation", 'class="navbar-toggle"')), ["none"], id="a menu button"
    ),
    pytest.param(
        _hero(f"<header>{_button('')}</header>"), ["none"], id="no name, in the page's header"
    ),
    # --- sound: it has no place on the page, so only a link says what stops it
    pytest.param(
        '<audio id="a" autoplay></audio><button aria-controls="a">Mute</button>',
        ["clear"],
        id="sound with its own button",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio><button aria-controls="a">Turn off the music</button>',
        ["clear"],
        id="sound with a button that turns it off",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio><button aria-controls="a">Unmute</button>',
        ["name"],
        id="sound with a button that says Unmute",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio><button aria-controls="a">Un-mute</button>',
        ["name"],
        id="sound with a button that says Un-mute",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio><button aria-controls="a">Unmute volume</button>',
        ["name"],
        id="sound with a button that says Unmute volume",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio><button aria-controls="a">Turn the volume on</button>',
        ["name"],
        id="sound with a button that turns it on",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio>'
        '<button aria-controls="a"><span hidden>Mute</span></button>',
        ["name"],
        id="sound with a button whose words are hidden",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio>'
        '<button aria-controls="a" aria-label="Unmute" title="Mute">M</button>',
        ["name"],
        id="sound with a button named Unmute, and Mute in its title",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio><button aria-controls="a">Volume up</button>',
        ["name"],
        id="sound with a button that turns it up",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio>'
        '<details><summary aria-controls="a">Stop the music</summary>Press M.</details>',
        ["shows"],
        id="sound with help text that folds out",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio>'
        '<button aria-controls="a" title="Pause background music">Pause</button>',
        ["clear"],
        id="sound with a button whose title is about music",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio>'
        '<button aria-controls="a" aria-description="Stops the announcements">Stop</button>',
        ["subject"],
        id="sound with a button that is described as one for announcements",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio><button aria-controls="a">Stop the radio</button>',
        ["clear"],
        id="sound with a button that says what it plays",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio><button aria-controls="a">Play audio</button>',
        ["name"],
        id="sound with a button that says Play audio",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio>'
        '<input type="range" aria-controls="a" aria-label="Audio volume">',
        ["clear"],
        id="sound with a volume slider",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio><div role="slider" tabindex="0" aria-controls="a"'
        ' aria-label="Volume" aria-valuenow="5" style="width:90px;height:20px"></div>',
        ["clear"],
        id="sound with a volume slider made of a div",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio>'
        '<input type="range" aria-controls="a" aria-label="Volume slider">',
        ["clear"],
        id="sound with a slider that says it is one",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio>'
        '<input type="range" aria-controls="a" aria-label="Volume up/down">',
        ["clear"],
        id="sound with a slider that says up and down",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio>'
        '<input type="range" aria-controls="a" aria-label="Carousel volume slider">',
        ["subject"],
        id="sound with a slider for the volume of a slideshow",
    ),
    pytest.param(
        '<audio autoplay></audio><input type="range" aria-label="Volume">',
        ["elsewhere"],
        id="sound with a volume slider nobody linked",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio><label>&#128266; <input type="range" aria-controls="a">'
        "</label>",
        ["name"],
        id="sound with a slider named by a sign",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio><input type="range" aria-controls="a" aria-label="Seek">',
        ["none"],
        id="sound with a slider that only moves along it",
    ),
    pytest.param(
        _hero(f'<input type="range" aria-label="Volume" style="{_ON_IT}">'),
        ["none"],
        id="a volume slider does not stop a video",
    ),
    pytest.param(
        "<audio autoplay></audio><button>Stop the music</button>",
        ["elsewhere"],
        id="sound with a button nobody linked",
    ),
    pytest.param(
        "<audio autoplay></audio><button><span hidden>Mute</span></button>",
        ["elsewhere"],
        id="sound with a button nobody linked, and its words are hidden",
    ),
    pytest.param(
        "<audio autoplay></audio>"
        '<div style="cursor:pointer"><i class="fa fa-volume-up"></i>&nbsp;</div>',
        ["elsewhere"],
        id="sound with an icon for the mouse only, and only its code says it",
    ),
    pytest.param(
        "<audio autoplay></audio><button hidden>Stop the music</button>",
        ["closed"],
        id="sound with a button nobody linked, in a closed menu",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio><button aria-controls="a" hidden>Play</button>',
        ["hidden"],
        id="sound with a button that is not visible",
    ),
    pytest.param(
        '<audio autoplay></audio><div style="cursor:pointer">Mute</div>',
        ["elsewhere"],
        id="sound with a Mute for the mouse only, that nobody linked",
    ),
    pytest.param(
        '<audio id="a" autoplay></audio>'
        '<div aria-controls="a" style="cursor:pointer">Turn off the music</div>',
        ["keyboard"],
        id="sound with a Turn off for the mouse only",
    ),
    pytest.param(
        '<audio autoplay></audio><div style="cursor:pointer">Sound on</div>',
        ["elsewhere"],
        id="sound with a Sound on for the mouse only",
    ),
    pytest.param(
        '<audio autoplay></audio><div style="cursor:pointer">Music Therapy</div>',
        ["none"],
        id="sound on a page with a course about music",
    ),
    pytest.param(
        "<audio autoplay></audio><button>Search</button>", ["none"], id="sound with no button"
    ),
    # A field takes the place of a property of its form: form.matches is this field.
    pytest.param(
        _hero("") + f"<form>{_MATCHES}<button>Search</button></form>",
        ["none"],
        id="a form with a field called matches, and no button for the video",
    ),
    pytest.param(
        f"<form>{_MATCHES}{_hero(_button('Pause'))}</form>",
        ["clear"],
        id="a form with a field called matches around the video and its button",
    ),
    pytest.param(
        _for_the_mouse(f"Pause video<form>{_MATCHES}</form>"),
        ["keyboard"],
        id="a form with a field called matches in what a person presses",
    ),
]


@pytest.mark.parametrize(("body", "expected"), WRITTEN)
async def test_each_rule(page: Page, body: str, expected: list[str]) -> None:
    assert [answer for answer, _name in await _judge(page, body)] == expected


@pytest.mark.parametrize(
    ("outside", "inside"), [("", "Pause"), ("Pause", "<slot></slot>")], ids=["its own", "a slot"]
)
async def test_a_button_inside_a_web_component_counts(
    page: Page, outside: str, inside: str
) -> None:
    found = await _judge(
        page,
        _hero(f"<video-controls>{outside}</video-controls>")
        + f"""<script>
        document.querySelector('video-controls').attachShadow({{mode: 'open'}}).innerHTML =
          '<button style="position:absolute;right:16px;bottom:16px">{inside}</button>';
        </script>""",
    )
    assert found == [["clear", "Pause"]]


@pytest.mark.parametrize(
    ("body", "inside", "expected"),
    [
        (
            _hero("") + _FAR + '<x-part title="Pause video" style="cursor:pointer"></x-part>',
            '<button><svg width="20" height="20"></svg></button>',
            "elsewhere",
        ),
        (
            _hero(f'<div tabindex="0" style="{_ON_IT}"><x-part></x-part></div>'),
            '<a href="/band">Play with us</a>',
            "none",
        ),
    ],
    ids=["it has the words for its button", "a card around it"],
)
async def test_a_web_component_and_what_is_in_it(
    page: Page, body: str, inside: str, expected: str
) -> None:
    """The component is no box around its own button. What holds the component is one."""
    found = await _judge(
        page,
        body
        + f"""<script>
        document.querySelector('x-part').attachShadow({{mode: 'open'}}).innerHTML = '{inside}';
        </script>""",
    )
    assert [answer for answer, _name in found] == [expected]


async def test_an_unclear_result_names_the_control_nearest_to_a_sure_answer(page: Page) -> None:
    """The one that says pause, not the one with no name that comes first."""
    found = await _judge(page, _hero(_button("") + _button("Pause video", 'tabindex="-1"')))
    assert found == [["keyboard", "Pause video"]]


async def test_the_page_gets_nothing_of_ours(page: Page) -> None:
    before = await page.evaluate("Object.keys(window).length")
    await _judge(page, _hero(_button("Pause")))
    assert await page.evaluate("Object.keys(window).length") == before


async def test_the_words_for_every_reason() -> None:
    """Every reason has a sentence that names the control and says what to do."""
    for why in ("keyboard", "hidden", "shows", "subject", "other", "name", "elsewhere", "closed"):
        text = what_was_found("video", {"why": why, "name": "Pause clip", "beside": True})
        assert text.startswith("A control named \u201cPause clip\u201d ")
        assert text.endswith("see whether the video stops.")
    no_name = what_was_found("video", {"why": "name", "beside": True})
    assert "with no name is on or beside the video." in no_name
    # A sound has no place on the page, and turning it down is enough.
    unmute = what_was_found("audio", {"why": "name", "name": "Unmute"})
    assert "\u201cUnmute\u201d is linked to the sound in the page code, but its name" in unmute
    assert unmute.endswith("see whether the sound stops or gets quieter.")
