"""What an irreversible X card shows, beyond an id.

A delete card used to be the tool name and a tweet id. On 2026-12-07 the
owner approved four of those and four published posts were deleted. The card
now names the post: its text (Kazma's own record, else one read), its
language, when it was posted, and that deleting a published post cannot be
undone. A scheduled post's cancel and an unrepost say what they undo. When
the text cannot be found, the card says so. It never shows a bare id alone.

The text is both languages in one block, the way the follow card is, so
every surface (web, Telegram, Discord, Slack) shows the same words. Built
off the event loop: the records are SQLite and the one read is the network.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["describe_x_card", "PUBLISHED_UNDO"]

PUBLISHED_UNDO = "a PUBLISHED post: deleting it cannot be undone"
_PUBLISHED_UNDO_AR = "منشور منشور: حذفه لا يمكن التراجع عنه"

_MISSING_EN = "The post's text is not in Kazma's records and could not be read."
_MISSING_AR = "نص المنشور غير موجود في سجلات Kazma ولم يُقرأ."

_IRREVERSIBLE_OPS = frozenset({"deletePosts", "unrepostPost"})

Reader = Callable[[str], dict[str, Any] | None]


def _when(epoch: Any) -> str:
    if epoch is None or epoch == "":
        return ""
    if isinstance(epoch, str) and not epoch.replace(".", "", 1).isdigit():
        text = epoch.replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(text).astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
        except ValueError:
            return ""
    try:
        return datetime.fromtimestamp(float(epoch), tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
    except (TypeError, ValueError, OSError):
        return ""


def _language(text: str) -> str:
    from kazma_core.language_lock import detect_user_language

    found = detect_user_language(text)
    return {"ar": "Arabic", "en": "English", "mixed": "Arabic and English"}.get(found, "unknown")


def _language_ar(text: str) -> str:
    from kazma_core.language_lock import detect_user_language

    found = detect_user_language(text)
    return {"ar": "العربية", "en": "الإنجليزية", "mixed": "العربية والإنجليزية"}.get(found, "غير معروفة")


def _act_kind(args: dict[str, Any]) -> str:
    """``delete`` or ``unrepost`` when this x_api_act call only names an id."""
    operation = str(args.get("operation") or "").strip()
    if operation == "unrepostPost":
        return "unrepost"
    if operation in _IRREVERSIBLE_OPS or (
        "DELETE" in operation.upper() and "/tweets/" in operation and "/retweets/" not in operation
    ):
        return "delete"
    return ""


def _tweet_id_of(tool: str, args: dict[str, Any]) -> str:
    if tool in ("x_delete_post", "x_schedule_repost"):
        return str(args.get("tweet_id") or "").strip()
    if tool != "x_api_act" or not _act_kind(args):
        return ""
    body = args.get("body") if isinstance(args.get("body"), dict) else {}
    path = args.get("path") if isinstance(args.get("path"), dict) else {}
    for key in ("source_tweet_id", "tweet_id", "id"):
        value = str(path.get(key) or body.get(key) or "").strip()
        if value.isdigit():
            return value
    return ""


def _local_post(tweet_id: str) -> dict[str, Any] | None:
    """Kazma's own record of a post: the ledger first, then a publication row."""
    if not tweet_id.isdigit():
        return None
    try:
        from kazma_core.x_api.ledger import get_ledger

        row = get_ledger().post_row(tweet_id)
    except (sqlite3.Error, OSError, RuntimeError):
        logger.debug("[x-card] ledger read failed", exc_info=True)
        row = None
    if row and str(row.get("text") or "").strip():
        return row
    try:
        from kazma_core.x_api.ownership import x_tenant_id
        from kazma_core.x_api.publication_store import get_publication_store

        found = get_publication_store().post_by_tweet(tweet_id, tenant_id=x_tenant_id())
    except (sqlite3.Error, OSError, RuntimeError):
        logger.debug("[x-card] publication read failed", exc_info=True)
        return row
    if not found:
        return row
    text = str(found.get("text") or "").strip()
    if not text:
        return row
    return {
        "text": text,
        "created_at": found.get("published_at") or found.get("created_at"),
        "source": "publication",
    }


def _default_read(tweet_id: str) -> dict[str, Any] | None:
    """One read of the post. None when X is not configured or does not answer.

    Called from a worker thread (the approval card is built off the loop).
    The read runs on the sync runner: ``asyncio.run`` is refused where a
    loop may already be running.
    """
    import httpx

    from kazma_core.eventloop import run_coroutine_sync
    from kazma_core.x_api.client import XApiError, XClient
    from kazma_core.x_api.config import get_x_config

    try:
        cfg = get_x_config()
        if not cfg.credentials.complete():
            return None
        post = run_coroutine_sync(
            XClient(cfg.credentials).lookup_post(tweet_id), name="x-card-read")
    except (
        XApiError, httpx.HTTPError, OSError, TimeoutError,
        sqlite3.Error, RuntimeError, ValueError,
    ):
        logger.debug("[x-card] post read failed", exc_info=True)
        return None
    if not isinstance(post, dict):
        return None
    text = str(post.get("text") or "").strip()
    if not text:
        return None
    return {"text": text, "created_at": post.get("created_at"), "source": "x"}


