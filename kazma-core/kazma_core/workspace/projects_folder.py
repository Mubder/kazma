"""Kazma's projects folder: where it creates and clones your projects.

The owner's intent from the start (2026-12-01): Kazma's workspace is the
folder where it creates repositories, clones them and works on them. On the
live install it was the install folder itself: the first workspace row was
seeded from the server's working folder on 2026-07-17 ("Default Workspace",
``Path.cwd()``), that row outranks everything else in the binding ladder
(``binding.resolve_active_root``, rung 2), and the guard starts the server in
the install folder. On 1 Dec Kazma's file, git and code tools edited its own
running source twice, ran pytest there and left folders that blocked deploys.

One setting, ``workspace.home`` (:data:`SETTING_KEY`), names the folder; with
none, :func:`default_folder` (``~/kazma-workspace``; ``KAZMA_WORKSPACE_HOME``
moves that default for a container or a test run). One rule refuses a folder
(:func:`path_problem`): it is never inside Kazma's own install
(``store_registry.is_in_install_tree``: the checkout folder or anything in
it but the data folder, and the install's code, the wider answer the
install block keeps for these rules), never holds the install's code, never
is, holds or lies in Kazma's data folder. Every setup path
asks for it with :data:`EXPLANATION`; clones and new projects land in a
subfolder of it (:func:`new_project_dir`); the active project stays a
WorkspaceStore row, as before. An install whose workspace is inside the
install hears it once at boot (:func:`report_at_boot`, the alert
:data:`ALERT_KEY`) and moves with one click (:func:`move_to`), which never
moves or deletes a file.

With Spaces enforced, a space other than the owner's keeps its own folder
(Spaces S1-19 and S1-34, ``spaces.files``): its projects folder is that.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "ALERT_KEY",
    "DEFAULT_NAME",
    "ENV_DEFAULT",
    "EXPLANATION",
    "PROBLEMS",
    "SETTING_KEY",
    "InsideInstall",
    "MoveResult",
    "ProjectsFolderRefused",
    "configured",
    "default_folder",
    "describe",
    "init_repository",
    "inside_install",
    "move_to",
    "new_project_dir",
    "path_problem",
    "problem_words",
    "projects_folder",
    "report_at_boot",
    "save",
]

logger = logging.getLogger(__name__)

#: The setting that names the projects folder (an install-wide one: the
#: ``workspace.`` prefix of ``settings_scope``).
SETTING_KEY = "workspace.home"
#: Moves the default (never the setting): a container keeps it on its data
#: volume, a test run in its own temporary folder.
ENV_DEFAULT = "KAZMA_WORKSPACE_HOME"
DEFAULT_NAME = "kazma-workspace"
#: The alert raised at boot while the workspace is inside the install.
ALERT_KEY = "workspace.inside_install"
#: At most this many entries of the folder are listed (one ``iterdir``).
MAX_LISTED = 200

#: What every setup path says before it asks (English and Arabic, equals).
EXPLANATION: dict[str, str] = {
    "en": ("Kazma's workspace is the folder where it creates and clones your projects. "
           "It must be outside Kazma's own install."),
    "ar": ("مساحة عمل كاظمه هي المجلد الذي تُنشئ فيه مشاريعك وتستنسخها إليه. "
           "ويجب أن يكون خارج مجلد تثبيت كاظمه نفسها."),
}

#: Why a folder cannot be the projects folder, by code (the page words the
#: same codes from its catalog, ``workspace.home_problem.<code>``).
PROBLEMS: dict[str, dict[str, str]] = {
    "empty": {
        "en": "no folder was given",
        "ar": "لم يُذكر أي مجلد",
    },
    "relative": {
        "en": "it must be a full path (a drive or /), not a relative one",
        "ar": "يجب أن يكون مسارًا كاملًا (قرصًا أو /)، لا مسارًا نسبيًا",
    },
    "remote": {
        "en": "it must be a folder on this computer, not a network or device path",
        "ar": "يجب أن يكون مجلدًا على هذا الجهاز، لا مسار شبكة أو جهاز",
    },
    "drive_root": {
        "en": "it must be a folder, not the top of a drive",
        "ar": "يجب أن يكون مجلدًا، لا جذر قرص كامل",
    },
    "not_folder": {
        "en": "a file has that name",
        "ar": "يوجد ملف بهذا الاسم",
    },
    "inside_install": {
        "en": "it is inside Kazma's own install: Kazma's tools would work in its running code",
        "ar": "إنه داخل مجلد تثبيت كاظمه نفسها: ستعمل أدوات كاظمه داخل شيفرتها العاملة",
    },
    "holds_install": {
        "en": "Kazma's own install is inside it",
        "ar": "مجلد تثبيت كاظمه نفسها موجود داخله",
    },
    "holds_data": {
        "en": "it is, or holds, Kazma's data folder (its databases and secrets)",
        "ar": "إنه مجلد بيانات كاظمه أو يحتويه (قواعد بياناتها وأسرارها)",
    },
    "inside_data": {
        "en": "it is inside Kazma's data folder (its databases and secrets)",
        "ar": "إنه داخل مجلد بيانات كاظمه (قواعد بياناتها وأسرارها)",
    },
    "own_space": {
        "en": "this space keeps its own folder; the install's projects folder is the owner's to choose",
        "ar": "لهذه المساحة مجلدها الخاص؛ واختيار مجلد مشاريع التثبيت للمالك",
    },
    "no_space_folder": {
        "en": "this space has no project folder of its own yet: ask its admin to choose one",
        "ar": "ليس لهذه المساحة مجلد مشروع خاص بها بعد: اطلب من مديرها اختيار واحد",
    },
    "space_folder_refused": {
        "en": "this space's project folder cannot be used now (it is gone, or leads into a folder "
              "Kazma keeps apart): ask its admin to choose it again",
        "ar": "لا يمكن استخدام مجلد مشروع هذه المساحة الآن (لم يعد موجودًا، أو يقود إلى مجلد "
              "تُبقيه كاظمه منفصلًا): اطلب من مديرها اختياره من جديد",
    },
}

_SAFE_NAME = re.compile(r"[^\w.\-]+", re.UNICODE)
_WINDOWS_RESERVED = frozenset(
    {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
)


class ProjectsFolderRefused(ValueError):
    """The folder cannot be the projects folder; ``code`` is a key of
    :data:`PROBLEMS`, ``message`` the sentence a route answers
    (``errors.refusal_message``, section 26 F)."""

    def __init__(self, code: str, folder: str = "") -> None:
        self.code = code
        self.folder = folder
        self.message = f"{folder or 'The folder'} cannot be Kazma's projects folder: {problem_words(code)}"
        super().__init__(self.message)


def problem_words(code: str, lang: str = "en") -> str:
    """The sentence for a refusal *code* in *lang* (English for any other)."""
    words = PROBLEMS.get(code)
    if words is None:
        return code
    return words.get(lang) or words["en"]


# ── The folder ──────────────────────────────────────────────────────────


def default_folder() -> Path:
    """Where the projects folder is when no setting names one:
    ``KAZMA_WORKSPACE_HOME``, else ``~/kazma-workspace`` (on Windows
    ``%USERPROFILE%\\kazma-workspace``). Not created, not resolved."""
    moved = (os.environ.get(ENV_DEFAULT) or "").strip()
    if moved:
        return Path(moved).expanduser()
    return Path.home() / DEFAULT_NAME


def configured() -> str:
    """The setting's text, ``""`` when none is set. Blocking (a settings read)."""
    from kazma_core.config_store import get_config_store

    return str(get_config_store().get(SETTING_KEY) or "").strip()


