"""A model's price is one of its details (2026-12-05, the owner's decision).

Settings had two cards for one model's facts. The owner set DeepSeek's price
in "Model prices" (``models.prices``) and "Model details" still showed none:
the call was priced by one setting, the page read another. The price now
lives in the model's details entry (``models.details``), edited in Model
details' Edit row, and one reading of it (``model_details.owner_details``)
serves the page, ``details_for`` and ``model_prices.price_for``.

- A price saved in Model details prices the next call (what the call ledger
  records) and shows in the view as "yours"; removing it falls back to
  Kazma's catalog, or to unknown, which the view says.
- Boot folds the old setting in, once (a second run changes nothing); a
  price that cannot be moved is said in a WARNING.
- An old settings backup holding ``models.prices`` restores the price into
  ``models.details``, and never writes the retired key.

Each with the old behaviour, or the opposite input, as its control.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any
from unittest.mock import MagicMock

import pytest
from kazma_core.model_details import OVERRIDES_KEY, RETIRED_PRICES_KEY, fold_retired_prices
from kazma_core.model_prices import Price, price_for

M = 1_000_000
USAGE = {"prompt_tokens": M, "completion_tokens": M}


@pytest.fixture
def store(tmp_path):
    from kazma_core.config_store import ConfigStore

    store = ConfigStore(db_path=str(tmp_path / "settings.db"))
    try:
        yield store
    finally:
        store.close()


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    from kazma_core.observability import llm_ledger

    monkeypatch.setattr(llm_ledger, "_conn", None)
    conn = llm_ledger._get_conn(str(tmp_path / "llm_calls.db"))
    yield llm_ledger
    conn.close()


@pytest.fixture
def page(store, tmp_path, monkeypatch, ledger):
    """The settings router over a store with two cloud providers: DeepSeek
    (no price in Kazma's catalog) and OpenAI (gpt-5-mini is in it)."""
    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates
    from fastapi.testclient import TestClient
    from kazma_core.model_registry import ModelRegistry
    from kazma_ui.settings import create_settings_router

    store.set("providers.list", [
        {"name": "deepseek", "preset": "deepseek", "base_url": "https://api.deepseek.com/v1",
         "api_key": "sk-demo-deepseek-key", "models": ["deepseek-chat"], "enabled": True},
        {"name": "openai", "preset": "openai", "base_url": "https://api.openai.com/v1",
         "api_key": "sk-demo-openai-key", "models": ["gpt-5-mini"], "enabled": True},
    ], category="providers")
    store.batch_set([("registry.active_provider", "deepseek", "registry"),
                     ("registry.active_model", "deepseek-chat", "registry")])
    registry = ModelRegistry(store)
    monkeypatch.setattr("kazma_core.model_registry.get_model_registry", lambda: registry)
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "settings.html").write_text("ok")
    app = FastAPI()
    app.include_router(create_settings_router(MagicMock(), store, Jinja2Templates(directory=str(tmp_path / "templates"))))
    return TestClient(app), registry


def _rows(client) -> dict[str, dict[str, Any]]:
    return {r["ref"]: r for r in client.get("/api/settings/model-details").json()["models"]}


def _save(client, value: dict[str, Any]) -> None:
    answer = client.put("/api/settings/single", json={"key": OVERRIDES_KEY, "value": value, "category": "models"})
    assert answer.status_code == 200, answer.text


def _charged(registry, model: str, ledger) -> dict[str, Any]:
    """One call of *model* through the client chat builds, recorded the way
    the respond node records it: what the call ledger says it cost."""
    client = registry.get_client(model)
    resp = client._parse_response({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                                   "usage": dict(USAGE)}, 1.0)
    turn = f"turn-{uuid.uuid4().hex[:8]}"
    ledger.record_llm_call(turn_id=turn, provider="x", model=model,
                           prompt_tokens=M, completion_tokens=M, cost_usd=resp.cost_usd, priced=resp.cost_known)
    return ledger.turn_usage(turn)


