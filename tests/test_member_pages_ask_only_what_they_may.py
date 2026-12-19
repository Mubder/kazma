"""A member's page asks only for what the member may have (2026-12-05).

On live, Spaces enforced, the owner's test member (an operator in a personal
space) opened Memory, Documents and the Agents and Settings pages. The
browser called admin-only routes -- ``/api/system/status`` (every 5 s),
``/api/memory/v2/queue``, ``/api/import/history/status``,
``/api/documents/ops/audit``, ``/api/settings/agent`` and its personalities
-- and each was refused with a WARNING (``[RBAC] denied role=operator``).
Nothing leaked; the warnings drowned real ones (§58) and the panels showed
"failed" or empty (§59).

The rule: a page script asks an admin-only route only after
``window.kazmaInstallSettings()`` says the viewer may use the admin's routes
(``<meta name="kazma-install-settings">``, the server's
``auth.install_settings_here``), within a few lines before the call; the
member's page also does not draw the panel (the template asks the same).

An admin-only route is one the role rule refuses an operator
(``platform_rbac.role_allows``) or whose handler asks for the admin itself
(``require_admin``, ``_require_admin``, ``admin_decision``), read from the
built app. A script that only an admin's page or the Install area of
Settings runs is declared in :data:`ADMIN_SCRIPTS` with why (both ways).

Negative controls: a planted unguarded call in a member's script, the Memory
page's status poll without its guard, and the handler scan finding the
documents audit route. The browser tour
(``tests/e2e/test_member_pages_browser.py``) opens every page a member's
sidebar offers and every Settings tab they see, and holds the count of
refused API calls at zero, with the owner's tour as its control.
"""

from __future__ import annotations

import inspect
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
UI = "kazma-ui/kazma_ui/"

#: The guard a page asks before an admin-only call.
GUARD = re.compile(r"kazmaInstallSettings\(\)|_installSettingsHere\(\)|_adminHere\(\)")

#: How far before the call the guard is looked for (lines).
GUARD_WINDOW = 15

#: Scripts that only an admin's page, or only the Install area of Settings,
#: runs. A member's Settings shows My account and This space (``data-areas``
#: on ``#settings-root``): ``settings_core.init`` returns before Install's
#: loads, and Install's tabs are not drawn.
ADMIN_SCRIPTS: dict[str, str] = {
    "static/js/settings_agent.js": "Settings > Install: the agent, memory backends, proxy, logging",
    "static/js/settings_alerts.js": "Settings > Install: alerts",
    "static/js/settings_hub.js": "Settings > Install: models and providers",
    "static/js/settings_integrations.js": "Settings > Install: integrations",
    "static/js/settings_ops.js": "Settings > Install: backups, updates, operations",
    "static/js/settings_provider_setup.js": "Settings > Install: adding a provider",
    "static/js/settings_core.js": "Settings: its Install loads run after init's member return",
    "static/js/models.js": "Settings > Install: models",
    "static/js/memory_model.js": "Settings > Install and /setup: the embedder",
    "static/js/sign_in_settings.js": "Settings > Install: sign-in and invitations",
    "static/js/setup_guide.js": "/setup, the admin's page",
    "static/js/mcp.js": "/mcp, the admin's page (platform_rbac._ADMIN_PREFIXES)",
    "templates/mcp.html": "/mcp, the admin's page (platform_rbac._ADMIN_PREFIXES)",
}

_API = re.compile(r"""['"`](/api/[A-Za-z0-9_\-/.]*)""")
#: A handler that asks for the admin itself, called or handed to a thread.
_ADMIN_IN_HANDLER = re.compile(r"\b_?require_admin\b|\badmin_decision\b")


