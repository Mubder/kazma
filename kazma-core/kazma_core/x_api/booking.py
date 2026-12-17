"""Shared booking + publish logic for X posts.

``book_x_post`` is used by BOTH the chat tool (``x_schedule_post``) and the
Web Scheduled page / X Studio so the ToU policy is applied identically no
matter where a post is booked. HITL approval happens on the chat/agent path;
the human authoring a draft in the Web UI is the approval for that path.

``publish_x_post`` is the single immediate-post choke (chat ``x_post`` and
X Studio Post now). Policy first, then one ``POST /2/tweets``, then ledger.

Policy applied at booking:
  * connector enabled + configured (``can_post``) and scheduling not killed
  * ``evaluate_post`` fail-safes (length, mentions, cashtags, hashtags, dedupe,
    caps on already-fired posts)
  * future-only fire time
  * quota reservation — pending scheduled posts count toward the daily/monthly
    caps so the schedule cannot be used to exceed them
  * dedupe against pending drafts
"""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from kazma_core.x_api.campaign import CampaignReview

__all__ = ["book_x_post", "book_x_repost", "delete_x_post", "publish_x_post"]


# The shared timing parser accepts one RECURRING form ("daily at 9am") and
# collapses it to the next single occurrence. That is correct for cron,
# which reschedules itself after each run, and wrong for scheduled X posts,
# where the fire loop is deliberately one-shot.
_RECURRING_TIMING = re.compile(r"^\s*(daily|hourly|weekly|every)\b", re.IGNORECASE)


def _parse_when(when: str) -> float:
    """Parse a timing expression into a future epoch. Raises ValueError.

    Recurring expressions are refused rather than silently degraded. The
    parser would happily turn "daily at 9am" into tomorrow at 09:00, the
    post would fire once, and the operator would believe they had scheduled
    a daily tweet -- a silent single-shot dressed as a recurrence.

    Refusing is also the right answer on the merits, not just a limitation
    of the fire loop. The post ledger enforces a duplicate window
    (``connectors.x.duplicate_window_days``, 30 by default) and X itself
    rejects identical tweets, so an honestly-implemented daily repeat of the
    same text would start failing on its second run. Recurring identical
    posts are also the pattern automation rules flag.

    Recurring work that genuinely needs to repeat belongs on the cron path,
    which reschedules itself correctly after every fire.

    Everything else is the one time model cron uses
    (:func:`kazma_core.cron.timing.resolve_timing`, Scheduled audit SCH-E09):
    the same string is the same instant on both paths -- RFC 3339 with ``Z``
    or an offset, a time without one read in the operator's zone, future and
    finite, a local time the clock skips or repeats refused with the zone
    named. Blocking (a settings read for the zone).
    """
    from kazma_core.cron.scheduler import resolve_cron_zone
    from kazma_core.cron.timing import TimingError, looks_recurring, resolve_timing

    raw = (when or "").strip()
    if _RECURRING_TIMING.match(raw) or looks_recurring(raw):
        raise ValueError(
            f"'{raw}' is a recurring time, and scheduled X posts fire once. "
            "Give a one-off time instead ('2h', '2026-09-01T09:00', or an ISO "
            "timestamp). For something that must repeat, schedule a recurring "
            "task rather than a post -- X rejects identical tweets, so the "
            "same text cannot be republished on a schedule anyway."
        )
    zone, zone_name = resolve_cron_zone()
    try:
        resolved = resolve_timing(raw, zone=zone, zone_name=zone_name)
    except TimingError as exc:
        raise ValueError(str(exc)) from None
    epoch = resolved.first.timestamp()
    if epoch <= time.time():
        raise ValueError("The requested time is in the past. Pick a future time.")
    return epoch


def book_x_post(
    *,
    text: str,
    when: str,
    reply_to_id: str = "",
    tenant_id: str | None = None,
    thread_id: str = "",
    delivery_target: str = "",
    idempotency_key: str = "",
    proposal_id: str = "",
    media_ids: list[str] | None = None,
    quote_tweet_id: str = "",
    studio_review: tuple[str, str] | None = None,
    expected_audience: str = "",
    campaign_review: tuple[str, CampaignReview] | None = None,
) -> tuple[bool, dict[str, Any]]:
    """Validate + store a scheduled X post. Returns ``(ok, payload)``.

    ``payload`` is a JSON-ready dict: on success it carries ``scheduled``,
    ``id``, ``text``, ``fire_at``, ``tz``; on failure a single ``error``.
    """
    from kazma_core.cron.scheduler import resolve_cron_zone
    from kazma_core.spaces.features import tool_work_refusal, work_refusal
    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_core.spaces.scope import bound_asker
    from kazma_core.x_api.ownership import x_tenant_id
    from kazma_core.x_api.publication_service import schedule
    from kazma_core.x_api.schedule import x_schedule_enabled

    if not x_schedule_enabled():
        return False, {"error": "X post scheduling is disabled (KAZMA_X_SCHEDULE / KAZMA_X_POST)."}
    # None named: the X account's space, the bound one (Spaces S1-02).
    if tenant_id is not None and tenant_id != x_tenant_id():
        return False, {"error": "Scheduled publication tenant does not match authenticated context."}
    # X Studio's admission (Spaces S2-11): every booking -- the tool, X
    # Studio, the Scheduled page -- passes here, and the person booking is
    # recorded on the row, so the post is held to them when it fires too
    # (``x_work_scope``): switched off later, their posts wait.
    booker = bound_asker() or ""
    try:
        # The person's tool switch too (Spaces S2-01): x_schedule_post
        # switched off for them is off at every door that books.
        refused = work_refusal("x_studio", booker) or tool_work_refusal("x_schedule_post", booker)
    except IdentityUnavailable:
        return False, {"error": "Accounts cannot be read right now; nothing was booked.",
                       "code": "identity_unavailable"}
    if refused:
        return False, {"error": refused, "code": "feature_off"}
    try:
        fire_at = _parse_when(when)
    except ValueError as exc:
        return False, {"error": str(exc)}
    _zone, zone_name = resolve_cron_zone()
    return schedule(text=text, fire_at=fire_at, reply_to_id=reply_to_id or "", idempotency_key=idempotency_key,
                    metadata={"thread_id": thread_id, "delivery_target": delivery_target,
                              "tz": zone_name, "proposal_id": proposal_id,
                              **({"studio_review": studio_review} if studio_review is not None else {}),
                              **({"campaign_review": campaign_review} if campaign_review is not None else {}),
                              **({"expected_audience": expected_audience} if expected_audience else {}),
                              **({"booker": booker} if booker else {}),
                              **({"media_ids": list(media_ids)} if media_ids else {}),
                              **({"quote_tweet_id": str(quote_tweet_id).strip()} if quote_tweet_id else {})})


