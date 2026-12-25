"""Every route of the server is an action, or is left out on purpose.

Keeps "a person at a terminal and an outside AI agent can do everything the app
window can do" true (AGENTS.md). See ``audit.actions.other_routes``.
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest
from fastapi.routing import APIRoute
from starlette.routing import Route
from support.app_routes import every_route

from audit.actions.catalogue import ACTIONS, Action
from audit.actions.other_routes import LEFT_OUT
from audit.web import server


@pytest.fixture
def routes(
    tmp_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Route]:
    """The server's routes by "METHOD /path", the desktop app's own included."""
    monkeypatch.setenv("AUDIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AUDIT_DESKTOP", "1")
    app = server.create_app(db_path=tmp_path / "audit.db", blob_dir=tmp_path / "blobs")
    return {
        f"{method} {route.path}": route
        for route in every_route(app)
        if isinstance(route, Route | APIRoute)
        for method in route.methods or ()
        if method != "HEAD"
    }


def _called() -> set[str]:
    # Two actions may call one route and show it differently (``report show``
    # and ``scan status``).
    return {f"{action.method} {action.path}" for action in ACTIONS}


def test_every_route_is_an_action_or_left_out(routes: dict[str, Route]) -> None:
    left_out = [route for group in LEFT_OUT.values() for route in group]
    known = Counter([*_called(), *left_out])
    assert [route for route, times in known.items() if times > 1] == [], "listed twice"
    assert sorted(set(routes) - set(known)) == [], (
        "new routes: describe each in audit/actions/catalogue.py, or add it to LEFT_OUT "
        "in audit/actions/other_routes.py with the reason"
    )
    assert sorted(set(known) - set(routes)) == [], "the server no longer has these routes"


@pytest.mark.parametrize("action", ACTIONS, ids=lambda action: action.name)
def test_an_action_sends_names_its_route_takes(
    action: Action[Any], routes: dict[str, Route]
) -> None:
    """A wrong query name is silently ignored by the server, so check it here."""
    sent = {
        field.serialization_alias or name
        for name, field in action.input.model_fields.items()
        if not field.exclude
    }
    in_path = set(re.findall(r"\{(\w+)", action.path))
    if action.picture and action.fill:
        # What is given finds the picture's content hash, and only that is sent.
        assert set(re.findall(r"\{(\w+)", action.fill[0])) <= sent
        sent = set(action.input.model_construct().wire())
    assert in_path <= sent
    if action.method != "GET":
        return
    route = routes[f"GET {action.path}"]
    assert isinstance(route, APIRoute)
    taken = {parameter.alias for parameter in route.dependant.query_params}
    assert sent - in_path <= taken


def test_a_list_read_first_is_asked_with_names_its_route_takes(routes: dict[str, Route]) -> None:
    for action in ACTIONS:
        path, _, query = (action.fill[0] if action.fill else "").partition("?")
        if query:
            route = routes[f"GET {path}"]
            assert isinstance(route, APIRoute)
            taken = {parameter.alias for parameter in route.dependant.query_params}
            assert set(parse_qs(query)) <= taken, action.name


def test_a_list_read_first_is_an_action_too() -> None:
    first = {f"GET {action.fill[0].partition('?')[0]}" for action in ACTIONS if action.fill}
    # ``issue show`` has all of this one in its result.
    assert first - _called() == {"GET /api/scans/{scan_id:int}/confirmed-problems"}
