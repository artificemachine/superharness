from __future__ import annotations

import atexit
import hashlib
import logging
import os
import shutil
import sys
import tempfile
from datetime import UTC
from pathlib import Path

import pytest

from tests.helpers import REPO_ROOT, SCRIPTS_DIR, seed_sqlite_from_yaml

# Ensure subprocesses spawned by tests can always import superharness from the repo
# source tree, regardless of whether it is pip-installed in the active interpreter.
# Tests that set PYTHONPATH explicitly (e.g. test_delegate.py) already do this;
# this setdefault covers the ones that rely on bare sys.executable without a PYTHONPATH.
_src = str(REPO_ROOT / "src")
os.environ["PYTHONPATH"] = _src + os.pathsep + os.environ.get("PYTHONPATH", "")

# Ensure shims (SUPERHARNESS_PYTHON shim pattern) always resolve to the interpreter
# running the test suite, even when individual tests restrict PATH to /usr/bin:/bin.
os.environ.setdefault("SUPERHARNESS_PYTHON", sys.executable)

# Block tests from auto-installing real LaunchAgents on the user's system.
# session-start.sh and friends honor this flag and skip ensure-launchd-inbox-watcher.sh.
os.environ["SUPERHARNESS_NO_AUTO_INSTALL"] = "1"

# Logging resolves its directory from Path.home() on macOS, and
# `logging_utils._ensure_handler()` creates it — so any process that configures a
# logger writes <HOME>/Library/Logs/superharness. That happens during *collection*,
# before any fixture is active, which is why a per-test fixture cannot cover it:
# collecting this suite used to leave a stray log directory in the real HOME.
# Point both log files at a session temp directory here, at import time. conftest
# is imported before test modules are collected, and the values are inherited by
# the subprocesses the suite spawns. Production log resolution is deliberately
# unchanged — <HOME>/Library/Logs is the macOS convention, and moving it would be a
# user-visible behaviour change this defect does not justify.
_SESSION_LOG_DIR = tempfile.mkdtemp(prefix="superharness-pytest-logs-")
os.environ["SUPERHARNESS_LOG_FILE"] = os.path.join(
    _SESSION_LOG_DIR, "superharness.log"
)
os.environ["SUPERHARNESS_AUDIT_LOG_FILE"] = os.path.join(
    _SESSION_LOG_DIR, "superharness-audit.log"
)
atexit.register(shutil.rmtree, _SESSION_LOG_DIR, ignore_errors=True)

# Tests are offline by default. `SUPERHARNESS_ALLOW_LIVE_TESTS=1` is the
# explicit opt-in for provider smoke tests that deliberately contact a real
# service or agent CLI.
if os.environ.get("SUPERHARNESS_ALLOW_LIVE_TESTS") != "1":
    # Test subprocesses inherit this flag. The model router must use its
    # deterministic fallback instead of contacting a local fleet or agent CLI.
    os.environ["SUPERHARNESS_TEST_OFFLINE"] = "1"

    # Do not inherit a real summarizer provider from the operator environment.
    # Observation capture in test subprocesses must stay deterministic and local.
    os.environ["SUPERHARNESS_SUMMARIZER"] = "noop"

    # Catch direct CLI invocations that bypass the model router or summarizer.
    # Subprocesses spawned by tests inherit PATH, so these inert stand-ins prevent
    # any real Claude/Codex/Gemini/OpenCode client from running during the suite.
    _offline_agent_bin = Path(tempfile.mkdtemp(prefix="superharness-test-agents-"))
    for _agent_binary in ("claude", "codex", "gemini", "opencode"):
        _stub = _offline_agent_bin / _agent_binary
        _stub.write_text("#!/bin/sh\nexit 127\n")
        _stub.chmod(0o755)
    os.environ["PATH"] = (
        str(_offline_agent_bin) + os.pathsep + os.environ.get("PATH", "")
    )
    atexit.register(shutil.rmtree, _offline_agent_bin, ignore_errors=True)


