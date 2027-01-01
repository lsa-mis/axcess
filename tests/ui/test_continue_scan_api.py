"""Scan again makes a new report; Continue scan carries a report on.

Until 2026-11-20, starting a scan of an address with an unfinished report
quietly continued that report: "Scan again" from report #70 gave back
report #71, three days old. The developer's decision: a new scan always
makes a new report, and continuing is its own action (audit.web.continuing).
Since 2026-12-18 Continue scan also carries on a report a person stopped, or
one that stopped at a limit, when it missed pages or documents, with the
limits the person chooses for that run.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from audit.db.schema import connect

from ._fake_sign_in import LOCAL_ORIGIN, local_client, start_sign_in_scan, wait_for_sign_in

SEED = "https://continue.example.test/"
DOC = "https://docs.google.com/document/d/1ZgSJQ3EuyzIiNEN2C2xdgm_eAQ2sVBkGIBLPiWEBMkE/edit"


@pytest.fixture
def no_crawl(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Never crawl; keep each config the server would have crawled with."""
    from audit.web import server

    started: list[Any] = []

    async def _record(db_path: Path, config: object, *, google_files: Any = None) -> None:
        started.append(config)

    monkeypatch.setattr(server, "_run_background_crawl", _record)
    return started


def _interrupted(db_path: Path, *, waiting: bool, config: dict[str, Any] | None = None) -> int:
    """A report that ended ``interrupted``: cut off (pages waiting) or stopped."""
    stored = {"max_pages": 50, "max_depth": 4, "rps": 1.0, "workers": 2, **(config or {})}
    with connect(db_path) as conn:
        scan_id = int(
            conn.execute(
                "INSERT INTO scans (seed_url, status, page_count, config_json) "
                "VALUES (?, 'interrupted', 3, ?)",
                (SEED, json.dumps(stored)),
            ).lastrowid
            or 0
        )
        if waiting:
            conn.execute(
                "INSERT INTO jobs (kind, payload_json, state, dedupe_key) "
                "VALUES ('fetch', ?, 'pending', ?)",
                (json.dumps({"scan_id": scan_id, "url": f"{SEED}later"}), f"{scan_id}:later"),
            )
        conn.commit()
    return scan_id


def _new_scan(client: TestClient) -> int:
    response = client.post(
        "/api/scans",
        json={
            "url": SEED,
            "max_pages": 10,
            "max_depth": 2,
            "skip_vlm": True,
            "skip_semantic": True,
        },
    )
    assert response.status_code == 201, response.text
    return int(response.json()["scan_id"])


