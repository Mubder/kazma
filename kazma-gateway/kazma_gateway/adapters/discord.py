"""Discord adapter for Kazma Gateway.

Connects to Discord via bot token, receives messages through
the gateway's message queue, and delivers outbound messages
via Discord REST API (httpx).

No webhooks, no tunnels — uses Discord Gateway WebSocket for receiving
and REST API for sending. Platform-specific IDs (channel_id, guild_id,
user_id) live in context_metadata and NEVER enter Brain state.

Environment:
    DISCORD_BOT_TOKEN — Discord bot token (NOT in kazma.yaml)

context_metadata keys:
    channel_id:  str — Discord channel ID
    guild_id:    str | None — Guild ID (None for DMs)
    user_id:     str — Discord user ID
    message_id:  str — Discord message ID
    username:    str — Discord username
    guild_name:  str | None — Guild name
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
from typing import Any

import httpx

from kazma_core.background import spawn_background
from kazma_gateway.adapters.discord_receive import DiscordReceiveLog
from kazma_gateway.receive_log import logged_text
from kazma_gateway.sender_rule import LINK_CODE, SenderGate
from kazma_gateway.gateway import (
    Attachment,
    BaseAdapter,
    IncomingMessage,
    OutboundMessage,
    RateLimiter,
)
from kazma_core.http_tls import shared_ssl_context

logger = logging.getLogger(__name__)

__all__ = [
    "DiscordAdapter",
]

_DISCORD_API = "https://discord.com/api/v10"
_DISCORD_GATEWAY = "wss://gateway.discord.gg/?v=10&encoding=json"
#: How the adapter closes a socket whose session it will resume: any code but
#: 1000/1001, which Discord reads as "the bot is done" (see _close_for_resume).
_RESUME_CLOSE_CODE = 4000
#: What the connection asks Discord for: servers (GUILDS), server messages
#: (GUILD_MESSAGES), direct messages (DIRECT_MESSAGES) and message text
#: (MESSAGE_CONTENT -- privileged: it must ALSO be on in the Developer
#: Portal, or Discord closes the connection with 4014).
_INTENTS = (1 << 0) | (1 << 9) | (1 << 12) | (1 << 15)

#: Close codes after which reconnecting can never succeed (Discord's
#: Gateway close codes, "Reconnect: false"), with what to fix. Only 4013 and
#: 4014 stopped the loop; a revoked token (4004) re-identified every 1-3 s
#: forever, against Discord's identify limit, while the Test said only
#: "connecting" (audit 2026-10-26 AUD-034).
_FATAL_CLOSE_CODES: dict[int, str] = {
    4004: (
        "Discord refused the bot token (close code 4004, authentication "
        "failed). Put the bot's current token in Settings -> Adapters & "
        "Routes -> Discord."
    ),
    4010: "Discord refused the shard Kazma sent (close code 4010, invalid shard).",
    4011: (
        "Discord requires this bot to shard (close code 4011, sharding "
        "required): it is in too many servers for one connection."
    ),
    4012: "Discord refused the gateway API version (close code 4012).",
    4013: (
        "Discord refused the intents Kazma asked for (close code 4013, "
        "invalid intents)."
    ),
    4014: (
        "Discord refused a privileged intent (close code 4014). Enable "
        "'MESSAGE CONTENT INTENT' under Discord Developer Portal -> "
        "Application -> Bot -> Privileged Gateway Intents, then restart Kazma."
    ),
}
#: Reconnects after a connection that never reached READY / RESUMED back off
#: exponentially, 2 s doubling to this cap (with +-25 % jitter).
_RECONNECT_BACKOFF_MAX_S = 60.0
#: The least wait after the server closed the socket cleanly (no op 7/op 9):
#: such a close used to reconnect with no delay at all.
_CLEAN_CLOSE_MIN_S = 1.0



def _press_needs_admin() -> str:
    """What a press on an approval only the admin answers is told, and how
    one becomes able, in the install's language (``approval_words``: the
    adapter does not know the presser's; English for everyone before the
    review of 699e2edc6, M2)."""
    from kazma_gateway.allowlists import admin_hint
    from kazma_gateway.approval_words import install_word

    return install_word("gateway.press.needs_admin_discord", hint=lambda lang: admin_hint(lang))


def _reconnect_backoff(failures: int) -> float:
    """Seconds to wait after *failures* connections in a row that never got
    to READY / RESUMED: 2, 4, 8 ... capped at ``_RECONNECT_BACKOFF_MAX_S``,
    each +-25 % so a fleet of restarts does not identify in step."""
    base = min(_RECONNECT_BACKOFF_MAX_S, 2.0 ** max(1, failures))
    return base * random.uniform(0.75, 1.25)


# Rate-limit constants
_SEND_MAX_RETRIES = 3
_SEND_BASE_DELAY = 1.0


class DiscordAdapter(SenderGate, BaseAdapter):
    """Discord bot adapter using Gateway WebSocket + REST API.

    Receives messages via Discord Gateway WebSocket (long-lived connection).
    Sends messages via REST API POST /channels/{channel_id}/messages.

    Args:
        token:           Discord bot token.
        allowed_guilds:  Optional whitelist of guild IDs (empty = allow all).
        allowed_users:   Optional whitelist of Discord user IDs (empty = only
                         the owner's own ids Kazma knows, or everyone with
                         ``allow_all``: ``sender_rule``). Stored as strings to
                         match how Discord snowflake IDs are parsed.

    context_metadata keys (carried in every IncomingMessage):
        channel_id:  str
        guild_id:    str | None
        user_id:     str
        message_id:  str
        username:    str
        guild_name:  str | None
    """

    name = "discord"

    def __init__(
        self,
        token: str,
        allowed_guilds: list[str] | None = None,
        allowed_users: list[str] | None = None,
        allow_all: bool = False,
    ) -> None:
        super().__init__()
        self._token = token
        self._allowed_guilds = set(allowed_guilds or [])
        self._allowed_users = set(allowed_users or [])
        self._allow_all = allow_all
        self._http: httpx.AsyncClient | None = None
        self._rate_limiter = RateLimiter(max_per_second=5)
        self._ws = None
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._sequence: int | None = None
        self._session_id: str | None = None
        # READY's resume_gateway_url. Discord answers a Resume sent anywhere
        # else with op 9, and the session is lost (see _gateway_url).
        self._resume_url: str | None = None
        # Whether the current connection reached READY / RESUMED: one that
        # did not counts toward the reconnect backoff (AUD-034).
        self._reached_ready = False
        # Per-channel serial chains for message processing (voice fetch +
        # STT): keeps arrival order within a channel so a slow transcription
        # can no longer enqueue AFTER a later text message and swap turn
        # order (audit L-28; same pattern as Telegram's _chat_chains).
        self._channel_chains: dict[str, asyncio.Task] = {}
        # What the connection received and why each unanswered message was
        # left (discord_receive); the connector Test shows it.
        self._receive = DiscordReceiveLog()
        from kazma_gateway.adapters.native_replies import NativeReplies

        self._native_replies = NativeReplies(ttl=15 * 60)

    def set_allowed_users(self, user_ids: list[str] | set[str]) -> None:
        """Replace the user allowlist at runtime (mirrors Telegram).

        This replaces direct assignment to the private ``_allowed_users``
        attribute so callers don't reach into internals.
        """
        self._allowed_users = {str(uid) for uid in user_ids}

    def set_allowed_guilds(self, guild_ids: list[str] | set[str]) -> None:
        """Answer server messages from these servers only (direct messages
        always); empty = every server. The Settings card's Guild ID, applied
        live (``allowlists.apply_adapter_allowlists``)."""
        self._allowed_guilds = {str(g).strip() for g in guild_ids if str(g).strip()}

    def diagnostics(self) -> dict[str, Any]:
        """The live receive record for the connector Test (plain data)."""
        return {
            **self._receive.snapshot(),
            **self.admission(),
            "allowed_guilds": sorted(self._allowed_guilds),
        }

    async def listen(
        self,
        queue: asyncio.Queue[IncomingMessage],
        shutdown_event: asyncio.Event,
    ) -> None:
        """Connect to Discord Gateway and enqueue normalized messages.

        Uses Discord Gateway WebSocket for receiving events.
        Falls back to polling if WebSocket fails.

        Args:
            queue:          The unified message bus.
            shutdown_event: Signals when to stop.
        """
        # Who it answers is said once, where it is built (chat_adapters).
        self._queue = queue  # for interaction → synthetic slash enqueue
        self._http = httpx.AsyncClient(
            base_url=_DISCORD_API,
            timeout=httpx.Timeout(30.0, connect=5.0),
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            headers={"Authorization": f"Bot {self._token}"},
            verify=shared_ssl_context(),
        )

        try:
            logger.info("[discord] Starting Discord gateway connection")

            # Connections in a row that never reached READY / RESUMED.
            failures = 0
            while not shutdown_event.is_set():
                self._reached_ready = False
                try:
                    wait = await self._connect_gateway(queue, shutdown_event)
                    failures = 0 if self._reached_ready else failures + 1
                    if failures and not shutdown_event.is_set():
                        # Discord closed a connection before it was up: back
                        # off, never reconnect at once (audit 2026-10-26
                        # AUD-034).
                        wait = max(wait or 0.0, _reconnect_backoff(failures))
                    if wait:
                        # Discord's rule after a non-resumable op 9: wait
                        # 1-5 s before a fresh Identify. The socket is
                        # already closed; shutdown cuts the wait short.
                        try:
                            await asyncio.wait_for(shutdown_event.wait(), timeout=wait)
                        except TimeoutError:
                            pass
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    # Close codes after which reconnecting can never succeed
                    # (a refused token, intents, shards): stop, and say what
                    # to fix -- in the log AND in the connection's record,
                    # which the connector Test shows.
                    _close_code = getattr(getattr(exc, "rcvd", None), "code", None)
                    fatal = _FATAL_CLOSE_CODES.get(_close_code) if isinstance(_close_code, int) else None
                    if fatal is not None:
                        logger.critical("[discord] %s Not reconnecting.", fatal)
                        self._receive.disconnected(fatal)
                        break
                    failures = 0 if self._reached_ready else failures + 1
                    err_msg = str(exc) or exc.__class__.__name__
                    logger.warning("[discord] Gateway connection dropped (%s) — reconnecting...", err_msg)
                    if failures:
                        self._receive.problem(f"The connection dropped before Discord answered: {err_msg}")
                        try:
                            await asyncio.wait_for(
                                shutdown_event.wait(), timeout=_reconnect_backoff(failures),
                            )
                            break
                        except TimeoutError:
                            continue
                    if await self.jitter_sleep(shutdown_event):
                        break
                    continue
                finally:
                    # Whatever ended this connection, it is not up until the
                    # next READY / RESUMED says so.
                    self._receive.disconnected()

        finally:
            if self._heartbeat_task:
                from kazma_core.bounded_cancel import cancel_and_wait

                await cancel_and_wait(self._heartbeat_task, what="Discord heartbeat")
            if self._http:
                await self._http.aclose()
                self._http = None
            logger.info("[discord] Gateway listener stopped")

    def _gateway_url(self) -> str:
        """Where to connect: READY's resume URL when resuming, else the default.

        Discord answers a Resume on any URL but the ``resume_gateway_url``
        it sent in READY with op 9, not resumable. The adapter always used
        the default URL, so every hourly-or-so reconnect request (op 7)
        ended in a new session -- seven of seven on the live install on
        2026-09-25 -- and messages sent in the gap were never delivered. The
        other half is how the old socket closes (``_close_for_resume``).
        """
        if self._session_id and self._sequence is not None and self._resume_url:
            return self._resume_url.rstrip("/") + "/?v=10&encoding=json"
        return _DISCORD_GATEWAY

    async def _connect_gateway(
        self,
        queue: asyncio.Queue[IncomingMessage],
        shutdown_event: asyncio.Event,
    ) -> float | None:
        """Connect to Discord Gateway WebSocket and process events.

        Returns how long to wait before connecting again (Discord's 1-5 s
        after an invalid session), or None to reconnect at once.
        """
        try:
            import websockets

            from kazma_gateway.adapters.ws_shutdown import (
                CLOSE_TIMEOUT_S,
                closes_on_shutdown,
            )

            async with websockets.connect(
                self._gateway_url(), close_timeout=CLOSE_TIMEOUT_S
            ) as ws, closes_on_shutdown(
                ws, shutdown_event
            ):
                self._ws = ws
                logger.info("[discord] Connected to Discord Gateway")

                # Wait for Hello
                hello = json.loads(await ws.recv())
                heartbeat_interval = hello["d"]["heartbeat_interval"] / 1000

                # Cancel previous heartbeat task before starting a new one
                if self._heartbeat_task and not self._heartbeat_task.done():
                    self._heartbeat_task.cancel()
                # Start heartbeat
                self._heartbeat_task = asyncio.create_task(self._heartbeat(ws, heartbeat_interval, shutdown_event))

                # Send Resume or Identify
                if self._session_id and self._sequence is not None:
                    logger.info(
                        "[discord] Sending op 6 Resume (session=%s, seq=%s)",
                        self._session_id, self._sequence,
                    )
                    await ws.send(
                        json.dumps(
                            {
                                "op": 6,
                                "d": {
                                    "token": self._token,
                                    "session_id": self._session_id,
                                    "seq": self._sequence,
                                },
                            }
                        )
                    )
                else:
                    logger.info("[discord] Sending op 2 Identify (intents=%d)", _INTENTS)
                    await ws.send(
                        json.dumps(
                            {
                                "op": 2,
                                "d": {
                                    "token": self._token,
                                    # GUILDS + GUILD_MESSAGES + MESSAGE_CONTENT
                                    # (privileged — must ALSO be enabled in the
                                    # Discord Developer Portal, or the gateway
                                    # closes with 4014) + DIRECT_MESSAGES.
                                    # Without MESSAGE_CONTENT, guild messages
                                    # arrive with empty content (2023 enforcement)
                                    # and DMs require DIRECT_MESSAGES.
                                    "intents": _INTENTS,
                                    "properties": {"os": "linux", "browser": "kazma", "device": "kazma"},
                                },
                            }
                        )
                    )

                # Process events
                async for raw_msg in ws:
                    if shutdown_event.is_set():
                        break

                    try:
                        msg = json.loads(raw_msg)
                    except json.JSONDecodeError:
                        continue

                    op = msg.get("op")
                    t = msg.get("t")
                    d = msg.get("d")
                    s = msg.get("s")

                    if s is not None:
                        self._sequence = s
                    if op == 0 and t:
                        self._receive.event(str(t))

                    # Dispatch
                    if op == 0 and t == "READY":
                        self._session_id = d.get("session_id") if isinstance(d, dict) else None
                        self._resume_url = (
                            str(d.get("resume_gateway_url") or "") or None
                            if isinstance(d, dict)
                            else None
                        )
                        self._receive.ready(d)
                        self._reached_ready = True
                        from kazma_gateway.adapters.discord_commands import register

                        application = str((d.get("application") or {}).get("id") or (d.get("user") or {}).get("id") or "")
                        if application and application.isdecimal():
                            spawn_background(register(self, application), name="discord-register-commands")
                        logger.info("[discord] Gateway READY, session_id=%s", self._session_id)

                    elif op == 0 and t == "RESUMED":
                        self._receive.resumed()
                        self._reached_ready = True
                        logger.info("[discord] Gateway session resumed successfully")

                    elif op == 0 and t == "MESSAGE_CREATE":
                        parsed = self._accept_message(d)
                        if parsed is not None:
                            # Voice fetch + transcribe run off the receive loop,
                            # on a per-channel serial chain (audit L-28).
                            self._chain_channel_work(
                                str(
                                    (parsed.context_metadata or {}).get("channel_id")
                                    or (parsed.context_metadata or {}).get("user_id")
                                    or "?"
                                ),
                                self._process_and_enqueue(parsed, queue),
                            )

                    elif op == 0 and t == "INTERACTION_CREATE":
                        # HITL approval button press — route to the active
                        # DiscordBusAdapter so it resolves the asyncio.Event
                        # the paused swarm worker is awaiting.
                        await self._handle_interaction(d)

                    elif op == 7:  # Reconnect
                        logger.info("[discord] Gateway requested reconnect")
                        await self._close_for_resume(ws)
                        return None

                    elif op == 9:  # Invalid session
                        resumable = bool(d)
                        logger.warning("[discord] Invalid session (resumable=%s) — will reconnect", resumable)
                        if not resumable:
                            self._session_id = None
                            self._sequence = None
                            self._resume_url = None
                            return random.uniform(1.0, 5.0)
                        await self._close_for_resume(ws)
                        return None

                    elif op == 1:  # Discord asks for a heartbeat now
                        await ws.send(json.dumps({"op": 1, "d": self._sequence}))

                    elif op == 11:  # Heartbeat ACK
                        pass

                if not shutdown_event.is_set():
                    # Discord closed the socket cleanly without asking for a
                    # reconnect: never connect again at once (AUD-034).
                    logger.info("[discord] Gateway closed the connection; reconnecting")
                    return _CLEAN_CLOSE_MIN_S

        except ImportError:
            logger.error("[discord] websockets package not installed — run: pip install websockets")
            await asyncio.sleep(10)

    async def _close_for_resume(self, ws: Any) -> None:
        """Close the socket so that its session can be resumed.

        Discord ends a session whose socket closes with 1000 or 1001 -- the
        code leaving ``async with websockets.connect(...)`` sends -- and then
        answers the Resume with op 9, not resumable. After the resume-URL fix
        of 2026-09-25 every reconnect request still ended that way (five of
        five on the live install, 2026-09-29), and what was said to the bot
        in the gap was never delivered. Any other code keeps the session.
        """
        from websockets.exceptions import WebSocketException

        try:
            await ws.close(code=_RESUME_CLOSE_CODE, reason="reconnect")
        except (OSError, WebSocketException):
            # Already gone: nothing was closed as "normal", the session stays.
            logger.debug("[discord] close before resume failed", exc_info=True)

    def _accept_message(self, data: Any) -> IncomingMessage | None:
        """The MESSAGE_CREATE to answer, or None -- with the reason recorded
        and logged. Every way a message is left passes through here: until
        2026-09-29 three of them (no text, another server, a bot) said
        nothing, and a week of the owner's messages vanished without a line."""
        from kazma_gateway.adapters.discord_parse import drop_reason

        d = data if isinstance(data, dict) else {}
        author = d.get("author") or {}
        self._receive.message(
            d.get("id"),
            author_id=author.get("id"),
            person=not author.get("bot"),
            where=f"server {d['guild_id']}" if d.get("guild_id") else "a direct message",
        )
        parsed = self._parse_message(data)
        if parsed is None:
            self._note_drop(drop_reason(data), data)
            return None
        meta = parsed.context_metadata or {}
        if self._allowed_guilds:
            gid = meta.get("guild_id")
            if gid and gid not in self._allowed_guilds:
                self._note_drop("server_not_allowed", data)
                return None
        # A link code (Spaces S3-01) is answered by the link flow, before the
        # sender rule: its sender is not linked yet.
        if self.link_attempted(
            meta.get("user_id"), parsed.text,
            direct=not meta.get("guild_id"),
            target_id=f"discord:{meta.get('channel_id')}",
            context_metadata={"channel_id": meta.get("channel_id")},
        ):
            self._note_drop(LINK_CODE, data)
            return None
        # The one sender rule (sender_rule): a stranger writing in a direct
        # message is told once a day that this bot is private.
        refusal = self.sender_refusal(meta.get("user_id"))
        if refusal:
            self._note_drop(refusal, data)
            self.tell_refused_sender(
                refusal,
                user_id=meta.get("user_id"),
                direct=not meta.get("guild_id"),
                target_id=f"discord:{meta.get('channel_id')}",
                context_metadata={"channel_id": meta.get("channel_id")},
                user_text=parsed.text,
            )
            return None
        return parsed

    #: Drops that point at a setting to fix (a WARNING, throttled -- the
    #: shared rule in ReceiveLog.log_drop).
    _DROP_WARNINGS = frozenset({"no_text", "no_allowlist", "server_not_allowed", "queue_full"})

    def _note_drop(self, reason: str, data: Any) -> None:
        record = self._receive.drop_event(reason, data)
        self._receive.log_drop(logger, "discord", record, warn=self._DROP_WARNINGS)

    async def _process_and_enqueue(
        self, msg: IncomingMessage, queue: asyncio.Queue[IncomingMessage]
    ) -> None:
        """Transcribe voice attachments, then put the message on the bus."""
        meta = msg.context_metadata or {}
        raw = {"id": meta.get("message_id"), "author": {"id": meta.get("user_id")},
               "channel_id": meta.get("channel_id"), "guild_id": meta.get("guild_id")}
        try:
            from kazma_gateway.guide_command import help_as_typed

            if help_as_typed(msg.text):
                msg.attachments = []  # Help reads its words alone: nothing fetched or transcribed
            else:
                msg = await self._maybe_transcribe_audio(msg)
            from kazma_gateway.adapters.voice_helpers import VOICE_OFF, tell_voice_off

            words = msg.context_metadata.get(VOICE_OFF)
            if words:
                # Their "Images and voice" is off (People): not transcribed,
                # told once, not handed on.
                self._note_drop(VOICE_OFF, raw)
                where = meta.get("discord_thread_id") or meta.get("channel_id")
                await tell_voice_off(self, f"discord:{where}", msg.context_metadata, words)
                return
            try:
                # The record's id for it, so a message the gateway leaves (its
                # flood guard) is recorded under the same id.
                msg.context_metadata["receive_key"] = meta.get("message_id")
                queue.put_nowait(msg)
                self._receive.note_passed_on(meta.get("message_id"))
                logger.info(
                    "[discord] Enqueued from %s (ch=%s): %s",
                    msg.context_metadata.get("username", "?"),
                    msg.context_metadata.get("channel_id", "?"),
                    logged_text(msg.text),
                )
            except asyncio.QueueFull:
                self._note_drop("queue_full", raw)
        except Exception:
            self._receive.drop_event("processing_failed", raw)
            logger.exception("[discord] Failed to process message in background")

    def _chain_channel_work(self, chain_key: str, coro: Any) -> None:
        """Run *coro* after the previous work for *chain_key* finishes.

        Keeps arrival order within a channel — a voice note being transcribed
        used to enqueue AFTER a later text message and swap the turns (audit
        L-28) — while the receive loop returns immediately.

        This is a method, not a closure inside the receive loop, on purpose.
        The closure read the previous task and the parsed message only when
        its task first ran; ``websockets`` hands out buffered frames without
        suspending, so a burst rebound both names first and a burst of four
        was delivered as the last message four times (audit 2026-09-22).
        Here both are bound when this is called. Same shape as Slack's
        ``_chain_channel_work`` and Telegram's ``_process_update_chained``.
        """
        prev = self._channel_chains.get(chain_key)
        task = asyncio.get_running_loop().create_task(
            self._run_chained(chain_key, prev, coro)
        )
        self._channel_chains[chain_key] = task

    async def _run_chained(
        self, chain_key: str, prev: asyncio.Task | None, coro: Any
    ) -> None:
        started = False
        try:
            if prev is not None and not prev.done():
                # wait() rather than await: the previous message's failure or
                # cancellation is its own, and must not abort this one.
                await asyncio.wait({prev})
            started = True
            await coro
        finally:
            if not started:
                coro.close()  # cancelled while waiting; never ran
            if self._channel_chains.get(chain_key) is asyncio.current_task():
                self._channel_chains.pop(chain_key, None)

    async def _heartbeat(
        self,
        ws: Any,
        interval: float,
        shutdown_event: asyncio.Event,
    ) -> None:
        """Send periodic heartbeats to Discord Gateway."""
        try:
            while not shutdown_event.is_set():
                await asyncio.sleep(interval * (0.8 + random.uniform(0, 0.2)))
                await ws.send(json.dumps({"op": 1, "d": self._sequence}))
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug("[discord] Heartbeat stopped (%s)", exc)

    async def _handle_interaction(self, data: dict[str, Any]) -> None:
        """Route Discord component interactions via shared callback schemes.

        Handles swarm HITL, dependency install, and graph-HITL button IDs
        (``hitl:approve:{id}``) using :mod:`discord_callbacks`.
        """
        if data.get("type") == 2:
            from kazma_gateway.adapters.discord_commands import handle

            await handle(self, data)
            return
        from kazma_gateway.adapters.discord_callbacks import (
            is_install_action,
            package_from_install,
            parse_custom_id,
            route_swarm_bus,
        )

        interaction_id = data.get("id", "")
        interaction_token = data.get("token", "")
        component_data = data.get("data", {})
        custom_id = component_data.get("custom_id", "")
        action = parse_custom_id(custom_id)

        async def _ack(payload: dict[str, Any]) -> None:
            try:
                if not self._http:
                    self._http = httpx.AsyncClient(
                        base_url=_DISCORD_API,
                        timeout=15.0,
                        headers={"Authorization": f"Bot {self._token}"},
                        verify=shared_ssl_context(),
                    )
                await self._http.post(
                    f"/interactions/{interaction_id}/{interaction_token}/callback",
                    json=payload,
                )
            except Exception as exc:
                logger.debug("[discord] Interaction ack failed: %s", exc)

        # Audit (allowlist bypass): enforce the user allowlist on EVERY interaction
        # branch, not only the graph HITL/picker branch below. Previously the
        # swarm-approval and dependency-install branches resolved with no user
        # check, so a non-allowlisted guild member could Approve a danger tool,
        # Reject a task, or trigger a remote package install by clicking a button.
        _ia_user = data.get("member", {}).get("user") or data.get("user") or {}
        _ia_user_id = str(_ia_user.get("id", ""))
        if not self.actor_allowed(_ia_user_id):
            logger.info(
                "[discord] Ignoring interaction (allowlist fail-closed) user=%s action=%s",
                _ia_user_id, action.kind,
            )
            # Only the person who pressed sees why (flags 64), when they are
            # someone Kazma knows; anyone else's press is left as it was.
            why = self.press_refusal_text(_ia_user_id)
            await _ack({"type": 4, "data": {"content": why, "flags": 64}} if why else {"type": 6})
            return
        # The server allowlist too, as messages and slash commands apply it
        # (audit 2026-10-26 AUD-066): a button pressed in a server Kazma is
        # limited away from was answered like one in an allowed server.
        _ia_guild = str(data.get("guild_id") or "")
        if _ia_guild and self._allowed_guilds and _ia_guild not in self._allowed_guilds:
            logger.info(
                "[discord] Ignoring interaction from a server not allowed guild=%s action=%s",
                _ia_guild, action.kind,
            )
            await _ack({"type": 6})
            return

        # Admin gate for approval buttons (audit 2026-09-16 F-8). Audit H-8
        # made installs admin-grade and stopped there, leaving the privilege
        # model upside down: pressing Approve on a shell_exec / vault_retrieve
        # card was less privileged than installing a package. No-op in the
        # shipped posture (allowed_users, or the owner's own id, ⇒ admin); it
        # bites only with the open switch, where any guild member could
        # otherwise answer the operator.
        from kazma_gateway.allowlists import press_keeps_card, press_needs_admin

        if action.kind in ("hitl", "swarm", "run") and press_needs_admin(action.kind):
            from kazma_gateway.allowlists import is_gateway_admin

            if not await asyncio.to_thread(is_gateway_admin, f"discord:{_ia_user_id}", "discord"):
                logger.info(
                    "[discord] Ignoring %s approval (admin required) user=%s",
                    action.kind, _ia_user_id,
                )
                await _ack(
                    {
                        "type": 7,
                        "data": {
                            "content": _press_needs_admin(),
                            "embeds": [],
                            "components": [],
                        },
                    }
                )
                return

        if is_install_action(custom_id):
            # Admin gate (audit H-8): package installs are admin-grade; the
            # allowlist check above only bounds who may chat/click at all.
            from kazma_gateway.allowlists import is_gateway_admin

            if not await asyncio.to_thread(is_gateway_admin, f"discord:{_ia_user_id}", "discord"):
                logger.info(
                    "[discord] Ignoring install interaction (admin required) user=%s",
                    _ia_user_id,
                )
                await _ack(
                    {
                        "type": 7,
                        "data": {
                            "content": "⛔ Admin privilege required to install packages.",
                            "embeds": [],
                            "components": [],
                        },
                    }
                )
                return
            package_name = package_from_install(custom_id)
            from kazma_core.system.runtime_manager import trigger_package_promotion

            spawn_background(trigger_package_promotion(package_name), name=f"discord-promote:{package_name}")
            content = (
                "[⏳ Installing package... please wait]"
                if action.kind == "sys_install"
                else "⏳ Installing ML dependencies in the background..."
            )
            await _ack(
                {
                    "type": 7,
                    "data": {"content": content, "embeds": [], "components": []},
                }
            )
            return

        if action.kind == "swarm":
            # Decide the shared request with the user who pressed; the card
            # keeps its buttons until the request's owner edits it to the one
            # final outcome (Swarm audit SW-S05: this branch used to write
            # "Approved"/"Rejected" itself, whatever the request ended as).
            task_id = route_swarm_bus(custom_id, actor=f"discord:{_ia_user_id}")
            if task_id is not None:
                logger.info("[discord] Swarm approval answered: %s by %s", task_id, _ia_user_id)
            await _ack({"type": 6})
            return

        # Graph HITL / personality / model pickers → synthetic slash into queue
        if action.kind in ("hitl", "run", "personality", "model_provider", "model_select") and action.text:
            try:
                user = data.get("member", {}).get("user") or data.get("user") or {}
                channel_id = str(data.get("channel_id") or "")
                user_id = str(user.get("id", ""))
                private_reply_id = None
                private_component = bool((data.get("message") or {}).get("flags", 0) & 64)
                if private_component:
                    from kazma_gateway.adapters.discord_commands import prepare_callback

                    private_reply_id = await prepare_callback(self, data, user_id, channel_id)
                    if private_reply_id is None:
                        return  # A private response must never fall back to the public channel.
                # The top of the handler asked the sender rule (actor_allowed).
                msg = IncomingMessage(
                    platform="discord",
                    sender_id=(
                        f"discord:{user_id}:{channel_id}"
                        if user_id
                        else f"discord:{channel_id}"
                    ),
                    text=action.text,
                    context_metadata={
                        "channel_id": channel_id,
                        # The server the card is in: a press in a server
                        # channel is never a direct chat (the stage 3
                        # review, M5: it bound the presser's personal space).
                        "guild_id": str(data.get("guild_id") or "") or None,
                        "user_id": str(user.get("id", "")),
                        "username": user.get("username", ""),
                        "interaction": True,
                        **({"native_reply_id": private_reply_id} if private_reply_id else {}),
                    },
                )
                queue = getattr(self, "_queue", None) or getattr(self, "queue", None)
                if queue is not None:
                    queue.put_nowait(msg)
            except Exception as exc:
                logger.warning("[discord] Failed to enqueue interaction command: %s", exc)
            old_content = data.get("message", {}).get("content", "")
            if private_component:
                return  # Already acknowledged before enqueueing.
            from kazma_gateway.run_cards import press_keeps_buttons

            if press_keeps_buttons(action) or press_keeps_card(action.kind, direct=not data.get("guild_id")):
                # A run card's Diagnose decides nothing, and in a server
                # channel the handler says whose press counts (S3-04): leave
                # the card as it is.
                await _ack({"type": 6})
                return
            await _ack({"type": 7, "data": {"content": old_content, "components": []}})
            return

        # Unknown component — ignore
        return

    def _parse_message(self, data: dict[str, Any] | None) -> IncomingMessage | None:
        """Parse a Discord MESSAGE_CREATE event into an IncomingMessage.

        Delegates to :mod:`discord_parse` (Telegram-style pure helper module).
        """
        from kazma_gateway.adapters.discord_parse import parse_message_create

        return parse_message_create(data)

    # ── Typing indicator (fire-and-forget) ──────────────────────────

    async def _trigger_typing(self, channel_id: str) -> None:
        """Fire a 'typing…' indicator on a Discord channel (fire-and-forget)."""
        cid = channel_id.split(":", 1)[1] if ":" in channel_id else channel_id
        try:
            if not self._http:
                return
            await self._http.post(f"/channels/{cid}/typing")
        except Exception:
            # fire-and-forget
            logger.debug("[Discord] typing indicator failed", exc_info=True)

    def _plan_client(self) -> Any:
        if not self._http:
            self._http = httpx.AsyncClient(
                base_url=_DISCORD_API,
                timeout=httpx.Timeout(30.0, connect=5.0),
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
                headers={"Authorization": f"Bot {self._token}"},
                verify=shared_ssl_context(),
            )
        return self._http

    async def plan_send(self, target: str, text: str) -> str:
        """Send the plan card. Discord's message id, or ""."""
        if not target or not text:
            return ""
        from kazma_gateway import outbound_flags

        try:
            resp = await self._plan_client().post(
                f"/channels/{target}/messages",
                json=outbound_flags.discord({"content": text[:2000]}),
            )
        except (httpx.HTTPError, OSError, ValueError):
            logger.warning("[discord] plan send failed", exc_info=True)
            return ""
        if resp.status_code >= 400:
            logger.warning("[discord] plan send %s", resp.status_code)
            return ""
        try:
            return str((resp.json() or {}).get("id") or "")
        except (httpx.HTTPError, OSError, ValueError):
            return ""

    async def plan_edit(self, target: str, message_id: str, text: str) -> bool:
        """Edit the one plan message."""
        if not target or not message_id or not text:
            return False
        from kazma_gateway import outbound_flags

        try:
            resp = await self._plan_client().patch(
                f"/channels/{target}/messages/{message_id}",
                json=outbound_flags.discord({"content": text[:2000]}),
            )
        except (httpx.HTTPError, OSError, ValueError):
            logger.warning("[discord] plan edit failed", exc_info=True)
            return False
        if resp.status_code >= 400:
            logger.warning("[discord] plan edit %s", resp.status_code)
            return False
        return True

    async def send(self, outbound: OutboundMessage) -> bool:
        """Send a message to a Discord channel via REST API.

        Extracts channel_id from outbound.context_metadata or
        falls back to parsing from outbound.target_id.

        Args:
            outbound: The OutboundMessage to deliver.

        Returns:
            True if sent successfully.
        """
        if outbound.context_metadata.get("native_reply_id"):
            from kazma_gateway.adapters.discord_commands import send

            return await send(self, outbound)
        from kazma_gateway import send_report
        from kazma_gateway.adapters.discord_send import chunk_message, resolve_channel_id, sanitize_outbound

        # Fire typing indicator before sending
        spawn_background(self._trigger_typing(outbound.target_id), name="discord-typing")
        if not self._http:
            self._http = httpx.AsyncClient(
                base_url=_DISCORD_API,
                timeout=httpx.Timeout(30.0, connect=5.0),
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
                headers={"Authorization": f"Bot {self._token}"},
                verify=shared_ssl_context(),
            )

        channel_id = resolve_channel_id(outbound.context_metadata, outbound.target_id)
        if not channel_id:
            logger.error("[discord] No channel_id available for send()")
            return False

        # Send with 429 retry — chunk long messages into Discord-safe pieces.
        # Audit G9b: sanitize @everyone/@here and raw mention markup first so
        # untrusted agent/tool output can't ping/broadcast.
        chunks = chunk_message(sanitize_outbound(outbound.text or ""))
        all_sent = True
        for chunk in chunks:
            # Set only on a 2xx (FA-105): a chunk still rate-limited when the
            # retries ran out was counted sent, and a reminder Discord never
            # took was acknowledged by the cron outbox.
            chunk_sent = False
            limited = False
            for attempt in range(_SEND_MAX_RETRIES):
                limited = False
                try:
                    await self._rate_limiter.acquire()
                    from kazma_gateway import outbound_flags

                    # No embeds: Discord would fetch any link the model wrote (FA-128).
                    payload: dict[str, Any] = outbound_flags.discord({"content": chunk})
                    # Attach interactive components on the first chunk only
                    comps = outbound.context_metadata.get("components")
                    if comps and chunk is chunks[0]:
                        payload["components"] = comps
                    resp = await self._http.post(
                        f"/channels/{channel_id}/messages",
                        json=payload,
                    )

                    if resp.status_code == 429:
                        limited = True
                        if attempt + 1 >= _SEND_MAX_RETRIES:
                            break  # no wait after the last try
                        body = resp.json()
                        retry_after = body.get("retry_after", _SEND_BASE_DELAY * (2**attempt))
                        jitter = random.uniform(0.5, 1.5)
                        wait = retry_after + jitter
                        logger.warning(
                            "[discord] Rate-limited (429) — retrying in %.1fs (attempt %d/%d)",
                            wait,
                            attempt + 1,
                            _SEND_MAX_RETRIES,
                        )
                        await asyncio.sleep(wait)
                        continue

                    resp.raise_for_status()
                    chunk_sent = True
                    send_report.part_delivered()
                    break  # success — move to next chunk
                except httpx.HTTPStatusError as exc:
                    send_report.part_failed(exc)
                    logger.error("[discord] HTTP %d on send to %s: %s", exc.response.status_code, channel_id, exc.response.text[:200])
                    break
                except Exception as exc:
                    logger.error("[discord] Send failed: %s: %s", type(exc).__name__, str(exc)[:200])
                    # A read timeout after the request left: it may have
                    # arrived (the chat outbox never sends it twice).
                    send_report.part_failed(exc)
                    break
            if not chunk_sent:
                if limited:
                    logger.error("[discord] still rate-limited after %d tries: %s not sent",
                                 _SEND_MAX_RETRIES, channel_id)
                all_sent = False
                break  # the rest would arrive without this part, or meet the same limit

        if all_sent:
            logger.debug("[discord] Sent to channel %s: %.80s", channel_id, outbound.text)
            # Deliver any media attachments after the text. A refused upload
            # is a failed send (audit 2026-10-26 AUD-032, §51); every
            # attachment is still tried.
            for att in outbound.attachments:
                if await self._send_attachment(channel_id, att):
                    send_report.part_delivered()
                else:
                    all_sent = False
            # Voice reply: if the inbound turn was transcribed audio and TTS
            # is enabled, synthesize the text and send it back as audio.
            if outbound.context_metadata.get("voice_transcribed") and outbound.text:
                spawn_background(self._send_voice_reply(channel_id, outbound.text, outbound.context_metadata),
                                 name="discord-voice-reply")
        return all_sent

    async def _send_voice_reply(self, channel_id: str, text: str, context_metadata: dict[str, Any]) -> bool:
        """Synthesize *text* and upload it as an audio attachment (TG-depth path),
        when the reply's turn may be spoken (``voice_helpers.should_send_tts_reply``)."""
        if not self._http:
            return False
        from kazma_gateway.adapters.discord_stt import send_voice_reply

        return await send_voice_reply(
            http=self._http,
            channel_id=channel_id,
            text=text,
            rate_limiter=self._rate_limiter,
            context_metadata=context_metadata,
        )

    async def _maybe_transcribe_audio(self, msg: IncomingMessage) -> IncomingMessage:
        """Telegram-depth STT: size caps, language, provider, metadata tags."""
        from kazma_gateway.adapters.discord_stt import transcribe_message

        return await transcribe_message(msg)

    async def _send_attachment(self, channel_id: str, att: Attachment) -> bool:
        """Upload one attachment to a Discord channel via multipart.

        Discord's create-message endpoint accepts ``files[N]`` parts plus a
        ``payload_json`` describing the message. Bytes come from ``att.data``
        or, failing that, are fetched from ``att.url``.
        """
        if self._http is None:
            return False

        data = att.data
        if data is None and att.url:
            try:
                from kazma_gateway.adapters.downloads import public_attachment_download

                data = await public_attachment_download(att.url)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[discord] attachment fetch failed: %s", type(exc).__name__)
                return False
        if not data:
            return False

        safe_name = att.filename or f"kazma_{att.kind}"
        try:
            await self._rate_limiter.acquire()
            resp = await self._http.post(
                f"/channels/{channel_id}/messages",
                data={"payload_json": json.dumps({"content": ""})},
                files={"files[0]": (safe_name, data, att.mime or "application/octet-stream")},
            )
            resp.raise_for_status()
            logger.info(
                "[discord] sent attachment %s (%d bytes) to %s",
                safe_name, len(data), channel_id,
            )
            return True
        except Exception as exc:  # noqa: BLE001
            from kazma_gateway import send_report

            send_report.part_failed(exc)
            logger.warning("[discord] attachment send failed: %s", type(exc).__name__)
            return False

    # ── Interactive builders (Telegram-parity static API) ───────────

    @staticmethod
    def build_approval_keyboard(request_id: str, **labels: Any) -> list[dict[str, Any]]:
        """Discord components for graph HITL (same IDs as Telegram)."""
        from kazma_gateway.adapters.discord_keyboards import build_approval_components

        return build_approval_components(request_id, **labels)

    @staticmethod
    def build_personality_keyboard(personalities: list[str]) -> list[dict[str, Any]]:
        from kazma_gateway.adapters.discord_keyboards import build_personality_components

        return build_personality_components(personalities)

    @staticmethod
    def build_provider_keyboard(providers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from kazma_gateway.adapters.discord_keyboards import build_provider_components

        return build_provider_components(providers)

    @staticmethod
    def build_model_keyboard(provider_name: str, models: list[str]) -> list[dict[str, Any]]:
        from kazma_gateway.adapters.discord_keyboards import build_model_components

        return build_model_components(provider_name, models)
