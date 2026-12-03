"""Probe-based model discovery.

Iteration 3 of PLAN-dynamic-model-selection.md.

CLIs without a native model-list command (codex, claude, gemini) are probed:
for each candidate in the manifest's ``accept`` chain, dispatch a one-token
call with that model and observe the exit code + stderr.  rc=0 → discovered;
a "not supported"-class error → rejected; anything else → unknown.

Each probe is bounded by the remaining chain budget. On POSIX, timed-out
probes are terminated with their process group; on Windows, taskkill terminates
the process tree.
"""

from __future__ import annotations

import ntpath
import os
import signal
import subprocess
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from tempfile import TemporaryFile

from superharness.engine.model_discovery import DiscoveredModel

# Per-agent probe command templates. `{model}` is replaced with the
# candidate id. The prompt is deliberately a one-token reply so probe
# cost is minimal.
PROBE_COMMANDS: dict[str, list[str]] = {
    "codex-cli": ["codex", "exec", "--model", "{model}", "reply with the single word ok"],
    "claude-code": ["claude", "-p", "--model", "{model}", "reply with the single word ok"],
    "gemini-cli": ["gemini", "-p", "-m", "{model}", "reply with the single word ok"],
}

_PROBE_TIMEOUT_MIN_SECONDS = 15.0
_TASKKILL_TIMEOUT_SECONDS = 2.0
_PROBE_WAIT_TIMEOUT_SECONDS = 1.0
PROBE_CLEANUP_TIMEOUT_SECONDS = _TASKKILL_TIMEOUT_SECONDS + _PROBE_WAIT_TIMEOUT_SECONDS

# Reject patterns: stderr substrings identifying an auth/model mismatch as
# opposed to a transient failure.
_REJECT_PATTERNS = (
    "not supported",
    "invalid model",
    "model not found",
    "no such model",
    "does not exist",
)


def _kill_windows_probe_tree(process: subprocess.Popen) -> None:
    try:
        system_root = os.environ.get("SYSTEMROOT", "")
        drive, root = ntpath.splitdrive(system_root)
        if len(drive) != 2 or not drive.endswith(":") or not root.startswith(("\\", "/")):
            raise RuntimeError("SystemRoot must be a fully qualified local path")
        taskkill = ntpath.join(system_root, "System32", "taskkill.exe")
        result = subprocess.run(
            [taskkill, "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=_TASKKILL_TIMEOUT_SECONDS, check=False,
        )
        if result.returncode:
            raise RuntimeError(f"taskkill failed with exit code {result.returncode}")
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        process.kill()
        raise RuntimeError("could not terminate probe process tree") from exc
    finally:
        process.wait(timeout=_PROBE_WAIT_TIMEOUT_SECONDS)


def _run_probe_command(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    if os.name == "nt":
        # A descendant retaining a pipe handle can block Windows reader threads.
        with TemporaryFile(mode="w+", errors="replace") as out, TemporaryFile(mode="w+", errors="replace") as err:
            process = subprocess.Popen(cmd, stdout=out, stderr=err, text=True)
            try:
                status = process.wait(timeout=timeout)
            except BaseException:
                _kill_windows_probe_tree(process)
                raise
            out.seek(0)
            err.seek(0)
            return subprocess.CompletedProcess(cmd, status, out.read(), err.read())

    process = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except BaseException:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        try:
            process.wait(timeout=_PROBE_WAIT_TIMEOUT_SECONDS)
        finally:
            if process.stdout is not None:
                process.stdout.close()
            if process.stderr is not None:
                process.stderr.close()
        raise
    return subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)


class ProbeResults(list[DiscoveredModel]):
    def __init__(self) -> None:
        super().__init__()
        self.verdicts: dict[str, str] = {}


@dataclass
class ProbeDiscovery:
    """Probe an accept chain until a working model is found.

    ``budget_seconds`` is the total wall-clock budget for the whole chain;
    each candidate gets ``min(remaining, max(_PROBE_TIMEOUT_MIN_SECONDS,
    remaining / len(chain)))`` so a real agent CLI (which can take ~10s
    just to boot) is never killed before it can answer.  Measured 2026-08-07:
    ``codex exec --model gpt-5.5`` on this host takes ~9.6s to respond, so
    the old ``budget / len(chain)`` per-candidate timeout (~4s) silently
    rejected working models.
    """

    agent: str
    accept_chain: list[str]
    auth_mode: str = "unknown"
    budget_seconds: float = 30.0
    bin_path: str | None = None

    def run(self) -> list[DiscoveredModel]:
        """Probe candidates in order; return DiscoveredModel for acceptances.

        Candidates rejected or unknown are skipped. An empty chain returns
        an empty list immediately. Never raises.
        """
        found = ProbeResults()
        if not self.accept_chain:
            return found
        start = time.monotonic()
        now = datetime.now(UTC)

        for model in self.accept_chain:
            remaining = self.budget_seconds - (time.monotonic() - start)
            if remaining <= 0:
                break
            # Give each candidate at least the boot floor, but never exceed
            # the remaining budget.
            timeout = min(
                remaining,
                max(_PROBE_TIMEOUT_MIN_SECONDS, remaining / len(self.accept_chain)),
            )
            verdict, _, _ = self._probe(model, timeout)
            found.verdicts[model] = verdict
            if verdict == "discovered":
                found.append(
                    DiscoveredModel(
                        id=model,
                        label=model,
                        source="probe",
                        auth_mode=self.auth_mode,
                        probed_at=now,
                    )
                )
                break  # first working model wins (accept chain order)
        return found

    # ------------------------------------------------------------------
    # Classification (unit-tested without subprocess)
    # ------------------------------------------------------------------

    def _classify(self, model: str, returncode: int, stdout: str, stderr: str) -> str:
        """Classify a probe result: 'discovered' | 'rejected' | 'unknown'."""
        if returncode == 0:
            return "discovered"
        combined = (stderr or "") + " " + (stdout or "")
        lowered = combined.lower()
        for pattern in _REJECT_PATTERNS:
            if pattern in lowered:
                return "rejected"
        return "unknown"

    # ------------------------------------------------------------------
    # Subprocess invocation (integration-tested)
    # ------------------------------------------------------------------

    def _probe(self, model: str, timeout: float) -> tuple[str, str, str]:
        """Run one probe dispatch; returns (verdict, stdout, stderr)."""
        cmd_template = PROBE_COMMANDS.get(self.agent)
        if cmd_template is None:
            return "unknown", "", ""
        cmd = [part.replace("{model}", model) for part in cmd_template]
        if self.bin_path:
            cmd = [self.bin_path] + cmd[1:]
        try:
            result = _run_probe_command(cmd, timeout)
        except subprocess.TimeoutExpired:
            return "unknown", "", ""
        except (FileNotFoundError, OSError):
            return "unknown", "", ""
        return (
            self._classify(model, result.returncode, result.stdout, result.stderr),
            result.stdout,
            result.stderr,
        )
