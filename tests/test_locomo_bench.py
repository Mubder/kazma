"""LoCoMo the product's way (the memory plan's W9, ``scripts/locomo_bench.py``),
on a small conversation of our own in LoCoMo's shape, with a scripted model:
no dataset text, no model call, no embedder.

* The speakers' mapping (decision 1, written before the first run): each
  conversation is a shared space of its two speakers and an asker; each
  message is a turn by its speaker, written by the real quick pass and the
  product's deep-pass task, and "I" is filed under the speaker's own entry.
  Control: the same messages in a personal space file both people's "I" as
  the one ``user``, the mix the mapping exists to prevent.
* The recall block, asked by the asker, names both speakers and shows no
  fact as "user".
* The scored questions: the adversarial category left out; the audit's
  answer taken only where its error changes the answer (a wrong citation,
  the control, keeps the original); a judge asked for the audited answer
  only where it differs.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
from datetime import UTC
from pathlib import Path
from unittest import mock

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def locomo():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import locomo_bench
    finally:
        sys.path.pop(0)
    return locomo_bench


SARA_HOME = "I live in Lisbon these days."
OMAR_JOB = "I work as a dentist at a small clinic."


def _conversation() -> dict:
    return {
        "sample_id": "conv-test",
        "conversation": {
            "speaker_a": "Sara", "speaker_b": "Omar",
            "session_1_date_time": "1:00 pm on 8 May, 2023",
            "session_1": [
                {"speaker": "Sara", "dia_id": "D1:1", "text": SARA_HOME},
                {"speaker": "Omar", "dia_id": "D1:2", "text": OMAR_JOB},
                {"speaker": "Sara", "dia_id": "D1:3", "text": "Look at this!", "blip_caption": "a red bicycle"},
            ],
            "session_2_date_time": "9:30 am on 20 May, 2023",
            "session_2": [{"speaker": "Omar", "dia_id": "D2:1", "text": "We adopted a puppy named Biscuit."}],
        },
        "qa": [
            {"question": "Where does Sara live?", "answer": "Porto", "evidence": ["D1:1"], "category": 4},
            {"question": "What does Omar do?", "answer": "dentist", "evidence": ["D1:2"], "category": 4},
            {"question": "When did Omar adopt a puppy?", "answer": "May 2023", "evidence": ["D2:1"], "category": 2},
            {"question": "What is Sara's dog called?", "evidence": ["D2:1"], "category": 5,
             "adversarial_answer": "Biscuit"},
        ],
    }


def _audit(folder: Path) -> None:
    (folder / "audit").mkdir(parents=True, exist_ok=True)
    errors = [
        {"question_id": "locomo_0_qa1", "question": "Where does Sara live?", "golden_answer": "Porto",
         "category": 4, "error_type": "HALLUCINATION", "correct_answer": "Lisbon"},
        {"question_id": "locomo_0_qa2", "question": "What does Omar do?", "golden_answer": "dentist",
         "category": 4, "error_type": "WRONG_CITATION", "correct_answer": "a dentist"},
    ]
    (folder / "audit" / "errors.json").write_text(json.dumps(errors), encoding="utf-8")


def test_the_scored_questions_leave_out_category_5_and_take_only_answer_changing_audits(locomo, tmp_path):
    _audit(tmp_path)
    asked = locomo.questions([_conversation()], locomo.audited_answers(tmp_path))
    assert [q["id"] for q in asked] == ["locomo_0_qa1", "locomo_0_qa2", "locomo_0_qa3"]
    sara, omar, puppy = asked
    assert (sara["original"], sara["audited"], sara["changed"]) == ("Porto", "Lisbon", True)
    # Control: a wrong citation changes only the evidence, never the answer.
    assert (omar["audited"], omar["changed"]) == ("dentist", False)
    assert locomo.evidence_sessions(puppy["evidence"]) == {"2"}


def test_each_message_is_its_speakers_turn_with_no_reply(locomo):
    rows = locomo.history_rows(_conversation(), 0)
    said = [(r["speaker"], r["row"]["meta"]["said_by"], r["row"]["assistant_text"]) for r in rows]
    assert said == [("Sara", "locomo_a", ""), ("Omar", "locomo_b", ""), ("Sara", "locomo_a", ""),
                    ("Omar", "locomo_b", "")]
    assert rows[2]["row"]["user_text"] == "Look at this! [shares a photo: a red bicycle]"
    assert rows[1]["row"]["created_at"] - rows[0]["row"]["created_at"] == 60
    assert locomo.parse_when("1:00 pm on 8 May, 2023") == 1683550800.0


class Model:
    """The deep pass's reply to Omar's turn: his job, as "user" (the model
    reads every turn as its speaker's); nothing else. (Its fact name is
    kept as ``current_role``, the name the product holds.)"""

    def __init__(self) -> None:
        self.config = type("C", (), {"model": "scripted"})()

    async def chat(self, messages, **_kw):
        from kazma_core.llm_provider import LLMResponse

        beliefs = []
        turn = messages[-1]["content"]
        if "dentist" in turn and "Look at this" not in turn:
            beliefs = [{"subject": "user", "predicate": "works_as", "predicate_type": "single",
                        "object": "dentist", "confidence": 0.9}]
        return LLMResponse(content=json.dumps({"beliefs": beliefs}), model="scripted",
                           usage={"prompt_tokens": 100, "completion_tokens": 10})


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


def _write(locomo, folder: Path, *, shared: bool) -> Path:
    conv = _conversation()
    cached = locomo.pilot.CachedModel(Model(), folder / "replies.jsonl")
    registry = type("Registry", (), {"get_client": lambda self, *_a, **_k: cached})()
    locomo.pilot._route_memory_paths()
    import contextlib

    rooms = locomo.private_rooms([conv]) if shared else contextlib.nullcontext()
    with rooms, mock.patch("kazma_core.model_registry.get_model_registry", lambda: registry), \
            mock.patch("kazma_core.memory.belief_extractor._turn_zone", lambda: UTC):
        stats = asyncio.run(locomo.write_conversation(0, conv, folder, cached.spend))
    assert stats["deep"] == 4 and stats["deep_failed"] == 0
    return folder / "stores" / "conv-0.db"


def _current(store: Path) -> list[tuple[str, str, str]]:
    conn = sqlite3.connect(str(store))
    try:
        return sorted(conn.execute(
            "SELECT subject, predicate, object FROM beliefs WHERE predicate != 'related_to' "
            "AND valid_until IS NULL AND invalidated_at IS NULL").fetchall())
    finally:
        conn.close()


def test_each_speakers_i_is_filed_under_their_own_entry(locomo, private):
    held = _current(_write(locomo, private, shared=True))
    subjects = {(s, p) for s, p, _o in held}
    assert ("member_locomo_a", "lives_in") in subjects
    assert ("member_locomo_b", "current_role") in subjects
    assert not any(s == "user" for s, _p, _o in held)


def test_control_a_personal_space_files_both_people_as_one_user(locomo, private):
    held = _current(_write(locomo, private, shared=False))
    assert {("user", "lives_in"), ("user", "current_role")} <= {(s, p) for s, p, _o in held}
    assert not any(s.startswith("member_") for s, _p, _o in held)


def test_the_askers_block_names_both_speakers_and_shows_no_one_as_user(locomo, private):
    store = _write(locomo, private, shared=True)
    conv = _conversation()
    with locomo.private_rooms([conv]):
        block, shown = locomo.kazma_block({"question": "What does Omar do for work?", "conv": 0}, conv, store)
    assert shown["facts"] >= 1
    fenced = block.split("<kazma:data", 1)[1].split("</kazma:data>", 1)[0]
    assert "Omar" in fenced and "dentist" in fenced
    assert "user " not in fenced and "User:" not in fenced


def test_the_audited_answer_is_judged_only_where_it_differs(locomo, tmp_path):
    _audit(tmp_path)
    sara, omar, _puppy = locomo.questions([_conversation()], locomo.audited_answers(tmp_path))
    asked: list[str] = []

    class Judge:
        model = "judge"

        def ask(self, prompt, *, max_tokens):
            asked.append(prompt)
            return ("yes" if "Correct Answer: Lisbon" in prompt else "no"), {"prompt_tokens": 1}

    for q in (sara, omar):
        entry = {"hypothesis": "Lisbon"}
        locomo.judge_answer(entry, q, judges=[Judge(), None])
        if q is sara:
            assert locomo.verdict(entry, q, "original", "judge") is False
            assert locomo.verdict(entry, q, "audited", "judge") is True
        else:
            # Unchanged: one verdict, read for both answers.
            assert locomo.verdict(entry, q, "audited", "judge") is locomo.verdict(entry, q, "original", "judge")
    assert len(asked) == 3


def test_the_result_file_holds_ids_and_scores_only():
    """No LoCoMo text in the repository (decision 1): the committed result
    names questions by id and holds no field of the dataset's text."""
    path = REPO / "tests" / "fixtures" / "locomo" / "answers.json"
    data = json.loads(path.read_text(encoding="utf-8"))

    def keys(value) -> set:
        if isinstance(value, dict):
            return set(value) | set().union(*(keys(v) for v in value.values()))
        if isinstance(value, list):
            return set().union(*(keys(v) for v in value)) if value else set()
        return set()

    assert not {"question", "answer", "text", "evidence", "hypothesis", "conversation"} & keys(data)
    assert all(set(r) >= {"id", "category"} for r in data["results"])
    assert len(path.read_bytes()) < 700_000
    assert "CC BY-NC 4.0" in data["attribution"]


