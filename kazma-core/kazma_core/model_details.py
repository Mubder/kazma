"""What Kazma knows about one model (providers stage 3).

Every model got a 1M-token context window, a 16,384-token output limit and a
guessed price; the context sizes and prices the providers' own model lists
carry were thrown away. A model's details now come from, the first that says:

1. **your override** (Settings -> Providers & Connectors -> Models -> Model details:
   ``models.details``, under ``provider:model``, its gaps filled from the bare
   model name: :func:`owner_details`), your price per million tokens among
   them -- the one :func:`kazma_core.model_prices.price_for` charges a call
   at (2026-12-05: the price had a setting and card of its own,
   ``models.prices``, and the two cards disagreed; :func:`fold_retired_prices`
   moves that setting in, at boot and on a restore);
2. **the provider's own model list** -- OpenRouter's context length, output
   limit, input kinds, tool support and per-token price, Groq's and
   Mistral's context windows, Gemini's token limits -- saved when the list
   is fetched (``registry.model_details.<name>``: found again, never in a
   settings backup);
3. **Kazma's catalog** (:data:`CATALOG`, the shipped price list
   ``model_prices.json``): vision, tool use and the vendor's own list price,
   for model ids on the vendor's own API (an exact id, or a dated id of one),
   each price with the day it was read. The Anthropic and Bedrock clients
   charge from the same list (:data:`kazma_core.model_prices.VENDOR_TABLES`).

The catalog never holds a context window or output limit: a table of sizes
went stale and capped models below what the owner had set, and was removed
on 2026-10-18 (the owner's decision). A size is the provider's own answer,
or yours.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from kazma_core.model_prices import (
    PRICE_FIELDS,
    SHIPPED_PRICES,
    has_stopped,
    price_ended,
    price_number,
    price_on,
    table_name,
)

logger = logging.getLogger(__name__)

__all__ = [
    "CATALOG",
    "CATALOG_AS_OF",
    "OVERRIDES_KEY",
    "PRICE_FIELDS",
    "RETIRED_PRICES_KEY",
    "ModelDetails",
    "apply_row_changes",
    "catalog_preset",
    "details_for",
    "merge_entry",
    "fold_retired_prices",
    "from_listing",
    "owner_details",
    "parse_overrides",
    "reported_key",
    "stopped_models",
]

#: The setting holding the owner's details: ``{"provider:model" or "model":
#: {"context_window", "max_output", "vision", "tools", "input_per_1m",
#: "output_per_1m", "cached_input_per_1m"}}`` -- a price is US dollars per
#: million tokens, input and output together, cached input optional.
OVERRIDES_KEY = "models.details"

#: The owner's prices' own setting until 2026-12-05 (``{"provider:model" or
#: "model": {"input", "output", "cached_input"}}``). Nothing reads it:
#: :func:`fold_retired_prices` moves it into :data:`OVERRIDES_KEY`, and the
#: Settings check refuses a write to it.
RETIRED_PRICES_KEY = "models.prices"

#: The newest day any price of the catalog was read from its maker's page
#: (YYYY-MM-DD); each row has its own (``read_on``).
CATALOG_AS_OF: str = max((row["read_on"] for row in SHIPPED_PRICES), default="")

#: What a price brings with it: the day it was read, its last day, the next.
_PRICE_FACTS = (*PRICE_FIELDS, "read_on", "valid_until", "then")

_FIELDS = ("context_window", "max_output", "vision", "tools", "input_per_1m", "output_per_1m",
           "cached_input_per_1m")


@dataclass
class ModelDetails:
    """One model's details; ``None`` is "not known". ``sources`` names
    where each known field came from: ``owner``, ``provider`` or
    ``catalog``. ``price`` is the price as its source states it, an announced
    next price included; ``input_per_1m`` and its two companions read it for
    today, so an object kept past the change says the new price.
    ``service`` is what Kazma's list says of the end of the model."""

    context_window: int | None = None
    max_output: int | None = None
    vision: bool | None = None
    tools: bool | None = None
    price: dict[str, Any] = field(default_factory=dict)
    service: dict[str, Any] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)

    @property
    def input_per_1m(self) -> float | None:
        return price_on(self.price)["input_per_1m"]

    @property
    def output_per_1m(self) -> float | None:
        return price_on(self.price)["output_per_1m"]

    @property
    def cached_input_per_1m(self) -> float | None:
        return price_on(self.price)["cached_input_per_1m"]

    def as_dict(self) -> dict[str, Any]:
        """Every field as of today; ``price_read_on`` is the day Kazma read a
        catalog price, and ``price_ended`` its last day when that has passed
        and no next price is known ("" otherwise); ``stopped`` is that the
        provider no longer serves the model, and ``stops_on`` the day it
        stopped, or will ("" when not known)."""
        return {f: getattr(self, f) for f in _FIELDS} | {
            "sources": dict(self.sources), "price_read_on": str(self.price.get("read_on") or ""),
            "price_ended": price_ended(self.price), "stopped": has_stopped(self.service),
            "stops_on": str(self.service.get("deprecated_on") or "")}

    def fill(self, values: dict[str, Any], source: str) -> None:
        """Take each field *values* knows that is not known yet. A price is
        one fact: taken whole (input and output, with its cached-input price
        or none) from the first that has one, never a cached price from one
        source beside another's input price."""
        for name in _FIELDS:
            if name not in PRICE_FIELDS and getattr(self, name) is None and values.get(name) is not None:
                setattr(self, name, values[name])
                self.sources[name] = source
        if self.price or values.get("input_per_1m") is None or values.get("output_per_1m") is None:
            return
        self.price = {f: values[f] for f in _PRICE_FACTS if values.get(f) is not None}
        for name in PRICE_FIELDS:
            if name in self.price or (self.price.get("then") or {}).get(name) is not None:
                self.sources[name] = source


