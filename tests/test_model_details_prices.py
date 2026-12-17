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
import re
import uuid
from typing import Any
from unittest.mock import MagicMock

import pytest
from kazma_core.model_details import OVERRIDES_KEY, RETIRED_PRICES_KEY, fold_retired_prices, parse_overrides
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
    """The settings router over a store with cloud providers: DeepSeek (no
    price in Kazma's catalog), OpenAI (gpt-5-mini is in it), and two that
    serve one model, llama-3.3-70b (a bare-name entry applies at both)."""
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
        {"name": "hosta", "base_url": "https://api.host-a.example/v1",
         "api_key": "sk-demo-host-a-key", "models": ["llama-3.3-70b"], "enabled": True},
        {"name": "hostb", "base_url": "https://api.host-b.example/v1",
         "api_key": "sk-demo-host-b-key", "models": ["llama-3.3-70b"], "enabled": True},
    ], category="providers")
    store.batch_set([("registry.active_provider", "deepseek", "registry"),
                     ("registry.active_model", "deepseek-chat", "registry")])
    registry = ModelRegistry(store)
    monkeypatch.setattr("kazma_core.model_registry.get_model_registry", lambda: registry)
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "settings.html").write_text("ok")
    app = FastAPI()
    app.include_router(create_settings_router(MagicMock(), store, Jinja2Templates(directory=str(tmp_path / "templates"))))
    app.state.model_details_store = store
    return TestClient(app), registry


def _store_of(client) -> Any:
    return client.app.state.model_details_store


def _rows(client) -> dict[str, dict[str, Any]]:
    return {r["ref"]: r for r in client.get("/api/settings/model-details").json()["models"]}


def _save(client, value: dict[str, Any]) -> None:
    """The whole stored value, as a restore or the generic settings route
    writes it."""
    answer = client.put("/api/settings/single", json={"key": OVERRIDES_KEY, "value": value, "category": "models"})
    assert answer.status_code == 200, answer.text


def _edit(client, *rows: tuple[str, str, dict[str, Any]], status: int = 200) -> Any:
    """A Model details save: the rows changed, each with only its changed
    fields (``None`` clears one), as the page sends it."""
    answer = client.put("/api/settings/model-details", json={"changes": [
        {"provider": p, "model": m, "values": v} for p, m, v in rows]})
    assert answer.status_code == status, answer.text
    return answer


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

    _edit(client, ("deepseek", "deepseek-chat", {"input_per_1m": 0.28, "output_per_1m": 0.42,
                                                 "cached_input_per_1m": 0.028, "context_window": 128000}))

    row = _rows(client)["deepseek:deepseek-chat"]
    assert row["price"] == {"input": 0.28, "output": 0.42, "cached_input": 0.028, "source": "owner"}
    assert row["override"] == {"input_per_1m": 0.28, "output_per_1m": 0.42, "cached_input_per_1m": 0.028,
                               "context_window": 128000}
    assert row["sources"]["input_per_1m"] == "owner" and row["inherited"] == []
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
    # The page says the day this price was read, which only a catalog price has.
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", rows["openai:gpt-5-mini"]["price_read_on"])
    assert rows["openai:gpt-5-mini"]["price_ended"] == rows["deepseek:deepseek-chat"]["price_read_on"] == ""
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


def test_a_save_changes_only_its_rows_fields_and_keeps_what_was_stored_since(page):
    """2026-12-05 review (L2): the page sent the whole map it had loaded, so
    an entry stored since -- another tab, a restore, a model no row shows --
    was undone. A save now sends the changed fields, merged into what is
    stored when it lands."""
    client, _registry = page
    _rows(client)  # the page loads
    _save(client, {"retired-model": {"input_per_1m": 2, "output_per_1m": 3},
                   "deepseek:deepseek-chat": {"tools": True, "input_per_1m": 1, "output_per_1m": 1}})
    _edit(client, ("deepseek", "deepseek-chat", {"context_window": 64000}))
    assert parse_overrides(_store_of(client).get(OVERRIDES_KEY)) == {
        "retired-model": {"input_per_1m": 2.0, "output_per_1m": 3.0},
        "deepseek:deepseek-chat": {"tools": True, "input_per_1m": 1.0, "output_per_1m": 1.0, "context_window": 64000},
    }


