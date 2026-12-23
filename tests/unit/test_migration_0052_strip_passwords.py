"""Migration 0052 takes every ``user:password@`` out of stored addresses.

Reproduces what a scan started at ``http://auditor:s3cret-pw@host/`` stored
before step 3a (seen on 2026-12-04 on a local Basic-auth site): the start
address, relative-link pages, the image and the queue held the password, and
``/`` was saved twice, with it (200) and without it (the 401 prompt).
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path
from unittest import mock

MIGRATION = (
    Path(__file__).parents[2] / "src/audit/db/migrations/0052_strip_start_address_passwords.py"
)

CRED = "http://auditor:s3cret-pw@127.0.0.1:8931"
PLAIN = "http://127.0.0.1:8931"


def _apply_step():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("migration_0052", MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # Only the step function is wanted; yoyo's own loader registers steps.
    with mock.patch("yoyo.step", lambda *args, **kwargs: None):
        spec.loader.exec_module(module)
    return module.apply_step


def _seed(conn: sqlite3.Connection) -> int:
    config = {"max_pages": 20, "start_url": f"{CRED}/home", "resumable": True}
    scan_id = int(
        conn.execute(
            "INSERT INTO scans (seed_url, status, page_count, pages_found, config_json, "
            "failure_reason) VALUES (?, 'completed', 4, 4, ?, ?)",
            (f"{CRED}/", json.dumps(config), f"Could not load {CRED}/x: timed out"),
        ).lastrowid
        or 0
    )
    pages = [
        (f"{CRED}/", 200),  # loaded, kept
        (f"{PLAIN}/contact.html", 401),  # only copy, kept
        (f"{CRED}/about.html", 200),
        (f"{PLAIN}/", 401),  # the 401 twin of the first, deleted
    ]
    ids = []
    for url, status in pages:
        ids.append(
            int(
                conn.execute(
                    "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode, "
                    "final_url) VALUES (?, ?, ?, 'js', ?)",
                    (scan_id, url, status, url),
                ).lastrowid
                or 0
            )
        )
    twin = ids[3]
    conn.execute(
        "INSERT INTO page_a11y_findings (page_id, scan_id, rule_id, impact, help, "
        "target_selector, target_hash, status) "
        "VALUES (?, ?, 'page-has-heading-one', 'moderate', 'h', 'html', 'x', 'new')",
        (twin, scan_id),
    )
    image_id = int(
        conn.execute(
            "INSERT INTO images (content_hash, src_url_canonical) VALUES ('h1', ?)",
            (f"{CRED}/logo.png",),
        ).lastrowid
        or 0
    )
    conn.execute(
        "INSERT INTO page_images (page_id, image_id, position) VALUES (?, ?, 0)",
        (ids[0], image_id),
    )
    # An image only the 401 twin showed: its occurrence goes with the twin.
    prompt_image = int(
        conn.execute(
            "INSERT INTO images (content_hash, src_url_canonical) VALUES ('h2', ?)",
            (f"{PLAIN}/lock.png",),
        ).lastrowid
        or 0
    )
    conn.execute(
        "INSERT INTO page_images (page_id, image_id, position) VALUES (?, ?, 0)",
        (twin, prompt_image),
    )
    for image in (image_id, prompt_image):
        conn.execute(
            "INSERT INTO findings (image_id, scan_id, severity, priority_score) "
            "VALUES (?, ?, 'major', 1.0)",
            (image, scan_id),
        )
    conn.execute("UPDATE scans SET finding_count = 2 WHERE id = ?", (scan_id,))
    for url, status in ((f"{CRED}/report.pdf", 200), (f"{PLAIN}/report.pdf", 401)):
        file_id = conn.execute(
            "INSERT INTO linked_files (scan_id, url, file_type, found_by, http_status) "
            "VALUES (?, ?, 'pdf', 'extension', ?)",
            (scan_id, url, status),
        ).lastrowid
        conn.execute(
            "INSERT INTO linked_file_refs (file_id, scan_id, page_id, how, link_text) "
            "VALUES (?, ?, ?, 'link', 'Annual report')",
            (file_id, scan_id, ids[2] if status == 200 else ids[1]),
        )
    for url, linked, depth, outcome in (
        (f"{CRED}/", 1, 0, "visited"),
        (f"{PLAIN}/", 1, 2, "visited"),
        (f"{PLAIN}/contact.html", 1, 1, "visited"),
    ):
        conn.execute(
            "INSERT INTO crawl_known_urls (scan_id, url_normalized, linked, min_depth, outcome) "
            "VALUES (?, ?, ?, ?, ?)",
            (scan_id, url, linked, depth, outcome),
        )
    for url, state, error in (
        (f"{CRED}/", "completed", None),
        (f"{PLAIN}/", "completed", None),
        (f"{CRED}/about.html", "pending", f"GET {CRED}/about.html failed"),
    ):
        conn.execute(
            "INSERT INTO jobs (kind, payload_json, state, dedupe_key, last_error) "
            "VALUES ('fetch', ?, ?, ?, ?)",
            (
                json.dumps({"url": url, "depth": 0, "scan_id": scan_id}),
                state,
                f"fetch:{scan_id}:{url}",
                error,
            ),
        )
    conn.commit()
    return scan_id


def _dump(conn: sqlite3.Connection) -> str:
    return "\n".join(str(row) for row in conn.iterdump())


def test_passwords_are_stripped_and_duplicate_pages_merged(tmp_db: sqlite3.Connection) -> None:
    scan_id = _seed(tmp_db)
    _apply_step()(tmp_db)
    tmp_db.commit()

    assert "s3cret" not in _dump(tmp_db)

    seed, page_count, pages_found, finding_count, config_json = tmp_db.execute(
        "SELECT seed_url, page_count, pages_found, finding_count, config_json "
        "FROM scans WHERE id = ?",
        (scan_id,),
    ).fetchone()
    assert seed == f"{PLAIN}/"
    assert (page_count, pages_found) == (3, 3)
    # The twin's image occurrence is gone, and the report's count says so.
    assert finding_count == 1
    kept = tmp_db.execute(
        "SELECT i.src_url_canonical FROM findings f JOIN images i ON i.id = f.image_id"
    ).fetchall()
    assert [row[0] for row in kept] == [f"{PLAIN}/logo.png"]
    config = json.loads(config_json)
    assert config["start_address_sign_in"] is True
    assert config["start_url"] == f"{PLAIN}/home"

    pages = dict(
        tmp_db.execute(
            "SELECT url_normalized, status_code FROM pages WHERE scan_id = ?", (scan_id,)
        ).fetchall()
    )
    # The copy that loaded stays; the 401 twin is gone with its occurrence.
    assert pages == {
        f"{PLAIN}/": 200,
        f"{PLAIN}/about.html": 200,
        f"{PLAIN}/contact.html": 401,
    }
    assert tmp_db.execute("SELECT COUNT(*) FROM page_a11y_findings").fetchone()[0] == 0

    files = tmp_db.execute(
        "SELECT url, http_status FROM linked_files WHERE scan_id = ?", (scan_id,)
    ).fetchall()
    assert [tuple(row) for row in files] == [(f"{PLAIN}/report.pdf", 200)]
    # Both pages that linked to a copy now link to the kept file.
    assert tmp_db.execute("SELECT COUNT(*) FROM linked_file_refs").fetchone()[0] == 2

    known = tmp_db.execute(
        "SELECT url_normalized, min_depth, outcome FROM crawl_known_urls WHERE scan_id = ? "
        "ORDER BY url_normalized",
        (scan_id,),
    ).fetchall()
    assert [tuple(row) for row in known] == [
        (f"{PLAIN}/", 0, "visited"),
        (f"{PLAIN}/contact.html", 1, "visited"),
    ]

    jobs = tmp_db.execute("SELECT dedupe_key, state, last_error FROM jobs ORDER BY id").fetchall()
    assert [tuple(row) for row in jobs] == [
        (f"fetch:{scan_id}:{PLAIN}/", "completed", None),
        (f"fetch:{scan_id}:{PLAIN}/about.html", "pending", f"GET {PLAIN}/about.html failed"),
    ]
    assert tmp_db.execute("SELECT src_url_canonical FROM images").fetchone()[0] == (
        f"{PLAIN}/logo.png"
    )


def test_a_report_without_a_sign_in_is_left_alone(tmp_db: sqlite3.Connection) -> None:
    config = json.dumps({"max_pages": 5})
    tmp_db.execute(
        "INSERT INTO scans (seed_url, status, config_json) VALUES (?, 'completed', ?)",
        ("https://example.test/@team/", config),
    )
    tmp_db.commit()
    before = _dump(tmp_db)
    _apply_step()(tmp_db)
    tmp_db.commit()
    assert _dump(tmp_db) == before
