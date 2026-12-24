"""``--part 2/4``: run one part of the tests, so several jobs can share them.

The browser tests take about half an hour one after the other. CI runs them as
four jobs side by side instead (.github/workflows/ci.yml)::

    pytest tests/ui -m browser --part 2/4

Every job deals all the test files out in the same way and keeps its own
share. Together the parts run each test exactly once, and a new or renamed
file needs no entry anywhere. A file is never split: its tests share a browser.

A part that does not exist, or that no file is left for, is an error. A job
that ran nothing would look like a pass.
"""

from __future__ import annotations

import argparse
import re
from collections import Counter
from collections.abc import Mapping

import pytest

# How long a test takes on GitHub, in seconds (measured on 2026-12-23). This
# only decides how even the parts are, never which tests run: a file that is
# renamed counts as 2 again. Most files are near 2. Listed are the five that 2
# is most wrong about. With them, and as tests come and go, the longest of four
# parts is about 11% over an even split; counting every test as 2 makes it 26%.
_SECONDS_A_TEST = 2
_SLOWER_FILES = {
    "tests/ui/test_wcag_aaa.py": 9,
    "tests/ui/test_inspector_revealed_state.py": 6,
    "tests/ui/test_fix_suggestion_ui.py": 5,
    "tests/ui/test_inspector_review.py": 4,
    "tests/ui/test_report_images_browser.py": 4,
}

_SUMMARY = pytest.StashKey[str]()


def deal_files(tests: Mapping[str, int], parts: int) -> list[list[str]]:
    """Deal out the files so that the parts take about as long as each other.

    ``tests`` is the number of tests in each file. The longest file goes
    first, and each goes to the part with the least work so far. Only names
    and numbers count, not the order they come in, so every job gets the same
    answer.
    """
    seconds = {
        file: count * _SLOWER_FILES.get(file, _SECONDS_A_TEST) for file, count in tests.items()
    }
    dealt: list[list[str]] = [[] for _ in range(parts)]
    work = [0] * parts
    for file in sorted(seconds, key=lambda file: (-seconds[file], file)):
        least = work.index(min(work))
        dealt[least].append(file)
        work[least] += seconds[file]
    return dealt


def read_part(text: str) -> tuple[int, int]:
    """``"2/4"`` as ``(2, 4)``. Anything that is not a part is refused."""
    match = re.fullmatch(r"([0-9]+)/([0-9]+)", text)
    part, parts = (int(match[1]), int(match[2])) if match else (0, 0)
    if not 1 <= part <= parts:
        raise argparse.ArgumentTypeError(f"{text!r} is not a part, such as 2/4 (part 2 of 4)")
    return part, parts


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--part",
        type=read_part,
        metavar="K/N",
        help="run part K of N of the tests, in whole files (see tests/support/parts.py)",
    )


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Keep one part. Last, so -m and -k have already left their tests out."""
    chosen = config.getoption("part")
    if chosen is None:
        return
    part, parts = chosen
    files = [item.nodeid.partition("::")[0] for item in items]
    tests = Counter(files)
    mine = set(deal_files(tests, parts)[part - 1])
    kept: list[pytest.Item] = []
    others: list[pytest.Item] = []
    for item, file in zip(items, files, strict=True):
        (kept if file in mine else others).append(item)
    if not kept:
        raise pytest.UsageError(
            f"Part {part} of {parts} has no tests: "
            f"this run has {len(tests)} test file(s) to deal out."
        )
    config.stash[_SUMMARY] = (
        f"part {part} of {parts}: {len(kept)} of {len(items)} tests, "
        f"in {len(mine)} of {len(tests)} files"
    )
    config.hook.pytest_deselected(items=others)
    items[:] = kept


def pytest_report_collectionfinish(config: pytest.Config) -> str | None:
    return config.stash.get(_SUMMARY, None)
