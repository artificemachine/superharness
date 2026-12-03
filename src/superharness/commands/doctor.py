"""doctor command — check local setup and project protocol health."""

from __future__ import annotations

import os
import pathlib
import platform
import shutil
import subprocess
import sys

import logging

logger = logging.getLogger(__name__)

_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent.parent.parent


def _operator_launchd_status(project_dir: str) -> tuple[str, bool]:
    """Return the deterministic operator label and whether launchd loaded it."""
    from superharness.engine.launchd_health import operator_label_for_project

    label = operator_label_for_project(project_dir)
    uid = os.getuid() if hasattr(os, "getuid") else 0
    try:
        result = subprocess.run(
            ["launchctl", "print", f"gui/{uid}/{label}"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return label, False
    return label, result.returncode == 0


def _is_protected_project_path(project_dir: pathlib.Path, home: pathlib.Path) -> bool:
    """Return whether a project is inside a macOS protected user directory."""
    resolved_project = project_dir.resolve()
    protected_dirs = ("Documents", "Desktop", "Downloads")
    return any(
        resolved_project.is_relative_to((home / directory).resolve())
        for directory in protected_dirs
    )


def _operator_running_for_project(project_dir: str) -> bool:
    """Detect a live `superharness operator` process for this project.

    operator.py spawns its own internal watcher loop, so a project can have
    working watcher functionality without the dedicated inbox-watcher
    launchd job being loaded. Checked via `ps aux` rather than the launchd
    label because operator's ad-hoc/foreground label hash scheme differs
    from the inbox-watcher one, and this also covers non-launchd invocation.
    """
    try:
        r = subprocess.run(["ps", "aux"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    abspath = os.path.abspath(project_dir)
    for line in r.stdout.splitlines():
        if (
            "superharness.cli operator" in line
            and "--project" in line
            and abspath in line
        ):
            return True
    return False


def _automation_health_lines(project_dir: str, sys_platform: str) -> list[str]:
    """Automation, watchdog and alert lines, from the classification the
    watchdog and `shux notify` use, so the three never disagree."""
    import calendar
    import time

    from superharness.commands import notify
    from superharness.engine import launchd_health
    from superharness.engine.profile import read_field

    lines: list[str] = []
    autonomy = read_field(pathlib.Path(project_dir), "autonomy")
    ok, detail = notify._watcher_health(project_dir, sys_platform)
    if detail == notify._DISABLED_DETAIL:
        lines.append(f"INFO automation: operator {detail}; no automatic recovery")
    elif ok:
        lines.append(f"PASS automation: {autonomy} configured and watcher healthy")
    else:
        lines.append(
            f"WARN automation: {autonomy} configured but automation is unavailable ({detail})"
        )

    if sys_platform == "Darwin":
        receipt = launchd_health.read_watchdog_last_run()
        if receipt is None:
            lines.append(
                "WARN watchdog: no last-run receipt; reinstall it with: "
                "shux operator install --watchdog -p ."
            )
        else:
            finished = str(receipt.get("finished_at", ""))
            try:
                age = time.time() - calendar.timegm(
                    time.strptime(finished, "%Y-%m-%dT%H:%M:%SZ")
                )
            except ValueError:
                age = float("inf")
            failures = receipt.get("failures") or []
            if age > launchd_health.WATCHDOG_RECEIPT_MAX_AGE_SECONDS:
                lines.append(
                    f"WARN watchdog: last run {finished or 'unknown'} is stale; "
                    "the watchdog may be unloaded or crashing"
                )
            elif failures:
                lines.append(
                    f"WARN watchdog: {len(failures)} project(s) failed alert evaluation "
                    f"at {finished}"
                )
            else:
                lines.append(
                    f"PASS watchdog: last run {finished} across "
                    f"{receipt.get('projects', 0)} project(s)"
                )

    state_file = os.path.join(project_dir, ".superharness", "notify.state")
    state = notify._read_state(state_file)
    if state.last_sent_epoch:
        sent = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(state.last_sent_epoch))
        status = "outage alert open" if state.watcher_alert_active else "no open outage"
        lines.append(f"INFO alerts: last delivered {sent}; {status}")
    return lines


def _install_hint(dep: str) -> str:
    is_mac = platform.system() == "Darwin"
    hints = {
        "python3": "brew install python3"
        if is_mac
        else "sudo apt install python3   # or: sudo dnf install python3",
        "claude": "npm i -g @anthropic-ai/claude-code",
        "codex": "npm i -g @openai/codex",
    }
    return hints.get(dep, "")


def _model_bindings_line() -> str:
    """One doctor line about superharness's model bindings file (no probing)."""
    import datetime as _dt

    from superharness.engine.model_bindings import (
        CATALOG_REFRESH_COMMAND,
        load_bindings,
        stale_providers,
    )
    from superharness.engine.model_router import _runtime_model_bindings_path

    bindings = load_bindings(_runtime_model_bindings_path())
    if bindings.status == "missing":
        return (
            f"INFO model-bindings:missing ({bindings.path}) — adapter defaults are used; "
            "see 'shux models check'"
        )
    if bindings.status == "invalid":
        reason = bindings.reason.splitlines()[0] if bindings.reason else "unreadable"
        return (
            f"WARN model-bindings:invalid ({reason}) — dispatch uses adapter defaults; "
            "see 'shux models check'"
        )
    stale = stale_providers(bindings, _dt.date.today())
    if stale:
        return (
            f"WARN model-bindings:stale {', '.join(stale)} — "
            f"run '{CATALOG_REFRESH_COMMAND}' or 'shux models check --probe'"
        )
    return f"PASS model-bindings:{bindings.path}"


def _langfuse_status(probe_auth: bool = False) -> tuple[str, bool]:
    """Return one secret-free doctor line and whether it is a warning."""
    from superharness.engine import langfuse_telemetry

    try:
        state, detail = langfuse_telemetry.readiness()
        if state == "disabled":
            return "INFO langfuse: disabled", False
        if state in {"incomplete", "missing-sdk"}:
            return f"WARN langfuse: {detail}", True
        if state != "configured":
            return f"WARN langfuse: unexpected readiness state {state}", True
        if not probe_auth:
            return f"PASS langfuse: configured ({detail})", False
        if langfuse_telemetry.probe_auth():
            return f"PASS langfuse: authenticated ({detail})", False
        return "WARN langfuse: authentication failed", True
    except Exception as exc:
        return f"WARN langfuse: diagnostic failed ({type(exc).__name__})", True


def get_doctor_summary(project_dir: str) -> str:
    """Run doctor checks internally and return a compact summary string."""
    import io
    from contextlib import redirect_stdout

    f = io.StringIO()
    try:
        with redirect_stdout(f):
            # Run the main logic with no args
            main(["--project", project_dir])
    except SystemExit:
        pass
    except Exception as e:
        return f"Error running doctor: {e}"

    raw = f.getvalue()
    # Filter for FAIL/WARN lines and the summary
    lines = []
    for line in raw.splitlines():
        if "FAIL" in line or "WARN" in line or "summary:" in line:
            lines.append(line.strip())

    # Add git status check (crucial for autonomous retries)
    try:
        r = subprocess.run(
            ["git", "-C", project_dir, "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
            timeout=2,
        )
        if r.stdout.strip():
            count = len(r.stdout.strip().splitlines())
            lines.insert(0, f"WARN git:working tree is dirty ({count} modified files)")
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("doctor.py unexpected error: %s", e, exc_info=True)
        pass
    if not lines:
        return "System health: ok"

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    import argparse

    p = argparse.ArgumentParser(
        prog="doctor",
        description="Check local setup and project health (prerequisites, watcher, protocol files).",
    )
    p.add_argument(
        "-p",
        "--project",
        default=os.getcwd(),
        help="Project directory to check (default: current directory)",
    )
    p.add_argument(
        "--check",
        action="store_true",
        help="Exit with non-zero status if any check fails (useful in CI)",
    )
    p.add_argument(
        "--langfuse-auth",
        action="store_true",
        help="Probe configured Langfuse credentials (performs a network request)",
    )
    opts = p.parse_args(argv)

    project_dir = os.path.realpath(opts.project)
    if not os.path.isdir(project_dir):
        sys.exit(f"Project directory does not exist: {opts.project}")

    failures = 0
    warns = 0

    def check_dep(dep: str) -> None:
        nonlocal warns
        if shutil.which(dep):
            print(f"PASS dep:{dep}")
        else:
            print(f"WARN dep:{dep} missing")
            hint = _install_hint(dep)
            if hint:
                print(f"       {hint}")
            warns += 1

    print("superharness doctor")
    print(f"project: {project_dir}")

    check_dep("python3")
    check_dep("claude")
    check_dep("codex")

    # Iteration 6 (PLAN-dynamic-model-selection.md): report model-discovery
    # health — how many adapters have a discovered/working model available.
    try:
        from superharness.engine.model_discovery import ModelDiscoveryCache
        from superharness.engine.model_router import (
            _model_discovery_cache_path,
            detect_auth_mode_for_agent,
        )

        db_path = _model_discovery_cache_path(project_dir)
        working = 0
        total = 0
        if db_path and os.path.isfile(db_path):
            import sqlite3

            try:
                cache = ModelDiscoveryCache(db_path)
                for name in ("claude-code", "codex-cli", "gemini-cli", "opencode"):
                    total += 1
                    auth_mode = detect_auth_mode_for_agent(name)
                    cached = cache.get(project_dir, name, auth_mode)
                    if cached:
                        working += 1
            except (sqlite3.Error, OSError, ValueError):
                working = 0
                total = 0
        if total:
            print(f"PASS models:{working}/{total} adapters have a working model")
        else:
            print("WARN models:no discovered models (run 'shux adapters --probe')")
    except (ImportError, KeyError, TypeError, ValueError):
        print("WARN models:discovery unavailable")

    # superharness's own model bindings file. Reported only: it never changes
    # the warning count or the exit code, because adapter defaults still work.
    print(_model_bindings_line())

    langfuse_line, langfuse_warn = _langfuse_status(opts.langfuse_auth)
    print(langfuse_line)
    if langfuse_warn:
        warns += 1

    harness_dir = os.path.join(project_dir, ".superharness")
    if os.path.isdir(harness_dir):
        print("PASS project:.superharness present")
    else:
        print("FAIL project:.superharness missing")
        print('       Run: superharness init "Project" "Stack" "active"')
        failures += 1

    if _is_protected_project_path(pathlib.Path(project_dir), pathlib.Path.home()):
        print(
            "WARN project:path is macOS protected folder (launchd may fail: Operation not permitted)"
        )
        warns += 1

    for fname in ("ledger.md",):
        fpath = os.path.join(harness_dir, fname)
        if os.path.isfile(fpath):
            print(f"PASS file:{fname}")
        else:
            print(f"FAIL file:{fname} missing")
            print("       Re-initialize: superharness init")
            failures += 1

    # State lives in SQLite — contract.yaml, decisions.yaml, failures.yaml are export-only.
    # The state-db check below confirms SQLite is healthy instead.

    if os.path.isdir(os.path.join(harness_dir, "handoffs")):
        print("PASS dir:handoffs")
    else:
        print("FAIL dir:handoffs missing")
        print("       Run: mkdir -p .superharness/handoffs")
        failures += 1

    # git hooks check
    try:
        r = subprocess.run(
            ["git", "-C", project_dir, "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
        )
        if r.returncode == 0:
            r2 = subprocess.run(
                ["git", "-C", project_dir, "config", "--get", "core.hooksPath"],
                capture_output=True,
                text=True,
            )
            hooks_path = r2.stdout.strip()
            if hooks_path == ".githooks":
                print("PASS git:core.hooksPath=.githooks")
            elif hooks_path:
                # Accept any path that resolves to an existing directory (e.g. ~/.githooks)
                resolved = pathlib.Path(hooks_path).expanduser()
                if not resolved.is_absolute():
                    resolved = pathlib.Path(project_dir) / resolved
                if resolved.is_dir():
                    print(f"PASS git:core.hooksPath={hooks_path}")
                else:
                    print(f"WARN git:core.hooksPath={hooks_path} (directory not found)")
                    warns += 1
            else:
                print("WARN git:core.hooksPath not set")
                print("       Run: git config core.hooksPath .githooks")
                warns += 1
        else:
            print("WARN git:not a git repository")
            warns += 1
    except FileNotFoundError:
        print("WARN git:not found")
        warns += 1

    # Claude Code plugin check
    plugin_path = pathlib.Path.home() / ".claude" / "plugins" / "superharness"
    if plugin_path.exists():
        print("PASS plugin:claude-code superharness installed")
    else:
        print("WARN plugin:claude-code superharness not installed")
        adapter_install = _REPO_ROOT / "adapters" / "claude-code" / "install.sh"
        if adapter_install.exists():
            print(f"       Run: bash {adapter_install}")
        else:
            print(
                "       Run: bash adapters/claude-code/install.sh  (from superharness repo)"
            )
        warns += 1

    # watcher check
    sys_platform = platform.system()
    if sys_platform == "Darwin":
        label, loaded = _operator_launchd_status(project_dir)
        if loaded:
            print(f"PASS watcher:{label} loaded")
        elif _operator_running_for_project(project_dir):
            print(
                "PASS watcher: live operator process detected for this project (provides watcher functionality)"
            )
        else:
            print(f"WARN watcher:{label} not loaded")
            print(
                "       The background watcher is required — install the Guardian with: shux operator install -p . "
                "(this replaces the inbox watcher job of this project)"
            )
            print(
                "       Or use foreground mode instead: superharness watch --foreground --project ."
            )
            warns += 1
    elif sys_platform == "Linux":
        print("INFO watcher:launchd not available (non-macOS)")
        print("       Use foreground mode: superharness watch --foreground --project .")
    else:
        print(
            f"INFO watcher:platform {sys_platform} — use foreground mode: superharness watch --foreground --project ."
        )

    try:
        health_lines = _automation_health_lines(project_dir, sys_platform)
    except Exception as e:
        health_lines = [f"WARN automation: health check failed ({e})"]
    for line in health_lines:
        print(line)
        if line.startswith("WARN"):
            warns += 1

    # Optional: MCP memory server check (informational only)
    mcp_config = pathlib.Path.home() / ".claude" / "settings.json"
    if mcp_config.exists():
        import json as _json

        try:
            settings = _json.loads(mcp_config.read_text(encoding="utf-8"))
            mcp_servers = settings.get("mcpServers", {})
            has_memory = any(
                "mem" in name.lower() or "memory" in name.lower()
                for name in mcp_servers
            )
            if has_memory:
                print("INFO mcp:memory server configured (optional enhancement)")
            else:
                print(
                    "INFO mcp:no memory server detected (optional — see docs/reference/MCP-MEMORY.md)"
                )
        except Exception as e:
            logger.warning("doctor.py unexpected error: %s", e, exc_info=True)
            pass
    # Module health check
    try:
        from superharness.modules.registry import enabled_modules
        import yaml as _yaml

        modules_dir = pathlib.Path(project_dir) / ".superharness" / "modules"
        enabled = enabled_modules(pathlib.Path(project_dir))
        if enabled:
            # Check each enabled module for missing env dependencies
            for mod_name in sorted(enabled):
                mod_file = modules_dir / f"{mod_name}.yaml"
                if mod_file.exists():
                    try:
                        mod_data = _yaml.safe_load(mod_file.read_text(encoding="utf-8"))
                        detect = (
                            mod_data.get("detect", {})
                            if isinstance(mod_data, dict)
                            else {}
                        )
                        env_var = (
                            detect.get("env") if isinstance(detect, dict) else None
                        )
                        if env_var and not os.environ.get(env_var):
                            print(f"WARN module:{mod_name} — {env_var} not set")
                            warns += 1
                    except Exception as e:
                        logger.warning(
                            "doctor.py unexpected error: %s", e, exc_info=True
                        )
                        pass
            print(
                f"PASS modules: {len(enabled)} enabled ({', '.join(sorted(enabled))})"
            )
        else:
            print("INFO modules: none enabled — run 'shux enhance' to add integrations")
    except Exception as e:
        logger.warning("doctor.py unexpected error: %s", e, exc_info=True)
        pass
    # SQLite state DB health. Parity (YAML↔SQLite drift) is trivially
    # PASS post-migration — SQLite is the sole source of truth — but we
    # still emit a parity: line so consumers and tests that grep for it
    # see the current contract.
    from superharness.utils.paths import (
        is_project_initialized,
        resolve_xdg_state_db_path,
    )

    legacy_db = os.path.join(project_dir, ".superharness", "state.sqlite3")
    xdg_db = resolve_xdg_state_db_path(project_dir)
    # Split-brain detection: both XDG and legacy DBs exist simultaneously.
    if os.path.isfile(xdg_db) and os.path.isfile(legacy_db):
        print(
            "WARN state-db: split-brain — both XDG state.db and legacy .superharness/state.sqlite3 exist"
        )
        print(f"  XDG:    {xdg_db}")
        print(f"  Legacy: {legacy_db}")
        print(f"  Run: shux migrate-state --project {project_dir}")
        warns += 1
    if is_project_initialized(project_dir):
        try:
            from superharness.engine.db import get_connection, init_db

            _conn = get_connection(project_dir)
            try:
                init_db(_conn)
                print("PASS state-db: state.sqlite3 present and initialised")
                print(
                    "PASS parity: SQLite is the sole source of truth (no YAML to drift from)"
                )
            finally:
                _conn.close()
        except Exception as _exc:
            print(f"WARN state-db: check failed ({_exc})")
            print("WARN parity: state-db check failed; cannot verify")
            warns += 1
    else:
        # Check if the project has a legacy state.sqlite3 that hasn't been migrated
        if os.path.isfile(legacy_db):
            print(
                "WARN state-db: legacy .superharness/state.sqlite3 found — project not yet migrated to XDG path"
            )
            print(f"  Run: shux migrate-state --project {project_dir}")
            warns += 1
        else:
            print(
                "FAIL state-db: state.sqlite3 not found — run 'shux init' to initialise"
            )
            failures += 1
        print("INFO parity: skipped (no state.sqlite3)")

    # Fleet check: user-specific local GPU inference endpoints
    from superharness.engine.model_router import _load_fleet_config, fleet_health

    fleet = _load_fleet_config()
    if fleet:
        endpoints = fleet.get("endpoints", {})
        health_rows = fleet_health()
        for t, model, status in health_rows:
            ep = endpoints.get(t) or endpoints.get("all", "?")
            if status == "ok":
                print(f"PASS fleet/{t}: {model} @ {ep}")
            elif status == "model-missing":
                print(
                    f"WARN fleet/{t}: model {model!r} not found at {ep} — pull it or fix fleet.yaml"
                )
                warns += 1
            else:
                print(
                    f"WARN fleet/{t}: endpoint {ep} unreachable — is the server running?"
                )
                warns += 1
        print("  Agent: opencode tiers mapped to fleet models")
    else:
        print("INFO fleet: no fleet.yaml found — local GPU inference not configured")
        print(
            "  → Create ~/.config/superharness/fleet.yaml to enable local model routing"
        )

    print(f"summary: failures={failures} warnings={warns}")
    if failures > 0:
        print()
        print("→ Fix the failures above, then re-run 'shux doctor'.")
        sys.exit(1)
    if opts.check and warns > 0:
        sys.exit(1)
    print()
    print(
        "→ Next: run 'shux contract' to see your tasks, or 'shux dashboard' to open the dashboard."
    )


if __name__ == "__main__":
    main()
