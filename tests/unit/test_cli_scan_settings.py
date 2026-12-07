"""``audit crawl`` makes the same scan as the app's server, given the same choices.

Until 2026-12-04 the command line built its scan settings by hand, apart
from the app's builder, and they had drifted: it scanned 4 pages at once
where the app scans 8, sent Axcess's own browser name where the app sends
Chrome's, defaulted to 10,000 pages where the app defaults to 2,500, and
offered no way to choose Alfa, the worker count or the form error check.
Both now go through ``scan_settings.new_scan_form`` and
``build_crawl_config``.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from audit import cli
from audit.config import Settings
from audit.crawler.orchestrator import CrawlConfig
from audit.web.scan_settings import build_crawl_config, new_scan_form

URL = "https://example.com/"


class _CapturedError(Exception):
    pass


@pytest.fixture
def run_crawl_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Run ``audit crawl`` up to the point where it starts the scan."""
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "audit.db",
        blob_dir=tmp_path / "blobs",
        log_dir=tmp_path / "logs",
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    # Alfa's runner is not installed everywhere the unit tests run.
    monkeypatch.setattr(
        cli, "alfa_availability", lambda: SimpleNamespace(available=True, reason=None)
    )
    captured: dict[str, Any] = {"settings": settings}

    async def _capture(_conn: object, config: CrawlConfig) -> None:
        captured["config"] = config
        raise _CapturedError

    monkeypatch.setattr(cli, "run_crawl", _capture)
    return captured


def _crawl(*args: str) -> Any:
    return CliRunner().invoke(cli.app, ["crawl", URL, *args])


def _app_config(settings: Settings, body: dict[str, Any], **checked: Any) -> CrawlConfig:
    form = new_scan_form(
        body,
        url=URL,
        search=None,
        static_only=checked.get("static_only", False),
        scan_engine=checked.get("scan_engine", "axe"),
        wcag_version=checked.get("wcag_version", "2.1"),
    )
    return build_crawl_config(form, settings)


def _differences(left: CrawlConfig, right: CrawlConfig) -> list[str]:
    return [
        field.name
        for field in dataclasses.fields(left)
        if getattr(left, field.name) != getattr(right, field.name)
    ]


def test_no_choices_make_the_servers_default_scan(run_crawl_config: dict[str, Any]) -> None:
    _crawl()
    config = run_crawl_config["config"]
    assert _differences(config, _app_config(run_crawl_config["settings"], {})) == []
    assert (config.max_pages, config.workers) == (2_500, 8)
    assert config.user_agent_choice == "chrome"
    # New scan's own defaults, which the server takes since 2026-12-07.
    assert config.form_error_checks_enabled is True
    assert (config.vlm_enabled, config.semantic_enabled, config.visual_checks_enabled) == (
        False,
        False,
        False,
    )


def test_each_check_the_app_leaves_off_can_be_turned_on(run_crawl_config: dict[str, Any]) -> None:
    _crawl("--check-vlm", "--check-semantic", "--check-visual", "--skip-forms")
    config = run_crawl_config["config"]
    assert (config.vlm_enabled, config.semantic_enabled, config.visual_checks_enabled) == (
        True,
        True,
        True,
    )
    assert config.form_error_checks_enabled is False


def test_the_same_choices_make_the_same_scan(run_crawl_config: dict[str, Any]) -> None:
    _crawl(
        *("-n", "25", "-d", "3", "--workers", "3", "--engine", "both"),
        *("--check-forms", "--skip-documents", "--skip-visual", "--wcag-version", "2.2"),
    )
    app = _app_config(
        run_crawl_config["settings"],
        {
            "max_pages": 25,
            "max_depth": 3,
            "workers": 3,
            "skip_forms": False,
            "skip_documents": True,
            "skip_visual": True,
        },
        scan_engine="both",
        wcag_version="2.2",
    )
    config = run_crawl_config["config"]
    assert _differences(config, app) == []
    assert (config.axe_enabled, config.alfa_enabled, config.form_error_checks_enabled) == (
        True,
        True,
        True,
    )


def test_a_limit_out_of_range_is_refused_as_in_the_app(
    run_crawl_config: dict[str, Any],
) -> None:
    result = _crawl("-n", "50000")
    assert result.exit_code == 2
    assert "Max pages must be from 1 to 20,000." in result.output
    assert "config" not in run_crawl_config


def test_skip_axe_with_axe_alone_runs_no_rule_check(run_crawl_config: dict[str, Any]) -> None:
    _crawl("--skip-axe")
    config = run_crawl_config["config"]
    assert (config.axe_enabled, config.alfa_enabled) == (False, False)
