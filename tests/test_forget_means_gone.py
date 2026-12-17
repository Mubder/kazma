"""Forget means gone (the memory framework audit's part D: F5 and F11, 2026-11-21).

What the audit measured, and what each test here holds:

- **A forgotten fact kept its subject and predicate.** "Sara was diagnosed
  with celiac disease", forgotten, read ``sara`` / ``diagnosed_with`` and an
  empty value, and the search index still answered "diagnosed". The planted
  word goes in a fact's subject, its predicate and its value, every kind of
  forget runs, and every column of every table of both memory databases and
  the forget journal is read for it. Negative control: today's scrub (the
  value alone) leaves it in the subject, the predicate and the index.
- **"Forget everything that mentions X" left X.** It compared current facts'
  values with SQLite's ``LIKE`` (ASCII case only), left an ended fact's value,
  read no summary, entity, archived fact or legacy table, and was not
  journaled: a restore brought back what it removed. Here the word is found
  in any case and an Arabic word in two spellings; a restore of a copy taken
  before is forgotten again. Negative controls: a fold that only lowers the
  case misses the Arabic spellings; an entry without ids replays nothing.
- **The journal covered only some forgets.** Keeping a turn out wrote the
  ledger and no entry, so a restored copy learned the turn again; a chat
  forgotten and then deleted came back under its other key, because the
  replay asked the chat store for its keys; one failing entry held every
  forget behind it and memory health said nothing. Negative controls: each
  old behaviour, inline.
- **A forget by text matched inside other words** (the stage 2 fifth review,
  2026-12-02). A substring: "forget سارة" forgot every "خسارة" (a loss),
  "علوم" every "معلومات", "Sara" every "Sarajevo", after a card that named
  only the word -- and three-letter Arabic names ("عمر", "ريم", "نور") were
  refused while "Omar" and "Reem" were taken. Then (the recall fixes' xhigh
  review) every prefixed form was forgotten by default: "سام" took "بسام",
  "علي" "لعلي أشوفك", "حسن" "لحسن الحظ", "Will" "I will go". Now the exact
  form alone by default; every other form on the card, each with its kind,
  count and references to its examples (rendered live, never stored); what
  ran is what the card showed (a fingerprint, asked again when it changed);
  and the search fold raises while a forget reads. Negative controls: the
  substring rule, a stale approval, a first-match read, the search fold.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path

import pytest

from kazma_core.memory import forget, forget_journal, memory_stores
from tests._memory_plant import ANSWER, QUESTION, WORD, _everywhere, _plant, open_mem

REPO = Path(__file__).resolve().parents[1]

NAME_SUBJECT = f"{WORD.lower()}_project"
NAME_PREDICATE = f"{WORD.lower()}_status"


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    yield from open_mem(tmp_path, monkeypatch)


def _plant_names(mem) -> str:
    """A fact of the planted turn with the word in its subject and its
    predicate (the audit's "sara" / "diagnosed_with")."""
    from kazma_core.memory.belief_mutation import mutate_belief

    out = mutate_belief(mem.db, NAME_SUBJECT, NAME_PREDICATE, "active", ops_conn=mem.ops,
                        predicate_type="state", extraction_method="user_stated",
                        source_session="th1", source_turn=1)
    mem.db.commit()
    assert out.get("belief_id"), out
    return str(out["belief_id"])


def _plant_all(mem) -> dict:
    planted = _plant(mem)
    planted["named"] = _plant_names(mem)
    before = _everywhere(mem)
    for where in ("beliefs.subject", "beliefs.predicate", "beliefs.object", "beliefs_fts_data.block"):
        assert where in before, (where, sorted(before))
    return planted


_FORGETS = {
    "turn": lambda mem, p: forget.forget_episode(p["eid"], tenant_id="default"),
    "chat by its thread": lambda mem, p: forget.forget_chat("th1", tenant_id="default"),
    "chat by its session": lambda mem, p: forget.forget_chat("s1", tenant_id="default"),
    "everything that mentions it": lambda mem, p: forget.forget_mentions(WORD, tenant_id="default"),
    "everything that mentions it, in capitals": lambda mem, p: forget.forget_mentions(
        WORD.upper(), tenant_id="default"),
    "the source of one of its facts": lambda mem, p: forget.forget_belief_source(
        p["named"], tenant_id="default"),
    "a rewind of the turn": lambda mem, p: forget._forget_rewound_turns(
        "th1", [{"role": "user", "content": QUESTION}, {"role": "assistant", "content": ANSWER}],
        from_turn=1, tenant_id="default"),
}


@pytest.mark.parametrize("kind", sorted(_FORGETS))
def test_every_kind_of_forget_leaves_the_word_nowhere(mem, kind):
    planted = _plant_all(mem)
    out = _FORGETS[kind](mem, planted)
    assert out.get("ok") is not False, out
    assert _everywhere(mem) == set()
    row = mem.db.execute("SELECT subject, predicate, object FROM beliefs WHERE id = ?",
                         (planted["named"],)).fetchone()
    assert tuple(row) == ("", "", "")


def test_negative_control_the_old_scrub_leaves_the_subject_and_predicate(mem, monkeypatch):
    planted = _plant_all(mem)
    monkeypatch.setattr(forget, "_EMPTIED_FACT_COLUMNS", ("object",))
    forget.forget_episode(planted["eid"], tenant_id="default")
    left = _everywhere(mem)
    for where in ("beliefs.subject", "beliefs.predicate"):
        assert where in left, sorted(left)
    assert any(w.startswith("beliefs_fts") for w in left), sorted(left)


# ── "Forget everything that mentions X" ──────────────────────────────────


def _summary(mem, text: str) -> str:
    now = time.time()
    sid = "sum-" + str(abs(hash(text)))[:8]
    mem.db.execute(
        "INSERT INTO memory_summaries (id, tenant_id, period_key, period_start, period_end, title, "
        "summary_text, status, created_at, updated_at) VALUES (?, 'default', '2026-W46', ?, ?, ?, ?, "
        "'active', ?, ?)", (sid, now - 7 * 86400, now, f"Notes on {text}", f"The week talked about {text}.", now, now))
    mem.db.commit()
    return sid


def test_it_reaches_ended_facts_summaries_and_entities(mem):
    from kazma_core.memory.belief_mutation import mutate_belief

    first = mutate_belief(mem.db, "user", "codeword", f"{WORD}-1", predicate_type="functional",
                          extraction_method="user_stated", source_session="c9", source_turn=4)
    mutate_belief(mem.db, "user", "codeword", "plain", predicate_type="functional",
                  extraction_method="user_stated", source_session="c9", source_turn=5)
    mem.db.commit()
    ended = mem.db.execute("SELECT valid_until FROM beliefs WHERE id = ?", (first["belief_id"],)).fetchone()[0]
    assert ended is not None, "the first value is history now"
    sid = _summary(mem, WORD)
    _plant_names(mem)
    # An entity the extractor named after it (a person: not retired with its
    # last fact), and a grouping on the graph that holds it.
    mem.db.execute("INSERT INTO entities (id, tenant_id, type, name) VALUES (?, 'default', 'person', ?)",
                   (NAME_SUBJECT, f"{WORD} Project"))
    mem.db.execute("INSERT INTO graph_associations (id, tenant_id, group_root, member, created_at) "
                   "VALUES ('assoc_1', 'default', 'user', ?, 1)", (NAME_SUBJECT,))
    mem.db.commit()

    # In capitals: a capital mid-sentence is one case class (a name, a
    # codeword), whatever else of its case.
    out = forget.forget_mentions(WORD.upper(), tenant_id="default")

    assert out["ok"] and first["belief_id"] in out["facts_invalidated"]
    assert sid in out["summaries_forgotten"] and out["entities_removed"] == [NAME_SUBJECT]
    # The ids that hold it among other words are forms of their own, on the
    # card and forgotten when chosen (names and ids match exactly).
    note = forget.forget_mentions_note({"text": WORD}, tenant_id="default")
    from kazma_core.memory.mention_match import id_key

    ids = {f["form"]: f["kind"] for f in note["forms"] if f["form"].startswith("#")}
    assert ids == {id_key(NAME_SUBJECT, "default"): "id", id_key(NAME_PREDICATE, "default"): "id"}, ids
    assert NAME_SUBJECT not in json.dumps(note)  # the card holds no id: they are names made slugs
    forget.forget_mentions(WORD, tenant_id="default", forms=sorted(ids))
    assert _everywhere(mem) == set()
    row = mem.db.execute("SELECT status, title FROM memory_summaries WHERE id = ?", (sid,)).fetchone()
    assert tuple(row) == ("forgotten", "")


def _arabic_world(mem) -> dict:
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.dual_write import mirror_episode

    plain = mirror_episode(session_id="ar1", turn_number=1,
                           user_text="سجل عندك: مدرسه الامل في الجهراء", assistant_text="تم.")
    vowelled = mirror_episode(session_id="ar2", turn_number=1,
                              user_text="كيف حال مَدْرَسَة الأَمَل اليوم؟", assistant_text="بخير.")
    other = mirror_episode(session_id="ar3", turn_number=1,
                           user_text="ما هي أفضل حديقة في الكويت؟", assistant_text="حديقة الشهيد.")
    fact = mutate_belief(mem.db, "user", "school", "مدرسة الأمل", predicate_type="functional",
                         extraction_method="user_stated", source_session="ar4", source_turn=1)
    mem.db.commit()
    return {"plain": plain, "vowelled": vowelled, "other": other, "fact": fact["belief_id"]}


def _tier(mem, eid: str) -> str:
    return str(mem.db.execute("SELECT tier FROM episodes WHERE id = ?", (eid,)).fetchone()[0])


def test_an_arabic_word_is_found_in_two_spellings(mem):
    """With its marks and its hamza it is the word; written with ه for ة it
    is a form of its own (forget keeps ة and ه apart, the stage 2 sixth
    review: "رحمه" is not "رحمة"), shown on the card and forgotten when the
    person chooses it."""
    w = _arabic_world(mem)
    out = forget.forget_mentions("مدرسة الأمل", tenant_id="default")
    assert out["ok"]
    assert _tier(mem, w["vowelled"]) == forget.FORGOTTEN_TIER
    assert _tier(mem, w["plain"]) != forget.FORGOTTEN_TIER
    assert _tier(mem, w["other"]) != forget.FORGOTTEN_TIER
    row = mem.db.execute("SELECT object FROM beliefs WHERE id = ?", (w["fact"],)).fetchone()
    assert row[0] == ""
    note = forget.forget_mentions_note({"text": "مدرسة الأمل"}, tenant_id="default")
    kinds = {f["form"]: f["kind"] for f in note["forms"]}
    assert kinds["مدرسه الامل"] == "spelling" and kinds["مدرسة الأمل"] == "exact"  # the key as the person wrote it
    forget.forget_mentions("مدرسة الأمل", tenant_id="default", forms=["مدرسه الامل"])
    assert _tier(mem, w["plain"]) == forget.FORGOTTEN_TIER


def test_negative_control_a_fold_that_only_lowers_case_misses_them(mem, monkeypatch):
    from kazma_core.memory import mention_match

    w = _arabic_world(mem)
    monkeypatch.setattr(mention_match, "loose",
                        lambda text: (str(text or "").casefold(), list(range(len(str(text or ""))))))
    forget.forget_mentions("مدرسة الأمل", tenant_id="default")
    assert _tier(mem, w["plain"]) != forget.FORGOTTEN_TIER
    assert _tier(mem, w["vowelled"]) != forget.FORGOTTEN_TIER


def test_kazmas_own_names_for_the_person_are_never_a_mention(mem):
    """"Forget everything that mentions user" is not every fact about the user."""
    from kazma_core.memory.belief_mutation import mutate_belief

    kept = mutate_belief(mem.db, "user", "lives_in", "Lisbon", predicate_type="functional",
                         extraction_method="user_stated", source_session="c1", source_turn=1)
    mem.db.commit()
    out = forget.forget_mentions("user", tenant_id="default")
    assert out["error"] == "nothing_holds_it"
    row = mem.db.execute("SELECT subject, object FROM beliefs WHERE id = ?", (kept["belief_id"],)).fetchone()
    assert tuple(row) == ("user", "Lisbon")


def test_about_me_is_named_and_never_changed(mem):
    from kazma_core.memory.profile import get_about, set_about

    set_about("default", f"My codename is {WORD}.")
    out = forget.forget_mentions(WORD, tenant_id="default")
    assert out["error"] == "nothing_holds_it" and out["about_me_holds_it"] is True
    assert WORD in str(get_about("default"))


# ── A restore of a copy taken before ─────────────────────────────────────


def _snapshot(mem) -> Path:
    copy = mem.dir / "memory_state.before.db"
    dst = sqlite3.connect(str(copy))
    try:
        mem.db.backup(dst)
    finally:
        dst.close()
    return copy


def _restore(mem, copy: Path) -> None:
    """The backup put back over the live database, whole (as
    ``restore_memory_backup`` does; through SQLite, since the writers keep
    the file open)."""
    src = sqlite3.connect(str(copy))
    try:
        src.backup(mem.db)
    finally:
        src.close()


def test_a_restore_forgets_everything_that_mentions_it_again(mem):
    _plant_all(mem)
    _summary(mem, WORD)
    copy = _snapshot(mem)
    assert forget.forget_mentions(WORD, tenant_id="default")["ok"]
    entry = [e for e in forget_journal._entries() if e.kind == "mentions"]
    assert len(entry) == 1 and WORD.lower() not in entry[0].detail.lower()
    _restore(mem, copy)
    assert _everywhere(mem), "the copy holds it again"

    forget.converge()

    assert _everywhere(mem) == set()


def test_negative_control_an_entry_that_names_nothing_replays_nothing(mem, monkeypatch):
    _plant_all(mem)
    copy = _snapshot(mem)
    monkeypatch.setattr(forget, "_journal_detail", lambda found, tenant: {})
    forget.forget_mentions(WORD, tenant_id="default")
    _restore(mem, copy)
    monkeypatch.undo()
    forget.converge()
    assert "beliefs.subject" in _everywhere(mem)


ASKED = f"Forget every memory that mentions {WORD}"


def _kept_out(mem) -> bool:
    conn = forget._open()
    try:
        return forget.refuses_write(conn, tenant_id="default", session_id="th9", turn_number=3,
                                    user_text=ASKED, keys=["th9"])
    finally:
        conn.close()


def test_a_turn_kept_out_stays_out_after_a_restore(mem):
    copy = _snapshot(mem)
    assert forget.keep_turn_out("th9", 3, ASKED, tenant_id="default")
    _restore(mem, copy)
    assert not _kept_out(mem), "the copy predates the keep-out"
    forget.converge()
    assert _kept_out(mem)


def test_negative_control_a_keep_out_with_no_entry_is_lost_by_a_restore(mem, monkeypatch):
    copy = _snapshot(mem)
    monkeypatch.setattr(forget_journal, "append", lambda *a, **k: None)
    forget.keep_turn_out("th9", 3, ASKED, tenant_id="default")
    monkeypatch.undo()
    _restore(mem, copy)
    forget.converge()
    assert not _kept_out(mem)


def _delete_chat(mem) -> None:
    from kazma_ui.session_manager import SessionManager

    store = SessionManager(db_path=str(mem.dir / "chat_sessions.db"))
    try:
        store.delete("s1")
    finally:
        store.close()
    assert forget.chat_keys("s1") == ["s1"], "the store no longer names its thread"


def test_a_chat_forgotten_then_deleted_stays_forgotten_after_a_restore(mem):
    planted = _plant(mem)
    copy = _snapshot(mem)
    assert forget.forget_chat("s1", tenant_id="default")["ok"]
    _delete_chat(mem)
    _restore(mem, copy)
    assert _tier(mem, planted["eid"]) != forget.FORGOTTEN_TIER
    forget.converge()
    assert _tier(mem, planted["eid"]) == forget.FORGOTTEN_TIER


def test_negative_control_without_the_recorded_keys_it_comes_back(mem, monkeypatch):
    planted = _plant(mem)
    copy = _snapshot(mem)
    monkeypatch.setattr(forget_journal, "keys_detail", lambda keys: "")
    forget.forget_chat("s1", tenant_id="default")
    _delete_chat(mem)
    _restore(mem, copy)
    forget.converge()
    assert _tier(mem, planted["eid"]) != forget.FORGOTTEN_TIER


# ── One failing forget holds nothing else; memory health says so ─────────


def _three_entries() -> tuple[int, int, int]:
    a = forget_journal.append("turn", tenant_id="default", session_key="chat-a", turn_number=1,
                              question_sha="a" * 32)
    b = forget_journal.append("turn", tenant_id="default", session_key="chat-b", turn_number=1,
                              question_sha="b" * 32)
    c = forget_journal.append("keep_out", tenant_id="default", session_key="chat-a")
    return a, b, c


def _failing_for_chat_a(monkeypatch) -> None:
    real = forget.replay_turn

    def replay(conn, entry):
        if entry.session_key == "chat-a":
            raise sqlite3.OperationalError("database is locked")
        return real(conn, entry)

    monkeypatch.setattr(forget, "replay_turn", replay)


def _pending(mem) -> set[int]:
    conn = forget._open()
    try:
        return {e.seq for e in forget_journal.pending(conn)}
    finally:
        conn.close()


def test_one_failing_forget_does_not_hold_the_others(mem, monkeypatch):
    from kazma_core.memory.health import _forget_journal_component

    a, b, c = _three_entries()
    _failing_for_chat_a(monkeypatch)
    out = forget_journal.apply_pending()
    assert out["applied"] == 1 and out["failed"] == [a]
    # chat-b's forget is applied; chat-a's and the keep-out after it wait.
    assert _pending(mem) == {a, c}
    state = forget_journal.health()
    assert state["pending"] == 2 and state["failing"][0]["seq"] == a
    assert state["failing"][0]["error"] == "OperationalError"
    comp = _forget_journal_component()
    assert comp["status"] == "warn" and comp["fix"] and "OperationalError" in comp["detail"]


def test_negative_control_the_old_loop_stopped_at_the_first_failure(mem, monkeypatch):
    a, b, c = _three_entries()
    _failing_for_chat_a(monkeypatch)
    conn = forget._open()
    try:
        for e in forget_journal.pending(conn):  # the loop as it was until 2026-11-21
            try:
                forget_journal._apply(conn, e)
                forget_journal.mark_applied(conn, e.seq)
                conn.commit()
            except sqlite3.Error:
                conn.rollback()
                break
    finally:
        conn.close()
    assert _pending(mem) == {a, b, c}


def test_memory_health_is_quiet_when_every_forget_is_applied(mem):
    from kazma_core.memory.health import _forget_journal_component

    planted = _plant(mem)
    forget.forget_episode(planted["eid"], tenant_id="default")
    comp = _forget_journal_component()
    assert comp["status"] == "ok" and comp["meta"]["pending"] == 0


# ── Facts forgotten before 2026-11-21 ────────────────────────────────────


def _old_tombstone(mem) -> str:
    from kazma_core.memory.belief_mutation import mutate_belief

    fact = mutate_belief(mem.db, "sara", "diagnosed_with", "celiac disease", predicate_type="set",
                         extraction_method="user_stated", source_session="c2", source_turn=1)
    bid = fact["belief_id"]
    mem.db.execute(
        "UPDATE beliefs SET object = '', embedding = NULL, invalidated_at = 1, "
        "metadata_json = '{\"forgotten\": {\"at\": 1}}' WHERE id = ?", (bid,))
    mem.db.commit()
    return bid


def _index_says_diagnosed(mem) -> bool:
    return bool(mem.db.execute(
        "SELECT COUNT(*) FROM beliefs_fts WHERE beliefs_fts MATCH 'diagnosed*'").fetchone()[0])


def test_an_older_tombstone_loses_its_subject_and_predicate(mem):
    bid = _old_tombstone(mem)
    assert _index_says_diagnosed(mem), "the audit's finding: the index still answers"
    forget.converge()
    row = mem.db.execute("SELECT subject, predicate, object FROM beliefs WHERE id = ?", (bid,)).fetchone()
    assert tuple(row) == ("", "", "")
    assert not _index_says_diagnosed(mem)
    blocks = b"".join(r[0] or b"" for r in mem.db.execute("SELECT block FROM beliefs_fts_data"))
    assert b"diagnosed" not in blocks.lower()


def test_negative_control_without_the_step_the_older_tombstone_keeps_them(mem, monkeypatch):
    bid = _old_tombstone(mem)
    monkeypatch.setattr(forget, "finish_old_tombstones", lambda conn, **k: 0)
    forget.converge()
    row = mem.db.execute("SELECT subject, predicate FROM beliefs WHERE id = ?", (bid,)).fetchone()
    assert tuple(row) == ("sara", "diagnosed_with")


# ── The copies Forget cannot reach are named ─────────────────────────────


def test_the_horizon_names_every_copy_the_audit_found():
    horizon = " ".join(what for what, _until in memory_stores.ERASURE_HORIZON)
    guide = (REPO / "docs" / "docs" / "guide" / "memory-and-rag.md").read_text(encoding="utf-8")
    section = guide[guide.index("**What Forget cannot reach.**"):]
    section = section[: section.index("\n## ")]
    for copy, in_guide in (("Postgres dumps", "Postgres dumps"), ("write-ahead log", "write-ahead log"),
                           ("Neo4j", "Neo4j"), ("migration bundles", "migration bundles"),
                           ("folder the owner chose", "folder you chose")):
        assert copy in horizon, copy
        assert in_guide in section, in_guide


def test_the_journal_never_holds_what_was_forgotten(mem):
    _plant_all(mem)
    forget.forget_mentions(WORD, tenant_id="default")
    conn = sqlite3.connect(str(mem.dir / "memory_forget_journal.db"))
    try:
        rows = conn.execute("SELECT kind, session_key, detail FROM forget_journal").fetchall()
    finally:
        conn.close()
    assert any(r[0] == "mentions" for r in rows)
    assert WORD.lower() not in json.dumps(rows).lower()


# -- A forget by text: the exact form, every other form shown ---------------
#    (the stage 2 reviews and the recall fixes' xhigh review, 2026-12-02)

#: (text forgotten, a memory it forgets by default, a memory it keeps by
#: default). The default is the exact form alone: a prefix, the article, a
#: capital or a word that only holds the letters is another form, kept.
PROBES = [
    ("علي", "علي جاء أمس.", "لعلي أشوفك بكرة."),
    ("علي", "علي جاء أمس.", "وضعت الكتاب على الطاولة."),
    ("منى", "منى جات أمس.", "طلب مني الكتاب."),
    ("هدى", "هدى جات أمس.", "هذا هدي النبي."),
    ("سام", "سام جاء أمس.", "جاء بسام أمس."),
    ("سام", "سام جاء أمس.", "وسام جاء أمس."),
    ("ريم", "ريم جات أمس.", "كريم جاء أمس."),
    ("أمل", "أمل جات أمس.", "خلصته بشكل كامل."),
    ("جود", "جود جات أمس.", "عدم وجود الملف."),
    ("دينا", "دينا جات أمس.", "لدينا اجتماع بكرة."),
    ("علا", "علا جات أمس.", "فعلا هذا صحيح."),
    ("حمد", "حمد جاء أمس.", "بحمد الله بخير."),
    ("حسن", "حسن جاء أمس.", "لحسن الحظ وصلنا."),
    ("عمر", "عمر جاء أمس.", "توفي بعمر ثمانين."),
    ("عمر", "عمر جاء أمس.", "تعلمت هذا طول العمر."),
    ("سارة", "سارة جات أمس.", "كانت خسارة كبيرة في السوق."),
    ("علوم", "درست علوم في الجامعة.", "عندي معلومات عن الموضوع."),
    ("رحمة", "رحمة جات أمس.", "رحمه الله."),
    ("أمل", "أمل جات أمس.", "آمل أن تأتي بكرة."),
    ("أمين", "أمين جاء أمس.", "آمين يا رب."),
    ("إمام", "إمام المسجد جاء.", "وقفنا أمام البيت."),
    ("Will", "I met Will today.", "I will go tomorrow."),
    ("May", "I met May today.", "You may go now."),
    ("Rose", "I met Rose today.", "the rose is red."),
    ("Sara", "I met Sara today.", "I went to Sarajevo last spring."),
    ("Ali", "I told Ali about the trip.", "We met at the Alibaba store."),
]


def _two_memories(said: str, other: str) -> tuple[str, str]:
    from kazma_core.memory.dual_write import mirror_episode

    return (mirror_episode(session_id="w1", turn_number=1, user_text=said, assistant_text="Noted."),
            mirror_episode(session_id="w2", turn_number=1, user_text=other, assistant_text="Noted."))


@pytest.mark.parametrize(("text", "said", "other"), PROBES)
def test_a_forget_by_text_forgets_the_exact_form_alone(mem, text, said, other):
    named, unnamed = _two_memories(said, other)
    out = forget.forget_mentions(text, tenant_id="default")
    assert out["ok"] and out["memories_forgotten"] == [named]
    assert _tier(mem, named) == forget.FORGOTTEN_TIER
    assert _tier(mem, unnamed) != forget.FORGOTTEN_TIER


def test_a_form_kept_by_default_is_forgotten_when_chosen(mem):
    """The person chooses: "بعمر" ("at the age of") is kept by default and
    forgotten when it is the form chosen -- and then only it."""
    named, other = _two_memories("عمر جاء أمس.", "توفي بعمر ثمانين.")
    out = forget.forget_mentions("عمر", tenant_id="default", forms=["بعمر"])
    assert out["memories_forgotten"] == [other] and out["forms"] == ["بعمر"]
    assert _tier(mem, named) != forget.FORGOTTEN_TIER


def test_negative_control_the_search_fold_and_a_substring_forget_other_words(mem, monkeypatch):
    """Read as before (the search fold, the text anywhere): "علي" forgot
    "لعلي أشوفك", "سام" "بسام"."""
    from kazma_core.documents.arabic import fold_for_search
    from kazma_core.memory import mention_match

    def substring(self, value, *, prose=True):
        """The old reading: the search fold's text anywhere in the value."""
        if value is None or fold_for_search(self.text) not in fold_for_search(str(value)):
            return []
        return [mention_match.Found(mention_match.Form(self.key, "exact"), 0, len(str(value)))]

    monkeypatch.setattr(mention_match.Needle, "find", substring)
    monkeypatch.setattr(mention_match.Needle, "maybe", lambda self, value: bool(substring(self, value)))
    for text, said, other in (PROBES[0], PROBES[4]):
        _named, unnamed = _two_memories(said, other)
        assert fold_for_search(text) in fold_for_search(other)
        forget.forget_mentions(text, tenant_id="default")
        assert _tier(mem, unnamed) == forget.FORGOTTEN_TIER, text


@pytest.mark.parametrize(("bare", "one", "other"), [("امل", "أمل جات أمس.", "آمل أن تأتي بكرة."),
                                                    ("امام", "إمام المسجد جاء.", "وقفنا أمام البيت."),
                                                    ("امين", "أمين جاء أمس.", "آمين يا رب.")])
def test_a_bare_alef_needle_keeps_two_hamza_spellings_apart(mem, bare, one, other):
    """Typed without a hamza, the needle may be either word; memory holds
    both, so each is a form of its own and the default forgets neither (the
    recheck's Medium: "امل" took "أمل" and "آمل" alike)."""
    first, second = _two_memories(one, other)
    note = forget.forget_mentions_note({"text": bare}, tenant_id="default")
    forms = {f["form"]: f["kind"] for f in note["forms"]}
    assert set(forms.values()) == {"exact", "spelling"} and len(forms) == 3, forms  # the bare one: 0 now
    assert note["apart"] and note["total"] == 0
    assert forget.forget_mentions(bare, tenant_id="default")["error"] == "nothing_holds_it"


def test_a_bare_alef_needle_with_one_hamza_spelling_in_memory_is_that_word(mem):
    named, _ = _two_memories("أمل جات أمس.", "x")
    assert forget.forget_mentions("امل", tenant_id="default")["memories_forgotten"] == [named]


#: (needle, a memory, the form the card must show for it, its kind): what a
#: forget by text missed (the review's M2), now each a form on the card.
MISSED = [
    ("العنود", "قلت للعنود عن الرحلة.", "للعنود", "prefixed"),
    ("الكويت", "رجعت للكويت أمس.", "للكويت", "prefixed"),
    ("عبد الله", "عبدالله جاء أمس.", "عبدالله", "joined"),
    ("عبدالله", "عبد الله جاء أمس.", "عبد الله", "joined"),
    ("علي", "علی جاء أمس.", "علی", "spelling"),
    ("José", "I met Jose today.", "Jose", "spelling"),
    ("Omar", "write to @omar_99 now.", "@omar_99", "attached"),
    ("Omar", "I met Omar2 today.", "Omar2", "attached"),
    ("Will", "I will go.", "will", "case"),
    ("أمل", "آمل أن تأتي.", "آمل", "spelling"),
]


@pytest.mark.parametrize(("text", "said", "form", "kind"), MISSED)
def test_every_form_a_forget_missed_is_on_the_card(mem, text, said, form, kind):
    """Kept by default, shown with its kind and count, forgotten when chosen."""
    eid, _other = _two_memories(said, "nothing here.")
    note = forget.forget_mentions_note({"text": text}, tenant_id="default")
    forms = {f["form"]: f for f in note["forms"]}
    assert form in forms, sorted(forms)
    assert forms[form]["kind"] == kind and not forms[form]["chosen"] and forms[form]["count"] == 1
    assert forget.forget_mentions(text, tenant_id="default")["error"] == "nothing_holds_it"
    assert forget.forget_mentions(text, tenant_id="default", forms=[form])["memories_forgotten"] == [eid]


#: Names in both alphabets, each written the ways both languages write it.
NAMES = [("Omar", "عمر"), ("Reem", "ريم"), ("Noor", "نور"), ("Sara", "سارة"), ("Ali", "علي"), ("Layla", "ليلى"),
         ("Sam", "سام"), ("Huda", "هدى")]


def name_forms() -> list[tuple[str, str, str, str, bool]]:
    """(English name, an English sentence, Arabic name, the Arabic sentence,
    whether the default forgets it): the same form in both -- the name alone
    mid-sentence, at the start of a sentence, possessive, in capitals (all
    forgotten: memory holds no small-letter word of it), with digits or a
    handle (a form of its own, kept), inside a longer word (no form). No row
    holds one language to another answer."""
    out = []
    for en, ar in NAMES:
        out += [
            (en, f"I saw {en} yesterday.", ar, f"شفت {ar} أمس.", True),
            (en, f"{en} called me today.", ar, f"{ar} اتصل بي اليوم.", True),
            (en, f"{en}'s car is red.", ar, f"سيارة {ar} حمراء.", True),
            (en, f"{en.upper()} called me.", ar, f"{ar} اتصل.", True),
            (en, f"Ahmad, {en} and I came.", ar, f"جاء أحمد ثم {ar} أمس.", True),
            (en, f"I wrote to {en}2 today.", ar, f"كتبت إلى {ar}2 اليوم.", False),
            (en, f"I wrote to @{en.lower()}_x today.", ar, f"كتبت إلى @{ar}_x اليوم.", False),
            (en, f"I saw {en}son yesterday.", ar, f"شفت {ar}ين أمس.", False),
            (en, f"The x{en.lower()} came.", ar, f"جاء خ{ar}.", False),
        ]
    return out


@pytest.mark.parametrize(("en", "en_said", "ar", "ar_said", "named"), name_forms())
def test_each_form_of_a_name_reads_alike_in_both_languages(mem, en, en_said, ar, ar_said, named):
    """In memory, as a forget reads it: the same answer in both languages
    (§57; the review's M: "Omar called me today." was kept while "عمر اتصل بي
    اليوم." was forgotten)."""
    from kazma_core.memory.dual_write import mirror_episode

    said = {"en": mirror_episode(session_id="t-en", turn_number=1, user_text=en_said, assistant_text="ok"),
            "ar": mirror_episode(session_id="t-ar", turn_number=1, user_text=ar_said, assistant_text="ok")}
    got = {lang: said[lang] in (forget.forget_mentions(text, tenant_id="default").get("memories_forgotten") or [])
           for lang, text in (("en", en), ("ar", ar))}
    assert got == {"en": named, "ar": named}, (en_said, ar_said)


def test_a_sentence_start_is_its_own_form_when_memory_writes_the_word_both_ways(mem):
    """"Will you come?" next to "I will go": the capital may be the verb, so
    it is a form of its own, kept; with no small-letter "will" anywhere it is
    the name (the rule the table above measures)."""
    asked, _ = _two_memories("Will you come?", "I will go.")
    named, _ = _two_memories("I met Will today.", "x")
    note = forget.forget_mentions_note({"text": "Will"}, tenant_id="default")
    forms = {f["form"]: f["kind"] for f in note["forms"]}
    assert forms == {"Will": "exact", "^Will": "start", "will": "case"}, forms
    assert note["starts"] == "start"
    assert forget.forget_mentions("Will", tenant_id="default", forms=["^Will"])["memories_forgotten"] == [asked]
    assert forget.forget_mentions("Will", tenant_id="default")["memories_forgotten"] == [named]


@pytest.mark.parametrize("said", ["What happened? Will you come?", "شنو صار؟ Will you come?"])
def test_a_sentence_ends_at_a_question_mark_in_either_language(mem, said):
    """After "؟" as after "?": "Will" starts a sentence, so with only small
    letters elsewhere it reads as the verb's, and the default forgets
    nothing (the regex sweep's fix: the old pattern knew no "؟", as
    ``clause_subject`` and ``episode_text`` do)."""
    _two_memories(said, "I will go.")
    assert forget.forget_mentions("Will", tenant_id="default")["error"] == "nothing_holds_it"


_OLD_SENTENCE_END = re.compile("(?:[.!?؟…][\"'”’)\\]]*\\s+|\n\\s*)$")


def test_a_sentence_start_reads_as_the_old_pattern_did_letter_for_letter():
    """Every text of up to four of these characters: the reading by the
    characters is the old pattern's (with "؟"), on the same look-back."""
    from itertools import product

    from kazma_core.memory.mention_match import _LOOK_BACK, _starts_a_sentence

    letters = [".", "?", "؟", "…", "\"", "”", ")", "]", " ", "\n", "\t", "a", "ع"]
    seen = 0
    for size in range(5):
        for chars in product(letters, repeat=size):
            text = "".join(chars)
            want = not text.strip() or bool(_OLD_SENTENCE_END.search(text[-_LOOK_BACK:]))
            assert _starts_a_sentence(text + "Will", len(text)) == want, repr(text)
            seen += 1
    assert seen == sum(len(letters) ** n for n in range(5))


def test_a_sentence_start_reads_as_the_one_case_memory_writes(mem):
    """Only small letters elsewhere: "Will you come?" is the verb's, another
    case for the name "Will", kept; with no "will" anywhere it is the name."""
    _two_memories("Will you come?", "I will go.")
    note = forget.forget_mentions_note({"text": "Will"}, tenant_id="default")
    forms = {f["form"]: (f["kind"], f["count"]) for f in note["forms"]}
    # The start reads as the small letters', merged with "will"; the name's
    # own form is listed with nothing now (the recheck's nit).
    assert forms == {"Will": ("exact", 0), "will": ("case", 2)}, forms
    assert forget.forget_mentions("Will", tenant_id="default")["error"] == "nothing_holds_it"


@pytest.mark.parametrize(("en", "ar"), [("Ali", "علي"), ("Omar", "عمر")])
def test_a_name_and_its_fact_go_together_in_both_languages(mem, en, ar):
    """"forget علي" forgets "علي جاء أمس" and the fact filed under علي, as
    "forget Ali" forgets "I saw Ali" and the fact under ``ali`` (the review's
    inverse problem: a closed list of other words kept the Arabic ones)."""
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.dual_write import mirror_episode

    said = {"en": mirror_episode(session_id="n1", turn_number=1, user_text=f"I saw {en} yesterday.",
                                 assistant_text="Noted."),
            "ar": mirror_episode(session_id="n2", turn_number=1, user_text=f"{ar} جاء أمس.", assistant_text="تم.")}
    facts = {lang: mutate_belief(mem.db, name, "lives_in", "Doha", predicate_type="functional",
                                 extraction_method="user_stated", source_session=f"f{lang}", source_turn=1)["belief_id"]
             for lang, name in (("en", en), ("ar", ar))}
    mem.db.commit()
    for lang, text in (("en", en), ("ar", ar)):
        out = forget.forget_mentions(text, tenant_id="default")
        assert out["memories_forgotten"] == [said[lang]], lang
        assert out["facts_invalidated"] == [facts[lang]], lang


def test_a_forgotten_fact_is_not_learned_again_from_a_kept_turn(mem):
    """"forget عمر": "I met Omar" and the fact filed under ``omar`` are the
    name in the other alphabet, each its own line. Choose the fact alone, and
    the turn that taught it is kept -- and no writer learns the fact from it
    again (the review's M2: the turn had no ledger entry, and re-extraction
    brought the fact back)."""
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.dual_write import mirror_episode

    turn = mirror_episode(session_id="o1", turn_number=3, user_text="I met Omar at work.", assistant_text="Noted.")
    fact = mutate_belief(mem.db, "omar", "works_at", "Zain", predicate_type="functional",
                         extraction_method="user_stated", source_session="o1", source_turn=3)["belief_id"]
    mem.db.commit()
    note = forget.forget_mentions_note({"text": "عمر"}, tenant_id="default")
    from kazma_core.memory.mention_match import id_key

    forms = {f["form"]: (f["kind"], f["count"]) for f in note["forms"]}
    # The exact form is listed though nothing holds it now ("0 now").
    omar = id_key("omar", "default")
    assert forms == {"عمر": ("exact", 0), "Omar": ("other alphabet", 1), omar: ("other alphabet", 1)}
    assert note["total"] == 0
    out = forget.forget_mentions("عمر", tenant_id="default", forms=[omar])
    assert out["facts_invalidated"] == [fact] and out["memories_forgotten"] == []
    assert _tier(mem, turn) != forget.FORGOTTEN_TIER

    def learn() -> dict:
        got = mutate_belief(mem.db, "omar", "works_at", "Zain", predicate_type="functional",
                            extraction_method="llm_inferred", source_session="o1", source_turn=3)
        mem.db.commit()
        return got

    assert learn()["rejected"] == "forgotten"
    # Another turn may say it again: the keep-out is the forgotten turn's.
    again = mutate_belief(mem.db, "omar", "works_at", "Zain", predicate_type="functional",
                          extraction_method="user_stated", source_session="o1", source_turn=9)
    assert again.get("belief_id") and not again.get("rejected")


def test_negative_control_without_the_keep_out_the_fact_comes_back(mem, monkeypatch):
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.dual_write import mirror_episode

    mirror_episode(session_id="o1", turn_number=3, user_text="I met Omar at work.", assistant_text="Noted.")
    mutate_belief(mem.db, "omar", "works_at", "Zain", predicate_type="functional",
                  extraction_method="user_stated", source_session="o1", source_turn=3)
    mem.db.commit()
    from kazma_core.memory.mention_match import id_key

    monkeypatch.setattr(forget, "fact_kept_out", lambda *a, **k: False)
    forget.forget_mentions("عمر", tenant_id="default", forms=[id_key("omar", "default")])
    got = mutate_belief(mem.db, "omar", "works_at", "Zain", predicate_type="functional",
                        extraction_method="llm_inferred", source_session="o1", source_turn=3)
    assert got.get("belief_id") and not got.get("rejected")


def _kept_turn_with_two_facts(mem) -> tuple[str, str, str]:
    """The review's High 1: a turn that names Omar and books a flight; the
    forget takes Omar's fact and keeps the turn (it chose the id alone)."""
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.dual_write import mirror_episode
    # "omar" in small letters is another case of "Omar": the turn is kept,
    # and the fact filed under omar is the name's, forgotten.
    turn = mirror_episode(session_id="k1", turn_number=2,
                          user_text="I told omar about it. My flight to Rome is on Friday.", assistant_text="Noted.")
    omar = mutate_belief(mem.db, "omar", "called", "user", predicate_type="functional",
                         extraction_method="user_stated", source_session="k1", source_turn=2)["belief_id"]
    rome = mutate_belief(mem.db, "user", "flight_to", "Rome", predicate_type="functional",
                         extraction_method="user_stated", source_session="k1", source_turn=2)["belief_id"]
    mem.db.commit()
    out = forget.forget_mentions("Omar", tenant_id="default")
    assert out["facts_invalidated"] == [omar] and out["memories_forgotten"] == [], out
    return turn, omar, rome


def _value(mem, bid: str) -> str:
    return str(mem.db.execute("SELECT object FROM beliefs WHERE id = ?", (bid,)).fetchone()[0])


def test_a_keep_out_never_forgets_the_kept_turns_other_facts(mem):
    """Kept out, then the convergence pass: the turn and its other facts stay
    (the keep-out was a row of the forget ledger, read as a forgotten turn)."""
    turn, _omar, rome = _kept_turn_with_two_facts(mem)
    forget.converge()
    assert _value(mem, rome) == "Rome" and _tier(mem, turn) != forget.FORGOTTEN_TIER
    assert mem.db.execute("SELECT COUNT(*) FROM memory_forgotten").fetchone()[0] == 0
    assert mem.db.execute("SELECT COUNT(*) FROM memory_fact_keepouts").fetchone()[0] >= 1


def test_a_keep_out_holds_every_fact_of_its_forms_from_that_turn(mem):
    """Not only the forgotten fact's subject and name: any fact of that turn
    holding a chosen form (the recheck: (omar, phoned, user) was written
    again from the kept turn)."""
    from kazma_core.memory.belief_mutation import mutate_belief

    _turn, _omar, _rome = _kept_turn_with_two_facts(mem)
    again = mutate_belief(mem.db, "omar", "phoned", "user", predicate_type="functional",
                          extraction_method="llm_inferred", source_session="k1", source_turn=2)
    assert again["rejected"] == "forgotten"
    other = mutate_belief(mem.db, "user", "hotel_in", "Rome", predicate_type="functional",
                          extraction_method="llm_inferred", source_session="k1", source_turn=2)
    assert other.get("belief_id") and not other.get("rejected")


def test_a_keep_out_is_its_turns_alone_never_a_reused_number(mem):
    """After an undo reuses the turn number, it is another turn: its facts
    are written (the recheck: a new turn 3's fact was refused)."""
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.dual_write import mirror_episode

    _turn, _omar, _rome = _kept_turn_with_two_facts(mem)
    mem.db.execute("UPDATE episodes SET tier = 'forgotten', created_at = created_at - 100 "
                   "WHERE session_id = 'k1' AND turn_number = 2")
    mem.db.commit()
    mirror_episode(session_id="k1", turn_number=2, user_text="Omar is coming over today.", assistant_text="Noted.")
    got = mutate_belief(mem.db, "omar", "called", "user_today", predicate_type="functional",
                        extraction_method="user_stated", source_session="k1", source_turn=2)
    assert got.get("belief_id") and not got.get("rejected"), got


def test_negative_control_a_keep_out_in_the_ledger_forgets_the_turns_facts(mem):
    """The old place: a ``fact:`` row in the forget ledger, and the
    convergence empties the kept turn's flight."""
    _turn, _omar, rome = _kept_turn_with_two_facts(mem)
    # Under the kept turn's own question hash: since 2026-12 a fact names the
    # question of its turn and a ledger row takes only that question's facts,
    # so a row under a made-up hash ('fact:...') no longer reaches them; a
    # keep-out written into the ledger as a turn still would.
    mem.db.execute("INSERT INTO memory_forgotten (tenant_id, session_key, turn_number, question_sha, episode_id, "
                   "forgotten_at) SELECT tenant_id, session_key, turn_number, question_sha, '', forgotten_at "
                   "FROM memory_fact_keepouts")
    mem.db.commit()
    forget.enforce_ledger(mem.db)
    mem.db.commit()
    assert _value(mem, rome) == ""


#: Every product function that reads the forget ledger or the fact keep-outs,
#: and why it may: a reader of the ledger takes a row for a forgotten turn or
#: chat, so no keep-out may be one (the review's High 1).
LEDGER_READERS = {
    ("kazma-core/kazma_core/memory/forget.py", "refuses_write"): "a turn or chat kept out, by question hash",
    ("kazma-core/kazma_core/memory/forget.py", "forgotten_turns"): "the turns forgotten in a chat",
    ("kazma-core/kazma_core/memory/forget.py", "set_chat_remembered"): "keeps a chat out or lets it back",
    ("kazma-core/kazma_core/memory/forget.py", "_forget_turn_steps"): "writes the forgotten turn",
    ("kazma-core/kazma_core/memory/forget.py", "_ledger_sha"): "the question hash of a forgotten memory",
    ("kazma-core/kazma_core/memory/forget.py", "_in_ledger"): "whether a turn is forgotten",
    ("kazma-core/kazma_core/memory/forget.py", "_ledger_until"): "when a forgotten turn was forgotten",
    ("kazma-core/kazma_core/memory/forget.py", "inherit_ledger"): "a fork's forgotten turns",
    ("kazma-core/kazma_core/memory/forget.py", "keep_turn_out"): "writes a turn kept out",
    ("kazma-core/kazma_core/memory/forget.py", "enforce_ledger"): "the rows of forgotten turns",
    ("kazma-core/kazma_core/memory/forget.py", "_replay_turn"): "writes a journaled forgotten turn",
    ("kazma-core/kazma_core/memory/forget.py", "_said_while_kept_out"): "when a chat was kept out",
    ("kazma-core/kazma_core/memory/forget.py", "forgotten_turn_uids"): "the ids of the turns forgotten in a chat",
    ("kazma-core/kazma_core/memory/forget.py", "forget_chat"): "writes every stored turn of a forgotten chat",
    ("kazma-core/kazma_core/memory/schema_v2.py", "_ledger_keyed_by_turn_uid"): "rebuilds the ledger with its turn ids",
    ("kazma-core/kazma_core/memory/file_turn_copies.py", "_forgets"):
        "the forgets of a chat's turns from before ids: an old file turn's copies are forgotten when one names it",
    ("kazma-core/kazma_core/memory/recall.py", "_facts_forgotten_here"):
        "the forgotten turns of the shared store's facts, read before recall shows them",
    ("kazma-ui/kazma_ui/memory_api.py", "<module>"): "the export's 'forgotten' section",
    ("kazma-core/kazma_core/memory/old_turn_damage.py", "_records"):
        "the old turn damage pass: the forgets and keep-outs of turns from before ids, to prove a write-back",
    ("kazma-core/kazma_core/memory/old_turn_damage.py", "_emptied_facts"):
        "the old turn damage pass: whether another turn's forget of its number emptied a remembered turn's fact",
}
KEEPOUT_READERS = {
    ("kazma-core/kazma_core/memory/forget.py", "fact_kept_out"): "the writer's question: is this fact kept out",
    ("kazma-core/kazma_core/memory/forget.py", "_keep_facts_out"): "writes them",
    ("kazma-core/kazma_core/memory/forget.py", "_inherit_fact_keepouts"): "a fork's share",
    ("kazma-core/kazma_core/memory/schema_v2.py", "_keepouts_keyed_by_turn_uid"):
        "rebuilds the keep-outs with their turn ids",
    ("kazma-core/kazma_core/memory/old_turn_damage.py", "_may_relearn"):
        "the old turn damage pass: no turn a keep-out names is read again for its facts",
}


def _readers(source: str, table: str) -> set[str]:
    """The functions (innermost; ``<module>`` for a module's constant) whose
    SQL names *table*: FROM, INTO, UPDATE or JOIN it."""
    import ast
    import re

    sql = re.compile(rf"\b(?:FROM|INTO|UPDATE|JOIN)\s+{table}\b", re.IGNORECASE)
    found: set[str] = set()

    def walk(node: ast.AST, owner: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                walk(child, child.name)
            elif isinstance(child, ast.Constant) and isinstance(child.value, str) and sql.search(child.value):
                found.add(owner)
            else:
                walk(child, owner)

    walk(ast.parse(source), "<module>")
    return found


def _product_readers(table: str) -> set[tuple[str, str]]:
    import subprocess

    files = subprocess.run(["git", "ls-files", "kazma-core/kazma_core", "kazma-ui/kazma_ui", "kazma-gateway/kazma_gateway",
                            "kazma-cli/kazma_cli"], cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
    return {(f, name) for f in files if f.endswith(".py")
            for name in _readers((REPO / f).read_text(encoding="utf-8"), table)}


@pytest.mark.parametrize(("table", "declared"), [("memory_forgotten", LEDGER_READERS),
                                                 ("memory_fact_keepouts", KEEPOUT_READERS)])
def test_every_reader_of_the_ledger_and_the_keep_outs_is_declared(table, declared):
    found = _product_readers(table)
    assert found == set(declared), {"undeclared": sorted(found - set(declared)),
                                    "gone": sorted(set(declared) - found)}


def test_negative_control_a_new_reader_is_found():
    planted = "def peek(conn):\n    return conn.execute('SELECT 1 FROM memory_forgotten').fetchall()\n"
    assert _readers(planted, "memory_forgotten") == {"peek"}
    assert _readers('def f():\n    """Reads memory_forgotten."""\n', "memory_forgotten") == set()


@pytest.mark.parametrize(("text", "said"), [("سارة", "سارة\u200cجات أمس."), ("Omar", "I met \u02bfOmar today.")])
def test_a_non_joiner_or_a_modifier_letter_hides_no_name(text, said):
    from kazma_core.memory.mention_match import Needle

    assert Needle.of(text).in_text(said)


@pytest.mark.parametrize(("short", "long_enough"), [("فِي", "علي"), ("مـن", "نور"), ("عَن", "ريم"), ("ok", "Ali")])
def test_three_letters_read_loosely_in_either_language(short, long_enough):
    """The shortest text, counted on its letters read loosely: "فِي" is two."""
    assert forget.mention_too_short(short) == 3
    assert forget.mention_too_short(long_enough) is None


# -- The card: forms, counts and references; examples rendered live ---------


def test_the_card_lists_every_form_and_holds_no_memorys_words(mem):
    """The note names each form, its kind, what it reaches and whether it is
    forgotten, and references its examples -- never their text: the approval
    record (hitl_gates.db) and the checkpoint keep no memory's words."""
    from kazma_core.safety.card_notes import note_lines

    _two_memories("عمر جاء أمس مع الكابتن.", "توفي بعمر ثمانين في المستشفى.")
    note = forget.forget_mentions_note({"text": "عمر"}, tenant_id="default")
    assert list(note)[0] == "fp" and note["fp"].startswith("fp:")
    assert note["code"] == "forget_mentions_forms" and note["total"] == 1
    forms = {f["form"]: f for f in note["forms"]}
    assert forms["عمر"]["chosen"] and forms["عمر"]["count"] == 1 and forms["عمر"]["kind"] == "exact"
    assert not forms["بعمر"]["chosen"] and forms["بعمر"]["kind"] == "prefixed"
    held = json.dumps(note, ensure_ascii=False)
    assert "الكابتن" not in held and "المستشفى" not in held
    assert forms["عمر"]["refs"][0][:3][0] == "episodes"
    [en] = note_lines([note], "en")
    [ar] = note_lines([note], "ar")
    # The needle is named first: a batch card's arguments name the tools alone.
    assert en.startswith("Forget everything that mentions \u201cعمر\u201d. What it forgets for good: 1.")
    assert "✓ عمر — 1, the words as written" in en
    assert "○ بعمر — 1, with a prefix" in en and "on this card in Kazma's web chat" in en
    assert ar.startswith("نسيان كل ما يذكر \u201cعمر\u201d. ما سينساه نهائيًا: 1.") and "○ بعمر — 1، مع سابقة" in ar
    assert "الكابتن" not in en + ar
    chosen = forget.forget_mentions_note({"text": "عمر", "forms": ["بعمر"]}, tenant_id="default")
    assert {f["form"]: f["chosen"] for f in chosen["forms"]} == {"بعمر": True, "عمر": False}


def test_the_examples_are_read_when_the_card_is_shown(mem):
    """``render_examples`` reads each reference now, around its form; a row
    that no longer holds the form gives nothing."""
    from kazma_core.memory.forget_by_text import render_examples

    named, other = _two_memories("عمر جاء أمس مع الكابتن.", "توفي بعمر ثمانين في المستشفى.")
    note = forget.forget_mentions_note({"text": "عمر"}, tenant_id="default")
    shown = render_examples(note, tenant_id="default")
    assert shown == {"عمر": ["عمر جاء أمس مع الكابتن."], "بعمر": ["توفي بعمر ثمانين في المستشفى."]}
    forget.forget_episode(other, tenant_id="default", by="user")
    assert render_examples(note, tenant_id="default") == {"عمر": ["عمر جاء أمس مع الكابتن."]}


def test_a_chosen_form_the_memory_no_longer_holds_is_listed(mem):
    _two_memories("عمر جاء أمس.", "x")
    note = forget.forget_mentions_note({"text": "عمر", "forms": ["عمر", "وعمر"]}, tenant_id="default")
    forms = {f["form"]: f for f in note["forms"]}
    assert forms["وعمر"]["chosen"] and forms["وعمر"]["count"] == 0
    from kazma_core.safety.card_notes import note_lines

    assert "✓ وعمر — none now" in note_lines([note], "en")[0]


def test_every_form_shows_three_examples_from_three_memories(mem):
    """No list says which forms are other words: each form, the exact one
    included, shows up to three examples, each from another memory, so the
    person sees "بشكل كامل" for "أمل" and "I will go" for "will" before
    approving."""
    from kazma_core.memory.forget_by_text import render_examples

    for i in range(4):
        _two_memories(f"أمل جات يوم {i}.", f"خلصته بشكل كامل يوم {i}.")
    note = forget.forget_mentions_note({"text": "أمل"}, tenant_id="default")
    forms = {f["form"]: f for f in note["forms"]}
    for key in ("أمل", "كامل"):
        refs = forms[key]["refs"]
        assert forms[key]["count"] == 4 and len(refs) == 3 and len({r[1] for r in refs}) == 3, key
    shown = render_examples(note, tenant_id="default")
    assert len(shown["أمل"]) == 3 and all("أمل جات" in line for line in shown["أمل"])
    assert len(shown["كامل"]) == 3 and all("بشكل كامل" in line for line in shown["كامل"])
    assert all("common" not in f for f in note["forms"])


@pytest.mark.parametrize("lang", ["en", "ar", ""])
def test_a_card_with_many_forms_fits_a_chat_app(mem, lang):
    """Twelve forms at most, the rest counted; a chat app's card stays inside
    Discord's 2,000 characters in either language and in both."""
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt

    for i in range(20):
        _two_memories(f"Omar{i} and omar_{i}x came.", "x")
    note = forget.forget_mentions_note({"text": "Omar"}, tenant_id="default")
    assert len(note["forms"]) == 12 and note["more"] > 0
    card = {"tool": "memory_forget_mentions", "args": {"text": "Omar"}, "interrupt_id": "g1",
            "card_notes": [note], "card_lang": lang}
    text = _build_approval_prompt(card, "t", platform="discord")["text"]
    assert len(text) < 2000, len(text)
    assert ("صيغ لم تُذكر هنا" if lang == "ar" else "Forms not listed here") in text


def _many_chosen(n: int) -> list[str]:
    """*n* memories, each holding its own form of "Omar" ("Omar0", ...):
    chosen, every one."""
    forms = [f"Omar{i}" for i in range(n)]
    for form in forms:
        _two_memories(f"I wrote to {form} today.", "x")
    return forms


def test_every_chosen_form_is_listed_and_more_counts_kept_forms_only(mem):
    """The review's High: 14 chosen forms were listed as 12 and "2 not listed",
    and all 14 forgotten under the approved fingerprint."""
    chosen = _many_chosen(14)
    _two_memories("I wrote to @omar_1 and @omar_2.", "x")
    note = forget.forget_mentions_note({"text": "Omar", "forms": chosen}, tenant_id="default")
    listed = [f["form"] for f in note["forms"] if f["chosen"]]
    assert sorted(listed) == sorted(chosen) and note["total"] == 14
    kept = [f for f in note["forms"] if not f["chosen"]]
    assert note["more"] == 2 - len(kept) and all(f["form"].startswith("@") for f in kept)


@pytest.mark.parametrize("platform", ["telegram", "discord", "slack", "whatsapp"])
@pytest.mark.parametrize("lang", ["en", "ar", ""])
def test_a_chat_app_refuses_a_card_it_cannot_show_whole(mem, platform, lang):
    """Every chosen form on the card, or no approval there: the card says
    there are too many forms to show, offers no approve, and an approve typed
    anyway is refused; the web card lists every one."""
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt

    chosen = _many_chosen(40)
    note = forget.forget_mentions_note({"text": "Omar", "forms": chosen}, tenant_id="default")
    card = {"tool": "memory_forget_mentions", "args": {"text": "Omar"}, "interrupt_id": "g1",
            "card_notes": [note], "card_lang": lang}
    out = _build_approval_prompt(card, "t", platform=platform)
    too_many = {"en": "Too many forms to show here", "ar": "الصيغ أكثر مما تتسع له"}
    for code in (["en", "ar"] if not lang else [lang]):
        assert too_many[code] in out["text"], code
    assert "hitl approve" not in out["text"]
    # Control: a card that holds its chosen forms takes the approval.
    few = forget.forget_mentions_note({"text": "Omar", "forms": chosen[:3]}, tenant_id="default")
    assert "hitl approve" in _build_approval_prompt({**card, "card_notes": [few]}, "t", platform=platform)["text"]


def test_an_approve_typed_on_a_card_too_big_for_the_chat_app_is_refused(mem):
    from kazma_gateway.agent_handler.hitl import _forget_card_refusal

    chosen = _many_chosen(40)
    card = {"card_lang": "en", "card_notes": [forget.forget_mentions_note(
        {"text": "Omar", "forms": chosen}, tenant_id="default")]}
    assert "Too many forms" in _forget_card_refusal(card)
    few = {**card, "card_notes": [forget.forget_mentions_note({"text": "Omar", "forms": chosen[:3]},
                                                             tenant_id="default")]}
    assert _forget_card_refusal(few) == ""


@pytest.mark.parametrize("platform", ["telegram", "discord", "slack"])
@pytest.mark.parametrize("lang", ["en", "ar"])
def test_each_chat_apps_card_lists_every_form_and_no_example(mem, platform, lang):
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt

    _two_memories("عمر جاء أمس مع الكابتن.", "توفي بعمر ثمانين.")
    note = forget.forget_mentions_note({"text": "عمر"}, tenant_id="default")
    card = {"tool": "memory_forget_mentions", "args": {"text": "عمر"}, "interrupt_id": "g1",
            "card_notes": [note], "card_lang": lang}
    text = _build_approval_prompt(card, "t", platform=platform)["text"]
    assert "✓ عمر — 1" in text and "○ بعمر — 1" in text
    assert "الكابتن" not in text and "ثمانين" not in text
    # A memory forgotten takes its message's facts: the card says so.
    assert ("takes with it the facts" if lang == "en" else "الحقائق التي تعلّمتها") in text
    assert ("deny, and tell Kazma which forms" if lang == "en" else "أي الصيغ يُنسى") in text


def test_a_form_in_an_id_shows_the_needles_words_alone(mem):
    """A chat app's card names a form found in an id by what can be read of
    it -- the needle's words, the rest as "…" -- and its salted key; never
    the id's other words (the recheck's Low)."""
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.mention_match import id_key
    from kazma_core.safety.card_notes import note_lines

    mutate_belief(mem.db, "omar_khaled", "lives_in", "Doha", predicate_type="functional",
                  extraction_method="user_stated", source_session="c1", source_turn=1)
    mem.db.commit()
    note = forget.forget_mentions_note({"text": "Omar"}, tenant_id="default")
    [form] = [f for f in note["forms"] if f["form"].startswith("#")]
    assert form["form"] == id_key("omar_khaled", "default") and form["shown"] == "omar_…"
    assert id_key("omar_khaled", "default") != id_key("omar_khaled", "another-space")
    [line] = note_lines([note], "en")
    assert "omar_… (#" in line and "khaled" not in line and "khaled" not in json.dumps(note)


def test_an_exact_forms_examples_show_its_other_uses(mem):
    """"علي" is the name, and "اتصل علي" (he called me) is the same letters:
    the exact form's examples are picked from different neighbouring words,
    so the other use shows when memory holds one."""
    from kazma_core.memory.forget_by_text import render_examples

    for day in range(3):
        _two_memories(f"علي جاء يوم {day}.", "x")
    _two_memories("اتصل علي أمس.", "x")
    note = forget.forget_mentions_note({"text": "علي"}, tenant_id="default")
    shown = render_examples(note, tenant_id="default")["علي"]
    assert len(shown) == 3 and any(line.startswith("اتصل علي") for line in shown), shown


def test_a_count_is_what_a_kept_form_alone_adds(mem):
    """A kept form's count leaves out the memories a chosen form takes anyway."""
    _two_memories("عمر وعمر جاؤوا.", "وعمر جاء.")
    note = forget.forget_mentions_note({"text": "عمر"}, tenant_id="default")
    forms = {f["form"]: f["count"] for f in note["forms"]}
    assert forms == {"عمر": 1, "وعمر": 1}, forms


def test_examples_render_when_the_exact_form_reaches_nothing(mem):
    from kazma_ui.routes_direct.misc import _with_forget_examples

    _two_memories("توفي بعمر ثمانين.", "x")
    note = forget.forget_mentions_note({"text": "عمر"}, tenant_id="default")
    assert note["code"] == "forget_mentions_none"
    [item] = _with_forget_examples([{"thread_id": "t", "card_notes": [note]}])
    assert item["card_notes"][0]["examples"] == {"بعمر": ["توفي بعمر ثمانين."]}


def test_examples_are_read_in_the_cards_space_for_its_asker_alone(mem, monkeypatch):
    """The card's space, never the viewer's; once Spaces is enforced, the
    card's asker alone sees them (an approver in the space saw the asker's
    excerpts; one in another space saw none and approved blind)."""
    from kazma_core.memory import forget_by_text
    from kazma_core.spaces import scope
    from kazma_ui.routes_direct import misc

    _two_memories("عمر جاء أمس.", "x")
    note = forget.forget_mentions_note({"text": "عمر"}, tenant_id="default")
    read_in = []
    real = forget_by_text.render_examples
    monkeypatch.setattr(forget_by_text, "render_examples",
                        lambda n, tenant_id: read_in.append(tenant_id) or real(n, tenant_id=tenant_id))
    monkeypatch.setattr(scope, "spaces_enforced", lambda: True)
    monkeypatch.setattr(scope, "bound_asker", lambda: "acc_asker")
    item = {"thread_id": "t", "card_notes": [note], "asker": "acc_asker", "tenant_id": "default"}
    [mine] = misc._with_forget_examples([item])
    assert mine["card_notes"][0]["examples"] == {"عمر": ["عمر جاء أمس."]} and read_in == ["default"]
    [theirs] = misc._with_forget_examples([{**item, "asker": "acc_other"}])
    assert "examples" not in theirs["card_notes"][0] and read_in == ["default"]


def test_the_pending_list_renders_the_examples(mem):
    from kazma_ui.routes_direct.misc import _with_forget_examples

    _two_memories("عمر جاء أمس مع الكابتن.", "x")
    note = forget.forget_mentions_note({"text": "عمر"}, tenant_id="default")
    [item] = _with_forget_examples([{"thread_id": "t", "card_notes": [note]}])
    assert item["card_notes"][0]["examples"] == {"عمر": ["عمر جاء أمس مع الكابتن."]}
    assert "examples" not in note  # the stored card is not changed


def test_a_shared_space_members_forget_reaches_their_own_memories(mem, monkeypatch):
    """In a shared space someone who does not own it forgets their own
    messages alone (N32), and the card says so."""
    from kazma_core.memory import forget_by_text
    from kazma_core.memory.dual_write import mirror_episode

    mine = mirror_episode(session_id="s1", turn_number=1, user_text="I met Omar.", assistant_text="Noted.")
    theirs = mirror_episode(session_id="s2", turn_number=1, user_text="I saw Omar.", assistant_text="Noted.")
    for eid, who in ((mine, "acc_me"), (theirs, "acc_them")):
        mem.db.execute("UPDATE episodes SET metadata_json = ? WHERE id = ?", (json.dumps({"said_by": who}), eid))
    mem.db.commit()
    monkeypatch.setattr(forget_by_text, "_own_account", lambda tenant: "acc_me")
    note = forget.forget_mentions_note({"text": "Omar"}, tenant_id="default")
    assert note["own_only"] and note["total"] == 1
    from kazma_core.safety.card_notes import note_lines

    assert "only your own messages" in note_lines([note], "en")[0]
    assert forget.forget_mentions("Omar", tenant_id="default")["memories_forgotten"] == [mine]
    assert _tier(mem, theirs) != forget.FORGOTTEN_TIER


def test_who_may_forget_what_in_a_shared_space(monkeypatch):
    """The owner and every personal space: everything; a member: their own."""
    from kazma_core.memory import forget_by_text, speakers
    from kazma_core.spaces import identity, scope

    monkeypatch.setattr(scope, "bound_asker", lambda: "acc_me")
    monkeypatch.setattr(speakers, "room", lambda space: speakers.Room(space=space, shared=space == "shared"))
    monkeypatch.setattr(identity, "owns_space", lambda account, space: account == "acc_owner")
    assert forget_by_text._own_account("personal") is None
    assert forget_by_text._own_account("shared") == "acc_me"
    monkeypatch.setattr(scope, "bound_asker", lambda: "acc_owner")
    assert forget_by_text._own_account("shared") is None


# -- What was approved is what runs (H4) ------------------------------------


def test_a_forget_refuses_when_memory_changed_since_its_card(mem):
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect
    from kazma_core.memory.dual_write import mirror_episode

    first, _ = _two_memories("عمر جاء أمس.", "x")
    shown = forget.forget_mentions_note({"text": "عمر"}, tenant_id="default")["fp"]
    later = mirror_episode(session_id="w3", turn_number=1, user_text="عمر رجع.", assistant_text="Noted.")
    with pytest.raises(RefusedBeforeEffect):
        forget.forget_mentions("عمر", tenant_id="default", approved=shown)
    assert _tier(mem, first) != forget.FORGOTTEN_TIER and _tier(mem, later) != forget.FORGOTTEN_TIER
    fresh = forget.forget_mentions_note({"text": "عمر"}, tenant_id="default")["fp"]
    out = forget.forget_mentions("عمر", tenant_id="default", approved=fresh)
    assert sorted(out["memories_forgotten"]) == sorted([first, later])


def test_the_tool_forgets_nothing_without_an_approved_card(mem):
    """The fingerprint is set by the chat graph for the approved call, never
    a model argument: a call without it forgets nothing."""
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect

    named, _ = _two_memories("عمر جاء أمس.", "x")
    tool = _forget_tool()
    with pytest.raises(RefusedBeforeEffect):
        tool("عمر")
    assert _tier(mem, named) != forget.FORGOTTEN_TIER
    token = forget.APPROVED_FORGET.set(forget.forget_mentions_note({"text": "عمر"}, tenant_id="default")["fp"])
    try:
        assert json.loads(tool("عمر"))["memories_forgotten"] == [named]
    finally:
        forget.APPROVED_FORGET.reset(token)


def _forget_tool():
    """The tool's body (``tool_builtins.memory._forget_mentions``), run in this thread."""
    import asyncio

    from kazma_core.agent.tool_builtins.memory import register_memory_tools

    class _Registry:
        def __init__(self):
            self.tools = {}

        def register(self, **_kw):
            def wrap(fn):
                self.tools[fn.__name__] = fn
                return fn
            return wrap

    registry = _Registry()
    register_memory_tools(registry)
    return lambda text, forms=None: asyncio.run(registry.tools["memory_forget_mentions"](text, forms))


def test_the_resume_carries_the_cards_fingerprint_never_the_answers():
    from kazma_core.safety.commitment.resume import build_resume_command

    card = {"kind": "security", "forget_fp": {"c1": "fp:shown"}}
    shown = build_resume_command(card, approved=True, shown_forget={"c1": "fp:shown"},
                                 extra={"forget_fp": {"c1": "fp:forged"}})
    assert shown.resume["forget_fp"] == {"c1": "fp:shown"}
    # A surface that did not show the card's forms carries none: the graph asks again.
    for unseen in (None, {}, {"c1": "fp:forged"}):
        assert "forget_fp" not in build_resume_command(card, approved=True, shown_forget=unseen,
                                                       extra={"forget_fp": {"c1": "fp:forged"}}).resume
    assert "forget_fp" not in build_resume_command(card, approved=False, shown_forget={"c1": "fp:shown"}).resume
    assert "forget_fp" not in build_resume_command({"kind": "security"}, approved=True,
                                                   extra={"forget_fp": {"c1": "fp:forged"}}).resume


class _AskedError(Exception):
    pass


async def _resume_worker(monkeypatch, answers: list[dict]) -> tuple[list[dict], list[str | None]]:
    """``tool_worker_node`` over one forget by text, with ``interrupt``
    answering *answers* in turn (then raising, as a new pause does); returns
    the cards and the fingerprint each run of the tool saw."""
    import langgraph.types as lg_types
    from kazma_core.agent.graph_tool_worker import tool_worker_node
    from kazma_core.agent.state import PendingToolCall

    cards: list[dict] = []
    queue = list(answers)

    def interrupt(payload):
        cards.append(payload)
        if not queue:
            raise _AskedError
        return queue.pop(0)

    class _Exec:
        def __init__(self):
            self.saw: list[str | None] = []

        async def execute(self, name, args):
            self.saw.append(forget.APPROVED_FORGET.get())
            return {"content": "ok", "is_error": False}

    class _Tracer:
        def trace_tool_execution(self, **kwargs):
            pass

    monkeypatch.setattr(lg_types, "interrupt", interrupt)
    executor = _Exec()
    state = {
        "thread_id": "t-forget",
        "messages": [{"role": "assistant", "content": "", "tool_calls": [{
            "id": "c1", "type": "function", "function": {"name": "memory_forget_mentions", "arguments": "{}"}}]}],
        "tool_calls_pending": [PendingToolCall(id="c1", name="memory_forget_mentions", arguments={"text": "عمر"})],
        "tool_calls_done": [], "tool_results": {}, "consecutive_tool_failures": 0,
    }
    try:
        await tool_worker_node(state, tool_executor=executor, tracer=_Tracer(), hitl_config={"enabled": True})
    except _AskedError:
        pass
    return cards, executor.saw


@pytest.mark.asyncio
async def test_a_changed_memory_asks_again_before_the_forget_runs(mem, monkeypatch):
    _two_memories("عمر جاء أمس.", "x")
    fresh = forget.forget_mentions_note({"text": "عمر"}, tenant_id="default")["fp"]
    stale = {"approved": True, "forget_fp": {"c1": "fp:000000000000000000000000"}}
    cards, saw = await _resume_worker(monkeypatch, [stale])
    assert len(cards) == 2 and saw == []  # the card again; nothing ran
    assert cards[1]["forget_fp"] == {"c1": fresh} and list(cards[1])[2] == "forget_fp"
    cards, saw = await _resume_worker(monkeypatch, [stale, {"approved": True, "forget_fp": {"c1": fresh}}])
    assert len(cards) == 2 and saw == [fresh]  # approved as it is now: it runs, with that fingerprint


@pytest.mark.asyncio
async def test_negative_control_without_the_check_a_stale_approval_runs(mem, monkeypatch):
    from kazma_core.agent import graph_tool_worker

    _two_memories("عمر جاء أمس.", "x")
    monkeypatch.setattr(graph_tool_worker, "_forget_changed", lambda approval, fps: False)
    stale = {"approved": True, "forget_fp": {"c1": "fp:000000000000000000000000"}}
    cards, saw = await _resume_worker(monkeypatch, [stale])
    assert len(cards) == 1 and saw == ["fp:000000000000000000000000"]


def _forget_graph():
    """The chat graph with a model that asks to forget "عمر" once."""
    from langgraph.checkpoint.memory import InMemorySaver

    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.tool_registry import LocalToolRegistry
    from kazma_core.authority import create_authority
    from kazma_core.cost_breaker import create_cost_breaker
    from kazma_core.llm_provider import LLMResponse, ToolCall
    from kazma_core.tracing import KazmaTracer

    class AsksToForget:
        calls = 0

        async def chat(self, *, messages, tools=None, model=None, **kwargs):
            AsksToForget.calls += 1
            if AsksToForget.calls == 1:
                return LLMResponse(content="", tool_calls=[ToolCall(
                    id="call-f", name="memory_forget_mentions", arguments={"text": "عمر"})],
                    finish_reason="tool_calls", model="stub", usage={"total_tokens": 1}, cost_usd=0.0)
            return LLMResponse(content="Done.", tool_calls=[], finish_reason="stop", model="stub",
                               usage={"total_tokens": 1}, cost_usd=0.0)

    registry = LocalToolRegistry(include_builtins=True)
    return build_supervisor_graph(
        llm=AsksToForget(), system_prompt="base", tool_definitions=registry.get_tool_definitions(),
        tool_executor=registry, cost_breaker=create_cost_breaker(),
        authority=create_authority(model="test", window=128000), tracer=KazmaTracer(backend="console"),
        checkpointer=InMemorySaver(), hitl_config={"enabled": True},
    )


@pytest.fixture()
def gates(tmp_path, monkeypatch):
    from kazma_core.safety import hitl_gates
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch, llm=False)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    hitl_gates.set_db_path_for_tests(str(tmp_path / "hitl_gates.db"))
    yield hitl_gates
    hitl_gates.set_db_path_for_tests(None)


async def _paused(graph, config) -> dict:
    """The card the graph waits on, registered as every surface registers it."""
    from kazma_ui.hitl_gate_bridge import gate_pending_from_payload

    snap = await graph.aget_state(config)
    [intr] = [i for t in snap.tasks or () for i in getattr(t, "interrupts", ()) or ()]
    card = {**intr.value, "interrupt_id": intr.id, "thread_id": config["configurable"]["thread_id"]}
    await gate_pending_from_payload(card, tenant_id="default")
    return card


async def _approve(gates, graph, card: dict, config: dict) -> None:
    """Approve *card* as the approve routes do: claim its gate, mark it
    resuming, resume the graph keyed by its interrupt."""
    from kazma_core.safety.commitment.resume import build_resume_command

    gates.claim_gate(card["interrupt_id"], "approve", "web:test")
    gates.mark_resuming(card["interrupt_id"])
    # The surface showed the card's forms (card_notes.forget_shown).
    await graph.ainvoke(build_resume_command(card, approved=True, interrupt_id=card["interrupt_id"],
                                             shown_forget=card["forget_fp"]), config)


@pytest.mark.asyncio
async def test_a_changed_memory_asks_again_through_the_graph_and_its_gates(mem, gates):
    """The real graph: card one is registered and approved; memory changed
    in between, so the resume pauses on card two (its own interrupt, its own
    gate row, the new fingerprint); approving that one forgets both."""
    from kazma_core.memory.dual_write import mirror_episode

    first, _ = _two_memories("عمر جاء أمس.", "x")
    graph = _forget_graph()
    config = {"configurable": {"thread_id": "t-forget-real"}}
    await graph.ainvoke({"messages": [{"role": "user", "content": "انسَ كل شي عن عمر"}]}, config)
    card1 = await _paused(graph, config)
    later = mirror_episode(session_id="w9", turn_number=1, user_text="عمر رجع.", assistant_text="Noted.")
    await _approve(gates, graph, card1, config)
    card2 = await _paused(graph, config)
    assert card2["interrupt_id"] != card1["interrupt_id"]
    assert card2["forget_fp"] != card1["forget_fp"]
    assert _tier(mem, first) != forget.FORGOTTEN_TIER  # nothing ran on the stale card
    rows = {g.gate_id: g.payload() for g in gates.live_gates("t-forget-real")}
    assert card2["interrupt_id"] in rows and rows[card2["interrupt_id"]]["forget_fp"] == card2["forget_fp"]
    await _approve(gates, graph, card2, config)
    assert _tier(mem, first) == forget.FORGOTTEN_TIER and _tier(mem, later) == forget.FORGOTTEN_TIER


@pytest.mark.asyncio
async def test_negative_control_without_the_second_card_the_tool_still_refuses(mem, gates, monkeypatch):
    """Without the asking again, the stale approval reaches the tool, whose
    own check forgets nothing (the second line)."""
    from kazma_core.agent import graph_tool_worker
    from kazma_core.memory.dual_write import mirror_episode

    monkeypatch.setattr(graph_tool_worker, "_forget_changed", lambda approval, fps: False)
    first, _ = _two_memories("عمر جاء أمس.", "x")
    graph = _forget_graph()
    config = {"configurable": {"thread_id": "t-forget-ctl"}}
    await graph.ainvoke({"messages": [{"role": "user", "content": "انسَ كل شي عن عمر"}]}, config)
    card1 = await _paused(graph, config)
    mirror_episode(session_id="w9", turn_number=1, user_text="عمر رجع.", assistant_text="Noted.")
    await _approve(gates, graph, card1, config)
    snap = await graph.aget_state(config)
    assert not [i for t in snap.tasks or () for i in getattr(t, "interrupts", ()) or ()]  # no second card
    assert _tier(mem, first) != forget.FORGOTTEN_TIER
    said = [m for m in snap.values["messages"] if isinstance(m, dict) and m.get("role") == "tool"]
    assert any("memory changed since the approval card" in str(m.get("content")) for m in said), said


# -- One scan, every column read, nothing written to read --------------------


def test_every_column_of_a_row_is_read(mem):
    """A fact whose subject holds one form and whose value another: both are
    on the card (SQLite's OR stopped at the first column that matched, and
    the later form was never seen -- the review's M1)."""
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.forget_by_text import scan
    from kazma_core.memory.mention_match import Needle

    mutate_belief(mem.db, "omar", "friend_of", "وعمر الثاني", predicate_type="state",
                  extraction_method="user_stated", source_session="c1", source_turn=1)
    mem.db.commit()
    needle = Needle.of("Omar")
    found = scan(needle, tenant="default", conn=mem.db)
    keys = {h.form.key for h in found.hits if h.store == "facts"}
    assert keys == {"Omar", "وعمر"}, keys
    first_match = set()
    for column in ("subject", "predicate", "object"):  # the old first-match read, inline
        hits = [h for h in found.hits if h.store == "facts" and h.column == column]
        if hits:
            first_match = {h.form.key for h in hits}
            break
    assert first_match == {"Omar"}  # control: the first column alone misses "وعمر"


def test_the_card_reads_memory_once_and_writes_nothing(mem, monkeypatch):
    """One scan for every form (each form was read again, the lesson lock
    taken each time), and the lessons are read without the legacy migration
    (a write on a read path)."""
    from kazma_core.memory import forget_by_text
    from kazma_core.skills import self_improvement

    for said in ("عمر جاء.", "وعمر جاء.", "بعمر ثمانين.", "العمر طويل."):
        _two_memories(said, "x")
    calls = []
    real = forget_by_text.scan
    monkeypatch.setattr(forget_by_text, "scan", lambda *a, **k: calls.append(1) or real(*a, **k))

    def no_write():
        raise AssertionError("the card wrote: the legacy migration ran")

    monkeypatch.setattr(self_improvement, "_migrate_legacy_evolution_if_present", no_write)
    note = forget.forget_mentions_note({"text": "عمر"}, tenant_id="default")
    assert len(note["forms"]) == 4 and calls == [1]
    with pytest.raises(AssertionError, match="legacy migration"):  # control: the write path migrates
        self_improvement.forget_lessons(["x"], tenant_id="default")


# -- The gates: forget never reads with the search fold ---------------------

#: What reads a forget by text: its matcher, its scan and card, and the
#: functions that forget by them.
FORGET_READERS = {
    "kazma-core/kazma_core/memory/mention_match.py": None,  # the whole module
    "kazma-core/kazma_core/memory/forget_by_text.py": None,
    "kazma-core/kazma_core/memory/forget.py": {"forget_mentions", "mentions_inventory", "forget_mentions_note",
                                               "mention_too_short", "_turn_text", "fact_kept_out", "_keep_outs"},
    "kazma-core/kazma_core/memory/name_alphabets.py": {"_written", "_forget_arabic_words", "forget_spellings",
                                                       "forget_same_name"},
    "kazma-core/kazma_core/skills/self_improvement.py": {"lesson_items", "forget_lessons"},
}
#: The search side's reading of words: the fold and what is built on it.
SEARCH_FOLD = {"fold_for_search", "query_terms", "proclitic", "content_terms", "normalised_word", "without_prefix",
               "same_name", "same_spelling", "in_arabic", "is_a_name", "_names", "_arabic_words"}


def _search_fold_reads(source: str, names: set[str] | None) -> list[str]:
    import ast

    tree = ast.parse(source)
    nodes = [tree] if names is None else [n for n in ast.walk(tree) if isinstance(
        n, (ast.FunctionDef, ast.ClassDef)) and n.name in names]
    found = []
    for node in nodes:
        for sub in ast.walk(node):
            name = (sub.id if isinstance(sub, ast.Name) else sub.attr if isinstance(sub, ast.Attribute)
                    else sub.module if isinstance(sub, ast.ImportFrom) else None)
            if isinstance(sub, ast.ImportFrom):
                found += [f"{sub.module}.{a.name}" for a in sub.names if a.name in SEARCH_FOLD or "query_terms" in (sub.module or "")]
            elif name in SEARCH_FOLD:
                found.append(name)
    return found


def test_forget_never_reads_with_the_search_fold():
    """The search fold joins ى/ي and ة/ه and is built to find more; a
    forget deletes. Its readers use ``mention_match``'s folds alone."""
    found = {rel: hits for rel, names in FORGET_READERS.items()
             if (hits := _search_fold_reads((REPO / rel).read_text(encoding="utf-8"), names))}
    assert not found, f"a forget reads with the search fold: {found}"
    import ast

    for rel, names in FORGET_READERS.items():
        if not names:
            continue
        defined = {n.name for n in ast.walk(ast.parse((REPO / rel).read_text(encoding="utf-8")))
                   if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        assert names <= defined, f"{rel}: a reader is gone or renamed: {names - defined}"


@pytest.mark.parametrize("planted", [
    "from kazma_core.documents.arabic import fold_for_search\nx = fold_for_search(text)\n",
    "def f(t):\n    from kazma_core.memory.query_terms import proclitic\n    return proclitic(t)\n",
    "import kazma_core.memory.query_terms as qt\nx = qt.content_terms(text)\n",
    "from kazma_core.memory.name_alphabets import same_name\nx = same_name(a, b)\n",
])
def test_negative_control_the_gate_sees_the_search_fold(planted):
    assert _search_fold_reads(planted, None)


def _search_fold_modules() -> list[str]:
    """Every module of the product that names the search fold, from source."""
    found = []
    for path in sorted((REPO / "kazma-core" / "kazma_core").rglob("*.py")):
        if "fold_for_search" in path.read_text(encoding="utf-8", errors="replace"):
            rel = path.relative_to(REPO / "kazma-core").with_suffix("")
            found.append(".".join(rel.parts).removesuffix(".__init__"))
    return found


def _fold_raises(monkeypatch) -> None:
    """The search fold raises wherever a module holds it (the review's M3:
    ``same_name`` read "هدي" as huda and "رحمه" as rahma through it); every
    cache of the name table is emptied first, so a cached answer hides
    nothing."""
    import importlib

    from kazma_core.memory import name_alphabets

    def refuse(*_a, **_k):
        raise AssertionError("a forget by text read the search fold")

    modules = _search_fold_modules()
    assert "kazma_core.documents.arabic" in modules and len(modules) > 5, modules
    for name in modules:
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue
        if hasattr(module, "fold_for_search"):
            monkeypatch.setattr(module, "fold_for_search", refuse)
    for cached in (name_alphabets._names, name_alphabets._written, name_alphabets.in_arabic,
                   name_alphabets._arabic_words):
        cached.cache_clear()


def test_a_forget_by_text_never_calls_the_search_fold(mem):
    """Behavioural: with the fold raising, the card and the forget run, the
    name in the other alphabet included (which went through it)."""
    from kazma_core.memory.belief_mutation import mutate_belief

    _two_memories("هدى جات. I met Huda.", "هذا هدي النبي.")
    for subject in ("huda", "هدي", "rahma", "رحمه"):
        mutate_belief(mem.db, subject, "lives_in", "Doha", predicate_type="functional",
                      extraction_method="user_stated", source_session="c1", source_turn=1)
    mem.db.commit()
    import pytest as _pytest

    mp = _pytest.MonkeyPatch()
    try:
        _fold_raises(mp)
        note = forget.forget_mentions_note({"text": "هدى"}, tenant_id="default")
        from kazma_core.memory.mention_match import id_key

        forms = {f["form"]: f["kind"] for f in note["forms"]}
        assert forms.get(id_key("huda", "default")) == "other alphabet"
        assert forms.get(id_key("هدي", "default")) == "spelling"
        assert forget.forget_mentions_note({"text": "رحمة"}, tenant_id="default")["code"] == "forget_mentions_none"
        out = forget.forget_mentions("هدى", tenant_id="default")
        assert out["ok"] and out["facts_invalidated"] == []
    finally:
        mp.undo()


def test_negative_control_a_reader_of_the_search_fold_is_caught(mem, monkeypatch):
    from kazma_core.memory import name_alphabets
    from kazma_core.memory.belief_mutation import mutate_belief

    mutate_belief(mem.db, "huda", "lives_in", "Doha", predicate_type="functional",
                  extraction_method="user_stated", source_session="c1", source_turn=1)
    mem.db.commit()
    monkeypatch.setattr(name_alphabets, "forget_same_name", name_alphabets.same_name)  # the old reading
    _fold_raises(monkeypatch)
    with pytest.raises(AssertionError, match="search fold"):
        forget.forget_mentions_note({"text": "هدى"}, tenant_id="default")


def test_the_web_card_never_reads_a_replacement_pattern():
    """chat.js puts content into a card with a function replacer: a string
    replacement reads "$&" and "$'" inside it (the review's nit)."""
    import re

    source = (REPO / "kazma-ui/kazma_ui/static/js/chat.js").read_text(encoding="utf-8")
    start = source.index("function _hitlCardNoteHtml(")
    body = source[start:source.index("function _hitlFillForgetExamples(", start)]
    string_replacer = re.compile(r"\.replace\(mark(?: \+ mark)?,\s*'")
    assert not string_replacer.search(body)
    assert string_replacer.search(".replace(mark, '<bdi>' + escapeHtml(x) + '</bdi>')")  # control
