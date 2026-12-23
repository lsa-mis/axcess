"""A flagged element in words: what names a problem, and how the exports describe one."""

from __future__ import annotations

import json

import pytest

from audit.element_words import (
    MAX_TITLE_LENGTH,
    describe_element,
    element_title,
    image_title,
    opening_tag,
    recorded_target,
)


@pytest.mark.parametrize(
    ("code", "title"),
    [
        # What it says, on one line, as a browser would show it.
        ('<a href="/">Partners  &amp;\n friends</a>', "Partners & friends"),
        ('<div><script>var a = "b";</script><style>p{}</style>Hi</div>', "Hi"),
        ('<a class="icon" href="/"><img alt="LSA home" src="x.png"></a>', "LSA home"),
        ('<img src="bus.png" alt="A red bus">', "A red bus"),
        # Its label is what a screen reader says, so it comes before the text.
        ('<a aria-label="Close the menu" href="#">X</a>', "Close the menu"),
        # Its tooltip only when it says nothing itself.
        ('<a href="/" title="Home page"></a>', "Home page"),
        ('<a href="/" title="Opens in a new window">Partners</a>', "Partners"),
        ('<input name="mail" placeholder="Your email">', "Your email"),
        ('<input type="submit" value="Send">', "Send"),
        # What a person typed is theirs, not a name for the field.
        ('<input type="text" value="jo@example.org">', "Text field"),
        # With no words, what it is. Never its class, ID or address.
        ('<a class="nav" href="/x"></a>', "Link"),
        ('<button id="menu"></button>', "Button"),
        ('<input type="checkbox" value="yes">', "Checkbox"),
        ("<h2></h2>", "Heading level 2"),
        ('<div class="promo"></div>', "Part of the page"),
        ("", "Part of the page"),
        ('<html lang="">', "The whole page"),
        ('<body class="home"><h1>Welcome</h1></body>', "The whole page"),
    ],
)
def test_an_elements_title(code: str, title: str) -> None:
    assert element_title("main > *", code) == title


@pytest.mark.parametrize(
    ("code", "title"),
    [
        ('<a class="block" href="/projects"><div class="flex to-', "Link"),
        ('<p>Partners and <a class="more" href="/fri', "Partners and"),
        ("<p>Partners and fri", "Partners and fri…"),
        ('<p title="x">Partners and fri…', "Partners and fri…"),
        ('<button aria-label="Close the me', "Close the me…"),
        ('<div>Hi <script>var a = "b', "Hi"),
        ("<p>Hi</", "Hi"),
    ],
)
def test_code_that_was_cut_off_is_never_a_title(code: str, title: str) -> None:
    """Some checks keep only the start of an element's code, up to 240 characters or more."""
    assert element_title("main > *", code) == title
    assert "<" not in describe_element("main > *", code)


def test_a_list_of_classes_that_was_cut_off_is_still_read() -> None:
    """Without it, two elements of one tag would be one kind, whatever their classes are."""
    assert opening_tag('<div id="a" class="flex gap-2 to-') == (
        "div",
        {"id": "a", "class": "flex gap-2 to-"},
    )


def test_a_long_title_ends_after_a_whole_word() -> None:
    said = "Leading voices in governance and public service across Nepal and the world"
    title = element_title("h2", f"<h2>{said}</h2>")
    assert title == "Leading voices in governance and public service across…"
    # With no word to end after, it is cut to fit.
    title = element_title("p", f"<p>{'x' * 80}</p>")
    assert title == "x" * (MAX_TITLE_LENGTH - 1) + "…"


@pytest.mark.parametrize(
    ("recorded", "title"),
    [
        ({"type": "document"}, "The whole page"),
        ({"type": "text", "data": " Read  more "}, "Read more"),
        (
            {
                "type": "element",
                "name": "button",
                "attributes": [{"name": "aria-label", "value": "Close"}],
            },
            "Close",
        ),
        (
            {"type": "element", "name": "a", "attributes": [{"name": "href", "value": "/x"}]},
            "Link",
        ),
        # Several elements (links that share a name): the first one's.
        ([{"type": "element", "name": "a", "text": "Partners"}, {"name": "a"}], "Partners"),
        (
            {"type": "element", "name": "p", "children": [{"type": "text", "data": "Hello"}]},
            "Hello",
        ),
    ],
)
def test_an_elements_title_from_what_alfa_recorded(recorded: object, title: str) -> None:
    """Alfa saves no code, so its JSON is all there is to read."""
    assert element_title(json.dumps(recorded), "") == title


def test_a_locator_that_starts_with_a_bracket_is_not_alfas_json() -> None:
    """A CSS selector can start with an attribute. It was once read as Alfa's record."""
    assert recorded_target('[href="/"]') is None
    assert recorded_target('[data-options="{1}"]') is None
    assert recorded_target("{not JSON") == {}
    code = '<a class="logo" href="/">Home</a>'
    assert element_title('[href="/"]', code) == "Home"
    assert describe_element('[href="/"]', code) == "link containing “Home” with class “logo”"


def test_an_images_title() -> None:
    assert image_title("A red bus", "ROUTE 9") == "A red bus"
    assert image_title(" ", "BUY  WIDGETS\nNOW") == "BUY WIDGETS NOW"
    assert image_title(None, None) == "Image"


@pytest.mark.parametrize(
    ("selector", "code", "described"),
    [
        (
            "nav > a",
            '<a class="nav top" href="/">Partners</a>',
            "link containing “Partners” with class “nav top”",
        ),
        (
            "#mail",
            '<input id="mail" type="email" name="address">',
            "email input named “address” with ID “mail”",
        ),
        (
            "main > button",
            '<button aria-label="Close">X</button>',
            "button labeled “Close” identified by the recorded page selector",
        ),
        ("main > *", "", "Affected element identified by the recorded page selector"),
    ],
)
def test_how_the_exports_describe_an_element(selector: str, code: str, described: str) -> None:
    assert describe_element(selector, code) == described


def test_the_opening_tag_and_its_attributes() -> None:
    code = '  <IMG  SRC="a.png" Alt=\'Tom &amp; Jo\' hidden> <b class="x">'
    assert opening_tag(code) == ("img", {"src": "a.png", "alt": "Tom & Jo"})
    # The scan cuts long code, so the tag can have no end.
    assert opening_tag('<a href="/" class="x"') == ("a", {"href": "/", "class": "x"})
    assert opening_tag("no code") == ("", {})
