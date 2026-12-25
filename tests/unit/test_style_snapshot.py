"""The text side of saving a page's CSS: URLs, imports, media, bounds, cache.

The browser half (reading ``document.styleSheets``) is covered in
tests/integration/test_saved_copy_styles_crawl.py. Everything here is the
processing that decides whether the saved CSS means what it meant on the site.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from audit.crawler import style_snapshot as ss


def test_relative_urls_resolve_against_the_sheet_not_the_page() -> None:
    css = (
        "a{background:url(img/a.png)}"
        "b{background:url('../b.png')}"
        'c{background:url( "/c.png" )}'
        "@font-face{src:url(fonts/x.woff2) format('woff2')}"
    )
    out = ss.absolutize_urls(css, "https://cdn.test/css/site.css")
    assert 'url("https://cdn.test/css/img/a.png")' in out
    assert 'url("https://cdn.test/b.png")' in out
    assert 'url("https://cdn.test/c.png")' in out
    assert 'url("https://cdn.test/css/fonts/x.woff2")' in out


def test_absolute_data_and_fragment_urls_are_left_alone() -> None:
    css = (
        "a{background:url(https://other.test/a.png)}"
        "b{background:url(data:image/png;base64,AAAA)}"
        "c{clip-path:url(#clip)}"
        "d{background:url(//proto.test/d.png)}"
    )
    out = ss.absolutize_urls(css, "https://site.test/css/s.css")
    assert "url(https://other.test/a.png)" in out
    assert "url(data:image/png;base64,AAAA)" in out
    # An SVG reference into the document must stay a reference into it.
    assert "url(#clip)" in out
    assert 'url("https://proto.test/d.png")' in out


def test_an_address_that_cannot_be_read_is_left_alone() -> None:
    """Until 2026-12-23 one of these lost the look of the whole page."""
    css = "a{background:url(//[site]/a.png)}b{background:url(b.png)}"
    out = ss.absolutize_urls(css, "https://site.test/css/s.css")
    assert "url(//[site]/a.png)" in out
    assert 'url("https://site.test/css/b.png")' in out


def test_no_usable_base_leaves_the_text_unchanged() -> None:
    css = "a{background:url(a.png)}"
    assert ss.absolutize_urls(css, None) == css
    assert ss.absolutize_urls(css, "about:blank") == css


def test_quotes_in_a_url_are_escaped_in_the_rewrite() -> None:
    out = ss.absolutize_urls("a{background:url('we\"ird.png')}", "https://s.test/")
    assert out == 'a{background:url("https://s.test/we\\"ird.png")}'


def test_charset_is_dropped() -> None:
    assert ss.strip_charset('@charset "utf-8";a{color:red}') == "a{color:red}"


def test_leading_imports_are_split_with_their_conditions() -> None:
    css = (
        '@charset "utf-8";\n'
        "/* comment */\n"
        '@import url("base.css");\n'
        "@import 'print.css' print;\n"
        "@import url(layered.css) layer(theme) supports(display: grid)"
        " screen and (min-width: 1px);\n"
        "a{color:red}\n"
        "@import 'late.css';\n"
    )
    imports, rest = ss.split_imports(css)
    assert [url for url, _ in imports] == ["base.css", "print.css", "layered.css"]
    assert imports[0][1] == []
    assert imports[1][1] == [{"kind": "media", "text": "print"}]
    assert imports[2][1] == [
        {"kind": "media", "text": "screen and (min-width: 1px)"},
        {"kind": "supports", "text": "display: grid"},
        {"kind": "layer", "text": "theme"},
    ]
    # A late @import is invalid in a browser and is not kept either.
    assert "@import" not in rest
    assert "a{color:red}" in rest


def test_conditions_wrap_outermost_first() -> None:
    wrapped = ss.wrap_conditions(
        "a{color:red}",
        [
            {"kind": "media", "text": "screen"},
            {"kind": "supports", "text": "display: grid"},
            {"kind": "layer", "text": ""},
        ],
    )
    assert wrapped.index("@media screen") < wrapped.index("@supports (display: grid)")
    assert wrapped.index("@supports") < wrapped.index("@layer {")
    assert wrapped.count("{") == wrapped.count("}")


def test_media_all_is_not_wrapped() -> None:
    assert ss.wrap_conditions("a{}", [{"kind": "media", "text": "all"}]) == "a{}"


def test_concatenate_wraps_each_sheet_with_media_in_order() -> None:
    out = ss.concatenate([("a{color:red}", ""), ("b{color:blue}", "print"), ("c{}", "all")])
    assert out.index("a{color:red}") < out.index("@media print")
    assert "@media print {\nb{color:blue}\n}" in out
    assert "@media all" not in out


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


async def _no_fetch(url: str) -> str | None:
    raise AssertionError(f"unexpected fetch of {url}")


def test_snapshot_keeps_order_media_and_absolutizes_inline_rules() -> None:
    raw = {
        "parts": [
            {
                "kind": "text",
                "text": "a{background:url(x.png)}",
                "base": "https://s.test/css/one.css",
                "href": "https://s.test/css/one.css",
                "media": "",
                "wrappers": [],
            },
            {
                "kind": "text",
                "text": "b{color:red}",
                "base": "https://s.test/page",
                "href": None,
                "media": "print",
                "wrappers": [{"kind": "media", "text": "screen"}],
            },
        ],
        "incomplete": False,
        "fingerprint": {"scheme": "light", "samples": []},
    }
    snapshot = _run(ss.build_snapshot(raw, _no_fetch))
    assert snapshot.complete
    assert [s.source_url for s in snapshot.sheets] == ["https://s.test/css/one.css", None]
    assert 'url("https://s.test/css/x.png")' in snapshot.sheets[0].css
    assert snapshot.sheets[1].media == "print"
    assert snapshot.sheets[1].css.startswith("@media screen {")
    assert snapshot.fingerprint == {"scheme": "light", "samples": []}


def test_unreadable_sheets_are_fetched_and_failures_mark_it_incomplete() -> None:
    fetched: list[str] = []

    async def fetch(url: str) -> str | None:
        fetched.append(url)
        return "c{color:green}" if url.endswith("ok.css") else None

    raw = {
        "parts": [
            {"kind": "fetch", "href": "https://cdn.test/ok.css", "media": "", "wrappers": []},
            {"kind": "fetch", "href": "https://cdn.test/gone.css", "media": "", "wrappers": []},
        ],
        "incomplete": False,
    }
    snapshot = _run(ss.build_snapshot(raw, fetch))
    assert fetched == ["https://cdn.test/ok.css", "https://cdn.test/gone.css"]
    assert [s.css for s in snapshot.sheets] == ["c{color:green}"]
    assert not snapshot.complete


def test_bounds_skip_what_is_over_and_record_it() -> None:
    big = "a{content:'" + "x" * (ss.MAX_SHEET_BYTES + 10) + "'}"
    part = {"kind": "text", "base": None, "href": None, "media": "", "wrappers": []}
    over_sheet = _run(
        ss.build_snapshot({"parts": [{**part, "text": big}, {**part, "text": "b{}"}]}, _no_fetch)
    )
    assert [s.css for s in over_sheet.sheets] == ["b{}"]
    assert not over_sheet.complete

    chunk = "a{content:'" + "x" * (ss.MAX_SHEET_BYTES - 100) + "'}"
    # One more near-full sheet than the page bound holds, whatever the bounds are.
    fits = ss.MAX_PAGE_BYTES // ss.MAX_SHEET_BYTES
    over_page = _run(
        ss.build_snapshot({"parts": [{**part, "text": chunk}] * (fits + 1)}, _no_fetch)
    )
    assert len(over_page.sheets) == fits
    assert not over_page.complete

    many = _run(
        ss.build_snapshot({"parts": [{**part, "text": "a{}"}] * (ss.MAX_SHEETS + 5)}, _no_fetch)
    )
    assert len(many.sheets) == ss.MAX_SHEETS
    assert not many.complete

    # The page itself reported a bound it hit.
    flagged = _run(ss.build_snapshot({"parts": [], "incomplete": True}, _no_fetch))
    assert not flagged.complete


def test_a_malformed_evaluate_result_is_no_snapshot() -> None:
    assert _run(ss.build_snapshot(None, _no_fetch)) is None
    assert _run(ss.build_snapshot("nope", _no_fetch)) is None


class _Response:
    def __init__(self, status: int, body: str) -> None:
        self.status = status
        self.ok = 200 <= status < 300
        self._body = body.encode()
        # A redirect's body is where it leads.
        self.headers: dict[str, str] = {"location": body} if 300 <= status < 400 else {}

    async def body(self) -> bytes:
        return self._body

    async def dispose(self) -> None:
        return None


class _Request:
    def __init__(self, sheets: dict[str, tuple[int, str]]) -> None:
        self.sheets = sheets
        self.calls: list[str] = []

    async def get(self, url: str, **_: Any) -> _Response:
        self.calls.append(url)
        await asyncio.sleep(0)
        status, body = self.sheets.get(url, (404, ""))
        return _Response(status, body)


def test_the_cache_fetches_each_sheet_once_and_inlines_its_imports() -> None:
    request = _Request(
        {
            "https://cdn.test/css/site.css": (
                200,
                "@import 'parts/base.css' screen;\na{background:url(a.png)}",
            ),
            "https://cdn.test/css/parts/base.css": (200, "b{background:url(b.png)}"),
        }
    )
    cache = ss.SheetCache()

    async def run() -> list[str | None]:
        url = "https://cdn.test/css/site.css"
        together = await asyncio.gather(*(cache.get(request, url) for _ in range(3)))  # type: ignore[arg-type]
        later = await cache.get(request, url)  # type: ignore[arg-type]
        return [*together, later]

    results = asyncio.run(run())
    assert len(set(results)) == 1
    text = results[0]
    assert text is not None
    assert request.calls == ["https://cdn.test/css/site.css", "https://cdn.test/css/parts/base.css"]
    # The import, in place, wrapped in its media, with its own URLs resolved
    # against its own address.
    assert text.index("@media screen") < text.index("a{background")
    assert 'url("https://cdn.test/css/parts/b.png")' in text
    assert 'url("https://cdn.test/css/a.png")' in text


def test_a_redirected_sheet_finds_its_images_and_imports_where_it_led() -> None:
    request = _Request(
        {
            "https://cdn.test/lib/site.css": (302, "/lib@2/css/site.css"),
            "https://cdn.test/lib@2/css/site.css": (
                200,
                "@import 'base.css';\na{background:url(a.png)}",
            ),
            "https://cdn.test/lib@2/css/base.css": (200, "b{color:red}"),
        }
    )

    text = asyncio.run(ss.SheetCache().get(request, "https://cdn.test/lib/site.css"))  # type: ignore[arg-type]

    assert text == 'b{color:red}\na{background:url("https://cdn.test/lib@2/css/a.png")}'


def test_a_redirected_sheet_in_a_circle_is_read_once() -> None:
    """A browser skips an import of a sheet further out, by either address: the
    one that was asked for, and the one the sheet came from in the end."""
    first, last = "https://cdn.test/lib/site.css", "https://cdn.test/lib@2/css/site.css"
    part = "https://cdn.test/lib@2/css/part.css"
    circle = '@import "site.css" layer(theme);@import "/lib/site.css" layer(theme);'
    request = _Request(
        {
            first: (302, last),
            last: (200, f'{circle}@import "part.css";\np{{color:red}}'),
            part: (200, f"{circle}\ni{{color:blue}}"),
        }
    )

    async def run() -> str | None:
        async with asyncio.timeout(5):
            return await ss.SheetCache().get(request, first)  # type: ignore[arg-type]

    assert asyncio.run(run()) == "i{color:blue}\np{color:red}"
    assert request.calls == [first, last, part]


def test_an_import_or_a_redirect_that_is_no_address_costs_nothing_else() -> None:
    request = _Request(
        {
            "https://cdn.test/site.css": (200, "@import 'http://[site/x.css';\na{color:red}"),
            "https://cdn.test/lost.css": (302, "http://[site/x.css"),
        }
    )
    cache = ss.SheetCache()

    async def run() -> list[str | None]:
        names = ("site.css", "lost.css") * 2
        return [await cache.get(request, f"https://cdn.test/{name}") for name in names]  # type: ignore[arg-type]

    assert asyncio.run(run()) == ["a{color:red}", None] * 2
    # Each was asked for once, not again for the next page.
    assert request.calls == ["https://cdn.test/site.css", "https://cdn.test/lost.css"]


def test_the_cache_remembers_http_failures_and_refuses_other_schemes() -> None:
    request = _Request({})
    cache = ss.SheetCache()

    async def run() -> tuple[str | None, str | None, str | None]:
        first = await cache.get(request, "https://cdn.test/missing.css")  # type: ignore[arg-type]
        second = await cache.get(request, "https://cdn.test/missing.css")  # type: ignore[arg-type]
        local = await cache.get(request, "file:///etc/passwd")  # type: ignore[arg-type]
        return first, second, local

    assert asyncio.run(run()) == (None, None, None)
    assert request.calls == ["https://cdn.test/missing.css"]


def test_sheets_that_import_each_other_are_read_to_the_end() -> None:
    """A browser skips the import that closes the circle. Waiting for it held
    the page, and its worker, for ever; so did two pages whose sheets cross."""
    a, b = "https://cdn.test/a.css", "https://cdn.test/b.css"
    request = _Request(
        {
            a: (200, '@import "b.css";\np{color:red}'),
            b: (200, '@import "a.css";\ni{color:blue}'),
        }
    )
    cache = ss.SheetCache()

    async def run() -> list[str | None]:
        async with asyncio.timeout(5):
            together = await asyncio.gather(cache.get(request, a), cache.get(request, b))  # type: ignore[arg-type]
            return [*together, await cache.get(request, b)]  # type: ignore[arg-type]

    first, second, later = asyncio.run(run())
    assert first == "i{color:blue}\np{color:red}"
    # Inside "a", "b" goes without the rules of "a". A page that links to "b"
    # itself gets them.
    assert second == later == "p{color:red}\ni{color:blue}"
    assert sorted(request.calls) == [a, b]


@pytest.mark.parametrize(("sheets", "read"), [(6, True), (8, False)])
def test_many_sheets_that_import_each_other_cost_one_request_each(sheets: int, read: bool) -> None:
    """A sheet stands in its page once for every way that leads to it: 326 times
    for six, 13,700 times for eight, which is past the limit."""
    urls = [f"https://cdn.test/{number}.css" for number in range(sheets)]
    request = _Request(
        {
            url: (200, "".join(f'@import "{other}";' for other in urls if other != url) + "p{}")
            for url in urls
        }
    )

    async def run() -> str | None:
        async with asyncio.timeout(5):
            return await ss.SheetCache().get(request, urls[0])  # type: ignore[arg-type]

    text = asyncio.run(run())
    assert (text.count("p{}") if text else None) == (326 if read else None)
    assert sorted(request.calls) == urls


def test_pages_that_share_an_import_share_its_request() -> None:
    base = "https://cdn.test/base.css"
    pages = [f"https://cdn.test/page-{number}.css" for number in range(6)]
    request = _Request(dict.fromkeys(pages, (200, '@import "base.css";p{}')) | {base: (200, "i{}")})
    cache = ss.SheetCache()

    async def run() -> list[str | None]:
        return await asyncio.gather(*(cache.get(request, page) for page in pages))  # type: ignore[arg-type]

    assert asyncio.run(run()) == ["i{}\np{}"] * 6
    assert request.calls.count(base) == 1


def test_a_sheet_of_nothing_but_imports_counts_towards_the_memory_limit() -> None:
    urls = [f"https://cdn.test/{number}.css" for number in range(3)]
    base = "https://cdn.test/base.css"
    request = _Request(dict.fromkeys(urls, (200, '@import "base.css";')) | {base: (200, "i{}")})
    # Room for one of them and the sheet they import.
    cache = ss.SheetCache(max_bytes=50)

    async def run() -> None:
        for _ in range(2):
            for url in urls:
                assert await cache.get(request, url) == "i{}"  # type: ignore[arg-type]

    asyncio.run(run())
    assert [request.calls.count(url) for url in (base, *urls)] == [1, 1, 2, 2]


def test_imports_past_the_size_limit_are_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """They are counted as they come. Joined first, one sheet of 9 MB that is
    imported 2,000 times would need 18 GB before it is refused."""
    monkeypatch.setattr(ss, "MAX_SHEET_BYTES", 1_000)
    top, big = "https://cdn.test/top.css", "https://cdn.test/big.css"
    request = _Request(
        {
            top: (200, '@import "big.css";@import "big.css";@import "small.css";'),
            big: (200, "p{}" * 200),
        }
    )
    assert asyncio.run(ss.SheetCache().get(request, top)) is None  # type: ignore[arg-type]
    assert request.calls == [top, big]


def test_a_sheet_that_imports_itself_is_fetched_once() -> None:
    url = "https://cdn.test/site.css"
    request = _Request({url: (200, '@import "site.css";\np{color:red}')})
    cache = ss.SheetCache()

    async def run() -> list[str | None]:
        async with asyncio.timeout(5):
            return [await cache.get(request, url) for _ in range(2)]  # type: ignore[arg-type]

    assert asyncio.run(run()) == ["p{color:red}"] * 2
    assert request.calls == [url]


def test_a_page_that_waits_for_a_sheet_reads_it_itself_when_the_first_page_is_cut_off() -> None:
    class FirstNeverAnswered(_Request):
        async def get(self, url: str, **kwargs: Any) -> _Response:
            if url not in self.calls:
                self.calls.append(url)
                await asyncio.Event().wait()
            return await super().get(url, **kwargs)

    url = "https://cdn.test/site.css"
    request = FirstNeverAnswered({url: (200, "p{color:red}")})
    cache = ss.SheetCache()

    async def run() -> str | None:
        first = asyncio.create_task(cache.get(request, url))  # type: ignore[arg-type]
        await asyncio.sleep(0)
        second = asyncio.create_task(cache.get(request, url))  # type: ignore[arg-type]
        await asyncio.sleep(0)
        assert request.calls == [url]  # One request for both, until the first is cut off.
        first.cancel()
        async with asyncio.timeout(5):
            return await second

    assert asyncio.run(run()) == "p{color:red}"


def test_a_sheet_is_not_kept_as_failed_when_the_page_closed_during_an_import() -> None:
    class ClosingPage(_Request):
        async def get(self, url: str, **kwargs: Any) -> _Response:
            if url.endswith("base.css") and url not in self.calls:
                self.calls.append(url)
                raise RuntimeError("Target page, context or browser has been closed")
            return await super().get(url, **kwargs)

    url = "https://cdn.test/site.css"
    request = ClosingPage(
        {
            url: (200, '@import "base.css";\np{color:red}'),
            "https://cdn.test/base.css": (200, "i{color:blue}"),
        }
    )
    cache = ss.SheetCache()

    async def run() -> list[str | None]:
        return [await cache.get(request, url) for _ in range(2)]  # type: ignore[arg-type]

    assert asyncio.run(run()) == [None, "i{color:blue}\np{color:red}"]


def test_a_sheet_is_not_fetched_from_an_address_the_scan_may_not_load() -> None:
    """Directly or through a redirect; a redirect elsewhere still works."""
    from audit.protected.egress import ScanAddressRule

    request = _Request(
        {
            "https://cdn.test/moved.css": (302, "/site.css"),
            "https://cdn.test/site.css": (200, "a{color:red}"),
            "https://cdn.test/private.css": (302, "http://10.0.0.1/secret.css"),
            "http://10.0.0.1/secret.css": (200, "b{color:blue}"),
        }
    )
    rule = ScanAddressRule("https://www.test/", resolver=lambda _host: ("8.8.8.8",))
    cache = ss.SheetCache(address_rule=rule)

    async def run() -> list[str | None]:
        return [
            await cache.get(request, url)  # type: ignore[arg-type]
            for url in (
                "https://cdn.test/moved.css",
                "https://cdn.test/private.css",
                "http://10.0.0.1/secret.css",
            )
        ]

    assert asyncio.run(run()) == ["a{color:red}", None, None]
    assert "http://10.0.0.1/secret.css" not in request.calls


def test_a_sign_in_scan_fetches_a_sheet_only_from_where_its_pages_may_load_one() -> None:
    """Public https, also after a redirect and for an import. An address with a token may
    stay, as for the page itself, or the saved copy would lose that sheet."""
    from audit.protected.session import build_manual_auth_policies

    unknown = {"later.test"}

    def look_up(host: str) -> tuple[str, ...]:
        if host in unknown:
            raise OSError("No answer.")
        return ("8.8.8.8",)

    kept, plain = "https://cdn.test/site.css?token=1", "http://cdn.test/site.css"
    private, later = "https://10.0.0.1/site.css", "https://later.test/site.css"
    css = "a{color:red}"
    request = _Request(
        {
            **dict.fromkeys((kept, f"{kept}#v2", plain, private, later), (200, css)),
            "https://cdn.test/moved.css": (302, "/site.css?token=1"),
            "https://cdn.test/to-http.css": (302, plain),
            "https://cdn.test/to-private.css": (302, private),
            "https://cdn.test/imports.css": (200, f'@import "{private}";b{{}}'),
        }
    )
    policies = build_manual_auth_policies(
        approved_target_origins=["https://www.test"], resolver=look_up
    )
    cache = ss.SheetCache(address_rule=policies.scan)

    async def saved(*addresses: str) -> list[str | None]:
        return [await cache.get(request, address) for address in addresses]  # type: ignore[arg-type]

    moved, *refused = (
        f"https://cdn.test/{n}.css" for n in ("moved", "to-http", "to-private", "imports")
    )
    assert asyncio.run(saved(kept, f"{kept}#v2", moved)) == [css] * 3
    assert asyncio.run(saved(plain, private, *refused)) == [None] * 5
    assert not {plain, private} & set(request.calls)

    # A lookup that fails says nothing about the address, so the next page asks again.
    assert asyncio.run(saved(later)) == [None]
    unknown.clear()
    assert asyncio.run(saved(later)) == [css]


def test_an_oversized_fetched_sheet_is_refused() -> None:
    request = _Request({"https://cdn.test/big.css": (200, "x" * (ss.MAX_SHEET_BYTES + 1))})
    cache = ss.SheetCache()
    assert asyncio.run(cache.get(request, "https://cdn.test/big.css")) is None  # type: ignore[arg-type]
