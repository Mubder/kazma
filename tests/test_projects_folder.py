"""Kazma's projects folder: where it creates and clones projects, never inside
its own install (``kazma_core.workspace.projects_folder``, AGENTS.md
section 10).

Live, 2026-12-01: the workspace resolved to the install folder itself (the
first WorkspaceStore row, seeded on 2026-07-17 from the server's working
folder), and Kazma's file, git and code tools edited its own running code
twice, ran pytest there and blocked deploys. Every test here plants a fake
install root; the real one is never written.

Gates, each with its negative control:
* the one rule (``path_problem``) refuses a folder inside the install, one
  holding it and the data folder, everywhere a workspace is chosen (the
  setting's validation, ``root_policy``, the routes, the CLI); blinding the
  install predicate lets the inside folder through;
* every ``git clone`` in product code takes its folder from
  ``new_project_dir`` (enumerated from the source; the old
  ``~/kazma-repos`` code as the control);
* a fresh store never seeds the working folder or the install (the old seed,
  run on the same folders, seeded the install: the control);
* the notice fires for a workspace inside the install and not for one
  outside; the move keeps every file;
* every install path asks, with the explanation in both languages.
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import os
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
PRODUCT_DIRS = ("kazma-core/kazma_core", "kazma-gateway/kazma_gateway", "kazma-ui/kazma_ui",
                "kazma-cli/kazma_cli", "kazma-tui/kazma_tui", "kazma-skills/kazma_skills")


# -- fixtures ---------------------------------------------------------------------------------------


@pytest.fixture
def planted(tmp_path, monkeypatch):
    """A fake install root (a checkout with code and .git) standing for
    Kazma's install, and a projects-folder default outside it; the real
    install's roots are hidden from the predicate, so nothing here can name
    the checkout the tests run in."""
    from kazma_core import store_registry

    install = (tmp_path / "kazma-install").resolve()
    (install / "kazma-core" / "kazma_core").mkdir(parents=True)
    (install / "kazma-core" / "kazma_core" / "agent.py").write_text("RUNNING = True\n", encoding="utf-8")
    (install / ".git").mkdir()
    monkeypatch.setattr(store_registry, "install_checkout_root", lambda: install)
    monkeypatch.setattr(store_registry, "_package_roots", lambda: [])
    home = (tmp_path / "home").resolve()
    home.mkdir()
    monkeypatch.setenv("KAZMA_WORKSPACE_HOME", str(home / "kazma-workspace"))
    return SimpleNamespace(install=install, home=home, default=home / "kazma-workspace", tmp=tmp_path)


@pytest.fixture
def stores(tmp_path, monkeypatch):
    """A settings store and a workspace store of the test's own (one file),
    as the process singletons; the root conftest puts the real ones back."""
    from kazma_core import config_store as cs_mod
    from kazma_core.stores import workspaces as ws_mod

    db = tmp_path / "settings.db"
    monkeypatch.setattr(cs_mod, "_DEFAULT_DB", str(db))
    monkeypatch.setattr(ws_mod, "_DEFAULT_DB", str(db))
    cs_mod.reset_config_store()
    ws_mod.set_workspace_store(None)
    yield SimpleNamespace(db=db)
    ws_mod.reset_workspace_store()
    cs_mod.reset_config_store()


def _store(stores):
    from kazma_core.stores import get_workspace_store

    return get_workspace_store()


# -- the default and the rule -----------------------------------------------------------------------


def test_the_default_is_outside_the_install(planted, monkeypatch):
    from kazma_core import store_registry
    from kazma_core.workspace import projects_folder as pf

    assert pf.default_folder() == planted.default
    assert pf.path_problem(str(planted.default)) is None
    assert not store_registry.is_in_install_tree(planted.default)
    # With no variable: ~/kazma-workspace in the home folder.
    monkeypatch.delenv("KAZMA_WORKSPACE_HOME")
    monkeypatch.setenv("HOME", str(planted.home))
    monkeypatch.setenv("USERPROFILE", str(planted.home))
    assert pf.default_folder() == Path.home() / "kazma-workspace"
    assert pf.path_problem(str(pf.default_folder())) is None


@pytest.mark.parametrize("where, code", [
    ("install", "inside_install"),
    ("install/kazma-core", "inside_install"),
    ("install/projects", "inside_install"),
    ("parent", "holds_install"),
    ("relative", "relative"),
    ("", "empty"),
])
def test_the_rule_refuses_the_install_and_what_holds_it(planted, where, code):
    from kazma_core.workspace import projects_folder as pf

    paths = {
        "install": planted.install,
        "install/kazma-core": planted.install / "kazma-core",
        "install/projects": planted.install / "projects",
        "parent": planted.install.parent,
        "relative": Path("some/projects"),
        "": "",
    }
    assert pf.path_problem(str(paths[where]) if where else "") == code


def test_the_data_folder_and_a_file_are_refused(planted, tmp_path):
    from kazma_core.paths import data_dir
    from kazma_core.workspace import projects_folder as pf

    assert pf.path_problem(str(data_dir(create=False))) == "holds_data"
    assert pf.path_problem(str(data_dir(create=False).parent)) in ("holds_data", "holds_install")
    a_file = tmp_path / "notes.txt"
    a_file.write_text("x", encoding="utf-8")
    assert pf.path_problem(str(a_file)) == "not_folder"
    assert pf.path_problem(str(Path(tmp_path.anchor))) in ("drive_root", "holds_data", "holds_install")


def test_control_without_the_install_predicate_the_inside_folder_passes(planted, monkeypatch):
    """Negative control: the refusal is the install predicate's answer."""
    from kazma_core import store_registry
    from kazma_core.workspace import projects_folder as pf

    monkeypatch.setattr(store_registry, "is_in_install_tree", lambda _p: False)
    assert pf.path_problem(str(planted.install / "projects")) is None


