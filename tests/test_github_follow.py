"""Follow and unfollow on the linked GitHub account.

One card lists every login and nothing is followed before the owner
approves. The HTTP client is stood in for. Nothing here reaches the
network, a real token, or the running Kazma.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import subprocess
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import kazma_core.security.pinned_request as pinned
import kazma_gateway.routers.github_client as github_client
import pytest
from kazma_core.agent.tool_refusal import RefusedBeforeEffect
from kazma_core.safety.github_follow import (
    LACKS_FOLLOW,
    NO_ACCOUNT,
    UNREACHABLE,
    _NEEDS_CLASSIC,
    _decide_unknown,
    _follow_grant,
    _write_bound_s,
    approval_text,
    prepare_logins,
    render_receipt,
)
from kazma_core.spaces import scope
from kazma_skills.native.git_github_manager import tools

ROOT = Path(__file__).resolve().parents[1]
PLANTED = "ghp_PLANTED/CONTROLTOKEN123456"
OTHER = "ghp_OTHERSPACE/CONTROLTOKEN999"
OWN = "ghp_SPACEAONLY/CONTROLTOKEN123"


class _Clock:
    """A monotonic clock whose sleep is the recorded gap. Tests never wait."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(float(seconds))
        self.now += float(seconds)


@pytest.fixture(autouse=True)
def _instant_writes(monkeypatch) -> _Clock:
    clock = _Clock()
    monkeypatch.setattr("kazma_core.safety.github_follow.time.monotonic", clock.monotonic)
    monkeypatch.setattr("kazma_core.safety.github_follow.asyncio.sleep", clock.sleep)
    return clock


def _patch(monkeypatch, fake, token: str) -> None:
    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setattr(github_client, "get_github_token", lambda: token)
    monkeypatch.setattr(pinned, "pinned_request", fake)


def _allow(scopes: str = "repo, user:follow"):
    return httpx.Response(200, json={"login": "octocat"}, headers={"X-OAuth-Scopes": scopes})


class _Tracer:
    def trace_tool_execution(self, *args: Any, **kwargs: Any) -> None:
        return None


class _Exec:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(name)
        return {"content": "ok", "is_error": False}


# ── the list, before any request ────────────────────────────────────────


def test_one_bad_login_refuses_the_whole_call():
    plan, problem = prepare_logins(["octocat", "ab--cd"])
    assert plan is None and problem is not None
    assert "ab--cd" in problem and "Nothing was changed" in problem
    assert "لم يتغير شيء" in problem
    for bad in ("-ab", "ab-", "ab--cd", "has_under", "a" * 40, ""):
        plan, problem = prepare_logins([bad])
        assert plan is None and problem is not None
    plan, problem = prepare_logins(["a", "a-b", "Z9"])
    assert problem is None and plan is not None and plan.act == ("a", "a-b", "Z9")
    plan, problem = prepare_logins(["Alice", "alice", "ALICE"])
    assert plan is not None and plan.act == ("Alice",) and plan.extra == 0
    bare, bare_problem = prepare_logins("octocat")
    assert bare_problem is None and bare is not None
    assert bare.act == ("octocat",) and bare.extra == 0
    folded, folded_problem = prepare_logins(["octocat"] * 60)
    assert folded_problem is None and folded is not None
    assert folded.act == ("octocat",) and folded.extra == 0
    assert prepare_logins([])[0] is None
    assert prepare_logins(["ok", 3])[0] is None


def test_the_no_account_sentence_is_the_reads_sentence():
    assert tools._NO_ACCOUNT == NO_ACCOUNT
    assert "this space has no GitHub account connected" in NO_ACCOUNT


def test_a_shown_scope_is_a_whole_scope():
    allowed = httpx.Headers({"X-OAuth-Scopes": "repo, user:follow"})
    assert _follow_grant("gho_example", 200, allowed) is None
    assert _follow_grant("ghp_example", 200, httpx.Headers({"X-OAuth-Scopes": "repo, user"})) is None
    assert _follow_grant("gho_example", 200, httpx.Headers({"X-OAuth-Scopes": "repo"})) == LACKS_FOLLOW
    assert _follow_grant("gho_example", 200, httpx.Headers({"X-OAuth-Scopes": "repo, read:user"})) == LACKS_FOLLOW
    assert _follow_grant("gho_example", 200, httpx.Headers({"X-OAuth-Scopes": ""})) == LACKS_FOLLOW
    # No X-OAuth-Scopes header. An installation token cannot follow as a
    # person: refused before the card. A fine-grained or app user token can
    # hold the Followers permission, which no header shows: GitHub decides at
    # the first write (live 2026-11-30: the owner's fine-grained token was
    # refused here although it could follow).
    assert _follow_grant("ghs_install", 200, httpx.Headers({})) == _NEEDS_CLASSIC
    assert _follow_grant("gho_noheader", 200, {}) == _NEEDS_CLASSIC
    assert _follow_grant("ghu_user", 200, {}) is None
    assert _follow_grant("github_pat_fine", 200, {}) is None
    assert "Sign in with GitHub" in _NEEDS_CLASSIC
    assert "classic token" in _NEEDS_CLASSIC
    assert "user:follow" in _NEEDS_CLASSIC
    assert "grant the follow permission" not in _NEEDS_CLASSIC
    assert "لم يتغير شيء" in _NEEDS_CLASSIC
    assert "grant the follow permission" in LACKS_FOLLOW
    assert _follow_grant("ghp_classic", 401, httpx.Headers({"X-OAuth-Scopes": "repo, user:follow"})) == LACKS_FOLLOW
    assert _follow_grant("gho_example", 503, httpx.Headers({})) == UNREACHABLE


def test_the_workspace_link_asks_for_follow():
    from urllib.parse import parse_qs, urlsplit

    from kazma_gateway.routers.github_client import _OAUTH_SCOPE, build_authorize_url

    assert _OAUTH_SCOPE == "repo user:follow"
    url = build_authorize_url("state", "https://example.test/cb")
    scope = parse_qs(urlsplit(url).query)["scope"]
    assert scope == ["repo user:follow"]
    page = (ROOT / "kazma-gateway" / "kazma_gateway" / "routers" / "github.py").read_text(encoding="utf-8")
    assert "user:follow" in page
    assert "scope <code>repo</code>)" not in page


# ── the card, then the act ──────────────────────────────────────────────


