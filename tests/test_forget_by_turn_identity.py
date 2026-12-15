"""A forgotten turn stays forgotten by its id, and takes nothing of another
turn (section 15 I, 2026-12).

The interim fix named a turn by its question at any number. That still lost
two ways, each a probe below that fails on it:

- the same question asked twice in one chat: the ledger counted questions,
  so reconcile wrote the forgotten turn back (its own answer) and left the
  other out -- in the chat, and in a fork of it;
- the same number AND question (a trimmed state counts again): a forget of
  one took the other's facts, and a later turn asking the same question was
  refused for good;
- a restore of a memory backup made before a chat's past was forgotten: the
  replay forgot what the copy held, and reconcile wrote the rest back.

Now every turn has an id (``agent/turn_identity.py``) on its stored row and
on every memory row it produces, and the ledger names it. English and
Arabic alike.
"""

from __future__ import annotations

import sqlite3
import time
from datetime import UTC, datetime

import pytest
from kazma_core.memory import forget

from tests._memory_plant import open_mem


#: The key a turn's id is kept under (``UID``), spelled out so
#: each probe runs against code that predates it.
UID = "turn_uid"


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    yield from open_mem(tmp_path, monkeypatch)


def _iso(days_ago: float) -> str:
    return datetime.fromtimestamp(time.time() - days_ago * 86400, UTC).isoformat()


def _store(mem, session: str, thread: str, messages: list[dict]) -> None:
    from kazma_ui.session_manager import ChatSession, SessionManager

    store = SessionManager(db_path=str(mem.dir / "chat_sessions.db"))
    try:
        store.put(ChatSession(session_id=session, tenant_id="default", thread_id=thread, title="t",
                              messages=messages))
    finally:
        store.close()


def _live(key: str, turn: int, question: str, answer: str, uid: str, *, days: float = 40) -> str:
    """The live writer's episode of a turn: its number is the state's."""
    from kazma_core.memory.dual_write import mirror_episode

    eid = mirror_episode(session_id=key, turn_number=turn, user_text=question, assistant_text=answer,
                         created_at=time.time() - days * 86400, metadata={UID: uid})
    assert eid
    return eid


def _reconcile(mem) -> dict:
    from kazma_core.memory import turn_reconcile

    return turn_reconcile._reconcile(mem.db, ("", ""), time.monotonic() + 60, time.time())


def _held(mem, needle: str) -> list[tuple]:
    """Every memory not forgotten whose question or answer holds *needle*."""
    return mem.db.execute(
        "SELECT id, turn_number FROM episodes WHERE tier != ? AND (user_text LIKE ? OR assistant_text LIKE ?)",
        (forget.FORGOTTEN_TIER, f"%{needle}%", f"%{needle}%")).fetchall()


def _row(role: str, content: str, uid: str = "", days: float = 40) -> dict:
    row = {"role": role, "content": content, "ts": _iso(days)}
    if uid:
        row[UID] = uid
    return row


QUESTION = {"en": "what did the lab say about my results?", "ar": "وش قال المختبر عن نتايجي؟"}
FIRST = {"en": "Answer one: SECRET-ALPHA is fine", "ar": "الجواب الأول: SECRET-ALPHA سليم"}
SECOND = {"en": "Answer two: SECRET-BRAVO needs a retest", "ar": "الجواب الثاني: SECRET-BRAVO يحتاج إعادة"}


def _asked_twice(mem, key: str, lang: str) -> str:
    """A chat-app chat asked one question twice. The state counted a message
    of a file alone, so the second turn is live turn 3 and stored turn 2; its
    memory is written, the first turn's is not (the write was lost)."""
    q = QUESTION[lang]
    _store(mem, key, key, [
        _row("user", q, "uid-first", 41), _row("assistant", FIRST[lang], days=41),
        _row("user", q, "uid-second", 40), _row("assistant", SECOND[lang], days=40)])
    return _live(key, 3, q, SECOND[lang], "uid-second")


