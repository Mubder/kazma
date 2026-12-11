"""No id, no approve (2026-12).

An Approve that named no card answered whatever card was live: the web
route reached the live interrupt for "legacy" clients, and a chat app's
typed ``/hitl approve <thread>`` did the same. A retry -- a TUI's second
press, a script, a 200 that never arrived -- approved the NEXT card, one
nobody had read. Now an Approve must name its card: the web route answers
409 ``names_no_card`` before anything is claimed, a chat app is told to
name it; a Deny may still name none (it runs nothing). Words in English and
Arabic. The gate reads every function that records a decision and drives it.
"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from kazma_ui.i18n import t

from tests._source_segment import source_segment
from tests.test_approvals_reach_the_asker import _as, _state, chat_paused, team  # noqa: F401 -- team is the fixture

REPO = Path(__file__).resolve().parents[1]


# ── the web route ────────────────────────────────────────────────────────


def _post(world: Any, team: Any, body: dict[str, Any]) -> Any:
    return world.client.post(f"/api/approve/{world.thread}", json=body, headers=_as(team, "reem"))


@pytest.mark.real_features
@pytest.mark.parametrize("lang", ["en", "ar"])
def test_an_approve_naming_no_card_is_refused_and_the_card_waits(team, monkeypatch, lang) -> None:
    import kazma_ui.i18n as i18n

    # The page's language, as the route asks it (a request language another
    # test left in the context must not decide it).
    monkeypatch.setattr(i18n, "current_language", lambda: lang)
    with chat_paused(team) as world:
        got = _post(world, team, {"action": "approve", "scope": "once"})
        assert got.status_code == 409, got.text
        assert got.json()["reason"] == "names_no_card"
        assert got.json()["error"] == t("chat.approve_names_no_card", lang)
        assert _state(world.gates, world.gate) == "pending", "nothing was claimed"
        assert world.resumed == [], "nothing was resumed"
        # Named, the same answer is taken.
        named = _post(world, team, {"action": "approve", "scope": "once", "interrupt_id": world.gate})
        assert named.status_code == 200, named.text
        assert _state(world.gates, world.gate) != "pending"


@pytest.mark.real_features
def test_a_deny_may_name_no_card(team) -> None:
    with chat_paused(team) as world:
        got = _post(world, team, {"action": "deny"})
        assert got.status_code == 200, got.text
        assert _state(world.gates, world.gate) != "pending"


# ── an MCP server's sampling request ─────────────────────────────────────


@pytest.mark.real_features
def test_a_sampling_approve_names_its_request(team, monkeypatch) -> None:
    """A sampling request waits on the thread; an Approve naming none is
    refused, one naming another request answers nothing, and its own name
    answers it. A Deny may name none."""
    from tests.test_approvals_review_fixes import _Sampling, _sampling_card

    with chat_paused(team) as world, _Sampling(card := _sampling_card(team, world.thread)) as waiting:
        bare = _post(world, team, {"action": "approve"})
        assert bare.status_code == 409 and bare.json()["reason"] == "names_no_card", bare.text
        assert not waiting.future.done()
        _post(world, team, {"action": "approve", "interrupt_id": "sampling-another-request"})
        assert not waiting.future.done(), "an answer to another request answers nothing"
        named = _post(world, team, {"action": "approve", "interrupt_id": card["interrupt_id"]})
        assert named.status_code == 200 and named.json().get("sampling") is True, named.text
        assert waiting.future.result() is True
    with chat_paused(team) as world, _Sampling(_sampling_card(team, world.thread)) as waiting:
        assert _post(world, team, {"action": "deny"}).status_code == 200
        assert waiting.future.result() is False


def test_every_sampling_request_carries_its_own_id(monkeypatch) -> None:
    import kazma_core.mcp.spec_client as sc

    monkeypatch.setenv("KAZMA_MCP_SAMPLING", "1")
    monkeypatch.setenv("KAZMA_MCP_SAMPLING_TIMEOUT", "5")
    monkeypatch.setattr("kazma_core.safety.hitl.get_current_thread_id", lambda: "sampling-thread")

    async def one() -> str:
        task = asyncio.create_task(sc.handle_mcp_server_request("sampling/createMessage", {}, server_name="x"))
        for _ in range(100):
            await asyncio.sleep(0.02)
            pending = sc.list_sampling_pending()
            if pending:
                iid = str(pending[0].get("interrupt_id") or "")
                assert not sc.resolve_sampling_hitl("sampling-thread", True, "sampling-not-this-one")
                assert sc.resolve_sampling_hitl("sampling-thread", False, iid)
                await task
                return iid
        raise AssertionError("no sampling card")

    first, second = asyncio.run(one()), asyncio.run(one())
    assert first.startswith("sampling-") and second.startswith("sampling-") and first != second


# ── a bus-bridge gate (a ``kazma mcp`` client waiting on the registry) ──


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    """Two pending bridge gates on one thread, and the approve route."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.safety import hitl_gates as hg
    from kazma_ui import auth
    from kazma_ui.routes_direct import misc

    monkeypatch.delenv("KAZMA_GATE_REGISTRY", raising=False)
    hg.set_db_path_for_tests(str(tmp_path / "gates.db"))
    hg.ensure_gate_schema()
    monkeypatch.setattr(auth, "get_kazma_secret", lambda: "")
    thread = "mcp-bridge-1"
    first = hg.register_gate(hg.GateRow(gate_id="g-first", thread_id=thread, tool="shell_exec",
                                        mechanism="bus_bridge", tenant_id="default"))
    second = hg.register_gate(hg.GateRow(gate_id="g-second", thread_id=thread, tool="file_write",
                                         mechanism="bus_bridge", tenant_id="default"))
    holder = SimpleNamespace(app=FastAPI(), _hitl_state={}, _graph_holder={}, session_store=None)
    misc.register_misc_routes(holder)
    with TestClient(holder.app) as client:
        yield SimpleNamespace(client=client, thread=thread, first=first.gate_id, second=second.gate_id, hg=hg)
    hg.set_db_path_for_tests(None)


