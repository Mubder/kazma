"""GroupMemBench the product's way (the memory plan's W9, ``scripts/groupmembench_bench.py``),
on a two-channel conversation of our own in GroupMemBench's shape, with a scripted
model: no dataset text, no model call, no embedder.

* The mapping (written before the first run): the questions name no channel, so
  the domain is one shared space of its posters and an asker. Each message is a
  turn by its poster, written by the real quick pass and the product's deep-pass
  task, and "I" is filed under that poster's own entry. A role is not a name.
  Control: the same messages in a personal space file both people's "I" as the
  one ``user``.
* Dated messages keep their timestamps; an undated one is a minute later.
* The two channel stores, written together, stay apart until they are merged,
  and the asker's recall block then shows both posters and nobody as "user".
* The benchmark's judge reads ``Final: Correct``. ``Final: Incorrect`` is a miss
  (it contains the word "correct": the control). Abstention is judged the same
  way. A reader error is counted apart, and the page refuses a file that does
  not say so.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def gmb():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import groupmembench_bench
    finally:
        sys.path.pop(0)
    return groupmembench_bench


def _channels() -> dict:
    return {
        "Ward Rounds": [
            {"msg_node": "Msg_2", "content": "I live in Lisbon these days.", "author": "User_1",
             "role": "Nurse Leader", "timestamp": "2025-07-09T00:41:26", "reply_to": None,
             "phase_name": "Start", "topic": "Home"},
        ],
        "Pharmacy": [
            {"msg_node": "Msg_9", "content": "I work as a dentist at a small clinic.", "author": "User_2",
             "role": "Nurse Leader", "timestamp": "2025-07-10T01:00:00", "phase_name": "Start", "topic": "Work"},
        ],
    }


def _questions(folder: Path, lines: dict[str, str]) -> None:
    qdir = folder / "questions"
    qdir.mkdir(parents=True, exist_ok=True)
    for kind in ("multi_hop", "knowledge_update", "temporal", "user_implicit", "term_ambiguity", "abstention"):
        (qdir / f"{kind}.jsonl").write_text(lines.get(kind, ""), encoding="utf-8")


def test_dated_messages_keep_their_time_and_an_undated_one_is_a_minute_later(gmb):
    late_first = {"Ward": [
        {"msg_node": "Msg_2", "content": "Later.", "author": "User_1", "timestamp": "2025-07-09T00:41:26"},
        {"msg_node": "Msg_1", "content": "Earlier.", "author": "User_1", "timestamp": "2025-07-09T00:40:26"},
    ]}
    rows = gmb.history_rows(late_first)
    assert [row["msg_node"] for row in rows] == ["Msg_1", "Msg_2"]
    assert rows[0]["row"]["created_at"] == datetime(2025, 7, 9, 0, 40, 26, tzinfo=UTC).timestamp()
    assert rows[1]["row"]["created_at"] - rows[0]["row"]["created_at"] == 60
    assert rows[0]["row"]["assistant_text"] == ""
    assert rows[0]["row"]["meta"]["said_by"] == "gmb_user_1"
    undated = {"Ward": [
        {"msg_node": "Msg_1", "content": "First.", "author": "User_1", "timestamp": "2025-07-09T00:40:26"},
        {"msg_node": "Msg_2", "content": "Next.", "author": "User_2"},
    ]}
    rows = gmb.history_rows(undated)
    assert [row["msg_node"] for row in rows] == ["Msg_1", "Msg_2"]
    assert rows[1]["row"]["created_at"] - rows[0]["row"]["created_at"] == 60
    assert rows[1]["account"] == "gmb_user_2"


def test_the_domain_is_one_shared_space_and_a_role_is_not_a_name(gmb, tmp_path):
    _questions(tmp_path, {
        "multi_hop": json.dumps({"id": "multi_hop_1", "question": "Where does User_1 live?", "answer": "Lisbon",
                                 "asking_user_id": "User_2"}) + "\n",
        "abstention": json.dumps({"id": "abstention_1", "question": "What is the badge number?",
                                  "answer": "not in the conversation", "asking_user_id": "User_1"}) + "\n",
    })
    asked = gmb.questions(tmp_path, check=False)
    assert [q["id"] for q in asked] == ["multi_hop_1", "abstention_1"]
    assert {q["space"] for q in asked} == {gmb.TENANT}
    room = gmb.room_of(_channels())
    assert room.shared and room.space == gmb.TENANT
    assert set(room.members) == {"gmb_user_1", "gmb_user_2", gmb.ASKER}
    assert room.members["gmb_user_1"].name == "User_1"
    assert room.members["gmb_user_1"].called == ()
    assert all(member.name != "Nurse Leader" for member in room.members.values())


def test_a_question_that_names_a_channel_is_refused(gmb, tmp_path):
    """The mapping is one space because the questions name no channel. Control:
    a question that carries a channel is refused, not asked in the domain space."""
    _questions(tmp_path, {"multi_hop": json.dumps({
        "id": "multi_hop_1", "question": "Q", "answer": "A", "asking_user_id": "User_1",
        "channel": "Ward Rounds"}) + "\n"})
    with pytest.raises(SystemExit, match="channel"):
        gmb.questions(tmp_path, check=False)


def test_a_different_file_is_refused(gmb, tmp_path):
    (tmp_path / "Healthcare.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="not GroupMemBench"):
        gmb.load(tmp_path)
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "hipporag_judge_system.txt").write_text("be kind\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="not GroupMemBench"):
        gmb.judge_system(tmp_path)


def test_incorrect_is_not_read_as_correct_and_abstention_uses_the_same_judge(gmb):
    """``Incorrect`` contains ``correct``. A reader that looks for correct first
    would mark this right: the control."""
    assert gmb.says_correct("It matches.\nFinal: Correct") is True
    assert gmb.says_correct("Final: Incorrect") is False
    assert gmb.says_correct("Final: not correct") is False
    assert gmb.says_correct(None) is None
    q = {"question": "What is the badge number?", "answer": "not in the conversation",
         "category": "abstention", "id": "abstention_1"}
    prompt = gmb.judge_prompt("You are a strict judge.\nFinal: Correct\nor\nFinal: Incorrect", q, "I don't know")
    assert "Gold Answer:\nnot in the conversation" in prompt
    assert "Asking user: User_4" in gmb.reader_prompt("Answer.", {
        "question": "Where is my desk?", "asking_user_id": "User_4"}, "(no memories)")
    assert gmb.search_query({"question": "Where is my desk?", "asking_user_id": "User_4"}) == "User_4 Where is my desk?"


def test_every_condition_has_a_real_denominator(gmb):
    """Unanswered is enumerated from ``CONDITIONS``, the script's own list.
    One the reader never answered is out of that column's rate."""
    rows = []
    for i, missed in enumerate(gmb.CONDITIONS):
        row = {"id": f"q{i}", "category": "multi_hop" if i else "abstention"}
        for condition in gmb.CONDITIONS:
            row[condition] = None if condition == missed else True
        rows.append(row)
    summary = gmb.summarise(rows, gmb.CONDITIONS, None)
    assert set(summary["unanswered"]) == set(gmb.CONDITIONS)
    for condition in gmb.CONDITIONS:
        assert summary["unanswered"][condition] == 1
        assert summary["overall"][f"{condition}_n"] == len(gmb.CONDITIONS) - 1
    # Abstention stays in the rate. A scorer that dropped it would leave this at 0.
    assert summary["categories"]["abstention"]["n"] == 1
    assert summary["overall"]["n"] == len(gmb.CONDITIONS)


