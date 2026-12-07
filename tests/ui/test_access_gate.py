"""The access gate on the real app (``audit.web.access``, plan step 3).

The decision itself is unit-tested in ``tests/unit/test_access.py``; these
tests show the app built by ``create_app`` applies it to every route, as the
outermost layer, in local and hosted mode. They replace the token-gate tests
that were in ``test_routes.py``.
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from audit.web.launch import KEY_ENV
from audit.web.server import create_app

pytestmark = pytest.mark.ui

LOCAL = "http://127.0.0.1:8765"
KEY = "launch-key"
OWN_ORIGIN = {"Origin": LOCAL}


@pytest.fixture
def local_app(
    seeded_db: tuple[Path, Path, int],
    monkeypatch: pytest.MonkeyPatch,
    access_checks_on: None,
) -> FastAPI:
    monkeypatch.setenv("AUDIT_ACCESS_TOKEN", "")
    monkeypatch.setenv(KEY_ENV, KEY)
    db_path, blob_dir, _ = seeded_db
    return create_app(db_path=db_path, blob_dir=blob_dir)


@pytest.fixture
def hosted_app(
    seeded_db: tuple[Path, Path, int],
    monkeypatch: pytest.MonkeyPatch,
    access_checks_on: None,
) -> FastAPI:
    monkeypatch.setenv("AUDIT_ACCESS_TOKEN", "s3cret-token")
    db_path, blob_dir, _ = seeded_db
    return create_app(db_path=db_path, blob_dir=blob_dir)


def _local(app: FastAPI, *, key: str | None = KEY) -> TestClient:
    headers = {"X-Access-Token": key} if key else {}
    return TestClient(app, base_url=LOCAL, client=("127.0.0.1", 45000), headers=headers)


# --- Local mode ---------------------------------------------------------


def test_local_mode_answers_this_computer(local_app: FastAPI) -> None:
    client = _local(local_app)
    assert client.get("/api/scans").status_code == 200
    assert client.get("/health").status_code == 200


def test_local_mode_refuses_a_rebinding_host(local_app: FastAPI) -> None:
    """Review H1: a page at attacker.example resolved to 127.0.0.1 sends its own Host."""
    client = _local(local_app)
    response = client.get("/api/scans", headers={"Host": "attacker.example:8765"})
    assert response.status_code == 403
    assert "only requests from this computer" in response.text


def test_local_mode_refuses_another_device(local_app: FastAPI) -> None:
    lan = TestClient(local_app, base_url="http://192.168.1.20:8765", client=("192.168.1.30", 1))
    assert lan.get("/api/scans").status_code == 403
    # The SPA shell and stored images are behind the same gate.
    assert lan.get("/app/").status_code == 403
    assert lan.get("/blobs/ab/abc.png").status_code == 403
    # Uptime checks still answer.
    assert lan.get("/health").status_code == 200


def test_a_change_from_another_site_is_refused(local_app: FastAPI) -> None:
    """Review M6, on a route without a guard of its own."""
    client = _local(local_app)
    response = client.post("/api/scans/999999/cancel", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert "another website" in response.text


def test_a_change_from_the_app_reaches_the_route(local_app: FastAPI) -> None:
    client = _local(local_app)
    response = client.post("/api/scans/999999/cancel", headers=OWN_ORIGIN)
    # Past the gate: the route itself answers (no such scan).
    assert response.status_code not in {401, 403}


def test_without_the_launch_key_only_health_answers(local_app: FastAPI) -> None:
    """Review H1: another account's program on this computer has no key."""
    client = _local(local_app, key=None)
    assert client.get("/health").status_code == 200
    assert client.get("/blobs/ab/abc.png").status_code == 401
    assert client.post("/api/scans/999999/cancel").status_code == 401
    assert client.post("/api/open-links", json={}).status_code == 401
    # The app's own requests get its error form, which its screens show.
    assert "axcess open" in client.get("/api/scans").json()["error"]
    # A person gets a page with a title and a language.
    page = client.get("/app/", headers={"Accept": "text/html"})
    assert page.status_code == 401
    assert '<html lang="en">' in page.text
    assert "<title>Axcess did not open</title>" in page.text


