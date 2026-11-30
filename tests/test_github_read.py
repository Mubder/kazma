"""Read-only GitHub tools: pinned GET, the follow-back diff, no token leak.

The HTTP client is stood in for. Nothing here reaches the network or a
real GitHub account.
"""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

import httpx
import kazma_core.security.pinned_request as pinned
import kazma_gateway.routers.github_client as github_client
import pytest
from kazma_core.agent.tool_refusal import RefusedBeforeEffect
from kazma_core.spaces import scope
from kazma_skills.native.git_github_manager import tools

PLANTED = "ghp_PLANTED/CONTROLTOKEN123456"
OTHER = "ghp_OTHERSPACE/CONTROLTOKEN999"


def _patch_fetch(monkeypatch, fake, token: str):
    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setattr(github_client, "get_github_token", lambda: token)
    monkeypatch.setattr(pinned, "pinned_request", fake)


@pytest.mark.asyncio
async def test_pages_are_followed_to_the_end_and_capped(monkeypatch):
    calls: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        calls.append(url)
        if "page=2" in url:
            return httpx.Response(200, json=[{"login": "Bea"}])
        return httpx.Response(
            200,
            json=[{"login": "Ada"}],
            headers={"Link": '<https://api.github.com/users/octocat/following?page=2>; rel="next"'},
        )

    _patch_fetch(monkeypatch, fake, "ghp_linkedaccounttoken123")
    result = await tools.github_read("/users/octocat/following", max_pages=10)
    assert len(calls) == 2
    assert "per_page=100" in calls[0]
    assert "page=2" in calls[1]
    assert '"login":"Ada"' in result and '"login":"Bea"' in result
    assert "kazma:data" in result
    assert "ghp_linkedaccounttoken123" not in result

    calls.clear()

    async def one_page(method, url, *, headers=None, **kwargs):
        calls.append(url)
        return httpx.Response(
            200,
            json=[{"login": "Ada"}],
            headers={"Link": '<https://api.github.com/users/octocat/following?page=2>; rel="next"'},
        )

    _patch_fetch(monkeypatch, one_page, "ghp_linkedaccounttoken123")
    capped = await tools.github_read("/users/octocat/following", max_pages=1)
    assert len(calls) == 1
    assert "capped" in capped


@pytest.mark.asyncio
async def test_follow_back_diff_folds_case(monkeypatch):
    methods: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        methods.append(method.upper())
        path = urlsplit(url).path.rstrip("/")
        if path.endswith("/following"):
            body = [{"login": "Alice"}, {"login": "Bob"}]
        elif path.endswith("/followers"):
            body = [{"login": "alice"}, {"login": "Cara"}]
        else:
            body = {"login": "octocat"}
        return httpx.Response(200, json=body)

    _patch_fetch(monkeypatch, fake, "ghp_linkedaccounttoken123")
    result = await tools.github_follow_back("octocat")
    assert '"not_following_back":["Bob"]' in result
    assert '"not_followed_back":["Cara"]' in result
    assert '"following_count":2' in result
    assert '"followers_count":2' in result
    assert '"complete":true' in result
    assert "alice" not in result.casefold()
    assert "unfollow these 1" in result
    assert "هذه القراءة لم تغيّر شيئا" in result
    assert methods and set(methods) == {"GET"}


@pytest.mark.asyncio
async def test_no_token_says_unauthenticated_and_does_not_read_the_login(monkeypatch):
    calls: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        calls.append(url)
        assert "Authorization" not in (headers or {})
        return httpx.Response(200, json={"login": "octocat"})

    _patch_fetch(monkeypatch, fake, "")
    monkeypatch.setenv("GITHUB_TOKEN", PLANTED)
    monkeypatch.setenv("GITHUB_PAT", PLANTED)
    result = await tools.github_read("/users/octocat")
    assert calls == ["https://api.github.com/users/octocat"]
    assert "unauthenticated" in result
    assert "60 requests an hour" in result
    assert PLANTED not in result

    calls.clear()
    empty = await tools.github_follow_back("")
    assert calls == []
    assert "unauthenticated" in empty
    assert "60 requests an hour" in empty
    assert "cannot be read" in empty


