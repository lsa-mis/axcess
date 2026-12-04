"""The access gate's decision (``audit.web.access.decide``), without FastAPI.

Security review 2026-12-03: H1 (any Host answered), M6 (no Origin check on
changing requests), and the 500 for a non-ASCII token. Plan step 3.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest
from typer.testing import CliRunner

from audit.config import make_private_dir
from audit.web.access import (
    LOCAL_ONLY_MESSAGE,
    OTHER_SITE_MESSAGE,
    AccessPolicy,
    AccessRequest,
    decide,
    is_same_origin,
    tokens_match,
)

LOCAL = AccessPolicy()
HOSTED = AccessPolicy(token="s3cret-token")


def _request(**overrides: object) -> AccessRequest:
    fields: dict[str, object] = {
        "method": "GET",
        "path": "/api/scans",
        "client_host": "127.0.0.1",
        "host_header": "127.0.0.1:8765",
        "origin": None,
        "query_token": None,
        "header_token": None,
        "cookie_token": None,
    }
    fields.update(overrides)
    return AccessRequest(**fields)  # type: ignore[arg-type]


def _status(request: AccessRequest, policy: AccessPolicy) -> int:
    refusal = decide(request, policy).refusal
    return 200 if refusal is None else refusal.status_code


# --- Local mode: this computer only -------------------------------------


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost:8765", "[::1]:8765", "127.0.0.1"])
def test_local_mode_admits_a_loopback_host(host: str) -> None:
    assert _status(_request(host_header=host), LOCAL) == 200


@pytest.mark.parametrize(
    "host",
    # A DNS-rebinding page sends its own name; a LAN address; an empty Host;
    # a name that only starts like localhost.
    ["attacker.example:8765", "192.168.1.20:8765", "", "localhost.attacker.example"],
)
def test_local_mode_refuses_a_host_that_is_not_this_computer(host: str) -> None:
    decision = decide(_request(host_header=host), LOCAL)
    assert decision.refusal is not None
    assert decision.refusal.status_code == 403
    assert decision.refusal.message == LOCAL_ONLY_MESSAGE


def test_local_mode_refuses_a_client_on_another_device() -> None:
    assert _status(_request(client_host="192.168.1.30"), LOCAL) == 403


def test_hosted_mode_does_not_check_host() -> None:
    request = _request(
        host_header="axcess.example", client_host="192.168.1.30", header_token="s3cret-token"
    )
    assert _status(request, HOSTED) == 200


# --- Open paths and paths with their own gate ----------------------------


@pytest.mark.parametrize("policy", [LOCAL, HOSTED])
def test_health_is_always_open(policy: AccessPolicy) -> None:
    request = _request(path="/health", host_header="attacker.example", client_host="10.0.0.9")
    assert _status(request, policy) == 200


@pytest.mark.parametrize(
    "path", ["/api/protected-scans", "/api/protected-scans/1", "/api/agents/x"]
)
def test_protected_and_agent_routes_keep_their_own_checks(path: str) -> None:
    request = _request(path=path, method="POST", host_header="axcess.example")
    assert _status(request, HOSTED) == 200
    assert _status(request, LOCAL) == 200


def test_checks_off_admits_everything() -> None:
    off = AccessPolicy(token="s3cret-token", checks_off=True)
    request = _request(method="POST", host_header="testserver", origin="https://evil.example")
    assert _status(request, off) == 200


# --- Origin on changing requests (M6) -----------------------------------


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "WEBSOCKET"])
def test_a_change_from_another_site_is_refused(method: str) -> None:
    decision = decide(_request(method=method, origin="https://evil.example"), LOCAL)
    assert decision.refusal is not None
    assert decision.refusal.status_code == 403
    assert decision.refusal.message == OTHER_SITE_MESSAGE


@pytest.mark.parametrize(
    "origin",
    # Another port on this computer is another site; so is "null" (a
    # sandboxed frame or a file: page).
    ["http://127.0.0.1:9999", "http://localhost:8765", "null", "not a url"],
)
def test_a_change_from_another_local_origin_is_refused(origin: str) -> None:
    assert _status(_request(method="POST", origin=origin), LOCAL) == 403


def test_a_change_from_the_app_itself_is_admitted() -> None:
    assert _status(_request(method="POST", origin="http://127.0.0.1:8765"), LOCAL) == 200


def test_a_change_without_origin_is_admitted() -> None:
    """Browsers send Origin on every changing request; a client without one is not a page."""
    assert _status(_request(method="POST"), LOCAL) == 200


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_reading_from_another_origin_is_not_an_origin_refusal(method: str) -> None:
    assert _status(_request(method=method, origin="https://evil.example"), LOCAL) == 200


def test_the_origin_check_applies_in_hosted_mode_too() -> None:
    request = _request(
        method="POST",
        host_header="axcess.example",
        origin="https://evil.example",
        cookie_token="s3cret-token",
    )
    assert _status(request, HOSTED) == 403


@pytest.mark.parametrize(
    ("origin", "host", "same"),
    [
        ("https://axcess.example", "axcess.example", True),
        ("https://axcess.example", "axcess.example:443", True),
        ("http://axcess.example", "axcess.example:443", False),
        ("https://AXCESS.example", "axcess.EXAMPLE", True),
        ("http://[::1]:8765", "[::1]:8765", True),
        ("ftp://axcess.example", "axcess.example", False),
        ("https://axcess.example.evil", "axcess.example", False),
    ],
)
def test_is_same_origin(origin: str, host: str, same: bool) -> None:
    assert is_same_origin(origin, host) is same


# --- The token, hosted mode ---------------------------------------------


def test_hosted_mode_needs_the_token() -> None:
    assert _status(_request(), HOSTED) == 401
    assert _status(_request(header_token="wrong"), HOSTED) == 401


@pytest.mark.parametrize("field", ["header_token", "cookie_token"])
def test_hosted_mode_admits_the_token_without_setting_a_cookie(field: str) -> None:
    decision = decide(_request(**{field: "s3cret-token"}), HOSTED)
    assert decision.refusal is None
    assert decision.set_cookie is False


def test_a_token_in_the_address_sets_the_cookie() -> None:
    decision = decide(_request(query_token="s3cret-token"), HOSTED)
    assert decision.refusal is None
    assert decision.set_cookie is True


def test_a_wrong_token_in_the_address_falls_back_to_the_header() -> None:
    decision = decide(_request(query_token="nope", header_token="s3cret-token"), HOSTED)
    assert decision.refusal is None
    assert decision.set_cookie is False


def test_a_non_ascii_token_is_refused_not_an_error() -> None:
    """``secrets.compare_digest`` raises TypeError for non-ASCII str (the review's 500)."""
    assert tokens_match("tökén", "s3cret-token") is False
    assert tokens_match("tökén", "tökén") is True
    assert _status(_request(header_token="tökén"), HOSTED) == 401


def test_an_empty_token_never_matches() -> None:
    assert tokens_match("", "") is False


# --- Owner-only data folders (M5) ----------------------------------------


@pytest.mark.skipif(os.name == "nt", reason="permission bits do not apply on Windows")
def test_a_new_data_folder_is_owner_only(tmp_path: Path) -> None:
    folder = tmp_path / "data" / "blobs"
    make_private_dir(folder)
    assert stat.S_IMODE(folder.stat().st_mode) & 0o077 == 0


@pytest.mark.skipif(os.name == "nt", reason="permission bits do not apply on Windows")
def test_an_existing_data_folder_is_tightened(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    folder.mkdir(mode=0o755)
    folder.chmod(0o755)
    make_private_dir(folder)
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700


# --- audit serve refuses another address without a token -----------------


def test_serve_refuses_a_lan_address_without_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    from audit import cli

    monkeypatch.setenv("AUDIT_ACCESS_TOKEN", "")
    started: list[object] = []
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: started.append(a))
    result = CliRunner().invoke(cli.app, ["serve", "--host", "0.0.0.0"])  # noqa: S104
    assert result.exit_code == 2
    assert "AUDIT_ACCESS_TOKEN" in result.output
    assert started == []