def test_a_new_scan_never_takes_over_an_unfinished_report(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    unfinished = _interrupted(seeded_db[0], waiting=True)
    new_id = _new_scan(client)
    assert new_id != unfinished
    # Handed to the crawler by ID, so it never looks for a report to continue.
    assert no_crawl[-1].scan_id == new_id
    with connect(seeded_db[0]) as conn:
        status = conn.execute("SELECT status FROM scans WHERE id = ?", (unfinished,)).fetchone()
    assert status[0] == "interrupted"


def test_the_lists_say_which_reports_can_be_continued(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    stopped = _interrupted(seeded_db[0], waiting=False)
    unfinished = _interrupted(seeded_db[0], waiting=True)
    flags = {row["id"]: row["can_continue"] for row in client.get("/api/scans").json()}
    assert flags[unfinished] is True
    assert flags[stopped] is False
    assert client.get(f"/api/scans/{unfinished}").json()["can_continue"] is True
    assert client.get(f"/api/scans/{stopped}").json()["can_continue"] is False
    site = next(
        group
        for group in client.get("/api/sites").json()
        if "continue.example.test" in group["site_url"]
    )
    assert site["most_recent"]["id"] == unfinished
    assert site["most_recent"]["can_continue"] is True


def test_continue_scan_carries_on_the_same_report_with_its_own_settings(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    scan_id = _interrupted(
        seeded_db[0],
        waiting=True,
        config={"user_agent": "Agreed-Scanner/1.0", "user_agent_choice": "custom"},
    )
    with connect(seeded_db[0]) as conn:
        conn.execute(
            "INSERT INTO linked_files (scan_id, url, file_type, found_by, status, reason) "
            "VALUES (?, ?, 'google_doc', 'host', 'could_not_check', 'google_file')",
            (scan_id, DOC),
        )
        conn.commit()

    response = client.post(f"/api/scans/{scan_id}/continue")

    assert response.status_code == 202, response.text
    assert response.json() == {"scan_id": scan_id}
    config = no_crawl[-1]
    assert config.scan_id == scan_id
    assert (config.max_pages, config.max_depth, config.rps) == (50, 4, 1.0)
    assert config.user_agent == "Agreed-Scanner/1.0"
    with connect(seeded_db[0]) as conn:
        scan = conn.execute("SELECT status FROM scans WHERE id = ?", (scan_id,)).fetchone()
        doc = conn.execute(
            "SELECT status, reason FROM linked_files WHERE scan_id = ?", (scan_id,)
        ).fetchone()
    assert scan[0] == "running"
    assert tuple(doc) == ("pending", None)


def test_a_stopped_report_that_missed_nothing_is_not_continued(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    scan_id = _interrupted(seeded_db[0], waiting=False)
    response = client.post(f"/api/scans/{scan_id}/continue")
    assert response.status_code == 409
    assert "Scan again" in response.json()["error"]
    assert no_crawl == []


def test_a_missing_report_is_not_found(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    assert client.post("/api/scans/999999/continue").status_code == 404


# --- A start address with a user name and password (review M5, step 3a) ---


def test_a_report_whose_start_address_had_a_sign_in_asks_for_it_again(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    scan_id = _interrupted(seeded_db[0], waiting=True, config={"start_address_sign_in": True})
    site = next(
        group
        for group in client.get("/api/sites").json()
        if "continue.example.test" in group["site_url"]
    )
    assert site["most_recent"]["start_address_sign_in"] is True

    refused = client.post(f"/api/scans/{scan_id}/continue")
    assert refused.status_code == 422
    assert "Enter them again" in refused.json()["error"]
    assert no_crawl == []
    with connect(seeded_db[0]) as conn:
        status = conn.execute("SELECT status FROM scans WHERE id = ?", (scan_id,)).fetchone()
    assert status[0] == "interrupted"

    response = client.post(
        f"/api/scans/{scan_id}/continue", json={"user_name": "auditor", "password": "p@ss"}
    )
    assert response.status_code == 202, response.text
    config = no_crawl[-1]
    assert config.seed_url == SEED
    assert config.start_sign_in is not None
    assert (config.start_sign_in.username, config.start_sign_in.password) == ("auditor", "p@ss")
    assert config.start_sign_in.origin == "https://continue.example.test"
    # Nothing the server stores or logs carries it.
    assert "p@ss" not in repr(config)
    with connect(seeded_db[0]) as conn:
        stored = conn.execute("SELECT config_json FROM scans WHERE id = ?", (scan_id,)).fetchone()
    assert "p@ss" not in (stored[0] or "")


def test_a_sign_in_sent_for_a_report_that_had_none_is_not_used(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    scan_id = _interrupted(seeded_db[0], waiting=True)
    response = client.post(
        f"/api/scans/{scan_id}/continue", json={"user_name": "someone", "password": "x"}
    )
    assert response.status_code == 202, response.text
    assert no_crawl[-1].start_sign_in is None


def test_a_new_scan_keeps_the_start_address_password_in_memory_only(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    response = client.post(
        "/api/scans",
        json={
            "url": "https://auditor:s3cret@continue.example.test/",
            "max_pages": 10,
            "max_depth": 2,
            "skip_vlm": True,
            "skip_semantic": True,
        },
    )
    assert response.status_code == 201, response.text
    scan_id = int(response.json()["scan_id"])
    config = no_crawl[-1]
    assert config.seed_url == SEED
    assert config.start_sign_in is not None
    assert config.start_sign_in.password == "s3cret"  # noqa: S105, a test password
    with connect(seeded_db[0]) as conn:
        seed, stored = conn.execute(
            "SELECT seed_url, config_json FROM scans WHERE id = ?", (scan_id,)
        ).fetchone()
    assert seed == SEED
    assert "s3cret" not in stored
    assert json.loads(stored)["start_address_sign_in"] is True


# --- The pages and documents a report missed (2026-12-18) ---


def _missed(db_path: Path, scan_id: int) -> None:
    """Pages found and not visited (within and beyond the link depth of 4),
    and a document over the document limit."""
    with connect(db_path) as conn:
        for path, depth in (("over-the-limit", 1), ("deeper", 4), ("too-deep", 5)):
            conn.execute(
                "INSERT INTO crawl_known_urls (scan_id, url_normalized, linked, min_depth) "
                "VALUES (?, ?, 1, ?)",
                (scan_id, f"{SEED}{path}", depth),
            )
        conn.execute(
            "INSERT INTO linked_files (scan_id, url, file_type, found_by, status, reason) "
            "VALUES (?, ?, 'pdf', 'extension', 'could_not_check', 'limit')",
            (scan_id, f"{SEED}over.pdf"),
        )
        conn.commit()


def _queued(db_path: Path, scan_id: int) -> set[str]:
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT json_extract(payload_json, '$.url') FROM jobs WHERE state = 'pending' "
            "AND json_extract(payload_json, '$.scan_id') = ?",
            (scan_id,),
        ).fetchall()
    return {str(row[0]) for row in rows}


def test_the_report_says_what_it_missed(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    scan_id = _interrupted(seeded_db[0], waiting=False)
    _missed(seeded_db[0], scan_id)
    continuing = client.get(f"/api/scans/{scan_id}").json()["continuing"]
    assert continuing["site_sign_in"] is False
    assert continuing["pages_waiting"] == 2
    assert continuing["pages_beyond_depth"] == [{"depth": 5, "pages": 1}]
    assert continuing["documents"]["limit"] == 1
    assert (continuing["max_pages"], continuing["max_depth"]) == (50, 4)


def test_continuing_without_limits_raises_the_page_limit_to_the_pages_waiting(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    # A one-page report with two pages waiting within its link depth: the
    # dialog starts at 2, and so does a run that leaves the limit out.
    scan_id = _interrupted(seeded_db[0], waiting=False, config={"max_pages": 1})
    _missed(seeded_db[0], scan_id)
    assert client.get(f"/api/scans/{scan_id}").json()["continuing"]["max_pages"] == 2
    response = client.post(f"/api/scans/{scan_id}/continue")
    assert response.status_code == 202, response.text
    assert no_crawl[-1].max_pages == 2


def test_a_stopped_report_that_missed_pages_continues_with_the_limits_chosen(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    scan_id = _interrupted(seeded_db[0], waiting=False)
    _missed(seeded_db[0], scan_id)

    response = client.post(f"/api/scans/{scan_id}/continue", json={"max_pages": 20, "max_depth": 5})

    assert response.status_code == 202, response.text
    config = no_crawl[-1]
    assert (config.scan_id, config.max_pages, config.max_depth) == (scan_id, 20, 5)
    assert config.visit_pages is True
    assert _queued(seeded_db[0], scan_id) == {
        f"{SEED}over-the-limit",
        f"{SEED}deeper",
        f"{SEED}too-deep",
    }
    with connect(seeded_db[0]) as conn:
        doc = conn.execute("SELECT status FROM linked_files WHERE scan_id = ?", (scan_id,))
        assert doc.fetchone()[0] == "pending"
        run = conn.execute(
            "SELECT ended FROM scan_runs WHERE scan_id = ? ORDER BY run", (scan_id,)
        ).fetchall()
    # The run that ended is closed before the next one starts.
    assert [row[0] for row in run] == ["stopped"]


def test_a_documents_only_run_keeps_the_report_page_limits(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    scan_id = _interrupted(seeded_db[0], waiting=False)
    _missed(seeded_db[0], scan_id)
    response = client.post(
        f"/api/scans/{scan_id}/continue",
        json={"visit_pages": False, "max_pages": 20, "all_documents": True},
    )
    assert response.status_code == 202, response.text
    config = no_crawl[-1]
    assert config.visit_pages is False
    assert (config.max_pages, config.max_depth, config.max_documents) == (50, 4, None)
    assert _queued(seeded_db[0], scan_id) == set()


def test_a_run_that_would_do_nothing_is_refused(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    scan_id = _interrupted(seeded_db[0], waiting=False)
    _missed(seeded_db[0], scan_id)
    response = client.post(
        f"/api/scans/{scan_id}/continue", json={"visit_pages": False, "check_documents": False}
    )
    assert response.status_code == 422
    assert response.json()["fields"] == ["visit_pages", "check_documents"]
    assert no_crawl == []


def test_a_run_limit_out_of_range_is_refused_by_name(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    scan_id = _interrupted(seeded_db[0], waiting=False)
    _missed(seeded_db[0], scan_id)
    response = client.post(f"/api/scans/{scan_id}/continue", json={"max_pages": 0})
    assert response.status_code == 422
    assert response.json()["fields"] == ["max_pages"]
    assert no_crawl == []


def _sign_in_app(
    seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, list[Any]]:
    """The app with the fake sign-in window (``fake_sign_in``) and a sign-in
    crawl that only records its config."""
    from audit.web import server

    runs: list[Any] = []

    async def _record(_db: object, _blobs: object, config: object, run: object) -> None:
        runs.append((config, run))

    monkeypatch.setattr(server, "_run_local_login_background", _record)
    return server.create_app(db_path=seeded_db[0], blob_dir=seeded_db[1]), runs


def _scan_count(db_path: Path) -> int:
    with connect(db_path) as conn:
        return int(conn.execute("SELECT COUNT(*) FROM scans").fetchone()[0])


def test_a_sign_in_report_opens_the_sign_in_window_and_then_continues(
    seeded_db: tuple[Path, Path, int],
    monkeypatch: pytest.MonkeyPatch,
    no_crawl: list[Any],
    fake_sign_in: Any,
) -> None:
    """The developer's request, 2026-12-22. Until then such a report could not
    be continued: its signed-in browser had closed."""
    db_path = seeded_db[0]
    scan_id = _interrupted(db_path, waiting=False, config={"resumable": False})
    _missed(db_path, scan_id)
    app, runs = _sign_in_app(seeded_db, monkeypatch)
    reports = _scan_count(db_path)
    with local_client(app) as client:
        assert client.get(f"/api/scans/{scan_id}").json()["continuing"]["site_sign_in"] is True
        opened = client.post(
            f"/api/scans/{scan_id}/continue", headers=LOCAL_ORIGIN, json={"max_pages": 7}
        )
        assert opened.status_code == 202, opened.text
        state = opened.json()["local_sign_in"]
        assert state["continues_report"] == scan_id
        # Nothing starts, and the report stays as it is, until the person says
        # that they are signed in.
        assert runs == []
        with connect(db_path) as conn:
            status = conn.execute("SELECT status FROM scans WHERE id = ?", (scan_id,)).fetchone()
        assert status[0] == "interrupted"
        wait_for_sign_in(client, state["sign_in_id"])
        # Pressed again: the same window, not a second one.
        again = client.post(f"/api/scans/{scan_id}/continue", headers=LOCAL_ORIGIN)
        assert again.status_code == 202, again.text
        assert again.json()["local_sign_in"]["sign_in_id"] == state["sign_in_id"]
        assert len(fake_sign_in.instances) == 1

        started = start_sign_in_scan(client, state["sign_in_id"])

        assert started.status_code == 201, started.text
        assert (started.json()["scan_id"], started.json()["continued"]) == (scan_id, True)
    assert _scan_count(db_path) == reports
    ((config, run),) = runs
    assert (config.scan_id, config.max_pages) == (scan_id, 7)
    # Still a report made with a sign-in, in the signed-in browser only.
    assert (config.resumable, config.browser_only) == (False, True)
    assert config.documents_signed_in is True
    assert run.continued is True
    assert no_crawl == []


@pytest.mark.parametrize(
    "addresses, says",
    [
        ((), "Axcess could not find continue.example.test. Check the address"),
        (("10.0.0.5",), "must start with https:// and be a public website's"),
    ],
    ids=["nobody-knows-the-name", "private-network"],
)
def test_a_sign_in_at_an_address_that_cannot_be_used_says_why(
    seeded_db: tuple[Path, Path, int],
    monkeypatch: pytest.MonkeyPatch,
    addresses: tuple[str, ...],
    says: str,
) -> None:
    """A new sign-in scan and Continue scan both ended in an error 500 (2027-01-01):
    the real session looks the address up before it opens a window."""
    from audit.protected import egress

    monkeypatch.setattr(egress, "_resolve_hostname", lambda _host: addresses)
    scan_id = _interrupted(seeded_db[0], waiting=True, config={"resumable": False})
    app, runs = _sign_in_app(seeded_db, monkeypatch)
    new_scan = {
        "seed_url": "https://continue.example.test/",
        "authorization_acknowledged": True,
    }
    with local_client(app) as client:
        for path, body in (
            ("/api/local-login-scans", new_scan),
            (f"/api/scans/{scan_id}/continue", None),
        ):
            refused = client.post(path, headers=LOCAL_ORIGIN, json=body)
            assert refused.status_code == 422, refused.text
            assert says in refused.json()["error"]
            assert refused.json()["fields"] == ["url"]
        # Nothing is left waiting, so the next address can be tried at once.
        assert client.get("/api/local-sign-ins/current").json()["sign_in"] is None
    assert runs == []


def test_a_deleted_report_is_not_continued_after_the_sign_in(
    seeded_db: tuple[Path, Path, int],
    monkeypatch: pytest.MonkeyPatch,
    fake_sign_in: Any,
) -> None:
    scan_id = _interrupted(seeded_db[0], waiting=True, config={"resumable": False})
    app, runs = _sign_in_app(seeded_db, monkeypatch)
    with local_client(app) as client:
        opened = client.post(f"/api/scans/{scan_id}/continue", headers=LOCAL_ORIGIN)
        sign_in_id = opened.json()["local_sign_in"]["sign_in_id"]
        wait_for_sign_in(client, sign_in_id)
        with connect(seeded_db[0]) as conn:
            conn.execute("DELETE FROM scans WHERE id = ?", (scan_id,))
            conn.commit()
        refused = start_sign_in_scan(client, sign_in_id)
    assert refused.status_code == 409
    assert runs == []
    assert fake_sign_in.instances[0].closed


def test_only_this_computer_may_open_the_sign_in_window(
    client: TestClient, seeded_db: tuple[Path, Path, int], no_crawl: list[Any]
) -> None:
    scan_id = _interrupted(seeded_db[0], waiting=True, config={"resumable": False})
    assert client.post(f"/api/scans/{scan_id}/continue").status_code == 403
    assert no_crawl == []
