"""Effects and claims survive fresh model calls and restarts."""
from __future__ import annotations

from unittest.mock import AsyncMock, Mock

import pytest

from kazma_core.agent import effect_journal as journal


@pytest.mark.parametrize("planned", [False, True])
async def test_new_call_reuses_operation(tmp_path, monkeypatch, planned):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    state = {"thread_id": "thread", "created_at": "first", "iteration": 1}
    call = {"id": "one", "name": "file_append"}
    executor = Mock(execute=AsyncMock(return_value={"content": "saved"}))
    for turn in ("first", "second"):
        if planned:
            state.update(turn_uid=turn, created_at=turn, turn_tasks={"turn": turn, "live": ["plan"]})
        await journal.execute_effect(executor, state, {**call, "id": turn}, {"path": "one"})
        state["iteration"] += 1
    assert executor.execute.await_count == 1
    await journal.execute_effect(executor, state, call, {"path": "two"})
    assert executor.execute.await_count == 2


async def test_unknown_operation_blocks_fresh_id(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    executor = Mock(execute=AsyncMock(side_effect=TimeoutError()))
    for i in (1, 2):
        with pytest.raises(journal.EffectUncertain):
            await journal.execute_effect(executor, {"thread_id": "t", "created_at": "now", "iteration": i},
                                         {"id": str(i), "name": "file_append"}, {"path": "same"})
    assert executor.execute.await_count == 1
