"""BEAM the product's way (the memory plan's W9, ``scripts/beam_bench.py``),
on a conversation of our own in BEAM's shape, with a scripted model: no
dataset text, no model call, no embedder.

* The mapping (written before the first run): each conversation is one
  personal space and the user is the operator. Each user message and the
  assistant reply after it are one round, written by the real quick pass and
  the product's deep-pass task. The assistant's "I" is not filed. Control:
  the same sentence said by the user is filed under ``user``.
* An Arabic sentence is written the same way, in its own letters.
* A session is dated from its time anchor (a later message's anchor counts,
  else ``user_questions``). A session with neither starts a day after the
  previous session. Rounds are a minute apart.
* ``probing_questions`` is a literal or JSON, never ``eval``.
* A rubric point scores 0, 0.5 or 1. A point that does not parse leaves the
  question with no score (it is not the mean of the points that did).
* The result file holds ids, abilities and scores. It names BEAM's prompts
  and does not carry their text. The committed 100K file is that shape
  (``FORBIDDEN_RESULT_KEYS`` and ``compact`` are the allowed set; a planted
  question is the control). The page prints a tier's file and refuses
  one that does not count unanswered questions or deep-pass failures.
  While ``answers_1M.json`` is absent, the page prints
  ``BEAM_1M_NOT_MEASURED`` (a landed 1M file is the control). The retired
  "still running" sentence is not printed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import sys
from datetime import UTC
from pathlib import Path
from unittest import mock

import pytest

REPO = Path(__file__).resolve().parents[1]

#: ``src/prompts.py`` at ``b2da22eac88b``. A silent edit of either prompt fails.
JUDGE_SHA256 = "593373c642a288a7b590577d8a8fc92c3f9a2b70e2f64ad6e59a040a6c56b7f5"
READER_SHA256 = "ed89b98d1024432a46bd297345961cf89d2429746daec37befb50db46e0c914a"
PARQUET_100K = "c0519be25907005ba873c927c50877471d550873039d96c041554d0075a78ace"
PARQUET_1M = "41b5acbbb55a586b1305514ef9d9fb03365d9b3331b598a1c2dd7603d93ef533"
JSON_100K = "4064ef0a0f6dbbdca3046cd487b0dc9410f7e7b8d4f67dad7abeedc982467951"
JSON_1M = "47a9e58a81abafd456143d91f414a3ddb2b26c97576c4583acc3f2d116f3c978"


@pytest.fixture(scope="module")
def beam():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import beam_bench
    finally:
        sys.path.pop(0)
    return beam_bench


HOME = "I live in Lisbon these days."
JOB = "I work as a dentist at a small clinic."
ARABIC_HOME = "أعيش في الدوحة"
ARABIC_REPLY = "الدوحة مدينة جميلة"


def _message(role: str, content: str, anchor: str = "") -> dict:
    return {"role": role, "content": content, "time_anchor": anchor}


def _turn_user(content: str) -> str:
    """The user side of the deep pass's fenced turn, before the assistant's."""
    marker = "This turn:\n"
    at = content.rfind(marker)
    body = content[at + len(marker):] if at >= 0 else content
    if "\nAssistant:" in body:
        body = body.split("\nAssistant:", 1)[0]
    if body.startswith("User: "):
        body = body[len("User: "):]
    return body


class Model:
    """The deep pass files a job only when the user said it. The assistant's
    words are in the same turn and are not a fact."""

    def __init__(self) -> None:
        self.calls = 0
        self.last_user = ""
        self.config = type("C", (), {"model": "scripted"})()

    async def chat(self, messages, **_kw):
        from kazma_core.llm_provider import LLMResponse

        self.calls += 1
        self.last_user = _turn_user(messages[-1]["content"])
        beliefs = []
        if "dentist" in self.last_user:
            beliefs = [{"subject": "user", "predicate": "works_as", "predicate_type": "single",
                        "object": "dentist", "confidence": 0.9}]
        return LLMResponse(content=json.dumps({"beliefs": beliefs}), model="scripted",
                           usage={"prompt_tokens": 100, "completion_tokens": 10})


class Vec:
    """A stand-in embedder: a hash, never the real model."""

    def encode(self, text: str) -> list[float]:
        return [byte / 255 for byte in hashlib.sha256(text.encode("utf-8")).digest()]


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
    folder = tmp_path / "run"
    for sub in ("stores", "done"):
        (folder / sub).mkdir(parents=True)
    return folder


def _write(beam, folder: Path, conv: dict):
    model = Model()
    cached = beam.pilot.CachedModel(model, folder / "replies.jsonl")
    registry = type("Registry", (), {"get_client": lambda self, *_a, **_k: cached})()
    beam.pilot._route_memory_paths()
    with mock.patch("kazma_core.model_registry.get_model_registry", lambda: registry), \
            mock.patch("kazma_core.memory.belief_extractor._turn_zone", lambda: UTC):
        stats = asyncio.run(beam.write_conversation(conv, "100K", folder, cached.spend))
    assert stats["deep_failed"] == 0, stats
    store = folder / "stores" / f"conv-{beam.safe_id(conv['conversation_id'])}.db"
    return store, model, stats


def _beliefs(store: Path) -> list[tuple[str, str, str]]:
    conn = sqlite3.connect(str(store))
    try:
        return sorted(conn.execute(
            "SELECT subject, predicate, object FROM beliefs "
            "WHERE valid_until IS NULL AND invalidated_at IS NULL").fetchall())
    finally:
        conn.close()


def _dated() -> dict:
    return {
        "conversation_id": "7",
        "user_questions": [{"time_anchor": "January-01-2020"}, {"time_anchor": "June-01-2024"}],
        "chat": [
            [
                _message("user", HOME),
                _message("assistant", "Glad to hear it.", "March-15-2024"),
            ],
            [
                _message("user", ARABIC_HOME),
                _message("assistant", ARABIC_REPLY),
            ],
            [
                _message("user", "And today?"),
                _message("assistant", "Still there."),
            ],
        ],
    }


def test_a_session_is_dated_from_its_anchor_or_the_day_after(beam):
    """The anchor may sit on a later message. ``user_questions`` is the
    fallback. A session with neither starts a day after the previous
    session's start, not after its last round. Arabic is kept as written."""
    rows = beam.history_rows(_dated(), "100K")
    march = beam.parse_when("March-15-2024", where="t")
    june = beam.parse_when("June-01-2024", where="t")
    assert [r["dated"] for r in rows] == ["message", "user_questions", "day"]
    assert [r["row"]["created_at"] for r in rows] == [march + 60, june + 60, june + 86400 + 60]
    assert rows[0]["row"]["created_at"] - march == 60
    arabic = rows[1]["row"]
    assert (arabic["user_text"], arabic["assistant_text"]) == (ARABIC_HOME, ARABIC_REPLY)
    assert all(r["row"]["tenant_id"] == "beam-100K-7" for r in rows)
    assert all("said_by" not in r["row"]["meta"] for r in rows)
    assert all(r["row"]["meta"]["source"] == "benchmark" for r in rows)
    lonely, how = beam.session_start({}, 3, [_message("user", "x")], None, where="t")
    assert how == "day" and lonely == beam.EPOCH + 3 * 86400
    nxt, how = beam.session_start({}, 1, [_message("user", "x")], 1_700_000_000.0, where="t")
    assert (nxt, how) == (1_700_000_000.0 + 86400, "day")
    with pytest.raises(SystemExit):
        beam.parse_when("2024-03-15", where="t")


