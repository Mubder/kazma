"""Arming Spaces' second lock in a running Kazma (Spaces S4-01 step 6).

``db.row_security`` holds the lock: the rules, ``apply``, ``prove``, the
space halves of the pools, the checkout's door. This module decides when the
process is armed, and keeps it honest while it runs:

* **At start only, and only with Spaces enforced** (:func:`arm_at_start`,
  called by the server's start right after it reads the Spaces switch). The
  owner's switch :data:`SWITCH` says the lock is wanted; then Kazma's
  database must be Postgres, Spaces enforced by its stored switch, the rules
  put in place whole by ``apply`` (the checkpoints' backfill included), the
  proof holding (memory's copies included) and the connections the armed
  pools may open within what the server allows (:func:`_connection_budget`).
  Wanted and any of them missing, Kazma runs with the first lock alone,
  says why at WARNING and raises the alert ``spaces.second_lock_not_armed``
  (an open problem; decision 3). Arming never happens later in a running
  process (review M7).
* **Spaces switched off at run time disarms it** (:func:`spaces_switched_off`,
  from ``identity.prime_enforcement``): with Spaces off every request is the
  owner's and work names no space, so an armed process would refuse every
  unbound statement until a restart (step 3 review M3). Refusing the switch
  instead cannot be done: it is written in the settings store, also by
  other processes, and this process only follows it. Off is what Spaces
  off always meant: the install's door, as before Spaces.
* **A restore of the shared tables** takes the space role's rights on them
  (a restore makes the tables again, and no Kazma dump carries the
  rights). A space's statement then fails with "permission
  denied"; :func:`space_right_refused` checks the rules once (at most once
  a minute, one at a time, off the caller's path) and, when rights are
  missing, puts them back with a whole ``apply``. The memory mirror's
  "went back" probe asks the same (:func:`look_after_restore`). Not put back
  whole: the alert ``spaces.second_lock_not_in_place``.

Nothing here reads a request; the scripts and commands that never prime the
switch (``kazma ask``, ``acp``, ``mcp``, migrations, soaks) are not armed
(design #49).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

__all__ = [
    "SWITCH",
    "Arming",
    "Budget",
    "arm_at_start",
    "look_after_restore",
    "space_right_refused",
    "spaces_switched_off",
    "wanted",
]

#: The owner's switch: ``1`` arms the lock at the next start with Spaces on.
SWITCH = "KAZMA_PG_ROW_SECURITY"
_ON = ("1", "true", "yes", "on")

#: Kazma's sign-ins beside its pools: the health probe and the availability
#: prober, the identity reads, a backup's ``pg_dump``, a restore drill, the
#: CLI and ``kazma doctor``. Counted in the budget, never pooled.
HEADROOM = 10

#: The alert when the lock is wanted and not armed at a start.
NOT_ARMED_ALERT = "spaces.second_lock_not_armed"
#: The alert when armed and the space role's rights could not be put back.
NOT_IN_PLACE_ALERT = "spaces.second_lock_not_in_place"

#: How often a refused right makes the rules be checked again, at most.
_LOOK_EVERY_S = 60.0


@dataclass
class Arming:
    """What the last arming at start found (``kazma doctor``, the Spaces page)."""

    armed: bool = False
    wanted: bool = False
    #: Why the lock is not armed, in words; "" when it is, or not wanted.
    why: str = ""
    detail: list[str] = field(default_factory=list)
    at: float = 0.0
    #: Set once Spaces was switched off at run time and the lock with it.
    disarmed: str = ""


_last = Arming()
#: The database this process armed on (never in ``Arming``: its password
#: must not reach a repr); "" while not armed by :func:`arm_at_start`.
_armed_on = ""
_last_lock = threading.Lock()


def _last_arming() -> Arming:
    """What this process's start decided, and what happened since."""
    with _last_lock:
        return Arming(_last.armed, _last.wanted, _last.why, list(_last.detail), _last.at, _last.disarmed)


