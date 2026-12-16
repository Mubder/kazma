"""A cut command is Deny only from chat (2026-12).

A chat-app card cut at its budget for a tool that runs a command or code
said "Do NOT approve this from chat -- you would be authorising a command
you cannot read", and its Approve button approved it. The hidden tail of a
chained command is the difference between a copy and a wipe. Now such a
card offers Deny alone and says why (in the card's language), a press or a
typed approve on it is refused on the live card, and the swarm bus never
posts one. The class is every tool whose effect is EXEC
(``approval_args.deny_only_when_cut``), read from the effect registry by
the gate; a tool that only writes (an http body) is still advised, not
refused.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from kazma_ui.i18n import t

from tests.test_no_card_no_approve import _typed

LONG = "cd /srv && " + " && ".join(f"cp a{i}.jpg b{i}.jpg" for i in range(400)) + " && rm -rf ~/"


def _card(tool: str, args: dict[str, Any], lang: str, *, also: list[tuple[str, dict]] | None = None) -> dict:
    tools = [{"id": "c1", "name": tool, "args": args}]
    for i, (name, a) in enumerate(also or [], 2):
        tools.append({"id": f"c{i}", "name": name, "args": a})
    head = tool if len(tools) == 1 else f"{len(tools)} tools"
    return {"type": "hitl_approval", "kind": "security", "tool": head,
            "args": args if len(tools) == 1 else {"tools": [x["name"] for x in tools]},
            "tools": tools, "interrupt_id": "gate-1", "card_lang": lang}


def _prompt(card: dict[str, Any]) -> dict[str, Any]:
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt

    return _build_approval_prompt(card, "thread", platform="telegram")


def _offers_approve(prompt: dict[str, Any]) -> bool:
    return "hitl:approve:" in json.dumps(prompt["markup"], default=str)


# ── the chat-app card ────────────────────────────────────────────────────


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_cut_command_card_offers_deny_only_and_says_why(lang) -> None:
    prompt = _prompt(_card("shell_exec", {"command": LONG}, lang))
    assert not _offers_approve(prompt), "no Approve on a cut command"
    assert "hitl:deny:" in json.dumps(prompt["markup"], default=str)
    assert t("gateway.hitl.command_cut", lang) in prompt["text"]
    assert "hitl approve thread~gate-1" not in prompt["text"]


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_batch_card_with_a_cut_command_offers_deny_only(lang) -> None:
    prompt = _prompt(_card("python_exec", {"code": LONG}, lang, also=[("file_write", {"path": "a.txt"})]))
    assert not _offers_approve(prompt)
    assert t("gateway.hitl.command_cut", lang) in prompt["text"]


def test_control_a_whole_command_and_a_cut_http_body_keep_their_approve() -> None:
    assert _offers_approve(_prompt(_card("shell_exec", {"command": "ls -la"}, "en")))
    advised = _prompt(_card("http_request", {"url": "https://example.test", "body": "y" * 9000}, "en"))
    assert _offers_approve(advised), "a tool that runs nothing is advised, not refused"


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("action", ["approve", "approve_task"])
def test_a_press_on_a_cut_command_is_refused_on_the_live_card(monkeypatch, lang, action) -> None:
    said, recorder = _typed(monkeypatch, f"/hitl {action} thread~gate-1", _card("shell_exec", {"command": LONG}, lang))
    assert said == [t("gateway.hitl.command_cut_refused", lang)], said
    recorder.assert_not_awaited()


def test_a_deny_on_a_cut_command_is_taken_and_a_whole_one_is_approved(monkeypatch) -> None:
    _said, recorder = _typed(monkeypatch, "/hitl deny thread~gate-1", _card("shell_exec", {"command": LONG}, "en"))
    assert recorder.await_args.kwargs["decision"] == "denied"
    _said, recorder = _typed(monkeypatch, "/hitl approve thread~gate-1", _card("shell_exec", {"command": "ls"}, "en"))
    assert recorder.await_args.kwargs["decision"] == "approved"


def test_control_without_the_rule_the_cut_card_offers_approve_and_the_press_approves(monkeypatch) -> None:
    from kazma_gateway.agent_handler import hitl

    monkeypatch.setattr(hitl, "_command_card_cut", lambda *_a: False)
    monkeypatch.setattr(hitl, "_payload_command_cut", lambda *_a: False)
    assert _offers_approve(_prompt(_card("shell_exec", {"command": LONG}, "en")))
    _said, recorder = _typed(monkeypatch, "/hitl approve thread~gate-1", _card("shell_exec", {"command": LONG}, "en"))
    assert recorder.await_args.kwargs["decision"] == "approved"


# ── the swarm bus card ───────────────────────────────────────────────────


def test_the_swarm_card_is_not_offered_for_a_cut_command() -> None:
    from kazma_core.swarm.approval_card import render_arguments

    assert render_arguments(json.dumps({"command": LONG}), tool="shell_exec").complete is False
    assert render_arguments(json.dumps({"command": "ls -la"}), tool="shell_exec").complete is True
    advised = render_arguments(json.dumps({"url": "https://example.test", "body": "y" * 9000}), tool="http_request")
    assert advised.complete is True and "chars hidden" in advised.text


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_restore_whose_list_is_cut_is_deny_only(lang) -> None:
    """Its arguments are the files it changes: a hidden line can be a delete."""
    from kazma_core.swarm.approval_card import render_arguments

    changes = [f"write src/module_{i:03}/a_file_with_a_long_name.py (120 -> 118 lines)" for i in range(200)]
    whole = {"checkpoint_id": "c1", "changes": changes[:2]}
    cut = {"checkpoint_id": "c1", "changes": [*changes, "delete src/the_only_copy.py"]}
    assert _offers_approve(_prompt(_card("file_restore", whole, lang)))
    assert not _offers_approve(_prompt(_card("file_restore", cut, lang)))
    assert render_arguments(json.dumps(whole), tool="file_restore").complete is True
    assert render_arguments(json.dumps(cut), tool="file_restore").complete is False


# ── gate: every tool that runs a command or code ─────────────────────────


def _exec_tools() -> set[str]:
    """Every tool the effect registry profiles EXEC, read from it."""
    from kazma_core.safety import hitl, side_effects

    known = set(side_effects._PROF) | set(hitl.TOOL_TIERS)
    return {n for n in known if side_effects.get_effect_profile(n).effect is side_effects.EffectKind.EXEC}


def _approvable_when_cut(tools: set[str]) -> list[str]:
    """Each tool whose cut card a chat could still approve: the chat-app
    card (one call, and in a batch) or the swarm card."""
    from kazma_core.swarm.approval_card import render_arguments

    bad = []
    for tool in sorted(tools):
        args = {"command": LONG, "code": LONG}
        single = _offers_approve(_prompt(_card(tool, args, "en")))
        batch = _offers_approve(_prompt(_card("file_write", {"path": "a"}, "en", also=[(tool, args)])))
        swarm = render_arguments(json.dumps(args), tool=tool).complete
        if single or batch or swarm:
            bad.append(f"{tool}: single={single} batch={batch} swarm={swarm}")
    return bad


def test_every_exec_tool_is_deny_only_when_cut() -> None:
    from kazma_core.security.approval_args import deny_only_when_cut
    from kazma_gateway.agent_handler.hitl import EXEC_TOOLS

    tools = _exec_tools()
    assert {"shell_exec", "python_exec", "install_python_packages", "run_tests"} <= tools, sorted(tools)
    assert EXEC_TOOLS <= tools, "the gateway's list names only exec tools"
    assert all(deny_only_when_cut(n) for n in tools)
    assert _approvable_when_cut(tools) == []


def test_control_the_rule_of_before_lets_a_cut_exec_card_be_approved(monkeypatch) -> None:
    """Before 2026-12 only the clip text named exec tools; nothing refused."""
    from kazma_core.security import approval_args
    from kazma_gateway.agent_handler import hitl

    monkeypatch.setattr(hitl, "deny_only_when_cut", lambda _tool: False)
    monkeypatch.setattr(approval_args, "deny_only_when_cut", lambda _tool: False)
    monkeypatch.setattr(hitl, "EXEC_TOOLS", frozenset())
    assert _approvable_when_cut({"shell_exec", "install_npm_packages"}) != []
