"""Comparing texts by meaning with Kazma's embedder: the pieces every matcher shares.

Swarm routing (``swarm/semantic_router.py``) compares a task with worker
profiles; the Kazma Guide (``guide/router.py``) compares a Help question with
its topics' examples. Both embed with the one embedder memory uses
(:func:`kazma_core.memory.embedder.get_embedder`) and compare the vectors
here, so there is one copy of each piece (AGENTS §35):

* :func:`cosine` divides by both norms, so a rule built on it does not
  depend on whether a model normalizes its own vectors (bge-m3's local
  vectors are not normalized; Phase 0 of the Guide asked for normalized ones).
* :func:`bounded_question` is the text embedded for a long question: its
  start and its end (memory's rule for a long paste,
  ``recall._bounded_question``).
* :func:`embedder_problem` is what the embedder's own breaker says when it
  returned no vector (Memory audit M16), for the one line that says meaning
  matching stopped.

Pure: no model, no store, no settings.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from operator import mul
from typing import Any

__all__ = ["QUESTION_MAX_CHARS", "bounded_question", "cosine", "dot", "embedder_problem", "norm"]

logger = logging.getLogger(__name__)

#: The longest text embedded as it is; a longer one is cut to its start and end.
QUESTION_MAX_CHARS = 2000


def bounded_question(text: str, max_chars: int = QUESTION_MAX_CHARS) -> str:
    """*text* as it is embedded: at most *max_chars*, its first quarter and
    its end."""
    q = str(text or "")
    if len(q) <= max_chars:
        return q
    head = max_chars // 4
    return q[:head] + " " + q[-(max_chars - head):]


def dot(a: Sequence[float], b: Sequence[float]) -> float:
    """The dot product of two vectors of one size."""
    return sum(map(mul, a, b))


def norm(a: Sequence[float]) -> float:
    """A vector's length."""
    return math.sqrt(dot(a, a))


def cosine(a: Sequence[float], b: Sequence[float]) -> float | None:
    """The cosine of two vectors, exactly; None when either is empty, zero
    or of another size (a vector of another model). A matcher comparing one
    vector with many divides each by its norm once and takes :func:`dot`
    (``guide.router.ExampleSet``): the same number."""
    if not a or not b or len(a) != len(b):
        return None
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return None
    return dot(a, b) / (na * nb)


def embedder_problem(embedder: Any) -> str:
    """What the embedder's own breaker says (Memory audit M16), if anything."""
    breaker = getattr(embedder, "breaker", None)
    state = breaker.state() if breaker is not None and hasattr(breaker, "state") else {}
    return str(state.get("last_error") or "the embedder returned no vector")[:300]
