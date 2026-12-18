"""The Kazma Guide's router, replayed on the real models' recorded vectors.

``scripts/guide_bench.py vectors`` recorded every example's and development
question's vector with the pinned Standard (bge-m3) and Light (IBM Granite
97M) models, int8 per vector (``tests/fixtures/guide/vectors-*.npz``). CI
replays them through the product's own rule (``guide.router``) -- no model
is loaded here:

* each model's thresholds are the ones its sweep chose and recorded
  (``tests/fixtures/guide/thresholds.json``), and the judging half of the
  development set scores at least what the record says;
* vague and off-topic development questions reach no confident answer in
  at least 90% (every style pooled);
* every example, routed against the others alone, reaches its own topic at
  least as often as locked here.

Negative controls (§28): Phase 0's rule (an absolute 0.50 cosine floor)
leaves the off-topic questions answered; the nearest topic with no floor
answers every one of them; a text the recording does not hold fails
instead of being guessed. The rule itself is pinned on synthetic scores.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from kazma_core.guide.router import Decision, background, decide, topic_scores
from kazma_core.guide.topics import THRESHOLDS, VAGUE, Thresholds

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import guide_bench as bench  # noqa: E402

CHOICES = json.loads((ROOT / "tests" / "fixtures" / "guide" / "thresholds.json").read_text(encoding="utf-8"))

#: Leave-one-out on the examples, the nearest topic of the others: at least
#: this many per style (of 70). Lock again when the examples change
#: (``python scripts/guide_bench.py run``).
LOCKED_NEAREST = {
    "standard": {"en": 58, "ar-msa": 64, "ar-kw": 54, "mixed": 60},
    "light": {"en": 54, "ar-msa": 57, "ar-kw": 50, "mixed": 58},
}


def _choice(name: str) -> dict:
    model = bench.MODELS[name]
    return [c for c in CHOICES["choices"] if c["model"] == model][-1]


@pytest.fixture(scope="module")
def questions() -> list[dict]:
    return bench.load_second_set()


@pytest.fixture(scope="module", params=["standard", "light"])
def replay(request, questions):
    """A model's recording, and every development question's topic scores
    against its examples (computed once)."""
    embedder = bench._replay(request.param)
    vectors = bench.example_vectors(embedder)
    scores = {q["id"]: topic_scores(embedder.encode(q["text"]), vectors) for q in questions}
    return request.param, embedder, scores


def _route(scores, questions, rule) -> list[dict]:
    return [bench.outcome(q, rule(scores[q["id"]])) for q in questions]


def _pooled(summary: dict, key: str, total: str) -> float:
    rows = summary["styles"].values()
    return sum(r[key] for r in rows) / sum(r[total] for r in rows)


# ── the recorded choice holds ────────────────────────────────────────────


@pytest.mark.parametrize("name", ["standard", "light"])
def test_the_shipped_thresholds_are_the_recorded_choice(name: str) -> None:
    choice = _choice(name)
    shipped = THRESHOLDS[bench.MODELS[name]]
    assert (shipped.evidence, shipped.margin) == (choice["evidence"], choice["margin"])
    assert choice["why"] and choice["how"], "a choice names why and how it was made"


def test_the_judging_half_scores_what_the_record_says(replay, questions) -> None:
    name, _embedder, scores = replay
    th = THRESHOLDS[bench.MODELS[name]]
    judge = [q for q in questions if bench.half(q) == "judge"]
    now = bench.summarize(_route(scores, judge, lambda s: decide(s, th)))
    recorded = _choice(name)["judging"]
    for style, row in now["styles"].items():
        was = recorded["styles"][style]
        assert row["right"] >= was["right"] and row["wrong"] <= was["wrong"], (name, style, row, was)
        assert row["abstained"] >= was["abstained"], (name, style, row, was)


def test_vague_and_off_topic_questions_get_no_confident_answer(replay, questions) -> None:
    name, _embedder, scores = replay
    th = THRESHOLDS[bench.MODELS[name]]
    summary = bench.summarize(_route(scores, questions, lambda s: decide(s, th)))
    assert _pooled(summary, "abstained", "off") >= 0.90, (name, summary["styles"])
    assert _pooled(summary, "wrong", "in_scope") <= 0.03, (name, summary["styles"])


def test_each_example_finds_its_topic_among_the_others(replay) -> None:
    name, embedder, _scores = replay
    found = bench.leave_one_out(embedder)["styles"]
    for style, floor in LOCKED_NEAREST[name].items():
        assert found[style]["nearest_right"] >= floor, (name, style, found[style])


# ── negative controls ────────────────────────────────────────────────────


def _phase0_rule(scores: dict[str, float]) -> Decision:
    best = max(scores, key=scores.__getitem__)
    return Decision("answer", topic=best, best=best) if scores[best] >= 0.50 else Decision("menu", reason="not_sure")


def _nearest(scores: dict[str, float]) -> Decision:
    best = max(scores, key=scores.__getitem__)
    return Decision("answer", topic=best, best=best)


def test_control_phase_0s_absolute_floor_leaves_off_topic_questions_answered(replay, questions) -> None:
    name, _embedder, scores = replay
    summary = bench.summarize(_route(scores, questions, _phase0_rule))
    assert _pooled(summary, "abstained", "off") < 0.90, (name, summary["styles"])
    if name == "light":
        assert _pooled(summary, "abstained", "off") == 0.0, "Light's cosines never fall below 0.50"


def test_control_the_nearest_topic_answers_every_off_topic_question(replay, questions) -> None:
    name, _embedder, scores = replay
    summary = bench.summarize(_route(scores, questions, _nearest))
    assert _pooled(summary, "abstained", "off") == 0.0, (name, summary["styles"])


def test_control_a_text_the_recording_lacks_fails() -> None:
    embedder = bench._replay("standard")
    with pytest.raises(KeyError, match="no recorded vector"):
        embedder.encode("a question nobody recorded")


# ── the rule, on synthetic scores ────────────────────────────────────────

TH = Thresholds(0.10, 0.05)
_BACKGROUND = {f"bg.{i}": 0.30 for i in range(15)}


def _scores(**top: float) -> dict[str, float]:
    return {**_BACKGROUND, **{k.replace("__", "."): v for k, v in top.items()}}


def test_a_clear_winner_is_answered() -> None:
    d = decide(_scores(problems__update=0.60, problems__database=0.45), TH)
    assert (d.kind, d.topic) == ("answer", "problems.update")


def test_close_topics_are_offered_as_choices_best_first() -> None:
    d = decide(_scores(problems__update=0.60, problems__database=0.58, setup__missing_part=0.57,
                       models__costs=0.565), TH)
    assert d.kind == "choose" and d.choices == ("problems.update", "problems.database", "setup.missing_part")


def test_a_close_second_below_the_floor_leaves_one_answer() -> None:
    d = decide(_scores(problems__update=0.41, problems__database=0.39), TH)
    assert d.kind == "answer" and d.topic == "problems.update", (d, background(_scores()))
    d = decide(_scores(problems__update=0.405, problems__database=0.395), Thresholds(0.10, 0.05))
    assert d.kind == "answer"


def test_little_evidence_is_the_menu() -> None:
    d = decide(_scores(problems__update=0.36), TH)
    assert (d.kind, d.reason) == ("menu", "not_sure")


def test_the_vague_topic_opens_the_menu() -> None:
    d = decide({**_BACKGROUND, VAGUE: 0.7, "problems.update": 0.4}, TH)
    assert (d.kind, d.reason) == ("menu", "vague")


def test_a_refusal_topic_that_wins_is_answered_directly() -> None:
    d = decide(_scores(safety__reveal_secret=0.60, models__add_cloud_key=0.59), TH)
    assert (d.kind, d.topic) == ("answer", "safety.reveal_secret")


def test_no_scores_is_the_menu() -> None:
    assert decide({}, TH).kind == "menu"


def test_the_score_is_the_best_example_by_exact_cosine() -> None:
    scores = topic_scores([1.0, 0.0], {"a": [[0.0, 2.0], [3.0, 0.0]], "b": [[1.0, 1.0]], "c": [[1.0, 0.0, 0.0]]})
    assert scores["a"] == pytest.approx(1.0) and scores["b"] == pytest.approx(0.7071, abs=1e-4)
    assert "c" not in scores, "a vector of another size is never compared"


# ── the Guide re-review (2026-12-18): what is scored is what is shown ────


@pytest.mark.parametrize("model", list(THRESHOLDS))
def test_two_choices_that_are_one_topic_are_shown_as_a_choice(model, monkeypatch) -> None:
    """N2: problems.whats_wrong and the vague complaint as the two choices
    were shown as the whats_wrong answer, its checks run, while the bench
    scored an abstention. Failed at 82603adcf."""
    from unittest.mock import Mock

    from kazma_core import guide
    from kazma_core.guide.understanding import Understood

    decision = decide({"problems.whats_wrong": .92, VAGUE: .91, "models.costs": .01}, THRESHOLDS[model])
    assert decision.kind == "choose" and VAGUE in decision.choices, "control: the router offers both"
    scored = bench.outcome({"id": "synthetic", "style": "en", "topic": None}, decision)
    run = Mock(return_value=[])
    monkeypatch.setattr(guide, "run_checks", run)
    shown = guide._reply_for(Understood(decision), "en", admin=True)
    assert (scored["abstained"], shown.kind, run.call_count) == (True, "choose", 0), (shown.kind, run.call_count)
    assert [c["id"] for c in shown.choices] == ["problems.whats_wrong"]


def test_every_development_question_is_shown_as_it_is_scored(replay, questions) -> None:
    """N2's class gate, on both models' recorded vectors: the reply a
    question gets is of the kind the router decided (an answer, a choice,
    the menu), so the bench's right and abstained are what a reader sees;
    a choice offers the topics the bench counted. On the development set
    Standard showed 138 abstentions where 139 were scored, Light 137 of 138."""
    from kazma_core import guide
    from kazma_core.guide.answers import offered_choices
    from kazma_core.guide.understanding import Understood

    name, _embedder, scores = replay
    differ = []
    for q in questions:
        decision = decide(scores[q["id"]], THRESHOLDS[bench.MODELS[name]])
        if decision.kind == "answer":
            continue  # its checks would run: the kind is the decision's by construction
        scored = bench.outcome(q, decision)
        shown = guide._reply_for(Understood(decision), q["style"], admin=False)
        offered = tuple(c["id"] for c in shown.choices)
        if shown.kind != decision.kind or (decision.kind == "choose" and offered != offered_choices(decision.choices)):
            differ.append((q["id"], decision.kind, shown.kind))
        if not scored["in_scope"] and scored["abstained"] != (shown.kind != "answer"):
            differ.append((q["id"], "abstained", shown.kind))
    assert differ == [], (name, differ)
