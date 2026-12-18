"""An answered approval card decides the calls it showed (2026-12).

A resume runs the tool worker's step again from its start, and LangGraph
hands the person's answer to the step's next ``interrupt()``. The step
classified its calls again first: a standing approval made while the card
waited -- ``/yolo`` in that chat, an "allow this tool" answer, a grant for a
call the answer left out -- moved the call to the ones that run unasked,
``interrupt()`` was never reached, and the Deny (or the watchdog's expiry)
was never read: the call ran, and the record said "denied" / "timeout".

Every case runs a real supervisor graph with a scripted model and a stub
danger tool, and answers the card through the one resume builder every
decider uses (``commitment.resume.build_resume_command``, the live card's
payload and interrupt id), as the approve route, the watchdog and the chat
apps do. The negative control is the step without the binding. The gates
read the source: every resume of a security card is built from the card's
payload (so it names the card's calls), and every interrupt the step makes
before its approval card is counted (so the answer is read at its index).
"""

from __future__ import annotations

import ast
import asyncio
import textwrap
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
WORKER = REPO / "kazma-core" / "kazma_core" / "agent" / "graph_tool_worker.py"


class _Script:
    """A model that makes the planned calls, one step each, then answers."""

    def __init__(self, plan: list[list[tuple[str, dict]]]):
        self.plan = plan
        self.step = 0

    async def chat(self, messages=None, tools=None, model=None, *args, **kwargs):
        from kazma_core.llm_provider import LLMResponse, ToolCall

        if self.step < len(self.plan):
            calls = self.plan[self.step]
            self.step += 1
            return LLMResponse(
                content="", finish_reason="tool_calls", model="stub", usage={"total_tokens": 1}, cost_usd=0.0,
                tool_calls=[ToolCall(id=f"call-{self.step}-{i}", name=n, arguments=a)
                            for i, (n, a) in enumerate(calls)])
        return LLMResponse(content="Done.", tool_calls=[], finish_reason="stop", model="stub",
                           usage={"total_tokens": 1}, cost_usd=0.0)


@pytest.fixture()
def world(monkeypatch):
    """Two stub danger tools that record each run, the gate on, nothing
    standing on the test's threads before or after."""
    from kazma_core.config_store import get_config_store
    from kazma_core.safety import hitl
    from kazma_core.safety.hitl_grants import clear_grants
    from kazma_core.safety.yolo import disable_yolo

    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch, llm=False)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    for name in ("wipe_probe", "send_probe"):
        monkeypatch.setitem(hitl.TOOL_TIERS, name, "danger")
    store = get_config_store()
    store.set("safety.hitl_enabled", True, category="safety")
    threads: list[str] = []
    ran: list[str] = []

    def thread(name: str) -> str:
        threads.append(name)
        disable_yolo(name)
        clear_grants(name)
        return name

    yield type("World", (), {"ran": ran, "thread": staticmethod(thread)})
    store.delete("safety.hitl_enabled")
    for name in threads:
        disable_yolo(name)
        clear_grants(name)


def _graph(script: _Script, ran: list[str]):
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.tool_registry import LocalToolRegistry
    from kazma_core.authority import create_authority
    from kazma_core.cost_breaker import create_cost_breaker
    from kazma_core.safety import hitl
    from kazma_core.tracing import KazmaTracer
    from langgraph.checkpoint.memory import InMemorySaver

    async def wipe_probe(path: str = "") -> str:
        ran.append(f"wipe_probe:{path}")
        return "wiped"

    async def send_probe(to: str = "") -> str:
        ran.append(f"send_probe:{to}")
        return "sent"

    registry = LocalToolRegistry(include_builtins=False)
    registry.register_function("wipe_probe", wipe_probe, description="Delete a folder")
    registry.register_function("send_probe", send_probe, description="Send a note")
    return build_supervisor_graph(
        llm=script, system_prompt="base", tool_definitions=registry.get_tool_definitions(),
        tool_executor=registry, cost_breaker=create_cost_breaker(),
        authority=create_authority(model="test", window=128000), tracer=KazmaTracer(backend="console"),
        checkpointer=InMemorySaver(), hitl_config=hitl.get_hitl_config({}),
    )


