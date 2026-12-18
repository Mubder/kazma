"""Typed-question suggestions are on only through a passing decided held-out look.

``guide.release.suggestions_on(model)`` is the one switch: true only when the
newest decided look for that model, at Kazma's pinned revision, met every
target (plan §4.9) and measured the routing Kazma ships -- its routing
digest (topic ids, examples, thresholds, router version) equal to now. The
shipped ``looks.json`` holds no decided look, so every model shows the
menu. Negative controls: changing one example (a copy), a look that misses
one style's target, an undecided look, another revision and a model with no
thresholds each keep suggestions off. A gate over the source: product code
that routes a question asks the release gate first.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from kazma_core.guide import release
from kazma_core.guide.topics import THRESHOLDS, examples
from kazma_core.memory.embedder import DEFAULT_MODEL, DEFAULT_MODEL_REVISION, LIGHT_MODEL, LIGHT_MODEL_REVISION

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "kazma-core" / "kazma_core" / "guide"


def _passing_style(in_scope: int = 78, off: int = 20) -> dict:
    return {"in_scope": in_scope, "right": in_scope - 1, "wrong": 1, "off": off, "abstained": off}


def _look(model: str = DEFAULT_MODEL, revision: str = DEFAULT_MODEL_REVISION, **over) -> dict:
    look = {"decided": True, "model": model, "revision": revision, "routing_digest": release.routing_digest(),
            "sealed_sha256": "0" * 64, "styles": {s: _passing_style() for s in ("en", "ar-msa", "ar-kw", "mixed")}}
    look.update(over)
    return look


def test_the_shipped_looks_release_nothing() -> None:
    data = json.loads(release.LOOKS_PATH.read_text(encoding="utf-8"))
    assert data["version"] == 1 and isinstance(data["looks"], list)
    assert not release.suggestions_on(DEFAULT_MODEL) and not release.suggestions_on(LIGHT_MODEL)


@pytest.mark.parametrize("model, revision", [(DEFAULT_MODEL, DEFAULT_MODEL_REVISION),
                                             (LIGHT_MODEL, LIGHT_MODEL_REVISION)])
def test_a_passing_decided_look_for_the_shipped_routing_turns_them_on(model, revision) -> None:
    assert release.suggestions_on(model, recorded=[_look(model, revision)])
    assert release.suggestions_on(model, revision, recorded=[_look(model, revision)])


def test_control_one_changed_example_keeps_them_off() -> None:
    rows = [dict(r) for r in examples()]
    rows[0]["text"] += " please"
    changed = release.routing_digest(rows=rows)
    assert changed != release.routing_digest()
    assert not release.suggestions_on(DEFAULT_MODEL, recorded=[_look()], digest=changed)


def test_control_changed_thresholds_keep_them_off() -> None:
    from kazma_core.guide.topics import Thresholds

    moved = {**THRESHOLDS, DEFAULT_MODEL: Thresholds(THRESHOLDS[DEFAULT_MODEL].evidence + 0.01,
                                                     THRESHOLDS[DEFAULT_MODEL].margin)}
    assert not release.suggestions_on(DEFAULT_MODEL, recorded=[_look()], digest=release.routing_digest(thresholds=moved))


@pytest.mark.parametrize("style, field, value", [
    ("ar-kw", "right", 60),       # 60/78 right: below 90%
    ("mixed", "wrong", 5),        # 5/78 confidently wrong: above 3%
    ("ar-msa", "abstained", 15),  # 15/20 off-topic left unanswered: below 90%
    ("ar-msa", "right", 72),      # 92%: below 95%, and more than 5 points below English
])
def test_control_a_look_missing_one_styles_target_keeps_them_off(style, field, value) -> None:
    look = _look()
    row = look["styles"][style]
    row[field] = value
    row["right"] = min(row["right"], row["in_scope"] - row["wrong"])  # one outcome a question
    assert not release.look_shape_problems(look), "a possible look: refused for its target alone"
    assert release.look_problems(look), look["styles"][style]
    assert not release.suggestions_on(DEFAULT_MODEL, recorded=[look])


def test_control_a_missing_style_keeps_them_off() -> None:
    look = _look()
    del look["styles"]["mixed"]
    assert not release.suggestions_on(DEFAULT_MODEL, recorded=[look])


def test_control_undecided_other_revision_or_other_model_keep_them_off() -> None:
    assert not release.suggestions_on(DEFAULT_MODEL, recorded=[_look(decided=False)])
    assert not release.suggestions_on(DEFAULT_MODEL, "0123abcd", recorded=[_look(revision="0123abcd")])
    assert not release.suggestions_on(DEFAULT_MODEL, recorded=[_look(model=LIGHT_MODEL)])
    assert not release.suggestions_on("intfloat/multilingual-e5-large",
                                      recorded=[_look(model="intfloat/multilingual-e5-large")])


def test_the_newest_decided_look_decides() -> None:
    failing = _look()
    failing["styles"]["en"].update(right=68, wrong=10)
    assert not release.look_shape_problems(failing)
    assert not release.suggestions_on(DEFAULT_MODEL, recorded=[_look(), failing])
    assert release.suggestions_on(DEFAULT_MODEL, recorded=[failing, _look()])


def test_the_wilson_interval() -> None:
    lo, hi = release.wilson(74, 78)
    assert 0.87 < lo < 0.89 and 0.97 < hi < 0.99
    assert release.wilson(0, 0) == (0.0, 0.0)


# ── nothing routes around the gate ───────────────────────────────────────


def routes_without_the_gate(source: str) -> bool:
    """Whether *source* routes a question (calls ``decide``) without asking
    ``suggestions_on`` anywhere in the module."""
    tree = ast.parse(source)
    names = {getattr(n.func, "id", getattr(n.func, "attr", "")) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    return "decide" in names and "suggestions_on" not in names


def test_product_code_that_routes_asks_the_release_gate() -> None:
    offenders = []
    for path in [*(ROOT / "kazma-core").rglob("*.py"), *(ROOT / "kazma-ui").rglob("*.py"),
                 *(ROOT / "kazma-gateway").rglob("*.py")]:
        if path.parent == GUIDE and path.name == "router.py" or "tests" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        reaches_the_router = path.parent == GUIDE or "guide.router" in text or "guide import router" in text
        if reaches_the_router and routes_without_the_gate(text):
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == [], f"routes a Help question without guide.release.suggestions_on: {offenders}"
    assert not routes_without_the_gate((GUIDE / "understanding.py").read_text(encoding="utf-8"))
    assert "decide" in (GUIDE / "understanding.py").read_text(encoding="utf-8"), "the gate reads the router's caller"


def test_control_the_gate_sees_a_route_around_it() -> None:
    assert routes_without_the_gate("from kazma_core.guide.router import decide\ndef go(s, t):\n    return decide(s, t)\n")
    assert not routes_without_the_gate("def go(s, t, m):\n    if suggestions_on(m):\n        return decide(s, t)\n")


def test_understanding_asks_the_gate_with_the_running_model(monkeypatch) -> None:
    from kazma_core.guide import understanding
    from kazma_core.memory import embedder as emb

    asked = []
    monkeypatch.setattr(emb, "get_embedding_config", lambda: {"provider": "local", "model": LIGHT_MODEL})
    monkeypatch.setattr(emb, "held_embedder", lambda: None)  # no embedder built yet
    monkeypatch.setattr(emb, "get_embedding_model_name", lambda: LIGHT_MODEL)
    monkeypatch.setattr(release, "suggestions_on", lambda model, revision="": asked.append(model) or False)
    assert understanding.model_state() == ("", "not_released")
    assert asked == [LIGHT_MODEL]


# ── the Guide review (2026-12-18): a malformed record releases nothing ───


@pytest.mark.parametrize("over", [
    {"decided": "false"}, {"decided": "true"}, {"decided": 1}, {"routing_digest": None}, {"revision": 7},
])
def test_a_look_of_another_shape_keeps_them_off(over) -> None:
    """M5: a string "false" read as decided and released suggestions."""
    assert release.look_shape_problems(_look(**over))
    assert not release.suggestions_on(DEFAULT_MODEL, recorded=[_look(**over)])
    assert not release.suggestions_on(DEFAULT_MODEL, recorded=[_look(), _look(**over)]), "any malformed look"
    assert release.suggestions_on(DEFAULT_MODEL, recorded=[_look()]), "control: the same look, whole"


def test_counts_that_are_not_whole_numbers_keep_them_off() -> None:
    look = _look()
    look["styles"]["en"]["right"] = "77"
    assert release.look_shape_problems(look) and not release.suggestions_on(DEFAULT_MODEL, recorded=[look])


@pytest.mark.parametrize("text", ["[]", '{"looks": {}}', '"looks"', "{"])
def test_a_looks_file_of_another_shape_keeps_them_off(tmp_path, monkeypatch, text) -> None:
    """M4: a JSON array raised AttributeError instead of keeping them off."""
    path = tmp_path / "looks.json"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(release, "LOOKS_PATH", path)
    assert release.looks() == ()
    assert not release.suggestions_on(DEFAULT_MODEL)


# ── the Guide re-review (2026-12-18): counts that cannot be ──────────────


@pytest.mark.parametrize("field, value", [
    ("right", 100_000), ("abstained", 100_000), ("wrong", 79), ("right", 78),
])
def test_impossible_counts_keep_them_off(field, value) -> None:
    """R7: "right" or "abstained" set to 100,000 beside 78 in scope and 20
    off released Standard: a count above its total, or right and wrong
    together above the questions in scope (one question is one outcome).
    Failed at 82603adcf."""
    look = _look()
    look["styles"]["mixed"][field] = value
    assert release.look_shape_problems(look), look["styles"]["mixed"]
    assert not release.suggestions_on(DEFAULT_MODEL, recorded=[look])
    assert release.suggestions_on(DEFAULT_MODEL, recorded=[_look()]), "control: the same look, possible"


# ── the Guide re-review 2 (2026-12-18, G:/KazmaAudit/guide-rereview2-astra) ──


@pytest.mark.parametrize("field, value", [("off", 1), ("off", 19), ("in_scope", 1), ("in_scope", 74)])
def test_a_look_with_fewer_questions_than_a_sealed_set_keeps_them_off(field, value) -> None:
    """R7: a mixed style with one off-topic question, abstained, released
    Standard as a measured 100% -- a look no conforming sealed set can give
    (at least 20 vague or off-topic and three per topic, per style). Failed
    at a9db56ac4."""
    look = _look()
    row = look["styles"]["mixed"]
    row[field] = value
    row["abstained"] = min(row["abstained"], row["off"])
    row["right"], row["wrong"] = row["in_scope"], 0
    assert release.look_shape_problems(look), row
    assert not release.suggestions_on(DEFAULT_MODEL, recorded=[look])
    assert release.suggestions_on(DEFAULT_MODEL, recorded=[_look()]), "control: the same look, whole"


def test_the_look_minimums_are_the_sealed_sets() -> None:
    from kazma_core.guide.topics import TOPICS, VAGUE

    in_scope, off = release._sealed_minimums()
    assert off == release.SEALED_OFF_PER_STYLE == 20
    assert in_scope == release.SEALED_PER_TOPIC_STYLE * len([t for t in TOPICS if t.id != VAGUE])
    # Control: the smallest look a conforming set gives is whole.
    look = _look()
    look["styles"]["en"].update(in_scope=in_scope, right=in_scope, wrong=0, off=off, abstained=off)
    assert not release.look_shape_problems(look)