def test_an_inherited_price_can_be_cleared_from_its_row(page, ledger):
    """2026-12-05 review (M2): after the fold the common shape is the old
    details card's ``provider:model`` entry beside the old prices card's
    bare-name price. The row showed the price, but clearing it wrote only
    the ``provider:model`` entry: the bare price stayed, still charged."""
    client, registry = page
    _save(client, {"deepseek:deepseek-chat": {"context_window": 64000},
                   "deepseek-chat": {"input_per_1m": 0.27, "output_per_1m": 1.1}})
    row = _rows(client)["deepseek:deepseek-chat"]
    assert row["price"]["source"] == "owner" and row["inherited"] == sorted(["input_per_1m", "output_per_1m"])
    _edit(client, ("deepseek", "deepseek-chat",
                   {"input_per_1m": None, "output_per_1m": None, "cached_input_per_1m": None}))
    row = _rows(client)["deepseek:deepseek-chat"]
    assert row["price"] is None and row["override"] == {"context_window": 64000}
    assert parse_overrides(_store_of(client).get(OVERRIDES_KEY)) == {"deepseek:deepseek-chat": {"context_window": 64000}}
    assert _charged(registry, "deepseek-chat", ledger)["unpriced"] == 1
    # Clearing every field leaves nothing behind either.
    _edit(client, ("deepseek", "deepseek-chat", {"context_window": None}))
    assert parse_overrides(_store_of(client).get(OVERRIDES_KEY)) == {}


def test_two_rows_sharing_a_bare_entry_edited_in_one_save(page):
    """2026-12-05 review (M3): two providers' rows of one model both showed
    the bare entry; edited in one save, the second row's stale copy wrote
    the first one's new price back. Each row now changes only its own."""
    client, _registry = page
    _save(client, {"llama-3.3-70b": {"input_per_1m": 1, "output_per_1m": 1, "tools": True}})
    _edit(client, ("hosta", "llama-3.3-70b", {"input_per_1m": 2, "output_per_1m": 2, "cached_input_per_1m": None}),
          ("hostb", "llama-3.3-70b", {"context_window": 8192}))
    rows = _rows(client)
    assert rows["hosta:llama-3.3-70b"]["price"]["input"] == 2.0
    assert rows["hostb:llama-3.3-70b"]["price"]["input"] == 1.0
    assert rows["hostb:llama-3.3-70b"]["override"] == {"input_per_1m": 1.0, "output_per_1m": 1.0, "tools": True,
                                                         "context_window": 8192}
    assert rows["hosta:llama-3.3-70b"]["override"]["tools"] is True, "the other values stay the row's"


def test_more_models_than_a_save_may_add_still_saves_a_change(page):
    """A fold of the old prices may pass the 500 models a save may hold
    (2026-12-05 review, L4): every save was then refused, with no way to
    remove an entry the page does not show. A change saves; adding a model
    past the cap is refused."""
    client, _registry = page
    from kazma_core.settings_validation import MAX_OWNER_PRICES

    many = {f"old-{i}": {"input_per_1m": 1, "output_per_1m": 1} for i in range(MAX_OWNER_PRICES)}
    _store_of(client).set(OVERRIDES_KEY, {**many, "deepseek:deepseek-chat": {"tools": True}}, category="models")
    _edit(client, ("deepseek", "deepseek-chat", {"context_window": 64000}))
    _edit(client, ("openai", "gpt-5-mini", {"tools": True}), status=400)


def test_the_page_prices_with_the_address_the_client_is_built_with(page, monkeypatch):
    """2026-12-05 review (L3): the page priced with the row's stored address,
    the registry with the address it resolves. They now agree."""
    client, registry = page
    real = registry.resolve_provider_credentials

    def resolved(name: str) -> tuple[str, str]:
        url, key = real(name)
        return ("http://127.0.0.1:11434/v1", key) if name == "deepseek" else (url, key)

    monkeypatch.setattr(registry, "resolve_provider_credentials", resolved)
    assert _rows(client)["deepseek:deepseek-chat"]["price"]["source"] == "local"
    assert _rows(client)["openai:gpt-5-mini"]["price"]["source"] == "catalog"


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


