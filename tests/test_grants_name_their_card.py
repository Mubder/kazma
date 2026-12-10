"""A standing approval needs a card that asked about a tool (2026-12).

``hitl_grants.tools_to_grant`` granted the tool a request named when the
card listed none -- "nothing known about the question: the named tool".
A scheduling question (``semantic_clarify`` / ``semantic_confirm``) lists
none, and it is a live card: its answerer could send ``scope: "tool"`` with
any tool and get a grant for the chat, around ``KAZMA_ALLOW_YOLO=0`` (the
missing hop, proven here through the real approve route). Now a card that
asked about no tool grants nothing, the approve route answers a scheduling
card "once", and a chat app's "approve for task" on one is refused (EN/AR).
"Allow this tool" grants only the tools of the calls the answer approved
(``approved_ids``): a call the person left out got its grant with the rest.
The gate reads every function that writes a grant from a card's answer.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from kazma_core.spaces.scope import bind_scope
from kazma_ui.i18n import t

import tests.test_approvals_reach_the_asker as asker_world
from tests._source_segment import source_segment
from tests.test_approvals_reach_the_asker import _as, _state, chat_paused, team  # noqa: F401 -- team is the fixture
from tests.test_no_card_no_approve import _typed

REPO = Path(__file__).resolve().parents[1]
_SECURITY_CARD = asker_world._card  # the shared world's own card


def _scheduling_card(space: str, asker: str, tool: str = "schedule_task") -> dict[str, Any]:
    """The card the commitment gate raises (graph_tool_worker): a question,
    its options, no tool list."""
    from kazma_core.agent.graph_tool_worker import _whose_card

    card: dict[str, Any] = {
        "type": "hitl_approval", "kind": "semantic_clarify", "message": "When?",
        "items": [{"tool_call_id": "c1", "tool": tool, "commitment_id": "", "question": "When?",
                   "options": [{"id": "morning", "label": "9:00"}, {"id": "cancel", "label": "Cancel"}]}],
    }
    with bind_scope(space, asker):
        card.update(_whose_card([tool]))
    return card


def _two_call_card(space: str, asker: str, tool: str = "file_write") -> dict[str, Any]:
    card = _SECURITY_CARD(space, asker, tool)
    card.update(tool="2 tools", tools=[{"id": "c1", "name": "file_write", "args": {}},
                                       {"id": "c2", "name": "http_request", "args": {}}])
    return card


@pytest.fixture
def card_shape(monkeypatch):
    """Pause the shared world's chat at another card shape."""

    def use(maker: Any) -> None:
        monkeypatch.setattr(asker_world, "_card", maker)

    return use


def _granted(team: Any, thread: str, tool: str) -> bool:
    from kazma_core.safety.hitl_grants import has_tool_grant

    with bind_scope(team.space, team.accounts["reem"]):
        return has_tool_grant(thread, tool)


def _clear(team: Any, thread: str) -> None:
    from kazma_core.safety.hitl_grants import clear_grants
    from kazma_core.safety.yolo import disable_yolo

    with bind_scope(team.space, team.accounts["reem"]):
        clear_grants(thread, actor="test")
        disable_yolo(thread, actor="test")


# ── the approve route ────────────────────────────────────────────────────


@pytest.mark.real_features
def test_a_scheduling_cards_answer_grants_no_tool_it_names(team, card_shape) -> None:
    card_shape(_scheduling_card)
    with chat_paused(team) as world:
        try:
            got = world.client.post(f"/api/approve/{world.thread}", headers=_as(team, "reem"), json={
                "action": "approve", "interrupt_id": world.gate, "scope": "tool", "tool": "shell_exec"})
            assert got.status_code == 200, got.text
            assert _state(world.gates, world.gate) != "pending", "the question was answered"
            assert not _granted(team, world.thread, "shell_exec"), "no grant from a card that asked about no tool"
        finally:
            _clear(team, world.thread)


@pytest.mark.real_features
def test_a_scheduling_cards_answer_opens_no_window(team, card_shape) -> None:
    from kazma_core.safety.yolo import is_yolo_active

    card_shape(_scheduling_card)
    with chat_paused(team) as world:
        try:
            got = world.client.post(f"/api/approve/{world.thread}", headers=_as(team, "reem"), json={
                "action": "approve", "interrupt_id": world.gate, "scope": "yolo"})
            assert got.status_code == 200, got.text
            with bind_scope(team.space, team.accounts["reem"]):
                assert not is_yolo_active(world.thread)
        finally:
            _clear(team, world.thread)


@pytest.mark.real_features
def test_allow_this_tool_grants_only_the_calls_approved(team, card_shape) -> None:
    card_shape(_two_call_card)
    with chat_paused(team) as world:
        try:
            got = world.client.post(f"/api/approve/{world.thread}", headers=_as(team, "reem"), json={
                "action": "approve", "interrupt_id": world.gate, "scope": "tool", "approved_ids": ["c1"]})
            assert got.status_code == 200, got.text
            assert _granted(team, world.thread, "file_write")
            assert not _granted(team, world.thread, "http_request"), "the call left out gets no grant"
        finally:
            _clear(team, world.thread)


