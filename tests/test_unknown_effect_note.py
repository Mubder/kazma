"""A mutating tool whose effects are unknown ends the turn.

The note is one function. A gate reads the product source and fails if any
other function writes "must not be repeated". The negative control is a
synthetic snippet, not a change to the gate. The turn stops on the warning:
a later mutating call is not sent.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_PREFIXES = (
    "kazma-core/",
    "kazma-gateway/",
    "kazma-ui/",
    "kazma-skills/",
    "kazma-cli/",
    "kazma-tui/",
)
_PHRASE = "must not be repeated"


def _docstrings(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if not body or not isinstance(body[0], ast.Expr):
            continue
        value = body[0].value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            found.add(id(value))
    return found


def note_writers(tree: ast.AST) -> list[str]:
    """Functions whose code (not a docstring) contains the unknown-effect phrase."""
    docs = _docstrings(tree)
    hits: list[str] = []

    def walk(node: ast.AST, stack: list[str]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            stack = [*stack, node.name]
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and _PHRASE in node.value
            and id(node) not in docs
        ):
            hits.append(stack[-1] if stack else "<module>")
        for child in ast.iter_child_nodes(node):
            walk(child, stack)

    walk(tree, [])
    return hits


def test_the_note_ends_the_turn_on_the_warning():
    from kazma_core.agent.effect_journal import tool_safe_reason, unknown_effect_note
    from kazma_core.errors import described_error

    text = unknown_effect_note("reported")
    assert "effects are unknown" in text
    assert "must not be repeated" in text
    # Shown to the user as the turn's warning. It does not tell the model to go on.
    assert "read-only way" not in text
    assert "what was found" not in text
    assert "what is missing" not in text

    info = described_error(
        "Error: the page's security policy blocked the request",
        RuntimeError("C:\\secret\\planted-trace"),
    )
    reason = tool_safe_reason({"content": info, "safe_error": info})
    assert reason is not None
    assert "security policy" in reason
    assert "planted-trace" not in reason
    noted = unknown_effect_note("reported", reason=reason)
    assert "Reason:" in noted and "security policy" in noted
    assert "planted-trace" not in noted
    # A plain failure string is the exception's text. It is not a reason.
    assert tool_safe_reason({"content": "Error: Tool failed: planted-trace"}) is None


def test_only_unknown_effect_note_writes_the_phrase():
    sample = ast.parse(
        'def documented():\n'
        '    """this call must not be repeated"""\n'
        '    return 1\n'
        'def other():\n'
        '    return "this call must not be repeated"\n'
    )
    assert note_writers(sample) == ["other"]

    raw = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
    offenders: list[str] = []
    found = False
    for name in raw.decode().split("\0"):
        if not name.endswith(".py") or not name.startswith(_PREFIXES):
            continue
        tree = ast.parse((ROOT / name).read_text(encoding="utf-8"), filename=name)
        for fn in note_writers(tree):
            found = True
            if fn != "unknown_effect_note":
                offenders.append(name + ":" + fn)
    assert found, "the note's phrase is gone from the product, so the gate sees nothing"
    assert offenders == []


class Scripted:
    """The first call saves. A later call would mutate again. The turn must not ask."""

    def __init__(self) -> None:
        self.calls = 0

    async def chat(self, *, messages, tools=None, model=None, **kwargs):
        from kazma_core.llm_provider import LLMResponse, ToolCall

        self.calls += 1
        tool_msgs = [
            m for m in messages
            if isinstance(m, dict) and m.get("role") == "tool"
        ]
        if not tool_msgs:
            return LLMResponse(
                content="",
                tool_calls=[ToolCall(id="c1", name="save_note", arguments={"text": "hello"})],
                finish_reason="tool_calls",
                model="stub",
                usage={"total_tokens": 1},
                cost_usd=0.0,
            )
        return LLMResponse(
            content="",
            tool_calls=[ToolCall(id="c2", name="save_other", arguments={"text": "again"})],
            finish_reason="tool_calls",
            model="stub",
            usage={"total_tokens": 1},
            cost_usd=0.0,
        )


@pytest.mark.asyncio
async def test_an_unknown_effect_ends_the_turn_and_the_follow_up_does_not_run(monkeypatch):
    """A mutating failure ends the turn. The scripted follow-up is never sent."""
    import aiosqlite
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.state import initial_supervisor_state
    from kazma_core.agent.tool_registry import LocalToolRegistry
    from kazma_core.authority import create_authority
    from kazma_core.cost_breaker import create_cost_breaker
    from kazma_core.errors import described_error
    from kazma_core.tracing import KazmaTracer
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    from tests._no_models import finish_turn_memory, keep_models_out

    keep_models_out(monkeypatch, llm=False)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    monkeypatch.delenv("KAZMA_VERBOSE_ERRORS", raising=False)
    saves: list[str] = []
    others: list[str] = []
    registry = LocalToolRegistry(include_builtins=False)

    @registry.register(description="Save a note")
    async def save_note(text: str = "") -> str:
        saves.append(text)
        return described_error(
            "Error: the page's security policy blocked the request",
            RuntimeError("C:\\secret\\planted-trace"),
        )

    @registry.register(description="Save another note")
    async def save_other(text: str = "") -> str:
        others.append(text)
        return "Saved the other note."

    script = Scripted()
    thread = "unknown-effect-ends"
    conn = await aiosqlite.connect(":memory:")
    try:
        saver = AsyncSqliteSaver(conn)
        await saver.setup()
        graph = build_supervisor_graph(
            llm=script,
            system_prompt="You are a test agent.",
            tool_definitions=registry.get_tool_definitions(),
            tool_executor=registry,
            cost_breaker=create_cost_breaker(),
            authority=create_authority(model="test", window=128000),
            tracer=KazmaTracer(backend="console"),
            checkpointer=saver,
            hitl_config=None,
        )
        state = initial_supervisor_state(thread_id=thread)
        state["messages"] = [{"role": "user", "content": "save this, then save another"}]
        final = await graph.ainvoke(state, {"configurable": {"thread_id": thread}})
    finally:
        await conn.close()
        finish_turn_memory()

    assert final.get("turn_failed") is True
    assert saves == ["hello"]
    assert others == []
    assert script.calls == 1
    answer = str(final["messages"][-1].get("content") or "")
    # The person is answered plainly (agent.unknown_outcome, 2026-12): the
    # tool's own safe reason, never the exception's text; the record keeps
    # the note, which says the call must not be repeated.
    from kazma_ui.i18n import t

    assert "save_note" in answer and t("task.unknown_outcome.unknown", "en") in answer, answer
    assert "security policy" in answer
    assert "planted-trace" not in answer
    assert "Saved the other note" not in answer
    assert "read-only way" not in answer
    record = " ".join(str(m.get("content") or "") for m in final["messages"] if m.get("role") == "tool")
    assert "effects are unknown" in record and "must not be repeated" in record
    assert "Reason:" in record and "planted-trace" not in record
