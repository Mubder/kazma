"""Start, drive, pause, continue, stop and close a council.

One driver per council, in this process (:class:`_Driver`). It asks
``council.steps.next_step`` for the next step after every change, works it
out from the stored rows alone, and does it:

* the **opening** (round 1): every active seat answers alone, in parallel,
  at most :data:`OPENING_AT_ONCE` calls at once and :data:`PER_PROVIDER` per
  provider (1 for a model on this computer);
* each later **round**: one seat at a time, in a rotating order;
* the person's **direct question** to one seat: answered in a second lane,
  outside the round, while the round goes on (or while it is paused). The
  lane leaves every question answered, being answered, or marked as
  waiting with its reason (``store.mark_waiting``); it never pauses the
  council. A waiting question is asked again, once, when a driver takes the
  council anew and when the person asks another; one waiting for room
  (the cap) also when a call settles for less than it reserved and at each
  new round (``store.FOR_ROOM``);
* the **closing**: each active seat's final view, paid for from the start.
  It finishes once no answer to the person is being written, and it never
  waits for a free place among the councils at once.

Holding a council is one compare-and-set on its row (``store.resume`` and
``store.create_council``'s token), so two tabs pressing Continue start one
driver. A Stop pauses it and cuts the turn being written; Continue asks
that turn again, once. A restart does the same: the turn the dead process
was writing is cut, the council waits for Continue.

Spending: each call reserves its worst case before it is sent
(``store.begin_turn``); at the cap the council pauses and asks the person
(raise it, close now, or stop), and a round's call is never sent once its
council paused. The person who started a council pays: their
daily limit, their allowed models and their own keys apply to every call
(``resilient_chat`` under their bound scope), and the install's daily limit
is asked before each call.

Nothing from a council enters memory or lessons: no call here writes to
either, and no tool is given to a seat.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from kazma_core.council import points, prompts, spend, steps, store
from kazma_core.council.seat import SeatRefused, bind_seat, call_seat, check_seat, price_of

__all__ = ["CouncilRefused", "INSTALL_COUNCILS", "close", "continue_council", "delete", "read",
           "listing", "rest", "running", "say", "start", "stop", "UNLIMITED"]

logger = logging.getLogger(__name__)

#: How many councils the install drives at once; a space's own share is the
#: ``councils`` limit (``spaces.space_limits``).
INSTALL_COUNCILS = 2
OPENING_AT_ONCE = 4
PER_PROVIDER = 2
LOCAL_AT_ONCE = 1
MIN_SEATS = 2
MAX_SEATS = 9
LETTERS = "ABCDEFGHI"
SUBJECT_MAX = 4000
SAY_MAX = 4000
ROUND_CHOICES = (0, 3, 6, 10)
#: How long the driver sleeps when nothing wakes it, before looking again.
_IDLE_LOOK_S = 30.0


class CouncilRefused(Exception):
    """Refused before anything was done. ``code`` is for the page;
    ``detail`` names a seat or a share where there is one."""

    def __init__(self, code: str, message: str = "", **detail: Any) -> None:
        super().__init__(message or code)
        self.code = code
        self.detail = detail


def _http_errors() -> type[Exception]:
    import httpx

    return httpx.HTTPError


@dataclass
class _Driver:
    council_id: str
    tenant: str
    asker: str
    token: str
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[Any] | None = None
    lanes: dict[str, asyncio.Task[Any]] = field(default_factory=dict)
    slots: dict[str, asyncio.Semaphore] = field(default_factory=dict)
    release_share: Callable[[], None] | None = None
    #: The direct questions this driver has started: one driver asks one
    #: question once (a safety valve against a lane that ends unsaid).
    asked: set[str] = field(default_factory=set)


#: What may end a driver unexpectedly: the store (SQLite, the disk), the
#: registry and the driver's own reading of the rows, and its safety valve
#: (``RuntimeError``). The council then pauses for its person, never runs on.
_FAULTS: tuple[type[Exception], ...] = (sqlite3.Error, OSError, RuntimeError, LookupError, ValueError,
                                        TypeError, AttributeError)
#: What a seat's call may raise besides the model's own refusals
#: (``LLMError``): the network and time, as ``resilient_chat`` retries them.
_CALL_FAULTS: tuple[type[Exception], ...] = (OSError, TimeoutError, asyncio.TimeoutError, _http_errors())

_DRIVERS: dict[str, _Driver] = {}
_share_lock = threading.Lock()
_install_held: set[str] = set()
_space_held: dict[str, int] = {}
_person_held: dict[tuple[str, str], int] = {}


def running(council_id: str) -> bool:
    """A driver of this process holds the council now."""
    d = _DRIVERS.get(council_id)
    return d is not None and d.task is not None and not d.task.done()


def councils_running_in(space_id: str) -> int:
    """How many councils *space_id* drives now, in this process."""
    with _share_lock:
        return _space_held.get(space_id, 0)


def _scope() -> tuple[str, str]:
    from kazma_core.spaces.scope import require_scope

    s = require_scope()
    return s.space_id, s.asker


# ── The share of work ───────────────────────────────────────────────────


def _share_key(council_id: str, token: str) -> str:
    """What one place of the install's councils is counted by: the driver's
    token. Two presses of Continue on one council each take a place with
    their own token, so the losing press gives back its own, never the
    winner's (by the council's id it gave back the winner's)."""
    del council_id
    return token