def test_control_the_old_selection_granted_the_named_tool() -> None:
    """``tools_to_grant`` before 2026-12: a card with no tools granted the
    tool the request named."""

    def old(pending_tools: Any, pending_tool_name: str = "", explicit: str = "") -> list[str]:
        asked = [str(x["name"]) for x in pending_tools or [] if isinstance(x, dict) and x.get("name")]
        if not asked and pending_tool_name and " tools" not in pending_tool_name:
            asked.append(pending_tool_name)
        chosen = list(asked)
        if explicit and " tools" not in explicit and (not asked or explicit in asked):
            chosen.append(explicit)
        return list(dict.fromkeys(chosen))

    from kazma_core.safety.hitl_grants import tools_to_grant

    assert old([], "", "shell_exec") == ["shell_exec"]
    assert tools_to_grant([], "", "shell_exec") == []
    two = [{"id": "c1", "name": "file_write"}, {"id": "c2", "name": "http_request"}]
    assert old(two, "2 tools") == ["file_write", "http_request"]
    assert tools_to_grant(two, "2 tools", "", ["c1"]) == ["file_write"]
    assert tools_to_grant(two, "2 tools") == ["file_write", "http_request"]


# ── a chat app ───────────────────────────────────────────────────────────


def _semantic(lang: str) -> dict[str, Any]:
    return {"type": "hitl_approval", "kind": "semantic_clarify", "interrupt_id": "gate-1", "card_lang": lang,
            "items": [{"tool_call_id": "c1", "tool": "schedule_task", "question": "When?",
                       "options": [{"id": "morning", "label": "9:00"}, {"id": "cancel", "label": "Cancel"}]}]}


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_task_approval_on_a_question_about_no_tool_is_refused(monkeypatch, lang) -> None:
    from kazma_core.safety.task_grants import clear_task_grant, has_task_grant

    clear_task_grant("thread")
    said, recorder = _typed(monkeypatch, "/hitl approve_task thread~gate-1", _semantic(lang))
    assert said == [t("gateway.hitl.no_tool_to_grant", lang)], said
    recorder.assert_not_awaited()
    assert not has_task_grant("thread")


def test_control_a_task_approval_on_a_tool_card_still_grants(monkeypatch) -> None:
    from kazma_core.safety.task_grants import clear_task_grant, has_task_grant

    card = {"type": "hitl_approval", "kind": "security", "tool": "file_write", "args": {"path": "a"},
            "tools": [{"id": "c1", "name": "file_write", "args": {"path": "a"}}], "interrupt_id": "gate-1",
            "card_lang": "en"}
    clear_task_grant("thread")
    try:
        _said, recorder = _typed(monkeypatch, "/hitl approve_task thread~gate-1", card)
        recorder.assert_awaited()
        assert has_task_grant("thread")
    finally:
        clear_task_grant("thread")


# ── gate: every grant written from a card's answer asks what it asked ────

#: Functions that write a standing approval from a card's answer.
GRANTERS = {"grant_tool", "grant_task", "try_enable_yolo"}

#: Granters that ask elsewhere, with the function that asks ``tools_to_grant``
#: before them.
ASKED_BEFORE = {
    "kazma-gateway/kazma_gateway/agent_handler/hitl.py:_handle_hitl_resume_here": "_chat_approval_stopped",
}


def _granting_functions(sources: dict[str, str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for name, text in sources.items():
        tree = ast.parse(text)
        fns = [f for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            called = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if called == "to_thread" and node.args:
                called = getattr(node.args[0], "attr", getattr(node.args[0], "id", ""))
            if called not in GRANTERS:
                continue
            around = [f for f in fns if f.lineno <= node.lineno <= (f.end_lineno or f.lineno)]
            if around:
                inner = max(around, key=lambda f: f.lineno)
                if inner.name not in GRANTERS:
                    found[f"{name}:{inner.name}"] = source_segment(text, inner) or ""
    return found


def _unasked(sources: dict[str, str]) -> list[str]:
    bad = []
    for key, body in _granting_functions(sources).items():
        if "tools_to_grant(" in body:
            continue
        asker = ASKED_BEFORE.get(key)
        file = sources.get(key.split(":")[0], "")
        if asker and f"{asker}(" in body and f"def {asker}(" in file:
            asking = file[file.index(f"def {asker}("):]
            if "tools_to_grant(" in asking[: asking.find("\ndef ", 1) if "\ndef " in asking[1:] else None]:
                continue
        bad.append(key)
    return bad


def _sources() -> dict[str, str]:
    out: dict[str, str] = {}
    for root in REPO.glob("kazma-*/kazma_*"):
        for path in root.rglob("*.py"):
            if "tests" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if any(g in text for g in GRANTERS):
                out[path.relative_to(REPO).as_posix()] = text
    return out


def test_every_grant_from_a_card_asks_what_the_card_asked_about() -> None:
    sources = _sources()
    found = _granting_functions(sources)
    assert {"kazma-ui/kazma_ui/routes_direct/misc.py:_apply_scope_grants",
            "kazma-core/kazma_core/cli/ask.py:_grant_asked_tools"} <= set(found), sorted(found)
    assert _unasked(sources) == []


def test_control_a_planted_grant_that_asks_nothing_is_caught() -> None:
    planted = {"kazma-ui/kazma_ui/planted.py": (
        "def answer(thread, body):\n"
        "    grant_tool(thread, body['tool'], actor='web')\n")}
    assert _unasked(planted) == ["kazma-ui/kazma_ui/planted.py:answer"]
