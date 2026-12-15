"""What the old forget bugs left in memory: found, counted and -- where the
stores prove it -- repaired (section 15 I2, 2026-12).

Until chat turns had ids the forget ledger named a turn by its number, and
the live writer and turn reconcile numbered one turn two ways. Three kinds
of damage stayed on installs after the fixes; the one-time pass
``memory/old_turn_damage.py`` ("memory old turn damage"):

1. a forgotten turn turn reconcile wrote back under the stored chat's number
   -- forgotten again when the ledger or the journal proves it, never another
   turn's memory or facts;
2. a turn said while its chat was kept out, written back after "remember" --
   forgotten when the journal's keep-out span covers it, left and counted
   when the keep-out began before the journal;
3. facts a forget of another turn of their number emptied while their own
   turn is remembered -- counted (and, only when the owner turns it on,
   learned again).

Each probe in English and Arabic; each old shape is planted as the old code
left it (the live copy forgotten under the graph's number, reconcile's copy
under the stored chat's, facts with no question stamp).
"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import time
from datetime import UTC, datetime

import pytest
from kazma_core.memory import forget

from tests._memory_plant import open_mem

LANGS = ["en", "ar"]
#: (question, answer, a word only the turn holds)
SECRET = {"en": ("my blood type is AB negative, keep it between us", "Noted: AB negative.", "negative"),
          "ar": ("فصيلة دمي أي بي سالب، خلها بيننا", "تم: أي بي سالب.", "سالب")}
OTHER = {"en": ("what is the capital of Peru", "Lima.", "Peru"), "ar": ("ما هي عاصمة البيرو", "ليما.", "البيرو")}
THANKS = {"en": ("thanks, that helps", "You're welcome."), "ar": ("شكرا، هذا يساعد", "العفو.")}
DAY = 86400.0


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    yield from open_mem(tmp_path, monkeypatch)


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat()


def _when(days_ago: float) -> float:
    """A time the chat store keeps exactly (an ISO stamp read back)."""
    from kazma_core.memory.chat_history import epoch_of

    return float(epoch_of(_iso(time.time() - days_ago * DAY)))


def _store(mem, turns: list[tuple[str, str, float]], *, session: str, thread: str) -> None:
    from kazma_ui.session_manager import ChatSession, SessionManager

    messages: list[dict] = []
    for question, answer, at in turns:
        messages += [{"role": "user", "content": question, "ts": _iso(at)}, {"role": "assistant", "content": answer}]
    store = SessionManager(db_path=str(mem.dir / "chat_sessions.db"))
    try:
        store.put(ChatSession(session_id=session, tenant_id="default", thread_id=thread, title="t",
                              messages=messages))
    finally:
        store.close()


def _live(key: str, turn: int, question: str, answer: str, at: float) -> str:
    from kazma_core.memory.dual_write import mirror_episode

    eid = mirror_episode(session_id=key, turn_number=turn, user_text=question, assistant_text=answer,
                         created_at=at)
    assert eid
    return eid


def _reconciled(monkeypatch, key: str, turn: int, question: str, answer: str, at: float) -> str:
    """Turn reconcile's copy as it wrote it before the fixes: the stored
    chat's number and the user message's own time; the ledger asked for that
    number alone (the old rule, so never refused here)."""
    from kazma_core.memory.dual_write import mirror_episode

    with monkeypatch.context() as m:
        m.setattr(forget, "refuses_write", lambda *a, **k: False)
        eid = mirror_episode(session_id=key, turn_number=turn, user_text=question, assistant_text=answer,
                             source="turn_reconcile", created_at=at, metadata={})
    assert eid
    return eid


def _old_fact(mem, fid: str, session: str, turn: int, predicate: str, value: str, at: float,
              meta: dict | None = None) -> str:
    """A fact as the fact passes filed it before the question stamp: its
    turn's session and number, stated at the turn's time."""
    mem.db.execute(
        "INSERT INTO beliefs (id, tenant_id, subject, predicate, predicate_type, object, confidence, "
        "structural_importance, source_trust_weight, valid_from, ingested_at, source_session, source_turn, "
        "extraction_method, metadata_json) VALUES (?, 'default', 'user', ?, 'functional', ?, 1, 1, 1, ?, ?, ?, ?, "
        "'user_stated', ?)", (fid, predicate, value, at, at + 1, session, turn, json.dumps(meta or {})))
    mem.db.commit()
    return fid


def _value(mem, fid: str) -> str:
    return str(mem.db.execute("SELECT object FROM beliefs WHERE id = ?", (fid,)).fetchone()[0])


def _alive(mem, word: str) -> set[str]:
    return {r[0] for r in mem.db.execute(
        "SELECT id FROM episodes WHERE tier != ? AND (user_text LIKE ? OR assistant_text LIKE ?)",
        (forget.FORGOTTEN_TIER, f"%{word}%", f"%{word}%")).fetchall()}


def _tier(mem, eid: str) -> str:
    return str(mem.db.execute("SELECT tier FROM episodes WHERE id = ?", (eid,)).fetchone()[0])


def _meta(mem, eid: str) -> dict:
    return json.loads(mem.db.execute("SELECT metadata_json FROM episodes WHERE id = ?", (eid,)).fetchone()[0] or "{}")


def _pass() -> dict:
    from kazma_core.memory.old_turn_damage import run_old_damage_pass

    return run_old_damage_pass()


def _counts(mem) -> dict:
    from kazma_core.memory.old_turn_damage import old_damage_counts

    return old_damage_counts(mem.db)


def _journal(mem) -> sqlite3.Connection:
    from kazma_core.memory import forget_journal

    forget_journal.state()  # the file and its tables
    return sqlite3.connect(str(mem.dir / "memory_forget_journal.db"))


def _journal_entries(mem) -> int:
    conn = _journal(mem)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM forget_journal").fetchone()[0])
    finally:
        conn.close()


def _journaled(mem, kind: str, at: float, **kw) -> None:
    """A journal entry, dated as the old code wrote it then and applied to
    the memory database as it was then."""
    from kazma_core.memory import forget_journal

    seq = forget_journal.append(kind, tenant_id="default", **kw)
    conn = sqlite3.connect(forget_journal_path())
    try:
        conn.execute("UPDATE forget_journal SET at = ? WHERE seq = ?", (at, seq))
        conn.commit()
    finally:
        conn.close()
    forget_journal.mark_applied(mem.db, seq)
    mem.db.commit()


def forget_journal_path() -> str:
    from kazma_core.paths import memory_forget_journal_db

    return memory_forget_journal_db()


def _reconcile_writes(mem) -> int:
    from kazma_core.memory import turn_reconcile

    return int(turn_reconcile._reconcile(mem.db, ("", ""), time.monotonic() + 60, time.time())["turns_written"])


# ── 1. a forgotten turn written back ──────────────────────────────────────


def _written_back(mem, monkeypatch, lang: str) -> dict:
    """A web chat (session s1, thread th1). The live writer numbered its
    turns by the graph's state (the secret turn 4 after a trim); the person
    forgot the secret; turn reconcile counted the stored chat (turn 2),
    asked the ledger for (2, the question), was not refused, and wrote the
    question and answer back under the thread id, its fact with it."""
    q, a, _word = SECRET[lang]
    oq, oa, _oword = OTHER[lang]
    tq, ta = THANKS[lang]
    t1, t2, t3 = _when(40), _when(39), _when(38)
    _store(mem, [(oq, oa, t1), (q, a, t2), (tq, ta, t3)], session="s1", thread="th1")
    other = _live("s1", 1, oq, oa, t1 + 5)
    secret = _live("s1", 4, q, a, t2 + 5)
    _live("s1", 5, tq, ta, t3 + 5)
    back = _reconciled(monkeypatch, "th1", 2, q, a, t2)
    _old_fact(mem, "b_other", "s1", 1, "asked_about", oq, t1 + 5)
    _old_fact(mem, "b_back", "th1", 2, "blood_type", a, t2)
    assert forget.forget_episode(secret, tenant_id="default")["ok"]
    return {"other": other, "secret": secret, "back": back}


@pytest.mark.parametrize("lang", LANGS)
def test_without_the_pass_the_written_back_turn_stays(mem, monkeypatch, lang):
    """The gap, and the negative control of every probe below: the ledger
    names the live number, so neither the convergence pass nor reconcile
    sees the copy reconcile wrote under the stored chat's."""
    turn = _written_back(mem, monkeypatch, lang)
    forget.converge()
    assert _alive(mem, SECRET[lang][2]) == {turn["back"]}
    assert _value(mem, "b_back") == SECRET[lang][1]


