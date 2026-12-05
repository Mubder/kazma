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
  again (:func:`check_rules`). A drift is not always refused: row security
  switched off, a second permissive policy, a right PUBLIC holds, or
  SUPERUSER or BYPASSRLS on the space role OPENS a space's rows to the
  others, and no refused statement shows it -- only a reading finds it, so
  until the next look (at most 15 minutes) it stays open. The look puts
  Kazma's own pieces back by a whole ``apply``, takes away what opens rows
  and Kazma can remove as the owner (``row_security.remove_opening``),
  then reads the rules again: only a clean reading is said as put back
  (``spaces.second_lock_put_back``); anything still there is the alert
  ``spaces.second_lock_not_in_place`` and an open problem (review H1). The
  lock is never disarmed for it: what its rules no longer allow is refused,
  and the next start arms only once ``apply`` and the proof hold again.
  While Kazma's database is away the look does not run: the outage is said
  as the outage (``db.availability``, §44), never as lost rights (M1).
* **A start without the switch** writes over an armed record: when the
  start before was armed (or its record cannot be read), or Spaces is on
  with accounts besides the owner's -- the switch read from the settings
  store, never this process's own reading -- it is the alert
  ``spaces.second_lock_not_armed`` and an open problem, never a silent
  "off" (review H2, decision 3). A switch or accounts that cannot be read
  are said as well (:data:`SWITCH_UNREAD`) and read again by the 15-minute
  look.

**What a second person waits for** (:func:`precondition`, the row
``second_lock`` of ``spaces.preconditions``): on Postgres, a new account is
refused until the lock is armed (its proof held at the start) and its rules
are in place now. The server answers from its own state; a command run
beside it (``kazma spaces migrate --check``) reads the record the server
keeps of it (:data:`RECORD_FILE`). On SQLite it does not apply. ``kazma
doctor`` says from the same record, read-only, whether the running Kazma
armed it (:func:`running_kazma`).

**When Kazma's own schema cannot be made to compare with** (the reference,
``db.reference_schema``: no CREATEDB, no vector template, a template that
is not a superuser's), the cause is passed on as its code
(``row_security.REFERENCE_REASONS``) -- by the arming, the look and the
precondition -- so the People page and the Dashboard say it in English and
Arabic instead of "the proof does not hold".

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
from typing import NamedTuple

logger = logging.getLogger(__name__)

__all__ = [
    "RECORD_FILE",
    "SWITCH",
    "Arming",
    "Budget",
    "OpenProblem",
    "Running",
    "arm_at_start",
    "check_rules",
    "look_after_restore",
    "open_problem",
    "precondition",
    "read_record",
    "record_path",
    "running_kazma",
    "space_right_refused",
    "spaces_switched_off",
    "wanted",
]

#: The owner's switch: ``1`` arms the lock at the next start with Spaces on.
SWITCH = "KAZMA_PG_ROW_SECURITY"
_ON = ("1", "true", "yes", "on")

#: Kazma's sign-ins beside its pools: the health probe and the availability
#: prober, the identity reads, a backup's ``pg_dump``, a restore drill, the
#: CLI and ``kazma doctor``, and the second lock's reference (made once a
#: process in a scratch database, one maker's pool at a time, none larger
#: than ``MIRROR_POOL_MAX``). Counted in the budget, never pooled.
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
#: The switch is not set at a start that follows an armed one, or while
#: Spaces is on with people in it: off, and said (review H2).
SWITCH_GONE = "switch_gone"
#: The switch is not set, and whether Spaces is on with people in it could
#: not be read at the start (the settings store not answering): said, never
#: read as off, and settled by the next 15-minute look that can read it.
SWITCH_UNREAD = "switch_unread"
#: The reasons a start without the switch is said for.
_WITHOUT_SWITCH = (SWITCH_GONE, SWITCH_UNREAD)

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
    SWITCH_GONE: ("Put " + SWITCH + "=1 back in the install's .env, " + _RELOAD + ". Until then each space's rows "
                  "are held apart by Kazma's own checks alone."),
    SWITCH_UNREAD: ("Kazma reads it again at its next look (every 15 minutes) once its settings database answers; "
                    "if people are in Spaces, put " + SWITCH + "=1 back in the install's .env, " + _RELOAD + "."),
}
#: Why Kazma's own schema could not be made beside the real one to compare
#: with (``row_security.REFERENCE_REASONS``): the proof, the look and the
#: precondition pass the code on, so the page says the cause, not "the proof
#: does not hold" (the merge review's Low).
_AGAIN = ("Then, armed, Kazma tries again at its next check (within 15 minutes); not armed, reload Kazma when it "
          "is idle (kazma_guard.py --reload --when-idle): it arms at the start.")
