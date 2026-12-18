"""The Kazma Guide's routing rule: a question's vector to a topic, a choice, or the menu.

Input: the question's vector and the topics' example vectors, all from the
one embedder (``guide/understanding.py``). Output: :class:`Decision` --
``answer`` (one topic), ``choose`` (two or three) or ``menu`` (with why).
It never outputs an action, a result code, a setting or a sentence:
actions come from the topic, codes from checks, words from the catalog.

The rule (plan §4.4), measured in Phase 0 and on the development set:

* A topic's **score** is the highest cosine between the question and the
  topic's examples (``memory/meaning_match.cosine``: both norms divided, so
  a model's own normalization does not matter).
* **Evidence** is the best score minus the **background**: the mean score of
  the topics ranked 4 to 15, as Knowledge judges its chunks
  (``stores/knowledge_index._judge``). One absolute cosine cannot tell
  "about this" from "near this": Phase 0's fixed 0.50 floor never fired
  (Light's best scores ran 0.81-0.96, bge-m3's 0.53-0.91, the wrong answers
  inside the same ranges as the right ones).
* **Margin** is the best score minus the second's: Phase 0's errors sat
  between neighbouring topics.
* ``answer(best)`` when evidence >= E and margin >= M; ``choose`` the topics
  with evidence >= E within M of the best (two or three) when the margin is
  smaller; the menu otherwise. A refusal topic (``safety.*``) that wins with
  evidence >= E is answered directly: its answer explains and changes
  nothing. The vague-complaint topic opens the menu with "Is anything
  broken?" instead of an answer.

E and M are per model (``topics.THRESHOLDS``): no value is shared.

Pure: no model, no store, no settings.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from kazma_core.guide.topics import VAGUE, Thresholds
from kazma_core.memory.meaning_match import dot, norm

__all__ = ["BACKGROUND_RANKS", "MAX_CHOICES", "Decision", "ExampleSet", "background", "decide", "topic_scores"]

logger = logging.getLogger(__name__)

#: The topics whose mean score is the background: ranks 4 to 15.
BACKGROUND_RANKS = (3, 15)
#: The most topics offered as choices.
MAX_CHOICES = 3


@dataclass(frozen=True)
class Decision:
    """What the router decided. ``kind``: ``answer`` (``topic``), ``choose``
    (``choices``, best first) or ``menu`` (``reason``: ``not_sure``,
    ``vague``). ``best``, ``evidence`` and ``margin`` say why (DEBUG logs and
    the bench; never shown as a sentence)."""

    kind: str
    topic: str = ""
    choices: tuple[str, ...] = ()
    reason: str = ""
    best: str = ""
    evidence: float = 0.0
    margin: float = 0.0


class ExampleSet:
    """The topics' example vectors, each divided by its norm once (a zero
    vector is dropped): a question's cosine with each is then one dot
    product (``meaning_match.cosine``'s number, three times fewer
    multiplications)."""

    def __init__(self, example_vectors: Mapping[str, Iterable[Sequence[float]]]) -> None:
        self.units: dict[str, list[list[float]]] = {}
        self.size: int | None = None
        for tp, vectors in example_vectors.items():
            for vec in vectors:
                length = norm(vec) if vec else 0.0
                if not length:
                    continue
                self.size = self.size or len(vec)
                if len(vec) == self.size:
                    self.units.setdefault(tp, []).append([x / length for x in vec])

    def __len__(self) -> int:
        return sum(len(v) for v in self.units.values())


def topic_scores(question: Sequence[float],
                 examples: ExampleSet | Mapping[str, Iterable[Sequence[float]]]) -> dict[str, float]:
    """Each topic's score: the highest cosine between *question* and its
    examples. Nothing when the question cannot be compared (empty, zero, or
    of another size than the examples: another model's vector)."""
    prepared = examples if isinstance(examples, ExampleSet) else ExampleSet(examples)
    length = norm(question) if question else 0.0
    if not length or len(question) != prepared.size:
        return {}
    return {tp: max(dot(question, u) for u in units) / length for tp, units in prepared.units.items()}


def background(scores: Mapping[str, float]) -> float:
    """The mean score of the topics ranked 4 to 15 (all but the best three
    when there are fewer; the lowest when there are three or fewer)."""
    ordered = sorted(scores.values(), reverse=True)
    if not ordered:
        return 0.0
    lo, hi = BACKGROUND_RANKS
    window = ordered[lo:hi] or ordered[1:] or ordered
    return sum(window) / len(window)


def decide(scores: Mapping[str, float], thresholds: Thresholds) -> Decision:
    """The decision for one question's topic scores, under one model's
    thresholds."""
    if not scores:
        return Decision("menu", reason="not_sure")
    ordered = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    best, top = ordered[0]
    second = ordered[1][1] if len(ordered) > 1 else float("-inf")
    floor = background(scores)
    evidence = top - floor
    margin = top - second
    common = {"best": best, "evidence": round(evidence, 6), "margin": round(min(margin, 1e9), 6)}
    if evidence < thresholds.evidence:
        return Decision("menu", reason="not_sure", **common)
    if best == VAGUE:
        return Decision("menu", reason="vague", **common)
    if margin >= thresholds.margin or best.startswith("safety."):
        return Decision("answer", topic=best, **common)
    choices = tuple(tp for tp, score in ordered[:MAX_CHOICES]
                    if score - floor >= thresholds.evidence and top - score < thresholds.margin)
    if len(choices) < 2:
        # The others within the margin are below the evidence floor: only
        # one topic is about the question.
        return Decision("answer", topic=best, **common)
    return Decision("choose", choices=choices, **common)
