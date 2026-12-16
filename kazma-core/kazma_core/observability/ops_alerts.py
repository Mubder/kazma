"""Operational alerts: tell the operator when something failed silently.

Phase 2 of the resilience plan. The audit's finding was not that Kazma
fails — it is that Kazma fails *quietly*. Reply-persist failures, MCP
servers dropping out, turns ending with no answer, checkpoint writes
failing: every one of these already logs at WARNING or ERROR and stops
there. The operator found out by scrolling a transcript.

The delivery path already existed and was unused. ``lifecycle_notifier``
proves it works: ``get_message_bus().adapter.send(...)`` reaches Telegram.
This module is the missing half — the part that decides *what is worth
waking someone for*, and makes sure the answer is never "sixty identical
messages".

Design constraints, each earned:

* **Deduplicated and counted.** MCP failed 60 times in eight days. Sixty
  Telegram messages is the same as zero, because the channel gets muted.
  The first occurrence sends immediately; repeats inside the cooldown are
  counted and folded into the next message.
* **Never raises, never blocks.** These calls sit in exception handlers on
  hot paths. An alert that breaks the thing it is reporting on is worse
  than silence.
* **Callable from sync code.** The persist failure this exists for happens
  in a synchronous ``except`` block, not an async one.
* **Separately switchable.** ``KAZMA_OPS_ALERTS=0`` turns it off without
  touching lifecycle notifications, so a noisy incident can be silenced
  without going blind to everything else.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "alert",
    "bind_server_loop",
    "ops_alerts_enabled",
    "reset_alert_state",
    "alert_state",
    "bus_send_targets",
    "send_test_alert",
    "notices_to_chats",
]

# How long the same key stays quiet after being reported. Long enough that a
# flapping dependency cannot spam, short enough that a NEW outage of the same
# kind is still timely.
DEFAULT_COOLDOWN_S = float(os.environ.get("KAZMA_OPS_ALERT_COOLDOWN_S", "900"))

# Body text cap: Telegram hard-limits at 4096, and a wall of stack trace is
# unreadable on a phone at 3am anyway.
MAX_DETAIL_CHARS = 600

#: Severities that report something done, not something wrong: their log line
#: is INFO, and the daily digest lists them as notices.
_NOTICE_SEVERITIES = frozenset({"info", "success"})


@dataclass
class _KeyState:
    """Throttle bookkeeping for one alert key."""

    first_seen: float = 0.0
    last_seen: float = 0.0
    since_sent: int = 0          # occurrences suppressed since the last send
    last_sent: float = 0.0
    total: int = 0

    def snapshot(self) -> dict:
        return {
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "suppressed": self.since_sent,
            "last_sent": self.last_sent,
            "total": self.total,
        }


#: Alert keys remembered, least recently seen dropped first (2026-11,
#: FA-145): the map kept every key ever raised for the life of the process,
#: and per-incident keys (``run.<id>``, ``rebind:<provider>``) never repeat.
#: Dropping a key forgets only its cooldown and repeat count.
_STATE_MAX = 2048
_state: OrderedDict[str, _KeyState] = OrderedDict()
_lock = threading.RLock()

#: In-flight alert-delivery threads, so they can be awaited (drain_alerts)
#: rather than left to write into whatever the process tears down next.
_dispatch_threads: set[threading.Thread] = set()
_threads_lock = threading.RLock()

#: The server's event loop, bound at startup. An alert raised in a worker
#: thread is delivered ON it: the bus adapters' HTTP clients belong to that
#: loop. From a new loop of the alert's own they raised RuntimeError -- live
#: 2026-10-02 the boot check's alert reached nobody -- and a client first
#: made on such a loop would break the server's own sends afterwards.
_server_loop: asyncio.AbstractEventLoop | None = None


def bind_server_loop(loop: asyncio.AbstractEventLoop | None) -> None:
    """Deliver alerts raised off the loop on *loop*; ``None`` unbinds it.

    The app binds its loop at startup and unbinds it at the end of shutdown.
    A process with no bound loop (a CLI, a script) keeps the delivery thread.
    """
    global _server_loop
    _server_loop = loop


def _delivery_receipt(callback: Any, result: bool | None) -> None:
    """Optional acknowledgement; failures in its observer never break delivery."""
    if callback is not None:
        try:
            callback(result)
        except Exception:
            logger.warning("[ops_alerts] delivery receipt could not be recorded", exc_info=True)


#: The receipt line every alert leaves when its delivery ends (Settings ->
#: Alerts lists the last 7 days of alerts from the log, each with whether a
#: channel took it): ``[ops_alerts] receipt <key>: <outcome>``. Never the
#: ``[ops_alert] `` marker the daily digest and the weekly report count.
RECEIPT_MARKER = "[ops_alerts] receipt "
RECEIPT_OUTCOMES = {True: "delivered", False: "not delivered", None: "uncertain"}
RECEIPT_KEPT = "kept off the chats"


#: The bell's subsystem of an alert no route took: ``undelivered:<key>``.
UNDELIVERED_PREFIX = "undelivered:"


def _receipt_label(key: str) -> str:
    """Only static catalog names belong in logs, never caller-supplied suffixes."""
    from kazma_core.observability.alert_catalog import entry_for

    entry = entry_for(key)
    if entry and "{" not in entry.key:
        return entry.key

    # Give the initial line and its receipt the same opaque identifier.
    # Keep the catalog pattern recognizable to the Settings reader.
    import hashlib
    import re

    token = hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:24]
    return re.sub(r"\{[^{}]+\}", token, entry.key) if entry else f"uncatalogued.{token}"


def _say_lost(key: str, card: tuple[str, str, str] | None, result: bool | None) -> None:
    """Post an alert no route took (*result* False) to the bell, titled from
    the catalog's entry when it has one; clear it once the alert is
    delivered. Never raises: a receipt must not fail its alert."""
    if card is None or result is None:
        return
    from kazma_core.db.pg_helpers import store_errors

    try:
        from kazma_core.observability.alerts import AlertDispatcher

        subsystem = f"{UNDELIVERED_PREFIX}{key}"
        if result:
            AlertDispatcher.resolve_alerts_for_subsystem(subsystem)
            return
        from kazma_core.observability.alert_catalog import entry_for

        title, detail, severity = card
        entry = entry_for(key)
        AlertDispatcher.post_banner(
            subsystem=subsystem, title=f"Not sent to the chat apps: {title}"[:200],
            reason=detail[:MAX_DETAIL_CHARS], severity="ERROR" if severity in ("error", "critical") else "WARNING",
            link=(entry.page if entry is not None and entry.page else "/settings?tab=alerts"))
    except (*store_errors(), ImportError, KeyError) as exc:  # the bell is best effort; the log line stands
        logger.warning("[ops_alerts] the lost alert %s could not reach the bell: %s", _receipt_label(key), type(exc).__name__)


class _Receipt:
    """An alert's one delivery receipt (the unified alerts plan, Stages 2
    and 3). Told the outcome once, when the delivery ends, it records it for
    the two readers of "did a channel take it", each with its own horizon:

    * the receipt line under the alert's key in the log, which Settings ->
      Alerts' recent alerts read for the last 7 days;
    * the open page receipt (``page``: ``page_receipts.record_page``'s
      callback, when the alert opened an incident), which the guard's
      heartbeat carries to Kazma Watch until the recovery settles it;

    then tells the caller's ``on_delivery`` (if any).

    An alert no route took does not vanish (live, 11 Dec 2026: a drop of a
    few seconds lost one, said only in the log): with its *card* (title,
    detail, severity) it is posted to the bell, which the Dashboard's open
    problems read, until the same alert is delivered (:func:`_say_lost`)."""

    def __init__(self, key: str, then: Any = None, *, page: Any = None,
                 card: tuple[str, str, str] | None = None) -> None:
        self.key = key
        self.then = then
        self.page = page
        self.card = card

    def __call__(self, result: bool | None) -> None:
        logger.info("%s%s: %s", RECEIPT_MARKER, _receipt_label(self.key), RECEIPT_OUTCOMES.get(result, "uncertain"))
        _say_lost(self.key, self.card, result)
        _delivery_receipt(self.page, result)
        _delivery_receipt(self.then, result)

    def kept(self) -> None:
        """A notice the owner keeps off the chat apps: the bell and the daily
        digest have it, which is where it was meant to go."""
        logger.info("%s%s: %s", RECEIPT_MARKER, _receipt_label(self.key), RECEIPT_KEPT)
        _delivery_receipt(self.page, True)
        _delivery_receipt(self.then, True)


#: Settings -> Alerts, "Notices": False keeps info and success cards (a crawl
#: finished, a check passing again) off the chat apps; they reach the bell and
#: the daily digest only. Unset or True: the chats too, as before the setting.
#: A recovery note (an entry some page names as its ``closed_by``) always goes:
#: the page it ends went to the chats.
NOTICES_TO_CHATS_KEY = "notifications.ops.notices_to_chats"
#: Notices whose sender already shows them in the bell (the research and crawl
#: monitor's records, the run supervisor's incidents).
_IN_THE_BELL_ALREADY = ("acquisition.", "runs.")


def notices_to_chats(store: Any = None) -> bool:
    """Whether info and success cards go to the chat apps (blocking: a
    settings read; never on the loop). Never raises: True when unknown."""
    from kazma_core.db.pg_helpers import store_errors

    try:
        if store is None:
            from kazma_core.config_store import get_config_store

            store = get_config_store()
        value = store.get(NOTICES_TO_CHATS_KEY, True)
    except store_errors():  # a routing read must never mute an alert
        logger.debug("[ops_alerts] notices setting not read; sending notices", exc_info=True)
        return True
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off")
    return value is not False


def _is_notice(key: str, severity: str) -> bool:
    """An info or success card that is not a recovery note."""
    if severity not in _NOTICE_SEVERITIES:
        return False
    from kazma_core.observability.alert_catalog import entry_for, recovery_keys

    entry = entry_for(key)
    return entry is None or entry.key not in recovery_keys()


def _keep_notice(notice: tuple[str, str, str, str]) -> None:
    """Show a notice kept off the chats in the bell (blocking: call it off the loop)."""
    key, title, detail, severity = notice
    if key.startswith(_IN_THE_BELL_ALREADY):
        return
    from kazma_core.observability.alert_catalog import entry_for
    from kazma_core.observability.alerts import AlertDispatcher

    entry = entry_for(key)
    page = entry.page if entry is not None else ""
    AlertDispatcher.post_banner(subsystem=f"notice:{key}", title=title, reason=detail[:MAX_DETAIL_CHARS],
                                severity=severity.upper(), status="OK", link=page)


def _kept(on_delivery: Any) -> None:
    if isinstance(on_delivery, _Receipt):
        on_delivery.kept()
    else:
        _delivery_receipt(on_delivery, True)


def _on_server_loop(coro_text: str, on_delivery: Any = None) -> bool:
    """Schedule delivery on the bound server loop; False when there is none."""
    server = _server_loop
    if server is None or server.is_closed() or not server.is_running():
        return False
    future = asyncio.run_coroutine_threadsafe(_deliver(coro_text), server)

    def _report(done: Any) -> None:
        if done.cancelled():
            _delivery_receipt(on_delivery, None)
            return
        error = done.exception()
        if error is not None:
            logger.warning("[ops_alerts] delivery raised: %s", error)
        elif done.result() is False:
            logger.warning("[ops_alerts] alert was NOT delivered anywhere")
        _delivery_receipt(on_delivery, None if error is not None else done.result() is True)

    future.add_done_callback(_report)
    return True


def ops_alerts_enabled() -> bool:
    """Separate switch from lifecycle notifications."""
    raw = os.environ.get("KAZMA_OPS_ALERTS", "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    return True


def reset_alert_state() -> None:
    """Clear throttle state (tests, and a deliberate operator reset)."""
    with _lock:
        _state.clear()


def alert_state() -> dict[str, dict]:
    """Current throttle bookkeeping of this process, for diagnostics.

    The daily digest counts alerts from the log instead: this state starts
    empty at every restart.
    """
    with _lock:
        return {k: v.snapshot() for k, v in _state.items()}


def _should_send(key: str, cooldown_s: float) -> tuple[bool, int]:
    """Record an occurrence. Returns (send_now, suppressed_since_last_send)."""
    now = time.time()
    with _lock:
        rec = _state.get(key)
        if rec is None:
            rec = _KeyState(first_seen=now)
            _state[key] = rec
            while len(_state) > _STATE_MAX:
                _state.popitem(last=False)
        else:
            _state.move_to_end(key)
        rec.last_seen = now
        rec.total += 1

        if rec.last_sent == 0.0 or (now - rec.last_sent) >= cooldown_s:
            suppressed = rec.since_sent
            rec.since_sent = 0
            rec.last_sent = now
            return True, suppressed

        rec.since_sent += 1
        return False, rec.since_sent


#: What ends a detail cut at its limit.
CUT_MARK = " … (cut)"


def _cut_detail(detail: str, limit: int) -> str:
    """*detail* within *limit* characters, cut at a line or a word and marked.

    A detail was cut mid-word with nothing to say so: the weekly report of
    2026-11-11 ended at "Stops over budget 0", which read as the end of it.
    """
    if len(detail) <= limit:
        return detail
    room = max(0, limit - len(CUT_MARK))
    head = detail[:room]
    for sep in ("\n", " "):
        at = head.rfind(sep)
        if at >= room // 2:
            head = head[:at]
            break
    return head.rstrip() + CUT_MARK


def _format(severity: str, title: str, detail: str, suppressed: int,
            cooldown_s: float, max_detail: int = MAX_DETAIL_CHARS) -> str:
    from kazma_core.observability.alert_card import format_operator_card

    body = _cut_detail(detail or "", max(0, min(int(max_detail), 3500)))
    if suppressed:
        mins = int(cooldown_s // 60) or 1
        note = (
            f"(+{suppressed} more in the last {mins} min — "
            "further repeats are being counted, not sent)"
        )
        body = f"{body}\n{note}" if body else note
    return format_operator_card("Ops", severity, title, body)


def bus_send_targets(adapter: Any, channels: list[str], *, skip_telegram: bool) -> list[Any]:
    """Bus adapters that should receive a routed notification.

    Empty ``channels`` means every configured adapter (legacy fan-out).
    ``telegram-group`` is not a bus adapter and is ignored here — the
    caller sends that route via ``_telegram_direct(group_route=True)``.
    Selecting only ``telegram-group`` must not silently fan out to
    Discord/Slack (empty-after-strip is not "all"). ``skip_telegram``
    (required: every sender decides it): the alerts bot already took the
    Telegram route (``telegram_route``), so Kazma's chat bot does not send
    it again.
    """
    from kazma_core.swarm.bus import FanOutBusAdapter, NullBusAdapter

    if adapter is None or isinstance(adapter, NullBusAdapter):
        return []
    if isinstance(adapter, FanOutBusAdapter):
        targets = list(adapter.adapters)
    else:
        targets = [adapter]
    if skip_telegram:
        targets = [a for a in targets if str(getattr(a, "name", "") or "").lower() != "telegram"]
    selected = [str(c).strip().lower() for c in (channels or []) if str(c).strip()]
    if not selected:
        return targets
    channels = [c for c in selected if c != "telegram-group"]
    if not channels:
        return []
    return [
        a for a in targets
        if str(getattr(a, "name", "") or "").lower() in channels
    ]


def _ops_channels() -> list[str]:
    """User-selected delivery platforms for ops + lifecycle alerts (live-read).

    ``notifications.ops.channels`` = e.g. ``["telegram", "discord"]``.
    Empty/missing = ALL configured platforms (the previous fan-out
    behaviour). Never raises — routing config problems must not mute an
    alert (the mute-theorem in the module header).
    """
    try:
        from kazma_core.config_store import get_config_store

        raw = get_config_store().get("notifications.ops.channels", [])
        if isinstance(raw, str):
            raw = [p.strip().lower() for p in raw.split(",") if p.strip()]
        if isinstance(raw, (list, tuple)):
            return [str(p).strip().lower() for p in raw if str(p).strip()]
    except Exception:
        logger.debug("[ops_alerts] channels read failed — routing to all", exc_info=True)
    return []


#: The Telegram group the "Telegram (group)" route sends Kazma's alerts to
#: (Settings -> Alerts). Unset, that route uses the swarm's output group, as
#: before; set, the swarm's results stay where they are and only the alerts
#: move (2026-11-09: one group for Kazma's and Kazma Watch's alerts).
ALERTS_GROUP_KEY = "notifications.ops.telegram_group_chat"

#: Which Telegram bot sends Kazma's alerts (Settings -> Alerts, 2026-11-11):
#: ``chat_bot``, Kazma's own -- the bot people talk to, the default and what
#: every alert used before -- or ``alerts_bot``, a separate bot kept for
#: alerts (Kazma Watch's, say: then every alert arrives in one chat). The
#: owner's alerts had landed among his chats with Kazma, with no way to move
#: them. With the alerts bot, the Telegram route goes to its chat, the group
#: route to the alerts group, and the guard pages with it
#: (``pager_credentials``); if it does not take an alert, Kazma's chat bot
#: sends it, so a revoked token never silences the pager.
ALERTS_BOT_KEY = "notifications.ops.telegram_bot"
ALERTS_BOT_TOKEN_KEY = "notifications.ops.telegram_bot_token"
ALERTS_BOT_CHAT_KEY = "notifications.ops.telegram_bot_chat"
ALERTS_BOT_CHOICES = ("chat_bot", "alerts_bot")
#: The route name an alerts bot that did not take an alert is reported under.
ALERTS_BOT_ROUTE = "alerts-bot"
#: Telegram's Bot API (a test points it at a stand-in).
TELEGRAM_API = "https://api.telegram.org"


@dataclass(frozen=True)
class AlertsBot:
    """The separate alerts bot: its token (a secret) and the chat it sends to."""

    token: str
    chat: str


def alerts_bot(store: Any = None) -> AlertsBot | None:
    """The alerts bot when one is chosen and set; None means Kazma's chat bot
    sends (blocking: settings reads; never on the loop). Never raises: a
    choice that cannot be read is Kazma's chat bot, which still pages."""
    from kazma_core.db.pg_helpers import store_errors

    try:
        if store is None:
            from kazma_core.config_store import get_config_store

            store = get_config_store()
        if str(store.get(ALERTS_BOT_KEY, "") or "").strip() != "alerts_bot":
            return None
        token = str(store.get(ALERTS_BOT_TOKEN_KEY, "") or "").strip()
        chat = str(store.get(ALERTS_BOT_CHAT_KEY, "") or "").strip()
    except store_errors():  # a routing read must never mute an alert
        logger.warning("[ops_alerts] the alerts bot could not be read; Kazma's chat bot sends", exc_info=True)
        return None
    if not token or not chat or token.startswith("vault://"):
        return None
    return AlertsBot(token, chat)