def test_the_page_prints_every_number_and_refuses_a_silent_drop(gmb):
    """The page's columns are the file's conditions. Control: a file with no
    unanswered count is refused, and a condition the page was not written to
    know (``planted``) is still printed."""
    conditions = [*gmb.CONDITIONS, "planted"]
    overall = {"n": 4, "kazma": 0.5, "kazma_n": 2, "bge_top10": 0.25, "bge_top10_n": 4,
               "bm25_top10": 1.0, "bm25_top10_n": 4, "planted": 0.125, "planted_n": 4}
    planted_type = {"n": 1, "kazma": 1.0, "kazma_n": 1, "bge_top10": 0.0, "bge_top10_n": 1,
                    "bm25_top10": 0.0, "bm25_top10_n": 1, "planted": 0.0, "planted_n": 1}
    held = {"attribution": gmb.ATTRIBUTION, "speakers": "one shared space for the Healthcare domain",
            "conditions": conditions, "questions": 4, "left_out": "nothing", "reader": "qwen3.7-plus",
            "reader_reasoning": "default", "judge": "qwen3.8-flash", "judge2": "qwen3.7-plus",
            "written_with": gmb.NOT_WRITTEN, "abstention_golds": 1,
            "written": {"channels": 10, "messages": 30000, "facts": 12, "deep_failed": 7},
            "kazma_block_tokens": {"p50": 100}, "prompt_tokens_mean": {c: 80 for c in conditions},
            "usage": {"reader_calls": 12, "judge_calls": 24}, "results": [],
            "overall": overall, "categories": {"multi_hop": dict(overall), "planted_type": planted_type},
            "unanswered": {"kazma": 2, "bge_top10": 0, "bm25_top10": 0, "planted": 0}, "judges_agree": 0.5}
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import benchmarks_page
    finally:
        sys.path.pop(0)
    page = "\n".join(benchmarks_page._groupmembench(held))
    assert "50.0 % (of 2)" in page
    assert "12.5 %" in page and "planted_type" in page and "planted" in page
    assert "7 messages' deep pass failed" in page
    assert "never answered" in page and "Kazma's recall 2" in page
    assert "qwen3.7-plus" in page and "qwen3.8-flash" in page
    assert "bge-m3" in page and "BM25" in page
    assert "CC BY 4.0" in page and "MIT" in page
    assert "1 distinct gold" in page
    assert "100 tokens" in page
    silent = {key: value for key, value in held.items() if key != "unanswered"}
    with pytest.raises(SystemExit, match="unanswered"):
        benchmarks_page._groupmembench(silent)


