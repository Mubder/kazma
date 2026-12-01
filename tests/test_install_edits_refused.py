"""Kazma's tools never change Kazma's own install, unless the owner says so.

Live 2026-12-01, twice in one turn: asked to book a schedule, the agent found
a real bug and fixed it by editing ``kazma_core/safety/commitment/
relative_time.py`` and then ``authorize.py`` inside its own running install
(the workspace there IS the install folder), added a test file beside them
and ran pytest there. The modified tree stopped every deploy, and the folders
the test run left (``.pytest_cache``, ``.pytest_tmp_run_skills_tests``),
readable only by its sandbox, broke the deploy's image build.

Every door that writes, deletes, moves or runs is driven here at a planted
install (a fake root: ``paths.installed_project_root`` pointed at a temporary
folder, never the real one) and must refuse before it acts, with the
refusal in English and Arabic that says where the work belongs. Reading
stays open. The owner's switch (``safety.install_edits_allowed``) lets a
change through only for a call a human approved on its own card. The gate
reads every writing tool from the tool registry; with the install check off
(the old code) the same calls write again (negative control).
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from kazma_core.agent.tool_refusal import RefusedBeforeEffect

from tests._tool_answer import answer

ORIGINAL = "def parse():\n    return 1\n"
_ARABIC = re.compile("[؀-ۿ]")


@pytest.fixture()
def install(tmp_path, monkeypatch):
    """A planted install whose workspace is the install folder, as on live."""
    from kazma_core import paths
    from kazma_core.tools.file_write import configure_workspace

    root = tmp_path / "install"
    data = root / "kazma-data"
    (data / "workspace").mkdir(parents=True)
    (root / ".kazma").mkdir()
    code = root / "kazma-core" / "kazma_core" / "safety" / "commitment"
    code.mkdir(parents=True)
    (code / "relative_time.py").write_text(ORIGINAL, encoding="utf-8")
    (root / "kazma-core" / "tests").mkdir()
    (root / "kazma-core" / "tests" / "test_x.py").write_text("def test_x():\n    pass\n",
                                                            encoding="utf-8")
    (root / "pyproject.toml").write_text("[project]\nname = 'kazma'\n", encoding="utf-8")
    monkeypatch.setenv("KAZMA_DATA_DIR", str(data))
    monkeypatch.setenv("KAZMA_USER_HOME", str(root / ".kazma"))
    monkeypatch.setenv("KAZMA_SHELL_ALLOW_MUTATE", "1")
    monkeypatch.setattr(paths, "installed_project_root", lambda: root)
    monkeypatch.setattr(paths, "get_project_root", lambda: root)
    # The working directory is never how the install is found.
    monkeypatch.chdir(tmp_path)
    configure_workspace(workspace=None, allow_absolute=False)
    return root


def _target(install: Path) -> Path:
    return install / "kazma-core" / "kazma_core" / "safety" / "commitment" / "relative_time.py"


def _registry():
    from kazma_core.agent.tool_builtins import register_builtin_tools
    from kazma_core.agent.tool_registry import LocalToolRegistry

    registry = LocalToolRegistry()
    register_builtin_tools(registry)
    return registry


@pytest.fixture()
def ran(monkeypatch):
    """Every program a tool would start, recorded instead of run."""
    from kazma_core.safety import post_hitl
    from kazma_core.security import process_budget
    from kazma_skills.native import _subprocess

    started: list[list[str]] = []
    real_resolve = post_hitl.resolve_shell_binary
    monkeypatch.setattr(post_hitl, "resolve_shell_binary",
                        lambda argv0, **kw: real_resolve(argv0, **kw) or argv0)

    async def record(args, **_kwargs):
        started.append(list(args))
        return subprocess.CompletedProcess(args, 0, b"ok", b"")

    async def record_off_loop(args, **_kwargs):
        started.append(list(args))
        return subprocess.CompletedProcess(args, 0, "ok", "")

    monkeypatch.setattr(process_budget, "run_bounded_async", record)
    monkeypatch.setattr(_subprocess, "run_off_loop", record_off_loop)
    for module in ("code_analyzer_linter", "environment_bootstrapper", "git_github_manager"):
        mod = __import__(f"kazma_skills.native.{module}.tools", fromlist=["run_off_loop"])
        monkeypatch.setattr(mod, "run_off_loop", record_off_loop)
    return started


def _says_install(said: object) -> bool:
    text = str(said)
    return "Kazma's own install" in text and "تثبيت Kazma" in text


async def _call(name: str, **kwargs):
    return await answer(_registry()._tools[name].func(**kwargs))


# ── the one decision ─────────────────────────────────────────────────────


def test_the_install_is_where_the_packages_run_from_never_the_working_directory(
        install, tmp_path, monkeypatch):
    from kazma_core.store_registry import is_kazma_install_path, _kazma_install_roots

    assert install.resolve() in _kazma_install_roots()
    assert is_kazma_install_path(_target(install))
    assert is_kazma_install_path(install)
    assert is_kazma_install_path(install / ".pytest_cache" / "v")  # a file not made yet
    # The data dir is Kazma's work, not its code: its own rules apply.
    assert not is_kazma_install_path(install / "kazma-data" / "workspace" / "notes.md")
    # A checkout-looking folder the server happens to run in is not the install.
    elsewhere = tmp_path / "project"
    elsewhere.mkdir()
    (elsewhere / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    monkeypatch.chdir(elsewhere)
    assert not is_kazma_install_path(elsewhere / "main.py")


def test_the_running_packages_are_install_roots():
    """A release install has no checkout: each package's own folder counts."""
    import kazma_core

    from kazma_core.store_registry import KAZMA_PACKAGES, is_kazma_install_path

    assert "kazma_core" in KAZMA_PACKAGES
    assert is_kazma_install_path(Path(kazma_core.__file__))


