"""URL normalization and scope rules.

Normalization is aggressive and deterministic so that two cosmetic variants of
the same URL dedupe against the same row.

Scope is anchored on the seed URL's host AND path. A seed like
``https://lsa.umich.edu/bicentennial/`` produces a scope whose
``path_prefix`` is ``/bicentennial/``; the crawler then follows links
whose path starts with that prefix. If the user enters the same URL
without the trailing slash (``…/bicentennial``), we auto-add the slash so
long as the last path segment doesn't look like a filename (no dot in
the last segment). Seeds with an extension (``/docs/intro.html``) fall
back to the directory of the seed (``/docs/``) so links to sibling pages
still get crawled. A bare-host seed (``/``) gives a whole-host scope.

Subdomains are still opt-in via ``allow_subdomains``. With it on, the scan
follows the start host and every host under it: a seed on
``www.bus.umich.edu`` or ``bus.umich.edu`` reaches ``rossweb.bus.umich.edu``
(``*.bus.umich.edu``) but not ``lsa.umich.edu``. Reports started before
2026-12-10 followed the whole registrable domain (every ``*.umich.edu``
host) and keep that rule; see :data:`SubdomainRule`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Any, Literal
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

import tldextract

from audit.linked_files.formats import classify_url

_DEFAULT_PORTS = {"http": "80", "https": "443"}

_extract = tldextract.TLDExtract(suffix_list_urls=())
"""Offline-only PSL extractor, uses the snapshot bundled with tldextract."""


# Ported from a11y-crawler (lib/crawler/config.ts). A crawl that follows a
# "Sign out" link destroys the session it was given and then reports every
# remaining page as the login screen, the scan looks like it completed,
# having tested nothing. The defaults are path fragments rather than whole
# paths because applications spell the same action many ways
# (``/logout``, ``/account/logout``, ``/auth/sign-out``).
DEFAULT_BLOCKED_URL_PATTERNS: tuple[str, ...] = (
    "/logout",
    "/delete",
    "/remove",
    "/signout",
    "/sign-out",
    "/log-out",
)


def is_blocked(url: str, patterns: Iterable[str]) -> bool:
    """True if ``url`` contains any pattern, case-insensitively.

    Substring rather than path-segment matching, matching a11y-crawler's
    ``isBlocked``. It is deliberately broad: over-blocking costs a page of
    coverage, while under-blocking costs the whole authenticated scan.

    A list that blocks anything also blocks every address that signs the
    person out (:func:`signs_out`), however the site spells it.
    """
    lowered = url.lower()
    wanted = [pattern.lower() for pattern in patterns if pattern]
    return any(pattern in lowered for pattern in wanted) or (bool(wanted) and signs_out(url))


# The names sites use for signing out. Written together they count anywhere
# ("userlogout", "wsignout1.0"). Written apart, at most one word may come before
# them in a part of the address ("users/sign_out", "user_sign_out"), so that an
# article such as "how-to-log-out" is still read. A "." is a new word in
# "doLogOut" (``_words``). Not "logoutUrl": that only says where signing out is.
_SIGN_OUT = re.compile(
    r"(?:log|(?<!de)sign)(?:me)?out(?!put|reach|line|let|come|[-_.]?(?:ur[il]|link))"
    r"|(?:log|(?<!de)sign)off(?![a-z])"
    r"|(?:^|[/=?#&:.${])(?:[a-z0-9]+[-_])?(?:log|sign)[-_.](?:(?:me|user)[-_.])?(?:out|off)"
    r"(?![a-z]|[-_.](?:ur[il]|link))"
    r"|(?<![a-z])(?:end|kill|destroy|terminate|invalidate|revoke|expire|delete|remove|clear|close)"
    r"[-_.]?sessions?(?![a-z])"
    r"|sessions?[-_./](?:end|kill|destroy|terminate|invalidate|revoke|expire|delete|remove|clear"
    r"|close)(?![-_a-z])"
    r"|(?:saml2?|sso|shibboleth)\b.{0,80}/slo(?![a-z])"
    r"|/(?:oauth2?|openid-connect|connect|tokens?|auth|v\d)/(?:revoke|revocation)(?![a-z])"
    r"|revoke[-_.]?(?:(?:access|refresh)[-_.]?)?tokens?(?![a-z])"
    r"|d[eé]connexion|d[eé]connecter|cerrar[-_.]?sesi[oó]n|abmeld(?:en|ung)|ausloggen|uitloggen"
)
_EXIT_PAGE = re.compile(r"/(?:exit|quit)(?:\.[a-z]+)?/?$")
# What a DELETE request signs the person out of ("/api/sessions/current").
_SIGN_IN_RECORD = re.compile(
    r"/(?:sessions?|login|auth|(?:(?:access|refresh)[-_.]?)?tokens?)(?:/[^/]+)?/?$"
)
# Files that a page needs to be drawn: an icon named "logout" signs nobody out.
_PAGE_FILE = re.compile(
    r"\.(?:css|m?js|map|png|jpe?g|gif|svg|webp|avif|ico|woff2?|ttf|otf|eot|mp[34]|webm|wasm)$"
)
# Names of values that say where to go later, not what to do now.
_FOR_LATER = re.compile(r"ur[il]$|return|redirect|^next$|^continue$|^dest|relaystate|refer")
_FORM_PART = re.compile(r'name="([^"]*)"[^\r\n]*\r\n(?:[^\r\n]+\r\n)*\r\n([^\r\n]*)')


def _words(text: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", ".", text).lower()


def _value_signs_out(name: str, value: str) -> bool:
    if len(name) > 100:  # A text sent by itself.
        return False
    if _FOR_LATER.search(name.lower()) or value.strip().lower() in {"0", "false", "no", "none"}:
        return False
    words = value.split()
    if words and words[0].startswith("mutation"):  # GraphQL
        said = "".join(words)
    elif len(words) <= 3 and len(value) <= 100 and "," not in value:
        said = "-".join(words)  # "Log out", the value of a form's button
    else:  # A text someone wrote, or a list of names.
        said = ""
    return bool(_SIGN_OUT.search(_words(f"{name}={said}")))


def _values_sent(body: str) -> list[tuple[str, str]]:
    """The names and values in a request's body: JSON, or either kind of form."""
    if body.lstrip()[:1] in {"{", "["}:
        found: list[tuple[str, Any]] = []

        def keep(pairs: list[tuple[str, Any]]) -> bool:
            found.extend(pairs)
            return True

        try:
            json.loads(body, object_pairs_hook=keep)
        except (ValueError, RecursionError):
            return []
        return [(name, str(value)) for name, value in found]
    return _FORM_PART.findall(body) or parse_qsl(body, keep_blank_values=True)


