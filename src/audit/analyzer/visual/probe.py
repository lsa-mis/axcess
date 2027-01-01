"""SC 1.3.2, Meaningful Sequence probe (VLM).

Screenshots the rendered page and lists its text content in DOM/source
order (the order a screen reader reads). A local vision model judges whether
the *visual* reading order in the screenshot matches that source order, CSS
(flex/grid ``order``, floats, absolute positioning) can make them diverge so
a screen-reader user hears a different, confusing sequence than a sighted
user sees.

Page-level: at most one finding per page. No-op when no vision provider is
available, so a crawl without Ollama just skips it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from audit import check_log
from audit.analyzer.browser_check_finding import PICTURE_OPTIONS
from audit.analyzer.element_path import ELEMENT_PATH_JS
from audit.analyzer.ollama_base import OllamaError
from audit.analyzer.revealed import SCOPE_JS
from audit.analyzer.visual.base import (
    RULE_AUTOPLAY_AUDIO_NO_CONTROL,
    RULE_AUTOPLAY_AUDIO_UNCLEAR,
    RULE_MEANINGFUL_SEQUENCE,
    RULE_MOTION_NO_PAUSE,
    RULE_MOTION_UNCLEAR,
    VisualFinding,
)
from audit.analyzer.visual.pause_control import PAUSE_CONTROL_JS, thing_of, what_was_found
from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import JSHandle, Page

    from audit.analyzer.vlm.vision import OllamaVisionProvider

    # What ``VisualProbe.what_plays`` noted. None: no check came before this one,
    # so whatever plays has started by itself.
    Playing = JSHandle | list[Any] | None

log = get_logger(__name__)

# Block-level, text-bearing elements, in document order = the screen-reader
# reading sequence. Capped so a huge page can't blow the prompt.
_DOM_ORDER_JS = """
(cap) => {
  const out = [];
  const els = document.querySelectorAll(
    'h1,h2,h3,h4,h5,h6,p,li,blockquote,figcaption,td,th,dt,dd'
  );
  for (const el of els) {
    if (out.length >= cap) break;
    const t = (el.innerText || '').trim().replace(/\\s+/g, ' ');
    if (t) out.push(t.slice(0, 120));
  }
  return out;
}
"""

# What plays now. ``paused`` turns false as soon as the browser accepts a script's
# play(), and stays true when it refuses. The scan's browser lets sound start by itself
# (``scan_browser.SOUND_STARTS_BY_ITSELF``).
_PLAYING_JS = "() => [...document.querySelectorAll('video, audio')].filter((m) => !m.paused)"

# Runtime media check. Markup alone is not evidence that media played: a
# missing/blocked resource, browser autoplay policy, or a zero-length asset can
# all leave an ``autoplay`` element inert. Measure ``currentTime`` instead and
# apply the correct criterion: visible video motion is SC 2.2.2; audible audio
# is SC 1.4.2. Whether the page has a way to stop it is ``pause_control``'s to
# say. Marquee remains a manual-review lead because its duration and any custom
# control still require page-context review.
_LOOK_JS = r"""
const look = async (everyMedia, byItself) => {
  // The short form reports have always had, when it names this element alone. Of
  // two videos on a page one can have a button, so "video" would point at the wrong one.
  const cssPath = (el) => {
    const tag = el.tagName.toLowerCase();
    const first = typeof el.className === 'string' ? el.className.trim().split(/\s+/)[0] : '';
    const short = el.id ? `${tag}#${CSS.escape(el.id)}`
      : first ? `${tag}.${CSS.escape(first)}` : tag;
    return document.querySelectorAll(short).length === 1 ? short : elementPath(el, true);
  };
  const inView = (media) => {
    const rect = media.getBoundingClientRect();
    return rect.width > 2 && rect.bottom > 0 && rect.top < innerHeight;
  };
  const stopped = (media) => media.paused && !media.ended && media.readyState >= 2 &&
    inView(media);
  for (let i = 0; i < 20 && byItself.some(stopped); i++) {
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  const start = new Map(everyMedia.map((media) => [media, Number(media.currentTime || 0)]));
  // Once more while a slideshow goes from one slide to the next: parts of both show, and
  // its button is beside one of them only.
  const places = () => everyMedia.map((media) => media.getBoundingClientRect().left).join();
  for (let i = 0, last; i < 5 && last !== places(); i++) {
    last = places();
    await new Promise((resolve) => setTimeout(resolve, 350));
  }
  // A clip that repeats may have gone back to its start in between.
  const advanced = (media) => {
    const by = Number(media.currentTime || 0) - start.get(media);
    return by < 0 && media.loop && Number.isFinite(media.duration) ? by + media.duration : by;
  };
  const active = (media) => !media.paused && !media.ended && media.readyState >= 2 &&
    advanced(media) > 0.05;
  // A slideshow can play the videos of all its slides, and only one of them shows
  // (asalaser.com). One that fades hides a slide with the opacity of a box around it.
  const visible = (media) => shownPart(media, true).every(([from, to]) => to - from > 2) &&
    media.checkVisibility({opacityProperty: true, visibilityProperty: true});
  const moving = everyMedia.filter((m) => m.tagName === 'VIDEO' && active(m) && visible(m));
  const candidates = everyMedia.filter((media) => {
    if (media.controls || !inScope(media) || !active(media)) return false;
    const isAudio = media.tagName === 'AUDIO';
    // One that a check may have started is still a person's to look at, when the page
    // shows it as it opens: it may only be late. Further down, coming into view is
    // what started it, and it plays on out of view because a script started it.
    if (!byItself.includes(media) && !isAudio && !inView(media)) return false;
    // WCAG allows 3 seconds of sound and 5 of movement. A video that repeats moves for
    // longer, however short it is: the one behind ecista.com lasts 5.0 seconds.
    if (isAudio ? media.duration <= 3 : media.duration <= 5 && !media.loop) return false;
    return isAudio ? !media.muted && media.volume > 0 : visible(media);
  });
  const controls = candidates.length ? pressable() : [];
  const out = candidates.map((media) => {
    const tag = media.tagName.toLowerCase();
    const duration = Number(media.duration);
    return {
      kind: tag,
      selector: cssPath(media),
      html: (media.outerHTML || '').slice(0, 240),
      detail: `Runtime playback measurement: ${tag} currentTime advanced ` +
        `${advanced(media).toFixed(2)} seconds; duration is ` +
        (Number.isFinite(duration)
          ? `${duration.toFixed(2)} seconds${media.loop ? ', and it repeats' : ''}` : 'continuous'),
      by_itself: byItself.includes(media),
      control: pauseControl(media, moving.filter((m) => m !== media), everyMedia, controls),
    };
  });
  for (const m of scoped(document.querySelectorAll('marquee'))) {
    out.push({
      kind: 'motion_review',
      selector: cssPath(m),
      html: (m.outerHTML || '').slice(0, 240),
      detail: '<marquee> creates moving content; confirm that it lasts more than 5 seconds ' +
        'or repeats, and that no custom pause, stop, or hide control is available',
    });
  }
  return out;
};
"""

# Looks at the page from its top, as it opens, and puts it back afterwards, also when the
# look fails: other checks come next. A scan gets here after the keyboard check, which leaves
# the page at its last Tab stop, and a browser stops a silent video that is out of view: on
# oldvic.ac.uk nothing moved any more. scroll(), because old libraries put their own scrollTo()
# on every element.
#
# ``before`` is what ``what_plays`` noted, or null when no check came first.
_MOTION_JS = (
    "async (before) => {"
    + ELEMENT_PATH_JS
    + SCOPE_JS
    + PAUSE_CONTROL_JS
    + _LOOK_JS
    + r"""
  const everyMedia = [...document.querySelectorAll('video, audio')];
  // Nothing to judge, so none of the waits below. Asked here and not before the check:
  // the keyboard check can bring a video that was not there yet.
  if (!everyMedia.length && !document.querySelector('marquee')) return [];
  // In what a click opened, nothing started by itself: the click may have asked for it.
  // The page stays as it is scrolled, because scrolling closes many menus.
  if (window.__axcessOnlyRevealed) return await look(everyMedia, []);
  // What started by itself: its code says autoplay, or it played before any check
  // had touched the page. Many sites start a video with a script instead (nasa.gov,
  // maversystem.com), and nothing in the page's code shows that. A script can also
  // start one because of a check: on github.com the second video starts when the
  // keyboard check scrolls down to it.
  const plays = everyMedia.filter((media) => !media.paused);
  const byItself = everyMedia.filter((media) =>
    media.hasAttribute('autoplay') || (before || plays).includes(media));
  const scrolled = [...new Set([...byItself, ...plays].flatMap(above))]
    .filter((box) => box.scrollTop > 0).map((box) => [box, box.scrollTop]);
  try {
    for (const [box] of scrolled) box.scroll({top: 0, behavior: 'instant'});
    return await look(everyMedia, byItself);
  } finally {
    for (const [box, top] of scrolled) box.scroll({top, behavior: 'instant'});
  }
}
"""
)

_PROMPT = """You are a WCAG 2.2 specialist evaluating SC 1.3.2 Meaningful Sequence (Level A).