def test_a_second_user_message_is_its_own_round(beam):
    """Pairing messages by index would put the reply on the first user
    message, or glue the two user messages into one round."""
    conv = {"conversation_id": "9", "chat": [[
        _message("user", "one", "March-15-2024"),
        _message("user", "two"),
        _message("assistant", "reply"),
    ]]}
    rows = beam.history_rows(conv, "100K")
    assert [(r["row"]["user_text"], r["row"]["assistant_text"]) for r in rows] == [
        ("one", ""), ("two", "reply")]
    assert rows[1]["row"]["created_at"] - rows[0]["row"]["created_at"] == 60
    with pytest.raises(SystemExit, match="role"):
        beam.rounds([_message("system", "note")])


def test_every_ability_is_kept_and_a_non_list_is_not_invented(beam):
    raw = ("{'abstention': [{'question': 'Where?', 'rubric': ['Lisbon', '  ']}], "
           "'made_up_ability': [{'question': 'Extra?', 'rubric': ['p']}], "
           "'not_a_list': {'question': 'no'}, "
           "'temporal_reasoning': ['nope']}")
    asked = beam.questions([{"conversation_id": "a/b", "probing_questions": raw}], "100K")
    assert {(q["ability"], q["points"], q["id"]) for q in asked} == {
        ("abstention", 1, "beam_100K_a_b_abstention_0"),
        ("made_up_ability", 1, "beam_100K_a_b_made_up_ability_0"),
    }
    assert beam.parse_probing('{"abstention": []}') == {"abstention": []}
    assert beam.parse_probing({"abstention": []}) == {"abstention": []}
    with pytest.raises(SystemExit):
        beam.parse_probing("[1]")


def test_probing_questions_are_never_evaluated(beam, tmp_path):
    """Control: this string is a call. ``eval`` would write the file and
    return a dict. A literal parse refuses it and writes nothing."""
    marker = tmp_path / "evaluated"
    payload = f"(open({str(marker)!r}, 'w').write('x'), {{'abstention': []}})[1]"
    with pytest.raises(SystemExit):
        beam.parse_probing(payload)
    assert not marker.exists()


