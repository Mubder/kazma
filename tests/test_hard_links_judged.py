"""A hard link to one of Kazma's files is judged as that file (2026-12).

Resolving a path follows symbolic links and junctions, never a hard link: a
hard link is the same file under a second name. A probe made one in the
workspace to a store and read it through ``file_read``: the predicate saw
only the link's own name. Each answer in ``store_registry`` that names
Kazma's files now judges a multiply-linked file by every name it has
(``security.hard_links``: Windows lists them; elsewhere an index of the
multiply-linked files under Kazma's folders).

Behaviour, in both ways of finding the other names: a link to a store, to a
secret file, to the configuration (for a write) and to the install's code
is refused by the answer that guards each, and by ``file_read``'s door; a
link between two of the user's own files is not (negative control); with
the every-name check turned off the store's link opens (the old behaviour);
an index that cannot finish refuses rather than guesses. Gate: every public
path predicate of ``store_registry`` asks every name, or is declared with
why it need not.
"""

from __future__ import annotations

import ast
import logging
import os
import sys
from pathlib import Path

import pytest
from kazma_core.ide.workspace_scope import workspace_path_scope

DEMO = "demo-hard-linked-secret"


@pytest.fixture(params=["listed", "indexed"] if sys.platform == "win32" else ["indexed"])
def mode(request, monkeypatch):
    """How the other names are found: the file system's own list (Windows),
    or the index of Kazma's folders (everywhere else; forced on Windows)."""
    from kazma_core.security import hard_links

    if request.param == "indexed":
        monkeypatch.setattr(hard_links, "_windows_names", lambda _p: None)
    hard_links._forget_indexes()
    yield request.param
    hard_links._forget_indexes()


@pytest.fixture()
def install(tmp_path, monkeypatch, mode):
    """An install, a workspace beside it, and Kazma's files in each place."""
    from kazma_core import paths

    root = tmp_path / "install"
    data = root / "kazma-data"
    home = root / ".kazma"
    code = root / "kazma-core" / "kazma_core"
    for folder in (data / "workspace", home, code, tmp_path / "ws"):
        folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(data))
    monkeypatch.setenv("KAZMA_USER_HOME", str(home))
    monkeypatch.delenv("KAZMA_ENV_FILE", raising=False)
    monkeypatch.setattr(paths, "installed_project_root", lambda: root)
    monkeypatch.setattr(paths, "get_project_root", lambda: root)
    files = {
        "store": data / "memory_state.db",
        "secret": home / "restic.pass",
        "env": root / ".env",
        "config": root / "kazma.yaml",
        "code": code / "authorize.py",
        "mine": tmp_path / "ws" / "mine.txt",
    }
    for path in files.values():
        path.write_text(f"{DEMO}\n", encoding="utf-8")
    links = {}
    for key, path in files.items():
        alias = tmp_path / "ws" / f"alias-of-{key}.txt"
        os.link(path, alias)
        links[key] = alias
    return tmp_path, files, links


def test_a_link_is_judged_as_the_file_it_is(install):
    from kazma_core.store_registry import (
        is_kazma_install_path,
        is_kazma_secret_file,
        is_kazma_store,
    )

    _base, _files, links = install
    assert is_kazma_store(links["store"]), "a link to a store"
    assert is_kazma_store(links["secret"]) and is_kazma_secret_file(links["secret"]), "a secret file"
    assert is_kazma_store(links["env"]) and is_kazma_secret_file(links["env"]), "the install's .env"
    assert is_kazma_store(links["config"], write=True), "the configuration, for a write"
    assert not is_kazma_store(links["config"]), "the configuration stays readable, as itself"
    assert is_kazma_install_path(links["code"]), "the install's code"


def test_a_link_between_the_users_own_files_is_theirs(install):
    """Negative control: two names, neither Kazma's."""
    from kazma_core.store_registry import (
        is_kazma_install_path,
        is_kazma_secret_file,
        is_kazma_store,
    )

    _base, files, links = install
    for path in (files["mine"], links["mine"]):
        assert not is_kazma_store(path) and not is_kazma_store(path, write=True)
        assert not is_kazma_secret_file(path) and not is_kazma_install_path(path)


