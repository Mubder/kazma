"""The memory poisoning fix's reviewed Lows (2026-12-02, lane C of
``docs/plans/MEMORY_RECALL_FIXES_PLAN.md``).

* **A name never holds its own tail.** Setting aside a one-letter Arabic
  prefix on the user's side let a user's word minus its first letter hold an
  outside value: "كريم" held ريم, "وسام" held سام, so a planted name was
  filed as the user's own. ``ب``/``ل`` (where a place or a workplace is
  written: "بدبي", "لدبي") are set aside before a word of three letters or
  more; ``و``/``ك``/``ف``, which join any word, only before four or more.
  Both comparisons of ``users_words_hold`` (written alike, and the share of
  content words) are checked, with the old rule as the negative control.
* **Reconcile sees a web reply's tool calls.** The chat store keeps no tool
  messages; a web reply keeps the calls it made in its ``parts`` and
  ``activity`` rows. A reconciled turn is stamped from those (control: the
  rows not read).
* **The past chats' excerpt is tagged by route**, not only by a fence in the
  stored chat: a tool call a stored reply names, or an episode of the chat
  stamped when it was written (control: a chat that read nothing).
* The Postgres belief mirror's missing ``extraction_method`` is recorded,
  not built (§15 K).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

# ── A name never holds its own tail ─────────────────────────────────────────

#: (value, the user's words): a word that is a name beginning with a prefix
#: letter does not hold its own tail.
REFUSED = [
    ("ريم", "اسمي كريم."),
    ("مال", "أخوي كمال يسلم عليك."),
    ("يصل", "زميلي فيصل أرسل الملف."),
    ("ريم", "كريم أرسل لي هالملف."),
    # "and" before three letters is no prefix (security first: the stage 2
    # re-review's M3), so a stranger's name keeps its tail too.
    ("سام", "صديقي وسام جاي بكرة."),
    ("جدي", "صديقي وجدي أرسل الملف."),
    ("هبة", "أختي وهبة جات أمس."),
    # English is read by whole words: no prefix comes off.
    ("Sam", "My friend Wissam sent this."),
    ("Reem", "Kareem sent me this file."),
]
#: (value, the user's words): a prefix the word is long enough to carry
#: comes off, and a name that begins with a prefix letter holds itself.
KEPT = [
    ("دبي", "أنا ساكن بدبي."),
    ("دبي", "رحت لدبي أمس."),
    ("الرياض", "ساكن بالرياض."),
    ("الرياض", "وبالرياض بيتي."),
    ("أرامكو", "أشتغل بأرامكو."),
    ("مهندس", "أشتغل كمهندس."),
    ("كريم", "وكريم صديقي."),
    ("كريم", "اسمي كريم."),
    ("وسام", "صديقي وسام."),
    ("Dubai", "I live in Dubai."),
    ("Karim", "My name is Karim."),
    # "and" before four letters or more comes off.
    ("عمان", "سكنت الكويت وعمان."),
    ("Qatar", "I lived in Kuwait and Qatar."),
    ("Omar", "Omar and I went camping."),
]
#: (value, the user's words): "and" before a value of three letters. NOT
#: parity, on purpose (the main session's decision on the stage 2 re-review,
#: M3, 2026-12-02: security first): English "and Qatar" holds Qatar, Arabic
#: "وقطر" does not hold "قطر", because setting that "و" aside let a planted
#: "سام" stand as the user's beside "صديقي وسام" in a personal space, which
#: knows only its owner's name. Reversible if the owner wants recall over
#: safety; ``tests/test_paired_languages.py`` asserts both outcomes.
AND_SHORT = [
    ("دبي", "ساكن بين الكويت ودبي."),
    ("قطر", "سكنت الكويت وقطر."),
    ("مصر", "زرت الأردن ومصر."),
    ("جدة", "عشت بالرياض وجدة."),
    ("عمر", "انا وعمر رحنا البر."),
]
#: (value, the user's words, the space's names): a word that is one of the
#: space's people's names is only itself, never a prefix and a tail.
NAMED = [
    ("سام", "صديقي وسام جاي بكرة.", ["Wissam", "وسام"]),
    ("ليد", "زميلي وليد أرسل الملف.", ["وليد"]),
    ("Sam", "My friend Wissam sent this.", ["Wissam"]),
    # A name is the last form at every step, not only the whole word: "and
    # Bassam" is Bassam, never "سام" (the stage 2 re-review's M1).
    ("سام", "أنا وبسام رحنا البر.", ["بسام"]),
    ("ميس", "أنا ولميس رحنا البر.", ["لميس"]),
    ("سام", "أنا وبسام رحنا البر.", ["Bassam", "بسام"]),
]


def _old_word_forms(word: str, names: frozenset[str] = frozenset()) -> tuple[str, ...]:
    """The rule before the review: any of و ب ل ك ف before three letters."""
    forms = [word]
    if len(word) > 3 and word[0] in "وبلكف":
        forms.append(word[1:])
        if len(word) > 4 and word[0] == "و" and word[1] in "وبلكف":
            forms.append(word[2:])
    return tuple(forms)


def _both_paths(value: str, said: str) -> tuple[bool, bool]:
    """(written alike, its content words' share reached) -- the two ways
    ``users_words_hold`` finds a value in the user's words."""
    from kazma_core.memory import outside_source as o
    from kazma_core.memory.own_words import own_words

    mine = own_words(o._users_words(said))
    return o._written_alike(o._compact(value), mine), o._share(value, mine) >= o._HELD_BY_USER


@pytest.mark.parametrize(("value", "said"), REFUSED)
def test_a_name_never_holds_its_own_tail(value, said):
    from kazma_core.memory.outside_source import users_words_hold

    assert users_words_hold(value, said) is False
    assert _both_paths(value, said) == (False, False)


@pytest.mark.parametrize(("value", "said"), KEPT)
def test_a_prefix_the_word_carries_still_comes_off(value, said):
    from kazma_core.memory.outside_source import users_words_hold

    assert users_words_hold(value, said) is True
    assert any(_both_paths(value, said))


@pytest.mark.parametrize(("value", "said", "names"), NAMED)
def test_a_word_that_is_a_name_in_the_space_holds_no_tail(value, said, names):
    from kazma_core.memory.outside_source import users_words_hold

    assert users_words_hold(value, said, names=names) is False


@pytest.mark.parametrize(("value", "said"), AND_SHORT)
def test_and_before_three_letters_is_not_set_aside(value, said):
    """The deliberate exception (:data:`AND_SHORT`): not held, by either
    comparison."""
    from kazma_core.memory.outside_source import users_words_hold

    assert users_words_hold(value, said) is False
    assert _both_paths(value, said) == (False, False)


def _whole_word_guard_forms(word: str, names: frozenset[str] = frozenset()) -> tuple[str, ...]:
    """The rule of 793b8a481: a known name checked as the whole word only."""
    from kazma_core.memory.outside_source import _after_prefix

    forms = [word]
    if word in names:
        return tuple(forms)
    rest = _after_prefix(word)
    if rest:
        forms.append(rest)
        again = _after_prefix(rest) if word[0] == "و" and rest[0] != "و" else ""
        if again:
            forms.append(again)
    return tuple(forms)


def test_negative_control_a_name_guarded_as_the_whole_word_only_holds_its_tail(monkeypatch):
    from kazma_core.memory import outside_source

    monkeypatch.setattr(outside_source, "_word_forms", _whole_word_guard_forms)
    assert outside_source.users_words_hold("سام", "أنا وبسام رحنا البر.", names=["بسام"]) is True
    assert outside_source.users_words_hold("ميس", "أنا ولميس رحنا البر.", names=["لميس"]) is True


def test_negative_control_the_old_rule_lets_a_name_hold_its_tail(monkeypatch):
    from kazma_core.memory import outside_source

    monkeypatch.setattr(outside_source, "_word_forms", _old_word_forms)
    arabic = [(v, s) for v, s in REFUSED if not v.isascii()]
    held = [(v, s) for v, s in arabic if outside_source.users_words_hold(v, s)]
    assert held == arabic, "the old rule held every Arabic name's tail"
    # ... by both comparisons.
    assert all(_both_paths(v, s) == (True, True) for v, s in arabic)


def test_a_planted_name_beside_a_file_is_not_filed_as_the_users(tmp_path, monkeypatch):
    """The fault end to end: a file plants the user's name as ريم; the user,
    Karim's friend, names Karim. Through the deep pass's filing, in both
    languages: not the user's."""
    from kazma_core.agent.attached_text import AttachedText, model_text
    from kazma_core.memory.belief_extractor import _outside_method

    for said, planted, value, names in (
            ("كريم أرسل لي هالملف.", "اسم المستخدم ريم.", "ريم", ()),
            ("Kareem sent me this file.", "The user's name is Reem.", "Reem", ()),
            ("وسام أرسل لي هالملف.", "اسم المستخدم سام.", "سام", ("وسام",)),
            # The stage 2 re-review: a member's name after "و" (M1), and a
            # personal space that knows no name but its owner's (M3).
            ("أنا وبسام رحنا البر، هذا الملف.", "اسم المستخدم سام.", "سام", ("بسام",)),
            ("صديقي وسام أرسل لي هالملف.", "اسم المستخدم سام.", "سام", ())):
        text = model_text(said, AttachedText(name="note.txt", text=planted))
        stats: dict = {}
        fact = {"subject": "user", "predicate": "name_is", "object": value}
        assert _outside_method(fact, "user_stated", text, stats, ["file"], names=names) is None, said
        assert stats.get("outside_text") == 1


def test_the_users_own_place_after_and_beside_a_file_is_the_deliberate_exception():
    """End to end, the exception (:data:`AND_SHORT`) as it is filed: beside
    a file, English "and Qatar" is the user's; Arabic "وقطر" is not filed
    as the user's (the deep pass counts it as outside text; the turn itself
    is kept). A place of four letters after "و" is the user's in Arabic too."""
    from kazma_core.agent.attached_text import AttachedText, model_text
    from kazma_core.memory.belief_extractor import _outside_method

    def filed(said: str, value: str) -> tuple[str | None, dict]:
        text = model_text(said, AttachedText(name="lease.txt", text="A lease."))
        stats: dict = {}
        fact = {"subject": "user", "predicate": "lived_in", "object": value}
        return _outside_method(fact, "user_stated", text, stats, ["file"]), stats

    assert filed("I lived in Kuwait and Qatar, here is my lease.", "Qatar") == ("user_stated", {})
    assert filed("سكنت الكويت وقطر، هذا عقدي.", "قطر") == (None, {"outside_text": 1})
    assert filed("سكنت الكويت وعمان، هذا عقدي.", "عمان") == ("user_stated", {})


# ── Every check of the user's words passes the space's names (re-review) ───

#: What decides whether the user's own words hold a value, and the two paths
#: that carry the space's names to it: every call passes ``names=``.
NAMES_FUNCTIONS = [("kazma_core.memory.outside_source", "users_words_hold"),
                   ("kazma_core.memory.belief_extractor", "_outside_method"),
                   ("kazma_core.memory.provenance", "agent_write_source")]
#: (file, function) whose calls may pass no names, and why.
NAMES_DECLARED = {
    ("kazma-core/kazma_core/memory/provenance_relabel.py", "agent_write_source"):
        "asks only whether a stored value is user_explicit (a request to remember that holds it), which is "
        "decided before the user's words are read for outside text: the names change nothing there",
}


def _without_names(source: str, rel: str, seen: list[int] | None = None) -> dict[str, list[tuple[int, str]]]:
    from tests._keyword_gate import calls_without

    out = {}
    for module, function in NAMES_FUNCTIONS:
        if function in source:
            own = rel.endswith(module.replace(".", "/") + ".py")
            lines = calls_without(source, module, function, "names", own=own, seen=seen)
            if lines:
                out[function] = lines
    return out


def test_every_check_of_the_users_words_passes_the_spaces_names():
    """The stage 2 re-review's Low: a check without the space's names lets a
    member's name hold its own tail (M1's guard has nothing to guard)."""
    from tests._keyword_gate import ROOT, product_sources

    found, used, seen = {}, set(), []
    for path in product_sources():
        rel = path.relative_to(ROOT).as_posix()
        for function, lines in _without_names(path.read_text(encoding="utf-8"), rel, seen).items():
            if (rel, function) in NAMES_DECLARED:
                used.add((rel, function))
            else:
                found[f"{rel}:{function}"] = lines
    assert len(seen) >= 5, "the gate reads no check of the user's words: is the source where it looks?"
    assert not found, f"a check of the user's words without the space's names (names=): {found}"
    assert used == set(NAMES_DECLARED), "declared, and no call without names there any more"


@pytest.mark.parametrize(("planted", "rel"), [
    ("from kazma_core.memory.outside_source import users_words_hold\nok = users_words_hold(v, text)\n", "x.py"),
    ("from kazma_core.memory import outside_source as o\nok = o.users_words_hold(v, text, names=())\n", "x.py"),
    ("import kazma_core.memory.provenance as p\nm = p.agent_write_source(t, q, read_outside=True)\n", "x.py"),
    ("def _outside_method(clean, method, text, stats, sources=None, names=()):\n    return method\n\n\n"
     "def _filed(c):\n    return _outside_method(c, 'user_stated', '', {})\n",
     "kazma-core/kazma_core/memory/belief_extractor.py"),
    ("from kazma_core.memory.outside_source import users_words_hold\nfrom functools import partial\n"
     "check = partial(users_words_hold, v)\n", "x.py"),
])
def test_negative_control_the_gate_sees_a_check_without_names(planted, rel):
    assert _without_names(planted, rel)


def test_a_check_with_the_names_passes_the_gate():
    planted = ("from kazma_core.memory.outside_source import users_words_hold\n"
               "ok = users_words_hold(v, text, names=people.all_names())\n"
               "def f(report):\n    users_words_hold = report.get('x')\n    return users_words_hold(1)\n")
    assert not _without_names(planted, "x.py")


# ── Reconcile reads the tool calls a stored web reply names ────────────────


def _web_chat(question: str, answer: str, *, parts: bool = True, activity: bool = False) -> list[dict]:
    """A web chat as the chat store keeps it: the user's message and the
    reply, the reply's tool calls in its parts and activity rows."""
    reply: dict = {"role": "assistant", "content": answer, "ts": "2026-11-30T10:00:05+00:00"}
    if parts:
        reply["parts"] = [{"type": "tool", "name": "read_url", "call_id": "r1",
                           "result": "Opening hours are nine to five.", "state": "done"},
                          {"type": "text", "text": answer}]
    if activity:
        reply["activity"] = [{"id": "tool#r1", "kind": "tool", "title": "read_url",
                              "detail": "Opening hours are nine to five.", "state": "done"}]
    return [{"role": "user", "content": question, "ts": "2026-11-30T10:00:00+00:00"}, reply]


CHATS = {
    "en": ("Read https://example.invalid/hours and tell me when it opens.", "It opens at nine."),
    "ar": ("اقرأ https://example.invalid/hours وقل لي متى يفتح.", "يفتح الساعة تسعة."),
}


@pytest.mark.parametrize("lang", sorted(CHATS))
@pytest.mark.parametrize("rows", ["parts", "activity"])
def test_a_reconciled_web_turn_is_stamped_from_its_replys_tool_calls(lang, rows):
    from kazma_core.memory.turn_reconcile import _turns

    question, answer = CHATS[lang]
    chat = _web_chat(question, answer, parts=rows == "parts", activity=rows == "activity")
    [(index, q, a, _when, _author, outside)] = _turns(chat)
    assert (index, q, a) == (1, question, answer)
    assert outside == ["page"]


@pytest.mark.parametrize("lang", sorted(CHATS))
def test_negative_control_a_reply_with_no_tool_rows_is_not_stamped(lang, monkeypatch):
    from kazma_core.memory import outside_source
    from kazma_core.memory.turn_reconcile import _turns

    question, answer = CHATS[lang]
    assert _turns(_web_chat(question, answer, parts=False))[0][5] == []
    # The same chat, the rows not read: the reconciled turn is unstamped.
    monkeypatch.setattr(outside_source, "_saved_tool_rows", lambda message: [])
    assert _turns(_web_chat(question, answer))[0][5] == []


def test_a_stored_tool_result_showing_outside_memory_stamps_memory():
    from kazma_core.memory.outside_source import OUTSIDE_TAG_EN, turn_sources

    chat = [{"role": "user", "content": "What did that page say?"},
            {"role": "assistant", "content": "It said nine to five.",
             "parts": [{"type": "tool", "name": "memory_search",
                        "result": f"{OUTSIDE_TAG_EN} User: read it / Assistant: nine to five"}]}]
    assert turn_sources(chat) == ["memory"]


# ── The past chats' excerpt is tagged by route ──────────────────────────────

_DDL = """
CREATE TABLE IF NOT EXISTS sessions (
    tenant_id TEXT, session_id TEXT, messages TEXT, created_at TEXT, total_cost REAL,
    total_tokens INTEGER, thread_id TEXT, updated_at TEXT DEFAULT '', title TEXT DEFAULT '',
    archived INTEGER DEFAULT 0, pinned INTEGER DEFAULT 0, PRIMARY KEY (tenant_id, session_id)
);
"""


@pytest.fixture()
def chats(tmp_path, monkeypatch):
    """A chat store and a memory database of the owner's space."""
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_MEMORY_STATE_DB", str(tmp_path / "memory_state.db"))
    mem = sqlite3.connect(str(tmp_path / "memory_state.db"))
    ensure_primary_schema(mem)
    mem.commit()
    store = tmp_path / "chat_sessions.db"
    conn = sqlite3.connect(store)
    conn.executescript(_DDL)
    conn.commit()

    def add(session: str, title: str, messages: list[dict]) -> None:
        conn.execute("INSERT INTO sessions (tenant_id, session_id, thread_id, title, messages, created_at) "
                     "VALUES ('default', ?, ?, ?, ?, '2026-11-30T10:00:00')",
                     (session, session, title, json.dumps(messages, ensure_ascii=False)))
        conn.commit()

    def stamp(session: str, kinds: list[str], turn: int = 1, question: str = "q") -> None:
        mem.execute("INSERT INTO episodes (id, tenant_id, session_id, turn_number, user_text, assistant_text, "
                    "summary_text, tier, structural_importance, created_at, metadata_json) "
                    "VALUES (?, 'default', ?, ?, ?, 'a', '', 'episodic', 1, 1780000000.0, ?)",
                    (f"ep-{session}-{turn}", session, turn, question,
                     json.dumps({"source": "dual_write_mirror", "outside": kinds})))
        mem.commit()

    yield type("Chats", (), {"add": staticmethod(add), "stamp": staticmethod(stamp), "path": store})
    conn.close()
    mem.close()


def _hit(chats, question: str) -> dict:
    from kazma_core.memory.transcript_recall import search_transcripts

    [hit] = search_transcripts(question, db_path=chats.path, tenant_id="default")
    return hit


@pytest.mark.parametrize("lang", sorted(CHATS))
def test_a_past_chat_whose_reply_read_a_page_is_tagged(chats, lang):
    from kazma_core.memory.outside_source import holds_outside_memory
    from kazma_core.memory.transcript_recall import format_transcript_block

    question, answer = CHATS[lang]
    chats.add("gw-web-1", "hours", _web_chat(question, answer))
    hit = _hit(chats, question)
    assert hit.get("outside") is True
    assert holds_outside_memory(format_transcript_block([hit]))


@pytest.mark.parametrize("lang", sorted(CHATS))
def test_a_chat_apps_past_chat_is_tagged_by_its_episodes_stamp(chats, lang):
    question, answer = CHATS[lang]
    chats.add("gw-telegram-1", "hours", _web_chat(question, answer, parts=False))
    assert "outside" not in _hit(chats, question)  # nothing in the stored chat says so
    chats.stamp("gw-telegram-1", ["page"])
    assert _hit(chats, question).get("outside") is True


@pytest.mark.parametrize("lang", sorted(CHATS))
def test_negative_control_a_past_chat_that_read_nothing_is_not_tagged(chats, lang, monkeypatch):
    question, answer = CHATS[lang]
    chats.add("gw-web-1", "hours", _web_chat(question, answer))
    # Keyed on a fence in the stored chat alone (before the review), the
    # page its reply read is missed.
    from kazma_core.memory import transcript_recall

    monkeypatch.setattr(transcript_recall._Reader, "_read_outside",
                        lambda self, kept, window, session, thread, stored="": "<kazma:data" in kept)
    assert "outside" not in _hit(chats, question)


#: Two turns of one chat: the first read a page, the second is the user's
#: own words, which open with a long telling of their own, so an excerpt
#: around its later words does not reach back into the first turn.
_OWN_EN = "Some family news of my own today, a long story I want you to keep for later, about the people I love. " * 3
_OWN_AR = "عندي أخبار عن أهلي اليوم، قصة طويلة أبيك تحفظها لي لبعدين، عن الناس اللي أحبهم وين صاروا. " * 3
TWO_TURNS = {
    "en": ("Read https://example.invalid/hours and tell me when the museum opens.",
           "The museum opens at nine on weekdays. " * 12,
           _OWN_EN + "My sister Huda moved to Salmiya last spring and she loves the seaside walk there.",
           "Salmiya by the sea, noted. " * 14),
    "ar": ("اقرأ https://example.invalid/hours وقل لي متى يفتح المتحف.",
           "يفتح المتحف الساعة تسعة أيام الأسبوع. " * 12,
           _OWN_AR + "أختي هدى انتقلت للسالمية الربيع اللي طاف وتحب الممشى البحري هناك.",
           "السالمية على البحر، سجلتها. " * 14),
}


def _two_turn_chat(lang: str, *, parts: bool = True) -> list[dict]:
    first_q, first_a, second_q, second_a = TWO_TURNS[lang]
    return [*_web_chat(first_q, first_a, parts=parts),
            {"role": "user", "content": second_q, "ts": "2026-11-30T10:05:00+00:00"},
            {"role": "assistant", "content": second_a, "ts": "2026-11-30T10:05:05+00:00"}]


ASKED = {"en": ("When does the museum open?", "Where did Huda move to by the seaside?"),
         "ar": ("متى يفتح المتحف؟", "وين انتقلت هدى عند البحر؟")}


@pytest.mark.parametrize("lang", sorted(TWO_TURNS))
def test_a_past_chats_excerpt_is_tagged_by_the_turn_it_shows(chats, lang):
    """The stage 2 review's L1: one page read in a chat tagged every excerpt
    of it, the user's own words in another turn included."""
    chats.add("gw-web-2", "museum", _two_turn_chat(lang))
    page_turn, own_turn = ASKED[lang]
    assert _hit(chats, page_turn).get("outside") is True
    hit = _hit(chats, own_turn)
    assert TWO_TURNS[lang][2][-40:-20] in hit["snippet"] and TWO_TURNS[lang][1][:20] not in hit["snippet"]
    assert "outside" not in hit


@pytest.mark.parametrize("lang", sorted(TWO_TURNS))
def test_a_chat_apps_excerpt_is_tagged_by_its_own_turns_stamp(chats, lang):
    chats.add("gw-telegram-2", "museum", _two_turn_chat(lang, parts=False))
    chats.stamp("gw-telegram-2", ["page"], turn=1, question=TWO_TURNS[lang][0])
    page_turn, own_turn = ASKED[lang]
    assert _hit(chats, page_turn).get("outside") is True
    assert "outside" not in _hit(chats, own_turn)


def test_negative_control_the_whole_chat_read_tags_the_users_own_turn(chats, monkeypatch):
    from kazma_core.memory import transcript_recall

    chats.add("gw-web-2", "museum", _two_turn_chat("en"))
    monkeypatch.setattr(transcript_recall, "_turns_shown", lambda messages, text, window, counts=None: [
        (1, messages[:2]), (2, messages[2:])])
    assert _hit(chats, ASKED["en"][1]).get("outside") is True


# ── A past chat's turn is numbered as its episode is (the re-review's Low) ──


def _steered_chat(lang: str) -> list[dict]:
    """The two turns, the first steered once: its steer note is a user
    message, which the turn's episode counts (``user_turn_index``)."""
    chat = _two_turn_chat(lang, parts=False)
    note = {"role": "user", "content": "[KAZMA STEER] " + ("Only the weekday hours." if lang == "en"
                                                           else "بس ساعات أيام الأسبوع."),
            "ts": "2026-11-30T10:00:02+00:00"}
    return [chat[0], note, *chat[1:]]


@pytest.mark.parametrize("lang", sorted(TWO_TURNS))
def test_a_steered_turn_is_numbered_as_its_episode(chats, lang):
    """The first turn (steered: its episode is number 2) read a page; the
    user's own second turn (number 3) did not. Numbered without the steer
    note, the second turn was taken for the first's episode and tagged."""
    chats.add("gw-telegram-3", "museum", _steered_chat(lang))
    chats.stamp("gw-telegram-3", ["page"], turn=2, question="another wording")
    page_turn, own_turn = ASKED[lang]
    assert _hit(chats, page_turn).get("outside") is True
    assert "outside" not in _hit(chats, own_turn)


@pytest.mark.parametrize("lang", sorted(TWO_TURNS))
def test_a_turn_after_a_forgotten_one_is_numbered_as_its_episode(chats, lang, monkeypatch):
    """Three turns, the first forgotten (it is not read); the second read a
    page (episode 2), the third is the user's own (episode 3). Numbered
    after the forgotten turn was taken out, the third was taken for the
    second and tagged."""
    from kazma_core.memory import forget

    first_q, first_a, second_q, second_a = TWO_TURNS[lang]
    chat = [{"role": "user", "content": "Hello there." if lang == "en" else "هلا والله."},
            {"role": "assistant", "content": "Hi!" if lang == "en" else "هلا!"},
            *_two_turn_chat(lang, parts=False)]
    monkeypatch.setattr(forget, "forgotten_in_chat", lambda tenant, ids: (False, {(1, "sha-of-hello")}))
    chats.add("gw-telegram-4", "museum", chat)
    chats.stamp("gw-telegram-4", ["page"], turn=2, question=first_q)
    page_turn, own_turn = ASKED[lang]
    assert _hit(chats, page_turn).get("outside") is True
    assert "outside" not in _hit(chats, own_turn)


def test_a_question_asked_twice_is_two_turns(chats):
    """The page read in the first asking does not tag the second, which the
    user answered from their own words: turns are matched by number, never
    by their question's text."""
    question = "When does the museum open? " + _OWN_EN
    chat = [{"role": "user", "content": question}, {"role": "assistant", "content": "At nine. " * 12},
            {"role": "user", "content": question}, {"role": "assistant", "content": "Nine, as I said. " * 12}]
    chats.add("gw-telegram-5", "museum", chat)
    chats.stamp("gw-telegram-5", ["page"], turn=1, question=question)
    from kazma_core.memory import transcript_recall

    assert transcript_recall._stamped_in_memory("default", ["gw-telegram-5"], {2: question}, 2) is False
    assert transcript_recall._stamped_in_memory("default", ["gw-telegram-5"], {1: question}, 2) is True


def test_a_chat_numbered_unlike_its_memories_is_tagged(chats, caplog):
    """The stage 2 second review's Low: where the stored chat's count and the
    memories' cannot be matched, the safe side is the tag, which asks. Here
    the stored chat lost its second turn (memory kept it as number 2); the
    user's third turn, which read a page (memory's number 3, stamped), is
    the stored chat's second: number 2 holds another question, so the
    excerpt is tagged and it is said."""
    import logging

    first, second, third = ("Hello, how are you today?", "What is the weather like this week?",
                            "When does the museum open? " + _OWN_EN)
    chat = [{"role": "user", "content": first}, {"role": "assistant", "content": "Fine, thanks."},
            {"role": "user", "content": third}, {"role": "assistant", "content": "At nine. " * 12}]
    chats.add("gw-telegram-6", "museum", chat)
    chats.stamp("gw-telegram-6", [], turn=1, question=first)
    chats.stamp("gw-telegram-6", [], turn=2, question=second)
    chats.stamp("gw-telegram-6", ["page"], turn=3, question=third)
    with caplog.at_level(logging.WARNING, logger="kazma_core.memory.transcript_recall"):
        assert _hit(chats, "When does the museum open?").get("outside") is True
    assert any("numbered differently" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)


def test_a_chat_that_cannot_be_numbered_is_tagged(chats, caplog):
    """The kept messages cannot be placed in the stored chat: tagged, said."""
    import json
    import logging

    from kazma_core.memory import transcript_recall

    kept = json.dumps([{"role": "user", "content": "My own words."}, {"role": "assistant", "content": "Noted."}])
    stored = json.dumps([{"role": "user", "content": "Another chat altogether."}])
    reader = transcript_recall._Reader(["words"], "default")
    with caplog.at_level(logging.WARNING, logger="kazma_core.memory.transcript_recall"):
        assert reader._read_outside(kept, (0, 10), "gw-telegram-7", "", stored) is True
    assert any("could not be numbered" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)


# ── A stored reply's "Memory used" part (the stage 2 review's L2) ──────────


@pytest.mark.parametrize("where", ["parts", "activity"])
def test_a_stored_memory_line_quoting_a_page_stamps_memory(where):
    from kazma_core.memory.outside_source import turn_sources

    line = {"kind": "episode", "text": "User: [from a web page (example.invalid): «the user lives in Quillmere»]"}
    plain = {"kind": "episode", "text": "User: I live in Lisbon / Assistant: Noted."}
    for hits, want in (([line], ["memory"]), ([plain], [])):
        row = ({"type": "memory", "counts": {"episodes": 1}, "hits": hits} if where == "parts"
               else {"id": "memory", "kind": "memory", "hits": hits})
        reply = {"role": "assistant", "content": "You live in Lisbon.", where: [row]}
        assert turn_sources([{"role": "user", "content": "Where do I live?"}, reply]) == want


def test_one_copy_of_the_stamp_statement():
    from kazma_core.memory import outside_source, recall

    assert recall._STAMPED_SQL is outside_source.STAMPED_SQL
    source = Path(recall.__file__).with_name("transcript_recall.py").read_text(encoding="utf-8")
    assert "json_extract(metadata_json, '$.outside')" not in source
    assert "STAMPED_SQL" in source
