"""The ``audit`` command: start the server, and look after hosted sign-in scans.

To scan sites and work on reports from a terminal, use ``axcess``
(``audit.actions.command``), which does it through the server as the app
window does. The old ``crawl``, ``export``, ``status`` and ``synthesize``
commands read and wrote the database themselves, a second way to do the same
things; they were removed in plan step 13 (2026-12-10).
"""

from __future__ import annotations

import asyncio
import contextlib
import getpass
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer
from rich.console import Console

from audit.config import get_settings
from audit.db.schema import connect
from audit.labels import left_out_lines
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

if TYPE_CHECKING:
    from audit.web.launch import RunningServer

app = typer.Typer(
    help=(
        "Start the Axcess server, and look after hosted sign-in scans. To scan sites "
        "and work on reports from a terminal, use the axcess command."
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
    for line in left_out_lines(**stats.left_out.model_dump()):
        console.print(line)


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


@app.command()
def serve(
    host: Annotated[str, typer.Option("--host", help="Bind address.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", min=1, max=65535, help="Bind port.")] = 8765,
    reload: Annotated[bool, typer.Option("--reload", help="Auto-reload on code change.")] = False,
) -> None:
    """Serve the local review UI at http://HOST:PORT.

    Prints a one-time link that opens it in a browser. To open it again, run
    `axcess open` in a second terminal.
    """
    import uvicorn

    from audit.web.access import is_loopback_host
    from audit.web.launch import (
        PortInUseError,
        ServerAlreadyRunningError,
        exit_cleanly_on_terminate,
        launched,
    )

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
    except (PortInUseError, ServerAlreadyRunningError) as exc:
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
            "To open Axcess again, run: uv run axcess open\n"
            f"{new_link(server.address, server.key)}"
        )


def companion_main() -> None:
    """Run the standalone local companion command.

    This is intentionally a narrow alias for ``audit protected-companion``:
    it exposes only the pre-bound pairing and headed manual-authentication
    subcommands, rather than the public crawler, exports, or database tools.
    """

    protected_companion_app()


if __name__ == "__main__":
    app()
