"""The companion and the service, talking to each other in a hosted sign-in scan.

``test_protected_routes.py`` writes the companion's requests itself. Here the
companion writes them. Until 2026-12-24 no test did that, so none noticed that
each side refused something that the other sends.

Stand-ins: the TLS proxy, the sign-in window, the page loader and DNS. No
browser starts.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from typer.testing import CliRunner

from audit import cli, labels
from audit.analyzer.responsive.base import RULE_REFLOW, ResponsiveFinding
from audit.config import Settings
from audit.crawler.fetcher import FetchResult
from audit.crawler.js_fetcher import DownloadStartedError, RenderedPageTooLargeError
from audit.crawler.stuck_page import PageGivenUpError
from audit.protected import companion
from audit.protected.local_ai import ProtectedImageAssessment
from audit.protected.models import COMPANION_VERSION, CompanionEvent, ProtectedPageIndex
from audit.web import protected_api

from .conftest import through
from .test_protected_routes import (
    _agent_mtls_headers,
    _create_enrollment,
    _create_protected_draft,
    _identity_headers,
    protected_client,  # noqa: F401 - the fixture
)

pytestmark = pytest.mark.ui

Hosted = tuple[TestClient, Settings, Path, int]


@contextlib.asynccontextmanager
async def _paired(
    hosted: Hosted, **draft: object
) -> AsyncIterator[tuple[companion.ProtectedCompanionClient, int]]:
    """A companion that an auditor has paired with a new report."""
    browser, settings, _, _ = hosted
    scan_id = _create_protected_draft(browser, settings, **draft)
    enrollment = _create_enrollment(browser, settings, scan_id)
    service = through(browser)

    def tls_proxy(request: httpx.Request) -> httpx.Response:
        """Signs what it passes on, as the real one does for a known certificate."""
        request.headers.update(
            _agent_mtls_headers(
                settings,
                method=request.method,
                path=request.url.path,
                fingerprint="a" * 64,
                body=json.loads(request.content) if request.content else None,
            )
        )
        return service.handle_request(request)

    client = companion.ProtectedCompanionClient(
        server=settings.protected_public_origin,
        enrollment_id=str(enrollment["enrollment_id"]),
        tls=None,
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(tls_proxy), base_url=settings.protected_public_origin
    ) as client._client:
        await client.claim(str(enrollment["pairing_code"]))
        yield client, scan_id


def _noted(hosted: Hosted, scan_id: int) -> list[tuple[str, str | None]]:
    """What the companion sent, from the report's record, each with its reason."""
    with contextlib.closing(sqlite3.connect(hosted[2])) as conn:
        record = conn.execute(
            "SELECT event_type, json_extract(details_json, '$.reason') "
            "FROM protected_audit_events WHERE scan_id = ? ORDER BY id",
            (scan_id,),
        ).fetchall()
    # The service adds notes of its own, such as each heartbeat.
    names = {event.event_type for event in CompanionEvent}
    return [row for row in record if row[0] in names]


