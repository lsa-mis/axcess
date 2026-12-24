"""Every route of the app, those of an included router too.

Since FastAPI 0.137, ``app.routes`` holds an included router as one entry. A
loop over it passes by that router's routes and says nothing, so a test of
"every route" would quietly check fewer. Such tests ask :func:`every_route`.
"""

from __future__ import annotations

from fastapi import FastAPI, routing
from starlette.routing import BaseRoute

# FastAPI 0.136 does not have it, and lists every route in ``app.routes``.
_iter_route_contexts = getattr(routing, "iter_route_contexts", None)


def every_route(app: FastAPI) -> list[BaseRoute]:
    """The routes in the order they were added, each with its whole address."""
    if _iter_route_contexts is None:
        return list(app.routes)
    found = []
    for context in _iter_route_contexts(app.routes):
        route = context.original_route
        # The logs name a request by this ``path`` (``access.py``, and the slow
        # request log in ``server.py``).
        assert getattr(route, "path", None) == context.path, (
            f"{context.path}: give its router the prefix with APIRouter(prefix=...). "
            "One given to include_router() is missing from the logs."
        )
        found.append(route)
    return found
