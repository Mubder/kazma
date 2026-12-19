"""The single X network-write service, with durable ownership and repairable views."""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import re
import time
import uuid
from dataclasses import replace
from typing import Any

from kazma_core.x_api.account_binding import credential_revision, record_account
from kazma_core.x_api.client import XApiError, XWriteHeld
from kazma_core.x_api.config import XConfig
from kazma_core.x_api.governance import REASONS, audience_changed, record_hold, source_notice, unreadable_errors
from kazma_core.x_api.ownership import x_tenant_id
from kazma_core.x_api.publication_store import (
    ENDED_STATES,
    PublicationConflictError,
    PublicationPolicyError,
    get_publication_store,
)

logger = logging.getLogger(__name__)

#: A scheduled post that provably never left (connect refused or timed out)
#: is tried again after this long, up to this many attempts in all.
_NOT_SENT_RETRY_S = 60.0
_NOT_SENT_ATTEMPTS = 3

#: Finished, unpublished operations, delivered notices and done projections
#: older than this are pruned, at most once an hour (SCH-E13).
_RETENTION_DAYS = 90
_last_retention = 0.0
_last_history_pass = 0.0


def _retain() -> dict[str, int]:
    """Retention for the publication store; blocking, at most hourly."""
    global _last_retention
    now = time.time()
    if now - _last_retention < 3600:
        return {}
    _last_retention = now
    try:
        pruned = get_publication_store().prune_terminal(older_than_days=_RETENTION_DAYS, now=now)
    except Exception:  # noqa: BLE001 — retention never stops the fire cycle
        logger.warning("[x-publication] retention failed", exc_info=True)
        return {}
    if any(pruned.values()):
        logger.info("[x-publication] pruned %s", pruned)
    return pruned


def operation_inventory(*, limit: int = 50, state: str = "", query: str = "", cursor: str = "") -> dict[str, Any]:
    """Read-only diagnostic contract; do not expose lease tokens or credential digests."""
    store, tenant = get_publication_store(), x_tenant_id()
    keys = ("id", "account_id", "kind", "origin", "origin_ref", "state", "version", "text", "reply_to_id",
            "due_at", "created_at", "updated_at", "published_at", "tweet_id", "attempts", "outcome", "reason")
    page = store.operation_page(tenant_id=tenant, limit=limit, state=state, query=query, cursor=cursor)
    rows = [{key: row[key] for key in keys} for row in page.pop("rows")]
    return {**page, "operations": rows, "publication": store.summary(tenant_id=tenant)}


def queue_inventory(*, limit: int = 50, cursor: str = "", include_finished: bool = False) -> dict[str, Any]:
    """The Studio renders operation truth, even if legacy projections are stale."""
    page = get_publication_store().queue_page(tenant_id=x_tenant_id(), limit=limit, cursor=cursor, include_finished=include_finished)
    cfg = _config()
    keys = ("id", "version", "account_id", "state", "text", "reply_to_id", "due_at", "created_at", "tweet_id", "attempts", "outcome", "reason")
    items = []
    for row in page.pop("rows"):
        bound = row["account_id"] == cfg.account_id and row["credential_revision"] == credential_revision(cfg.credentials)
        # Everyone in a shared space reads this queue. A plan is its author's
        # (their composer report has it): its objective and cost stay out.
        plan = json.loads(row["metadata"]).get("campaign")
        items.append({**{key: row[key] for key in keys},
                      "campaign": {"occasion": plan.get("occasion", "")} if plan else None,
                      "kind": row["kind"], "quote_tweet_id": _quote_from_row(row), "media_ids": _media_ids(row),
                      "can_reschedule": bound and cfg.can_post() and row["state"] in ("scheduled", "deferred", "awaiting_approval"),
                      "can_cancel": row["state"] in ("scheduled", "deferred", "awaiting_approval"),
                      "needs_reconciliation": row["state"] in ("sending", "outcome_unknown")})
    return {**page, "items": items}


def update_schedule(ident: str, *, expected_version: int, action: str, due_at: float | None = None) -> bool:
    """An attended action binds the operation revision the operator reviewed."""
    store, tenant, cfg = get_publication_store(), x_tenant_id(), _config()
    row = store.get(ident, tenant_id=tenant)
    if row is None or row["origin"] != "schedule":
        return False
    if action == "cancel":
        changed = store.cancel(ident, tenant_id=tenant, expected_version=expected_version)
    elif action == "reschedule":
        from kazma_core.x_api.governance import Action, hold_reason

        if (not cfg.can_post() or not cfg.account_id or cfg.account_id != row["account_id"]
                or credential_revision(cfg.credentials) != row["credential_revision"]):
            raise PublicationPolicyError(record_hold(REASONS["identity_changed"], "reschedule", ident))
        if due_at is None:
            raise ValueError("A future publication time is required.")
        from kazma_core.x_api.references import attended_review_hold

        metadata = json.loads(row["metadata"])
        sources = metadata.get("source_review")
        stale = attended_review_hold(sources, due_at=due_at) if sources else ""
        if stale:
            raise PublicationPolicyError(record_hold(stale, "reschedule", ident))
        if audience_changed(metadata, cfg.audience):
            raise PublicationPolicyError(record_hold(REASONS["audience"], "reschedule", ident))
        if _media_ids(row):
            from kazma_core.x_api.media_receipts import attachment_hold

            expired = attachment_hold(_media_ids(row), due_at=due_at)
            if expired:
                raise PublicationPolicyError(record_hold(expired, "reschedule", ident))
        hold = hold_reason(Action(scheduled=True, booking=True, reviewed_at=time.time(), due_at=due_at),
                           stage="reschedule", operation_id=ident)
        if hold:
            raise PublicationPolicyError(hold)
        try:
            changed = store.reschedule(ident, tenant_id=tenant, expected_version=expected_version, due_at=due_at,
                                       max_day=cfg.max_posts_per_day, max_month=cfg.max_posts_per_month,
                                       source_review=sources)
        except PublicationPolicyError:
            record_hold(REASONS["reservation"], "reschedule", ident)
            raise
    else:
        raise ValueError("Unsupported queue action.")
    if changed:
        _project_pending()
    return changed


def _told_of_sources(row: dict[str, Any] | None) -> dict[str, Any]:
    """``{"notice": {"en", "ar"}}`` when the person who sent, booked or moved
    this post is to be told its sources' age, or that their version was never
    recorded; empty otherwise."""
    metadata = json.loads(row["metadata"]) if row else {}
    said = source_notice((metadata.get("source_review") or {}).get("told"))
    return {"notice": said} if said else {}


def schedule_notice(ident: str) -> dict[str, Any]:
    """:func:`_told_of_sources` for a stored booking."""
    return _told_of_sources(get_publication_store().get(ident, tenant_id=x_tenant_id()))


def _config() -> XConfig:
    from kazma_core.x_api.config import get_x_config

    return get_x_config()


def _client(cfg: XConfig) -> Any:
    from kazma_core.x_api.client import XClient

    return XClient(cfg.credentials)


def _limits(cfg: XConfig) -> dict[str, int]:
    return {"max_day": cfg.max_posts_per_day, "max_month": cfg.max_posts_per_month,
            "duplicate_days": cfg.duplicate_window_days}


def _reply_limits() -> dict[str, int]:
    from kazma_core.x_api.stance import get_reply_config

    cfg = get_reply_config()
    return {"daily": cfg.max_replies_per_day, "target": cfg.max_replies_per_target_per_day,
            "cooldown": cfg.cooldown_per_thread_s}


def _backfill(cfg: XConfig) -> None:
    """Idempotent known-receipt import, before quota authority is used."""
    from kazma_core.x_api.ledger import get_ledger

    get_publication_store().import_history(get_ledger().publication_history(), tenant_id=x_tenant_id(),
                                          account_id=cfg.account_id, credential_revision=credential_revision(cfg.credentials))
    from kazma_core.x_api.reply_store import get_reply_store

    get_publication_store().import_reply_history(get_reply_store().publication_history(), tenant_id=x_tenant_id(), account_id=cfg.account_id)
    _migrate_legacy_schedule(cfg)


