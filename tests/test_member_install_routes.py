"""Once Spaces is enforced, the install's routes are the admin's (2026-12).

No rule read a route's ``install`` scope (``route_scopes``): a member is the
older role ``operator``, and the role table let an operator reach about a
hundred install routes. A signed-in member started a whole-install backup
and a Postgres dump (repeated, it rotated the owner's restore points out of
retention), pulled models onto the machine with no limit, read the
install's hardening report, listed, filed and changed the owner's
vulnerability reports, asked Firecrawl with the install's key, and read the
install's health details, counters, model profiles, swarm templates and
gateway monitor.

The rule is one more line of ``auth.principal_allows``: once Spaces is
enforced, a principal below admin is refused every ``install`` route but
those ``auth.MEMBER_INSTALL_ROUTES`` declares, each with why
(``auth.kept_from_the_install``). Before Spaces nothing changes.

The class gate walks every install route of the built app (``create_app``,
sign-in on) with a member's own sign-in, a session of a real account in a
real space (``tests._space_matrix.Matrix``), through the app's whole
middleware stack. No handler runs: a request that passes every gate is
answered 299 by a stand-in in front of the router, so the walk starts no
backup and no pull. Any answer but 401 or 403 for a route outside the table
fails; a declared route must be reached. Negative control: today's rule
(the new line taken out) lets the member reach every route of :data:`REACHED_BEFORE`.
"""

from __future__ import annotations

from typing import Any

import pytest
from kazma_core.security import platform_rbac
from kazma_core.security.web_sessions import SESSION_COOKIE, create_session
from kazma_core.spaces import scope
from kazma_ui import auth, space_binding
from kazma_ui.i18n import t
from kazma_ui.route_scopes import INSTALL, scope_of
from starlette.middleware import Middleware

from tests._secured_app import SECRET, call, secured_app
from tests._space_matrix import Matrix
from tests.test_route_scopes import served_routes

#: The answer of a request that passed every gate (no handler runs).
REACHED = 299

#: Install routes a member reached until 2026-12 (the role table let them through).
REACHED_BEFORE = {
    ("POST", "/api/backup/now"), ("GET", "/api/backup/status"), ("GET", "/api/backup/list"),
    ("POST", "/api/ollama/pull"), ("GET", "/api/ollama/pulls"),
    ("GET", "/api/security/hardening"), ("GET", "/api/security/deps"),
    ("GET", "/api/security/disclosure"), ("POST", "/api/security/disclosure"),
    ("POST", "/api/security/disclosure/{report_id}/acknowledge"),
    ("POST", "/api/security/disclosure/{report_id}/status"),
    ("POST", "/api/kb/services/firecrawl/credits/refresh"), ("POST", "/api/research/acquisition/credits"),
    ("GET", "/health/details"), ("GET", "/metrics"), ("GET", "/api/metrics"),
    ("GET", "/api/models/profiles"), ("GET", "/api/swarm/templates"), ("GET", "/api/gateway/status"),
}

#: Install routes the sign-in gate lets through before any role is read
#: (``auth.is_sensitive_path`` says no): the role rule never sees them, so
#: each says what holds it instead. Held equal to the built app both ways.
BEFORE_ANY_ROLE: dict[tuple[str, str], str] = {
    ("GET", "/setup"): "an HTML shell with no data; every call it makes is /api/setup, the admin's",
    ("GET", "/packages"): "a redirect to /settings?tab=packages, whose page and calls are gated",
    ("GET", "/health/activity"): "the guard's question, asked with no credential: counts only, and only "
    "to a caller on this machine (health.activity refuses any other)",
}

_SKIPPED = ("MOUNT", "WEBSOCKET", "OPTIONS")
_BODY = ("POST", "PUT", "PATCH", "DELETE")


class _Reached:
    """Answers, in place of the router, every request that passed every
    middleware: the walk reads which requests got through and runs none."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope_: dict[str, Any], receive: Any, send: Any) -> None:
        if scope_["type"] != "http":
            await self.app(scope_, receive, send)
            return
        await send({"type": "http.response.start", "status": REACHED,
                    "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"reached"})


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(platform_rbac, "multi_user_enabled", lambda: False)
    built = secured_app(monkeypatch)
    # Innermost: after every middleware of the app, before its router.
    built.user_middleware.append(Middleware(_Reached))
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


def _install_routes(app) -> list[tuple[str, str]]:
    return sorted({(m, p) for m, p in served_routes(app)
                   if m not in _SKIPPED and scope_of(m, p) == INSTALL})


def _filled(path: str) -> str:
    return "/".join("x1" if part.startswith("{") else part for part in path.split("/"))


def _answers(app, routes, headers) -> dict[tuple[str, str], int]:
    return {(m, p): call(app, m, _filled(p), body=b"{}" if m in _BODY else b"", headers=headers).status
            for m, p in routes}


def _let_through(answers: dict[tuple[str, str], int]) -> list[str]:
    """Install routes outside the table a member got an answer from."""
    return sorted(f"{m} {p} -> {status}" for (m, p), status in answers.items()
                  if (m, p) not in auth.MEMBER_INSTALL_ROUTES and status not in (401, 403))


def _role_read(routes: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The routes the sign-in gate reads a role for."""
    return [(m, p) for m, p in routes if auth.is_sensitive_path(_filled(p)) and not auth.is_always_open(_filled(p))]


# ── the class gate ──────────────────────────────────────────────────────