def _config(thread: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread, "checkpoint_ns": ""}}


async def _turn(graph, thread: str, text: str = "clean the cache folder") -> Any:
    from kazma_core.agent.state import initial_supervisor_state

    state = {**initial_supervisor_state(thread_id=thread, max_iterations=15),
             "messages": [{"role": "user", "content": text}]}
    await graph.ainvoke(state, _config(thread))
    return await graph.aget_state(_config(thread))


async def _card(graph, thread: str) -> tuple[dict[str, Any], str]:
    from kazma_core.safety.commitment.resume import pending_interrupt

    payload, iid = await pending_interrupt(graph, _config(thread))
    assert payload is not None and iid, "the turn paused at a card"
    return payload, iid


async def _answer(graph, thread: str, *, approved: bool, **kw: Any) -> Any:
    """Answer the live card the way every decider does."""
    from kazma_core.safety.commitment.resume import build_resume_command

    payload, iid = await _card(graph, thread)
    cmd = build_resume_command(payload, approved=approved, interrupt_id=iid, **kw)
    await graph.ainvoke(cmd, _config(thread))
    return await graph.aget_state(_config(thread))


def _tool_text(snap: Any, call_name: str) -> str:
    """What the step answered for the call of *call_name*."""
    for result in (snap.values.get("tool_results") or {}).values():
        if isinstance(result, dict) and result.get("name") == call_name:
            return str(result.get("content") or "")
    return ""


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


# ── a Deny or an expiry holds whatever arrived while the card waited ─────


def _yolo(thread: str) -> None:
    from kazma_core.safety.yolo import enable_yolo

    enable_yolo(thread, actor="web:test", force=True)


def _tool_grant(thread: str, tool: str = "wipe_probe") -> None:
    from kazma_core.safety.hitl_grants import grant_tool

    assert grant_tool(thread, tool, actor="web:test")["active"]


@pytest.mark.parametrize("standing", ["yolo", "tool_grant"])
@pytest.mark.parametrize("answer", ["deny", "expiry"])
def test_a_deny_or_expiry_holds_over_a_standing_approval_made_while_it_waited(world, standing, answer):
    thread = world.thread(f"t-bind-{standing}-{answer}")
    graph = _graph(_Script([[("wipe_probe", {"path": "~/cache"})]]), world.ran)
    _run(_turn(graph, thread))
    assert world.ran == [], "the card is raised before the call"
    (_yolo if standing == "yolo" else _tool_grant)(thread)
    extra = {"extra": {"timed_out": True}} if answer == "expiry" else {}
    snap = _run(_answer(graph, thread, approved=False, **extra))
    assert world.ran == [], f"the {answer} held: the call never ran"
    said = _tool_text(snap, "wipe_probe")
    assert ("expired" in said) if answer == "expiry" else ("denied" in said), said


def test_an_answer_that_names_no_calls_binds_the_calls_the_floor_cards(world):
    """A resume built by hand (no ``calls``): the floor decides the card."""
    from langgraph.types import Command

    thread = world.thread("t-bind-unkeyed")
    graph = _graph(_Script([[("wipe_probe", {"path": "~/cache"})]]), world.ran)
    _run(_turn(graph, thread))
    _yolo(thread)
    _run(graph.ainvoke(Command(resume={"approved": False}), _config(thread)))
    assert world.ran == []


def test_control_the_step_without_the_binding_runs_the_denied_call(world, monkeypatch):
    """The step as it was: classified again on resume, the answer unread."""
    from kazma_core.agent import graph_tool_worker

    monkeypatch.setattr(graph_tool_worker, "_card_answer", lambda asked: None)
    thread = world.thread("t-bind-control")
    graph = _graph(_Script([[("wipe_probe", {"path": "~/cache"})]]), world.ran)
    _run(_turn(graph, thread))
    _yolo(thread)
    _run(_answer(graph, thread, approved=False))
    assert world.ran == ["wipe_probe:~/cache"], "the control reproduces the denied call running"


