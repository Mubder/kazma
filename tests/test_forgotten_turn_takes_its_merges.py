"""A forgotten turn takes the automatic merges of its names (2026-12).

A name a turn's fact used that the vector match folded into an existing
entity (``entity_resolution._auto_merge``) leaves three traces of the turn's
words: a redirect shell named by it, the name and its alias hash among the
target's aliases, and the merge's ledger row. The fact is filed under the
target, so a forget of the turn emptied the fact and left all three -- shown
end to end through the deep pass's writer and the product's forget: the
forgotten word still named an entity, an alias of another and a merge, and
the entity search found it.

Now the merge goes with the last remembered memory that says its name, in
both languages: at once when the forget empties a fact of the target, and
on the maintenance pass otherwise. A name another remembered turn says, and
a merge the operator made, stay (controls). Negative control: the retire
without the merges leaves every trace. Gate: every caller that retires a
fact's entities reaches the merge check (``retire_empty_entities``).
"""

from __future__ import annotations

import ast
import json
import sqlite3
import time
from pathlib import Path

import pytest
from kazma_core.memory import entity_retire, forget

from tests._memory_plant import WORD, _everywhere, open_mem

REPO = Path(__file__).resolve().parents[1]
#: An Arabic name a forgotten turn used (no word of the Arabic turns
#: below says it but that one).
AR_NAME = "زوربلاكسين"


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    # Every name embeds to the plant's one vector, so each new name is the
    # nearest to the first entity: an automatic merge.
    yield from open_mem(tmp_path, monkeypatch)


def _turn(mem, session: str, question: str, facts: list[tuple[str, str, str]]) -> str:
    """One turn: its memory, and the deep pass's facts filed by the product's
    writer (entity resolution included)."""
    from kazma_core.memory.belief_extractor import _apply_beliefs_to_v2
    from kazma_core.memory.dual_write import mirror_episode

    eid = mirror_episode(session_id=session, turn_number=1, user_text=question, assistant_text="Noted.",
                         created_at=time.time() - 3600)
    raw = [{"subject": s, "predicate": p, "predicate_type": "functional", "object": o, "confidence": 0.9,
            "importance": 3} for s, p, o in facts]
    stats = {"source": "llm", "applied": 0, "rejected": 0, "actions": []}
    _apply_beliefs_to_v2(raw, mem.db, mem.ops, stats=stats, session_id=session, turn=1, tenant_id="default",
                         user_text=question, now=time.time() - 3600)
    mem.db.commit()
    assert stats["applied"] == len(facts), stats
    return eid


def _planted(mem) -> dict[str, str]:
    # The entity every later name is merged into, from a remembered turn.
    _turn(mem, "other", "Layla works at the bakery", [("layla", "works_at", "the bakery")])
    out = {
        # Each its own kind of fact: none replaces another (all are filed
        # under the one target here).
        "en": _turn(mem, "th-en", f"{WORD} Q is 34 years old", [(f"{WORD.lower()}_q", "age", "34")]),
        "ar": _turn(mem, "th-ar", f"{AR_NAME} من الكويت", [(AR_NAME, "hometown", "الكويت")]),
        # A merged name another remembered turn also says: it stays.
        "kept": _turn(mem, "th-kept", "Mira Okonkwo is a nurse", [("mira_okonkwo", "job", "nurse")]),
    }
    _turn(mem, "th-again", "I saw Mira Okonkwo at the market", [("mira_okonkwo", "seen_at", "the market")])
    merged = {str(r[0]) for r in mem.db.execute("SELECT source_entity_id FROM entity_merges WHERE status = 'auto_merged'")}
    assert {f"{WORD.lower()}_q", AR_NAME, "mira_okonkwo"} <= merged, merged
    return out


def _traces(mem, word: str) -> set[str]:
    """Where *word* is held in the entity tables (any case)."""
    found = set()
    for table in ("entities", "entity_merges", "entity_merges_archive"):
        cur = mem.db.execute(f'SELECT * FROM "{table}"')
        cols = [d[0] for d in cur.description]
        for row in cur.fetchall():
            for col, value in zip(cols, row, strict=True):
                if isinstance(value, str) and col.endswith("_json"):
                    try:  # an alias list keeps Arabic as \\u escapes
                        value = json.dumps(json.loads(value or "null"), ensure_ascii=False)
                    except ValueError:
                        pass
                if isinstance(value, str) and word.lower() in value.lower():
                    found.add(f"{table}.{col}")
    hits = mem.db.execute("SELECT count(*) FROM entities_fts WHERE entities_fts MATCH ?",
                          (json.dumps(word),)).fetchone()[0]
    if hits:
        found.add("entities_fts")
    return found


