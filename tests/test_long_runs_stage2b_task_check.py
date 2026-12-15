"""Stage 2b tests: TASK_CHECK node, claim verification, budgets, read-only, recursion limit."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

_SUPERVISOR = (
    Path(__file__).resolve().parents[1]
    / "kazma-core"
    / "kazma_core"
    / "agent"
    / "graph_supervisor.py"
)


def _enable_runtime(tmp_path, monkeypatch, enabled: bool = True):
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.task_runtime_config import TASK_RUNTIME_ENABLED_KEY

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set(TASK_RUNTIME_ENABLED_KEY, bool(enabled), "agent")
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    return cs_mod, tl


def test_title_derived_target_matches_call_path_suffix():
    from kazma_core.agent.task_check import _matches_step
    from kazma_core.agent.task_ledger import LedgerStep

    step = LedgerStep(text="Save the final report to reports/monthly.md", kind="write")
    matching_call = {"name": "file_write", "arguments": {"path": "/workspace/reports/monthly.md"}}
    unrelated_call = {"name": "file_write", "arguments": {"path": "/workspace/reports/other.txt"}}

    assert _matches_step(step, matching_call)
    assert not _matches_step(step, unrelated_call)


@pytest.mark.asyncio
async def test_task_check_is_noop_when_runtime_off(tmp_path, monkeypatch):
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_check import task_check_node

    cs_mod, tl = _enable_runtime(tmp_path, monkeypatch, enabled=False)
    try:
        out = await task_check_node({"thread_id": "t-off", "messages": [{"role": "user", "content": "hi"}]})
        assert out == {"next_node": NodeName.RESPOND}
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_claim_verification_and_negative_controls(tmp_path, monkeypatch):
    """High 1: production-shaped ToolResult from tool_worker_node + every planted refusal."""
    import time as _time

    from kazma_core.agent.graph_tool_worker import tool_worker_node
    from kazma_core.agent.task_check import _verify_pending_claims
    from kazma_core.agent.task_ledger import LedgerStep, TaskLedger

    class _FakeExec:
        async def execute(self, name: str, args: dict):
            if name == "fail_tool":
                return {"content": "Error: denied", "is_error": True}
            return {"content": f"ok from {name}", "is_error": False}

    class _FakeTracer:
        def trace_tool_call(self, *a, **kw):
            return None

        def trace_tool_execution(self, *a, **kw):
            return None

    # Execute a real tool call through tool_worker_node (no hand-added iteration/completed_at).
    before_task = _time.time() - 5.0
    tw_pre = await tool_worker_node(
        {
            "thread_id": "t-verify",
            "messages": [{"role": "user", "content": "hi"}],
            "iteration": 1,
            "tool_calls_pending": [{"id": "c_pre", "name": "web_search", "arguments": {"q": "old"}}],
        },
        tool_executor=_FakeExec(),
        tracer=_FakeTracer(),
        allow_interrupt=False,
    )
    # Plant timestamp before task creation on c_pre.
    tw_pre["tool_results"]["c_pre"]["completed_at"] = before_task

    task_start = _time.time()
    tw1 = await tool_worker_node(
        {
            "thread_id": "t-verify",
            "messages": [{"role": "user", "content": "hi"}],
            "iteration": 1,
            "tool_calls_pending": [{"id": "c1", "name": "web_search", "arguments": {"q": "a"}}],
            "tool_results": tw_pre["tool_results"],
        },
        tool_executor=_FakeExec(),
        tracer=_FakeTracer(),
        allow_interrupt=False,
    )
    assert tw1["tool_results"]["c1"]["iteration"] == 1
    assert tw1["tool_results"]["c1"]["completed_at"] >= task_start

    led = TaskLedger(
        thread_id="t-verify",
        task_id="task-1",
        task_state="running",
        task_created_at=task_start,
        steps=[
            LedgerStep(
                text="Search", status="running", id="s1", kind="read", opened_at_iter=1,
                pending_claim={"kind": "read", "call_id": "c1"},
            ),
            LedgerStep(
                text="Save", status="pending", id="s2", kind="write", opened_at_iter=0,
                pending_claim={"kind": "write", "call_id": "c1"},  # s1's call -> refused
            ),
            LedgerStep(
                text="Write summary", status="pending", id="s3", kind="synthesis", opened_at_iter=0,
            ),
        ],
    )
    state = {"iteration": 2, "tool_results": dict(tw1["tool_results"])}
    accepted, refusals = _verify_pending_claims(led, state)
    assert accepted is True
    assert led.steps[0].status == "done"
    assert led.steps[0].evidence["call_id"] == "c1"
    # s2's claim named s1's call: refused (each call closes one step), and s2
    # becomes the running step.
    assert led.steps[1].status == "running"
    assert led.steps[1].opened_at_iter == 2
    assert any("already used" in r for r in refusals)

    # Side-by-side work (live burn-in, 2026-12-09): a call of this turn closes
    # the step it served, whether it ran before the step opened or before the
    # task was created (the model searched first and planned after). The old
    # rules refused both and the breaker stopped the task.
    state["tool_results"]["c_old_iter"] = {
        "tool_call_id": "c_old_iter", "name": "file_write", "content": "ok",
        "is_error": False, "iteration": 1, "completed_at": task_start - 5.0,
    }
    led.steps[1].pending_claim = {"kind": "write", "call_id": "c_old_iter"}
    acc_old, ref_old = _verify_pending_claims(led, state)
    assert acc_old is True and ref_old == [] and led.steps[1].status == "done"
    led.steps[1].status = "running"
    led.steps[1].evidence = {}

    # Planted refusal 2: missing iteration is refused.
    state["tool_results"]["c_no_iter"] = {
        "tool_call_id": "c_no_iter", "name": "file_write", "content": "ok",
        "is_error": False, "completed_at": task_start + 0.1,
    }
    led.steps[1].pending_claim = {"kind": "write", "call_id": "c_no_iter"}
    acc_ni, ref_ni = _verify_pending_claims(led, state)
    assert acc_ni is False and any("missing iteration" in r for r in ref_ni)

    # Planted refusal 3: a call this turn does not hold is refused.
    led.steps[1].pending_claim = {"kind": "write", "call_id": "c_not_here"}
    acc_nh, ref_nh = _verify_pending_claims(led, state)
    assert acc_nh is False and any("not found" in r for r in ref_nh)

    # Planted refusal 4: reused call_id is refused.
    led.steps[1].pending_claim = {"kind": "write", "call_id": "c1"}
    acc_re, ref_re = _verify_pending_claims(led, state)
    assert acc_re is False and any("already used" in r for r in ref_re)

    # Planted refusal 5: errored call_id from tool_worker_node is refused.
    tw_err = await tool_worker_node(
        {
            "thread_id": "t-verify",
            "messages": [{"role": "user", "content": "hi"}],
            "iteration": 2,
            "tool_calls_pending": [{"id": "c_err", "name": "fail_tool", "arguments": {}}],
            "tool_results": state["tool_results"],
        },
        tool_executor=_FakeExec(),
        tracer=_FakeTracer(),
        allow_interrupt=False,
    )
    state["tool_results"] = tw_err["tool_results"]
    led.steps[1].pending_claim = {"kind": "write", "call_id": "c_err"}
    acc_err, ref_err = _verify_pending_claims(led, state)
    assert acc_err is False and any("failed or was refused" in r for r in ref_err)

    # Now close s2 with a real iteration-2 call, advancing s3 (synthesis), then close s3.
    tw2 = await tool_worker_node(
        {
            "thread_id": "t-verify",
            "messages": [{"role": "user", "content": "hi"}],
            "iteration": 2,
            "tool_calls_pending": [{"id": "c2", "name": "file_write", "arguments": {}}],
            "tool_results": state["tool_results"],
        },
        tool_executor=_FakeExec(),
        tracer=_FakeTracer(),
        allow_interrupt=False,
    )
    state["tool_results"] = tw2["tool_results"]
    led.steps[1].pending_claim = {"kind": "write", "call_id": "c2"}
    acc2, _ = _verify_pending_claims(led, state)
    assert acc2 is True and led.steps[1].status == "done" and led.steps[2].status == "running"

    led.steps[2].pending_claim = {"kind": "synthesis", "output": "The search returned two sources. Both confirm the file was saved in the selected workspace."}
    acc3, _ = _verify_pending_claims(led, state)
    assert acc3 is True and led.steps[2].status == "done"


@pytest.mark.asyncio
async def test_no_plan_bounce_and_three_no_progress_stop(tmp_path, monkeypatch):
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_check import format_stopped_task_summary, task_check_node
    from kazma_core.agent.task_ledger import LedgerStep

    cs_mod, tl = _enable_runtime(tmp_path, monkeypatch, enabled=True)
    try:
        multi_ask = (
            "1. Search the latest AI news.\n"
            "2. Save a report to report.md.\n"
            "3. Summarize key findings."
        )
        # First pass: no plan, several asks, reply does not end with '?' -> bounce once.
        res1 = await task_check_node({
            "thread_id": "t-bounce",
            "messages": [
                {"role": "user", "content": multi_ask},
                {"role": "assistant", "content": "Here is a quick note."},
            ],
            "iteration": 1,
            "max_iterations": 15,
        })
        assert res1["next_node"] == NodeName.SUPERVISOR
        assert res1["no_plan_bounce"] == 1
        assert res1["task_check_nudge"] is True

        # Second pass with no_plan_bounce=1 -> passes to RESPOND (never loops).
        res2 = await task_check_node({
            "thread_id": "t-bounce",
            "messages": res1["messages"] + [{"role": "assistant", "content": "All answered above."}],
            "iteration": 2,
            "max_iterations": 15,
            "no_plan_bounce": 1,
        })
        assert res2["next_node"] == NodeName.RESPOND

        # Negative control: reply ending with '?' does NOT bounce.
        res_q = await task_check_node({
            "thread_id": "t-bounce-q",
            "messages": [
                {"role": "user", "content": multi_ask},
                {"role": "assistant", "content": "Which region should I focus on?"},
            ],
            "iteration": 1,
            "max_iterations": 15,
        })
        assert res_q["next_node"] == NodeName.RESPOND

        # Active task with 3 consecutive no-progress hops -> stops honestly.
        led = tl.get_ledger_store().get_or_create("t-noprog")
        led.task_id = "task-np"
        led.task_state = "running"
        led.goal = "Finish 2 steps"
        led.steps = [LedgerStep(text="Step 1", status="running", id="s1", kind="read")]
        tl.get_ledger_store().save(led)

        msgs = [{"role": "user", "content": "Go"}, {"role": "assistant", "content": "Thinking..."}]
        for hop in range(1, 4):
            r = await task_check_node({
                "thread_id": "t-noprog",
                "messages": msgs,
                "iteration": hop,
                "max_iterations": 15,
            })
            if hop < 3:
                assert r["next_node"] == NodeName.SUPERVISOR
                msgs = r["messages"]
            else:
                assert r["next_node"] == NodeName.RESPOND

        final_led = tl.get_ledger_store().active_for("t-noprog")
        assert final_led.task_state == "stopped"
        assert final_led.stop_reason == "no_progress"
        summary_en = format_stopped_task_summary(final_led, user_text="Finish 2 steps")
        assert "stopped" in summary_en.lower() and "no_progress" in summary_en
        summary_ar = format_stopped_task_summary(final_led, user_text="أكمل الخطوات")
        assert "توقّفت المهمة" in summary_ar
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
@pytest.mark.parametrize("lang_reply,expected_outcome", [
    ("yes", "keep_read_only"),
    ("no", "clear_read_only"),
    ("نعم", "keep_read_only"),
    ("لا", "clear_read_only"),
    # Typed without the hamza, or with ه for ة: still a yes.
    ("اجل", "keep_read_only"),
    ("للقراءه فقط", "keep_read_only"),
    ("also include Q4", "steer"),
])
async def test_read_only_conflict_question_and_answers(tmp_path, monkeypatch, lang_reply, expected_outcome):
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_check import apply_read_only_answer, task_check_node
    from kazma_core.agent.task_ledger import LedgerStep

    cs_mod, tl = _enable_runtime(tmp_path, monkeypatch, enabled=True)
    try:
        tid = f"t-ro-{expected_outcome}"
        led = tl.get_ledger_store().get_or_create(tid)
        led.task_id = "task-ro"
        led.task_state = "running"
        led.constraints = {"read_only": True, "asked": False}
        led.steps = [
            LedgerStep(text="Inspect logs", status="running", id="s1", kind="read"),
            LedgerStep(text="Write report", status="pending", id="s2", kind="write"),
        ]
        tl.get_ledger_store().save(led)

        res = await task_check_node({
            "thread_id": tid,
            "messages": [{"role": "user", "content": "Inspect logs and write report"}],
            "iteration": 1,
            "max_iterations": 15,
        })
        assert res["next_node"] == NodeName.RESPOND
        reloaded = tl.get_ledger_store().active_for(tid)
        assert reloaded.task_state == "waiting"
        assert reloaded.waiting_on == {"kind": "answer", "ref": "read_only"}

        outcome = apply_read_only_answer(reloaded, lang_reply)
        assert outcome == expected_outcome
        if expected_outcome == "keep_read_only":
            assert reloaded.steps[1].status == "blocked"
            assert reloaded.task_state == "running"
        elif expected_outcome == "clear_read_only":
            assert reloaded.constraints["read_only"] is False
            assert reloaded.steps[1].status == "pending"
            assert reloaded.task_state == "running"
        else:
            # Not an answer: the supervisor hands the words to the turn as a
            # steer. Only the store changes the inbox
            # (tests/test_steer_reaches_a_turn.py).
            assert reloaded.waiting_on == {"kind": "answer", "ref": "read_only"}
            assert reloaded.steer_inbox == []
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_token_budget_and_recursion_limit(tmp_path, monkeypatch):
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_check import task_check_node
    from kazma_core.agent.task_ledger import LedgerStep
    from kazma_core.agent.task_runtime_config import task_recursion_limit

    cs_mod, tl = _enable_runtime(tmp_path, monkeypatch, enabled=True)
    try:
        # Recursion limit = max_steps * 3 + 20 when runtime is on.
        assert task_recursion_limit(preset="standard") == 50 * 3 + 20
        assert task_recursion_limit(preset="long") == 300 * 3 + 20
        assert task_recursion_limit(preset="unrestricted") == 600 * 3 + 20

        # Token budget reached -> stopped, never done.
        led = tl.get_ledger_store().get_or_create("t-budget")
        led.task_id = "task-b"
        led.task_state = "running"
        led.budget = {"preset": "standard", "max_steps": 50, "max_active_s": 3600, "max_tokens": 1000, "max_cost_usd": 5.0}
        led.spend = {"steps": 2, "tokens": 1000, "cost_usd": 0.1, "unpriced_calls": 0, "active_s": 5.0}
        led.steps = [LedgerStep(text="Step 1", status="running", id="s1", kind="read")]
        tl.get_ledger_store().save(led)

        res = await task_check_node({
            "thread_id": "t-budget",
            "messages": [{"role": "user", "content": "Go"}],
            "iteration": 2,
            "max_iterations": 50,
        })
        assert res["next_node"] == NodeName.RESPOND
        after = tl.get_ledger_store().active_for("t-budget")
        assert after.task_state == "stopped"
        assert after.stop_reason.startswith("budget:max_tokens")
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_supervisor_forced_returns_set_exit_cause_and_task_check_stops(tmp_path, monkeypatch):
    """High 3: cost breaker, daily limits, and intent execute set exit_cause and TASK_CHECK stops before nudging."""
    from kazma_core.agent import turn_token_budget as _ttb
    from kazma_core.agent.graph_supervisor import supervisor_node
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_check import _resolve_exit_cause, task_check_node
    from kazma_core.agent.task_ledger import LedgerStep

    cs_mod, tl = _enable_runtime(tmp_path, monkeypatch, enabled=True)

    class _TrippedBreaker:
        def should_halt(self) -> bool:
            return True

    class _OkBreaker:
        def should_halt(self) -> bool:
            return False

    class _DummyAuthority:
        def check_context(self, *a, **kw):
            return {"action": "ok"}

    class _DummyTracer:
        def record_event(self, *a, **kw):
            return None

    try:
        # 1. Process-wide cost breaker -> exit_cause='budget' and TASK_CHECK stops without nudge.
        led = tl.get_ledger_store().get_or_create("t-breaker")
        led.task_id = "task-brk"
        led.task_state = "running"
        led.steps = [LedgerStep(text="Work", status="running", id="s1", kind="read")]
        tl.get_ledger_store().save(led)

        sup_out = await supervisor_node(
            {"thread_id": "t-breaker", "messages": [{"role": "user", "content": "Go"}], "iteration": 0},
            llm=None,  # type: ignore[arg-type]
            system_prompt="sys",
            tool_definitions=[],
            tool_executor=None,
            cost_breaker=_TrippedBreaker(),
            authority=_DummyAuthority(),
            tracer=_DummyTracer(),
        )
        assert sup_out["next_node"] == NodeName.RESPOND
        assert sup_out["exit_cause"] == "budget"

        chk_out = await task_check_node({**sup_out, "thread_id": "t-breaker", "iteration": 0, "max_iterations": 15})
        assert chk_out["next_node"] == NodeName.RESPOND
        assert chk_out["task_check_nudge"] is False
        after = tl.get_ledger_store().active_for("t-breaker")
        assert after.task_state == "stopped"
        assert after.stop_reason == "budget"
        assert int(after.counters.get("no_progress", 0)) == 0

        # 2. Install daily limit -> exit_cause='budget'.
        monkeypatch.setattr(_ttb, "daily_limit_check", lambda: {"over": True, "spent": 10.0, "limit": 5.0})
        sup_daily = await supervisor_node(
            {"thread_id": "t-daily", "messages": [{"role": "user", "content": "Go"}], "iteration": 0},
            llm=None,  # type: ignore[arg-type]
            system_prompt="sys",
            tool_definitions=[],
            tool_executor=None,
            cost_breaker=_OkBreaker(),
            authority=_DummyAuthority(),
            tracer=_DummyTracer(),
        )
        assert sup_daily["exit_cause"] == "budget"

        # 3. Person daily limit -> exit_cause='budget'.
        monkeypatch.setattr(_ttb, "daily_limit_check", lambda: {"over": False})
        from kazma_core.spaces import daily_limits as _pl

        monkeypatch.setattr(_pl, "may_apply", lambda: True)
        monkeypatch.setattr(_pl, "verdict", lambda: {"over": True, "spent": 2.0, "limit": 1.0})
        monkeypatch.setattr(_pl, "on_own_key", lambda _p: False)
        monkeypatch.setattr(_pl, "refusal_text", lambda _u, _m: "Limit reached")
        sup_person = await supervisor_node(
            {"thread_id": "t-person", "messages": [{"role": "user", "content": "Go"}], "iteration": 0},
            llm=None,  # type: ignore[arg-type]
            system_prompt="sys",
            tool_definitions=[],
            tool_executor=None,
            cost_breaker=_OkBreaker(),
            authority=_DummyAuthority(),
            tracer=_DummyTracer(),
        )
        assert sup_person["exit_cause"] == "budget"

        # 4. Intent execute handler -> exit_cause='terminal' and TASK_CHECK stops without nudge.
        led_t = tl.get_ledger_store().get_or_create("t-term")
        led_t.task_id = "task-term"
        led_t.task_state = "running"
        led_t.steps = [LedgerStep(text="Work", status="running", id="s1", kind="read")]
        tl.get_ledger_store().save(led_t)
        chk_term = await task_check_node({
            "thread_id": "t-term",
            "messages": [{"role": "user", "content": "Go"}, {"role": "assistant", "content": "Handled."}],
            "exit_cause": "terminal",
            "iteration": 1,
            "max_iterations": 15,
        })
        assert chk_term["next_node"] == NodeName.RESPOND
        assert tl.get_ledger_store().active_for("t-term").stop_reason == "terminal"

        # 5. Negative control: last assistant message WITH tool_calls must NOT infer model_done.
        assert _resolve_exit_cause({
            "messages": [{"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "function": {"name": "x"}}]}],
            "iteration": 1,
            "max_iterations": 15,
        }) != "model_done"
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_active_time_freezes_while_waiting_on_user(tmp_path, monkeypatch):
    """High 2: a read-only question answered an hour later does not exhaust max_active_s."""
    from kazma_core.agent import task_check as tc_mod
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_ledger import LedgerStep

    cs_mod, tl = _enable_runtime(tmp_path, monkeypatch, enabled=True)
    fake_now = [1000.0]
    monkeypatch.setattr(tc_mod.time, "time", lambda: fake_now[0])

    try:
        led = tl.get_ledger_store().get_or_create("t-wait-clock")
        led.task_id = "task-clock"
        led.task_state = "running"
        led.task_created_at = 1000.0
        led.budget = {"preset": "standard", "max_steps": 50, "max_active_s": 3600, "max_tokens": 2_500_000, "max_cost_usd": 5.0}
        led.spend = {"steps": 1, "tokens": 100, "cost_usd": 0.01, "unpriced_calls": 0, "active_s": 0.0, "running_since": 1000.0}
        led.steps = [LedgerStep(text="Write file", status="running", id="s1", kind="write")]
        tl.get_ledger_store().save(led)

        # At second 10, TASK_CHECK asks the read-only question and enters waiting.
        fake_now[0] = 1010.0
        res_wait = await tc_mod.task_check_node({
            "thread_id": "t-wait-clock",
            "messages": [{"role": "user", "content": "Save report"}, {"role": "assistant", "content": "Working"}],
            "read_only": True,
            "iteration": 1,
            "max_iterations": 50,
        })
        assert res_wait["next_node"] == NodeName.RESPOND
        mid = tl.get_ledger_store().active_for("t-wait-clock")
        assert mid.task_state == "waiting"
        assert mid.spend["active_s"] == pytest.approx(10.0)
        assert mid.spend["running_since"] == 0.0

        # Person answers an hour (3600s) later -> waiting time does NOT count.
        fake_now[0] = 4610.0
        outcome = tc_mod.apply_read_only_answer(mid, "no")
        assert outcome == "clear_read_only"
        tl.get_ledger_store().save(mid)

        # 5 seconds of active work later, active_s is ~15s (not 3615s) -> task keeps running!
        fake_now[0] = 4615.0
        res_after = await tc_mod.task_check_node({
            "thread_id": "t-wait-clock",
            "messages": [{"role": "user", "content": "no"}, {"role": "assistant", "content": "Continuing"}],
            "iteration": 2,
            "max_iterations": 50,
        })
        assert res_after["next_node"] == NodeName.SUPERVISOR
        after = tl.get_ledger_store().active_for("t-wait-clock")
        assert after.task_state == "running"
        assert after.spend["active_s"] == pytest.approx(15.0)

        # Negative control: 3600s of RUNNING time (not waiting) DOES stop as budget:max_active_s.
        fake_now[0] = 4615.0 + 3600.0
        res_over = await tc_mod.task_check_node({
            "thread_id": "t-wait-clock",
            "messages": [{"role": "user", "content": "no"}, {"role": "assistant", "content": "Still running"}],
            "iteration": 3,
            "max_iterations": 50,
        })
        assert res_over["next_node"] == NodeName.RESPOND
        stopped = tl.get_ledger_store().active_for("t-wait-clock")
        assert stopped.task_state == "stopped"
        assert stopped.stop_reason.startswith("budget:max_active_s")
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_recursion_limit_presets_and_unrestricted_owner_gate(tmp_path, monkeypatch):
    """High 5: an active task uses its frozen budget; a turn with no task uses the Settings hop count.

    An unknown preset does not become Standard. ``/long`` stores long and
    ``/unrestricted`` stores unrestricted (space owners only).
    """
    import json as _json

    from kazma_core.agent.capacity_commands import apply_capacity_command
    from kazma_core.agent.task_driver import _apply_runtime_config
    from kazma_core.agent.task_plan_tool import _execute_task_plan
    from kazma_core.agent.task_runtime_config import (
        baseline_recursion_limit,
        task_recursion_limit,
    )
    from kazma_core.safety.hitl import _current_thread_id

    cs_mod, tl = _enable_runtime(tmp_path, monkeypatch, enabled=True)
    try:
        # 1. No active task: the Settings formula, not a preset's hop count.
        assert baseline_recursion_limit(40) == 220
        assert baseline_recursion_limit(15) == 100
        # An unknown preset does not collapse to Standard's hop count.
        assert task_recursion_limit(preset="research") is None
        assert task_recursion_limit(preset="custom") is None
        # 'mission' is the long preset.
        assert task_recursion_limit(preset="mission") == 300 * 3 + 20

        # _apply_runtime_config does NOT clobber caller limit when no active task exists.
        cfg_no_task = _apply_runtime_config({"recursion_limit": 500}, thread_id="t-no-task", runtime_on=True)
        assert cfg_no_task["recursion_limit"] == 500

        # 2. /long on -> task_plan(create) freezes 'long' preset -> driver uses 920.
        apply_capacity_command("t-long-p", "/long on", actor="tester")
        tok = _current_thread_id.set("t-long-p")
        try:
            r = _json.loads(await _execute_task_plan(action="create", steps=[{"title": "Do work", "kind": "read"}]))
            assert r["ok"] is True
        finally:
            _current_thread_id.reset(tok)
        led_long = tl.get_ledger_store().active_for("t-long-p")
        assert led_long.budget["preset"] == "long"
        assert task_recursion_limit(max_steps=int(led_long.budget["max_steps"])) == 300 * 3 + 20
        cfg_long = _apply_runtime_config({"recursion_limit": 100}, thread_id="t-long-p", runtime_on=True)
        assert cfg_long["recursion_limit"] == 300 * 3 + 20

        # 3. /unrestricted -> 'unrestricted' preset (1820).
        apply_capacity_command("t-unres-p", "/unrestricted", actor="owner")
        tok2 = _current_thread_id.set("t-unres-p")
        try:
            r2 = _json.loads(await _execute_task_plan(action="create", steps=[{"title": "Big work", "kind": "read"}]))
            assert r2["ok"] is True
        finally:
            _current_thread_id.reset(tok2)
        led_u = tl.get_ledger_store().active_for("t-unres-p")
        assert led_u.budget["preset"] == "unrestricted"
        assert task_recursion_limit(max_steps=int(led_u.budget["max_steps"])) == 600 * 3 + 20

        # 4. Negative control: when Spaces is enforced, non-owner is refused /unrestricted.
        from kazma_core.spaces import identity as sp_id
        from kazma_core.spaces import scope as sp_scope

        monkeypatch.setattr(sp_scope, "spaces_enforced", lambda: True)
        monkeypatch.setattr(sp_scope, "current_scope", lambda: sp_scope.Scope(space_id="sp1", asker="member1"))
        monkeypatch.setattr(sp_id, "owns_space", lambda acc, sp: False)
        refused = apply_capacity_command("t-member-unres", "/unrestricted", actor="member1")
        assert refused.action == "error"
        assert "space owners" in refused.reply.lower()
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_stopped_replaces_done_unpriced_on_done_and_synthesis_strictness(tmp_path, monkeypatch):
    """M10 & M11: stopped reply replaces model's 'done', unpriced note on done+stopped,
    synthesis cap on create, artifact must be created by this task, no raw tool output in evidence."""
    import time as _time

    from kazma_core.agent.graph_respond import respond_node
    from kazma_core.agent.task_check import _verify_pending_claims
    from kazma_core.agent.task_ledger import LedgerStep, TaskLedger
    from kazma_core.agent.task_plan_tool import _execute_task_plan
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect
    from kazma_core.safety.hitl import _current_thread_id

    cs_mod, tl = _enable_runtime(tmp_path, monkeypatch, enabled=True)
    try:
        # M10a: stopped task replaces the model's "All done!" claim with honest stopped summary.
        store = tl.get_ledger_store()
        led_stop = store.get_or_create("t-m10-stop")
        led_stop.task_id = "task-stop"
        led_stop.task_state = "stopped"
        led_stop.stop_reason = "budget:max_tokens"
        led_stop.spend["unpriced_calls"] = 2
        led_stop.steps = [LedgerStep(text="Step 1", status="running", id="s1", kind="read")]
        store.save(led_stop)

        # The task ran in this turn (turn_tasks): its summary is this turn's
        # to say. A later turn keeps its own answer
        # (tests/test_stopped_task_said_once.py).
        out_stop = await respond_node(
            {
                "thread_id": "t-m10-stop",
                "turn_uid": "turn-m10-stop",
                "turn_tasks": {"turn": "turn-m10-stop", "live": ["task-stop"], "ended": []},
                "messages": [
                    {"role": "user", "content": "Finish the audit"},
                    {"role": "assistant", "content": "All done! Everything is complete."},
                ],
            },
            llm=None,  # type: ignore[arg-type]
        )
        final_stop = out_stop["messages"][-1]["content"]
        assert "All done!" not in final_stop
        assert "Task stopped before completion" in final_stop
        assert "2 model calls had no configured price" in final_stop

        # M10b: done task with unpriced_calls > 0 includes the unpriced sentence.
        led_done = store.get_or_create("t-m10-done")
        led_done.task_id = "task-done"
        led_done.task_state = "done"
        led_done.spend["unpriced_calls"] = 3
        led_done.steps = [LedgerStep(text="Step 1", status="done", id="s1", kind="read")]
        led_done.complete()
        store.save(led_done)

        out_done = await respond_node(
            {
                "thread_id": "t-m10-done",
                "turn_uid": "turn-m10-done",
                "turn_tasks": {"turn": "turn-m10-done", "live": ["task-done"], "ended": []},
                "messages": [
                    {"role": "user", "content": "Summarize"},
                    {"role": "assistant", "content": "Here is the final report."},
                ],
            },
            llm=None,  # type: ignore[arg-type]
        )
        final_done = out_done["messages"][-1]["content"]
        assert "Here is the final report." in final_done
        assert "3 model calls had no configured price" in final_done

        # M11a: create refuses >2 synthesis steps.
        tok = _current_thread_id.set("t-m11-cap")
        try:
            with pytest.raises(RefusedBeforeEffect):
                await _execute_task_plan(
                    action="create",
                    steps=[
                        {"title": "Synth 1", "kind": "synthesis"},
                        {"title": "Synth 2", "kind": "synthesis"},
                        {"title": "Synth 3", "kind": "synthesis"},
                    ],
                )
        finally:
            _current_thread_id.reset(tok)

        # M11b: bogus mention of 'notes.md' in a short string is refused; real created artifact accepted;
        # and read/write evidence never stores raw tool output.
        now = _time.time()
        led_ev = TaskLedger(
            thread_id="t-m11-ev",
            task_id="task-ev",
            task_state="running",
            task_created_at=now,
            steps=[
                LedgerStep(
                    text="Read secret", status="running", id="s1", kind="read", opened_at_iter=1,
                    pending_claim={"kind": "read", "call_id": "c_raw"},
                ),
                LedgerStep(
                    text="Synth", status="pending", id="s2", kind="synthesis", opened_at_iter=0,
                ),
            ],
        )
        state = {
            "iteration": 1,
            "tool_results": {
                "c_raw": {
                    "tool_call_id": "c_raw", "name": "read_file",
                    "content": "RAW_TOOL_PAYLOAD_MUST_NOT_BE_STORED_IN_EVIDENCE",
                    "is_error": False, "iteration": 1, "completed_at": now + 0.1,
                },
            },
        }
        acc, _ = _verify_pending_claims(led_ev, state)
        assert acc is True
        assert "RAW_TOOL_PAYLOAD_MUST_NOT_BE_STORED_IN_EVIDENCE" not in led_ev.steps[0].evidence["summary"]

        # s2 is now running; short claim naming uncreated 'notes.md' MUST be refused.
        led_ev.steps[1].pending_claim = {"kind": "synthesis", "output": "See notes.md"}
        acc_bogus, ref_bogus = _verify_pending_claims(led_ev, state)
        assert acc_bogus is False and ref_bogus

        # Once a write tool in this task actually created 'notes.md', the artifact claim succeeds.
        state["tool_results"]["c_write"] = {
            "tool_call_id": "c_write", "name": "file_write",
            "content": "Wrote 512 bytes to notes.md",
            "is_error": False, "iteration": 2, "completed_at": now + 0.2,
        }
        led_ev.steps[1].pending_claim = {"kind": "synthesis", "output": "See notes.md"}
        acc_real, _ = _verify_pending_claims(led_ev, state)
        assert acc_real is True and led_ev.steps[1].status == "done"
    finally:
        cs_mod.get_config_store().delete("agent.task_runtime.enabled")
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    found: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            found[child] = node
    return found


def _swallows_store_errors(node: ast.Try) -> bool:
    """True when a handler catches the errors a ledger read raises."""
    for handler in node.handlers:
        kind = handler.type
        names: list[str] = []
        if kind is None:
            return True
        if isinstance(kind, ast.Name):
            names = [kind.id]
        elif isinstance(kind, ast.Tuple):
            names = [elt.id for elt in kind.elts if isinstance(elt, ast.Name)]
        if {"Exception", "BaseException", "OSError"} & set(names):
            return True
    return False


def _is_stop_gen_read(node: ast.AST) -> bool:
    """A call, or the method object handed to ``asyncio.to_thread``."""
    if isinstance(node, ast.Attribute) and node.attr == "latest_stop_gen":
        return True
    if isinstance(node, ast.Name) and node.id == "latest_stop_gen":
        return True
    return False


def stop_gen_reads_outside_a_try(tree: ast.AST) -> list[int]:
    """Lines where ``latest_stop_gen`` is read and no handler swallows a store error.

    The opening read passes the method to ``asyncio.to_thread``; it is not a
    call of its own. A planted bare read is the control.
    """
    parents = _parents(tree)
    exposed: set[int] = set()
    for node in ast.walk(tree):
        if not _is_stop_gen_read(node):
            continue
        cur: ast.AST | None = parents.get(node)
        covered = False
        while cur is not None:
            if isinstance(cur, ast.Try) and _swallows_store_errors(cur):
                covered = True
                break
            cur = parents.get(cur)
        if not covered:
            exposed.add(node.lineno)
    return sorted(exposed)


_PLANTED_STOP_GEN = (
    "async def supervisor_node():\n"
    "    await asyncio.to_thread(store.latest_stop_gen, tid)\n"
)


@pytest.mark.asyncio
async def test_a_stop_gen_read_error_does_not_fail_the_turn(tmp_path, monkeypatch, caplog):
    """A ledger database error on the opening stop-generation read does not
    fail the turn, with the switch off or on. The read is logged and the
    turn goes on."""
    import sqlite3

    from kazma_core.agent.graph_supervisor import supervisor_node
    from kazma_core.agent.state import NodeName

    class _TrippedBreaker:
        def should_halt(self) -> bool:
            return True

    class _DummyAuthority:
        def check_context(self, *a, **kw):
            return {"action": "ok"}

    class _DummyTracer:
        def record_event(self, *a, **kw):
            return None

    def _boom(self, thread_id: str) -> int:
        raise sqlite3.OperationalError("planted ledger down")

    for enabled in (False, True):
        cs_mod, tl = _enable_runtime(tmp_path, monkeypatch, enabled=enabled)
        monkeypatch.setattr(tl.TaskLedgerStore, "latest_stop_gen", _boom)
        try:
            caplog.clear()
            with caplog.at_level("WARNING"):
                out = await supervisor_node(
                    {
                        "thread_id": "t-ledger-down",
                        "messages": [{"role": "user", "content": "Go"}],
                        "iteration": 0,
                    },
                    llm=None,  # type: ignore[arg-type]
                    system_prompt="sys",
                    tool_definitions=[],
                    tool_executor=None,
                    cost_breaker=_TrippedBreaker(),
                    authority=_DummyAuthority(),
                    tracer=_DummyTracer(),
                )
            assert out["next_node"] == NodeName.RESPOND
            assert any(
                rec.levelname == "WARNING" and "stop generation could not be read" in rec.message
                for rec in caplog.records
            )
        finally:
            tl.reset_ledger_store()
            cs_mod.reset_config_store()


def test_every_stop_gen_read_sits_inside_a_try():
    """Both supervisor reads of the stop generation are inside a try. A planted
    bare read is the control."""
    assert stop_gen_reads_outside_a_try(ast.parse(_PLANTED_STOP_GEN)) == [2]
    tree = ast.parse(_SUPERVISOR.read_text(encoding="utf-8"), filename=str(_SUPERVISOR))
    assert stop_gen_reads_outside_a_try(tree) == []


def test_approval_clock_counts_only_the_unrecorded_tail(tmp_path, monkeypatch):
    from kazma_core.agent import task_check, task_parking

    cs, tl = _enable_runtime(tmp_path, monkeypatch)
    now = [1000.0]
    monkeypatch.setattr(task_parking.time, "time", lambda: now[0])
    try:
        store = tl.get_ledger_store()
        led = store.get_or_create("clock")
        led.task_id, led.task_state = "job", "running"
        led.task_created_at = now[0]
        led.spend = {"active_s": 0.0, "running_since": now[0]}
        led.budget = {"max_active_s": 120}
        now[0] += 100
        task_check._accrue_active_time(led)
        assert store.save(led)
        task_parking.record_active_seconds("clock", 100)
        assert task_parking.park_task_for_approval("clock", "gate")[0]
        parked = store.active_for("clock")
        now[0] += 3600
        assert task_parking.resume_parked_task("clock")
        now[0] += 10
        resumed = store.active_for("clock")
        task_check._accrue_active_time(resumed)
        assert resumed.spend["active_s"] == 110
        assert parked.spend["active_s"] == 100 and parked.spend["running_since"] == 0
        assert not task_check._budget_exceeded_reason(resumed)
        assert store.save(resumed)
        now[0] += 11
        task_parking.record_active_seconds("clock", 21)
        ended = store.active_for("clock")
        assert ended.spend["active_s"] == 121
        assert task_check._budget_exceeded_reason(ended).startswith("budget:max_active_s")
    finally:
        tl.reset_ledger_store()
        cs.reset_config_store()


async def test_checkpoint_resume_discards_the_pre_crash_clock(tmp_path, monkeypatch):
    from kazma_core.agent import task_check
    from kazma_core.agent.task_driver import SurfaceProfile, drive_turn

    cs, tl = _enable_runtime(tmp_path, monkeypatch)
    now = [5000.0]
    monkeypatch.setattr(task_check.time, "time", lambda: now[0])
    store = tl.get_ledger_store()

    class Graph:
        async def ainvoke(self, inp, config):
            assert inp is None
            now[0] += 10
            led = store.active_for("boot")
            task_check._accrue_active_time(led)
            assert store.save(led)
            now[0] += 5
            return {}

    try:
        led = store.get_or_create("boot")
        led.task_id, led.task_state = "job", "running"
        led.spend = {"active_s": 100, "running_since": 1100}
        assert store.save(led)
        await drive_turn(graph=Graph(), graph_input=None, thread_id="boot", config={},
                         surface=SurfaceProfile(name="web"), wrap_workspace=False, enforce_budget=False)
        spent = store.active_for("boot").spend
        assert spent["active_s"] == 115 and spent["running_since"] == 0
    finally:
        tl.reset_ledger_store()
        cs.reset_config_store()
