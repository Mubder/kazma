"""Workspace binding — process pin, resolution ladder, and change bus.

Invariants (see plan / AGENTS.md §10A):

1. **One ladder** — :func:`resolve_active_root` is the only resolver.
2. **Switch Repo / clone** go through WorkspaceStore activation, which
   pins tools and fires :func:`notify_root_changed` so MCP can rebind.
3. No second ladders in UI/MCP config.

Precedence (high → low)::

    workspace_scope → active WorkspaceStore → process pin
    → KAZMA_WORKSPACE env → default sandbox under project data_dir
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

__all__ = [
    "configure_workspace",
    "default_sandbox_root",
    "get_bound_mcp_root",
    "notify_root_changed",
    "resolve_active_root",
    "resolve_tool_path",
    "set_bound_mcp_root",
    "subscribe_root_changed",
    "unsubscribe_root_changed",
]

logger = logging.getLogger(__name__)

# ── Process pin (boot / tests / activate side-effect) ───────────────────

_WORKSPACE_ROOT: Path | None = None
_ALLOW_ABSOLUTE: bool = False

# ── Change bus ──────────────────────────────────────────────────────────

RootChangedCallback = Callable[[Path, str], Any]
_subscribers: list[RootChangedCallback] = []
_sub_lock = threading.Lock()

# Last MCP-bound root (observability / health; set by MCP rebind layer)
_bound_mcp_root: Path | None = None
_bound_mcp_lock = threading.Lock()


def default_sandbox_root() -> Path:
    """Last-resort default coding sandbox under project data dir.

    Prefer ``paths.data_dir()/workspace`` so default native tools and a
    workspace-bound MCP filesystem share the same empty sandbox on first
    boot — not the monorepo CWD.

    No CWD fallback: ``data_dir()`` fails only when the data dir cannot be
    created, and ``Path.cwd() / "kazma-data" / "workspace"`` then handed the
    agent a sandbox that depended on where the process was started.
    """
    from kazma_core.paths import data_dir

    root = data_dir() / "workspace"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def configure_workspace(workspace: str | None = None, allow_absolute: bool = False) -> None:
    """Configure the process workspace pin and absolute-path policy.

    Args:
        workspace: Path to agent workspace. ``None`` clears the pin.
        allow_absolute: If True, absolute paths outside workspace are allowed
            by file tools that honor this flag.
    """
    global _WORKSPACE_ROOT, _ALLOW_ABSOLUTE
    _WORKSPACE_ROOT = Path(workspace).expanduser().resolve() if workspace else None
    _ALLOW_ABSOLUTE = allow_absolute


def allow_absolute_paths() -> bool:
    """Whether file tools may accept absolute paths outside the workspace."""
    return _ALLOW_ABSOLUTE


def get_process_pin() -> Path | None:
    """Test inspection of the process pin. Product callers use resolve_active_root()."""
    return _WORKSPACE_ROOT


def resolve_active_root() -> Path:
    """Resolve the active coding workspace root (single SoT ladder).

    Precedence:
      0. The bound space's own folder, when Spaces is enforced and the
         space is a sandboxed one (``spaces.files``).
      1. Per-task ``workspace_scope`` (swarm concurrent multi-repo).
      2. The bound space's active WorkspaceStore row (Switch Repo / clone —
         user intent); a host space other than the owner's with none works
         in its own folder (Spaces S1-34).
      3. Process pin from :func:`configure_workspace`.
      4. ``KAZMA_WORKSPACE`` env.
      5. :func:`default_sandbox_root`.
    """
    global _WORKSPACE_ROOT

    # 0. A sandboxed space works in its own folder and nowhere else (Spaces
    #    S1-19): no per-task scope, active row, pin or variable moves it.
    #    A kind that cannot be read raises -- never the machine's workspace.
    from kazma_core.spaces.files import sandboxed_files_root

    space_root = sandboxed_files_root()
    if space_root is not None:
        return space_root

    # 1. Per-task scope: a swarm task's workspace row, an approval resume's
    #    root. In a host space other than the owner's it is checked as the
    #    space's project folder is (the S2-12 review, finding 10): another
    #    space's row, or a folder that now leads into Kazma's, is refused.
    scoped: Path | None = None
    try:
        from kazma_core.ide.workspace_scope import resolve_workspace_root

        scoped = resolve_workspace_root()
    except Exception:
        scoped = None
    if scoped is not None:
        from kazma_core.spaces.files import host_space_root

        if host_space_root() is not None:
            from kazma_core.spaces import project_folder
            from kazma_core.spaces.scope import require_space_id

            project_folder.check_at_use(scoped, space_id=require_space_id())
        return scoped

    # 2. Active WorkspaceStore -- the bound space's own (Spaces S1-34). Only
    #    the owner's space (the machine's workspace) sets the process pin.
    from kazma_core.spaces.files import host_space_root

    own_root = host_space_root()
    active_path: Path | None = None
    try:
        from kazma_core.stores import get_workspace_store

        active = get_workspace_store().get_active_workspace()
        if active and active.get("root_path"):
            active_path = Path(active["root_path"]).expanduser().resolve()
    except Exception:
        active_path = None
    if active_path is not None:
        if own_root is not None:
            # A shared space's project folder is checked again every time it
            # is used (Spaces S2-12): a folder that became a junction into
            # Kazma's data after the space was made is refused here, before
            # anything reads or writes through it. Never swallowed.
            from kazma_core.spaces import project_folder
            from kazma_core.spaces.scope import require_space_id

            project_folder.check_at_use(active_path, space_id=require_space_id())
        elif _WORKSPACE_ROOT is None or _WORKSPACE_ROOT.resolve() != active_path:
            _WORKSPACE_ROOT = active_path
        return active_path
    # 2b. A host space other than the owner's with no workspace of its own
    #     works in its own folder, never the machine's (pin, variable, sandbox).
    if own_root is not None:
        return own_root

    # 3. Process pin
    if _WORKSPACE_ROOT is not None:
        return _WORKSPACE_ROOT

    # 4. Env
    env_ws = os.environ.get("KAZMA_WORKSPACE", "").strip()
    if env_ws:
        root = Path(env_ws).expanduser().resolve()
        logger.warning(
            "[SECURITY] resolve_active_root: using KAZMA_WORKSPACE env (%s) — "
            "no active WorkspaceStore row or process pin; workspace may be "
            "broader than intended after a restart.",
            root,
        )
        return root

    # 5. Default sandbox
    root = default_sandbox_root()
    logger.warning(
        "[SECURITY] resolve_active_root: using default sandbox (%s) — "
        "no WorkspaceStore, process pin, or KAZMA_WORKSPACE env; workspace "
        "may be broader than intended after a restart.",
        root,
    )
    return root


def resolve_tool_path(path: str | os.PathLike[str], *, root: Path | None = None) -> Path:
    """Where a path an agent tool was given points.

    Absolute (after ``~`` expansion): itself. Relative: under the active
    workspace root (or *root*, when the caller already resolved it) -- the
    directory ``shell_exec`` runs in and the root the prompt names -- never
    the server process's working directory. Every file tool resolved against
    the process CWD, so ``file_read("README.md")`` after a Switch Repo read
    the Kazma install's README (or was refused as outside the workspace)
    while ``shell_exec("cat README.md")`` read the repo's. It only looked
    right while the workspace WAS the install folder, as it is on the live
    install. ``tests/test_tool_paths.py`` gates every tool that takes a path.

    Access policy is the caller's job: this says where the path points, not
    whether a tool may touch it. One exception, made on the text before
    ``resolve()``: a network or device path (``\\\\host\\share``) is refused
    with ``RefusedBeforeEffect``, because resolving it already connects to
    that host (``workspace.remote_paths``, 2026-11-10 audit). So is a
    drive-relative path, given or answered by ``resolve()`` (2026-11-25): it
    means another file to whoever opens it than to whoever checked it.
    """
    found = tool_path_or_reason(path, root=root)
    if isinstance(found, Path):
        return found
    # Imported here: the agent package's __init__ builds the graph, and
    # this module is imported long before it.
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect

    raise RefusedBeforeEffect(found)


def tool_path_or_reason(path: str | os.PathLike[str], *, root: Path | None = None) -> Path | str:
    """:func:`resolve_tool_path`, answering why the path is refused instead of
    raising it (``path_policy.check_path_access`` answers a denial)."""
    from kazma_core.workspace.remote_paths import drive_relative_reason, remote_path_reason

    reason = remote_path_reason(path)
    p = Path(path).expanduser()
    if reason is None:
        reason = remote_path_reason(p) or drive_relative_reason(p)
    if reason is not None:
        return reason
    if not p.is_absolute():
        p = (root if root is not None else resolve_active_root()) / p
    p = p.resolve()
    if p.is_absolute():
        return p
    # Windows answers a drive-relative path for a part it cannot hold;
    # whoever opens that opens it in the server's current folder.
    return f"'{path}' is not a path this computer can hold."


def subscribe_root_changed(callback: RootChangedCallback) -> None:
    """Register a listener for workspace root changes (sync or async)."""
    with _sub_lock:
        if callback not in _subscribers:
            _subscribers.append(callback)


def unsubscribe_root_changed(callback: RootChangedCallback) -> None:
    """Remove a previously registered root-change listener."""
    with _sub_lock:
        try:
            _subscribers.remove(callback)
        except ValueError:
            pass


def notify_root_changed(root: str | Path, *, reason: str = "switch") -> None:
    """Pin tools to *root* and notify all subscribers (e.g. MCP rebind).

    Safe to call from WorkspaceStore activation. Exceptions in subscribers
    are logged and do not roll back the pin.
    """
    path = Path(root).expanduser().resolve()
    configure_workspace(workspace=str(path))
    logger.info("[WorkspaceBinding] root=%s reason=%s", path, reason)

    with _sub_lock:
        subs = list(_subscribers)

    for cb in subs:
        try:
            result = cb(path, reason)
            # Fire-and-forget coroutine if subscriber is async
            if hasattr(result, "__await__"):
                try:
                    from kazma_core.background import spawn_background

                    spawn_background(result, name="workspace-binding-notify")  # type: ignore[arg-type]
                except RuntimeError:
                    # No running loop — sync contexts cannot await; log once.
                    logger.debug(
                        "[WorkspaceBinding] async subscriber skipped (no event loop): %s",
                        getattr(cb, "__name__", cb),
                    )
        except Exception as exc:
            logger.warning(
                "[WorkspaceBinding] subscriber %s failed: %s",
                getattr(cb, "__name__", cb),
                exc,
            )


def set_bound_mcp_root(root: Path | None) -> None:
    """Record the root currently bound into workspace-scoped MCP servers."""
    global _bound_mcp_root
    with _bound_mcp_lock:
        _bound_mcp_root = root.resolve() if root is not None else None


def get_bound_mcp_root() -> Path | None:
    """Return the last MCP-bound workspace root (for health/UI)."""
    with _bound_mcp_lock:
        return _bound_mcp_root
