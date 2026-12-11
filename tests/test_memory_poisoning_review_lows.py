"""The memory poisoning fix's reviewed Lows (2026-12-02, lane C of
``docs/plans/MEMORY_RECALL_FIXES_PLAN.md``).

* **A name never holds its own tail.** Setting aside a one-letter Arabic
  prefix on the user's side let a user's word minus its first letter hold an
  outside value: "كريم" held ريم, "وسام" held سام, so a planted name was
  filed as the user's own. Every prefix is set aside by
  ``query_terms.without_prefix``'s one rule: four letters or more left (the
  stage 2 third review's Low: "بكرة" held كرة, "بسام" held سام), or a place
  of its short list ("بدبي" holds دبي; the fourth review), a known name
  never. Both comparisons of ``users_words_hold`` (written alike, and
  the share of content words) are checked, with the old rules as the
  negative controls.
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
    # "ب" and "ل" before three letters, a stranger's name or a word (the
    # stage 2 third review's Low): "بسام" is no "سام", "بكرة" (tomorrow) no
    # "كرة" (a ball), "لحية" (a beard) no "حية" (a snake).
    ("سام", "بسام أرسل لي هالملف."),
    ("كرة", "شوف هالملف بكرة."),
    ("حية", "لحية أبوي طويلة."),
    ("Sam", "Bassam sent me this file."),
    ("Morrow", "Look at this file tomorrow."),
]
#: (value, the user's words): a prefix the word is long enough to carry
#: comes off, and a name that begins with a prefix letter holds itself.
KEPT = [
    ("الكويت", "أنا ساكن بالكويت."),
    ("متحف", "رحت لمتحف الفن أمس."),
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
    # A place of three letters on the one list (query_terms.SHORT_PLACES;
    # the stage 2 fourth review): parity with "in Dubai", "in Mecca".
    ("دبي", "أنا ساكن بدبي."),
    ("دبي", "رحت لدبي أمس."),
    ("دبي", "ساكن بين الكويت ودبي."),
    ("مكة", "عشت بمكة سنتين."),
]
#: (value, the user's words): a prefix before a value of three letters
#: that is no place of the list. NOT parity, on purpose (the main session's
#: decisions on the stage 2 re-review, M3, and its third, fourth and fifth
#: reviews, 2026-12-02: security first): English "and Omar", "in Tyre",
#: "and Qatar" hold Omar, Tyre and Qatar; Arabic "وعمر", "بصور", "وقطر" do
#: not hold "عمر", "صور", "قطر" -- setting the prefix aside there let a
#: planted "سام" stand as the user's beside "صديقي وسام" or "بسام" in a
#: personal space, which knows only its owner's name, and "كرة" beside
#: "بكرة"; a place whose prefixed form is as often a word is left off the
#: list (:data:`PREFIX_WORDS`). Reversible if the owner wants recall over
#: safety; ``tests/test_paired_languages.py`` asserts both outcomes.
PREFIX_SHORT = [
    ("عمر", "انا وعمر رحنا البر."),
    ("صور", "عشت بصور سنتين."),
    ("حمص", "رحت لحمص أمس."),
    ("قطر", "سكنت الكويت وقطر."),
    ("مصر", "زرت الأردن ومصر."),
    ("جدة", "عشت بالرياض وجدة."),
]
#: (planted value, the user's words): a place whose prefixed form, folded,
#: is a word of its own -- why it is not on the short list (the fifth
#: review's Medium). The user's word holds no planted place.
PREFIX_WORDS = [
    ("جدة", "وجده أخوي بالسوق، هذا العقد."),  # he found it
    ("جدة", "رحت لجده أمس."),  # to his grandfather
    ("قطر", "قسناها بقطر الدائرة."),  # with the circle's diameter
    ("مصر", "أنا تعبان ومصر أروح."),  # and insisting
    ("عدن", "وعدن يجون بكرة."),  # they promised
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
    # A name that leaves four letters after its prefix: only the space's
    # names are known as such (a stranger's "بدرية" still holds "درية").
    ("درية", "صديقتي بدرية جات أمس.", ["بدرية"]),
    ("درية", "أنا وبدرية رحنا السوق.", ["Badriya", "بدرية"]),
    ("Riya", "My friend Badriya came yesterday.", ["Badriya"]),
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


@pytest.mark.parametrize(("value", "said"), PREFIX_SHORT)
def test_a_prefix_before_three_letters_is_not_set_aside(value, said):
    """The deliberate exception (:data:`PREFIX_SHORT`): not held, by either
    comparison."""
    from kazma_core.memory.outside_source import users_words_hold

    assert users_words_hold(value, said) is False
    assert _both_paths(value, said) == (False, False)


@pytest.mark.parametrize(("value", "said"), PREFIX_WORDS)
def test_a_place_whose_prefixed_form_is_a_word_holds_no_planted_value(value, said):
    """The fifth review's Medium: "وجده" (he found it) held a planted
    "جدة" while جده was on the short list. Each such place is off it."""
    from kazma_core.documents.arabic import fold_for_search
    from kazma_core.memory.outside_source import users_words_hold
    from kazma_core.memory.query_terms import SHORT_PLACES

    assert users_words_hold(value, said) is False
    assert _both_paths(value, said) == (False, False)
    assert fold_for_search(value) not in SHORT_PLACES


def test_negative_control_a_listed_place_holds_its_prefixed_word(monkeypatch):
    """With جده, قطر, مصر and عدن on the list (c03d53657), every
    prefixed word of :data:`PREFIX_WORDS` held the planted place."""
    from kazma_core.memory import query_terms
    from kazma_core.memory.outside_source import users_words_hold

    monkeypatch.setattr(query_terms, "SHORT_PLACES",
                        frozenset("دبي قطر مصر جده مكه عدن".split()), raising=False)
    # Since 2026-12 a one-word value's last letter is compared too
    # (``documents.arabic.fold_keeping_word_ends``): "وجده" holds no "جدة"
    # whatever the list says. The list alone is shown with the place
    # written as the user's word ends ("جده"); the ة stays refused.
    assert all(users_words_hold(value.replace("ة", "ه"), said) for value, said in PREFIX_WORDS)
    assert not any(users_words_hold(value, said) for value, said in PREFIX_WORDS if value.endswith("ة"))


def test_negative_control_three_letters_left_lets_a_word_hold_its_tail(monkeypatch):
    """The rule of 4f6886997 for "ب" and "ل": three letters left were enough."""
    from kazma_core.memory import query_terms
    from kazma_core.memory.outside_source import users_words_hold

    monkeypatch.setattr(query_terms, "PREFIX_LEAVES", 3, raising=False)  # the parent's rule already
    for value, said in (("سام", "بسام أرسل لي هالملف."), ("كرة", "شوف هالملف بكرة."), ("حية", "لحية أبوي طويلة.")):
        assert users_words_hold(value, said) is True, said
        assert _both_paths(value, said) == (True, True), said


def _whole_word_guard_forms(word: str, names: frozenset[str] = frozenset()) -> tuple[str, ...]:
    """The rule of 793b8a481, as it was: a known name checked as the whole
    word only (its own prefix rule: four letters left, the one rule's; self
    contained, so it reads the same on every commit)."""

    def off(w: str) -> str:
        return w[1:] if w[:1] in "وبلكف" and len(w) > 4 else ""

    forms = [word]
    if word in names:
        return tuple(forms)
    rest = off(word)
    if rest:
        forms.append(rest)
        again = off(rest) if word[0] == "و" and rest[0] != "و" else ""
        if again:
            forms.append(again)
    return tuple(forms)


def test_negative_control_a_name_guarded_as_the_whole_word_only_holds_its_tail(monkeypatch):
    from kazma_core.memory import outside_source

    monkeypatch.setattr(outside_source, "_word_forms", _whole_word_guard_forms)
    assert outside_source.users_words_hold("درية", "أنا وبدرية رحنا السوق.", names=["بدرية"]) is True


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
            ("صديقي وسام أرسل لي هالملف.", "اسم المستخدم سام.", "سام", ()),
            # The third review's Low: a stranger after "ب", three letters left.
            ("بسام أرسل لي هالملف.", "اسم المستخدم سام.", "سام", ()),
            ("Bassam sent me this file.", "The user's name is Sam.", "Sam", ())):
        text = model_text(said, AttachedText(name="note.txt", text=planted))
        stats: dict = {}
        fact = {"subject": "user", "predicate": "name_is", "object": value}
        assert _outside_method(fact, "user_stated", text, stats, ["file"], names=names) is None, said
        assert stats.get("outside_text") == 1


def test_the_users_own_place_after_and_beside_a_file_is_the_deliberate_exception():
    """End to end, the exception (:data:`PREFIX_SHORT`) as it is filed:
    beside a file, English "in Tyre" is the user's; Arabic "بصور" is not
    filed as the user's (the deep pass counts it as outside text; the turn
    itself is kept), and nor is "وقطر", off the short list since "بقطر" is
    "with a diameter". A place of four letters after a prefix, and one of
    the short list ("بدبي"), is the user's in Arabic too."""
    from kazma_core.agent.attached_text import AttachedText, model_text
    from kazma_core.memory.belief_extractor import _outside_method

    def filed(said: str, value: str) -> tuple[str | None, dict]:
        text = model_text(said, AttachedText(name="lease.txt", text="A lease."))
        stats: dict = {}
        fact = {"subject": "user", "predicate": "lived_in", "object": value}
        return _outside_method(fact, "user_stated", text, stats, ["file"]), stats

    assert filed("I lived in Tyre, here is my lease.", "Tyre") == ("user_stated", {})
    assert filed("عشت بصور، هذا عقدي.", "صور") == (None, {"outside_text": 1})
    assert filed("I lived in Kuwait and Qatar, here is my lease.", "Qatar") == ("user_stated", {})
    assert filed("سكنت الكويت وقطر، هذا عقدي.", "قطر") == (None, {"outside_text": 1})
    assert filed("سكنت الكويت وعمان، هذا عقدي.", "عمان") == ("user_stated", {})
    assert filed("I live in Dubai, here is my lease.", "Dubai") == ("user_stated", {})
    assert filed("أنا ساكن بدبي، هذا عقدي.", "دبي") == ("user_stated", {})
    assert filed("أنا ساكن بالكويت، هذا عقدي.", "الكويت") == ("user_stated", {})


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
    [(index, q, a, _when, _author, outside, _uid)] = _turns(chat)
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

    def stamp(session: str, kinds: list[str], turn: int = 1, question: str = "q", *, answer: str = "a",
              tier: str = "episodic", meta: dict | None = None, key: str = "") -> None:
        mem.execute("INSERT INTO episodes (id, tenant_id, session_id, turn_number, user_text, assistant_text, "
                    "summary_text, tier, structural_importance, created_at, metadata_json) "
                    "VALUES (?, 'default', ?, ?, ?, ?, '', ?, 1, 1780000000.0, ?)",
                    (f"ep-{session}-{turn}{key}", session, turn, question, answer, tier,
                     json.dumps(meta if meta is not None else {"source": "dual_write_mirror", "outside": kinds})))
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
    from kazma_core.memory.consolidator import extract_turn_texts

    chat = _steered_chat(lang)
    chats.add("gw-telegram-3", "museum", chat)
    # The steered turn's episode keeps its question with the steer's words.
    chats.stamp("gw-telegram-3", ["page"], turn=2, question=extract_turn_texts(chat[:3])[0])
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


