"""What the recall block keeps of what recall returned (a model consult's
step 0, 2026-12), in the benchmark harnesses.

Until 2026-12-10 the LongMemEval harness counted the memories recall
returned ("shown") and called every answer session among them shown. A full
block leaves a line out (``format_recall_block`` ends a section at the first
line that does not fit), so on a full block that count overstated what the
reader was shown, and no run said whether an answer the block cut sat in a
weak ("possibly related") line or a strong one.

* The lines kept are read from the block's own text: each episode line
  carries its id, ``(memory ID)`` after a whole line and
  ``memory_read("ID")`` in the note after a cut one, in English and Arabic.
  Controls: a block that keeps every line keeps every id; an id written in a
  memory's text is not a line.
* An answer the block cut is told by the line its memory had: strong or
  weak, cut short or left out; spread over memories when none holds it.
* LongMemEval's ``ask``/``block_lines`` and MemoryAgentBench's
  ``block_lines`` count through the same reading.
* A turn run's cache gives each turn's tools beside the verdicts; a cache of
  another run is refused. A turn keeps each call's arguments in its cache.
* A review that read the report split's results is logged as a look, by the
  report files it read; a dev file is refused (the control).
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
FILLER = "We talked about the garden, the weather and the week ahead. "
FILLER_AR = "تكلمنا عن الحديقة والطقس والأسبوع القادم. "
#: Each planted memory read whole (its line is cut): id -> text.
WHOLE: dict[str, str] = {}


@pytest.fixture(scope="module")
def lme():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import longmemeval_bench
        import memoryagentbench_bench
    finally:
        sys.path.pop(0)
    return longmemeval_bench, memoryagentbench_bench


def _hit(n: int, *, weak: bool = False, answer: str = "", arabic: bool = False):
    from kazma_core.memory.recall import RecallHit, _shown

    filler = FILLER_AR if arabic else FILLER
    question = (f"سؤال {n} عن رحلتي " if arabic else f"Question {n} about my trip ") + filler * 3
    reply = ("جواب " if arabic else "Answer ") + filler * (10 if arabic else 6) + (f" {answer}" if answer else "")
    meta = _shown(question, reply, "")
    if weak:
        meta["strength"] = "weak"
    hit = RecallHit(id=f"e_{n:08x}aa", content=question[:400], score=1.0 - n * 0.05, metadata=meta)
    WHOLE[hit.id] = f"{question} {reply}"
    return hit


def _result(hits):
    from kazma_core.memory.recall import RecallResult

    return RecallResult(beliefs=[], episodes=hits)


def _block(result, max_tokens: int = 1500) -> str:
    from kazma_core.memory.recall import format_recall_block

    return format_recall_block(result, max_tokens=max_tokens)


# ── (a) the lines kept, by the ids in the block's text ─────────────────────


def test_the_lines_kept_are_read_from_the_blocks_ids(lme):
    bench, _mab = lme
    hits = [_hit(n) for n in range(8)]
    result = _result(hits)
    tight = _block(result, max_tokens=900)
    kept = bench.kept_ids(result, tight)
    # Recall returned eight; the block kept the first lines that fit.
    assert 0 < len(kept) < len(hits) and kept == [h.id for h in hits[: len(kept)]]
    # Control: a block with room for every line keeps every id.
    assert bench.kept_ids(result, _block(result, max_tokens=8000)) == [h.id for h in hits]


def test_an_id_in_a_memorys_text_is_not_a_line(lme):
    bench, _mab = lme
    hits = [_hit(n) for n in range(8)]
    left_out = hits[-1].id
    # The first memory's own words name the last one's id.
    hits[0].metadata["display"] = f"User: see {left_out} and {left_out}) / Assistant: ok"
    result = _result(hits)
    block = _block(result, max_tokens=900)
    assert left_out in block and left_out not in bench.kept_ids(result, block)


def test_an_arabic_cut_lines_id_is_read_from_its_arabic_note(lme):
    bench, _mab = lme
    hits = [_hit(n, arabic=True) for n in range(3)]
    result = _result(hits)
    block = _block(result)
    assert "يقرأ الذاكرة كاملة" in block
    assert bench.kept_ids(result, block) == [h.id for h in hits]


# ── (b) the line of each cut answer ────────────────────────────────────────


@pytest.mark.parametrize(("weak", "kind"), [(True, "weak_cut"), (False, "strong_cut")])
def test_a_cut_answer_in_a_kept_line_is_told_weak_or_strong(lme, weak, kind):
    bench, _mab = lme
    hits = [_hit(0), _hit(1, weak=weak, answer="The hotel was Al Bustan.")]
    hits.append(_hit(2))
    # The memory read whole holds the answer; its line is cut before it.
    whole = {h.id: WHOLE[h.id] for h in hits}
    result = _result(hits)
    block = _block(result)
    kept = bench.kept_ids(result, block)
    assert "Al Bustan" not in block and hits[1].id in kept
    holds = lambda h: "Al Bustan" in whole[h.id]  # noqa: E731
    assert bench.cut_line(result, kept, holds) == kind


@pytest.mark.parametrize(("weak", "kind"), [(True, "weak_left_out"), (False, "strong_left_out")])
def test_a_cut_answer_whose_line_was_left_out_is_told_so(lme, weak, kind):
    bench, _mab = lme
    hits = [_hit(n) for n in range(7)] + [_hit(7, weak=weak, answer="The hotel was Al Bustan.")]
    whole = {h.id: WHOLE[h.id] for h in hits}
    result = _result(hits)
    block = _block(result, max_tokens=900)
    kept = bench.kept_ids(result, block)
    assert hits[7].id not in kept
    assert bench.cut_line(result, kept, lambda h: "Al Bustan" in whole[h.id]) == kind


def test_a_strong_kept_line_outranks_a_weak_one_and_none_is_spread(lme):
    bench, _mab = lme
    hits = [_hit(0, weak=True), _hit(1), _hit(2)]
    result = _result(hits)
    kept = [h.id for h in hits]
    holders = {hits[0].id, hits[1].id}
    assert bench.cut_line(result, kept, lambda h: h.id in holders) == "strong_cut"
    assert bench.cut_line(result, kept, lambda h: h.id == hits[0].id) == "weak_cut"
    # No one memory holds the whole answer.
    assert bench.cut_line(result, kept, lambda h: False) == "spread"


def test_the_summary_counts_lines_kinds_and_wrong_answers(lme):
    bench, _mab = lme
    rows = [
        {"returned": 5, "kept": 5, "listing": False, "every_answer_session": True, "every_answer_session_kept": True,
         "answer_in_shown": True, "answer_in_block": True, "kazma": True},
        {"returned": 12, "kept": 7, "listing": True, "every_answer_session": True,
         "every_answer_session_kept": False, "answer_in_shown": True, "answer_in_block": False,
         "cut": "strong_left_out", "kazma": False},
        {"returned": 5, "kept": 5, "listing": False, "every_answer_session": None, "every_answer_session_kept": None,
         "answer_in_shown": True, "answer_in_block": False, "cut": "weak_cut", "kazma": True},
    ]
    out = bench.kept_summary(rows, verdict="kazma")
    overall = out["overall"]
    assert (overall["returned"], overall["kept"], overall["questions_with_a_line_left_out"]) == (22, 17, 1)
    assert (overall["every_answer_session"], overall["every_answer_session_kept"]) == (2, 1)
    assert overall["cut"]["all"] == 2 and overall["cut"]["weak_cut"] == 1 and overall["cut"]["strong_left_out"] == 1
    assert overall["cut_wrong"] == {**dict.fromkeys(bench.CUT_KINDS, 0), "strong_left_out": 1, "all": 1}
    assert out["lists"]["n"] == 1 and out["lists"]["kept"] == 7


# ── The harnesses count through it ─────────────────────────────────────────


def _lme_item(answer_text: str) -> dict:
    sessions, ids, dates = [], [], []
    others = ["How do I boil an egg?", "Recommend a film about space.", "What is the capital of Peru?"]
    for n, text in enumerate([answer_text, *others]):
        sessions.append([{"role": "user", "content": text, **({"has_answer": True} if n == 0 else {})},
                         {"role": "assistant", "content": "Noted, thanks for telling me."}])
        ids.append(f"s{n}")
        dates.append(f"2023/05/{10 + n:02d} (Wed) 09:{n:02d}")
    return {"question_id": "q1", "question_type": "single-session-user",
            "question": "Which degree did I graduate with?", "answer": "Business Administration",
            "question_date": "2023/06/01 (Thu) 10:00", "haystack_sessions": sessions,
            "haystack_session_ids": ids, "haystack_dates": dates, "answer_session_ids": ["s0"]}


def test_longmemeval_rows_say_the_lines_kept_and_the_cut_line(lme, monkeypatch, tmp_path):
    bench, _mab = lme
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    long = _lme_item("About my degree: " + "We also talked about the long drive to work that morning. " * 40
                     + "I graduated in Business Administration.")
    row = bench.block_lines(long, bench.history_rows(long))
    assert (row["returned"], row["kept"]) == (1, 1) and row["every_answer_session_kept"] is True
    assert row["answer_in_shown"] and row["answer_in_block"] is False and row["cut"] == "weak_cut"
    asked = bench.ask(long, bench.history_rows(long))
    assert asked["kept"] == 1 and asked["every_answer_session_kept"] is True
    # Control: a short answer is in the block, and no cut is named.
    short = bench.block_lines(*(lambda i: (i, bench.history_rows(i)))(
        _lme_item("I graduated with a degree in Business Administration last year.")))
    assert short["answer_in_block"] and "cut" not in short


def test_memoryagentbench_rows_say_the_lines_kept_and_the_cut_line(lme, monkeypatch, tmp_path):
    bench, mab = lme
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    long_part = "The harbour log for the spring season. " + FILLER * 60 + "The ship was named Dhow Star."
    inst = {"id": "t1", "set": "eventqa_65536", "context": long_part + "\n" + "Unrelated notes about bread.",
            "questions": ["What was the harbour log ship named?", "What was the bread note about?"],
            "answers": [["Dhow Star"], ["bread"]]}
    rows = mab.history_rows(inst)
    store = tmp_path / "t1.db"
    conn = sqlite3.connect(store)
    conn.row_factory = sqlite3.Row
    ensure_primary_schema(conn)
    bench._seed_history(conn, rows)
    conn.close()
    by_id = {e["row"]["id"]: e for e in rows}
    cut = mab.block_lines(inst, 0, store, by_id)
    assert cut["answer_chunk_returned"] and cut["answer_chunk_kept"] and cut["kept"] == cut["returned"]
    assert cut["answer_in_shown"] and cut["answer_in_block"] is False and cut["cut"] in ("weak_cut", "strong_cut")
    shown = mab.block_lines(inst, 1, store, by_id)
    assert shown["answer_in_block"] and "cut" not in shown


# ── (c) a turn run's tools, from its cache ─────────────────────────────────


def _turn_entry(tools: dict, verdict: str, calls: list | None = None) -> dict:
    usage = {"calls": 2, "tool_requests": sum(tools.values()), "tools": tools}
    if calls is not None:
        usage["tool_calls"] = calls
    return {"kazma_turn": {"reader_usage": usage, "judged": {"judge-a": {"verdict": verdict}}}}


def test_the_turn_tools_are_read_beside_the_verdicts(lme, tmp_path):
    bench, _mab = lme
    cache = {"q1": _turn_entry({"memory_list": 1}, "no"),
             "q2": _turn_entry({"memory_search": 2}, "yes",
                               [{"tool": "memory_search", "arguments": {"query": "the secret words"}, "found": 0}]),
             "q3": _turn_entry({}, "yes")}
    rows = [{"id": "q1", "type": "multi-session", "kazma": True, "kazma_turn": False},
            {"id": "q2", "type": "temporal-reasoning", "kazma": False, "kazma_turn": True},
            {"id": "q3", "type": "multi-session", "kazma": True, "kazma_turn": True}]
    held = bench.turn_tools(cache, rows)
    assert held["lost"]["ids"] == ["q1"] and held["lost"]["tools"] == {"memory_list": 1}
    assert held["gained"]["ids"] == ["q2"] and held["both_right"]["no_tool"] == 1
    assert held["arguments_kept"] == 1
    # A call's kind is kept, never its words.
    assert "the secret words" not in json.dumps(held)
    assert held["results"][1]["calls"] == [{"tool": "memory_search", "arguments": ["query"], "found": 0}]
    run = tmp_path / "answers.json"
    run.write_text(json.dumps({"split": "dev", "judge": "judge-a", "conditions": ["kazma", "kazma_turn"],
                               "results": rows}), encoding="utf-8")
    good = tmp_path / "cache.json"
    good.write_text(json.dumps(cache), encoding="utf-8")
    out = tmp_path / "tools.json"
    assert bench._cmd_turn_tools(run, good, out) == 0 and json.loads(out.read_text(encoding="utf-8"))["lost"]
    # Control: another run's cache (a verdict that differs) is refused.
    other = tmp_path / "other.json"
    other.write_text(json.dumps({**cache, "q1": _turn_entry({"memory_list": 1}, "yes")}), encoding="utf-8")
    assert bench._cmd_turn_tools(run, other, tmp_path / "no.json") == 2 and not (tmp_path / "no.json").exists()


# ── (d) a reading of the report split, logged as a look ────────────────────


def test_a_reading_of_the_report_split_is_logged_and_a_dev_file_refused(lme, monkeypatch, tmp_path):
    bench, _mab = lme
    looks = tmp_path / "report_looks.json"
    monkeypatch.setattr(bench, "LOOKS", looks)
    bench.log_reading("2026-12-06", "abc123", "an outside review read the per-question results",
                      ["answers_report_d1.json", "retrieval_report.json"])
    held = json.loads(looks.read_text(encoding="utf-8"))["looks"]
    assert held == [{"date": "2026-12-06", "reason": "an outside review read the per-question results",
                     "commit": "abc123", "command": "read answers_report_d1.json, retrieval_report.json"}]
    # Control: a dev file is no look at the report split; no reason, no log.
    with pytest.raises(SystemExit):
        bench.log_reading("2026-12-06", "abc123", "why", ["answers_dev_d1.json"])
    with pytest.raises(SystemExit):
        bench.log_reading("2026-12-06", "abc123", " ", ["answers_report_d1.json"])
    assert len(json.loads(looks.read_text(encoding="utf-8"))["looks"]) == 1
