"""A stored scan's settings, read back for New scan (``audit.web.scan_settings``).

The snapshot is how a failed or stopped scan is started again without
re-entering every setting. These tests pin the two things that matter: every
form setting survives the trip through ``config_json``, and nothing that is
not a form setting (credentials, session state, the post-sign-in landing URL,
the user agent string) can come back out.
"""

from __future__ import annotations

import json
import math
from typing import Any

import pytest

from audit.config import Settings
from audit.crawler.orchestrator import CrawlConfig, config_json_for_scan
from audit.scan_defaults import SCAN_DEFAULTS, SIGN_IN_DEFAULTS
from audit.wcag_version import DEFAULT_WCAG_VERSION
from audit.web import server, start_address
from audit.web.scan_settings import (
    MAX_DEPTH,
    MAX_DOCUMENTS,
    PUBLIC_MAX_PAGES,
    ScanFormSettings,
    limit_refusal,
    new_scan_form,
    snapshot_from_config,
    strip_userinfo,
)

# Every field set away from its default, so a dropped or inverted mapping
# cannot pass by landing on the default.
_CUSTOM_FORM: dict[str, Any] = {
    "url": "https://example.test/section/",
    # Only for an address with wildcards (start_address); empty otherwise.
    "start_at": "",
    "search": None,
    "max_pages": 300,
    "all_pages": False,
    "max_depth": 3,
    "rps": 1.5,
    "workers": 4,
    "include_subdomain": True,
    "whole_host": True,
    "ignore_robots": True,
    "skip_ocr": False,
    "skip_vlm": False,
    "static_only": False,
    "show_browser": True,
    # "Open but minimized": only with show_browser, which is on here.
    "minimize_browser": True,
    "scan_engine": "both",
    "skip_interaction": True,
    # Only with Click-Through, which is off here, so it reads back off;
    # test_letting_buttons_send_needs_click_through sets it.
    "let_buttons_send": False,
    "skip_keyboard": True,
    "skip_responsive": True,
    "skip_semantic": False,
    "skip_focus": True,
    "skip_markup": True,
    "skip_documents": True,
    # Only with the document check, which is off here, so it reads back off;
    # test_google_sign_in_round_trips_with_the_document_check sets it.
    "google_sign_in": False,
    "max_documents": 50,
    "all_documents": False,
    "skip_visual": False,
    "skip_forms": False,
    "send_empty_forms": True,
    "skip_rendered_storage": True,
    "axe_level": "AAA",
    "wcag_version": "2.2",
    "user_agent_choice": "safari_mac",
    # Never sent back: the form fills in a listed browser's string itself.
    "user_agent": "",
}

_SAFARI = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/27.2 Safari/605.1.15"
)


def _round_trip(form: dict[str, Any]) -> dict[str, Any]:
    # What the form posts: the chosen browser's string rides along.
    if form.get("user_agent_choice", "axcess") != "axcess":
        form = {**form, "user_agent": _SAFARI}
    config = server.build_crawl_config(form, Settings())
    snapshot = snapshot_from_config(
        scan_id=7, seed_url=form["url"], config_json=config_json_for_scan(config)
    )
    assert snapshot.scan_id == 7
    assert snapshot.mode == "public"
    return snapshot.settings.model_dump(mode="json")


def test_every_public_form_setting_round_trips() -> None:
    assert _round_trip(_CUSTOM_FORM) == _CUSTOM_FORM


def test_the_browser_name_is_stored_but_only_its_choice_comes_back() -> None:
    config = server.build_crawl_config({**_CUSTOM_FORM, "user_agent": _SAFARI}, Settings())
    stored = json.loads(config_json_for_scan(config))
    assert (stored["user_agent"], stored["user_agent_choice"]) == (_SAFARI, "safari_mac")
    snapshot = snapshot_from_config(
        scan_id=7, seed_url=_CUSTOM_FORM["url"], config_json=config_json_for_scan(config)
    )
    assert "Safari/605" not in snapshot.model_dump_json()


