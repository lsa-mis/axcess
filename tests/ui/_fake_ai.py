"""A stand-in for the private AI program, for route tests.

``LlamaRuntime`` downloads llama.cpp and runs it in a sandbox, and a size is
several gigabytes. This one downloads nothing and starts nothing: it only
remembers what was asked. Files a person adds are still real, so a test copies
a tiny one in through the app's own route.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from audit.ai import hardware, manager
from audit.ai.catalog import ModelEntry
from audit.ai.downloader import PausedError, model_present
from audit.ai.runtime import LlamaRuntime
from audit.ai.sandbox import IsolationError

COMPUTER = hardware.Hardware(
    memory_bytes=16 * 1024**3,
    free_disk_bytes=200 * 10**9,
    apple_silicon=False,
    gpu=None,
    os="linux",
    arch="x64",
)


class FakeLlamaRuntime(LlamaRuntime):
    def __init__(self, *args: Any, **options: Any) -> None:
        super().__init__(*args, **options)
        self.downloaded: set[str] = set()
        self.runs: list[str] = []
        #: Why it cannot start, for a test to set.
        self.refuses: str | None = None
        #: A download goes on only once this is set.
        self.let_through = threading.Event()

    def pull(
        self,
        _models: Path,
        model: ModelEntry,
        progress: Callable[[int, int], None],
        cancel: threading.Event,
    ) -> None:
        progress(model.size // 4, model.size)
        while not self.let_through.wait(0.02):
            if cancel.is_set():
                raise PausedError
        progress(model.size, model.size)
        self.downloaded.add(model.tag)

    def download_remaining(self) -> int:
        return 0

    def download(self, *_args: Any, **_options: Any) -> None:
        return

    def installed(self) -> bool:
        return bool(self.downloaded)

    def separate_gpu_memory(self) -> int:
        return 0

    def has_model(self, model: ModelEntry) -> bool:
        return model.tag in self.downloaded or model_present(self.models_dir, model)

    def require_isolation(self) -> None:
        return

    def start(self, models: Iterable[ModelEntry], *_args: Any, **_options: Any) -> str:
        if self.refuses:
            self.isolation_reason = self.refuses
            raise IsolationError(self.refuses, "AI was not started.")
        self.isolation_reason = None
        self.runs = [model.served_name for model in models]
        self.socket_path = str(self._socket())
        return self.socket_path

    def running(self) -> bool:
        return bool(self.runs)

    def stop(self) -> None:
        self.runs = []

    def remove(self) -> None:
        super().remove()
        self.downloaded = set()


def use_fake_ai(setattr_: Callable[[Any, str, Any], None]) -> list[FakeLlamaRuntime]:
    """Make the desktop app use the stand-in. The list gets each one it makes."""
    made: list[FakeLlamaRuntime] = []

    class Runtime(FakeLlamaRuntime):
        def __init__(self, *args: Any, **options: Any) -> None:
            super().__init__(*args, **options)
            made.append(self)

    class Installer(manager.Installer):
        def __init__(self, *args: Any, **options: Any) -> None:
            super().__init__(*args, **options, pull=made[-1].pull)

    setattr_(manager, "LlamaRuntime", Runtime)
    setattr_(manager, "Installer", Installer)
    setattr_(manager.hw, "probe", lambda _folder: COMPUTER)
    return made
