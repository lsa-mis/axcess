"""
0052: take every ``user:password@`` out of stored addresses (review M5).

Until step 3a (2026-12-04) a scan started at ``https://user:password@host/``
kept the password in its start address, and ``url_policy.normalize`` kept it
in every page address a relative link led to. It was stored in the report's
start address, its pages, images, frames, linked files, known addresses, the
queue, and in error text. New scans keep the sign-in in memory only
(``audit.crawler.start_sign_in``); this removes it from older reports.

What it does, in each report that has an address with a ``user:password@``:

* Strips it from ``scans.seed_url``, the addresses inside
  ``scans.config_json`` (start page, search page), ``pages.url_normalized``
  and ``final_url``, ``images.src_url_canonical``, ``page_frames.url``,
  ``linked_files.url``, ``crawl_known_urls.url_normalized``,
  ``manual_check_evidence.evidence_url``, the queue (``jobs.payload_json``
  and ``dedupe_key``), and from error text (``jobs.last_error``,
  ``scans.failure_reason``).
* Marks a report whose start address had one (``config_json``
  ``start_address_sign_in: true``), so Continue scan asks for it again and
  the Inspector says why it cannot load such a page again.
* Duplicate pages. Relative links kept the password and absolute same-site
  links did not, so one page was often saved twice: with the password (it
  loaded) and without (often the site's password prompt, a 401). When
  stripping makes two page addresses in one report the same, the copy that
  answered 2xx stays; if both or neither did, the one saved first. The other
  is deleted with everything recorded on it (its occurrences, page states,
  frames, saved styles), and the report's page count goes down. The same
  rule for ``linked_files`` (the kept file takes the other's page links) and
  ``crawl_known_urls`` (one row, its marks merged). The developer's
  decision, 2026-12-04 (``docs/internal/command-line-and-agents-plan.md``).

Dependants are deleted by hand rather than through ``ON DELETE CASCADE``:
yoyo runs this inside a transaction, where ``PRAGMA foreign_keys`` cannot be
turned on, so the cascades may not fire.

The address helpers are copied here, not imported, so this migration keeps
doing what it did when it shipped whatever the application's code becomes.

One-way. The rollback does nothing: the passwords are gone, which is the
point, and the deleted duplicate pages cannot be brought back.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from yoyo import step

__depends__ = {"0051_crawl_coverage"}

# Scheme plus everything in the authority up to its last "@".
_TEXTUAL_USERINFO = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://)[^/?#]*@")
# The same inside free text (an error message): stops at the first "/", "?",
# "#", space, quote or bracket, so only an authority's userinfo matches.
_USERINFO_IN_TEXT = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^/?#\s@\"'<>()\[\]]*@")


def _strip(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return _TEXTUAL_USERINFO.sub(r"\1", url)
    if "@" not in parts.netloc:
        return url
    return urlunsplit(parts._replace(netloc=parts.netloc.rsplit("@", 1)[1]))


def _has_userinfo(url: Any) -> bool:
    return isinstance(url, str) and _strip(url) != url


def _strip_text(text: Any) -> Any:
    if not isinstance(text, str) or "@" not in text:
        return text
    return _USERINFO_IN_TEXT.sub(r"\1", text)


def _is_2xx(status: Any) -> bool:
    return isinstance(status, int) and 200 <= status < 300


def _keep_first_2xx(rows: list[tuple[int, Any]]) -> int:
    """The id to keep among ``(id, status)``: the first 2xx, else the first."""
    ordered = sorted(rows, key=lambda row: row[0])
    for row_id, status in ordered:
        if _is_2xx(status):
            return row_id
    return ordered[0][0]


def _delete_pages(cur: Any, page_ids: list[int]) -> None:
    for page_id in page_ids:
        cur.execute(
            "DELETE FROM occurrence_reviews WHERE page_id = ? "
            "OR page_image_id IN (SELECT id FROM page_images WHERE page_id = ?) "
            "OR a11y_finding_id IN (SELECT id FROM page_a11y_findings WHERE page_id = ?)",
            (page_id, page_id, page_id),
        )
        cur.execute(
            "DELETE FROM a11y_finding_history WHERE finding_id IN "
            "(SELECT id FROM page_a11y_findings WHERE page_id = ?)",
            (page_id,),
        )
        for table in (
            "page_a11y_findings",
            "page_images",
            "scan_search_runs",
            "scan_interaction_runs",
            "page_dom_states",
            "saved_copy_styles",
            "page_frames",
            "fix_suggestions",
            "linked_file_refs",
        ):
            cur.execute(f"DELETE FROM {table} WHERE page_id = ?", (page_id,))  # noqa: S608
        cur.execute("UPDATE manual_check_evidence SET page_id = NULL WHERE page_id = ?", (page_id,))
        cur.execute("DELETE FROM pages WHERE id = ?", (page_id,))


def _strip_pages(cur: Any, scan_id: int) -> int:
    """Strip one report's page addresses; return how many pages were deleted."""
    rows = cur.execute(
        "SELECT id, url_normalized, status_code FROM pages WHERE scan_id = ?", (scan_id,)
    ).fetchall()
    groups: dict[str, list[tuple[int, Any, str]]] = {}
    for page_id, url, status in rows:
        groups.setdefault(_strip(url), []).append((page_id, status, url))
    deleted = 0
    for stripped, members in groups.items():
        keep = _keep_first_2xx([(page_id, status) for page_id, status, _ in members])
        drop = [page_id for page_id, _, _ in members if page_id != keep]
        _delete_pages(cur, drop)
        deleted += len(drop)
        cur.execute("UPDATE pages SET url_normalized = ? WHERE id = ?", (stripped, keep))
    for page_id, final_url in cur.execute(
        "SELECT id, final_url FROM pages WHERE scan_id = ? AND final_url LIKE '%@%'", (scan_id,)
    ).fetchall():
        cur.execute("UPDATE pages SET final_url = ? WHERE id = ?", (_strip(final_url), page_id))
    if deleted:
        # An image finding whose image no remaining page of the report shows.
        orphaned = (
            "SELECT f.id FROM findings f WHERE f.scan_id = ? AND NOT EXISTS ("
            "SELECT 1 FROM page_images pi JOIN pages p ON p.id = pi.page_id "
            "WHERE p.scan_id = f.scan_id AND pi.image_id = f.image_id)"
        )
        cur.execute(
            f"DELETE FROM finding_history WHERE finding_id IN ({orphaned})",  # noqa: S608
            (scan_id,),
        )
        cur.execute(f"DELETE FROM findings WHERE id IN ({orphaned})", (scan_id,))  # noqa: S608
    return deleted