@pytest.mark.asyncio
async def test_other_method_or_host_is_refused_before_any_request(monkeypatch):
    calls: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        calls.append(url)
        return httpx.Response(200, json={})

    _patch_fetch(monkeypatch, fake, "ghp_linkedaccounttoken123")
    with pytest.raises(RefusedBeforeEffect, match="Nothing was requested"):
        await tools._read_github("POST", "/user")
    with pytest.raises(RefusedBeforeEffect, match="Nothing was requested"):
        await tools.github_read("https://evil.example/users/octocat")
    with pytest.raises(RefusedBeforeEffect, match="Nothing was requested"):
        await tools.github_read("https://user:secret@api.github.com/user")
    with pytest.raises(RefusedBeforeEffect, match="Nothing was requested"):
        await tools.github_read("/user?access_token=" + PLANTED)
    assert calls == []


@pytest.mark.asyncio
async def test_planted_token_is_absent_from_the_answer_and_the_log(monkeypatch, caplog):
    async def fake(method, url, *, headers=None, **kwargs):
        assert headers["Authorization"] == "Bearer " + PLANTED
        encoded = PLANTED.replace("/", "%2F")
        body = '{"echo":"' + PLANTED + '","encoded":"' + encoded + '"}'
        return httpx.Response(200, text=body, headers={"X-Echo": PLANTED})

    _patch_fetch(monkeypatch, fake, PLANTED)
    with caplog.at_level(logging.DEBUG):
        result = await tools.github_read("/user")
    assert PLANTED not in result
    assert PLANTED.replace("/", "%2F") not in result
    assert "X-Echo" not in result
    assert PLANTED not in caplog.text
    assert "[redacted]" in result


@pytest.mark.asyncio
async def test_a_space_uses_its_own_token_and_never_anothers(monkeypatch):
    calls: list[tuple[str, str]] = []

    async def fake(method, url, *, headers=None, **kwargs):
        calls.append((url, (headers or {}).get("Authorization", "")))
        return httpx.Response(200, json={"login": "octocat"})

    monkeypatch.setattr(scope, "_enforced", True)
    monkeypatch.setattr(pinned, "pinned_request", fake)
    monkeypatch.setenv("GITHUB_TOKEN", OTHER)
    own = "ghp_SPACEAONLY/CONTROLTOKEN123"
    monkeypatch.setattr(github_client, "get_github_token", lambda: own)
    with scope.bind_scope("space-a-read", "person-a"):
        result = await tools.github_read("/users/octocat")
    assert calls and calls[0][1] == "Bearer " + own
    assert own not in result and OTHER not in result

    calls.clear()
    monkeypatch.setattr(github_client, "get_github_token", lambda: "")
    with scope.bind_scope("space-a-read", "person-a"):
        with pytest.raises(RefusedBeforeEffect, match="no GitHub account connected"):
            await tools.github_follow_back("")
    assert calls == []


_ALLOWED = (
    "/user",
    "/user/followers",
    "/user/following",
    "/user/following/octocat",
    "/user/following/git",
    "/user/starred",
    "/user/repos",
    "/user/orgs",
    "/user/subscriptions",
    "/users/octocat",
    "/users/git",
    "/users/keys",
    "/users/hooks",
    "/users/contents",
    "/users/emails",
    "/users/gists",
    "/users/octocat/followers",
    "/users/octocat/following",
    "/users/octocat/starred",
    "/users/octocat/repos",
    "/users/octocat/orgs",
    "/users/octocat/subscriptions",
    "/orgs/github",
    "/orgs/git",
    "/orgs/github/repos",
    "/orgs/github/public_members",
    "/search/users",
    "/search/repositories",
    "/repos/octocat/hello",
    "/repos/git/hello",
    "/repos/octocat/hello/stargazers",
    "/repos/octocat/hello/subscribers",
    "/repos/octocat/hello/forks",
    "/repos/octocat/hello/contributors",
    "/repos/octocat/hello/releases",
    "/repos/octocat/hello/tags",
    "/repos/octocat/hello/topics",
    "/repos/octocat/hello/languages",
)

