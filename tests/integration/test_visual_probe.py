"""Tests for the SC 1.3.2 visual (VLM) probe.

The vision model is stubbed (a fake provider), so these stay offline. The
no-op-without-a-provider path needs no browser; the real screenshot + DOM
extraction path uses Playwright with a fake provider returning canned JSON.
"""

from __future__ import annotations

import base64
import io
import wave
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from audit.analyzer.focus.check import FocusCheck
from audit.analyzer.keyboard import KeyboardProbe
from audit.analyzer.keyboard.check import KeyboardCheck
from audit.analyzer.ollama_base import OllamaError
from audit.analyzer.page_checks import by_key
from audit.analyzer.visual import VisualProbe
from audit.analyzer.visual.base import (
    RULE_AUTOPLAY_AUDIO_NO_CONTROL,
    RULE_AUTOPLAY_AUDIO_UNCLEAR,
    RULE_MEANINGFUL_SEQUENCE,
    RULE_MOTION_NO_PAUSE,
    RULE_MOTION_UNCLEAR,
    VisualFinding,
)
from audit.analyzer.visual.check import VisualCheck
from audit.crawler.js_fetcher import JsFetcher


class _FakeVision:
    """Stands in for OllamaVisionProvider."""

    def __init__(self, result: dict[str, Any] | Exception) -> None:
        self._result = result
        self.calls = 0

    async def describe_json(
        self, image_bytes: bytes, prompt: str, *, mime: str = "image/png"
    ) -> dict[str, Any]:
        self.calls += 1
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


# ---- no-op / dataclass (no browser) --------------------------------------


def test_finding_repo_kwargs_pipeline_is_visual() -> None:
    f = VisualFinding(
        rule_id=RULE_MEANINGFUL_SEQUENCE,
        target_selector="body",
        failure_summary="x",
        html_snippet="",
        help="y",
    )
    kw = f.to_repo_kwargs()
    assert kw["pipeline"] == "visual"
    assert kw["criterion_sc"] == "1.3.2"
    assert kw["wcag_level"] == "A"
    assert "meaningful-sequence" in f.help_url


# ---- live page + stubbed provider ----------------------------------------

playwright = pytest.importorskip("playwright.async_api")

_HTML = """<!doctype html><html lang=en><head><meta charset=utf-8></head><body>
<h1>Checkout</h1><p>Enter your shipping address below.</p>
<p>Then choose a payment method.</p><p>Finally, review and submit.</p>
</body></html>"""


# The browser is one per module (tests/integration/conftest.py), so a test
# that takes ``page`` must run on the module's event loop; each still gets its
# own context. The module carries a synchronous test, which a module-wide
# asyncio mark would warn about, so the loop scope is set per test instead.
@pytest_asyncio.fixture(loop_scope="module")
async def page(browser):  # type: ignore[no-untyped-def]
    ctx = await browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        p = await ctx.new_page()
        await p.set_content(_HTML)
        yield p
    finally:
        await ctx.close()


@pytest.mark.asyncio(loop_scope="module")
async def test_reports_mismatch(page) -> None:  # type: ignore[no-untyped-def]
    provider = _FakeVision(
        {"mismatch": True, "reason": "submit before fields", "confidence": "high"}
    )
    result = await VisualProbe(provider=provider).run(page)  # type: ignore[arg-type]
    assert provider.calls == 1  # it screenshotted + extracted blocks + asked
    assert (result.motion_checked, result.reading_order_checked) == (True, True)
    assert len(result.findings) == 1
    f = result.findings[0]
    assert f.rule_id == RULE_MEANINGFUL_SEQUENCE
    assert f.criterion_sc == "1.3.2"
    assert f.impact == "serious"  # high confidence
    assert "submit before fields" in f.failure_summary
    assert f.to_repo_kwargs()["pipeline"] == "visual"


@pytest.mark.asyncio(loop_scope="module")
async def test_no_finding_when_order_is_fine(page) -> None:  # type: ignore[no-untyped-def]
    provider = _FakeVision({"mismatch": False, "reason": "", "confidence": "high"})
    result = await VisualProbe(provider=provider).run(page)  # type: ignore[arg-type]
    assert result.findings == []
    assert result.reading_order_checked  # nothing found is an answer
    assert provider.calls == 1


