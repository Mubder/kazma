"""A model call is offered the core tools and the families the turn needs.

Measured 2026-12-11 (``scripts/turn_prompt_tokens.py``, calibrated against
the owner's live test of 2026-12-06: 42,014 estimated against 42,271
billed): every chat call carried all 183 built-in tool schemas, about 30,500
tokens, before the person's message. ``agent.tool_offer`` offers the core on
every call and a family when the person names its work, the intent engine
finds that act, the chat already used it, or the model loads it with
``use_tools``.

The gate reads the real registry: every built-in tool is core or in exactly
one family, every family is named in English and Arabic and reachable
through ``use_tools``, and the real graph offers a held-back family on the
step after ``use_tools`` asked for it. The old offer-everything is the
negative control.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from kazma_core.agent import tool_offer
from kazma_core.agent.tool_offer import FAMILIES, LOADER, families_named, family_of
from kazma_core.llm_provider import LLMResponse, ToolCall


def narrow_for_turn(definitions, **kw):
    """The tool definitions ``tool_offer.offer_for_turn`` gives a call."""
    from kazma_core.agent.tool_offer import offer_for_turn

    return offer_for_turn(definitions, **kw).definitions


#: One way a person asks for each family's work, in English and in Arabic.
#: ``test_every_family_is_named_in_both_languages`` fails on a family with no row.
ASKS: dict[str, tuple[str, str]] = {
    "documents": ("What does my uploaded document say about the meeting?",
                  "شنو مكتوب في الملف اللي رفعته عن الاجتماع؟"),
    "office": ("Make me a PDF report of this", "سوّ لي تقرير بي دي اف عن هذا"),
    "x": ("Draft three tweets about the launch", "اكتب ثلاث تغريدات عن الإطلاق"),
    "github": ("Open a GitHub issue for this bug", "افتح مشكلة في جيت هب لهذا الخطأ"),
    "code": ("Commit the change and push it", "سوّ كومت للتعديل"),
    "mail": ("Check my inbox for new email", "شيك على بريدي الإلكتروني"),
    "calendar": ("Add a meeting to my calendar on Sunday", "ضيف اجتماع في التقويم يوم الأحد"),
    "scheduled": ("Remind me to call mum tomorrow", "ذكرني أتصل على أمي بكرة"),
    "research": ("Research the best vector databases and compare them", "ابحث عن أفضل قواعد البيانات المتجهة"),
    "browser": ("Open the website in the browser and click Login", "افتح الموقع في المتصفح واضغط دخول"),
    "knowledge": ("Add this site to my knowledge library", "أضف هذا الموقع إلى مكتبة المعرفة"),
    "memory_admin": ("Forget what you know about my old job", "انسى المعلومات عن شغلي القديم"),
    "vault": ("Store this API key in the vault", "احفظ المفتاح في الخزنة"),
    "swarm": ("Split this across workers in parallel", "وزع الشغل على السرب بالتوازي"),
    "system": ("Show me the server logs and settings", "وريني سجلات السيرفر والإعدادات"),
    "media": ("Draw me a logo for the shop", "ارسم لي شعار للمحل"),
    "database": ("Run this SQL query on the database", "شغل هذا الاستعلام على قاعدة البيانات"),
    "arabic_tools": ("Translate this paragraph to French", "ترجم هذي الفقرة للفرنسي"),
    "messaging": ("Send me this on Telegram", "أرسل لي هذا على تيليجرام"),
    "skills": ("Install a new agent skill for slides", "ثبت مهارة جديدة للعروض"),
    "kazma": ("Who are you and what can you do? How do I restart Kazma?", "مين انت وش تقدر تسوي؟"),
}

#: Ordinary messages that need no family.
PLAIN = (
    "Thanks! Can you explain in two sentences what a budget is?",
    "شكراً، ممكن تشرح لي بجملتين شنو هي الميزانية؟",
    "Hi, how are you today?",
    "هلا، شلونك اليوم؟",
)


def _registry():
    from kazma_core.agent.tool_registry import LocalToolRegistry

    return LocalToolRegistry(include_builtins=True)


def _names(defs: list[dict[str, Any]]) -> set[str]:
    return {str((d.get("function") or {}).get("name") or "") for d in defs}


# ── the register: every tool core or in one family ───────────────────────


def test_every_family_tool_is_a_registered_tool():
    registered = _names(_registry().get_tool_definitions())
    stale = sorted(n for f in FAMILIES.values() for n in f.tools if n not in registered)
    assert not stale, f"a family names a tool nothing registers: {stale}"


def test_no_tool_is_in_two_families():
    seen: dict[str, str] = {}
    twice = []
    for f in FAMILIES.values():
        for name in f.tools:
            if name in seen:
                twice.append((name, seen[name], f.key))
            seen[name] = f.key
    assert not twice


def test_the_loader_and_the_turns_own_tools_are_core():
    # Not activate_skill (2026-12-12): it is the skills family's, offered
    # with the skill catalog when a message names a skill or asks for one.
    for name in (LOADER, "task_plan", "file_read", "web_search", "read_url", "memory_search",
                 "memory_store", "current_datetime", "send_file"):
        assert family_of(name) is None, name


#: The text a turn carries about this turn: the memory block and its rules,
#: and the per-turn notes. A tool this text tells the model to call must be
#: offered on every call, or the model is told to use a tool it was not given
#: (the combined check of 11 Dec: ``memory_list`` sat in the memory-admin
#: family while the memory block names it on list questions). The base
#: prompt's product description names held-back tools on purpose: it tells
#: what Kazma can do, and ``use_tools`` loads them.
_TURN_TEXT_MODULES = (
    "kazma-core/kazma_core/memory/recall.py",
    "kazma-core/kazma_core/turn_notes.py",
)


def _string_constants(path: str) -> list[str]:
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / path).read_text(encoding="utf-8"))
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def held_back_tools_the_turn_names(registered: set[str], strings: list[str], family_of_fn) -> list[str]:
    import re

    named = {w for s in strings for w in re.findall(r"\b[a-z][a-z0-9_]{2,}\b", s) if w in registered}
    return sorted(n for n in named if family_of_fn(n) is not None)


def test_every_tool_the_turn_text_names_is_offered_on_every_call():
    registered = _names(_registry().get_tool_definitions())
    strings = [s for p in _TURN_TEXT_MODULES for s in _string_constants(p)]
    for must in ("memory_read", "memory_list", "memory_search"):
        assert any(must in s for s in strings), f"the reader no longer sees {must} in the turn text"
    assert held_back_tools_the_turn_names(registered, strings, family_of) == []


def test_negative_control_a_named_tool_held_in_a_family_is_caught():
    planted = {"memory_list": "memory_admin"}
    found = held_back_tools_the_turn_names(
        {"memory_list", "memory_read"},
        ['A memory that ends with "not shown: memory_read(...)"; memory_list lists the rest.'],
        planted.get,
    )
    assert found == ["memory_list"]


def test_the_loader_names_every_family():
    from kazma_core.agent.tool_offer import loader_description

    text = loader_description()
    assert all(f"- {key}:" in text for key in FAMILIES)


# ── a person's words reach the family, in both languages ─────────────────


def test_every_family_is_named_in_both_languages():
    assert set(ASKS) == set(FAMILIES), "a family with no English and Arabic ask here"
    for key, family in FAMILIES.items():
        assert family.en.strip() and family.ar.strip(), key


@pytest.mark.parametrize("key", sorted(ASKS))
@pytest.mark.parametrize("lang", [0, 1], ids=["en", "ar"])
def test_each_ask_reaches_its_family(key, lang):
    assert key in families_named(ASKS[key][lang]), ASKS[key][lang]


@pytest.mark.parametrize("text", PLAIN)
def test_a_plain_message_needs_no_family(text):
    assert families_named(text) == set()


# ── what a call is offered ────────────────────────────────────────────────


def test_a_plain_turn_gets_the_core_and_the_loader():
    defs = _registry().get_tool_definitions()
    for text in PLAIN:
        offered = _names(narrow_for_turn(defs, user_text=text))
        assert LOADER in offered and "file_read" in offered
        assert not any(family_of(n) for n in offered), text
    assert len(offered) < len(defs) / 3


def test_control_the_old_offer_is_every_tool():
    defs = _registry().get_tool_definitions()
    old = defs  # before 2026-12-11 the call got the registry's whole list
    assert {"x_post", "email_send", "github_create_pr", "vault_store"} <= _names(old)


def test_a_follow_up_keeps_what_the_chat_used():
    defs = _registry().get_tool_definitions()
    history = [
        {"role": "user", "content": "check something"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "email_list", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "name": "email_list", "content": "3 messages"},
        {"role": "assistant", "content": "You have 3 messages."},
    ]
    offered = _names(narrow_for_turn(defs, user_text="ok, delete the second one", messages=history))
    assert "email_delete" in offered


def test_the_loader_call_brings_its_family():
    defs = _registry().get_tool_definitions()
    history = [{"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": LOADER, "arguments": '{"family": "vault"}'}}]}]
    assert "vault_store" not in _names(narrow_for_turn(defs, user_text="do it"))
    assert "vault_store" in _names(narrow_for_turn(defs, user_text="do it", messages=history))


def test_an_intent_act_brings_its_family():
    defs = _registry().get_tool_definitions()
    assert "generate_pdf" in _names(narrow_for_turn(defs, user_text="go", acts=["document_generate"]))


def test_an_activated_skill_brings_the_families_it_names():
    defs = _registry().get_tool_definitions()
    history = [{"role": "tool", "name": "activate_skill", "tool_call_id": "c",
                "content": "Step 2: call generate_pptx with the outline."}]
    assert "generate_pptx" in _names(narrow_for_turn(defs, user_text="go on", messages=history))


def test_use_tools_answers_and_refuses_an_unknown_family():
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect

    answer = tool_offer.use_tools_answer("mail")
    assert "email_send" in answer and "next step" in answer
    with pytest.raises(RefusedBeforeEffect, match="no tool family"):
        tool_offer.use_tools_answer("teleport")


# ── the real graph: use_tools, then the family's tool ────────────────────


class _Scripted:
    """Asks for the Arabic tools, then converts a date, then answers."""

    def __init__(self) -> None:
        self.tools_seen: list[set[str]] = []

    async def chat(self, *, messages, tools=None, model=None, **kwargs):
        offered = _names(list(tools or []))
        self.tools_seen.append(offered)
        step = len(self.tools_seen)
        if step == 1:
            call = ToolCall(id="c1", name=LOADER, arguments={"family": "arabic_tools"})
        elif step == 2 and "hijri_convert" in offered:
            call = ToolCall(id="c2", name="hijri_convert", arguments={"date": "2026-12-11"})
        else:
            return LLMResponse(content="Done.", tool_calls=[], finish_reason="stop", model="stub",
                               usage={"total_tokens": 1}, cost_usd=0.0)
        return LLMResponse(content="", tool_calls=[call], finish_reason="tool_calls", model="stub",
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


@pytest.mark.parametrize("question", ["What can you do for me today?", "شنو تقدر تسوي لي اليوم؟"])
def test_the_real_graph_offers_a_loaded_family_on_the_next_step(monkeypatch, question):
    from kazma_core.agent.tool_registry import LocalToolRegistry

    registry = LocalToolRegistry(include_builtins=False)

    async def use_tools(family: str) -> str:
        """Offer a family."""
        return tool_offer.use_tools_answer(family)

    async def hijri_convert(date: str) -> str:
        """Convert a date."""
        return "1448-07-02"

    async def arabic_translate(text: str) -> str:
        """Translate."""
        return text

    for fn in (use_tools, hijri_convert, arabic_translate):
        registry.register_function(fn.__name__, fn, description=fn.__doc__ or "", category="test")
    llm = _Scripted()
    graph = _graph(monkeypatch, llm, registry)
    out = asyncio.run(graph.ainvoke({"messages": [{"role": "user", "content": question}], "iteration": 0},
                                    {"configurable": {"thread_id": f"offer-{len(question)}"},
                                     "recursion_limit": 40}))
    assert out["messages"][-1]["content"] == "Done."
    first, second = llm.tools_seen[0], llm.tools_seen[1]
    assert LOADER in first and "hijri_convert" not in first, "a plain question: the family is held back"
    assert {"hijri_convert", "arabic_translate"} <= second, "use_tools brought the family"
