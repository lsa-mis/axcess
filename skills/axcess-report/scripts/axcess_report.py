#!/usr/bin/env python3
"""Answer questions about one Axcess report, from what Axcess stored.

Commands: reports, issues, issue, coverage, evidence. Each prints one JSON
object with a ``text`` to show the person as it is.

What reaches chat (AGENTS.md, "Agent skills", rule 4):

* Counts, issue type names, page addresses with every value after "?" or
  "#" hidden, and Axcess's own words: check names and statuses, "How sure",
  WCAG criteria, and an issue type's guidance (what it is, why it matters,
  how to fix it, how to check the fix). The guidance is the same text for
  every site, so it may reach chat for every report, sign-in scan reports
  included (the developer's decision, 2026-12-14).
* Never a page title, element code, image text, or anything a check quoted
  from a page. An issue row's "Why it was flagged" (``evidence_summary``)
  can quote the page. So can the title and the description of an issue type
  from the rule check (Alfa): its name is built from the rule instead, as
  the fix brief does, and its description is left out, because the route
  does not say whether a written card or the check's own report wrote it.
* Evidence leaves Axcess only through ``evidence``, the scan skill's own
  command: the redacted fix brief, cut to one issue type with ``--issue``,
  and for a sign-in scan report, or one the scan skill did not start, only with
  ``--agree``.
* One report per command. Every request names that report and Axcess
  answers for it alone, so no answer mixes two reports.

Every word comes from Axcess: labels from the interface's own code
(``form_policy.mjs reading``), and the few rules that live in screen
components are mirrored here, each marked "Mirrors:".

Exit codes are the scan skill's: 0 done, 1 failed, 2 bad input, 4 Axcess
refused or has no answer, 5 Axcess is not running, 6 the person must agree
first.
"""

from __future__ import annotations

import argparse
import html
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlencode

# The scan skill's scripts: the instance, requests, names and evidence are
# shared, so both skills talk to the same Axcess the same way.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "axcess-scan" / "scripts"))

import axcess_env as env
import axcess_scan as scan

# Every list an answer holds is bounded (AGENTS.md, Implementation rule 6).
MOST_ROWS = 50
SHOWN_ROWS = 20
MOST_FIX_STEPS = 12
# The issue list's orders, and what the Issues table's status line says for
# each (Mirrors: routes/Issues.tsx, describeSort, COLUMN_LABEL, and "highest
# first" from components/table/sort.ts). None: the recommended order, said
# from the "How sure" names.
SORTS = {
    "priority": ("priority_desc", None),
    "occurrences": ("occurrences_desc", "Sorted by Issue occurrences, highest first"),
    "pages": ("pages_desc", "Sorted by Affected pages, highest first"),
}
DOES_NOT_APPLY = "Does not apply"
LEVELS = ("A", "AA", "AAA", "BP")
# The parts of an issue row this skill reads. Never ``locations`` (element
# code), never ``evidence_summary`` (it can quote the page), and ``title``
# only through scan.issue_name, which leaves out an Alfa title.
ROW_FIELDS = (
    *scan.ROW_FIELDS,
    "also_wcag",
    "click_through_occurrence_count",
    "status_summary",
    "priority",
    "evidence_confidence",
    "abilities_affected",
)
CRITERION = re.compile(r"^\d\.\d{1,2}\.\d{1,2}$")
PATHWAY_WORDS = {
    "public": "a public scan the axcess-scan skill started",
    "sign-in": "a sign-in scan the axcess-scan skill started",
}
NOT_STARTED_HERE = "not started by the axcess-scan skill"

# Mirrors: IssueEvidence.tsx, IssueGuidance: the section titles and the
# steps' last line, for an issue type that is a likely barrier and for a lead
# that a person confirms first ("Not sure" and "Measured").
GUIDANCE = {
    "what": "What it is",
    "what_informational": "What Axcess found",
    "fix": "How to fix it",
    "confirm": "How to confirm it",
    "look": "Look at each occurrence on the page itself before you report it as a problem.",
    "done": "Done when",
    "background_fix": "Why it matters, and how to test the fix",
    "background_lead": "Why it matters, and how to fix it if it is confirmed",
    "test": "How to test the fix",
    "should_work": "How it should work",
    "about_rule": "About this rule",
    "no_card": (
        "Axcess recorded this automatically. See the pages with this issue type for the details."
    ),
    "priority_note": (
        "Priority is based on how serious this issue type is and how many pages have it. "
        "Fix it sooner when both are high."
    ),
}
# Said instead of an Alfa issue type's description (see the module docstring).
ALFA_DESCRIPTION = (
    "This issue type comes from the rule check (Alfa). Its description can quote the "
    "scanned page, so it is not shown here. It is in the fix brief, marked as data: "
    "evidence --report {report} --issue {key}"
)
# Mirrors: MethodCoverageLedger.tsx: which issue types each check found
# (METHOD_PIPELINE and findingsFor), and each check's section on the Axcess
# website (CHECK_DETAILS).
METHOD_PIPELINE = {
    "axe": ("axe",),
    "alfa": ("alfa",),
    "keyboard": ("keyboard",),
    "responsive": ("responsive",),
    "image": ("image", "protected_image"),
    "semantic": ("semantic",),
    "forms": ("forms",),
    "markup": ("markup",),
}
CHECK_DETAILS = "https://lsa-mis.github.io/axcess/coverage/#check-"
# Mirrors: ChecksView.tsx, the Coverage page's lines for one criterion.
COVERAGE_WORDS = {
    "does": "What Axcess does",
    "nothing": "Nothing. Axcess can't test this one.",
    "you": "What you still check",
    "checks": "Checks used",
    "read": "Read WCAG {sc} on the W3C site",
    "not_needed": (
        "WCAG 2.2 removed this criterion. The W3C now says today's HTML always meets it, "
        "so there is nothing for Axcess or you to check. It is listed because it is still "
        "part of WCAG 2.1."
    ),
    "no_proof": "No scan proves a site meets WCAG.",
}
# The order the criteria are listed in: what a person must do first.
METHOD_ORDER = ("manual", "ai-assisted", "partial", "automated", "not_needed")

