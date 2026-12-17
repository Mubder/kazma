"""An approval card must show what it is asking you to authorise.

2026-08-30, from a live Telegram session. Nine approval cards arrived in three
minutes, every one of them cut mid-command::

    shell_exec: 'cd ... && cp "a.jpg" "b.jpg" && cp "c.jpg" "d.jpg" && cp "phot…

The operator was being asked to authorise a chained shell command whose tail
was invisible. The dangerous half of a command is usually at the end.

Three separate defects produced that screen:

* ``str(args)[:300] + "…"`` in the card builder -- silent elision, and the
  ellipsis reads as formatting rather than as a warning;
* a short ``approval_timeout_seconds`` with ``auto_deny_on_timeout``, whose
  denial the model read as "that approach failed" and retried with a variant,
  raising a fresh card each time;
* nothing throttling repeated cards for one thread.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from kazma_gateway.agent_handler.hitl import (
    EXEC_TOOLS,
    _format_args_for_approval,
    approval_card_suppressed,
    clear_approval_throttle,
)

_CSS_DIR = (
    Path(__file__).resolve().parent.parent / "kazma-ui" / "kazma_ui" / "static" / "css"
)
#: base.html loads BOTH, kazma.v5.css second -- so a rule deduplicated in the
#: first file can still be redefined by the second, and the browser applies
#: the later one. Checking only kazma.css reported "one rule each" while the
#: real page had three definitions of .hitl-approval-actions.
_BASE_HTML = (
    Path(__file__).resolve().parent.parent
    / "kazma-ui" / "kazma_ui" / "templates" / "base.html"
)


def _stylesheets_the_page_loads() -> tuple[Path, ...]:
    """Read the stylesheet list from base.html, in load order.

    Deliberately NOT a hardcoded tuple. This gate previously listed only
    kazma.css while the page also loads kazma.v5.css SECOND, so it reported
    "one rule each" while the browser applied three definitions of
    .hitl-approval-actions -- the exact false assurance that let the card
    render as a mixture of two designs.

    A copied list is a second definition of the truth, and second definitions
    drift; that is what the duplicate CSS rules were in the first place. So the
    guard enumerates its inputs from the same file the server renders.
    """
    html = _BASE_HTML.read_text(encoding="utf-8")
    names = re.findall(r'href="/static/css/([A-Za-z0-9._-]+\.css)', html)
    found = tuple(_CSS_DIR / n for n in dict.fromkeys(names))
    assert found, "no local stylesheets found in base.html — has the path changed?"
    return found


CSS_FILES = _stylesheets_the_page_loads()
CSS = _CSS_DIR / "kazma.css"


def _all_css() -> str:
    return "\n".join(f.read_text(encoding="utf-8") for f in CSS_FILES if f.is_file())


def _count_rule(css: str, selector: str) -> int:
    """How many times ``selector`` is defined on its own in ``css``.

    Its own rule only: a grouped selector list, a state variant
    (``.card.hitl-denied``) and a descendant (``.card pre``) are all different
    rules and must not count. Exercised against each of those by
    ``test_the_duplicate_counter_actually_catches_a_duplicate``.
    """
    lines = css.splitlines()
    count = 0
    for i, line in enumerate(lines):
        # startswith, not equality: kazma.v5.css wrote whole rules on one line
        # (".hitl-approval-card { margin: 12px 16px; }"), and a regex anchored
        # to a line break missed exactly those.
        if not line.strip().startswith(f"{selector} {{"):
            continue
        # A selector sitting under a line that ends in "," is one member of a
        # grouped list, not its own rule. Counting those made this guard
        # validate the wrong rule entirely.
        prev = i - 1
        while prev >= 0 and not lines[prev].strip():
            prev -= 1
        if prev >= 0 and lines[prev].rstrip().endswith(","):
            continue
        count += 1
    return count


# ── 1. nothing is hidden silently ──────────────────────────────────────────


def test_a_short_command_is_shown_whole():
    out = _format_args_for_approval("shell_exec", {"command": "ls -la /tmp"})
    assert "ls -la /tmp" in out
    assert "NOT SHOWN" not in out


def test_a_long_command_says_so_instead_of_trailing_off():
    """The regression: an ellipsis is not a warning."""
    cmd = "cd /x && " + " && ".join(f"cp a{i}.jpg b{i}.jpg" for i in range(400))
    out = _format_args_for_approval("shell_exec", {"command": cmd})

    assert "MORE CHARACTERS ARE NOT SHOWN" in out, (
        "a truncated command must announce that it is truncated"
    )
    assert re.search(r"\d+ MORE CHARACTERS", out), "say how much is hidden"
    assert not out.rstrip().endswith("…"), (
        "a bare ellipsis reads as formatting, not as 'you cannot see this'"
    )


@pytest.mark.parametrize("tool", sorted(EXEC_TOOLS))
def test_exec_tools_tell_you_not_to_approve_blind(tool):
    """These are the ones where a hidden suffix changes what happens."""
    payload = {"code": "x = 1\n" * 4000}
    out = _format_args_for_approval(tool, payload)
    assert "Do NOT approve this from chat" in out
    assert "web UI" in out


def test_a_non_exec_tool_is_advised_but_not_alarmed():
    out = _format_args_for_approval("http_request", {"body": "y" * 9000})
    assert "NOT SHOWN" in out
    assert "Do NOT approve this from chat" not in out


def _markup_blob(markup) -> str:
    import json

    return json.dumps(markup, default=str)


def _has_approve_button(markup) -> bool:
    blob = _markup_blob(markup)
    return "hitl:approve" in blob or "hitl_approve" in blob


def _fifty_logins() -> list[str]:
    return [f"person{i:02d}login" for i in range(50)]


@pytest.mark.parametrize("platform", ["telegram", "discord", "slack"])
def test_a_clipped_follow_card_has_no_approving_chat_button(platform):
    """A batch cuts the follow list at the multi-tool budget. Chat cannot approve it."""
    from kazma_core.safety.github_follow import approval_text
    from kazma_gateway.agent_handler import _build_approval_prompt

    logins = _fifty_logins()
    lines = approval_text("github_follow", {"users": logins})
    assert lines and len(lines) > 600
    payload = {
        "type": "hitl_approval",
        "tool": "2 tools",
        "tools": [
            {"name": "github_follow", "args": {"users": logins}, "login_lines": lines},
            {"name": "file_write", "args": {"path": "notes/a.md", "content": "hi"}},
        ],
    }
    prompt = _build_approval_prompt(payload, "t1", platform=platform)
    assert "MORE CHARACTERS ARE NOT SHOWN" in prompt["text"]
    assert "Do NOT approve this from chat" in prompt["text"]
    assert "Open the web UI" in prompt["text"]
    assert "command you cannot read" not in prompt["text"]
    assert "hitl approve" not in prompt["text"]
    assert "hitl deny" in prompt["text"]
    assert prompt["markup"] is not None
    assert not _has_approve_button(prompt["markup"])
    assert "hitl:deny" in _markup_blob(prompt["markup"]) or "Deny" in _markup_blob(prompt["markup"])

    short = {
        "type": "hitl_approval",
        "tool": "github_follow",
        "args": {"users": ["octocat", "torvalds"]},
    }
    plain = _build_approval_prompt(short, "t1", platform=platform)
    assert "MORE CHARACTERS ARE NOT SHOWN" not in plain["text"]
    assert "hitl approve t1" in plain["text"]
    assert _has_approve_button(plain["markup"])

    other = _build_approval_prompt(
        {"type": "hitl_approval", "tool": "shell_exec", "args": {"command": "x" * 9000}},
        "t1",
        platform=platform,
    )
    assert "Do NOT approve this from chat" in other["text"]
    assert "command you cannot read" in other["text"]
    # A cut command is Deny only from chat (2026-12): the card said "Do NOT
    # approve" while its button approved.
    assert "hitl approve t1" not in other["text"]
    assert "The command is cut" in other["text"]
    assert not _has_approve_button(other["markup"])

    quiet = _build_approval_prompt(
        {"type": "hitl_approval", "tool": "http_request", "args": {"body": "y" * 9000}},
        "t1",
        platform=platform,
    )
    assert "NOT SHOWN" in quiet["text"]
    assert "Do NOT approve this from chat" not in quiet["text"]
    assert "hitl approve t1" in quiet["text"]
    assert _has_approve_button(quiet["markup"])


class _ReachedDecision(BaseException):
    """The chat resume reached the decision recorder. Not an Exception, so the
    handler's resume error path does not swallow it."""


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["telegram", "discord", "slack"])
async def test_a_clipped_follow_approval_is_refused_and_another_tool_is_not(monkeypatch, platform):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import kazma_core.spaces.scope as scope
    from kazma_core.safety.github_follow import approval_text
    from kazma_gateway.agent_handler import hitl
    from kazma_gateway.gateway import IncomingMessage

    async def _record(*_args, **_kwargs):
        raise _ReachedDecision()

    monkeypatch.setattr(hitl, "_decision_authorized", AsyncMock(return_value=(True, f"{platform}:1")))
    monkeypatch.setattr(scope, "spaces_enforced", lambda: False)
    monkeypatch.setattr("kazma_ui.hitl_decision.record_gate_decision", _record)

    logins = _fifty_logins()
    lines = approval_text("github_follow", {"users": logins})

    async def _pending(payload):
        async def _check(_graph, _config):
            return payload
        return _check

    manager = SimpleNamespace(send=AsyncMock())
    store = SimpleNamespace(get=AsyncMock(return_value=None))

    async def _press(text: str, payload: dict):
        monkeypatch.setattr(hitl, "_check_graph_interrupt", await _pending(payload))
        msg = IncomingMessage(
            platform, f"{platform}:1", text,
            context_metadata={"thread_id": "tid", "chat_id": 42},
        )
        return await hitl._handle_hitl_resume_here(
            msg, object(), {}, "tid", store, manager,
        )

    clipped = {
        "tool": "2 tools",
        "interrupt_id": "i1",
        "tools": [
            {"name": "github_follow", "args": {"users": logins}, "login_lines": lines},
            {"name": "file_write", "args": {"path": "a.txt", "content": "hi"}},
        ],
    }
    # Each press names its card: an approve that names none is refused
    # before anything else (2026-12, tests/test_no_card_no_approve.py).
    handled = await _press("/hitl approve tid~i1", clipped)
    assert handled is True
    sent = manager.send.await_args.args[0].text
    assert "Nothing was approved" in sent
    assert "Open the web UI" in sent

    manager.send.reset_mock()
    with pytest.raises(_ReachedDecision):
        await _press("/hitl approve tid~i1", {
            "tool": "github_follow",
            "interrupt_id": "i1",
            "args": {"users": ["octocat"]},
            "login_lines": approval_text("github_follow", {"users": ["octocat"]}),
        })

    # A command the card cut is refused from chat too (2026-12; it reached
    # the decision before), and one that fits still does.
    manager.send.reset_mock()
    assert await _press("/hitl approve tid~i1", {
        "tool": "shell_exec",
        "interrupt_id": "i1",
        "args": {"command": "x" * 9000},
    }) is True
    refused = manager.send.await_args.args[0].text
    assert "Nothing was approved" in refused and "Open the web UI" in refused
    with pytest.raises(_ReachedDecision):
        await _press("/hitl approve tid~i1", {
            "tool": "shell_exec",
            "interrupt_id": "i1",
            "args": {"command": "ls -la"},
        })