def _strip_linked_files(cur: Any, scan_id: int) -> None:
    rows = cur.execute(
        "SELECT id, url, http_status FROM linked_files WHERE scan_id = ?", (scan_id,)
    ).fetchall()
    groups: dict[str, list[tuple[int, Any]]] = {}
    for file_id, url, status in rows:
        groups.setdefault(_strip(url), []).append((file_id, status))
    for stripped, members in groups.items():
        keep = _keep_first_2xx(members)
        for file_id, _ in members:
            if file_id == keep:
                continue
            # The pages that linked to the dropped copy link to the kept one.
            cur.execute(
                "UPDATE OR IGNORE linked_file_refs SET file_id = ? WHERE file_id = ?",
                (keep, file_id),
            )
            cur.execute("DELETE FROM linked_file_refs WHERE file_id = ?", (file_id,))
            cur.execute("DELETE FROM linked_files WHERE id = ?", (file_id,))
        cur.execute("UPDATE linked_files SET url = ? WHERE id = ?", (stripped, keep))


_OUTCOME_ORDER = {"visited": 0, "duplicate": 1, "failed": 2, "blocked": 3}


def _strip_known(cur: Any, scan_id: int) -> None:
    rows = cur.execute(
        "SELECT url_normalized, linked, in_sitemap, min_depth, outcome "
        "FROM crawl_known_urls WHERE scan_id = ?",
        (scan_id,),
    ).fetchall()
    groups: dict[str, list[tuple[Any, ...]]] = {}
    for row in rows:
        groups.setdefault(_strip(row[0]), []).append(row)
    for stripped, members in groups.items():
        if len(members) == 1 and members[0][0] == stripped:
            continue
        outcomes = [m[4] for m in members if m[4] is not None]
        outcome = min(outcomes, key=lambda o: _OUTCOME_ORDER.get(o, 9)) if outcomes else None
        merged = (
            scan_id,
            stripped,
            max(int(m[1]) for m in members),
            max(int(m[2]) for m in members),
            min(int(m[3]) for m in members),
            outcome,
        )
        for member in members:
            cur.execute(
                "DELETE FROM crawl_known_urls WHERE scan_id = ? AND url_normalized = ?",
                (scan_id, member[0]),
            )
        cur.execute(
            "INSERT INTO crawl_known_urls "
            "(scan_id, url_normalized, linked, in_sitemap, min_depth, outcome) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            merged,
        )