def test_the_install_routes_no_role_is_read_for_are_declared(app) -> None:
    routes = _install_routes(app)
    unread = sorted(set(routes) - set(_role_read(routes)))
    assert unread == sorted(BEFORE_ANY_ROLE), (
        "An install route the sign-in gate passes before any role is read: the member rule "
        f"never sees it. Gate it, or declare it in BEFORE_ANY_ROLE with what holds it: {unread}")


def test_a_member_reaches_no_install_route_but_the_declared_ones(app, member) -> None:
    routes = _role_read(_install_routes(app))
    assert REACHED_BEFORE <= set(routes), sorted(REACHED_BEFORE - set(routes))
    answers = _answers(app, routes, _member_headers(member))
    let_through = _let_through(answers)
    assert not let_through, (
        "A member reached an install route. Once Spaces is enforced an install route is the "
        "admin's (auth.kept_from_the_install); declare it in auth.MEMBER_INSTALL_ROUTES with why "
        "only if a member's own page needs it and it shows no other space's data:\n  "
        + "\n  ".join(let_through))
    refused = sorted(f"{m} {p} -> {answers[(m, p)]}" for m, p in auth.MEMBER_INSTALL_ROUTES
                     if answers.get((m, p)) != REACHED)
    assert not refused, f"a declared route did not reach its handler: {refused}"


def test_control_today_s_rule_lets_the_member_reach_what_they_reached_before(app, member, monkeypatch) -> None:
    monkeypatch.setattr(auth, "kept_from_the_install", lambda *_a, **_k: False)
    answers = _answers(app, sorted(REACHED_BEFORE), _member_headers(member))
    assert {key for key, status in answers.items() if status == REACHED} == REACHED_BEFORE, answers


def test_every_declared_route_is_an_install_route_the_app_serves(app) -> None:
    served = set(_install_routes(app))
    assert set(auth.MEMBER_INSTALL_ROUTES) <= served, sorted(set(auth.MEMBER_INSTALL_ROUTES) - served)
    assert all(len(why.split()) >= 4 for why in auth.MEMBER_INSTALL_ROUTES.values())
    assert not set(auth.MEMBER_INSTALL_ROUTES) & REACHED_BEFORE


# ── who else, and before Spaces ─────────────────────────────────────────


def test_the_secret_and_an_admin_reach_the_install_as_before(app, enforced) -> None:
    for method, path in sorted(REACHED_BEFORE):
        answer = call(app, method, _filled(path), body=b"{}" if method in _BODY else b"",
                      headers={"content-type": "application/json", "x-kazma-secret": SECRET})
        assert answer.status == REACHED, (method, path, answer.status)


def test_an_api_token_below_admin_is_kept_out_too(app, enforced) -> None:
    from kazma_core.config_store import get_config_store
    from kazma_core.settings_manager import create_api_token_in

    headers = {"x-api-token": create_api_token_in(get_config_store(), "agent", "operator")["token"]}
    assert call(app, "GET", "/health/details", headers=headers).status == 403
    assert call(app, "GET", "/api/security/hardening", headers=headers).status == 403
    assert call(app, "GET", "/api/models/options", headers=headers).status == REACHED, "a declared route"


def test_before_spaces_an_operator_keeps_today_s_answers(app) -> None:
    """Not enforced, the role table alone decides, as before."""
    sid = create_session(role="operator", actor="test", username="operator@example.com")
    headers = {"content-type": "application/json", "cookie": f"{SESSION_COOKIE}={sid}"}
    assert call(app, "GET", "/api/backup/list", headers=headers).status == REACHED
    assert call(app, "GET", "/health/details", headers=headers).status == REACHED
    assert call(app, "GET", "/api/settings", headers=headers).status == 403, "control: the admin's prefix"


def test_the_rule_reads_only_memory_and_follows_the_switch(monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", False)
    assert not auth.kept_from_the_install("/api/backup/now", "POST")
    monkeypatch.setattr(scope, "_enforced", True)
    assert auth.kept_from_the_install("/api/backup/now", "POST")
    assert auth.kept_from_the_install("/api/backup/now/", "POST"), "a trailing slash is the same route"
    assert not auth.kept_from_the_install("/api/spaces/s1/counts", "GET"), "declared"
    assert auth.kept_from_the_install("/api/spaces/s1/members", "POST"), "only the declared method"
    assert not auth.kept_from_the_install("/api/chat/stream", "POST"), "a space route"
    member = {"role": "operator", "source": "session", "user_id": "u1", "actor": "login"}
    assert not auth.principal_allows(member, "/api/backup/list", "GET")
    assert auth.principal_allows({"source": "secret"}, "/api/backup/list", "GET")


# ── a refused page says whose it is ─────────────────────────────────────


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_an_install_page_refused_to_a_member_is_the_admin_s(lang, monkeypatch) -> None:
    from kazma_ui.i18n import set_request_language

    monkeypatch.setattr(scope, "_enforced", True)
    member = {"username": "layla", "role": "operator", "user_id": "u1", "actor": "login", "source": "session"}
    viewer = {"username": "sami", "role": "viewer", "user_id": "u2", "actor": "login", "source": "session"}
    set_request_language(lang)
    try:
        install_page = auth._role_refusal(member, "/packages", "GET", page=True).body.decode()
        operator_page = auth._role_refusal(viewer, "/agents", "GET", page=True).body.decode()
    finally:
        set_request_language("en")
    assert t("refused.role_body", lang) in install_page
    assert t("refused.role_body_operator", lang) not in install_page
    # Control: an operator's page refused to a viewer still says so.
    assert t("refused.role_body_operator", lang) in operator_page