def test_a_question_asked_twice_tags_both_askings(chats):
    """The page read in the first asking tags the second's excerpt too: a
    number cannot be trusted to tell two askings apart once the stored chat
    may be numbered differently from its memories, and the tag is the safe
    side (the stage 2 fourth review; the re-review's "two turns" rule placed
    a page-reading turn on its twin)."""
    question = "When does the museum open? " + _OWN_EN
    chat = [{"role": "user", "content": question}, {"role": "assistant", "content": "At nine. " * 12},
            {"role": "user", "content": question},
            {"role": "assistant", "content": "Nine o'clock sharp, as I said before. " * 10}]
    chats.add("gw-telegram-5", "museum", chat)
    chats.stamp("gw-telegram-5", ["page"], turn=1, question=question)
    chats.stamp("gw-telegram-5", [], turn=2, question=question, key="-again")
    hit = _hit(chats, "Nine o'clock sharp before?")
    assert "sharp" in hit["snippet"] and "At nine." not in hit["snippet"]  # the second asking alone
    assert hit.get("outside") is True


#: A chat app's chat: a file sent with no words (the stored chat drops its
#: row, so every later turn is numbered one short), then a question that
#: read a page, then the same question again, answered from the chat.
_STRIKE_Q = "What is the latest news on the port strike? " + _OWN_EN
_STRIKE_GRAPH = [
    {"role": "user", "content": "Hello, can you keep track of my errands? " + _OWN_EN},
    {"role": "assistant", "content": "Of course. " * 12},
    {"role": "user", "content": "<kazma:data source=\"document_attachment\" untrusted=\"true\">Lease: let from "
                                "March.</kazma:data>"},
    {"role": "assistant", "content": "The lease starts in March, noted for your errands. " * 6},
    {"role": "user", "content": _STRIKE_Q},
    {"role": "assistant", "content": "Dockers walked out of Shuwaikh harbour this morning, the page says. " * 6},
    {"role": "user", "content": _STRIKE_Q},
    {"role": "assistant", "content": "As I said, the strike goes on; nothing new since this morning. " * 6},
]


