"""Spaces S1-27: count, export and erase one space, from the registry.

Every ``row`` store of ``store_registry.SPACE_RULES`` is made by its own code
in this run's data folder. A word is planted for space A, and another for
space B, into every content column the registry names, of every table, with
the space found the way the store finds it (a space column, a thread of the
space, a field of a JSON column, a row it hangs from); and into the space's
settings, secrets and files. Then:

* A's count says what A holds; A's export holds A's word and never B's;
* after A is erased, no column of any table of any database, and no file,
  holds A's word -- and every place B's word was is still there.

Controls: yesterday's erase -- one store left out -- leaves A's word behind;
a table with no rule refuses the count; the admin cannot export a member's
space, and erases a person's space only once the person is deleted.
"""

from __future__ import annotations

import ast
import io
import os
import sqlite3
import stat
import sys
import zipfile
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from kazma_core import paths
from kazma_core.config_store import get_config_store
from kazma_core.spaces import identity, people, scope, space_data
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID
from kazma_core.store_registry import SPACE_RULES

from tests._space_world import A, B, _where_word, plant_world


@pytest.fixture
def world(monkeypatch, tmp_path):
    yield from plant_world(monkeypatch, tmp_path)


def test_every_row_store_was_made_and_planted(world) -> None:
    content_stores = {name for name, rule in SPACE_RULES.items()
                      if rule.kind == "row" and rule.content and "*" not in name}
    made = set(world["made"]) | {"settings.db", "vault.db"}
    missing = sorted(content_stores - made - {"chat_sessions_spool.db", "chat_sessions_test.db",
                                               "documents-jobs-fallback.db", "x_posts.db", "x_audit.db",
                                               "x_datasets.db", "chat_inbox.db", "chat_outbox.db"})
    assert missing == [], missing
    planted_stores = {item.split(":")[0] for item in world["planted"][A]}
    assert len(planted_stores) >= 20, sorted(planted_stores)


def test_a_count_says_what_a_holds(world) -> None:
    counts = space_data.count_space(A)
    assert counts["rows"] >= len(world["planted"][A]), counts
    assert counts["settings"] == 2 and counts["secrets"] == 1 and counts["files"] == 1, counts


def test_a_table_a_feature_makes_on_first_use_is_counted(world, monkeypatch) -> None:
    """The approval bus makes ``hitl_watchers`` the first time a process
    watches for approvals, never with the gate schema: live's hitl_gates.db
    holds it, and S1-27's walk refused every count, export and erase there
    (``unknown_table``) until it had a rule. The world makes it by the bus's
    own code; the rules without its entry are the control."""
    with closing(sqlite3.connect(str(paths.data_dir() / "hitl_gates.db"))) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "hitl_watchers" in tables
    assert space_data.count_space(A)["rows"] >= len(world["planted"][A])
    without = {key: rule for key, rule in space_data.TABLE_RULES.items() if key != ("hitl_gates.db", "hitl_watchers")}
    monkeypatch.setattr(space_data, "TABLE_RULES", without)
    with pytest.raises(space_data.SpaceDataRefused) as refused:
        space_data.count_space(A)
    assert refused.value.code == "unknown_table" and "hitl_watchers" in str(refused.value)


def test_an_export_holds_its_own_space_and_never_the_other(world, tmp_path) -> None:
    target = tmp_path / "a.zip"
    space_data.export_space(A, target)
    with zipfile.ZipFile(target) as zipped:
        text = "\n".join(zipped.read(name).decode("utf-8", "replace") for name in zipped.namelist())
    assert world["words"][A] in text
    assert world["words"][B] not in text
    import fnmatch

    held = {item.split(":")[0] for item in world["planted"][A]}
    exported = {name.split("/")[1] for name in zipfile.ZipFile(target).namelist() if name.startswith("stores/")}
    # A store family is exported under its file's name.
    missing = {name for name in held - exported - {"thread_scopes.db"}
               if not any(fnmatch.fnmatch(found, name) for found in exported)}
    assert not missing, sorted(missing)