async def _take_share(council_id: str, token: str, space: str, person: str, *,
                      closing: bool = False) -> Callable[[], None]:
    """Count one running driver for the install, the space and the person,
    or refuse: the install drives :data:`INSTALL_COUNCILS`, a space its
    ``councils`` limit, a person of a shared space half of it. A *closing*
    is counted and never refused: it is a few calls paid for from the
    start, so a council can always be closed with its final views."""
    from kazma_core.spaces.fairness import shares
    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_core.spaces.space_limits import share_refusal

    cap = None
    if not closing:
        try:
            cap = await asyncio.to_thread(shares, "councils", space)
        except IdentityUnavailable as exc:
            raise CouncilRefused("unavailable", "Accounts cannot be read right now.") from exc
    with _share_lock:
        held = _space_held.get(space, 0)
        mine = _person_held.get((space, person), 0)
        if not closing:
            if len(_install_held) >= INSTALL_COUNCILS:
                raise CouncilRefused("limit", f"Kazma already runs {INSTALL_COUNCILS} councils at once; "
                                              "try again when one ends.")
            refused = share_refusal("councils", held, cap, person=person,
                                    person_running=mine) if cap is not None else None
            if refused:
                raise CouncilRefused("limit", refused)
        key = _share_key(council_id, token)
        _install_held.add(key)
        _space_held[space] = held + 1
        _person_held[(space, person)] = mine + 1
    released = threading.Event()

    def release() -> None:
        if released.is_set():
            return
        released.set()
        with _share_lock:
            _install_held.discard(key)
            left = _space_held.get(space, 0) - 1
            if left > 0:
                _space_held[space] = left
            else:
                _space_held.pop(space, None)
            left = _person_held.get((space, person), 0) - 1
            if left > 0:
                _person_held[(space, person)] = left
            else:
                _person_held.pop((space, person), None)

    return release


async def _admit(space: str, asker: str) -> None:
    """Council's admission (Spaces S2-11): a person without the Council
    switch, or one who may no longer act in the space, starts nothing and
    continues nothing."""
    from kazma_core.spaces.features import work_refusal
    from kazma_core.spaces.identity import IdentityUnavailable

    try:
        refused = await asyncio.to_thread(work_refusal, "council", asker, space=space)
    except IdentityUnavailable as exc:
        raise CouncilRefused("unavailable", "Accounts cannot be read right now.") from exc
    if refused:
        raise CouncilRefused("feature_off", refused)


def _install_over() -> bool:
    from kazma_core.agent.turn_token_budget import daily_limit_check

    return bool(daily_limit_check().get("over"))


# ── Starting ────────────────────────────────────────────────────────────


def split(ref: Any, names: list[str] | None = None) -> tuple[str, str]:
    """``(provider, model)`` of a seat chosen as ``{"provider", "model"}`` or
    as a ``provider:model`` reference; ``("", ...)`` when no provider row has
    that name. *names*: the provider rows' names, when already listed.
    Blocking (the registry)."""
    if isinstance(ref, dict):
        return str(ref.get("provider") or "").strip(), str(ref.get("model") or "").strip()
    from kazma_core.model_refs import split_ref

    if names is None:
        names = _provider_names()
    return split_ref(str(ref or ""), names)


def _provider_names() -> list[str]:
    from kazma_core.model_registry import get_model_registry

    return [str(p.get("name") or "") for p in get_model_registry().list_providers()]


def _split_all(refs: list[Any]) -> list[tuple[str, str]]:
    """Every seat :func:`split`, the provider rows listed once. Blocking."""
    names = _provider_names() if any(not isinstance(r, dict) for r in refs) else []
    return [split(r, names) for r in refs]


async def _seat_prices(seats: list[tuple[str, str]]) -> list[spend.Price | None]:
    prices: list[spend.Price | None] = []
    for provider, model in seats:
        registry, client = await asyncio.to_thread(bind_seat, provider, model)
        try:
            prices.append(price_of(client))
        finally:
            await registry.release_client(client)
    return prices


UNLIMITED = "unlimited"


def _unlimited(cap_usd: Any, allowed: bool) -> bool:
    if cap_usd != UNLIMITED:
        return False
    if not allowed:
        raise CouncilRefused("unlimited_admin")
    return True


def _bounded_cap(cap_usd: Any, cap_tokens: Any) -> tuple[float, int]:
    try:
        usd = float(spend.DEFAULT_CAP_USD if cap_usd in (None, "") else cap_usd)
        tokens = int(spend.DEFAULT_CAP_TOKENS if cap_tokens in (None, "") else cap_tokens)
    except (TypeError, ValueError, OverflowError) as exc:
        raise CouncilRefused("bad_cap") from exc
    if not (0 < usd <= spend.MAX_CAP_USD) or not (0 < tokens <= spend.MAX_CAP_TOKENS):
        raise CouncilRefused("bad_cap")
    return usd, tokens


