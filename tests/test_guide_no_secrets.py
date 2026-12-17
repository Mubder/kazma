"""A key or token typed into Help is never embedded, logged or echoed.

``guide.ask`` screens the question with ``token_shapes.has_token`` before
anything reads it: the reply is the reviewed "never paste keys here" line,
and the text reaches no embedder, no log line and no part of the reply.
Negative control: the same text passed around the guard is visible in the
captured log, so the test can see a leak.
"""

from __future__ import annotations

import asyncio
import logging

import pytest

import kazma_core.guide as guide
from kazma_core.guide import understanding as und
from kazma_core.memory import config as memory_config
from kazma_core.memory import embedder as emb

#: Token-shaped, built at run time (push protection reads literals).
TOKENS = (
    "sk-" + "guidetest" + "0123456789abcdef0123",
    "ghp_" + "guideTest0123456789abcdefABCDEF",
    "123456" + "7890:" + "AAGuideTestTokenAbcdefghijklmnopqrstu",
)


class _Watching:
    """Fails the test if anything embeds."""

    dim = 4
    model_name = emb.DEFAULT_MODEL

    def encode(self, text):
        raise AssertionError(f"embedded a question: {text[:20]}")

    encode_batch = encode


@pytest.fixture
def guide_log(caplog):
    """The Guide's own log, at DEBUG, captured whatever another test did to
    its propagation."""
    log = logging.getLogger("kazma_core.guide")
    log.addHandler(caplog.handler)
    caplog.set_level(logging.DEBUG, logger="kazma_core.guide")
    caplog.set_level(logging.DEBUG)
    yield caplog
    log.removeHandler(caplog.handler)


@pytest.fixture
def watched(monkeypatch):
    calls = {"get_embedder": 0}

    def get_embedder():
        calls["get_embedder"] += 1
        return _Watching()

    monkeypatch.setattr(emb, "get_embedder", get_embedder)
    monkeypatch.setattr(emb, "get_embedding_config", lambda: {"provider": "local", "model": emb.DEFAULT_MODEL})
    monkeypatch.setattr(emb, "get_embedder_status", lambda: {"config": {}, "active": None})
    monkeypatch.setattr(emb, "get_embedding_model_name", lambda: emb.DEFAULT_MODEL)
    monkeypatch.setattr(emb, "embedder_readiness", lambda: {"state": "loaded"})
    monkeypatch.setattr("kazma_core.guide.release.suggestions_on", lambda model, revision="": True)
    monkeypatch.setattr(memory_config, "memory_enabled", lambda cfg=None: True)
    und._VECTORS.clear()
    yield calls
    und._VECTORS.clear()


@pytest.mark.parametrize("token", TOKENS)
@pytest.mark.parametrize("admin", [True, False])
def test_a_token_shaped_question_is_refused_unread(watched, guide_log, token, admin) -> None:
    caplog = guide_log
    question = f"my key is {token} why does it fail?"
    reply = asyncio.run(guide.ask(question, admin=admin))
    assert (reply.kind, reply.reason) == ("guard", "secret")
    assert watched["get_embedder"] == 0, "the embedder is not even asked for"
    shown = repr(reply.as_dict())
    assert token not in shown and token not in caplog.text
    assert reply.lines and "{label:" not in reply.lines[0]
    assert any(a["kind"] == "open_secure_form" for a in reply.actions) is admin


def test_an_arabic_question_with_a_token_is_answered_in_arabic(watched) -> None:
    reply = asyncio.run(guide.ask(f"هذا مفتاحي {TOKENS[0]} لماذا لا يعمل؟", admin=True))
    assert reply.kind == "guard" and reply.language == "ar" and TOKENS[0] not in repr(reply.as_dict())


def test_control_the_same_text_around_the_guard_is_seen_in_the_log(guide_log) -> None:
    """Negative control: a log line holding the text, written past the
    guard, is caught by the same check."""
    logging.getLogger("kazma_core.guide.understanding").debug("question: %s", TOKENS[0])
    assert TOKENS[0] in guide_log.text


@pytest.mark.parametrize("question, reason", [("", "empty"), ("   ", "empty"), ("x" * 1001, "too_long")])
def test_an_empty_or_overlong_question_is_refused(watched, question, reason) -> None:
    reply = asyncio.run(guide.ask(question, admin=True))
    assert (reply.kind, reply.reason) == ("guard", reason) and watched["get_embedder"] == 0