@pytest.mark.parametrize("lang", LANGS)
def test_a_forgotten_turn_written_back_is_forgotten_again_everywhere(mem, monkeypatch, lang):
    turn = _written_back(mem, monkeypatch, lang)
    assert turn["back"] in mem.vectors.held
    journal = _journal_entries(mem)

    report = _pass()
    assert report["written_back"] == 1 and report["forgotten_ids"] == [turn["back"]]
    assert _alive(mem, SECRET[lang][2]) == set()
    assert _tier(mem, turn["back"]) == forget.FORGOTTEN_TIER
    assert _meta(mem, turn["back"])["forgotten"]["by"] == "old_written_back"
    # Its fact, its remote vector, and a journal entry (a restored older
    # memory loses it again).
    assert _value(mem, "b_back") == ""
    assert turn["back"] not in mem.vectors.held
    assert _journal_entries(mem) == journal + 1
    # Nothing else: the other turn and its fact stay.
    assert _tier(mem, turn["other"]) != forget.FORGOTTEN_TIER
    assert _value(mem, "b_other") == OTHER[lang][0]
    # Turn reconcile does not write it back, nor the convergence pass undo it.
    assert _reconcile_writes(mem) == 0
    forget.converge()
    assert _alive(mem, SECRET[lang][2]) == set()
    assert _counts(mem)["written_back"] == 1