def test_a_folder_inside_the_data_folder_is_refused(planted, monkeypatch):
    """The rule and its words agree (the 538b42073 review, L4): a folder in
    Kazma's data folder is refused, as the docs and the Windows installer say.
    On Windows and on live the data folder is in the install folder, where the
    tools' own predicate sets it apart (it is not the install's code)."""
    from kazma_core import store_registry
    from kazma_core.paths import data_dir
    from kazma_core.workspace import projects_folder as pf

    assert pf.path_problem(str(data_dir(create=False) / "projects")) == "inside_data"
    data = planted.install / "kazma-data"
    data.mkdir()
    monkeypatch.setenv("KAZMA_DATA_DIR", str(data))
    assert not store_registry.is_in_install_tree(data / "projects")  # the install tree's carve-out
    assert pf.path_problem(str(data / "projects")) == "inside_data"
    assert pf.path_problem(str(planted.home / "projects")) is None  # control: elsewhere is fine


def _junction(link: Path, target: Path) -> None:
    """A link to a folder: a junction on Windows (no privilege needed)."""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("how", ["dotdot", "junction", "junction-child", "case", "unc", "device"])
def test_the_rule_sees_through_another_name_of_the_install(planted, how):
    """A second name for a folder in the install is the install (the review,
    L8): ``..``, a junction (its text names no install), a name in other
    letter case (Windows), a network share and a device path."""
    from kazma_core.workspace import projects_folder as pf

    if how == "case" and os.name != "nt":
        pytest.skip("only Windows folder names ignore letter case")
    link = planted.tmp / "elsewhere"
    if how.startswith("junction"):
        _junction(link, planted.install / "kazma-core")
        assert not str(link).startswith(str(planted.install))  # the text alone would pass
    path = {
        "dotdot": str(planted.install / "kazma-core" / ".." / "projects"),
        "junction": str(link),
        "junction-child": str(link / "projects"),
        "case": str(planted.install).upper() + "\\PROJECTS",
        "unc": "\\\\server\\share\\projects",
        "device": "\\\\?\\" + str(planted.home / "projects"),
    }[how]
    expected = "remote" if how in ("unc", "device") else "inside_install"
    assert pf.path_problem(path) == expected


def test_every_door_that_chooses_a_workspace_refuses_the_install(planted, stores):
    from kazma_core.settings_validation import SettingRejected, validate_setting
    from kazma_core.workspace import projects_folder as pf
    from kazma_core.workspace import root_policy

    inside = planted.install / "projects"
    with pytest.raises(SettingRejected, match="inside Kazma's own install"):
        validate_setting(pf.SETTING_KEY, str(inside))
    with pytest.raises(pf.ProjectsFolderRefused) as refused:
        pf.save(str(inside))
    assert refused.value.code == "inside_install"
    assert not inside.exists()  # refused before anything was made
    with pytest.raises(PermissionError):
        root_policy.validate_root(planted.install)
    with pytest.raises(PermissionError):
        root_policy.validate_root(planted.install.parent)
    # The suggestions may walk through a folder holding the install, never into it.
    assert root_policy.validate_root(planted.install.parent, listing=True)
    with pytest.raises(PermissionError):
        root_policy.validate_root(planted.install, listing=True)
    # An empty value is the default; a folder outside is kept, resolved.
    assert validate_setting(pf.SETTING_KEY, "")[0] == ""
    assert validate_setting(pf.SETTING_KEY, str(planted.default))[0] == str(planted.default.resolve())


def test_the_agent_may_not_move_its_own_workspace():
    from kazma_core.safety.protected_config import is_protected_config_key
    from kazma_core.settings_restore import classify
    from kazma_core.settings_scope import _scope_of_key

    assert is_protected_config_key("workspace.home")
    assert classify("workspace.home") == "setting"
    assert _scope_of_key("workspace.home") == "install"


