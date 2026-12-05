"""What a model call costs -- or that its price is not known.

Every OpenAI-compatible call was priced at $0.15 / $0.60 per million tokens
(``LLMConfig``'s built-in default, gpt-4o-mini's price): DeepSeek, OpenRouter,
Groq and a model on the owner's own computer alike, and Anthropic's and
Bedrock's tables answered $3 / $15 for any model they did not list by exact
name. Those numbers fed the call ledger, the turn's stats line, the
Dashboard's spend, ``/cost`` and the daily cost limit (providers stage 1,
2026-11-08).

A price is now one of, in order:

1. the owner's own price for the model, kept with the rest of what the
   owner set for it (Settings -> Providers & Connectors -> Models -> Model
   details: :func:`kazma_core.model_details.owner_details`, under
   ``provider:model`` or the bare model name). It had a setting and a card
   of its own (``models.prices``, "Model prices") until 2026-12-05, and the
   two cards disagreed: the owner's DeepSeek price priced calls while Model
   details showed none. Boot and a restore fold that old setting in
   (:func:`kazma_core.model_details.fold_retired_prices`);
2. free, for a server on this computer or its network
   (:func:`kazma_core.runtime.live_llm.url_is_local`);
3. a vendor table the client keeps (Anthropic, Bedrock), matched by the
   longest name the model's id starts with, so a dated id
   (``claude-sonnet-4-20250514``) finds ``claude-sonnet-4``;
4. not known: the call's cost is recorded as unknown, never borrowed from
   another model.

A provider that reports what a call cost wins over all of them
(:func:`reported_cost`: OpenRouter's ``usage.cost``, in dollars, on every
response).
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_PRICE_PER_1M",
    "Price",
    "price_for",
    "price_number",
    "reported_cost",
    "table_price",
]

#: The highest price per million tokens a setting may hold (a typo guard:
#: the dearest model listed anywhere in 2026 is well under it).
MAX_PRICE_PER_1M = 1000.0


@dataclass(frozen=True)
class Price:
    """Dollars per million tokens, and where the price came from."""

    input_per_1m: float
    output_per_1m: float
    source: str  # "owner" | "local" | "provider" | "catalog"
    #: Input served from the provider's cache, or None: not known, and billed
    #: at a tenth of the input price (``llm_provider.cost_from_usage``).
    cached_input_per_1m: float | None = None


def price_number(value: Any) -> float | None:
    """*value* as a price in dollars per million tokens, or None when it is
    not one: a number from 0 to :data:`MAX_PRICE_PER_1M` (a bool is not)."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0 or number > MAX_PRICE_PER_1M:
        return None
    return number


def price_for(
    provider: str, base_url: str, model: str, *, store: Any = None, details: Any = None,
) -> Price | None:
    """The price of *model* served by *provider* at *base_url*, or None when
    it is not known: the owner's, free on this network, then the model's
    known details (*details*: a :class:`kazma_core.model_details.ModelDetails`
    -- the provider's own list, or Kazma's dated catalog on the vendor's own
    API; providers stage 3). The vendor tables are the clients' own (asked
    by the Anthropic and Bedrock clients). Reads the settings store: off
    the event loop.

    The owner's price is read where Model details reads it
    (:func:`kazma_core.model_details.owner_details`): the page shows the
    price a call is charged at."""
    from kazma_core.model_details import owner_details

    own = owner_details(provider, model, store=store)
    if own.get("input_per_1m") is not None and own.get("output_per_1m") is not None:
        cached = own.get("cached_input_per_1m")
        return Price(float(own["input_per_1m"]), float(own["output_per_1m"]), "owner",
                     None if cached is None else float(cached))
    from kazma_core.runtime.live_llm import url_is_local

    if url_is_local(base_url):
        return Price(0.0, 0.0, "local")
    inp = getattr(details, "input_per_1m", None)
    outp = getattr(details, "output_per_1m", None)
    source = (getattr(details, "sources", {}) or {}).get("input_per_1m") or "catalog"
    if inp is not None and outp is not None and source != "owner":
        cached = getattr(details, "cached_input_per_1m", None)
        return Price(float(inp), float(outp), str(source), None if cached is None else float(cached))
    return None


#: What may follow a table's model name in an id of that same model: a date
#: (``-20250514``, Vertex's ``@20250514``), ``-latest``, ``-instruct``, a
#: Bedrock version (``-v1:0``, ``:0``). Never another version number:
#: ``claude-opus-4-5`` is not ``claude-opus-4`` (it costs a third as much).
_SAME_MODEL_SUFFIX = re.compile(r"^(?:$|[-@]\d{8}|-latest|-instruct|-v\d|:\d)")


def table_price(table: dict[str, tuple[float, float]], model: str) -> tuple[float, float] | None:
    """A vendor table's price for *model*, or None when the table does not
    name it.

    The entry whose name the id holds -- at its start, or after a Bedrock
    region and vendor (``us.anthropic.``) or a vendor prefix (``anthropic/``)
    -- followed by nothing but a date or variant (:data:`_SAME_MODEL_SUFFIX`).
    The tables answered $3 / $15 for any model they did not name exactly.
    """
    mid = str(model or "").strip().lower()
    if not mid:
        return None
    best = ""
    for name in table:
        n = name.lower()
        for start in (0, mid.find(f".{n}") + 1 or -1, mid.find(f"/{n}") + 1 or -1):
            if start < 0 or not mid.startswith(n, start):
                continue
            if _SAME_MODEL_SUFFIX.match(mid[start + len(n):]) and len(n) > len(best):
                best = name
    return table[best] if best else None


def reported_cost(usage: Any, base_url: str) -> float | None:
    """What the provider says the call cost, in dollars, when it says so.

    OpenRouter puts it in ``usage.cost`` on every response (its credits are
    dollars). Other providers' ``cost`` fields are not read: their units are
    not documented the same way.
    """
    if not isinstance(usage, dict):
        return None
    host = str(base_url or "").lower()
    if "openrouter.ai" not in host:
        return None
    value = usage.get("cost")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number >= 0 else None
