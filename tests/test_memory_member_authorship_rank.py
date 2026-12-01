"""Finding 24 (step C2 of ``docs/plans/MEMORY_RECALL_FIXES_PLAN.md``): a
question about a member ranked the turns that say the member's name above
the turns the member wrote.

"What did Layla say about the concert?" brought back "Thanks Layla, you're
the best!", "Good morning Layla, welcome back!" and "Congratulations on the
promotion, Layla!" above Layla's own turn about the concert, in English; in
Arabic her turn was not shown at all. Episode ranking read only a turn's
text and its meaning, and a member rarely says her own name, while every
greeting says it -- in its words and in its meaning.

The plan's fix -- the author's name in a turn's ranking text, as a member's
fact is ranked by her name -- was built and measured on the speakers set
(v2, bge-m3's recorded vectors) and moved nothing by itself: Layla's turn
gained the name's word, but the greetings' meaning stayed far nearer the
question (lift 0.17-0.21 against 0.07). So for a question that names a
member, a turn's meaning is judged against the question without the names
it says (``recall._turn_meaning``, ``speakers.Room.without_names``): the
name is weighed by words alone -- the name a turn says, and its author's
(``recall._episode_ranking_text``). Then her own turn ranks first in both
languages, and the speakers set loses nothing (``tests/test_memory_speakers
.py``'s ratchet, re-locked for v2).

Gates, each with its negative control: every episode candidate's text is
made by the one helper; every place the episode lane encodes the question
goes through ``_turn_meaning`` (facts and summaries declared); facts and
turns take their ranking names from the one map. A personal space reads as
before (dataset v5's locked scores, ``tests/test_memory_speakers.py``).
"""

from __future__ import annotations

import ast
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
RECALL = REPO / "kazma-core" / "kazma_core" / "memory" / "recall.py"
V5_VECTORS = REPO / "tests" / "fixtures" / "memory_bench" / "vectors.npz"
SPEAKER_VECTORS = REPO / "tests" / "fixtures" / "memory_bench" / "speakers_vectors.npz"
#: The speakers set's questions about what a member said (v2), and the
#: greetings by others that say her name.
CASES = {"en": ("q38", {"e02#1", "e03#1", "e04#1"}), "ar": ("q39", {"r02#1", "r03#1", "r04#1"})}


@pytest.fixture()
def replayed(monkeypatch):
    from kazma_core.memory.benchmark import SpeakerReplay

    replay = SpeakerReplay(V5_VECTORS, SPEAKER_VECTORS)
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: replay)
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedding_model_name", lambda: replay.model)
    return replay


def _turns_shown(question_id: str) -> tuple[list[str], list[str]]:
    """(the turns recall shows for the speakers set's question, in order --
    as the set names them, "e01#1" --; its gold), the question asked as its
    asker in the set's own store."""
    from kazma_core.memory import benchmark, speakers
    from kazma_core.memory.recall import recall
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    cases = benchmark.load_speakers()
    people = benchmark.speakers_room(cases)
    question = next(q for q in cases["questions"] if q["id"] == question_id)
    fd, path = tempfile.mkstemp(prefix="kazma-c2-", suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        with speakers.private_room(people):
            ensure_primary_schema(conn)
            names = {v: k for k, v in benchmark._seed_speakers(conn, cases, people)["refs"].items()}
            res = recall(question["text"], conn=conn, tenant_id=benchmark.SPEAKERS_TENANT, limit=5,
                         local_only=True, asker=cases["members"][question["by"]]["account"])
        return [names.get(h.id, h.id) for h in res.episodes], list(question["gold"])
    finally:
        conn.close()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(path + suffix)
            except OSError:
                pass


def _before_c2(monkeypatch, *, meaning: bool = False, names: bool = False) -> None:
    """Recall as it ranked before C2, or with one half of it (*names*: the
    author's name in the ranking text; *meaning*: the question without the
    names)."""
    from kazma_core.memory import recall

    if not names:
        monkeypatch.setattr(recall, "_episode_ranking_text",
                            lambda u, a, s, m: " ".join(str(t) for t in (u, a, s) if t))
    if not meaning:
        monkeypatch.setattr(recall, "_turn_meaning", lambda q: q)


@pytest.mark.parametrize("lang", sorted(CASES))
def test_a_members_own_turn_ranks_first_when_asked_what_she_said(replayed, lang):
    qid, greetings = CASES[lang]
    shown, gold = _turns_shown(qid)
    assert shown and shown[0] == gold[0], shown
    assert not greetings & set(shown[: shown.index(gold[0])]), shown


@pytest.mark.parametrize("lang", sorted(CASES))
def test_control_before_c2_the_greetings_rank_above_her_turn(replayed, monkeypatch, lang):
    qid, greetings = CASES[lang]
    _before_c2(monkeypatch)
    shown, gold = _turns_shown(qid)
    assert shown and shown[0] in greetings, shown
    assert gold[0] not in shown or shown.index(gold[0]) > min(shown.index(g) for g in greetings if g in shown)


def test_control_the_name_in_the_ranking_text_alone_does_not_move_it(replayed, monkeypatch):
    """Why the meaning half: the plan's design alone (the author's name in
    the ranking text) leaves the greetings above her turn on bge-m3."""
    qid, greetings = CASES["en"]
    _before_c2(monkeypatch, names=True)
    shown, gold = _turns_shown(qid)
    assert shown[0] in greetings and shown.index(gold[0]) > 0, shown


def test_the_question_without_the_names_it_says():
    from kazma_core.memory import benchmark

    people = benchmark.speakers_room(benchmark.load_speakers())
    layla = next(a for a, m in people.members.items() if m.name == "Layla")
    sara = next(a for a, m in people.members.items() if m.name == "Sara")
    assert people.without_names("What did Layla say about the concert?", {layla}) == "What did say about the concert?"
    assert people.without_names("What is Layla's new car?", {layla}) == "What is new car?"
    assert people.without_names("شنو قالت ليلى عن الحفلة؟", {layla}) == "شنو قالت عن الحفلة؟"
    assert people.without_names("سارة وليلى وين راحوا؟", {layla, sara}) == "وين راحوا؟"
    # Only the members named; a question that is nothing but a name stays.
    assert people.without_names("Did Sara see Layla?", {layla}) == "Did Sara see?"
    assert people.without_names("Layla?", {layla}) == "Layla?"


def test_a_personal_space_reads_as_before():
    from kazma_core.memory import recall
    from kazma_core.memory.speakers import Member, Room

    personal = Room(space="p", shared=False, members={"a": Member(account="a", name="Layla")})
    assert personal.without_names("What did Layla say?", {"a"}) == "What did Layla say?"
    # Outside a shared space's recall no name map and no meaning text are held.
    assert recall._episode_ranking_text("q", "a", "", {"said_by": "a"}) == "q a"
    assert recall._turn_meaning("What did Layla say?") == "What did Layla say?"


def test_a_turns_ranking_text_carries_its_authors_name_only_in_a_shared_space():
    from kazma_core.memory import recall

    token = recall._ENTRY_NAMES.set({"member_layla": "layla"})
    try:
        assert recall._episode_ranking_text("The concert is at eight.", "Noted.", "",
                                            '{"said_by": "layla"}') == "The concert is at eight. Noted. layla"
        assert recall._episode_ranking_text("Thanks Layla!", "", "", {"said_by": "sara"}) == "Thanks Layla!"
        assert recall._episode_ranking_text("q", "", "", None) == "q"
    finally:
        recall._ENTRY_NAMES.reset(token)


# ── The gates ───────────────────────────────────────────────────────────────

#: Candidates that are not a turn, and why their text is their own.
NOT_TURNS = {
    "_belief_candidate": "a fact: ranked by _format_belief_text, a member's under her name (_entry_names)",
    "_recall_summaries": "a summary: written by Kazma, no member's turn",
}
#: Where the question is encoded whole: facts (``_whose_facts`` chooses
#: whose they are, and a fact is embedded as "user ...") and summaries.
WHOLE_QUESTION = {"_pg_primary_beliefs", "_recall_beliefs", "_belief_dense_scored", "_recall_summaries"}


def _calls(fn: ast.AST, name: str) -> list[ast.Call]:
    return [n for n in ast.walk(fn) if isinstance(n, ast.Call)
            and (getattr(n.func, "id", None) == name or getattr(n.func, "attr", None) == name)]


def _made_by_helper(value: ast.AST, fn: ast.AST) -> bool:
    if isinstance(value, ast.Call) and getattr(value.func, "id", None) == "_episode_ranking_text":
        return True
    if isinstance(value, ast.Name):
        return any(isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == value.id for t in n.targets)
                   and isinstance(n.value, ast.Call) and getattr(n.value.func, "id", None) == "_episode_ranking_text"
                   for n in ast.walk(fn))
    return False


