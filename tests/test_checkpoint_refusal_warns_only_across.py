"""A refused checkpoint read warns only when it reached another space's chat
(the many-spaces soak S4-09, finding 2).

Once Spaces is enforced, ``CheckpointManager._opened`` refuses a read of a
thread whose home is another space: it reads as a thread with no checkpoints,
and it said so as a WARNING. A member's NEW chat has no record until its first
turn records it, and a thread with no record is the owner's (from before
Spaces, decision N19), so the reads its request makes before that turn (the
card checks, the turn's messages) were refused too, with the same WARNING:
556 of them in a 28-minute soak, on every first turn of every member's chat,
and the real ones drowned among them.

Now a refused read of a thread with no record and no state at its home says
nothing (it read nothing either way), and the two real crossings still warn:
a thread recorded in another space, and the owner's chat from before Spaces
that holds checkpoints. Negative control: the old rule (every refused read
warns) is the false alarm again.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from kazma_core.spaces import scope, threads
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID

from tests import _tt_graph as tt
from tests._space_matrix import Matrix

_LOGGER = "kazma_gateway.stores.checkpoint"
_REFUSED = "was refused: it is another space's"


@pytest.fixture
def matrix(monkeypatch) -> Iterator[Matrix]:
    monkeypatch.delenv("KAZMA_PRODUCTION", raising=False)
    with Matrix() as made:
        yield made


@pytest.fixture
def enforced(monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", True)


def _config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}


async def _write(manager: Any, thread_id: str) -> None:
    from langgraph.checkpoint.base import empty_checkpoint

    await manager.aput(_config(thread_id), empty_checkpoint(), {"source": "input", "step": 0, "writes": {}}, {})


def _read_as(matrix: Matrix, tmp_path: Path, thread_id: str, *, who: str = "a",
             before: Any = None) -> Any:
    """What *who* reads of *thread_id* through the product's checkpoint
    store (``aget_tuple``, then ``aget``), after *before* wrote what it
    writes."""
    from kazma_gateway.stores.checkpoint import create_checkpoint_manager

    async def run() -> Any:
        manager = await create_checkpoint_manager(str(tmp_path / "checkpoints.db"))
        try:
            if before is not None:
                await before(manager)
            with matrix.as_a() if who == "a" else matrix.as_b():
                found = await manager.aget_tuple(_config(thread_id))
                again = await manager.aget(_config(thread_id))
            return found, again
        finally:
            await manager.close()

    return tt.run(run())


def _warned(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records
            if r.name == _LOGGER and r.levelname == "WARNING" and _REFUSED in r.getMessage()]


def test_a_members_new_chat_reads_as_empty_and_says_nothing(matrix, enforced, tmp_path, caplog) -> None:
    """The soak's false alarm: the first turn's reads of a chat no turn has
    recorded yet."""
    new_chat = "t-new-chat-of-a"
    assert threads.record_of(new_chat) is None
    with caplog.at_level("DEBUG", logger=_LOGGER):
        found, again = _read_as(matrix, tmp_path, new_chat)
    assert found is None and again is None
    assert _warned(caplog) == []


def test_once_its_first_turn_records_it_the_chat_is_read_in_its_space(matrix, enforced, tmp_path,
                                                                     caplog) -> None:
    chat = "t-recorded-chat-of-a"
    threads.record_thread(chat, Matrix.SPACE_A, matrix.account_a)

    async def write(manager: Any) -> None:
        with matrix.as_a():
            await _write(manager, chat)

    with caplog.at_level("WARNING", logger=_LOGGER):
        found, _again = _read_as(matrix, tmp_path, chat, before=write)
    assert found is not None
    assert _warned(caplog) == []


def test_a_read_of_another_spaces_recorded_chat_still_warns(matrix, enforced, tmp_path, caplog) -> None:
    theirs = "t-recorded-chat-of-b"
    threads.record_thread(theirs, Matrix.SPACE_B, matrix.account_b)

    async def write(manager: Any) -> None:
        with matrix.as_b():
            await _write(manager, theirs)

    with caplog.at_level("WARNING", logger=_LOGGER):
        found, again = _read_as(matrix, tmp_path, theirs, before=write)
    assert found is None and again is None
    assert len(_warned(caplog)) == 2  # aget_tuple and aget


def test_a_recorded_chat_with_nothing_yet_still_warns(matrix, enforced, tmp_path, caplog) -> None:
    """A record says whose chat it is, whatever it holds: no state read is
    needed to call the read a crossing."""
    theirs = "t-recorded-empty-chat-of-b"
    threads.record_thread(theirs, Matrix.SPACE_B, matrix.account_b)
    with caplog.at_level("WARNING", logger=_LOGGER):
        found, _again = _read_as(matrix, tmp_path, theirs)
    assert found is None
    assert _warned(caplog)


def test_a_crossing_is_said_when_the_memo_was_cleared_meanwhile(matrix, enforced, tmp_path, caplog,
                                                                 monkeypatch) -> None:
    """The memo of recorded threads is cleared when it is full: a record
    ``_home`` read a moment ago is then not known, and asked again the
    crossing into another space's empty chat was said at DEBUG only."""
    theirs = "t-recorded-chat-of-b-memo-cleared"
    threads.record_thread(theirs, Matrix.SPACE_B, matrix.account_b)
    monkeypatch.setattr(threads, "_spaces", {})  # cleared, as a full memo is
    monkeypatch.setattr(threads, "_remember", lambda record: None)  # and stays so
    with caplog.at_level("WARNING", logger=_LOGGER):
        found, _again = _read_as(matrix, tmp_path, theirs)
    assert found is None
    assert len(_warned(caplog)) == 2


