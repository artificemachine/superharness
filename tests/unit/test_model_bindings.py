"""Tests for superharness's model bindings file model (engine/model_bindings.py)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from superharness.engine.model_bindings import (
    load_bindings,
    provider_ladder,
    stale_providers,
)

_BINDINGS = """schema: 2
tiers: [bulk, default, escalate-1, escalate-2, final-review]
providers:
  fresh-provider:
    verified: 2026-10-24
  old-provider:
    verified: 2026-10-01
harnesses:
  codex-cli:
    default_provider: fresh-provider
    bindings:
      fresh-provider:
        bulk:
          id: ladder-bulk
        default:
          id: ladder-default
        escalate-1:
          id: ladder-escalate
        escalate-2:
          id: ladder-escalate-2
      old-provider:
        default:
          id: other-provider-default
  pi:
    default_provider: old-provider
    bindings:
      old-provider:
        default:
          id: pi-default
  opencode:
    default_provider: unverified-provider
    bindings:
      unverified-provider:
        default:
          id: opencode-default
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "model-bindings.yaml"
    path.write_text(text)
    return path


def test_load_reports_missing_file(tmp_path: Path) -> None:
    """An absent file is reported as missing, never raised."""
    bindings = load_bindings(tmp_path / "absent.yaml")

    assert bindings.status == "missing"
    assert bindings.data == {}


@pytest.mark.parametrize(
    ("text", "reason_fragment"),
    [
        ("schema: 1\nharnesses: {}\n", "schema"),
        ("schema: 2\nharnesses: [unclosed\n", "YAML"),
        ("- just\n- a list\n", "mapping"),
    ],
)
def test_load_rejects_wrong_schema(tmp_path: Path, text: str, reason_fragment: str) -> None:
    """A wrong schema, unreadable YAML or a non-mapping document is invalid, with a reason."""
    bindings = load_bindings(_write(tmp_path, text))

    assert bindings.status == "invalid"
    assert reason_fragment in bindings.reason
    assert bindings.data == {}


def test_ladder_orders_higher_tiers_then_lower(tmp_path: Path) -> None:
    """The bound model comes first, then higher tiers, then lower ones, in one provider only."""
    bindings = load_bindings(_write(tmp_path, _BINDINGS))

    assert bindings.status == "ok"
    assert provider_ladder(bindings, "codex-cli", "default") == [
        "ladder-default",
        "ladder-escalate",
        "ladder-escalate-2",
        "ladder-bulk",
    ]
    assert provider_ladder(bindings, "codex-cli", "final-review") == []
    assert provider_ladder(bindings, "gemini-cli", "default") == []


def test_stale_providers_uses_review_after_days(tmp_path: Path) -> None:
    """Bound providers older than review_after_days (default 5) or never verified are stale."""
    bindings = load_bindings(_write(tmp_path, _BINDINGS))

    assert stale_providers(bindings, date(2026, 10, 26)) == [
        "old-provider",
        "unverified-provider",
    ]

    stricter = load_bindings(_write(tmp_path, "review_after_days: 1\n" + _BINDINGS))
    assert stale_providers(stricter, date(2026, 10, 26)) == [
        "fresh-provider",
        "old-provider",
        "unverified-provider",
    ]


_CROSS_PROVIDER = """schema: 2
tiers: [bulk, default, escalate-1]
providers:
  anthropic:
    verified: 2026-12-03
  qwen:
    verified: 2026-12-03
  deepseek:
    verified: 2026-10-01
harnesses:
  opencode:
    default_provider: anthropic
    fallback_providers: [qwen, anthropic, deepseek, missing-provider, qwen]
    bindings:
      anthropic:
        bulk:
          id: a-bulk
        default:
          id: a-default
      qwen:
        default:
          id: q-default
        escalate-1:
          id: q-escalate
      deepseek:
        bulk:
          id: d-bulk
        default:
          id: a-default
  claude-code:
    default_provider: anthropic
    bindings:
      anthropic:
        default:
          id: a-default
      qwen:
        default:
          id: q-default
"""


def test_ladder_continues_into_opt_in_fallback_providers(tmp_path: Path) -> None:
    """With fallback_providers, the ladder leaves the default provider, in the listed order."""
    bindings = load_bindings(_write(tmp_path, _CROSS_PROVIDER))

    assert provider_ladder(bindings, "opencode", "default") == [
        "a-default",
        "a-bulk",
        "q-default",
        "q-escalate",
        "d-bulk",
    ]


def test_ladder_without_fallback_providers_stays_in_default_provider(tmp_path: Path) -> None:
    """A harness that does not opt in never resolves to another provider."""
    bindings = load_bindings(_write(tmp_path, _CROSS_PROVIDER))

    assert provider_ladder(bindings, "claude-code", "default") == ["a-default"]


def test_ladder_needs_a_default_provider_binding(tmp_path: Path) -> None:
    """A tier unbound in the default provider has no ladder, even with fallback providers."""
    bindings = load_bindings(_write(tmp_path, _CROSS_PROVIDER))

    assert provider_ladder(bindings, "opencode", "escalate-1") == []


def test_stale_providers_include_fallback_providers(tmp_path: Path) -> None:
    """A fallback provider is bound, so its verified date is checked too."""
    bindings = load_bindings(_write(tmp_path, _CROSS_PROVIDER))

    assert stale_providers(bindings, date(2026, 12, 4)) == ["deepseek", "missing-provider"]