# ── reconcile ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_forgotten_one_of_a_question_asked_twice_stays_forgotten(mem, lang):
    """Fails on the count by question: the ledger held one of the question,
    the first stored turn took it, and the second -- the forgotten one --
    was written back with its answer."""
    eid = _asked_twice(mem, "gw-telegram-900", lang)
    assert forget.forget_episode(eid, tenant_id="default")["ok"]
    assert _reconcile(mem)["turns_written"] == 1
    forget.converge()
    assert _held(mem, "SECRET-BRAVO") == []
    assert len(_held(mem, "SECRET-ALPHA")) == 1  # the turn memory lost is written
    assert _reconcile(mem)["turns_written"] == 0


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_reconciled_turn_carries_its_id_and_a_forget_of_it_holds(mem, lang):
    q = QUESTION[lang]
    _store(mem, "s-r", "th-r", [_row("user", q, "uid-r"), _row("assistant", FIRST[lang])])
    assert _reconcile(mem)["turns_written"] == 1
    [(eid, _turn)] = _held(mem, "SECRET-ALPHA")
    meta = mem.db.execute("SELECT metadata_json FROM episodes WHERE id = ?", (eid,)).fetchone()[0]
    assert forget.turn_uid_of(meta) == "uid-r"
    assert forget.forget_episode(eid, tenant_id="default")["ok"]
    assert _reconcile(mem)["turns_written"] == 0
    assert _held(mem, "SECRET-ALPHA") == []


# ── one turn's forget never touches another's ─────────────────────────────

FACTS = {"en": ("update my details", ("lives_in", "Porto"), ("favorite_color", "teal")),
         "ar": ("حدّث بياناتي", ("lives_in", "بورتو"), ("favorite_color", "أزرق مخضر"))}


def _turn_with_fact(mem, question: str, predicate: str, value: str, uid: str) -> str:
    from kazma_core.memory.belief_mutation import mutate_belief

    eid = _live("c-trim", 9, question, f"Noted {value}.", uid)
    out = mutate_belief(mem.db, "user", predicate, value, extraction_method="user_explicit", tenant_id="default",
                        source_session="c-trim", source_turn=9, source_question=question, source_turn_uid=uid)
    assert out.get("belief_id"), out
    return eid


def _current(mem, predicate: str) -> list[str]:
    return [r[0] for r in mem.db.execute(
        "SELECT object FROM beliefs WHERE predicate = ? AND invalidated_at IS NULL AND valid_until IS NULL "
        "AND object != ''", (predicate,))]


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_forgetting_one_turn_keeps_another_turns_facts_of_its_number_and_question(mem, lang):
    """A trimmed state numbers two turns 9, and both asked the same words:
    by number and question they were one turn, and a forget emptied both."""
    q, (p1, v1), (p2, v2) = FACTS[lang]
    first = _turn_with_fact(mem, q, p1, v1, "uid-a")
    _turn_with_fact(mem, q, p2, v2, "uid-b")
    out = forget.forget_episode(first, tenant_id="default")
    assert out["ok"] and out["facts_forgotten"] == 1
    assert _current(mem, p1) == [] and _current(mem, p2) == [v2]
    forget.converge()
    assert _current(mem, p1) == [] and _current(mem, p2) == [v2]
    assert len(_held(mem, v2)) == 1


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_later_turn_asking_a_forgotten_question_after_a_trim_is_remembered(mem, lang):
    """After a trim a new turn asks the forgotten turn's words under its
    number: by number and question it was refused for good. The forgotten
    turn itself stays refused under any number."""
    from kazma_core.memory.dual_write import write_episode

    q, _, _ = FACTS[lang]
    eid = _live("c-trim", 9, q, "first answer", "uid-old")
    assert forget.forget_episode(eid, tenant_id="default")["ok"]
    again, _ = write_episode(session_id="c-trim", turn_number=4, user_text=q, assistant_text="first answer",
                             metadata={UID: "uid-old"})
    assert again == "refused"
    later, _ = write_episode(session_id="c-trim", turn_number=9, user_text=q, assistant_text="later answer",
                             metadata={UID: "uid-new"})
    assert later == "written"
    forget.converge()
    assert len(_held(mem, "later answer")) == 1 and _held(mem, "first answer") == []


# ── a fork ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_fork_keeps_the_forgotten_turn_out_by_its_id(mem, lang):
    """A fork's transcript holds the source's turns under their ids, and
    inherits the ledger: the forgotten turn of a question asked twice stays
    out of the fork too, the other is the fork's."""
    eid = _asked_twice(mem, "gw-src", lang)
    assert forget.forget_episode(eid, tenant_id="default")["ok"]
    q = QUESTION[lang]
    _store(mem, "gw-fork", "gw-fork", [
        _row("user", q, "uid-first", 41), _row("assistant", FIRST[lang], days=41),
        _row("user", q, "uid-second", 40), _row("assistant", SECOND[lang], days=40)])
    forget.inherit_ledger("gw-src", "gw-fork")
    _reconcile(mem)
    forget.converge()
    assert _held(mem, "SECRET-BRAVO") == []
    assert {r[0] for r in mem.db.execute(
        "SELECT session_id FROM episodes WHERE tier != ? AND assistant_text LIKE '%SECRET-ALPHA%'",
        (forget.FORGOTTEN_TIER,))} == {"gw-src", "gw-fork"}