The attached screenshot shows a rendered web page. Below is that page's text content listed in
DOM / source order, the order a screen reader reads it.

Question: does the VISUAL reading order in the screenshot (top-to-bottom, then
left-to-right) match this source order? A FAILURE is when CSS (flex/grid `order`,
floats, absolute positioning, RTL) makes the visual order differ from the source
order, so a screen-reader user hears content in a different, confusing sequence
than a sighted user sees.

Only report a mismatch when the divergence would affect MEANING or comprehension.
Trivial differences, or content you can't clearly correlate, are NOT failures.
When unsure, report no mismatch.

Source order:
{blocks}

Return ONLY this JSON (no prose):
{{"mismatch": <true|false>, "reason": "<one sentence>", "confidence": "<high|medium|low>"}}
"""

_MAX_BLOCKS = 60

_MAY_START = (
    "The {thing} was first found playing after Axcess had moved through the page for its other "
    "checks. That may have started it. Open the page and see whether the {thing} starts when "
    "nobody asks for it. If it does, it needs a way to stop it."
)

_AFTER_CLICK = (
    "The {thing} was playing in a part of the page that a click opened. If the click asked for "
    "it, as a Play button does, it did not start by itself. If not, it needs a way to stop it."
)


@dataclass(frozen=True)
class VisualResult:
    """What the visual checks found on one page, and which of them gave an answer.

    The two are told apart because the reading order needs a vision model: it can
    be off, or fail on a page whose motion was checked. A report counts a page only
    for the part that worked on it.
    """

    findings: list[VisualFinding]
    motion_checked: bool
    reading_order_checked: bool


async def moving_content(page: Page, playing: Playing = None) -> list[dict[str, Any]]:
    """What plays or moves by itself on the page now, each with its way to stop.

    Media with a clear way to stop it are in the list too, so that the labelled
    set of real pages (``tests/real_pages``) can see what was judged and why.
    ``by_itself`` is False for one that a check may have started.
    """
    try:
        raw: Any = await page.evaluate(_MOTION_JS, playing)
    except Exception:
        if playing is None:
            raise
        # The page has gone to another document since, and the note went with it.
        raw = await page.evaluate(_MOTION_JS, [])
    return [item for item in raw or [] if isinstance(item, dict)]


@dataclass
class VisualProbe:
    """Runs the visual-pipeline checks on a live page.

    - SC 1.4.2 / 2.2.2 (runtime): playing audio or moving video without controls.
      Always runs, no model needed.
    - SC 1.3.2 (VLM): visual reading order vs DOM order. Only runs when a
      vision ``provider`` is supplied; no-ops otherwise.
    """

    provider: OllamaVisionProvider | None = None
    max_blocks: int = _MAX_BLOCKS
    #: A sign-in scan, whose log lines say nothing about the page.
    suppress_diagnostics: bool = False

    async def what_plays(self, page: Page) -> Playing:
        """The videos and sounds that play now, for ``run`` later. Never raises.

        Ask right before the first check that acts on the page. The keyboard check
        presses Tab and scrolls, and the focus check scrolls, and either can start
        a video that nobody would have seen start by itself. ``run`` comes after
        both, too late to tell. Why the motion check does not simply come first: a
        video that is late, or that a page stops after five seconds as it should,
        would be judged too early.
        """
        try:
            return await page.evaluate_handle(_PLAYING_JS)
        except Exception:
            return []  # Nothing is known, so nothing is said to start by itself.

    async def run(self, page: Page, playing: Playing = None) -> VisualResult:
        """Run both checks. Never raises, each is isolated."""
        # None: that part gave no answer.
        motion: list[VisualFinding] | None = None
        reading_order: list[VisualFinding] | None = None
        try:
            motion = await self._check_motion(page, playing)
        except Exception as exc:
            self._not_run(page, "motion", "The motion check", exc)
        try:
            reading_order = await self._check_meaningful_sequence(page)
        except Exception as exc:
            self._not_run(page, "reading_order", "The visual reading order check", exc)
        return VisualResult(
            findings=[*(motion or ()), *(reading_order or ())],
            motion_checked=motion is not None,
            reading_order_checked=reading_order is not None,
        )

    def _not_run(self, page: Page, part: str, what: str, exc: Exception) -> None:
        protected = self.suppress_diagnostics
        check_log.not_run(
            "visual",
            scope="page",
            part=part,
            url=None if protected else check_log.url_of(page),
            protected=protected,
            reason=check_log.failure(what, exc, protected=protected),
        )

    async def run_after_click(self, page: Page) -> list[VisualFinding]:
        """The motion check in what a click opened (``only_revealed``). Never raises.

        Not the reading order: a model takes seconds for one page state, and a page
        can have dozens.
        """
        try:
            return await self._check_motion(page, after_click=True)
        except Exception as exc:
            check_log.not_run(
                "visual",
                scope="page_state",
                part="motion",
                reason=check_log.failure("The motion check", exc, protected=True),
            )
            return []

    async def _check_motion(
        self, page: Page, playing: Playing = None, *, after_click: bool = False
    ) -> list[VisualFinding]:
        """SC 1.4.2 / 2.2.2, measured media that started by itself and marquee leads."""
        findings: list[VisualFinding] = []
        seen: set[str] = set()
        for item in await moving_content(page, playing):
            selector = str(item.get("selector") or "").strip()
            if not selector or selector in seen:
                continue
            seen.add(selector)
            detail = str(item.get("detail") or "auto-moving content with no pause control")
            kind = str(item.get("kind") or "motion_review")
            control = item.get("control") or {}
            if control.get("answer") == "clear":
                continue
            # Two things only a person can tell: whether a control it has works, and
            # whether it starts when no check has touched the page.
            may_stop = control.get("answer") == "unclear"
            may_start = item.get("by_itself") is False
            unclear = may_stop or may_start
            if kind == "audio":
                rule_id = RULE_AUTOPLAY_AUDIO_UNCLEAR if unclear else RULE_AUTOPLAY_AUDIO_NO_CONTROL
                criterion_sc = "1.4.2"
                help_text = (
                    "Do not start audible audio automatically, or provide a visible way to "
                    "pause or stop it or control its volume independently of system volume."
                )
                criterion_note = (
                    "Audio that plays automatically for more than 3 seconds needs an "
                    "independent pause, stop, or volume control."
                )
            else:
                rule_id = RULE_MOTION_UNCLEAR if unclear else RULE_MOTION_NO_PAUSE
                criterion_sc = "2.2.2"
                help_text = (
                    "Add a visible pause, stop, or hide control, or avoid automatic motion. "
                    "For video, native controls are acceptable when they expose that control."
                )
                criterion_note = (
                    "Moving content that lasts more than 5 seconds and appears alongside "
                    "other content needs a way to pause, stop, or hide it."
                )
            if unclear:
                criterion_note = what_was_found(kind, control) if may_stop else "Axcess found none."
            if may_start:
                doubt = _AFTER_CLICK if after_click else _MAY_START
                criterion_note = f"{doubt.format(thing=thing_of(kind))} {criterion_note}"
            findings.append(
                VisualFinding(
                    rule_id=rule_id,
                    target_selector=selector,
                    failure_summary=f"{detail}. {criterion_note}",
                    html_snippet=str(item.get("html") or ""),
                    help=help_text,
                    criterion_sc=criterion_sc,
                    wcag_level="A",
                )
            )
        return findings

    async def _check_meaningful_sequence(self, page: Page) -> list[VisualFinding] | None:
        """SC 1.3.2, visual reading order vs DOM order (VLM). None when nothing
        was compared: there is no model, it gave no answer on this page, or the
        page has no text in the elements read here."""
        if self.provider is None:
            return None
        blocks: Any = await page.evaluate(_DOM_ORDER_JS, self.max_blocks)
        if not blocks:
            return None
        screenshot = await page.screenshot(**PICTURE_OPTIONS)

        numbered = "\n".join(f"{i}. {b}" for i, b in enumerate(blocks))
        prompt = _PROMPT.format(blocks=numbered)
        try:
            raw = await self.provider.describe_json(screenshot, prompt)
        except OllamaError as exc:
            log.warning("visual.vlm_failed", error=str(exc))
            return None
        if not isinstance(raw.get("mismatch"), bool):
            log.warning("visual.vlm_failed", error="the model did not answer the question")
            return None

        if not raw["mismatch"]:
            return []

        reason = raw.get("reason")
        reason = reason.strip()[:500] if isinstance(reason, str) else ""
        confidence = raw.get("confidence")
        confidence = confidence.strip().lower() if isinstance(confidence, str) else "medium"
        impact = {"high": "serious", "medium": "moderate", "low": "minor"}.get(
            confidence, "moderate"
        )
        return [
            VisualFinding(
                rule_id=RULE_MEANINGFUL_SEQUENCE,
                target_selector="body",
                failure_summary=(
                    reason
                    or "The visual reading order doesn't match the DOM order, so screen-reader "
                    "users get a different sequence than sighted users."
                ),
                html_snippet="",
                help=(
                    "Make the DOM/source order match the intended reading order; use CSS for "
                    "visual placement rather than reordering content out of its logical sequence "
                    "(avoid flex/grid `order` that diverges from meaning)."
                ),
                impact=impact,
            )
        ]
