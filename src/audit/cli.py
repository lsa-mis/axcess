"""Command-line interface for the audit tool."""

from __future__ import annotations

import asyncio
import contextlib
import getpass
import threading
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer
from rich.console import Console
from rich.table import Table

from audit.ai.state import ai_enabled
from audit.analyzer.alfa import availability as alfa_availability
from audit.blob_store import BlobStore
from audit.config import get_settings
from audit.crawler import url_policy
from audit.crawler.orchestrator import CrawlSummary, run_crawl
from audit.db.schema import connect
from audit.exports.collector import collect_scan
from audit.exports.csv_export import render_csv
from audit.exports.its_review import render_its_review
from audit.exports.jira_export import render_jira_csv
from audit.exports.json_export import render_json
from audit.exports.markdown_report import render_markdown
from audit.exports.xlsx_export import render_xlsx
from audit.labels import CLICK_THROUGH, CLICK_THROUGH_STATE
from audit.protected.companion import (
    CompanionCrawlStats,
    CompanionError,
    CompanionTlsConfig,
    ProtectedCompanionClient,
    ProtectedCompanionRunner,
)
from audit.protected.repository import purge_expired_protected_data
from audit.protected.vaults import (
    has_irreversible_protected_vault,
    resolve_configured_protected_vault,
)
from audit.synthesizer.findings import synthesize_findings
from audit.wcag_version import DEFAULT_WCAG_VERSION, WCAG_VERSIONS, WcagVersion, is_wcag_version
from audit.web.scan_settings import build_crawl_config, limit_refusal, new_scan_form

if TYPE_CHECKING:
    from audit.web.launch import RunningServer

