#!/usr/bin/env python
"""Keep Kazma's price list current (kazma-core/kazma_core/model_prices.json).

    python scripts/model_prices.py import READING.json [READING.json ...]
    python scripts/model_prices.py check
    python scripts/model_prices.py diff OLD.json NEW.json

``import`` merges prices a person read from the makers' and hosts' own pages.
Nothing is written while one row is refused: every reason is printed, and the
reading is corrected. It never removes a model: one a full reading does not
name is listed for a person to decide.

``check`` asks OpenRouter's public list where a maker's price differs from
ours. That is a hint to read the maker's page again, never a source. It also
lists the presets' default models that stop being served within 90 days.

``diff`` says in plain words what changed between two lists, for the pull
request.

A reading is ``{"read_on": "YYYY-MM-DD", "models": [...], "not_read": [...]}``.
Each model: ``preset``, ``model``, ``also`` (other ids served at that price),
``input_per_1m``, ``output_per_1m``, ``cached_input_per_1m``, ``currency``,
``vision``, ``tools``, ``status``, ``deprecated_on``, ``source`` (the page;
more than one separated by `` ; ``, the price's first), ``notes``,
``openrouter``, ``agrees``; and where the page announces a change,
``valid_until`` (the price's last day) and ``then`` (``from``,
``input_per_1m``, ``output_per_1m``, ``cached_input_per_1m``). How to make one:
docs/docs/ops/model-prices.md.

Standard library only: the two modules it reads from the package (the price
list's rules, the provider presets) need nothing else either.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlsplit

CORE = Path(__file__).resolve().parents[1] / "kazma-core" / "kazma_core"

Row = dict[str, Any]
Key = tuple[str, str]


def _package_module(name: str) -> ModuleType:
    """A module of the package by its file, without importing the package
    (which needs Kazma's own environment)."""
    spec = importlib.util.spec_from_file_location(f"_kazma_{name}", CORE / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


prices = _package_module("model_prices")
presets = _package_module("providers").PROVIDER_PRESETS

#: The sites each preset's prices are read from: its maker's or provider's
#: own. A preset that runs on the owner's computer has no price.
SITES: dict[str, tuple[str, ...]] = {
    "openai": ("openai.com",),
    "anthropic": ("anthropic.com", "claude.com"),
    "google": ("ai.google.dev", "aistudio.google.com", "cloud.google.com"),
    "vertex_key": ("ai.google.dev", "aistudio.google.com", "cloud.google.com"),
    "deepseek": ("deepseek.com",),
    "xai": ("x.ai", "grok.com"),
    "mistral": ("mistral.ai",),
    "cohere": ("cohere.com", "cohere.ai"),
    "zai": ("z.ai", "bigmodel.cn"),
    "moonshot": ("moonshot.ai", "moonshot.cn", "kimi.ai", "kimi.com"),
    "minimax": ("minimax.io", "minimaxi.com"),
    "dashscope": ("alibabacloud.com", "aliyun.com"),
    "perplexity": ("perplexity.ai",),
    "ai21": ("ai21.com",),
    "openrouter": ("openrouter.ai",),
    "groq": ("groq.com",),
    "cerebras": ("cerebras.ai",),
    "together": ("together.ai", "together.xyz"),
    "fireworks": ("fireworks.ai",),
    "deepinfra": ("deepinfra.com",),
    "huggingface": ("huggingface.co",),
    "nvidia": ("nvidia.com",),
    "sambanova": ("sambanova.ai",),
    "siliconflow": ("siliconflow.com", "siliconflow.cn"),
    "novita": ("novita.ai",),
    "hyperbolic": ("hyperbolic.xyz", "hyperbolic.ai"),
    "cloudflare": ("cloudflare.com",),
    "azure": ("azure.com", "microsoft.com"),
    "bedrock": ("aws.amazon.com",),
}

#: The presets whose maker OpenRouter lists under a name of its own.
OPENROUTER_MAKERS = {
    "openai": "openai", "anthropic": "anthropic", "google": "google", "deepseek": "deepseek", "xai": "x-ai",
    "mistral": "mistralai", "cohere": "cohere", "zai": "z-ai", "moonshot": "moonshotai", "minimax": "minimax",
    "dashscope": "qwen", "perplexity": "perplexity", "ai21": "ai21",
}
OPENROUTER_LIST = "https://openrouter.ai/api/v1/models"
USER_AGENT = "model_prices.py"
MAX_LIST_BYTES = 32 * 1024 * 1024

#: How long before its last day a preset's default model is said to stop.
DEFAULT_ENDS_WITHIN_DAYS = 90

#: A price this many times another is a typing error until someone says not.
BIG_CHANGE = 5.0
#: Output this many times input is the cached price in the input field
#: (tests/test_catalog_prices_are_sane.py).
MAX_OUTPUT_RATIO = 20.0
#: What a reading may say of a model. Only the last means nobody serves it.
SERVED = frozenset({"", "current", "preview", "legacy", "deprecated"})
RETIRED = "retired"

READING_FIELDS = frozenset({
    "preset", "model", "also", *prices.PRICE_FIELDS, "currency", "vision", "tools", "status", "deprecated_on",
    "source", "notes", "openrouter", "agrees", "valid_until", "then",
})
MAX_NOTE = 240

ABOUT = (
    "Kazma's list prices: US dollars per million tokens, standard tier, one model per line, sorted. read_on is the "
    "day the price was read from source, the maker's or provider's own page; null is not known. then is the price "
    "its maker announced, from its first day. A model outside chat (images, speech, transcription, embeddings) says in "
    "its note what its tokens are, or its price per image, minute or character. Kept with scripts/model_prices.py: "
    "docs/docs/ops/model-prices.md."
)


# ── The file ────────────────────────────────────────────────────────────


def read_text(path: Path) -> str:
    """A file's text. Windows PowerShell's ``>`` writes UTF-16, and editors
    there may start a UTF-8 file with a mark."""
    raw = path.read_bytes()
    return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")


def sort_key(row: Row) -> tuple[str, str, str]:
    return row["preset"], row["model"].lower(), row["model"]


def key_of(row: Row) -> Key:
    return row["preset"], row["model"].lower()


def render(rows: Iterable[Row]) -> str:
    """*rows* as the file holds them: sorted, one model per line, the fields
    in their one order."""
    order = (*prices.ROW_FIELDS, *prices.ROW_EXTRAS)
    lines = [json.dumps({f: row[f] for f in order if f in row}, ensure_ascii=False)
             for row in sorted(rows, key=sort_key)]
    return ('{\n"schema_version": 1,\n"about": ' + json.dumps(ABOUT) + ',\n"models": [\n'
            + ",\n".join(lines) + "\n]\n}\n")


def write_list(path: Path, rows: Iterable[Row]) -> None:
    """Replace the list at *path*, once what is written reads back as a list."""
    text = render(rows)
    prices.parse_price_list(text)
    fresh = path.with_name(path.name + ".new")
    fresh.write_bytes(text.encode("utf-8"))
    os.replace(fresh, path)


# ── Saying a price ──────────────────────────────────────────────────────


def money(value: float | None) -> str:
    if value is None:
        return "not known"
    return "$" + (f"{value:.6f}".rstrip("0").rstrip(".") or "0")


def say_price(facts: dict[str, Any]) -> str:
    """"input $1.25, output $10, cached input $0.125", or "price not known"."""
    if facts.get("input_per_1m") is None:
        return "price not known"
    said = f"input {money(facts['input_per_1m'])}, output {money(facts['output_per_1m'])}"
    cached = facts.get("cached_input_per_1m")
    return said if cached is None else f"{said}, cached input {money(cached)}"


def say_next(row: Row) -> str:
    """What a row says of its price's end, as a clause, or ""."""
    if row.get("then"):
        return f"; from {row['then']['from']}: {say_price(row['then'])}"
    return f"; until {row['valid_until']}, the next price is not known" if row.get("valid_until") else ""


def _step(name: str, old: float | None, new: float | None) -> str:
    said = f"{name} from {money(old)} to {money(new)}"
    if old and new is not None:
        percent = abs(new - old) / old * 100
        said += f" ({percent:.0f}% {'more' if new > old else 'less'})"
    return said


_PRICE_WORDS = {"input_per_1m": "input", "output_per_1m": "output", "cached_input_per_1m": "cached input"}


def price_steps(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Each amount that differs, in words."""
    return [_step(_PRICE_WORDS[f], old.get(f), new.get(f)) for f in prices.PRICE_FIELDS if old.get(f) != new.get(f)]


_FACT_WORDS = {
    ("vision", True): "sees images", ("vision", False): "does not see images", ("vision", None): "images: not known",
    ("tools", True): "uses tools", ("tools", False): "does not use tools", ("tools", None): "tools: not known",
}


def describe_changes(before: list[Row], after: list[Row]) -> list[str]:
    """What changed from one list to the next, as lines for a pull request."""
    old, new = {key_of(r): r for r in before}, {key_of(r): r for r in after}
    groups: dict[str, list[str]] = {name: [] for name in (
        "New", "Price changed", "Announced change", "Last day", "Retired", "Served again", "No longer listed",
        "Other facts")}
    same = 0
    for key in sorted(old.keys() | new.keys()):
        was, now = old.get(key), new.get(key)
        row = now or was
        assert row is not None
        name = f"{row['preset']}:{row['model']}"
        if was is None:
            groups["New"].append(f"{name}: {say_price(row)}{say_next(row)}")
            continue
        if now is None:
            groups["No longer listed"].append(f"{name} (it was {say_price(was)})")
            continue
        steps = price_steps(was, now)
        if steps:
            groups["Price changed"].append(f"{name}: {', '.join(steps)}")
        if say_next(was) != say_next(now):
            said = say_next(now).lstrip("; ") or f"no longer announced (it was {say_next(was).lstrip('; ')})"
            groups["Announced change"].append(f"{name}: {said}")
        if was.get("deprecated_on") != now.get("deprecated_on") and not now.get("retired"):
            groups["Last day"].append(f"{name}: {now.get('deprecated_on') or 'no longer given'}")
        if bool(was.get("retired")) != bool(now.get("retired")):
            groups["Retired" if now.get("retired") else "Served again"].append(name)
        facts = [_FACT_WORDS[f, now[f]] for f in ("vision", "tools") if was[f] != now[f]]
        if facts:
            groups["Other facts"].append(f"{name}: {', '.join(facts)}")
        same += not steps and was["read_on"] != now["read_on"]
    lines = []
    for title, said in groups.items():
        if said:
            lines += [f"{title} ({len(said)}):", *(f"- {line}" for line in said), ""]
    if same:
        lines += [f"Read again, the same price: {same}.", ""]
    return lines or ["Nothing changed.", ""]


# ── import ──────────────────────────────────────────────────────────────


def source_problem(preset: str, pages: list[str]) -> str:
    """Why *pages* are not where *preset*'s price is read, or ""."""
    if not pages:
        return "no source page"
    for page in pages:
        try:
            parts = urlsplit(page)
            host, port = (parts.hostname or "").lower().rstrip("."), parts.port
        except ValueError:
            return f"the source is not an address: {page!r}"
        if parts.scheme != "https" or "@" in parts.netloc or port not in (None, 443):
            return f"the source is not a plain https page: {page!r}"
        if not any(host == site or host.endswith(f".{site}") for site in SITES[preset]):
            return f"the source is not on {preset}'s own site ({', '.join(SITES[preset])}): {page!r}"
    return ""


def price_problem(facts: dict[str, Any], note: str) -> str:
    """Why the amounts in *facts* are refused, or ""."""
    inp, outp, cached = (facts[f] for f in prices.PRICE_FIELDS)
    if (inp is None) != (outp is None):
        return "half a price: input and output are read together"
    for name in prices.PRICE_FIELDS:
        if facts[name] is not None and (isinstance(facts[name], str) or prices.price_number(facts[name]) is None):
            return f"{_PRICE_WORDS[name]} {facts[name]!r} is not a price from 0 to {prices.MAX_PRICE_PER_1M:g} dollars"
    if inp is None:
        return "a cached price without an input price" if cached is not None else ""
    if cached is not None and cached > inp:
        return f"cached input {money(cached)} is above input {money(inp)}"
    if outp < inp and not note:
        return f"output {money(outp)} is below input {money(inp)}, with no note saying why"
    if inp > 0 and outp / inp > MAX_OUTPUT_RATIO:
        return (f"output {money(outp)} is {outp / inp:.0f} times input {money(inp)}: "
                "that looks like the cached price in the input field")
    return ""


def big_changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """The amounts that moved more than :data:`BIG_CHANGE` times, in words."""
    out = []
    for name in prices.PRICE_FIELDS:
        was, now = old.get(name), new.get(name)
        if was is None or now is None or was == now:
            continue
        low, high = sorted((was, now))
        if low == 0 or high / low > BIG_CHANGE * (1 + 1e-9):
            out.append(_step(_PRICE_WORDS[name], was, now))
    return out


def _note(value: Any) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= MAX_NOTE else text[:MAX_NOTE].rsplit(" ", 1)[0] + " ..."


def _amounts(facts: dict[str, Any]) -> dict[str, Any]:
    """The three prices of *facts*, whole numbers as 3.0 like the rest."""
    return {f: float(facts[f]) if isinstance(facts.get(f), int) and not isinstance(facts[f], bool) else facts.get(f)
            for f in prices.PRICE_FIELDS}


class Reading:
    """One collected file, or :class:`ValueError` saying why it is not one."""

    def __init__(self, path: Path, today: str) -> None:
        self.name = path.name
        data = json.loads(read_text(path))
        if not isinstance(data, dict) or not isinstance(data.get("models"), list):
            raise ValueError('not a reading: {"read_on", "models": [...], "not_read"} is expected')
        self.read_on = data.get("read_on")
        try:
            day = date.fromisoformat(str(self.read_on))
        except ValueError:
            raise ValueError(f"read_on is {self.read_on!r}, not a day (YYYY-MM-DD)") from None
        if day.isoformat() != self.read_on or day > date.fromisoformat(today) + timedelta(days=1):
            raise ValueError(f"read_on is {self.read_on!r}, not a day (YYYY-MM-DD) up to today")
        self.rows: list[Any] = data["models"]
        self.not_read = [_not_read(entry) for entry in data.get("not_read") or []]


def _not_read(entry: Any) -> tuple[str, str]:
    """(preset, what to say) of something the reader could not read."""
    if isinstance(entry, dict):
        preset = str(entry.get("preset") or "").strip().lower()
        why = " ".join(str(v) for k, v in entry.items() if k != "preset" and v)
        return preset, " ".join(f"{preset}: {why}".split())
    text = " ".join(str(entry).split())
    return re.split(r"[^a-z0-9_-]", text.lower(), maxsplit=1)[0], text


def _ids(row: dict[str, Any], listed: dict[Key, Row]) -> list[str]:
    """The ids a collected row prices: its own and the ones it is also served
    under. A dated id the list would find by its plain name
    (``claude-haiku-4-5-20251001`` beside ``claude-haiku-4-5``) gets no line
    of its own -- it would keep this price when the next reading names only
    the plain one -- unless the list has that line already."""
    also = row.get("also") or []
    names = list(dict.fromkeys(str(n).strip() for n in (row["model"], *([also] if isinstance(also, str) else also))))
    return [n for n in names if n and ((row["preset"], n.lower()) in listed or not any(
        other.lower() != n.lower() and prices.table_name([other], n) for other in names))]


def _row_of(reading: Reading, raw: dict[str, Any], model: str) -> tuple[Row | None, str]:
    """(the line a collected row becomes, why it is refused)."""
    preset = raw["preset"]
    unknown = sorted(str(f) for f in raw if f not in READING_FIELDS)
    if unknown:
        return None, f"fields nobody reads: {', '.join(unknown)}"
    pages = [p.strip() for p in str(raw.get("source") or "").split(" ; ") if p.strip()]
    note = _note(raw.get("notes"))
    facts = _amounts(raw)
    then = raw.get("then")
    problem = source_problem(preset, pages) or price_problem(facts, note)
    if not problem and facts["input_per_1m"] is not None and str(raw.get("currency") or "").strip().upper() != "USD":
        problem = f"the price is in {raw.get('currency') or 'no currency named'}, not in US dollars (USD)"
    if not problem and then is not None:
        fields = sorted(("from", *prices.PRICE_FIELDS))
        if not isinstance(then, dict) or sorted({*then, "cached_input_per_1m"}) != fields:
            problem = f"then is not {{{', '.join(fields)}}}"
        else:
            then = {"from": then["from"], **_amounts(then)}
            problem = price_problem(then, note)
            problem = f"the price from {then['from']}: {problem}" if problem else ""
    status = str(raw.get("status") or "").strip().lower()
    if not problem and status not in SERVED and status != RETIRED:
        problem = f"status {raw['status']!r} is not one of {', '.join(sorted(SERVED - {''}))}, {RETIRED}"
    if problem:
        return None, problem
    row: Row = {"preset": preset, "model": model, **facts, "vision": raw.get("vision"), "tools": raw.get("tools"),
                "read_on": reading.read_on, "source": pages[0]}
    until = raw.get("valid_until")
    if then is not None:
        row["then"] = then
        if until is not None and _day_after(until) != then["from"]:
            return None, f"the price ends on {until} and the next one starts on {then['from']}"
    elif until is not None:
        row["valid_until"] = until
    if status == RETIRED:
        row["retired"] = True
    if raw.get("deprecated_on"):
        row["deprecated_on"] = raw["deprecated_on"]
    if note:
        row["note"] = note
    problem = prices.row_problem(row)
    return (None, problem) if problem else (row, "")


def _day_after(day: Any) -> str:
    try:
        return (date.fromisoformat(str(day)) + timedelta(days=1)).isoformat()
    except (ValueError, OverflowError):
        return ""


def _merged(old: Row | None, new: Row, said: list[str]) -> Row | None:
    """*new* over *old*: what the reading does not know of images and tools
    stays as it was, and a price it did not find stays ours, with its own
    day and page."""
    if old is None:
        if new["input_per_1m"] is None and new["vision"] is None and new["tools"] is None:
            said.append(f"{new['preset']}:{new['model']}: the reading knows nothing of it; not added")
            return None
        return new
    for name in ("vision", "tools"):
        if new[name] is None:
            new[name] = old[name]
    if new["input_per_1m"] is None and old["input_per_1m"] is not None:
        said.append(f"{new['preset']}:{new['model']}: no price in the reading; ours is kept "
                    f"({say_price(old)}, read {old['read_on']})")
        kept = {f: v for f, v in old.items() if f not in ("retired", "deprecated_on")}
        return kept | {f: new[f] for f in ("vision", "tools", "retired", "deprecated_on") if f in new}
    return new


class Import:
    """What merging *readings* into *listed* comes to: ``rows`` (the new
    list), ``refused`` (why nothing may be written), ``said`` (what a person
    should know), ``differs`` (models whose reading says OpenRouter lists
    another price) and ``missing`` (lines a full reading did not name)."""

    def __init__(self, listed: list[Row], readings: list[Reading], allowed: set[str]) -> None:
        self._listed = {key_of(r): r for r in listed}
        self._allowed = {a.strip().lower() for a in allowed}
        self._taken: dict[Key, Row] = {}
        self._named: set[Key] = set()
        self.refused: list[str] = []
        self.said: list[str] = []
        self.differs: list[str] = []
        for reading in readings:
            for number, raw in enumerate(reading.rows, start=1):
                self._take(reading, number, raw)
        merged = {key: row for key, new in self._taken.items()
                  if (row := _merged(self._listed.get(key), new, self.said)) is not None}
        self.rows = sorted((self._listed | merged).values(), key=sort_key)
        partly = {preset for reading in readings for preset, _why in reading.not_read}
        self.not_read = [why for reading in readings for _preset, why in reading.not_read]
        full = {preset for preset, _model in self._named} - partly
        self.missing = [row for key, row in sorted(self._listed.items())
                        if key[0] in full and key not in self._named and not row.get("retired")]

    def _take(self, reading: Reading, number: int, raw: Any) -> None:
        if not isinstance(raw, dict) or not str(raw.get("model") or "").strip():
            self.refused.append(f"{reading.name}, model {number}: no model id")
            return
        raw = {**raw, "preset": str(raw.get("preset") or "").strip().lower(), "model": str(raw["model"]).strip()}
        ref = f"{raw['preset']}:{raw['model']}"
        if raw["preset"] not in SITES:
            self.refused.append(f"{ref}: no provider preset {raw['preset']!r} with prices")
            return
        for model in _ids(raw, self._listed):
            key = (raw["preset"], model.lower())
            self._named.add(key)
            row, problem = _row_of(reading, raw, model)
            problem = problem or self._clash(key, row, ref)
            if problem:
                self.refused.append(f"{ref}: {problem}")
                return
            assert row is not None
            self._taken[key] = row
        self._named.update((raw["preset"], str(n).strip().lower()) for n in (raw.get("also") or []))
        if raw.get("agrees") is False:
            self.differs.append(ref)

    def _clash(self, key: Key, row: Row | None, ref: str) -> str:
        """Why *row* may not replace what is known of its model, or ""."""
        assert row is not None
        name = ":".join(key)
        twin = self._taken.get(key)
        if twin is not None and (price_steps(twin, row) or say_next(twin) != say_next(row)):
            return f"{name} was read twice with two prices ({say_price(twin)}; {say_price(row)})"
        old = self._listed.get(key)
        if old is not None and old["read_on"] > row["read_on"]:
            return f"{name} was read on {row['read_on']}, and ours is newer ({old['read_on']})"
        if {ref.lower(), name} & self._allowed:
            return ""
        before = prices.price_on(old, row["read_on"]) if old is not None else {}
        moved = big_changes(before, row) + [f"from {row['then']['from']}, {step}"
                                            for step in big_changes(row, row.get("then") or {})]
        if moved:
            return (f"a change of more than {BIG_CHANGE:g} times: {', '.join(moved)}. Read the page again; if it "
                    f"holds, pass --allow-big-change {name}")
        return ""


def cmd_import(args: argparse.Namespace) -> int:
    try:
        listed = prices.parse_price_list(read_text(args.file))
    except (OSError, ValueError) as exc:
        print(f"{args.file} cannot be read: {exc}", file=sys.stderr)
        return 1
    readings = []
    for path in args.readings:
        try:
            readings.append(Reading(path, datetime.now(UTC).date().isoformat()))
        except (OSError, ValueError) as exc:
            print(f"{path} is refused: {exc}", file=sys.stderr)
            return 1
    done = Import(listed, readings, set(args.allow_big_change))
    for title, lines in (("Refused", done.refused), ("To know", done.said), ("Not read", done.not_read)):
        if lines:
            print(f"{title} ({len(lines)}):", *(f"- {line}" for line in lines), "", sep="\n")
    if done.differs:
        print(f"OpenRouter lists another price, says the reading ({len(done.differs)}); the maker's page stands: "
              f"{', '.join(done.differs)}", "", sep="\n")
    if done.refused:
        print("Nothing was written. Correct the reading and import it again.")
        return 1
    print(*describe_changes(listed, done.rows), sep="\n")
    if done.missing:
        print(f"Not named by this reading ({len(done.missing)}); kept as they are. For each, open the page: still "
              'served, or add "retired": true to its line:',
              *(f"- {row['preset']}:{row['model']} ({say_price(row)}, read {row['read_on']})" for row in done.missing),
              "", sep="\n")
    write_list(args.file, done.rows)
    print(f"Wrote {args.file} ({len(done.rows)} models).")
    return 0


# ── check ───────────────────────────────────────────────────────────────


def fetch_openrouter() -> Any:
    """OpenRouter's public model list: no key, nothing about who asks."""
    request = urllib.request.Request(
        OPENROUTER_LIST, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as answer:  # noqa: S310 -- one fixed https address
        if not str(answer.geturl()).startswith("https://openrouter.ai/"):
            raise ValueError(f"sent to another site: {answer.geturl()}")
        raw = answer.read(MAX_LIST_BYTES + 1)
    if len(raw) > MAX_LIST_BYTES:
        raise ValueError(f"larger than {MAX_LIST_BYTES} bytes")
    return json.loads(raw)


def _plain(name: str) -> str:
    """A model id as both lists can be compared: ``claude-sonnet-4.5`` there
    is ``claude-sonnet-4-5`` here."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def openrouter_prices(answer: Any) -> dict[Key, dict[str, float | None]]:
    """``{(preset, plain id): price per million}`` of the makers' models."""
    items = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise ValueError("not a model list")
    makers = {theirs: ours for ours, theirs in OPENROUTER_MAKERS.items()}
    out: dict[Key, dict[str, float | None]] = {}
    for item in items:
        maker, _, name = str(item.get("id") if isinstance(item, dict) else "").partition("/")
        if maker not in makers or not name or ":" in name:  # ":free" is another offer
            continue
        listed = item.get("pricing") if isinstance(item.get("pricing"), dict) else {}
        amounts = {ours: _per_million(listed.get(theirs)) for ours, theirs in (
            ("input_per_1m", "prompt"), ("output_per_1m", "completion"), ("cached_input_per_1m", "input_cache_read"))}
        if amounts["input_per_1m"] is not None and amounts["output_per_1m"] is not None:
            out[makers[maker], _plain(name)] = amounts
    return out


def _per_million(value: Any) -> float | None:
    try:
        number = round(float(value) * 1_000_000, 6)
    except (TypeError, ValueError, OverflowError):
        return None
    return prices.price_number(number)


def compare(rows: list[Row], theirs: dict[Key, dict[str, float | None]]) -> tuple[list[str], int, int]:
    """(where a maker's price differs there, how many agree, how many are not
    there). Ours is today's price."""
    differs: list[str] = []
    agree = absent = 0
    for row in rows:
        if row["preset"] not in OPENROUTER_MAKERS or row["input_per_1m"] is None or row.get("retired"):
            continue
        ours = prices.price_on(row)
        names = [name for preset, name in theirs if preset == row["preset"]]
        found = prices.table_name(names, _plain(row["model"]))
        if found is None:
            absent += 1
            continue
        there = theirs[row["preset"], found]
        # A cached price is rounded to the cent there: $0.025 reads $0.03.
        cents = {"cached_input_per_1m": 0.005 + 1e-9}
        if all(abs(ours[f] - there[f]) <= max(0.005 * ours[f], cents.get(f, 0.0))
               for f in prices.PRICE_FIELDS if ours[f] is not None and there[f] is not None):
            agree += 1
            continue
        differs.append(f"{row['preset']}:{row['model']}: ours {say_price(ours)} (read {row['read_on']}); "
                       f"there {say_price(there)}. Read again: {row['source']}")
    return differs, agree, absent


def defaults_that_end(rows: list[Row], today: str) -> list[str]:
    """The presets' default models that their provider has stopped serving,
    or stops within :data:`DEFAULT_ENDS_WITHIN_DAYS` days."""
    soon = (date.fromisoformat(today) + timedelta(days=DEFAULT_ENDS_WITHIN_DAYS)).isoformat()
    out = []
    for preset, declared in presets.items():
        listed = {row["model"].lower(): row for row in rows if row["preset"] == preset}
        model = str(declared.get("default_model") or "")
        row = listed.get(prices.table_name(listed, model) or "")
        if row is not None and prices.has_stopped(row, soon):
            said = "no longer served" if prices.has_stopped(row, today) else "still served"
            out.append(f"{preset}: {model}, {said}; last day {row.get('deprecated_on') or 'not given'}")
    return out


def cmd_check(args: argparse.Namespace, fetch: Callable[[], Any] = fetch_openrouter) -> int:
    try:
        rows = prices.parse_price_list(read_text(args.file))
    except (OSError, ValueError) as exc:
        print(f"{args.file} cannot be read: {exc}", file=sys.stderr)
        return 1
    ending = defaults_that_end(rows, datetime.now(UTC).date().isoformat())
    if ending:
        print(f"Default models that stop within {DEFAULT_ENDS_WITHIN_DAYS} days ({len(ending)}). Give the preset "
              "another in kazma-core/kazma_core/providers.py:", *(f"- {line}" for line in ending), "", sep="\n")
    else:
        print(f"No preset's default model stops within {DEFAULT_ENDS_WITHIN_DAYS} days.")
    try:
        answer = fetch()
        differs, agree, absent = compare(rows, openrouter_prices(answer))
    except (OSError, ValueError) as exc:  # urllib's errors are OSErrors
        print(f"Nothing was compared: {exc}", file=sys.stderr)
        return 1
    routed = presets["openrouter"]["default_model"]
    if routed not in {item.get("id") for item in answer["data"] if isinstance(item, dict)}:
        print(f"OpenRouter no longer lists its preset's default model, {routed}.", "", sep="\n")
    if differs:
        print(f"OpenRouter lists another price ({len(differs)}). A hint, not a source: read the maker's page again.",
              *(f"- {line}" for line in differs), "", sep="\n")
    print(f"The same price there: {agree}. Not listed there: {absent}.")
    return 0


# ── diff ────────────────────────────────────────────────────────────────


def cmd_diff(args: argparse.Namespace) -> int:
    lists = []
    for path in (args.old, args.new):
        try:
            lists.append(prices.parse_price_list(read_text(path)))
        except (OSError, ValueError) as exc:
            print(f"{path} cannot be read: {exc}", file=sys.stderr)
            return 1
    print(*describe_changes(*lists), sep="\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    merge = commands.add_parser("import", help="merge prices read from the makers' pages into the list")
    merge.add_argument("readings", nargs="+", type=Path, metavar="READING.json")
    merge.add_argument("--allow-big-change", action="append", default=[], metavar="PRESET:MODEL",
                       help=f"take a change of more than {BIG_CHANGE:g} times for this model (may be given again)")
    look = commands.add_parser("check", help="where OpenRouter's public list has another price")
    for command in (merge, look):
        command.add_argument("--file", type=Path, default=prices.PRICE_FILE, help="another price list than Kazma's")
    differ = commands.add_parser("diff", help="what changed between two price lists")
    differ.add_argument("old", type=Path, metavar="OLD.json")
    differ.add_argument("new", type=Path, metavar="NEW.json")
    args = parser.parse_args(argv)
    return {"import": cmd_import, "check": cmd_check, "diff": cmd_diff}[args.command](args)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")  # a Windows console may lack a note's letters
    sys.exit(main())
