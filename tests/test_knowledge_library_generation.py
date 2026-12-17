"""A late writer, cleanup or repair touches only the library it was for.

A library deleted and made again under the same id is another generation.
Its copies outside knowledge.db -- the meaning vectors and the fetched
pages -- carry no generation in their names, so a repair that decided "no
library, drop the collection" and then dropped it after a new library had
written into it erased the new library's vectors or its whole folder; a
removal acknowledged late cleared a newer delete's debt; a fetched copy
that could not be unlinked was taken for a delete in flight and its debt
cleared with the file still there; a page fetched for a deleted library
made it again, or landed in its successor; and a single-page add whose
address redirected took a page out of the library made again meanwhile.

Now every write of a copy happens under the library's copies lock while
the library is still the generation it was admitted for, every removal
removes only what the library existing at that moment does not hold, an
owed removal is cleared only by the removal it names, and a page add's
generation is the one its library had when it was admitted.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from kazma_core.stores import knowledge_index as ki
from kazma_core.stores import knowledge_ingest, knowledge_lifecycle
from kazma_core.web_acquire import dns_worker

from tests.test_knowledge_every_copy import PAGE, URL, _add_page, _client, _folder, fresh_sweep, kb  # noqa: F401
from tests.test_knowledge_meaning_search import _Client

NEW_PAGE = PAGE.replace("Zephyrine", "Hyacinth")


def _age_every_debt(kb, hours: float = 2.0) -> None:
    """The debts as a pass long after they were recorded sees them."""
    then = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
    kb.store._get_conn().execute("UPDATE knowledge_removals_due SET since = ?", (then,))


# ── a repair that removes while a library is made again ──────────────────


@pytest.mark.parametrize("copy", ["vectors", "fetched_pages"])
def test_a_repair_never_removes_what_a_library_made_again_meanwhile_holds(kb, monkeypatch, copy):
    _add_page(kb)
    held = PermissionError("a file in the folder is open in another program")
    with monkeypatch.context() as failing:  # the delete leaves the copy, owed
        if copy == "vectors":
            failing.setattr(_Client, "delete_collection", lambda self, name: (_ for _ in ()).throw(held))
        else:
            failing.setattr(shutil, "rmtree", lambda *a, **k: (_ for _ in ()).throw(held))
        assert knowledge_lifecycle.delete_library("docs")["pending"] == [copy]

    # The repair pauses right after it read which library exists (none):
    # its removal is decided, and not yet done.
    gate = {"seen": threading.Event(), "go": threading.Event()}
    real_generation = kb.store.library_generation

    def generation(library_id):
        found = real_generation(library_id)
        if threading.current_thread().name == "repair" and not gate["seen"].is_set():
            gate["seen"].set()
            assert gate["go"].wait(10), "the test never let the repair go on"
        return found

    monkeypatch.setattr(kb.store, "library_generation", generation)
    errors: list[BaseException] = []

    def run(name, target):
        def body():
            try:
                target()
            except BaseException as exc:  # noqa: BLE001 -- said by the test below
                errors.append(exc)
        thread = threading.Thread(target=body, name=name, daemon=True)
        thread.start()
        return thread

    repair = run("repair", lambda: knowledge_lifecycle.finish_owed_removals(kb.index))
    try:
        assert gate["seen"].wait(10), "the repair never reached its removal"
        # The removal is decided; the library is made again and a page added.
        adding = run("adding", lambda: _add_page(kb, url=URL + "/new", text=NEW_PAGE))
        deadline = time.monotonic() + 10
        while kb.store.count_chunks("docs") == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        adding.join(0.5)  # done, or waiting for the removal to finish
    finally:
        gate["go"].set()
    repair.join(10)
    adding.join(10)
    assert not errors, errors
    assert not repair.is_alive() and not adding.is_alive()

    assert kb.store.fts_search("hyacinth", "docs")
    if copy == "vectors":
        rows = _client().collections.get("kazma_kb_docs")
        assert rows is not None and rows.rows, "the new library's vectors were removed"
        assert kb.index.search_sync("hyacinth gateway", "docs")
    else:
        kept = knowledge_ingest._provenance_file("docs", URL + "/new")
        assert kept.exists(), "the new library's fetched page was removed"
    assert kb.store.removals_owed() == []


# ── an acknowledgement clears only the removal it names ──────────────────


def test_a_late_acknowledgement_never_clears_a_newer_deletes_debt(kb, monkeypatch):
    _add_page(kb)
    with monkeypatch.context() as failing:
        failing.setattr(_Client, "delete_collection", lambda self, name: (_ for _ in ()).throw(RuntimeError("held")))
        assert knowledge_lifecycle.delete_library("docs")["pending"] == ["vectors"]
    first = kb.store.removals_owed("docs")[0]["generation"]
    kb.store._get_conn().execute("UPDATE knowledge_removals_due SET attempts = 3, error = 'held'")
    real_done = kb.store.removal_done

    def newer_delete_first(*args, **kwargs):
        # The removal succeeded; before it is acknowledged the library is
        # made again, written into, and deleted again -- that drop fails.
        monkeypatch.setattr(kb.store, "removal_done", real_done)
        _add_page(kb)
        with monkeypatch.context() as failing:
            failing.setattr(_Client, "delete_collection",
                            lambda self, name: (_ for _ in ()).throw(RuntimeError("busy")))
            assert knowledge_lifecycle.delete_library("docs")["complete"] is False
        newer = kb.store.removals_owed("docs")
        assert [row["generation"] for row in newer] != [first]
        assert newer[0]["attempts"] == 0 and newer[0]["error"] == "", "a new delete starts its own count"
        return real_done(*args, **kwargs)

    monkeypatch.setattr(kb.store, "removal_done", newer_delete_first)
    knowledge_lifecycle.finish_owed_removals(kb.index)
    assert "kazma_kb_docs" in _client().collections
    assert [row["copy"] for row in kb.store.removals_owed("docs")] == ["vectors"], \
        "the newer delete's collection is still there, and still owed"

    # The control: the next pass removes it and clears what it removed.
    knowledge_lifecycle.finish_owed_removals(kb.index)
    assert "kazma_kb_docs" not in _client().collections and kb.store.removals_owed() == []


def test_a_delete_owes_again_what_it_could_not_remove_after_a_pass_cleared_its_debt(kb, monkeypatch):
    """A pass that runs between a delete recording its debt and removing the
    rows finds the library whole and nothing of it stale; the delete's own
    failure after that is owed again, never lost."""
    _add_page(kb)
    real_delete = kb.store.delete_library

    def pass_first(library_id):
        knowledge_lifecycle.finish_owed_removals(kb.index)
        return real_delete(library_id)

    monkeypatch.setattr(kb.store, "delete_library", pass_first)
    monkeypatch.setattr(_Client, "delete_collection", lambda self, name: (_ for _ in ()).throw(RuntimeError("held")))
    outcome = knowledge_lifecycle.delete_library("docs")
    assert outcome["complete"] is False and outcome["pending"] == ["vectors"]
    assert [row["copy"] for row in kb.store.removals_owed("docs")] == ["vectors"]


def test_a_library_still_there_keeps_its_copies_when_its_own_debt_is_paid(kb):
    """A debt recorded for the library that still exists (a delete whose
    process died before its rows went) removes nothing the library holds."""
    _add_page(kb)
    made = kb.store.library_generation("docs")
    kb.store.owe_removal("docs", "fetched_pages", made)
    kb.store.owe_removal("docs", "vectors", made)
    assert knowledge_lifecycle.finish_owed_removals(kb.index) == {"finished": 2, "owed": []}
    assert any(_folder(kb).iterdir()) and _client().collections["kazma_kb_docs"].rows
    assert kb.index.search_sync("zephyrine gateway", "docs")


# ── a fetched copy that could not be unlinked ────────────────────────────


def _deny_unlink(monkeypatch, file: Path) -> None:
    real_path, real_os = Path.unlink, os.unlink

    def path_unlink(self, *a, **k):
        if Path(self) == file:
            raise PermissionError("open in another program")
        return real_path(self, *a, **k)

    def os_unlink(path, *a, **k):
        if Path(path) == file:
            raise PermissionError("open in another program")
        return real_os(path, *a, **k)

    monkeypatch.setattr(type(file), "unlink", path_unlink)
    monkeypatch.setattr(os, "unlink", os_unlink)


def test_a_fetched_copy_that_could_not_be_deleted_stays_owed_until_it_is_gone(kb, monkeypatch):
    _add_page(kb)
    _add_page(kb, url=URL + "/moved")  # its text is held under another address now
    assert kb.index.retire_page("docs", URL, keeper=URL + "/moved")["outcome"] == "retired"
    file = knowledge_ingest._provenance_file("docs", URL)
    with monkeypatch.context() as held:
        _deny_unlink(held, file)
        knowledge_ingest._drop_provenance("docs", URL, kb.store)
        assert file.exists() and [r["copy"] for r in kb.store.removals_owed("docs")] == ["fetched_pages"]
        _age_every_debt(kb)  # long past any delete that could still be running
        ki.run_repair_sweep(time_budget_s=30)
        assert file.exists()
        assert kb.store.removals_owed("docs"), "the copy is still there: its removal is still owed"
    ki.run_repair_sweep(time_budget_s=30)
    assert not file.exists() and kb.store.removals_owed() == []


def test_a_copy_the_library_holds_again_is_never_unlinked_as_stale(kb):
    """The other side: a page stored again since its copy was owed keeps it."""
    _add_page(kb)
    kb.store.owe_removal("docs", "fetched_pages", kb.store.library_generation("docs"))
    _age_every_debt(kb)
    ki.run_repair_sweep(time_budget_s=30)
    assert knowledge_ingest._provenance_file("docs", URL).exists()
    assert kb.store.removals_owed() == []


# ── a page's old address goes only while its text is held elsewhere ─────


def test_an_old_address_stays_while_the_page_that_should_hold_its_text_is_missing(kb):
    _add_page(kb)
    answer = kb.index.retire_page("docs", URL, keeper=URL + "/moved")  # never stored there
    assert answer == {"outcome": "keeper_missing", "retired_ids": []}
    assert kb.store.list_source_urls("docs") == [URL] and kb.store.fts_search("zephyrine", "docs")
    # The control: once the library holds the keeper, the old address goes.
    _add_page(kb, url=URL + "/moved")
    assert kb.index.retire_page("docs", URL, keeper=URL + "/moved")["outcome"] == "retired"
    assert kb.store.list_source_urls("docs") == [URL + "/moved"]


# ── a page add keeps to the library it was admitted for ─────────────────


@pytest.fixture()
def offline(monkeypatch):
    monkeypatch.setattr(dns_worker, "validate_public_url", AsyncMock(return_value=()))
    token = knowledge_ingest._OBSERVED_URL.set(None)
    yield
    knowledge_ingest._OBSERVED_URL.reset(token)


def _fetch(monkeypatch, *, during=None, lands_on: str | None = None, text: str = PAGE) -> None:
    async def fetched(url, **kwargs):
        if during is not None:
            await asyncio.to_thread(during)
        knowledge_ingest._OBSERVED_URL.set(lands_on)
        return text, "ok", ""

    monkeypatch.setattr(knowledge_ingest, "_extract_page", fetched)


@pytest.mark.parametrize("made_again", [False, True], ids=["deleted", "made-again"])
async def test_a_page_fetched_while_its_library_is_deleted_lands_nowhere(kb, monkeypatch, offline, made_again):
    _add_page(kb)

    def delete_during_the_fetch():
        knowledge_lifecycle.delete_library("docs")
        if made_again:
            kb.store.create_library("docs", "Docs again")

    _fetch(monkeypatch, during=delete_during_the_fetch, text=PAGE + "\nOutdatedpayload came late.\n")
    result = await knowledge_ingest.ingest_url("docs", URL)
    assert result.pages_fetched == 0 and result.pages_failed == 1
    assert any("deleted" in error for error in result.errors), result.errors
    if made_again:
        assert kb.store.count_chunks("docs") == 0 and not kb.store.fts_search("outdatedpayload", "docs")
        assert not _folder(kb).exists() or not any(_folder(kb).iterdir())
    else:
        assert kb.store.get_library("docs") is None, "the add made the deleted library again"
        assert not _folder(kb).exists()


async def test_an_add_with_nothing_in_the_way_stores_its_page(kb, monkeypatch, offline):
    """The control: the same add, its library left alone, is stored."""
    _add_page(kb)
    _fetch(monkeypatch, text=PAGE + "\nOutdatedpayload came late.\n")
    result = await knowledge_ingest.ingest_url("docs", URL)
    assert result.pages_fetched == 1 and kb.store.fts_search("outdatedpayload", "docs")


async def test_a_late_redirect_cleanup_never_takes_a_page_from_a_library_made_again(kb, monkeypatch, offline):
    _add_page(kb)  # the library holds the page at its old address
    _fetch(monkeypatch, lands_on=URL + "/moved")
    real_store = knowledge_ingest._store_page

    def stored_then_made_again(*args, **kwargs):
        out = real_store(*args, **kwargs)
        monkeypatch.setattr(knowledge_ingest, "_store_page", real_store)
        assert knowledge_lifecycle.delete_library("docs")["complete"]
        _add_page(kb, url=URL, text=PAGE.replace("Zephyrine", "Larkspur"))  # the new library's own page
        return out

    monkeypatch.setattr(knowledge_ingest, "_store_page", stored_then_made_again)
    result = await knowledge_ingest.ingest_url("docs", URL)
    assert kb.store.fts_search("larkspur", "docs"), "the new library's page was taken out"
    assert kb.store.list_source_urls("docs") == [URL]
    assert knowledge_ingest._provenance_file("docs", URL).exists()
    assert result.pages_fetched == 0 and any("deleted" in error for error in result.errors), result.errors


async def test_a_redirect_with_nothing_in_the_way_retires_the_old_address(kb, monkeypatch, offline):
    """The control: the old address's text leaves once the page is held where it landed."""
    _add_page(kb)
    _fetch(monkeypatch, lands_on=URL + "/moved")
    result = await knowledge_ingest.ingest_url("docs", URL)
    assert result.pages_fetched == 1 and not result.errors
    assert kb.store.list_source_urls("docs") == [URL + "/moved"]
    assert not knowledge_ingest._provenance_file("docs", URL).exists()
