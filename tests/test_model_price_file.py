"""Kazma's price list is one file, and it never says a wrong price.

``kazma-core/kazma_core/model_prices.json`` holds every list price Kazma
ships: one model per line, with the day its price was read and the page it
was read from. Until December 2026 the prices were typed into two modules
(``model_details.CATALOG`` under one date for all of them, and
``model_prices.VENDOR_TABLES`` under none).

Held here: the file's shape and order; a source and a day on every line; that
it is in the wheel; that a broken file leaves prices unknown and says so; that
the move changed no price; that a model the file does not name stays unknown;
and that an announced next price is the price from its first day, in UTC, also
for what was kept in memory since before it.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import re
import subprocess
import sys
import tomllib
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from kazma_core import model_details
from kazma_core import model_prices as mp

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "kazma-core" / "kazma_core" / "model_prices.json"
M = 1_000_000


def _script() -> Any:
    spec = importlib.util.spec_from_file_location("model_prices_script", ROOT / "scripts" / "model_prices.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = _script()


def _row(preset: str = "xai", model: str = "grok-4", price: tuple = (3.0, 15.0, 0.3), **more: Any) -> dict[str, Any]:
    return {"preset": preset, "model": model, **dict(zip(mp.PRICE_FIELDS, price, strict=True)), "vision": True,
            "tools": None, "read_on": "2026-12-17", "source": "https://docs.x.ai/docs/models", **more}


def _then(day: str = "2027-01-01", price: tuple = (1.5, 7.5, 0.15)) -> dict[str, Any]:
    return {"from": day, **dict(zip(mp.PRICE_FIELDS, price, strict=True))}


# ── the shipped file ────────────────────────────────────────────────────


def test_the_file_is_one_model_per_line_sorted_with_its_fields_in_order():
    text = FILE.read_text(encoding="utf-8")
    rows = mp.parse_price_list(text)
    assert script.render(rows) == text, "write it with scripts/model_prices.py, or keep its lines in that order"
    lines = [line for line in text.splitlines() if line.startswith('{"preset"')]
    assert len(lines) == len(rows) > 30
    # The control: a line out of its place, or its fields in another order.
    assert script.render(list(reversed(rows))) == text
    swapped = text.replace(f"{lines[0]}\n{lines[1]}", f"{lines[1]}\n{lines[0]}")
    assert swapped != text and script.render(mp.parse_price_list(swapped)) != swapped


def test_every_row_names_its_page_and_its_day():
    rows = mp.parse_price_list(FILE.read_text(encoding="utf-8"))
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    wrong = [f"{r['preset']}:{r['model']}: {why}" for r in rows if (
        why := script.source_problem(r["preset"], [r["source"]]) if r["preset"] in script.SITES
        else f"no preset {r['preset']}")]
    assert wrong == []
    assert [r["model"] for r in rows if r["read_on"] > tomorrow] == []


def test_the_file_is_in_the_wheel_and_in_the_source_archive():
    """hatch packs every file of these folders that git does not ignore."""
    build = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["hatch"]["build"]
    wheel = build["targets"]["wheel"]
    assert "kazma-core/kazma_core" in wheel["packages"] and FILE.is_relative_to(ROOT / "kazma-core" / "kazma_core")
    assert not {"exclude", "only-include"} & (set(wheel) | set(build["targets"]["sdist"]) | set(build))
    ignored = subprocess.run(["git", "check-ignore", "--no-index", str(FILE)], cwd=ROOT, capture_output=True, check=False)
    assert ignored.returncode == 1, "git ignores the price list, so no wheel would hold it"
    assert mp.PRICE_FILE.name == FILE.name and mp.PRICE_FILE.parent == Path(mp.__file__).parent


def test_the_list_is_read_once_when_the_server_starts_and_never_by_a_request(monkeypatch):
    """The registry imports the module while the server starts; after that a
    price is looked up in memory."""
    fresh = subprocess.run(
        [sys.executable, "-c", "import sys, kazma_core.model_registry\n"
         "print(len(sys.modules['kazma_core.model_prices'].SHIPPED_PRICES))"],
        cwd=ROOT, capture_output=True, text=True, check=True)
    assert int(fresh.stdout.split()[-1]) == len(mp.SHIPPED_PRICES) > 30

    def no_reading(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("a lookup read a file")

    monkeypatch.setattr(Path, "read_text", no_reading)
    monkeypatch.setattr(Path, "open", no_reading)
    first = mp.SHIPPED_PRICES[0]
    assert model_details._catalog(first["preset"], first["model"])["read_on"] == first["read_on"]


# ── a broken file ───────────────────────────────────────────────────────

_GOOD = [_row(), _row("openai", "gpt-5", (1.25, 10.0, 0.125), source="https://openai.com/api/pricing/")]


def _listed(*rows: dict[str, Any], version: Any = 1) -> str:
    return json.dumps({"schema_version": version, "models": list(rows)})


@pytest.mark.parametrize(("text", "why"), [
    ("", "not JSON"),
    ('{"schema_version": 1, "models": [', "not JSON"),
    ("[" * 100_000, "not"),
    ("[]", "not a price list"),
    (_listed(*_GOOD, version=2), "not a price list of version 1"),
    (_listed(), "no models"),
    (_listed(_GOOD[0], "grok-5"), "not an object"),
    (_listed(_row(), _row(model="GROK-4")), "listed twice"),
    (_listed(_row(price=("3", 15.0, None))), "not a price"),
    (_listed(_row(price=(True, 15.0, None))), "not a price"),
    (_listed(_row(price=(-1, 15.0, None))), "not a price"),
    (_listed(_row(price=(3.0, 1000.5, None))), "not a price"),
    (_listed(_row(price=(3.0, None, None))), "half a price"),
    (_listed(_row(price=(0.3, 15.0, 3.0))), "above input"),
    (_listed(_row(price=(None, None, 0.3))), "above input"),
    (_listed({k: v for k, v in _row().items() if k != "source"}), "missing ['source']"),
    (_listed(_row(prices=3)), "not known ['prices']"),
    (_listed(_row(source="http://docs.x.ai/docs/models")), "not an https page"),
    (_listed(_row(read_on="17/12/2026")), "not a day"),
    (_listed(_row(read_on="2026-02-30")), "not a day"),
    (_listed(_row(vision="yes")), "not true, false or null"),
    (_listed(_row(retired=False)), "retired"),
    (_listed(_row(note=" ")), "note"),
    (_listed(_row(preset="XAI")), "small letters"),
    (_listed(_row(model=" grok-4")), "model is"),
    (_listed(_row(then=_then(), valid_until="2026-12-31")), "valid_until and then"),
    (_listed(_row(then=_then("2026-12-17"))), "after the one it was read on"),
    (_listed(_row(then=_then(price=(None, None, None)))), "holds no price"),
    (_listed(_row(then=_then(price=(1.0, 2.0, 1.5)))), "then: cached input"),
    (_listed(_row(then={"from": "2027-01-01", "input": 3})), "then is not an object"),
    (_listed(_row(valid_until="2026-12-01")), "valid_until is"),
    (_listed(_row(price=(None, None, None), valid_until="2026-12-31")), "not known"),
    ('{"schema_version": 1, "models": [' + json.dumps(_row())[:-1] + ', "input_per_1m": 0.3}]}', "written twice"),
    (_listed(_row(price=(10 ** 400, 10 ** 400, None))), "not a price"),
])
def test_a_broken_file_leaves_every_price_unknown_and_says_so(tmp_path, caplog, text, why):
    """One bad line refuses the whole file: with only that line dropped, a
    dated id could find a shorter name's price."""
    path = tmp_path / "model_prices.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape(why)):
        mp.parse_price_list(text)
    with caplog.at_level(logging.ERROR, logger="kazma_core.model_prices"):
        rows = mp._read_price_list(path)
    assert rows == []
    said = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(said) == 1 and "model_prices.json was not read" in said[0] and "not known" in said[0]


