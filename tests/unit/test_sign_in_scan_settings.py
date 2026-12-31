"""A sign-in scan's settings are a public scan's, plus only its own differences.

Until 2026-12-04 the sign-in scan wrote out every setting by hand, and the
copy drifted: the AI review ignored the model chosen in AI setup, Click-Through
stayed on with "Load pages without running scripts" (no browser to click in),
and the local AI checks ran one at a time whatever the administrator set. Now
``_sign_in_crawl_config`` builds on ``build_crawl_config``.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from audit.config import Settings
from audit.web import scan_settings
from audit.web import server as srv

# The settings a sign-in scan sets differently on purpose.
SIGN_IN_ONLY = {
    # The AI service on this computer only.
    "vlm_base_url",
    "model_backend",
    "model_socket",
    "model_routes",
    # Pages, documents and images through the signed-in browser only.
    "browser_only",
    "documents_signed_in",
    "image_extraction_enabled",
    # Screenshots follow "do not store rendered pages".
    "capture_screenshots",
    # The signed-in browser dies with the process.
    "resumable",
}


def _both(**choices: Any) -> tuple[Any, Any]:
    body = srv.LocalLoginScanRequest(
        seed_url="https://app.example.edu/", authorization_acknowledged=True, **choices
    )
    settings = Settings()
    public = srv.build_crawl_config(
        {
            **body.model_dump(),
            "url": body.seed_url,
            "search": body.search,
            "max_pages": None if body.all_pages else body.max_pages,
            "max_documents": None if body.all_documents else body.max_documents,
        },
        settings,
    )
    return public, srv._sign_in_crawl_config(body, settings, None)


@pytest.mark.parametrize(
    "choices",
    [
        {},
        {"static_only": True, "scan_engine": "alfa"},
        {"skip_rendered_storage": True, "skip_ocr": False, "image_analysis_acknowledged": True},
        {"all_pages": True, "show_browser": True, "skip_forms": False, "send_empty_forms": True},
        {"show_browser": True, "minimize_browser": True},
        {"all_documents": True},
        {"let_buttons_send": True},
        {"max_documents": 5},
    ],
)
def test_only_the_sign_in_settings_differ(choices: dict[str, Any]) -> None:
    public, signed_in = _both(**choices)
    differ = {
        field.name
        for field in dataclasses.fields(public)
        if getattr(public, field.name) != getattr(signed_in, field.name)
    }
    assert differ <= SIGN_IN_ONLY, differ - SIGN_IN_ONLY


def test_the_ai_review_uses_the_model_chosen_in_ai_setup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scan_settings, "ai_semantic_model", lambda _settings: "chosen-text-model")
    _public, signed_in = _both()
    assert signed_in.semantic_model == "chosen-text-model"


def test_no_click_through_without_a_browser() -> None:
    _public, signed_in = _both(static_only=True, scan_engine="alfa", skip_interaction=False)
    assert signed_in.interaction_checks_enabled is False


def test_local_ai_checks_follow_the_administrators_limit() -> None:
    _public, signed_in = _both()
    assert signed_in.vlm_concurrency == Settings().vlm_concurrency


def test_a_sign_in_scan_stays_on_this_computers_ai_service() -> None:
    _public, signed_in = _both()
    assert signed_in.vlm_base_url == "http://127.0.0.1:11434"
    assert signed_in.resumable is False
    assert signed_in.documents_signed_in is True