def _lines(
    heading_en: str, heading_ar: str, text: str, when: str, *,
    kind_en: str, kind_ar: str, ident: str = "",
) -> str:
    if text.strip():
        shown = text.strip()
        shown_ar = text.strip()
    elif ident:
        # Several cards with no text are otherwise identical. The id stays
        # on the sentence that says the text could not be read.
        shown = _MISSING_EN[:-1] + f" ({ident})."
        shown_ar = _MISSING_AR[:-1] + f" ({ident})."
    else:
        shown = _MISSING_EN
        shown_ar = _MISSING_AR
    posted = when or "unknown"
    posted_ar = when or "غير معروف"
    return "\n".join([
        heading_en,
        heading_ar,
        f"Text: {shown}",
        f"النص: {shown_ar}",
        f"Language: {_language(text) if text.strip() else 'unknown'}",
        f"اللغة: {_language_ar(text) if text.strip() else 'غير معروفة'}",
        f"{kind_en}: {posted}",
        f"{kind_ar}: {posted_ar}",
    ])


def describe_x_card(
    tool: str,
    args: Any,
    *,
    read_post: Reader | None = None,
    local_post: Callable[[str], dict[str, Any] | None] | None = None,
) -> str | None:
    """The card's words for an irreversible X call, or None when it is not one.

    ``read_post`` is the one read used when Kazma has no record. Tests pass
    their own. The default reads X once and swallows a failure into the
    plain "could not be read" line.
    """
    if not isinstance(args, dict):
        return None
    name = str(tool or "")
    if name == "x_cancel_scheduled_post":
        return _scheduled(args, local_post)
    if name not in ("x_delete_post", "x_api_act", "x_schedule_repost"):
        return None
    act = "repost" if name == "x_schedule_repost" else "delete" if name == "x_delete_post" else _act_kind(args)
    if not act:
        return None
    tweet_id = _tweet_id_of(name, args)
    record = (local_post or _local_post)(tweet_id) if tweet_id else None
    if not record or not str(record.get("text") or "").strip():
        reader = read_post if read_post is not None else _default_read
        fetched = reader(tweet_id) if tweet_id else None
        if fetched and str(fetched.get("text") or "").strip():
            record = fetched
    text = str((record or {}).get("text") or "")
    when = _when((record or {}).get("created_at"))
    if act == "repost" or (name == "x_api_act" and str(args.get("operation") or "") == "unrepostPost"):
        if act == "repost":
            heading_en = "Schedule a repost of this published post. It fires unattended at its time."
            heading_ar = "جدولة إعادة نشر هذا المنشور المنشور. تُنفَّذ في وقتها دون حضور."
        else:
            heading_en = "Undo a repost of a published post: this cannot be undone as if it never happened"
            heading_ar = "التراجع عن إعادة نشر منشور منشور: لا يُعاد الأمر كأن شيئا لم يكن"
    else:
        heading_en = PUBLISHED_UNDO
        heading_ar = _PUBLISHED_UNDO_AR
    return _lines(heading_en, heading_ar, text, when, kind_en="Posted", kind_ar="نُشر", ident=tweet_id)


def _scheduled(args: dict[str, Any], local_post: Callable[[str], dict[str, Any] | None] | None) -> str:
    raw = args.get("post_id")
    try:
        post_id = int(raw)
    except (TypeError, ValueError):
        post_id = 0
    record = None
    if local_post is not None:
        record = local_post(str(post_id))
    elif post_id:
        try:
            from kazma_core.x_api.ownership import x_tenant_id
            from kazma_core.x_api.schedule import get_x_scheduled_store

            post = get_x_scheduled_store().get(post_id, tenant_id=x_tenant_id())
            if post is not None:
                record = {"text": post.text, "created_at": post.fire_at}
        except (sqlite3.Error, OSError, RuntimeError):
            logger.debug("[x-card] scheduled post read failed", exc_info=True)
    text = str((record or {}).get("text") or "")
    when = _when((record or {}).get("created_at"))
    return _lines(
        "Cancel a scheduled post: it will not be published",
        "إلغاء منشور مجدول: لن يُنشر",
        text,
        when,
        kind_en="Would post",
        kind_ar="موعد النشر",
        ident=str(post_id) if post_id else "",
    )