async def test_file_read_refuses_the_link(install):
    from kazma_core.workspace.path_policy import check_path_access

    base, _files, links = install
    async with workspace_path_scope(base / "ws"):
        for key in ("store", "secret", "env"):
            read = check_path_access(links[key], "read")
            assert not read.allowed, (key, read)
            assert DEMO not in str(read.reason)
        assert check_path_access(links["config"], "read").allowed
        assert not check_path_access(links["config"], "write").allowed
        assert check_path_access(links["mine"], "read").allowed


async def test_control_without_the_every_name_check_the_link_opens(install, monkeypatch):
    """The old behaviour: judged by its own name, the link was any file."""
    from kazma_core import store_registry
    from kazma_core.workspace.path_policy import check_path_access

    monkeypatch.setattr(store_registry, "_by_another_name", lambda *_a, **_k: False)
    base, _files, links = install
    async with workspace_path_scope(base / "ws"):
        assert check_path_access(links["store"], "read").allowed
        assert check_path_access(links["secret"], "read").allowed


def test_an_index_that_cannot_finish_refuses(install, monkeypatch, caplog):
    """A file whose other names could not all be looked for is not opened as
    the user's: the index stopped at its budget, said in a warning."""
    from kazma_core.security import hard_links
    from kazma_core.store_registry import is_kazma_store

    _base, _files, links = install
    monkeypatch.setattr(hard_links, "_windows_names", lambda _p: None)
    monkeypatch.setattr(hard_links, "INDEX_BUDGET", 1)
    hard_links._forget_indexes()
    with caplog.at_level(logging.WARNING, logger="kazma_core.security.hard_links"):
        assert is_kazma_store(links["mine"])
    assert any("stopped indexing" in r.getMessage() for r in caplog.records), caplog.text


def test_an_ordinary_file_costs_no_lookup(install, monkeypatch):
    """One name, one stat: the lookup is never asked."""
    from kazma_core.security import hard_links
    from kazma_core.store_registry import is_kazma_store

    base, _files, _links = install
    plain = base / "ws" / "plain.txt"
    plain.write_text("x", encoding="utf-8")

    def _never(*_a, **_k):
        raise AssertionError("looked up the names of a file with one name")

    monkeypatch.setattr(hard_links, "other_names", _never)
    assert not is_kazma_store(plain)


# ── the gate: every path predicate asks every name ────────────────────────

_REGISTRY = Path(__file__).resolve().parents[1] / "kazma-core" / "kazma_core" / "store_registry.py"

#: Public path predicates that need not ask every name, with why.
DECLARED = {
    "is_kazma_config_file": "every door asks is_kazma_store(write=True), which judges a link "
                            "by every name; the doors call this one only to word the refusal",
    "in_another_spaces_folder": "is_kazma_store asks it for every name; the doors call this "
                                "one only to word the refusal",
    "is_in_install_tree": "a folder rule for where a workspace may be set, never a file's door",
}


def predicates_without_every_name(source: str) -> set[str]:
    """Public ``is_*`` / ``in_*`` functions of *source* taking a path that
    neither call ``_by_another_name`` nor are declared."""
    found: set[str] = set()
    for node in ast.parse(source).body:
        if not isinstance(node, ast.FunctionDef) or node.name.startswith("_"):
            continue
        if not node.name.startswith(("is_", "in_")):
            continue
        args = [a.arg for a in node.args.args]
        if not args or args[0] != "path":
            continue
        calls = {getattr(n.func, "id", "") for n in ast.walk(node) if isinstance(n, ast.Call)}
        if "_by_another_name" not in calls:
            found.add(node.name)
    return found


def test_every_path_predicate_asks_every_name():
    source = _REGISTRY.read_text(encoding="utf-8")
    missing = predicates_without_every_name(source) - set(DECLARED)
    assert not missing, (
        "a path predicate judges a file by one name only: call _by_another_name, or declare why "
        f"it need not: {sorted(missing)}"
    )
    stale = set(DECLARED) - predicates_without_every_name(source)
    assert not stale, f"declared but asks every name now, or gone: {sorted(stale)}"


def test_control_a_predicate_of_one_name_is_found():
    planted = (
        "def is_kazma_thing(path):\n"
        "    return Path(path).resolve().name == 'x'\n"
        "def is_kazma_other(path):\n"
        "    resolved = Path(path).resolve()\n"
        "    return _here(resolved) or _by_another_name(resolved, _here, list)\n"
        "def is_secret_file_name(name):\n"
        "    return name == 'x'\n"
    )
    assert predicates_without_every_name(planted) == {"is_kazma_thing"}
