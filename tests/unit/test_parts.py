"""``--part 2/4`` (tests/support/parts.py): together the parts run every test, once.

CI runs the browser tests in parts, so a mistake here could leave tests out of
every run and still look like a pass.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest
import yaml
from support.parts import deal_files, read_part

pytest_plugins = ("pytester",)

_ROOT = Path(__file__).resolve().parents[2]

# Tests per file: two files from the list of slower ones, the file with the
# most tests, and twelve that the list has never heard of.
_FILES = {
    "tests/ui/test_wcag_aaa.py": 20,
    "tests/ui/test_inspector_review.py": 33,
    "tests/ui/test_accessibility_sweep.py": 100,
    **{f"tests/ui/test_new_{tests}.py": tests for tests in range(1, 13)},
}


@pytest.mark.parametrize("parts", range(1, len(_FILES) + 1))
def test_every_file_is_in_exactly_one_part(parts: int) -> None:
    dealt = deal_files(_FILES, parts)

    assert len(dealt) == parts
    assert all(dealt), "a part got no file"
    assert sorted(file for part in dealt for file in part) == sorted(_FILES)


def test_every_job_deals_the_same_way() -> None:
    other_order = dict(reversed(_FILES.items()))

    assert deal_files(other_order, 4) == deal_files(_FILES, 4)


def test_a_slower_file_weighs_more_than_its_number_of_tests() -> None:
    slower, one, two = "tests/ui/test_wcag_aaa.py", "tests/ui/test_a.py", "tests/ui/test_b.py"

    assert deal_files({one: 40, two: 40, slower: 20}, 2) == [[slower], [one, two]]


@pytest.mark.parametrize(
    "text", ["", "2", "2/", "/4", "0/4", "5/4", "0/0", "-1/4", "2/4/1", "2 / 4", "two/4"]
)
def test_what_is_not_a_part_is_refused(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="is not a part"):
        read_part(text)


@pytest.fixture
def suite(pytester: pytest.Pytester) -> pytest.Pytester:
    """Three browser test files and one of route tests, under the real root conftest."""
    # Named only because pytest-asyncio warns when it is not.
    pytester.makeini("[pytest]\nasyncio_default_fixture_loop_scope = function\n")
    pytester.makeconftest((_ROOT / "tests" / "conftest.py").read_text(encoding="utf-8"))
    ui = pytester.mkdir("ui")
    for name, tests in {"one": 3, "two": 2, "three": 1}.items():
        lines = ["# playwright", *(f"def test_{n}(): pass" for n in range(tests))]
        (ui / f"test_{name}.py").write_text("\n".join(lines), encoding="utf-8")
    (ui / "test_routes.py").write_text("def test_route(): pass", encoding="utf-8")
    return pytester


def _collected(suite: pytest.Pytester, *options: str) -> list[str]:
    result = suite.runpytest(
        "--collect-only", "-q", "-p", "no:cacheprovider", "-m", "browser", *options
    )
    assert result.ret == pytest.ExitCode.OK
    return [line for line in result.outlines if "::" in line]


def test_the_parts_together_are_the_tests_that_were_chosen(suite: pytest.Pytester) -> None:
    everything = _collected(suite)
    first, second = _collected(suite, "--part", "1/2"), _collected(suite, "--part", "2/2")

    assert len(everything) == 6
    assert sorted(first + second) == sorted(everything)
    files_of = [{test.partition("::")[0] for test in part} for part in (first, second)]
    assert files_of[0].isdisjoint(files_of[1]), "a file was split"


def test_a_part_that_is_left_without_tests_fails(suite: pytest.Pytester) -> None:
    result = suite.runpytest("-p", "no:cacheprovider", "-m", "browser", "--part", "4/4")

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["ERROR: Part 4 of 4 has no tests: this run has 3 test file(s)*"])


def test_ci_runs_each_part_and_one_check_stands_for_them_all() -> None:
    workflow = (_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    jobs = yaml.safe_load(workflow)["jobs"]

    # One number missing or listed twice, and a share of the tests never runs.
    parts, check = jobs["accessibility-parts"], jobs["accessibility"]
    listed = parts["strategy"]["matrix"]["part"]
    assert listed == list(range(1, len(listed) + 1))
    commands = " ".join(step.get("run", "") for step in parts["steps"])
    assert "--part ${{ matrix.part }}/${{ strategy.job-total }}" in commands
    assert (check["needs"], check["if"]) == ("accessibility-parts", "always()")