def pager_credentials(store: Any = None) -> tuple[str, str]:
    """``(token, chat)`` the guard pages with (its settings lookup runs this
    in a child, ``kazma_guard._NOTIFY_LOOKUP``): the alerts bot and its chat
    when one is chosen, else Kazma's chat bot to ``guard.telegram.chat_id``
    (else ``swarm.group_chat_id``). Blocking; ``("", "")`` when unset."""
    bot = alerts_bot(store)
    if bot is not None:
        return bot.token, bot.chat
    if store is None:
        from kazma_core.config_store import get_config_store

        store = get_config_store()
    token = str(store.get("connectors.telegram.token", "") or "").strip()
    chat = (str(store.get("guard.telegram.chat_id", "") or "")
            or str(store.get("swarm.group_chat_id", "") or "")).strip()
    return token, chat


def _send_telegram(token: str, chat: str, text: str) -> bool:
    """One message through the Bot API (stdlib urllib: nothing else need be
    initialised), tried again on a short drop (``send_retry``: live 11 Dec,
    three drops of a few seconds lost an alert). True when Telegram took it.
    Never raises; never logs the token or an exception's text (it carries
    the URL): the failure's kind only."""
    import urllib.parse
    import urllib.request

    from kazma_core.observability.send_retry import SendFailed, send_sync

    body = urllib.parse.urlencode({
        "chat_id": chat,
        "text": text[:4000],
        "disable_web_page_preview": "true",
    }).encode()
    req = urllib.request.Request(f"{TELEGRAM_API}/bot{token}/sendMessage", data=body, method="POST")

    def once() -> bool:
        with urllib.request.urlopen(req, timeout=10):
            return True

    try:
        return send_sync(once, what="a Telegram alert")
    except SendFailed as failed:
        logger.warning("[ops_alerts] Telegram did not take the alert: %s", failed)
        return False