def _host_space_project_folder(space_id: str) -> Path | None:
    """The project folder of a host space other than the owner's: its first
    workspace (the folder its admin chose when it was made, Spaces S2-12),
    checked by the space's own rule (``spaces.project_folder.problem``), or
    None when it has none. Raises :class:`ProjectsFolderRefused` when the rule
    refuses it now. Never the space's ``files`` folder under Kazma's data:
    a workspace there is refused at every use (``check_at_use``)."""
    from kazma_core.spaces import project_folder as space_rule
    from kazma_core.stores import get_workspace_store

    rows = get_workspace_store().list_workspaces()  # this space's, oldest first
    text = str(rows[0].get("root_path") or "").strip() if rows else ""
    if not text:
        return None
    if space_rule.problem(text, space_id=space_id) is not None:
        raise ProjectsFolderRefused("space_folder_refused", text)
    return Path(text).expanduser().resolve()


def _bound_space_folder() -> tuple[bool, Path | None]:
    """``(own, folder)`` for the bound space: whether it keeps a folder of its
    own (a sandboxed space, Spaces S1-19; a host space other than the owner's,
    S1-34 and S2-12), and that folder -- a sandboxed space's ``files`` folder,
    a host space's project folder (None when it has none yet). ``(False,
    None)`` for the owner's space and an install without Spaces."""
    from kazma_core.spaces.files import host_space_root, sandboxed_files_root

    sandboxed = sandboxed_files_root()
    if sandboxed is not None:
        return True, sandboxed
    if host_space_root() is None:
        return False, None
    from kazma_core.spaces.scope import require_space_id

    return True, _host_space_project_folder(require_space_id())