async def start(*, subject: str, seats: list[Any], max_rounds: int = 0, cap_usd: Any = None,
                cap_tokens: Any = None, sealed_view: str = "", allow_unlimited: bool = False) -> str:
    """Check everything, write the council and start its opening. Returns
    its id; :class:`CouncilRefused` before anything is written."""
    space, asker = _scope()
    unlimited = _unlimited(cap_usd, allow_unlimited)
    subject = str(subject or "").strip()
    if not subject:
        raise CouncilRefused("no_subject")
    if len(subject) > SUBJECT_MAX or len(str(sealed_view or "")) > SUBJECT_MAX:
        raise CouncilRefused("too_long")
    refs = list(seats or [])
    # Counted before any is resolved: a list of thousands is refused here,
    # never split one registry listing at a time.
    if not MIN_SEATS <= len(refs) <= MAX_SEATS:
        raise CouncilRefused("seat_count")
    chosen = await asyncio.to_thread(_split_all, refs)
    if any(not p or not m for p, m in chosen):
        raise CouncilRefused("bad_seat")
    if len(set(chosen)) != len(chosen):
        raise CouncilRefused("same_model_twice")
    try:
        rounds = int(max_rounds or 0)
    except (TypeError, ValueError) as exc:
        raise CouncilRefused("bad_rounds") from exc
    if rounds not in ROUND_CHOICES:
        raise CouncilRefused("bad_rounds")
    usd, tokens = _bounded_cap(None if unlimited else cap_usd, cap_tokens)
    await _admit(space, asker)
    for i, (provider, model) in enumerate(chosen):
        try:
            await asyncio.to_thread(check_seat, provider, model)
        except SeatRefused as exc:
            raise CouncilRefused("seat_refused", exc.code, seat=LETTERS[i], provider=provider,
                                 model=model, why=exc.code) from exc
    if await asyncio.to_thread(_install_over):
        raise CouncilRefused("daily_limit")
    try:
        prices = await _seat_prices(chosen)
    except SeatRefused as exc:
        raise CouncilRefused("seat_refused", exc.code, why=exc.code) from exc
    reserve_usd, reserve_tokens = spend.close_reserve(prices, prompts.close_prompt_bound(), [m for _p, m in chosen])
    if not unlimited and (usd <= reserve_usd or tokens <= reserve_tokens):
        raise CouncilRefused("cap_too_low", need_usd=round(reserve_usd, 4), need_tokens=reserve_tokens)
    council_id = "c" + uuid.uuid4().hex[:12]
    token = store.new_driver_token()
    try:
        release = await _take_share(council_id, token, space, asker)
    except CouncilRefused:
        store.forget_token(token)
        raise
    written = False
    try:
        language = prompts.language_of(subject)
        labels = await asyncio.to_thread(_labels, chosen)
        await asyncio.to_thread(
            store.create_council, tenant=space, asker=asker, council_id=council_id,
            title=_title(subject), subject=subject, language=language,
            seats=[{"letter": LETTERS[i], "provider": p, "model": m, "label": labels[i]}
                   for i, (p, m) in enumerate(chosen)],
            max_rounds=rounds, cap_usd=usd, cap_tokens=tokens, cap_unlimited=unlimited,
            close_reserve_usd=reserve_usd,
            close_reserve_tokens=reserve_tokens, sealed_view=str(sealed_view or "").strip(),
            settings={"stage": 1, "tools": [], "web": False}, driver=token)
        written = True
    finally:
        if not written:
            store.forget_token(token)
            release()
    _launch(council_id, space, asker, token, release)
    return council_id


def _title(subject: str) -> str:
    line = subject.strip().splitlines()[0] if subject.strip() else ""
    return line if len(line) <= 120 else line[:119].rstrip() + "…"


def _labels(chosen: list[tuple[str, str]]) -> list[str]:
    """Each seat's name for the person: the model as its provider lists it."""
    return [m for _p, m in chosen]


def _launch(council_id: str, space: str, asker: str, token: str,
            release: Callable[[], None] | None) -> _Driver:
    from kazma_core.background import spawn_background

    d = _Driver(council_id=council_id, tenant=space, asker=asker, token=token, release_share=release)
    _DRIVERS[council_id] = d
    d.task = spawn_background(_drive(d), name=f"council:{council_id}")
    return d


# ── Driving ─────────────────────────────────────────────────────────────


async def _drive(d: _Driver) -> None:
    from kazma_core.spaces.scope import bind_scope

    with bind_scope(d.tenant, d.asker):
        try:
            await _loop(d)
            # A driver that ends leaves no lane of its own behind.
            await _cancel_lanes(d)
        except asyncio.CancelledError:
            await _cancel_lanes(d)
            await asyncio.shield(asyncio.to_thread(store.release_driver, d.council_id, d.token,
                                                   pause_reason="interrupted"))
            raise
        except store.NotDriver:
            await _cancel_lanes(d)
        except _FAULTS:
            logger.exception("[council] the driver of %s failed", d.council_id)
            await _cancel_lanes(d)
            await asyncio.to_thread(store.release_driver, d.council_id, d.token, pause_reason="error")
        finally:
            store.forget_token(d.token)
            if _DRIVERS.get(d.council_id) is d:
                _DRIVERS.pop(d.council_id, None)
            if d.release_share is not None:
                d.release_share()


async def _cancel_lanes(d: _Driver) -> None:
    from kazma_core.bounded_cancel import cancel_and_wait

    for name, task in list(d.lanes.items()):
        if not task.done():
            await cancel_and_wait(task, what=f"council {d.council_id} {name}", timeout=5.0)
    d.lanes.clear()


def _spawn_lane(d: _Driver, name: str, coro: Any) -> None:
    from kazma_core.background import spawn_background

    task = spawn_background(coro, name=f"council:{d.council_id}:{name}")
    task.add_done_callback(lambda _t: d.wake.set())
    d.lanes[name] = task


#: Looks in a row that changed nothing and started nothing before the
#: driver gives up and pauses the council (a safety valve, never expected).
_IDLE_LOOKS = 4