# -- the projects folder holds the projects ---------------------------------------------------------


def test_a_new_project_gets_a_folder_of_its_own(planted, stores):
    from kazma_core.workspace import projects_folder as pf

    first = pf.new_project_dir("shipx")
    first.mkdir()
    second = pf.new_project_dir("shipx")
    assert first == planted.default.resolve() / "shipx"
    assert second == planted.default.resolve() / "shipx-1"
    # A name that cannot be a folder name, with no other to fall back on:
    # refused (a person typed it and chooses another).
    for bad in ("..", "", "con", "LPT1.txt"):
        with pytest.raises(ValueError):
            pf.new_project_dir(bad)
    # Every other name maps to one folder in the projects folder, never a
    # subfolder or a way out of it (the 538b42073 review, M2).
    base = planted.default.resolve()
    for name, folder in ((".github", "github"), ("x-", "x"), ("-x", "x"), ("name.", "name"),
                         ("a/b", "a-b"), ("a\\b", "a-b"), ("../../up", "up")):
        assert pf.new_project_dir(name) == base / folder, name
    assert pf.new_project_dir("con", fallback="octo-con") == base / "octo-con"
    assert pf._project_dir_name("My App!") == "My-App"
    assert pf._project_dir_name("مشروعي") == "مشروعي"
    assert pf._project_dir_name("../..") is None


def test_a_projects_folder_inside_the_install_makes_nothing(planted, stores):
    from kazma_core.config_store import get_config_store
    from kazma_core.workspace import projects_folder as pf

    # A setting from before the rule (written around the validation).
    get_config_store().set(pf.SETTING_KEY, str(planted.install / "projects"), category="workspace")
    with pytest.raises(pf.ProjectsFolderRefused):
        pf.new_project_dir("shipx")
    assert not (planted.install / "projects").exists()


def _github_app(monkeypatch, cloned: list[list[str]]):
    from kazma_gateway.routers import github

    def fake_run(argv, *args, **kwargs):
        if argv[:2] == ["git", "clone"]:
            cloned.append(list(argv))
            Path(argv[-1]).mkdir(parents=True)
            (Path(argv[-1]) / ".git").mkdir()
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(github.subprocess, "run", fake_run)
    monkeypatch.setattr("kazma_gateway.routers.github_client.get_github_token", lambda: "")
    app = FastAPI()
    app.include_router(github.router)
    return TestClient(app)


def test_a_clone_lands_in_the_projects_folder(planted, stores, monkeypatch):
    cloned: list[list[str]] = []
    client = _github_app(monkeypatch, cloned)
    resp = client.post("/api/github/repos/clone",
                       json={"full_name": "octo/shipx", "clone_url": "https://github.com/octo/shipx.git"})
    assert resp.status_code == 201, resp.text
    target = Path(resp.json()["path"])
    assert target == planted.default.resolve() / "shipx"
    assert cloned and Path(cloned[0][-1]) == target
    active = _store(stores).get_active_workspace()
    assert Path(active["root_path"]) == target
    # A second clone of the same name never lands over the first.
    _store(stores).delete_workspace(active["id"])
    resp = client.post("/api/github/repos/clone",
                       json={"full_name": "other/shipx", "clone_url": "https://github.com/other/shipx.git"})
    assert Path(resp.json()["path"]) == planted.default.resolve() / "shipx-1"


def test_a_clone_is_refused_when_the_projects_folder_is_inside_the_install(planted, stores, monkeypatch):
    from kazma_core.config_store import get_config_store
    from kazma_core.workspace import projects_folder as pf

    get_config_store().set(pf.SETTING_KEY, str(planted.install), category="workspace")
    cloned: list[list[str]] = []
    client = _github_app(monkeypatch, cloned)
    resp = client.post("/api/github/repos/clone",
                       json={"full_name": "octo/shipx", "clone_url": "https://github.com/octo/shipx.git"})
    assert resp.status_code == 409 and resp.json()["problem"] == "inside_install"
    assert not cloned


#: Repository names GitHub allows that are no folder name as they stand
#: (the 538b42073 review, M2: each crashed the clone with a 500), and the
#: folder each lands in.
ODD_NAMES = [("octo/.github", "github"), ("octo/x-", "x"), ("octo/-x", "x"),
             ("octo/con", "octo-con"), ("octo/name.", "name")]


@pytest.mark.parametrize("full_name, folder", ODD_NAMES)
def test_a_clone_of_an_odd_name_lands_in_a_folder_of_its_own(planted, stores, monkeypatch,
                                                             full_name, folder):
    cloned: list[list[str]] = []
    client = _github_app(monkeypatch, cloned)
    resp = client.post("/api/github/repos/clone",
                       json={"full_name": full_name, "clone_url": f"https://github.com/{full_name}.git"})
    assert resp.status_code == 201, resp.text
    assert Path(resp.json()["path"]) == planted.default.resolve() / folder
    assert cloned and Path(cloned[0][-1]) == planted.default.resolve() / folder