@pytest.fixture(autouse=True)
def _superharness_logger_propagates(monkeypatch):
    """Keep logging.getLogger("superharness").propagate True for every test.

    logging_utils.get_logger() unconditionally sets
    logging.getLogger("superharness").propagate = False on every call
    (process-wide, cached on the Logger singleton, no idempotency guard,
    no reset anywhere in production code). cli.py calls it once at module
    import time (`_bootstrap_logger("superharness").debug(...)` at
    cli.py:25), so the very first test file that imports superharness.cli
    poisons this for the rest of the pytest process. Every subsequent test
    that logs through a "superharness.*" logger and asserts on it via
    caplog (which attaches its handler at the root logger) silently sees
    nothing, unless the test manually resets propagate for its own
    duration — three files (test_transcript_tail.py, test_events.py,
    test_live_state.py) independently discovered and worked around this
    before this fixture existed. Applying the same reset here, once, for
    every test closes the hole generally instead of file-by-file.

    Not airtight: a get_logger() call made *mid-test*, after this fixture
    already ran, re-poisons propagate=False for the remainder of that
    test. No test in this suite currently does that in a way that matters
    (the same limitation existed in the manual per-file workarounds this
    fixture replaces), but a future test combining watcher/delegate/daemon
    code with a caplog assertion in the same test body could reintroduce
    the symptom and would need to re-apply the reset locally.
    """
    monkeypatch.setattr(logging.getLogger("superharness"), "propagate", True)


_REAL_BINDINGS_RESOLVER: dict[str, object] = {}


@pytest.fixture(autouse=True)
def _isolated_model_bindings(tmp_path):
    """Never let a test resolve models from the operator's live bindings.

    Model bindings decide dispatch models, so the operator's installed
    `$HOME/.config/superharness/model-bindings.yaml` would otherwise leak live
    model ids into every resolution test. A test that points
    SUPERHARNESS_CONFIG_DIR or XDG_CONFIG_HOME elsewhere, or patches
    `_runtime_model_bindings_path`, still wins.

    Patched by hand rather than through `monkeypatch`: requesting
    `monkeypatch` here changes the teardown order so `_real_repo_untouched`
    reads a `REPO_ROOT` a test patched, and reports a false mutation.
    """
    from superharness.engine import model_router
    from superharness.utils.paths import resolve_config_dir

    live_config_dir = Path.home() / ".config" / "superharness"
    fallback_dir = tmp_path / "no-superharness-config"

    def _isolated_path() -> Path:
        config_dir = Path(resolve_config_dir())
        if config_dir == live_config_dir:
            config_dir = fallback_dir
        return config_dir / "model-bindings.yaml"

    # Captured once: a test's own monkeypatch may restore a previous test's
    # isolated resolver after this teardown, so never trust the current value.
    original = _REAL_BINDINGS_RESOLVER.setdefault(
        "resolver", model_router._runtime_model_bindings_path
    )
    model_router._runtime_model_bindings_path = _isolated_path
    try:
        yield
    finally:
        model_router._runtime_model_bindings_path = original


@pytest.fixture(autouse=True)
def isolated_state_dir(tmp_path, monkeypatch):
    """Point XDG_STATE_HOME at a per-test directory.

    `get_connection(project_dir)` resolves the db to
    `<state_home>/superharness/<sha256(abspath(project_dir))[:12]>/state.db`.
    The production-only SUPERHARNESS_STATE_DIR override is intentionally not
    used here: it now means an authoritative state-root selection and must fail
    closed when a fixture intentionally creates legacy state.

    The normal state dir
    defaults to `~/.local/state/superharness`, which lives outside `tmp_path`
    and persists indefinitely.

    `tmp_path` sits under the OS temp root, which macOS purges periodically.
    After a purge pytest's `pytest-N` counter restarts, so a later run can hand
    a test the same `tmp_path` string it used before. The state dir keyed on
    that path still exists, so a "fresh" `tmp_path` silently reopens a stale
    database — producing `UNIQUE constraint failed: inbox.id` on any test that
    inserts a fixed primary key. It also leaked 30k+ directories into $HOME.

    Set via the environment (not just in-process) because many tests spawn
    `python -m superharness...` subprocesses that inherit os.environ.
    """
    state_home = tmp_path / "superharness-state-home"
    state_home.mkdir()
    monkeypatch.delenv("SUPERHARNESS_STATE_DIR", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(state_home))
    yield state_home / "superharness"


