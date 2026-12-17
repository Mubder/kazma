"""When the Kazma Guide may use the memory model, and when the menu answers instead.

Each condition of plan §4.6 gives the menu with its own reason, and when
one fails nothing past it runs: no ``get_embedder``, no ``encode``, and
never ``download_local_model`` -- every input is a function Kazma already
has, stubbed here (testing-1: no real embedder, no model cache). With every
condition met, a question is encoded once with the one embedder and routed
by the product's rule. The examples' vectors are encoded once per embedder
instance, in the background: the menu answers meanwhile, and the Guide never
waits. Two questions at once is the most; past the deadline the menu
answers. The question is never logged.

Negative controls: an embedder that would download, and a hosted
configuration, fail the test if they are reached.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time

import pytest

from kazma_core.guide import understanding as und
from kazma_core.guide.topics import THRESHOLDS
from kazma_core.memory import config as memory_config
from kazma_core.memory import embedder as emb

STANDARD, LIGHT = emb.DEFAULT_MODEL, emb.LIGHT_MODEL


class _Embedder:
    """A model where each topic's examples point along one axis; a question
    naming a topic's word points along it too. Counts its calls."""

    def __init__(self, model: str = STANDARD, *, slow_s: float = 0.0) -> None:
        self.model_name = model
        self.dim = 8
        self.calls = 0
        self.batches = 0
        self.slow_s = slow_s
        self.breaker = None

    def _vec(self, text: str) -> list[float]:
        lowered = text.lower()
        for axis, word in enumerate(("port", "token", "ocr", "database", "update", "forget")):
            if word in lowered:
                return [1.0 if i == axis else 0.05 for i in range(self.dim)]
        return [0.3] * self.dim

    def encode(self, text: str) -> list[float]:
        self.calls += 1
        if self.slow_s:
            time.sleep(self.slow_s)
        return self._vec(text)

    def encode_batch(self, texts: list[str]) -> list[list[float]]:
        self.batches += 1
        return [self._vec(t) for t in texts]


_EXAMPLES = [
    {"topic": "problems.change_port", "style": "en", "text": "change the port"},
    {"topic": "chat_apps.not_replying", "style": "en", "text": "the token was refused"},
    {"topic": "documents.scans_unreadable", "style": "en", "text": "ocr reads nothing"},
    {"topic": "problems.database", "style": "en", "text": "the database is away"},
    {"topic": "problems.update", "style": "en", "text": "update kazma"},
    {"topic": "memory.forget", "style": "en", "text": "forget this"},
]


