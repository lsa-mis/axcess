"""Pytest root configuration. Shared fixtures live here."""

from __future__ import annotations

import inspect
import os
import sqlite3
from collections.abc import Callable, Iterator
from datetime import UTC
from pathlib import Path

import pytest

from audit.db.schema import connect

# ``--part 2/4`` runs one part of the tests. CI splits the browser tests with it.
pytest_plugins = ("support.parts",)

TESTS_DIR = Path(__file__).resolve().parent
MIGRATIONS_DIR = TESTS_DIR.parent / "src" / "audit" / "db" / "migrations"

# The agent skills (skills/) are not part of the product. A skill talks to an
# Axcess it installed itself, at a pinned commit, never to the code in this
# checkout, so a change to the product cannot break a skill for the person
# using it (AGENTS.md, "Agent skills", rule 7). Their tests therefore stay
# out of every run that collects a folder: `make test`, the merge gates and
# CI never import them, and a product change can never fail because of them.
# `make skills-check` runs them, and so does naming one on the command line.
# A skill test is a file named ``test_skill_*.py``. Do not give that name to
# a product test: it would be left out too.
_SKILL_TEST_PREFIX = "test_skill_"
_SKILL_TESTS_ENV = "AXCESS_SKILL_TESTS"


def _skill_tests_wanted() -> bool:
    return os.environ.get(_SKILL_TESTS_ENV) == "1"


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    """Leave the skill tests out unless ``AXCESS_SKILL_TESTS=1`` asks for them."""
    if _skill_tests_wanted():
        return None
    name = collection_path.name
    if name.startswith(_SKILL_TEST_PREFIX) and name.endswith(".py"):
        return True
    return None


def pytest_report_header(config: pytest.Config) -> str | None:
    """Say at the top of each run that the skill tests were left out."""
    if _skill_tests_wanted():
        return None
    return "agent skill tests (test_skill_*.py): left out. `make skills-check` runs them."


# Markers follow the directory a test lives in. The Makefile selects suites
# with `-m integration` / `-m ui`, and a file that forgot its `pytestmark`
# used to drop out of those runs without anyone noticing.
_DIRECTORY_MARKERS = {"integration": "integration", "ui": "ui"}


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    imports_playwright: dict[Path, bool] = {}
    for item in items:
        path = Path(str(item.path))
        try:
            top = path.relative_to(TESTS_DIR).parts[0]
        except (ValueError, IndexError):
            continue
        marker = _DIRECTORY_MARKERS.get(top)
        if marker is None:
            continue
        item.add_marker(marker)
        # A test needs Chromium if it uses a browser fixture, whatever its
        # module imports, or if its module drives Playwright some other way.
        if path not in imports_playwright:
            imports_playwright[path] = "playwright" in path.read_text(encoding="utf-8")
        if imports_playwright[path] or "browser" in getattr(item, "fixturenames", ()):
            item.add_marker("browser")
    # This hook runs before -m and -k deselect anything, so a run that leaves
    # the browser tests out, like CI's "not browser" job, still refuses one.
    stray = _off_loop_browser_tests(config, items)
    if stray:
        raise pytest.UsageError(
            "These tests use the shared browser but would not run on its event "
            "loop, where they wait forever instead of failing. Mark them "
            "pytest.mark.asyncio(loop_scope='module'); a bare asyncio mark "
            "overrides the module's:\n  " + "\n  ".join(stray)
        )


