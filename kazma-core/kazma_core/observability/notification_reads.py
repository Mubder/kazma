"""Which notifications in the bell the owner has read (2026-11-08).

The owner: a notification opened its page, "but the notification still there
with a bell badge showing". The badge counted every alert the server listed,
and nothing recorded that one had been seen: a research run's "Research
completed" stays in the bell's history (web_acquire.monitor keeps the latest
fifty), so the badge never went down.

Opening a notification (or "Mark all as read") records its id here, in the
settings store under :data:`READ_KEY` (Kazma's own state, ``system.``: never
carried by a settings backup), so a notification read on the phone is read
on the desktop too. ``/api/alerts/recent`` says ``read`` per item; the bell
counts the unread ones, drops read news (a success or information: it has
been seen) and keeps a read problem, dimmed, until it is fixed -- an open
problem is never hidden by having been looked at.

At most :data:`KEEP` ids, the oldest read dropped first. An id is the
alert's own (``AlertPayload.id``, a run incident's, a research or crawl
event's), stable while its condition lasts; an alert raised again later has
another id and is unread again.

**Each person's own** (2026-12). Once Spaces is enforced the bell is a
person's (``route_scopes`` ACCOUNT), and so are its marks: the owner's stay
under :data:`READ_KEY`, as before, and every other account's are kept apart
under :data:`READ_BY_KEY` (``{account: {id: when}}``), at most :data:`KEEP`
each. Until then one install list held everyone's: a member marking 500 ids
pushed the owner's marks out, and marking a notice id they knew marked it
read for the owner. Work with no account bound reads none and marks none
(:class:`NoReaderError`), never the owner's. Before Spaces nothing changes.
"""

from __future__ import annotations

import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "KEEP",
    "MAX_IDS",
    "READ_BY_KEY",
    "READ_KEY",
    "NoReaderError",
    "bell_reader",
    "clean_ids",
    "mark_read",
    "read_ids",
]

READ_KEY = "system.notifications.read"
#: Every account's marks but the owner's, once Spaces is enforced:
#: ``{account: {id: when}}``.
READ_BY_KEY = "system.notifications.read_by"
KEEP = 500
#: Ids one request may mark (the bell lists at most a few dozen).
MAX_IDS = 200
_MAX_ID_LEN = 200


class NoReaderError(LookupError):
    """Spaces is enforced and the work bound names no account: there is no
    bell whose marks it could read or write."""


def _store(store: Any = None) -> Any:
    if store is not None:
        return store
    from kazma_core.config_store import get_config_store

    return get_config_store()


def bell_reader() -> str:
    """The account whose bell the work bound now reads: the owner's while
    Spaces is not enforced (one bell, as before), else the bound account's.
    Raises :class:`NoReaderError` when none is bound -- never the owner's then.
    No I/O (the bound scope)."""
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, bound_asker, spaces_enforced

    if not spaces_enforced():
        return OWNER_ACCOUNT_ID
    asker = bound_asker()
    if not asker:
        raise NoReaderError("no account is bound to this work")
    return str(asker)


def _marks(value: Any) -> dict[str, float]:
    """One list of marks, ``{id: when}``, with anything else left out."""
    if not isinstance(value, dict):
        return {}
    return {str(k): float(v) for k, v in value.items() if isinstance(v, (int, float))}


def _kept(seen: dict[str, float]) -> dict[str, float]:
    """*seen* with at most :data:`KEEP` marks, the oldest read dropped."""
    if len(seen) > KEEP:
        for old in sorted(seen, key=seen.__getitem__)[: len(seen) - KEEP]:
            seen.pop(old, None)
    return seen


def read_ids(store: Any = None, *, account: str | None = None) -> set[str]:
    """The ids of the notifications *account* has read (:func:`bell_reader`
    when None). Blocking (the settings store)."""
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    reader = account or bell_reader()
    if reader == OWNER_ACCOUNT_ID:
        return set(_marks(_store(store).get(READ_KEY)))
    every = _store(store).get(READ_BY_KEY)
    return set(_marks(every.get(reader) if isinstance(every, dict) else None))


def clean_ids(ids: Any) -> list[str]:
    """*ids* as notification ids: strings of at most 200 characters, each
    once, at most :data:`MAX_IDS`. Raises ValueError for anything else."""
    if not isinstance(ids, list) or len(ids) > MAX_IDS:
        raise ValueError(f"ids must be a list of at most {MAX_IDS} notification ids")
    out: list[str] = []
    for item in ids:
        if not isinstance(item, str) or not item.strip() or len(item) > _MAX_ID_LEN:
            raise ValueError("each id must be a notification id")
        if item not in out:
            out.append(item)
    return out


def mark_read(ids: list[str], *, store: Any = None, now: float | None = None,
              account: str | None = None) -> int:
    """Record *ids* (cleaned by :func:`clean_ids`) as read by *account*
    (:func:`bell_reader` when None); returns how many. Blocking (the
    settings store)."""
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    reader = account or bell_reader()
    if not ids:
        return 0
    at = time.time() if now is None else now

    def marked(seen: dict[str, float]) -> dict[str, float]:
        for notification in ids:
            seen[notification] = at
        return _kept(seen)

    if reader == OWNER_ACCOUNT_ID:
        _store(store).atomic_update(READ_KEY, lambda current: marked(_marks(current)), category="system")
        return len(ids)

    def change(current: Any) -> dict[str, dict[str, float]]:
        every = {str(k): _marks(v) for k, v in current.items()} if isinstance(current, dict) else {}
        every[reader] = marked(every.get(reader, {}))
        return every

    _store(store).atomic_update(READ_BY_KEY, change, category="system")
    return len(ids)
