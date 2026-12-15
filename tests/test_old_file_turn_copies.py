"""Old file-attached turns: every copy memory holds of one is one turn to
forget (section 15 I2, 2026-12).

A turn with a file, said before turns had ids, was written twice: the live
copy held the file's text in a fence and the graph's number; turn reconcile's
copy the stored message ("[Attached file: name]"), the stored chat's number
and the thread id. Neither has an id, so a forget of one copy took by its own
number and question, and the other stayed -- before the one turn key, under
another question hash too. The one-time pass ``memory/file_turn_copies.py``
ties each copy to its stored turn by its text, keys the copies of a turn so a
later forget takes them all, forgets the copies of a turn the ledger already
shows forgotten, and leaves, counted, what it cannot tie with certainty. Each
probe in English and Arabic, file names and contents alike.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import time
from datetime import UTC, datetime

import pytest
from kazma_core.memory import forget

from tests._memory_plant import open_mem

NEEDLE = "QXVELMORA"
#: The needle as FTS5 keeps it in a segment (prefix-compressed: its tail).
TAIL = b"velmora"
FILE = {
    "en": ("cv.txt", f"Name: Bob Marlowe\nBadge {NEEDLE}\nLives in Lyon"),
    "ar": ("سيرة ذاتية.txt", f"الاسم: بدر المرزوق\nالشارة {NEEDLE}\nيسكن في الجهراء"),
}
ASK = {"en": "Summarise this file please.", "ar": "لخص هذا الملف لو سمحت."}
ANSWER = {"en": f"Bob Marlowe, badge {NEEDLE}, lives in Lyon.",
          "ar": f"بدر المرزوق، الشارة {NEEDLE}، يسكن في الجهراء."}
PLACE = {"en": "Lyon", "ar": "الجهراء"}


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    yield from open_mem(tmp_path, monkeypatch)


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat()


def _store(mem, messages: list[dict], *, session: str = "s1", thread: str = "th1") -> None:
    from kazma_ui.session_manager import ChatSession, SessionManager

    store = SessionManager(db_path=str(mem.dir / "chat_sessions.db"))
    try:
        store.put(ChatSession(session_id=session, tenant_id="default", thread_id=thread, title="t",
                              messages=messages))
    finally:
        store.close()


def _att(lang: str):
    from kazma_core.agent.attached_text import AttachedText

    name, text = FILE[lang]
    return AttachedText(name=name, text=text)


def _old_file_turn(mem, lang: str, *, live_turn: int = 2, stored_turn: int = 1, live_key: str = "s1",
                   store: bool = True, before: list[dict] | None = None) -> dict:
    """A turn with a file as the writers left it before ids: the stored
    chat's row, the live copy (the fenced file, the graph's number), turn
    reconcile's copy (the stored message, its number, the thread id, no
    stamp), and a fact each copy's pass filed."""
    from kazma_core.agent.attached_text import display_text, model_text
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.chat_history import epoch_of
    from kazma_core.memory.dual_write import mirror_episode

    att = _att(lang)
    stamp = _iso(time.time() - 40 * 86400)
    when = epoch_of(stamp)
    if store:
        _store(mem, [*(before or []), {"role": "user", "content": display_text(ASK[lang], att), "ts": stamp},
                     {"role": "assistant", "content": ANSWER[lang]}])
    live = mirror_episode(session_id=live_key, turn_number=live_turn, user_text=model_text(ASK[lang], att),
                          assistant_text=ANSWER[lang], created_at=when + 20, metadata={"outside": ["file"]})
    copy = mirror_episode(session_id="th1", turn_number=stored_turn, user_text=display_text(ASK[lang], att),
                          assistant_text=ANSWER[lang], source="turn_reconcile", created_at=when, metadata={})
    assert live and copy and live != copy
    mutate_belief(mem.db, "user", "badge", f"{NEEDLE} {PLACE[lang]}", ops_conn=mem.ops, predicate_type="functional",
                  extraction_method="llm_inferred", source_session=live_key, source_turn=live_turn)
    mutate_belief(mem.db, "user", "lives_in", f"{PLACE[lang]} {NEEDLE}", ops_conn=mem.ops,
                  predicate_type="functional", extraction_method="llm_inferred", source_session="th1",
                  source_turn=stored_turn)
    mem.db.commit()
    return {"live": live, "copy": copy, "when": when}


