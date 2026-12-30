"""Expert-review records layered on top of immutable scan evidence.

The crawler owns its scan tables. This module owns the deliberate human
judgement needed to turn a scan into a defensible accessibility evaluation.
It is intentionally database-first so the web UI, exports, and future
read-only MCP tools use the same scope and manual-test record.
"""

from __future__ import annotations

import gzip
import json
import sqlite3
import zlib
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from functools import cached_property
from typing import Any

from audit import click_paths, coverage_matrix, occurrence_reviews
from audit.analyzer.alfa_evidence import normalize_finding
from audit.analyzer.alfa_states import screenshot_focused
from audit.analyzer.semantic.extractor import locate_ordinals
from audit.db import repo
from audit.db.schema import has_column
from audit.extractor.html_images import ImageElement, locate_image_refs
from audit.extractor.svg_text import SvgElement, locate_inline_svg_text
from audit.image_addresses import address_sql
from audit.labels import MANUAL_RESULT_LABEL
from audit.repeat_groups import load_facts

OUTCOMES = frozenset({"not_started", "pass", "fail", "not_tested", "needs_follow_up"})
EVALUATION_STATUSES = frozenset({"draft", "in_progress", "completed"})

_COMPLETION_CONTEXT_FIELDS: tuple[tuple[str, str], ...] = (
    ("reviewer", "reviewer"),
    ("purpose", "purpose"),
    ("scope_included", "included scope"),
    ("methods_note", "methods used"),
    ("limitations", "limitations"),
)

_DEFAULT_EVALUATION: dict[str, str] = {
    "target_standard": "WCAG 2.2",
    "target_level": "AA",
    "purpose": "",
    "scope_included": "",
    "scope_excluded": "",
    "sample_description": "",
    "reviewer": "",
    "methods_note": "",
    "limitations": "",
    "status": "draft",
}


class EvaluationCompletionError(ValueError):
    """An evaluation cannot enter or remain in an invalid completed state."""

    def __init__(self, blockers: list[str]) -> None:
        self.blockers = tuple(blockers)
        super().__init__("Evaluation cannot be completed. " + " ".join(blockers))


def get_evaluation(conn: sqlite3.Connection, scan_id: int) -> dict[str, Any]:
    """Return the persisted evaluation or a non-persisted WCAG 2.2 AA draft."""
    row = conn.execute(
        "SELECT id, scan_id, target_standard, target_level, purpose, scope_included, "
        "scope_excluded, sample_description, reviewer, methods_note, limitations, "
        "status, created_at, updated_at FROM evaluation_reports WHERE scan_id = ?",
        (scan_id,),
    ).fetchone()
    if row is not None:
        return {**dict(row), "exists": True}
    return {
        "id": None,
        "scan_id": scan_id,
        **_DEFAULT_EVALUATION,
        "created_at": None,
        "updated_at": None,
        "exists": False,
    }


