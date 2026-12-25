"""The shared HTML parser: encodings, templates, and the order reports count in."""

from __future__ import annotations

import html
import subprocess
import sys
import time

import pytest

from audit.html_tree import (
    _CODECS,
    _NAMES,
    HTMLParser,
    as_utf_8,
    css_in_turn,
    find_by_id,
    link_attribute,
)


def _texts(tree: HTMLParser, selector: str) -> list[str]:
    return [node.text() for node in tree.css(selector)]


# ---- encodings -------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "codec", "text"),
    [
        # Browsers read this as windows-1252, which also has curly quotes.
        ("iso-8859-1", "cp1252", "caf\u00e9 \u201cmenu\u201d"),
        # Names that Python does not know.
        ("iso88591", "cp1252", "caf\u00e9"),
        ("x-user-defined", "cp1252", "caf\u00e9"),
        ("visual", "iso8859-8", "\u05e9\u05dc\u05d5\u05dd"),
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
        f'<?xml version="1.0" encoding="{label}"?>',
    ):
        sent = f'{meta}<img alt="{text}"><p>{text}</p>'.encode(codec)
        # As a scan keeps it, and as an older report can hold it.
        for saved in (as_utf_8(sent), sent):
            tree = HTMLParser(saved)
            assert _texts(tree, "p") == [text]
            assert [img.attributes["alt"] for img in tree.css("img")] == [text]


def test_each_name_stands_for_one_encoding_that_python_reads() -> None:
    assert len(_CODECS) == sum(len(names.split()) for names in _NAMES.values())
    for name, codec in _CODECS.items():
        assert as_utf_8("abc".encode(codec), f"text/html; charset={name}") == b"abc"


@pytest.mark.parametrize(
    "head",
    [
        '<!-- <meta charset="windows-1251"> -->',
        "<script>var a = '<meta charset=\"windows-1251\">'</script>",
        '<title><meta charset="windows-1251"></title>',
        '<meta name="x" data-charset="windows-1251">',
        '<meta name="description" content="charset=windows-1251">',
        '<meta charset="nonsense">',
        "<meta charset>",
    ],
)
def test_only_a_tag_that_names_a_known_encoding_counts(head: str) -> None:
    page = f'{head}<meta charset="windows-1252"><p>caf\u00e9</p>'.encode("cp1252")
    assert _texts(HTMLParser(page), "p") == ["caf\u00e9"]


@pytest.mark.parametrize(
    "place",
    [
        "<template>{}</template>",
        "<template><template>{}</template></template>",
        "<table><template>{}</template></table>",
        "<frameset>{}<frame></frameset>",
        "<frameset><frame></frameset>{}",
    ],
)
def test_a_tag_counts_where_the_page_itself_does_not_show_it(place: str) -> None:
    """A browser looks for the tag before it builds the page."""
    page = place.format('<meta charset="iso-8859-2">') + '<a href="/\u0141\u00f3d\u017a">x</a>'
    assert as_utf_8(page.encode("iso8859-2")).decode() == page


_XML = '<?xml version="1.0" encoding="windows-1251"?>'


