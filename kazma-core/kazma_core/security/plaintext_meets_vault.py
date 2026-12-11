"""What happens when a plaintext secret meets the vault (Spaces S1-33).

A settings row -- or ``kazma.yaml`` -- can still hold a secret as plaintext:
saved while the vault was off, or left by a writer that failed. Moving it
into the vault, on read and at boot, is a migration, not a save, and it
meets whatever copies the vault already holds. Four review rounds each found
one more ordering that lost the newer value or moved it into the wrong
space (2026-12-02); this module is the rule, once, as a pure function.
``SecretVault.migrate_plaintext`` applies it inside one transaction, and
``tests/test_plaintext_meets_vault.py`` enumerates every combination of its
inputs. AGENTS.md section 70 (4) has it as a table.

* **Candidates**: the plaintext and every copy that opens. A copy that does
  not open holds nothing (the vault applies that only while its key check
  opens: a wrong ``KAZMA_VAULT_KEY`` reads every row as unreadable, and the
  vault then writes nothing at all).
* **Dates**: each candidate carries a real one -- the plaintext its settings
  row's ``updated_at``; a copy a save wrote, its write time; a copy a
  migration wrote, the plaintext's date it carried. An unknown date ranks
  below every known one, and so does a date later than now (a clock that
  jumped: it would win until real time passed it).
* **Winner**: the newest; on a tie, a copy a save wrote, then a copy a
  migration wrote, then the plaintext.
* **Writes**: the winner goes into every copy that does not hold its value
  (a different value, or one that does not open). With no copy at all, into
  the one it creates. A copy already holding the winning value is left.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

logger = logging.getLogger(__name__)

#: The order among candidates of one date (higher wins).
SAVED = 2
MIGRATED_COPY = 1
PLAINTEXT = 0

_EARLIEST = datetime.min.replace(tzinfo=UTC)

#: How far past this process's clock a date may be and still count: another
#: process's clock may run a little ahead. Beyond it the date is unknown.
FUTURE_TOLERANCE = timedelta(minutes=5)

#: Dates already said to be in the future, once each (capped).
_future_said: set[str] = set()


def instant(when: object) -> datetime | None:
    """*when* (an ISO date string or a datetime) as an aware instant, or
    None -- an unknown date -- when it is missing, does not parse, or lies
    more than :data:`FUTURE_TOLERANCE` after now (said once at WARNING)."""
    if isinstance(when, datetime):
        moment = when
    else:
        text = str(when or "").strip()
        if not text:
            return None
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return None
    moment = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    if moment > datetime.now(UTC) + FUTURE_TOLERANCE:
        said = moment.isoformat()
        if said not in _future_said and len(_future_said) < 100:
            _future_said.add(said)
            logger.warning("[Vault] a copy is dated %s, later than now: its date counts as unknown "
                           "(a clock that jumped)", said)
        return None
    return moment


def is_a_date(text: str) -> bool:
    """Whether *text* parses as a date at all (a future one included)."""
    try:
        datetime.fromisoformat(str(text or "").strip())
    except ValueError:
        return False
    return bool(str(text or "").strip())


def rank(date: datetime | None, kind: int) -> tuple[bool, datetime, int]:
    """The order of a candidate: a known date over an unknown one, the newer
    date, then *kind* (:data:`SAVED` over :data:`MIGRATED_COPY` over
    :data:`PLAINTEXT`)."""
    return (date is not None, date or _EARLIEST, kind)


@dataclass(frozen=True)
class Candidate:
    """A value that may win: the plaintext, or a copy that opens."""

    value: str = field(repr=False)
    date: datetime | None
    kind: int
    #: The date as stored, carried to every copy the candidate is written
    #: into (a future or garbled one too: it stays unknown there).
    stamp: str = ""


@dataclass(frozen=True)
class Copy:
    """One vault row of the name's owner: *value* None when it does not open."""

    scope: str | None
    value: str | None = field(repr=False)
    date: datetime | None
    migrated: bool
    stamp: str = ""


@dataclass(frozen=True)
class Decision:
    """The winner, and the copies (by scope) that take its value. *blocked*:
    nothing is written -- a copy that does not open is newer than the winner
    while the vault's key is proven only by its rows (:func:`decide`)."""

    winner: Candidate
    writes: tuple[str | None, ...]
    blocked: bool = False

    @property
    def from_plaintext(self) -> bool:
        return self.winner.kind == PLAINTEXT


@dataclass(frozen=True)
class Move:
    """What ``SecretVault.migrate_plaintext`` did: *outcome* ``moved`` (the
    plaintext won), ``kept`` (a vault copy won) or ``skipped`` (nothing
    written, the plaintext stays); *whose* ``"install"`` or the space whose
    copies they are; *writes* the copies (by scope) that took the winner."""

    outcome: str
    whose: str
    writes: tuple[str | None, ...]


def decide(plaintext: Candidate, copies: list[Copy], create_at: str | None, *, guard: bool = False) -> Decision:
    """Apply the rule (module docstring) to *plaintext* and the owner's
    *copies*. *create_at* is the scope of the copy made when there is none.

    *guard*: the vault's key is proven only by a majority of its rows, not
    by a key check that was there, so a copy that does not open may still
    be a real one sealed with the right key. Then no copy that opens
    overwrites a newer one that does not: when one ranks above the winner,
    the decision is *blocked* and nothing is written (the S1-33 review,
    2026-12-04: an older copy a wrong key could open overwrote the newer
    one it could not). Pure: reads and writes nothing."""
    if plaintext.kind != PLAINTEXT:
        raise ValueError("the plaintext candidate must be of kind PLAINTEXT")
    candidates = [plaintext, *(
        Candidate(c.value, c.date, MIGRATED_COPY if c.migrated else SAVED, c.stamp)
        for c in copies if c.value is not None)]
    winner = max(candidates, key=lambda c: rank(c.date, c.kind))
    if guard and any(rank(c.date, MIGRATED_COPY if c.migrated else SAVED) > rank(winner.date, winner.kind)
                     for c in copies if c.value is None):
        return Decision(winner, (), blocked=True)
    if not copies:
        return Decision(winner, (create_at,))
    return Decision(winner, tuple(c.scope for c in copies if c.value != winner.value))
