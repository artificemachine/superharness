"""Tests for the dashboard's model bindings panel (engine/model_bindings_view.py + dashboard-ui)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from superharness.engine.model_bindings import load_bindings
from superharness.engine.model_bindings_view import (
    TIERS,
    bindings_view,
    harness_options,
    set_binding,
    validate_choice,
)
from superharness.engine.model_catalog_sync import load_catalog

_BINDINGS = """schema: 2
providers:
  deepseek:
    verified: 2026-12-03
  alibaba-token-plan:
    verified: 2026-12-03
harnesses:
  pi:
    default_provider: deepseek
    bindings:
      deepseek:
        bulk:
          id: deepseek/deepseek-flash  # cheap tier
        escalate-1:
          id: deepseek/deepseek-v4-pro
          ids: [deepseek/deepseek-v4-pro-old]
  opencode:
    default_provider: alibaba-token-plan
    fallback_providers: [deepseek]
    bindings:
      alibaba-token-plan:
        default:
          id: qwen3.7-plus
      deepseek:
        default:
          id: deepseek-flash
"""

_CATALOG = {
    "schema_version": 1,
    "verified": "2026-12-03",
    "models": [
        {"provider": "DeepSeek", "model": "DeepSeek V4 Pro", "tier": "flagship", "api_id": "deepseek-v4-pro",
         "input_usd_per_mtok": 1.32, "output_usd_per_mtok": 3.96, "status": "active"},
        {"provider": "DeepSeek", "model": "DeepSeek R9", "tier": "frontier", "api_id": "deepseek-r9",
         "input_usd_per_mtok": 2.0, "output_usd_per_mtok": 8.0, "status": "active"},
        {"provider": "DeepSeek", "model": "Old", "tier": "fast", "api_id": "deepseek-old",
         "input_usd_per_mtok": 0.1, "output_usd_per_mtok": 0.2, "status": "retired"},
        {"provider": "Alibaba", "model": "Qwen4-Max", "tier": "frontier", "api_id": "qwen4-max",
         "input_usd_per_mtok": 1.5, "output_usd_per_mtok": 4.5, "status": "active"},
    ],
}


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    bindings = tmp_path / "model-bindings.yaml"
    bindings.write_text(_BINDINGS)
    catalog = tmp_path / "model-catalog.json"
    catalog.write_text(json.dumps(_CATALOG))
    return bindings, catalog


def _ids(options: list[dict]) -> list[str]:
    return [o["id"] for o in options]


def test_view_shows_default_provider_ladder_per_tier(files: tuple[Path, Path]) -> None:
    bindings, catalog = files
    view = bindings_view(load_bindings(bindings), load_catalog(catalog))

    by_harness = {h["harness"]: h for h in view["harnesses"]}
    assert view["tiers"] == list(TIERS)
    assert by_harness["pi"]["tiers"] == {
        "bulk": "deepseek/deepseek-flash", "default": None, "escalate-1": "deepseek/deepseek-v4-pro",
        "escalate-2": None, "final-review": None,
    }
    assert by_harness["opencode"]["provider"] == "alibaba-token-plan"
    assert by_harness["opencode"]["fallback_providers"] == ["deepseek"]


def test_options_are_same_provider_bound_ids_plus_active_catalog_models(files: tuple[Path, Path]) -> None:
    bindings, catalog = files
    options = harness_options(load_bindings(bindings), "pi", load_catalog(catalog))

    # Bound ids (and alternates) first, then catalog models not already bound,
    # with the binding's provider/ prefix; retired models are never offered.
    assert _ids(options) == [
        "deepseek/deepseek-flash", "deepseek/deepseek-v4-pro", "deepseek/deepseek-v4-pro-old",
        "deepseek/deepseek-r9",
    ]
    assert options[1]["catalog_tier"] == "flagship"
    # opencode only gets its default provider's models, never its fallback's.
    assert _ids(harness_options(load_bindings(bindings), "opencode", load_catalog(catalog))) == [
        "qwen3.7-plus", "qwen4-max",
    ]


def test_options_without_catalog_are_bound_ids_only(files: tuple[Path, Path]) -> None:
    bindings, _ = files
    assert _ids(harness_options(load_bindings(bindings), "opencode", None)) == ["qwen3.7-plus"]


@pytest.mark.parametrize(
    ("harness", "tier", "model", "reason"),
    [
        ("pi", "default", "deepseek/deepseek-r9", None),
        ("pi", "default", "qwen4-max", "not a model of pi's provider"),
        ("pi", "default", "rm -rf /", "not a model of pi's provider"),
        ("pi", "sideways", "deepseek/deepseek-r9", "unknown tier"),
        ("nope", "default", "deepseek/deepseek-r9", "unknown harness"),
        ("pi", "default", 3, "must be strings"),
    ],
)
def test_validate_choice(files: tuple[Path, Path], harness, tier, model, reason) -> None:
    bindings, catalog = files
    refusal = validate_choice(load_bindings(bindings), load_catalog(catalog), harness, tier, model)
    assert refusal is None if reason is None else reason in refusal


def test_set_binding_changes_only_the_id_and_keeps_comments(files: tuple[Path, Path]) -> None:
    pytest.importorskip("ruamel.yaml")
    bindings, _ = files
    text = set_binding(bindings.read_text(), "pi", "bulk", "deepseek/deepseek-r9")
    text = set_binding(text, "pi", "final-review", "deepseek/deepseek-r9")

    assert "id: deepseek/deepseek-r9  # cheap tier" in text
    assert "ids: [deepseek/deepseek-v4-pro-old]" in text
    bindings.write_text(text)
    pi = load_bindings(bindings).data["harnesses"]["pi"]["bindings"]["deepseek"]
    assert pi["final-review"] == {"id": "deepseek/deepseek-r9", "pinned": True}
    assert pi["bulk"]["pinned"] is True  # a hand-picked model is pinned
    view = bindings_view(load_bindings(bindings), None)
    assert {h["harness"]: h for h in view["harnesses"]}["pi"]["pinned"] == ["bulk", "final-review"]


def test_set_binding_without_pin(files: tuple[Path, Path]) -> None:
    pytest.importorskip("ruamel.yaml")
    bindings, _ = files
    text = set_binding(bindings.read_text(), "pi", "escalate-1", "deepseek/deepseek-r9", pin=False)
    assert "pinned" not in text


_DASH = Path(__file__).resolve().parents[2] / "src" / "superharness" / "scripts" / "dashboard-ui.py"


@pytest.fixture(scope="module")
def dash():
    spec = importlib.util.spec_from_file_location("dashboard_ui_model_bindings", _DASH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["dashboard_ui_model_bindings"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_dashboard_post_writes_allowed_choice_with_backup(
    dash, files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("ruamel.yaml")
    bindings, _ = files
    monkeypatch.setenv("SUPERHARNESS_CONFIG_DIR", str(bindings.parent))
    handler = dash.Handler.__new__(dash.Handler)

    data, status = handler._model_bindings_post({"harness": "pi", "tier": "bulk", "model": "deepseek/deepseek-r9"})

    assert status == 200, data
    assert data["saved"]["backup"]
    assert {h["harness"]: h for h in data["harnesses"]}["pi"]["tiers"]["bulk"] == "deepseek/deepseek-r9"
    assert list(bindings.parent.glob("model-bindings.yaml.bak-*"))


def test_dashboard_post_refuses_other_provider_and_writes_nothing(
    dash, files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    bindings, _ = files
    monkeypatch.setenv("SUPERHARNESS_CONFIG_DIR", str(bindings.parent))
    before = bindings.read_bytes()
    handler = dash.Handler.__new__(dash.Handler)

    data, status = handler._model_bindings_post({"harness": "pi", "tier": "bulk", "model": "qwen4-max"})

    assert status == 400
    assert "not a model" in data["error"]
    assert bindings.read_bytes() == before
    assert not list(bindings.parent.glob("model-bindings.yaml.bak-*"))