def _migrate_legacy_schedule(cfg: XConfig) -> None:
    from kazma_core.x_api.schedule import get_x_scheduled_store

    legacy = get_x_scheduled_store()
    rows = legacy.fence_legacy(tenant_id=x_tenant_id())
    if cfg.account_id:
        store = get_publication_store()
        for post in rows:
            store.import_legacy_schedule(post, account_id=cfg.account_id, credential_revision=credential_revision(cfg.credentials))
        if rows:
            _project_pending()


async def _verified_config(cfg: XConfig) -> XConfig:
    if cfg.account_id:
        return cfg
    # An attended immediate post may verify the currently supplied account.
    # A queued operation is never redirected this way: dispatch compares its binding.
    me = await _client(cfg).verify_credentials()
    ident = await asyncio.to_thread(record_account, cfg.credentials, me)
    return replace(cfg, account_id=ident)


def _reserve(cfg: XConfig, *, text: str, reply_to_id: str, due_at: float,
             idempotency_key: str, origin: str, origin_ref: str = "", kind: str = "post",
             metadata: dict[str, Any] | None = None, attended: bool = False) -> dict[str, Any]:
    """Check one post and write it down. *attended*: a person is asking for it
    now, and is told the age of its sources instead of being stopped by it."""
    from kazma_core.x_api.governance import Action, hold_reason

    metadata = dict(metadata or {})
    metadata.pop("source_review", None)
    if metadata.get("expected_audience") == "unknown":
        # Nobody reviewed an audience: bound, it held the booking for good
        # once the account was verified.
        del metadata["expected_audience"]
    if metadata.get("proposal_id"):
        from kazma_core.x_api.references import (
            ReferenceUnreadable,
            attended_review_hold,
            proposal_sources,
            source_review_hold,
        )

        try:
            basis = proposal_sources(metadata["proposal_id"], text)
        except ReferenceUnreadable as exc:
            record_hold(REASONS["source_access"], "reserve")
            raise PublicationPolicyError(str(exc)) from exc
        if basis:
            stale = (attended_review_hold if attended else source_review_hold)(basis, due_at=due_at)
            if stale:
                raise PublicationPolicyError(record_hold(stale, "reserve"))
            metadata["source_review"] = basis
    if origin == "reply" and not metadata.get("summon_id"):
        record_hold(REASONS["claim"], "reply")
        raise PublicationPolicyError("A reply requires a stored summon.")
    if metadata.get("summon_id"):
        from kazma_core.x_api.reply import reply_target_id
        from kazma_core.x_api.reply_store import get_reply_store
        from kazma_core.x_api.stance import get_reply_config

        replies = get_reply_store()
        rec = replies.get(metadata["summon_id"])
        if (rec is None or rec.status != "sending" or rec.draft_text != text
                or reply_target_id(rec.summon_id, rec.parent_id) != reply_to_id):
            record_hold(REASONS["claim"], "reply")
            raise PublicationPolicyError("Reply publication must bind a currently claimed stored draft.")
        from kazma_core.x_api.approval import binding_hold

        hold = binding_hold(rec.decision.get("approval_basis"))
        if hold:
            raise PublicationPolicyError(record_hold(hold, "reply"))
        from kazma_core.x_api.consent import dispatch_hold
        from kazma_core.x_api.shadow import shadow_transport_blocked

        # Authority comes from the atomic claim's snapshot, never caller metadata.
        metadata.pop("approval_actor", None)
        metadata.pop("approval_revision", None)
        metadata.pop("owner_override", None)
        history = replies.history(rec.summon_id, limit=1)
        if history and history[0]["event"] == "approved" and not shadow_transport_blocked():
            before = history[0]["record"]
            if (before["revision"] + 1 == rec.revision and before["attempt_no"] == rec.attempt_no
                    and before["draft_text"] == text and before.get("decision_actor")):
                metadata.update(approval_actor=before["decision_actor"], approval_revision=before["revision"])
        hold = dispatch_hold(rec, automatic=not metadata.get("approval_actor"))
        if hold:
            raise PublicationPolicyError(record_hold(hold, "reply"))
        from kazma_core.x_api.owner_override import active_override

        # Under the owner's override the cap counts the person who asked, and
        # one person's reply pauses nobody else in the thread.
        override = active_override() is not None
        metadata.update(reply_target=rec.summoner if override else rec.target_handle,
                        reply_conversation="" if override else rec.parent_id,
                        operator_summon=get_reply_config().is_trusted_summoner(rec.summoner))
        # Released by the owner's override, as the stored row says: the hold it waived.
        released = rec.decision.get("owner_override")
        if isinstance(released, dict) and released.get("waived") and not metadata.get("approval_actor"):
            metadata["owner_override"] = str(released["waived"])
    held = hold_reason(Action(automatic_reply=origin == "reply" and not metadata.get("approval_actor"),
                              scheduled=origin == "schedule", booking=True, reviewed_at=time.time(), due_at=due_at),
                       stage="reserve")
    if held:
        raise PublicationPolicyError(held)
    _backfill(cfg)
    try:
        return get_publication_store().reserve(tenant_id=x_tenant_id(), account_id=cfg.account_id,
            credential_revision=credential_revision(cfg.credentials), idempotency_key=idempotency_key,
            text=text, reply_to_id=reply_to_id, due_at=due_at, origin=origin, origin_ref=origin_ref,
            kind=kind, metadata=metadata, reply_limits=_reply_limits() if metadata.get("summon_id") else {}, **_limits(cfg))
    except (PublicationConflictError, PublicationPolicyError):
        record_hold(REASONS["reservation"], "reserve")
        raise


def _reserve_again(cfg: XConfig, *, idempotency_key: str, **post: Any) -> dict[str, Any]:
    """Reserve under the key, or under its next revision (``<key>:r<n>``) while
    the operation it names has ended (:data:`ENDED_STATES`).

    For a key that names a draft or a target and not one request: a person
    asking again after a refusal or a cancellation means a new post. One still
    booked, being sent, published or unknown is answered as it stands
    (``_replayed``), and so is the last of too many ended ones.
    """
    key, row = idempotency_key, {}
    for revision in range(2, 12):
        row = _reserve(cfg, idempotency_key=key, **post)
        if not row.get("_replayed") or row["state"] not in ENDED_STATES:
            break
        key = f"{idempotency_key}:r{revision}"
    return row


def _project_pending() -> dict[str, Any]:
    """Replay views only; projection repair never sends to X."""
    from kazma_core.agent.artifacts import get_artifact_store
    from kazma_core.x_api.ledger import get_ledger
    from kazma_core.x_api.reply_store import get_reply_store
    from kazma_core.x_api.schedule import get_x_scheduled_store

    store, tenant = get_publication_store(), x_tenant_id()
    repaired, failures = 0, []
    for entry in store.outbox(tenant_id=tenant):
        row = store.get(entry["operation_id"], tenant_id=tenant)
        if row is None:
            continue
        metadata = json.loads(row["metadata"])
        try:
            if row["origin"] == "schedule":
                get_x_scheduled_store().project_operation(row)
            if row["state"] == "published":
                if row["kind"] == "delete":
                    get_ledger().mark_deleted(row["tweet_id"])
                elif row["kind"] == "post":
                    get_ledger().record(tweet_id=row["tweet_id"], text=row["text"], handle=metadata.get("handle", ""))
                if metadata.get("summon_id"):
                    get_reply_store().mark_posted(metadata["summon_id"], tweet_id=row["tweet_id"], draft=row["text"])
            if metadata.get("proposal_id") and (row["state"] == "published" or row["origin"] == "schedule"):
                get_artifact_store().proposal_posted(metadata["proposal_id"], tenant_id=tenant,
                    via="x_studio_schedule" if row["origin"] == "schedule" else "x_studio_post",
                    used_ref=row["tweet_id"] or row["id"])
            if store.finish_projection(entry["id"], tenant_id=tenant, expected_version=row["version"]):
                repaired += 1
        except Exception:
            logger.exception("[x-publication] projection needs repair for %s", row["id"])
            store.finish_projection(entry["id"], tenant_id=tenant, expected_version=row["version"], error="Projection failed; see server log.")
            failures.append(row["id"])
    return {"repaired": repaired, "failed": failures}