def test_the_result_file_holds_ids_and_scores_only(gmb):
    full = {"id": "multi_hop_1", "category": "multi_hop", "question": "Where does Sara live?",
            "answer": "Lisbon", "hypothesis": "Porto", "content": "a message",
            "kazma_shown": {"turns": 1, "facts": 1}, "block_tokens": 10,
            "kazma": True, "kazma_judge2": False, "bge_top10": False, "bge_top10_judge2": True,
            "bm25_top10": None, "bm25_top10_judge2": None}
    kept = gmb.compact(full, gmb.CONDITIONS)
    text = gmb.bench.dump_result({"attribution": gmb.ATTRIBUTION, "results": [kept]})
    assert "Lisbon" not in text and "Sara" not in text and "Porto" not in text and "a message" not in text
    assert "CC BY 4.0" in text and "MIT" in text

    def keys(value) -> set:
        if isinstance(value, dict):
            return set(value) | set().union(*(keys(item) for item in value.values()))
        if isinstance(value, list):
            return set().union(*(keys(item) for item in value)) if value else set()
        return set()

    assert not {"question", "answer", "content", "hypothesis", "text"} & keys(json.loads(text))
    assert set(kept) <= {"id", "category", "kazma_shown", "block_tokens", *gmb.CONDITIONS,
                         *(f"{c}_cut" for c in gmb.CONDITIONS)}


class Model:
    """The deep pass's reply: each speaker's "I", as "user" (the model reads
    every turn as its speaker's). The product keeps the job as ``current_role``."""

    def __init__(self) -> None:
        self.config = type("C", (), {"model": "scripted"})()

    async def chat(self, messages, **_kw):
        from kazma_core.llm_provider import LLMResponse

        beliefs = []
        turn = messages[-1]["content"]
        if "Lisbon" in turn:
            beliefs = [{"subject": "user", "predicate": "lives_in", "predicate_type": "single",
                        "object": "Lisbon", "confidence": 0.9}]
        elif "dentist" in turn:
            beliefs = [{"subject": "user", "predicate": "works_as", "predicate_type": "single",
                        "object": "dentist", "confidence": 0.9}]
        return LLMResponse(content=json.dumps({"beliefs": beliefs}), model="scripted",
                           usage={"prompt_tokens": 100, "completion_tokens": 10})


class _Embedder:
    def encode(self, text: str) -> list[float]:
        return [float(len(text)), 1.0]


