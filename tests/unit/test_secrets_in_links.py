"""Secrets inside links: the one rule that a redacted download and the AI model share."""

from __future__ import annotations

import time
from types import ModuleType

import pytest

from audit.analyzer.semantic.extractor import extract_links
from audit.db.repo import normalize_status_rationale
from audit.exports import redaction as download
from audit.occurrence_reviews import normalize_notes, normalize_title
from audit.protected import redaction as model
from audit.protected.egress import _SENSITIVE_QUERY_KEYS as REFUSED_BY_THE_GUARD
from audit.suggest.context import safe_markup

# What each redactor writes in a link where a secret was.
both_redactors = pytest.mark.parametrize(
    ("redactor", "marker"),
    [
        pytest.param(download, "[redacted]", id="download"),
        pytest.param(model, "%3Credacted%3E", id="AI model"),
    ],
)


@both_redactors
@pytest.mark.parametrize(
    ("link", "redacted"),
    [
        # A password in an address that is a value of this one. Some of its
        # characters have a meaning in a link.
        ("/login?next=https://jane:abc@localhost/me", "/login?next={}"),
        ("/login?next=https://jane:p(a)ss@localhost/me", "/login?next={}"),
        ("/login?next=https://jane:p'ss@localhost/me", "/login?next={}"),
        ("/login?next=https://jane:a&b=c@localhost/me", "/login?next={}"),
        ("/login?next=https%3A%2F%2Fjane%3Aa%26b%40localhost%2Fme", "/login?next={}"),
        ("/login?next=https%3A%2F%2Fjane%3A123%26b%3Dc%40localhost%2Fme", "/login?next={}"),
        # The "&" starts no next value: no name follows it.
        ("/login?next=https://jane.doe:123&tail@localhost/me", "/login?next={}"),
        # A "/" in it is encoded once more than those of the address.
        ("/login?next=https%3A%2F%2Fjane%3Aa%252Fb%40localhost%2Fme", "/login?next={}"),
        # A user name that starts with an "@".
        ("/login?next=https://%40jane:a&b@localhost/me", "/login?next={}"),
        ("/login?next=https%3A%2F%2F%2540jane%3Aabc%40localhost%2Fme", "/login?next={}"),
        # The two "/" of the address are not encoded alike.
        ("/login?next=https:/%2Fjane:abc@localhost/me", "/login?next={}"),
        ("/login?next=https%3A%2F%252Fjane%3Aabc%40localhost%2Fme", "/login?next={}"),
        ("/login?next=https%3A%252F%252Fjane%3Aa%26b%40localhost%2Fme", "/login?next={}"),
        ("/go/https:%2F/jane:abc@localhost/me", "/go/https:%2F/{}@localhost/me"),
        # An address without "https:".
        ("/login?next=//jane:abc@localhost/me", "/login?next={}"),
        ("/login?next=//jane:a&b@localhost/me", "/login?next={}"),
        ("/login?next=%2F%2Fjane%3Aa%26b%40localhost%2Fme", "/login?next={}"),
        ("/login?next=%252F%252Fjane%253Aabc%2540localhost", "/login?next={}"),
        # Its "@" is not the first one, or stands behind what is no address.
        ("/login?next=//jane:a@bc:d@localhost/me", "/login?next={}"),
        ("/login?next=//http%3A%2540jane%3Aabc%40localhost", "/login?next={}"),
        ("/login?next=//https%3A%2F%2F%2540jane%3Aabc%40localhost", "/login?next={}"),
        ("/login?next=//ftp%3A%2F%2F%2540jane%3Aabc%40localhost", "/login?next={}"),
        # In a path, where it has no name. Its site stays. The third and the
        # fourth are encoded only in part.
        ("/go/https://jane:a&b$c@localhost/me", "/go/https://{}@localhost/me"),
        ("/go/https://jane&b=c:abc@example.org/me", "/go/https://{}@example.org/me"),
        ("/go/https%3A//jane%3Aabc%40localhost/me", "/go/https%3A//{}%40localhost/me"),
        ("/go/https://jane:abc%40localhost/me", "/go/https://{}%40localhost/me"),
        (
            "/go/https%3A%2F%2Fjane%3Aabc%40localhost%2Fme",
            "/go/https%3A%2F%2F{}%40localhost%2Fme",
        ),
        ("/go/https%3A%2F%2Fjane%40localhost%2Fme", "/go/https%3A%2F%2F{}%40localhost%2Fme"),
        # An email address that is a step of the path, encoded.
        ("/users/jane%40example.org/edit", "/users/{}/edit"),
        # A secret with a name, in an address that is a value of this one.
        ("/login?next=%2Fme%3Ftoken%3Dabc&tab=1", "/login?next=%2Fme%3Ftoken%3D{}&tab=1"),
        ("/login?next=%252Fme%253Ftoken%253Dabc", "/login?next=%252Fme%253Ftoken%253D{}"),
        ("/go/%2Fme%3Ftoken%3Dabc/end", "/go/%2Fme%3Ftoken%3D{}/end"),
        ("/page;jsessionid=0A1B?tab=1", "/page;jsessionid={}?tab=1"),
        # The code in a link that opens a private file, by the name it has at Azure,
        # Amazon, Google storage, Canvas, OneDrive, Google Drive and Dropbox. The codes
        # are short here, so only the name can tell what they are.
        ("/a.pdf?sv=2024&sig=aB%2B1%3D&se=2027", "/a.pdf?sv=2024&sig={}&se=2027"),
        (
            "/a.pdf?X-Amz-Expires=60&X-Amz-SignedHeaders=host&X-Amz-Signature=0a1b",
            "/a.pdf?X-Amz-Expires=60&X-Amz-SignedHeaders=host&X-Amz-Signature={}",
        ),
        (
            "/a.pdf?X-Goog-Expires=60&X-Goog-Signature=0a1b",
            "/a.pdf?X-Goog-Expires=60&X-Goog-Signature={}",
        ),
        ("/files/1/download?verifier=aB1&wrap=1", "/files/1/download?verifier={}&wrap=1"),
        ("/redir?resid=1%2112&authKey=%21aB1", "/redir?resid=1%2112&authKey={}"),
        ("/file/d/1a/view?resourcekey=0-aB1", "/file/d/1a/view?resourcekey={}"),
        ("/scl/fi/1a/a.pdf?rlkey=0a1b&dl=0", "/scl/fi/1a/a.pdf?rlkey={}&dl=0"),
        (
            "/view?file=https%3A%2F%2Fexample.org%2Fa.pdf%3Fse%3D2027%26sig%3DaB1&page=2",
            "/view?file=https%3A%2F%2Fexample.org%2Fa.pdf%3Fse%3D2027%26sig%3D{}&page=2",
        ),
        # A secret of brackets only.
        ("/me?token=()&tab=1", "/me?token={}&tab=1"),
        # An "&" of element code, escaped again each time the code was copied.
        ("/me?tab=1&" + "amp;" * 1_100 + "token=abc", "/me?tab=1&" + "amp;" * 1_100 + "token={}"),
    ],
)
def test_both_redactors_hide_the_same_in_a_link(
    redactor: ModuleType, marker: str, link: str, redacted: str
) -> None:
    redacted = redacted.format(marker)
    for site in ("https://example.com", ""):
        assert redactor.redact_url(f"{site}{link}") == f"{site}{redacted}"
        # A link that has gone through it once stays as it is.
        assert redactor.redact_url(f"{site}{redacted}") == f"{site}{redacted}"
    link, redacted = f"https://example.com{link}", f"https://example.com{redacted}"
    for text in ("See {} now.", '"{}"'):
        assert redactor.redact_text(text.format(link)) == text.format(redacted)
    code = '<a class="next" href="{}">Next</a>'
    assert redactor.redact_text(code.format(link.replace("&", "&amp;"))) == (
        code.format(redacted.replace("&", "&amp;"))
    )


