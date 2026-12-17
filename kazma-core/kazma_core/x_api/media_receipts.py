"""Bind uploaded X media to the bytes, description, account and verified lifetime."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
import uuid
from typing import Any

from kazma_core.x_api.account_binding import credential_revision
from kazma_core.x_api.client import XApiError, XNothingUploaded
from kazma_core.x_api.config import XConfig
from kazma_core.x_api.governance import REASONS, unreadable_errors
from kazma_core.x_api.ownership import x_tenant_id
from kazma_core.x_api.publication_store import get_publication_store

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS x_media_receipts (
 id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, account_id TEXT NOT NULL,
 credential_revision TEXT NOT NULL, digest TEXT NOT NULL, alt_digest TEXT NOT NULL,
 category TEXT NOT NULL, media_id TEXT NOT NULL DEFAULT '', state TEXT NOT NULL,
 created_at REAL NOT NULL, expires_at REAL NOT NULL,
 UNIQUE(tenant_id, account_id, digest, category)
);
CREATE INDEX IF NOT EXISTS idx_x_media_expiry ON x_media_receipts(expires_at);
"""

_UNKNOWN = "The upload has no confirmed result. Do not repeat it. Check X before continuing."
_EXPIRED = REASONS["attachment"]
_MARGIN = 60


class DescriptionUnconfirmed(XApiError):
    """The picture is on X; whether X took its new description is not known."""

    def __init__(self) -> None:
        super().__init__("X did not confirm the new description, so posts with this picture are held. "
                         "Set the description again.", outcome="unknown")


def _scope(cfg: XConfig) -> tuple[str, str, str]:
    return x_tenant_id(), cfg.account_id, credential_revision(cfg.credentials)


def _start(cfg: XConfig, data: bytes, category: str, alt: str) -> dict[str, Any]:
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.governance import transport_hold

    if not cfg.account_id or not cfg.can_post() or _scope(cfg) != _scope(get_x_config()):
        raise XApiError("Verify the posting account before uploading.", outcome="not_sent")
    held = transport_hold()
    if held:
        raise XApiError(held, outcome="not_sent")
    digest = hashlib.sha256(data).hexdigest()
    description = hashlib.sha256(alt.encode()).hexdigest()
    tenant, account, revision = _scope(cfg)
    now, ident = time.time(), uuid.uuid4().hex
    with get_publication_store()._connection(transaction=True) as conn:
        old = conn.execute("SELECT * FROM x_media_receipts WHERE tenant_id=? AND account_id=? AND digest=? AND category=?",
                           (tenant, account, digest, category)).fetchone()
        if old and old["expires_at"] > now:
            if not old["media_id"]:
                raise XApiError(_UNKNOWN, outcome="unknown")
            if old["credential_revision"] != revision or old["expires_at"] <= now + _MARGIN:
                raise XApiError("Review the existing upload or wait for it to expire.", outcome="not_sent")
            receipt = {"media_id": old["media_id"], "expires_at": old["expires_at"], "category": category}
            if old["state"] == "ready" and old["alt_digest"] == description:
                return {**receipt, "replayed": True}
            # The same picture, described differently: X holds the file, so
            # only its words are sent. Until X confirms them no post may carry
            # it: one that went out with the wrong ones cannot be taken back.
            conn.execute("UPDATE x_media_receipts SET state='unconfirmed', alt_digest=? WHERE id=?",
                         (description, old["id"]))
            return {"id": old["id"], "describe": receipt, "alt_digest": description,
                    "before": old["alt_digest"] if old["state"] == "ready" else ""}
        if old:
            conn.execute("DELETE FROM x_media_receipts WHERE id=?", (old["id"],))
        # Interrupted transfers stay held across restarts. They are never resumed by a worker.
        conn.execute("INSERT INTO x_media_receipts "
                     "(id,tenant_id,account_id,credential_revision,digest,alt_digest,category,state,created_at,expires_at) "
                     "VALUES(?,?,?,?,?,?,?,'unconfirmed',?,?)",
                     (ident, tenant, account, revision, digest, description, category, now, now + 86400))
    return {"id": ident, "started": now}


def _finish(cfg: XConfig, claim: dict[str, Any], uploaded: dict[str, Any]) -> dict[str, Any]:
    from kazma_core.x_api.config import get_x_config

    ident = str(uploaded.get("media_id") or "")
    lifetime = uploaded.get("expires_after_secs")
    if (not ident.isascii() or not ident.isdigit() or len(ident) > 20 or type(lifetime) is not int
            or lifetime <= 0 or _scope(cfg) != _scope(get_x_config())):
        raise XApiError(_UNKNOWN, outcome="unknown")
    until = claim["started"] + min(lifetime, 86400)
    if until <= time.time() + _MARGIN:
        raise XApiError(_EXPIRED, outcome="unknown")
    with get_publication_store()._connection(transaction=True) as conn:
        changed = conn.execute("UPDATE x_media_receipts SET media_id=?, expires_at=?, state='ready' "
                               "WHERE id=? AND tenant_id=? AND account_id=? AND credential_revision=? AND state='unconfirmed'",
                               (ident, until, claim["id"], *_scope(cfg)))
        if changed.rowcount != 1:
            raise XApiError(_UNKNOWN, outcome="unknown")
    return {**uploaded, "expires_at": until}