@pytest.mark.parametrize(
    "answer",
    [
        OllamaError("daemon down"),
        {"note": "not the question asked"},
        {"mismatch": None},
        # A text that says no is still a text: read as an answer, it means yes.
        {"mismatch": "false"},
    ],
    ids=["down", "other", "empty", "text"],
)
@pytest.mark.asyncio(loop_scope="module")
async def test_a_model_that_gives_no_answer_is_no_result(page, answer: Any) -> None:  # type: ignore[no-untyped-def]
    """No finding, and no page counted: the reading order was not compared.
    The motion part needs no model, so its answer still counts."""
    result = await VisualProbe(provider=_FakeVision(answer)).run(page)  # type: ignore[arg-type]
    assert result.findings == []
    assert (result.motion_checked, result.reading_order_checked) == (True, False)


@pytest.mark.asyncio(loop_scope="module")
async def test_a_page_with_no_text_the_check_reads_is_not_counted(page) -> None:  # type: ignore[no-untyped-def]
    """All its text is in plain boxes, so there was no order to compare."""
    await page.set_content("<html lang=en><body><div>Pay now</div><span>Total</span></body></html>")
    provider = _FakeVision({"mismatch": False})
    result = await VisualProbe(provider=provider).run(page)  # type: ignore[arg-type]
    assert provider.calls == 0
    assert (result.motion_checked, result.reading_order_checked) == (True, False)


@pytest.mark.asyncio
async def test_a_page_the_motion_part_failed_on_is_not_counted() -> None:
    class _BrokenPage:
        async def evaluate(self, _script: str, *_args: object) -> object:
            raise RuntimeError("the page went away")

    result = await VisualProbe(provider=None).run(_BrokenPage())  # type: ignore[arg-type]
    assert result.findings == []
    assert (result.motion_checked, result.reading_order_checked) == (False, False)


# ---- SC 2.2.2 motion check (deterministic, no provider needed) -----------

_MOTION_HTML = """<!doctype html><html lang=en><body>
<video autoplay src="bg.mp4"></video>
<video autoplay controls src="ok.mp4"></video>
<marquee>breaking news</marquee>
</body></html>"""


@pytest.mark.asyncio(loop_scope="module")
async def test_motion_flags_autoplay_and_marquee(page) -> None:  # type: ignore[no-untyped-def]
    await page.set_content(_MOTION_HTML)
    # provider=None: the deterministic 2.2.2 check still runs (no VLM needed).
    result = await VisualProbe(provider=None).run(page)
    assert (result.motion_checked, result.reading_order_checked) == (True, False)
    motion = [f for f in result.findings if f.rule_id == RULE_MOTION_NO_PAUSE]
    # Neither missing video resource played. Only marquee remains as a review lead.
    assert len(motion) == 1
    assert motion[0].target_selector == "marquee"
    assert all(f.criterion_sc == "2.2.2" for f in motion)
    assert all(f.to_repo_kwargs()["pipeline"] == "visual" for f in motion)


# A real video and a real sound, over the five and the three seconds from which
# WCAG 2.2.2 and 1.4.2 apply, so the check measures playback as on a site.
_ASSETS = Path(__file__).parents[1] / "fixtures" / "tool_comparison" / "assets"


def _clip(tag: str, name: str) -> str:
    data = base64.b64encode((_ASSETS / name).read_bytes()).decode()
    return f"data:{tag}/{Path(name).suffix[1:]};base64,{data}"


