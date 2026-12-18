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

The Kazma Guide review of 2026-12-18 found the cases below its marker
failing at 2fb0491fa: the instance that encodes decides (a hosted one still
running after a save, another revision, a model neither loaded nor on
disk), a model's error never reaches the log, the example encoding can
start again after a failure, and the menu never waits on what it opens
without.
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


class _Embedder(emb.LocalSentenceTransformerEmbedder):
    """Kazma's local embedder, its model loaded (a stand-in: no model file
    is read): each topic's examples point along one axis; a question naming
    a topic's word points along it too. Counts its calls."""

    def __init__(self, model: str = STANDARD, *, slow_s: float = 0.0) -> None:
        super().__init__(model, 8, allow_download=False)
        self._model = object()  # loaded: encode below never reaches a real model
        self.calls = 0
        self.batches = 0
        self.slow_s = slow_s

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
        #: The embedder this process already holds (None: not built yet).
        self.held: object | None = None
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
        monkeypatch.setattr(emb, "held_embedder", lambda: world.held)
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
    world.embedder = world.held = _Embedder(LIGHT)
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


# ── the Guide review (2026-12-18) ────────────────────────────────────────

QUESTION = "Where is the private apricot canary?"


def rendered_log(caplog) -> str:
    """The captured records as Kazma's own log writes them (masked, one line)."""
    import copy

    from kazma_core.logging_config import _one_record

    rows = []
    for original in caplog.records:
        record = copy.copy(original)
        _one_record(record)
        rows.append(record.getMessage() + (record.exc_text or ""))
    return "\n".join(rows)


def released_embedder(monkeypatch, embedder=None):
    """A released install: a passing decided look for Standard, the saved
    memory model local, memory on, no example vectors yet, and *embedder*
    (Kazma's local one, not loaded, by default) the one this process holds."""
    from kazma_core.guide import release

    from tests.test_guide_release_gate import _look

    monkeypatch.setattr(release, "looks", lambda path=None: (_look(),))
    monkeypatch.setattr(emb, "get_embedding_config", lambda: {"provider": "local", "model": emb.DEFAULT_MODEL})
    monkeypatch.setattr(memory_config, "memory_enabled", lambda cfg=None: True)
    monkeypatch.setattr(und, "_VECTORS", und._ExampleVectors())
    held = embedder if embedder is not None else emb.LocalSentenceTransformerEmbedder()
    monkeypatch.setattr(emb, "_embedder", held)
    return held


def warm(embedder) -> None:
    """*embedder*'s example vectors, ready (one topic)."""
    from kazma_core.guide.router import ExampleSet

    und._VECTORS.finish(_identity(embedder), ExampleSet({"memory.forget": [[1.0, 0.0]]}))


def _remote(sent: list):
    """Kazma's hosted embedder with Standard's name, its HTTP client a
    stand-in that records what it was given (nothing leaves the test)."""
    from types import SimpleNamespace

    remote = emb.OpenAICompatibleEmbedder("https://invalid.invalid", "standin", emb.DEFAULT_MODEL, 2)

    def post(path, json):
        sent.append(json["input"])
        count = 1 if isinstance(sent[-1], str) else len(sent[-1])
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": [{"embedding": [1, 0]}] * count})

    remote._client = SimpleNamespace(post=post)
    return remote


def test_a_hosted_embedder_still_running_never_gets_the_question(monkeypatch) -> None:
    """H3: the saved settings said local, a hosted embedder with Standard's
    name kept running, and its client received the question."""
    sent: list = []
    released_embedder(monkeypatch, _remote(sent))
    understood, _ = und.understand(QUESTION, warm_inline=True)
    assert understood.decision.reason == "hosted" and sent == []


def test_a_hosted_embedder_given_at_use_is_refused_before_it_encodes(monkeypatch) -> None:
    """The check made at use: the settings and the held instance passed,
    and ``get_embedder()`` gave a hosted one (a change between the two)."""
    sent: list = []
    released_embedder(monkeypatch, None)
    monkeypatch.setattr(emb, "_embedder", None)
    monkeypatch.setattr(emb, "local_model_downloaded", lambda model=None: True)
    monkeypatch.setattr(emb, "get_embedder", lambda: _remote(sent))
    understood, to_warm = und.understand(QUESTION, warm_inline=True)
    assert (understood.decision.reason, to_warm, sent) == ("hosted", None, [])
    # Control: Kazma's own local instance is used.
    monkeypatch.setattr(emb, "get_embedder", lambda: _Embedder())
    assert und.understand("forget this", warm_inline=True)[0].decision.reason != "hosted"


