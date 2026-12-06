"""auto_close in profile.yaml is a strict boolean, like auto_approve_plans.

A mistyped value must never turn the watcher's auto-close on: ``auto_close:
"false"`` is a non-empty string and used to be truthy.
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from superharness.commands import inbox_watch
from superharness.engine.profile import auto_close_enabled


@pytest.mark.parametrize(
    ("profile", "expected"),
    [
        ({}, True),
        (None, False),
        ([], False),
        ({"autonomy": "ai_driven"}, True),
        ({"autonomy": "supervised"}, False),
        ({"auto_close": True}, True),
        ({"auto_close": False}, False),
        ({"autonomy": "supervised", "auto_close": True}, True),
        ({"autonomy": "ai_driven", "auto_close": False}, False),
        # Mistyped values are refused, never coerced: not even under ai_driven.
        ({"auto_close": "false"}, False),
        ({"auto_close": "true"}, False),
        ({"auto_close": "no"}, False),
        ({"auto_close": 1}, False),
        ({"auto_close": 0}, False),
        ({"auto_close": None}, False),
        ({"auto_close": ["true"]}, False),
    ],
)
def test_auto_close_enabled(profile: object, expected: bool) -> None:
    assert auto_close_enabled(profile) is expected


def _write_profile(project: Path, text: str) -> None:
    sh = project / ".superharness"
    sh.mkdir(parents=True, exist_ok=True)
    (sh / "profile.yaml").write_text(text, encoding="utf-8")


@pytest.fixture
def load_tasks_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record whether the watcher got past the auto_close gate."""
    calls: list[str] = []

    def fake_load_tasks(project_dir: str) -> list[dict]:
        calls.append(project_dir)
        return []

    monkeypatch.setattr(inbox_watch, "_load_tasks", fake_load_tasks)
    return calls


@pytest.mark.parametrize(
    "func_name", ["_auto_close_report_ready", "_auto_close_review_passed"]
)
@pytest.mark.parametrize(
    ("profile_text", "passes_gate"),
    [
        ("auto_close: true\n", True),
        ("autonomy: ai_driven\n", True),
        ("", True),
        ("auto_close: false\n", False),
        ("autonomy: supervised\n", False),
        ('auto_close: "false"\n', False),
        ('autonomy: ai_driven\nauto_close: "no"\n', False),
        ("auto_close: 1\n", False),
        ("auto_close:\n", False),
        ("~\n", False),
        ("- auto_close\n", False),
    ],
)
def test_watcher_gate_requires_a_real_boolean(
    tmp_path: Path,
    load_tasks_calls: list[str],
    func_name: str,
    profile_text: str,
    passes_gate: bool,
) -> None:
    _write_profile(tmp_path, profile_text)

    getattr(inbox_watch, func_name)(str(tmp_path))

    assert bool(load_tasks_calls) is passes_gate


@pytest.mark.parametrize(
    "func_name", ["_auto_close_report_ready", "_auto_close_review_passed"]
)
def test_watcher_gate_without_profile_follows_default_autonomy(
    tmp_path: Path, load_tasks_calls: list[str], func_name: str
) -> None:
    getattr(inbox_watch, func_name)(str(tmp_path))

    assert load_tasks_calls == [str(tmp_path)]


def test_report_ready_uses_configured_peer_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from superharness.engine import db, handoffs_dao, report_verifier

    @dataclass
    class Report:
        metadata: dict

    _write_profile(
        tmp_path,
        "auto_close: true\nautonomy: supervised\npeer_reviewers: [pi]\n"
        "budget:\n  auto_review_usd_threshold: 1.0\n",
    )
    project = str(tmp_path)
    task = {"id": "task-1", "status": "report_ready", "owner": "claude-code"}
    monkeypatch.setattr(inbox_watch, "_load_tasks", lambda _: [task])
    monkeypatch.setattr(db, "managed_connection", lambda _: nullcontext(object()))
    monkeypatch.setattr(
        handoffs_dao,
        "get_latest",
        lambda *_: Report({"tests_passed": True, "cost_usd": 0.5}),
    )
    monkeypatch.setattr(
        report_verifier, "verify_report", lambda *_: SimpleNamespace(passed=True)
    )
    trigger = Mock(return_value=True)
    monkeypatch.setattr(inbox_watch, "_trigger_auto_review", trigger)
    monkeypatch.setattr("superharness.engine.state_writer.mirror_task_dict", Mock())

    inbox_watch._auto_close_report_ready(project)

    trigger.assert_called_once_with(project, "task-1", ["pi"])


def test_structured_review_verdict_takes_precedence_over_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from superharness.engine import state_reader, state_writer

    _write_profile(tmp_path, "auto_close: true\n")
    project = str(tmp_path)
    monkeypatch.setattr(
        inbox_watch,
        "_load_tasks",
        lambda _: [{"id": "task-1", "status": "review_requested"}],
    )
    monkeypatch.setattr(
        state_reader,
        "get_inbox_items",
        lambda _: [
            {
                "task": "task-1",
                "status": "done",
                "to": "pi",
                "outcome": 'review_verdict: "fail"\nnote: LGTM was premature\n',
            }
        ],
    )
    transition = Mock(return_value=True)
    close = Mock()
    monkeypatch.setattr(state_writer, "set_task_status", transition)
    monkeypatch.setattr("superharness.commands.close.close_task", close)

    inbox_watch._auto_close_review_passed(project)

    transition.assert_called_once_with(project, "task-1", "review_failed")
    close.assert_not_called()
