"""Memory's copies on Kazma's Postgres against the local rows' own space
(Spaces S4-01 step 6: the arming proof).

Once the second lock is armed, a memory delete runs in its row's own space
(``row_work.row_statements``), and its "is a copy still there" check runs
in that space too. A copy kept under another tenant than its local row
names -- a pgvector tenant moved before S1-09, a mirror row written while a
tenant was spelled another way -- is then invisible to the check: the delete
answers "gone", and the forget records a kept vector or fact as erased
(0b delta review L-b, AGENTS.md section 15 I). And a local memory whose
tenant is no space (``telegram:42``, an older gateway's form) is refused at
its every push once armed (``row_security._NotASpace``).

So the arming proof (``row_security.prove``) asks this module, for each copy
that lives in Kazma's own database (the memory mirror and pgvector, told by
``availability.kazma_database`` by server identity, as armed code asks it):

* every copy row whose local row names another space -- a mismatch;
* every local memory (episodes and facts) whose space is no space the
  registry knows -- it would be refused armed;
* a copy whose address cannot be told now -- armed, it would be refused.

Any of them refuses the arming, listed and never guessed: the owner moves
or forgets those rows first. A copy on another server is outside the lock
(its own sign-in sees every row), and is not read. Read-only: the copies are
read on the proof's own owner connection, the local store with
``mode=ro``.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["CopySpaces", "compare_copies"]

#: The mirror's tables and the local table each copies.
_MIRROR_TABLES = {"kazma_episodes": "episodes", "kazma_beliefs": "beliefs"}
#: How many mismatched ids a finding names (the count is always whole).
_NAMED = 5


@dataclass(frozen=True)
class Copy:
    """One memory copy in Kazma's own database: which store, its tables."""

    store: str
    tables: dict[str, tuple[str, ...]]  # its table -> the local tables its ids are from


@dataclass
class CopySpaces:
    """What :func:`compare_copies` found; empty ``problems`` is a pass."""

    compared: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _space(tenant: object) -> str:
    # The policy's own expression: COALESCE(NULLIF(x, ''), 'default').
    from kazma_core.spaces.scope import space_of_record

    return space_of_record(tenant)


def _copies_in_kazmas_database(cfg: dict[str, Any] | None = None) -> tuple[list[Copy], list[str]]:
    """The memory copies configured in Kazma's own database, and what could
    not be told. Reads the settings only, and each copy's server identity
    when its address differs from Kazma's (with the copy's own timeout)."""
    from kazma_core.db.availability import kazma_database
    from kazma_core.memory.backends import get_backends_cfg, pgvector_table

    cfg = cfg if cfg is not None else get_backends_cfg()
    timeout = max(0.5, int((cfg.get("failover") or {}).get("timeout_ms") or 5000) / 1000.0)
    found: list[Copy] = []
    untold: list[str] = []
    state = cfg.get("state") or {}
    mirror_url = str(state.get("url") or "").strip()
    if str(state.get("provider") or "").lower() in ("postgres", "postgresql", "pg") and mirror_url:
        ours = kazma_database(mirror_url, by_identity=True, timeout=timeout)
        if ours is None:
            untold.append("the memory mirror")
        elif ours:
            found.append(Copy("the memory mirror", {t: (local,) for t, local in _MIRROR_TABLES.items()}))
    table = pgvector_table(cfg)
    if table:
        ours = kazma_database(str((cfg.get("vector") or {}).get("url") or ""), by_identity=True, timeout=timeout)
        if ours is None:
            untold.append("pgvector")
        elif ours:
            found.append(Copy("pgvector", {table: ("episodes", "beliefs")}))
    return found, untold


def _local_spaces(path: str | None) -> dict[str, dict[str, str]]:
    """id -> space of every local episode and fact, by table; empty when the
    memory store was never made. Read-only."""
    from kazma_core import paths
    from kazma_core.db.sqlite_session import connect_read_only

    target = Path(path or paths.primary_memory_db())
    out: dict[str, dict[str, str]] = {"episodes": {}, "beliefs": {}}
    if not target.is_file():
        return out
    with closing(connect_read_only(target)) as conn:
        present = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table in out:
            if table in present:
                out[table] = {str(rid): _space(tenant)
                              for rid, tenant in conn.execute(f"SELECT id, tenant_id FROM {table}")}  # noqa: S608  # nosec B608 - a name of this module's own
    return out


def _copy_spaces(cur: Any, table: str) -> dict[str, str] | None:
    """id -> space of every row of a copy's *table*, as the owner; None when
    the table was never made."""
    cur.execute("SELECT pg_catalog.to_regclass(%s) IS NOT NULL AS made", (table,))
    row = cur.fetchone()
    made = row["made"] if isinstance(row, dict) else row[0]
    if not made:
        return None
    cur.execute(f"SELECT id, COALESCE(NULLIF(tenant_id, ''), 'default') AS space FROM {table}")  # noqa: S608  # nosec B608 - a rule's table
    return {str(r["id"] if isinstance(r, dict) else r[0]): str(r["space"] if isinstance(r, dict) else r[1])
            for r in cur.fetchall()}


def compare_copies(cur: Any, known: Iterable[str], *, cfg: dict[str, Any] | None = None,
                   memory_db: str | None = None) -> CopySpaces:
    """Each copy of memory in Kazma's own database against the local rows'
    own space, on *cur* (the proof's owner connection, read-only); see the
    module's docstring. Raises ``sqlite3.Error`` and the driver's errors."""
    from kazma_core.spaces.scope import OWNER_SPACE_ID, valid_space_id

    out = CopySpaces()
    copies, untold = _copies_in_kazmas_database(cfg)
    for store in untold:
        out.problems.append(f"{store}: whether its address is Kazma's own database cannot be told now (its "
                            "server's identity could not be read); armed, every use of it would be refused. "
                            "Prove again once its server answers")
    if not copies:
        return out
    local = _local_spaces(memory_db)
    spaces = set(known) | {OWNER_SPACE_ID}
    outside = Counter(space for rows in local.values() for space in rows.values() if space not in spaces)
    for space, count in sorted(outside.items()):
        why = "not a space id" if not valid_space_id(space) else "a space the registry does not know"
        out.problems.append(f"local memory: {count} memory row(s) of {space!r} ({why}); armed, their copies' "
                            "writes are refused. Move them into a space or forget them first")
    for copy in copies:
        for table, local_tables in copy.tables.items():
            held = _copy_spaces(cur, table)
            if held is None:
                continue
            out.compared[table] = len(held)
            theirs: dict[str, str] = {}
            for name in local_tables:
                theirs.update(local[name])
            wrong = sorted(rid for rid, space in held.items() if rid in theirs and theirs[rid] != space)
            alone = sum(1 for rid in held if rid not in theirs)
            if wrong:
                named = ", ".join(f"{rid!r} ({held[rid]!r}, locally {theirs[rid]!r})" for rid in wrong[:_NAMED])
                out.problems.append(
                    f"{copy.store} ({table}): {len(wrong)} row(s) kept under another space than their local "
                    f"row's: {named}{' ...' if len(wrong) > _NAMED else ''}. Armed, a forget's check runs in "
                    "the local row's space and cannot see them, so it would record them erased while they "
                    "stay. Delete those copies as the owner (the mirror's sync and the vector repair write "
                    "them again under the local row's space), then prove again")
            if alone:
                out.notes.append(f"{copy.store} ({table}): {alone} row(s) with no local row (another "
                                 "install's, or left behind): no forget reaches them")
    return out
