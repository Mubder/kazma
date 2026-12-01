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