# ── one price, saved in Model details ───────────────────────────────────


def test_a_price_saved_in_model_details_prices_the_next_call_and_shows(page, ledger):
    client, registry = page
    before = _rows(client)["deepseek:deepseek-chat"]
    assert before["price"] is None, "DeepSeek's price is not in Kazma's catalog"
    assert _charged(registry, "deepseek-chat", ledger)["unpriced"] == 1

    _save(client, {"deepseek:deepseek-chat": {"input_per_1m": 0.28, "output_per_1m": 0.42,
                                              "cached_input_per_1m": 0.028, "context_window": 128000}})

    row = _rows(client)["deepseek:deepseek-chat"]
    assert row["price"] == {"input": 0.28, "output": 0.42, "cached_input": 0.028, "source": "owner"}
    assert row["override"] == {"input_per_1m": 0.28, "output_per_1m": 0.42, "cached_input_per_1m": 0.028,
                               "context_window": 128000}
    assert row["sources"]["input_per_1m"] == "owner" and row["override_key"] == "deepseek:deepseek-chat"
    spent = _charged(registry, "deepseek-chat", ledger)
    assert spent["unpriced"] == 0 and spent["cost"] == pytest.approx(0.28 + 0.42)


def test_removing_the_price_falls_back_to_the_catalog_or_to_unknown(page, ledger):
    client, registry = page
    _save(client, {"openai:gpt-5-mini": {"input_per_1m": 9, "output_per_1m": 9},
                   "deepseek:deepseek-chat": {"input_per_1m": 1, "output_per_1m": 1}})
    assert _rows(client)["openai:gpt-5-mini"]["price"]["source"] == "owner"
    assert _charged(registry, "gpt-5-mini", ledger)["cost"] == pytest.approx(18.0)

    _save(client, {"deepseek:deepseek-chat": {"context_window": 64000}})
    rows = _rows(client)
    # The control: the catalog's price, dated, once yours is gone ...
    assert rows["openai:gpt-5-mini"]["price"] == {"input": 0.25, "output": 2.0, "cached_input": 0.025,
                                                   "source": "catalog"}
    assert client.get("/api/settings/model-details").json()["catalog_as_of"]
    # ... and unknown where there is none: the daily dollar limit cannot
    # count it (the page says so).
    assert rows["deepseek:deepseek-chat"]["price"] is None
    assert _charged(registry, "deepseek-chat", ledger)["unpriced"] == 1


def test_the_view_and_the_charge_read_one_price(store):
    """The bug: the owner's price was read from ``models.prices`` by the
    charge and never by Model details. Both now read ``owner_details``;
    a price under the bare model name reaches both, and a cached price is
    never taken from another source beside yours."""
    from kazma_core.model_details import details_for

    store.set(OVERRIDES_KEY, {"deepseek:deepseek-chat": {"context_window": 64000},
                              "deepseek-chat": {"input_per_1m": 0.27, "output_per_1m": 1.1}}, category="models")
    store.set("registry.model_details.deepseek", {"deepseek-chat": {
        "input_per_1m": 5.0, "output_per_1m": 5.0, "cached_input_per_1m": 0.5}}, category="registry")
    known = details_for("deepseek", "deepseek-chat", store=store)
    charged = price_for("deepseek", "https://api.deepseek.com/v1", "deepseek-chat", store=store, details=known)
    assert (known.input_per_1m, known.output_per_1m, known.cached_input_per_1m) == (0.27, 1.1, None)
    assert known.sources["input_per_1m"] == "owner" and known.context_window == 64000
    assert charged == Price(0.27, 1.1, "owner", None)
    # Control: with no price of yours the provider's list is the price, whole.
    store.set(OVERRIDES_KEY, {}, category="models")
    known = details_for("deepseek", "deepseek-chat", store=store)
    assert price_for("deepseek", "https://api.deepseek.com/v1", "deepseek-chat", store=store,
                     details=known) == Price(5.0, 5.0, "provider", 0.5)


