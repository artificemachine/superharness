"""Tests for `shux models sync --from-catalog` (engine/model_catalog_sync.py)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from click.testing import CliRunner

from superharness.commands.models import main as models_main
from superharness.engine.model_bindings import load_bindings
from superharness.engine.model_catalog_sync import (
    confirmed_providers,
    load_catalog,
    propose_sync,
    providers_to_verify,
)

_BINDINGS = """schema: 2
providers:
  anthropic:
    verified: 2026-12-03
  deepseek:
    verified: 2026-12-03
  qwen:
    catalog_provider: Alibaba
    verified: 2026-12-03
harnesses:
  opencode:
    default_provider: deepseek
    fallback_providers: [qwen]
    bindings:
      deepseek:
        bulk:
          id: deepseek/deepseek-chat
        escalate-1:
          id: deepseek/deepseek-v4-pro
      qwen:
        default:
          id: qwen3.6-plus
  claude-code:
    default_provider: anthropic
    bindings:
      anthropic:
        default:
          id: claude-sonnet-4-6  # operator comment kept
        final-review:
          id: claude-opus-4-8
"""


def _model(provider: str, model: str, tier: str, api_id: str | None, price_in: float | None,
           price_out: float | None, status: str = "active") -> dict:
    return {
        "provider": provider, "model": model, "tier": tier, "api_id": api_id,
        "input_usd_per_mtok": price_in, "output_usd_per_mtok": price_out,
        "open_weights": False, "status": status,
    }


_CATALOG = {
    "schema_version": 1,
    "currency": "USD",
    "unit": "per_million_tokens",
    "verified": "2026-12-03",
    "models": [
        _model("DeepSeek", "DeepSeek V4.1 Flash", "fast", "deepseek-flash", 0.3, 1.2),
        _model("DeepSeek", "DeepSeek Chat", "fast", "deepseek-chat", 0.14, 0.28, status="retired"),
        _model("DeepSeek", "DeepSeek V4 Pro", "flagship", "deepseek-v4-pro", 1.32, 3.96),
        _model("Alibaba", "Qwen3.7-Plus", "mid", "qwen3.7-plus", 0.4, 1.6),
        _model("Alibaba", "Qwen expensive mid", "mid", "qwen-pricey", 4.0, 16.0),
        _model("Anthropic", "Claude Sonnet 5.5", "mid", "claude-sonnet-5-5", 2.0, 10.0),
        _model("Anthropic", "No id yet", "mid", None, 0.01, 0.01),
    ],
}


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text)
    return path


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Path, Path]:
    bindings = _write(tmp_path, "model-bindings.yaml", _BINDINGS)
    catalog = _write(tmp_path, "model-catalog.json", json.dumps(_CATALOG))
    return bindings, catalog


def _by_key(rows: list[dict]) -> dict[tuple[str, str, str], dict]:
    return {(r["harness"], r["provider"], r["tier"]): r for r in rows}


def test_proposals_follow_provider_and_tier(setup: tuple[Path, Path]) -> None:
    """Each bound model is matched to the catalog's cheapest active model of its provider and tier."""
    bindings_path, catalog_path = setup
    rows = _by_key(propose_sync(load_bindings(bindings_path), load_catalog(catalog_path)))

    bulk = rows[("opencode", "deepseek", "bulk")]
    assert bulk["action"] == "update"
    assert bulk["proposed"] == "deepseek/deepseek-flash"  # keeps the binding's prefix style
    assert rows[("opencode", "deepseek", "escalate-1")]["action"] == "keep"
    qwen = rows[("opencode", "qwen", "default")]
    assert (qwen["action"], qwen["proposed"]) == ("update", "qwen3.7-plus")  # alias + cheapest
    sonnet = rows[("claude-code", "anthropic", "default")]
    assert sonnet["proposed"] == "claude-sonnet-5-5"  # the id-less row is never chosen
    assert rows[("claude-code", "anthropic", "final-review")]["action"] == "unknown"  # no frontier row