def _keeps_its_own_folder() -> bool:
    """Whether the bound space keeps a folder of its own (whatever it is)."""
    from kazma_core.spaces.files import host_space_root, sandboxed_files_root

    return sandboxed_files_root() is not None or host_space_root() is not None


def _space_folder() -> Path | None:
    """The bound space's own folder when it keeps one (:func:`_bound_space_folder`),
    else None. Raises :class:`ProjectsFolderRefused` for a host space with no
    usable project folder."""
    own, folder = _bound_space_folder()
    if not own:
        return None
    if folder is None:
        raise ProjectsFolderRefused("no_space_folder")
    return folder


def projects_folder(*, create: bool = False, space: bool = True) -> Path:
    """The projects folder, resolved: the bound space's own folder (Spaces;
    not with ``space=False``, the install's own), else the setting, else
    :func:`default_folder`. With *create*, the folder is made, and a folder
    the rule refuses raises :class:`ProjectsFolderRefused` (a setting from
    before the rule, an install that moved under it). A host space with no
    usable project folder raises it too. Blocking."""
    own = _space_folder() if space else None
    if own is not None:
        return own
    text = configured()
    folder = Path(text).expanduser() if text else default_folder()
    if create:
        code = path_problem(str(folder))
        if code is not None:
            raise ProjectsFolderRefused(code, str(folder))
        folder.mkdir(parents=True, exist_ok=True)
    try:
        return folder.resolve()
    except (OSError, RuntimeError):
        return folder


def _data_dir() -> Path | None:
    try:
        from kazma_core.paths import data_dir

        return data_dir(create=False).resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def _under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def path_problem(path: str | os.PathLike[str] | None) -> str | None:
    """Why *path* cannot be the projects folder, or None: a code of
    :data:`PROBLEMS`. Reads the text first (no network or device path is
    ever resolved), then the folder as it resolves: inside Kazma's install
    (``store_registry.is_in_install_tree``), holding its code
    (``store_registry.install_under``), being, holding or inside the data
    folder. Inside the data folder is refused too (the 538b42073 review, L4):
    on a Windows install and on live the data folder sits in the install
    folder, and the words everywhere say "outside Kazma's own install". A
    space's own folder under the data folder is never asked here (it is the
    space's, :func:`_bound_space_folder`)."""
    from kazma_core.workspace.remote_paths import drive_relative_reason, remote_path_reason

    text = str(path or "").strip()
    if not text:
        return "empty"
    if remote_path_reason(text):
        return "remote"
    candidate = Path(text).expanduser()
    if drive_relative_reason(candidate) or not candidate.is_absolute():
        return "relative"
    try:
        resolved = candidate.resolve()
    except (OSError, RuntimeError, ValueError):
        return "relative"
    if resolved.parent == resolved:
        return "drive_root"
    if resolved.exists() and not resolved.is_dir():
        return "not_folder"
    from kazma_core import store_registry

    if store_registry.is_in_install_tree(resolved):
        return "inside_install"
    if store_registry.install_under(resolved) is not None:
        return "holds_install"
    data = _data_dir()
    if data is not None and (resolved == data or _under(data, resolved)):
        return "holds_data"
    if data is not None and _under(resolved, data):
        return "inside_data"
    return None