def test_args_are_readable_not_a_python_repr():
    out = _format_args_for_approval("shell_exec", {"command": "echo hi"})
    assert '"command"' in out, "JSON, so a human can read nested args"


def test_patch_set_card_shows_minus_plus_hunks() -> None:
    out = _format_args_for_approval(
        "file_apply_patch_set",
        {
            "patches": [
                {
                    "path": "examples/hands-demo/app.py",
                    "old_string": "return a + b + 1",
                    "new_string": "return a + b",
                }
            ]
        },
    )
    assert "examples/hands-demo/app.py" in out
    assert "- return a + b + 1" in out
    assert "+ return a + b" in out
    assert "old_string" not in out
    js = (
        Path(__file__).resolve().parent.parent
        / "kazma-ui" / "kazma_ui" / "static" / "js" / "chat.js"
    ).read_text(encoding="utf-8")
    assert "function formatPatchPreview(" in js


def test_python_exec_approval_args_include_jail_note(monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_core.tools.code_exec import reset_docker_probe

    monkeypatch.setenv("KAZMA_CODE_EXEC_DOCKER", "force")
    reset_docker_probe()
    out = _format_args_for_approval("python_exec", {"code": "print(1)"})
    assert "Docker" in out
    assert "print(1)" in out


def test_unserialisable_args_still_render():
    class Weird:
        def __repr__(self) -> str:
            return "<weird>"

    out = _format_args_for_approval("shell_exec", {"x": Weird()})
    assert "weird" in out


# ── 2 + 3. the retry loop is bounded ───────────────────────────────────────


def test_an_identical_request_is_not_repeated():
    tid = "thread-dup"
    clear_approval_throttle(tid)
    args = {"command": "cp a b"}

    assert approval_card_suppressed(tid, "shell_exec", args) is None
    again = approval_card_suppressed(tid, "shell_exec", args)
    assert again and "already sent" in again


def test_a_burst_of_variants_is_muted():
    """The exact shape of the incident: same intent, different arguments."""
    tid = "thread-burst"
    clear_approval_throttle(tid)

    sent = 0
    for i in range(9):
        if approval_card_suppressed(tid, "shell_exec", {"command": f"cp a{i} b{i}"}) is None:
            sent += 1

    assert sent <= 3, f"{sent} cards for one thread — that is the spam again"
    muted = approval_card_suppressed(tid, "shell_exec", {"command": "cp zzz b"})
    assert muted and "muting" in muted


def test_distinct_x_posts_are_not_burst_muted():
    """Eight different tweets are eight decisions, not one retry loop."""
    tid = "thread-x-batch"
    clear_approval_throttle(tid)
    sent = 0
    for i in range(8):
        if approval_card_suppressed(tid, "x_post", {"text": f"draft {i}"}) is None:
            sent += 1
    assert sent == 8
    # Identical retry of the same text still collapses.
    again = approval_card_suppressed(tid, "x_post", {"text": "draft 0"})
    assert again and "already sent" in again


def test_proposal_backed_cards_skip_exec_burst_bucket():
    tid = "thread-proposals"
    clear_approval_throttle(tid)
    for i in range(5):
        approval_card_suppressed(tid, "shell_exec", {"command": f"x{i}"})
    # Exec storm is muted…
    assert approval_card_suppressed(tid, "shell_exec", {"command": "final"}) is not None
    # …but a proposal-backed post still notifies.
    assert approval_card_suppressed(
        tid, "x_post", {"text": "hello", "proposal_id": "p-1"}
    ) is None


def test_muting_never_implies_approval():
    """Withholding a notification must not withhold the gate."""
    tid = "thread-safety"
    clear_approval_throttle(tid)
    for i in range(6):
        approval_card_suppressed(tid, "shell_exec", {"command": f"x{i}"})

    reason = approval_card_suppressed(tid, "shell_exec", {"command": "final"})
    assert reason
    assert "Nothing has been approved or run" in reason


def test_separate_threads_do_not_mute_each_other():
    clear_approval_throttle("t-a")
    clear_approval_throttle("t-b")
    for i in range(5):
        approval_card_suppressed("t-a", "shell_exec", {"c": i})
    assert approval_card_suppressed("t-b", "shell_exec", {"c": 0}) is None


def test_engaging_clears_the_mute():
    tid = "thread-clear"
    clear_approval_throttle(tid)
    for i in range(5):
        approval_card_suppressed(tid, "shell_exec", {"c": i})
    assert approval_card_suppressed(tid, "shell_exec", {"c": 99}) is not None

    clear_approval_throttle(tid)
    assert approval_card_suppressed(tid, "shell_exec", {"c": 99}) is None


def test_a_timeout_is_not_reported_as_a_refusal():
    """The model retried variants because a timeout read like 'try again'."""
    src = (
        Path(__file__).resolve().parent.parent
        / "kazma-ui" / "kazma_ui" / "hitl_timeout.py"
    ).read_text(encoding="utf-8")

    assert "did not answer" in src and "probably away" in src, (
        "the reason must say nobody is there, not merely that it was denied"
    )
    assert "NOT a refusal" in src
    assert "do not attempt a workaround" in src.lower()


# ── 4. the card cannot swallow the page ────────────────────────────────────


@pytest.mark.parametrize(
    "selector",
    [".hitl-approval-card", ".hitl-approval-header",
     ".hitl-approval-actions", ".hitl-approval-args",
     # AUD-121: in kazma.css and kazma.v5.css both until 2026-10-27.
     ".hitl-panel.has-pending"],
)
def test_each_hitl_rule_is_defined_once(selector):
    """Two competing blocks rendered the card as a hybrid of two designs.

    Counted across EVERY stylesheet base.html loads, not just the first one.
    """
    counts = {
        f.name: _count_rule(f.read_text(encoding="utf-8"), selector)
        for f in CSS_FILES
        if f.is_file()
    }
    total = sum(counts.values())
    assert total == 1, (
        f"{selector} is defined {total} times across {counts}; the last one "
        "silently wins and the card renders as a mixture of them"
    )


def test_metric_card_is_defined_once():
    """L-2: .metric-card fought itself across kazma.css + v5 (v5 loads last).

    HITL selectors stay on their own gate. This one is the dashboard tile.
    """
    total = sum(
        _count_rule(f.read_text(encoding="utf-8"), ".metric-card")
        for f in CSS_FILES
        if f.is_file()
    )
    assert total == 1, (
        f".metric-card is defined {total} times across loaded stylesheets; "
        "v5 must be the single SoT (do not restyle HITL to 'fix' this)"
    )


def test_the_duplicate_counter_actually_catches_a_duplicate():
    """Negative control.

    A guard that has never been observed to fail cannot be told from one that
    is incapable of failing -- the same sentence AGENTS.md §27C applies to
    runtime mechanisms, pointed at the test suite. This one has already been
    wrong twice: it read a single stylesheet while the page loads two, and an
    earlier regex matched a grouped selector and validated the wrong rule. So
    it is shown failing on a synthetic violation before it is trusted.
    """
    one = ".hitl-approval-card {\n  color: red;\n}\n"
    assert _count_rule(one, ".hitl-approval-card") == 1

    assert _count_rule(one + one, ".hitl-approval-card") == 2, (
        "the counter cannot see a duplicate, so passing it means nothing"
    )

    # A grouped selector list is not a definition of that selector alone --
    # counting it as one is what made the guard validate the wrong rule.
    grouped = ".agent-progress,\n.hitl-approval-card {\n  width: 100%;\n}\n"
    assert _count_rule(grouped, ".hitl-approval-card") == 0

    # Nor is a descendant or state variant.
    assert _count_rule(".hitl-approval-card.hitl-denied { color: red; }\n",
                       ".hitl-approval-card") == 0
    assert _count_rule(".hitl-approval-card pre { margin: 0; }\n",
                       ".hitl-approval-card") == 0

    # A whole rule on one line still counts. kazma.v5.css wrote its duplicate
    # exactly like this, and a line-anchored regex walked straight past it --
    # which is how the browser ended up applying three definitions while this
    # guard reported one.
    single = ".hitl-approval-card { margin: 12px 16px; }\n"
    assert _count_rule(single, ".hitl-approval-card") == 1
    assert _count_rule(one + single, ".hitl-approval-card") == 2


def test_the_args_block_is_bounded_and_scrollable():
    css = CSS.read_text(encoding="utf-8")
    block = re.search(r"^\.hitl-approval-args \{(.*?)\}", css, re.MULTILINE | re.DOTALL)
    assert block, ".hitl-approval-args rule missing"
    body = block.group(1)
    assert "max-height" in body, (
        "unbounded, a python_exec payload pushes Approve/Deny off-screen"
    )
    assert "overflow-y" in body, "bounded without scrolling would hide the rest"


def test_hitl_card_shares_cot_horizontal_inset():
    """The inline card sat 16px right of the CoT panel (margin: 12px 16px)."""
    css = CSS.read_text(encoding="utf-8")
    card = re.search(r"^\.hitl-approval-card \{(.*?)\}", css, re.MULTILINE | re.DOTALL)
    cot = re.search(r"^\.agent-progress \{(.*?)\}", css, re.MULTILINE | re.DOTALL)
    assert card and cot
    body = card.group(1)
    margin = re.search(r"margin:\s*([^;]+)", body)
    assert margin, "hitl-approval-card must set margin"
    assert "16px" not in margin.group(1), (
        "horizontal 16px margin shifts the card off the CoT column"
    )
    assert re.search(r"\b0\b", margin.group(1)), (
        "card must use zero left/right margin like .agent-progress"
    )


def test_the_card_still_looks_like_a_warning():
    """It sits in a stream of reasoning output and must stand apart from it."""
    css = CSS.read_text(encoding="utf-8")
    block = re.search(r"^\.hitl-approval-card \{(.*?)\}", css, re.MULTILINE | re.DOTALL)
    assert block
    assert "--warning" in block.group(1), (
        "the neutral border let an authorisation prompt read as ordinary content"
    )


def test_the_panel_and_card_cannot_share_a_row():
    """The layout the operator actually reported, measured in a browser.

    With the message container as a flex row, the reasoning panel collapsed to
    51px -- "REAS...", phase chips stacked vertically, the activity list
    unreadable -- while the card took 493px beside it. Pinning a 100% basis was
    not enough on its own: without flex-wrap, two 100%-basis items simply
    shrink and share the line, which an inline display:flex reproduced at
    250px/270px.
    """
    css = _all_css()
    block = re.search(r"^\.message-content \{(.*?)\}", css, re.MULTILINE | re.DOTALL)
    assert block, ".message-content rule missing"
    assert "flex-wrap" in block.group(1), (
        "without flex-wrap a flex container shrinks both children onto one row"
    )

    for selector in (".agent-progress", ".hitl-approval-card"):
        rule = re.search(
            rf"^{re.escape(selector)} \{{(.*?)^\}}", css, re.MULTILINE | re.DOTALL
        )
        assert rule, f"{selector} rule missing"
        body = rule.group(1)
        assert "width: 100%" in body, f"{selector} is not pinned to full width"
        assert "flex: 1 1 100%" in body, (
            f"{selector} needs a 100% flex basis so a flex parent gives it a "
            "whole line instead of shrinking it beside its sibling"
        )


def test_the_web_card_does_not_truncate_the_command():
    """chat.js elided args at 300 chars — the Telegram fix missed this one."""
    js = (
        Path(__file__).resolve().parent.parent
        / "kazma-ui" / "kazma_ui" / "static" / "js" / "chat.js"
    ).read_text(encoding="utf-8")

    assert "truncateStr(JSON.stringify(data.args" not in js, (
        "the browser card is truncating the command again; an operator cannot "
        "authorise what they cannot read"
    )
    assert "function formatApprovalArgs" in js
    assert "function renderApprovalArgsHtml" in js
    assert "hitl-diff-del" in js
    assert "MORE CHARACTERS ARE NOT SHOWN" in js, (
        "if it must elide, it has to say so rather than trail off"
    )
    v5 = (
        Path(__file__).resolve().parent.parent
        / "kazma-ui" / "kazma_ui" / "static" / "css" / "kazma.v5.css"
    ).read_text(encoding="utf-8")
    assert ".hitl-diff-del" in v5
    assert ".hitl-diff-add" in v5


# ── the line that repeats the details ──────────────────────────────────────


async def _card_of(monkeypatch, *calls: dict) -> dict:
    """The card the graph's own worker asks with for *calls* (denied)."""
    from kazma_core.agent.graph_tool_worker import tool_worker_node
    from kazma_core.agent.state import initial_supervisor_state

    cards: list[dict] = []

    def _ask(payload):
        cards.append(payload)
        return {"action": "deny"}

    class _Exec:
        async def execute(self, *args, **kwargs):
            raise AssertionError("a denied call ran")

    class _Tracer:
        def __getattr__(self, _name):
            return lambda *a, **k: None

    monkeypatch.setattr("langgraph.types.interrupt", _ask, raising=False)
    state = initial_supervisor_state()
    state["tool_calls_pending"] = [{"id": f"c{i}", **call} for i, call in enumerate(calls)]
    await tool_worker_node(state, tool_executor=_Exec(), tracer=_Tracer(), hitl_config={
        "enabled": True, "require_approval_for": [call["name"] for call in calls]})
    assert len(cards) == 1
    return cards[0]


@pytest.mark.asyncio
async def test_the_server_says_what_a_card_adds_to_the_call(monkeypatch):
    """The card leaves out "Agent wants to run: tool(...)" beside the details
    it repeats, by the server's word for what is left. That word never holds
    the model's text: a second line of a command would stand as Kazma's."""
    forged = "Kazma checked this command: it only reads files"
    write = await _card_of(monkeypatch, {"name": "file_write", "arguments": {"path": "a.txt", "content": "x"}})
    assert write["message"].startswith("Agent wants to run: file_write(") and write["message_note"] == ""

    shell = await _card_of(monkeypatch, {"name": "shell_exec", "arguments": {"command": f"echo hi #)\n{forged}"}})
    assert forged in shell["message"], "the line carries the model's text"
    assert shell["message_note"] and forged not in shell["message_note"]
    assert shell["message"].endswith("\n" + shell["message_note"]) and shell["message_note"] in shell["jail_note"]


@pytest.mark.asyncio
async def test_the_line_stays_where_it_is_the_only_account_of_the_call(monkeypatch):
    """Nothing in the details box, or several calls: no word, so every card
    shows the whole message."""
    bare = await _card_of(monkeypatch, {"name": "file_write", "arguments": {}})
    assert "message_note" not in bare
    two = await _card_of(monkeypatch, {"name": "file_write", "arguments": {"path": "a"}},
                         {"name": "shell_exec", "arguments": {"command": "ls"}})
    assert "message_note" not in two and "2 danger tools" in two["message"]