# Git resolves these ahead of both `cwd=` and `git -C`, so while any one of them
# is set every git call in the suite retargets whatever repo it names, no matter
# how carefully the call site is scoped. Git exports them into the environment of
# every hook it runs, and `.project-hooks/pre-commit` runs this suite — so a plain
# `git commit` in this repo made correctly-scoped tests rewrite the real
# .git/config (core.bare, core.hooksPath, user.identity) and push junk commits and
# stashes into real history. See docs/bugs/BUG-2026-07-31-test-suite-git-dir-escape.md.
_GIT_ENV_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_CEILING_DIRECTORIES",
    "GIT_PREFIX",
    # `git -c key=value commit` exports these to hooks; a leaked user.email would
    # beat the repo-local config the isolation tests assert on.
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
)


@pytest.fixture(autouse=True)
def isolated_git_env(monkeypatch):
    """Strip inherited git plumbing vars so tests cannot reach the real repo.

    Set via monkeypatch.delenv (not just in-process) because tests spawn git and
    `python -m superharness...` subprocesses that inherit os.environ.
    """
    for var in _GIT_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


def _assert_ephemeral_state_dir() -> None:
    """Fail fast unless the selected state root is an ephemeral tmp path.

    Defense-in-depth against the PR #12 bug class (test state leaking into
    $HOME / a real ~/.local/state/superharness). `isolated_state_dir` above
    pins XDG_STATE_HOME to a per-test `tmp_path` directory without asserting
    the production-authority semantics of SUPERHARNESS_STATE_DIR. A test may
    still set that explicit override, but either selected root must remain
    ephemeral.
    """
    explicit = os.environ.get("SUPERHARNESS_STATE_DIR")
    xdg_home = os.environ.get("XDG_STATE_HOME")
    raw = explicit or xdg_home
    env_name = "SUPERHARNESS_STATE_DIR" if explicit else "XDG_STATE_HOME"
    if not raw:
        raise RuntimeError(
            "SUPERHARNESS_STATE_DIR and XDG_STATE_HOME are unset — tests must "
            "pin state to an "
            "ephemeral tmp path (see isolated_state_dir fixture in conftest.py)"
        )
    resolved = Path(raw).resolve()
    resolved_str = str(resolved)
    tmp_root = str(Path(tempfile.gettempdir()).resolve())
    is_ephemeral = (
        resolved_str.startswith((tmp_root, "/tmp", "/private/tmp"))
        or any(part.startswith("pytest-") for part in resolved.parts)
    )
    if not is_ephemeral:
        raise RuntimeError(
            f"{env_name} resolves to a non-ephemeral path: "
            f"{resolved_str!r}. Tests must target a tmp_path-derived "
            "directory, never a real state directory."
        )


@pytest.fixture(autouse=True)
def _state_dir_guardrail(isolated_state_dir):
    """Autouse guard run after isolated_state_dir sets an ephemeral env var.

    Function-scoped (not session-scoped): it must run after per-test env
    setup, and must observe overrides individual tests make to either
    SUPERHARNESS_STATE_DIR or XDG_STATE_HOME via monkeypatch.
    """
    _assert_ephemeral_state_dir()
    yield


@pytest.fixture
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture
def scripts_dir() -> Path:
    return SCRIPTS_DIR