def test_both_copies_are_hashed_and_the_tier_chooses_the_file(beam, tmp_path, monkeypatch):
    assert beam.SOURCE["sha256"]["100K.parquet"] == PARQUET_100K
    assert beam.SOURCE["sha256"]["1M.parquet"] == PARQUET_1M
    assert beam.SOURCE["sha256"]["100K.json"] == JSON_100K
    assert beam.SOURCE["sha256"]["1M.json"] == JSON_1M
    parquet, document = tmp_path / "100K.parquet", tmp_path / "100K.json"
    parquet.write_bytes(b"parquet-bytes")
    document.write_text("[]", encoding="utf-8")
    monkeypatch.setitem(beam.SOURCE["sha256"], "100K.parquet", hashlib.sha256(b"parquet-bytes").hexdigest())
    monkeypatch.setitem(beam.SOURCE["sha256"], "100K.json", hashlib.sha256(b"[]").hexdigest())
    assert beam.load(tmp_path, "100K") == []
    document.write_text("[1]", encoding="utf-8")
    with pytest.raises(SystemExit, match="not BEAM"):
        beam.load(tmp_path, "100K")
    document.write_text("[]", encoding="utf-8")
    parquet.write_bytes(b"other")
    with pytest.raises(SystemExit, match="not BEAM"):
        beam.load(tmp_path, "100K")
    (tmp_path / "1M.json").write_text(json.dumps([{"conversation_id": "only"}]), encoding="utf-8")
    assert beam.load(tmp_path, "1M", check=False)[0]["conversation_id"] == "only"
    with pytest.raises(SystemExit):
        beam.load(tmp_path, "10K", check=False)


def test_the_prompts_are_beams_and_a_slot_is_not_scanned_again(beam):
    assert hashlib.sha256(beam.JUDGE_PROMPT.encode("utf-8")).hexdigest() == JUDGE_SHA256
    assert hashlib.sha256(beam.READER_PROMPT.encode("utf-8")).hexdigest() == READER_SHA256
    assert "RESPONSIVENESS REQUIREMENT" in beam.JUDGE_PROMPT
    assert "MUST answer questions using ONLY" in beam.READER_PROMPT
    # The MIT notice sits beside the copy. It is not part of the hashed text.
    source = Path(beam.__file__).read_text(encoding="utf-8")
    notice, _, _prompts = source.partition("JUDGE_PROMPT = (")
    assert "Copyright (c) 2025 Mohammad Tavakoli" in notice
    assert "Permission is hereby granted, free of charge" in notice
    assert "this permission notice shall be included" in notice
    assert "Copyright" not in beam.JUDGE_PROMPT and "Copyright" not in beam.READER_PROMPT
    assert "Permission is hereby granted" not in beam.JUDGE_PROMPT
    assert "Permission is hereby granted" not in beam.READER_PROMPT
    filled = beam.fill_slots("CTX <context> Q <question>",
                             {"<context>": "see <question> below", "<question>": "Where?"})
    assert filled == "CTX see <question> below Q Where?"
    assert beam.parse_point('{"score": 1.0, "reason": "yes"}') == 1.0
    assert beam.parse_point('{"score": 0.5, "reason": "half"}') == 0.5
    assert beam.parse_point('{"score": 0, "reason": "no"}') == 0.0
    assert beam.parse_point('```json\n{"score": 1.0, "reason": "yes"}\n```') == 1.0
    assert beam.parse_point('{"score": 0.7, "reason": "no"}') is None
    assert beam.parse_point("not json") is None


class _Judge:
    def __init__(self, replies: list[str], *, error: str = "") -> None:
        self.model = "judge"
        self.replies = list(replies)
        self.error = error
        self.calls = 0

    def ask(self, _prompt, *, max_tokens):
        self.calls += 1
        if self.error:
            return "", {"error": self.error}
        return self.replies.pop(0), {"prompt_tokens": 1, "completion_tokens": 1}