def book_x_repost(
    *,
    tweet_id: str,
    when: str,
    tenant_id: str | None = None,
    thread_id: str = "",
    delivery_target: str = "",
) -> tuple[bool, dict[str, Any]]:
    """Book a repost the way ``book_x_post`` books a post. ``(ok, payload)``."""
    from kazma_core.spaces.features import tool_work_refusal, work_refusal
    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_core.spaces.scope import bound_asker
    from kazma_core.x_api.ownership import x_tenant_id
    from kazma_core.x_api.publication_service import schedule_repost
    from kazma_core.x_api.schedule import x_schedule_enabled

    if not x_schedule_enabled():
        return False, {"error": "X post scheduling is disabled (KAZMA_X_SCHEDULE / KAZMA_X_POST)."}
    if tenant_id is not None and tenant_id != x_tenant_id():
        return False, {"error": "Scheduled publication tenant does not match authenticated context."}
    booker = bound_asker() or ""
    try:
        refused = work_refusal("x_studio", booker) or tool_work_refusal("x_schedule_repost", booker)
    except IdentityUnavailable:
        return False, {"error": "Accounts cannot be read right now; nothing was booked.",
                       "code": "identity_unavailable"}
    if refused:
        return False, {"error": refused, "code": "feature_off"}
    try:
        fire_at = _parse_when(when)
    except ValueError as exc:
        return False, {"error": str(exc)}
    return schedule_repost(
        tweet_id=tweet_id, fire_at=fire_at,
        metadata={"thread_id": thread_id, "delivery_target": delivery_target,
                  **({"booker": booker} if booker else {})},
    )


async def publish_x_post(
    *,
    text: str,
    reply_to_id: str = "",
    idempotency_key: str = "",
    origin: str = "immediate",
    metadata: dict[str, Any] | None = None,
    quote_tweet_id: str = "",
) -> tuple[bool, dict[str, Any]]:
    """Validate + POST /2/tweets once. Returns ``(ok, payload)``.

    Writes are never retried (a dropped 201 plus a retry would double-post).
    The caller is responsible for HITL on the agent path; the Web studio
    treats the operator click as the approval, matching ``book_x_post``.
    """
    refused = await _tool_switched_off("x_post")
    if refused is not None:
        return False, {"posted": False, "outcome": "not_sent", **refused}
    from kazma_core.x_api.publication_service import publish

    meta = dict(metadata or {})
    if quote_tweet_id:
        meta["quote_tweet_id"] = str(quote_tweet_id).strip()
    return await publish(text=text, reply_to_id=reply_to_id, idempotency_key=idempotency_key, origin=origin, metadata=meta)


async def delete_x_post(*, tweet_id: str) -> tuple[bool, dict[str, Any]]:
    """DELETE /2/tweets/:id once. Returns ``(ok, payload)``.

    Same no-retry contract as publish. Web Studio treats the operator click
    as approval; the chat tool stays always-HITL outside this function.
    """
    refused = await _tool_switched_off("x_delete_post")
    if refused is not None:
        return False, {"deleted": False, "outcome": "not_sent", **refused}
    from kazma_core.x_api.publication_service import delete

    return await delete(tweet_id=tweet_id)


async def _tool_switched_off(tool: str) -> dict[str, Any] | None:
    """The refusal of a post or a delete whose tool is switched off for the
    person bound now (Spaces S2-01): every way to it -- the tool, X Studio,
    the reply bot's approve and delete, the chat apps' /x -- passes here.
    None when it may go. Off the loop (the identity store)."""
    import asyncio

    from kazma_core.spaces.features import tool_door_refusal
    from kazma_core.spaces.identity import IdentityUnavailable

    try:
        refused = await asyncio.to_thread(tool_door_refusal, tool)
    except IdentityUnavailable:
        return {"error": "Accounts cannot be read right now; nothing was sent.", "code": "identity_unavailable"}
    return {"error": refused, "code": "tool_off"} if refused else None
