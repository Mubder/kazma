"""A space's routes and sockets never take an API token below admin as the
owner (2026-12).

Every API token is the owner's account (``space_binding.account_of``). The
account-route class (``tests/test_account_routes_own_sign_in.py``) refused
a token below admin on the person's own routes; a space's routes still took
one as the owner. An operator token -- one the A2A guide tells the owner to
hand another agent -- listed and read the owner's chats and memory in the
owner's space, ran chat turns there with the owner's host tools, and answered
the owner's approval cards as the owner; a viewer token read the chats.

Once Spaces is enforced, every route the built app classes as a space's
(``route_scopes`` SPACE) refuses an API token below admin in the
middleware's one role rule (``auth.token_acts_for_the_owner``, asked by
``auth.principal_allows``): 403 ``own_sign_in_only``. Every socket asks the
same rule at its handshake (``space_binding.space_for_socket``).
``auth.TOKEN_MAY_ASK_IN_SPACE`` declares the one left to a token, the A2A
endpoint, with why. The shared secret and an admin token act as before;
before Spaces nothing changes.

The class gates enumerate the built app's routes and sockets, so a space
route added later is held the day it is added. Through the real app, sign-in
on, the tokens made by its own route.

Negative controls: today's rule taken out lets an operator token list the
owner's chats, the route walk finds that route, and the socket walk finds a
socket that binds the token as the owner.

A route that answers from the bound space is a space's whatever its name
(2026-12): the Dashboard's refresh, classed install, read the owner's newest
messages and tool results to a viewer token. Every row a member's own
sign-in reaches among the install's routes is walked with a token below
admin and the owner's words planted in a trace; the old class is the
negative control.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.config_store import get_config_store
from kazma_core.security import platform_rbac
from kazma_core.spaces import identity, scope

from tests._secured_app import SECRET, call, secured_app
from tests.test_route_scopes import served_routes

JSON = {"content-type": "application/json"}
WITNESS = ("GET", "/api/chat/sessions")


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(platform_rbac, "multi_user_enabled", lambda: False)
    app = secured_app(monkeypatch)
    # create_app() reads the stored switch (off): enforced after it.
    monkeypatch.setattr(scope, "_enforced", True)
    store = get_config_store()
    store.delete(identity.REGISTRY_KEY)
    yield app
    store.delete(identity.REGISTRY_KEY)


def _token(app, role: str) -> str:
    answer = call(app, "POST", "/api/settings/account/tokens",
                  body=json.dumps({"name": f"token-{role}", "role": role}).encode(),
                  headers={**JSON, "x-kazma-secret": SECRET})
    assert answer.status == 200, answer.body
    return answer.json()["token"]


def _space_routes(app) -> list[tuple[str, str]]:
    from kazma_ui.route_scopes import SPACE, scope_of

    return sorted({(m, p) for m, p in served_routes(app)
                   if m not in ("HEAD", "OPTIONS", "MOUNT", "WEBSOCKET") and scope_of(m, p) == SPACE})


def _sockets(app) -> list[str]:
    return sorted({p for m, p in served_routes(app) if m == "WEBSOCKET"})


def _filled(path: str) -> str:
    return "/".join("x1" if part.startswith("{") else part for part in path.split("/"))


def _let_through(app, routes: list[tuple[str, str]], token: str) -> list[str]:
    """``METHOD path -> status`` for each route that took *token*. A page
    shell the sign-in gate serves to anyone (``auth.is_sensitive_path``
    false: ``/chat``, ``/activity``) carries no space's data -- its page
    asks the API routes -- so it must answer a caller with no credential at
    all the same; one that does not is reported."""
    from kazma_ui.auth import TOKEN_MAY_ASK_IN_SPACE, is_sensitive_path

    out = []
    for method, path in routes:
        if (method, path) in TOKEN_MAY_ASK_IN_SPACE:
            continue
        if not is_sensitive_path(_filled(path)):
            anonymous = call(app, method, _filled(path), client=("203.0.113.9", 50000))
            with_token = call(app, method, _filled(path), headers={"x-api-token": token},
                              client=("203.0.113.9", 50000))
            if anonymous.status != with_token.status:
                out.append(f"{method} {path} -> {with_token.status}, {anonymous.status} with no credential")
            continue
        answer = call(app, method, _filled(path), body=b"{}" if method != "GET" else b"",
                      headers={**JSON, "x-api-token": token})
        if answer.status != 403 or (answer.json() or {}).get("error") != "own_sign_in_only":
            out.append(f"{method} {path} -> {answer.status}")
    return out


# ── the class gates ─────────────────────────────────────────────────────


def test_every_space_route_refuses_an_operator_token(app) -> None:
    routes = _space_routes(app)
    assert WITNESS in routes and ("POST", "/api/approve/{thread_id}") in routes, "the space routes were not listed"
    let_through = _let_through(app, routes, _token(app, "operator"))
    assert not let_through, (
        "An API token below admin acted as the owner on a space's routes; refuse it "
        "(auth.token_acts_for_the_owner) or declare the route in auth.TOKEN_MAY_ASK_IN_SPACE with why:\n  "
        + "\n  ".join(let_through))


def _handshake(path: str, token: str) -> Any:
    return SimpleNamespace(headers={"x-api-token": token}, query_params={},
                           url=SimpleNamespace(path=_filled(path)))


def _sockets_binding_a_token(app, sockets: list[str]) -> list[str]:
    from kazma_ui import space_binding

    principal = {"username": "api-token", "role": "operator", "user_id": "api-token",
                 "token_id": "t1", "source": "api_token"}
    out = []
    for path in sockets:
        try:
            binding = space_binding.space_for_socket(principal, _handshake(path, "unused"))
        except space_binding.SpaceRefused as refused:
            if refused.code == "own_sign_in_only":
                continue
            out.append(f"{path} -> refused {refused.code}, not as a token")
            continue
        out.append(f"{path} -> bound to {binding.space_id} as {binding.asker}")
    return out


def test_every_socket_refuses_an_operator_token(app) -> None:
    sockets = _sockets(app)
    assert {"/ws/chat/{session_id}", "/ws/dashboard"} <= set(sockets), sockets
    bound = _sockets_binding_a_token(app, sockets)
    assert not bound, "A socket bound an API token below admin as the owner:\n  " + "\n  ".join(bound)


def test_every_declared_route_is_a_space_route(app) -> None:
    from kazma_ui.auth import TOKEN_MAY_ASK_IN_SPACE

    assert set(TOKEN_MAY_ASK_IN_SPACE) <= set(_space_routes(app)), sorted(
        set(TOKEN_MAY_ASK_IN_SPACE) - set(_space_routes(app)))


# ── the witness: the owner's chats ─────────────────────────────────────


@pytest.mark.parametrize("role", ["operator", "viewer"])
def test_a_token_below_admin_never_lists_the_owner_s_chats(app, role) -> None:
    token = _token(app, role)
    answer = call(app, *WITNESS, headers={"x-api-token": token})
    assert answer.status == 403 and answer.json().get("error") == "own_sign_in_only", (
        f"a {role} token read the owner's chats: {answer.status} {answer.body[:200]!r}")


@pytest.mark.parametrize("who", ["secret", "admin"])
def test_the_secret_and_an_admin_token_act_as_before(app, who) -> None:
    headers = {"x-kazma-secret": SECRET} if who == "secret" else {"x-api-token": _token(app, "admin")}
    assert call(app, *WITNESS, headers=headers).status == 200


def test_before_spaces_nothing_changes(app, monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", False)
    token = _token(app, "operator")
    assert call(app, *WITNESS, headers={"x-api-token": token}).status == 200


# ── negative controls ──────────────────────────────────────────────────


def _rule_taken_out(monkeypatch) -> None:
    from kazma_ui import auth

    monkeypatch.setattr(auth, "token_acts_for_the_owner", lambda *a, **k: False)


def test_negative_control_today_s_rule_lets_a_token_read_the_owner_s_chats(app, monkeypatch) -> None:
    _rule_taken_out(monkeypatch)
    with pytest.raises(AssertionError, match="read the owner's chats"):
        test_a_token_below_admin_never_lists_the_owner_s_chats(app, "operator")


def test_negative_control_the_route_walk_finds_a_route_that_lets_a_token_through(app, monkeypatch) -> None:
    token = _token(app, "operator")
    _rule_taken_out(monkeypatch)
    assert _let_through(app, [WITNESS], token) == [f"{WITNESS[0]} {WITNESS[1]} -> 200"]


def test_negative_control_the_socket_walk_finds_a_socket_that_binds_a_token(app, monkeypatch) -> None:
    _rule_taken_out(monkeypatch)
    bound = _sockets_binding_a_token(app, ["/ws/dashboard"])
    assert bound and "as owner" in bound[0], bound


# ── what answers from the bound space is a space's route (2026-12) ──────
#
# ``GET /api/dashboard/status`` was classed install, so the token rule never
# judged it, and its row of ``auth.MEMBER_INSTALL_ROUTES`` (written for a
# member's own sign-in) let every principal below admin through: a viewer or
# operator token read the head of the owner's newest messages and tool
# results there, while the socket that streams the same entries refused it.
# It is a space's route now, as its socket. The walk below asks every member
# row with a token below admin, the owner's words planted in a trace.

MARKER = "OWNER-PRIVATE-7Q: my bank PIN and the offer to Dana"


@pytest.fixture
def owners_trace(monkeypatch):
    """A model call of the owner's turn, in the owner's space, its prompt's
    head in the trace's details as the supervisor writes it."""
    import time

    import kazma_core.tracing as tracing
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID
    from kazma_core.tracing import TraceEntry, TraceStore

    store = TraceStore()
    monkeypatch.setattr(tracing, "_trace_store", store)
    entry = TraceEntry(timestamp=time.time(), trace_type="llm", label="llm model",
                       status="success", duration_ms=1.0, tokens=10, cost=0.0, details=MARKER)
    entry.space, entry.asker = OWNER_SPACE_ID, OWNER_ACCOUNT_ID
    store.add(entry)
    return MARKER


