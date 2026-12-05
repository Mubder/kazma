"""A refused page navigation is a page; an API call keeps its JSON (2026-12-05).

On live, Spaces enforced, a member signed in a browser tab that remembered
the owner's space. ``space_scope.js`` sent the tab to ``/chat?space=default``
and the tenant middleware refused it, as it must -- with the API's JSON,
which the browser showed as the page: ``{"ok":false,"error":"You are not a
member of that space.","code":"not_a_member"}``.

Every refusal the tenant middleware answers before a route runs is driven
here as a page and as an API call, through the real middleware and the real
identity store: a space the person is not in, a sign-in that is no account,
an account in no space, accounts that cannot be read, a page of Development
where the person has none. The page is HTML in the reader's language (the
catalog's words, the direction of its language) with one way out; the API
call's JSON is what it always was. The negative control answers the page as
an API call (the middleware before this change): the page check fails it.

A static gate holds the class: the middleware answers no refusal itself --
each goes through a helper that asks ``refusal_page.page_request`` -- with a
planted ``JSONResponse`` as its control. The page also says the person's
spaces (``<meta name="kazma-member-spaces">``), which ``space_scope.js``
checks before it sends a tab back to the space it remembers
(``tests/js/test_space_scope.js``, ``tests/e2e/test_remembered_space_browser.py``).
"""

from __future__ import annotations

import ast
import inspect
import re
import textwrap
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from kazma_core.config_store import get_config_store
from kazma_core.security import platform_rbac
from kazma_core.spaces import identity, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID
from kazma_ui import auth, refusal_page, space_binding
from kazma_ui.i18n import set_request_language, t

HEADER = space_binding.SPACE_HEADER
HTML = {"accept": "text/html,application/xhtml+xml"}


@pytest.fixture(autouse=True)
def _fresh_identity(monkeypatch):
    monkeypatch.delenv("KAZMA_PRODUCTION", raising=False)
    store = get_config_store()
    store.delete(identity.REGISTRY_KEY)
    monkeypatch.setattr(scope, "_enforced", True)
    yield
    store.delete(identity.REGISTRY_KEY)


@pytest.fixture
def people() -> dict[str, Any]:
    """Layla (her own space), Omar (his own) and Sam (in no space yet)."""
    layla = platform_rbac.create_local_user("layla", "password-number-1")
    omar = platform_rbac.create_local_user("omar", "password-number-2")
    sam = platform_rbac.create_local_user("sam", "password-number-3")
    ids = {a["name"]: a["id"] for a in identity.list_accounts()}
    identity.create_space("", created_by=OWNER_ACCOUNT_ID, personal_of=ids["layla"], space_id="layla-own")
    identity.create_space("", created_by=OWNER_ACCOUNT_ID, personal_of=ids["omar"], space_id="omar-own")

    def session(user: Any, name: str) -> dict[str, Any]:
        return {"username": name, "role": "operator", "user_id": user.user_id,
                "actor": "login", "source": "session"}

    return {"layla": session(layla, "layla"), "omar": session(omar, "omar"),
            "sam": session(sam, "sam"),
            "oidc": {"username": "ana", "role": "operator", "user_id": "sub-1",
                     "actor": "oidc", "source": "session"}}


def _app(monkeypatch: pytest.MonkeyPatch, principal: dict[str, Any] | None) -> TestClient:
    """The real tenant middleware, behind a language middleware as the app's
    (the ``kazma-lang`` cookie), in front of handlers that say they ran."""
    monkeypatch.setattr(auth, "get_request_principal", lambda request: principal)
    app = FastAPI()
    app.middleware("http")(auth.create_tenant_middleware())

    @app.middleware("http")
    async def language(request: Request, call_next):
        lang = request.cookies.get("kazma-lang")
        set_request_language(lang if lang in ("ar", "en") else "en")
        return await call_next(request)

    @app.api_route("/{rest:path}", methods=["GET", "POST"])
    def anything(rest: str) -> dict:
        return {"ran": rest}

    return TestClient(app)


def _is_a_page(answer: Any, lang: str) -> bool:
    """A page in *lang*: HTML, its language and direction, no JSON body."""
    kind = answer.headers.get("content-type", "")
    want_dir = "rtl" if lang == "ar" else "ltr"
    return (kind.startswith("text/html")
            and f'<html lang="{lang}" dir="{want_dir}">' in answer.text
            and 'id="space-refused"' in answer.text
            and '"ok":' not in answer.text and '"code"' not in answer.text)