def test_a_point_that_does_not_parse_leaves_the_question_unscored(beam):
    """The mean of 1.0 and 0.5 is 0.75. Control: a later point that never
    parses does not leave the first point's 1.0 as the question's score,
    and a transport error is not asked again."""
    entry = {"hypothesis": "Lisbon"}
    rubric = {"rubric": ["names the city", "names the country"]}
    beam.judge_answer(entry, rubric, judges=[_Judge([
        '{"score": 1.0, "reason": "yes"}', '{"score": 0.5, "reason": "half"}'])])
    assert entry["judged"]["judge"]["score"] == 0.75
    missed = {"hypothesis": "Lisbon"}
    beam.judge_answer(missed, rubric, judges=[_Judge([
        '{"score": 1.0, "reason": "yes"}', "no", "still no", "nope"])])
    assert "score" not in missed["judged"]["judge"]
    assert missed["judged"]["judge"]["error"] == "unparsed"
    down = _Judge([], error="down")
    failed = {"hypothesis": "Lisbon"}
    beam.judge_answer(failed, rubric, judges=[down])
    assert down.calls == 1 and "score" not in failed["judged"]["judge"]
    rows = [
        {"ability": "temporal_reasoning", "kazma": 1.0, "bge_top10": None, "bm25_top10": 0.0,
         "bge_top10_reader_error": True, "block_tokens": 10},
        {"ability": "abstention", "kazma": 0.0, "bge_top10": 1.0, "bm25_top10": None,
         "bm25_top10_judge_error": True, "block_tokens": 30},
        {"ability": "made_up", "kazma": None, "bge_top10": None, "bm25_top10": None, "block_tokens": 0},
    ]
    summary = beam.summarise(rows, ("kazma", "bge_top10", "bm25_top10"), "qwen3.7-plus")
    assert summary["unanswered"] == {"kazma": 1, "bge_top10": 2, "bm25_top10": 2}
    assert summary["overall"]["kazma_n"] == 2 and summary["overall"]["kazma"] == 0.5
    assert summary["overall"]["bge_top10_n"] == 1
    assert summary["reader_errors"]["bge_top10"] == 1
    assert summary["judge_errors"]["bm25_top10"] == 1
    assert list(summary["abilities"]) == ["abstention", "temporal_reasoning", "made_up"]


def test_the_result_names_the_prompts_and_holds_no_dataset_text(beam):
    payload = {
        "attribution": beam.ATTRIBUTION, "reader_prompt": beam.READER_PROMPT_NAME,
        "judge_prompt": beam.JUDGE_PROMPT_NAME, "scoring": beam.SCORING,
        "results": [{"id": "beam_100K_1_abstention_0", "conv": "1", "ability": "abstention",
                     "points": 2, "kazma_shown": {"turns": 1, "facts": 1}, "block_tokens": 10,
                     "kazma": [0.5, 0.5]}],
    }
    text = beam.bench.dump_result(beam.public_result(payload))
    assert "RESPONSIVENESS REQUIREMENT" not in text
    assert "MUST answer questions using ONLY" not in text
    assert "unified_llm_judge_base_prompt" in text and "answer_generation_for_rag" in text
    assert "CC BY-SA 4.0" in text and "MIT" in text and "tau_norm" in text
    assert "Where?" not in text
    with pytest.raises(SystemExit, match="question"):
        beam.public_result({"results": [{"question": "Where?"}]})


def test_extract_without_a_key_does_not_start(beam, tmp_path, monkeypatch):
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    assert beam.main(["extract", "--data", str(tmp_path), "--tier", "100K",
                      "--base-url", "http://127.0.0.1", "--stop-usd", "1"]) == 2
    assert not (tmp_path / "cache").exists()
    # A write calls a model: with no stop it is refused before anything
    # (the third review: unpriced and uncapped means unrun).
    with pytest.raises(SystemExit):
        beam.main(["extract", "--data", str(tmp_path), "--tier", "100K", "--base-url", "http://127.0.0.1"])


def _home() -> dict:
    return {"conversation_id": "lisbon", "chat": [[
        _message("user", HOME, "March-15-2024"),
        _message("assistant", JOB),
    ]]}


def _job() -> dict:
    return {"conversation_id": "dentist", "chat": [[
        _message("user", JOB, "March-15-2024"),
        _message("assistant", "Noted."),
    ]]}


def _arabic() -> dict:
    return {"conversation_id": "doha", "chat": [[
        _message("user", ARABIC_HOME, "March-15-2024"),
        _message("assistant", ARABIC_REPLY),
    ]]}


def test_the_users_words_are_filed_and_the_assistants_are_not(beam, private):
    store, model, stats = _write(beam, private, _home())
    assert stats["deep"] == 1 and stats["quick"] == 1 and stats["sessions_from_anchor"] == 1
    held = _beliefs(store)
    assert ("user", "lives_in", "Lisbon") in held, (held, model.last_user)
    assert not any("dentist" in (obj or "") for _s, _p, obj in held), (held, model.last_user)
    again = asyncio.run(beam.write_conversation(_home(), "100K", private, beam.pilot.Spend()))
    assert again["rounds"] == stats["rounds"] and model.calls == 1
    conv = _home()
    question = {"conv": "lisbon", "question": "Where do I live?", "ability": "information_extraction"}
    ctx = beam.contexts(question, conv, beam.history_rows(conv, "100K"), store, "100K", Vec())
    assert "Lisbon" in ctx["kazma"] and "Lisbon" in ctx["bm25_top10"] and "Lisbon" in ctx["bge_top10"]
    assert "full" not in ctx and "oracle" not in ctx
    assert set(ctx) >= {"kazma", "bge_top10", "bm25_top10"}


