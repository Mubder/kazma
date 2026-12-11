"""Finding 24 (step C2 of ``docs/plans/MEMORY_RECALL_FIXES_PLAN.md``): a
question about a member ranked the turns that say the member's name above
the turns the member wrote.

"What did Layla say about the concert?" brought back "Thanks Layla, you're
the best!", "Good morning Layla, welcome back!" and "Congratulations on the
promotion, Layla!" above Layla's own turn about the concert, in English; in
Arabic her turn was not shown at all. Episode ranking read only a turn's
text and its meaning, and a member rarely says her own name, while every
greeting says it -- in its words and in its meaning.

Two halves (``recall._episode_ranking_text``, ``recall._member_meaning``):
the author's name in a turn's ranking text, as a member's fact is ranked by
her name; and, for a question that names a member, her own turns also
judged by meaning without the names (the higher of the two), and -- only
when it asks what she said (``question_shape.asks_what_someone_said``) --
every other turn by the lower of the two. The name alone moved nothing on
bge-m3; judging every turn without the name lost q29 (the stage 2 review's
M1: the asker's own turn about another birthday came in), and the lower of
the two for every question lost q14 (another member's statement about him).
So no question of the set's first version scores below what it scored
before C2, and the ratchet's rebaseline refuses one that does
(``scripts/memory_bench.py``).

Gates, each with its negative control: every episode candidate's text is
made by the one helper; every function that builds episode candidates
applies ``_member_meaning``; facts and turns take their ranking names from
the one map. A personal space reads as before (dataset v5's locked scores,
``tests/test_memory_speakers.py``).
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
    author's name in the ranking text; *meaning*: the member's meaning)."""
    from kazma_core.memory import recall

    if not names:
        monkeypatch.setattr(recall, "_episode_ranking_text",
                            lambda u, a, s, m: " ".join(str(t) for t in (u, a, s) if t))
    if not meaning:
        monkeypatch.setattr(recall, "_member_meaning", lambda *args, **kwargs: None)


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
    # Outside a shared space's recall no name map and no meaning are held.
    assert recall._episode_ranking_text("q", "a", "", {"said_by": "a"}) == "q a"
    sims = {"e1": 0.4}
    recall._member_meaning("What did Layla say?", sims, {"e1": {"said_by": "a"}}, lambda ids, v: {"e1": 0.9})
    assert sims == {"e1": 0.4}


def _first_version(cases: dict[str, Any]) -> dict[str, Any]:
    """The speakers set as its first version held it: what each later
    version added is read from the set itself (``benchmark.speakers_as_of``,
    the one copy; the stage 2 re-review's Low)."""
    from kazma_core.memory.benchmark import speakers_as_of

    return speakers_as_of(cases, 1)


def _per_question(cases: dict[str, Any]) -> dict[str, dict[str, Any]]:
    from kazma_core.memory.benchmark import run_speaker_benchmark

    report = run_speaker_benchmark(cases, keep_results=True)
    return {r["id"]: {k: r.get(k) for k in ("hit", "rr", "precision")} for r in report["results"]}


def _lower(now: dict[str, dict[str, Any]], was: dict[str, dict[str, Any]]) -> dict[str, tuple[Any, Any]]:
    return {qid: (was[qid], got) for qid, got in now.items()
            if any((got.get(k) or 0) < (was[qid].get(k) or 0) for k in ("hit", "rr", "precision"))}


def test_no_question_of_the_first_version_scores_lower_than_before_c2(replayed, monkeypatch):
    """The stage 2 review's M1: judged without the name for every turn,
    q29 ("متى عيد ميلاد ليلى؟") fell from precision 1.0 to 0.667 on the first
    version's own data -- the asker's own turn about another birthday came
    in -- and the rebaseline for v2 hid it."""
    from kazma_core.memory.benchmark import load_speakers

    cases = _first_version(load_speakers())
    now = _per_question(cases)
    with monkeypatch.context() as m:
        _before_c2(m)
        was = _per_question(cases)
    assert _lower(now, was) == {}
    # q29 keeps the first version's own score (9c0dcec0f: 0.667).
    assert now["q29"]["precision"] == 1.0
    # It moved some: q13 and q37 rank better.
    assert now["q37"]["rr"] > was["q37"]["rr"]


