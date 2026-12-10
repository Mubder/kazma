"""A forget by text keeps a fact out of the turn that taught it by the turn's
id (section 15 I, 2026-12).

"Forget everything that mentions X" can keep a turn (it holds the words in a
form the person did not choose) and forget a fact the turn taught. The fact
must not be learned from that turn again, so the forget writes a keep-out
(``memory_fact_keepouts``) that every fact writer asks first
(``forget.fact_kept_out``). It named the turn by its number and question --
the number is a count of the list a writer holds (the deep pass counts the
state, turn reconcile the stored chat), so one turn had two numbers, and two
turns of one chat may share a number and words. Each probe below fails on
that rule:

- the same turn written under another number: the forgotten fact came back;
- another turn of the same number and words: its fact was refused;
- the keep-out row carries the turn's id, through the journal's replay and
  a fork, and an older table gains it in its key.

A keep-out written before ids keeps the old rule (number and question), for
a write with an id too: such a turn may be one of them. English and Arabic.
The old-session scan asks the ledger by each stored turn's id as well.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sqlite3
import sys
from pathlib import Path

import pytest
from kazma_core.memory import forget

from tests._memory_plant import open_mem

ROOT = Path(__file__).resolve().parents[1]
#: The key a turn's id is kept under, spelled out so each probe runs against
#: code that predates it.
UID = "turn_uid"
KEPT, OTHER = "uid-kept-turn", "uid-another-turn"

#: The turn names Omar in a form the forget does not choose (a small letter;
#: the Arabic word, when the id alone is chosen) and teaches a fact filed
#: under the name's id, which the forget takes: the turn stays.
SAID = {"en": ("Omar", "I told omar about it at work."), "ar": ("عمر", "قابلت عمر في الشغل.")}
#: The forms each forget chooses: the default (the exact form and the id),
#: and the id alone in Arabic.
CHOSEN = {"en": None, "ar": "id"}


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setattr("kazma_core.memory.forget.chat_keys", lambda key, **_: [key] if key else [])
    yield from open_mem(tmp_path, monkeypatch)


def _learn(mem, turn: int, uid: str, *, value: str = "Zain", method: str = "llm_inferred") -> dict:
    from kazma_core.memory.belief_mutation import mutate_belief

    got = mutate_belief(mem.db, "omar", "works_at", value, predicate_type="functional",
                        extraction_method=method, source_session="k1", source_turn=turn,
                        source_turn_uid=uid)
    mem.db.commit()
    return got


def _kept_turn(mem, lang: str) -> None:
    """Turn 2 of chat k1 (id KEPT) taught (omar, works_at, Zain); the forget
    by text chose the name's id alone, so the turn stays and the fact goes."""
    from kazma_core.memory.dual_write import mirror_episode
    from kazma_core.memory.mention_match import id_key

    word, text = SAID[lang]
    assert mirror_episode(session_id="k1", turn_number=2, user_text=text, assistant_text="Noted.",
                          metadata={UID: KEPT})
    fact = _learn(mem, 2, KEPT, method="user_stated")["belief_id"]
    forms = [id_key("omar", "default")] if CHOSEN[lang] == "id" else None
    out = forget.forget_mentions(word, tenant_id="default", forms=forms)
    assert out["facts_invalidated"] == [fact] and out["memories_forgotten"] == [], out


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_kept_turn_under_another_number_does_not_teach_the_fact_again(mem, lang):
    """Reconcile counts the stored chat, the live writer the state: the same
    turn reaches the fact writer as turn 5. Its id says it is the kept turn."""
    _kept_turn(mem, lang)
    assert _learn(mem, 2, KEPT)["rejected"] == "forgotten"
    assert _learn(mem, 5, KEPT).get("rejected") == "forgotten", "the forgotten fact came back under another number"


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_another_turn_of_the_same_number_and_words_teaches_it(mem, lang):
    """Two turns of one chat may share a number and words, never an id: the
    other turn's fact is its own, and is written."""
    from kazma_core.memory.dual_write import mirror_episode

    _kept_turn(mem, lang)
    _word, text = SAID[lang]
    assert mirror_episode(session_id="k1", turn_number=2, user_text=text, assistant_text="Noted again.",
                          metadata={UID: OTHER})
    got = _learn(mem, 2, OTHER, value="Zain Group")
    assert got.get("belief_id") and not got.get("rejected"), got


def _keepouts(mem) -> list[tuple]:
    return [tuple(r) for r in mem.db.execute(
        "SELECT session_key, turn_number, turn_uid FROM memory_fact_keepouts ORDER BY session_key")]


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_keep_out_names_its_turns_id_and_a_restore_brings_it_back_so(mem, lang):
    """The row carries the id; the journal records it, and a restored copy
    that lost the row gets it back with the id."""
    from kazma_core.memory import forget_journal

    _kept_turn(mem, lang)
    assert _keepouts(mem) == [("k1", 2, KEPT)]
    mem.db.execute("DELETE FROM memory_fact_keepouts")
    mem.db.execute("DELETE FROM memory_forget_applied")
    mem.db.commit()
    forget_journal.apply_pending(mem.db)
    assert _keepouts(mem) == [("k1", 2, KEPT)]
    assert _learn(mem, 7, KEPT).get("rejected") == "forgotten"


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_fork_inherits_the_keep_out_with_its_id(mem, lang):
    _kept_turn(mem, lang)
    forget.inherit_ledger("k1", "k1-fork")
    assert ("k1-fork", 2, KEPT) in _keepouts(mem)