def test_control_the_same_sentence_from_the_user_is_filed(beam, private):
    store, model, _stats = _write(beam, private, _job())
    held = _beliefs(store)
    assert ("user", "current_role", "dentist") in held, (held, model.last_user)


def test_an_arabic_home_is_filed_in_its_own_letters(beam, private):
    store, _model, _stats = _write(beam, private, _arabic())
    held = _beliefs(store)
    assert ("user", "lives_in", "الدوحة") in held, held
    conn = sqlite3.connect(str(store))
    try:
        episode = conn.execute("SELECT user_text, assistant_text FROM episodes").fetchone()
    finally:
        conn.close()
    assert episode == (ARABIC_HOME, ARABIC_REPLY)
    conv = _arabic()
    question = {"conv": "doha", "question": "أين أعيش؟", "ability": "information_extraction"}
    block, _shown = beam.kazma_block(question, conv, store, "100K")
    assert "الدوحة" in block


def _page():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import benchmarks_page
    finally:
        sys.path.pop(0)
    return benchmarks_page


def _beam_file() -> dict:
    ability = {"n": 1, "kazma": 0.5, "kazma_n": 1, "kazma_judge2": 0.25, "kazma_judge2_n": 1,
               "bge_top10": 1.0, "bge_top10_n": 1, "bge_top10_judge2": 1.0, "bge_top10_judge2_n": 1,
               "bm25_top10": 0.0, "bm25_top10_n": 1, "bm25_top10_judge2": 0.0, "bm25_top10_judge2_n": 1}
    overall = {"n": 2, "kazma": 0.5, "kazma_n": 1, "kazma_judge2": 0.25, "kazma_judge2_n": 2,
               "bge_top10": 1.0, "bge_top10_n": 2, "bge_top10_judge2": 1.0, "bge_top10_judge2_n": 2,
               "bm25_top10": 0.0, "bm25_top10_n": 2, "bm25_top10_judge2": 0.0, "bm25_top10_judge2_n": 2,
               "extra_measure": 17}
    return {
        "attribution": "BEAM (dataset CC BY-SA 4.0; code MIT).", "tier": "100K", "questions": 2,
        "reader": "qwen3.7-plus", "reader_reasoning": "default", "reader_prompt": "answer_generation_for_rag",
        "judge": "qwen3.8-flash", "judge2": "qwen3.7-plus", "judge_prompt": "unified_llm_judge_base_prompt",
        "scoring": "mean of rubric points", "dates": "anchors, else a day per session",
        "conditions": ["bm25_top10", "kazma", "bge_top10"], "not_asked": "the whole history (the 1M tier does not fit)",
        "limit": 5, "written_with": "facts written; weekly summaries and the nightly merge not written",
        "written": {"rounds": 4, "deep": 3, "deep_failed": 1, "facts": 2,
                    "sessions_from_anchor": 3, "sessions_by_day": 1},
        "kazma_block_tokens": {"p50": 100, "p95": 200},
        "usage": {"reader_calls": 6, "judge_calls": 8, "reader_prompt": 10, "reader_completion": 1,
                  "judge_prompt": 2, "judge_completion": 3},
        "overall": overall, "unanswered": {"kazma": 1, "bge_top10": 0, "bm25_top10": 0},
        "reader_errors": {"kazma": 1, "bge_top10": 0, "bm25_top10": 0},
        "judge_errors": {"kazma": 0, "bge_top10": 0, "bm25_top10": 0},
        "abilities": {"abstention": dict(ability), "made_up_ability": dict(ability)},
        "judges_agree": 0.5, "prompt_tokens_mean": {"kazma": 12, "bge_top10": 40, "bm25_top10": 30},
        "results": [],
    }


def test_the_page_prints_a_beam_result_and_refuses_one_without_its_counts(tmp_path, monkeypatch):
    page = _page()
    held = _beam_file()
    text = "\n".join(page._beam(held))
    # Each judge names its own count, including when that count is the row's n.
    # The ability's second judge scored 1 of 1; the overall second judge scored 2 of 2.
    assert "50.0 % (of 1) / 25.0 % (of 1)" in text
    assert "50.0 % (of 1) / 25.0 % (of 2)" in text
    assert "Kazma's memory held: facts written; weekly summaries and the nightly merge not written" in text
    assert "memories. facts written" not in text
    assert "made up ability" in text and "extra_measure=17" in text
    assert "1 rounds' deep pass failed" in text
    assert "qwen3.7-plus" in text and "qwen3.8-flash" in text
    assert "answer_generation_for_rag" in text and "unified_llm_judge_base_prompt" in text
    assert "Kazma's recall 1" in text and "bge-m3's 10 nearest rounds" in text
    assert "BM25's 10 best rounds" in text and "the whole history" in text
    assert "CC BY-SA 4.0" in text
    assert text.index("Kazma's recall") < text.index("bge-m3's 10 nearest rounds")
    bare = {"unanswered": {"kazma": 0}, "written": {"deep_failed": 0}, "reader": "r",
            "reader_reasoning": "default", "judge": "j", "attribution": "BEAM",
            "overall": {"n": 1, "kazma": 1.0, "kazma_n": 1}}
    assert "100.0 %" in "\n".join(page._beam(bare))
    with pytest.raises(SystemExit, match="unanswered"):
        page._beam({k: v for k, v in held.items() if k != "unanswered"})
    with pytest.raises(SystemExit, match="deep-pass"):
        page._beam({**held, "written": {"rounds": 4}})
    path = tmp_path / "answers_100K.json"
    path.write_text(json.dumps(held), encoding="utf-8")
    monkeypatch.setattr(page, "BEAM_100K", path)
    monkeypatch.setattr(page, "BEAM_1M", tmp_path / "missing.json")
    rendered = "\n".join(page._w9(tmp_path))
    assert "**BEAM 100K**" in rendered and "extra_measure=17" in rendered
    assert page.BEAM_1M_NOT_MEASURED in rendered
    assert _RETIRED_1M not in rendered


