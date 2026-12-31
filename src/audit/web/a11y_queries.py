"""Read-side queries for the per-scan WCAG / axe view.

Kept as a separate module so the same shaping powers both the Jinja
template (`/scans/{id}/a11y`) and the SPA JSON endpoint
(`/api/scans/{id}/a11y`). Both surfaces need the same aggregate views;
duplicating the SQL between them would invite drift.

Three aggregation axes the UI cares about:

* **By WCAG SC**, "you're failing SC 1.4.3 on 47 pages." This is what
  the accessibility lead reports to stakeholders.
* **By rule**, "color-contrast accounts for 47 of those 50 failures
  on SC 1.4.3." This is what the developer fixing the bug needs.
* **By impact**, axe's own severity scale, useful for ordering effort.

The functions here all take a connection and a scan id, return plain
dicts, and never raise on an empty scan, the empty-state case is part
of the contract.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection
from functools import lru_cache
from operator import itemgetter
from typing import Any

from audit import click_paths
from audit.analyzer.alfa_evidence import normalize_finding

# Impact ordering, for sorting "worst first", axe doesn't always set
# impact (best-practice rules and a few WCAG rules leave it None), so
# None ranks last.
_IMPACT_RANK = {"critical": 0, "serious": 1, "moderate": 2, "minor": 3, None: 4}

#: The suffix on an axe issue key whose occurrences axe could not decide
#: ("needs review", axe's ``incomplete``): ``axe:color-contrast:cant_tell``.
#: An axe failure keeps the bare ``axe:<rule>`` key it always had.
AXE_CANT_TELL_SUFFIX = ":cant_tell"


def outcome_group(pipeline: str, engine_outcome: str) -> str | None:
    """Which of its rule's groups an occurrence is in: most rules have one.

    Non-Alfa pipelines keep their established per-rule grouping. Alfa's two
    outcome types have materially different evidentiary meaning and therefore
    may never share a group or a list of bulk-action ids. The same holds for
    axe's "needs review" (cant_tell) rows; an axe failure keeps ``None`` so its
    group, and its ``axe:<rule>`` issue key, are what they were.
    """
    if pipeline == "alfa":
        return engine_outcome
    return "cant_tell" if engine_outcome == "cant_tell" else None


def issue_key(pipeline: str, rule_id: str, outcome: str | None) -> str:
    """The Issues key of a result's issue type.

    ``outcome`` is the engine's, or that of its group (:func:`outcome_group`).
    """
    if pipeline == "semantic":
        return f"semantic:{rule_id.removeprefix('semantic:')}"
    if pipeline == "alfa":
        return f"alfa:{rule_id}:{outcome or 'failed'}"
    if pipeline == "axe" and outcome == "cant_tell":
        return f"axe:{rule_id}{AXE_CANT_TELL_SUFFIX}"
    return f"{pipeline}:{rule_id}"


def coverage(conn: sqlite3.Connection, scan_id: int) -> dict[str, int]:
    """Top-line counts for the per-scan header card."""
    row = conn.execute(
        "SELECT axe_pages_scanned, axe_violations_total, alfa_pages_scanned, "
        "alfa_failed_total, alfa_cant_tell_total FROM scans WHERE id = ?",
        (scan_id,),
    ).fetchone()
    if row is None:
        return {
            "axe_pages_scanned": 0,
            "axe_violations_total": 0,
            "alfa_pages_scanned": 0,
            "alfa_failed_total": 0,
            "alfa_cant_tell_total": 0,
            "pages_total": 0,
        }
    pages_total = int(
        conn.execute("SELECT COUNT(*) AS n FROM pages WHERE scan_id = ?", (scan_id,)).fetchone()[
            "n"
        ]
    )
    return {
        "axe_pages_scanned": int(row["axe_pages_scanned"] or 0),
        "axe_violations_total": int(row["axe_violations_total"] or 0),
        "alfa_pages_scanned": int(row["alfa_pages_scanned"] or 0),
        "alfa_failed_total": int(row["alfa_failed_total"] or 0),
        "alfa_cant_tell_total": int(row["alfa_cant_tell_total"] or 0),
        "pages_total": pages_total,
    }


def by_level(conn: sqlite3.Connection, scan_id: int) -> dict[str, int]:
    """Violation counts grouped by WCAG conformance level.

    Best-practice findings (axe-coined rules with no SC mapping) land
    under the ``"best_practice"`` key, they're worth surfacing but
    they're not a WCAG fail in the strict sense.
    """
    out = {"A": 0, "AA": 0, "AAA": 0, "best_practice": 0}
    rows = conn.execute(
        """
        SELECT wcag_level, COUNT(*) AS n
          FROM page_a11y_findings
         WHERE scan_id = ?
         GROUP BY wcag_level
        """,
        (scan_id,),
    ).fetchall()
    for row in rows:
        level = row["wcag_level"]
        key = level if level in {"A", "AA", "AAA"} else "best_practice"
        out[key] = out.get(key, 0) + int(row["n"])
    return out


def by_impact(conn: sqlite3.Connection, scan_id: int) -> dict[str, int]:
    """Violation counts grouped by axe's own impact scale."""
    out = {"critical": 0, "serious": 0, "moderate": 0, "minor": 0}
    rows = conn.execute(
        """
        SELECT impact, COUNT(*) AS n
          FROM page_a11y_findings
         WHERE scan_id = ?
         GROUP BY impact
        """,
        (scan_id,),
    ).fetchall()
    for row in rows:
        key = row["impact"] or "unspecified"
        out[key] = out.get(key, 0) + int(row["n"])
    return out