def _link(answer: Any) -> str:
    found = re.search(r'<a class="btn btn-primary" href="([^"]*)">', answer.text)
    assert found, answer.text[:400]
    return found.group(1).replace("&amp;", "&")


# Each refusal: who asks, for which page and API call (a space named, or
# none), what the API call answers, the page's title key and its link.
CASES = {
    "not_a_member": ("layla", "/chat?space=omar-own", "/api/chat/sessions", "omar-own", 403,
                     "spaces.refused.not_member_title", "/chat?space=layla-own"),
    "owner_space": ("layla", f"/chat?space={OWNER_SPACE_ID}", "/api/chat/sessions", OWNER_SPACE_ID, 403,
                    "spaces.refused.not_member_title", "/chat?space=layla-own"),
    "no_account": ("oidc", "/chat", "/api/chat/sessions", None, 403,
                   "spaces.refused.no_account_title", "/login"),
    "no_space": ("sam", "/chat", "/api/auth/me", None, 403,
                 "spaces.refused.no_space_title", "/login"),
    "host_only": ("layla", "/ide", "/api/ide/tree", None, 403,
                  "spaces.refused.host_only_title", "/chat"),
}

API_CODES = {
    "not_a_member": ("not_a_member", "You are not a member of that space."),
    "owner_space": ("not_a_member", "You are not a member of that space."),
    "no_account": ("no_account", "This sign-in is not an account of this Kazma. Ask its admin for one."),
    "no_space": ("no_space", "This account is in no space yet."),
}


@pytest.mark.parametrize("lang", ["en", "ar"])
@pytest.mark.parametrize("case", sorted(CASES))
def test_a_refused_page_is_a_page_in_the_readers_language(monkeypatch, people, case, lang) -> None:
    who, page_path, _api, _named, status, title_key, link = CASES[case]
    with _app(monkeypatch, people[who]) as client:
        client.cookies.set("kazma-lang", lang)
        page = client.get(page_path, headers=HTML)
    assert page.status_code == status, page.text[:300]
    assert _is_a_page(page, lang), page.text[:400]
    assert t(title_key, lang) in page.text
    assert _link(page) == link, "the way out leads where the person may go"


@pytest.mark.parametrize("case", sorted(API_CODES))
def test_the_api_call_keeps_its_json(monkeypatch, people, case) -> None:
    who, _page, api, named, status, _title, _link_to = CASES[case]
    code, error = API_CODES[case]
    with _app(monkeypatch, people[who]) as client:
        answer = client.get(api, headers={HEADER: named} if named else {})
    assert answer.status_code == status
    assert answer.json() == {"ok": False, "error": error, "code": code}


def test_a_page_of_development_answers_the_api_its_json(monkeypatch, people) -> None:
    with _app(monkeypatch, people["layla"]) as client:
        answer = client.get("/api/ide/tree")
    assert answer.status_code == 403
    body = answer.json()
    assert body["ok"] is False and body["code"] == "host_only" and body["error"].startswith(
        "Not available in this space: ")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_accounts_that_cannot_be_read_are_a_page_that_tries_again(monkeypatch, people, lang) -> None:
    def unreadable() -> dict[str, Any]:
        raise identity.IdentityUnavailable("the store is away")

    monkeypatch.setattr(identity, "read_registry", unreadable)
    with _app(monkeypatch, people["layla"]) as client:
        client.cookies.set("kazma-lang", lang)
        page = client.get("/memory?tab=facts", headers=HTML)
        api = client.get("/api/chat/sessions")
    assert page.status_code == 503 and page.headers.get("retry-after") == "5"
    assert _is_a_page(page, lang), page.text[:400]
    assert _link(page) == "/memory?tab=facts", "try again is the same page"
    assert api.status_code == 503 and api.headers.get("retry-after") == "5"
    assert api.json() == {"ok": False, "error": "Accounts cannot be read right now. Try again.",
                          "code": "identity_unavailable"}


def test_the_refused_page_escapes_what_it_repeats(monkeypatch, people) -> None:
    def unreadable() -> dict[str, Any]:
        raise identity.IdentityUnavailable("away")

    monkeypatch.setattr(identity, "read_registry", unreadable)
    with _app(monkeypatch, people["layla"]) as client:
        page = client.get('/memory?q="><script>x</script>', headers=HTML)
    assert "<script>" not in page.text and '"><script' not in page.text
    href = refusal_page.refusal_page(title="t", text="<b>", link_href='/x?q="><i>', link_label="l",
                                     status_code=403, element_id="e", lang="en").body.decode()
    assert "<b>" not in href and "&lt;b&gt;" in href and 'href="/x?q=&quot;&gt;&lt;i&gt;"' in href
    away = refusal_page.refusal_page(title="t", text="x", link_href="//evil.example/", link_label="l",
                                     status_code=403, element_id="e", lang="en").body.decode()
    assert 'href="/"' in away, "a link is a path of this server"