async def _scan(
    hosted: Hosted,
    monkeypatch: pytest.MonkeyPatch,
    found: tuple[ResponsiveFinding, ...] = (),
    page_loader: Callable[[str], Awaitable[FetchResult]] | None = None,
    **draft: object,
) -> tuple[companion.CompanionCrawlStats, int]:
    """A whole scan of seven pages. Only the first and the last can be checked.

    "last-2" is a second address of "last", and so on. Every page also links to
    three pages and a document that no scan opens, and the last one to a document
    of its own. ``found`` is what the zoom and layout check finds on each of the
    two pages that can be checked.
    """
    pages = b"too-large stuck missing missing-2 file file-2 download download-2 last-2 last".split()
    never_opened = b"logout delete remove handbook.docx handbook.docx#page=2".split()
    links = b"".join(b'<a href="%b">Go</a>' % link for link in [*never_opened, *pages])

    async def fetch(url: str) -> FetchResult:
        url = url.removesuffix("-2")
        page = url.rpartition("/")[2]
        if page and page.encode() not in pages:
            pytest.fail(f"The scan opened {url}")
        if page == "too-large":
            raise RenderedPageTooLargeError
        if page == "stuck":
            raise PageGivenUpError
        if page == "download":
            raise DownloadStartedError("", file_url=url)
        status = 404 if page == "missing" else 200
        kind = "application/pdf" if page == "file" else "text/html"
        body = links + b'<a href="form.pdf">Go</a>' if page == "last" else links
        return FetchResult(url, status, kind, body, None, responsive_findings=found)

    signed_in = MagicMock(spec=companion.ManualAuthenticationSession)
    signed_in.enter_scan_mode.return_value = "https://app.example.test/secure/"
    signed_in.create_shared_js_fetcher.return_value.fetch = page_loader or fetch
    signed_in.context.new_page = AsyncMock()  # Every picture is read in a tab of its own.
    picture = {"kind": "ok", "status": 200, "contentType": "image/png", "bodyBase64": "AAAA"}
    signed_in.context.new_page.return_value.evaluate.return_value = picture
    monkeypatch.setattr(companion, "ManualAuthenticationSession", lambda **_: signed_in)
    # The fixture has given the service a policy that asks no DNS server.
    monkeypatch.setattr(companion, "ProtectedEgressPolicy", protected_api.ProtectedEgressPolicy)

    async with _paired(hosted, **{"scan_engine": "axe", "rps": 10, **draft}) as (client, scan_id):
        stats = await companion.ProtectedCompanionRunner(client).run(wait_for_auditor=AsyncMock())
    return stats, scan_id


def _ask(hosted: Hosted, method: str, path: str) -> httpx.Response:
    """What the auditor's own browser gets."""
    browser, settings, _, _ = hosted
    return browser.request(
        method, path, headers=_identity_headers(settings, method=method, path=path)
    )