@pytest.mark.parametrize(
    ("tag", "clip", "button", "rule_id"),
    [
        ("video", "tide-gauge.webm", "Pause video", RULE_MOTION_NO_PAUSE),
        ("audio", "harbor-chime.wav", "Stop sound", RULE_AUTOPLAY_AUDIO_NO_CONTROL),
    ],
    ids=["video", "audio"],
)
@pytest.mark.asyncio(loop_scope="module")
async def test_media_whose_button_points_to_it_is_left_out(  # type: ignore[no-untyped-def]
    page, tag: str, clip: str, button: str, rule_id: str
) -> None:
    """It was reported like media with no control: Python made a backspace
    character of each ``\\b`` in the script, so no button's name matched."""
    media = f'{tag} autoplay {"muted" if tag == "video" else ""} src="{_clip(tag, clip)}"'
    await page.set_content(
        f"""<!doctype html><html lang=en><body>
        <{media} id="has-button"></{tag}>
        <button type="button" aria-controls="has-button">{button}</button>
        <{media} id="has-none"></{tag}>
        </body></html>"""
    )
    await page.wait_for_function(
        "tag => [...document.querySelectorAll(tag)].every(m => m.currentTime > 0)", arg=tag
    )
    found = (await VisualProbe(provider=None).run(page)).findings
    assert [(f.rule_id, f.target_selector) for f in found] == [(rule_id, f"{tag}#has-none")]


_BOX = "position:relative;width:400px;height:200px;margin:80px"


@pytest.mark.asyncio(loop_scope="module")
async def test_each_video_is_judged_by_its_own_pause_button(page) -> None:  # type: ignore[no-untyped-def]
    """Three videos with no name of their own. Reported as "video", only the first
    of them would be in the report."""
    video = f'<video autoplay muted loop src="{_clip("video", "tide-gauge.webm")}"'
    video += ' style="width:400px;height:200px"></video>'
    on_it = "position:absolute;right:8px;bottom:8px"
    await page.set_content(
        f"""<!doctype html><html lang=en><body style="display:flex">
        <div style="{_BOX}">{video}
          <button type="button" style="{on_it}">Pause background video</button></div>
        <div style="{_BOX}">{video}
          <span style="{on_it};cursor:pointer">Pause background video</span></div>
        <div style="{_BOX}">{video}</div>
        </body></html>"""
    )
    await page.set_viewport_size({"width": 1800, "height": 400})  # out of view, none plays
    await page.wait_for_function(
        "() => [...document.querySelectorAll('video')].every(m => m.currentTime > 0)"
    )
    unclear, clear = (await VisualProbe(provider=None).run(page)).findings
    assert (unclear.rule_id, clear.rule_id) == (RULE_MOTION_UNCLEAR, RULE_MOTION_NO_PAUSE)
    assert "div:nth-of-type(2)" in unclear.target_selector
    assert "div:nth-of-type(3)" in clear.target_selector
    # What the person who checks it needs: which control, and what to do with it.
    assert (
        "\u201cPause background video\u201d seems to be for the video, but the Tab key does "
        "not reach it. Press it" in unclear.failure_summary
    )
    for finding in (unclear, clear):
        assert finding.failure_summary.startswith("Runtime playback measurement:")


@pytest.mark.asyncio(loop_scope="module")
async def test_a_link_to_help_text_makes_the_video_unclear(page) -> None:  # type: ignore[no-untyped-def]
    """It points to the video in the page code, so it was taken for its button."""
    clip = _clip("video", "tide-gauge.webm")
    await page.set_content(
        f"""<!doctype html><html lang=en><body>
        <video id="v" autoplay muted loop width="400" src="{clip}"></video>
        <div style="height:600px"></div>
        <a href="#help" aria-controls="v">Pause video</a>
        <p id="help">Press the space bar.</p></body></html>"""
    )
    await page.wait_for_function("() => document.querySelector('video').currentTime > 0")
    (found,) = (await VisualProbe(provider=None).run(page)).findings
    assert (found.rule_id, found.target_selector) == (RULE_MOTION_UNCLEAR, "video#v")
    assert (
        "\u201cPause video\u201d is linked to the video in the page code, but it may only "
        "show another part of the page. Press it" in found.failure_summary
    )