class _World:
    """Kazma's answers to every §4.6 question, all "yes" until a test says no."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, embedder: _Embedder | None = None) -> None:
        self.embedder = embedder or _Embedder()
        self.provider, self.model, self.revision = "local", STANDARD, ""
        self.running: str | None = None
        self.memory_on, self.released, self.on_disk = True, True, True
        self.readiness = "loaded"
        self.get_embedder_calls = 0
        world = self

        def get_embedder():
            world.get_embedder_calls += 1
            return world.embedder

        def download(*_a, **_k):
            raise AssertionError("the Guide never downloads a model")

        monkeypatch.setattr(emb, "get_embedding_config", lambda: {"provider": world.provider, "model": world.model,
                                                                  "revision": world.revision})
        monkeypatch.setattr(emb, "get_embedder_status", lambda: {
            "config": {}, "active": {"model": world.running} if world.running else None})
        monkeypatch.setattr(emb, "get_embedding_model_name", lambda: world.running or world.model)
        monkeypatch.setattr(emb, "embedder_readiness", lambda: {"state": world.readiness})
        monkeypatch.setattr(emb, "local_model_downloaded", lambda model=STANDARD: world.on_disk)
        monkeypatch.setattr(emb, "download_local_model", download)
        monkeypatch.setattr(emb, "get_embedder", get_embedder)
        monkeypatch.setattr(memory_config, "memory_enabled", lambda cfg=None: world.memory_on)
        monkeypatch.setattr("kazma_core.guide.release.suggestions_on", lambda model, revision="": world.released)
        monkeypatch.setattr(und, "examples", lambda: _EXAMPLES)
        und._VECTORS.clear()


@pytest.fixture
def world(monkeypatch) -> _World:
    w = _World(monkeypatch)
    yield w
    und._VECTORS.clear()


@pytest.mark.parametrize("condition, reason", [
    (lambda w: setattr(w, "provider", "openai-compatible"), "hosted"),
    (lambda w: setattr(w, "model", "intfloat/multilingual-e5-large"), "unmeasured_model"),
    (lambda w: setattr(w, "revision", "0123abcd"), "unmeasured_model"),
    (lambda w: setattr(w, "released", False), "not_released"),
    (lambda w: setattr(w, "memory_on", False), "memory_off"),
    (lambda w: setattr(w, "readiness", "open"), "embedder_failing"),
    (lambda w: setattr(w, "readiness", "unknown"), "embedder_failing"),
    (lambda w: (setattr(w, "readiness", "not_loaded"), setattr(w, "on_disk", False)), "not_downloaded"),
], ids=["hosted", "unmeasured", "other-revision", "not-released", "memory-off", "breaker-open", "breaker-unread",
        "not-on-disk"])
def test_each_condition_gives_the_menu_with_its_reason_and_loads_nothing(world, condition, reason) -> None:
    condition(world)
    understood, to_warm = und.understand("how do I change the port?")
    assert (understood.decision.kind, understood.decision.reason) == ("menu", reason)
    assert to_warm is None
    assert world.get_embedder_calls == 0 and world.embedder.calls == 0 and world.embedder.batches == 0


def test_a_hosted_embedder_is_never_reached(world) -> None:
    """Negative control: a hosted configuration whose embedder fails the
    test if it is asked anything."""

    class _Hosted:
        def encode(self, _text):
            raise AssertionError("a Help question was sent to a hosted embedder")

    world.provider = "openai-compatible"
    world.embedder = _Hosted()
    understood, _ = und.understand("how do I change the port?")
    assert understood.decision.reason == "hosted" and world.get_embedder_calls == 0


def test_the_running_model_decides_when_a_switch_waits_for_a_restart(world) -> None:
    world.running, world.model = LIGHT, "intfloat/multilingual-e5-large"
    understood, _ = und.understand("how do I change the port?", warm_inline=True)
    assert understood.model == LIGHT
    assert (understood.decision.kind, understood.decision.topic) == ("answer", "problems.change_port")


def test_a_model_on_disk_but_not_loaded_is_used(world) -> None:
    world.readiness = "not_loaded"
    understood, _ = und.understand("how do I change the port?", warm_inline=True)
    assert (understood.decision.kind, understood.decision.topic) == ("answer", "problems.change_port")


def test_with_every_condition_met_one_question_is_one_encode(world) -> None:
    understood, _ = und.understand("how do I change the port?", warm_inline=True)
    assert (understood.decision.kind, understood.decision.topic) == ("answer", "problems.change_port")
    assert understood.model == STANDARD and world.embedder.batches == 1 and world.embedder.calls == 1
    und.understand("why is the token refused?")
    assert world.embedder.batches == 1, "the examples are encoded once per embedder"
    assert world.embedder.calls == 2


def test_the_examples_are_encoded_in_the_background_and_the_menu_answers_meanwhile(world) -> None:
    async def scenario():
        first = await und.understand_async("how do I change the port?")
        for _ in range(200):
            if und._VECTORS.get(_identity(world.embedder)) is not None:
                break
            await asyncio.sleep(0.01)
        second = await und.understand_async("how do I change the port?")
        return first, second

    first, second = asyncio.run(scenario())
    assert (first.decision.kind, first.decision.reason) == ("menu", "warming")
    assert (second.decision.kind, second.decision.topic) == ("answer", "problems.change_port")
    assert world.embedder.batches == 1


def _identity(embedder) -> str:
    from kazma_core.memory.vector_store_global import embedder_identity

    return embedder_identity(embedder)


def test_past_the_deadline_the_menu_answers(world) -> None:
    und.understand("warm", warm_inline=True)
    world.embedder.slow_s = 0.5

    async def ask():
        return await und.understand_async("how do I change the port?", deadline_s=0.05)

    assert asyncio.run(ask()).decision.reason == "slow"


def test_two_questions_at_once_is_the_most(world) -> None:
    und.understand("warm", warm_inline=True)
    held = [und._in_flight.acquire(blocking=False) for _ in range(2)]
    try:
        assert all(held)
        understood, _ = und.understand("how do I change the port?")
        assert understood.decision.reason == "busy"
    finally:
        for _ in held:
            und._in_flight.release()


def test_an_empty_vector_reads_as_a_failing_embedder(world) -> None:
    und.understand("warm", warm_inline=True)
    world.embedder.encode = lambda _t: []
    understood, _ = und.understand("how do I change the port?")
    assert understood.decision.reason == "embedder_failing"


def test_examples_that_cannot_be_encoded_leave_the_menu(world) -> None:
    world.embedder.encode_batch = lambda texts: [[] for _ in texts]
    understood, _ = und.understand("how do I change the port?", warm_inline=True)
    assert understood.decision.kind == "menu"


def test_the_question_is_never_logged(world, caplog) -> None:
    log = logging.getLogger("kazma_core.guide")
    log.addHandler(caplog.handler)  # whatever another test did to propagation
    try:
        caplog.set_level(logging.DEBUG, logger="kazma_core.guide")
        und.understand("how do I change the port on my-secret-host-42?", warm_inline=True)
    finally:
        log.removeHandler(caplog.handler)
    assert "my-secret-host-42" not in caplog.text
    assert "problems.change_port" in caplog.text, "the decision is logged: the test can see the log"


def test_the_shipped_models_have_thresholds() -> None:
    assert set(THRESHOLDS) == {STANDARD, LIGHT}


def test_the_deadline_and_the_question_limit_are_the_plans() -> None:
    assert und.DEADLINE_S == 2.0 and und.QUESTION_MAX_CHARS == 1000
    assert isinstance(und._in_flight, type(threading.BoundedSemaphore(2)))