def _nested_keys(value):
    """Every dict key under *value*, from the real object."""
    if isinstance(value, dict):
        found = set(value)
        for item in value.values():
            found |= _nested_keys(item)
        return found
    if isinstance(value, list):
        found: set = set()
        for item in value:
            found |= _nested_keys(item)
        return found
    return set()


def _keys_compact_writes(beam, data: dict) -> set[str]:
    """The keys ``compact`` writes for this file's conditions."""
    probe = {
        "id": "i", "conv": "c", "ability": "abstention", "points": 1,
        "kazma_shown": {"turns": 0, "facts": 0}, "block_tokens": 1,
    }
    conditions = tuple(data["conditions"])
    for condition in conditions:
        probe[condition] = 0.0
        probe[f"{condition}_judge2"] = 0.0
        probe[f"{condition}_cut"] = True
    return set(beam.compact(probe, conditions, judge2=bool(data.get("judge2"))))


def test_the_100k_result_holds_ids_and_scores_only(beam):
    """The committed 100K file names each question by id and holds no dataset
    text. Allowed keys are the writer's: ``FORBIDDEN_RESULT_KEYS`` for the
    whole file, ``compact`` for each row. Control: a planted question, and a
    row key ``compact`` does not write."""
    path = REPO / "tests" / "fixtures" / "beam" / "answers_100K.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["tier"] == "100K" and data["questions"] == 400 and len(data["results"]) == 400
    assert data["overall"]["n"] == 400 and data["overall"]["kazma_n"] == 399
    assert data["overall"]["kazma"] == 0.3875
    assert data["overall"]["bge_top10"] == 0.4459 and data["overall"]["bm25_top10"] == 0.4177
    assert "CC BY-SA 4.0" in data["attribution"]
    assert not beam.FORBIDDEN_RESULT_KEYS & _nested_keys(data)
    allowed = _keys_compact_writes(beam, data)
    for row in data["results"]:
        assert set(row) <= allowed, sorted(set(row) - allowed)
        assert row["id"].startswith("beam_100K_") and len(row["id"]) <= 80
        assert isinstance(row["conv"], str) and len(row["conv"]) <= 64 and " " not in row["conv"]
        assert isinstance(row["ability"], str) and len(row["ability"]) <= 64
        for condition in data["conditions"]:
            scores = row[condition]
            assert isinstance(scores, list) and len(scores) == 2
            assert all(score is None or isinstance(score, (int, float)) and not isinstance(score, bool)
                       for score in scores)
    assert path.stat().st_size < 200_000
    planted = json.loads(path.read_text(encoding="utf-8"))
    planted["results"][0]["question"] = "Where do I live?"
    assert "question" in beam.FORBIDDEN_RESULT_KEYS & _nested_keys(planted)
    with pytest.raises(SystemExit, match="question"):
        beam.public_result(planted)
    extra = dict(data["results"][0])
    extra["hypothesis"] = "Lisbon"
    assert set(extra) - allowed == {"hypothesis"}


_RETIRED_1M = "BEAM's 1M tier is still running. Its result lands later, in its own commit."


def _outside_beam(text: str) -> str:
    """The page's BEAM block, from its first tier to the next heading."""
    start = text.index("**BEAM ")
    return text[start:text.index("\n## ", start)]