def _bridge_state(world: Any, gate: str) -> str:
    return world.hg.gate_for(gate).state


def test_a_bridge_approve_naming_no_gate_is_refused(bridge) -> None:
    got = bridge.client.post(f"/api/approve/{bridge.thread}", json={"action": "approve"})
    assert got.status_code == 409 and got.json()["reason"] == "names_no_card", got.text
    assert _bridge_state(bridge, bridge.first) == "pending" == _bridge_state(bridge, bridge.second)


def test_a_bridge_approve_decides_the_gate_it_names_and_no_other(bridge) -> None:
    got = bridge.client.post(f"/api/approve/{bridge.thread}", json={"action": "approve", "gate_id": bridge.second})
    assert got.status_code == 200 and got.json()["gate_id"] == bridge.second, got.text
    assert _bridge_state(bridge, bridge.first) == "pending"
    assert _bridge_state(bridge, bridge.second) != "pending"


def test_control_the_bridge_without_the_rule_decided_the_first_gate(bridge, monkeypatch) -> None:
    """The branch as it was: the thread's first pending bridge gate, whatever
    the body named."""
    from kazma_ui.routes_direct import misc

    monkeypatch.setattr(misc, "_body_interrupt_id", lambda body: "")
    got = bridge.client.post(f"/api/approve/{bridge.thread}", json={"action": "deny", "gate_id": bridge.second})
    assert got.status_code == 200 and got.json()["gate_id"] == bridge.first, got.text


# ── a chat app ───────────────────────────────────────────────────────────