def by_sc(conn: sqlite3.Connection, scan_id: int) -> list[dict[str, Any]]:
    """One row per WCAG SC, with per-rule breakdown nested inside.

    The shape:

        [
            {
                "wcag_sc": "1.4.3",
                "wcag_level": "AA",
                "violation_count": 47,
                "page_count": 12,
                "worst_impact": "serious",
                "rules": [
                    {"rule_id": "color-contrast", "impact": "serious",
                     "help": "...", "help_url": "...",
                     "violation_count": 47, "page_count": 12},
                    ...
                ],
            },
            ...
        ]

    Findings tagged ``best_practice`` (no SC) collapse under a single
    entry with ``wcag_sc = None`` so the UI can render them in a
    distinct section.
    """
    rule_rows = conn.execute(
        """
        SELECT pipeline, wcag_sc, wcag_level, rule_id, impact, help, help_url,
               COUNT(*) AS violation_count,
               COUNT(DISTINCT page_id) AS page_count
          FROM page_a11y_findings
         WHERE scan_id = ?
         GROUP BY pipeline, wcag_sc, wcag_level, rule_id, impact, help, help_url
        """,
        (scan_id,),
    ).fetchall()

    # Group rule rows under their SC. Sort SCs by their numeric tuple so
    # 1.4.11 follows 1.4.3 instead of preceding it (string sort would
    # mis-order them as 1.4.10 < 1.4.11 < 1.4.3).
    by_sc_dict: dict[str | None, dict[str, Any]] = {}
    for r in rule_rows:
        sc = r["wcag_sc"]
        entry = by_sc_dict.setdefault(
            sc,
            {
                "wcag_sc": sc,
                "wcag_level": r["wcag_level"],
                "violation_count": 0,
                "page_count_set": set(),
                "worst_impact_rank": _IMPACT_RANK[None],
                "worst_impact": None,
                "rules": [],
            },
        )
        entry["violation_count"] += int(r["violation_count"])
        # We can't sum page_count across rules, same page may fail two
        # rules under the same SC. Re-query for the SC's unique page count.
        impact = r["impact"]
        rank = _IMPACT_RANK.get(impact, _IMPACT_RANK[None])
        if rank < entry["worst_impact_rank"]:
            entry["worst_impact_rank"] = rank
            entry["worst_impact"] = impact
        entry["rules"].append(
            {
                "rule_id": r["rule_id"],
                "pipeline": r["pipeline"],
                "impact": impact,
                "help": r["help"],
                "help_url": r["help_url"],
                "violation_count": int(r["violation_count"]),
                "page_count": int(r["page_count"]),
            }
        )

    # Fill in each SC's true unique page count. These cannot be summed from
    # the per-rule counts above: one page can fail two rules under the same
    # SC and would be counted twice.
    #
    # One grouped query for every SC rather than one query per SC. The
    # per-SC version ran ~40 extra scans to answer a question a single
    # GROUP BY answers, on an endpoint the report opens with.
    page_counts = {
        row["wcag_sc"]: int(row["n"])
        for row in conn.execute(
            """
            SELECT wcag_sc, COUNT(DISTINCT page_id) AS n
              FROM page_a11y_findings
             WHERE scan_id = ?
             GROUP BY wcag_sc
            """,
            (scan_id,),
        ).fetchall()
    }
    for sc, entry in by_sc_dict.items():
        # `sc` may be None, which GROUP BY keys as NULL and sqlite3 returns
        # as None, so the lookup matches the `IS` comparison this replaced.
        entry["page_count"] = page_counts.get(sc, 0)
        # Sort rules within the SC: worst impact first, then page count.
        entry["rules"].sort(key=lambda x: (_IMPACT_RANK.get(x["impact"], 4), -x["page_count"]))
        entry.pop("page_count_set", None)
        entry.pop("worst_impact_rank", None)

    return sorted(by_sc_dict.values(), key=lambda x: _sc_sort_key(x["wcag_sc"]))