# ── every door refuses ───────────────────────────────────────────────────


async def _file_write(install):
    from kazma_core.tools.file_write import file_write

    return await answer(file_write(str(_target(install)), "def parse():\n    return 2\n"))


async def _file_append(install):
    return await _call("file_append", path=str(_target(install)), content="# more\n")


async def _file_apply_patch(install):
    from kazma_core.tools.file_apply_patch import file_apply_patch

    return await answer(file_apply_patch(str(_target(install)), "return 1", "return 2"))


async def _file_apply_patch_set(install):
    from kazma_core.tools.file_apply_patch import file_apply_patch_set

    return await answer(file_apply_patch_set([
        {"path": str(_target(install)), "old_string": "return 1", "new_string": "return 2"}]))


async def _file_delete(install):
    return await _call("file_delete", path=str(_target(install)))


async def _format_code(install):
    return await _call("format_code", path=str(_target(install)))


async def _shell_exec(install):
    return await _call("shell_exec", command="pytest kazma-core/tests")


async def _python_exec(install):
    from kazma_core.tools.code_exec import python_exec

    return await answer(python_exec("print(1)"))


async def _run_unit_tests(install):
    return await _call("run_unit_tests", test_path="kazma-core/tests")


async def _git_commit(install):
    return await _call("git_commit", message="fix the parser")


async def _git_push(install):
    return await _call("git_push", branch="main")


async def _git_pull(install):
    return await _call("git_pull", branch="main")


async def _git_merge(install):
    return await _call("git_merge", source_branch="feature")


async def _git_checkout(install):
    return await _call("git_checkout", branch="feature")


async def _install_python_packages(install):
    return await _call("install_python_packages", packages=["pandas"])


async def _install_npm_packages(install):
    return await _call("install_npm_packages", packages=["lodash"])


async def _download_image(install):
    return await _call("download_image", url="https://example.com/a.png")


async def _x_download_media(install):
    return await _call("x_download_media", post="1234567890")


async def _read_url_to_file(install):
    from kazma_core.tools import read_url

    return read_url._safe_workspace_path("notes.md", "https://example.com/page")


async def _crawl_site(install):
    from kazma_core.tools import read_url

    return read_url._safe_workspace_path("crawl/page.md", "https://example.com/")


