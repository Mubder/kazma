"""A recursion Partial says the turn stopped, and does not store a continue blob.

The 2026-08-19 Telegram desync: a Partial left a mission active and the next
command was prefixed with "do not re-do this work", so "Sweep for social
media accounts" was answered "Saved." A Partial no longer stores that blob
and does not pause a chat's preset. A new command is not a continuation;
"كمّل" still is, with or without its shadda (2026-11-05).

The gateway did the old settle inline, importing a name removed on 2026-09-04
(``record_budget_exhausted``) inside ``except Exception: pass``: the import
failed every time, so from then until 2026-09-26 the path was dead on
Telegram, Discord and Slack. The failure is a warning. ``tests/test_imports.py``
checks every imported name.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_a_partial_stores_no_continue_blob_and_a_new_command_is_not_one(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    from kazma_core.agent.task_preset import chat_preset, set_chat_preset
    from kazma_core.agent.turn_input import classify_turn_intent, is_short_continuation
    from kazma_core.config_store import get_config_store

    tid = "gw-telegram-partial-1"
    set_chat_preset(tid, "long", actor="tester")
    assert chat_preset(tid) == "long"
    assert get_config_store().get(f"long_task.continue.{tid}") is None
    # A fresh command is not a continuation (2026-08-19). "كمّل" is, marks or not.
    assert classify_turn_intent(
        "Sweep for social media accounts", task_status="in_progress",
        use_embedding_drift=False) != "continue"
    assert not is_short_continuation("Sweep for social media accounts")
    assert is_short_continuation("كمّل") and is_short_continuation("كمل")
    assert is_short_continuation("keep going")
    assert classify_turn_intent(
        "Proceed", task_status="in_progress", use_embedding_drift=False) == "continue"
    assert chat_preset(tid) == "long"  # the preset was not paused


def test_the_handler_does_not_store_a_blob_with_or_without_a_preset():
    """Negative control: the old settle is gone from the handler."""
    source = (REPO / "kazma-gateway" / "kazma_gateway" / "agent_handler" / "graph.py").read_text(
        encoding="utf-8")
    store = (REPO / "kazma-gateway" / "kazma_gateway" / "agent_handler" / "store.py").read_text(
        encoding="utf-8")
    assert "_settle_recursion_partial" not in source
    assert "store_continue_context" not in source and "pause_long_task" not in source
    assert "consume_continue_context" not in store
    assert "Turn stopped" in source


def test_the_recursion_path_never_swallows_silently():
    """A failure recording the stop is a WARNING, not ``pass`` (2026-09-04)."""
    source = (REPO / "kazma-gateway" / "kazma_gateway" / "agent_handler" / "graph.py").read_text(
        encoding="utf-8")
    tree = ast.parse(source)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and getattr(n.func, "id", "") == "record_long_task_event"]
    assert len(calls) == 1
    handler = next(t for t in ast.walk(tree) if isinstance(t, ast.Try)
                   and any(c in list(ast.walk(t)) for c in calls))
    body = handler.handlers[0].body
    assert not all(isinstance(s, ast.Pass) for s in body)
    assert "logger.warning" in ast.unparse(handler.handlers[0])


def test_memory_command_counts_the_senders_facts(tmp_path, monkeypatch):
    """``/memory`` read a V1 agent memory through an import that no longer
    resolved and answered "?" -- it counts the current facts now."""
    import sqlite3

    from kazma_core.memory.schema_v2 import ensure_primary_schema
    from kazma_core.memory.v2_health import count_current_facts

    db = tmp_path / "memory_state.db"
    monkeypatch.setenv("KAZMA_MEMORY_STATE_DB", str(db))
    conn = sqlite3.connect(str(db))
    ensure_primary_schema(conn)
    for bid, tenant, until in (("b1", "default", None), ("b2", "default", None),
                               ("b3", "default", 5.0), ("b4", "telegram:9", None)):
        conn.execute(
            "INSERT INTO beliefs (id, tenant_id, subject, predicate, predicate_type, object, "
            "valid_from, valid_until, ingested_at) VALUES (?,?,'user','p','set','o',1,?,1)",
            (bid, tenant, until),
        )
    conn.commit()
    conn.close()
    assert count_current_facts("default") == 2  # b3 is superseded
    assert count_current_facts("telegram:9") == 1
    assert count_current_facts() == 3


def test_nonstop_settings_come_from_the_install_yaml(tmp_path, monkeypatch):
    """``get_nonstop_config`` imported a ``load_config`` that never existed,
    so kazma.yaml's ``agent.nonstop`` was always ignored."""
    from kazma_core import config_loader, paths
    from kazma_core.agent.nonstop import get_nonstop_config

    (tmp_path / "kazma.yaml").write_text(
        "agent:\n  nonstop:\n    enabled: false\n", encoding="utf-8")
    monkeypatch.setattr(paths, "_project_root", tmp_path)
    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: _NoStore())
    assert config_loader.install_yaml_section("agent", "nonstop") == {"enabled": False}
    assert get_nonstop_config().enabled is False
    (tmp_path / "kazma.yaml").write_text(
        "agent:\n  nonstop:\n    enabled: true\n", encoding="utf-8")
    assert get_nonstop_config().enabled is True


class _NoStore:
    def get(self, key, default=None):
        return default