def _sc_sort_key(sc: str | None) -> tuple[int, int, int, int]:
    """Numeric sort for SC strings; non-SC rules sort last."""
    if sc is None:
        return (99, 99, 99, 99)
    parts = sc.split(".")
    if len(parts) != 3:
        return (99, 99, 99, 0)
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]), 0)
    except ValueError:
        return (99, 99, 99, 0)


STATUSES: frozenset[str] = frozenset(
    {
        "new",
        "reviewing",
        "in_progress",
        "remediated",
        "accepted_risk",
        "false_positive",
    }
)


def findings_by_id(
    conn: sqlite3.Connection, scan_id: int, ids: tuple[int, ...]
) -> list[dict[str, Any]]:
    """The occurrences of this report that ``ids`` names, in that order.

    One page of a rule's table: :func:`ids_by_rule` gave the ids. An id
    that is not of this report is passed over. "+": by id, never the whole
    report (as in pages_queries._page_rows), which took 20 s for 50 rows.
    """
    rows = conn.execute(
        """
        SELECT a.id, a.pipeline, a.engine_outcome, a.target_selector, a.failure_summary,
               a.html_snippet, a.engine_evidence_json, a.status,
               p.id AS page_id, p.url_normalized AS page_url, p.title AS page_title
          FROM json_each(?) asked
          JOIN page_a11y_findings a ON a.id = asked.value AND +a.scan_id = ?
          JOIN pages p ON p.id = a.page_id
         ORDER BY asked.key
        """,
        (json.dumps(ids), scan_id),
    ).fetchall()
    return [normalize_finding(dict(r)) for r in rows]


#: The order of one criterion's list, as SQL. ``pipeline`` and ``id`` settle the
#: ties, which SQLite leaves to the index it happens to read: a list that is read
#: a page at a time must have each row exactly once.
_WORST_FIRST = """
            CASE a.impact
              WHEN 'critical' THEN 0
              WHEN 'serious' THEN 1
              WHEN 'moderate' THEN 2
              WHEN 'minor' THEN 3
              ELSE 4
            END,
            p.url_normalized, a.pipeline, a.id"""


