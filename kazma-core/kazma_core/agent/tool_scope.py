"""Workspace / skill-dir path guards (extracted from tool_registry)."""

from __future__ import annotations

import asyncio
from pathlib import Path

def _is_under_agent_skill_dir(resolved_p: Path) -> bool:
    """True if path is inside a known Agent Skills install/scan directory.

    Allows progressive disclosure (tier 3) — agents can ``file_read``
    scripts/references/assets under installed skills without opening the
    whole filesystem. Write/delete ops must still reject these paths.

    Private to this module: :func:`_workspace_scope_error` is the one rule
    that asks it, after the store check and the sandboxed-space check.
    ``file_read`` kept a second copy without the space check, and a
    sandboxed member read the machine's skill folders (2026-12);
    ``tests/test_skill_folder_reads.py`` fails on a caller elsewhere.
    """
    try:
        from kazma_core.agent_skills.discovery import skill_base_dirs

        for _scope, base in skill_base_dirs():
            if not base.is_dir():
                continue
            try:
                resolved_p.relative_to(base.resolve())
                return True
            except ValueError:
                continue
    except Exception:
        pass
    return False


def _in_sandboxed_space() -> bool:
    """A sandboxed space reads its own folder only (Spaces S1-19): the skill
    folders are in the machine's home. Unknown counts as sandboxed."""
    from kazma_core.spaces.files import SpaceKindUnknown, in_sandboxed_space

    try:
        return in_sandboxed_space()
    except SpaceKindUnknown:  # fail closed: no skill-folder read
        return True


def _workspace_scope_error(p: Path, path: str, op: str) -> str | None:
    """Return a safety error string if *p* is outside workspace/grants.

    Returns ``None`` when the path is allowed.  Denies by default when
    the workspace module cannot be imported (fail-closed) so a broken
    install never silently opens the whole filesystem.

    Read-like ops (``reads``, ``listings``, ``searches``) may also access
    Agent Skills directories so skill resources load on demand.

    External paths may be allowed via durable extra roots or session path
    grants (see ``workspace.path_policy`` / ``request_path_access``).
    """
    try:
        from kazma_core.workspace.path_policy import check_path_access, denied_message
    except (ImportError, OSError):
        return f"Safety: workspace module unavailable — {op} denied. Path: {path}"

    resolved_p = p.expanduser().resolve()
    # Writes/deletions need write mode; listings/searches/reads need read.
    mode = "write" if op in ("writes", "deletions", "write") else "read"
    access = check_path_access(resolved_p, mode)
    if access.allowed:
        return None
    # A Kazma store or secret file is refused wherever it sits, a skill
    # folder included (the skill folders are in the home, beside .kazma).
    if (
        access.via != "store"
        and not _in_sandboxed_space()
        and op in ("reads", "listings", "searches")
        and _is_under_agent_skill_dir(resolved_p)
    ):
        return None
    return denied_message(path, mode, result=access)  # type: ignore[arg-type]


async def resolve_in_scope(path: str, op: str) -> tuple[Path, str | None]:
    """``(resolved path, refusal or None)`` for a file tool, in a worker thread.

    The workspace lookup and the access check behind ``_workspace_scope_error``
    read stores; the async file tools ran both on the event loop until
    2026-10-02. The thread carries the turn's context (``asyncio.to_thread``).
    """
    from kazma_core.workspace.binding import resolve_tool_path

    def _run() -> tuple[Path, str | None]:
        resolved = resolve_tool_path(path)
        return resolved, _workspace_scope_error(resolved, path, op)

    return await asyncio.to_thread(_run)