def test_a_forgotten_turn_leaves_no_merge_of_its_names(mem):
    turns = _planted(mem)
    for key in ("en", "ar"):
        assert forget.forget_episode(turns[key], tenant_id="default").get("ok")
    assert _everywhere(mem) == set(), sorted(_everywhere(mem))
    assert _traces(mem, AR_NAME) == set()
    # Control: the name a remembered turn says keeps its merge and alias.
    assert _traces(mem, "okonkwo") >= {"entities.id", "entities.aliases_json", "entity_merges.source_entity_id"}
    # The target stays with its own fact.
    assert mem.db.execute("SELECT 1 FROM entities WHERE id = 'layla'").fetchone()


def test_the_maintenance_pass_takes_a_merge_no_forget_reached(mem):
    """A turn whose fact names the merged shell itself (no fact of the
    target): its forget asks no merge check; the pass does."""
    turns = _planted(mem)
    for key in ("en", "ar"):
        mem.db.execute("UPDATE episodes SET user_text = '', assistant_text = '', tier = 'forgotten' WHERE id = ?",
                       (turns[key],))
    mem.db.commit()
    assert _traces(mem, WORD)  # nothing asked yet
    with mem.db:
        undone = entity_retire.retire_forgotten_merges(mem.db)
    assert set(undone) == {f"{WORD.lower()}_q", AR_NAME}
    assert _traces(mem, WORD) == set() and _traces(mem, AR_NAME) == set()
    assert "mira_okonkwo" not in undone


def test_an_operators_merge_is_never_undone(mem):
    turns = _planted(mem)
    mem.db.execute("UPDATE entity_merges SET status = 'approved', merge_tier = 'operator' "
                   "WHERE source_entity_id = ?", (f"{WORD.lower()}_q",))
    mem.db.commit()
    assert forget.forget_episode(turns["en"], tenant_id="default").get("ok")
    assert "entities.id" in _traces(mem, WORD)


def test_negative_control_the_retire_without_the_merges_keeps_every_trace(mem, monkeypatch):
    monkeypatch.setattr(entity_retire, "retire_forgotten_merges", lambda conn, **_k: [])
    turns = _planted(mem)
    for key in ("en", "ar"):
        assert forget.forget_episode(turns[key], tenant_id="default").get("ok")
    assert {"entities.id", "entities.name", "entities.aliases_json",
            "entity_merges.source_entity_id"} <= _everywhere(mem)
    assert {"entities.id", "entities.aliases_json"} <= _traces(mem, AR_NAME)


# ── the gate: every retire of a fact's entities reaches the merge check ──


def _calls(fn: ast.AST) -> set[str]:
    out = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            f = node.func
            out.add(f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else "")
    return out


def _retire_without_merges(source: str) -> bool:
    fn = next(n for n in ast.parse(source).body
              if isinstance(n, ast.FunctionDef) and n.name == "retire_empty_entities")
    return "retire_forgotten_merges" not in _calls(fn)


def test_the_one_retire_every_caller_uses_checks_the_merges():
    source = (REPO / "kazma-core" / "kazma_core" / "memory" / "entity_retire.py").read_text(encoding="utf-8")
    assert not _retire_without_merges(source)
    # Every product caller that removes an entity a fact named goes through
    # it, never a DELETE of its own (the siblings, from source).
    deleting = []
    for path in sorted((REPO / "kazma-core" / "kazma_core" / "memory").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "retire_empty_entities(" in text and path.name != "entity_retire.py":
            deleting.append(path.name)
    assert {"hygiene.py", "belief_mutation.py"} <= set(deleting), deleting
    # And the maintenance pass asks it for every tenant.
    wb = (REPO / "kazma-core" / "kazma_core" / "memory" / "worker_bootstrap.py").read_text(encoding="utf-8")
    fn = next(n for n in ast.parse(wb).body if isinstance(n, ast.FunctionDef) and n.name == "_repair_entity_counts")
    assert "retire_forgotten_merges" in _calls(fn)


def test_negative_control_the_old_retire_is_caught():
    source = (REPO / "kazma-core" / "kazma_core" / "memory" / "entity_retire.py").read_text(encoding="utf-8")
    old = source.replace("removed += retire_forgotten_merges(conn, tenant_id=tenant_id, targets=entity_ids)",
                         "pass")
    assert old != source and _retire_without_merges(old)


def test_a_planted_store_db_has_the_tables_read_here():
    # The tables this test reads are the ones the merge leaves traces in.
    conn = sqlite3.connect(":memory:")
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    ensure_primary_schema(conn)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table')")}
    assert {"entities", "entity_merges", "entity_merges_archive", "entities_fts"} <= tables