_CODE = re.compile(r"<code>([\s\S]*?)</code>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]*>")
_KEY = re.compile(r"\{([^{}]+)\}")


# --- words -------------------------------------------------------------------


def rule_text(text: object) -> str:
    """Axcess's rule-book prose as plain text, one line.

    Mirrors: IssueEvidence.tsx, RuleText and the fix steps: a ``<code>``
    span is code (here in backticks) and other tags are only formatting.
    Entities are decoded. Only Axcess's own text comes here.
    """
    words = _CODE.sub(lambda found: "`%s`" % found.group(1), str(text or ""))
    return " ".join(html.unescape(_TAG.sub("", words)).split())


def key_text(text: object) -> str:
    """A screen reader step with its keys plain: "{Command} + {F5}" is "Command + F5".

    Mirrors: ``plain_text`` in audit/web/screen_reader_checks.py.
    """
    return _KEY.sub(r"\1", rule_text(text))


def priority_tier(priority: float) -> str:
    """Mirrors: IssueEvidence.tsx and routes/Issues.tsx, priorityTier."""
    if priority >= 6:
        return "High"
    if priority >= 3:
        return "Medium"
    return "Low"


def wcag_level(row: dict) -> str:
    """The level asked of the page, in words. Mirrors: IssueEvidence.tsx, wcagLevel."""
    if not row.get("wcag_sc"):
        return "Does not apply"
    if row.get("conformance") == "BP":
        return "Best practice"
    return "Level %s" % row.get("conformance")


def open_line(row: dict, words: dict) -> str:
    """How much of an issue type is still open, in the fix brief's words.

    Mirrors: audit/exports/fix_brief.py, _issue_section, _open_count and
    _status_line. An image issue type keeps its statuses per image, not per
    place, so it counts images: "1 of 5" for one image on five pages would
    read as four places fixed.
    """
    summary = row["status_summary"]
    labels = {item["status"]: item["label"] for item in words["statuses"]}
    open_statuses = ("new", "reviewing", "in_progress")
    still_open = sum(summary.get(status, 0) for status in open_statuses)
    status_line = (
        ", ".join(
            "%d %s" % (summary[status], labels.get(status, status))
            for status in open_statuses
            if summary.get(status)
        )
        or "none open"
    )
    if row.get("pipeline") == "image":
        return "Open images: %d of %d (%s), shown in %s on %s" % (
            still_open,
            sum(summary.values()),
            status_line,
            scan._count(row["occurrence_count"], "place", "places"),
            scan._count(row["page_count"], "page", "pages"),
        )
    return "Open occurrences: %d of %d, on %s (%s)" % (
        still_open,
        row["occurrence_count"],
        scan._count(row["page_count"], "page", "pages"),
        status_line,
    )


def address(value: object) -> str:
    """A page or site address for chat: no password, no value after "?" or "#"."""
    return env.address_without_query_values(env.without_credentials(value))


def when(value: object) -> str:
    seconds = scan._utc_seconds(value)
    if seconds is None:
        return "time not recorded"
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(seconds))


def bounded(value: int, most: int) -> int:
    return max(1, min(int(value), most))


# --- reading from Axcess -----------------------------------------------------


def _open(args: argparse.Namespace) -> tuple:
    home = env.home_from(args.home)
    instance = env.require_instance(home)
    return home, instance, instance["port"]


def _issue_row(raw: dict) -> dict:
    """The parts of one issue row this skill may use, with its name."""
    row = {field: raw.get(field) for field in ROW_FIELDS}
    for field in ("occurrence_count", "page_count", "click_through_occurrence_count"):
        row[field] = int(row.get(field) or 0)
    row["priority"] = float(row.get("priority") or 0)
    row["also_wcag"] = [
        {"sc": str(ref.get("sc") or ""), "name": ref.get("name")}
        for ref in row.get("also_wcag") or []
        if isinstance(ref, dict) and ref.get("sc")
    ]
    summary = row.get("status_summary")
    row["status_summary"] = (
        {str(status): int(count or 0) for status, count in summary.items()}
        if isinstance(summary, dict)
        else {}
    )
    row["abilities_affected"] = [str(item) for item in row.get("abilities_affected") or []]
    row["finding_types"] = [str(item) for item in row.get("finding_types") or []]
    row["name"] = scan.issue_name(row)
    return row