def test_final_review_uses_frontier_and_other_tier_is_kept(tmp_path: Path) -> None:
    """final-review maps to frontier; a model filed under another tier is kept, not called unknown."""
    catalog = dict(_CATALOG, models=_CATALOG["models"] + [
        _model("Anthropic", "Claude Fable 5.2", "frontier", "claude-fable-5-2", 8.0, 40.0),
        _model("Z.ai", "GLM 5.3", "flagship", "glm-5.3", 1.4, 4.4),
    ])
    text = _BINDINGS + """  pi:
    default_provider: zai-coding-plan
    bindings:
      zai-coding-plan:
        escalate-2:
          id: glm-5.3
"""
    rows = _by_key(propose_sync(
        load_bindings(_write(tmp_path, "b.yaml", text)),
        load_catalog(_write(tmp_path, "c.json", json.dumps(catalog))),
    ))

    assert rows[("claude-code", "anthropic", "final-review")]["proposed"] == "claude-fable-5-2"
    glm = rows[("pi", "zai-coding-plan", "escalate-2")]
    assert (glm["action"], glm["catalog_tier"]) == ("other-tier", "flagship")


def test_unlisted_provider_is_never_used(tmp_path: Path, setup: tuple[Path, Path]) -> None:
    """A provider bound but not listed by the harness is not proposed from."""
    _, catalog_path = setup
    text = _BINDINGS.replace("    fallback_providers: [qwen]\n", "")
    rows = propose_sync(load_bindings(_write(tmp_path, "b.yaml", text)), load_catalog(catalog_path))

    assert not any(r["provider"] == "qwen" for r in rows)


def test_retired_without_replacement_is_flagged(tmp_path: Path) -> None:
    """A bound model retired in the catalog, with no active model in its tier, is reported."""
    catalog = dict(_CATALOG, models=[_CATALOG["models"][1]])
    rows = propose_sync(
        load_bindings(_write(tmp_path, "b.yaml", _BINDINGS)),
        load_catalog(_write(tmp_path, "c.json", json.dumps(catalog))),
    )

    assert _by_key(rows)[("opencode", "deepseek", "bulk")]["action"] == "retired"


@pytest.mark.parametrize(
    ("text", "status"),
    [("{not json", "invalid"), (json.dumps({"schema_version": 2, "models": []}), "invalid"),
     (json.dumps({"schema_version": 1, "models": [{"provider": "x"}]}), "invalid")],
)
def test_operator_provider_names_normalize() -> None:
    from superharness.engine.model_catalog_sync import normalize_provider

    assert normalize_provider("alibaba-token-plan") == normalize_provider("Alibaba") == "alibaba"
    assert normalize_provider("moonshotai") == normalize_provider("Moonshot (Kimi)") == "moonshot"
    assert normalize_provider("zai-coding-plan") == normalize_provider("Z.ai") == "zai"


def test_bad_catalog_is_reported_not_raised(tmp_path: Path, text: str, status: str) -> None:
    assert load_catalog(_write(tmp_path, "c.json", text)).status == status
    assert load_catalog(tmp_path / "absent.json").status == "missing"


def test_cli_dry_run_writes_nothing(monkeypatch: pytest.MonkeyPatch, setup: tuple[Path, Path]) -> None:
    bindings_path, catalog_path = setup
    monkeypatch.setenv("SUPERHARNESS_CONFIG_DIR", str(bindings_path.parent))
    before = bindings_path.read_text()

    result = CliRunner().invoke(models_main, ["sync", "--from-catalog", str(catalog_path)])

    assert result.exit_code == 0, result.output
    assert "dry run" in result.output
    assert "deepseek/deepseek-chat -> deepseek/deepseek-flash" in result.output
    assert bindings_path.read_text() == before


