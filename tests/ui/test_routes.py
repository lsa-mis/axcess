"""Integration tests for the API + SPA-shell routes.

Uses FastAPI's TestClient so no browser is needed. The legacy Jinja/HTMX
server-rendered pages were removed — the UI is now the React SPA under
``/app/`` plus this ``/api/*`` surface, blob serving, exports, favicon,
and the access gate (its own tests: test_access_gate.py).
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import json
import sqlite3
from collections.abc import Callable
from io import BytesIO, StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from audit import coverage_matrix, evaluation
from audit.db import repo
from audit.db.schema import connect
from audit.web import issues

from ._fake_sign_in import (
    LOCAL_ORIGIN,
    SIGN_IN_BODY,
    FakeSignInSession,
    local_client,
    open_sign_in,
    start_sign_in_scan,
    wait_for_sign_in,
)

pytestmark = pytest.mark.ui


# ----------------------------------------------------------- shell + health


def test_root_redirects_to_spa(client: TestClient) -> None:
    # The SPA is the only UI now; / always redirects to /app/ (which itself
    # serves a 503 "build the frontend" notice if the bundle isn't built).
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code in (301, 307)
    assert resp.headers["location"] == "/app/"


def test_app_shell_redirect_when_bundle_missing(client: TestClient) -> None:
    """Without a built bundle, /app/ returns a helpful 503; with it, 200."""
    resp = client.get("/app/", follow_redirects=False)
    assert resp.status_code in (200, 503)


def test_a_browser_asks_for_the_app_page_each_time(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """It names the app's files, so an old copy opens the version before an update."""
    from audit.web import server

    (tmp_path / "index.html").write_text("<!doctype html>")
    monkeypatch.setattr(server, "_FRONTEND_DIST", tmp_path)
    for path in ("/app/", "/app/scans/new"):
        page = client.get(path)
        assert (page.status_code, page.headers["cache-control"]) == (200, "no-cache")


