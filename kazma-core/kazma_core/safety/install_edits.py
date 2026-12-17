"""Kazma's tools never change Kazma's own install, unless the owner says so.

Live 2026-12-01, twice in one turn: asked to book a schedule, the agent found
a real bug and fixed it by editing ``safety/commitment/relative_time.py`` and
then ``authorize.py`` inside its own running install, added a test file
beside them and ran pytest there. A modified install tree stops every deploy
(``scripts/deploy_live.py`` refuses modified tracked files), and the two
folders the test run left (``.pytest_cache``, ``.pytest_tmp_run_skills_tests``),
readable only by its sandbox, broke the deploy's image build until the owner
took ownership as administrator.

**What is refused.** The install's code (``store_registry.is_kazma_install_path``:
the checkout's code entries, ``INSTALL_CODE_ENTRIES`` -- every entry the
repository tracks at its top level, ``.git``, ``.venv`` and the caches a run
leaves -- each Kazma package's own folder, the server's virtual environment)
is changed by no door: the path policy's write mode (the file tools, the
IDE's saves, MCP file tools), ``shell_exec`` (``safety/shell_paths``),
``python_exec`` on the host, the git tools, the test runner, the package
installers, the downloads and the research saves. A program that walks up
from where it starts (git to its repository, uv to its project and
environment, pytest to its root, ruff and mypy to their configuration, npm
to its package, or the folder it makes one in: ``store_registry.
REACHED_BY_WALKING_UP``, read by each program's own rules) is judged by what
it reaches, so the default workspace inside the checkout
(``kazma-data/workspace``) does not lead into the install. Every pytest run
Kazma starts reads none of the install's configuration or ``conftest.py``
(:func:`pytest_isolation_args`). Reading stays open.

**What is not refused, by decision** (review 2026-12-01): the checkout folder
itself and what else the owner keeps there (notes, research, downloads), the
data dir and Kazma's home (``.kazma``: an installed agent skill is the skill
tools'). While a workspace is the install's folder -- live's is, until it
moves to a projects folder of its own -- work there goes on and only the
install's code is refused. Whether a folder is inside the install at all (the
checkout, or anything in it but the data dir) is
``store_registry.is_in_install_tree``: the one answer for the workspace's own
rules (where a workspace may be set, the notice that one should move), which
are not this module's.

**The switch** (:data:`INSTALL_EDITS_KEY`, off by default): a ``safety.`` key,
so ``config_save`` may never write it (``safety/protected_config``), and the
Settings routes that do are the admin's. With it on, a change to the install
still runs only for a call a human approved on its own card in a chat: the
chat graph binds that approval to the one call it covers
(``safety/call_authority``). Before the card (``safety/call_preflight``) a
call from the tool registry (the swarm bus, the IDE, ``kazma mcp``), whose
card is no chat's, is refused. Any call without its own chat approval -- one
a YOLO window, a grant or approvals off let skip its card -- is refused by the
tool, never let through silently. This module never reads a standing
approval: it lets nothing skip a card (``tests/test_digest_ran_without_asking.py``).

``python_exec`` in its container or on E2B is left to that boundary (the
workspace is mounted read-only; nothing else of the machine is there). On the
host, where no such boundary exists, a path in the install a snippet spells
-- absolute, a device or local UNC spelling, ``~`` or relative to the
workspace it runs in -- may only be read (``safety/python_writes``, default
deny: a known reader, a comparison, a print, data); any other use is refused.
A path the code builds at runtime is not seen by the text; the install guard
in the snippet's process (``safety/install_guard``) refuses the write itself,
and a production install never runs code on the host.

``tests/test_install_edits_refused.py`` holds the doors, with the gate over
every writing tool and its negative controls.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterable
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = [
    "INSTALL_DOORS",
    "INSTALL_EDITS_KEY",
    "NOT_INSTALL_DOORS",
    "collected_install_refusal",
    "install_changes_approved",
    "install_edits_allowed",
    "install_refusal",
    "preflight_install_refusal",
    "pytest_isolation_args",
    "python_exec_install_refusal",
    "reached_install_refusal",
    "refuse_install_path",
    "refuse_reached_install",
    "refuse_workspace_folder",
    "with_git_ceiling",
    "workspace_folder_refusal",
]

#: The owner's switch: when True, Kazma's tools may change Kazma's own
#: install, each change on its own approval card in a chat. Off by default.
INSTALL_EDITS_KEY = "safety.install_edits_allowed"

#: Every tool that writes, deletes, moves or runs something on this machine
#: (its effect profile is ``write_fs`` or ``exec``, or ``store_registry.
#: TOOL_WRITES`` says its writes land in the workspace or on the host), and
#: how it refuses a change to Kazma's install. ``tests/test_install_edits_refused.py``
#: reads the registry and fails on such a tool that is in neither this map
#: nor :data:`NOT_INSTALL_DOORS`, and drives each door here at a planted
#: install.
INSTALL_DOORS: dict[str, str] = {
    "file_write": "the path policy's write mode (workspace/path_policy.check_path_access)",
    "file_append": "the path policy's write mode",
    "file_apply_patch": "the path policy's write mode",
    "file_apply_patch_set": "the path policy's write mode for every file; its test run has the "
                            "install guard and is held to the workspace "
                            "(install_guard_boot.guarded_pytest_command)",
    "file_delete": "the path policy's write mode",
    "file_restore": "the path policy's write mode for every file (FileCheckpointStore.plan): a "
                    "file in the install is left out of the restore",
    "format_code": "the path policy's write mode; ruff runs in the workspace, with no cache",
    "shell_exec": "safety/shell_paths: a program other than a plain reader may not name a value "
                  "in the install, create a file there, move a folder holding it, run in it, "
                  "or reach it by walking up (git, uv, pytest, ruff, mypy, npm); pytest and "
                  "mypy run with the install guard (safety/install_guard)",
    "python_exec": "on the host: a path in the install a snippet does more than read "
                   "(safety/python_writes), and at run time the install guard "
                   "(safety/install_guard); in its container or on E2B the read-only "
                   "workspace is the boundary",
    "run_unit_tests": "its test path in the install or holding it (collected_install_refusal); "
                      "pytest runs with the install guard and reads none of the install's "
                      "configuration or conftest (install_guard_boot.guarded_pytest_command)",
    "git_commit": "the repository git reaches from the workspace is the install's",
    "git_push": "the repository git reaches from the workspace is the install's",
    "git_pull": "the repository git reaches from the workspace is the install's",
    "git_merge": "the repository git reaches from the workspace is the install's",
    "git_checkout": "the repository git reaches from the workspace is the install's",
    "install_python_packages": "it installs into the environment Kazma runs on, which is the "
                               "install's own",
    "install_npm_packages": "the package npm reaches from the workspace is the install's",
    "download_image": "its folder (<workspace>/downloads/images) is install code",
    "x_download_media": "its folder (<workspace>/downloads/x) is install code",
    "read_url_to_file": "its save path (tools/read_url._safe_workspace_path) is install code",
    "crawl_site": "its saves (tools/read_url._safe_workspace_path) are install code",
    "run_research_pipeline": "its folder (<workspace>/research) is install code",
    "start_deep_research": "its folder (<workspace>/research) is install code",
}

#: Writing tools that never change a file in Kazma's install, with why. A
#: new writing tool goes in one map or the other.
_DATA_DIR = ("writes a new file under the data dir (documents' own folder, space_folder), "
             "never a path the model names")
NOT_INSTALL_DOORS: dict[str, str] = {
    "browser_eval_js": "runs a script in a web page, not on this machine's files",
    "computer_use": "drives a web page (the browser tools' own sandbox), not this machine's files",
    "browser_screenshot": "saves under data_dir()/images (space_folder), never a path the model names",
    "generate_image": "saves under data_dir()/images (space_folder), never a path the model names",
    "generate_ui_mockup": "calls generate_image: data_dir()/images",
    "generate_pdf": _DATA_DIR + "; its copy into a research run's folder is refused in the "
                    "install (tools/research_final_paper.keep_final_paper)",
    "generate_docx": _DATA_DIR + "; its copy into a research run's folder is refused in the "
                     "install (tools/research_final_paper.keep_final_paper)",
    "generate_xlsx": _DATA_DIR,
    "generate_markdown_doc": _DATA_DIR,
    "generate_pptx": _DATA_DIR,
    "convert_document": _DATA_DIR,
    "document_convert": _DATA_DIR,
    "document_redact": _DATA_DIR,
    "pdf_merge": _DATA_DIR,
    "pdf_split": _DATA_DIR,
    "pdf_fill_form": _DATA_DIR,
    "pdf_redact": _DATA_DIR,
}

#: The tools whose writes the path policy checks (they name no tool to it):
#: an approval counts for the path policy only when it was given for one of
#: these, or for an MCP tool, whose paths the MCP gate hands it.
_PATH_POLICY_DOORS = frozenset({
    "file_write", "file_append", "file_apply_patch", "file_apply_patch_set", "file_delete",
    "format_code",
})


def install_edits_allowed() -> bool:
    """Whether the owner allowed changes to Kazma's own install (the
    settings store; blocking: async callers use ``asyncio.to_thread``).
    A value that cannot be read is off."""
    from kazma_core.safety.deployment_policy import policy_read_failures

    try:
        from kazma_core.config_store import get_config_store

        return get_config_store().get(INSTALL_EDITS_KEY, False) is True
    except policy_read_failures():
        logger.warning("[install_edits] the switch could not be read; changes to the install "
                       "stay refused", exc_info=True)
        return False


def _card_approved_call(tool: str | None) -> bool:
    """Whether the call running now is one a human approved on its own card
    in a chat: the chat graph binds its approval to the one call it covers
    and the registry consumes it when that call starts
    (``safety/call_authority``); work the call starts elsewhere runs without
    it (``detached_context``). The approval must be for *tool*; with none
    named (the path policy), for one of :data:`_PATH_POLICY_DOORS` or an
    MCP tool. Read through ``call_authority.claimed_tool``, which claims
    nothing (SW-S01: the authority is bound and read in one place)."""
    from kazma_core.safety.call_authority import _hitl_approved_ctx, claimed_tool

    approved = claimed_tool(_hitl_approved_ctx)
    if approved is None:
        return False
    if tool is not None:
        return approved == tool
    return approved in _PATH_POLICY_DOORS or approved.startswith("mcp__")


def install_changes_approved(tool: str | None) -> bool:
    """Whether the call running now may change the install: the owner's
    switch is on and a human approved this very call of *tool* on its own
    chat card (:func:`install_refusal`'s rule; the install guard asks it for
    the process the call starts). Blocking (the settings store)."""
    return install_edits_allowed() and _card_approved_call(tool)


def _graph_ran_unasked(tool: str | None) -> bool:
    """Whether the call running now is one the chat graph ran without a card
    (its gate's authority, ``_graph_hitl_gate_ctx``, claimed for *tool*)."""
    from kazma_core.safety.call_authority import _graph_hitl_gate_ctx, claimed_tool

    ran = claimed_tool(_graph_hitl_gate_ctx)
    return ran is not None and (tool is None or ran == tool)


# ── the words ────────────────────────────────────────────────────────────


def _shown(path: Path) -> str:
    """*path* as the message names it: relative to the checkout (or the
    install root it is under)."""
    from kazma_core.store_registry import _under, install_checkout_root, install_root_of

    root = install_checkout_root()
    if root is None or not _under(path, root):
        root = install_root_of(path)
    if root is None:
        return str(path)
    try:
        rel = path.relative_to(root).as_posix()
    except ValueError:
        return str(path)
    return f"{rel or '.'} ({root})"


def _refusal(path: Path, door: str, *, runs: bool, why: str) -> str:
    """The refusal in English and in Arabic (a tool's answer does not know
    the person's language; the model answers in theirs). *why*: ``off`` (the
    default), ``unasked`` (the switch on, no approval of its own) or
    ``outside_chat`` (the switch on, a card no chat shows)."""
    shown = _shown(path)
    if why == "unasked":
        english = (
            f"{shown} is part of Kazma's own install. Changes to it are allowed only with "
            "the owner's approval on each one, given on its own card in a chat, and this call "
            "had none (a YOLO window, a standing grant, approvals off, or a tool that does "
            f"not ask), so {door} did not run. Nothing was changed."
        )
        arabic = (
            f"{shown} جزء من تثبيت كاظمه نفسها. لا يُسمح بتغييره إلا بموافقة المالك على كل "
            "تغيير، على بطاقته الخاصة في المحادثة، وهذا الاستدعاء لم يحصل عليها (نافذة YOLO "
            f"أو إذن دائم أو الموافقات معطّلة أو أداة لا تسأل)، فلم تعمل {door}. لم يتغيّر شيء."
        )
        return english + "\n" + arabic
    if why == "outside_chat":
        english = (
            f"{shown} is part of Kazma's own install. Changes to it are approved only on "
            "their own card in a chat; the swarm board, the IDE and kazma mcp cannot approve "
            f"them, so {door} did not run. Ask for the change in a chat. Nothing was changed."
        )
        arabic = (
            f"{shown} جزء من تثبيت كاظمه نفسها. لا تُقبل تغييراته إلا ببطاقة خاصة في المحادثة، "
            f"ولا تستطيع لوحة السرب أو بيئة التطوير أو kazma mcp قبولها، فلم تعمل {door}. اطلب "
            "التغيير في محادثة. لم يتغيّر شيء."
        )
        return english + "\n" + arabic
    if runs:
        english_head = f"{door} would work inside Kazma's own install ({shown}), which it may not change."
        arabic_head = f"كانت {door} ستعمل داخل تثبيت كاظمه نفسها ({shown})، ولا يجوز لها تغييره."
    else:
        english_head = f"{shown} is part of Kazma's own install; {door} may not change it."
        arabic_head = f"{shown} جزء من تثبيت كاظمه نفسها؛ لا يجوز لـ {door} تغييره."
    english = (
        f"{english_head} Kazma's running code changes only by a deploy from the developer's "
        "own checkout (a separate clone of the repository): make the change and run its "
        "tests there, then deploy it. Reading Kazma's code here is fine. Nothing was changed."
    )
    arabic = (
        f"{arabic_head} لا تتغيّر شيفرة كاظمه العاملة إلا بنشرٍ من نسخة المطوّر الخاصة "
        "(نسخة منفصلة من المستودع): أجرِ التغيير وشغّل اختباراته هناك ثم انشره. قراءة "
        "شيفرة كاظمه هنا مسموحة. لم يتغيّر شيء."
    )
    return english + "\n" + arabic


# ── the one check ────────────────────────────────────────────────────────


def install_refusal(
    path: str | Path, *, door: str, runs: bool = False, before_card: bool = False,
    chat: bool = True, tool: str | None = None,
) -> str | None:
    """Why *door* may not change *path* (or, with *runs*, work in that
    folder), or None when it is not the install's code.

    Off (the default): refused. On, asked *before_card*
    (``safety/call_preflight``) by the chat graph: the card that follows
    asks, and a call that skips it is refused by the tool. Asked by the tool
    registry (*chat* False: the swarm bus, the IDE, ``kazma mcp``), whose
    card is no chat's: refused, unless the chat graph already approved this
    very call. On, asked by the tool: refused unless this call carries a
    human's approval of its own for *tool* (:func:`_card_approved_call`).
    Blocking: it resolves the path and reads the settings store.
    """
    from kazma_core.store_registry import is_kazma_install_path

    if not is_kazma_install_path(path):
        return None
    try:
        target = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        target = Path(path)
    if not install_edits_allowed():
        return _refusal(target, door, runs=runs, why="off")
    if _card_approved_call(tool):
        # Its own chat card approved it: the tool, or the registry's own
        # pre-card question for a call the chat graph already asked about.
        return None
    if before_card:
        if not chat:
            # The registry asks for the chat graph's calls too; one the graph
            # ran without a card was not asked, any other is the bus's.
            why = "unasked" if _graph_ran_unasked(tool) else "outside_chat"
            return _refusal(target, door, runs=runs, why=why)
        return None  # the chat's card asks; a call that skips it is refused by the tool
    return _refusal(target, door, runs=runs, why="unasked")


def refuse_install_path(
    path: str | Path, *, door: str, runs: bool = False, tool: str | None = None,
) -> None:
    """Raise ``RefusedBeforeEffect`` when *door* may not change *path*
    (:func:`install_refusal`). Blocking."""
    refused = install_refusal(path, door=door, runs=runs, tool=tool)
    if refused:
        from kazma_core.agent.tool_refusal import RefusedBeforeEffect

        raise RefusedBeforeEffect(refused)


def workspace_folder_refusal(*parts: str, door: str, tool: str) -> str | None:
    """Why *door* may not save into the active workspace's folder *parts*
    (``downloads/images``, ``research``): that folder is the install's code.
    None otherwise, a workspace that is the install's folder included (its
    own folders there are the owner's). Blocking."""
    from kazma_core.safety.deployment_policy import policy_read_failures

    try:
        from kazma_core.workspace.binding import resolve_active_root

        folder = resolve_active_root().joinpath(*parts)
    except policy_read_failures():
        logger.debug("[install_edits] no workspace for %s", door, exc_info=True)
        return None  # the door's own workspace rule answers
    return install_refusal(folder, door=door, runs=True, tool=tool)


def refuse_workspace_folder(*parts: str, door: str, tool: str) -> None:
    """Raise ``RefusedBeforeEffect`` for :func:`workspace_folder_refusal`. Blocking."""
    refused = workspace_folder_refusal(*parts, door=door, tool=tool)
    if refused:
        from kazma_core.agent.tool_refusal import RefusedBeforeEffect

        raise RefusedBeforeEffect(refused)


def reached_install_refusal(
    program: str, start: str | Path, *, door: str, before_card: bool = False, chat: bool = True,
    tool: str | None = None,
) -> str | None:
    """Why *program*, started in *start*, may not run: *start* is the
    install's code, or what the program reaches by walking up from it is
    (``store_registry.install_reached_from``). None otherwise. Blocking."""
    from kazma_core.store_registry import install_reached_from

    for place in (start, install_reached_from(program, start)):
        if place is None:
            continue
        refused = install_refusal(place, door=door, runs=True, before_card=before_card,
                                  chat=chat, tool=tool)
        if refused:
            return refused
    return None


def refuse_reached_install(program: str, start: str | Path, *, door: str, tool: str) -> None:
    """Raise ``RefusedBeforeEffect`` for :func:`reached_install_refusal`. Blocking."""
    refused = reached_install_refusal(program, start, door=door, tool=tool)
    if refused:
        from kazma_core.agent.tool_refusal import RefusedBeforeEffect

        raise RefusedBeforeEffect(refused)


# ── programs that walk up ────────────────────────────────────────────────


def with_git_ceiling(env: dict[str, str]) -> dict[str, str]:
    """*env* with ``GIT_CEILING_DIRECTORIES`` holding the data dir when it
    lies inside the install's checkout: git started in the default workspace
    (``kazma-data/workspace``) then never climbs into the install's own
    repository. Kept beside any ceiling already set. Blocking (it resolves
    the folders)."""
    from kazma_core.store_registry import _under, install_checkout_root

    checkout = install_checkout_root()
    if checkout is None:
        return env
    try:
        from kazma_core.paths import data_dir

        data = data_dir(create=False).resolve()
    except (ImportError, OSError, RuntimeError, ValueError):
        return env
    if data == checkout or not _under(data, checkout):
        return env
    present = [part for part in (env.get("GIT_CEILING_DIRECTORIES") or "").split(os.pathsep) if part]
    if str(data) not in present:
        present.append(str(data))
    out = dict(env)
    out["GIT_CEILING_DIRECTORIES"] = os.pathsep.join(present)
    return out


def pytest_isolation_args(
    cwd: str | Path, tests: Iterable[str | Path] = (), *, scratch: str | Path,
) -> list[str]:
    """The options that keep a pytest run, started in *cwd* on *tests*, out
    of Kazma's install: no cache written, its root in *cwd*, none of the
    install's configuration read and none of its ``conftest.py`` loaded.

    pytest finds its configuration by walking up from the tests (the
    install's ``pyproject.toml`` from the default workspace, or from a
    workspace that is the install's folder): when what it would take is the
    install's (``store_registry.install_reached_from``), an empty one written
    into *scratch* (a folder of the caller's, outside every project) is
    given instead, so the install's ``addopts`` and plugins never apply. A
    project's own configuration is kept. ``--confcutdir`` sits below every
    install ``conftest.py`` above the tests (:func:`_conftest_args`).
    Blocking: it looks at the folders and may write into *scratch*."""
    from kazma_core.store_registry import install_reached_from

    folder = Path(cwd)
    anchor = _tests_anchor(folder, tests)
    args = ["-p", "no:cacheprovider", f"--rootdir={folder}", *_conftest_args(folder, anchor)]
    if install_reached_from("pytest", anchor) is not None:
        ini = Path(scratch) / "pytest.ini"
        ini.write_text("[pytest]\n", encoding="utf-8")
        args += ["-c", str(ini)]
    return args


def _tests_anchor(folder: Path, tests: Iterable[str | Path]) -> Path:
    """The folder pytest looks for its configuration from: the common folder
    of *tests* (a file's own folder), relative ones read in *folder*; else
    *folder*. Resolved. Blocking."""
    try:
        base = folder.resolve()
    except (OSError, RuntimeError, ValueError):
        return folder
    places: list[str] = []
    for test in tests:
        path = Path(test)
        try:
            path = (path if path.is_absolute() else base / path).resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        places.append(str(path if path.is_dir() else path.parent))
    if not places:
        return base
    try:
        return Path(os.path.commonpath(places))
    except ValueError:  # different drives
        return base


def _conftest_args(folder: Path, anchor: Path) -> list[str]:
    """``--confcutdir`` for a run in *folder* on tests under *anchor*: pytest
    loads the ``conftest.py`` of the anchor and of every folder above it that
    is not above the cut. The cut is *folder*, or, when a folder between it
    and the anchor holds an install ``conftest.py`` (a workspace that is the
    install's folder), the folder just below the deepest such one. When the
    anchor itself holds one and is not install code (tests at the install's
    folder), no conftest is loaded at all. Blocking."""
    from kazma_core.store_registry import _under, is_kazma_install_path

    try:
        base = folder.resolve()
    except (OSError, RuntimeError, ValueError):
        return [f"--confcutdir={folder}"]

    def installs(place: Path) -> bool:
        conftest = place / "conftest.py"
        return conftest.is_file() and is_kazma_install_path(conftest)

    loaded = [place for place in (anchor, *anchor.parents)
              if place == base or not _under(base, place)]
    cut: Path | str = folder
    above = [place for place in loaded[1:] if installs(place)]
    if above:
        deepest = above[0]
        cut = deepest / anchor.relative_to(deepest).parts[0]
    args = [f"--confcutdir={cut}"]
    if installs(anchor) and not is_kazma_install_path(anchor):
        args.append("--noconftest")
    return args


def collected_install_refusal(
    folder: str | Path, *, door: str, before_card: bool = False, chat: bool = True,
    tool: str | None = None,
) -> str | None:
    """Why a test run may not collect *folder*: it holds install code, whose
    tests and ``conftest.py`` it would import and run (``run_unit_tests`` on
    ``.`` in a workspace that is the install's folder). None otherwise.
    Blocking."""
    from kazma_core.store_registry import install_under

    try:
        place = Path(folder).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if not place.is_dir():
        return None
    inner = install_under(place)
    if inner is None:
        return None
    return install_refusal(inner, door=door, runs=True, before_card=before_card, chat=chat,
                           tool=tool)


# ── python_exec on the host ──────────────────────────────────────────────

#: Only for a snippet that does not parse (it cannot run, but the check does
#: not lean on that): one that writes a file -- ``open`` with a writing mode,
#: a method that writes, or a module that writes files -- has every quoted
#: path read as written.
_WRITES = re.compile(
    r"""\bopen\s*\([^)]{0,400}?['"][rbt]{0,2}[wax+]"""
    r"""|\b(?:codecs|zipfile|tarfile|gzip|bz2|lzma|logging|dbm|wave|aifc|sunau|shelve)\b"""
    r"""|\.(?:write_text|write_bytes|touch|unlink|mkdir|rmdir|rename|symlink_to|chmod|to_\w+"""
    r"""|save\w*|imsave|imwrite|tofile)\s*\(""",
)
_QUOTED = re.compile(r"""['"]([^'"\n]{1,400})['"]""")
#: A spelling of a path on this machine that cannot be mapped to a drive
#: (``safety/local_paths.UNMAPPED``): judged as possibly the install.
_UNMAPPED = object()


def _local_form(text: str) -> str | None:
    """The drive path a device or network spelling names on this machine
    (``safety/local_paths``: ``\\\\?\\C:``, a local volume, a share of this
    machine by any of its names or addresses), ``local_paths.REMOTE`` for
    another machine's share, ``local_paths.UNMAPPED`` for this machine's
    device or share that cannot be mapped, or None for a path that is
    neither. Blocking (the machine's names are read once)."""
    from kazma_core.safety.local_paths import local_form, machine_names

    return local_form(text, machine_names())


def _as_local_path(token: str, workspace: Path | None) -> Path | object | None:
    """The path on this machine *token* names (a relative one in
    *workspace*, where the snippet runs); :data:`_UNMAPPED` for a device or
    share of this machine that cannot be mapped to a drive; None for another
    machine's share, which is never resolved (resolving it would sign in to
    that host)."""
    from kazma_core.safety.local_paths import NOT_A_FILE, REMOTE, UNMAPPED
    from kazma_core.workspace.remote_paths import remote_path_reason

    text = token.strip()
    local = _local_form(text)
    if local == UNMAPPED:
        return _UNMAPPED
    if local in (REMOTE, NOT_A_FILE):
        return None
    if local is not None:
        text = local
    elif remote_path_reason(text):
        return None
    if not text:
        return None
    if text.startswith(("/", "\\", "~")) or text[1:2] == ":":
        return Path(text).expanduser()
    return workspace / text if workspace is not None else None


def _path_classifier(workspace: Path | None):
    """``classify(text)`` for ``safety/python_writes``: ``"code"`` when the
    path *text* spells (absolute, a device or local share spelling, ``~``, or
    relative to *workspace*) is install code or a device or share of this
    machine that cannot be mapped, ``"holds"`` when it is a folder that holds
    some, else None. Each spelling is resolved once."""
    from kazma_core.store_registry import install_under, is_kazma_install_path

    answers: dict[str, str | None] = {}

    def classify(text: str) -> str | None:
        if text in answers:
            return answers[text]
        answer = None
        if 0 < len(text) <= 1024 and "\n" not in text and "\x00" not in text:
            candidate = _as_local_path(text, workspace)
            if candidate is _UNMAPPED:
                answer = "code"
            elif isinstance(candidate, Path):
                if is_kazma_install_path(candidate):
                    answer = "code"
                elif install_under(candidate) is not None:
                    answer = "holds"
        answers[text] = answer
        return answer

    return classify


def _code_names_install_path(
    code: str, workspace: Path | None,
) -> tuple[Path | str, str] | None:
    """The first path in the install *code* does more than read (or, as its
    text, a device or share of this machine that cannot be mapped), and what
    it hands it to; None when it only reads them or names none
    (``safety/python_writes``: an install path may only reach a known
    reader). A snippet that does not parse (it cannot run) and writes has
    every quoted path read as written."""
    from kazma_core.safety.python_writes import install_path_use

    classify = _path_classifier(workspace)
    try:
        use = install_path_use(code or "", classify)
    except (SyntaxError, ValueError, RecursionError):
        if not _WRITES.search(code or ""):
            return None
        token = next((t for t in _QUOTED.findall(code or "") if classify(t) == "code"), None)
        if token is None:
            return None
        found, why = token, "a write in a snippet that does not parse"
    else:
        if use is None:
            return None
        found = use.path
        why = f"{use.use} (line {use.line})" if use.line else use.use
    candidate = _as_local_path(found, workspace)
    if candidate is _UNMAPPED:
        return found, why
    return (candidate, why) if isinstance(candidate, Path) else None


def _unmapped_refusal(spelled: str, use: str) -> str:
    """python_exec handed a device or share path of this machine that cannot
    be mapped to a drive: it may be Kazma's install, so only a read runs."""
    return (
        f"python_exec would hand {spelled} to {use}. It is a device or share path of this "
        "machine that Kazma cannot map to a drive, so it cannot tell whether it is Kazma's own "
        "install; only reading through it is allowed. Name the file by its drive path "
        "(C:\\...). Nothing was changed.\n"
        f"كانت python_exec ستمرّر {spelled} إلى {use}. هذا مسار جهاز أو مشاركة على هذا الحاسوب "
        "لا تستطيع كاظمه ربطه بمحرّك أقراص، فلا تعرف إن كان تثبيت كاظمه نفسها؛ لا يُسمح من خلاله "
        "إلا بالقراءة. سمِّ الملف بمسار محرّك الأقراص (C:\\...). لم يتغيّر شيء."
    )


def python_exec_install_refusal(
    code: str, *, before_card: bool = False, chat: bool = True,
) -> str | None:
    """Why ``python_exec`` may not run *code* on the host: a path in the
    install it does more than read (:func:`_code_names_install_path`), or a
    device or share of this machine it cannot map to a drive. None
    otherwise, a snippet that only reads included. Asked only where it runs
    on the host; a container or E2B is its own boundary. Blocking."""
    from kazma_core.safety.deployment_policy import policy_read_failures

    try:
        from kazma_core.workspace.binding import resolve_active_root

        workspace: Path | None = resolve_active_root()
    except policy_read_failures():
        logger.debug("[install_edits] no workspace for python_exec", exc_info=True)
        workspace = None
    found = _code_names_install_path(code, workspace)
    if found is None:
        return None
    named, use = found
    if not isinstance(named, Path):
        return _unmapped_refusal(named, use)
    refused = install_refusal(named, door="python_exec", before_card=before_card, chat=chat,
                              tool="python_exec")
    if refused is None:
        return None
    return refused + (
        f"\nThe snippet hands it to {use}; a path in the install may only be read "
        "(open(path), a reader such as read_csv, or file_read)."
        f"\nتُمرّر الشيفرة هذا المسار إلى {use}؛ ولا يُسمح بمسار داخل التثبيت إلا بقراءته "
        "(open(path) أو قارئ مثل read_csv أو file_read)."
    )


# ── before the card ──────────────────────────────────────────────────────

#: The argument of each file door that names the file it changes.
_PATH_ARGUMENTS = {
    "file_write": "path", "file_append": "path", "file_apply_patch": "path",
    "file_delete": "path", "format_code": "path", "run_unit_tests": "test_path",
}

#: Doors that run a program from the workspace, and the program whose walk
#: up decides what it reaches.
_WALKS_FROM_WORKSPACE = {
    "git_commit": "git", "git_push": "git", "git_pull": "git", "git_merge": "git",
    "git_checkout": "git", "install_npm_packages": "npm",
}

#: Doors that save into a folder of the workspace, and that folder.
_SAVES_IN_WORKSPACE = {
    "download_image": ("downloads", "images"), "x_download_media": ("downloads", "x"),
    "run_research_pipeline": ("research",), "start_deep_research": ("research",),
}


def preflight_install_refusal(name: str, arguments: object, *, chat: bool = True) -> str | None:
    """Why a call of *name* would be refused for changing Kazma's install,
    asked before its approval card (``safety/call_preflight``), or None: the
    owner is never asked to approve a change the tool refuses. *chat*: asked
    by the chat graph, whose card follows (False: the tool registry's, for
    the swarm bus, the IDE and ``kazma mcp``). ``shell_exec`` is asked
    through ``safety/shell_paths`` instead. Blocking."""
    import sys

    from kazma_core.safety.deployment_policy import policy_read_failures

    args = arguments if isinstance(arguments, dict) else {}
    if name == "python_exec":
        if not _python_exec_on_host():
            return None
        return python_exec_install_refusal(str(args.get("code") or ""), before_card=True, chat=chat)
    targets: list[tuple[Path, bool]] = []
    try:
        from kazma_core.workspace.binding import resolve_active_root, resolve_tool_path

        if name in _WALKS_FROM_WORKSPACE:
            refused = reached_install_refusal(_WALKS_FROM_WORKSPACE[name], resolve_active_root(),
                                              door=name, before_card=True, chat=chat, tool=name)
            if refused:
                return refused
        if name in _SAVES_IN_WORKSPACE:
            targets.append((resolve_active_root().joinpath(*_SAVES_IN_WORKSPACE[name]), True))
        if name == "install_python_packages":
            targets.append((Path(sys.prefix), True))
        named = [args.get(_PATH_ARGUMENTS[name])] if name in _PATH_ARGUMENTS else []
        if name == "file_apply_patch_set":
            named = [p.get("path") for p in (args.get("patches") or []) if isinstance(p, dict)]
        for value in named:
            if isinstance(value, str) and value.strip():
                try:
                    targets.append((resolve_tool_path(value), False))
                except (OSError, ValueError):
                    continue  # the tool says why the path is wrong
        if name == "run_unit_tests":
            for path, _works in list(targets):
                refused = collected_install_refusal(path, door=name, before_card=True, chat=chat,
                                                    tool=name)
                if refused:
                    return refused
    except policy_read_failures():
        logger.debug("[install_edits] no targets before the card for %s", name, exc_info=True)
        return None  # the tool asks again where it runs
    for path, works in targets:
        refused = install_refusal(path, door=name, runs=works, before_card=True, chat=chat,
                                  tool=name)
        if refused:
            return refused
    return None


def _python_exec_on_host() -> bool:
    """Whether ``python_exec`` would run the snippet on this machine: no E2B
    sandbox and no Docker jail (``tools/code_exec``). Blocking (it may probe
    Docker). Unknown is the host: the text check then runs."""
    from kazma_core.safety.deployment_policy import policy_read_failures

    try:
        from kazma_core.sandbox.e2b import e2b_enabled
        from kazma_core.tools.code_exec import use_docker_jail

        return not e2b_enabled() and not use_docker_jail()
    except policy_read_failures():
        logger.debug("[install_edits] could not tell where python_exec runs", exc_info=True)
        return True