def _reconcile_receipts() -> int:
    """Only exact operation-correlated successful API responses prove acceptance."""
    from datetime import datetime

    from kazma_core.x_api.audit import get_x_audit

    store, tenant = get_publication_store(), x_tenant_id()
    repaired = 0
    for state in ("sending", "outcome_unknown"):
        for row in store.list_operations(tenant_id=tenant, state=state, limit=500):
            for receipt in get_x_audit().query(operation_id=row["id"], status="success", limit=10):
                try:
                    response = json.loads(receipt["response_body"] or "{}")
                    data = response.get("data", response)
                    if row["kind"] == "delete":
                        valid = (receipt["method"] == "DELETE" and receipt["endpoint"] == "/2/tweets/" + row["reply_to_id"]
                                 and isinstance(data, dict) and data.get("deleted") is True)
                        tweet_id = row["reply_to_id"]
                    elif row["kind"] == "repost":
                        request = json.loads(receipt["request_body"] or "{}")
                        tweet_id = row["reply_to_id"]
                        valid = (receipt["method"] == "POST"
                                 and receipt["endpoint"] == f"/2/users/{row['account_id']}/retweets"
                                 and request == {"tweet_id": tweet_id} and isinstance(data, dict)
                                 and data.get("retweeted") is True)
                    else:
                        request = json.loads(receipt["request_body"] or "{}")
                        expected: dict[str, Any] = {"text": row["text"]}
                        if row["reply_to_id"]:
                            expected["reply"] = {"in_reply_to_tweet_id": row["reply_to_id"]}
                        if quote := _quote_from_row(row):
                            expected["quote_tweet_id"] = quote
                        if media := _media_ids(row):
                            expected["media"] = {"media_ids": media}
                        valid = receipt["method"] == "POST" and receipt["endpoint"] == "/2/tweets" and request == expected
                        tweet_id = str(data.get("id") or "") if isinstance(data, dict) else ""
                    if valid and tweet_id.isascii() and tweet_id.isdigit() and receipt["http_status"] in (200, 201):
                        repaired += int(store.confirm_receipt(row["id"], tenant_id=tenant, expected_version=row["version"],
                            tweet_id=tweet_id, receipt_id=receipt["id"], confirmed_at=datetime.fromisoformat(receipt["ts"]).timestamp()))
                        break
                except (ValueError, TypeError, AttributeError):
                    continue
    return repaired


#: The window of the account's posts a check reads around an unknown post's
#: request: X stamps a post when it is made, after the request left.
_CHECK_BEFORE_S = 120.0
_CHECK_AFTER_S = 900.0
#: X shows the account's latest posts a few seconds late, so a check waits
#: this long after the request.
_CHECK_SETTLE_S = 60.0
_SNOWFLAKE_EPOCH_MS = 1288834974657


#: The link X puts after the words of a post that carries a photo, a GIF or
#: a video, and where it leads when X says so.
_TRAILING_LINK = re.compile(r"(?:^|\s)(https://t\.co/[A-Za-z0-9]{1,40})\s*$")
_MEDIA_PAGE = re.compile(r"https://(?:www\.)?(?:x|twitter)\.com/[^/\s]+/status/[0-9]+/(?:photo|video)/[0-9]+$")


def _post_text(post: dict[str, Any], *, media_link: bool = True) -> str:
    """A post's text as it was written: the long-form text when there is
    one, every t.co link back to the address written, entities unescaped,
    whitespace runs as one space. ``media_link=False`` leaves out the one link
    X appended for the media; a link known to lead anywhere else is the
    writer's own, and stays."""
    import html

    note = post.get("note_tweet") if isinstance(post.get("note_tweet"), dict) else {}
    source = note if note.get("text") else post
    text = str(source.get("text") or "")
    urls = [url for url in ((source.get("entities") or {}).get("urls") or [])
            if isinstance(url, dict) and url.get("url") and url.get("expanded_url")]
    last = None if media_link else _TRAILING_LINK.search(text)
    if last and all(url.get("media_key") or _MEDIA_PAGE.match(str(url["expanded_url"]))
                    for url in urls if url["url"] == last.group(1)):
        text = text[:last.start()]
    for url in urls:
        text = text.replace(str(url["url"]), str(url["expanded_url"]))
    return " ".join(html.unescape(text).split())


def _same_post(post: dict[str, Any], row: dict[str, Any]) -> bool:
    """Filter candidates for human review. Similarity never proves delivery."""
    refs = post.get("referenced_tweets", [])
    if not isinstance(refs, list) or any(not isinstance(ref, dict) for ref in refs):
        return False
    observed = [(str(ref.get("type")), str(ref.get("id"))) for ref in refs]
    if row["kind"] == "repost":
        return observed == [("retweeted", row["reply_to_id"])]
    expected = []
    if row["reply_to_id"]:
        expected.append(("replied_to", row["reply_to_id"]))
    if quote := _quote_from_row(row):
        expected.append(("quoted", quote))
    if sorted(observed) != sorted(expected):
        return False
    attachments = post.get("attachments", {})
    if not isinstance(attachments, dict) or attachments.get("poll_ids"):
        return False
    keys = attachments.get("media_keys", [])
    if not isinstance(keys, list) or [str(key).split("_")[-1] for key in keys] != _media_ids(row):
        return False
    want = " ".join(str(row["text"]).split())
    # X shows a post with media with one more link after its words.
    shown = [_post_text(post), *([_post_text(post, media_link=False)] if _media_ids(row) else [])]
    if row["reply_to_id"]:
        shown += [re.sub(r"^(?:@\w+\s+)+", "", text) for text in shown]
    return want in shown


def _post_time(tweet_id: str) -> float:
    """When X made a post, from its id."""
    return ((int(tweet_id) >> 22) + _SNOWFLAKE_EPOCH_MS) / 1000.0


def _utc(epoch: float) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _deleted_nearby(store: Any, tenant: str, row: dict[str, Any], start: float, end: float) -> str:
    """A post of this account made in the window that Kazma deleted: the
    likely answer when the post is gone, said as a likelihood (its text is
    not on X to compare)."""
    for state in ("published", "outcome_unknown"):
        for other in store.list_operations(tenant_id=tenant, state=state, limit=500):
            target = str(other["reply_to_id"] or "")
            if (other["kind"] == "delete" and other["account_id"] == row["account_id"]
                    and target.isdigit() and start <= _post_time(target) <= end):
                done = "deleted" if state == "published" else "asked X to delete"
                lag = _post_time(target) - float(row["sent_at"] or row["created_at"])
                return (f" Kazma {done} post {target}, made {lag:.0f} s after this request: "
                        "most likely this one.")
    return ""