def _sources() -> dict[str, str]:
    listed = subprocess.run(
        ["git", "ls-files", UI + "static/js", UI + "templates"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout.split()
    return {path[len(UI):]: (ROOT / path).read_text(encoding="utf-8")
            for path in listed
            if path.endswith((".js", ".html")) and ".min." not in path and "/vendor/" not in path}


def _route_rx(path: str) -> re.Pattern:
    out = ""
    for part in re.split(r"(\{[^}]+\})", path):
        out += r"[^/]+" if part.startswith("{") else re.escape(part)
    return re.compile("^" + out + "/?$")


#: Routes whose handler refuses every caller but the admin (every method at
#: the path). Held equal to what the handlers say (the scan below).
HANDLER_ADMIN_ONLY: tuple[str, ...] = (
    "/api/backup/{dir_name}",
    "/api/backup/{dir_name}/archive",
    "/api/backup/{dir_name}/download",
    "/api/dashboard/answer-quality",
    "/api/dashboard/spend-by-person",
    "/api/dashboard/spend-today",
    "/api/dashboard/usage",
    "/api/documents/ops/audit",
    "/api/documents/ops/maintenance/dry-run",
    "/api/documents/ops/maintenance/run",
    "/api/guide/check/{topic_id}",
    "/api/saas/status",
    "/api/saas/tenants",
    "/api/saas/users",
    "/api/saas/users/{username}",
    "/api/sessions",
    "/api/sessions/clear-all",
    "/api/sessions/{thread_id}",
    "/api/skills/install",
    "/api/skills/toggle",
    "/api/skills/uninstall",
    "/api/spaces/import",
    "/api/swarm/autoscaler/reap",
    "/api/swarm/tasks/{task_id}/approve",
    "/api/swarm/tasks/{task_id}/cancel",
    "/api/swarm/tasks/{task_id}/reject",
    "/api/swarm/tasks/{task_id}/retry",
    "/api/swarm/templates/{name}",
    "/api/x/reply/owner-override",
    "/api/x/reply/subjects",
)

#: Routes whose handler asks about the admin for some callers only.
HANDLER_SOMETIMES_ADMIN: dict[str, str] = {
    "/api/kb/libraries": "members list their libraries, only admins may lift the crawl limit",
    "/api/settings/memory/merge-kb": "only a PUT changing the installation page limit requires admin here",
    "/api/dashboard/status": "only an admin sees the install's cost breaker and silence timer",
    "/api/memory/graph/clear": "another space's graph needs the admin; the caller's own is theirs",
    "/api/swarm/templates": "GET lists the templates for every role; only POST is the admin's",
    "/api/x/reply": "GET reports whether this caller may edit subjects; other methods on this path do not ask",
}

#: Admin-only calls a member's page can still make, each with why and the
#: work that closes it. Held both ways.
KNOWN_OPEN: dict[str, str] = {
    "static/js/swarm.js /api/swarm/tasks/{task_id}/approve": (
        "a member granted the swarm (S2-11) sees a checkpoint's buttons, and the handler is the "
        "admin's in every mode: whose task-actions these are is the owner's decision (report, 2026-12-05)"),
    "static/js/swarm.js /api/swarm/tasks/{task_id}/reject": "as approve",
    "static/js/swarm.js /api/swarm/tasks/{task_id}/cancel": "as approve",
    "static/js/swarm.js /api/swarm/tasks/{task_id}/retry": "as approve",
    "static/js/swarm.js /api/swarm/dispatch": (
        "the swarm feature (S2-11) names it, and the swarm's role table keeps it the admin's "
        "'until feature grants give the swarm to others': which one holds is the owner's decision"),
    "static/js/swarm.js /api/swarm/approvals/{approval_id}/decide": "as dispatch",
}


def _scan_handlers(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[tuple[str, bool]]]:
    """``path -> [(method, asks for the admin)]`` of the built app's routes
    (``secured_app``: its secret and vault key go back after the test)."""
    from tests._secured_app import secured_app
    from tests.test_api_route_callers import _all_routes

    out: dict[str, list[tuple[str, bool]]] = {}
    # An included router's route is a context with the route's path and
    # endpoint, not an APIRoute.
    for route in _all_routes(secured_app(monkeypatch).routes):
        path, endpoint = getattr(route, "path", ""), getattr(route, "endpoint", None)
        if not path.startswith("/api/") or endpoint is None:
            continue
        try:
            source = inspect.getsource(endpoint)
        except (OSError, TypeError):
            continue
        asks = bool(_ADMIN_IN_HANDLER.search(source))
        for method in sorted(getattr(route, "methods", None) or ()):
            out.setdefault(path, []).append((method, asks))
    return out


def swarm_admin_routes() -> list[str]:
    """The swarm's own role table (``swarm_panel.route_roles``): a path every
    method of which is the admin's (``admin``), or the install's read, which
    is the admin's once Spaces is enforced (``install_read``)."""
    from kazma_ui.swarm_panel.route_roles import SWARM_ROUTE_ROLES

    by_path: dict[str, set[str]] = {}
    for (_method, path), role in SWARM_ROUTE_ROLES.items():
        by_path.setdefault(path, set()).add(role)
    return sorted(path for path, roles in by_path.items() if roles <= {"admin", "install_read"})


@pytest.fixture(scope="module")
def handler_admin_routes() -> list[str]:
    """Every path refused to a member outside the role table: by its handler,
    or by the swarm's own table."""
    return sorted(set(HANDLER_ADMIN_ONLY) | set(swarm_admin_routes()))


def test_the_handler_lists_are_what_the_handlers_say(monkeypatch) -> None:
    scanned = _scan_handlers(monkeypatch)
    asking = {path for path, rows in scanned.items() if any(asks for _, asks in rows)}
    every = {path for path, rows in scanned.items() if rows and all(asks for _, asks in rows)}
    declared = set(HANDLER_ADMIN_ONLY) | set(HANDLER_SOMETIMES_ADMIN)
    assert sorted(asking - declared) == [], "a handler asks for the admin: declare it"
    assert sorted(declared - asking) == [], "declared, but no handler asks any more"
    assert sorted(set(HANDLER_ADMIN_ONLY) - every) == [], "a method at the path is not the admin's"


def _calls_on(text: str, match: re.Match) -> list[str]:
    """The paths a call names: the literal, and the literal joined with a
    quoted ``/...`` piece later on its line (``'/api/x/' + id + '/approve'``)."""
    literal = match.group(1)
    out = [literal]
    end_of_line = text.find("\n", match.end())
    rest = text[match.end():end_of_line if end_of_line != -1 else len(text)]
    if literal.endswith("/"):
        for piece in re.findall(r"""['"`](/[A-Za-z0-9_\-/.]+)['"`]""", rest):
            out.append(literal + "X" + piece)
    return out


#: The methods a page's call may use: a path is the admin's when every one is.
_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


def kept_from_a_member(path: str) -> bool:
    """Whether a member (Spaces enforced) is refused *path* by every method:
    an install route outside ``auth.MEMBER_INSTALL_ROUTES`` (2026-12). A
    member's page exists only once Spaces is enforced."""
    from unittest.mock import patch

    from kazma_core.spaces import scope
    from kazma_ui.auth import kept_from_the_install

    with patch.object(scope, "_enforced", True):
        return all(kept_from_the_install(path, method) for method in _METHODS)


def admin_only(literal: str, handler_routes: list[str]) -> bool:
    """Whether the API path a page names is refused to an operator: by the
    role table, by the install rule a member meets (:func:`kept_from_a_member`),
    or by a handler that is the admin's whole (exact path)."""
    from kazma_core.security.platform_rbac import role_allows

    path = literal.rstrip("/") or literal
    if not role_allows("operator", path, "GET"):
        return True
    if literal.endswith("/"):
        # A prefix a path is built from ('/api/x/' + id): it calls no route
        # by itself; what it is joined with is read by _calls_on.
        return False
    if kept_from_a_member(path):
        return True
    return any(_route_rx(route).match(path) for route in handler_routes)


def _route_of(path: str, handler_routes: list[str]) -> str:
    return next((route for route in handler_routes if _route_rx(route).match(path)), path)


def unguarded(sources: dict[str, str], handler_routes: list[str],
              admin_scripts: dict[str, str] | None = None,
              known_open: dict[str, str] | None = None) -> list[str]:
    """``file:line path`` of every admin-only call no guard comes before."""
    declared = ADMIN_SCRIPTS if admin_scripts is None else admin_scripts
    known = KNOWN_OPEN if known_open is None else known_open
    out = []
    for name, text in sorted(sources.items()):
        if name in declared:
            continue
        lines = text.splitlines()
        for match in _API.finditer(text):
            line = text.count("\n", 0, match.start())
            for path in _calls_on(text, match):
                if not admin_only(path, handler_routes):
                    continue
                if f"{name} {_route_of(path, handler_routes)}" in known:
                    continue
                window = "\n".join(lines[max(0, line - GUARD_WINDOW):line + 1])
                if not GUARD.search(window):
                    out.append(f"{name}:{line + 1} {path}")
    return out


def test_the_known_open_calls_are_still_there(handler_admin_routes) -> None:
    sources = _sources()
    seen = set()
    for name, text in sources.items():
        for match in _API.finditer(text):
            for path in _calls_on(text, match):
                seen.add(f"{name} {_route_of(path, handler_admin_routes)}")
    assert sorted(set(KNOWN_OPEN) - seen) == [], "closed: take it out of KNOWN_OPEN"


def test_every_admin_only_call_of_a_members_page_asks_first(handler_admin_routes) -> None:
    assert unguarded(_sources(), handler_admin_routes) == []


def test_the_declared_admin_scripts_exist_and_call_the_admins_routes(handler_admin_routes) -> None:
    sources = _sources()
    for name in ADMIN_SCRIPTS:
        assert name in sources, f"{name} is declared but gone"
        literals = [m.group(1) for m in _API.finditer(sources[name])]
        assert any(admin_only(lit, handler_admin_routes) for lit in literals), (
            f"{name} calls no admin route: it is a member's script, take it out of ADMIN_SCRIPTS")


def test_the_handler_scan_finds_the_documents_audit(handler_admin_routes) -> None:
    """Control: the route live met is refused in its handler, not by the role
    table; the scan must see it."""
    assert "/api/documents/ops/audit" in handler_admin_routes
    assert admin_only("/api/documents/ops/audit", handler_admin_routes)
    assert not admin_only("/api/documents/ops/capacity", handler_admin_routes)
    assert admin_only("/api/system/status", handler_admin_routes)
    assert not admin_only("/api/memory/v2/health", handler_admin_routes)


def test_control_a_planted_unguarded_call_is_found(handler_admin_routes) -> None:
    sources = dict(_sources())
    sources["static/js/planted.js"] = "function x() {\n  return fetch('/api/system/status');\n}\n"
    assert unguarded(sources, handler_admin_routes) == ["static/js/planted.js:2 /api/system/status"]
    guarded = "function x() {\n  if (!window.kazmaInstallSettings()) return;\n  return fetch('/api/system/status');\n}\n"
    sources["static/js/planted.js"] = guarded
    assert unguarded(sources, handler_admin_routes) == []


def test_control_the_memory_pages_status_poll_without_its_guard_is_found(handler_admin_routes) -> None:
    sources = dict(_sources())
    text = sources["static/js/memory_console.js"]
    assert GUARD.search(text), "the Memory page asks before its admin calls"
    sources["static/js/memory_console.js"] = GUARD.sub("true", text)
    found = unguarded(sources, handler_admin_routes)
    assert any(item.endswith(" /api/system/status") for item in found), found
    assert any(item.endswith(" /api/memory/v2/queue") for item in found), found


def test_control_a_members_unguarded_call_to_an_install_route_is_found(handler_admin_routes, monkeypatch) -> None:
    """2026-12: once Spaces is enforced an install route outside
    ``auth.MEMBER_INSTALL_ROUTES`` is the admin's. The chat page's saved
    profiles, read with no guard as it was, are found; with the install
    rule taken out (the role table alone), they were not."""
    sources = dict(_sources())
    sources["static/js/planted.js"] = "function x() {\n  return fetch('/api/models/saved');\n}\n"
    assert unguarded(sources, handler_admin_routes) == ["static/js/planted.js:2 /api/models/saved"]
    assert not admin_only("/api/models/options", handler_admin_routes), "a declared member route"
    monkeypatch.setattr(sys.modules[__name__], "kept_from_a_member", lambda path: False)
    assert unguarded(sources, handler_admin_routes) == []


def test_control_an_undeclared_admin_script_is_found(handler_admin_routes) -> None:
    declared = {k: v for k, v in ADMIN_SCRIPTS.items() if k != "static/js/setup_guide.js"}
    assert any(item.startswith("static/js/setup_guide.js:")
               for item in unguarded(_sources(), handler_admin_routes, declared))