def _old_keep_out(mem, lang: str) -> None:
    """A keep-out written before ids: by number and question alone."""
    from kazma_core.memory.dual_write import mirror_episode
    from kazma_core.memory.forget_by_text import form_mark
    from kazma_core.memory.mention_match import id_key

    _word, text = SAID[lang]
    assert mirror_episode(session_id="k1", turn_number=2, user_text=text, assistant_text="Noted.")
    mem.db.execute("INSERT INTO memory_fact_keepouts (tenant_id, session_key, turn_number, fact_key, question_sha, "
                   "forgotten_at) VALUES ('default', 'k1', 2, ?, ?, 1.0)",
                   (form_mark(id_key("omar", "default")), forget.question_sha(text)))
    mem.db.commit()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_keep_out_from_before_ids_keeps_the_number_and_question_rule(mem, lang):
    """The control: such a row holds its turn by number and question -- for a
    write with no id (a stored row from before ids) and for one with an id
    (the turn may be one of them) -- and nothing under another number."""
    _old_keep_out(mem, lang)
    assert _learn(mem, 2, "").get("rejected") == "forgotten"
    assert _learn(mem, 2, "uid-written-since").get("rejected") == "forgotten"
    got = _learn(mem, 3, "")
    assert got.get("belief_id") and not got.get("rejected"), got


def test_an_older_keep_out_table_is_rebuilt_with_the_turn_id_in_its_key(tmp_path):
    """The schema step: the keep-outs table from before ids keeps every row
    and gains ``turn_uid`` in its key, so two turns of one number keep one
    form out each."""
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    db = sqlite3.connect(str(tmp_path / "old.db"))
    db.execute("CREATE TABLE memory_fact_keepouts (tenant_id TEXT NOT NULL DEFAULT 'default', "
               "session_key TEXT NOT NULL, turn_number INTEGER NOT NULL, fact_key TEXT NOT NULL, "
               "forgotten_at REAL NOT NULL, question_sha TEXT NOT NULL DEFAULT '', "
               "PRIMARY KEY (tenant_id, session_key, turn_number, fact_key))")
    db.execute("INSERT INTO memory_fact_keepouts VALUES ('default', 'k', 3, 'i:abc', 1.0, 'sha')")
    db.commit()
    ensure_primary_schema(db)
    ensure_primary_schema(db)  # once
    assert db.execute("SELECT tenant_id, session_key, turn_number, fact_key, question_sha, turn_uid "
                      "FROM memory_fact_keepouts").fetchall() == [("default", "k", 3, "i:abc", "sha", "")]
    pk = [r[1] for r in sorted(db.execute("PRAGMA table_info(memory_fact_keepouts)").fetchall(), key=lambda r: r[5])
          if r[5]]
    assert pk == ["tenant_id", "session_key", "turn_number", "fact_key", "turn_uid"]
    for uid in ("uid-a", "uid-b"):
        db.execute("INSERT OR REPLACE INTO memory_fact_keepouts (tenant_id, session_key, turn_number, fact_key, "
                   "question_sha, forgotten_at, turn_uid) VALUES ('default', 'k', 4, 'i:abc', 'q', 2.0, ?)", (uid,))
    assert db.execute("SELECT COUNT(*) FROM memory_fact_keepouts WHERE turn_number = 4").fetchone()[0] == 2
    db.close()


# ── the scan of old chats asks by each stored turn's id ──────────────────


QUESTION = {"en": "I moved to Porto last spring.", "ar": "انتقلت إلى بورتو الربيع الماضي."}


def _scan_module():
    spec = importlib.util.spec_from_file_location("_scan_by_id", ROOT / "scripts" / "scan_old_sessions.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_old_chat_scan_keeps_the_forgotten_turn_out_and_scans_its_repeat(mem, monkeypatch, lang):
    """A chat asked one question twice; the user forgot the first turn (by
    its id). The scan of old chats asked the ledger by number and question,
    so the repeat was refused too and never scanned. Now each stored turn is
    asked by its id: the first stays out, the repeat is scanned, with its id."""
    scan = _scan_module()
    q = QUESTION[lang]
    conn = forget._open()
    try:
        conn.execute("INSERT INTO memory_forgotten (tenant_id, session_key, turn_number, question_sha, episode_id, "
                     "forgotten_at, turn_uid) VALUES ('default', 's-old', 1, ?, '', 1.0, 'uid-first')",
                     (forget.question_sha(q),))
        conn.commit()
    finally:
        conn.close()
    scanned: list[tuple[int, str]] = []

    def extraction(primary, ops, user, answer, *, session_id, turn, tenant_id, said_by=None, turn_uid=""):
        scanned.append((turn, turn_uid))
        return 0

    monkeypatch.setattr(scan, "run_heuristic_extraction", extraction)
    session = {"session_id": "s-old", "thread_id": "s-old", "tenant_id": "default", "messages": [
        {"role": "user", "content": q, UID: "uid-first"}, {"role": "assistant", "content": "Noted."},
        {"role": "user", "content": q, UID: "uid-second"}, {"role": "assistant", "content": "Noted again."}]}
    asyncio.run(scan.scan_session(mem.db, mem.ops, session))
    assert scanned == [(2, "uid-second")], scanned
