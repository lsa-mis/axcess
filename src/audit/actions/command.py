"""The ``axcess`` command, generated from the catalogue.

``axcess report list``, ``axcess issue show 12 axe:color-contrast``: each
action's input model gives the command its arguments (fields without a
default), its options (the rest) and its help. Every command also takes
``--json``, for an agent or a script, and ``--server``.

Results go to standard output and everything else to standard error. The exit
code says what happened (``audit.actions.client.Problem``): 0 done, 2 wrong
input, 3 Axcess is not running, 4 not found, 5 refused because of the current
state, 1 anything else. Plain help and no colour, so a screen reader and an
agent read the same lines.
"""

from __future__ import annotations

import inspect
import json
import sys
from dataclasses import asdict
from functools import partial
from typing import Annotated, Any, Literal, NoReturn, get_args, get_origin

import typer

from audit import installed_app
from audit.actions.background import start_in_background
from audit.actions.catalogue import ACTIONS, GROUPS, Action, ActionInput
from audit.actions.client import (
    ActionError,
    Problem,
    SignInNeededError,
    find_server,
    read_input,
    run_action,
)
from audit.actions.files import chosen, to_send
from audit.actions.plain import hidden_reports, text
from audit.actions.window import open_screen
from audit.config import get_settings

_PLAIN: dict[str, Any] = {
    "no_args_is_help": True,
    "add_completion": False,
    # No boxes or colour in the help, and no source code in an error.
    "rich_markup_mode": None,
    "pretty_exceptions_enable": False,
}

# What a command has besides its action's input. A command cannot have a name
# twice: Python refuses such a signature as this module loads.
_JSON = "as_json"
_SERVER = "server"
_YES = "yes"
_TO = "to"
_FILE = "file"


_JsonOption = Annotated[bool, typer.Option("--json", help="Print the result as JSON.")]
_ServerOption = Annotated[
    str | None,
    typer.Option(
        "--server",
        envvar="AXCESS_SERVER",
        help="The Axcess server's address. Left out: the one on this computer.",
    ),
]


MCP_HELP_SOURCE = """\
This command is for an AI agent's program, which starts it and talks to it.
To add Axcess to Claude Code, run this, with the path of your Axcess folder:
  claude mcp add axcess -- uv --directory /path/to/axcess run axcess mcp
For another agent, give it this command: uv --directory /path/to/axcess run axcess mcp"""

MCP_HELP_INSTALLED = """\
This command is for an AI agent's program, which starts it and talks to it.
To add Axcess to Claude Code, run this:
  claude mcp add axcess -- "{command}" mcp
For another agent, give it this command: "{command}" mcp"""


def mcp_help() -> str:
    """How to give these actions to an agent, for this copy of the command."""
    app = installed_app.find()
    if app is None:
        return MCP_HELP_SOURCE
    return MCP_HELP_INSTALLED.format(command=app.command())


def build_app(actions: tuple[Action[Any], ...] = ACTIONS) -> typer.Typer:
    app = typer.Typer(
        help=(
            "Use Axcess from a terminal: scan websites for accessibility problems and work "
            "on the reports. If Axcess is not running, it starts in the background, without "
            "a window."
        ),
        **_PLAIN,
    )
    groups: dict[str, typer.Typer] = {}
    for action in actions:
        about, verb = action.name.split(" ")
        if about not in groups:
            groups[about] = typer.Typer(help=GROUPS[about], **_PLAIN)
            app.add_typer(groups[about], name=about)
        groups[about].command(verb, help=action.summary)(_command(action))
    app.command("open", help="Open a screen of the app, for a person to look at.")(_open)
    app.command("mcp", help="Give these actions to an AI agent, as an MCP server.")(_mcp)
    return app


def _mcp(server: _ServerOption = None) -> None:
    """Runs until the agent's program ends it. Not for a person to type."""
    if sys.stdin.isatty():
        typer.echo(mcp_help(), err=True)
        raise typer.Exit(code=int(Problem.WRONG_INPUT))
    # Here, not at the top: it is slow to load, and no other command needs it.
    from audit.actions.mcp_tools import serve

    serve(server)


def _open(
    address: Annotated[
        str,
        typer.Argument(
            metavar="[ADDRESS]",
            help="A screen's address, as results show it: /scans/12. Left out: the reports.",
            show_default=False,
        ),
    ] = "/",
    link: Annotated[
        bool,
        typer.Option(
            "--link",
            help="Open nothing. Print a link that lets a browser in, once, within 10 minutes.",
        ),
    ] = False,
    as_json: _JsonOption = False,
    server: _ServerOption = None,
    dev: Annotated[
        bool, typer.Option("--dev", help="Use the frontend development server.", hidden=True)
    ] = False,
) -> None:
    try:
        opened = open_screen(
            get_settings(), address, server_address=server, link_only=link, dev=dev
        )
    except ActionError as exc:
        _fail(exc, as_json=as_json)
    if as_json:
        typer.echo(json.dumps({"result": asdict(opened)}, indent=2))
    elif opened.opened_in == "app":
        typer.echo(f"Opened in the Axcess app: {opened.app_address}")
    elif opened.opened_in == "browser":
        typer.echo(f"Opened in your browser: {opened.app_address}")
        typer.echo("If no window opened, run this again with --link.")
    else:
        if not link:
            typer.echo("No browser could be opened here. Open this link yourself:", err=True)
        # Alone on standard output, so a script or an agent can use it.
        typer.echo(opened.link)