async def check_on_x(ident: str, *, expected_version: int | None = None, candidate_id: str = "") -> dict[str, Any]:
    """Check a delete by ID. Link a timeline candidate only after fresh review."""
    tenant = await asyncio.to_thread(x_tenant_id)
    store = await asyncio.to_thread(get_publication_store)
    row = await asyncio.to_thread(store.get, ident, tenant_id=tenant)
    if row is None:
        return {"ok": False, "code": "not_found", "error": "No such X operation."}
    if row["state"] != "outcome_unknown":
        return {"ok": False, "code": "not_unknown", "state": row["state"],
                "error": "This operation's outcome is already known."}
    if expected_version is not None and int(row["version"]) != int(expected_version):
        return {"ok": False, "code": "conflict", "error": "The operation changed. Refresh and check again."}
    sent = float(row["sent_at"] or row["created_at"])
    if time.time() - sent < _CHECK_SETTLE_S:
        return {"ok": False, "code": "too_soon", "error": "X shows new posts a little late. Check again in a minute."}
    cfg = await asyncio.to_thread(_config)
    if not cfg.account_id or cfg.account_id != row["account_id"]:
        return {"ok": False, "code": "account_changed",
                "error": "Kazma is connected to another X account now. Check this one on X itself."}
    client = _client(cfg)
    checked = _utc(time.time())
    try:
        if row["kind"] == "delete":
            target = str(row["reply_to_id"])
            found = await client.lookup_post(target) is None
            tweet_id, at = target, None
            reason = (f"Checked on X {checked}: the post is gone." if found else
                      f"Checked on X {checked}: the post is still there; the delete did not take effect. Delete it again.")
        else:
            start, end = sent - _CHECK_BEFORE_S, sent + _CHECK_AFTER_S
            posts = await client.own_posts(cfg.account_id, start=start, end=end)
            matches = [post for post in posts if _same_post(post, row)]
            if len(matches) > 1:
                return {"ok": False, "code": "ambiguous",
                        "error": f"X shows {len(matches)} posts with this text then. Check on X which one is this."}
            match_id = str(matches[0].get("id") or "") if matches else ""
            if not (match_id.isascii() and match_id.isdigit() and len(match_id) <= 20
                    and start <= _post_time(match_id) <= end):
                hint = await asyncio.to_thread(_deleted_nearby, store, tenant, row, start, end)
                return {"ok": False, "code": "inconclusive", "retry_allowed": False,
                        "error": "No reliable match. Delivery remains unknown. Do not resend." + hint}
            if not candidate_id:
                return {"ok": True, "code": "review_match", "candidate_id": match_id,
                        "version": row["version"], "outcome": "unknown", "retry_allowed": False}
            if candidate_id != match_id or expected_version is None:
                return {"ok": False, "code": "conflict", "error": "The candidate changed. Review it again."}
            found, at = True, _post_time(match_id)
            tweet_id = row["reply_to_id"] if row["kind"] == "repost" else match_id
            reason = f"Operator linked X post {match_id} after review at {checked}."
    except XApiError as exc:
        return {"ok": False, "code": "x_error", "error": f"X did not answer the check: {exc}"}
    settled = await asyncio.to_thread(store.settle_checked, ident, tenant_id=tenant, expected_version=int(row["version"]),
                                      found=found, tweet_id=tweet_id, at=at, reason=reason)
    if not settled:
        return {"ok": False, "code": "conflict", "error": "The operation changed while it was checked. Refresh."}
    logger.info("[x-publication] checked %s on X: %s", ident, "found" if found else "not found")
    repair = await asyncio.to_thread(_project_pending)
    _, result = _result(await asyncio.to_thread(store.get, ident, tenant_id=tenant), repair_needed=bool(repair["failed"]))
    return {**result, "ok": True, "found": found, "reason": reason}


def _quote_id(metadata: dict[str, Any]) -> str:
    """A numeric quote id, or empty when the row is not a quote."""
    quote = str(metadata.get("quote_tweet_id") or "").strip()
    if quote.isascii() and quote.isdigit():
        return quote
    return ""


def _quote_problem(metadata: dict[str, Any], reply_to_id: str) -> str:
    """Why this quote must not be sent, or empty when it may."""
    raw = metadata.get("quote_tweet_id")
    if raw in (None, ""):
        return ""
    quote = str(raw).strip()
    if not quote.isascii() or not quote.isdigit():
        return "quote_tweet_id must be a numeric X identifier."
    if quote == str(reply_to_id or "").strip():
        return "Choose quote or reply for that post."
    return ""


def _media_hold(metadata: dict[str, Any], *, due_at: float = 0) -> str:
    """Media ids are not sent until a capability check allows them."""
    ids = metadata.get("media_ids")
    if not isinstance(ids, list) or not any(str(item).strip() for item in ids):
        return ""
    from kazma_core.x_api.media_receipts import attachment_hold

    return record_hold(attachment_hold(ids, due_at=due_at), "attachment")


def _quote_from_row(row: dict[str, Any]) -> str:
    meta = row.get("metadata")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            meta = {}
    if not isinstance(meta, dict):
        return ""
    return _quote_id(meta)


async def _send(client: Any, row: dict[str, Any]) -> str:
    if row["origin"] == "thread":
        from kazma_core.x_api.threads import thread_dispatch_allowed

        if not await asyncio.to_thread(thread_dispatch_allowed, row):
            raise XApiError("Thread revision or ordered execution permission changed; review before sending.", outcome="not_sent")
    from kazma_core.x_api.operation_context import operation_scope
    from kazma_core.x_api.shadow import record_shadow_intent, shadow_transport_blocked

    if shadow_transport_blocked():
        record_shadow_intent(row)
        raise XApiError("Shadow preflight recorded; no X request sent.", outcome="not_sent")

    with operation_scope(row["id"]):
        if row["kind"] == "delete":
            await client.delete_tweet(row["reply_to_id"])
            return row["reply_to_id"]
        if row["kind"] == "repost":
            await client.repost_post(row["account_id"], row["reply_to_id"])
            return row["reply_to_id"]
        media = _media_ids(row)
        if media:
            held = await asyncio.to_thread(_media_hold, {"media_ids": media})
            if held:
                raise XWriteHeld(held)
        quote = _quote_from_row(row)
        extra: dict[str, Any] = {}
        if media:
            extra["media_ids"] = media
        if quote:
            extra["quote_tweet_id"] = quote
        if extra:
            tweet = await client.create_tweet(row["text"], reply_to_id=row["reply_to_id"], **extra)
        else:
            tweet = await client.create_tweet(row["text"], reply_to_id=row["reply_to_id"])
        return str(tweet.get("id") or "")


def _media_ids(row: dict[str, Any]) -> list[str]:
    """The media ids a post carries (x_upload_media's), from its row."""
    meta = row.get("metadata")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            meta = {}
    ids = (meta or {}).get("media_ids") if isinstance(meta, dict) else None
    return [str(i) for i in ids if str(i).isascii() and str(i).isdigit()][:4] if isinstance(ids, list) else []


def _result(row: dict[str, Any], *, repair_needed: bool = False) -> tuple[bool, dict[str, Any]]:
    success = row["state"] == "published"
    unknown = row["state"] in ("sending", "outcome_unknown")
    field = "deleted" if row["kind"] == "delete" else "posted"
    return success, {field: True if success else (None if unknown else False),
        "operation_id": row["id"], "state": row["state"], "version": row["version"],
        "outcome": "confirmed" if success else ("unknown" if unknown else row["outcome"] or "not_sent"),
        "retry_allowed": row["state"] == "failed_permanent" and row["outcome"] in ("rejected", "not_sent"),
        "tweet_id": row["tweet_id"], "url": f"https://x.com/i/web/status/{row['tweet_id']}" if row["tweet_id"] else "",
        "text": row["text"], "error": "" if success else row["reason"] or ("Publication already claimed; verify its outcome." if unknown else "Publication is held or not due."),
        "repair_needed": repair_needed}


async def _settled(store: Any, ident: str, tenant: str) -> tuple[bool, dict[str, Any]]:
    """Bring the views up to date, then answer with the operation as stored."""
    await asyncio.to_thread(_project_pending)
    return _result(await asyncio.to_thread(store.get, ident, tenant_id=tenant))


async def _hold_unclaimed(store: Any, ident: str, tenant: str, reason: str) -> tuple[bool, dict[str, Any]]:
    """Stop an operation nothing has claimed. A booking waits for review."""
    await asyncio.to_thread(store.hold, ident, tenant_id=tenant, reason=reason)
    return await _settled(store, ident, tenant)