def test_after_erasing_a_no_store_holds_its_word_and_b_is_whole(world) -> None:
    before_a = _where_word(world["words"][A])
    before_b = _where_word(world["words"][B])
    assert len(before_a) >= 20, before_a
    erased = space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert erased["rows"] >= len(world["planted"][A]), erased
    assert _where_word(world["words"][A]) == {}
    assert _where_word(world["words"][B]) == before_b
    assert A not in identity.read_registry()["spaces"]
    assert identity.read_registry()["events"][-1]["kind"] == "space_erased"


def _documents_db() -> Path:
    from kazma_core.documents.config import get_document_storage_root

    return Path(get_document_storage_root()) / "documents.db"


def _guards() -> set[str]:
    with closing(sqlite3.connect(str(_documents_db()))) as conn:
        return {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'document_job_events'")}


def test_an_append_only_table_is_erased_and_keeps_its_guard(world) -> None:
    """document_job_events refuses every delete (its no-delete trigger), and
    an install whose document job queue is SQLite keeps it in documents.db:
    the erase failed there with "document job events are immutable" (CI,
    2026-11-20, when an earlier test had made the queue's tables). The erase
    lifts the guard inside its own transaction and puts it back."""
    assert any(item.startswith("documents.db:document_job_events") for item in world["planted"][A]), \
        sorted(item for item in world["planted"][A] if item.startswith("documents.db"))
    before = _guards()
    assert "document_job_events_no_delete" in before
    space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert _guards() == before
    with closing(sqlite3.connect(str(_documents_db()))) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("DELETE FROM document_job_events")


def test_a_read_only_file_does_not_stop_an_erase(world) -> None:
    """Windows deletes no read-only file (git's objects are): the erase raised
    there, and again at every try, with the space closed."""
    from kazma_core.spaces.files import FILES, moving_dir, space_dir

    for folder in (space_dir(A) / FILES / "repo" / "objects", moving_dir(A) / ("a" * 32)):
        folder.mkdir(parents=True)
        (folder / "x").write_bytes(b"x")
        os.chmod(folder / "x", stat.S_IREAD)
    erased = space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert erased["files"] >= 2 and not space_dir(A).exists() and not moving_dir(A).exists()
    assert A not in identity.read_registry()["spaces"], "it is closed and never erased"


def _linked(link: Path, target: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


@pytest.mark.parametrize("there", [True, False])
def test_an_erase_of_a_space_whose_folder_is_a_link_is_refused_loudly(world, tmp_path, there) -> None:
    """On Windows it answered done, and the words stayed where the link leads:
    the handler for read-only files took ``rmtree``'s refusal for its own."""
    from kazma_core.spaces.files import space_dir

    elsewhere = tmp_path / "other-disk"
    elsewhere.mkdir()
    (elsewhere / "words.txt").write_bytes(b"the words")
    space_data.shutil.rmtree(space_dir(A), ignore_errors=True)
    space_dir(A).parent.mkdir(parents=True, exist_ok=True)
    _linked(space_dir(A), elsewhere)
    if not there:
        elsewhere.rename(tmp_path / "away")
    before = space_data.count_space(A)["rows"]
    with pytest.raises(space_data.SpaceDataRefused) as refused:
        space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert refused.value.code == "folder_elsewhere"
    space = identity.read_registry()["spaces"][A]
    assert not space.get("erasing_at") and space_data.count_space(A)["rows"] == before, "something was erased"
    kept = elsewhere if there else tmp_path / "away"
    assert (kept / "words.txt").read_bytes() == b"the words"


def test_a_folder_that_cannot_be_removed_keeps_the_space_to_be_erased_again(world, monkeypatch) -> None:
    from kazma_core.spaces.files import FILES, space_dir

    (space_dir(A) / FILES).mkdir(parents=True, exist_ok=True)
    (space_dir(A) / FILES / "x").write_bytes(b"x")

    def refuses(_folder) -> None:
        raise PermissionError("held")

    for broken in (refuses, lambda _folder: None):  # it raises, or it answers done and is not
        with monkeypatch.context() as patch:
            patch.setattr(space_data, "_remove_folder", broken)
            with pytest.raises(space_data.SpaceDataRefused) as refused:
                space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
        assert refused.value.code == "files_remain" and A in identity.read_registry()["spaces"]
    space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert not space_dir(A).exists() and A not in identity.read_registry()["spaces"]


def test_removing_a_folder_that_is_a_link_is_never_answered_done(tmp_path) -> None:
    """Both of the product's removers that ask a refused delete again."""
    from kazma_core.backup import universal

    (tmp_path / "there").mkdir()
    (tmp_path / "there" / "words.txt").write_bytes(b"w")
    for remove in (space_data._remove_folder, universal._rmtree_force):
        _linked(tmp_path / "link", tmp_path / "there")
        with pytest.raises(OSError):
            remove(tmp_path / "link")
        os.rmdir(tmp_path / "link") if sys.platform == "win32" else (tmp_path / "link").unlink()
    assert (tmp_path / "there" / "words.txt").exists()


def _asks_again(text: str) -> dict[str, bool]:
    """``{function: it looks whether the folder is gone}`` of each function of
    *text* that hands ``rmtree`` a handler of its own."""
    found = {}
    tree = ast.parse(text)
    outer = [*tree.body, *(n for c in tree.body if isinstance(c, ast.ClassDef) for n in c.body)]
    for node in outer:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        calls = [c for c in ast.walk(node) if isinstance(c, ast.Call)]
        if any(k.arg in ("onexc", "onerror") for c in calls for k in c.keywords):
            found[node.name] = any(getattr(c.func, "attr", "") in ("exists", "lexists") for c in calls) or any(
                isinstance(n, ast.Raise) for n in ast.walk(node))
    return found


def test_every_removal_with_a_handler_of_its_own_says_what_stays() -> None:
    """Gate: a handler that swallows is followed by a look, or raises."""
    root = Path(__file__).resolve().parents[1]
    found: dict[str, bool] = {}
    for package in ("kazma-core", "kazma-ui", "kazma-cli", "kazma-gateway", "kazma-skills", "kazma-tui"):
        for path in (root / package).rglob("*.py"):
            if "tests" not in path.parts and "rmtree" in (text := path.read_text(encoding="utf-8", errors="replace")):
                found |= {f"{path.stem}.{name}": said for name, said in _asks_again(text).items()}
    assert {"space_data._remove_folder", "universal._rmtree_force", "restore._force_rmtree"} <= set(found)
    assert all(found.values()), found


def test_control_a_handler_that_swallows_is_caught() -> None:
    planted = "def gone(p):\n    def again(f, t, e):\n        f(t)\n    shutil.rmtree(p, onexc=again)\n"
    assert _asks_again(planted) == {"gone": False}


def test_control_without_lifting_the_guard_the_erase_fails(world, monkeypatch) -> None:
    monkeypatch.setattr(space_data, "_lift_delete_guards", lambda conn, tables: [])
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    # Nothing of that file went: one file's rows go together or not at all.
    assert any(key.startswith("documents.db") for key in _where_word(world["words"][A]))


def test_control_yesterdays_erase_misses_a_store(world, monkeypatch) -> None:
    real = space_data.store_paths
    monkeypatch.setattr(space_data, "store_paths",
                        lambda: [(name, path) for name, path in real() if name != "memory_state.db"])
    space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    left = _where_word(world["words"][A])
    assert left and all(key.startswith(Path(paths.primary_memory_db()).name) for key in left), left


def test_control_a_table_with_no_rule_refuses_the_count(world) -> None:
    with closing(sqlite3.connect(str(paths.data_dir() / "agent_artifacts.db"))) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS planted_unknown (note TEXT)")
        conn.commit()
    try:
        with pytest.raises(space_data.SpaceDataRefused) as refused:
            space_data.count_space(A)
        assert refused.value.code == "unknown_table"
    finally:
        with closing(sqlite3.connect(str(paths.data_dir() / "agent_artifacts.db"))) as conn:
            conn.execute("DROP TABLE planted_unknown")
            conn.commit()


def test_a_postgres_copy_of_memory_that_cannot_be_reached_refuses_and_changes_nothing(world, monkeypatch) -> None:
    """Memory's Postgres copy is walked with the rest (2026-12: until then
    every count, export and erase on such an install refused, and a deleted
    person's space could never be erased). One that cannot be reached
    refuses the count and the erase, the erase before anything changes: the
    space is not closed, and every word is where it was."""
    from kazma_core.memory import backends

    away = "postgresql://kazma@127.0.0.1:1/kazma_away"
    cfg = backends.get_backends_cfg()
    monkeypatch.setattr(backends, "get_backends_cfg",
                        lambda: {**cfg, "state": {"provider": "postgres", "url": away}})
    assert [part.name for part in space_data._pg_parts()] == ["postgres-memory"]
    before = _where_word(world["words"][A])
    for call in (lambda: space_data.count_space(A), lambda: space_data.erase_space(A, by=OWNER_ACCOUNT_ID)):
        with pytest.raises(space_data.SpaceDataRefused) as refused:
            call()
        assert refused.value.code == "database_unavailable"
    assert not identity.read_registry()["spaces"][A].get("erasing_at")
    assert _where_word(world["words"][A]) == before


class _Neo4j:
    """Memory's Neo4j copy, as ``graph_backend.neo4j_target`` gives it."""

    def __init__(self, *, answers: bool = True, keeps: bool = False) -> None:
        self.answers, self.keeps, self.cleared = answers, keeps, []

    def reachable(self) -> tuple[bool, str]:
        return self.answers, "" if self.answers else "refused"

    def clear_tenant_edges(self, *, tenant_id: str) -> int:
        self.cleared.append(tenant_id)
        return 3

    def iter_tenant_edges(self, tenant_id: str):
        return iter([{"bid": "b1", "install": None}] if self.keeps else [])


def test_an_erase_takes_the_spaces_edges_out_of_neo4j(world, monkeypatch) -> None:
    """Memory's Neo4j copy held the space's facts as edges after an erase
    (2026-12): they go by the space's tenant, and the copy is read again."""
    neo = _Neo4j()
    monkeypatch.setattr("kazma_core.memory.graph_backend.neo4j_target", lambda: (neo, "ok", "t"))
    erased = space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert neo.cleared == [A] and erased["graph"] == 3


@pytest.mark.parametrize("neo", [_Neo4j(answers=False), None], ids=["unreachable", "no_driver"])
def test_a_neo4j_that_cannot_be_reached_refuses_the_erase_before_anything_changes(world, monkeypatch, neo) -> None:
    monkeypatch.setattr("kazma_core.memory.graph_backend.neo4j_target",
                        lambda: (neo, "ok" if neo else "driver_missing", "t"))
    before = _where_word(world["words"][A])
    with pytest.raises(space_data.SpaceDataRefused) as refused:
        space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert refused.value.code == "graph_unavailable"
    assert not identity.read_registry()["spaces"][A].get("erasing_at")
    assert _where_word(world["words"][A]) == before


def test_an_edge_left_in_neo4j_keeps_the_space_to_be_erased_again(world, monkeypatch) -> None:
    neo = _Neo4j(keeps=True)
    monkeypatch.setattr("kazma_core.memory.graph_backend.neo4j_target", lambda: (neo, "ok", "t"))
    with pytest.raises(space_data.SpaceDataRefused) as refused:
        space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    assert refused.value.code == "graph_unavailable"
    assert A in identity.read_registry()["spaces"]


def test_the_owners_space_is_never_erased(world) -> None:
    with pytest.raises(space_data.SpaceDataRefused) as refused:
        space_data.erase_space(scope.OWNER_SPACE_ID, by=OWNER_ACCOUNT_ID)
    assert refused.value.code == "owners_space"


# ── who may ─────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from kazma_ui.app import create_app

    with TestClient(create_app(), client=("127.0.0.1", 40000), base_url="http://127.0.0.1:9090") as client:
        yield client


def _as(monkeypatch, principal: dict[str, Any]) -> None:
    from kazma_ui import auth

    monkeypatch.setattr(auth, "get_request_principal", lambda request: principal)
    monkeypatch.setattr(auth, "admin_decision",
                        lambda request: "ok" if principal.get("role") == "admin" else "forbidden")


def test_the_admin_counts_but_never_exports_a_members_space(client, monkeypatch) -> None:
    from kazma_core.security.vault import reset_posture_cache

    monkeypatch.setattr(scope, "_enforced", True)
    try:
        person = people.create_person("erase-person", "a-long-enough-password", by=OWNER_ACCOUNT_ID)
        space = person["personal_space"]
        _as(monkeypatch, {"source": "secret", "role": "admin", "user_id": "", "actor": "secret"})
        counted = client.get(f"/api/spaces/{space}/counts")
        assert counted.status_code == 200, counted.text
        sealed_with = {"password": "a-long-password-1"}
        assert client.post(f"/api/spaces/{space}/export", json=sealed_with).status_code == 403
        assert client.delete(f"/api/spaces/{space}").status_code == 403
        _as(monkeypatch, {"source": "session", "role": "operator", "user_id": person["id"], "actor": "login"})
        # Sealed with a password the person chooses (N10): none, or a short one, is refused.
        short = client.post(f"/api/spaces/{space}/export", json={"password": "short"})
        assert short.status_code == 400 and short.json()["error"] == "password_too_short"
        assert client.post(f"/api/spaces/{space}/export", json={}).status_code == 400
        exported = client.post(f"/api/spaces/{space}/export", json=sealed_with)
        assert exported.status_code == 200 and exported.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(exported.content)) as zipped:
            assert "manifest.json" in zipped.namelist()
            assert {info.compress_type for info in zipped.infolist()} == {99}  # every entry sealed
        refused = client.delete(f"/api/spaces/{space}")
        assert refused.status_code == 403
        # Once the person is deleted, the admin erases their closed space.
        people.delete_person(person["id"], by=OWNER_ACCOUNT_ID)
        _as(monkeypatch, {"source": "secret", "role": "admin", "user_id": "", "actor": "secret"})
        assert client.delete(f"/api/spaces/{space}").status_code == 200
        assert space not in identity.read_registry()["spaces"]
    finally:
        get_config_store().delete(identity.REGISTRY_KEY)
        reset_posture_cache()


def test_control_without_spaces_nothing_is_counted(client, monkeypatch) -> None:
    _as(monkeypatch, {"source": "secret", "role": "admin", "user_id": "", "actor": "secret"})
    answer = client.get(f"/api/spaces/{A}/counts")
    assert answer.status_code == 409 and answer.json()["error"] == "spaces_off"


def test_bookmarks_follow_space_erasure(world, tmp_path):
    from kazma_core.spaces import scope
    from kazma_core.stores.bookmarks import BookmarkStore

    with closing(BookmarkStore()) as bookmarks:
        for space in (A, B):
            with scope.bind_scope(space, OWNER_ACCOUNT_ID):
                bookmarks.create_bookmark("link-" + space, "url", "https://example.test/" + space)
        target = tmp_path / "bookmarks.zip"
        space_data.export_space(A, target)
        with zipfile.ZipFile(target) as zipped:
            assert "bookmarks.json" in zipped.namelist()
            assert ("link-" + A).encode() in zipped.read("bookmarks.json")
            assert ("link-" + B).encode() not in zipped.read("bookmarks.json")
        assert space_data.count_space(A)["bookmarks"] == 1
        space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
        with scope.bind_scope(A, OWNER_ACCOUNT_ID):
            assert not bookmarks.list_bookmarks()
        with scope.bind_scope(B, OWNER_ACCOUNT_ID):
            assert len(bookmarks.list_bookmarks()) == 1


def test_erasing_a_space_removes_only_its_own_bindings(world):
    from kazma_core.spaces import chat_apps

    for space in (A, B):
        for part in ("direct", "group"):
            chat_apps._bind(part, "telegram:" + space, {"space": space})
    space_data.erase_space(A, by=OWNER_ACCOUNT_ID)
    for part in chat_apps._bindings().values():
        assert "telegram:" + A not in part
        assert "telegram:" + B in part
