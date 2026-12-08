"""Stage 3c: Approvals, parking, task gate TTL (§30 J), and EffectUncertain (§30 G)."""

from __future__ import annotations

import time
from typing import Any

import pytest


def test_task_gate_ttl_uses_approval_wait_hours_when_runtime_on_and_default_when_off(tmp_path, monkeypatch):
    """§30 J gate test: active runtime task gets approval_wait_hours TTL; switch off gets 30 min."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.safety import hitl_gates as hg

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    hg.set_db_path_for_tests(str(tmp_path / "hitl_gates.db"))
    cs_mod.reset_config_store()
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    try:
        # 1. Switch ON + active runtime task -> 24h (or configured 12h) TTL.
        cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
        cs_mod.get_config_store().set("agent.task_runtime.approval_wait_hours", 12, "agent")
        led = store.get_or_create("t-gate-ttl-on")
        led.task_id = "task-ttl-1"
        led.task_state = "running"
        store.save(led)

        t0 = time.time()
        row_on = hg.register_gate(
            hg.GateRow(
                gate_id="g-ttl-on",
                thread_id="t-gate-ttl-on",
                tool="shell_exec",
                args_json='{"command": "echo hi"}',
            )
        )
        assert row_on.expires_at is not None
        ttl_on = row_on.expires_at - t0
        assert 11.9 * 3600 <= ttl_on <= 12.1 * 3600

        # 2. Negative control: switch OFF -> standard 30-min TTL.
        cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
        t1 = time.time()
        row_off = hg.register_gate(
            hg.GateRow(
                gate_id="g-ttl-off",
                thread_id="t-gate-ttl-on",
                tool="shell_exec",
                args_json='{"command": "echo hi2"}',
            )
        )
        assert row_off.expires_at is not None
        ttl_off = row_off.expires_at - t1
        assert 1700 <= ttl_off <= 1900
    finally:
        hg.set_db_path_for_tests(None)
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_approval_past_window_parks_sends_one_notice_and_expires_after_wait_hours(tmp_path, monkeypatch):
    """Spec §6 & §16 (stage 3): passing approval_timeout_seconds parks the task,
    sends ONE EN/AR message to origin chat, keeps gate pending; after approval_wait_hours
    expires and marks stopped (approval_expired)."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent import task_parking as tp
    from kazma_ui import hitl_timeout as ht

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    cs_mod.get_config_store().set("agent.task_runtime.approval_wait_hours", 2, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    notices: list[tuple[str, str, str]] = []
    tp._register_parking_notifier(lambda p, c, t: (notices.append((p, c, t)), True)[1])
    try:
        for tid, goal, expected_word in (
            ("t-park-en", "Deploy release to staging", "Paused at step 2 of 3"),
            ("t-park-ar", "انشر الإصدار على بيئة التجارب", "توقفت المهمة عند الخطوة 2 من 3"),
        ):
            led = store.get_or_create(tid)
            led.task_id = f"task-{tid}"
            led.task_state = "running"
            led.goal = goal
            led.origin = {"platform": "telegram", "chat": f"chat-{tid}"}
            led.steps = [
                tl.LedgerStep(text="Step 1", status="done", id="s1", kind="read"),
                tl.LedgerStep(text="Step 2", status="running", id="s2", kind="external"),
                tl.LedgerStep(text="Step 3", status="pending", id="s3", kind="synthesis"),
            ]
            store.save(led)

            # First tick past 300s window -> parks and sends ONE notice.
            act1 = await ht._handle_task_approval_window(tid, {"gate_id": f"gate-{tid}"}, age_s=400.0)
            assert act1 == "parked"
            cur = store.active_for(tid)
            assert cur is not None
            assert cur.task_state == "waiting"
            assert cur.waiting_on.get("kind") == "approval"
            assert cur.waiting_on.get("ref") == f"gate-{tid}"

            # Second tick still inside 2h -> still parked, NO duplicate notice.
            act2 = await ht._handle_task_approval_window(tid, {"gate_id": f"gate-{tid}"}, age_s=1800.0)
            assert act2 == "parked"

            # After 2h (7200s) -> expired.
            act3 = await ht._handle_task_approval_window(tid, {"gate_id": f"gate-{tid}"}, age_s=7201.0)
            assert act3 == "expired"
            denied: list[str] = []
            async def _deny(graph, thread_id, timeout_s):
                denied.append(thread_id)
            monkeypatch.setattr(ht, "_auto_deny", _deny)
            gen_before = store.active_for(tid).stop_gen
            await ht._time_out(None, tid, 300.0, act3)
            # The 3a-3f review: an expired task approval stops the task with no
            # deny resume (that gave the model one more turn with tools).
            assert denied == []
            assert store.active_for(tid).stop_gen == gen_before + 1
            stopped = store.active_for(tid)
            assert stopped is not None
            assert stopped.task_state == "stopped"
            assert stopped.stop_reason == "approval_expired"
            assert stopped.waiting_on == {}

        assert len(notices) == 2
        assert "Paused at step 2 of 3" in notices[0][2]
        assert "توقفت المهمة عند الخطوة 2 من 3" in notices[1][2]
    finally:
        tp._register_parking_notifier(None)
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


@pytest.mark.asyncio
async def test_drive_turn_parks_on_interrupt_stops_active_s_and_resumes_from_another_mouth(tmp_path, monkeypatch):
    """Spec §6 & §16 (stage 3): approval interrupt parks task, stops active_s,
    and resumes cleanly from a different mouth (web -> telegram)."""
    from langgraph.types import Command

    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.task_driver import SurfaceProfile, drive_turn

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    cs_mod.get_config_store().set("agent.task_runtime.enabled", True, "agent")
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    tid = "t-cross-mouth-1"
    led = store.get_or_create(tid)
    led.task_id = "task-cm-1"
    led.task_state = "running"
    led.origin = {"platform": "web", "chat": tid}
    store.save(led)

    class _InterruptThenFinishGraph:
        def __init__(self) -> None:
            self.calls = 0

        async def ainvoke(self, inp: Any, cfg: dict[str, Any]) -> dict[str, Any]:
            self.calls += 1
            if self.calls == 1:
                return {"__interrupt__": [{"interrupt_id": "gate-cm-1", "tool": "shell_exec"}]}
            return {"messages": [{"role": "assistant", "content": "Resumed and finished."}]}

    graph = _InterruptThenFinishGraph()
    try:
        # Started on web -> parks at interrupt.
        out1 = await drive_turn(
            graph=graph,
            thread_id=tid,
            graph_input={"messages": [{"role": "user", "content": "Run deploy"}]},
            config={"configurable": {"thread_id": tid}},
            surface=SurfaceProfile(name="web", streams=False),
            origin={"platform": "web", "chat": tid},
            enforce_budget=False,
            wrap_workspace=False,
        )
        assert out1.parked is True
        parked_led = store.active_for(tid)
        assert parked_led is not None
        assert parked_led.task_state == "waiting"
        assert parked_led.waiting_on.get("kind") == "approval"
        active_at_park = float(parked_led.spend.get("active_s") or 0.0)
        assert active_at_park >= 0.0

        # Approved on telegram (different mouth) -> resumes back to running and finishes.
        out2 = await drive_turn(
            graph=graph,
            thread_id=tid,
            graph_input=Command(resume={"approved": True}),
            config={"configurable": {"thread_id": tid}},
            surface=SurfaceProfile(name="telegram", streams=False),
            origin={"platform": "telegram", "chat": "tg-999"},
            enforce_budget=False,
            wrap_workspace=False,
        )
        assert out2.parked is False
        resumed_led = store.active_for(tid)
        assert resumed_led is not None
        assert resumed_led.task_state == "running"
        assert resumed_led.waiting_on == {}
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_effect_uncertain_parks_without_retry_and_answers_en_ar(tmp_path, monkeypatch):
    """Spec §6 & §30 G: unknown outcome parks without retrying and accepts EN/AR answers."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent import task_parking as tp

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")

    try:
        led = store.get_or_create("t-eff-1")
        led.task_id = "task-eff-1"
        led.task_state = "running"
        led.goal = "Send summary email"
        led.steps = [
            tl.LedgerStep(text="Send email", status="running", id="s1", kind="external"),
            tl.LedgerStep(text="Report back", status="pending", id="s2", kind="synthesis"),
        ]
        store.save(led)

        parked, q = tp._park_task_effect_uncertain("t-eff-1", "eff-99", tool_name="email_send", step_id="s1")
        assert parked is not None
        assert parked.task_state == "waiting"
        assert parked.waiting_on["kind"] == "effect_uncertain"
        assert "retry, mark done, or skip" in q

        # Unrelated steering text does NOT clear the wait.
        assert tp._apply_effect_uncertain_answer(parked, "Also cc Ahmed") is None
        assert parked.task_state == "waiting"

        # "mark done" resolves s1 as done and advances s2 to running.
        assert tp._apply_effect_uncertain_answer(parked, "mark done") == "done"
        assert parked.task_state == "running"
        assert parked.waiting_on == {}
        assert parked.steps[0].status == "done"
        assert parked.steps[1].status == "running"
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_an_approval_answer_never_resumes_an_unknown_outcome_park(tmp_path, monkeypatch):
    """The 3a-3f review (2026-12-08): any approval Command resumed a task parked
    on an unknown outcome, so the send could go on without the person's retry.
    Only an approval park resumes; the control is an approval park."""
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent import task_parking as tp

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    store = tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    try:
        for tid, wait in (("t-eff", {"kind": "effect_uncertain", "ref": "eff-1", "tool": "email_send"}),
                          ("t-appr", {"kind": "approval", "ref": "gate-1"})):
            led = store.get_or_create(tid)
            led.task_id, led.task_state, led.waiting_on = f"task-{tid}", "waiting", wait
            store.save(led)
        assert tp.resume_parked_task("t-eff") is False
        assert store.active_for("t-eff").task_state == "waiting"
        assert tp.resume_parked_task("t-appr") is True
        assert store.active_for("t-appr").task_state == "running"
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
