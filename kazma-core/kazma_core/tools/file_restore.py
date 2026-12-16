"""``file_restore``: put files back as a checkpoint holds them, once approved.

``file_apply_patch_set`` takes a checkpoint of its files before it changes
them, and the IDE's review puts a file, one change or all of them back. That
was written straight to disk: an API token that could not save a file without
the owner's approval could roll files back, or delete one, with none. A
restore is now a tool call like a save: one card for the whole restore.

The card lists what each file would become (``changes``), and the approval
holds for exactly that: a call without the list, or with one that is not what
the restore would do now, is refused -- before its card
(:func:`restore_refusal`, asked by ``safety/call_preflight``) and again when
it runs, in case a file changed while the card waited.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from kazma_core.agent.tool_refusal import RefusedBeforeEffect, effect_unknown

logger = logging.getLogger(__name__)

__all__ = ["file_restore", "planned_changes", "restore_refusal"]


def _plan(checkpoint_id: str, path: str, hunk_index: int) -> list[Any]:
    from kazma_core.ide.file_checkpoints import get_file_checkpoint_store

    return get_file_checkpoint_store().plan(
        str(checkpoint_id or "").strip(), str(path or "").strip(),
        None if hunk_index is None or int(hunk_index) < 0 else int(hunk_index))


def planned_changes(checkpoint_id: str, path: str = "", hunk_index: int = -1) -> list[str]:
    """What the restore would change now, one line per file; empty when every
    file is already as the checkpoint holds it. ValueError when it cannot be
    planned. Blocking."""
    return [step.said() for step in _plan(checkpoint_id, path, hunk_index) if step.changes]


def _refusal(now: list[str], changes: Any) -> str | None:
    if not now:
        return "Nothing to restore: every file Kazma may write is already as the checkpoint holds it."
    said = [str(c) for c in changes] if isinstance(changes, (list, tuple)) else []
    if said == now:
        return None
    first = ("The files changed since this restore was asked for; nothing was restored."
             if said else "A restore names what it changes.")
    return (f"{first} It would now do this; call file_restore again with exactly these lines in "
            "changes:\n" + "\n".join(now))


def restore_refusal(args: dict[str, Any]) -> str | None:
    """Why a ``file_restore`` call would be refused, before its card; None
    when the card may ask. Blocking."""
    from kazma_core.safety.deployment_policy import policy_read_failures

    try:
        now = planned_changes(str(args.get("checkpoint_id") or ""), str(args.get("path") or ""),
                              args.get("hunk_index", -1))
    except (ValueError, TypeError) as exc:
        return str(exc)
    except policy_read_failures():
        logger.debug("[file_restore] no plan before the card", exc_info=True)
        return None  # the tool plans again where it runs
    return _refusal(now, args.get("changes"))


async def file_restore(
    checkpoint_id: str, path: str = "", hunk_index: int = -1, changes: list[str] | None = None,
) -> str:
    """Put the checkpoint's files back (see the module)."""
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.errors import described_error
    from kazma_core.ide.file_checkpoints import StaleRestore, get_file_checkpoint_store

    try:
        steps = [s for s in await asyncio.to_thread(_plan, checkpoint_id, path, hunk_index) if s.changes]
    except (ValueError, TypeError) as exc:
        raise RefusedBeforeEffect(f"Error: {exc}") from exc
    refused = _refusal([s.said() for s in steps], changes)
    if refused:
        raise RefusedBeforeEffect(f"Error: {refused}")
    try:
        await asyncio.to_thread(get_file_checkpoint_store().apply, steps)
    except StaleRestore as exc:
        raise RefusedBeforeEffect(f"Error: {exc}; nothing was restored.") from exc
    except OSError as exc:
        return effect_unknown("Error: " + described_error(
            "The restore stopped part way; read the files before changing anything else", exc))

    def index() -> None:
        from kazma_core.code_index.indexer import notify_file_changed

        for step in steps:
            notify_file_changed(step.path)

    try:
        await asyncio.to_thread(index)
    except store_errors():  # the files are restored; the index catches up on its own
        logger.debug("[file_restore] the code index was not told", exc_info=True)
    return f"Restored from checkpoint {checkpoint_id}:\n" + "\n".join(s.said() for s in steps)