def upsert_evaluation(
    conn: sqlite3.Connection,
    scan_id: int,
    values: dict[str, str],
) -> dict[str, Any]:
    """Create or update the evaluation metadata for one scan."""
    merged = {**_DEFAULT_EVALUATION, **values}
    if merged["target_level"] not in {"A", "AA", "AAA"}:
        raise ValueError("target_level must be A, AA, or AAA")
    if merged["status"] not in EVALUATION_STATUSES:
        raise ValueError("invalid evaluation status")
    if merged["status"] == "completed":
        blockers = evaluation_completion_blockers(conn, scan_id, merged)
        if blockers:
            raise EvaluationCompletionError(blockers)
    conn.execute(
        """
        INSERT INTO evaluation_reports (
            scan_id, target_standard, target_level, purpose, scope_included,
            scope_excluded, sample_description, reviewer, methods_note,
            limitations, status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(scan_id) DO UPDATE SET
            target_standard = excluded.target_standard,
            target_level = excluded.target_level,
            purpose = excluded.purpose,
            scope_included = excluded.scope_included,
            scope_excluded = excluded.scope_excluded,
            sample_description = excluded.sample_description,
            reviewer = excluded.reviewer,
            methods_note = excluded.methods_note,
            limitations = excluded.limitations,
            status = excluded.status,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            scan_id,
            merged["target_standard"],
            merged["target_level"],
            merged["purpose"],
            merged["scope_included"],
            merged["scope_excluded"],
            merged["sample_description"],
            merged["reviewer"],
            merged["methods_note"],
            merged["limitations"],
            merged["status"],
        ),
    )
    return get_evaluation(conn, scan_id)


def _ensure_evaluation_id(conn: sqlite3.Connection, scan_id: int) -> int:
    evaluation = get_evaluation(conn, scan_id)
    if evaluation["id"] is None:
        evaluation = upsert_evaluation(conn, scan_id, {})
    return int(evaluation["id"])


def list_manual_checks(conn: sqlite3.Connection, scan_id: int) -> list[dict[str, Any]]:
    """Return the complete WCAG A/AA matrix with persisted expert outcomes."""
    evaluation = get_evaluation(conn, scan_id)
    result_rows: list[sqlite3.Row] = []
    evidence_by_result: dict[int, list[dict[str, Any]]] = defaultdict(list)
    if evaluation["id"] is not None:
        result_rows = conn.execute(
            "SELECT id, criterion_sc, outcome, rationale, tested_at, updated_at "
            "FROM manual_check_results WHERE evaluation_report_id = ?",
            (evaluation["id"],),
        ).fetchall()
        evidence_rows = conn.execute(
            """
            SELECT e.id, e.manual_check_result_id, e.page_id, e.evidence_url,
                   e.note, e.created_at, p.url_normalized AS page_url
              FROM manual_check_evidence e
              LEFT JOIN pages p ON p.id = e.page_id
             WHERE e.manual_check_result_id IN (
                 SELECT id FROM manual_check_results WHERE evaluation_report_id = ?
             )
             ORDER BY e.id
            """,
            (evaluation["id"],),
        ).fetchall()
        for row in evidence_rows:
            evidence_by_result[int(row["manual_check_result_id"])].append(dict(row))
    by_sc = {str(row["criterion_sc"]): row for row in result_rows}
    checks: list[dict[str, Any]] = []
    for criterion in coverage_matrix.load_matrix():
        result = by_sc.get(criterion.sc)
        result_id = int(result["id"]) if result is not None else None
        checks.append(
            {
                "criterion": {
                    "sc": criterion.sc,
                    "name": criterion.name,
                    "level": criterion.level,
                    "method": criterion.method,
                    "confidence": criterion.confidence,
                    "automated_check": criterion.automated_check,
                    "manual_check": criterion.manual_check,
                },
                "result_id": result_id,
                "outcome": str(result["outcome"]) if result is not None else "not_started",
                "rationale": str(result["rationale"]) if result is not None else "",
                "tested_at": result["tested_at"] if result is not None else None,
                "updated_at": result["updated_at"] if result is not None else None,
                "evidence": evidence_by_result.get(result_id, []) if result_id is not None else [],
            }
        )
    return checks


def evaluation_completion_blockers(
    conn: sqlite3.Connection,
    scan_id: int,
    record: dict[str, Any],
) -> list[str]:
    """Explain every bounded condition preventing a final evaluation.

    A final state is a claim about review completeness, not merely a display
    preference. Required context must be explicit, every WCAG matrix row must
    have a terminal expert decision, and each decision must explain its basis.
    A ``not_tested`` rationale is the criterion-level documentation of that
    evaluation limitation; the report-level limitations field is required too.
    """

    blockers: list[str] = []
    missing_context = [
        label
        for field, label in _COMPLETION_CONTEXT_FIELDS
        if not str(record.get(field) or "").strip()
    ]
    if missing_context:
        blockers.append("Still to write: " + ", ".join(missing_context) + ".")

    checks = list_manual_checks(conn, scan_id)
    not_started = [
        check["criterion"]["sc"] for check in checks if check["outcome"] == "not_started"
    ]
    needs_follow_up = [
        check["criterion"]["sc"] for check in checks if check["outcome"] == "needs_follow_up"
    ]
    missing_rationale = [
        check["criterion"]["sc"]
        for check in checks
        if check["outcome"] != "not_started" and not str(check["rationale"] or "").strip()
    ]
    if not_started:
        blockers.append(_criterion_blocker(not_started, "not started"))
    if needs_follow_up:
        blockers.append(_criterion_blocker(needs_follow_up, "with the result Needs follow-up"))
    if missing_rationale:
        blockers.append(_criterion_blocker(missing_rationale, "without a reason"))
    return blockers


def _criterion_blocker(criteria: list[str], description: str) -> str:
    """Return a bounded completion message with useful example criterion IDs."""

    preview = ", ".join(criteria[:5])
    suffix = f", and {len(criteria) - 5} more" if len(criteria) > 5 else ""
    noun = "check" if len(criteria) == 1 else "checks"
    return f"{len(criteria)} manual {noun} {description}: {preview}{suffix}."


def list_manual_check_outcomes(conn: sqlite3.Connection, scan_id: int) -> list[dict[str, Any]]:
    """Return the WCAG matrix without loading any free-text review evidence.

    This projection is for constrained workflows such as protected reports,
    where an outcome is safe to retain but an evaluator's rationale, page
    reference, or evidence note must not be read from the public-report
    tables. It intentionally does *not* call :func:`list_manual_checks`.
    """

    # Do not use ``get_evaluation`` here. It intentionally selects the
    # public-report scope, reviewer, methods, and limitation prose, which a
    # protected outcome-only view must neither return *nor load at all*.
    evaluation_row = conn.execute(
        "SELECT id FROM evaluation_reports WHERE scan_id = ?", (scan_id,)
    ).fetchone()
    result_rows: list[sqlite3.Row] = []
    if evaluation_row is not None:
        result_rows = conn.execute(
            "SELECT criterion_sc, outcome, tested_at, updated_at "
            "FROM manual_check_results WHERE evaluation_report_id = ?",
            (int(evaluation_row["id"]),),
        ).fetchall()
    by_sc = {str(row["criterion_sc"]): row for row in result_rows}
    checks: list[dict[str, Any]] = []
    for criterion in coverage_matrix.load_matrix():
        result = by_sc.get(criterion.sc)
        checks.append(
            {
                "criterion": {
                    "sc": criterion.sc,
                    "name": criterion.name,
                    "level": criterion.level,
                    "method": criterion.method,
                    "manual_check": criterion.manual_check,
                },
                "outcome": str(result["outcome"]) if result is not None else "not_started",
                "tested_at": result["tested_at"] if result is not None else None,
                "updated_at": result["updated_at"] if result is not None else None,
            }
        )
    return checks


def _check_there_is_one(criterion_sc: str) -> None:
    if coverage_matrix.by_sc(criterion_sc) is None:
        raise ValueError(
            f"There is no manual check for “{criterion_sc}”. They are for the WCAG 2.2 criteria "
            "of Level A and AA."
        )


def update_manual_check(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    criterion_sc: str,
    outcome: str,
    rationale: str,
) -> dict[str, Any]:
    """Persist an expert outcome after validating it against the coverage matrix."""
    _check_there_is_one(criterion_sc)
    if outcome not in OUTCOMES:
        raise ValueError("Unknown manual-check outcome")
    rationale = rationale.strip()
    if outcome != "not_started" and not rationale:
        raise ValueError("Give a reason. Pass, Fail, Not tested and Needs follow-up need one.")
    current_evaluation = get_evaluation(conn, scan_id)
    if current_evaluation["status"] == "completed" and outcome in {
        "not_started",
        "needs_follow_up",
    }:
        raise EvaluationCompletionError(
            [
                "Set the expert review back to In progress before you set a manual check to "
                f"{MANUAL_RESULT_LABEL[outcome]}."
            ]
        )
    evaluation_id = _ensure_evaluation_id(conn, scan_id)
    conn.execute(
        """
        INSERT INTO manual_check_results (
            evaluation_report_id, criterion_sc, outcome, rationale, tested_at
        )
        VALUES (?, ?, ?, ?, CASE WHEN ? = 'not_started' THEN NULL ELSE CURRENT_TIMESTAMP END)
        ON CONFLICT(evaluation_report_id, criterion_sc) DO UPDATE SET
            outcome = excluded.outcome,
            rationale = excluded.rationale,
            tested_at = CASE
                WHEN excluded.outcome = 'not_started' THEN NULL
                ELSE CURRENT_TIMESTAMP
            END,
            updated_at = CURRENT_TIMESTAMP
        """,
        (evaluation_id, criterion_sc, outcome, rationale, outcome),
    )
    return next(
        check
        for check in list_manual_checks(conn, scan_id)
        if check["criterion"]["sc"] == criterion_sc
    )


def update_manual_check_outcome_only(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    criterion_sc: str,
    outcome: str,
) -> dict[str, Any]:
    """Persist a bounded manual result without accepting or loading prose.

    Existing public-report free text is overwritten with an empty rationale on
    this specific result. The function neither selects nor returns evidence
    rows, so callers can safely use it at a protected-report boundary.
    """

    _check_there_is_one(criterion_sc)
    if outcome not in OUTCOMES:
        raise ValueError("Unknown manual-check outcome")
    # This dedicated helper avoids reading or copying an existing public
    # evaluation record's free-text fields into a protected workflow.
    evaluation_id = _ensure_evaluation_id_outcome_only(conn, scan_id)
    conn.execute(
        """
        INSERT INTO manual_check_results (
            evaluation_report_id, criterion_sc, outcome, rationale, tested_at
        )
        VALUES (?, ?, ?, '', CASE WHEN ? = 'not_started' THEN NULL ELSE CURRENT_TIMESTAMP END)
        ON CONFLICT(evaluation_report_id, criterion_sc) DO UPDATE SET
            outcome = excluded.outcome,
            rationale = '',
            tested_at = CASE
                WHEN excluded.outcome = 'not_started' THEN NULL
                ELSE CURRENT_TIMESTAMP
            END,
            updated_at = CURRENT_TIMESTAMP
        """,
        (evaluation_id, criterion_sc, outcome, outcome),
    )
    return next(
        check
        for check in list_manual_check_outcomes(conn, scan_id)
        if check["criterion"]["sc"] == criterion_sc
    )


def _ensure_evaluation_id_outcome_only(conn: sqlite3.Connection, scan_id: int) -> int:
    """Return/create an evaluation row without selecting its prose fields."""

    row = conn.execute("SELECT id FROM evaluation_reports WHERE scan_id = ?", (scan_id,)).fetchone()
    if row is not None:
        return int(row["id"])
    cur = conn.execute("INSERT INTO evaluation_reports (scan_id) VALUES (?)", (scan_id,))
    if cur.lastrowid is None:  # pragma: no cover - SQLite insert invariant
        raise RuntimeError("manual outcome evaluation record was not created")
    return int(cur.lastrowid)


def add_manual_evidence(
    conn: sqlite3.Connection,
    *,
    scan_id: int,
    criterion_sc: str,
    note: str,
    page_id: int | None,
    evidence_url: str,
) -> dict[str, Any]:
    """Attach a bounded expert note to one manual criterion.

    If a page is referenced, it must belong to the report's scan. This is the
    same scope guard used by the page-evidence endpoint.
    """
    _check_there_is_one(criterion_sc)
    if page_id is not None:
        row = conn.execute(
            "SELECT 1 FROM pages WHERE id = ? AND scan_id = ?", (page_id, scan_id)
        ).fetchone()
        if row is None:
            raise ValueError("This page is not part of this report.")
    evaluation_id = _ensure_evaluation_id(conn, scan_id)
    conn.execute(
        "INSERT INTO manual_check_results (evaluation_report_id, criterion_sc) VALUES (?, ?) "
        "ON CONFLICT(evaluation_report_id, criterion_sc) DO NOTHING",
        (evaluation_id, criterion_sc),
    )
    result = conn.execute(
        "SELECT id FROM manual_check_results WHERE evaluation_report_id = ? AND criterion_sc = ?",
        (evaluation_id, criterion_sc),
    ).fetchone()
    if result is None:  # pragma: no cover - protected by INSERT above
        raise RuntimeError("Could not create manual check record")
    cur = conn.execute(
        "INSERT INTO manual_check_evidence (manual_check_result_id, page_id, evidence_url, note) "
        "VALUES (?, ?, ?, ?)",
        (int(result["id"]), page_id, evidence_url, note),
    )
    evidence = conn.execute(
        "SELECT id, manual_check_result_id, page_id, evidence_url, note, created_at "
        "FROM manual_check_evidence WHERE id = ?",
        (cur.lastrowid,),
    ).fetchone()
    if evidence is None:  # pragma: no cover - protected by INSERT above
        raise RuntimeError("Could not create manual evidence record")
    return dict(evidence)


def get_page_evidence(
    conn: sqlite3.Connection, *, scan_id: int, page_id: int
) -> dict[str, Any] | None:
    """Return scan-scoped page metadata and its machine evidence."""
    page = conn.execute(
        "SELECT id, scan_id, url_normalized, title, status_code, render_mode, fetched_at "
        "FROM pages WHERE id = ? AND scan_id = ?",
        (page_id, scan_id),
    ).fetchone()
    if page is None:
        return None
    findings = [
        normalize_finding(dict(row))
        for row in conn.execute(
            f"""
            SELECT id, pipeline, rule_id, criterion_sc, wcag_sc, wcag_level,
                   impact, help, target_selector, failure_summary, html_snippet,
                   status, screenshot_hash, before_screenshot_hash,
                   engine_outcome, engine_evidence_json,
                   -- The control operated before this markup existed. Without
                   -- it the evidence page lists a dialog that does not exist
                   -- until something is clicked, alongside findings that are
                   -- present on load, with nothing to tell them apart.
                   revealed_by,
                   -- Every control to operate, in order, ending with that one:
                   -- the last is not on the page before the others are clicked.
                   {click_paths.saved_sql(conn)} AS click_path,
                   -- Which captured state to open in the inspector. The label
                   -- above cannot decide that on its own: several controls on
                   -- a page can answer to the same name.
                   revealed_state_key
              FROM page_a11y_findings a
             -- "+": by page, never the whole report (as in pages_queries._page_rows).
             WHERE page_id = ? AND +scan_id = ?
             ORDER BY CASE impact WHEN 'critical' THEN 0 WHEN 'serious' THEN 1
                                  WHEN 'moderate' THEN 2 WHEN 'minor' THEN 3 ELSE 4 END,
                      id
            """,  # noqa: S608, a fixed string
            (page_id, scan_id),
        ).fetchall()
    ]
    # Whether each screenshot was taken with focus on the element, so the
    # page can say so beside it (alfa_states.screenshot_focused).
    config = _scan_config(conn, scan_id)
    for finding in findings:
        finding["click_path"] = click_paths.read(finding["click_path"])
        finding["screenshot_focused"] = bool(finding.get("screenshot_hash")) and (
            screenshot_focused(config, str(finding["pipeline"]), str(finding["rule_id"]))
        )
    images = [
        dict(row)
        for row in conn.execute(
            f"""
            SELECT pi.id AS occurrence_id, pi.alt_text, pi.context_snippet,
                   pi.position, pi.above_fold, i.content_hash,
                   {address_sql(conn)} AS src_url_canonical, i.mime,
                   a.ocr_text, a.vlm_classification, a.vlm_rationale
              FROM page_images pi
              JOIN images i ON i.id = pi.image_id
              LEFT JOIN analyses a ON a.image_id = i.id
             WHERE pi.page_id = ?
             ORDER BY pi.position, a.analyzed_at DESC
            """,  # noqa: S608, a fixed string
            (page_id,),
        ).fetchall()
    ]
    # What each occurrence is: its issue type, so the inspector can outline the
    # occurrences of the one it was opened from (an image the scan made no
    # finding for has none), and what its review needs to know to find others
    # of the same kind and to name one (``audit.repeat_groups``).
    saved = SavedPage(conn, page_id)
    finding_facts, image_facts = load_facts(
        conn,
        scan_id,
        finding_ids=[int(finding["id"]) for finding in findings],
        page_image_ids=[int(image["occurrence_id"]) for image in images],
        page=saved,
    )
    for finding in findings:
        finding.update(asdict(finding_facts[int(finding["id"])]))
    for image in images:
        image.update(asdict(image_facts[int(image["occurrence_id"])]))
    # Whether a fix suggestion can be asked for each occurrence, by the rule
    # the suggestion service applies, so a screen never offers a button that
    # is refused.
    from audit.suggest.context import suggestable

    finding_ok, image_ok = suggestable(
        conn,
        scan_id,
        rules=[(str(f["pipeline"]), str(f["rule_id"])) for f in findings],
        image_issue_keys=[image["issue_key"] for image in images],
    )
    for finding, can in zip(findings, finding_ok, strict=True):
        finding["can_suggest"] = can
    for image, can in zip(images, image_ok, strict=True):
        image["can_suggest"] = can
    # The saved copy is the exact document the image check and the AI review
    # read, so their own walks over it give back the element each occurrence
    # came from. Read only when something needs it.
    for finding in findings:
        finding["element_place"] = None
    for image in images:
        image["locator"] = None
        image["hidden_in_copy"] = False
    ordinal = [
        f
        for f in findings
        if f["pipeline"] == "semantic"
        and not f.get("revealed_state_key")
        and "[ord=" in (f.get("target_selector") or "")
    ]
    if (images or ordinal) and saved.copy is not None:
        _add_element_places(saved.copy[0], ordinal)
        _add_image_locators(saved, images)
    # A person's review of each occurrence (decision, issue notes), which
    # the inspector shows and edits beside the circled element. None when
    # there is no review, or the reviews cannot be read.
    by_finding, by_image = occurrence_reviews.reviews_for_page(
        conn, scan_id=scan_id, page_id=page_id
    )
    for finding in findings:
        finding["review"] = by_finding.get(int(finding["id"]))
    for image in images:
        image["review"] = by_image.get(int(image["occurrence_id"]))
    return {"page": dict(page), "a11y_findings": findings, "image_occurrences": images}


def saved_copy(
    conn: sqlite3.Connection, page_id: int, state_key: str = ""
) -> tuple[bytes, str] | None:
    """The page as the scan read it, and the address it was read at.

    With ``state_key``, as it was in that page state.

    None if it was not kept, or is damaged.
    """
    if state_key:
        row = conn.execute(
            """
            SELECT d.dom, p.final_url, p.url_normalized
              FROM pages p
              JOIN page_dom_states d ON d.page_id = p.id
             WHERE p.id = ? AND d.state_key = ?
            """,
            (page_id, state_key),
        ).fetchone()
    else:
        # On its own: a database from before the page states has the pages too.
        row = conn.execute(
            "SELECT rendered_html, final_url, url_normalized FROM pages WHERE id = ?", (page_id,)
        ).fetchone()
    body = _unpacked(row[0]) if row is not None else None
    return None if body is None else (body, str(row[1] or row[2]))


def saved_frames(conn: sqlite3.Connection, scan_id: int, page_id: int) -> list[bytes]:
    """The code of each frame on the page as it loaded, without the damaged ones."""
    if not has_column(conn, "page_frames", "html"):
        return []
    frames = repo.page_frames(conn, scan_id=scan_id, page_id=page_id)
    return [body for frame in frames if (body := _unpacked(frame.html)) is not None]


def _unpacked(saved: bytes | None) -> bytes | None:
    """``gzip`` raises any of these three, by where the damage is."""
    try:
        return None if saved is None else gzip.decompress(saved)
    except (OSError, EOFError, zlib.error):
        return None


def _add_element_places(body: bytes, findings: list[dict[str, Any]]) -> None:
    """Name the element each AI review ``[ord=N]`` finding is about.

    The inspector finds it by its index among elements of its tag, after
    checking the count. A finding the walk cannot confirm keeps no place and
    is located by its markup, as before.
    """
    if not findings:
        return
    places = locate_ordinals(
        body,
        [
            (
                str(f["rule_id"]).removeprefix("semantic:"),
                str(f["target_selector"]),
                str(f.get("html_snippet") or ""),
            )
            for f in findings
        ],
    )
    for finding, place in zip(findings, places, strict=True):
        if place is not None:
            finding["element_place"] = {
                "selector": place.selector,
                "index": place.index,
                "total": place.total,
            }


class SavedPage:
    """A page as the scan saved it. What is asked of its copy is read once.

    The page inspector looks for each image on the copy twice: to outline it, and to
    leave out of its title what somebody typed (:mod:`audit.typed_text`). Each time took
    a reading of the whole copy (2026-12-24).
    """

    def __init__(self, conn: sqlite3.Connection, page_id: int) -> None:
        self.id = page_id
        self._conn = conn

    @cached_property
    def copy(self) -> tuple[bytes, str] | None:
        """:func:`saved_copy` of the page as it loaded."""
        return saved_copy(self._conn, self.id)

    @cached_property
    def _images(self) -> tuple[dict[int, ImageElement], dict[int, SvgElement]]:
        if self.copy is None:
            return {}, {}
        body, base_url = self.copy
        return locate_image_refs(body, base_url), locate_inline_svg_text(body)

    def elements_of(
        self, images: Sequence[Mapping[str, Any]]
    ) -> list[ImageElement | SvgElement | None]:
        """The element of the copy that each of these image occurrences came from.

        Running the extractor's own walk over the copy again gives back each
        stored position's element. None when the copy and the stored occurrence
        disagree, never a guess.
        """
        refs, svgs = self._images
        found: list[ImageElement | SvgElement | None] = []
        for image in images:
            position = int(image["position"])
            # The extractor stores inline SVG hits after every image reference.
            if position < len(refs):
                element = refs[position]
                found.append(element if element.alt == image["alt_text"] else None)
            else:
                svg = svgs.get(position - len(refs))
                same = svg is not None and svg.visible_text == image["context_snippet"]
                found.append(svg if same else None)
        return found


def _add_image_locators(page: SavedPage, images: list[dict[str, Any]]) -> None:
    """Say where in the saved copy each image occurrence is.

    The inspector finds the element by its index among elements of its kind and
    checks the count and the attribute before outlining it. One that the copy
    does not have at its place gets no locator; the inspector then says it could
    not find it rather than guess.
    """
    if not images:
        return
    for image, element in zip(images, page.elements_of(images), strict=True):
        if element is None:
            continue
        if element.place is None:
            # A <noscript> or <template> copy (in practice the no-script
            # fallback of a lazy-loaded image): not in the copy shown.
            image["hidden_in_copy"] = True
            continue
        kind, candidate, text = (
            (element.tag, element.candidate, None)
            if isinstance(element, ImageElement)
            else ("svg", None, element.visible_text)
        )
        image["locator"] = {
            "kind": kind,
            "index": element.place.index,
            "total": element.place.total,
            "candidate": candidate,
            "text": text,
        }


def _scan_config(conn: sqlite3.Connection, scan_id: int) -> dict[str, Any]:
    """A scan's stored settings, or an empty dict when unreadable."""
    row = conn.execute("SELECT config_json FROM scans WHERE id = ?", (scan_id,)).fetchone()
    try:
        config = json.loads(row[0]) if row is not None and row[0] else {}
    except (TypeError, ValueError):
        return {}
    return config if isinstance(config, dict) else {}
