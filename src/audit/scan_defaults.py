"""What a scan does when nothing is chosen: the one place its defaults live.

A module of its own: the ``axcess`` command reads it for its help text and must
start fast, so what it imports from the package is small too.

A browser check's own defaults, with the reasons, are in its ``check.json``
(``audit.check_settings``) and are added here.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from importlib import resources
from typing import Any

from audit import browser_checks

_FILE: Mapping[str, Any] = json.loads(
    resources.files("audit").joinpath("rules", "scan_defaults.json").read_text(encoding="utf-8")
)

#: What a public scan does when nothing is chosen: in the app's New scan, with
#: ``axcess scan start`` and through the API. One file,
#: which the form imports too (``PUBLIC_DEFAULTS`` in ``scanPolicy.ts``). Until
#: 2026-12-07 the form and the server each had their own and four checks
#: differed; the developer chose the form's. Why each one is as it is:
#:
#: * ``max_pages`` 2,500 (2026-12-03, the developer's decision): keeps a
#:   scan's saved data from growing too big. It was 10,000 from 2026-11-16 and
#:   5,000 from 2026-11-14. A scan that reaches the limit says so in its
#:   report, with the pages it found, so the limit is never hidden.
#: * ``skip_vlm`` and ``skip_semantic`` on, so the AI image check and the AI
#:   review are off. Reading text in images (OCR) stays on. Repeated model
#:   calls give leads for a person to review, which a report does not need, and
#:   can take most of a scan's time.
#: * ``let_buttons_send`` is never a default: with it, a button Click-Through
#:   presses really acts on the site (2026-12-22).
#: * ``skip_documents`` off (2026-11-14, the developer's request): it lists the
#:   files the pages link to and checks each PDF, downloading it once and
#:   keeping the result, not the file.
#: * ``google_sign_in`` off (2026-11-26, the developer's request): it opens a
#:   Google window before the scan.
#: * ``max_documents`` 200 and ``all_documents`` off (2026-12-18, the
#:   developer's request to make the limit a choice): the document check
#:   downloads at most 200 files, as it always had. Every file found is still
#:   listed in the report.
#: * ``wcag_version`` 2.1: the current U-M standard.
#: * ``user_agent_choice`` Chrome's name (2026-11-16;
#:   ``audit.crawler.user_agent``).
SCAN_DEFAULTS: Mapping[str, Any] = {**_FILE["public"], **browser_checks.defaults()}

#: What a sign-in scan does when nothing is chosen: a public scan's defaults,
#: and only what differs (``sign_in`` in the file; ``LOGIN_DEFAULTS`` in
#: ``scanPolicy.ts`` reads it too). Why each one differs:
#:
#: * ``rps`` 1, half a public scan's. The reason was not written down.
#: * ``workers`` 4: one signed-in tab per worker. A tab the site signs out
#:   sends the scan back to one tab (``audit.crawler.tab_pool``), so more tabs
#:   cost speed at worst, not pages.
#: * ``ignore_robots`` on: a signed-in session is the only way to reach these
#:   pages. robots.txt is written for anonymous crawlers, and the authorization
#:   box is the consent that replaces it.
#: * ``skip_ocr`` on: images behind a sign-in are read only after the person
#:   agrees to where they are stored.
#:
#: The page limit is the public one, 2,500 (2026-12-03, the developer's
#: decision); the most a sign-in scan takes stays 10,000.
SIGN_IN_DEFAULTS: Mapping[str, Any] = {
    **SCAN_DEFAULTS,
    **_FILE["sign_in"],
    **browser_checks.defaults(signed_in=True),
}