def test_a_missing_or_unreadable_file_is_the_same(tmp_path, caplog):
    with caplog.at_level(logging.ERROR, logger="kazma_core.model_prices"):
        assert mp._read_price_list(tmp_path / "none.json") == []
        (tmp_path / "bytes.json").write_bytes(b"\xff\xfe\x00{")
        assert mp._read_price_list(tmp_path / "bytes.json") == []
    assert len(caplog.records) == 2
    # The control: a good file is read, and says nothing.
    caplog.clear()
    (tmp_path / "good.json").write_text(_listed(*_GOOD), encoding="utf-8")
    assert mp._read_price_list(tmp_path / "good.json") == _GOOD and not caplog.records


def test_kazma_still_starts_over_a_broken_file(tmp_path):
    """The module itself, beside a broken list: it loads, the clients' tables
    are there and empty, and no model has a price."""
    (tmp_path / "model_prices.py").write_text(Path(mp.__file__).read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "model_prices.json").write_text("{", encoding="utf-8")
    ran = subprocess.run(
        [sys.executable, "-c", "import model_prices as m\n"
         "print(m.SHIPPED_PRICES, sorted(m.VENDOR_TABLES), m.table_price(m.VENDOR_TABLES['anthropic'], 'claude-opus-4'))"],
        cwd=tmp_path, capture_output=True, text=True, check=True)
    assert ran.stdout.strip() == "[] ['anthropic', 'bedrock'] None"
    assert "was not read" in ran.stderr