def _strip_jobs(cur: Any) -> None:
    rows = cur.execute(
        "SELECT id, payload_json, dedupe_key, last_error, state FROM jobs "
        "WHERE payload_json LIKE '%@%' OR dedupe_key LIKE '%@%' OR last_error LIKE '%@%' "
        "ORDER BY id"
    ).fetchall()
    for job_id, payload_json, dedupe_key, last_error, state in rows:
        try:
            payload = json.loads(payload_json)
        except (TypeError, ValueError):
            payload = None
        if isinstance(payload, dict):
            payload = {
                key: _strip(value) if _has_userinfo(value) else value
                for key, value in payload.items()
            }
            payload_json = json.dumps(payload)
        if isinstance(dedupe_key, str):
            # ``kind:scan_id:url``; the address is everything after the second
            # colon.
            head, sep, url = dedupe_key.partition(":")
            middle, sep2, url = url.partition(":")
            if sep and sep2:
                dedupe_key = f"{head}:{middle}:{_strip(url)}"
            taken = cur.execute(
                "SELECT id, state FROM jobs WHERE dedupe_key = ? AND id != ?",
                (dedupe_key, job_id),
            ).fetchone()
            if taken is not None:
                # The same address is queued twice. Keep a completed job over
                # one still waiting, so continuing the report does not fetch a
                # page it already has; otherwise keep the plain one.
                other_id, other_state = taken
                if state == "completed" and other_state != "completed":
                    cur.execute("DELETE FROM jobs WHERE id = ?", (other_id,))
                else:
                    cur.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
                    continue
        cur.execute(
            "UPDATE jobs SET payload_json = ?, dedupe_key = ?, last_error = ? WHERE id = ?",
            (payload_json, dedupe_key, _strip_text(last_error), job_id),
        )


def _strip_config(config_json: Any, *, had_sign_in: bool) -> Any:
    try:
        config = json.loads(config_json or "{}")
    except (TypeError, ValueError):
        return config_json
    if not isinstance(config, dict):
        return config_json
    if _has_userinfo(config.get("start_url")):
        config["start_url"] = _strip(config["start_url"])
    search = config.get("search")
    if isinstance(search, dict) and _has_userinfo(search.get("page_url")):
        search["page_url"] = _strip(search["page_url"])
    if had_sign_in:
        config["start_address_sign_in"] = True
    return json.dumps(config, sort_keys=True)


