"""Old steered turns: every copy memory holds of one is one turn to forget
(section 15 I2, 2026-12).

A turn steered mid-way, said before turns had ids, was written more than
once: the live copy (the question with the steer's words, or before 1
December the steer's note itself, numbered by the graph's state), turn
reconcile's copy of the question alone (no answer: the steer closed the turn
there), and in a chat app reconcile's copy of the steer read as a turn of its
own (its words and the final answer). None has an id, and their questions
differ, so forgetting one left the others. The old copies pass
(``memory/file_turn_copies.py``) ties each to the stored turn its steers
belong to, keys them so a forget of any takes all, forgets them when the
records already show the turn forgotten, and marks a lone copy with no answer
of a turn that was not steered. Each probe in English and Arabic.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest
from kazma_core.agent.steer import soft_steer_note
from kazma_core.memory import forget

from tests._memory_plant import open_mem

LANGS = ["en", "ar"]
#: (question, steer, final answer, a word only the steer holds, a word only the answer holds)
TURN = {
    "en": ("plan my trip to Oslo next month", "and book a hotel near the station, budget 900",
           "Plan ready: hotel Grand Central, 880 a night.", "budget", "Grand"),
    "ar": ("خطط رحلتي إلى أوسلو الشهر الجاي", "واحجز فندق قرب المحطة، ميزانيتي ٩٠٠",
           "الخطة جاهزة: فندق السنترال، ٨٨٠ لليلة.", "ميزانيتي", "السنترال"),
}


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    yield from open_mem(tmp_path, monkeypatch)


def _at(days_ago: float) -> tuple[str, float]:
    from kazma_core.memory.chat_history import epoch_of

    iso = datetime.fromtimestamp(time.time() - days_ago * 86400, UTC).isoformat()
    return iso, float(epoch_of(iso))


def _store(mem, messages: list[dict], *, session: str, thread: str) -> None:
    from kazma_ui.session_manager import ChatSession, SessionManager

    store = SessionManager(db_path=str(mem.dir / "chat_sessions.db"))
    try:
        store.put(ChatSession(session_id=session, tenant_id="default", thread_id=thread, title="t",
                              messages=messages))
    finally:
        store.close()


def _episode(key: str, turn: int, question: str, answer: str, at: float, *, reconcile: bool) -> str:
    from kazma_core.memory.dual_write import mirror_episode

    eid = mirror_episode(session_id=key, turn_number=turn, user_text=question, assistant_text=answer,
                         created_at=at, **({"source": "turn_reconcile", "metadata": {}} if reconcile else {}))
    assert eid
    return eid


def _chat_app(mem, lang: str) -> dict:
    """A chat app's steered turn from 1-10 December: the live copy holds the
    question with the steer's words (numbered 2: the state counted the
    steer), reconcile wrote the question alone (number 1, no answer) and the
    steer as a turn (number 2, at the steer's time)."""
    q, steer, answer, _sw, _aw = TURN[lang]
    (asked, t1), (steered, t2), (later, t3) = _at(40), _at(40 - 0.0005), _at(39)
    key = "gw-telegram-51"
    _store(mem, [{"role": "user", "content": q, "ts": asked}, {"role": "user", "content": soft_steer_note(steer),
                                                               "ts": steered},
                 {"role": "assistant", "content": answer}, {"role": "user", "content": "ok", "ts": later},
                 {"role": "assistant", "content": "👍"}], session=key, thread=key)
    return {"live": _episode(key, 2, f"{q}\n\n{steer}", answer, t1 + 90, reconcile=False),
            "question": _episode(key, 1, q, "", t1, reconcile=True),
            "steer": _episode(key, 2, steer, answer, t2, reconcile=True), "later": t3}


def _web(mem, lang: str) -> dict:
    """A web steered turn from before 1 December: the live copy's question
    was the steer's note (the turn's last user message); reconcile wrote the
    question alone, closed by the stored "/steer" row."""
    q, steer, answer, _sw, _aw = TURN[lang]
    (asked, t1), (steered, _t2) = _at(41), _at(41 - 0.0005)
    _store(mem, [{"role": "user", "content": q, "ts": asked},
                 {"role": "user", "content": "/steer " + steer, "steer": True, "ts": steered},
                 {"role": "assistant", "content": answer}], session="s52", thread="th52")
    return {"live": _episode("s52", 2, soft_steer_note(steer), answer, t1 + 90, reconcile=False),
            "question": _episode("th52", 1, q, "", t1, reconcile=True)}


def _pass() -> dict:
    from kazma_core.memory.file_turn_copies import run_file_copy_pass

    return run_file_copy_pass()


def _alive(mem, ids) -> set[str]:
    marks = ",".join("?" for _ in ids)
    return {r[0] for r in mem.db.execute(f"SELECT id FROM episodes WHERE id IN ({marks}) AND tier != ?",
                                         (*ids, forget.FORGOTTEN_TIER)).fetchall()}


def _held(mem, word: str) -> set[str]:
    return {r[0] for r in mem.db.execute(
        "SELECT id FROM episodes WHERE tier != ? AND (user_text LIKE ? OR assistant_text LIKE ?)",
        (forget.FORGOTTEN_TIER, f"%{word}%", f"%{word}%")).fetchall()}


def _key(mem, eid: str) -> tuple[str, list[str]]:
    row = mem.db.execute("SELECT metadata_json FROM episodes WHERE id = ?", (eid,)).fetchone()
    return forget.turn_copy_of(row[0])


@pytest.mark.parametrize("lang", LANGS)
def test_without_the_pass_a_forget_of_one_copy_leaves_the_others(mem, lang):
    """The gap, and the negative control: each copy is forgotten by its own
    number and question, and the steered turn's other copies stay."""
    turn = _chat_app(mem, lang)
    assert forget.forget_episode(turn["live"], tenant_id="default")["ok"]
    assert _alive(mem, [turn["question"], turn["steer"]]) == {turn["question"], turn["steer"]}
    assert _held(mem, TURN[lang][4]) == {turn["steer"]}


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("which", ["live", "question", "steer"])
def test_a_chat_apps_steered_copies_are_keyed_and_one_forget_takes_them_all(mem, lang, which):
    turn = _chat_app(mem, lang)
    copies = [turn["live"], turn["question"], turn["steer"]]
    report = _pass()
    assert (report["linked"], report["turns_linked"]) == (3, 1)
    keys = {_key(mem, eid)[0] for eid in copies}
    assert len(keys) == 1 and "" not in keys
    assert forget.forget_episode(turn[which], tenant_id="default")["ok"]
    assert _alive(mem, copies) == set()
    assert _held(mem, TURN[lang][3]) == set() and _held(mem, TURN[lang][4]) == set()


@pytest.mark.parametrize("lang", LANGS)
def test_a_web_steered_turn_from_before_december_is_keyed(mem, lang):
    turn = _web(mem, lang)
    assert _pass()["linked"] == 2
    assert forget.forget_episode(turn["question"], tenant_id="default")["ok"]
    assert _alive(mem, [turn["live"], turn["question"]]) == set()


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("which", ["live", "steer"])
def test_a_steered_turn_already_forgotten_loses_its_other_copies(mem, lang, which):
    """Forgotten through one copy before the pass: its tombstone ties to the
    turn (the live copy written inside it; reconcile's at the steer's number
    and time), so the pass forgets the rest, journaled."""
    turn = _chat_app(mem, lang)
    assert forget.forget_episode(turn[which], tenant_id="default")["ok"]
    report = _pass()
    assert report["purged"] == 2
    assert _alive(mem, [turn["live"], turn["question"], turn["steer"]]) == set()
    assert _held(mem, TURN[lang][4]) == set()


@pytest.mark.parametrize("lang", LANGS)
def test_a_copy_with_no_answer_of_an_unsteered_turn_is_decided_once(mem, lang):
    """Control: a reconcile copy with no answer whose turn had no steer and
    no file is one memory. Marked, nothing else changes, and a second pass
    reads nothing."""
    q, _steer, _answer, _sw, _aw = TURN[lang]
    asked, t1 = _at(42)
    _store(mem, [{"role": "user", "content": q, "ts": asked}], session="gw-telegram-53", thread="gw-telegram-53")
    eid = _episode("gw-telegram-53", 1, q, "", t1, reconcile=True)
    report = _pass()
    assert (report["unrelated"], report["linked"], report["purged"]) == (1, 0, 0)
    assert _alive(mem, [eid]) == {eid}
    from kazma_core.memory.file_turn_copies import file_copy_counts

    assert file_copy_counts(mem.db)["waiting"] == 0
    assert _pass()["unrelated"] == 0


@pytest.mark.parametrize("lang", LANGS)
def test_a_second_run_changes_nothing(mem, lang):
    _chat_app(mem, lang)
    _pass()
    rows = mem.db.execute("SELECT id, tier, metadata_json FROM episodes ORDER BY id").fetchall()
    report = _pass()
    assert (report["linked"], report["purged"], report["single"], report["unrelated"]) == (0, 0, 0, 0)
    assert mem.db.execute("SELECT id, tier, metadata_json FROM episodes ORDER BY id").fetchall() == rows
