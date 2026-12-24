"""The server's routes that are not actions, so that none is forgotten.

"Everything the app window can do" (AGENTS.md, "The ``axcess`` command and the
agent (MCP) server") holds only if each route of the server is in the catalogue
or is left out on purpose. ``tests/unit/test_action_catalogue.py`` compares the
server's own list with the catalogue and the list here, and fails for a
route that is in neither, in both, or no longer there.

For a new route: describe it in ``catalogue.py``, or add it to
:data:`LEFT_OUT` under a reason.
"""

from __future__ import annotations

#: Routes that never become actions, by the reason.
LEFT_OUT: dict[str, tuple[str, ...]] = {
    "The app window itself: its pages, icons and styles. There is nothing to do with them.": (
        "GET /",
        "GET /app",
        "GET /app/",
        "GET /app/{path:path}",
        "GET /app/favicon.svg",
        "GET /favicon.ico",
        "GET /favicon.svg",
        # Loaded by the page inspector's view of a saved copy.
        "GET /api/scans/{scan_id:int}/pages/{page_id:int}/saved-styles.css",
    ),
    "The server's own description of its routes, for developers.": (
        "GET /docs",
        "GET /docs/oauth2-redirect",
        "GET /openapi.json",
        "GET /redoc",
    ),
    "What another action already gives.": (
        # ``issue list`` has both counts.
        "GET /api/scans/{scan_id:int}/issue-counts",
        # ``issue list`` and ``issue show`` have the same groups, of rules and
        # of images with text, with every number in them.
        "GET /api/scans/{scan_id:int}/a11y/by-rule",
        "GET /api/scans/{scan_id:int}/findings/grouped",
        # ``occurrence list`` has the same occurrences, by criterion.
        "GET /api/scans/{scan_id:int}/a11y/by-rule/findings",
        # ``report compare``. The app no longer asks for this older one, which
        # knows only the images with text.
        "GET /api/scans/{scan_id:int}/diff",
        # ``page show`` has the page's reviews, with all the rest about the page.
        "GET /api/scans/{scan_id:int}/pages/{page_id:int}/reviews",
        # ``issue show`` reads it first, and has all that it gives.
        "GET /api/scans/{scan_id:int}/confirmed-problems",
        # ``page review`` can give each occurrence the answer it had. This takes
        # back one press in the page inspector, all that it changed at once, and
        # needs the answer to that press.
        "POST /api/scans/{scan_id:int}/reviews/undo",
        # ``ai status`` has the settings and the download.
        "GET /api/ai/preferences",
        "GET /api/ai/install",
    ),
    "How a program finds the server and lets a browser in, not something a person does "
    "in the app.": (
        "GET /health",
        "GET /open",
        "POST /api/open-links",
    ),
    "The person's own choice about what the command and AI agents may use. Only the app can "
    "change it.": (
        "GET /api/program-access",
        "PUT /api/program-access",
    ),
    "Adding the axcess command to the person's terminal. A program that already runs it has "
    "nothing to add, and may not add itself: only the app can change it.": (
        "GET /api/terminal-command",
        "PUT /api/terminal-command",
    ),
    "Between the server and the helper app of a hosted sign-in scan, which has its own mTLS "
    "identity.": (
        "POST /api/agents/enroll",
        "GET /api/agents/{enrollment_id}/work",
        "POST /api/agents/{enrollment_id}/heartbeat",
        "POST /api/agents/{enrollment_id}/events",
        "POST /api/agents/{enrollment_id}/artifacts",
    ),
    "Hosted sign-in scans. They need a person's identity, signed by the organization's proxy, "
    "which the command and an agent do not have.": (
        "GET /api/protected-scans",
        "POST /api/protected-scans",
        "GET /api/protected-scans/identity-context",
        "GET /api/protected-scans/{scan_id:int}",
        "GET /api/protected-scans/{scan_id:int}/issue-index",
        "GET /api/protected-scans/{scan_id:int}/manual-checks",
        "PATCH /api/protected-scans/{scan_id:int}/manual-checks/{criterion_sc}",
        "POST /api/protected-scans/{scan_id:int}/exports/redacted",
        "POST /api/protected-scans/{scan_id:int}/agent-enrollments",
        "GET /api/protected-scans/{scan_id:int}/companion",
        "POST /api/protected-scans/{scan_id:int}/companion-start",
        "POST /api/protected-scans/{scan_id:int}/stop",
    ),
}
