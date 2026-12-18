"""Telegram Adapter — Manual getUpdates polling with jitter + webhook ingress.

Headless: pure polling against the Telegram Bot API.
No webhooks required, no aiogram Dispatcher, no public IP needed.
Full control over poll timing, jitter, and rate-limit handling.

An optional webhook ingress router is available via telegram_webhook_router()
for deployments with a public URL. Both polling and webhook
feed into the same asyncio.Queue — the Brain sees no difference.

All incoming messages are normalized to IncomingMessage with context_metadata
carrying raw Telegram IDs so the Brain never imports Telegram-specific code.

Voice messages are transcribed via a configurable STT provider (openai, local,
groq) and injected into the agent pipeline as text. If STT is not configured,
the user receives a fallback message.

Configuration (kazma.yaml):
    connectors:
      telegram:
        token: "123456:ABC-DEF..."
        allowed_users: []       # optional whitelist of Telegram user IDs
        parse_mode: "Markdown"  # default parse_mode for replies
    gateway:
      voice:
        enabled: false          # enable voice transcription
        provider: openai        # openai | local | groq
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from kazma_gateway.gateway import (
    Attachment,
    BaseAdapter,
    IncomingMessage,
    OutboundMessage,
    RateLimiter,
)
from kazma_gateway.adapters.telegram_receive import TELEGRAM_REASONS, message_of, update_kind, where_of
from kazma_gateway.receive_log import ReceiveLog, logged_text
from kazma_gateway.sender_rule import LINK_CODE, SenderGate
from kazma_core.http_tls import shared_ssl_context

logger = logging.getLogger(__name__)

__all__ = [
    "TelegramAdapter",
    "telegram_webhook_router",
]

_TELEGRAM_API = "https://api.telegram.org/bot{token}"

# Voice download size cap
MAX_VOICE_BYTES = 10 * 1024 * 1024  # 10 MB

# Generic media (photo/document/video) download cap. Telegram Bot API limits
# downloads to 20 MB, so we cap just below that.
MAX_MEDIA_BYTES = 19 * 1024 * 1024  # 19 MB

#: The groups whose join this process announced, newest last: at most this
#: many are remembered (``_announce_if_added_to_group``).
GROUP_ANNOUNCED_MAX = 512

# Rate-limit constants
_SEND_MAX_RETRIES = 3
_SEND_BASE_DELAY = 1.0  # base delay for exponential backoff on 429

# Emoji reaction map for setMessageReaction API
_EMOJI_MAP: dict[str, list[dict[str, str]]] = {
    "👀": [{"type": "emoji", "emoji": "👀"}],
    "✅": [{"type": "emoji", "emoji": "✅"}],
    "🎯": [{"type": "emoji", "emoji": "🎯"}],
    "❌": [{"type": "emoji", "emoji": "❌"}],
    "⏳": [{"type": "emoji", "emoji": "⏳"}],
    "": [],  # clear reaction
}


class TelegramAdapter(SenderGate, BaseAdapter):
    """Telegram Bot API adapter using manual getUpdates polling.

    Headless: direct HTTP polling — no webhooks, no aiogram Dispatcher,
    no ngrok, no public IP required.

    Every poll cycle includes a 1-3 second randomized jitter delay
    to prevent rate-limiting and API hammering (mandate requirement).

    Webhook ingress, when a public URL is available, goes through the
    module's ``telegram_webhook_router``, which resolves the running adapter
    on every request (a router bound to one instance, the removed
    ``create_webhook_router``, had no product caller: audit 2026-10-26
    AUD-080).

    Args:
        token:          Telegram Bot API token.
        allowed_users:  Whitelist of user IDs. Empty with ``allow_all=False``
                        (the default) answers only the owner's own ids Kazma
                        knows (``set_owner_ids``, ``sender_rule``) --
                        configure the list in Settings; ``allow_all=True``
                        (the open switch) accepts from all users.
        parse_mode:     Default parse_mode for outbound messages.
        poll_timeout:   Long-poll timeout in seconds for getUpdates (default 5).
        voice_enabled:  Whether to transcribe voice messages (default False).
        voice_provider: STT provider name ("openai", "local", "groq").
        stt_api_key:    API key for the STT provider (default from env).

    context_metadata keys (carried in every IncomingMessage):
        chat_id:    int — Telegram chat ID (group, private, channel)
        user_id:    int — Sender's user ID
        username:   str — Sender's username or first_name
        message_id: int — Telegram message ID (for reply threading)
        chat_type:  str — "private", "group", "supergroup", "channel"
    """

    name = "telegram"

    def __init__(
        self,
        token: str,
        allowed_users: list[int] | None = None,
        parse_mode: str = "Markdown",
        poll_timeout: int = 5,
        voice_enabled: bool = False,
        voice_provider: str = "openai",
        stt_api_key: str | None = None,
        tts_provider: str = "edgetts",
        tts_voice: str = "default",
        tts_output_format: str = "mp3",
        stt_language: str = "auto",
        webhook_secret: str | None = None,
        allow_all: bool = False,
    ) -> None:
        super().__init__()
        self._token = token
        self._api_base = _TELEGRAM_API.format(token=token)
        self._allowed_users = set(allowed_users or [])
        self._allow_all = allow_all
        self._parse_mode = parse_mode or ""
        self._poll_timeout = poll_timeout
        self._offset: int = 0
        self._http: httpx.AsyncClient | None = None
        self._rate_limiter = RateLimiter(max_per_second=30)
        # Queue ref stored for webhook ingress (set by start() in BaseAdapter)
        self._queue: asyncio.Queue[IncomingMessage] | None = None
        # Voice config
        self._voice_enabled = voice_enabled
        self._voice_provider = voice_provider
        self._stt_api_key = stt_api_key
        self._tts_provider = tts_provider
        self._tts_voice = tts_voice
        self._tts_output_format = tts_output_format
        self._stt_language = stt_language
        # Webhook secret token for validating webhook ingress (optional)
        self._webhook_secret = webhook_secret or ""
        # Strong refs for fire-and-forget tasks (see _spawn).
        self._bg_tasks: set[asyncio.Task] = set()
        # Per-chat update-processing chains (deep-audit 2026-08-19, #15c):
        # voice STT + media downloads run OFF the poll loop, serialized per
        # chat so same-chat message order is preserved (the handler's
        # per-thread lock processes turns in enqueue order). Maps chat_id →
        # the chat's tail task; strong refs by construction.
        self._chat_chains: dict[int, asyncio.Task] = {}
        # (chat_id, message_id) → monotonic. Telegram often delivers the
        # original message and then an edited_message with the same id —
        # that used to start a second graph turn and a second HITL card.
        self._seen_message_ids: dict[tuple[int, int], float] = {}
        # Offset-commit tracking (at-least-once delivery): ``self._offset``
        # is the COMMITTED mark — it only advances past an update once that
        # update's chain task finishes, so a crash between dispatch and
        # completion makes Telegram redeliver (it never redelivers past a
        # confirmed offset). Same-process redelivery while the offset lags
        # behind an in-flight chain is deduped twice: by
        # ``_unacked_updates`` at dispatch and by ``_seen_message_ids`` at
        # enqueue. Cross-restart redelivery is the accepted at-least-once
        # duplicate (the dedup sets are memory-only); Telegram's 24h
        # server-side update retention bounds the window.
        self._pending_updates: set[int] = set()   # dispatched, chain not finished
        self._unacked_updates: set[int] = set()   # dispatched, not yet committed
        self._max_seen_update_id: int = 0
        # The bot's own user id, from getMe (who joined a group, AUD-050).
        self._bot_user_id: int | None = None
        # What the connection received and why each unanswered message was
        # left (receive_log); the connector Test shows it.
        self._receive = ReceiveLog(TELEGRAM_REASONS)

    def diagnostics(self) -> dict[str, Any]:
        """The live receive record for the connector Test (plain data)."""
        return {**self._receive.snapshot(), **self.admission()}

    #: Drops that point at a setting to fix (a WARNING, throttled).
    _DROP_WARNINGS = frozenset({"no_allowlist", "queue_full", "voice_failed"})

    def _note_drop(self, reason: str, message: dict[str, Any] | None) -> None:
        """Record and say why a Telegram message was left."""
        m = message or {}
        chat = m.get("chat") or {}
        record = self._receive.drop(
            reason,
            message_id=f"{chat.get('id')}:{m.get('message_id')}" if m else None,
            author_id=(m.get("from") or {}).get("id"),
            channel_id=chat.get("id"),
            where=where_of(m) if m else None,
            person=not (m.get("from") or {}).get("is_bot"),
        )
        self._receive.log_drop(logger, "telegram", record, warn=self._DROP_WARNINGS)

    def set_allowed_users(self, user_ids: list[int] | set[int]) -> None:
        """Set the whitelist of allowed Telegram user IDs (public setter).

        This replaces direct assignment to the private ``_allowed_users``
        attribute from UI or configuration code.
        """
        self._allowed_users = set(user_ids)

    def _sender_refusal(self, message: dict[str, Any]) -> str:
        """The drop reason for *message*'s sender, or ``""`` when allowed.

        The one sender rule (``sender_rule``), read from the raw message so it
        runs before any download or transcription.
        """
        return self.sender_refusal((message.get("from") or {}).get("id", 0))

    def _link_code(self, message: dict[str, Any]) -> bool:
        """Whether *message* was a code to link a Kazma account (S3-01), now
        handed to the link flow and recorded. Never a forwarded message
        (someone else's words), nor a command addressed to another bot."""
        from kazma_core.agent.command_catalog import normalize_telegram_command

        from kazma_gateway.forwarded import telegram_forward_origin

        said = message.get("text")
        if not isinstance(said, str) or telegram_forward_origin(message) is not None:
            return False
        said = normalize_telegram_command(said, getattr(self, "_bot_username", ""))
        chat = message.get("chat") or {}
        if not self.link_attempted(
            (message.get("from") or {}).get("id"), said,
            direct=chat.get("type") == "private",
            target_id=f"telegram:{chat.get('id')}",
            context_metadata={"chat_id": chat.get("id"), "parse_mode": ""},
        ):
            return False
        self._note_drop(LINK_CODE, message)
        return True

    def _refuse(self, reason: str, message: dict[str, Any], text: str | None = None) -> None:
        """Record why *message* was left and, for a stranger in a private
        chat, tell them once a day that this bot is private."""
        self._note_drop(reason, message)
        chat = message.get("chat") or {}
        said = text if text is not None else (message.get("text") or message.get("caption"))
        self.tell_refused_sender(
            reason,
            user_id=(message.get("from") or {}).get("id"),
            direct=chat.get("type") == "private",
            target_id=f"telegram:{chat.get('id')}",
            context_metadata={"chat_id": chat.get("id"), "parse_mode": ""},
            user_text=said,
        )

    async def start(
        self,
        queue: asyncio.Queue[IncomingMessage],
        shutdown_event: asyncio.Event,
    ) -> None:
        """Start the adapter and store queue reference for webhook ingress."""
        # Who it answers is said once, where it is built (chat_adapters).
        self._queue = queue
        await super().start(queue, shutdown_event)

    async def listen(
        self,
        queue: asyncio.Queue[IncomingMessage],
        shutdown_event: asyncio.Event,
    ) -> None:
        """Poll Telegram getUpdates in a loop with 1-3s jitter.

        Manual polling gives us full control over timing:
          - getUpdates with long-poll (5s timeout) reduces idle requests
          - Offset tracking ensures no message is processed twice
          - 1-3s randomized jitter between cycles (mandate requirement)
          - Clean exit on shutdown_event

        Args:
            queue:          The unified message bus.
            shutdown_event: Signals when to stop.
        """
        self._http = httpx.AsyncClient(
            base_url=self._api_base,
            timeout=httpx.Timeout(30.0, connect=5.0),
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            verify=shared_ssl_context(),
        )

        try:
            # ── Delete any pending webhook before polling ──────────────────
            # If a webhook was previously set (e.g. by the archived
            # telegram_bridge.py), getUpdates returns HTTP 409 Conflict for
            # every call and no messages are ever received.
            try:
                dw_resp = await self._http.post(
                    "/deleteWebhook",
                    json={"drop_pending_updates": False},
                )
                logger.info(
                    "[telegram] deleteWebhook called (status=%d)",
                    dw_resp.status_code,
                )
            except Exception as exc:
                logger.warning("[telegram] deleteWebhook failed — continuing: %s", exc)

            # ── Validate bot token via getMe ──────────────────────────────
            # If the token is wrong/expired/revoked, every getUpdates returns
            # 401. Validating up front prevents a silent "connected but dead"
            # state where the adapter reports healthy but never receives.
            try:
                me_resp = await self._http.get("/getMe")
                if me_resp.status_code != 200:
                    me_data = me_resp.json()
                    logger.error(
                        "[telegram] Bot token validation failed: %s",
                        me_data.get("description", "unknown error"),
                    )
                    self._receive.disconnected(
                        f"Telegram refused the bot token: {me_data.get('description', 'unknown error')}"
                    )
                    self._running = False
                    return
                bot_info = me_resp.json().get("result", {})
                self._bot_username = str(bot_info.get("username") or "")
                self._bot_user_id = bot_info.get("id")
                self._receive.extra.update(
                    bot_username=self._bot_username or None, bot_user_id=bot_info.get("id")
                )
                self._group_announced: OrderedDict[str, None] = OrderedDict()
                logger.info(
                    "[telegram] Connected as @%s (%s)",
                    bot_info.get("username", "unknown"),
                    bot_info.get("first_name", ""),
                )
            except Exception:
                logger.exception("[telegram] getMe failed — cannot validate bot token")
                self._receive.disconnected("Could not reach Telegram to check the bot token")
                self._running = False
                return

            # ── Register bot commands with Telegram (menu button) ──────
            await self._register_bot_commands()

            logger.info("[telegram] Starting getUpdates polling loop")
            self._receive.connected_now(new_session=True)

            while not shutdown_event.is_set():
                # ── Poll ────────────────────────────────────────────
                try:
                    updates = await self._poll()
                    self._receive.alive()
                except asyncio.CancelledError:
                    raise
                except httpx.TimeoutException:
                    # Normal for long-poll — just jitter and retry
                    if await self.jitter_sleep(shutdown_event):
                        break
                    continue
                except httpx.ConnectError:
                    logger.warning("[telegram] Connection failed — retrying after jitter")
                    self._receive.problem("Could not reach Telegram (connection failed); retrying")
                    if await self.jitter_sleep(shutdown_event):
                        break
                    continue
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 409:
                        # 409 Conflict — another process is polling this bot.
                        logger.error(
                            "[telegram] 409 Conflict — another process is polling this bot. "
                            "Stopping adapter. Stop the other process or use a different bot token.",
                        )
                        self._receive.disconnected(
                            "Another program is collecting this bot's messages (Telegram answered "
                            "409 Conflict), so Kazma stopped. Stop that program -- or give it its "
                            "own bot -- then restart Kazma."
                        )
                        self._running = False
                        break
                    # Log status + response text without the full exception
                    # string (which contains the URL with the bot token)
                    try:
                        err_body = exc.response.text[:300]
                    except Exception:
                        err_body = "<unreadable>"
                    # Telegram's own outage (5xx) or rate limit (429) passes by
                    # itself: a WARNING. The daily digest lists ERROR lines as
                    # needing attention, and live logged Telegram's 502s there
                    # (2026-11-08/09). A refusal of this bot (401, 403, 404) is
                    # the owner's to fix: an ERROR.
                    status = exc.response.status_code
                    logger.log(logging.WARNING if status == 429 or status >= 500 else logging.ERROR,
                               "[telegram] HTTP %d polling error: %s", status, err_body)
                    self._receive.problem(f"Telegram answered HTTP {exc.response.status_code} while Kazma polled")

                    # 429: respect Telegram's retry_after parameter instead
                    # of the default 1-3s jitter (which causes double-429s).
                    if exc.response.status_code == 429:
                        retry_after = 5  # safe default
                        try:
                            body = exc.response.json()
                            retry_after = int(
                                body.get("parameters", {}).get("retry_after", 5)
                            )
                        except Exception:
                            pass
                        logger.info("[telegram] 429 rate limit — backing off %ds", retry_after)
                        try:
                            await asyncio.wait_for(
                                shutdown_event.wait(), timeout=float(retry_after)
                            )
                            break  # shutdown signaled during backoff
                        except asyncio.TimeoutError:
                            pass  # backoff elapsed, resume polling
                        continue

                    if await self.jitter_sleep(shutdown_event):
                        break
                    continue
                except Exception as poll_exc:
                    logger.error("[telegram] Poll error: %s: %s", type(poll_exc).__name__, str(poll_exc)[:200])
                    if await self.jitter_sleep(shutdown_event):
                        break
                    continue

                # ── Process updates ─────────────────────────────────
                for update in updates:
                    if shutdown_event.is_set():
                        break

                    try:
                        self._dispatch_update(update, queue)
                    except Exception:
                        logger.exception(
                            "[telegram] Error dispatching update %s",
                            update.get("update_id", "?"),
                        )
                        continue

                # ── Jitter (mandatory 1-3s delay) ───────────────────
                if await self.jitter_sleep(shutdown_event):
                    break

        finally:
            if self._http:
                await self._http.aclose()
                self._http = None
            self._running = False
            self._receive.disconnected()
            logger.info("[telegram] Polling stopped")

    def _dispatch_update(self, update: dict, queue: asyncio.Queue) -> bool:
        """Hand one update to its processing, whichever way it arrived.

        The ONE entry for an update: the polling loop and the webhook route
        both call it (audit 2026-10-26 AUD-065). The webhook used to parse
        the update itself, so it skipped the redelivery dedupe, the
        ``/cmd@otherbot`` normalization, the receive record and callback
        queries -- HITL buttons did nothing in webhook mode. Returns False
        for an update already dispatched and not yet committed.
        """
        try:
            update_id = int(update.get("update_id", 0) or 0)
        except (TypeError, ValueError):
            update_id = 0
        # The commit mark (_on_update_done) is bounded by the highest id
        # seen; polling records it in _poll, a webhook update only here.
        if update_id > self._max_seen_update_id:
            self._max_seen_update_id = update_id
        # While the committed offset lags behind an in-flight chain,
        # Telegram redelivers every unconfirmed update (each poll, or a
        # webhook retry) — skip ids we already dispatched but have not
        # committed yet.
        if update_id and update_id in self._unacked_updates:
            return False

        # Handle inline keyboard callbacks
        if "callback_query" in update:
            cb_task = self._spawn(self._handle_callback_query(update["callback_query"]))
            self._track_update(update_id, cb_task)
            return True

        # Offload per-update processing off the poll loop (deep-audit
        # 2026-08-19, finding #15c): voice STT and media downloads can take
        # seconds — processed inline they stalled every subsequent Telegram
        # update. Serialized PER CHAT so same-chat message order is
        # preserved; different chats proceed concurrently.
        self._dispatch_update_to_chain(update, queue)
        return True

    def _dispatch_update_to_chain(
        self, update: dict, queue: asyncio.Queue
    ) -> None:
        """Spawn update processing on its chat's serialization chain."""
        message = (
            update.get("message")
            or update.get("channel_post")
            or update.get("edited_message")
        )
        chat_id = 0
        try:
            if message:
                chat_id = int(message.get("chat", {}).get("id", 0) or 0)
        except Exception:
            chat_id = 0
        try:
            update_id = int(update.get("update_id", 0) or 0)
        except (TypeError, ValueError):
            update_id = 0
        if update_id and update_id in self._unacked_updates:
            # Redelivery of an uncommitted update (Telegram resends
            # everything ≥ committed+1 while an earlier chain is still
            # running) — already dispatched, skip.
            return
        if not chat_id:
            # No chat identity (rare/unknown update shapes) — process
            # unchained but still off the poll loop.
            self._track_update(
                update_id, self._spawn(self._process_update(update, queue))
            )
            return
        prev = self._chat_chains.get(chat_id)
        task = asyncio.create_task(
            self._process_update_chained(prev, chat_id, update, queue),
            name=f"tg-update:{chat_id}:{update.get('update_id', '?')}",
        )
        self._chat_chains[chat_id] = task
        self._track_update(update_id, task)

    def _track_update(self, update_id: int, task: asyncio.Task) -> None:
        """Register a dispatched update so its offset commits on completion.

        Both chained and unchained dispatch paths funnel through here —
        the committed offset never passes an update whose task has not
        finished.
        """
        if not update_id:
            return
        self._unacked_updates.add(update_id)
        self._pending_updates.add(update_id)
        task.add_done_callback(
            lambda t, uid=update_id: self._on_update_done(uid, t)
        )

    def _on_update_done(self, update_id: int, task: asyncio.Task) -> None:
        """Commit the getUpdates offset past finished update tasks.

        Advances ``self._offset`` to the highest update_id with no
        unfinished predecessor. A task that RAISED still commits —
        redelivering an already-failing handler would poison-loop — but is
        logged at warning. A still-running earlier update holds the mark so a
        crash redelivers everything uncommitted (at-least-once).

        This used to walk ``self._offset + 1`` upward one integer at a time
        until it reached ``_max_seen_update_id``. ``self._offset`` starts at 0
        on every boot and a Telegram ``update_id`` is a ~10-digit number, so
        the FIRST message after any restart entered a tight loop of hundreds
        of millions of iterations -- synchronously, inside a done-callback,
        on the event loop.

        On 2026-08-30 that froze Kazma completely: no logs, not even uvicorn
        recording the health probes arriving, until the guard killed the
        process. Which meant the offset never committed, so Telegram
        redelivered the same update on the next boot, which froze it again.
        Four restarts, one short of the guard's crash-loop cooldown. Stack
        dumps caught it still inside this loop at 15s, 45s and 106s.

        The ids we care about are the ones we have actually seen -- a handful
        -- not every integer below them. So the mark moves by set arithmetic
        instead, which is O(pending) and cannot depend on how large Telegram's
        counter happens to be.
        """
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                logger.warning(
                    "[telegram] Update %d processing failed (%s: %s) — "
                    "committing offset to avoid redelivery loop",
                    update_id,
                    type(exc).__name__,
                    str(exc)[:200],
                )
        self._pending_updates.discard(update_id)
        # Everything strictly below the oldest still-running update is safe to
        # commit; with nothing running, everything seen is safe.
        limit = (
            min(self._pending_updates) - 1
            if self._pending_updates
            else self._max_seen_update_id
        )
        if limit > self._offset:
            self._offset = limit
            self._unacked_updates = {
                uid for uid in self._unacked_updates if uid > limit
            }

    async def _process_update_chained(
        self,
        prev: asyncio.Task | None,
        chat_id: int,
        update: dict,
        queue: asyncio.Queue,
    ) -> None:
        try:
            if prev is not None:
                try:
                    await prev
                except Exception:
                    pass  # the previous update logged its own error
            await self._process_update(update, queue)
        finally:
            if self._chat_chains.get(chat_id) is asyncio.current_task():
                self._chat_chains.pop(chat_id, None)

    async def _process_update(self, update: dict, queue: asyncio.Queue) -> None:
        """Parse, gate, and enqueue a single Telegram update.

        Extracted from the poll loop (deep-audit 2026-08-19, #15c) so it can
        run on a per-chat chain task instead of blocking getUpdates.
        """
        self._receive.event(update_kind(update))
        message = message_of(update)
        if message is not None:
            sender = message.get("from") or {}
            self._receive.message(
                f"{(message.get('chat') or {}).get('id')}:{message.get('message_id')}",
                author_id=sender.get("id"),
                person=not sender.get("is_bot"),
                where=where_of(message),
            )
        try:
            # Group discovery (2026-09-03): when the bot is added to a
            # group (or a group is created with it), announce the group's
            # chat id right there. Group ids (-100…) are otherwise nearly
            # impossible to find, which blocked "add a telegram group" as
            # an alerts/swarm-output target. Best-effort: never blocks the
            # normal message path.
            try:
                await self._announce_if_added_to_group(update)
            except Exception:
                logger.debug("[telegram] group-add announce skipped", exc_info=True)

            # Who sent it, BEFORE anything is read: _read_message downloads a
            # file or photo and transcribes a voice note (a paid speech-to-text
            # call), and it ran for every sender, allowed or not (security
            # audit 2026-11-10). The sender is the message's own `from`, the
            # id the check after the read uses too.
            if message is not None:
                # A link code (Spaces S3-01) is answered by the link flow,
                # before the sender rule: its sender is not linked yet.
                if self._link_code(message):
                    return
                refusal = self._sender_refusal(message)
                if refusal:
                    self._refuse(refusal, message)
                    return

            # Voice notes (download + transcribe), files and photos, then text.
            msg = await self._read_message(update, message)
            if msg is None:
                return
            # A forwarded message is someone else's words: fenced as data,
            # never the person's own (kazma_gateway/forwarded.py), and never
            # a command.
            from kazma_gateway.forwarded import forwarded_text, telegram_forward_origin

            origin = telegram_forward_origin(message or {})
            said = ((message or {}).get("text") or (message or {}).get("caption")
                    or msg.context_metadata.get("voice_transcribed"))
            if origin is not None and said and msg.text:
                msg.text = forwarded_text(msg.text, origin)

            from kazma_core.agent.command_catalog import normalize_telegram_command

            normalized = normalize_telegram_command(msg.text or "", getattr(self, "_bot_username", ""))
            if normalized is None:
                self._note_drop("other_bot", message)
                return
            msg.text = normalized
            msg.context_metadata["bot_username"] = getattr(self, "_bot_username", "")
            # The parsed message is held to the same rule (sender_rule).
            refusal = self.sender_refusal(msg.context_metadata.get("user_id", 0))
            if refusal:
                self._refuse(refusal, message or {}, msg.text)
                return

            msg_key = f"{msg.context_metadata.get('chat_id')}:{msg.context_metadata.get('message_id')}"
            if self._already_seen_message(msg):
                logger.info(
                    "[telegram] Skipping duplicate/edit of message_id=%s chat=%s",
                    msg.context_metadata.get("message_id"),
                    msg.context_metadata.get("chat_id"),
                )
                self._receive.drop(
                    "duplicate",
                    message_id=msg_key,
                    author_id=msg.context_metadata.get("user_id"),
                    channel_id=msg.context_metadata.get("chat_id"),
                )
                return

            try:
                # The record's id for it, so a message the gateway leaves (its
                # flood guard) is recorded under the same id.
                msg.context_metadata["receive_key"] = msg_key
                queue.put_nowait(msg)
                self._receive.note_passed_on(msg_key)
                logger.info(
                    "[telegram] Enqueued from %s (chat=%d): %s",
                    msg.context_metadata.get("username", "?"),
                    msg.context_metadata.get("chat_id", 0),
                    logged_text(msg.text),
                )
                # Fire 👀 reaction on the user's message
                if msg.context_metadata.get("message_id"):
                    self._spawn(
                        self._set_reaction(
                            msg.context_metadata["chat_id"],
                            msg.context_metadata["message_id"],
                            "👀",
                        )
                    )
            except asyncio.QueueFull:
                chat_id = int(msg.context_metadata.get("chat_id", 0) or 0)
                logger.warning(
                    "[telegram] Queue full — dropping message from chat=%d",
                    chat_id,
                )
                self._receive.drop(
                    "queue_full",
                    message_id=msg_key,
                    author_id=msg.context_metadata.get("user_id"),
                    channel_id=chat_id,
                )
                # The user saw their message "delivered" — tell them it was
                # dropped instead of leaving them staring at silence. Direct
                # send (deliberately bypasses the full queue); failure to
                # notify escalates to ERROR so the drop is never silent.
                if chat_id:
                    try:
                        http = self._ensure_http()
                        from kazma_gateway import outbound_flags

                        await http.post(
                            "/sendMessage",
                            json=outbound_flags.telegram({
                                "chat_id": chat_id,
                                "text": "⚠️ Busy — message dropped, please resend.",
                            }),
                        )
                    except Exception:
                        logger.error(
                            "[telegram] Queue full — dropped message from "
                            "chat=%d and busy notice failed to send",
                            chat_id,
                        )
        except Exception:
            logger.exception(
                "[telegram] Error processing update %s",
                update.get("update_id", "?"),
            )
            if message is not None:
                self._receive.drop(
                    "processing_failed",
                    message_id=f"{(message.get('chat') or {}).get('id')}:{message.get('message_id')}",
                    author_id=(message.get("from") or {}).get("id"),
                )

    def _already_seen_message(self, msg: IncomingMessage) -> bool:
        """True if this (chat_id, message_id) was already enqueued recently."""
        meta = msg.context_metadata or {}
        try:
            chat_id = int(meta.get("chat_id") or 0)
            message_id = int(meta.get("message_id") or 0)
        except (TypeError, ValueError):
            return False
        if not chat_id or not message_id:
            return False
        now = time.monotonic()
        cutoff = now - 900.0
        if len(self._seen_message_ids) > 400:
            self._seen_message_ids = {
                k: v for k, v in self._seen_message_ids.items() if v > cutoff
            }
        key = (chat_id, message_id)
        if key in self._seen_message_ids:
            return True
        self._seen_message_ids[key] = now
        return False

    def _spawn(self, coro: Any) -> asyncio.Task:
        """Fire-and-forget with a strong reference.

        The event loop keeps only weak refs to tasks; an unheld task can be
        garbage-collected mid-execution (intermittent missing reactions /
        unanswered callback queries). Held here until done.
        """
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    def _ensure_http(self) -> httpx.AsyncClient:
        """Return the shared API client, recreating it when missing or closed.

        Post-shutdown callbacks (fire-and-forget sends racing stop()) used
        bare ``if not self._http`` re-creation: a client that was closed but
        not None'd was reused broken, and each re-creation replaced the prior
        one without closing it. Centralizing here makes the lifecycle
        is_closed-aware and single-owner (audit finding).
        """
        if self._http is not None and not getattr(self._http, "is_closed", False):
            return self._http
        self._http = None  # drop a stale/closed client
        self._http = httpx.AsyncClient(
            base_url=self._api_base,
            timeout=httpx.Timeout(30.0, connect=5.0),
            # Preserve the connection cap from the original constructor (10/5)
            # rather than httpx's default (100/20) — Telegram polling keeps a
            # single long-lived connection; a tighter pool catches leaks
            # (audit finding: _ensure_http had silently widened the pool).
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )
        return self._http

    async def _poll(self) -> list[dict[str, Any]]:
        """Execute a single getUpdates call with long-poll.

        Uses Telegram's built-in long-polling (timeout parameter)
        to reduce idle requests. The offset CONFIRMS only the committed
        prefix (committed + 1): updates whose chain tasks have not
        finished are redelivered by Telegram on later polls — deduped at
        dispatch via ``_unacked_updates`` — so a crash between dispatch
        and chain completion redelivers them instead of losing them.

        Returns:
            List of Telegram Update objects.
        """
        if self._http is None:
            raise RuntimeError("HTTP client not initialized")

        params: dict[str, Any] = {"timeout": self._poll_timeout}
        if self._offset:
            params["offset"] = self._offset + 1

        resp = await self._http.get(
            "/getUpdates",
            params=params,
        )
        resp.raise_for_status()
        data = resp.json()

        if not data.get("ok"):
            logger.error("[telegram] getUpdates returned ok=false: %s", data)
            return []

        updates = data.get("result", [])
        for update in updates:
            try:
                uid = int(update.get("update_id", 0) or 0)
            except (TypeError, ValueError):
                uid = 0
            if uid > self._max_seen_update_id:
                self._max_seen_update_id = uid
        return updates

    def _parse_update(self, update: dict[str, Any]) -> IncomingMessage | None:
        """Parse a Telegram Update into an IncomingMessage (text/caption)."""
        from kazma_gateway.adapters.telegram_parse import parse_text_update

        return parse_text_update(update)

    async def _read_message(
        self, update: dict[str, Any], message: dict[str, Any] | None
    ) -> IncomingMessage | None:
        """The message *update* carries, its voice note or file included.

        A voice note or file is read before the text. Telegram puts the words
        sent with a file in its ``caption``, and the text parser took a
        caption for a plain message: a captioned document or photo reached
        the agent without its file (live 2026-11-01, "Keep this file as
        reference" sent with a .docx; the agent searched the disk for it and
        said it never arrived). Records why a message is left, and returns
        None for it.
        """
        from kazma_gateway.adapters.telegram_parse import (
            is_edit_only,
            message_metadata,
            sender_id_of,
        )

        if message is None:
            return None
        if is_edit_only(update):
            self._note_drop("duplicate", message)
            return None
        caption = (message.get("caption") or "").strip()
        from kazma_gateway.forwarded import telegram_forward_origin
        from kazma_gateway.guide_command import help_as_typed

        if help_as_typed(message.get("text") or caption, forwarded=telegram_forward_origin(message) is not None):
            # A typed Help request: its words alone, its file or voice note
            # never read (guide_command.help_as_typed).
            msg = self._parse_update(update)
            if msg is None:
                self._note_drop("unsupported", message)
            return msg
        if self.detect_voice_message(message):
            # The sender's "Images and voice" first (People): with it off
            # nothing is downloaded or transcribed, they are told once, and
            # the note is not handed on (voice_helpers.voice_refusal).
            from kazma_gateway.adapters.voice_helpers import VOICE_OFF, tell_voice_off, voice_refused

            words = await voice_refused("telegram", (message.get("from") or {}).get("id"), caption)
            if words:
                self._note_drop(VOICE_OFF, message)
                await tell_voice_off(self, f"telegram:{(message.get('chat') or {}).get('id')}",
                                     {**message_metadata(update, message), "parse_mode": ""}, words)
                return None
            transcript = await self._handle_voice_message(message)
            if transcript is not None:
                meta = message_metadata(update, message)
                meta["voice_transcribed"] = True
                return IncomingMessage(
                    platform="telegram",
                    sender_id=sender_id_of(meta),
                    text=f"{caption}\n\n{transcript}" if caption else transcript,
                    context_metadata=meta,
                )
            if not caption:
                self._note_drop("voice_failed", message)
                return None
            # An audio file that could not be transcribed still reaches the
            # agent as a file, with the words sent with it.
        if self._detect_media_message(message):
            msg = await self._handle_media_message(message, update)
            if msg is None:
                self._note_drop("media_failed", message)
            return msg
        msg = self._parse_update(update)
        if msg is None:
            # A sticker, a poll, a contact: nothing Kazma reads.
            self._note_drop("unsupported", message)
        elif "voice" in message:
            msg.text = f"{msg.text}\n\n[A voice note was sent with this message and could not be transcribed.]"
        return msg

    # --- Voice message transcription ---------------------------------

    @staticmethod
    def detect_voice_message(message: dict[str, Any]) -> bool:
        """Check if a Telegram message contains a voice or audio file."""
        from kazma_gateway.adapters.telegram_stt import detect_voice_message as _detect

        return _detect(message)

    async def download_voice_file(self, file_id: str) -> bytes | None:
        """Download a voice/audio file from Telegram using getFile."""
        if self._http is None:
            raise RuntimeError("HTTP client not initialized -- adapter not started")
        try:
            resp = await self._http.get(
                "/getFile",
                params={"file_id": file_id},
            )
            resp.raise_for_status()
            data = resp.json()
            if not data.get("ok"):
                logger.error("[telegram] getFile returned ok=false")
                return None
            file_path = data["result"].get("file_path")
            if not file_path:
                logger.error("[telegram] No file_path in getFile response")
                return None
            file_url = f"https://api.telegram.org/file/bot{self._token}/{file_path}"
            from kazma_gateway.adapters.downloads import bounded_download

            body = await bounded_download(self._http, file_url, MAX_VOICE_BYTES)
            logger.info("[telegram] Downloaded voice file (%d bytes)", len(body))
            return body
        except httpx.HTTPStatusError as exc:
            # Neither URL nor remote body: either can echo the bot credential.
            logger.error("[telegram] HTTP %d downloading voice file", exc.response.status_code)
            return None
        except Exception as exc:
            logger.error("[telegram] Failed to download voice file: %s", type(exc).__name__)
            return None

    # --- Generic media (photo/document/video) -------------------------

    # Telegram media key → coarse kind + the size-ordered array to pick from.
    # `photo` is a size-ordered array (smallest→largest); pick the largest.
    # `document`/`video`/`animation`/`audio` are single objects with file_id.
    _MEDIA_KEYS: dict[str, str] = {
        "photo": "image",
        "document": "file",
        "video": "video",
        "animation": "video",
        "audio": "audio",
    }

    def _detect_media_message(self, message: dict[str, Any]) -> bool:
        """Return True if *message* carries a downloadable media payload."""
        return any(key in message for key in self._MEDIA_KEYS)

    async def _download_media_file(self, file_id: str) -> bytes | None:
        """Download any Telegram file by ``file_id`` (reuses the getFile flow).

        Capped at :data:`MAX_MEDIA_BYTES`. Returns raw bytes or None on error.
        """
        if self._http is None:
            raise RuntimeError("HTTP client not initialized -- adapter not started")
        try:
            resp = await self._http.get("/getFile", params={"file_id": file_id})
            resp.raise_for_status()
            data = resp.json()
            if not data.get("ok"):
                logger.error("[telegram] getFile ok=false for media")
                return None
            file_path = data["result"].get("file_path")
            if not file_path:
                return None
            file_url = f"https://api.telegram.org/file/bot{self._token}/{file_path}"
            from kazma_gateway.adapters.downloads import bounded_download

            body = await bounded_download(self._http, file_url, MAX_MEDIA_BYTES)
            logger.info("[telegram] Downloaded media file (%d bytes)", len(body))
            return body
        except Exception as exc:
            logger.error("[telegram] media download failed: %s", type(exc).__name__)
            return None

    async def _handle_media_message(
        self, message: dict[str, Any], update: dict[str, Any] | None = None
    ) -> IncomingMessage | None:
        """Download a media payload and build an :class:`IncomingMessage`.

        Captures photo / document / video / animation / audio. Caption (if
        any) becomes the message text; otherwise a minimal ``[image]`` /
        ``[file]`` placeholder keeps downstream ``if msg.text`` guards from
        skipping the turn. Images become vision attachments; everything
        else is attached as a file (the builder persists + references it).
        """
        # Pick the first present media key by priority order.
        media_kind: str | None = None
        for key in ("photo", "document", "video", "animation", "audio"):
            if key in message:
                media_kind = self._MEDIA_KEYS[key]
                payload = message[key]
                break
        else:
            return None

        # Resolve a file_id + filename + mime.
        file_id = ""
        filename = ""
        mime = ""
        if media_kind == "image":
            # photo is an array of PhotoSize; largest is last.
            sizes = payload  # type: ignore[assignment]
            if not isinstance(sizes, list) or not sizes:
                return None
            largest = sizes[-1]
            file_id = largest.get("file_id", "")
            mime = "image/jpeg"  # Telegram photos are JPEG
            filename = f"photo_{largest.get('file_unique_id', 'tg')}.jpg"
        else:
            file_id = payload.get("file_id", "")
            mime = payload.get("mime_type", "") or "application/octet-stream"
            filename = payload.get("file_name", "") or f"{media_kind}_{file_id[:8]}"

        if not file_id:
            return None

        data = await self._download_media_file(file_id)
        if data is None:
            return None

        from kazma_gateway.adapters.telegram_parse import message_metadata, sender_id_of

        caption = (message.get("caption") or "").strip()
        meta = message_metadata(update or {}, message)
        meta["media"] = True
        text = caption or f"[{media_kind}]"
        attachment = Attachment(
            kind=media_kind,
            mime=mime,
            filename=filename,
            data=data,
            meta={"file_id": file_id, "source": "telegram"},
        )
        logger.info(
            "[telegram] media attached: %s (%s, %d bytes) thread=%s",
            filename, mime, len(data), meta["chat_id"],
        )
        return IncomingMessage(
            platform="telegram",
            sender_id=sender_id_of(meta),
            text=text,
            attachments=[attachment],
            context_metadata=meta,
        )

    def _live_voice_settings(self) -> dict[str, str | bool]:
        """Read voice settings from ConfigStore (Settings UI) with ctor fallbacks.

        Voice is a separate subsystem from LLM providers. Settings saved in the
        Web UI land in ConfigStore; boot-time yaml/ctor values are defaults only.
        """
        out: dict[str, str | bool] = {
            "enabled": bool(self._voice_enabled),
            "tts_reply": True,
            "stt_provider": self._voice_provider,
            "stt_language": self._stt_language,
            "tts_provider": self._tts_provider,
            "tts_voice": self._tts_voice,
            "tts_output_format": self._tts_output_format,
        }
        try:
            from kazma_core.config_store import get_config_store

            def _as_bool(val: object, default: bool = False) -> bool:
                if val is None:
                    return default
                if isinstance(val, bool):
                    return val
                return str(val).strip().lower() in ("1", "true", "yes", "on")

            cs = get_config_store()
            enabled = cs.get("voice.enabled")
            if enabled is not None:
                out["enabled"] = _as_bool(enabled, default=bool(out["enabled"]))
            tts_reply = cs.get("voice.tts_reply")
            if tts_reply is not None:
                out["tts_reply"] = _as_bool(tts_reply, default=True)
            for key, attr in (
                ("voice.stt_provider", "stt_provider"),
                ("voice.stt_language", "stt_language"),
                ("voice.tts_provider", "tts_provider"),
                ("voice.tts_voice", "tts_voice"),
                ("voice.tts_output_format", "tts_output_format"),
            ):
                val = cs.get(key)
                if val is not None and str(val).strip() and str(val).strip().lower() != "none":
                    out[attr] = str(val).strip()
        except Exception:
            logger.debug("[telegram] live voice settings unavailable", exc_info=True)
        return out

    async def transcribe_voice(self, audio_bytes: bytes) -> str | None:
        """Transcribe audio bytes using the configured STT provider."""
        from kazma_core.voice.stt import transcribe

        cfg = await asyncio.to_thread(self._live_voice_settings)
        return await transcribe(
            audio_bytes,
            provider=str(cfg["stt_provider"]),
            language=str(cfg["stt_language"]),
            api_key=self._stt_api_key,
        )

    async def synthesize_reply(self, text: str) -> bytes | None:
        """Synthesize text to audio using the configured TTS provider."""
        from kazma_core.voice.tts import synthesize

        cfg = await asyncio.to_thread(self._live_voice_settings)
        return await synthesize(
            text,
            provider=str(cfg["tts_provider"]),
            voice=str(cfg["tts_voice"]),
            output_format=str(cfg["tts_output_format"]),
        )

    async def send_voice_reply(self, chat_id: int, audio_bytes: bytes, reply_to: int | None = None) -> bool:
        """Send an audio voice message to a Telegram chat."""
        if not self._http:
            return False
        try:
            from kazma_core.voice.audio_format import audio_label

            ext, mime = audio_label(audio_bytes, str((await asyncio.to_thread(self._live_voice_settings)).get("tts_output_format") or ""))
            files = {"voice": (f"reply.{ext}", audio_bytes, mime)}
            data: dict[str, Any] = {"chat_id": chat_id}
            if reply_to:
                data["reply_to_message_id"] = reply_to
            resp = await self._http.post(
                "/sendVoice",
                files=files,
                data=data,
            )
            if resp.status_code == 200:
                logger.info("[telegram] Voice reply sent to %d (%d bytes)", chat_id, len(audio_bytes))
                return True
            logger.warning("[telegram] sendVoice failed: %d", resp.status_code)
            return False
        except Exception:
            logger.exception("[telegram] sendVoice failed")
            return False

    async def _send_tts_reply(self, chat_id: int, text: str, reply_to: int | None = None) -> None:
        """Synthesize and send a voice reply after a text response.

        Strips markdown/HTML from the text before synthesis so the TTS
        engine gets clean spoken text. Gated by ``voice.enabled`` and
        ``voice.tts_reply`` (Settings → Voice).
        """
        cfg = await asyncio.to_thread(self._live_voice_settings)
        if not text or not cfg.get("enabled") or not cfg.get("tts_reply", True):
            return
        try:
            # Strip markdown/HTML for clean TTS input
            import re
            clean = re.sub(r"`[^`]*`", "", text)  # inline code
            clean = re.sub(r"```.*?```", "", clean, flags=re.DOTALL)  # code blocks
            clean = re.sub(r"[*_~]+", "", clean)  # bold/italic/strike
            # Neither a tag nor a link holds its own opener: from every "<" or
            # "[" the old patterns read the rest of the reply (quadratic).
            clean = re.sub(r"<[^<>]+>", "", clean)  # HTML tags
            clean = re.sub(r"\[([^\][]+)\]\([^)[]+\)", r"\1", clean)  # links → text
            clean = clean.strip()
            if not clean or len(clean) < 5:
                return
            # Truncate very long responses for TTS
            if len(clean) > 2000:
                clean = clean[:2000] + "... (truncated)"
            audio = await self.synthesize_reply(clean)
            if audio:
                await self.send_voice_reply(chat_id, audio, reply_to=reply_to)
            else:
                # The text reply went out; its voice did not. Said where the
                # owner looks (FA-248: Microsoft refused the default provider
                # for weeks and this said nothing above DEBUG).
                from kazma_core.voice.tts import get_last_error

                logger.warning("[telegram] voice reply not sent (the text was): %s",
                               get_last_error() or "the TTS provider returned no audio")
        except Exception:
            logger.warning("[telegram] voice reply failed (the text reply was sent)", exc_info=True)

    async def _handle_voice_message(self, message: dict[str, Any]) -> str | None:
        """Full voice pipeline: detect -> download -> transcribe -> return text."""
        voice_obj = message.get("voice") or message.get("audio")
        if not voice_obj:
            return None
        if not (await asyncio.to_thread(self._live_voice_settings)).get("enabled"):
            return None
        file_id = voice_obj.get("file_id")
        if not file_id:
            logger.warning("[telegram] Voice message has no file_id")
            return None
        audio_bytes = await self.download_voice_file(file_id)
        if not audio_bytes:
            return None
        transcription = await self.transcribe_voice(audio_bytes)
        if not transcription:
            chat_id = message.get("chat", {}).get("id")
            if chat_id:
                try:
                    if self._http is not None:
                        from kazma_gateway import outbound_flags

                        await self._http.post(
                            "/sendMessage",
                            json=outbound_flags.telegram({
                                "chat_id": chat_id,
                                "text": "Voice received but transcription is unavailable. Please configure an STT provider (openai/groq) or type your message.",
                            }),
                        )
                except Exception:
                    logger.debug("[telegram] Failed to send voice fallback message")
            return None
        return transcription

    # ── Typing indicator (fire-and-forget) ──────────────────────────

    def _is_this_bot(self, member: dict[str, Any]) -> bool:
        """True when a joining member is Kazma's own bot.

        By its user id (getMe), else by its username when both are known
        (audit 2026-10-26 AUD-050): ``is_bot`` matched ANY bot added to a
        group, so another bot joining posted Kazma's setup text and the
        chat id there -- and an empty username on both sides matched too.
        """
        me_id = getattr(self, "_bot_user_id", None)
        if me_id:
            try:
                return int(member.get("id") or 0) == int(me_id)
            except (TypeError, ValueError):
                return False
        me = str(getattr(self, "_bot_username", "") or "").lstrip("@").casefold()
        theirs = str(member.get("username") or "").lstrip("@").casefold()
        return bool(me) and theirs == me

    async def _announce_if_added_to_group(self, update: dict) -> None:
        """When the bot joins a group, post the group's chat id there.

        Group ids (-100…) are otherwise nearly impossible for an operator
        to find — this is what makes "add a Telegram group" as an
        alerts/swarm-output target actually usable (2026-09-03). Fired on
        ``group_chat_created`` or on ``new_chat_members`` containing this
        bot. Best-effort and idempotent per chat.
        """
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        chat_type = str(chat.get("type") or "")
        if chat_type not in ("group", "supergroup"):
            return
        added = bool(message.get("group_chat_created")) or bool(
            message.get("supergroup_chat_created")
        )
        if not added:
            members = message.get("new_chat_members") or []
            added = any(self._is_this_bot(m) for m in members)
        if not added:
            return
        chat_id = chat.get("id")
        if not chat_id:
            return
        key = f"tg:group-announced:{chat_id}"
        announced = getattr(self, "_group_announced", None)
        if not isinstance(announced, OrderedDict):
            announced = OrderedDict()
            self._group_announced = announced
        if key in announced:
            announced.move_to_end(key)
            return
        # Bounded: every group the bot is added to used to stay here for the
        # life of the process; the oldest is forgotten past the cap (and
        # announced once more if the bot joins it again).
        announced[key] = None
        while len(announced) > GROUP_ANNOUNCED_MAX:
            announced.popitem(last=False)
        text = (
            f"👋 Kazma here. This group's chat id:\n"
            f"`{chat_id}`\n\n"
            "For alerts: Settings → Alerts (the alerts group, the guard's "
            "chat). For swarm results: Settings → Providers & Connectors → "
            "Delivery & Routing. Or anywhere a target chat id is asked for.\n"
            "Note: for me to see ALL group messages (not just commands and "
            "replies), disable privacy mode via @BotFather → /setprivacy."
        )
        try:
            if self._http is not None:
                from kazma_gateway import outbound_flags

                await self._http.post(
                    "/sendMessage",
                    json=outbound_flags.telegram({"chat_id": chat_id, "text": text, "parse_mode": "Markdown"}),
                )
                logger.info(
                    "[telegram] Announced group chat id %s on join", chat_id
                )
        except Exception:
            logger.debug("[telegram] group-id announce send failed", exc_info=True)

    async def _trigger_typing(self, target_id: str) -> None:
        """Send a 'typing…' chat action to the user (fire-and-forget)."""
        chat_id = target_id.split(":", 1)[1] if ":" in target_id else target_id
        try:
            self._http = self._ensure_http()
            await self._http.post("/sendChatAction", json={"chat_id": chat_id, "action": "typing"})
        except Exception as exc:
            logger.debug("[telegram] typing indicator failed (fire-and-forget): %s", exc)

    # ── Emoji reactions ────────────────────────────────────────────

    async def _set_reaction(
        self,
        chat_id: int | str,
        message_id: int,
        emoji: str,
    ) -> None:
        """Set an emoji reaction on a Telegram message (fire-and-forget).

        Uses the setMessageReaction Bot API endpoint. Errors are logged
        at debug level but never propagate — reactions are cosmetic.

        Args:
            chat_id:    Telegram chat ID.
            message_id: Message ID to react to.
            emoji:      One of 👀, ✅, 🎯, ❌, ⏳, or "" to clear.
        """
        reaction = _EMOJI_MAP.get(emoji, [{"type": "emoji", "emoji": emoji}])
        try:
            self._http = self._ensure_http()
            resp = await self._http.post(
                "/setMessageReaction",
                json={
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "reaction": reaction,
                    "is_big": False,
                },
            )
            if resp.status_code != 200:
                logger.debug(
                    "[telegram] setMessageReaction %s failed (%d): %s",
                    emoji,
                    resp.status_code,
                    resp.text[:200],
                )
        except Exception:
            logger.debug("[telegram] setMessageReaction error (fire-and-forget)")

    # ── Callback query handling ────────────────────────────────────

    async def _answer_callback_query(
        self,
        callback_query_id: str,
        text: str = "",
    ) -> None:
        """Answer a Telegram callback query (fire-and-forget).

        Dismisses the loading indicator on the client side.

        Args:
            callback_query_id: The callback query ID from the update.
            text:              Optional notification text to show.
        """
        try:
            self._http = self._ensure_http()
            payload: dict[str, Any] = {"callback_query_id": callback_query_id}
            if text:
                payload["text"] = text
            await self._http.post("/answerCallbackQuery", json=payload)
        except Exception:
            logger.debug("[telegram] answerCallbackQuery error (fire-and-forget)")

    async def _handle_callback_query(self, callback_query: dict[str, Any]) -> None:
        """Handle an inline keyboard callback query.

        Parses callback_data, answers the query, and enqueues a synthetic
        IncomingMessage so the agent can process the user's button press.

        Supported callback_data formats:
            - hitl:approve:<request_id>
            - hitl:deny:<request_id>
            - personality:<name>

        Args:
            callback_query: Raw Telegram CallbackQuery object.
        """
        cb_id = callback_query.get("id", "")
        data = callback_query.get("data", "")
        message = callback_query.get("message", {})
        from_user = callback_query.get("from", {})

        # The one sender rule, as for messages (audit H-3, sender_rule).
        if not self.actor_allowed(from_user.get("id", 0)):
            logger.warning(
                "[telegram] Callback rejected (allowlist fail-closed) user=%s",
                from_user.get("id", 0),
            )
            why = self.press_refusal_text(from_user.get("id", 0))
            self._spawn(self._answer_callback_query(cb_id, why or _press_refused()))
            return

        from kazma_gateway.adapters.callback_store import decode_callback_data
        from kazma_gateway.adapters.telegram_callbacks import parse_callback_data

        data = decode_callback_data(data)
        action = parse_callback_data(data)
        text = action.text

        # ── Admin gate for approval buttons (audit 2026-09-16 F-8) ──────
        # Audit H-8 made package installation admin-grade but stopped there,
        # which left the privilege model upside down: pressing **Approve** on
        # a `shell_exec`, `vault_retrieve`, `email_send` or `git_push` card
        # was LESS privileged than installing a package. Approving a danger
        # tool is the single most powerful button in the product — it is the
        # one that converts "the agent wants to" into "the agent did".
        #
        # In the shipped posture (allowed_users configured, or private with the
        # owner's own id, no KAZMA_GATEWAY_ADMINS) is_gateway_admin returns
        # True for exactly the users who could already approve, so this
        # changes nothing. It bites only with the open switch, where it is
        # supposed to: every member of a group chat could otherwise answer
        # the operator's approvals.
        from kazma_gateway.allowlists import press_keeps_card, press_needs_admin

        _approver = f"telegram:{from_user.get('id', '')}"
        if action.kind in ("hitl", "swarm", "run") and press_needs_admin(action.kind):
            from kazma_gateway.allowlists import is_gateway_admin

            if not await asyncio.to_thread(is_gateway_admin, _approver, "telegram"):
                logger.warning(
                    "[telegram] Non-admin user %s tried to answer a %s approval.",
                    from_user.get("id"),
                    action.kind,
                )
                self._spawn(self._answer_callback_query(cb_id, _press_refused(admin=True)))
                return

        # Dismiss loading indicator with status text
        _direct = str((message.get("chat") or {}).get("type") or "private") == "private"
        _keeps = press_keeps_card(action.kind, direct=_direct)
        self._spawn(self._answer_callback_query(cb_id, _press_answer(action.kind, data, keeps=_keeps)))

        # Immediately deactivate the inline keyboard to prevent double-click or stale interaction
        # (not after a run card's Diagnose: it decides nothing, the card stays answerable).
        from kazma_gateway.run_cards import press_keeps_buttons

        if action.kind in ("hitl", "run") and not press_keeps_buttons(action) and not _keeps:
            chat_id = message.get("chat", {}).get("id")
            message_id = message.get("message_id")
            if chat_id and message_id:
                try:
                    self._http = self._ensure_http()
                    await self._http.post(
                        "/editMessageReplyMarkup",
                        json={
                            "chat_id": chat_id,
                            "message_id": message_id,
                            "reply_markup": {"inline_keyboard": []},
                        },
                    )
                except Exception as exc:
                    logger.warning("[telegram] Failed to remove HITL keyboard: %s", exc)

        if action.kind == "swarm":
            # A swarm-bus card's button: decide the shared request it names
            # (shared_approvals), with the user who pressed it; the card is
            # edited by the request's owner to the one final outcome on every
            # platform (Swarm audit SW-S02, SW-S05). No adapter instance is
            # needed: a FanOut bus or a sender rebuilt since the card was
            # posted cannot drop the click.
            from kazma_core.swarm.shared_approvals import decide_from_button

            from kazma_gateway.adapters.callback_store import decode_callback_data

            task_id = decide_from_button(
                decode_callback_data(action.swarm_data or data),
                actor=_approver, platform="telegram",
            )
            if task_id is not None:
                logger.info("[telegram] Swarm approval answered: %s by %s", task_id, _approver)
            return

        if action.kind == "sys_install":
            # Admin gate (audit H-8): package installation is admin-grade.
            # The old check was nested inside ``if self._allowed_users:``,
            # so in the then-default open posture (empty allowlist) ANYONE
            # pressing the button triggered a package install.
            from kazma_gateway.allowlists import is_gateway_admin

            _tg_sender = f"telegram:{from_user.get('id', '')}"
            if not await asyncio.to_thread(is_gateway_admin, _tg_sender, "telegram"):
                logger.warning(
                    "[telegram] Non-admin user %s tried to trigger installation.",
                    from_user.get("id"),
                )
                self._spawn(
                    self._answer_callback_query(
                        cb_id, "Not authorized: Admin privilege required."
                    )
                )
                return
            from kazma_core.system.runtime_manager import trigger_package_promotion

            self._spawn(trigger_package_promotion(action.package_name))
            chat_id = message.get("chat", {}).get("id")
            message_id = message.get("message_id")
            if chat_id and message_id:
                try:
                    self._http = self._ensure_http()
                    from kazma_gateway import outbound_flags

                    await self._http.post(
                        "/editMessageText",
                        json=outbound_flags.telegram({
                            "chat_id": chat_id,
                            "message_id": message_id,
                            "text": "[⏳ Installing package... please wait]",
                            "reply_markup": {"inline_keyboard": []},
                        }, "editMessageText"),
                    )
                except Exception as exc:
                    logger.warning("[telegram] Failed to edit alert card: %s", exc)
            return

        if action.kind == "install_dep":
            # Admin gate (audit H-8): this branch previously had NO admin
            # check on any platform — anyone could click "Install" on an
            # alert card.
            from kazma_gateway.allowlists import is_gateway_admin

            _dep_sender = f"telegram:{from_user.get('id', '')}"
            if not await asyncio.to_thread(is_gateway_admin, _dep_sender, "telegram"):
                logger.warning(
                    "[telegram] Non-admin user %s tried to install a dependency.",
                    from_user.get("id"),
                )
                self._spawn(
                    self._answer_callback_query(
                        cb_id, "Not authorized: Admin privilege required."
                    )
                )
                return
            package_name = action.package_name
            from kazma_core.system import asynchronous_install_package
            self._spawn(asynchronous_install_package(package_name))
            chat_id = message.get("chat", {}).get("id")
            message_id = message.get("message_id")
            if chat_id and message_id:
                try:
                    self._http = self._ensure_http()
                    from kazma_gateway import outbound_flags

                    await self._http.post(
                        "/editMessageText",
                        json=outbound_flags.telegram({
                            "chat_id": chat_id,
                            "message_id": message_id,
                            "text": "⏳ Installing ML dependencies in the background...",
                            "reply_markup": {"inline_keyboard": []}
                        }, "editMessageText")
                    )
                except Exception as exc:
                    logger.warning("[telegram] Failed to edit alert card: %s", exc)
            return

        if not text:
            logger.debug("[telegram] Unknown callback_data: %s", data)
            return

        # Build synthetic IncomingMessage
        chat_id = message.get("chat", {}).get("id", 0)
        user_id = from_user.get("id", 0)
        username = (
            from_user.get("username", "")
            or from_user.get("first_name", "")
            or f"tg_{user_id}"
        )

        msg = IncomingMessage(
            platform="telegram",
            sender_id=f"telegram:{user_id}" if user_id else f"telegram:{chat_id}",
            text=text,
            context_metadata={
                "chat_id": chat_id,
                "user_id": user_id,
                "username": username,
                "message_id": message.get("message_id", 0),
                "chat_type": message.get("chat", {}).get("type", "private"),
                "callback_query_id": cb_id,
            },
        )

        if self._queue is not None:
            try:
                self._queue.put_nowait(msg)
                logger.info(
                    "[telegram] Callback enqueued from %s: %s",
                    username,
                    logged_text(text),
                )
            except asyncio.QueueFull:
                logger.warning(
                    "[telegram] Queue full — dropping callback from chat=%d",
                    chat_id,
                )

    # ── Inline keyboard builders (delegates to telegram_keyboards) ──

    @staticmethod
    def build_approval_keyboard(request_id: str, **labels: Any) -> dict[str, Any]:
        """Build an inline keyboard for HITL approval prompts."""
        from kazma_gateway.adapters.telegram_keyboards import (
            build_approval_keyboard as _build,
        )

        return _build(request_id, **labels)

    @staticmethod
    def build_personality_keyboard(personalities: list[str]) -> dict[str, Any]:
        """Build an inline keyboard for personality selection (top 3)."""
        from kazma_gateway.adapters.telegram_keyboards import (
            build_personality_keyboard as _build,
        )

        return _build(personalities)

    @staticmethod
    def build_provider_keyboard(providers: list[dict[str, Any]]) -> dict[str, Any]:
        """Build inline keyboard for model provider selection."""
        from kazma_gateway.adapters.telegram_keyboards import (
            build_provider_keyboard as _build,
        )

        return _build(providers)

    @staticmethod
    def build_model_keyboard(provider_name: str, models: list[str],
                             marked: dict[str, str] | None = None) -> dict[str, Any]:
        """Build inline keyboard for model selection within a provider
        (*marked*: model -> the words its button adds)."""
        from kazma_gateway.adapters.telegram_keyboards import (
            build_model_keyboard as _build,
        )

        return _build(provider_name, models, marked)

    async def plan_send(self, target: str, text: str) -> str:
        """Send the plan card. The platform message id, or "" when it was not taken."""
        if not target or not text:
            return ""
        try:
            chat_id = int(target)
        except (TypeError, ValueError):
            return ""
        self._http = self._ensure_http()
        from kazma_gateway import outbound_flags

        try:
            resp = await self._http.post(
                "/sendMessage",
                json=outbound_flags.telegram({"chat_id": chat_id, "text": text[:4000]}),
            )
        except (httpx.HTTPError, OSError, ValueError):
            logger.warning("[telegram] plan send failed", exc_info=True)
            return ""
        if resp.status_code >= 400:
            logger.warning("[telegram] plan send %s", resp.status_code)
            return ""
        try:
            data = resp.json()
        except (httpx.HTTPError, OSError, ValueError):
            return ""
        return str((data.get("result") or {}).get("message_id") or "")

    async def plan_edit(self, target: str, message_id: str, text: str) -> bool:
        """Edit the one plan message. False when Telegram did not take it."""
        if not target or not message_id or not text:
            return False
        try:
            chat_id = int(target)
            mid = int(message_id)
        except (TypeError, ValueError):
            return False
        self._http = self._ensure_http()
        from kazma_gateway import outbound_flags

        try:
            resp = await self._http.post(
                "/editMessageText",
                json=outbound_flags.telegram({
                    "chat_id": chat_id, "message_id": mid, "text": text[:4000],
                }, "editMessageText"),
            )
        except (httpx.HTTPError, OSError, ValueError):
            logger.warning("[telegram] plan edit failed", exc_info=True)
            return False
        if resp.status_code >= 400:
            logger.warning("[telegram] plan edit %s", resp.status_code)
            return False
        return True

    async def send(self, outbound: OutboundMessage) -> bool:
        """Send a message back to Telegram with 429 retry.

        Extracts chat_id from outbound.context_metadata (preferred)
        or falls back to parsing from outbound.target_id.

        Handles Telegram rate-limits (HTTP 429) with exponential backoff.

        Args:
            outbound: The OutboundMessage to deliver.

        Returns:
            True if sent successfully.
        """
        # Typing is kept alive by agent_handler during the whole turn.
        # One final pulse before send keeps the indicator visible for the reply.

        self._http = self._ensure_http()

        from kazma_gateway.adapters.telegram_send import (
            chunk_message,
            resolve_chat_id,
            send_chunks_with_retry,
        )

        chat_id = resolve_chat_id(outbound.context_metadata, outbound.target_id)
        if chat_id is None:
            return False

        # Per-message override (e.g. swarm Output Routing HTML quotes)
        parse_mode = outbound.context_metadata.get("parse_mode", self._parse_mode)
        chunks = chunk_message(outbound.text, parse_mode=parse_mode)
        reply_markup = outbound.context_metadata.get("reply_markup")
        topic_id = outbound.context_metadata.get("message_thread_id")
        all_sent = await send_chunks_with_retry(
            http=self._http,
            chat_id=chat_id,
            chunks=chunks,
            parse_mode=parse_mode,
            reply_markup=reply_markup,
            rate_acquire=self._rate_limiter.acquire,
            max_retries=_SEND_MAX_RETRIES,
            base_delay=_SEND_BASE_DELAY,
            message_thread_id=topic_id,
        )

        if all_sent:
            logger.debug("[telegram] Sent %d chunk(s) to %d: %.80s", len(chunks), chat_id, outbound.text)
            # React with ✅ (or 🎯 if a tool was used)
            original_msg_id = outbound.context_metadata.get("message_id")
            if original_msg_id:
                emoji = "🎯" if outbound.context_metadata.get("tool_used") else "✅"
                self._spawn(
                    self._set_reaction(chat_id, original_msg_id, emoji)
                )
            # Send any media attachments (photos/documents/video) after text.
            # A file the upload refused (a 413, ok=false) is a failed send:
            # send_file answered "File sent" over it (audit 2026-10-26
            # AUD-032, §51). Every attachment is still tried.
            from kazma_gateway import send_report

            attachments_sent = True
            for att in outbound.attachments:
                if await self._send_attachment(chat_id, att, message_thread_id=topic_id):
                    send_report.part_delivered()
                else:
                    attachments_sent = False
            # Send TTS voice reply only when this turn was voice + Settings allow it
            try:
                from kazma_gateway.adapters.voice_helpers import should_send_tts_reply

                if await asyncio.to_thread(should_send_tts_reply, outbound.context_metadata):
                    self._spawn(
                        self._send_tts_reply(chat_id, outbound.text, original_msg_id)
                    )
            except Exception:
                logger.debug("[telegram] TTS reply gate failed", exc_info=True)
            return attachments_sent
        else:
            # React with ❌ on failure
            original_msg_id = outbound.context_metadata.get("message_id")
            if original_msg_id:
                self._spawn(
                    self._set_reaction(chat_id, original_msg_id, "❌")
                )
            return False

    async def _send_attachment(
        self,
        chat_id: int,
        att: Attachment,
        message_thread_id: Any = None,
    ) -> bool:
        """Deliver one media attachment via the matching Telegram API.

        Routes by ``att.kind``: image→``/sendPhoto``, video→``/sendVideo``,
        audio→``/sendAudio``, otherwise ``/sendDocument``. Bytes must be in
        ``att.data``; if absent and ``att.url`` is set, the file is fetched
        first. Failures are logged but never abort the whole send.
        """
        if self._http is None:
            return False

        data = att.data
        if data is None and att.url:
            try:
                from kazma_gateway.adapters.downloads import public_attachment_download

                data = await public_attachment_download(att.url)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[telegram] attachment fetch failed: %s", type(exc).__name__)
                return False
        if not data:
            return False

        if att.kind == "image":
            endpoint = "/sendPhoto"
            field = "photo"
        elif att.kind == "video":
            endpoint = "/sendVideo"
            field = "video"
        elif att.kind == "audio":
            endpoint = "/sendAudio"
            field = "audio"
        else:
            endpoint = "/sendDocument"
            field = "document"

        safe_name = att.filename or f"kazma_{att.kind}"
        try:
            await self._rate_limiter.acquire()
            params: dict[str, Any] = {"chat_id": chat_id}
            if message_thread_id not in (None, "", 0, "0"):
                try:
                    params["message_thread_id"] = int(message_thread_id)
                except (TypeError, ValueError):
                    params["message_thread_id"] = message_thread_id
            resp = await self._http.post(
                endpoint,
                params=params,
                files={field: (safe_name, data, att.mime or "application/octet-stream")},
            )
            resp.raise_for_status()
            if not resp.json().get("ok"):
                logger.error("[telegram] %s returned ok=false", endpoint)
                return False
            logger.info("[telegram] sent %s (%d bytes) to %d", endpoint, len(data), chat_id)
            return True
        except Exception as exc:  # noqa: BLE001
            from kazma_gateway import send_report

            send_report.part_failed(exc)
            logger.warning("[telegram] %s failed: %s", endpoint, type(exc).__name__)
            return False

    async def _register_bot_commands(self) -> None:
        """Register slash commands with Telegram's setMyCommands API.

        Called once at startup after getMe validation. Registers all
        slash commands across 3 scopes so the command menu button
        appears next to the chat input field.

        Uses the shared ``self._http`` client (already initialized
        in ``listen()`` before this method is called).
        """
        from kazma_gateway.adapters.telegram_commands import reconcile_commands

        if self._http is None:
            raise RuntimeError("HTTP client not initialized")
        self._receive.extra["command_menus"] = await reconcile_commands(self._http)



#: A refused webhook request is said at most once per reason in this many
#: seconds (FA-132): anyone can POST to the mount, and a WARNING per request
#: let a stranger fill the log and the daily digest.
_WEBHOOK_WARN_EVERY_S = 600.0
#: reason -> (monotonic time of its last WARNING, refusals held back since)
_webhook_warnings: dict[str, tuple[float, int]] = {}


def _press_refused(*, admin: bool = False) -> str:
    """What a refused press is told in its pop-up: not allowed to press at
    all, or (*admin*) an approval only the admin answers, and how one
    becomes able. In the install's language (``approval_words.install_word``:
    the adapter does not know the presser's); English for everyone before
    the review of 699e2edc6 (M2)."""
    from kazma_gateway.allowlists import admin_hint
    from kazma_gateway.approval_words import install_word

    if not admin:
        return install_word("gateway.press.not_authorized")
    return install_word("gateway.press.needs_admin", hint=lambda lang: admin_hint(lang))


def _press_answer(kind: str, data: str, *, keeps: bool) -> str | None:
    """The pop-up a press is answered with before the handler decides it, in
    the install's language: a press whose card stays (whose press counts is
    the handler's to say, S3-04), an option, an Approve or a Deny, a swarm
    answer, a run card. None: no text."""
    from kazma_gateway.approval_words import install_word

    if keeps:
        return install_word("gateway.press.processing")
    if kind == "hitl":
        if data.startswith("hitl:opt:"):
            # Semantic clarify/confirm option buttons -- their data never
            # contains "approve", so the old substring check showed
            # "Denied" for every option the user actually selected.
            return install_word("gateway.press.option_selected")
        return install_word("gateway.press.approved" if "approve" in data else "gateway.press.denied")
    if kind == "swarm":
        return install_word("gateway.press.answer_recorded")
    if kind == "run":
        return install_word("gateway.press.working")
    return None


def _warn_webhook_refused(reason: str, message: str) -> None:
    """Say a refused webhook request: one WARNING per reason per window.

    A refusal inside the window is counted and logged at DEBUG; the next
    WARNING says how many were held back. The route runs on the event loop,
    so the table needs no lock.
    """
    now = time.monotonic()
    last, held = _webhook_warnings.get(reason, (None, 0))
    if last is not None and now - last < _WEBHOOK_WARN_EVERY_S:
        _webhook_warnings[reason] = (last, held + 1)
        logger.debug("[telegram-webhook] refused again (%s)", reason)
        return
    _webhook_warnings[reason] = (now, 0)
    suffix = f" ({held} more refused since the last warning)" if held else ""
    logger.warning("%s%s", message, suffix)


def telegram_webhook_router(resolve: Callable[[], TelegramAdapter | None]) -> Any:
    """A FastAPI router for optional webhook ingress (POST, plus ``/health``).

    Not the primary message path -- polling is. The endpoint is for
    deployments with a public URL (and curl). *resolve* answers which adapter
    takes the update NOW: the gateway's current Telegram adapter, which a
    saved token or switch replaces at run time; None answers 503.

    Usage::

        router = telegram_webhook_router(lambda: gateway.adapter_named("telegram"))
        app.include_router(router, prefix="/api/webhooks/telegram")
    """
    router = APIRouter(tags=["telegram-webhook"])

    @router.post("")
    async def handle_update(request: Request) -> JSONResponse:
        """Accept a Telegram update via webhook POST.

        The X-Telegram-Bot-Api-Secret-Token header must match the adapter's
        webhook secret (checked first); the update then goes through the
        adapter's ``_dispatch_update``, as a polled one does.
        """
        from kazma_core.security.secret_compare import same_secret

        adapter = resolve()
        if adapter is None:
            return JSONResponse({"error": "Telegram is not connected"}, status_code=503)
        # Always require a webhook secret when this route is mounted (audit H2).
        # Polling mode never hits this path.
        if not adapter._webhook_secret:
            # No secret configured: Telegram never sends the header, so every
            # request would 401 -- the mount is inactive, and says so. To
            # activate: set TELEGRAM_WEBHOOK_SECRET (or the connector's
            # webhook_secret) AND pass the same value to setWebhook.
            _warn_webhook_refused(
                "no_secret",
                "[telegram-webhook] No webhook_secret configured -- webhook "
                "mount is inactive (all requests rejected). Set "
                "TELEGRAM_WEBHOOK_SECRET and pass it to setWebhook.",
            )
            return JSONResponse(
                {"error": "Webhook secret not configured"}, status_code=503
            )
        provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        # Bytes, not text: a header with any non-ASCII character is a
        # mismatch (401), never a TypeError and a 500.
        if not provided or not same_secret(provided, adapter._webhook_secret):
            _warn_webhook_refused("bad_secret", "[telegram-webhook] Invalid or missing secret token")
            return JSONResponse({"error": "Unauthorized"}, status_code=401)

        try:
            update = await request.json()
        except Exception:
            return JSONResponse({"error": "Invalid JSON"}, status_code=400)
        if not isinstance(update, dict):
            return JSONResponse({"error": "Invalid update"}, status_code=400)

        if adapter._queue is None:
            logger.error("[telegram-webhook] Queue not initialized -- adapter not started")
            return JSONResponse({"error": "Gateway not ready"}, status_code=503)

        # The same processing polling uses (audit 2026-10-26 AUD-065): the
        # allowlist, the redelivery and edit dedupe, /cmd@otherbot
        # normalization, voice and media, the receive record, and callback
        # queries (the approval buttons). Its outcome is in the receive
        # record and the log, never in this answer: Telegram only needs a
        # 2xx so it does not resend.
        dispatched = adapter._dispatch_update(update, adapter._queue)
        return JSONResponse({"status": "accepted" if dispatched else "duplicate"})

    @router.get("/health")
    async def webhook_health() -> dict[str, Any]:
        """Health check for the webhook endpoint."""
        from kazma_core.diagnostic_scope import read_only_diagnostic

        with read_only_diagnostic("telegram webhook /health"):
            adapter = resolve()
            queue = adapter._queue if adapter is not None else None
            return {
                "status": "ok" if adapter is not None else "not_connected",
                "adapter": adapter.name if adapter is not None else "telegram",
                "queue_initialized": queue is not None,
                "queue_size": queue.qsize() if queue else 0,
            }

    return router