@pytest.fixture
def no_ai_service(
    protected_client: Hosted,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> dict[str, object]:
    """A scan that may use AI, without any there: what the auditor chose for it.

    The desktop app's own AI service answers at a socket. Here there is none.
    """
    _, settings, _, _ = protected_client
    monkeypatch.setattr(settings, "model_backend", "llama_cpp")
    monkeypatch.setattr(settings, "llama_cpp_socket", tmp_path / "gone.sock")
    return {"allow_local_ai": True, "local_ai_acknowledged": True}


async def test_the_companion_takes_the_work_that_the_service_gives(
    protected_client: Hosted,  # noqa: F811
) -> None:
    """Without it no hosted scan starts."""
    async with _paired(protected_client) as (client, scan_id):
        work = await client.get_work()
    assert work.scan_id == scan_id


async def test_a_companion_of_another_version_takes_no_work(
    protected_client: Hosted,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An older one would open delete links as the person who signed in."""
    async with _paired(protected_client) as (client, _):
        with pytest.raises(companion.CompanionError, match="same version of Axcess"):
            # One from before 2026-12-24 sends no number.
            await client._request("GET", f"/api/agents/{client._enrollment_id}/work")
        with monkeypatch.context() as other:
            other.setattr(companion, "COMPANION_VERSION", COMPANION_VERSION - 1)
            with pytest.raises(companion.CompanionError, match="same version of Axcess"):
                await client.get_work()
        # Neither may hold the scan, or the right one has to wait for 90 seconds.
        await client.get_work()


@pytest.mark.parametrize("event", CompanionEvent)
async def test_the_service_takes_every_event_that_the_companion_can_send(
    protected_client: Hosted,  # noqa: F811
    event: CompanionEvent,
) -> None:
    page = ProtectedPageIndex(page_key="a" * 64, status_code=200)
    async with _paired(protected_client) as (client, scan_id):
        lease = (await client.get_work()).run_lease_id
        if event not in (CompanionEvent.SIGN_IN_STARTED, CompanionEvent.CRAWL_STARTED):
            await client.event(CompanionEvent.CRAWL_STARTED, run_lease_id=lease)
        await client.event(  # It raises what the service refuses.
            event,
            page_index=page if event is CompanionEvent.PAGE_INDEXED else None,
            run_lease_id=lease,
        )
    assert _noted(protected_client, scan_id)[-1] == (event.event_type, event.details.get("reason"))


@pytest.mark.parametrize(
    "sent",
    [
        {"event_type": "app.example.edu.students.jane-doe"},
        {"event_type": "companion.alfa_unavailable", "details": {"page": "/students/jane-doe"}},
        {
            "event_type": "companion.page_skipped",
            "details": {"reason": "rendered_content_too_large", "page": "/students/jane-doe"},
        },
        {"event_type": "companion.page_skipped"},
        {"event_type": "companion.completed"},
        {"event_type": "companion.completed", "status": "failed"},
        {"event_type": "companion.page_indexed"},
        {
            "event_type": "companion.completed",
            "status": "completed",
            "page_index": {"page_key": "a" * 64, "status_code": 200},
        },
    ],
)
def test_the_service_refuses_every_other_event(sent: dict[str, object]) -> None:
    """Above all the companion's own words: an event is stored as plain text."""
    with pytest.raises(ValidationError, match=r"only the events in the list|go together"):
        protected_api.AgentEventRequest(run_lease_id="a" * 24, **sent)


async def test_a_scan_goes_on_past_pages_that_it_cannot_keep(
    protected_client: Hosted,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nor does it stop at what it does not open, or at a download. Until
    2026-12-24 a download counted as a sign-in that had ended."""
    # One click deep: what the last page links to still counts.
    stats, scan_id = await _scan(protected_client, monkeypatch, max_depth=1)

    left_out = stats.left_out
    assert (stats.pages_indexed, sum(left_out.pages.values()), left_out.documents) == (2, 8, 2)
    assert _noted(protected_client, scan_id) == [
        ("companion.manual_authentication_started", None),
        ("companion.authenticated_crawl_started", None),
        ("companion.page_indexed", None),
        # Each once, though every page links to them.
        ("companion.page_skipped", "blocklist"),
        ("companion.page_skipped", "blocklist"),
        ("companion.page_skipped", "blocklist"),
        ("companion.document_skipped", None),
        ("companion.page_skipped", "rendered_content_too_large"),
        ("companion.page_skipped", "page_stopped_answering"),
        ("companion.page_skipped", "error_status"),
        ("companion.page_skipped", "not_html"),
        ("companion.page_skipped", "not_html"),
        ("companion.page_indexed", None),
        ("companion.document_skipped", None),
        ("companion.completed", None),
    ]


async def test_a_scan_that_is_sent_to_the_sign_in_page_asks_for_a_sign_in(
    protected_client: Hosted,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It ended as failed when the address of that page had a secret in it."""

    async def load(url: str) -> FetchResult:
        sign_in = "https://app.example.test/secure/account?SAMLRequest=secret"
        return FetchResult(sign_in, 200, "text/html", b"<input type=password>", None)

    with pytest.raises(companion.AuthenticationRequiredError):
        await _scan(protected_client, monkeypatch, page_loader=load)


async def test_a_scan_that_is_sent_to_another_website_checks_nothing_there(
    protected_client: Hosted,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The checks pressed keys there first, and only then the scan ended."""
    elsewhere = "https://elsewhere.example.test/?state=MI"

    async def load(_url: str) -> FetchResult:
        return FetchResult(elsewhere, 200, "text/html", b"", None)

    with pytest.raises(companion.UnsafeProtectedNavigationError):
        await _scan(protected_client, monkeypatch, page_loader=load)

    # What the page loader asks before the first check.
    page_loader = companion.ManualAuthenticationSession().create_shared_js_fetcher
    may_check = page_loader.call_args.kwargs["may_check"]
    assert not may_check(elsewhere)
    assert may_check("https://app.example.test/secure/?state=MI")


async def test_a_scan_goes_on_when_a_page_changes_its_own_address(
    protected_client: Hosted,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pages with tabs or filters do. It ended the scan as failed, because a sign-in
    can leave a secret there."""
    site = "https://app.example.test/secure/"
    ends_on = {
        "tabs": "tabs#overview",
        "old": "new",
        "signed-in": "welcome#access_token=secret",
        "filters": "filters?state=MI",
        "routes": "routes#/courses?state=MI",
        "michigan": "courses?state=MI",
        "ohio": "courses?state=OH",
    }
    links = b'<a href="help#contact">1</a> <a href="tabs">2</a> <a href="old">3</a>'
    links += b'<a href="signed-in">4</a> <a href="#top">5</a> <a href="tabs#details">6</a>'
    links += b'<a href="filters">7</a> <a href="routes">8</a> <a href="courses?state=OH">9</a>'
    links += b'<a href="michigan">10</a> <a href="ohio">11</a> <img src="logo.png">'
    links += b'<a href="help?view=all;ticket=1">12</a> <a href="help?next=/go?token=1">13</a>'
    opened: list[str] = []

    async def load(url: str) -> FetchResult:
        page = url.removeprefix(site)
        opened.append(page)
        more = b'<a href="courses">All</a>' if page == "ohio" else b""
        return FetchResult(site + ends_on.get(page, page), 200, "text/html", links + more, None)

    stats, scan_id = await _scan(protected_client, monkeypatch, page_loader=load)

    # Each page once: "#top" on "new" does not open it again after the redirect.
    # The link to "courses?state=OH" stays closed: a secret could be in its address. So
    # do the last two, with one inside a value.
    assert opened[:7] == ["", "help", "tabs", "old", "signed-in", "filters", "routes"]
    # Michigan, Ohio and all courses are three pages. They counted as one.
    assert opened[7:] == ["michigan", "ohio", "courses"]
    assert stats.pages_indexed == stats.images_checked == len(opened)
    assert _noted(protected_client, scan_id)[-1] == ("companion.completed", None)


async def test_the_page_that_the_auditor_chose_does_not_count_as_left_out(
    protected_client: Hosted,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scan opens the address that they typed, also one that it would leave out
    as a link. "Back to top" on that page is such a link, to the page itself."""

    async def load(url: str) -> FetchResult:
        return FetchResult(url, 200, "text/html", b'<a href="#top">Back to top</a>', None)

    seed = "https://app.example.test/secure/items/7/remove"
    stats, _ = await _scan(protected_client, monkeypatch, page_loader=load, seed_url=seed)

    assert (stats.pages_indexed, stats.left_out.pages["blocklist"]) == (1, 0)


async def test_a_scan_goes_on_without_its_ai_service(
    protected_client: Hosted,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    no_ai_service: dict[str, object],
) -> None:
    stats, scan_id = await _scan(protected_client, monkeypatch, **no_ai_service)

    assert stats.pages_indexed == 2
    noted = _noted(protected_client, scan_id)
    assert ("companion.local_ai_disabled", "socket_unavailable") in noted
    assert noted[-1] == ("companion.completed", None)


@pytest.mark.parametrize(
    ("answers", "pages"),
    [
        ([None, None], 2),
        ([ProtectedImageAssessment(contains_meaningful_text=False), None], 1),
        ([ProtectedImageAssessment(contains_meaningful_text=False)] * 2, 0),
    ],
)
async def test_a_page_counts_when_the_ai_service_gives_no_usable_answer(
    protected_client: Hosted,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    answers: list[ProtectedImageAssessment | None],
    pages: int,
) -> None:
    """Until 2026-12-24 a service that was not running went without a word."""
    crawler = companion._ProtectedBrowserCrawler
    image = SimpleNamespace(url="https://app.example.test/secure/sign.png", position=0)
    monkeypatch.setattr(companion, "extract_image_refs", lambda *_: [image])
    fetch = AsyncMock(side_effect=lambda *_, **__: bytearray(b"image"))
    monkeypatch.setattr(crawler, "_fetch_image_in_memory", fetch)
    asked = AsyncMock(side_effect=answers)
    monkeypatch.setattr(companion.ProtectedLocalOllama, "assess_image", asked)
    ai = {"allow_local_ai": True, "local_ai_acknowledged": True}
    stats, scan_id = await _scan(protected_client, monkeypatch, **ai)

    assert asked.await_count == stats.images_checked == 2
    report = _ask(protected_client, "GET", f"/api/protected-scans/{scan_id}").json()
    assert report["left_out"]["pages_ai_unanswered"] == pages
    assert stats.left_out.pages_ai_unanswered == pages


async def test_the_report_its_download_and_the_last_message_say_what_was_left_out(
    protected_client: Hosted,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    no_ai_service: dict[str, object],
) -> None:
    """Until 2026-12-24 none of them did. The report's page: test_hosted_report_page.py."""
    # Alfa is on, but it is given no page, as when a page is XHTML.
    monkeypatch.setattr(companion._ProtectedBrowserCrawler, "_build_alfa", AsyncMock())
    stats, scan_id = await _scan(protected_client, monkeypatch, scan_engine="both", **no_ai_service)
    left_out = [
        "8 pages could not be checked: 1 too large, 1 crashed or stopped answering, "
        "1 answered with an error, 2 opened a file instead of a web page, "
        "3 behind a link that a scan never follows, such as Sign out.",
        "2 documents could not be checked: "
        "this scan checks web pages, not files such as PDF or Word.",
        "Rule check (Alfa) could not run on 2 pages.",
        "Image text check had no AI help on 2 pages: "
        "the helper app found no private AI service on its computer.",
    ]

    report = _ask(protected_client, "GET", f"/api/protected-scans/{scan_id}").json()
    assert labels.left_out_lines(**report["left_out"]) == left_out
    download = _ask(protected_client, "POST", f"/api/protected-scans/{scan_id}/exports/redacted")
    items = "".join(f"- {line}\n" for line in left_out)
    assert f"### What this scan could not check\n\n{items}\n## " in download.text

    # The command that the auditor runs, after this same scan.
    scanned = MagicMock()
    scanned.return_value.run = AsyncMock(return_value=stats)
    monkeypatch.setattr(cli, "ProtectedCompanionRunner", scanned)
    monkeypatch.setattr(cli, "ProtectedCompanionClient", MagicMock())
    monkeypatch.setattr(cli, "_companion_tls", MagicMock())
    command = ["protected-companion", "run", "--server", "x", "--enrollment-id", "x"]
    command += ["--certificate", __file__, "--private-key", __file__]
    # In a thread: the command starts an event loop of its own.
    said = await asyncio.to_thread(CliRunner().invoke, cli.app, command)
    assert " ".join(said.output.split()).endswith(" ".join(left_out)), said.output


async def test_a_problem_with_1_4_10_reaches_the_report_and_its_export(
    protected_client: Hosted,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The number of this criterion ends in two digits."""
    too_wide = ResponsiveFinding(
        rule_id=RULE_REFLOW,
        criterion_sc="1.4.10",
        impact="serious",
        target_selector="main",
        failure_summary="",
        html_snippet="",
        help="",
    )
    _, scan_id = await _scan(protected_client, monkeypatch, found=(too_wide,))

    report = f"/api/protected-scans/{scan_id}"
    groups = _ask(protected_client, "GET", f"{report}/issue-index").json()["groups"]
    assert [(group["wcag_sc"], group["page_count"]) for group in groups] == [("1.4.10", 2)]
    export = _ask(protected_client, "POST", f"{report}/exports/redacted").text
    assert f"| `{RULE_REFLOW}` | 1.4.10 | AA |" in export
    assert "| 1.4.10 | Reflow | AA | Not started |" in export, "the auditor's own answers"
