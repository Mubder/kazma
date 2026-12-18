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
3. the provider's own model list, when it states prices (OpenRouter);
4. Kazma's own price list, :data:`PRICE_FILE` (``model_prices.json``, beside
   this module), for models on the API it was read for: one model per line
   with the day its price was read and the page it was read from. A dated id
   (``claude-sonnet-4-20250514``) finds ``claude-sonnet-4``
   (:func:`table_name`). Model details and the Anthropic and Bedrock clients
   read the same list, so the page shows the price a call is charged at. A
   line may hold the price its maker announced for a later day (``then``):
   from that day, in UTC, it is the price (:func:`price_on`), also for what
   was kept in memory since before it;
5. not known: the call's cost is recorded as unknown, never borrowed from
   another model.

A provider that reports what a call cost wins over all of them
(:func:`reported_cost`: OpenRouter's ``usage.cost``, in dollars, on every
response).

The list is read once, when this module is imported: the model registry
imports it while the server starts, so no request waits for it. A file that
cannot be read, or breaks any rule of :func:`parse_price_list`, is refused
whole: every list price is then not known, said in the log. One row alone is
never dropped, because a dated id could then find a shorter name's price.
``scripts/model_prices.py`` updates the file
(docs/docs/ops/model-prices.md).
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_PRICE_PER_1M",
    "PRICE_FIELDS",
    "PRICE_FILE",
    "SHIPPED_PRICES",
    "VENDOR_TABLES",
    "Price",
    "has_stopped",
    "parse_price_list",
    "price_for",
    "price_number",
    "price_on",
    "reported_cost",
    "row_problem",
    "table_name",
    "table_price",
]

#: The highest price per million tokens a setting may hold (a typo guard:
#: the dearest model listed anywhere in 2026 is well under it).
MAX_PRICE_PER_1M = 1000.0

#: A price's fields: US dollars per million tokens. Taken whole, never one
#: from one place and another from the next.
PRICE_FIELDS = ("input_per_1m", "output_per_1m", "cached_input_per_1m")

#: Kazma's own price list, shipped in the package.
PRICE_FILE = Path(__file__).with_name("model_prices.json")


