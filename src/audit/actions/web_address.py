"""Complete a web address typed without its scheme, as New scan does.

The form completes it in the browser, to show the whole address before the scan
(``src/audit/web/frontend/src/lib/webAddress.ts``, with the reasons). The server
takes only a whole address, so the command does the same here, by the same rules:
``tests/unit/test_web_address.py`` keeps the two in step.
"""

from __future__ import annotations

import re

#: "name://", or "name:" that is not a host and its port.
_HAS_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:(?!\d)", re.IGNORECASE)
_IPV4 = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")


def with_scheme(address: str) -> str:
    """https:// for a website, http:// for localhost and an IP address."""
    typed = address.strip()
    if not typed or _HAS_SCHEME.match(typed):
        return typed
    rest = typed.removeprefix("//")
    host = re.split(r"[/?#]", rest, maxsplit=1)[0].rpartition("@")[2].lower()
    # An IPv6 address is in brackets with colons, such as [::1]; a site name
    # pattern may start with a set, such as [ab]x.umich.edu, which has none.
    ipv6 = host.startswith("[") and ":" in host.partition("]")[0]
    if not ipv6:
        host = host.partition(":")[0]
    local = host == "localhost" or host.endswith(".localhost") or ipv6
    return f"{'http' if local or _IPV4.match(host) else 'https'}://{rest}"
