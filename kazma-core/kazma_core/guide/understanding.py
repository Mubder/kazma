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
``unavailable``         any of these could not be read in time      asking again
``warming``             the example vectors are being encoded       a few seconds
``busy`` / ``slow``     two questions encoding / past the deadline  asking again
======================  ==========================================  ===================

A hosted embedder would send Help questions off the machine and is
unmeasured: never used. The settings do not decide it alone: the INSTANCE
a question would be encoded with must be Kazma's own local one, at Light's
or Standard's pin, loaded or on disk (:func:`_instance_problem`) -- asked of
the instance this process already holds, and again of the one
``get_embedder()`` gives, before its ``encode`` is called (a hosted
embedder kept running after the settings changed, the Guide review, H3).

The examples' vectors are encoded once per embedder instance
(``vector_store_global.embedder_identity``) and kept in memory (about 1 MB
for bge-m3), never stored. Until they are ready the menu answers; the
encoding runs in the background (``spawn_background``) and the Guide never
waits on it.

The model is loaded from this computer only (``load_from_disk``: the
library told never to fetch, under the model lock), and only through
:func:`_admitted`, the one admitted loader: a slot of the two first, then
the instance asked again, the load and the encode, the slot given back on
every return. A first load, a reload after the embedder was built again
and the examples' warm-up all take it: a load before the slot let a third
question wait on the model lock past the limit of two (the Guide re-review
2, D1). A cache that went away after the question was read is a refusal,
never a download (the Guide re-review, R2). Memory's own loads are
unchanged.