# ── a restore ─────────────────────────────────────────────────────────────

def _backup(mem, tmp_path):
    path = tmp_path / "t0.db"
    copy = sqlite3.connect(str(path))
    try:
        mem.db.backup(copy)
    finally:
        copy.close()
    return path


def _two_days_ago() -> None:
    """Every journal entry so far, made two days earlier: the convergence
    pass forgets a chat's rows written before its forget for a day (the race
    window), and the case here is a restore after that."""
    from kazma_core.memory import forget_journal

    conn = forget_journal._connect()
    try:
        conn.execute("UPDATE forget_journal SET at = at - ?", (2 * 86400,))
    finally:
        conn.close()


def _restore(mem, path) -> None:
    copy = sqlite3.connect(str(path))
    try:
        copy.backup(mem.db)
    finally:
        copy.close()


LATER = {"en": ["my diagnosis is celiac DIAG-5", "the dose is DIAG-6", "the clinic is DIAG-7"],
         "ar": ["تشخيصي سيلياك DIAG-5", "الجرعة DIAG-6", "العيادة DIAG-7"]}


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_restore_from_before_a_chats_past_was_forgotten_brings_none_of_it_back(mem, lang, tmp_path):
    """Backup at T0; turns said after it; the chat's past forgotten,
    the chat let back in; the T0 backup restored. The restored copy never
    held those turns, so the replay forgot nothing and reconcile wrote them."""
    backup = _backup(mem, tmp_path)
    rows = []
    for i, text in enumerate(LATER[lang]):
        rows += [_row("user", text, f"uid-later-{i}", 30 - i), _row("assistant", f"noted {i}", days=30 - i)]
        _live("s-m11", i + 1, text, f"noted {i}", f"uid-later-{i}", days=30 - i)
    _store(mem, "s-m11", "th-m11", rows)
    assert forget.set_chat_remembered("s-m11", False, tenant_id="default")["ok"]
    assert forget.forget_chat("s-m11", tenant_id="default")["ok"]
    assert forget.set_chat_remembered("s-m11", True, tenant_id="default")["ok"]
    assert _held(mem, "DIAG-") == []
    _two_days_ago()  # the restore comes more than a day later: past the race window
    # The restore: the T0 copy over the live file, then what the Memory
    # page's restore runs (converge, reconcile, converge).
    _restore(mem, backup)
    forget.converge()
    _reconcile(mem)
    forget.converge()
    assert _held(mem, "DIAG-") == []


def test_a_restore_without_the_chat_forget_brings_the_turns_back(mem, tmp_path):
    """Control of the restore probe: with no forget, the turns said after the
    backup are written back by reconcile (the probe can tell)."""
    backup = _backup(mem, tmp_path)
    _store(mem, "s-m11c", "th-m11c", [_row("user", LATER["en"][0], "uid-c", 30), _row("assistant", "noted")])
    _restore(mem, backup)
    _reconcile(mem)
    assert len(_held(mem, "DIAG-5")) == 1


# ── the ledger keeps two turns of one number and question apart ───────────


def test_two_turns_of_one_number_and_question_are_two_ledger_rows(mem):
    """The ledger's key holds the turn id: a second forget of the same
    number and question under another id is its own row (``INSERT OR
    IGNORE`` dropped it, and a writer asking by id let it back in)."""
    q, _, _ = FACTS["en"]
    a = _live("c-two", 9, q, "answer a", "uid-a")
    b = _live("c-two", 9, q, "answer b", "uid-b", days=39)
    assert a != b  # the id holds the turn's id: two turns, two memories
    for eid in (a, b):
        assert forget.forget_episode(eid, tenant_id="default")["ok"]
    assert forget.forgotten_turn_uids(mem.db, tenant_id="default", keys=["c-two"]) == {"uid-a", "uid-b"}