async def _loop(d: _Driver) -> None:
    idle = 0
    while True:
        # Cleared before this look, never after it: a lane that ends while
        # this look awaits (its rows, its step) rings the bell for the next
        # one, instead of being cleared away and waited out for
        # _IDLE_LOOK_S.
        d.wake.clear()
        for name, task in list(d.lanes.items()):
            if task.done():
                d.lanes.pop(name)
                if not task.cancelled() and task.exception() is not None:
                    raise task.exception()  # type: ignore[misc]
        state = await asyncio.to_thread(store.load_state, d.tenant, d.asker, d.council_id)
        if state is None:
            return
        council = state["council"]
        if council["driver"] != d.token or council["status"] in ("done", "cancelled", "failed"):
            return
        if "direct" not in d.lanes and await _start_direct(d, state):
            continue
        step = None
        if "round" not in d.lanes and council["status"] in store.LIVE:
            step = steps.next_step(state)
            if await _take_step(d, state, step):
                idle = 0
                continue
        if not d.lanes:
            if council["status"] in store.LIVE:
                idle += 1
                if idle >= _IDLE_LOOKS:
                    raise RuntimeError(f"council {d.council_id} made no progress ({step})")
                if step is not None and step.kind == "idle":
                    # A turn left writing with nothing in flight: cut it, so
                    # it is asked again.
                    await asyncio.to_thread(store.cut_writing, d.tenant, d.asker, d.council_id,
                                            note="cut_restart")
                continue
            # Let go only of the council as this look saw it: a question
            # saved since (its rev) is looked at first.
            # Its place among the councils is given back as it lets go, so
            # a question saved the moment the row reads undriven is never
            # refused for the place this ending driver still held.
            if await asyncio.to_thread(store.let_go_if_idle, d.council_id, d.token, int(council["rev"]),
                                       release=d.release_share):
                return
            continue
        idle = 0
        try:
            await asyncio.wait_for(d.wake.wait(), timeout=_IDLE_LOOK_S)
        except asyncio.TimeoutError:
            pass


async def _start_direct(d: _Driver, state: dict[str, Any]) -> bool:
    """Start the oldest pending direct question in the direct lane. True
    when the rows changed instead (a question marked by the safety valve),
    so the loop looks again at once."""
    pending = steps.pending_direct(state)
    if not pending:
        return False
    question_id, letter = pending[0]
    if question_id in d.asked:
        # One driver asks one question once. A question pending again here
        # means a lane ended without answering it or saying why: it is
        # marked, never started again in a loop.
        logger.warning("[council] a direct question of %s came back unanswered; marked as waiting",
                       d.council_id)
        await asyncio.to_thread(store.mark_waiting, d.council_id, question_id, "error")
        return True
    d.asked.add(question_id)
    _spawn_lane(d, "direct", _direct(d, question_id, letter))
    return False


async def _take_step(d: _Driver, state: dict[str, Any], step: steps.Step) -> bool:
    """Do *step*. True when the rows changed with nothing left in flight, so
    the loop looks again at once."""
    cid, token = d.council_id, d.token
    if step.kind in ("opening", "close"):
        _spawn_lane(d, "round", _parallel(d, step))
        return False
    if step.kind == "turn":
        _spawn_lane(d, "round", _round_turn(d, step.letters[0], step.round, "full"))
        return False
    if step.kind == "advance":
        try:
            await _admit(d.tenant, d.asker)
        except CouncilRefused as exc:
            await asyncio.to_thread(store.pause, cid, exc.code, token=token)
            return True
        return await asyncio.to_thread(store.set_round, cid, token, step.round)
    if step.kind == "closing":
        return await asyncio.to_thread(store.set_closing, cid, token)
    if step.kind == "finish":
        if "direct" in d.lanes:
            # An answer to the person is on its way: the closing waits for it.
            return False
        await asyncio.to_thread(store.finish_council, cid, "done", "closed", token=token)
        return True
    if step.kind == "pause":
        return await asyncio.to_thread(store.pause, cid, step.reason, token=token)
    return False


def _slot(d: _Driver, provider: str, local: bool) -> asyncio.Semaphore:
    if provider not in d.slots:
        d.slots[provider] = asyncio.Semaphore(LOCAL_AT_ONCE if local else PER_PROVIDER)
    return d.slots[provider]


def _is_local(provider: str) -> bool:
    from kazma_core.model_registry import get_model_registry
    from kazma_core.provider_check import exact_row

    row = exact_row(get_model_registry(), provider) or {}
    url = str(row.get("base_url") or "")
    return any(h in url for h in ("localhost", "127.0.0.1", "[::1]"))


async def _parallel(d: _Driver, step: steps.Step) -> None:
    gate = asyncio.Semaphore(OPENING_AT_ONCE)
    kind = "opening" if step.kind == "opening" else "close"

    async def one(letter: str) -> None:
        async with gate:
            await _round_turn(d, letter, step.round, kind)

    # A task group: the first fault ends the step and cancels the other
    # seats' turns with it, so none goes on writing for a driver that ended.
    try:
        async with asyncio.TaskGroup() as group:
            for letter in step.letters:
                group.create_task(one(letter), name=f"council:{d.council_id}:{kind}:{letter}")
    except BaseExceptionGroup as failed:
        raise failed.exceptions[0] from None


async def _round_turn(d: _Driver, letter: str, round_no: int, kind: str) -> None:
    """A seat's turn in the round (or its final view). A call refused before
    it was sent pauses the council and says why; once paused, no sibling's
    call is sent (``store.begin_turn``)."""
    refused = await _turn(d, letter, round_no, kind)
    if refused:
        await asyncio.to_thread(store.pause, d.council_id, refused, token=d.token, also_closing=kind == "close")


async def _direct(d: _Driver, question_id: str, letter: str) -> None:
    """The person's direct question. A call refused before it was sent
    leaves the question marked as waiting, with the reason; it never pauses
    the council (the round's own calls pause it when they are refused). A
    question the lane marked has its reason said, so the store may ask it
    again (``store.FOR_ROOM``) and this driver starts it again then."""
    refused = await _turn(d, letter, 0, "direct", question_id=question_id)
    if refused:
        await asyncio.to_thread(store.mark_waiting, d.council_id, question_id, refused)
        d.asked.discard(question_id)


def _gist(words: str) -> str:
    for line in (words or "").splitlines():
        bare = line.strip().strip("#*_>`- ").strip()
        if bare:
            return bare if len(bare) <= 200 else bare[:199].rstrip() + "…"
    return ""