@pytest.mark.parametrize("full_name, folder", ODD_NAMES)
def test_the_chat_clone_of_an_odd_name_lands_in_a_folder_of_its_own(planted, stores, monkeypatch,
                                                                   full_name, folder):
    said, cloned = _chat_clone(monkeypatch, full_name)
    assert cloned and Path(cloned[0][-1]) == planted.default.resolve() / folder, said


def test_control_the_old_folder_check_refused_every_odd_name():
    """Negative control: the old ``new_project_dir`` raised ValueError unless
    ``_project_dir_name`` left the name as it was. Every odd name above is
    changed by it, so each one crashed (a 500 on the web, a throw in chat),
    and each passes the clone's own name checks first."""
    from kazma_core.workspace import projects_folder as pf
    from kazma_gateway.agent_handler.commands import safe_repo_dir_name
    from kazma_gateway.routers.github import github_names_ok

    for full_name, _folder in ODD_NAMES:
        owner, repo = full_name.split("/", 1)
        assert github_names_ok(owner, repo) and safe_repo_dir_name(full_name) == repo
        assert pf._project_dir_name(repo) != repo, repo


def _chat_clone(monkeypatch, full_name: str) -> tuple[list[str], list[list[str]]]:
    from kazma_gateway.agent_handler import commands

    cloned: list[list[str]] = []
    said: list[str] = []

    def fake_run(argv, *args, **kwargs):
        cloned.append(list(argv))
        Path(argv[-1]).mkdir(parents=True)
        return subprocess.CompletedProcess(argv, 0, "", "")

    async def reply(_msg, _store, _manager, _thread, text):
        said.append(text)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(commands, "_send_model_reply", reply)
    monkeypatch.setattr("kazma_gateway.routers.github_client.get_github_token", lambda: "")
    monkeypatch.setattr(commands, "_activate_workspace", lambda _id: True)
    msg = SimpleNamespace(text=f"/ide repo clone {full_name}")
    assert asyncio.run(commands._try_ide_command(msg, None, None, "t-1")) is True
    return said, cloned


def test_the_chat_clone_lands_in_the_projects_folder(planted, stores, monkeypatch):
    from kazma_gateway.agent_handler import commands

    cloned: list[list[str]] = []
    said: list[str] = []

    def fake_run(argv, *args, **kwargs):
        cloned.append(list(argv))
        Path(argv[-1]).mkdir(parents=True)
        return subprocess.CompletedProcess(argv, 0, "", "")

    async def reply(_msg, _store, _manager, _thread, text):
        said.append(text)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(commands, "_send_model_reply", reply)
    monkeypatch.setattr("kazma_gateway.routers.github_client.get_github_token", lambda: "")
    monkeypatch.setattr(commands, "_activate_workspace", lambda _id: True)
    msg = SimpleNamespace(text="/ide repo clone octo/shipx")
    assert asyncio.run(commands._try_ide_command(msg, None, None, "t-1")) is True
    assert cloned and Path(cloned[0][-1]) == planted.default.resolve() / "shipx", said