@both_redactors
@pytest.mark.parametrize(
    "link",
    [
        # A share link has an address, and the name of an account after it.
        "/share?url=https%3A%2F%2Fexample.org&via=%40name",
        "/share?url=https%3A%2F%2Fexample.org%3A8080&via=%40name",
        "/share?url=https%3A%2F%2F%5B%3A%3A1%5D&via=%40name",
        "/share?text=See%20https%3A%2F%2Fexample.org%20by%20%40name",
        "/share?text=See+https%3A%2F%2Flocalhost%3A8080%2C+by+%40name",
        "/share?text=See+https://example.org+by+@name",
        "/share?text=https%3A%2F%2Fexample.org%0A%40name",
        "/share?text=See%20https%3A%2F%2Fexample%2Eorg%20by%20%40name",
        "/share?url=https://intranet&via=@name",
        # Without its "https:", and what is no address: an element locator (XPath).
        "/share?url=//example.org:8080&via=@name",
        "/check?at=//svg:a[@id]&or=%2F%2Fsvg%3Aa%5B%40id%5D",
        "/login?next=https%3A%2F%2Fexample.org%2Fme%3Ftab%3D2",
        "/go/https://example.org:8080/@name/post",
        "/search?q=women%27s+health&page=2",
        "/list?ids[]=1&ids[]=2&sort=&&next=/me,2:a%2Fb%2B%c3%a9&all",
        # Names that are only close to the name of a secret.
        "/list?design=1&signal=2&signed=3&key=4&keyword=5&resource=6&authuser=0&verified=7",
        "/wiki/Page_(help)",
    ],
)
def test_a_harmless_link_stays_as_it_is(redactor: ModuleType, marker: str, link: str) -> None:
    for text in (link, f"https://example.com{link}"):
        assert redactor.redact_url(text) == text
    assert redactor.redact_text(f"See https://example.com{link} now.") == (
        f"See https://example.com{link} now."
    )