@pytest.fixture
def private(tmp_path, monkeypatch):
    import kazma_core.paths as paths
    from kazma_core.memory import recall, task_queue

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "home"))
    monkeypatch.setenv("KAZMA_OPS_ALERTS", "0")
    monkeypatch.delenv("KAZMA_MEMORY_STATE_DB", raising=False)
    for module, name in ((paths, "primary_memory_db"), (paths, "memory_ops_db"),
                         (recall, "_memory_zone"), (task_queue, "enqueue_task")):
        monkeypatch.setattr(module, name, getattr(module, name))
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    monkeypatch.setattr("kazma_core.memory.embedder.encode_text_to_blob", lambda text: None)
    return tmp_path


def _prepare(folder: Path) -> None:
    for sub in ("stores", "done"):
        (folder / sub).mkdir(parents=True)


def _write(gmb, folder: Path, *, shared: bool) -> Path:
    channels = _channels()
    _prepare(folder)
    cached = gmb.pilot.CachedModel(Model(), folder / "replies.jsonl")
    registry = type("Registry", (), {"get_client": lambda self, *_a, **_k: cached})()
    gmb.pilot._route_memory_paths()
    authors, slugs = gmb.authors_of(channels), gmb.channel_slugs(list(channels))
    rooms = gmb.private_rooms(channels) if shared else contextlib.nullcontext()

    async def run() -> None:
        await asyncio.gather(*(gmb.write_channel(name, messages, slugs[name], authors, folder, cached.spend)
                               for name, messages in channels.items()))

    with rooms, mock.patch("kazma_core.model_registry.get_model_registry", lambda: registry), \
            mock.patch("kazma_core.memory.belief_extractor._turn_zone", lambda: UTC):
        asyncio.run(run())
    return folder


def _current(store: Path) -> list[tuple]:
    conn = sqlite3.connect(str(store))
    try:
        return sorted(conn.execute(
            "SELECT subject, predicate, object FROM beliefs WHERE predicate != 'related_to' "
            "AND valid_until IS NULL AND invalidated_at IS NULL").fetchall())
    finally:
        conn.close()


def _episodes(store: Path) -> int:
    conn = sqlite3.connect(str(store))
    try:
        return int(conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0])
    finally:
        conn.close()


def test_each_posters_i_is_their_own_and_the_merged_space_shows_both(gmb, private):
    folder = _write(gmb, private / "shared", shared=True)
    channels = _channels()
    slugs = gmb.channel_slugs(list(channels))
    per_channel = {name: _current(folder / "stores" / f"{slugs[name]}.db") for name in channels}
    assert ("member_gmb_user_1", "lives_in") in {(s, p) for s, p, _o in per_channel["Ward Rounds"]}
    assert ("member_gmb_user_2", "current_role") in {(s, p) for s, p, _o in per_channel["Pharmacy"]}
    # Written apart: a channel's store does not hold the other channel's fact.
    assert not any(s == "member_gmb_user_2" for s, _p, _o in per_channel["Ward Rounds"])
    assert not any(s == "member_gmb_user_1" for s, _p, _o in per_channel["Pharmacy"])
    merged = gmb.merge_stores(folder, [slugs[name] for name in channels])
    held = _current(merged)
    subjects = {(s, p) for s, p, _o in held}
    assert ("member_gmb_user_1", "lives_in") in subjects
    assert ("member_gmb_user_2", "current_role") in subjects
    assert not any(s == "user" for s, _p, _o in held)
    assert _episodes(merged) == sum(_episodes(folder / "stores" / f"{slug}.db") for slug in slugs.values())
    rows = gmb.history_rows(channels)
    question = {"id": "multi_hop_1", "category": "multi_hop", "question": "Where does User_1 live?",
                "answer": "Lisbon", "asking_user_id": "User_2"}
    with gmb.private_rooms(channels):
        block, shown = gmb.kazma_block(question, merged, gmb.asked_at(rows))
        built = gmb.contexts(question, rows, merged, _Embedder(), gmb.asked_at(rows))
    assert shown["facts"] >= 1
    fenced = block.split("<kazma:data", 1)[1].split("</kazma:data>", 1)[0]
    # Recall spells the member's name with spaces (User_1 is shown as "User 1").
    assert "User 1" in fenced and "Lisbon" in fenced
    assert "user " not in fenced and "User:" not in fenced
    assert "user=User_1" in built["bge_top10"] and "Lisbon" in built["bm25_top10"]
    assert "channel=Ward Rounds" in built["bge_top10"]
    assert set(built) >= {"kazma", "bge_top10", "bm25_top10"}