def _thinking_shown() -> bool:
    from kazma_core.agent.show_thinking import show_thinking

    return bool(show_thinking())


async def _at_cap(d: _Driver, kind: str) -> str:
    """Why a call refused for the cap is refused: ``overrun`` when a
    provider charged past a call's worst case and that ate the closing's
    share, else ``cap`` (``store.cap_reason``). A direct question waits for
    room (``cap``) either way."""
    if kind == "direct":
        return "cap"
    return await asyncio.to_thread(store.cap_reason, d.council_id)


async def _turn(d: _Driver, letter: str, round_no: int, kind: str, *, question_id: str = "") -> str:
    """One seat's turn: bind its exact model, build its input, reserve its
    worst case, ask it, and settle what it said. Returns why it was refused
    before anything was sent (``cap``, ``overrun``, ``daily_limit``), or ""
    (sent and settled, or nothing to do): the caller says it."""
    from kazma_core.llm_provider import LLMError

    cid, token = d.council_id, d.token
    state = await asyncio.to_thread(store.load_state, d.tenant, d.asker, cid)
    if state is None or state["council"]["driver"] != token:
        return ""
    seat = next(s for s in state["seats"] if s["letter"] == letter)
    if kind == "direct":
        round_no = int(state["council"]["round"])
    if await asyncio.to_thread(_install_over):
        return "daily_limit"
    local = await asyncio.to_thread(_is_local, str(seat["provider"]))
    async with _slot(d, str(seat["provider"]), local):
        try:
            registry, client = await asyncio.to_thread(bind_seat, seat["provider"], seat["model"])
        except SeatRefused as exc:
            try:
                info = await asyncio.to_thread(
                    store.begin_turn, cid, token, kind=kind, round_no=round_no, seat=letter,
                    provider=seat["provider"], model=seat["model"], reserve_usd=0.0, reserve_tokens=0,
                    closing=kind == "close", addressed_to=question_id)
            except store.NotNow:
                return ""
            if info is None:
                return await _at_cap(d, kind)
            await asyncio.to_thread(store.finish_turn, cid, info["id"], state="refused", sent=False,
                                    error=exc.code, note="seat_refused", seat_outcome=f"out:{exc.code}")
            return ""
        try:
            return await _ask(d, state, seat, client, round_no, kind, question_id, LLMError)
        finally:
            await registry.release_client(client)


#: Refusals raised before a call leaves Kazma: nothing was sent, nothing
#: is counted.
_NOT_SENT_KINDS = ("daily_limit", "model_not_allowed", "owner_environment", "own_key_unreadable")
#: How many times one turn's call is sent at most (the first, and once more
#: after a failure that may pass), each with its own reservation.
ATTEMPTS = 2


def _refused_before_sending(exc: BaseException) -> bool:
    """Kazma's own refusal of the call (:data:`_NOT_SENT_KINDS`)."""
    return str(getattr(exc, "kind", "") or "") in _NOT_SENT_KINDS


def _not_sent(exc: BaseException) -> bool:
    """A failure that certainly never reached the provider: Kazma refused
    the call, or its connection never opened (``llm_provider.never_connected``,
    also when the client wrapped that error)."""
    from kazma_core.llm_provider import never_connected

    return _refused_before_sending(exc) or never_connected(exc)


def _passing(exc: BaseException, llm_error: type[Exception]) -> bool:
    """A failure worth one more attempt: time, the network (a connection
    that never opened too: it cost nothing), a transient provider error.
    Kazma's own refusals are not."""
    if isinstance(exc, llm_error):
        return bool(getattr(exc, "transient", False)) and not _refused_before_sending(exc)
    return isinstance(exc, _CALL_FAULTS)


async def _ask(d: _Driver, state: dict[str, Any], seat: dict[str, Any], client: Any, round_no: int,
               kind: str, question_id: str, llm_error: type[Exception]) -> str:
    cid, token, letter = d.council_id, d.token, str(seat["letter"])
    summaries = points.point_summaries(state["points"], state["positions"], state["seats"])
    read_up_to = max((int(m["seq"]) for m in state["messages"]), default=0)
    n = len(state["seats"])
    if kind == "opening":
        messages, max_tokens = prompts.opening_messages(state["council"], letter, n), spend.FULL_MAX_TOKENS
    elif kind == "close":
        messages, max_tokens = prompts.close_messages(state, summaries, letter), spend.CLOSE_MAX_TOKENS
    elif kind == "direct":
        question = next((m["text"] for m in state["messages"] if m["id"] == question_id), "")
        messages = prompts.direct_messages(state, summaries, letter, question, read_up_to)
        max_tokens = spend.DIRECT_MAX_TOKENS
    else:
        messages = prompts.turn_messages(state, summaries, letter, round_no, read_up_to)
        max_tokens = spend.FULL_MAX_TOKENS
    price = price_of(client)
    model_id = str(seat["model"])
    usd, tokens = spend.reservation(price, prompts.prompt_chars(messages), max_tokens,
                                    thinks_outside=spend.thinking_outside(model_id))
    try:
        info = await asyncio.to_thread(
            store.begin_turn, cid, token, kind=kind, round_no=round_no, seat=letter,
            provider=seat["provider"], model=seat["model"], reserve_usd=usd, reserve_tokens=tokens,
            closing=kind == "close", addressed_to=question_id, priced=price is not None)
    except store.NotNow:
        # Paused (a sibling's refusal at the cap, a Stop) or turned to its
        # closing since this turn began: nothing is sent.
        return ""
    if info is None:
        return await _at_cap(d, kind)
    work = "council_close" if kind == "close" else "council_seat"
    for attempt in range(1, ATTEMPTS + 1):
        try:
            answer = await call_seat(client, messages, council_id=cid, message_id=info["id"],
                                     max_tokens=max_tokens, work=work)
        except asyncio.CancelledError:
            raise
        except (llm_error, *_CALL_FAULTS) as exc:
            if attempt < ATTEMPTS and _passing(exc, llm_error):
                again = await asyncio.to_thread(store.next_attempt, cid, info["id"], token, reserve_usd=usd,
                                                reserve_tokens=tokens, sent=not _not_sent(exc),
                                                closing=kind == "close")
                if again == "ok":
                    continue
                if again == "not_now":
                    # The council paused since: the turn is asked again when
                    # it continues (its failed attempt is counted already).
                    await asyncio.to_thread(store.cut_message, cid, info["id"], note="cut_stop")
                    return ""
                if again == "cap":
                    # No room to ask it again: the turn is kept unsettled
                    # (cut, its failed attempt counted already) and asked
                    # again once the cap has room; the caller pauses the
                    # round or marks the question.
                    await asyncio.to_thread(store.cut_message, cid, info["id"], note="cut_no_room")
                    return await _at_cap(d, kind)
                await asyncio.to_thread(store.finish_turn, cid, info["id"], state="failed", sent=False,
                                        error=type(exc).__name__, note="no_answer", seat_outcome="miss")
                return ""
            return await _settle_error(d, info["id"], exc)
        await _settle_answer(d, state, info["id"], kind, answer, price)
        return ""
    return ""