async def _end_claim(store: Any, ident: str, tenant: str, owner: str, *, reason: str, outcome: str = "not_sent",
                     **how: Any) -> tuple[bool, dict[str, Any]]:
    """End this claim without a confirmed post: not sent, refused, or unknown."""
    await asyncio.to_thread(store.fail, ident, owner=owner, outcome=outcome, reason=reason, **how)
    return await _settled(store, ident, tenant)


async def _check_before_claim(store: Any, row: dict[str, Any], tenant: str, action: Any,
                              cfg: XConfig | None) -> XConfig | tuple[bool, dict[str, Any]]:
    """The controls, the booked time, the account, the schedule switch, then
    the posting policy. Answers the account to send as, or the result when one
    of them stopped the operation: nothing is claimed then."""
    from kazma_core.x_api.governance import hold_reason
    from kazma_core.x_api.policy import evaluate_delete, evaluate_post
    from kazma_core.x_api.schedule import x_schedule_enabled

    ident = row["id"]
    held = await asyncio.to_thread(hold_reason, action, stage="claim", operation_id=ident)
    if held:
        return await _hold_unclaimed(store, ident, tenant, held)
    if row["origin"] == "schedule" and time.time() - row["due_at"] > 300:
        reason = await asyncio.to_thread(record_hold, REASONS["missed_time"], "claim", ident)
        return await _hold_unclaimed(store, ident, tenant, reason)
    cfg = cfg or await asyncio.to_thread(_config)
    if not cfg.account_id or row["account_id"] != cfg.account_id or row["credential_revision"] != credential_revision(cfg.credentials):
        reason = await asyncio.to_thread(record_hold, REASONS["identity_changed"], "claim", ident)
        return await _hold_unclaimed(store, ident, tenant, reason)
    if row["origin"] == "schedule" and not x_schedule_enabled():
        reason = await asyncio.to_thread(record_hold, REASONS["schedule_off"], "claim", ident)
        return False, {"posted": False, "operation_id": ident, "outcome": "not_sent", "error": reason}
    policy = await asyncio.to_thread(evaluate_delete, cfg=cfg) if row["kind"] == "delete" else await asyncio.to_thread(
        evaluate_post, row["text"], cfg=cfg, reply_to_id=row["reply_to_id"], check_history=False)
    if not policy.allow:
        await asyncio.to_thread(record_hold, REASONS["post_policy"], "claim", ident)
        return await _hold_unclaimed(store, ident, tenant, policy.reason)
    return cfg


async def _reply_hold_before_send(row: dict[str, Any], *, automatic: bool) -> str:
    """Why the stored reply behind this claim may not be sent, or empty when it may."""
    from kazma_core.x_api.approval import binding_hold, evidence_binding_hold
    from kazma_core.x_api.reply_store import get_reply_store

    replies = await asyncio.to_thread(get_reply_store)
    rec = await asyncio.to_thread(replies.get, json.loads(row["metadata"])["summon_id"])
    hold = REASONS["claim"] if rec is None else await asyncio.to_thread(binding_hold, rec.decision.get("approval_basis"))
    if not hold:
        hold = await asyncio.to_thread(evidence_binding_hold, rec.decision, automatic=automatic)
    if not hold:
        from kazma_core.x_api.consent import dispatch_hold

        hold = await asyncio.to_thread(dispatch_hold, rec, automatic=automatic)
    return hold


async def _post_hold_before_send(store: Any, row: dict[str, Any], tenant: str, owner: str,
                                 live: XConfig) -> tuple[str, str]:
    """The posting policy and the caps, read again for a claimed post or repost:
    the category and the reason it may not be sent, both empty when it may."""
    from kazma_core.x_api.policy import evaluate_post

    ident = row["id"]
    policy_ok = True
    reason = REASONS["claim"]
    code = "claim"
    if row["kind"] == "post":
        live_policy = await asyncio.to_thread(
            evaluate_post, row["text"], cfg=live, reply_to_id=row["reply_to_id"], check_history=False)
        policy_ok = bool(live_policy.allow)
        if not live_policy.allow:
            code = "post_policy"
            reason = live_policy.reason
    try:
        caps_ok = await asyncio.to_thread(store.validate_claim_caps, ident, tenant_id=tenant, owner=owner,
                                         max_day=live.max_posts_per_day, max_month=live.max_posts_per_month,
                                         reply_limits=await asyncio.to_thread(_reply_limits) if json.loads(row["metadata"]).get("summon_id") else {})
    except PublicationPolicyError as exc:
        caps_ok = False
        code = "reservation"
        reason = str(exc)
    return ("", "") if policy_ok and caps_ok else (code, reason)


async def _check_before_send(store: Any, row: dict[str, Any], tenant: str, owner: str, action: Any,
                             cfg: XConfig) -> tuple[bool, dict[str, Any]] | None:
    """Everything read again on the owned claim, immediately before X is asked:
    the sources, the audience, the account, the reply, the policy and caps,
    then the controls last. Answers the result when the claim was ended here,
    and raises ``XWriteHeld`` for a hold the caller ends."""
    from kazma_core.x_api.governance import hold_reason

    ident = row["id"]
    # Re-read live posting policy after claim, immediately before dispatch.
    live = await asyncio.to_thread(_config)
    from kazma_core.x_api.references import source_review_hold

    metadata = json.loads(row["metadata"])
    stale = await asyncio.to_thread(source_review_hold, metadata.get("source_review"))
    if stale:
        raise XWriteHeld(await asyncio.to_thread(record_hold, stale, "dispatch", ident))
    if audience_changed(metadata, live.audience):
        raise XWriteHeld(await asyncio.to_thread(record_hold, REASONS["audience"], "dispatch", ident))
    if not live.can_post() or (live.account_id and live.account_id != cfg.account_id) or credential_revision(live.credentials) != credential_revision(cfg.credentials):
        reason = await asyncio.to_thread(record_hold, REASONS["identity_changed"], "dispatch", ident)
        return await _end_claim(store, ident, tenant, owner, reason=reason)
    if row["kind"] in ("post", "repost"):
        if row["kind"] == "post" and json.loads(row["metadata"]).get("summon_id"):
            hold = await _reply_hold_before_send(row, automatic=action.automatic_reply)
            if hold:
                await asyncio.to_thread(record_hold, hold, "reply", ident)
                return await _end_claim(store, ident, tenant, owner, reason=hold)
        code, reason = await _post_hold_before_send(store, row, tenant, owner, live)
        if code:
            await asyncio.to_thread(record_hold, REASONS[code], "dispatch", ident)
            return await _end_claim(store, ident, tenant, owner, reason=reason)
    held = await asyncio.to_thread(hold_reason, action, stage="dispatch", operation_id=ident)
    if held:
        raise XWriteHeld(held)
    return None


def _retry_at(exc: XApiError, row: dict[str, Any], attempts: int) -> float | None:
    """When a booked post X did not take is tried again, or None for never."""
    from kazma_core.x_api.scheduled_fire import _parse_retry_wait

    defer = time.time() + _parse_retry_wait(exc) if exc.status == 429 and row["origin"] == "schedule" and attempts < 8 else None
    if (defer is None and exc.outcome == "not_sent" and row["origin"] == "schedule"
            and attempts < _NOT_SENT_ATTEMPTS):
        # Provably unsent (the connection never opened): try again in a
        # minute, a bounded number of times, inside the missed-fire window.
        # It became failed_permanent at once (Scheduled audit SCH-E13).
        defer = time.time() + _NOT_SENT_RETRY_S
    return defer


