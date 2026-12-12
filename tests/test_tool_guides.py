"""Kazma's product map: a short block on every call, a guide with its tools.

Measured 2026-12-12 (``scripts/turn_prompt_tokens.py``): after the tool
offer, a plain turn still carried the whole product map (about 4,200
tokens: the X publishing rules, the research protocol, mail set-up, how-to,
troubleshooting) and the Agent Skills catalog (about 4,200 on the owner's
machine), on "thanks" in English and Arabic alike.

Now the base prompt carries ``product_knowledge.build_product_knowledge``,
the short block, and each guide comes in the turn's guide note with its
family (``agent.tool_offer.offer_for_turn``); ``kazma`` is a family with no
tools, for how Kazma itself works. ``use_tools`` loads a family and its guide
on the next step, in the real graph.

The class gate: the text every call carries names no held-back tool (a tool
it names must be offered on that call), with the old whole block as its
negative control; every guide belongs to a real family.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import pytest
from kazma_core import product_knowledge
from kazma_core.agent import tool_offer
from kazma_core.agent.tool_offer import FAMILIES, LOADER, family_of, offer_for_turn
from kazma_core.llm_provider import LLMResponse, ToolCall
from kazma_core.product_knowledge import GUIDE_OPENING, GUIDED_FAMILIES, family_guide


def _registry():
    from kazma_core.agent.tool_registry import LocalToolRegistry

    return LocalToolRegistry(include_builtins=True)


def _names(defs: list[dict[str, Any]]) -> set[str]:
    return {str((d.get("function") or {}).get("name") or "") for d in defs}


def held_back_tools_named(text: str, registered: set[str], family_of_fn) -> list[str]:
    """The registered tools *text* names that a family holds back."""
    named = {w for w in re.findall(r"\b[a-z][a-z0-9_]{2,}\b", text) if w in registered}
    return sorted(n for n in named if family_of_fn(n) is not None)


# ── the register ─────────────────────────────────────────────────────────


def test_every_guide_belongs_to_a_family_and_says_something():
    assert set(GUIDED_FAMILIES) <= set(FAMILIES)
    for key in GUIDED_FAMILIES:
        assert len(family_guide(key)) > 100, key
    assert family_guide("github") == "", "a family with no guide has none"


def test_the_block_on_every_call_names_no_held_back_tool():
    registered = _names(_registry().get_tool_definitions())
    found = held_back_tools_named(product_knowledge.build_product_knowledge(), registered, family_of)
    assert not found, f"the product block names tools a plain call is not offered: {found}"


def test_negative_control_the_whole_old_block_names_held_back_tools():
    registered = _names(_registry().get_tool_definitions())
    found = held_back_tools_named(product_knowledge._all_product_knowledge(), registered, family_of)
    assert {"x_post", "email_send", "x_draft_posts"} <= set(found)


def test_the_block_points_at_the_kazma_guide():
    block = product_knowledge.build_product_knowledge()
    assert 'use_tools(family="kazma")' in block
    assert "## KAZMA PRODUCT KNOWLEDGE" in block and "كاظمه" in block


# ── which call carries which guide ───────────────────────────────────────

ASKED: dict[str, tuple[tuple[str, str], str]] = {
    "x": (("Draft three tweets about the launch", "اكتب ثلاث تغريدات عن الإطلاق"), "x_draft_posts(brief, count)"),
    "research": (("Research the best vector databases and compare them",
                  "ابحث عن أفضل قواعد البيانات المتجهة"), "Research protocol"),
    "kazma": (("Who are you and what can you do?", "مين انت وش تقدر تسوي؟"), "never invent throttles"),
    "mail": (("Check my inbox for new email", "شيك على بريدي الإلكتروني"), "Settings → Email"),
}

PLAIN = ("Thanks! Can you explain in two sentences what a budget is?",
         "شكراً، ممكن تشرح لي بجملتين شنو هي الميزانية؟")


def _offer(text: str, definitions=None):
    defs = definitions if definitions is not None else _registry().get_tool_definitions()
    return offer_for_turn(defs, user_text=text)


@pytest.mark.parametrize("text", PLAIN)
def test_a_plain_turn_carries_no_guide(text):
    offer = _offer(text)
    assert offer.guide_note is None
    assert LOADER in _names(offer.definitions)


@pytest.mark.parametrize("key,lang", [(k, lang) for k in ASKED for lang in (0, 1)])
def test_a_turn_that_asks_for_the_work_carries_its_guide(key, lang):
    (asks, mark) = ASKED[key]
    note = _offer(asks[lang]).guide_note
    assert note is not None and note.startswith(GUIDE_OPENING)
    assert mark in note
    # Only the guides of what was offered.
    others = [k for k, (_asks, other_mark) in ASKED.items() if k != key and other_mark in note]
    assert not others, others


@pytest.mark.parametrize("text", [
    "In my uploaded document kazma-live-test-2026-12-06.md, what day did the meeting move to?",
    "في الملف اللي رفعته kazma-live-test-2026-12-06.md أي يوم صار الاجتماع؟",
    "Open kazma_core/paths.py and explain it",
])
def test_a_name_that_holds_the_word_kazma_is_no_question_about_kazma(text):
    note = _offer(text).guide_note or ""
    assert "never invent throttles" not in note


def test_a_family_offered_none_of_its_tools_brings_no_guide():
    """Switched off, or not this space's: no tools, no guide."""
    defs = [d for d in _registry().get_tool_definitions() if family_of(_names([d]).pop()) != "x"]
    assert _offer("Draft three tweets about the launch", defs).guide_note is None