@pytest.fixture(autouse=True)
def _access_checks_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Build every test's app with the access gate off (``audit.web.access``).

    The gate refuses a request whose Host is not this computer, and
    ``TestClient`` sends Host "testserver" from client "testclient". Turning
    the gate off here, once, keeps the suite's ``create_app`` calls as they
    are (plan, step 3: "the test suite opts out once, in its shared
    fixtures"). Tests of the gate itself ask for ``access_checks_on``.
    """
    monkeypatch.setenv("AUDIT_TEST_SKIP_ACCESS_CHECKS", "1")


@pytest.fixture
def access_checks_on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Build apps made after this with the access gate on, as a real server has it.

    The gate then records what it lets in and refuses (``audit.web.security_log``):
    here, not in the developer's own log folder.
    """
    monkeypatch.setenv("AUDIT_TEST_SKIP_ACCESS_CHECKS", "0")
    monkeypatch.setenv("AUDIT_LOG_DIR", str(tmp_path / "logs"))


# Both ``browser`` fixtures (the tests/integration and tests/ui conftests)
# start Chromium on pytest-asyncio's module event loop, and Playwright objects
# only answer on the loop that created them. A test that awaits one from
# another loop does not fail: it hangs, and nothing times the suite out. The
# easy way in is a bare ``@pytest.mark.asyncio``, the house style elsewhere.
# The closest asyncio mark wins, so a bare one overrides the module's
# ``loop_scope="module"`` and puts the test on a loop of its own.
_BROWSER_LOOP_SCOPE = "module"


def _off_loop_browser_tests(config: pytest.Config, items: list[pytest.Item]) -> list[str]:
    default_scope = config.getini("asyncio_default_test_loop_scope")
    stray = []
    for item in items:
        if "browser" not in getattr(item, "fixturenames", ()):
            continue
        if not inspect.iscoroutinefunction(getattr(item, "obj", None)):
            continue
        mark = item.get_closest_marker("asyncio")
        if mark is None:  # pytest-asyncio will not run it on any loop
            continue
        # Read the mark as pytest-asyncio does; "scope" is the old spelling.
        loop_scope = mark.kwargs.get("loop_scope") or mark.kwargs.get("scope") or default_scope
        if loop_scope != _BROWSER_LOOP_SCOPE:
            stray.append(item.nodeid)
    return stray


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """Execute every forward migration .sql file in migrations/ in filename order.

    Avoids pulling in yoyo for unit tests — the queue tests only need the
    schema to exist, not yoyo's bookkeeping tables. Rollback files are
    skipped explicitly: the old 0001 rollback only ran ``DROP TABLE IF
    EXISTS`` (no-op pre-creation) so the previous glob happened to work,
    but rollbacks that drop columns can't be no-op-safe in SQLite.
    """
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if path.name.endswith(".rollback.sql"):
            continue
        conn.executescript(path.read_text())


# Connection-level settings. They live on the connection, not in the file, so
# a copied schema does not carry the ones a migration script changed (0013,
# 0016 and 0018 turn on secure_delete) and they are replayed onto each copy.
_CONNECTION_PRAGMAS = (
    "automatic_index",
    "busy_timeout",
    "cache_size",
    "cell_size_check",
    "defer_foreign_keys",
    "foreign_keys",
    "ignore_check_constraints",
    "legacy_alter_table",
    "mmap_size",
    "query_only",
    "recursive_triggers",
    "reverse_unordered_selects",
    "secure_delete",
    "synchronous",
    "temp_store",
    "trusted_schema",
)


def _connection_pragmas(conn: sqlite3.Connection) -> dict[str, object]:
    return {name: conn.execute(f"PRAGMA {name}").fetchone()[0] for name in _CONNECTION_PRAGMAS}


@pytest.fixture(scope="session")
def migrate_db(
    tmp_path_factory: pytest.TempPathFactory,
) -> Callable[[sqlite3.Connection], None]:
    """Give an empty database every forward migration, the fast way.

    Running the migration scripts costs more than most tests that need the
    schema, so they run once per session into a template file and each call
    copies that file's pages into ``conn`` with the SQLite backup API. The
    result matches :func:`_apply_migrations` on a fresh ``connect()``
    connection: same schema and rows, and the same connection settings,
    because the ones the scripts changed are replayed onto ``conn``.

    The copy replaces whatever ``conn`` holds, so it refuses a database that
    already has a schema rather than silently discarding it.
    """
    template = tmp_path_factory.mktemp("schema") / "audit.db"
    build = connect(template)
    try:
        before = _connection_pragmas(build)
        _apply_migrations(build)
        after = _connection_pragmas(build)
    finally:
        build.close()
    changed = {name: value for name, value in after.items() if before[name] != value}

    def migrate(conn: sqlite3.Connection) -> None:
        if conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is not None:
            raise RuntimeError("migrate_db only fills an empty database")
        source = sqlite3.connect(template)
        try:
            source.backup(conn)
        finally:
            source.close()
        for name, value in changed.items():
            conn.execute(f"PRAGMA {name} = {value}")

    return migrate


@pytest.fixture(scope="session", autouse=True)
def _this_computer_is_in_utc() -> Iterator[None]:
    """A file names the day in this computer's own time zone, and the recorded
    files were made in UTC. A test of another zone sets its own."""
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr("audit.local_time.ZONE", UTC)
        yield


@pytest.fixture
def tmp_db(
    tmp_path: Path, migrate_db: Callable[[sqlite3.Connection], None]
) -> Iterator[sqlite3.Connection]:
    """Fresh SQLite DB with all migrations applied."""
    conn = connect(tmp_path / "audit.db")
    migrate_db(conn)
    try:
        yield conn
    finally:
        conn.close()