@pytest.mark.asyncio(loop_scope="module")
async def test_a_button_that_says_it_stops_the_sound_makes_the_sound_unclear(page) -> None:  # type: ignore[no-untyped-def]
    await page.set_content(
        f"""<!doctype html><html lang=en><body>
        <audio autoplay src="{_clip("audio", "harbor-chime.wav")}"></audio>
        <button type="button">Stop the music</button></body></html>"""
    )
    await page.wait_for_function("() => document.querySelector('audio').currentTime > 0")
    (found,) = (await VisualProbe(provider=None).run(page)).findings
    assert (found.rule_id, found.criterion_sc) == (RULE_AUTOPLAY_AUDIO_UNCLEAR, "1.4.2")
    assert "\u201cStop the music\u201d is somewhere else on the page." in found.failure_summary


@pytest.mark.asyncio(loop_scope="module")
async def test_a_clip_that_starts_again_while_it_is_measured_counts(page) -> None:  # type: ignore[no-untyped-def]
    """Its time went back, from the end to the start, so it seemed to stand still."""
    await page.set_content(
        f"""<!doctype html><html lang=en><body>
        <video autoplay muted loop src="{_clip("video", "tide-gauge.webm")}"></video>
        </body></html>"""
    )
    await page.wait_for_function("() => document.querySelector('video').currentTime > 0")
    await page.evaluate(
        """() => new Promise((resolve) => {
          const video = document.querySelector('video');
          video.addEventListener('seeked', resolve, {once: true});
          video.currentTime = video.duration - 0.1;
        })"""
    )
    (found,) = (await VisualProbe(provider=None).run(page)).findings
    assert found.rule_id == RULE_MOTION_NO_PAUSE


@pytest.mark.asyncio(loop_scope="module")
async def test_the_page_is_put_back_when_the_check_fails(page) -> None:  # type: ignore[no-untyped-def]
    """An error in the check must not move the page for the checks that come next."""
    await page.set_content(
        f"""<!doctype html><html lang=en><body style="height:3000px">
        <video autoplay muted loop src="{_clip("video", "tide-gauge.webm")}"
          style="width:400px;height:200px"></video><button>Search</button></body></html>"""
    )
    await page.wait_for_function("() => document.querySelector('video').currentTime > 0")
    # A page's own script can take away what the check needs.
    await page.evaluate("document.querySelector('button').checkVisibility = null; scrollTo(0, 900)")
    assert not (await VisualProbe(provider=None).run(page)).motion_checked
    assert await page.evaluate("scrollY") == 900


@pytest.mark.parametrize("scrolls", ["the page", "a box"])
@pytest.mark.asyncio(loop_scope="module")
async def test_a_video_is_found_after_the_keyboard_check_left_it_behind(  # type: ignore[no-untyped-def]
    page, scrolls: str
) -> None:
    """In a scan the keyboard check comes first, and leaves the page at its last Tab
    stop. The browser stops a silent video that is out of view, so the one at the top
    of oldvic.ac.uk, with no way to pause it, was not reported."""
    box = "height:100vh;overflow:auto" if scrolls == "a box" else ""
    links = "".join(f'<p style="margin:90px"><a href="#{n}">Show {n}</a></p>' for n in range(30))
    await page.set_content(
        f"""<!doctype html><html lang=en><body><main style="{box}">
        <video autoplay muted loop src="{_clip("video", "tide-gauge.webm")}"
          style="width:400px;height:200px"></video>{links}</main></body></html>"""
    )
    await page.wait_for_function("() => document.querySelector('video').currentTime > 0")
    await KeyboardProbe(max_focusable=10).run(page)
    await page.wait_for_function("() => document.querySelector('video').paused")
    where = "() => [scrollY, document.querySelector('main').scrollTop]"
    before = await page.evaluate(where)
    assert max(before) > 1000
    (found,) = (await VisualProbe(provider=None).run(page)).findings
    assert found.rule_id == RULE_MOTION_NO_PAUSE
    # The checks that come next find the page as they did before.
    assert await page.evaluate(where) == before


# Many sites start a video with a script, and its code has no autoplay to see. Until
# 2026-12-24 the check did not look at one: maversystem.com, whose own statement says
# that the video cannot be paused, got no result.
_IN_VIEW = "new IntersectionObserver(([seen]) => { if (seen.isIntersecting) media.play() })"
_STARTS = {
    "as it loads": "media.play()",  # maversystem.com, studentsunionucl.org, nasa.gov
    "in view": f"{_IN_VIEW}.observe(media)",  # github.com
    "with a key": "addEventListener('keydown', () => media.play(), {once: true})",
}


