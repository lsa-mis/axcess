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
    tag_and_classes,
)


@pytest.mark.parametrize(
    ("code", "title"),
    [
        # What it says, on one line, as a browser would show it.
        ('<a href="/">Partners  &amp;\n friends</a>', "Partners & friends"),
        ('<div><script>var a = "b";</script><style>p{}</style>Hi</div>', "Hi"),
        ('<a class="icon" href="/"><img alt="LSA home" src="x.png"></a>', "LSA home"),
        ('<img src="bus.png" alt="A red bus">', "A red bus"),
        ('<form><input type="image" src="go.png" alt="Search"></form>', "Search"),
        # Of the first image that has one. On anything else nobody hears it.
        ('<a href="/"><img alt=""><img alt="LSA home"></a>', "LSA home"),
        ('<a href="/"><img data-alt="Loading preview"></a>', "Link"),
        ('<a href="/" alt="Menu"><!-- <img alt="Old logo"> --></a>', "Link"),
        # Its label is what a screen reader says, so it comes before the text.
        ('<a aria-label="Close the menu" href="#">X</a>', "Close the menu"),
        # Its tooltip only when it says nothing itself.
        ('<a href="/" title="Home page"></a>', "Home page"),
        ('<a href="/" title="Opens in a new window">Partners</a>', "Partners"),
        ('<input name="mail" placeholder="Your email">', "Your email"),
        ('<input type="submit" value="Send">', "Send"),
        # What a person typed is theirs, not a name for the field.
        ('<input type="text" value="jo@example.org">', "Text field"),
        ("<textarea>My loan was declined</textarea>", "Text field"),
        ('<textarea aria-label="Your comments">My loan was declined</textarea>', "Your comments"),
        ('<textarea placeholder="Tell us">My loan was declined</textarea>', "Tell us"),
        ("<label>Comments <textarea>My loan was declined</textarea></label>", "Comments"),
        ("<p>Comments <textarea>My loan was declined</textarea> Optional</p>", "Comments Optional"),
        ("<div role='textbox'><p>My loan was declined</p></div>", "Text field"),
        ('<div contenteditable=""><p>My loan was declined</p></div>', "Text field"),
        # A role can be a list, for browsers that do not know the first one.
        ('<div role="searchbox textbox"><p>My loan was declined</p></div>', "Text field"),
        ('<div role="group TextBox" aria-label="Your comments">My loan</div>', "Your comments"),
        ('<p contenteditable="false">Partners</p>', "Partners"),
        # Nor for what the field is in. An editor holds tags like its own.
        (
            '<div>Comments <div contenteditable=""><div>My loan</div><div>was declined</div></div>'
            "<button>Send</button></div>",
            "Comments Send",
        ),
        (
            '<form><h2>Write to us</h2><p role="textbox">My loan was declined</p></form>',
            "Write to us",
        ),
        ('<form><p contenteditable="true"><img alt="My loan"></p></form>', "Form"),
        ('<div>Notes <p role="textbox searchbox">My loan</p> <b>Send</b></div>', "Notes Send"),
        ('<p>Find <input role="searchbox"> a person</p>', "Find a person"),
        ('<div><script>write("<textarea>")</script>Hi</div>', "Hi"),
        # With no words, what it is. Never its class, ID or address.
        ('<a class="nav" href="/x"></a>', "Link"),
        ('<button id="menu"></button>', "Button"),
        ('<input type="checkbox" value="yes">', "Checkbox"),
        ("<h2></h2>", "Heading level 2"),
        ('<div class="promo"></div>', "Part of the page"),
        ("", "Part of the page"),
        ('<html lang="">', "The whole page"),
        ('<body class="home"><h1>Welcome</h1></body>', "The whole page"),
        # A ">" inside a value is not the end of the tag.
        ('<button aria-label="Go > next">Next</button>', "Go > next"),
        ('<p data-when="width > 0">Visible words</p>', "Visible words"),
        ("<a class='a > b' href='/'>It's here</a>", "It's here"),
        ("<p><!-- don't show > this -->Words</p>", "Words"),
        # A tag inside a word does not split it.
        ("<a>P<span>art</span>ners</a>", "Partners"),
        ("<a>Part<wbr>ners</a>", "Partners"),
        ("<h2>Our 1<sup>st</sup> year</h2>", "Our 1st year"),
        ("<p>Page <!-- -->3<!-- --> of 9, count<!-- -->er</p>", "Page 3 of 9, counter"),
        # Two words that only the page's style keeps apart are still two.
        ("<a><span>Partners</span><span>Nov 3</span></a>", "Partners Nov 3"),
        ("<a>Report<span>Opens in a new tab</span></a>", "Report Opens in a new tab"),
        ("<ul><li>one</li><li>two</li></ul>", "one two"),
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
        ('<a href="/"><img src="x.png" alt="A map of the cam', "A map of the cam…"),
        ('<div>Hi <script>var a = "b', "Hi"),
        ("<p>Hi</", "Hi"),
        ('<p>Hi <b data-when="1 > ', "Hi"),
        ("<p>Hi <!-- the menu, for", "Hi"),
        # Inside the code of a letter: "&nb" and "&amp" showed, and "&#82" is "R".
        ("<p>Fish &amp; chips &nb", "Fish & chips…"),
        ("<p>Fish &amp", "Fish…"),
        ("<p>It&#82", "It…"),
        ("<textarea>My loan was decl", "Text field"),
        ("<form>Comments <textarea>My loan was decl", "Comments"),
        ('<form>Comments <div role="textbox"><div>My loan</div> was decl', "Comments"),
    ],
)
def test_code_that_was_cut_off_is_never_a_title(code: str, title: str) -> None:
    """Some checks keep only the start of an element's code, up to 240 characters or more."""
    assert element_title("main > *", code) == title
    assert "<" not in describe_element("main > *", code)