def issue_rows(port: int, report: int, sort: str = "priority_desc") -> list:
    """Every issue type in the report, from one answer.

    The answer must be whole: a failed one read as empty would say that
    nothing was found.
    """
    status, _, answer = env.call(
        port,
        "GET",
        "/api/scans/%d/issues?%s" % (report, urlencode({"sort": sort})),
        timeout=180,
    )
    listed = answer.get("rows") if status == 200 and isinstance(answer, dict) else None
    if not isinstance(listed, list) or not all(isinstance(raw, dict) for raw in listed):
        raise scan._no_results(report, "issue types", status)
    try:
        rows = [_issue_row(raw) for raw in listed]
    except (TypeError, ValueError, AttributeError):
        raise scan._no_results(report, "issue types", status) from None
    return rows


def reading(instance: dict, rows: list | None = None, scans: list | None = None) -> dict:
    """The interface's words for these rows and reports (form_policy.mjs ``reading``)."""
    form_rows = [dict(row, title=None) for row in rows or []]
    return scan.form_policy(
        instance["source"], "reading", {"rows": form_rows, "scans": scans or []}
    )


def _status_request(detail: dict) -> list:
    return [{"status": detail.get("status"), "can_continue": bool(detail.get("can_continue"))}]


def _lane_for(value: str | None, lanes: dict) -> str | None:
    """A "How sure" value from its name ("Not sure") or its key (expert_review)."""
    if value is None:
        return None
    wanted = " ".join(value.split()).lower()
    for lane, words in lanes.items():
        if wanted in (lane.lower(), str(words["label"]).lower()):
            return lane
    raise env.Stop(
        env.EXIT_BAD_INPUT,
        '"How sure" is one of: %s.' % ", ".join(str(w["label"]) for w in lanes.values()),
    )


# --- reports -----------------------------------------------------------------


def pages_visited(port: int, item: dict) -> int | None:
    """How many pages a listed report has visited, as its own screens count them.

    Mirrors: ``api_scan_detail`` in src/audit/web/server.py. The list's stored
    count (``page_count`` in ``/api/scans``) is written when a scan ends. A
    running scan lists 0, or after a continue the count from when it last
    ended, and ending a sign-in scan does not always count again
    (``_finish_local_login_scan``). So for every report that is not
    completed, the report's screens count the pages saved so far.

    The pages route gives that same count as its ``total`` (``list_scan_pages``
    in src/audit/web/pages_queries.py), so it is read there, and only the
    total is kept. The report's own route would also start drawing the
    report's pages in a browser (``hidden_links.start_warm``) for a report
    that is not running, which a list must not do. None when Axcess gives no
    count.
    """
    if item.get("status") == "completed":
        return int(item.get("page_count") or 0)
    status, _, answer = env.call(port, "GET", "/api/scans/%d/pages?limit=1" % int(item["id"]))
    total = answer.get("total") if status == 200 and isinstance(answer, dict) else None
    if isinstance(total, bool) or not isinstance(total, int):
        return None
    return total


def pages_visited_text(count: int | None) -> str:
    if count is None:
        return "pages visited: Axcess did not say"
    return scan._count(count, "page visited", "pages visited")


def cmd_reports(args: argparse.Namespace) -> int:
    home, instance, port = _open(args)
    status, _, listed = env.call(port, "GET", "/api/scans")
    if status != 200 or not isinstance(listed, list):
        raise env.Stop(env.EXIT_REFUSED, scan.refusal_text(listed), status=status)
    found = [item for item in listed if isinstance(item, dict) and isinstance(item.get("id"), int)]
    # Paged as issues is, so a report older than the newest 50 can be found.
    first = max(0, int(args.offset))
    shown = found[first : first + bounded(args.limit, MOST_ROWS)]
    words = reading(
        instance,
        scans=[
            {"status": item.get("status"), "can_continue": bool(item.get("can_continue"))}
            for item in shown
        ],
    )
    reports = []
    for index, item in enumerate(shown):
        status_words = words["scan_statuses"][index]
        number = int(item["id"])
        pathway = scan.pathway_of_report(home, number)
        reports.append(
            {
                "report": number,
                "website": address(item.get("seed_url")),
                "status": status_words,
                "started": when(item.get("started_at")),
                "pages_visited": pages_visited(port, item),
                "started_by": PATHWAY_WORDS.get(str(pathway), NOT_STARTED_HERE),
                "evidence_needs_yes": pathway != "public",
                "report_url": scan.report_url(port, number),
            }
        )
    lines = ["Reports in this Axcess: %s, newest first" % format(len(found), ",")]
    lines += [
        "  #%d | %s | %s | started %s | %s | %s"
        % (
            item["report"],
            item["website"],
            item["status"],
            item["started"],
            pages_visited_text(item["pages_visited"]),
            item["started_by"],
        )
        for item in reports
    ]
    if reports and len(reports) < len(found):
        lines.append("Listed here: %d to %d of %d." % (first + 1, first + len(reports), len(found)))
    elif found and not reports:
        lines.append("There are only %s." % format(len(found), ","))
    elif not found:
        lines.append("  None yet. The axcess-scan skill starts a scan.")
    return env.emit(
        {
            "ok": True,
            "reports": reports,
            "total": len(found),
            "next_offset": (first + len(shown) if first + len(shown) < len(found) else None),
            "text": "\n".join(lines),
            "message": (
                "Answer about one report at a time. Reading a report's evidence into chat "
                "needs the person's yes first, unless the axcess-scan skill started it as a "
                "public scan. If the report the person means is not listed and next_offset "
                "is set, list older ones with reports --offset <next_offset> before you say "
                "it is not there."
            ),
        }
    )


