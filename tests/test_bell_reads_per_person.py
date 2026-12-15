"""The bell's read marks are each person's own (2026-12).

Once Spaces is enforced the bell is a person's (``route_scopes`` ACCOUNT),
but its read marks were one install list (``system.notifications.read``, at
most 500): a member who marked 500 ids pushed every one of the owner's marks
out, and marking a notice id they knew marked it read for the owner too.

Now the owner's marks stay where they were and every other account's are
kept apart (``notification_reads.READ_BY_KEY``), at most 500 each; work with
no account bound reads none and marks none, never the owner's. Before Spaces
nothing changes.

The class gate walks every route of the person's own (ACCOUNT) that a
member's sign-in reaches with a write, through the built app's whole
middleware stack (no handler runs), and holds each to :data:`OWN_STATE`:
where it keeps what it writes as that person's own. A new one fails until
it says so. Negative controls: the single install list (today's code) lets
a member push the owner's marks out and read a notice for the owner, and
the gate finds the bell's route once its declaration is taken out.
"""

from __future__ import annotations

from typing import Any

import pytest
from kazma_core.config_store import ConfigStore
from kazma_core.observability import notification_reads as nr
from kazma_core.security import platform_rbac
from kazma_core.security.web_sessions import SESSION_COOKIE, create_session
from kazma_core.spaces import scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID, bind_scope
from kazma_ui import space_binding
from kazma_ui.route_scopes import ACCOUNT, scope_of
from starlette.middleware import Middleware

from tests._secured_app import call, secured_app
from tests._space_matrix import Matrix
from tests.test_route_scopes import served_routes

MEMBER = "acct_member"
MEMBER_SPACE = "s_member"

#: Every route of the person's own a member's sign-in may write through,
#: with where it keeps what it writes as that person's own.
OWN_STATE: dict[tuple[str, str], str] = {
    ("POST", "/api/alerts/read"): "notification_reads: the owner's under READ_KEY, every other "
    "account's under READ_BY_KEY[account]",
    ("POST", "/api/account/notices/seen"): "people.notices_for: each account's own notices in the identity store",
    ("POST", "/api/account/photo"): "spaces.photos: one file per account, named by a hash of its id",
    ("DELETE", "/api/account/photo"): "spaces.photos: the caller's own file only",
    ("PUT", "/api/nav-menu"): "nav_menu: each account's own arrangement",
    ("PUT", "/api/settings/account/password"): "the signed-in local user's own password",
    ("POST", "/api/push/subscribe"): "push: each subscription records the account that made it",
    ("POST", "/api/push/unsubscribe"): "push: a subscription of the caller's own",
    ("POST", "/api/account/chat-links/code"): "chat_links: a code for the caller's own account",
    ("DELETE", "/api/account/chat-links"): "chat_links: the caller's own linked chat-app accounts",
    ("PUT", "/api/account/model-keys/{provider}"): "spaces.own_keys: the caller's own key, kept for their account",
    ("DELETE", "/api/account/model-keys/{provider}"): "spaces.own_keys: the caller's own key",
    ("POST", "/api/account/second-factor/begin"): "second_factor: the caller's own account's secret",
    ("POST", "/api/account/second-factor/confirm"): "second_factor: the caller's own account's secret",
    ("POST", "/api/account/second-factor/off"): "second_factor: the caller's own account's secret",
    ("POST", "/api/account/sessions/{session_id}/end"): "web_sessions.end_one_session: one of the caller's "
    "own sessions only (sign_in_api._caller_sessions)",
    ("PUT", "/api/account/colour"): "spaces.colours: the caller's own colour",
    ("PUT", "/api/account/language"): "spaces.account_language: the caller's own language",
    ("PUT", "/api/account/name"): "identity.set_display_name: the caller's own account's display name",
    ("POST", "/api/problems/{problem_id}/ack"): "the install's open problems: the handler refuses anyone "
    "but the admin (auth.admin_decision)",
    ("POST", "/api/problems/{problem_id}/snooze"): "the install's open problems: the handler refuses anyone "
    "but the admin (auth.admin_decision)",
}


@pytest.fixture
def store(tmp_path):
    s = ConfigStore(db_path=str(tmp_path / "settings.db"))
    yield s
    s.close()


@pytest.fixture
def enforced(monkeypatch):
    monkeypatch.setattr(scope, "_enforced", True)


# ── the behaviour ───────────────────────────────────────────────────────


def _owner_marks_then_member(store: Any) -> None:
    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        nr.mark_read(["owner-1", "owner-2"], store=store, now=1.0)
    with bind_scope(MEMBER_SPACE, MEMBER):
        for i in range(nr.KEEP + 5):
            nr.mark_read([f"m{i}"], store=store, now=10.0 + i)
        nr.mark_read(["shared-notice"], store=store, now=9999.0)


def test_a_member_never_pushes_the_owner_s_marks_out(store, enforced) -> None:
    _owner_marks_then_member(store)
    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        owner = nr.read_ids(store)
    assert {"owner-1", "owner-2"} <= owner, "a member's marks pushed the owner's read marks out"
    assert "shared-notice" not in owner, "a member marked a notice read for the owner"
    with bind_scope(MEMBER_SPACE, MEMBER):
        member = nr.read_ids(store)
    assert len(member) == nr.KEEP and "shared-notice" in member and "owner-1" not in member


