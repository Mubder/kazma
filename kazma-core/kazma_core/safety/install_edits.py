"""Kazma's tools never change Kazma's own install, unless the owner says so.

Live 2026-12-01, twice in one turn: asked to book a schedule, the agent found
a real bug and fixed it by editing ``safety/commitment/relative_time.py`` and
then ``authorize.py`` inside its own running install, added a test file
beside them and ran pytest there. A modified install tree stops every deploy
(``scripts/deploy_live.py`` refuses modified tracked files), and the two
folders the test run left (``.pytest_cache``, ``.pytest_tmp_run_skills_tests``),
readable only by its sandbox, broke the deploy's image build until the owner
took ownership as administrator.

Now every door that writes, deletes, moves or runs things asks
:func:`install_refusal` of the paths it would change and the folder it would
run in, before it acts: the path policy's write mode (the file tools, the
IDE's saves, the document and download tools, MCP file tools), ``shell_exec``
(``safety/shell_paths``: a program other than a plain reader in the install,
or a value it may write there), ``python_exec``, the git tools that change a
tree or a history, the test runner, the formatter and the package
installers. Where a path is in the install is one answer:
``store_registry.is_kazma_install_path`` (section 35: one copy), beside
``is_kazma_store``. Reading the install's code stays open.

**The switch** (:data:`INSTALL_EDITS_KEY`, off by default): a ``safety.`` key,
so ``config_save`` may never write it (``safety/protected_config``), and the
Settings routes that do are the admin's. With it on, a change to the install
still runs only for a call a human approved on its own card: the graph binds
that approval to the one call it covers (``safety/call_authority``), so a
call that ran without a card -- a YOLO window, a standing grant, approvals
off, a tool that never asks -- is refused, never let through silently.
Before the card (``safety/call_preflight``) the switch on means "let the
card ask".

The refusal says where such work belongs -- the developer's own checkout --
in English and Arabic. ``tests/test_install_edits_refused.py`` holds the
doors, with the gate over every writing tool and its negative control.
"""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = [
    "INSTALL_DOORS",
    "INSTALL_EDITS_KEY",
    "NOT_INSTALL_DOORS",
    "install_edits_allowed",
    "install_refusal",
    "preflight_install_refusal",
    "python_exec_install_refusal",
    "refuse_install_path",
    "refuse_workspace_in_install",
    "workspace_install_refusal",
]

#: The owner's switch: when True, Kazma's tools may change Kazma's own
#: install, each change on its own approval card. Off by default.
INSTALL_EDITS_KEY = "safety.install_edits_allowed"

