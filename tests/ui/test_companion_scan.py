"""The companion and the service, talking to each other in a hosted sign-in scan.

``test_protected_routes.py`` writes the companion's requests itself. Here the
companion writes them. Until 2026-12-24 no test did that, so none noticed that
each side refused something that the other sends.

Stand-ins: the TLS proxy and DNS. No browser starts.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from audit.config import Settings
from audit.protected import companion

from .conftest import through
from .test_protected_routes import (
    _agent_mtls_headers,
    _create_enrollment,
    _create_protected_draft,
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


async def test_the_companion_takes_the_work_that_the_service_gives(
    protected_client: Hosted,  # noqa: F811
) -> None:
    """Without it no hosted scan starts."""
    async with _paired(protected_client) as (client, scan_id):
        work = await client.get_work()
    assert work.scan_id == scan_id
