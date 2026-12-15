"""A member's turn in a shared space is shown with the turn beside it
(2026-12, step 7 of the recall build).

Recall joined no neighbour in a shared space (``recall._with_neighbours``):
a member's follow-up ("and the harbour hotel is booked") was found by no
question and shown with no turn, and a turn's follow-up by another member
was left out. Each joined part is made under its own author (``recall._who``),
so the reason for keeping them apart was gone.

Through the real post-turn pipeline and the real ``recall``, with members
named in English and in Arabic:

* a follow-up is joined to the turn it goes on from, by the follow-up rule,
  whoever said either: the turn's follow-up after it, and the turn before a
  follow-up recall found, each part under its own author;
* a member's question (ending on "?" or "؟") is shown with the next turn
  when another member said it within five minutes -- its answer -- and an
  answer recall found with its question: "Where did we put the passports?" /
  "وين حطينا الجوازات؟", then "In the top drawer of the desk."

The rules, each tested:

* a joined turn is read in the asker's space, never another space's;
* the outside-text stamp of a joined turn marks the line;
* nothing is copied: a forgotten turn leaves its neighbour's line, and never
  comes back through the pairing;
* with Spaces off a space reads as one person's, joined as before;
* a personal space's block, and any block with Spaces off, is made as
  before: the pairing is never asked there.

Gate, with its negative controls: every statement the join runs reads the
asker's space, and the rows it joins only from the tiers recall reads.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.spaces import identity, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, bind_scope

TEAM = "team-p4"
OTHER = "other-p4"
NOURA, KHALID = "noura", "khalid"
AT = 1_780_000_000.0

#: The same chat in two languages: Noura's turn, Khalid's follow-up to it,
#: a question about the turn and one about the follow-up alone.
GROUPS = {
    "en": SimpleNamespace(
        names={NOURA: "Noura", KHALID: "Khalid"},
        trip="The Salalah trip leaves on the ninth from the old harbour.",
        follow="and the hotel is booked",
        asked="When does the Salalah trip leave?",
        asked_follow="Is the hotel booked?",
        question="Where did we put the passports?",
        reply="In the top drawer of the desk.",
        asked_question="Where are the passports?",
        asked_reply="What is in the top drawer?",
        statement="We put the passports somewhere safe",
    ),
    "ar": SimpleNamespace(
        names={NOURA: "نورة", KHALID: "خالد"},
        trip="رحلة صلالة تطلع يوم تسعة من الميناء القديم.",
        follow="خلاص احجز الفندق",
        asked="متى تطلع رحلة صلالة؟",
        asked_follow="هل حجزنا الفندق؟",
        question="وين حطينا الجوازات؟",
        reply="في الدرج الفوق حق المكتب.",
        asked_question="وين الجوازات؟",
        asked_reply="شنو في الدرج الفوق؟",
        statement="حطينا الجوازات في مكان آمن",
    ),
}


class _Bag:
    """A stand-in embedder: word stems counted, folded, over a shared base
    every text holds (``tests/test_memory_speakers.py``'s), so recall finds
    by shared words with no model."""

    model = "bag-of-words"
    dim = 96

    def encode(self, text: str) -> list[float]:
        from kazma_core.documents.arabic import fold_for_search

        vec = [0.0] * self.dim
        vec[0] = 2.0
        for word in re.findall(r"[^\W\d_]+", fold_for_search(str(text)).lower()):
            vec[1 + int(hashlib.md5(word.encode(), usedforsecurity=False).hexdigest(), 16) % (self.dim - 1)] += 1.0
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]


@pytest.fixture(params=sorted(GROUPS))
def group(request, tmp_path, monkeypatch):
    """A private memory store; a shared space of Noura and Khalid and a
    second space Khalid is in, named in the parameter's language; Spaces
    enforced."""
    from kazma_core.config_store import get_config_store
    from kazma_core.memory import dual_write
    from kazma_core.memory.schema_v2 import ensure_ops_schema, ensure_primary_schema

    lang = GROUPS[request.param]
    for var in ("KAZMA_MEMORY_ENFORCE_TENANT", "KAZMA_PRODUCTION", "KAZMA_MULTI_USER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_MEMORY_STATE_DB", str(tmp_path / "memory_state.db"))
    monkeypatch.setenv("KAZMA_MEMORY_OPS_DB", str(tmp_path / "memory_ops.db"))
    bag = _Bag()
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: bag)
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedding_model_name", lambda: bag.model)
    monkeypatch.setattr("kazma_core.memory.forget.chat_keys", lambda key, **_: [key] if key else [])
    get_config_store().delete(identity.REGISTRY_KEY)

    def people(reg: dict[str, Any]) -> None:
        for account, name in lang.names.items():
            reg["accounts"][account] = {"id": account, "name": name, "role": "member", "enabled": True}

    identity.update_registry(people)
    identity.create_space("Team", created_by=OWNER_ACCOUNT_ID, space_id=TEAM)
    identity.add_member(TEAM, NOURA)
    identity.add_member(TEAM, KHALID)
    identity.create_space("Other", created_by=OWNER_ACCOUNT_ID, space_id=OTHER)
    identity.add_member(OTHER, KHALID)
    db = sqlite3.connect(str(tmp_path / "memory_state.db"), check_same_thread=False)
    db.row_factory = sqlite3.Row
    ensure_primary_schema(db)
    ops = sqlite3.connect(str(tmp_path / "memory_ops.db"))
    ensure_ops_schema(ops)
    ops.commit()
    dual_write._reset_mirror()
    monkeypatch.setattr(scope, "_enforced", True)
    yield SimpleNamespace(db=db, lang=lang, name=lang.names)
    dual_write._reset_mirror()
    ops.close()
    db.close()
    get_config_store().delete(identity.REGISTRY_KEY)


def _say(account: str | None, session: str, text: str, *, n: int = 1, answer: str = "",
         space: str = TEAM, after: float = 60.0) -> str:
    """One turn through the real post-turn pipeline, said *after* seconds
    a turn (turn *n* at ``AT + n * after``); *answer* "" is a turn Kazma did
    not answer. Its episode's id."""
    from kazma_core.memory.consolidator import _run_turn_memory

    messages = [{"role": "user", "content": text}]
    if answer:
        messages.append({"role": "assistant", "content": answer})
    assert _run_turn_memory(messages, session_id=session, turn=n, tenant_id=space, at=AT + n * after,
                            said_by=account)
    from kazma_core.paths import primary_memory_db

    with sqlite3.connect(primary_memory_db()) as conn:
        row = conn.execute("SELECT id FROM episodes WHERE session_id = ? AND turn_number = ? AND tenant_id = ?",
                           (session, n, space)).fetchone()
    assert row, "the turn was not written"
    return str(row[0])


def _recall(question: str, asker: str | None, space: str = TEAM) -> tuple[list[Any], str]:
    """(the recalled turns, the block the model is given)."""
    from kazma_core.memory.recall import format_recall_block, recall

    res = recall(question, tenant_id=space, asker=asker, local_only=True, limit=5)
    assert not res.failed, res.degraded
    return list(res.episodes), format_recall_block(res)


def _line(hits: list[Any], text: str) -> Any:
    """The recalled turn whose line shows *text*'s first words."""
    head = " ".join(text.split()[:3])
    found = [h for h in hits if head in str(h.metadata.get("display") or "")]
    assert found, f"{head!r} is in no line: {[h.metadata.get('display') for h in hits]}"
    return found[0]


# ── Joined by the follow-up rule ───────────────────────────────────────────


def test_a_follow_up_by_another_member_is_joined_after_the_turn(group):
    """Noura's turn, then Khalid's follow-up: asked by Noura, her line shows
    his follow-up after it, under his name."""
    _say(NOURA, "trip", group.lang.trip)
    follow = _say(KHALID, "trip", group.lang.follow, n=2)
    hits, block = _recall(group.lang.asked, NOURA)
    hit = _line(hits, group.lang.trip)
    assert hit.metadata.get("joined") == [follow], hit.metadata
    shown = str(hit.metadata["display"])
    assert shown.startswith(f"User: {group.lang.trip[:20]}"), shown
    assert f"-> then: {group.name[KHALID]}: {group.lang.follow}" in shown, shown
    assert f"-> then: {group.name[KHALID]}: {group.lang.follow}" in block


def test_the_turn_before_a_follow_up_is_joined_under_its_author(group):
    """Recall found Khalid's follow-up alone (it says what the question
    asks): it is shown after the turn it goes on from, Noura's, under her
    name; asked by Khalid, his own part is "User:"."""
    trip = _say(NOURA, "trip", group.lang.trip)
    _say(KHALID, "trip", group.lang.follow, n=2)
    hits, _block = _recall(group.lang.asked_follow, KHALID)
    hit = _line(hits, group.lang.follow)
    assert hit.metadata.get("joined") == [trip], hit.metadata
    shown = str(hit.metadata["display"])
    assert shown.startswith(f"(before that: {group.name[NOURA]}: {group.lang.trip[:20]}"), shown
    assert f") User: {group.lang.follow}" in shown, shown


# ── The rules ──────────────────────────────────────────────────────────────


def test_a_joined_turn_is_read_in_the_askers_space(group):
    """The same chat's next turn in another space is never joined: the
    neighbours are read in the space recall reads. Control: the same turn in
    the asker's own space is joined."""
    _say(NOURA, "trip", group.lang.trip)
    _say(KHALID, "trip", group.lang.follow, n=2, space=OTHER)
    hits, block = _recall(group.lang.asked, NOURA)
    hit = _line(hits, group.lang.trip)
    assert not hit.metadata.get("joined") and "-> then:" not in str(hit.metadata["display"]), hit.metadata
    assert group.lang.follow not in block
    own = _say(KHALID, "trip", group.lang.follow, n=2)
    hits, _block = _recall(group.lang.asked, NOURA)
    assert _line(hits, group.lang.trip).metadata.get("joined") == [own]


def test_a_joined_turns_outside_stamp_marks_the_line(group):
    """A follow-up whose turn read outside text marks the line it is joined
    to as outside (``_mark_outside`` reads the joined ids). Control: the same
    follow-up unstamped leaves the line unmarked."""
    _say(NOURA, "trip", group.lang.trip)
    follow = _say(KHALID, "trip", group.lang.follow, n=2)
    hits, _block = _recall(group.lang.asked, NOURA)
    assert not _line(hits, group.lang.trip).metadata.get("outside")
    meta = json.loads(group.db.execute("SELECT metadata_json FROM episodes WHERE id = ?",
                                       (follow,)).fetchone()[0] or "{}")
    with group.db:
        group.db.execute("UPDATE episodes SET metadata_json = ? WHERE id = ?",
                         (json.dumps({**meta, "outside": ["web"]}), follow))
    hits, _block = _recall(group.lang.asked, NOURA)
    hit = _line(hits, group.lang.trip)
    assert hit.metadata.get("joined") == [follow] and hit.metadata.get("outside") is True, hit.metadata


def test_a_forgotten_neighbour_leaves_the_line(group):
    """Nothing is copied: once Khalid's follow-up is forgotten, Noura's line
    is shown without it, and nothing of it is in the block. Control: before
    the forget it was joined."""
    from kazma_core.memory.forget import forget_episode

    _say(NOURA, "trip", group.lang.trip)
    follow = _say(KHALID, "trip", group.lang.follow, n=2)
    hits, _block = _recall(group.lang.asked, NOURA)
    assert _line(hits, group.lang.trip).metadata.get("joined") == [follow]
    with bind_scope(TEAM, KHALID):
        assert forget_episode(follow, tenant_id=TEAM)["ok"]
    hits, block = _recall(group.lang.asked, NOURA)
    hit = _line(hits, group.lang.trip)
    assert not hit.metadata.get("joined"), hit.metadata
    assert group.lang.follow not in block and "-> then:" not in block, block


def test_with_spaces_off_the_space_is_one_persons_joined_as_before(group, monkeypatch):
    """Spaces not enforced: every space keeps the one ``user`` entry, so the
    follow-up is joined as a personal space's always was, "User:" and no
    member's name."""
    _say(NOURA, "trip", group.lang.trip)
    _say(KHALID, "trip", group.lang.follow, n=2)
    monkeypatch.setattr(scope, "_enforced", False)
    hits, block = _recall(group.lang.asked, NOURA)
    shown = str(_line(hits, group.lang.trip).metadata["display"])
    assert f"-> then: User: {group.lang.follow}" in shown, shown
    assert not any(name in block for name in group.name.values()), block


# ── A question and its answer ──────────────────────────────────────────────


def _pair(group, *, after: float = 60.0, replier: str | None = KHALID, question: str | None = None,
          space: str = TEAM) -> tuple[str, str]:
    """Noura's question, then the next turn of the chat (*replier*'s reply),
    *after* seconds apart. Their ids."""
    from kazma_core.memory.question_shape import is_follow_up

    assert not is_follow_up(group.lang.reply), "the reply must be joined by the pairing, not as a follow-up"
    asked = _say(NOURA, "papers", question or group.lang.question, after=after, space=space)
    return asked, _say(replier, "papers", group.lang.reply, n=2, after=after, space=space)


def test_a_members_question_is_shown_with_another_members_answer(group):
    asked, reply = _pair(group)
    hits, block = _recall(group.lang.asked_question, NOURA)
    hit = _line(hits, group.lang.question)
    assert hit.id == asked and hit.metadata.get("joined") == [reply], hit.metadata
    shown = str(hit.metadata["display"])
    assert shown.startswith(f"User: {group.lang.question}"), shown
    assert f"-> then: {group.name[KHALID]}: {group.lang.reply}" in shown, shown
    assert f"-> then: {group.name[KHALID]}: {group.lang.reply}" in block


def test_an_answer_is_shown_with_the_question_it_answers(group):
    asked, reply = _pair(group)
    hits, _block = _recall(group.lang.asked_reply, KHALID)
    hit = _line(hits, group.lang.reply)
    assert hit.id == reply and hit.metadata.get("joined") == [asked], hit.metadata
    shown = str(hit.metadata["display"])
    assert shown.startswith(f"(before that: {group.name[NOURA]}: {group.lang.question}) User: {group.lang.reply}"), \
        shown


@pytest.mark.parametrize(("after", "joined"), [(300.0, True), (301.0, False)])
def test_an_answer_is_one_said_within_five_minutes(group, after, joined):
    """The window is ``limits.ANSWER_WITHIN_S``: 300 seconds after the
    question is an answer, 301 is not."""
    _asked, reply = _pair(group, after=after)
    hits, _block = _recall(group.lang.asked_question, NOURA)
    assert (_line(hits, group.lang.question).metadata.get("joined") == [reply]) is joined


def test_an_answer_is_another_members(group):
    """Noura going on after her own question is no answer to it; a reply
    whose author was not recorded answers nothing either. Control: Khalid's
    reply is (the first test)."""
    for replier, session in ((NOURA, "own"), (None, "nobody")):
        _say(NOURA, session, group.lang.question)
        _say(replier, session, group.lang.reply, n=2)
    hits, block = _recall(group.lang.asked_question, NOURA)
    assert all(not h.metadata.get("joined") for h in hits), [h.metadata.get("display") for h in hits]
    assert group.lang.reply not in block


def test_a_turn_that_asks_nothing_has_no_answer(group):
    """The pairing reads a question by its mark: the same words said, not
    asked, are shown alone. Control: asked with "?" / "؟" (the first
    test)."""
    _pair(group, question=group.lang.statement)
    hits, block = _recall(group.lang.asked_question, NOURA)
    assert not _line(hits, group.lang.statement).metadata.get("joined")
    assert group.lang.reply not in block


@pytest.mark.parametrize(("text", "asks"), [
    ("Where did we put the passports?", True), ("وين حطينا الجوازات؟", True),
    ("Where did we put the passports?  ", True), ("We put the passports away.", False),
    ("حطينا الجوازات في الدرج.", False), ("", False), (None, False)])
def test_a_question_is_read_by_its_mark_in_both_languages(text, asks):
    from kazma_core.memory.question_shape import ends_in_question

    assert ends_in_question(text) is asks


def test_the_answer_is_read_in_the_askers_space(group):
    """The same chat's next turn in another space is never its answer.
    Control: the same reply in the asker's own space is (the first test)."""
    _say(NOURA, "papers", group.lang.question)
    _say(KHALID, "papers", group.lang.reply, n=2, space=OTHER)
    hits, block = _recall(group.lang.asked_question, NOURA)
    assert not _line(hits, group.lang.question).metadata.get("joined")
    assert group.lang.reply not in block


def test_an_answers_outside_stamp_marks_the_questions_line(group):
    """The answer read outside text: the question's line is marked, as by a
    joined follow-up (``_mark_outside`` reads the joined ids)."""
    _asked, reply = _pair(group)
    meta = json.loads(group.db.execute("SELECT metadata_json FROM episodes WHERE id = ?",
                                       (reply,)).fetchone()[0] or "{}")
    with group.db:
        group.db.execute("UPDATE episodes SET metadata_json = ? WHERE id = ?",
                         (json.dumps({**meta, "outside": ["web"]}), reply))
    hits, _block = _recall(group.lang.asked_question, NOURA)
    hit = _line(hits, group.lang.question)
    assert hit.metadata.get("joined") == [reply] and hit.metadata.get("outside") is True, hit.metadata


def test_a_forgotten_answer_never_comes_back_through_the_pairing(group):
    """Forgetting is final: once Khalid's answer is forgotten, Noura's
    question is shown alone and nothing of the answer is in the block; once
    her question is forgotten, his answer is shown alone. Controls: each was
    joined before its forget."""
    from kazma_core.memory.forget import forget_episode

    asked, reply = _pair(group)
    hits, _block = _recall(group.lang.asked_question, NOURA)
    assert _line(hits, group.lang.question).metadata.get("joined") == [reply]
    hits, _block = _recall(group.lang.asked_reply, KHALID)
    assert _line(hits, group.lang.reply).metadata.get("joined") == [asked]
    with bind_scope(TEAM, KHALID):
        assert forget_episode(reply, tenant_id=TEAM)["ok"]
    hits, block = _recall(group.lang.asked_question, NOURA)
    assert not _line(hits, group.lang.question).metadata.get("joined")
    assert group.lang.reply not in block and "-> then:" not in block, block
    _say(NOURA, "keys", group.lang.question)
    other = _say(KHALID, "keys", group.lang.reply, n=2)
    keys_question = str(group.db.execute("SELECT id FROM episodes WHERE session_id = 'keys' AND turn_number = 1")
                        .fetchone()[0])
    with bind_scope(TEAM, NOURA):
        assert forget_episode(keys_question, tenant_id=TEAM)["ok"]
    hits, block = _recall(group.lang.asked_reply, KHALID)
    hit = next(h for h in hits if h.id == other)
    assert not hit.metadata.get("joined") and "before that:" not in str(hit.metadata["display"]), hit.metadata


def test_with_spaces_off_a_question_has_no_answer_joined(group, monkeypatch):
    """Spaces not enforced: the space is one person's, so there is no
    other member to answer; the question is shown as before, alone."""
    _pair(group)
    monkeypatch.setattr(scope, "_enforced", False)
    hits, block = _recall(group.lang.asked_question, NOURA)
    assert not _line(hits, group.lang.question).metadata.get("joined")
    assert group.lang.reply not in block


def _spied(monkeypatch, verdict: bool) -> list[Any]:
    """``recall._answered`` replaced by one that answers *verdict* for any
    two turns, recording each call."""
    from kazma_core.memory import recall as recall_module

    calls: list[Any] = []

    def spy(question: Any, answer: Any) -> bool:
        calls.append((question, answer))
        return verdict

    monkeypatch.setattr(recall_module, "_answered", spy)
    return calls


@pytest.mark.parametrize("where", ["personal", "spaces off"])
def test_a_personal_space_and_spaces_off_never_ask_the_pairing(group, monkeypatch, where):
    """A personal space's block, and every block with Spaces off, is made as
    before: the pairing is never asked, so a block cannot change by it --
    byte for byte the same whether it would say yes or no. Negative control:
    the shared space asks it, and its block changes with the answer."""
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    if where == "personal":
        space, asker = OWNER_SPACE_ID, OWNER_ACCOUNT_ID
        _say(OWNER_ACCOUNT_ID, "papers", group.lang.question, space=space)
        _say(OWNER_ACCOUNT_ID, "papers", group.lang.reply, n=2, space=space)
    else:
        space, asker = TEAM, NOURA
        _pair(group)
        monkeypatch.setattr(scope, "_enforced", False)
    blocks = []
    for verdict in (True, False):
        calls = _spied(monkeypatch, verdict)
        _hits, block = _recall(group.lang.asked_question, asker, space=space)
        assert calls == [], f"the pairing was asked in a {where} space"
        blocks.append(block)
    assert blocks[0] == blocks[1]


def test_control_the_shared_space_asks_the_pairing(group, monkeypatch):
    _pair(group)
    blocks = []
    for verdict in (True, False):
        calls = _spied(monkeypatch, verdict)
        _hits, block = _recall(group.lang.asked_question, NOURA)
        assert calls, "the shared space's recall did not ask the pairing"
        blocks.append(block)
    assert blocks[0] != blocks[1] and group.lang.reply in blocks[0] and group.lang.reply not in blocks[1]


# ── Gate: the join reads the asker's space and recallable rows only ─────────


def _statements(source: str) -> list[str]:
    """Each SQL statement *source* runs (``conn.execute``'s first argument),
    its f-string parts written as ``{}``."""
    import ast
    import textwrap

    def flat(node: ast.AST) -> str:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            return "".join(flat(v) if isinstance(v, ast.Constant) else "{}" for v in node.values)
        if isinstance(node, ast.BinOp):
            return flat(node.left) + flat(node.right)
        return "{}"

    tree = ast.parse(textwrap.dedent(source))
    return [flat(n.args[0]) for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "execute" and n.args]


def _unfenced(source: str) -> list[str]:
    """The statements of *source* that read outside the asker's space, or
    read rows to join with no tier filter (a forgotten turn's tombstone)."""
    out = []
    for sql in _statements(source):
        if "(? IS NULL OR tenant_id = ?)" not in sql:
            out.append(f"no space filter: {sql}")
        if "user_text, assistant_text" in sql and "tier IN" not in sql:
            out.append(f"joins rows of any tier: {sql}")
    return out


def _join_source() -> str:
    import inspect

    from kazma_core.memory import recall as recall_module

    return inspect.getsource(recall_module._with_neighbours)


def test_every_statement_of_the_join_reads_the_askers_space_and_recallable_rows():
    source = _join_source()
    assert len(_statements(source)) >= 2, "the gate reads no statement of the join"
    assert _unfenced(source) == []


@pytest.mark.parametrize("planted", ["AND (? IS NULL OR tenant_id = ?) ORDER BY", "AND tier IN ({tiers}) "])
def test_control_a_planted_statement_without_its_filter_is_caught(planted):
    source = _join_source()
    assert planted in source
    cut = "ORDER BY" if planted.endswith("ORDER BY") else ""
    assert _unfenced(source.replace(planted, cut)), f"removing {planted!r} went unseen"


# ── Room by rank for another member's two-sided turn ────────────────────────

#: Khalid asked Kazma, and Kazma's long answer says the ferry's time past
#: the fixed bound a two-sided line kept (``limits.RECALL_SHOW_ANSWER``).
ROOMY = {
    "en": SimpleNamespace(
        asked="What should we pack for the Salalah trip?",
        answer="We talked about the garden, the weather and the week ahead. " * 8
        + "The ferry leaves at six from gate two.",
        fact="The ferry leaves at six from gate two",
        question="When does the ferry leave?",
    ),
    "ar": SimpleNamespace(
        asked="شنو نجهز لرحلة صلالة؟",
        answer="تكلمنا عن الحديقة والطقس والأسبوع القادم. " * 8 + "العبارة تطلع الساعة ست من البوابة الثانية.",
        fact="العبارة تطلع الساعة ست من البوابة الثانية",
        question="متى تطلع العبارة؟",
    ),
}


def _roomy_lang(group) -> SimpleNamespace:
    return ROOMY["en" if group.name[NOURA] == "Noura" else "ar"]


def test_another_members_two_sided_turn_gets_room_under_their_name(group):
    """Khalid's question and Kazma's long answer, asked about by Noura: the
    line is cut around the asked words, as the asker's own turn always was,
    so the ferry's time is in the block -- under Khalid's name, never
    "User:"."""
    from kazma_core.memory.limits import RECALL_SHOW_ANSWER

    lang = _roomy_lang(group)
    assert lang.answer.index(lang.fact) > RECALL_SHOW_ANSWER
    _say(KHALID, "pack", lang.asked, answer=lang.answer)
    hits, block = _recall(lang.question, NOURA)
    hit = _line(hits, lang.asked)
    assert hit.metadata.get("strength") != "weak", hit.metadata
    line = next(x for x in block.splitlines() if lang.asked[:15] in x)
    assert lang.fact in line, line
    assert f"{group.name[KHALID]}: {lang.asked[:15]}" in line and "User:" not in line, line


def test_control_the_askers_own_two_sided_turn_had_room_already(group):
    """The asker's own turn of both sides got room by rank before this
    change: the same turn, said by Noura and asked about by her."""
    lang = _roomy_lang(group)
    _say(NOURA, "pack", lang.asked, answer=lang.answer)
    _hits, block = _recall(lang.question, NOURA)
    line = next(x for x in block.splitlines() if lang.asked[:15] in x)
    assert lang.fact in line and f"User: {lang.asked[:15]}" in line, line


def test_a_personal_space_never_takes_room_by_the_kept_labels(group):
    """In a personal space every two-sided line is the asker's "User:" line,
    so room by rank is decided there as before: the kept labels
    (``recall._kept_who``) never decide a personal line. Negative control:
    in the shared space they decide Khalid's."""
    from kazma_core.memory.episode_text import is_two_sided, users_line
    from kazma_core.memory.recall import _labelled_again
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    def decided_by_labels(hit: Any) -> bool:
        shown = str(hit.metadata.get("display") or "")
        return _labelled_again(hit) and not (users_line(shown) or not is_two_sided(shown))

    lang = _roomy_lang(group)
    _say(OWNER_ACCOUNT_ID, "pack", lang.asked, answer=lang.answer, space=OWNER_SPACE_ID)
    _say(OWNER_ACCOUNT_ID, "pack", lang.question, n=2, answer=lang.fact, space=OWNER_SPACE_ID)
    hits, _block = _recall(lang.question, OWNER_ACCOUNT_ID, space=OWNER_SPACE_ID)
    assert hits and not any(decided_by_labels(h) for h in hits)
    _say(KHALID, "pack", lang.asked, answer=lang.answer)
    hits, _block = _recall(lang.question, NOURA)
    assert any(decided_by_labels(h) for h in hits)
