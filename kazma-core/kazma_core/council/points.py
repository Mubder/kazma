"""Positions in, statuses out. Pure: no I/O, no model.

Each answer ends with a small block of the model's own positions on
numbered points (:func:`parse_positions`). Code, never a model, works out
each point's status from them (:func:`point_summaries`):

* **open**: an active seat has not taken a position on the point's wording;
* **agreed, not proven**: every active seat agrees to the same wording.
  Stage 1 has no sources, so nothing is ever "agreed" with proof;
* **in dispute**: positions differ;
* **standing dispute**: positions differ, and every active seat restated
  its position unchanged in the latest round it spoke on the point.

A position's seat is the speaking seat, set by the engine: a line in the
block that names another seat ("Seat B: agree") is not a form the parser
reads, and nothing in the text can speak for another seat. Rewording a
point makes a new version; positions on the old wording do not count for
the new one.
"""

from __future__ import annotations

import logging
import re
from typing import Any

__all__ = ["STANCES", "parse_positions", "point_summaries", "seat_tallies"]

logger = logging.getLogger(__name__)

STANCES = ("agree", "disagree", "unsure")

#: The most positions one answer gives, and the most new points it opens.
MAX_ITEMS = 12
MAX_NEW = 3

_STANCE_WORDS = {
    "agree": "agree", "agrees": "agree", "agreed": "agree", "yes": "agree",
    "موافق": "agree", "أوافق": "agree", "اوافق": "agree", "موافقة": "agree",
    "disagree": "disagree", "disagrees": "disagree", "against": "disagree", "no": "disagree",
    "معارض": "disagree", "أعارض": "disagree", "اعارض": "disagree", "معارضة": "disagree",
    "unsure": "unsure", "undecided": "unsure", "unclear": "unsure",
    "متردد": "unsure", "مترددة": "unsure",
}
_HEAD_WORDS = ("positions", "المواقف")
_END_WORDS = ("end", "نهاية")
#: Markdown a model may wrap a line in: bullets, emphasis, headings, code.
_DECOR = " \t*#`>_-•"

# Every pattern here reads model text: each is linear (no nested repeats).
_POINT_LINE = re.compile(r"(?:P|ن)\s?(\d{1,3})\s?[:：.)\-–—]?\s?(.*)", re.IGNORECASE)
_NEW_LINE = re.compile(r"(?:NEW|جديد|جديدة|جديده)\s?[:：]\s?(.*)", re.IGNORECASE)
_REWORD_LINE = re.compile(r"(?:REWORD|إعادة صياغة|اعاده صياغه)\s?(?:P|ن)\s?(\d{1,3})\s?[:：]\s?(.*)", re.IGNORECASE)
_LEAD = re.compile(r"[\s:：\-–—,،|]+")


def _bare(line: str) -> str:
    return line.strip().strip(_DECOR).strip()


def _stance(part: str) -> tuple[str, str] | None:
    """``agree — because ...`` as ``("agree", "because ...")``."""
    text = part.strip().strip(_DECOR).strip()
    if not text:
        return None
    word = re.split(r"[\s:：\-–—,،|.]", text, maxsplit=1)[0]
    stance = _STANCE_WORDS.get(word.casefold().strip(_DECOR))
    if stance is None:
        return None
    rest = text[len(word):]
    return stance, _LEAD.sub(" ", rest, count=1).strip() if rest[:1] in " :：-–—,،|" else rest.strip()


def _is_head(line: str) -> bool:
    return _bare(line).rstrip(":：").casefold() in _HEAD_WORDS


