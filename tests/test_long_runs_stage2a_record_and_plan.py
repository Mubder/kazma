"""Stage 2a tests: task_runtime_config, upgraded TaskLedger, and task_plan tool."""

from __future__ import annotations

import json
import sqlite3
import time

import pytest


def test_task_runtime_words_say_on_in_english_and_arabic():
    """Stage 6: the Settings words say the runtime is on, in both languages."""
    from pathlib import Path

    from kazma_ui.i18n.catalog.settings import TRANSLATIONS

    en = TRANSLATIONS["settings.task_runtime_help"]["en"]
    ar = TRANSLATIONS["settings.task_runtime_help"]["ar"]
    assert "On by default" in en
    assert "plain turn" in en
    assert "افتراضي" in ar
    assert "عادية" in ar
    assert en != ar
    page = (Path(__file__).resolve().parents[1] / "kazma-ui" / "kazma_ui" / "templates" / "settings.html").read_text(encoding="utf-8")
    assert "settings.task_runtime_help" in page
    assert "agent.task_runtime_enabled" in page


def test_task_runtime_settings_defaults_validation_and_registers(tmp_path, monkeypatch):
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_runtime_config as trc
    from kazma_core.settings_restore import SETTING, classify
    from kazma_core.settings_scope import INSTALL, _scope_of_key
    from kazma_core.settings_validation import SettingRejected, validate_setting

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    try:
        # Default on (stage 6). Off is the escape hatch. A value that is
        # not on or off stays off.
        assert trc.task_runtime_enabled() is True
        cs_mod.get_config_store().set(trc.TASK_RUNTIME_ENABLED_KEY, False, "agent")
        assert trc.task_runtime_enabled() is False
        cs_mod.get_config_store().delete(trc.TASK_RUNTIME_ENABLED_KEY)
        assert trc.task_runtime_enabled() is True
        cs_mod.get_config_store().set(trc.TASK_RUNTIME_ENABLED_KEY, "maybe", "agent")
        assert trc.task_runtime_enabled() is False
        cs_mod.get_config_store().delete(trc.TASK_RUNTIME_ENABLED_KEY)
        assert classify(trc.TASK_RUNTIME_ENABLED_KEY) == SETTING
        assert _scope_of_key(trc.TASK_RUNTIME_ENABLED_KEY) == INSTALL
        assert validate_setting(trc.TASK_RUNTIME_ENABLED_KEY, True) == (True, "agent")

        # Owner's exact preset numbers
        assert trc.get_task_budget("standard") == {
            "preset": "standard",
            "max_steps": 50,
            "max_active_s": 3600,
            "max_tokens": 2_500_000,
            "max_cost_usd": 5.0,
        }
        assert trc.get_task_budget("long") == {
            "preset": "long",
            "max_steps": 300,
            "max_active_s": 21600,
            "max_tokens": 15_000_000,
            "max_cost_usd": 30.0,
        }
        assert trc.get_task_budget("mission") == trc.get_task_budget("long")
        assert trc.get_task_budget("unrestricted") == {
            "preset": "unrestricted",
            "max_steps": 600,
            "max_active_s": 43200,
            "max_tokens": 30_000_000,
            "max_cost_usd": 60.0,
        }

        # Every budget key registered in restore, scope, and validation
        for key in trc.BUDGET_KEYS:
            assert classify(key) == SETTING
            assert _scope_of_key(key) == INSTALL

        # Overrides take effect (restored in finally for order independence)
        cs_mod.get_config_store().set("agent.task_budget.standard.max_steps", 75, "agent")
        assert trc.get_task_budget("standard")["max_steps"] == 75
        cs_mod.get_config_store().delete("agent.task_budget.standard.max_steps")

        # Negative controls: out-of-range / wrong-type values rejected
        with pytest.raises(SettingRejected):
            validate_setting(trc.TASK_RUNTIME_ENABLED_KEY, "maybe")
        with pytest.raises(SettingRejected):
            validate_setting("agent.task_budget.standard.max_steps", 0)
        with pytest.raises(SettingRejected):
            validate_setting("agent.task_budget.standard.max_cost_usd", -1.0)
        with pytest.raises(SettingRejected):
            validate_setting("agent.task_budget.standard.max_tokens", True)
    finally:
        cs_mod.reset_config_store()


