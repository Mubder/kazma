"""MemoryAgentBench's AR and CR splits the product's way (the memory plan's
W9, ``scripts/memoryagentbench_bench.py``), on text of our own: no dataset
text, no model call.

* A context is cut at line ends into chunks of at most the declared size,
  nothing lost or reordered; a line longer than a chunk is cut, never kept
  whole past the size (the control: a chunker that keeps lines whole).
* An answer is right by MemoryAgentBench's substring exact match: case,
  punctuation and articles aside, a gold answer in the reply. Control: a
  reply that names something else is wrong.
* A question the reader never answered is counted apart, and each rate
  says what it is out of; the page prints both, and refuses a file that
  does not count them.
* A data folder holding other bytes than the measured revision is refused.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def mab():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import benchmarks_page
        import memoryagentbench_bench
    finally:
        sys.path.pop(0)
    return memoryagentbench_bench, benchmarks_page


def test_a_context_is_cut_at_line_ends_and_nothing_is_lost(mab):
    m, _page = mab
    text = "".join(f"Fact {i}: the lamp in room {i} is blue.\n" for i in range(300)) + "x" * 9000 + "\nend\n"
    parts = m.chunks(text, size=1000)
    assert "".join(parts) == text
    assert all(len(p) <= 1000 for p in parts)
    assert all(p.endswith("\n") for p in parts[:5])
    # Control: keeping a long line whole would pass the size.
    assert max(len(line) for line in text.splitlines(keepends=True)) > 1000


def test_substring_exact_match_as_the_benchmark_scores(mab):
    m, _page = mab
    assert m.right("I think it is in France.", ["france"])
    assert m.right("The Bishop expressed glacial feelings towards Napoleon.",
                   ["Bishop expressed glacial feelings towards Napoleon"])
    assert not m.right("Belgium", ["France", "French Republic"])


def test_a_question_never_answered_is_counted_and_printed(mab):
    m, page = mab
    rows = [{"id": "a_q0", "set": "s1", "kazma": True, "bm25_top10": True},
            {"id": "a_q1", "set": "s1", "kazma": None, "bm25_top10": False}]
    summary = m.summarise(rows, ("kazma", "bm25_top10"))
    assert summary["unanswered"] == {"kazma": 1, "bm25_top10": 0}
    assert summary["overall"]["kazma_n"] == 1 and summary["overall"]["kazma"] == 1.0
    held = {"attribution": m.ATTRIBUTION, "conditions": ["kazma", "bm25_top10"], "instances": 1, "questions": 2,
            "reader": "r", "reader_reasoning": "default", "scored_by": "substring exact match",
            "written": {"chunks": 3, "deep_failed": 0, "facts": 2}, "written_with": "facts",
            "usage": {"calls": 3}, **summary}
    text = "\n".join(page._mab(held))
    assert "100.0 % (of 1)" in text and "never answered" in text
    with pytest.raises(SystemExit, match="unanswered"):
        page._mab({k: v for k, v in held.items() if k != "unanswered"})


def test_other_bytes_than_the_measured_revision_are_refused(mab, tmp_path):
    m, _page = mab
    for name in m.SOURCE["sha256"]:
        (tmp_path / name).write_bytes(b"not the dataset")
    for name in m.FILES.values():
        (tmp_path / name).write_text("[]", encoding="utf-8")
    with pytest.raises(SystemExit, match="not MemoryAgentBench"):
        m.instances(tmp_path)


def test_the_result_file_holds_ids_and_scores_only():
    path = REPO / "tests" / "fixtures" / "memoryagentbench" / "answers.json"
    if not path.is_file():
        pytest.skip("no run committed yet")
    data = json.loads(path.read_text(encoding="utf-8"))
    for row in data["results"]:
        assert set(row) <= {"id", "set", *data["conditions"]}
    assert "MIT" in data["attribution"] and set(data["unanswered"]) == set(data["conditions"])


def _plan_pct(value: float) -> str:
    """A rate as the plan prints it: a whole percent when the figure is whole."""
    points = float(value) * 100
    whole = round(points)
    if abs(points - whole) < 1e-6:
        return f"{int(whole)} %"
    return f"{points:.1f} %"


def test_the_plan_names_each_multihop_set_from_the_result_file():
    """The plan's MemoryAgentBench item prints each multi-hop consolidation
    set's three rates from the result file (Kazma / BM25 / bge-m3).

    Control: one of those BM25 rates is 16 %, so "under 16 %" is false, and
    a single-hop set sits above 16 %, so that claim is not about every set.
    """
    path = REPO / "tests" / "fixtures" / "memoryagentbench" / "answers.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    plan = (REPO / "docs" / "plans" / "MEMORY_TOP_SCORES_PLAN.md").read_text(encoding="utf-8")
    folded = " ".join(plan.split())
    conditions = ("kazma", "bm25_top10", "bge_top10")
    names = [name for name in data["sets"] if name.startswith("factconsolidation_mh_")]
    assert names, "the result file has no multi-hop consolidation set"
    for name in names:
        row = data["sets"][name]
        shown = " / ".join(_plan_pct(row[c]) for c in conditions)
        assert f"`{name}` {shown}" in folded, shown
        assert all(row[c] <= 0.16 for c in conditions)
    assert any(abs(data["sets"][name]["bm25_top10"] - 0.16) < 1e-9 for name in names)
    assert "under 16 %" not in plan
    assert data["sets"]["factconsolidation_sh_6k"]["kazma"] > 0.16
    six = data["sets"]["factconsolidation_mh_6k"]
    assert six["kazma"] > six["bm25_top10"]
    assert f"ahead at 6k ({_plan_pct(six['kazma'])} against {_plan_pct(six['bm25_top10'])})" in folded


# ── The recall fixes plan's A0: equal size and the free proxies ─────────────


def test_the_equal_size_baselines_read_no_more_than_kazmas_block(mab, tmp_path, monkeypatch):
    """A long text a chunk a turn, the real recall block on its store, each
    plain method at Kazma's sizes; the proxies by the benchmark's own match
    (a chunk holding the gold shown, the gold read). Control: ten chunks in
    an equal-size column, past a size they do not fit."""
    import kazma_core.paths as paths
    from kazma_core.memory import recall

    m, _page = mab
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "home"))
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    monkeypatch.setattr("kazma_core.memory.embedder.encode_text_to_blob", lambda text: None)
    for module, name in ((paths, "primary_memory_db"), (recall, "_memory_zone")):
        monkeypatch.setattr(module, name, getattr(module, name))
    text = "\n".join(f"Line {i}: the lighthouse keeper's cat is called Pebble." if i == 7 else
                     f"Line {i}: the harbour was quiet that evening and the boats stayed in." for i in range(60))
    inst = {"id": "Accurate_Retrieval_0", "set": "ruler_qa1_197K", "context": text,
            "questions": ["What is the lighthouse keeper's cat called?"], "answers": [["Pebble"]]}
    folder = tmp_path / "run"
    (folder / "stores").mkdir(parents=True)
    m.locomo._seed(m.history_rows(inst), folder / "stores" / f"{inst['id']}.db",
                   folder / "stores" / f"{inst['id']}.ops.db")

    class _Cached:
        def __init__(self, *_a):
            pass

        def fill(self, _texts):
            return None

        def encode(self, text):
            import hashlib

            return [b / 255 for b in hashlib.sha256(text.encode("utf-8")).digest()]

    monkeypatch.setattr(m.bench, "CachedEmbedder", _Cached)
    shown, budgets, _embedder = m.build_contexts([inst], folder, tmp_path)
    assert m.bench.equal_size_problems(shown, budgets, m.read_chunks) == []
    ctx = shown["Accurate_Retrieval_0_q0"]
    row = m.row_proxies(["Pebble"], ctx)
    assert row["proxies"]["bm25_top10"] == [True, None, True]
    assert set(row["proxies"]) == set(m.RETRIEVED)
    entries = ctx["entries"]["bm25_top10"] * 4
    ctx["entries"]["bge_p95"], ctx["bge_p95"] = entries, m.read_chunks(entries)
    assert "Accurate_Retrieval_0_q0 bge_p95" in m.bench.equal_size_problems(
        shown, {"p50": budgets["p50"], "p95": 5}, m.read_chunks)


def test_the_own_turns_sample_is_fixed_drawn_by_set_and_holds_ids_only(mab):
    m, _page = mab
    sample = json.loads(m.TURN_SAMPLE.read_text(encoding="utf-8"))
    assert sample["size"] == len(set(sample["ids"])) == 300 and sum(sample["by_category"].values()) == 300
    assert all("_q" in i for i in sample["ids"])