def findings_for_sc(
    conn: sqlite3.Connection,
    scan_id: int,
    wcag_sc: str | None,
    *,
    status: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Drill-down list of individual violations for a single SC, a page at a time.

    Used by the detail view when the operator clicks into an SC heading.
    Joined to ``pages`` so each row carries the page URL.

    ``status`` filters by triage state, pass e.g. ``"new"`` to hide
    already-handled findings. ``None`` (the default) returns every
    status. An unrecognized status string is ignored rather than
    raising, so a stale URL with a bad ``status`` param still loads.
    """
    # Both `page_a11y_findings` and `pages` carry a `scan_id` column —
    # qualify the alias so the SQL doesn't go ambiguous after the JOIN.
    clauses: list[str] = ["a.scan_id = ?", _sc_clause(wcag_sc)]
    params: list[Any] = [scan_id, *([] if wcag_sc is None else [wcag_sc])]
    if status is not None and status in STATUSES:
        clauses.append("a.status = ?")
        params.append(status)
    where = " AND ".join(clauses)
    params.extend([limit, offset])
    # The f-string only interpolates `where` and the clicks' subquery, which
    # are themselves built from a fixed set of string literals, never from
    # caller input. Caller-supplied values (`scan_id`, `wcag_sc`, `status`,
    # `limit`, `offset`) all flow through parameter binding.
    sql = f"""
        SELECT a.id, a.pipeline, a.engine_outcome, a.rule_id, a.impact, a.help, a.help_url,
               a.target_selector, a.failure_summary, a.html_snippet, a.engine_evidence_json,
               a.status, a.wcag_sc, a.wcag_level, a.revealed_by,
               {click_paths.saved_sql(conn)} AS click_path,
               p.id AS page_id, p.url_normalized AS page_url,
               p.title AS page_title
          FROM page_a11y_findings a
          JOIN pages p ON p.id = a.page_id
         WHERE a.id IN (
               -- The ids first, then their rows. Sorting whole rows, page code
               -- included, took 0.57 seconds for the last of 36,127, not 0.07.
               SELECT a.id
                 FROM page_a11y_findings a
                 JOIN pages p ON p.id = a.page_id
                WHERE {where}
                ORDER BY {_WORST_FIRST}
                LIMIT ? OFFSET ?
               )
         ORDER BY {_WORST_FIRST}
        """  # noqa: S608
    findings = [normalize_finding(dict(r)) for r in conn.execute(sql, tuple(params))]
    for finding in findings:
        finding["click_path"] = click_paths.read(finding["click_path"])
    return findings


@lru_cache(maxsize=256)
def _read_alfa(
    outcome: str, summary: str | None, target: str, evidence: str | None
) -> dict[str, Any]:
    """What :func:`normalize_finding` makes of an Alfa occurrence, kept for repeats.

    Alfa stores the same evidence for a shared header or menu on every page,
    and reading it took a third of an issue list's time. In a report with
    55,439 Alfa occurrences, 33,350 repeat one of the 256 before them.
    """
    return normalize_finding(
        {
            "pipeline": "alfa",
            "engine_outcome": outcome,
            "failure_summary": summary,
            "target_selector": target,
            "engine_evidence_json": evidence,
        }
    )


def _normalized(finding: dict[str, Any]) -> dict[str, Any]:
    """:func:`normalize_finding`, reading Alfa evidence that repeats only once."""
    if finding["pipeline"] != "alfa":
        return finding
    return finding | _read_alfa(
        finding["engine_outcome"],
        finding["failure_summary"],
        finding["target_selector"],
        finding["engine_evidence_json"],
    )


def grouped_by_rule(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    status: str | None = None,
    rule: tuple[str, str] | None = None,
    pipelines: Collection[str] = (),
) -> list[dict[str, Any]]:
    """Per-rule rollup, the actionable WCAG cut.

    The :func:`by_sc` view groups by WCAG success criterion, which is
    the *reporting* axis ("we're failing 1.4.3 on 47 pages"). This view
    groups by axe ``rule_id``, which is the *fixing* axis: ``color-contrast``
    failing 800 times is usually one CSS class on one template; the
    operator wants to see one group of 800, not 800 separate rows.

    Alfa is deliberately one level narrower: ``failed`` and ``cant_tell``
    are separate outcome subgroups even when they share a rule id. A
    ``cantTell`` observation is an expert-review lead, not a failed ACT
    outcome, and combining the two would let a bulk action or confidence
    label from the failed subgroup silently apply to ambiguous evidence.

    Each group carries:

    * ``rule_id``, ``impact``, ``help``, ``help_url``, ``wcag_sc``,
      ``wcag_scs`` (every SC the rule maps to), ``wcag_level``
    * ``violation_count``, ``page_count``
    * ``status_breakdown`` (one bucket per triage status)
    * ``findings``, every individual violation row, page-joined,
      ready for bulk-status (:func:`ids_by_rule` has their ids alone)

    Ordered worst-impact-first, then largest page_count (most spread →
    biggest payoff for the fix).

    ``rule``, a pipeline and its rule id, reads that rule's rows only, and
    ``pipelines`` the rows of those checks only.
    """
    extra_clause = ""
    params: list[Any] = [scan_id]
    if status and status in STATUSES:
        extra_clause = " AND a.status = ?"
        params.append(status)
    if rule is not None:
        extra_clause += " AND a.pipeline = ? AND a.rule_id = ?"
        params.extend(rule)
    if pipelines:
        extra_clause += " AND a.pipeline IN (SELECT value FROM json_each(?))"
        params.append(json.dumps(sorted(pipelines)))

    rows = conn.execute(
        f"""
        SELECT a.id, a.pipeline, a.engine_outcome, a.rule_id, a.wcag_sc, a.wcag_scs, a.wcag_level,
               a.impact, a.help, a.help_url, a.status, a.target_selector,
               a.failure_summary, a.html_snippet, a.engine_evidence_json, a.revealed_by,
               a.screenshot_hash, a.target_hash, p.title AS page_title,
               p.id AS page_id, p.url_normalized AS page_url
          FROM page_a11y_findings a
          JOIN pages p ON p.id = a.page_id
         WHERE a.scan_id = ?{extra_clause}
        """,  # noqa: S608, extra_clause is built from fixed strings
        tuple(params),
    ).fetchall()
    # Not in the SQL: to sort, SQLite copies every row, evidence included.
    rows.sort(key=itemgetter("pipeline", "rule_id", "page_url", "id"))

    groups: dict[tuple[str, str, str | None], dict[str, Any]] = {}
    for r in rows:
        rule_id = str(r["rule_id"])
        pipeline = str(r["pipeline"])
        raw_outcome = str(r["engine_outcome"] or "failed")
        group = outcome_group(pipeline, raw_outcome)
        key = (pipeline, rule_id, group)
        entry = groups.setdefault(
            key,
            {
                "rule_id": rule_id,
                "pipeline": pipeline,
                "outcome_group": group,
                "impact": r["impact"],
                "help": str(r["help"] or ""),
                "help_url": str(r["help_url"] or ""),
                "wcag_sc": r["wcag_sc"],
                "wcag_scs": r["wcag_scs"],
                "wcag_level": r["wcag_level"],
                "violation_count": 0,
                "page_count_set": set(),
                "status_breakdown": dict.fromkeys(STATUSES, 0),
                "engine_outcomes": {"failed": 0, "cant_tell": 0},
                "findings": [],
            },
        )
        entry["violation_count"] += 1
        entry["page_count_set"].add(int(r["page_id"]))
        entry["status_breakdown"][str(r["status"])] = (
            entry["status_breakdown"].get(str(r["status"]), 0) + 1
        )
        outcome = raw_outcome
        if outcome in entry["engine_outcomes"]:
            entry["engine_outcomes"][outcome] += 1
        entry["findings"].append(
            _normalized(
                {
                    "id": int(r["id"]),
                    "pipeline": pipeline,
                    "engine_outcome": r["engine_outcome"],
                    "page_id": int(r["page_id"]),
                    "page_url": str(r["page_url"]),
                    "page_title": r["page_title"],
                    "target_selector": str(r["target_selector"] or ""),
                    # The control operated to reach this state; NULL when the
                    # finding was present at page load.
                    "revealed_by": (str(r["revealed_by"]) if r["revealed_by"] else None),
                    "failure_summary": r["failure_summary"],
                    "html_snippet": r["html_snippet"],
                    # The (rule, target, markup) identity the crawler already
                    # dedupes on within a page. Equal hashes on two pages are
                    # the same element, which the Issues view reports once.
                    "target_hash": str(r["target_hash"] or ""),
                    "engine_evidence_json": r["engine_evidence_json"],
                    "status": str(r["status"]),
                    # Blob hash of the scan-time screenshot with the detected
                    # location marked, the inline evidence the Issues view
                    # expands, so the reviewer never has to leave the list.
                    "screenshot_hash": (
                        str(r["screenshot_hash"]) if r["screenshot_hash"] else None
                    ),
                }
            )
        )

    out: list[dict[str, Any]] = []
    for entry in groups.values():
        entry["page_count"] = len(entry.pop("page_count_set"))
        out.append(entry)

    return worst_first(out)


def ids_by_rule(
    conn: sqlite3.Connection, scan_id: int, *, status: str | None = None
) -> list[dict[str, Any]]:
    """The groups of :func:`grouped_by_rule` with ``finding_ids``, not ``findings``.

    For the rules view, which reads the rows it shows with :func:`findings_by_id`.
    With every row, a report of 145,258 occurrences was 193 MB (2026-12-24). With
    every rule's text beside each id, one of 555,671 took over 1 GB of memory
    (2026-12-30), so a group's text is read once, from its first occurrence.
    """
    place = {
        int(page_id): number
        for number, (page_id,) in enumerate(
            conn.execute(
                "SELECT id FROM pages WHERE scan_id = ? ORDER BY url_normalized", (scan_id,)
            )
        )
    }
    only = " AND status = ?" if status in STATUSES else ""
    found: dict[tuple[str, str, str | None], dict[str, Any]] = {}
    for finding_id, page_id, pipeline, rule_id, outcome, state in conn.execute(
        "SELECT id, page_id, pipeline, rule_id, COALESCE(engine_outcome, 'failed'), status "  # noqa: S608, a fixed string
        f"FROM page_a11y_findings WHERE scan_id = ?{only}",
        (scan_id, status) if only else (scan_id,),
    ):
        entry = found.setdefault(
            (pipeline, rule_id, outcome_group(pipeline, outcome)),
            {
                "rows": [],
                "status": dict.fromkeys(STATUSES, 0),
                "outcomes": {"failed": 0, "cant_tell": 0},
            },
        )
        entry["rows"].append((place[page_id], finding_id))
        entry["status"][state] = entry["status"].get(state, 0) + 1
        if outcome in entry["outcomes"]:
            entry["outcomes"][outcome] += 1
    for entry in found.values():
        entry["rows"].sort()
    groups = []
    for (pipeline, rule_id, group), entry in sorted(
        found.items(), key=lambda item: (item[0][0], item[0][1], item[1]["rows"][0])
    ):
        rows = entry["rows"]
        text = conn.execute(
            "SELECT impact, help, help_url, wcag_sc, wcag_scs, wcag_level "
            "FROM page_a11y_findings WHERE id = ?",
            (rows[0][1],),
        ).fetchone()
        groups.append(
            {
                "rule_id": rule_id,
                "pipeline": pipeline,
                "outcome_group": group,
                "impact": text["impact"],
                "help": str(text["help"] or ""),
                "help_url": str(text["help_url"] or ""),
                "wcag_sc": text["wcag_sc"],
                "wcag_scs": text["wcag_scs"],
                "wcag_level": text["wcag_level"],
                "violation_count": len(rows),
                "status_breakdown": entry["status"],
                "engine_outcomes": entry["outcomes"],
                "finding_ids": [finding_id for _, finding_id in rows],
                "page_count": len({page for page, _ in rows}),
            }
        )
    return worst_first(groups)


def worst_first(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Worst impact first, then the most pages."""
    return sorted(
        groups,
        key=lambda g: (
            _IMPACT_RANK.get(g["impact"], 4),
            -g["page_count"],
            g["rule_id"],
            0 if g["outcome_group"] == "failed" else 1,
        ),
    )


def _sc_clause(wcag_sc: str | None) -> str:
    """The one criterion's rows: ``None`` is best practice (no criterion).

    Shared by the drill-down list and its status counts, so the two always
    count the same rows. Its one parameter, when there is one, is ``wcag_sc``.
    """
    return "a.wcag_sc IS NULL" if wcag_sc is None else "a.wcag_sc = ?"


def by_status(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    one_sc: bool = False,
    wcag_sc: str | None = None,
) -> dict[str, int]:
    """Violation counts grouped by triage status, for the filter bar.

    With ``one_sc``, only the rows of one criterion (``wcag_sc``, or best
    practice when it is ``None``), as ``findings_for_sc`` lists them. The
    status filter on one criterion showed the whole report's counts until
    2026-12-09: "Reviewing 30" led to 8 occurrences.
    """
    out: dict[str, int] = dict.fromkeys(STATUSES, 0)
    where = "a.scan_id = ?"
    params: list[Any] = [scan_id]
    if one_sc:
        where += " AND " + _sc_clause(wcag_sc)
        params += [] if wcag_sc is None else [wcag_sc]
    # Only `where`, built from the fixed strings above, is put in the SQL.
    rows = conn.execute(
        f"""
        SELECT a.status, COUNT(*) AS n
          FROM page_a11y_findings a
         WHERE {where}
         GROUP BY a.status
        """,  # noqa: S608
        tuple(params),
    ).fetchall()
    for row in rows:
        out[row["status"]] = int(row["n"])
    return out
