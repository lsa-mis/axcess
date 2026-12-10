"""The key each launch makes, ``server.json`` and one-time codes (plan, step 3b)."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path

import httpx
import pytest

from audit.config import Settings, get_settings
from audit.web import launch
from audit.web.launch import (
    KEY_ENV,
    PortInUseError,
    RunningServer,
    ServerAlreadyRunningError,
    ServerNotRunningError,
    launched,
    new_link,
    read_running_server,
    server_is_running,
    take_launch_key,
)
from audit.web.open_links import CODE_LIFETIME_S, OneTimeCodes


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("AUDIT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("AUDIT_ACCESS_TOKEN", "")
    monkeypatch.delenv(KEY_ENV, raising=False)
    return get_settings()


@pytest.fixture
def port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_a_launch_makes_a_key_for_as_long_as_it_runs(settings: Settings, port: int) -> None:
    path = settings.data_dir / "server.json"
    with launched(settings, host="127.0.0.1", port=port) as server:
        assert server is not None
        assert read_running_server(settings) == server
        assert json.loads(path.read_text())["address"] == f"http://127.0.0.1:{port}"
        if os.name == "posix":
            assert path.stat().st_mode & 0o777 == 0o600
        assert server.key not in repr(server)
        # The server process takes the key out of what its children inherit.
        assert take_launch_key() == server.key
        assert take_launch_key() == ""
    assert not path.exists()
    with launched(settings, host="127.0.0.1", port=port) as again:
        assert again is not None
        assert again.key != server.key


def test_a_hosted_launch_writes_nothing(
    settings: Settings, port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDIT_ACCESS_TOKEN", "s3cret-token")
    with launched(get_settings(), host="127.0.0.1", port=port) as server:
        assert server is None
        assert KEY_ENV not in os.environ
        assert not (settings.data_dir / "server.json").exists()


def test_a_busy_port_is_refused_before_anything_is_written(settings: Settings, port: int) -> None:
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", port))
        busy.listen()
        with pytest.raises(PortInUseError), launched(settings, host="127.0.0.1", port=port):
            pytest.fail("started on a busy port")
    assert read_running_server(settings) is None
    # The lock went with the refused start: the next one is not refused.
    assert not server_is_running(settings)


def test_one_data_folder_has_one_server(settings: Settings, port: int) -> None:
    """Two servers would both write the reports, and each would let a scan
    start while the other runs one (plan step 10)."""
    assert not server_is_running(settings)
    with launched(settings, host="127.0.0.1", port=port) as first:
        assert server_is_running(settings)
        with (
            pytest.raises(ServerAlreadyRunningError),
            launched(settings, host="127.0.0.1", port=port + 1),
        ):
            pytest.fail("a second server started on the same reports")
        # The refused start left the running server's file alone.
        assert read_running_server(settings) == first
    assert not server_is_running(settings)


def test_a_file_left_by_a_crashed_server_is_known_by_its_free_lock(settings: Settings) -> None:
    launch._write_private(
        settings.data_dir / "server.json",
        json.dumps({"address": "http://127.0.0.1:1", "pid": 1, "key": "old"}),
    )
    assert read_running_server(settings) is not None
    assert not server_is_running(settings)


def test_the_desktop_app_says_how_to_call_it(settings: Settings, port: int) -> None:
    desktop = settings.model_copy(update={"app_command": ["/opt/Axcess/Axcess"]})
    with launched(desktop, host="127.0.0.1", port=port) as server:
        assert server is not None
        assert read_running_server(desktop) == server
        assert server.app == ("/opt/Axcess/Axcess",)
    assert not (settings.data_dir / "server.json").exists()


def test_stopping_leaves_a_newer_servers_file_alone(settings: Settings, port: int) -> None:
    newer = RunningServer(address="http://127.0.0.1:1", pid=1, key="newer")
    with launched(settings, host="127.0.0.1", port=port):
        launch._write_private(
            settings.data_dir / "server.json",
            json.dumps({"address": newer.address, "pid": newer.pid, "key": newer.key}),
        )
    assert read_running_server(settings) == newer


@pytest.mark.parametrize("text", ["", "{}", "[]", '{"address": "x"}', "not json"])
def test_a_damaged_file_is_no_server(settings: Settings, text: str) -> None:
    settings.data_dir.mkdir(parents=True)
    (settings.data_dir / "server.json").write_text(text)
    assert read_running_server(settings) is None


def test_a_link_is_asked_for_with_the_key_in_a_header(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: dict[str, object] = {}

    def post(url: str, **kwargs: object) -> httpx.Response:
        sent.update(kwargs, url=url)
        return httpx.Response(
            200, json={"path": "/open?code=abc"}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(httpx, "post", post)
    server = ("http://127.0.0.1:8765", "k3y")
    assert new_link(*server) == "http://127.0.0.1:8765/open?code=abc"
    assert new_link(*server, base="http://localhost:5173") == "http://localhost:5173/open?code=abc"
    assert sent["headers"] == {"X-Access-Token": "k3y"}
    new_link(*server, client="mcp")
    assert sent["headers"] == {"X-Access-Token": "k3y", "x-axcess-client": "mcp"}
    assert sent["trust_env"] is False


def test_a_server_that_died_is_not_running(port: int) -> None:
    with pytest.raises(ServerNotRunningError):
        new_link(f"http://127.0.0.1:{port}", "k3y")


def test_a_code_works_once_and_not_for_ever() -> None:
    now = [0.0]
    codes = OneTimeCodes(clock=lambda: now[0])
    first, late = codes.make(), codes.make()
    assert codes.use(first) is True
    assert codes.use(first) is False
    assert codes.use("") is False
    now[0] = CODE_LIFETIME_S + 1
    assert codes.use(late) is False


def test_waiting_codes_are_bounded() -> None:
    codes = OneTimeCodes()
    made = [codes.make() for _ in range(150)]
    assert codes.use(made[0]) is False
    assert codes.use(made[-1]) is True