async def _record_sent(store: Any, row: dict[str, Any], tenant: str, owner: str, tweet_id: str) -> tuple[bool, dict[str, Any]]:
    """Store X's confirmation of a send that has happened. Never sends."""
    ident = row["id"]
    try:
        confirmed = await asyncio.to_thread(store.confirm, ident, owner=owner, tweet_id=tweet_id)
    except Exception:
        logger.exception("[x-publication] X confirmed %s but operation %s needs durable-result repair", tweet_id, ident)
        confirmed = False
    if not confirmed:
        # No second send. Preserve the known result for the caller even when the
        # DB refused its confirmation; API audit can assist later reconciliation.
        field = "deleted" if row["kind"] == "delete" else "posted"
        return True, {field: True, "operation_id": ident, "tweet_id": tweet_id, "text": row["text"],
                      "url": f"https://x.com/i/web/status/{tweet_id}", "outcome": "confirmed", "repair_needed": True}
    repair = await asyncio.to_thread(_project_pending)
    return _result(await asyncio.to_thread(store.get, ident, tenant_id=tenant), repair_needed=bool(repair["failed"]))


async def _dispatch_operation(ident: str, *, cfg: XConfig | None = None) -> tuple[bool, dict[str, Any]]:
    """An operation identity and exact account binding precede every network write.

    The order is the safety: check, claim (stored as sending before any
    request), check again on the claim, send once, store the result. The
    steps below are functions so each can be read; none may move past another.
    """
    from kazma_core.x_api.governance import action_for

    tenant = await asyncio.to_thread(x_tenant_id)  # a settings read (audit 2026-10-26 AUD-111)
    store = await asyncio.to_thread(get_publication_store)
    row = await asyncio.to_thread(store.get, ident, tenant_id=tenant)
    if row is None:
        return False, {"posted": False, "outcome": "not_sent", "error": "Unknown publication operation."}
    if row["origin"] == "thread":
        from kazma_core.x_api.threads import thread_dispatch_allowed

        if not await asyncio.to_thread(thread_dispatch_allowed, row):
            return False, {"posted": False, "outcome": "not_sent", "error": "Use the reviewed whole-thread action to send this segment."}
    if row["state"] not in ("scheduled", "deferred"):
        repair = await asyncio.to_thread(_project_pending) if row["state"] == "published" else {}
        ok, result = _result(row, repair_needed=bool(repair.get("failed")))
        return ok, {**result, "replayed": True}
    action = action_for(row)
    checked = await _check_before_claim(store, row, tenant, action, cfg)
    if isinstance(checked, tuple):
        return checked
    cfg = checked
    owner = uuid.uuid4().hex
    try:
        claimed = await asyncio.to_thread(store.claim, ident, owner=owner, tenant_id=tenant, account_id=cfg.account_id,
            credential_revision=credential_revision(cfg.credentials), max_day=cfg.max_posts_per_day, max_month=cfg.max_posts_per_month,
            reply_limits=await asyncio.to_thread(_reply_limits) if json.loads(row["metadata"]).get("summon_id") else {})
    except PublicationPolicyError as exc:
        await asyncio.to_thread(record_hold, REASONS["reservation"], "claim", ident)
        return await _hold_unclaimed(store, ident, tenant, str(exc))
    if claimed is None:
        ok, result = _result(await asyncio.to_thread(store.get, ident, tenant_id=tenant))
        return ok, {**result, "replayed": True}
    client = _client(cfg)
    try:
        stopped = await _check_before_send(store, row, tenant, owner, action, cfg)
        if stopped is not None:
            return stopped
        tweet_id = await _send(client, row)
        if not tweet_id.isascii() or not tweet_id.isdigit():
            raise XApiError("X returned no valid confirmation identifier; verify on X before any resend.", outcome="unknown")
    except asyncio.CancelledError:
        await asyncio.shield(asyncio.to_thread(store.fail, ident, owner=owner, outcome="unknown", reason="Send interrupted; verify on X."))
        await asyncio.shield(asyncio.to_thread(_project_pending))
        raise
    except XWriteHeld as exc:
        return await _end_claim(store, ident, tenant, owner, reason=str(exc), review=action.scheduled)
    except XApiError as exc:
        return await _end_claim(store, ident, tenant, owner, reason=str(exc), outcome=exc.outcome,
                                defer_until=_retry_at(exc, row, claimed["attempts"]))
    except Exception:
        logger.exception("[x-publication] send outcome unknown for %s", ident)
        return await _end_claim(store, ident, tenant, owner, outcome="unknown",
                                reason="X request failed. Details are in the server log. Verify on X before any resend.")
    return await _record_sent(store, row, tenant, owner, tweet_id)


def _studio_review_problem(meta: dict[str, Any], cfg: XConfig, text: str) -> str:
    """Compare the displayed account and draft against the actual reservation inputs.

    Older API clients and chat tools have no Studio dialog. Never persist a
    second copy of its text in operation metadata.
    """
    review = meta.pop("studio_review", None)
    if meta.get("expected_audience") and meta["expected_audience"] != cfg.audience:
        return record_hold(REASONS["audience"], "review")
    if review is not None and review != (cfg.account_id, text):
        return record_hold(REASONS["review_changed"], "review")
    return ""


async def publish(*, text: str, reply_to_id: str = "", idempotency_key: str = "",
                  origin: str = "immediate", origin_ref: str = "", metadata: dict[str, Any] | None = None) -> tuple[bool, dict[str, Any]]:
    from kazma_core.x_api.policy import evaluate_post

    cfg = await asyncio.to_thread(_config)
    body = (text or "").strip()
    decision = await asyncio.to_thread(evaluate_post, body, cfg=cfg, reply_to_id=reply_to_id, check_history=False)
    if not decision.allow:
        await asyncio.to_thread(record_hold, REASONS["post_policy"], "review")
        return False, {"posted": False, "outcome": "not_sent", "error": decision.reason}
    meta = {"handle": cfg.handle, **(metadata or {})}
    problem = await asyncio.to_thread(_studio_review_problem, meta, cfg, body) or _quote_problem(meta, reply_to_id)
    if problem:
        return False, {"posted": False, "outcome": "not_sent", "error": problem}
    media_ids = meta.get("media_ids")
    if isinstance(media_ids, list) and any(str(item).strip() for item in media_ids):
        held = await asyncio.to_thread(_media_hold, meta)
        if held:
            return False, {"posted": False, "outcome": "not_sent", "error": held}
    quote = _quote_id(meta)
    if quote:
        meta["quote_tweet_id"] = quote
    # A saved draft's key names the draft, so a person posting it again after
    # X refused it, or after cancelling its booking, starts a new operation.
    # Any other key names one request and answers what became of it.
    reserve = _reserve_again if meta.get("proposal_id") else _reserve
    try:
        cfg = await _verified_config(cfg)
        # Everything but an automatic reply is a person's click or their
        # answer to an approval card (the tools always ask).
        row = await asyncio.to_thread(reserve, cfg, text=body, reply_to_id=reply_to_id, due_at=time.time(),
            idempotency_key=idempotency_key or uuid.uuid4().hex, origin=origin, origin_ref=origin_ref,
            metadata=meta, attended=origin != "reply")
    except (PublicationPolicyError, PublicationConflictError, XApiError, ValueError) as exc:
        return False, {"posted": False, "outcome": "not_sent", "error": str(exc)}
    ok, result = await _dispatch_operation(row["id"], cfg=cfg)
    return ok, {**result, **_told_of_sources(row)}


async def delete(*, tweet_id: str, idempotency_key: str = "") -> tuple[bool, dict[str, Any]]:
    from kazma_core.x_api.policy import evaluate_delete

    tid = (tweet_id or "").strip()
    if not tid.isascii() or not tid.isdigit():
        return False, {"deleted": False, "outcome": "not_sent", "error": "tweet_id must be a numeric X identifier."}
    cfg = await asyncio.to_thread(_config)
    decision = await asyncio.to_thread(evaluate_delete, cfg=cfg)  # settings (audit 2026-10-26 AUD-111)
    if not decision.allow:
        await asyncio.to_thread(record_hold, REASONS["identity_changed"], "review")
        return False, {"deleted": False, "outcome": "not_sent", "error": decision.reason}
    # A delete that ended unsent (refused, or checked on X and still there) is
    # asked again under a new key revision, as a booking is: the fixed key
    # replayed the ended one for good.
    reserve = _reserve if idempotency_key else _reserve_again
    try:
        cfg = await _verified_config(cfg)
        row = await asyncio.to_thread(reserve, cfg, text="", reply_to_id=tid, due_at=time.time(),
            idempotency_key=idempotency_key or "delete:" + tid, kind="delete", origin="delete")
    except (PublicationPolicyError, PublicationConflictError, XApiError, ValueError) as exc:
        return False, {"deleted": False, "outcome": "not_sent", "error": str(exc)}
    return await _dispatch_operation(row["id"], cfg=cfg)