def test_an_approve_still_runs_and_yolo_before_the_turn_still_skips_the_card(world):
    thread = world.thread("t-bind-approve")
    graph = _graph(_Script([[("wipe_probe", {"path": "~/a"})]]), world.ran)
    _run(_turn(graph, thread))
    _yolo(thread)
    _run(_answer(graph, thread, approved=True))
    assert world.ran == ["wipe_probe:~/a"]

    world.ran.clear()
    later = world.thread("t-bind-yolo-first")
    _yolo(later)
    graph = _graph(_Script([[("wipe_probe", {"path": "~/b"})]]), world.ran)
    snap = _run(_turn(graph, later))
    assert not snap.next, "no card under a window opened before the call"
    assert world.ran == ["wipe_probe:~/b"]


# ── the answer covers the card's calls and no other ──────────────────────


def test_a_call_the_answer_left_out_stays_out_though_its_tool_was_granted(world):
    """Approve one call of two with "allow this tool": the old route granted
    both tools, and the left-out call ran under its grant."""
    thread = world.thread("t-bind-left-out")
    graph = _graph(_Script([[("wipe_probe", {"path": "~/a"}), ("send_probe", {"to": "x"})]]), world.ran)
    _run(_turn(graph, thread))
    payload, _iid = _run(_card(graph, thread))
    assert [t["name"] for t in payload["tools"]] == ["wipe_probe", "send_probe"]
    wipe_id = payload["tools"][0]["id"]
    _tool_grant(thread, "wipe_probe")
    _tool_grant(thread, "send_probe")  # what the old route also granted
    _run(_answer(graph, thread, approved=True, scope="tool", approved_ids=[wipe_id]))
    assert world.ran == ["wipe_probe:~/a"], world.ran


def test_a_call_that_asks_now_but_was_not_on_the_card_is_not_approved(world):
    """A call a grant let skip the card when it was shown; the grant ends
    while it waits. The Approve of the card is no answer about that call."""
    from kazma_core.safety.hitl_grants import clear_grants

    thread = world.thread("t-bind-not-on-card")
    _tool_grant(thread, "send_probe")
    graph = _graph(_Script([[("wipe_probe", {"path": "~/a"}), ("send_probe", {"to": "x"})]]), world.ran)
    _run(_turn(graph, thread))
    payload, _iid = _run(_card(graph, thread))
    assert [t["name"] for t in payload["tools"]] == ["wipe_probe"], "the grant kept send_probe off the card"
    clear_grants(thread)
    snap = _run(_answer(graph, thread, approved=True))
    assert world.ran == ["wipe_probe:~/a"], world.ran
    assert "not on the approval card" in _tool_text(snap, "send_probe")


# ── gates: read from the source ──────────────────────────────────────────


def _resume_builders(sources: dict[str, str]) -> list[str]:
    """``file:line`` of each security resume built without a card payload
    (``build_resume_command`` with no positional payload, or ``None``)."""
    bad: list[str] = []
    for name, text in sources.items():
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if called != "build_resume_command":
                continue
            if any(kw.arg == "action" for kw in node.keywords):
                continue  # a hard steer: no card
            first = node.args[0] if node.args else None
            if first is None or (isinstance(first, ast.Constant) and first.value is None):
                bad.append(f"{name}:{node.lineno}")
    return bad


def _product_sources() -> dict[str, str]:
    out: dict[str, str] = {}
    for root in REPO.glob("kazma-*/kazma_*"):
        for path in root.rglob("*.py"):
            if "tests" in path.parts or "_tests" in path.name:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if "build_resume_command" in text:
                out[path.relative_to(REPO).as_posix()] = text
    return out


def test_every_security_resume_is_built_from_the_cards_payload():
    sources = _product_sources()
    assert len(sources) >= 5, sorted(sources)  # route, watchdog, gateway, supersede, ask
    assert _resume_builders(sources) == []


