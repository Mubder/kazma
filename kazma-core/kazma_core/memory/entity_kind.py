"""An entity's type: what kind of thing it is (person, place, project...).

Extraction gives a type when it mints an entity, and nearly every entity
ends up ``concept``. The memory tidy-up proposes the right one and, when the
person accepts, sets it here: one statement, the caller's own entity, the
protected ones left alone. A type is shown (the map's colour, the Things
list) and filtered on; nothing reads it as a fact, so setting it says
nothing new about anyone.
"""

from __future__ import annotations

import logging
import sqlite3

from kazma_core.memory.tidy_store import TYPES

logger = logging.getLogger(__name__)

__all__ = ["TYPES", "is_the_person", "set_type"]


def is_the_person(conn: sqlite3.Connection, entity_id: str, *, tenant_id: str) -> bool:
    """Whether *entity_id* is a person of the space's own: the hub, one of
    the hub's own names, or a member's entry (``entity_protection``). The
    agent's own ids are protected, but they are not a person. Raises
    ``sqlite3.Error`` when the store cannot answer."""
    from kazma_core.memory.entity_protection import protection
    from kazma_core.memory.self_hub import HUB_ID
    from kazma_core.memory.speakers import is_member_entry

    eid = str(entity_id or "").strip()
    if eid.lower() == HUB_ID or is_member_entry(eid):
        return True
    return protection(conn, eid, tenant_id=tenant_id) == "self"


def set_type(conn: sqlite3.Connection, entity_id: str, entity_type: str, *, tenant_id: str) -> str:
    """Set *tenant_id*'s entity *entity_id* to *entity_type* (one of
    :data:`TYPES`). Answers ``set``, ``same`` (it was already), or why not:
    ``unknown_type``, ``not_found``, ``protected`` (the person: the hub, their
    own names, a member's entry -- :func:`is_the_person`). The caller
    commits. Raises ``sqlite3.Error`` when the store cannot answer."""
    kind = str(entity_type or "").strip().lower()
    if kind not in TYPES:
        return "unknown_type"
    row = conn.execute("SELECT type FROM entities WHERE id = ? AND tenant_id = ?", (entity_id, tenant_id)).fetchone()
    if row is None:
        return "not_found"
    if is_the_person(conn, entity_id, tenant_id=tenant_id):
        return "protected"
    if str(row[0] or "") == kind:
        return "same"
    conn.execute("UPDATE entities SET type = ? WHERE id = ? AND tenant_id = ?", (kind, entity_id, tenant_id))
    return "set"