def _clone_sites() -> list[tuple[str, ast.AST]]:
    """Every function in product code whose body runs ``git clone`` (an argv
    list starting ``"git", "clone"``)."""
    sites = []
    for folder in PRODUCT_DIRS:
        for path in sorted((ROOT / folder).rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            if '"clone"' not in text:
                continue
            sites += [(f"{path.relative_to(ROOT)}:{fn.name}", fn) for fn in _functions_cloning(text)]
    return sites


def _functions_cloning(source: str) -> list[ast.AST]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for inner in ast.walk(node):
            if (isinstance(inner, ast.List) and len(inner.elts) >= 2
                    and all(isinstance(e, ast.Constant) for e in inner.elts[:2])
                    and [e.value for e in inner.elts[:2]] == ["git", "clone"]):
                found.append(node)
                break
    return found


def _takes_its_folder_from_the_projects_folder(fn: ast.AST) -> bool:
    return "new_project_dir" in ast.unparse(fn)


def test_every_clone_site_takes_its_folder_from_the_projects_folder():
    sites = _clone_sites()
    assert len(sites) >= 2, sites  # the web route and the chat command
    wrong = [name for name, fn in sites if not _takes_its_folder_from_the_projects_folder(fn)]
    assert not wrong, f"clones that choose their own folder: {wrong}"


def test_control_the_old_clone_folder_is_found():
    """Negative control: the clone code as it was (``~/kazma-repos``)."""
    old = '''
async def clone_repo(body):
    base_dir = os.environ.get("KAZMA_CLONE_DIR", "").strip() or str(Path.home() / "kazma-repos")
    repo_dir = Path(base_dir) / repo_name
    subprocess.run(["git", "clone", "--depth", "1", url, str(repo_dir)])
'''
    fns = _functions_cloning(old)
    assert len(fns) == 1 and not _takes_its_folder_from_the_projects_folder(fns[0])


# -- the store's first row --------------------------------------------------------------------------


def test_a_fresh_store_never_seeds_the_install_or_the_working_folder(planted, stores, monkeypatch):
    from kazma_core.stores.workspaces import WorkspaceStore

    monkeypatch.delenv("KAZMA_WORKSPACE", raising=False)
    monkeypatch.chdir(planted.install)  # the guard starts the server here
    store = WorkspaceStore(db_path=str(stores.db))
    rows = store.list_workspaces()
    assert len(rows) == 1
    assert Path(rows[0]["root_path"]) == planted.default.resolve()
    assert planted.default.is_dir()
    # KAZMA_WORKSPACE inside the install is not taken either.
    store.close()
    monkeypatch.setenv("KAZMA_WORKSPACE", str(planted.install))
    store = WorkspaceStore(db_path=str(stores.db.parent / "second.db"))
    assert Path(store.get_active_workspace()["root_path"]) == planted.default.resolve()
    store.close()


def test_control_the_old_seed_took_the_install(planted, monkeypatch):
    """Negative control: the seed as it was (the working folder when it is a
    project) picks the install the server starts in."""
    monkeypatch.delenv("KAZMA_WORKSPACE", raising=False)
    monkeypatch.chdir(planted.install)
    cwd = Path.cwd().resolve()
    old_pick = cwd if (cwd.joinpath(".git").exists() or any(cwd.iterdir())) else None
    from kazma_core.workspace import projects_folder as pf

    assert old_pick == planted.install
    assert pf.path_problem(str(old_pick)) == "inside_install"


# -- the notice and the move ------------------------------------------------------------------------


def _inside_install_workspace(stores, planted):
    store = _store(stores)
    for row in store.list_workspaces():
        store.delete_workspace(row["id"])
    clone = planted.home / "kazma-repos" / "ShipX"
    clone.mkdir(parents=True)
    inside = store.create_workspace("Default Workspace", str(planted.install))
    store.create_workspace("ShipX", str(clone))
    store.set_active_workspace(inside["id"])
    return store, clone


def test_the_notice_fires_for_a_workspace_inside_the_install(planted, stores, monkeypatch):
    from kazma_core.observability import ops_alerts
    from kazma_core.workspace import projects_folder as pf

    _inside_install_workspace(stores, planted)
    raised: list[tuple] = []
    monkeypatch.setattr(ops_alerts, "alert", lambda key, title, detail="", **kw: raised.append((key, title, detail)))
    finding = pf.report_at_boot()
    assert finding is not None and Path(finding.root) == planted.install
    assert len(raised) == 1
    key, title, detail = raised[0]
    assert key == pf.ALERT_KEY
    assert pf.EXPLANATION["en"] in detail and pf.EXPLANATION["ar"] in detail
    assert "Default Workspace" in detail and "ShipX" in detail and "(inside the install)" in detail
    assert "داخل التثبيت" in detail
    from kazma_core.observability.alert_catalog import entry_for

    entry = entry_for(key)
    assert entry is not None and entry.title == title and entry.title_ar


def test_the_notice_is_quiet_for_a_workspace_outside_the_install(planted, stores, monkeypatch):
    from kazma_core.observability import ops_alerts
    from kazma_core.workspace import projects_folder as pf

    store = _store(stores)
    row = store.create_workspace("shipx", str(planted.default / "shipx"))
    store.set_active_workspace(row["id"])
    raised: list[tuple] = []
    monkeypatch.setattr(ops_alerts, "alert", lambda *a, **kw: raised.append(a))
    assert pf.report_at_boot() is None
    assert raised == []


@pytest.mark.parametrize("sent", [False, True])
def test_the_notice_says_when_its_alert_was_not_sent(planted, stores, monkeypatch, caplog, sent):
    """alert() says whether delivery was asked for; a False is read and said
    (section 53, the review's L8). True is the control: nothing more is said."""
    from kazma_core.observability import ops_alerts
    from kazma_core.workspace import projects_folder as pf

    _inside_install_workspace(stores, planted)
    monkeypatch.setattr(ops_alerts, "alert", lambda *a, **kw: sent)
    with caplog.at_level(logging.WARNING, logger="kazma_core.workspace.projects_folder"):
        assert pf.report_at_boot() is not None
    said = any("was not sent" in record.getMessage() for record in caplog.records)
    assert said is (not sent)


def test_a_retired_clone_dir_is_said_at_boot_and_its_clones_stay_deletable(planted, stores, monkeypatch,
                                                                          caplog):
    """KAZMA_CLONE_DIR is retired (clones land in the projects folder): a
    setup that still sets it hears so at boot, and the clones under it may
    still be deleted from the Workspace page (the review, L7). Unset is the
    control."""
    from kazma_core.workspace import projects_folder as pf
    from kazma_gateway.routers.workspaces import _clone_base_dirs

    old = planted.home / "old-clones"
    old.mkdir()
    monkeypatch.setenv("KAZMA_CLONE_DIR", str(old))
    with caplog.at_level(logging.WARNING, logger="kazma_core.workspace.projects_folder"):
        pf.report_at_boot()
    assert any("KAZMA_CLONE_DIR" in r.getMessage() and "retired" in r.getMessage() for r in caplog.records)
    assert old.resolve() in _clone_base_dirs()
    monkeypatch.delenv("KAZMA_CLONE_DIR")
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="kazma_core.workspace.projects_folder"):
        pf.report_at_boot()
    assert not any("KAZMA_CLONE_DIR" in r.getMessage() for r in caplog.records)
    assert old.resolve() not in _clone_base_dirs()


