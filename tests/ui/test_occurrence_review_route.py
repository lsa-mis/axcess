"""PUT /api/scans/{id}/pages/{page}/review: a person's review of one element.

And POST /api/scans/{id}/reviews/undo, which takes back what one of those did,
and GET /api/scans/{id}/pages/{page}/reviews, which reads them all.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from support.reviews import to_put_back
from support.rich_scan import dom_finding

from audit import occurrence_reviews
from audit.db.schema import connect
from audit.web import server

_MIGRATIONS = Path(__file__).resolve().parents[2] / "src/audit/db/migrations"


def _page_and_image(db_path: Path, scan_id: int) -> tuple[int, int]:
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT pi.page_id, pi.id FROM page_images pi JOIN pages p ON p.id = pi.page_id "
            "WHERE p.scan_id = ? ORDER BY pi.id LIMIT 1",
            (scan_id,),
        ).fetchone()
    finally:
        conn.close()
    return int(row[0]), int(row[1])


def _pages(db_path: Path, scan_id: int) -> list[int]:
    conn = connect(db_path)
    try:
        rows = conn.execute("SELECT id FROM pages WHERE scan_id = ? ORDER BY id", (scan_id,))
        return [int(row[0]) for row in rows]
    finally:
        conn.close()


def _add_finding(db_path: Path, scan_id: int, page_id: int, target: str = "p.muted") -> int:
    conn = connect(db_path)
    try:
        dom_finding(
            conn,
            scan_id=scan_id,
            page_id=page_id,
            rule_id="color-contrast",
            help_text="Elements must meet minimum color contrast",
            target=target,
            impact="serious",
            wcag_sc="1.4.3",
            wcag_level="AA",
        )
        conn.commit()
        return int(
            conn.execute(
                "SELECT id FROM page_a11y_findings WHERE scan_id = ? ORDER BY id DESC LIMIT 1",
                (scan_id,),
            ).fetchone()[0]
        )
    finally:
        conn.close()


def _another_report(db_path: Path) -> int:
    conn = connect(db_path)
    try:
        other = conn.execute(
            "INSERT INTO scans (seed_url, status, config_json) VALUES ('http://other.test/', "
            "'completed', '{}')"
        ).lastrowid
        conn.commit()
    finally:
        conn.close()
    assert other is not None
    return other


def _review(client: TestClient, scan_id: int, page_id: int, **body: Any) -> dict[str, Any]:
    resp = client.put(f"/api/scans/{scan_id}/pages/{page_id}/review", json=body)
    assert resp.status_code == 200, resp.text
    saved: dict[str, Any] = resp.json()
    return saved


def _reviews(client: TestClient, scan_id: int, page_id: int) -> dict[int, dict[str, Any] | None]:
    evidence = client.get(f"/api/scans/{scan_id}/pages/{page_id}").json()
    return {finding["id"]: finding["review"] for finding in evidence["a11y_findings"]}


def test_saves_a_review_and_the_inspector_reads_it_back(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    page_id, image_id = _page_and_image(db_path, scan_id)
    finding_id = _add_finding(db_path, scan_id, page_id)

    resp = client.put(
        f"/api/scans/{scan_id}/pages/{page_id}/review",
        json={
            "a11y_finding_ids": [finding_id],
            "page_image_ids": [image_id],
            "decision": "report",
            "notes": "  Grey text on white fails contrast. ",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["decision"] == "report"
    assert body["notes"] == "Grey text on white fails contrast."
    assert body["updated_at"]
    assert (body["title"], body["repeat_of"]) == ("", None)

    evidence = client.get(f"/api/scans/{scan_id}/pages/{page_id}").json()
    (finding,) = [f for f in evidence["a11y_findings"] if f["id"] == finding_id]
    assert finding["review"]["decision"] == "report"
    assert finding["review"]["id"] == body["id"]
    images = [i for i in evidence["image_occurrences"] if i["occurrence_id"] == image_id]
    assert images and images[0]["review"]["notes"] == body["notes"]


def test_a_pages_reviews_can_be_read_without_its_evidence(
    client: TestClient, seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page inspector asks for them again while it is open. The evidence has
    them too, and took up to 2.7 seconds on real pages with many images."""
    db_path, _, scan_id = seeded_db
    page_id, image_id = _page_and_image(db_path, scan_id)
    finding = _add_finding(db_path, scan_id, page_id)
    pages = f"/api/scans/{scan_id}/pages"
    url = f"{pages}/{page_id}/reviews"
    assert client.get(url).json() == {"reviews": []}
    answer = {"decision": "report", "notes": "Too pale."}
    named = {"a11y_finding_ids": [finding], "page_image_ids": [image_id]}
    saved = _review(client, scan_id, page_id, **named, **answer)
    assert len(saved["named"]) == 2
    assert client.get(url).json() == {"reviews": saved["named"]}

    # Only this page's, and only in its own report.
    elsewhere = next(one for one in _pages(db_path, scan_id) if one != page_id)
    assert client.get(f"{pages}/{elsewhere}/reviews").json() == {"reviews": []}
    for other in (_another_report(db_path), 99999):
        assert client.get(f"/api/scans/{other}/pages/{page_id}/reviews").status_code == 404
    monkeypatch.setattr(server, "_get_protected_scan_compat", lambda conn, scan_id: object())
    assert client.get(url).status_code == 403