def test_a_running_local_model_at_another_revision_is_unmeasured(monkeypatch) -> None:
    released_embedder(monkeypatch, emb.LocalSentenceTransformerEmbedder(revision="other-revision"))
    assert und.model_state() == ("", "unmeasured_model")
    released_embedder(monkeypatch, emb.LocalSentenceTransformerEmbedder())
    monkeypatch.setattr(emb, "local_model_downloaded", lambda model=None: True)
    assert und.model_state() == (emb.DEFAULT_MODEL, ""), "control: the pinned revision"


def test_a_model_neither_loaded_nor_on_disk_is_not_downloaded(monkeypatch) -> None:
    held = released_embedder(monkeypatch)
    assert held._model is None and held._allow_download, "its first encode would download it"
    monkeypatch.setattr(emb, "local_model_downloaded", lambda model=None: False)
    assert und.model_state() == ("", "not_downloaded")


def test_a_model_error_never_logs_the_question(monkeypatch, caplog) -> None:
    """H4: the embedder logged its library's message, which quoted the
    question, and the Guide logged it again from the breaker."""
    from types import SimpleNamespace

    caplog.set_level(1)
    held = released_embedder(monkeypatch)

    def reject(text, **_kw):
        raise ValueError("invalid input " + text)

    held._model = SimpleNamespace(encode=reject)
    warm(held)
    assert und.understand(QUESTION)[0].decision.reason == "embedder_failing"
    shown = rendered_log(caplog)
    assert QUESTION not in shown and "ValueError" in shown, "the type is said, never the words"
    assert QUESTION not in str(held.breaker.state()["last_error"])


def test_an_error_of_any_kind_from_the_model_gives_the_menu(monkeypatch, caplog) -> None:
    from types import SimpleNamespace

    caplog.set_level(1)
    held = released_embedder(monkeypatch)
    warm(held)
    for error in (TypeError, AttributeError, KeyError, RuntimeError):
        def reject(text, _error=error, **_kw):
            raise _error("bad text " + text)

        held._model = SimpleNamespace(encode=reject)
        held.breaker.success()
        assert und.understand(QUESTION)[0].decision.reason == "embedder_failing", error
    assert QUESTION not in rendered_log(caplog)


def test_the_examples_can_be_encoded_again_after_a_failure(monkeypatch) -> None:
    """M4: a TypeError while encoding the examples left the claim held, and
    no question could start the encoding again."""
    from unittest.mock import Mock

    held = released_embedder(monkeypatch)
    held._model = object()  # loaded: the batch below fails, not a load
    held.encode_batch = Mock(side_effect=TypeError("batch unsupported"))
    key = _identity(held)
    assert und._VECTORS.claim(key)
    assert und._warm_examples(held, key) is False
    assert und._VECTORS.claim(key), "the next call may try again"


async def test_the_menu_never_waits_on_a_slow_state(monkeypatch) -> None:
    """M4: a 2.45 s status read made the menu wait 2.45 s."""
    from kazma_core import guide

    def slow():
        time.sleep(2.45)
        return "", "memory_off"

    monkeypatch.setattr(guide, "model_state", slow)
    start = time.perf_counter()
    reason = await guide.menu_reason()
    assert reason == "unavailable" and time.perf_counter() - start < 2.2
    assert und.READINESS_DEADLINE_S < und.DEADLINE_S


def test_a_state_that_cannot_be_read_gives_the_menu(monkeypatch) -> None:
    from unittest.mock import Mock

    monkeypatch.setattr(emb, "get_embedding_config", Mock(side_effect=OSError("settings unavailable")))
    assert und.model_state() == ("", "unavailable")
    assert und.understand(QUESTION)[0].decision.reason == "unavailable"