@pytest.fixture
def clean_harness(tmp_path: Path) -> Path:
    """Create a clean .superharness/ workspace under tmp_path with valid empty state.

    Returns the project root (parent of .superharness/). Used by lifecycle,
    state-consistency, and reconciler tests for isolated runs.
    """
    project = tmp_path / "project"
    project.mkdir()
    harness = project / ".superharness"
    harness.mkdir()
    (harness / "contract.yaml").write_text("tasks: []\n")
    (harness / "inbox.yaml").write_text("# Delegation inbox\n")
    (harness / "profile.yaml").write_text(
        "auto_dispatch: false\n"
        "autonomy: manual\n"
        "auto_close: false\n"
        "auto_retry: false\n"
        "default_preset: implementation\n"
        "require_tdd: true\n"
        "auto_approve_plans: false\n"
        "paused_timeout_minutes: 30\n"
        "review_timeout_minutes: 120\n"
    )
    (harness / "handoffs").mkdir()
    (harness / "discussions").mkdir()
    # Seed SQLite from YAML so sqlite_only code paths find expected data
    seed_sqlite_from_yaml(project)
    return project


@pytest.fixture(scope="session", autouse=True)
def _launchd_leak_guard():
    """Fail the whole suite if any test leaves a NEW com.superharness.*
    launchd label behind (PLAN-superharness-L5.md iteration 5).

    Real, observed regression: a `com.superharness.inbox.worker-proj` job
    pointing at a deleted pytest tmp dir was found live on 2026-07-12, left
    by a pre-rewrite watcher-install test that ran the real install script
    without faking launchctl. Darwin-only; opt-in strict mode via
    SUPERHARNESS_STRICT_LAUNCHD_GUARD=1 so CI on non-darwin runners (which
    have no launchctl at all) is unaffected either way.
    """
    if sys.platform != "darwin":
        yield
        return
    import shutil

    if not shutil.which("launchctl"):
        yield
        return

    from tests.unit.test_launchd_test_pollution import (
        _current_labels,
        find_leaked_labels,
    )

    before = _current_labels()
    yield
    after = _current_labels()
    leaked = find_leaked_labels(before, after)
    if leaked and os.environ.get("SUPERHARNESS_STRICT_LAUNCHD_GUARD") == "1":
        raise AssertionError(f"test suite leaked launchd label(s): {leaked}")
    elif leaked:
        print(f"\nWARN: test suite leaked launchd label(s): {leaked}", file=sys.stderr)


