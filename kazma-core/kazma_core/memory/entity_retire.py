"""Remove an entity row when its last fact goes, if the row holds nothing else.

A fact invalidated or superseded leaves its entities behind. One that held
only that fact becomes an "empty" entity: no facts, no links, listed by the
entity page and counted by memory health until someone runs
``purge_empty_entities`` by hand. :func:`retire_empty_entities` removes it
at the moment it empties -- but only a plain shell: a concept whose row
carries nothing but its own name.

Kept, whatever the count: protected entities (the hub, the agent, the
owner's own names, and those the operator protected --
:mod:`kazma_core.memory.entity_protection`), major and high-stakes entities,
any type but ``concept`` (someone chose it), a row with metadata (a merge
redirect, operator data), aliases other than its own name (a merge folded
another name into it), a graph grouping, a merge-ledger row, and an entity
another entity's merge points at. The facts themselves are never touched:
invalidated facts stay as history and still name the id, and the next fact
that names it mints the entity again.

Every purge removes exactly what this rule accepts (:func:`plain_empty_shells`):
the Memory page's Hygiene and the agent's ``memory_purge_empty_entities``
deleted every entity with no live fact, merge redirects included -- a
redirect is how a merged-away name keeps reaching its target
(``entity_resolution.canonical_entity_id``).

**An automatic merge goes with the last memory that says its name**
(:func:`retire_forgotten_merges`, 2026-12). A turn's name that the vector
match folded into an existing entity (``entity_resolution._auto_merge``)
leaves three traces of the turn's words: a redirect shell named by it, the
name and its alias hash among the target's aliases, and the merge's ledger
row. The turn's facts are filed under the target, so a forget of the turn
emptied them and left all three: "Zorblaxquint Q", forgotten, still named an
entity, an alias of another and a merge. Once no remembered turn, note or
fact says the name, the three go; a merge the operator made, a shell that
holds anything else and a name still said anywhere are kept.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Collection, Iterable

from kazma_core.spaces.scope import space_of_record

logger = logging.getLogger(__name__)

__all__ = ["plain_empty_shells", "retire_empty_entities", "retire_forgotten_merges"]


def _own_aliases(eid: str, name: str) -> set[str]:
    from kazma_core.memory.entity_resolution import alias_hash

    names = {eid, name, eid.replace("_", " ")}
    return names | {alias_hash(n) for n in names if n}


def _is_plain_empty_shell(
    conn: sqlite3.Connection, eid: str, *, tenant_id: str, self_ids: Collection[str]
) -> bool:
    """True when entity *eid* has no live fact -- none that names it in
    another spelling ("LISBON" of ``lisbon``) either -- and carries nothing
    but its name."""
    from kazma_core.memory.entity_counts import belief_count_sql
    from kazma_core.memory.entity_protection import protection

    if not eid or protection(conn, eid, tenant_id=tenant_id, self_ids=self_ids):
        return False
    row = conn.execute(
        f"SELECT e.id, e.type, e.name, e.aliases_json, e.is_high_stakes, "
        f"e.is_major, e.metadata_json, {belief_count_sql()} AS live "
        "FROM entities e WHERE e.id = ? AND e.tenant_id = ?",
        (eid, tenant_id),
    ).fetchone()
    if row is None:
        return False
    # By position: callers' connections may not use sqlite3.Row.
    rid, rtype, rname, raliases, stakes, major, meta, live = tuple(row)
    if int(live or 0) != 0:
        return False
    if str(rtype or "") != "concept":
        return False
    if int(stakes or 0) or int(major or 0):
        return False
    if (meta or "").strip() not in ("", "{}"):
        return False
    try:
        aliases = set(json.loads(raliases or "[]"))
    except (TypeError, ValueError):
        return False
    if not aliases <= _own_aliases(str(rid), str(rname or "")):
        return False
    spelled = conn.execute(
        "SELECT 1 FROM beliefs WHERE tenant_id = ? AND valid_until IS NULL AND invalidated_at IS NULL "
        "AND ? IN (LOWER(REPLACE(REPLACE(object, ' ', '_'), '-', '_')), "
        "LOWER(REPLACE(REPLACE(subject, ' ', '_'), '-', '_'))) LIMIT 1",
        (tenant_id, eid),
    ).fetchone()
    if spelled is not None:
        return False
    held = conn.execute(
        "SELECT 1 FROM graph_associations WHERE tenant_id = ? AND (member = ? OR group_root = ?) "
        "UNION ALL SELECT 1 FROM entity_merges WHERE tenant_id = ? "
        "AND (source_entity_id = ? OR target_entity_id = ?) "
        "UNION ALL SELECT 1 FROM entities WHERE tenant_id = ? AND CASE WHEN json_valid(metadata_json) "
        "THEN json_extract(metadata_json, '$.merged_into') END = ? "
        "LIMIT 1",
        (tenant_id, eid, eid, tenant_id, eid, eid, tenant_id, eid),
    ).fetchone()
    return held is None


def plain_empty_shells(
    conn: sqlite3.Connection, *, tenant_id: str | None = None, limit: int | None = None
) -> list[tuple[str, str]]:
    """``(tenant_id, entity_id)`` of each entity :func:`retire_empty_entities`
    would remove now, by tenant and id.

    ``None`` reads every tenant: the install's own view, as every memory list
    gives the install's tenant. The purge controls list and remove exactly
    these, and memory health counts them.
    """
    from kazma_core.memory.entity_counts import belief_count_sql
    from kazma_core.memory.self_hub import collect_self_entity_ids

    scoped = tenant_id is not None
    rows = conn.execute(
        f"SELECT e.tenant_id, e.id FROM entities e WHERE e.type = 'concept' "
        f"AND {belief_count_sql()} = 0"
        + (" AND e.tenant_id = ?" if scoped else "")
        + " ORDER BY e.tenant_id, e.id",
        (tenant_id,) if scoped else (),
    ).fetchall()
    found: list[tuple[str, str]] = []
    self_ids_of: dict[str, set[str]] = {}
    for rtenant, rid in (tuple(r) for r in rows):
        tenant = space_of_record(rtenant)
        if tenant not in self_ids_of:
            self_ids_of[tenant] = collect_self_entity_ids(conn, tenant)
        if _is_plain_empty_shell(conn, str(rid), tenant_id=tenant, self_ids=self_ids_of[tenant]):
            found.append((tenant, str(rid)))
            if limit is not None and len(found) >= limit:
                break
    return found


def retire_empty_entities(
    conn: sqlite3.Connection, entity_ids: Iterable[str], *, tenant_id: str
) -> list[str]:
    """Delete each of *entity_ids* that :func:`_is_plain_empty_shell` accepts.

    Returns the removed ids. The caller owns the commit. Never raises: a
    failure leaves the row, which ``purge_empty_entities`` can still take.
    """
    from kazma_core.memory.self_hub import collect_self_entity_ids

    removed: list[str] = []
    self_ids: set[str] | None = None
    entity_ids = list(dict.fromkeys(str(e) for e in entity_ids if e))
    # First the automatic merges into these entities whose name nothing
    # remembered says any more: a forgotten turn's last traces, and what
    # kept a target from being a plain shell.
    try:
        removed += retire_forgotten_merges(conn, tenant_id=tenant_id, targets=entity_ids)
    except sqlite3.Error:
        logger.warning("[entity_retire] could not check the automatic merges into %d entit(ies)",
                       len(entity_ids), exc_info=True)
    for eid in entity_ids:
        try:
            if self_ids is None:
                self_ids = collect_self_entity_ids(conn, tenant_id)
            if _is_plain_empty_shell(conn, eid, tenant_id=tenant_id, self_ids=self_ids):
                conn.execute(
                    "DELETE FROM entities WHERE id = ? AND tenant_id = ?", (eid, tenant_id)
                )
                removed.append(eid)
        except sqlite3.Error:
            logger.warning("[entity_retire] could not check entity %r", eid[:60], exc_info=True)
    if removed:
        logger.info("[entity_retire] removed %d empty entit(ies): %s", len(removed), removed[:10])
    return removed


#: An automatic merge: a turn's name the vector match folded into an entity
#: (``entity_resolution._auto_merge``), never one the operator decided.
_AUTOMATIC_ROW = "status = 'auto_merged' AND merge_tier = 'tier2_vector'"
_AUTOMATIC = "m.status = 'auto_merged' AND m.merge_tier = 'tier2_vector'"


def _still_said(conn: sqlite3.Connection, name: str, *, tenant_id: str) -> bool:
    """Whether a memory still remembered says *name*: a turn or a note not
    forgotten, or a fact (current or past, not emptied by a forget), in any
    of its forms (``mention_match.Needle``: case, marks, letter forms,
    prefixes). The rows are found by the letters inside the name's longest
    word (a first or last letter is where the forms differ) and confirmed by
    the needle; a form the search cannot find counts as not said, so a
    forgotten name never stays because of a guess."""
    from kazma_core.memory.mention_match import Needle

    needle = Needle.of(name)
    if needle.pattern is None:
        return False
    longest = max(needle.folded.split(), key=len)
    core = longest[1:-1] if len(longest) > 3 else longest
    for sql, terms in (
        ("SELECT user_text, assistant_text, summary_text FROM episodes WHERE tenant_id = ? "
         "AND tier != 'forgotten' AND (instr(lower(COALESCE(user_text, '')), ?) > 0 "
         "OR instr(lower(COALESCE(assistant_text, '')), ?) > 0 "
         "OR instr(lower(COALESCE(summary_text, '')), ?) > 0)", 3),
        ("SELECT subject, object FROM beliefs WHERE tenant_id = ? AND (subject != '' OR object != '') "
         "AND (instr(lower(COALESCE(subject, '')), ?) > 0 OR instr(lower(COALESCE(object, '')), ?) > 0)", 2),
    ):
        rows = conn.execute(sql, (tenant_id, *([core] * terms)))
        if any(needle.maybe(value) for row in rows for value in tuple(row) if value):
            return True
    return False


def _holds_anything_else(conn: sqlite3.Connection, shell: str, *, tenant_id: str) -> bool:
    """Whether the redirect shell *shell* is more than a turn's merged name: a
    fact names it, someone protected or grouped it, another entity is merged
    into it, or another merge names it."""
    from kazma_core.memory.entity_protection import protection

    if protection(conn, shell, tenant_id=tenant_id):
        return True
    return conn.execute(
        "SELECT 1 FROM beliefs WHERE tenant_id = ? AND (subject = ? OR object = ?) "
        "UNION ALL SELECT 1 FROM graph_associations WHERE tenant_id = ? AND (member = ? OR group_root = ?) "
        "UNION ALL SELECT 1 FROM entities WHERE tenant_id = ? AND CASE WHEN json_valid(metadata_json) "
        "THEN json_extract(metadata_json, '$.merged_into') END = ? "
        "UNION ALL SELECT 1 FROM entity_merges m WHERE m.tenant_id = ? AND (m.source_entity_id = ? "
        f"OR m.target_entity_id = ?) AND NOT ({_AUTOMATIC}) LIMIT 1",
        (tenant_id, shell, shell, tenant_id, shell, shell, tenant_id, shell, tenant_id, shell, shell),
    ).fetchone() is not None


def _undo_merge(conn: sqlite3.Connection, *, tenant_id: str, shell: str, name: str, target: str) -> None:
    """The traces of one automatic merge: its ledger rows, the shell, and the
    name with its alias hash among the target's aliases (never the target's
    own name)."""
    from kazma_core.memory.entity_resolution import alias_hash

    conn.execute(
        f"DELETE FROM entity_merges WHERE tenant_id = ? AND source_entity_id = ? "  # nosec B608 - constants only
        f"AND target_entity_id = ? AND {_AUTOMATIC_ROW}", (tenant_id, shell, target))
    conn.execute("DELETE FROM entity_merges_archive WHERE tenant_id = ? AND source_entity_id = ? "
                 "AND target_entity_id = ? AND status = 'auto_merged'", (tenant_id, shell, target))
    conn.execute("DELETE FROM entities WHERE tenant_id = ? AND id = ?", (tenant_id, shell))
    row = conn.execute("SELECT name, aliases_json FROM entities WHERE tenant_id = ? AND id = ?",
                       (tenant_id, target)).fetchone()
    if row is None:
        return
    target_name, raw = tuple(row)
    try:
        aliases = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return
    drop = {name, alias_hash(name)} - _own_aliases(target, str(target_name or ""))
    kept = [a for a in aliases if a not in drop]
    if kept != aliases:
        conn.execute("UPDATE entities SET aliases_json = ? WHERE tenant_id = ? AND id = ?",
                     (json.dumps(kept), tenant_id, target))


def retire_forgotten_merges(
    conn: sqlite3.Connection, *, tenant_id: str | None = None, targets: Iterable[str] | None = None,
) -> list[str]:
    """Undo each automatic merge whose name no remembered memory says any
    more (the module's last section): the shell, its ledger rows and the
    name among the target's aliases. *targets*: only the merges into these
    entities (a fact's entities, as it is forgotten or replaced); None: every
    one of *tenant_id* (None: every tenant, the maintenance pass).

    Returns the shells removed. The caller owns the commit."""
    sql = (
        "SELECT m.tenant_id, m.source_entity_id, m.target_entity_id, e.name, e.metadata_json "
        "FROM entity_merges m JOIN entities e ON e.tenant_id = m.tenant_id AND e.id = m.source_entity_id "
        f"WHERE {_AUTOMATIC} AND m.source_entity_id != m.target_entity_id"
    )
    params: list[str] = []
    if tenant_id is not None:
        sql += " AND m.tenant_id = ?"
        params.append(tenant_id)
    if targets is not None:
        wanted = [str(t) for t in dict.fromkeys(targets) if t]
        if not wanted:
            return []
        sql += f" AND m.target_entity_id IN ({','.join('?' for _ in wanted)})"
        params += wanted
    removed: list[str] = []
    for rtenant, shell, target, name, meta in [tuple(r) for r in conn.execute(sql, params).fetchall()]:
        try:
            shape = json.loads(meta or "{}")
        except (TypeError, ValueError):
            continue
        # Only the shell the merge wrote: a redirect to this target, nothing else.
        if not isinstance(shape, dict) or shape != {"merged_into": target}:
            continue
        # The row's own tenant for every read and write; the cheap checks
        # before the search of the remembered texts.
        tenant = str(rtenant)
        spoken = str(name or "").strip() or str(shell).replace("_", " ")
        if _holds_anything_else(conn, str(shell), tenant_id=tenant) or _still_said(conn, spoken, tenant_id=tenant):
            continue
        _undo_merge(conn, tenant_id=tenant, shell=str(shell), name=spoken, target=str(target))
        removed.append(str(shell))
    if removed:
        logger.info("[entity_retire] %d automatic merge(s) no remembered memory names any more were undone",
                    len(removed))
    return removed
