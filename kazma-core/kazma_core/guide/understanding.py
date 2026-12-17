"""Whether the Kazma Guide may understand a typed question now, and what it understood.

The Guide's only learned part is Kazma's own memory model -- Light or
Standard, whichever the install runs -- used through the one embedder
memory uses (``memory/embedder.get_embedder``). There is no second loader
and no download: every condition below is answered by a function Kazma
already has, in this order, and the first that fails gives the menu with
its reason (plan §4.6):

======================  ==========================================  ===================
reason                  answered by                                 what turns it on
======================  ==========================================  ===================
``hosted``              ``get_embedding_config()["provider"]``      a local model
``unmeasured_model``    the running or saved model and revision     Light or Standard
``not_released``        ``guide.release.suggestions_on(model)``     a passing look
``memory_off``          ``memory.config.memory_enabled()``          memory on
``embedder_failing``    ``embedder_readiness()`` (breaker open)     it recovers
``not_downloaded``      ``local_model_downloaded(model)``           the model's part
``warming``             the example vectors are being encoded       a few seconds
``busy`` / ``slow``     two questions encoding / past the deadline  asking again
======================  ==========================================  ===================

A hosted embedder would send Help questions off the machine and is
unmeasured: never used. Only after every condition holds is
``get_embedder()`` asked for the embedder and its ``encode`` called.

The examples' vectors are encoded once per embedder instance
(``vector_store_global.embedder_identity``) and kept in memory (about 1 MB
for bge-m3), never stored. Until they are ready the menu answers; the
encoding runs in the background (``spawn_background``) and the Guide never
waits on it.

A Help question is not a memory: it is never stored, never sent to recall
and never logged. The log carries the topic id, the decision and the
evidence, at DEBUG. A token-shaped question (``token_shapes.has_token``) is
refused before anything sees it: it is not embedded, logged or echoed.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from kazma_core.guide.router import Decision, ExampleSet, decide, topic_scores
from kazma_core.guide.topics import THRESHOLDS, examples
from kazma_core.memory.meaning_match import bounded_question, embedder_problem

__all__ = [
    "DEADLINE_S",
    "QUESTION_MAX_CHARS",
    "Understood",
    "guard",
    "model_state",
    "understand",
    "understand_async",
]

logger = logging.getLogger(__name__)

#: The longest question the Guide reads (a longer one is refused).
QUESTION_MAX_CHARS = 1000
#: How long a question's encoding may take before the menu answers.
DEADLINE_S = 2.0
#: Questions encoded at once; past this the menu answers (``busy``).
_IN_FLIGHT = 2


@dataclass(frozen=True)
class Understood:
    """The router's decision for one question (``menu`` carries why), or a
    guard's refusal (``guard``: ``secret``, ``empty``, ``too_long``). The
    model whose vectors decided it, when one did."""

    decision: Decision
    guard: str = ""
    model: str = ""


def _menu(reason: str, model: str = "") -> Understood:
    return Understood(Decision("menu", reason=reason), model=model)


def guard(question: str) -> str:
    """Why *question* is refused before anything reads it, or "": a token
    shape (``secret``), nothing (``empty``), more than
    :data:`QUESTION_MAX_CHARS` (``too_long``)."""
    from kazma_core.security.token_shapes import has_token

    text = str(question or "")
    if has_token(text):
        return "secret"
    if not text.strip():
        return "empty"
    if len(text) > QUESTION_MAX_CHARS:
        return "too_long"
    return ""


def model_state() -> tuple[str, str]:
    """``(model, "")`` when the memory model may be used for Help now, else
    ``("", reason)``. Reads settings and, for a model not loaded yet, the
    model cache on disk; builds no embedder, encodes nothing and never
    downloads. Blocking."""
    from kazma_core.guide.release import suggestions_on
    from kazma_core.memory import embedder as emb
    from kazma_core.memory.config import memory_enabled

    config = emb.get_embedding_config()
    if str(config.get("provider") or "").strip().lower() not in ("local", ""):
        return "", "hosted"
    status = emb.get_embedder_status()
    running = str((status.get("active") or {}).get("model") or "")
    model = running or emb.get_embedding_model_name()
    pins = {emb.DEFAULT_MODEL: emb.DEFAULT_MODEL_REVISION, emb.LIGHT_MODEL: emb.LIGHT_MODEL_REVISION}
    revision = str(config.get("revision") or "").strip()
    if model not in pins or (not running and revision and revision != pins[model]):
        return "", "unmeasured_model"
    if not suggestions_on(model):
        return "", "not_released"
    if not memory_enabled():
        return "", "memory_off"
    readiness = emb.embedder_readiness()
    if readiness.get("state") in ("open", "unknown"):
        return "", "embedder_failing"
    if readiness.get("state") == "not_loaded" and not emb.local_model_downloaded(model):
        return "", "not_downloaded"
    return model, ""


# ── the examples' vectors, per embedder instance ──────────────────────────


class _ExampleVectors:
    """Each embedder instance's example vectors, by topic; built once, in
    the background, and kept in memory."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ready: dict[str, ExampleSet] = {}
        self._building: set[str] = set()

    def get(self, identity: str) -> ExampleSet | None:
        with self._lock:
            return self._ready.get(identity)

    def claim(self, identity: str) -> bool:
        """Whether this caller should build *identity*'s vectors (none is
        building them and they are not ready)."""
        with self._lock:
            if identity in self._ready or identity in self._building:
                return False
            self._building.add(identity)
            return True

    def finish(self, identity: str, vectors: ExampleSet | None) -> None:
        with self._lock:
            self._building.discard(identity)
            if vectors is not None:
                # One embedder at a time: a model switch's old vectors go.
                self._ready = {identity: vectors}

    def clear(self) -> None:
        with self._lock:
            self._ready.clear()
            self._building.clear()


