"""The companion and the service, talking to each other in a hosted sign-in scan.

``test_protected_routes.py`` writes the companion's requests itself. Here the
companion writes them. Until 2026-12-24 no test did that, so none noticed that
each side refused something that the other sends.

Stand-ins: the TLS proxy, the sign-in window, the page loader and DNS. No
browser starts.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from audit.analyzer.responsive.base import RULE_REFLOW, ResponsiveFinding
from audit.config import Settings
from audit.crawler.fetcher import FetchResult
from audit.crawler.js_fetcher import RenderedPageTooLargeError
from audit.crawler.stuck_page import PageGivenUpError
from audit.protected import companion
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
    """A whole scan of four pages: one is too large, and one stops answering.

    ``found`` is what the zoom and layout check finds on each of the other two.
    """

    async def fetch(url: str) -> FetchResult:
        if url.endswith("too-large"):
            raise RenderedPageTooLargeError
        if url.endswith("stuck"):
            raise PageGivenUpError
        links = b'<a href="too-large">1</a> <a href="stuck">2</a> <a href="last">3</a>'
        return FetchResult(url, 200, "text/html", links, None, responsive_findings=found)

    signed_in = MagicMock(spec=companion.ManualAuthenticationSession)
    signed_in.enter_scan_mode.return_value = "https://app.example.test/secure/"
    signed_in.create_shared_js_fetcher.return_value.fetch = page_loader or fetch
    monkeypatch.setattr(companion, "ManualAuthenticationSession", lambda **_: signed_in)
    # The fixture has given the service a policy that asks no DNS server.
    monkeypatch.setattr(companion, "ProtectedEgressPolicy", protected_api.ProtectedEgressPolicy)

    async with _paired(hosted, scan_engine="axe", rps=10, **draft) as (client, scan_id):
        stats = await companion.ProtectedCompanionRunner(client).run(wait_for_auditor=AsyncMock())
    return stats, scan_id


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
    monkeypatch.setattr(protected_api, "COMPANION_VERSION", COMPANION_VERSION + 1)
    async with _paired(protected_client) as (client, _):
        with pytest.raises(companion.CompanionError, match="same version of Axcess"):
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
    stats, scan_id = await _scan(protected_client, monkeypatch)

    assert (stats.pages_indexed, stats.pages_failed) == (2, 2)
    assert _noted(protected_client, scan_id) == [
        ("companion.manual_authentication_started", None),
        ("companion.authenticated_crawl_started", None),
        ("companion.page_indexed", None),
        ("companion.page_skipped", "rendered_content_too_large"),
        ("companion.page_skipped", "page_stopped_answering"),
        ("companion.page_indexed", None),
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
    }
    links = b'<a href="help#contact">1</a> <a href="tabs">2</a> <a href="old">3</a>'
    links += b'<a href="signed-in">4</a> <a href="#top">5</a> <a href="tabs#details">6</a>'
    links += b'<a href="filters">7</a> <a href="routes">8</a> <a href="courses?state=OH">9</a>'
    opened: list[str] = []

    async def load(url: str) -> FetchResult:
        page = url.removeprefix(site)
        opened.append(page)
        return FetchResult(site + ends_on.get(page, page), 200, "text/html", links, None)

    stats, scan_id = await _scan(protected_client, monkeypatch, page_loader=load)

    # Each page once: "#top" on "new" does not open it again after the redirect.
    # The link to "courses" stays closed: a secret could be in its address.
    assert opened == ["", "help", "tabs", "old", "signed-in", "filters", "routes"]
    assert stats.pages_indexed == len(opened)
    assert _noted(protected_client, scan_id)[-1] == ("companion.completed", None)


async def test_a_scan_goes_on_without_its_ai_service(
    protected_client: Hosted,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The desktop app's own AI service answers at a socket. Here there is none."""
    _, settings, _, _ = protected_client
    monkeypatch.setattr(settings, "model_backend", "llama_cpp")
    monkeypatch.setattr(settings, "llama_cpp_socket", tmp_path / "gone.sock")

    stats, scan_id = await _scan(
        protected_client, monkeypatch, allow_local_ai=True, local_ai_acknowledged=True
    )

    assert stats.pages_indexed == 2
    noted = _noted(protected_client, scan_id)
    assert ("companion.local_ai_disabled", "socket_unavailable") in noted
    assert noted[-1] == ("companion.completed", None)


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

    browser, settings, _, _ = protected_client

    def ask(method: str, part: str) -> httpx.Response:
        path = f"/api/protected-scans/{scan_id}/{part}"
        headers = _identity_headers(settings, method=method, path=path)
        return browser.request(method, path, headers=headers)

    groups = ask("GET", "issue-index").json()["groups"]
    assert [(group["wcag_sc"], group["page_count"]) for group in groups] == [("1.4.10", 2)]
    export = ask("POST", "exports/redacted").text
    assert f"| `{RULE_REFLOW}` | 1.4.10 | AA |" in export
    assert "| 1.4.10 | Reflow | AA | Not started |" in export, "the auditor's own answers"