def test_the_confirmed_problems_are_read_without_the_rest(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """The page inspector asks for them each time it lists them. The issue type's details
    take up to 3 seconds on a large report, and more when they had this list too."""
    db_path, _, scan_id = seeded_db
    page_id, _ = _page_and_image(db_path, scan_id)
    finding = _add_finding(db_path, scan_id, page_id)
    _review(client, scan_id, page_id, a11y_finding_ids=[finding], decision="report")

    def read(scan: int, issue_key: str = "axe:color-contrast") -> Any:
        return client.get(f"/api/scans/{scan}/confirmed-problems", params={"issue_key": issue_key})

    answer = read(scan_id).json()
    [problem] = answer["confirmed"]
    assert (problem["a11y_finding_ids"], problem["words"]) == ([finding], "Part of the page")
    assert answer["total_confirmed"] == 1
    details = client.get(f"/api/scans/{scan_id}/issues/axe:color-contrast").json()
    assert not details.keys() & answer.keys()

    # In parts, so no answer has more than 500, and all of them are in reach. The page
    # inspector asks for the first part, which starts with what its own page repeats.
    url = f"/api/scans/{scan_id}/confirmed-problems"
    later = _add_finding(db_path, scan_id, page_id, target="p.pale")
    _review(client, scan_id, page_id, a11y_finding_ids=[later], decision="report")
    about = next(one for one in _pages(db_path, scan_id) if one != page_id)
    repeat = {"decision": "repeat", "repeat_of": problem["review_id"]}
    menu = _add_finding(db_path, scan_id, about)
    _review(client, scan_id, about, a11y_finding_ids=[menu], **repeat)

    def part(**asked: int) -> list[int]:
        answer = client.get(url, params={"issue_key": "axe:color-contrast", **asked}).json()
        assert answer["total_confirmed"] == 2
        return [number for one in answer["confirmed"] for number in one["a11y_finding_ids"]]

    assert part() == [finding, later]
    assert [part(limit=1), part(limit=1, offset=1), part(offset=2)] == [[finding], [later], []]
    assert part(page_id=about, limit=1) == [finding]
    for outside in ({"limit": 0}, {"limit": 501}, {"offset": -1}):
        asked = {"issue_key": "axe:color-contrast", **outside}
        assert client.get(url, params=asked).status_code == 422

    # Only this issue type's, and only in its own report.
    nothing = {"confirmed": [], "total_confirmed": 0}
    assert read(scan_id, "axe:link-name").json() == nothing
    assert read(_another_report(db_path)).json() == nothing
    assert read(99999).status_code == 404


def test_the_answer_no_and_the_status_not_a_problem_are_one_fact(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """A person says it in the inspector or in a list, and reads it back in both."""
    db_path, _, scan_id = seeded_db
    page_id, _ = _page_and_image(db_path, scan_id)
    finding_id = _add_finding(db_path, scan_id, page_id)

    def stored() -> tuple[str, str | None]:
        evidence = client.get(f"/api/scans/{scan_id}/pages/{page_id}").json()
        (finding,) = [f for f in evidence["a11y_findings"] if f["id"] == finding_id]
        return finding["status"], (finding["review"] or {}).get("decision")

    # In the inspector, and then another answer.
    for decision, status in (("not_a_problem", "false_positive"), ("report", "new")):
        resp = client.put(
            f"/api/scans/{scan_id}/pages/{page_id}/review",
            json={"a11y_finding_ids": [finding_id], "decision": decision},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["decision"] == decision
        assert stored() == (status, decision)

    # In a list, one at a time and several at once.
    for url, named in (
        (f"/api/a11y-findings/{finding_id}/status", {}),
        ("/api/a11y-findings/bulk-status", {"finding_ids": [finding_id]}),
    ):
        said_no = {"status": "false_positive", "rationale": "The text is large.", **named}
        answer = client.post(url, json=said_no).json()
        assert (answer["status"], answer["updated"]) == ("false_positive", 1)
        assert stored() == ("false_positive", "not_a_problem")
        assert client.post(url, json={"status": "reviewing", **named}).status_code == 200
        assert stored() == ("reviewing", None)


def test_an_images_status_is_the_answer_on_each_page_it_is_on(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """The seeded banner is on both pages, and has one status for the two."""
    db_path, _, scan_id = seeded_db
    conn = connect(db_path)
    try:
        _, placement = _page_and_image(db_path, scan_id)
        finding_id, image_id = conn.execute(
            "SELECT f.id, f.image_id FROM findings f JOIN page_images pi "
            "ON pi.image_id = f.image_id WHERE f.scan_id = ? AND pi.id = ?",
            (scan_id, placement),
        ).fetchone()
        places = conn.execute(
            "SELECT page_id, id FROM page_images WHERE image_id = ? ORDER BY id", (image_id,)
        ).fetchall()
    finally:
        conn.close()
    assert len({row[0] for row in places}) == 2

    def answers() -> list[str | None]:
        found = []
        for page_id, occurrence in places:
            evidence = client.get(f"/api/scans/{scan_id}/pages/{page_id}").json()
            (image,) = [
                i for i in evidence["image_occurrences"] if i["occurrence_id"] == occurrence
            ]
            found.append((image["review"] or {}).get("decision"))
        return found

    for url, named in (
        (f"/api/findings/{finding_id}/status", {}),
        ("/api/findings/bulk-status", {"finding_ids": [finding_id]}),
    ):
        said_no = {"status": "false_positive", "rationale": "Decorative.", **named}
        assert client.post(url, json=said_no).status_code == 200
        assert answers() == ["not_a_problem", "not_a_problem"]
        assert client.post(url, json={"status": "new", **named}).status_code == 200
        assert answers() == [None, None]


def test_a_problem_its_title_and_its_repeats_on_two_pages(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """One "yes" with another element included, a repeat elsewhere, then a "no"."""
    db_path, _, scan_id = seeded_db
    home, about = _pages(db_path, scan_id)
    first, second = (_add_finding(db_path, scan_id, home, target) for target in ("#a", "#b"))
    menu = _add_finding(db_path, scan_id, about, "#a")

    problem = _review(
        client,
        scan_id,
        home,
        a11y_finding_ids=[first],
        decision="report",
        title=" Muted  text ",
        repeat_elements=[{"a11y_finding_ids": [second]}],
    )
    assert (problem["title"], problem["moved"]) == ("Muted text", [])
    # The notes are null where a save left them alone.
    nothing = {"decision": None, "title": "", "repeat_of": None, "notes": None}
    assert problem["changed"][1] == {
        "review_id": problem["changed"][1]["review_id"],
        "page_id": home,
        "a11y_finding_id": second,
        "page_image_id": None,
        "before": nothing,
        "after": {**nothing, "decision": "repeat", "repeat_of": problem["id"]},
        "answer_id": problem["changed"][1]["answer_id"],
        "status_change_id": None,
    }
    # The inspector names every review on the problem's element. Here that is one.
    repeat = {"decision": "repeat", "repeat_of": [problem["id"]]}
    _review(client, scan_id, about, a11y_finding_ids=[menu], **repeat)
    stored = _reviews(client, scan_id, home)[second]
    assert stored is not None and stored["repeat_of"] == problem["id"]

    # What the inspector offers for "a repeat of", whatever page it is on.
    offered = f"/api/scans/{scan_id}/confirmed-problems?issue_key=axe:color-contrast"
    [listed] = client.get(offered).json()["confirmed"]
    assert (listed["review_id"], listed["title"], listed["page_id"]) == (
        problem["id"],
        "Muted text",
        home,
    )
    assert listed["repeats"] == {str(home): 1, str(about): 1}

    # Not a problem after all: the answer says what went with it, on both pages.
    back = _review(client, scan_id, home, a11y_finding_ids=[first], decision="not_a_problem")
    assert [(one["page_id"], one["after"]["decision"]) for one in back["changed"]] == [
        (home, "not_a_problem"),
        (home, None),
        (about, None),
    ]
    assert back["moved"] == [{"decision": None, "repeat_of": None, "elements": 2}]
    assert client.get(offered).json()["confirmed"] == []
    stored = _reviews(client, scan_id, about)[menu]
    assert stored is not None and (stored["decision"], stored["repeat_of"]) == (None, None)


def test_an_undo_takes_back_one_save_and_no_newer_answer(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """It sends back each answer that the save said it had changed, on every page."""
    db_path, _, scan_id = seeded_db
    home, about = _pages(db_path, scan_id)
    first, second = (_add_finding(db_path, scan_id, home, target) for target in ("#a", "#b"))
    menu = _add_finding(db_path, scan_id, about, "#a")

    def answers() -> dict[int, tuple[str | None, int | None]]:
        return {
            occurrence: (review["decision"], review["repeat_of"])
            for page_id in (home, about)
            for occurrence, review in _reviews(client, scan_id, page_id).items()
            if review is not None
        }

    yes = {"decision": "report", "repeat_elements": [{"a11y_finding_ids": [second]}]}
    problem = _review(client, scan_id, home, a11y_finding_ids=[first], **yes)["id"]
    repeat = {"decision": "repeat", "repeat_of": problem}
    _review(client, scan_id, about, a11y_finding_ids=[menu], **repeat)
    before = answers()
    assert before == {
        first: ("report", None),
        second: ("repeat", problem),
        menu: ("repeat", problem),
    }

    saved = _review(client, scan_id, home, a11y_finding_ids=[first], decision="not_a_problem")
    assert answers() == {first: ("not_a_problem", None), second: (None, None), menu: (None, None)}
    # Another window answers one of them before the undo.
    _review(client, scan_id, about, a11y_finding_ids=[menu], decision="not_a_problem")
    undo = f"/api/scans/{scan_id}/reviews/undo"
    # Without an answer's ID nobody can tell it from a newer one that says the same.
    changed = to_put_back(saved["changed"])
    unnamed = [{**one, "answer_id": None} for one in changed]
    assert client.post(undo, json={"changed": unnamed}).status_code == 422
    resp = client.post(undo, json={"changed": changed})
    assert resp.status_code == 200, resp.text
    undone = resp.json()
    assert answers() == {**before, menu: ("not_a_problem", None)}
    assert [one["a11y_finding_id"] for one in undone["changed"]] == [first, second]
    assert [(one["a11y_finding_id"], one["decision"]) for one in undone["kept"]] == [
        (menu, "not_a_problem")
    ]


def test_an_undo_that_is_refused_says_why_and_changes_nothing(
    client: TestClient, seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path, _, scan_id = seeded_db
    page_id, _ = _page_and_image(db_path, scan_id)
    finding = _add_finding(db_path, scan_id, page_id)
    saved = _review(client, scan_id, page_id, a11y_finding_ids=[finding], decision="report")
    [change] = to_put_back(saved["changed"])
    undo = f"/api/scans/{scan_id}/reviews/undo"
    monkeypatch.setattr(occurrence_reviews, "MAX_STATUS_CHANGES", 2)
    many = [{**change, "review_id": number} for number in range(3)]
    for changed, reason in (
        ([], "There is nothing to undo."),
        (
            many,
            "One undo can change at most 2 answers, and this problem has too many repeats "
            "for that. Give some of them another answer first.",
        ),
    ):
        resp = client.post(undo, json={"changed": changed})
        assert (resp.status_code, resp.json()["detail"]) == (400, reason)
    unknown = {**change, "decision": "maybe"}
    for body in ({}, {"changed": [unknown]}, {"changed": [change], "sql": "1"}):
        assert client.post(undo, json=body).status_code == 422, body
    # The answer belongs to the first report, not to the second.
    for other in (_another_report(db_path), 99999):
        resp = client.post(f"/api/scans/{other}/reviews/undo", json={"changed": [change]})
        assert resp.status_code == 404
    with monkeypatch.context() as protected:
        protected.setattr(server, "_get_protected_scan_compat", lambda conn, scan_id: object())
        assert client.post(undo, json={"changed": [change]}).status_code == 403

    stored = _reviews(client, scan_id, page_id)[finding]
    assert stored is not None and stored["decision"] == "report"


def test_a_save_says_how_each_occurrence_is_stored_now(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """Also when nothing changed: another window, or the command, answered first."""
    db_path, _, scan_id = seeded_db
    page_id, image_id = _page_and_image(db_path, scan_id)
    first, second = (_add_finding(db_path, scan_id, page_id, one) for one in ("#a", "#b"))
    url = f"/api/scans/{scan_id}/pages/{page_id}/review"
    body = {
        "a11y_finding_ids": [first, second],
        "page_image_ids": [image_id],
        "decision": "report",
        "notes": "Too pale.",
    }
    saved = client.put(url, json=body).json()
    named = {(one["a11y_finding_id"], one["page_image_id"]): one for one in saved["named"]}
    assert set(named) == {(first, None), (second, None), (None, image_id)}
    assert len({one["id"] for one in named.values()}) == 3
    assert {(one["decision"], one["notes"]) for one in named.values()} == {("report", "Too pale.")}
    assert saved["id"] == named[(first, None)]["id"]
    assert len(saved["changed"]) == 3

    again = client.put(url, json=body).json()
    assert again["changed"] == []
    assert [one["id"] for one in again["named"]] == [one["id"] for one in saved["named"]]

    # So it does for one to include that has an answer by then, and keeps it.
    third = _add_finding(db_path, scan_id, page_id, "#c")
    body = {
        "a11y_finding_ids": [third],
        "decision": "report",
        "repeat_elements": [{"a11y_finding_ids": [first]}, {"page_image_ids": [image_id]}],
    }
    saved = client.put(url, json=body).json()
    assert [one["a11y_finding_id"] for one in saved["named"]] == [third]
    assert [
        (one["a11y_finding_id"], one["page_image_id"], one["decision"]) for one in saved["kept"]
    ] == [(first, None, "report"), (None, image_id, "report")]
    assert len(saved["changed"]) == 1


def test_a_repeat_must_name_a_problem_confirmed_in_its_own_report(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    home, _about = _pages(db_path, scan_id)
    first, second = (_add_finding(db_path, scan_id, home, target) for target in ("#a", "#b"))
    other = _another_report(db_path)
    conn = connect(db_path)
    page = conn.execute(
        "INSERT INTO pages (scan_id, url_normalized, status_code, render_mode) "
        "VALUES (?, 'http://other.test/', 200, 'js')",
        (other,),
    ).lastrowid
    conn.commit()
    conn.close()
    assert page is not None
    theirs = _add_finding(db_path, other, page)
    confirmed = client.put(
        f"/api/scans/{other}/pages/{page}/review",
        json={"a11y_finding_ids": [theirs], "decision": "report", "title": "Their secret"},
    ).json()

    url = f"/api/scans/{scan_id}/pages/{home}/review"
    for number in (confirmed["id"], 99999):
        resp = client.put(
            url, json={"a11y_finding_ids": [first], "decision": "repeat", "repeat_of": number}
        )
        assert resp.status_code == 400
        assert resp.json()["detail"] == "A repeat must be of a confirmed problem in this report."
    # A title is for a confirmed problem, and theirs is not listed here.
    resp = client.put(url, json={"a11y_finding_ids": [second], "title": "Menu"})
    assert resp.status_code == 400
    offered = f"/api/scans/{scan_id}/confirmed-problems?issue_key=axe:color-contrast"
    assert client.get(offered).json()["confirmed"] == []
    # An occurrence of their page cannot be included either.
    resp = client.put(
        url,
        json={
            "a11y_finding_ids": [first],
            "decision": "report",
            "repeat_elements": [{"a11y_finding_ids": [theirs]}],
        },
    )
    assert resp.status_code == 404
    evidence = client.get(f"/api/scans/{scan_id}/pages/{home}").json()
    assert all(finding["review"] is None for finding in evidence["a11y_findings"])


def test_a_database_that_is_behind_asks_for_its_migrations(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    """The table from before 0056 has no place for a title or a problem: say what to do.
    The answers that are in it show all the same."""
    db_path, _, scan_id = seeded_db
    page_id, image_id = _page_and_image(db_path, scan_id)
    answered = _add_finding(db_path, scan_id, page_id)
    _review(client, scan_id, page_id, a11y_finding_ids=[answered], decision="report")
    conn = connect(db_path)
    conn.executescript((_MIGRATIONS / "0056_repeat_groups.rollback.sql").read_text())
    conn.close()
    url = f"/api/scans/{scan_id}/pages/{page_id}/review"

    for body in (
        {"decision": "report"},
        {"decision": "repeat"},
        {"decision": "not_a_problem"},
        {"decision": None},
        {"notes": "Look again."},
    ):
        resp = client.put(url, json={"page_image_ids": [image_id], **body})
        assert resp.status_code == 503, body
        assert "Restart Axcess" in resp.json()["detail"]
    change = {
        "review_id": 1,
        "answer_id": "",
        "status_change_id": None,
        "decision": None,
        "repeat_of": None,
        "notes": None,
    }
    resp = client.post(f"/api/scans/{scan_id}/reviews/undo", json={"changed": [change]})
    assert resp.status_code == 503, resp.text
    assert "Restart Axcess" in resp.json()["detail"]
    # Nothing is half saved, and the page still opens.
    raw = sqlite3.connect(db_path)
    assert raw.execute("SELECT COUNT(*) FROM occurrence_reviews").fetchone()[0] == 1
    raw.close()
    review = _reviews(client, scan_id, page_id)[answered]
    assert review is not None and review["decision"] == "report"
    [alone] = client.get(f"/api/scans/{scan_id}/pages/{page_id}/reviews").json()["reviews"]
    assert (alone["a11y_finding_id"], alone["decision"]) == (answered, "report")
    offered = f"/api/scans/{scan_id}/confirmed-problems?issue_key=axe:color-contrast"
    assert client.get(offered).json()["total_confirmed"] == 1


def test_any_report_can_be_reviewed_finished_or_not(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    page_id, image_id = _page_and_image(db_path, scan_id)
    conn = connect(db_path)
    conn.execute("UPDATE scans SET status = 'interrupted' WHERE id = ?", (scan_id,))
    conn.commit()
    conn.close()

    resp = client.put(
        f"/api/scans/{scan_id}/pages/{page_id}/review",
        json={"page_image_ids": [image_id], "decision": None, "notes": "Check later."},
    )
    assert resp.status_code == 200, resp.text


def test_refuses_occurrences_from_another_report(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    page_id, image_id = _page_and_image(db_path, scan_id)
    other = _another_report(db_path)
    body = {"page_image_ids": [image_id], "decision": "report", "notes": ""}

    # The page belongs to the first report, not the second.
    assert client.put(f"/api/scans/{other}/pages/{page_id}/review", json=body).status_code == 404
    assert client.put(f"/api/scans/99999/pages/{page_id}/review", json=body).status_code == 404

    raw = sqlite3.connect(db_path)
    assert raw.execute("SELECT COUNT(*) FROM occurrence_reviews").fetchone()[0] == 0
    raw.close()


def test_rejects_requests_it_cannot_bound(
    client: TestClient, seeded_db: tuple[Path, Path, int]
) -> None:
    db_path, _, scan_id = seeded_db
    page_id, image_id = _page_and_image(db_path, scan_id)
    url = f"/api/scans/{scan_id}/pages/{page_id}/review"

    too_long = {"page_image_ids": [image_id], "decision": "report", "notes": "x" * 2001}
    assert client.put(url, json=too_long).status_code == 422
    long_title = {"page_image_ids": [image_id], "decision": "report", "title": "x" * 61}
    assert client.put(url, json=long_title).status_code == 422
    one, many = {"page_image_ids": [image_id], "decision": "repeat"}, list(range(501))
    for too_many in (
        {"repeat_of": many},
        {"repeat_elements": [{"a11y_finding_ids": [number]} for number in many]},
        {"repeat_elements": [{"a11y_finding_ids": many}]},
        {"repeat_elements": [{"page_image_ids": many}]},
    ):
        assert client.put(url, json={**one, **too_many}).status_code == 422
    # The bound is on all of them together too.
    halves = {"a11y_finding_ids": many[:250], "page_image_ids": many[250:]}
    resp = client.put(url, json={**one, "repeat_elements": [halves]})
    assert (resp.status_code, "at most 500 repeats" in resp.text) == (400, True)
    unknown_decision = {"page_image_ids": [image_id], "decision": "maybe", "notes": ""}
    assert client.put(url, json=unknown_decision).status_code == 422
    unknown_field = {"page_image_ids": [image_id], "decision": "report", "sql": "1"}
    assert client.put(url, json=unknown_field).status_code == 422
    nothing = {"decision": "report", "notes": ""}
    assert client.put(url, json=nothing).status_code == 400
    # Notes may be left out: the decision alone is saved, notes kept.
    decision_only = {"page_image_ids": [image_id], "decision": "repeat"}
    assert client.put(url, json=decision_only).status_code == 200
    # And the decision: null takes one back, and left out it is kept.
    notes_only = {"page_image_ids": [image_id], "notes": "Same logo."}
    saved = client.put(url, json=notes_only)
    assert saved.status_code == 200, saved.text
    assert (saved.json()["decision"], saved.json()["notes"]) == ("repeat", "Same logo.")
    assert client.put(url, json={**notes_only, "decision": None}).json()["decision"] is None
    assert client.put(url, json={"page_image_ids": [image_id]}).status_code == 400


def test_refuses_protected_reports(
    client: TestClient, seeded_db: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A protected report keeps only aliases; notes would be plaintext evidence."""
    db_path, _, scan_id = seeded_db
    page_id, image_id = _page_and_image(db_path, scan_id)
    monkeypatch.setattr(server, "_get_protected_scan_compat", lambda conn, scan_id: object())

    resp = client.put(
        f"/api/scans/{scan_id}/pages/{page_id}/review",
        json={"page_image_ids": [image_id], "decision": "report", "notes": ""},
    )
    assert resp.status_code == 403
