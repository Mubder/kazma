"""Official X API v2 client (OAuth 1.0a user context).

Posts and deletes, and the reads Kazma's X features need (the account, its
followers, mentions, posts and their counts, media), each GET from the X
read budget. No scrape, no like/follow/DM, no Bearer posting, no Playwright.
Writes are **not** retried (a retry after a dropped 201 would double-post).
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import math
import time
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from kazma_core.x_api import config as _config
from kazma_core.x_api.audit import log_x_event
from kazma_core.x_api.config import XCredentials
from kazma_core.x_api.oauth1 import oauth1_authorization_header, sign_request

logger = logging.getLogger(__name__)

__all__ = ["XApiError", "XClient", "user_agent"]

API_HOST = "https://api.x.com"

#: Cap what we *read* from X before parse/audit.
#: Writes (POST /2/tweets) return a tiny tweet object — 8 KB is plenty and
#: keeps a runaway HTML dump out of x_audit.db.
#: Reads (mentions timeline + expansions) are not tiny. 8 KB truncated the
#: JSON mid-object, the parser treated a 200 as "non-JSON success body",
#: and the poller backed off an hour. 512 KB covers a full mentions page.
_MAX_WRITE_RESPONSE_BYTES = 8192
_MAX_READ_RESPONSE_BYTES = 512 * 1024
_MAX_RESPONSE_BYTES = _MAX_WRITE_RESPONSE_BYTES  # back-compat alias
#: One appended segment of a media upload (base64 in a JSON body: about 1.4 MB a request).
_MEDIA_CHUNK_BYTES = 1024 * 1024


def _bounded_response(resp: httpx.Response, limit: int = _MAX_RESPONSE_BYTES) -> tuple[Any, str, bool]:
    """Return ``(parsed_json_or_none, text, truncated)`` from a capped read."""
    raw = bytes(getattr(resp, "content", b"") or b"")
    truncated = len(raw) > limit
    chunk = raw[:limit]
    encoding = getattr(resp, "encoding", None) or "utf-8"
    try:
        text = chunk.decode(encoding, errors="replace")
    except (LookupError, UnicodeError):
        text = chunk.decode("utf-8", errors="replace")
    payload: Any = None
    if text:
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None
    return payload, text, truncated


def _timeout_message(method: str, *, unsent: bool, timeout: float) -> str:
    """Say what a timeout means for THIS request (2026-10-29).

    Every timeout carried one write-guard sentence, so the mentions poller's
    reads paged it, and a post X had published 3 s after the
    request read the same as one that never left.
    """
    if method.upper() == "GET":
        return f"X API timed out (no answer in {timeout:.0f} s)."
    if unsent:
        return "X API could not be reached in time; nothing was sent."
    return (f"X API timed out after the request was sent (no answer in {timeout:.0f} s); "
            "it may have taken effect. Verify on X before any resend.")


def _default_audit_action(method: str, path: str) -> str:
    """Human-readable action label derived from the endpoint."""
    if method == "POST" and path.startswith("/2/tweets"):
        return "post"
    if method == "DELETE" and path.startswith("/2/tweets/"):
        return "delete"
    if "/users/me" in path:
        return "verify_credentials"
    return f"{method.lower()} {path}"


@functools.lru_cache(maxsize=1)
def user_agent() -> str:
    try:
        from importlib.metadata import PackageNotFoundError, version

        ver = version("kazma")
    except PackageNotFoundError:
        ver = "0.10.0"
    return f"Kazma/{ver} (self-hosted; official X API v2)"


async def _audit(**fields: Any) -> None:
    """``log_x_event`` appends to x_audit.db (SQLite): keep it off the loop."""
    from kazma_core.x_api.operation_context import current_operation_id

    fields["operation_id"] = current_operation_id()
    if fields.get("action") in ("media_append", "media_alt_text"):
        # Neither image bytes nor accessibility text belong in audit or backups.
        body = fields.get("request_body") or {}
        fields["request_body"] = {"segment_index": body.get("segment_index")} if "segment_index" in body else {}
        fields["response_body"] = {}
    await asyncio.to_thread(log_x_event, **fields)


def _rate_limit_hints(headers: Any) -> tuple[float | None, float | None]:
    """Return Retry-After seconds and the reset epoch as distinct values."""
    def number(value: Any) -> float | None:
        try:
            parsed = float(value)
            return parsed if math.isfinite(parsed) and parsed >= 0 else None
        except (TypeError, ValueError):
            return None

    raw = headers.get("retry-after")
    seconds = number(raw)
    if seconds is None and raw:
        try:
            date = parsedate_to_datetime(raw)
            seconds = max(0.0, date.timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            pass
    return seconds, number(headers.get("x-rate-limit-reset"))


class XApiError(Exception):
    def __init__(
        self, message: str, *, status: int = 0, transient: bool = False,
        retry_after_seconds: float | None = None, rate_limit_reset: float | None = None,
        outcome: str = "",
    ) -> None:
        super().__init__(message)
        self.status = status
        self.transient = transient
        self.retry_after_seconds = retry_after_seconds
        self.rate_limit_reset = rate_limit_reset
        self.outcome = outcome or ("rejected" if 400 <= status < 500 else "unknown")


class XWriteHeld(XApiError):
    """A policy decision before HTTP dispatch must never become a network retry."""

    def __init__(self, message: str) -> None:
        super().__init__(message, outcome="not_sent")


class XNothingUploaded(XApiError):
    """The first request of an upload never left, or X refused it: X holds
    nothing of the file, so the same file may be sent again."""


#: An answer from X's OAuth 2.0 token endpoint is a few hundred bytes.
_MAX_TOKEN_ANSWER = 64 * 1024


def oauth2_token_request(data: dict[str, str], *, client_id: str, client_secret: str = "") -> dict[str, Any]:
    """POST *data* to X's OAuth 2.0 token endpoint (a sign-in's code, or a
    refresh token) and answer X's JSON. Basic auth for a confidential client.
    Raises ``XApiError``: ``not_sent`` when X could not be reached,
    ``rejected`` for a refusal or an answer that is not a token. Blocking:
    call from a thread. The x_api package talks to the network only here and
    in :class:`XClient` (tests/test_x_mentions_no_fetch.py)."""
    from kazma_core.x_api.operations import TOKEN_URL

    auth = (client_id, client_secret) if client_secret else None
    try:
        with httpx.Client(timeout=20.0, follow_redirects=False) as http:
            resp = http.post(TOKEN_URL, data=data, auth=auth, headers={"User-Agent": user_agent()})
    except httpx.HTTPError as exc:
        raise XApiError(f"X could not be reached ({type(exc).__name__}).", outcome="not_sent") from exc
    if resp.status_code != 200 or len(resp.content) > _MAX_TOKEN_ANSWER:
        raise XApiError(f"X refused the token request (HTTP {resp.status_code}).",
                        status=resp.status_code or 400, outcome="rejected")
    try:
        answer = resp.json()
    except ValueError as exc:
        raise XApiError("X answered the token request with something that is not JSON.",
                        outcome="rejected") from exc
    if not isinstance(answer, dict) or not answer.get("access_token"):
        raise XApiError("X answered the token request without an access token.", outcome="rejected")
    return answer


async def _reserve_read(*, action: str, method: str, path: str) -> None:
    """Take one read from the X read budget, or refuse before anything is sent."""
    from kazma_core.x_api.ai_budget import reserve_read

    try:
        await asyncio.to_thread(reserve_read)
    except Exception as exc:
        await _audit(action=action, method=method, endpoint=path, status="budget_hold",
                     response_body={"error": "read_budget_unavailable"}, duration_ms=0)
        raise XApiError("X read budget is exhausted or unavailable. No request was sent; review X usage settings.",
                        outcome="not_sent") from exc


class XClient:
    def __init__(self, credentials: XCredentials | None = None) -> None:
        self._creds = credentials or _config.get_x_config().credentials

    async def _auth_headers(self, method: str, url: str, auth: str) -> dict[str, str]:
        """The request's headers for *auth*: ``user`` signs it with the OAuth
        1.0a keys, ``oauth2`` sends the signed-in user's token (refreshed when
        near its end), ``app`` the app's Bearer token (x_api.auth_tokens)."""
        if auth == "user":
            return self._headers(method, url)
        from kazma_core.x_api import auth_tokens

        if auth == "oauth2":
            try:
                token = await asyncio.to_thread(auth_tokens.oauth2_access_token)
            except XApiError as exc:
                # The renewal failed: this call was never sent.
                raise XApiError(f"The Sign in with X could not be renewed ({exc}); sign in with X again "
                                "(Settings -> X).", outcome="not_sent") from exc
            missing = "Nobody signed in with X (OAuth 2.0): Settings -> X."
        elif auth == "app":
            token = await asyncio.to_thread(auth_tokens.bearer_token)
            missing = "The X app's Bearer token is not set: Settings -> X."
        else:
            raise XApiError(f"Unknown X authentication {auth!r}.", outcome="not_sent")
        if not token:
            raise XApiError(missing, outcome="not_sent")
        return {"Authorization": f"Bearer {token}", "User-Agent": user_agent(), "Accept": "application/json"}

    def _headers(self, method: str, url: str) -> dict[str, str]:
        c = self._creds
        oauth = sign_request(
            method=method,
            url=url,
            consumer_key=c.api_key,
            consumer_secret=c.api_key_secret,
            token=c.access_token,
            token_secret=c.access_token_secret,
        )
        return {
            "Authorization": oauth1_authorization_header(oauth),
            "User-Agent": user_agent(),
            "Accept": "application/json",
        }

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float = 20.0,
        audit_action: str = "",
        audit_tweet_id: str | None = None,
        auth: str = "user",
        max_response: int | None = None,
    ) -> dict[str, Any]:
        from kazma_core.x_api.shadow import shadow_transport_blocked

        if shadow_transport_blocked():
            raise XApiError("X network requests are blocked in isolated shadow evaluation.", outcome="not_sent")
        # Audit hook (operator decision 2026-08-27): EVERY X API call —
        # request payload, full response/error body, HTTP status, duration,
        # local date/time — is appended to kazma-data/x_audit.db. Best-effort
        # inside log_x_event; never blocks or breaks the call itself.
        action = audit_action or _default_audit_action(method, path)
        started = time.monotonic()
        if method.upper() == "GET":
            await _reserve_read(action=action, method=method, path=path)
        url = f"{API_HOST}{path}"
        # user_agent() reads installed-package metadata on its first call
        # (then it is cached): stall-20260923-041456 caught that on the loop
        # for 45.6s. Warm it in a worker; later calls are a cache hit.
        await asyncio.to_thread(user_agent)
        headers = await self._auth_headers(method, url, auth)
        if json_body is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
        try:
            # One process-wide SSL context, built off the loop: constructing
            # a client builds a fresh one otherwise, and that CA load is
            # where two loop-stall dumps caught the mentions poller.
            from kazma_core.llm_provider import _shared_ssl_context

            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=False, verify=await _shared_ssl_context()
            ) as client:
                if method.upper() not in ("GET", "HEAD", "OPTIONS"):
                    from kazma_core.x_api.account_binding import credential_revision
                    from kazma_core.x_api.governance import transport_hold

                    signed = credential_revision(self._creds) if auth == "user" else ""
                    hold = await asyncio.to_thread(transport_hold, signed_revision=signed)
                    if hold:
                        raise XWriteHeld(hold)
                resp = await client.request(method, url, headers=headers, json=json_body)
        except httpx.TimeoutException as exc:
            await _audit(
                action=action, method=method, endpoint=path, status="network_error",
                request_body=json_body, response_body={"error": "timeout"},
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            unsent = isinstance(exc, (httpx.ConnectTimeout, httpx.PoolTimeout))
            raise XApiError(
                _timeout_message(method, unsent=unsent, timeout=timeout),
                transient=True, outcome="not_sent" if unsent else "unknown",
            ) from exc
        except httpx.HTTPError as exc:
            await _audit(
                action=action, method=method, endpoint=path, status="network_error",
                request_body=json_body,
                response_body={"error": type(exc).__name__},
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            raise XApiError(
                f"X API network error: {type(exc).__name__}. Did not retry.",
                transient=True, outcome="not_sent" if isinstance(exc, httpx.ConnectError) else "unknown",
            ) from exc

        duration_ms = int((time.monotonic() - started) * 1000)

        limit = max_response or (
            _MAX_WRITE_RESPONSE_BYTES
            if method.upper() in ("POST", "PUT", "PATCH", "DELETE")
            else _MAX_READ_RESPONSE_BYTES
        )
        parsed, body_text, truncated = _bounded_response(resp, limit=limit)

        if resp.status_code in (202, 204) and not body_text.strip():
            # Accepted, or done with nothing to say (a webhook's check, some
            # DELETEs): success with an empty answer.
            await _audit(
                action=action, method=method, endpoint=path, status="success",
                http_status=resp.status_code, tweet_id=audit_tweet_id,
                request_body=json_body, response_body={}, duration_ms=duration_ms,
            )
            return {}
        if resp.status_code in (200, 201, 202):
            if not isinstance(parsed, dict):
                await _audit(
                    action=action, method=method, endpoint=path, status="error",
                    http_status=resp.status_code, request_body=json_body,
                    response_body={
                        "error": "non-JSON success body",
                        "raw": body_text[:2000],
                        "truncated": truncated,
                    },
                    duration_ms=duration_ms,
                )
                raise XApiError("X API returned a non-JSON success body.")
            # `data` is a dict for writes (POST /2/tweets) and a LIST for every
            # read (mentions timeline, /2/tweets?ids=, any timeline). Assuming
            # dict raised AttributeError *after* a successful 200, inside the
            # audit line — the call had already worked (2026-09-17 tier probe).
            data = parsed.get("data") or {}
            single_id = data.get("id") if isinstance(data, dict) else None
            await _audit(
                action=action, method=method, endpoint=path, status="success",
                http_status=resp.status_code,
                tweet_id=str(single_id or "") or audit_tweet_id,
                request_body=json_body, response_body=parsed,
                duration_ms=duration_ms,
            )
            return parsed

        detail = ""
        if isinstance(parsed, dict):
            err = parsed.get("detail") or parsed.get("title") or parsed.get("errors")
            detail = str(err)[:400] if err else body_text[:400]
        else:
            detail = body_text[:400]

        await _audit(
            action=action, method=method, endpoint=path, status="error",
            http_status=resp.status_code, tweet_id=audit_tweet_id,
            request_body=json_body,
            response_body={
                "detail": detail,
                "body": body_text[:2000],
                "truncated": truncated,
            },
            duration_ms=duration_ms,
        )

        if resp.status_code == 429:
            retry_after, reset = _rate_limit_hints(resp.headers)
            raise XApiError(
                "X rate limit (HTTP 429). Wait before retrying"
                + (f" (Retry-After {retry_after:g}s)" if retry_after is not None else "")
                + ". Kazma did not auto-retry.",
                status=429,
                transient=True,
                retry_after_seconds=retry_after,
                rate_limit_reset=reset,
            )
        if resp.status_code in (401, 403):
            low = detail.lower()
            if "deleted" in low or "not visible" in low:
                raise XApiError(
                    "That tweet is gone — deleted or not visible to this account. "
                    "Write a new mention; Refresh on Conversations pulls it from X. "
                    f"{detail}",
                    status=resp.status_code,
                )
            if "mentioned" in low or "are the author" in low:
                raise XApiError(
                    "X will only let this account reply to a post that mentions "
                    "it or that it wrote. Replying to the original post (not the "
                    f"mention) hits that wall. {detail}",
                    status=resp.status_code,
                )
            raise XApiError(
                f"X auth/permission error HTTP {resp.status_code}. "
                "Confirm the app is Read + Write and the four OAuth 1.0a user tokens "
                f"(not the Bearer token) are in Settings → X. {detail}",
                status=resp.status_code,
            )
        raise XApiError(
            f"X API HTTP {resp.status_code}: {detail or 'no body'}",
            status=resp.status_code,
        )

    async def verify_credentials(self) -> dict[str, Any]:
        data = await self._request(
            "GET",
            "/2/users/me?user.fields=username,name,id,protected,subscription_type",
            audit_action="verify_credentials",
        )
        return data.get("data") or data

    async def request_operation(self, call: Any, *, auth: str) -> dict[str, Any]:
        """Send one prepared X API call (``x_api.api_call.prepare``) with
        *auth*. A GET takes one read from the X read budget; a write is never
        retried (it may have taken effect)."""
        op = call.operation
        return await self._request(
            op.method, call.path, json_body=call.body, auth=auth,
            audit_action=f"api:{op.id}", max_response=_MAX_READ_RESPONSE_BYTES,
            timeout=30.0,
        )

    async def stream_operation(self, call: Any, *, auth: str, max_events: int = 10,
                               seconds: float = 20.0) -> dict[str, Any]:
        """Read a streaming X API operation for a bounded time: at most
        *max_events* events or *seconds*, then close the connection. One read
        from the X read budget."""
        from kazma_core.x_api.shadow import shadow_transport_blocked

        op = call.operation
        if shadow_transport_blocked():
            raise XApiError("X network requests are blocked in isolated shadow evaluation.", outcome="not_sent")
        await _reserve_read(action=f"api:{op.id}", method="GET", path=call.path)
        url = f"{API_HOST}{call.path}"
        headers = await self._auth_headers("GET", url, auth)
        events: list[Any] = []
        stopped = "time"
        started = time.monotonic()
        from kazma_core.llm_provider import _shared_ssl_context

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(seconds + 10, connect=10.0),
                                         follow_redirects=False, verify=await _shared_ssl_context()) as client:
                async with asyncio.timeout(seconds):
                    async with client.stream("GET", url, headers=headers) as resp:
                        if resp.status_code != 200:
                            body = (await resp.aread())[:2000].decode("utf-8", "replace")
                            await _audit(action=f"api:{op.id}", method="GET", endpoint=call.path,
                                         status="error", http_status=resp.status_code,
                                         response_body={"body": body}, duration_ms=0)
                            raise XApiError(f"X API HTTP {resp.status_code}: {body[:400]}", status=resp.status_code)
                        size = 0
                        async for line in resp.aiter_lines():
                            size += len(line)
                            if not line.strip():
                                continue  # X's keep-alive
                            try:
                                events.append(json.loads(line))
                            except ValueError:
                                events.append({"raw": line[:2000]})
                            if len(events) >= max_events:
                                stopped = "events"
                                break
                            if size > _MAX_READ_RESPONSE_BYTES:
                                stopped = "size"
                                break
        except TimeoutError:
            stopped = "time"
        except httpx.HTTPError as exc:
            raise XApiError(f"X API network error: {type(exc).__name__}.", transient=True,
                            outcome="not_sent" if not events else "unknown") from exc
        await _audit(action=f"api:{op.id}", method="GET", endpoint=call.path, status="success",
                     http_status=200, response_body={"events": len(events), "stopped": stopped},
                     duration_ms=int((time.monotonic() - started) * 1000))
        return {"events": events, "count": len(events), "stopped": stopped}

    async def upload_media(self, data: bytes, *, media_type: str, category: str,
                           alt_text: str = "", wait_s: float = 120.0) -> dict[str, Any]:
        """Upload a file to X in chunks (initialize, append, finalize), wait
        while X processes a video, and set its alt text: the media id a post
        attaches. Each step is one write, never retried."""
        if not str(alt_text or "").strip():
            raise XApiError("Alt text is required before an upload.", outcome="not_sent")
        if len(alt_text.strip()) > 1000:
            raise XApiError("Shorten alt text to 1,000 characters before uploading.", outcome="not_sent")
        if not data:
            raise XApiError("The file is empty.", outcome="not_sent")
        try:
            started = await self._request(
                "POST", "/2/media/upload/initialize",
                json_body={"media_type": media_type, "total_bytes": len(data), "media_category": category},
                audit_action="media_initialize", max_response=_MAX_READ_RESPONSE_BYTES,
            )
        except XApiError as exc:
            if exc.outcome not in ("not_sent", "rejected"):
                raise
            raise XNothingUploaded(str(exc), status=exc.status, transient=exc.transient, outcome=exc.outcome,
                                   retry_after_seconds=exc.retry_after_seconds,
                                   rate_limit_reset=exc.rate_limit_reset) from exc
        media = started.get("data") or {}
        media_id = str(media.get("id") or "")
        if not media_id.isascii() or not media_id.isdigit() or len(media_id) > 20:
            raise XApiError("X did not give the upload an id.", outcome="unknown")
        import base64

        chunk = _MEDIA_CHUNK_BYTES
        for index, start in enumerate(range(0, len(data), chunk)):
            await self._request(
                "POST", f"/2/media/upload/{media_id}/append",
                json_body={"media": base64.b64encode(data[start:start + chunk]).decode("ascii"),
                           "segment_index": index},
                audit_action="media_append", max_response=_MAX_READ_RESPONSE_BYTES, timeout=120.0,
            )
        done = await self._request(
            "POST", f"/2/media/upload/{media_id}/finalize",
            audit_action="media_finalize", max_response=_MAX_READ_RESPONSE_BYTES,
        )
        info = (done.get("data") or {}).get("processing_info") or {}
        deadline = time.monotonic() + wait_s
        while info and info.get("state") in ("pending", "in_progress"):
            if time.monotonic() > deadline:
                raise XApiError("X is still processing the upload; try again in a minute.", outcome="unknown")
            await asyncio.sleep(max(1.0, min(float(info.get("check_after_secs") or 2), 10.0)))
            status = await self._request(
                "GET", f"/2/media/upload?media_id={media_id}&command=STATUS",
                audit_action="media_status",
            )
            info = (status.get("data") or {}).get("processing_info") or {}
        if info and info.get("state") not in ("succeeded", "failed"):
            raise XApiError("X returned an unrecognized upload state. Check before continuing.", outcome="unknown")
        if info.get("state") == "failed":
            error = (info.get("error") or {}).get("message") or "X could not process the file."
            raise XApiError(f"X could not process the upload: {error}", outcome="rejected")
        await self.describe_media(media_id, alt_text)
        expiry = (done.get("data") or {}).get("expires_after_secs", media.get("expires_after_secs"))
        return {"media_id": media_id, "media_key": media.get("media_key"), "category": category,
                "expires_after_secs": expiry if type(expiry) is int and expiry > 0 else None}

    async def describe_media(self, media_id: str, alt_text: str) -> None:
        """Set the description of an uploaded file. Nothing is transferred or
        posted, and setting the same words again changes nothing."""
        await self._request(
            "POST", "/2/media/metadata",
            json_body={"id": media_id, "metadata": {"alt_text": {"text": alt_text.strip()}}},
            audit_action="media_alt_text", max_response=_MAX_READ_RESPONSE_BYTES,
        )

    async def get_account(self, *, auth: str = "user") -> dict[str, Any]:
        """``GET /2/users/me`` with ``public_metrics``: the account's id,
        handle, name and its counts (followers, following, posts, lists).
        One read from the X read budget. Live 2026-11-17: asked on WhatsApp
        whether the account had new followers, the agent had no read for
        them and opened x.com in the browser, which X answers with a
        sign-in page. ``auth="oauth2"`` asks who signed in with X."""
        data = await self._request(
            "GET",
            "/2/users/me?user.fields=username,name,public_metrics",
            audit_action="read_account", auth=auth,
        )
        user = data.get("data") or data
        return user if isinstance(user, dict) else {}

    async def get_followers(self, user_id: str, *, max_results: int = 20) -> list[dict[str, Any]]:
        """``GET /2/users/:id/followers``: the newest followers first, up to
        *max_results* (one read). X refuses it on API access that does not
        include follows lookup; the caller says so."""
        uid = str(user_id).strip()
        if not uid.isascii() or not uid.isdigit():
            raise XApiError("X did not give this account's id; the followers were not read.", outcome="not_sent")
        n = max(1, min(int(max_results), 100))
        data = await self._request(
            "GET",
            f"/2/users/{uid}/followers?max_results={n}&user.fields=username,name,created_at,public_metrics",
            audit_action="read_followers",
        )
        people = data.get("data") or []
        return [p for p in (people if isinstance(people, list) else [people]) if isinstance(p, dict)]

    async def create_tweet(self, text: str, *, reply_to_id: str = "",
                           media_ids: list[str] | None = None,
                           quote_tweet_id: str = "") -> dict[str, Any]:
        body: dict[str, Any] = {"text": text}
        if reply_to_id:
            body["reply"] = {"in_reply_to_tweet_id": str(reply_to_id).strip()}
        quote = str(quote_tweet_id or "").strip()
        if quote:
            body["quote_tweet_id"] = quote
        if media_ids:
            body["media"] = {"media_ids": [str(m) for m in media_ids]}
        data = await self._request(
            "POST", "/2/tweets", json_body=body,
            audit_action="reply" if reply_to_id else "post",
        )
        tweet = data.get("data") or data
        ident = str(tweet.get("id") or "") if isinstance(tweet, dict) else ""
        if not ident.isascii() or not ident.isdigit():
            raise XApiError("X accepted the request but did not return a valid tweet ID. Outcome unknown; do not resend.", outcome="unknown")
        return tweet

    def _mentions_path(
        self,
        user_id: str,
        *,
        since_id: str = "",
        start_time: str = "",
        end_time: str = "",
        max_results: int = 25,
        pagination_token: str = "",
    ) -> str:
        params = [
            f"max_results={max(5, min(100, int(max_results)))}",
            "tweet.fields=author_id,conversation_id,referenced_tweets,created_at,text,attachments,note_tweet,entities",
            "expansions=author_id,referenced_tweets.id,referenced_tweets.id.author_id",
            "user.fields=username,public_metrics",
        ]
        sid = str(since_id or "").strip()
        if sid:
            params.append(f"since_id={sid}")
        for name, moment in (("start_time", start_time), ("end_time", end_time)):
            moment = str(moment or "").strip()
            if moment:
                from urllib.parse import quote

                params.append(f"{name}={quote(moment, safe='')}")
        token = str(pagination_token or "").strip()
        if token:
            from urllib.parse import quote

            params.append(f"pagination_token={quote(token, safe='')}")
        return f"/2/users/{str(user_id).strip()}/mentions?" + "&".join(params)

    async def get_mentions(
        self,
        user_id: str,
        *,
        since_id: str = "",
        start_time: str = "",
        max_results: int = 25,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """``GET /2/users/:id/mentions`` — tweets mentioning this account.

        Returns ``(tweets, includes)``. ``includes["users"]`` carries the
        authors, because a mention is useless without knowing who sent it
        (the summoner allowlist is the first gate on every reply).

        **Not available on the Free tier** — it 403s there. The account this
        was built against probed HTTP 200 on 2026-09-17, i.e. Basic or above.
        Read quota is the scarce resource: poll interval is operator config
        (``connectors.x.reply.poll_interval_s``), not a constant here.
        """
        # entities: a pasted link's expanded URL, read instead of fetching
        # the t.co redirect (mentions_fire._tweet_id_from_post).
        # RFC 3339 start_time is inclusive. The poller's cursor: a time
        # cannot be deleted, a since_id tweet can (mentions_fire).
        path = self._mentions_path(
            user_id, since_id=since_id, start_time=start_time, max_results=max_results,
        )
        data = await self._read_context(path, action="read_mentions")
        tweets = data.get("data")
        includes = data.get("includes")
        return (
            [self._canonical_post(t) for t in tweets] if isinstance(tweets, list) else [],
            self._canonical_includes(includes),
        )

    async def read_mention_pages(
        self,
        user_id: str,
        *,
        start_time: str = "",
        end_time: str = "",
        max_results: int = 100,
        max_pages: int = 3,
        to_the_end: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[str, Any], int]:
        """Up to *max_pages* pages of mentions, newest first. One read each.

        Asks for 100 posts. If X refuses that page size, the first page is
        read once more at 25. A later refusal is not retried here.

        A next token is followed only when ``result_count`` equals the size
        asked for. A short page ends the read, even when X sends a token.
        *to_the_end* follows every token until a page is empty: for going on
        where an earlier read stopped, not for the quiet poll.

        A read that ends with a token and a page that held something sets
        ``includes["_kazma_more"]``: older mentions may be left unread.
        """
        size = max(5, min(100, int(max_results)))
        tweets: list[dict[str, Any]] = []
        seen: set[str] = set()
        includes: dict[str, Any] = {}
        token = ""
        pages = 0
        more = False
        while pages < max_pages:
            path = self._mentions_path(
                user_id, start_time=start_time, end_time=end_time, max_results=size, pagination_token=token,
            )
            try:
                data = await self._read_context(path, action="read_mentions")
            except XApiError as exc:
                if exc.status == 400 and size > 25 and pages == 0 and not token:
                    size = 25
                    continue
                raise
            pages += 1
            page = data.get("data")
            for post in page if isinstance(page, list) else []:
                item = self._canonical_post(post)
                ident = str(item.get("id") or "")
                if not ident or ident in seen:
                    continue
                seen.add(ident)
                tweets.append(item)
            extra = self._canonical_includes(data.get("includes"))
            for key, value in extra.items():
                if isinstance(value, list):
                    bucket = includes.get(key)
                    if isinstance(bucket, list):
                        bucket.extend(value)
                    else:
                        includes[key] = list(value)
                elif key not in includes:
                    includes[key] = value
            meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
            token = str(meta.get("next_token") or meta.get("pagination_token") or "")
            count = meta.get("result_count")
            # A short page is the end. Live 2026-12-07: one old post, a token,
            # then an empty second read every poll.
            more = bool(token and page)
            if not more or (not to_the_end and (type(count) is not int or count != size)):
                break
        if more:
            includes["_kazma_more"] = True
        return tweets, includes, pages

    async def get_tweet(self, tweet_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """``GET /2/tweets/:id`` — one tweet plus its author. Basic tier and up.

        Used to fetch the *parent* of a summon: the post being replied to,
        whose text the drafter reacts to and whose author's follower count
        feeds the small-account floor.
        """
        params = (
            "tweet.fields=author_id,conversation_id,created_at,text,attachments,note_tweet,"
            "referenced_tweets"
            "&expansions=author_id,referenced_tweets.id,"
            "referenced_tweets.id.author_id"
            "&user.fields=username,public_metrics"
        )
        data = await self._read_context(f"/2/tweets/{str(tweet_id).strip()}?{params}",
                                        action="read_tweet", tweet_id=str(tweet_id).strip())
        tweet = data.get("data")
        includes = data.get("includes")
        return (
            self._canonical_post(tweet),
            self._canonical_includes(includes),
        )

    async def get_public_metrics(self, tweet_ids: list[str], *, expected_author: str = "") -> dict[str, dict[str, Any]]:
        """``GET /2/tweets?ids=`` -- each post's public counts, ONE read for
        up to 100 posts (``public_metrics``: likes, reposts, replies, quotes,
        bookmarks, impressions). A post X no longer returns (deleted, not
        visible) is left out. Live 2026-10-20: asked for the last five posts'
        likes, the agent had no read for them and fetched each post's public
        page, which shows views only."""
        ids = [str(t).strip() for t in tweet_ids if str(t).strip().isascii() and str(t).strip().isdigit()][:100]
        if not ids:
            return {}
        fields = "public_metrics,author_id" if expected_author else "public_metrics"
        data = await self._request(
            "GET", f"/2/tweets?ids={','.join(ids)}&tweet.fields={fields}",
            audit_action="read_metrics",
        )
        posts = data.get("data") or []
        if expected_author:
            seen: set[str] = set()
            result = {}
            for post in posts if isinstance(posts, list) else [posts]:
                if not isinstance(post, dict) or post.get("id") not in ids:
                    continue
                ident = post["id"]
                if ident in seen:
                    result.pop(ident, None)
                    continue
                seen.add(ident)
                counts = post.get("public_metrics")
                if post.get("author_id") != expected_author or not isinstance(counts, dict):
                    continue
                clean = {key: counts[key] for key in ("like_count", "retweet_count", "reply_count",
                                                      "quote_count", "bookmark_count", "impression_count")
                         if type(counts.get(key)) is int and 0 <= counts[key] < 2 ** 53}
                if clean:
                    result[ident] = clean
            return result
        return {
            str(post.get("id")): dict(post.get("public_metrics") or {})
            for post in (posts if isinstance(posts, list) else [posts])
            if isinstance(post, dict) and post.get("id")
        }

    async def lookup_post(self, tweet_id: str) -> dict[str, Any] | None:
        """``GET /2/tweets?ids=`` for ONE post: the post, or None when X says
        it does not exist (deleted, or never was). Any other answer -- a post
        withheld or not visible to this account -- raises, because it says
        nothing about whether the post is there. Used to settle a delete whose
        answer was lost (``publication_service.check_on_x``)."""
        tid = str(tweet_id).strip()
        if not tid.isascii() or not tid.isdigit():
            raise XApiError("tweet_id must be a numeric X identifier.", outcome="not_sent")
        data = await self._request(
            "GET", f"/2/tweets?ids={tid}&tweet.fields=author_id,created_at",
            audit_action="check_post", audit_tweet_id=tid,
        )
        for post in data.get("data") or []:
            if isinstance(post, dict) and str(post.get("id")) == tid:
                return post
        for error in data.get("errors") or []:
            if (isinstance(error, dict) and str(error.get("value") or error.get("resource_id") or "") == tid
                    and str(error.get("type") or "").endswith("/resource-not-found")):
                return None
        raise XApiError("X did not say whether the post exists.", outcome="unknown")

    async def own_posts(self, user_id: str, *, start: float, end: float) -> list[dict[str, Any]]:
        """``GET /2/users/:id/tweets`` between two times: every post the
        account published then that X still shows (replies included), up to
        three pages of 100. Used to settle a post whose answer was lost."""
        from datetime import datetime, timezone
        from urllib.parse import quote

        def _rfc3339(epoch: float) -> str:
            return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        # X refuses an end_time less than 10 s before the request.
        end = min(end, time.time() - 15)
        base = (f"/2/users/{str(user_id).strip()}/tweets?max_results=100"
                f"&start_time={quote(_rfc3339(start), safe='')}&end_time={quote(_rfc3339(end), safe='')}"
                "&tweet.fields=created_at,text,note_tweet,entities,referenced_tweets,attachments")
        posts: list[dict[str, Any]] = []
        token = ""
        for _ in range(3):
            path = base + (f"&pagination_token={quote(token, safe='')}" if token else "")
            data = await self._read_context(path, action="check_own_posts")
            page = data.get("data")
            if data.get("errors") or not isinstance(data.get("meta"), dict) or (
                page is not None and (not isinstance(page, list) or any(not isinstance(p, dict) for p in page))
            ):
                raise XApiError("X returned an incomplete timeline.", outcome="unknown")
            posts.extend(self._canonical_post(p) for p in (page if isinstance(page, list) else []))
            token = str((data.get("meta") or {}).get("next_token") or "")
            if not token:
                return posts
        raise XApiError("More posts than one check reads in that window; check on X.", outcome="unknown")

    async def get_usage(self) -> dict[str, Any]:
        """``GET /2/usage/tweets`` (``getUsage``). App auth. One local read."""
        fields = "project_usage,project_cap,daily_project_usage,daily_client_app_usage,cap_reset_day"
        return await self._request(
            "GET", f"/2/usage/tweets?usage.fields={fields}", auth="app", audit_action="getUsage",
        )

    async def get_media(self, tweet_id: str) -> list[dict[str, Any]]:
        """``GET /2/tweets/:id`` with its media expanded -- each attached
        photo, video or GIF (``type``, ``url``, ``variants``, ``duration_ms``),
        ONE read. Empty when the post has no media or X does not return it.
        A video's ``variants`` are the files X serves it as (``content_type``,
        ``bit_rate``, ``url`` on video.twimg.com); a photo's file is ``url``.
        Live 2026-10-24: asked to download a post's video, the agent had only
        the post's page, which names no media file."""
        tid = str(tweet_id).strip()
        data = await self._request(
            "GET",
            f"/2/tweets/{tid}?expansions=attachments.media_keys"
            "&media.fields=type,url,variants,duration_ms,preview_image_url",
            audit_action="read_media", audit_tweet_id=tid,
        )
        media = (data.get("includes") or {}).get("media") or []
        return [m for m in media if isinstance(m, dict)]

    async def _read_context(self, path: str, *, action: str, tweet_id: str = "") -> dict[str, Any]:
        """Bounded read-only negotiation for legacy/current long-form field names."""
        try:
            return await self._request("GET", path, audit_action=action, audit_tweet_id=tweet_id)
        except XApiError as exc:
            if exc.status != 400 or "field" not in str(exc).lower():
                raise
        try:
            return await self._request("GET", path.replace("note_tweet", "note_post"),
                                       audit_action=action, audit_tweet_id=tweet_id)
        except XApiError as exc:
            if exc.status != 400 or "field" not in str(exc).lower():
                raise
        data = await self._request("GET", path.replace(",note_tweet", ""), audit_action=action, audit_tweet_id=tweet_id)
        posts = data.get("data")
        for post in posts if isinstance(posts, list) else [posts]:
            if isinstance(post, dict):
                post["_kazma_context_incomplete"] = True
        includes = data.get("includes") or {}
        for post in includes.get("tweets", includes.get("posts", [])):
            if isinstance(post, dict):
                post["_kazma_context_incomplete"] = True
        return data

    @staticmethod
    def _canonical_post(post: Any) -> dict[str, Any]:
        if not isinstance(post, dict):
            return {}
        post = dict(post)
        if "referenced_posts" in post and "referenced_tweets" not in post:
            post["referenced_tweets"] = post["referenced_posts"]
        if "note_post" in post and "note_tweet" not in post:
            post["note_tweet"] = post["note_post"]
        return post

    @classmethod
    def _canonical_includes(cls, includes: Any) -> dict[str, Any]:
        if not isinstance(includes, dict):
            return {}
        result = dict(includes)
        posts = includes.get("tweets", includes.get("posts"))
        if isinstance(posts, list):
            result["tweets"] = [cls._canonical_post(post) for post in posts]
        return result

    async def repost_post(self, user_id: str, tweet_id: str) -> str:
        """``POST /2/users/:id/retweets``. Returns the source post id.

        X answers ``retweeted: true`` and no new id. Anything else is an
        unknown outcome: the caller does not send it again.
        """
        uid = str(user_id or "").strip()
        tid = str(tweet_id or "").strip()
        if not uid.isdigit() or not tid.isdigit():
            raise XApiError("A repost needs the account id and the post id.", outcome="not_sent")
        data = await self._request(
            "POST", f"/2/users/{uid}/retweets",
            json_body={"tweet_id": tid},
            audit_action="repost", audit_tweet_id=tid,
        )
        result = data.get("data") or data
        if not isinstance(result, dict) or result.get("retweeted") is not True:
            raise XApiError(
                "X did not confirm the repost. Outcome unknown; verify on X.",
                outcome="unknown",
            )
        return tid

    async def delete_tweet(self, tweet_id: str) -> dict[str, Any]:
        tid = str(tweet_id).strip()
        data = await self._request(
            "DELETE", f"/2/tweets/{tid}",
            audit_action="delete", audit_tweet_id=tid,
        )
        result = data.get("data") or data
        if not isinstance(result, dict) or result.get("deleted") is not True:
            raise XApiError("X did not confirm deletion. Outcome unknown; verify on X.", outcome="unknown")
        return result