_REFERENCE_CLOSES = {
    "reference_no_createdb": ("Give Kazma's database login CREATEDB: kazma setup postgres runs "
                              "deploy/postgres/kazma_app_role.sql, which gives it. " + _AGAIN),
    "reference_no_template": ("As the database superuser, run deploy/postgres/kazma_vector_template.sql once on "
                              "this server (pgvector's table is compared, and only a superuser makes pgvector). "
                              + _AGAIN),
    "reference_template": ("As the database superuser, drop kazma_vector_template (ALTER DATABASE "
                           "kazma_vector_template IS_TEMPLATE false; DROP DATABASE kazma_vector_template) and run "
                           "deploy/postgres/kazma_vector_template.sql again. " + _AGAIN),
    "reference_no_role": ("The role kazma_space does not exist on the database server: as the superuser, run "
                          "deploy/postgres/kazma_app_role.sql (kazma setup postgres does). " + _AGAIN),
    "reference_failed": "python scripts/row_security.py check says what failed (kazma.log too); fix it. " + _AGAIN,
}
_CLOSES.update(_REFERENCE_CLOSES)
_DISARMED_CLOSES = "Spaces is off: switch it on (kazma spaces migrate --switch-on), " + _RELOAD + "."
#: What closes rules a look found missing and could not put back. It must
#: stay true when read later: the look runs again every 15 minutes, but it
#: only puts Kazma's own pieces back and takes away, as the tables' owner,
#: what opens a space's rows; anything else stays until someone fixes it
#: (the merge review's Low: "Kazma puts it back by itself" was read as all).
_MISSING_CLOSES = ("Kazma's check every 15 minutes tries again, but it only puts Kazma's own pieces back and takes "
                   "away, as the tables' owner, what opens a space's rows; what it could not put back stays until "
                   "it is fixed by hand. python scripts/row_security.py check lists it; as the tables' owner, drop "
                   "what is not Kazma's, then python scripts/row_security.py apply puts Kazma's own back.")
#: What closes rules that differ now, before a look has read them.
_DIFFER_CLOSES = ("Kazma's next check (within 15 minutes) puts Kazma's own pieces back and takes away, as the "
                  "tables' owner, what opens a space's rows; anything else stays until it is fixed by hand. "
                  "python scripts/row_security.py check lists them.")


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
    #: Read from the record: the process that kept it (``pid``, ``started``,
    #: ``stamp``, ``process_start.own_fields``); empty in memory.
    writer: dict = field(default_factory=dict)
    #: What the problem names (a table, a view, a function, a role): data the
    #: page shows beside the catalog's sentence for :attr:`reason`.
    names: list[str] = field(default_factory=list)
    #: Armed, with :attr:`rules_missing`: why its rules could not be read
    #: whole, as a code, when Kazma's own schema could not be made to compare
    #: with (``row_security.REFERENCE_REASONS``); "" otherwise.
    cause: str = ""


#: A field a record kept by an older Kazma may lack.
_OPTIONAL = ("writer", "names", "cause")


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
    command beside the server reads (:func:`read_record`). Written under the
    state's lock, so the record is never an older state than memory (L1)."""
    global _last
    state.at = state.since = time.time()
    with _last_lock:
        _last = state
        if keep:
            _keep(state)
    return state


