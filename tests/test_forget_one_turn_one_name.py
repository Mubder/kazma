"""A forgotten turn is one turn, whatever list numbered it or surface built it
(section 15 I, 2026-12).

The forget ledger named a turn by (chat, turn number, hash of the question).
The live writer counts the graph's state and gives the model a file's text in
a fence; turn reconcile counts the stored chat, which keeps the file's name
alone and drops a chat app's message of a file with no words. So one turn
had two names, and each path below wrote a forgotten turn back:

- a web turn with an attached file: reconcile's key was the stored text, the
  live copy's the fenced one -- a second, unstamped copy, and a forget that
  did not name it;
- a chat-app chat whose state numbers a turn 2 and whose stored chat numbers
  it 1: reconcile asked the ledger for (1, Q) and wrote it.

Now every writer and the ledger name a turn by the user's own words
(``limits.turn_key``), the ledger refuses a forgotten question under any
number of the chat, and reconcile counts ledgered turns as held -- with a
count, so a question asked again after the first was forgotten is still
remembered. English and Arabic alike.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

import pytest
from kazma_core.memory import forget

from tests._memory_plant import open_mem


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


def _live(key: str, turn: int, question: str, answer: str, **kw) -> str:
    from kazma_core.memory.dual_write import mirror_episode

    eid = mirror_episode(session_id=key, turn_number=turn, user_text=question, assistant_text=answer,
                         created_at=time.time() - 40 * 86400, **kw)
    assert eid
    return eid


def _reconcile(mem) -> dict:
    from kazma_core.memory import turn_reconcile

    return turn_reconcile._reconcile(mem.db, ("", ""), time.monotonic() + 60, time.time())


def _held(mem, needle: str) -> list[tuple]:
    """Every memory not forgotten whose question or answer holds *needle*."""
    return mem.db.execute(
        "SELECT id, turn_number, metadata_json FROM episodes WHERE tier != ? "
        "AND (user_text LIKE ? OR assistant_text LIKE ?)",
        (forget.FORGOTTEN_TIER, f"%{needle}%", f"%{needle}%")).fetchall()


# ── a web turn with an attached file ──────────────────────────────────────

FILE_TEXT = {"en": "Name: Bob Marlowe\nLives in Lyon\nPhone 555-0199",
             "ar": "الاسم: بدر المرزوق\nيسكن في الجهراء\nهاتف 555-0199"}
ASK = {"en": "Summarise this file please.", "ar": "لخص هذا الملف لو سمحت."}
SUMMARY = {"en": "Bob Marlowe lives in Lyon; phone 555-0199.", "ar": "بدر المرزوق يسكن في الجهراء، هاتفه 555-0199."}


def _file_turn(mem, lang: str) -> tuple[str, str]:
    from kazma_core.agent.attached_text import AttachedText, display_text, model_text

    att = AttachedText(name="cv.txt", text=FILE_TEXT[lang])
    _store(mem, "s1", "th1", [
        {"role": "user", "content": display_text(ASK[lang], att), "ts": _iso(40)},
        {"role": "assistant", "content": SUMMARY[lang]},
    ])
    return _live("th1", 1, model_text(ASK[lang], att), SUMMARY[lang], metadata={"outside": ["file"]}), "555-0199"


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_forgotten_file_turn_is_not_written_back(mem, lang):
    eid, needle = _file_turn(mem, lang)
    assert forget.forget_episode(eid, tenant_id="default")["ok"]
    report = _reconcile(mem)
    assert report["turns_written"] == 0
    assert _held(mem, needle) == []
    forget.converge()
    assert _held(mem, needle) == []


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_file_turn_already_in_memory_is_not_written_twice(mem, lang):
    _file_turn(mem, lang)
    assert _reconcile(mem)["turns_written"] == 0
    assert len(_held(mem, "555-0199")) == 1


def test_a_stored_file_turn_reconcile_writes_is_stamped_as_a_file(mem):
    from kazma_core.agent.attached_text import AttachedText, display_text
    from kazma_core.memory.outside_source import STAMP_KEY

    att = AttachedText(name="cv.txt", text=FILE_TEXT["en"])
    _store(mem, "s1", "th1", [
        {"role": "user", "content": display_text(ASK["en"], att), "ts": _iso(40)},
        {"role": "assistant", "content": SUMMARY["en"]},
    ])
    assert _reconcile(mem)["turns_written"] == 1
    [(_eid, _turn, meta)] = _held(mem, "555-0199")
    assert json.loads(meta)[STAMP_KEY] == ["file"]


def test_every_surface_names_its_turn_by_the_same_key():
    """The gate: each surface whose model message differs from the message it
    stores gives both the same key (the web file, an upload's stubs, a chat
    app's document)."""
    from kazma_core.agent.attached_text import AttachedText, display_text, model_text
    from kazma_core.memory.limits import turn_key
    from kazma_core.safety.prompt_fence import format_untrusted_block

    for lang in ("en", "ar"):
        att = AttachedText(name="cv.txt", text=FILE_TEXT[lang])
        for words in (ASK[lang], "", "line one\nline two"):
            assert turn_key(display_text(words, att)) == turn_key(model_text(words, att))
        fenced = format_untrusted_block(FILE_TEXT[lang], source="document_attachment")
        # A web upload and a chat app's document: the stored message is the
        # words, the model's adds the stub line and the fenced text.
        assert turn_key(ASK[lang]) == turn_key(f"{ASK[lang]}\n[Attached: cv.pdf]\n{fenced}")
        assert turn_key(ASK[lang]) == turn_key(f"{ASK[lang]}\n\n[Full document at: /tmp/cv.pdf]\n{fenced}")


def test_the_key_of_a_message_with_words_and_one_without_differs():
    """Negative control: the key is the user's words, so two questions stay two."""
    from kazma_core.memory.limits import turn_key

    assert turn_key("Summarise this file") != turn_key("Translate this file")
    assert turn_key("[Attached file: a.txt]") != turn_key("[Attached file: b.txt]")


# ── a chat app's chat numbered two ways ───────────────────────────────────

DIAGNOSIS = {"en": "my diagnosis is celiac disease, keep it private",
             "ar": "تشخيصي مرض السيلياك، خله سر"}


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_forgotten_turn_the_stored_chat_numbers_otherwise_stays_forgotten(mem, lang):
    """The state counted a file-only message the stored chat dropped: the live
    turn is 2, the stored one 1."""
    q = DIAGNOSIS[lang]
    _store(mem, "gw-telegram-777", "gw-telegram-777", [
        {"role": "user", "content": q, "ts": _iso(40)}, {"role": "assistant", "content": "Noted."}])
    eid = _live("gw-telegram-777", 2, q, "Noted.")
    assert forget.forget_episode(eid, tenant_id="default")["ok"]
    assert _reconcile(mem)["turns_written"] == 0
    forget.converge()
    assert _held(mem, q[:12]) == []


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_question_asked_again_after_its_forget_is_remembered(mem, lang):
    """The count: asked twice, the first forgotten, the second missing from
    memory -- reconcile writes the second, once."""
    q = DIAGNOSIS[lang]
    _store(mem, "gw-telegram-778", "gw-telegram-778", [
        {"role": "user", "content": q, "ts": _iso(41)}, {"role": "assistant", "content": "Noted."},
        {"role": "user", "content": q, "ts": _iso(40)}, {"role": "assistant", "content": "Noted again."}])
    eid = _live("gw-telegram-778", 1, q, "Noted.")
    assert forget.forget_episode(eid, tenant_id="default")["ok"]
    assert _reconcile(mem)["turns_written"] == 1
    assert len(_held(mem, q[:12])) == 1
    assert _reconcile(mem)["turns_written"] == 0


def test_the_live_writer_refuses_a_forgotten_question_under_another_number(mem):
    q = DIAGNOSIS["en"]
    eid = _live("gw-telegram-779", 2, q, "Noted.")
    assert forget.forget_episode(eid, tenant_id="default")["ok"]
    from kazma_core.memory.dual_write import write_episode

    status, _ = write_episode(session_id="gw-telegram-779", turn_number=1, user_text=q, assistant_text="Noted.")
    assert status == "refused"
    # Another question of the chat is written.
    status, _ = write_episode(session_id="gw-telegram-779", turn_number=1, user_text="what is 2+2",
                              assistant_text="4")
    assert status == "written"


def test_a_ledger_row_from_before_names_its_turn(mem):
    """A row written with the old key (the stored text, whitespace and all)
    still refuses that turn."""
    q = "line one\n\nline two"
    old = forget._sha(q.strip())
    assert old != forget.question_sha(q)
    mem.db.execute("INSERT INTO memory_forgotten (tenant_id, session_key, turn_number, question_sha, "
                   "episode_id, forgotten_at) VALUES ('default', 'c9', 3, ?, '', ?)", (old, time.time()))
    mem.db.commit()
    assert forget.refuses_write(mem.db, tenant_id="default", session_id="c9", turn_number=5, user_text=q,
                                keys=["c9"])


# ── two turns of one chat with the same number ────────────────────────────

TWO = {"en": (("I live in Porto now", "lives_in", "Porto"), ("my favourite colour is teal", "favorite_color", "teal")),
       "ar": (("أسكن في بورتو الحين", "lives_in", "بورتو"), ("لوني المفضل أزرق مخضر", "favorite_color", "أزرق مخضر"))}


def _turn_with_fact(mem, question: str, predicate: str, value: str, *, pass_question: bool) -> str:
    from kazma_core.memory.belief_mutation import mutate_belief

    eid = _live("c-trim", 9, question, "Noted.")
    out = mutate_belief(mem.db, "user", predicate, value, extraction_method="user_explicit", tenant_id="default",
                        source_session="c-trim", source_turn=9,
                        **({"source_question": question} if pass_question else {}))
    assert out.get("belief_id"), out
    return eid


def _current(mem, predicate: str) -> list[str]:
    return [r[0] for r in mem.db.execute(
        "SELECT object FROM beliefs WHERE predicate = ? AND invalidated_at IS NULL AND valid_until IS NULL "
        "AND object != ''", (predicate,))]


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("pass_question", [True, False])
def test_forgetting_one_turn_keeps_the_facts_of_another_turn_with_its_number(mem, lang, pass_question):
    """A trimmed state counts again from a lower number: two turns of one
    chat are both turn 9. Forgetting one takes its facts, never the other's
    -- the writer named its question, or the newest memory of the number did."""
    (q1, p1, v1), (q2, p2, v2) = TWO[lang]
    first = _turn_with_fact(mem, q1, p1, v1, pass_question=pass_question)
    _turn_with_fact(mem, q2, p2, v2, pass_question=pass_question)
    out = forget.forget_episode(first, tenant_id="default")
    assert out["ok"] and out["facts_forgotten"] == 1
    assert _current(mem, p1) == [] and _current(mem, p2) == [v2]
    forget.converge()
    assert _current(mem, p1) == [] and _current(mem, p2) == [v2]


def test_a_fact_from_before_the_stamp_is_still_taken_by_its_number(mem):
    """Negative control of the stamp: a fact with no question hash (written
    before) goes with its turn number, as it always did."""
    (q1, p1, v1), _ = TWO["en"]
    eid = _live("c-old", 4, q1, "Noted.")
    mem.db.execute(
        "INSERT INTO beliefs (id, tenant_id, subject, predicate, predicate_type, object, confidence, "
        "structural_importance, source_trust_weight, valid_from, ingested_at, source_session, source_turn, "
        "extraction_method, metadata_json) VALUES ('b_old', 'default', 'user', ?, 'functional', ?, 1, 1, 1, ?, ?, "
        "'c-old', 4, 'user_explicit', '{}')", (p1, v1, time.time(), time.time()))
    mem.db.commit()
    assert forget.forget_episode(eid, tenant_id="default")["facts_forgotten"] == 1
    assert _current(mem, p1) == []


# ── "Don't remember this chat", then remember again ───────────────────────

KEPT = {"en": ("my salary is 9100 a month", "before the keep-out I said hello", "after it, my cat is Miso"),
        "ar": ("راتبي 9100 بالشهر", "قبل الإيقاف قلت مرحبا", "بعده، قطتي اسمها ميسو")}


def _days_ago(days: float) -> float:
    return time.time() - days * 86400


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_what_was_said_while_a_chat_was_kept_out_stays_out_after_remember(mem, lang):
    secret, before, after = KEPT[lang]
    forget.set_chat_remembered("s5", False, tenant_id="default", at=_days_ago(50))
    _store(mem, "s5", "th5", [
        {"role": "user", "content": before, "ts": _iso(60)}, {"role": "assistant", "content": "ok"},
        {"role": "user", "content": secret, "ts": _iso(45)}, {"role": "assistant", "content": "ok"},
    ])
    forget.set_chat_remembered("s5", True, tenant_id="default", at=_days_ago(30))
    _store(mem, "s5", "th5", [
        {"role": "user", "content": before, "ts": _iso(60)}, {"role": "assistant", "content": "ok"},
        {"role": "user", "content": secret, "ts": _iso(45)}, {"role": "assistant", "content": "ok"},
        {"role": "user", "content": after, "ts": _iso(20)}, {"role": "assistant", "content": "ok"},
    ])
    _reconcile(mem)
    forget.converge()
    assert _held(mem, "9100") == []
    # Control: the turn before the keep-out and the turn after remember are
    # memory's (reconcile writes what memory missed).
    assert len(_held(mem, before[:10])) == 1 and len(_held(mem, after[-4:])) == 1
    assert forget.chat_remembered("s5", tenant_id="default")


def test_a_chat_never_kept_out_gives_remember_nothing_to_hold(mem):
    _store(mem, "s6", "th6", [{"role": "user", "content": "plain turn", "ts": _iso(45)},
                               {"role": "assistant", "content": "ok"}])
    forget.set_chat_remembered("s6", True, tenant_id="default")
    assert mem.db.execute("SELECT COUNT(*) FROM memory_forgotten").fetchone()[0] == 0
    assert _reconcile(mem)["turns_written"] == 1


def test_forgetting_a_facts_source_turn_takes_that_turn_alone(mem):
    """``forget_belief_source`` ("forget where this came from"): the turn of
    that number that told the fact, never the other turn numbered the same."""
    (q1, p1, v1), (q2, p2, v2) = TWO["en"]
    first = _turn_with_fact(mem, q1, p1, v1, pass_question=True)
    second = _turn_with_fact(mem, q2, p2, v2, pass_question=True)
    [porto] = [r[0] for r in mem.db.execute("SELECT id FROM beliefs WHERE predicate = ?", (p1,))]
    out = forget.forget_belief_source(porto, tenant_id="default")
    assert out["source_turn"] == [first]
    tiers = dict(mem.db.execute("SELECT id, tier FROM episodes WHERE id IN (?, ?)", (first, second)).fetchall())
    assert tiers[first] == forget.FORGOTTEN_TIER and tiers[second] != forget.FORGOTTEN_TIER
    assert _current(mem, p2) == [v2]