def _alive(mem) -> set[str]:
    """Every memory not forgotten that holds the needle."""
    return {r[0] for r in mem.db.execute(
        "SELECT id FROM episodes WHERE tier != ? AND (user_text LIKE ? OR assistant_text LIKE ?)",
        (forget.FORGOTTEN_TIER, f"%{NEEDLE}%", f"%{NEEDLE}%")).fetchall()}


def _facts(mem) -> list[str]:
    return [r[0] for r in mem.db.execute("SELECT object FROM beliefs WHERE object LIKE ?", (f"%{NEEDLE}%",))]


def _holding(path) -> set[str]:
    """``table.column`` of every value in the database that holds the needle."""
    conn = sqlite3.connect(str(path))
    found: set[str] = set()
    try:
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
            cur = conn.execute(f'SELECT * FROM "{table}"')
            cols = [d[0] for d in cur.description]
            for row in cur.fetchall():
                for col, value in zip(cols, row, strict=True):
                    if isinstance(value, str) and NEEDLE.lower() in value.lower():
                        found.add(f"{table}.{col}")
                    elif isinstance(value, bytes) and TAIL in value.lower():
                        found.add(f"{table}.{col}")
    finally:
        conn.close()
    return found


def _everywhere(mem) -> set[str]:
    """Where memory holds the needle: both memory databases and the journal."""
    found: set[str] = set()
    for prefix, name in (("", "memory_state.db"), ("ops:", "memory_ops.db"),
                         ("journal:", "memory_forget_journal.db")):
        if (mem.dir / name).exists():
            found |= {prefix + x for x in _holding(mem.dir / name)}
    return found


def _meta(mem, eid: str) -> dict:
    row = mem.db.execute("SELECT metadata_json FROM episodes WHERE id = ?", (eid,)).fetchone()
    return json.loads(row[0] or "{}")


def _pass() -> dict:
    from kazma_core.memory.file_turn_copies import run_file_copy_pass

    return run_file_copy_pass()


def _maintenance() -> None:
    """The memory sweeps that apply forgets, as the 15-minute runner runs
    them (by their labels): the forget convergence pass, and the old file
    copies pass where the build has one."""
    from kazma_core.memory import worker_bootstrap

    for label, sweep in worker_bootstrap._MAINTENANCE_SWEEPS:
        if label in ("forget convergence", "memory old file copies"):
            sweep()


def _mark_of(mem, eid: str) -> dict:
    return _meta(mem, eid).get("file_copy") or {}


def _journal_entries(mem) -> int:
    path = mem.dir / "memory_forget_journal.db"
    if not path.exists():
        return 0
    conn = sqlite3.connect(str(path))
    try:
        return int(conn.execute("SELECT COUNT(*) FROM forget_journal").fetchone()[0])
    finally:
        conn.close()


def _legacy_forget(monkeypatch, eid: str) -> None:
    """Forget *eid* as forget did before the one turn key (2026-12): the
    ledger and the copies it took named the stored text's first 4,000
    characters, fence and all."""
    from kazma_core.memory.limits import legacy_turn_key

    with monkeypatch.context() as m:
        m.setattr(forget, "question_sha", lambda text: forget._sha(legacy_turn_key(text)))
        assert forget.forget_episode(eid, tenant_id="default")["ok"]


# ── the gap, as it stands without the pass ────────────────────────────────


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_without_the_pass_a_forget_of_one_copy_leaves_the_other(mem, lang):
    """What the pass is for: the two copies have two numbers, and a forget
    of the live copy takes its own number alone."""
    turn = _old_file_turn(mem, lang)
    assert forget.forget_episode(turn["live"], tenant_id="default")["ok"]
    forget.converge()
    assert _alive(mem) == {turn["copy"]}