# ── the move changed no price ───────────────────────────────────────────

#: Every price and fact the two modules held on the day they moved into the
#: file: input, output, cached input, images, tools.
BEFORE: dict[str, dict[str, tuple]] = {
    "openai": {
        "gpt-5": (1.25, 10.0, 0.125, True, True), "gpt-5-mini": (0.25, 2.0, 0.025, True, True),
        "gpt-5-nano": (0.05, 0.40, 0.005, True, True), "gpt-4.1": (2.0, 8.0, 0.50, True, True),
        "gpt-4.1-mini": (0.40, 1.60, 0.10, True, True), "gpt-4.1-nano": (0.10, 0.40, 0.025, True, True),
        "gpt-4o": (2.50, 10.0, 1.25, True, True), "gpt-4o-mini": (0.15, 0.60, 0.075, True, True),
        "o3": (2.0, 8.0, 0.50, True, True), "o4-mini": (1.10, 4.40, 0.275, True, True),
        "o3-mini": (1.10, 4.40, 0.55, False, True),
    },
    "anthropic": {
        "claude-opus-4-1": (15.0, 75.0, None, True, True), "claude-sonnet-4-5": (3.0, 15.0, None, True, True),
        "claude-haiku-4-5": (1.0, 5.0, None, True, True),
        "claude-opus-4": (15.0, 75.0, None, None, None), "claude-sonnet-4": (3.0, 15.0, None, None, None),
        "claude-3-7-sonnet": (3.0, 15.0, None, None, None), "claude-3-5-sonnet": (3.0, 15.0, None, None, None),
        "claude-3-5-haiku": (0.8, 4.0, None, None, None), "claude-3-opus": (15.0, 75.0, None, None, None),
        "claude-3-haiku": (0.25, 1.25, None, None, None),
    },
    "google": {
        "gemini-2.5-pro": (1.25, 10.0, None, True, True), "gemini-2.5-flash": (0.30, 2.50, None, True, True),
        "gemini-2.5-flash-lite": (0.10, 0.40, None, True, True),
    },
    "deepseek": {
        "deepseek-chat": (None, None, None, False, True), "deepseek-reasoner": (None, None, None, False, True),
        "deepseek-flash": (0.30, 1.2, 0.006, False, True), "deepseek-v4-flash": (0.30, 1.2, 0.006, False, True),
        "deepseek-v4-pro": (1.32, 3.96, 0.044, False, True),
    },
    "xai": {"grok-4": (3.0, 15.0, None, True, True)},
    "groq": {"llama-3.3-70b-versatile": (0.59, 0.79, None, False, True)},
    "bedrock": {
        "claude-3-5-sonnet": (3.0, 15.0, None, None, None), "claude-3-7-sonnet": (3.0, 15.0, None, None, None),
        "claude-3-haiku": (0.25, 1.25, None, None, None), "claude-3-opus": (15.0, 75.0, None, None, None),
        "llama3-1-70b": (0.99, 0.99, None, None, None), "llama3-1-8b": (0.22, 0.22, None, None, None),
    },
}
#: The last day a price moved with the file was read: a later day on a row
#: means a person read its page again, and the page's price stands.
MOVED = "2026-12-11"


def _ids(preset: str, model: str) -> list[str]:
    """The ids the old tables answered for one name."""
    out = [model, model.upper(), f"{model}-20250929", f"{model}@20250929", f"{model}-latest"]
    if preset == "bedrock":
        out += [f"us.anthropic.{model}-20240620-v1:0", f"meta.{model}-instruct-v1:0", f"{model}-v2:0:200k"]
    return out