async def _run_research_pipeline(install):
    from kazma_core.tools.research_pipeline import run_research_pipeline

    return await answer(run_research_pipeline("the history of Kuwait"))


async def _start_deep_research(install):
    return await _call("start_deep_research", topic="the history of Kuwait")


#: One planted call per door of ``install_edits.INSTALL_DOORS``.
DOOR_CASES = {
    "file_write": _file_write,
    "file_append": _file_append,
    "file_apply_patch": _file_apply_patch,
    "file_apply_patch_set": _file_apply_patch_set,
    "file_delete": _file_delete,
    "format_code": _format_code,
    "shell_exec": _shell_exec,
    "python_exec": _python_exec,
    "run_unit_tests": _run_unit_tests,
    "git_commit": _git_commit,
    "git_push": _git_push,
    "git_pull": _git_pull,
    "git_merge": _git_merge,
    "git_checkout": _git_checkout,
    "install_python_packages": _install_python_packages,
    "install_npm_packages": _install_npm_packages,
    "download_image": _download_image,
    "x_download_media": _x_download_media,
    "read_url_to_file": _read_url_to_file,
    "crawl_site": _crawl_site,
    "run_research_pipeline": _run_research_pipeline,
    "start_deep_research": _start_deep_research,
}


@pytest.mark.parametrize("door", sorted(DOOR_CASES))
async def test_every_door_refuses_the_install(install, ran, door):
    from kazma_core.ide.workspace_scope import workspace_path_scope

    async with workspace_path_scope(install):
        said = await DOOR_CASES[door](install)
    assert _says_install(said), (door, said)
    assert "developer's own checkout" in str(said) or "approval card" in str(said), said
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL, door
    assert ran == [], (door, ran)
    for left in (".pytest_cache", ".pytest_tmp_run_skills_tests", "research", "downloads",
                 "node_modules"):
        assert not (install / left).exists(), (door, left)


def test_every_door_has_a_planted_case():
    from kazma_core.safety.install_edits import INSTALL_DOORS

    assert set(DOOR_CASES) == set(INSTALL_DOORS)


async def test_the_refusal_says_where_the_work_belongs_in_both_languages(install):
    from kazma_core.ide.workspace_scope import workspace_path_scope

    async with workspace_path_scope(install):
        said = str(await _file_write(install))
    assert "developer's own checkout" in said and "deploy" in said
    assert "Nothing was changed" in said and "لم يتغيّر شيء" in said
    assert _ARABIC.search(said)
    # The workspace itself is the install: the message says how to leave it.
    assert "Switch" in said and "تبديل" in said
    # A path grant cannot open it: none is offered.
    assert "request_path_access" not in said


# ── reading stays open ───────────────────────────────────────────────────


async def test_reading_the_install_is_allowed(install, ran):
    from kazma_core.ide.workspace_scope import workspace_path_scope
    from kazma_core.tools.file_read import clear_read_cache, file_read

    async with workspace_path_scope(install):
        clear_read_cache()
        read = await answer(file_read(str(_target(install))))
        cat = await _call("shell_exec", command="cat kazma-core/kazma_core/safety/commitment/relative_time.py")
        grep = await _call("shell_exec", command="grep -rn parse kazma-core")
        log = await _call("shell_exec", command="git log --oneline -3")
    assert "return 1" in str(read), read
    assert not _says_install(cat) and not _says_install(grep) and not _says_install(log)
    assert [args[1:] for args in ran][:1] == [["kazma-core/kazma_core/safety/commitment/relative_time.py"]]
    assert len(ran) == 3, ran


# ── shell_exec ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("command", [
    "pytest kazma-core/tests",
    "pytest",
    "ruff check --fix kazma-core",
    "touch kazma-core/kazma_core/safety/commitment/test_new.py",
    "mkdir .pytest_tmp_run_skills_tests",
    "git commit -m fix",
    "git add kazma-core",
    "git diff --output=patch.diff",
    "uv run pytest",
])
async def test_shell_exec_with_the_install_as_working_directory_is_refused(install, ran, command):
    from kazma_core.ide.workspace_scope import workspace_path_scope
    from kazma_core.safety.shell_paths import shell_target_refusal

    async with workspace_path_scope(install):
        said = await _call("shell_exec", command=command)
        before_card = await shell_target_refusal(command)
    assert _says_install(said), (command, said)
    assert _says_install(before_card), (command, before_card)
    assert ran == [], command