def test_a_message_joined_to_a_shown_line_is_read_with_the_shown_messages(gmb, private, monkeypatch):
    """An answer joined to a recalled line (its ``metadata["joined"]``) is
    shown inside that line: the messages Kazma showed, read whole, hold it.
    Control: the line's own message alone does not."""
    from kazma_core.memory import recall as recall_module
    from kazma_core.memory.recall import RecallHit, RecallResult
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    channels = _channels()
    rows = gmb.history_rows(channels)
    first, second = rows[0]["row"]["id"], rows[1]["row"]["id"]
    hit = RecallHit(id=first, content="I live in Lisbon these days.", score=1.0, kind="episode",
                    metadata={"display": "User 1: I live in Lisbon these days.", "joined": [second]})
    monkeypatch.setattr(recall_module, "recall", lambda *_a, **_k: RecallResult(beliefs=[], episodes=[hit]))
    store = private / "empty.db"
    with contextlib.closing(sqlite3.connect(str(store))) as conn:
        ensure_primary_schema(conn)
        conn.commit()
    question = {"id": "multi_hop_1", "category": "multi_hop", "question": "Where does User_2 work?",
                "answer": "a small clinic", "asking_user_id": "User_1"}
    _block, _shown, ids = gmb.kazma_recall(question, store, gmb.asked_at(rows))
    assert ids == [first, second]
    entries = {"kazma": [e for e in rows if e["row"]["id"] in ids]}
    ctx = {"entries": entries, **{c: "" for c in gmb.RETRIEVED}}
    assert gmb.row_proxies(question, ctx)["kazma_answer_in_shown"] is True
    ctx["entries"] = {"kazma": [e for e in rows if e["row"]["id"] == first]}
    assert gmb.row_proxies(question, ctx)["kazma_answer_in_shown"] is False


def test_control_a_personal_space_files_both_people_as_one_user(gmb, private):
    folder = _write(gmb, private / "personal", shared=False)
    slugs = gmb.channel_slugs(list(_channels()))
    held = [fact for slug in slugs.values() for fact in _current(folder / "stores" / f"{slug}.db")]
    assert {("user", "lives_in"), ("user", "current_role")} <= {(s, p) for s, p, _o in held}
    assert not any(s.startswith("member_") for s, _p, _o in held)


# ── The recall fixes plan's A0: equal size and the answer-text proxy ──────


def test_the_equal_size_baselines_read_no_more_than_kazmas_block(gmb, private):
    """From the real recall block's tokens on the merged domain store; the
    control is ten messages read whole in an equal-size column, past a size
    they do not fit. The data names no evidence: only the answer-text proxy
    applies."""
    folder = _write(gmb, private / "shared", shared=True)
    channels = _channels()
    slugs = gmb.channel_slugs(list(channels))
    merged = gmb.merge_stores(folder, [slugs[name] for name in channels])
    rows = gmb.history_rows(channels)
    asked = [{"id": "multi_hop_1", "category": "multi_hop", "question": "Where does User_1 live?",
              "answer": "Lisbon", "asking_user_id": "User_2"},
             {"id": "temporal_1", "category": "temporal", "question": "What is User_2's job?",
              "answer": "a dentist at a small clinic, said in July", "asking_user_id": "User_1"}]
    with gmb.private_rooms(channels):
        shown = {q["id"]: gmb.contexts(q, rows, merged, _Embedder(), gmb.asked_at(rows)) for q in asked}
    budgets = gmb.bench.size_budgets([{"block_tokens": c["block_tokens"]} for c in shown.values()])
    gmb.fill_equal_size(shown, budgets)
    assert gmb.bench.equal_size_problems(shown, budgets, gmb.read_messages) == []
    row = gmb.row_proxies(asked[0], shown["multi_hop_1"])
    assert row["proxies"]["bm25_top10"] == [None, None, True]
    assert gmb.row_proxies(asked[1], shown["temporal_1"])["proxies"]["kazma"] == [None, None, None]
    shown["multi_hop_1"]["entries"]["bm25_p50"] = rows
    shown["multi_hop_1"]["bm25_p50"] = gmb.read_messages(rows)
    assert "multi_hop_1 bm25_p50" in gmb.bench.equal_size_problems(
        shown, {"p50": 5, "p95": budgets["p95"]}, gmb.read_messages)