async def _settle_error(d: _Driver, message_id: str, exc: BaseException) -> str:
    """Settle a call that failed. Returns ``daily_limit`` for a call the
    person's daily limit refused before it was sent (cut, counted nothing:
    the caller pauses the round or marks the question), else ""."""
    from kazma_core.errors import safe_error

    cid = d.council_id
    kind = str(getattr(exc, "kind", "") or "")
    sent = not _not_sent(exc)
    if kind == "daily_limit":
        await asyncio.to_thread(store.cut_message, cid, message_id, note="daily_limit")
        return "daily_limit"
    if not isinstance(exc, Exception):
        raise exc
    detail = safe_error(exc) if kind else type(exc).__name__
    if kind in ("model_not_allowed", "owner_environment"):
        await asyncio.to_thread(store.finish_turn, cid, message_id, state="refused", error=detail, sent=sent,
                                note=kind, seat_outcome=f"out:{kind}")
    elif "refus" in kind:
        await asyncio.to_thread(store.finish_turn, cid, message_id, state="refused", error=detail, sent=sent,
                                note="provider_refused", seat_outcome="miss")
    else:
        logger.warning("[council] seat of %s did not answer: %s", cid, type(exc).__name__)
        await asyncio.to_thread(store.finish_turn, cid, message_id, state="failed", error=detail, sent=sent,
                                note=kind or "no_answer", seat_outcome="miss")
    return ""


async def _settle_answer(d: _Driver, state: dict[str, Any], message_id: str, kind: str,
                         answer: Any, price: spend.Price | None) -> None:
    """Settle an answer. A cut-off one (``finish_reason`` "length") is the
    turn's answer as it is: a seat's call is never asked again for it."""
    cid = d.council_id
    if kind in ("opening", "full"):
        words, items, found = points.parse_positions(answer.text)
    else:
        words, items, found = answer.text.strip(), [], True
    final_kind = None
    notes = []
    if kind == "full" and prompts.is_nothing_new(words):
        final_kind, words = "short", ""
    elif not found and kind in ("opening", "full"):
        notes.append("no_positions")
    if words and len(words) > 40 and prompts.language_of(words) != state["council"]["language"]:
        notes.append("wrong_language")
    if answer.finish_reason == "length":
        notes.append("cut_by_length")
    reported = answer.tokens_in is not None and answer.tokens_out is not None
    cost = answer.cost_usd
    if cost is None and price is not None and reported:
        cost = spend.cost_of(price, answer.tokens_in, answer.tokens_out)
    thinking = answer.thinking if answer.thinking and await asyncio.to_thread(_thinking_shown) else ""
    await asyncio.to_thread(
        store.finish_turn, cid, message_id, state="done", kind=final_kind, text=words, gist=_gist(words),
        thinking=thinking, note=",".join(notes), model_answered=answer.model_answered,
        tokens_in=answer.tokens_in, tokens_out=answer.tokens_out, cost_usd=cost, items=items,
        seat_outcome="ok")


# ── What the person does ────────────────────────────────────────────────


async def _settled_state(council_id: str) -> tuple[str, str, dict[str, Any]]:
    space, asker = _scope()
    if not running(council_id):
        await asyncio.to_thread(store.settle_orphans, space, asker, council_id)
    state = await asyncio.to_thread(store.load_state, space, asker, council_id)
    if state is None:
        raise CouncilRefused("not_found")
    return space, asker, state


async def say(council_id: str, text: str, to: str = "all") -> dict[str, Any]:
    """Save the person's words at once. To everyone: the next speaker reads
    them, nobody is interrupted. To one seat: it answers outside the round."""
    from kazma_core.spaces.scope import require_scope

    text = str(text or "").strip()
    if not text:
        raise CouncilRefused("empty")
    if len(text) > SAY_MAX:
        raise CouncilRefused("too_long")
    space, asker, state = await _settled_state(council_id)
    to = str(to or "all")
    if to != "all":
        seat = next((s for s in state["seats"] if s["letter"] == to), None)
        if seat is None or seat["status"] == "out":
            raise CouncilRefused("bad_seat")
    saved = await asyncio.to_thread(store.add_me_message, space, asker, council_id, text=text, to=to,
                                    author=require_scope().asker)
    if saved is None:
        raise CouncilRefused("ended")
    d = _DRIVERS.get(council_id)
    if to == "all":
        if d is not None:
            d.wake.set()
        return saved
    # A driver holding the council answers it, and asks every waiting
    # question once more, oldest first: they are cleared before it is woken.
    # Saving the question changed the council's rev, so that driver looks
    # again before it can let go (``store.let_go_if_idle``). With none
    # holding it, one is started.
    held = await asyncio.to_thread(store.ask_waiting_again, space, asker, council_id)
    if d is not None:
        if held:
            d.asked.clear()
        d.wake.set()
    if held:
        return saved
    refused = await _drive_direct_only(council_id, space, asker)
    if refused is not None:
        # Kept, and said: the question waits for a free place. It is
        # answered when a driver takes the council (Continue, or the next
        # question with a place free).
        await asyncio.to_thread(store.mark_waiting, council_id, saved["id"], refused.code)
        return {**saved, "waiting": refused.code, "note": str(refused)}
    return saved