def save(folder: str | os.PathLike[str]) -> Path:
    """Keep *folder* as the projects folder (the setting, through the one
    validation every settings write passes) and make it. Raises
    :class:`ProjectsFolderRefused`. Blocking."""
    text = str(folder or "").strip()
    if _keeps_its_own_folder():
        raise ProjectsFolderRefused("own_space", text)
    code = path_problem(text)
    if code is not None:
        raise ProjectsFolderRefused(code, text)
    target = Path(text).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    from kazma_core.config_store import get_config_store
    from kazma_core.settings_validation import validate_setting

    value, category = validate_setting(SETTING_KEY, str(target))
    get_config_store().set(SETTING_KEY, value, category=category or "workspace")
    logger.info("[projects_folder] the projects folder is now %s", target)
    return target


# ── What is in it ───────────────────────────────────────────────────────


def _project_dir_name(name: str) -> str | None:
    """A folder name for a project called *name*, or None when nothing of it
    can be one: letters and digits of any language, ``.``, ``-`` and ``_``;
    every other run of characters is one ``-``; never ``.``/``..``, a name
    Windows keeps for a device, or more than 100 characters."""
    cleaned = _SAFE_NAME.sub("-", (name or "").strip()).strip("-.")[:100].strip("-.")
    if not cleaned or cleaned.lower().split(".")[0] in _WINDOWS_RESERVED:
        return None
    return cleaned


def new_project_dir(name: str, *, fallback: str = "") -> Path:
    """The path for a new project's folder in the projects folder (the
    projects folder is made, the project's folder is not): *name* as a
    folder name (:func:`_project_dir_name`: ``.github`` is ``github``,
    ``x-`` is ``x``), else *fallback* as one (a clone passes
    ``<owner>-<repo>``, so a repository called ``con`` lands in
    ``octo-con``); ``<name>-1``, ``-2`` ... when that is taken, so nothing
    there is ever written over. Raises :class:`ProjectsFolderRefused` for a
    projects folder the rule refuses, and ``ValueError`` when neither name
    can be a folder name (a name a person typed: they choose another).
    Blocking."""
    dir_name = _project_dir_name(name) or (_project_dir_name(fallback) if fallback else None)
    if dir_name is None:
        raise ValueError(f"'{name}' cannot be a folder name")
    base = projects_folder(create=True)
    target = base / dir_name
    number = 0
    while target.exists():
        number += 1
        target = base / f"{dir_name}-{number}"
    return target


def init_repository(folder: Path) -> None:
    """``git init`` in *folder* (a new project), with the tool child
    environment and no template hooks. Raises ``OSError`` /
    ``subprocess.SubprocessError`` when git cannot run. Blocking."""
    from kazma_core.security.child_env import tool_child_env
    from kazma_core.security.low_integrity import low_command
    from kazma_core.workspace.root_policy import validate_root

    # Recheck after creation. Refuse a folder redirected since validation,
    # even when the new destination would also be an allowed project.
    if not folder.is_absolute() or validate_root(folder) != folder:
        raise PermissionError("The project folder changed before git initialization.")
    # At Low integrity while Kazma's tools run there (security/low_integrity):
    # the new folder lies in the projects folder they can write, and git
    # writes its .git there.
    argv = low_command(["git", "init", "--quiet", "--template=", "."], tool="git_init",
                       cwd=str(folder))
    subprocess.run(  # noqa: S603 -- a fixed argv; the folder is ours, made a moment ago
        argv, cwd=str(folder),
        check=True, capture_output=True, text=True, timeout=30, env=tool_child_env(),
    )


def _rows() -> list[dict[str, Any]]:
    from kazma_core.stores import get_workspace_store

    return get_workspace_store().list_workspaces()


