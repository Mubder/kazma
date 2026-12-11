"""A steer is part of the turn it steers, never a turn of its own (section
15 I and H2, 2026-12; section 28: the gate has a negative control).

A steer added mid-turn is stored as a user row: a chat app keeps the graph's
note ("[KAZMA STEER] ... words"), the web chat its "/steer words" row. Every
reader that split a stored chat into turns opened a turn on any user row, so
turn reconcile wrote a chat app's steer as a turn of its own -- the steer's
words and the turn's final answer, with no turn id -- and a forget of the
steered turn by its id did not reach it; the past chats' excerpt showed a
forgotten steered turn's final answer under the steer's number. Each probe in
English and Arabic, through the real reconcile and the real excerpt.
"""

from __future__ import annotations

import ast
import json
import time
from datetime import UTC, datetime

import pytest
from kazma_core.agent.steer import hard_steer_note, soft_steer_note
from kazma_core.memory import forget

from tests._keyword_gate import ROOT, product_sources
from tests._memory_plant import open_mem

LANGS = ["en", "ar"]
#: (question, steer, final answer, a word the steer alone holds, a word the answer alone holds)
TURN = {
    "en": ("plan my trip to Oslo next month", "and book a hotel near the station, my budget is 900",
           "Plan ready: hotel Grand Central, 880 a night.", "budget", "Grand"),
    "ar": ("خطط رحلتي إلى أوسلو الشهر الجاي", "واحجز فندق قرب المحطة، ميزانيتي ٩٠٠",
           "الخطة جاهزة: فندق السنترال، ٨٨٠ لليلة.", "ميزانيتي", "السنترال"),
}


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    yield from open_mem(tmp_path, monkeypatch)


def _iso(days_ago: float) -> str:
    return datetime.fromtimestamp(time.time() - days_ago * 86400, UTC).isoformat()


def _store(mem, messages: list[dict], *, session: str, thread: str) -> None:
    from kazma_ui.session_manager import ChatSession, SessionManager

    store = SessionManager(db_path=str(mem.dir / "chat_sessions.db"))
    try:
        store.put(ChatSession(session_id=session, tenant_id="default", thread_id=thread, title="t",
                              messages=messages))
    finally:
        store.close()


def _chat_app_turn(lang: str, *, uid: str = "", note=soft_steer_note) -> list[dict]:
    """A chat app's stored steered turn: its question (with its id since ids),
    the graph's steer note (never an id), the final answer."""
    q, steer, answer, _sw, _aw = TURN[lang]
    first = {"role": "user", "content": q, "ts": _iso(40)}
    if uid:
        first["turn_uid"] = uid
    return [first, {"role": "user", "content": note(steer), "ts": _iso(40 - 0.001)},
            {"role": "assistant", "content": answer}]


def _web_turn(lang: str) -> list[dict]:
    q, steer, answer, _sw, _aw = TURN[lang]
    return [{"role": "user", "content": q, "ts": _iso(40)},
            {"role": "user", "content": "/steer " + steer, "steer": True, "ts": _iso(40 - 0.001)},
            {"role": "assistant", "content": answer}]


def _reconcile(mem) -> int:
    from kazma_core.memory import turn_reconcile

    return int(turn_reconcile._reconcile(mem.db, ("", ""), time.monotonic() + 60, time.time())["turns_written"])


def _held(mem, word: str) -> set[str]:
    return {r[0] for r in mem.db.execute(
        "SELECT id FROM episodes WHERE tier != ? AND (user_text LIKE ? OR assistant_text LIKE ?)",
        (forget.FORGOTTEN_TIER, f"%{word}%", f"%{word}%")).fetchall()}


def _live(key: str, turn: int, question: str, answer: str, **kw) -> str:
    from kazma_core.memory.dual_write import mirror_episode

    eid = mirror_episode(session_id=key, turn_number=turn, user_text=question, assistant_text=answer,
                         created_at=time.time() - 40 * 86400 + 30, **kw)
    assert eid
    return eid


# ── turn reconcile ────────────────────────────────────────────────────────