def _alerts_bot_send(text: str, *, group_route: bool = False) -> bool | None:
    """Send with the alerts bot: the Telegram route to its chat, the group
    route to the alerts group. None when it does not take this route (none
    chosen; a group route with no alerts group); else whether Telegram took
    it, a refusal said once here so the caller can send with Kazma's chat bot."""
    bot = alerts_bot()
    if bot is None:
        return None
    chat = bot.chat
    if group_route:
        from kazma_core.db.pg_helpers import store_errors

        try:
            from kazma_core.config_store import get_config_store

            chat = str(get_config_store().get(ALERTS_GROUP_KEY, "") or "").strip()
        except store_errors():  # a routing read must never mute an alert
            logger.warning("[ops_alerts] the alerts group could not be read", exc_info=True)
            return None
        if not chat:
            return None
    if _send_telegram(bot.token, chat, text):
        return True
    logger.warning("[ops_alerts] the alerts bot did not take the alert (%s route); "
                   "Kazma's chat bot sends it", "group" if group_route else "Telegram")
    return False


def check_alerts_bot(token: str, chat: str) -> dict[str, Any]:
    """Ask Telegram whether *token* is a bot and whether it can reach *chat*
    (Settings -> Alerts' save; blocking, about two requests).

    ``{"ok": bool, "bot": "@name", "chat_ok": bool | None, "code": ...}``:
    ``bot_refused`` (not a bot token: nothing would ever be sent),
    ``unreachable`` (Telegram could not be asked). ``chat_ok`` False means the
    bot cannot see the chat yet -- add it to the group, or send it /start.
    Never logs the token.
    """
    import json
    import urllib.error
    import urllib.parse
    import urllib.request

    def ask(method: str, **params: str) -> dict[str, Any]:
        url = f"{TELEGRAM_API}/bot{token}/{method}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        with urllib.request.urlopen(urllib.request.Request(url), timeout=10) as resp:
            return json.loads(resp.read(65536).decode("utf-8", "replace"))

    try:
        me = ask("getMe")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 404):
            return {"ok": False, "code": "bot_refused"}
        return {"ok": False, "code": "unreachable"}
    except (OSError, ValueError):
        return {"ok": False, "code": "unreachable"}
    username = str((me.get("result") or {}).get("username") or "") if isinstance(me, dict) else ""
    if not (isinstance(me, dict) and me.get("ok") and username):
        return {"ok": False, "code": "bot_refused"}
    try:
        seen = ask("getChat", chat_id=chat)
        chat_ok: bool | None = bool(isinstance(seen, dict) and seen.get("ok"))
    except urllib.error.HTTPError:
        chat_ok = False  # 400 "chat not found": not a member, or never started
    except (OSError, ValueError):
        chat_ok = None
    return {"ok": True, "bot": "@" + username, "chat_ok": chat_ok}


