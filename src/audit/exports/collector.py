"""Shared data collector for every export format.

One DB query pass produces a list of :class:`ExportFinding` rows with every
piece of context an export needs, severity, classification, OCR + VLM
text, remediation hint, all occurrences on the scanned site, and a deep
link back into the local review UI.

Keeping the export surface flat means CSV/JSON/Jira/Markdown each just
render the same collected structure without re-joining tables.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from functools import cached_property
from typing import Any

from audit import click_paths
from audit.analyzer.alfa_evidence import normalize_finding
from audit.image_addresses import address_sql, fill_report
from audit.labels import ReviewLane
from audit.synthesizer.alt_compare import AltAdequacy, compare, text_shown, worst
from audit.wcag_version import LEGACY_WCAG_VERSION, WcagVersion, stored_wcag_version
from audit.web import issues

DEFAULT_UI_BASE = "http://127.0.0.1:8765"


@dataclass(frozen=True)
class ExportOccurrence:
    """One ``(page, image, position)`` occurrence of a finding's image."""

    page_id: int
    page_url: str
    alt_text: str | None
    above_fold: bool
    position: int
    #: The address this page has for the image, or empty when its saved code
    #: does not have the image there (:mod:`audit.image_addresses`).
    image_url: str


@dataclass(frozen=True)
class ExportFinding:
    """Flat per-finding record ready to render in any export format."""

    id: int
    scan_id: int
    severity: str
    status: str
    priority_score: float
    wcag_criterion: str
    vlm_classification: str | None
    vlm_rationale: str | None
    alt_adequacy: str
    ocr_text: str | None
    ocr_confidence: float | None
    remediation_hint: str | None
    #: The address at the first of ``occurrences``. Others can have their own.
    image_url: str
    content_hash: str
    mime: str | None
    has_svg_text: bool
    occurrences: list[ExportOccurrence] = field(default_factory=list)
    ui_url: str = ""
    # What Issues says of its issue type (``issues.IssueType``): how sure
    # Axcess is, and the fix in a few short steps.
    review_lane: ReviewLane = "expert_review"
    how_to_fix: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Recursive dict form (used by JSON export)."""
        return {
            **asdict(self),
            "occurrences": [asdict(o) for o in self.occurrences],
        }


@dataclass(frozen=True)
class ExportA11yFinding:
    """One DOM-engine finding, flattened for export.

    Parallels :class:`ExportFinding` but for the page-scoped axe pipeline.
    Each row is a distinct DOM target, duplicates of the same rule
    across many pages collapse into many rows here (one per page+target),
    matching how axe reports them.
    """

    id: int
    scan_id: int
    rule_id: str
    wcag_sc: str | None
    wcag_scs: str | None
    wcag_level: str | None
    impact: str | None
    help: str
    help_url: str
    target_selector: str
    failure_summary: str | None
    html_snippet: str | None
    status: str
    page_id: int
    page_url: str
    page_title: str | None
    ui_url: str = ""
    pipeline: str = "axe"
    engine_outcome: str = "failed"
    engine_evidence_json: str | None = None
    engine_evidence_status: str | None = None
    target_display: str | None = None
    manual_review_hint: str | None = None
    # Label of the control that had to be operated before this finding was
    # visible. ``None`` means the load-state pass saw it. Exports turn this
    # into a reproduction step: a developer who cannot reach the barrier
    # closes the ticket as invalid.
    revealed_by: str | None = None
    # Every control to operate, in order, ending with that one. ``None`` when
    # the scan did not save them (``audit.click_paths``).
    click_path: tuple[str, ...] | None = None
    # As on :class:`ExportFinding`.
    review_lane: ReviewLane = "expert_review"
    how_to_fix: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ExportScan:
    """Scan-level metadata paired with its findings.

    What the page checks found (``a11y_findings``) is read when a file first
    asks for it, so the connection must still be open then. A large report has
    over 100,000 occurrences, and only the files that list them all need them:
    the others write issue types (``issues.list_issues``). Rejected: a list,
    kept in the code, of the files that need them. A file missing from it would
    say that the scan found nothing.
    """

    id: int
    seed_url: str
    status: str
    started_at: str | None
    finished_at: str | None
    page_count: int
    finding_count: int
    error_count: int
    findings: list[ExportFinding]
    by_severity: dict[str, int]
    conn: sqlite3.Connection = field(repr=False, compare=False)
    ui_base_url: str = DEFAULT_UI_BASE
    axe_pages_scanned: int = 0
    axe_violations_total: int = 0
    alfa_pages_scanned: int = 0
    alfa_failed_total: int = 0
    alfa_cant_tell_total: int = 0
    #: How many of Alfa's results are saved. It can be fewer than it reported.
    alfa_saved_total: int = 0
    # The WCAG conformance level this scan was checked against (from the
    # scan's stored config). Drives the axe rule set; "AA" for older scans
    # that predate the setting.
    axe_level: str = "AA"
    # The WCAG version that level was read against. A scan stored before
    # the setting existed ran 2.2 (see ``audit.wcag_version``).
    wcag_version: WcagVersion = LEGACY_WCAG_VERSION
    # The axe-core version the scan ran, from its stored config. None for a
    # report made before Axcess recorded it, or a scan that ran no axe.
    axe_core_version: str | None = None

    @cached_property
    def a11y_findings(self) -> list[ExportA11yFinding]:
        """What the page checks found, alongside the image findings above.

        Empty when no page check ran (e.g. legacy scans, or `--skip-axe`).
        """
        return _collect_a11y_findings(self.conn, self.id, ui_base_url=self.ui_base_url)

    @cached_property
    def by_wcag_level(self) -> dict[str, int]:
        counts = {"A": 0, "AA": 0, "AAA": 0, "best_practice": 0}
        for af in self.a11y_findings:
            counts[af.wcag_level if af.wcag_level in counts else "best_practice"] += 1
        return counts

    @cached_property
    def element_targets(self) -> list[str]:
        """Each different target the page checks saved, for ``redaction.scan_locators``."""
        rows = self.conn.execute(
            "SELECT DISTINCT target_selector FROM page_a11y_findings WHERE scan_id = ?", (self.id,)
        )
        return [str(row[0] or "") for row in rows]


def collect_scan(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    ui_base_url: str = DEFAULT_UI_BASE,
) -> ExportScan:
    """Load a scan and its findings into a render-ready structure."""
    scan_row = conn.execute(
        "SELECT id, seed_url, status, started_at, finished_at, page_count, "
        "finding_count, error_count, "
        "axe_pages_scanned, axe_violations_total, alfa_pages_scanned, "
        "alfa_failed_total, alfa_cant_tell_total, config_json "
        "FROM scans WHERE id = ?",
        (scan_id,),
    ).fetchone()
    if scan_row is None:
        raise ValueError(f"Scan {scan_id} not found")
    fill_report(conn, scan_id)

    # Pull the conformance target out of the stored config (best-effort —
    # an unparseable / missing config falls back to the default "AA").
    axe_level = "AA"
    axe_core_version: str | None = None
    try:
        cfg = json.loads(scan_row["config_json"] or "{}")
        if isinstance(cfg, dict) and str(cfg.get("axe_level", "")).upper() in {"A", "AA", "AAA"}:
            axe_level = str(cfg["axe_level"]).upper()
        if isinstance(cfg, dict) and isinstance(cfg.get("axe_core_version"), str):
            axe_core_version = cfg["axe_core_version"][:40] or None
    except (json.JSONDecodeError, TypeError):
        pass
    wcag_version = stored_wcag_version(scan_row["config_json"])

    findings = _collect_findings(conn, scan_id, ui_base_url=ui_base_url)
    by_severity: dict[str, int] = {"critical": 0, "major": 0, "minor": 0, "info": 0}
    for f in findings:
        by_severity[f.severity] = by_severity.get(f.severity, 0) + 1

    (alfa_saved_total,) = conn.execute(
        "SELECT COUNT(*) FROM page_a11y_findings WHERE scan_id = ? AND pipeline = 'alfa'",
        (scan_id,),
    ).fetchone()

    return ExportScan(
        id=int(scan_row["id"]),
        seed_url=str(scan_row["seed_url"]),
        status=str(scan_row["status"]),
        started_at=_to_iso(scan_row["started_at"]),
        finished_at=_to_iso(scan_row["finished_at"]),
        page_count=int(scan_row["page_count"]),
        finding_count=int(scan_row["finding_count"]),
        error_count=int(scan_row["error_count"]),
        findings=findings,
        by_severity=by_severity,
        conn=conn,
        ui_base_url=ui_base_url,
        axe_pages_scanned=int(scan_row["axe_pages_scanned"] or 0),
        axe_violations_total=int(scan_row["axe_violations_total"] or 0),
        alfa_pages_scanned=int(scan_row["alfa_pages_scanned"] or 0),
        alfa_failed_total=int(scan_row["alfa_failed_total"] or 0),
        alfa_cant_tell_total=int(scan_row["alfa_cant_tell_total"] or 0),
        alfa_saved_total=int(alfa_saved_total),
        axe_level=axe_level,
        wcag_version=wcag_version,
        axe_core_version=axe_core_version,
    )


def _collect_a11y_findings(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    ui_base_url: str,
) -> list[ExportA11yFinding]:
    """Pull axe-core WCAG findings for ``scan_id``, page-joined.

    Ordering matches the UI: worst impact first (critical → minor →
    none), then within an impact tier by page URL so a developer
    grouping by file gets adjacent rows for the same template.
    """
    # The optional revealed_by column arrived after Alfa support. Select the
    # stored row and default that field below so older public reports can still
    # be exported while forward migrations are pending.
    rows = conn.execute(
        f"""
        SELECT a.*, {click_paths.saved_sql(conn)} AS click_path,
               p.id AS page_id, p.url_normalized AS page_url,
               p.title AS page_title
          FROM page_a11y_findings a
          JOIN pages p ON p.id = a.page_id
         WHERE a.scan_id = ?
         ORDER BY
            CASE a.impact
              WHEN 'critical' THEN 0
              WHEN 'serious' THEN 1
              WHEN 'moderate' THEN 2
              WHEN 'minor' THEN 3
              ELSE 4
            END,
            p.url_normalized, a.rule_id, a.id
        """,  # noqa: S608, a fixed string
        (scan_id,),
    ).fetchall()
    spa_base = ui_base_url.rstrip("/")
    if not spa_base.endswith("/app"):
        spa_base += "/app"
    types = issues.page_check_types(conn, scan_id, rows)
    out: list[ExportA11yFinding] = []
    for raw in rows:
        r = normalize_finding(dict(raw))
        issue_type = types[raw["pipeline"], raw["rule_id"], raw["engine_outcome"]]
        out.append(
            ExportA11yFinding(
                id=int(r["id"]),
                scan_id=int(r["scan_id"]),
                rule_id=str(r["rule_id"]),
                wcag_sc=r["wcag_sc"],
                wcag_scs=r["wcag_scs"],
                wcag_level=r["wcag_level"],
                impact=r["impact"],
                help=str(r["help"] or ""),
                help_url=str(r["help_url"] or ""),
                target_selector=str(r["target_selector"] or ""),
                failure_summary=r["failure_summary"],
                html_snippet=r["html_snippet"],
                status=str(r["status"]),
                page_id=int(r["page_id"]),
                page_url=str(r["page_url"]),
                page_title=r["page_title"],
                ui_url=(f"{spa_base}/scans/{scan_id}/pages/{r['page_id']}#finding-{r['id']}"),
                pipeline=str(r["pipeline"] or "axe"),
                engine_outcome=str(r["engine_outcome"] or "failed"),
                engine_evidence_json=r["engine_evidence_json"],
                engine_evidence_status=r.get("engine_evidence_status"),
                target_display=r.get("target_display"),
                manual_review_hint=r.get("manual_review_hint"),
                revealed_by=(str(r["revealed_by"]) if r.get("revealed_by") else None),
                click_path=click_paths.read(r["click_path"]),
                review_lane=issue_type.review_lane,
                how_to_fix=issue_type.how_to_fix,
            )
        )
    return out


def _collect_findings(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    ui_base_url: str,
) -> list[ExportFinding]:
    rows = conn.execute(
        """
        WITH best AS (
            SELECT a.image_id,
                   a.ocr_text,
                   a.ocr_confidence,
                   a.vlm_classification,
                   a.vlm_rationale,
                   ROW_NUMBER() OVER (
                       PARTITION BY a.image_id
                       ORDER BY
                           CASE WHEN a.vlm_classification IS NOT NULL THEN 0 ELSE 1 END,
                           a.analyzed_at DESC,
                           a.id DESC
                   ) AS rank
              FROM analyses a
             -- Scope the window to this scan's images. Unscoped, the
             -- ranking was materialized over every analysis row in the
             -- database before the outer WHERE narrowed it, so exporting
             -- one scan got slower as unrelated scans accumulated.
             WHERE a.image_id IN (SELECT image_id FROM findings WHERE scan_id = ?)
        )
        SELECT f.id, f.scan_id, f.severity, f.status, f.priority_score,
               f.wcag_criterion, f.remediation_hint,
               i.id AS image_id, i.content_hash, i.mime, i.src_url_canonical,
               i.has_svg_text,
               CASE WHEN i.has_svg_text = 1 THEN (
                   SELECT pi.context_snippet
                     FROM page_images pi
                     JOIN pages p ON p.id = pi.page_id AND p.scan_id = f.scan_id
                    WHERE pi.image_id = i.id ORDER BY pi.position, pi.id LIMIT 1
               ) END AS snippet,
               b.ocr_text, b.ocr_confidence, b.vlm_classification, b.vlm_rationale
          FROM findings f
          JOIN images i ON i.id = f.image_id
          LEFT JOIN best b ON b.image_id = i.id AND b.rank = 1
         WHERE f.scan_id = ?
         ORDER BY f.priority_score DESC, f.id ASC
        """,
        # Twice: the first binding scopes the `best` CTE, the second the rows.
        (scan_id, scan_id),
    ).fetchall()

    # One occurrence query for the whole export, not one per finding.
    occurrences_by_image = _collect_occurrences_for_images(
        conn, scan_id=scan_id, image_ids=[int(row["image_id"]) for row in rows]
    )
    types = issues.image_types(conn, scan_id)

    findings: list[ExportFinding] = []
    for row in rows:
        issue_type = types.get(int(row["id"]), issues.IssueType())
        occurrences = occurrences_by_image.get(int(row["image_id"]), [])
        drawing = bool(row["has_svg_text"])
        shown = text_shown(row["ocr_text"], row["snippet"], drawing=drawing)
        adequacy = (
            worst([compare(occ.alt_text, shown) for occ in occurrences])
            if occurrences
            else AltAdequacy.MISSING
        )
        findings.append(
            ExportFinding(
                id=int(row["id"]),
                scan_id=int(row["scan_id"]),
                severity=str(row["severity"]),
                status=str(row["status"]),
                priority_score=float(row["priority_score"]),
                wcag_criterion=str(row["wcag_criterion"]),
                vlm_classification=row["vlm_classification"],
                vlm_rationale=row["vlm_rationale"],
                alt_adequacy=adequacy.value,
                ocr_text=row["ocr_text"],
                ocr_confidence=(
                    float(row["ocr_confidence"]) if row["ocr_confidence"] is not None else None
                ),
                remediation_hint=row["remediation_hint"],
                image_url=(
                    occurrences[0].image_url if occurrences else str(row["src_url_canonical"])
                ),
                content_hash=str(row["content_hash"]),
                mime=row["mime"],
                has_svg_text=bool(row["has_svg_text"]),
                occurrences=occurrences,
                ui_url=f"{ui_base_url.rstrip('/')}/findings/{row['id']}",
                review_lane=issue_type.review_lane,
                how_to_fix=issue_type.how_to_fix,
            )
        )
    return findings


def _collect_occurrences_for_images(
    conn: sqlite3.Connection, *, scan_id: int, image_ids: list[int]
) -> dict[int, list[ExportOccurrence]]:
    """Occurrences for many images at once, keyed by image id.

    Ordered by position within each image. Images with no occurrences are
    absent; callers treat a missing key as an empty list.

    Chunked to stay under SQLite's bound-parameter limit, which a scan with
    more than ~900 images would otherwise exceed.
    """
    by_image: dict[int, list[ExportOccurrence]] = {}
    unique_ids = list(dict.fromkeys(image_ids))
    chunk_size = 900
    for start in range(0, len(unique_ids), chunk_size):
        chunk = unique_ids[start : start + chunk_size]
        placeholders = ",".join("?" * len(chunk))
        rows = conn.execute(
            f"""
            SELECT pi.image_id, pi.page_id, pi.alt_text, pi.above_fold, pi.position,
                   p.url_normalized AS page_url, {address_sql(conn)} AS image_url
              FROM page_images pi
              JOIN pages p ON p.id = pi.page_id
              JOIN images i ON i.id = pi.image_id
             WHERE pi.image_id IN ({placeholders}) AND p.scan_id = ?
             ORDER BY pi.image_id, pi.position, pi.id
            """,  # noqa: S608, placeholders are bound parameters, not values
            (*chunk, scan_id),
        ).fetchall()
        for r in rows:
            by_image.setdefault(int(r["image_id"]), []).append(
                ExportOccurrence(
                    page_id=int(r["page_id"]),
                    page_url=str(r["page_url"]),
                    alt_text=r["alt_text"],
                    above_fold=bool(r["above_fold"]),
                    position=int(r["position"]),
                    image_url=str(r["image_url"]),
                )
            )
    return by_image


def _to_iso(value: Any) -> str | None:
    """Coerce sqlite timestamp values to a stable ISO-8601 string."""
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()  # type: ignore[no-any-return]
    return str(value)


def numbered(steps: Sequence[str]) -> list[str]:
    """Steps to fix as lines of text, numbered when there is more than one."""
    if len(steps) == 1:
        return list(steps)
    return [f"{number}. {step}" for number, step in enumerate(steps, start=1)]