def _card(lang: str) -> dict[str, Any]:
    return {"type": "hitl_approval", "tool": "file_write", "args": {"path": "notes.txt", "content": "hi"},
            "tools": [{"id": "c1", "name": "file_write", "args": {}}], "interrupt_id": "gate-1",
            "card_lang": lang}


def _typed(monkeypatch: pytest.MonkeyPatch, text: str, card: dict[str, Any]) -> tuple[list[str], Any]:
    """A typed ``/hitl`` decision on a live *card* through the real handler;
    what the chat app was told, and the decision recorder."""
    import kazma_ui.hitl_decision as decisions
    from kazma_core.sessions.directory import record_thread_owner
    from kazma_gateway.agent_handler import hitl
    from kazma_gateway.gateway import IncomingMessage

    recorder = AsyncMock(return_value="gate-1")
    monkeypatch.setattr(decisions, "record_gate_decision", recorder)
    monkeypatch.setattr(hitl, "_remember_resume", AsyncMock())
    monkeypatch.setattr(hitl, "_drive_decision", AsyncMock(return_value=None))
    interrupt = SimpleNamespace(id="gate-1", value=card)
    graph = SimpleNamespace(
        aget_state=AsyncMock(return_value=SimpleNamespace(
            next=("tool_worker",), tasks=[SimpleNamespace(interrupts=[interrupt])])),
        ainvoke=AsyncMock(),
    )
    store = SimpleNamespace(get=AsyncMock(return_value={"sender_id": "user"}))
    manager = SimpleNamespace(send=AsyncMock(return_value=True))
    monkeypatch.setenv("KAZMA_GATEWAY_ADMINS", "telegram:user")
    record_thread_owner("thread", "telegram:user")
    message = IncomingMessage("telegram", "user", text, context_metadata={"chat_id": 123})
    assert asyncio.run(hitl._handle_hitl_resume(message, graph, {}, "thread", store, manager))
    return [call.args[0].text for call in manager.send.await_args_list], recorder


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("action", ["approve", "approve_task", "yes"])
def test_a_typed_approve_naming_no_card_is_refused_in_the_cards_language(monkeypatch, lang, action) -> None:
    said, recorder = _typed(monkeypatch, f"/hitl {action} thread", _card(lang))
    assert said == [t("gateway.hitl.approve_names_no_card", lang)], said
    recorder.assert_not_awaited()


def test_a_typed_choice_naming_no_card_is_refused_and_a_cancel_is_not(monkeypatch) -> None:
    card = {"type": "hitl_approval", "kind": "semantic_clarify", "interrupt_id": "gate-1", "card_lang": "en",
            "items": [{"tool_call_id": "c1", "tool": "schedule_task", "question": "When?",
                       "options": [{"id": "morning", "label": "9:00"}, {"id": "cancel", "label": "Cancel"}]}]}
    said, recorder = _typed(monkeypatch, "/hitl opt thread morning", card)
    assert said == [t("gateway.hitl.approve_names_no_card", "en")], said
    recorder.assert_not_awaited()
    _said, recorder = _typed(monkeypatch, "/hitl opt thread cancel", card)
    recorder.assert_awaited()


def test_a_typed_deny_naming_no_card_still_answers(monkeypatch) -> None:
    _said, recorder = _typed(monkeypatch, "/hitl deny thread", _card("en"))
    recorder.assert_awaited()
    assert recorder.await_args.kwargs["decision"] == "denied"


def test_a_typed_approve_naming_its_card_is_taken(monkeypatch) -> None:
    _said, recorder = _typed(monkeypatch, "/hitl approve thread~gate-1", _card("en"))
    recorder.assert_awaited()
    assert recorder.await_args.kwargs["decision"] == "approved"


def test_control_without_the_rule_a_typed_approve_answers_the_live_card(monkeypatch) -> None:
    from kazma_gateway.agent_handler import hitl

    monkeypatch.setattr(hitl, "_approves_no_named_card", lambda *_a: False)
    _said, recorder = _typed(monkeypatch, "/hitl approve thread", _card("en"))
    recorder.assert_awaited()
    assert recorder.await_args.kwargs["decision"] == "approved"