def test_control_judging_every_turn_without_the_name_loses_q29(replayed, monkeypatch):
    from kazma_core.memory import recall
    from kazma_core.memory.benchmark import load_speakers

    cases = _first_version(load_speakers())
    with monkeypatch.context() as m:
        _before_c2(m)
        was = _per_question(cases)

    def every_turn(query, sims, metadata, similar):
        held = recall._TURN_MEANING.get()
        if held is None:
            return
        qvec = recall._encode_query(held[1])
        sims.update({eid: float(sim) for eid, sim in (similar(list(metadata), qvec) or {}).items()
                     if sim is not None and sims.get(eid) is not None})

    monkeypatch.setattr(recall, "_member_meaning", every_turn)
    assert "q29" in _lower(_per_question(cases), was)


#: The questions of the stage 2 re-review's M2, which the first rule (any
#: word of saying anywhere) read as asking for a member's words.
NOT_HER_WORDS = [
    "Tell me when Omar's birthday is", "Can you tell me where Layla works?", "What's Omar's share of the rent?",
    "Can I ask where Sara lives?", "متى رد عمر من السفر؟", "كتب ليلى وين؟",
]


#: Each pair the same question (the stage 2 second review's M2, §57).
NOT_SAYING = [
    "Does Layla share the rent?", "هل تشارك ليلى الإيجار؟",
    "Did Omar write the report?", "هل كتب عمر التقرير؟",
    "What did Sara write about the trip?", "ايش كتبت سارة عن الرحلة؟",
    "Did Layla reply to the landlord?", "هل ردت ليلى على المالك؟",
    "Did Omar ask for a raise?", "هل سأل عمر عن زيادة؟",
    "Did I ask Omar about the trip?", "سألت عمر عن الرحلة؟",
    "Did I mention Layla?", "ذكرت ليلى؟",
]
#: A word of saying whose speaker is "they" or "you": the member named is
#: what was said, not who said it (the stage 2 third review's M1). Pairs.
THEY_OR_YOU = [
    "They told me Omar got married?", "قالوا لي عمر تزوج؟",
    "What did they say about Omar?", "عمر شنو قالوا عنه؟",
    "Do they say Layla is travelling?", "يقولون ليلى مسافرة؟",
    "Are you saying Layla is coming tomorrow?", "تقول ليلى جاية بكرة؟",
    "Are you telling me Sara is back?", "تحكي سارة رجعت؟",
]
#: The member spoken to, not the speaker (the third review's M1). Pairs.
SPOKEN_TO = [
    "Omar, say hi to Layla", "عمر، قل مرحبا لليلى",
    "Layla, what did your mother say?", "ليلى، شنو قالت أمك؟",
    "Hey Layla what did your mother say?", "يا ليلى شنو قالت أمك؟",
]
#: A form that is also "you", with the member's name before it: her words.
NAME_FIRST = [
    "Does Layla say she is coming tomorrow?", "ليلى تقول إنها جاية بكرة؟",
    "What does Sara tell about the trip?", "سارة شنو تحكي عن الرحلة؟",
]


def _names() -> set[str]:
    return set(_genders())


def _genders() -> dict[str, str]:
    """Each member's name words and their recorded gender."""
    from kazma_core.memory.speakers import _words

    return {w: gender for name, gender in (("Layla", "f"), ("ليلى", "f"), ("Omar", "m"), ("عمر", "m"),
                                           ("Sara", "f"), ("سارة", "f")) for w in _words(name)}