@pytest.mark.parametrize("lang", LANGS)
def test_a_second_run_changes_nothing(mem, monkeypatch, lang):
    _written_back(mem, monkeypatch, lang)
    _pass()
    before = _counts(mem)
    rows = mem.db.execute("SELECT id, tier, metadata_json FROM episodes ORDER BY id").fetchall()
    report = _pass()
    assert (report["written_back"], report["kept_out"], report["facts_emptied"], report["kept"],
            sum(report["left"].values())) == (0, 0, 0, 0, 0)
    assert _counts(mem) == before
    assert mem.db.execute("SELECT id, tier, metadata_json FROM episodes ORDER BY id").fetchall() == rows


def _asked_twice(mem, monkeypatch, lang: str, *, forget_first: bool) -> dict:
    """A chat app's chat (one key) asked the secret twice, the live writer
    numbering the second ask 6; the person forgot one ask. Turn reconcile
    counted one memory of the question and wrote a copy of the stored turn
    3 -- the forgotten turn itself when the second ask was forgotten, a
    second copy of a remembered turn when the first was."""
    q, a, _word = SECRET[lang]
    oq, oa, _oword = OTHER[lang]
    t1, t2, t3 = _when(40), _when(39), _when(38)
    key = "gw-telegram-5"
    _store(mem, [(q, a, t1), (oq, oa, t2), (q, a, t3)], session=key, thread=key)
    first = _live(key, 1, q, a, t1 + 5)
    _live(key, 2, oq, oa, t2 + 5)
    second = _live(key, 6, q, a, t3 + 5)
    back = _reconciled(monkeypatch, key, 3, q, a, t3)
    assert forget.forget_episode(first if forget_first else second, tenant_id="default")["ok"]
    return {"first": first, "second": second, "back": back}


@pytest.mark.parametrize("lang", LANGS)
def test_a_question_asked_twice_and_forgotten_once_keeps_one(mem, monkeypatch, lang):
    """The second ask forgotten: reconcile's copy of it is forgotten again,
    and the first ask -- its own turn -- stays: one forget, one turn."""
    turn = _asked_twice(mem, monkeypatch, lang, forget_first=False)
    assert _pass()["written_back"] == 1
    assert _alive(mem, SECRET[lang][2]) == {turn["first"]}


