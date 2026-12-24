"""Defensible status decisions for image and page-scoped findings."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from audit import occurrence_reviews
from audit.db import repo
from audit.db.schema import connect, write_batch

_MIGRATIONS = Path(__file__).resolve().parents[2] / "src" / "audit" / "db" / "migrations"


def _seed_findings(conn: sqlite3.Connection) -> tuple[int, int, int]:
    scan = conn.execute(
        "INSERT INTO scans (seed_url, status, config_json) "
        "VALUES ('https://status.example/', 'completed', '{}')"
    )
    scan_id = int(scan.lastrowid or 0)
    page_id = repo.upsert_page(
        conn,
        scan_id=scan_id,
        url_normalized="https://status.example/",
        status_code=200,
        title="Status fixture",
        render_mode="static",
        html_hash="a" * 64,
    )
    image_id = repo.upsert_image(
        conn,
        content_hash="b" * 64,
        src_url="https://status.example/image.png",
        mime="image/png",
        bytes_len=12,
        width=10,
        height=10,
        blob_path=None,
        has_svg_text=False,
        scan_id=scan_id,
    )
    image_finding_id = repo.upsert_finding(
        conn,
        image_id=image_id,
        scan_id=scan_id,
        severity="major",
        priority_score=9.0,
        remediation_hint="Replace the image text.",
    )
    a11y_finding_id = repo.upsert_axe_violation(
        conn,
        page_id=page_id,
        scan_id=scan_id,
        rule_id="label",
        wcag_sc="1.3.1",
        wcag_scs="1.3.1,3.3.2",
        wcag_level="A",
        impact="serious",
        help="Form elements must have labels",
        help_url="https://dequeuniversity.com/rules/axe/4.10/label",
        target_selector="#email",
        failure_summary="Fix the missing label.",
        html_snippet='<input id="email">',
        target_hash="c" * 64,
    )
    return scan_id, image_finding_id, a11y_finding_id


def test_image_status_history_is_atomic_bounded_and_redacted(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id, finding_id, _ = _seed_findings(tmp_db)

    with pytest.raises(ValueError, match="Give a reason"):
        repo.bulk_set_findings_status(
            tmp_db,
            finding_ids=[finding_id],
            status="remediated",
        )
    assert (
        tmp_db.execute("SELECT status FROM findings WHERE id = ?", (finding_id,)).fetchone()[
            "status"
        ]
        == "new"
    )
    assert (
        tmp_db.execute(
            "SELECT COUNT(*) AS n FROM finding_history WHERE finding_id = ?", (finding_id,)
        ).fetchone()["n"]
        == 0
    )

    rationale = (
        "Authorization: Bearer never-persist-this-token\n"
        "Confirmed by reviewer@example.edu after keyboard verification."
    )
    assert (
        repo.bulk_set_findings_status(
            tmp_db,
            finding_ids=[finding_id],
            status="remediated",
            actor="user",
            rationale=rationale,
        )
        == 1
    )
    row = tmp_db.execute(
        "SELECT scan_id, change_type, from_status, to_status, actor, "
        "CAST(changed_at AS TEXT) AS changed_at, note "
        "FROM finding_history WHERE finding_id = ?",
        (finding_id,),
    ).fetchone()
    assert dict(row) == {
        "scan_id": scan_id,
        "change_type": "status_change",
        "from_status": "new",
        "to_status": "remediated",
        "actor": "user",
        "changed_at": row["changed_at"],
        "note": "Authorization: <redacted>\n"
        "Confirmed by <redacted-email> after keyboard verification.",
    }
    assert row["changed_at"] is not None
    assert "never-persist" not in row["note"]
    assert "reviewer@example.edu" not in row["note"]

    # A no-op is not a second decision and must not manufacture history.
    assert (
        repo.bulk_set_findings_status(
            tmp_db,
            finding_ids=[finding_id],
            status="remediated",
            rationale="Still verified.",
        )
        == 0
    )
    assert (
        tmp_db.execute(
            "SELECT COUNT(*) AS n FROM finding_history WHERE finding_id = ?", (finding_id,)
        ).fetchone()["n"]
        == 1
    )


def test_a11y_status_history_supports_workflow_notes_and_decisions(
    tmp_db: sqlite3.Connection,
) -> None:
    scan_id, _, finding_id = _seed_findings(tmp_db)

    # Workflow transitions stay compatible with callers that do not send a rationale.
    assert (
        repo.bulk_set_a11y_findings_status(
            tmp_db,
            finding_ids=[finding_id],
            status="reviewing",
        )
        == 1
    )
    first = tmp_db.execute(
        "SELECT scan_id, from_status, to_status, actor, note, "
        "CAST(changed_at AS TEXT) AS changed_at "
        "FROM a11y_finding_history WHERE finding_id = ? ORDER BY id",
        (finding_id,),
    ).fetchone()
    assert first["scan_id"] == scan_id
    assert first["from_status"] == "new"
    assert first["to_status"] == "reviewing"
    assert first["actor"] == "user"
    assert first["note"] is None
    assert first["changed_at"] is not None

    with pytest.raises(ValueError, match="at most 2000"):
        repo.bulk_set_a11y_findings_status(
            tmp_db,
            finding_ids=[finding_id],
            status="false_positive",
            rationale="x" * 2001,
        )
    assert (
        tmp_db.execute(
            "SELECT status FROM page_a11y_findings WHERE id = ?", (finding_id,)
        ).fetchone()["status"]
        == "reviewing"
    )

    assert (
        repo.bulk_set_a11y_findings_status(
            tmp_db,
            finding_ids=[finding_id],
            status="false_positive",
            rationale="Cookie: session=never-persist-this\nConfirmed against rendered DOM.",
        )
        == 1
    )
    second = tmp_db.execute(
        "SELECT from_status, to_status, actor, note FROM a11y_finding_history "
        "WHERE finding_id = ? ORDER BY id DESC LIMIT 1",
        (finding_id,),
    ).fetchone()
    assert dict(second) == {
        "from_status": "reviewing",
        "to_status": "false_positive",
        "actor": "user",
        "note": "Cookie: <redacted>\nConfirmed against rendered DOM.",
    }


def test_a_large_rule_changes_whole_or_not_at_all(tmp_db: sqlite3.Connection) -> None:
    """One rule of a real report had 50,005 occurrences. SQLite takes at most
    32,766 values in a statement, and each occurrence was one until 2026-12-24."""
    scan_id, _, first = _seed_findings(tmp_db)
    page_id = tmp_db.execute("SELECT page_id FROM page_a11y_findings").fetchone()["page_id"]
    with write_batch(tmp_db):
        tmp_db.executemany(
            "INSERT INTO page_a11y_findings (page_id, scan_id, rule_id, help, target_selector, "
            "target_hash) VALUES (?, ?, 'label', 'Labels', '#x', ?)",
            [(page_id, scan_id, f"many-{n}") for n in range(33_000)],
        )
    ids = [int(row["id"]) for row in tmp_db.execute("SELECT id FROM page_a11y_findings")]
    repo.bulk_set_a11y_findings_status(tmp_db, finding_ids=[first], status="reviewing")

    def change(status: str) -> int:
        return occurrence_reviews.set_status(
            tmp_db,
            table="page_a11y_findings",
            finding_ids=ids,
            status=status,
            rationale="Checked by hand.",
        )

    def count(query: str) -> list[tuple[object, ...]]:
        return [tuple(row) for row in tmp_db.execute(query)]

    assert change("false_positive") == len(ids)
    statuses = "SELECT status, COUNT(*) FROM page_a11y_findings GROUP BY status"
    assert count(statuses) == [("false_positive", len(ids))]
    history = (
        "SELECT from_status, to_status, COUNT(*) FROM a11y_finding_history "
        "GROUP BY from_status, to_status ORDER BY from_status, to_status"
    )
    changes = [("new", "false_positive", len(ids) - 1), ("new", "reviewing", 1)]
    changes.append(("reviewing", "false_positive", 1))
    assert count(history) == changes
    answers = "SELECT decision, COUNT(*) FROM occurrence_reviews GROUP BY decision"
    assert count(answers) == [("not_a_problem", len(ids))]

    # The last one cannot change, so none does, and nothing says they did.
    tmp_db.execute(
        f"CREATE TRIGGER refuse BEFORE UPDATE ON page_a11y_findings WHEN old.id = {ids[-1]} "
        "BEGIN SELECT RAISE(ABORT, 'refused'); END"
    )
    with pytest.raises(sqlite3.IntegrityError, match="refused"):
        change("remediated")
    assert count(statuses) == [("false_positive", len(ids))]
    assert count(history) == changes
    assert count(answers) == [("not_a_problem", len(ids))]


def test_a11y_history_migration_forward_and_rollback(tmp_path: Path) -> None:
    db_path = tmp_path / "pre-0019.db"
    conn = connect(db_path)
    try:
        # Every migration EXCEPT 0019 — the one under test. Truncating at
        # 18 instead would leave `page_a11y_findings` at an old shape while
        # the seeding below goes through the current repo helper, so every
        # future column added to that table would break this test for
        # reasons that have nothing to do with finding history. 0020+ do
        # not reference a11y_finding_history, so skipping only 0019 still
        # produces exactly the pre-0019 state this test needs.
        for path in sorted(_MIGRATIONS.glob("*.sql")):
            if path.name.endswith(".rollback.sql"):
                continue
            if int(path.name.split("_", 1)[0]) == 19:
                continue
            conn.executescript(path.read_text(encoding="utf-8"))

        assert (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'a11y_finding_history'"
            ).fetchone()
            is None
        )
        _, _, finding_id = _seed_findings(conn)

        conn.executescript(
            (_MIGRATIONS / "0019_a11y_finding_history.sql").read_text(encoding="utf-8")
        )
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(a11y_finding_history)")}
        assert {
            "finding_id",
            "scan_id",
            "change_type",
            "from_status",
            "to_status",
            "actor",
            "changed_at",
            "note",
        } <= columns
        indexes = {row["name"] for row in conn.execute("PRAGMA index_list(a11y_finding_history)")}
        assert indexes == {
            "idx_a11y_finding_history_finding",
            "idx_a11y_finding_history_scan",
        }
        assert (
            repo.bulk_set_a11y_findings_status(
                conn,
                finding_ids=[finding_id],
                status="accepted_risk",
                rationale="Target owner documented the approved exception.",
            )
            == 1
        )

        conn.executescript(
            (_MIGRATIONS / "0019_a11y_finding_history.rollback.sql").read_text(encoding="utf-8")
        )
        assert (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'a11y_finding_history'"
            ).fetchone()
            is None
        )
        # Rollback removes the audit table, not the finding's current disposition.
        status = conn.execute(
            "SELECT status FROM page_a11y_findings WHERE id = ?", (finding_id,)
        ).fetchone()["status"]
        assert status == "accepted_risk"
    finally:
        conn.close()