@pytest.mark.parametrize(("question", "said"), [
    ("What did Layla say about the concert?", True), ("شنو قالت ليلى عن الحفلة؟", True),
    ("What did Omar tell you about the trip?", True), ("ايش حكت سارة عن الرحلة؟", True),
    ("Did Layla ever say anything about the concert?", True), ("شنو قالت لك ليلى؟", True), ("ليلى شنو قالت؟", True),
    ("When is Omar's birthday?", False), ("متى عيد ميلاد عمر؟", False),
    ("Do you remember Layla's car?", False), ("تذكر سيارة ليلى؟", False),
    ("قل لي متى عيد ميلاد عمر", False), ("خبرني متى عيد ميلاد عمر", False), ("شنو قلت لليلى؟", False),
    *((question, False) for question in NOT_HER_WORDS),
    # The second review's M2: a verb that as often does something else, and
    # an Arabic form that is also "I", are no one's words in either language.
    *((question, False) for question in NOT_SAYING),
    # The third review's M1: "they" and "you" said it, or the member is the
    # one spoken to; a form that is also "you" with her name before it.
    *((question, False) for question in THEY_OR_YOU),
    *((question, False) for question in SPOKEN_TO),
    *((question, True) for question in NAME_FIRST),
])
def test_a_question_that_asks_what_someone_said(question, said):
    from kazma_core.memory.question_shape import asks_what_someone_said

    assert asks_what_someone_said(question, _names(), _genders()) is said


def _rule_of_4f6886997(question: str, names: set[str]) -> bool:
    """The rule of 4f6886997, as it was: "they" and "you" forms of saying,
    either side of the name, and no clause, calling or later subject read."""
    from kazma_core.documents.arabic import fold_for_search
    from kazma_core.memory.question_shape import _ASKING_AR, _BETWEEN_AR, _BETWEEN_EN
    from kazma_core.memory.speakers import _words

    said = {fold_for_search(w).lower() for w in (
        "say says said saying tell tells told "
        "قال قالت قالو قالوا يقول تقول يقولون قاله قالته قالها قالتها حكى حكت يحكي تحكي").split()}
    words = _words(question)

    def is_name(at: int) -> bool:
        return 0 <= at < len(words) and words[at] in names

    for i, word in enumerate(words):
        if word not in said:
            continue
        if word.isascii():
            if is_name(i - 1) or (is_name(i - 2) and words[i - 1] in _BETWEEN_EN):
                return True
        elif (is_name(i + 1) or is_name(i - 1) or (is_name(i + 2) and words[i + 1] in _BETWEEN_AR)
              or (is_name(i - 2) and words[i - 1] in _ASKING_AR)):
            return True
    return False


def test_negative_control_every_form_either_side_of_the_name_reads_their_words_as_hers():
    """The rule of 4f6886997 reads every "they"/"you" form and every member
    spoken to as the member's words; today's reads none."""
    from kazma_core.memory.question_shape import asks_what_someone_said

    arabic = [q for q in [*THEY_OR_YOU, *SPOKEN_TO] if not q.isascii() and "قل مرحبا" not in q]
    assert all(_rule_of_4f6886997(q, _names()) for q in arabic), arabic
    assert _rule_of_4f6886997("Omar, say hi to Layla", _names())
    assert not any(asks_what_someone_said(q, _names(), _genders()) for q in [*arabic, "Omar, say hi to Layla"])


def test_negative_control_any_word_of_saying_reads_every_question_as_her_words():
    """The rule of 793b8a481: a word of saying anywhere, the name or not."""
    import re

    from kazma_core.documents.arabic import fold_for_search

    said = {fold_for_search(w).lower() for w in ("tell", "share", "ask", "رد", "كتب")}
    assert all(any(w in said for w in re.findall(r"\w+", fold_for_search(q).lower())) for q in NOT_HER_WORDS)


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
    """Functions that build an episode candidate whose text the helper did
    not make, or that judge its meaning without ``_member_meaning``."""
    found = []
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or fn.name in NOT_TURNS:
            continue
        built = _calls(fn, "_Candidate")
        for call in built:
            text = next((k.value for k in call.keywords if k.arg == "text"), None)
            if text is None or not _made_by_helper(text, fn):
                found.append(f"{fn.name}:{call.lineno}:text")
        if built and not _calls(fn, "_member_meaning"):
            found.append(f"{fn.name}:meaning")
    return found