def _changed(**changes: object) -> Arming:
    """Change this process's state in place, kept in the record: a change at
    run time (a disarm, rules missing or put back). The record is written
    under the state's lock: a look racing a switch-off cannot leave the
    older state on disk (review L1)."""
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
        from kazma_core import process_start
        from kazma_core.atomic_files import atomic_write_text

        kept = {k: v for k, v in asdict(state).items() if k != "writer"}
        atomic_write_text(target, json.dumps({**kept, **process_start.own_fields()}, ensure_ascii=False,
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
    names = {f.name for f in fields(Arming)} - set(_OPTIONAL)
    if not isinstance(data, dict) or not all(name in data for name in names):
        raise ValueError(f"{target} is not the second lock's record")
    kept = {name: data[name] for name in names}
    kept["writer"] = {k: data[k] for k in ("pid", "started", "stamp") if k in data}
    named = data.get("names", [])
    if not isinstance(named, list):
        raise ValueError(f"{target} is not the second lock's record")
    kept["names"] = [str(n) for n in named]
    kept["cause"] = data.get("cause", "")
    if not (isinstance(kept["armed"], bool) and isinstance(kept["wanted"], bool) and isinstance(kept["cause"], str)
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
            "(SELECT count(*) FROM pg_catalog.pg_stat_activity WHERE backend_type = 'client backend' "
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


def _switch_gone(*, before_too: bool = True) -> tuple[str, str]:
    """Why a start without the switch is said (decision 3), as (reason, why),
    or ("", ""): the start before kept an armed record, or Spaces is on with
    accounts besides the owner's. The previous record is read before this
    start writes over it (*before_too*), and the switch from the settings
    store itself (this process may not have read it yet). Unknown is never
    "off": a record that cannot be read is :data:`SWITCH_GONE`; a switch or
    accounts that cannot be read, :data:`SWITCH_UNREAD`."""
    if before_too:
        try:
            before = read_record()
        except (OSError, ValueError) as exc:
            return SWITCH_GONE, (f"{SWITCH} is not set, and the record of the start before ({RECORD_FILE}) could "
                                 f"not be read ({type(exc).__name__}): whether the lock was armed then is not known")
        if before is not None and before.armed:
            return SWITCH_GONE, (f"{SWITCH} is not set: the lock armed at the start before ({_when(before.at)}) is "
                                 "not armed now, and each space's rows are held apart by Kazma's own checks alone")
    from kazma_core.spaces import identity

    try:
        if not identity.enforcement_enabled():
            return "", ""
        others = identity.accounts_besides_owner()
    except _failures() as exc:
        return SWITCH_UNREAD, (f"{SWITCH} is not set, and whether Spaces is on with people in it could not be read "
                               f"({type(exc).__name__}): the lock is not armed")
    if others:
        return SWITCH_GONE, (f"{SWITCH} is not set while Spaces is on with {len(others)} account(s) besides the "
                             "owner's: each space's rows are held apart by Kazma's own checks alone")
    return "", ""


def _not_armed(reason: str, why: str, detail: Iterable[str] = (), *, keep: bool = True,
               wanted_now: bool = True, names: Iterable[str] = ()) -> Arming:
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
    return _record(Arming(armed=False, wanted=wanted_now, why=why, detail=lines, reason=reason,
                          names=sorted({str(n) for n in names})), keep=keep)


def arm_at_start(url: str | None = None) -> Arming:
    """Arm the second lock now, at the server's start, when :func:`wanted`
    and everything it needs holds; else say why. Never raises: a start
    goes on with the first lock alone. On Postgres what it decided is kept
    in the record (:data:`RECORD_FILE`), armed or not, asked for or not.
    Blocking (Postgres): call it where no event loop runs, as the server's
    start does (``eventloop.run_where_no_loop``: ``create_app()`` runs on
    uvicorn's loop thread, and the proof makes its reference on a loop of
    its own)."""
    address = url if url is not None else _database_url()
    postgres = _is_postgres(address)
    if not wanted():
        reason, gone = _switch_gone() if postgres else ("", "")
        # Not a silent "off" over an armed record or people in Spaces (review H2).
        if reason == SWITCH_GONE:
            return _not_armed(SWITCH_GONE, gone, wanted_now=False)
        if reason == SWITCH_UNREAD:
            return _not_armed(SWITCH_UNREAD, gone, wanted_now=False)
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


def _drop_leftover_references(url: str) -> None:
    """A start that arms first drops the scratch databases a stopped Kazma
    left while making its reference (``reference_schema.drop_leftovers``):
    a crash's leftover lasts until this start once ten minutes old
    (``reference_schema.UNHELD_MIN_AGE_S``), not a day (the merge review's
    Low). Only on the way to arming -- a start that does not arm reads
    nothing -- and never raising: one that cannot be dropped is said, and
    the next reference made drops it."""
    from kazma_core.db import reference_schema

    try:
        reference_schema.drop_leftovers(url)
    except _failures() as exc:
        logger.warning("[spaces] the second lock's leftover scratch databases could not be dropped at the start "
                       "(%s): the next reference Kazma makes drops them", type(exc).__name__)


def _arm_now(url: str) -> Arming:
    from kazma_core.db import row_security

    _drop_leftover_references(url)
    done = row_security.apply(url)
    if not done.complete:
        return _not_armed(RULES, "its rules are not all in place", [
            done.refused, *done.unresolved, *(f"{t}: not taken in time" for t in done.left)], names=done.left)
    if done.not_backfilled:
        return _not_armed(BACKFILL, "the checkpoints were not given their threads' spaces", [done.not_backfilled])
    proof = row_security.prove(url, _known_spaces())
    if not proof.holds:
        # Kazma's own schema not made to compare with is the cause to say
        # first: without it nothing else was compared.
        return _not_armed(row_security.reference_reason(proof.findings) or PROOF, "the proof does not hold", [
            *(f"{f.subject}: {f.problem}" for f in proof.findings if f.blocking),
            *(f"{s.table}: {s.rows} row(s) of {s.space!r} ({s.why})" for s in proof.strays),
            *proof.failed, *proof.copies],
            names=[*(f.subject for f in proof.findings if f.blocking), *(s.table for s in proof.strays)])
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
    _changed(armed=False, disarmed="Spaces was switched off", since=now, rules_missing="", names=[])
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


def _database_away() -> bool:
    """Kazma's database is not answering (``db.availability``): a look then
    reads nothing, and the outage is said by the outage's own path (§44)."""
    from kazma_core.db import availability

    return availability.is_away()


def look_after_restore(reason: str) -> bool:
    """Check the rules once, off the caller's path, when armed; put the
    rights back with a whole ``apply`` when they are missing. At most once a
    minute and one at a time; True when a look was started. Not while
    Kazma's database is away (review M1)."""
    from kazma_core.db import row_security

    global _looking, _looked_at, _look_thread
    # Only a process this module armed at its start, on the database it armed
    # on: a lock armed by hand (the tests' seam) puts nothing anywhere.
    url = _armed_on
    if not url or not row_security.armed() or _database_away():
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
    except _failures() as exc:  # only an outage comes back here (raised for the sweep's runner)
        from kazma_core.db import availability

        availability.note_failure("second lock look", exc)
        logger.debug("[spaces] the second lock's look waits for the database", exc_info=True)
    finally:
        with _look_lock:
            _looking = False
            _looked_at = time.monotonic()


#: The reason the maintenance cadence's look gives.
CADENCE_LOOK = "the 15-minute check of its rules"


def _settle_unread() -> None:
    """A start that could not read whether Spaces is on with people in it
    (:data:`SWITCH_UNREAD`) is read again at the cadence's look, once the
    settings store answers: people in Spaces make it :data:`SWITCH_GONE`;
    Spaces off, or the owner alone, settle it as off, and its open problem
    leaves. Still unreadable, it stays said. Blocking."""
    if _last_arming().reason != SWITCH_UNREAD:
        return
    reason, why = _switch_gone(before_too=False)
    if reason == SWITCH_UNREAD:
        return
    if reason:
        _changed(reason=reason, why=why)
        logger.warning("[spaces] the second lock is NOT armed: %s", why)
        return
    _changed(reason=OFF, why=f"{SWITCH} is not set", detail=[])
    logger.info("[spaces] Spaces' switch and accounts read again: with %s not set there is nothing to arm", SWITCH)


def check_rules() -> list[str] | None:
    """The maintenance cadence's look at the armed rules (every 15 minutes):
    what was missing, put back or not; None when no look ran (not armed by
    this process's start, a look already running, or Kazma's database away:
    an outage is the outage's to say, review M1). A drift that opens rows --
    row security switched off, a second policy, PUBLIC's rights, BYPASSRLS
    -- shows in no refused statement; only a reading finds it. An outage met
    while it reads is raised, so the sweeps' runner records the sweep as
    waiting for the database. First, in any process, a start that could not
    read the switch is read again (:func:`_settle_unread`). Blocking: the
    sweeps run off the loop."""
    from kazma_core.db import row_security

    global _looking, _looked_at
    _settle_unread()
    url = _armed_on
    if not url or not row_security.armed() or _database_away():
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


def _blocking_findings(address: str) -> list:
    """The armed look's reading (:func:`_put_back`, only in a process that
    armed): the rules, and each table against what Kazma makes."""
    from kazma_core.db import row_security

    return [f for f in row_security.check(address, reference=True) if f.blocking]


def _blocking(address: str) -> list[str]:
    return [f"{f.subject}: {f.problem}" for f in _blocking_findings(address)]


def _put_back(reason: str, address: str) -> list[str]:
    """The rules read as the owner in the database at *address* (the one the
    start armed on); what was missing. When something is: a whole ``apply``
    (Kazma's own pieces, the checkpoints' backfill included), then
    ``remove_opening`` (what opens rows and Kazma can take away as the
    owner), then the rules read AGAIN: ``apply`` mends only Kazma's own, so
    its "complete" says nothing of a foreign policy or PUBLIC's rights
    (review H1). Clean: said at WARNING and as
    ``spaces.second_lock_put_back``, with what was removed. Anything still
    there: the alert ``spaces.second_lock_not_in_place`` and the open
    problem, naming each. The lock stays armed either way. A database
    outage is raised, never said as lost rights (M1)."""
    from kazma_core.db import availability, row_security

    removed: list[str] = []
    try:
        missing = _blocking(address)
        if not missing:
            if _last_arming().rules_missing:
                _changed(rules_missing="", names=[], cause="")  # put back by hand since the last look
            return []
        done = row_security.apply(address)
        gone = row_security.remove_opening(address)
        removed = gone.removed
        still = _blocking_findings(address)
        left = [f"{f.subject}: {f.problem}" for f in still]
    except _failures() as exc:  # said, as the alert, below -- unless the database is away
        if availability.is_outage(exc):
            raise
        from kazma_core.errors import described_error

        _not_in_place(reason, [described_error("the rules could not be read or put back", exc)])
        return [reason]
    if not left and done.complete and not done.not_backfilled:
        logger.warning("[spaces] the second lock's rules were missing or changed (%s: %d, e.g. %s; a restore of "
                       "the shared tables takes the rights, a hand edit the rest) and are put back%s", reason,
                       len(missing), missing[0], f"; removed: {'; '.join(removed)}" if removed else "")
        _changed(rules_missing="", names=[], cause="")
        from kazma_core.observability.ops_alerts import alert  # never raises

        alert("spaces.second_lock_put_back", "Spaces' second lock's rules were put back",
              f"{reason}: {len(missing)} missing or changed, put back and read again: {'; '.join(missing[:5])}"
              + (f". Removed as the owner: {'; '.join(removed[:5])}" if removed else ""),
              severity="warn")
        return missing
    _not_in_place(reason, [done.refused, done.not_backfilled, *left, *done.unresolved,
                           *(f"{t}: not taken in time" for t in done.left), *gone.left,
                           *(f"removed: {line}" for line in removed)],
                  names=[*(f.subject for f in still), *done.left], cause=row_security.reference_reason(still))
    return missing


def _not_in_place(reason: str, detail: list[str], *, names: Iterable[str] = (), cause: str = "") -> None:
    """Armed, and its rules not all in place after a look: said, kept, and
    the alert. *cause* is the code of what kept the rules from being read
    whole (Kazma's own schema not made to compare with), passed on to the
    page."""
    lines = [str(d) for d in detail if d]
    logger.warning("[spaces] the second lock's rules are not all in place and were not put back (%s): %s", reason,
                   "; ".join(lines))
    said = "; ".join(lines[:5]) or reason
    with _last_lock:
        since = _last.since if _last.rules_missing else time.time()
    _changed(rules_missing=f"{reason}: {said}", since=since, names=sorted({str(n) for n in names}), cause=cause)
    from kazma_core.observability.ops_alerts import alert  # never raises

    alert("spaces.second_lock_not_in_place", "Spaces' second lock is not in place", said, severity="error")


# ── what is open, and what a second person waits for ─────────────────────


class OpenProblem(NamedTuple):
    """The lock's open problem: the alert's key, what (the log's English),
    since, what closes it, why as a code (the page words each in English and
    Arabic, ``settings.people_pre_why.<code>``) and what it names (data)."""

    key: str
    what: str
    since: float
    closes: str
    reason: str
    names: list[str]


def open_problem() -> OpenProblem | None:
    """This process's open problem with the lock (:class:`OpenProblem`), or None: asked for and not armed at the start,
    started without the switch over an armed record or with people in
    Spaces (review H2), disarmed while running, or armed with its rules not
    put back (decision 3). The Dashboard's list of open problems reads it
    each time, so it leaves by itself. A process that never ran
    :func:`arm_at_start` (a command, a test) has none."""
    state = _last_arming()
    if not state.at:
        return None
    if state.armed:
        if state.rules_missing:
            return OpenProblem(NOT_IN_PLACE_ALERT, state.rules_missing, state.since,
                               _CLOSES.get(state.cause, _MISSING_CLOSES), state.cause or RULES_MISSING,
                               list(state.names))
        return None
    if state.disarmed:
        return OpenProblem(DISARMED_ALERT, f"{state.disarmed} while Kazma ran", state.since, _DISARMED_CLOSES,
                           DISARMED, [])
    if state.wanted or state.reason in _WITHOUT_SWITCH:
        lines = "; ".join(state.detail[:5])
        return OpenProblem(NOT_ARMED_ALERT, state.why + (f": {lines}" if lines else ""), state.since,
                           _CLOSES.get(state.reason, ARM_STEPS), state.reason or OFF, list(state.names))
    return None


def _when(at: float) -> str:
    return f"{datetime.fromtimestamp(at, UTC):%Y-%m-%d %H:%M} UTC" if at else "an unknown time"


def _role_words(address: str) -> str:
    """What the space role lacks in the catalog, as a sentence to add to
    what closes the precondition; "" when it is in place or the catalog
    cannot be read (the reason already said stands). Asked while the lock
    is not armed: the role's catalog row alone, read-only -- never the
    rules' whole reading, which makes the reference schema."""
    try:
        from kazma_core.db import row_security

        role = [f for f in row_security.role_findings(address) if f.subject == row_security.SPACE_ROLE]
    except (*_failures(), ImportError):
        return ""
    return f" It needs the role {row_security.SPACE_ROLE} ({role[0].problem}): {role[0].fix}." if role else ""


def _kept_by_a_running_kazma(state: Arming) -> bool | None:
    """Whether the process that kept the record still runs, by its pid and
    its start (``process_start``): True, False (gone, or its pid is another
    program's now), or None when nothing settles it (review L2). A record a
    failed write left behind, or one from before a start that is arming now,
    is kept by a process that is gone."""
    from kazma_core import process_start

    pid = state.writer.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    import psutil

    try:
        return process_start.start_verdict(psutil.Process(pid), state.writer.get("started"),
                                           state.writer.get("stamp"))
    except psutil.NoSuchProcess:
        return False
    except (psutil.Error, OSError):
        return None


#: Why the precondition does not hold, as a code (a finding's ``reason``):
#: the People page words each in English and Arabic. The arming reasons
#: (``OFF``, ``SPACES_OFF``, ...) are codes too.
NOTHING_KEPT, STALE, NOT_HERE, DISARMED, RULES_MISSING, DIFFER_NOW = (
    "nothing_kept", "stale", "not_here", "disarmed", "rules_missing", "differ_now")


def precondition(url: str | None = None) -> tuple[bool, str, str, bool, str]:
    """S1-33's row ``second_lock``: (holds, what was found, what closes it,
    applies, why as a code). Asked before each new account once Spaces is
    on, never at the switch: on Postgres a second person is let in only
    while the lock is armed -- its whole ``apply`` and its proof held at
    Kazma's start -- and its rules are in place now (``row_security.check``,
    read as the owner). The server answers from its own state; any other
    process from the record the server keeps, and only while the process
    that kept it still runs (else "stale", review L2). On SQLite it does not
    apply: the first lock is the one every install has. Blocking (Postgres).
    Not armed, it reads only, and only the role's catalog row
    (:func:`_role_words`); armed, its reading compares each table with
    Kazma's own schema, made once a process in a scratch database
    (``row_security.check(reference=True)``)."""
    address = url if url is not None else _database_url()
    if not _is_postgres(address):
        return (True, "does not apply: Kazma's database is not Postgres, so there is no second lock; Kazma's own "
                      "checks (the first lock) hold each space apart", "", False, NOT_POSTGRES)
    from kazma_core.db import row_security

    answer, _state, said = _kept_reading(address)
    if answer is not None:
        return answer
    # Armed here: the rules read as the look reads them, each table against
    # what Kazma makes (only this branch; the unarmed ones read none).
    found = [f for f in row_security.check(address, reference=True) if f.blocking]
    if found:
        now = [f"{f.subject}: {f.problem}" for f in found]
        return (False, f"armed at {said}, and {len(now)} of its rules differ now: {'; '.join(now[:3])}",
                _CLOSES.get(row_security.reference_reason(found), _DIFFER_CLOSES), True,
                row_security.reference_reason(found) or DIFFER_NOW)
    return True, f"armed at {said}, its proof held then, and its rules are in place now", "", True, ""


def _kept_reading(address: str, *, role: bool = True) -> tuple[tuple[bool, str, str, bool, str] | None,
                                                               Arming | None, str]:
    """What the start decided and what happened since, as a reader beside
    the database has it: (answer, state, said). *answer* is the
    precondition's "no" when the state alone decides it; None when the lock
    is armed and nothing kept says a rule is missing (the precondition then
    reads the rules now). *state* is what was read (None when nothing is),
    *said* whose state it is. This server's own state, else the record the
    running server keeps, read only while that server runs (else "stale",
    review L2). One reading for the precondition and ``kazma doctor``.
    Reads no database, unless *role* adds what the space role lacks (its
    catalog row, read-only) to what closes a switch that is off.
    ``ValueError`` when the record is there and is not one."""
    from kazma_core.db import row_security

    def role_words() -> str:
        return _role_words(address) if role else ""

    here = _last_arming()
    if here.at:
        state, said = here, f"this server's start at {_when(here.at)}"
        if state.armed and not row_security.armed():
            return (False, f"armed at {said}, and no longer armed in this process", ARM_STEPS, True, NOT_HERE), \
                state, said
    else:
        kept = read_record()
        if kept is None:
            return (False, "no start of Kazma has said whether it is armed (nothing is kept in "
                           f"{RECORD_FILE} yet)", ARM_STEPS + role_words(), True, NOTHING_KEPT), None, ""
        state, said = kept, f"Kazma's start at {_when(kept.at)}, as it kept it"
        running = _kept_by_a_running_kazma(state)
        if running is not True:
            whose = f"process {state.writer.get('pid', '?')}, started at {_when(state.at)}"
            return (False, f"stale: {RECORD_FILE} was kept by a Kazma that "
                           + ("is no longer running" if running is False else "cannot be told to be running")
                           + f" ({whose}); the Kazma running now, if one is, has not kept its own",
                    "If Kazma is running, reload it when it is idle (kazma_guard.py --reload --when-idle): its "
                    "start keeps its own; kazma.log says why if it could not.", True, STALE), state, said
    if not state.armed:
        if state.disarmed:
            return (False, f"{state.disarmed} at {_when(state.since)}: the lock is disarmed", _DISARMED_CLOSES,
                    True, DISARMED), state, said
        if not state.wanted and state.reason not in _WITHOUT_SWITCH:
            return (False, f"the switch is off: {SWITCH} was not set at {said}", ARM_STEPS + role_words(),
                    True, OFF), state, said
        return (False, f"not armed at {said}: {state.why}",
                _CLOSES.get(state.reason, ARM_STEPS) + role_words(), True, state.reason or OFF), state, said
    if state.rules_missing:
        return (False, f"armed, and its rules are not all in place ({state.rules_missing})",
                _CLOSES.get(state.cause, _MISSING_CLOSES), True, state.cause or RULES_MISSING), state, said
    return None, state, said


class Running(NamedTuple):
    """Whether the running Kazma armed the second lock, as ``kazma doctor``
    says it: *armed* True, False, or None when no running Kazma's state
    can be read; *reason* the precondition's code of why it does not hold
    ("" when armed and whole as kept); *at* when the start decided it (0
    when unknown)."""

    armed: bool | None
    reason: str
    at: float


def running_kazma(url: str | None = None) -> Running:
    """Whether the running Kazma's start armed the lock, from the record it
    keeps (:func:`_kept_reading`): read-only, the record and nothing else --
    never the database, never the reference. ``ValueError`` when the record
    is there and is not one. Blocking (a file)."""
    address = url if url is not None else _database_url()
    if not _is_postgres(address):
        return Running(None, NOT_POSTGRES, 0.0)
    answer, state, _said = _kept_reading(address, role=False)
    if state is None or (answer is not None and answer[4] in (STALE, NOTHING_KEPT)):
        return Running(None, answer[4] if answer else NOTHING_KEPT, 0.0)
    return Running(state.armed, answer[4] if answer else "", state.at)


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