def _telegram_direct(text: str, *, group_route: bool = False) -> bool:
    """Send straight to Telegram, bypassing the in-process bus.

    The bus adapter only exists in the process the gateway initialised. An
    alert raised from a worker, a CLI command, or a standalone script gets
    ``NullBusAdapter`` -- and the first version of this module simply
    RETURNED there, reporting success while delivering nothing. That is the
    same "looks fine, does nothing" failure this whole project is about,
    and it fooled its own author on 2026-08-28.

    Credentials come from the vault the same way the supervisor reads them,
    over stdlib urllib so this works with nothing else initialised.
    """
    try:
        from kazma_core.config_store import get_config_store

        cs = get_config_store()
        token = str(cs.get("connectors.telegram.token", "") or "").strip()
        chat = (
            str(cs.get("guard.telegram.chat_id", "") or "").strip()
            or str(cs.get("connectors.telegram.swarm_chat_id", "") or "").strip()
            or str(cs.get("swarm.group_chat_id", "") or "").strip()
        )
        # 'telegram-group' route (2026-09-03): deliver to the alerts group
        # when one is set (Kazma's own bot), else to the swarm's output group
        # via its own bot token when present, else the main bot token.
        alerts_group = str(cs.get(ALERTS_GROUP_KEY, "") or "").strip() if group_route else ""
        if alerts_group:
            chat = alerts_group
        elif group_route:
            ot = cs.get("swarm.output_target", None)
            if isinstance(ot, dict) and ot.get("enabled") and ot.get("chat_id"):
                chat = str(ot["chat_id"])
                grp_token = str(ot.get("bot_token", "") or "").strip()
                if grp_token:
                    token = grp_token
        if not (token and chat):
            logger.warning(
                "[ops_alerts] NOT DELIVERED: no bus adapter and no Telegram "
                "credentials (connectors.telegram.token / "
                "guard.telegram.chat_id). The alert exists only in this log."
            )
            return False
        return _send_telegram(token, chat, text)
    except Exception as exc:  # noqa: BLE001
        from kazma_core.observability.send_retry import failure_kind

        logger.warning("[ops_alerts] Telegram delivery failed: %s", failure_kind(exc))
        return False