A Help question is not a memory: it is never stored, never sent to recall
and never logged. The log carries the topic id, the decision and the
evidence, at DEBUG. A token-shaped question (``token_shapes.has_token``) is
refused before anything sees it: it is not embedded, logged or echoed. A
failure of the model or of reading Kazma's state -- any ordinary exception,
a library's own class included -- is caught where the Guide asks and named
by its type only (a library's message may quote what it was given), and the
menu answers; a cancel, an interrupt or an exit goes on (the Guide review,
H4; re-review, R3).
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar

from kazma_core.guide.boundary import contained
from kazma_core.guide.router import Decision, ExampleSet, decide, topic_scores
from kazma_core.guide.topics import THRESHOLDS, examples
from kazma_core.memory.meaning_match import bounded_question

__all__ = [
    "DEADLINE_S",
    "QUESTION_MAX_CHARS",
    "READINESS_DEADLINE_S",
    "Understood",
    "guard",
    "model_state",
    "understand",
    "understand_async",
]

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

#: The longest question the Guide reads (a longer one is refused).
QUESTION_MAX_CHARS = 1000
#: How long a question's encoding may take before the menu answers.
DEADLINE_S = 2.0
#: Questions encoded at once; past this the menu answers (``busy``).
_IN_FLIGHT = 2
#: How long the menu waits to learn whether typed questions are understood
#: (``guide.menu_reason``); past it the menu opens, saying it could not tell.
READINESS_DEADLINE_S = 1.0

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


def _pins() -> dict[str, str]:
    """Kazma's pinned revision of each memory model it ships."""
    from kazma_core.memory import embedder as emb

    return {emb.DEFAULT_MODEL: emb.DEFAULT_MODEL_REVISION, emb.LIGHT_MODEL: emb.LIGHT_MODEL_REVISION}


def _instance_problem(embedder: Any, model: str = "") -> str:
    """Why *embedder* -- the instance a Help question would be encoded with
    -- may not be used for it, or "". A hosted one (``hosted``) or any kind
    but Kazma's own local one, a model or revision other than Light's or
    Standard's pin, or another model than *model* the check before it chose
    (``unmeasured_model``), a model neither loaded nor on disk, so its first
    encode would download it (``not_downloaded``). The one decision, asked
    before the examples are encoded and before a question is. Reads the
    model cache on disk; loads nothing."""
    from kazma_core.memory import embedder as emb

    if isinstance(embedder, emb.OpenAICompatibleEmbedder):
        return "hosted"
    if not isinstance(embedder, emb.LocalSentenceTransformerEmbedder):
        return "unmeasured_model"
    pins = _pins()
    name = embedder.model_name
    if name not in pins or embedder.revision != pins[name] or (model and name != model):
        return "unmeasured_model"
    if not embedder.loaded and not emb.local_model_downloaded(name):
        return "not_downloaded"
    return ""


def model_state() -> tuple[str, str]:
    """``(model, "")`` when the memory model may be used for Help now, else
    ``("", reason)``. Reads settings, the instance this process holds and,
    for a model not loaded yet, the model cache on disk; builds no
    embedder, encodes nothing and never downloads. A state that cannot be
    read is ``unavailable``: the menu answers (``boundary.contained``: any
    ordinary exception, said by type). Blocking."""
    return contained("reading whether typed Help questions can be understood", ("", "unavailable"), _model_state)


def _model_state() -> tuple[str, str]:
    from kazma_core.guide.release import suggestions_on
    from kazma_core.memory import embedder as emb
    from kazma_core.memory.config import memory_enabled

    config = emb.get_embedding_config()
    if str(config.get("provider") or "").strip().lower() not in ("local", ""):
        return "", "hosted"
    pins = _pins()
    held = emb.held_embedder()
    if held is not None:
        # The instance a question would be encoded with decides, not the
        # saved settings: a switch waits for a restart, and a hosted
        # embedder keeps running after a save (the Guide review, H3).
        why = _instance_problem(held)
        if why and why != "not_downloaded":
            return "", why
        model, revision = held.model_name, str(held.revision or "")
    else:
        model = emb.get_embedding_model_name()
        revision = str(config.get("revision") or "").strip() or pins.get(model, "")
        if model not in pins or revision != pins[model]:
            return "", "unmeasured_model"
    if not suggestions_on(model, revision):
        return "", "not_released"
    if not memory_enabled():
        return "", "memory_off"
    if emb.embedder_readiness().get("state") not in ("loaded", "not_loaded"):
        return "", "embedder_failing"  # its breaker is open, or cannot say
    if not (held is not None and held.loaded) and not emb.local_model_downloaded(model):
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


def _admitted(embedder: Any, encode: Callable[[Any], _T]) -> tuple[str, _T | None]:
    """``("", encode(embedder))`` with *embedder*'s model in memory, or
    ``(reason, None)``: the one admitted loader. Every load the Guide makes
    -- the first, a reload after the embedder was built again, the
    examples' warm-up -- and every encode take a slot of
    :data:`_IN_FLIGHT` first, without waiting (``busy`` when none is free:
    nothing waits on the model lock past the limit, the Guide re-review 2,
    D1). Then the instance is asked again (the cache may have gone since
    the question was read, R2) and the model is loaded from this computer
    only; the slot goes back on every return, an exception's included.
    ``tests/test_guide_understanding.py`` holds every load and encode of
    this module to it. Blocking."""
    if not _in_flight.acquire(blocking=False):
        return "busy", None
    try:
        why = _instance_problem(embedder)
        if why or not embedder.load_from_disk():
            return why or "not_downloaded", None
        return "", encode(embedder)
    finally:
        _in_flight.release()


def _encode_all(embedder: Any, texts: list[str]) -> list[list[float]]:
    batch = getattr(embedder, "encode_batch", None)
    if callable(batch):
        return [[float(x) for x in (v or [])] for v in batch(texts)]
    return [[float(x) for x in (embedder.encode(t) or [])] for t in texts]


def _load_and_encode(embedder: Any, texts: list[str]) -> list[list[float]] | None:
    """*texts* encoded with *embedder* through :func:`_admitted`, or None
    when it may not be used now: two questions hold the slots (the next
    question starts the warm-up again), or the model is not usable.
    Blocking."""
    why, encoded = _admitted(embedder, lambda loaded: _encode_all(loaded, texts))
    if why == "busy":
        logger.info("[guide] the examples wait: two Help questions are being encoded")
        return None
    if why:
        logger.warning("[guide] the memory model is not usable for Help now (%s): the menu answers", why)
        return None
    return encoded


def _warm_examples(embedder: Any, identity: str, rows: Iterable[Mapping[str, str]] | None = None) -> bool:
    """Encode every example with *embedder* and keep the vectors for
    *identity*. True when they are ready. The claim on *identity* is
    released whatever happens, so the next question may try again.
    Blocking (seconds on a CPU)."""
    vectors: ExampleSet | None = None
    try:
        rows = list(examples() if rows is None else rows)
        texts = [r["text"] for r in rows]
        encoded = contained("encoding the Help examples", None, _load_and_encode, embedder, texts)
        if encoded is None:
            return False
        if len(encoded) != len(texts) or any(not v for v in encoded):
            logger.warning("[guide] the examples could not be encoded (the memory model gave no vector): the Help "
                           "menu answers until they are")
            return False
        by_topic: dict[str, list[list[float]]] = {}
        for row, vec in zip(rows, encoded):
            by_topic.setdefault(row["topic"], []).append(vec)
        vectors = ExampleSet(by_topic)
    finally:
        # A failure, an unexpected error or a cancel left the claim held,
        # and no question could start the encoding again (the Guide review, M4).
        _VECTORS.finish(identity, vectors)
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
    # Never the exception's words: a model library's message may quote the
    # question, and an error escaping here reached the server's error log
    # whole (the Guide review, H4; re-review, R3).
    return contained("the memory model on a Help question", (_menu("embedder_failing", model), None),
                     _understood, question, model, warm_inline=warm_inline)


def _understood(question: str, model: str, *, warm_inline: bool) -> tuple[Understood, Any]:
    from kazma_core.memory.embedder import get_embedder
    from kazma_core.memory.vector_store_global import embedder_identity

    embedder = get_embedder()
    if embedder is None:
        return _menu("embedder_failing"), None
    why = _instance_problem(embedder, model)
    if why:
        return _menu(why), None
    identity = embedder_identity(embedder)
    vectors = _VECTORS.get(identity)
    if vectors is None:
        if not warm_inline:
            return _menu("warming", model), embedder
        if not (_VECTORS.claim(identity) and _warm_examples(embedder, identity)):
            return _menu("warming", model), None
        vectors = _VECTORS.get(identity) or ExampleSet({})
    why, vec = _admitted(embedder, lambda loaded: [float(x) for x in (loaded.encode(bounded_question(question))
                                                                       or [])])
    if why:
        return _menu(why, model), None
    if not vec:
        logger.warning("[guide] a Help question could not be encoded: the memory model gave no vector")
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