def price_number(value: Any) -> float | None:
    """*value* as a price in dollars per million tokens, or None when it is
    not one: a number from 0 to :data:`MAX_PRICE_PER_1M` (a bool is not)."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or number < 0 or number > MAX_PRICE_PER_1M:
        return None
    return number


# ── The price list ──────────────────────────────────────────────────────

_SCHEMA_VERSION = 1

#: Every row has these, in this order; a fact nobody knows is null.
ROW_FIELDS = ("preset", "model", *PRICE_FIELDS, "vision", "tools", "read_on", "source")
#: And these where they apply: the last day of a price whose next one is not
#: known, the next price and its first day (never both), that the maker no
#: longer serves the model, the day the maker said it would stop, and what a
#: reader must know of the price.
ROW_EXTRAS = ("valid_until", "then", "retired", "deprecated_on", "note")
_THEN_FIELDS = ("from", *PRICE_FIELDS)


def _is_day(value: Any) -> bool:
    """A day written YYYY-MM-DD."""
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _price_problem(facts: dict[str, Any]) -> str:
    """What is wrong with the price in *facts*, or ""."""
    for name in PRICE_FIELDS:
        value = facts[name]
        if value is not None and (isinstance(value, str) or price_number(value) is None):
            return f"{name} is {value!r}, not a price from 0 to {MAX_PRICE_PER_1M:g}"
    inp, outp, cached = (facts[name] for name in PRICE_FIELDS)
    if (inp is None) != (outp is None):
        return "half a price: input and output are known together or not at all"
    if cached is not None and (inp is None or cached > inp):
        return f"cached input {cached!r} above input {inp!r}"
    return ""


def _end_problem(row: dict[str, Any]) -> str:
    """What is wrong with the end of a row's price (``valid_until``) or with
    its next one (``then``), or ""."""
    if "valid_until" not in row and "then" not in row:
        return ""
    if row["input_per_1m"] is None:
        return "an end or a next price for a price that is not known"
    if "valid_until" in row:
        if "then" in row:
            return "valid_until and then: the price ends the day before its next one starts"
        if not _is_day(row["valid_until"]) or row["valid_until"] < row["read_on"]:
            return f"valid_until is {row['valid_until']!r}, not a day (YYYY-MM-DD) from the day it was read on"
        return ""
    then = row["then"]
    if not isinstance(then, dict) or sorted(then) != sorted(_THEN_FIELDS):
        return f"then is not an object of {list(_THEN_FIELDS)}"
    if not _is_day(then["from"]) or then["from"] <= row["read_on"]:
        return f"then starts on {then['from']!r}, not a day (YYYY-MM-DD) after the one it was read on"
    if then["input_per_1m"] is None:
        return "then holds no price"
    problem = _price_problem(then)
    return f"then: {problem}" if problem else ""


def row_problem(row: Any) -> str:
    """What is wrong with one row of the price list, or ""."""
    if not isinstance(row, dict):
        return "a row that is not an object"
    missing = [f for f in ROW_FIELDS if f not in row]
    unknown = sorted(str(f) for f in row if f not in ROW_FIELDS and f not in ROW_EXTRAS)
    if missing or unknown:
        return f"missing {missing}, not known {unknown}"
    for name in ("preset", "model"):
        if not isinstance(row[name], str) or not row[name] or row[name] != row[name].strip():
            return f"{name} is {row[name]!r}"
    if row["preset"] != row["preset"].lower():
        return "the preset is written in small letters"
    for name in ("vision", "tools"):
        if row[name] is not None and not isinstance(row[name], bool):
            return f"{name} is {row[name]!r}, not true, false or null"
    if not _is_day(row["read_on"]):
        return f"read_on is {row['read_on']!r}, not a day (YYYY-MM-DD)"
    if not isinstance(row["source"], str) or not row["source"].startswith("https://"):
        return f"source is {row['source']!r}, not an https page"
    if row.get("retired", True) is not True:
        return "retired is true or left out"
    if not _is_day(row.get("deprecated_on", row["read_on"])):
        return f"deprecated_on is {row['deprecated_on']!r}, not a day (YYYY-MM-DD)"
    if not isinstance(row.get("note", "-"), str) or not row.get("note", "-").strip():
        return "note is text or left out"
    return _price_problem(row) or _end_problem(row)


def _no_key_twice(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """JSON keeps the last of two equal keys: a price typed twice in one row
    would be whichever came second."""
    out = dict(pairs)
    if len(out) != len(pairs):
        names = [name for name, _value in pairs]
        raise ValueError(f"{next(n for n in names if names.count(n) > 1)!r} is written twice in one object")
    return out


def parse_price_list(text: str) -> list[dict[str, Any]]:
    """The rows of a price list, or ``ValueError`` saying why it is refused:
    text that is not JSON, another shape, any row with a problem
    (:func:`row_problem`), one model listed twice for a preset, or no row at
    all."""
    try:
        data = json.loads(text, object_pairs_hook=_no_key_twice)
    except json.JSONDecodeError as exc:
        raise ValueError(f"not JSON (line {exc.lineno}: {exc.msg})") from None
    except RecursionError:
        raise ValueError("not a price list (nested too deeply)") from None
    if not isinstance(data, dict) or data.get("schema_version") != _SCHEMA_VERSION:
        raise ValueError(f"not a price list of version {_SCHEMA_VERSION}")
    rows = data.get("models")
    if not isinstance(rows, list) or not rows:
        raise ValueError("no models in it")
    seen: set[tuple[str, str]] = set()
    for number, row in enumerate(rows, start=1):
        problem = row_problem(row)
        name = f"{row.get('preset')}:{row.get('model')}" if isinstance(row, dict) else f"row {number}"
        if problem:
            raise ValueError(f"{name}: {problem}")
        key = (row["preset"], row["model"].lower())
        if key in seen:
            raise ValueError(f"{name}: listed twice")
        seen.add(key)
    return rows


def _read_price_list(path: Path) -> list[dict[str, Any]]:
    """The rows of the price list at *path*; none when it is refused, said in
    the log: every list price is then not known, never a wrong one."""
    try:
        return parse_price_list(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.error(
            "[model-prices] Kazma's price list %s was not read (%s). No model has a list price until the file is "
            "repaired (kazma update --reinstall): a call is priced by your own price or the provider's, or its "
            "cost is recorded as not known.", path.name, exc)
        return []


def _today() -> str:
    """Today by this install's clock, in UTC (YYYY-MM-DD)."""
    return datetime.now(UTC).date().isoformat()


def price_on(facts: Mapping[str, Any], day: str = "") -> dict[str, Any]:
    """The price in *facts* (a row, a model's details) on *day*, today when
    none is given: each of :data:`PRICE_FIELDS`, or None. The next price a
    maker announced (``then``) is the price from its first day. A price that
    ended with no next one known stays: it is the last one known
    (:func:`price_ended` says so)."""
    then = facts.get("then")
    if then and (day or _today()) >= then["from"]:
        facts = then
    return {name: facts.get(name) for name in PRICE_FIELDS}


def price_ended(facts: Mapping[str, Any]) -> str:
    """The last day of the price in *facts* when that day has passed and no
    next price is known, else ""."""
    last = str(facts.get("valid_until") or "")
    return last if last and _today() > last else ""


def has_stopped(facts: Mapping[str, Any], day: str = "") -> bool:
    """Whether the maker of the model in *facts* (a row) has stopped serving
    it on *day*, today when none is given: the list says so (``retired``), or
    the day it gave (``deprecated_on``) has come."""
    last = str(facts.get("deprecated_on") or "")
    return bool(facts.get("retired")) or bool(last and (day or _today()) >= last)