def test_the_move_keeps_every_file(planted, stores):
    from kazma_core.workspace import projects_folder as pf

    store, clone = _inside_install_workspace(stores, planted)
    before = {p: p.read_bytes() for p in planted.install.rglob("*") if p.is_file()}
    moved = pf.move_to()
    assert Path(moved.folder) == planted.default.resolve()
    assert Path(store.get_active_workspace()["root_path"]) == planted.default.resolve()
    assert moved.unregistered == [("Default Workspace", str(planted.install))]
    assert {p: p.read_bytes() for p in planted.install.rglob("*") if p.is_file()} == before
    assert clone.is_dir()  # the old clone folder stays, still listed
    assert any(Path(r["root_path"]) == clone for r in store.list_workspaces())
    assert pf.inside_install() is None
    assert pf.configured() == str(planted.default.resolve())


def test_the_routes_show_change_and_move(planted, stores):
    from kazma_gateway.routers.workspaces import create_workspaces_router

    _inside_install_workspace(stores, planted)
    app = FastAPI()
    app.include_router(create_workspaces_router())
    client = TestClient(app)
    seen = client.get("/api/workspaces/projects-folder").json()
    assert seen["inside_install"] and Path(seen["folder"]) == planted.default.resolve()
    assert any(w["inside_install"] for w in seen["elsewhere"])
    refused = client.post("/api/workspaces/projects-folder", json={"path": str(planted.install / "x")})
    assert refused.status_code == 422 and refused.json()["problem"] == "inside_install"
    moved = client.post("/api/workspaces/projects-folder/move", json={"path": ""})
    assert moved.status_code == 200, moved.text
    assert moved.json()["unregistered"] == [{"name": "Default Workspace", "path": str(planted.install)}]
    after = client.get("/api/workspaces/projects-folder").json()
    assert after["inside_install"] is None
    # A new project with no path: a git repository in the projects folder.
    made = client.post("/api/workspaces/create", json={"name": "New App", "init_git": True})
    assert made.status_code == 201, made.text
    folder = Path(made.json()["workspace"]["root_path"])
    assert folder == planted.default.resolve() / "New-App" and (folder / ".git").is_dir()
    # Switching to a workspace inside the install is refused.
    store = _store(stores)
    inside = store.create_workspace("inside", str(planted.install))
    assert client.post("/api/workspaces/switch", json={"workspace_id": inside["id"]}).status_code == 403


# -- every install path asks ------------------------------------------------------------------------


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8-sig")


