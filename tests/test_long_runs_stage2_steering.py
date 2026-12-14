"""Stage 2 fix (High 7): unified mid-task steering across Web SSE, Voice, and Gateway."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest


@pytest.mark.asyncio
async def test_voice_steers_running_task_without_cancelling(tmp_path, monkeypatch):
    """High 7: voice_turn appends to steer_inbox and does not cancel when task is running."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.task_liveness import driving
    from kazma_ui import active_turns
    from kazma_ui.voice_turn import run_voice_user_turn

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    cancel_calls: list[str] = []
    monkeypatch.setattr(active_turns, "cancel_turn", lambda tid: (cancel_calls.append(tid), None)[1])

    class _NeverRunGraph:
        async def ainvoke(self, *a: Any, **kw: Any) -> Any:
            raise AssertionError("voice steer must not start a second graph run")

        async def astream_events(self, *a: Any, **kw: Any) -> Any:
            raise AssertionError("voice steer must not start a second graph run")
            yield  # pragma: no cover

    try:
        store = tl.get_ledger_store()
        led = store.get_or_create("t-voice-steer")
        led.task_id = "task-vs"
        led.task_state = "running"
        store.save(led)
        # A running task is one a turn drives (task_liveness): its turn is
        # held here. A record left running with no turn takes no steer
        # (tests/test_task_without_a_turn.py).
        with driving("t-voice-steer"):
            res_en = await run_voice_user_turn(
                graph=_NeverRunGraph(),
                session=type("S", (), {"id": "s1", "messages": []})(),
                thread_id="t-voice-steer",
                session_id="s1",
                user_text="Also check Q4 numbers",
            )
            assert "Added to the running task" in res_en.text
            assert cancel_calls == []
            assert store.active_for("t-voice-steer").steer_inbox == ["Also check Q4 numbers"]

            # Arabic steer ack
            res_ar = await run_voice_user_turn(
                graph=_NeverRunGraph(),
                session=type("S", (), {"id": "s1", "messages": []})(),
                thread_id="t-voice-steer",
                session_id="s1",
                user_text="أضف ملخص الربع الرابع",
            )
            assert "المهمة الجارية" in res_ar.text
            assert store.active_for("t-voice-steer").steer_inbox == [
                "Also check Q4 numbers",
                "أضف ملخص الربع الرابع",
            ]

            # Negative control: switch off -> steer_running_task returns False.
            cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
            assert tl.steer_running_task("t-voice-steer", "Should not steer") is False
    finally:
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_gateway_plain_message_and_slash_steer_write_durable_inbox(tmp_path, monkeypatch):
    """High 7: gateway message path steers running task without blocking on thread_lock or starting a second graph."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.task_liveness import driving
    from kazma_gateway.agent_handler.graph import _resolve_thread_in_place, create_graph_handler
    from kazma_gateway.gateway import IncomingMessage
    from kazma_ui.thread_locks import thread_mutation

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    sent: list[Any] = []

    class _FakeManager:
        async def send(self, out_msg: Any) -> None:
            sent.append(out_msg)

        async def send_typing(self, *a: Any, **kw: Any) -> None:
            return None

    class _NeverRunGraph:
        async def ainvoke(self, *a: Any, **kw: Any) -> Any:
            raise AssertionError("gateway steer must not start a second graph run")

    try:
        handler = create_graph_handler(
            graph=_NeverRunGraph(),
            manager=_FakeManager(),
            system_prompt="sys",
        )
        msg = IncomingMessage(
            platform="telegram",
            sender_id="telegram:user-1",
            text="Add revenue breakdown too",
            context_metadata={"chat_id": "chat-77"},
        )
        tid = _resolve_thread_in_place(msg, msg.sender_id)
        store = tl.get_ledger_store()
        led = store.get_or_create(tid)
        led.task_id = "task-gw"
        led.task_state = "running"
        store.save(led)

        # A running task is one a turn drives (task_liveness): its turn is
        # held here. A record left running with no turn takes no steer
        # (tests/test_task_without_a_turn.py).
        with driving(tid):
            # Hold thread_mutation lock to prove mid-task steering does NOT block behind the running turn!
            async with thread_mutation(tid):
                await asyncio.wait_for(handler(msg), timeout=3.0)

            assert len(sent) == 1
            assert "Added to the running task" in sent[0].text
            assert store.active_for(tid).steer_inbox == ["Add revenue breakdown too"]

            # /steer on a running task thread also writes to the durable steer_inbox column.
            steer_msg = IncomingMessage(
                platform="telegram",
                sender_id="telegram:user-1",
                text="/steer Focus on EMEA region",
                context_metadata={"chat_id": "chat-77"},
            )
            await asyncio.wait_for(handler(steer_msg), timeout=3.0)
            assert "Focus on EMEA region" in store.active_for(tid).steer_inbox

            # The graph cannot pause here. The fallback goes to the same
            # inbox and must not escape into the next unrelated turn.
            from kazma_core.agent.steer import drain_soft_steers, has_hard_steer

            urgent = IncomingMessage(
                platform="telegram",
                sender_id="telegram:user-1",
                text="/steer! أضف التواريخ",
                context_metadata={"chat_id": "chat-77"},
            )
            await handler(urgent)
            assert store.active_for(tid).steer_inbox[-1] == "أضف التواريخ"
            assert not drain_soft_steers(tid) and not has_hard_steer(tid)

            # Short greeting while a task runs also steers instead of Majlis fast-path.
            greet_msg = IncomingMessage(
                platform="telegram",
                sender_id="telegram:user-1",
                text="hello",
                context_metadata={"chat_id": "chat-77"},
            )
            await asyncio.wait_for(handler(greet_msg), timeout=3.0)
            assert "hello" in store.active_for(tid).steer_inbox
    finally:
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
