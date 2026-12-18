"""The Kazma Guide's held-out (sealed) questions: their shape only, never their score.

``tests/fixtures/guide/sealed_questions.json`` is written by someone who has
seen neither the examples nor the development set, and is scored only by
``python scripts/guide_bench.py sealed --look "why"`` with the real models.
CI checks its shape (``guide.release.sealed_problems``): the header, unique
ids, known topics and styles, the counts, and no question equal -- after
normalization -- to an example, a development question or another sealed
one. None is written yet: an empty set has no shape problem.

The three sets stay apart: the examples, the development set and the sealed
set share no question; the development recording holds no sealed question;
only the bench's ``sealed`` command reads the sealed file, and no test
scores it. Negative controls: copies with a question equal to an example
and to a development question, a bad id and short counts are rejected.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from kazma_core.guide.release import sealed_problems
from kazma_core.guide.topics import STYLES, TOPICS, VAGUE, examples, normalized

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "guide"
SEALED = FIXTURES / "sealed_questions.json"
BENCH = ROOT / "scripts" / "guide_bench.py"


def _sealed() -> dict:
    return json.loads(SEALED.read_text(encoding="utf-8"))


def _second_set() -> list[dict]:
    return json.loads((FIXTURES / "second_set.json").read_text(encoding="utf-8"))["questions"]


def _problems(data: dict) -> list[str]:
    return sealed_problems(data, examples(), _second_set(), [t.id for t in TOPICS])


def _a_whole_set() -> dict:
    """A synthetic set of the right size (never scored: shape only)."""
    questions, n = [], 0
    for style in STYLES:
        for tp in [t.id for t in TOPICS if t.id != VAGUE] + [None] * 20:
            for k in range(3 if tp else 1):
                n += 1
                questions.append({"id": f"h{n:03d}", "topic": tp, "style": style,
                                  "text": f"synthetic question {n} about {tp or 'nothing'} in {style} ({k})"})
    return {"version": 1, "author": "a writer", "created": "2026-12-20", "brief": "titles and summaries only",
            "questions": questions}


def test_the_sealed_file_has_its_shape() -> None:
    assert _problems(_sealed()) == []


def test_a_whole_synthetic_set_passes_the_shape() -> None:
    data = _a_whole_set()
    assert len(data["questions"]) == 4 * (25 * 3 + 20)
    assert _problems(data) == []


def test_control_a_question_equal_to_an_example_is_rejected() -> None:
    data = copy.deepcopy(_sealed())
    example = examples()[0]
    data.update(author="a writer", created="2026-12-20", brief="titles only")
    data["questions"] = [{"id": "h001", "topic": example["topic"], "style": example["style"],
                          "text": "  " + example["text"].upper() + " ?"}]
    assert any("equals an example" in p for p in _problems(data))


def test_control_a_question_equal_to_a_development_question_is_rejected() -> None:
    data = copy.deepcopy(_sealed())
    dev = _second_set()[5]
    data.update(author="a writer", created="2026-12-20", brief="titles only")
    data["questions"] = [{"id": "h001", "topic": dev["topic"], "style": dev["style"], "text": dev["text"]}]
    assert any("equals a development question" in p for p in _problems(data))


def test_control_a_bad_header_id_or_count_is_rejected() -> None:
    data = {"version": 2, "questions": [{"id": "s1", "topic": "no.such", "style": "fr", "text": "q"},
                                        {"id": "s1", "topic": None, "style": "en", "text": "q"}]}
    found = " | ".join(_problems(data))
    for words in ("version must be 1", "names no author", "h and three digits", "used twice", "no.such",
                  "style 'fr'", "the same question twice", "fewer than 3 questions", "fewer than 20 vague"):
        assert words in found, words


def test_the_three_sets_share_no_question() -> None:
    ex = {normalized(r["text"]) for r in examples()}
    dev = {normalized(q["text"]) for q in _second_set()}
    sealed = {normalized(q["text"]) for q in _sealed()["questions"]}
    assert not ex & dev and not ex & sealed and not dev & sealed


def test_the_development_recording_holds_no_sealed_question() -> None:
    from kazma_core.memory.benchmark import ReplayEmbedder

    for name in ("standard", "light"):
        replay = ReplayEmbedder(FIXTURES / f"vectors-{name}.npz")
        for q in _sealed()["questions"]:
            with pytest.raises(KeyError):
                replay.encode(q["text"])


def test_only_the_sealed_command_reads_the_sealed_set() -> None:
    """The bench's ``run`` and ``sweep`` never open it, and no test scores it."""
    source = BENCH.read_text(encoding="utf-8")
    bodies = {}
    for m in re.finditer(r"\ndef (\w+)\(", source):
        end = source.find("\ndef ", m.end())
        bodies[m.group(1)] = source[m.end():end if end > 0 else len(source)]
    users = sorted(name for name, body in bodies.items() if "SEALED" in body)
    assert users == ["_cmd_sealed", "set_problems"], users
    assert not re.search(r"decide\(|topic_scores\(|encode\(", bodies["set_problems"]), \
        "set_problems compares the sealed texts with the examples; it never scores them"
    scoring = [p.name for p in (ROOT / "tests").glob("test_*.py")
               if p.name != Path(__file__).name and "guide_bench" in (text := p.read_text(encoding="utf-8"))
               and ("_cmd_sealed" in text or "sealed_questions" in text)]
    assert scoring == [], f"a test scores the sealed set: {scoring}"


def test_nothing_calls_the_development_set_held_out() -> None:
    about = json.loads((FIXTURES / "second_set.json").read_text(encoding="utf-8"))["about"]
    assert "NOT a held-out set" in about
    assert not re.search(r"(?i)second set[^.]*\bis (?:a )?held[- ]out", about)