@pytest.mark.parametrize(
    ("content_type", "meta", "codec"),
    [
        # What a browser goes by, first to last: the page's mark, the header, the tag.
        ("text/html; charset=windows-1251", "", "cp1251"),
        ("text/html; charset=windows-1251", '<meta charset="koi8-r">', "cp1251"),
        ('text/html;Charset="WINDOWS-1251"', "", "cp1251"),
        ("text/html; charset=nonsense", '<meta charset="koi8-r">', "koi8_r"),
        ("text/html; charset=utf-8", '<meta charset="windows-1251">', "utf-8"),
        ("text/html; charset=windows-1251", '<meta charset="koi8-r">', "utf-8-sig"),
        ("text/html; charset=windows-1251", '<meta charset="koi8-r">', "utf-16"),
        # Only the parameter itself counts, and the first one.
        ("text/html; x-charset=windows-1251; charset=utf-8", "", "utf-8"),
        ('text/html; note="a;charset=windows-1251"; charset=utf-8', "", "utf-8"),
        ("text/html; charset=utf-8; charset=windows-1251", "", "utf-8"),
        ("text/html; charset; charset=utf-8", '<meta charset="koi8-r">', "utf-8"),
        # With a space before the "=" it is another parameter. Its value is skipped whole.
        ("text/html; charset = windows-1251", '<meta charset="koi8-r">', "koi8_r"),
        ('text/html; charset ="a;charset=windows-1251"; charset=utf-8', "", "utf-8"),
        # Of two headers the last one counts, or the one before it, if that has its type.
        ("text/html; charset=koi8-r, text/html; charset=windows-1251", "", "cp1251"),
        ("text/html; charset=windows-1251, text/html", '<meta charset="koi8-r">', "cp1251"),
        ("text/plain; charset=windows-1251, text/html", '<meta charset="koi8-r">', "koi8_r"),
        # The tag counts before the XML declaration, but not in XHTML.
        ("text/html", f'{_XML}<meta charset="koi8-r">', "koi8_r"),
        ("application/xhtml+xml", f'{_XML}<meta charset="koi8-r">', "cp1251"),
        ("Application/XHTML+XML; charset=koi8-r", _XML, "koi8_r"),
        # UTF-16 shows in the first letters, with no mark too. In a tag it means UTF-8.
        ("text/html", "", "utf-16-le"),
        ("text/html; charset=utf-8", '<meta charset="koi8-r">', "utf-16-be"),
        ("text/html", '<meta charset="utf-16"><meta charset="koi8-r">', "utf-8"),
    ],
)
def test_a_sent_page_is_kept_in_utf_8(content_type: str, meta: str, codec: str) -> None:
    word = "\u041f\u0440\u0438\u0432\u0435\u0442"
    kept = as_utf_8(f"{meta}<p>{word}</p>".encode(codec), content_type)
    assert f"<p>{word}</p>" in kept.decode()
    assert _texts(HTMLParser(kept), "p") == [word]


def test_a_sent_page_that_would_pass_as_utf_8_is_read_as_it_says() -> None:
    kept = as_utf_8(b"<meta charset=big5><p>\xc2\xa9</p>")
    assert _texts(HTMLParser(kept), "p") == ["\u7a62"]


@pytest.mark.parametrize(
    ("name", "sent", "text"),
    [
        # Signs that Windows added, which Python's codecs do not know.
        (
            "euc-jp",
            b"\xad\xa1\xad\xea\xf9\xa1\xfc\xe2\xc6\xfc\xcb\xdc",
            "\u2460\u3231\u7e8a\u9ad9\u65e5\u672c",
        ),
        ("iso-2022-jp", b"\x1b$B\x2d\x21\x46\x7c\x1b(I1\x1b(B", "\u2460\u65e5\uff71"),
        ("big5", b"\xa3\xe1\xc5\x77", "\u20ac\u6b61"),
        # On its own the byte 80 is a sign. After another byte it is half of a letter.
        ("gb2312", b"100\x80\x81\x80\xc6\xf0", "100\u20ac\u4e90\u8d77"),
        # Signs that Python's codecs read as others.
        ("euc-jp", b"\xa1\xc1\xa1\xdd", "\uff5e\uff0d"),
        ("gbk", b"\xa3\xa0\xc6\xf0", "\u3000\u8d77"),
        ("koi8-u", b"\xd7 \xae\xd3\xa6\xc8", "\u0432 \u045e\u0441\u0456\u0445"),
        # A letter that nobody knows costs one sign, and nothing of what follows it.
        ("euc-kr", b"\xc9\xa1\xc8\xaf\xbf\xb5", "\ufffd\ud658\uc601"),
        ("euc-jp", b"\xa9\xa1\xc6\xfc\x8f\xf4\xf4\xcb\xdc", "\ufffd\u65e5\ufffd\u672c"),
        ("euc-jp", b"\x93\xc6\xfc\xcb\xdc\x94", "\ufffd\u65e5\u672c\ufffd"),
        ("shift_jis", b"\x85\xa0\x93\xfa", "\ufffd\u65e5"),
        ("gb18030", b"\xfe\x39\xfe\x39\xc6\xf0", "\ufffd\u8d77"),
        ("iso-2022-jp", b"\x1b$B\x21\x80\x46\x7c\x1b(B", "\ufffd\u65e5"),
        # In ISO-2022-JP, bytes are Japanese only after an escape that says so.
        ("iso-2022-jp", b"caf\xc6\xfc", "caf\ufffd\ufffd"),
        ("iso-2022-jp", b"\x1b(I1z2\x1b(B", "\uff71\ufffd\uff72"),
        ("iso-2022-jp", b"a\x1bb \x1b$B\x46\x7c\x1b(B", "a\ufffdb \u65e5"),
        # An escape right after another one, and a line break or a tab inside Japanese.
        ("iso-2022-jp", b"\x1b$B\x46\x7c\x1b(B\x1b$B\x4b\x5c\x1b(B", "\u65e5\ufffd\u672c"),
        ("iso-2022-jp", b"\x1b(B\x1b(J\x1b(Ba\n\tb", "\ufffd\ufffda\n\tb"),
        ("iso-2022-jp", b"\x1b$B\x46\x7c\n\x4b\x5c\x1b(B", "\u65e5\ufffd\u672c"),
        ("iso-2022-jp", b"\x1b(I1\t2\x1b(B", "\uff71\ufffd\uff72"),
        # A byte that stands for no letter.
        ("windows-1252", b"\xe2\x80\x9d", "\u00e2\u20ac\x9d"),
        ("windows-1253", b"\xaa\xe1", "\ufffd\u03b1"),
        # The first of these four can also be half of a letter.
        ("shift_jis", b"\xa0\xfd\xfe\xff \x81\xa0", "\ufffd\ufffd\ufffd\ufffd \u25a1"),
    ],
)
def test_each_letter_is_the_one_a_browser_reads(name: str, sent: bytes, text: str) -> None:
    page = b'<a title="' + sent + b'">' + sent + b"</a>"
    (link,) = HTMLParser(as_utf_8(page, f"text/html; charset={name}")).css("a")
    assert (link.text(), link.attributes["title"]) == (text, text)


