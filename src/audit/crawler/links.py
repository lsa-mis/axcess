"""Find the addresses a page leads to, from its HTML alone.

The crawl used to read only ``<a href>``. Two common ways a page leads
somewhere else were invisible to it:

* image maps, ``<area href>``, which are links in every way but their tag;
* buttons. A ``<button onclick="location.href='/next.html'">`` and a form
  that is nothing but a button (``<form action="/results.html"><button>``)
  both take the user to another page, and a scan that ignores them misses it.

This reads those too, from the static HTML or the rendered page, without
running scripts. It reads only literal addresses: a handler that builds the
address in code is still found only by Click-Through, which operates the
control in a browser.

A form counts only when submitting it sends the user nowhere but its action
address: method GET, and no field a person types into or chooses. A search
box or a sign-in form is left alone, and a POST form never counts, because
submitting one can change data on the site. Each submit button is its own
way out: its ``name=value`` is part of the address it leads to, and its
``formaction`` or ``formmethod`` replaces the form's (a button that posts is
left alone). An image button is left alone too, since it sends where it was
clicked.

An onclick address counts only when the quoted text is the whole address,
not the start of one built in code (``'/item/' + id``).
"""

from __future__ import annotations

import re
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit

from audit.html_tree import HTMLParser, Node, css_in_turn, link_attribute

# location = '…', location.href = '…', location.assign('…'),
# location.replace('…') and window.open('…'), with a literal address. The
# quote must end the expression (then ; ) , } or the end), so the prefix of an
# address built in code, as in '/item/' + id, is not taken for a page.
_ONCLICK_URL = re.compile(
    r"""(?:location(?:\.href)?\s*=\s*|location\.(?:assign|replace)\s*\(\s*|window\.open\s*\(\s*)"""
    r"""(['"])(?P<url>[^'"]+)\1(?=\s*(?:[;),}]|$))""",
)

# Input types that a person does not type into or choose: a form holding only
# these goes to one fixed address when its button is pressed.
_FIXED_INPUT_TYPES = frozenset({"hidden", "submit", "button", "image", "reset"})

# Links first, then image maps, click handlers and forms. A scan visits pages
# in the order they are found, so this decides which ones a page limit keeps.
_SELECTORS = ("a[href]", "area[href]", "[onclick]", "form")


def discover_links(base_url: str, body: bytes | str) -> list[str]:
    """Absolute addresses the page leads to, in the order of ``_SELECTORS``, unnormalized.

    Returns an empty list for a body the parser cannot read. Callers still
    normalize, scope-check and deduplicate each address.
    """
    try:
        tree = HTMLParser(body)
    except Exception:  # selectolax can raise on exotic inputs
        return []
    found: list[str] = []
    for node in css_in_turn(tree, *_SELECTORS):
        for raw in _addresses(node):
            try:
                found.append(urljoin(base_url, raw))
            except ValueError:
                continue
    return found


def _addresses(node: Node) -> list[str]:
    out: list[str] = []
    tag = node.tag
    if tag in ("a", "area"):
        href = link_attribute(node, "href")
        if href and not href.lower().startswith("javascript:"):
            out.append(href)
    onclick = node.attributes.get("onclick")
    if onclick:
        out.extend(match.group("url") for match in _ONCLICK_URL.finditer(onclick))
    if tag == "form":
        out.extend(_button_only_form_actions(node))
    return out


def _button_only_form_actions(form: Node) -> list[str]:
    """The addresses a GET form with no user fields goes to, one per button.

    Empty for a form with a field a person fills in. A form with no submit
    button gives its own action, as before.
    """
    if form.css_first("select, textarea") is not None:
        return []
    hidden: list[tuple[str, str]] = []
    for field in form.css("input"):
        kind = _attr(field, "type", "text").lower()
        if kind not in _FIXED_INPUT_TYPES:
            return []
        name = field.attributes.get("name")
        if kind == "hidden" and name:
            hidden.append((name, field.attributes.get("value") or ""))
    form_method = _attr(form, "method", "get").lower()
    form_action = _attr(form, "action")
    submitters = [
        node
        for node in css_in_turn(form, "button", "input[type=submit i]", "input[type=image i]")
        if _attr(node, "type", "submit").lower() in ("submit", "image")
        and "disabled" not in node.attributes
    ]
    if not submitters:
        address = _get_address(form_method, form_action, hidden)
        return [address] if address is not None else []
    out: list[str] = []
    for button in submitters:
        if _attr(button, "type").lower() == "image":
            continue  # sends the click's position (name.x, name.y) too
        pairs = list(hidden)
        name = button.attributes.get("name")
        if name:
            pairs.append((name, button.attributes.get("value") or ""))
        address = _get_address(
            _attr(button, "formmethod") or form_method,
            _attr(button, "formaction") or form_action,
            pairs,
        )
        if address is not None and address not in out:
            out.append(address)
    return out


def _attr(node: Node, name: str, default: str = "") -> str:
    return (node.attributes.get(name) or default).strip()


def _get_address(method: str, action: str, pairs: list[tuple[str, str]]) -> str | None:
    """The address a GET submission of ``pairs`` to ``action`` opens, else None."""
    if method.lower() != "get" or not action:
        return None
    try:
        parts = urlsplit(action)
    except ValueError:  # no address at all, such as "http://[site]/search"
        return None
    # A GET submission replaces the action's query with the form's fields.
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), ""))