def test_cli_apply_updates_and_keeps_comments(
    monkeypatch: pytest.MonkeyPatch, setup: tuple[Path, Path]
) -> None:
    pytest.importorskip("ruamel.yaml")
    bindings_path, catalog_path = setup
    monkeypatch.setenv("SUPERHARNESS_CONFIG_DIR", str(bindings_path.parent))

    result = CliRunner().invoke(models_main, ["sync", "--from-catalog", str(catalog_path), "--apply"])

    assert result.exit_code == 0, result.output
    text = bindings_path.read_text()
    assert "id: deepseek/deepseek-flash" in text
    assert "id: claude-sonnet-5-5  # operator comment kept" in text
    assert list(bindings_path.parent.glob("model-bindings.yaml.bak-*"))


def test_confirmed_providers_need_every_model_accounted_for(setup: tuple[Path, Path]) -> None:
    """One unknown model leaves its provider unconfirmed; keep/update/other-tier confirm."""
    bindings_path, catalog_path = setup
    rows = propose_sync(load_bindings(bindings_path), load_catalog(catalog_path))

    # anthropic's final-review has no frontier row in the fixture: unknown.
    assert confirmed_providers(rows) == ["deepseek", "qwen"]


def test_verified_date_only_moves_forward(tmp_path: Path) -> None:
    text = _BINDINGS.replace("  qwen:\n    catalog_provider: Alibaba\n    verified: 2026-12-03",
                             "  qwen:\n    catalog_provider: Alibaba\n    verified: 2026-12-10")
    bindings = load_bindings(_write(tmp_path, "b.yaml", text))

    assert providers_to_verify(bindings, ["deepseek", "qwen"], date(2026, 12, 5)) == ["deepseek"]


def test_cli_apply_marks_confirmed_providers_verified(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pytest.importorskip("ruamel.yaml")
    bindings_path = _write(tmp_path, "model-bindings.yaml", _BINDINGS.replace("2026-12-03", "2026-11-01"))
    catalog_path = _write(tmp_path, "model-catalog.json", json.dumps(dict(_CATALOG, verified="2026-12-04")))
    monkeypatch.setenv("SUPERHARNESS_CONFIG_DIR", str(tmp_path))

    result = CliRunner().invoke(models_main, ["sync", "--from-catalog", str(catalog_path), "--apply"])

    assert result.exit_code == 0, result.output
    assert "Marking verified 2026-12-04: deepseek, qwen" in result.output
    providers = load_bindings(bindings_path).data["providers"]
    assert str(providers["deepseek"]["verified"]) == "2026-12-04"
    assert str(providers["qwen"]["verified"]) == "2026-12-04"
    assert str(providers["anthropic"]["verified"]) == "2026-11-01"  # final-review unknown


def test_pinned_binding_is_never_proposed_and_confirms_only_when_in_catalog(tmp_path: Path) -> None:
    """``pinned: true`` keeps the operator's model; it confirms the provider only if the catalog lists it."""
    text = _BINDINGS.replace(
        "        bulk:\n          id: deepseek/deepseek-chat\n",
        "        bulk:\n          id: deepseek/deepseek-v4-pro\n          pinned: true\n",
    )
    rows = _by_key(propose_sync(
        load_bindings(_write(tmp_path, "b.yaml", text)),
        load_catalog(_write(tmp_path, "c.json", json.dumps(_CATALOG))),
    ))
    bulk = rows[("opencode", "deepseek", "bulk")]
    assert (bulk["action"], bulk["proposed"], bulk["catalog_tier"]) == ("pinned", None, "flagship")
    assert "deepseek" in confirmed_providers(list(rows.values()))

    unknown = text.replace("id: deepseek/deepseek-v4-pro\n          pinned: true", "id: deepseek/not-in-catalog\n          pinned: true")
    rows = propose_sync(
        load_bindings(_write(tmp_path, "b2.yaml", unknown)),
        load_catalog(_write(tmp_path, "c.json", json.dumps(_CATALOG))),
    )
    assert "deepseek" not in confirmed_providers(rows)