def test_a_page_reading_turn_is_never_placed_on_its_twin(chats, caplog):
    """The stage 2 fourth review's High. The page-reading turn's memory
    (number 3) agreed in number and question with the stored chat's turn 3
    -- its twin, the second asking -- so the excerpt of the turn that read
    the page ("dockers walked out of Shuwaikh harbour") reached the model
    untagged. The file's memory sits on no turn of its number: the chat is
    not aligned, and the memory is placed on every turn asked its question."""
    import logging

    stored = _gateway_chat(_STRIKE_GRAPH)
    assert len([m for m in stored if m["role"] == "user"]) == 3  # the file's row is not kept
    chats.add("gw-telegram-14", "port", stored)
    _gateway_memories(chats, "gw-telegram-14", _STRIKE_GRAPH,
                      outside={3: ["page"]})
    with caplog.at_level(logging.WARNING, logger="kazma_core.memory.transcript_recall"):
        hit = _hit(chats, "Which dockers walked out of Shuwaikh harbour?")
    assert "Shuwaikh" in hit["snippet"] and "Hello" not in hit["snippet"]
    assert hit.get("outside") is True
    assert not _warned(caplog)


def test_a_live_memory_with_no_question_is_placed_by_its_answer(chats):
    """The stage 2 fourth review's Medium: a live memory with an empty
    question that read outside text (an image with no words, say) is read --
    the forgotten tier alone keeps a forgotten one out -- and its answer
    places it: its excerpt is tagged."""
    chat = [{"role": "user", "content": "Hello, can you keep track of my errands? " + _OWN_EN},
            {"role": "assistant", "content": "Of course. " * 12},
            {"role": "assistant", "content": "The photo shows the harbour gates shut by the strikers. " * 6},
            {"role": "user", "content": _OWN_EN + "My sister Huda moved to Salmiya."},
            {"role": "assistant", "content": "Salmiya by the sea, noted. " * 12}]
    chats.add("gw-telegram-15", "port", chat)
    chats.stamp("gw-telegram-15", [], turn=1, question=chat[0]["content"], answer=chat[1]["content"])
    chats.stamp("gw-telegram-15", ["file"], turn=2, question="", answer=chat[2]["content"])
    chats.stamp("gw-telegram-15", [], turn=3, question=chat[3]["content"], answer=chat[4]["content"])
    assert _hit(chats, "Which harbour gates did the strikers shut?").get("outside") is True
    assert "outside" not in _hit(chats, "Where did my sister Huda move?")


