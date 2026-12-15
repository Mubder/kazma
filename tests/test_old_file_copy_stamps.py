"""Old reconcile copies of a turn with a file: stamped as one, and their facts
from the file are not the user's statements (section 15 I2 and H2, 2026-12).

Until 9 December turn reconcile wrote a stored message that carried a file
("[Attached file: cv.txt]", an upload's or a chat app's attachment line)
with no ``file`` stamp, so the facts its passes read in the turn were filed
as the user's own statements. The old copies pass stamps each such copy
where the stored turn proves the file (the same message, at the copy's
number and time) and relabels its facts as read from outside text, through
the one relabel rule (``outside_relabel``): what the user's own typed words
hold stays theirs. Each probe in English and Arabic.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

import pytest
from kazma_core.memory import forget

from tests._memory_plant import open_mem

LANGS = ["en", "ar"]
#: (the user's words, a value they typed, the file's name, a value only the file holds)
TURN = {
    "en": ("My name is Bob. Please summarise my sister's CV.", "Bob", "cv.txt", "Lyon"),
    "ar": ("لخص سيرة أختي الذاتية، أنا بدر", "بدر", "سيرة.txt", "الجهراء"),
}


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    yield from open_mem(tmp_path, monkeypatch)


def _at(days_ago: float) -> tuple[str, float]:
    from kazma_core.memory.chat_history import epoch_of

    iso = datetime.fromtimestamp(time.time() - days_ago * 86400, UTC).isoformat()
    return iso, float(epoch_of(iso))


def _store(mem, messages: list[dict]) -> None:
    from kazma_ui.session_manager import ChatSession, SessionManager

    store = SessionManager(db_path=str(mem.dir / "chat_sessions.db"))
    try:
        store.put(ChatSession(session_id="s61", tenant_id="default", thread_id="th61", title="t",
                              messages=messages))
    finally:
        store.close()


def _fact(mem, fid: str, predicate: str, value: str, at: float, method: str) -> None:
    mem.db.execute(
        "INSERT INTO beliefs (id, tenant_id, subject, predicate, predicate_type, object, confidence, "
        "structural_importance, source_trust_weight, valid_from, ingested_at, source_session, source_turn, "
        "extraction_method, metadata_json) VALUES (?, 'default', 'user', ?, 'functional', ?, 1, 1, 1, ?, ?, 'th61', "
        "1, ?, '{}')", (fid, predicate, value, at, at + 1, method))
    mem.db.commit()


def _old_copy(mem, lang: str, *, store: bool = True) -> dict:
    """Reconcile's copy as it wrote it before the stamp: the stored message,
    the stored number and time, no outside stamp; the facts its passes filed
    at the turn's time, as the user's."""
    from kazma_core.agent.attached_text import AttachedText, display_text
    from kazma_core.memory.dual_write import mirror_episode

    words, typed, name, from_file = TURN[lang]
    message = display_text(words, AttachedText(name=name, text=f"... {from_file} ..."))
    asked, at = _at(40)
    if store:
        _store(mem, [{"role": "user", "content": message, "ts": asked}, {"role": "assistant", "content": "Done."}])
    eid = mirror_episode(session_id="th61", turn_number=1, user_text=message, assistant_text="Done.",
                         source="turn_reconcile", created_at=at, metadata={})
    assert eid
    _fact(mem, "b_typed", "name", typed, at, "user_stated")
    _fact(mem, "b_file", "lives_in", from_file, at, "user_stated")
    _fact(mem, "b_other_turn", "pet", "Miso", at + 3600, "user_stated")
    return {"copy": eid}


def _pass() -> dict:
    from kazma_core.memory.file_turn_copies import run_file_copy_pass

    return run_file_copy_pass()


def _method(mem, fid: str) -> str:
    return str(mem.db.execute("SELECT extraction_method FROM beliefs WHERE id = ?", (fid,)).fetchone()[0])


def _meta(mem, eid: str) -> dict:
    return json.loads(mem.db.execute("SELECT metadata_json FROM episodes WHERE id = ?", (eid,)).fetchone()[0])


@pytest.mark.parametrize("lang", LANGS)
def test_without_the_pass_the_files_fact_is_the_users(mem, lang):
    """The gap, and the negative control: no stamp, so the file's value
    stands as the user's own statement."""
    turn = _old_copy(mem, lang)
    assert "outside" not in _meta(mem, turn["copy"])
    assert _method(mem, "b_file") == "user_stated"


