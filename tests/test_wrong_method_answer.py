"""A method no route takes at a path is 405 for every role (2026-12).

The sign-in gate read the role before the router read the method: a
member's GET on an install route that takes POST was "Forbidden for your
role" (403) where an admin's was the router's 405 -- one mistake told two
ways, and the member's answer named a role rule that was never the reason.
The router decides a wrong method (``request_path.method_not_served``: a
route serves the path, none with the method) and runs no handler; the role
check, the demo gate and a space's rules (host tools, a feature or a tool
switched off: routes the space does not have) leave that answer to it, for a
member, a viewer, a demo visitor and an admin alike. Sign-in still comes first: with no
credential the answer is 401 whatever the method, so a stranger learns
nothing about which routes exist.

The class gate walks every path the built app serves (``create_app``,
sign-in on, Spaces enforced) with a method no route takes there, as a member
(a real account in a real space, ``tests._space_matrix.Matrix``) and as the
owner's secret, through the app's whole middleware stack: both are the
router's 405 (a page's 405 is drawn for its reader, so the status is compared). No handler runs: a request some route would take
whole is answered 299 by a stand-in in front of the router and left out.
Negative control: the role check of before, asked first, refuses the member.
"""

from __future__ import annotations

from typing import Any

import pytest
from kazma_core.security import platform_rbac
from kazma_core.security.platform_rbac import role_allows
from kazma_core.security.web_sessions import SESSION_COOKIE, create_session
from kazma_core.spaces import scope
from kazma_ui import auth, space_binding
from kazma_ui.request_path import method_not_served
from starlette.middleware import Middleware
from starlette.routing import Match

from tests._secured_app import SECRET, call, secured_app
from tests._space_matrix import Matrix
from tests.test_route_scopes import served_routes

#: The answer of a request some route would take whole (no handler runs).
TAKEN = 299

#: The methods a wrong-method request is tried with, safest first.
_METHODS = ("GET", "DELETE", "PATCH", "PUT", "POST")
_BODY = ("POST", "PUT", "PATCH", "DELETE")

#: An install route that takes POST only: a member is refused it once
#: Spaces is enforced (``auth.kept_from_the_install``).
INSTALL_POST_ONLY = "/api/backup/now"


def _taken_whole(scope_: dict[str, Any]) -> bool:
    return any(route.matches(scope_)[0] is Match.FULL for route in scope_["app"].router.routes)


class _NoHandlerRuns:
    """In front of the router: a request some route would take whole is
    answered 299 here, so nothing a test sends starts a backup or a pull;
    every other request goes on to the router (its 405, its 404)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope_: dict[str, Any], receive: Any, send: Any) -> None:
        if scope_["type"] != "http" or not _taken_whole(scope_):
            await self.app(scope_, receive, send)
            return
        await send({"type": "http.response.start", "status": TAKEN,
                    "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"taken"})


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(platform_rbac, "multi_user_enabled", lambda: False)
    built = secured_app(monkeypatch)
    built.user_middleware.append(Middleware(_NoHandlerRuns))
    built.middleware_stack = None
    return built


@pytest.fixture
def enforced(monkeypatch):
    # create_app() read the stored switch (off): enforced after it.
    monkeypatch.setattr(scope, "_enforced", True)


@pytest.fixture
def member(app, enforced):
    with Matrix() as matrix:
        yield matrix


def _member_headers(matrix: Matrix) -> dict[str, str]:
    """A's own sign-in: a session of A's account, in A's space."""
    person = matrix.principal_a
    sid = create_session(role="operator", actor="login", username=person["username"],
                         user_id=person["user_id"])
    return {"content-type": "application/json", "cookie": f"{SESSION_COOKIE}={sid}",
            space_binding.SPACE_HEADER: Matrix.SPACE_A}


def _session(role: str) -> dict[str, str]:
    sid = create_session(role=role, actor="test", username=f"{role}@example.com")
    return {"content-type": "application/json", "cookie": f"{SESSION_COOKIE}={sid}"}


_ADMIN = {"content-type": "application/json", "x-kazma-secret": SECRET}


def _ask(app, method: str, path: str, headers: dict[str, str]):
    return call(app, method, path, body=b"{}" if method in _BODY else b"", headers=headers)


def _filled(path: str) -> str:
    return "/".join("x1" if part.startswith("{") else part for part in path.split("/"))


def _post_only(app) -> list[str]:
    """Served paths whose only method is POST, filled."""
    methods: dict[str, set[str]] = {}
    for method, path in served_routes(app):
        methods.setdefault(path, set()).add(method)
    return sorted(_filled(p) for p, m in methods.items() if m == {"POST"} and "{" not in p)


# ── the router's own answer ──────────────────────────────────────────────


def test_the_router_decides_a_wrong_method() -> None:
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Mount, Route

    async def ok(_request):
        return PlainTextResponse("ok")

    app = Starlette(routes=[Route("/save", ok, methods=["POST"]), Route("/item/{id}", ok, methods=["GET"]),
                            Mount("/files", app=Starlette())])

    def asked(method: str, path: str) -> bool:
        return method_not_served({"type": "http", "method": method, "path": path, "root_path": "", "app": app})

    assert asked("GET", "/save") and asked("DELETE", "/item/7")
    assert not asked("POST", "/save"), "the method the route takes"
    assert not asked("GET", "/nowhere"), "no route serves the path: the router's 404"
    assert not asked("DELETE", "/files/a.txt"), "a mount takes its path whole, every method"
    assert not method_not_served({"type": "websocket", "path": "/save", "app": app})