@pytest.mark.parametrize("lang", LANGS)
def test_a_copy_of_the_remembered_ask_is_kept(mem, monkeypatch, lang):
    """The first ask forgotten: reconcile's copy holds the second ask, which
    the person never forgot. It stays, marked, and nothing is forgotten."""
    turn = _asked_twice(mem, monkeypatch, lang, forget_first=True)
    report = _pass()
    assert report["written_back"] == 0 and report["kept"] == 1
    assert _alive(mem, SECRET[lang][2]) == {turn["second"], turn["back"]}
    assert _meta(mem, turn["back"])["old_damage"]["state"] == "kept"


@pytest.mark.parametrize("lang", LANGS)
def test_a_chats_forgotten_past_written_back_is_forgotten_again(mem, monkeypatch, lang):
    """The chat's whole past forgotten (the journal's entry), before the
    forget ledgered every stored turn: a turn the live writer had missed was
    written back from the stored chat."""
    q, a, _word = SECRET[lang]
    t1 = _when(40)
    _store(mem, [(q, a, t1)], session="s2", thread="th2")
    _journaled(mem, "chat", _when(30), session_key="s2", detail=json.dumps({"keys": ["s2", "th2"]}))
    back = _reconciled(monkeypatch, "th2", 1, q, a, t1)
    forget.converge()
    assert _alive(mem, SECRET[lang][2]) == {back}, "the convergence pass reads a chat's forget for a day alone"
    assert _pass()["written_back"] == 1
    assert _alive(mem, SECRET[lang][2]) == set()


def _restored_ledger(mem, monkeypatch, lang: str, *, asked: int) -> list[str]:
    """A memory restored from before the live copy was written: the journal
    replayed its forget (the live number 7, the memory's id), the copy holds
    no tombstone, and reconcile wrote the stored turns back."""
    q, a, _word = SECRET[lang]
    times = [_when(40 - i) for i in range(asked)]
    key = "gw-telegram-9"
    _store(mem, [(q, a, at) for at in times], session=key, thread=key)
    forgotten_at = _when(20)
    mem.db.execute(
        "INSERT INTO memory_forgotten (tenant_id, session_key, turn_number, question_sha, episode_id, forgotten_at, "
        "turn_uid) VALUES ('default', ?, 7, ?, 'e_gone', ?, '')", (key, forget.question_sha(q), forgotten_at))
    mem.db.commit()
    return [_reconciled(monkeypatch, key, i + 1, q, a, at) for i, at in enumerate(times)]


@pytest.mark.parametrize("lang", LANGS)
def test_a_forget_with_no_tombstone_is_counted_against_its_turns(mem, monkeypatch, lang):
    """One forget of the question after the one turn that asked it: proven."""
    [back] = _restored_ledger(mem, monkeypatch, lang, asked=1)
    assert _pass()["written_back"] == 1
    assert _tier(mem, back) == forget.FORGOTTEN_TIER


@pytest.mark.parametrize("lang", LANGS)
def test_one_forget_of_a_question_asked_twice_with_no_tombstone_is_left(mem, monkeypatch, lang):
    """One forget, two turns that asked the question before it, nothing to
    say which: both left, counted and listed -- never a guess."""
    backs = _restored_ledger(mem, monkeypatch, lang, asked=2)
    report = _pass()
    assert report["written_back"] == 0
    assert report["left"] == {"forget_unverified": 2}
    assert sorted(report["left_ids"]["forget_unverified"]) == sorted(backs)
    assert _alive(mem, SECRET[lang][2]) == set(backs)
    assert _counts(mem)["left:forget_unverified"] == 2


@pytest.mark.parametrize("lang", LANGS)
def test_a_question_asked_again_after_its_forget_is_kept(mem, monkeypatch, lang):
    """The forget came between the two asks: it took the first, the only one
    said by then; the second ask is a turn of its own, remembered."""
    q, a, _word = SECRET[lang]
    key = "gw-telegram-10"
    t1, t2 = _when(40), _when(20)
    _store(mem, [(q, a, t1), (q, a, t2)], session=key, thread=key)
    mem.db.execute(
        "INSERT INTO memory_forgotten (tenant_id, session_key, turn_number, question_sha, episode_id, forgotten_at, "
        "turn_uid) VALUES ('default', ?, 7, ?, 'e_gone', ?, '')", (key, forget.question_sha(q), _when(30)))
    mem.db.commit()
    first = _reconciled(monkeypatch, key, 1, q, a, t1)
    again = _reconciled(monkeypatch, key, 2, q, a, t2)
    report = _pass()
    assert report["written_back"] == 1 and report["forgotten_ids"] == [first]
    assert _alive(mem, SECRET[lang][2]) == {again}
    assert _meta(mem, again)["old_damage"]["state"] == "kept"


