"""Secrets inside links: the one rule that a redacted download and the AI model share."""

from __future__ import annotations

import time
from types import ModuleType

import pytest

from audit.db.repo import normalize_status_rationale
from audit.exports import redaction as download
from audit.occurrence_reviews import normalize_notes
from audit.protected import redaction as model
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
        # A "/" in it is encoded once more than those of the address.
        ("/login?next=https%3A%2F%2Fjane%3Aa%252Fb%40localhost%2Fme", "/login?next={}"),
        # In a path, where it has no name. Its site stays. The second and the
        # third are encoded only in part.
        ("/go/https://jane:a&b$c@localhost/me", "/go/https://{}@localhost/me"),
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
        # A secret of brackets only.
        ("/me?token=()&tab=1", "/me?token={}&tab=1"),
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
        "/share?url=https%3A%2F%2Fexample.org&via=%40name",
        "/share?url=https%3A%2F%2Fexample.org%3A8080&via=%40name",
        "/login?next=https%3A%2F%2Fexample.org%2Fme%3Ftab%3D2",
        "/go/https://example.org:8080/@name/post",
        "/search?q=women%27s+health&page=2",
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
def test_an_at_sign_in_the_next_value_is_not_a_password(redactor: ModuleType, marker: str) -> None:
    """A share link has an address, and the name of an account after it."""
    for site in ("https://example.org", "https://example.org:8080"):
        assert redactor.redact_url(f"/share?url={site}&via=@name") == f"/share?url={site}&via=@name"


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
            '<a href="/login?next=https://localhost/me">Next</a>',
        ),
        ("<img src='/photo?token=abc'>", "<img src='/photo?token=%3Credacted%3E'>"),
        # An audio player on a real page. Its address is encoded in part.
        (
            '<iframe src="https://example.com/player/?url=https%3A//api.example.com/tracks/1'
            '%3Fsecret_token%3Ds-aB1cD&amp;color=f50"></iframe>',
            '<iframe src="https://example.com/player/?url=https%3A%2F%2Fapi.example.com%2Ftracks%2F1'
            '%3Fsecret_token%3D%3Credacted%3E&amp;color=f50"></iframe>',
        ),
        # An element locator, and what a check saved as JSON.
        ('a[href="/reset?token=abc"]', 'a[href="/reset?token=%3Credacted%3E"]'),
        (
            '{"name":"href","value":"/reset?token=abc"}',
            '{"name":"href","value":"/reset?token=%3Credacted%3E"}',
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


@both_redactors
def test_a_crafted_link_takes_no_time(redactor: ModuleType, marker: str) -> None:
    """A marker can also be read as single characters. Trying both for each took for ever."""
    for start in ("https://", "https://me:", "https://example.com/?next=https%3A%2F%2F"):
        for piece in (marker, "[redacted email]", "&", "&a", "&a=", "%26", "%252F", ":", "@", "a@"):
            started = time.perf_counter()
            redactor.redact_text(f"See {start}{piece * (4_000 // len(piece))} now.")
            assert time.perf_counter() - started < 2
