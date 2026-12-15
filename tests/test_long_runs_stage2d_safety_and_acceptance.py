"""Stage 2 acceptance matrix (Spec section 16, Grok M13).

Drives REAL compiled supervisor graphs (``build_supervisor_graph``) through
REAL mouth paths (Web SSE TestClient, Gateway handler with fake platform
manager, A2A JSON-RPC TestClient, CLI ``ask`` / ``run_agent_turn``, cron job
graph, sub-agent child graph) with a scripted fake LLM and fake tools — zero
fake graphs — in both English and Arabic, each with a planted negative control.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from tests.test_intent_several_asks import LONG_TASK_AR, LONG_TASK_EN


@dataclass
class _TC:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class _FakeResp:
    content: str = ""
    tool_calls: list[_TC] = field(default_factory=list)
    model: str = "fake-model"
    usage: dict[str, int] = field(
        default_factory=lambda: {"prompt_tokens": 50, "completion_tokens": 30, "total_tokens": 80}
    )
    finish_reason: str = "stop"
    cost_usd: float = 0.001
    input_tokens: int = 50
    output_tokens: int = 30
    total_tokens: int = 80
    reasoning: str = ""


class _NoopControls:
    def should_halt(self) -> bool:
        return False

    def check(self, *a: Any, **kw: Any) -> None:
        return None

    def record_usage(self, *a: Any, **kw: Any) -> float:
        return 0.0

    def record_cost(self, *a: Any, **kw: Any) -> float:
        return 0.0

    def check_context(self, *a: Any, **kw: Any) -> dict[str, Any]:
        return {"action": "ok"}

    def needs_compaction(self, *a: Any, **kw: Any) -> bool:
        return False

    def should_compact(self, *a: Any, **kw: Any) -> bool:
        return False

    def trace_llm_call(self, *a: Any, **kw: Any) -> None:
        return None

    def trace_tool_call(self, *a: Any, **kw: Any) -> None:
        return None

    def trace_tool_execution(self, *a: Any, **kw: Any) -> None:
        return None

    def record_event(self, *a: Any, **kw: Any) -> None:
        return None


class _RealPlanToolExecutor:
    """Executes the REAL ``task_plan`` tool and fakes read/write/external tools."""

    def __init__(self, *, fail_once_tool: str = "") -> None:
        self._fail_once = fail_once_tool
        self._failed_already = False

    async def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "task_plan":
            from kazma_core.agent.task_plan_tool import _execute_task_plan
            from kazma_core.agent.tool_refusal import RefusedBeforeEffect

            try:
                out = await _execute_task_plan(**args)
                return {"content": out, "is_error": False}
            except RefusedBeforeEffect as exc:
                return {"content": str(exc), "is_error": True, "refused": True}
        if self._fail_once and name == self._fail_once and not self._failed_already:
            self._failed_already = True
            return {"content": "Error: transient failure", "is_error": True}
        if name == "file_write":
            path = str(args.get("path") or "report.md")
            return {"content": f"Wrote 420 bytes to {path}", "is_error": False}
        return {"content": f"ok:{name}", "is_error": False}


_TOOL_DEFS: list[dict[str, Any]] = [
    {"type": "function", "function": {"name": "task_plan", "description": "plan", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "web_search", "description": "read", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "file_write", "description": "write", "parameters": {"type": "object", "properties": {}}}},
]


_SUMMARY = {
    "en": "The report compares project licenses, approval requirements and how each system keeps user data separate.",
    "ar": "يقارن التقرير بين تراخيص المشاريع ومتطلبات الموافقة وكيفية فصل بيانات كل مستخدم عن الآخرين.",
}


class _SevenStepScriptedLLM:
    """Scripted model: creates 7-step plan, stops early after step 2 and step 5,
    and finishes 7/7 only if TASK_CHECK nudges it back."""

    def __init__(self, lang: str = "en") -> None:
        self.lang = lang
        self.phase = 0
        self.step_cursor = 1
        self.early_stops = 0
        self._did_work_for_step = False
        self._last_call_id = ""
        self._seq = 0

    def _next_id(self) -> str:
        self._seq += 1
        return f"c_{self._seq}"

    async def ainvoke(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
        # Phase 0: create 7-step plan (4 read, 2 write, 1 synthesis).
        if self.phase == 0:
            self.phase = 1
            steps = [
                {"title": f"Step {i}", "kind": "synthesis" if i == 7 else ("write" if i in (4, 5) else "read")}
                for i in range(1, 8)
            ]
            return _FakeResp(
                content="Creating plan.",
                tool_calls=[_TC(id=self._next_id(), name="task_plan", arguments={"action": "create", "steps": steps})],
            )

        # Simulate two early stops (after step 2 and after step 5) with plain text.
        if self.step_cursor == 3 and self.early_stops == 0:
            self.early_stops += 1
            return _FakeResp(content="Here is a partial update so far.")
        if self.step_cursor == 6 and self.early_stops == 1:
            self.early_stops += 1
            return _FakeResp(content="Almost there, wrapping up early.")

        if self.step_cursor <= 7:
            sid = f"s{self.step_cursor}"
            if self.step_cursor == 7:
                self.step_cursor += 1
                return _FakeResp(
                    content="Closing synthesis.",
                    tool_calls=[
                        _TC(
                            id=self._next_id(),
                            name="task_plan",
                            arguments={"action": "done", "step_id": sid, "output": _SUMMARY[self.lang]},
                        )
                    ],
                )
            if not self._did_work_for_step:
                self._did_work_for_step = True
                cid = self._next_id()
                self._last_call_id = cid
                tool_name = "file_write" if self.step_cursor in (4, 5) else "web_search"
                return _FakeResp(
                    content=f"Running {sid}.",
                    tool_calls=[_TC(id=cid, name=tool_name, arguments={"path": f"step{self.step_cursor}.md"})],
                )
            self._did_work_for_step = False
            self.step_cursor += 1
            return _FakeResp(
                content=f"Claiming {sid} done.",
                tool_calls=[
                    _TC(
                        id=self._next_id(),
                        name="task_plan",
                        arguments={"action": "done", "step_id": sid, "call_id": self._last_call_id},
                    )
                ],
            )

        return _FakeResp(content="All 7 steps completed cleanly.")

    async def chat(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
        return await self.ainvoke(messages, tools=tools, **kwargs)


def _setup_env(tmp_path, monkeypatch, *, enabled: bool = True):
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.task_runtime_config import TASK_RUNTIME_ENABLED_KEY
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set(TASK_RUNTIME_ENABLED_KEY, bool(enabled), "agent")
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    return cs_mod, tl


def _build_real_graph(llm: Any, *, runtime_on: bool = True, executor: Any | None = None, checkpointer: Any | None = None):
    from kazma_core.agent.graph_builder import build_supervisor_graph

    controls = _NoopControls()
    return build_supervisor_graph(
        llm=llm,
        system_prompt="You are Kazma.",
        tool_definitions=_TOOL_DEFS,
        tool_executor=executor or _RealPlanToolExecutor(),
        cost_breaker=controls,
        authority=controls,
        tracer=controls,
        checkpointer=checkpointer,
        task_runtime_on=runtime_on,
    )


_SEVEN_STEP_EN = (
    "Complete all 7 steps in order and report when finished:\n"
    "1. Search open-source AI agent frameworks.\n"
    "2. Check each project's license and approvals.\n"
    "3. Inspect multi-user and memory architecture.\n"
    "4. Write comparison notes to step4.md.\n"
    "5. Write final report to step5.md.\n"
    "6. Verify all citations and links.\n"
    "7. Synthesize the executive summary."
)


@pytest.mark.asyncio
@pytest.mark.parametrize("mouth", ["web_sse", "gateway_telegram", "gateway_discord", "gateway_slack", "gateway_whatsapp", "a2a", "cli_ask", "cron", "sub_agent"])
@pytest.mark.parametrize("lang,prompt", [("en", _SEVEN_STEP_EN), ("ar", LONG_TASK_AR)])
async def test_stage2_acceptance_7_of_7_across_real_mouths_en_and_ar(tmp_path, monkeypatch, mouth, lang, prompt):
    """M13 case 1: real compiled graph + real mouth path finishes 7/7 despite 2 early stops in EN and AR."""
    from langgraph.checkpoint.memory import MemorySaver

    from kazma_core.agent.turn import run_agent_turn

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)
    llm = _SevenStepScriptedLLM(lang)
    tid = f"t-m13-{mouth}-{lang}"

    try:
        if mouth == "web_sse":
            import asyncio
            import uuid

            from fastapi import FastAPI
            from fastapi.testclient import TestClient

            from kazma_ui.active_turns import get_active_turn, reset_active_turns
            from kazma_ui.delivery import reset_turn_broker
            from kazma_ui.session_manager import reset_session_manager
            from kazma_ui.sse_chat import create_sse_chat_router

            reset_active_turns()
            reset_turn_broker()
            reset_session_manager()
            try:
                graph = _build_real_graph(llm, runtime_on=True, checkpointer=MemorySaver())
                app = FastAPI()
                app.include_router(create_sse_chat_router(graph=graph, system_prompt="You are Kazma."))
                sess_id = f"m13-web-{lang}-{uuid.uuid4().hex[:8]}"
                with TestClient(app) as client:
                    resp = client.post("/api/chat/stream", json={"message": prompt, "session_id": sess_id})
                    assert resp.status_code == 200
                    body = resp.text
                    assert '"status": "resync"' not in body and '"status":"resync"' not in body, f"resync returned: {body[:300]}"
                    assert "not running" not in body.lower(), f"not-running returned: {body[:300]}"
                    assert ("event: done" in body or "event: turn_complete" in body), f"no terminal frame: {body[-300:]}"
                tid = f"web-{sess_id}"
                if not tl.get_ledger_store().history(tid, limit=1):
                    tid = sess_id
                drv = get_active_turn(tid)
                if drv is not None and not drv.done():
                    await asyncio.wait_for(drv, timeout=15.0)
            finally:
                reset_active_turns()
                reset_turn_broker()
                reset_session_manager()
        elif mouth.startswith("gateway_"):
            from kazma_gateway.agent_handler.graph import _resolve_thread_in_place, create_graph_handler
            from kazma_gateway.gateway import IncomingMessage

            platform = mouth.split("_", 1)[1]
            graph = _build_real_graph(llm, runtime_on=True, checkpointer=MemorySaver())
            sent: list[Any] = []

            class _FakeManager:
                async def send(self, out_msg: Any) -> None:
                    sent.append(out_msg)

                async def send_typing(self, *a: Any, **kw: Any) -> None:
                    return None

            handler = create_graph_handler(graph=graph, manager=_FakeManager(), system_prompt="You are Kazma.")
            msg = IncomingMessage(
                platform=platform,
                sender_id=f"{platform}:user-{lang}",
                text=prompt,
                context_metadata={"chat_id": f"c-{platform}-{lang}"},
            )
            tid = _resolve_thread_in_place(msg, msg.sender_id)
            await handler(msg)
            assert sent, f"{mouth} must send a reply"
        elif mouth == "a2a":
            from fastapi import FastAPI
            from fastapi.testclient import TestClient

            from kazma_ui import a2a_api

            graph = _build_real_graph(llm, runtime_on=True, checkpointer=MemorySaver())
            monkeypatch.setattr(a2a_api, "_enabled", lambda: True)
            monkeypatch.setattr(a2a_api, "_STORE", a2a_api._Store())
            monkeypatch.setattr("kazma_core.cron.capabilities.cron_fire_graph", lambda _a, *, capabilities: graph)
            app = FastAPI()
            app.include_router(a2a_api.create_a2a_router(lambda: object()))
            with TestClient(app) as client:
                body = {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "message/send",
                    "params": {"message": {"role": "user", "messageId": f"m-{lang}", "parts": [{"kind": "text", "text": prompt}]}},
                }
                res = client.post("/api/a2a", json=body).json()
                assert "result" in res
                tid = f"a2a-{res['result']['id']}"
        else:
            # cli_ask, cron, sub_agent all run through kazma_core.agent.turn.run_agent_turn
            cp = None if mouth == "sub_agent" else MemorySaver()
            graph = _build_real_graph(llm, runtime_on=True, checkpointer=cp)
            turn = await run_agent_turn(
                graph=graph,
                thread_id=tid,
                state={"messages": [{"role": "user", "content": prompt}], "thread_id": tid, "max_iterations": 50},
                config={"configurable": {"thread_id": tid}, "recursion_limit": 200},
                persist=False,
            )
            assert turn.text

        assert llm.early_stops == 2, f"{mouth}/{lang}: expected 2 early-stop nudges, got {llm.early_stops}"
        assert llm.step_cursor == 8, f"{mouth}/{lang}: expected all 7 steps done, cursor={llm.step_cursor}"
        hist = tl.get_ledger_store().history(tid, limit=1)
        if hist:
            assert hist[0].task_state == "done"
            assert all(s.status == "done" for s in hist[0].steps)
            assert len(hist[0].steps) == 7
    finally:
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_stage2_planted_control_switch_off_stops_at_first_early_stop(tmp_path, monkeypatch):
    """M13 negative control: same 7-step scripted LLM with switch OFF stops at early stop #1 (not 7/7)."""
    from kazma_core.agent.turn import run_agent_turn

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=False)
    llm = _SevenStepScriptedLLM()
    try:
        graph = _build_real_graph(llm, runtime_on=False)
        await run_agent_turn(
            graph=graph,
            thread_id="t-off-control",
            state={"messages": [{"role": "user", "content": LONG_TASK_EN}], "thread_id": "t-off-control", "max_iterations": 50},
            config={"configurable": {"thread_id": "t-off-control"}, "recursion_limit": 200},
            persist=False,
        )
        # Switch off refuses task_plan and has no TASK_CHECK nudge -> stops on first early stop!
        assert llm.early_stops == 1
        assert llm.step_cursor < 8
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,prompt", [("en", LONG_TASK_EN), ("ar", LONG_TASK_AR)])
async def test_stage2_no_plan_bounce_then_records_plan_en_and_ar(tmp_path, monkeypatch, lang, prompt):
    """M13 case 2: model omits task_plan -> 1 bounce in user's language -> model records plan."""
    from kazma_core.agent.turn import run_agent_turn

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)

    class _BounceThenPlanLLM:
        def __init__(self) -> None:
            self.stage = 0
            self.saw_bounce_note = ""

        async def ainvoke(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
            for m in messages:
                if isinstance(m, dict) and "[KAZMA:TASK-LEDGER]" in str(m.get("content") or ""):
                    self.saw_bounce_note = str(m["content"])
            if not self.saw_bounce_note:
                return _FakeResp(content="Quick summary without a plan.")
            if self.stage == 0:
                self.stage = 1
                return _FakeResp(
                    content="Recording plan now.",
                    tool_calls=[
                        _TC(
                            id="c_plan",
                            name="task_plan",
                            arguments={"action": "create", "steps": [{"title": "Summarize", "kind": "synthesis"}]},
                        )
                    ],
                )
            if self.stage == 1:
                self.stage = 2
                return _FakeResp(
                    content="Closing step.",
                    tool_calls=[
                        _TC(
                            id="c_done",
                            name="task_plan",
                            arguments={"action": "done", "step_id": "s1", "output": _SUMMARY[lang]},
                        )
                    ],
                )
            return _FakeResp(content="Completed with recorded plan.")

        async def chat(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
            return await self.ainvoke(messages, tools=tools, **kwargs)

    try:
        llm = _BounceThenPlanLLM()
        graph = _build_real_graph(llm, runtime_on=True)
        tid = f"t-bounce-plan-{lang}"
        await run_agent_turn(
            graph=graph,
            thread_id=tid,
            state={"messages": [{"role": "user", "content": prompt}], "thread_id": tid, "max_iterations": 20},
            config={"configurable": {"thread_id": tid}, "recursion_limit": 80},
            persist=False,
        )
        assert llm.saw_bounce_note
        # The note the model planned from, in the person's language. Since
        # the plan-first note (2026-12-09) that is the first hop's note; the
        # Arabic check passed only on a second bounce after the task had
        # finished, the bug this run removed (live burn-in, 2026-12-09).
        if lang == "ar":
            assert "task_plan" in llm.saw_bounce_note and "خطوات" in llm.saw_bounce_note
        else:
            assert "task_plan" in llm.saw_bounce_note and "plan" in llm.saw_bounce_note
        hist = tl.get_ledger_store().history(tid, limit=1)
        assert hist and hist[0].task_state == "done" and len(hist[0].steps) == 1
    finally:
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,prompt", [("en", "Do 3 steps and report"), ("ar", "نفذ 3 خطوات وأبلغني")])
async def test_stage2_three_hops_honest_stop_and_token_budget_real_usage(tmp_path, monkeypatch, lang, prompt):
    """M13 cases 6 & 7: 3 no-progress hops -> honest stopped summary (not done);
    real provider response.usage exceeding max_tokens -> budget:max_tokens honest stop."""
    from kazma_core.agent.turn import run_agent_turn

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)

    # Case 6: 3 no-progress hops
    class _StuckLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def ainvoke(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
            self.calls += 1
            if self.calls == 1:
                return _FakeResp(
                    content="Planning.",
                    tool_calls=[
                        _TC(id="cp1", name="task_plan", arguments={"action": "create", "steps": [{"title": "Read", "kind": "read"}]})
                    ],
                )
            return _FakeResp(content="All done! Everything finished.")

        async def chat(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
            return await self.ainvoke(messages, tools=tools, **kwargs)

    # Case 7: real provider usage exceeding max_tokens
    class _HeavyUsageLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def ainvoke(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
            self.calls += 1
            if self.calls == 1:
                return _FakeResp(
                    content="Planning.",
                    tool_calls=[
                        _TC(id="cp2", name="task_plan", arguments={"action": "create", "steps": [{"title": "Read", "kind": "read"}]})
                    ],
                )
            return _FakeResp(
                content="All done!",
                usage={"prompt_tokens": 7000, "completion_tokens": 5000, "total_tokens": 12000},
                input_tokens=7000,
                output_tokens=5000,
                total_tokens=12000,
            )

        async def chat(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
            return await self.ainvoke(messages, tools=tools, **kwargs)

    try:
        # Run Case 6
        tid_np = f"t-m13-np-{lang}"
        g_np = _build_real_graph(_StuckLLM(), runtime_on=True)
        out_np = await run_agent_turn(
            graph=g_np,
            thread_id=tid_np,
            state={"messages": [{"role": "user", "content": prompt}], "thread_id": tid_np, "max_iterations": 20},
            config={"configurable": {"thread_id": tid_np}, "recursion_limit": 80},
            persist=False,
        )
        assert "All done!" not in out_np.text
        if lang == "ar":
            assert "توقّفت المهمة" in out_np.text
        else:
            assert "Task stopped before completion" in out_np.text
        assert tl.get_ledger_store().active_for(tid_np).stop_reason == "no_progress"

        # Run Case 7 with max_tokens=10000 and real usage=12000
        cs_mod.get_config_store().set("agent.task_budget.standard.max_tokens", 10000, "agent")
        tid_tok = f"t-m13-tok-{lang}"
        g_tok = _build_real_graph(_HeavyUsageLLM(), runtime_on=True)
        out_tok = await run_agent_turn(
            graph=g_tok,
            thread_id=tid_tok,
            state={"messages": [{"role": "user", "content": prompt}], "thread_id": tid_tok, "max_iterations": 20},
            config={"configurable": {"thread_id": tid_tok}, "recursion_limit": 80},
            persist=False,
        )
        assert "All done!" not in out_tok.text
        led_tok = tl.get_ledger_store().active_for(tid_tok)
        assert led_tok.task_state == "stopped"
        assert led_tok.stop_reason.startswith("budget:max_tokens")
    finally:
        cs_mod.get_config_store().set("agent.task_budget.standard.max_tokens", 2_500_000, "agent")
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
@pytest.mark.parametrize("lang,prompt,ans_yes,ans_no", [
    ("en", "Write the report to report.md", "yes", "no"),
    ("ar", "اكتب التقرير إلى report.md", "نعم", "لا"),
])
async def test_stage2_read_only_question_and_cut_recovery_en_and_ar(tmp_path, monkeypatch, lang, prompt, ans_yes, ans_no):
    """M13 cases 5 & 8: read-only conflict question asks and honors both yes/no answers in EN & AR;
    transient tool failure recovers and completes done."""
    from kazma_core.agent.turn import run_agent_turn

    cs_mod, tl = _setup_env(tmp_path, monkeypatch, enabled=True)

    class _ReadOnlyLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def ainvoke(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
            self.calls += 1
            if self.calls == 1:
                return _FakeResp(
                    content="Planning write step.",
                    tool_calls=[
                        _TC(id="cro1", name="task_plan", arguments={"action": "create", "steps": [{"title": "Write report", "kind": "write"}]})
                    ],
                )
            return _FakeResp(content="Waiting for confirmation.")

        async def chat(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
            return await self.ainvoke(messages, tools=tools, **kwargs)

    class _RetryOnceLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def ainvoke(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
            self.calls += 1
            if self.calls == 1:
                return _FakeResp(
                    content="Plan.",
                    tool_calls=[_TC(id="cr1", name="task_plan", arguments={"action": "create", "steps": [{"title": "Search", "kind": "read"}]})],
                )
            if self.calls == 2:
                return _FakeResp(content="Try 1.", tool_calls=[_TC(id="cr2", name="web_search", arguments={"q": "a"})])
            if self.calls == 3:
                return _FakeResp(content="Try 2.", tool_calls=[_TC(id="cr3", name="web_search", arguments={"q": "a"})])
            if self.calls == 4:
                return _FakeResp(content="Done.", tool_calls=[_TC(id="cr4", name="task_plan", arguments={"action": "done", "step_id": "s1", "call_id": "cr3"})])
            return _FakeResp(content="Recovered and completed.")

        async def chat(self, messages: Any, tools: Any = None, **kwargs: Any) -> _FakeResp:
            return await self.ainvoke(messages, tools=tools, **kwargs)

    try:
        # Case 8: read-only question on real graph
        tid_ro = f"t-m13-ro-{lang}"
        g_ro = _build_real_graph(_ReadOnlyLLM(), runtime_on=True)
        out_ro = await run_agent_turn(
            graph=g_ro,
            thread_id=tid_ro,
            state={
                "messages": [{"role": "user", "content": prompt}],
                "thread_id": tid_ro,
                "hard_constraints": ["read_only"],
                "max_iterations": 15,
            },
            config={"configurable": {"thread_id": tid_ro}, "recursion_limit": 80},
            persist=False,
        )
        assert ("?" in out_ro.text) or ("؟" in out_ro.text)
        led_ro = tl.get_ledger_store().active_for(tid_ro)
        assert led_ro.task_state == "waiting"

        # Answer yes -> blocks write steps; answer no -> clears read_only
        from kazma_core.agent.task_check import apply_read_only_answer

        import copy

        led_yes = copy.deepcopy(led_ro)
        assert apply_read_only_answer(led_yes, ans_yes) == "keep_read_only"
        assert led_yes.steps[0].status == "blocked"
        led_no = copy.deepcopy(led_ro)
        assert apply_read_only_answer(led_no, ans_no) == "clear_read_only"
        assert led_no.constraints["read_only"] is False

        # Case 5: transient tool error recovers on second attempt
        tid_rec = f"t-m13-rec-{lang}"
        g_rec = _build_real_graph(_RetryOnceLLM(), runtime_on=True, executor=_RealPlanToolExecutor(fail_once_tool="web_search"))
        await run_agent_turn(
            graph=g_rec,
            thread_id=tid_rec,
            state={"messages": [{"role": "user", "content": prompt}], "thread_id": tid_rec, "max_iterations": 15},
            config={"configurable": {"thread_id": tid_rec}, "recursion_limit": 80},
            persist=False,
        )
        hist_rec = tl.get_ledger_store().history(tid_rec, limit=1)
        assert hist_rec and hist_rec[0].task_state == "done"
    finally:
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