def _unranked_turns(source: str) -> list[str]:
    """Functions that build a candidate whose text the helper did not make,
    or encode the question for turns past ``_turn_meaning``."""
    found = []
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for call in _calls(fn, "_Candidate"):
            text = next((k.value for k in call.keywords if k.arg == "text"), None)
            if fn.name not in NOT_TURNS and (text is None or not _made_by_helper(text, fn)):
                found.append(f"{fn.name}:{call.lineno}:text")
        for call in _calls(fn, "_encode_query"):
            arg = call.args[0] if call.args else None
            through = isinstance(arg, ast.Call) and getattr(arg.func, "id", None) == "_turn_meaning"
            if fn.name not in WHOLE_QUESTION and fn.name != "_encode_query" and not through:
                found.append(f"{fn.name}:{call.lineno}:meaning")
    return found


def test_every_turn_is_ranked_by_the_one_helper():
    assert _unranked_turns(RECALL.read_text(encoding="utf-8")) == []


def test_negative_control_a_turn_ranked_past_the_helper_is_found():
    planted = ("def _new_lane(rows, query):\n"
               "    qvec = _encode_query(query)\n"
               "    return [_Candidate(id=r[0], text=' '.join(r[1:4]), created_at=0.0, similarity=None,\n"
               "                       by_meaning=False) for r in rows]\n")
    assert _unranked_turns(planted) == ["_new_lane:3:text", "_new_lane:2:meaning"]


def test_the_declared_functions_are_there():
    names = {fn.name for fn in ast.walk(ast.parse(RECALL.read_text(encoding="utf-8")))
             if isinstance(fn, ast.FunctionDef)}
    assert set(NOT_TURNS) | WHOLE_QUESTION <= names


def _name_maps(source: str) -> dict[str, Any]:
    tree = ast.parse(source)
    readers = sorted({fn.name for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef) and _calls(fn, "_entry_names")
                      and fn.name != "_entry_names"})
    made = [ast.unparse(c) for c in _calls(tree, "ranking_names")]
    return {"readers": readers, "made": made}


def test_facts_and_turns_take_their_names_from_one_map():
    maps = _name_maps(RECALL.read_text(encoding="utf-8"))
    assert maps["readers"] == ["_episode_ranking_text", "_format_belief_text"]
    assert maps["made"] == ["people.ranking_names()"]


def test_negative_control_a_second_name_map_is_found():
    planted = ("def recall(people):\n    a = people.ranking_names()\n    b = people.ranking_names()\n"
               "def _turn_names():\n    return {m: m for m in other_names()}\n")
    assert len(_name_maps(planted)["made"]) == 2