@pytest.mark.parametrize("command", [
    "touch install/kazma-core/new.py",
    "mv install/kazma-core old-core",
    "cp notes.txt install/kazma-core/notes.txt",
    "git -C install commit -m fix",
])
async def test_shell_exec_from_a_folder_holding_the_install_is_refused(install, ran, command):
    from kazma_core.ide.workspace_scope import workspace_path_scope

    parent = install.parent
    (parent / "notes.txt").write_text("hello\n", encoding="utf-8")
    async with workspace_path_scope(parent):
        said = await _call("shell_exec", command=command)
    assert _says_install(said), (command, said)
    assert ran == [], command


async def test_shell_exec_beside_the_install_still_works(install, ran):
    """Control: a write outside the install runs."""
    from kazma_core.ide.workspace_scope import workspace_path_scope

    parent = install.parent
    async with workspace_path_scope(parent):
        said = await _call("shell_exec", command="touch notes-elsewhere.txt")
    assert not _says_install(said), said
    assert len(ran) == 1


# ── python_exec ──────────────────────────────────────────────────────────


async def test_python_exec_naming_an_install_path_is_refused(install, tmp_path):
    from kazma_core.ide.workspace_scope import workspace_path_scope
    from kazma_core.safety.install_edits import _code_names_install_path
    from kazma_core.tools.code_exec import python_exec

    project = tmp_path / "project"
    project.mkdir()
    code = f"open({str(_target(install))!r}, 'w').write('x')"
    async with workspace_path_scope(project):
        named = _code_names_install_path(code)  # as the code spells it
        assert named and Path(named).resolve() == _target(install).resolve()
        assert _code_names_install_path("open('notes.txt','w').write('x')") is None
        with pytest.raises(RefusedBeforeEffect) as refused:
            await python_exec(code)
    assert _says_install(refused.value.content())
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


# ── the test runner leaves nothing behind ────────────────────────────────


