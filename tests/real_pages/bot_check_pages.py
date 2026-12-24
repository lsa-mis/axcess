"""Bot-check detection's labelled real pages (AGENTS.md, "real pages first").

One entry per page: what it showed Axcess, to a plain request and in a
hidden browser, when it was labelled. ``plain`` and ``browser`` are the
service whose bot check the page was (``render_detect.BotCheckService``),
or None for the real page. ``browser`` is the first answer in the browser,
before any wait: a check that then cleared by itself is still a check.

Basis: every verdict was seen. The developer's agent looked at the hidden
browser's screenshot of each page, and at the plain answer's title and
headers, on 2026-12-19 (visits approved by the developer that day). One
visit each, from one internet address: whether a site shows its check
depends on the visitor, so a later run may meet the real page where this
set says check. The runner reports that as "not shown this time", to look
at, not as a miss.

How small and how independent: 10 pages, 7 of them bot checks from 3
services (Cloudflare 4, DataDome 2, AWS WAF 1). dribbble.com is the one
page the detector got wrong, and the fix (``bot_check_from_headers``) was
made on it, so it is not independent. w3.org was chosen as a normal page
and turned out to be behind Cloudflare's check.
"""

from __future__ import annotations

from dataclasses import dataclass

from audit.crawler.render_detect import BotCheckService


@dataclass(frozen=True)
class RealPage:
    url: str
    plain: BotCheckService | None
    browser: BotCheckService | None
    note: str


PAGES: tuple[RealPage, ...] = (
    RealPage(
        "https://nowsecure.nl/",
        None,
        None,
        "Made to show Cloudflare's check; served its real page (HTTP 200) both times.",
    ),
    RealPage(
        "https://www.npmjs.com/",
        "cloudflare",
        None,
        "Plain: 403 'Just a moment...', cf-mitigated: challenge. Browser: the real page at once.",
    ),
    RealPage(
        "https://www.producthunt.com/",
        "cloudflare",
        "cloudflare",
        "Both: 403 'Just a moment...'; screenshot 'Performing security verification' with "
        "'Verify you are human', still there after 15 seconds.",
    ),
    RealPage(
        "https://stackoverflow.com/questions",
        "cloudflare",
        "cloudflare",
        "Both: 403 'Just a moment...'. In the browser it cleared by itself after 12 seconds; "
        "screenshot 'Newest Questions' (HTTP 200).",
    ),
    RealPage(
        "https://www.tripadvisor.com/",
        "datadome",
        "datadome",
        "Both: 403 with a script from captcha-delivery.com; screenshot 'Verification "
        "Required', 'Slide right to secure your access'.",
    ),
    RealPage(
        "https://www.leboncoin.fr/",
        "datadome",
        "datadome",
        "Both: 403 with a script from captcha-delivery.com.",
    ),
    RealPage(
        "https://dribbble.com/tags/accessibility",
        "aws_waf",
        "aws_waf",
        "Both: HTTP 202, an empty page, x-amzn-waf-action: challenge. In the browser it "
        "cleared by itself; screenshot the 'Accessibility' tag page. Missed before "
        "bot_check_from_headers.",
    ),
    RealPage(
        "https://www.w3.org/WAI/",
        "cloudflare",
        "cloudflare",
        "Both: 403 'Just a moment...'; screenshot 'Performing security verification', still "
        "there after 15 seconds.",
    ),
    RealPage(
        "https://en.wikipedia.org/wiki/Web_accessibility",
        None,
        None,
        "The real article both times.",
    ),
    RealPage("https://webaim.org/", None, None, "The real home page both times."),
)