def test_the_key_is_not_left_for_the_programs_a_scan_starts(local_app: FastAPI) -> None:
    assert KEY_ENV not in os.environ


# --- One-time links ------------------------------------------------------


def test_a_one_time_link_lets_one_browser_in(local_app: FastAPI) -> None:
    made = _local(local_app).post("/api/open-links", json={"next": "/app/scans/12?tab=pages"})
    link = made.json()["path"]
    assert KEY not in link

    browser = _local(local_app, key=None)
    opened = browser.get(link, follow_redirects=False)
    assert opened.status_code == 303
    assert opened.headers["location"] == "/app/scans/12?tab=pages"
    cookie = opened.headers["set-cookie"]
    assert cookie.startswith(f"aa_access_8765={KEY}")
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert browser.get("/api/scans").status_code == 200

    second = _local(local_app, key=None).get(link, follow_redirects=False)
    assert second.status_code == 401
    assert "set-cookie" not in second.headers


@pytest.mark.parametrize(
    "outside",
    [
        "https://evil.example/",
        "//evil.example",
        "/\\evil.example",
        "/app/\r\nX: 1",
        "/app/../api/scans",
    ],
)
def test_a_one_time_link_leads_only_into_the_app(local_app: FastAPI, outside: str) -> None:
    link = _local(local_app).post("/api/open-links", json={"next": outside}).json()["path"]
    code = parse_qs(urlsplit(link).query)["code"][0]
    # Also when the address is changed after the link was made.
    opened = _local(local_app, key=None).get(
        "/open", params={"code": code, "next": outside}, follow_redirects=False
    )
    assert opened.headers["location"] == "/app/"


# --- Hosted mode --------------------------------------------------------


def test_hosted_mode_blocks_and_admits(hosted_app: FastAPI) -> None:
    """401 without the token, 200 with it, /health always open."""
    client = TestClient(hosted_app)
    assert client.get("/api/scans").status_code == 401
    assert client.get("/health").status_code == 200

    # Header forms (API and command-line clients).
    assert (
        TestClient(hosted_app)
        .get("/api/scans", headers={"X-Access-Token": "s3cret-token"})
        .status_code
        == 200
    )
    assert (
        TestClient(hosted_app)
        .get("/api/scans", headers={"Authorization": "Bearer s3cret-token"})
        .status_code
        == 200
    )
    # A wrong or non-ASCII token is a 401, never a 500 (review).
    assert TestClient(hosted_app).get("/api/scans?token=nope").status_code == 401
    assert (
        TestClient(hosted_app)
        .get("/api/scans", headers={"X-Access-Token": "tökén".encode()})
        .status_code
        == 401
    )


def test_hosted_address_token_sets_a_session_cookie(hosted_app: FastAPI) -> None:
    """``?token=`` stays for hosted servers (review M1, left open)."""
    client = TestClient(hosted_app)
    response = client.get("/api/scans?token=s3cret-token")
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("aa_access=s3cret-token")
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert "Secure" not in cookie
    assert "Max-Age" not in cookie
    # The cookie alone is enough afterwards.
    assert client.get("/api/scans").status_code == 200


def test_hosted_cookie_is_secure_over_https(hosted_app: FastAPI) -> None:
    client = TestClient(hosted_app, base_url="https://axcess.example")
    response = client.get("/api/scans?token=s3cret-token")
    assert response.status_code == 200
    assert "Secure" in response.headers["set-cookie"]


def test_hosted_mode_still_checks_origin(hosted_app: FastAPI) -> None:
    client = TestClient(hosted_app, base_url="https://axcess.example")
    response = client.post(
        "/api/scans/999999/cancel",
        headers={"X-Access-Token": "s3cret-token", "Origin": "https://evil.example"},
    )
    assert response.status_code == 403


def test_hosted_mode_leaves_protected_routes_to_their_own_gate(hosted_app: FastAPI) -> None:
    """The shared token is not asked for there, and does not open them."""
    response = TestClient(hosted_app).get("/api/protected-scans")
    assert response.status_code != 401
