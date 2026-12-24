"""The shared HTML parser: encodings, templates, and the order reports count in."""

from __future__ import annotations

import html
import subprocess
import sys

import pytest

from audit.html_tree import HTMLParser, css_in_turn, find_by_id, link_attribute


def _texts(tree: HTMLParser, selector: str) -> list[str]:
    return [node.text() for node in tree.css(selector)]


# ---- encodings -------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "codec", "text"),
    [
        # Browsers read this as windows-1252, which also has curly quotes.
        ("iso-8859-1", "cp1252", "caf\u00e9 \u201cmenu\u201d"),
        ("iso-8859-9", "cp1254", "\u0130stanbul"),
        ("windows-1251", "cp1251", "\u041f\u0440\u0438\u0432\u0435\u0442"),
        ("windows-874", "cp874", "\u0e44\u0e17\u0e22"),
        ("gb2312", "gb18030", "\u4e2d\u6587"),
        ("big5", "big5", "\u4e2d\u6587"),
        ("euc-kr", "cp949", "\ud55c\uad6d\uc5b4"),
        ("euc-jp", "euc_jp", "\u65e5\u672c\u8a9e"),
        ("Shift_JIS", "cp932", "\u65e5\u672c\u8a9e\u2460"),
        ("x-sjis", "cp932", "\u65e5\u672c\u8a9e"),
        # Written in plain ASCII, so it would pass as UTF-8.
        ("iso-2022-jp", "iso2022_jp", "\u65e5\u672c\u8a9e"),
    ],
)
def test_a_page_is_read_in_the_encoding_it_names(label: str, codec: str, text: str) -> None:
    for meta in (
        f'<meta charset="{label}">',
        f'<meta http-equiv="Content-Type" content="text/html; charset={label}">',
        f"<!-- {'x' * 2000} --><meta charset={label}>",
    ):
        tree = HTMLParser(f'{meta}<img alt="{text}"><p>{text}</p>'.encode(codec))
        assert _texts(tree, "p") == [text]
        assert [img.attributes["alt"] for img in tree.css("img")] == [text]


def test_a_page_saved_as_utf_8_is_not_read_by_its_older_meta_tag() -> None:
    # A page drawn in a browser is saved as UTF-8, and keeps the tag it had.
    tree = HTMLParser('<meta charset="iso-8859-1"><p>caf\u00e9</p>'.encode())
    assert _texts(tree, "p") == ["caf\u00e9"]


@pytest.mark.parametrize("codec", ["utf-8-sig", "utf-16"])
def test_a_byte_order_mark_decides_the_encoding(codec: str) -> None:
    tree = HTMLParser('<meta charset="koi8-r"><p>caf\u00e9</p>'.encode(codec))
    assert _texts(tree, "body") == ["caf\u00e9"]  # and the mark is not text


@pytest.mark.parametrize(
    "name", ["utf-8", "punycode", "unicode_escape", "utf-7", "rot13", "cp037", "nonsense"]
)
def test_a_byte_that_cannot_be_read_costs_one_letter(name: str) -> None:
    # A page also cannot pick a codec of Python's that no browser reads.
    page = f'<meta charset="{name}"><a href="/x" title="caf?">caf?</a>'.encode()
    (link,) = HTMLParser(page.replace(b"?", b"\xe9")).css("a")
    assert (link.text(), link.attributes["title"]) == ("caf\ufffd", "caf\ufffd")
    assert link.html == '<a href="/x" title="caf\ufffd">caf\ufffd</a>'


# ---- templates -------------------------------------------------------------


def test_what_a_template_holds_is_searched_in_its_place() -> None:
    page = (
        '<img src="1"><template><img src="2"><template><img src="3"></template></template>'
        '<table><template><tr><td><img src="4"></td></tr></template></table><img src="5">'
    )
    tree = HTMLParser(page)
    assert [img.attributes["src"] for img in tree.css("img")] == ["1", "2", "3", "4", "5"]
    assert [img.attributes["src"] for img in tree.css("template td > img")] == ["4"]
    # The page's code is still what a browser writes, with nothing in it twice.
    assert tree.html == f"<html><head></head><body>{page}</body></html>"


def test_every_template_inside_another_is_searched() -> None:
    tree = HTMLParser("<template><i>x</i>" * 40)
    assert len(tree.css("i")) == 40


def test_nested_templates_cannot_end_the_program() -> None:
    # The parser writes a closed one inside another by calling itself. With a
    # small stack, this many would end Python itself, so another one runs it.
    code = """
import threading
from audit.html_tree import HTMLParser

def read():
    link = HTMLParser("<a href=/x>Text" + "<template>" * 10_000 + "<b>x").css_first("a")
    print(link.html.startswith('<a href="/x">Text<'))

threading.stack_size(512 * 1024)
thread = threading.Thread(target=read)
thread.start()
thread.join()
"""
    done = subprocess.run(  # noqa: S603 - our own code, in this Python
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60
    )
    assert (done.returncode, done.stdout.strip()) == (0, "True"), done.stderr


# ---- finding elements ------------------------------------------------------


def test_matches_are_listed_selector_by_selector() -> None:
    tree = HTMLParser(b'<h2>A</h2><h1 role="heading">B</h1><h2>C</h2>')
    found = css_in_turn(tree, "h1", "h2", "[role=heading]")
    assert [node.text() for node in found] == ["B", "A", "C", "B"]


@pytest.mark.parametrize(
    "element_id", ["main", ":r1:", "1st", "a.b", "a/b", "\u00e9t\u00e9", 'say"hi"', "a\\b"]
)
def test_an_element_is_found_by_its_exact_id(element_id: str) -> None:
    tree = HTMLParser(
        f'<p id="{html.escape(element_id.upper())}!">Other</p><p id="MAIN">Other case</p>'
        f'<p id="{html.escape(element_id)}">This</p>'
    )
    found = find_by_id(tree, element_id)
    assert found is not None
    assert found.text() == "This"
    assert find_by_id(tree, "missing") is None


def test_a_link_drawn_in_an_svg_gives_its_address_and_title() -> None:
    tree = HTMLParser(
        '<svg><a xlink:href="/old" xlink:title="Map"></a>'
        '<a xlink:href="/old" href="/new"></a></svg>'
        '<a href="/page" title="Page"></a><a name="top"></a>'
        '<a xlink:href="/no" xlink:title="No"><b href="/no" title="No"></b></a>'
    )
    links = tree.css("a")
    # With both, a browser follows the one without the prefix. On an ordinary
    # link, the last one here, it ignores the prefixed names.
    assert [link_attribute(a, "href") for a in links] == ["/old", "/new", "/page", None, None]
    assert [link_attribute(a, "title") for a in links] == ["Map", None, "Page", None, None]
