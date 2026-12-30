"""Dashboard view of the model bindings: one model per harness and tier.

The dashboard shows, for every harness, the model bound to each tier
(bulk, default, escalate-1, escalate-2, final-review) of the harness's
default provider, and lets the operator pick another one. The choices are
limited to models of that same provider: the ids already bound in its
ladder (and their ``ids`` alternates) plus, when a catalog file sits in the
config directory (``model-catalog.json``), the catalog's active models for
that provider. A model outside that list is refused, so the dashboard can
never write an arbitrary string into the bindings file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from superharness.engine.model_bindings import BindingsFile
from superharness.engine.model_catalog_sync import (
    Catalog,
    _bare_id,
    _catalog_provider,
    _with_prefix_of,
)

TIERS = ("bulk", "default", "escalate-1", "escalate-2", "final-review")
CATALOG_FILE = "model-catalog.json"


def catalog_path(config_dir: Path) -> Path:
    """Where the dashboard looks for the owner's catalog: next to the bindings file."""
    return config_dir / CATALOG_FILE


def _ladder(entry: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    provider = entry.get("default_provider")
    all_bindings = entry.get("bindings")
    if not isinstance(provider, str) or not provider or not isinstance(all_bindings, dict):
        return None, {}
    ladder = all_bindings.get(provider)
    return provider, ladder if isinstance(ladder, dict) else {}


def _bound_ids(ladder: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for binding in ladder.values():
        if not isinstance(binding, dict):
            continue
        candidates = [binding.get("id")]
        extra = binding.get("ids")
        if isinstance(extra, list):
            candidates.extend(extra)
        for candidate in candidates:
            if isinstance(candidate, str) and candidate.strip() and candidate.strip() not in ids:
                ids.append(candidate.strip())
    return ids


def harness_options(
    bindings: BindingsFile, harness: str, catalog: Catalog | None
) -> list[dict[str, Any]]:
    """The models the operator may bind for ``harness``: same provider only."""
    harnesses = bindings.data.get("harnesses")
    entry = harnesses.get(harness) if isinstance(harnesses, dict) else None
    if not isinstance(entry, dict):
        return []
    provider, ladder = _ladder(entry)
    if provider is None:
        return []
    bound = _bound_ids(ladder)
    options = [{"id": model, "label": model, "catalog_tier": None, "price": None} for model in bound]
    seen = {_bare_id(model) for model in bound}
    if catalog is not None and catalog.status == "ok":
        reference = bound[0] if bound else ""
        wanted = _catalog_provider(bindings, provider)
        entries = sorted(
            (e for e in catalog.entries
             if e.provider == wanted and e.status == "active" and e.api_id),
            key=lambda e: (e.blended_price is None, e.blended_price or 0.0, e.model),
        )
        for entry_ in entries:
            api_id = entry_.api_id or ""
            if api_id in seen:
                for option in options:
                    if _bare_id(option["id"]) == api_id:
                        option["catalog_tier"] = entry_.tier
                        option["price"] = entry_.blended_price
                continue
            seen.add(api_id)
            options.append({
                "id": _with_prefix_of(reference, api_id) if reference else api_id,
                "label": entry_.model,
                "catalog_tier": entry_.tier,
                "price": entry_.blended_price,
            })
    return options


def bindings_view(bindings: BindingsFile, catalog: Catalog | None) -> dict[str, Any]:
    """Everything the dashboard panel renders, as plain JSON-ready data."""
    view: dict[str, Any] = {
        "path": str(bindings.path),
        "status": bindings.status,
        "reason": bindings.reason,
        "tiers": list(TIERS),
        "catalog": None if catalog is None else {
            "path": str(catalog.path), "status": catalog.status, "verified": catalog.verified,
        },
        "harnesses": [],
    }
    harnesses = bindings.data.get("harnesses") if bindings.status == "ok" else None
    if not isinstance(harnesses, dict):
        return view
    for harness in sorted(harnesses):
        entry = harnesses[harness]
        if not isinstance(entry, dict):
            continue
        provider, ladder = _ladder(entry)
        if provider is None:
            continue
        fallback = entry.get("fallback_providers")
        tiers = {}
        pinned: list[str] = []
        for tier in TIERS:
            binding = ladder.get(tier)
            model = binding.get("id") if isinstance(binding, dict) else None
            tiers[tier] = model.strip() if isinstance(model, str) and model.strip() else None
            if isinstance(binding, dict) and binding.get("pinned") is True:
                pinned.append(tier)
        view["harnesses"].append({
            "harness": harness,
            "provider": provider,
            "fallback_providers": [f for f in fallback if isinstance(f, str)]
            if isinstance(fallback, list) else [],
            "tiers": tiers,
            "pinned": pinned,
            "options": harness_options(bindings, harness, catalog),
        })
    return view


def validate_choice(
    bindings: BindingsFile, catalog: Catalog | None, harness: Any, tier: Any, model: Any
) -> str | None:
    """Why the choice is refused, or None when it may be written."""
    if not isinstance(harness, str) or not isinstance(tier, str) or not isinstance(model, str):
        return "harness, tier and model must be strings"
    if tier not in TIERS:
        return f"unknown tier {tier!r}"
    harnesses = bindings.data.get("harnesses")
    entry = harnesses.get(harness) if isinstance(harnesses, dict) else None
    if not isinstance(entry, dict) or _ladder(entry)[0] is None:
        return f"unknown harness {harness!r}"
    if model not in {option["id"] for option in harness_options(bindings, harness, catalog)}:
        return f"{model!r} is not a model of {harness}'s provider"
    return None


def set_binding(text: str, harness: str, tier: str, model: str, pin: bool = True) -> str:
    """Return ``text`` with ``harness``'s default-provider ``tier`` bound to ``model``.

    Comments and layout are kept (ruamel round trip). Only ``id`` (and, with
    ``pin``, ``pinned: true``) change; other keys of the tier entry stay as
    they are. A model chosen by hand is pinned by default, so
    ``shux models sync`` does not undo the operator's choice.
    """
    import io

    from ruamel.yaml import YAML

    round_trip = YAML()
    round_trip.preserve_quotes = True
    document = round_trip.load(text)
    entry = document["harnesses"][harness]
    ladder = entry["bindings"][entry["default_provider"]]
    if not isinstance(ladder.get(tier), dict):
        ladder[tier] = {}
    ladder[tier]["id"] = model
    if pin:
        ladder[tier]["pinned"] = True
    out = io.StringIO()
    round_trip.dump(document, out)
    return out.getvalue()