@both_redactors
def test_what_a_sign_in_scan_takes_for_a_secret_is_hidden(
    redactor: ModuleType, marker: str
) -> None:
    """The guard of a sign-in scan has its own list of names, for the links it does not open.

    It also has these five, which many sites use for something harmless. A new name there
    needs a decision here: until 2026-12-24 "sig" and "X-Amz-Signature" were only there.
    """
    link = "https://example.com/a.pdf?{}=0a1b&tab=2"
    shown = {
        name for name in REFUSED_BY_THE_GUARD if "0a1b" in redactor.redact_url(link.format(name))
    }
    assert shown == {"key", "relaystate", "sid", "state", "ticket"}


@both_redactors
def test_an_at_sign_in_the_next_value_is_not_a_password(redactor: ModuleType, marker: str) -> None:
    for site in ("https://example.org", "https://example.org:8080", "https://[::1]"):
        assert redactor.redact_url(f"/share?url={site}&via=@name") == f"/share?url={site}&via=@name"


@both_redactors
@pytest.mark.parametrize(
    "text",
    [
        "Open /reset?token={}, then ../me?tab=1&code={} or reset?token={} to go on.",
        "Open [the report](#token={}) or report.html#token={} to go on.",
        "Open report.html;jsessionid={} or report.html;ASP.NET_SessionId={} to go on.",
        # Not the start of an attribute, as "[@" is in an element locator.
        "Open https://example.com/?q=[@jane]&token={} or /list?q=[@jane]&token={} to go on.",
        # Element locators, with spaces or cut short.
        'a[href = "/reset?token={}"]',
        "//a[ @href='reset?token={}' ]",
        'a[href="/reset?token={}',
        # The name of a field tells what it is, in a text that is still JSON.
        '{"href":"/reset?token={}","src": "photo?token={}"}',
        '{"href":"/reset?token={}',
        # Attributes and styles that no list of ours has.
        '<div data-url="/list?page=2&amp;token={}">',
        "<div style='background: url(/photo?token={})'>",
    ],
)
def test_a_link_of_the_same_site_is_found_in_any_text(
    redactor: ModuleType, marker: str, text: str
) -> None:
    safe = text.replace("{}", marker)
    assert redactor.redact_text(text.replace("{}", "abc")) == safe
    assert redactor.redact_text(safe) == safe