def test_every_install_path_asks_with_the_explanation_in_both_languages():
    from kazma_core.workspace.projects_folder import EXPLANATION

    ps1, sh, iss = _text("setup.ps1"), _text("setup.sh"), _text("scripts/windows_installer/kazma.iss")
    # setup.ps1: the parameter, the administrator window, the hand-over.
    assert re.search(r"\[string\]\$WorkspaceFolder\s*=", ps1)
    elevation = ps1.split("$forward = @()", 1)[1].split("Start-Process", 1)[0]
    assert "-WorkspaceFolder" in elevation
    assert '@("--workspace-folder", $WorkspaceFolder)' in ps1
    # setup.sh: the option and the hand-over.
    assert "--workspace-folder) WORKSPACE_FOLDER=" in sh
    assert 'INSTALL_ARGS+=(--workspace-folder "$WORKSPACE_FOLDER")' in sh
    # The Windows installer: a page with Browse, the refusal, the argument.
    assert "CreateInputDirPage(" in iss and "WorkspaceRefusal(" in iss
    assert "NextButtonClick" in iss and "+ WorkspaceArgument() +" in iss
    # The explanation, in both languages, in each script and the installer.
    english_first = "Kazma's workspace is the folder where it creates and clones your projects."
    for name, text in (("setup.ps1", ps1), ("setup.sh", sh)):
        assert english_first in text and "مساحة عمل كاظمه هي المجلد" in text, name
    assert "Kazma''s workspace is the folder where it creates and clones your projects." in iss
    assert "مساحة عمل كاظمه هي المجلد" in iss
    assert _text("scripts/windows_installer/kazma.iss").startswith(";")  # read as UTF-8 with its BOM
    assert (ROOT / "scripts/windows_installer/kazma.iss").read_bytes().startswith(b"\xef\xbb\xbf")
    # kazma setup install's option, the /setup guide's step, the shared card.
    assert '"--workspace-folder"' in _text("kazma-cli/kazma_cli/install.py")
    setup_page = _text("kazma-ui/kazma_ui/templates/setup.html")
    assert 'id="setup-step-workspace"' in setup_page and "components/projects_folder.html" in setup_page
    card = _text("kazma-ui/kazma_ui/templates/components/projects_folder.html")
    assert "t('workspace.home.explanation')" in card and "data-pf-change" in card
    from kazma_ui.i18n.catalog.workspace import TRANSLATIONS

    assert TRANSLATIONS["workspace.home.explanation"] == {"en": EXPLANATION["en"], "ar": EXPLANATION["ar"]}