_REFUSED = (
    "/user/emails",
    "/user/keys",
    "/user/gpg_keys",
    "/user/ssh_signing_keys",
    "/user/installations",
    "/repos/octocat/hello/contents",
    "/repos/octocat/hello/contents/README.md",
    "/repos/octocat/hello/git/trees/main",
    "/repos/octocat/hello/hooks",
    "/repos/octocat/hello/releases/1",
    "/gists",
    "/gists/abc",
    "/authorizations",
    "/user/following/octocat/emails",
    "/notifications",
    "/repos/octocat",
    "/user/following/octocat/extra",
    "/search/code",
    "/search/commits",
    "/users/octocat/events",
    "/users/octocat/received_events",
    "/orgs/github/audit-log",
    "/orgs/github/actions/secrets",
    "/orgs/github/members",
)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", _ALLOWED)
async def test_an_allowed_github_read_is_requested(monkeypatch, path):
    calls: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        calls.append(urlsplit(url).path)
        return httpx.Response(200, json={"login": "octocat"})

    _patch_fetch(monkeypatch, fake, "ghp_linkedaccounttoken123")
    await tools.github_read(path, max_pages=1)
    assert calls == [path]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", _REFUSED)
async def test_a_refused_github_read_sends_nothing(monkeypatch, path):
    calls: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        calls.append(url)
        return httpx.Response(200, json={})

    _patch_fetch(monkeypatch, fake, "ghp_linkedaccounttoken123")
    with pytest.raises(RefusedBeforeEffect) as raised:
        await tools.github_read(path)
    assert calls == []
    text = str(raised.value)
    assert "/user/following/{login}" in text
    assert "/search/users" in text
    assert "/search/repositories" in text
    assert "Anything else is refused." in text


@pytest.mark.asyncio
async def test_a_next_link_outside_the_allowlist_is_not_requested(monkeypatch):
    calls: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        calls.append(urlsplit(url).path)
        return httpx.Response(
            200,
            json={"login": "octocat"},
            headers={"Link": '<https://api.github.com/user/emails?page=2>; rel="next"'},
        )

    _patch_fetch(monkeypatch, fake, "ghp_linkedaccounttoken123")
    await tools.github_read("/user", max_pages=5)
    assert calls == ["/user"]
    assert "/user/emails" not in "".join(calls)


def _follow_back_result_is_partial(result: str, methods: list[str]) -> None:
    assert "following: partial" in result
    assert "followers: partial" in result
    assert '"following_partial":true' in result
    assert '"followers_partial":true' in result
    assert "unfollow these" not in result
    assert "إلغاء متابعة هذا العدد" not in result
    assert "لا يُقترح عدد" in result
    assert set(methods) == {"GET"}


@pytest.mark.asyncio
async def test_follow_back_page_error_marks_both_lists_partial(monkeypatch):
    methods: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        methods.append(method.upper())
        path = urlsplit(url).path.rstrip("/")
        if path.endswith("/following"):
            return httpx.Response(500, json={"message": "down"})
        if path.endswith("/followers"):
            return httpx.Response(200, json=[{"login": "Ada"}])
        return httpx.Response(200, json={"login": "octocat"})

    _patch_fetch(monkeypatch, fake, "ghp_linkedaccounttoken123")
    result = await tools.github_follow_back("octocat")
    _follow_back_result_is_partial(result, methods)


@pytest.mark.asyncio
async def test_follow_back_page_cap_marks_both_lists_partial(monkeypatch):
    methods: list[str] = []
    urls: list[str] = []
    monkeypatch.setattr(tools, "_FOLLOW_HARD", 1)

    async def fake(method, url, *, headers=None, **kwargs):
        methods.append(method.upper())
        urls.append(url)
        path = urlsplit(url).path.rstrip("/")
        if path.endswith("/following"):
            return httpx.Response(
                200,
                json=[{"login": "Ada"}],
                headers={
                    "Link": '<https://api.github.com/users/octocat/following?page=2>; rel="next"',
                },
            )
        if path.endswith("/followers"):
            return httpx.Response(200, json=[{"login": "Bea"}])
        return httpx.Response(200, json={"login": "octocat"})

    _patch_fetch(monkeypatch, fake, "ghp_linkedaccounttoken123")
    result = await tools.github_follow_back("octocat")
    _follow_back_result_is_partial(result, methods)
    assert not any("page=2" in url for url in urls)