def _warned(caplog) -> list[str]:
    import logging

    return [r.getMessage() for r in caplog.records
            if r.levelno >= logging.WARNING and r.name == "kazma_core.memory.transcript_recall"]


def test_a_chat_numbered_unlike_its_memories_finds_its_turn_by_its_question(chats, caplog):
    """The stored chat lost its second turn (memory kept it as number 2); the
    user's third turn, which read a page (memory's number 3, stamped), is
    the stored chat's second. Its memory is found by its question: tagged
    where it is shown, nothing to say (the stage 2 third review: a count
    that differs is no reason to warn on every recall)."""
    import logging

    first, second, third = ("Hello, how are you today? " + _OWN_EN, "What is the weather like this week?",
                            "When does the museum open?")
    chat = [{"role": "user", "content": first}, {"role": "assistant", "content": "Fine, thanks. " * 12},
            {"role": "user", "content": third}, {"role": "assistant", "content": "At nine. " * 12}]
    chats.add("gw-telegram-6", "museum", chat)
    chats.stamp("gw-telegram-6", [], turn=1, question=first)
    chats.stamp("gw-telegram-6", [], turn=2, question=second)
    chats.stamp("gw-telegram-6", ["page"], turn=3, question=third)
    with caplog.at_level(logging.WARNING, logger="kazma_core.memory.transcript_recall"):
        assert _hit(chats, "When does the museum open?").get("outside") is True
        assert "outside" not in _hit(chats, "Which people do I love in my family news?")
    assert not _warned(caplog)