# ── re-keyed: a later forget of either copy takes both ────────────────────


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("which", ["live", "copy"])
def test_an_old_copy_is_rekeyed_and_a_later_forget_takes_every_copy(mem, lang, which):
    turn = _old_file_turn(mem, lang)
    _maintenance()
    assert _alive(mem) == {turn["live"], turn["copy"]}  # nothing forgotten by the pass

    out = forget.forget_episode(turn[which], tenant_id="default")
    assert out["ok"]
    assert _alive(mem) == set()
    assert _facts(mem) == []  # each copy's facts, by its own number
    assert not {turn["live"], turn["copy"]} & mem.vectors.held
    assert out["linked_copies"] == 1
    # Each copy journaled: a restored older memory replays them both.
    assert _journal_entries(mem) == 2
    # The key, stamped on both, outlives the tombstones: the convergence
    # pass finds the turn's copies by it.
    live, copy = _meta(mem, turn["live"]), _meta(mem, turn["copy"])
    assert live[forget.TURN_COPY] and live[forget.TURN_COPY] == copy[forget.TURN_COPY]
    forget.converge()
    assert _alive(mem) == set()
    assert _everywhere(mem) == set()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_pass_keys_both_copies_and_forgets_nothing(mem, lang):
    turn = _old_file_turn(mem, lang)
    report = _pass()
    assert (report["linked"], report["turns_linked"], report["purged"], report["left"]) == (2, 1, 0, {}), report
    assert _alive(mem) == {turn["live"], turn["copy"]}
    assert _mark_of(mem, turn["live"])["state"] == _mark_of(mem, turn["copy"])["state"] == "linked"
    assert len(_facts(mem)) == 2


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_forget_cut_short_is_finished_by_the_convergence_pass(mem, lang):
    """A copy forgotten while its other copy was not -- a step that failed,
    or a restored ledger naming one copy -- is finished by the ledger pass."""
    turn = _old_file_turn(mem, lang)
    _maintenance()
    # One copy tombstoned by a forget that did not reach the other.
    assert forget.forget_episode(turn["live"], tenant_id="default", journal=False, by="ledger")["ok"]
    mem.db.execute("UPDATE episodes SET tier = 'episodic', user_text = ?, assistant_text = ? WHERE id = ?",
                   (f"{ASK[lang]} {NEEDLE}", ANSWER[lang], turn["copy"]))
    mem.db.commit()
    assert _alive(mem) == {turn["copy"]}
    forget.converge()
    assert _alive(mem) == set()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_chat_deleted_after_the_pass_still_forgets_both_copies(mem, lang):
    """Deleting a chat keeps what Kazma learned from it, and the chat store
    then names neither of its ids: the key keeps them."""
    from kazma_ui.session_manager import SessionManager

    turn = _old_file_turn(mem, lang)
    _maintenance()
    store = SessionManager(db_path=str(mem.dir / "chat_sessions.db"))
    try:
        store.delete("s1")
    finally:
        store.close()
    assert forget.chat_keys("s1") == ["s1"]
    assert forget.forget_episode(turn["live"], tenant_id="default")["ok"]
    assert _alive(mem) == set()


def test_the_key_is_followed_within_its_own_chat_alone(mem):
    """A row of another chat that holds the same key is no copy of the turn:
    neither a forget nor the ledger pass takes it."""
    from kazma_core.memory.dual_write import mirror_episode

    turn = _old_file_turn(mem, "en")
    _maintenance()
    key = _meta(mem, turn["live"])[forget.TURN_COPY]
    elsewhere = mirror_episode(session_id="another-chat", turn_number=1, user_text=f"{NEEDLE} elsewhere",
                               assistant_text="ok", metadata={forget.TURN_COPY: key})
    assert forget.forget_episode(turn["live"], tenant_id="default", journal=False, by="ledger")["ok"]
    assert _alive(mem) == {elsewhere}
    forget.converge()
    assert _alive(mem) == {elsewhere}


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_restored_older_memory_loses_both_copies_again(mem, lang):
    """The memory restored from before the pass holds no key: the journal
    names each copy, so the replay forgets both."""
    turn = _old_file_turn(mem, lang)
    backup = mem.dir / "before.db"
    with sqlite3.connect(str(backup)) as copy_to:
        mem.db.backup(copy_to)
    _maintenance()
    assert forget.forget_episode(turn["live"], tenant_id="default")["ok"]
    assert _alive(mem) == set()
    # The restore: the older memory back in place (no write-ahead log of the
    # newer one left beside it), the journal kept.
    from kazma_core.memory import dual_write

    dual_write._reset_mirror()
    mem.db.close()
    for suffix in ("-wal", "-shm"):
        (mem.dir / f"memory_state.db{suffix}").unlink(missing_ok=True)
    shutil.copyfile(backup, mem.dir / "memory_state.db")
    mem.db = sqlite3.connect(str(mem.dir / "memory_state.db"))
    mem.db.row_factory = sqlite3.Row
    assert _alive(mem) == {turn["live"], turn["copy"]}
    forget.converge()
    assert _alive(mem) == set()


# ── a turn already forgotten: every copy still held is forgotten ──────────