@pytest.mark.parametrize("lang", LANGS)
def test_a_copy_whose_number_another_turn_holds_is_left(mem, monkeypatch, lang):
    """A forget of a turn from before ids takes its facts by number. When
    the chat remembers another turn of the copy's number, the copy is left:
    forgetting it would take that turn's fact."""
    q, a, _word = SECRET[lang]
    oq, oa, _oword = OTHER[lang]
    t1, t2 = _when(40), _when(39)
    key = "gw-telegram-6"
    _store(mem, [(oq, oa, t1), (q, a, t2)], session=key, thread=key)
    other = _live(key, 2, oq, oa, t1 + 5)  # a continue message counted
    secret = _live(key, 3, q, a, t2 + 5)
    _old_fact(mem, "b_other", key, 2, "asked_about", oq, t1 + 5)
    back = _reconciled(monkeypatch, key, 2, q, a, t2)
    assert forget.forget_episode(secret, tenant_id="default")["ok"]
    report = _pass()
    assert report["written_back"] == 0 and report["left"] == {"number_shared": 1}
    assert report["left_ids"]["number_shared"] == [back]
    assert _tier(mem, back) != forget.FORGOTTEN_TIER
    assert _tier(mem, other) != forget.FORGOTTEN_TIER and _value(mem, "b_other") == oq


# ── 2. turns said while the chat was kept out ─────────────────────────────

KEPT = {"en": (("before the keep-out I said hello", "hi"), ("my salary is 9100 a month", "ok"),
               ("after it, my cat is Miso", "cute")),
        "ar": (("قبل الإيقاف قلت مرحبا", "أهلا"), ("راتبي 9100 بالشهر", "تمام"), ("بعده، قطتي اسمها ميسو", "حلوة"))}


def _kept_out(mem, monkeypatch, lang: str, *, keep_out_journaled: bool = True) -> dict:
    """"Don't remember this chat" 50 days ago, "remember" 30 days ago, as the
    old code did it: the journal holds both, the ledger's whole-chat row went
    with the remember, and reconcile wrote every stored turn."""
    (bq, ba), (sq, sa), (aq, aa) = KEPT[lang]
    t1, t2, t3 = _when(60), _when(45), _when(20)
    _store(mem, [(bq, ba, t1), (sq, sa, t2), (aq, aa, t3)], session="s7", thread="th7")
    if keep_out_journaled:
        _journaled(mem, "keep_out", _when(50), session_key="s7", detail=json.dumps({"keys": ["s7"]}))
    _journaled(mem, "remember", _when(30), session_key="s7", detail=json.dumps({"keys": ["s7", "th7"]}))
    return {"before": _reconciled(monkeypatch, "th7", 1, bq, ba, t1),
            "secret": _reconciled(monkeypatch, "th7", 2, sq, sa, t2),
            "after": _reconciled(monkeypatch, "th7", 3, aq, aa, t3)}


@pytest.mark.parametrize("lang", LANGS)
def test_a_turn_said_while_the_chat_was_kept_out_is_forgotten(mem, monkeypatch, lang):
    turns = _kept_out(mem, monkeypatch, lang)
    forget.converge()
    assert _alive(mem, "9100") == {turns["secret"]}, "the negative control: nothing else applies the span"
    report = _pass()
    assert report["kept_out"] == 1 and report["forgotten_ids"] == [turns["secret"]]
    assert _alive(mem, "9100") == set()
    assert _meta(mem, turns["secret"])["forgotten"]["by"] == "old_kept_out"
    # The turn before the keep-out and the one after "remember" are memory's.
    assert _tier(mem, turns["before"]) != forget.FORGOTTEN_TIER
    assert _tier(mem, turns["after"]) != forget.FORGOTTEN_TIER
    assert _reconcile_writes(mem) == 0
    assert _counts(mem)["kept_out"] == 1


