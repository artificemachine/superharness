"""Sync superharness's model bindings from the owner's model catalog.

The catalog (``model-catalog.json``, schema 1) is the machine copy of the
owner's price sheet: one row per model with provider, tier, API id, list price
and status. This module reads it and proposes, for every model already bound
in ``model-bindings.yaml``, the catalog's current model for the same provider
and tier. It never adds a tier the operator did not bind and never chooses a
provider the harness does not list (``default_provider`` and the opt-in
``fallback_providers``). Every function is pure apart from the one file read
in :func:`load_catalog`; problems are reported, never raised.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from superharness.engine.model_bindings import BindingsFile

CATALOG_SCHEMA_VERSION = 1

# Binding tiers mapped to the catalog's tiers (the price sheet's levels).
# ``final-review`` uses the frontier level, like ``escalate-2``.
BINDING_TO_CATALOG_TIER = {
    "bulk": "fast",
    "default": "mid",
    "escalate-1": "flagship",
    "escalate-2": "frontier",
    "final-review": "frontier",
}

# Catalog provider names (as written in the sheet) normalized to binding
# provider names. A bindings file can override one with
# ``providers.<binding provider>.catalog_provider: <catalog provider>``.
PROVIDER_ALIASES = {
    "anthropic": "anthropic",
    "openai": "openai",
    "deepseek": "deepseek",
    "alibaba": "alibaba",
    "qwen": "alibaba",
    "dashscope": "alibaba",
    "alibaba-token-plan": "alibaba",
    "alibaba-coding-plan": "alibaba",
    "moonshotai": "moonshot",
    "google": "google",
    "gemini": "google",
    "mistral": "mistral",
    "xai": "xai",
    "x-ai": "xai",
    "moonshot": "moonshot",
    "moonshot (kimi)": "moonshot",
    "kimi": "moonshot",
    "amazon": "amazon",
    "microsoft": "microsoft",
    "z.ai": "zai",
    "zai": "zai",
    "zai-coding-plan": "zai",
}

_REQUIRED_MODEL_KEYS = ("provider", "model", "tier", "api_id", "status")


@dataclass(frozen=True)
class CatalogEntry:
    provider: str
    model: str
    tier: str
    api_id: str | None
    input_price: float | None
    output_price: float | None
    status: str

    @property
    def blended_price(self) -> float | None:
        """Three parts input to one part output, the sheet's comparison price."""
        if self.input_price is None or self.output_price is None:
            return None
        return (3 * self.input_price + self.output_price) / 4


@dataclass(frozen=True)
class Catalog:
    path: Path
    status: str
    reason: str = ""
    verified: str = ""
    entries: list[CatalogEntry] = field(default_factory=list)