@pytest.mark.parametrize("lang", LANGS)
def test_reconcile_writes_no_copy_of_a_steer_and_a_forget_leaves_nothing(mem, lang):
    """Since ids: the live copy holds the turn's id; the steer row holds
    none. Reconcile wrote the steer as a turn of its own, and forgetting the
    turn by its id left the steer's words and the final answer."""
    q, steer, answer, steer_word, answer_word = TURN[lang]
    key = "gw-telegram-41"
    _store(mem, _chat_app_turn(lang, uid="t" + "a" * 31), session=key, thread=key)
    live = _live(key, 2, f"{q}\n\n{steer}", answer, metadata={forget.TURN_UID: "t" + "a" * 31})
    assert _reconcile(mem) == 0
    assert _held(mem, steer_word) == {live} and _held(mem, answer_word) == {live}
    assert forget.forget_episode(live, tenant_id="default")["ok"]
    assert _reconcile(mem) == 0
    forget.converge()
    assert _held(mem, steer_word) == set() and _held(mem, answer_word) == set()


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("note", [soft_steer_note, hard_steer_note])
def test_a_steered_turn_forgotten_before_ids_is_not_written_back(mem, lang, note):
    """Before 1 December the live writer took the turn's last user message --
    the steer note -- for its question, numbered by the state (the steer
    counted). Forgotten through that copy, reconcile read the steer as a
    turn and wrote the forgotten final answer back."""
    _q, steer, answer, steer_word, answer_word = TURN[lang]
    key = "gw-telegram-42"
    _store(mem, _chat_app_turn(lang, note=note), session=key, thread=key)
    live = _live(key, 2, note(steer), answer)
    assert forget.forget_episode(live, tenant_id="default")["ok"]
    _reconcile(mem)
    forget.converge()
    assert _held(mem, answer_word) == set()
    assert _held(mem, steer_word) == set()


@pytest.mark.parametrize("lang", LANGS)
def test_a_web_steered_turn_forgotten_before_ids_is_not_written_back(mem, lang):
    """Since 1 December the live writer's question is the question with the
    steer's words; the web's stored "/steer" row closed the turn, and
    reconcile, missing that form, wrote the question back."""
    q, steer, answer, _sw, answer_word = TURN[lang]
    _store(mem, _web_turn(lang), session="s41", thread="th41")
    live = _live("s41", 2, f"{q}\n\n{steer}", answer)
    assert forget.forget_episode(live, tenant_id="default")["ok"]
    _reconcile(mem)
    forget.converge()
    assert _held(mem, q.split()[2]) == set() and _held(mem, answer_word) == set()


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("shape", ["chat_app", "web"])
def test_a_stored_steered_turn_is_one_turn_with_its_final_answer(lang, shape):
    from kazma_core.memory import turn_reconcile

    q, _steer, answer, _sw, _aw = TURN[lang]
    rows = _chat_app_turn(lang) if shape == "chat_app" else _web_turn(lang)
    rows += [{"role": "user", "content": "ok", "ts": _iso(39)}, {"role": "assistant", "content": "👍"}]
    turns = turn_reconcile._turns(rows)
    assert [(t[0], t[1], t[2]) for t in turns] == [(1, q, answer), (3, "ok", "👍")]
    assert [t[:2] for t in turn_reconcile.stored_turns(rows)] == [(1, q), (3, "ok")]


# ── the other readers of stored rows ──────────────────────────────────────


@pytest.mark.parametrize("lang", LANGS)
def test_the_past_chats_excerpt_hides_a_forgotten_steered_turn_whole(lang):
    from kazma_core.memory.transcript_recall import _without_turns

    _q, _steer, _answer, steer_word, answer_word = TURN[lang]
    uid = "t" + "b" * 31
    rows = [*_chat_app_turn(lang, uid=uid), {"role": "user", "content": "ok", "ts": _iso(39)},
            {"role": "assistant", "content": "👍"}]
    kept = _without_turns(json.dumps(rows, ensure_ascii=False), set(), {uid})
    assert steer_word not in kept and answer_word not in kept
    assert "👍" in kept
    # Before ids: the ledger names the live number (the steer counted) and
    # the live copy's question; the turn goes whole.
    sha = forget.question_sha(soft_steer_note(TURN[lang][1]))
    kept = _without_turns(json.dumps(_chat_app_turn(lang), ensure_ascii=False), {(2, sha)})
    assert answer_word not in kept and TURN[lang][0] not in kept


@pytest.mark.parametrize("lang", LANGS)
def test_a_steer_is_said_where_its_turn_was(lang):
    """A chat moved from another space keeps the turns asked since: a steer
    of a turn asked before goes with that turn."""
    from kazma_core.memory.chat_history import epoch_of, said_since

    rows = _chat_app_turn(lang)
    since = (epoch_of(rows[0]["ts"]) + epoch_of(rows[1]["ts"])) / 2
    assert said_since(rows, since) == []


@pytest.mark.parametrize("lang", LANGS)
def test_a_web_steer_keeps_its_turns_reads(lang):
    """The web's "/steer" row is no new turn: what the turn read before it
    (a file in its question) still stamps the turn."""
    from kazma_core.memory.outside_source import turn_sources

    q, steer, answer, _sw, _aw = TURN[lang]
    rows = [{"role": "user", "content": f"{q}\n\n[Attached file: plan.txt]"},
            {"role": "user", "content": "/steer " + steer, "steer": True}, {"role": "assistant", "content": answer}]
    assert turn_sources(rows) == ["file"]


@pytest.mark.parametrize("lang", LANGS)
def test_the_old_session_scan_reads_a_steered_turn_as_one(lang):
    import importlib.util

    spec = importlib.util.spec_from_file_location("scan_old_sessions", ROOT / "scripts" / "scan_old_sessions.py")
    scan = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scan)  # type: ignore[union-attr]
    q, _steer, answer, _sw, _aw = TURN[lang]
    assert [t[:2] for t in scan.extract_turns(_chat_app_turn(lang))] == [(q, answer)]