def test_a_read_of_the_owners_chat_from_before_spaces_still_warns(matrix, enforced, tmp_path,
                                                                caplog) -> None:
    """No record, and checkpoints at its home: the owner's chat from before
    Spaces (N19), which a member must not read."""
    owners = "t-owner-chat-from-before-spaces"

    async def write(manager: Any) -> None:
        with scope.bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
            await _write(manager, owners)

    with caplog.at_level("WARNING", logger=_LOGGER):
        found, again = _read_as(matrix, tmp_path, owners, before=write)
    assert threads.record_of(owners) is None
    assert found is None and again is None
    assert _warned(caplog)


def test_a_home_that_cannot_be_read_is_said_as_a_crossing(matrix, enforced, tmp_path, caplog,
                                                         monkeypatch) -> None:
    """Unknown is never taken for a new chat."""
    from kazma_gateway.stores.checkpoint import CheckpointManager

    async def broken(self: Any, tenant_id: str) -> Any:
        raise OSError("the home's file cannot be opened")

    real = CheckpointManager._saver_of
    calls: list[str] = []

    async def saver_of(self: Any, tenant_id: str) -> Any:
        calls.append(tenant_id)
        if len(calls) > 1:  # the first opens the store; the check after it breaks
            return await broken(self, tenant_id)
        return await real(self, tenant_id)

    monkeypatch.setattr(CheckpointManager, "_saver_of", saver_of)
    with caplog.at_level("WARNING", logger=_LOGGER):
        found, _again = _read_as(matrix, tmp_path, "t-unreadable-home")
    assert found is None
    assert _warned(caplog)


def test_control_the_old_rule_warns_on_every_new_chat(matrix, enforced, tmp_path, caplog,
                                                     monkeypatch) -> None:
    """Negative control: every refused read warns, as before the fix, and the
    new chat's first reads are the false alarm the soak counted."""
    from kazma_gateway.stores.checkpoint import CheckpointManager

    async def every_refusal_crosses(self: Any, thread_id: str, home: str, *, recorded: bool) -> bool:
        return True

    monkeypatch.setattr(CheckpointManager, "_read_crosses", every_refusal_crosses)
    with caplog.at_level("WARNING", logger=_LOGGER):
        found, _again = _read_as(matrix, tmp_path, "t-new-chat-control")
    assert found is None
    assert _warned(caplog)


def test_not_enforced_nothing_is_refused_and_nothing_is_said(matrix, tmp_path, caplog) -> None:
    theirs = "t-not-enforced-chat-of-b"
    threads.record_thread(theirs, Matrix.SPACE_B, matrix.account_b)
    with caplog.at_level("WARNING", logger=_LOGGER):
        _read_as(matrix, tmp_path, theirs)
    assert _warned(caplog) == []
