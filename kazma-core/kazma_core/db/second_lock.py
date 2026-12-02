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
  off always meant: the install's door, as before Spaces. An install that
  was armed and is not now is said (decision 3): the alert
  ``spaces.second_lock_disarmed`` and an open problem until a start arms
  it again.
* **A restore of the shared tables** takes the space role's rights on them
  (a restore makes the tables again, and no Kazma dump carries the
  rights). A space's statement then fails with "permission
  denied"; :func:`space_right_refused` checks the rules once (at most once
  a minute, one at a time, off the caller's path) and, when rights are
  missing, puts them back with a whole ``apply``. The memory mirror's
  "went back" probe asks the same (:func:`look_after_restore`).
* **Every 15 minutes while armed** the maintenance cadence reads the rules
  again (:func:`check_rules`): a role, a policy, a right or row security
  changed by hand opens nothing that a refused statement would show, so
  only a reading finds it. Whatever is missing is put back by a whole
  ``apply`` and said (``spaces.second_lock_put_back``); not put back whole,
  the alert ``spaces.second_lock_not_in_place`` and an open problem. The
  lock is never disarmed for it: a space's statement that its rules no
  longer allow is refused, the safe side, and the next start arms only
  once ``apply`` and the proof hold again.

**What a second person waits for** (:func:`precondition`, the row
``second_lock`` of ``spaces.preconditions``): on Postgres, a new account is
refused until the lock is armed (its proof held at the start) and its rules
are in place now. The server answers from its own state; a command run
beside it (``kazma spaces migrate --check``) reads the record the server
keeps of it (:data:`RECORD_FILE`). On SQLite it does not apply.

