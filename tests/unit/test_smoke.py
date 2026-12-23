"""Phase 0 smoke tests — confirm imports and CLI wiring."""

from __future__ import annotations

import re

from typer.testing import CliRunner

import audit
from audit import cli
from audit.actions import command
from audit.config import Settings

# Typer renders help through Rich and forces terminal styling when
# GITHUB_ACTIONS (or FORCE_COLOR / PY_COLORS) is set, which puts ANSI codes
# between the parts of an option name. Compare against the plain text.
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _plain(output: str) -> str:
    return _ANSI.sub("", output)


def test_package_version() -> None:
    assert audit.__version__ == "0.2.0"


def test_cli_help_runs() -> None:
    runner = CliRunner()
    result = runner.invoke(cli.app, ["--help"])
    assert result.exit_code == 0
    assert "serve" in _plain(result.output)
    # Scans are started with the axcess command, through the server (step 13).
    for removed in ("crawl", "export", "status", "synthesize"):
        assert runner.invoke(cli.app, [removed, "--help"]).exit_code != 0


def test_scan_start_help_lists_flags() -> None:
    result = CliRunner().invoke(command.app, ["scan", "start", "--help"])
    assert result.exit_code == 0
    assert "--max-pages" in _plain(result.output)
    assert "--ignore-robots" in _plain(result.output)


def test_settings_defaults() -> None:
    settings = Settings()
    assert settings.vlm_model == "qwen3-vl:2b-instruct"
    assert settings.default_rps > 0
    assert settings.ocr_min_confidence > 0