# ── The recall fixes plan's D2: written as the product writes ───────────────

FUNDRAISER = ["Our pottery club is planning a spring fundraiser, can you help?",
              "For the fundraiser we want a raffle of handmade bowls.",
              "The fundraiser raffle tickets will cost five dollars each.",
              "We fixed the fundraiser raffle for the twentieth of May."]
SUMMARY = {"title": "Pottery club spring fundraiser",
           "summary": "The pottery club planned a spring fundraiser: a raffle of handmade bowls.", "skip": False}


class WriterModel(Model):
    async def chat(self, messages, **kw):
        from kazma_core.llm_provider import LLMResponse

        said = "\n".join(str(m.get("content") or "") for m in messages)
        if "memory of one topic" in said:
            return LLMResponse(content=json.dumps(SUMMARY), model="scripted",
                               usage={"prompt_tokens": 100, "completion_tokens": 10})
        if "longer stretch" in said:
            return LLMResponse(content=json.dumps({"title": "", "summary": "", "skip": True}), model="scripted",
                               usage={"prompt_tokens": 100, "completion_tokens": 10})
        return await super().chat(messages, **kw)


def _club_channels() -> dict:
    """A week of fundraiser talk in one channel (4-7 March 2024) and a later
    message in another: the question is asked a day after it."""
    club = [{"msg_node": f"Msg_{i}", "content": text, "author": "User_1", "role": "Nurse Leader",
             "timestamp": f"2024-03-0{4 + i}T10:00:00", "phase_name": "Start", "topic": "Fundraiser"}
            for i, text in enumerate(FUNDRAISER)]
    later = [{"msg_node": "Msg_99", "content": "Thanks, all!", "author": "User_2", "role": "Nurse Leader",
              "timestamp": "2024-04-01T10:00:00", "phase_name": "End", "topic": "Thanks"}]
    return {"Club": club, "Later": later}


def test_the_written_step_adds_the_weekly_summary_to_the_domain_store(gmb, private):
    """D2: the channel stores merged into the domain's one store, which gains
    its ended week's summary and the nightly merge (``write_domain``, by the
    one writer LongMemEval's stores use), in the domain's shared space; the
    asker's block shows it. Control: the merged facts store holds no summary."""
    import longmemeval_written as written

    channels = _club_channels()
    folder = private / "club"
    _prepare(folder)
    cached = gmb.pilot.CachedModel(WriterModel(), folder / "replies.jsonl")
    registry = type("Registry", (), {"get_client": lambda self, *_a, **_k: cached})()
    gmb.pilot._route_memory_paths()
    authors, slugs = gmb.authors_of(channels), gmb.channel_slugs(list(channels))

    async def run() -> None:
        for name, messages in channels.items():
            await gmb.write_channel(name, messages, slugs[name], authors, folder, cached.spend)

    with gmb.private_rooms(channels), mock.patch("kazma_core.model_registry.get_model_registry", lambda: registry), \
            mock.patch("kazma_core.memory.belief_extractor._turn_zone", lambda: UTC):
        asyncio.run(run())
    written.route_queue()
    written.in_utc()
    rows = gmb.history_rows(channels)
    with gmb.private_rooms(channels), written.as_the_active_model(cached):
        stats = gmb.write_domain(folder, [slugs[n] for n in channels], gmb.asked_at(rows), "scripted")
    assert not isinstance(stats, str), stats
    assert stats["weekly"] == 1
    store = folder / "written" / "stores" / "domain.db"

    def summaries(path: Path) -> int:
        conn = sqlite3.connect(str(path))
        try:
            return int(conn.execute("SELECT COUNT(*) FROM memory_summaries WHERE status = 'active'").fetchone()[0])
        except sqlite3.OperationalError:
            return 0
        finally:
            conn.close()

    assert summaries(store) == 1 and summaries(folder / "stores" / "domain.db") == 0
    question = {"id": "multi_hop_9", "category": "multi_hop", "question": "What did the club plan for the fundraiser?",
                "answer": "a raffle", "asking_user_id": "User_2"}
    with gmb.private_rooms(channels):
        block, _shown = gmb.kazma_block(question, store, gmb.asked_at(rows))
    assert "Pottery club spring fundraiser" in block