Nothing here reads a request; the scripts and commands that never prime the
switch (``kazma ask``, ``acp``, ``mcp``, migrations, soaks) are not armed
(design #49).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = [
    "RECORD_FILE",
    "SWITCH",
    "Arming",
    "Budget",
    "arm_at_start",
    "check_rules",
    "look_after_restore",
    "open_problem",
    "precondition",
    "read_record",
    "record_path",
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
#: The alert when an armed lock was disarmed while Kazma ran (Spaces off).
DISARMED_ALERT = "spaces.second_lock_disarmed"
#: The alert when, armed, something of its rules was missing and was put back.
PUT_BACK_ALERT = "spaces.second_lock_put_back"

#: The server's record of its arming, in the data folder: what a command run
#: beside it (``kazma spaces migrate --check``) reads. Never the database's
#: address.
RECORD_FILE = "second_lock.json"

#: How often a refused right makes the rules be checked again, at most.
_LOOK_EVERY_S = 60.0

#: Why the lock is not armed, as a code (:attr:`Arming.reason`): what closes
#: each is :data:`_CLOSES`.
OFF, NOT_POSTGRES, SPACES_OFF, NO_DRIVER, FAILED, RULES, BACKFILL, PROOF, BUDGET, REFUSED = (
    "off", "not_postgres", "spaces_off", "no_driver", "failed", "rules", "backfill", "proof", "budget", "refused")

_RELOAD = "then reload Kazma when it is idle (kazma_guard.py --reload --when-idle): it arms at the start"
#: The whole way to arm it, in order (the Spaces guide, "The second lock on Postgres").
ARM_STEPS = ("The role kazma_space (kazma setup postgres), then " + SWITCH + "=1 in the install's .env with "
             "Spaces on, " + _RELOAD + ", and its log says why if not (the Spaces guide, 'The second lock on "
             "Postgres').")
_CLOSES = {
    OFF: ARM_STEPS,
    NOT_POSTGRES: ("Take " + SWITCH + " out of the install's .env and reload Kazma when it is idle: on SQLite the "
                    "first lock is the one every install has."),
    SPACES_OFF: "Switch Spaces on (kazma spaces migrate --switch-on), " + _RELOAD + ".",
    NO_DRIVER: "kazma update --reinstall -y, " + _RELOAD + ".",
    FAILED: "python scripts/row_security.py apply, then prove, says what stops it; " + _RELOAD + ".",
    RULES: "python scripts/row_security.py apply, then prove, says what stops it; " + _RELOAD + ".",
    BACKFILL: "python scripts/row_security.py apply, then prove, says what stops it; " + _RELOAD + ".",
    PROOF: "python scripts/row_security.py prove lists each row or table to fix first; " + _RELOAD + ".",
    BUDGET: "Lower KAZMA_PG_POOL_MAX or raise the server's max_connections, " + _RELOAD + ".",
    REFUSED: "Switch Spaces on, " + _RELOAD + ".",
}
_DISARMED_CLOSES = "Spaces is off: switch it on (kazma spaces migrate --switch-on), " + _RELOAD + "."
_MISSING_CLOSES = ("python scripts/row_security.py check lists what is missing; Kazma puts it back by itself "
                   "at its next look (every 15 minutes) when it can, else python scripts/row_security.py apply "
                   "as the tables' owner.")


@dataclass
class Arming:
    """What the last arming at start found, and what happened since: the
    precondition, the open problem, ``kazma doctor`` and the record read it."""

    armed: bool = False
    wanted: bool = False
    #: Why the lock is not armed, in words; "" when it is, or not wanted.
    why: str = ""
    detail: list[str] = field(default_factory=list)
    at: float = 0.0
    #: Set once Spaces was switched off at run time and the lock with it.
    disarmed: str = ""
    #: Why the lock is not armed, as a code (``OFF``, ``SPACES_OFF``, ...).
    reason: str = ""
    #: Armed, and a look found its rules missing and could not put them back:
    #: what is missing, in words; "" once put back.
    rules_missing: str = ""
    #: When the condition it is in began (the start, a disarm, rules missing).
    since: float = 0.0


_last = Arming()
#: The database this process armed on (never in ``Arming``: its password
#: must not reach a repr); "" while not armed by :func:`arm_at_start`.
_armed_on = ""
_last_lock = threading.Lock()


def _last_arming() -> Arming:
    """What this process's start decided, and what happened since."""
    with _last_lock:
        return Arming(**{**asdict(_last), "detail": list(_last.detail)})


def _record(state: Arming, *, keep: bool = False) -> Arming:
    """This process's state from now; *keep* also writes the record a
    command beside the server reads (:func:`read_record`)."""
    global _last
    state.at = state.since = time.time()
    with _last_lock:
        _last = state
    if keep:
        _keep(state)
    return state


def _changed(**changes: object) -> Arming:
    """Change this process's state in place, kept in the record: a change at
    run time (a disarm, rules missing or put back)."""
    with _last_lock:
        for name, value in changes.items():
            setattr(_last, name, value)
        state = Arming(**{**asdict(_last), "detail": list(_last.detail)})
    _keep(state)
    return state


def record_path() -> Path:
    """``<data dir>/second_lock.json``. Asking makes no folder."""
    from kazma_core.paths import data_dir

    return Path(data_dir(create=False)) / RECORD_FILE


def _keep(state: Arming) -> None:
    """Write the record (atomic). A failure is said and changes nothing
    else: the server's own answers come from its memory."""
    target = record_path()
    try:
        from kazma_core.atomic_files import atomic_write_text

        atomic_write_text(target, json.dumps({**asdict(state), "pid": os.getpid()}, ensure_ascii=False,
                                             indent=1) + "\n")
    except OSError as exc:
        logger.warning("[spaces] the second lock's state could not be kept in %s (%s): kazma spaces migrate "
                       "--check reads it there", target, type(exc).__name__)


def read_record(path: Path | str | None = None) -> Arming | None:
    """The state the server last kept (:data:`RECORD_FILE`); None when it
    kept none. ``ValueError`` when the file is there and is not a record.
    Blocking."""
    target = Path(path) if path is not None else record_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    names = {f.name: f.type for f in fields(Arming)}
    if not isinstance(data, dict) or not all(name in data for name in names):
        raise ValueError(f"{target} is not the second lock's record")
    kept = {name: data[name] for name in names}
    if not (isinstance(kept["armed"], bool) and isinstance(kept["wanted"], bool)
            and isinstance(kept["detail"], list) and all(isinstance(kept[n], (int, float)) for n in ("at", "since"))
            and all(isinstance(kept[n], str) for n in ("why", "disarmed", "reason", "rules_missing"))):
        raise ValueError(f"{target} is not the second lock's record")
    kept["detail"] = [str(line) for line in kept["detail"]]
    return Arming(**kept)


def wanted(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the owner's switch asks for the lock (:data:`SWITCH`)."""
    env = os.environ if environ is None else environ
    return (env.get(SWITCH) or "").strip().lower() in _ON


def _database_url() -> str:
    """Kazma's own database's address (the seam the tests take)."""
    from kazma_core.db.backend import get_database_url

    return get_database_url() or ""


def _is_postgres(address: str) -> bool:
    return address.startswith(("postgres://", "postgresql://"))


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


def _not_armed(reason: str, why: str, detail: Iterable[str] = (), *, keep: bool = True) -> Arming:
    """Wanted and not armed: said at WARNING, and the alert (an open
    problem) -- an install that was armed and is not now looks like this
    (decision 3)."""
    # Plain text: a described error is a str of its own kind, and the state
    # is copied and kept as JSON.
    why = str(why)
    lines = [str(d) for d in detail if d]
    logger.warning("[spaces] the second lock is NOT armed: %s%s", why,
                   "".join(f"\n  - {line}" for line in lines[:20]))
    from kazma_core.observability.ops_alerts import alert  # never raises

    detail = why + (f": {'; '.join(lines[:5])}" if lines else "")
    alert("spaces.second_lock_not_armed", "Spaces' second lock is not armed", detail, severity="error")
    return _record(Arming(armed=False, wanted=True, why=why, detail=lines, reason=reason), keep=keep)


def arm_at_start(url: str | None = None) -> Arming:
    """Arm the second lock now, at the server's start, when :func:`wanted`
    and everything it needs holds; else say why. Never raises: a start
    goes on with the first lock alone. On Postgres what it decided is kept
    in the record (:data:`RECORD_FILE`), armed or not, asked for or not.
    Blocking (Postgres): call it off the loop, as the server's start does."""
    address = url if url is not None else _database_url()
    postgres = _is_postgres(address)
    if not wanted():
        return _record(Arming(why=f"{SWITCH} is not set", reason=OFF), keep=postgres)
    if not postgres:
        return _not_armed(NOT_POSTGRES, "Kazma's database is not Postgres: there is no second lock", keep=False)
    from kazma_core.spaces.scope import enforced_by_switch

    if not enforced_by_switch():
        return _not_armed(SPACES_OFF, "Spaces is not enforced: the second lock arms only once Spaces is on "
                                      "(kazma spaces migrate --switch-on), at the next start")
    try:
        import psycopg  # noqa: F401 - the rules and the proof need the driver
    except ImportError:
        return _not_armed(NO_DRIVER, "the Postgres driver (psycopg) is not installed: kazma update --reinstall -y")
    try:
        return _arm_now(address)
    except _failures() as exc:  # a start goes on with the first lock alone, said
        from kazma_core.errors import described_error

        return _not_armed(FAILED, described_error("the second lock could not be put in place", exc))


def _arm_now(url: str) -> Arming:
    from kazma_core.db import row_security

    done = row_security.apply(url)
    if not done.complete:
        return _not_armed(RULES, "its rules are not all in place", [
            done.refused, *done.unresolved, *(f"{t}: not taken in time" for t in done.left)])
    if done.not_backfilled:
        return _not_armed(BACKFILL, "the checkpoints were not given their threads' spaces", [done.not_backfilled])
    proof = row_security.prove(url, _known_spaces())
    if not proof.holds:
        return _not_armed(PROOF, "the proof does not hold", [
            *(f"{f.subject}: {f.problem}" for f in proof.findings if f.blocking),
            *(f"{s.table}: {s.rows} row(s) of {s.space!r} ({s.why})" for s in proof.strays),
            *proof.failed, *proof.copies])
    budget = _connection_budget(url)
    if not budget.fits:
        return _not_armed(BUDGET, "its pools would not fit the server's connections", [
            budget.words(), "lower KAZMA_PG_POOL_MAX or raise the server's max_connections"])
    try:
        row_security.arm()
    except row_security.ArmingRefused as exc:  # Spaces switched off while this ran
        return _not_armed(REFUSED, str(exc))
    logger.info("[spaces] the second lock is armed: each space's rows are held apart by Postgres too (%s)",
                budget.words())
    global _armed_on
    _armed_on = url
    return _record(Arming(armed=True, wanted=True, detail=[budget.words(), *proof.notes]), keep=True)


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
    now = time.time()
    _changed(armed=False, disarmed="Spaces was switched off", since=now, rules_missing="")
    # An install that was armed and is not now is said (decision 3): the
    # alert, and the open problem until a start arms it again.
    from kazma_core.observability.ops_alerts import alert  # never raises

    alert("spaces.second_lock_disarmed", "Spaces' second lock was disarmed",
          f"Spaces was switched off at {datetime.fromtimestamp(now, UTC):%Y-%m-%d %H:%M} UTC while Kazma ran: "
          "every statement is the install's again. It arms again only at a start with Spaces on.",
          severity="warn")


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


#: The reason the maintenance cadence's look gives.
CADENCE_LOOK = "the 15-minute check of its rules"


def check_rules() -> list[str] | None:
    """The maintenance cadence's look at the armed rules (every 15 minutes):
    what was missing and put back, or not; None when no look ran (not armed
    by this process's start, or a look already running). A drifted rule --
    row security switched off, a policy or the role changed by hand -- opens
    rows to a space that no refused statement would show; only a reading
    finds it. Blocking: the sweeps run off the loop."""
    from kazma_core.db import row_security

    global _looking, _looked_at
    url = _armed_on
    if not url or not row_security.armed():
        return None
    with _look_lock:
        if _looking:
            return None
        _looking = True
    try:
        return _put_back(CADENCE_LOOK, url)
    finally:
        with _look_lock:
            _looking = False
            _looked_at = time.monotonic()


def _put_back(reason: str, address: str) -> list[str]:
    """The rules checked as the owner in the database at *address* (the one
    the start armed on) and, when something is missing, put back by a whole
    ``apply`` (the checkpoints' backfill included); what was missing. Said at
    WARNING and as ``spaces.second_lock_put_back`` when put back, the alert
    ``spaces.second_lock_not_in_place`` (and the open problem) when not. The
    lock stays armed either way: what its rules no longer allow is refused."""
    from kazma_core.db import row_security

    try:
        missing = [f"{f.subject}: {f.problem}" for f in row_security.check(address) if f.blocking]
        if not missing:
            if _last_arming().rules_missing:
                _changed(rules_missing="")  # put back by hand since the last look
            return []
        done = row_security.apply(address)
    except _failures() as exc:  # said, as the alert, below
        from kazma_core.errors import described_error

        _not_in_place(reason, [described_error("the rules could not be read or put back", exc)])
        return [reason]
    if done.complete and not done.not_backfilled:
        logger.warning("[spaces] the second lock's rules were missing (%s: %d, e.g. %s; a restore of the shared "
                       "tables takes the rights, a hand edit the rest) and are put back", reason, len(missing),
                       missing[0])
        _changed(rules_missing="")
        from kazma_core.observability.ops_alerts import alert  # never raises

        alert("spaces.second_lock_put_back", "Spaces' second lock's rules were put back",
              f"{reason}: {len(missing)} missing or changed, put back by a whole apply: {'; '.join(missing[:5])}",
              severity="warn")
        return missing
    _not_in_place(reason, [done.refused, done.not_backfilled, *done.unresolved,
                           *(f"{t}: not taken in time" for t in done.left)])
    return missing


def _not_in_place(reason: str, detail: list[str]) -> None:
    lines = [str(d) for d in detail if d]
    logger.warning("[spaces] the second lock's rights are missing and were not put back (%s): %s", reason,
                   "; ".join(lines))
    said = "; ".join(lines[:5]) or reason
    before = _last_arming()
    _changed(rules_missing=f"{reason}: {said}", since=before.since if before.rules_missing else time.time())
    from kazma_core.observability.ops_alerts import alert  # never raises

    alert("spaces.second_lock_not_in_place", "Spaces' second lock lost its rights", said, severity="error")


# ── what is open, and what a second person waits for ─────────────────────


def open_problem() -> tuple[str, str, float, str] | None:
    """This process's open problem with the lock, as (the alert's key, what,
    since, what closes it), or None: asked for and not armed at the start,
    disarmed while running, or armed with its rules not put back (decision
    3). The Dashboard's list of open problems reads it each time, so it
    leaves by itself. A process that never ran :func:`arm_at_start` (a
    command, a test) has none."""
    state = _last_arming()
    if not state.at:
        return None
    if state.armed:
        if state.rules_missing:
            return NOT_IN_PLACE_ALERT, state.rules_missing, state.since, _MISSING_CLOSES
        return None
    if state.disarmed:
        return DISARMED_ALERT, f"{state.disarmed} while Kazma ran", state.since, _DISARMED_CLOSES
    if state.wanted:
        lines = "; ".join(state.detail[:5])
        return (NOT_ARMED_ALERT, state.why + (f": {lines}" if lines else ""), state.since,
                _CLOSES.get(state.reason, ARM_STEPS))
    return None


def _when(at: float) -> str:
    return f"{datetime.fromtimestamp(at, UTC):%Y-%m-%d %H:%M} UTC" if at else "an unknown time"


def _role_words(address: str) -> str:
    """What the space role lacks in the catalog, as a sentence to add to
    what closes the precondition; "" when it is in place or the catalog
    cannot be read (the reason already said stands)."""
    try:
        from kazma_core.db import row_security

        role = [f for f in row_security.check(address) if f.subject == row_security.SPACE_ROLE]
    except (*_failures(), ImportError):
        return ""
    return f" It needs the role {row_security.SPACE_ROLE} ({role[0].problem}): {role[0].fix}." if role else ""


def precondition(url: str | None = None) -> tuple[bool, str, str, bool]:
    """S1-33's row ``second_lock``: (holds, what was found, what closes it,
    applies). Asked before each new account once Spaces is on, never at the
    switch: on Postgres a second person is let in only while the lock is
    armed -- its whole ``apply`` and its proof held at Kazma's start -- and
    its rules are in place now (``row_security.check``, read as the owner).
    The server answers from its own state; any other process from the
    record the server keeps. On SQLite it does not apply: the first lock is
    the one every install has. Reads only; blocking (Postgres)."""
    address = url if url is not None else _database_url()
    if not _is_postgres(address):
        return (True, "does not apply: Kazma's database is not Postgres, so there is no second lock; Kazma's own "
                      "checks (the first lock) hold each space apart", "", False)
    from kazma_core.db import row_security

    here = _last_arming()
    if here.at:
        state, said = here, f"this server's start at {_when(here.at)}"
        if state.armed and not row_security.armed():
            return False, f"armed at {said}, and no longer armed in this process", ARM_STEPS, True
    else:
        state = read_record()
        if state is None:
            return (False, "no start of Kazma has said whether it is armed (nothing is kept in "
                           f"{RECORD_FILE} yet)", ARM_STEPS + _role_words(address), True)
        said = f"Kazma's start at {_when(state.at)}, as it kept it"
    if not state.armed:
        if state.disarmed:
            return False, f"{state.disarmed} at {_when(state.since)}: the lock is disarmed", _DISARMED_CLOSES, True
        if not state.wanted:
            return False, f"the switch is off: {SWITCH} was not set at {said}", ARM_STEPS + _role_words(address), True
        return (False, f"not armed at {said}: {state.why}",
                _CLOSES.get(state.reason, ARM_STEPS) + _role_words(address), True)
    if state.rules_missing:
        return False, f"armed, and its rules are not all in place ({state.rules_missing})", _MISSING_CLOSES, True
    now = [f"{f.subject}: {f.problem}" for f in row_security.check(address) if f.blocking]
    if now:
        return (False, f"armed at {said}, and {len(now)} of its rules differ now: {'; '.join(now[:3])}",
                _MISSING_CLOSES, True)
    return True, f"armed at {said}, its proof held then, and its rules are in place now", "", True


def _reset_for_tests() -> None:
    """This process as if it never started a server: no state, and no record
    in the (test session's) data folder for a later test to read."""
    global _looking, _looked_at, _last, _armed_on
    _armed_on = ""
    with _look_lock:
        _looking, _looked_at = False, -1e9
    with _last_lock:
        _last = Arming()
    try:
        record_path().unlink(missing_ok=True)
    except OSError:
        logger.debug("[spaces] the second lock's record could not be removed", exc_info=True)