def _row(qid: str, cat: int, oracle: bool | None) -> dict:
    row = {"id": qid, "category": cat, "block_tokens": 100}
    for c, v in (("kazma", True), ("oracle", oracle)):
        for gold in ("original", "audited"):
            row[f"{c}_{gold}"] = v
    return row


def test_a_question_the_reader_never_answered_is_counted_apart(locomo):
    """Review M1: a reader error leaves a question without a verdict. Its
    column's rate is out of the questions answered, and the summary says how
    many were not; the page prints the real denominator. Control: a summary
    without the count, today's silent drop, is refused by the page."""
    rows = [_row("q1", 4, True), _row("q2", 4, None), _row("q3", 2, False)]
    summary = locomo.summarise(rows, ("kazma", "oracle"), None)
    assert summary["unanswered"] == {"kazma": 0, "oracle": 1}
    assert summary["overall"]["oracle_n"] == 2 and summary["overall"]["oracle_original"] == 0.5
    assert summary["overall"]["kazma_n"] == 3
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import benchmarks_page
    finally:
        sys.path.pop(0)
    held = {"attribution": "LoCoMo (CC BY-NC 4.0)", "conditions": ["kazma", "oracle"], "questions": 3,
            "left_out": "category 5", "reader": "r", "reader_reasoning": "default", "judge": "j", "judge2": None,
            "written_with": "facts", "written": {"messages": 4, "facts": 2, "deep_failed": 1},
            "kazma_block_tokens": {"p50": 100}, "usage": {},
            "results": [], **summary}
    page = "\n".join(benchmarks_page._locomo(held))
    assert "50.0 % / 50.0 % (of 2)" in page and "never answered" in page and "Only the evidence sessions (oracle) 1" in page
    assert "1 messages' deep pass failed" in page
    silent = {k: v for k, v in held.items() if k != "unanswered"}
    with pytest.raises(SystemExit, match="unanswered"):
        benchmarks_page._locomo(silent)


