"""User-facing names for features and issue categories, in one place.

Stored data, API fields, and code keep their stable internal keys
(``interaction``, ``dom_state_count``, ``page_dom_states``,
``likely_barrier``, ...). What a reader sees is looked up here, so the web
API, the exports, and the CLI cannot drift into different names for the same
thing. The React client mirrors these in ``frontend/src/lib/labels.ts``; keep
the two in step.

"Click-Through" is the one name for the feature that operates a page's
controls (menus, tabs, dialogs, disclosures) and re-checks the content they
reveal. What it reaches is a "page state opened by clicking", in the term
docs/plain-language.md sets for how a page looked at one moment. Earlier copy
called these "DOM states", "interaction states", "click-through DOM state
discovery", "Click-Through states" and "views opened by clicking"; none of
those should reach a reader. src/audit/web/frontend/src/lib/labels.ts mirrors
these words.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

# --------------------------------------------------------------------------
# Click-Through.
# --------------------------------------------------------------------------

CLICK_THROUGH = "Click-Through"
# A page state reached by operating a control, in words that need no
# glossary. Lower case, for use mid-sentence; a heading or a table column
# uses CLICK_THROUGH_STATES_LABEL.
CLICK_THROUGH_STATE = "page state opened by clicking"
CLICK_THROUGH_STATES = "page states opened by clicking"
CLICK_THROUGH_STATES_LABEL = "Page states opened by clicking"


def click_through_states(count: int) -> str:
    """``"1 page state opened by clicking"`` / ``"3 page states opened by clicking"``."""
    return f"{count} {CLICK_THROUGH_STATE if count == 1 else CLICK_THROUGH_STATES}"


# --------------------------------------------------------------------------
# Finding types: which family of checks produced an issue's evidence.
# --------------------------------------------------------------------------

FindingType = Literal["wcag", "click_through", "alt_text"]
FINDING_TYPES: tuple[FindingType, ...] = ("wcag", "click_through", "alt_text")

FINDING_TYPE_LABELS: dict[FindingType, str] = {
    "wcag": "At page load",
    "click_through": "After clicking",
    "alt_text": "In an image",
}

FINDING_TYPE_HELP: dict[FindingType, str] = {
    "wcag": (
        "Found when the page first loads. It can come from a rule check, a browser check "
        "(such as the keyboard check), or the AI review."
    ),
    "click_through": (
        "Found only after Axcess clicked something that opens more of the page, such as a "
        "menu, a tab, or a pop-up window (dialog). To see the problem yourself, click the "
        "same thing. Axcess never clicks links."
    ),
    "alt_text": (
        "Found by the image text check. It looks at words inside an image and compares them "
        "to the image's text description (alt text), which a screen reader reads aloud."
    ),
}

# --------------------------------------------------------------------------
# Review lanes: how much confidence an issue's evidence carries.
# --------------------------------------------------------------------------

ReviewLane = Literal["likely_barrier", "measured", "expert_review", "informational"]
REVIEW_LANES: tuple[ReviewLane, ...] = (
    "likely_barrier",
    "measured",
    "expert_review",
    "informational",
)
# What the Issues page shows when it opens: every level. From 2026-11-10 the
# page opened on Mostly sure and Measured only; on 2026-11-13 the developer
# asked for every issue type in the table, with a note over it that says what
# Not sure and For information mean (routes/Issues.tsx, ``AllIssuesNote``).
# The counts beside "Issue types" follow this, so they are the whole report.
DEFAULT_REVIEW_LANES: tuple[ReviewLane, ...] = REVIEW_LANES

REVIEW_LANE_LABELS: dict[ReviewLane, str] = {
    "likely_barrier": "Mostly sure",
    "measured": "Measured",
    "expert_review": "Not sure",
    "informational": "For information",
}

REVIEW_LANE_HELP: dict[ReviewLane, str] = {
    "likely_barrier": (
        "A rule check (axe or Alfa) failed. These checks follow fixed rules, so they give "
        "the same result every time. Look at each occurrence on the page, fix it, test the fix, "
        "then scan again to see if it is still found."
    ),
    "measured": (
        "The browser measured this on the page. No AI was used. A measurement can still "
        "miss how a person uses the page, so check each occurrence before you report it."
    ),
    "expert_review": (
        "Axcess found a possible problem, but it cannot be certain. This happens with "
        "checks such as the AI review, the image text check, or a rule check that cannot "
        "decide. A person must decide whether it is a real problem before you report it."
    ),
    "informational": (
        "Recorded for context. This is not a problem to fix. For example, an image whose "
        "text description (alt text) already matches the words in the image."
    ),
}


# --------------------------------------------------------------------------
# Check types.
# --------------------------------------------------------------------------

#: Each check that stores occurrences, by its stored key (``pipeline``).
#: ``image`` is the image text check, stored in ``findings``; every other
#: check stores its occurrences in ``page_a11y_findings``.
#: ``protected_image`` is the hosted sign-in service's image text check.
CheckType = Literal[
    "axe",
    "alfa",
    "keyboard",
    "responsive",
    "focus",
    "visual",
    "forms",
    "markup",
    "semantic",
    "image",
    "protected_image",
]

#: Every check type, in the order a report lists them. The one list: the
#: issue list, the exports and Compare reports read it, so a new check
#: cannot be known to one and missing from another. The form error check
#: was once added to the issue list only, and the exported audit report then
#: looked its occurrences up in the image table and showed no page for them.
CHECK_TYPES: tuple[CheckType, ...] = (
    "axe",
    "alfa",
    "keyboard",
    "responsive",
    "focus",
    "visual",
    "forms",
    "markup",
    "semantic",
    "image",
    "protected_image",
)

#: The check types whose occurrences are stored per page, in
#: ``page_a11y_findings``: every type but the image text check.
PAGE_CHECK_TYPES: tuple[CheckType, ...] = tuple(t for t in CHECK_TYPES if t != "image")

#: Each check by its interface name, with the tool in parentheses where it
#: helps (docs/plain-language.md). Mirrors ``CHECK_LABEL`` in
#: ``web/frontend/src/lib/terms.ts`` (``tests/unit/test_check_types.py``
#: keeps them in step), so the app, the exports and the hosted service's
#: export name a check the same way. The exports used to keep their own
#: names ("Semantic analyzer", "Keyboard probe", "per-criterion LLM
#: analyzer") long after the app had changed them.
CHECK_LABEL: dict[str, str] = {
    "axe": "Rule check (axe)",
    "alfa": "Rule check (Alfa)",
    "keyboard": "Keyboard check",
    "responsive": "Zoom and layout check",
    "focus": "Focus check",
    "visual": "Motion and reading-order check",
    "forms": "Form error check",
    "markup": "Page code check",
    "semantic": "AI review",
    "image": "Image text check",
    "protected_image": "Image text check",
}


# --------------------------------------------------------------------------
# Statuses, for the ``axcess`` command's plain output and the LSA audit report.
# --------------------------------------------------------------------------

#: An occurrence's review status. Mirrors ``STATUS_LABEL`` in
#: ``web/frontend/src/lib/terms.ts``, as do the two below with
#: ``SCAN_STATUS_LABEL`` and ``SCAN_END_LABEL``
#: (``tests/unit/test_action_labels.py`` keeps them in step).
STATUS_LABEL: dict[str, str] = {
    "new": "New",
    "reviewing": "Reviewing",
    "in_progress": "In progress",
    "remediated": "Fixed",
    "accepted_risk": "Accepted risk",
    "false_positive": "Not a problem",
}

SCAN_STATUS_LABEL: dict[str, str] = {
    "running": "Scanning",
    "completed": "Complete",
    "failed": "Failed",
    "interrupted": "Stopped",
}

#: An interrupted scan that Continue scan can carry on.
SCAN_NOT_FINISHED_LABEL = "Not finished"

#: A running scan held until its site answers again, after the connection
#: was lost (``audit.crawler.connection``). Mirrors ``SCAN_WAITING_LABEL``
#: in ``terms.ts``.
SCAN_WAITING_LABEL = "Waiting for connection"

SCAN_END_LABEL: dict[str, str] = {
    "running": "Still scanning",
    "all_found": "Visited every page it was allowed to",
    "page_limit": "Stopped at its page limit",
    "stopped": "Stopped before the scan finished",
    "failed": "Failed before the scan finished",
}


def _pages(count: int) -> str:
    return f"{count:,} {'page' if count == 1 else 'pages'}"


def scan_end_text(ended: str, page_limit: int | None) -> str:
    """How the scan ended, with the page limit's number when it stopped there.

    "Stopped at its page limit of 10 pages". Mirrors ``endText`` in
    frontend/src/components/ReportSummary.tsx.
    """
    words = SCAN_END_LABEL.get(ended, ended)
    if ended == "page_limit" and page_limit is not None:
        return f"{words} of {_pages(page_limit)}"
    return words


def unvisited_pages_text(
    *, page_limit: int, depth_limit: int, blocked: int, stopped: int
) -> str | None:
    """Pages a scan found but did not visit, by reason; None when there are none.

    Mirrors ``unvisitedPagesText`` in frontend/src/lib/labels.ts, which
    records why the reasons are named and ordered as they are. The caller
    says "Not recorded" for a report from before these pages were counted: a
    missing count is a limitation, never zero.
    """
    total = page_limit + depth_limit + blocked + stopped
    if total == 0:
        return None
    reasons = [
        f"{page_limit:,} over the page limit" if page_limit > 0 else None,
        f"{depth_limit:,} beyond the link depth" if depth_limit > 0 else None,
        (
            f"{blocked:,} blocked by robots.txt or by links a scan never follows, such as Sign out"
            if blocked > 0
            else None
        ),
        f"{stopped:,} not reached before the scan ended" if stopped > 0 else None,
    ]
    named = [reason for reason in reasons if reason is not None]
    # One reason already carries the total.
    if len(named) == 1:
        return named[0]
    return f"{_pages(total)}: {', '.join(named)}"


# --------------------------------------------------------------------------
# A hosted sign-in scan: what it could not check.
# --------------------------------------------------------------------------

LEFT_OUT_TITLE = "What this scan could not check"

#: Why a page could not be checked, for each reason of a ``page_skipped`` event
#: (``audit.protected.models.CompanionEvent``). Each reads the same after a
#: count and on its own, for one page and for many.
PAGE_LEFT_OUT_REASON: dict[str, str] = {
    "rendered_content_too_large": "too large",
    "page_stopped_answering": "crashed or stopped answering",
    "error_status": "answered with an error",
    "not_html": "opened a file instead of a web page",
    "blocklist": "behind a link that a scan never follows, such as Sign out",
}

#: Why there was no AI help, for each reason of a ``local_ai_disabled`` event.
AI_OFF_REASON: dict[str, str] = {
    "socket_unavailable": "the helper app found no private AI service on its computer",
    "loopback_required": "the helper app uses only an AI service on its own computer",
}


def left_out_lines(
    *,
    pages: Mapping[str, int],
    documents: int,
    pages_without_alfa: int,
    pages_without_ai: int,
    ai_off_reason: str | None,
    pages_ai_unanswered: int,
) -> list[str]:
    """What a hosted sign-in scan could not check, in a sentence for each thing.

    For the download and the helper app's last message. Mirrors ``leftOutLines``
    in frontend/src/lib/labels.ts, which records why they say what they say.
    """
    lines = []
    named = [(pages[why], words) for why, words in PAGE_LEFT_OUT_REASON.items() if pages[why]]
    if named:
        total = sum(count for count, _ in named)
        counted = ", ".join(f"{count:,} {words}" for count, words in named)
        # One reason already carries the total.
        reasons = counted if len(named) > 1 else named[0][1]
        lines.append(f"{_pages(total)} could not be checked: {reasons}.")
    if documents:
        lines.append(
            f"{documents:,} {'document' if documents == 1 else 'documents'} could not be checked: "
            "this scan checks web pages, not files such as PDF or Word."
        )
    if pages_without_alfa:
        lines.append(f"{CHECK_LABEL['alfa']} could not run on {_pages(pages_without_alfa)}.")
    if pages_without_ai and ai_off_reason:
        lines.append(
            f"{CHECK_LABEL['protected_image']} had no AI help on {_pages(pages_without_ai)}: "
            f"{AI_OFF_REASON[ai_off_reason]}."
        )
    if pages_ai_unanswered:
        lines.append(
            f"{CHECK_LABEL['protected_image']} had no AI help for some images on "
            f"{_pages(pages_ai_unanswered)}: "
            "the helper app got no usable answer from its AI service."
        )
    return lines


# --------------------------------------------------------------------------
# The LSA audit report: the Excel download, and the sheets it holds.
# --------------------------------------------------------------------------

# The download's name in the Export panel. Mirrors EXPORT_FORMAT_LABEL.xlsx
# in frontend/src/lib/terms.ts. The sheet names live here, not in the
# renderer, so another export (the Written report) can point a reader at a
# sheet without importing the code that builds it.
LSA_REPORT = "LSA audit report (Excel)"
LSA_SHEET_COVER = "Cover Sheet"
LSA_SHEET_SUMMARY = "Summary"
LSA_SHEET_ISSUES = "Issues Overview"
LSA_SHEET_REFERENCE = "Reference"
LSA_SHEET_AGENT = "AI agent data"
LSA_SHEET_ABOUT = "About this file"
LSA_SHEET_CRITERIA = "Criterion details"
LSA_SHEET_CRITERION_LISTS = "Criterion lists"


# --------------------------------------------------------------------------
# Files and comparisons, for the ``axcess`` command's plain output.
# --------------------------------------------------------------------------

#: The files the Export panel offers. Mirrors ``EXPORT_FORMAT_LABEL`` in
#: ``web/frontend/src/lib/terms.ts``.
EXPORT_FORMAT_LABEL: dict[str, str] = {
    "xlsx": LSA_REPORT,
    "its": "ITS technical review (Excel)",
}

#: What happened to an issue type between two reports, in the order What
#: changed lists them. Mirrors ``CHANGE_LABEL`` in
#: ``web/frontend/src/components/compare/ChangeTag.tsx``.
CHANGE_LABEL: dict[str, str] = {
    "new": "New",
    "remaining": "Still found",
    "resolved": "No longer found",
}


# --------------------------------------------------------------------------
# Manual checks and the expert review, for the ``axcess`` command.
# --------------------------------------------------------------------------

#: What a person found for one WCAG criterion. Mirrors ``OUTCOME_LABELS`` in
#: ``web/frontend/src/routes/ProtectedManualChecks.tsx``, the one screen with
#: manual checks.
MANUAL_RESULT_LABEL: dict[str, str] = {
    "not_started": "Not started",
    "pass": "Pass",
    "fail": "Fail",
    "not_tested": "Not tested",
    "needs_follow_up": "Needs follow-up",
}

#: How far the expert review of a report is. No screen shows it yet.
EXPERT_REVIEW_LABEL: dict[str, str] = {
    "draft": "Draft",
    "in_progress": "In progress",
    "completed": "Complete",
}


# --------------------------------------------------------------------------
# Pages and documents, for the ``axcess`` command. Each mirrors the app's, in
# ``web/frontend/src/lib/terms.ts``: LINKED_FILE_* there is DOCUMENT_* here.
# --------------------------------------------------------------------------

#: An occurrence's impact.
IMPACT_LABEL: dict[str, str] = {
    "critical": "Critical",
    "serious": "Serious",
    "moderate": "Moderate",
    "minor": "Minor",
}

#: What a person answered to "Is this a real problem?" about an occurrence in
#: the page inspector. The words after "Checked:" are ``REVIEW_SAVED_AS`` in
#: ``terms.ts``, where the inspector says "Saved element 3 as confirmed."
REVIEW_DECISION_LABEL: dict[str, str] = {
    "none": "Not checked yet",
    "report": "Checked: confirmed",
    "repeat": "Checked: a repeat",
    "not_a_problem": "Checked: not a problem",
}

#: The answers to "Accessibility problems?" for a document.
DOCUMENT_RESULT_LABEL: dict[str, str] = {
    "mostly_sure": "Mostly sure",
    "not_sure": "Not sure",
    "could_not_check": "Could not check",
}

DOCUMENT_RESULT_HELP: dict[str, str] = {
    "mostly_sure": (
        "A machine check found a problem that makes the file hard or impossible to use with a "
        "screen reader."
    ),
    "not_sure": (
        "The machine checks found no problem that makes the file hard to use with a screen "
        "reader. A person must still check it: the reading order, the image descriptions (alt "
        "text) and the table headers."
    ),
    "could_not_check": "Axcess could not check the file. The row says why.",
}

DOCUMENT_TYPE_LABEL: dict[str, str] = {
    "pdf": "PDF",
    "docx": "Word (.docx)",
    "doc": "Word, old format (.doc)",
    "pptx": "PowerPoint (.pptx)",
    "ppt": "PowerPoint, old format (.ppt)",
    "xlsx": "Excel (.xlsx)",
    "xls": "Excel, old format (.xls)",
    "odt": "OpenDocument text (.odt)",
    "odp": "OpenDocument slides (.odp)",
    "ods": "OpenDocument spreadsheet (.ods)",
    "rtf": "Rich Text Format (.rtf)",
    "google_doc": "Google Docs",
    "google_sheet": "Google Sheets",
    "google_slides": "Google Slides",
    "google_drive": "Google Drive file",
}

#: Why a document could not be checked. :func:`document_reason` adds what depends
#: on the file.
DOCUMENT_REASON_TEXT: dict[str, str] = {
    "type_not_checked_yet": (
        "Axcess does not check this file type yet. It checks PDF, Word (.docx) and PowerPoint "
        "(.pptx) files."
    ),
    "old_format": (
        "Axcess cannot check this file type. Old Office files (.doc, .xls, .ppt) do not store "
        "the structure that a check needs."
    ),
    "google_file": (
        "Axcess does not check Google Sheets. Google asks scanners not to download them."
    ),
    "broken_link": "Broken link: the file could not be downloaded.",
    "http_error": "Broken link: the site answered with an error",
    "password": "The file needs a password to open.",
    "too_large": "The file is larger than 10 MB, the most Axcess downloads.",
    "timed_out": "Downloading or checking the file took too long.",
    "not_a_pdf": (
        "The link did not lead to a PDF file. The site sent something else, such as a web page."
    ),
    "damaged": "Axcess could not read the file. It may be damaged.",
    "robots": (
        "Not checked, because the scan followed robots.txt: the file’s site asks scanners not "  # noqa: RUF001
        "to download it. To check it, scan again with “Ignore the site’s robots.txt rules” "  # noqa: RUF001
        "turned on."
    ),
    "blocked": (
        "Not downloaded: the scan's settings say not to visit this address, or the address is "
        "on a private network."
    ),
    "limit": (
        "Not downloaded: the scan had already downloaded as many documents as it was set to. "
        "To check it, scan again with a higher “Maximum documents to download”, or with "
        "“Download every document it finds” turned on."
    ),
    "not_checked": (
        "Axcess did not finish checking this file. The scan stopped first, or the check ran "
        "into an error."
    ),
}


def document_reason(document: Mapping[str, Any]) -> str:
    """Why Axcess could not check ``document``, as the app's
    ``linkedFileReasonText`` says it. Empty for one that was checked."""
    reason, status = document["reason"], document["http_status"]
    kind = document["file_type"]
    if reason is None:
        return ""
    if reason == "not_a_pdf" and kind != "pdf":
        return (
            "The link did not lead to a file Axcess can check. The site sent something else, "
            "such as a web page."
        )
    if reason == "google_file" and kind in {"google_doc", "google_slides"}:
        from audit.linked_files.google import export_address

        if export_address(document["url"]):
            return (
                "Not checked: Axcess did not check Google Docs and Slides when this report was "
                "made. Scan again to check this file."
            )
        return (
            "Axcess cannot download this Google file. A copy published to the web has no file "
            "to download."
        )
    if reason == "http_error":
        if status in {401, 403}:
            return f"The file needs a sign-in. Only people with access can open it (HTTP {status})."
        return f"{DOCUMENT_REASON_TEXT[reason]}{f' (HTTP {status})' if status else ''}."
    return DOCUMENT_REASON_TEXT[reason]


#: A failed check by its short name, what each check looks at, and why it matters.
DOCUMENT_CHECK_PROBLEM: dict[str, str] = {
    "not_tagged": "Not tagged",
    "no_text": "No text a screen reader can read",
    "blocks_assistive_tech": "Security settings block screen readers",
    "field_no_name": "Form fields without a name",
    "link_no_description": "Links without link text",
    "formula_no_description": "Formulas without alt text",
    "table_cells_misplaced": "Table cells under the wrong heading",
    "table_uneven_rows": "Tables with rows of different lengths",
    "untagged_text": "Text a screen reader skips",
    "no_title": "No document title",
    "no_language": "No language set",
    "no_alt_text": "Images without alt text",
    "table_no_header": "Tables without a header row",
    "slide_no_title": "Slides without a title",
    "no_headings": "No headings",
    "skipped_heading_level": "Heading levels skipped",
    "unclear_link_text": "Links that do not say where they go",
}

DOCUMENT_CHECK_NAME: dict[str, str] = {
    "not_tagged": "Tags",
    "no_text": "Text a screen reader can read",
    "blocks_assistive_tech": "Security settings",
    "field_no_name": "Form field names",
    "link_no_description": "Link text",
    "formula_no_description": "Alt text for formulas",
    "table_cells_misplaced": "Table headings",
    "table_uneven_rows": "Table rows",
    "untagged_text": "Text outside the tags",
    "no_title": "Document title",
    "no_language": "Language",
    "no_alt_text": "Alt text for images",
    "table_no_header": "Table header rows",
    "slide_no_title": "Slide titles",
    "no_headings": "Headings",
    "skipped_heading_level": "Heading levels",
    "unclear_link_text": "Link text",
}

DOCUMENT_CHECK_WHY: dict[str, str] = {
    "not_tagged": (
        "Tags mark the headings, lists and tables, so a screen reader can tell them apart."
    ),
    "no_text": (
        "A file whose pages are only pictures, as in a scan, has no text a screen reader can "
        "read. Axcess looks at the first 50 pages."
    ),
    "blocks_assistive_tech": "Some security settings stop screen readers from reading the file.",
    "field_no_name": (
        "A screen reader says each form field's name, so people know what to fill in. A name a "
        'script left behind, such as "undefined", counts as no name.'
    ),
    "link_no_description": (
        'With no text inside a link, a screen reader can only say "link", not where it goes.'
    ),
    "formula_no_description": (
        "A screen reader cannot read math drawn on the page. Alt text says the formula in "
        "words. Axcess does not judge whether it says the formula correctly."
    ),
    "table_cells_misplaced": (
        "A cell sits under one column on the page but is tagged in another, often a heading "
        "that covers several columns but is tagged as one cell. A screen reader reads it, and "
        "often the cells after it, under the wrong heading."
    ),
    "table_uneven_rows": (
        "Some rows have fewer or more cells than the others, such as a label across the table "
        "tagged as one cell. It breaks the rules for tables, but Axcess did not see any cell "
        "sit under the wrong heading."
    ),
    "untagged_text": (
        "A screen reader that follows the tags skips text that is not tagged. Axcess does not "
        "count text at the very top or bottom of a page, where headers and footers go."
    ),
    "no_title": "A title tells people which file they have open.",
    "no_language": "The language tells a screen reader which voice to read the file in.",
    "no_alt_text": (
        "Alt text is the text a screen reader reads aloud for an image. Every picture, chart "
        "and diagram needs it, unless it is marked as decorative; without it, people hear only "
        '"graphic". Axcess does not judge whether alt text is good, or whether an image not '
        "marked as decorative is only decoration. In a Word or PowerPoint file, alt text of "
        "only spaces or marks, such as quote marks, counts as none."
    ),
    "table_no_header": (
        "A header row lets a screen reader say which column each cell is in. Axcess lists "
        "tables that are a plain grid of at least 2 rows and 2 columns. A person must check "
        "whether the table holds data: a table that only lays out a form or a page needs no "
        "header row. A person must also check tables with merged cells."
    ),
    "slide_no_title": "Slide titles let a screen reader user find a slide and know where they are.",
    "no_headings": (
        "Headings let a screen reader user jump between the parts of a document. In a Word "
        "document that uses no heading style, Axcess lists a bold line that is a paragraph of "
        "its own and one sentence or less. A person must check whether it is a heading."
    ),
    "skipped_heading_level": (
        "Headings that skip a level, such as Heading 1 then Heading 3, make the outline harder "
        "to follow."
    ),
    "unclear_link_text": (
        "Screen reader users often list a file's links. Words such as “click here”, or a whole "
        "web address, do not say where a link goes."
    ),
}

#: How a page shows a document other than by a link.
DOCUMENT_REF_LABEL: dict[str, str] = {
    "iframe": "Shown inside the page (in a frame)",
    "object": "Shown inside the page (as an object)",
    "embed": "Shown inside the page (embedded)",
}

#: Why a link is hidden, as CSS says it. Mirrors ``HIDDEN_CAUSE_TERMS`` in
#: ``rules/hidden_at_load.js``.
HIDDEN_CAUSE_TERMS: dict[str, str] = {
    "display-none": "display: none",
    "closed-details": "closed <details>",
    "visibility-hidden": "visibility: hidden",
    "clipped": "overflow: hidden",
    "off-screen": "off-screen position",
    "transparent": "opacity: 0",
    "tiny": "1 pixel or smaller",
}


# --------------------------------------------------------------------------
# Images, for the ``axcess`` command. Each mirrors the app's of the same name.
# --------------------------------------------------------------------------

IMAGE_GROUP_LABEL: dict[str, str] = {
    "with_text": "Images with text",
    "missing_alt": "Images without alt text",
    "with_alt": "Images with alt text",
}

ALT_VERDICT_LABEL: dict[str, str] = {
    "needs_alt": "Needs alt text",
    "needs_better": "Needs better alt text",
    "not_checked": "Needs a person to check",
    "good": "Good alt text",
}

ALT_VERDICT_SOURCE_LABEL: dict[str, str] = {
    "page_code": "From the page code",
    "text_match": "Compared with the text in the image",
    "local_model": "Local AI model: check before you rely on it",
}


# --------------------------------------------------------------------------
# AI suggestions, for the ``axcess`` command. Each mirrors the app's of the
# same name.
# --------------------------------------------------------------------------

SUGGESTION_STATUS_LABEL: dict[str, str] = {
    "queued": "Waiting to start",
    "running": "Writing the fix",
    "ready": "Ready",
    "failed": "Could not write a suggestion",
    "cancelled": "Stopped",
}

SUGGESTION_AUDIENCE_LABEL: dict[str, str] = {
    "developer": "For developers",
    "editor": "For content editors",
}

SUGGESTION_CHECK_LABEL: dict[str, str] = {
    "passed": "The rule check passed on the suggested code",
    "still_fails": "The rule check still fails on the suggested code",
    "not_checked": "Axcess could not check this suggestion",
}

SUGGESTION_OPTION_LABEL: dict[str, str] = {
    "minimal": "Option 1: Smallest change",
    "matches_pattern": "Option 2: Matches nearby code",
}

SUGGESTION_ERROR_LABEL: dict[str, str] = {
    "model_unavailable": (
        "The AI service on this computer was not running. Start it, then try again."
    ),
    "model_missing": "The AI model was not installed. Install it, then try again.",
    "model_not_local": (
        "The AI model may run off this computer, so Axcess sent nothing. Choose a model "
        "installed on this computer in Settings."
    ),
    "timeout": "The AI model took too long to answer. Try again when the computer is less busy.",
    "no_change": (
        "The AI did not suggest a real change to the code, even when asked twice, so nothing is"
        " shown. A bigger AI model in Settings may do better. You can also fix it by hand with "
        "the rule guidance."
    ),
    "bad_answer": (
        "The AI wrote an answer Axcess could not show safely, even when asked twice, so nothing"
        " is shown. A bigger AI model in Settings may do better. You can also fix it by hand "
        "with the rule guidance."
    ),
    "restarted": "Axcess restarted before the suggestion was finished. Try again.",
    "occurrence_gone": "This occurrence is no longer in the report.",
    "internal": "Something went wrong in Axcess. Try again.",
}


# --------------------------------------------------------------------------
# What Axcess checks, for the ``axcess`` command. Each mirrors the app's of the
# same name.
# --------------------------------------------------------------------------

CHECK_METHOD_LABEL: dict[str, str] = {
    "automated": "Axcess checks",
    "partial": "Axcess partly checks",
    "ai-assisted": "AI gives hints",
    "manual": "You check",
    "not_needed": "No longer needed",
}

CHECK_METHOD_BLURB: dict[str, str] = {
    "automated": "Tests it on every page. You still confirm the result.",
    "partial": "Finds some problems. You test the rest.",
    "ai-assisted": "Points to possible problems. You decide.",
    "manual": "No proven check yet. You test these.",
    "not_needed": "Removed in WCAG 2.2. Today's HTML always meets it.",
}

FOUND_LAYER_LABEL: dict[str, str] = {
    "axe_loaded": "Rule check (axe), page as loaded",
    "axe_click_through": "Rule check (axe), after Click-Through",
    "alfa": "Rule check (Alfa)",
    "probes": "Browser checks: keyboard, zoom, focus, motion, forms and page code",
    "image": "Image text check",
    "semantic": "AI review",
}


# --------------------------------------------------------------------------
# AI features (the desktop app), for the ``axcess`` command. Each mirrors the
# app's of the same name.
# --------------------------------------------------------------------------

AI_STATE_LABEL: dict[str, str] = {
    "not_set_up": "AI is not set up",
    "off": "AI is off",
    "starting": "AI is starting",
    "on": "AI is on",
    "stopped": "AI has stopped",
}

AI_INSTALL_STEP_LABEL: dict[str, str] = {
    "program": "Downloading the AI program",
    "starting": "Starting the private AI service",
    "model": "Downloading the AI model",
    "text_model": "Downloading the text model",
    "vision_model": "Downloading the image model",
    "finishing": "Finishing setup",
}

AI_INSTALL_STATE_LABEL: dict[str, str] = {
    "idle": "Not set up",
    "running": "Downloading",
    "paused": "Paused",
    "failed": "Stopped with a problem",
    "done": "Ready",
}

AI_TIER_LABEL: dict[str, str] = {
    "small": "Small",
    "standard": "Standard",
    "large": "Large",
    "extra_large": "Extra large",
}

AI_TIER_DESCRIPTION: dict[str, str] = {
    "small": "Fastest, but fewer usable answers than Standard.",
    "standard": "Better answers than Small in our tests. Takes about 1.5 times as long to answer.",
    "large": "The biggest model, three times the size of Standard, and the slowest.",
    "extra_large": "",
}

AI_RUNTIME_START_LABEL: dict[str, str] = {
    "started": "AI service started. It is isolated and stays on this computer.",
    "already_running": "AI service is running. It is isolated and stays on this computer.",
    "model_missing": (
        "The private AI program or models are missing. Choose a size and confirm its download "
        "below."
    ),
    "not_isolated": "AI was not started because Axcess could not keep it isolated.",
    "system_ollama_not_managed": (
        "This is your own Ollama. Axcess does not start, stop or isolate it. Choose a private "
        "download for isolated AI."
    ),
    "ai_off": "AI features are off. Turn them on before starting the service.",
    "not_desktop": "Starting AI is available only in the Axcess desktop app.",
    "busy": "Finish or stop current work before starting the AI service.",
}

AI_ISOLATION_REASON_LABEL: dict[str, str] = {
    "sandbox_unavailable": (
        "This computer cannot isolate the AI service. AI was not started. Saved results still work."
    ),
    "network_test_failed": (
        "The isolation check could not prove that outside connections are blocked. AI was not "
        "started."
    ),
    "namespace_unreachable": (
        "Axcess cannot reach the AI service inside its private network on this computer. AI was"
        " not started."
    ),
    "runtime_failed": "The isolated AI service could not start. Check the application log.",
    "not_enough_memory": (
        "This computer has 8 GB of memory or less, and this size is for 16 GB or more, so AI "
        "was not started. Choose Small in Change the AI models."
    ),
    "system_ollama_not_managed": (
        "Your own Ollama is not isolated by Axcess. Axcess never starts or stops it."
    ),
    "gpu_only_failed": (
        "AI could not start on the graphics card alone. The models may not fit in its memory. "
        "Turn off “Run AI on the graphics card only” to use the computer’s memory too."  # noqa: RUF001
    ),
}