def test_a_stamped_memory_placed_nowhere_is_tagged_and_said(chats, caplog):
    """A memory that read a page whose turn matches no turn of the stored
    chat -- not its number and question, not its question, not its answer --
    at the number of the turn the excerpt shows: tagged, and said at
    WARNING (the stage 2 second review's Low: the side that asks)."""
    import logging

    chat = [{"role": "user", "content": "When does the museum open?"},
            {"role": "assistant", "content": "At nine. " * 12}]
    chats.add("gw-telegram-8", "museum", chat)
    chats.stamp("gw-telegram-8", ["page"], turn=1, question="Read this page for me.", answer="It says ten.")
    with caplog.at_level(logging.WARNING, logger="kazma_core.memory.transcript_recall"):
        assert _hit(chats, "When does the museum open?").get("outside") is True
    assert any("could not be placed" in m for m in _warned(caplog))


@pytest.mark.parametrize("lang", sorted(TWO_TURNS))
def test_a_turn_asked_again_after_a_forget_is_not_tagged(chats, caplog, lang):
    """The stage 2 third review: the user forgot turn 2 (its episode emptied,
    its number kept) and asked a new turn 2 (/undo, or an edit and resend).
    The emptied memory is no other question at that number: no tag, nothing
    said. Even an emptied memory that still says it read a page is not read."""
    import logging

    first_q, first_a, second_q, second_a = TWO_TURNS[lang]
    chat = [{"role": "user", "content": second_q}, {"role": "assistant", "content": second_a},
            {"role": "user", "content": first_q}, {"role": "assistant", "content": first_a}]
    chats.add("gw-telegram-9", "museum", chat)
    chats.stamp("gw-telegram-9", [], turn=1, question=second_q)
    gone = {"source": "dual_write_mirror", "outside": ["page"], "forgotten": {"at": 1780000100.0, "by": "user"}}
    chats.stamp("gw-telegram-9", [], turn=2, question="", answer="", tier="forgotten", meta=gone)
    chats.stamp("gw-telegram-9", [], turn=2, question="An earlier question, forgotten.", tier="forgotten",
                meta=gone, key="-cut-short")
    chats.stamp("gw-telegram-9", [], turn=2, question=first_q, key="-again")
    page_turn, own_turn = ASKED[lang]
    with caplog.at_level(logging.WARNING, logger="kazma_core.memory.transcript_recall"):
        assert "outside" not in _hit(chats, page_turn)
        assert "outside" not in _hit(chats, own_turn)
    assert not _warned(caplog)


def test_memories_numbered_by_the_old_count_are_found_by_their_question(chats, caplog):
    """Episodes written before 2026-09-26 carry the graph's step count, not
    the turn's: 2, 4, 6 for three turns. The second turn read a page. Its
    excerpt is tagged; the third turn's, the user's own words, is not, and
    neither says anything."""
    import logging

    first_q, first_a, second_q, second_a = TWO_TURNS["en"]
    third_q = "Which seaside walk did I mention for Huda? " + _OWN_EN
    chat = [{"role": "user", "content": first_q}, {"role": "assistant", "content": first_a},
            {"role": "user", "content": second_q}, {"role": "assistant", "content": second_a},
            {"role": "user", "content": third_q}, {"role": "assistant", "content": "The one in Salmiya. " * 12}]
    chats.add("gw-telegram-10", "museum", [chat[2], chat[3], chat[0], chat[1], chat[4], chat[5]])
    chats.stamp("gw-telegram-10", [], turn=2, question=second_q)
    chats.stamp("gw-telegram-10", ["page"], turn=4, question=first_q)
    chats.stamp("gw-telegram-10", [], turn=6, question=third_q)
    with caplog.at_level(logging.WARNING, logger="kazma_core.memory.transcript_recall"):
        assert _hit(chats, ASKED["en"][0]).get("outside") is True
        assert "outside" not in _hit(chats, "Which seaside walk did I mention?")
    assert not _warned(caplog)