@both_redactors
@pytest.mark.parametrize(
    "text",
    [
        "Is it and/or? We are open 24/7, see /help or www.example.org/help?page=2, please.",
        "<p>Go / stop<br/></p>",
        '//*[@id="main"]/div[2]/a[@href="/list?page=2"]',
        'a[ href ^= "/list?page=2" ] > b',
        "C# and #news, #menu > a.next, #menu[data-tab='1'] > a, //svg:rect[@id='a']/@x",
        # The years are no phone number, although the "20" of a "%20" is in front of them.
        "/files/Plan%202024-2028.pdf",
    ],
)
def test_a_text_without_a_secret_stays_as_it_is(
    redactor: ModuleType, marker: str, text: str
) -> None:
    assert redactor.redact_text(text) == text


def test_an_attribute_of_an_element_locator_is_no_value_of_a_link() -> None:
    # A download hides the value, as it does for every attribute with such a name.
    for locator in ("//li[@data-session='{}']/a", "#menu[data-session='{}'] > a"):
        assert model.redact_text(locator.format(12)) == locator.format(12)
        assert download.redact_text(locator.format(12)) == locator.format("[redacted]")


@both_redactors
def test_a_password_in_a_link_without_its_https_is_hidden(
    redactor: ModuleType, marker: str
) -> None:
    link, safe = "//jane:a&b@localhost/files", f"//{marker}@localhost/files"
    assert redactor.redact_url(link) == safe
    for text in ("See {} now.", '<a href="{}">Files</a>', '{{"href":"{}"}}'):
        assert redactor.redact_text(text.format(link)) == text.format(safe)


@both_redactors
@pytest.mark.parametrize(
    ("link", "safe"),
    [
        ("/account/reset?token=abc", "/account/reset?token={}"),
        ("/me?tab=2&amp;session_id=abc", "/me?tab=2&amp;session_id={}"),
        ("//jane:pa&lt;ss@example.org/me", "//{}@example.org/me"),
        ("//jane:pa&quot;ss@example.org/me", "//{}@example.org/me"),
    ],
)
def test_a_link_in_a_drawing_shows_no_secret(
    redactor: ModuleType, marker: str, link: str, safe: str
) -> None:
    """The link check keeps its code as it is, and a drawing (SVG) can write "xlink:href".

    No list has that name, so its value is read as it is written first. An ordinary link
    is not, and shows the start of the last two passwords.
    """
    (kept,) = extract_links(f'<svg><a xlink:href="{link}"><text>Me</text></a></svg>'.encode())
    assert redactor.redact_text(kept.snippet) == (
        f'<a xlink:href="{safe.format(marker)}"><text>Me</text></a>'
    )


@both_redactors
@pytest.mark.parametrize(
    ("code", "safe"),
    [
        ('<div data-url="/reset?token&#61;abc">', '<div data-url="/reset?token={}">'),
        (
            "<div data-url='/reset?&#116;oken=abc&amp;tab=2'>",
            "<div data-url='/reset?token={}&amp;tab=2'>",
        ),
        (
            '<div data-menu="{&quot;next&quot;:&quot;/reset?token&#61;abc&quot;}">',
            '<div data-menu="{&quot;next&quot;:&quot;/reset?token={}&quot;}">',
        ),
        (
            '<p title="A &#38; B" data-url="/list?a=&#49;">',
            '<p title="A &#38; B" data-url="/list?a=&#49;">',
        ),
    ],
)
def test_an_attribute_that_no_list_has_is_read_as_a_browser_reads_it(
    redactor: ModuleType, marker: str, code: str, safe: str
) -> None:
    safe = safe.replace("{}", marker)
    assert redactor.redact_text(code) == safe
    assert redactor.redact_text(safe) == safe


@both_redactors
def test_a_character_with_a_very_long_number_stops_no_redactor(
    redactor: ModuleType, marker: str
) -> None:
    """Python reads a number of 4,300 digits at most. A page can have a longer one."""
    code = '<a title="jane&#{};example.org" href="/reset?a=1&#{};token=abc">'
    safe = redactor.redact_text(code.format("0" * 4_400 + "64", "0" * 4_400 + "38"))
    assert "jane" not in safe
    assert "abc" not in safe
    # No character has this number, so it stays as it is written.
    safe = redactor.redact_text(code.format("9" * 4_400, "9" * 4_400).replace(";token", "&token"))
    assert "abc" not in safe