def test_a_save_keeps_the_entries_no_row_shows(page):
    """The page sends the whole stored value back: an entry for a model no
    provider serves now (a price kept under its bare name) stays."""
    client, _registry = page
    _save(client, {"retired-model": {"input_per_1m": 2, "output_per_1m": 3}})
    listed = client.get("/api/settings/model-details").json()
    assert "retired-model" in listed["overrides"]
    assert all(r["model"] != "retired-model" for r in listed["models"])


def test_a_half_price_is_refused_whole(page):
    client, _registry = page
    for bad in ({"input_per_1m": 1}, {"output_per_1m": 1}, {"cached_input_per_1m": 0.1},
                {"input_per_1m": 1, "output_per_1m": 1001}, {"input_per_1m": -1, "output_per_1m": 1}):
        answer = client.put("/api/settings/single",
                            json={"key": OVERRIDES_KEY, "value": {"deepseek:deepseek-chat": bad}, "category": "models"})
        assert answer.status_code == 400, bad
    answer = client.put("/api/settings/single", json={
        "key": RETIRED_PRICES_KEY, "value": {"deepseek-chat": {"input": 1, "output": 1}}, "category": "models"})
    assert answer.status_code == 400 and "Model details" in answer.text


# ── the old setting, folded in at boot ──────────────────────────────────


def test_boot_moves_the_old_prices_into_model_details_once(store, caplog):
    store.set(OVERRIDES_KEY, {"deepseek:deepseek-chat": {"context_window": 64000}}, category="models")
    store.set(RETIRED_PRICES_KEY, {"deepseek-chat": {"input": 0.28, "output": 0.42, "cached_input": 0.028},
                                   "deepseek:deepseek-chat": {"input": 0.3, "output": 0.5}}, category="models")
    # The control: before the fold nothing reads the old setting.
    assert price_for("deepseek", "https://api.deepseek.com/v1", "deepseek-chat", store=store) is None
    with caplog.at_level(logging.INFO, logger="kazma_core.config_store"):
        moved = store.fold_retired_model_prices()
    assert sorted(moved) == ["deepseek-chat", "deepseek:deepseek-chat"]
    assert store.get(RETIRED_PRICES_KEY) is None
    assert store.get(OVERRIDES_KEY) == {
        "deepseek:deepseek-chat": {"context_window": 64000, "input_per_1m": 0.3, "output_per_1m": 0.5},
        "deepseek-chat": {"input_per_1m": 0.28, "output_per_1m": 0.42, "cached_input_per_1m": 0.028},
    }
    # The call is priced as the old setting priced it: provider:model first.
    assert price_for("deepseek", "https://api.deepseek.com/v1", "deepseek-chat", store=store) == Price(
        0.3, 0.5, "owner", None)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    # A second boot: nothing left to move, nothing changed.
    held = store.get(OVERRIDES_KEY)
    assert store.fold_retired_model_prices() == []
    assert store.get(OVERRIDES_KEY) == held


def test_boot_runs_the_fold(store, tmp_path):
    store.set(RETIRED_PRICES_KEY, {"m": {"input": 1, "output": 2}}, category="models")
    store.reconcile_from_yaml()
    assert store.get(RETIRED_PRICES_KEY) is None
    assert store.get(OVERRIDES_KEY) == {"m": {"input_per_1m": 1.0, "output_per_1m": 2.0}}


def test_a_price_that_cannot_move_is_said(store, caplog):
    store.set(OVERRIDES_KEY, {"m": {"input_per_1m": 5, "output_per_1m": 5}}, category="models")
    store.set(RETIRED_PRICES_KEY, {"m": {"input": 1, "output": 2}, "half": {"input": 1}}, category="models")
    with caplog.at_level(logging.WARNING, logger="kazma_core.config_store"):
        assert store.fold_retired_model_prices() == []
    warned = " ".join(r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)
    assert "were not moved" in warned and "half" in warned and "m" in warned
    # The price set in Model details (later) stays.
    assert store.get(OVERRIDES_KEY) == {"m": {"input_per_1m": 5.0, "output_per_1m": 5.0}}