class _VendorTable(Mapping[str, tuple[float, float]]):
    """One preset's priced rows as ``{model: (input, output)}``, each at
    today's price: a client holds its table for as long as it runs."""

    def __init__(self, rows: list[dict[str, Any]], preset: str) -> None:
        self._rows = {row["model"].lower(): row for row in rows
                      if row["preset"] == preset and row["input_per_1m"] is not None}

    def __getitem__(self, model: str) -> tuple[float, float]:
        today = price_on(self._rows[model])
        return float(today["input_per_1m"]), float(today["output_per_1m"])

    def __iter__(self) -> Iterator[str]:
        return iter(self._rows)

    def __len__(self) -> int:
        return len(self._rows)


#: The shipped list's rows, read once.
SHIPPED_PRICES: list[dict[str, Any]] = _read_price_list(PRICE_FILE)

#: What the Anthropic and Bedrock clients charge a model at when no price is
#: configured, by wire format (``api_style``, the preset's own name for these
#: two): input / output of their presets' rows. The clients'
#: ``_MODEL_COSTS`` are these, so Model details and the charge read one list
#: (a dated Anthropic id the client priced showed "Not known" on the page,
#: 2026-12-06).
VENDOR_TABLES: dict[str, Mapping[str, tuple[float, float]]] = {
    style: _VendorTable(SHIPPED_PRICES, style) for style in ("anthropic", "bedrock")
}


# ── The price of a call ─────────────────────────────────────────────────


@dataclass(frozen=True)
class Price:
    """Dollars per million tokens, and where the price came from."""

    input_per_1m: float
    output_per_1m: float
    source: str  # "owner" | "local" | "provider" | "catalog"
    #: Input served from the provider's cache, or None: not known, and billed
    #: at a tenth of the input price (``llm_provider.cost_from_usage``).
    cached_input_per_1m: float | None = None
    #: The next price its maker announced (a row's ``then``), or None: a
    #: client built today charges it from its first day.
    then: dict[str, Any] | None = None


def price_for(
    provider: str, base_url: str, model: str, *, store: Any = None, details: Any = None,
) -> Price | None:
    """The price of *model* served by *provider* at *base_url*, or None when
    it is not known: the owner's, free on this network, then the model's
    known details (*details*: a :class:`kazma_core.model_details.ModelDetails`
    -- the provider's own list, or Kazma's price list on the vendor's own
    API; providers stage 3). Reads the settings store: off the event loop.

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
    source = str((getattr(details, "sources", {}) or {}).get("input_per_1m") or "catalog")
    stated = getattr(details, "price", None) or {}
    today = price_on(stated)
    if today["input_per_1m"] is None or today["output_per_1m"] is None or source == "owner":
        return None
    cached = today["cached_input_per_1m"]
    return Price(float(today["input_per_1m"]), float(today["output_per_1m"]), source,
                 None if cached is None else float(cached), stated.get("then"))


#: All that may follow a table's model name in an id of that same model: a
#: date (``-20250514``, Vertex's ``@20250514``), ``-latest``, ``-instruct``, a
#: Bedrock version (``-v1:0``, ``:0``, ``:200k``). Never another version
#: number (``claude-opus-4-5`` is not ``claude-opus-4``: it costs a third as
#: much) or another variant (a host's ``-instruct-turbo`` has its own price).
_SAME_MODEL_SUFFIX = re.compile(r"(?:[-@]\d{8}|-latest|-instruct|-v\d+|:\d+[a-z]?)*")


def table_name(names: Any, model: str) -> str | None:
    """The name in *names* (a table's keys) that *model* is an id of, or
    None.

    The name the id holds -- at its start, or after a Bedrock region and
    vendor (``us.anthropic.``) or a vendor prefix (``anthropic/``) --
    followed by nothing but a date or variant (:data:`_SAME_MODEL_SUFFIX`);
    the longest such name wins.
    """
    mid = str(model or "").strip().lower()
    if not mid:
        return None
    best = ""
    for name in names:
        n = str(name).lower()
        for start in (0, mid.find(f".{n}") + 1 or -1, mid.find(f"/{n}") + 1 or -1):
            if start < 0 or not mid.startswith(n, start):
                continue
            if _SAME_MODEL_SUFFIX.fullmatch(mid[start + len(n):]) and len(n) > len(best):
                best = name
    return best or None


def table_price(table: Mapping[str, tuple[float, float]], model: str) -> tuple[float, float] | None:
    """A vendor table's price for *model*, or None when the table does not
    name it (:func:`table_name`). The tables answered $3 / $15 for any model
    they did not name exactly.
    """
    name = table_name(table, model)
    return table[name] if name else None


def reported_cost(usage: Any, base_url: str) -> float | None:
    """What the provider says the call cost, in dollars, when it says so.

    OpenRouter puts it in ``usage.cost`` on every response (its credits are
    dollars). Other providers' ``cost`` fields are not read: their units are
    not documented the same way.
    """
    if not isinstance(usage, dict):
        return None
    from kazma_core.url_utils import is_openrouter_url

    if not is_openrouter_url(base_url):
        return None
    value = usage.get("cost")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number >= 0 else None