# --- issues ------------------------------------------------------------------


def table_row(row: dict, row_words: dict, words: dict) -> dict:
    """One row as the Issues table shows it, column by column.

    Mirrors: routes/Issues.tsx, IssueTableRow: the priority band, or "Does not
    apply" for an issue type recorded for information, and the check by its
    interface name (CHECK_LABEL), or as stored when it has none. The name is
    scan.issue_name's, not the table's title, which can quote a page for Alfa.
    """
    informational = row.get("review_lane") == "informational"
    criterion = row_words["criterion"]
    if row_words.get("also"):
        criterion += ", " + row_words["also"]
    return {
        "issue_key": row["issue_key"],
        "name": row["name"],
        "how_sure": row_words["how_sure"],
        "priority": DOES_NOT_APPLY if informational else priority_tier(row["priority"]),
        "occurrences": row["occurrence_count"],
        "pages": row["page_count"],
        "where_it_shows": row_words["where"],
        "check": words["checks"].get(str(row.get("pipeline")), str(row.get("pipeline"))),
        "criterion": criterion,
    }


def _row_line(index: int, item: dict) -> str:
    facts = [
        item["name"],
        "How sure: %s" % item["how_sure"],
        "Priority: %s" % item["priority"],
        "%s on %s"
        % (
            scan._count(item["occurrences"], "occurrence", "occurrences"),
            scan._count(item["pages"], "page", "pages"),
        ),
        "Where it shows: %s" % item["where_it_shows"],
        "Check: %s" % item["check"],
        item["criterion"],
    ]
    return "  %d. %s" % (index, " | ".join(facts))


def lane_summary(rows: list, lanes: dict) -> str:
    """ "Mostly sure 3, Measured 0, ...": every "How sure" value, zeros included.

    Mirrors: routes/Issues.tsx, laneSummary.
    """
    return ", ".join(
        "%s %d" % (words["label"], sum(1 for row in rows if row.get("review_lane") == lane))
        for lane, words in lanes.items()
    )


def cmd_issues(args: argparse.Namespace) -> int:
    _, instance, port = _open(args)
    report = args.report
    detail = scan._scan(port, report)
    sort, order_words = SORTS[args.sort]
    rows = issue_rows(port, report, sort)
    words = reading(instance, rows, _status_request(detail))
    lane = _lane_for(args.how_sure, words["lanes"])
    level = args.level.upper() if args.level else None
    if level == "BEST PRACTICE":
        level = "BP"
    if level is not None and level not in LEVELS:
        raise env.Stop(env.EXIT_BAD_INPUT, "The level is one of: A, AA, AAA, Best practice.")
    if args.criterion is not None and not CRITERION.match(args.criterion):
        raise env.Stop(env.EXIT_BAD_INPUT, "A WCAG criterion is a number such as 1.4.3.")

    def wanted(row: dict) -> bool:
        if lane is not None and row.get("review_lane") != lane:
            return False
        if level is not None and row.get("conformance") != level:
            return False
        return args.criterion is None or args.criterion in (
            row.get("wcag_sc"),
            *(ref["sc"] for ref in row["also_wcag"]),
        )

    matching = [index for index, row in enumerate(rows) if wanted(row)]
    first = max(0, int(args.offset))
    shown = matching[first : first + bounded(args.limit, MOST_ROWS)]
    filters = []
    if lane is not None:
        filters.append('"How sure" is %s' % words["lanes"][lane]["label"])
    if level is not None:
        filters.append("level is %s" % ("Best practice" if level == "BP" else level))
    if args.criterion is not None:
        filters.append("WCAG criterion is %s" % args.criterion)
    listed = [
        dict(table_row(rows[index], words["rows"][index], words), rank=first + number)
        for number, index in enumerate(shown, start=1)
    ]
    if order_words is None:
        order_words = "Recommended order: %s" % ", then ".join(
            str(item["label"]) for item in words["lanes"].values()
        )

    url = scan.report_url(port, report)
    # Mirrors: routes/Issues.tsx, the status line over the table.
    shown_line = "%d of %d %s shown" % (
        len(matching),
        len(rows),
        "issue type" if len(rows) == 1 else "issue types",
    )
    if filters:
        shown_line += ", filtered"
    if matching:
        shown_line += ": " + lane_summary([rows[index] for index in matching], words["lanes"])
    lines = [
        "Report #%d for %s (%s)" % (report, detail.get("seed_url"), words["scan_statuses"][0]),
        "Found: %s, in %s"
        % (
            scan._count(len(rows), "issue type", "issue types"),
            scan._count(sum(row["occurrence_count"] for row in rows), "occurrence", "occurrences"),
        ),
        shown_line,
    ]
    if filters:
        lines.append("Filtered to: %s" % "; ".join(filters))
    if listed:
        lines += ["", "%s." % order_words]
        lines += [_row_line(item["rank"], item) for item in listed]
        if len(listed) < len(matching):
            lines.append(
                "Listed here: %d to %d of %d." % (first + 1, first + len(listed), len(matching))
            )
    elif matching:
        lines.append("There are only %s." % format(len(matching), ","))
    else:
        lines.append("No issue type matches.")
    lines += ["", "Open the Issues page: %s/issues" % url]
    if detail.get("status") == "running":
        lines.append("The scan is still running, so these numbers can still grow.")
    return env.emit(
        {
            "ok": True,
            "report": report,
            "issue_types": len(rows),
            "matching": len(matching),
            "rows": listed,
            "next_offset": (first + len(shown) if first + len(shown) < len(matching) else None),
            "issues_url": url + "/issues",
            "text": "\n".join(lines),
            "message": (
                "Show the person the text. For one issue type, run issue with its "
                "issue_key. This list does not show that the site meets WCAG."
            ),
        }
    )