def _forget_reconcile_copy_before_the_one_key(mem, lang, monkeypatch):
    """The ledger names the stored message's whole text (pre one key), and
    the two copies share a number: the live copy's fenced text named another
    hash, and stayed."""
    turn = _old_file_turn(mem, lang, live_turn=1)
    _legacy_forget(monkeypatch, turn["copy"])
    return turn, turn["live"]


def _forget_reconcile_copy_under_another_number(mem, lang, monkeypatch):
    """The one key, but two numbers: the forget took number 1, the live
    copy is number 2."""
    turn = _old_file_turn(mem, lang)
    assert forget.forget_episode(turn["copy"], tenant_id="default")["ok"]
    return turn, turn["live"]


def _forget_live_copy_under_another_number(mem, lang, monkeypatch):
    """The live copy forgotten with the one key; reconcile's copy, number 1,
    stayed. Its tombstone is the one live memory written inside the turn."""
    turn = _old_file_turn(mem, lang)
    assert forget.forget_episode(turn["live"], tenant_id="default")["ok"]
    return turn, turn["copy"]


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("forgotten", [_forget_reconcile_copy_before_the_one_key,
                                       _forget_reconcile_copy_under_another_number,
                                       _forget_live_copy_under_another_number])
def test_an_already_forgotten_turns_copy_is_forgotten_everywhere(mem, lang, forgotten, monkeypatch):
    from kazma_core.memory import state_backend

    turn, left = forgotten(mem, lang, monkeypatch)
    forget.converge()
    assert _alive(mem) == {left}, "the gap: the ledger cannot name the copy"
    assert _everywhere(mem)
    mirrored: list[dict] = []
    monkeypatch.setattr(state_backend, "mirror_episode_to_state", lambda row: mirrored.append(dict(row)) or True)
    before = _journal_entries(mem)

    _maintenance()
    assert _alive(mem) == set()
    assert _facts(mem) == []
    assert left not in mem.vectors.held
    # Every store: the row's texts, the full-text index, the audit log, the
    # journal (hashes only) -- nothing of the turn.
    assert _everywhere(mem) == set()
    row = mem.db.execute("SELECT tier, user_text, embedding FROM episodes WHERE id = ?", (left,)).fetchone()
    assert (row["tier"], row["user_text"], row["embedding"]) == (forget.FORGOTTEN_TIER, "", None)
    # The Postgres mirror is told of the tombstone, and the journal keeps the
    # forget, so a restored older memory loses the copy again.
    assert any(r.get("id") == left and r.get("tier") == forget.FORGOTTEN_TIER for r in mirrored)
    assert _journal_entries(mem) == before + 1
    # Turn reconcile does not write it back.
    from kazma_core.memory import turn_reconcile

    assert turn_reconcile._reconcile(mem.db, ("", ""), time.monotonic() + 60, time.time())["turns_written"] == 0
    assert _alive(mem) == set()


# ── what cannot be tied with certainty is left and counted ────────────────


def _not_stored(mem, lang, monkeypatch):
    turn = _old_file_turn(mem, lang, store=False)
    return {turn["live"], turn["copy"]}, "chat_not_stored"


def _edited(mem, lang, monkeypatch):
    """The stored chat no longer holds the message (an edit, a rewind)."""
    turn = _old_file_turn(mem, lang, store=False)
    _store(mem, [{"role": "user", "content": "something else", "ts": _iso(time.time() - 41 * 86400)},
                 {"role": "assistant", "content": "ok"}])
    return {turn["live"], turn["copy"]}, "no_stored_turn"


def _asked_twice(mem, lang, monkeypatch):
    """The same message and file twice: the live copy could be either
    turn's (reconcile's copy is tied by its own number)."""
    from kazma_core.agent.attached_text import display_text

    first = [{"role": "user", "content": display_text(ASK[lang], _att(lang)),
              "ts": _iso(time.time() - 42 * 86400)}, {"role": "assistant", "content": "Earlier."}]
    turn = _old_file_turn(mem, lang, stored_turn=2, live_turn=3, before=first)
    return {turn["live"]}, "asked_more_than_once"