def _command(action: Action[Any]) -> Any:
    """A function Typer can read: its signature is the action's input."""

    def command(**options: Any) -> None:
        # The action's own names first: ``report export`` has a ``file`` of its own.
        typed = {name: options.pop(name) for name in action.input.model_fields}
        as_json = options.pop(_JSON)
        address = options.pop(_SERVER)
        yes = options.pop(_YES, False)
        to = options.pop(_TO, None)
        path = options.pop(_FILE, "")
        try:
            given = read_input(action, typed)
            server = find_server(get_settings(), address, start=start_in_background)
            if action.confirm is not None and not yes:
                _ask(action.confirm(given))
            new_file = chosen(to) if action.saves_file or action.picture else None
            file = None
            if action.sends_file:
                file = to_send(path)
                typer.echo(f"Copying {file.name}. A large file takes some minutes.", err=True)
            run = partial(
                run_action,
                action,
                given,
                server,
                client="command-line",
                new_file=new_file,
                file=file,
            )
            try:
                result = run()
            except SignInNeededError as exc:
                result = run(sign_in=_ask_sign_in(exc))
        except ActionError as exc:
            _fail(exc, as_json=as_json)
        _show(action, given, result, as_json=as_json)

    parameters = [*_input_parameters(action), *_shared_parameters(action)]
    command.__signature__ = inspect.Signature(parameters)  # type: ignore[attr-defined]
    command.__annotations__ = {item.name: item.annotation for item in parameters}
    return command


def _input_parameters(action: Action[Any]) -> list[inspect.Parameter]:
    parameters = []
    for name, field in action.input.model_fields.items():
        required = field.is_required()
        # A report's number is typed the same way everywhere, also where it
        # may be left out (``axcess scan status 12``).
        if required or name == "report":
            choices = get_args(field.annotation) if get_origin(field.annotation) is Literal else ()
            one_of = f" One of: {', '.join(choices)}." if choices else ""
            several = "..." if get_origin(field.annotation) is list else ""
            info = typer.Argument(
                help=f"{field.description}{one_of}",
                metavar=f"{name.upper()}{several}",
                show_default=False,
            )
        else:
            info = typer.Option(help=field.description, show_default=field.default is not None)
        parameters.append(
            _parameter(
                name,
                Annotated[field.annotation, info],
                inspect.Parameter.empty if required else field.default,
            )
        )
    if action.sends_file:
        info = typer.Argument(help="The file to send.", metavar="FILE", show_default=False)
        parameters.append(_parameter(_FILE, Annotated[str, info], inspect.Parameter.empty))
    # Arguments first: Python refuses a signature with a default before them.
    return sorted(parameters, key=lambda item: item.default is not inspect.Parameter.empty)


def _shared_parameters(action: Action[Any]) -> list[inspect.Parameter]:
    parameters = [_parameter(_JSON, _JsonOption, False), _parameter(_SERVER, _ServerOption, None)]
    if action.confirm is not None:
        yes = typer.Option("--yes", help="Do it without asking first.")
        parameters.append(_parameter(_YES, Annotated[bool, yes], False))
    if action.saves_file or action.picture:
        to = typer.Option(
            "--to",
            help="The folder to save it in, or the new file's name. Left out: the folder you are "
            "in. No file is ever replaced.",
            show_default=False,
        )
        parameters.append(_parameter(_TO, Annotated[str | None, to], None))
    return parameters


def _parameter(name: str, annotation: Any, default: Any) -> inspect.Parameter:
    return inspect.Parameter(
        name, inspect.Parameter.KEYWORD_ONLY, default=default, annotation=annotation
    )


def _ask(question: str) -> None:
    if not sys.stdin.isatty():
        raise ActionError(
            Problem.WRONG_INPUT, f"This needs your yes. To give it, add --yes. {question}"
        )
    if not typer.confirm(question, err=True):
        raise ActionError(Problem.OTHER, "Nothing was changed.")


def _ask_sign_in(needed: SignInNeededError) -> dict[str, str]:
    """The site's user name and password. Never options: a shell keeps those."""
    if not sys.stdin.isatty():
        raise ActionError(
            needed.problem,
            f"{needed.message} Run this at a terminal, which asks for them, or use the app.",
        ) from needed
    typer.echo(needed.message, err=True)
    return {
        "user_name": typer.prompt("User name", default="", show_default=False, err=True),
        "password": typer.prompt(
            "Password (not shown)", default="", hide_input=True, show_default=False, err=True
        ),
    }


def _show(action: Action[Any], given: ActionInput, result: Any, *, as_json: bool) -> None:
    if as_json:
        # ASCII only: a control character from a page stays a harmless \\u escape.
        typer.echo(json.dumps(action.as_data(result), indent=2))
        return
    for line in action.lines(given, result):
        typer.echo(line)
    if isinstance(result, dict) and result.get("hidden_reports"):
        typer.echo(hidden_reports(result["hidden_reports"]))


def _fail(error: ActionError, *, as_json: bool) -> NoReturn:
    if as_json:
        shown = {"error": error.message, "exit_code": int(error.problem)}
        typer.echo(json.dumps(shown, indent=2), err=True)
    else:
        for line in error.message.splitlines():
            typer.echo(text(line), err=True)
    raise typer.Exit(code=int(error.problem))


app = build_app()


def main() -> None:
    try:
        # Inside the installed app: its reports, as the app window has them.
        installed_app.use_app_data_folder()
    except installed_app.InstalledAppError as exc:
        typer.echo(str(exc), err=True)
        raise SystemExit(int(Problem.OTHER)) from exc
    app()


if __name__ == "__main__":
    main()