async def telegram_route(text: str, channels: list[str], outcome: dict[str, list[str]]) -> bool:
    """Send the Telegram route with the alerts bot, when one is chosen and the
    route is on (``channels`` empty is every route). True when it took the
    alert -- Kazma's chat bot then leaves the route alone; False when none is
    chosen or it did not take it, and Kazma's chat bot sends it as before.
    Records the outcome under ``telegram`` / ``alerts-bot``."""
    if channels and "telegram" not in channels:
        return False
    took = await asyncio.to_thread(_alerts_bot_send, text)
    if took is True:
        outcome.setdefault("sent", []).append("telegram")
    elif took is False:
        outcome.setdefault("failed", []).append(ALERTS_BOT_ROUTE)
    return took is True


async def group_route(text: str) -> bool:
    """The "Telegram (group)" route: the alerts bot to the alerts group when
    one is chosen, else -- or when it does not take it -- Kazma's chat bot."""
    if await asyncio.to_thread(_alerts_bot_send, text, group_route=True) is True:
        return True
    return await asyncio.to_thread(_telegram_direct, text, group_route=True)


async def _deliver(text: str, outcome: dict[str, list[str]] | None = None) -> bool:
    """Deliver an alert. Returns whether it actually went anywhere.

    Prefers the in-process bus (it reaches every configured platform, not
    just Telegram) and falls back to a direct send. Silence is never an
    acceptable outcome here: if neither works, that is logged at WARNING
    rather than swallowed.

    Routing (2026-09-03): ``notifications.ops.channels`` selects which
    platforms receive ops alerts (empty = all configured). With a FanOut
    bus only the selected adapters are sent through; the Telegram-direct
    fallback only fires when Telegram is among the selected (or routing
    is unset).

    *outcome*, when given, collects the routes that took the alert
    (``sent``) and those that did not (``failed``): the Settings test says
    where it went.
    """
    if outcome is None:
        outcome = {}
    sent = outcome.setdefault("sent", [])
    failed = outcome.setdefault("failed", [])
    # A settings read: on Postgres a round trip that waits the pool's timeout
    # while the database is away -- on the loop it froze the server 15 s to
    # deliver the alert about that very outage (2026-10-22).
    channels = await asyncio.to_thread(_ops_channels)
    # The alerts bot, when one is chosen, takes the Telegram route itself.
    sent_bot = await telegram_route(text, channels, outcome)
    # The group route is Telegram-direct only (it is not a bus adapter):
    # always fire it alongside whatever the bus delivers.
    sent_group = False
    if "telegram-group" in channels:
        try:
            sent_group = await group_route(text)
        except Exception:  # noqa: BLE001
            logger.warning("[ops_alerts] telegram-group delivery failed", exc_info=True)
        (sent if sent_group else failed).append("telegram-group")
    # Delivered already, by the alerts bot or to the group.
    sent_direct = sent_bot or sent_group
    bus_refused = False
    try:
        from kazma_core.swarm.bus import (
            BusMessage,
            NullBusAdapter,
            get_message_bus,
        )

        adapter = get_message_bus().adapter
        if not isinstance(adapter, NullBusAdapter):
            targets = bus_send_targets(adapter, channels, skip_telegram=sent_bot)
            if channels and not targets:
                if sent_direct:
                    return True  # the alerts bot or the group route delivered it
                if failed:
                    # A chosen route was tried and did not take it (the alerts
                    # group on 11 Dec): a failed delivery, not a routing choice.
                    # It counted as delivered, and the alert was lost unsaid.
                    return False
                logger.info(
                    "[ops_alerts] channels %s match no configured "
                    "adapter — alert not bus-delivered (operator "
                    "routing choice)", channels,
                )
                return True  # deliberately routed nowhere on the bus
            msg = BusMessage(
                worker_name="Kazma",
                worker_role="ops",
                content=text[:4000],
                level="warn",
            )
            # Bounded on the cancel too (audit 2026-10-26 AUD-071, §26E):
            # asyncio.wait_for waits without a bound for a send whose cancel
            # an httpx read absorbed.
            from kazma_core.bounded_cancel import wait_for_bounded

            try:
                results = await wait_for_bounded(
                    asyncio.gather(*(a.send(msg) for a in targets), return_exceptions=True),
                    10.0,
                    what="ops alert bus sends",
                )
            except TimeoutError:
                results = [TimeoutError()] * len(targets)
            for target, result in zip(targets, results):
                route = str(getattr(target, "name", "") or type(target).__name__).lower()
                (sent if result is True else failed).append(route)
            # An adapter reports whether its platform took the message; a
            # bus that took it nowhere is not a delivery (it counted as one
            # until 2026-10-02, so a failed send never reached the fallback).
            if sent_direct or any(r is True for r in results):
                return True
            bus_refused = True
            logger.warning(
                "[ops_alerts] no bus adapter took the alert (%s); trying direct",
                ", ".join(type(r).__name__ if isinstance(r, BaseException) else str(r) for r in results),
            )
    except Exception as exc:  # noqa: BLE001
        bus_refused = True
        logger.warning("[ops_alerts] bus delivery failed, trying direct: %s", exc)

    # No platform bus in this process (worker/CLI/script), or the bus took it
    # nowhere -- go direct. Direct is Telegram-only: honor the routing choice.
    if sent_bot:
        return True  # the Telegram route is delivered; the chat bot need not send it
    if channels and "telegram" not in channels:
        if sent_group:
            return True
        if bus_refused:
            # The chosen channels were tried and did not take it: not a
            # routing choice, a failed delivery (alert() says so).
            return False
        logger.info(
            "[ops_alerts] no bus adapter and Telegram not in channels %s "
            "— alert exists only in this log (operator routing choice)",
            channels,
        )
        return True
    direct = await asyncio.to_thread(_telegram_direct, text)
    (sent if direct else failed).append("telegram")
    return direct