# ── the answer, role by role ─────────────────────────────────────────────


def test_a_members_get_on_a_post_only_install_route_is_405_as_an_admins(app, member) -> None:
    admin = _ask(app, "GET", INSTALL_POST_ONLY, _ADMIN)
    mine = _ask(app, "GET", INSTALL_POST_ONLY, _member_headers(member))
    assert admin.status == 405
    assert (mine.status, mine.body) == (admin.status, admin.body)


def test_control_the_role_asked_first_refused_the_member(app, member, monkeypatch) -> None:
    monkeypatch.setattr(auth, "method_not_served", lambda _request: False)
    mine = _ask(app, "GET", INSTALL_POST_ONLY, _member_headers(member))
    assert mine.status == 403 and b"Forbidden for your role" in mine.body


def test_the_role_still_refuses_the_method_the_route_takes(app, member) -> None:
    assert _ask(app, "POST", INSTALL_POST_ONLY, _member_headers(member)).status == 403
    assert _ask(app, "POST", INSTALL_POST_ONLY, _ADMIN).status == TAKEN


def test_no_credential_is_401_whatever_the_method(app, enforced) -> None:
    assert call(app, "GET", INSTALL_POST_ONLY).status == 401
    assert call(app, "POST", INSTALL_POST_ONLY, body=b"{}",
                headers={"content-type": "application/json"}).status == 401


def test_a_viewers_wrong_method_on_an_admin_route_is_405(app, monkeypatch) -> None:
    """Before Spaces, the role table alone: a route a viewer may not use."""
    path = next(p for p in _post_only(app) if p.startswith("/api/") and auth.is_sensitive_path(p)
                and not auth.is_always_open(p) and not role_allows("viewer", p, "POST"))
    assert _ask(app, "GET", path, _session("viewer")).status == 405, path
    assert _ask(app, "GET", path, _ADMIN).status == 405
    monkeypatch.setattr(auth, "method_not_served", lambda _request: False)  # control
    assert _ask(app, "GET", path, _session("viewer")).status == 403


def test_a_demo_visitors_wrong_method_is_405(app, monkeypatch) -> None:
    """The demo gate is the role check of a demo: it leaves a wrong method to
    the router too."""
    path = next(p for p in _post_only(app) if p.startswith("/api/")
                and not role_allows(auth.DEMO_VISITOR_ROLE, p, "POST"))
    monkeypatch.setenv("KAZMA_DEMO_MODE", "1")
    monkeypatch.delenv("KAZMA_PRODUCTION", raising=False)
    assert call(app, "GET", path).status == 405, path
    monkeypatch.setattr(auth, "method_not_served", lambda _request: False)  # control
    refused = call(app, "GET", path)
    assert refused.status == 403 and b"Not available in the demo" in refused.body


# ── the class gate ──────────────────────────────────────────────────────


def wrong_method_cases(app) -> list[tuple[str, str]]:
    """``(method, path)`` for every path the app serves: the first method of
    :data:`_METHODS` its own routes do not take (read from the route table,
    not from ``method_not_served``)."""
    methods: dict[str, set[str]] = {}
    for method, path in served_routes(app):
        if method not in ("MOUNT", "WEBSOCKET"):
            methods.setdefault(path, set()).add(method)
    cases = []
    for path, taken in sorted(methods.items()):
        free = next((m for m in _METHODS if m not in taken), None)
        if free:
            cases.append((free, _filled(path)))
    return cases


def answers_that_differ(app, cases, headers) -> tuple[list[str], int]:
    """Every case whose answer is not the admin's 405; and how many were a
    wrong method (the rest some other route takes whole, left out)."""
    problems: list[str] = []
    asked = 0
    for method, path in cases:
        admin = _ask(app, method, path, _ADMIN)
        if admin.status == TAKEN:
            continue  # another route takes this path and method: not a wrong method
        asked += 1
        mine = _ask(app, method, path, headers)
        if admin.status != 405 or mine.status != admin.status:
            problems.append(f"{method} {path}: member {mine.status}, admin {admin.status}")
    return problems, asked


def test_every_wrong_method_is_the_routers_405_for_a_member_as_for_an_admin(app, member) -> None:
    cases = wrong_method_cases(app)
    assert ("GET", INSTALL_POST_ONLY) in cases
    problems, asked = answers_that_differ(app, cases, _member_headers(member))
    assert asked >= 300, f"the walk met {asked} wrong methods only"
    assert not problems, (
        "A method no route takes at a path is answered by the router (405) for every role; "
        "a gate that answers first must leave it (request_path.method_not_served):\n  "
        + "\n  ".join(problems))


def test_control_the_gate_finds_the_role_and_the_space_asked_first(app, member, monkeypatch) -> None:
    """Before: the role (an install route) and the space's rules (host tools)
    answered a member's wrong method before the router."""
    monkeypatch.setattr(auth, "method_not_served", lambda _request: False)
    for prefixes in (("/api/backup", "/api/security"), ("/api/ide/",)):
        cases = [case for case in wrong_method_cases(app) if case[1].startswith(prefixes)]
        problems, asked = answers_that_differ(app, cases, _member_headers(member))
        assert asked and len(problems) == asked, (prefixes, problems)
        assert all("member 403" in problem for problem in problems), problems
