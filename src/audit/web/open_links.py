"""One-time links that let a browser in: ``/open?code=…&next=/app/…``.

A browser cannot send the server's key in a header when a person opens an
address, and the key must not be in an address, where history, logs and
screenshots keep it. So a program that has the key (the desktop shell,
``audit serve`` for the link it prints, ``audit link``) asks for a code, and
opens ``/open`` with it. The server swaps the code for a cookie and goes on to
``next``. A code works once, for ten minutes.

Decided by the developer, 2026-12-04 (plan, "Decisions, second round", item 2).
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, Field

from audit.web.access import OPEN_PATH, AccessPolicy, Refusal, access_cookie, refusal_response

CODE_LIFETIME_S = 600.0
_MAX_CODES = 100
APP_HOME = "/app/"

USED_LINK_MESSAGE = (
    "This link has already been used, or it is more than 10 minutes old. "
    "For a new link, run “uv run audit link” in the Axcess folder."
)


class OneTimeCodes:
    """Codes waiting to be used. In memory only, so a restart ends them all."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._expires: dict[str, float] = {}

    def make(self) -> str:
        now = self._clock()
        self._expires = {code: end for code, end in self._expires.items() if end > now}
        while len(self._expires) >= _MAX_CODES:
            self._expires.pop(next(iter(self._expires)))
        code = secrets.token_urlsafe(32)
        self._expires[code] = now + CODE_LIFETIME_S
        return code

    def use(self, code: str) -> bool:
        """Whether ``code`` lets the caller in. It never does so again."""
        end = self._expires.pop(code, None)
        return end is not None and end > self._clock()


def own_path(value: str) -> str:
    """``value`` if it is a screen of the app, else the app's first screen.

    Never an outside address. ``/`` is the app on the frontend development
    server, which serves it there.
    """
    plain = value.isprintable() and "\\" not in value
    return value if value == "/" or (plain and value.startswith(APP_HOME)) else APP_HOME


class OpenLinkRequest(BaseModel):
    next: str = Field(default=APP_HOME, max_length=2000)


class OpenLink(BaseModel):
    path: str


def add_open_link_routes(
    app: FastAPI, policy: AccessPolicy, codes: OneTimeCodes | None = None
) -> None:
    waiting = codes or OneTimeCodes()

    @app.post("/api/open-links")
    async def create_open_link(body: OpenLinkRequest) -> OpenLink:
        """A one-time link. The access gate has already checked the key."""
        query = urlencode({"code": waiting.make(), "next": own_path(body.next)})
        return OpenLink(path=f"{OPEN_PATH}?{query}")

    @app.get(OPEN_PATH, include_in_schema=False)
    async def open_link(request: Request, code: str = "", next: str = APP_HOME) -> Response:
        if not waiting.use(code):
            return refusal_response(Refusal(401, USED_LINK_MESSAGE), request.scope)
        response = RedirectResponse(own_path(next), status_code=303)
        response.headers["Set-Cookie"] = access_cookie(policy, request.scope)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response