def test_a_restore_keeps_a_price_whole(store):
    """2026-12-05 review (M1): the restore merged ``models.details`` field
    by field, so a backup's input and output landed beside the install's
    cached price -- a price made of two. A backup entry with a price now
    replaces the install's whole price; its other fields merge as before."""
    from kazma_core.settings_restore import restore

    store.set(OVERRIDES_KEY, {"deepseek-chat": {"input_per_1m": 0.28, "output_per_1m": 0.42,
                                                "cached_input_per_1m": 0.028, "tools": True}}, category="models")
    restore(_old_backup(**{RETIRED_PRICES_KEY: {"deepseek-chat": {"input": 5, "output": 6}}}), store)
    assert store.get(OVERRIDES_KEY) == {"deepseek-chat": {"input_per_1m": 5.0, "output_per_1m": 6.0, "tools": True}}
    assert price_for("deepseek", "https://api.deepseek.com/v1", "deepseek-chat", store=store) == Price(
        5.0, 6.0, "owner", None)
    # A backup of today's shape, the same.
    store.set(OVERRIDES_KEY, {"m": {"input_per_1m": 1, "output_per_1m": 2, "cached_input_per_1m": 0.1}},
              category="models")
    restore(_old_backup(**{OVERRIDES_KEY: {"m": {"input_per_1m": 5, "output_per_1m": 6}}}), store)
    assert store.get(OVERRIDES_KEY) == {"m": {"input_per_1m": 5.0, "output_per_1m": 6.0}}
    # The control: a backup entry with no price leaves the install's price.
    store.set(OVERRIDES_KEY, {"m": {"input_per_1m": 1, "output_per_1m": 2, "cached_input_per_1m": 0.1}},
              category="models")
    restore(_old_backup(**{OVERRIDES_KEY: {"m": {"tools": False}}}), store)
    assert store.get(OVERRIDES_KEY) == {"m": {"input_per_1m": 1.0, "output_per_1m": 2.0,
                                              "cached_input_per_1m": 0.1, "tools": False}}


def test_merging_provider_rows_keeps_the_merged_rows_price(store):
    """2026-12-05 review (L1): merging deepseek-2 (a price) into deepseek (a
    context window only) copied an entry only when the kept row had none,
    so the price was lost with the merged row. Field by field now; the kept
    row's own values, and its own price, win."""
    from types import SimpleNamespace

    from kazma_core.provider_setup import _copy_settings

    registry = SimpleNamespace(config_store=store)
    store.set(OVERRIDES_KEY, {"deepseek:deepseek-chat": {"context_window": 64000},
                              "deepseek-2:deepseek-chat": {"input_per_1m": 0.28, "output_per_1m": 0.42,
                                                           "context_window": 32000},
                              "deepseek:deepseek-reasoner": {"input_per_1m": 1, "output_per_1m": 2},
                              "deepseek-2:deepseek-reasoner": {"input_per_1m": 9, "output_per_1m": 9,
                                                               "cached_input_per_1m": 0.9}}, category="models")
    _copy_settings(registry, ["deepseek-2"], "deepseek", drop=True)
    assert store.get(OVERRIDES_KEY) == {
        "deepseek:deepseek-chat": {"context_window": 64000, "input_per_1m": 0.28, "output_per_1m": 0.42},
        "deepseek:deepseek-reasoner": {"input_per_1m": 1, "output_per_1m": 2},
    }


def test_an_unreadable_old_row_does_not_stop_the_start(store, caplog):
    """2026-12-05 review (L4): a double-encoded ``models.prices`` that starts
    like a mapping and is not one raised out of ``reconcile_from_yaml`` and
    stopped the start. It stays, said in a WARNING."""
    store.set(RETIRED_PRICES_KEY, "{not a mapping", category="models")
    with caplog.at_level(logging.WARNING, logger="kazma_core.config_store"):
        store.reconcile_from_yaml()
    assert store.get(RETIRED_PRICES_KEY) == "{not a mapping"
    assert any("not readable" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)


def test_a_fold_past_the_cap_keeps_every_price_and_says_so(store, caplog):
    from kazma_core.settings_validation import MAX_OWNER_PRICES

    store.set(OVERRIDES_KEY, {f"d-{i}": {"tools": True} for i in range(MAX_OWNER_PRICES)}, category="models")
    store.set(RETIRED_PRICES_KEY, {"extra": {"input": 1, "output": 2}}, category="models")
    with caplog.at_level(logging.WARNING, logger="kazma_core.config_store"):
        assert store.fold_retired_model_prices() == ["extra"]
    assert len(store.get(OVERRIDES_KEY)) == MAX_OWNER_PRICES + 1
    assert any("more than the" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)