def test_the_form_defaults_round_trip() -> None:
    defaults = {**_CUSTOM_FORM, **SCAN_DEFAULTS, "user_agent_choice": "axcess"}
    assert _round_trip(defaults) == defaults


def test_no_page_limit_round_trips_and_keeps_the_form_value() -> None:
    """ "Scan every page it finds" is stored as a null limit.

    The server builds the form with no max_pages; the snapshot turns it back
    into the switch, with the form's default in the box it leaves off.
    """
    config = server.build_crawl_config({**_CUSTOM_FORM, "max_pages": None}, Settings())
    assert config.max_pages is None
    assert json.loads(config_json_for_scan(config))["max_pages"] is None
    settings = _round_trip({**_CUSTOM_FORM, "max_pages": None})
    assert settings == {**_CUSTOM_FORM, "all_pages": True, "max_pages": 2500}


def test_pages_at_once_is_also_the_per_site_fetch_limit() -> None:
    """32 workers fetch 32 pages at once; the host limit used to stay at 2."""
    config = server.build_crawl_config({**_CUSTOM_FORM, "workers": 32}, Settings())
    assert (config.workers, config.concurrency_per_host) == (32, 32)


def test_an_older_scan_without_a_limit_key_had_a_limit() -> None:
    snapshot = snapshot_from_config(
        scan_id=3, seed_url="https://old.example.test/", config_json="{}"
    )
    assert snapshot.settings.all_pages is False
    assert snapshot.settings.max_pages == 2500


def test_an_old_report_without_the_form_setting_never_presses_submit() -> None:
    """The form error check presses submit buttons. A report from before the
    check existed recorded no choice, so running it again leaves the check off.
    A new scan gets New scan's default (``SCAN_DEFAULTS``)."""
    form = {k: v for k, v in _CUSTOM_FORM.items() if k not in {"skip_forms", "send_empty_forms"}}
    assert server.build_crawl_config(form, Settings()).form_error_checks_enabled is False
    assert server.build_crawl_config(_CUSTOM_FORM, Settings()).form_error_checks_enabled is True
    old = snapshot_from_config(scan_id=3, seed_url="https://old.example.test/", config_json="{}")
    assert old.settings.skip_forms is True
    # Nor does it ever send a form: that needs its own yes, and the check on.
    assert server.build_crawl_config(form, Settings()).form_send_empty_forms is False
    assert old.settings.send_empty_forms is False
    assert server.build_crawl_config(_CUSTOM_FORM, Settings()).form_send_empty_forms is True
    check_off = {**_CUSTOM_FORM, "skip_forms": True}
    assert server.build_crawl_config(check_off, Settings()).form_send_empty_forms is False


def test_fast_crawl_with_alfa_round_trips() -> None:
    form = {**_CUSTOM_FORM, "static_only": True, "scan_engine": "alfa", "skip_interaction": True}
    assert _round_trip(form) == form


def test_letting_buttons_send_needs_click_through() -> None:
    form = {
        **_CUSTOM_FORM,
        "skip_interaction": False,
        "static_only": False,
        "let_buttons_send": True,
    }
    assert _round_trip(form) == form
    assert _round_trip({**form, "skip_interaction": True})["let_buttons_send"] is False
    # Never a default, and never on for a caller or a report that says nothing.
    assert SCAN_DEFAULTS["let_buttons_send"] is False
    unsaid = {k: v for k, v in form.items() if k != "let_buttons_send"}
    assert server.build_crawl_config(unsaid, Settings()).interaction_sends is False


def test_google_sign_in_round_trips_with_the_document_check() -> None:
    """On, it is kept with the scan's settings (2026-11-26), so "Edit
    settings and retry" puts the switch back; the sign-in itself never is."""
    form = {**_CUSTOM_FORM, "skip_documents": False, "google_sign_in": True}
    assert _round_trip(form) == form
    # Without the document check it would do nothing, so it is off.
    assert _round_trip({**form, "skip_documents": True})["google_sign_in"] is False