def signs_out(url: str, method: str = "GET", body: str = "") -> bool:
    """Whether this request asks a site to sign the person out.

    Known by its names only: an address, a value or a method that says so. A
    request that says nothing about it ("/api/act" with "id=7") cannot be told.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:  # Not an address that a browser could ask for.
        return False
    path = _words("-".join(unquote(parts.path).split()))
    if _PAGE_FILE.search(path):
        return False
    # A route that an app shows by itself, not a place in a page.
    route = parts.fragment if parts.fragment.startswith(("/", "!/")) else ""
    if (
        _SIGN_OUT.search(path)
        or _SIGN_OUT.search(_words(unquote(route)))
        or _EXIT_PAGE.search(path)
        # "logout.example.edu", but not a site whose own name is "signoff.com".
        or re.search(r"\.(?:log|sign)-?(?:out|off)\.", f".{_extract(host).subdomain}.")
    ):
        return True
    values = parse_qsl(parts.query, keep_blank_values=True) + _values_sent(body)
    deletes = method == "DELETE" or ("_method", "delete") in [(n, v.lower()) for n, v in values]
    return (deletes and bool(_SIGN_IN_RECORD.search(path))) or any(
        _value_signs_out(name, value) for name, value in values
    )


def is_excluded(url: str, scopes: Iterable[str]) -> bool:
    """True if ``url`` is, or sits under, one of ``scopes``.

    Mirrors a11y-crawler's ``isExcluded``: an entry matches the URL exactly,
    or as a path prefix, or as a prefix followed by a query string. The
    trailing slash on an entry is ignored so both spellings behave alike.
    This is the operator's "never visit these" list, distinct from the
    pattern blocklist above.
    """
    for scope in scopes:
        if not scope:
            continue
        clean = scope.rstrip("/")
        if url == clean or url.startswith(clean + "/") or url.startswith(clean + "?"):
            return True
    return False


def normalize(url: str) -> str:
    """Return a canonical form of ``url`` suitable for equality/dedupe.

    Rules:
      * lowercase scheme and host
      * drop any ``user:password@`` (``audit.crawler.start_sign_in``)
      * strip default ports (``:80`` for http, ``:443`` for https)
      * drop campaign-tracking parameters (``utm_*``, ``gclid``, ``fbclid``
        and the like): they label how a visitor arrived, never which page
        they get, so ``/about?utm_source=mail`` is the same page as
        ``/about``. Fetching each variant would cost the site a request and
        file one page twice in the report.
      * sort query parameters alphabetically, preserving blank values
      * drop ordinary in-page fragments
      * preserve hash-router paths (``#/route`` and ``#!/route``), because
        they identify distinct rendered pages in single-page applications
      * empty path becomes ``/``
    """
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    if port is not None and _DEFAULT_PORTS.get(scheme) == str(port):
        port = None
    # Any ``user:password@`` is dropped. A start address's sign-in travels
    # beside the address in memory (``audit.crawler.start_sign_in``), never
    # in it: an address is stored, queued and logged. Until 2026-12-04 it
    # was kept here, so a password typed into the start address was saved
    # in every page address a relative link led to (review M5), and a page
    # reached by an absolute link was saved a second time without it.
    netloc = host if port is None else f"{host}:{port}"

    path = parts.path or "/"

    query_pairs = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not _is_tracking_param(key)
    ]
    query = urlencode(sorted(query_pairs))

    fragment = _spa_route_fragment(parts.fragment)

    return urlunsplit((scheme, netloc, path, query, fragment))


# Click and campaign identifiers added by mail, ad and analytics tools. Exact
# names only (plus the ``utm_`` family), so a site's own parameters are kept.
_TRACKING_PARAMS = frozenset(
    {"gclid", "dclid", "fbclid", "msclkid", "mc_cid", "mc_eid", "_ga", "_gl", "yclid"}
)


def _is_tracking_param(key: str) -> bool:
    lowered = key.lower()
    return lowered.startswith("utm_") or lowered in _TRACKING_PARAMS


def _spa_route_fragment(fragment: str) -> str:
    """Return a fragment only when it has the shape of a client-side route.

    Ordinary fragments point within one document and must continue to dedupe
    (``#main-content`` is not another page). Hash routers use a leading slash,
    optionally behind the historical ``!`` marker, to represent a distinct
    application route whose DOM must be rendered and audited separately.
    """
    if fragment.startswith("/") or fragment.startswith("!/"):
        return fragment
    return ""


def without_anchor(url: str) -> str:
    """``url`` without the part that names a place on the page (``#contact``).

    A route of a single-page application (``#/projects``) stays, because it is a
    page of its own. Nothing else in the address changes, unlike in ``normalize``.
    """
    address, _, fragment = url.partition("#")
    route = _spa_route_fragment(fragment).partition("#")[0]
    return f"{address}#{route}" if route else address


SubdomainRule = Literal["start_host", "registrable_domain"]
"""Which hosts "Follow links to subdomains" reaches.

``start_host``: the start host (without ``www.``) and every host under it,
the way a ``*.bus.umich.edu`` wildcard matches whole name parts. The
developer chose it on 2026-12-10, so a scan can cover one part of a large
site (``*.bus.umich.edu``) without the rest of ``umich.edu``; the New scan
hint ("events.lsa.umich.edu is a subdomain of lsa.umich.edu") already
described it. Plain text matching such as ``*bus.umich.edu`` was rejected:
it also matches unrelated hosts such as ``mbus.umich.edu``.

``registrable_domain``: every host in the start host's registrable domain
(``umich.edu``). Every report stored before ``start_host`` existed ran this
rule, and keeps it when it is continued or opened in the Inspector.
"""

SUBDOMAIN_RULE_KEY = "subdomain_rule"
"""Where ``scans.config_json`` records the :data:`SubdomainRule` a scan ran."""

LEGACY_SUBDOMAIN_RULE: SubdomainRule = "registrable_domain"


def stored_subdomain_rule(config: Any) -> SubdomainRule:
    """The subdomain rule a stored scan config ran with.

    A config without the key (or with an unexpected value) was stored before
    the rule existed, so it followed the whole registrable domain.
    """
    value = config.get(SUBDOMAIN_RULE_KEY) if isinstance(config, dict) else None
    return "start_host" if value == "start_host" else LEGACY_SUBDOMAIN_RULE


@dataclass(frozen=True)
class HostScope:
    """Crawl scope anchored on a seed URL's host AND path prefix."""

    registrable_domain: str
    seed_host: str
    subdomain_root: str
    """With ``allow_subdomains``, this host and every host under it are in
    scope: the start host without ``www.``, or the registrable domain for a
    scan that ran the legacy :data:`SubdomainRule`."""
    path_prefix: str = "/"
    """URL path prefix (always ends in ``/``). ``/`` means whole-host."""
    host_pattern: str | None = None
    """A start address's wildcard pattern (:class:`AddressPattern`): every
    host it matches is in scope too, whatever ``allow_subdomains`` says."""


def registrable_domain(host: str) -> str:
    """The host's organization part, from the public suffix list: ``umich.edu`` for
    ``www.lsa.umich.edu``. A host with no public ending is its own."""
    parts = _extract(host)
    if not parts.domain or not parts.suffix:
        return host
    return f"{parts.domain}.{parts.suffix}"


def _looks_like_filename(segment: str) -> bool:
    """True if the last path segment looks like a file (has a dot + extension)."""
    return "." in segment and not segment.startswith(".")


def _path_prefix_for(path: str) -> str:
    """Pick a path-scope prefix from a seed URL path.

    Rules (see module docstring for rationale):

      * ``/`` → ``/`` (whole-host)
      * ends in ``/`` → returned as-is
      * last segment has an extension (``/docs/intro.html``) → the
        directory of that file (``/docs/``)
      * otherwise → auto-add a trailing slash (``/bicentennial`` →
        ``/bicentennial/``)
    """
    if not path or path == "/":
        return "/"
    if path.endswith("/"):
        return path
    last_slash = path.rfind("/")
    last_segment = path[last_slash + 1 :]
    if _looks_like_filename(last_segment):
        # Include everything up to and including the last '/'.
        return path[: last_slash + 1]
    return path + "/"


def normalize_seed_url(seed_url: str) -> str:
    """Return ``seed_url`` with a trailing slash added when the last path
    segment looks like a directory (no extension).

    Canonicalizes the input a user likely typed into a form. Does not alter
    seeds that look like files or already end with ``/``.
    """
    parts = urlsplit(seed_url.strip())
    path = parts.path or "/"
    if path == "/" or path.endswith("/"):
        return urlunsplit(parts)
    last_segment = path[path.rfind("/") + 1 :]
    if _looks_like_filename(last_segment):
        return urlunsplit(parts)
    return urlunsplit(parts._replace(path=path + "/"))


def build_scope(
    seed_url: str,
    *,
    whole_host: bool = False,
    subdomain_rule: SubdomainRule = "start_host",
    host_pattern: str | None = None,
) -> HostScope:
    """Derive a ``HostScope`` from a seed URL.

    Set ``whole_host=True`` to keep the old behavior (ignore path; follow
    every in-host link). By default the scope is path-constrained, so
    ``/bicentennial/`` crawls only ``/bicentennial/*``, not the whole site.
    ``subdomain_rule`` decides which hosts ``allow_subdomains`` reaches;
    ``host_pattern`` adds the hosts a wildcard start address matches.
    """
    parts = urlsplit(seed_url)
    host = (parts.hostname or "").lower()
    prefix = "/" if whole_host else _path_prefix_for(parts.path or "/")
    registrable = registrable_domain(host)
    return HostScope(
        registrable_domain=registrable,
        seed_host=host,
        subdomain_root=_strip_www(host) if subdomain_rule == "start_host" else registrable,
        path_prefix=prefix,
        host_pattern=host_pattern,
    )


def _strip_www(host: str) -> str:
    return host[4:] if host.startswith("www.") else host


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0"})  # noqa: S104  (string constant for URL host matching, not a bind address)
_CANONICAL_LOOPBACK = "127.0.0.1"

_INLINE_SVG_SCHEME = "inline-svg://"


def compare_key(url: str) -> str:
    """Canonicalize ``url`` for cross-scan matching.

    Two rules beyond :func:`normalize`:

      * On loopback hosts (``127.0.0.1``/``localhost``/``::1``/``0.0.0.0``)
        the port is dropped and the host name is canonicalized to
        ``127.0.0.1``. This way a rescan run against a different dev-server
        port doesn't register every finding as "new + resolved".
      * Inline-SVG pseudo-URLs (``inline-svg://<page_url>#<position>``) have
        the embedded page URL normalized the same way.

    For any other host, the input is returned unchanged, a port change on
    a real host is semantically significant and should not be papered over.
    """
    if url.startswith(_INLINE_SVG_SCHEME):
        inner = url[len(_INLINE_SVG_SCHEME) :]
        frag = ""
        if "#" in inner:
            # The embedded page URL may itself be a hash-router URL. The last
            # fragment is the inline SVG position; everything before it is
            # the page identity.
            inner, frag = inner.rsplit("#", 1)
        return f"{_INLINE_SVG_SCHEME}{compare_key(inner)}" + (f"#{frag}" if frag else "")

    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    host = (parts.hostname or "").lower()
    if host not in _LOOPBACK_HOSTS:
        return url

    scheme = parts.scheme.lower()
    path = parts.path or "/"
    query_pairs = parse_qsl(parts.query, keep_blank_values=True)
    query = urlencode(sorted(query_pairs))
    fragment = _spa_route_fragment(parts.fragment)
    return urlunsplit((scheme, _CANONICAL_LOOPBACK, path, query, fragment))


def is_in_scope(url: str, scope: HostScope, *, allow_subdomains: bool = False) -> bool:
    """Return True if ``url`` should be crawled under ``scope``.

    Checks, in order:
      * ``http``/``https`` scheme only
      * host matches the seed (or is ``scope.subdomain_root`` or a host
        under it when ``allow_subdomains`` is set, or matches
        ``scope.host_pattern``)
      * path starts with ``scope.path_prefix`` (``/`` matches everything)

    The ``www.`` vs apex host variance is normalized so ``example.com`` and
    ``www.example.com`` are treated as the same site.
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower()
    if not host:
        return False
    if allow_subdomains:
        # Whole name parts only, as a ``*.bus.umich.edu`` wildcard matches:
        # ``mbus.umich.edu`` ends in the text "bus.umich.edu" but is not
        # under ``bus.umich.edu``.
        root = scope.subdomain_root
        host_ok = host == root or host.endswith("." + root)
    else:
        host_ok = _strip_www(host) == _strip_www(scope.seed_host)
    if not host_ok and scope.host_pattern is not None:
        host_ok = host_matches(host, scope.host_pattern)
    if not host_ok:
        return False

    if scope.path_prefix == "/":
        return True
    path = parts.path or "/"
    # Match against the prefix itself OR the prefix with its trailing '/'
    # dropped, so a link to ``/bicentennial`` resolves as in-scope for a
    # ``/bicentennial/`` prefix, letting the server's redirect settle it.
    bare = scope.path_prefix.rstrip("/")
    return path == bare or path.startswith(scope.path_prefix)


def link_refusal(
    url: str,
    scope: HostScope,
    *,
    allow_subdomains: bool = False,
    blocked_patterns: Iterable[str] = DEFAULT_BLOCKED_URL_PATTERNS,
    excluded_scopes: Iterable[str] = (),
) -> Literal["document", "out_of_scope", "blocklist"] | None:
    """Why a scan does not open this link, or None when it may.

    The one rule for the app's own scans (``orchestrator._consider_url``) and
    for the companion of a hosted sign-in scan. The companion had a copy that
    knew only the scope. So it opened sign-out, delete and remove links as the
    person who had signed in, and a link to a Word file ended its scan (until
    2026-12-24).

    ``document`` is an address that names a file, such as a .pdf or .docx: it is
    no page. A link that changes something under a word that is not in
    ``blocked_patterns`` is still opened.
    """
    if classify_url(url) is not None:
        return "document"
    if not is_in_scope(url, scope, allow_subdomains=allow_subdomains):
        return "out_of_scope"
    if is_blocked(url, blocked_patterns) or is_excluded(url, excluded_scopes):
        return "blocklist"
    return None


# --------------------------------------------------------------------------
# Address patterns: a start address with wildcards
# --------------------------------------------------------------------------
#
# Decided by the developer on 2026-12-10: New scan's address, the axcess
# command and an agent's scan may name several sites at once with the
# wildcards an operating system uses for file names (glob): ``*`` for any
# characters, ``?`` for one, ``[ab]``, ``[a-z]`` and ``[!a]`` (or ``[^a]``)
# for one of a set. As in a file name, a dot is an ordinary character, so
# ``*bus.umich.edu`` matches ``mbus.umich.edu`` and ``x.mbus.umich.edu``.
#
# Two rules a file name pattern does not have, each for a reason:
#
# * A leading ``*.`` also matches the name without it: ``*.bus.umich.edu``
#   covers ``bus.umich.edu``. It stands for "Follow links to subdomains",
#   which has always covered the start host itself, and turns that switch on.
# * A trailing ``.*`` means "any ending" (.edu, .com, .co.uk: the public
#   suffix list), not any characters. A plain glob ``bus.umich.*`` would also
#   match ``bus.umich.evil.com``, a host run by someone else.
#
# And one limit (the developer's choice, 2026-12-10): the organization's own
# name is written out. ``bus*.umich.edu`` and ``*.bus.umich.*`` are allowed;
# ``bus*``, ``*bus``, ``*umich.edu`` and ``*.edu`` are refused, because they
# would match websites run by anyone. Every match therefore ends in the
# written name, ``.umich.edu`` here, or ``umich`` plus some ending.
#
# Only the site name may hold wildcards; the path is a plain path, which
# limits the pages on every matching site, as a plain address's path does.

GLOB_CHARS = frozenset("*?[")
ANY_ENDING = ".*"
_SCHEME_PREFIX = re.compile(r"^([a-z][a-z0-9+.-]*)://", re.IGNORECASE)
# What may follow a ``?`` in a site name: more of the name, reaching its
# ending, and perhaps a port (``bus?.umich.edu:8443``). Anything else
# (``example.edu?page=2``) is the start of a query.
_HOST_REST = re.compile(r"^[a-z0-9.*?\[\]!^-]*\.[a-z0-9.*?\[\]!^-]*(?::[0-9]*)?$", re.IGNORECASE)

ORGANIZATION_REQUIRED = (
    "Write out the organization's name in the pattern, such as *.bus.umich.edu or "
    "bus*.umich.edu. A pattern without it, such as bus* or *.edu, would match websites run "
    "by anyone."
)


class AddressPatternError(ValueError):
    """A start address with wildcards that Axcess cannot scan; says why."""


@dataclass(frozen=True)
class AddressPattern:
    """A start address that names its sites with wildcards."""

    scheme: str
    host_pattern: str
    """Lower case; ends in ``.*`` for any ending."""
    port: str
    """``":8443"``, or empty."""
    path: str

    @property
    def subdomains(self) -> bool:
        """A leading ``*.``: "Follow links to subdomains" is on."""
        return self.host_pattern.startswith("*.")

    @property
    def any_ending(self) -> bool:
        return self.host_pattern.endswith(ANY_ENDING)

    @property
    def start_host(self) -> str | None:
        """The site to start at when the pattern names one: ``bus.umich.edu``
        for ``*.bus.umich.edu``. None when the person must say where."""
        if not self.subdomains or self.any_ending:
            return None
        rest = self.host_pattern[2:]
        return None if any(char in GLOB_CHARS for char in rest) else rest

    @property
    def address(self) -> str:
        return f"{self.scheme}://{self.host_pattern}{self.port}{self.path}"

    def url_at(self, host: str) -> str:
        """The address on one real site, with the pattern's path."""
        return f"{self.scheme}://{host}{self.port}{self.path}"


def _split_authority(text: str) -> tuple[str, str]:
    """``text`` (after the scheme) split into the site part and the rest.

    A ``?`` belongs to the site name when what follows it, up to the next
    ``/`` or ``#``, is more of a name that reaches a dot (``bus?.umich.edu``);
    otherwise it starts a query, as in any address.
    """
    end = len(text)
    index = 0
    while index < len(text):
        char = text[index]
        if char in "/#":
            end = index
            break
        if char == "?":
            tail = re.split(r"[/#]", text[index + 1 :], maxsplit=1)[0]
            if not _HOST_REST.match(tail):
                end = index
                break
        index += 1
    return text[:end], text[end:]


def parse_address_pattern(address: str) -> AddressPattern | None:
    """The pattern in ``address``, or None when its site name has no wildcard.

    Raises :class:`AddressPatternError` for a pattern Axcess cannot scan.
    A scheme left out means https://.
    """
    text = address.strip()
    match = _SCHEME_PREFIX.match(text)
    scheme = match.group(1).lower() if match else "https"
    if match:
        text = text[match.end() :]
    authority, rest = _split_authority(text.removeprefix("//"))
    if authority.startswith("[") and ":" in authority.partition("]")[0]:
        return None  # an IPv6 address, such as [::1]; a [ab] set has no colon
    host, _, port = authority.rpartition("@")[2].partition(":")
    if not any(char in GLOB_CHARS for char in host):
        return None
    if "@" in authority:
        raise AddressPatternError(
            "An address with * cannot include a user name or password. Give the site name only."
        )
    if scheme not in ("http", "https"):
        raise AddressPatternError("The website address must start with http:// or https://.")
    if port and not port.isdigit():
        raise AddressPatternError("Use * only in the site name, not in the port number.")
    if "?" in rest or "#" in rest:
        raise AddressPatternError(
            "An address with * cannot have a ? or # part. Give the site name and path only, "
            "such as *.bus.umich.edu/programs/."
        )
    if any(char in GLOB_CHARS for char in rest):
        raise AddressPatternError("Use * only in the site name, not in the path after the first /.")
    host = host.lower()
    _check_brackets(host)
    labels = host.split(".")
    if any(not label for label in labels):
        raise AddressPatternError("The site name has two dots in a row, or ends with a dot.")
    _check_organization(host)
    path = urlsplit(normalize_seed_url(f"https://example.invalid{rest or '/'}")).path
    return AddressPattern(
        scheme=scheme, host_pattern=host, port=f":{port}" if port else "", path=path
    )


_UNCLOSED = "A [ in the pattern needs a ] to close it, such as bus[12].umich.edu."


def _check_brackets(host: str) -> None:
    # A [ with no ] after it is the mistake to name, before any dot inside.
    if host.count("[") > host.count("]") or host.rfind("[") > host.rfind("]"):
        raise AddressPatternError(_UNCLOSED)
    inside = False
    for char in host:
        if char == "[":
            if inside:
                raise AddressPatternError(_UNCLOSED)
            inside = True
        elif char == "]":
            inside = False
        elif char == "." and inside:
            # A dot in a set would move where each part of the name ends.
            raise AddressPatternError(
                "A [ ] set cannot hold a dot. Put only letters or digits in it."
            )
    if inside:
        raise AddressPatternError(_UNCLOSED)


def _has_glob(text: str) -> bool:
    return any(char in GLOB_CHARS for char in text)


def _public_ending(host: str) -> str:
    """The public ending (suffix) of ``host``: ``edu``, ``co.uk``.

    An ending the list does not have, such as ``localhost``, ``internal`` or
    a new one the bundled copy predates, is the last part of the name: the
    public suffix list's own default rule ("*"). The library leaves it empty.
    """
    return _extract(host).suffix or host.rpartition(".")[2]


def _check_organization(host: str) -> None:
    """Refuse a pattern that does not write out the organization's name."""
    if host.endswith(ANY_ENDING):
        body = host[: -len(ANY_ENDING)]
        organization = body.rpartition(".")[2]
        if not organization or _has_glob(organization):
            raise AddressPatternError(ORGANIZATION_REQUIRED)
        return
    labels = host.split(".")
    last = labels[-1]
    if len(labels) == 1 or last == "*":
        raise AddressPatternError(ORGANIZATION_REQUIRED)
    if _has_glob(last):
        raise AddressPatternError(
            "To match any ending, end the pattern with .*, such as bus.umich.*. A part of an "
            "ending, such as .e*, is not allowed."
        )
    # The public suffix list is asked about the name with each wildcard (or
    # set) standing in as a letter: the library reads a ``?`` as the start
    # of a query. A set holds no dot, so every part keeps its place.
    plain = re.sub(r"\[[^\]]*\]|[*?]", "x", host)
    suffix = _public_ending(plain)
    organization_at = len(labels) - (suffix.count(".") + 1) - 1
    if organization_at < 0 or _has_glob(labels[organization_at]):
        raise AddressPatternError(ORGANIZATION_REQUIRED)


def _glob(text: str, pattern: str) -> bool:
    # ``[^a]`` is the shells' other spelling of ``[!a]``; fnmatch reads only
    # the second.
    return fnmatchcase(text, pattern.replace("[^", "[!"))


def host_matches(host: str, pattern: str) -> bool:
    """True when ``host`` is one of the sites ``pattern`` names (see above)."""
    host = host.lower().rstrip(".")
    candidates = (pattern, pattern[2:]) if pattern.startswith("*.") else (pattern,)
    for candidate in candidates:
        if candidate.endswith(ANY_ENDING):
            suffix = _public_ending(host)
            if len(suffix) >= len(host):
                continue
            if _glob(host[: -len(suffix) - 1], candidate[: -len(ANY_ENDING)]):
                return True
        elif _glob(host, candidate):
            return True
    return False


def stored_host_pattern(config: Any) -> str | None:
    """The host pattern a stored scan config ran with, or None."""
    value = config.get("host_pattern") if isinstance(config, Mapping) else None
    return value if isinstance(value, str) and value else None