def _started_by_script(tag: str, starts: str, *, top: int = 0, button: str = "") -> str:
    """A page that is long enough for the keyboard check to scroll."""
    clip = _clip(tag, "tide-gauge.webm" if tag == "video" else "harbor-chime.wav")
    muted = "muted playsinline" if tag == "video" else ""
    links = "".join(f'<p style="margin:90px"><a href="#{n}">Show {n}</a></p>' for n in range(30))
    return f"""<!doctype html><html lang=en><title>A video</title><body style="margin:0">
        <div style="height:{top}px"></div>
        <{tag} loop {muted} src="{clip}" style="width:400px;height:200px"></{tag}>{button}
        {links}<script>const media = document.querySelector('{tag}'); {_STARTS[starts]};</script>
        </body></html>"""


@pytest.mark.parametrize(
    ("tag", "starts", "button", "expected"),
    [
        ("video", "as it loads", "", RULE_MOTION_NO_PAUSE),
        ("video", "in view", "", RULE_MOTION_NO_PAUSE),
        ("video", "as it loads", "<button>Pause video</button>", None),
        # Nobody asked for these. A visitor's own first key would start them too, or it
        # was only the scan's: a person has to look.
        ("video", "with a key", "", RULE_MOTION_UNCLEAR),
        ("audio", "with a key", "", RULE_AUTOPLAY_AUDIO_UNCLEAR),
        ("video", "with a key", "<button>Pause video</button>", None),
    ],
)
@pytest.mark.asyncio(loop_scope="module")
async def test_a_scan_judges_media_that_a_script_starts(  # type: ignore[no-untyped-def]
    browser, tag: str, starts: str, button: str, expected: str | None
) -> None:
    """In the order of a scan: the keyboard and the focus check act on the page first."""
    context = await browser.new_context(viewport={"width": 1440, "height": 900})

    async def answer(route: Any) -> None:
        await route.fulfill(
            content_type="text/html", body=_started_by_script(tag, starts, button=button)
        )

    try:
        await context.route("**/*", answer)
        fetcher = JsFetcher(
            user_agent="test",
            shared_context=context,
            checks=by_key(
                KeyboardCheck(KeyboardProbe(max_focusable=10)), FocusCheck(), VisualCheck()
            ),
        )
        result = await fetcher.fetch("http://page.test/")
        found = [item.occurrence for item in result.checks["visual"].found]
    finally:
        await context.close()
    assert [f.rule_id for f in found] == ([expected] if expected else [])
    thing = "video" if tag == "video" else "sound"
    for finding in found:
        assert finding.failure_summary.startswith("Runtime playback measurement:")
        assert (f"see whether the {thing} starts when nobody asks for it" in str(finding)) == (
            starts == "with a key"
        )


@pytest.mark.asyncio(loop_scope="module")
async def test_a_video_that_a_check_started_is_not_reported(page) -> None:  # type: ignore[no-untyped-def]
    """github.com has a second video, further down, that plays once it is in view. The
    keyboard check scrolls to it, and it plays on after the page is back at its top."""
    await page.set_content(_started_by_script("video", "in view", top=2000))
    probe = VisualProbe()
    playing = await probe.what_plays(page)
    # Scrolled to here, and not by the keyboard check: that can be past the video before
    # the browser has drawn it, and then nothing starts it.
    await page.evaluate("() => scrollTo(0, 2000)")
    await page.wait_for_function("() => document.querySelector('video').currentTime > 0")
    assert (await probe.run(page, playing)).findings == []
    # Without the note, it would be one that started by itself.
    assert [f.rule_id for f in (await probe.run(page)).findings] == [RULE_MOTION_NO_PAUSE]