async def _drive_direct_only(council_id: str, space: str, asker: str) -> CouncilRefused | None:
    """A paused council answers a direct question: a driver that answers it
    and lets go, leaving the council paused. The refusal when there is no
    place for it now (the install's or the space's share of councils)."""
    token = store.new_driver_token()
    try:
        release = await _take_share(council_id, token, space, asker)
    except CouncilRefused as refused:
        store.forget_token(token)
        return refused
    if not await asyncio.to_thread(store.claim_driver, space, asker, council_id, token):
        # A driver holds it already: that one answers the question.
        store.forget_token(token)
        release()
        return None
    _launch(council_id, space, asker, token, release)
    return None


async def stop(council_id: str) -> None:
    """Stop: the council pauses, the turn being written is cut (what it had
    written is not kept) and that seat speaks again first on Continue. A
    Continue still being admitted when Stop lands is refused (``stops``)."""
    space, asker, _state = await _settled_state(council_id)
    await asyncio.to_thread(store.note_stop, space, asker, council_id)
    await asyncio.to_thread(_pause_owned, space, asker, council_id, "person")
    d = _DRIVERS.get(council_id)
    if d is not None and d.task is not None and not d.task.done():
        from kazma_core.bounded_cancel import cancel_and_wait

        await cancel_and_wait(d.task, what=f"council {council_id}", timeout=10.0)
    await asyncio.to_thread(store.cut_writing, space, asker, council_id, note="cut_stop")
    if not running(council_id):
        # No driver of this process holds it now: whatever token the row
        # still names is let go, so Continue can take it.
        state = await asyncio.to_thread(store.load_state, space, asker, council_id)
        token = str((state or {}).get("council", {}).get("driver") or "")
        if token:
            store.forget_token(token)
            await asyncio.to_thread(store.settle_orphans, space, asker, council_id)


def _pause_owned(space: str, asker: str, council_id: str, reason: str) -> bool:
    """The person's own pause (Stop, End, Delete): it pauses a closing too."""
    if store.load_state(space, asker, council_id) is None:
        return False
    return store.pause(council_id, reason, also_closing=True)


def _room(council: dict[str, Any]) -> tuple[float, int]:
    """The least cap a council goes on under: what is counted, what is held
    for calls in flight, and what is still kept back for the closing (as
    ``store.load_state`` reads it)."""
    return (float(council["spent_usd"]) + float(council["reserved_usd"]) + float(council.get("share_left_usd") or 0),
            int(council["spent_tokens"]) + int(council["reserved_tokens"])
            + int(council.get("share_left_tokens") or 0))


def _short_of_room(council: dict[str, Any], need_usd: float, need_tokens: int) -> bool:
    return not council["cap_unlimited"] and (
        float(council["cap_usd"]) < need_usd - store.USD_EPSILON or int(council["cap_tokens"]) < need_tokens
    )


def _too_low(need_usd: float, need_tokens: int) -> CouncilRefused:
    return CouncilRefused("cap_too_low", need_usd=round(need_usd + 0.00005, 4), need_tokens=need_tokens)


async def continue_council(council_id: str, *, cap_usd: Any = None, cap_tokens: Any = None,
                           closing: bool = False, allow_unlimited: bool = False) -> None:
    """Continue a paused council (raising its cap when given). One
    compare-and-set: a second press, from another tab, is refused ``busy``;
    a press a Stop overtook while it was admitted is refused ``stopped``.
    A finite cap must hold what is counted, what calls in flight hold and the
    closing's share: a raise that does not is refused, and so is going on
    (or closing with final views) after an overrun ate that share."""
    # Settling an interrupted turn can write. Check permission first.
    unlimited = _unlimited(cap_usd, allow_unlimited)
    space, asker, state = await _settled_state(council_id)
    council = state["council"]
    if council["status"] != "paused":
        raise CouncilRefused("busy" if council["status"] in store.LIVE else "ended")
    seen_stops = int(council.get("stops") or 0)
    need_usd, need_tokens = _room(council)
    new_usd = new_tokens = None
    new_unlimited = None
    if unlimited:
        _bounded_cap(None, cap_tokens)
        new_unlimited = True
    elif cap_usd not in (None, "") or cap_tokens not in (None, ""):
        new_unlimited = False
        new_usd, new_tokens = _bounded_cap(cap_usd if cap_usd not in (None, "") else council["cap_usd"],
                                           cap_tokens if cap_tokens not in (None, "") else council["cap_tokens"])
        if new_usd <= need_usd + store.USD_EPSILON or new_tokens <= need_tokens:
            raise _too_low(need_usd, need_tokens)
    elif _short_of_room(council, need_usd, need_tokens):
        raise _too_low(need_usd, need_tokens)
    await _admit(space, asker)
    if await asyncio.to_thread(_install_over):
        raise CouncilRefused("daily_limit")
    existing = _DRIVERS.get(council_id)
    own = existing.token if existing is not None and running(council_id) else ""
    if own and await asyncio.to_thread(store.resume, space, asker, council_id, own, own=own,
                                       cap_usd=new_usd, cap_tokens=new_tokens, cap_unlimited=new_unlimited,
                                       closing=closing, stops=seen_stops):
        # The driver answering a direct question takes the rounds on, and
        # asks every waiting question once more.
        existing.asked.clear()  # type: ignore[union-attr]
        existing.wake.set()  # type: ignore[union-attr]
        return
    # No driver of this process holds it (or the one that did let go just
    # now): a new driver takes it, by its own compare-and-set. A closing
    # never waits for a free place.
    token = store.new_driver_token()
    try:
        release = await _take_share(council_id, token, space, asker,
                                    closing=closing or bool(council.get("closing")))
    except CouncilRefused:
        store.forget_token(token)
        raise
    resumed = False
    try:
        resumed = await asyncio.to_thread(store.resume, space, asker, council_id, token,
                                          cap_usd=new_usd, cap_tokens=new_tokens, cap_unlimited=new_unlimited,
                                          closing=closing, stops=seen_stops)
    finally:
        if not resumed:
            store.forget_token(token)
            release()
    if not resumed:
        raise await _not_resumed(space, asker, council_id, seen_stops)
    _launch(council_id, space, asker, token, release)