_LIVE_SCHEDULE_STATES = frozenset({"scheduled", "deferred", "awaiting_approval"})


def schedule(*, text: str, fire_at: float, reply_to_id: str = "", idempotency_key: str = "",
             metadata: dict[str, Any] | None = None) -> tuple[bool, dict[str, Any]]:
    """Book a scheduled post. ``(ok, payload)``; ``ok`` only when it is scheduled.

    The payload always reports the STORED booking -- its time and state. A
    booking key is "proposal:<id>" from chat and the page, so booking the same
    draft again replayed the first operation whatever had become of it, and
    answered ``scheduled: True`` with the newly requested time over a
    cancelled row that would never fire (Scheduled audit SCH-E08). Now a key
    whose operation ended books a new revision (:func:`_reserve_again`); one
    still booked at another time is a conflict naming that time; one already
    published is a conflict.
    """
    from datetime import datetime

    from kazma_core.cron.scheduler import resolve_cron_zone
    from kazma_core.x_api.policy import evaluate_post
    from kazma_core.x_api.schedule import get_x_scheduled_store

    cfg = _config()
    import math

    if not math.isfinite(fire_at) or fire_at <= time.time():
        return False, {"error": "Choose a future, finite publication time."}
    body = (text or "").strip()
    decision = evaluate_post(body, cfg=cfg, reply_to_id=reply_to_id, check_history=False)
    if not decision.allow:
        record_hold(REASONS["post_policy"], "reserve")
        return False, {"error": decision.reason}
    meta = dict(metadata or {})
    problem = _studio_review_problem(meta, cfg, body) or _quote_problem(meta, reply_to_id) or _media_hold(meta, due_at=fire_at)
    if problem:
        return False, {"error": problem}
    quote = _quote_id(meta)
    if quote:
        meta["quote_tweet_id"] = quote
    metadata = meta
    if not cfg.account_id:
        return False, {"error": "Verify the connected account with Test in Settings → X before scheduling. Existing work remains held."}
    zone, zone_name = resolve_cron_zone()

    def _when(epoch: float) -> str:
        # The operator's zone, named in ``tz`` -- the server's own local zone
        # was used here (SCH-E13).
        return datetime.fromtimestamp(float(epoch), tz=zone).isoformat(timespec="seconds")

    try:
        row = _reserve_again(cfg, text=body, reply_to_id=reply_to_id, due_at=fire_at,
                             idempotency_key=idempotency_key or uuid.uuid4().hex, origin="schedule",
                             metadata=metadata, attended=True)
    except (PublicationPolicyError, PublicationConflictError) as exc:
        return False, {"error": ("An identical tweet is already scheduled or held. " if "Duplicate" in str(exc) else "") + str(exc)}
    if row.get("_replayed") and row["state"] in ENDED_STATES:
        return False, {"code": "booking_conflict", "error": "This draft was booked too many times."}
    # The same booking asked again is reported as it is; any other is a conflict.
    if row.get("_replayed") and not (row["state"] in _LIVE_SCHEDULE_STATES and abs(float(row["due_at"]) - fire_at) <= 1.0):
        return False, {
            "code": "booking_conflict",
            "error": (f"This draft is already booked ({row['state']}) for {_when(row['due_at'])} {zone_name}. "
                      "Reschedule or cancel that booking in X Studio instead of booking it again."
                      if row["state"] in _LIVE_SCHEDULE_STATES else
                      f"This draft's booking is {row['state']}; it cannot be booked again."),
            "operation_id": row["id"], "state": row["state"], "fire_at": _when(row["due_at"]),
            "tz": zone_name,
        }
    repair = _project_pending()
    legacy = get_x_scheduled_store().by_operation(row["id"], tenant_id=x_tenant_id())
    scheduled = row["state"] == "scheduled"
    payload = {"scheduled": scheduled, "id": legacy.id if legacy else None, "operation_id": row["id"],
               "version": row["version"], "state": row["state"], "text": body,
               "fire_at": _when(row["due_at"]), "tz": zone_name, "reply_to_id": reply_to_id,
               "repair_needed": bool(repair["failed"]), **_told_of_sources(row)}
    if not scheduled:
        payload["code"] = "booking_held"
        payload["error"] = f"The booking is {row['state']}: {row.get('reason') or 'review it in X Studio'}."
    return scheduled, payload


def schedule_repost(*, tweet_id: str, fire_at: float, idempotency_key: str = "",
                    metadata: dict[str, Any] | None = None) -> tuple[bool, dict[str, Any]]:
    """Book a repost for a future time. Approved once here; the fire sends it.

    Same caps as a post. The same post is not booked twice inside the
    duplicate window. An unknown send is not retried (the publication
    store's rule for every kind).
    """
    import math

    from kazma_core.x_api.schedule import x_schedule_enabled

    tid = str(tweet_id or "").strip()
    if not tid.isascii() or not tid.isdigit():
        return False, {"error": "tweet_id must be a numeric X identifier."}
    if not x_schedule_enabled():
        record_hold(REASONS["schedule_off"], "reserve")
        return False, {"error": "X post scheduling is disabled (KAZMA_X_SCHEDULE / KAZMA_X_POST)."}
    if not math.isfinite(fire_at) or fire_at <= time.time():
        return False, {"error": "Choose a future, finite publication time."}
    cfg = _config()
    if not cfg.account_id:
        return False, {"error": "Verify the connected account with Test in Settings → X before scheduling."}
    meta = dict(metadata or {})
    meta["repost_of"] = tid
    label = f"Repost of {tid}"
    try:
        row = _reserve_again(cfg, text=label, reply_to_id=tid, due_at=fire_at,
                             idempotency_key=idempotency_key or f"repost:{tid}:{int(fire_at)}",
                             origin="schedule", kind="repost", metadata=meta)
    except (PublicationPolicyError, PublicationConflictError) as exc:
        return False, {"error": str(exc)}
    from kazma_core.x_api.schedule import get_x_scheduled_store

    repair = _project_pending()
    legacy = get_x_scheduled_store().by_operation(row["id"], tenant_id=x_tenant_id())
    scheduled = row["state"] == "scheduled"
    payload = {"scheduled": scheduled, "id": legacy.id if legacy else None,
               "operation_id": row["id"], "state": row["state"],
               "tweet_id": tid, "fire_at": fire_at, "kind": "repost",
               "repair_needed": bool(repair["failed"])}
    if not scheduled:
        payload["error"] = f"The booking is {row['state']}."
    return scheduled, payload


def cancel_schedule(post_id: int) -> bool:
    """Tenant-scoped cancellation, with the operation claim as the authority."""
    from kazma_core.x_api.schedule import get_x_scheduled_store

    tenant = x_tenant_id()
    legacy = get_x_scheduled_store()
    post = legacy.get(post_id, tenant_id=tenant)
    if post is None:
        return False
    if not post.operation_id:
        return legacy.cancel(post_id, tenant_id=tenant)
    store = get_publication_store()
    row = store.get(post.operation_id, tenant_id=tenant)
    if row is None or not store.cancel(row["id"], tenant_id=tenant, expected_version=row["version"]):
        return False
    _project_pending()
    return True