def _scans_to_clean(cur: Any) -> set[int]:
    """Reports with an address that has a ``user:password@``, by a cheap
    ``LIKE`` first and the parser second."""
    ids: set[int] = set()
    for table, column in (
        ("scans", "seed_url"),
        ("pages", "url_normalized"),
        ("pages", "final_url"),
        ("page_frames", "url"),
        ("linked_files", "url"),
        ("crawl_known_urls", "url_normalized"),
    ):
        scan_column = "id" if table == "scans" else "scan_id"
        for scan_id, url in cur.execute(
            f"SELECT {scan_column}, {column} FROM {table} WHERE {column} LIKE '%@%'"  # noqa: S608
        ).fetchall():
            if _has_userinfo(url):
                ids.add(int(scan_id))
    return ids


def apply_step(conn):  # type: ignore[no-untyped-def]
    cur = conn.cursor()
    # Overwrite what is deleted or replaced with zeros, so the old addresses
    # do not linger in the file's free pages (as migrations 0013, 0016 and
    # 0018 do for what they remove).
    cur.execute("PRAGMA secure_delete = ON")
    for scan_id in sorted(_scans_to_clean(cur)):
        seed_url, config_json, pages_found = cur.execute(
            "SELECT seed_url, config_json, pages_found FROM scans WHERE id = ?", (scan_id,)
        ).fetchone()
        had_sign_in = _has_userinfo(seed_url)
        deleted = _strip_pages(cur, scan_id)
        _strip_linked_files(cur, scan_id)
        _strip_known(cur, scan_id)
        for frame_page, frame_id, url in cur.execute(
            "SELECT page_id, frame_id, url FROM page_frames WHERE scan_id = ? AND url LIKE '%@%'",
            (scan_id,),
        ).fetchall():
            cur.execute(
                "UPDATE page_frames SET url = ? WHERE page_id = ? AND frame_id = ?",
                (_strip(url), frame_page, frame_id),
            )
        page_count = cur.execute(
            "SELECT COUNT(*) FROM pages WHERE scan_id = ?", (scan_id,)
        ).fetchone()[0]
        if pages_found is not None:
            # Each deleted duplicate was counted as a page found.
            pages_found = max(page_count, int(pages_found) - deleted)
        if deleted:
            # The image occurrences of deleted pages went with them; count
            # what is left, as synthesis does (``_refresh_scan_finding_count``).
            cur.execute(
                "UPDATE scans SET finding_count = "
                "(SELECT COUNT(*) FROM findings WHERE scan_id = ?) WHERE id = ?",
                (scan_id, scan_id),
            )
        cur.execute(
            "UPDATE scans SET seed_url = ?, config_json = ?, page_count = ?, pages_found = ? "
            "WHERE id = ?",
            (
                _strip(seed_url),
                _strip_config(config_json, had_sign_in=had_sign_in),
                page_count,
                pages_found,
                scan_id,
            ),
        )
    # Not tied to one report: images are shared between reports, and the
    # queue, evidence and error text are cleaned wherever they hold one.
    for image_id, url in cur.execute(
        "SELECT id, src_url_canonical FROM images WHERE src_url_canonical LIKE '%@%'"
    ).fetchall():
        if _has_userinfo(url):
            cur.execute(
                "UPDATE images SET src_url_canonical = ? WHERE id = ?", (_strip(url), image_id)
            )
    for evidence_id, url in cur.execute(
        "SELECT id, evidence_url FROM manual_check_evidence WHERE evidence_url LIKE '%@%'"
    ).fetchall():
        if _has_userinfo(url):
            cur.execute(
                "UPDATE manual_check_evidence SET evidence_url = ? WHERE id = ?",
                (_strip(url), evidence_id),
            )
    for scan_id, reason in cur.execute(
        "SELECT id, failure_reason FROM scans WHERE failure_reason LIKE '%@%'"
    ).fetchall():
        cur.execute(
            "UPDATE scans SET failure_reason = ? WHERE id = ?", (_strip_text(reason), scan_id)
        )
    _strip_jobs(cur)


def rollback_step(conn):  # type: ignore[no-untyped-def]
    # One-way: the passwords are gone, which is the point.
    pass


steps = [step(apply_step, rollback_step)]
