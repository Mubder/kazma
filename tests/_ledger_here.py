"""The task ledger store kept in a test's own folder, and the process's put
back exactly as it was.

A test that replaces ``kazma_core.paths.data_dir`` with its own folder and
runs a turn made the process's ledger store there whenever it was the first
to ask for it, and left the store answering from that folder: the folder
check in ``conftest.py`` failed it. Which test asked first depended on the
order a CI shard's process ran its files in, and a test that ended with
``reset_ledger_store()`` made the next one find the folder again (2026-12).
:func:`ledger_store_in` pins the store to the test's folder with
``monkeypatch``, so nothing of it is left after the test.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def ledger_store_in(folder: Path | str, monkeypatch: Any) -> Any:
    """The process's ledger store, pinned to *folder* for this test."""
    from kazma_core.agent import task_ledger

    store = task_ledger.TaskLedgerStore(Path(folder) / "task_ledgers.db")
    monkeypatch.setattr(task_ledger, "_store", store)
    monkeypatch.setattr(task_ledger, "_store_pinned", True)
    monkeypatch.setattr(task_ledger, "_store_named", task_ledger._store_named)
    return store