def reported_key(provider: str) -> str:
    """The settings row holding what *provider*'s model list said: Kazma's
    own state (``settings_restore``: runtime), found again by a discovery."""
    return f"registry.model_details.{provider}"


# ── The catalog ─────────────────────────────────────────────────────────
#
# The shipped price list (``model_prices.json``: one model per line, with the
# day and the page its price was read from; ``scripts/model_prices.py`` keeps
# it), by the preset whose own API serves the model at that price. Prices: US
# dollars per million tokens, standard (under any long context tier) input /
# output, and cached input where the vendor lists one. A model served
# elsewhere (OpenRouter, a router) takes that provider's price, never this
# one.


def _catalog_of(rows: list[dict[str, Any]]) -> dict[str, dict[str, dict[str, Any]]]:
    """*rows* as ``{preset: {model id in small letters: its known facts}}``."""
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        out.setdefault(row["preset"], {})[row["model"].lower()] = {
            f: v for f, v in row.items() if f not in ("preset", "model") and v is not None}
    return out


#: Each row's facts as the list states them: a price with an announced next
#: one (``then``) is read for a day by ``price_on``.
CATALOG: dict[str, dict[str, dict[str, Any]]] = _catalog_of(SHIPPED_PRICES)


def catalog_preset(row: Mapping[str, Any] | None) -> str:
    """The preset whose catalog rows a provider *row* is priced by: its own
    (the row's name when it records none), but Google's Agent Platform
    (``vertex_key``) for a Google row signed in with Application Default
    Credentials. That row calls Agent Platform, whose prices are not AI
    Studio's, the ``google`` rows: Gemini 3.8 Flash is $1.50 there and $0.75
    here until the end of 2026."""
    from kazma_core.providers import calls_vertex_with_adc

    row = row or {}
    if calls_vertex_with_adc(row):
        return "vertex_key"
    return str(row.get("preset") or row.get("name") or "").strip().lower()


def _catalog(preset: str, model: str) -> dict[str, Any]:
    """What Kazma's price list says of *model* on *preset*'s API: the row of
    the exact id, else of the model a dated id or variant is of
    (``claude-sonnet-4-5-20250929``), else nothing. The Anthropic and Bedrock
    clients charge from the same rows: a dated id the client priced showed
    "Not known" here while they kept tables of their own (2026-12-06)."""
    table = CATALOG.get(str(preset or "").strip().lower()) or {}
    name = str(model or "").strip().lower()
    return dict(table.get(name) or table.get(table_name(table, name) or "") or {})


def stopped_models(row: Mapping[str, Any], models: list[str]) -> list[str]:
    """Those of *models*, chosen for a provider *row*, that the provider no
    longer serves, as far as Kazma's list says. No I/O."""
    preset = catalog_preset(row)
    return [m for m in models if has_stopped(_catalog(preset, m))]


