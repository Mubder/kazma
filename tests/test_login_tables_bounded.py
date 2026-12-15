"""Names with no account never erase a real account's sign-in limit (2026-12).

``POST /api/auth/login`` counted the per-account window (every address
together, where Spaces is enforced) under the typed name before anything said
an account by that name exists, a read of a window added its key, and at
:data:`LOGIN_TABLE_MAX` keys the ones whose last failure was oldest were
dropped whatever their count. A request with a name and no password cost the
caller no hash. So 29 wrong passwords for a member, then 4,096 sign-ins with
fresh made-up names and no password, dropped the member's window: about 29
real guesses per 4,125 requests against a limit of 30 per 15 minutes, and the
person was never told.

Now a real account's window is kept in a table of its own that nothing but
real accounts enter; a name with no account is counted alike in a decoy table
(so the answers never say which names exist); a request with no password and
no secret counts nowhere; a read never adds a key.

A full table never refuses (2026-12). It refused every new key once all its
keys were near their limit, and a stranger with 4,096 IPv6 /64s, five wrong
secrets each, kept every new sign-in out, the owner's with the right secret
too. It makes room fairly now: stale keys first, then the network with the
most keys gives up its oldest, so a flood drops its own keys and a lone
address keeps its window.

Through the real sign-in route (``register_auth_routes``) with a fake user
store; the old route is the negative control of each test.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

SECRET = "k" * 32
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def login(monkeypatch):
    """The real sign-in route, Spaces enforced, one real account ``victim``
    (password ``right``), a client address from a test header."""
    from kazma_core.security import platform_rbac
    from kazma_core.spaces import scope
    from kazma_ui import auth
    from kazma_ui.routes_direct import auth as login_routes

    monkeypatch.setenv("KAZMA_SECRET", SECRET)
    monkeypatch.setattr(scope, "_enforced", True)
    monkeypatch.setattr(auth, "client_address", lambda request: request.headers.get("x-test-addr", "?"))
    monkeypatch.setattr(login_routes, "_known_address", lambda username, address: False)
    monkeypatch.setattr(login_routes, "_note_paused", lambda username: None)
    checked: list[str] = []

    def authenticate_local_user(username: str, password: str):
        checked.append(username)  # the real one spends a full hash on every name
        if (username, password) == ("victim", "right"):
            return SimpleNamespace(username="victim", role="operator", user_id="u-victim", tenant_id=None)
        return None

    def get_user(username: str):
        return SimpleNamespace(username="victim") if username.lower() == "victim" else None

    monkeypatch.setattr(platform_rbac, "authenticate_local_user", authenticate_local_user)
    monkeypatch.setattr(platform_rbac, "get_user", get_user)
    stub = SimpleNamespace(app=FastAPI())
    login_routes.register_auth_routes(stub)
    client = TestClient(stub.app)

    def attempt(addr: str, **body: Any) -> int:
        return client.post("/api/auth/login", json=body, headers={"x-test-addr": addr}).status_code

    route = next(r for r in stub.app.routes if getattr(r, "path", "") == "/api/auth/login")
    cells = dict(zip(route.endpoint.__code__.co_freevars, route.endpoint.__closure__ or ()))
    tables = {name: cell.cell_contents for name, cell in cells.items() if name.startswith("_login_failures")}
    return SimpleNamespace(attempt=attempt, tables=tables, checked=checked, routes=login_routes)


def _net(n: int) -> str:
    """An address in the n-th IPv6 /64 of its own."""
    return f"2001:db8:{n >> 16:x}:{n & 0xFFFF:x}::1"


def test_made_up_names_never_erase_an_accounts_window(login) -> None:
    for n in range(29):
        assert login.attempt(_net(n), username="victim", password="wrong") == 401
    for n in range(5000):
        body: dict[str, Any] = {"username": f"nobody-{n}"}
        if n % 2:
            body["password"] = "a-guess"
        assert login.attempt(_net(10_000 + n), **body) == 401
    assert login.attempt(_net(20_000), username="victim", password="wrong") == 401  # the 30th
    assert login.attempt(_net(20_001), username="victim", password="wrong") == 429, \
        "the account's window was dropped by made-up names"
    # A made-up name with a password is still checked like a real one: the
    # same hash, the same answer.
    assert login.checked.count("victim") == 30
    assert sum(1 for name in login.checked if name.startswith("nobody-")) == 2500


def test_an_unknown_name_never_enters_the_account_table(login) -> None:
    for n in range(3):
        assert login.attempt(_net(n), username="ghost", password="wrong") == 401
    assert login.attempt(_net(9), username="victim", password="wrong") == 401
    assert set(login.tables["_login_failures_account"]) == {"victim"}


def test_a_request_with_nothing_to_check_leaves_no_entry(login) -> None:
    for n in range(50):
        assert login.attempt(_net(n), username=f"nobody-{n}") == 401
        assert login.attempt(_net(n)) == 401
    assert all(not table for table in login.tables.values()), {k: len(v) for k, v in login.tables.items()}


def test_a_name_with_no_account_is_paused_like_a_real_one(login) -> None:
    """The decoy table: 30 wrong guesses for a name with no account pause it
    exactly as 30 for a real account do, so a pause says nothing of which
    names exist."""
    for name in ("victim", "ghost"):
        for n in range(30):
            assert login.attempt(_net(n + (0 if name == "victim" else 100)), username=name,
                                 password="wrong") == 401
        assert login.attempt(_net(500 if name == "victim" else 600), username=name, password="wrong") == 429


def test_a_full_table_never_refuses_a_right_sign_in(login) -> None:
    """The flood at its real size: 4,096 IPv6 /64s of one network, five
    wrong secrets each (half the limit; the first sixteen through the route,
    the rest planted in the same shape). The owner's right secret from a new
    address and a member's right password sign in; a wrong secret from a
    new address is counted, never refused for room."""
    import time

    table = login.tables["_login_failures"]
    for n in range(16):
        for _ in range(5):
            assert login.attempt(_net(n), secret="wrong") == 401
    now = time.time()
    for n in range(16, login.routes.LOGIN_TABLE_MAX):
        table[login.routes._login_throttle_key(_net(n))] = [now] * 5
    assert len(table) == login.routes.LOGIN_TABLE_MAX
    assert login.attempt("198.51.100.7", secret=SECRET) == 200, "the owner was refused for room"
    assert login.attempt("2001:db8:ffff::1", username="victim", password="right") == 200
    assert login.attempt("198.51.100.8", secret="wrong") == 401
    assert len(table) <= login.routes.LOGIN_TABLE_MAX


def test_a_flood_drops_its_own_keys_never_a_lone_window(login, monkeypatch) -> None:
    monkeypatch.setattr(login.routes, "LOGIN_TABLE_MAX", 8)
    lone = "198.51.100.20"
    for _ in range(9):
        assert login.attempt(lone, secret="wrong") == 401
    for n in range(20):  # twenty /64s of one network, each near its limit
        for _ in range(5):
            assert login.attempt(_net(n), secret="wrong") == 401, f"the {n}th /64 was refused for room"
    assert len(login.tables["_login_failures"]) == 8
    # The lone address's window was kept: its tenth failure counts, then its limit holds.
    assert login.attempt(lone, secret="wrong") == 401
    assert login.attempt(lone, secret="wrong") == 429


def test_room_is_made_from_stale_keys_then_the_network_with_the_most(login, monkeypatch) -> None:
    monkeypatch.setattr(login.routes, "LOGIN_TABLE_MAX", 4)
    reserve = login.routes._reserve
    a, b, c = "2001:db8:1:1::/64", "2001:db8:1:2::/64", "2001:db8:1:3::/64"  # one /48
    lone = "198.51.100.7"
    table = {"stale": [0.0], a: [900.0], b: [950.0], lone: [800.0] * 9}
    assert reserve(table, "x", 1000.0, 300.0, name="test") == []
    assert set(table) == {a, b, lone, "x"}, "the stale key goes first"
    table["x"].append(1000.0)
    assert reserve(table, c, 1000.0, 300.0, name="test") == []
    assert set(table) == {b, lone, "x", c}, "then the network with the most keys gives up its oldest"
    # Networks of one key each: the oldest last failure goes, whatever its count.
    singles = {"198.51.100.1": [700.0], "203.0.113.1": [600.0] * 9, "192.0.2.1": [650.0], "10.9.9.9": [990.0]}
    assert reserve(singles, "10.8.8.8", 1000.0, 500.0, name="test") == []
    assert "203.0.113.1" not in singles and len(singles) == 4
    # A name@address key is judged by its address's network; a name by itself.
    assert login.routes._network("bob@2001:db8:1:7::/64") == "2001:db8:1::/48"
    assert login.routes._network("bob@198.51.100.9") == "198.51.100.0/24"
    assert login.routes._network("victim") == "victim"
    # A read adds nothing.
    assert login.routes._live(table, "y", 1000.0, 300.0) == [] and "y" not in table


# -- the gate: every bounded table on the way to sign-in ---------------------------

#: The modules a caller reaches before (or while) signing in.
SIGN_IN_PATH = (
    "kazma-ui/kazma_ui/routes_direct/auth.py",
    "kazma-ui/kazma_ui/rate_limit.py",
    "kazma-ui/kazma_ui/sign_in_api.py",
    "kazma-ui/kazma_ui/auth.py",
    "kazma-core/kazma_core/security/oidc.py",
    "kazma-core/kazma_core/security/web_sessions.py",
    "kazma-core/kazma_core/security/second_factor.py",
    "kazma-core/kazma_core/spaces/invitations.py",
    "kazma-core/kazma_core/spaces/people.py",
)

#: Every ``len(<x>) <compare> <a name with MAX>`` on that path, by
#: (module, function, the MAX name), and why it is safe. A table keyed by
#: what a caller chooses is bounded only by ``_reserve`` (never refuses;
#: the network with the most keys gives up its oldest) or the rate
#: limiter's own two maps.
DECLARED = {
    ("routes_direct/auth.py", "_reserve", "LOGIN_TABLE_MAX"):
        "the one bound of the login failure tables: never refuses, the network with the most keys "
        "gives up its oldest",
    ("routes_direct/auth.py", "_auth_login", "_LOGIN_MAX_FAILS"):
        "a key's own count against its limit, not a table bound",
    ("routes_direct/auth.py", "_auth_login", "ACCOUNT_MAX_FAILS"):
        "a key's own count against its limit, not a table bound",
    ("routes_direct/auth.py", "_update", "_KNOWN_ACCOUNTS_MAX"):
        "keyed by accounts that signed in: a caller cannot add one",
    ("routes_direct/auth.py", "_tell_paused_once", "_TOLD_MAX"):
        "which pauses were told: dropping one only tells a person twice, no limit is lifted",
    ("rate_limit.py", "_window", "_MAX_TRACKED_KEYS"):
        "callers' windows (least-recently-touched go); people and spaces are in their own map",
    ("rate_limit.py", "_drop_idle_people", "_MAX_TRACKED_KEYS"):
        "people and spaces: only windows with nothing in the last minute go",
    ("security/oidc.py", "_add", "_PENDING_MAX"):
        "pending sign-ins Kazma made, behind a per-address limit on /api/auth/oidc/start",
    ("security/web_sessions.py", "_cache_put", "_CACHE_MAX"):
        "a cache of session reads: a dropped entry is read again from the store",
    ("security/web_sessions.py", "_note_seen", "_CACHE_MAX"):
        "when real sessions were last used, for a listing: no limit is kept in it",
    ("spaces/invitations.py", "_pruned", "_MAX_KEPT"):
        "invitations only the admin makes",
    ("spaces/people.py", "_update", "_LAST_SIGN_IN_MAX"):
        "keyed by accounts that signed in: a caller cannot add one",
    ("spaces/people.py", "_checked_name", "_NAME_MAX"):
        "a name's length, not a table",
}


def bounded_sites(source: str, module: str) -> set[tuple[str, str, str]]:
    """Every (module, enclosing function, MAX name) of a ``len(...)``
    compared with a name that has MAX in it."""
    found: set[tuple[str, str, str]] = set()

    def visit(node: ast.AST, function: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, child.name)
                continue
            if isinstance(child, ast.Compare):
                sides = [child.left, *child.comparators]
                if any(isinstance(s, ast.Call) and isinstance(s.func, ast.Name) and s.func.id == "len"
                       for s in sides):
                    for side in sides:
                        name = side.id if isinstance(side, ast.Name) else (
                            side.attr if isinstance(side, ast.Attribute) else "")
                        if "MAX" in name:
                            found.add((module, function, name))
            visit(child, function)

    visit(ast.parse(source), "<module>")
    return found


def _short(path: str) -> str:
    return path.split("/kazma_ui/", 1)[-1] if "/kazma_ui/" in path else path.split("/kazma_core/", 1)[-1]


def _all_sites() -> set[tuple[str, str, str]]:
    sites: set[tuple[str, str, str]] = set()
    for path in SIGN_IN_PATH:
        sites |= bounded_sites((ROOT / path).read_text(encoding="utf-8"), _short(path))
    return sites


def test_every_bounded_table_on_the_sign_in_path_is_declared() -> None:
    sites = _all_sites()
    undeclared = sorted(sites - set(DECLARED))
    assert not undeclared, (
        "a table bounded by a MAX on the way to sign-in that no one has judged: a table keyed by "
        f"what a caller chooses goes through routes_direct/auth._reserve. {undeclared}")
    gone = sorted(set(DECLARED) - sites)
    assert not gone, f"declared but no longer in the source (drop the entry): {gone}"


def test_negative_control_the_old_eviction_is_caught() -> None:
    old = '''
def register(self):
    def _recent_failures(table, key, now, window=300.0):
        if key not in table and len(table) >= LOGIN_TABLE_MAX:
            by_age = sorted(table, key=lambda k: max(table[k], default=0.0))
            for k in by_age[: len(table) - LOGIN_TABLE_MAX + 1]:
                del table[k]
        kept = [t for t in table.get(key, []) if now - t < window]
        table[key] = kept
        return kept
'''
    planted = bounded_sites(old, "routes_direct/auth.py")
    assert ("routes_direct/auth.py", "_recent_failures", "LOGIN_TABLE_MAX") in planted
    assert planted - set(DECLARED), "the gate would let the old eviction back in"