async def deliver_acknowledged(text: str) -> bool:
    """Await existing ops transport and require at least one confirmed route."""
    if not ops_alerts_enabled():
        return False
    outcome: dict[str, list[str]] = {}
    try:
        await _deliver(text, outcome=outcome)
    except asyncio.CancelledError:
        raise
    except (OSError, RuntimeError, ValueError):
        logger.warning("[ops_alerts] acknowledged delivery failed", exc_info=True)
        return False
    return bool(outcome.get("sent"))


def _has_any_sink() -> bool:
    """True if anything could actually receive an alert right now.

    Conservative on purpose: any doubt returns True, because failing to
    deliver an alert is worse than spawning a thread that discovers there was
    nowhere to send it. What this removes is the case where we KNOW nothing
    can receive -- no bus adapter and no Telegram credentials -- and would
    otherwise start a thread, spin up an event loop, attempt a network call,
    fail, and log a warning from inside that thread.

    That is not just waste. The thread is what segfaults CPython when it
    writes to a descriptor whose owner is tearing down (audit 2026-09-16);
    not starting it at all is the only way to close the window rather than
    narrow it.
    """
    try:
        from kazma_core.swarm.bus import NullBusAdapter, get_message_bus

        if not isinstance(get_message_bus().adapter, NullBusAdapter):
            return True
    except Exception:  # noqa: BLE001 — probe must never decide by raising
        return True

    try:
        from kazma_core.config_store import get_config_store

        cs = get_config_store()
        if alerts_bot(cs) is not None:
            return True
        token = str(cs.get("connectors.telegram.token", "") or "").strip()
        chat = (
            str(cs.get("guard.telegram.chat_id", "") or "").strip()
            or str(cs.get("connectors.telegram.swarm_chat_id", "") or "").strip()
            or str(cs.get("swarm.group_chat_id", "") or "").strip()
        )
        return bool(token and chat)
    except Exception:  # noqa: BLE001
        return True


#: What the loop's delivery task returns when nothing could receive the alert.
_NO_SINK = object()


def _say_no_sink() -> None:
    # The WARNING in alert() is already the durable record; this only says
    # the interrupt had nowhere to go.
    logger.debug(
        "[ops_alerts] no bus adapter and no Telegram credentials — "
        "alert exists only in the log; not delivering it"
    )


#: What the loop's delivery task returns for a notice kept off the chats.
_KEPT = object()


async def _deliver_from_the_loop(text: str, notice: tuple[str, str, str, str] | None = None) -> Any:
    """``_deliver`` for an alert raised on a loop: the notice and sink checks
    first, in a thread."""
    if notice is not None and not await asyncio.to_thread(notices_to_chats):
        await asyncio.to_thread(_keep_notice, notice)
        return _KEPT
    if not await asyncio.to_thread(_has_any_sink):
        _say_no_sink()
        return _NO_SINK
    return await _deliver(text)


