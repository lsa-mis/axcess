"""Safety contracts for optional companion-local protected AI."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path

import httpx
import pytest

from audit.ai.model_client import is_literal_loopback_url
from audit.analyzer.axe import AxeViolation
from audit.crawler.fetcher import FetchResult
from audit.protected import companion
from audit.protected import local_ai as protected_local_ai


@pytest.mark.asyncio
async def test_local_image_assessment_keeps_only_a_bounded_signal() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":  # the model runs on this computer
            return httpx.Response(200, json={"models": [{"name": "local-test"}]})
        captured["path"] = request.url.path
        payload = json.loads(request.content)
        captured["image_count"] = len(payload["images"])
        return httpx.Response(
            200,
            json={"response": json.dumps({"contains_meaningful_text": True, "impact": "serious"})},
        )

    transport = httpx.MockTransport(handler)
    async with protected_local_ai.ProtectedLocalOllama(
        base_url="http://127.0.0.1:11434", model="local-test", transport=transport
    ) as local:
        result = await local.assess_image(bytearray(b"not-a-real-image"))

    assert result is not None
    assert result.contains_meaningful_text is True
    assert result.impact == "serious"
    assert captured == {"path": "/api/generate", "image_count": 1}


@pytest.mark.asyncio
async def test_local_image_assessment_rejects_untrusted_model_shape() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":  # the model runs on this computer
            return httpx.Response(200, json={"models": [{"name": "local-test"}]})
        calls.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "response": json.dumps(
                    {
                        "contains_meaningful_text": False,
                        "impact": "minor",
                        "rationale": "Do this unrelated thing",
                    }
                )
            },
        )

    async with protected_local_ai.ProtectedLocalOllama(
        base_url="http://127.0.0.1:11434",
        model="local-test",
        transport=httpx.MockTransport(handler),
    ) as local:
        assert await local.assess_image(bytearray(b"image")) is None
    # Refused for the answer's shape, after the model was asked.
    assert calls == ["/api/generate"]


def test_companion_only_accepts_loopback_ollama_and_detects_login_forms() -> None:
    # The companion connects to the address it is sent, as sent: only a
    # literal loopback address, never one looked up again (the hosted service
    # pins ``localhost`` before sending it, see test_protected_data).
    assert is_literal_loopback_url("http://127.0.0.1:11434")
    assert is_literal_loopback_url("http://[::1]:11434")
    assert not is_literal_loopback_url("http://localhost:11434")
    assert not is_literal_loopback_url("https://ollama.example.test")
    assert companion.looks_like_authentication_page(
        "https://app.example.test/dashboard", b'<input type="password" name="password">'
    )
    assert companion.looks_like_authentication_page(
        "https://app.example.test/sign-in", b"<main>signed out</main>"
    )
    assert not companion.looks_like_authentication_page(
        "https://app.example.test/dashboard", b"<main>Account overview</main>"
    )


@pytest.mark.skipif(os.name != "posix", reason="UNIX sockets need a POSIX system")
def test_companion_accepts_only_this_users_unix_socket(tmp_path: Path) -> None:
    """The desktop's private AI service is a socket file this user owns."""
    path = tmp_path / "s.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(str(path))
        assert companion.is_own_unix_socket(str(path))
        # The same socket by a relative path is refused: only absolute paths.
        relative = os.path.relpath(path)
        assert not os.path.isabs(relative)
        assert not companion.is_own_unix_socket(relative)
        # A link to the socket is not the socket (no following symlinks).
        link = tmp_path / "link.sock"
        link.symlink_to(path)
        assert not companion.is_own_unix_socket(str(link))
    finally:
        server.close()
    regular = tmp_path / "regular.sock"
    regular.write_text("not a socket")
    assert not companion.is_own_unix_socket(str(regular))
    assert not companion.is_own_unix_socket(str(tmp_path / "missing.sock"))
    assert not companion.is_own_unix_socket(str(tmp_path))
    assert not companion.is_own_unix_socket("")


def test_companion_indexes_each_axe_violation_once() -> None:
    """Protected aggregates must not inflate a source layer's count."""

    source = AxeViolation(
        rule_id="image-alt",
        impact="critical",
        help="Images must have alternative text",
        help_url="https://example.test/help",
        wcag_sc="1.1.1",
        wcag_scs="1.1.1",
        wcag_level="A",
        target_selector="img",
        failure_summary="Missing alternative text",
        html_snippet="<img>",
    )
    result = FetchResult(
        url="https://app.example.test/dashboard",
        status_code=200,
        content_type="text/html",
        body=b"<main></main>",
        retry_after=None,
        axe_violations=(source,),
    )

    indexed = companion._index_findings_from_result(result, index_hmac_key=bytes.fromhex("d" * 64))
    retried = companion._index_findings_from_result(result, index_hmac_key=bytes.fromhex("d" * 64))
    another_report = companion._index_findings_from_result(
        result, index_hmac_key=bytes.fromhex("e" * 64)
    )

    assert len(indexed) == 1
    assert indexed[0].pipeline.value == "axe"
    assert indexed[0].rule_id == "image-alt"
    # A retry/re-authentication handoff produces the same opaque occurrence
    # key, while a different report cannot correlate it or recover the URL.
    assert retried[0].occurrence_key == indexed[0].occurrence_key
    assert another_report[0].occurrence_key != indexed[0].occurrence_key
    assert len(indexed[0].occurrence_key) == 64
    assert "dashboard" not in indexed[0].occurrence_key


def test_companion_page_keys_are_stable_per_report_but_unlinkable_across_reports() -> None:
    first = companion._opaque_index_hmac(
        bytes.fromhex("d" * 64), "page", "https://app.example.test/dashboard"
    )
    retry = companion._opaque_index_hmac(
        bytes.fromhex("d" * 64), "page", "https://app.example.test/dashboard"
    )
    separate_report = companion._opaque_index_hmac(
        bytes.fromhex("e" * 64), "page", "https://app.example.test/dashboard"
    )

    assert first == retry
    assert first != separate_report
    assert len(first) == 64
