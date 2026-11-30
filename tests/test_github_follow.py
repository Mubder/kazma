"""Follow and unfollow on the linked GitHub account.

One card lists every login and nothing is followed before the owner
approves. The HTTP client is stood in for. Nothing here reaches the
network, a real token, or the running Kazma.
"""

from __future__ import annotations

import logging
import sqlite3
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
    _follow_grant,
    prepare_logins,
)
from kazma_core.spaces import scope
from kazma_skills.native.git_github_manager import tools

ROOT = Path(__file__).resolve().parents[1]
PLANTED = "ghp_PLANTED/CONTROLTOKEN123456"
OTHER = "ghp_OTHERSPACE/CONTROLTOKEN999"
OWN = "ghp_SPACEAONLY/CONTROLTOKEN123"
HEADINGS = (
    "Will follow these logins:",
    "ستتم متابعة هذه الحسابات:",
    "Will unfollow these logins:",
    "ستُلغى متابعة هذه الحسابات:",
    "Will not change these logins (over the limit of 100):",
    "لن تُغيَّر هذه الحسابات (تجاوزت حد 100):",
)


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
    assert plan is not None and plan.act == ("Alice",)
    assert prepare_logins("octocat")[0] is None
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
    assert _follow_grant("ghs_install", 200, httpx.Headers({})) == LACKS_FOLLOW
    assert _follow_grant("ghu_user", 200, {}) == LACKS_FOLLOW
    assert _follow_grant("github_pat_fine", 200, {}) == LACKS_FOLLOW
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
    text = _build_approval_prompt(cards[0], "th-follow")["text"]
    assert text.startswith("📢 Follow these GitHub users — others may see it")
    for login in ("octocat", "hubot", "defunkt"):
        assert "- " + login in text
    assert "ستتم متابعة هذه الحسابات" in text
    labels = [b["text"] for row in text and cards[0] and _build_approval_prompt(cards[0], "th-follow")["markup"]["inline_keyboard"] for b in row]
    assert any("Follow" in label for label in labels)
    assert not any("task" in label.lower() for label in labels)


def test_the_card_names_every_login_past_the_chat_budget():
    from kazma_gateway.agent_handler.hitl import _build_approval_prompt, _format_args_for_approval

    acted = ["u" + f"{i:02d}" + "x" * 36 for i in range(100)]
    held = "z" * 39
    users = [*acted, held]
    text = _format_args_for_approval("github_unfollow", {"users": users})
    for login in acted:
        assert "- " + login in text
    assert held in text
    assert "Will not change these logins (over the limit of 100):" in text
    assert "لن تُغيَّر هذه الحسابات" in text
    assert len(text) > 3200
    assert "MORE CHARACTERS ARE NOT SHOWN" not in text
    prompt = _build_approval_prompt(
        {"tool": "github_unfollow", "args": {"users": users},
         "tools": [{"name": "github_unfollow"}]},
        "th-cap",
    )
    assert "Unfollow these GitHub users — others may see it" in prompt["text"]
    assert held in prompt["text"]
    # A non-follow payload still hits the budget cut. file_write has its own
    # content preview, so this control uses a tool that renders as JSON.
    cut = _format_args_for_approval("not_a_follow", {"note": "y" * 5000})
    assert "MORE CHARACTERS ARE NOT SHOWN" in cut


def test_every_card_surface_uses_the_same_login_list():
    for rel in (
        "kazma-ui/kazma_ui/static/js/chat.js",
        "kazma-ui/kazma_ui/static/js/hitl_approval.js",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        for heading in HEADINGS:
            assert heading in text, rel
        assert "GITHUB_FOLLOW_CAP = 100" in text
    from kazma_core.safety.github_follow import FOLLOW_ACT_CAP, _card_lines

    assert FOLLOW_ACT_CAP == 100
    plan, problem = prepare_logins(["octocat", "hubot"])
    assert problem is None and plan is not None
    shown = _card_lines("follow", plan)
    assert "Will follow these logins:" in shown
    assert "- octocat" in shown and "- hubot" in shown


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
@pytest.mark.parametrize("users", ["octocat", [], ["ok", 1], [""]])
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
async def test_the_rest_over_one_hundred_are_refused_and_not_sent(monkeypatch):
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
    assert len(puts) == 100
    assert "PUT /user/following/u100" not in seen
    assert "- u100: refused" in result
    assert "over the limit of 100" in result
    assert "تجاوزت حد 100" in result
    assert "- u000: followed" in result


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


@pytest.mark.asyncio
async def test_an_unknown_follow_is_not_retried_and_a_known_one_can_be_repeated(monkeypatch):
    puts: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        path = urlsplit(url).path
        if path == "/user":
            return _allow()
        if method.upper() == "GET":
            return httpx.Response(404)
        puts.append(path)
        if path.endswith("/slowuser"):
            raise TimeoutError("dropped")
        return httpx.Response(204)

    _patch(monkeypatch, fake, OWN)
    first = await tools.github_follow(["fastuser", "slowuser"])
    assert "- fastuser: followed" in first
    assert "- slowuser: failed" in first
    assert puts == ["/user/following/fastuser", "/user/following/slowuser"]

    from kazma_core.paths import tool_effects_db

    with sqlite3.connect(tool_effects_db()) as conn:
        row = conn.execute(
            "SELECT state FROM tool_effects WHERE effect_id = ?",
            ("github-follow:default:follow:slowuser",),
        ).fetchone()
    assert row is not None and row[0] == "started"

    puts.clear()
    second = await tools.github_follow(["fastuser", "slowuser"])
    assert "- fastuser: followed" in second
    assert "- slowuser: failed" in second
    assert puts == ["/user/following/fastuser"]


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


def test_follow_and_unfollow_are_always_ask_outward_writes():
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
        assert write.targets == ("external:github",)
        assert set(write.readers) == {"github_read", "github_follow_back"}
        text = catalog["tool.desc." + name]
        assert "approv" in text["en"].lower()
        assert "موافق" in text["ar"]
        assert action in (getattr(tools, name).__doc__ or "")
        assert "approv" in (getattr(tools, name).__doc__ or "").lower()
