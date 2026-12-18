"""The council's next step, worked out from its stored rows alone. Pure.

The driver (``council.engine``) asks :func:`next_step` after every change
and does what it says; nothing about where the council is lives only in
memory. A turn is taken once its message is settled (``done``, ``failed``
or ``refused``). A turn cut by a Stop or a restart is not settled, so it is
asked again, once, when the council continues: the cut row stays as it is.

* Round 1 is the **opening**: every active seat answers alone, before
  seeing the others.
* Later rounds: each active seat speaks in turn, one at a time; the first
  speaker rotates every round (:func:`round_order`).
* The council closes when the person asks, when its most rounds are
  reached, or when every active seat had nothing new in a round and no
  message of the person's is unread. Closing asks each active seat for its
  final view, and finishes once they are settled and no answer to the
  person is being written.
* A direct question is pending until it is answered, being answered, or
  marked as waiting (:func:`pending_direct`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

__all__ = ["ROUND_CEILING", "SETTLED", "Step", "next_step", "pending_direct", "round_order",
           "seat_activity"]

logger = logging.getLogger(__name__)

#: A message whose seat's turn is taken. A cut one is not.
SETTLED = ("done", "failed", "refused")
#: The most rounds any council runs, limit or not; the cap is the real bound.
ROUND_CEILING = 20
_ROUND_KINDS = ("full", "short")


@dataclass(frozen=True)
class Step:
    """What the driver does next.

    ``opening`` / ``close``: these seats answer, in parallel. ``turn``: this
    seat speaks in this round. ``advance``: start round ``round``.
    ``closing``: turn to the closing. ``finish``: the closing is done.
    ``pause``: stop and ask the person (``reason``). ``idle``: nothing to do."""

    kind: str
    letters: tuple[str, ...] = ()
    round: int = 0
    reason: str = ""


def round_order(letters: list[str], round_no: int) -> list[str]:
    """The seats' speaking order in *round_no*: their letters, rotated by
    one each round so the first speaker changes."""
    ordered = sorted(letters)
    if not ordered:
        return []
    k = max(0, round_no - 2) % len(ordered)
    return ordered[k:] + ordered[:k]


def _active(state: dict[str, Any]) -> list[str]:
    return [str(s["letter"]) for s in state["seats"] if s["status"] == "active"]


def _turns(state: dict[str, Any], round_no: int, kinds: tuple[str, ...]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for m in state["messages"]:
        if m["kind"] in kinds and int(m["round"]) == round_no and m["seat"]:
            out.setdefault(str(m["seat"]), []).append(m)
    return out


def _settled(ms: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((m for m in reversed(ms) if m["state"] in SETTLED), None)


def _writing(ms: list[dict[str, Any]]) -> bool:
    return any(m["state"] == "writing" for m in ms)


def _unread_by_someone(state: dict[str, Any], round_no: int, active: list[str]) -> bool:
    """A message of the person's to everyone that an active seat had not
    read when it last spoke in *round_no*."""
    mine = [int(m["seq"]) for m in state["messages"] if m["kind"] == "me" and m["addressed_to"] == "all"]
    if not mine:
        return False
    last_said = max(mine)
    turns = _turns(state, round_no, _ROUND_KINDS)
    for letter in active:
        done = _settled(turns.get(letter, []))
        if done is None or int(done["read_up_to"]) < last_said:
            return True
    return False


def next_step(state: dict[str, Any]) -> Step:
    """The next step for a council in *state* (the store's ``load_state``),
    when the driver's round lane is free."""
    council = state["council"]
    status = council["status"]
    active = _active(state)
    if status == "closing":
        closes_any: dict[str, list[dict[str, Any]]] = {}
        for m in state["messages"]:
            if m["kind"] == "close" and m["seat"]:
                closes_any.setdefault(str(m["seat"]), []).append(m)
        pending = tuple(a for a in sorted(active)
                        if _settled(closes_any.get(a, [])) is None and not _writing(closes_any.get(a, [])))
        if pending:
            return Step("close", pending, round=int(council["round"]))
        if any(_writing(ms) for ms in closes_any.values()):
            return Step("idle")
        if any(m["kind"] == "direct" and m["state"] == "writing" for m in state["messages"]):
            # An answer to the person in flight is waited for, never cut.
            return Step("idle")
        return Step("finish")
    if status != "running":
        return Step("idle")
    if len(active) < 2:
        return Step("pause", reason="few_seats")
    round_no = int(council["round"])
    if round_no <= 1:
        turns = _turns(state, 1, ("opening",))
        pending = tuple(a for a in sorted(active)
                        if _settled(turns.get(a, [])) is None and not _writing(turns.get(a, [])))
        if pending:
            return Step("opening", pending, round=1)
        if any(_writing(ms) for ms in turns.values()):
            return Step("idle")
    else:
        turns = _turns(state, round_no, _ROUND_KINDS)
        if any(_writing(ms) for ms in turns.values()):
            return Step("idle")
        letters = [str(s["letter"]) for s in state["seats"]]
        for letter in round_order(letters, round_no):
            if letter in active and _settled(turns.get(letter, [])) is None:
                return Step("turn", (letter,), round=round_no)
    max_rounds = int(council.get("max_rounds") or 0)
    if (max_rounds and round_no >= max_rounds) or round_no >= ROUND_CEILING:
        return Step("closing", reason="rounds")
    if round_no >= 2 and not _unread_by_someone(state, round_no, active):
        turns = _turns(state, round_no, _ROUND_KINDS)
        if all((_settled(turns.get(a, [])) or {}).get("kind") == "short" for a in active):
            return Step("closing", reason="nothing_new")
    return Step("advance", round=round_no + 1)


def _waiting(m: dict[str, Any]) -> bool:
    """A question a driver could not answer, marked so (``store.WAITING``):
    not started again until the store clears the mark (a driver taking the
    council, the person's next question, or room freed: ``store.FOR_ROOM``)."""
    return any(n.startswith("waiting_") for n in str(m.get("note") or "").split(","))


def pending_direct(state: dict[str, Any]) -> list[tuple[str, str]]:
    """The person's direct questions not yet answered nor being answered
    nor marked as waiting: ``(question message id, seat letter)``, oldest
    first. A seat that is out answers none."""
    status = {str(s["letter"]): s["status"] for s in state["seats"]}
    answered = {str(m["addressed_to"]) for m in state["messages"]
                if m["kind"] == "direct" and (m["state"] in SETTLED or m["state"] == "writing")}
    out = []
    for m in state["messages"]:
        to = str(m["addressed_to"])
        if (m["kind"] == "me" and to in status and status[to] != "out" and str(m["id"]) not in answered
                and not _waiting(m)):
            out.append((str(m["id"]), to))
    return out


def seat_activity(state: dict[str, Any]) -> dict[str, str]:
    """What each seat is doing now, for the page: ``writing``, ``next``,
    ``waiting``, ``spoke``, ``quiet`` (nothing new), ``failed``,
    ``resting``, ``out`` or ``finished``."""
    council = state["council"]
    out: dict[str, str] = {}
    round_no = int(council["round"])
    letters = [str(s["letter"]) for s in state["seats"]]
    kinds = ("opening",) if round_no <= 1 else _ROUND_KINDS
    turns = _turns(state, round_no, kinds)
    writing = {str(m["seat"]) for m in state["messages"] if m["state"] == "writing" and m["seat"]}
    active = _active(state)
    nxt = ""
    if council["status"] == "running" and round_no >= 2:
        nxt = next((a for a in round_order(letters, round_no)
                    if a in active and a not in writing and _settled(turns.get(a, [])) is None), "")
    for s in state["seats"]:
        letter = str(s["letter"])
        if s["status"] in ("resting", "out"):
            out[letter] = str(s["status"])
        elif letter in writing:
            out[letter] = "writing"
        elif council["status"] in ("done", "cancelled", "failed"):
            out[letter] = "finished"
        else:
            done = _settled(turns.get(letter, []))
            if done is None:
                out[letter] = "next" if letter == nxt else "waiting"
            elif done["state"] != "done":
                out[letter] = "failed"
            else:
                out[letter] = "quiet" if done["kind"] == "short" else "spoke"
    return out