_VECTORS = _ExampleVectors()
_in_flight = threading.BoundedSemaphore(_IN_FLIGHT)


def _encode_all(embedder: Any, texts: list[str]) -> list[list[float]]:
    batch = getattr(embedder, "encode_batch", None)
    if callable(batch):
        return [[float(x) for x in (v or [])] for v in batch(texts)]
    return [[float(x) for x in (embedder.encode(t) or [])] for t in texts]


def _warm_examples(embedder: Any, identity: str, rows: Iterable[Mapping[str, str]] | None = None) -> bool:
    """Encode every example with *embedder* and keep the vectors for
    *identity*. True when they are ready. Blocking (seconds on a CPU)."""
    rows = list(examples() if rows is None else rows)
    texts = [r["text"] for r in rows]
    try:
        vectors = _encode_all(embedder, texts)
    except (RuntimeError, ValueError, OSError, MemoryError) as exc:
        logger.warning("[guide] the examples could not be encoded (%s): the Help menu answers until they are",
                       type(exc).__name__)
        _VECTORS.finish(identity, None)
        return False
    if len(vectors) != len(texts) or any(not v for v in vectors):
        logger.warning("[guide] the examples could not be encoded (%s): the Help menu answers until they are",
                       embedder_problem(embedder))
        _VECTORS.finish(identity, None)
        return False
    by_topic: dict[str, list[list[float]]] = {}
    for row, vec in zip(rows, vectors):
        by_topic.setdefault(row["topic"], []).append(vec)
    _VECTORS.finish(identity, ExampleSet(by_topic))
    logger.info("[guide] %d examples encoded for typed Help questions", len(texts))
    return True


def understand(question: str, *, warm_inline: bool = False) -> tuple[Understood, Any]:
    """What *question* is about: ``(Understood, embedder_to_warm)``. The
    second is the embedder whose example vectors are not ready, for the
    caller to encode in the background (None: nothing to start); with
    *warm_inline* they are encoded here (the bench, a script). Blocking:
    settings, the model cache, and one encode."""
    refused = guard(question)
    if refused:
        return Understood(Decision("menu", reason="guard"), guard=refused), None
    model, why = model_state()
    if why:
        return _menu(why), None
    from kazma_core.memory.embedder import get_embedder
    from kazma_core.memory.vector_store_global import embedder_identity

    embedder = get_embedder()
    if embedder is None:
        return _menu("embedder_failing"), None
    identity = embedder_identity(embedder)
    vectors = _VECTORS.get(identity)
    if vectors is None:
        if not warm_inline:
            return _menu("warming", model), embedder
        if not (_VECTORS.claim(identity) and _warm_examples(embedder, identity)):
            return _menu("warming", model), None
        vectors = _VECTORS.get(identity) or ExampleSet({})
    if not _in_flight.acquire(blocking=False):
        return _menu("busy", model), None
    try:
        vec = [float(x) for x in (embedder.encode(bounded_question(question)) or [])]
    finally:
        _in_flight.release()
    if not vec:
        logger.warning("[guide] a Help question could not be encoded: %s", embedder_problem(embedder))
        return _menu("embedder_failing", model), None
    decision = decide(topic_scores(vec, vectors), THRESHOLDS[model])
    logger.debug("[guide] %s %s (evidence %.3f, margin %.3f)", decision.kind, decision.topic or decision.best,
                 decision.evidence, decision.margin)
    return Understood(decision, model=model), None


async def understand_async(question: str, *, deadline_s: float = DEADLINE_S) -> Understood:
    """:func:`understand` off the loop, within *deadline_s* (past it: the
    menu, ``slow``). Starts the examples' encoding in the background when
    they are not ready; never waits on it."""
    from kazma_core.background import spawn_background

    try:
        understood, to_warm = await asyncio.wait_for(asyncio.to_thread(understand, question), timeout=deadline_s)
    except TimeoutError:
        return _menu("slow")
    if to_warm is not None:
        from kazma_core.memory.vector_store_global import embedder_identity

        identity = embedder_identity(to_warm)
        if _VECTORS.claim(identity):
            spawn_background(asyncio.to_thread(_warm_examples, to_warm, identity), name="guide-examples")
    return understood