def past_iso(minutes_ago: int) -> str:
    """Return an ISO-8601 UTC timestamp `minutes_ago` minutes before now.

    Used to set up timeout-related test fixtures without needing time-mocking
    libraries. Example: `paused_at=past_iso(31)` to test a 30-minute timeout.
    """
    from datetime import datetime, timedelta

    return (datetime.now(UTC) - timedelta(minutes=minutes_ago)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


# --------------------------------------------------------------------------
# Hermeticity: the suite must not mutate the repository it is running from.
#
# On 2026-07-31 it did, twice. Tests scoped correctly with cwd=/git -C still
# wrote to the real .git because GIT_DIR is inherited from the hook environment
# and outranks both. That set core.bare=true (breaking `git status` repo-wide),
# pointed core.hooksPath at /dev/null (silently disabling the secret scan, SAST,
# path and CHANGELOG guards), rewrote the git identity, and pushed junk commits
# and a stash into real history. Worktrees share .git/config, so one worktree's
# commit corrupted every checkout.
#
# isolated_git_env removes the cause. This is the detector: if some future path
# reaches the real repository by any route, a test fails immediately and names
# what moved, instead of the damage being discovered days later by a puzzled
# `git status`. Same role _state_dir_guardrail plays for the state directory.
#
# Deliberately a metadata fingerprint rather than `git status --porcelain`:
# a few small file reads cost microseconds, and this runs before and after every
# one of ~5000 tests. A full status call would add ~20 minutes to the suite.
# --------------------------------------------------------------------------


def _repo_fingerprint() -> dict[str, str] | None:
    """Cheap snapshot of the real repo's git metadata.

    None when there is no repo to protect (installed package, tarball, CI
    checkout without .git), in which case the guard stands down.
    """
    git_dir = REPO_ROOT / ".git"
    if git_dir.is_file():  # a linked worktree: .git is a pointer file
        try:
            target = git_dir.read_text().split("gitdir:", 1)[1].strip()
        except (OSError, IndexError):
            return None
        git_dir = Path(target)
    if not git_dir.is_dir():
        return None

    fp: dict[str, str] = {}
    for name in ("config", "HEAD", "packed-refs"):
        f = git_dir / name
        try:
            fp[name] = hashlib.sha256(f.read_bytes()).hexdigest() if f.exists() else "-"
        except OSError:
            fp[name] = "?"

    # Branch/tag/stash refs, so a junk commit or stash shows up even when config
    # is untouched. Ref *contents*, not just names: a commit landing on a branch
    # that already exists moves its tip without adding a file, and that is exactly
    # the junk-commit shape from the incident.
    for sub in ("refs/heads", "refs/tags"):
        d = git_dir / sub
        try:
            entries = (
                sorted(
                    f"{p.relative_to(d)}={p.read_text().strip()}"
                    for p in d.rglob("*")
                    if p.is_file()
                )
                if d.is_dir()
                else []
            )
        except OSError:
            entries = ["?"]
        fp[sub] = hashlib.sha256(",".join(entries).encode()).hexdigest()

    stash = git_dir / "refs/stash"
    try:
        fp["refs/stash"] = stash.read_text().strip() if stash.exists() else "absent"
    except OSError:
        fp["refs/stash"] = "?"
    return fp


_REPO_FP_LABELS = {
    "config": ".git/config was rewritten (core.bare / core.hooksPath / user identity)",
    "HEAD": ".git/HEAD moved — a commit or checkout landed on the real repo",
    "packed-refs": "packed-refs changed",
    "refs/heads": "a branch was created, deleted, or moved on the real repo",
    "refs/tags": "a tag was created or deleted on the real repo",
    "refs/stash": "a stash was pushed or dropped on the real repo",
}


@pytest.fixture(autouse=True)
def _real_repo_untouched():
    """Fail the test that mutates the repository the suite runs from."""
    before = _repo_fingerprint()
    yield
    if before is None:
        return
    after = _repo_fingerprint()
    if after is None or after == before:
        return
    changed = [k for k in before if before[k] != after.get(k)]
    detail = "; ".join(_REPO_FP_LABELS.get(k, k) for k in changed)
    raise AssertionError(
        f"this test mutated the real repository at {REPO_ROOT}: {detail}. "
        f"Tests must operate on tmp_path fixtures only. Check for inherited "
        f"GIT_DIR/GIT_WORK_TREE (see isolated_git_env) or a git call with "
        f"neither cwd= nor -C, which lands in the process working directory. "
        f"See docs/bugs/BUG-2026-07-31-test-suite-git-dir-escape.md"
    )


_SKIPPED_UNIT_FILES = pytest.StashKey[set[Path]]()


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--unit-shard",
        default=None,
        metavar="INDEX/COUNT",
        help="collect only one shard of the tests/unit files",
    )


def pytest_configure(config: pytest.Config) -> None:
    value = config.getoption("--unit-shard")
    if value is None:
        return
    from superharness.ci_unit_shard import parse_shard, partition, unit_test_files

    try:
        index, count = parse_shard(value)
    except ValueError as exc:
        raise pytest.UsageError(str(exc)) from exc
    shards = partition(unit_test_files(REPO_ROOT / "tests" / "unit"), count)
    selected = set(shards[index - 1])
    config.stash[_SKIPPED_UNIT_FILES] = {
        path.resolve() for shard in shards for path in shard if path not in selected
    }


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    if collection_path.resolve() in config.stash.get(_SKIPPED_UNIT_FILES, set()):
        return True
    return None