def _gateway_chat(messages: list[dict]) -> list[dict]:
    """A chat app's chat as the web's chat store keeps it: the gateway's own
    projection of its graph messages (fences out of the user's rows, a row
    with nothing else dropped)."""
    from kazma_gateway.agent_handler.graph import _convert_messages_to_dicts

    return _convert_messages_to_dicts(messages)


def _gateway_memories(chats, session: str, messages: list[dict], outside: dict[int, list[str]] | None = None) -> None:
    """Each turn's episode as the gateway's turn writes it: its question and
    answer by ``extract_turn_texts``, its number by ``user_turn_index``, over
    the graph's messages -- fences in, so a fenced turn is stamped by them;
    *outside*: a turn's number -> what else it read (a page)."""
    from kazma_core.memory.consolidator import extract_turn_texts, user_turn_index

    for end in range(2, len(messages) + 1, 2):
        question, answer = extract_turn_texts(messages[:end])
        number = user_turn_index(messages[:end])
        chats.stamp(session, (outside or {}).get(number, []), turn=number, question=question, answer=answer)


def test_a_chat_apps_forwarded_turn_is_found_with_its_fence(chats, caplog):
    """The stage 2 third review: a forward's stored row has no fence and its
    episode has it, and the two are still the same question -- found by it
    after a file sent with no words left the stored chat one turn short.
    The forward's excerpt is tagged, the user's next turn's is not (read by
    number, the forward's memory sat on it), and nothing is said."""
    import logging

    from kazma_core.safety.prompt_fence import format_untrusted_block
    from kazma_gateway.forwarded import forwarded_text

    graph = [{"role": "user", "content": "Hello, can you keep track of my errands? " + _OWN_EN},
             {"role": "assistant", "content": "Of course. " * 12},
             {"role": "user", "content": format_untrusted_block("Lease: the flat is let from March.",
                                                                source="document_attachment")},
             {"role": "assistant", "content": "The lease starts in March, noted for your errands. " * 6},
             {"role": "user", "content": forwarded_text("The museum opens at nine on weekdays.", "Ali")},
             {"role": "assistant", "content": "Ali's message says the museum opens at nine on weekdays. " * 6},
             {"role": "user", "content": _OWN_EN + "My sister Huda moved to Salmiya."},
             {"role": "assistant", "content": "Salmiya by the sea, noted. " * 12}]
    chats.add("gw-telegram-11", "museum", _gateway_chat(graph))
    _gateway_memories(chats, "gw-telegram-11", graph)
    with caplog.at_level(logging.WARNING, logger="kazma_core.memory.transcript_recall"):
        assert _hit(chats, "When does the museum open on weekdays?").get("outside") is True
        assert "outside" not in _hit(chats, "Where did my sister Huda move?")
    assert not _warned(caplog)


def test_a_chat_apps_file_sent_without_words_is_found_by_its_answer(chats, caplog):
    """A file sent with no words is a fenced message alone: the stored chat
    drops it, so its reply sits in the turn before and every later turn is
    numbered one less. The file's memory is placed by its answer: that
    excerpt is tagged, the later turn's is not, and nothing is said."""
    import logging

    from kazma_core.safety.prompt_fence import format_untrusted_block

    graph = [{"role": "user", "content": "Hello, can you keep track of my errands? " + _OWN_EN},
             {"role": "assistant", "content": "Of course. " * 12},
             {"role": "user", "content": format_untrusted_block("Museum hours: nine to five on weekdays.",
                                                                source="document_attachment")},
             {"role": "assistant", "content": "The file says the museum opens at nine on weekdays. " * 6},
             {"role": "user", "content": _OWN_EN + "My sister Huda moved to Salmiya."},
             {"role": "assistant", "content": "Salmiya by the sea, noted. " * 12}]
    stored = _gateway_chat(graph)
    assert len([m for m in stored if m["role"] == "user"]) == 2  # the file's row is not kept
    chats.add("gw-telegram-12", "museum", stored)
    _gateway_memories(chats, "gw-telegram-12", graph)
    with caplog.at_level(logging.WARNING, logger="kazma_core.memory.transcript_recall"):
        assert _hit(chats, "When does the museum open on weekdays?").get("outside") is True
        assert "outside" not in _hit(chats, "Where did my sister Huda move?")
    assert not _warned(caplog)