def _repos_in(folder: Path | None = None) -> list[dict[str, Any]]:
    """The folders of the projects folder (at most :data:`MAX_LISTED`, no
    dot folders), each with whether git keeps it and the workspace row that
    names it: ``{"name", "path", "git", "workspace_id", "active"}``. One
    level, and a linked folder (a junction, a symbolic link) is skipped:
    never entered or named, so a link in a space's folder cannot show where
    it leads (``workspace.real_paths``). Blocking."""
    from kazma_core.workspace.real_paths import is_linked

    base = folder if folder is not None else projects_folder()
    try:
        entries = sorted((p for p in base.iterdir()
                          if not p.name.startswith(".") and not is_linked(p) and p.is_dir()),
                         key=lambda p: p.name.lower())[:MAX_LISTED]
    except OSError:
        return []
    by_root: dict[str, dict[str, Any]] = {}
    for row in _rows():
        try:
            by_root[str(Path(row["root_path"]).resolve())] = row
        except (OSError, RuntimeError, ValueError, KeyError):
            continue
    found: list[dict[str, Any]] = []
    for entry in entries:
        resolved = entry.resolve()
        row = by_root.get(str(resolved))
        found.append({
            "name": entry.name,
            "path": str(resolved),
            "git": (entry / ".git").exists(),
            "workspace_id": row["id"] if row else None,
            "active": bool(row and row.get("is_active")),
        })
    return found


# ── A workspace inside the install ──────────────────────────────────────


@dataclass(frozen=True)
class InsideInstall:
    """The active workspace is inside Kazma's install: where, and every
    registered workspace with where it is."""

    root: str
    default: str
    #: ``(name, path, inside the install)`` of every registered workspace.
    registered: tuple[tuple[str, str, bool], ...] = ()

    def words(self, lang: str = "en") -> str:
        """The notice's text in *lang* (English or Arabic)."""
        where = []
        for name, path, inside in self.registered:
            if lang == "ar":
                where.append(f"{name}: {path}" + (" (داخل التثبيت)" if inside else ""))
            else:
                where.append(f"{name}: {path}" + (" (inside the install)" if inside else ""))
        if lang == "ar":
            text = (f"مساحة عمل كاظمه الآن داخل مجلد تثبيتها ({self.root})، فتعمل أدوات الملفات و git "
                    f"والشيفرة داخل شيفرتها العاملة. {EXPLANATION['ar']} "
                    f"افتح صفحة مساحة العمل أو الإعدادات ← النظام ← مجلد المشاريع واضغط «انقل»: "
                    f"المجلد الافتراضي {self.default}، ويمكنك اختيار غيره. لا يُنقل أي ملف ولا يُحذف.")
            listed = "مساحات العمل المسجّلة: " + "؛ ".join(where) if where else ""
        else:
            text = (f"Kazma's workspace is inside its own install ({self.root}): its file, git and code "
                    f"tools work in its own running code. {EXPLANATION['en']} Open the Workspace page or "
                    f"Settings -> System -> Projects folder and press Move: the default is {self.default}, "
                    "or choose another. No file is moved or deleted.")
            listed = "Workspaces registered: " + "; ".join(where) if where else ""
        return f"{text}\n{listed}".strip()


def _resolved(path: str) -> Path | None:
    try:
        return Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def inside_install() -> InsideInstall | None:
    """The owner's active workspace when it is inside Kazma's install, else
    None. Reads the active row of the owner's workspaces (the machine's
    workspace, the one the process pin follows), else the ladder. Blocking."""
    from kazma_core import store_registry
    from kazma_core.workspace.binding import resolve_active_root

    try:
        root = resolve_active_root()
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        # A ladder that cannot answer is no finding; said, never fatal.
        logger.warning("[projects_folder] the active workspace could not be read", exc_info=True)
        return None
    if not store_registry.is_in_install_tree(root):
        return None
    registered = []
    for row in _rows():
        path = _resolved(str(row.get("root_path") or ""))
        if path is None:
            continue
        registered.append((str(row.get("name") or path.name), str(path),
                           store_registry.is_in_install_tree(path)))
    return InsideInstall(root=str(root), default=str(default_folder()), registered=tuple(registered))


def report_at_boot() -> InsideInstall | None:
    """Say once at boot when the workspace is inside the install: a WARNING
    and the one alert (:data:`ALERT_KEY`), in English and Arabic. Blocking:
    run in a worker thread."""
    _say_retired_clone_dir()
    finding = inside_install()
    if finding is None:
        return None
    logger.warning("[projects_folder] %s", finding.words("en").replace("\n", " "))
    from kazma_core.observability.ops_alerts import alert

    sent = alert("workspace.inside_install", "Kazma's workspace is inside its own install",
                 finding.words("en") + "\n\n" + finding.words("ar"), severity="warn")
    if not sent:  # alerts off or held: the WARNING above is the record (section 53)
        logger.warning("[projects_folder] the alert %s was not sent (alerts are off or held); "
                       "the workspace is still inside the install", ALERT_KEY)
    return finding