def _record(state: Arming) -> Arming:
    global _last
    state.at = time.time()
    with _last_lock:
        _last = state
    return state


def wanted(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the owner's switch asks for the lock (:data:`SWITCH`)."""
    env = os.environ if environ is None else environ
    return (env.get(SWITCH) or "").strip().lower() in _ON


# ── the connection budget (step 4 review L7, review M2) ──────────────────


@dataclass
class Budget:
    """The connections the armed pools may open, against the server's."""

    pools: list[tuple[str, int]]
    headroom: int
    max_connections: int
    reserved: int
    others: int

    @property
    def need(self) -> int:
        return sum(n for _what, n in self.pools) + self.headroom

    @property
    def room(self) -> int:
        return self.max_connections - self.reserved - self.others

    @property
    def fits(self) -> bool:
        return self.need <= self.room

    def words(self) -> str:
        pools = ", ".join(f"{what} {n}" for what, n in self.pools)
        return (f"armed, Kazma may open {self.need} connections ({pools}, and {self.headroom} for its other "
                f"sign-ins); the server allows {self.room} for it (max_connections {self.max_connections}, "
                f"{self.reserved} reserved, {self.others} held by other databases)")


def _armed_pools() -> list[tuple[str, int]]:
    """Every pool the armed process may fill on Kazma's server, each space
    half as large as its pool (review M2). The memory mirror on Kazma's own
    database takes the shared pool's door; on Kazma's server in another
    database it keeps its own pool. ``tests/test_second_lock_arming.py``
    holds every pool the product makes to this list."""
    from kazma_core.checkpoints_pg import AGENT_POOL_MAX, CHAT_APPS_POOL_MAX
    from kazma_core.db.postgres_pool import shared_pool_max

    shared = shared_pool_max()
    pools = [("the shared pool", shared), ("its space half", shared),
             ("the chat apps' checkpointer", CHAT_APPS_POOL_MAX), ("its space half", CHAT_APPS_POOL_MAX),
             ("the agent's checkpointer", AGENT_POOL_MAX), ("its space half", AGENT_POOL_MAX)]
    mirror = _mirror_address()
    if mirror:
        from kazma_core.db.availability import kazma_database

        on_server = kazma_database(mirror, or_its_server=True, by_identity=True)
        if on_server and not kazma_database(mirror, by_identity=True):
            from kazma_core.memory.state_backend import MIRROR_POOL_MAX

            pools.append(("the memory mirror's pool", MIRROR_POOL_MAX))
    return pools


def _mirror_address() -> str:
    try:
        from kazma_core.memory.backends import get_backends_cfg
    except ImportError:  # memory is an optional part
        return ""
    state = get_backends_cfg().get("state") or {}
    if str(state.get("provider") or "").lower() not in ("postgres", "postgresql", "pg"):
        return ""
    return str(state.get("url") or "").strip()


def _connection_budget(url: str) -> Budget:
    """The armed pools against what the server at *url* allows, read now:
    ``max_connections`` less the reserved slots and the connections other
    databases hold. Raises what the driver raises."""
    from kazma_core.db.row_security import _owner_connect

    with _owner_connect(url, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT current_setting('max_connections')::int AS most, "
            "current_setting('superuser_reserved_connections')::int "
            "+ COALESCE(NULLIF(current_setting('reserved_connections', true), ''), '0')::int AS reserved, "
            "(SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend' "
            "AND datname IS DISTINCT FROM current_database())::int AS others")
        row = cur.fetchone()
    most, reserved, others = (row["most"], row["reserved"], row["others"]) if isinstance(row, dict) else row
    return Budget(_armed_pools(), HEADROOM, int(most), int(reserved), int(others))


# ── arming at start ──────────────────────────────────────────────────────


def _failures() -> tuple[type[BaseException], ...]:
    """What arming or putting the rules back can meet: a store's errors
    (Postgres, SQLite, the file system, a pool not there), the identity
    store unread. A programming error still surfaces."""
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.spaces.identity import IdentityError, IdentityUnavailable

    return (*store_errors(), IdentityError, IdentityUnavailable)


def _known_spaces() -> set[str]:
    from kazma_core.spaces import identity
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    return set(identity.read_registry().get("spaces") or {}) | {OWNER_SPACE_ID}


def _not_armed(why: str, detail: Iterable[str] = ()) -> Arming:
    """Wanted and not armed: said at WARNING, and the alert (an open
    problem) -- an install that was armed and is not now looks like this
    (decision 3)."""
    lines = [d for d in detail if d]
    logger.warning("[spaces] the second lock is NOT armed: %s%s", why,
                   "".join(f"\n  - {line}" for line in lines[:20]))
    from kazma_core.observability.ops_alerts import alert  # never raises

    detail = why + (f": {'; '.join(lines[:5])}" if lines else "")
    alert("spaces.second_lock_not_armed", "Spaces' second lock is not armed", detail, severity="error")
    return _record(Arming(armed=False, wanted=True, why=why, detail=lines))


def arm_at_start(url: str | None = None) -> Arming:
    """Arm the second lock now, at the server's start, when :func:`wanted`
    and everything it needs holds; else say why. Never raises: a start
    goes on with the first lock alone. Blocking (Postgres): call it off the
    loop, as the server's start does."""
    from kazma_core.db.backend import get_database_url

    address = url if url is not None else (get_database_url() or "")
    if not wanted():
        return _record(Arming(why=f"{SWITCH} is not set"))
    if not address.startswith(("postgres://", "postgresql://")):
        return _not_armed("Kazma's database is not Postgres: there is no second lock")
    try:
        import psycopg  # noqa: F401 - the rules and the proof need the driver
    except ImportError:
        return _not_armed("the Postgres driver (psycopg) is not installed: kazma update --reinstall -y")
    from kazma_core.spaces.scope import enforced_by_switch

    if not enforced_by_switch():
        return _not_armed("Spaces is not enforced: the second lock arms only once Spaces is on "
                          "(kazma spaces migrate --switch-on), at the next start")
    try:
        return _arm_now(address)
    except _failures() as exc:  # a start goes on with the first lock alone, said
        from kazma_core.errors import described_error

        return _not_armed(described_error("the second lock could not be put in place", exc))


def _arm_now(url: str) -> Arming:
    from kazma_core.db import row_security

    done = row_security.apply(url)
    if not done.complete:
        return _not_armed("its rules are not all in place", [done.refused, *done.unresolved,
                                                             *(f"{t}: not taken in time" for t in done.left)])
    if done.not_backfilled:
        return _not_armed("the checkpoints were not given their threads' spaces", [done.not_backfilled])
    proof = row_security.prove(url, _known_spaces())
    if not proof.holds:
        return _not_armed("the proof does not hold", [
            *(f"{f.subject}: {f.problem}" for f in proof.findings if f.blocking),
            *(f"{s.table}: {s.rows} row(s) of {s.space!r} ({s.why})" for s in proof.strays),
            *proof.failed, *proof.copies])
    budget = _connection_budget(url)
    if not budget.fits:
        return _not_armed("its pools would not fit the server's connections", [
            budget.words(), "lower KAZMA_PG_POOL_MAX or raise the server's max_connections"])
    try:
        row_security.arm()
    except row_security.ArmingRefused as exc:  # Spaces switched off while this ran
        return _not_armed(str(exc))
    logger.info("[spaces] the second lock is armed: each space's rows are held apart by Postgres too (%s)",
                budget.words())
    global _armed_on
    _armed_on = url
    return _record(Arming(armed=True, wanted=True, detail=[budget.words(), *proof.notes]))


# ── Spaces switched off at run time ──────────────────────────────────────


def spaces_switched_off() -> None:
    """Spaces was switched off while this process runs: the second lock is
    disarmed with it (see the module's docstring for why not refused). It
    arms again only at a start with Spaces on."""
    from kazma_core.db import row_security

    if not row_security.disarm():
        return
    logger.warning("[spaces] Spaces was switched off: the second lock is disarmed with it. Every statement is "
                   "the install's again; it arms again only at a start with Spaces on")
    global _armed_on
    _armed_on = ""
    with _last_lock:
        _last.armed = False
        _last.disarmed = "Spaces was switched off"


# ── a restore of the shared tables while armed ───────────────────────────

_look_lock = threading.Lock()
_look_thread: threading.Thread | None = None
_looking = False
_looked_at = -1e9


def space_right_refused(exc: BaseException) -> None:
    """A space's statement was refused for a right while armed: when the
    space role lost its rights (a restore), put them back. Cheap and never
    raising on the caller's path: the look runs in a thread of its own."""
    from kazma_core.db import row_security

    if row_security.armed() and getattr(exc, "sqlstate", None) == "42501":
        look_after_restore("a space's statement was refused a right")


def look_after_restore(reason: str) -> bool:
    """Check the rules once, off the caller's path, when armed; put the
    rights back with a whole ``apply`` when they are missing. At most once a
    minute and one at a time; True when a look was started."""
    from kazma_core.db import row_security

    global _looking, _looked_at, _look_thread
    # Only a process this module armed at its start, on the database it armed
    # on: a lock armed by hand (the tests' seam) puts nothing anywhere.
    url = _armed_on
    if not url or not row_security.armed():
        return False
    with _look_lock:
        if _looking or time.monotonic() - _looked_at < _LOOK_EVERY_S:
            return False
        _looking = True
    _look_thread = threading.Thread(target=_look, args=(reason, url), name="kazma-second-lock-look", daemon=True)
    _look_thread.start()
    return True


def _wait_for_look(timeout: float) -> bool:
    """Wait for the running look, if any; True once none runs."""
    thread = _look_thread
    if thread is not None:
        thread.join(timeout)
    return thread is None or not thread.is_alive()


def _look(reason: str, url: str) -> None:
    global _looking, _looked_at
    try:
        _put_back(reason, url)
    finally:
        with _look_lock:
            _looking = False
            _looked_at = time.monotonic()


def _put_back(reason: str, address: str) -> list[str]:
    """The rules checked as the owner in the database at *address* (the one
    the start armed on) and, when something is missing, put back by a whole
    ``apply`` (the checkpoints' backfill included); what was missing. Said at
    WARNING when put back, the alert when not."""
    from kazma_core.db import row_security

    try:
        missing = [f"{f.subject}: {f.problem}" for f in row_security.check(address) if f.blocking]
        if not missing:
            return []
        done = row_security.apply(address)
    except _failures() as exc:  # said, as the alert, below
        from kazma_core.errors import described_error

        _not_in_place(reason, [described_error("the rules could not be read or put back", exc)])
        return [reason]
    if done.complete and not done.not_backfilled:
        logger.warning("[spaces] the second lock's rights were missing (%s: %d, e.g. %s; a restore of the shared "
                       "tables takes them) and are put back", reason, len(missing), missing[0])
        return missing
    _not_in_place(reason, [done.refused, done.not_backfilled, *done.unresolved,
                           *(f"{t}: not taken in time" for t in done.left)])
    return missing


def _not_in_place(reason: str, detail: list[str]) -> None:
    lines = [d for d in detail if d]
    logger.warning("[spaces] the second lock's rights are missing and were not put back (%s): %s", reason,
                   "; ".join(lines))
    from kazma_core.observability.ops_alerts import alert  # never raises

    alert("spaces.second_lock_not_in_place", "Spaces' second lock lost its rights", "; ".join(lines[:5]) or reason,
          severity="error")


def _reset_for_tests() -> None:
    global _looking, _looked_at, _last, _armed_on
    _armed_on = ""
    with _look_lock:
        _looking, _looked_at = False, -1e9
    with _last_lock:
        _last = Arming()