# ── gate: every decider that drives an approve asks for the card's name ──

#: Functions that record a decision and drive it, with what makes an
#: Approve name its card there.
NAMES_ITS_CARD = {
    "kazma-ui/kazma_ui/routes_direct/misc.py:approve_tool": "names_no_card",
    "kazma-ui/kazma_ui/routes_direct/misc.py:_decide_bridge_gate": "names_no_card",
    "kazma-gateway/kazma_gateway/agent_handler/hitl.py:_handle_hitl_resume_here": "_approves_no_named_card",
}

#: Deciders that never approve, or that are handed the id they decide,
#: with why.
NEVER_APPROVES = {
    "kazma-ui/kazma_ui/hitl_timeout.py": "the watchdog's expiry: a timeout never approves",
    "kazma-core/kazma_core/agent/hitl_supersede.py": "a superseded card is denied",
    "kazma-ui/kazma_ui/hitl_gate_bridge.py": "the claim helper of record_gate_decision: "
    "its callers (the route, the chat apps) name the card first",
    "kazma-core/kazma_core/swarm/safety.py": "records the bus decision of the request id it minted",
    "kazma-core/kazma_core/swarm/checkpoint_manager.py": "a pipeline checkpoint, decided by its task id",
    "kazma-ui/kazma_ui/departed_cards.py": "closes the card of a person who may no longer act: always a denial",
}

#: Calls that decide a gate.
DECIDES = {"build_resume_command", "claim_gate", "claim_gate_async"}


def _deciders(sources: dict[str, str]) -> dict[str, str]:
    """``file:function`` of each function that decides a gate (builds a
    security resume, or claims a registry row; the innermost function around
    the call) -> its source."""
    found: dict[str, str] = {}
    for name, text in sources.items():
        tree = ast.parse(text)
        functions = [f for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", ""))
                    in DECIDES and not any(k.arg == "action" for k in node.keywords)):
                continue
            around = [f for f in functions if f.lineno <= node.lineno <= (f.end_lineno or f.lineno)]
            if around:
                inner = max(around, key=lambda f: f.lineno)
                found[f"{name}:{inner.name}"] = source_segment(text, inner) or ""
    return found


def _sources() -> dict[str, str]:
    out: dict[str, str] = {}
    for root in REPO.glob("kazma-*/kazma_*"):
        for path in root.rglob("*.py"):
            if "tests" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if any(name + "(" in text for name in DECIDES):
                out[path.relative_to(REPO).as_posix()] = text
    return out


def _unnamed_approvers(sources: dict[str, str]) -> list[str]:
    bad = []
    for key, body in _deciders(sources).items():
        file = key.split(":")[0]
        if file.endswith("safety/commitment/resume.py") or file in NEVER_APPROVES:
            continue
        if "approved=False" in body and "approved=approved" not in body and "approved=True" not in body:
            continue  # builds denials only
        rule = NAMES_ITS_CARD.get(key)
        if rule is None or rule not in body:
            bad.append(key)
    return bad


#: ``kazma ask``'s terminal approval answers the one card it just printed,
#: in-process, on its own thread: no id travels.
DECLARED = {"kazma-core/kazma_core/cli/ask.py"}


def test_every_decider_that_approves_asks_for_its_cards_name() -> None:
    bad = [k for k in _unnamed_approvers(_sources()) if k.split(":")[0] not in DECLARED]
    assert bad == [], bad


def test_control_a_planted_decider_with_no_rule_is_caught() -> None:
    planted = {"kazma-ui/kazma_ui/planted.py": (
        "async def approve_anything(payload, approved):\n"
        "    return build_resume_command(payload, approved=approved)\n")}
    assert _unnamed_approvers(planted) == ["kazma-ui/kazma_ui/planted.py:approve_anything"]
