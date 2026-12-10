"""Which entities no clean-up, delete or merge may take away.

Every path that removes an entity or merges one away asks here: the Memory
page's Delete, Merge and Hygiene purge, the agent's memory tools, and the
automatic retire (:mod:`kazma_core.memory.entity_retire`). Each kept its own
list until 2026-10-03, five copies that did not agree, and four of them named
the author of Kazma as the owner every install protects.

- ``core``: ``user`` (the memory hub), ``assistant`` and ``kazma`` (the agent).
- ``self``: the hub's own names -- an entity the hub's aliases name, or one
  labelled you / me / user (:func:`self_hub.collect_self_entity_ids`). The
  owner's node is known by what the hub records, never by a name written into
  the code: each install has its own owner.
- ``flag``: an entity the operator protected (``entities.is_protected``).

A ``self`` entity may still be merged INTO the hub: that is how a stray person
shell for the owner goes back where it belongs.

Nothing is merged INTO a member's entry, nor into the hub of a shared space
(``member_entry``, 2026-12): a merge moves the source's facts as they were
labelled, and another person's words would then read as that member's own --
or, under a shared space's hub, as every member's. Facts reach a member's
entry only as their speaker says them (``speakers.Room.writing``).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection

from kazma_core.spaces.scope import space_named_or_bound

__all__ = ["is_core_entity", "merge_refusal", "protection"]

_CORE_IDS = frozenset({"user", "assistant", "kazma"})


def is_core_entity(entity_id: str) -> bool:
    """True for the hub, the agent's own ids and a member's entry in a
    shared space (Spaces S1-11: protected as ``user`` is) -- policy, no row
    needed."""
    from kazma_core.memory.speakers import is_member_entry

    eid = str(entity_id or "").strip()
    return eid.lower() in _CORE_IDS or is_member_entry(eid)


def protection(
    conn: sqlite3.Connection,
    entity_id: str,
    *,
    tenant_id: str | None = None,
    self_ids: Collection[str] | None = None,
) -> str | None:
    """``"core"``, ``"self"`` or ``"flag"`` when *tenant_id*'s entity
    *entity_id* is protected, else None.

    Entities are keyed by ``(tenant_id, id)`` (Memory audit M21): the flag and
    the hub's names are those of *tenant_id* (``None``: the install's own,
    ``default``). A caller judging many entities of one tenant passes
    *self_ids* once. Raises ``sqlite3.Error`` when the store cannot answer:
    each caller decides, and none of them deletes on a guess.
    """
    eid = str(entity_id or "").strip()
    if not eid:
        return None
    if is_core_entity(eid):
        return "core"
    tenant = space_named_or_bound(tenant_id)
    row = conn.execute(
        "SELECT is_protected FROM entities WHERE id = ? AND tenant_id = ?", (eid, tenant)
    ).fetchone()
    flag = tuple(row)[0] if row is not None else 0
    if self_ids is None:
        from kazma_core.memory.self_hub import collect_self_entity_ids

        self_ids = collect_self_entity_ids(conn, tenant)
    if eid in self_ids:
        return "self"
    if int(flag or 0) == 1:
        return "flag"
    return None


def merge_refusal(
    conn: sqlite3.Connection,
    source_id: str,
    target_id: str,
    *,
    tenant_id: str | None = None,
) -> str | None:
    """Why *source_id* may not be merged into *target_id* (its protection,
    or ``member_entry`` for a target that takes no merge: module docstring),
    or None. ``unknown`` when the space's people cannot be read."""
    from kazma_core.memory.self_hub import HUB_ID

    target = str(target_id or "").strip()
    refusal = _target_refusal(target, tenant_id)
    if refusal:
        return refusal
    kind = protection(conn, source_id, tenant_id=tenant_id)
    if kind == "self" and target == HUB_ID:
        return None
    return kind


def _target_refusal(target: str, tenant_id: str | None) -> str | None:
    """``member_entry`` for a member's entry, and for the hub of a shared
    space; ``unknown`` when whether the space is shared cannot be read."""
    from kazma_core.memory.self_hub import HUB_ID
    from kazma_core.memory.speakers import is_member_entry

    if is_member_entry(target):
        return "member_entry"
    if target != HUB_ID:
        return None
    from kazma_core.memory.speakers import room
    from kazma_core.spaces.identity import IdentityUnavailable

    try:
        return "member_entry" if room(space_named_or_bound(tenant_id)).shared else None
    except IdentityUnavailable:
        return "unknown"
