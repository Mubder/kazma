"""Whether the Kazma Guide may suggest topics for typed questions, per model.

Typed-question suggestions are on for a memory model only when a DECIDED
held-out look for that model, at Kazma's pinned revision, met every target
(:data:`TARGETS`, plan §4.9) and measured the routing Kazma ships now: its
routing digest (topic ids, examples, thresholds, router version) equals
:func:`routing_digest`. Otherwise the Guide shows the menu, which works
without any model. A model that misses a target ships with the menu;
another model's pass changes nothing for it.

The held-out ("sealed") questions are written by someone who has seen
neither the examples nor the development set, and are only ever scored by
``python scripts/guide_bench.py sealed --look "why"`` on a machine with the
real models; CI checks their shape (:func:`sealed_problems`) and never
scores them. A look is appended to ``looks.json`` beside this file; a
``--decided`` look spends the set: the next decision needs new questions.
Only that set is called held out -- the development set
(``tests/fixtures/guide/second_set.json``) tunes and judges thresholds and
is not.

Answer wording is outside the digest: rewording an answer needs no new look.

Pure but for reading ``looks.json`` (package data).
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from collections.abc import Iterable, Mapping
from functools import cache
from pathlib import Path
from typing import Any

from kazma_core.guide.topics import (
    ROUTER_VERSION,
    STYLES,
    THRESHOLDS,
    TOPICS,
    VAGUE,
    Thresholds,
    Topic,
    examples,
    normalized,
)

__all__ = [
    "LOOKS_PATH",
    "TARGETS",
    "look_problems",
    "look_shape_problems",
    "looks",
    "routing_digest",
    "sealed_problems",
    "suggestions_on",
    "wilson",
]

logger = logging.getLogger(__name__)

LOOKS_PATH = Path(__file__).with_name("looks.json")

#: Per style: the right topic (answered, or among the choices) at least
#: ``right``; a confidently wrong answer at most ``wrong``; a vague or
#: off-topic question left without a confident answer at least
#: ``abstain``. ``gap``: English minus this style's right rate, at most.
TARGETS: dict[str, dict[str, float]] = {
    "en": {"right": 0.95, "wrong": 0.03, "abstain": 0.90},
    "ar-msa": {"right": 0.95, "wrong": 0.03, "abstain": 0.90, "gap": 0.05},
    "ar-kw": {"right": 0.90, "wrong": 0.03, "abstain": 0.90, "gap": 0.05},
    "mixed": {"right": 0.90, "wrong": 0.03, "abstain": 0.90, "gap": 0.05},
}


def routing_digest(topics: Iterable[Topic] = TOPICS, rows: Iterable[Mapping[str, str]] | None = None,
                   thresholds: Mapping[str, Thresholds] | None = None, version: int = ROUTER_VERSION) -> str:
    """The digest of what routing depends on: topic ids, every example
    (topic, style, text), each model's thresholds and the router's version.
    Not the answers' words."""
    rows = examples() if rows is None else rows
    thresholds = THRESHOLDS if thresholds is None else thresholds
    material = {
        "version": version,
        "topics": sorted(t.id for t in topics),
        "examples": sorted([str(r["topic"]), str(r["style"]), str(r["text"])] for r in rows),
        "thresholds": {m: [round(th.evidence, 6), round(th.margin, 6)] for m, th in sorted(thresholds.items())},
    }
    return hashlib.sha256(json.dumps(material, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


@cache
def _read_looks(path: str) -> tuple[dict[str, Any], ...]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("[guide] the held-out looks could not be read (%s): suggestions stay off", type(exc).__name__)
        return ()
    rows = data.get("looks") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        # A JSON array, or no list of looks: not the file's shape (the
        # Guide review, M4). Suggestions stay off; nothing raises.
        logger.warning("[guide] the held-out looks file is not {\"looks\": [...]}: suggestions stay off")
        return ()
    return tuple(row for row in rows if isinstance(row, dict))


def looks(path: Path | None = None) -> tuple[dict[str, Any], ...]:
    """Every recorded look, oldest first."""
    return _read_looks(str(path or LOOKS_PATH))


def wilson(hits: int, total: int, z: float = 1.959964) -> tuple[float, float]:
    """The Wilson 95% interval of hits/total ((0, 0) for no total)."""
    if total <= 0:
        return 0.0, 0.0
    p = hits / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def _rate(hits: Any, total: Any) -> float | None:
    try:
        hits, total = int(hits), int(total)
    except (TypeError, ValueError):
        return None
    return hits / total if total > 0 else None


def look_problems(look: Mapping[str, Any]) -> list[str]:
    """The targets *look* missed, by its counts (empty: it passed). Each
    style holds ``in_scope``, ``right``, ``wrong``, ``off`` and
    ``abstained``; a style missing, or with no questions, misses."""
    out = []
    styles = look.get("styles") or {}
    english = _rate((styles.get("en") or {}).get("right"), (styles.get("en") or {}).get("in_scope"))
    for style in STYLES:
        row = styles.get(style) or {}
        target = TARGETS[style]
        right = _rate(row.get("right"), row.get("in_scope"))
        wrong = _rate(row.get("wrong"), row.get("in_scope"))
        abstained = _rate(row.get("abstained"), row.get("off"))
        if right is None or wrong is None or abstained is None:
            out.append(f"{style}: no questions scored")
            continue
        if right < target["right"]:
            out.append(f"{style}: right topic {right:.1%} < {target['right']:.0%}")
        if wrong > target["wrong"]:
            out.append(f"{style}: confidently wrong {wrong:.1%} > {target['wrong']:.0%}")
        if abstained < target["abstain"]:
            out.append(f"{style}: vague or off-topic left unanswered {abstained:.1%} < {target['abstain']:.0%}")
        if "gap" in target and english is not None and english - right > target["gap"] + 1e-9:
            out.append(f"{style}: {english - right:.1%} below English (at most {target['gap']:.0%})")
    return out


def _whole_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def look_shape_problems(look: Mapping[str, Any]) -> list[str]:
    """What is wrong with *look*'s shape, before any of its numbers is
    read: ``decided`` a JSON boolean, ``model``, ``revision`` and
    ``routing_digest`` strings, and each style's counts whole numbers that
    can be -- ``right`` and ``wrong`` each a question in scope at most, and
    together too (one question, one outcome), ``abstained`` at most the
    questions off topic -- and each style at least the questions a written
    sealed set holds (:func:`_sealed_minimums`). A string "false" read as
    decided and released suggestions (the Guide review, M5), and so did
    "right": 100000 of 78 (the re-review, R7) and one off-topic question
    answered as a measured 100% (re-review 2, R7). Pure."""
    out = []
    if not isinstance(look.get("decided"), bool):
        out.append("decided is not a JSON boolean")
    for key in ("model", "revision", "routing_digest"):
        if not isinstance(look.get(key), str) or not look.get(key):
            out.append(f"{key} is not a string")
    styles = look.get("styles")
    if not isinstance(styles, Mapping):
        return [*out, "styles is not an object"]
    for style in STYLES:
        row = styles.get(style)
        if not isinstance(row, Mapping):
            out.append(f"{style}: not an object")
            continue
        counts = ("in_scope", "right", "wrong", "off", "abstained")
        wrong_type = [f"{style}: {key} is not a whole number" for key in counts if not _whole_count(row.get(key))]
        if wrong_type:
            out += wrong_type
            continue
        if row["right"] + row["wrong"] > row["in_scope"]:
            out.append(f"{style}: {row['right']} right and {row['wrong']} wrong of {row['in_scope']} in scope")
        if row["abstained"] > row["off"]:
            out.append(f"{style}: {row['abstained']} abstained of {row['off']} off topic")
        least_in_scope, least_off = _sealed_minimums()
        if row["in_scope"] < least_in_scope:
            out.append(f"{style}: {row['in_scope']} in scope, fewer than a sealed set's {least_in_scope}")
        if row["off"] < least_off:
            out.append(f"{style}: {row['off']} off topic, fewer than a sealed set's {least_off}")
    return out


def _sealed_minimums() -> tuple[int, int]:
    """``(in scope, off topic)``: the fewest questions of each kind one
    style of a written sealed set holds (:func:`sealed_problems`), so the
    fewest a look's style can count. Pure."""
    topics = sum(1 for t in TOPICS if t.id != VAGUE)
    return SEALED_PER_TOPIC_STYLE * topics, SEALED_OFF_PER_STYLE


def suggestions_on(model: str, revision: str = "", *, recorded: Iterable[Mapping[str, Any]] | None = None,
                   digest: str | None = None) -> bool:
    """Whether typed-question suggestions are released for *model* at
    *revision* (empty: Kazma's pin): the newest decided look for them is
    whole (:func:`look_shape_problems`), passed every target and measured
    :func:`routing_digest`. A look for them of any other shape keeps
    suggestions off. The only switch for suggestions
    (``tests/test_guide_release_gate.py``)."""
    from kazma_core.memory.embedder import DEFAULT_MODEL, DEFAULT_MODEL_REVISION, LIGHT_MODEL, LIGHT_MODEL_REVISION

    pins = {DEFAULT_MODEL: DEFAULT_MODEL_REVISION, LIGHT_MODEL: LIGHT_MODEL_REVISION}
    if model not in pins or model not in THRESHOLDS:
        return False
    revision = revision or pins[model]
    if revision != pins[model]:
        return False
    theirs = [row for row in (looks() if recorded is None else recorded)
              if isinstance(row, Mapping) and row.get("model") == model]
    if any(look_shape_problems(row) for row in theirs):
        return False
    decided = [row for row in theirs if row["decided"] is True and row["revision"] == revision]
    if not decided:
        return False
    latest = decided[-1]
    if latest["routing_digest"] != (digest or routing_digest()):
        return False
    return not look_problems(latest)


# ── the sealed questions' shape (CI checks it; it never scores them) ──────

#: At least this many questions per topic in each style, and vague or
#: off-topic ones per style.
SEALED_PER_TOPIC_STYLE = 3
SEALED_OFF_PER_STYLE = 20


def sealed_problems(data: Mapping[str, Any], example_rows: Iterable[Mapping[str, str]],
                    second_set: Iterable[Mapping[str, Any]], topic_ids: Iterable[str]) -> list[str]:
    """What is wrong with a sealed set's shape: its header (version, author,
    date), unique ``hNNN`` ids, known topics (or none: vague or not a
    topic) and styles, non-empty questions, none equal after normalization
    to another, an example or a development question. An empty set (none
    written yet) has no shape problem; a written one must also reach the
    counts per topic and style (:data:`SEALED_PER_TOPIC_STYLE`) and of vague
    or off-topic questions (``topic`` None or the vague topic,
    :data:`SEALED_OFF_PER_STYLE`)."""
    out = []
    if data.get("version") != 1:
        out.append("version must be 1")
    questions = list(data.get("questions") or [])
    if not questions:
        return out
    for field in ("author", "created", "brief"):
        if not str(data.get(field) or "").strip():
            out.append(f"the set names no {field}")
    ids = set(topic_ids)
    banned = {normalized(r["text"]): "an example" for r in example_rows}
    banned.update({normalized(q["text"]): "a development question" for q in second_set})
    seen_ids: set[str] = set()
    seen_texts: set[str] = set()
    count: dict[tuple[str, str], int] = {}
    for q in questions:
        qid, text, style, tp = str(q.get("id") or ""), str(q.get("text") or ""), q.get("style"), q.get("topic")
        if not (qid.startswith("h") and qid[1:].isdigit() and len(qid) == 4):
            out.append(f"{qid!r}: an id is h and three digits")
        if qid in seen_ids:
            out.append(f"{qid}: the id is used twice")
        seen_ids.add(qid)
        if style not in STYLES:
            out.append(f"{qid}: style {style!r} is not one of {STYLES}")
        if tp is not None and tp not in ids:
            out.append(f"{qid}: topic {tp!r} is not in the catalog")
        if not text.strip():
            out.append(f"{qid}: no question")
            continue
        key = normalized(text)
        if key in banned:
            out.append(f"{qid}: equals {banned[key]} after normalization")
        if key in seen_texts:
            out.append(f"{qid}: the same question twice")
        seen_texts.add(key)
        count[(tp or "", str(style))] = count.get((tp or "", str(style)), 0) + 1
    for style in STYLES:
        for tp in sorted(ids - {VAGUE}):
            if count.get((tp, style), 0) < SEALED_PER_TOPIC_STYLE:
                out.append(f"{tp} in {style}: fewer than {SEALED_PER_TOPIC_STYLE} questions")
        if count.get(("", style), 0) + count.get((VAGUE, style), 0) < SEALED_OFF_PER_STYLE:
            out.append(f"{style}: fewer than {SEALED_OFF_PER_STYLE} vague or off-topic questions")
    return out
