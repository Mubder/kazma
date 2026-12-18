"""Rows to what the Council page reads. Pure.

The person sees the real names (the seats' providers and models); the
models never do (``council.prompts.hide_names``). A seat's thinking is
handed out only while the show-thinking setting is on, and was stored only
while it was on.
"""

from __future__ import annotations

import logging
from typing import Any

from kazma_core.council import points, steps

__all__ = ["list_row", "page_state"]

logger = logging.getLogger(__name__)

_COUNCIL_FIELDS = (
    "id", "title", "subject", "language", "status", "pause_reason", "stop_reason", "round", "max_rounds",
    "closing", "cap_usd", "cap_tokens", "spent_usd", "spent_tokens", "reserved_usd", "reserved_tokens",
    "close_reserve_usd", "close_reserve_tokens", "share_left_usd", "share_left_tokens", "sealed_view", "created_at",
    "progress_at", "ended_at", "rev",
)
_MESSAGE_FIELDS = (
    "id", "seq", "round", "kind", "seat", "author", "addressed_to", "text", "gist", "state", "error",
    "provider", "model_asked", "model_answered", "read_up_to", "tokens_in", "tokens_out", "cost_usd",
    "counted_tokens", "created_at", "done_at", "rev",
)


def _notes(raw: Any) -> list[str]:
    return [n for n in str(raw or "").split(",") if n]


def page_state(state: dict[str, Any], *, after: int = 0, thinking_shown: bool = False,
               running: bool = False, labels: dict[str, str] | None = None) -> dict[str, Any]:
    """Everything the page draws for one council: the council, its seats
    (with what each is doing, its cost and its tallies), its points with
    their statuses, and its messages with ``rev`` above *after*."""
    council = {k: state["council"].get(k) for k in _COUNCIL_FIELDS}
    council["cap_unlimited"] = bool(state["council"].get("cap_unlimited"))
    if council["cap_unlimited"]:
        council["cap_usd"] = council["cap_tokens"] = None
    #: Some model has no price: the dollars are a floor ("at least").
    council["at_least"] = bool(state["council"].get("unpriced"))
    #: Some call is counted at its worst case (cut, failed, or no usage
    #: report): the dollars may be more than was charged ("up to").
    council["estimated"] = bool(state["council"].get("estimated"))
    council["orphaned"] = bool(state["council"].get("orphaned"))
    council["running"] = bool(running)
    council["thinking_shown"] = bool(thinking_shown)
    summaries = points.point_summaries(state["points"], state["positions"], state["seats"])
    tallies = points.seat_tallies(summaries)
    activity = steps.seat_activity(state)
    by_message: dict[str, list[dict[str, Any]]] = {}
    for pos in state["positions"]:
        by_message.setdefault(str(pos["message_id"]), []).append(pos)
    # Each seat's share of what the store counted: the seats add up to the
    # council's total (``spent_usd``), cut and failed calls included.
    spent: dict[str, dict[str, Any]] = {}
    for m in state["messages"]:
        if not m["seat"] or m["state"] == "writing":
            continue
        s = spent.setdefault(str(m["seat"]), {"cost_usd": 0.0, "cost_known": True, "estimated": False,
                                               "tokens": 0, "turns": 0})
        s["cost_usd"] += float(m["cost_usd"] or 0.0)
        s["tokens"] += int(m.get("counted_tokens") or 0)
        if int(m.get("counted_tokens") or 0) and not int(m["cost_known"]):
            s["cost_known"] = False
        if int(m.get("estimated") or 0):
            s["estimated"] = True
        if m["state"] == "done":
            s["turns"] += 1
    seats = []
    for s in state["seats"]:
        letter = str(s["letter"])
        money = spent.get(letter, {"cost_usd": 0.0, "cost_known": True, "estimated": False, "tokens": 0,
                                   "turns": 0})
        seats.append({
            "letter": letter, "provider": s["provider"], "model": s["model"], "label": s["label"] or s["model"],
            "provider_label": (labels or {}).get(s["provider"]) or s["provider"],
            "status": s["status"], "out_reason": s["out_reason"], "doing": activity.get(letter, "waiting"),
            "cost_usd": round(money["cost_usd"], 6), "cost_known": money["cost_known"],
            "estimated": money["estimated"],
            "tokens": money["tokens"], "turns": money["turns"],
            "agrees": tallies.get(letter, {}).get("agrees", 0),
            "disputes": tallies.get(letter, {}).get("disputes", 0),
        })
    messages = []
    for m in state["messages"]:
        if int(m["rev"]) <= int(after):
            continue
        row = {k: m.get(k) for k in _MESSAGE_FIELDS}
        row["cost_known"] = bool(m["cost_known"])
        row["estimated"] = bool(m.get("estimated"))
        row["notes"] = _notes(m.get("note"))
        row["thinking"] = m["thinking"] if thinking_shown else ""
        row["positions"] = [
            {"point": int(p["point"]), "version": int(p["version"]), "stance": p["stance"], "why": p["why"],
             "changed": bool(p["changed_because"]) or False}
            for p in by_message.get(str(m["id"]), [])]
        messages.append(row)
    order = []
    if council["status"] == "running" and int(council["round"] or 1) >= 2:
        letters = [str(s["letter"]) for s in state["seats"]]
        order = [x for x in steps.round_order(letters, int(council["round"]))
                 if activity.get(x) in ("next", "waiting")]
    return {"council": council, "seats": seats, "points": summaries, "messages": messages,
            "waiting": order, "rev": int(council["rev"] or 0), "full": not after}


def list_row(row: dict[str, Any], labels: dict[str, str] | None = None) -> dict[str, Any]:
    """One council in the saved list, with how many of its points every
    model agrees to (never proven in stage 1) and how many are in dispute."""
    subject = str(row.get("subject") or "")
    summaries = points.point_summaries(row.get("points") or [], row.get("positions") or [], row.get("seats") or [])
    return {
        "agreed": sum(1 for s in summaries if s["status"] == "agreed_unproven"),
        "disputed": sum(1 for s in summaries if s["status"] in ("dispute", "standing")),
        "points": len(summaries),
        "id": row["id"], "title": row.get("title") or "", "subject": subject[:300],
        "status": row["status"], "pause_reason": row.get("pause_reason") or "",
        "stop_reason": row.get("stop_reason") or "", "round": int(row.get("round") or 1),
        "spent_usd": float(row.get("spent_usd") or 0.0), "at_least": bool(row.get("unpriced")),
        "estimated": bool(row.get("estimated")), "cap_unlimited": bool(row.get("cap_unlimited")),
        "created_at": row.get("created_at"), "ended_at": row.get("ended_at"),
        "seats": [{"letter": s["letter"], "label": s["label"] or s["model"], "provider": s["provider"],
                   "provider_label": (labels or {}).get(s["provider"]) or s["provider"],
                   "status": s["status"]} for s in row.get("seats", [])],
    }
