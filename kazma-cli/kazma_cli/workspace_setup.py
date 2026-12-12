"""Choosing Kazma's projects folder: at install, and afterwards with
``kazma setup workspace``.

The owner (2026-12-01): Kazma's workspace is the folder where it creates and
clones projects, and installing Kazma makes that choice obvious. One rule
decides a folder (``kazma_core.workspace.projects_folder.path_problem``:
never inside Kazma's install, never holding it, never its data folder) and
both paths keep the choice in the setting ``workspace.home``.

* The install (:func:`choose_for_install`): a folder already chosen is kept,
  never asked about again and never replaced (``--workspace-folder`` then
  says how to change it); otherwise ``--workspace-folder FOLDER`` is checked
  and kept, or the install says what the folder is for, in English and
  Arabic, and asks once (Enter keeps ``~/kazma-workspace``); with ``-y`` it
  takes the default and says where it is and how to change it.
* ``kazma setup workspace [FOLDER]`` (:func:`run`): with no folder, which one
  Kazma uses and whether its workspace is inside its install; with
  ``--check``, whether FOLDER can be one; with FOLDER, keeps it, and when the
  workspace is inside the install makes FOLDER the workspace (the move the
  Workspace page does: no file is moved or deleted), then asks the guard to
  reload Kazma once no chat is running, so its MCP servers follow.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

__all__ = [
    "WorkspaceFolderChoice",
    "WorkspaceFolderRefused",
    "add_workspace_parser",
    "choose_for_install",
    "keep",
    "run",
]


class WorkspaceFolderRefused(ValueError):
    """The folder asked for cannot be Kazma's projects folder; the message
    says why."""


@dataclass(frozen=True)
class WorkspaceFolderChoice:
    """The projects folder this install keeps, and whether it is new."""

    folder: str
    needs_writing: bool


def _projects() -> ModuleType:
    from kazma_core.workspace import projects_folder

    return projects_folder


def _explanation_lines(projects: ModuleType | None = None) -> list[str]:
    """What the folder is for, in English then Arabic (the setup scripts'
    and the installer's paragraph)."""
    words = (projects or _projects()).EXPLANATION
    return [words["en"], words["ar"]]


def _reason(projects: ModuleType, code: str) -> str:
    return f"{projects.problem_words(code)} / {projects.problem_words(code, 'ar')}"


def choose_for_install(requested: str | None, *, interactive: bool, ask: Callable[[str], str],
                       say: Callable[..., None], projects: ModuleType | None = None) -> WorkspaceFolderChoice:
    """The projects folder for this install run; raises
    :class:`WorkspaceFolderRefused` for a ``--workspace-folder`` the rule
    refuses. Reads the setting (blocking)."""
    projects = projects or _projects()
    if requested:
        code = projects.path_problem(requested)
        if code is not None:
            raise WorkspaceFolderRefused(_reason(projects, code))
    try:
        current = projects.configured()
    except (OSError, RuntimeError) as exc:  # the settings store may be away
        say(f"Kazma's projects folder could not be read ({type(exc).__name__}); setup leaves it as it is.", "warn")
        return WorkspaceFolderChoice("", False)
    if current:
        # Chosen before: never asked again, and never replaced by an install
        # run (an upgrade's installer passed its page's default; the
        # 538b42073 review, M3). `kazma setup workspace` changes it.
        if requested and not _same_folder(requested, current):
            say(f"Kazma's projects folder stays {current} (chosen before); {requested} was not "
                f'applied. To change it: kazma setup workspace "{requested}"', "warn")
        return WorkspaceFolderChoice(current, False)
    if requested:
        return WorkspaceFolderChoice(str(Path(requested).expanduser()), True)
    default = str(projects.default_folder())
    if not interactive:
        say(f"Kazma's projects folder: {default}. Change it with: kazma setup workspace <folder>, "
            "or on the Workspace page.")
        return WorkspaceFolderChoice(default, True)
    for line in _explanation_lines(projects):
        say(line, "brand")
    while True:
        answer = ask(f"Projects folder [{default}]: ").strip().strip('"')
        chosen = answer or default
        code = projects.path_problem(chosen)
        if code is None:
            return WorkspaceFolderChoice(chosen, True)
        say(f"  {chosen} cannot be used: {_reason(projects, code)}. Type another folder, "
            f"or press Enter for {default}.", "warn")


def _same_folder(one: str, other: str) -> bool:
    try:
        return Path(one).expanduser().resolve() == Path(other).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return one.strip() == other.strip()


def keep(choice: WorkspaceFolderChoice, say: Callable[..., None],
         projects: ModuleType | None = None) -> bool:
    """Keep the chosen folder (the setting, made on disk). True when kept;
    a folder that cannot be kept is said, never fatal to the install."""
    if not choice.needs_writing or not choice.folder:
        return False
    projects = projects or _projects()
    try:
        folder = projects.save(choice.folder)
    except projects.ProjectsFolderRefused as exc:
        say(f"Kazma's projects folder was not kept: {_reason(projects, exc.code)}.", "warn")
        return False
    except (OSError, RuntimeError) as exc:
        say(f"Kazma's projects folder was not kept ({type(exc).__name__}): run "
            f'kazma setup workspace "{choice.folder}" once Kazma runs.', "warn")
        return False
    say(f"Kazma's projects folder: {folder} (projects you create or clone land here)")
    return True


# -- kazma setup workspace -------------------------------------------------------------------------


def add_workspace_parser(sub) -> None:
    workspace = sub.add_parser(
        "workspace", help="show or change Kazma's projects folder (where it creates and clones projects)")
    workspace.add_argument("folder", nargs="?", help="the new projects folder (outside Kazma's install)")
    workspace.add_argument("--check", action="store_true",
                           help="say whether the folder can be Kazma's projects folder; change nothing")
    workspace.add_argument("--no-reload", action="store_true",
                           help="keep the folder; reload Kazma yourself later")


def _guard_runs(root: Path) -> bool:
    from kazma_cli.update import _load_guard

    guard = _load_guard(root)
    return bool(guard is not None and guard._guard_alive())


def run(options: argparse.Namespace, *, root: Path | None = None, say: Callable[[str], None] = print,
        reload: Callable[[list[str]], int] | None = None, guard_runs: Callable[[Path], bool] | None = None,
        projects: ModuleType | None = None) -> int:
    """``kazma setup workspace``; the keyword arguments are for tests."""
    projects = projects or _projects()
    folder = (options.folder or "").strip().strip('"')
    if not folder:
        now = projects.projects_folder(space=False)
        where = "the setting workspace.home" if projects.configured() else "the default"
        say(f"Kazma's projects folder: {now} (from {where})")
        finding = projects.inside_install()
        if finding is not None:
            say(finding.words("en"))
            say(finding.words("ar"))
            say(f'Move it with: kazma setup workspace "{finding.default}"')
            return 1
        return 0
    code = projects.path_problem(folder)
    if code is not None:
        say(f"{folder} cannot be Kazma's projects folder: {_reason(projects, code)}.")
        return 2
    if options.check:
        say(f"{folder} can be Kazma's projects folder.")
        return 0
    inside = projects.inside_install()
    try:
        if inside is not None:
            moved = projects.move_to(folder)
            say(f"Kazma's workspace is now {moved.folder} (it was inside Kazma's install: {inside.root}).")
            for name, path in moved.unregistered:
                say(f"  - {name} ({path}) is no longer listed; its files are where they were.")
        else:
            kept = projects.save(folder)
            say(f"Kazma's projects folder is now {kept}. Projects you create or clone land here; "
                "the workspace in use stays as it is.")
    except projects.ProjectsFolderRefused as exc:
        say(f"{folder} cannot be Kazma's projects folder: {_reason(projects, exc.code)}.")
        return 2
    if inside is None:
        return 0
    from kazma_core.paths import get_project_root

    root = root or get_project_root()
    guard = root / "scripts" / "service" / "kazma_guard.py"
    if options.no_reload or not guard.is_file() or not (guard_runs or _guard_runs)(root):
        say("Kazma's tools follow at once; its MCP servers follow at its next start.")
        return 0
    say("Reloading Kazma once no chat is running (its MCP servers follow the new workspace) ...")
    # -P: the guard's own folder is not on its import path (the install
    # guard's rule for every interpreter Kazma starts; install.py does the same).
    command = [sys.executable, "-P", str(guard), "--reload", "--when-idle"]
    code_ = reload(command) if reload is not None else subprocess.call(command, stdin=subprocess.DEVNULL)
    if code_ != 0:
        say(f"The reload did not finish (exit {code_}); the MCP servers follow at Kazma's next start.")
    return 0 if code_ == 0 else 1