@both_redactors
def test_such_an_attribute_is_also_read_as_it_is_written(redactor: ModuleType, marker: str) -> None:
    """A "<" would end the link, and the password in it would stay. A "&lt;" does not."""
    safe = redactor.redact_text('<div data-url="/login?next=https://jane:a&lt;b@localhost/me">')
    assert "jane" not in safe
    assert "&lt;b" not in safe
    assert "jane" not in redactor.redact_text('<p title="Write to jane&#64;example.org">')


@pytest.mark.parametrize(
    "link", ["HTTPS://Example.ORG:8080/A%2fb?q=a+b", "https://example.com/page?"]
)
def test_the_model_is_given_a_harmless_link_letter_for_letter(link: str) -> None:
    assert model.redact_url(link) == link
    assert model.redact_text(f"See {link}, please.") == f"See {link}, please."


@pytest.mark.parametrize(
    ("link", "given"),
    [
        (
            "https://example.com/staff.html#tag=History",
            "https://example.com/staff.html#tag=History",
        ),
        ("/me?token=abc#top", "/me?token=%3Credacted%3E#top"),
        ("/me#access_token=abc&tab=2", "/me#access_token=%3Credacted%3E&tab=2"),
    ],
)
def test_a_link_in_a_question_of_a_check_keeps_what_follows_its_number_sign(
    link: str, given: str
) -> None:
    assert model.redact_page_link(link) == given


@both_redactors
def test_an_email_address_is_hidden_from_its_first_character(
    redactor: ModuleType, marker: str
) -> None:
    """Only the marker in front of a site, "//%3Credacted%3E@", is not an address."""
    for address in ("jane%3E@example.org", "jane+a@example.org", "jane.%3Credacted%3E@example.org"):
        for text in ("Write to {} now.", "https://example.com/?to={}", "/list?to={}&tab=1"):
            safe = redactor.redact_text(text.format(address))
            assert "jane" not in safe
            assert "example.org" not in safe


def test_a_link_with_a_user_name_is_read_to_its_end() -> None:
    """The marker in the place of the user name does not end the link for the next step."""
    text = "See https://jane:abc@example.com/list?q=Jane+734-555-1234+home&tab=2#top now."
    assert download.redact_text(text) == (
        "See https://[redacted]@example.com/list?q=[redacted]&tab=2#top now."
    )
    assert model.redact_text(text) == (
        "See https://example.com/list?q=Jane+%3Credacted-phone%3E+home&tab=2 now."
    )


def test_a_value_after_a_bracket_is_redacted() -> None:
    """The first steps for a text stop at a bracket, or see the "+" but not the space it is."""
    text = "See https://example.com/list?ids[]=1&phone=555+123+4567 now."
    assert download.redact_text(text) == (
        "See https://example.com/list?ids[]=1&phone=[redacted] now."
    )
    assert "4567" not in model.redact_text(text)