def test_a_minimized_browser_round_trips_only_with_a_shown_one() -> None:
    """ "Open but minimized" is ``show_browser`` with ``minimize_browser``.

    Without ``show_browser`` the browser is hidden (headless), so there is no
    window to minimize: it is stored, and read back, off.
    """
    config = server.build_crawl_config(_CUSTOM_FORM, Settings())
    assert (config.browser_headless, config.browser_minimized) == (False, True)
    hidden = {**_CUSTOM_FORM, "show_browser": False}
    config = server.build_crawl_config(hidden, Settings())
    assert (config.browser_headless, config.browser_minimized) == (True, False)
    assert _round_trip(hidden)["minimize_browser"] is False


def test_an_older_scan_without_the_minimize_key_was_not_minimized() -> None:
    snapshot = snapshot_from_config(
        scan_id=3,
        seed_url="https://old.example.test/",
        config_json='{"browser_headless": false}',
    )
    assert snapshot.settings.show_browser is True
    assert snapshot.settings.minimize_browser is False


@pytest.mark.parametrize(
    ("address", "start_at", "shown_start_at"),
    [
        ("https://*.bus.umich.edu/", "", ""),
        ("https://bus*.umich.edu/", "business.umich.edu", "https://business.umich.edu/"),
    ],
)
def test_an_address_with_wildcards_round_trips(
    address: str, start_at: str, shown_start_at: str
) -> None:
    # "Scan again" shows the address as typed, not where the scan began.
    start = start_address.read_start_address(address, start_at)
    config = start_address.with_start(
        server.build_crawl_config({**_CUSTOM_FORM, "url": address}, Settings()), start
    )
    snapshot = snapshot_from_config(
        scan_id=8, seed_url=config.seed_url, config_json=config_json_for_scan(config)
    )
    assert snapshot.settings.url == address
    assert snapshot.settings.start_at == shown_start_at


def test_snapshot_fields_are_exactly_the_form_fields() -> None:
    # The TypeScript NewScanPayload; a field added there without a mapping
    # here (or the other way round) fails.
    assert set(ScanFormSettings.model_fields) == set(_CUSTOM_FORM)


def test_login_scan_reads_as_login_and_drops_session_details() -> None:
    config = CrawlConfig(
        seed_url="https://app.example.test/courses/",
        # Where sign-in landed: single-use codes can ride in it.
        start_url="https://app.example.test/courses/?code=one-time-sso-code",
        user_agent="AxcessTestAgent/1.0",
        browser_only=True,
        js_eager=True,
        resumable=False,
        ignore_robots=True,
        semantic_enabled=False,
        visual_checks_enabled=False,
        workers=2,
        rps=1.0,
    )
    snapshot = snapshot_from_config(
        scan_id=3, seed_url=config.seed_url, config_json=config_json_for_scan(config)
    )
    assert snapshot.mode == "login"
    assert snapshot.settings.url == "https://app.example.test/courses/"
    assert snapshot.settings.workers == 2
    dumped = snapshot.model_dump_json()
    assert "one-time-sso-code" not in dumped
    assert "AxcessTestAgent" not in dumped
    assert "start_url" not in dumped


def test_unknown_config_keys_never_reach_the_snapshot() -> None:
    secrets = {
        "password": "hunter2-password",
        "cookies": [{"name": "session", "value": "cookie-secret-value"}],
        "storage_state": {"origins": [{"localStorage": "storage-secret-value"}]},
        "authorization": "Bearer token-secret-value",
        "session_token": "session-secret-value",
    }
    config_json = json.dumps({"max_pages": 40, **secrets})
    snapshot = snapshot_from_config(
        scan_id=1, seed_url="https://example.test/", config_json=config_json
    )
    dumped = snapshot.model_dump_json()
    for needle in (
        "hunter2-password",
        "cookie-secret-value",
        "storage-secret-value",
        "token-secret-value",
        "session-secret-value",
    ):
        assert needle not in dumped
    assert snapshot.settings.max_pages == 40