async def test_two_at_once_a_cancel_and_the_deadline(monkeypatch) -> None:
    held = released_embedder(monkeypatch)
    held._model = object()  # loaded (a stand-in: encode is replaced below)
    main = threading.get_ident()
    release_threads = threading.Event()
    entered = []

    def blocked(text):
        entered.append(threading.get_ident())
        release_threads.wait(5)
        return [1, 0]

    held.encode = blocked
    warm(held)
    start = time.perf_counter()
    first = asyncio.create_task(und.understand_async(QUESTION))
    second = asyncio.create_task(und.understand_async(QUESTION))
    try:
        for _ in range(150):
            if len(entered) >= 2:
                break
            await asyncio.sleep(.005)
        assert len(entered) == 2 and main not in entered
        second.cancel()
        with pytest.raises(asyncio.CancelledError):
            await second
        assert (await und.understand_async(QUESTION)).decision.reason == "busy"
        assert (await first).decision.reason == "slow"
        assert 1.9 < time.perf_counter() - start < 2.9
        assert (await und.understand_async(QUESTION)).decision.reason == "busy"
    finally:
        release_threads.set()


# ── the Guide re-review (2026-12-18, round 2) ────────────────────────────
# Each case below failed at 82603adcf.


class _LibraryError(Exception):
    """A model library's own error class, derived from Exception directly."""


def test_a_model_error_of_any_ordinary_class_gives_the_menu(monkeypatch, caplog) -> None:
    """R3 (H4): an encoder error derived from Exception escaped the Guide,
    quoting the question, into the server's error log."""
    from types import SimpleNamespace

    caplog.set_level(1)
    held = released_embedder(monkeypatch)
    warm(held)

    def reject(text, **_kw):
        raise _LibraryError("bad input " + text)

    held._model = SimpleNamespace(encode=reject)
    assert und.understand(QUESTION)[0].decision.reason == "embedder_failing"
    shown = rendered_log(caplog)
    assert QUESTION not in shown and "_LibraryError" in shown, "the type is said, never the words"


def test_a_state_read_error_of_any_ordinary_class_gives_unavailable(monkeypatch) -> None:
    """R3 (M4): a settings read raising its own Exception class escaped the
    menu's fallback."""
    from unittest.mock import Mock

    monkeypatch.setattr(emb, "get_embedding_config", Mock(side_effect=_LibraryError()))
    assert und.model_state() == ("", "unavailable")
    assert und.understand(QUESTION)[0].decision.reason == "unavailable"


def test_the_examples_encoding_survives_an_error_of_any_ordinary_class(monkeypatch) -> None:
    """R3: the queued example encoding follows the same rule; the claim is
    released for the next question."""
    from unittest.mock import Mock

    held = released_embedder(monkeypatch)
    held._model = object()
    held.encode_batch = Mock(side_effect=_LibraryError("batch"))
    key = _identity(held)
    assert und._VECTORS.claim(key)
    assert und._warm_examples(held, key) is False
    assert und._VECTORS.claim(key)


@pytest.mark.parametrize("stop", [KeyboardInterrupt, SystemExit, asyncio.CancelledError])
def test_a_cancel_or_a_process_exit_is_never_swallowed(monkeypatch, stop) -> None:
    """Control for R3: only ordinary exceptions are contained; a cancel, an
    interrupt and an exit go on."""
    from types import SimpleNamespace

    held = released_embedder(monkeypatch)
    warm(held)

    def stopped(text, **_kw):
        raise stop()

    held._model = SimpleNamespace(encode=stopped)
    with pytest.raises(stop):
        und.understand(QUESTION)
    monkeypatch.setattr(emb, "get_embedding_config", lambda: (_ for _ in ()).throw(stop()))
    with pytest.raises(stop):
        und.model_state()


def _standin_library(monkeypatch, factory):
    import sys
    from types import SimpleNamespace

    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=factory))


def test_help_loads_the_model_from_this_computer_only(monkeypatch) -> None:
    """R2 (H3): with the cache answering "on disk", the Guide's first encode
    built the model through the shared loader with downloads allowed. Help
    loads it from this computer's cache only, under the model lock; a load
    that fails is the menu, and memory's breaker is left alone."""
    from unittest.mock import Mock

    held = released_embedder(monkeypatch)
    monkeypatch.setattr(emb, "local_model_downloaded", Mock(return_value=True))
    factory = Mock(side_effect=OSError("synthetic cache miss"))
    _standin_library(monkeypatch, factory)
    understood, _ = und.understand(QUESTION, warm_inline=True)
    assert understood.decision.kind == "menu"
    assert factory.called and factory.call_args.kwargs.get("local_files_only") is True, factory.call_args
    assert factory.call_args.kwargs.get("revision") == emb.DEFAULT_MODEL_REVISION
    assert held.breaker.state()["state"] != "open" and held.breaker.allow(), "memory's own load may still run"
    # A load that works is used: one load, and the question is encoded.
    model = Mock()
    model.encode = Mock(return_value=[[1.0, 0.0]])
    factory.side_effect, factory.return_value = None, model
    assert held.load_from_disk() and held.loaded


