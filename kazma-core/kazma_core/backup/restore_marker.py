"""A restore's note to the restored install's next start.

``backup.restore.restore_files`` rebuilds an install from a backup into a new
folder, and ``kazma restore postgres`` lays out the database as it was at a
time. What either brings back is as it was then, Kazma's own state included:
X's queues, the connected account's verification, and the owner's override of
the X release qualification (``x_api.owner_override``). A migration import
acts on its live store at once (``migration.importer._guard_restored_x``).
These cannot: the restored tree runs nowhere yet, and its settings may be a
Postgres dump loaded later by hand. So this note (:data:`MARKER_NAME`) waits
in the data folder the restored install starts on:

- every universal backup carries it in its ``assets/`` (``universal.py``), and
  a restore lays those out as the data folder, so any restore of the backup,
  by ``restore_files`` or by hand, brings it;
- ``kazma restore postgres`` writes it into this install's data folder.

The next start acts on the note before any X loop runs
(``kazma_ui.app._on_startup``, :func:`apply_pending`), then removes it. X
publishing is paused, as after a migration
(``x_api.restore.pause_restored_publishing``):

- the connected account must be tested again;
- old queues stay held, and nothing posts until the owner resumes in X Studio;
- the restore time it records voids an owner override accepted before it.

While the note is there, X reads as paused (``x_api.restore.restore_paused``)
and the override as restored: unknown is never "on".
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = ["MARKER_NAME", "apply_pending", "pending", "write"]

#: The note's name in the data folder (``store_registry.DATA_DIR_ENTRIES``:
#: never backed up, never carried; the next start removes it).
MARKER_NAME = "restored_from_backup.json"


def _path(data_dir: Path | None = None) -> Path:
    if data_dir is None:
        from kazma_core.paths import data_dir as install_data_dir

        data_dir = install_data_dir(create=False)
    return Path(data_dir) / MARKER_NAME


def write(folder: Path, *, source: str, generation: int | None = None) -> Path:
    """Leave the note in *folder*: Kazma's own backup's assets, or this
    install's data folder (never a folder a caller names). Raises ``OSError``
    when it cannot be written, which the writer says: a restore without it
    would start with X as it was."""
    target = _path(Path(folder))
    target.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"written_at": time.time(), "source": source, "generation": generation})
    temporary = target.with_name(target.name + ".tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(body)
    os.replace(temporary, target)
    return target


def pending(data_dir: Path | None = None) -> bool:
    """Whether a restore's note waits in the data folder (a file check)."""
    return _path(data_dir).is_file()


def apply_pending() -> bool:
    """Do what a restore owes the install it brought back, then remove the
    note. True when there was a note. Writes settings and X's stores: call in
    a thread. A failure raises with the note left in place, so X stays paused
    and the next start tries again."""
    marker = _path()
    if not marker.is_file():
        return False
    from kazma_core.x_api.restore import pause_restored_publishing

    pause_restored_publishing()
    marker.unlink(missing_ok=True)
    logger.warning("[restore] this install was restored: X publishing is paused until the connected account "
                   "is tested again in Settings and publishing is resumed in X Studio; an owner override "
                   "accepted before the restore is off")
    return True