def test_the_file_keeps_the_rows_the_code_writes(locomo):
    """Review M3: the committed rows are ``compact``'s, the shape the
    writer makes."""
    path = REPO / "tests" / "fixtures" / "locomo" / "answers.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    conditions = tuple(data["conditions"])
    for row in data["results"]:
        assert set(row) <= {"id", "conv", "category", "answer_audited", "kazma_shown", "block_tokens",
                            *conditions, *(f"{c}_cut" for c in conditions)}
        assert all(isinstance(row[c], list) and len(row[c]) == 4 for c in conditions)
    assert set(data["unanswered"]) == set(conditions)


# ── The recall fixes plan's A0: equal size, the free proxies, the own turn ──


class _Vec:
    """A stand-in embedder for the plain baselines: a hash, never the model."""

    def encode(self, text: str) -> list[float]:
        import hashlib

        return [byte / 255 for byte in hashlib.sha256(text.encode("utf-8")).digest()]


def _equal_size_run(locomo, private):
    store = _write(locomo, private, shared=True)
    conv = _conversation()
    rows = locomo.history_rows(conv, 0)
    asked = locomo.questions([conv], {})
    with locomo.private_rooms([conv]):
        shown = {q["id"]: locomo.contexts(q, conv, rows, store, _Vec()) for q in asked}
    budgets = locomo.bench.size_budgets([{"block_tokens": c["block_tokens"]} for c in shown.values()])
    locomo.fill_equal_size(shown, budgets)
    return shown, budgets, asked, rows


