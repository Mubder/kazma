"""Failures that were swallowed where the swallow hid a bug (AUD-027).

The debt ratchet counts ``except Exception: pass`` handlers; these tests hold
the ones whose silence was not just untidy but wrong -- each turned a real
failure into a false success or a quiet loss:

* the belief FTS rebuild committed inside ``try/except: pass`` and reported
  "rebuilt" when the commit failed;
* a stale "do not re-do" continue directive used to leak when its clear
  failed (AGENTS.md §25 A, the 2026-08-19 desync). Nothing stores one now,
  and a copy an older checkpoint still holds is stripped;
* the memory routes read optional JSON bodies with ``except Exception: pass``
  and then called ``.get`` on whatever came back, so a JSON list crashed.
"""

from __future__ import annotations

import json
import logging
import sqlite3

import pytest

# ── the FTS rebuild does not report a failed commit as success ────────────


class _CommitFails:
    """A connection whose statements run and whose commit fails."""

    def __init__(self) -> None:
        self.executed: list[str] = []

    def execute(self, sql: str, *args):
        self.executed.append(sql)

    def executescript(self, sql: str) -> None:
        self.executed.append(sql)

    def commit(self) -> None:
        raise sqlite3.OperationalError("database is locked")


def test_a_failed_commit_is_a_failed_rebuild(caplog) -> None:
    from kazma_core.memory.hygiene import rebuild_beliefs_fts

    with caplog.at_level(logging.WARNING, logger="kazma_core.memory.hygiene"):
        assert rebuild_beliefs_fts(_CommitFails()) is False
    assert any("could not recreate beliefs_fts" in r.getMessage() for r in caplog.records)


def test_a_rebuild_that_commits_is_a_rebuild(tmp_path) -> None:
    """Control: the same call on a real database reports success."""
    from kazma_core.memory.hygiene import rebuild_beliefs_fts
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    conn = sqlite3.connect(tmp_path / "m.db")
    ensure_primary_schema(conn)
    assert rebuild_beliefs_fts(conn) is True
    conn.close()


# ── a stale continue directive does not come back ─────────────────────────


def test_a_planted_continue_directive_is_stripped_and_nothing_writes_one() -> None:
    from pathlib import Path

    from kazma_core.turn_notes import note_kind, strip_turn_notes

    root = Path(__file__).resolve().parents[1]
    product = (
        (root / "kazma-core" / "kazma_core" / "agent" / "long_task.py").read_text(encoding="utf-8")
        + (root / "kazma-gateway" / "kazma_gateway" / "agent_handler" / "store.py").read_text(encoding="utf-8")
    )
    assert "store_continue_context" not in product
    assert "consume_continue_context" not in product
    planted = {"role": "system", "content":
               "[LONG-TASK CONTINUE CONTEXT — prior turn hit a budget limit]\nVerified 6 of 8."}
    assert note_kind(planted) == "continue_context"
    assert strip_turn_notes([planted, {"role": "user", "content": "Sweep for social media accounts"}]) == [
        {"role": "user", "content": "Sweep for social media accounts"}]
    # Negative control: a note that is not the directive stays.
    kept = {"role": "system", "content": "You are Kazma."}
    assert strip_turn_notes([kept, planted]) == [kept]


# ── optional JSON bodies ──────────────────────────────────────────────────


def _request(body: bytes):
    from starlette.requests import Request

    sent = {"done": False}

    async def receive():
        if sent["done"]:
            return {"type": "http.disconnect"}
        sent["done"] = True
        return {"type": "http.request", "body": body, "more_body": False}

    scope = {"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": b""}
    return Request(scope, receive)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b"", {}),
        (b"{not json", {}),
        (b"[1, 2]", {}),
        (b'"text"', {}),
        (json.dumps({"query": "hi"}).encode(), {"query": "hi"}),
    ],
)
@pytest.mark.asyncio
async def test_an_optional_body_is_an_object_or_empty(body, expected) -> None:
    from kazma_ui.routes_direct.memory import _json_object

    assert await _json_object(_request(body)) == expected