@pytest.mark.parametrize("lang", LANGS)
def test_a_keep_out_from_before_the_journal_is_left_and_counted(mem, monkeypatch, lang):
    """Only the "remember" is journaled: the keep-out's start is unknown.
    What was said before it is left, counted; what came after is kept."""
    turns = _kept_out(mem, monkeypatch, lang, keep_out_journaled=False)
    report = _pass()
    assert report["kept_out"] == 0
    assert sorted(report["left_ids"]["keep_out_unproven"]) == sorted([turns["before"], turns["secret"]])
    assert _meta(mem, turns["after"])["old_damage"]["state"] == "kept"
    assert _alive(mem, "9100") == {turns["secret"]}


# ── 3. facts emptied by another turn's forget ─────────────────────────────

TWO = {"en": (("I live in Porto now", "lives_in", "Porto"), ("my favourite colour is teal", "favorite_color", "teal")),
       "ar": (("أسكن في بورتو الحين", "lives_in", "بورتو"), ("لوني المفضل أزرق مخضر", "favorite_color", "أزرق مخضر"))}


def _shared_number(mem, lang: str, *, stamp_kept: bool = False) -> dict:
    """A trimmed chat: two turns the live writer both numbered 9, each with
    its fact, filed before the question stamp. Forgetting the first emptied
    the second's fact by its number. Reproduce that historical damage
    explicitly after proving today's forget spares the other statement."""
    (q1, p1, v1), (q2, p2, v2) = TWO[lang]
    key = "gw-telegram-77"
    t1, t2 = _when(40), _when(39)
    first = _live(key, 9, q1, "Noted.", t1)
    second = _live(key, 9, q2, "Noted.", t2)
    _old_fact(mem, "b_first", key, 9, p1, v1, t1)
    meta = {forget.TURN_SHA: forget.question_sha(q2)} if stamp_kept else {}
    _old_fact(mem, "b_second", key, 9, p2, v2, t2, meta)
    _old_fact(mem, "b_unrelated", "gw-telegram-other", 9, "pet", "Miso", t2)
    assert forget.forget_episode(first, tenant_id="default")["ok"]
    assert _value(mem, "b_first") == "" and _value(mem, "b_second") == v2
    if not stamp_kept:
        rows = mem.db.execute("SELECT * FROM beliefs WHERE id = 'b_second'").fetchall()
        assert forget._forget_fact_rows(mem.db, rows, now=time.time()) == ["b_second"]
        mem.db.commit()
    return {"first": first, "second": second}


@pytest.mark.parametrize("lang", LANGS)
def test_a_fact_emptied_by_another_turns_forget_is_counted_on_its_turn(mem, lang):
    turns = _shared_number(mem, lang)
    assert _value(mem, "b_second") == "", "the damage, as the old forget left it"
    report = _pass()
    assert (report["facts_emptied"], report["facts_turns"], report["facts_ids"]) == (1, 1, ["b_second"])
    mark = _meta(mem, turns["second"])["facts_emptied_by_number"]
    assert (mark["facts"], mark["ids"], mark["relearn"]) == (1, ["b_second"], "off")
    # Its data is gone and stays gone: nothing is made up. The forgotten
    # turn's own fact is not counted; an unrelated fact stays.
    assert _value(mem, "b_second") == ""
    assert _value(mem, "b_unrelated") == "Miso"
    counts = _counts(mem)
    assert (counts["facts_emptied"], counts["facts_turns"]) == (1, 1)
    # Counted once.
    assert _pass()["facts_emptied"] == 0
    assert _counts(mem)["facts_emptied"] == 1


@pytest.mark.parametrize("lang", LANGS)
def test_a_fact_the_person_forgot_by_its_id_is_not_counted(mem, lang):
    """The second turn's fact was stamped (spared by the first forget), then
    forgotten by its own id: the person's decision, not damage."""
    _shared_number(mem, lang, stamp_kept=True)
    assert _value(mem, "b_second") == TWO[lang][1][2]
    assert forget.forget_fact("b_second", tenant_id="default")["ok"]
    assert _pass()["facts_emptied"] == 0


def _queued(mem) -> list[str]:
    return [json.loads(r[0]).get("episode_id") for r in mem.ops.execute(
        "SELECT payload_json FROM memory_task_queue WHERE task_type = 'micro_consolidation'").fetchall()]


