"""A forget by text asks every time, whatever standing approval is on.

``memory_forget_mentions`` forgets every memory that holds the words, and a
forget is final (AGENTS.md section 15 I). It was a plain danger tool (the
recall fixes' review, 2026-12-02): a YOLO window, a task grant or the card's
own "allow for this chat" (a 30-minute tool grant) ran it with no card, and
with approvals turned off nothing stopped it. It is now an always-ask tool
(``safety.hitl.ALWAYS_HITL_TOOLS``): each of those still shows its card, the
card takes a one-time approval only, and with approvals off the call is
refused, never run. The swarm bus asks the same list. Each case has the
control: the list without it, where the call ran unasked.
"""

from __future__ import annotations

import pytest
from kazma_core.safety import hitl
from kazma_core.safety.hitl import (
    ALWAYS_HITL_TOOLS,
    approval_need_reason,
    reset_current_thread_id,
    set_current_thread_id,
)
from kazma_core.safety.hitl_grants import clear_grants, grant_tool, one_time_only
from kazma_core.safety.task_grants import clear_task_grant, grant_task
from kazma_core.safety.unasked import BY_TASK_GRANT, BY_TOOL_GRANT, BY_YOLO
from kazma_core.safety.yolo import disable_yolo, enable_yolo

TOOL = "memory_forget_mentions"
TID = "thr-forget-by-text"
HITL_ON = {"enabled": True}
HITL_OFF = {"enabled": False}
ADMIN = "web:admin:test"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("KAZMA_PRODUCTION", raising=False)
    monkeypatch.delenv("KAZMA_ALLOW_YOLO", raising=False)
    disable_yolo(TID)
    clear_grants(TID)
    clear_task_grant(TID)
    token = set_current_thread_id(TID)
    yield
    reset_current_thread_id(token)
    disable_yolo(TID)
    clear_grants(TID)
    clear_task_grant(TID)


def _old_list(monkeypatch):
    """The list before 2026-12-02: the negative control."""
    monkeypatch.setattr(hitl, "ALWAYS_HITL_TOOLS", ALWAYS_HITL_TOOLS - {TOOL})


def _standing(kind: str) -> None:
    if kind == "yolo":
        enable_yolo(TID, actor=ADMIN)
    else:
        grant_task(TID, actor=ADMIN)


def test_it_is_an_always_ask_tool():
    from kazma_core.product_knowledge import _always_ask_sentence
    from kazma_core.swarm.safety import _ALWAYS_HITL_FALLBACK

    assert TOOL in ALWAYS_HITL_TOOLS and TOOL in _ALWAYS_HITL_FALLBACK
    assert hitl.TOOL_TIERS[TOOL] == "danger"
    assert f"`{TOOL}`" in _always_ask_sentence()  # what Kazma says of itself


@pytest.mark.parametrize(("kind", "by"), [("yolo", BY_YOLO), ("task", BY_TASK_GRANT)])
def test_it_asks_under_each_standing_approval(kind, by):
    _standing(kind)
    assert approval_need_reason(TOOL, HITL_ON) == ("always_ask", None)
    assert approval_need_reason("memory_invalidate", HITL_ON) == ("", by)  # the approval is on


@pytest.mark.parametrize(("kind", "by"), [("yolo", BY_YOLO), ("task", BY_TASK_GRANT)])
def test_with_the_old_list_it_ran_unasked(kind, by, monkeypatch):
    _old_list(monkeypatch)
    _standing(kind)
    assert approval_need_reason(TOOL, HITL_ON) == ("", by)


def test_its_card_takes_a_one_time_approval_only(monkeypatch):
    """"Allow for this chat" is a tool grant: refused for it, so it asks again."""
    assert one_time_only([{"name": "memory_invalidate"}, {"name": TOOL}]) == [TOOL]
    refused = grant_tool(TID, TOOL, actor=ADMIN)
    assert refused["active"] is False and refused.get("error") == "one_time_only"
    assert approval_need_reason(TOOL, HITL_ON) == ("always_ask", None)
    _old_list(monkeypatch)  # control
    assert grant_tool(TID, TOOL, actor=ADMIN)["active"] is True
    assert approval_need_reason(TOOL, HITL_ON) == ("", BY_TOOL_GRANT)


def test_a_grant_made_before_does_not_skip_it(monkeypatch):
    """A chat grant made while it was a plain danger tool (within its 30
    minutes when this ships) is not read for it."""
    _old_list(monkeypatch)
    assert grant_tool(TID, TOOL, actor=ADMIN)["active"] is True
    monkeypatch.undo()
    assert TOOL in hitl.ALWAYS_HITL_TOOLS
    assert approval_need_reason(TOOL, HITL_ON) == ("always_ask", None)