async def _not_resumed(space: str, asker: str, council_id: str, seen_stops: int) -> CouncilRefused:
    """Why a Continue's compare-and-set did not take the council."""
    state = await asyncio.to_thread(store.load_state, space, asker, council_id)
    if state is None:
        return CouncilRefused("not_found")
    council = state["council"]
    if int(council.get("stops") or 0) != seen_stops:
        return CouncilRefused("stopped")
    if council["status"] != "paused":
        return CouncilRefused("busy" if council["status"] in store.LIVE else "ended")
    need_usd, need_tokens = _room(council)
    if _short_of_room(council, need_usd, need_tokens):
        return _too_low(need_usd, need_tokens)
    return CouncilRefused("busy")


async def close(council_id: str, *, final_views: bool = True) -> None:
    """Close the council. With *final_views*, each active seat gives its
    final view (paid from the part kept back); without, it ends here and
    everything said is kept."""
    space, asker, state = await _settled_state(council_id)
    status = state["council"]["status"]
    if status in ("done", "cancelled", "failed"):
        raise CouncilRefused("ended")
    if not final_views:
        d = _DRIVERS.get(council_id)
        if d is not None and d.task is not None and not d.task.done():
            from kazma_core.bounded_cancel import cancel_and_wait

            await asyncio.to_thread(_pause_owned, space, asker, council_id, "person")
            await cancel_and_wait(d.task, what=f"council {council_id}", timeout=10.0)
        await asyncio.to_thread(store.finish_council, council_id, "cancelled", "ended_by_person",
                                tenant=space, asker=asker)
        return
    if status == "paused":
        await continue_council(council_id, closing=True)
        return
    await asyncio.to_thread(store.ask_to_close, space, asker, council_id)
    d = _DRIVERS.get(council_id)
    if d is not None:
        d.wake.set()


async def rest(council_id: str, letter: str, resting: bool) -> None:
    """Rest a seat (it stops speaking and costing) or bring it back."""
    space, asker, _state = await _settled_state(council_id)
    if not await asyncio.to_thread(store.set_seat, space, asker, council_id, letter, resting=resting):
        raise CouncilRefused("bad_seat")
    d = _DRIVERS.get(council_id)
    if d is not None:
        d.wake.set()


async def delete(council_id: str) -> None:
    """Delete the council and every row of it. A running one is stopped
    first."""
    space, asker = _scope()
    if await asyncio.to_thread(store.load_state, space, asker, council_id) is None:
        raise CouncilRefused("not_found")
    d = _DRIVERS.get(council_id)
    if d is not None and d.task is not None and not d.task.done():
        from kazma_core.bounded_cancel import cancel_and_wait

        await asyncio.to_thread(_pause_owned, space, asker, council_id, "person")
        await cancel_and_wait(d.task, what=f"council {council_id}", timeout=10.0)
    if not await asyncio.to_thread(store.delete_council, space, asker, council_id):
        raise CouncilRefused("not_found")


async def read(council_id: str, *, after: int = 0) -> dict[str, Any] | None:
    """The council as the page reads it (``council.view``), or None for one
    that is not this person's in this space. Writes nothing."""
    from kazma_core.council import view

    space, asker = _scope()
    state = await asyncio.to_thread(store.load_state, space, asker, council_id)
    if state is None:
        return None
    shown = await asyncio.to_thread(_thinking_shown)
    labels = await asyncio.to_thread(_provider_labels)
    return view.page_state(state, after=after, thinking_shown=shown, running=running(council_id), labels=labels)


async def listing() -> list[dict[str, Any]]:
    """This person's councils in this space, newest first. Built off the
    loop: each row works out its points."""
    space, asker = _scope()
    return await asyncio.to_thread(_listed, space, asker)


def _listed(space: str, asker: str) -> list[dict[str, Any]]:
    from kazma_core.council import view

    rows = store.list_councils(space, asker)
    labels = _provider_labels()
    return [view.list_row(r, labels) for r in rows]


def _provider_labels() -> dict[str, str]:
    """Each provider row's name as the pages show it, as the model list
    labels it (``models.options``: its display name, else its name).
    Blocking."""
    from kazma_core.model_registry import get_model_registry

    labels: dict[str, str] = {}
    for row in get_model_registry().list_providers():
        name = str(row.get("name") or "")
        labels[name] = str(row.get("display_name") or name)
    return labels

