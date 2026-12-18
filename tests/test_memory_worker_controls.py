from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from unittest.mock import AsyncMock

import pytest
from kazma_core.memory import belief_extractor as extractor
from kazma_core.memory import config
from kazma_core.memory import worker_bootstrap as wb
from kazma_core.memory.schema_v2 import ensure_primary_schema


@pytest.mark.parametrize("override, expected", [({"use_llm": False}, 0), ({"enabled": False}, 0), ({"every_n_turns": 3}, 0), ({}, 1)])
def test_memory_controls(tmp_path, monkeypatch, override, expected):
    monkeypatch.delenv("KAZMA_DEMO_MODE", raising=False)
    monkeypatch.setattr(config, "_read_yaml_memory", lambda: {"consolidation": override.copy()})
    monkeypatch.setattr(config, "_read_store_overlay", lambda: {})
    assert config.read_memory_cfg()["consolidation"].items() >= override.items()
    primary = str(tmp_path / "primary.db")
    with closing(sqlite3.connect(primary)) as db:
        ensure_primary_schema(db)
        db.execute(
            "INSERT INTO episodes(id,session_id,turn_number,user_text,created_at) VALUES(?,?,?,?,?)",
            ("e", "s", 1, "Please remember my project meeting is always on Thursday afternoons.", 1),
        )
        db.commit()
    monkeypatch.setattr("kazma_core.paths.primary_memory_db", lambda: primary)
    monkeypatch.setattr("kazma_core.paths.memory_ops_db", lambda **kw: str(tmp_path / "ops.db"))
    monkeypatch.setattr(wb, "_turn_context", lambda *a: {})
    monkeypatch.setattr(wb, "_deep_pass_outcome", AsyncMock())
    fake = AsyncMock(return_value=(None, False))
    monkeypatch.setattr(extractor, "_llm_extract", fake)
    monkeypatch.setattr(extractor, "extract_beliefs_heuristic", lambda *_: [])
    assert asyncio.run(wb._handle_micro_consolidation({"episode_id": "e"})) is True
    assert fake.await_count == expected


def test_both_cost_limits_apply():
    cfg = {"consolidation": {"every_n_turns": 2}, "v2": {"extraction_every_n_turns": 3}}
    assert config.extraction_policy(cfg) == (True, 6)
    assert config.extraction_policy({"v2": cfg["v2"]}) == (True, 3)