def _deliver_on_this_loop(text: str, on_delivery: Any = None,
                          notice: tuple[str, str, str, str] | None = None) -> None:
    """The delivery task, on the loop running this call: fire and forget.
    Never await here -- the caller is usually inside an exception handler on
    a hot path. spawn_background keeps a strong ref (audit 2026-09-17: a
    local Task + add_done_callback is not enough; the loop's ref is weak).
    Whether anything can receive it is a settings read (with a vault
    pointer): the task asks it from a thread, so alert() never blocks the
    loop it is called on (audit 2026-10-26 AUD-111)."""
    from kazma_core.background import spawn_background

    task = spawn_background(_deliver_from_the_loop(text, notice), name="ops-alert")

    def _report(t: asyncio.Task) -> None:
        if t.cancelled():
            _delivery_receipt(on_delivery, None)
            return
        if t.exception() is not None:
            _delivery_receipt(on_delivery, None)
            return  # spawn_background already logs the exception
        if t.result() is _KEPT:
            _kept(on_delivery)
            return
        if t.result() is _NO_SINK:
            _delivery_receipt(on_delivery, False)
            return
        if t.result() is False:
            logger.warning("[ops_alerts] alert was NOT delivered anywhere")
        _delivery_receipt(on_delivery, t.result() is True)

    task.add_done_callback(_report)


def _handed_to_the_calling_loop(text: str, on_delivery: Any,
                                notice: tuple[str, str, str, str] | None) -> bool:
    """Hand the delivery task to the loop whose thread handed this work to
    ``eventloop.run_where_no_loop`` (the server's, while ``create_app()``
    arms the second lock), as if the alert had been raised on it; False when
    there is none, or it closed. It runs once that loop has control again,
    after the start has connected the chat apps; nothing here waits for it.
    Until the review of 1146b4148 such an alert went to a delivery thread on
    a loop of its own at once, before the bus was connected: an install that
    sends alerts only to Slack or Discord lost the start's "second lock is
    not armed" (and a ``database.away`` page met while arming)."""
    from kazma_core.eventloop import calling_loop

    caller = calling_loop()
    if caller is None:
        return False
    try:
        caller.call_soon_threadsafe(_deliver_on_this_loop, text, on_delivery, notice)
    except RuntimeError:  # closed between the look and the call
        return False
    return True


def _dispatch(text: str, on_delivery: Any = None, *,
              notice: tuple[str, str, str, str] | None = None) -> None:
    """Deliver without blocking or raising, from sync OR async callers.

    *notice* (key, title, detail, severity) marks an info or success card:
    with Settings -> Alerts' "Notices" off it goes to the bell only."""
    if _handed_to_the_calling_loop(text, on_delivery, notice):
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is not None:
        # Already on an event loop: fire and forget (_deliver_on_this_loop).
        _deliver_on_this_loop(text, on_delivery, notice)
        return

    if notice is not None and not notices_to_chats():
        _keep_notice(notice)
        _kept(on_delivery)
        return

    if not _has_any_sink():
        _say_no_sink()
        _delivery_receipt(on_delivery, False)
        return

    if _on_server_loop(text, on_delivery):
        return

    def _run() -> None:
        from kazma_core.eventloop import run_coroutine_sync

        try:
            delivered = run_coroutine_sync(_deliver(text), name="kazma-ops-alert-delivery") is True
            if not delivered:
                logger.warning("[ops_alerts] alert was NOT delivered anywhere")
            _delivery_receipt(on_delivery, delivered)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[ops_alerts] delivery raised: %s", exc)
            _delivery_receipt(on_delivery, None)
        finally:
            with _threads_lock:
                _dispatch_threads.discard(threading.current_thread())

    # Retained, not fire-and-forget (audit 2026-09-16). This used to be a
    # bare `threading.Thread(...).start()` with no handle kept anywhere: the
    # thread ran asyncio.run(_deliver(...)) -- real network I/O -- and logged
    # warnings from inside it, with nothing able to wait for it or stop it.
    #
    # That is the raw-thread twin of audit F-07 (fire-and-forget asyncio
    # tasks), and it segfaulted CPython: a daemon thread writing to stderr
    # while pytest tore down its fd capture in pytest_runtest_teardown.
    # Reproduced on Linux 2026-09-16 -- tests/test_reply_sink.py crashed with
    # SIGSEGV on the one test that reaches an alert, and passed 17/17 with
    # KAZMA_OPS_ALERTS=0. Anything that can write to a descriptor after its
    # owner has gone needs a handle; see drain_alerts().
    thread = threading.Thread(target=_run, name="ops-alert", daemon=True)
    with _threads_lock:
        _dispatch_threads.add(thread)
    thread.start()


def drain_alerts(timeout: float = 5.0) -> int:
    """Wait for in-flight alert deliveries. Returns how many were still running.

    Alerting is deliberately fire-and-forget on the hot path -- it is called
    from exception handlers guarding the very failures it reports -- but
    "nobody waits for it" must not mean "nobody CAN wait for it". Call this
    before tearing down anything the delivery thread might write to (a log
    handler, a captured stderr, the interpreter itself).
    """
    with _threads_lock:
        pending = [t for t in _dispatch_threads if t.is_alive()]
    for t in pending:
        t.join(timeout=timeout)
    still = sum(1 for t in pending if t.is_alive())
    if still:
        logger.debug("[ops_alerts] %d delivery thread(s) still running", still)
    return still


#: The test alert's text. Plain on purpose: it lands where real alerts land.
_TEST_TITLE = "Test alert"
_TEST_DETAIL = (
    "Sent from Settings to check that alerts reach you. Nothing is wrong; "
    "no action needed."
)