def normalize_provider(name: str) -> str:
    key = name.strip().lower()
    return PROVIDER_ALIASES.get(key, key)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def load_catalog(path: Path) -> Catalog:
    """Read and validate a schema-1 catalog; ``status`` is ok, missing or invalid."""
    if not path.exists():
        return Catalog(path, "missing", f"no catalog at {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return Catalog(path, "invalid", f"cannot read {path}: {exc}")
    except json.JSONDecodeError as exc:
        return Catalog(path, "invalid", f"invalid JSON in {path}: {exc}")
    if not isinstance(data, dict) or data.get("schema_version") != CATALOG_SCHEMA_VERSION:
        return Catalog(path, "invalid", f"expected schema_version {CATALOG_SCHEMA_VERSION}")
    models = data.get("models")
    if not isinstance(models, list):
        return Catalog(path, "invalid", "`models` must be a list")
    entries: list[CatalogEntry] = []
    for index, row in enumerate(models):
        if not isinstance(row, dict) or any(key not in row for key in _REQUIRED_MODEL_KEYS):
            return Catalog(path, "invalid", f"model #{index} misses one of {_REQUIRED_MODEL_KEYS}")
        api_id = row["api_id"]
        entries.append(
            CatalogEntry(
                provider=normalize_provider(str(row["provider"])),
                model=str(row["model"]),
                tier=str(row["tier"]),
                api_id=api_id.strip() if isinstance(api_id, str) and api_id.strip() else None,
                input_price=_number(row.get("input_usd_per_mtok")),
                output_price=_number(row.get("output_usd_per_mtok")),
                status=str(row["status"]),
            )
        )
    return Catalog(path, "ok", verified=str(data.get("verified", "")), entries=entries)


def _bare_id(model_id: str) -> str:
    """``deepseek/deepseek-v4-pro`` -> ``deepseek-v4-pro``: catalogs name bare ids."""
    return model_id.split("/", 1)[1] if "/" in model_id else model_id


def _with_prefix_of(current: str, bare: str) -> str:
    """Keep the binding's own ``provider/`` prefix style when proposing a new id."""
    return f"{current.split('/', 1)[0]}/{bare}" if "/" in current else bare


def _catalog_provider(bindings: BindingsFile, provider: str) -> str:
    providers = bindings.data.get("providers")
    meta = providers.get(provider) if isinstance(providers, dict) else None
    override = meta.get("catalog_provider") if isinstance(meta, dict) else None
    return normalize_provider(override if isinstance(override, str) and override else provider)


def _choose(catalog: Catalog, provider: str, catalog_tier: str) -> CatalogEntry | None:
    """The cheapest active model of ``provider`` in ``catalog_tier`` that has an API id."""
    candidates = [
        entry
        for entry in catalog.entries
        if entry.provider == provider
        and entry.tier == catalog_tier
        and entry.status == "active"
        and entry.api_id
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda e: (e.blended_price is None, e.blended_price or 0.0, e.model))


def _harness_providers(entry: dict[str, Any]) -> list[str]:
    default = entry.get("default_provider")
    providers = [default] if isinstance(default, str) and default else []
    extra = entry.get("fallback_providers")
    if isinstance(extra, list):
        for name in extra:
            if isinstance(name, str) and name and name not in providers:
                providers.append(name)
    return providers


def propose_sync(bindings: BindingsFile, catalog: Catalog) -> list[dict[str, Any]]:
    """One row per bound model of every harness provider, with the catalog's verdict.

    ``action`` is ``keep`` (already the catalog's model), ``update`` (the
    catalog names another active model for this provider and tier), ``retired``
    (the bound model is retired in the catalog and no active replacement
    exists), ``other-tier`` (the bound model is an active catalog model filed
    under another tier, so the operator's choice is kept; ``catalog_tier``
    names it), ``pinned`` (the binding carries ``pinned: true``: the operator
    fixed it, nothing is proposed) or ``unknown`` (the model is not in the
    catalog).
    """
    rows: list[dict[str, Any]] = []
    harnesses = bindings.data.get("harnesses")
    if not isinstance(harnesses, dict):
        return rows
    for harness in sorted(harnesses):
        entry = harnesses[harness]
        if not isinstance(entry, dict) or not isinstance(entry.get("bindings"), dict):
            continue
        for provider in _harness_providers(entry):
            provider_bindings = entry["bindings"].get(provider)
            if not isinstance(provider_bindings, dict):
                continue
            catalog_provider = _catalog_provider(bindings, provider)
            for tier, binding in provider_bindings.items():
                current = binding.get("id") if isinstance(binding, dict) else None
                if not isinstance(current, str) or not current.strip():
                    continue
                current = current.strip()
                row: dict[str, Any] = {
                    "harness": harness,
                    "provider": provider,
                    "tier": str(tier),
                    "current": current,
                    "proposed": None,
                    "action": "unknown",
                    "price": None,
                    "catalog_tier": None,
                }
                if binding.get("pinned") is True:
                    # The operator fixed this model by hand: never propose
                    # another one. It still confirms the provider when the
                    # catalog lists it as active (``catalog_tier`` set).
                    row["action"] = "pinned"
                    pinned_entry = next(
                        (e for e in catalog.entries
                         if e.provider == catalog_provider and e.api_id == _bare_id(current)
                         and e.status == "active"),
                        None,
                    )
                    row["catalog_tier"] = pinned_entry.tier if pinned_entry else None
                    rows.append(row)
                    continue
                catalog_tier = BINDING_TO_CATALOG_TIER.get(str(tier))
                chosen = _choose(catalog, catalog_provider, catalog_tier) if catalog_tier else None
                retired = any(
                    e.provider == catalog_provider and e.api_id == _bare_id(current) and e.status == "retired"
                    for e in catalog.entries
                )
                if chosen is not None:
                    row["price"] = chosen.blended_price
                    if chosen.api_id == _bare_id(current):
                        row["action"] = "keep"
                    else:
                        row["action"] = "update"
                        row["proposed"] = _with_prefix_of(current, chosen.api_id or "")
                elif retired:
                    row["action"] = "retired"
                else:
                    filed = next(
                        (e for e in catalog.entries
                         if e.provider == catalog_provider and e.api_id == _bare_id(current)
                         and e.status == "active"),
                        None,
                    )
                    if filed is not None:
                        row["action"] = "other-tier"
                        row["catalog_tier"] = filed.tier
                rows.append(row)
    return rows


# Row actions that mean the catalog accounts for the bound model.
_CONFIRMING_ACTIONS = {"keep", "update", "other-tier"}


def catalog_date(catalog: Catalog) -> date | None:
    """The catalog's ``verified`` date, or None when it is absent or not ISO."""
    try:
        return date.fromisoformat(catalog.verified.strip()) if catalog.verified else None
    except ValueError:
        return None


def confirmed_providers(rows: list[dict[str, Any]]) -> list[str]:
    """Binding providers the catalog fully accounts for.

    A provider is confirmed when every one of its bound models is kept,
    updated, or found under another tier. One unknown or retired model
    leaves the whole provider unconfirmed, so its ``verified`` date stays.
    """
    by_provider: dict[str, bool] = {}
    for row in rows:
        ok = row.get("action") in _CONFIRMING_ACTIONS or (
            row.get("action") == "pinned" and bool(row.get("catalog_tier"))
        )
        by_provider[row["provider"]] = by_provider.get(row["provider"], True) and ok
    return sorted(name for name, ok in by_provider.items() if ok)


def providers_to_verify(bindings: BindingsFile, providers: list[str], verified: date) -> list[str]:
    """The ``providers`` whose ``verified`` date is missing or older than ``verified``.

    The date only moves forward: a provider checked more recently by hand
    keeps its own date.
    """
    from superharness.engine.model_bindings import _as_date

    meta = bindings.data.get("providers")
    meta = meta if isinstance(meta, dict) else {}
    out = []
    for name in providers:
        entry = meta.get(name)
        current = _as_date(entry.get("verified")) if isinstance(entry, dict) else None
        if current is None or current < verified:
            out.append(name)
    return out


def apply_sync(
    text: str,
    proposals: list[dict[str, Any]],
    verify: list[str] | None = None,
    verified: date | None = None,
) -> str:
    """Return the bindings ``text`` with every ``update`` applied, comments kept.

    Each provider in ``verify`` gets ``providers.<name>.verified: <verified>``.
    """
    import io

    from ruamel.yaml import YAML

    round_trip = YAML()
    round_trip.preserve_quotes = True
    document = round_trip.load(text)
    for proposal in proposals:
        if proposal.get("action") != "update" or not proposal.get("proposed"):
            continue
        bindings = document["harnesses"][proposal["harness"]]["bindings"]
        bindings[proposal["provider"]][proposal["tier"]]["id"] = proposal["proposed"]
    if verify and verified is not None:
        if not isinstance(document.get("providers"), dict):
            document["providers"] = {}
        for name in verify:
            if not isinstance(document["providers"].get(name), dict):
                document["providers"][name] = {}
            document["providers"][name]["verified"] = verified
    out = io.StringIO()
    round_trip.dump(document, out)
    return out.getvalue()