def test_the_fold_is_pure_and_idempotent():
    details = {"a": {"tools": True}}
    prices = {"A": {"input": "1", "output": 2}, "b": {"input": 1, "output": 2, "cached_input": ""}}
    once, moved, unmoved = fold_retired_prices(details, prices)
    assert once == {"a": {"tools": True, "input_per_1m": 1.0, "output_per_1m": 2.0},
                    "b": {"input_per_1m": 1.0, "output_per_1m": 2.0}}
    assert (sorted(moved), unmoved) == (["a", "b"], [])
    assert details == {"a": {"tools": True}}, "the caller's value is not changed"
    twice, moved_again, unmoved_again = fold_retired_prices(once, prices)
    assert twice == once and unmoved_again == []


# ── an old settings backup ──────────────────────────────────────────────


def _old_backup(**settings: Any) -> str:
    from kazma_core.settings_restore import BACKUP_MARKER

    return json.dumps({BACKUP_MARKER: 1, "created_at": "2026-12-01T00:00:00+00:00", "settings": settings})


def test_an_old_backup_restores_its_prices_into_model_details(store):
    from kazma_core.settings_restore import restore

    text = _old_backup(**{RETIRED_PRICES_KEY: {"deepseek-chat": {"input": 0.28, "output": 0.42}},
                          OVERRIDES_KEY: {"openai:gpt-5-mini": {"context_window": 400000}}})
    store.set(OVERRIDES_KEY, {"deepseek:deepseek-chat": {"tools": True}}, category="models")
    preview = restore(text, store, dry_run=True)
    assert OVERRIDES_KEY in preview["plan"]["changed"] and RETIRED_PRICES_KEY not in preview["plan"]["changed"]
    assert RETIRED_PRICES_KEY not in preview["plan"]["refused"]
    restore(text, store, expect=preview["plan"]["digest"])
    assert store.get(RETIRED_PRICES_KEY) is None, "the retired key is never written"
    assert store.get(OVERRIDES_KEY) == {
        "deepseek:deepseek-chat": {"tools": True},  # added since the backup: stays
        "openai:gpt-5-mini": {"context_window": 400000},
        "deepseek-chat": {"input_per_1m": 0.28, "output_per_1m": 0.42},
    }
    assert price_for("deepseek", "https://api.deepseek.com/v1", "deepseek-chat", store=store) == Price(
        0.28, 0.42, "owner", None)


def test_an_old_nested_export_restores_its_prices_too(store):
    from kazma_core.settings_restore import restore

    text = json.dumps({"models": {"prices": {"m": {"input": 1, "output": 2}}}})
    restore(text, store)
    assert store.get(OVERRIDES_KEY) == {"m": {"input_per_1m": 1.0, "output_per_1m": 2.0}}
    assert store.get(RETIRED_PRICES_KEY) is None


def test_an_old_backup_price_that_cannot_move_is_listed(store):
    from kazma_core.settings_restore import restore

    text = _old_backup(**{RETIRED_PRICES_KEY: {"half": {"input": 1}, "ok": {"input": 1, "output": 1}}})
    plan = restore(text, store, dry_run=True)["plan"]
    assert "half" in plan["refused"][RETIRED_PRICES_KEY]
    assert OVERRIDES_KEY in plan["changed"]


def test_the_control_without_the_fold_the_backup_price_would_be_refused(store):
    """Without the fold, the restore checks ``models.prices`` like any
    setting, and the check refuses it now: the price would be lost."""
    from kazma_core.settings_restore import _Planner, _current

    _rows, effective, categories = _current(store)
    planner = _Planner(effective, categories, lambda _name: False, None)
    planner.decide(RETIRED_PRICES_KEY, {"m": {"input": 1, "output": 2}})
    assert RETIRED_PRICES_KEY in planner.plan.refused and not planner.plan.writes