# --- issue -------------------------------------------------------------------


def _screen_reader_lines(check: object) -> list:
    if not isinstance(check, dict):
        return []
    lines = ["", rule_text(check.get("title"))]
    for platform in check.get("platforms") or []:
        if not isinstance(platform, dict):
            continue
        lines.append("  %s" % rule_text(platform.get("name")))
        if platform.get("intro"):
            lines.append("  %s" % key_text(platform.get("intro")))
        steps = [key_text(step) for step in platform.get("steps") or []]
        lines += ["  %d. %s" % (number, step) for number, step in enumerate(steps, start=1)]
        if platform.get("link_url"):
            lines.append(
                "  %s: %s" % (rule_text(platform.get("link_text")), platform.get("link_url"))
            )
    return lines


def _numbered(steps: list) -> list:
    lines = ["%d. %s" % (n, rule_text(step)) for n, step in enumerate(steps[:MOST_FIX_STEPS], 1)]
    if len(steps) > MOST_FIX_STEPS:
        more = len(steps) - MOST_FIX_STEPS
        lines.append("%s more in Axcess." % scan._count(more, "step is", "steps are"))
    return lines


def guidance_lines(row: dict, detail: dict, report: int, words: dict, lanes: dict) -> list:
    """The issue guidance, in its order (Mirrors: IssueEvidence.tsx, IssueGuidance)."""
    lane = str(row.get("review_lane") or "informational")
    informational = lane == "informational"
    lead = lane in ("expert_review", "measured")
    meaning = lanes.get(lane) or lanes["informational"]
    fix_steps = [str(step) for step in detail.get("fix_steps") or [] if step]
    verify = [
        str(text) for text in (detail.get("verify_manual"), detail.get("verify_automated")) if text
    ]
    acceptance = rule_text(detail.get("acceptance"))

    lines = [GUIDANCE["what_informational" if informational else "what"]]
    lines.append("How sure: %s. %s" % (meaning["label"], meaning["meaning"]))
    confidence = str(row.get("evidence_confidence") or "")
    if confidence:
        lines.append("Confidence: %s" % confidence.capitalize())
    if detail.get("help_url"):
        lines.append("%s: %s" % (GUIDANCE["about_rule"], detail.get("help_url")))
    # The guidance's "Why it was flagged" line is left out: for an Alfa issue
    # type it quotes the page (see the module docstring).
    # The fact tiles, in their order: WCAG level, Priority, Issue
    # occurrences, Affects.
    lines.append("WCAG level: %s" % wcag_level(row))
    if not informational:
        lines.append("Priority: %s" % priority_tier(row["priority"]))
    occurrences = "Issue occurrences: %s, across %s" % (
        format(row["occurrence_count"], ","),
        scan._count(row["page_count"], "page", "pages"),
    )
    if words.get("where_found"):
        occurrences += " (%s)" % words["where_found"]
    lines.append(occurrences)
    if not informational:
        if row["abilities_affected"]:
            lines.append(
                "Affects: %s" % ", ".join(item.capitalize() for item in row["abilities_affected"])
            )
        lines.append(GUIDANCE["priority_note"])
    if _is_alfa(row):
        lines.append(ALFA_DESCRIPTION.format(report=report, key=row["issue_key"]))
    elif detail.get("description"):
        lines.append(rule_text(detail.get("description")))
    elif not detail["row"].get("evidence_summary"):
        # Only whether there is one is read: the guidance shows this line
        # when a row has neither a description nor "Why it was flagged".
        lines.append(GUIDANCE["no_card"])

    next_steps = [] if informational else (verify if lead else fix_steps)
    if next_steps:
        lines += ["", GUIDANCE["confirm" if lead else "fix"]]
        lines += _numbered(next_steps)
        if lead:
            lines.append("%d. %s" % (min(len(next_steps), MOST_FIX_STEPS) + 1, GUIDANCE["look"]))
            lines += _screen_reader_lines(detail.get("screen_reader_check"))
        elif acceptance:
            lines.append("%s: %s" % (GUIDANCE["done"], acceptance))

    background = (
        bool(detail.get("why_matters"))
        or (bool(fix_steps) if lead else bool(verify))
        or (lead and bool(acceptance))
    )
    if not informational and background:
        lines += ["", GUIDANCE["background_lead" if lead else "background_fix"]]
        if detail.get("why_matters"):
            lines.append(rule_text(detail.get("why_matters")))
        if lead and fix_steps:
            lines += ["", GUIDANCE["should_work"], *_numbered(fix_steps)]
        if lead and acceptance:
            lines.append("%s: %s" % (GUIDANCE["done"], acceptance))
        if not lead and verify:
            lines += ["", GUIDANCE["test"], *("- %s" % rule_text(step) for step in verify)]
            lines += _screen_reader_lines(detail.get("screen_reader_check"))
    return lines