def _changed(catalog: Any) -> list[str]:
    out = []
    for preset, models in BEFORE.items():
        for model, was in models.items():
            for name in _ids(preset, model):
                facts = catalog(preset, name)
                now = tuple(facts.get(f) for f in (*mp.PRICE_FIELDS, "vision", "tools"))
                if was[0] is not None and now[0] is None:
                    out.append(f"{preset}:{name} lost its price")
                elif facts.get("read_on", "") <= MOVED and now != was:
                    out.append(f"{preset}:{name} was {was}, is {now}")
    return out


def test_every_price_the_old_tables_answered_is_the_same_until_its_page_is_read_again():
    assert _changed(model_details._catalog) == []
    # The controls: a price that moved wrongly, and one that was lost.
    wrong = {"xai": {"grok-4": {**model_details._catalog("xai", "grok-4"), "input_per_1m": 0.3, "read_on": MOVED}}}

    def planted(preset: str, model: str) -> dict[str, Any]:
        return wrong.get(preset, {}).get(model) or ({} if preset == "groq" else model_details._catalog(preset, model))

    said = _changed(planted)
    assert any(s.startswith("xai:grok-4 was") for s in said) and "groq:llama-3.3-70b-versatile lost its price" in said


def test_the_anthropic_and_bedrock_clients_charge_what_the_list_says():
    from kazma_core import anthropic_llm, bedrock_llm

    for preset, client in (("anthropic", anthropic_llm), ("bedrock", bedrock_llm)):
        assert client._MODEL_COSTS is mp.VENDOR_TABLES[preset]
        for model in BEFORE[preset]:
            for name in _ids(preset, model):
                now = mp.price_on(model_details._catalog(preset, name))
                assert mp.table_price(client._MODEL_COSTS, name) == (now["input_per_1m"], now["output_per_1m"]), name


# ── a model the list does not name ──────────────────────────────────────


def test_a_model_not_listed_stays_unknown(monkeypatch):
    """Never the price of a model with a shorter name."""
    rows = [_row(), _row("anthropic", "claude-opus-4", (15.0, 75.0, None)), _row("deepinfra", "meta/Llama-3.3-70B"),
            _row("openai", "gpt-4o", (2.5, 10.0, 1.25)), _row("openai", "o3")]
    monkeypatch.setattr(model_details, "CATALOG", model_details._catalog_of(rows))
    for preset, model in [
        ("xai", "grok-4.7"), ("xai", "grok-4-fast"), ("xai", "grok-40"), ("xai", "grok"), ("xai", "grok-4-0709"),
        ("anthropic", "claude-opus-4-5"), ("anthropic", "claude-opus-4-5-20251101"), ("anthropic", "claude-opus-4.5"),
        ("anthropic", "claude-opus-4-20250514-fast"), ("deepinfra", "meta/Llama-3.3-70B-Instruct-Turbo"),
        ("openai", "gpt-4o-mini"), ("openai", "gpt-4o-2024-05-13"), ("openai", "o3-mini"), ("openai", "grok-4"),
        ("openrouter", "grok-4"), ("", "grok-4"), ("xai", ""),
    ]:
        assert model_details._catalog(preset, model) == {}, (preset, model)
    # The controls: the model itself, a dated id of it, and its own spelling.
    assert model_details._catalog("xai", "grok-4")["input_per_1m"] == 3.0
    assert model_details._catalog("anthropic", "claude-opus-4-20250514")["input_per_1m"] == 15.0
    assert model_details._catalog("deepinfra", "meta/Llama-3.3-70B-Instruct")["input_per_1m"] == 3.0


def test_no_shipped_row_answers_for_another_model():
    """Every row of the real file, asked for names that only begin with it."""
    for row in mp.SHIPPED_PRICES:
        for more in ("-zz", ".9", "0", "-fast", "-instruct-turbo", "-20250101-zz"):
            found = model_details._catalog(row["preset"], row["model"] + more)
            assert found.get("input_per_1m") is None or (row["model"] + more).lower() in model_details.CATALOG[
                row["preset"]], (row["preset"], row["model"] + more)


# ── a price with an announced next one ──────────────────────────────────


@pytest.fixture
def clock(monkeypatch):
    """Set the day the module reads."""
    def at(day: str) -> None:
        monkeypatch.setattr(mp, "_today", lambda: day)

    return at


