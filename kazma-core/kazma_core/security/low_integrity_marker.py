"""This machine's record that Kazma's tools run at Low integrity.

The switch ``security.tool_integrity`` lives in the settings store, which
can answer "off" without anyone turning it off (review of 2 Dec 2026, M3): a
store with no Postgres pool answers the YAML or the default, a store that
cannot reach Postgres falls back to SQLite, and a restore from before the
switch brings an older value back. So ``kazma setup integrity --on`` also
writes this file, outside the settings store, in the data folder
(``tool_integrity.json``), owner-only and labelled no-read-up:

- ``armed``: tools run at Low on this machine. While it is set and the
  switch reads off, absent or unreadable, every tool start is refused and
  the problems list carries a critical problem
  (``low_integrity.low_command``, ``observability/open_problems``). Only
  ``--off`` and ``--undo`` clear it.
- ``journal``: every label and grant setup made, each with what was there
  before (its label, whether the account had its own entry), so ``--undo``
  restores exactly that and nothing else.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = ["MARKER_NAME", "Change", "Marker", "read", "write"]

#: The file's name in the data folder (``store_registry.DATA_DIR_ENTRIES``).
MARKER_NAME = "tool_integrity.json"


@dataclass
class Change:
    """One change setup made to a path: a label (``low`` for a folder tools
    write in, ``no_read_up`` for a secret Low code must not read) or a grant
    of WRITE_OWNER (needed to label a folder on a drive that keeps Windows'
    default access list)."""

    path: str
    kind: str  # low | no_read_up | grant
    #: The path's own explicit label before (its SDDL label ACE, "" for none).
    before: str = ""
    at: float = field(default_factory=time.time)


@dataclass
class Marker:
    armed: bool = False
    journal: list[Change] = field(default_factory=list)
    at: float = 0.0

    def changes(self, kind: str) -> list[Change]:
        return [change for change in self.journal if change.kind == kind]


def _marker_path() -> Path:
    from kazma_core.paths import data_dir

    return data_dir(create=False) / MARKER_NAME


def read() -> Marker | None:
    """The marker, or None when this machine has none. Raises OSError (and
    ValueError for a file that is not the marker's shape): a caller decides
    what a marker it cannot read means -- never "none"."""
    place = _marker_path()
    try:
        raw = place.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("journal", []), list):
        raise ValueError(f"{place} is not the tool integrity marker")
    journal = [Change(**{k: v for k, v in item.items() if k in Change.__dataclass_fields__})
               for item in data.get("journal", []) if isinstance(item, dict) and item.get("path")]
    return Marker(armed=data.get("armed") is True, journal=journal, at=float(data.get("at") or 0))


def write(marker: Marker) -> None:
    """Write *marker* owner-only (``security.file_access.write_private``).
    A marker with nothing armed and nothing to undo is removed. Raises
    OSError."""
    from kazma_core.security.file_access import write_private

    place = _marker_path()
    if not marker.armed and not marker.journal:
        place.unlink(missing_ok=True)
        return
    marker.at = time.time()
    payload = json.dumps({"armed": marker.armed, "at": marker.at,
                          "journal": [asdict(change) for change in marker.journal]}, indent=1)
    if not write_private(place, payload):
        logger.warning("[low_integrity] the marker %s is not owner-only", place)