@pytest.mark.parametrize("lang", LANGS)
def test_relearning_is_off_unless_the_owner_turns_it_on(mem, monkeypatch, lang):
    from kazma_core.memory import config as memory_config
    from kazma_core.memory.old_turn_damage import RELEARN_KEY

    assert memory_config.DEFAULT_MEMORY_CFG["v2"]["relearn_emptied_facts"] is False
    assert RELEARN_KEY == "memory.v2.relearn_emptied_facts"
    turns = _shared_number(mem, lang)
    mem.db.execute("UPDATE episodes SET metadata_json = json_set(metadata_json, '$.deep_pass', "
                   "json_object('version', 1, 'at', 1.0)) WHERE id = ?", (turns["second"],))
    mem.db.commit()
    real = memory_config.read_memory_cfg
    monkeypatch.setattr(memory_config, "read_memory_cfg",
                        lambda: {**real(), "v2": {**(real().get("v2") or {}), "relearn_emptied_facts": True}})
    report = _pass()
    assert report["relearn_queued"] == 1
    assert _queued(mem) == [turns["second"]]
    # The deep pass reads it again (its "done" mark is taken off).
    assert "deep_pass" not in _meta(mem, turns["second"])
    assert _meta(mem, turns["second"])["facts_emptied_by_number"]["relearn"] == "queued"


@pytest.mark.parametrize("lang", LANGS)
def test_relearning_waits_where_a_forget_by_text_came_after_the_turn(mem, monkeypatch, lang):
    """A forget by text after the turn: before 3 December it left no keep-out
    to hold a fact back, so the turn is not read again."""
    from kazma_core.memory import config as memory_config

    turns = _shared_number(mem, lang)
    _journaled(mem, "mentions", _when(10), detail=json.dumps({"facts": [], "episodes": []}))
    real = memory_config.read_memory_cfg
    monkeypatch.setattr(memory_config, "read_memory_cfg",
                        lambda: {**real(), "v2": {**(real().get("v2") or {}), "relearn_emptied_facts": True}})
    assert _pass()["relearn_queued"] == 0
    assert _queued(mem) == []
    assert _meta(mem, turns["second"])["facts_emptied_by_number"]["relearn"] == "not_now"


def test_the_setting_is_a_switch():
    from kazma_core.memory.config import RELEARN_EMPTIED_FACTS_KEY
    from kazma_core.settings_validation import SettingRejected, validate_setting

    assert validate_setting(RELEARN_EMPTIED_FACTS_KEY, True)[0] is True
    with pytest.raises(SettingRejected):
        validate_setting(RELEARN_EMPTIED_FACTS_KEY, "sometimes")


# ── the pass as a whole ───────────────────────────────────────────────────


@pytest.mark.parametrize("lang", LANGS)
def test_a_restored_older_memory_is_swept_again(mem, monkeypatch, lang):
    """The memory restored from before the pass holds no tombstone and no
    mark: the journal's entry forgets the copy again, and so does the pass."""
    from kazma_core.memory import dual_write

    turn = _written_back(mem, monkeypatch, lang)
    backup = mem.dir / "before.db"
    with sqlite3.connect(str(backup)) as copy_to:
        mem.db.backup(copy_to)
    _pass()
    for replay in (True, False):
        dual_write._reset_mirror()
        mem.db.close()
        for suffix in ("-wal", "-shm"):
            (mem.dir / f"memory_state.db{suffix}").unlink(missing_ok=True)
        shutil.copyfile(backup, mem.dir / "memory_state.db")
        mem.db = sqlite3.connect(str(mem.dir / "memory_state.db"))
        mem.db.row_factory = sqlite3.Row
        assert _alive(mem, SECRET[lang][2]) == {turn["back"]}
        if replay:
            forget.converge()
        else:
            assert _pass()["written_back"] == 1
        assert _alive(mem, SECRET[lang][2]) == set()