def test_task_ledger_migration_goal_32k_and_set_plan_preservation(tmp_path):
    from kazma_core.agent.task_ledger import (
        MAX_GOAL_PROMPT_CHARS,
        MAX_GOAL_STORAGE_CHARS,
        LedgerStep,
        TaskLedgerStore,
        format_ledger_block,
    )

    db = tmp_path / "task_ledgers.db"
    # Seed a legacy pre-Stage-2 schema with one legacy row.
    conn = sqlite3.connect(str(db))
    conn.executescript(
        """
        CREATE TABLE task_ledgers (
            thread_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'default',
            status TEXT NOT NULL DEFAULT 'active',
            goal TEXT NOT NULL DEFAULT '',
            next_action TEXT NOT NULL DEFAULT '',
            steps TEXT NOT NULL DEFAULT '[]',
            findings TEXT NOT NULL DEFAULT '[]',
            open_questions TEXT NOT NULL DEFAULT '[]',
            updated_at REAL NOT NULL,
            superseded_by TEXT,
            clarify_pending INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    conn.execute(
        "INSERT INTO task_ledgers VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            "t-legacy",
            "default",
            "active",
            "Legacy goal",
            "step 2",
            json.dumps([{"text": "Old step 1", "status": "done", "result": "ok"}]),
            "[]",
            "[]",
            time.time(),
            None,
            0,
        ),
    )
    conn.commit()
    conn.close()

    # Opening the upgraded store migrates via add_missing_columns and loads legacy steps cleanly.
    store = TaskLedgerStore(db)
    led = store.active_for("t-legacy")
    assert led is not None
    assert led.task_id == ""
    assert len(led.steps) == 1
    assert led.steps[0].id == "s1"
    assert led.steps[0].kind == "legacy"
    assert led.steps[0].status == "done"

    # Goal up to 32k stored, 6k shown with read_goal hint.
    long_goal = "G" * 10_000
    led.task_id = "task123"
    led.task_state = "running"
    led.goal = long_goal
    store.save(led)
    reloaded = store.active_for("t-legacy")
    assert reloaded is not None
    assert len(reloaded.goal) == 10_000
    block = format_ledger_block(reloaded)
    assert "G" * MAX_GOAL_PROMPT_CHARS in block
    assert "read_goal" in block

    # Oversized goal clamps at MAX_GOAL_STORAGE_CHARS (32,000).
    reloaded.goal = "X" * (MAX_GOAL_STORAGE_CHARS + 500)
    store.save(reloaded)
    assert len(store.active_for("t-legacy").goal) == MAX_GOAL_STORAGE_CHARS

    # set_plan preserves status & evidence of kept steps and never drops unfinished steps.
    reloaded.steps = [
        LedgerStep(text="Fetch data", status="done", id="s1", kind="read", evidence={"call_id": "c1"}),
        LedgerStep(text="Write report", status="running", id="s2", kind="write"),
        LedgerStep(text="Send summary", status="pending", id="s3", kind="external"),
    ]
    reloaded.set_plan(["Fetch data", "New extra step"])
    by_title = {s.title: s for s in reloaded.steps}
    assert by_title["Fetch data"].status == "done"
    assert by_title["Fetch data"].evidence == {"call_id": "c1"}
    assert "Write report" in by_title and by_title["Write report"].status == "running"
    assert "Send summary" in by_title and by_title["Send summary"].status == "pending"
    assert "New extra step" in by_title

    # scrub_thread wipes all content columns and bumps stop_gen.
    assert store.scrub_thread("t-legacy") == 1
    row = store.history("t-legacy")[0]
    assert row.goal == ""
    assert row.steps == []
    assert row.steer_inbox == []
    assert row.task_state == "stopped"
    assert row.stop_gen == 1


@pytest.mark.asyncio
async def test_task_plan_tool_schema_actions_and_refusals(tmp_path, monkeypatch):
    from kazma_core import config_store as cs_mod
    from kazma_core.agent import task_ledger as tl
    from kazma_core.agent.task_plan_tool import _TASK_PLAN_SCHEMA, _execute_task_plan
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect
    from kazma_core.safety.hitl import TOOL_TIERS, _current_thread_id
    from kazma_core.safety.side_effects import EffectKind, get_effect_profile
    from kazma_core.spaces.tools import SPACE
    from kazma_core.store_registry import TOOL_WRITES

    # Schema is closed (additionalProperties: false) and declared in every register.
    assert _TASK_PLAN_SCHEMA["additionalProperties"] is False
    assert _TASK_PLAN_SCHEMA["properties"]["steps"]["items"]["additionalProperties"] is False
    assert TOOL_TIERS["task_plan"] == "write"
    assert get_effect_profile("task_plan").effect == EffectKind.NONE
    assert "task_plan" in TOOL_WRITES
    assert "task_plan" in SPACE

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    cs_mod.reset_config_store()
    tl.reset_ledger_store(tmp_path / "task_ledgers.db")
    tok = _current_thread_id.set("t-plan-1")
    try:
        # The runtime defaults on. With the switch off, task_plan refuses
        # before any effect.
        cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
        with pytest.raises(RefusedBeforeEffect):
            await _execute_task_plan(action="create", steps=[{"title": "Blocked", "kind": "read"}])

        cs_mod.get_config_store().set("agent.task_runtime.enabled", True)

        # Seed a long goal so read_goal can page it.
        led = tl.get_ledger_store().get_or_create("t-plan-1")
        led.goal = "A" * 6000 + "B" * 500
        tl.get_ledger_store().save(led)

        # read_goal pages 6000 chars at a time.
        r_goal = json.loads(await _execute_task_plan(action="read_goal", offset=6000))
        assert r_goal["text"] == "B" * 500
        assert r_goal["remaining"] == 0

        # create starts the task with frozen budget and first step running.
        r_create = json.loads(
            await _execute_task_plan(
                action="create",
                steps=[
                    {"title": "Search docs", "kind": "read"},
                    {"title": "Draft summary", "kind": "synthesis"},
                ],
            )
        )
        assert r_create["ok"] is True
        assert r_create["steps"][0]["status"] == "running"
        assert r_create["steps"][1]["status"] == "pending"

        # Negative control: second create while active is refused.
        with pytest.raises(RefusedBeforeEffect):
            await _execute_task_plan(action="create", steps=[{"title": "Other", "kind": "read"}])

        # add inserts after s1.
        r_add = json.loads(
            await _execute_task_plan(
                action="add",
                after="s1",
                steps=[{"title": "Save file", "kind": "write"}],
            )
        )
        assert r_add["step_count"] == 3
        added_id = r_add["added"][0]["id"]

        # split replaces the newly added pending step with 2 steps.
        r_split = json.loads(
            await _execute_task_plan(
                action="split",
                step_id=added_id,
                into=[
                    {"title": "Write markdown", "kind": "write"},
                    {"title": "Export docx", "kind": "write"},
                ],
            )
        )
        assert r_split["step_count"] == 4

        # done records a pending_claim (does not mark done directly).
        with pytest.raises(RefusedBeforeEffect):
            await _execute_task_plan(action="done", step_id="s1")  # missing call_id
        r_done = json.loads(await _execute_task_plan(action="done", step_id="s1", call_id="call_42"))
        assert r_done["claim_recorded"] is True
        cur = tl.get_ledger_store().active_for("t-plan-1")
        assert cur.steps[0].status == "running"
        assert cur.steps[0].pending_claim == {"kind": "read", "call_id": "call_42"}

        # Any open step may be claimed, so side-by-side work closes together;
        # TASK_CHECK verifies every claim (live burn-in, 2026-12-09: only the
        # running step could be closed and the breaker stopped the task).
        r_pending = json.loads(await _execute_task_plan(action="done", step_id="s2", output="X" * 250))
        assert r_pending["claim_recorded"] is True

        # block marks s1 blocked with reason and advances the next pending step to running.
        with pytest.raises(RefusedBeforeEffect):
            await _execute_task_plan(action="block", step_id="s1", reason="")
        r_block = json.loads(await _execute_task_plan(action="block", step_id="s1", reason="API down"))
        assert r_block["status"] == "blocked"
        cur2 = tl.get_ledger_store().active_for("t-plan-1")
        assert cur2.steps[0].blocked_reason == "API down"
        # Find the newly running step; test synthesis done once s2 is running.
        for st in cur2.steps:
            st.status = "running" if st.id == "s2" else ("blocked" if st.id == "s1" else "pending")
        tl.get_ledger_store().save(cur2)
        with pytest.raises(RefusedBeforeEffect):
            await _execute_task_plan(action="done", step_id="s2")
        r_synth = json.loads(await _execute_task_plan(action="done", step_id="s2", output="X" * 250))
        assert r_synth["claim_recorded"] is True
    finally:
        cs_mod.get_config_store().set("agent.task_runtime.enabled", False, "agent")
        _current_thread_id.reset(tok)
        tl.reset_ledger_store()
        cs_mod.reset_config_store()
