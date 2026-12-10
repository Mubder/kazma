"""A listing or a clear of the chats' checkpoints that names no space (S1-02, S4-01 step 6 review).

With Spaces enforced, a listing or a clear that names no thread used to take
the owner's saver whenever nothing was bound: on SQLite an unbound clear of
every chat emptied the owner's file and a start's scan of cut turns read the
owner's file alone, so a member's cut turn was never found; on Postgres with
the lock not armed an unbound listing read every space's threads. Now:

* ``row_work.listing_space`` is the one answer: the door said (a declared
  space, the bound scope, or the install's), else the bound tenant; nothing
  said raises ``NoSpaceBound`` (``spaces.preconditions.PROBES`` asks it);
* the store's listing, its list for the Dashboard and its clear of every
  chat refuse work that names nothing;
* the install's door lists every space's file on SQLite (a start's scan), not
  the owner's alone; the Dashboard's list and its clear stay a space's act.

An install that does not enforce Spaces is unchanged (the control).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

SPACE = "sp-listing-a"
OWNER_THREAD = "t-listing-owner"
MEMBER_THREAD = "t-listing-member"


def _config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}


async def _put(manager: Any, thread_id: str) -> None:
    from langgraph.checkpoint.base import empty_checkpoint

    await manager.aput(_config(thread_id), empty_checkpoint(), {"source": "input", "step": 0, "parents": {}}, {})


async def _listed(manager: Any) -> list[str]:
    return sorted({item.config["configurable"]["thread_id"] async for item in manager.alist(None)})


@pytest.fixture
def stores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Spaces enforced; the owner's file and space SPACE's own under this
    test's folder; one checkpoint in each, the member's thread recorded as
    its space's."""
    from kazma_core import paths
    from kazma_core.spaces import identity, scope, threads

    from tests._as_request import not_armed

    not_armed(monkeypatch)
    monkeypatch.setattr(paths, "space_checkpoints_db", lambda space: tmp_path / f"checkpoints_{space}.db")
    registry = {"accounts": {scope.OWNER_ACCOUNT_ID: {"id": scope.OWNER_ACCOUNT_ID, "name": "owner"}},
                "spaces": {scope.OWNER_SPACE_ID: {}, SPACE: {}}, "links": []}
    monkeypatch.setattr(identity, "read_registry", lambda: registry)
    monkeypatch.setattr(threads, "thread_home",
                        lambda thread_id: SPACE if thread_id == MEMBER_THREAD else scope.OWNER_SPACE_ID)
    monkeypatch.setattr(threads, "recorded_home",
                        lambda thread_id: (SPACE, True) if thread_id == MEMBER_THREAD
                        else (scope.OWNER_SPACE_ID, False))
    monkeypatch.setattr(threads, "known_space", lambda _thread_id: None)
    scope.set_enforced(True)
    try:
        yield tmp_path
    finally:
        scope.set_enforced(False)


def _manager(path: Path) -> Any:
    from kazma_gateway.stores.checkpoint import create_checkpoint_manager

    return create_checkpoint_manager(str(path / "checkpoints.db"), backend="sqlite")


def test_work_that_names_no_space_lists_and_clears_nothing(stores: Path) -> None:
    """The review: an unbound clear of every chat emptied the owner's file,
    an unbound listing read it. Now each refuses before reading."""
    from kazma_core.spaces.scope import NoSpaceBound

    async def run() -> None:
        manager = await _manager(stores)
        try:
            await _put(manager, OWNER_THREAD)
            await _put(manager, MEMBER_THREAD)
            with pytest.raises(NoSpaceBound):
                await manager.list_checkpoints()
            with pytest.raises(NoSpaceBound):
                await manager.adelete_all_threads()
            with pytest.raises(NoSpaceBound):
                await _listed(manager)
            from kazma_core.spaces.row_work import install_statements

            with install_statements("a test: the owner's chats are still there"):
                assert OWNER_THREAD in await _listed(manager), "nothing was cleared"
        finally:
            await manager.close()

    asyncio.run(run())


def test_the_installs_listing_reads_every_spaces_file(stores: Path) -> None:
    """A start's scan of cut turns lists under the install's door: every
    space's checkpoints, the member's file too. A space's door lists its
    own; the Dashboard's list and its clear stay a space's act."""
    from kazma_core.spaces.row_work import install_statements, statements_of
    from kazma_core.spaces.scope import OWNER_SPACE_ID, NoSpaceBound

    async def run() -> None:
        manager = await _manager(stores)
        try:
            await _put(manager, OWNER_THREAD)
            await _put(manager, MEMBER_THREAD)
            with install_statements("a test: a start's scan of every chat"):
                assert await _listed(manager) == sorted([OWNER_THREAD, MEMBER_THREAD])
                with pytest.raises(NoSpaceBound):
                    await manager.list_checkpoints()
                with pytest.raises(NoSpaceBound):
                    await manager.adelete_all_threads()
            with statements_of(SPACE):
                assert await _listed(manager) == [MEMBER_THREAD]
                assert [row["thread_id"] for row in await manager.list_checkpoints()] == [MEMBER_THREAD]
            with statements_of(OWNER_SPACE_ID):
                assert await _listed(manager) == [OWNER_THREAD]
        finally:
            await manager.close()

    asyncio.run(run())


def test_control_not_enforced_an_unbound_listing_reads_the_owners_file(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """Spaces off: exactly as before -- nothing refused, the owner's file."""
    from tests._as_request import not_armed

    not_armed(monkeypatch)

    async def run() -> None:
        manager = await _manager(tmp_path)
        try:
            await _put(manager, OWNER_THREAD)
            assert await _listed(manager) == [OWNER_THREAD]
            assert [row["thread_id"] for row in await manager.list_checkpoints()] == [OWNER_THREAD]
        finally:
            await manager.close()

    asyncio.run(run())


def test_the_listing_probe_refuses_with_nothing_bound() -> None:
    """``row_work.listing_space`` is among the functions the precondition
    ``unbound_work`` calls with nothing bound: it refuses. Control: with the
    install's door said, it answers (every space, as None)."""
    from kazma_core.spaces import preconditions
    from kazma_core.spaces.row_work import install_statements, listing_space

    probes = dict(preconditions.PROBES)
    probe = next(p for what, p in probes.items() if "listing_space" in what)
    assert preconditions._answers_with_nothing_bound(probe) is None
    with install_statements("a test: the install's listing"):
        assert listing_space() is None
