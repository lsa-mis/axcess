"""Typed upsert helpers for the core entity tables.

Every write here is idempotent against the natural key of the row so the
orchestrator can re-process a page on resume without producing duplicates.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from typing import Literal

from audit.analyzer.interaction.base import StateCapture
from audit.crawler.frame_snapshot import SavedFrame
from audit.crawler.search import SearchOutcome
from audit.crawler.style_snapshot import SheetRef, StoredStyles
from audit.db.schema import has_column, write_batch
from audit.protected.redaction import redact_note


def record_search_run(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    page_id: int,
    outcome: SearchOutcome,
) -> None:
    if (
        conn.execute(
            "SELECT 1 FROM pages WHERE id = ? AND scan_id = ?", (page_id, scan_id)
        ).fetchone()
        is None
    ):
        raise ValueError("Search page does not belong to scan")
    with write_batch(conn, immediate=True):
        conn.execute(
            "INSERT INTO scan_search_runs (scan_id, page_id, status, states, discovered, detail) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(scan_id, page_id) DO UPDATE SET "
            "status=excluded.status, states=excluded.states, "
            "discovered=excluded.discovered, detail=excluded.detail",
            (scan_id, page_id, outcome.status, outcome.states, outcome.discovered, outcome.detail),
        )


def replace_page_dom_states(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    page_id: int,
    states: Sequence[StateCapture] = (),
) -> int:
    """Make ``states`` the complete set of captured DOM states for a page.

    Replace, not merge, and the distinction is the point. ``upsert_page``
    overwrites ``rendered_html`` when a page is fetched again, so states
    captured during an earlier pass describe markup the report no longer holds:
    left in place they would show a reviewer a dialog from a document that has
    since been replaced. Passing an empty sequence is meaningful — it says this
    pass captured nothing, and clears whatever the last one left.

    Returns the number of rows written. The scan-belongs check mirrors
    ``record_interaction_run``: states written against a page from another scan
    would leak one report's markup into another.
    """
    if (
        conn.execute(
            "SELECT 1 FROM pages WHERE id = ? AND scan_id = ?", (page_id, scan_id)
        ).fetchone()
        is None
    ):
        raise ValueError("DOM state page does not belong to scan")
    with write_batch(conn, immediate=True):
        conn.execute("DELETE FROM page_dom_states WHERE page_id = ?", (page_id,))
        for state in states:
            if not state.state_key or not state.html:
                continue
            conn.execute(
                "INSERT INTO page_dom_states (page_id, scan_id, state_key, "
                "revealed_by, path_labels, encoding, dom) "
                "VALUES (?, ?, ?, ?, ?, 'gzip', ?)",
                (
                    page_id,
                    scan_id,
                    state.state_key,
                    state.revealed_by[:300],
                    json.dumps(
                        [label[:300] for label in state.path_labels],
                        separators=(",", ":"),
                    ),
                    state.html,
                ),
            )
    return sum(1 for state in states if state.state_key and state.html)


def _styles_page_check(conn: sqlite3.Connection, scan_id: int, page_id: int) -> None:
    if (
        conn.execute(
            "SELECT 1 FROM pages WHERE id = ? AND scan_id = ?", (page_id, scan_id)
        ).fetchone()
        is None
    ):
        raise ValueError("Saved copy styles page does not belong to scan")


def _insert_styles(
    conn: sqlite3.Connection, scan_id: int, page_id: int, state_key: str, styles: StoredStyles
) -> None:
    conn.execute(
        "INSERT INTO saved_copy_styles (scan_id, page_id, state_key, sheets_json, "
        "complete, fingerprint_json) VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(page_id, state_key) DO UPDATE SET scan_id = excluded.scan_id, "
        "sheets_json = excluded.sheets_json, complete = excluded.complete, "
        "fingerprint_json = excluded.fingerprint_json, captured_at = CURRENT_TIMESTAMP",
        (
            scan_id,
            page_id,
            state_key,
            json.dumps(
                [
                    {"sha256": s.sha256, "media": s.media, "source_url": s.source_url}
                    for s in styles.sheets
                ],
                separators=(",", ":"),
            ),
            1 if styles.complete else 0,
            json.dumps(styles.fingerprint, separators=(",", ":")),
        ),
    )


def set_page_styles(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    page_id: int,
    styles: StoredStyles | None,
) -> None:
    """Make ``styles`` the saved CSS of the page as it loaded (``state_key ''``).

    ``None`` deletes the row: ``upsert_page`` has just replaced the saved copy,
    so CSS kept from an earlier fetch would describe a document the report no
    longer holds. The scan-belongs check mirrors ``replace_page_dom_states``.
    """
    _styles_page_check(conn, scan_id, page_id)
    with write_batch(conn, immediate=True):
        if styles is None:
            conn.execute(
                "DELETE FROM saved_copy_styles WHERE page_id = ? AND state_key = ''",
                (page_id,),
            )
        else:
            _insert_styles(conn, scan_id, page_id, "", styles)


def replace_state_styles(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    page_id: int,
    styles: dict[str, StoredStyles],
) -> int:
    """Make ``styles`` the complete set of saved CSS for a page's states.

    Replace, not merge, for the reason ``replace_page_dom_states`` gives. The
    page's own row (``state_key ''``) is left alone. Returns rows written.
    """
    _styles_page_check(conn, scan_id, page_id)
    written = 0
    with write_batch(conn, immediate=True):
        conn.execute(
            "DELETE FROM saved_copy_styles WHERE page_id = ? AND state_key != ''",
            (page_id,),
        )
        for state_key, entry in styles.items():
            if not state_key:
                continue
            _insert_styles(conn, scan_id, page_id, state_key, entry)
            written += 1
    return written


def saved_copy_styles(
    conn: sqlite3.Connection, *, scan_id: int, page_id: int
) -> dict[str, StoredStyles]:
    """Every saved copy's CSS for one page of one scan, keyed by state key.

    Both ids are required and must match the same row, so one report can
    never read another's styles. Malformed JSON reads as no sheets.
    """
    rows = conn.execute(
        "SELECT s.state_key, s.sheets_json, s.complete, s.fingerprint_json "
        "FROM saved_copy_styles s JOIN pages p ON p.id = s.page_id "
        "WHERE s.page_id = ? AND s.scan_id = ? AND p.scan_id = ?",
        (page_id, scan_id, scan_id),
    ).fetchall()
    out: dict[str, StoredStyles] = {}
    for row in rows:
        try:
            sheets_raw = json.loads(row["sheets_json"] or "[]")
        except (ValueError, TypeError):
            sheets_raw = []
        try:
            fingerprint = json.loads(row["fingerprint_json"] or "{}")
        except (ValueError, TypeError):
            fingerprint = {}
        sheets = tuple(
            SheetRef(
                sha256=str(item.get("sha256") or ""),
                media=str(item.get("media") or ""),
                source_url=item.get("source_url") or None,
            )
            for item in (sheets_raw if isinstance(sheets_raw, list) else [])
            if isinstance(item, dict) and item.get("sha256")
        )
        out[row["state_key"]] = StoredStyles(
            sheets=sheets,
            complete=bool(row["complete"]),
            fingerprint=fingerprint if isinstance(fingerprint, dict) else {},
        )
    return out


def replace_page_frames(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    page_id: int,
    frames: Sequence[SavedFrame],
) -> int:
    """Make ``frames`` the saved frames of the page as it loaded.

    Replace, not merge: ``upsert_page`` has just replaced the saved copy, and
    frames kept from an earlier fetch would sit in a document the report no
    longer holds. An empty sequence deletes them. Returns rows written.
    """
    if (
        conn.execute(
            "SELECT 1 FROM pages WHERE id = ? AND scan_id = ?", (page_id, scan_id)
        ).fetchone()
        is None
    ):
        raise ValueError("Saved frames page does not belong to scan")
    with write_batch(conn, immediate=True):
        conn.execute("DELETE FROM page_frames WHERE page_id = ?", (page_id,))
        conn.executemany(
            "INSERT INTO page_frames (scan_id, page_id, frame_id, parent_id, frame_index, "
            "url, html) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(scan_id, page_id, f.frame_id, f.parent_id, f.index, f.url, f.html) for f in frames],
        )
    return len(frames)


def page_frames(conn: sqlite3.Connection, *, scan_id: int, page_id: int) -> list[SavedFrame]:
    """The saved frames of one page of one scan, in the order they were read.

    Both ids are required and must match the same row, so one report can never
    read another's frames.
    """
    rows = conn.execute(
        "SELECT f.frame_id, f.parent_id, f.frame_index, f.url, f.html "
        "FROM page_frames f JOIN pages p ON p.id = f.page_id "
        "WHERE f.page_id = ? AND f.scan_id = ? AND p.scan_id = ? ORDER BY f.frame_id",
        (page_id, scan_id, scan_id),
    ).fetchall()
    return [
        SavedFrame(
            frame_id=int(row["frame_id"]),
            parent_id=int(row["parent_id"]),
            index=int(row["frame_index"]),
            url=str(row["url"] or ""),
            html=bytes(row["html"]),
        )
        for row in rows
    ]


def record_interaction_run(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    page_id: int,
    controls_found: int,
    clicks_attempted: int,
    clicks_succeeded: int,
    controls_operated: int,
    states: int,
    blocked_controls: int,
    limits: Sequence[str] = (),
    dialogs_opened: int = 0,
    dialogs_stuck: int = 0,
    detail: str = "",
) -> None:
    """Record what one page's control sweep actually reached.

    Written per page rather than accumulated on the scan row so a report can
    say which pages were explored to exhaustion and which hit a bound. The
    scan-belongs check mirrors ``record_search_run``: an interaction ledger
    for a page from another scan would silently mix two reports' coverage.
    """
    if (
        conn.execute(
            "SELECT 1 FROM pages WHERE id = ? AND scan_id = ?", (page_id, scan_id)
        ).fetchone()
        is None
    ):
        raise ValueError("Interaction page does not belong to scan")
    with write_batch(conn, immediate=True):
        conn.execute(
            "INSERT INTO scan_interaction_runs (scan_id, page_id, controls_found, "
            "clicks_attempted, clicks_succeeded, controls_operated, states, "
            "blocked_controls, dialogs_opened, dialogs_stuck, limits, detail) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(scan_id, page_id) DO UPDATE SET "
            "controls_found=excluded.controls_found, "
            "clicks_attempted=excluded.clicks_attempted, "
            "clicks_succeeded=excluded.clicks_succeeded, "
            "controls_operated=excluded.controls_operated, states=excluded.states, "
            "blocked_controls=excluded.blocked_controls, "
            "dialogs_opened=excluded.dialogs_opened, "
            "dialogs_stuck=excluded.dialogs_stuck, "
            "limits=excluded.limits, detail=excluded.detail",
            (
                scan_id,
                page_id,
                controls_found,
                clicks_attempted,
                clicks_succeeded,
                controls_operated,
                states,
                blocked_controls,
                dialogs_opened,
                dialogs_stuck,
                ",".join(sorted({item for item in limits if item}))[:200],
                detail[:200],
            ),
        )


def upsert_page(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    url_normalized: str,
    status_code: int | None,
    title: str | None,
    render_mode: str,
    html_hash: str | None,
    final_url: str | None = None,
    rendered_html: bytes | None = None,
    load_problem: str | None = None,
    bot_check: str | None = None,
) -> int:
    """Insert (or update) a page row. Returns its id.

    ``load_problem`` and ``bot_check`` say why the page was not scanned,
    when its status code cannot (``audit.crawler.load_problems``). A later
    try that loads the page clears them.

    ``final_url`` is where the request actually landed, and is set only when
    a redirect moved it: ``url_normalized`` alone cannot distinguish a page
    that was scanned from one that merely redirected somewhere else.

    ``rendered_html`` is the gzip-compressed rendered document captured during
    the crawl (NULL when unavailable or too large). The inspector loads it
    straight from storage instead of re-rendering the live page.

    What an earlier reading found on the page is dated before this one, even in the same
    second, until it is found again. ``audit.typed_text`` tells by these times which
    reading an element's code is from, and they are whole seconds (2026-12-24).
    """
    conn.execute(
        """
        UPDATE page_a11y_findings SET created_at = datetime('now', '-1 second')
         WHERE created_at >= CURRENT_TIMESTAMP
           AND page_id = (SELECT id FROM pages WHERE scan_id = ? AND url_normalized = ?)
        """,
        (scan_id, url_normalized),
    )
    cur = conn.execute(
        """
        INSERT INTO pages (
            scan_id, url_normalized, status_code, title, render_mode,
            html_hash, final_url, rendered_html, load_problem, bot_check
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(scan_id, url_normalized) DO UPDATE SET
            status_code = excluded.status_code,
            title = excluded.title,
            render_mode = excluded.render_mode,
            html_hash = excluded.html_hash,
            final_url = excluded.final_url,
            rendered_html = excluded.rendered_html,
            load_problem = excluded.load_problem,
            bot_check = excluded.bot_check,
            fetched_at = CURRENT_TIMESTAMP
        RETURNING id
        """,
        (
            scan_id,
            url_normalized,
            status_code,
            title,
            render_mode,
            html_hash,
            final_url,
            rendered_html,
            load_problem,
            bot_check,
        ),
    )
    row = cur.fetchone()
    return int(row["id"])


def upsert_image(
    conn: sqlite3.Connection,
    *,
    content_hash: str,
    src_url: str,
    mime: str | None,
    bytes_len: int | None,
    width: int | None,
    height: int | None,
    blob_path: str | None,
    has_svg_text: bool,
    scan_id: int,
) -> int:
    """Insert (or update) an image row keyed on content_hash. Returns its id.

    On conflict, non-NULL incoming values win for the blob location and
    dimensions so we can later fill gaps from better data (e.g. if the same
    hash was first recorded from an SVG text find with no blob, and then
    re-downloaded as a file).
    """
    conn.execute(
        """
        INSERT INTO images (
            content_hash, src_url_canonical, mime, bytes, width, height,
            blob_path, has_svg_text, first_seen_scan_id
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(content_hash) DO UPDATE SET
            blob_path = COALESCE(excluded.blob_path, images.blob_path),
            mime = COALESCE(excluded.mime, images.mime),
            bytes = COALESCE(excluded.bytes, images.bytes),
            width = COALESCE(excluded.width, images.width),
            height = COALESCE(excluded.height, images.height),
            has_svg_text = MAX(images.has_svg_text, excluded.has_svg_text)
        """,
        (
            content_hash,
            src_url,
            mime,
            bytes_len,
            width,
            height,
            blob_path,
            1 if has_svg_text else 0,
            scan_id,
        ),
    )
    row = conn.execute("SELECT id FROM images WHERE content_hash = ?", (content_hash,)).fetchone()
    return int(row["id"])


def upsert_analysis(
    conn: sqlite3.Connection,
    *,
    image_id: int,
    ocr_text: str | None = None,
    ocr_confidence: float | None = None,
    vlm_classification: str | None = None,
    vlm_rationale: str | None = None,
    has_text: bool = False,
    model_versions: dict[str, str],
) -> int:
    """Record an analysis for ``image_id``, keyed on ``(image_id, model_versions_json)``.

    The model-versions JSON is canonical (sorted keys, no whitespace) so re-runs
    with the same engine version dedupe onto the same row. Fields are merged on
    conflict with ``COALESCE`` so an OCR-only row can later be upgraded in place
    with a VLM classification.
    """
    model_json = json.dumps(model_versions, sort_keys=True, separators=(",", ":"))
    conn.execute(
        """
        INSERT INTO analyses (
            image_id, ocr_text, ocr_confidence,
            vlm_classification, vlm_rationale,
            has_text, model_versions_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(image_id, model_versions_json) DO UPDATE SET
            ocr_text = COALESCE(excluded.ocr_text, analyses.ocr_text),
            ocr_confidence = COALESCE(excluded.ocr_confidence, analyses.ocr_confidence),
            vlm_classification = COALESCE(excluded.vlm_classification, analyses.vlm_classification),
            vlm_rationale = COALESCE(excluded.vlm_rationale, analyses.vlm_rationale),
            has_text = MAX(excluded.has_text, analyses.has_text),
            analyzed_at = CURRENT_TIMESTAMP
        """,
        (
            image_id,
            ocr_text,
            ocr_confidence,
            vlm_classification,
            vlm_rationale,
            1 if has_text else 0,
            model_json,
        ),
    )
    row = conn.execute(
        "SELECT id FROM analyses WHERE image_id = ? AND model_versions_json = ?",
        (image_id, model_json),
    ).fetchone()
    return int(row["id"])


def upsert_finding(
    conn: sqlite3.Connection,
    *,
    image_id: int,
    scan_id: int,
    severity: str,
    priority_score: float,
    remediation_hint: str | None,
    wcag_criterion: str = "1.4.5",
) -> int:
    """Idempotent upsert on ``(image_id, scan_id)``. Returns the finding id.

    Preserves human-set status/notes on repeat runs: only the system-owned
    fields (severity, priority_score, remediation_hint, wcag_criterion) are
    refreshed on conflict.
    """
    conn.execute(
        """
        INSERT INTO findings (
            image_id, scan_id, severity, wcag_criterion, priority_score, remediation_hint
        )
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(image_id, scan_id) DO UPDATE SET
            severity = excluded.severity,
            priority_score = excluded.priority_score,
            remediation_hint = excluded.remediation_hint,
            wcag_criterion = excluded.wcag_criterion,
            updated_at = CURRENT_TIMESTAMP
        """,
        (image_id, scan_id, severity, wcag_criterion, priority_score, remediation_hint),
    )
    row = conn.execute(
        "SELECT id FROM findings WHERE image_id = ? AND scan_id = ?",
        (image_id, scan_id),
    ).fetchone()
    return int(row["id"])


_VALID_STATUSES = frozenset(
    {
        "new",
        "reviewing",
        "in_progress",
        "remediated",
        "accepted_risk",
        "false_positive",
    }
)
_DECISIVE_STATUSES = frozenset({"in_progress", "remediated", "accepted_risk", "false_positive"})
_VALID_HISTORY_ACTORS = frozenset({"system", "user"})
MAX_STATUS_RATIONALE_LENGTH = 2000


def normalize_status_rationale(status: str, rationale: str | None) -> str | None:
    """Validate, bound, and redact a human status-decision rationale.

    A confirmed barrier or terminal disposition needs a defensible reason.
    Non-decisive workflow transitions remain backward-compatible and may omit
    it. Common bearer,
    cookie, token, and identifier shapes are redacted before persistence; API
    responses never return the stored note.
    """

    if status not in _VALID_STATUSES:
        raise ValueError(f"Unknown status: {status!r}")
    if rationale is not None and not isinstance(rationale, str):
        raise ValueError("rationale must be text")
    normalized = rationale.strip() if rationale is not None else ""
    if len(normalized) > MAX_STATUS_RATIONALE_LENGTH:
        raise ValueError(f"rationale must be at most {MAX_STATUS_RATIONALE_LENGTH} characters")
    safe = redact_note(normalized) if normalized else ""
    if len(safe) > MAX_STATUS_RATIONALE_LENGTH:
        safe = safe[:MAX_STATUS_RATIONALE_LENGTH].rstrip()
    if status in _DECISIVE_STATUSES and not safe:
        raise ValueError(
            "Give a reason. The statuses In progress, Fixed, Accepted risk and "
            "Not a problem need one."
        )
    return safe or None


def _validate_history_actor(actor: str) -> None:
    if actor not in _VALID_HISTORY_ACTORS:
        raise ValueError("Unknown history actor")


def bulk_set_findings_status(
    conn: sqlite3.Connection,
    *,
    finding_ids: list[int],
    status: str,
    actor: str = "user",
    rationale: str | None = None,
) -> int:
    """Update many ``findings`` rows to the same status in one transaction.

    Returns the number of rows actually changed. The same status enum
    validation as the single-finding endpoint is applied here so a typo
    can't write garbage into the DB.

    Each affected row also gets a ``finding_history`` row written with
    ``change_type='status_change'`` and the recorded actor, that's the
    durable audit trail. We capture the *previous* status per row so a
    later diff or rollback can reason about transitions correctly even
    when many rows had different starting states.
    """
    return _bulk_set_status(
        conn, "findings", "finding_history", finding_ids, status, actor, rationale
    )


def bulk_set_a11y_findings_status(
    conn: sqlite3.Connection,
    *,
    finding_ids: list[int],
    status: str,
    actor: str = "user",
    rationale: str | None = None,
) -> int:
    """Update many ``page_a11y_findings`` rows to the same status.

    Mirrors :func:`bulk_set_findings_status` for every page-scoped detection
    pipeline and writes one ``a11y_finding_history`` row per changed finding.
    The status enum is validated; empty input is a no-op.
    """
    return _bulk_set_status(
        conn, "page_a11y_findings", "a11y_finding_history", finding_ids, status, actor, rationale
    )


def _bulk_set_status(
    conn: sqlite3.Connection,
    table: Literal["findings", "page_a11y_findings"],
    history: Literal["finding_history", "a11y_finding_history"],
    finding_ids: list[int],
    status: str,
    actor: str,
    rationale: str | None,
) -> int:
    note = normalize_status_rationale(status, rationale)
    _validate_history_actor(actor)
    if not finding_ids:
        return 0
    # One JSON list, not a "?" for each: SQLite takes at most 32,766 of those,
    # and one rule of a large report can have more occurrences than that.
    ids = json.dumps(finding_ids)
    to_change = "id IN (SELECT value FROM json_each(?)) AND status <> ?"
    with write_batch(conn, immediate=True):
        # The history first: it reads the status that the UPDATE replaces.
        conn.execute(
            f"""
            INSERT INTO {history}
                (finding_id, scan_id, change_type, from_status, to_status, actor, note)
            SELECT id, scan_id, 'status_change', status, ?, ?, ? FROM {table} WHERE {to_change}
            """,  # noqa: S608, fixed table names
            (status, actor, note, ids, status),
        )
        return conn.execute(
            f"""
            UPDATE {table} SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE {to_change}
            """,  # noqa: S608, fixed table names
            (status, ids, status),
        ).rowcount


def upsert_axe_violation(
    conn: sqlite3.Connection,
    *,
    page_id: int,
    scan_id: int,
    rule_id: str,
    wcag_sc: str | None,
    wcag_scs: str | None,
    wcag_level: str | None,
    impact: str | None,
    help: str,
    help_url: str,
    target_selector: str,
    failure_summary: str,
    html_snippet: str,
    target_hash: str,
    screenshot_hash: str | None = None,
    revealed_by: str | None = None,
    revealed_state_key: str | None = None,
    engine_outcome: str = "failed",
) -> int:
    """Idempotent upsert on ``(page_id, rule_id, target_hash)``.

    ``engine_outcome`` is ``cant_tell`` for axe's "needs review" results. It
    is part of ``target_hash`` (``AxeViolation.target_hash``), so a conflict
    is always the same outcome and the update leaves it alone.

    Re-running a crawl against the same site updates rule metadata and
    snippet text (axe may have refined its wording between runs) but
    preserves the human-set ``status`` workflow column, so a triager
    who marked something ``accepted_risk`` doesn't get bumped back to
    ``new`` on the next scan.
    """
    conn.execute(
        """
        INSERT INTO page_a11y_findings (
            page_id, scan_id, rule_id, wcag_sc, wcag_scs, wcag_level,
            impact, help, help_url, target_selector, failure_summary,
            html_snippet, target_hash, screenshot_hash, revealed_by,
            revealed_state_key, engine_outcome
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(page_id, rule_id, target_hash) DO UPDATE SET
            scan_id = excluded.scan_id,
            wcag_sc = excluded.wcag_sc,
            wcag_scs = excluded.wcag_scs,
            wcag_level = excluded.wcag_level,
            impact = excluded.impact,
            help = excluded.help,
            help_url = excluded.help_url,
            target_selector = excluded.target_selector,
            failure_summary = excluded.failure_summary,
            html_snippet = excluded.html_snippet,
            created_at = excluded.created_at,  -- of this code (upsert_page)
            screenshot_hash = excluded.screenshot_hash,
            -- revealed_by is deliberately NOT updated. The load-state
            -- pass runs first, so a finding visible without any
            -- interaction keeps its NULL and is never relabelled as
            -- click-only by a later state that merely still shows it.
            -- revealed_state_key follows it for the same reason: it points at
            -- the state this finding was *first* seen in, and a later state
            -- that merely still shows the same markup does not re-explain it.
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            page_id,
            scan_id,
            rule_id,
            wcag_sc,
            wcag_scs,
            wcag_level,
            impact,
            help,
            help_url,
            target_selector,
            failure_summary,
            html_snippet,
            target_hash,
            screenshot_hash,
            revealed_by,
            revealed_state_key,
            engine_outcome,
        ),
    )
    row = conn.execute(
        "SELECT id FROM page_a11y_findings WHERE page_id = ? AND rule_id = ? AND target_hash = ?",
        (page_id, rule_id, target_hash),
    ).fetchone()
    return int(row["id"])


def upsert_keyboard_finding(
    conn: sqlite3.Connection,
    *,
    page_id: int,
    scan_id: int,
    rule_id: str,
    wcag_sc: str | None,
    wcag_scs: str | None,
    wcag_level: str | None,
    impact: str | None,
    help: str,
    help_url: str,
    target_selector: str,
    failure_summary: str,
    html_snippet: str,
    target_hash: str,
    criterion_sc: str | None,
    pipeline: str = "keyboard",
    screenshot_hash: str | None = None,
    revealed_by: str | None = None,
    revealed_state_key: str | None = None,
    before_screenshot_hash: str | None = None,
) -> int:
    """Idempotent upsert for a keyboard-trap probe finding.

    Same shape as :func:`upsert_axe_violation`, the row format is
    identical, but the natural key carries the ``pipeline='keyboard'``
    discriminator so the UI's Issues view can tag the row's source.
    Mirrors :func:`upsert_semantic_finding`'s design pattern; we use a
    dedicated function (rather than overloading the axe helper) so
    callers don't have to remember to pass the pipeline kwarg, and so
    a future audit of "which call sites write keyboard findings" is
    a single grep instead of a "find all upsert_axe_violation
    callers and check their pipeline arg" exercise.

    ``revealed_by`` names the control that had to be pressed before the
    problem existed (the form error check's submit control), so the report
    says "After clicking" rather than "At page load". The probes that check
    the page as it loads leave it empty. ``revealed_state_key`` names the page
    state it was in when a click opened one, as in :func:`upsert_axe_violation`.

    ``before_screenshot_hash`` is the picture from before that press, beside
    ``screenshot_hash``, the picture after it (migration 0035). Only the
    form error check has a before state; the other probes leave it empty.
    """
    conn.execute(
        """
        INSERT INTO page_a11y_findings (
            page_id, scan_id, rule_id, wcag_sc, wcag_scs, wcag_level,
            impact, help, help_url, target_selector, failure_summary,
            html_snippet, target_hash, pipeline, criterion_sc, screenshot_hash,
            revealed_by, revealed_state_key, before_screenshot_hash
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(page_id, rule_id, target_hash) DO UPDATE SET
            scan_id = excluded.scan_id,
            wcag_sc = excluded.wcag_sc,
            wcag_scs = excluded.wcag_scs,
            wcag_level = excluded.wcag_level,
            impact = excluded.impact,
            help = excluded.help,
            help_url = excluded.help_url,
            target_selector = excluded.target_selector,
            failure_summary = excluded.failure_summary,
            html_snippet = excluded.html_snippet,
            created_at = excluded.created_at,  -- of this code (upsert_page)
            criterion_sc = excluded.criterion_sc,
            screenshot_hash = excluded.screenshot_hash,
            before_screenshot_hash = excluded.before_screenshot_hash,
            -- revealed_by is deliberately NOT updated, as in
            -- upsert_axe_violation: the first write wins. An occurrence first
            -- seen as the page loads keeps its NULL and is never relabelled as
            -- click-only by a later state that merely still shows it. (Until
            -- 2026-12-04 this was COALESCE, which filled the NULL.)
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            page_id,
            scan_id,
            rule_id,
            wcag_sc,
            wcag_scs,
            wcag_level,
            impact,
            help,
            help_url,
            target_selector,
            failure_summary,
            html_snippet,
            target_hash,
            pipeline,
            criterion_sc,
            screenshot_hash,
            revealed_by,
            revealed_state_key,
            before_screenshot_hash,
        ),
    )
    row = conn.execute(
        "SELECT id FROM page_a11y_findings WHERE page_id = ? AND rule_id = ? AND target_hash = ?",
        (page_id, rule_id, target_hash),
    ).fetchone()
    return int(row["id"])


def upsert_responsive_finding(
    conn: sqlite3.Connection,
    *,
    page_id: int,
    scan_id: int,
    rule_id: str,
    wcag_sc: str | None,
    wcag_scs: str | None,
    wcag_level: str | None,
    impact: str | None,
    help: str,
    help_url: str,
    target_selector: str,
    failure_summary: str,
    html_snippet: str,
    target_hash: str,
    criterion_sc: str,
    pipeline: str = "responsive",
    screenshot_hash: str | None = None,
) -> int:
    """Idempotent upsert for a responsive/zoom probe finding.

    The row format is identical to the keyboard probe's, both are
    dynamic Playwright probes writing into ``page_a11y_findings`` —
    so this delegates to :func:`upsert_keyboard_finding`, which is
    pipeline-parameterized. A dedicated entry point keeps the
    per-pipeline call-site audit a single grep (the documented
    convention for this module).
    """
    return upsert_keyboard_finding(
        conn,
        page_id=page_id,
        scan_id=scan_id,
        rule_id=rule_id,
        wcag_sc=wcag_sc,
        wcag_scs=wcag_scs,
        wcag_level=wcag_level,
        impact=impact,
        help=help,
        help_url=help_url,
        target_selector=target_selector,
        failure_summary=failure_summary,
        html_snippet=html_snippet,
        target_hash=target_hash,
        criterion_sc=criterion_sc,
        pipeline=pipeline,
        screenshot_hash=screenshot_hash,
    )


def upsert_focus_finding(
    conn: sqlite3.Connection,
    *,
    page_id: int,
    scan_id: int,
    rule_id: str,
    wcag_sc: str | None,
    wcag_scs: str | None,
    wcag_level: str | None,
    impact: str | None,
    help: str,
    help_url: str,
    target_selector: str,
    failure_summary: str,
    html_snippet: str,
    target_hash: str,
    criterion_sc: str,
    pipeline: str = "focus",
    screenshot_hash: str | None = None,
) -> int:
    """Idempotent upsert for a live-page focus probe finding (SC 2.4.11).

    Same row format as the keyboard/responsive probes, delegates to the
    pipeline-parameterized :func:`upsert_keyboard_finding`.
    """
    return upsert_keyboard_finding(
        conn,
        page_id=page_id,
        scan_id=scan_id,
        rule_id=rule_id,
        wcag_sc=wcag_sc,
        wcag_scs=wcag_scs,
        wcag_level=wcag_level,
        impact=impact,
        help=help,
        help_url=help_url,
        target_selector=target_selector,
        failure_summary=failure_summary,
        html_snippet=html_snippet,
        target_hash=target_hash,
        criterion_sc=criterion_sc,
        pipeline=pipeline,
        screenshot_hash=screenshot_hash,
    )


def upsert_visual_finding(
    conn: sqlite3.Connection,
    *,
    page_id: int,
    scan_id: int,
    rule_id: str,
    wcag_sc: str | None,
    wcag_scs: str | None,
    wcag_level: str | None,
    impact: str | None,
    help: str,
    help_url: str,
    target_selector: str,
    failure_summary: str,
    html_snippet: str,
    target_hash: str,
    criterion_sc: str,
    pipeline: str = "visual",
    screenshot_hash: str | None = None,
) -> int:
    """Idempotent upsert for a visual (VLM) probe finding (SC 1.3.2).

    Same row format as the other dynamic-probe pipelines, delegates to the
    pipeline-parameterized :func:`upsert_keyboard_finding`.
    """
    return upsert_keyboard_finding(
        conn,
        page_id=page_id,
        scan_id=scan_id,
        rule_id=rule_id,
        wcag_sc=wcag_sc,
        wcag_scs=wcag_scs,
        wcag_level=wcag_level,
        impact=impact,
        help=help,
        help_url=help_url,
        target_selector=target_selector,
        failure_summary=failure_summary,
        html_snippet=html_snippet,
        target_hash=target_hash,
        criterion_sc=criterion_sc,
        pipeline=pipeline,
        screenshot_hash=screenshot_hash,
    )


def upsert_markup_finding(
    conn: sqlite3.Connection,
    *,
    page_id: int,
    scan_id: int,
    rule_id: str,
    wcag_sc: str | None,
    wcag_scs: str | None,
    wcag_level: str | None,
    impact: str | None,
    help: str,
    help_url: str,
    target_selector: str,
    failure_summary: str,
    html_snippet: str,
    target_hash: str,
    criterion_sc: str | None,
    pipeline: str = "markup",
    screenshot_hash: str | None = None,
) -> int:
    """Idempotent upsert for a page code check finding (``pipeline='markup'``).

    Same row format as the other browser checks, delegates to the
    pipeline-parameterized :func:`upsert_keyboard_finding`. ``wcag_sc`` and
    ``criterion_sc`` are None for a best-practice rule.
    """
    return upsert_keyboard_finding(
        conn,
        page_id=page_id,
        scan_id=scan_id,
        rule_id=rule_id,
        wcag_sc=wcag_sc,
        wcag_scs=wcag_scs,
        wcag_level=wcag_level,
        impact=impact,
        help=help,
        help_url=help_url,
        target_selector=target_selector,
        failure_summary=failure_summary,
        html_snippet=html_snippet,
        target_hash=target_hash,
        criterion_sc=criterion_sc,
        pipeline=pipeline,
        screenshot_hash=screenshot_hash,
    )


def upsert_semantic_finding(
    conn: sqlite3.Connection,
    *,
    page_id: int,
    scan_id: int,
    criterion_sc: str,
    wcag_level: str | None,
    impact: str | None,
    help: str,
    target_selector: str,
    failure_summary: str,
    html_snippet: str,
    target_hash: str,
    wcag_scs: str | None = None,
    help_url: str | None = None,
) -> int:
    """Idempotent upsert for a per-criterion semantic finding.

    Writes to ``page_a11y_findings`` with ``pipeline='semantic'``.
    Mirrors :func:`upsert_axe_violation` deliberately, same table,
    same dedupe shape, same preservation-of-human-state-on-conflict
    semantics, but the natural key here is
    ``(page_id, criterion_sc, target_hash)`` instead of
    ``(page_id, rule_id, target_hash)`` because semantic analyzers
    don't have an axe-style ``rule_id``; they have a WCAG SC and a
    targeted element. We pack the criterion into the existing
    ``rule_id`` column too so the UI's "rule" filter still works
    without a special case.

    A re-run of the same analyzer against the same page upserts (the
    LLM may have refined its wording); the human-set ``status``
    workflow column is preserved.
    """
    rule_id = f"semantic:{criterion_sc}"
    conn.execute(
        """
        INSERT INTO page_a11y_findings (
            page_id, scan_id, rule_id, wcag_sc, wcag_scs, wcag_level,
            impact, help, help_url, target_selector, failure_summary,
            html_snippet, target_hash, pipeline, criterion_sc
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'semantic', ?)
        ON CONFLICT(page_id, rule_id, target_hash) DO UPDATE SET
            scan_id = excluded.scan_id,
            wcag_sc = excluded.wcag_sc,
            wcag_scs = excluded.wcag_scs,
            wcag_level = excluded.wcag_level,
            impact = excluded.impact,
            help = excluded.help,
            help_url = excluded.help_url,
            target_selector = excluded.target_selector,
            failure_summary = excluded.failure_summary,
            html_snippet = excluded.html_snippet,
            created_at = excluded.created_at,  -- of this code (upsert_page)
            criterion_sc = excluded.criterion_sc,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            page_id,
            scan_id,
            rule_id,
            criterion_sc,
            wcag_scs,
            wcag_level,
            impact,
            help,
            help_url,
            target_selector,
            failure_summary,
            html_snippet,
            target_hash,
            criterion_sc,
        ),
    )
    row = conn.execute(
        "SELECT id FROM page_a11y_findings WHERE page_id = ? AND rule_id = ? AND target_hash = ?",
        (page_id, rule_id, target_hash),
    ).fetchone()
    return int(row["id"])


def increment_scan_interaction_counters(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    pages_delta: int = 0,
    states_delta: int = 0,
) -> None:
    """Bump the denormalized interaction counters on the ``scans`` row.

    Mirrors :func:`increment_scan_axe_counters` so the scan list can report
    how many DOM states a scan reached without joining every finding.
    """
    if pages_delta == 0 and states_delta == 0:
        return
    conn.execute(
        """
        UPDATE scans
           SET interaction_pages_probed = interaction_pages_probed + ?,
               interaction_states_total = interaction_states_total + ?
         WHERE id = ?
        """,
        (pages_delta, states_delta, scan_id),
    )


def increment_scan_axe_counters(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    pages_delta: int = 0,
    violations_delta: int = 0,
) -> None:
    """Bump the denormalized axe counters on the ``scans`` row.

    Used to keep ``scans.axe_pages_scanned`` and
    ``scans.axe_violations_total`` correct without a join when the
    scan-list view renders.
    """
    if pages_delta == 0 and violations_delta == 0:
        return
    conn.execute(
        """
        UPDATE scans
           SET axe_pages_scanned = axe_pages_scanned + ?,
               axe_violations_total = axe_violations_total + ?
         WHERE id = ?
        """,
        (pages_delta, violations_delta, scan_id),
    )


def increment_scan_alfa_counters(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    pages_delta: int = 0,
    failed_delta: int = 0,
    cant_tell_delta: int = 0,
) -> None:
    """Bump the independent Siteimprove Alfa coverage counters.

    ``cantTell`` is not a failure in ACT. It gets a separate counter so
    reports and exports can distinguish a deterministic finding from a lead
    that needs an expert answer.
    """
    if pages_delta == 0 and failed_delta == 0 and cant_tell_delta == 0:
        return
    conn.execute(
        """
        UPDATE scans
           SET alfa_pages_scanned = alfa_pages_scanned + ?,
               alfa_failed_total = alfa_failed_total + ?,
               alfa_cant_tell_total = alfa_cant_tell_total + ?
         WHERE id = ?
        """,
        (pages_delta, failed_delta, cant_tell_delta, scan_id),
    )


def increment_scan_method_coverage(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    method: Literal[
        "semantic", "keyboard", "responsive", "markup", "focus", "motion", "reading_order"
    ],
    pages_delta: int = 1,
) -> None:
    """Record pages actually evaluated by a non-engine scan method.

    ``method`` is a closed literal mapped to a trusted column name; callers
    cannot supply SQL.  Counting completed evaluations separately from
    findings lets reports distinguish "checked and found no issue" from
    "selected but never ran".
    """

    if pages_delta == 0:
        return
    columns = {
        "semantic": "semantic_pages_analyzed",
        "keyboard": "keyboard_pages_probed",
        "responsive": "responsive_pages_probed",
        # Migration 0038: pages the page code check ran on.
        "markup": "markup_pages_checked",
        # Migration 0058: pages each of these gave an answer on. The last two
        # are the two parts of the Motion and reading-order check.
        "focus": "focus_pages_checked",
        "motion": "motion_pages_checked",
        "reading_order": "reading_order_pages_checked",
    }
    column = columns[method]
    conn.execute(
        f"UPDATE scans SET {column} = {column} + ? WHERE id = ?",  # noqa: S608
        (pages_delta, scan_id),
    )


def record_form_check(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    pressed: int,
    skipped: int,
    not_checked: int,
) -> None:
    """Count one page the form error check ran on, and what it did there.

    ``pressed`` counts the forms whose submit control was pressed,
    ``not_checked`` the pressed ones with no verdict, ``skipped`` the ones
    never pressed (migration 0036). Called once per page the check ran on,
    including a page with no forms, so the report can say how many pages
    were checked.
    """
    conn.execute(
        """
        UPDATE scans
           SET forms_pages_checked = forms_pages_checked + 1,
               forms_pressed = forms_pressed + ?,
               forms_skipped = forms_skipped + ?,
               forms_not_checked = forms_not_checked + ?
         WHERE id = ?
        """,
        (pressed, skipped, not_checked, scan_id),
    )


def upsert_alfa_finding(
    conn: sqlite3.Connection,
    *,
    page_id: int,
    scan_id: int,
    rule_id: str,
    wcag_sc: str | None,
    wcag_scs: str | None,
    wcag_level: str | None,
    help: str,
    help_url: str,
    target_selector: str,
    failure_summary: str,
    html_snippet: str,
    target_hash: str,
    engine_outcome: str,
    engine_evidence_json: str,
    revealed_by: str | None = None,
    revealed_state_key: str | None = None,
    screenshot_hash: str | None = None,
) -> int:
    """Idempotently persist a Siteimprove Alfa actionable ACT outcome.

    Alfa's rule identifiers are engine-qualified by ``pipeline='alfa'`` and
    its outcome is retained verbatim enough to separate ``failed`` from
    ``cant_tell``. ``impact`` stays NULL: Alfa does not supply axe-compatible
    impact labels, and assigning one here would manufacture severity.

    ``revealed_by`` and ``revealed_state_key`` name the control whose click
    opened the page state Alfa first saw this occurrence in, as for axe
    (``upsert_axe_violation``), and like there they are never updated on
    conflict: an occurrence seen at load keeps its NULL.
    """
    conn.execute(
        """
        INSERT INTO page_a11y_findings (
            page_id, scan_id, rule_id, wcag_sc, wcag_scs, wcag_level,
            impact, help, help_url, target_selector, failure_summary,
            html_snippet, target_hash, pipeline, criterion_sc,
            engine_outcome, engine_evidence_json, revealed_by, revealed_state_key,
            screenshot_hash
        )
        VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, 'alfa', ?, ?, ?, ?, ?, ?)
        ON CONFLICT(page_id, rule_id, target_hash) DO UPDATE SET
            scan_id = excluded.scan_id,
            wcag_sc = excluded.wcag_sc,
            wcag_scs = excluded.wcag_scs,
            wcag_level = excluded.wcag_level,
            help = excluded.help,
            help_url = excluded.help_url,
            target_selector = excluded.target_selector,
            failure_summary = excluded.failure_summary,
            html_snippet = excluded.html_snippet,
            created_at = excluded.created_at,  -- of this code (upsert_page)
            criterion_sc = excluded.criterion_sc,
            engine_outcome = excluded.engine_outcome,
            engine_evidence_json = excluded.engine_evidence_json,
            screenshot_hash = excluded.screenshot_hash,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            page_id,
            scan_id,
            rule_id,
            wcag_sc,
            wcag_scs,
            wcag_level,
            help,
            help_url,
            target_selector,
            failure_summary,
            html_snippet,
            target_hash,
            wcag_sc,
            engine_outcome,
            engine_evidence_json,
            revealed_by,
            revealed_state_key,
            screenshot_hash,
        ),
    )
    row = conn.execute(
        "SELECT id FROM page_a11y_findings WHERE page_id = ? AND rule_id = ? AND target_hash = ?",
        (page_id, rule_id, target_hash),
    ).fetchone()
    return int(row["id"])


def upsert_page_image(
    conn: sqlite3.Connection,
    *,
    page_id: int,
    image_id: int,
    alt_text: str | None,
    role: str | None,
    context_snippet: str | None,
    position: int,
    bbox: dict[str, float] | None = None,
    above_fold: bool = False,
    src_url: str | None = None,
) -> None:
    """Idempotent upsert on (page_id, image_id, position).

    ``src_url`` is the address this page has for the image, as
    :mod:`audit.image_addresses` writes it. None when it is not known.
    """
    place = {"page_id": page_id, "image_id": image_id, "position": position}
    details: dict[str, str | int | None] = {
        "alt_text": alt_text,
        "role": role,
        "context_snippet": context_snippet,
        "bbox_json": json.dumps(bbox, sort_keys=True) if bbox else None,
        "above_fold": 1 if above_fold else 0,
    }
    # A scan can run before migration 0054 has. It then saves what it did before
    # the migration, and the address comes later, from the page's saved code.
    if has_column(conn, "page_images", "src_url"):
        details["src_url"] = src_url
    row = {**place, **details}
    conn.execute(
        f"""
        INSERT INTO page_images ({", ".join(row)})
        VALUES ({", ".join("?" * len(row))})
        ON CONFLICT(page_id, image_id, position) DO UPDATE SET
            {", ".join(f"{name} = excluded.{name}" for name in details)}
        """,  # noqa: S608, the names above
        tuple(row.values()),
    )