def test_the_page_prints_the_100k_tier_and_says_the_1m_tier_was_not_measured(tmp_path, monkeypatch):
    """The benchmarks page's BEAM section is the committed 100K file: the
    tier, each ability's rate with its denominator, unanswered questions,
    deep-pass failures, the CC BY-SA 4.0 attribution, and — while
    ``answers_1M.json`` is absent — ``BEAM_1M_NOT_MEASURED``. Control: a
    landed 1M file drops that sentence. The retired "still running"
    sentence is absent. With neither tier file the 1M line stays, because
    the W9 section still exists; it is absent when that section is empty."""
    page = _page()
    tiers = (page.BEAM_100K, page.BEAM_1M)
    assert [path.name for path in tiers] == ["answers_100K.json", "answers_1M.json"]
    data = json.loads(page.BEAM_100K.read_text(encoding="utf-8"))
    body = "\n".join(page._beam(data))
    uneven = [name for name, row in data["abilities"].items() if row["kazma_n"] != row["n"]]
    assert uneven, "the 100K file's first judge left an ability short: the denominator has nothing to show"
    level = [name for name, row in data["abilities"].items() if row.get("kazma_judge2_n") == row["n"]]
    assert level, "a second judge counted every question of an ability: that denominator must still print"
    for name, row in data["abilities"].items():
        assert f"| {name.replace('_', ' ')} ({row['n']}) |" in body
        cell = page._beam_cell(row, "kazma", second=True)
        assert cell in body
        first, second = cell.split(" / ", 1)
        assert f"(of {int(row['kazma_n'])})" in first
        assert f"(of {int(row['kazma_judge2_n'])})" in second
    assert "38.8 % (of 399)" in body and "40.3 % (of 400)" in body
    assert "44.6 %" in body and "41.8 %" in body
    assert f"Kazma's memory held: {data['written_with']}" in body
    assert "memories. facts written" not in body
    assert "CC BY-SA 4.0" in body
    assert f"{data['written']['deep_failed']} rounds' deep pass failed four times" in body
    assert "Questions with no score" in body and "Kazma's recall 1" in body
    section = _outside_beam((REPO / "docs" / "docs" / "reference" / "benchmarks.md").read_text(encoding="utf-8"))
    assert body.strip() in section
    note = page.BEAM_1M_NOT_MEASURED
    if page.BEAM_100K.is_file() and not page.BEAM_1M.is_file():
        assert note in section and section.index("**BEAM 100K**") < section.index(note)
    else:
        assert note not in section
    assert _RETIRED_1M not in section
    landed = tmp_path / "answers_1M.json"
    held = _beam_file()
    held["tier"] = "1M"
    landed.write_text(json.dumps(held), encoding="utf-8")
    monkeypatch.setattr(page, "BEAM_1M", landed)
    present = "\n".join(page._w9(tmp_path))
    assert "**BEAM 100K**" in present and "**BEAM 1M**" in present and note not in present
    assert _RETIRED_1M not in present
    monkeypatch.setattr(page, "BEAM_100K", tmp_path / "no-100k.json")
    monkeypatch.setattr(page, "BEAM_1M", tmp_path / "no-1m.json")
    quiet = "\n".join(page._w9(page.LONGMEMEVAL))
    assert note in quiet and "**BEAM " not in quiet and _RETIRED_1M not in quiet
    for name in ("LOCOMO", "MAB", "GROUPMEM", "BEAM_100K", "BEAM_1M", "POISON"):
        monkeypatch.setattr(page, name, tmp_path / f"no-{name}.json")
    assert page._w9(tmp_path) == []


# ── The recall fixes plan's A0: equal size, the free proxies, the own turn ──


def test_the_equal_size_baselines_read_no_more_than_kazmas_block(beam, private):
    """From the real recall block's tokens; the control is ten rounds read
    whole in an equal-size column, past a size they do not fit."""
    store, _model, _stats = _write(beam, private, _home())
    conv = _home()
    rows = beam.history_rows(conv, "100K")
    asked = [{"id": "q1", "conv": "lisbon", "question": "Where do I live?", "ability": "information_extraction"},
             {"id": "q2", "conv": "lisbon", "question": "What do I do for work?", "ability": "information_extraction"}]
    shown = {q["id"]: beam.contexts(q, conv, rows, store, "100K", Vec()) for q in asked}
    budgets = beam.bench.size_budgets([{"block_tokens": c["block_tokens"]} for c in shown.values()])
    beam.fill_equal_size(shown, budgets)
    assert beam.bench.equal_size_problems(shown, budgets, beam.bench.read_whole) == []
    assert all(name in shown["q1"] for name in beam.bench.EQUAL_SIZE)
    shown["q1"]["entries"]["bge_p95"] = rows * 3
    shown["q1"]["bge_p95"] = beam.bench.read_whole(rows * 3)
    assert "q1 bge_p95" in beam.bench.equal_size_problems(
        shown, {"p50": budgets["p50"], "p95": 5}, beam.bench.read_whole)