def parse_positions(text: str) -> tuple[str, list[dict[str, Any]], bool]:
    """Split an answer into its words and its positions.

    Returns ``(words, items, found)``: the answer without the block; the
    positions (``{"point": n, "stance", "why"}``, ``{"new": True, "name",
    "statement", "stance", "why"}`` or ``{"point": n, "reword": statement,
    "stance", "why"}``); and whether a block was there at all."""
    lines = (text or "").splitlines()
    start = next((i for i in range(len(lines) - 1, -1, -1) if _is_head(lines[i])), None)
    if start is None:
        return (text or "").strip(), [], False
    words = "\n".join(lines[:start]).rstrip()
    items: list[dict[str, Any]] = []
    new = 0
    for raw in lines[start + 1:]:
        line = _bare(raw)
        if not line:
            continue
        if line.rstrip(".").casefold() in _END_WORDS:
            break
        if len(items) >= MAX_ITEMS:
            break
        m = _REWORD_LINE.match(line)
        if m:
            parts = m.group(2).split("|")
            said = _stance(parts[-1]) if len(parts) >= 2 else None
            if said and parts[0].strip():
                items.append({"point": int(m.group(1)), "reword": parts[0].strip(), "stance": said[0],
                              "why": said[1]})
            continue
        m = _NEW_LINE.match(line)
        if m:
            parts = [p.strip() for p in m.group(1).split("|")]
            said = _stance(parts[-1]) if len(parts) >= 3 else None
            if said and parts[0] and parts[1] and new < MAX_NEW:
                items.append({"new": True, "name": parts[0], "statement": parts[1], "stance": said[0],
                              "why": said[1]})
                new += 1
            continue
        m = _POINT_LINE.match(line)
        if m:
            said = _stance(m.group(2))
            if said:
                items.append({"point": int(m.group(1)), "stance": said[0], "why": said[1]})
    return words, items, True


def _active(seats: list[dict[str, Any]]) -> list[str]:
    return [str(s["letter"]) for s in seats if s.get("status") == "active"]


def point_summaries(points: list[dict[str, Any]], positions: list[dict[str, Any]],
                    seats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each point at its current wording: its status and where each seat
    stands. Worked out from the stored positions alone."""
    active = _active(seats)
    letters = [str(s["letter"]) for s in seats]
    current: dict[int, dict[str, Any]] = {}
    first: dict[int, dict[str, Any]] = {}
    for p in points:
        n = int(p["number"])
        first.setdefault(n, p)
        if n not in current or int(p["version"]) > int(current[n]["version"]):
            current[n] = p
    by_point: dict[tuple[int, int], dict[str, list[dict[str, Any]]]] = {}
    for pos in positions:
        if str(pos.get("kind") or "open") != "open":
            continue
        key = (int(pos["point"]), int(pos["version"]))
        by_point.setdefault(key, {}).setdefault(str(pos["seat"]), []).append(pos)
    out = []
    for n in sorted(current):
        p = current[n]
        version = int(p["version"])
        said = by_point.get((n, version), {})
        stances: dict[str, dict[str, Any]] = {}
        for letter in letters:
            mine = said.get(letter) or []
            if not mine:
                continue
            last = mine[-1]
            changed = len(mine) >= 2 and mine[-2]["stance"] != last["stance"]
            stances[letter] = {"stance": last["stance"], "why": last["why"], "round": int(last["round"]),
                               "message_id": last["message_id"], "changed": changed,
                               "no_reason": changed and not str(last.get("why") or "").strip()}
        out.append({
            "number": n, "version": version, "name": first[n]["name"], "statement": p["statement"],
            "opened_by": first[n]["opened_by"], "reworded_by": p["opened_by"] if version > 1 else "",
            "round": int(first[n]["round"]), "stances": stances,
            "status": _status(active, stances, said),
        })
    return out


def _status(active: list[str], stances: dict[str, dict[str, Any]],
            said: dict[str, list[dict[str, Any]]]) -> str:
    if not active or any(a not in stances for a in active):
        return "open"
    taken = {stances[a]["stance"] for a in active}
    if taken == {"agree"}:
        return "agreed_unproven"
    latest = max(int(stances[a]["round"]) for a in active)
    standing = all(
        len(said[a]) >= 2 and said[a][-1]["stance"] == said[a][-2]["stance"]
        and int(said[a][-1]["round"]) == latest and int(said[a][-2]["round"]) < latest
        for a in active)
    return "standing" if standing else "dispute"


def seat_tallies(summaries: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """How many points each seat agrees with and disputes, now."""
    out: dict[str, dict[str, int]] = {}
    for s in summaries:
        for letter, st in s["stances"].items():
            t = out.setdefault(letter, {"agrees": 0, "disputes": 0})
            if st["stance"] == "agree":
                t["agrees"] += 1
            elif st["stance"] == "disagree":
                t["disputes"] += 1
    return out