def _calls_of(records: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return records


@pytest.mark.asyncio
async def test_a_call_without_approval_sends_nothing_and_one_card_lists_every_login(monkeypatch):
    from kazma_core.agent.graph_builder import tool_worker_node
    from kazma_core.agent.state import initial_supervisor_state
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt

    seen: list[tuple[str, str]] = []

    async def fake(method, url, *, headers=None, **kwargs):
        seen.append((method.upper(), urlsplit(url).path))
        return _allow()

    _patch(monkeypatch, fake, OWN)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    cards: list[Any] = []

    def _card(payload):
        cards.append(payload)
        return {"approved": False}

    monkeypatch.setattr("langgraph.types.interrupt", _card, raising=False)
    state = initial_supervisor_state()
    state["tool_calls_pending"] = [{
        "id": "f1", "name": "github_follow",
        "arguments": {"users": ["octocat", "hubot", "defunkt"]},
    }]
    executor = _Exec()
    await tool_worker_node(
        state, tool_executor=executor, tracer=_Tracer(),
        hitl_config={"enabled": True, "require_approval_for": []},
    )
    assert len(cards) == 1
    assert cards[0]["always_ask"] is True
    assert cards[0]["tool"] == "github_follow"
    assert executor.calls == []
    assert seen == [("GET", "/user")]
    lines = cards[0]["login_lines"]
    assert lines == cards[0]["tools"][0]["login_lines"]
    assert lines.splitlines()[0].startswith("Will follow these logins:")
    for login in ("octocat", "hubot", "defunkt"):
        assert "- " + login in lines
    text = _build_approval_prompt(cards[0], "th-follow")["text"]
    # The asking message said no language (``card_lang`` ""): the card is in
    # both, Arabic first, each language its own line.
    assert text.splitlines()[:2] == ["📢 متابعة مستخدمي جيت هاب هؤلاء — قد يراها الآخرون",
                                     "📢 Follow these GitHub users — others may see it"]
    for login in ("octocat", "hubot", "defunkt"):
        assert "- " + login in text
    assert "ستتم متابعة هذه الحسابات" in text
    labels = [b["text"] for row in text and cards[0] and _build_approval_prompt(cards[0], "th-follow")["markup"]["inline_keyboard"] for b in row]
    assert any("Follow" in label for label in labels)
    assert not any("task" in label.lower() for label in labels)


def test_the_card_names_the_first_fifty_and_counts_the_rest():
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt, _format_args_for_approval

    acted = ["u" + f"{i:02d}" + "x" * 36 for i in range(50)]
    held = "z" * 39
    users = [*acted, held]
    text = _format_args_for_approval("github_unfollow", {"users": users})
    for login in acted:
        assert "- " + login in text
    assert held not in text
    assert "and 1 more, not included" in text
    assert "و1 غيرها، غير مشمولة" in text
    assert "MORE CHARACTERS ARE NOT SHOWN" not in text
    prompt = _build_approval_prompt(
        {"tool": "github_unfollow", "args": {"users": users},
         "tools": [{"name": "github_unfollow"}]},
        "th-cap",
    )
    assert "Unfollow these GitHub users — others may see it" in prompt["text"]
    assert held not in prompt["text"]
    assert "and 1 more, not included" in prompt["text"]
    # The follow list uses the same budget as every other card. A short budget
    # says the rest is hidden; it does not grow a special path past the cut.
    clipped = _format_args_for_approval(
        "github_unfollow", {"users": users}, budget=80,
    )
    assert "MORE CHARACTERS ARE NOT SHOWN" in clipped
    assert held not in clipped
    # A non-follow payload still hits the budget cut. file_write has its own
    # content preview, so this control uses a tool that renders as JSON.
    cut = _format_args_for_approval("not_a_follow", {"note": "y" * 5000})
    assert "MORE CHARACTERS ARE NOT SHOWN" in cut


def test_the_pages_show_the_lines_the_card_already_rendered(monkeypatch):
    """The payload carries the lines. The pages display that string and invent none."""
    import kazma_ui.i18n.catalog.chat as chat

    monkeypatch.setitem(chat.TRANSLATIONS["chat.github_follow_heading"], "en", "EN-HEAD")
    monkeypatch.setitem(chat.TRANSLATIONS["chat.github_follow_heading"], "ar", "AR-HEAD")
    from kazma_core.safety.github_follow import FOLLOW_ACT_CAP, approval_text
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt

    assert FOLLOW_ACT_CAP == 50
    lines = approval_text("github_follow", {"users": ["octocat", "hubot"]})
    assert lines is not None
    assert lines.splitlines()[0] == "EN-HEAD / AR-HEAD"
    assert "- octocat" in lines and "- hubot" in lines
    assert "Will follow these logins:" not in lines
    prompt = _build_approval_prompt(
        {"tool": "github_follow", "args": {"users": ["octocat", "hubot"]},
         "login_lines": lines, "tools": [{"name": "github_follow", "login_lines": lines}]},
        "th-lines",
    )
    assert "EN-HEAD / AR-HEAD" in prompt["text"]
    assert "- octocat" in prompt["text"] and "- hubot" in prompt["text"]
    script = (
        "const fs = require('fs');\n"
        "const src = fs.readFileSync(process.argv[1], 'utf8');\n"
        "const found = src.match(/function receivedLoginLines\\(loginLines\\) \\{[\\s\\S]*?\\n  \\}/);\n"
        "if (!found) process.exit(2);\n"
        "eval(found[0]);\n"
        "const sample = 'EN-HEAD / AR-HEAD\\n- octocat\\n- hubot';\n"
        "if (receivedLoginLines(sample) !== sample) process.exit(3);\n"
        "if (receivedLoginLines('') !== null) process.exit(4);\n"
        "if (receivedLoginLines(null) !== null) process.exit(5);\n"
        "if (src.includes('Will follow these logins:')) process.exit(6);\n"
        "if (src.includes('GITHUB_FOLLOW_CAP')) process.exit(7);\n"
        "if (src.includes('\\u0633\\u062a\\u062a\\u0645 \\u0645\\u062a\\u0627\\u0628\\u0639\\u0629')) process.exit(8);\n"
    )
    for rel in (
        "kazma-ui/kazma_ui/static/js/chat.js",
        "kazma-ui/kazma_ui/static/js/hitl_approval.js",
    ):
        path = ROOT / rel
        subprocess.check_call(["node", "--check", str(path)])
        subprocess.check_call(["node", "-e", script, str(path)])


@pytest.mark.asyncio
async def test_a_missing_follow_permission_is_refused_before_the_card(monkeypatch):
    from kazma_core.agent.graph_builder import tool_worker_node
    from kazma_core.agent.state import initial_supervisor_state

    seen: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        seen.append(method.upper() + " " + urlsplit(url).path)
        return httpx.Response(200, json={"login": "octocat"}, headers={"X-OAuth-Scopes": "repo"})

    _patch(monkeypatch, fake, OWN)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    cards: list[Any] = []
    monkeypatch.setattr("langgraph.types.interrupt", lambda payload: cards.append(payload), raising=False)
    state = initial_supervisor_state()
    state["tool_calls_pending"] = [{
        "id": "f2", "name": "github_follow", "arguments": {"users": ["octocat"]},
    }]
    result = await tool_worker_node(
        state, tool_executor=_Exec(), tracer=_Tracer(),
        hitl_config={"enabled": True, "require_approval_for": []},
    )
    assert cards == []
    assert seen == ["GET /user"]
    done = result["tool_calls_done"]
    assert done[0]["outcome"] == "policy"
    content = done[0]["content"]
    assert "lacks the follow permission" in content
    assert "حساب جيت هاب المرتبط لا يملك صلاحية المتابعة" in content
    assert "Workspace" in content
    assert "no approval was asked" in content
    assert "Error: Error:" not in content
    assert OWN not in content


@pytest.mark.asyncio
async def test_an_invalid_login_is_refused_before_anything(monkeypatch):
    from kazma_core.agent.graph_builder import tool_worker_node
    from kazma_core.agent.state import initial_supervisor_state

    seen: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        seen.append(url)
        return _allow()

    reads: list[str] = []

    def _token():
        reads.append("token")
        return OWN

    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setattr(github_client, "get_github_token", _token)
    monkeypatch.setattr(pinned, "pinned_request", fake)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    monkeypatch.setattr("langgraph.types.interrupt", lambda payload: {"approved": True}, raising=False)
    state = initial_supervisor_state()
    state["tool_calls_pending"] = [{
        "id": "f3", "name": "github_unfollow",
        "arguments": {"users": ["octocat", "ab--cd"]},
    }]
    result = await tool_worker_node(
        state, tool_executor=_Exec(), tracer=_Tracer(),
        hitl_config={"enabled": True, "require_approval_for": []},
    )
    assert seen == [] and reads == []
    content = result["tool_calls_done"][0]["content"]
    assert "ab--cd" in content and "Nothing was changed" in content
    assert "لم يتغير شيء" in content


@pytest.mark.asyncio
async def test_a_call_with_no_list_still_reaches_its_card(monkeypatch):
    """Empty arguments are how the always-ask card routing is checked.

    There is no login to refuse and no permission to read, so the card is
    made. The tool still refuses a missing list before any request.
    """
    from kazma_core.safety.github_follow import preflight_refusal

    seen: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        seen.append(url)
        return _allow()

    _patch(monkeypatch, fake, OWN)
    assert await preflight_refusal("github_follow", {}) is None
    assert await preflight_refusal("github_unfollow", {}) is None
    assert seen == []


@pytest.mark.asyncio
@pytest.mark.parametrize("users", [[], ["ok", 1], [""]])
async def test_a_bad_list_is_refused_before_any_request(monkeypatch, users):
    seen: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        seen.append(url)
        return _allow()

    _patch(monkeypatch, fake, OWN)
    with pytest.raises(RefusedBeforeEffect) as raised:
        await tools.github_follow(users)  # type: ignore[arg-type]
    assert seen == []
    assert "Nothing was changed" in str(raised.value)
    assert OWN not in str(raised.value)


@pytest.mark.asyncio
async def test_the_receipt_says_what_happened_to_each_login(monkeypatch):
    seen: list[tuple[str, str]] = []

    async def fake(method, url, *, headers=None, **kwargs):
        path = urlsplit(url).path
        seen.append((method.upper(), path))
        assert (headers or {}).get("Authorization") == "Bearer " + OWN
        verb = method.upper()
        if path == "/user":
            return _allow()
        if verb == "GET" and path == "/user/following/ada":
            return httpx.Response(204)
        if verb == "GET" and path == "/user/following/bea":
            return httpx.Response(404)
        if verb == "PUT" and path == "/user/following/bea":
            return httpx.Response(204)
        if verb == "GET" and path == "/users/cara":
            return httpx.Response(404)
        if verb == "GET" and path == "/user/following/cara":
            return httpx.Response(404)
        if verb == "DELETE" and path == "/user/following/dot":
            return httpx.Response(204)
        if verb == "GET" and path == "/user/following/dot":
            return httpx.Response(204)
        return httpx.Response(500)

    _patch(monkeypatch, fake, OWN)
    followed = await tools.github_follow(["ada", "bea"])
    assert "- ada: already" in followed
    assert "- bea: followed" in followed
    assert '"status": "followed"' in followed
    assert not followed.startswith("Error")
    assert ("PUT", "/user/following/ada") not in seen
    assert ("PUT", "/user/following/bea") in seen

    seen.clear()
    left = await tools.github_unfollow(["cara", "dot"])
    assert "- cara: not found" in left
    assert "- dot: unfollowed" in left
    assert ("DELETE", "/user/following/cara") not in seen
    assert ("DELETE", "/user/following/dot") in seen
    assert OWN not in followed and OWN not in left


@pytest.mark.asyncio
async def test_the_rest_past_fifty_are_a_count_and_not_sent(monkeypatch):
    seen: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        path = urlsplit(url).path
        seen.append(method.upper() + " " + path)
        if path == "/user":
            return _allow()
        if method.upper() == "GET":
            return httpx.Response(404)
        return httpx.Response(204)

    _patch(monkeypatch, fake, OWN)
    users = [f"u{i:03d}" for i in range(101)]
    result = await tools.github_follow(users)
    puts = [line for line in seen if line.startswith("PUT ")]
    assert len(puts) == 50
    assert "PUT /user/following/u050" not in seen
    assert "u050" not in result
    assert "u100" not in result
    assert "- u049: followed" in result
    assert "and 51 more, not included" in result
    assert "و51 غيرها، غير مشمولة" in result


@pytest.mark.asyncio
async def test_a_missing_permission_on_the_tool_sends_no_follow(monkeypatch):
    seen: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        seen.append(method.upper())
        return httpx.Response(200, json={"login": "me"}, headers={"X-OAuth-Scopes": "repo"})

    _patch(monkeypatch, fake, OWN)
    with pytest.raises(RefusedBeforeEffect) as raised:
        await tools.github_follow(["octocat"])
    assert seen == ["GET"]
    text = str(raised.value)
    assert text == LACKS_FOLLOW
    assert "401" not in text
    assert OWN not in text


@pytest.mark.asyncio
async def test_github_unreachable_is_not_a_bare_failure(monkeypatch):
    seen: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        seen.append(method.upper())
        raise TimeoutError("slow")

    _patch(monkeypatch, fake, OWN)
    with pytest.raises(RefusedBeforeEffect) as raised:
        await tools.github_unfollow(["octocat"])
    assert seen == ["GET"]
    text = str(raised.value)
    assert text == UNREACHABLE
    assert "lacks the follow permission" not in text
    assert "لم يتغير شيء" in text


@pytest.mark.asyncio
async def test_the_token_is_absent_from_the_answer_and_the_log(monkeypatch, caplog):
    async def fake(method, url, *, headers=None, **kwargs):
        assert headers["Authorization"] == "Bearer " + PLANTED
        body = '{"echo":"' + PLANTED + '","encoded":"' + PLANTED.replace("/", "%2F") + '"}'
        if urlsplit(url).path == "/user":
            return httpx.Response(200, text=body, headers={"X-OAuth-Scopes": "user:follow"})
        if method.upper() == "GET":
            return httpx.Response(404, text=body)
        return httpx.Response(204, text=body)

    _patch(monkeypatch, fake, PLANTED)
    with caplog.at_level(logging.DEBUG):
        result = await tools.github_follow(["octocat"])
    assert PLANTED not in result
    assert PLANTED.replace("/", "%2F") not in result
    assert PLANTED not in caplog.text
    assert "- octocat: followed" in result


@pytest.mark.asyncio
async def test_another_spaces_token_is_never_read(monkeypatch):
    seen: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        seen.append((headers or {}).get("Authorization", ""))
        return _allow()

    monkeypatch.setattr(scope, "_enforced", True)
    monkeypatch.setattr(pinned, "pinned_request", fake)
    monkeypatch.setenv("GITHUB_TOKEN", OTHER)
    monkeypatch.setenv("GITHUB_PAT", OTHER)
    monkeypatch.setattr(github_client, "get_github_token", lambda: "")
    with scope.bind_scope("space-a-read", "person-a"):
        with pytest.raises(RefusedBeforeEffect) as raised:
            await tools.github_follow(["octocat"])
    assert seen == []
    assert OTHER not in str(raised.value)
    assert "no GitHub account connected" in str(raised.value)

    seen.clear()
    monkeypatch.setattr(github_client, "get_github_token", lambda: OWN)
    with scope.bind_scope("space-a-read", "person-a"):
        result = await tools.github_follow(["octocat"])
    assert seen and seen[0] == "Bearer " + OWN
    assert OTHER not in result and OWN not in result


def _age_started(action: str, login: str, *, space: str = "default") -> None:
    """Backdate a started row past the write's bound so a later read may settle it."""
    from kazma_core.paths import tool_effects_db

    effect_id = _effect_id(action, login, space=space)
    with sqlite3.connect(tool_effects_db()) as conn:
        conn.execute(
            "UPDATE tool_effects SET started_at = 0 WHERE effect_id = ?",
            (effect_id,),
        )


def _effect_id(action: str, login: str, attempt: int = 1, space: str = "default") -> str:
    base = "github-follow:" + space + ":" + action + ":" + login.casefold()
    return base if attempt <= 1 else base + ":" + str(attempt)


def _effects() -> dict[str, tuple[str, str]]:
    from kazma_core.paths import tool_effects_db

    with sqlite3.connect(tool_effects_db()) as conn:
        rows = conn.execute(
            "SELECT effect_id, state, COALESCE(result_json, '') FROM tool_effects",
        ).fetchall()
    return {str(row[0]): (str(row[1]), str(row[2])) for row in rows}


class _GitHub:
    """A stand-in. ``following`` and ``write`` map a login to a status or an exception."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.following: dict[str, Any] = {}
        self.write: dict[str, Any] = {}
        self.users: dict[str, Any] = {}
        self.hold_first_write = False
        self.release_write = asyncio.Event()
        self.write_started = asyncio.Event()
        self._held_write = False

    async def __call__(self, method, url, *, headers=None, **kwargs):
        path = urlsplit(url).path
        verb = method.upper()
        self.calls.append((verb, path))
        if (headers or {}).get("Authorization") != "Bearer " + OWN:
            raise AssertionError("unexpected token")
        if path == "/user":
            return _allow()
        login = path.rsplit("/", 1)[-1]
        if verb == "GET" and path.startswith("/user/following/"):
            return self._answer(self.following.get(login, 404))
        if verb == "GET" and path.startswith("/users/"):
            return self._answer(self.users.get(login, 200))
        if verb in {"PUT", "DELETE"}:
            if self.hold_first_write and not self._held_write:
                self._held_write = True
                self.write_started.set()
                await self.release_write.wait()
            return self._answer(self.write.get(login, 204))
        return httpx.Response(500)

    @staticmethod
    def _answer(outcome: Any) -> httpx.Response:
        if isinstance(outcome, BaseException):
            raise outcome
        return httpx.Response(int(outcome))

    def writes(self) -> list[str]:
        return [path for verb, path in self.calls if verb in {"PUT", "DELETE"}]


def test_an_unknown_read_is_not_a_decision():
    assert _decide_unknown("follow", 204) == "already"
    assert _decide_unknown("follow", 404) == "resend"
    assert _decide_unknown("unfollow", 404) == "already"
    assert _decide_unknown("unfollow", 204) == "resend"
    for status in (None, 200, 401, 403, 500):
        assert _decide_unknown("follow", status) == "blocked"
        assert _decide_unknown("unfollow", status) == "blocked"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "login"),
    [(TimeoutError("dropped"), "droptime"), (500, "dropfive")],
)
async def test_a_dropped_write_is_unknown_and_the_receipt_stays_started(monkeypatch, failure, login):
    github = _GitHub()
    github.write[login] = failure
    _patch(monkeypatch, github, OWN)
    result = await tools.github_follow([login])
    assert "- " + login + ": unknown" in result
    assert "not repeated" in result
    assert "غير معروف" in result
    assert "failed" not in result
    assert '"status": "unknown"' in result
    assert github.writes() == ["/user/following/" + login]
    state, _body = _effects()[_effect_id("follow", login)]
    assert state == "started"


@pytest.mark.asyncio
async def test_a_later_read_that_shows_the_follow_completes_the_old_receipt(monkeypatch):
    github = _GitHub()
    github.write["keptuser"] = TimeoutError("dropped")
    _patch(monkeypatch, github, OWN)
    first = await tools.github_follow(["keptuser"])
    assert "- keptuser: unknown" in first
    assert _effects()[_effect_id("follow", "keptuser")][0] == "started"
    _age_started("follow", "keptuser")

    github.calls.clear()
    github.write.clear()
    github.following["keptuser"] = 204
    second = await tools.github_follow(["keptuser"])
    assert "- keptuser: already" in second
    assert github.writes() == []
    state, body = _effects()[_effect_id("follow", "keptuser")]
    assert state == "completed"
    assert '"status": "followed"' in body
    assert '"method": "GET"' in body and '"status": 204' in body


@pytest.mark.asyncio
async def test_a_later_read_that_shows_no_follow_sends_once_under_a_new_receipt(monkeypatch):
    github = _GitHub()
    github.write["missuser"] = TimeoutError("dropped")
    _patch(monkeypatch, github, OWN)
    await tools.github_follow(["missuser"])
    _age_started("follow", "missuser")
    github.calls.clear()
    github.write["missuser"] = 204
    github.following["missuser"] = 404
    second = await tools.github_follow(["missuser"])
    assert "- missuser: followed" in second
    assert github.writes() == ["/user/following/missuser"]
    old_state, old_body = _effects()[_effect_id("follow", "missuser")]
    assert old_state == "completed"
    assert '"status": "not done"' in old_body
    assert '"method": "GET"' in old_body and '"status": 404' in old_body
    new_state, new_body = _effects()[_effect_id("follow", "missuser", 2)]
    assert new_state == "completed"
    assert '"status": "followed"' in new_body


@pytest.mark.asyncio
async def test_a_known_follow_can_be_sent_again_when_the_read_says_it_is_gone(monkeypatch):
    github = _GitHub()
    _patch(monkeypatch, github, OWN)
    first = await tools.github_follow(["fastuser"])
    assert "- fastuser: followed" in first
    github.calls.clear()
    second = await tools.github_follow(["fastuser"])
    assert "- fastuser: followed" in second
    assert github.writes() == ["/user/following/fastuser"]
    assert _effects()[_effect_id("follow", "fastuser")][0] == "completed"


@pytest.mark.asyncio
async def test_a_failed_read_blocks_and_sends_nothing(monkeypatch):
    github = _GitHub()
    github.write["blinduser"] = TimeoutError("dropped")
    _patch(monkeypatch, github, OWN)
    await tools.github_follow(["blinduser"])
    _age_started("follow", "blinduser")
    github.calls.clear()
    github.following["blinduser"] = TimeoutError("unread")
    second = await tools.github_follow(["blinduser"])
    assert "- blinduser: blocked" in second
    assert "could not be checked" in second
    assert "متوقف" in second
    assert "failed" not in second
    assert github.writes() == []
    assert [path for verb, path in github.calls if verb == "GET" and path.endswith("/blinduser")] == [
        "/user/following/blinduser",
    ]
    assert _effects()[_effect_id("follow", "blinduser")][0] == "started"


@pytest.mark.asyncio
async def test_without_the_read_an_unknown_receipt_sends_nothing(monkeypatch):
    """The control: the same unknown receipt, with the read step removed, sends nothing."""
    github = _GitHub()
    github.write["noreaduser"] = TimeoutError("dropped")
    _patch(monkeypatch, github, OWN)
    await tools.github_follow(["noreaduser"])
    _age_started("follow", "noreaduser")
    github.calls.clear()

    async def no_read(action: str, login: str, token: str) -> None:
        return None

    monkeypatch.setattr(tools, "_relation", no_read)
    second = await tools.github_follow(["noreaduser"])
    assert "- noreaduser: blocked" in second
    assert github.writes() == []
    assert not any(path.endswith("/noreaduser") for _verb, path in github.calls)
    assert _effects()[_effect_id("follow", "noreaduser")][0] == "started"


@pytest.mark.asyncio
async def test_a_dropped_unfollow_is_unknown_until_a_read_shows_it_landed(monkeypatch):
    github = _GitHub()
    github.following["goneuser"] = 204
    github.write["goneuser"] = TimeoutError("dropped")
    _patch(monkeypatch, github, OWN)
    first = await tools.github_unfollow(["goneuser"])
    assert "- goneuser: unknown" in first
    assert "failed" not in first
    assert github.writes() == ["/user/following/goneuser"]
    assert _effects()[_effect_id("unfollow", "goneuser")][0] == "started"
    _age_started("unfollow", "goneuser")

    github.calls.clear()
    github.write.clear()
    github.following["goneuser"] = 404
    second = await tools.github_unfollow(["goneuser"])
    assert "- goneuser: already" in second
    assert github.writes() == []
    state, body = _effects()[_effect_id("unfollow", "goneuser")]
    assert state == "completed"
    assert '"status": "unfollowed"' in body
    assert '"status": 404' in body


def test_a_started_receipt_is_not_released():
    from kazma_core.agent.effect_journal import EffectUncertain, _EffectJournal
    from kazma_core.paths import tool_effects_db

    journal = _EffectJournal(tool_effects_db())
    effect_id = "github-follow:default:follow:stayput"
    digest = "b" * 64
    assert journal.begin(effect_id, digest, "github-follow", "github_follow", space="default") is None
    assert journal.release_known(effect_id) is False
    with pytest.raises(EffectUncertain):
        journal.begin(effect_id, digest, "github-follow", "github_follow", space="default")
    journal.finish(effect_id, {"login": "stayput", "status": "followed"})
    assert journal.release_known(effect_id) is True
    assert journal.begin(effect_id, digest, "github-follow", "github_follow", space="default") is None
    journal.finish(effect_id, {"login": "stayput", "status": "followed"})
    journal.release_known(effect_id)


@pytest.mark.asyncio
async def test_follow_back_suggests_a_count_and_does_not_act(monkeypatch):
    methods: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        methods.append(method.upper())
        path = urlsplit(url).path.rstrip("/")
        if path.endswith("/following"):
            body = [{"login": "Ada"}, {"login": "Bea"}]
        else:
            body = [{"login": "Ada"}, {"login": "Bea"}]
        return httpx.Response(200, json=body)

    _patch(monkeypatch, fake, OWN)
    result = await tools.github_follow_back("octocat")
    assert "unfollow these" not in result
    assert set(methods) == {"GET"}


@pytest.mark.asyncio
async def test_a_bare_string_is_one_login(monkeypatch):
    github = _GitHub()
    _patch(monkeypatch, github, OWN)
    result = await tools.github_follow("octocat")
    assert "- octocat: followed" in result
    assert github.writes() == ["/user/following/octocat"]


@pytest.mark.asyncio
async def test_writes_wait_at_least_point_eight_seconds(_instant_writes, monkeypatch):
    github = _GitHub()
    _patch(monkeypatch, github, OWN)
    result = await tools.github_follow(["pacea", "paceb", "pacec"])
    assert "- pacea: followed" in result and "- pacec: followed" in result
    assert _instant_writes.sleeps == [0.8, 0.8]
    assert github.writes() == [
        "/user/following/pacea",
        "/user/following/paceb",
        "/user/following/pacec",
    ]


@pytest.mark.asyncio
async def test_a_cut_call_keeps_receipts_already_written(monkeypatch):
    github = _GitHub()
    github.write["cutc"] = asyncio.CancelledError()
    _patch(monkeypatch, github, OWN)
    with pytest.raises(asyncio.CancelledError):
        await tools.github_follow(["cuta", "cutb", "cutc"])
    effects = _effects()
    for login in ("cuta", "cutb"):
        state, body = effects[_effect_id("follow", login)]
        assert state == "completed"
        assert '"status": "followed"' in body
    assert effects[_effect_id("follow", "cutc")][0] == "started"
    assert github.writes() == [
        "/user/following/cuta",
        "/user/following/cutb",
        "/user/following/cutc",
    ]


@pytest.mark.asyncio
async def test_a_list_over_five_hundred_is_refused_before_the_card(monkeypatch):
    from kazma_core.agent.graph_builder import tool_worker_node
    from kazma_core.agent.state import initial_supervisor_state

    seen: list[str] = []
    reads: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        seen.append(url)
        return _allow()

    def _token() -> str:
        reads.append("token")
        return OWN

    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setattr(github_client, "get_github_token", _token)
    monkeypatch.setattr(pinned, "pinned_request", fake)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    cards: list[Any] = []
    monkeypatch.setattr(
        "langgraph.types.interrupt", lambda payload: cards.append(payload), raising=False,
    )
    users = [f"n{i:04d}" for i in range(501)]
    state = initial_supervisor_state()
    state["tool_calls_pending"] = [{
        "id": "too-many", "name": "github_follow", "arguments": {"users": users},
    }]
    result = await tool_worker_node(
        state, tool_executor=_Exec(), tracer=_Tracer(),
        hitl_config={"enabled": True, "require_approval_for": []},
    )
    assert cards == [] and seen == [] and reads == []
    content = result["tool_calls_done"][0]["content"]
    assert "500" in content
    assert "قائمة المتابعة" in content
    assert "n0000" not in content and "n0500" not in content
    assert OWN not in content

    named = list(users)
    named[3] = "ab--cd"
    state["tool_calls_pending"] = [{
        "id": "bad-long", "name": "github_unfollow", "arguments": {"users": named},
    }]
    refused = await tool_worker_node(
        state, tool_executor=_Exec(), tracer=_Tracer(),
        hitl_config={"enabled": True, "require_approval_for": []},
    )
    bad = refused["tool_calls_done"][0]["content"]
    assert "ab--cd" in bad and "Nothing was changed" in bad
    assert "500" not in bad
    assert seen == [] and reads == []


@pytest.mark.asyncio
async def test_no_bound_space_refuses_before_acting(monkeypatch):
    seen: list[str] = []
    reads: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        seen.append(url)
        return _allow()

    def _token() -> str:
        reads.append("token")
        return OWN

    monkeypatch.setattr(scope, "_enforced", True)
    monkeypatch.setattr(pinned, "pinned_request", fake)
    monkeypatch.setattr(github_client, "get_github_token", _token)
    monkeypatch.setenv("GITHUB_TOKEN", OTHER)
    monkeypatch.setenv("GITHUB_PAT", OTHER)
    with pytest.raises(RefusedBeforeEffect) as raised:
        await tools.github_follow(["octocat"])
    text = str(raised.value)
    assert seen == [] and reads == []
    assert OTHER not in text and OWN not in text
    assert "No space is bound" in text
    assert "لا توجد مساحة" in text


@pytest.mark.asyncio
async def test_a_receipt_is_filed_under_the_bound_space(monkeypatch):
    github = _GitHub()
    monkeypatch.setattr(scope, "_enforced", True)
    monkeypatch.setattr(pinned, "pinned_request", github)
    monkeypatch.setattr(github_client, "get_github_token", lambda: OWN)
    with scope.bind_scope("space-a-read", "person-a"):
        result = await tools.github_follow(["spaceuser"])
    assert "- spaceuser: followed" in result
    assert OWN not in result
    filed = _effect_id("follow", "spaceuser", space="space-a-read")
    assert _effects()[filed][0] == "completed"
    assert _effect_id("follow", "spaceuser") not in _effects()


@pytest.mark.asyncio
async def test_the_in_flight_bound_is_built_from_the_timeout_the_write_passes(monkeypatch):
    """The bound reads the number the PUT is given, not ``pinned_request``'s default.

    The write's timeout is raised to 40 s here. A receipt 30 s old is past the
    old 25 s bound but still inside this write's: it is in flight, so nothing
    is read, sent or settled.
    """
    import time as clock

    import kazma_core.safety.github_follow as follow
    from kazma_core.agent.effect_journal import _CONNECT_TIMEOUT_S
    from kazma_core.paths import tool_effects_db

    monkeypatch.setattr(follow, "REQUEST_TIMEOUT_S", 40.0, raising=False)
    given: list[tuple[str, str, Any]] = []
    github = _GitHub()
    github.write["slowpipe"] = TimeoutError("dropped")

    async def recording(method, url, *, headers=None, **kwargs):
        given.append((method.upper(), urlsplit(url).path, kwargs.get("timeout")))
        return await github(method, url, headers=headers, **kwargs)

    _patch(monkeypatch, recording, OWN)
    first = await tools.github_follow(["slowpipe"])
    assert "- slowpipe: unknown" in first
    assert [timeout for verb, _path, timeout in given if verb == "PUT"] == [40.0]
    assert {timeout for _verb, _path, timeout in given} == {40.0}
    assert _write_bound_s() == follow.WRITE_GAP_S + 40.0 + float(_CONNECT_TIMEOUT_S)

    with sqlite3.connect(tool_effects_db()) as conn:
        conn.execute(
            "UPDATE tool_effects SET started_at = ? WHERE effect_id = ?",
            (clock.time() - 30.0, _effect_id("follow", "slowpipe")),
        )
    given.clear()
    github.calls.clear()
    github.following["slowpipe"] = 404
    second = await tools.github_follow(["slowpipe"])
    assert "- slowpipe: blocked" in second
    assert github.writes() == []
    assert [path for verb, path, _t in given if path.endswith("/slowpipe")] == []
    assert _effects()[_effect_id("follow", "slowpipe")][0] == "started"


@asynccontextmanager
async def _always_owned(*_args: Any):
    """The login guard taken out: two processes do not share it."""
    yield True


async def _overlapped_follow(monkeypatch, login: str) -> tuple[_GitHub, str, str]:
    github = _GitHub()
    github.hold_first_write = True
    _patch(monkeypatch, github, OWN)
    first_task = asyncio.create_task(tools.github_follow([login]))
    await asyncio.wait_for(github.write_started.wait(), timeout=5)
    second = await tools.github_follow([login])
    github.release_write.set()
    first = await first_task
    return github, first, second


@pytest.mark.asyncio
async def test_a_follow_still_in_flight_blocks_the_other_call(monkeypatch):
    github, first, second = await _overlapped_follow(monkeypatch, "raceuser")
    assert github.writes() == ["/user/following/raceuser"]
    assert "- raceuser: blocked" in second
    assert "متوقف" in second
    assert "- raceuser: followed" in first
    state, body = _effects()[_effect_id("follow", "raceuser")]
    assert state == "completed"
    assert '"status": "followed"' in body
    assert '"status": "not done"' not in body


@pytest.mark.asyncio
async def test_without_the_lock_and_the_age_check_the_same_race_sends_twice(monkeypatch, caplog):
    """The control: both guards removed, the reviewer's race sends two PUTs."""
    import kazma_core.safety.github_follow as follow

    monkeypatch.setattr(follow, "_login_section", _always_owned)
    monkeypatch.setattr(follow, "_started_in_flight", lambda *_args, **_kwargs: False)
    with caplog.at_level(logging.WARNING):
        github, first, second = await _overlapped_follow(monkeypatch, "racectrl")
    assert github.writes() == [
        "/user/following/racectrl",
        "/user/following/racectrl",
    ]
    assert "- racectrl: unknown" in first
    assert "- racectrl: followed" not in first
    assert "- racectrl: followed" in second
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert any("racectrl" in message and "action=follow" in message for message in warnings)
    assert OWN not in "\n".join(warnings)
    assert "ghp_" not in "\n".join(warnings)


# ── two callers on two event loops (another process, or another loop) ───


class _Wire:
    """GitHub for callers on separate event loops, each on its own thread.

    Each follow read is answered from what GitHub holds when it arrives.
    ``hold_put``: the first PUT waits for ``land_put``, then lands, and with
    ``drop_put`` its answer is lost (the caller's receipt stays started).
    ``hold_get_of``: that thread's first follow read is answered at once from
    GitHub's state, then held until ``release_get`` (a slow answer).
    """

    def __init__(self) -> None:
        self.following: set[str] = set()
        self.calls: list[tuple[str, str, str]] = []
        self.hold_put = False
        self.drop_put = False
        self.put_held = threading.Event()
        self.land_put = threading.Event()
        self.hold_get_of = ""
        self.get_held = threading.Event()
        self.release_get = threading.Event()
        self._lock = threading.Lock()
        self._puts = 0

    async def __call__(self, method, url, *, headers=None, **kwargs):
        verb, path = method.upper(), urlsplit(url).path
        who = threading.current_thread().name
        with self._lock:
            self.calls.append((who, verb, path))
        if (headers or {}).get("Authorization") != "Bearer " + OWN:
            raise AssertionError("unexpected token")
        if path == "/user":
            return _allow()
        login = path.rsplit("/", 1)[-1]
        if verb == "GET" and path.startswith("/user/following/"):
            status = 204 if login in self.following else 404
            if who == self.hold_get_of and not self.get_held.is_set():
                self.get_held.set()
                await asyncio.to_thread(self.release_get.wait, 10)
            return httpx.Response(status)
        if verb == "GET" and path.startswith("/users/"):
            return httpx.Response(200)
        if verb == "PUT":
            with self._lock:
                self._puts += 1
                first = self._puts == 1
            if self.hold_put and first:
                self.put_held.set()
                await asyncio.to_thread(self.land_put.wait, 10)
                self.following.add(login)
                if self.drop_put:
                    raise TimeoutError("the answer was lost")
                return httpx.Response(204)
            self.following.add(login)
            return httpx.Response(204)
        if verb == "DELETE":
            self.following.discard(login)
            return httpx.Response(204)
        return httpx.Response(500)

    def sent(self, verb: str, login: str) -> list[str]:
        return [who for who, v, path in self.calls if v == verb and path == "/user/following/" + login]


class _Caller(threading.Thread):
    """One tool call on its own event loop, as another process or loop runs it."""

    def __init__(self, name: str, make: Any) -> None:
        super().__init__(name=name, daemon=True)
        self._make = make
        self.result: str | None = None
        self.error: BaseException | None = None

    def run(self) -> None:
        try:
            self.result = asyncio.run(self._make())
        except BaseException as exc:  # noqa: BLE001 -- reported by the test
            self.error = exc


def _until(caller: _Caller, event: threading.Event) -> None:
    """Wait until *caller* reaches *event* or ends, whichever comes first."""
    for _ in range(1000):
        if event.is_set() or not caller.is_alive():
            return
        event.wait(0.01)
    raise AssertionError("the caller neither reached the point nor ended")


def _ended(*callers: _Caller) -> None:
    for caller in callers:
        caller.join(10)
        assert not caller.is_alive(), caller.name + " did not end"
        assert caller.error is None, repr(caller.error)


def test_a_slow_read_from_before_another_processs_put_is_not_evidence(monkeypatch):
    """The reviewer's race, on two event loops with the login guard out of reach.

    A's PUT is in flight. B's read of GitHub is answered (not following)
    before that PUT lands, and arrives late. A's PUT lands and its answer is
    lost, so A's receipt stays started; then the row passes the write's bound.
    Read after the GET, the receipt looked settled-by-read: B wrote it
    ``not done`` and sent a second PUT. Read before the GET, B finds a write
    in flight and stops without reading or sending.
    """
    import kazma_core.safety.github_follow as follow

    github = _Wire()
    github.hold_put = True
    github.drop_put = True
    github.hold_get_of = "caller-b"
    _patch(monkeypatch, github, OWN)
    monkeypatch.setattr(follow, "_login_section", _always_owned)

    a = _Caller("caller-a", lambda: tools.github_follow(["latereader"]))
    a.start()
    assert github.put_held.wait(10)
    b = _Caller("caller-b", lambda: tools.github_follow(["latereader"]))
    b.start()
    _until(b, github.get_held)
    github.land_put.set()
    a.join(10)
    _age_started("follow", "latereader")
    github.release_get.set()
    _ended(a, b)

    assert github.sent("PUT", "latereader") == ["caller-a"]
    assert "- latereader: unknown" in str(a.result)
    assert "- latereader: blocked" in str(b.result)
    assert github.sent("GET", "latereader") == ["caller-a"]
    state, body = _effects()[_effect_id("follow", "latereader")]
    assert state == "started"
    assert '"not done"' not in body

    # A later call reads the receipt, then GitHub: the lost PUT had landed.
    third = asyncio.run(tools.github_follow(["latereader"]))
    assert "- latereader: already" in third
    assert github.sent("PUT", "latereader") == ["caller-a"]
    state, body = _effects()[_effect_id("follow", "latereader")]
    assert state == "completed"
    assert '"status": "followed"' in body and '"status": 204' in body


def test_a_read_from_before_another_processs_whole_follow_sends_nothing(monkeypatch):
    """The sibling with no unknown receipt: B reads the receipt (none) and
    GitHub (not following); A then begins, sends and finishes its follow;
    B's late answer is older than A's receipt, so B does not send."""
    import kazma_core.safety.github_follow as follow

    github = _Wire()
    github.hold_get_of = "caller-b"
    _patch(monkeypatch, github, OWN)
    monkeypatch.setattr(follow, "_login_section", _always_owned)

    b = _Caller("caller-b", lambda: tools.github_follow(["stalefresh"]))
    b.start()
    assert github.get_held.wait(10)
    a = _Caller("caller-a", lambda: tools.github_follow(["stalefresh"]))
    a.start()
    a.join(10)
    github.release_get.set()
    _ended(a, b)

    assert "- stalefresh: followed" in str(a.result)
    assert github.sent("PUT", "stalefresh") == ["caller-a"]
    assert "- stalefresh: followed" not in str(b.result)
    state, body = _effects()[_effect_id("follow", "stalefresh")]
    assert state == "completed" and '"status": "followed"' in body


class _CheckHeldOpen(set):
    """The first membership check stays open half a second, so a caller on
    another loop reaches the guard while the first is still inside it."""

    def __init__(self) -> None:
        super().__init__()
        self.inside = threading.Event()
        self._first = True

    def __contains__(self, key: object) -> bool:
        if self._first:
            self._first = False
            self.inside.set()
            import time as clock

            clock.sleep(0.5)
        return super().__contains__(key)


def test_two_event_loops_in_one_process_take_one_login_in_turn(monkeypatch):
    """The guard is a thread lock: a call on a second loop waits for the
    check-and-add and then sees the login held. The asyncio lock it was left
    the second loop waiting on a wake-up sent from the first loop's thread,
    which never reached it."""
    import kazma_core.safety.github_follow as follow

    held = _CheckHeldOpen()
    monkeypatch.setattr(follow, "_HELD_KEYS", held)
    github = _Wire()
    github.hold_put = True
    _patch(monkeypatch, github, OWN)

    a = _Caller("caller-a", lambda: tools.github_follow(["twoloops"]))
    a.start()
    assert held.inside.wait(10)
    b = _Caller("caller-b", lambda: tools.github_follow(["twoloops"]))
    b.start()
    b.join(10)
    assert not b.is_alive(), "the second loop never got past the guard"
    github.land_put.set()
    _ended(a, b)

    assert "- twoloops: followed" in str(a.result)
    assert "- twoloops: blocked" in str(b.result)
    assert github.sent("PUT", "twoloops") == ["caller-a"]
    assert [who for who, verb, path in github.calls if path.endswith("/twoloops")] == [
        "caller-a", "caller-a",
    ]
    assert len(held) == 0


def test_a_follow_in_flight_holds_an_unfollow_of_the_same_login(monkeypatch):
    """Follow and unfollow of one login share one key: both change the same
    edge and decide from the same read. With a key per action the unfollow
    read GitHub while the follow's PUT was still out and answered from it."""
    github = _Wire()
    github.hold_put = True
    _patch(monkeypatch, github, OWN)

    a = _Caller("caller-a", lambda: tools.github_follow(["oneedge"]))
    a.start()
    assert github.put_held.wait(10)
    b = _Caller("caller-b", lambda: tools.github_unfollow(["OneEdge"]))
    b.start()
    b.join(10)
    github.land_put.set()
    _ended(a, b)

    assert "- oneedge: followed" in str(a.result)
    assert "- OneEdge: blocked" in str(b.result)
    assert [who for who, _verb, path in github.calls if path.lower().endswith("/oneedge")] == [
        "caller-a", "caller-a",
    ]
    assert "oneedge" in github.following


def test_the_guard_is_one_key_per_login_whatever_the_action():
    from kazma_core.safety.github_follow import _section_key

    assert _section_key("default", "OctoCat") == _section_key("default", "octocat")
    assert _section_key("default", "octocat") != _section_key("space-b", "octocat")


# ── the receipt read sees committed rows ────────────────────────────────


def test_a_receipt_committed_after_the_log_check_is_seen(tmp_path, monkeypatch):
    """A send begins its receipt between the ``-wal`` check and the open.

    With no ``-wal`` at the check, ``immutable=1`` read the main file only and
    missed the row the writer had just committed into a new log. The read
    is always ``mode=ro`` now and sees it.
    """
    import time as clock

    from kazma_core.agent.effect_journal import _EffectJournal
    from kazma_core.safety.github_follow import _peek

    path = tmp_path / "tool_effects.db"
    _EffectJournal(path).prune_completed(days=1)
    assert path.is_file()
    assert not Path(str(path) + "-wal").exists()
    effect_id = "github-follow:default:follow:lateseen"
    real_connect = sqlite3.connect
    writers: list[sqlite3.Connection] = []

    def a_writer_first(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        if kwargs.get("uri") and not writers:
            writer = real_connect(path)
            writers.append(writer)
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute(
                "INSERT INTO tool_effects (effect_id, request_hash, thread_id, tool, state, started_at) "
                "VALUES (?, ?, 'github-follow', 'github_follow', 'started', ?)",
                (effect_id, "c" * 64, clock.time()),
            )
            writer.commit()
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", a_writer_first)
    try:
        row = _peek(str(path), effect_id)
    finally:
        monkeypatch.setattr(sqlite3, "connect", real_connect)
        for writer in writers:
            writer.close()
    assert writers, "the writer did not run"
    assert row is not None
    assert row[0] == "started"


@pytest.mark.asyncio
async def test_a_receipt_the_read_cannot_see_is_never_sent_twice(monkeypatch):
    """Why a missed row cannot send twice: a row whose transaction has not
    committed is invisible to every reader, so the read is not the arbiter.
    The send's receipt is one ``INSERT OR IGNORE`` under the write lock; it
    finds the started row and refuses. Here every receipt read misses."""
    import kazma_core.safety.github_follow as follow

    github = _GitHub()
    github.write["unseenrow"] = TimeoutError("dropped")
    _patch(monkeypatch, github, OWN)
    first = await tools.github_follow(["unseenrow"])
    assert "- unseenrow: unknown" in first
    github.calls.clear()
    github.write.clear()
    monkeypatch.setattr(follow, "_peek", lambda *_args, **_kwargs: None)
    second = await tools.github_follow(["unseenrow"])
    assert github.writes() == []
    assert "- unseenrow: followed" not in second
    assert _effects()[_effect_id("follow", "unseenrow")][0] == "started"


# ── a single card holds the whole list; only a batch card clips it ──────


def _longest_users() -> list[str]:
    """The longest list one call can carry: 39-character logins, as many as allowed."""
    from kazma_core.safety.github_follow import FOLLOW_LIST_MAX

    return [f"{index:03d}" + "x" * 36 for index in range(FOLLOW_LIST_MAX)]


class _Sent:
    def __init__(self) -> None:
        self.texts: list[str] = []

    async def send(self, message: Any) -> None:
        self.texts.append(str(getattr(message, "text", "")))


async def _chat_refuses(pending: dict[str, Any]) -> tuple[bool, list[str]]:
    from types import SimpleNamespace

    from kazma_gateway.agent_handler.hitl import _chat_approval_stopped

    manager = _Sent()
    stopped = await _chat_approval_stopped(
        SimpleNamespace(platform="telegram"), manager, {"chat_id": "1"}, "th-chat", pending,
        approved=True, is_task_grant=False,
    )
    return stopped, manager.texts


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["github_follow", "github_unfollow"])
async def test_a_single_follow_card_never_clips_only_a_batch_card_does(tool):
    from kazma_core.safety.github_follow import FOLLOW_ACT_CAP, FOLLOW_LIST_MAX
    from kazma_gateway.agent_handler import hitl

    users = _longest_users()
    lines = approval_text(tool, {"users": users})
    assert lines is not None
    extra = FOLLOW_LIST_MAX - FOLLOW_ACT_CAP
    assert f"and {extra} more, not included" in lines
    assert len(lines) < hitl._ARGS_BUDGET
    single = {"tool": tool, "args": {"users": users}, "login_lines": lines,
              "tools": [{"name": tool, "args": {"users": users}, "login_lines": lines}]}
    prompt = hitl._build_approval_prompt(single, "th-longest")
    assert "MORE CHARACTERS ARE NOT SHOWN" not in prompt["text"]
    assert "Reply: hitl approve" in prompt["text"]
    for login in users[:FOLLOW_ACT_CAP]:
        assert "- " + login in prompt["text"]
    assert not hitl._payload_follow_clipped(single)
    assert not hitl._payload_follow_clipped({"tool": tool, "args": {"users": users}})
    assert await _chat_refuses(single) == (False, [])

    batch = {"tool": tool, "tools": [
        {"name": tool, "args": {"users": users}, "login_lines": lines},
        {"name": "file_read", "args": {"path": "notes.txt"}},
    ]}
    batch_prompt = hitl._build_approval_prompt(batch, "th-batch")
    assert "MORE CHARACTERS ARE NOT SHOWN" in batch_prompt["text"]
    assert "Reply: hitl approve" not in batch_prompt["text"]
    assert hitl._payload_follow_clipped(batch)
    stopped, texts = await _chat_refuses(batch)
    assert stopped is True
    assert texts and "the login list is cut" in texts[0]


@pytest.mark.asyncio
async def test_control_a_larger_cap_clips_a_single_card_and_chat_refuses_it(monkeypatch):
    """The negative control: past the budget a single card does clip, the
    fit above fails, and the single-card check still refuses it from chat."""
    import kazma_core.safety.github_follow as follow
    from kazma_gateway.agent_handler import hitl

    monkeypatch.setattr(follow, "FOLLOW_ACT_CAP", 100)
    users = _longest_users()
    lines = approval_text("github_follow", {"users": users})
    assert lines is not None
    assert len(lines) > hitl._ARGS_BUDGET
    single = {"tool": "github_follow", "args": {"users": users}, "login_lines": lines,
              "tools": [{"name": "github_follow", "args": {"users": users}, "login_lines": lines}]}
    prompt = hitl._build_approval_prompt(single, "th-cap100")
    assert "MORE CHARACTERS ARE NOT SHOWN" in prompt["text"]
    assert "Reply: hitl approve" not in prompt["text"]
    assert hitl._payload_follow_clipped(single)
    assert (await _chat_refuses(single))[0] is True


@pytest.mark.asyncio
async def test_a_missing_catalog_still_renders_and_a_sent_follow_is_followed(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def guarded(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "kazma_ui.i18n.catalog.chat":
            raise ImportError(name)
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", guarded)
    card = approval_text("github_follow", {"users": ["octocat"]})
    assert card
    assert "octocat" in card
    assert "Will follow these logins:" in card
    assert "ستتم متابعة هذه الحسابات" in card
    receipt = render_receipt(
        "follow", [("octocat", "followed"), ("other", "unknown")], extra=0,
    )
    assert "- octocat: followed" in receipt
    assert "unknown" in receipt
    assert "غير معروف" in receipt
    github = _GitHub()
    _patch(monkeypatch, github, OWN)
    result = await tools.github_follow(["catuser"])
    assert "- catuser: followed" in result
    assert github.writes() == ["/user/following/catuser"]
    assert _effects()[_effect_id("follow", "catuser")][0] == "completed"


@pytest.mark.asyncio
async def test_journal_opens_leave_the_event_loop(monkeypatch):
    """The path resolve and the directory create run off the loop.

    Spying on ``sqlite3.connect`` passed on the old code: that open was
    already inside ``to_thread``. What sat on the loop was ``tool_effects_db``
    / ``data_dir`` (resolve and mkdir).
    """
    import kazma_core.paths as paths

    loop_thread = threading.get_ident()
    seen: list[int] = []
    real_db = paths.tool_effects_db
    real_dir = paths.data_dir

    def spy_db(*args, **kwargs):
        seen.append(threading.get_ident())
        return real_db(*args, **kwargs)

    def spy_dir(*args, **kwargs):
        seen.append(threading.get_ident())
        return real_dir(*args, **kwargs)

    monkeypatch.setattr(paths, "tool_effects_db", spy_db)
    monkeypatch.setattr(paths, "data_dir", spy_dir)
    github = _GitHub()
    _patch(monkeypatch, github, OWN)
    result = await tools.github_follow(["loopuser"])
    assert seen
    assert all(ident != loop_thread for ident in seen)
    assert "- loopuser: followed" in result
    assert github.writes() == ["/user/following/loopuser"]


def test_follow_and_unfollow_are_always_ask_outward_writes():
    from kazma_core.agent.graph_helpers import LONG_RUNNING_TOOLS
    from kazma_core.safety.call_preflight import PREFLIGHT_TOOLS
    from kazma_core.safety.hitl import ALWAYS_HITL_TOOLS, CANONICAL_DANGER_TOOLS, TOOL_TIERS
    from kazma_core.safety.public_actions import PUBLIC_ACTIONS
    from kazma_core.safety.side_effects import EffectKind, SemanticTier, get_effect_profile, is_read_only
    from kazma_core.spaces.features import FEATURES
    from kazma_core.spaces.tools import DEVELOPMENT, MEMBER_DEVELOPMENT
    from kazma_core.store_registry import TOOL_WRITES
    from kazma_core.swarm.safety import _ALWAYS_HITL_FALLBACK
    from kazma_ui.i18n.catalog import merged

    catalog = merged()
    assert LONG_RUNNING_TOOLS["github_follow"] == 900.0
    assert LONG_RUNNING_TOOLS["github_unfollow"] == 900.0
    for name, action in (("github_follow", "follow"), ("github_unfollow", "unfollow")):
        assert TOOL_TIERS[name] == "danger"
        assert name in CANONICAL_DANGER_TOOLS
        assert name in ALWAYS_HITL_TOOLS
        assert name in _ALWAYS_HITL_FALLBACK
        assert name in PUBLIC_ACTIONS
        assert name in PREFLIGHT_TOOLS
        assert name in DEVELOPMENT
        assert name in MEMBER_DEVELOPMENT
        assert name not in FEATURES["development"].tools
        profile = get_effect_profile(name)
        assert profile.effect is EffectKind.OUTBOUND
        assert profile.semantic_tier is SemanticTier.CRITICAL
        assert profile.act is None
        assert not is_read_only(name)
        write = TOOL_WRITES[name]
        assert write.targets == ("external:github", "tool_effects.db")
        assert set(write.readers) == {"github_read", "github_follow_back"}
        text = catalog["tool.desc." + name]
        assert "approv" in text["en"].lower()
        assert "موافق" in text["ar"]
        assert action in (getattr(tools, name).__doc__ or "")
        assert "approv" in (getattr(tools, name).__doc__ or "").lower()


# ── a token whose permission GitHub decides at the write ───────────────
# Live 2026-11-30: the owner's fine-grained token (Followers set) was refused
# before the card because no header shows that permission. Now the card is
# shown and GitHub decides; a 401/403 stops the batch with what to set.

FINE = "github_pat_demo_fine_grained"


def _no_scope_header(login: str = "octocat") -> httpx.Response:
    return httpx.Response(200, json={"login": login})


@pytest.mark.asyncio
async def test_a_fine_grained_token_reaches_the_card(monkeypatch):
    from kazma_core.safety.github_follow import preflight_refusal

    seen: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        seen.append(method.upper() + " " + urlsplit(url).path)
        return _no_scope_header()

    _patch(monkeypatch, fake, FINE)
    assert await preflight_refusal("github_follow", {"users": ["octocat"]}) is None
    assert seen == ["GET /user"]
    # Control: an installation token with no header is still refused there.
    _patch(monkeypatch, fake, "ghs_demo_installation")
    refused = await preflight_refusal("github_follow", {"users": ["octocat"]})
    assert refused is not None and "classic token" in refused


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [403, 401])
async def test_github_refusing_the_first_write_stops_the_batch(monkeypatch, answer):
    from kazma_core.safety.github_follow import REFUSED_BY_GITHUB

    seen: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        path = urlsplit(url).path
        seen.append(method.upper() + " " + path)
        if path == "/user":
            return _no_scope_header()
        if method.upper() == "GET":
            return httpx.Response(404)
        return httpx.Response(answer, json={"message": "Resource not accessible by personal access token"})

    _patch(monkeypatch, fake, FINE)
    result = await tools.github_follow(["ada", "bob", "cy"])
    puts = [line for line in seen if line.startswith("PUT ")]
    assert puts == ["PUT /user/following/ada"]
    assert "- ada: refused" in result
    assert "- bob: not sent" in result and "- cy: not sent" in result
    assert "Followers: Read and write" in result
    assert "user:follow" in result
    assert "المتابِعون: قراءة وكتابة" in result
    assert REFUSED_BY_GITHUB in result
    assert FINE not in result
    assert "Resource not accessible" not in result


@pytest.mark.asyncio
async def test_control_a_granted_fine_grained_token_follows_every_login(monkeypatch):
    seen: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        path = urlsplit(url).path
        seen.append(method.upper() + " " + path)
        if path == "/user":
            return _no_scope_header()
        if method.upper() == "GET":
            return httpx.Response(404)
        return httpx.Response(204)

    _patch(monkeypatch, fake, FINE)
    result = await tools.github_follow(["ada", "bob", "cy"])
    assert [line for line in seen if line.startswith("PUT ")] == [
        "PUT /user/following/ada", "PUT /user/following/bob", "PUT /user/following/cy",
    ]
    for login in ("ada", "bob", "cy"):
        assert "- " + login + ": followed" in result
    assert "not sent" not in result and "Followers: Read and write" not in result


@pytest.mark.asyncio
async def test_a_refused_read_stops_the_batch_before_any_write(monkeypatch):
    seen: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        path = urlsplit(url).path
        seen.append(method.upper() + " " + path)
        if path == "/user":
            return _no_scope_header()
        return httpx.Response(403)

    _patch(monkeypatch, fake, FINE)
    result = await tools.github_unfollow(["ada", "bob"])
    assert not any(line.startswith(("PUT ", "DELETE ")) for line in seen)
    assert seen.count("GET /user/following/ada") == 1
    assert "GET /user/following/bob" not in seen
    assert "- ada: refused" in result and "- bob: not sent" in result
