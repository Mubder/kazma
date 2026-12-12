#!/usr/bin/env python3
"""Where a chat turn's fixed prompt goes: the first model call, measured.

The owner's live test of 2026-12-06 found a plain Arabic reply with no tool
cost 42,271 tokens, the fixed prompt about 40k of it. This drives ONE real
turn through the real supervisor graph -- the base prompt Kazma composes
(``agent_runner.compose_system_prompt`` over the shipped ``kazma.yaml``), the
built-in tool registry, every turn note the supervisor writes -- to a stub
model that records the call and answers. Nothing reaches a provider, the
embedder or the network; every store is in a temporary folder.

It prints, per question, the estimated tokens of the first call by part:

* the base prompt (the configured prompt, the short product block, the Agent
  Skills catalog when the call offers a skill tool, the daily note);
* each turn note by its kind (``turn_notes.TURN_NOTE_KINDS``; the offered
  families' guides are ``tool_guides``); the memory block's kinds are listed
  but owned by the memory lane;
* the tool schemas offered, by family (``agent.tool_offer``);
* the user's message.

Tokens are the product's own estimate (``summarizer._estimate_text_tokens``:
about 4 characters a token for Latin text, 2.5 for Arabic). A provider's
count differs a little; the proportions are what this is for.

Usage::

    python scripts/turn_prompt_tokens.py              # the four standard turns
    python scripts/turn_prompt_tokens.py --json       # machine-readable
    python scripts/turn_prompt_tokens.py --ask "..."  # one question of yours

The Agent Skills catalog is read from this machine's skill folders (read
only); ``--no-skills`` measures without it. ``tests/test_turn_prompt_budget.py``
holds the plain turns under a budget with the same harness.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]

#: The standard turns: a plain one in each language, a web read, a document.
STANDARD_TURNS: dict[str, str] = {
    "plain_en": "Thanks! Can you explain in two sentences what a budget is?",
    "plain_ar": "شكراً، ممكن تشرح لي بجملتين شنو هي الميزانية؟",
    "web_read": "What's the weather in Kuwait City right now? Check wttr.in",
    "document": ("In my uploaded document kazma-live-test-2026-12-06.md, what day and time "
                 "did the design meeting move to?"),
}

#: Turn-note kinds that are the memory block (owned by the memory lane).
MEMORY_KINDS = frozenset({"memory_recall", "memory_incomplete", "past_chats", "memory_changes"})


def _isolate(skills: bool) -> Path:
    """Point every store at a fresh temporary folder, before Kazma is imported."""
    root = Path(tempfile.mkdtemp(prefix="kazma-turn-tokens-"))
    for var, sub in (("KAZMA_DATA_DIR", "data"), ("KAZMA_USER_HOME", "home"),
                     ("KAZMA_WORKSPACE", "workspace"), ("KAZMA_WORKSPACE_HOME", "projects")):
        (root / sub).mkdir(parents=True, exist_ok=True)
        os.environ[var] = str(root / sub)
    if not skills:
        (root / "skills").mkdir(exist_ok=True)
        os.environ["KAZMA_SKILLS_HOME"] = str(root / "skills")
    os.environ["KAZMA_SELF_IMPROVEMENT"] = "0"
    os.environ["KAZMA_COMMITMENT_ENABLED"] = "0"
    return root


def tokens(text: str) -> int:
    """The product's own estimate of *text*'s tokens."""
    from kazma_core.summarizer import _estimate_text_tokens

    return int(_estimate_text_tokens(text or ""))


def _text(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return "".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
    return str(content or "")


def _base_parts(base: str) -> dict[str, int]:
    """The base prompt's parts: product knowledge, the skills catalog, the rest."""
    from kazma_core.agent_skills.catalog import CATALOG_SOURCE
    from kazma_core.safety.prompt_fence import fence_spans

    parts: dict[str, int] = {}
    rest = base
    pk_head = "## KAZMA PRODUCT KNOWLEDGE"
    opening = f'<kazma:data source="{CATALOG_SOURCE}"'
    for start, end, _b0, _b1 in reversed(fence_spans(rest)):
        if rest[start:].startswith(opening):
            parts["base: skills catalog"] = parts.get("base: skills catalog", 0) + tokens(rest[start:end])
            rest = rest[:start] + rest[end:]
    if pk_head in rest:
        start = rest.index(pk_head)
        # Product knowledge runs to the next top-level part (the language directive).
        end = rest.find("\n\nCRITICAL LANGUAGE RULE", start)
        end = len(rest) if end < 0 else end
        parts["base: product knowledge"] = tokens(rest[start:end])
        rest = rest[:start] + rest[end:]
    parts["base: prompt and rules"] = tokens(rest)
    return parts