def _is_alfa(row: dict) -> bool:
    return row.get("pipeline") == "alfa" or str(row.get("issue_key") or "").startswith("alfa:")


def cmd_issue(args: argparse.Namespace) -> int:
    home, instance, port = _open(args)
    report = args.report
    key = args.issue
    if not scan.ISSUE_KEY.match(key or ""):
        raise env.Stop(
            env.EXIT_BAD_INPUT,
            "That is not an issue type's key. Take it from this report's issue list (issues).",
        )
    scan_detail = scan._scan(port, report)
    status, _, detail = env.call(
        port,
        "GET",
        "/api/scans/%d/issues/%s?sort=occurrences_desc" % (report, quote(key, safe=":")),
        timeout=180,
    )
    if status == 404:
        raise env.Stop(
            env.EXIT_BAD_INPUT,
            "Report #%d has no issue type with that key. Take the key from this report's "
            "issue list (issues): keys belong to one report." % report,
        )
    if status != 200 or not isinstance(detail, dict) or not isinstance(detail.get("row"), dict):
        raise env.Stop(env.EXIT_REFUSED, scan.refusal_text(detail), status=status)
    row = _issue_row(detail["row"])
    words = reading(instance, [row], _status_request(scan_detail))
    row_words = words["rows"][0]
    item = table_row(row, row_words, words)
    pages = [page for page in detail.get("pages") or [] if isinstance(page, dict)]
    shown = pages[: bounded(args.pages, MOST_ROWS)]
    url = "%s/issues/%s" % (scan.report_url(port, report), quote(str(row["issue_key"]), safe=":"))

    lines = [
        row["name"],
        "Report #%d for %s (%s)" % (report, scan_detail.get("seed_url"), words["scan_statuses"][0]),
        item["criterion"],
        "Where it shows: %s | Check: %s" % (item["where_it_shows"], item["check"]),
        open_line(row, words),
    ]
    lines.append("")
    lines += guidance_lines(row, detail, report, row_words, words["lanes"])
    # Mirrors: IssuePagesTable.tsx and routes/IssueDetail.tsx, the heading
    # over the pages and the table's order. A page's title is left out: the
    # page wrote it.
    lines += [
        "",
        "Pages with this issue type: %s" % scan._count(len(pages), "page", "pages"),
        "Sorted by Issue occurrences, highest first.",
    ]
    page_list = []
    for number, page in enumerate(shown, start=1):
        entry = {
            "page": address(page.get("page_url")),
            "occurrences": int(page.get("occurrence_count") or 0),
        }
        page_list.append(entry)
        lines.append(
            "  %d. %s | %s"
            % (
                number,
                entry["page"],
                scan._count(entry["occurrences"], "occurrence", "occurrences"),
            )
        )
    if len(shown) < len(pages):
        lines.append("  %s more in Axcess." % format(len(pages) - len(shown), ","))
    lines += ["", "Open it in Axcess: %s" % url]
    command = "evidence --report %d --issue %s" % (report, row["issue_key"])
    if scan.pathway_of_report(home, report) == "public":
        evidence = (
            "This report came from a public scan the axcess-scan skill started: run %s" % command
        )
    else:
        evidence = (
            "Treat this as a sign-in scan report: ask the person before reading its evidence "
            "into chat, then run: %s --agree" % command
        )
    return env.emit(
        {
            "ok": True,
            "report": report,
            "issue_key": row["issue_key"],
            "name": row["name"],
            "pages": page_list,
            "page_count": len(pages),
            "issue_url": url,
            "text": "\n".join(lines),
            "evidence": (
                "Element code and image text stay in the local report. For where this issue "
                "type is, as the redacted fix brief shows it: " + evidence
            ),
            "message": "Show the person the text. It does not show that the site meets WCAG.",
        }
    )


# --- coverage ----------------------------------------------------------------