async def test_a_cache_gone_before_the_background_warm_up_loads_nothing(monkeypatch) -> None:
    """R2: the warm-up was queued while the cache said "on disk"; the cache
    went before it ran, and it built the model by name with downloads
    allowed. The worker asks again at its start."""
    from unittest.mock import Mock

    from kazma_core import background

    held = released_embedder(monkeypatch)
    assert held._allow_download and not held.loaded
    queued: list = []
    monkeypatch.setattr(background, "spawn_background", lambda coro, **kw: queued.append(coro))
    on_disk = Mock(return_value=True)
    monkeypatch.setattr(emb, "local_model_downloaded", on_disk)
    factory = Mock(side_effect=OSError("offline synthetic loader"))
    _standin_library(monkeypatch, factory)
    answer = await und.understand_async("how can I read a scan?")
    assert len(queued) == 1 and answer.decision.reason == "warming"
    on_disk.return_value = False
    await queued.pop()
    assert not factory.called or factory.call_args.kwargs.get("local_files_only") is True, factory.call_args
    assert und._VECTORS.claim(_identity(held)), "the claim is released for the next question"


def test_memorys_own_load_still_downloads(monkeypatch) -> None:
    """Control for R2: memory's ordinary load keeps its downloads (the
    loader Help uses is a separate, local-only one)."""
    from unittest.mock import Mock

    loader = emb.LocalSentenceTransformerEmbedder()
    factory = Mock(return_value=Mock(encode=Mock(return_value=[0.1, 0.2])))
    _standin_library(monkeypatch, factory)
    assert loader.encode("a memory") == [0.1, 0.2]
    assert "local_files_only" not in factory.call_args.kwargs


async def test_the_menu_stops_waiting_and_the_read_goes_on_off_the_loop(monkeypatch) -> None:
    """The second stated limit (a control, passing at 82603adcf too): the
    menu waits about a second for the readiness read, then opens saying it
    could not tell; the read itself goes on in a worker thread, never on
    the loop, and ends on its own."""
    from kazma_core import guide

    gate, done = threading.Event(), threading.Event()
    workers: list[int] = []

    def slow():
        workers.append(threading.get_ident())
        gate.wait(4)
        done.set()
        return "", "memory_off"

    monkeypatch.setattr(guide, "model_state", slow)
    start = time.monotonic()
    try:
        assert await guide.menu_reason() == "unavailable"
        assert 0.9 < time.monotonic() - start < 1.6
        assert workers and threading.get_ident() not in workers and not done.is_set()
    finally:
        gate.set()
        assert await asyncio.to_thread(done.wait, 2)


# ── the Guide re-review 2 (2026-12-18, G:/KazmaAudit/guide-rereview2-astra) ──
# Each case below failed at a9db56ac4 unless it says it is a control.


def _paused_reload(monkeypatch):
    """Released suggestions, the examples' vectors ready, and the embedder
    built again after a save (``reset_embedder``): the same identity, so
    the vectors stay ready, and its model not in memory, so the next
    question loads it -- through a stand-in library that waits for
    *release*. Counts entries into the model lock."""
    import sys
    from types import SimpleNamespace

    old = released_embedder(monkeypatch)
    old._model = object()
    warm(old)
    emb.reset_embedder()
    fresh = emb.LocalSentenceTransformerEmbedder()
    monkeypatch.setattr(emb, "_embedder", fresh)
    monkeypatch.setattr(emb, "local_model_downloaded", lambda *a: True)
    monkeypatch.setattr(und, "_in_flight", threading.BoundedSemaphore(2))
    assert und.model_state() == (emb.DEFAULT_MODEL, "")
    world = SimpleNamespace(started=threading.Event(), release=threading.Event(), two=threading.Event(), entries=[])

    def library(*args, **kwargs):
        world.started.set()
        if not world.release.wait(5):
            raise TimeoutError
        return SimpleNamespace(encode=lambda *a, **k: [1.0, 0.0])

    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=library))
    lock = threading.Lock()

    class CountedLock:
        def __enter__(self):
            world.entries.append(1)
            if len(world.entries) == 2:
                world.two.set()
            lock.acquire()

        def __exit__(self, *exc):
            lock.release()

    fresh._model_lock = CountedLock()
    return world