@pytest.mark.parametrize(
    ("seconds", "repeats", "expected"),
    [
        (5, "", []),
        (6, "", [RULE_MOTION_NO_PAUSE]),
        (5, "loop", [RULE_MOTION_NO_PAUSE]),
    ],
)
@pytest.mark.asyncio(loop_scope="module")
async def test_a_short_clip_is_reported_only_when_it_repeats(  # type: ignore[no-untyped-def]
    page, seconds: int, repeats: str, expected: list[str]
) -> None:
    """apple.com's home page plays one of five seconds, once, and WCAG 2.2.2 allows that.
    The one behind ecista.com's home page is as short and starts again without end. Its
    own statement says that nothing pauses it, and it was not reported."""
    file = io.BytesIO()
    with wave.open(file, "wb") as sound:  # Silence of the right length, with no file to keep.
        sound.setnchannels(1)
        sound.setsampwidth(1)
        sound.setframerate(8000)
        sound.writeframes(b"\x80" * 8000 * seconds)
    clip = f"data:audio/wav;base64,{base64.b64encode(file.getvalue()).decode()}"
    await page.set_content(
        f"""<!doctype html><html lang=en><body>
        <video muted {repeats} src="{clip}" style="width:400px;height:200px"></video>
        <script>document.querySelector('video').play()</script></body></html>"""
    )
    await page.wait_for_function("() => document.querySelector('video').currentTime > 0")
    found = (await VisualProbe().run(page)).findings
    assert [f.rule_id for f in found] == expected
    for finding in found:
        assert ("seconds, and it repeats." in finding.failure_summary) == bool(repeats)


@pytest.mark.asyncio(loop_scope="module")
async def test_only_the_slide_that_shows_is_judged(page) -> None:  # type: ignore[no-untyped-def]
    """asalaser.com plays the videos of all its slides at the same time. The videos of the
    hidden ones reach into the window, where their slide cuts them off. Three were reported
    as failures, though nobody can see them and Pause Slide stops every one of them."""
    slide = f'''<div class="slick-slide" style="flex:0 0 1440px;height:600px;overflow:hidden">
        <video class="covervid-video" autoplay muted loop playsinline
        src="{_clip("video", "tide-gauge.webm")}"
        style="position:relative;left:561px;width:1458px;height:820px"></video></div>'''
    await page.set_viewport_size({"width": 1440, "height": 900})
    await page.set_content(
        f"""<!doctype html><html lang=en><body style="margin:0">
        <div style="position:relative;overflow:hidden">
          <div class="slick-track"
            style="display:flex;transform:translateX(-1440px);transition:transform 600ms">
            {slide * 4}</div>
          <button id="togglePlay" aria-label="Pause Slide"
            style="position:absolute;left:1354px;top:520px">&#10074;&#10074;</button>
        </div>
        <script>for (const video of document.querySelectorAll('video')) video.play()</script>
        </body></html>"""
    )
    await page.wait_for_function(
        "() => [...document.querySelectorAll('video')].every(m => m.currentTime > 0)"
    )
    assert [f.rule_id for f in (await VisualProbe().run(page)).findings] == [RULE_MOTION_UNCLEAR]
    # While one slide goes and the next one comes, parts of both show.
    await page.evaluate(
        "() => document.querySelector('.slick-track').style.transform = 'translateX(-2880px)'"
    )
    assert [f.rule_id for f in (await VisualProbe().run(page)).findings] == [RULE_MOTION_UNCLEAR]


