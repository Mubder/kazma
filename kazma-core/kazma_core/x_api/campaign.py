"""One operator's working plan. A slot is linked to its booking in the same transaction."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kazma_core.x_api.publication_store import PublicationConflictError

_ID = r"^[a-f0-9-]{36}$"


class Slot(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    id: str = Field(pattern=_ID)
    text: str = Field(max_length=2000)
    when: str = Field(pattern=r"^([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2})?$")


class Campaign(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    id: str = Field(pattern=_ID)
    account: str = Field(pattern=r"^[0-9]{1,20}$")
    zone: str = Field(min_length=1, max_length=96)
    objective: str = Field(max_length=240)
    occasion: str = Field(max_length=100)
    day: str = Field(pattern=r"^([0-9]{4}-[0-9]{2}-[0-9]{2})?$")
    unit_cents: int | None = Field(default=None, ge=0, le=100000000)
    slots: list[Slot] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def validate_plan(self) -> Campaign:
        if len({slot.id for slot in self.slots}) != len(self.slots):
            raise ValueError("Choose a separate slot for each post.")
        try:
            ZoneInfo(self.zone)
            if self.day:
                date.fromisoformat(self.day)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Check the occasion date and time zone.") from exc
        return self


class CampaignReview(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    id: str = Field(pattern=_ID)
    slot: str = Field(pattern=_ID)
    revision: int = Field(ge=1)
    confirmed: bool


def preserve_slots(previous: dict, content: dict) -> None:
    """An older client can still save the normal composer without erasing the plan."""
    old = previous.get("campaign")
    content.pop("reservations", None)
    if not old:
        return
    current = content.setdefault("campaign", old)
    if not current or current["id"] != old["id"]:
        return
    links = previous.get("reservations", {})
    if (any(item["id"] in links and item not in current["slots"] for item in old["slots"])
            or (links and any(old[k] != current[k] for k in ("zone", "account")))):
        raise PublicationConflictError("A campaign post has already been booked. Refresh the plan.")
    content["reservations"] = links


def link_slot(conn: sqlite3.Connection, *, tenant: str, account: str, text: str, due_at: float,
              review: CampaignReview, actor: str, operation: str) -> dict[str, Any]:
    """Bind to the operator's saved revision, including the exact civil time and account."""
    from kazma_core.cron.timing import resolve_timing

    row = conn.execute("SELECT content FROM x_composers WHERE tenant_id=? AND actor=? AND revision=?",
                       (tenant, actor, review.revision)).fetchone()
    content = json.loads(row[0]) if row else {}
    plan = content.get("campaign") or {}
    slot = next((s for s in plan.get("slots", []) if s["id"] == review.slot), None)
    links = content.setdefault("reservations", {})
    if (not review.confirmed or not slot or review.slot in links or account != plan["account"]
            or review.id != plan["id"] or not plan["objective"].strip() or not plan["occasion"].strip()
            or not plan["day"] or not slot["when"] or slot["text"].strip() != text):
        raise PublicationConflictError("Review the saved campaign, occasion and unbooked post again.")
    try:
        resolved = resolve_timing(slot["when"], zone=ZoneInfo(plan["zone"]), zone_name=plan["zone"])
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise PublicationConflictError("Check the campaign time and zone.") from exc
    if resolved.first.timestamp() != due_at:
        raise PublicationConflictError("The time differs from the reviewed campaign post.")
    links[review.slot] = operation
    conn.execute("UPDATE x_composers SET content=? WHERE tenant_id=? AND actor=?",
                 (json.dumps(content, ensure_ascii=False), tenant, actor))
    return {**{k: plan[k] for k in ("id", "objective", "occasion", "day", "zone", "unit_cents")},
            "slot": review.slot, "revision": review.revision, "size": len(plan["slots"])}


def report(conn: sqlite3.Connection, tenant: str, links: dict[str, str]) -> dict[str, Any]:
    """The reservation stays locked after cancellation, lost responses and ledger pruning."""
    result = {}
    for slot, ident in links.items():
        row = conn.execute("SELECT id, state, due_at, version, tweet_id, reason, metadata FROM x_operations "
                           "WHERE tenant_id=? AND id=? AND origin='schedule'", (tenant, ident)).fetchone()
        if row:
            detail = dict(row)
            detail["booked"] = json.loads(detail.pop("metadata"))["campaign"]
            result[slot] = detail
        else:
            result[slot] = {"id": ident, "state": "unavailable"}
    return result