def test_credentials_in_the_address_are_removed() -> None:
    snapshot = snapshot_from_config(
        scan_id=1,
        seed_url="https://alice:hunter2@example.test/a/?page=2",
        config_json="{}",
    )
    assert snapshot.settings.url == "https://example.test/a/?page=2"
    assert "hunter2" not in snapshot.model_dump_json()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://example.test/", "https://example.test/"),
        ("https://user@example.test:8443/x", "https://example.test:8443/x"),
        ("https://u:p@ss@example.test/", "https://example.test/"),
        # urlsplit raises on these; the credentials must still go.
        ("http://user:pw@[::1/x", "http://[::1/x"),
        ("https://user:pw@exa]mple.test/a@b", "https://exa]mple.test/a@b"),
    ],
)
def test_strip_userinfo(raw: str, expected: str) -> None:
    assert strip_userinfo(raw) == expected


@pytest.mark.parametrize("config_json", ["{}", None, "not json", "[1, 2]", '{"max_pages": "lots"}'])
def test_an_old_or_unreadable_config_falls_back_to_form_defaults(
    config_json: str | None,
) -> None:
    snapshot = snapshot_from_config(
        scan_id=1, seed_url="https://example.test/", config_json=config_json
    )
    settings = snapshot.settings
    assert snapshot.mode == "public"
    assert (settings.max_pages, settings.max_depth, settings.rps, settings.workers) == (
        2500,
        10,
        2.0,
        8,
    )
    assert settings.scan_engine == "axe"
    assert settings.whole_host is False
    # A stored scan without a version ran 2.2; the snapshot says what ran.
    assert settings.wcag_version == "2.2"


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({}, None),
        ({"max_pages": None, "max_depth": None}, None),
        ({"max_pages": 1, "max_depth": 1}, None),
        ({"max_pages": PUBLIC_MAX_PAGES, "max_depth": MAX_DEPTH}, None),
        ({"max_pages": 300.0}, None),
        ({"max_pages": 0}, "max_pages"),
        ({"max_pages": -5}, "max_pages"),
        ({"max_pages": PUBLIC_MAX_PAGES + 1}, "max_pages"),
        ({"max_pages": 2.5}, "max_pages"),
        ({"max_pages": "300"}, "max_pages"),
        ({"max_pages": True}, "max_pages"),
        ({"max_pages": math.nan}, "max_pages"),
        ({"max_pages": math.inf}, "max_pages"),
        ({"max_depth": 0}, "max_depth"),
        ({"max_depth": MAX_DEPTH + 1}, "max_depth"),
        ({"max_documents": None}, None),
        ({"max_documents": 1}, None),
        ({"max_documents": MAX_DOCUMENTS}, None),
        ({"max_documents": 0}, "max_documents"),
        ({"max_documents": MAX_DOCUMENTS + 1}, "max_documents"),
        ({"max_documents": 2.5}, "max_documents"),
    ],
)
def test_limit_refusal(body: dict[str, Any], field: str | None) -> None:
    refusal = limit_refusal(body)
    assert (refusal[0] if refusal else None) == field


def test_the_document_check_is_on_unless_turned_off() -> None:
    """A client that sends nothing gets the Documents tab, and a scan made
    before the switch existed runs it again when scanned again."""
    sent = {key: value for key, value in _CUSTOM_FORM.items() if key != "skip_documents"}
    config = server.build_crawl_config(sent, Settings())
    assert config.linked_files_enabled is True
    off = server.build_crawl_config({**sent, "skip_documents": True}, Settings())
    assert off.linked_files_enabled is False
    stored = json.loads(config_json_for_scan(config))
    stored.pop("linked_files_enabled", None)
    snapshot = snapshot_from_config(
        scan_id=7, seed_url="https://example.test/", config_json=json.dumps(stored)
    )
    assert snapshot.settings.skip_documents is False