def test_health_returns_version(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "version" in body


def test_local_analysis_capability_distinguishes_bundled_ocr_and_models(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from audit.web import server

    class _Response:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return {
                "models": [
                    {"name": "qwen3-vl:2b-instruct", "size": 1_900_000_000},
                    {"name": "gemma2:9b", "size": 5_000_000_000},
                ]
            }

    class _Client:
        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def get(self, _url: str) -> _Response:
            return _Response()

    monkeypatch.setattr(server.httpx, "AsyncClient", lambda **_kwargs: _Client())
    response = client.get("/api/capabilities/local-analysis")

    assert response.status_code == 200
    body = response.json()
    assert body["ocr"]["engine"] == "Tesseract 5"
    assert body["vision"] == {
        "available": True,
        "model": "qwen3-vl:2b-instruct",
        "installed_size_bytes": 1_900_000_000,
        "reason": None,
    }
    assert body["semantic"]["available"] is False
    assert body["semantic"]["ready_models"] == ["gemma2:9b"]
    assert body["semantic"]["missing_models"] == ["qwen2.5:7b-instruct"]


def test_favicon_svg_served(client: TestClient) -> None:
    """The brand favicon must serve from /favicon.svg with the SVG mime."""
    resp = client.get("/favicon.svg")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/svg+xml")
    # The mark is a stroked Axcess logo in UMich blue that turns white in
    # dark mode -- assert the blue hex is present so a swap to a placeholder
    # (or an empty file) is caught loudly rather than rendering a blank tab
    # icon.
    assert b"#00274C" in resp.content


def test_favicon_ico_aliased_to_svg(client: TestClient) -> None:
    """Browsers and devtools poke /favicon.ico from the root. We serve the
    same SVG payload there so every surface gets a tab icon."""
    resp = client.get("/favicon.ico")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/svg+xml")
    assert b"#00274C" in resp.content


# ------------------------------------------------------------------ /api/scans


def test_api_list_scans(client: TestClient, seeded_db: tuple[object, object, int]) -> None:
    _, _, scan_id = seeded_db
    resp = client.get("/api/scans")
    assert resp.status_code == 200
    body = resp.json()
    assert isinstance(body, list) and len(body) >= 1
    one = next(s for s in body if s["id"] == scan_id)
    assert one["status"] == "completed"
    assert set(one.keys()) >= {
        "id",
        "seed_url",
        "status",
        "page_count",
        "finding_count",
        "started_at",
    }


def test_api_scan_detail(client: TestClient, seeded_db: tuple[object, object, int]) -> None:
    _, _, scan_id = seeded_db
    resp = client.get(f"/api/scans/{scan_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == scan_id
    assert "by_severity" in body
    assert set(body["by_severity"].keys()) == {
        "critical",
        "major",
        "minor",
        "info",
    }
    assert body["previous_scan_id"] is None  # only one scan seeded
    assert body["has_other_reports"] is False  # so no Compare reports tab
    # The site's row in Reports, which the breadcrumb opens.
    assert body["site_url"] in {site["site_url"] for site in client.get("/api/sites").json()}
    assert body["blocked"] is None
    assert body["progress"] is None  # not running
    methods = {method["key"]: method for method in body["methods_used"]}
    assert methods["alfa"]["label"] == "Rule check (Alfa)"
    assert "Accessibility Conformance Testing" in methods["alfa"]["description"]
    assert "not proof" in methods["alfa"]["caveat"]
    assert methods["semantic"]["label"] == "AI review"
    assert "link purpose" in methods["semantic"]["description"]
    assert methods["semantic"]["state"] == "coverage_unknown"
    assert methods["semantic"]["result"] == "Coverage not recorded for this older scan"


def test_api_scan_detail_counts_pages_found_but_not_visited(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    # A scan from before the counts existed says "not counted", never zero.
    coverage = client.get(f"/api/scans/{scan_id}").json()["coverage"]
    assert coverage["unvisited"] is None
    assert coverage["counts_known_pages"] is False
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE scans SET unvisited_page_limit = 9, unvisited_depth_limit = 1, "
            "unvisited_blocked = 2, unvisited_stopped = 3 WHERE id = ?",
            (scan_id,),
        )
        conn.execute(
            "INSERT INTO crawl_known_urls (scan_id, url_normalized, min_depth) VALUES (?, ?, 0)",
            (scan_id, "https://example.com/"),
        )
    coverage = client.get(f"/api/scans/{scan_id}").json()["coverage"]
    assert coverage["unvisited"] == {
        "page_limit": 9,
        "depth_limit": 1,
        "blocked": 2,
        "stopped": 3,
    }
    assert coverage["counts_known_pages"] is True


def test_api_scan_detail_reports_actual_method_coverage(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    import json as _json
    import sqlite3 as _sqlite3

    db_path, _, _ = seeded_db
    config = _json.dumps(
        {
            "js_eager": True,
            "axe_enabled": True,
            "alfa_enabled": True,
            "ocr_enabled": True,
            "vlm_enabled": True,
            "semantic_enabled": True,
            "keyboard_probe_enabled": True,
            "responsive_checks_enabled": True,
            "interaction_checks_enabled": True,
            "interaction_coverage_version": 1,
            "method_coverage_version": 1,
        }
    )
    conn = _sqlite3.connect(str(db_path))
    try:
        cur = conn.execute(
            "INSERT INTO scans (seed_url, status, page_count, config_json, "
            "axe_pages_scanned, alfa_pages_scanned, semantic_pages_analyzed, "
            "interaction_pages_probed, interaction_states_total) "
            "VALUES ('https://coverage.example/', 'completed', 2, ?, 2, 1, 2, 2, 5)",
            (config,),
        )
        scan_id = int(cur.lastrowid or 0)
        conn.execute(
            "INSERT INTO scan_check_counts (scan_id, check_key, name, value) "
            "VALUES (?1, 'keyboard', 'pages', 2), (?1, 'responsive', 'pages', 1)",
            (scan_id,),
        )
        conn.execute(
            "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode) "
            "VALUES (?, 'https://coverage.example/', 200, 'js')",
            (scan_id,),
        )
        conn.execute(
            "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode) "
            "VALUES (?, 'https://coverage.example/about', 200, 'js')",
            (scan_id,),
        )
        conn.commit()
    finally:
        conn.close()

    response = client.get(f"/api/scans/{scan_id}")
    assert response.status_code == 200
    methods = {method["key"]: method for method in response.json()["methods_used"]}
    assert methods["axe"]["state"] == "checked"
    assert methods["axe"]["result"] == "2 pages checked"
    assert methods["alfa"]["state"] == "partial"
    assert methods["alfa"]["result"] == "1 of 2 pages checked"
    assert methods["semantic"]["state"] == "checked"
    assert methods["keyboard"]["state"] == "checked"
    assert methods["responsive"]["state"] == "partial"
    assert methods["image"]["result"] == "No images found to analyze"
    assert methods["interaction"]["label"] == "Click-Through"
    assert methods["interaction"]["state"] == "checked"
    assert methods["interaction"]["result"] == "2 pages checked; 5 page states opened by clicking"


def test_api_scan_detail_404(client: TestClient) -> None:
    resp = client.get("/api/scans/99999")
    assert resp.status_code == 404


def test_api_scan_detail_flags_blocked_seed(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    """When the seed page returned 4xx, the detail payload surfaces a
    ``blocked`` block so the SPA can warn the user instead of silently
    showing 0 findings."""
    import sqlite3 as _sqlite3

    db_path, _, _ = seeded_db
    conn = _sqlite3.connect(str(db_path))
    conn.row_factory = _sqlite3.Row
    try:
        cur = conn.execute(
            "INSERT INTO scans (seed_url, status, page_count, finding_count, config_json) "
            "VALUES ('https://blocked.example/', 'completed', 1, 0, '{}')"
        )
        blocked_scan_id = int(cur.lastrowid or 0)
        conn.execute(
            "INSERT INTO pages (scan_id, url_normalized, status_code, title, "
            "render_mode, html_hash) VALUES (?, ?, 403, 'Just a moment...', "
            "'static', ?)",
            (blocked_scan_id, "https://blocked.example/", "0" * 64),
        )
        conn.commit()
    finally:
        conn.close()

    body = client.get(f"/api/scans/{blocked_scan_id}").json()
    assert body["blocked"] is not None
    assert body["blocked"]["status_code"] == 403


def test_api_list_findings(client: TestClient, seeded_db: tuple[object, object, int]) -> None:
    _, _, scan_id = seeded_db
    resp = client.get(f"/api/scans/{scan_id}/findings?page_size=10")
    assert resp.status_code == 200
    body = resp.json()
    assert "findings" in body
    assert body["total"] >= 1
    # Thumbnails: every listed finding carries its content_hash when blob-backed.
    hashes = {f["content_hash"] for f in body["findings"] if f["content_hash"]}
    assert len(hashes) >= 1


def test_api_finding_detail(client: TestClient, seeded_db: tuple[object, object, int]) -> None:
    resp = client.get("/api/findings/1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == 1
    assert "occurrences" in body
    assert isinstance(body["occurrences"], list)


def test_api_finding_status_round_trip(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    resp = client.post("/api/findings/1/status", json={"status": "reviewing"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "reviewing"
    detail = client.get("/api/findings/1").json()
    assert detail["status"] == "reviewing"


def test_api_finding_status_rejects_unknown(client: TestClient) -> None:
    resp = client.post("/api/findings/1/status", json={"status": "nope"})
    assert resp.status_code == 400


def test_api_scope_preview_auto_slash(client: TestClient) -> None:
    resp = client.get("/api/scope-preview?url=https://example.com/bicentennial")
    assert resp.status_code == 200
    body = resp.json()
    assert body["path_prefix"] == "/bicentennial/"
    assert body["auto_slash_added"] is True
    assert body["normalized_url"] == "https://example.com/bicentennial/"


def test_api_scope_preview_whole_host(client: TestClient) -> None:
    body = client.get("/api/scope-preview?url=https://example.com/a&whole_host=1").json()
    assert body["whole_host"] is True
    assert body["path_prefix"] == "/"


def test_api_scope_preview_invalid(client: TestClient) -> None:
    body = client.get("/api/scope-preview?url=ftp://example.com/").json()
    assert body["error"] is not None


def test_api_scope_preview_reads_an_address_with_wildcards(client: TestClient) -> None:
    star = client.get("/api/scope-preview", params={"url": "*.bus.umich.edu"}).json()
    assert star["error"] is None
    assert star["pattern"] == "*.bus.umich.edu"
    assert star["start_host"] == "bus.umich.edu"
    assert star["needs_start_at"] is False
    named = client.get(
        "/api/scope-preview", params={"url": "bus*.umich.edu", "start_at": "lsa.umich.edu"}
    ).json()
    assert named["needs_start_at"] is True
    assert named["start_example"] == "busweb.umich.edu"
    assert "does not match bus*.umich.edu" in named["start_at_error"]
    refused = client.get("/api/scope-preview", params={"url": "*.edu"}).json()
    assert "organization" in refused["error"]


def test_api_create_scan_names_the_start_field_for_a_pattern(client: TestClient) -> None:
    resp = client.post("/api/scans", json={"url": "https://bus*.umich.edu/"})
    assert resp.status_code == 422
    assert resp.json()["fields"] == ["start_at"]
    resp = client.post("/api/scans", json={"url": "https://bus.umich.edu/", "start_at": "x"})
    assert resp.status_code == 422
    assert resp.json()["fields"] == ["start_at"]
    resp = client.post("/api/scans", json={"url": "https://*.edu/"})
    assert resp.status_code == 422
    assert resp.json()["fields"] == ["url"]


def test_api_create_scan_rejects_bad_url(client: TestClient) -> None:
    resp = client.post("/api/scans", json={"url": "ftp://nope/"})
    assert resp.status_code == 400
    assert "error" in resp.json()


def test_local_login_scan_rejects_non_loopback_browser(client: TestClient) -> None:
    """The certificate-free convenience flow must never become a LAN API."""

    response = client.post(
        "/api/local-login-scans",
        headers={"origin": "http://testserver"},
        json={
            "seed_url": "https://app.example.test/secure/",
            "approved_auth_origins": ["https://login.example.test"],
            "authorization_acknowledged": True,
            "max_pages": 10,
            "max_depth": 2,
            "rps": 1,
        },
    )

    assert response.status_code == 403
    assert response.json()["detail"] == (
        "Direct login scanning is restricted to this Axcess computer."
    )


@pytest.mark.parametrize(
    ("show_browser", "minimize_browser"), [(False, False), (True, False), (True, True)]
)
def test_local_login_scan_starts_from_same_loopback_origin(
    seeded_db: tuple[Path, Path, int],
    monkeypatch: pytest.MonkeyPatch,
    show_browser: bool,
    minimize_browser: bool,
) -> None:
    """The local UI can create its in-memory headed-browser handoff.

    For each "Scanning browser window" choice: Hidden, Shown, and Open but
    minimized, which the sign-in browser is told before it opens (its
    windows then have no default viewport).
    """

    from audit.web import server

    db_path, blob_dir, _ = seeded_db

    captured: dict[str, object] = {}

    with connect(db_path) as conn:
        interrupted = conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'interrupted', '{}')",
            ("https://app.example.test/secure/",),
        )
        interrupted_scan_id = int(interrupted.lastrowid or 0)

    async def _no_browser_run(
        _db_path: object, _blob_dir: object, config: object, _run: object
    ) -> None:
        captured["config"] = config

    monkeypatch.setattr(server, "_run_local_login_background", _no_browser_run)
    monkeypatch.setattr(server, "ManualAuthenticationSession", FakeSignInSession)
    monkeypatch.setattr(
        server,
        "alfa_availability",
        lambda: SimpleNamespace(available=True, reason=None),
    )
    app = server.create_app(db_path=db_path, blob_dir=blob_dir)
    with TestClient(
        app,
        base_url="http://127.0.0.1:8765",
        client=("127.0.0.1", 45678),
    ) as local_client:
        capability = local_client.get("/api/capabilities/protected-scans")
        response = local_client.post(
            "/api/local-login-scans",
            headers={"origin": "http://127.0.0.1:8765"},
            json={
                "seed_url": "https://app.example.test/secure/",
                "approved_auth_origins": ["https://login.example.test"],
                "authorization_acknowledged": True,
                "max_pages": 10,
                "max_depth": 4,
                "rps": 0.5,
                "workers": 4,
                "show_browser": show_browser,
                "minimize_browser": minimize_browser,
                "whole_host": True,
                "scan_engine": "both",
                "axe_level": "AAA",
                "wcag_version": "2.2",
                "skip_interaction": True,
                "skip_keyboard": True,
                "skip_responsive": True,
                "skip_ocr": True,
                "skip_vlm": True,
            },
        )
        # Opening the window is a sign-in, not a scan: the scan, and its
        # config, come with "I'm signed in, start scan".
        assert "config" not in captured
        sign_in_id = response.json()["sign_in_id"]
        assert wait_for_sign_in(local_client, sign_in_id)["status"] == "awaiting_authentication"
        started = start_sign_in_scan(local_client, sign_in_id)

    assert capability.status_code == 200
    assert capability.json()["local_available"] is True
    assert response.status_code == 201
    assert response.json()["status"] == "opening_browser"
    assert "scan_id" not in response.json()
    assert started.status_code == 201, started.text
    assert isinstance(started.json()["scan_id"], int)
    assert started.json()["scan_id"] != interrupted_scan_id
    config = captured["config"]
    assert isinstance(config, server.CrawlConfig)
    assert config.browser_headless is (not show_browser)
    assert config.browser_minimized is minimize_browser
    assert FakeSignInSession.instances[-1].kwargs["minimize_window"] is minimize_browser
    assert config.max_pages == 10
    assert config.max_depth == 4
    assert config.rps == 0.5
    assert config.whole_host is True
    assert config.axe_level == "AAA"
    assert config.wcag_version == "2.2"
    assert config.axe_enabled is True
    assert config.interaction_checks_enabled is False
    assert config.keyboard_probe_enabled is False
    assert config.responsive_checks_enabled is False
    assert config.workers == 4
    assert config.concurrency_per_host == 4
    assert config.alfa_enabled is True
    assert config.browser_only is True
    assert config.image_extraction_enabled is False
    # Signed-in findings are the hardest to review a second time: reproducing
    # one means repeating the sign-in by hand. Capture their evidence by
    # default, exactly as an anonymous scan does.
    assert config.capture_screenshots is True


def _sign_in_config(
    seeded_db: tuple[Path, Path, int],
    monkeypatch: pytest.MonkeyPatch,
    extra: dict[str, object],
) -> tuple[object, dict[str, object]]:
    """The crawl config a sign-in scan starts with, and the sign-in browser's
    arguments, for a request with ``extra`` settings."""
    from audit.web import server

    db_path, blob_dir, _ = seeded_db
    captured: dict[str, object] = {}

    async def _no_browser_run(
        _db_path: object, _blob_dir: object, config: object, _run: object
    ) -> None:
        captured["config"] = config

    FakeSignInSession.instances.clear()
    monkeypatch.setattr(server, "_run_local_login_background", _no_browser_run)
    monkeypatch.setattr(server, "ManualAuthenticationSession", FakeSignInSession)
    app = server.create_app(db_path=db_path, blob_dir=blob_dir)
    with TestClient(
        app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 45678)
    ) as local_client:
        response = local_client.post(
            "/api/local-login-scans",
            headers={"origin": "http://127.0.0.1:8765"},
            json={
                "seed_url": "https://app.example.test/secure/",
                "authorization_acknowledged": True,
                **extra,
            },
        )
        assert response.status_code == 201, response.text
        sign_in_id = response.json()["sign_in_id"]
        assert wait_for_sign_in(local_client, sign_in_id)["status"] == "awaiting_authentication"
        started = start_sign_in_scan(local_client, sign_in_id)
        assert started.status_code == 201, started.text
    return captured["config"], FakeSignInSession.instances[-1].kwargs


def test_a_sign_in_scan_keeps_its_defaults_when_nothing_new_is_sent(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An older client that sends none of the settings added on 2026-11-16
    gets what a sign-in scan always did."""
    from audit.config import get_settings

    config, browser = _sign_in_config(seeded_db, monkeypatch, {})
    assert config.max_pages == 2_500  # type: ignore[attr-defined]
    assert config.allow_subdomains is False  # type: ignore[attr-defined]
    assert config.ignore_robots is True  # type: ignore[attr-defined]
    assert config.browser_only is True and config.js_eager is True  # type: ignore[attr-defined]
    assert config.focus_checks_enabled is True  # type: ignore[attr-defined]
    assert config.markup_checks_enabled is True  # type: ignore[attr-defined]
    assert config.semantic_enabled is False  # type: ignore[attr-defined]
    assert config.visual_checks_enabled is False  # type: ignore[attr-defined]
    assert config.form_error_checks_enabled is False  # type: ignore[attr-defined]
    assert config.form_send_empty_forms is False  # type: ignore[attr-defined]
    # Chrome's name by default since 2026-11-16, while signing in and while
    # scanning; robots.txt is still read for Axcess.
    from audit.crawler.user_agent import chromium_user_agent

    assert config.user_agent == chromium_user_agent()  # type: ignore[attr-defined]
    assert config.robots_user_agent == get_settings().user_agent  # type: ignore[attr-defined]
    assert browser["user_agent"] == chromium_user_agent()


def test_a_sign_in_scan_takes_every_setting_the_public_form_has(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The settings the sign-in form offers since 2026-11-16 reach the crawl,
    and the chosen browser name reaches the sign-in window too."""
    from audit.config import get_settings

    chrome = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36"
    )
    config, browser = _sign_in_config(
        seeded_db,
        monkeypatch,
        {
            "all_pages": True,
            "include_subdomain": True,
            "ignore_robots": False,
            "static_only": True,
            "skip_focus": True,
            "skip_markup": True,
            "skip_visual": False,
            "skip_forms": False,
            "send_empty_forms": True,
            "user_agent_choice": "chrome_windows",
            "user_agent": chrome,
        },
    )
    assert config.max_pages is None  # type: ignore[attr-defined]
    assert config.allow_subdomains is True  # type: ignore[attr-defined]
    assert config.ignore_robots is False  # type: ignore[attr-defined]
    # Without scripts, through the signed-in browser's request client.
    assert config.js_eager is False and config.browser_only is False  # type: ignore[attr-defined]
    assert config.focus_checks_enabled is False  # type: ignore[attr-defined]
    assert config.markup_checks_enabled is False  # type: ignore[attr-defined]
    assert config.visual_checks_enabled is True  # type: ignore[attr-defined]
    assert config.form_error_checks_enabled is True  # type: ignore[attr-defined]
    assert config.form_send_empty_forms is True  # type: ignore[attr-defined]
    assert config.user_agent == chrome  # type: ignore[attr-defined]
    assert config.robots_user_agent == get_settings().user_agent  # type: ignore[attr-defined]
    # One name while signing in and while scanning.
    assert browser["user_agent"] == chrome


def test_a_sign_in_scan_refuses_a_browser_name_it_cannot_send(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    from audit.web import server

    db_path, blob_dir, _ = seeded_db
    monkeypatch.setattr(server, "ManualAuthenticationSession", FakeSignInSession)
    app = server.create_app(db_path=db_path, blob_dir=blob_dir)
    with TestClient(
        app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 45678)
    ) as local_client:
        response = local_client.post(
            "/api/local-login-scans",
            headers={"origin": "http://127.0.0.1:8765"},
            json={
                "seed_url": "https://app.example.test/secure/",
                "authorization_acknowledged": True,
                "user_agent_choice": "custom",
                "user_agent": "two\nlines",
            },
        )
    assert response.status_code == 422, response.text


def test_local_login_screenshots_follow_the_rendered_storage_opt_out(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Declining to store rendered pages declines their screenshots too.

    A marked element screenshot is a crop of the post-sign-in page it came
    from. An auditor who asked Axcess not to keep those pages has asked not to
    keep the crops either, so one opt-out governs both.
    """

    from audit.web import server

    db_path, blob_dir, _ = seeded_db
    captured: dict[str, object] = {}

    async def _no_browser_run(
        _db_path: object, _blob_dir: object, config: object, _run: object
    ) -> None:
        captured["config"] = config

    monkeypatch.setattr(server, "_run_local_login_background", _no_browser_run)
    monkeypatch.setattr(server, "ManualAuthenticationSession", FakeSignInSession)
    app = server.create_app(db_path=db_path, blob_dir=blob_dir)
    with TestClient(
        app,
        base_url="http://127.0.0.1:8765",
        client=("127.0.0.1", 45678),
    ) as local_client:
        response = local_client.post(
            "/api/local-login-scans",
            headers={"origin": "http://127.0.0.1:8765"},
            json={
                "seed_url": "https://app.example.test/secure/",
                "authorization_acknowledged": True,
                "skip_rendered_storage": True,
            },
        )
        wait_for_sign_in(local_client, response.json()["sign_in_id"])
        started = start_sign_in_scan(local_client, response.json()["sign_in_id"])

    assert response.status_code == 201
    assert started.status_code == 201, started.text
    config = captured["config"]
    assert isinstance(config, server.CrawlConfig)
    assert config.store_rendered_html is False
    assert config.capture_screenshots is False


def test_local_login_scan_rejects_more_than_eight_workers(client: TestClient) -> None:
    response = client.post(
        "/api/local-login-scans",
        json={
            "seed_url": "https://app.example.test/secure/",
            "authorization_acknowledged": True,
            "workers": 9,
        },
    )

    # Request validation runs before the loopback-only convenience-flow guard.
    assert response.status_code == 422


def test_local_login_scan_rejects_selected_unavailable_alfa(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A selected login engine must fail loudly instead of producing zero coverage."""

    from audit.web import server

    db_path, blob_dir, _ = seeded_db
    monkeypatch.setattr(
        server,
        "alfa_availability",
        lambda: SimpleNamespace(available=False, reason="Install the pinned Alfa runner."),
    )
    app = server.create_app(db_path=db_path, blob_dir=blob_dir)
    with TestClient(
        app,
        base_url="http://127.0.0.1:8765",
        client=("127.0.0.1", 45678),
    ) as local_client:
        response = local_client.post(
            "/api/local-login-scans",
            headers={"origin": "http://127.0.0.1:8765"},
            json={
                "seed_url": "https://app.example.test/secure/",
                "authorization_acknowledged": True,
                "scan_engine": "alfa",
            },
        )

    assert response.status_code == 400
    assert response.json() == {"error": "Install the pinned Alfa runner."}


def test_local_login_scan_enables_acknowledged_local_image_analysis(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    from audit.web import server

    db_path, blob_dir, _ = seeded_db
    captured: dict[str, object] = {}

    async def _no_browser_run(
        _db_path: object, _blob_dir: object, config: object, _run: object
    ) -> None:
        captured["config"] = config

    monkeypatch.setattr(server, "_run_local_login_background", _no_browser_run)
    monkeypatch.setattr(server, "ManualAuthenticationSession", FakeSignInSession)
    app = server.create_app(db_path=db_path, blob_dir=blob_dir)
    with TestClient(
        app,
        base_url="http://127.0.0.1:8765",
        client=("127.0.0.1", 45678),
    ) as local_client:
        response = local_client.post(
            "/api/local-login-scans",
            headers={"origin": "http://127.0.0.1:8765"},
            json={
                "seed_url": "https://app.example.test/secure/",
                "approved_auth_origins": [],
                "authorization_acknowledged": True,
                "skip_ocr": False,
                "skip_vlm": False,
                "image_analysis_acknowledged": True,
            },
        )
        wait_for_sign_in(local_client, response.json()["sign_in_id"])
        started = start_sign_in_scan(local_client, response.json()["sign_in_id"])

    assert response.status_code == 201
    assert started.status_code == 201, started.text
    config = captured["config"]
    assert isinstance(config, server.CrawlConfig)
    assert config.browser_only is True
    assert config.image_extraction_enabled is True
    assert config.ocr_enabled is True
    assert config.vlm_enabled is True
    assert config.vlm_base_url == "http://127.0.0.1:11434"


def test_local_login_image_analysis_requires_storage_acknowledgement(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/local-login-scans",
        json={
            "seed_url": "https://app.example.test/secure/",
            "authorization_acknowledged": True,
            "skip_ocr": False,
            "skip_vlm": True,
            "image_analysis_acknowledged": False,
        },
    )

    # Validation happens before the loopback-only convenience-flow guard.
    assert response.status_code == 422


def test_api_create_scan_kicks_off_crawl(
    client: TestClient,
    seeded_db: tuple[object, object, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from audit.web import server as _server

    called: dict[str, object] = {}

    async def _noop(db_path, config):  # type: ignore[no-untyped-def]
        called["ran"] = True
        called["seed"] = config.seed_url

    monkeypatch.setattr(_server, "_run_background_crawl", _noop)
    resp = client.post(
        "/api/scans",
        json={
            "url": "https://example.test/",
            "max_pages": 5,
            "max_depth": 2,
            "rps": 1.0,
            "workers": 1,
            "skip_ocr": True,
            "skip_vlm": True,
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert isinstance(body["scan_id"], int)
    import asyncio as _asyncio

    loop = _asyncio.new_event_loop()
    try:
        loop.run_until_complete(_asyncio.sleep(0.05))
    finally:
        loop.close()
    assert called.get("ran") is True


def test_background_crawl_startup_failure_finishes_scan(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pre-queue exception must not leave a permanently running report."""
    import asyncio

    from audit.web import server

    db_path, _, _ = seeded_db
    # Directory-like seeds are normalized with a trailing slash by the
    # crawler.  The up-front scan row and failure path must retain that same
    # identity or the UI can stay attached to an orphaned running row.
    seed_url = "https://startup-failure.example.test/section"
    canonical_seed = f"{seed_url}/"
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'running', '{}')",
            (canonical_seed,),
        )

    async def _fail_before_queue(_conn, _config, **_kwargs):  # type: ignore[no-untyped-def]
        raise RuntimeError("browser could not start")

    monkeypatch.setattr(server, "run_crawl", _fail_before_queue)
    asyncio.run(
        server._run_background_crawl(
            db_path,
            server.CrawlConfig(seed_url=seed_url),
        )
    )

    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT status, finished_at, failure_reason FROM scans WHERE seed_url = ?",
            (canonical_seed,),
        ).fetchone()
    assert row is not None
    assert row["status"] == "failed"
    assert row["finished_at"] is not None
    assert row["failure_reason"] == "browser could not start"


def test_prepare_scan_row_uses_crawler_seed_identity(
    seeded_db: tuple[Path, Path, int],
) -> None:
    """The progress row and crawler must not split at an auto-added slash."""

    from audit.crawler.orchestrator import _ensure_scan
    from audit.web import server

    db_path, _, _ = seeded_db
    config = server.CrawlConfig(seed_url="https://app.example.test/about")
    prepared_id = server._prepare_scan_row(db_path, config)

    with connect(db_path) as conn:
        prepared = conn.execute(
            "SELECT seed_url FROM scans WHERE id = ?", (prepared_id,)
        ).fetchone()
        crawler_id = _ensure_scan(
            conn,
            "https://app.example.test/about/",
            config,
        )
        count = conn.execute(
            "SELECT COUNT(*) AS n FROM scans WHERE seed_url LIKE 'https://app.example.test/about%'"
        ).fetchone()

    assert prepared is not None
    assert prepared["seed_url"] == "https://app.example.test/about/"
    assert crawler_id == prepared_id
    assert count is not None
    assert count["n"] == 1


def test_prepare_scan_row_leaves_a_signed_in_scan_alone(
    seeded_db: tuple[Path, Path, int],
) -> None:
    """An ordinary scan must start its own report, not continue a signed-in one.

    The other half of the same rule the crawler's ``_ensure_scan`` enforces.
    Both paths hunt for a row to continue, so a scan that may not be continued
    has to be invisible to both: whichever one still saw it would win the race
    and merge signed-out pages into a signed-in report.
    """

    from audit.crawler.orchestrator import config_json_for_scan
    from audit.web import server

    db_path, _, _ = seeded_db
    seed = "https://app.example.test/secure/"
    signed_in_config = server.CrawlConfig(seed_url=seed, resumable=False)
    signed_in_id = server._prepare_scan_row(db_path, signed_in_config)

    anonymous_id = server._prepare_scan_row(db_path, server.CrawlConfig(seed_url=seed))

    assert anonymous_id != signed_in_id
    with connect(db_path) as conn:
        row = conn.execute("SELECT config_json FROM scans WHERE id = ?", (signed_in_id,)).fetchone()
    assert row is not None
    assert json.loads(row["config_json"]) == json.loads(config_json_for_scan(signed_in_config))


def test_api_create_scan_respects_whole_host(
    client: TestClient,
    seeded_db: tuple[object, object, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Posting whole_host + a conformance target must reach the CrawlConfig."""
    from audit.web import server as _server

    captured: dict[str, object] = {}

    async def _capture(db_path, config):  # type: ignore[no-untyped-def]
        captured["whole_host"] = config.whole_host
        captured["seed_url"] = config.seed_url
        captured["axe_level"] = config.axe_level
        captured["browser_headless"] = config.browser_headless
        captured["semantic_enabled"] = config.semantic_enabled
        captured["focus_checks_enabled"] = config.focus_checks_enabled
        captured["visual_checks_enabled"] = config.visual_checks_enabled
        captured["interaction_checks_enabled"] = config.interaction_checks_enabled
        captured["store_rendered_html"] = config.store_rendered_html

    monkeypatch.setattr(_server, "_run_background_crawl", _capture)
    resp = client.post(
        "/api/scans",
        json={
            "url": "https://example.test/docs",
            "max_pages": 1,
            "max_depth": 1,
            "rps": 1.0,
            "workers": 1,
            "whole_host": True,
            "show_browser": True,
            "axe_level": "AAA",
            "skip_ocr": True,
            "skip_vlm": True,
            "skip_semantic": True,
            "skip_focus": True,
            "skip_visual": True,
            "skip_interaction": True,
            "skip_rendered_storage": True,
        },
    )
    assert resp.status_code == 201
    import asyncio as _asyncio

    loop = _asyncio.new_event_loop()
    try:
        loop.run_until_complete(_asyncio.sleep(0.05))
    finally:
        loop.close()
    assert captured.get("whole_host") is True
    assert captured.get("seed_url") == "https://example.test/docs"
    # The chosen conformance target reaches the crawl config.
    assert captured.get("axe_level") == "AAA"
    assert captured.get("browser_headless") is False
    assert captured.get("semantic_enabled") is False
    assert captured.get("focus_checks_enabled") is False
    assert captured.get("visual_checks_enabled") is False
    assert captured.get("interaction_checks_enabled") is False
    # The "don't store rendered pages" opt-out reaches the crawl config.
    assert captured.get("store_rendered_html") is False


def test_api_create_scan_selects_alfa_engine(
    client: TestClient,
    seeded_db: tuple[object, object, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The browser-facing engine selector maps to mutually clear config flags."""
    from audit.analyzer.alfa import AlfaAvailability
    from audit.web import server as _server

    captured: dict[str, object] = {}

    async def _capture(db_path, config):  # type: ignore[no-untyped-def]
        captured["axe_enabled"] = config.axe_enabled
        captured["alfa_enabled"] = config.alfa_enabled

    monkeypatch.setattr(_server, "_run_background_crawl", _capture)
    monkeypatch.setattr(_server, "alfa_availability", lambda: AlfaAvailability(True))
    response = client.post(
        "/api/scans",
        json={
            "url": "https://example.test/docs",
            "max_pages": 1,
            "max_depth": 1,
            "rps": 1,
            "workers": 1,
            "scan_engine": "alfa",
            "skip_ocr": True,
            "skip_vlm": True,
        },
    )
    assert response.status_code == 201
    import asyncio as _asyncio

    loop = _asyncio.new_event_loop()
    try:
        loop.run_until_complete(_asyncio.sleep(0.05))
    finally:
        loop.close()
    assert captured == {"axe_enabled": False, "alfa_enabled": True}


def test_api_create_scan_rejects_unavailable_alfa(
    client: TestClient,
    seeded_db: tuple[object, object, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from audit.analyzer.alfa import AlfaAvailability
    from audit.web import server as _server

    monkeypatch.setattr(
        _server,
        "alfa_availability",
        lambda: AlfaAvailability(False, "Alfa dependencies are unavailable."),
    )
    response = client.post(
        "/api/scans", json={"url": "https://example.test/", "scan_engine": "alfa"}
    )
    assert response.status_code == 422
    assert "Alfa dependencies" in response.json()["error"]


def test_api_cancel_endpoint(client: TestClient, seeded_db: tuple[object, object, int]) -> None:
    import sqlite3 as _sqlite3

    db_path, _, _ = seeded_db
    conn = _sqlite3.connect(str(db_path))
    try:
        cur = conn.execute(
            "INSERT INTO scans (seed_url, status, page_count, finding_count, "
            "config_json) VALUES ('http://x/', 'running', 0, 0, '{}')"
        )
        running_id = int(cur.lastrowid or 0)
        conn.commit()
    finally:
        conn.close()

    resp = client.post(f"/api/scans/{running_id}/cancel")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    # Scan should be interrupted in the DB.
    detail = client.get(f"/api/scans/{running_id}").json()
    assert detail["status"] == "interrupted"


def test_stopping_a_running_crawl_is_logged(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    """A Stop is logged, so a "cancelled" crawl.ended can be told from a quit.

    Before (2026-12-03) a Stop left no line at all, and a 6-page scan's log
    ended on ``crawl.unvisited`` with nothing to say why.
    """
    import sqlite3 as _sqlite3

    from structlog.testing import capture_logs

    db_path, _, _ = seeded_db
    conn = _sqlite3.connect(str(db_path))
    try:
        running_id = int(
            conn.execute(
                "INSERT INTO scans (seed_url, status, page_count, finding_count, "
                "config_json) VALUES ('http://stop-log.example/', 'running', 0, 0, '{}')"
            ).lastrowid
            or 0
        )
        conn.commit()
    finally:
        conn.close()

    # The handler's captured crawl_state, matched by structure as in the
    # delete-while-running test.
    app = client.app  # type: ignore[attr-defined]
    target: dict[str, object] | None = None
    for route in app.routes:  # type: ignore[attr-defined]
        endpoint = getattr(route, "endpoint", None)
        if endpoint is None or endpoint.__name__ != "api_cancel_scan":
            continue
        for cell in endpoint.__closure__ or ():
            val = cell.cell_contents
            if isinstance(val, dict) and "task" in val and "scan_id" in val:
                target = val
                break
        if target is not None:
            break
    assert target is not None, "could not locate crawl_state via closure"

    async def _never() -> None:
        await asyncio.sleep(60)

    loop = asyncio.new_event_loop()
    try:
        task = loop.create_task(_never())
        target["task"] = task
        target["scan_id"] = running_id
        try:
            with capture_logs() as logs:
                resp = client.post(f"/api/scans/{running_id}/cancel")
        finally:
            task.cancel()
            loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
            target["task"] = None
            target["scan_id"] = None
    finally:
        loop.close()

    assert resp.status_code == 200
    assert {"event": "web.scan_stop_requested", "log_level": "info", "scan_id": running_id} in logs


def test_api_running_scan_includes_in_flight_and_recent(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    """Running scans must serialize cleanly: pages.fetched_at is a real
    datetime and jobs.lease_until likewise. Both must round-trip through
    JSONResponse without TypeErrors. Also confirm the new in_flight_pages
    field is populated from leased jobs scoped to this scan.
    """
    import json as _json
    import sqlite3 as _sqlite3

    db_path, _, _ = seeded_db
    conn = _sqlite3.connect(str(db_path))
    try:
        cur = conn.execute(
            "INSERT INTO scans (seed_url, status, page_count, finding_count, "
            "config_json) VALUES ('http://x/', 'running', 1, 0, '{}')"
        )
        running_id = int(cur.lastrowid or 0)
        # A finished page (so recent_pages.fetched_at is a real datetime).
        conn.execute(
            "INSERT INTO pages (scan_id, url_normalized, status_code, "
            "render_mode, fetched_at) VALUES (?, ?, 200, 'static', "
            "CURRENT_TIMESTAMP)",
            (running_id, "http://x/finished"),
        )
        # A leased job (so in_flight_pages picks it up). Write lease_until in
        # the same ISO-8601 format the real queue uses — *not* SQLite's
        # CURRENT_TIMESTAMP which the default converter chokes on.
        conn.execute(
            "INSERT INTO jobs (kind, payload_json, state, lease_until) "
            "VALUES ('crawl', ?, 'leased', ?)",
            (
                _json.dumps({"url": "http://x/in-flight", "depth": 2, "scan_id": running_id}),
                "2026-04-27T16:48:53+00:00",
            ),
        )
        # And a pending one to verify the count.
        conn.execute(
            "INSERT INTO jobs (kind, payload_json, state) VALUES ('crawl', ?, 'pending')",
            (_json.dumps({"url": "http://x/queued", "depth": 1, "scan_id": running_id}),),
        )
        conn.commit()
    finally:
        conn.close()

    resp = client.get(f"/api/scans/{running_id}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "running"
    progress = body["progress"]
    assert progress is not None
    assert progress["recent_pages"][0]["url_normalized"] == "http://x/finished"
    assert isinstance(progress["recent_pages"][0]["fetched_at"], str)
    in_flight = progress["in_flight_pages"]
    assert len(in_flight) == 1
    assert in_flight[0]["url"] == "http://x/in-flight"
    assert in_flight[0]["depth"] == 2
    assert in_flight[0]["attempts"] == 0
    assert progress["pending"] == 1
    assert progress["leased"] == 1
    assert progress["completed"] == 0
    assert progress["discovered"] == 2
    assert progress["stage"] == "scanning"
    assert progress["rendered_pages"] == 0
    assert progress["static_pages"] == 1
    # This process is not crawling it, so the table rows say only what the
    # queue and the pages table know: no check is claimed for any page.
    assert progress["page_checks"] == [
        {"url": "http://x/in-flight", "state": "checking", "checks": {}},
        {"url": "http://x/finished", "state": "checked", "checks": {}},
        {"url": "http://x/queued", "state": "waiting", "checks": {}},
    ]
    assert progress["eta"] == {
        "state": "estimating",
        "min_seconds": None,
        "max_seconds": None,
        "based_on_pages": 0,
    }


def test_api_diff_404s_on_missing_compare_target(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    _, _, scan_id = seeded_db
    resp = client.get(f"/api/scans/{scan_id}/diff?compare_to=99999")
    assert resp.status_code == 404


# ------------------------------------------------------------ delete cascade


def test_api_delete_scan_removes_scan_and_cascades(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    """DELETE /api/scans/{id} removes the scan plus everything keyed on it.

    The fixture seeds a scan with pages, page_images, analyses, findings,
    and finding_history. After delete: the scan row is gone, the cascading
    children are gone, but the deduped images survive.
    """
    import sqlite3 as _sqlite3

    db_path, _, scan_id = seeded_db

    pre = _sqlite3.connect(str(db_path))
    pre.row_factory = _sqlite3.Row
    try:
        page_n = pre.execute(
            "SELECT COUNT(*) AS n FROM pages WHERE scan_id = ?", (scan_id,)
        ).fetchone()["n"]
        finding_n = pre.execute(
            "SELECT COUNT(*) AS n FROM findings WHERE scan_id = ?", (scan_id,)
        ).fetchone()["n"]
        image_n_before = pre.execute("SELECT COUNT(*) AS n FROM images").fetchone()["n"]
    finally:
        pre.close()
    assert page_n > 0, "fixture should seed at least one page"
    assert finding_n > 0, "fixture should seed at least one finding"

    resp = client.delete(f"/api/scans/{scan_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"ok": True, "deleted_scan_id": scan_id}

    post = _sqlite3.connect(str(db_path))
    post.row_factory = _sqlite3.Row
    try:
        scan_row = post.execute("SELECT id FROM scans WHERE id = ?", (scan_id,)).fetchone()
        page_n_after = post.execute(
            "SELECT COUNT(*) AS n FROM pages WHERE scan_id = ?", (scan_id,)
        ).fetchone()["n"]
        finding_n_after = post.execute(
            "SELECT COUNT(*) AS n FROM findings WHERE scan_id = ?", (scan_id,)
        ).fetchone()["n"]
        history_n_after = post.execute(
            "SELECT COUNT(*) AS n FROM finding_history WHERE scan_id = ?",
            (scan_id,),
        ).fetchone()["n"]
        image_n_after = post.execute("SELECT COUNT(*) AS n FROM images").fetchone()["n"]
        dangling = post.execute(
            "SELECT COUNT(*) AS n FROM images WHERE first_seen_scan_id = ?",
            (scan_id,),
        ).fetchone()["n"]
    finally:
        post.close()

    assert scan_row is None
    assert page_n_after == 0
    assert finding_n_after == 0
    assert history_n_after == 0
    assert image_n_after == image_n_before
    assert dangling == 0


def test_api_delete_scan_404s_for_unknown_id(client: TestClient) -> None:
    resp = client.delete("/api/scans/9999999")
    assert resp.status_code == 404


def test_api_delete_scan_clears_jobs_for_that_scan(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    """Jobs aren't FK-bound (scan_id lives in payload_json), so the delete
    handler must explicitly remove them."""
    import sqlite3 as _sqlite3

    db_path, _, scan_id = seeded_db
    conn = _sqlite3.connect(str(db_path))
    conn.row_factory = _sqlite3.Row
    try:
        conn.execute(
            "INSERT INTO jobs (kind, payload_json, state) VALUES ('fetch', ?, 'pending')",
            (f'{{"url":"http://x/a","scan_id":{scan_id},"depth":0}}',),
        )
        conn.execute(
            "INSERT INTO jobs (kind, payload_json, state) VALUES ('fetch', ?, 'failed')",
            (f'{{"url":"http://x/b","scan_id":{scan_id},"depth":0}}',),
        )
        conn.execute(
            "INSERT INTO scans (seed_url, status, page_count, finding_count, "
            "config_json) VALUES ('http://other.example/', 'completed', 0, 0, '{}')"
        )
        other_scan = int(conn.execute("SELECT last_insert_rowid() AS i").fetchone()["i"])
        conn.execute(
            "INSERT INTO jobs (kind, payload_json, state) VALUES ('fetch', ?, 'pending')",
            (f'{{"url":"http://x/c","scan_id":{other_scan},"depth":0}}',),
        )
        conn.commit()
    finally:
        conn.close()

    resp = client.delete(f"/api/scans/{scan_id}")
    assert resp.status_code == 200

    check = _sqlite3.connect(str(db_path))
    check.row_factory = _sqlite3.Row
    try:
        for_deleted = check.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE json_extract(payload_json, '$.scan_id') = ?",
            (scan_id,),
        ).fetchone()["n"]
        for_other = check.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE json_extract(payload_json, '$.scan_id') = ?",
            (other_scan,),
        ).fetchone()["n"]
    finally:
        check.close()

    assert for_deleted == 0, "jobs for the deleted scan should be removed"
    assert for_other == 1, "jobs for sibling scans must not be touched"


def test_api_delete_scan_409s_when_scan_is_running(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    """A scan with an active asyncio task must not be deleted out from
    under the worker. The handler returns 409 and the scan stays put."""
    import asyncio
    import sqlite3 as _sqlite3

    db_path, _, _ = seeded_db
    conn = _sqlite3.connect(str(db_path))
    conn.row_factory = _sqlite3.Row
    try:
        cur = conn.execute(
            "INSERT INTO scans (seed_url, status, page_count, finding_count, "
            "config_json) VALUES ('http://live.example/', 'running', 0, 0, '{}')"
        )
        running_id = int(cur.lastrowid or 0)
        conn.commit()
    finally:
        conn.close()

    # Find the handler's captured crawl_state dict by inspecting the
    # endpoint's closure cells (matched by structure so a rename is safe).
    app = client.app  # type: ignore[attr-defined]
    target: dict[str, object] | None = None
    for route in app.routes:  # type: ignore[attr-defined]
        endpoint = getattr(route, "endpoint", None)
        if endpoint is None or endpoint.__name__ != "api_delete_scan":
            continue
        for cell in endpoint.__closure__ or ():
            val = cell.cell_contents
            if isinstance(val, dict) and "task" in val and "scan_id" in val:
                target = val
                break
        if target is not None:
            break
    assert target is not None, "could not locate crawl_state via closure"

    async def _never() -> None:
        await asyncio.sleep(60)

    loop = asyncio.new_event_loop()
    try:
        task = loop.create_task(_never())
        target["task"] = task
        target["scan_id"] = running_id
        try:
            resp = client.delete(f"/api/scans/{running_id}")
        finally:
            task.cancel()
            loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
            target["task"] = None
            target["scan_id"] = None
    finally:
        loop.close()

    assert resp.status_code == 409
    detail = resp.json().get("detail", "")
    assert detail == "Stop the scan before you delete this report."

    check = _sqlite3.connect(str(db_path))
    try:
        row = check.execute("SELECT status FROM scans WHERE id = ?", (running_id,)).fetchone()
    finally:
        check.close()
    assert row is not None
    assert row[0] == "running"


def test_stale_running_scans_interrupted_on_server_boot(tmp_path, migrate_db) -> None:  # type: ignore[no-untyped-def]
    """When the app boots it marks every DB row stuck in 'running' as
    'interrupted', because the live task driving it is gone after a
    process restart."""
    import sqlite3 as _sqlite3

    from audit.db.schema import connect as _connect

    db_path = tmp_path / "sweep.db"
    prep = _connect(db_path)
    try:
        migrate_db(prep)
        prep.execute(
            "INSERT INTO scans (seed_url, status, config_json) "
            "VALUES ('http://stuck.example/', 'running', '{}')"
        )
        prep.execute(
            "INSERT INTO scans (seed_url, status, config_json) "
            "VALUES ('http://done.example/', 'completed', '{}')"
        )
    finally:
        prep.close()

    from audit.web.server import create_app

    create_app(db_path=db_path, blob_dir=tmp_path / "blobs")

    check = _sqlite3.connect(str(db_path))
    check.row_factory = _sqlite3.Row
    try:
        rows = check.execute("SELECT seed_url, status FROM scans ORDER BY id").fetchall()
    finally:
        check.close()
    states = {r["seed_url"]: r["status"] for r in rows}
    assert states["http://stuck.example/"] == "interrupted"
    assert states["http://done.example/"] == "completed"


# --------------------------------------------------------------------- /api/tracking


def test_api_tracking_returns_shipped_and_roadmap(client: TestClient) -> None:
    """The coverage tracker endpoint reports what's shipped vs. planned,
    sourced from coverage_status.py."""
    resp = client.get("/api/tracking")
    assert resp.status_code == 200
    body = resp.json()
    # Shipped pipelines include the axe rule engine and the VLM image one.
    pipelines = {p["pipeline"] for p in body["shipped"]}
    assert {"axe", "image", "semantic", "keyboard", "responsive"} <= pipelines
    # Roadmap carries WCAG-keyed rows with the three-way status.
    by_wcag = {r["wcag"]: r for r in body["roadmap"]}
    assert by_wcag["1.4.5"]["status"] == "shipped"
    assert by_wcag["2.4.4"]["status"] == "shipped"
    # 1.3.2 shipped via the visual (VLM) probe this session.
    assert by_wcag["1.3.2"]["status"] == "shipped"
    # 3.2.3 still needs the cross-page embedding analyzer — not started.
    assert by_wcag["3.2.3"]["status"] == "planned"
    assert body["counts"]["shipped"] >= 2

    # The WCAG 2.2 A/AA coverage matrix rides along (the transparency model).
    cov = body["coverage"]
    assert cov["total"] == 55
    assert cov["covered"] + cov["manual_only"] == cov["total"]
    assert sum(cov["by_method"].values()) == cov["total"]
    # Every criterion carries the "what to test manually" promise.
    assert all(c["manual_check"] for c in cov["criteria"])
    # A known shipped SC is non-manual and names its pipeline.
    kb = next(c for c in cov["criteria"] if c["sc"] == "2.1.2")
    assert kb["method"] != "manual" and "keyboard" in kb["pipelines"]


# --------------------------------------------------------------- blob serving


def test_blob_serves_png_bytes(client: TestClient, seeded_db: tuple[object, object, int]) -> None:
    # Pull a blob-backed finding's content_hash from the API, then fetch it.
    _, _, scan_id = seeded_db
    findings = client.get(f"/api/scans/{scan_id}/findings?page_size=10").json()["findings"]
    content_hash = next(f["content_hash"] for f in findings if f["content_hash"])
    resp = client.get(f"/blobs/{content_hash}")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/")
    assert resp.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_blob_serves_a_finding_screenshot(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """A marked finding screenshot is served even though it has no image row.

    Finding screenshots are written straight to the content-addressed store by
    the crawler; they are evidence about an element, not image content lifted
    off the page, so nothing inserts them into ``images``. The blob route used
    to resolve hashes against that table alone, which 404'd every screenshot on
    the page-evidence view while the PNG sat on disk.
    """
    db_path, blob_dir, _scan_id = seeded_db
    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
        b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    content_hash = hashlib.sha256(png).hexdigest()
    shard = blob_dir / content_hash[:2]
    shard.mkdir(parents=True, exist_ok=True)
    (shard / f"{content_hash}.png").write_bytes(png)

    conn = connect(db_path)
    try:
        page_id, scan_id = conn.execute("SELECT id, scan_id FROM pages LIMIT 1").fetchone()[:2]
        conn.execute(
            """
            INSERT INTO page_a11y_findings (
                page_id, scan_id, rule_id, help, target_selector, target_hash,
                status, created_at, updated_at, screenshot_hash, engine_outcome,
                pipeline
            ) VALUES (?, ?, 'color-contrast', 'Contrast (Minimum)', 'main p',
                      'deadbeef', 'new', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                      ?, 'failed', 'axe')
            """,
            (page_id, scan_id, content_hash),
        )
        conn.commit()
    finally:
        conn.close()

    resp = client.get(f"/blobs/{content_hash}")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/png")
    assert resp.content == png


def test_blob_rejects_invalid_hash(client: TestClient) -> None:
    resp = client.get("/blobs/not_a_hash")
    assert resp.status_code == 400


def test_blob_returns_404_for_unknown_hash(client: TestClient) -> None:
    resp = client.get("/blobs/" + "f" * 64)
    assert resp.status_code == 404


@pytest.mark.parametrize(
    ("mime", "body", "served_as"),
    [
        # An SVG keeps its type, so <img> still draws it, but opened directly
        # it is downloaded, never run on this origin (review H2).
        (
            "image/svg+xml",
            b"<svg xmlns='http://www.w3.org/2000/svg'><script/></svg>",
            "image/svg+xml",
        ),
        # HTML a site sent as an "image" (stored by an older public scan).
        ("text/html", b"<script>fetch('/api/scans')</script>", "application/octet-stream"),
    ],
)
def test_a_blob_that_is_not_a_raster_image_is_a_sandboxed_download(
    client: TestClient, seeded_db: tuple[Path, Path, int], mime: str, body: bytes, served_as: str
) -> None:
    db_path, blob_dir, _ = seeded_db
    content_hash = hashlib.sha256(body).hexdigest()
    rel = f"{content_hash[:2]}/{content_hash}.bin"
    (blob_dir / content_hash[:2]).mkdir(parents=True, exist_ok=True)
    (blob_dir / rel).write_bytes(body)
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT INTO images (content_hash, src_url_canonical, mime, blob_path) "
            "VALUES (?, 'https://example.com/x', ?, ?)",
            (content_hash, mime, rel),
        )
        conn.commit()
    finally:
        conn.close()

    resp = client.get(f"/blobs/{content_hash}")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith(served_as)
    assert resp.headers["content-disposition"].startswith("attachment")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["content-security-policy"] == "sandbox"


def test_a_raster_blob_is_shown_inline_with_nosniff(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    _, _, scan_id = seeded_db
    findings = client.get(f"/api/scans/{scan_id}/findings?page_size=10").json()["findings"]
    content_hash = next(f["content_hash"] for f in findings if f["content_hash"])
    resp = client.get(f"/blobs/{content_hash}")
    assert "content-disposition" not in resp.headers
    assert resp.headers["x-content-type-options"] == "nosniff"


# ------------------------------------------------------------------- exports
# Exports are served only under /api/* now (the React SPA downloads via a
# plain <a download> to that URL). The legacy /scans/{id}/export alias is
# gone with the rest of the Jinja routes.


def _set_actionable_finding_statuses(
    conn: sqlite3.Connection,
    scan_id: int,
    status: str,
) -> None:
    for row in issues.list_issues(conn, scan_id):
        if row.review_lane == "informational":
            continue
        rationale = f"Expert reviewed {row.issue_key} and recorded {status}."
        if row.pipeline == "image":
            repo.bulk_set_findings_status(
                conn,
                finding_ids=row.finding_ids,
                status=status,
                rationale=rationale,
            )
        else:
            repo.bulk_set_a11y_findings_status(
                conn,
                finding_ids=row.finding_ids,
                status=status,
                rationale=rationale,
            )


def _complete_evaluation(
    client: TestClient,
    db_path: object,
    scan_id: int,
    *,
    actionable_status: str | None = "remediated",
) -> None:
    conn = connect(Path(db_path))
    try:
        record = evaluation.upsert_evaluation(
            conn,
            scan_id,
            {
                "reviewer": "A. Expert",
                "purpose": "Prepare an accessibility remediation handoff.",
                "scope_included": "Pages captured in this scan.",
                "methods_note": "Automated evidence plus criterion-by-criterion expert review.",
                "limitations": "Results are limited to the recorded pages and review date.",
                "status": "in_progress",
            },
        )
        conn.executemany(
            "INSERT INTO manual_check_results "
            "(evaluation_report_id, criterion_sc, outcome, rationale, tested_at) "
            "VALUES (?, ?, 'pass', ?, CURRENT_TIMESTAMP)",
            (
                (
                    int(record["id"]),
                    criterion.sc,
                    f"Expert reviewed {criterion.sc} against the documented scope.",
                )
                for criterion in coverage_matrix.load_matrix()
            ),
        )
        if actionable_status is not None:
            _set_actionable_finding_statuses(conn, scan_id, actionable_status)
    finally:
        conn.close()
    response = client.put(
        f"/api/scans/{scan_id}/evaluation",
        json={"status": "completed"},
    )
    assert response.status_code == 200, response.text


def test_export_csv_route(client: TestClient, seeded_db: tuple[object, object, int]) -> None:
    db_path, _, scan_id = seeded_db
    _complete_evaluation(client, db_path, scan_id)
    resp = client.get(f"/api/scans/{scan_id}/export/csv")
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    assert "attachment" in resp.headers["content-disposition"]
    assert f"scan_{scan_id}.csv" in resp.headers["content-disposition"]
    assert "DRAFT" not in resp.headers["content-disposition"]
    assert "x-axcess-export-state" not in resp.headers
    assert "finding_id,severity" in resp.text


def test_export_json_route(client: TestClient, seeded_db: tuple[object, object, int]) -> None:
    db_path, _, scan_id = seeded_db
    _complete_evaluation(client, db_path, scan_id)
    resp = client.get(f"/api/scans/{scan_id}/export/json")
    assert resp.status_code == 200
    assert "application/json" in resp.headers["content-type"]
    body = resp.json()
    assert "export_notice" not in body
    assert body["scan"]["id"] == scan_id
    assert isinstance(body["findings"], list)


def test_export_jira_route(client: TestClient, seeded_db: tuple[object, object, int]) -> None:
    db_path, _, scan_id = seeded_db
    _complete_evaluation(client, db_path, scan_id)
    resp = client.get(f"/api/scans/{scan_id}/export/jira")
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    assert "Summary,Description,Priority" in resp.text


def test_export_markdown_route(client: TestClient, seeded_db: tuple[object, object, int]) -> None:
    db_path, _, scan_id = seeded_db
    _complete_evaluation(client, db_path, scan_id)
    resp = client.get(f"/api/scans/{scan_id}/export/markdown")
    assert resp.status_code == 200
    assert "text/markdown" in resp.headers["content-type"]
    assert resp.text.startswith(f"# Accessibility evidence inventory, Scan #{scan_id}")


def test_export_xlsx_route(client: TestClient, seeded_db: tuple[object, object, int]) -> None:
    db_path, _, scan_id = seeded_db
    _complete_evaluation(client, db_path, scan_id)
    resp = client.get(f"/api/scans/{scan_id}/export/xlsx")
    assert resp.status_code == 200
    assert "spreadsheetml.sheet" in resp.headers["content-type"]
    assert f'filename="scan_{scan_id}.xlsx"' in resp.headers["content-disposition"]
    assert resp.content[:2] == b"PK"  # a real .xlsx (zip) body
    # The LSA audit report: the team's cover first, a final has no notice.
    # Nobody has reviewed the seeded report, so no issue type has a sheet.
    assert load_workbook(BytesIO(resp.content)).sheetnames == [
        "Cover Sheet",
        "Summary",
        "Issues Overview",
        "Criterion details",
        "Criterion lists",
        "Reference",
        "AI agent data",
        "About this file",
    ]


def test_export_its_route(client: TestClient, seeded_db: tuple[object, object, int]) -> None:
    """The ITS technical review downloads as the team's own template, filled in."""
    db_path, _, scan_id = seeded_db
    _complete_evaluation(client, db_path, scan_id)
    resp = client.get(f"/api/scans/{scan_id}/export/its")
    assert resp.status_code == 200
    assert "spreadsheetml.sheet" in resp.headers["content-type"]
    assert f'filename="scan_{scan_id}.its.xlsx"' in resp.headers["content-disposition"]
    assert load_workbook(BytesIO(resp.content)).sheetnames == [
        "Coversheet",
        "Test Plan",
        "Summary",
        "Findings Issues",
        "Reference",
        "Reference Impact",
        # Added for the auto-fill and the Verified drop-down list.
        "Info links",
        "Criterion lists",
        "Verified choices",
    ]


@pytest.mark.parametrize("fmt", ("csv", "json", "jira", "markdown", "audit", "xlsx", "its"))
def test_incomplete_evaluation_export_requires_explicit_draft_acknowledgement(
    client: TestClient,
    seeded_db: tuple[object, object, int],
    fmt: str,
) -> None:
    _, _, scan_id = seeded_db

    response = client.get(f"/api/scans/{scan_id}/export/{fmt}")

    assert response.status_code == 409
    assert "expert evaluation is not completed" in response.json()["detail"]
    assert "draft=acknowledged" in response.json()["detail"]


@pytest.mark.parametrize("fmt", ("csv", "json", "jira", "markdown", "audit", "xlsx", "its"))
def test_acknowledged_draft_export_uses_draft_filename_and_visible_label(
    client: TestClient,
    seeded_db: tuple[object, object, int],
    fmt: str,
) -> None:
    _, _, scan_id = seeded_db

    response = client.get(
        f"/api/scans/{scan_id}/export/{fmt}",
        params={"draft": "acknowledged"},
    )

    assert response.status_code == 200, response.text
    assert f"scan_{scan_id}_DRAFT." in response.headers["content-disposition"]
    assert response.headers["x-axcess-export-state"] == "draft"
    if fmt in {"markdown", "audit"}:
        assert response.text.startswith("> **DRAFT, INCOMPLETE ACCESSIBILITY EVALUATION**")
        assert "do not treat it as a conformance determination" in response.text
    elif fmt == "json":
        notice = response.json()["export_notice"]
        assert notice["draft"] is True
        assert notice["evaluation_status"] == "draft"
        assert notice["label"] == "DRAFT, INCOMPLETE ACCESSIBILITY EVALUATION"
    elif fmt in {"xlsx", "its"}:
        workbook = load_workbook(BytesIO(response.content))
        assert workbook.sheetnames[0] == "DRAFT NOTICE"
        assert workbook["DRAFT NOTICE"]["A1"].value == (
            "DRAFT, INCOMPLETE ACCESSIBILITY EVALUATION"
        )
        assert workbook["DRAFT NOTICE"]["B3"].value == "draft"
    elif fmt == "csv":
        assert response.text.startswith("finding_kind,finding_id,")
        assert response.text.splitlines()[0].endswith(",Axcess export state")
        assert response.text.splitlines()[1].endswith(",DRAFT")
    else:
        assert response.text.startswith("Summary,Description,Priority,")
        rows = list(csv.reader(StringIO(response.text)))
        assert rows[0][-1] == "Axcess export state"
        assert all(row[-1] == "DRAFT" for row in rows[1:])


@pytest.mark.parametrize("draft_value", (None, "true", "Acknowledged", "ACKNOWLEDGED"))
def test_only_exact_draft_acknowledgement_parameter_unlocks_an_incomplete_export(
    client: TestClient,
    seeded_db: tuple[object, object, int],
    draft_value: str | None,
) -> None:
    _, _, scan_id = seeded_db
    params = {} if draft_value is None else {"draft": draft_value}

    response = client.get(
        f"/api/scans/{scan_id}/export/csv",
        params=params,
        headers={"X-Axcess-Acknowledge-Draft": "true"},
    )

    assert response.status_code == 409


def test_unreviewed_actionable_findings_block_final_but_allow_acknowledged_draft(
    client: TestClient,
    seeded_db: tuple[object, object, int],
) -> None:
    db_path, _, scan_id = seeded_db
    conn = connect(Path(db_path))
    try:
        page_id = int(
            conn.execute(
                "SELECT id FROM pages WHERE scan_id = ? ORDER BY id LIMIT 1", (scan_id,)
            ).fetchone()["id"]
        )
        repo.upsert_axe_violation(
            conn,
            page_id=page_id,
            scan_id=scan_id,
            rule_id="label",
            wcag_sc="1.3.1",
            wcag_scs="1.3.1,3.3.2",
            wcag_level="A",
            impact="serious",
            help="Form elements must have labels",
            help_url="https://dequeuniversity.com/rules/axe/4.10/label",
            target_selector="#email",
            failure_summary="Fix the missing label.",
            html_snippet='<input id="email">',
            target_hash="export-readiness-likely-barrier",
        )
    finally:
        conn.close()
    _complete_evaluation(
        client,
        db_path,
        scan_id,
        actionable_status=None,
    )

    final = client.get(f"/api/scans/{scan_id}/export/markdown")
    assert final.status_code == 409
    assert "actionable evidence" in final.json()["detail"]
    assert "unreviewed backing" in final.json()["detail"]
    assert "axe:label" in final.json()["detail"]

    draft = client.get(
        f"/api/scans/{scan_id}/export/markdown",
        params={"draft": "acknowledged"},
    )
    assert draft.status_code == 200
    assert f"scan_{scan_id}_DRAFT.md" in draft.headers["content-disposition"]
    assert draft.text.startswith("> **DRAFT, INCOMPLETE ACCESSIBILITY EVALUATION**")


@pytest.mark.parametrize(
    "reviewed_status", ("in_progress", "remediated", "accepted_risk", "false_positive")
)
def test_reviewed_actionable_findings_allow_final_export(
    client: TestClient,
    seeded_db: tuple[object, object, int],
    reviewed_status: str,
) -> None:
    db_path, _, scan_id = seeded_db
    _complete_evaluation(
        client,
        db_path,
        scan_id,
        actionable_status=reviewed_status,
    )

    response = client.get(f"/api/scans/{scan_id}/export/markdown")

    assert response.status_code == 200
    assert f'filename="scan_{scan_id}.md"' in response.headers["content-disposition"]
    assert "DRAFT" not in response.headers["content-disposition"]


def test_export_unknown_format_rejected(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    _, _, scan_id = seeded_db
    resp = client.get(f"/api/scans/{scan_id}/export/xml")
    assert resp.status_code == 400


def test_export_unknown_scan_returns_404(client: TestClient) -> None:
    resp = client.get("/api/scans/99999/export/csv")
    assert resp.status_code == 404


# The coding-agent fix brief (Asana 1220313732698508): a completed report
# only, served through the same export route and refusals as every format.


def test_export_fix_brief_route_serves_a_redacted_markdown_brief(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    db_path, _, scan_id = seeded_db
    _complete_evaluation(client, db_path, scan_id, actionable_status="in_progress")
    resp = client.get(f"/api/scans/{scan_id}/export/brief")
    assert resp.status_code == 200, resp.text
    assert "text/markdown" in resp.headers["content-type"]
    # Always the redacted hand-off copy, even without ``redact=true``.
    assert (
        f'filename="scan_{scan_id}_REDACTED.fix-brief.md"' in (resp.headers["content-disposition"])
    )
    assert resp.headers["x-axcess-export-redaction"] == "best-effort"
    assert "x-axcess-export-state" not in resp.headers
    body = resp.text
    assert body.startswith(f"# Fix brief for a coding agent: Report #{scan_id}\n")
    assert "REDACTED COPY" in body
    assert "```untrusted-data" in body
    # Links back to the app use the request's base URL.
    assert f"http://testserver/app/scans/{scan_id}/issues/" in body


def test_export_fix_brief_draft_needs_the_same_acknowledgement(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    _, _, scan_id = seeded_db
    assert client.get(f"/api/scans/{scan_id}/export/brief").status_code == 409
    resp = client.get(f"/api/scans/{scan_id}/export/brief", params={"draft": "acknowledged"})
    assert resp.status_code == 200
    assert resp.headers["x-axcess-export-state"] == "draft"
    assert f"scan_{scan_id}_DRAFT_REDACTED.fix-brief.md" in resp.headers["content-disposition"]
    assert resp.text.startswith("> **DRAFT, INCOMPLETE ACCESSIBILITY EVALUATION**")
    # Asking for redaction changes nothing: the brief is already redacted.
    redacted = client.get(
        f"/api/scans/{scan_id}/export/brief",
        params={"draft": "acknowledged", "redact": "true"},
    )
    assert redacted.status_code == 200
    assert redacted.text.count("REDACTED COPY") == 1


def test_export_fix_brief_of_a_deleted_or_unknown_scan_returns_404(
    client: TestClient, seeded_db: tuple[object, object, int]
) -> None:
    _, _, scan_id = seeded_db
    assert client.delete(f"/api/scans/{scan_id}").status_code == 200
    assert client.get(f"/api/scans/{scan_id}/export/brief").status_code == 404
    assert client.get("/api/scans/99999/export/brief").status_code == 404


def test_legacy_jinja_export_alias_is_gone(client: TestClient) -> None:
    """The old /scans/{id}/export/{fmt} Jinja alias was removed; only the
    /api/* route remains. The bare path now falls through to the SPA
    catch-all-less router and 404s."""
    _ = client
    resp = client.get("/scans/1/export/csv")
    assert resp.status_code == 404


@pytest.mark.parametrize("headless", [True, False])
async def test_login_handoff_starts_the_crawl_where_sign_in_landed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    headless: bool,
    migrate_db: Callable[[sqlite3.Connection], None],
) -> None:
    """The verified landing URL must reach the crawl as ``start_url``.

    ``enter_scan_mode`` reports where sign-in ended; the handoff used to throw
    that value away and crawl the pre-login seed, which for a login handoff is
    often the sign-in page itself. This pins the wiring: the browser half is
    faked, because the real
    path needs Chromium and a human at the keyboard, but the config handed to
    ``run_crawl`` is the thing that was wrong.
    """
    from audit.crawler.orchestrator import CrawlConfig, CrawlSummary
    from audit.db.schema import connect
    from audit.web import server as srv

    # The handoff writes the scan row itself once the crawl returns, so the
    # database has to be real even though the browser is not.
    db_path = tmp_path / "audit.db"
    schema_conn = connect(db_path)
    migrate_db(schema_conn)
    schema_conn.close()

    seed = "https://app.example.edu/"
    landed = "https://app.example.edu/dashboard/home"

    captured: dict[str, CrawlConfig] = {}

    async def _fake_run_crawl(conn, config, **kwargs):  # type: ignore[no-untyped-def]
        captured["config"] = config
        return CrawlSummary(scan_id=1, seed_url=config.seed_url)

    class _FakeSession:
        # The sign-in window is still open at the start.
        window_open = True

        async def start(self):  # type: ignore[no-untyped-def]
            return None

        def enter_scan_mode(self):  # type: ignore[no-untyped-def]
            return landed

        async def switch_to_headless(self, count):  # type: ignore[no-untyped-def]
            assert headless, "a visible scan must never transfer to headless"
            return tuple(SimpleNamespace() for _ in range(count))

        async def prepare_background_scan_pages(self, count):  # type: ignore[no-untyped-def]
            assert not headless
            return tuple(SimpleNamespace() for _ in range(count))

        async def discard_manual_auth_page(self):  # type: ignore[no-untyped-def]
            assert not headless

        def create_shared_js_fetcher(self, **kwargs):  # type: ignore[no-untyped-def]
            # The handoff reads the fetcher's tab pool (one signed-in tab per
            # worker); None means no pool, as for one worker.
            return SimpleNamespace(tab_pool=None)

        def create_authenticated_file_fetcher(self):  # type: ignore[no-untyped-def]
            # The document check's downloads go through the signed-in
            # browser (2026-11-16); this test never downloads one.
            return None

        async def close(self):  # type: ignore[no-untyped-def]
            return None

    monkeypatch.setattr(srv, "run_crawl", _fake_run_crawl)

    config = CrawlConfig(
        seed_url=seed,
        browser_headless=headless,
        alfa_enabled=False,
        image_extraction_enabled=False,
        vlm_enabled=False,
        semantic_enabled=False,
        workers=1,
    )
    run = srv._LocalLoginRun(scan_id=1, session=_FakeSession())

    await srv._run_local_login_background(db_path, tmp_path, config, run)

    assert "config" in captured, "the handoff never reached run_crawl"
    assert captured["config"].start_url == landed, (
        "the verified landing URL was discarded; the crawl restarts at the pre-login seed"
    )
    # Scope must not have moved with it.
    assert captured["config"].seed_url == seed
    assert captured["config"].browser_headless is headless
    assert run.browser_backgrounded is headless


def test_login_handoff_fails_when_every_page_was_a_sign_in_wall() -> None:
    """A scan of a login form must not be reported as a completed audit.

    This is the Peerceptiv failure. The crawl requested an application page,
    the server redirected it to sign-in because the session had not carried,
    the queue drained after the login page and the one link on it, and the
    run was filed as "completed" with two pages. The report described a login
    form while looking like evidence about the product.
    """
    from audit.crawler.orchestrator import CrawlSummary
    from audit.web import server as srv

    summary = CrawlSummary(
        scan_id=1,
        seed_url="https://app.example.edu/",
        pages_fetched=2,
        pages_auth_wall=2,
        pages_redirected=1,
        status="completed",
    )

    status, error = srv._local_login_completion(summary)

    assert status == "failed"
    assert error is not None
    assert "sign-in page" in error
    assert "redirected" in error


def test_login_handoff_still_completes_when_real_pages_were_scanned() -> None:
    """A sign-in page among application pages is normal, not a failure.

    An application commonly links to its own login page, and that page has
    accessibility problems worth reporting like any other.
    """
    from audit.crawler.orchestrator import CrawlSummary
    from audit.web import server as srv

    summary = CrawlSummary(
        scan_id=1,
        seed_url="https://app.example.edu/",
        pages_fetched=12,
        pages_auth_wall=1,
        status="completed",
    )

    status, error = srv._local_login_completion(summary)

    assert status == "completed"
    assert error is None


async def test_login_handoff_gives_its_fetcher_an_interaction_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    migrate_db: Callable[[sqlite3.Connection], None],
) -> None:
    """A login scan must actually operate the application's controls.

    Scan #15 is the symptom this pins: interaction_checks_enabled was true in
    the scan's own config and 358 pages were recorded as probed, yet zero DOM
    states were reached and the log held not one interaction.clicked line.
    The handoff built its own fetcher from the signed-in session rather than
    using the orchestrator's, and never passed it a probe — so the flag was
    on and there was nothing to run. Since 2026-12-04 the crawl builds the
    checks for both kinds of scan (``build_page_checks``) and hands them to
    the sign-in scan's ``signed_in_fetcher``; this fake crawl does the same.
    That copy had also drifted: it never passed the scan's wait for a page to
    go quiet, nor the keyboard check's limit.
    """
    import httpx

    from audit.crawler.orchestrator import CrawlConfig, CrawlSummary, build_page_checks
    from audit.db.schema import connect
    from audit.web import server as srv

    db_path = tmp_path / "audit.db"
    schema_conn = connect(db_path)
    migrate_db(schema_conn)
    schema_conn.close()

    captured: dict[str, object] = {}

    async def _fake_run_crawl(conn, config, **kwargs):  # type: ignore[no-untyped-def]
        async with httpx.AsyncClient() as client:
            checks = await build_page_checks(
                config, client, [], private=True, alfa_in_tab=config.js_enabled
            )
        kwargs["signed_in_fetcher"](checks)
        return CrawlSummary(scan_id=1, seed_url=config.seed_url)

    class _FakeSession:
        # The sign-in window is still open at the start.
        window_open = True

        async def start(self):  # type: ignore[no-untyped-def]
            return None

        def enter_scan_mode(self):  # type: ignore[no-untyped-def]
            return "https://app.example.edu/dashboard"

        async def switch_to_headless(self, count):  # type: ignore[no-untyped-def]
            return tuple(SimpleNamespace() for _ in range(count))

        def create_shared_js_fetcher(self, **kwargs):  # type: ignore[no-untyped-def]
            captured.update(kwargs)
            return SimpleNamespace(tab_pool=None)

        async def close(self):  # type: ignore[no-untyped-def]
            return None

    monkeypatch.setattr(srv, "run_crawl", _fake_run_crawl)

    config = CrawlConfig(
        seed_url="https://app.example.edu/",
        axe_enabled=True,
        interaction_checks_enabled=True,
        # Not this test's subject; its fake session has no file fetcher.
        linked_files_enabled=False,
        alfa_enabled=False,
        image_extraction_enabled=False,
        vlm_enabled=False,
        semantic_enabled=False,
        workers=1,
    )
    run = srv._LocalLoginRun(scan_id=1, session=_FakeSession())

    await srv._run_local_login_background(db_path, tmp_path, config, run)

    assert captured.get("interaction_probe") is not None, (
        "the login scan's fetcher has no interaction probe, so enabling interaction changes nothing"
    )
    # The same settings a public scan's fetcher gets.
    assert captured["idle_timeout_ms"] == config.js_idle_timeout_ms
    keyboard = captured["keyboard_probe"]
    assert keyboard is not None
    assert keyboard.max_focusable == config.keyboard_probe_max_focusable  # type: ignore[attr-defined]
    # Private: page details stay out of the log.
    assert keyboard.suppress_diagnostics is True  # type: ignore[attr-defined]


async def test_login_handoff_says_so_when_interaction_cannot_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    migrate_db: Callable[[sqlite3.Connection], None],
) -> None:
    """Choosing Alfa only leaves interaction enabled but inert — say so.

    The probe re-runs axe on each state a click reveals, so without an axe
    analyzer there is nothing to re-run. Failing silently here would repeat
    the defect this fix addresses: a scan reporting every page as probed
    while reaching zero states, with nothing to explain why. The crawl
    builds the checks for both kinds of scan since 2026-12-04; this fake
    crawl does the same.
    """
    import httpx

    from audit.crawler.orchestrator import CrawlConfig, CrawlSummary, build_page_checks
    from audit.db.schema import connect
    from audit.web import server as srv

    db_path = tmp_path / "audit.db"
    schema_conn = connect(db_path)
    migrate_db(schema_conn)
    schema_conn.close()

    captured: dict[str, object] = {}

    async def _fake_run_crawl(conn, config, **kwargs):  # type: ignore[no-untyped-def]
        async with httpx.AsyncClient() as client:
            checks = await build_page_checks(
                config, client, [], private=True, alfa_in_tab=config.js_enabled
            )
        kwargs["signed_in_fetcher"](checks)
        return CrawlSummary(scan_id=1, seed_url=config.seed_url)

    class _FakeSession:
        # The sign-in window is still open at the start.
        window_open = True

        async def start(self):  # type: ignore[no-untyped-def]
            return None

        def enter_scan_mode(self):  # type: ignore[no-untyped-def]
            return "https://app.example.edu/dashboard"

        async def switch_to_headless(self, count):  # type: ignore[no-untyped-def]
            return tuple(SimpleNamespace() for _ in range(count))

        def create_shared_js_fetcher(self, **kwargs):  # type: ignore[no-untyped-def]
            captured.update(kwargs)
            return SimpleNamespace(tab_pool=None)

        async def close(self):  # type: ignore[no-untyped-def]
            return None

    monkeypatch.setattr(srv, "run_crawl", _fake_run_crawl)

    config = CrawlConfig(
        seed_url="https://app.example.edu/",
        axe_enabled=False,  # "Siteimprove Alfa only"
        interaction_checks_enabled=True,
        # Not this test's subject; its fake session has no file fetcher.
        linked_files_enabled=False,
        alfa_enabled=False,
        image_extraction_enabled=False,
        vlm_enabled=False,
        semantic_enabled=False,
        workers=1,
    )
    run = srv._LocalLoginRun(scan_id=1, session=_FakeSession())

    await srv._run_local_login_background(db_path, tmp_path, config, run)

    # The fetcher was built, with no analyzer, so no probe — and the log
    # carries the reason (``build_page_checks``).
    assert "interaction_probe" in captured
    assert captured.get("interaction_probe") is None
    assert captured.get("axe_analyzer") is None


def test_stopping_a_scan_clears_its_queue_so_a_retry_starts_fresh(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """Stopping is not pausing.

    A stopped scan used to keep its leased jobs, so the next crawl of the same
    seed saw outstanding work, adopted the row, and flipped a report the
    operator had deliberately ended to completed. Emptying the queue is what
    makes the two tellable apart.
    """
    db_path, _, _ = seeded_db
    conn = connect(db_path)
    try:
        cur = conn.execute(
            "INSERT INTO scans (seed_url, status, page_count, finding_count, config_json) "
            "VALUES ('https://stop.example.test/', 'running', 5, 0, '{}')"
        )
        scan_id = int(cur.lastrowid or 0)
        # The five pages the row counts. Stopping now counts the saved pages
        # into the row in the same write, so the pages have to exist.
        for number in range(5):
            repo.upsert_page(
                conn,
                scan_id=scan_id,
                url_normalized=f"https://stop.example.test/{number}",
                status_code=200,
                title=f"Page {number}",
                render_mode="static",
                html_hash=f"{number}" * 64,
            )
        for state in ("pending", "leased"):
            conn.execute(
                "INSERT INTO jobs (kind, payload_json, state, dedupe_key) VALUES "
                "('fetch', ?, ?, ?)",
                (
                    json.dumps({"scan_id": scan_id, "url": "https://stop.example.test/x"}),
                    state,
                    f"{scan_id}:{state}",
                ),
            )
        conn.commit()
    finally:
        conn.close()

    assert client.post(f"/api/scans/{scan_id}/cancel").status_code == 200

    conn = connect(db_path)
    try:
        assert (
            conn.execute("SELECT status FROM scans WHERE id = ?", (scan_id,)).fetchone()[0]
            == "interrupted"
        )
        left = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE json_extract(payload_json, '$.scan_id') = ? "
            "AND state IN ('pending', 'leased')",
            (scan_id,),
        ).fetchone()[0]
        assert left == 0, "a stopped scan must leave no work for a later crawl to adopt"
        # What it did collect is untouched.
        assert (
            conn.execute("SELECT page_count FROM scans WHERE id = ?", (scan_id,)).fetchone()[0] == 5
        )
        assert (
            conn.execute("SELECT COUNT(*) FROM pages WHERE scan_id = ?", (scan_id,)).fetchone()[0]
            == 5
        )
    finally:
        conn.close()


def _running_scan_with_pages(db_path: Path, pages: int) -> int:
    """A running public scan whose row still says 0 pages, with ``pages`` saved."""
    conn = connect(db_path)
    try:
        cur = conn.execute(
            "INSERT INTO scans (seed_url, status, page_count, finding_count, config_json) "
            "VALUES ('https://live.example.test/', 'running', 0, 0, '{}')"
        )
        scan_id = int(cur.lastrowid or 0)
        for number in range(pages):
            repo.upsert_page(
                conn,
                scan_id=scan_id,
                url_normalized=f"https://live.example.test/{number}",
                status_code=200,
                title=f"Page {number}",
                render_mode="static",
                html_hash=f"{number}" * 64,
            )
        conn.commit()
        return scan_id
    finally:
        conn.close()


def test_stopping_a_scan_counts_its_saved_pages_at_once(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """Stop writes the page count with the status, not 15 seconds later.

    The crawl wrote ``page_count`` only when its task wound down. Until then
    the row said "interrupted, 0 pages", and the stopped-scan page said "No
    report was produced" over three saved pages.
    """
    db_path, _, _ = seeded_db
    scan_id = _running_scan_with_pages(db_path, 3)

    assert client.post(f"/api/scans/{scan_id}/cancel").status_code == 200

    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT status, page_count FROM scans WHERE id = ?", (scan_id,)
        ).fetchone()
    finally:
        conn.close()
    assert (row["status"], row["page_count"]) == ("interrupted", 3)
    body = client.get(f"/api/scans/{scan_id}").json()
    assert (body["status"], body["page_count"]) == ("interrupted", 3)


@pytest.mark.parametrize("status", ["running", "interrupted", "failed"])
def test_scan_detail_counts_saved_pages_live_until_the_scan_completes(
    client: TestClient, seeded_db: tuple[Path, Path, int], status: str
) -> None:
    db_path, _, _ = seeded_db
    scan_id = _running_scan_with_pages(db_path, 4)
    with connect(db_path) as conn:
        conn.execute("UPDATE scans SET status = ? WHERE id = ?", (status, scan_id))

    assert client.get(f"/api/scans/{scan_id}").json()["page_count"] == 4


def test_scan_detail_keeps_a_completed_scans_stored_page_count(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """A completed report is not recounted: its row is the record."""
    db_path, _, _ = seeded_db
    scan_id = _running_scan_with_pages(db_path, 4)
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE scans SET status = 'completed', page_count = 2 WHERE id = ?", (scan_id,)
        )

    assert client.get(f"/api/scans/{scan_id}").json()["page_count"] == 2


# ---------------------------------------------------------------------------
# WCAG version per scan: 2.1 by default, 2.2 on request, nothing else.
# ---------------------------------------------------------------------------


def _post_scan_capturing_config(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, **fields: object
) -> tuple[int, dict[str, object]]:
    from audit.web import server as _server

    captured: dict[str, object] = {}

    async def _capture(db_path, config):  # type: ignore[no-untyped-def]
        captured["config"] = config

    monkeypatch.setattr(_server, "_run_background_crawl", _capture)
    resp = client.post(
        "/api/scans",
        json={"url": "https://example.test/docs", "max_pages": 1, **fields},
    )
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(asyncio.sleep(0.05))
    finally:
        loop.close()
    return resp.status_code, captured


@pytest.mark.parametrize(("fields", "expected"), [({}, "2.1"), ({"wcag_version": "2.2"}, "2.2")])
def test_api_create_scan_passes_the_wcag_version(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    fields: dict[str, object],
    expected: str,
) -> None:
    status, captured = _post_scan_capturing_config(client, monkeypatch, **fields)
    assert status == 201
    config = captured["config"]
    assert getattr(config, "wcag_version", None) == expected


@pytest.mark.parametrize("bad", ["3.0", "2.0", "", 2.2, None])
def test_api_create_scan_rejects_an_unknown_wcag_version(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, bad: object
) -> None:
    status, captured = _post_scan_capturing_config(client, monkeypatch, wcag_version=bad)
    assert status == 422
    assert "config" not in captured


def _local_login_post(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, **fields: object
) -> tuple[int, dict[str, object]]:
    from audit.web import server

    db_path, blob_dir, _ = seeded_db
    captured: dict[str, object] = {}

    async def _no_browser_run(
        _db_path: object, _blob_dir: object, config: object, _run: object
    ) -> None:
        captured["config"] = config

    monkeypatch.setattr(server, "_run_local_login_background", _no_browser_run)
    monkeypatch.setattr(server, "ManualAuthenticationSession", FakeSignInSession)
    app = server.create_app(db_path=db_path, blob_dir=blob_dir)
    with TestClient(
        app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 45678)
    ) as local_client:
        response = local_client.post(
            "/api/local-login-scans",
            headers={"origin": "http://127.0.0.1:8765"},
            json={
                "seed_url": "https://app.example.test/secure/",
                "approved_auth_origins": [],
                "authorization_acknowledged": True,
                **fields,
            },
        )
        if response.status_code == 201:
            # The config reaches the crawl when the sign-in scan starts.
            sign_in_id = response.json()["sign_in_id"]
            wait_for_sign_in(local_client, sign_in_id)
            assert start_sign_in_scan(local_client, sign_in_id).status_code == 201
    return response.status_code, captured


def test_local_login_scan_defaults_to_wcag_21(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    status, captured = _local_login_post(seeded_db, monkeypatch)
    assert status == 201
    assert getattr(captured["config"], "wcag_version", None) == "2.1"


def test_local_login_scan_defaults_to_four_tabs_and_accepts_eight(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One signed-in tab per worker; four by default, at most eight."""
    status, captured = _local_login_post(seeded_db, monkeypatch)
    assert status == 201
    assert captured["config"].workers == 4
    assert captured["config"].concurrency_per_host == 4
    status, captured = _local_login_post(seeded_db, monkeypatch, workers=8)
    assert status == 201
    assert captured["config"].workers == 8


def test_scan_detail_carries_the_scan_note(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    assert client.get(f"/api/scans/{scan_id}").json()["scan_note"] is None
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE scans SET scan_note = 'Went back to one tab.' WHERE id = ?", (scan_id,)
        )
    assert client.get(f"/api/scans/{scan_id}").json()["scan_note"] == "Went back to one tab."


@pytest.mark.parametrize("bad", ["3.0", "2.0", 2.1, None])
def test_local_login_scan_rejects_an_unknown_wcag_version(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, bad: object
) -> None:
    status, captured = _local_login_post(seeded_db, monkeypatch, wcag_version=bad)
    assert status == 422
    assert "config" not in captured


def test_scan_detail_reports_an_old_scan_as_wcag_22(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """The seeded scan predates the setting, so it ran, and reports, 2.2."""
    _, _, scan_id = seeded_db
    body = client.get(f"/api/scans/{scan_id}").json()
    assert body["wcag_version"] == "2.2"
    axe = next(method for method in body["methods_used"] if method["key"] == "axe")
    assert axe["label"].startswith("Rule check (axe), WCAG 2.2 ")


def test_scan_detail_reports_the_chosen_wcag_version(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE scans SET config_json = ? WHERE id = ?",
            ('{"axe_level": "AA", "wcag_version": "2.1"}', scan_id),
        )
    body = client.get(f"/api/scans/{scan_id}").json()
    assert body["wcag_version"] == "2.1"
    axe = next(method for method in body["methods_used"] if method["key"] == "axe")
    assert axe["label"] == "Rule check (axe), WCAG 2.1 Level AA"


# ---------------------------------------------------------------------------
# Sign-in before the scan: no scan row until "I'm signed in, start scan".


def _scan_count(db_path: Path) -> int:
    with connect(db_path) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM scans").fetchone()[0])


def _sign_in_app(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> tuple[object, list[tuple[object, object]]]:
    """An app with the fake sign-in browser and a crawl that only records itself."""
    from audit.web import server

    db_path, blob_dir, _ = seeded_db
    runs: list[tuple[object, object]] = []

    async def _recorded_run(_db: object, _blobs: object, config: object, run: object) -> None:
        runs.append((config, run))

    monkeypatch.setattr(server, "_run_local_login_background", _recorded_run)
    return server.create_app(db_path=db_path, blob_dir=blob_dir), runs


def test_a_sign_in_makes_no_scan_row_and_no_report(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    db_path, _, _ = seeded_db
    before = _scan_count(db_path)
    app, runs = _sign_in_app(seeded_db, monkeypatch)
    with local_client(app) as client:
        state = open_sign_in(client)
        scans = client.get("/api/scans").json()
        current = client.get("/api/local-sign-ins/current").json()

    assert _scan_count(db_path) == before
    assert len(scans) == before, "Reports listed a sign-in that is not a scan"
    assert runs == []
    assert state["site"] == "app.example.test"
    assert state["window_open"] is True
    assert state["forget_in_seconds"] is None
    assert state["keep_minutes"] == 30
    assert state["settings"]["url"] == "https://app.example.test/secure/"
    assert current["sign_in"]["sign_in_id"] == state["sign_in_id"]
    # Nothing the browser holds reaches the page.
    assert set(state) == {
        "sign_in_id",
        "status",
        "site",
        "window_open",
        "error",
        "keep_minutes",
        "forget_in_seconds",
        "already_waiting",
        "settings",
        # The Google step's state, None without "Sign in to Google for
        # Google files" (2026-11-26); never session data.
        "google",
        # The report a Continue scan adds to; None for a new sign-in scan.
        "continues_report",
    }
    assert state["google"] is None
    assert state["continues_report"] is None


def test_starting_creates_the_scan_row_and_starts_the_crawl(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    db_path, _, _ = seeded_db
    before = _scan_count(db_path)
    app, runs = _sign_in_app(seeded_db, monkeypatch)
    with local_client(app) as client:
        state = open_sign_in(client)
        started = start_sign_in_scan(client, state["sign_in_id"])
        after_start = client.get("/api/local-sign-ins/current").json()
        scan_status = client.get(f"/api/local-login-scans/{started.json()['scan_id']}")

    assert started.status_code == 201, started.text
    scan_id = started.json()["scan_id"]
    assert started.json()["status"] == "verifying_authentication"
    assert _scan_count(db_path) == before + 1
    with connect(db_path) as conn:
        row = conn.execute("SELECT status, seed_url FROM scans WHERE id = ?", (scan_id,)).fetchone()
    assert row["status"] == "running"
    assert row["seed_url"] == "https://app.example.test/secure/"
    assert len(runs) == 1
    config, run = runs[0]
    assert getattr(config, "scan_id", None) == scan_id
    # The scan uses the very session the person signed in with.
    assert getattr(run, "session", None) is fake_sign_in.instances[0]
    assert not fake_sign_in.instances[0].closed
    # The sign-in has become the scan; none is waiting any more.
    assert after_start == {"sign_in": None}
    assert scan_status.json()["status"] == "verifying_authentication"


def test_start_waits_for_the_sign_in_window(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    db_path, _, _ = seeded_db
    before = _scan_count(db_path)
    app, _runs = _sign_in_app(seeded_db, monkeypatch)
    with local_client(app) as client:
        state = open_sign_in(client)
        registry = app.state.local_sign_ins  # type: ignore[attr-defined]
        pending = registry.get(state["sign_in_id"])
        pending.status = "opening_browser"
        refused = start_sign_in_scan(client, state["sign_in_id"])

    assert refused.status_code == 409
    assert "Wait for the sign-in window" in refused.json()["detail"]
    assert _scan_count(db_path) == before


def test_cancel_closes_the_window_erases_the_sign_in_and_records_nothing(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    db_path, _, _ = seeded_db
    before = _scan_count(db_path)
    app, runs = _sign_in_app(seeded_db, monkeypatch)
    with local_client(app) as client:
        state = open_sign_in(client)
        sign_in_id = state["sign_in_id"]
        cancelled = client.post(f"/api/local-sign-ins/{sign_in_id}/cancel", headers=LOCAL_ORIGIN)
        polled = client.get(f"/api/local-sign-ins/{sign_in_id}").json()
        current = client.get("/api/local-sign-ins/current").json()
        start = start_sign_in_scan(client, sign_in_id)

    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    session = fake_sign_in.instances[0]
    assert session.closed and session.kept is None
    # Only the reason is left, for the page that asks: no site, no settings.
    assert polled["status"] == "cancelled"
    assert polled["site"] is None and polled["settings"] is None
    assert current == {"sign_in": None}
    assert start.status_code == 404
    assert _scan_count(db_path) == before
    assert runs == []


def test_closing_the_window_keeps_the_sign_in_and_reopen_restores_it(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    app, _runs = _sign_in_app(seeded_db, monkeypatch)
    with local_client(app) as client:
        state = open_sign_in(client)
        sign_in_id = state["sign_in_id"]
        session = fake_sign_in.instances[0]
        session.close_window()
        closed = client.get(f"/api/local-sign-ins/{sign_in_id}").json()
        kept_while_closed = not session.closed and session.kept is not None
        reopened = client.post(f"/api/local-sign-ins/{sign_in_id}/reopen", headers=LOCAL_ORIGIN)
        again = client.post(f"/api/local-sign-ins/{sign_in_id}/reopen", headers=LOCAL_ORIGIN)

    assert closed["status"] == "awaiting_authentication"
    assert closed["window_open"] is False
    assert closed["forget_in_seconds"] == 30 * 60
    assert kept_while_closed
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["window_open"] is True
    assert reopened.json()["forget_in_seconds"] is None
    assert session.reopened == 1
    # An open window is not opened twice.
    assert again.status_code == 409
    assert session.reopened == 1


def test_start_still_works_after_the_window_closed(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    app, runs = _sign_in_app(seeded_db, monkeypatch)
    with local_client(app) as client:
        state = open_sign_in(client)
        fake_sign_in.instances[0].close_window()
        client.get(f"/api/local-sign-ins/{state['sign_in_id']}")
        started = start_sign_in_scan(client, state["sign_in_id"])

    assert started.status_code == 201, started.text
    assert len(runs) == 1


def test_a_sign_in_is_forgotten_thirty_minutes_after_its_window_closed(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    db_path, _, _ = seeded_db
    before = _scan_count(db_path)
    app, _runs = _sign_in_app(seeded_db, monkeypatch)
    now = [5000.0]
    app.state.local_sign_ins.clock = lambda: now[0]  # type: ignore[attr-defined]
    with local_client(app) as client:
        state = open_sign_in(client)
        sign_in_id = state["sign_in_id"]
        # The clock does not run while the window is open.
        now[0] += 3 * 60 * 60
        assert client.get(f"/api/local-sign-ins/{sign_in_id}").json()["window_open"] is True
        fake_sign_in.instances[0].close_window()
        assert client.get(f"/api/local-sign-ins/{sign_in_id}").json()["forget_in_seconds"] == 1800
        now[0] += 30 * 60 - 1
        still = client.get(f"/api/local-sign-ins/{sign_in_id}").json()
        now[0] += 1
        expired = client.get(f"/api/local-sign-ins/{sign_in_id}").json()
        current = client.get("/api/local-sign-ins/current").json()
        start = start_sign_in_scan(client, sign_in_id)

    assert still["status"] == "awaiting_authentication"
    assert still["forget_in_seconds"] == 1
    assert expired["status"] == "expired"
    assert expired["site"] is None and expired["settings"] is None
    session = fake_sign_in.instances[0]
    assert session.closed and session.kept is None
    assert current == {"sign_in": None}
    assert start.status_code == 404
    assert "30 minutes" in start.json()["detail"]
    assert _scan_count(db_path) == before


def test_a_second_sign_in_returns_the_one_waiting(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    app, _runs = _sign_in_app(seeded_db, monkeypatch)
    with local_client(app) as client:
        first = open_sign_in(client)
        second = client.post(
            "/api/local-login-scans",
            headers=LOCAL_ORIGIN,
            json={**SIGN_IN_BODY, "seed_url": "https://other.example.test/"},
        )

    assert second.status_code == 200
    assert second.json()["sign_in_id"] == first["sign_in_id"]
    assert second.json()["already_waiting"] is True
    assert second.json()["site"] == "app.example.test"
    assert len(fake_sign_in.instances) == 1, "a second browser was opened"


def test_start_is_refused_while_another_scan_runs_and_the_sign_in_is_kept(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    from audit.web import server

    db_path, _, _ = seeded_db

    async def _long_crawl(_db: object, _config: object) -> None:
        await asyncio.sleep(3600)

    monkeypatch.setattr(server, "_run_background_crawl", _long_crawl)
    app, runs = _sign_in_app(seeded_db, monkeypatch)
    with local_client(app) as client:
        state = open_sign_in(client)
        public = client.post("/api/scans", json={"url": "https://public.example.test/"})
        before = _scan_count(db_path)
        refused = start_sign_in_scan(client, state["sign_in_id"])
        kept = client.get(f"/api/local-sign-ins/{state['sign_in_id']}").json()
        session_open = not fake_sign_in.instances[0].closed

    assert public.status_code == 201
    assert refused.status_code == 409
    assert refused.json()["error"] == (
        "A scan is already running. A scan that uses a sign-in does not wait in line. "
        "Axcess has kept your sign-in, so you can start this scan when that scan finishes."
    )
    assert refused.json()["running_scan_id"] == public.json()["scan_id"]
    assert kept["status"] == "awaiting_authentication"
    assert session_open
    assert _scan_count(db_path) == before
    assert runs == []


def test_a_waiting_sign_in_does_not_block_a_public_scan(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    from audit.web import server

    started: list[object] = []

    async def _recorded_crawl(_db: object, config: object) -> None:
        started.append(config)

    monkeypatch.setattr(server, "_run_background_crawl", _recorded_crawl)
    app, _runs = _sign_in_app(seeded_db, monkeypatch)
    with local_client(app) as client:
        state = open_sign_in(client)
        public = client.post("/api/scans", json={"url": "https://public.example.test/"})
        kept = client.get(f"/api/local-sign-ins/{state['sign_in_id']}").json()

    assert public.status_code == 201, public.text
    assert len(started) == 1
    assert kept["status"] == "awaiting_authentication"


def test_a_window_that_cannot_open_ends_the_sign_in_without_a_trace(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    db_path, _, _ = seeded_db
    before = _scan_count(db_path)
    fake_sign_in.fail_start = True
    app, _runs = _sign_in_app(seeded_db, monkeypatch)
    with local_client(app) as client:
        created = client.post("/api/local-login-scans", headers=LOCAL_ORIGIN, json=SIGN_IN_BODY)
        failed = wait_for_sign_in(client, created.json()["sign_in_id"], status="failed")

    assert failed["status"] == "failed"
    assert "could not open the sign-in window" in failed["error"]
    assert "private.example.test" not in failed["error"]
    assert fake_sign_in.instances[0].closed
    assert _scan_count(db_path) == before


def test_sign_in_routes_are_only_for_this_computer(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    from audit.web import server

    db_path, blob_dir, _ = seeded_db
    app = server.create_app(db_path=db_path, blob_dir=blob_dir)
    with local_client(app) as client:
        sign_in_id = open_sign_in(client)["sign_in_id"]
    with TestClient(app) as remote:
        responses = [
            remote.get("/api/local-sign-ins/current"),
            remote.get(f"/api/local-sign-ins/{sign_in_id}"),
            remote.post(f"/api/local-sign-ins/{sign_in_id}/start"),
            remote.post(f"/api/local-sign-ins/{sign_in_id}/reopen"),
            remote.post(f"/api/local-sign-ins/{sign_in_id}/cancel"),
        ]
    assert [response.status_code for response in responses] == [403] * 5


def test_an_unknown_sign_in_is_not_found(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    app, _runs = _sign_in_app(seeded_db, monkeypatch)
    with local_client(app) as client:
        open_sign_in(client)
        missing = client.get("/api/local-sign-ins/AAAAAAAAAAAAAAAAAAAAAA")
        malformed = client.get("/api/local-sign-ins/not a real id")

    assert missing.status_code == 404
    assert malformed.status_code == 404


def test_quitting_axcess_ends_a_waiting_sign_in(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, fake_sign_in: type
) -> None:
    app, _runs = _sign_in_app(seeded_db, monkeypatch)
    with local_client(app) as client:
        open_sign_in(client)
    # Leaving the client's context runs the app's shutdown.
    session = fake_sign_in.instances[0]
    assert session.closed and session.kept is None
    assert app.state.local_sign_ins.current() is None  # type: ignore[attr-defined]


@pytest.mark.parametrize("skip", [False, True])
def test_a_sign_in_scan_checks_documents_only_through_the_signed_in_browser(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch, skip: bool
) -> None:
    """The document check is a sign-in setting too (2026-11-16): on unless
    turned off, marked as signed in, so the crawl downloads its PDFs only
    through the signed-in browser and refuses to start the check without
    it."""
    from audit.crawler.orchestrator import _linked_files_on

    config, _ = _sign_in_config(seeded_db, monkeypatch, {"skip_documents": skip})
    assert config.documents_signed_in is True  # type: ignore[attr-defined]
    assert config.linked_files_enabled is (not skip)  # type: ignore[attr-defined]
    assert _linked_files_on(config) is (not skip)  # type: ignore[arg-type]