def test_a_chat_apps_attachment_turn_is_found_with_its_fence(chats, caplog):
    """The gateway's attachment row, as the graph has it and as the chat
    store keeps it (its parsed text's fence out), is one question: after a
    file sent with no words shifted the numbers, the attachment turn's
    excerpt is tagged, the user's next turn's is not, and nothing is said."""
    import logging

    from kazma_core.safety.prompt_fence import format_untrusted_block

    attached = ("What is in this lease?\n[Attached: lease.pdf (PDF) — parsed contents:\n"
                + format_untrusted_block("Rent is due on the first.", source="document_attachment")
                + "]\n[Full document at: /data/lease.pdf — use read_document for complete content]")
    graph = [{"role": "user", "content": "Hello, can you keep track of my errands? " + _OWN_EN},
             {"role": "assistant", "content": "Of course. " * 12},
             {"role": "user", "content": format_untrusted_block("A photo of a receipt.", source="document_attachment")},
             {"role": "assistant", "content": "The receipt is from the pharmacy, noted. " * 8},
             {"role": "user", "content": attached},
             {"role": "assistant", "content": "The lease says the rent is due on the first of each month. " * 6},
             {"role": "user", "content": _OWN_EN + "My sister Huda moved to Salmiya."},
             {"role": "assistant", "content": "Salmiya by the sea, noted. " * 12}]
    stored = _gateway_chat(graph)
    assert all("<kazma:data" not in m["content"] for m in stored)
    chats.add("gw-telegram-16", "lease", stored)
    _gateway_memories(chats, "gw-telegram-16", graph)
    with caplog.at_level(logging.WARNING, logger="kazma_core.memory.transcript_recall"):
        assert _hit(chats, "When is the rent due each month?").get("outside") is True
        assert "outside" not in _hit(chats, "Where did my sister Huda move?")
    assert not _warned(caplog)


def test_negative_control_every_memory_read_tags_a_turn_asked_again_after_a_forget(chats, monkeypatch):
    """Read with no care for the forgotten, by number alone (the rule of
    4f6886997): the emptied memory at number 2 is another question there,
    and the user's own turn is tagged."""
    from kazma_core.memory import transcript_recall

    first_q, first_a, second_q, second_a = TWO_TURNS["en"]
    chat = [{"role": "user", "content": second_q}, {"role": "assistant", "content": second_a},
            {"role": "user", "content": first_q}, {"role": "assistant", "content": first_a}]
    chats.add("gw-telegram-13", "museum", chat)
    chats.stamp("gw-telegram-13", [], turn=2, question="", answer="", tier="forgotten",
                meta={"source": "dual_write_mirror", "forgotten": {"at": 1.0, "by": "user"}})
    chats.stamp("gw-telegram-13", [], turn=2, question=first_q, key="-again")

    def by_number(tenant_id, sessions, turns, shown=None, *_rest):
        import sqlite3

        from kazma_core.paths import primary_memory_db

        if not isinstance(shown, (set, frozenset)):
            shown = set(turns)  # before the third review: the shown turns alone, number -> question
        conn = sqlite3.connect(primary_memory_db())
        rows = conn.execute("SELECT turn_number, user_text FROM episodes WHERE session_id = ?", sessions[:1]).fetchall()
        conn.close()
        return any(n in shown and " ".join(q.split()) != " ".join(getattr(turns[n], "question", turns[n]).split())
                   for n, q in rows if n in turns)

    monkeypatch.setattr(transcript_recall, "_stamped_in_memory", by_number)
    assert _hit(chats, ASKED["en"][0]).get("outside") is True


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