def test_a_ledger_from_before_ids_is_rebuilt_with_its_rows(tmp_path):
    """The schema step: an old ledger (no ``turn_uid``) keeps every row and
    gains the id in its key."""
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    db = sqlite3.connect(str(tmp_path / "old.db"))
    db.execute("CREATE TABLE memory_forgotten (tenant_id TEXT NOT NULL DEFAULT 'default', session_key TEXT NOT NULL, "
               "turn_number INTEGER NOT NULL DEFAULT 0, question_sha TEXT NOT NULL DEFAULT '', episode_id TEXT, "
               "forgotten_at REAL NOT NULL, PRIMARY KEY (tenant_id, session_key, turn_number, question_sha))")
    db.execute("INSERT INTO memory_forgotten VALUES ('default', 'k', 3, 'abc', 'e1', 1.0)")
    db.execute("INSERT INTO memory_forgotten VALUES ('default', 'k', 0, '', NULL, 2.0)")
    db.commit()
    ensure_primary_schema(db)
    ensure_primary_schema(db)  # once
    assert db.execute("SELECT tenant_id, session_key, turn_number, question_sha, episode_id, turn_uid "
                      "FROM memory_forgotten ORDER BY turn_number").fetchall() == [
        ("default", "k", 0, "", None, ""), ("default", "k", 3, "abc", "e1", "")]
    pk = [r[1] for r in sorted(db.execute("PRAGMA table_info(memory_forgotten)").fetchall(), key=lambda r: r[5])
          if r[5]]
    assert pk == ["tenant_id", "session_key", "turn_number", "question_sha", "turn_uid"]
    db.close()