def test_the_guide_note_is_a_turn_note():
    from kazma_core.turn_notes import note_kind

    note = _offer("Draft three tweets about the launch").guide_note
    assert note_kind({"role": "system", "content": note}) == "tool_guides"


def test_use_tools_answers_for_the_kazma_guide():
    answer = tool_offer.use_tools_answer("kazma")
    assert "kazma guide" in answer and "not available" not in answer
    assert "guide" in tool_offer.use_tools_answer("x")
    assert "kazma" in tool_offer.loader_description()


# ── the real graph: use_tools brings the guide on the next step ──────────


class _Scripted:
    """Loads the kazma guide, then answers."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[dict[str, Any]], set[str]]] = []

    async def chat(self, *, messages, tools=None, model=None, **kwargs):
        self.calls.append((list(messages), _names(list(tools or []))))
        if len(self.calls) == 1:
            call = ToolCall(id="c1", name=LOADER, arguments={"family": "kazma"})
            return LLMResponse(content="", tool_calls=[call], finish_reason="tool_calls", model="stub",
                               usage={"total_tokens": 1}, cost_usd=0.0)
        return LLMResponse(content="Done.", tool_calls=[], finish_reason="stop", model="stub",
                           usage={"total_tokens": 1}, cost_usd=0.0)


def _graph(monkeypatch, llm, registry):
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.authority import create_authority
    from kazma_core.cost_breaker import create_cost_breaker
    from kazma_core.runtime import live_llm
    from kazma_core.tracing import KazmaTracer

    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch, llm=False)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    monkeypatch.setattr(live_llm, "resolve_live_client", lambda fallback, **kw: (llm, None))
    return build_supervisor_graph(
        llm=llm, system_prompt="You are Kazma.", tool_definitions=registry.get_tool_definitions(),
        tool_executor=registry, cost_breaker=create_cost_breaker(),
        authority=create_authority(model="test", window=128000), tracer=KazmaTracer(backend="console"),
    )


def _guide_notes(messages: list[dict[str, Any]]) -> list[str]:
    from kazma_core.turn_notes import opens_with

    return [str(m.get("content")) for m in messages if opens_with(m, GUIDE_OPENING)]


@pytest.mark.parametrize("question", ["Please tidy up my weekly notes.", "رتب لي ملاحظاتي الأسبوعية لو سمحت."])
def test_the_real_graph_carries_the_loaded_guide_on_the_next_step(monkeypatch, question):
    from kazma_core.agent.tool_registry import LocalToolRegistry

    registry = LocalToolRegistry(include_builtins=False)

    async def use_tools(family: str) -> str:
        """Offer a family."""
        return tool_offer.use_tools_answer(family)

    async def x_post(text: str) -> str:
        """Post (held back)."""
        return "no"

    for fn in (use_tools, x_post):
        registry.register_function(fn.__name__, fn, description=fn.__doc__ or "", category="test")
    llm = _Scripted()
    graph = _graph(monkeypatch, llm, registry)
    out = asyncio.run(graph.ainvoke({"messages": [{"role": "user", "content": question}], "iteration": 0},
                                    {"configurable": {"thread_id": f"guide-{len(question)}"},
                                     "recursion_limit": 40}))
    assert out["messages"][-1]["content"] == "Done."
    (first, first_tools), (second, _second_tools) = llm.calls[0], llm.calls[1]
    assert LOADER in first_tools and not _guide_notes(first), "a plain question carries no guide"
    notes = _guide_notes(second)
    assert len(notes) == 1, "one guide note, never stacked"
    assert "never invent throttles" in notes[0], "use_tools brought the kazma guide"
