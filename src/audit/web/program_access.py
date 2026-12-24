"""May programs use the reports that were made with a sign-in?

Such a report can hold pages that only the person may see, and an AI agent may
send what it reads to the company that runs it. So the ``axcess`` command, the
MCP server and any other program get these reports only after the person turns
that on in the app (Settings). Off by default. Decided by the developer,
2026-12-04 and 2026-12-07 (``docs/internal/command-line-and-agents-plan.md``,
step 8).

**Who is a program.** A request that proves itself with the key in a header
(``audit.web.access``), or that says it is one (``X-Axcess-Client``). The app
window and a browser have the key in a cookie. So a program that leaves the
mark out is still a program.

**What it sees while this is off.** Nothing of a report made with a sign-in. A
request that names one is refused. For every other read, the connection has a
view in place of the ``scans`` table that leaves these reports out
(:func:`hide_sign_in_reports`): the list of reports, a site's history and the
comparisons all start from that table, and so will the next route someone
writes. The view is for reads only, because SQLite cannot change a view.

**What this cannot stop.** A program of the same person can read the database
file itself, or open a one-time link and use the cookie, as a browser does. This
keeps a report from reaching an agent by accident. It is not a wall against a
program that wants to get around it.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Sequence
from contextvars import ContextVar
from typing import Literal

import structlog
from pydantic import BaseModel, ConfigDict

from audit.config import Settings

log = structlog.get_logger(__name__)

ACCESS_FILE = "program-access.json"
REFUSED_MESSAGE = (
    "This report was made with a sign-in. The axcess command and AI agents can use such "
    "reports only after a person allows it in the app: Settings, Command and AI agents."
)
ONLY_IN_APP_MESSAGE = "Only a person can change this, in the app: Settings, Command and AI agents."

#: True while a request from a program that may not see sign-in reports reads.
sign_in_reports_hidden: ContextVar[bool] = ContextVar("sign_in_reports_hidden", default=False)

#: True for a report made with a sign-in, whichever kind: a sign-in scan (its
#: pages came through the signed-in browser, or it cannot be resumed), a scan
#: signed in to Google, and a scan whose start address had a user name and
#: password (``audit.crawler.orchestrator.config_json_for_scan``). Settings that
#: cannot be read count as one: what is not known is not shown. CASE, because
#: ``json_extract`` raises on a malformed value.
_MADE_WITH_SIGN_IN = """
    CASE
      WHEN config_json IS NULL OR config_json = '' THEN 0
      WHEN NOT json_valid(config_json) THEN 1
      ELSE COALESCE(json_extract(config_json, '$.resumable'), 1) = 0
        OR COALESCE(json_extract(config_json, '$.browser_only'), 0) = 1
        OR COALESCE(json_extract(config_json, '$.google_sign_in'), 0) = 1
        OR COALESCE(json_extract(config_json, '$.start_address_sign_in'), 0) = 1
    END
"""


class ProgramAccess(BaseModel):
    """``GET`` and ``PUT /api/program-access``, and the saved file."""

    model_config = ConfigDict(extra="forbid", strict=True)

    sign_in_reports: bool = False


def load(settings: Settings) -> ProgramAccess:
    """The person's choice. A file that cannot be read is a no."""
    path = settings.data_dir / ACCESS_FILE
    try:
        return ProgramAccess.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ProgramAccess()
    except (OSError, ValueError):
        log.exception("program_access.unreadable")
        return ProgramAccess()


def save(settings: Settings, access: ProgramAccess) -> None:
    path = settings.data_dir / ACCESS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    draft.write_text(access.model_dump_json(indent=2), encoding="utf-8")
    draft.replace(path)


def hide_sign_in_reports(conn: sqlite3.Connection) -> None:
    """Leave these reports out of everything ``conn`` reads from ``scans``."""
    conn.execute(
        "CREATE TEMP VIEW scans AS SELECT * FROM main.scans "  # noqa: S608, a constant
        f"WHERE NOT ({_MADE_WITH_SIGN_IN})"
    )


def made_with_sign_in(conn: sqlite3.Connection, scan_id: int) -> bool:
    row = conn.execute(
        f"SELECT {_MADE_WITH_SIGN_IN} FROM main.scans WHERE id = ?",  # noqa: S608, a constant
        (scan_id,),
    ).fetchone()
    return row is not None and bool(row[0])


def count_sign_in_reports(conn: sqlite3.Connection) -> int:
    return int(
        conn.execute(
            f"SELECT COUNT(*) FROM main.scans WHERE {_MADE_WITH_SIGN_IN}"  # noqa: S608, a constant
        ).fetchone()[0]
    )


def any_made_with_sign_in(
    conn: sqlite3.Connection,
    finding_ids: Sequence[int],
    *,
    table: Literal["findings", "page_a11y_findings"],
) -> bool:
    """Whether one of these occurrences is in a report made with a sign-in."""
    return (
        conn.execute(
            f"SELECT 1 FROM main.scans WHERE ({_MADE_WITH_SIGN_IN}) AND id IN "  # noqa: S608
            f"(SELECT scan_id FROM {table} WHERE id IN (SELECT value FROM json_each(?))) LIMIT 1",
            (json.dumps(list(finding_ids)),),
        ).fetchone()
        is not None
    )


def picture_is_shown(conn: sqlite3.Connection, content_hash: str) -> bool:
    """Whether a report that ``conn`` sees has this picture.

    Pictures are kept once and shared between reports, so one that a public
    report has too is not a secret of the sign-in report.
    """
    return (
        conn.execute(
            """
            SELECT 1 FROM images i
              JOIN page_images pi ON pi.image_id = i.id
              JOIN pages p ON p.id = pi.page_id
              JOIN scans ON scans.id = p.scan_id
             WHERE i.content_hash = ?
            UNION ALL
            SELECT 1 FROM page_a11y_findings f
              JOIN scans ON scans.id = f.scan_id
             WHERE f.screenshot_hash = ? OR f.before_screenshot_hash = ?
             LIMIT 1
            """,
            (content_hash, content_hash, content_hash),
        ).fetchone()
        is not None
    )