def _live_copy_forgotten_before_the_one_key(mem, lang, monkeypatch):
    """The live copy forgotten under its fenced text's hash: no stored
    message has that text, so the pass cannot check it was this turn."""
    turn = _old_file_turn(mem, lang, live_turn=1)
    _legacy_forget(monkeypatch, turn["live"])
    return {turn["copy"]}, "forget_unverified"


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("case", [_not_stored, _edited, _asked_twice, _live_copy_forgotten_before_the_one_key])
def test_an_unmatched_copy_is_left_and_counted(mem, lang, case, monkeypatch):
    left, reason = case(mem, lang, monkeypatch)
    texts = {r[0]: (r[1], r[2]) for r in mem.db.execute("SELECT id, user_text, tier FROM episodes")}
    ledger = mem.db.execute("SELECT COUNT(*) FROM memory_forgotten").fetchone()[0]
    journal = _journal_entries(mem)

    _maintenance()
    for eid in left:
        mark = _mark_of(mem, eid)
        assert (mark.get("state"), mark.get("reason")) == ("left", reason), (eid, mark)
        assert "copy_of_turn" not in _meta(mem, eid)
    # Nothing deleted, nothing forgotten: each row's text and tier as it was.
    assert {r[0]: (r[1], r[2]) for r in mem.db.execute("SELECT id, user_text, tier FROM episodes")} == texts
    assert mem.db.execute("SELECT COUNT(*) FROM memory_forgotten").fetchone()[0] == ledger
    assert _journal_entries(mem) == journal
    from kazma_core.memory.file_turn_copies import file_copy_counts

    assert file_copy_counts(mem.db)[f"left:{reason}"] == len(left)
    assert file_copy_counts(mem.db)["waiting"] == 0


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_pass_reports_what_it_left_by_reason(mem, lang, monkeypatch):
    left, reason = _live_copy_forgotten_before_the_one_key(mem, lang, monkeypatch)
    report = _pass()
    assert report["left"] == {reason: len(left)}, report
    assert (report["purged"], report["linked"], report["single"]) == (0, 0, 0)


# ── once ──────────────────────────────────────────────────────────────────


def _snapshot(mem) -> tuple:
    rows = mem.db.execute("SELECT id, tier, user_text, assistant_text, metadata_json, embedding FROM episodes "
                          "ORDER BY id").fetchall()
    facts = mem.db.execute("SELECT id, object, metadata_json FROM beliefs ORDER BY id").fetchall()
    ledger = mem.db.execute("SELECT * FROM memory_forgotten ORDER BY 1, 2, 3, 4").fetchall()
    return [tuple(r) for r in rows], [tuple(r) for r in facts], [tuple(r) for r in ledger], _journal_entries(mem)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_second_run_changes_nothing(mem, lang, monkeypatch):
    from kazma_core.agent.attached_text import display_text, model_text
    from kazma_core.memory.chat_history import epoch_of
    from kazma_core.memory.dual_write import mirror_episode

    _old_file_turn(mem, lang)  # chat s1/th1: linked
    # A chat whose turn was forgotten: purged.
    stamp = _iso(time.time() - 30 * 86400)
    _store(mem, [{"role": "user", "content": display_text(ASK[lang], _att(lang)), "ts": stamp},
                 {"role": "assistant", "content": ANSWER[lang]}], session="s2", thread="th2")
    gone = mirror_episode(session_id="th2", turn_number=1, user_text=display_text(ASK[lang], _att(lang)),
                          assistant_text=ANSWER[lang], source="turn_reconcile", created_at=epoch_of(stamp))
    kept = mirror_episode(session_id="s2", turn_number=3, user_text=model_text(ASK[lang], _att(lang)),
                          assistant_text=ANSWER[lang], created_at=epoch_of(stamp) + 9)
    assert forget.forget_episode(gone, tenant_id="default")["ok"]
    # A chat no longer stored: left.
    mirror_episode(session_id="gone-chat", turn_number=1, user_text=model_text(ASK[lang], _att(lang)),
                   assistant_text=ANSWER[lang])
    # Not the pass's: a turn with no file, and a turn with an id and a file.
    plain = mirror_episode(session_id="th1", turn_number=5, user_text=ASK[lang], assistant_text="ok")
    named = mirror_episode(session_id="th1", turn_number=6, user_text=model_text(ASK[lang], _att(lang)),
                           assistant_text="ok", metadata={forget.TURN_UID: "a" * 32})
    untouched = {eid: _meta(mem, eid) for eid in (plain, named)}

    _maintenance()
    assert kept not in _alive(mem)  # the forgotten turn's other copy
    assert sum(1 for (eid,) in mem.db.execute("SELECT id FROM episodes")
               if "copy_of_turn" in _meta(mem, eid)) == 2  # the turn not forgotten: keyed
    assert {eid: _meta(mem, eid) for eid in (plain, named)} == untouched
    before = _snapshot(mem)

    _maintenance()
    assert _snapshot(mem) == before
    second = _pass()
    assert (second["linked"], second["purged"], second["single"], second["changed"], second["left"]) == (
        0, 0, 0, 0, {}), second
    assert _snapshot(mem) == before