async def fire_legacy_schedule(post: Any, cfg: XConfig) -> tuple[bool, dict[str, Any]]:
    """Legacy bookings have no verified account approval; migration holds them."""
    await asyncio.to_thread(_migrate_legacy_schedule, cfg)
    from kazma_core.x_api.schedule import get_x_scheduled_store

    current = await asyncio.to_thread(lambda: get_x_scheduled_store().get(post.id, tenant_id=post.tenant_id))
    if current and current.operation_id:
        row = await asyncio.to_thread(get_publication_store().get, current.operation_id, tenant_id=post.tenant_id)
        return _result(row)
    return False, {"outcome": "not_sent", "error": "Legacy account binding unavailable; verify the connected account and review this booking."}


#: Tenants whose X work does not run, each said once until its work runs
#: again; at most :data:`_SAID_NOT_RUN_MAX` (then said again: a log line).
_SAID_NOT_RUN: set[str] = set()
_SAID_NOT_RUN_MAX = 256

#: ``_work_scope``'s answer when whose work it is cannot be read for now.
_WAIT = object()

_NO_SPACE = "No space of this install holds this post; it was not sent."
_BOOKER_LEFT = ("The person who booked this post can no longer act in its space (taken out, deleted, "
                "or the space is being erased); it was not sent.")
_UNREADABLE = "Whose post this is cannot be read; it was not sent."


def _booker_of(row: dict[str, Any]) -> str:
    """The person who booked the post *row* (its metadata's ``booker``,
    Spaces S2-11), "" for a row booked before it was recorded."""
    try:
        metadata = json.loads(row.get("metadata") or "{}")
    except (TypeError, ValueError):
        return ""
    booker = metadata.get("booker") if isinstance(metadata, dict) else ""
    return booker if isinstance(booker, str) else ""


async def _work_scope(tenant: str, booker: str = "", *, tool: str = "") -> Any:
    """What X work of *tenant* (booked by *booker*) runs in (Spaces S1-17
    part b, S2-11), resolved off the loop (the identity store): a scope to
    call and enter; ``_WAIT`` when whose it is cannot be read for now (the
    database away, a locked file: ``identity_failure_passes``) or the person
    it is for no longer has X Studio, or is disabled -- it waits for a later
    pass, nothing held or failed, and goes once they have it again; else the
    reason it does not run (a tenant no space of the install holds, a booker
    who may no longer act in the space, an identity store that cannot be
    read), said once and kept as the held post's reason."""
    from kazma_core.spaces.features import FeatureOff, ToolOff
    from kazma_core.spaces.identity import AskerDisabled, AskerLeft, IdentityUnavailable
    from kazma_core.spaces.scope import NoSpaceBound
    from kazma_core.x_api.ownership import identity_failure_passes, x_work_scope

    try:
        scope = await asyncio.to_thread(functools.partial(x_work_scope, tenant, booker or None, tool=tool))
    except (FeatureOff, ToolOff) as off:
        said = f"{tenant} for {booker}"
        if said not in _SAID_NOT_RUN:
            if len(_SAID_NOT_RUN) >= _SAID_NOT_RUN_MAX:
                _SAID_NOT_RUN.clear()
            _SAID_NOT_RUN.add(said)
            logger.info("[x-publication] X work of %r waits: %s", tenant,
                        "the person who booked it is disabled" if isinstance(off.__cause__, AskerDisabled)
                        else "X Studio or its tool is off for the person it is for")
        return _WAIT
    except NoSpaceBound as refused:
        why = _BOOKER_LEFT if isinstance(refused.__cause__, AskerLeft) else _NO_SPACE
    except IdentityUnavailable as exc:
        if identity_failure_passes(exc):
            logger.info("[x-publication] X work of %r waits: whose it is cannot be read (%s)",
                        tenant, type(exc).__name__)
            return _WAIT
        why = _UNREADABLE
    else:
        _SAID_NOT_RUN.discard(tenant)  # it runs: said again if it stops again
        _SAID_NOT_RUN.discard(f"{tenant} for {booker}")
        return scope
    if tenant not in _SAID_NOT_RUN:
        if len(_SAID_NOT_RUN) >= _SAID_NOT_RUN_MAX:
            _SAID_NOT_RUN.clear()
        _SAID_NOT_RUN.add(tenant)
        logger.warning("[x-publication] X work of %r does not run: %s", tenant, why)
    return why


async def _retain_reply_history() -> None:
    """Run independently of the scheduling switch, in each Space's own scope."""
    global _last_history_pass
    from kazma_core.x_api.datasets import DatasetStore
    from kazma_core.x_api.reply_store import get_reply_store

    now = time.time()
    if now - _last_history_pass < 3600:
        return
    _last_history_pass = now
    try:
        replies = await asyncio.to_thread(get_reply_store)
        tenants = await asyncio.to_thread(replies.history_tenants)
    except unreadable_errors():
        logger.warning("Could not check X reply history retention", exc_info=True)
        return
    for tenant in tenants:
        try:
            if callable(scope := await _work_scope(tenant)):
                with scope():
                    removed = await asyncio.to_thread(replies.expire_history, now=now)
                    if removed:
                        logger.info("Expired %d closed X conversations", removed)
                    linked = await asyncio.to_thread(lambda: DatasetStore().expire_linked_cases())
                    if linked:
                        logger.info("Expired %d linked X evaluation cases", linked)
        except unreadable_errors():
            logger.warning("Could not expire X history in a Space", exc_info=True)


async def fire_due_operations() -> None:
    from kazma_core.x_api.notifications import drain_notifications
    from kazma_core.x_api.schedule import get_x_scheduled_store

    store = await asyncio.to_thread(get_publication_store)
    await asyncio.to_thread(store.recover)
    # Each tenant's work runs in that space's whole scope once Spaces is
    # enforced (x_work_scope): the tenant alone, as before, until then.
    for tenant in await asyncio.to_thread(store.unconfirmed_tenants):
        if callable(scope := await _work_scope(tenant)):
            with scope():
                await asyncio.to_thread(_reconcile_receipts)
    legacy = await asyncio.to_thread(get_x_scheduled_store)
    for tenant in await asyncio.to_thread(legacy.legacy_tenants):
        if callable(scope := await _work_scope(tenant)):
            with scope():
                cfg = await asyncio.to_thread(_config)
                await asyncio.to_thread(_migrate_legacy_schedule, cfg)
    for tenant in await asyncio.to_thread(store.repair_tenants):
        if callable(scope := await _work_scope(tenant)):
            with scope():
                await asyncio.to_thread(_project_pending)
    from kazma_core.x_api.schedule import x_schedule_enabled

    if not x_schedule_enabled():
        await drain_notifications()
        await _retain_reply_history()
        return
    due = await asyncio.to_thread(store.due)
    for row in due:
        # A booked post is x_schedule_post's work: switched off for the
        # person who booked it (Spaces S2-01), it waits like X Studio off.
        kind = row["kind"] if "kind" in row.keys() else ""
        tool = "x_schedule_repost" if kind == "repost" else "x_schedule_post"
        scope = await _work_scope(row["tenant_id"], _booker_of(row), tool=tool)
        if scope is _WAIT:
            continue  # due again at the next pass
        if not callable(scope):
            # Held for review, never sent as anyone.
            await asyncio.to_thread(store.hold, row["id"], tenant_id=row["tenant_id"], reason=scope)
            continue
        with scope():
            try:
                await _dispatch_operation(row["id"])
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — one bad row must not stop the rows after it
                # It aborted the whole cycle, so every later due post waited for
                # the next one -- or missed its window (Scheduled audit SCH-E13).
                # Hold it with a notice; a claimed one is recovered as unknown.
                logger.exception("[x-publication] dispatch of %s failed; holding it for review", row["id"])
                try:
                    await asyncio.to_thread(store.hold, row["id"], tenant_id=row["tenant_id"],
                                            reason="Kazma hit an error preparing this post; review it in X Studio.")
                    await asyncio.to_thread(_project_pending)
                except Exception:  # noqa: BLE001
                    logger.warning("[x-publication] could not hold %s", row["id"], exc_info=True)
    await drain_notifications()
    await asyncio.to_thread(_retain)
    await _retain_reply_history()