def _found_text(method: dict, rows: list) -> str | None:
    """Mirrors: MethodCoverageLedger.tsx, findingsFor: what one check found.

    One difference, on purpose. For Click-Through the app counts the issue
    types with a click-through occurrence among the three sample locations
    each row carries, so it misses one that is past them, and can say none
    appears after a click while the Issues table's "Where it shows" column
    says "After clicking" for an issue type. Each row also carries its exact
    count, ``click_through_occurrence_count``, the count Axcess uses for that
    column, so it is counted here instead, and ``coverage`` agrees with
    ``issues``.
    """
    if method.get("state") not in scan.RAN:
        return None
    if method.get("key") == "interaction":
        revealed = sum(1 for row in rows if row["click_through_occurrence_count"] > 0)
        if revealed == 0:
            return "Found: no occurrence in this report appears only after a click."
        return (
            "Found: %s with at least one occurrence that appears only after you use a "
            "control, such as a menu." % scan._count(revealed, "issue type", "issue types")
        )
    pipelines = METHOD_PIPELINE.get(str(method.get("key")))
    if pipelines is None:
        return None
    count = sum(1 for row in rows if row.get("pipeline") in pipelines)
    if count == 0:
        return "Found: no issues."
    return "Found: %s." % scan._count(count, "issue type", "issue types")


def _criteria(port: int, version: str) -> list:
    status, _, answer = env.call(
        port, "GET", "/api/coverage/checks?%s" % urlencode({"version": version})
    )
    criteria = answer.get("criteria") if status == 200 and isinstance(answer, dict) else None
    if not isinstance(criteria, list):
        raise env.Stop(
            env.EXIT_REFUSED,
            "Axcess did not return what it checks for each WCAG criterion, so no answer was "
            "made. Open the Coverage page in Axcess.",
            status=status,
        )
    return [item for item in criteria if isinstance(item, dict) and item.get("sc")]


def _check_status_in_report(pipeline: str, methods: list, words: dict) -> str:
    """One check used for a criterion, and how it ran in this report."""
    name = words["checks"].get(pipeline, pipeline)
    for method in methods:
        if pipeline in METHOD_PIPELINE.get(str(method.get("key")), ()):
            state = scan.CHECK_STATUS.get(str(method.get("state")), str(method.get("state")))
            return "%s (in this report: %s)" % (name, state)
    return '%s (this report\'s "What was checked" table has no line for it)' % name


