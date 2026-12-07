"""The server's routes that are not actions, so that none is forgotten.

"Everything the app window can do" (AGENTS.md, "The ``axcess`` command and the
agent (MCP) server") holds only if each route of the server is in the catalogue
or is left out on purpose. ``tests/unit/test_action_catalogue.py`` compares the
server's own list with the catalogue and the two lists here, and fails for a
route that is in none of them, in two of them, or no longer there.

For a new route: describe it in ``catalogue.py``, or add it to
:data:`LEFT_OUT` under a reason. Do not add it to :data:`NOT_YET`.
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

#: Routes waiting for step 9 of the plan. Each becomes an action, or moves to
#: ``LEFT_OUT`` with a reason. This list only gets shorter.
NOT_YET: tuple[str, ...] = (
    # Reports
    "GET /api/sites",
    "GET /api/scans/{scan_id:int}/issue-counts",
    "GET /api/scans/{scan_id:int}/settings",
    "POST /api/scans/{scan_id:int}/continue",
    "GET /api/scans/{scan_id:int}/comparison",
    "GET /api/scans/{scan_id:int}/history",
    "GET /api/scans/{scan_id:int}/diff",
    "GET /api/scans/{scan_id:int}/exports",
    "GET /api/scans/{scan_id:int}/export/{fmt}",
    # Manual checks and the expert review
    "GET /api/scans/{scan_id:int}/evaluation",
    "PUT /api/scans/{scan_id:int}/evaluation",
    "GET /api/scans/{scan_id:int}/manual-checks",
    "PATCH /api/scans/{scan_id:int}/manual-checks/{criterion_sc}",
    "POST /api/scans/{scan_id:int}/manual-checks/{criterion_sc}/evidence",
    # Pages
    "GET /api/scans/{scan_id:int}/pages",
    "GET /api/scans/{scan_id:int}/pages/export.csv",
    "GET /api/scans/{scan_id:int}/pages/{page_id:int}",
    "GET /api/scans/{scan_id:int}/pages/{page_id:int}/inspect",
    "PUT /api/scans/{scan_id:int}/pages/{page_id:int}/review",
    # Documents
    "GET /api/scans/{scan_id:int}/documents",
    "GET /api/scans/{scan_id:int}/documents/{file_id:int}",
    "GET /api/scans/{scan_id:int}/documents/{file_id:int}/thumbnail",
    "GET /api/scans/{scan_id:int}/documents/{file_id:int}/hidden-links",
    "GET /api/scans/{scan_id:int}/documents/{file_id:int}/pages/{page_id:int}",
    "GET /api/scans/{scan_id:int}/documents/{file_id:int}/pages/{page_id:int}/states",
    # Occurrences
    "GET /api/scans/{scan_id:int}/a11y",
    "GET /api/scans/{scan_id:int}/a11y/by-rule",
    "POST /api/a11y-findings/bulk-status",
    # Images
    "GET /api/scans/{scan_id:int}/findings",
    "GET /api/scans/{scan_id:int}/findings/grouped",
    "GET /api/findings/{finding_id:int}",
    "POST /api/findings/bulk-status",
    "GET /api/scans/{scan_id:int}/images",
    "GET /api/scans/{scan_id:int}/images/export.zip",
    "GET /api/scans/{scan_id:int}/images/{image_id:int}",
    "POST /api/scans/{scan_id:int}/images/{image_id:int}/alt-check",
    "GET /blobs/{content_hash}",
    # AI suggestions
    "GET /api/suggestions/status",
    "POST /api/scans/{scan_id:int}/suggestions",
    "GET /api/scans/{scan_id:int}/suggestions/{suggestion_id:int}",
    "POST /api/scans/{scan_id:int}/suggestions/{suggestion_id:int}/cancel",
    "POST /api/scans/{scan_id:int}/suggestions/{suggestion_id:int}/feedback",
    "GET /api/scans/{scan_id:int}/occurrences/{occurrence_kind}/{occurrence_id:int}/suggestion",
    # New scan
    "GET /api/scope-preview",
    "GET /api/capabilities/alfa",
    "GET /api/capabilities/local-analysis",
    "GET /api/capabilities/protected-scans",
    # Sign-in scans and the Google sign-in: started here, finished by a person
    # in a window
    "POST /api/local-login-scans",
    "GET /api/local-login-scans/{scan_id:int}",
    "GET /api/local-sign-ins/current",
    "GET /api/local-sign-ins/{sign_in_id}",
    "POST /api/local-sign-ins/{sign_in_id}/start",
    "POST /api/local-sign-ins/{sign_in_id}/reopen",
    "POST /api/local-sign-ins/{sign_in_id}/cancel",
    "POST /api/local-sign-ins/{sign_in_id}/google",
    "POST /api/local-sign-ins/{sign_in_id}/google/reopen",
    "GET /api/google-sign-ins/current",
    "GET /api/google-sign-ins/{sign_in_id}",
    "POST /api/google-sign-ins/{sign_in_id}/start",
    "POST /api/google-sign-ins/{sign_in_id}/reopen",
    "POST /api/google-sign-ins/{sign_in_id}/cancel",
    # What Axcess checks, and the product roadmap
    "GET /api/coverage/checks",
    "GET /api/coverage/found",
    "GET /api/tracking",
    # Settings > AI features (the desktop app only)
    "GET /api/ai/runtime",
    "POST /api/ai/runtime/start",
    "GET /api/ai/plan",
    "GET /api/ai/preferences",
    "PUT /api/ai/preferences",
    "GET /api/ai/install",
    "POST /api/ai/install",
    "DELETE /api/ai/install",
    "DELETE /api/ai",
    "PUT /api/ai/my-models",
    "POST /api/ai/my-models/use",
)