def test_the_defaults_name_every_choice_of_the_form() -> None:
    """``scan_defaults.json`` and each check's ``check.json``: the form imports both."""
    given_with_the_address = {"url", "start_at", "search", "user_agent"}
    assert set(SCAN_DEFAULTS) == set(ScanFormSettings.model_fields) - given_with_the_address
    assert SCAN_DEFAULTS["wcag_version"] == DEFAULT_WCAG_VERSION
    ScanFormSettings(url="https://example.test/", **SCAN_DEFAULTS)


def test_a_sign_in_scan_has_its_own_defaults_from_the_same_file() -> None:
    request = server.LocalLoginScanRequest(
        seed_url="https://app.example.edu/", authorization_acknowledged=True
    ).model_dump()
    assert SIGN_IN_DEFAULTS.items() <= request.items()
    differ = {key for key in SCAN_DEFAULTS if SIGN_IN_DEFAULTS[key] != SCAN_DEFAULTS[key]}
    assert differ == {"rps", "workers", "ignore_robots", "skip_ocr", "skip_forms"}
    assert set(SIGN_IN_DEFAULTS) == set(SCAN_DEFAULTS)


def _form(body: dict[str, Any]) -> dict[str, Any]:
    return new_scan_form(
        body,
        url="https://example.test/",
        search=None,
        static_only=False,
        scan_engine="axe",
        wcag_version="2.1",
    )


def test_a_choice_left_out_or_null_gets_the_default() -> None:
    switches = ("all_pages", "all_documents")
    expected = {key: value for key, value in SCAN_DEFAULTS.items() if key not in switches}
    assert expected.items() <= _form({}).items()
    assert _form(dict.fromkeys(SCAN_DEFAULTS)) == _form({})


def test_no_page_limit_ignores_the_limit_sent_with_it() -> None:
    assert _form({"all_pages": True, "max_pages": float("nan")})["max_pages"] is None


def test_no_document_limit_ignores_the_limit_sent_with_it() -> None:
    """ "Download every document it finds" sends the box's value too, which
    is not a limit then (2026-12-18)."""
    form = _form({"all_documents": True, "max_documents": float("nan")})
    assert form["max_documents"] is None
    assert "all_documents" not in form
    assert _form({"max_documents": 0})["max_documents"] == SCAN_DEFAULTS["max_documents"]


def test_no_document_limit_round_trips_and_keeps_the_form_value() -> None:
    """A null document limit is stored as null, and comes back as the switch
    with the default in the box it leaves off."""
    config = server.build_crawl_config({**_CUSTOM_FORM, "max_documents": None}, Settings())
    assert config.max_documents is None
    assert json.loads(config_json_for_scan(config))["max_documents"] is None
    settings = _round_trip({**_CUSTOM_FORM, "max_documents": None})
    assert settings == {**_CUSTOM_FORM, "all_documents": True, "max_documents": 200}


def test_a_form_without_a_document_limit_keeps_the_default() -> None:
    """A caller that sends no max_documents (one made before the choice) gets
    200, never no limit: only an explicit null means every document."""
    sent = {key: value for key, value in _CUSTOM_FORM.items() if key != "max_documents"}
    assert server.build_crawl_config(sent, Settings()).max_documents == 200
    chosen = server.build_crawl_config({**_CUSTOM_FORM, "max_documents": 7}, Settings())
    assert chosen.max_documents == 7


def test_an_older_scan_without_a_document_limit_downloaded_200() -> None:
    snapshot = snapshot_from_config(
        scan_id=4, seed_url="https://old.example.test/", config_json="{}"
    )
    assert snapshot.settings.all_documents is False
    assert snapshot.settings.max_documents == 200
