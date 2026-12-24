"""Bounded local adapter for the Siteimprove Alfa ACT-rule engine.

Alfa is deliberately not folded into :mod:`audit.analyzer.axe`: it is an
independent rule engine with a different outcome vocabulary. Every scan runs
it one way (:mod:`audit.analyzer.alfa_worker`): a snapshot of the page in the
scan browser's own tab, checked by the Node worker in ``audit/alfa_runner``.
This module holds what that needs: availability, the worker's environment,
and validating and normalizing its bounded JSON result for the Python-owned
crawler and SQLite evidence store.

Until 2026-12-07 a second way also existed: ``AlfaAnalyzer`` started
``runner.mjs``, which opened its own browser and loaded the page again (for
pages read without a browser, the sign-in companion, and the desktop
start-up check). It was removed so Alfa uses the scan browser like every
other check (the developer's decision).

No package is downloaded at scan time. Operators install the pinned runner
dependencies explicitly with ``make alfa-install``. A selected-but-unavailable
Alfa engine is rejected before a web scan starts; a per-page runner failure is
recorded as a limitation instead of being mistaken for a clean result.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from audit import installed_app
from audit.analyzer.alfa_evidence import bounded_evidence_json, normalize_finding
from audit.logging import get_logger

log = get_logger(__name__)

Outcome = Literal["failed", "cant_tell"]
_RUNNER_DIR = Path(__file__).resolve().parents[1] / "alfa_runner"
_WORKER_PATH = _RUNNER_DIR / "worker.mjs"
_PACKAGE_PATH = _RUNNER_DIR / "package.json"


class AlfaError(RuntimeError):
    """The optional local Alfa engine could not return usable evidence."""


@dataclass(frozen=True, slots=True)
class AlfaAvailability:
    available: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class AlfaFinding:
    """One actionable Alfa outcome, normalized for ``page_a11y_findings``."""

    rule_id: str
    rule_uri: str
    outcome: Outcome
    mode: str
    wcag_sc: str | None
    wcag_scs: str | None
    wcag_level: str | None
    help: str
    failure_summary: str
    target_hint: str
    evidence_json: str
    target_identity: str = ""

    @property
    def target_hash(self) -> str:
        h = hashlib.sha256()
        for value in (self.rule_id, self.outcome, self.target_identity or self.target_hint):
            h.update(value.encode("utf-8", errors="replace"))
            h.update(b"\x00")
        return h.hexdigest()

    @property
    def impact(self) -> str | None:
        # Alfa's ACT outcomes intentionally do not provide axe-style impact.
        # Keeping this NULL avoids inventing a severity. The issue queue still
        # gives the group a conservative, visible default priority.
        return None


@dataclass(frozen=True, slots=True)
class AlfaResult:
    url: str
    status: int
    findings: tuple[AlfaFinding, ...]
    failed_total: int
    cant_tell_total: int
    truncated: bool


def availability() -> AlfaAvailability:
    """Return whether the pinned, local runner can be started.

    This is intentionally a fast filesystem/process preflight, not a browser
    launch. Browser launch remains part of each selected page evaluation.
    """
    if _node_executable() is None:
        return _missing(
            "Node.js, the program that runs Alfa, is missing.",
            from_source="Install Node.js 22 or later, then start Axcess again.",
        )
    if not _WORKER_PATH.is_file() or not _PACKAGE_PATH.is_file():
        return _missing(
            "Alfa's own program files are missing.",
            from_source="Restore the src/audit/alfa_runner folder.",
        )
    if not (_RUNNER_DIR / "node_modules" / "@siteimprove" / "alfa-act").is_dir():
        return _missing(
            "The code packages Alfa needs are missing.",
            from_source="Run `make alfa-install` in the Axcess folder.",
        )
    return AlfaAvailability(True)


def _missing(what: str, *, from_source: str) -> AlfaAvailability:
    """Alfa cannot run: ``what`` is missing, and what the person can do.

    New scan, the refusals and the terminal show this reason as it is, so it
    is whole sentences, and its step has to work where the person is. The
    installed app ships every part Alfa needs (``desktop/backend.spec``, and
    its own program as Node.js, ``desktop/src/runtime.cjs``). A part missing
    there means the app's files are missing or damaged, and only installing
    the app again puts them back. ``make`` and a Node.js of your own help a
    copy run from source; until 2026-12-23 the app gave those steps too.
    """
    step = from_source if installed_app.find() is None else "Install Axcess again."
    return AlfaAvailability(False, f"{what} {step}")


# Windows variables a child process needs to start at all. Without
# SystemRoot, Winsock cannot load its providers, so every socket call fails
# (WSAEPROVIDERFAILEDINIT, 10106): Chromium in the runner then loads no page
# and every page's Alfa check fails, which the report showed as "Not run".
# The desktop build check never noticed because its fixture page is served
# from inside the runner, with no network. None of these hold a secret: they
# are system folder locations.
_WINDOWS_SYSTEM_ENV = (
    "SYSTEMROOT",
    "WINDIR",
    "SYSTEMDRIVE",
    "COMSPEC",
    "PATHEXT",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "LOCALAPPDATA",
    "APPDATA",
    "USERPROFILE",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
)


def runner_environment(
    *,
    chromium_path: str | None = None,
    source: Mapping[str, str] | None = None,
    windows: bool | None = None,
) -> dict[str, str]:
    """The environment the Node runner starts with.

    Deliberately not the whole parent environment: the companion-side Node
    process must not inherit application secrets (``AUDIT_ACCESS_TOKEN``, AI
    service keys). It gets ``PATH``, a temp directory, and on Windows the
    system locations listed in ``_WINDOWS_SYSTEM_ENV``.
    """
    environ = os.environ if source is None else source
    on_windows = os.name == "nt" if windows is None else windows
    runtime_temp = tempfile.gettempdir()
    env = {
        "PATH": environ.get("PATH", ""),
        # Node's os.tmpdir() requires TEMP or TMP on Windows. Supplying the
        # resolved system temp directory keeps Playwright functional while
        # the companion process remains isolated from application secrets.
        "TEMP": runtime_temp,
        "TMP": runtime_temp,
        "TMPDIR": runtime_temp,
    }
    if on_windows:
        # Windows environment names are case-insensitive, but a Mapping
        # given here may not be, so match them without case.
        upper = {key.upper(): value for key, value in environ.items()}
        for name in _WINDOWS_SYSTEM_ENV:
            value = upper.get(name)
            if value:
                env[name] = value
    if environ.get("AUDIT_NODE_RUN_AS_NODE") == "1":
        # A packaged Electron executable can provide its embedded Node
        # runtime to the bundled Alfa runner without requiring a separate
        # system installation. No application secrets are forwarded.
        env["ELECTRON_RUN_AS_NODE"] = "1"
    if chromium_path:
        env["ALFA_CHROMIUM_PATH"] = chromium_path
    return env


def _node_executable() -> str | None:
    """Resolve the explicitly supplied desktop Node runtime or system Node."""

    configured = os.environ.get("AUDIT_NODE_EXECUTABLE", "").strip()
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return str(candidate.resolve())
        return None
    return shutil.which("node")


async def chromium_executable_path() -> str | None:
    """Return Axcess' already-installed Playwright Chromium, if present.

    The Node runner receives the path explicitly so the optional Alfa package
    does not download a second browser runtime. Starting Playwright here only
    discovers the path; it does not launch a browser.
    """
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            path = Path(pw.chromium.executable_path)
        return str(path) if path.exists() else None
    except Exception as exc:  # pragma: no cover - environment dependent
        log.warning("alfa.chromium_path_unavailable", error=str(exc))
        return None


def _parse_result(raw: bytes) -> AlfaResult:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AlfaError("Alfa returned malformed JSON evidence.") from exc
    return _parse_payload(payload)


def _parse_payload(payload: Any) -> AlfaResult:
    """Validate one decoded runner or worker result."""
    if not isinstance(payload, Mapping) or payload.get("protocol_version") != 1:
        raise AlfaError("Alfa returned an unsupported evidence protocol.")
    if payload.get("engine") != "alfa":
        raise AlfaError("Alfa runner identified an unexpected engine.")
    counts = payload.get("outcome_counts")
    if not isinstance(counts, dict):
        raise AlfaError("Alfa response omitted outcome counts.")
    findings_raw = payload.get("findings")
    if not isinstance(findings_raw, list):
        raise AlfaError("Alfa response omitted findings.")
    actionable = sorted(
        findings_raw,
        key=lambda item: 0 if isinstance(item, dict) and item.get("outcome") == "failed" else 1,
    )
    findings = tuple(_parse_finding(item) for item in actionable[:200])
    return AlfaResult(
        url=_bounded_text(payload.get("url"), 4096),
        status=_as_int(payload.get("status")),
        findings=findings,
        failed_total=_as_int(counts.get("failed")),
        cant_tell_total=_as_int(counts.get("cantTell")),
        truncated=bool(payload.get("findings_truncated")) or len(findings_raw) > 200,
    )


def _parse_finding(value: Any) -> AlfaFinding:
    if not isinstance(value, dict):
        raise AlfaError("Alfa returned an invalid finding.")
    raw_outcome = value.get("outcome")
    if raw_outcome == "cantTell":
        outcome: Outcome = "cant_tell"
    elif raw_outcome == "failed":
        outcome = "failed"
    else:
        raise AlfaError("Alfa returned a non-actionable outcome as a finding.")
    rule_id = _bounded_text(value.get("rule_id"), 128)
    if not rule_id:
        raise AlfaError("Alfa finding omitted its rule id.")
    scs_raw = value.get("wcag_scs")
    scs = [
        _bounded_text(sc, 32)
        for sc in (scs_raw if isinstance(scs_raw, list) else [])
        if _bounded_text(sc, 32)
    ]
    normalized = normalize_finding(
        {
            "pipeline": "alfa",
            "engine_outcome": outcome,
            "engine_evidence_json": value.get("evidence"),
            "failure_summary": value.get("failure_summary"),
        }
    )
    return AlfaFinding(
        rule_id=rule_id,
        rule_uri=_bounded_text(value.get("rule_uri"), 4096),
        outcome=outcome,
        mode=_bounded_text(value.get("mode"), 32),
        wcag_sc=_bounded_text(value.get("wcag_sc"), 32) or None,
        wcag_scs=",".join(dict.fromkeys(scs)) or None,
        wcag_level=_bounded_text(value.get("wcag_level"), 8) or None,
        help=_bounded_text(value.get("help"), 2000) or f"Alfa ACT rule {rule_id}",
        failure_summary=_bounded_text(normalized.get("failure_summary"), 8000),
        target_hint=_bounded_text(value.get("target_hint"), 4000)
        or "Alfa target unavailable; see the stored evidence.",
        evidence_json=bounded_evidence_json(value.get("evidence")),
        target_identity=_bounded_text(value.get("target_identity"), 128),
    )


def _bounded_text(value: Any, maximum: int) -> str:
    text = str(value or "").replace("\x00", "").strip()
    return text[:maximum]


def _as_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0