@pytest.mark.parametrize(
    ("code", "given"),
    [
        # Element code has "&amp;" between the values of a link.
        (
            '<a href="/save?a=1&amp;csrf=abc">Save</a>',
            '<a href="/save?a=1&amp;csrf=%3Credacted%3E">Save</a>',
        ),
        (
            '<a href="https://example.com/?a=1&amp;csrf=abc&amp;b=2">Save</a>',
            '<a href="https://example.com/?a=1&amp;csrf=%3Credacted%3E&amp;b=2">Save</a>',
        ),
        (
            '<a href="/login?next=https://jane:a&amp;b=c@localhost/me">Next</a>',
            '<a href="/login?next=%3Credacted%3E">Next</a>',
        ),
        # "&reg" is a sign, but "&region=" is the name of a value.
        (
            '<a href="/list?a=1&region=us&csrf=abc">Go</a>',
            '<a href="/list?a=1&region=us&csrf=%3Credacted%3E">Go</a>',
        ),
        (
            '<a href="/list?a=&#49;&region=us&csrf=abc">Go</a>',
            '<a href="/list?a=1&amp;region=us&amp;csrf=%3Credacted%3E">Go</a>',
        ),
        # A password that is not encoded, in front of what looks like an email address.
        (
            '<a href="/login?next=https://jane:abc&#39;x@example.org/">Next</a>',
            '<a href="/login?next=%3Credacted%3E">Next</a>',
        ),
        (
            '<a href="/list?user=jane&#64;example.org">Jane</a>',
            '<a href="/list?user=&lt;redacted-email&gt;">Jane</a>',
        ),
        # Values without quotes. The one in front of the link has a detail of its own.
        (
            "<a title=jane@example.org href=/reset?token=abc>Reset</a>",
            '<a title=<redacted-email> href="/reset?token=%3Credacted%3E">Reset</a>',
        ),
        ("<img src='/photo?token=abc'>", "<img src='/photo?token=%3Credacted%3E'>"),
        # A line that starts with the name of a secret, in a link of two lines.
        (
            '<a href="https://example.com/\ntoken: abc">Go</a>',
            '<a href="https://example.com/token: <redacted>">Go</a>',
        ),
        # More than one link in an attribute, each with its size.
        (
            '<img srcset="/a.png?token=abc 1x, /b.png?w=2,h=2 2x,/c.png?token=abc 3x">',
            '<img srcset="/a.png?token=%3Credacted%3E 1x, /b.png?w=2,h=2 2x,'
            '/c.png?token=%3Credacted%3E 3x">',
        ),
        # An audio player on a real page. Its address is encoded in part.
        (
            '<iframe src="https://example.com/player/?url=https%3A//api.example.com/tracks/1'
            '%3Fsecret_token%3Ds-aB1cD&amp;color=f50"></iframe>',
            '<iframe src="https://example.com/player/?url=https%3A//api.example.com/tracks/1'
            '%3Fsecret_token%3D%3Credacted%3E&amp;color=f50"></iframe>',
        ),
        # An element locator, and what a check saved as JSON.
        ('a[href="/reset?token=abc"]', 'a[href="/reset?token=%3Credacted%3E"]'),
        (
            '{"name":"href","value":"/reset?token=abc"}',
            '{"name":"href","value":"/reset?token=%3Credacted%3E"}',
        ),
        (
            '{"value":"/reset?token=abc","name":"href"}',
            '{"value":"/reset?token=%3Credacted%3E","name":"href"}',
        ),
        # Cut short, so the quote never closes.
        ('<a href="/reset?token=ab', '<a href="/reset?token=%3Credacted%3E'),
    ],
)
def test_the_model_is_given_element_code_without_the_secrets_in_its_links(
    code: str, given: str
) -> None:
    assert safe_markup(code) == given
    assert safe_markup(given) == given


@pytest.mark.parametrize(
    "code",
    [
        '<a href="https://example.com/?a=1&amp;b=2" title="A &amp; B">Go</a>',
        "<a href='/list?ids[]=1&amp;page=2'>Next</a>",
        '<img src="/photo.jpg?w=20&amp;h=20" alt="">',
        'a[href="/list?page=2"]',
    ],
)
def test_the_model_is_given_harmless_element_code_as_it_is(code: str) -> None:
    """ "&amp;b=2" used to come out as "&amp%3Bb=2", which is another link."""
    assert safe_markup(code) == code


def test_a_link_in_saved_evidence_is_known_by_the_name_of_its_field() -> None:
    """Only its name tells that "/reset?token=abc" is a link."""
    link, safe = "/reset?token=abc", "/reset?token=%3Credacted%3E"
    evidence = {
        "href": link,
        "attributes": [{"name": "href", "value": link}, {"name": "title", "value": "Reset"}],
        "srcset": f"{link} 1x",
        "action": f"Open {link}, then https://example.com/?code=abc to go on.",
        "data": "Reset: www.example.com",
    }
    assert model.redact_value(evidence) == {
        "href": safe,
        "attributes": [{"name": "href", "value": safe}, {"name": "title", "value": "Reset"}],
        "srcset": f"{safe} 1x",
        "action": f"Open {safe}, then https://example.com/?code=%3Credacted%3E to go on.",
        "data": "Reset: www.example.com",
    }