def test_every_turn_is_ranked_by_the_one_helper():
    assert _unranked_turns(RECALL.read_text(encoding="utf-8")) == []


def test_negative_control_a_turn_ranked_past_the_helper_is_found():
    planted = ("def _new_lane(rows, query):\n"
               "    qvec = _encode_query(query)\n"
               "    return [_Candidate(id=r[0], text=' '.join(r[1:4]), created_at=0.0, similarity=None,\n"
               "                       by_meaning=False) for r in rows]\n")
    assert _unranked_turns(planted) == ["_new_lane:3:text", "_new_lane:meaning"]


def test_the_declared_functions_are_there():
    names = {fn.name for fn in ast.walk(ast.parse(RECALL.read_text(encoding="utf-8")))
             if isinstance(fn, ast.FunctionDef)}
    assert set(NOT_TURNS) | {"_rank_episodes_by_evidence", "_pg_primary_episodes"} <= names
    # Both episode lanes build candidates and apply the member's meaning.
    lanes = {fn.name for fn in ast.walk(ast.parse(RECALL.read_text(encoding="utf-8")))
             if isinstance(fn, ast.FunctionDef) and _calls(fn, "_member_meaning")}
    assert {"_rank_episodes_by_evidence", "_pg_primary_episodes"} <= lanes


def test_the_postgres_lane_judges_a_members_turns_when_the_first_lookup_fails(monkeypatch, caplog):
    """The stage 2 re-review's Low: on the Postgres-primary lane the index's
    two lookups shared one handler, at DEBUG: when scoring the turns only
    their words found raised, a named member's turns were not judged
    without her name, and nothing said so. Each runs on its own, and a
    failure is a WARNING."""
    import logging
    from types import SimpleNamespace

    from kazma_core.memory import recall

    calls: list[list[str]] = []

    class Index:
        def similarities(self, vector, ids, *, tenant_id, kind):
            calls.append(list(ids))
            if len(calls) == 1:
                raise RuntimeError("the index is busy")
            return {i: 0.5 for i in ids}

    judged: list[dict] = []
    row = {"id": "e1", "user_text": "The concert is at eight.", "assistant_text": "Noted.",
           "metadata_json": {"source": "dual_write_mirror", "said_by": "layla"}, "created_at": 1.0}
    monkeypatch.setattr(recall, "_encode_query", lambda _q: [1.0, 0.0])
    monkeypatch.setattr(recall, "_available_vector_backend", lambda: Index())
    monkeypatch.setattr(recall, "_backend_search", lambda *a, **k: [])
    monkeypatch.setattr(recall, "_reranking", lambda: False)
    monkeypatch.setattr("kazma_core.memory.state_backend.search_state_episodes", lambda *a, **k: [row])
    monkeypatch.setattr(recall, "_primary_period_rows", lambda *a: [])
    monkeypatch.setattr(recall, "_locally_forgotten", lambda rows, tenant_id: set())
    monkeypatch.setattr(recall, "_member_meaning",
                        lambda query, sims, metadata, similar: judged.append(similar(["e1"], [0.0, 1.0])))
    monkeypatch.setattr(recall, "_primary_episodes_as_local", lambda ranked, *a, **k: ranked)
    with caplog.at_level(logging.WARNING, logger="kazma_core.memory.recall"):
        recall._pg_primary_episodes("What did Layla say about the concert?", tenant_id="team", limit=5,
                                    state_backend=SimpleNamespace(), explain=False)
    assert judged == [{"e1": 0.5}]
    assert [r.levelno for r in caplog.records if "could not score" in r.getMessage()] == [logging.WARNING]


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