def _say_retired_clone_dir() -> None:
    """A WARNING at boot while ``KAZMA_CLONE_DIR`` is set: retired on
    2026-12-01 (clones land in the projects folder), so a setup that still
    names it hears where new clones go; clones already under it stay listed
    and may still be deleted from the Workspace page."""
    retired = (os.environ.get("KAZMA_CLONE_DIR") or "").strip()
    if not retired:
        return
    try:
        where = str(projects_folder(space=False))
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        where = "the projects folder"
    logger.warning("[projects_folder] KAZMA_CLONE_DIR (%s) is retired: new clones land in %s "
                   "(the setting workspace.home). Clones already there stay listed. Remove the "
                   'variable, or make it the projects folder: kazma setup workspace "%s"',
                   retired, where, retired)


@dataclass
class MoveResult:
    """What :func:`move_to` did."""

    folder: str
    workspace_id: str
    #: Workspaces no longer registered because they are inside the install
    #: (their files stay where they are): ``(name, path)``.
    unregistered: list[tuple[str, str]] = field(default_factory=list)


def move_to(folder: str | os.PathLike[str] | None = None) -> MoveResult:
    """The one-click move: keep *folder* (else the default) as the projects
    folder, make it, make it the active workspace, and unregister the
    workspaces inside Kazma's install. Never moves or deletes a file.
    Raises :class:`ProjectsFolderRefused`. Blocking."""
    from kazma_core import store_registry
    from kazma_core.stores import get_workspace_store

    target = save(str(folder) if folder else str(default_folder()))
    store = get_workspace_store()
    row = next((r for r in store.list_workspaces() if _resolved(str(r.get("root_path") or "")) == target), None)
    if row is None:
        row = store.create_workspace(target.name or DEFAULT_NAME, str(target))
    if not store.set_active_workspace(row["id"]):
        raise RuntimeError(f"the workspace for {target} could not be made the active one")
    from kazma_core.config_store import get_config_store

    get_config_store().set("workspace.selected_path", str(target), category="workspace")
    unregistered: list[tuple[str, str]] = []
    for other in store.list_workspaces():
        path = _resolved(str(other.get("root_path") or ""))
        if path is not None and store_registry.is_in_install_tree(path):
            store.delete_workspace(other["id"])
            unregistered.append((str(other.get("name") or path.name), str(path)))
    logger.info("[projects_folder] moved the workspace to %s; unregistered (files kept): %s",
                target, unregistered or "none")
    return MoveResult(folder=str(target), workspace_id=str(row["id"]), unregistered=unregistered)


def describe() -> dict[str, Any]:
    """The projects folder for a page: the folder, the default, whether the
    setting names it, its problem (a code), whether it exists, the repos in
    it, the other registered workspaces, and the inside-install finding.
    Blocking."""
    from kazma_core import store_registry

    own = _keeps_its_own_folder()
    text, problem = "", None
    folder: Path | None
    if own:
        try:
            folder = _space_folder()
        except ProjectsFolderRefused as exc:  # a host space with no usable folder
            folder, problem = None, exc.code
    else:
        text = configured()
        folder = projects_folder(space=False)
        problem = path_problem(str(folder))
    exists = folder is not None and folder.is_dir()
    repos = _repos_in(folder) if exists and folder is not None else []
    inside = {r["path"] for r in repos}
    elsewhere = []
    for row in _rows():
        path = _resolved(str(row.get("root_path") or ""))
        if path is None or str(path) in inside:
            continue
        elsewhere.append({
            "name": str(row.get("name") or path.name),
            "path": str(path),
            "workspace_id": row["id"],
            "active": bool(row.get("is_active")),
            "inside_install": store_registry.is_in_install_tree(path),
        })
    finding = None if own else inside_install()
    return {
        "folder": "" if folder is None else str(folder),
        "default": str(default_folder()),
        "configured": bool(text),
        "exists": exists,
        "problem": problem,
        "own_space": own,
        "repos": repos,
        "elsewhere": elsewhere,
        "inside_install": None if finding is None else {"root": finding.root},
        "explanation": EXPLANATION,
    }
