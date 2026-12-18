"""Slack adapter for Kazma Gateway.

Connects to Slack via bot token using Slack's Web API (httpx).
When an app-level token (xapp-...) is provided, uses Socket Mode for
real-time event delivery (recommended). Falls back to polling the
conversations.list + conversations.history pattern when no app token
is available (requires channels:read scope).

Socket Mode receives app_mention and message events in real-time
without needing channels:read scope or public tunneling.

Delivers outbound messages via chat.postMessage REST API with
429 rate-limit retry.

Environment:
    SLACK_BOT_TOKEN — Slack bot token (xoxb-...)
    SLACK_APP_TOKEN — Slack app-level token (xapp-...) for Socket Mode

context_metadata keys:
    channel_id:  str — Slack channel ID
    user_id:     str — Slack user ID
    team_id:     str | None — Workspace ID
    thread_ts:   str | None — Thread timestamp for replies
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import httpx

from kazma_core.background import spawn_background
from kazma_core.english_count import count_noun
from kazma_core.env_files import env_credential
from kazma_gateway.adapters.slack_parse import is_new_message
from kazma_gateway.adapters.slack_receive import SLACK_REASONS, drop_reason, event_key, where_of
from kazma_gateway.gateway import (
    Attachment,
    BaseAdapter,
    IncomingMessage,
    OutboundMessage,
)
from kazma_core.http_tls import shared_ssl_context
from kazma_gateway.receive_log import ReceiveLog, iso, logged_text
from kazma_gateway.sender_rule import LINK_CODE, SenderGate

logger = logging.getLogger(__name__)

__all__ = [
    "SlackAdapter",
]

_SLACK_API = "https://slack.com/api"
_POLL_INTERVAL = 2.0
_MAX_TIMEOUT = 15.0
_MAX_RETRIES = 3
_SOCKET_RECONNECT_DELAY = 2.0
_SOCKET_MAX_RECONNECT_DELAY = 30.0
#: A connection count Slack's hello gives this soon after Kazma's previous
#: connection ended may still include that one.
_SETTLED_AFTER_S = 15.0
#: Socket Mode connections Slack allows one app at once; past it Slack
#: refuses a new one with ``too_many_websockets``.
_SLACK_CONNECTION_LIMIT = 10


def _history_time(ts: str) -> tuple[int, int]:
    """Order Slack's seconds.microseconds without float rounding."""
    if not ts:
        return 0, 0
    seconds, _, fraction = ts.partition(".")
    if not seconds.isdecimal() or len(fraction) > 6 or (fraction and not fraction.isdecimal()):
        raise ValueError("Malformed history timestamp")
    return int(seconds), int(fraction.ljust(6, "0"))


def _answered_at(resp: Any) -> str:
    """When Slack answered *resp*, as a message timestamp: its own clock (the
    Date header), so a wrong clock here skips no message. This one when it
    sends none."""
    from email.utils import parsedate_to_datetime

    try:
        return f"{parsedate_to_datetime(resp.headers['date']).timestamp():.6f}"
    except (AttributeError, KeyError, TypeError, ValueError):
        return f"{time.time():.6f}"