def test_control_the_old_middleware_answered_the_page_with_json(monkeypatch, people) -> None:
    """Negative control: every request read as an API call (the middleware
    as it was) answers the member's page with the JSON live showed."""
    monkeypatch.setattr(refusal_page, "page_request", lambda method, path: False)
    with _app(monkeypatch, people["layla"]) as client:
        page = client.get(f"/chat?space={OWNER_SPACE_ID}", headers=HTML)
    assert page.status_code == 403
    assert not _is_a_page(page, "en")
    assert page.json() == {"ok": False, "error": "You are not a member of that space.",
                           "code": "not_a_member"}


@pytest.mark.parametrize(("method", "path", "page"), [
    ("GET", "/chat", True), ("HEAD", "/memory", True), ("GET", "/ide", True),
    ("GET", "/api/chat/sessions", False), ("POST", "/chat", False),
    ("GET", "/static/js/chat.js", False), ("GET", "/ws/chat/x", False), ("GET", "/health/live", False),
    # Machine-read paths (L3).
    ("GET", "/v1/models", False), ("GET", "/metrics", False), ("GET", "/openapi.json", False),
    ("GET", "/docs", False), ("GET", "/.well-known/agent-card.json", False),
])
def test_what_a_page_is(method, path, page) -> None:
    assert refusal_page.page_request(method, path) is page


def test_the_own_space_of_a_member_is_their_personal_one(people) -> None:
    assert space_binding.own_space_of(people["layla"]) == "layla-own"
    assert space_binding.own_space_of(people["sam"]) is None
    assert space_binding.own_space_of(people["oidc"]) is None
    assert space_binding.own_space_of(None) is None


def test_a_space_being_erased_is_not_among_the_members_spaces(people, monkeypatch) -> None:
    ids = {a["name"]: a["id"] for a in identity.list_accounts()}
    identity.create_space("Family", created_by=OWNER_ACCOUNT_ID, space_id="family")
    identity.add_member("family", ids["layla"])
    assert space_binding.member_space_ids(ids["layla"]) == ["layla-own", "family"]
    real = identity.spaces_of

    def erasing(account_id: str) -> list[dict[str, Any]]:
        return [dict(s, erasing_at="2026-12-05T00:00:00Z") if s["id"] == "family" else s
                for s in real(account_id)]

    monkeypatch.setattr(identity, "spaces_of", erasing)
    assert space_binding.member_space_ids(ids["layla"]) == ["layla-own"]


# ── The page says the person's spaces ────────────────────────────────────


def _member_spaces_meta(html: str) -> str:
    found = re.search(r'<meta name="kazma-member-spaces" content="([^"]*)"', html)
    assert found, "the page says the person's spaces"
    return found.group(1)


def test_a_page_says_the_persons_spaces(monkeypatch) -> None:
    from tests._secured_app import SECRET, secured_app

    app = secured_app(monkeypatch)
    identity.create_space("Family", created_by=OWNER_ACCOUNT_ID, space_id="family")
    monkeypatch.setattr(scope, "_enforced", True)  # the app's start read the stored switch
    client = TestClient(app)
    page = client.get("/chat?space=family", headers={"x-kazma-secret": SECRET})
    assert page.status_code == 200, page.text[:300]
    assert _member_spaces_meta(page.text).split() == [OWNER_SPACE_ID, "family"]


def test_not_enforced_a_page_says_no_spaces(monkeypatch) -> None:
    from tests._secured_app import SECRET, secured_app

    app = secured_app(monkeypatch)
    identity.create_space("Family", created_by=OWNER_ACCOUNT_ID, space_id="family")
    monkeypatch.setattr(scope, "_enforced", False)
    page = TestClient(app).get("/chat", headers={"x-kazma-secret": SECRET})
    assert page.status_code == 200 and _member_spaces_meta(page.text) == ""


# ── The class: the middleware answers no refusal itself ──────────────────

#: The helpers the tenant middleware returns a refusal through; each asks
#: whether the request is a page.
REFUSAL_HELPERS = {"_space_refusal", "_feature_off_response", "_tool_off_response"}


def _direct_answers(source: str) -> list[str]:
    """Responses *source*'s tenant middleware builds itself (``JSONResponse``,
    ``Response``, ``HTMLResponse``): each is a refusal a page could get."""
    tree = ast.parse(textwrap.dedent(source))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name in ("JSONResponse", "Response", "HTMLResponse", "PlainTextResponse"):
                found.append(f"line {node.lineno}: {name}")
    return found