# ── a dated id the client prices from its own table (2026-12-06) ────────


def test_a_dated_anthropic_id_shows_the_price_the_client_charges(store, monkeypatch):
    """The bug: Anthropic's client charged ``claude-sonnet-4-20250514`` from
    its own table ($3 / $15) while Model details found no exact catalog id
    and said "Not known". Both now read one table."""
    from kazma_core.anthropic_llm import AnthropicProvider
    from kazma_core.llm_provider import LLMConfig
    from kazma_core.model_details import details_for

    model = "claude-sonnet-4-20250514"
    known = details_for("anthropic", model, preset="anthropic", store=store)
    shown = price_for("anthropic", "https://api.anthropic.com/v1", model, store=store, details=known)
    assert shown == Price(3.0, 15.0, "catalog", None)
    client = AnthropicProvider(LLMConfig(api_key="k", model=model))
    charged = client._anthropic_cost(model, {"input_tokens": M, "output_tokens": M})
    assert charged == (pytest.approx(shown.input_per_1m + shown.output_per_1m), True)
    # A dated id of a catalogued model (vision, tools and price), and the
    # control: a newer version is never priced as the older one, here in a
    # list that does not name it.
    dated = details_for("anthropic", "claude-sonnet-4-5-20250929", preset="anthropic", store=store)
    assert (dated.input_per_1m, dated.vision) == (3.0, True)
    from kazma_core import model_details

    older = {name: row for name, row in model_details.CATALOG["anthropic"].items() if name != "claude-opus-4-5"}
    assert older["claude-opus-4"]["input_per_1m"] == 15.0
    monkeypatch.setattr(model_details, "CATALOG", {"anthropic": older})
    assert details_for("anthropic", "claude-opus-4-5", preset="anthropic", store=store).input_per_1m is None


def test_a_bedrock_id_shows_the_price_the_client_charges(store):
    from kazma_core.model_details import details_for

    model = "us.anthropic.claude-3-5-sonnet-20240620-v1:0"
    known = details_for("bedrock", model, preset="bedrock", store=store)
    assert price_for("bedrock", "", model, store=store, details=known) == Price(3.0, 15.0, "catalog", None)
    # The control: a row speaking OpenAI's format (a router) is priced by its
    # own list, never by Anthropic's table.
    assert details_for("openrouter", "claude-3-5-sonnet-20240620", preset="openrouter",
                       store=store).input_per_1m is None


def test_every_client_table_price_reaches_model_details(store, monkeypatch):
    """The class: every entry of every client's own table, plain and dated,
    is the price Model details shows for a row of that wire format -- read
    from the clients' tables themselves, so a table added later is covered."""
    from kazma_core import anthropic_llm, bedrock_llm, model_details
    from kazma_core.model_prices import VENDOR_TABLES, table_price
    from kazma_core.providers import capabilities

    clients = {"anthropic": anthropic_llm._MODEL_COSTS, "bedrock": bedrock_llm._MODEL_COSTS}
    assert set(clients) == set(VENDOR_TABLES)
    checked = 0
    for style, table in clients.items():
        assert table is VENDOR_TABLES[style], f"{style}'s client keeps a second copy of its prices"
        assert capabilities(style)["api_style"] == style
        for name, price in table.items():
            for model in (name, f"{name}-20250101"):
                known = model_details.details_for(style, model, preset=style, store=store)
                shown = price_for(style, "https://cloud.example/v1", model, store=store, details=known)
                assert shown is not None and (shown.input_per_1m, shown.output_per_1m) == price == table_price(
                    table, model), (style, model)
                checked += 1
    assert checked >= 2 * sum(len(t) for t in VENDOR_TABLES.values())
    # Negative control: the catalog lookup as it was (exact ids only) shows
    # "Not known" for a dated id the client prices.
    monkeypatch.setattr(model_details, "_catalog", lambda preset, model: dict(
        (model_details.CATALOG.get(preset) or {}).get(model) or {}))
    old = model_details.details_for("anthropic", "claude-sonnet-4-20250514", preset="anthropic", store=store)
    assert price_for("anthropic", "https://cloud.example/v1", "claude-sonnet-4-20250514",
                     store=store, details=old) is None