@pytest.fixture
def gemini(monkeypatch):
    """A list where Gemini 3.6 Flash doubles on 1 January 2027, an Anthropic
    model changes that day too, and one price ends with no next one."""
    rows = [
        _row("google", "gemini-3.6-flash", (0.75, 3.75, 0.075), then=_then()),
        _row("google", "gemini-loses-cache", (1.0, 5.0, 0.1), then=_then(price=(2.0, 10.0, None))),
        _row("google", "gemini-ends", (1.0, 5.0, None), valid_until="2026-12-31"),
        _row("anthropic", "claude-x-1", (4.0, 20.0, 0.2), then=_then(price=(5.0, 25.0, 0.5))),
    ]
    monkeypatch.setattr(model_details, "CATALOG", model_details._catalog_of(rows))
    monkeypatch.setitem(mp.VENDOR_TABLES, "anthropic", mp._VendorTable(rows, "anthropic"))
    return rows


class _NoSettings:
    def get(self, _key: str, default: Any = None) -> Any:
        return default


def _details(preset: str, model: str) -> model_details.ModelDetails:
    return model_details.details_for(preset, model, preset=preset, store=_NoSettings())


def _price(details: Any) -> tuple:
    return details.input_per_1m, details.output_per_1m, details.cached_input_per_1m


@pytest.mark.parametrize(("day", "price"), [
    ("2026-12-30", (0.75, 3.75, 0.075)), ("2026-12-31", (0.75, 3.75, 0.075)),  # the day before
    ("2027-01-01", (1.5, 7.5, 0.15)),  # the day itself
    ("2027-03-01", (1.5, 7.5, 0.15)),
])
def test_the_price_is_the_one_of_the_day(gemini, clock, day, price):
    clock(day)
    known = _details("google", "gemini-3.6-flash")
    assert _price(known) == price
    charged = mp.price_for("google", "https://api.example/v1", "gemini-3.6-flash", store=_NoSettings(), details=known)
    assert (charged.input_per_1m, charged.output_per_1m, charged.cached_input_per_1m) == price
    assert charged.source == "catalog" and known.as_dict()["input_per_1m"] == price[0]


def test_what_was_kept_in_memory_before_the_change_says_the_new_price_after_it(gemini, clock):
    """The details object, the client's config and the clients' own table were
    all made the day before; none is made again."""
    from kazma_core.llm_provider import LLMConfig, LLMProvider

    clock("2026-12-31")
    kept = _details("google", "gemini-3.6-flash")
    loses = _details("google", "gemini-loses-cache")
    table = mp.VENDOR_TABLES["anthropic"]
    price = mp.price_for("google", "https://api.example/v1", "gemini-3.6-flash", store=_NoSettings(), details=kept)
    client = LLMProvider(LLMConfig.from_dict({
        "base_url": "https://api.example/v1", "api_key": "k", "model": "gemini-3.6-flash",
        "input_cost_per_1m": price.input_per_1m, "output_cost_per_1m": price.output_per_1m,
        "cached_input_cost_per_1m": price.cached_input_per_1m, "next_price": price.then}))
    usage = {"prompt_tokens": 2 * M, "completion_tokens": M, "prompt_tokens_details": {"cached_tokens": M}}
    assert _price(kept) == (0.75, 3.75, 0.075) and _price(loses) == (1.0, 5.0, 0.1)
    assert client._call_cost(usage) == (pytest.approx(0.75 + 0.075 + 3.75), True)
    assert mp.table_price(table, "claude-x-1") == (4.0, 20.0)

    clock("2027-01-01")
    assert _price(kept) == (1.5, 7.5, 0.15)
    # The next price is whole: no cached price of the old one stays beside it.
    assert _price(loses) == (2.0, 10.0, None)
    assert client._call_cost(usage) == (pytest.approx(1.5 + 0.15 + 7.5), True)
    assert mp.table_price(table, "claude-x-1") == (5.0, 25.0)


def test_the_client_the_registry_keeps_changes_its_price_on_the_day(gemini, clock, tmp_path, monkeypatch):
    """Through the real registry: the client of the model in use is cached for
    as long as the server runs."""
    from kazma_core.config_store import ConfigStore
    from kazma_core.model_registry import ModelRegistry

    monkeypatch.setattr("kazma_core.model_registry_store.detect_gcp_project_id", lambda: "")
    store = ConfigStore(db_path=str(tmp_path / "settings.db"))
    try:
        store.set("providers.list", [{"name": "anthropic", "preset": "anthropic", "api_key": "sk-demo-key",
                                      "base_url": "https://api.anthropic.com/v1", "models": ["claude-x-1"],
                                      "enabled": True}], category="providers")
        store.batch_set([("registry.active_provider", "anthropic", "registry"),
                         ("registry.active_model", "claude-x-1", "registry")])
        registry = ModelRegistry(store)
        registry._deserialize()  # what get_model_registry does
        clock("2026-12-31")
        client = registry.get_client()
        usage = {"input_tokens": M, "output_tokens": M}
        assert client._anthropic_cost("claude-x-1", usage) == (pytest.approx(24.0), True)
        clock("2027-01-01")
        assert registry.get_client() is client, "the registry keeps it"
        assert client._anthropic_cost("claude-x-1", usage) == (pytest.approx(30.0), True)
    finally:
        store.close()