class SlackAdapter(SenderGate, BaseAdapter):
    """Slack adapter supporting Socket Mode and polling.

    When an app_token (xapp-...) is provided, uses Socket Mode for
    real-time event delivery. This is the recommended mode as it
    receives app_mention events without requiring channels:read scope.

    Without an app_token, falls back to polling conversations.history
    (requires channels:read, groups:read, im:read scopes).

    Args:
        bot_token: Slack bot token (xoxb-...). If None, reads SLACK_BOT_TOKEN
                   from the environment.
        app_token: Slack app-level token (xapp-...) for Socket Mode.
                   If None, reads SLACK_APP_TOKEN from the environment.
        allowed_teams: Optional iterable of team IDs to whitelist.
        allowed_channels: Optional iterable of channel IDs to whitelist.
    """

    def __init__(
        self,
        bot_token: str | None = None,
        app_token: str | None = None,
        allowed_teams: list[str] | None = None,
        allowed_channels: list[str] | None = None,
        allowed_users: list[str] | None = None,
        allow_all: bool = False,
    ) -> None:

        super().__init__()
        self.name = "slack"

        self._bot_token = bot_token or env_credential("SLACK_BOT_TOKEN")
        self._app_token = app_token or env_credential("SLACK_APP_TOKEN")
        self._allowed_teams: set[str] = set(allowed_teams or [])
        self._allowed_channels: set[str] = set(allowed_channels or [])
        # Audit G2c: per-user allowlist (parity with Telegram/Discord). Empty
        # = only the owner's own ids Kazma knows (sender_rule), or every
        # member of allowed channels with the open switch; populated = drop
        # non-listed.
        self._allowed_users: set[str] = set(allowed_users or [])
        self._allow_all: bool = allow_all
        # Per-channel serial chains for heavy event work (file download +
        # STT) — keeps them OFF the Socket-Mode reader loop while preserving
        # per-channel arrival order (audit L-27).
        self._event_chains: dict[str, asyncio.Task] = {}

        if not self._bot_token:
            logger.warning("[Slack] No bot token — adapter will stay STOPPED")

        self._http: httpx.AsyncClient | None = None
        self._known_channels: list[dict[str, Any]] = []
        self._last_ts: dict[str, str] = {}  # channel_id → last seen ts
        self._seen_events: dict[tuple[str, str], None] = {}  # (channel_id, ts) — insertion-ordered dedup of app_mention+message
        # What the connection received and why each unanswered message was
        # left (receive_log); the connector Test shows it.
        self._receive = ReceiveLog(SLACK_REASONS)
        from kazma_gateway.adapters.native_replies import NativeReplies

        self._native_replies = NativeReplies(ttl=30 * 60)
        self._receive.extra["native_commands"] = "Receiver enabled; configure /kazma in the Slack app manifest"
        #: When Kazma's last Socket Mode connection ended (monotonic).
        self._socket_ended_at: float | None = None
        #: Connections Slack has refused in a row because the app was full
        #: (``too_many_websockets``); the next hello ends the run.
        self._refused_in_a_row = 0

    def diagnostics(self) -> dict[str, Any]:
        """The live receive record for the connector Test (plain data)."""
        return {
            **self._receive.snapshot(),
            **self.admission(),
            "socket_mode": bool(self._app_token),
        }

    # ── Socket Mode control messages ────────────────────────────────

    def _socket_ended(self, problem: str | None = None) -> None:
        """Kazma's Socket Mode connection ended: not connected until the
        next hello. *problem* is shown by the Test (none for a refresh
        Slack asked for)."""
        self._socket_ended_at = time.monotonic()
        self._receive.disconnected(problem)

    def _on_hello(self, msg: dict[str, Any]) -> None:
        """Slack's handshake: the connection is up.

        ``num_connections`` counts the app's open connections, this one
        included, and Slack hands each event to ONE of them: another program
        connected to the app (a second Kazma, an old test bot) silently takes
        some of Kazma's messages. The count also includes a connection that
        ended without closing, until Slack notices -- live 2026-10-01 it said
        2 for hours on a token used nowhere else, and every message arrived --
        so the warning names both, and the Test tells them apart by whether
        the messages it checks reached Kazma. A count taken sooner than
        ``_SETTLED_AFTER_S`` after Kazma's previous connection ended may still
        include that one, so it is kept only when it shows another connection
        besides both. Two reloads on 2026-10-02 each ended a run of
        ``too_many_websockets`` refusals in a hello at Slack's limit of 10
        inside that window; the old rule kept no count taken there, and the
        log said nothing above INFO.
        """
        self._receive.connected_now(new_session=True)
        host = str((msg.get("debug_info") or {}).get("host") or "?")
        count = msg.get("num_connections")
        if not isinstance(count, int) or isinstance(count, bool):
            count = None
        logger.info(
            "[Slack] Socket Mode handshake confirmed (host %s; connections open for this app: %s)",
            host, "?" if count is None else count,
        )
        if self._refused_in_a_row:
            logger.info(
                "[Slack] Connected after Slack refused %s in a row (too_many_websockets)",
                count_noun(self._refused_in_a_row, "connection"),
            )
            self._refused_in_a_row = 0
        if count is None:
            return
        ended = self._socket_ended_at
        unsettled = ended is not None and time.monotonic() - ended < _SETTLED_AFTER_S
        # Connections other than this one -- and, so soon after Kazma's
        # previous connection ended, other than that one too.
        others = count - 1 - (1 if unsettled else 0)
        if unsettled and others < 1:
            return
        self._receive.extra["slack_open_connections"] = count
        self._receive.extra["slack_open_connections_at"] = iso(time.time())
        if others >= 1:
            logger.warning(
                "[Slack] Slack counts %d open Socket Mode connections for this app and hands each "
                "message to one of them. Either another program connected to this app is taking "
                "some of Kazma's messages (stop it, or give it its own Slack app), or Slack is "
                "still counting a connection that ended without closing (it drops those within "
                "hours). Settings -> the Slack Test says which: it checks whether your latest "
                "messages reached Kazma.",
                count,
            )

    def _on_disconnect(self, msg: dict[str, Any]) -> None:
        """Slack asked for a new connection: ``warning`` (this one closes in
        about 10 s), ``refresh_requested`` (routine, every few hours) or
        ``link_disabled`` (Socket Mode was switched off in the app's
        settings, or the app-level token this connection used was revoked:
        live 2026-10-01 a revoke sent it, and the reconnect then failed with
        ``invalid_auth``). ``too_many_websockets`` is a refusal, not a
        request: the app already holds Slack's limit of connections, so
        Kazma is not connected until a slot frees. The reason was not logged
        until 2026-09-30, when one boot reconnected ten times in 30 s and the
        log could not say why."""
        reason = str(msg.get("reason") or "no reason given")
        host = str((msg.get("debug_info") or {}).get("host") or "?")
        if reason == "link_disabled":
            problem = (
                "Slack closed the connection (link_disabled): Socket Mode was turned off for "
                "this Slack app, or its app-level token was revoked. Check Socket Mode at "
                "api.slack.com/apps → the app; if it is on, generate an app-level token "
                "(connections:write) there and save it in Settings → Adapters & Routes → Slack"
            )
            logger.warning("[Slack] %s", problem)
            self._socket_ended(problem)
            return
        if reason == "too_many_websockets":
            # Slack refused this connection: the app already holds its limit.
            # Kazma retries until a slot frees; the first refusal of a run is
            # the news, the rest are its retries.
            self._refused_in_a_row += 1
            problem = (
                "Slack refused the connection (too_many_websockets): this Slack app already has "
                f"its limit of {count_noun(_SLACK_CONNECTION_LIMIT, 'Socket Mode connection')} open. Another "
                "program connected with this app's token holds them, or connections that ended "
                "without closing, which Slack counts until it notices (that can take hours). "
                "Kazma keeps retrying; Slack hands each message to one connection, so a message "
                "may go to another program until Kazma gets in"
            )
            if self._refused_in_a_row == 1:
                logger.warning("[Slack] %s.", problem)
            else:
                logger.info(
                    "[Slack] Slack refused the connection again (too_many_websockets, host %s, %d in a row) — retrying",
                    host, self._refused_in_a_row,
                )
            self._socket_ended(problem)
            return
        logger.info("[Slack] Slack asked for a new connection (%s, host %s) — reconnecting", reason, host)
        self._socket_ended()

    #: Drops that point at a setting to fix (a WARNING, throttled).
    _DROP_WARNINGS = frozenset({"no_allowlist", "queue_full", "team_not_allowed", "channel_not_allowed"})

    def _note_drop(self, reason: str, event: dict[str, Any], *, counted: bool = True) -> None:
        """Record and say why a Slack message was left. *counted* False: the
        message was not counted as received yet (a drop before the gate)."""
        key = event_key(event)
        if not counted:
            self._receive.message(key, author_id=event.get("user"), person=reason != "from_a_bot",
                                  where=where_of(event.get("channel")))
        record = self._receive.drop(
            reason,
            message_id=key,
            author_id=event.get("user"),
            channel_id=event.get("channel"),
            where=where_of(event.get("channel")),
            person=reason != "from_a_bot",
        )
        self._receive.log_drop(logger, "slack", record, warn=self._DROP_WARNINGS)

    def _remember_event(self, channel: str, ts: str) -> None:
        self._seen_events[channel, ts] = None
        if len(self._seen_events) > 500:
            for _ in range(len(self._seen_events) - 250):
                del self._seen_events[next(iter(self._seen_events))]

    def _accept_event(self, event: dict[str, Any]) -> IncomingMessage | None:
        """The Socket Mode event to answer, or None -- a message left for a
        reason is recorded and logged (until 2026-09-29 an unreadable event
        or another channel's said nothing at INFO, and even a message Kazma
        took was logged at DEBUG only)."""
        self._receive.event(str(event.get("type") or "unknown"))
        incoming = self._parse_event(event)
        if incoming is None:
            reason = drop_reason(event)
            key = event_key(event)
            if reason is not None and (key is None or tuple(key.split(":", 1)) not in self._seen_events):
                self._note_drop(reason, event, counted=False)
            return None
        # Deduplicate: Slack sends both app_mention AND message events for
        # the same mention. The underlying message shares the same ts, so we
        # skip duplicates.
        cid = incoming.context_metadata.get("channel_id", "")
        msg_ts = incoming.context_metadata.get("message_ts", "")
        if msg_ts:
            seen = (cid, msg_ts)
            if seen in self._seen_events:
                return None
            self._remember_event(cid, msg_ts)
        uid = incoming.context_metadata.get("user_id", "")
        self._receive.message(event_key(event), author_id=uid, where=where_of(cid))
        # Enforce channel whitelist if configured
        if self._allowed_channels and cid not in self._allowed_channels:
            self._note_drop("channel_not_allowed", event)
            return None
        # A link code (Spaces S3-01) is answered by the link flow, before the
        # sender rule: its sender is not linked yet.
        if self._link_code(event, uid, cid, incoming.text):
            return None
        # The one sender rule (sender_rule): never the whole workspace by
        # default (audit finding); a stranger writing in a direct message is
        # told once a day that this bot is private.
        refusal = self.sender_refusal(uid)
        if refusal:
            self._refuse(refusal, event, uid, cid, incoming.text)
            return None
        return incoming

    def _link_code(self, event: dict[str, Any], uid: Any, channel: Any, text: str | None) -> bool:
        """Whether *event* was a code to link a Kazma account (S3-01), now
        handed to the link flow and recorded as ``link_code``."""
        if not self.link_attempted(
            uid, text,
            direct=str(channel or "").startswith("D") or event.get("channel_type") == "im",
            target_id=f"slack:{channel}",
            context_metadata={"channel_id": channel},
        ):
            return False
        self._note_drop(LINK_CODE, event)
        return True

    def _refuse(self, reason: str, event: dict[str, Any], uid: Any, channel: Any, text: str | None) -> None:
        """Record why *event* was left and, for a stranger in a direct
        message, tell them once a day that this bot is private."""
        self._note_drop(reason, event)
        self.tell_refused_sender(
            reason,
            user_id=uid,
            direct=str(channel or "").startswith("D") or event.get("channel_type") == "im",
            target_id=f"slack:{channel}",
            context_metadata={"channel_id": channel},
            user_text=text,
        )

    def set_allowed_users(self, user_ids: list[str] | set[str]) -> None:
        """Replace the per-user allowlist at runtime (Settings live apply)."""
        self._allowed_users = {str(uid) for uid in user_ids}

    def set_allowed_teams(self, team_ids: list[str] | set[str]) -> None:
        """Replace the team allowlist at runtime."""
        self._allowed_teams = {str(tid) for tid in team_ids}

    def set_allowed_channels(self, channel_ids: list[str] | set[str]) -> None:
        """Replace the channel allowlist at runtime."""
        self._allowed_channels = {str(cid) for cid in channel_ids}

    # ── Helpers ─────────────────────────────────────────────────────

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._bot_token}",
            "Content-Type": "application/json",
        }

    # ── Event Parsing (public for testing) ──────────────────────────

    def _parse_event(self, event: dict[str, Any] | None) -> IncomingMessage | None:
        """Parse a raw Slack event dict into an IncomingMessage.

        Delegates to :mod:`slack_parse` (Telegram-style pure helper).
        """
        from kazma_gateway.adapters.slack_parse import parse_message_event

        return parse_message_event(event)

    # ── Typing indicator (fire-and-forget) ──────────────────────────

    async def _trigger_typing(self, channel_id: str) -> None:
        """Fire a typing indicator on Slack (fire-and-forget)."""
        cid = channel_id.split(":", 1)[1] if ":" in channel_id else channel_id
        try:
            if not self._http:
                return
            await self._http.post(
                f"{_SLACK_API}/typing",
                json={"channel": cid},
                headers=self._headers(),
            )
        except Exception as exc:
            logger.debug("Slack typing indicator failed: %s", exc)

    async def plan_send(self, target: str, text: str) -> str:
        """Send the plan card. Slack's ``ts``, or ""."""
        if not target or not text:
            return ""
        from kazma_gateway import outbound_flags

        if not self._http:
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(10.0, connect=5.0), verify=shared_ssl_context(),
            )
        try:
            resp = await self._http.post(
                f"{_SLACK_API}/chat.postMessage",
                json=outbound_flags.slack({"channel": target, "text": text[:4000], "mrkdwn": True}),
                headers=self._headers(),
            )
            data = resp.json()
        except (httpx.HTTPError, OSError, ValueError):
            logger.warning("[Slack] plan send failed", exc_info=True)
            return ""
        if resp.status_code >= 400 or not data.get("ok"):
            logger.warning("[Slack] plan send %s", data.get("error") or resp.status_code)
            return ""
        return str(data.get("ts") or "")

    async def plan_edit(self, target: str, message_id: str, text: str) -> bool:
        """Edit the one plan message (``chat.update``)."""
        if not target or not message_id or not text:
            return False
        from kazma_gateway import outbound_flags

        if not self._http:
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(10.0, connect=5.0), verify=shared_ssl_context(),
            )
        try:
            resp = await self._http.post(
                f"{_SLACK_API}/chat.update",
                json=outbound_flags.slack({
                    "channel": target, "ts": message_id, "text": text[:4000], "mrkdwn": True,
                }, "chat.update"),
                headers=self._headers(),
            )
            data = resp.json()
        except (httpx.HTTPError, OSError, ValueError):
            logger.warning("[Slack] plan edit failed", exc_info=True)
            return False
        if resp.status_code >= 400 or not data.get("ok"):
            logger.warning("[Slack] plan edit %s", data.get("error") or resp.status_code)
            return False
        return True

    async def send(self, outbound: OutboundMessage) -> bool:
        """Send a message to a Slack channel via chat.postMessage.

        Handles 429 rate-limit responses with up to 3 retries.

        Args:
            outbound: The OutboundMessage to deliver.

        Returns:
            True if sent successfully.
        """
        if outbound.context_metadata.get("native_reply_id"):
            from kazma_gateway.adapters.slack_commands import send

            return await send(self, outbound)
        # Fire typing indicator (fire-and-forget)
        spawn_background(self._trigger_typing(outbound.target_id), name="slack-typing")

        # Resolve channel_id
        channel_id: str | None = outbound.context_metadata.get("channel_id")
        if not channel_id and ":" in outbound.target_id:
            channel_id = outbound.target_id.split(":", 1)[1]

        if not channel_id:
            logger.error("[Slack] No channel_id in target: %s", outbound.target_id)
            return False

        from kazma_gateway import send_report
        from kazma_gateway.adapters.slack_send import chunk_message, resolve_channel_id, sanitize_outbound

        channel_id = resolve_channel_id(outbound.context_metadata, outbound.target_id) or channel_id
        thread_ts = outbound.context_metadata.get("thread_ts")
        blocks = outbound.context_metadata.get("blocks")
        
        # O4 fix: chunk long messages to match Discord/Telegram pattern.
        # Audit G9b: sanitize <!everyone>/<!here>/<!channel> and <@user> mentions
        # so untrusted agent/tool output can't broadcast/ping.
        chunks = chunk_message(sanitize_outbound(outbound.text or ""))
        if not chunks and blocks:
            # Blocks-only outbound: empty fallback text is valid when blocks
            # are present, so keep exactly one payload to carry them.
            chunks = [""]
        if not chunks:
            # No text and no blocks: nothing to post. Deliver media directly —
            # the old [""] chunk made Slack 400 (must_not_be_blank) and the
            # attachments after it were never sent (deep-audit 2026-08-19).
            # The answer is the uploads' own: True over a refused upload
            # made send_file say "File sent" (audit 2026-10-26 AUD-032, §51).
            if not self._http:
                self._http = httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0), verify=shared_ssl_context())
            attachments_sent = True
            for att in outbound.attachments:
                if await self._send_attachment(channel_id, att, thread_ts):
                    send_report.part_delivered()
                else:
                    attachments_sent = False
            return attachments_sent

        attachments_sent = True
        
        for chunk_idx, chunk in enumerate(chunks):
            from kazma_gateway import outbound_flags

            # No unfurling: Slack would fetch any link the model wrote (FA-128).
            payload: dict[str, Any] = outbound_flags.slack({
                "channel": channel_id,
                "text": chunk,
                "mrkdwn": True,
            })
            if thread_ts:
                payload["thread_ts"] = thread_ts
            # Only attach blocks on the first chunk
            if blocks and chunk_idx == 0:
                payload["blocks"] = blocks

            for attempt in range(1, _MAX_RETRIES + 1):
                try:
                    if not self._http:
                        self._http = httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0), verify=shared_ssl_context())

                    resp = await self._http.post(
                        f"{_SLACK_API}/chat.postMessage",
                        json=payload,
                        headers=self._headers(),
                    )

                    if resp.status_code == 429:
                        retry_after = resp.headers.get("Retry-After", "1")
                        try:
                            delay = float(retry_after)
                        except ValueError:
                            delay = 1.0
                        logger.warning(
                            "[Slack] Rate-limited (attempt %d/%d), retrying in %.1fs",
                            attempt, _MAX_RETRIES, delay,
                        )
                        if attempt < _MAX_RETRIES:
                            await asyncio.sleep(delay)
                            continue
                        return False

                    if resp.status_code >= 400:
                        resp.raise_for_status()
                    data = resp.json()
                    if data.get("ok"):
                        logger.info("[Slack] Sent chunk %d/%d to channel=%s (ts=%s)", 
                                   chunk_idx + 1, len(chunks), channel_id, data.get("ts", "?"))
                        send_report.part_delivered()
                        # Deliver any media attachments after the first chunk.
                        if chunk_idx == 0:
                            for att in outbound.attachments:
                                if await self._send_attachment(channel_id, att, thread_ts):
                                    send_report.part_delivered()
                                else:
                                    attachments_sent = False
                            # Voice reply: if the inbound was transcribed audio, reply
                            # with synthesized speech.
                            if outbound.context_metadata.get("voice_transcribed") and outbound.text:
                                spawn_background(
                                    self._send_voice_reply(channel_id, outbound.text, thread_ts, outbound.context_metadata),
                                    name="slack-voice-reply",
                                )
                        break  # success — move to next chunk
                    else:
                        logger.error("[Slack] Send failed: %s", data.get("error", "unknown"))
                        return False

                except httpx.HTTPStatusError as exc:
                    send_report.part_failed(exc)
                    logger.exception("[Slack] HTTP error sending to channel=%s", channel_id)
                    return False
                except Exception as exc:
                    logger.exception("[Slack] Send exception: %s", exc)
                    # A read timeout after the request left: it may have
                    # arrived (the chat outbox never sends it twice).
                    send_report.part_failed(exc)
                    return False

        return attachments_sent

    def _chain_channel_work(self, channel_id: str, coro) -> None:
        """Run *coro* in a per-channel serial chain (never blocks the reader).

        Mirrors Telegram's ``_chat_chains``: work within one channel keeps
        arrival order, while different channels proceed in parallel and the
        Socket-Mode WS reader returns immediately.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return
        prev = self._event_chains.get(channel_id)

        async def _run() -> None:
            if prev is not None and not prev.done():
                try:
                    await prev
                except Exception:
                    pass
            try:
                await coro
            except Exception:
                logger.exception("[Slack] Channel work failed (ch=%s)", channel_id)

        task = loop.create_task(_run())
        self._event_chains[channel_id] = task
        if len(self._event_chains) > 64:
            done = [k for k, t in self._event_chains.items() if t.done()]
            for k in done:
                self._event_chains.pop(k, None)

    async def _read_media(self, msg: IncomingMessage, event: dict[str, Any]) -> IncomingMessage | None:
        """An admitted message with its files fetched and its voice note
        transcribed, or None when its sender's voice is off (recorded and
        told). The one pre-media step of both transports, Socket Mode
        (:meth:`_finalize_event`) and history polling (:meth:`_handle_message`):
        a typed Help request goes on with its words alone -- nothing fetched
        or transcribed (``guide_command.help_as_typed``). Polling had its own
        copy without that branch: a voice note's transcript went before a
        typed ``/help`` caption, and the question was logged and steered into
        a running task (the Guide re-review 2, H1 and H6)."""
        from kazma_gateway.guide_command import help_as_typed

        if help_as_typed(msg.text):
            msg.attachments = []  # Help reads its words alone: nothing fetched or transcribed
            return msg
        msg = await self._prefetch_private_files(msg)
        msg = await self._maybe_transcribe_audio(msg)
        if await self._voice_was_off(msg, event):
            return None
        return msg

    async def _finalize_event(self, msg: IncomingMessage, event: dict) -> None:
        """Heavy tail of an accepted event: file prefetch, STT, enqueue."""
        try:
            read = await self._read_media(msg, event)
            if read is None:
                return
            msg = read
            try:
                # The record's id for it, so a message the gateway leaves (its
                # flood guard) is recorded under the same id.
                msg.context_metadata["receive_key"] = event_key(event)
                self._queue.put_nowait(msg)
                self._receive.note_passed_on(event_key(event))
                # INFO like Telegram's and Discord's: a Slack message Kazma
                # took was logged at DEBUG only until 2026-09-29.
                logger.info(
                    "[Slack] Enqueued from %s (ch=%s): %s",
                    event.get("user", "?"),
                    event.get("channel", "?"),
                    logged_text(msg.text),
                )
            except asyncio.QueueFull:
                logger.warning("[Slack] Queue full — dropping event")
                self._receive.drop("queue_full", message_id=event_key(event), author_id=event.get("user"))
        except Exception:
            self._receive.drop("processing_failed", message_id=event_key(event), author_id=event.get("user"))
            logger.exception("[Slack] Event finalize failed")

    async def _prefetch_private_files(self, msg: IncomingMessage) -> IncomingMessage:
        """Download Slack ``url_private_download`` with the bot token (audit M-5).

        Generic attachment fetch is unauthenticated and 403s these URLs.
        Bytes live on the Attachment; the token never enters graph state.
        """
        if not msg.attachments or not self._http or not self._bot_token:
            return msg
        from kazma_gateway.gateway import Attachment

        filled: list[Attachment] = []
        headers = {
            "Authorization": f"Bearer {self._bot_token}",
        }
        from kazma_gateway.adapters.downloads import slack_owned_url

        for att in msg.attachments:
            if att.data or not att.url:
                filled.append(att)
                continue
            if not slack_owned_url(att.url):
                # The bot token goes to Slack's own file host only; any other
                # address is left to the pinned public download, without it.
                logger.warning("[Slack] attachment address is not Slack's own; not sent the token")
                filled.append(att)
                continue
            try:
                _MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
                async with self._http.stream("GET", att.url, headers=headers, timeout=30.0) as resp:
                    resp.raise_for_status()
                    content_length = resp.headers.get("Content-Length")
                    if content_length and content_length.isdigit() and int(content_length) > _MAX_ATTACHMENT_BYTES:
                        logger.warning(
                            "[Slack] attachment %s over size cap (%s bytes)",
                            att.filename, content_length,
                        )
                        filled.append(att)
                        continue
                    chunks: list[bytes] = []
                    total = 0
                    oversized = False
                    async for chunk in resp.aiter_bytes(chunk_size=65536):
                        total += len(chunk)
                        if total > _MAX_ATTACHMENT_BYTES:
                            logger.warning(
                                "[Slack] attachment %s exceeded size cap (%d bytes) while streaming",
                                att.filename, total,
                            )
                            oversized = True
                            break
                        chunks.append(chunk)
                    if oversized:
                        filled.append(att)
                        continue
                    data = b"".join(chunks)
                meta = dict(att.meta or {})
                meta.pop("bot_token", None)
                filled.append(
                    Attachment(
                        kind=att.kind,
                        mime=att.mime,
                        filename=att.filename,
                        data=data,
                        url=None,
                        meta=meta,
                    )
                )
            except Exception as exc:
                logger.warning(
                    "[Slack] private file prefetch failed for %s: %s",
                    att.filename or att.url, exc,
                )
                filled.append(att)
        msg.attachments = filled
        return msg

    async def _maybe_transcribe_audio(self, msg: IncomingMessage) -> IncomingMessage:
        """Telegram-depth STT: size caps, language, provider, metadata tags."""
        from kazma_gateway.adapters.slack_stt import transcribe_message

        return await transcribe_message(msg, bot_token=self._bot_token or "")

    async def _voice_was_off(self, msg: IncomingMessage, event: dict[str, Any]) -> bool:
        """Whether *msg* was a voice note its sender's "Images and voice"
        keeps from being listened to (People): recorded and told once, in
        the channel or thread it came from; it is not handed on."""
        from kazma_gateway.adapters.voice_helpers import VOICE_OFF, tell_voice_off

        words = msg.context_metadata.get(VOICE_OFF)
        if not words:
            return False
        self._note_drop(VOICE_OFF, event)
        await tell_voice_off(self, f"slack:{msg.context_metadata.get('channel_id')}", msg.context_metadata, words)
        return True

    async def _send_voice_reply(
        self, channel_id: str, text: str, thread_ts: str | None, context_metadata: dict[str, Any]
    ) -> bool:
        """Synthesize *text* and upload as audio (TG-depth shared TTS path),
        when the reply's turn may be spoken (``voice_helpers.should_send_tts_reply``)."""
        if not self._http:
            return False
        from kazma_gateway.adapters.slack_stt import send_voice_reply

        return await send_voice_reply(
            http=self._http,
            bot_token=self._bot_token or "",
            channel_id=channel_id,
            text=text,
            thread_ts=thread_ts,
            headers_fn=self._headers,
            context_metadata=context_metadata,
        )

    async def _send_attachment(
        self,
        channel_id: str,
        att: Attachment,
        thread_ts: str | None = None,
    ) -> bool:
        """Upload a file to Slack via the modern async upload flow.

        Slack deprecated ``files.upload``; the current flow is:
        1. ``files.getUploadURLExternal`` → returns a one-time upload URL.
        2. POST the bytes to that URL (no auth header).
        3. ``files.completeUploadExternal`` → registers the file + shares it
           to the channel.

        Bytes come from ``att.data`` or are fetched from ``att.url``.
        """
        if self._http is None:
            return False

        data = att.data
        if data is None and att.url:
            try:
                from kazma_gateway.adapters.downloads import public_attachment_download

                data = await public_attachment_download(att.url, slack_token=self._bot_token)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[Slack] attachment fetch failed: %s", type(exc).__name__)
                return False
        if not data:
            return False

        safe_name = att.filename or f"kazma_{att.kind}"
        try:
            # 1. Get upload URL
            resp = await self._http.post(
                f"{_SLACK_API}/files.getUploadURLExternal",
                params={"filename": safe_name, "length": str(len(data))},
                headers=self._headers(),
            )
            resp.raise_for_status()
            up = resp.json()
            if not up.get("ok"):
                logger.error("[Slack] getUploadURLExternal failed: %s", up.get("error"))
                return False
            upload_url = up["upload_url"]
            file_id = up["file_id"]
            from kazma_gateway.adapters.downloads import slack_owned_url

            if not slack_owned_url(upload_url):
                logger.error("[Slack] upload address is not Slack's own; file not sent")
                return False

            # 2. POST bytes to the upload URL (multipart, NO auth header).
            ul_resp = await self._http.post(
                upload_url,
                files={"file": (safe_name, data, att.mime or "application/octet-stream")},
            )
            ul_resp.raise_for_status()

            # 3. Complete upload + share to the channel.
            complete_body: dict[str, Any] = {
                "files": [{"id": file_id, "title": safe_name}],
                "channel_id": channel_id,
            }
            if thread_ts:
                complete_body["initial_comment"] = ""
            cp = await self._http.post(
                f"{_SLACK_API}/files.completeUploadExternal",
                json=complete_body,
                headers=self._headers(),
            )
            cp.raise_for_status()
            cd = cp.json()
            if not cd.get("ok"):
                logger.error("[Slack] completeUploadExternal failed: %s", cd.get("error"))
                return False
            logger.info("[Slack] uploaded %s (%d bytes) to %s", safe_name, len(data), channel_id)
            return True
        except Exception as exc:  # noqa: BLE001
            from kazma_gateway import send_report

            send_report.part_failed(exc)
            logger.warning("[Slack] attachment send failed: %s", type(exc).__name__)
            return False

    # ── Listen (abstract method) ────────────────────────────────────

    async def listen(
        self,
        queue: asyncio.Queue[IncomingMessage],
        shutdown_event: asyncio.Event,
    ) -> None:
        """Receive messages from Slack and enqueue them.

        Uses Socket Mode when an app_token is available (real-time,
        no channels:read scope needed). Falls back to polling otherwise.
        """
        if not self._bot_token:
            return

        self._http = httpx.AsyncClient(timeout=httpx.Timeout(_MAX_TIMEOUT + 5, connect=10.0), verify=shared_ssl_context())
        self._queue = queue
        self._shutdown = shutdown_event

        if self._app_token:
            logger.info("[Slack] Socket Mode enabled — using real-time event delivery")
            await self._listen_socket_mode()
        else:
            logger.info("[Slack] No app token — falling back to polling mode")
            await self._listen_polling()

        await self._http.aclose()

    # ── Socket Mode ─────────────────────────────────────────────────

    async def _listen_socket_mode(self) -> None:
        """Connect to Slack Socket Mode and receive events in real-time."""
        import websockets

        from kazma_gateway.adapters.ws_shutdown import CLOSE_TIMEOUT_S, closes_on_shutdown

        reconnect_delay = _SOCKET_RECONNECT_DELAY

        while not self._shutdown.is_set():
            try:
                # Get WSS URL from Slack
                resp = await self._http.post(
                    f"{_SLACK_API}/apps.connections.open",
                    headers={"Authorization": f"Bearer {self._app_token}"},
                )
                data = resp.json()
                if not data.get("ok"):
                    logger.error("[Slack] Socket Mode connection failed: %s", data.get("error", "unknown"))
                    self._receive.disconnected(
                        f"Slack refused the Socket Mode connection ({data.get('error', 'unknown')})"
                    )
                    await asyncio.sleep(reconnect_delay)
                    reconnect_delay = min(reconnect_delay * 2, _SOCKET_MAX_RECONNECT_DELAY)
                    continue

                wss_url = data.get("url", "")
                if not wss_url:
                    logger.error("[Slack] Socket Mode: no WSS URL returned")
                    await asyncio.sleep(reconnect_delay)
                    continue

                logger.info("[Slack] Socket Mode connecting to WSS endpoint")
                reconnect_delay = _SOCKET_RECONNECT_DELAY  # reset on successful connection

                async with websockets.connect(
                    wss_url, close_timeout=CLOSE_TIMEOUT_S
                ) as ws, closes_on_shutdown(
                    ws, self._shutdown
                ):
                    logger.info("[Slack] Socket Mode connected — listening for events")

                    while not self._shutdown.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=30.0)
                        except TimeoutError:
                            # No event in 30s — send ping to keep alive
                            try:
                                await ws.ping()
                            except Exception as exc:
                                logger.info("[Slack] Ping failed (%s) — reconnecting", type(exc).__name__)
                                self._socket_ended(f"A keep-alive ping failed ({type(exc).__name__})")
                                break
                            continue

                        try:
                            msg = json.loads(raw)
                        except (json.JSONDecodeError, TypeError):
                            logger.debug("[Slack] Socket Mode: invalid JSON received")
                            continue

                        msg_type = msg.get("type", "")
                        if msg_type == "slash_commands":
                            from kazma_gateway.adapters.slack_commands import handle

                            await handle(self, ws, msg)
                            continue

                        # Team (workspace) allowlist — previously stored but
                        # never enforced (dead config, audit L-2). Socket Mode
                        # envelopes carry the team on the payload; when the
                        # operator configured allowed teams, drop everything
                        # else (fail-closed).
                        if self._allowed_teams and msg_type in ("interactive", "events_api"):
                            _env_team = str(
                                (msg.get("payload") or {}).get("team_id")
                                or (msg.get("payload") or {}).get("team", {}).get("id")
                                or ""
                            )
                            if _env_team and _env_team not in self._allowed_teams:
                                logger.info(
                                    "[Slack] Dropping %s from non-allowed team %s",
                                    msg_type, _env_team,
                                )
                                _team_event = (msg.get("payload") or {}).get("event") or {}
                                if msg_type == "events_api" and drop_reason(_team_event) is not None:
                                    self._note_drop("team_not_allowed", _team_event, counted=False)
                                # Still ACK envelopes so Slack stops retrying.
                                _env_ack = msg.get("envelope_id", "")
                                if _env_ack:
                                    try:
                                        await ws.send(json.dumps({"envelope_id": _env_ack}))
                                    except Exception:
                                        logger.debug(
                                            "[Slack] envelope ack failed (Slack will retry; the event is deduplicated)", exc_info=True,
                                        )
                                continue

                        if msg_type == "hello":
                            self._on_hello(msg)
                            continue

                        if msg_type == "disconnect":
                            self._on_disconnect(msg)
                            break

                        if msg_type == "interactive":
                            envelope_id = msg.get("envelope_id", "")
                            if envelope_id:
                                try:
                                    await ws.send(json.dumps({"envelope_id": envelope_id}))
                                except Exception:
                                    logger.debug("[Slack] Failed to ACK interactive envelope")

                            payload = msg.get("payload", {})
                            payload_type = payload.get("type", "")

                            if payload_type == "block_actions":
                                from kazma_gateway.adapters.slack_callbacks import (
                                    iter_block_actions,
                                    route_swarm_bus,
                                )

                                # Audit (allowlist bypass): enforce channel + user
                                # allowlists on EVERY block_actions branch, not only
                                # the graph HITL/picker branch below. Previously the
                                # swarm-approval and dependency-install branches
                                # resolved with no check, so a non-allowlisted member
                                # could Approve a danger tool, Reject a task, or
                                # trigger a remote package install by clicking a button.
                                _ia_user = payload.get("user", {}) or {}
                                _ia_user_id = str(_ia_user.get("id", ""))
                                _ia_channel = (payload.get("channel", {}) or {}).get("id", "")
                                for value, action in iter_block_actions(payload):
                                    if self._allowed_channels and _ia_channel and _ia_channel not in self._allowed_channels:
                                        logger.info(
                                            "[Slack] Ignoring interaction from non-allowed channel %s (action=%s)",
                                            _ia_channel, action.kind,
                                        )
                                        continue
                                    if not self.actor_allowed(_ia_user_id):
                                        logger.info(
                                            "[Slack] Ignoring interaction (allowlist fail-closed) user=%s action=%s",
                                            _ia_user_id, action.kind,
                                        )
                                        from kazma_gateway.adapters.slack_commands import tell_refused_press

                                        spawn_background(tell_refused_press(self, payload, _ia_user_id),
                                                         name="slack-press-refused")
                                        break  # one press, one answer
                                    from kazma_gateway.allowlists import press_needs_admin

                                    if action.kind in ("hitl", "swarm", "run") and press_needs_admin(action.kind):
                                        # Admin gate for approval buttons
                                        # (audit 2026-09-16 F-8): audit H-8
                                        # made installs admin-grade and left
                                        # Approve — the button that turns
                                        # "wants to" into "did" — open to
                                        # anyone who may interact. No-op when
                                        # allowed_users is configured.
                                        from kazma_gateway.allowlists import is_gateway_admin

                                        if not await asyncio.to_thread(is_gateway_admin, f"slack:{_ia_user_id}", "slack"):
                                            logger.info(
                                                "[Slack] Ignoring %s approval (admin required) user=%s",
                                                action.kind, _ia_user_id,
                                            )
                                            continue
                                    if action.kind in ("sys_install", "install_dep"):
                                        # Admin gate (audit H-8): the allowlist
                                        # check above bounds who may interact at
                                        # all; installs additionally need admin.
                                        from kazma_gateway.allowlists import is_gateway_admin

                                        if not await asyncio.to_thread(is_gateway_admin, f"slack:{_ia_user_id}", "slack"):
                                            logger.info(
                                                "[Slack] Ignoring install interaction (admin required) user=%s",
                                                _ia_user_id,
                                            )
                                            continue
                                        package_name = action.package_name
                                        from kazma_core.system.runtime_manager import (
                                            trigger_package_promotion,
                                        )

                                        # Fire-and-forget: a slow pip install
                                        # (minutes) must not stall the Socket
                                        # Mode WS reader (Telegram/Discord both
                                        # use create_task here) (audit finding).
                                        spawn_background(trigger_package_promotion(package_name), name=f"slack-promote:{package_name}")
                                        response_url = payload.get("response_url", "")
                                        from kazma_gateway.adapters.slack_commands import safe_response_url

                                        # Slack's own interaction reply address only
                                        # (hooks.slack.com/actions/...), the rule
                                        # the native interactions already use.
                                        if response_url and safe_response_url(response_url, interaction=True):
                                            try:
                                                if action.kind == "sys_install":
                                                    updated_text = (
                                                        "[⏳ Installing package... please wait]"
                                                    )
                                                else:
                                                    updated_text = (
                                                        "⏳ *Installing ML dependencies "
                                                        "in the background...*"
                                                    )
                                                updated_blocks = [
                                                    {
                                                        "type": "section",
                                                        "text": {
                                                            "type": "mrkdwn",
                                                            "text": updated_text,
                                                        },
                                                    }
                                                ]
                                                async with httpx.AsyncClient(verify=shared_ssl_context()) as client:
                                                    await client.post(
                                                        response_url,
                                                        json={
                                                            "text": updated_text,
                                                            "blocks": updated_blocks,
                                                            "replace_original": True,
                                                        },
                                                    )
                                            except Exception as exc:
                                                logger.warning(
                                                    "[Slack] Failed to update interactive card: %s",
                                                    exc,
                                                )
                                    elif action.kind == "swarm":
                                        # Decide the shared request with the user who
                                        # pressed; the request's owner edits the card
                                        # to the one final outcome (Swarm audit SW-S05:
                                        # this branch replaced the card with its own
                                        # "Approved"/"Rejected" label).
                                        route_swarm_bus(value, actor=f"slack:{_ia_user_id}")
                                    elif action.kind in (
                                        "hitl",
                                        "run",
                                        "personality",
                                        "model_provider",
                                        "model_select",
                                    ) and action.text:
                                        # Graph HITL / pickers → enqueue synthetic command
                                        try:
                                            user = payload.get("user", {})
                                            channel = (
                                                payload.get("channel", {}) or {}
                                            ).get("id", "")
                                            user_id = user.get("id", "")
                                            # Audit G2b: interactive payloads (HITL approvals,
                                            # pickers) MUST respect the channel + user allowlists,
                                            # same as events. Previously any member who could see
                                            # an approval card could click Approve unchecked.
                                            if self._allowed_channels and channel and channel not in self._allowed_channels:
                                                logger.info(
                                                    "[Slack] Ignoring interaction from non-allowed channel %s",
                                                    channel,
                                                )
                                                continue
                                            if not self.actor_allowed(user_id):
                                                logger.info(
                                                    "[Slack] Ignoring interaction (allowlist fail-closed) user=%s",
                                                    user_id,
                                                )
                                                continue
                                            private_reply_id = None
                                            if (payload.get("container") or {}).get("is_ephemeral"):
                                                from kazma_gateway.adapters.slack_commands import prepare_callback

                                                private_reply_id = prepare_callback(
                                                    self, payload, envelope_id, user_id, channel
                                                )
                                                if private_reply_id is None:
                                                    continue  # Never route a private continuation publicly.
                                            incoming = IncomingMessage(
                                                platform="slack",
                                                sender_id=f"slack:{user.get('id', '')}",
                                                text=action.text,
                                                context_metadata={
                                                    "channel_id": channel,
                                                    "user_id": user.get("id", ""),
                                                    "interaction": True,
                                                    **({"native_reply_id": private_reply_id} if private_reply_id else {}),
                                                },
                                            )
                                            self._queue.put_nowait(incoming)
                                            from kazma_gateway.adapters.slack_commands import settle_callback

                                            spawn_background(
                                                settle_callback(self, payload, private_reply_id),
                                                name="slack-card-received",
                                            )
                                        except Exception as exc:
                                            logger.warning(
                                                "[Slack] Failed to enqueue interaction: %s",
                                                exc,
                                            )
                            continue

                        if msg_type == "events_api":
                            envelope_id = msg.get("envelope_id", "")
                            # ACK the event immediately
                            if envelope_id:
                                try:
                                    await ws.send(json.dumps({"envelope_id": envelope_id}))
                                except Exception:
                                    logger.debug("[Slack] Failed to ACK envelope")

                            # Parse the Slack event: accepted, or left for a
                            # reason that is recorded and logged (_accept_event).
                            payload = msg.get("payload", {})
                            event = payload.get("event", {})
                            incoming = self._accept_event(event)
                            if incoming is not None:
                                cid = incoming.context_metadata.get("channel_id", "")
                                # Heavy per-event work (private file download up
                                # to 20MB + STT) runs OFF the Socket-Mode reader
                                # loop via a per-channel serial chain — inline it
                                # used to stall every event, interaction card,
                                # and channel behind one slow file (audit L-27).
                                self._chain_channel_work(
                                    cid or "",
                                    self._finalize_event(incoming, event),
                                )
                            continue

                        logger.debug("[Slack] Socket Mode: unhandled message type: %s", msg_type)

            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._socket_ended(f"The Socket Mode connection failed: {type(exc).__name__}: {exc}")
                if not self._shutdown.is_set():
                    # The type as well: several websockets errors have an empty str(), and
                    # the log read "Socket Mode error:  — reconnecting" (2026-09-23).
                    logger.warning(
                        "[Slack] Socket Mode error: %s: %s — reconnecting in %.1fs",
                        type(exc).__name__, exc, reconnect_delay,
                    )
                    await asyncio.sleep(reconnect_delay)
                    reconnect_delay = min(reconnect_delay * 2, _SOCKET_MAX_RECONNECT_DELAY)

    # ── Polling fallback ────────────────────────────────────────────

    async def _listen_polling(self) -> None:
        """Poll Slack for new messages (fallback when no app_token)."""
        # Fetch channel list on first poll
        await self._refresh_channels()
        self._receive.connected_now(new_session=True)

        while not self._shutdown.is_set():
            try:
                await self._poll_channels()
                should_exit = await self.jitter_sleep(self._shutdown)
                if should_exit:
                    break
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("[Slack] Poll error: %s: %s", type(exc).__name__, exc)
                await asyncio.sleep(5)

    # ── Polling internals ───────────────────────────────────────────

    async def _refresh_channels(self) -> None:
        """Fetch list of channels the bot has access to."""
        try:
            resp = await self._http.post(
                f"{_SLACK_API}/conversations.list",
                json={"types": "public_channel,private_channel,im,mpim", "limit": 100},
                headers=self._headers(),
            )
            data = resp.json()
            if data.get("ok"):
                self._known_channels = data.get("channels", [])
                logger.info("[Slack] Found %d channels", len(self._known_channels))
            else:
                error = data.get("error", "unknown")
                self._receive.problem(f"Slack refused to list the bot's channels ({error})")
                if error == "missing_scope":
                    needed = data.get("needed", "")
                    logger.error(
                        "[Slack] Missing scopes for polling: needed=%s. "
                        "Add an app-level token (SLACK_APP_TOKEN) to use Socket Mode instead, "
                        "or add the required scopes in your Slack app settings.",
                        needed,
                    )
                else:
                    logger.error("[Slack] conversations.list failed: %s", error)
        except Exception as exc:
            logger.warning("[Slack] Failed to list channels: %s", exc)

    def _poll_key(self, channel: str) -> str:
        import hashlib

        # Opaque key per connection and channel. No token or chat ID in settings.
        scope = hashlib.sha256(f"{self._bot_token}\0{channel}".encode()).hexdigest()
        return f"system.slack.poll.{scope}"

    def _poll_cursor(self, channel: str, accepted: str = "") -> str:
        from kazma_core.config_store import get_config_store

        store = get_config_store()
        key = self._poll_key(channel)
        if not accepted:
            return str(store.get(key, "") or "")
        return str(store.atomic_update(key, lambda old: max(str(old or ""), accepted, key=_history_time), category="internal"))

    async def _poll_channels(self) -> None:
        """Read a fixed history window newest first, then accept oldest first."""
        for channel in self._known_channels:
            try:
                cid = channel["id"]
                latest = self._last_ts.get(cid) or await asyncio.to_thread(self._poll_cursor, cid)
                if not latest:
                    # No cursor yet (a first poll, a new channel, a new bot
                    # token): start from the newest message and answer
                    # nothing older -- never the channel's history.
                    resp = await self._http.post(f"{_SLACK_API}/conversations.history",
                                                 json={"channel": cid, "limit": 1}, headers=self._headers())
                    data = resp.json()
                    if not data.get("ok"):
                        raise RuntimeError("Slack history unavailable")
                    # An empty channel starts from now: its first message
                    # would otherwise become the cursor, and go unanswered.
                    newest = next((str(m["ts"]) for m in data.get("messages") or [] if m.get("ts")),
                                  "") or _answered_at(resp)
                    self._last_ts[cid] = await asyncio.to_thread(self._poll_cursor, cid, newest)
                    continue
                params: dict[str, Any] = {"channel": cid, "limit": 100, "inclusive": False}
                if latest:
                    params["oldest"] = latest

                pending: dict[str, dict[str, Any]] = {}
                cursors: set[str] = set()
                floor = _history_time(latest)
                ceiling = None
                while True:
                    resp = await self._http.post(f"{_SLACK_API}/conversations.history",
                                                 json=dict(params), headers=self._headers())
                    data = resp.json()
                    if not data.get("ok"):
                        raise RuntimeError("Slack history unavailable")
                    page = data.get("messages") or []
                    stamps = [str(msg["ts"]) for msg in page]
                    if ceiling is None and stamps:
                        ceiling = max(map(_history_time, stamps))
                    for ts, msg in zip(stamps, page):
                        if not ts:
                            raise ValueError("Missing history timestamp")
                        if ceiling and floor < _history_time(ts) <= ceiling:
                            pending[ts] = msg
                    cursor = (data.get("response_metadata") or {}).get("next_cursor")
                    if cursor:
                        if cursor in cursors:
                            raise RuntimeError("Slack repeated a history cursor")
                        cursors.add(cursor)
                        params["cursor"] = cursor
                    elif data.get("has_more"):
                        oldest = min(stamps, key=_history_time, default="")
                        if not oldest or ("latest" in params and _history_time(oldest) >= _history_time(params["latest"])):
                            raise RuntimeError("Slack history did not advance")
                        params.pop("cursor", None)
                        params["latest"] = oldest
                    else:
                        break

                for ts in sorted(pending, key=_history_time):
                    msg = pending[ts]
                    if (cid, ts) not in self._seen_events and not (
                            msg.get("bot_id") or not is_new_message(msg) or msg.get("user") == "USLACKBOT"):
                        if await self._handle_message(cid, msg) is False:
                            break
                        self._remember_event(cid, ts)
                    # A Slack timestamp identifies a message within its channel.
                    self._last_ts[cid] = await asyncio.to_thread(self._poll_cursor, cid, ts)
            except Exception as exc:
                logger.warning("[Slack] History poll stopped (%s)", type(exc).__name__)

    async def _handle_message(self, channel_id: str, msg: dict[str, Any]) -> bool | None:
        """Normalize a Slack message into an IncomingMessage and enqueue it."""
        event = {**msg, "channel": channel_id}
        user_id = msg.get("user", "")
        self._receive.event("message")
        self._receive.message(event_key(event), author_id=user_id, where=where_of(channel_id))
        # Enforce channel whitelist if configured
        if self._allowed_channels and channel_id not in self._allowed_channels:
            self._note_drop("channel_not_allowed", event)
            return
        if self._link_code(event, user_id, channel_id, msg.get("text")):
            return
        # The USER allowlist on the polling path too (audit H-2): this path
        # once checked channels only, and any workspace member posting in a
        # polled channel had full agent access. The one sender rule, as on
        # the socket path.
        refusal = self.sender_refusal(user_id)
        if refusal:
            self._refuse(refusal, event, user_id, channel_id, msg.get("text"))
            return

        text = msg.get("text", "").strip()
        raw_files = msg.get("files") or []
        if not text and not raw_files:
            self._note_drop("no_text", event)
            return

        username = f"slack_{user_id}" if user_id else "slack_unknown"

        attachments: list[Attachment] = []
        for f in raw_files:
            mime = (f.get("mimetype") or "").lower()
            if mime.startswith("image/"):
                kind = "image"
            elif mime.startswith("video/"):
                kind = "video"
            elif mime.startswith("audio/"):
                kind = "audio"
            else:
                kind = "file"
            attachments.append(
                Attachment(
                    kind=kind,
                    mime=mime or "application/octet-stream",
                    filename=f.get("name", "") or f"slack_{f.get('id', 'file')}",
                    url=f.get("url_private_download") or f.get("url_private"),
                    meta={"file_id": f.get("id"), "source": "slack"},
                )
            )

        msg_text = text or (f"[{attachments[0].kind}]" if attachments else "")
        incoming = IncomingMessage(
            platform="slack",
            # User-based minting — MUST match socket mode (slack_parse.py).
            # Polling previously minted slack:<channel_id>, giving the same
            # human two thread ids depending on transport; switching modes
            # orphaned all history/sessions/HITL threads.
            sender_id=f"slack:{user_id}",
            text=msg_text,
            attachments=attachments,
            context_metadata={
                "channel_id": channel_id,
                "user_id": user_id,
                "thread_ts": msg.get("thread_ts"),
                "message_ts": msg.get("ts"),
                "username": username,
                "media": bool(attachments),
            },
        )
        # Files and voice as on the Socket Mode path: the one pre-media step.
        read = await self._read_media(incoming, event)
        if read is None:
            return None
        incoming = read
        incoming.context_metadata["receive_key"] = event_key(event)
        try:
            self._queue.put_nowait(incoming)
        except asyncio.QueueFull:
            logger.warning("[Slack] Queue full, leaving the cursor before this message")
            self._receive.drop("queue_full", message_id=event_key(event), author_id=user_id)
            return False
        self._receive.note_passed_on(event_key(event))
        logger.info("[Slack] Enqueued from %s (ch=%s): %s", user_id, channel_id, logged_text(incoming.text))

    # ── Interactive builders (Telegram-parity static API) ───────────

    @staticmethod
    def build_approval_keyboard(
        request_id: str, *, details: str | None = None, **labels: Any,
    ) -> list[dict[str, Any]]:
        """Slack Block Kit for graph HITL (shared callback IDs with Telegram)."""
        from kazma_gateway.adapters.slack_blocks import build_approval_blocks

        return build_approval_blocks(request_id, details=details, **labels)

    @staticmethod
    def build_personality_keyboard(personalities: list[str]) -> list[dict[str, Any]]:
        from kazma_gateway.adapters.slack_blocks import build_personality_blocks

        return build_personality_blocks(personalities)

    @staticmethod
    def build_provider_keyboard(providers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from kazma_gateway.adapters.slack_blocks import build_provider_blocks

        return build_provider_blocks(providers)

    @staticmethod
    def build_model_keyboard(provider_name: str, models: list[str]) -> list[dict[str, Any]]:
        from kazma_gateway.adapters.slack_blocks import build_model_blocks

        return build_model_blocks(provider_name, models)

    # ── Lifecycle ───────────────────────────────────────────────────

    async def start(self, queue: asyncio.Queue[IncomingMessage], shutdown_event: asyncio.Event) -> None:
        """Override start with token check."""
        if not self._bot_token:
            logger.error("[Slack] Cannot start — no bot token")
            return
        # Who it answers is said once, where it is built (chat_adapters).
        self._queue = queue
        self._shutdown = shutdown_event
        await super().start(queue, shutdown_event)