def test_before_spaces_one_bell_as_before(store) -> None:
    assert nr.bell_reader() == OWNER_ACCOUNT_ID
    nr.mark_read(["a", "b"], store=store, now=1.0)
    assert nr.read_ids(store) == {"a", "b"}
    assert set(store.get(nr.READ_KEY)) == {"a", "b"} and store.get(nr.READ_BY_KEY) is None


def test_no_account_bound_reads_and_marks_no_one_s(store, enforced) -> None:
    with pytest.raises(nr.NoReaderError):
        nr.bell_reader()
    with pytest.raises(nr.NoReaderError):
        nr.mark_read(["x"], store=store)
    with pytest.raises(nr.NoReaderError):
        nr.read_ids(store)
    assert store.get(nr.READ_KEY) is None and store.get(nr.READ_BY_KEY) is None


def test_the_marks_of_every_account_are_kept_by_their_own_rule(store) -> None:
    from kazma_core.settings_restore import RUNTIME, classify
    from kazma_core.settings_scope import _scope_of_key

    assert classify(nr.READ_BY_KEY) == RUNTIME, "a settings backup must never carry the read marks"
    assert _scope_of_key(nr.READ_BY_KEY) is not None


# ── the routes, through the built app ──────────────────────────────────

REACHED = 299


class _Reached:
    """Answers, in place of the router, every request that passed every
    middleware: the walk reads which writes got through and runs none."""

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
def walked(monkeypatch):
    monkeypatch.setattr(platform_rbac, "multi_user_enabled", lambda: False)
    built = secured_app(monkeypatch)
    built.user_middleware.append(Middleware(_Reached))
    built.middleware_stack = None
    monkeypatch.setattr(scope, "_enforced", True)
    with Matrix() as matrix:
        yield built, matrix


def _member_headers(matrix: Matrix) -> dict[str, str]:
    person = matrix.principal_a
    sid = create_session(role="operator", actor="login", username=person["username"],
                         user_id=person["user_id"])
    return {"content-type": "application/json", "cookie": f"{SESSION_COOKIE}={sid}",
            "origin": "http://127.0.0.1:59999", "x-requested-with": "XMLHttpRequest",
            space_binding.SPACE_HEADER: Matrix.SPACE_A}


def _filled(path: str) -> str:
    return "/".join("x1" if part.startswith("{") else part for part in path.split("/"))


def _member_writes(app: Any, matrix: Matrix) -> set[tuple[str, str]]:
    routes = sorted({(m, p) for m, p in served_routes(app)
                     if m in ("POST", "PUT", "PATCH", "DELETE") and scope_of(m, p) == ACCOUNT})
    headers = _member_headers(matrix)
    return {(m, p) for m, p in routes
            if call(app, m, _filled(p), body=b"{}", headers=headers).status == REACHED}


def _undeclared(reached: set[tuple[str, str]], declared: dict[tuple[str, str], str]) -> list[str]:
    return sorted(f"{m} {p}" for m, p in reached if (m, p) not in declared)


def test_every_own_route_a_member_writes_through_keeps_it_as_theirs(walked) -> None:
    app, matrix = walked
    reached = _member_writes(app, matrix)
    assert ("POST", "/api/alerts/read") in reached, f"the walk reached no bell route: {sorted(reached)}"
    missing = _undeclared(reached, OWN_STATE)
    assert not missing, (
        "A member writes through a route of the person's own: keep what it writes as that "
        "person's own (never one install list), then declare it in OWN_STATE with where:\n  "
        + "\n  ".join(missing))
    stale = sorted(f"{m} {p}" for m, p in OWN_STATE if (m, p) not in reached)
    assert not stale, f"declared, but no member writes through it: {stale}"


def test_the_bell_route_marks_the_member_s_own(monkeypatch, tmp_path) -> None:
    """POST /api/alerts/read through the real app, as a member: the owner's
    marks are untouched."""
    monkeypatch.setattr(platform_rbac, "multi_user_enabled", lambda: False)
    app = secured_app(monkeypatch)
    monkeypatch.setattr(scope, "_enforced", True)
    from kazma_core.config_store import get_config_store

    store = get_config_store()
    store.delete(nr.READ_KEY)
    store.delete(nr.READ_BY_KEY)
    try:
        with Matrix() as matrix:
            answer = call(app, "POST", "/api/alerts/read", body=b'{"ids": ["owner-notice"]}',
                          headers=_member_headers(matrix))
            assert answer.status == 200, answer.body
            assert not nr.read_ids(store, account=OWNER_ACCOUNT_ID), "a member marked the owner's notice read"
            assert nr.read_ids(store, account=matrix.account_a) == {"owner-notice"}
    finally:
        store.delete(nr.READ_KEY)
        store.delete(nr.READ_BY_KEY)


# ── negative controls ──────────────────────────────────────────────────


def _one_install_list(monkeypatch) -> None:
    """Today's code: one list for everyone, whoever is bound."""
    monkeypatch.setattr(nr, "bell_reader", lambda: OWNER_ACCOUNT_ID)


def test_control_one_install_list_lets_a_member_push_the_owner_s_marks_out(store, enforced, monkeypatch) -> None:
    _one_install_list(monkeypatch)
    with pytest.raises(AssertionError, match="pushed the owner's read marks out"):
        test_a_member_never_pushes_the_owner_s_marks_out(store, None)


def test_control_the_gate_finds_the_bell_s_route_undeclared(walked) -> None:
    app, matrix = walked
    reached = _member_writes(app, matrix)
    declared = {k: v for k, v in OWN_STATE.items() if k != ("POST", "/api/alerts/read")}
    assert _undeclared(reached, declared) == ["POST /api/alerts/read"]