#: Every tool that writes, deletes, moves or runs something on this machine
#: (its effect profile is ``write_fs`` or ``exec``, or ``store_registry.
#: TOOL_WRITES`` says its writes land in the workspace or on the host), and
#: how it refuses a change to Kazma's install. ``tests/test_install_edits_refused.py``
#: reads the registry and fails on such a tool that is in neither this map
#: nor :data:`NOT_INSTALL_DOORS`, and drives each door here with a planted
#: install.
INSTALL_DOORS: dict[str, str] = {
    "file_write": "the path policy's write mode (workspace/path_policy.check_path_access)",
    "file_append": "the path policy's write mode",
    "file_apply_patch": "the path policy's write mode",
    "file_apply_patch_set": "the path policy's write mode, for every file of the set",
    "file_delete": "the path policy's write mode",
    "format_code": "the path policy's write mode (agent/tool_scope, op 'writes')",
    "shell_exec": "safety/shell_paths.path_refusal: a program other than a plain reader run in "
                  "the install, a value it may write there, a folder it moves that holds it",
    "python_exec": "tools/code_exec: its working folder in the install, or its code naming a "
                   "path there",
    "run_unit_tests": "the test runner's working folder or test path in the install",
    "git_commit": "the git tools' repository (the workspace) in the install",
    "git_push": "the git tools' repository (the workspace) in the install",
    "git_pull": "the git tools' repository (the workspace) in the install",
    "git_merge": "the git tools' repository (the workspace) in the install",
    "git_checkout": "the git tools' repository (the workspace) in the install",
    "install_python_packages": "it installs into the environment Kazma runs on, which is the "
                               "install's own",
    "install_npm_packages": "its working folder (the workspace) in the install",
    "download_image": "it saves in <workspace>/downloads/images: a workspace in the install",
    "x_download_media": "it saves in <workspace>/downloads/x: a workspace in the install",
    "read_url_to_file": "its save path (tools/read_url._extract_path_refusal) in the install",
    "crawl_site": "its saves (tools/read_url._extract_path_refusal) in the install",
    "run_research_pipeline": "it writes under <workspace>/research: a workspace in the install",
    "start_deep_research": "it runs the pipeline under <workspace>/research: a workspace in the "
                           "install",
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
    "generate_pdf": _DATA_DIR + "; its copy into a research run's folder asks first "
                    "(tools/research_final_paper.keep_final_paper)",
    "generate_docx": _DATA_DIR + "; its copy into a research run's folder asks first "
                     "(tools/research_final_paper.keep_final_paper)",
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


def _card_approved_call() -> bool:
    """Whether the call running now is one a human approved on its own card.

    The graph binds its approval to the one call it covers and the registry
    consumes it when that call starts (``safety/call_authority``); the
    consumed authority stays in the context for the call's own work, and work
    the call starts elsewhere runs without it (``detached_context``)."""
    from kazma_core.safety.call_authority import CallAuthority, _hitl_approved_ctx

    auth = _hitl_approved_ctx.get()
    return isinstance(auth, CallAuthority) and auth.consumed


def _shown(path: Path) -> str:
    """*path* as the message names it: relative to its install root."""
    from kazma_core.store_registry import install_root_of

    root = install_root_of(path)
    if root is None:
        return str(path)
    try:
        rel = path.resolve().relative_to(root).as_posix()
    except (OSError, ValueError):
        return str(path)
    return f"{rel or '.'} ({root})"


def _workspace_note() -> tuple[str, str]:
    """A sentence for when the active workspace itself is in the install."""
    from kazma_core.safety.deployment_policy import policy_read_failures
    from kazma_core.store_registry import is_kazma_install_path

    try:
        from kazma_core.workspace.binding import resolve_active_root

        workspace = resolve_active_root()
    except policy_read_failures():
        logger.debug("[install_edits] no active workspace to name", exc_info=True)
        return "", ""
    if not is_kazma_install_path(workspace):
        return "", ""
    return (
        " The active workspace is Kazma's install folder: switch to a project folder "
        "(Workspace, then Switch) to work on files.",
        " مساحة العمل الحالية هي مجلد تثبيت Kazma: انتقل إلى مجلد مشروع "
        "(مساحة العمل ثم تبديل) للعمل على الملفات.",
    )


def _refusal(path: Path, door: str, *, runs: bool, unasked: bool) -> str:
    """The refusal in English and in Arabic (a tool's answer does not know
    the person's language; the model answers in theirs)."""
    shown = _shown(path)
    if unasked:
        english = (
            f"{shown} is inside Kazma's own install. Changes to it are allowed only "
            "with the owner's approval on each one, and this call ran without an "
            "approval card (a YOLO window, a standing grant, approvals off, or a tool "
            f"that does not ask), so {door} did not run. Nothing was changed."
        )
        arabic = (
            f"{shown} داخل تثبيت Kazma نفسه. لا يُسمح بتغييره إلا بموافقة المالك على كل "
            "تغيير، وهذا الاستدعاء جرى دون بطاقة موافقة (نافذة YOLO أو إذن دائم أو "
            f"الموافقات معطّلة أو أداة لا تسأل)، فلم تعمل {door}. لم يتغيّر شيء."
        )
        return english + "\n" + arabic
    if runs:
        english_head = f"{door} would work inside Kazma's own install ({shown}), which it may not change."
        arabic_head = f"كانت {door} ستعمل داخل تثبيت Kazma نفسه ({shown})، ولا يجوز لها تغييره."
    else:
        english_head = f"{shown} is inside Kazma's own install; {door} may not change it."
        arabic_head = f"{shown} داخل تثبيت Kazma نفسه؛ لا يجوز لـ {door} تغييره."
    note_en, note_ar = _workspace_note()
    english = (
        f"{english_head} Kazma's running code changes only by a deploy from the developer's "
        "own checkout (a separate clone of the repository): make the change and run its "
        "tests there, then deploy it. Reading Kazma's code here is fine. Nothing was "
        f"changed.{note_en}"
    )
    arabic = (
        f"{arabic_head} لا تتغيّر شيفرة Kazma العاملة إلا بنشرٍ من نسخة المطوّر الخاصة "
        "(نسخة منفصلة من المستودع): أجرِ التغيير وشغّل اختباراته هناك ثم انشره. قراءة "
        f"شيفرة Kazma هنا مسموحة. لم يتغيّر شيء.{note_ar}"
    )
    return english + "\n" + arabic


def _will_ask(tool: str) -> bool:
    """Whether a call of *tool* gets an approval card now: the one rule of
    the chat graph (``hitl.approval_need``: YOLO, grants and approvals off
    skip it). A rule that cannot be read is no card."""
    from kazma_core.safety.deployment_policy import policy_read_failures

    try:
        from kazma_core.safety.hitl import approval_need, get_hitl_config

        return bool(approval_need(tool, get_hitl_config())[0])
    except policy_read_failures():
        logger.warning("[install_edits] could not tell whether %s asks; treated as not asking",
                       tool, exc_info=True)
        return False


def install_refusal(
    path: str | Path, *, door: str, runs: bool = False, before_card: bool = False,
    tool: str | None = None,
) -> str | None:
    """Why *door* may not change *path* (or, with *runs*, work in that
    folder), or None when it is not in Kazma's install.

    Off (the default): refused. On: refused unless this call carries a
    human's approval on its own card (:func:`_card_approved_call`). Asked
    *before_card* (``safety/call_preflight``) for *tool*, the switch on lets
    the card ask, and refuses now when no card would be shown (a YOLO
    window, a grant, approvals off, a tool that never asks). Blocking: it
    resolves the path and reads the settings store.
    """
    from kazma_core.store_registry import is_kazma_install_path

    if not is_kazma_install_path(path):
        return None
    try:
        target = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        target = Path(path)
    if not install_edits_allowed():
        return _refusal(target, door, runs=runs, unasked=False)
    if before_card:
        if tool is None or _will_ask(tool):
            return None
    elif _card_approved_call():
        return None
    return _refusal(target, door, runs=runs, unasked=True)


def refuse_install_path(path: str | Path, *, door: str, runs: bool = False) -> None:
    """Raise ``RefusedBeforeEffect`` when *door* may not change *path*
    (:func:`install_refusal`). Blocking."""
    refused = install_refusal(path, door=door, runs=runs)
    if refused:
        from kazma_core.agent.tool_refusal import RefusedBeforeEffect

        raise RefusedBeforeEffect(refused)


def workspace_install_refusal(
    *, door: str, before_card: bool = False, tool: str | None = None,
) -> str | None:
    """Why *door*, which works in the active workspace, may not work there
    (:func:`install_refusal` of the workspace), or None. Blocking."""
    from kazma_core.safety.deployment_policy import policy_read_failures

    try:
        from kazma_core.workspace.binding import resolve_active_root

        workspace = resolve_active_root()
    except policy_read_failures():
        logger.debug("[install_edits] no active workspace", exc_info=True)
        return None  # the door's own workspace rule answers
    return install_refusal(workspace, door=door, runs=True, before_card=before_card, tool=tool)


def refuse_workspace_in_install(*, door: str) -> None:
    """Raise ``RefusedBeforeEffect`` when *door* would run in an active
    workspace inside Kazma's install. Blocking."""
    refused = workspace_install_refusal(door=door)
    if refused:
        from kazma_core.agent.tool_refusal import RefusedBeforeEffect

        raise RefusedBeforeEffect(refused)


def python_exec_install_refusal(code: str, *, before_card: bool = False) -> str | None:
    """Why ``python_exec`` may not run *code*: it runs in a workspace inside
    Kazma's install, or names a path there (:func:`_code_names_install_path`).
    None otherwise. Blocking."""
    tool = "python_exec" if before_card else None
    refused = workspace_install_refusal(door="python_exec", before_card=before_card, tool=tool)
    if refused:
        return refused
    named = _code_names_install_path(code)
    if named is None:
        return None
    return install_refusal(named, door="python_exec", before_card=before_card, tool=tool)


#: The argument of each file door that names the file it changes.
_PATH_ARGUMENTS = {
    "file_write": "path", "file_append": "path", "file_apply_patch": "path",
    "file_delete": "path", "format_code": "path", "run_unit_tests": "test_path",
}

#: The doors that work in the active workspace whatever they are given.
_WORKSPACE_DOORS = frozenset({
    "run_unit_tests", "git_commit", "git_push", "git_pull", "git_merge", "git_checkout",
    "install_npm_packages", "install_python_packages", "download_image", "x_download_media",
    "run_research_pipeline", "start_deep_research",
})


def _call_targets(name: str, args: dict) -> list[tuple[Path, bool]]:
    """``(path, works there)`` for each place a call of *name* would change."""
    import sys

    from kazma_core.workspace.binding import resolve_active_root, resolve_tool_path

    out: list[tuple[Path, bool]] = []
    if name in _WORKSPACE_DOORS:
        out.append((resolve_active_root(), True))
    if name == "install_python_packages":
        out.append((Path(sys.prefix), True))
    named = [args.get(_PATH_ARGUMENTS[name])] if name in _PATH_ARGUMENTS else []
    if name == "file_apply_patch_set":
        named = [p.get("path") for p in (args.get("patches") or []) if isinstance(p, dict)]
    for value in named:
        if isinstance(value, str) and value.strip():
            try:
                out.append((resolve_tool_path(value), False))
            except (OSError, ValueError):
                continue  # the tool says why the path is wrong
    return out


def preflight_install_refusal(name: str, arguments: object) -> str | None:
    """Why a call of *name* would be refused for changing Kazma's install,
    asked before its approval card (``safety/call_preflight``), or None:
    the owner is never asked to approve a change the tool would refuse.
    ``shell_exec`` is asked through ``safety/shell_paths`` instead. Blocking."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "python_exec":
        return python_exec_install_refusal(str(args.get("code") or ""), before_card=True)
    from kazma_core.safety.deployment_policy import policy_read_failures

    try:
        targets = _call_targets(name, args)
    except policy_read_failures():
        logger.debug("[install_edits] no targets before the card for %s", name, exc_info=True)
        return None  # the tool asks again where it runs
    for path, works in targets:
        refused = install_refusal(path, door=name, runs=works, before_card=True, tool=name)
        if refused:
            return refused
    return None


def _code_names_install_path(code: str) -> str | None:
    """The first quoted absolute path in *code* that is inside Kazma's
    install, or None. A snippet may write any file it names, and which call
    writes cannot be told from the text. A path the code builds at runtime
    is not seen here; the working-folder rule and the container's read-only
    workspace remain."""
    import re

    from kazma_core.store_registry import is_kazma_install_path
    from kazma_core.workspace.remote_paths import remote_path_reason

    for token in re.findall(r"""['"]([^'"\n]{2,400})['"]""", code or ""):
        text = token.strip()
        absolute = text.startswith(("/", "\\", "~")) or (len(text) > 2 and text[1] == ":")
        if not absolute or remote_path_reason(text):
            continue
        if is_kazma_install_path(Path(text).expanduser()):
            return text
    return None