def test_a_price_that_ended_with_no_next_one_stays_and_says_so(gemini, clock):
    clock("2026-12-31")
    known = _details("google", "gemini-ends")
    assert known.as_dict()["price_ended"] == "" and known.as_dict()["price_read_on"] == "2026-12-17"
    clock("2027-01-01")
    assert _price(known) == (1.0, 5.0, None) and known.as_dict()["price_ended"] == "2026-12-31"
    # The control: a price whose next one is known did not just end.
    assert _details("google", "gemini-3.6-flash").as_dict()["price_ended"] == ""


def test_a_google_row_is_priced_by_the_api_it_calls(monkeypatch):
    """Google sells one model on two APIs at two prices. A Google row signed
    in with Application Default Credentials calls Agent Platform."""
    monkeypatch.setattr(model_details, "CATALOG", model_details._catalog_of([
        _row("google", "gemini-3.8-flash", (0.75, 3.75, 0.075)), _row("vertex_key", "gemini-3.8-flash", (1.5, 7.5, 0.15))]))
    rows = {
        ("gemini-3.8-flash", 0.75): [{"name": "google"}, {"name": "google", "google_mode": "ai_studio"},
                                     {"name": "Mine", "preset": "google"}],
        ("google/gemini-3.8-flash", 1.5): [{"name": "google", "google_mode": "vertex_ai"}, {"preset": "vertex_key"},
                                           {"name": "Mine", "preset": "google", "google_mode": "vertex_ai"}],
    }
    for (model, price), kinds in rows.items():
        for row in kinds:
            known = model_details.details_for("x", model, preset=model_details.catalog_preset(row), store=_NoSettings())
            assert known.input_per_1m == price, row
    assert model_details.catalog_preset(None) == "" and model_details.catalog_preset({"name": "Groq"}) == "groq"


def test_both_google_apis_have_prices_for_the_models_kazma_offers():
    """The models the two Google presets list when an install is made."""
    from kazma_core.providers import GEMINI_MODELS, vertex_key_models

    unpriced = [m for m in [*vertex_key_models("global"), *GEMINI_MODELS]
                if model_details._catalog("vertex_key", m).get("input_per_1m") is None]
    assert unpriced == ["gemini-2.0-flash"], "Agent Platform retired that one before the list was read"


def test_one_model_name_has_each_providers_own_price():
    """GLM-5.3 at its maker and at a host: two lines, two prices."""
    zai, host = (model_details._catalog("zai", "glm-5.3"), model_details._catalog("deepinfra", "zai-org/GLM-5.3"))
    assert zai["source"].startswith("https://docs.z.ai/") and host["source"].startswith("https://deepinfra.com/")
    assert None not in (zai["input_per_1m"], host["input_per_1m"])
    assert model_details._catalog("deepinfra", "glm-5.3") == model_details._catalog("zai", "zai-org/GLM-5.2-x") == {}


def test_your_own_price_has_no_day_and_no_next_one(gemini, clock):
    """The owner's price is the price whatever the maker announced."""
    class Mine(_NoSettings):
        def get(self, key: str, default: Any = None) -> Any:
            mine = {"google:gemini-3.6-flash": {"input_per_1m": 9, "output_per_1m": 9}}
            return mine if key == model_details.OVERRIDES_KEY else default

    clock("2027-01-01")
    known = model_details.details_for("google", "gemini-3.6-flash", preset="google", store=Mine())
    price = mp.price_for("google", "https://api.example/v1", "gemini-3.6-flash", store=Mine(), details=known)
    assert (price.input_per_1m, price.cached_input_per_1m, price.source, price.then) == (9.0, None, "owner", None)
    assert known.as_dict()["price_read_on"] == "" and _price(known) == (9.0, 9.0, None)


def test_today_is_the_day_in_utc():
    from datetime import UTC, datetime

    before = datetime.now(UTC).date().isoformat()
    said = mp._today()
    assert before <= said <= datetime.now(UTC).date().isoformat()