def test_the_free_proxies_read_beams_source_messages(beam):
    """A round holding a source message id shown; every session holding one
    shown; the answer's text read only when it is a phrase. An abstention
    question names no source: its proxies do not apply."""
    conv = {"conversation_id": "s", "chat": [
        [{"id": 0, "role": "user", "content": "I moved to Lisbon.", "time_anchor": "March-15-2024"},
         {"id": 1, "role": "assistant", "content": "Nice."}],
        [{"id": 2, "role": "user", "content": "My job is dentistry."}, {"id": 3, "role": "assistant", "content": "Ok."}],
    ]}
    rows = beam.history_rows(conv, "100K")
    assert [r["ids"] for r in rows] == [[0, 1], [2, 3]]
    sessions = beam.sessions_by_message(rows)
    q = {"sources": [1, 2], "gold": "Lisbon"}
    assert beam.proxies(q, rows[:1], "I moved to Lisbon.", sessions) == [True, False, True]
    assert beam.proxies(q, rows, "", sessions)[:2] == [True, True]
    assert beam.proxies({"sources": [], "gold": "a whole sentence that is far too long to be a phrase here"},
                        rows, "anything", sessions) == [None, None, None]
    assert beam.source_ids({"first": [4], "second": [2, 4]}) == [2, 4] and beam.source_ids(None) == []


def test_the_own_turns_sample_is_fixed_drawn_by_ability_and_holds_ids_only(beam):
    sample = json.loads(beam.turn_sample_path("100K").read_text(encoding="utf-8"))
    assert sample["size"] == len(set(sample["ids"])) == 300
    assert set(sample["by_category"].values()) == {30} and len(sample["by_category"]) == 10
    assert all(i.startswith("beam_100K_") for i in sample["ids"])


# ── The recall fixes plan's D2: written as the product writes ───────────────

FUNDRAISER = ["Our pottery club is planning a spring fundraiser, can you help?",
              "For the fundraiser we want a raffle of handmade bowls.",
              "The fundraiser raffle tickets will cost five dollars each.",
              "We fixed the fundraiser raffle for the twentieth of May."]
SUMMARY = {"title": "Pottery club spring fundraiser",
           "summary": "The user's pottery club planned a spring fundraiser: a raffle of handmade bowls.",
           "skip": False}


class WriterModel(Model):
    """The deep pass as :class:`Model`; a weekly summary when asked for one."""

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


def _fundraiser() -> dict:
    """A week of fundraiser talk (4-10 March 2024), then a later session: the
    question is asked a day after it, so the March week has ended."""
    first = [m for text in FUNDRAISER for m in (_message("user", text), _message("assistant", "Noted."))]
    first[0]["time_anchor"] = "March-04-2024"
    return {"conversation_id": "club", "chat": [first, [_message("user", "Thanks!", "April-01-2024"),
                                                        _message("assistant", "Any time.")]]}


def _summaries(store: Path) -> int:
    conn = sqlite3.connect(str(store))
    try:
        return int(conn.execute("SELECT COUNT(*) FROM memory_summaries WHERE status = 'active'").fetchone()[0])
    except sqlite3.OperationalError:
        return 0
    finally:
        conn.close()


def test_the_written_step_adds_the_weekly_summary_and_the_answer_reads_it(beam, private):
    """D2: BEAM written as the product writes. The facts store, copied, gains
    its ended week's summary and the nightly merge (``written``), by the one
    writer LongMemEval's stores use; the answer reads the written store with
    ``--written``. Control: the facts store itself holds no summary."""
    import longmemeval_written as written

    conv = _fundraiser()
    model = WriterModel()
    cached = beam.pilot.CachedModel(model, private / "replies.jsonl")
    registry = type("Registry", (), {"get_client": lambda self, *_a, **_k: cached})()
    beam.pilot._route_memory_paths()
    with mock.patch("kazma_core.model_registry.get_model_registry", lambda: registry), \
            mock.patch("kazma_core.memory.belief_extractor._turn_zone", lambda: UTC):
        asyncio.run(beam.write_conversation(conv, "100K", private, cached.spend))
    written.route_queue()
    written.in_utc()
    with written.as_the_active_model(cached):
        stats = asyncio.run(beam.write_rest(conv, "100K", private, "scripted"))
    assert not isinstance(stats, str), stats
    assert stats["weekly"] == 1 and stats["summaries"]["weeks_left"] == 0
    facts_store = private / "stores" / "conv-club.db"
    written_store = private / "written" / "stores" / "conv-club.db"
    assert _summaries(written_store) == 1 and _summaries(facts_store) == 0
    assert (private / "written" / "done" / "conv-club.json").is_file()
    assert beam.store_folder(private.parent, "x", "100K", True).name == "written"
    question = {"conv": "club", "question": "What did the pottery club plan for the fundraiser?",
                "ability": "summarization"}
    block, _shown = beam.kazma_block(question, conv, written_store, "100K")
    assert "Pottery club spring fundraiser" in block
    assert "Pottery club spring fundraiser" not in beam.kazma_block(question, conv, facts_store, "100K")[0]