def test_setup_sh_passes_the_folder_through():
    """setup.sh's own parsing and hand-over run: the folder reaches
    ``kazma setup install`` as one argument."""
    from tests._bash import find_bash

    bash = find_bash()
    if bash is None:
        pytest.skip("no bash")
    sh = _text("setup.sh")
    start = sh.index('MODE=""')
    loop = sh[start:sh.index("done\n", start) + len("done\n")]
    handover = [line for line in sh.splitlines() if '--workspace-folder "$WORKSPACE_FOLDER"' in line]
    assert len(handover) == 1
    script = ("set -euo pipefail\n" + loop + "INSTALL_ARGS=(-m kazma_cli setup install)\n"
              + handover[0] + "\n" + 'printf "%s|" "${INSTALL_ARGS[@]}"\n')
    out = subprocess.run([bash, "-c", script, "setup.sh", "--workspace-folder", "my projects", "-y"],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert out.stdout == "-m|kazma_cli|setup|install|--workspace-folder|my projects|"


def _choose(answers, **kw):
    from kazma_cli.workspace_setup import choose_for_install

    said: list[str] = []
    asked: list[str] = []
    queue = list(answers)

    def ask(question):
        asked.append(question)
        return queue.pop(0)

    choice = choose_for_install(kw.pop("requested", None), ask=ask, say=lambda text, *_: said.append(text), **kw)
    return choice, said, asked


def test_the_install_asks_once_and_refuses_the_install(planted, stores):
    from kazma_core.workspace.projects_folder import EXPLANATION

    choice, said, asked = _choose([str(planted.install / "work"), ""], interactive=True)
    assert choice.folder == str(planted.default) and choice.needs_writing
    assert EXPLANATION["en"] in said and EXPLANATION["ar"] in said
    assert len(asked) == 2 and str(planted.default) in asked[0]
    assert any("inside Kazma's own install" in line and "داخل مجلد تثبيت كاظمه" in line for line in said)


def test_the_install_with_yes_takes_the_default_and_says_where(planted, stores):
    choice, said, asked = _choose([], interactive=False)
    assert asked == [] and choice.folder == str(planted.default)
    assert any("kazma setup workspace" in line for line in said)


def test_a_folder_chosen_before_is_never_asked_again(planted, stores):
    from kazma_cli.workspace_setup import keep

    first, _, _ = _choose([], interactive=False)
    assert keep(first, lambda *_: None)
    again, said, asked = _choose(["never asked"], interactive=True)
    assert asked == [] and not again.needs_writing and again.folder == str(planted.default.resolve())


def test_an_install_told_a_folder_never_replaces_one_chosen_before(planted, stores):
    """An upgrade's installer passed its page's default on every run, and the
    install kept it over the owner's choice (the 538b42073 review, M3): a
    folder chosen before stays, and the run says how to change it."""
    from kazma_cli.workspace_setup import keep

    chosen = planted.home / "G-kazma-workspace"
    first, _, _ = _choose([], requested=str(chosen), interactive=False)
    assert first.needs_writing and keep(first, lambda *_: None)
    again, said, asked = _choose([], requested=str(planted.default), interactive=False)
    assert asked == [] and not again.needs_writing
    assert again.folder == str(chosen.resolve())
    assert any("stays" in line and f'kazma setup workspace "{planted.default}"' in line for line in said)
    # The same folder told again: kept, nothing said.
    same, said, _ = _choose([], requested=str(chosen), interactive=False)
    assert not same.needs_writing and said == []


def test_control_with_nothing_chosen_before_the_told_folder_is_kept(planted, stores):
    """Negative control: on a first install the told folder is the one kept."""
    told, _, _ = _choose([], requested=str(planted.home / "Projects"), interactive=False)
    assert told.needs_writing and told.folder == str(planted.home / "Projects")


def test_the_windows_installer_asks_only_on_a_first_install():
    """M3: an upgrade (Kazma's environment there) skips the page and passes
    no folder; a first install shows the page and passes its folder."""
    text = _text("scripts/windows_installer/kazma.iss")
    skip = re.search(r"function ShouldSkipPage\(PageID: Integer\): Boolean;\s*begin(.*?)end;", text, re.S)
    assert skip and "WorkspacePage.ID" in skip.group(1) and "KazmaEnvironmentExists()" in skip.group(1)
    argument = re.search(r"function WorkspaceArgument\(\): String;\s*begin(.*?)end;", text, re.S)
    assert argument and "if not KazmaEnvironmentExists() then" in argument.group(1)
    assert "Result := '';" in argument.group(1)


def test_a_packages_only_run_keeps_the_folder_it_was_told_and_chooses_no_default(planted, stores):
    """L6: setup.ps1 passes --workspace-folder with --packages-only; the run
    said it was kept and kept nothing. Now a told folder is kept, and an
    untold one is neither chosen nor said."""
    from kazma_cli import install
    from kazma_core.workspace import projects_folder as pf

    said: list[str] = []
    machine = SimpleNamespace(interactive=lambda: False, ask=None, projects=None)
    told = SimpleNamespace(check=False, dry_run=False, yes=False, packages_only=True,
                           workspace_folder=str(planted.home / "Projects"))
    choice = install._choose_workspace_folder(told, machine, lambda text, *_: said.append(text))
    install._keep_workspace_folder(choice, machine, lambda text, *_: said.append(text))
    assert pf.configured() == str((planted.home / "Projects").resolve())
    assert any("projects folder" in line for line in said)
    untold = SimpleNamespace(check=False, dry_run=False, yes=False, packages_only=True,
                             workspace_folder=None)
    said.clear()
    choice = install._choose_workspace_folder(untold, machine, lambda text, *_: said.append(text))
    assert choice.folder == "" and not choice.needs_writing and said == []


def test_an_install_told_a_folder_inside_the_install_stops(planted, stores):
    from kazma_cli.workspace_setup import WorkspaceFolderRefused

    with pytest.raises(WorkspaceFolderRefused, match="inside Kazma's own install"):
        _choose([], requested=str(planted.install), interactive=False)


def test_kazma_setup_workspace_moves_a_workspace_inside_the_install(planted, stores):
    import argparse

    from kazma_cli import workspace_setup

    _inside_install_workspace(stores, planted)
    said: list[str] = []
    shown = workspace_setup.run(argparse.Namespace(folder="", check=False, no_reload=True), say=said.append)
    assert shown == 1 and any("inside its own install" in line for line in said)
    target = planted.home / "Projects"
    code = workspace_setup.run(argparse.Namespace(folder=str(target), check=False, no_reload=True),
                               say=said.append, root=planted.tmp)
    assert code == 0
    assert Path(_store(stores).get_active_workspace()["root_path"]) == target.resolve()
    refused = workspace_setup.run(argparse.Namespace(folder=str(planted.install), check=True, no_reload=True),
                                  say=said.append)
    assert refused == 2


# -- the words --------------------------------------------------------------------------------------


def test_every_refusal_is_worded_in_both_languages_everywhere():
    from kazma_core.workspace.projects_folder import PROBLEMS
    from kazma_ui.i18n.catalog.workspace import TRANSLATIONS

    for code, words in PROBLEMS.items():
        assert words["en"] and words["ar"], code
        entry = TRANSLATIONS[f"workspace.home.problem.{code}"]
        assert entry["en"] and entry["ar"], code
    script = _text("kazma-ui/kazma_ui/static/js/projects_folder.js")
    listed = json.loads(re.search(r"const PROBLEMS = (\[[^\]]*\])", script).group(1).replace("'", '"'))
    assert sorted(listed) == sorted(PROBLEMS)
    keys = set(re.findall(r"t\('(workspace\.home\.[a-z_.]+)'", _text(
        "kazma-ui/kazma_ui/templates/components/projects_folder.html") + script))
    keys |= set(re.findall(r"say\('(workspace\.home\.[a-z_.]+)'", script))
    keys = {k for k in keys if not k.endswith(".")}  # a prefix the script completes with a code
    missing = [k for k in keys if k not in TRANSLATIONS or not TRANSLATIONS[k].get("ar")]
    assert not missing and keys, missing
