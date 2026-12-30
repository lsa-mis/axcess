"""
0061: put the elements of the reports there are in the tables of 0060.

In Python: SQLite would sort every occurrence with its page code to find which
are one element. This reads idx_a11y_issue_list (0059) in its own order and
remembers a short digest of each element.

What counts as one element is `_element_identity` in audit/web/issues.py, and
what is about the whole page is the same words as in 0062.
"""

import hashlib
from typing import Any

from yoyo import step

__depends__ = {"0060_report_elements"}

_ALONE = """
    target_hash = ''
    OR lower(trim(target_selector, char(9, 10, 11, 12, 13, 32)))
       IN ('', 'html', 'body', 'head', ':root', '(unknown)')
    OR CASE WHEN target_selector GLOB '{*' AND json_valid(target_selector)
            THEN COALESCE(json_extract(target_selector, '$.type') = 'document', 0)
              OR COALESCE(json_extract(target_selector, '$.path')
                          IN ('/html[1]', '/html[1]/body[1]', '/html[1]/head[1]'), 0)
            ELSE 0 END
"""


def apply_step(conn: Any) -> None:
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM scans")
    for (scan_id,) in cursor.fetchall():
        _fill(conn, scan_id)


def _fill(conn: Any, scan_id: int) -> None:
    read, write = conn.cursor(), conn.cursor()
    read.execute("SELECT id, url_normalized FROM pages WHERE scan_id = ?", (scan_id,))
    urls = dict(read.fetchall())
    # (check, rule, outcome) -> [id, first address, first occurrence]
    issues: dict[tuple[str, str, str], list[Any]] = {}
    seen: set[bytes] = set()
    on_page: dict[int, list[int]] = {}  # issue -> [elements, repeats], of one page of one rule
    place: tuple[str, str, int] | None = None

    def page_done() -> None:
        write.executemany(
            "INSERT INTO report_issue_pages VALUES (?, ?, ?, ?)",
            [(issue, place and place[2], *counts) for issue, counts in on_page.items()],
        )
        on_page.clear()

    # Sorted by page, so the first one met of an element is its first. One page
    # has a rule and a target only once (the table's UNIQUE).
    read.execute(
        "SELECT pipeline, rule_id, page_id, id, engine_outcome, target_hash, target_selector, "  # noqa: S608, a fixed clause
        f"COALESCE(html_snippet, ''), status, COALESCE(revealed_by, '') <> '', ({_ALONE}) "
        "FROM page_a11y_findings WHERE scan_id = ? ORDER BY pipeline, rule_id, page_id",
        (scan_id,),
    )
    for pipeline, rule, page, finding, found, digest, selector, code, *rest in read:
        status, revealed, alone = rest
        if place != (pipeline, rule, page):
            page_done()
            place = (pipeline, rule, page)
        outcome = found if pipeline == "alfa" or found == "cant_tell" else ""
        issue = issues.get((pipeline, rule, outcome))
        if issue is None:
            write.execute(
                "INSERT INTO report_issues (scan_id, pipeline, rule_id, outcome, first_url, "
                "first_finding_id) VALUES (?, ?, ?, ?, '', 0)",
                (scan_id, pipeline, rule, outcome),
            )
            issue = issues[(pipeline, rule, outcome)] = [write.lastrowid, urls[page], finding]
        issue[1:] = min(issue[1:], [urls[page], finding])
        counts = on_page.setdefault(issue[0], [0, 0])
        text = "\0".join((str(issue[0]), digest, selector, code))
        element = hashlib.blake2b(text.encode("utf-8", "replace"), digest_size=16).digest()
        if not alone and element in seen:
            counts[1] += 1
            continue
        if not alone:
            seen.add(element)
        counts[0] += 1
        write.execute(
            "INSERT INTO report_elements (issue_id, target_hash, finding_id, page_id, page_url, "
            "status, revealed) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (issue[0], None if alone else digest, finding, page, urls[page], status, revealed),
        )
    page_done()
    write.executemany(
        "UPDATE report_issues SET first_url = ?, first_finding_id = ? WHERE id = ?",
        [(url, finding, issue) for issue, url, finding in issues.values()],
    )


def rollback_step(conn: Any) -> None:
    conn.cursor().execute("DELETE FROM report_issues")


steps = [step(apply_step, rollback_step)]