def test_with_approvals_off_it_still_needs_a_card(monkeypatch):
    assert approval_need_reason(TOOL, HITL_OFF) == ("always_ask", None)
    _old_list(monkeypatch)  # control: off ran it
    assert approval_need_reason(TOOL, HITL_OFF) == ("", None)


def _bus_allows() -> bool:
    import asyncio

    from kazma_core.swarm.safety import SafetyMiddleware

    return asyncio.run(SafetyMiddleware(allow_headless_danger=False).check(TOOL))


def test_the_swarm_bus_asks_under_yolo(monkeypatch):
    enable_yolo(TID, actor=ADMIN)
    assert _bus_allows() is False  # no bus adapter: asked, so refused here
    _old_list(monkeypatch)
    assert _bus_allows() is True  # control: YOLO let it through


class _AskedError(Exception):
    pass


class _Exec:
    def __init__(self):
        self.ran: list[str] = []

    async def execute(self, name, args):
        self.ran.append(name)
        return {"content": "ok", "is_error": False}


class _Tracer:
    def trace_tool_execution(self, **kwargs):
        pass


def _state() -> dict:
    from kazma_core.agent.state import PendingToolCall

    return {
        "thread_id": TID,
        "messages": [{"role": "assistant", "content": "", "tool_calls": [{
            "id": "c1", "type": "function", "function": {"name": TOOL, "arguments": "{}"}}]}],
        "tool_calls_pending": [PendingToolCall(id="c1", name=TOOL, arguments={"text": "Omar"})],
        "tool_calls_done": [],
        "tool_results": {},
        "consecutive_tool_failures": 0,
    }


async def _run_worker(monkeypatch, hitl_config: dict) -> tuple[list[dict], list[str]]:
    import langgraph.types as lg_types
    from kazma_core.agent.graph_tool_worker import tool_worker_node

    cards: list[dict] = []

    def interrupt(payload):
        cards.append(payload)
        raise _AskedError

    monkeypatch.setattr(lg_types, "interrupt", interrupt)
    executor = _Exec()
    try:
        await tool_worker_node(_state(), tool_executor=executor, tracer=_Tracer(),
                               hitl_config=hitl_config)
    except _AskedError:
        pass
    return cards, executor.ran


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["yolo", "task"])
async def test_the_chat_graph_shows_its_card(kind, monkeypatch):
    _standing(kind)
    cards, ran = await _run_worker(monkeypatch, HITL_ON)
    assert ran == [] and len(cards) == 1
    assert cards[0]["always_ask"] is True and cards[0]["yolo_allowed"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["yolo", "task"])
async def test_with_the_old_list_the_chat_graph_ran_it(kind, monkeypatch):
    _old_list(monkeypatch)
    _standing(kind)
    cards, ran = await _run_worker(monkeypatch, HITL_ON)
    assert cards == [] and ran == [TOOL]


@pytest.mark.asyncio
async def test_with_approvals_off_the_chat_graph_refuses_it(monkeypatch):
    """Nothing can ask with approvals off: the call is refused, never run.
    The worker reads the live setting, so it is the one turned off here."""
    real = hitl.get_hitl_config
    monkeypatch.setattr(hitl, "get_hitl_config",
                        lambda raw=None: {**real(raw), "enabled": False, "yolo": False})
    cards, ran = await _run_worker(monkeypatch, HITL_OFF)
    assert cards == [] and ran == []
    _old_list(monkeypatch)  # control: off ran it
    cards, ran = await _run_worker(monkeypatch, HITL_OFF)
    assert cards == [] and ran == [TOOL]


def test_a_chat_app_card_says_it_asks_every_time():
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt
    from kazma_ui.i18n import t

    ASKS_EVERY_TIME = t("gateway.hitl.asks_every_time", "en")
    payload = {"tool": TOOL, "args": {"text": "Omar"}, "tools": [{"name": TOOL, "args": {}}],
               "interrupt_id": "gate-1", "card_lang": "en"}
    out = _build_approval_prompt(payload, "th-1", platform="telegram")
    buttons = [b["text"] for row in out["markup"]["inline_keyboard"] for b in row]
    assert out["text"].startswith("⚠️ Approval required")  # nothing is published
    assert ASKS_EVERY_TIME in out["text"]
    assert not any("task" in b.lower() for b in buttons), buttons
