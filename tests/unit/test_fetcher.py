"""Unit tests for the static httpx fetcher."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import respx

from audit.crawler.fetcher import (
    AuthenticatedStaticFetcher,
    FetchError,
    FetchResult,
    StaticFetcher,
    _parse_retry_after,
)


@pytest.mark.asyncio
@respx.mock
async def test_fetch_200_html() -> None:
    respx.get("https://example.com/").mock(
        return_value=httpx.Response(
            200, content=b"<html><body>hi</body></html>", headers={"content-type": "text/html"}
        )
    )
    async with httpx.AsyncClient() as client:
        result = await StaticFetcher(client).fetch("https://example.com/")
    assert result.status_code == 200
    assert result.is_ok
    assert result.is_html
    assert b"hi" in result.body


@pytest.mark.asyncio
@respx.mock
async def test_fetch_404_still_returns_result() -> None:
    respx.get("https://example.com/missing").mock(return_value=httpx.Response(404))
    async with httpx.AsyncClient() as client:
        result = await StaticFetcher(client).fetch("https://example.com/missing")
    assert result.status_code == 404
    assert not result.is_ok


@pytest.mark.asyncio
@respx.mock
async def test_fetch_non_html_content_type() -> None:
    respx.get("https://example.com/i.png").mock(
        return_value=httpx.Response(
            200, content=b"\x89PNG\r\n", headers={"content-type": "image/png"}
        )
    )
    async with httpx.AsyncClient() as client:
        result = await StaticFetcher(client).fetch("https://example.com/i.png")
    assert result.is_ok
    assert not result.is_html


@pytest.mark.asyncio
@respx.mock
async def test_fetch_html_with_charset_param_is_html() -> None:
    respx.get("https://example.com/").mock(
        return_value=httpx.Response(
            200, content=b"<html></html>", headers={"content-type": "text/html; charset=utf-8"}
        )
    )
    async with httpx.AsyncClient() as client:
        result = await StaticFetcher(client).fetch("https://example.com/")
    assert result.is_html


async def _fetched(signed_in: bool, content: bytes, content_type: str) -> FetchResult:
    """This answer, fetched with a sign-in or without one."""
    url = "https://example.com/"
    headers = {"content-type": content_type}
    if not signed_in:
        respx.get(url).mock(return_value=httpx.Response(200, content=content, headers=headers))
        async with httpx.AsyncClient() as client:
            return await StaticFetcher(client).fetch(url)

    async def give(value: Any = None) -> Any:
        return value

    answer = SimpleNamespace(
        status=200, headers=headers, body=lambda: give(content), dispose=lambda: give()
    )
    context: Any = SimpleNamespace(get=lambda *_args, **_options: give(answer))
    fetcher = AuthenticatedStaticFetcher(context, validate_url=lambda address: address)
    return await fetcher.fetch(url)


@pytest.mark.asyncio
@pytest.mark.parametrize("signed_in", [False, True])
@respx.mock
async def test_a_page_is_kept_in_utf_8_and_a_file_as_it_is(signed_in: bool) -> None:
    text = "<p>\u041f\u0440\u0438\u0432\u0435\u0442</p>"
    sent = text.encode("cp1251")
    for content_type, kept in (
        # Only the server names the encoding.
        ("text/html; charset=windows-1251", text.encode()),
        ("application/pdf; charset=windows-1251", sent),
        # Nothing does, so its letters decide. A file's bytes are never touched.
        ("text/html", text.encode()),
        ("application/pdf", sent),
    ):
        result = await _fetched(signed_in, sent, content_type)
        # As it was sent, until the scan is going to read it.
        assert result.body == sent
        assert result.in_utf_8().body == kept


def test_the_same_file_is_one_page_whatever_encoding_the_server_names() -> None:
    """Two servers of one site can name different ones for it."""
    sent = "<p>caf\u00e9</p>".encode()
    right, wrong = (
        FetchResult("https://x.test/", 200, f"text/html; charset={name}", sent, None).in_utf_8()
        for name in ("utf-8", "iso-8859-1")
    )
    assert right.body != wrong.body
    assert right.html_hash == wrong.html_hash


@pytest.mark.asyncio
@respx.mock
async def test_fetch_network_error_raises() -> None:
    respx.get("https://example.com/").mock(side_effect=httpx.ConnectError("boom"))
    async with httpx.AsyncClient() as client:
        with pytest.raises(FetchError):
            await StaticFetcher(client).fetch("https://example.com/")


@pytest.mark.asyncio
@respx.mock
async def test_fetch_follows_redirect_and_records_final_url() -> None:
    respx.get("https://example.com/old").mock(
        return_value=httpx.Response(301, headers={"location": "https://example.com/new"})
    )
    respx.get("https://example.com/new").mock(
        return_value=httpx.Response(
            200, content=b"<html></html>", headers={"content-type": "text/html"}
        )
    )
    async with httpx.AsyncClient() as client:
        result = await StaticFetcher(client).fetch("https://example.com/old")
    assert result.url == "https://example.com/new"
    assert result.status_code == 200


@pytest.mark.asyncio
@respx.mock
async def test_fetch_parses_retry_after_seconds() -> None:
    respx.get("https://example.com/").mock(
        return_value=httpx.Response(503, headers={"retry-after": "30"})
    )
    async with httpx.AsyncClient() as client:
        result = await StaticFetcher(client).fetch("https://example.com/")
    assert result.retry_after == 30.0


@pytest.mark.asyncio
@respx.mock
async def test_fetch_truncates_oversized_body() -> None:
    body = b"x" * 5000
    respx.get("https://example.com/big").mock(
        return_value=httpx.Response(200, content=body, headers={"content-type": "text/html"})
    )
    async with httpx.AsyncClient() as client:
        result = await StaticFetcher(client, max_body_bytes=1000).fetch("https://example.com/big")
    assert len(result.body) == 1000


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [100, 507])
@respx.mock
async def test_the_size_limit_counts_what_the_server_sent(limit: int) -> None:
    """In UTF-8 this page takes 1,007 bytes. At a limit of 507 it still keeps its end."""
    page = "<p>" + "\u00e9" * 500 + "</p>"
    sent = page.encode("cp1252")
    assert len(sent) == 507
    headers = {"content-type": "text/html; charset=windows-1252"}
    respx.get("https://example.com/").mock(
        return_value=httpx.Response(200, content=sent, headers=headers)
    )
    async with httpx.AsyncClient() as client:
        result = await StaticFetcher(client, max_body_bytes=limit).fetch("https://example.com/")
    assert result.body == sent[:limit]
    assert result.in_utf_8().body == page[:limit].encode()


def test_parse_retry_after_none() -> None:
    assert _parse_retry_after(None) is None
    assert _parse_retry_after("") is None
    assert _parse_retry_after("not-a-date") is None


def test_parse_retry_after_seconds() -> None:
    assert _parse_retry_after("15") == 15.0


def test_parse_retry_after_http_date_in_past_is_zero() -> None:
    past = "Wed, 21 Oct 2015 07:28:00 GMT"
    assert _parse_retry_after(past) == 0.0
