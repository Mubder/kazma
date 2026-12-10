"""A shared space's Development routes show nothing of the owner's machine
(2026-12).

A shared space with a project folder gives Development to the people who
hold it, in the space's own folder; the file tools there see nothing else
(``workspace.path_policy``). The Workspace page's routes did not keep to it:

* ``GET /api/workspace/extra-roots`` listed the owner's folders outside the
  workspace (an install-wide list), and ``request_path_access`` asked there
  wrote a grant into that list, where it opened the folder in the owner's
  space;
* ``GET /api/workspace/suggest`` listed the child folders of any folder of
  the machine to a person who may choose none;
* ``GET /api/workspace/tree`` fell back to the install's selected path -- the
  owner's workspace -- when the space had no workspace row;
* bookmarks had no space: a member listed and deleted the owner's.

Now the extra roots and every folder grant are the owner's space's alone
(``path_grants.machine_folders_refusal``, asked by the route, the grant
writers and the check before the card), the suggestions are the admin's, the
tree of a shared space is its own folder, and a bookmark is its space's.
Before Spaces nothing changes.

Class gate: every Development GET route of the built app, asked by a member
with Development in a shared space through the whole middleware stack, with
the owner's folders, extra roots, workspace and a bookmark planted: no answer
names any of them. Negative control: the old rules (the roots and grants for
every space, one bookmark list) and the walk finds the owner's things.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from kazma_core.agent.tool_refusal import RefusedBeforeEffect
from kazma_core.config_store import get_config_store
from kazma_core.security import platform_rbac
from kazma_core.security.web_sessions import SESSION_COOKIE, create_session
from kazma_core.spaces import people, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID, bind_scope
from kazma_core.stores import bookmarks as bookmarks_mod
from kazma_core.workspace import path_grants
from kazma_ui import space_binding
from kazma_ui.route_scopes import is_development_route

from tests._secured_app import SECRET, call, secured_app
from tests._space_matrix import Matrix
from tests.test_route_scopes import served_routes

MARK = "ownersecret"
JSON = {"content-type": "application/json"}
OWNER = {"x-kazma-secret": SECRET, space_binding.SPACE_HEADER: OWNER_SPACE_ID}


@pytest.fixture
def world(monkeypatch, tmp_path):
    monkeypatch.setattr(platform_rbac, "multi_user_enabled", lambda: False)
    app = secured_app(monkeypatch)
    monkeypatch.setattr(scope, "_enforced", True)
    store = get_config_store()
    bookmarks_mod.reset_bookmark_store()
    owner_root = tmp_path / f"{MARK}-root"
    owner_ws = tmp_path / f"{MARK}-ws"
    project = tmp_path / "project"
    for folder in (owner_root, owner_ws, project):
        folder.mkdir()
    (owner_ws / f"{MARK}-file.txt").write_text("the owner's", encoding="utf-8")
    (project / "shared.txt").write_text("the space's", encoding="utf-8")
    saved = {key: store.get(key) for key in ("workspace.extra_roots", "workspace.selected_path")}
    with Matrix() as matrix:
        dev = people.create_shared_space("Dev", kind="host", project_folder=str(project), by=OWNER_ACCOUNT_ID)
        people.add_member(dev["id"], matrix.account_a, by=OWNER_ACCOUNT_ID)
        people.set_features(matrix.account_a, {"development": True}, by=OWNER_ACCOUNT_ID)
        with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
            path_grants.set_durable_roots([{"path": str(owner_root), "mode": "read", "label": f"{MARK}-label"}])
            owner_mark = bookmarks_mod.get_bookmark_store().create_bookmark(f"{MARK}-bookmark", "file", str(owner_ws))
        store.set("workspace.selected_path", str(owner_ws), category="workspace")
        try:
            yield {"app": app, "matrix": matrix, "dev": dev["id"], "tmp": tmp_path, "owner_root": owner_root,
                   "owner_bookmark": owner_mark["id"], "project": project}
        finally:
            for key, value in saved.items():
                if value is None:
                    store.delete(key)
                else:
                    store.set(key, value, category="workspace")
            with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
                bookmarks_mod.get_bookmark_store().delete_bookmark(owner_mark["id"])
            bookmarks_mod.reset_bookmark_store()


def _member(world) -> dict[str, str]:
    person = world["matrix"].principal_a
    sid = create_session(role="operator", actor="login", username=person["username"], user_id=person["user_id"])
    return {**JSON, "cookie": f"{SESSION_COOKIE}={sid}", "origin": "http://127.0.0.1:59999",
            "x-requested-with": "XMLHttpRequest", space_binding.SPACE_HEADER: world["dev"]}


def _ask(world, method: str, path: str, body: bytes = b"", query: str = "") -> Any:
    return call(world["app"], method, path, body=body, headers=_member(world), query=query.encode())


# ── the behaviour ───────────────────────────────────────────────────────


def test_a_member_never_reads_the_owner_s_extra_roots(world) -> None:
    answer = _ask(world, "GET", "/api/workspace/extra-roots")
    assert answer.status == 200, answer.body
    assert MARK not in answer.body.decode(), "a member read the owner's folders outside the workspace"
    assert answer.json()["extra_roots"] == [] and answer.json()["here"] is False


def test_the_owner_s_extra_roots_stay_the_owner_s(world) -> None:
    answer = call(world["app"], "GET", "/api/workspace/extra-roots", headers=OWNER)
    assert answer.status == 200 and MARK in answer.body.decode() and answer.json().get("here") is not False


def test_no_folder_grant_is_made_in_a_shared_space(world) -> None:
    from kazma_core.agent.tool_builtins.filesystem import _request_path_access_sync

    matrix = world["matrix"]
    other = world["tmp"] / "elsewhere"
    other.mkdir()
    before = get_config_store().get("workspace.extra_roots")
    with bind_scope(world["dev"], matrix.account_a):
        assert path_grants.grant_refusal(str(other), "read"), "the check before the card let a grant through"
        with pytest.raises(RefusedBeforeEffect):
            _request_path_access_sync(str(other), "read", "durable", "")
        with pytest.raises(ValueError):
            path_grants.set_durable_roots([{"path": str(other), "mode": "read"}])
    assert get_config_store().get("workspace.extra_roots") == before, "a shared space wrote the owner's list"


def test_a_member_lists_none_of_the_machine_s_folders(world) -> None:
    answer = _ask(world, "GET", "/api/workspace/suggest", query=f"path={world['tmp']}")
    assert MARK not in answer.body.decode(), "a member listed the owner's machine's folders"
    assert answer.status == 403 and answer.json()["error"] == "not_yours"


def test_the_admin_still_chooses_among_the_machine_s_folders(world) -> None:
    answer = call(world["app"], "GET", "/api/workspace/suggest", headers=OWNER,
                  query=f"path={world['tmp']}".encode())
    assert answer.status == 200, answer.body


def test_a_shared_space_s_tree_is_its_own_folder(world) -> None:
    answer = _ask(world, "GET", "/api/workspace/tree")
    text = answer.body.decode()
    assert MARK not in text, "the shared space's tree was the owner's workspace"
    assert answer.status == 200 and "shared.txt" in text, text[:300]


def test_a_shared_space_with_no_workspace_row_never_shows_the_owner_s(world) -> None:
    """With no workspace of its own the tree fell back to the install's
    selected path, the owner's workspace."""
    from kazma_core.stores import get_workspace_store

    with bind_scope(world["dev"], world["matrix"].account_a):
        store = get_workspace_store()
        for row in store.list_workspaces():
            store.delete_workspace(row["id"])
        assert not store.list_workspaces()
    answer = _ask(world, "GET", "/api/workspace/tree")
    assert MARK not in answer.body.decode(), "the shared space's tree was the owner's workspace"
    assert answer.status == 200, answer.body