def _rows_that_show(app, token: str, marker: str) -> list[str]:
    """``METHOD path`` of each member row whose answer to *token* holds *marker*."""
    from kazma_ui.auth import MEMBER_INSTALL_ROUTES

    out = []
    for method, path in sorted(MEMBER_INSTALL_ROUTES):
        answer = call(app, method, _filled(path), body=b"{}" if method != "GET" else b"",
                      headers={**JSON, "x-api-token": token})
        if marker in answer.body.decode("utf-8", "replace"):
            out.append(f"{method} {path} -> {answer.status}")
    return out


@pytest.mark.parametrize("role", ["operator", "viewer"])
def test_a_token_below_admin_never_reads_the_owner_s_dashboard(app, owners_trace, role) -> None:
    answer = call(app, "GET", "/api/dashboard/status", headers={"x-api-token": _token(app, role)})
    assert answer.status == 403 and answer.json().get("error") == "own_sign_in_only", (
        f"a {role} token read the Dashboard: {answer.status} {answer.body[:200]!r}")
    assert owners_trace not in answer.body.decode("utf-8", "replace")


@pytest.mark.parametrize("who", ["secret", "admin"])
def test_control_the_secret_and_an_admin_token_see_the_owner_s_trace(app, owners_trace, who) -> None:
    headers = {"x-kazma-secret": SECRET} if who == "secret" else {"x-api-token": _token(app, "admin")}
    answer = call(app, "GET", "/api/dashboard/status", headers=headers)
    assert answer.status == 200 and owners_trace in answer.body.decode("utf-8"), answer.body[:300]


