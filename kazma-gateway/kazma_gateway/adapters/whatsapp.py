"""WhatsApp, through Meta's WhatsApp Cloud API (2026-11-14).

Meta delivers every message to Kazma's webhook (``/api/webhooks/whatsapp``):
there is no polling. The webhook answers at once and the adapter reads each
person's messages in order behind it (``_chains``): a voice note being
transcribed never makes Meta wait, and so never makes it resend.

* **Who may write in** is the one sender rule (``sender_rule``): Allowed
  numbers (``connectors.whatsapp.allowed_users``, phone numbers, any spelling)
  or, empty, the owner's own number Kazma knows (``KAZMA_GATEWAY_ADMINS``
  ``whatsapp:<number>``). A stranger is told once a day that the number is
  private, as on the other chat apps.
* **Every call is Meta's** or it is refused: ``whatsapp_parse.signature_ok``
  checks ``X-Hub-Signature-256`` under the app secret before anything is read.
  With no app secret saved, the webhook answers nothing.
* **What is read**: text, photos, documents (downloaded through the Graph
  API, capped like Telegram's), voice notes (transcribed by the shared voice
  path) and Kazma's own buttons. Anything else is recorded, not answered.
* **Approvals** come as reply buttons (WhatsApp allows three on a message:
  Approve, Deny, Approve for task), or a list for more choices. A press goes
  through the same callback scheme as every chat app (``platform_callbacks``)
  and the same admin gate.
* **Every message's fate** is in the receive record (``receive_log``), which
  the connector Test reads.

Meta allows a free-form message only within 24 hours of the person's last
one; outside it a send fails with Meta's error 131047 -- in Meta's answer, or
later in the message's delivery status -- said in the log and by the chat
outbox. The adapter keeps when each number last wrote and what WhatsApp said
of each message it sent (:meth:`WhatsAppAdapter.window`,
:meth:`WhatsAppAdapter.confirm`), so a send that is no reply -- a task's
notice, a reminder (``whatsapp_send``) -- says whether it reached them
(2026-12).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from kazma_core.background import spawn_background
from kazma_core.security.secret_compare import same_secret
from kazma_gateway.adapters.whatsapp_api import DEFAULT_API_VERSION, WhatsAppClient, WhatsAppError, explain
from kazma_gateway.adapters.whatsapp_format import md_to_whatsapp, split_for_whatsapp
from kazma_gateway.adapters.whatsapp_parse import (
    WaInbound,
    WaStatus,
    count_statuses,
    delivery_statuses,
    inbound_messages,
    signature_ok,
    wa_digits,
)
from kazma_gateway.adapters.whatsapp_receive import WHATSAPP_REASONS
from kazma_gateway.gateway import Attachment, BaseAdapter, IncomingMessage, OutboundMessage
from kazma_gateway.receive_log import ReceiveLog, logged_text
from kazma_gateway.sender_rule import LINK_CODE, SenderGate

logger = logging.getLogger(__name__)

__all__ = ["BUTTONS_KEY", "WEBHOOK_PATH", "WhatsAppAdapter", "whatsapp_webhook_router"]

#: Where the webhook is mounted (``kazma_ui.app``); Meta is given this address.
WEBHOOK_PATH = "/api/webhooks/whatsapp"
#: The context_metadata key carrying reply buttons (``adapters.markup``).
BUTTONS_KEY = "whatsapp_buttons"
#: The largest webhook body read (Meta's payloads are a few KB).
MAX_WEBHOOK_BYTES = 1024 * 1024
#: How long a message id is remembered against Meta's resends.
_SEEN_S = 24 * 3600.0
_SEEN_MAX = 5000
#: What a call to Meta can fail with: Meta's refusal, the network, a body
#: that is not what Meta sends.
_META_FAILURES = (WhatsAppError, httpx.HTTPError, OSError, ValueError)
#: How often a connected adapter asks Meta about the number (its health).
_HEALTH_EVERY_S = 600.0
_BACKOFF_S = (30.0, 60.0, 120.0, 300.0, 900.0)
#: WhatsApp lets a business write a person freely only this long after their
#: last message; after that, approved templates only (Meta error 131047).
WINDOW_S = 24 * 3600.0
#: Meta's code for a message past that window.
WINDOW_CLOSED_CODE = 131047
#: How many numbers, and sent messages, the adapter remembers (oldest go first).
_KEPT = 5000
#: The ids of the messages one send made (``collecting_ids``), for the send
#: backend that waits for their delivery status.
_SENT_IDS: ContextVar[list[str] | None] = ContextVar("kazma_whatsapp_sent_ids", default=None)


def _keep(table: dict[str, Any], key: str, value: Any) -> None:
    """*table*[*key*] = *value*, newest last, the oldest dropped past :data:`_KEPT`."""
    table.pop(key, None)
    table[key] = value
    while len(table) > _KEPT:
        table.pop(next(iter(table)))


def _sent(message_id: str) -> None:
    """One message a send made: kept for the block collecting its ids."""
    if not message_id:
        raise ValueError("WhatsApp returned no message ID")
    ids = _SENT_IDS.get()
    if ids is not None:
        ids.append(message_id)


class WhatsAppAdapter(SenderGate, BaseAdapter):
    """One WhatsApp business phone number."""

    name = "whatsapp"

    #: Drops that point at a setting to fix (a WARNING, throttled).
    _DROP_WARNINGS = frozenset({"no_allowlist", "queue_full", "media_failed", "not_this_number"})

    def __init__(
        self,
        token: str,
        phone_number_id: str,
        *,
        app_secret: str = "",
        verify_token: str = "",
        api_version: str = DEFAULT_API_VERSION,
        allowed_users: list[str] | None = None,
        allow_all: bool = False,
        client: WhatsAppClient | None = None,
    ) -> None:
        super().__init__()
        self._phone_number_id = str(phone_number_id or "").strip()
        self._client = client or WhatsAppClient(token, self._phone_number_id, api_version=api_version)
        self._app_secret = app_secret or ""
        self._verify_token = verify_token or ""
        self._allowed_users = {wa_digits(u) for u in (allowed_users or []) if wa_digits(u)}
        self._allow_all = allow_all
        self._queue: asyncio.Queue[IncomingMessage] | None = None
        self._stopping = False
        self._receive = ReceiveLog(WHATSAPP_REASONS)
        self._seen: dict[str, float] = {}
        self._chains: dict[str, asyncio.Task[None]] = {}
        self._readers: dict[asyncio.Task[None], WaInbound | None] = {}
        self._bg: set[asyncio.Task[Any]] = set()
        # The 24-hour window and the fate of each message sent (2026-12):
        # number -> when it last wrote to this number (wall clock);
        self._heard: dict[str, float] = {}
        # number -> why WhatsApp said its window is closed, since it last wrote;
        self._closed: dict[str, str] = {}
        # number -> the last send to it that failed, in the owner's words;
        self._failures: dict[str, str] = {}
        # message id -> ("delivered" | "failed", why), from its statuses.
        self._outcomes: dict[str, tuple[str, str]] = {}
        self._waiters: dict[str, asyncio.Event] = {}

    # ── settings and diagnostics ──────────────────────────────────────

    def set_allowed_users(self, numbers: list[str] | set[str]) -> None:
        """Allowed numbers, in any spelling (``+965 9999 1234``): kept as WhatsApp ids."""
        self._allowed_users = {wa_digits(n) for n in numbers if wa_digits(n)}

    @property
    def webhook_ready(self) -> bool:
        """Both secrets Meta's webhook needs are saved."""
        return bool(self._app_secret and self._verify_token)

    def diagnostics(self) -> dict[str, Any]:
        """The live receive record for the connector Test (plain data)."""
        return {
            **self._receive.snapshot(),
            **self.admission(),
            "phone_number_id": self._phone_number_id,
            "webhook_ready": self.webhook_ready,
        }

    # ── lifecycle ─────────────────────────────────────────────────────

    async def start(self, queue: asyncio.Queue[IncomingMessage], shutdown_event: asyncio.Event) -> None:
        self._queue = queue
        self._stopping = False
        await super().start(queue, shutdown_event)

    async def listen(self, queue: asyncio.Queue[IncomingMessage], shutdown_event: asyncio.Event) -> None:
        """No polling: Meta calls the webhook. This loop asks Meta about the
        number now and then, so the connection's state says whether the token
        and number still work."""
        failures = 0
        first = True
        try:
            while not shutdown_event.is_set():
                try:
                    info = await self._client.phone_number()
                    self._receive.extra.update({
                        "display_phone_number": info.get("display_phone_number"),
                        "verified_name": info.get("verified_name"),
                        "quality_rating": info.get("quality_rating"),
                    })
                    if not self._receive.connected:
                        self._receive.connected_now(new_session=first)
                        logger.info(
                            "[whatsapp] Connected: %s (%s)",
                            info.get("display_phone_number") or self._phone_number_id,
                            info.get("verified_name") or "no verified name",
                        )
                    else:
                        self._receive.alive()
                    first = False
                    failures = 0
                    wait = _HEALTH_EVERY_S
                except _META_FAILURES as exc:
                    what = str(exc) if isinstance(exc, WhatsAppError) else f"{type(exc).__name__}: {exc}"
                    if self._receive.connected or failures == 0:
                        logger.warning("[whatsapp] Meta did not accept the number or token: %s", what)
                    self._receive.disconnected(what)
                    wait = _BACKOFF_S[min(failures, len(_BACKOFF_S) - 1)]
                    failures += 1
                try:
                    await asyncio.wait_for(shutdown_event.wait(), timeout=wait)
                except TimeoutError:
                    pass
            # Let acknowledged messages reach the gateway under the existing
            # listener shutdown bound. New webhooks get 503 for redelivery.
            self._stopping = True
            await self.settled()
        finally:
            from kazma_core.bounded_cancel import cancel_all_and_wait

            self._stopping = True
            # The chain tail can be waiting for a media download. Keep every
            # reader, including the one doing the download, until it finishes.
            readers = self._readers.copy()
            await cancel_all_and_wait([*readers, *self._bg], what="whatsapp message")
            if shutdown_event.is_set():
                for task, message in readers.items():
                    if message is not None and (task.cancelled() or not task.done()):
                        self.interrupted.append(IncomingMessage(
                            platform=self.name, sender_id=f"whatsapp:{message.from_id}", text=message.text,
                            context_metadata={"chat_id": message.from_id, "message_id": message.message_id},
                        ))
            await self._client.aclose()

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = spawn_background(coro, name="whatsapp-receipt")
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)
        return task

    # ── the webhook ───────────────────────────────────────────────────

    def verify_subscription(self, mode: str, token: str, challenge: str) -> str | None:
        """Meta's verification call: the challenge back when *token* is ours."""
        if mode != "subscribe" or not self._verify_token or not token:
            return None
        # A query value with any non-ASCII character is a mismatch, never a 500.
        if not same_secret(token, self._verify_token):
            return None
        self._receive.event("webhook_verified")
        logger.info("[whatsapp] the webhook answered a verify call with the saved verify token")
        return challenge

    def accept(self, payload: dict[str, Any]) -> int:
        """Take a signed webhook payload; returns how many messages it held.
        Each is read in its sender's order, after this returns. Each delivery
        status says what became of a message Kazma sent (:meth:`_note_status`)."""
        statuses = count_statuses(payload)
        for _ in range(statuses):
            self._receive.event("status")
        for status in delivery_statuses(payload):
            self._note_status(status)
        messages = inbound_messages(payload)
        for message in messages:
            self._receive.event(message.kind)
            self._chain(message)
        return len(messages)

    def _chain(self, message: WaInbound) -> None:
        """Read *message* after its sender's previous one (order kept)."""
        previous = self._chains.get(message.from_id)

        async def run() -> None:
            try:
                await self._process(message, previous)
            except Exception:
                logger.exception("[whatsapp] Reading a message failed")
                self._note_drop("processing_failed", message)

        task = spawn_background(run(), name="whatsapp-reader")
        self._readers[task] = None
        self._chains[message.from_id] = task

        def done(t: asyncio.Task[None], key: str = message.from_id) -> None:
            self._readers.pop(t, None)
            if self._chains.get(key) is t:
                del self._chains[key]

        task.add_done_callback(done)

    async def settled(self) -> None:
        """Wait until every message taken so far has been read (and its read
        receipt sent): the webhook answers before they are."""
        while True:
            pending = [t for t in (*self._chains.values(), *self._bg) if not t.done()]
            if not pending:
                return
            await asyncio.wait(pending)

    def _first_time(self, message_id: str) -> bool:
        now = time.monotonic()
        if len(self._seen) > _SEEN_MAX:
            for key in [k for k, at in self._seen.items() if now - at > _SEEN_S][: len(self._seen) // 2 or 1]:
                del self._seen[key]
        if message_id in self._seen:
            return False
        self._seen[message_id] = now
        return True

    # ── reading one message ───────────────────────────────────────────

    def _note_drop(self, reason: str, message: WaInbound) -> None:
        record = self._receive.drop(
            reason, message_id=message.message_id, author_id=message.from_id,
            channel_id=message.from_id, where="direct message",
        )
        self._receive.log_drop(logger, "whatsapp", record, warn=self._DROP_WARNINGS)

    def _refuse(self, reason: str, message: WaInbound) -> None:
        self._note_drop(reason, message)
        self.tell_refused_sender(
            reason,
            user_id=message.from_id,
            direct=True,
            target_id=f"whatsapp:{message.from_id}",
            context_metadata={"chat_id": message.from_id},
            user_text=message.text,
        )

    def _admit(self, m: WaInbound) -> bool:
        if not self._first_time(m.message_id):
            # Counted, but not under its id: the first copy's fate stands.
            self._receive.message(None, person=False)
            record = self._receive.drop("duplicate", author_id=m.from_id, channel_id=m.from_id,
                                        where="direct message", person=False)
            self._receive.log_drop(logger, "whatsapp", record, warn=self._DROP_WARNINGS)
            return False
        # Every message a person sent is counted, whatever becomes of it.
        self._receive.message(m.message_id, author_id=m.from_id, where="direct message")
        if self._phone_number_id and m.phone_number_id and m.phone_number_id != self._phone_number_id:
            self._note_drop("not_this_number", m)
            return False
        # Any message to this number opens its 24-hour window, whatever
        # becomes of it here.
        self.heard_from(m.from_id, m.timestamp)
        # A link code (Spaces S3-01) is answered by the link flow, before the
        # sender rule: its sender is not linked yet. Never a forwarded one.
        if not m.forwarded and self.link_attempted(
            m.from_id, m.text, direct=True,
            target_id=f"whatsapp:{m.from_id}", context_metadata={"chat_id": m.from_id},
        ):
            self._note_drop(LINK_CODE, m)
            return False
        refusal = self.sender_refusal(m.from_id)
        if refusal:
            self._refuse(refusal, m)
            return False
        return True

    async def _process(self, m: WaInbound, previous: asyncio.Task[None] | None = None) -> None:
        # Only admitted messages can earn a shutdown notice. Include a
        # waiter blocked on this sender's previous media download.
        admitted = self._admit(m)
        reader = asyncio.current_task()
        if admitted and reader is not None and reader in self._readers:
            self._readers[reader] = m
        # Even a duplicate must wait its turn, or the next message could
        # overtake a download when the duplicate ends.
        if previous is not None and not previous.done():
            await asyncio.wait({previous})
        if not admitted:
            return
        self._spawn(self._mark_read(m.message_id))
        if m.button_id:
            await self._button(m)
            return
        if not m.readable or m.kind in ("interactive", "button"):
            self._note_drop("unsupported_type", m)
            return
        attachments: list[Attachment] = []
        from kazma_gateway.guide_command import help_as_typed

        # A typed Help request goes on with its words alone (guide_command.help_as_typed).
        if m.media_id and not help_as_typed(m.text, forwarded=m.forwarded):
            try:
                data, mime = await self._client.download_media(m.media_id)
            except _META_FAILURES as exc:
                logger.warning("[whatsapp] A %s could not be downloaded: %s", m.kind, exc)
                self._note_drop("media_failed", m)
                await self._say(m.from_id, m.text,
                                "I could not download that file from WhatsApp. Please send it again.",
                                "تعذّر عليّ تنزيل ذلك الملف من واتساب. أرسله مرة أخرى من فضلك.")
                return
            kind = {"image": "image", "audio": "audio"}.get(m.kind, "file")
            attachments.append(Attachment(
                kind=kind, mime=mime or m.mime, filename=m.filename or _default_name(m.kind, mime or m.mime),
                data=data, meta={"whatsapp_media_id": m.media_id},
            ))
        msg = IncomingMessage(
            platform="whatsapp",
            sender_id=f"whatsapp:{m.from_id}",
            text=m.text,
            attachments=attachments,
            context_metadata={
                "chat_id": m.from_id,
                "user_id": m.from_id,
                "username": m.name or m.from_id,
                "message_id": m.message_id,
                "chat_type": "private",
                "receive_key": m.message_id,
            },
        )
        if m.kind == "audio":
            # The shared speech-to-text path (as Discord and Slack): with voice
            # off or a failed transcription the note is handed on as a file,
            # never dropped.
            from kazma_gateway.adapters.voice_helpers import VOICE_OFF, tell_voice_off, transcribe_inbound_message

            msg = await transcribe_inbound_message(msg)
            words = msg.context_metadata.get(VOICE_OFF)
            if words:
                # Their "Images and voice" is off (People): not transcribed,
                # told once, not handed on.
                self._note_drop(VOICE_OFF, m)
                await tell_voice_off(self, f"whatsapp:{m.from_id}", {"chat_id": m.from_id}, words)
                return
            if m.forwarded and msg.context_metadata.get("voice_transcribed") and msg.text:
                # A forwarded voice note is someone else speaking: its
                # transcript reaches the agent fenced, as a forwarded text
                # does (kazma_gateway/forwarded.py; Telegram the same). The
                # parse fences only a caption, and a voice note has none.
                from kazma_gateway.forwarded import forwarded_text

                msg.text = forwarded_text(msg.text)
        self._enqueue(msg, m)

    def _enqueue(self, msg: IncomingMessage, m: WaInbound) -> None:
        if self._queue is None:
            self._note_drop("processing_failed", m)
            return
        try:
            self._queue.put_nowait(msg)
        except asyncio.QueueFull:
            self._note_drop("queue_full", m)
            return
        self._receive.note_passed_on(m.message_id)
        logger.info("[whatsapp] Enqueued from %s: %s", m.name or m.from_id, logged_text(msg.text))

    async def _button(self, m: WaInbound) -> None:
        """A press on one of Kazma's buttons: the callback scheme every chat app shares."""
        from kazma_gateway.adapters.callback_store import decode_callback_data
        from kazma_gateway.adapters.platform_callbacks import parse_callback_data

        data = decode_callback_data(m.button_id)
        action = parse_callback_data(data)
        actor = f"whatsapp:{m.from_id}"
        from kazma_gateway.allowlists import press_needs_admin

        if action.kind in ("hitl", "swarm", "run") and press_needs_admin(action.kind):
            from kazma_gateway.allowlists import is_gateway_admin

            if not await asyncio.to_thread(is_gateway_admin, actor, "whatsapp"):
                logger.warning("[whatsapp] Non-admin %s tried to answer a %s approval", m.from_id, action.kind)
                await self._say(m.from_id, "", "Not authorized: answering an approval needs the owner.",
                                "غير مصرّح: الرد على طلب الموافقة للمالك فقط.")
                return
        if action.kind == "swarm":
            from kazma_core.swarm.shared_approvals import decide_from_button

            task_id = await asyncio.to_thread(
                decide_from_button, decode_callback_data(action.swarm_data or data), actor=actor, platform="whatsapp",
            )
            if task_id is not None:
                logger.info("[whatsapp] Swarm approval answered: %s by %s", task_id, actor)
            return
        if not action.text:
            logger.debug("[whatsapp] A button Kazma does not know was pressed")
            return
        self._enqueue(IncomingMessage(
            platform="whatsapp",
            sender_id=actor,
            text=action.text,
            context_metadata={
                "chat_id": m.from_id, "user_id": m.from_id, "username": m.name or m.from_id,
                "message_id": m.message_id, "chat_type": "private", "receive_key": m.message_id,
            },
        ), m)

    async def _mark_read(self, message_id: str) -> None:
        try:
            await self._client.mark_read(message_id)
        except _META_FAILURES as exc:  # a read receipt is a courtesy
            logger.debug("[whatsapp] Could not mark a message read: %s", exc)

    async def _say(self, to: str, said: str, english: str, arabic: str) -> None:
        """A short note to *to*, in the language they wrote in."""
        from kazma_core.language_lock import in_their_language

        try:
            await self._client.send_text(to, in_their_language(said, english, arabic))
        except _META_FAILURES as exc:  # the note is best effort; the drop is recorded
            logger.warning("[whatsapp] Could not send a note to %s: %s", to, exc)

    # ── sending ───────────────────────────────────────────────────────

    async def send(self, outbound: OutboundMessage) -> bool:
        """Text (in WhatsApp's marks, split at 4,096 characters), then files,
        then any buttons. Each part is reported to the chat outbox
        (``send_report``); the first that fails ends the send."""
        from kazma_gateway.send_report import part_delivered, part_failed

        ctx = outbound.context_metadata or {}
        to = wa_digits(outbound.target_id.split(":", 1)[1] if ":" in outbound.target_id else ctx.get("chat_id"))
        if not to:
            logger.warning("[whatsapp] A reply with no number to send to: %s", outbound.target_id)
            return False
        try:
            for part in split_for_whatsapp(md_to_whatsapp(outbound.text or "")):
                _sent(await self._client.send_text(to, part))
                part_delivered()
            for attachment in outbound.attachments:
                _sent(await self._upload_and_send(to, attachment))
                part_delivered()
            buttons = ctx.get(BUTTONS_KEY)
            if isinstance(buttons, dict) and buttons.get("buttons"):
                _sent(await self._send_buttons(to, buttons))
                part_delivered()
        except _META_FAILURES as exc:  # reported and said; the outbox decides
            part_failed(exc)
            self._note_send_failure(to, exc)
            logger.warning("[whatsapp] Sending to %s failed: %s", to, exc)
            return False
        self._failures.pop(to, None)
        return True

    async def _upload_and_send(self, to: str, attachment: Attachment) -> str:
        """Upload one file and send it; its message id. A failure RAISES
        (``_META_FAILURES``), so the send loop reports it -- there is no answer
        to drop."""
        if attachment.data is None:
            raise WhatsAppError(0, None, "an attachment with no bytes cannot be sent")
        mime = attachment.mime or "application/octet-stream"
        kind = "image" if mime.startswith("image/") and attachment.kind == "image" else (
            "audio" if mime.startswith("audio/") else "document")
        media_id = await self._client.upload_media(attachment.data, mime, attachment.filename or "file")
        return await self._client.send_media(to, kind, media_id, filename=attachment.filename or "")

    async def _send_buttons(self, to: str, spec: dict[str, Any]) -> str:
        prompt = str(spec.get("prompt") or "Choose:")
        buttons = [(str(b[0]), str(b[1])) for b in spec.get("buttons") or [] if len(b) == 2]
        if len(buttons) <= 3:
            return await self._client.send_buttons(to, prompt, buttons)
        return await self._client.send_list(to, prompt, str(spec.get("list_button") or "Choose"), buttons)

    # ── the 24-hour window, and what became of a message ──────────────

    def heard_from(self, number: str, at: float = 0.0) -> None:
        """*number* wrote to this number at *at* (Meta's timestamp; now when
        it gives none or one ahead of the clock): its window is open again."""
        number = wa_digits(number)
        if not number:
            return
        now = time.time()
        _keep(self._heard, number, at if 0 < at <= now else now)
        self._closed.pop(number, None)

    def window(self, number: str) -> str:
        """Whether WhatsApp lets a free-form message reach *number* now:
        ``open`` (it wrote in the last 24 hours, and WhatsApp has not said
        otherwise since), ``closed`` (longer ago, or WhatsApp refused a
        message to it for its window), or ``unknown`` (it has not written
        since this adapter started)."""
        number = wa_digits(number)
        if number in self._closed:
            return "closed"
        heard = self._heard.get(number)
        if heard is None:
            return "unknown"
        return "open" if time.time() - heard < WINDOW_S else "closed"

    def closed_reason(self, number: str) -> str:
        """WhatsApp's own words for *number*'s closed window, when it said
        them (Meta error 131047), else ""."""
        return self._closed.get(wa_digits(number), "")

    def failure(self, number: str) -> str:
        """Why the last send to *number* failed, in the owner's words, or ""."""
        return self._failures.get(wa_digits(number), "")

    @staticmethod
    @contextlib.contextmanager
    def collecting_ids() -> Iterator[list[str]]:
        """The ids of the messages the sends inside the block make (this
        task's), for :meth:`confirm`."""
        ids: list[str] = []
        token = _SENT_IDS.set(ids)
        try:
            yield ids
        finally:
            _SENT_IDS.reset(token)

    def _note_send_failure(self, to: str, exc: BaseException) -> None:
        why = str(exc) if isinstance(exc, WhatsAppError) else f"the call to Meta failed ({type(exc).__name__})"
        _keep(self._failures, to, why)
        if isinstance(exc, WhatsAppError) and exc.code == WINDOW_CLOSED_CODE:
            _keep(self._closed, to, why)

    def _note_status(self, status: WaStatus) -> None:
        """What WhatsApp said of a message Kazma sent. A failure is said at
        WARNING, and one for the 24-hour window closes that number's window
        until it writes again."""
        if status.status == "failed":
            why = explain(status.code, status.message) if status.code else (
                status.message or "WhatsApp did not deliver it")
            if status.code == WINDOW_CLOSED_CODE and status.recipient:
                _keep(self._closed, status.recipient, why)
            logger.warning("[whatsapp] A message to %s was not delivered: %s", status.recipient or "?", why)
            outcome = ("failed", why)
        elif status.status in ("sent", "delivered", "read"):
            outcome = ("delivered", "")
        else:
            return
        if not status.message_id:
            return
        if self._outcomes.get(status.message_id, ("", ""))[0] != "failed":  # a failure stands
            _keep(self._outcomes, status.message_id, outcome)
        waiter = self._waiters.get(status.message_id)
        if waiter is not None:
            waiter.set()

    async def confirm(self, message_ids: list[str], timeout: float) -> tuple[str, str]:
        """What WhatsApp said of *message_ids* (one send's messages), waiting
        up to *timeout* seconds for its delivery statuses: ``("delivered",
        "")`` once each was sent, delivered or read; ``("failed", why)`` when
        one failed (Meta's words); ``("unconfirmed", "")`` when not every one
        was said of in time."""
        if not message_ids:
            return "unconfirmed", ""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        for message_id in message_ids:
            while message_id not in self._outcomes:
                left = end - loop.time()
                if left <= 0:
                    return "unconfirmed", ""
                waiter = self._waiters.setdefault(message_id, asyncio.Event())
                try:
                    await asyncio.wait_for(waiter.wait(), left)
                except TimeoutError:
                    return "unconfirmed", ""
                finally:
                    self._waiters.pop(message_id, None)
            state, why = self._outcomes[message_id]
            if state == "failed":
                return "failed", why
        return "delivered", ""

    # ── buttons Kazma sends ───────────────────────────────────────────

    @staticmethod
    def build_approval_keyboard(request_id: str, **labels: Any) -> dict[str, Any]:
        """Approve / Deny (/ Approve for task) for one approval card.

        A public action names itself on the approving button and has no task
        approval (``task=False``), as on every chat app (2026-10-16). The
        buttons' words and the question are in the card's language when the
        card gives them (``agent_handler.hitl_words.button_labels``)."""
        from kazma_gateway.adapters.callback_store import encode_callback_data
        from kazma_gateway.approval_words import button_words

        words = button_words(labels)
        deny = (encode_callback_data(f"hitl:deny:{request_id}", max_bytes=256), words["deny_label"][:20])
        if labels.get("approve", True) is False:
            buttons = [deny]
        else:
            approve = words["approve_label"][:20]
            buttons = [
                (encode_callback_data(f"hitl:approve:{request_id}", max_bytes=256), approve),
                deny,
            ]
            if labels.get("task", True):
                buttons.append((
                    encode_callback_data(f"hitl:approve_task:{request_id}", max_bytes=256),
                    words["task_label"][:20],
                ))
        return {"prompt": words["prompt_label"], "buttons": buttons}

    @staticmethod
    def build_semantic_markup(request_id: str, question: str, options: list[dict[str, Any]],
                              **labels: Any) -> dict[str, Any]:
        """One button per option of a clarify/confirm question (a list past three),
        the prompt and the list's button in *labels*' words (the install's
        when not given)."""
        from kazma_gateway.adapters.callback_store import encode_callback_data
        from kazma_gateway.approval_words import button_words

        buttons = [
            (encode_callback_data(f"hitl:opt:{o.get('id', '')}:{request_id}", max_bytes=256),
             str(o.get("label") or o.get("id") or "")[:24])
            for o in (options or []) if o.get("id")
        ]
        if not buttons:
            return WhatsAppAdapter.build_approval_keyboard(request_id, **labels)
        words = button_words(labels)
        return {"prompt": (question or words["choose_label"])[:1024], "buttons": buttons,
                "list_button": words["options_label"][:20]}


def _default_name(kind: str, mime: str) -> str:
    ext = (mime.split("/", 1)[1].split(";", 1)[0] if "/" in mime else "bin") or "bin"
    return {"image": f"photo.{ext}", "audio": f"voice.{'ogg' if 'ogg' in ext else ext}"}.get(kind, f"document.{ext}")


# ── the webhook route ─────────────────────────────────────────────────────

_WARN_EVERY_S = 600.0
_warned: dict[str, tuple[float | None, int]] = {}


def _warn_refused(reason: str, message: str) -> None:
    """One WARNING per reason per ten minutes; the rest counted at DEBUG."""
    now = time.monotonic()
    last, held = _warned.get(reason, (None, 0))
    if last is not None and now - last < _WARN_EVERY_S:
        _warned[reason] = (last, held + 1)
        logger.debug("[whatsapp-webhook] refused again (%s)", reason)
        return
    _warned[reason] = (now, 0)
    logger.warning("%s%s", message, f" ({held} more refused since the last warning)" if held else "")


async def _bounded_body(request: Request, limit: int = MAX_WEBHOOK_BYTES) -> bytes | None:
    """The request's body, or None past *limit* (declared or streamed)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        return None
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def whatsapp_webhook_router(resolve: Callable[[], WhatsAppAdapter | None]) -> Any:
    """Meta's webhook: GET verifies the subscription, POST delivers messages.

    *resolve* answers which adapter takes the call NOW (a saved setting
    replaces it at run time; none: 503). Mounted at :data:`WEBHOOK_PATH`.
    """
    router = APIRouter(tags=["whatsapp-webhook"])

    @router.get("")
    def verify(request: Request) -> Any:
        adapter = resolve()
        if adapter is None:
            return JSONResponse({"error": "WhatsApp is not connected"}, status_code=503)
        params = request.query_params
        challenge = adapter.verify_subscription(
            params.get("hub.mode", ""), params.get("hub.verify_token", ""), params.get("hub.challenge", ""),
        )
        if challenge is None:
            _warn_refused("bad_verify_token", "[whatsapp-webhook] A verification call had the wrong verify token")
            return JSONResponse({"error": "Forbidden"}, status_code=403)
        return PlainTextResponse(challenge)

    @router.post("")
    async def receive(request: Request) -> JSONResponse:
        adapter = resolve()
        if adapter is None:
            return JSONResponse({"error": "WhatsApp is not connected"}, status_code=503)
        if not adapter._app_secret:
            _warn_refused(
                "no_secret",
                "[whatsapp-webhook] No app secret saved: every call is refused. Save the Meta app's "
                "App secret in Settings > Platform Connectors > WhatsApp.",
            )
            return JSONResponse({"error": "App secret not configured"}, status_code=503)
        body = await _bounded_body(request)
        if body is None:
            return JSONResponse({"error": "Too large"}, status_code=413)
        if not signature_ok(adapter._app_secret, body, request.headers.get("X-Hub-Signature-256")):
            _warn_refused("bad_signature", "[whatsapp-webhook] A call without Meta's valid signature was refused")
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        import json

        try:
            payload = json.loads(body)
        except ValueError:
            return JSONResponse({"error": "Invalid JSON"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"error": "Invalid payload"}, status_code=400)
        if adapter._queue is None or adapter._stopping:
            return JSONResponse({"error": "Gateway not ready"}, status_code=503)
        # Meta needs a 2xx at once or it resends; each message's fate is in
        # the receive record and the log.
        count = adapter.accept(payload)
        return JSONResponse({"status": "accepted", "messages": count})

    @router.get("/health")
    def health() -> dict[str, Any]:
        from kazma_core.diagnostic_scope import read_only_diagnostic

        with read_only_diagnostic("whatsapp webhook /health"):
            adapter = resolve()
            return {
                "status": "ok" if adapter is not None else "not_connected",
                "webhook_ready": bool(adapter is not None and adapter.webhook_ready),
            }

    return router