def breakdown(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> dict[str, int]:
    """Estimated tokens of one model call by part (see the module docstring)."""
    from kazma_core.agent.tool_offer import family_of
    from kazma_core.turn_notes import IDENTITY_OPENINGS, note_kind, opens_with

    out: dict[str, int] = {}

    def add(key: str, n: int) -> None:
        out[key] = out.get(key, 0) + n

    for message in messages:
        role = message.get("role")
        text = _text(message)
        if role in ("system", "developer"):
            if opens_with(message, IDENTITY_OPENINGS[0]):
                for key, n in _base_parts(text).items():
                    add(key, n)
                continue
            kind = note_kind(message)
            if kind in MEMORY_KINDS:
                add(f"memory block: {kind}", tokens(text))
            elif kind:
                add(f"turn note: {kind}", tokens(text))
            elif opens_with(message, *IDENTITY_OPENINGS[1:]):
                add("identity: personality / about me", tokens(text))
            else:
                add("system: other", tokens(text))
        elif role == "user":
            add("user message", tokens(text))
        else:
            add(f"history: {role}", tokens(text) + tokens(json.dumps(message.get("tool_calls") or [])))
    for definition in tools or []:
        name = str((definition.get("function") or {}).get("name") or "")
        add(f"tools: {family_of(name) or 'core'}", tokens(json.dumps(definition, ensure_ascii=False)))
    return out


def totals(parts: dict[str, int]) -> dict[str, int]:
    """The parts summed into the groups the report leads with."""
    groups = {"base prompt": 0, "turn notes": 0, "memory block": 0, "tool schemas": 0, "other": 0}
    for key, n in parts.items():
        if key.startswith("base:"):
            groups["base prompt"] += n
        elif key.startswith("turn note:"):
            groups["turn notes"] += n
        elif key.startswith("memory block:"):
            groups["memory block"] += n
        elif key.startswith("tools:"):
            groups["tool schemas"] += n
        else:
            groups["other"] += n
    groups["total"] = sum(v for k, v in groups.items())
    return groups


class _Recorder:
    """A model that records the first call it is given and answers."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[dict[str, Any]], list[dict[str, Any]] | None]] = []

    async def chat(self, *, messages, tools=None, model=None, **kwargs):
        from kazma_core.llm_provider import LLMResponse

        self.calls.append(([dict(m) for m in messages], list(tools or []) or None))
        return LLMResponse(content="Done.", tool_calls=[], finish_reason="stop", model="stub",
                           usage={"total_tokens": 1}, cost_usd=0.0)


def shipped_base_prompt() -> str:
    """The base prompt a shipped install composes (``kazma.yaml``'s prompt)."""
    import yaml
    from kazma_core.agent_runner import compose_system_prompt

    configured = yaml.safe_load((REPO / "kazma.yaml").read_text(encoding="utf-8"))["system_prompt"]
    return compose_system_prompt(configured)


def first_call(question: str, *, patch: Any, system_prompt: str | None = None,
               registry: Any = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]] | None]:
    """The first model call of one real turn asking *question*.

    *patch* is a ``pytest.MonkeyPatch`` (the script makes its own): the live
    client resolves to the recorder, the embedder answers None.
    """
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.tool_registry import LocalToolRegistry
    from kazma_core.authority import create_authority
    from kazma_core.cost_breaker import create_cost_breaker
    from kazma_core.runtime import live_llm
    from kazma_core.tracing import KazmaTracer

    recorder = _Recorder()
    patch.setattr(live_llm, "resolve_live_client", lambda fallback, **kw: (recorder, None))
    patch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    patch.setattr("kazma_core.memory.vector_store_global.get_embedder", lambda: None)
    if "sentence_transformers" not in sys.modules:
        patch.setitem(sys.modules, "sentence_transformers", None)
    registry = registry or LocalToolRegistry(include_builtins=True)
    graph = build_supervisor_graph(
        llm=recorder, system_prompt=system_prompt if system_prompt is not None else shipped_base_prompt(),
        tool_definitions=registry.get_tool_definitions(), tool_executor=registry,
        cost_breaker=create_cost_breaker(), authority=create_authority(model="test", window=128000),
        tracer=KazmaTracer(backend="console"),
    )
    thread = f"turn-tokens-{abs(hash(question)) % 10**8}"
    asyncio.run(graph.ainvoke({"messages": [{"role": "user", "content": question}], "iteration": 0},
                              {"configurable": {"thread_id": thread}, "recursion_limit": 40}))
    if not recorder.calls:
        raise RuntimeError("the turn made no model call")
    return recorder.calls[0]


def _report(name: str, question: str, parts: dict[str, int]) -> str:
    groups = totals(parts)
    lines = [f"== {name}: {question}", f"   total (estimated): {groups['total']:,} tokens"]
    for key in ("base prompt", "turn notes", "memory block", "tool schemas", "other"):
        lines.append(f"   {key:<14} {groups[key]:>7,}")
    for key, n in sorted(parts.items(), key=lambda kv: -kv[1]):
        lines.append(f"      {key:<48} {n:>7,}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ask", action="append", default=[], help="a question of yours (repeatable)")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--no-skills", action="store_true", help="measure without the skills catalog")
    args = parser.parse_args(argv)
    # The report prints Arabic questions: a cp1252 console would raise.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    _isolate(skills=not args.no_skills)
    for pkg in ("kazma-core", "kazma-skills", "kazma-gateway", "kazma-ui"):
        sys.path.insert(0, str(REPO / pkg))
    from _pytest.monkeypatch import MonkeyPatch
    from kazma_core.agent.tool_offer import families_named

    turns = {f"ask_{i + 1}": q for i, q in enumerate(args.ask)} or STANDARD_TURNS
    results: dict[str, Any] = {}
    for name, question in turns.items():
        patch = MonkeyPatch()
        try:
            messages, tools = first_call(question, patch=patch)
        finally:
            patch.undo()
        parts = breakdown(messages, tools)
        results[name] = {"question": question, "parts": parts, "totals": totals(parts),
                         "tools_offered": len(tools or []),
                         "families_named": sorted(families_named(question))}
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for name, r in results.items():
            print(_report(name, r["question"], r["parts"]))
            print(f"   tools offered: {r['tools_offered']}; families the question names: "
                  f"{', '.join(r['families_named']) or 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