@pytest.mark.parametrize(
    ("code", "made_of"),
    [
        ('<a class="more  big" href="/">Read more</a>', ["a", "big", "more"]),
        ('<A CLASS="menu\n      item" href="/">Home</A>', ["a", "item", "menu"]),
        ('<a href="/">Home</a>', ["a"]),
        ('<a title="A > B" class="menu">Home</a>', ["a", "menu"]),
        # Cut off after its classes: they are all there.
        ('<a class="more" href="/a-very-long-ad', ["a", "more"]),
        # Cut off before them, or inside them: nobody can say what they are.
        ('<a href="/a-very-long-ad', None),
        ('<a href="/" class="mor', None),
        ('<a href="/"', None),
        ("", None),
    ],
)
def test_what_an_element_is_made_of(code: str, made_of: list[str] | None) -> None:
    """None is "not known", never "no classes": that made two different elements one kind."""
    assert tag_and_classes("main > *", code) == made_of


@pytest.mark.parametrize(
    ("attributes", "made_of"),
    [
        ([("class", "icon big"), ("href", "/")], ["a", "big", "icon"]),
        ([("href", "/")], ["a"]),
        # Alfa's record has room for two, and for 120 characters of each.
        ([("id", "menu"), ("href", "/")], None),
        ([("href", "/"), ("class", "flex gap-2 to…")], None),
    ],
)
def test_what_an_element_that_alfa_recorded_is_made_of(
    attributes: list[tuple[str, str]], made_of: list[str] | None
) -> None:
    listed = [{"name": name, "value": value} for name, value in attributes]
    recorded = {"type": "element", "name": "a", "attributes": listed}
    assert tag_and_classes(json.dumps(recorded), "") == made_of


def test_what_alfa_records_without_a_tag() -> None:
    assert tag_and_classes('{"type": "text", "data": "Hi"}', "") == ["text"]
    assert tag_and_classes("{not JSON", "") is None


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
        ({"name": "img", "attributes": [{"name": "alt", "value": "A red bus"}]}, "A red bus"),
        ({"name": "a", "attributes": [{"name": "alt", "value": "Menu"}]}, "Link"),
        # Several elements (links that share a name): the first one's.
        ([{"type": "element", "name": "a", "text": "Partners"}, {"name": "a"}], "Partners"),
        (
            {"type": "element", "name": "p", "children": [{"type": "text", "data": "Hello"}]},
            "Hello",
        ),
        # What a person typed is not a title. In a text area Alfa names it on its own.
        (
            {"type": "text", "path": "/html[1]/body[1]/textarea[1]/text()[1]", "data": "My loan"},
            "Text field",
        ),
        ({"type": "element", "name": "textarea", "text": "My loan"}, "Text field"),
        (
            {
                "type": "element",
                "name": "div",
                "attributes": [{"name": "role", "value": "searchbox textbox"}],
                "text": "My loan",
            },
            "Text field",
        ),
    ],
)
def test_an_elements_title_from_what_alfa_recorded(recorded: object, title: str) -> None:
    """Alfa saves no code, so its JSON is all there is to read."""
    assert element_title(json.dumps(recorded), "") == title


@pytest.mark.parametrize(
    ("selector", "code", "title"),
    [
        ("p", "<p>My loan</p>", "Paragraph"),
        ("h2", '<h2 aria-label="My loan" title="My loan">My loan</h2>', "Heading level 2"),
        ("div", "<div>My loan</div>", "Part of the page"),
        ("img", '<img src="loan.png" alt="My loan">', "Image"),
        ('{"type": "text", "data": "My loan"}', "", "Text"),
        ('{"type": "element", "name": "h3", "text": "My loan"}', "", "Heading level 3"),
        ('{"type": "document"}', "", "The whole page"),
    ],
)
def test_an_element_in_a_field_is_named_by_what_it_is(selector: str, code: str, title: str) -> None:
    """All its words may be somebody's. The saved page says when (``test_typed_text.py``)."""
    assert element_title(selector, code, typed=True) == title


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
    assert image_title("A red bus", "ROUTE 9", typed=True) == "Image"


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
    assert opening_tag('<a title="1 > 0" class="menu\nitem">') == (
        "a",
        {"title": "1 > 0", "class": "menu\nitem"},
    )
    # The scan cuts long code, so the tag, or its last value, can have no end.
    assert opening_tag('<a href="/" class="x y-') == ("a", {"href": "/", "class": "x y-"})
    assert opening_tag("no code") == ("", {})
