"""Every way a page's saved HTML reaches another address.

Links come from :func:`audit.analyzer.semantic.extractor.extract_links`, the
reader the link-purpose check (SC 2.4.4) already uses, so a link's text here
is the same accessible name that check reports. Frames, objects and embeds
are read here, named by their ``title`` or ``aria-label`` as a screen reader
would name them.

Links revealed by a click are not in the saved HTML: the interaction probe
reports them (``FetchResult.revealed_links``) and the tracker merges them.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from audit.analyzer.semantic.extractor import extract_links
from audit.crawler import url_policy
from audit.html_tree import HTMLParser, Node, link_attribute
from audit.linked_files.formats import RefKind

#: Addresses read per page, links and embeds together.
MAX_PER_PAGE = 2000
_MAX_URL = 2048

_EMBEDS: tuple[tuple[str, str, RefKind], ...] = (
    ("iframe[src]", "src", "iframe"),
    ("object[data]", "data", "object"),
    ("embed[src]", "src", "embed"),
)


@dataclass(frozen=True)
class FoundLink:
    """One place on a page that reaches ``url``."""

    url: str
    how: RefKind
    #: Accessible name of the link, or the frame's or embed's title.
    text: str
    #: Accessible name of the control whose click revealed the link.
    revealed_by: str | None = None


def resolve(base_url: str, href: str) -> str | None:
    """The normalized absolute address ``href`` names, or None.

    Only http and https, never an address with a user name or password in
    it (it would be stored and shown), and never one longer than browsers
    accept.
    """
    try:
        absolute = urljoin(base_url, href.strip())
        parts = urlsplit(absolute)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return None
        if parts.username is not None or parts.password is not None:
            return None
        if len(absolute) > _MAX_URL:
            return None
        return url_policy.normalize(absolute)
    except ValueError:
        return None


def _collapse(text: str | None) -> str:
    return " ".join((text or "").split())


def find_links(body: bytes, base_url: str) -> list[FoundLink]:
    """Every link and embed in ``body``, in document order, bounded."""
    out: list[FoundLink] = []
    # Only a link's address and name are kept, so the text around it is not read.
    for link in extract_links(body, ancestor_depth=0):
        url = resolve(base_url, link.href)
        if url is not None:
            out.append(FoundLink(url=url, how="link", text=link.accessible_name))
        if len(out) >= MAX_PER_PAGE:
            return out
    try:
        tree = HTMLParser(body)
    except Exception:
        return out
    for selector, attribute, how in _EMBEDS:
        for node in tree.css(selector):
            url = resolve(base_url, node.attributes.get(attribute) or "")
            if url is None:
                continue
            name = _collapse(node.attributes.get("aria-label")) or _collapse(
                node.attributes.get("title")
            )
            if not name and how == "object":
                # An object's content is its fallback, which is what a
                # screen reader reads when the object has no name.
                name = _collapse(node.text())
            out.append(FoundLink(url=url, how=how, text=name))
            if len(out) >= MAX_PER_PAGE:
                return out
    return out


#: The elements a saved page reaches a file with, and the attribute that
#: names it, in the order the inspector counts them.
_PLACE_TAGS: tuple[tuple[str, str], ...] = (
    ("a", "href"),
    ("iframe", "src"),
    ("object", "data"),
    ("embed", "src"),
)


def elements_reaching(tree: HTMLParser, base_url: str) -> Iterator[tuple[Node, str, str]]:
    """Each element of a saved page that reaches an address, with its tag and that address.

    The one rule for which elements of a saved copy count as reaching a
    file: the page inspector marks these (``document_on_page``) and the
    hidden-link check measures them (:mod:`audit.linked_files.hidden_links`),
    so the two always agree on which links they mean. The address is read
    with :func:`resolve`, as the scan read it; an element inside a
    ``<template>`` or ``<noscript>`` is left out, as the inspector leaves it
    out, and so is an in-page ``#`` link.
    """
    from audit.extractor.places import hidden_from_inspector

    for tag, attribute in _PLACE_TAGS:
        for node in tree.css(tag):
            raw = link_attribute(node, attribute)
            if not raw or hidden_from_inspector(node):
                continue
            if tag == "a" and raw.strip().startswith("#"):
                continue
            url = resolve(base_url, raw)
            if url is not None:
                yield node, tag, url


def nodes_reaching(tree: HTMLParser, base_url: str, file_url: str) -> Iterator[tuple[Node, str]]:
    """Each element of a saved page that reaches ``file_url``, with its tag
    (:func:`elements_reaching`, for one file)."""
    for node, tag, url in elements_reaching(tree, base_url):
        if url == file_url:
            yield node, tag
