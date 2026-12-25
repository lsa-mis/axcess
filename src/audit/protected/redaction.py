"""Best-effort redaction before protected metadata or evidence is retained.

Redaction is defence in depth, not a licence to store session material.  The
vault rejects browser state outright; these helpers remove common accidental
secrets and identifiers from otherwise eligible audit notes and text evidence.

They also serve what the AI model is given (:mod:`audit.suggest`) and the notes
and reasons that a person saves.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any
from urllib.parse import quote, quote_plus, unquote, unquote_plus, urlsplit

from audit.secrets_in_links import SecretsInLinks, each_attribute, has_link, has_user

_SENSITIVE_KEY = re.compile(
    r"(?:^|[_-])(?:authorization|auth|cookie|csrf|xsrf|password|passwd|pwd|"
    r"secret|token|session|credential|api[_-]?key|private[_-]?key|otp|mfa|"
    r"code|storage[_-]?state)(?:$|[_-])",
    re.IGNORECASE,
)
_URL_PATTERN = re.compile(r"https?://[^\s\"'<>]+(?<!,)", re.IGNORECASE)
# The space in front of a name is on its own line. With "\s", the lines of a
# text with many empty ones would be read again and again.
_HEADER_PATTERN = re.compile(
    r"(?im)^([^\S\n]*(?:authorization|proxy-authorization|cookie|set-cookie|"
    r"x-api-key|x-auth-token|x-csrf-token|access[_-]?token|refresh[_-]?token|"
    r"id[_-]?token|token|session(?:[_-]?id|[_-]?token)?|password|secret|otp)"
    r"\s*[:=]\s*)([^\r\n]+)$"
)
_BEARER_PATTERN = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]+=*")
#: From the first character an email address can have, not again from each "."
#: or "-" in it, so a long value without an "@" is read once. Addresses joined
#: by such a character ("a@x.org+b@x.org") are one match. A sign before the first
#: one is not a part of it. Neither is "//%3Credacted%3E@example.org": that is our
#: own marker, where a link had a user name.
EMAIL = re.compile(
    r"(?i)(?<![A-Z0-9._%+-])([.%+-]*+)"
    r"(?:[A-Z0-9._%+-]+@(?<!(?://|2F)%3Credacted%3E@)[A-Z0-9.-]+\.[A-Z]{2,}\b)+"
)
_SSN_PATTERN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
# Not right after a "%": the "20" in "Agreement%202024-2028.pdf" is a space.
_PHONE_PATTERN = re.compile(r"(?<![\d%])(?:\+?1[ .-]?)?(?:\(?\d{3}\)?[ .-]?)\d{3}[ .-]\d{4}(?!\d)")

# Between two values of a link. In element code, "&" is written as "&amp;".
_AND = re.compile(r"(&(?:amp;)*)", re.IGNORECASE)

REDACTED_VALUE = "<redacted>"
_EMAIL_MARKER = "<redacted-email>"
_SENSITIVE_COMPACT_KEYS = frozenset(
    {
        "accesstoken",
        "apikey",
        "aspnetsessionid",
        "assertion",
        "authorization",
        "authtoken",
        "clientsecret",
        "code",
        "cookie",
        "credential",
        "csrf",
        "idtoken",
        "jsessionid",
        "jwt",
        "oauthcode",
        "otp",
        "passkey",
        "password",
        "phpsessid",
        "refreshtoken",
        "recoverycode",
        "samlrequest",
        "samlresponse",
        "secret",
        "session",
        "sessionid",
        "sessiontoken",
        "signature",
        "storagestate",
        "token",
        "totp",
        "webauthn",
        "xsrf",
    }
)


def is_sensitive_key(key: str) -> bool:
    """Return whether a structured field name may hold authentication material."""

    normalized = unquote_plus(key).strip().replace(" ", "_")
    compact = re.sub(r"[^a-z0-9]", "", normalized.casefold())
    return bool(_SENSITIVE_KEY.search(normalized)) or compact in _SENSITIVE_COMPACT_KEYS


def _redact_headers(text: str) -> str:
    """Redact the value on a line such as "Authorization: ..." or "token=..."."""

    return _HEADER_PATTERN.sub(lambda match: f"{match.group(1)}{REDACTED_VALUE}", text)


def _redact_patterns(text: str) -> str:
    """Redact common auth values and direct identifiers, but no links."""

    result = _BEARER_PATTERN.sub("Bearer <redacted>", _redact_headers(text))
    result = EMAIL.sub(rf"\1{_EMAIL_MARKER}", result)
    result = _SSN_PATTERN.sub("<redacted-ssn>", result)
    return _PHONE_PATTERN.sub("<redacted-phone>", result)


#: What a link holds inside it: the rule that a redacted download has too. The
#: marker is written as a link has it.
_LINKS = SecretsInLinks(
    marker=quote(REDACTED_VALUE), is_secret=is_sensitive_key, hide_patterns=_redact_patterns
)
#: The same for what a person writes.
_LINKS_IN_A_NOTE = replace(_LINKS, file_codes=False)


def _redact_query_part(part: str) -> str:
    """One part of a query, "name=value", without the secret or the private detail in it."""

    name, sep, value = part.partition("=")
    item = unquote_plus(value)
    if value and (is_sensitive_key(name) or has_user(value)):
        safe_item = REDACTED_VALUE
    elif (address := _redact_patterns(unquote(value))) == _EMAIL_MARKER:
        # "jane+test@example.org" is one address, although a "+" is a space here.
        safe_item = address
    else:
        safe_item = _redact_patterns(item)
    # A value with nothing to hide keeps its exact characters. "replace" is for half a
    # character, which a script can leave in a link and UTF-8 does not have.
    safe_value = value if safe_item == item else quote_plus(safe_item, errors="replace")
    return f"{_redact_patterns(name)}{sep}{safe_value}"


def _redact_url_parts(value: str) -> str:
    """This redactor's own steps for one link, which leave out its user name and its fragment."""

    value = _redact_headers(value)  # First, because ``urlsplit`` joins the lines.
    try:
        parsed = urlsplit(value)
        if not parsed.scheme or not parsed.netloc:
            return _redact_patterns(value)
        _ = parsed.port  # An error, when it is not a number.
    except ValueError:
        return "<redacted-url>"
    if parsed.hostname is None:
        return "<redacted-url>"
    scheme, site = value.partition(":")[0], parsed.netloc.rpartition("@")[2]
    query = "".join(
        part if part[:1] == "&" else _redact_query_part(part) for part in _AND.split(parsed.query)
    )
    # Fragments are client-side and often carry reset or access material; omit
    # them rather than trying to classify individual fragment formats.
    question = "?" if "?" in value.partition("#")[0] else ""
    return f"{scheme}://{site}{_redact_patterns(parsed.path)}{question}{query}"