@pytest.mark.parametrize(
    ("text", "codec"),
    [
        # Western letters: what browsers fall back to.
        ("caf\u00e9", "cp1252"),
        ("\u201cAu\u00dfer sch\u00f6nen B\u00fcchern\u201d \u2013 5 \u20ac", "cp1252"),
        ("\u00c5\u00c4\u00d6, \u00e5\u00e4\u00f6 och f\u00f6r, l\u00e4sa, sm\u00e5", "cp1252"),
        ("one\u00a0\u00a0\u00a0\u00a0two", "cp1252"),
        # Signs between fixed spaces, which are Russian letters in cp866.
        ("Caf\u00e9, Copyright\u00a0\u00a9\u00a02024", "cp1252"),
        ("\u00ab\u00a0\u00e0\u00a0l\u2019\u00e9cole\u00a0\u00bb", "cp1252"),
        ("\u00a7\u00a7\u00a0823", "cp1252"),
        # Russian: guessed, as browsers do.
        ("\u0420\u0430\u0437\u0434\u0435\u043b, \u041e \u043d\u0430\u0441", "cp1251"),
        ("\u0420\u0430\u0437\u0434\u0435\u043b, \u041e \u043d\u0430\u0441", "koi8_r"),
        ("\u0420\u0430\u0437\u0434\u0435\u043b, \u041e \u043d\u0430\u0441", "iso8859-5"),
        ("\u0420\u0430\u0437\u0434\u0435\u043b, \u041e \u043d\u0430\u0441", "cp866"),
        ("caf\u00e9", "utf-8"),
        # The sign for a lost letter, in the page itself.
        ("caf\ufffd", "utf-8"),
    ],
)
def test_a_sent_page_that_names_no_encoding_is_read_by_its_letters(text: str, codec: str) -> None:
    page = f'<a href="/{text}" title="{text}">{text}</a>'
    for content_type in ("text/html", "text/html; charset=nonsense"):
        assert as_utf_8(page.encode(codec), content_type).decode() == page


