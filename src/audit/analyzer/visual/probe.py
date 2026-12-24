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
from audit.analyzer.element_path import ELEMENT_PATH_JS
from audit.analyzer.ollama_base import OllamaError
from audit.analyzer.visual.base import (
    RULE_AUTOPLAY_AUDIO_NO_CONTROL,
    RULE_AUTOPLAY_AUDIO_UNCLEAR,
    RULE_MEANINGFUL_SEQUENCE,
    RULE_MOTION_NO_PAUSE,
    RULE_MOTION_UNCLEAR,
    VisualFinding,
)
from audit.analyzer.visual.pause_control import PAUSE_CONTROL_JS, what_was_found
from audit.logging import get_logger

if TYPE_CHECKING:
    from playwright.async_api import Page

    from audit.analyzer.vlm.vision import OllamaVisionProvider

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
  const stopped = (media) => {
    const rect = media.getBoundingClientRect();
    return media.paused && !media.ended && media.readyState >= 2 && rect.width > 2 &&
      rect.bottom > 0 && rect.top < innerHeight;
  };
  for (let i = 0; i < 20 && byItself.some(stopped); i++) {
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  const start = new Map(everyMedia.map((media) => [media, Number(media.currentTime || 0)]));
  await new Promise((resolve) => setTimeout(resolve, 350));
  // A clip that repeats may have gone back to its start in between.
  const advanced = (media) => {
    const by = Number(media.currentTime || 0) - start.get(media);
    return by < 0 && media.loop && Number.isFinite(media.duration) ? by + media.duration : by;
  };
  const active = (media) => !media.paused && !media.ended && media.readyState >= 2 &&
    advanced(media) > 0.05;
  const visible = (media) => {
    const rect = media.getBoundingClientRect();
    const style = getComputedStyle(media);
    return rect.width > 2 && rect.height > 2 && style.display !== 'none' &&
      style.visibility !== 'hidden' && Number(style.opacity || 1) > 0;
  };
  const moving = everyMedia.filter((m) => m.tagName === 'VIDEO' && active(m) && visible(m));
  const candidates = everyMedia.filter((media) => {
    if (!media.hasAttribute('autoplay') || media.controls || !active(media)) return false;
    const isAudio = media.tagName === 'AUDIO';
    const duration = Number(media.duration);
    if (Number.isFinite(duration) && duration <= (isAudio ? 3 : 5)) return false;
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
        `${Number.isFinite(duration) ? duration.toFixed(2) + ' seconds' : 'continuous'}`,
      control: pauseControl(media, moving.filter((m) => m !== media), everyMedia, controls),
    };
  });
  for (const m of document.querySelectorAll('marquee')) {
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
_MOTION_JS = (
    "async () => {"
    + ELEMENT_PATH_JS
    + PAUSE_CONTROL_JS
    + _LOOK_JS
    + r"""
  const everyMedia = [...document.querySelectorAll('video, audio')];
  const byItself = everyMedia.filter((media) => media.hasAttribute('autoplay'));
  const scrolled = [...new Set(byItself.flatMap(above))].filter((box) => box.scrollTop > 0)
    .map((box) => [box, box.scrollTop]);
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


async def moving_content(page: Page) -> list[dict[str, Any]]:
    """What plays or moves by itself on the page now, each with its way to stop.

    Media with a clear way to stop it are in the list too, so that the labelled
    set of real pages (``tests/real_pages``) can see what was judged and why.
    """
    raw: Any = await page.evaluate(_MOTION_JS)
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

    async def run(self, page: Page) -> VisualResult:
        """Run both checks. Never raises, each is isolated."""
        # None: that part gave no answer.
        motion: list[VisualFinding] | None = None
        reading_order: list[VisualFinding] | None = None
        try:
            motion = await self._check_motion(page)
        except Exception as exc:
            check_log.not_run(
                "visual",
                scope="page",
                part="motion",
                url=check_log.url_of(page),
                reason=check_log.failure("The motion check", exc),
            )
        try:
            reading_order = await self._check_meaningful_sequence(page)
        except Exception as exc:
            check_log.not_run(
                "visual",
                scope="page",
                part="reading_order",
                url=check_log.url_of(page),
                reason=check_log.failure("The visual reading order check", exc),
            )
        return VisualResult(
            findings=[*(motion or ()), *(reading_order or ())],
            motion_checked=motion is not None,
            reading_order_checked=reading_order is not None,
        )

    async def _check_motion(self, page: Page) -> list[VisualFinding]:
        """SC 1.4.2 / 2.2.2, measured autoplay media and marquee leads."""
        findings: list[VisualFinding] = []
        seen: set[str] = set()
        for item in await moving_content(page):
            selector = str(item.get("selector") or "").strip()
            if not selector or selector in seen:
                continue
            seen.add(selector)
            detail = str(item.get("detail") or "auto-moving content with no pause control")
            kind = str(item.get("kind") or "motion_review")
            control = item.get("control") or {}
            if control.get("answer") == "clear":
                continue
            unclear = control.get("answer") == "unclear"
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
                criterion_note = what_was_found(kind, control)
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
        screenshot = await page.screenshot()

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
