"""CSV export, flat, one row per atomic finding.

Two finding kinds coexist in the same CSV, distinguished by the
``finding_kind`` column:

* ``image_of_text``, one row per (finding, occurrence) for the WCAG
  1.4.5 pipeline. Original column set is preserved unchanged so
  existing Jira / Excel import scripts that ignore the new
  ``finding_kind`` column keep working.
* ``wcag_axe``, one row per axe DOM violation. Image-pipeline columns
  (``image_url``, ``ocr_text``, etc.) are blank for these; the axe-only
  columns (``rule_id``, ``wcag_sc``, ``target_selector``…) are blank for
  the image rows.

Filtering in Excel / a CSV reader is a single equality check on
``finding_kind``. Sorting by ``severity`` works across kinds because
both pipelines emit values from a known enum.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable

from audit import click_paths
from audit.exports.collector import (
    ExportA11yFinding,
    ExportFinding,
    ExportScan,
    numbered,
)
from audit.labels import REVIEW_LANE_LABELS

CSV_COLUMNS = (
    "finding_kind",
    "finding_id",
    # Shared / unified columns
    "severity",  # image: critical|major|minor|info  ·  axe: critical|serious|moderate|minor
    "status",
    "wcag_criterion",  # image: "1.4.5" · axe: SC like "1.4.3"
    "wcag_level",  # axe only: A|AA|AAA
    "page_url",
    "ui_url",
    # Image-of-text-specific
    "priority_score",
    "classification",
    "alt_adequacy",
    "alt_text",
    "above_fold",
    "image_url",
    "content_hash",
    "ocr_text",
    "ocr_confidence",
    "vlm_rationale",
    "remediation_hint",
    # WCAG axe-specific
    "rule_id",
    "target_selector",
    "failure_summary",
    "help_url",
    # Empty for a finding the page load showed. Otherwise the control that
    # had to be operated first, without it a click-revealed row cannot be
    # reproduced from this file alone. Appended last so existing column
    # positions stay stable for saved spreadsheet templates.
    "revealed_by",
    # The axe-core release whose rule produced an axe row (rule_id), so the
    # row can be compared with another tool's report or a later scan. Blank
    # for other checks and for reports made before Axcess recorded it.
    # Appended last, like revealed_by, so column positions stay stable.
    "axe_core_version",
    # Every control to operate, in order, ending with revealed_by:
    # “Menu” → “Help”. Without the ones before it, revealed_by is not on the
    # page yet. Blank when the scan did not save them. Appended last too.
    "click_path",
    # What Issues says of the row's issue type: how sure Axcess is, in the
    # table's own words ("Mostly sure"), because people filter this file, and
    # the fix in short steps. Blank steps: nothing to fix, or none written.
    "how_sure",
    "how_to_fix",
)


def render_csv(scan: ExportScan) -> str:
    """Return the CSV body for ``scan``.

    Image-of-text findings are emitted first, then axe findings,
    matching the order a reviewer would read them in the UI (image
    findings have a curated priority score; axe rows are bulk DOM
    findings the reviewer triages second).
    """
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)

    for finding in scan.findings:
        if not finding.occurrences:
            writer.writerow(
                _image_row(
                    finding,
                    page_url="",
                    alt_text=None,
                    above_fold=False,
                    image_url=finding.image_url,
                )
            )
            continue
        for occ in finding.occurrences:
            writer.writerow(
                _image_row(
                    finding,
                    page_url=occ.page_url,
                    alt_text=occ.alt_text,
                    above_fold=occ.above_fold,
                    image_url=occ.image_url,
                )
            )

    for af in scan.a11y_findings:
        writer.writerow(
            [
                *_axe_row(af),
                (scan.axe_core_version or "") if af.pipeline == "axe" else "",
                click_paths.chain(af.click_path or (), limit=None),
                *_from_issues(af),
            ]
        )

    return buf.getvalue()


def add_column(
    rendered: str, header: str, value: str, *, cell: Callable[[str], str] | None = None
) -> str:
    """A rendered CSV file with one more column, the same ``value`` in each row.

    For what the whole file has to say: that it is a draft, or redacted. A new
    column keeps the file rectangular and valid for importers, which can map
    or ignore it. ``cell`` rewrites every other cell below the headers.
    """
    # Python stops at a field over 131,072 characters, a guard for files from
    # elsewhere. Axcess reads no CSV but the one it has just written, and a Jira
    # ticket lists every page an image is on: 373,612 characters in one report.
    # This is the highest limit that Python takes on every system. It stays set:
    # it holds for every thread, and another export may be reading at this moment.
    csv.field_size_limit(2**31 - 1)
    # An empty file gets a header and one row as well.
    rows = list(csv.reader(io.StringIO(rendered, newline=""))) or [[], []]
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([*rows[0], header])
    for row in rows[1:]:
        writer.writerow([*(map(cell, row) if cell else row), value])
    return buf.getvalue()


def _image_row(
    finding: ExportFinding,
    *,
    page_url: str,
    alt_text: str | None,
    above_fold: bool,
    image_url: str,
) -> list[str]:
    return [
        "image_of_text",
        str(finding.id),
        finding.severity,
        finding.status,
        finding.wcag_criterion,
        "",  # wcag_level, N/A for image findings
        page_url,
        finding.ui_url,
        f"{finding.priority_score:.3f}",
        finding.vlm_classification or "",
        finding.alt_adequacy,
        "" if alt_text is None else alt_text,
        "true" if above_fold else "false",
        image_url,
        finding.content_hash,
        _one_line(finding.ocr_text),
        "" if finding.ocr_confidence is None else f"{finding.ocr_confidence:.2f}",
        _one_line(finding.vlm_rationale),
        _one_line(finding.remediation_hint),
        # WCAG axe columns left blank (incl. revealed_by, an image finding
        # is discovered by the load-state extractor, never by a click).
        "",
        "",
        "",
        "",
        "",
        "",  # axe_core_version
        "",  # click_path
        *_from_issues(finding),
    ]


def _axe_row(af: ExportA11yFinding) -> list[str]:
    return [
        f"wcag_{af.pipeline}",
        str(af.id),
        af.impact or "",
        af.status,
        # We deliberately surface axe's primary WCAG SC under
        # `wcag_criterion` (the same column that holds "1.4.5" for image
        # findings) so a developer filtering by criterion sees both
        # pipelines on the same axis.
        af.wcag_sc or "",
        af.wcag_level or "",
        af.page_url,
        af.ui_url,
        # Image-of-text columns left blank
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        # WCAG axe-specific
        af.rule_id,
        af.target_selector,
        _one_line(af.failure_summary),
        af.help_url,
        af.revealed_by or "",
    ]


def _from_issues(finding: ExportFinding | ExportA11yFinding) -> list[str]:
    """The ``how_sure`` and ``how_to_fix`` cells."""
    return [REVIEW_LANE_LABELS[finding.review_lane], " ".join(numbered(finding.how_to_fix))]


def _one_line(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(value.split())