def _helpers_returned(source: str) -> set[str]:
    tree = ast.parse(textwrap.dedent(source))
    return {getattr(node.value.func, "id", "") for node in ast.walk(tree)
            if isinstance(node, ast.Return) and isinstance(node.value, ast.Call)
            and getattr(node.value.func, "id", "").startswith("_")}


def test_the_tenant_middleware_answers_every_refusal_through_a_page_aware_helper() -> None:
    source = inspect.getsource(auth.create_tenant_middleware)
    assert _direct_answers(source) == []
    returned = _helpers_returned(source)
    assert returned and returned <= REFUSAL_HELPERS, returned
    for name in REFUSAL_HELPERS:
        helper = inspect.getsource(getattr(auth, name))
        assert "_answers_with_page" in helper or "page:" in helper, f"{name} never asks whether it is a page"


def test_control_a_planted_json_refusal_is_found() -> None:
    planted = textwrap.dedent('''
        async def tenant_middleware(request, call_next):
            if refused:
                return JSONResponse({"ok": False, "code": "not_a_member"}, status_code=403)
            return _space_refusal(request, "x", 403, "y")
    ''')
    assert _direct_answers(planted) == ["line 4: JSONResponse"]
    assert _helpers_returned("def f():\n    return _json_refusal(1)\n") - REFUSAL_HELPERS == {"_json_refusal"}


# ── A page the person's role may not open (2026-12-05) ───────────────────


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_role_refused_page_is_a_page_and_the_api_keeps_its_json(lang) -> None:
    """``/setup`` and ``/mcp`` are the admin's: an operator's navigation gets
    a page in their language (the auth middleware's refusal); an API call
    gets the JSON it always did."""
    from kazma_ui.i18n import set_request_language

    operator = {"username": "layla", "role": "operator", "user_id": "u1", "actor": "login",
                "source": "session"}
    set_request_language(lang)
    try:
        page = auth._role_refusal(operator, "/mcp", "GET", page=True)
        api = auth._role_refusal(operator, "/api/mcp/servers", "GET")
    finally:
        set_request_language("en")
    body = page.body.decode()
    assert page.status_code == 403 and page.media_type == "text/html"
    want_dir = "rtl" if lang == "ar" else "ltr"
    assert f'<html lang="{lang}" dir="{want_dir}">' in body and 'data-code="forbidden_role"' in body
    assert t("refused.role_title", lang) in body
    assert api.status_code == 403 and api.body == b'{"detail":"Forbidden for your role"}'


def test_the_mcp_page_is_the_admins() -> None:
    from kazma_core.security.platform_rbac import role_allows

    assert not role_allows("operator", "/mcp", "GET")
    assert role_allows("admin", "/mcp", "GET")
    assert role_allows("operator", "/memory", "GET"), "control: a member's page"


# ── The review of b8814f3ce ──────────────────────────────────────────────


# Every refusal page's way out, followed (M1): where it leads answers.
FOLLOW = {
    "not_a_member": ("layla", f"/chat?space={OWNER_SPACE_ID}"),
    "owner_space": ("layla", "/chat?space=omar-own"),
    "no_account": ("oidc", "/chat"),
    "no_space": ("sam", "/chat"),
    "host_only": ("layla", "/ide"),
}


@pytest.mark.parametrize("case", sorted(FOLLOW))
def test_the_way_out_of_every_refusal_page_leads_somewhere_that_answers(monkeypatch, people, case) -> None:
    who, path = FOLLOW[case]
    with _app(monkeypatch, people[who]) as client:
        page = client.get(path, headers=HTML)
        assert page.status_code in (403, 503) and _is_a_page(page, "en"), page.text[:300]
        followed = client.get(_link(page), headers=HTML)
    assert followed.status_code == 200, (case, _link(page), followed.text[:300])


def test_space_required_and_unreadable_accounts_lead_back_too(monkeypatch, people) -> None:
    from kazma_ui.refusal_page import space_refusal_page

    required = space_refusal_page("space_required", 400, own_space="layla-own")
    assert _link(SimpleNamespace(text=required.body.decode())) == "/chat?space=layla-own"
    with _app(monkeypatch, people["layla"]) as client:
        assert client.get("/chat?space=layla-own", headers=HTML).status_code == 200
    real = identity.read_registry

    def unreadable() -> dict[str, Any]:
        raise identity.IdentityUnavailable("away")

    monkeypatch.setattr(identity, "read_registry", unreadable)
    with _app(monkeypatch, people["layla"]) as client:
        page = client.get("/memory", headers=HTML)
        assert page.status_code == 503 and _link(page) == "/memory"
        monkeypatch.setattr(identity, "read_registry", real)  # the store is back
        assert client.get(_link(page), headers=HTML).status_code == 200