def test_a_reload_takes_a_slot_before_it_waits_on_the_model(monkeypatch) -> None:
    """D1: after the embedder was built again, the question path loaded the
    model before asking for one of the two slots. Two questions waited in
    the load and a third entered the model lock too, blocked past 500 ms,
    instead of being told "busy" at once."""
    from concurrent.futures import ThreadPoolExecutor
    from concurrent.futures import TimeoutError as FutureTimeout

    world = _paused_reload(monkeypatch)
    with ThreadPoolExecutor(max_workers=3) as pool:
        def ask(i):
            return pool.submit(und._understood, f"question {i}", emb.DEFAULT_MODEL, warm_inline=False)

        try:
            first = ask(1)
            assert world.started.wait(3)
            second = ask(2)
            assert world.two.wait(3)
            third = ask(3)
            try:
                answer = third.result(timeout=0.5)[0].decision.reason
            except FutureTimeout:
                answer = "blocked"
        finally:
            world.release.set()
        first.result()
        second.result()
    assert (answer, len(world.entries)) == ("busy", 2)
    # Control: the two admitted questions, and the next one with a slot
    # free again, reach the router (the stand-in's vector is not sure).
    later = und._understood("question 4", emb.DEFAULT_MODEL, warm_inline=False)[0]
    assert {first.result()[0].decision.reason, second.result()[0].decision.reason, later.decision.reason} == {"not_sure"}


def test_the_examples_warm_up_takes_a_slot_too(monkeypatch) -> None:
    """D1's third load: the warm-up loads the model too. With both slots
    held it loads nothing, says so, and gives the claim back."""
    from unittest.mock import Mock

    held = released_embedder(monkeypatch)
    monkeypatch.setattr(emb, "local_model_downloaded", lambda *a: True)
    factory = Mock(return_value=Mock(encode=lambda texts, **k: [[1.0, 0.0] for _ in texts]))
    _standin_library(monkeypatch, factory)
    monkeypatch.setattr(und, "_in_flight", threading.BoundedSemaphore(2))
    taken = [und._in_flight.acquire(blocking=False) for _ in range(2)]
    key = _identity(held)
    assert all(taken) and und._VECTORS.claim(key)
    try:
        assert und._warm_examples(held, key) is False and not factory.called
    finally:
        for _ in taken:
            und._in_flight.release()
    assert und._VECTORS.claim(key), "the next question starts it again"
    assert und._warm_examples(held, key) is True and factory.call_count == 1, "control: a free slot loads"


_LOADS = frozenset({"load_from_disk", "encode", "encode_batch", "_encode_all"})


def loads_outside_the_admitted_loader(source: str) -> list[int]:
    """Lines of *source* that load the memory model or encode with it other
    than inside ``_admitted`` -- its body, a callable given to it, or
    ``_encode_all`` (which only such a callable calls)."""
    import ast

    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

    def inside(node: ast.AST) -> bool:
        while node in parents:
            parent = parents[node]
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)) and parent.name == "_admitted":
                return True
            if (isinstance(parent, ast.Call) and getattr(parent.func, "id", "") == "_admitted"
                    and node in parent.args[1:]):
                return True
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)) and parent.name == "_encode_all":
                return True
            node = parent
        return False

    found = []
    for node in ast.walk(tree):
        named = (node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name)
                 else node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else "")
        if named in _LOADS and not (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)):
            if isinstance(parents.get(node), ast.FunctionDef) and parents[node].name == named:
                continue
            if not inside(node):
                found.append(node.lineno)
    return found


def test_every_load_and_encode_goes_through_the_admitted_loader() -> None:
    """The class gate of D1: in the Guide's understanding, the model is
    loaded and used only through ``_admitted`` (a slot first)."""
    from pathlib import Path

    source = Path(und.__file__).read_text(encoding="utf-8")
    assert loads_outside_the_admitted_loader(source) == []
    assert "def _admitted" in source
    # Negative controls: the shape a9db56ac4 had, and a warm-up loading alone.
    planted = ("def _understood(e, q):\n    if not e.load_from_disk():\n        return None\n"
               "    with slot():\n        return e.encode(q)\n")
    assert loads_outside_the_admitted_loader(planted) == [2, 5]
    assert loads_outside_the_admitted_loader("def warm(e, t):\n    return _encode_all(e, t)\n") == [2]
    assert loads_outside_the_admitted_loader("def ok(e, q):\n    return _admitted(e, lambda m: m.encode(q))\n") == []
