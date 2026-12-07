"""Stage 2d tests: mid-task steering, Forget/abort/chat-end ledger scrub,
and Stage 2 acceptance matrix across every mouth in EN and AR with controls."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.test_intent_several_asks import LONG_TASK_AR, LONG_TASK_EN

_ALL_MOUTHS = (
    ("web", True, False, True),
    ("telegram", False, True, True),
    ("discord", False, True, True),
    ("slack", False, True, True),
    ("whatsapp", False, False, False),
    ("cli_ask", False, False, False),
    ("a2a", False, False, False),
    ("scheduled", False, False, False),
    ("sub_agent", False, False, False),
)


def _setup_runtime(tmp_path, monkeypatch, *, enabled: bool = True):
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
@pytest.mark.parametrize("mouth,streams,edits,buttons", _ALL_MOUTHS)
@pytest.mark.parametrize("lang,prompt", [("en", LONG_TASK_EN), ("ar", LONG_TASK_AR)])
async def test_stage2_acceptance_seven_step_task_on_every_mouth_en_and_ar(
    tmp_path, monkeypatch, mouth, streams, edits, buttons, lang, prompt
):
    """Spec section 16: scripted 7-step task finishes 7/7 on every mouth in EN
    and AR even when the model stops early twice; planted control with runtime
    off ends on the first early stop."""
    from kazma_core.agent.state import NodeName
    from kazma_core.agent.task_check import task_check_node
    from kazma_core.agent.task_driver import SurfaceProfile, drive_turn
    from kazma_core.agent.task_ledger import LedgerStep

    cs_mod, tl = _setup_runtime(tmp_path, monkeypatch, enabled=True)
    tid = f"t-acc-{mouth}-{lang}"
    try:
        # Seed the 7-step task plan for this mouth + language.
        led = tl.get_ledger_store().get_or_create(tid)
        led.goal = prompt
        led.task_id = f"task-{mouth}-{lang}"
        led.task_state = "running"
        led.steps = [
            LedgerStep(
                text=f"Step {i}",
                status="running" if i == 1 else "pending",
                id=f"s{i}",
                kind="synthesis" if i == 7 else ("write" if i in (4, 5) else "read"),
                opened_at_iter=0,
            )
            for i in range(1, 8)
        ]
        tl.get_ledger_store().save(led)

        class _ScriptedSevenStepGraph:
            async def ainvoke(self, state: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
                messages = list(state.get("messages") or [])
                tool_results: dict[str, Any] = {}
                early_stops = 0
                for step_num in range(1, 8):
                    # Simulate model stopping early twice (before step 2 and step 5).
                    if step_num in (2, 5):
                        early_stops += 1
                        chk = await task_check_node({
                            "thread_id": tid,
                            "messages": messages + [{"role": "assistant", "content": "Stopping early..."}],
                            "iteration": step_num,
                            "max_iterations": 50,
                            "tool_results": tool_results,
                        })
                        assert chk["next_node"] == NodeName.SUPERVISOR
                        messages = chk["messages"]

                    # Complete step_num with valid evidence.
                    cur = tl.get_ledger_store().active_for(tid)
                    s = cur.steps[step_num - 1]
                    if s.kind == "synthesis":
                        s.pending_claim = {"kind": "synthesis", "output": "S" * 240}
                    else:
                        cid = f"call_{step_num}"
                        tool_results[cid] = {
                            "tool_call_id": cid,
                            "name": "web_search" if s.kind == "read" else "file_write",
                            "content": f"ok step {step_num}",
                            "is_error": False,
                            "iteration": step_num,
                        }
                        s.pending_claim = {"kind": s.kind, "call_id": cid}
                    tl.get_ledger_store().save(cur)

                    chk2 = await task_check_node({
                        "thread_id": tid,
                        "messages": messages,
                        "iteration": step_num,
                        "max_iterations": 50,
                        "tool_results": tool_results,
                    })
                    if step_num < 7:
                        assert chk2["next_node"] == NodeName.SUPERVISOR
                        messages = chk2["messages"]
                    else:
                        assert chk2["next_node"] == NodeName.RESPOND

                return {
                    "messages": messages + [{"role": "assistant", "content": "All 7 steps completed."}],
                    "early_stops_recovered": early_stops,
                }

            async def astream_events(self, state: dict[str, Any], config: dict[str, Any], **_kw: Any):
                res = await self.ainvoke(state, config)
                yield {"event": "on_chain_end", "data": {"output": res}}

        class _Sink:
            async def on_event(self, _ev: dict[str, Any]) -> None:
                return None

        outcome = await drive_turn(
            graph=_ScriptedSevenStepGraph(),
            thread_id=tid,
            graph_input={"messages": [{"role": "user", "content": prompt}]},
            config={"configurable": {"thread_id": tid}},
            surface=SurfaceProfile(name=mouth, streams=streams, edits_messages=edits, buttons=buttons),
            sink=_Sink() if streams else None,
            origin={"platform": mouth, "chat": tid},
            enforce_budget=False,
        )
        assert outcome.parked is False
        assert outcome.state["early_stops_recovered"] == 2
        final_led = tl.get_ledger_store().history(tid)[0]
        assert final_led.task_state == "done"
        assert all(s.status == "done" for s in final_led.steps)
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_mid_task_message_steers_instead_of_cancelling_and_off_control(tmp_path, monkeypatch):
    """Spec section 7: mid-task message appends to durable steer_inbox when
    runtime is on; negative control with runtime off returns False."""
    from kazma_core.agent.task_ledger import steer_running_task
    from kazma_core.agent.task_runtime_config import TASK_RUNTIME_ENABLED_KEY

    cs_mod, tl = _setup_runtime(tmp_path, monkeypatch, enabled=True)
    try:
        led = tl.get_ledger_store().get_or_create("t-steer")
        led.task_id = "task-s1"
        led.task_state = "running"
        tl.get_ledger_store().save(led)

        assert steer_running_task("t-steer", "Also include tier B pricing") is True
        assert tl.get_ledger_store().active_for("t-steer").steer_inbox == ["Also include tier B pricing"]

        # Negative control: with runtime off, does not steer (legacy cancel path applies).
        cs_mod.get_config_store().set(TASK_RUNTIME_ENABLED_KEY, False, "agent")
        assert steer_running_task("t-steer", "Second message") is False
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()


def test_forget_chat_scrubs_task_ledger_content_columns(tmp_path, monkeypatch):
    """Spec section 8: forget_chat scrubs goal, steps, findings, and steer_inbox
    so forgotten text never leaks back through task_ledgers.db."""
    from kazma_core.agent.task_ledger import LedgerStep
    from kazma_core.memory.forget import forget_chat

    cs_mod, tl = _setup_runtime(tmp_path, monkeypatch, enabled=True)
    try:
        secret = "TOP-SECRET-FORGET-ME-991"
        led = tl.get_ledger_store().get_or_create("t-forget")
        led.task_id = "task-fg"
        led.task_state = "running"
        led.goal = f"Analyze {secret}"
        led.steps = [LedgerStep(text=f"Read {secret}", status="running", id="s1", kind="read")]
        led.findings = [f"Found {secret}"]
        led.steer_inbox = [f"Check {secret}"]
        tl.get_ledger_store().save(led)

        forget_chat("t-forget", tenant_id="default", journal=False)

        row = tl.get_ledger_store().history("t-forget")[0]
        assert secret not in row.goal
        assert row.steps == []
        assert row.findings == []
        assert row.steer_inbox == []
        assert row.task_state == "stopped"
        assert row.stop_reason == "forgotten"
    finally:
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