def test_control_a_resume_built_without_its_card_is_caught():
    planted = {"planted.py": "def deny(cmd):\n    return build_resume_command(None, approved=False)\n"}
    assert _resume_builders(planted) == ["planted.py:2"]
    planted = {"planted.py": "def deny():\n    return build_resume_command(approved=False)\n"}
    assert _resume_builders(planted) == ["planted.py:2"]


def test_the_resume_names_the_cards_calls_and_none_it_did_not_show():
    from kazma_core.safety.commitment.resume import build_resume_command

    card = {"type": "hitl_approval", "kind": "security", "tool": "2 tools",
            "tools": [{"id": "c1", "name": "wipe_probe"}, {"id": "c2", "name": "send_probe"}]}
    assert build_resume_command(card, approved=False).resume["calls"] == ["c1", "c2"]
    # A card whose calls carry no id names none: the floor decides.
    card["tools"][1]["id"] = ""
    assert "calls" not in build_resume_command(card, approved=True).resume
    # Never from the caller's extras.
    sneaky = build_resume_command({**card, "tools": [{"id": "c1", "name": "wipe_probe"}]}, approved=True,
                                  extra={"calls": ["c9"]})
    assert sneaky.resume["calls"] == ["c1"]


def _is_interrupt(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "interrupt"


def _counts(stmt: ast.AST) -> bool:
    """The statement counts an interrupt: ``asked[0] += 1`` in it."""
    return any(isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Subscript)
               and getattr(n.target.value, "id", "") == "asked" for n in ast.walk(stmt))


_COMPOUND = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith)


def _uncounted_interrupts(source: str) -> list[str]:
    """Interrupts a function of the worker makes before the approval card
    without counting them: in ``_commitment_resolve_gate`` each
    ``interrupt(...)`` must follow an ``asked[0] += 1`` in its own block;
    any other function calling ``interrupt`` must be ``tool_worker_node``
    (the approval card itself, and the asks after it)."""
    bad: list[str] = []
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or fn.name == "tool_worker_node":
            continue
        if not any(_is_interrupt(n) for n in ast.walk(fn)):
            continue
        if fn.name != "_commitment_resolve_gate":
            bad.append(f"{fn.name}: an interrupt nobody counts")
            continue
        for block in ast.walk(fn):
            for field in ("body", "orelse", "finalbody"):
                stmts = getattr(block, field, None)
                if not isinstance(stmts, list):
                    continue
                for i, stmt in enumerate(stmts):
                    if isinstance(stmt, _COMPOUND) or not any(_is_interrupt(n) for n in ast.walk(stmt)):
                        continue  # a nested block is judged on its own
                    if not any(_counts(s) for s in stmts[:i]):
                        bad.append(f"{fn.name}:{stmt.lineno} not counted")
    return bad


def test_every_interrupt_before_the_card_is_counted():
    assert _uncounted_interrupts(WORKER.read_text(encoding="utf-8")) == []


def test_control_an_uncounted_interrupt_is_caught():
    source = WORKER.read_text(encoding="utf-8")
    counted = "            if asked is not None:\n                asked[0] += 1\n            _sem_choice = interrupt("
    assert counted in source
    assert _uncounted_interrupts(source.replace(counted, "            _sem_choice = interrupt(")) != []
    planted = source + textwrap.dedent("""

        def _another_gate(state):
            from langgraph.types import interrupt
            return interrupt({"type": "hitl_approval"})
    """)
    assert any("_another_gate" in b for b in _uncounted_interrupts(planted))


def test_the_answer_is_read_where_the_step_classifies():
    """The step reads the waiting answer before it classifies its calls, and
    the YOLO re-check never answers an answered card."""
    source = WORKER.read_text(encoding="utf-8")
    node = source[source.index("async def tool_worker_node("):]
    assert node.index("_card_answer(") < node.index("approval_need_reason(")
    assert "and _answer is None" in node[node.index("yolo_holds"):][:400]