@pytest.mark.parametrize(
    ("place", "name", "codec", "text"),
    [
        ("<!-- {} -->", "windows-1255", "cp1255", "\u05e9\u05dc\u05d5\u05dd"),
        ("<script>document.write('{}')</script>", "euc-kr", "cp949", "Web\uc18c\uc2dd"),
        ("<textarea>{}</textarea>", "iso-8859-2", "iso8859-2", "\u0141\u00f3d\u017a"),
        ("<!-- {} -->", "shift_jis", "cp932", "Online\u8868\u793aWeb"),
        # The letters come first: these are in UTF-8, or do not fit the tag.
        ("<!-- {} -->", "windows-1251", "utf-8", "caf\u00e9"),
        ("<!-- {} -->", "windows-1251", "cp1252", "caf\u00e9"),
        ("<!-- {} -->", "euc-kr", "cp1252", "na\u00efve"),
        ("<!-- {} -->", "euc-kr", "cp1252", "\u00a9"),
        ("<!-- {} -->", "koi8-r", "cp1252", "\u00a9"),
        ("<!-- {} -->", "gbk", "cp1252", "\u00c9cole"),
        ("<!-- {} -->", "iso-8859-2", "cp1252", "\u201cMenu\u201d"),
    ],
)
def test_a_tag_that_browsers_skip_helps_only_with_the_guess(
    place: str, name: str, codec: str, text: str
) -> None:
    page = place.format(f'<meta charset="{name}">') + f'<a href="/{text}">{text}</a>'
    assert as_utf_8(page.encode(codec), "text/html").decode() == page


@pytest.mark.parametrize(
    ("header", "codec", "text"),
    [
        ("charset = windows-1250", "cp1250", "\u0141\u00f3d\u017a"),
        ("charset\t=\t'windows-1250'", "cp1250", "\u0141\u00f3d\u017a"),
        ("charset: euc-kr", "cp949", "Web\uc18c\uc2dd"),
        # It can be wrong and nobody notices, so all that the letters show comes first.
        ("charset = iso-8859-1", "utf-8", "caf\u00e9"),
        ("charset = iso-8859-1", "cp1251", "\u0420\u0430\u0437\u0434\u0435\u043b"),
        ("charset = windows-1251", "cp1252", "caf\u00e9"),
        ("charset = utf-16", "cp1252", "caf\u00e9"),
        ("charset = euc-kr", "cp1252", "\u00a9"),
    ],
)
def test_a_header_that_browsers_do_not_read_helps_only_with_the_guess(
    header: str, codec: str, text: str
) -> None:
    """PR #167 review: without it, Polish was read as a Western language."""
    page = f'<a href="/{text}">{text}</a>'
    assert as_utf_8(page.encode(codec), f"text/html; {header}").decode() == page


@pytest.mark.parametrize("codec", ["utf-8", "cp1255"])
def test_in_xhtml_every_tag_helps_only_with_the_guess(codec: str) -> None:
    """Browsers go by the server and the XML declaration there, or read UTF-8."""
    page = '<meta charset="windows-1255"/><p>\u05e9\u05dc\u05d5\u05dd</p>'
    assert as_utf_8(page.encode(codec), "application/xhtml+xml").decode() == page


def test_a_damaged_page_in_utf_8_stays_in_utf_8() -> None:
    page = "<p>D\u00e9j\u00e0 vu</p>".encode()
    # One stray byte, and a page cut off in the middle of a letter.
    assert as_utf_8(page + b"caf\xe9").decode() == "<p>D\u00e9j\u00e0 vu</p>caf\ufffd"
    assert as_utf_8(page + b"caf\xc3").decode() == "<p>D\u00e9j\u00e0 vu</p>caf\ufffd"


@pytest.mark.parametrize(
    ("sent", "text"),
    [
        # One, two and three bytes of a letter that has four.
        (b"\x94", "\ufffd"),
        (b"\x94\x39", "\ufffd"),
        (b"\x94\x39\xfc", "\ufffd"),
        # Not such a letter: what comes after the first byte is read as it is.
        (b"\x94\x39a", "\ufffd9a"),
    ],
)
def test_a_letter_cut_off_at_the_end_of_a_page_costs_one_sign(sent: bytes, text: str) -> None:
    kept = as_utf_8(b"<p>caf" + sent, "text/html; charset=gb18030")
    assert _texts(HTMLParser(kept), "p") == [f"caf{text}"]


def test_a_long_run_of_one_character_does_not_hold_up_a_scan() -> None:
    # A pattern that tries every way to share out the spaces needs hours here.
    spaces = " " * 1_000_000
    for page in (
        f"<meta charset={spaces}\u00e9>",
        f'<meta http-equiv=content-type content="charset={spaces}\u00e9">',
    ):
        assert as_utf_8(page.encode("cp1252")).decode() == page
    for run in (spaces, ";" * 1_000_000, ';a="' * 300_000, 'a="' + "\\" * 1_000_000):
        assert as_utf_8(b"caf\xe9", f"text/html;{run}").decode() == "caf\u00e9"
    # Nor one that reads the whole page again for each name in a header.
    page = "caf\u00e9 " * 200_000
    assert as_utf_8(page.encode("cp1252"), "text/html;" + "koi8-r " * 100_000).decode() == page
    # Nor one that reads a long text without spaces again from each of its letters.
    page = "\u65e5" * 400_000
    assert as_utf_8(page.encode("cp932"), "text/html; charset = shift_jis").decode() == page


