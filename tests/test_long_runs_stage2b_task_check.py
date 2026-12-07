"""Stage 2b tests: TASK_CHECK node, claim verification, budgets, read-only, recursion limit."""

from __future__ import annotations

import pytest


def _enable_runtime(tmp_path, monkeypatch, enabled: bool = True):
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.task_runtime_config import TASK_RUNTIME_ENABLED_KEY

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    if enabled:
        cs_mod.get_config_store().set(TASK_RUNTIME_ENABLED_KEY, True, "agent")
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    return cs_mod, tl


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
    from kazma_core.agent.task_check import _verify_pending_claims
    from kazma_core.agent.task_ledger import LedgerStep, TaskLedger

    led = TaskLedger(
        thread_id="t-verify",
        task_id="task-1",
        task_state="running",
        steps=[
            LedgerStep(
                text="Search", status="running", id="s1", kind="read", opened_at_iter=1,
                pending_claim={"kind": "read", "call_id": "c1"},
            ),
            LedgerStep(
                text="Save", status="pending", id="s2", kind="write", opened_at_iter=2,
                pending_claim={"kind": "write", "call_id": "c1"},  # reused call_id -> refused
            ),
            LedgerStep(
                text="Write summary", status="pending", id="s3", kind="synthesis",
                pending_claim={"kind": "synthesis", "output": "S" * 220},
            ),
        ],
    )
    state = {
        "iteration": 2,
        "tool_results": {
            "c1": {"tool_call_id": "c1", "name": "web_search", "content": "found 5 results", "is_error": False, "iteration": 1},
        },
    }
    accepted, refusals = _verify_pending_claims(led, state)
    assert accepted is True
    assert led.steps[0].status == "done"
    assert led.steps[0].evidence["call_id"] == "c1"
    # Reused call_id for s2 was refused!
    assert led.steps[1].status == "running"  # advanced to running since s1 closed
    assert any("already used" in r for r in refusals)
    # Synthesis s3 closed on >=200-char output with no tool!
    assert led.steps[2].status == "done"

    # Negative control: errored/refused call_id is refused.
    led.steps[1].pending_claim = {"kind": "write", "call_id": "c_err"}
    state["tool_results"]["c_err"] = {
        "tool_call_id": "c_err", "name": "file_write", "content": "Error: denied", "is_error": True, "iteration": 2,
    }
    accepted2, refusals2 = _verify_pending_claims(led, state)
    assert accepted2 is False
    assert led.steps[1].status == "running"
    assert any("failed or was refused" in r for r in refusals2)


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
            assert reloaded.waiting_on == {"kind": "answer", "ref": "read_only"}
            assert reloaded.steer_inbox == [lang_reply]
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_token_budget_and_recursion_limit(tmp_path, monkeypatch):
    from kazma_core.agent.long_task import derive_recursion_limit
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_check import task_check_node
    from kazma_core.agent.task_ledger import LedgerStep

    cs_mod, tl = _enable_runtime(tmp_path, monkeypatch, enabled=True)
    try:
        # Recursion limit = max_steps * 3 + 20 when runtime is on.
        assert derive_recursion_limit(15, preset="standard") == 50 * 3 + 20
        assert derive_recursion_limit(15, preset="long") == 300 * 3 + 20
        assert derive_recursion_limit(15, preset="unrestricted") == 600 * 3 + 20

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
