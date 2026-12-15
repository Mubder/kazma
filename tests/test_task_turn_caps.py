"""A task uses its own step budget. Settings' cap stays for a turn with no task.

Stage 6 left ``/long`` storing a preset while the turn still stopped at
Settings ``agent.max_iterations`` (default 15) and the baseline hop count.
A Long task (300 steps) died at iteration 15. Standard and Unrestricted
did too. The web chat and the chat apps both take the hop count from
``resolve_turn_budgets`` and ``drive_turn``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _isolated(tmp_path, monkeypatch):
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    return cs_mod, tl


def _cleanup(cs_mod, tl) -> None:
    cs_mod.get_config_store().delete("agent.task_runtime.enabled")
    cs_mod.get_config_store().delete("agent.max_iterations")
    tl.reset_ledger_store()
    cs_mod.reset_config_store()


def test_web_and_chat_app_hop_caps_follow_the_chat_preset(tmp_path, monkeypatch) -> None:
    """Both mouths ask resolve_turn_budgets for the hop count, and drive_turn
    applies the chat's preset when the caller did not pass one.

    Negative control: a chat with no preset is not given Long's hop count,
    and Settings' tool-round count stays 15.
    """
    from kazma_core.agent.long_task import resolve_turn_budgets
    from kazma_core.agent.task_driver import _apply_runtime_config
    from kazma_core.agent.task_preset import clear_chat_preset, set_chat_preset
    from kazma_core.agent.task_runtime_config import (
        baseline_recursion_limit,
        task_recursion_limit,
    )

    cs_mod, tl = _isolated(tmp_path, monkeypatch)
    try:
        cs_mod.get_config_store().set("agent.max_iterations", 15, "agent")
        set_chat_preset("t-long", "long", actor="t")
        long_hops = task_recursion_limit(preset="long")
        assert resolve_turn_budgets("t-long")["recursion_limit"] == long_hops
        assert resolve_turn_budgets("t-long")["max_iterations"] == 15
        # drive_turn's config, which every mouth uses, with no preset argument.
        driven = _apply_runtime_config(
            {"recursion_limit": 100, "configurable": {"thread_id": "t-long"}},
            thread_id="t-long",
            runtime_on=True,
        )
        assert driven["recursion_limit"] == long_hops

        plain = resolve_turn_budgets("t-plain")
        assert plain["max_iterations"] == 15
        assert plain["recursion_limit"] == max(
            baseline_recursion_limit(15),
            task_recursion_limit(preset="standard"),
        )
        assert plain["recursion_limit"] != long_hops

        gateway = (ROOT / "kazma-gateway/kazma_gateway/agent_handler/graph.py").read_text(encoding="utf-8")
        web = (ROOT / "kazma-ui/kazma_ui/sse_chat/__init__.py").read_text(encoding="utf-8")
        assert "resolve_turn_budgets, thread_id" in gateway
        assert "resolve_turn_budgets, thread_id" in web
    finally:
        clear_chat_preset("t-long", actor="t")
        _cleanup(cs_mod, tl)


class _Counter:
    def should_compact(self, messages):
        return False


class _Authority:
    counter = _Counter()


class _CostBreaker:
    def should_halt(self):
        return False

    def record_cost(self, *a, **k):
        return None

    def record_user_interaction(self, *a, **k):
        return None


class _Tracer:
    def trace_llm_call(self, *a, **k):
        return None

    def trace_tool_call(self, *a, **k):
        return None

    def trace_tool_execution(self, *a, **k):
        return None

    def record_event(self, *a, **k):
        return None


class _CallingModel:
    """One new file each call, so the loop breaker does not trip."""

    def __init__(self, *, stop_after: int) -> None:
        self.stop_after = stop_after
        self.calls = 0

    async def chat(self, *a, **k):
        from kazma_core.llm_provider import LLMResponse, ToolCall

        self.calls += 1
        if self.calls > self.stop_after:
            return LLMResponse(
                content="The files are listed and the summary is complete.",
                tool_calls=[],
                finish_reason="stop",
                model="fake",
                usage={"total_tokens": 10, "prompt_tokens": 5, "completion_tokens": 5},
                cost_usd=0.0,
            )
        return LLMResponse(
            content="",
            tool_calls=[ToolCall(
                id=f"call_{self.calls}",
                name="read_file",
                arguments={"path": f"notes/file-{self.calls}.txt"},
            )],
            finish_reason="tool_calls",
            model="fake",
            usage={"total_tokens": 10, "prompt_tokens": 5, "completion_tokens": 5},
            cost_usd=0.0,
        )


def _plant_long_task(tl, thread_id: str, *, steps: int) -> None:
    from kazma_core.agent.task_ledger import LedgerStep

    led = tl.get_ledger_store().get_or_create(thread_id)
    led.task_id = "task-long"
    led.task_state = "running"
    led.budget = {
        "preset": "long",
        "max_steps": 300,
        "max_active_s": 21600,
        "max_tokens": 15_000_000,
        "max_cost_usd": 30.0,
    }
    led.spend = {"steps": steps, "tokens": 0, "cost_usd": 0.0, "active_s": 0.0, "running_since": 0.0}
    led.steps = [LedgerStep(text="Read the notes", status="running", id="s1", kind="read")]
    tl.get_ledger_store().save(led)


@pytest.mark.asyncio
async def test_a_long_task_runs_past_settings_and_stops_on_its_step_budget(tmp_path, monkeypatch) -> None:
    """A Long task is not ended at Settings' 15 rounds. It stops when its
    own step budget is spent. A turn with no task still stops at 15.
    """
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_check import task_check_node
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    cs_mod, tl = _isolated(tmp_path, monkeypatch)
    try:
        tools = [{
            "type": "function",
            "function": {"name": "read_file", "description": "r", "parameters": {"type": "object", "properties": {}}},
        }]

        class _Exec:
            async def execute(self, name: str, args: dict) -> dict:
                return {"content": f"read {args.get('path', '')}", "is_error": False}

        async def _rounds(thread_id: str, model: _CallingModel) -> None:
            graph = build_supervisor_graph(
                llm=model,  # type: ignore[arg-type]
                system_prompt="You are a test assistant.",
                tool_definitions=tools,
                tool_executor=_Exec(),
                cost_breaker=_CostBreaker(),
                authority=_Authority(),
                tracer=_Tracer(),
                task_runtime_on=True,
            )
            async for _chunk in graph.astream(
                {
                    "messages": [{"role": "user", "content": "Read every note and summarise them."}],
                    "thread_id": thread_id,
                    "iteration": 0,
                    "max_iterations": 15,
                },
                config={"configurable": {"thread_id": thread_id}, "recursion_limit": 400},
                stream_mode="updates",
            ):
                pass

        _plant_long_task(tl, "t-long-run", steps=0)
        long_model = _CallingModel(stop_after=18)
        await _rounds("t-long-run", long_model)
        assert long_model.calls > 15
        running = tl.get_ledger_store().active_for("t-long-run")
        assert running is not None
        assert running.stop_reason != "max_iter"

        plain = _CallingModel(stop_after=40)
        await _rounds("t-no-task", plain)
        # 15 supervisor rounds, then one synthesis call in respond.
        assert plain.calls <= 16
        assert long_model.calls > plain.calls

        _plant_long_task(tl, "t-spent", steps=300)
        spent = await task_check_node({
            "thread_id": "t-spent",
            "messages": [
                {"role": "user", "content": "Keep going."},
                {"role": "assistant", "content": "Still working.", "tool_calls": [{"id": "c", "function": {"name": "read_file"}}]},
            ],
            "iteration": 40,
            "max_iterations": 15,
            "exit_cause": "max_iter",
        })
        assert spent["next_node"] == NodeName.RESPOND
        stopped = tl.get_ledger_store().active_for("t-spent")
        assert stopped is not None
        assert stopped.task_state == "stopped"
        assert str(stopped.stop_reason).startswith("budget:max_steps")
    finally:
        _cleanup(cs_mod, tl)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("spend", "budget", "reason"),
    [
        ({"steps": 295}, {}, "budget:max_steps"),
        ({}, {"max_tokens": 50}, "budget:max_tokens"),
    ],
)
async def test_a_spent_task_budget_stops_the_tool_loop_under_settings_cap(
    tmp_path, monkeypatch, spend, budget, reason,
) -> None:
    """The tool loop stops when the task's own budget is spent, even while
    Settings' cap (100 here) is far away. Old code only diverted at
    Settings' cap, so the model ran all 40 scripted tool calls.

    Negative control: the same task with budget left runs past 5 calls.
    """
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    cs_mod, tl = _isolated(tmp_path, monkeypatch)
    try:
        tools = [{
            "type": "function",
            "function": {"name": "read_file", "description": "r", "parameters": {"type": "object", "properties": {}}},
        }]

        class _Exec:
            async def execute(self, name: str, args: dict) -> dict:
                return {"content": f"read {args.get('path', '')}", "is_error": False}

        async def _run(thread_id: str) -> _CallingModel:
            model = _CallingModel(stop_after=40)
            graph = build_supervisor_graph(
                llm=model,  # type: ignore[arg-type]
                system_prompt="You are a test assistant.",
                tool_definitions=tools,
                tool_executor=_Exec(),
                cost_breaker=_CostBreaker(),
                authority=_Authority(),
                tracer=_Tracer(),
                task_runtime_on=True,
            )
            async for _chunk in graph.astream(
                {
                    "messages": [{"role": "user", "content": "Read every note and summarise them."}],
                    "thread_id": thread_id,
                    "iteration": 0,
                    "max_iterations": 100,
                },
                config={"configurable": {"thread_id": thread_id}, "recursion_limit": 400},
                stream_mode="updates",
            ):
                pass
            return model

        def _plant(thread_id: str, *, spent: bool) -> None:
            _plant_long_task(tl, thread_id, steps=0)
            led = tl.get_ledger_store().active_for(thread_id)
            if spent:
                led.spend.update(spend)
                led.budget.update(budget)
            tl.get_ledger_store().save(led)

        _plant("t-spent-loop", spent=True)
        stopped_model = await _run("t-spent-loop")
        # A handful of calls reach the budget, then one closing call.
        assert stopped_model.calls <= 7, stopped_model.calls
        led = tl.get_ledger_store().get_or_create("t-spent-loop")
        assert str(led.stop_reason).startswith(reason), led.stop_reason

        _plant("t-budget-left", spent=False)
        free_model = await _run("t-budget-left")
        assert free_model.calls > 7
    finally:
        _cleanup(cs_mod, tl)


@pytest.mark.parametrize("recovery", ["unreadable", "stale", "readable", "no_plan"])
async def test_watchdog_never_reissues_a_completed_send(tmp_path, monkeypatch, recovery):
    """Fail the checkpoint write after dispatch, then optionally lose the recovery read."""
    import asyncio

    from langgraph.checkpoint.memory import InMemorySaver

    from kazma_core.agent import turn
    from kazma_core.agent.effect_journal import inspect_effects
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.nonstop import HealingConfig, NonStopConfig
    from kazma_core.agent.supervisor_watchdog import supervised_invoke
    from kazma_core.llm_provider import LLMResponse, ToolCall

    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    tid = "watchdog-send"
    cs, tl = _isolated(tmp_path, monkeypatch)

    class Saver(InMemorySaver):
        failed = False
        lose_read = False

        async def aput(self, config, checkpoint, metadata, new_versions):
            messages = checkpoint["channel_values"].get("messages", [])
            if not self.failed and any(m.get("role") == "tool" for m in messages):
                self.failed = True
                self.lose_read = recovery != "readable"
                raise OSError("lost post-send checkpoint")
            return await super().aput(config, checkpoint, metadata, new_versions)

        async def aget_tuple(self, config):
            if self.lose_read:
                self.lose_read = False
                if recovery == "stale":
                    # Same turn, but only the input checkpoint is visible.
                    async for item in self.alist(config):
                        values = item.checkpoint["channel_values"]
                        if values.get("messages") and not values.get("tool_calls_pending"):
                            return item._replace(pending_writes=[])
                    raise AssertionError("missing input checkpoint")
                raise OSError("unreadable checkpoint")
            return await super().aget_tuple(config)

    class Model:
        calls = 0

        async def chat(self, messages, *args, **kwargs):
            self.calls += 1
            last = next(m for m in reversed(messages) if m["role"] != "system")
            sent = last["role"] == "tool"
            return LLMResponse(
                content="I sent the report to the team as requested." if sent else "",
                tool_calls=[] if sent else [ToolCall(
                    id=f"send-{self.calls}", name="send_message", arguments={"target": "team", "text": "report"},
                )],
                finish_reason="stop" if sent else "tool_calls", model="fake",
                usage={"total_tokens": 10}, cost_usd=0.0,
            )

    def start_task():
        store = tl.get_ledger_store()
        led = store.get_or_create(tid)
        led.task_id, led.task_state = "report", "running"
        assert store.save(led)

    class Sender:
        sends = 0

        async def execute(self, name, args):
            assert name == "send_message"
            self.sends += 1
            if recovery != "no_plan":
                await asyncio.to_thread(start_task)
            return {"content": "sent", "is_error": False}

    try:
        saver, sender = Saver(), Sender()
        graph = build_supervisor_graph(
            llm=Model(), system_prompt="Test.", tool_definitions=[{"type": "function", "function": {
                "name": "send_message", "description": "send", "parameters": {"type": "object", "properties": {}},
            }}], tool_executor=sender, cost_breaker=_CostBreaker(), authority=_Authority(), tracer=_Tracer(),
            checkpointer=saver, task_runtime_on=False,
        )
        result = await supervised_invoke(
            graph, {"messages": [{"role": "user", "content": "Send the report to the team."}],
                    "thread_id": tid, "created_at": "2026-12-14T00:00:00", "iteration": 0, "max_iterations": 15},
            {"configurable": {"thread_id": tid, "checkpoint_ns": ""}, "recursion_limit": 60},
            nonstop_config=NonStopConfig(enabled=True, healing=HealingConfig(
                max_recovery_attempts=2, backoff_base_seconds=0,
            )), turn_timeout=0, invoke_fn=turn._ainvoke,
        )
        assert saver.failed and sender.sends == 1
        receipts = await asyncio.to_thread(inspect_effects, tid)
        assert len(receipts) == 1 and receipts[0]["state"] == "completed"
        if recovery == "no_plan":
            assert result["turn_failed"] and "send_message" in result["messages"][-1]["content"]
        elif recovery != "readable":
            led = await asyncio.to_thread(tl.get_ledger_store().active_for, tid)
            assert led.task_state == "waiting"
            assert led.waiting_on["ref"] == receipts[0]["effect_id"]
            assert result["turn_failed"] and "send_message" in result["messages"][-1]["content"]
        else:
            assert "I sent" in result["messages"][-1]["content"]
    finally:
        _cleanup(cs, tl)


async def test_steer_now_pauses_the_real_supervisor_before_the_model(tmp_path, monkeypatch):
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command

    from kazma_core.agent import steer
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    cs, tl = _isolated(tmp_path, monkeypatch)
    tid = "urgent"
    seen = []

    class Model(_CallingModel):
        async def chat(self, messages, *args, **kwargs):
            seen.append([m.get("content") for m in messages])
            return await super().chat(messages, *args, **kwargs)

    try:
        graph = build_supervisor_graph(
            llm=Model(stop_after=0), system_prompt="Test.", tool_definitions=[],
            tool_executor=None, cost_breaker=_CostBreaker(), authority=_Authority(), tracer=_Tracer(),
            checkpointer=InMemorySaver(), task_runtime_on=True,
        )
        cfg = {"configurable": {"thread_id": tid}}
        steer.push_hard_steer(tid, "Include the totals")
        await graph.ainvoke({"thread_id": tid, "messages": [{"role": "user", "content": "Write a report."}]}, cfg)
        assert steer.is_hard_steer_interrupt(await graph.aget_state(cfg)) == "Include the totals"
        assert not seen
        await graph.ainvoke(Command(resume={"action": "apply"}), cfg)
        assert seen[0].count(steer.hard_steer_note("Include the totals")) == 1
        assert not steer.has_hard_steer(tid)
    finally:
        steer.clear_all_steers(tid)
        _cleanup(cs, tl)


@pytest.mark.parametrize("limit", ["task", "daily", "breaker", "tokens", "available", "ordinary", "two_blanks"])
async def test_empty_reply_spend(tmp_path, monkeypatch, limit):
    from unittest.mock import AsyncMock, Mock

    from kazma_core.agent import turn_token_budget
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.llm_provider import LLMResponse
    from kazma_core.observability import llm_ledger
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    cs_mod, tl = _isolated(tmp_path, monkeypatch)
    records = AsyncMock()
    if limit == "tokens":
        monkeypatch.setattr(turn_token_budget, "resolve_turn_token_budget", lambda *_: 100)
    monkeypatch.setattr(llm_ledger, "arecord_llm_call", records)
    monkeypatch.setattr(turn_token_budget, "daily_limit_check", lambda: {
        "over": limit == "daily" and records.await_count > 0, "spent": 1, "limit": 1,
    })

    class Empty:
        calls = 0

        async def chat(self, *args, **kwargs):
            self.calls += 1
            return LLMResponse(
                content="" if self.calls == 1 or limit == "two_blanks" else "Here is the requested summary of the notes, with all the main items.",
                tool_calls=[], model="stub", finish_reason="stop", usage={"total_tokens": 100}, cost_usd=1.0,
                cost_known=limit != "ordinary" or self.calls == 1,
            )

    try:
        tid = "empty-reply"
        task = limit in {"task", "available"}
        if task:
            _plant_long_task(tl, tid, steps=0)
            led = tl.get_ledger_store().active_for(tid)
            led.steps[0].kind = "synthesis"
            led.spend["cost_usd"] = 29.5 if limit == "task" else 0.0
            tl.get_ledger_store().save(led)
        breaker = _CostBreaker()
        breaker.record_cost = Mock()
        breaker.should_halt = lambda: (limit == "breaker" and breaker.record_cost.called) or (
            limit == "two_blanks" and breaker.record_cost.call_count == 2
        )
        model = Empty()
        tracer = _Tracer()
        tracer.trace_llm_call = Mock()
        graph = build_supervisor_graph(
            llm=model, system_prompt="Test.", tool_definitions=[], tool_executor=AsyncMock(),
            cost_breaker=breaker, authority=_Authority(), tracer=tracer, task_runtime_on=task,
        )
        result = await graph.ainvoke(
            {"messages": [{"role": "user", "content": "Summarise my notes."}], "thread_id": tid,
             "iteration": 0, "max_iterations": 15},
            {"configurable": {"thread_id": tid}, "recursion_limit": 100},
        )
        calls = 2 if limit in {"available", "ordinary", "two_blanks"} else 1
        assert model.calls == calls
        prices = [True, False] if limit == "ordinary" else [True] * calls
        assert [a.kwargs["priced"] for a in tracer.trace_llm_call.call_args_list] == prices
        assert [a.kwargs["priced"] for a in records.await_args_list] == prices
        assert [a.kwargs["cost_usd"] for a in records.await_args_list] == [1.0] * calls
        assert result["turn_tokens"] == 100 * calls
        if task:
            spend = tl.get_ledger_store().history(tid)[0].spend
            assert spend["cost_usd"] == (30.5 if limit == "task" else 2.0)
            assert spend["tokens"] == 100 * calls
        else:
            assert breaker.record_cost.call_count == calls
    finally:
        _cleanup(cs_mod, tl)