@pytest.mark.parametrize("who", ["oidc", "sam"])
def test_a_sign_in_with_no_account_or_no_space_can_still_sign_out(monkeypatch, people, who) -> None:
    """M1: sign-in, sign-out, the status, static files and an invitation
    read no one's data; refused, the person could not sign out."""
    with _app(monkeypatch, people[who]) as client:
        for method, path in (("GET", "/login"), ("POST", "/api/auth/logout"), ("GET", "/api/auth/status"),
                             ("GET", "/static/css/kazma.css"), ("GET", "/invite")):
            answer = client.request(method, path, headers=HTML)
            assert answer.status_code == 200, (who, method, path, answer.text[:200])
        # Control: what reads someone's data is still refused.
        assert client.get("/api/chat/sessions").status_code == 403


def test_control_as_it_was_the_login_page_was_refused(monkeypatch, people) -> None:
    real = space_binding.space_for_request

    def as_before(principal, named, *, legacy_tenant, needs_space, open_route=False):
        return real(principal, named, legacy_tenant=legacy_tenant, needs_space=needs_space)

    monkeypatch.setattr(space_binding, "space_for_request", as_before)
    with _app(monkeypatch, people["oidc"]) as client:
        assert client.get("/login", headers=HTML).status_code == 403
        assert client.post("/api/auth/logout").status_code == 403


@pytest.mark.parametrize("probe", ["/%5Cevil.example/x", "/%09/evil.example/", "/%0d%0a/evil.example/"])
def test_try_again_never_leads_to_another_site(monkeypatch, people, probe) -> None:
    """L2: a backslash or a tab made the link resolve to //evil.example."""
    def unreadable() -> dict[str, Any]:
        raise identity.IdentityUnavailable("away")

    monkeypatch.setattr(identity, "read_registry", unreadable)
    with _app(monkeypatch, people["layla"]) as client:
        page = client.get(probe, headers=HTML)
    href = _link(page)
    # As a browser reads it: backslashes are slashes, tab/CR/LF are dropped.
    read = href.replace("\\", "/").replace("\t", "").replace("\r", "").replace("\n", "")
    assert href == "/" and not read.startswith("//"), href


@pytest.mark.parametrize(("href", "kept"), [
    ("/memory?tab=facts", "/memory?tab=facts"), ("/\\evil.example/x", "/"), ("/\t/evil.example/", "/"),
    ("//evil.example", "/"), ("https://evil.example/", "/"), ("javascript:alert(1)", "/"), ("", "/"),
])
def test_same_site_path(href, kept) -> None:
    assert refusal_page._same_site_path(href) == kept


def test_a_program_gets_json_and_a_browser_gets_the_page(monkeypatch, people) -> None:
    """L3: page or API is the request's to say, not the path's alone."""
    with _app(monkeypatch, people["layla"]) as client:
        program = client.get(f"/chat?space={OWNER_SPACE_ID}", headers={"accept": "*/*"})
        navigate = client.get(f"/chat?space={OWNER_SPACE_ID}", headers={"sec-fetch-mode": "navigate"})
    assert program.json()["code"] == "not_a_member"
    assert _is_a_page(navigate, "en")


def test_an_operator_token_on_the_model_list_gets_json() -> None:
    token = {"username": "bot", "role": "operator", "user_id": "", "source": "api_token"}
    answer = auth._role_refusal(token, "/v1/models", "GET",
                                page=refusal_page.answers_with_page("GET", "/v1/models", {"accept": "text/html"}))
    assert answer is not None and answer.media_type == "application/json"


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_viewer_refused_an_operators_page_is_not_told_it_is_the_admins(lang) -> None:
    """L4: the words follow the role the page needs."""
    from kazma_ui.i18n import set_request_language

    viewer = {"username": "v", "role": "viewer", "user_id": "u2", "actor": "login", "source": "session"}
    set_request_language(lang)
    try:
        operator_page = auth._role_refusal(viewer, "/workspace", "GET", page=True)
        admin_page = auth._role_refusal(viewer, "/mcp", "GET", page=True)
    finally:
        set_request_language("en")
    assert operator_page is not None and admin_page is not None
    assert t("refused.role_body_operator", lang) in operator_page.body.decode()
    assert t("refused.role_body", lang) in admin_page.body.decode()