def _settled(mem):
    from kazma_core.memory import turn_reconcile

    turn_reconcile._reconcile(mem.db, ("", ""), time.monotonic() + 60, time.time() + 3600)
    forget.converge()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_private_turn_survives_gateway_resync_and_restore(mem, lang, monkeypatch, tmp_path):
    from kazma_gateway.agent_handler import graph
    from kazma_ui import session_manager

    key = "gw-telegram-777"
    backup = _backup(mem, tmp_path)
    store = session_manager.SessionManager(db_path=str(mem.dir / "chat_sessions.db"))
    monkeypatch.setattr(session_manager, "get_session_manager", lambda: store)
    rows = [{"role": "user", "content": QUESTION[lang], UID: "public"},
            {"role": "assistant", "content": FIRST[lang]}]
    try:
        graph._sync_platform_session_to_web(key, "telegram", {}, rows)
        before = store.get(key).messages[0].get("ts")
        assert forget.set_chat_remembered(key, False, tenant_id="default")["ok"]
        rows += [{"role": "user", "content": QUESTION[lang], UID: "private"},
                 {"role": "assistant", "content": SECOND[lang]}]
        graph._sync_platform_session_to_web(key, "telegram", {}, rows)
        saved = store.get(key).messages
        assert forget.set_chat_remembered(key, True, tenant_id="default")["ok"]
    finally:
        store.close()
    _settled(mem)
    assert not _held(mem, "SECRET-BRAVO")
    assert len(_held(mem, "SECRET-ALPHA")) == 1
    assert before and saved[0]["ts"] == before and saved[2]["ts"]
    _restore(mem, backup)
    _store(mem, key, key, [])
    forget.converge()
    assert forget.turn_kept_out(key, 77, "", tenant_id="default", turn_uid="private")
    assert not forget.turn_kept_out(key, 1, "", tenant_id="default", turn_uid="public")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_private_turn_in_fork_stays_out_even_with_an_older_clock(mem, lang):
    from kazma_ui.thread_rewind import _projected_transcript

    _store(mem, "source", "source", [])
    assert forget.set_chat_remembered("source", False, tenant_id="default")["ok"]
    rows = [_row("user", QUESTION[lang], "private"), _row("assistant", SECOND[lang])]
    _store(mem, "source", "source", rows)
    assert forget.inherit_ledger("source", "fork")["chat_kept_out"]
    projected = _projected_transcript(rows)
    _store(mem, "fork", "fork", projected)
    assert forget.set_chat_remembered("fork", True, tenant_id="default")["ok"]
    _settled(mem)
    assert not _held(mem, "SECRET-BRAVO")
    assert projected[0][UID] == "private" and projected[0]["ts"] == rows[0]["ts"]


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_private_turn_forgotten_after_fork_including_pending_copies(mem, lang, monkeypatch):
    from kazma_ui.thread_rewind import _projected_transcript

    rows = [_row("user", QUESTION[lang], "shared"), _row("assistant", SECOND[lang])]
    _store(mem, "source", "source", rows)
    eid = _live("source", 1, QUESTION[lang], SECOND[lang], "shared")
    forget.inherit_ledger("source", "fork")
    _store(mem, "fork", "fork", _projected_transcript(rows))
    _settled(mem)
    before = len(_held(mem, "SECRET-BRAVO"))
    _live("other-copy", 7, QUESTION[lang], SECOND[lang], "shared")
    _live("fork", 1, QUESTION[lang], FIRST[lang], "different")
    assert forget.forget_episode(eid, tenant_id="default")["ok"]
    _settled(mem)
    assert not _held(mem, "SECRET-BRAVO")
    assert len(_held(mem, "SECRET-ALPHA")) == 1
    assert before == 1
    assert forget.turn_kept_out("future-fork", 8, "", tenant_id="default", turn_uid="shared")
    monkeypatch.setattr("kazma_core.memory.tenant_view.spaces_enforced", lambda: True)
    assert not forget.turn_kept_out("source", 1, "", tenant_id="other", turn_uid="shared")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_private_turn_queued_when_mentions_forgotten(mem, lang, tmp_path):
    from kazma_core.memory.consolidator import _defer_turn_memory

    backup = _backup(mem, tmp_path)
    rows = [_row("user", LATER[lang][0], "queued"), _row("assistant", SECOND[lang])]
    _store(mem, "session", "thread", rows)
    _defer_turn_memory(rows, session_id="session", turn=7, tenant_id="default", why="full", turn_uid="queued")
    assert forget.forget_mentions("DIAG-5", tenant_id="default")["ok"]
    _settled(mem)
    assert not _held(mem, "DIAG-5")
    assert not mem.ops.execute("SELECT id FROM memory_task_queue WHERE payload_json LIKE '%DIAG-5%'").fetchall()
    _restore(mem, backup)
    forget.converge()
    _settled(mem)
    assert not _held(mem, "DIAG-5")
    assert forget.turn_kept_out("thread", 1, "", tenant_id="default", turn_uid="queued")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_private_turn_without_time_or_id_fails_closed(mem, lang):
    key = "gw-slack-2"
    assert forget.set_chat_remembered(key, False, tenant_id="default")["ok"]
    _store(mem, key, key, [{"role": "user", "content": QUESTION[lang]},
                           {"role": "assistant", "content": SECOND[lang]}])
    assert forget.set_chat_remembered(key, True, tenant_id="default")["ok"]
    _settled(mem)
    assert not _held(mem, "SECRET-BRAVO")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_private_turn_by_id_across_queue_transcript_and_mirror(mem, lang):
    import json

    from kazma_core.memory import recall, transcript_recall
    from kazma_core.memory.consolidator import _defer_turn_memory

    eid = _live("source", 1, QUESTION[lang], SECOND[lang], "secret")
    rows = []
    for uid, answer, number in [("public", FIRST[lang], 1), ("secret", SECOND[lang], 8)]:
        turn = [_row("user", QUESTION[lang], uid), _row("assistant", answer)]
        rows.extend(turn)
        _defer_turn_memory(turn, session_id="source", turn=number, tenant_id="default", why="full", turn_uid=uid)
    assert forget.forget_episode(eid, tenant_id="default")["ok"]
    queued = [json.loads(row[0]) for row in mem.ops.execute(
        "SELECT payload_json FROM memory_task_queue WHERE task_type = 'post_turn_memory'")]
    assert {q[UID]: q["assistant_text"] for q in queued} == {"secret": "", "public": FIRST[lang]}
    kept = transcript_recall._Reader(["secret"], "default")._kept("fork", "fork", json.dumps(rows))
    assert "SECRET-BRAVO" not in kept and "SECRET-ALPHA" in kept
    mirror = {uid: {"session_id": "fork", "metadata_json": {UID: uid}, "user_text": QUESTION[lang]}
              for uid in ("secret", "public")}
    assert recall._locally_forgotten(mirror, tenant_id="default") == {"secret"}


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_private_turn_delayed_fork_fact_is_refused_at_mutation(mem, lang):
    from kazma_core.memory.belief_mutation import mutate_belief

    question, (predicate, value), _ = FACTS[lang]
    assert forget.keep_turn_out("source", 1, question, tenant_id="default", turn_uid="removed")
    result = mutate_belief(mem.db, "user", predicate, value, extraction_method="user_explicit",
                           tenant_id="default", source_session="fork", source_turn=9,
                           source_question=question, source_turn_uid="removed")
    assert result.get("rejected") == "forgotten"
    assert not _current(mem, predicate)

    from kazma_core.memory.belief_mutation import end_belief

    kept = mutate_belief(mem.db, "user", predicate, value, extraction_method="user_explicit",
                         tenant_id="default", source_session="fork", source_turn=9,
                         source_question=question, source_turn_uid="kept")
    ending = end_belief(mem.db, kept["belief_id"], tenant_id="default", extraction_method="user_explicit",
                        source_session="fork", source_turn=9, source_turn_uid="removed")
    assert ending["rejected"] == "forgotten"
    assert _current(mem, predicate) == [value]