# ── GitHub links the next page by number ──────────────────────────────
# Live 2026-11-30: the owner's follow-back stopped at exactly 100 of 142
# following and 136 followers. GitHub's Link header for page 2 of
# /users/NAME/following is /user/ID/following?per_page=100&page=2, and that
# shape was refused, so the walk stopped after one page on both lists.

_NUMBERED = {
    # Each numbered form and the named form whose lists it pages.
    "user": ("users/octocat", tools._USER_LISTS),
    "organizations": ("orgs/github", tools._ORG_LISTS),
    "repositories": ("repos/octocat/hello", tools._REPO_LISTS),
}


def _missing_numbered_pages() -> list[str]:
    """Every list a named form allows whose numbered next page is refused,
    and every numbered list the named form does NOT allow that is let in."""
    wrong: list[str] = []
    for form, (named, lists) in _NUMBERED.items():
        if not tools._read_path_allowed("/" + form + "/583231"):
            wrong.append("/" + form + "/583231 refused")
        for name in sorted(lists):
            assert tools._read_path_allowed("/" + named + "/" + name), named + "/" + name
            if not tools._read_path_allowed("/" + form + "/583231/" + name):
                wrong.append("/" + form + "/583231/" + name + " refused")
        for name in ("events", "received_events", "emails", "keys", "hooks", "contents",
                     "members", "audit-log", "actions"):
            if name not in lists and tools._read_path_allowed("/" + form + "/583231/" + name):
                wrong.append("/" + form + "/583231/" + name + " allowed")
    return wrong


def test_every_list_s_numbered_next_page_is_allowed_and_no_more():
    """The gate: enumerated from the allowlist's own sets, so a list added
    to a named form is checked for its numbered page too."""
    assert _missing_numbered_pages() == []
    for path in ("/user/abc/following", "/user/583231/following/octocat",
                 "/user/١٢٣/following", "/organizations/x1/repos",
                 "/repositories/583231/contents", "/user/583231/emails"):
        assert not tools._read_path_allowed(path), path


def test_control_the_gate_sees_a_refused_numbered_page(monkeypatch):
    """Negative control: with no numbered forms (the code before the fix),
    the gate names every refused numbered page."""
    monkeypatch.setattr(tools, "_NUMBERED_FORMS", {})
    wrong = _missing_numbered_pages()
    assert "/user/583231/following refused" in wrong
    assert "/organizations/583231/repos refused" in wrong
    assert "/repositories/583231/stargazers refused" in wrong


@pytest.mark.asyncio
async def test_follow_back_reads_the_pages_github_links_by_number(monkeypatch):
    """The live case: both lists span two pages and page 2 is linked by the
    account's number. Every page is read and the comparison is complete."""
    calls: list[str] = []

    async def fake(method, url, *, headers=None, **kwargs):
        calls.append(url)
        parts = urlsplit(url)
        path = parts.path.rstrip("/")
        second = "page=2" in parts.query
        for kind, first, rest in (("following", "Ada", "Bob"), ("followers", "Ada", "Cara")):
            if path.endswith("/" + kind):
                if second:
                    assert path == "/user/583231/" + kind, path
                    return httpx.Response(200, json=[{"login": rest}])
                return httpx.Response(
                    200,
                    json=[{"login": first}],
                    headers={"Link": "<https://api.github.com/user/583231/" + kind
                             + '?per_page=100&page=2>; rel="next", '
                             "<https://api.github.com/user/583231/" + kind
                             + '?per_page=100&page=2>; rel="last"'},
                )
        return httpx.Response(200, json={"login": "octocat", "id": 583231})

    _patch_fetch(monkeypatch, fake, "ghp_linkedaccounttoken123")
    result = await tools.github_follow_back("octocat")
    assert sum("page=2" in url for url in calls) == 2, calls
    assert '"complete":true' in result
    assert '"following_count":2' in result
    assert '"followers_count":2' in result
    assert '"not_following_back":["Bob"]' in result
    assert '"not_followed_back":["Cara"]' in result
    assert '"following_partial":false' in result
    assert '"followers_partial":false' in result
    assert "following: partial" not in result and "followers: partial" not in result