def test_a_page_saved_as_utf_8_is_not_read_by_its_older_meta_tag() -> None:
    # A page drawn in a browser is saved as UTF-8, and keeps the tag it had.
    for name, text in (
        ("iso-8859-1", "caf\u00e9"),
        ("iso-2022-jp", "\u65e5\u672c"),
        ("iso-2022-jp", "\x1b[31mred"),
        # In this encoding, Japanese stands between two escapes. A page can show one of
        # them, or a word of it, but most of its letters are in UTF-8.
        ("iso-2022-jp", "\u65e5\u672c \x1b$B"),
        ("iso-2022-jp", "\u65e5\u672c \x1b$BF|\x1b(B"),
    ):
        tree = HTMLParser(f'<meta charset="{name}"><p>{text}</p>'.encode())
        assert _texts(tree, "p") == [text]


def test_an_older_japanese_page_can_hold_a_sign_in_utf_8() -> None:
    """Such as in a footer that another program put in. The rest is ISO-2022-JP."""
    page = '<meta charset="iso-2022-jp"><h1>\u65e5\u672c</h1>'.encode("iso2022_jp")
    assert _texts(HTMLParser(page + "<p>\u00a9</p>".encode()), "h1") == ["\u65e5\u672c"]


@pytest.mark.parametrize(
    ("name", "codec", "by_chance"),
    [("utf-16le", "utf-16-le", "\u80c5"), ("utf-16be", "utf-16-be", "\uc288")],
)
def test_utf_16_without_a_mark_is_read(name: str, codec: str, by_chance: str) -> None:
    # As an older report can hold it. Every byte of it passes as UTF-8 too: plain
    # letters always, and this other one by chance.
    for text in ("Help", by_chance):
        sent = f'<a href="/help">{text}</a>'.encode(codec)
        assert sent.decode("utf-8")
        assert _texts(HTMLParser(sent), 'a[href="/help"]') == [text]
    # A page that does not start with plain letters is read as its server says.
    word = "\u041f\u0440\u0438\u0432\u0435\u0442"
    assert as_utf_8(word.encode(codec), f"text/html; charset={name}").decode() == word


@pytest.mark.parametrize("codec", ["utf-8-sig", "utf-16"])
def test_a_byte_order_mark_decides_the_encoding(codec: str) -> None:
    tree = HTMLParser('<meta charset="koi8-r"><p>caf\u00e9</p>'.encode(codec))
    assert _texts(tree, "body") == ["caf\u00e9"]  # and the mark is not text


@pytest.mark.parametrize(
    ("name", "read"),
    [
        ("utf-8", "caf\ufffd"),
        # A page cannot pick a codec of Python's that no browser reads.
        *(
            (name, "caf\u00e9")
            for name in ("punycode", "unicode_escape", "utf-7", "rot13", "cp037")
        ),
    ],
)
def test_a_byte_that_cannot_be_read_costs_one_letter(name: str, read: str) -> None:
    page = f'<meta charset="{name}"><a href="/x" title="caf?">caf?</a>'.encode()
    (link,) = HTMLParser(page.replace(b"?", b"\xe9")).css("a")
    assert (link.text(), link.attributes["title"]) == (read, read)
    assert link.html == f'<a href="/x" title="{read}">{read}</a>'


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


def test_nested_templates_take_no_time() -> None:
    """Opened one after the other, these would hold up the whole app for most of a minute."""
    started = time.perf_counter()
    tree = HTMLParser("<template>" * 100_000 + "<b>x")
    assert time.perf_counter() - started < 5
    assert len(tree.css("template")) == 100_000
    assert _texts(tree, "b") == ["x"]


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
    "element_id",
    ["main", ":r1:", "1st", "a.b", "a/b", "\u00e9t\u00e9", 'say"hi"', "a\\b", "a\nb", "a\fb"],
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