def redact_url(value: str) -> str:
    """Preserve a useful URL while removing credentials and secret parameters."""

    return _LINKS.in_url(value, _redact_url_parts)


def redact_page_link(value: str) -> str:
    """The same for a link that a check of the page asks the AI model about.

    What follows its "#" stays, without the secrets there: "staff#tag=History" tells
    where the link goes.
    """

    page, mark, place = value.partition("#")
    return redact_url(page) + redact_url(mark + place)


def redact_text(value: str) -> str:
    """Redact common auth values, URLs, and direct identifiers from text."""

    return _redact_text(value, _LINKS)


def redact_note(value: str) -> str:
    """The same for what a person writes, such as their notes about an issue.

    A code that only the rule for links knows stays, such as "rlkey", so a Dropbox link
    in a note still opens. A redacted download hides it. What :func:`is_sensitive_key`
    knows is taken out here too: a link to a file at Amazon has an "X-Amz-Credential".
    """

    return _redact_text(value, _LINKS_IN_A_NOTE)


def _redact_text(value: str, links: SecretsInLinks) -> str:
    """Element code comes first: only its attribute tells that "/reset?token=..."
    is a link, and a marker in it could hide where the attribute ends.
    """

    def own_steps(text: str) -> str:
        return _redact_patterns(_URL_PATTERN.sub(lambda link: _redact_url_parts(link[0]), text))

    def in_plain(text: str) -> str:
        return links.in_text(text, own_steps)

    def in_attribute(name: str, item: str) -> str | None:
        return links.in_attribute(name, item, _redact_url_parts)

    return in_plain(each_attribute(value, in_attribute, in_plain))


def contains_auth_material(value: str) -> bool:
    """Return whether a free-text metadata field appears to contain a secret.

    This deliberately does not flag an email address or an ordinary audit
    subject.  It catches values that would otherwise make a plaintext approval
    or identity column a side channel for a bearer credential.
    """

    if _HEADER_PATTERN.search(value) or _BEARER_PATTERN.search(value):
        return True
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    if parsed.scheme and parsed.netloc:
        return redact_url(value) != value
    return False


def redact_value(value: Any, *, field_name: str | None = None) -> Any:
    """Return a JSON-safe recursively redacted equivalent of ``value``.

    The function intentionally converts unknown objects to redacted text rather
    than relying on their repr, which could include a secret-bearing URL or
    header object.
    """

    if field_name is not None and is_sensitive_key(field_name):
        return REDACTED_VALUE
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        text = redact_text(value)
        if field_name is None or not has_link(field_name):
            return text
        # Only its name tells that "/reset?token=..." is a link. Word by word,
        # because an "action" can be a sentence.
        return _LINKS.in_list(text, _redact_url_parts)
    if isinstance(value, Mapping):
        return redact_mapping(value)
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray, memoryview)):
        return [redact_value(item) for item in value]
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "<redacted-binary>"
    return REDACTED_VALUE


def redact_mapping(values: Mapping[str, Any]) -> dict[str, Any]:
    """The same for a JSON object, by the name of each field.

    {"name": "href", "value": "..."} is an attribute, so its value is read by the
    name "href". A field "data" is the text of a node, and no link.
    """

    attribute = values.get("name")

    def name_of(field: str) -> str | None:
        if field == "value" and isinstance(attribute, str):
            return attribute
        return None if field == "data" else field

    return {
        str(key): redact_value(value, field_name=name_of(str(key))) for key, value in values.items()
    }