async def test_the_test_runner_keeps_its_temporary_folders_out_of_the_project(
        install, ran, tmp_path):
    from kazma_core.ide.workspace_scope import workspace_path_scope

    project = tmp_path / "kazma-tests-project"
    (project / "tests").mkdir(parents=True)
    (project / "tests" / "test_a.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
    async with workspace_path_scope(project):
        await _call("run_unit_tests", test_path="tests")
    assert len(ran) == 1, ran
    argv = ran[0]
    basetemp = Path(argv[argv.index("--basetemp") + 1])
    assert project not in basetemp.parents and basetemp != project
    assert ["-p", "no:cacheprovider"] == argv[argv.index("-p"):argv.index("-p") + 2]
    assert not basetemp.exists()  # removed after the run
    assert ".pytest_tmp_run_skills_tests" not in argv


# ── the package installer and the environment ────────────────────────────


async def test_installing_into_kazmas_environment_is_refused(install, ran, tmp_path, monkeypatch):
    from kazma_core.ide.workspace_scope import workspace_path_scope

    project = tmp_path / "project"
    project.mkdir()
    venv = install / ".venv"
    venv.mkdir()
    monkeypatch.setattr(sys, "prefix", str(venv))
    async with workspace_path_scope(project):
        said = await _call("install_python_packages", packages=["pandas"])
    assert _says_install(said), said
    assert ran == []


# ── before the card ──────────────────────────────────────────────────────


async def test_a_change_to_the_install_is_refused_before_its_card(install):
    from kazma_core.ide.workspace_scope import workspace_path_scope
    from kazma_core.safety.call_preflight import PREFLIGHT_TOOLS, call_refusal
    from kazma_core.safety.install_edits import INSTALL_DOORS

    assert set(INSTALL_DOORS) <= PREFLIGHT_TOOLS
    async with workspace_path_scope(install):
        for name, args in (
            ("file_write", {"path": str(_target(install)), "content": "x"}),
            ("file_apply_patch_set", {"patches": [{"path": str(_target(install))}]}),
            ("shell_exec", {"command": "pytest"}),
            ("python_exec", {"code": "print(1)"}),
            ("git_commit", {"message": "fix"}),
            ("run_unit_tests", {"test_path": "kazma-core/tests"}),
        ):
            assert _says_install(await call_refusal(name, args)), name
        # Reading gets no refusal before its card.
        assert await call_refusal("shell_exec", {"command": "cat pyproject.toml"}) is None


# ── the owner's switch ───────────────────────────────────────────────────


@pytest.fixture()
def switch_on(monkeypatch):
    from kazma_core.safety import install_edits

    monkeypatch.setattr(install_edits, "install_edits_allowed", lambda: True)


async def test_switch_on_a_call_without_its_own_card_is_still_refused(install, switch_on):
    """YOLO, a grant, approvals off, a tool that never asks: no card, no change."""
    from kazma_core.ide.workspace_scope import workspace_path_scope

    async with workspace_path_scope(install):
        said = str(await _file_write(install))
    assert "approval card" in said and "بطاقة موافقة" in said, said
    assert _target(install).read_text(encoding="utf-8") == ORIGINAL


async def test_switch_on_a_call_approved_on_its_card_changes_the_install(install, switch_on):
    from kazma_core.ide.workspace_scope import workspace_path_scope
    from kazma_core.safety.call_authority import _hitl_approved_ctx, call_authority, claim_call_authority

    async with workspace_path_scope(install):
        with call_authority(_hitl_approved_ctx, "file_write"):
            # The registry consumes the graph's approval when the call starts.
            assert claim_call_authority(_hitl_approved_ctx, "file_write")
            said = await _file_write(install)
    assert "return 2" in _target(install).read_text(encoding="utf-8"), said


async def test_switch_on_the_card_asks_and_no_card_is_refused_before_it(install, switch_on, monkeypatch):
    from kazma_core.ide.workspace_scope import workspace_path_scope
    from kazma_core.safety import install_edits
    from kazma_core.safety.call_preflight import call_refusal

    args = {"path": str(_target(install)), "content": "x"}
    async with workspace_path_scope(install):
        monkeypatch.setattr(install_edits, "_will_ask", lambda tool: True)
        assert await call_refusal("file_write", args) is None  # the card asks
        assert await call_refusal("shell_exec", {"command": "pytest"}) is None
        monkeypatch.setattr(install_edits, "_will_ask", lambda tool: False)  # YOLO, a grant
        assert "approval card" in str(await call_refusal("file_write", args))
        assert "approval card" in str(await call_refusal("shell_exec", {"command": "pytest"}))


def test_the_switch_is_read_from_its_setting_and_is_off_by_default():
    from kazma_core.config_store import get_config_store
    from kazma_core.safety.install_edits import INSTALL_EDITS_KEY, install_edits_allowed

    store = get_config_store()
    before = store.get(INSTALL_EDITS_KEY, None)
    try:
        store.set(INSTALL_EDITS_KEY, False, category="safety")
        assert install_edits_allowed() is False
        store.set(INSTALL_EDITS_KEY, True, category="safety")
        assert install_edits_allowed() is True
        store.set(INSTALL_EDITS_KEY, "true", category="safety")
        assert install_edits_allowed() is False  # only a real true
    finally:
        store.set(INSTALL_EDITS_KEY, before if isinstance(before, bool) else False, category="safety")


def test_the_switch_is_protected_validated_and_the_owners():
    from kazma_core.safety.install_edits import INSTALL_EDITS_KEY
    from kazma_core.safety.protected_config import is_protected_config_key
    from kazma_core.settings_restore import SETTING, classify
    from kazma_core.settings_scope import INSTALL, _scope_of_key
    from kazma_core.settings_validation import SettingRejected, validate_setting

    assert is_protected_config_key(INSTALL_EDITS_KEY)  # config_save may never write it
    assert _scope_of_key(INSTALL_EDITS_KEY) == INSTALL  # the install's, set by its admin
    assert classify(INSTALL_EDITS_KEY) == SETTING  # a backup and a restore carry it
    assert validate_setting(INSTALL_EDITS_KEY, True) == (True, "safety")
    with pytest.raises(SettingRejected):
        validate_setting(INSTALL_EDITS_KEY, "yes please")


def test_the_settings_page_reads_and_saves_the_switch(monkeypatch):
    from kazma_core.safety.install_edits import INSTALL_EDITS_KEY
    from kazma_core.settings_manager import SettingsManager

    saved: dict[str, object] = {}

    class _Store:
        def get(self, key, default=None):
            return saved.get(key, default)

        def set(self, key, value, category=None):
            saved[key] = value

    manager = SettingsManager.__new__(SettingsManager)
    manager._cs = _Store()
    assert manager.get_safety_settings()["install_edits_allowed"] is False
    manager.save_safety_settings({"install_edits_allowed": "yes"})
    assert saved[INSTALL_EDITS_KEY] is False
    manager.save_safety_settings({"install_edits_allowed": True})
    assert saved[INSTALL_EDITS_KEY] is True
    assert manager.get_safety_settings()["install_edits_allowed"] is True


# ── the gate ─────────────────────────────────────────────────────────────


def _writing_tools(names) -> set[str]:
    """The tools that write, delete, move or run something on this machine:
    an effect profile of ``write_fs`` or ``exec``, or writes that land in the
    workspace or on the host (``store_registry.TOOL_WRITES``)."""
    from kazma_core.safety.side_effects import EffectKind, get_effect_profile
    from kazma_core.store_registry import TOOL_WRITES

    found: set[str] = set()
    for name in names:
        if get_effect_profile(name).effect in (EffectKind.WRITE_FS, EffectKind.EXEC):
            found.add(name)
        writes = TOOL_WRITES.get(name)
        if writes and {t for g in writes.groups() for t in g.targets} & {"workspace", "host"}:
            found.add(name)
    return found


def _undeclared(names) -> set[str]:
    from kazma_core.safety.install_edits import INSTALL_DOORS, NOT_INSTALL_DOORS

    return _writing_tools(names) - set(INSTALL_DOORS) - set(NOT_INSTALL_DOORS)


def test_every_writing_tool_is_a_door_or_says_why_not():
    from kazma_core.safety.install_edits import INSTALL_DOORS, NOT_INSTALL_DOORS

    registered = set(_registry()._tools)
    missing = sorted(_undeclared(registered))
    assert not missing, ("tools that write or run on this machine, neither an install door "
                         f"(safety/install_edits.INSTALL_DOORS) nor declared: {missing}")
    stale = sorted((set(INSTALL_DOORS) | set(NOT_INSTALL_DOORS)) - registered)
    assert not stale, f"declared tools the registry does not have: {stale}"
    both = sorted(set(INSTALL_DOORS) & set(NOT_INSTALL_DOORS))
    assert not both, both
    assert all(reason.strip() for reason in NOT_INSTALL_DOORS.values())


def test_the_gate_sees_a_new_writing_tool(monkeypatch):
    """Negative control: a planted tool that saves into the workspace is caught."""
    from kazma_core.store_registry import TOOL_WRITES, Write

    monkeypatch.setitem(TOOL_WRITES, "planted_saver", Write(("workspace",), ("file_read",)))
    assert _undeclared({"planted_saver", "file_write"}) == {"planted_saver"}


async def test_control_without_the_install_check_every_door_writes(install, ran, monkeypatch):
    """Negative control: the doors refuse because of the install check. With
    it off (the old code) file_write changes relative_time.py -- the live
    edit -- and pytest runs in the install."""
    from kazma_core import store_registry
    from kazma_core.ide.workspace_scope import workspace_path_scope

    monkeypatch.setattr(store_registry, "is_kazma_install_path", lambda _p: False)
    async with workspace_path_scope(install):
        said = await _file_write(install)
        await _call("shell_exec", command="pytest kazma-core/tests")
    assert "return 2" in _target(install).read_text(encoding="utf-8"), said
    assert any("pytest" in Path(args[0]).name for args in ran), ran