def test_a_link_out_of_the_space_s_folder_is_never_named_in_its_tree(world) -> None:
    """The tree walks the space's own folder now: an entry whose real path
    leaves it (a junction, a link) is skipped, never entered or named."""
    import os
    import sys

    outside = world["tmp"] / "outside"
    outside.mkdir()
    (outside / f"{MARK}-linked.txt").write_text("outside", encoding="utf-8")
    link = world["project"] / "elsewhere"
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(outside), str(link))
    else:
        os.symlink(outside, link, target_is_directory=True)
    answer = _ask(world, "GET", "/api/workspace/tree")
    assert answer.status == 200, answer.body
    text = answer.body.decode()
    assert "shared.txt" in text and MARK not in text and "elsewhere" not in text, text[:400]


def test_a_member_never_lists_or_deletes_the_owner_s_bookmarks(world) -> None:
    listed = _ask(world, "GET", "/api/bookmarks")
    assert listed.status == 200 and MARK not in listed.body.decode(), "a member listed the owner's bookmarks"
    gone = _ask(world, "DELETE", f"/api/bookmarks/{world['owner_bookmark']}")
    assert gone.status == 404, gone.body
    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        assert bookmarks_mod.get_bookmark_store().get_bookmark(world["owner_bookmark"]), (
            "a member deleted the owner's bookmark")
    made = _ask(world, "POST", "/api/bookmarks",
                body=json.dumps({"name": "ours", "type": "file", "target": str(world["project"])}).encode())
    assert made.status == 201, made.body
    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        names = {b["name"] for b in bookmarks_mod.get_bookmark_store().list_bookmarks()}
    assert "ours" not in names and f"{MARK}-bookmark" in names