# ── no memory lock across a mirror call (section 15 D2) ───────────────────


def test_the_pass_tells_the_mirror_with_no_write_lock_held(mem, monkeypatch):
    from kazma_core.memory import state_backend

    _old_file_turn(mem, "en")
    free: list[bool] = []

    def probe(conn, ids):
        other = sqlite3.connect(str(mem.dir / "memory_state.db"), timeout=0)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.rollback()
            free.append(True)
        except sqlite3.OperationalError:
            free.append(False)
        finally:
            other.close()
        return len(list(ids))

    monkeypatch.setattr(state_backend, "remirror_episodes", probe)
    assert _pass()["linked"] == 2
    assert free == [True]


def test_the_lock_probe_sees_a_held_lock(mem):
    """Negative control: the probe fails while a write transaction is open."""
    _old_file_turn(mem, "en")
    holder = sqlite3.connect(str(mem.dir / "memory_state.db"), isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        other = sqlite3.connect(str(mem.dir / "memory_state.db"), timeout=0)
        with pytest.raises(sqlite3.OperationalError):
            other.execute("BEGIN IMMEDIATE")
        other.close()
    finally:
        holder.rollback()
        holder.close()


# ── the shapes it ties, and the one it never does ─────────────────────────


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_each_surfaces_live_copy_is_tied_to_its_stored_message(lang):
    """The web's text file, a web upload's lines, a chat app's document --
    each live copy is the stored message with the file; a message that only
    starts the same is not."""
    from kazma_core.agent.attached_text import display_text, model_text
    from kazma_core.memory.file_turn_copies import _file_form
    from kazma_core.safety.prompt_fence import format_untrusted_block, without_fences

    att = _att(lang)
    fenced = format_untrusted_block(att.text, source="document_attachment")
    web = display_text(ASK[lang], att)
    assert _file_form(model_text(ASK[lang], att).strip(), web)
    upload = f"{ASK[lang]}\n[Attached: {att.name} (text/plain) — parsed contents:\n{fenced}]\n" \
             f"[Full document at: /data/uploads/{att.name} — use read_document for complete content]"
    assert _file_form(upload, ASK[lang])
    assert _file_form(upload, without_fences(upload).strip())  # a chat app stores it unfenced
    # Never: the web's own stub is the stored message's, and other words.
    assert not _file_form(web, ASK[lang])
    assert not _file_form(f"{ASK[lang]} and more\n{fenced}", ASK[lang])
    assert not _file_form(web, web)


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("linked", [True, False])
def test_private_turn_copy_never_takes_another_turns_unstamped_fact(mem, lang, linked):
    from tests.test_old_turn_damage import OTHER, _live, _old_fact, _value, _when

    question, answer, _ = OTHER[lang]
    at = _when(41)
    turn = _old_file_turn(mem, lang, live_turn=3, stored_turn=2, before=[
        {"role": "user", "content": question, "ts": _iso(at)}, {"role": "assistant", "content": answer}])
    _live("s1", 2, question, answer, at + 5)
    _old_fact(mem, "b_prior", "s1", 2, "passport_number", "P-778812", at + 5)
    backup = sqlite3.connect(":memory:")
    try:
        mem.db.backup(backup)
        if linked:
            assert _pass()["linked"] == 2
        _forget_shared_copy(mem, turn, linked)
        backup.backup(mem.db)
    finally:
        backup.close()
    # The restored copy predates the link. The replay must protect the
    # unrelated statement as well as the live forget did.
    forget.converge()
    assert _value(mem, "b_prior") == "P-778812"


def _forget_shared_copy(mem, turn, linked):
    from tests.test_old_turn_damage import _value

    assert forget.forget_episode(turn["live"], tenant_id="default")["ok"]
    result = _pass()
    forget.converge()
    assert _value(mem, "b_prior") == "P-778812"
    if linked:
        assert turn["copy"] not in _alive(mem)
    else:
        assert result["left"]["number_shared"] == 1