def send_test_alert(*, timeout_s: float = 45.0) -> dict[str, Any]:
    """Send one test alert through the saved alert routes; say where it went.

    The operator's way to see that alerts reach them (Settings -> Adapters &
    Routes). Until 2026-10-02 the only proof was a real failure: an alert the
    boot check raised in a worker thread reached nobody, and nothing showed it.
    This is that path -- the saved routes, the bus, the Telegram fallback --
    run on the server's loop from the calling thread, as an alert raised by a
    background job is. Never throttled, and not an alert (no incident): one
    log line, which the weekly report does not count.

    Blocks until delivery finishes: call it from a worker thread (the route is
    a plain ``def``), never from the loop.
    """
    from kazma_core.eventloop import run_coroutine_sync

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError("send_test_alert blocks; call it from a worker thread")

    text = _format("info", _TEST_TITLE, _TEST_DETAIL, 0, DEFAULT_COOLDOWN_S)
    outcome: dict[str, list[str]] = {"sent": [], "failed": []}
    error = ""
    server = _server_loop
    try:
        if server is not None and not server.is_closed() and server.is_running():
            future = asyncio.run_coroutine_threadsafe(_deliver(text, outcome), server)
            try:
                future.result(timeout=timeout_s)
            except concurrent.futures.TimeoutError:
                future.cancel()
                error = f"no answer within {timeout_s:.0f} s"
            except concurrent.futures.CancelledError:
                error = "the server stopped before it was sent"
        else:
            run_coroutine_sync(_deliver(text, outcome), name="kazma-test-alert")
    except RuntimeError as exc:  # the loop closed between the check and the send
        logger.warning("[ops_alerts] test alert could not be sent: %s", exc)
        error = "the server stopped before it was sent"

    sent = list(dict.fromkeys(outcome["sent"]))
    failed = [r for r in dict.fromkeys(outcome["failed"]) if r not in sent]
    if sent and not failed and not error:
        logger.info("[ops_alerts] test alert delivered to %s", ", ".join(sent))
    else:
        logger.warning(
            "[ops_alerts] test alert: delivered to %s; not delivered to %s%s",
            ", ".join(sent) or "nothing", ", ".join(failed) or "-",
            f" ({error})" if error else "",
        )
    return {
        "ok": bool(sent) and not failed and not error,
        "sent": sent,
        "failed": failed,
        "routes": _ops_channels(),
        "error": error,
    }


def alert(
    key: str,
    title: str,
    detail: str = "",
    *,
    severity: str = "warn",
    cooldown_s: float | None = None,
    on_delivery: Any = None,
    max_detail: int = MAX_DETAIL_CHARS,
) -> bool:
    """Report an operational event. True means delivery was requested.

    ``on_delivery`` receives True only when a platform accepts it, False
    when none does, and None when delivery is interrupted or uncertain.

    Args:
        key: Throttle identity. Occurrences sharing a key are collapsed, so
            it must describe the CONDITION ("mcp.server_down"), not the
            instance — otherwise every failure is unique and nothing is ever
            deduplicated.
        title: One line, readable on a phone.
        detail: Optional context. Truncated; never a raw stack trace.
        severity: info | warn | error | critical.
        cooldown_s: Override the quiet period for this key.
        max_detail: Where ``detail`` is cut (at most 3,500, under Telegram's
            4,096 with the card around it); a diagnosis passes more than the
            default.

    One page per problem (the unified alerts plan, Stage 2): an alert whose
    catalog entry another sender pages instead (``page_receipts.held_by``)
    is recorded, not sent, and leaves the ``[ops_alert_held]`` line; one
    sent that opens an incident is a page receipt the guard's heartbeat
    carries to Kazma Watch, settled by its recovery.

    Never raises. Ever. This is called from exception handlers guarding the
    very paths it reports on.
    """
    try:
        if not ops_alerts_enabled():
            return False
        held = _held_by(key)
        if held:
            # Recorded, not sent: whoever pages it says it once, and its
            # recovery. Not the "[ops_alert]" line the digest counts.
            logger.info("[ops_alert_held] %s | %s (paged by %s)", _receipt_label(key), title, held)
            return False
        cooldown = DEFAULT_COOLDOWN_S if cooldown_s is None else cooldown_s
        send, suppressed = _should_send(key, cooldown)

        # Always leave a log line, sent or not: the log is the record, the
        # alert is only the interrupt. A success or an info notice is logged
        # at INFO: every alert was a WARNING, and the daily digest listed
        # "Crawl completed" among the problems.
        logger.log(
            logging.INFO if severity in _NOTICE_SEVERITIES else logging.WARNING,
            "[ops_alert] %s | %s%s",
            _receipt_label(key), title, "" if send else " (throttled)",
        )
        if not send:
            return False
        formatted = _format(severity, title, detail, suppressed, cooldown, max_detail)
        # Every delivery ends in one receipt (_Receipt): the line under the
        # key Settings -> Alerts reads, and, for a page that opens an
        # incident, the page receipt the heartbeat carries to Kazma Watch.
        receipt = _Receipt(key, on_delivery, page=_record_page(key), card=(title, detail, severity))
        if _is_notice(key, severity):
            _dispatch(formatted, receipt, notice=(key, title, detail, severity))
        else:
            _dispatch(formatted, receipt)
        return True
    except Exception as exc:  # noqa: BLE001 — alerting must never propagate
        logger.debug("[ops_alerts] alert() failed for %s: %s", key, exc)
        return False


def _held_by(key: str) -> str:
    """Who pages *key*'s condition instead of Kazma ("" for Kazma itself)."""
    from kazma_core.observability import page_receipts

    return page_receipts.held_by(key)


def _record_page(key: str) -> Any:
    """The page receipt of a sent alert: its delivery callback, or None."""
    from kazma_core.observability import page_receipts

    return page_receipts.record_page(key)