@pytest.mark.parametrize("lang", LANGS)
def test_the_copy_is_stamped_and_its_files_fact_relabelled(mem, lang):
    from kazma_core.memory.outside_source import OUTSIDE_TEXT, episode_sources

    turn = _old_copy(mem, lang)
    report = _pass()
    assert (report["stamped"], report["facts_relabelled"], report["relabelled_ids"]) == (1, 1, ["b_file"])
    meta = _meta(mem, turn["copy"])
    assert episode_sources(meta) == ["file"] and meta["file_stamp"]["state"] == "stamped"
    assert _method(mem, "b_file") == OUTSIDE_TEXT
    # What the user typed stays theirs; another turn's fact is untouched.
    assert _method(mem, "b_typed") == "user_stated"
    assert _method(mem, "b_other_turn") == "user_stated"
    # One audit row says why.
    rows = mem.ops.execute("SELECT target_id, reason FROM memory_audit_log WHERE event_type = 'outside_relabel'").fetchall()
    assert [r[0] for r in rows] == ["b_file"] and "carried a file" in rows[0][1]
    from kazma_core.memory.file_turn_copies import file_copy_counts

    counts = file_copy_counts(mem.db)
    assert (counts["stamped"], counts["facts_relabelled"], counts["stamp_waiting"]) == (1, 1, 0)


@pytest.mark.parametrize("lang", LANGS)
def test_a_second_run_changes_nothing(mem, lang):
    _old_copy(mem, lang)
    _pass()
    facts = mem.db.execute("SELECT id, extraction_method FROM beliefs ORDER BY id").fetchall()
    report = _pass()
    assert (report["stamped"], report["facts_relabelled"], report["stamp_left"]) == (0, 0, 0)
    assert mem.db.execute("SELECT id, extraction_method FROM beliefs ORDER BY id").fetchall() == facts


@pytest.mark.parametrize("lang", LANGS)
def test_a_copy_whose_chat_is_gone_is_left_and_counted(mem, lang):
    """The stored turn is the proof: with no stored chat the copy is left,
    marked, and its facts stay as they are."""
    turn = _old_copy(mem, lang, store=False)
    report = _pass()
    assert (report["stamped"], report["stamp_left"], report["stamp_left_ids"]) == (0, 1, [turn["copy"]])
    assert "outside" not in _meta(mem, turn["copy"]) and _meta(mem, turn["copy"])["file_stamp"]["state"] == "left"
    assert _method(mem, "b_file") == "user_stated"
    assert _pass()["stamp_left"] == 0


def test_a_forgotten_copy_is_never_stamped(mem):
    turn = _old_copy(mem, "en")
    assert forget.forget_episode(turn["copy"], tenant_id="default")["ok"]
    assert _pass()["stamped"] == 0


def test_the_owners_relabel_and_the_pass_share_one_decision():
    """One copy of the decision: both read ``_from_outside``."""
    from pathlib import Path

    source = Path(__import__("kazma_core.memory.outside_relabel", fromlist=["x"]).__file__).read_text(encoding="utf-8")
    assert source.count("users_words_hold(") == 1
    assert source.count("_from_outside(") == 3  # the definition and its two readers


@pytest.mark.parametrize("lang", LANGS)
def test_exact_copy_without_stored_time(mem, lang):
    turn = _old_copy(mem, lang, store=False)
    text = mem.db.execute("SELECT user_text FROM episodes WHERE id=? AND tenant_id='default'",
                          (turn["copy"],)).fetchone()[0]
    _store(mem, [{"role": "user", "content": text}, {"role": "assistant", "content": "Done."}])
    assert _pass()["stamped"] == 1
    assert _method(mem, "b_file") == "outside_text"
    assert _method(mem, "b_other_turn") == "user_stated"