def test_a_chat_store_that_cannot_be_read_is_never_a_verdict(mem, monkeypatch):
    from kazma_core.memory import chat_history

    turn = _written_back(mem, monkeypatch, "en")

    def unreadable(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(chat_history, "conversations_for", unreadable)
    report = _pass()
    assert report["waiting"] == 1 and report["written_back"] == 0
    assert "old_damage" not in _meta(mem, turn["back"])
    assert _counts(mem)["waiting"] == 1


def test_a_turn_with_a_file_is_left_to_the_old_file_copies(mem, monkeypatch):
    from kazma_core.memory.old_turn_damage import CANDIDATE_SQL

    eid = _reconciled(monkeypatch, "th9", 1, "Summarise this.\n\n[Attached file: cv.txt]", "ok", _when(40))
    assert mem.db.execute(f"SELECT COUNT(*) FROM episodes WHERE {CANDIDATE_SQL} AND id = ?",
                          (eid,)).fetchone()[0] == 0


def test_the_log_line_says_what_changed(mem, monkeypatch, caplog):
    _written_back(mem, monkeypatch, "en")
    logger = "kazma_core.memory.old_turn_damage"
    with caplog.at_level(logging.INFO, logger=logger):
        _pass()
    [line] = [r for r in caplog.records if r.name == logger and "old turn damage:" in r.getMessage()]
    assert line.levelno == logging.WARNING
    assert "1 forgotten turn(s) written back forgotten now" in line.getMessage()
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=logger):
        _pass()
    [line] = [r for r in caplog.records if r.name == logger and "old turn damage:" in r.getMessage()]
    assert line.levelno == logging.INFO


def test_the_sweep_runs_after_the_old_file_copies_and_rests_when_idle(mem, monkeypatch):
    from kazma_core.memory import old_turn_damage, worker_bootstrap

    labels = [label for label, _sweep in worker_bootstrap._MAINTENANCE_SWEEPS]
    assert labels.index("memory old turn damage") == labels.index("memory old file copies") + 1
    _written_back(mem, monkeypatch, "en")
    runs: list[dict] = []
    real = old_turn_damage.run_old_damage_pass
    monkeypatch.setattr(old_turn_damage, "run_old_damage_pass", lambda: runs.append(real()) or runs[-1])
    for _ in range(3):
        worker_bootstrap._repair_old_turn_damage()
    # The first pass forgot the copy, the second found nothing to do, the
    # third rested: no memory row changed since.
    assert len(runs) == 2 and runs[0]["written_back"] == 1 and runs[1]["written_back"] == 0


def test_memory_health_carries_the_totals(mem, monkeypatch):
    """What the main session reads on an install: the same totals, in memory
    health's findability, beside the old file copies'."""
    from kazma_core.memory.v2_health import _findability

    _written_back(mem, monkeypatch, "en")
    _pass()
    found = _findability(mem.db)
    assert found is not None
    assert found["old_turn_damage"] == _counts(mem)
    assert found["old_turn_damage"]["written_back"] == 1


@pytest.mark.parametrize("lang", LANGS)
def test_private_turn_without_statement_time_is_rechecked_and_reported(mem, lang):
    from kazma_core.memory import turn_reconcile
    from kazma_ui.session_manager import ChatSession, SessionManager

    key = "gw-telegram-777"
    question, answer, word = SECRET[lang]
    store = SessionManager(db_path=str(mem.dir / "chat_sessions.db"))
    try:
        store.put(ChatSession(session_id=key, tenant_id="default", thread_id=key, title="t", messages=[
            {"role": "user", "content": question}, {"role": "assistant", "content": answer}]))
    finally:
        store.close()
    _journaled(mem, "keep_out", _when(50), session_key=key)
    _journaled(mem, "remember", _when(30), session_key=key)
    assert turn_reconcile._reconcile(mem.db, ("", ""), time.monotonic() + 60, time.time() + 3600)["turns_written"] == 1
    [eid] = _alive(mem, word)
    mem.db.execute("UPDATE episodes SET metadata_json = json_set(metadata_json, '$.old_damage', json(?)) WHERE id = ?",
                   (json.dumps({"version": 1, "state": "kept"}), eid))
    mem.db.commit()
    assert _pass()["left"] == {"time_unknown": 1}
    assert _meta(mem, eid)["old_damage"]["state"] == "left"
    assert _counts(mem)["left:time_unknown"] == 1
    assert _pass()["left"] == {}