def test_before_spaces_one_bookmark_list_and_the_roots_as_before(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", False)
    store = bookmarks_mod.BookmarkStore(db_path=str(tmp_path / "settings.db"))
    try:
        made = store.create_bookmark("one", "url", "https://example.test")
        with bind_scope("s_other", "acct_other"):
            assert [b["name"] for b in store.list_bookmarks()] == ["one"]
            assert store.delete_bookmark(made["id"])
    finally:
        store.close()
    assert path_grants.machine_folders_refusal() is None


# ── the class gate ──────────────────────────────────────────────────────


def _development_gets(app: Any) -> list[str]:
    return sorted({p for m, p in served_routes(app) if m == "GET" and is_development_route(p, "GET")})


def _filled(path: str) -> str:
    return "/".join("x1" if part.startswith("{") else part for part in path.split("/"))


def _naming_the_owner_s(world, paths: list[str]) -> list[str]:
    out = []
    for path in paths:
        answer = _ask(world, "GET", _filled(path), query=f"path={world['tmp']}")
        if MARK in answer.body.decode("utf-8", "replace"):
            out.append(f"GET {path} -> {answer.status}")
    return out


def test_no_development_route_shows_a_member_the_owner_s_machine(world) -> None:
    paths = _development_gets(world["app"])
    assert {"/api/workspace/extra-roots", "/api/workspace/suggest", "/api/workspace/tree",
            "/api/bookmarks"} <= set(paths), paths
    named = _naming_the_owner_s(world, paths)
    assert not named, (
        "A Development route showed a member in a shared space the owner's folders, extra roots, "
        "workspace or bookmarks; keep it to the space's own:\n  " + "\n  ".join(named))


# ── negative controls ──────────────────────────────────────────────────


def _old_rules(monkeypatch) -> None:
    """Today's code: the roots and grants for every space, one bookmark list."""
    monkeypatch.setattr(path_grants, "machine_folders_refusal", lambda: None)
    monkeypatch.setattr(bookmarks_mod.BookmarkStore, "_space", staticmethod(lambda: None))


def test_control_the_old_rules_show_the_member_the_owner_s(world, monkeypatch) -> None:
    _old_rules(monkeypatch)
    named = _naming_the_owner_s(world, ["/api/workspace/extra-roots", "/api/bookmarks"])
    assert named == ["GET /api/workspace/extra-roots -> 200", "GET /api/bookmarks -> 200"], named


def test_control_the_old_rules_delete_the_owner_s_bookmark(world, monkeypatch) -> None:
    _old_rules(monkeypatch)
    with pytest.raises(AssertionError, match="listed the owner's bookmarks"):
        test_a_member_never_lists_or_deletes_the_owner_s_bookmarks(world)


def test_control_the_old_rules_write_a_grant_into_the_owner_s_list(world, monkeypatch) -> None:
    _old_rules(monkeypatch)
    with pytest.raises((AssertionError, pytest.fail.Exception)):
        test_no_folder_grant_is_made_in_a_shared_space(world)