@both_redactors
def test_a_list_of_links_is_read_link_by_link(redactor: ModuleType, marker: str) -> None:
    """And once more as a whole, because a private detail can have spaces in it."""
    evidence = {"name": "srcset", "value": "/a.png?token=abc 1x, /b.png 2x, 734 555 1234 3x"}
    hide = download.redact_json_value if redactor is download else model.redact_value
    safe = hide(evidence)["value"]
    assert safe.startswith(f"/a.png?token={marker} 1x, /b.png 2x, ")
    assert "1234" not in safe


def test_half_a_character_does_not_stop_the_redactor_of_the_model() -> None:
    link = "https://example.com/?to=jane@example.org+\ud83d&tab=1"
    assert model.redact_page_link(link) == (
        "https://example.com/?to=%3Credacted-email%3E+%3F&tab=1"
    )


def test_the_model_is_not_given_a_password_with_a_closing_bracket() -> None:
    """In brackets, a link seems to end there. This redactor's own step reads on."""
    text = "(see https://example.com/login?next=https://jane:abc)def@localhost/me for more)"
    given = model.redact_text(text)
    assert given == "(see https://example.com/login?next=%3Credacted%3E for more)"


def test_a_saved_note_or_reason_has_no_secret_from_a_link() -> None:
    text = "Same as https://example.com/login?next=%2Fme%3Ftoken%3D{} on Monday."
    safe = text.format("%3Credacted%3E")
    assert normalize_notes(text.format("abc")) == safe
    assert normalize_status_rationale("accepted_risk", text.format("abc")) == safe


@pytest.mark.parametrize(
    "note",
    [
        "See https://www.dropbox.com/a.mov?rlkey=0a1b&dl=0 at 0:30.",
        # In element code, a link is read as the value of its attribute.
        '<a href="https://example.org/a.mov?rlkey=0a1b">See</a>',
    ],
)
def test_a_link_to_a_file_in_a_saved_note_still_opens_the_file(note: str) -> None:
    """A person put it there on purpose. Only what leaves Axcess redacted is without its code."""
    assert normalize_notes(note) == note
    assert normalize_title(note) == note
    assert normalize_status_rationale("accepted_risk", note) == note
    assert download.redact_text(note) == note.replace("0a1b", "[redacted]")
    assert model.redact_text(note) == note.replace("0a1b", "%3Credacted%3E")


def test_only_in_a_link_is_the_name_of_such_a_code_a_secret() -> None:
    """Some sites have an attribute with the same name, for something else."""
    code = '<label resourcekey="plTitle" data-verifier="yes">Title</label>'
    assert download.redact_text(code) == code
    assert safe_markup(code) == code


@both_redactors
def test_a_crafted_link_takes_no_time(redactor: ModuleType, marker: str) -> None:
    """A marker can also be read as single characters. Trying both for each took for ever."""
    for start in ("https://", "//me:", "https://me:", "https://example.com/?next=https%3A%2F%2F"):
        for piece in (marker, "[redacted email]", "&", "&a", "&a=", "%26", "%252F", ":", "@", "a@"):
            started = time.perf_counter()
            redactor.redact_text(f"See {start}{piece * (4_000 // len(piece))} now.")
            assert time.perf_counter() - started < 2


@both_redactors
def test_a_long_text_that_never_closes_takes_no_time(redactor: ModuleType, marker: str) -> None:
    """The end of a value is looked for once, and not again from each start before it."""
    for piece in (
        *('[a="', "[a='", '{"name":"a","value":"', '{"value":"a","name":"', "<a b='", "\n"),
        # Addresses in a link. Each ends where the next one starts.
        *("/a?u=:%2F%252Fa", "/a?u=:%252F%2Fa", "/a[@b='", "#a[b=", "//a:b", "=//a:b", "&a&"),
        *("%3D%2F%2Fa%3A", "=//a&b", "a;", ";" + "sess" * 19_000),
    ):
        started = time.perf_counter()
        redactor.redact_text(piece * (80_000 // len(piece)))
        assert time.perf_counter() - started < 2