app = typer.Typer(
    help=(
        "Axcess, local, offline web accessibility auditor "
        "(images-of-text detection, keyboard-trap probing, and more)."
    ),
    no_args_is_help=True,
    add_completion=False,
)
console = Console()
protected_companion_app = typer.Typer(
    help=(
        "Run the paired local browser for an authorized protected scan. "
        "It never accepts site passwords, MFA factors, or browser session state."
    ),
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(protected_companion_app, name="protected-companion")


def _companion_tls(
    certificate: Path,
    private_key: Path,
    ca_bundle: Path | None,
) -> CompanionTlsConfig:
    try:
        return CompanionTlsConfig(
            certificate=certificate,
            private_key=private_key,
            ca_bundle=ca_bundle,
        )
    except CompanionError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from None


@protected_companion_app.command("pair")
def protected_companion_pair(
    server: Annotated[str, typer.Option("--server", help="Exact HTTPS Axcess service origin.")],
    enrollment_id: Annotated[str, typer.Option("--enrollment-id", help="One-time enrollment id.")],
    certificate: Annotated[
        Path,
        typer.Option(
            "--certificate",
            exists=True,
            readable=True,
            help="Local companion mTLS certificate.",
        ),
    ],
    private_key: Annotated[
        Path,
        typer.Option(
            "--private-key",
            exists=True,
            readable=True,
            help="Local companion mTLS private key.",
        ),
    ],
    ca_bundle: Annotated[
        Path | None,
        typer.Option("--ca-bundle", exists=True, readable=True, help="Optional private CA bundle."),
    ] = None,
) -> None:
    """Claim one scan-bound pairing with a one-time code entered privately."""
    tls = _companion_tls(certificate, private_key, ca_bundle)
    # The pairing code is deliberately prompted, never accepted as a command
    # argument (shell history/process listings), config value, or environment
    # variable. It is not a target password or MFA factor.
    pairing_code = getpass.getpass("One-time pairing code: ")

    async def claim() -> dict[str, object]:
        async with ProtectedCompanionClient(
            server=server, enrollment_id=enrollment_id, tls=tls
        ) as client:
            return await client.claim(pairing_code)

    try:
        response = asyncio.run(claim())
    except CompanionError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from None
    finally:
        pairing_code = ""
    console.print(
        f"[green]Paired[/green] companion for protected scan #{response.get('scan_id', '?')}. "
        "Run the companion command next to open the headed manual sign-in browser."
    )


@protected_companion_app.command("run")
def protected_companion_run(
    server: Annotated[str, typer.Option("--server", help="Exact HTTPS Axcess service origin.")],
    enrollment_id: Annotated[str, typer.Option("--enrollment-id", help="Claimed enrollment id.")],
    certificate: Annotated[
        Path,
        typer.Option(
            "--certificate",
            exists=True,
            readable=True,
            help="Local companion mTLS certificate.",
        ),
    ],
    private_key: Annotated[
        Path,
        typer.Option(
            "--private-key",
            exists=True,
            readable=True,
            help="Local companion mTLS private key.",
        ),
    ],
    ca_bundle: Annotated[
        Path | None,
        typer.Option("--ca-bundle", exists=True, readable=True, help="Optional private CA bundle."),
    ] = None,
) -> None:
    """Open a headed browser, wait for human sign-in, then crawl read-only."""
    tls = _companion_tls(certificate, private_key, ca_bundle)

    async def run() -> CompanionCrawlStats:
        async with ProtectedCompanionClient(
            server=server, enrollment_id=enrollment_id, tls=tls
        ) as client:
            return await ProtectedCompanionRunner(client).run()

    try:
        stats = asyncio.run(run())
    except KeyboardInterrupt:
        console.print("[yellow]Protected scan interrupted; browser session was closed.[/yellow]")
        raise typer.Exit(code=130) from None
    except CompanionError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from None
    console.print(
        "[green]Protected scan completed.[/green] "
        f"{stats.pages_indexed} page(s) indexed; {stats.issue_leads_indexed} issue lead(s); "
        f"{stats.images_checked} image(s) checked."
    )


@app.command("protected-maintenance")
def protected_maintenance() -> None:
    """Perform scheduled, KMS-backed seven-day protected-evidence cleanup.

    This command is intentionally independent of ``protected_scans_enabled``:
    an emergency feature disable must not suspend mandatory retention cleanup.
    It accepts no target, scan ID, KMS path, credential, or key argument. The
    deployment's reviewed vault factory is the only supported source of a
    production KMS, and output reports a count only so cron/system logs never
    become another protected-report metadata channel.
    """

    settings = get_settings()
    vault = resolve_configured_protected_vault(settings)
    if not has_irreversible_protected_vault(vault):
        console.print(
            "[red]Protected maintenance requires a configured production KMS "
            "with irreversible per-scan key destruction.[/red]"
        )
        raise typer.Exit(code=2)
    if not settings.db_path.is_file():
        console.print(
            "[red]Protected maintenance could not open the configured audit database.[/red]"
        )
        raise typer.Exit(code=1)

    conn = None
    try:
        conn = connect(settings.db_path)
        purged_scan_ids = purge_expired_protected_data(conn, vault=vault)
    except Exception:
        # KMS adapters can raise provider diagnostics containing endpoint or
        # account details. The repository has already failed closed (no row is
        # marked erased until its key revoke succeeds); keep scheduler output
        # equally non-sensitive and rely on approved deployment observability
        # to diagnose the provider integration.
        console.print(
            "[red]Protected maintenance did not complete; protected evidence "
            "was not marked erased.[/red]"
        )
        raise typer.Exit(code=1) from None
    finally:
        if conn is not None:
            conn.close()

    console.print(
        "[green]Protected maintenance completed.[/green] "
        f"{len(purged_scan_ids)} protected report(s) cryptographically erased."
    )


def _wcag_version_option(value: str) -> WcagVersion:
    """Accept exactly "2.1" or "2.2" for ``--wcag-version``."""
    value = value.strip()
    if not is_wcag_version(value):
        raise typer.BadParameter(f"must be one of {', '.join(WCAG_VERSIONS)}.")
    return value


@app.command()
def crawl(
    url: Annotated[str, typer.Argument(help="Seed URL to crawl.")],
    max_pages: Annotated[
        int | None,
        typer.Option(
            "--max-pages",
            "-n",
            min=1,
            help="Most pages to scan. The default is the app's (2,500).",
        ),
    ] = None,
    max_depth: Annotated[
        int | None,
        typer.Option(
            "--max-depth",
            "-d",
            min=1,
            help="Most links to follow from the first page. The default is the app's (10).",
        ),
    ] = None,
    include_subdomain: Annotated[
        bool, typer.Option("--include-subdomain", help="Follow links on subdomains.")
    ] = False,
    whole_host: Annotated[
        bool,
        typer.Option(
            "--whole-host",
            help=(
                "Follow every in-host link instead of staying under the seed URL's "
                "path. Default is path-scoped (e.g. /bicentennial/ crawls only that "
                "section)."
            ),
        ),
    ] = False,
    rps: Annotated[
        float, typer.Option("--rps", min=0.1, help="Max requests per second per host.")
    ] = 2.0,
    ignore_robots: Annotated[
        bool,
        typer.Option("--ignore-robots", help="Skip robots.txt (authorized testing only)."),
    ] = False,
    block: Annotated[
        list[str] | None,
        typer.Option(
            "--block",
            help=(
                "Extra URL substring never to visit, e.g. --block /admin. "
                "Repeatable. Adds to the sign-out/delete defaults."
            ),
        ),
    ] = None,
    allow_session_ending_urls: Annotated[
        bool,
        typer.Option(
            "--allow-session-ending-urls",
            help=(
                "Drop the built-in sign-out/delete blocklist. Safe for an "
                "unauthenticated scan; an authenticated one may sign itself out."
            ),
        ),
    ] = False,
    exclude: Annotated[
        list[str] | None,
        typer.Option(
            "--exclude",
            help="URL or path prefix never to visit. Repeatable.",
        ),
    ] = None,
    skip_ocr: Annotated[
        bool,
        typer.Option("--skip-ocr", help="Skip OCR (fetch + image download only)."),
    ] = False,
    skip_vlm: Annotated[
        bool,
        typer.Option("--skip-vlm", help="Skip VLM classification stage."),
    ] = False,
    skip_synthesize: Annotated[
        bool,
        typer.Option(
            "--skip-synthesize",
            help="Skip end-of-crawl finding synthesis. Run `audit synthesize` later.",
        ),
    ] = False,
    skip_axe: Annotated[
        bool,
        typer.Option(
            "--skip-axe",
            help=(
                "Skip the WCAG axe-core DOM scan. The scan adds ~50-150 ms "
                "per Playwright-rendered page and is on by default."
            ),
        ),
    ] = False,
    engine: Annotated[
        str,
        typer.Option(
            "--engine",
            help=(
                "Which rule check to run on each page: axe (the default), alfa, "
                "or both. The same choice as New scan in the app."
            ),
        ),
    ] = "axe",
    workers: Annotated[
        int | None,
        typer.Option(
            "--workers",
            help="How many pages to scan at once. The default is the app's (8).",
        ),
    ] = None,
    skip_documents: Annotated[
        bool,
        typer.Option(
            "--skip-documents",
            help="Skip the document check (the PDF and Office files pages link to).",
        ),
    ] = False,
    check_forms: Annotated[
        bool,
        typer.Option(
            "--check-forms",
            help=(
                "Run the form error check. It presses each form's submit button, "
                "so the command line runs it only when asked. New scan in the app "
                "runs it by default on public sites."
            ),
        ),
    ] = False,
    axe_level: Annotated[
        str,
        typer.Option(
            "--axe-level",
            help="WCAG level filter for axe rules: A, AA (default), or AAA.",
        ),
    ] = "AA",
    wcag_version: Annotated[
        str,
        typer.Option(
            "--wcag-version",
            help=(
                "WCAG version the level is checked against: 2.1 (default, the "
                "current U-M standard) or 2.2. Applies to axe-core and Alfa."
            ),
            callback=_wcag_version_option,
        ),
    ] = DEFAULT_WCAG_VERSION,
    skip_semantic: Annotated[
        bool,
        typer.Option(
            "--skip-semantic",
            help=(
                "Skip per-criterion semantic (LLM) analyzers. Each enabled "
                "criterion adds ~1 local Ollama call per page; default set "
                "is 10 criteria. Disable for fast iterations or when no "
                "Ollama daemon is reachable."
            ),
        ),
    ] = False,
    semantic_criteria: Annotated[
        str,
        typer.Option(
            "--semantic-criteria",
            help=(
                "Comma-separated WCAG SCs to evaluate (e.g. '2.4.4,1.3.1'). "
                "Empty = use the default Phase-9 wave-1 set."
            ),
        ),
    ] = "",
    keyboard_probe: Annotated[
        bool,
        typer.Option(
            "--keyboard-probe",
            help=(
                "Deprecated no-op: the SC 2.1.2 keyboard-trap probe now "
                "runs by default. Use --skip-keyboard to disable it."
            ),
        ),
    ] = False,
    skip_keyboard: Annotated[
        bool,
        typer.Option(
            "--skip-keyboard",
            help=(
                "Skip the SC 2.1.2 (No Keyboard Trap) dynamic probe. "
                "Saves ~1-3s per rendered page at the cost of losing "
                "bidirectional keyboard-exit review leads."
            ),
        ),
    ] = False,
    keyboard_max_focusable: Annotated[
        int,
        typer.Option(
            "--keyboard-max-focusable",
            min=5,
            max=500,
            help=(
                "Cap on how many focusable elements the keyboard probe "
                "tests per page. Default 50 covers realistic pages; raise "
                "for very dense forms, lower for fast iteration."
            ),
        ),
    ] = 50,
    skip_responsive: Annotated[
        bool,
        typer.Option(
            "--skip-responsive",
            help=(
                "Skip the responsive/zoom probe (320px reflow, ~200% zoom "
                "text clipping, WCAG text-spacing override). Saves ~1-2s "
                "per rendered page."
            ),
        ),
    ] = False,
    skip_focus: Annotated[
        bool,
        typer.Option(
            "--skip-focus",
            help=(
                "Skip the focus-obscured probe (SC 2.4.11, focusable elements "
                "hidden behind sticky/fixed overlays)."
            ),
        ),
    ] = False,
    skip_markup: Annotated[
        bool,
        typer.Option(
            "--skip-markup",
            help=(
                "Skip the page code check (fields named only by a placeholder, "
                "labels tied to no field, titles that repeat the text, text "
                "styled as a heading)."
            ),
        ),
    ] = False,
    skip_visual: Annotated[
        bool,
        typer.Option(
            "--skip-visual",
            help=(
                "Skip the visual (VLM) probe (SC 1.3.2 Meaningful Sequence). "
                "Needs a local vision model; one screenshot + VLM call per page."
            ),
        ),
    ] = False,
    skip_interaction: Annotated[
        bool,
        typer.Option(
            "--skip-interaction",
            help=(
                f"Skip {CLICK_THROUGH}, which operates each page's controls "
                "(menus, tabs, dialogs, disclosure buttons) and re-checks what "
                "they reveal. On by default: most of an application does not "
                "exist until something is clicked, so a load-state-only audit "
                "covers a fraction of what a user meets. Skipping saves one axe "
                f"run per {CLICK_THROUGH_STATE} at the cost of every defect "
                "that is only reachable that way."
            ),
        ),
    ] = False,
    skip_screenshots: Annotated[
        bool,
        typer.Option(
            "--skip-screenshots",
            help=(
                "Skip capturing an outlined location screenshot for each "
                "live-page finding. Those images are embedded in the Excel "
                "report as visual evidence; skipping saves crawl time."
            ),
        ),
    ] = False,
    skip_rendered_storage: Annotated[
        bool,
        typer.Option(
            "--no-store-rendered",
            help=(
                "Do not keep a stored copy of each page's rendered HTML. "
                "Keeps the report database smaller; the Page/DOM inspector "
                "then re-renders the live page on demand instead of opening "
                "the stored capture. Finding evidence is unaffected."
            ),
        ),
    ] = False,
    use_js: Annotated[
        bool,
        typer.Option(
            "--use-js",
            help=(
                "Deprecated no-op: every page is rendered with Playwright "
                "by default now. Use --static-only for the fast path."
            ),
        ),
    ] = False,
    static_only: Annotated[
        bool,
        typer.Option(
            "--static-only",
            help=(
                "Fast link-inventory crawl: fetch pages with plain HTTP and "
                "skip browser rendering except for SPA/WAF pages. WARNING: "
                "disables axe, keyboard, and responsive checks on every "
                "statically-fetched page, image-of-text + semantic "
                "pipelines still run."
            ),
        ),
    ] = False,
    compare_to: Annotated[
        int | None,
        typer.Option(
            "--compare-to",
            help=(
                "Scan id to diff against. Defaults to auto-discovering the most "
                "recent completed scan of the same logical site (port-tolerant "
                "on loopback hosts)."
            ),
        ),
    ] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Verbose logging.")] = False,
) -> None:
    """Crawl a site and store page records in the audit DB."""
    _ = verbose  # structlog config will consume this in Phase 2+
    # Deprecated opt-ins that are now the defaults. Accept silently so
    # existing scripts keep working; the new opt-OUTs are authoritative.
    _ = use_js
    _ = keyboard_probe
    settings = get_settings()
    settings.ensure_dirs()
    engine = engine.strip().lower()
    if engine not in {"axe", "alfa", "both"}:
        raise typer.BadParameter("must be axe, alfa or both.", param_hint="--engine")
    # The older --skip-axe: with both checks, Alfa alone; with axe alone, no
    # rule check (applied after the settings are built, below).
    if skip_axe and engine == "both":
        engine = "alfa"
    if engine in {"alfa", "both"}:
        alfa_state = alfa_availability()
        if not alfa_state.available:
            console.print(f"[red]{alfa_state.reason or 'Alfa is not installed.'}[/red]")
            raise typer.Exit(code=2)
    # New scan's choices. Everything not chosen here gets the app's default
    # (scan_settings.new_scan_form), so the same choices make the same scan
    # in the app and here.
    choices: dict[str, Any] = {
        "max_pages": max_pages,
        "max_depth": max_depth,
        "rps": rps,
        "workers": workers,
        "include_subdomain": include_subdomain,
        "whole_host": whole_host,
        "ignore_robots": ignore_robots,
        "skip_ocr": skip_ocr,
        "skip_interaction": skip_interaction,
        "skip_keyboard": skip_keyboard,
        "skip_responsive": skip_responsive,
        "skip_focus": skip_focus,
        "skip_markup": skip_markup,
        "skip_documents": skip_documents,
        "skip_visual": skip_visual,
        "skip_forms": not check_forms,
        "skip_rendered_storage": skip_rendered_storage,
        "axe_level": axe_level,
    }
    # Only when asked: left out, the desktop app's "AI features off" decides.
    if skip_vlm:
        choices["skip_vlm"] = True
    if skip_semantic:
        choices["skip_semantic"] = True
    refusal = limit_refusal(choices)
    if refusal is not None:
        console.print(f"[red]{refusal[1]}[/red]")
        raise typer.Exit(code=2)
    form = new_scan_form(
        choices,
        url=url,
        search=None,
        static_only=static_only,
        scan_engine=engine,
        wcag_version=wcag_version,
        ai_off=settings.desktop and not ai_enabled(settings),
    )
    conn = connect(settings.db_path)
    try:
        config = replace(
            build_crawl_config(form, settings),
            # What only the command line offers.
            blocked_url_patterns=(
                ()
                if allow_session_ending_urls
                else url_policy.DEFAULT_BLOCKED_URL_PATTERNS + tuple(block or ())
            ),
            excluded_scopes=tuple(exclude or ()),
            synthesize_enabled=not skip_synthesize,
            compare_to=compare_to,
            keyboard_probe_max_focusable=keyboard_max_focusable,
            capture_screenshots=not skip_screenshots,
        )
        if skip_axe and engine == "axe":
            config = replace(config, axe_enabled=False)
        if static_only:
            console.print(
                "[yellow]--static-only:[/yellow] pages are fetched without a "
                "browser, so the axe, keyboard-trap, and responsive checks "
                "are skipped on statically-fetched pages. Re-run without "
                "--static-only for full coverage."
            )
        # Override the default semantic-criteria tuple when the user
        # passed `--semantic-criteria 2.4.4,1.3.1`. Dataclass is frozen,
        # so we rebuild it via `replace()`, the orchestrator validates
        # SC formatting and logs + drops any malformed entry.
        if semantic_criteria:
            config = replace(
                config,
                semantic_criteria=tuple(
                    s.strip() for s in semantic_criteria.split(",") if s.strip()
                ),
            )
        console.print(
            f"[cyan]Starting crawl[/cyan] of {config.seed_url} (max_pages={config.max_pages})…"
        )
        try:
            summary = asyncio.run(run_crawl(conn, config))
        except KeyboardInterrupt:
            console.print("[yellow]Interrupted.[/yellow] Run again to resume.")
            raise typer.Exit(code=130) from None
        _render_summary(conn, summary)
        if summary.status != "completed":
            raise typer.Exit(code=1)
    finally:
        conn.close()


def _render_summary(conn, summary: CrawlSummary) -> None:  # type: ignore[no-untyped-def]
    row = conn.execute(
        "SELECT page_count, error_count FROM scans WHERE id = ?", (summary.scan_id,)
    ).fetchone()

    table = Table(title=f"Crawl summary (scan #{summary.scan_id})", show_header=False)
    table.add_column("metric", style="bold")
    table.add_column("value", justify="right")
    table.add_row("Seed URL", summary.seed_url)
    table.add_row("Status", summary.status)
    table.add_row("Pages fetched", str(summary.pages_fetched))
    table.add_row("Pages in DB", str(row["page_count"] if row else 0))
    table.add_row("Images persisted", str(summary.images_persisted))
    if summary.svg_text_hits:
        table.add_row("Inline SVG text hits", str(summary.svg_text_hits))
    if summary.image_errors:
        table.add_row("Image download errors", str(summary.image_errors))
    if summary.ocr_analyzed:
        table.add_row("Images OCR'd", str(summary.ocr_analyzed))
        table.add_row("Text-candidate images", str(summary.ocr_text_candidates))
    if summary.vlm_classified:
        table.add_row("Images VLM-classified", str(summary.vlm_classified))
    if summary.vlm_errors:
        table.add_row("VLM errors", str(summary.vlm_errors))
    if summary.axe_pages_scanned:
        table.add_row("Pages axe-scanned (WCAG)", str(summary.axe_pages_scanned))
        table.add_row("Axe violations total", str(summary.axe_violations_total))
    if summary.keyboard_pages_probed:
        table.add_row("Pages keyboard-probed (SC 2.1.2)", str(summary.keyboard_pages_probed))
        table.add_row("Keyboard traps total", str(summary.keyboard_traps_total))
    if summary.responsive_pages_probed:
        table.add_row(
            "Pages responsive-probed (1.4.4/.10/.12)",
            str(summary.responsive_pages_probed),
        )
        table.add_row("Responsive findings total", str(summary.responsive_findings_total))
    if summary.focus_pages_probed:
        table.add_row("Pages focus-probed (SC 2.4.11)", str(summary.focus_pages_probed))
        table.add_row("Focus-obscured findings total", str(summary.focus_findings_total))
    if summary.markup_pages_checked:
        table.add_row("Pages checked by the page code check", str(summary.markup_pages_checked))
        table.add_row("Page code check findings total", str(summary.markup_findings_total))
    if summary.visual_pages_probed:
        table.add_row("Pages visually probed (SC 1.3.2)", str(summary.visual_pages_probed))
        table.add_row("Visual-sequence findings total", str(summary.visual_findings_total))
    if summary.findings_written:
        table.add_row("Findings written", str(summary.findings_written))
        for level in ("critical", "major", "minor", "info"):
            count = summary.findings_by_severity.get(level, 0)
            if count:
                table.add_row(f"  {level}", str(count))
    if summary.compare_to_scan_id is not None:
        table.add_row("Compared against scan", f"#{summary.compare_to_scan_id}")
        table.add_row("  first-seen", str(summary.first_seen))
        table.add_row("  resolved", str(summary.resolved))
    table.add_row("Page errors", str(summary.errors))
    if summary.pages_skipped_robots:
        table.add_row("Skipped (robots.txt)", str(summary.pages_skipped_robots))
    console.print(table)


@app.command()
def synthesize(
    scan_id: Annotated[
        int | None,
        typer.Argument(help="Scan id to re-synthesize. Defaults to the latest scan."),
    ] = None,
    compare_to: Annotated[
        int | None,
        typer.Option(
            "--compare-to",
            help=(
                "Diff against this scan id and write first-seen / resolved rows "
                "to finding_history. Omit to skip history materialization."
            ),
        ),
    ] = None,
) -> None:
    """Re-compute findings for a scan without re-crawling."""
    settings = get_settings()
    conn = connect(settings.db_path)
    try:
        if scan_id is None:
            row = conn.execute("SELECT id FROM scans ORDER BY id DESC LIMIT 1").fetchone()
            if row is None:
                console.print("[yellow]No scans in the database.[/yellow]")
                raise typer.Exit(code=1)
            scan_id = int(row["id"])

        result = synthesize_findings(conn, scan_id=scan_id, compare_to=compare_to)
        conn.execute(
            "UPDATE scans SET finding_count = ? WHERE id = ?",
            (result.findings_written, scan_id),
        )

        table = Table(title=f"Synthesis complete (scan #{scan_id})", show_header=False)
        table.add_column("metric", style="bold")
        table.add_column("value", justify="right")
        table.add_row("Findings written", str(result.findings_written))
        for level in ("critical", "major", "minor", "info"):
            table.add_row(f"  {level}", str(result.by_severity.get(level, 0)))
        if compare_to is not None:
            table.add_row("Compared against scan", f"#{compare_to}")
            table.add_row("  first-seen", str(result.first_seen))
            table.add_row("  resolved", str(result.resolved))
        console.print(table)
    finally:
        conn.close()


_EXPORT_FORMATS = ("csv", "json", "jira", "markdown", "xlsx", "its")
_EXPORT_EXT = {
    "csv": "csv",
    "json": "json",
    "jira": "jira.csv",
    "markdown": "md",
    "xlsx": "xlsx",
    "its": "its.xlsx",
}


@app.command()
def export(
    scan_id: Annotated[
        int | None,
        typer.Argument(help="Scan id to export. Defaults to the latest scan."),
    ] = None,
    fmt: Annotated[
        str,
        typer.Option("--format", "-f", help="csv | json | jira | markdown | xlsx | its"),
    ] = "csv",
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            help="Output file path. Omit to write under data/exports/scan_<id>.<ext>.",
        ),
    ] = None,
    ui_base: Annotated[
        str,
        typer.Option("--ui-base", help="Base URL used in deep links inside exports."),
    ] = "http://127.0.0.1:8765",
) -> None:
    """Write a scan's findings to CSV, JSON, Jira CSV, or a Markdown report."""
    fmt_lower = fmt.lower()
    if fmt_lower not in _EXPORT_FORMATS:
        console.print(
            f"[red]Unknown --format {fmt!r}.[/red] Use one of: {', '.join(_EXPORT_FORMATS)}."
        )
        raise typer.Exit(code=2)

    settings = get_settings()
    settings.ensure_dirs()
    conn = connect(settings.db_path)
    try:
        if scan_id is None:
            row = conn.execute("SELECT id FROM scans ORDER BY id DESC LIMIT 1").fetchone()
            if row is None:
                console.print("[yellow]No scans in the database.[/yellow]")
                raise typer.Exit(code=1)
            scan_id = int(row["id"])

        # The CLI has no identity-aware-proxy assertion or protected-report
        # permission. Never let its ordinary filesystem writers become a
        # bypass for authenticated-site evidence; the browser workflow has a
        # dedicated, explicit redacted in-memory download instead.
        protected = conn.execute(
            "SELECT 1 FROM protected_scans WHERE scan_id = ?", (scan_id,)
        ).fetchone()
        if protected is not None:
            console.print(
                "[red]Protected scans cannot be exported from the CLI.[/red] "
                "Use the identity-protected redacted export in the protected report UI."
            )
            raise typer.Exit(code=1)

        scan = collect_scan(conn, scan_id, ui_base_url=ui_base)
        rendered: str | bytes
        if fmt_lower == "xlsx":
            # xlsx builds its issue table live from the open connection;
            # the blob store lets it embed per-finding evidence screenshots.
            rendered = render_xlsx(scan, conn=conn, blob_store=BlobStore(get_settings().blob_dir))
        elif fmt_lower == "its":
            # The U-M ITS Accessibility Team's template, filled in.
            rendered = render_its_review(scan, conn=conn)
        else:
            rendered = {
                "csv": render_csv,
                "json": render_json,
                "jira": render_jira_csv,
                "markdown": render_markdown,
            }[fmt_lower](scan)
    finally:
        conn.close()

    target = output or (settings.data_dir / "exports" / f"scan_{scan_id}.{_EXPORT_EXT[fmt_lower]}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(rendered, bytes):
        target.write_bytes(rendered)
    else:
        target.write_text(rendered, encoding="utf-8")
    console.print(
        f"[green]Wrote[/green] {target}  ([cyan]{fmt_lower}[/cyan], {scan.finding_count} findings)"
    )


@app.command()
def serve(
    host: Annotated[str, typer.Option("--host", help="Bind address.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", min=1, max=65535, help="Bind port.")] = 8765,
    reload: Annotated[bool, typer.Option("--reload", help="Auto-reload on code change.")] = False,
) -> None:
    """Serve the local review UI at http://HOST:PORT.

    Prints a one-time link that opens it in a browser. For another one, run
    `audit link` in a second terminal.
    """
    import uvicorn

    from audit.web.access import is_loopback_host
    from audit.web.launch import PortInUseError, exit_cleanly_on_terminate, launched

    settings = get_settings()
    # Without a token the server answers only this computer (audit.web.access),
    # so binding another address would serve nobody. Say why instead (review
    # H1, M1; the developer's decision, 2026-12-04).
    if not settings.access_token.strip() and not is_loopback_host(host):
        console.print(
            f"[red]Axcess did not start.[/red] To serve other devices at {host}, "
            "set an access token first, for example:\n"
            "  export AUDIT_ACCESS_TOKEN=$(openssl rand -hex 16)\n"
            "See docs/hosting.md. To use Axcess on this computer only, leave out --host."
        )
        raise typer.Exit(code=2)
    settings.ensure_dirs()
    console.print(
        f"[cyan]Audit UI[/cyan] serving at http://{host}:{port}  (db: {settings.db_path})"
    )
    exit_cleanly_on_terminate()
    try:
        with launched(settings, host=host, port=port) as server:
            if server is not None:
                threading.Thread(target=_print_first_link, args=(server,), daemon=True).start()
            uvicorn.run(
                "audit.web.server:app",
                host=host,
                port=port,
                reload=reload,
                log_level="warning",
            )
    except PortInUseError as exc:
        console.print(f"[red]Axcess did not start.[/red] {exc}")
        raise typer.Exit(code=1) from exc


def _print_first_link(server: RunningServer) -> None:
    """Once the server answers, print the link that opens it. Best effort."""
    from audit.web.launch import ServerNotRunningError, new_link, wait_until_ready

    if not wait_until_ready(server):
        return
    with contextlib.suppress(ServerNotRunningError):
        # ``typer.echo``, not the console: that one breaks a long line in two.
        typer.echo(
            "Open Axcess with this link. It works once, for 10 minutes. "
            f"For another, run: uv run audit link\n{new_link(server)}"
        )


@app.command()
def link(
    dev: Annotated[
        bool,
        typer.Option("--dev", help="For the frontend development server (make frontend-dev)."),
    ] = False,
) -> None:
    """Print a one-time link that opens the running Axcess in a browser.

    The link works once, for 10 minutes. The browser then stays let in until
    Axcess stops. Prints only the link, so a script or an agent can use it.
    """
    from audit.web.launch import ServerNotRunningError, new_link, read_running_server

    server = read_running_server(get_settings())
    try:
        if server is None:
            raise ServerNotRunningError
        address = (
            new_link(server, next_path="/", base="http://localhost:5173")
            if dev
            else new_link(server)
        )
    except ServerNotRunningError as exc:
        typer.echo(
            "Axcess is not running here. Start it with: make run\n"
            "If it was started with AUDIT_ACCESS_TOKEN, add ?token= and that token "
            "to its address instead.",
            err=True,
        )
        raise typer.Exit(code=3) from exc
    typer.echo(address)


@app.command()
def status() -> None:
    """Show status of the latest scan."""
    settings = get_settings()
    conn = connect(settings.db_path)
    try:
        row = conn.execute(
            "SELECT id, seed_url, status, page_count, error_count, finding_count, "
            "started_at, finished_at FROM scans ORDER BY id DESC LIMIT 1"
        ).fetchone()
        severities: dict[str, int] = {}
        if row is not None:
            cur = conn.execute(
                "SELECT severity, COUNT(*) AS n FROM findings WHERE scan_id = ? GROUP BY severity",
                (row["id"],),
            )
            severities = {r["severity"]: int(r["n"]) for r in cur}
    finally:
        conn.close()

    if row is None:
        console.print("[yellow]No scans yet.[/yellow]")
        raise typer.Exit(code=1)

    table = Table(title=f"Scan #{row['id']}", show_header=False)
    table.add_column("metric", style="bold")
    table.add_column("value")
    table.add_row("Seed URL", row["seed_url"])
    table.add_row("Status", row["status"])
    table.add_row("Pages", str(row["page_count"]))
    table.add_row("Errors", str(row["error_count"]))
    table.add_row("Findings", str(row["finding_count"]))
    for level in ("critical", "major", "minor", "info"):
        if severities.get(level):
            table.add_row(f"  {level}", str(severities[level]))
    table.add_row("Started", str(row["started_at"]))
    table.add_row("Finished", str(row["finished_at"] or "-"))
    console.print(table)


def companion_main() -> None:
    """Run the standalone local companion command.

    This is intentionally a narrow alias for ``audit protected-companion``:
    it exposes only the pre-bound pairing and headed manual-authentication
    subcommands, rather than the public crawler, exports, or database tools.
    """

    protected_companion_app()


if __name__ == "__main__":
    app()