def _release(claim: dict[str, Any]) -> None:
    """Nothing of the file reached X: the same file may be sent again."""
    with get_publication_store()._connection(transaction=True) as conn:
        conn.execute("DELETE FROM x_media_receipts WHERE id=? AND state='unconfirmed' AND media_id=''", (claim["id"],))


def _described(claim: dict[str, Any], alt_digest: str) -> bool:
    """Make the picture usable again, under the words X is known to hold.
    False when another change of them came first."""
    with get_publication_store()._connection(transaction=True) as conn:
        return conn.execute("UPDATE x_media_receipts SET state='ready', alt_digest=? WHERE id=? AND alt_digest=?",
                            (alt_digest, claim["id"], claim["alt_digest"])).rowcount == 1


async def _describe(cfg: XConfig, claim: dict[str, Any], alt: str) -> dict[str, Any]:
    """Send the new description of a picture X already holds."""
    from kazma_core.x_api.client import XClient

    try:
        await XClient(cfg.credentials).describe_media(claim["describe"]["media_id"], alt)
    except XApiError as exc:
        if exc.outcome in ("not_sent", "rejected"):
            if claim["before"]:
                await asyncio.to_thread(_described, claim, claim["before"])
            raise
        logger.warning("X did not confirm a media description (%s)", type(exc).__name__)
        raise DescriptionUnconfirmed from exc
    except unreadable_errors() as exc:
        logger.warning("A media description could not be sent or kept (%s)", type(exc).__name__)
        raise DescriptionUnconfirmed from exc
    if not await asyncio.to_thread(_described, claim, claim["alt_digest"]):
        raise DescriptionUnconfirmed
    return claim["describe"]


async def upload(cfg: XConfig, data: bytes, *, media_type: str, category: str, alt_text: str) -> dict[str, Any]:
    """One reservation before any remote effect. Replay a known receipt, never a transfer."""
    from kazma_core.x_api.client import XClient

    alt = alt_text.strip()
    if not data or not alt or len(alt) > 1000:
        raise XApiError("Provide a file and alt text of 1 to 1,000 characters.", outcome="not_sent")
    claim = await asyncio.to_thread(_start, cfg, data, category, alt)
    if claim.get("replayed"):
        return claim
    if claim.get("describe"):
        return await _describe(cfg, claim, alt)
    try:
        result = await XClient(cfg.credentials).upload_media(data, media_type=media_type, category=category, alt_text=alt)
        return await asyncio.to_thread(_finish, cfg, claim, result)
    except asyncio.CancelledError:
        raise
    except XNothingUploaded:
        await asyncio.to_thread(_release, claim)
        raise
    except (XApiError, *unreadable_errors()) as exc:
        # Even a rejected final step may have been preceded by accepted bytes.
        # Anything else leaves the row unconfirmed, so the file is not sent again.
        logger.warning("X media upload did not yield a usable receipt (%s)", type(exc).__name__)
        raise XApiError(_UNKNOWN, outcome="unknown") from exc


def media_inventory(cfg: XConfig) -> list[dict[str, Any]]:
    if not cfg.account_id:
        return []
    with get_publication_store()._connection() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT id,media_id,state,created_at,expires_at,category,substr(digest,1,12) AS fingerprint "
            "FROM x_media_receipts WHERE tenant_id=? AND account_id=? AND credential_revision=? "
            "AND expires_at>? AND category LIKE 'tweet_%' ORDER BY created_at DESC LIMIT 24",
            (*_scope(cfg), time.time() + _MARGIN))]


def attachment_hold(ids: list[str], *, due_at: float = 0) -> str:
    from kazma_core.x_api.config import get_x_config

    if not (1 <= len(ids) <= 4 and all(isinstance(k, str) and k.isascii() and k.isdigit() and len(k) <= 20 for k in ids)
            and len(ids) == len(set(ids))):
        return _EXPIRED
    cfg = get_x_config()
    if not cfg.account_id:
        return _EXPIRED
    scope = _scope(cfg)
    deadline = max(time.time(), due_at) + _MARGIN
    with get_publication_store()._connection() as conn:
        for ident in ids:
            row = conn.execute("SELECT category, expires_at FROM x_media_receipts WHERE tenant_id=? "
                               "AND account_id=? AND credential_revision=? AND media_id=? AND state='ready'",
                               (*scope, ident)).fetchone()
            if (not row or row["expires_at"] <= deadline or not row["category"].startswith("tweet_")
                    or (len(ids) > 1 and row["category"] != "tweet_image")):
                return _EXPIRED
    return ""