# ── What a provider's model list says ───────────────────────────────────


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _price_per_token(value: Any) -> float | None:
    """A price per token (OpenRouter's, as a string) in dollars per million;
    a negative price ("varies") is not a price."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return round(number * 1_000_000, 6)


def from_listing(item: Any) -> dict[str, Any]:
    """The details one entry of a ``/models`` answer carries, by field --
    only those it states. OpenRouter: ``context_length``,
    ``top_provider.max_completion_tokens``, ``architecture.input_modalities``,
    ``supported_parameters``, ``pricing`` (per token). Groq:
    ``context_window``, ``max_completion_tokens``. Mistral:
    ``max_context_length``, ``capabilities``. vLLM: ``max_model_len``.
    Gemini: ``inputTokenLimit``, ``outputTokenLimit``."""
    if not isinstance(item, dict):
        return {}
    out: dict[str, Any] = {}
    for key in ("context_length", "context_window", "max_context_length", "max_model_len", "inputTokenLimit"):
        size = _int(item.get(key))
        if size:
            out["context_window"] = size
            break
    top = item.get("top_provider") if isinstance(item.get("top_provider"), dict) else {}
    for value in (top.get("max_completion_tokens"), item.get("max_completion_tokens"), item.get("outputTokenLimit")):
        size = _int(value)
        if size:
            out["max_output"] = size
            break
    arch = item.get("architecture") if isinstance(item.get("architecture"), dict) else {}
    modalities = arch.get("input_modalities")
    if isinstance(modalities, list):
        out["vision"] = "image" in [str(m).lower() for m in modalities]
    caps = item.get("capabilities") if isinstance(item.get("capabilities"), dict) else {}
    if isinstance(caps.get("vision"), bool):
        out["vision"] = caps["vision"]
    if isinstance(caps.get("function_calling"), bool):
        out["tools"] = caps["function_calling"]
    params = item.get("supported_parameters")
    if isinstance(params, list):
        out["tools"] = "tools" in [str(p).lower() for p in params]
    pricing = item.get("pricing") if isinstance(item.get("pricing"), dict) else {}
    inp, outp = _price_per_token(pricing.get("prompt")), _price_per_token(pricing.get("completion"))
    if inp is not None and outp is not None:
        out["input_per_1m"], out["output_per_1m"] = inp, outp
        cached = _price_per_token(pricing.get("input_cache_read"))
        if cached is not None:
            out["cached_input_per_1m"] = cached
    return out


# ── The owner's overrides ───────────────────────────────────────────────


def _owner_price(entry: dict[str, Any], names: tuple[str, str, str]) -> dict[str, float] | None:
    """The price in one stored entry, under the field *names* (input,
    output, cached input): {} when it holds none, None when what it holds
    is not a price (one amount of two, or one out of range)."""
    typed = [entry.get(n) for n in names]
    if all(v in (None, "") for v in typed):
        return {}
    inp, outp, cached = (price_number(v) for v in typed)
    if inp is None or outp is None or (cached is None and typed[2] not in (None, "")):
        return None
    price = {PRICE_FIELDS[0]: inp, PRICE_FIELDS[1]: outp}
    if cached is not None:
        price[PRICE_FIELDS[2]] = cached
    return price


def parse_overrides(raw: Any) -> dict[str, dict[str, Any]]:
    """The owner's details from the setting's stored value: each entry's
    known fields, typed; anything else is left out (the route refuses it).
    A price is kept only whole: input and output, each from 0 to
    :data:`kazma_core.model_prices.MAX_PRICE_PER_1M`, and a cached-input
    price when one is given."""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(raw, dict):
        return out
    for name, entry in raw.items():
        key = str(name or "").strip().lower()
        if not key or not isinstance(entry, dict):
            continue
        values: dict[str, Any] = {}
        for f in ("context_window", "max_output"):
            size = _int(entry.get(f))
            if size and 1024 <= size <= 100_000_000:
                values[f] = size
        for f in ("vision", "tools"):
            if isinstance(entry.get(f), bool):
                values[f] = entry[f]
        values.update(_owner_price(entry, PRICE_FIELDS) or {})
        if values:
            out[key] = values
    return out


def owner_details(provider: str, model: str, *, store: Any = None,
                  overrides: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """What the owner set for *model* served by *provider*: the entry under
    ``provider:model``, its gaps filled from the bare model name's. A price
    is taken whole from the first that has one. The one reading of the
    owner's values: Model details shows it, :func:`details_for` fills from
    it and :func:`kazma_core.model_prices.price_for` charges by it. Reads
    the settings store (unless *overrides* is given): off the event loop."""
    name = str(model or "").strip().lower()
    prov = str(provider or "").strip().lower()
    if not name:
        return {}
    if overrides is None:
        overrides = parse_overrides(_store_get(store, OVERRIDES_KEY))
    out: dict[str, Any] = {}
    for key in (f"{prov}:{name}" if prov else "", name):
        entry = overrides.get(key) if key else None
        if entry:
            out = merge_entry(out, entry)
    return out


def merge_entry(kept: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
    """*kept* with the gaps filled from *other*: each field *kept* lacks, and
    *other*'s price only when *kept* has none -- a price is one fact, never
    one entry's input beside another's cached price."""
    out = dict(kept)
    for f, value in other.items():
        if f not in PRICE_FIELDS:
            out.setdefault(f, value)
    if PRICE_FIELDS[0] not in out and PRICE_FIELDS[0] in other:
        out.update({f: other[f] for f in PRICE_FIELDS if f in other})
    return out


def apply_row_changes(stored: Any, changes: list[dict[str, Any]],
                      rows: list[tuple[str, str]]) -> dict[str, Any]:
    """*stored* (``models.details``) with the Model details rows' *changes*
    applied: each ``{"provider", "model", "values": {field: value, or None
    to clear}}`` names only the fields the owner changed in that row. Pure:
    the Settings route runs it inside ``atomic_update``, so a field nobody
    changed is read as stored now (another tab, a restore since the page
    loaded), never written back from the page.

    What a row shows is what its save changes (2026-12-05 review): a row
    shows its ``provider:model`` entry with the gaps filled from the bare
    model name's (:func:`owner_details`), so a save writes the row's whole
    result under ``provider:model`` and takes the fields the row inherited
    off the bare entry -- after copying them into each other row of *rows*
    (``(provider, model)``, every model a person can choose) that inherits
    them too, so no other row changes. A price is one unit: changing any of
    its fields replaces the whole price."""
    out = {str(k).strip().lower(): dict(v) for k, v in parse_overrides(stored).items()}
    for change in changes:
        prov = str(change.get("provider") or "").strip().lower()
        name = str(change.get("model") or "").strip().lower()
        values = change.get("values") if isinstance(change.get("values"), dict) else {}
        if not prov or not name:
            continue
        ref = f"{prov}:{name}"
        own = dict(out.get(ref) or {})
        shared = dict(out.get(name) or {}) if name != ref else {}
        current = merge_entry(own, shared)
        result = {f: v for f, v in current.items() if f not in PRICE_FIELDS or not
                  any(p in values for p in PRICE_FIELDS)}
        for f, value in values.items():
            if value is None or value == "":
                result.pop(f, None)
            else:
                result[f] = value
        inherited = {f for f in current if f not in own}
        if inherited and shared:
            for other_prov, other_model in rows:
                op = str(other_prov or "").strip().lower()
                if op == prov or str(other_model or "").strip().lower() != name:
                    continue
                other_ref = f"{op}:{name}"
                taken = merge_entry(dict(out.get(other_ref) or {}),
                                    {f: v for f, v in shared.items() if f in inherited})
                if taken:
                    out[other_ref] = taken
            left = {f: v for f, v in shared.items() if f not in inherited}
            if left:
                out[name] = left
            else:
                out.pop(name, None)
        if result:
            out[ref] = result
        else:
            out.pop(ref, None)
    return out


def fold_retired_prices(details: Any, prices: Any) -> tuple[dict[str, Any], list[str], list[str]]:
    """*prices* (the retired :data:`RETIRED_PRICES_KEY`'s stored value) put
    into *details* (:data:`OVERRIDES_KEY`'s): ``(details with the prices,
    names moved, names not moved)``. An entry whose name already holds a
    price in *details* keeps that one (it was set in Model details, after);
    one the same counts as moved. An entry that is not a price is not moved
    (the old route refused it; nothing priced a call by it). Pure: the
    caller writes, and says what was not moved."""
    out = {str(k): dict(v) if isinstance(v, dict) else v
           for k, v in details.items()} if isinstance(details, dict) else {}
    moved: list[str] = []
    unmoved: list[str] = []
    if not isinstance(prices, dict):
        return out, moved, unmoved
    for name, entry in prices.items():
        key = str(name or "").strip().lower()
        price = _owner_price(entry, ("input", "output", "cached_input")) if isinstance(entry, dict) else None
        if not key or not price:
            unmoved.append(str(name)[:80])
            continue
        held = out.get(key) if isinstance(out.get(key), dict) else {}
        have = _owner_price(held, PRICE_FIELDS)
        if have and have != price:
            unmoved.append(key[:80])
            continue
        out[key] = {**{f: v for f, v in held.items() if f not in PRICE_FIELDS}, **price}
        moved.append(key)
    return out, moved, unmoved


def _store_get(store: Any, key: str) -> Any:
    from kazma_core.db.pg_helpers import store_errors

    try:
        if store is None:
            from kazma_core.config_store import get_config_store

            store = get_config_store()
        return store.get(key)
    except store_errors():  # an unreadable store knows nothing
        logger.debug("[model-details] %s unreadable", key, exc_info=True)
        return None


def details_for(provider: str, model: str, *, preset: str = "", store: Any = None) -> ModelDetails:
    """What is known about *model* served by *provider* (a row name; the
    *preset* its prices are listed under: :func:`catalog_preset` of the
    row). Reads the settings store: off the event loop."""
    name = str(model or "").strip()
    prov = str(provider or "").strip()
    out = ModelDetails()
    if not name:
        return out
    out.fill(owner_details(prov, name, store=store), "owner")
    if prov:
        reported = _store_get(store, reported_key(prov))
        if isinstance(reported, dict) and isinstance(reported.get(name), dict):
            out.fill(reported[name], "provider")
    listed = _catalog(preset or prov, name)
    out.fill(listed, "catalog")
    out.service = {f: listed[f] for f in ("retired", "deprecated_on") if f in listed}
    return out