# ── the gate: every reader of stored rows asks the one rule ───────────────

#: Where stored chats are split into turns: the memory package and the
#: maintenance scripts that read stored chats.
READERS = ("kazma-core/kazma_core/memory/", "scripts/scan_old_sessions.py", "scripts/cleanup_live_leftovers.py")
#: What names the one rule in a function's source.
_THE_RULE = ("opens_turn", "is_steer_row")
#: Functions that walk messages comparing a role to "user" and read no
#: stored chat as turns, each with why.
DECLARED = {
    ("kazma-core/kazma_core/memory/consolidator.py", "user_turn_index"):
        "the live writer's number: every user message of the graph's state counted, a steer note "
        "included -- the number a live copy holds",
    ("kazma-core/kazma_core/memory/consolidator.py", "_times_asked"):
        "how many times the live conversation asked one question's text; a steer note never is that text",
    ("kazma-core/kazma_core/memory/history_import.py", "_pair"): "another assistant's export holds no steer rows",
    ("kazma-core/kazma_core/memory/outside_source.py", "turn_sources"):
        "reads one turn's messages, cut at its opening row by _this_turn, which asks the rule",
    ("kazma-core/kazma_core/memory/provenance.py", "latest_user_message"):
        "the running turn's newest message (the live state, for a tool write's provenance)",
    ("kazma-core/kazma_core/memory/question_shape.py", "earlier_user_texts"):
        "the live conversation's earlier messages, for the recall query",
    ("kazma-core/kazma_core/memory/question_shape.py", "turns_in_context"):
        "the live conversation's messages the model reads, to keep their memories out of recall",
    ("kazma-core/kazma_core/memory/rehydrate.py", "_legacy_turn_texts"):
        "reproduces the rule old rows were written with, to recover their text",
    ("kazma-core/kazma_core/memory/rehydrate.py", "_turn_texts"):
        "reproduces every place old rows took a turn's end, to recover their text",
}


def _role_is_user(node: ast.Compare) -> bool:
    sides = [node.left, *node.comparators]
    return (any(isinstance(s, ast.Constant) and s.value == "user" for s in sides)
            and any("role" in ast.unparse(s) for s in sides if not isinstance(s, ast.Constant)))


def _turn_splitters(source: str, path: str) -> set[tuple[str, str]]:
    """Functions with a loop that compare a row's role to "user" and never
    ask the one rule."""
    from tests._source_segment import source_segment

    found: set[tuple[str, str]] = set()
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not any(isinstance(n, (ast.For, ast.While, ast.comprehension)) for n in ast.walk(fn)):
            continue
        if any(isinstance(n, ast.Compare) and _role_is_user(n) for n in ast.walk(fn)):
            body = source_segment(source, fn) or ""
            if not any(word in body for word in _THE_RULE):
                found.add((path, fn.name))
    return found


def test_every_reader_that_splits_a_chat_into_turns_asks_whether_a_row_is_a_steer():
    found: set[tuple[str, str]] = set()
    for path in product_sources():
        rel = path.relative_to(ROOT).as_posix()
        if rel.endswith(".py") and rel.startswith(READERS) and path.exists():
            found |= _turn_splitters(path.read_text(encoding="utf-8"), rel)
    assert found == set(DECLARED), {"undeclared": sorted(found - set(DECLARED)),
                                    "gone": sorted(set(DECLARED) - found)}


def test_the_gate_sees_the_splitter_as_it_was():
    """Negative control: reconcile's turn splitter before 2026-12 -- a turn
    opened on any user row -- is caught; the same loop asking the rule is
    not."""
    planted = '''
def _turns(messages):
    out, index = [], 0
    for msg in messages:
        if msg.get("role") == "user":
            index += 1
            out.append((index, msg.get("content")))
    return out

def _turns_now(messages):
    out, index = [], 0
    for msg in messages:
        if opens_turn(msg):
            index += 1
            out.append((index, msg.get("content")))
    return out
'''
    assert _turn_splitters(planted, "planted") == {("planted", "_turns")}


def test_the_rule_knows_both_steer_rows():
    from kazma_core.agent.steer import is_steer_row, opens_turn, steer_row_words

    for lang in LANGS:
        steer = TURN[lang][1]
        for row in ({"role": "user", "content": soft_steer_note(steer)},
                    {"role": "user", "content": hard_steer_note(steer)},
                    {"role": "user", "content": "/steer " + steer, "steer": True},
                    {"role": "user", "content": "/steer! " + steer}):
            assert is_steer_row(row) and not opens_turn(row) and steer_row_words(row) == steer
        assert opens_turn({"role": "user", "content": steer}) and not is_steer_row({"role": "assistant",
                                                                                       "content": steer})