def test_the_equal_size_baselines_read_no_more_than_kazmas_block(locomo, private):
    """Each plain method at Kazma's median and 95th-percentile block, from
    the real recall block's tokens over the run; what the reader is shown is
    what was measured. Control: ten rounds read whole, W9's baseline, put in
    an equal-size column overruns a size it does not fit."""
    shown, budgets, asked, rows = _equal_size_run(locomo, private)
    bench = locomo.bench
    assert budgets["p50"] > 0 and budgets["p95"] >= budgets["p50"]
    assert all(name in ctx for ctx in shown.values() for name in bench.EQUAL_SIZE)
    assert bench.equal_size_problems(shown, budgets, locomo.read_messages) == []
    qid = asked[0]["id"]
    shown[qid]["entries"]["bm25_p50"] = rows
    shown[qid]["bm25_p50"] = locomo.read_messages(rows)
    small = {"p50": 5, "p95": budgets["p95"]}
    assert f"{qid} bm25_p50" in bench.equal_size_problems(shown, small, locomo.read_messages)


def test_the_free_proxies_read_locomos_evidence_ids(locomo, private):
    """An evidence message shown, every evidence session shown, the answer's
    text read; each per condition, with no model. A question whose evidence
    no condition showed says so."""
    shown, _budgets, asked, _rows = _equal_size_run(locomo, private)
    omar = next(q for q in asked if q["evidence"] == ["D1:2"])
    row = locomo.row_proxies(omar, shown[omar["id"]])
    assert row["proxies"]["bm25_top10"] == [True, True, True]  # four messages: all shown, "dentist" read
    assert set(row["proxies"]) == set(locomo.RETRIEVED)
    nobody = {**omar, "evidence": ["D9:9"], "original": "a red bicycle"}
    assert locomo.proxies(nobody, shown[omar["id"]]["entries"]["bm25_top10"], "no bicycle here")[:2] == [False, False]
    assert locomo.evidence_ids(["D1:3; D2:1", "D10:4"]) == {"D1:3", "D2:1", "D10:4"}


def _empty_store(folder: Path) -> Path:
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    store = folder / "empty.db"
    conn = sqlite3.connect(str(store))
    try:
        ensure_primary_schema(conn)
        conn.commit()
    finally:
        conn.close()
    return store


def test_a_message_joined_to_a_shown_line_counts_as_shown(locomo, private, monkeypatch):
    """A follow-up or an answer joined to a recalled line (its
    ``metadata["joined"]``) is shown inside that line, so the evidence proxy
    counts it. Control: the line's own message alone is not the evidence."""
    from kazma_core.memory import recall as recall_module
    from kazma_core.memory.recall import RecallHit, RecallResult

    conv = _conversation()
    rows = locomo.history_rows(conv, 0)
    first, second = rows[0]["row"]["id"], rows[1]["row"]["id"]
    hit = RecallHit(id=first, content=SARA_HOME, score=1.0, kind="episode",
                    metadata={"display": f"Sara: {SARA_HOME} -> then: Omar: {OMAR_JOB}", "joined": [second]})
    monkeypatch.setattr(recall_module, "recall", lambda *_a, **_k: RecallResult(beliefs=[], episodes=[hit]))
    _block, _shown, ids = locomo.kazma_recall({"question": "What does Omar do?", "conv": 0}, conv,
                                              _empty_store(private))
    assert ids == [first, second]
    omar = {"evidence": ["D1:2"], "original": "dentist"}
    assert locomo.proxies(omar, [e for e in rows if e["row"]["id"] in ids], "")[0] is True
    assert locomo.proxies(omar, [e for e in rows if e["row"]["id"] == first], "")[0] is False


def test_the_own_turns_sample_is_fixed_drawn_by_category_and_holds_ids_only(locomo):
    sample = json.loads(locomo.TURN_SAMPLE.read_text(encoding="utf-8"))
    assert sample["size"] == len(sample["ids"]) == len(set(sample["ids"])) == 300
    assert sum(sample["by_category"].values()) == 300 and set(sample) == {
        "seed", "drawn_from", "size", "by_category", "ids"}
    assert all(i.startswith("locomo_") for i in sample["ids"])