@pytest.mark.parametrize("role", ["operator", "viewer"])
def test_no_member_row_shows_a_token_the_owner_s_space(app, owners_trace, role) -> None:
    shown = _rows_that_show(app, _token(app, role), owners_trace)
    assert not shown, (
        "A route a token below admin reaches answered from the owner's space: class it a space's "
        "(route_scopes SPACE), so auth.token_acts_for_the_owner refuses the token:\n  " + "\n  ".join(shown))


def test_negative_control_the_old_class_shows_the_owner_s_trace(app, owners_trace, monkeypatch) -> None:
    from kazma_ui import auth, route_scopes

    rules = tuple(rule for rule in route_scopes.ROUTE_SCOPE_RULES if rule[0] != "/api/dashboard/status$")
    monkeypatch.setattr(route_scopes, "_RULES", route_scopes.compile_rules(rules))
    old_rows = {**auth.MEMBER_INSTALL_ROUTES, ("GET", "/api/dashboard/status"): "the Dashboard page"}
    monkeypatch.setattr(auth, "MEMBER_INSTALL_ROUTES", old_rows)
    compiled = route_scopes.compile_rules(((verb, route + "$"), route_scopes.INSTALL) for verb, route in old_rows)
    monkeypatch.setattr(auth, "_member_install_rules", lambda: compiled)
    assert _rows_that_show(app, _token(app, "viewer"), owners_trace) == [
        "GET /api/dashboard/status -> 200"]