@pytest.mark.parametrize(
    ("around", "reported"),
    [
        pytest.param(
            "<div style='display:flex;width:800px;overflow-x:auto'>%s%s</div>",
            ["video#one"],
            id="a slide to scroll to",
        ),
        pytest.param(
            "<style>body{overflow-x:hidden}</style><div style='display:flex;gap:700px'>%s%s</div>",
            ["video#one"],
            id="a slide beside the window",
        ),
        pytest.param(
            """<x-show>%s%s</x-show><script>customElements.define('x-show', class extends
            HTMLElement { constructor() { super(); this.attachShadow({mode: 'open'}).innerHTML =
            '<div style="width:800px;overflow:hidden"><p style="display:flex"><slot></p></div>'
            }})</script>""",
            ["video#one"],
            id="a slide in a web component",
        ),
        pytest.param(
            "%s<div style='height:0;overflow:hidden'>%s</div>",
            ["video#one"],
            id="a closed panel",
        ),
        pytest.param(
            "%s<div style='opacity:0'>%s</div>",
            ["video#one"],
            id="a slide that has faded out",
        ),
        # People read a page downwards, so they come to this one.
        pytest.param(
            "<main style='display:block;height:300px;overflow-y:auto'>%s%s</main>",
            ["video#one", "video#two"],
            id="further down a page that scrolls in a box",
        ),
    ],
)
@pytest.mark.asyncio(loop_scope="module")
async def test_only_a_video_that_shows_is_reported(  # type: ignore[no-untyped-def]
    page, around: str, reported: list[str]
) -> None:
    """The page plays both of its videos."""
    video = f"""<video id="%s" muted loop src="{_clip("video", "tide-gauge.webm")}"
        style="flex:0 0 800px;width:800px;height:300px"></video>"""
    await page.set_content(
        "<!doctype html><html lang=en><body>"
        + around % (video % "one", video % "two")
        + "<script>for (const video of document.querySelectorAll('video')) video.play()</script>"
    )
    await page.wait_for_function(
        "() => [...document.querySelectorAll('video')].every(m => m.currentTime > 0)"
    )
    found = (await VisualProbe().run(page)).findings
    assert [(f.rule_id, f.target_selector) for f in found] == [
        (RULE_MOTION_NO_PAUSE, selector) for selector in reported
    ]


@pytest.mark.asyncio(loop_scope="module")
async def test_a_page_that_moved_on_has_nothing_noted(page) -> None:  # type: ignore[no-untyped-def]
    """It loaded another document after the note was taken. Whether its video started by
    itself is not known, so a person has to look."""
    probe = VisualProbe()
    playing = await probe.what_plays(page)
    await page.goto("about:blank")
    await page.set_content(_started_by_script("video", "as it loads"))
    await page.wait_for_function("() => document.querySelector('video').currentTime > 0")
    result = await probe.run(page, playing)
    assert result.motion_checked
    assert [f.rule_id for f in result.findings] == [RULE_MOTION_UNCLEAR]


@pytest.mark.asyncio
async def test_a_page_that_cannot_say_what_plays_stops_nothing() -> None:
    class _BrokenPage:
        async def evaluate_handle(self, _script: str) -> object:
            raise RuntimeError("the page went away")

    assert await VisualProbe().what_plays(_BrokenPage()) == []  # type: ignore[arg-type]


class _RuntimeMediaPage:
    async def evaluate(self, _script: str, *_args: object) -> list[dict[str, str]]:
        return [
            {
                "kind": "video",
                "selector": "video#hero",
                "html": '<video id="hero" autoplay></video>',
                "detail": (
                    "Runtime playback measurement: video currentTime advanced 0.34 seconds; "
                    "duration is 12.00 seconds"
                ),
            },
            {
                "kind": "audio",
                "selector": "audio#intro",
                "html": '<audio id="intro" autoplay></audio>',
                "detail": (
                    "Runtime playback measurement: audio currentTime advanced 0.35 seconds; "
                    "duration is 8.00 seconds"
                ),
            },
        ]


@pytest.mark.asyncio
async def test_runtime_media_uses_distinct_wcag_criteria() -> None:
    findings = await VisualProbe(provider=None)._check_motion(_RuntimeMediaPage())  # type: ignore[arg-type]
    assert [(finding.rule_id, finding.criterion_sc) for finding in findings] == [
        (RULE_MOTION_NO_PAUSE, "2.2.2"),
        (RULE_AUTOPLAY_AUDIO_NO_CONTROL, "1.4.2"),
    ]
    assert all("Runtime playback measurement:" in finding.failure_summary for finding in findings)


@pytest.mark.asyncio(loop_scope="module")
async def test_motion_clean_page_no_findings(page) -> None:  # type: ignore[no-untyped-def]
    # The default fixture (_HTML) has no autoplay/marquee → no motion findings.
    assert (await VisualProbe(provider=None).run(page)).findings == []