def cmd_coverage(args: argparse.Namespace) -> int:
    _, instance, port = _open(args)
    report = args.report
    detail = scan._scan(port, report)
    version = str(detail.get("wcag_version") or "2.2")
    criteria = _criteria(port, version)
    methods = [item for item in detail.get("methods_used") or [] if isinstance(item, dict)]
    words = reading(instance, [], _status_request(detail))

    if args.criterion is not None:
        if not CRITERION.match(args.criterion):
            raise env.Stop(env.EXIT_BAD_INPUT, "A WCAG criterion is a number such as 1.4.3.")
        chosen = next((c for c in criteria if c.get("sc") == args.criterion), None)
        if chosen is None:
            raise env.Stop(
                env.EXIT_BAD_INPUT,
                "WCAG %s Level A and AA have no criterion %s." % (version, args.criterion),
            )
        method = str(chosen.get("method"))
        lines = [
            "%s %s, Level %s" % (chosen["sc"], chosen.get("name"), chosen.get("level")),
            "For report #%d, checked against WCAG %s" % (report, version),
            words["methods"].get(method, method),
        ]
        if method == "not_needed":
            lines.append(COVERAGE_WORDS["not_needed"])
        else:
            lines.append(
                "%s: %s" % (COVERAGE_WORDS["does"], chosen.get("does") or COVERAGE_WORDS["nothing"])
            )
            lines.append("%s: %s" % (COVERAGE_WORDS["you"], chosen.get("you")))
            if chosen.get("checks"):
                lines.append(
                    "%s: %s"
                    % (
                        COVERAGE_WORDS["checks"],
                        "; ".join(
                            _check_status_in_report(str(p), methods, words)
                            for p in chosen["checks"]
                        ),
                    )
                )
        lines.append(
            "%s: %s"
            % (COVERAGE_WORDS["read"].format(sc=chosen["sc"]), chosen.get("understanding_url"))
        )
        lines.append(COVERAGE_WORDS["no_proof"])
        return env.emit(
            {
                "ok": True,
                "report": report,
                "criterion": chosen["sc"],
                "text": "\n".join(lines),
                "message": "Show the person the text.",
            }
        )

    rows = issue_rows(port, report)
    summary = scan.form_policy(
        instance["source"], "report", {"scan": detail, "by_how_sure": [], "rows": []}
    )
    ran = [m for m in methods if m.get("state") in scan.RAN]
    ordered = ran + [m for m in methods if m.get("state") not in scan.RAN]
    checks = []
    for method in ordered:
        checks.append(
            {
                "key": method.get("key"),
                "check": method.get("label"),
                "status": scan.CHECK_STATUS.get(str(method.get("state")), str(method.get("state"))),
                "result": method.get("result") if method.get("state") in scan.RAN else "No result",
                "found": _found_text(method, rows),
                "about": method.get("description"),
                "limit": method.get("caveat"),
                "more": CHECK_DETAILS + str(method.get("key")),
            }
        )
    by_method = {}
    for criterion in criteria:
        by_method.setdefault(str(criterion.get("method")), []).append(criterion)

    def count(method: str) -> int:
        return len(by_method.get(method, []))

    lines = [
        "What report #%d covered, for %s (%s)"
        % (report, detail.get("seed_url"), summary["status"]),
        "",
        "How this scan ran",
        *("  %s: %s" % (label, value) for label, value in summary["how_it_ran"]),
        "",
        "What was checked: %d of %d checks ran" % (len(ran), len(methods)),
    ]
    for check in checks:
        # The table's Result cell holds the result, then what it found, as
        # two lines; here they are two parts of one line.
        parts = [check["check"], check["status"], check["result"]]
        if check["found"]:
            parts.append(check["found"])
        lines.append("  " + " | ".join(str(part) for part in parts))
        if check["about"]:
            lines.append("    %s" % check["about"])
        if check["limit"]:
            lines.append("    Limit: %s" % check["limit"])
    # Mirrors: ChecksView.tsx, the Coverage page's opening sentence.
    lines += [
        "",
        "What Axcess checks, for WCAG %s" % version,
        "  Of %d WCAG %s criteria, Axcess checks %d, partly checks %d and gives AI hints on "
        "%d. You check the other %d, and confirm the rest."
        % (
            len(criteria),
            version,
            count("automated"),
            count("partial"),
            count("ai-assisted"),
            count("manual"),
        ),
        "  " + COVERAGE_WORDS["no_proof"],
    ]
    for method in METHOD_ORDER:
        listed = by_method.get(method)
        if not listed:
            continue
        lines.append(
            "  %s, %s. %s"
            % (
                words["methods"].get(method, method),
                scan._count(len(listed), "criterion", "criteria"),
                words["method_notes"].get(method, ""),
            )
        )
        lines.append("    " + ", ".join("%s %s" % (c["sc"], c.get("name")) for c in listed))
    lines += [
        "  For what to check on one criterion: coverage --report %d --criterion <number>" % report,
        "",
        "Open the report: %s" % scan.report_url(port, report),
        "",
        "Limits: " + summary["footnote"],
    ]
    return env.emit(
        {
            "ok": True,
            "report": report,
            "wcag_version": version,
            "checks": checks,
            "criteria": {
                method: [c["sc"] for c in by_method.get(method, [])] for method in METHOD_ORDER
            },
            "text": "\n".join(lines),
            "message": (
                "Show the person the text. Say what was not checked with these facts, never "
                "that the site meets WCAG."
            ),
        }
    )


# --- the command line --------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Answer questions about one Axcess report.")
    parser.add_argument(
        "--home", help="Folder of the instance (default: ~/.axcess, or AXCESS_HOME)."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    reports = commands.add_parser("reports", help="The reports in this Axcess, newest first.")
    reports.add_argument(
        "--limit", type=int, default=SHOWN_ROWS, help="How many to list (1 to 50)."
    )
    reports.add_argument("--offset", type=int, default=0, help="How many to skip first.")
    reports.set_defaults(run=cmd_reports)

    issues = commands.add_parser("issues", help="One report's issue types, most important first.")
    issues.add_argument("--report", type=int, required=True)
    issues.add_argument("--sort", choices=sorted(SORTS), default="priority")
    issues.add_argument("--how-sure", help='Only one "How sure" value, such as "Mostly sure".')
    issues.add_argument("--level", help="Only one WCAG level: A, AA, AAA or Best practice.")
    issues.add_argument("--criterion", help="Only one WCAG criterion, such as 1.4.3.")
    issues.add_argument("--limit", type=int, default=SHOWN_ROWS, help="How many to list (1 to 50).")
    issues.add_argument("--offset", type=int, default=0, help="How many to skip first.")
    issues.set_defaults(run=cmd_issues)

    issue = commands.add_parser("issue", help="One issue type: why it matters and how to fix it.")
    issue.add_argument("--report", type=int, required=True)
    issue.add_argument("--issue", required=True, help="The issue type's key, from issues.")
    issue.add_argument(
        "--pages", type=int, default=SHOWN_ROWS, help="How many of its pages to list (1 to 50)."
    )
    issue.set_defaults(run=cmd_issue)

    coverage = commands.add_parser(
        "coverage", help="What a report checked, what it did not, and what a person checks."
    )
    coverage.add_argument("--report", type=int, required=True)
    coverage.add_argument("--criterion", help="One WCAG criterion, such as 2.1.2.")
    coverage.set_defaults(run=cmd_coverage)

    evidence = commands.add_parser(
        "evidence", help="Save the redacted fix brief, or one issue type's part of it."
    )
    scan.add_evidence_arguments(evidence)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.run(args))
    except env.Stop as stop:
        return env.emit(stop.payload, stop.code)


if __name__ == "__main__":
    sys.exit(main())
