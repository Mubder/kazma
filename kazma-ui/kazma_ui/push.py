"""Web Push for task completion (Turn Delivery V2 plan P5).

Covers the one case cursor-resume cannot: Chrome Memory Saver fully
DISCARDS a background tab — on revival there is no live socket, no
journal cursor in memory, and the reply only appears after reload. A
Service Worker + Web Push wakes a notification even then.

Design (industry standard: RFC 8030 Web Push + VAPID auth):
- VAPID keypair is generated once and persisted to ConfigStore
  (``notifications.push.vapid_public_key`` / ``..._private_key``).
- Browser subscriptions (PushSubscription JSON) persist to ConfigStore as
  a bounded JSON list keyed ``notifications.push.subscriptions`` —
  single-operator scale; endpoint hash is the identity.
- :func:`notify_push_turn_complete` fires from the delivery broker's
  terminal-frame path: ONE choke point, both transports, fire-and-forget,
  never raises into the turn. It honours the Settings switch "notify when a
  task finishes" (:func:`turn_complete_notifications_on`, the one reader of
  ``notifications.turn_complete``): until 2026-09-28 only the page read it,
  so a device that had subscribed kept getting pushes after the owner
  switched them off.
- Everything lazy-imports ``pywebpush``. Not installed / no keys ⇒ the
  feature is OFF and every entry point is a cheap no-op
  (same graceful-degradation contract as prometheus_client metrics).
- **A finished answer goes to its own person only** (Spaces): every
  subscription records the account that subscribed it (``_account``), and
  on an install that enforces Spaces a turn is pushed only to the devices of
  its thread's opener (the thread's record; a thread from before Spaces is
  the owner's), and only while that person is still a member of the
  thread's space (:func:`_recipient`). A subscription that names no account
  gets nothing there. An install that does not enforce Spaces pushes to
  every device, as before.
- **A card waiting for an answer goes to the people it asks** (Spaces
  S2-05, :func:`notify_push_approval`): on an install that enforces Spaces,
  the devices of the accounts the card names (``answered_by``), under the
  same switch. Nothing is pushed for a pause elsewhere.
- **Sent on the pinned path** (2026-12): a push service's address is chosen
  by a browser, so the message goes where every chosen address goes
  (``security.pinned_request``): the name resolved and checked public once,
  the socket pinned to that address, no redirect followed. pywebpush only
  encrypts and signs (:class:`_PinnedPushSession` is the session it posts
  through); its own ``requests.post`` resolved the name again and followed
  redirects, so a name that answered public for the check could be posted
  to on the loopback or the LAN.
- **A deleted person's devices go with them** (:func:`forget_account_devices`,
  from ``people.delete_person``).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "push_available",
    "get_vapid_public_key",
    "ensure_vapid_keys",
    "push_state",
    "subscribe",
    "unsubscribe",
    "list_subscriptions",
    "forget_account_devices",
    "notify_push_approval",
    "notify_push_turn_complete",
    "turn_complete_notifications_on",
]

_SUBS_KEY = "notifications.push.subscriptions"
_MAX_SUBSCRIPTIONS = 50
_PUSH_TTL_SECONDS = 24 * 3600
#: One push's whole request (resolve, connect, send, answer).
_SEND_TIMEOUT_S = 20.0
#: A push service answers with a few bytes; more is not read.
_ANSWER_MAX_BYTES = 64 * 1024


def turn_complete_notifications_on() -> bool:
    """The Settings switch "notify when a task finishes"
    (``notifications.turn_complete``: '1'/'0', unset = on). Read live; never
    raises (an unreadable store keeps the default, on)."""
    try:
        from kazma_core.config_store import get_config_store

        raw = get_config_store().get("notifications.turn_complete")
    except Exception:
        logger.debug("[Push] turn-complete switch unreadable; defaulting on", exc_info=True)
        return True
    if raw is None:
        return True
    return str(raw).strip().lower() not in ("0", "false", "off", "no")


def push_available() -> bool:
    """True when pywebpush is importable AND a VAPID public key exists."""
    try:
        import pywebpush  # noqa: F401
    except Exception:
        return False
    return bool(get_vapid_public_key())


def get_vapid_public_key() -> str:
    try:
        from kazma_core.config_store import get_config_store

        return str(get_config_store().get("notifications.push.vapid_public_key") or "")
    except Exception:
        logger.debug("[Push] vapid public key read failed", exc_info=True)
        return ""


#: One keypair is made at a time: two first askers each made one, and the
#: second overwrote the key the first had handed a browser.
_KEY_LOCK = threading.Lock()


def push_state() -> tuple[str, str]:
    """Whether Web Push works on this install, and its public key:
    ``("on", key)``, ``("not_installed", "")`` (the ``push`` part is not
    installed) or ``("no_key", "")`` (the key could not be made).

    The install's key is made here the first time it is asked for. It was
    made only when a push was sent, and a push went only to a browser that
    had subscribed with that key: push never turned on (live, 2026-12).
    Blocking (the settings store, the key's making)."""
    try:
        import py_vapid  # noqa: F401
        import pywebpush  # noqa: F401
    except ImportError:
        return "not_installed", ""
    key = get_vapid_public_key()
    if not key:
        made = ensure_vapid_keys()
        key = made[0] if made else ""
    return ("on", key) if key else ("no_key", "")


def ensure_vapid_keys() -> tuple[str, str] | None:
    """Generate + persist a VAPID keypair once. Returns (public, private)."""
    with _KEY_LOCK:
        return _ensure_vapid_keys()


def _ensure_vapid_keys() -> tuple[str, str] | None:
    try:
        from kazma_core.config_store import get_config_store

        store = get_config_store()
        pub = str(store.get("notifications.push.vapid_public_key") or "")
        priv = str(store.get("notifications.push.vapid_private_key") or "")
        if pub and priv:
            return pub, priv
        from py_vapid import Vapid

        made = Vapid()
        made.generate_keys()
        pub, priv = _key_strings(made)
        store.set("notifications.push.vapid_public_key", pub)
        store.set("notifications.push.vapid_private_key", priv)
        return pub, priv
    except Exception:
        # Said: with no key, push is off on this install (Settings says so).
        logger.warning("[Push] the push key could not be made; push stays off", exc_info=True)
        return None


def _key_strings(made: Any) -> tuple[str, str]:
    """The browsers' half of a new keypair (the ``applicationServerKey``: the
    uncompressed point, base64url) and the signing half as pywebpush reads it
    (the raw 32-byte scalar, base64url; ``Vapid.from_string``). It read
    ``Vapid.application_server_key``, which py_vapid does not have, and kept
    the private key as PEM, which pywebpush cannot read: no key was ever made
    (2026-12)."""
    import base64

    from cryptography.hazmat.primitives import serialization

    point = made.public_key.public_bytes(serialization.Encoding.X962,
                                         serialization.PublicFormat.UncompressedPoint)
    scalar = made.private_key.private_numbers().private_value.to_bytes(32, "big")

    def b64url(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    return b64url(point), b64url(scalar)


def _load_subs() -> list[dict[str, Any]]:
    try:
        from kazma_core.config_store import get_config_store

        raw = get_config_store().get(_SUBS_KEY)
    except Exception:
        return []
    return _as_list(raw)


def _endpoint_refusal(endpoint: str) -> str | None:
    """Why the server will not POST to *endpoint*, or None when it may.

    AUD-103: any URL a browser sent was stored as a subscription and every
    finished turn POSTed to it -- a client could point the server at an
    internal host (a metadata service, the database's admin port). A push
    service is a public https host (FCM, Mozilla, Apple, Microsoft), so the
    endpoint must be https and pass the SSRF check every server-side fetch
    uses, with its name resolving. Resolves DNS: call off the event loop.
    """
    from urllib.parse import urlsplit

    text = str(endpoint or "").strip()
    try:
        parts = urlsplit(text)
    except ValueError:
        return "invalid push endpoint"
    if parts.scheme != "https" or not parts.hostname:
        return "push endpoint must be an https URL"
    try:
        from kazma_core.security.ssrf import validate_url

        validate_url(text, block_unresolved=True)
    except (ValueError, OSError) as exc:  # SSRFError is a ValueError
        from kazma_core.errors import validation_error

        return f"push endpoint refused: {validation_error(exc)}"
    return None


def _endpoint_hash(sub: dict[str, Any]) -> str:
    ep = str((sub or {}).get("endpoint") or "")
    return hashlib.sha256(ep.encode("utf-8")).hexdigest()[:24]


def _as_list(raw: Any) -> list[dict[str, Any]]:
    try:
        subs = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except ValueError:  # not JSON: no readable subscriptions
        return []
    return subs if isinstance(subs, list) else []


def _update_subs(change: Any) -> int:
    """Apply ``change(list) -> list`` to the stored subscriptions; return the count.

    AUD-103: subscribe, unsubscribe and the 410 prune each loaded the list,
    changed it and saved it, so two at once (a browser subscribing while a
    finished turn pruned a dead device) dropped one of the changes. One
    ``atomic_update`` (BEGIN IMMEDIATE / FOR UPDATE) holds the row across the
    read and the write. Blocking: call off the event loop.
    """
    from kazma_core.config_store import get_config_store

    count = 0

    def _apply(raw: Any) -> str:
        nonlocal count
        subs = change(_as_list(raw))[-_MAX_SUBSCRIPTIONS:]
        count = len(subs)
        return json.dumps(subs)

    get_config_store().atomic_update(_SUBS_KEY, _apply)
    return count


def subscribe(subscription: dict[str, Any], *, account: str | None = None) -> dict[str, Any]:
    """Persist a browser PushSubscription JSON. Idempotent per endpoint.

    *account* is the account the browser is signed in as (None for a sign-in
    Kazma has no account for); it decides whose finished answers the device
    is sent once Spaces is enforced. A device that subscribes again under
    another account is that account's from then on.

    Blocking (DNS and a settings write): call off the event loop.
    """
    if not isinstance(subscription, dict) or not subscription.get("endpoint"):
        return {"status": "error", "error": "invalid subscription"}
    refusal = _endpoint_refusal(str(subscription.get("endpoint")))
    if refusal:
        return {"status": "error", "error": refusal}
    hid = _endpoint_hash(subscription)
    record = {k: v for k, v in subscription.items() if not str(k).startswith("_")}
    record["_id"] = hid
    record["_account"] = str(account or "")
    count = _update_subs(lambda subs: [s for s in subs if s.get("_id") != hid] + [record])
    return {"status": "ok", "count": count}


def unsubscribe(endpoint: str) -> dict[str, Any]:
    """Remove a subscription by endpoint. Blocking: call off the event loop."""
    hid = hashlib.sha256(str(endpoint or "").encode("utf-8")).hexdigest()[:24]
    count = _update_subs(lambda subs: [s for s in subs if s.get("_id") != hid])
    return {"status": "ok", "count": count}


def list_subscriptions() -> list[dict[str, Any]]:
    return [s for s in _load_subs() if s.get("endpoint")]


def forget_account_devices(account_id: str) -> None:
    """Remove every device subscribed by *account_id* (the person was
    deleted, ``people.delete_person``): the list keeps no endpoint of an
    account that is gone. A settings store that refuses is said in the
    log, never raised: the devices already reach nobody, since every push
    asks who may act. Blocking (a settings transaction): call off the event
    loop."""
    from kazma_core.db.pg_helpers import store_errors

    who = str(account_id or "")
    if not who:
        return

    def _drop(subs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [s for s in subs if str(s.get("_account") or "") != who]

    try:
        _update_subs(_drop)
    except (*store_errors(), OSError, RuntimeError, ValueError, TypeError):
        logger.warning("[Push] the devices of deleted account %s were not removed", who[:40],
                       exc_info=True)


class _PushNotSent(OSError):
    """The pinned send failed before a push service answered (refused
    address, no connection, timeout). The text names no address."""


class _PushAnswer:
    """A push service's answer as pywebpush reads it (``status_code``,
    ``reason``, ``text``, ``headers``)."""

    def __init__(self, status_code: int, reason: str, text: str, headers: dict[str, str]) -> None:
        self.status_code = status_code
        self.reason = reason
        self.text = text
        self.headers = headers


class _PinnedPushSession:
    """The session pywebpush posts through: the encrypted, signed message
    goes out on the pinned path (``security.pinned_request``) on *loop*,
    the event loop the push started on. Its ``post`` blocks its worker
    thread until the answer, and never follows a redirect: a 3xx is the
    answer, and pywebpush counts it a failure."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def post(self, endpoint: str, *, timeout: Any = None, data: Any = None,
             headers: dict[str, Any] | None = None, **_unused: Any) -> _PushAnswer:
        import concurrent.futures

        import httpx

        from kazma_core.security.pinned_request import pinned_request

        body = data if isinstance(data, bytes) else (str(data).encode("utf-8") if data is not None else b"")
        sent = asyncio.run_coroutine_threadsafe(pinned_request(
            "POST", str(endpoint),
            headers={str(k): str(v) for k, v in (headers or {}).items()},
            content=body, timeout=_SEND_TIMEOUT_S, max_bytes=_ANSWER_MAX_BYTES,
        ), self._loop)
        try:
            answer = sent.result(timeout=_SEND_TIMEOUT_S + 5)
        except ValueError:
            raise  # the address was refused (SSRFError is a ValueError)
        except (concurrent.futures.TimeoutError, TimeoutError) as exc:
            sent.cancel()
            raise _PushNotSent("the push service did not answer in time") from exc
        except (httpx.HTTPError, OSError, RuntimeError) as exc:
            # httpx's transport errors, the resolver's OSError, a closed loop.
            raise _PushNotSent(f"the push could not be sent ({type(exc).__name__})") from exc
        return _PushAnswer(answer.status_code, answer.reason_phrase or "", answer.text,
                           dict(answer.headers))


def _recipient(thread_id: str | None) -> str | None:
    """The one account a finished turn of *thread_id* is pushed to on an
    install that enforces Spaces, or None for nobody: the thread's opener
    (its record; a thread with no record is from before Spaces and is the
    owner's, N19), while they may still act in the thread's space
    (``identity.may_act_here``: a member, enabled -- 2026-12, a disabled
    account kept getting its answers). A turn with no thread is nobody's.
    Blocking (the thread record and the identity store); an unreadable store
    answers nobody, never a guess."""
    if not thread_id:
        return None
    import sqlite3

    from kazma_core.spaces import identity, threads
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    try:
        record = threads.record_of(str(thread_id))
        opener = record.opener if record is not None else OWNER_ACCOUNT_ID
        space = threads.thread_home(str(thread_id))
        return opener if identity.may_act_here(opener, space) else None
    except (sqlite3.Error, OSError, identity.IdentityUnavailable):
        logger.warning("[Push] whose thread %s is cannot be read; nothing pushed",
                       str(thread_id)[:12], exc_info=True)
        return None


def _push_plan(
    thread_id: str | None = None,
) -> tuple[tuple[str, str], list[dict[str, Any]]] | None:
    """The keys and subscriptions a finished turn of *thread_id* is pushed
    to, or None: the owner switched the notifications off, no VAPID keys, or
    no device. On an install that enforces Spaces only the devices of the
    turn's own person (:func:`_recipient`). Settings-store reads: run off
    the event loop."""
    if not turn_complete_notifications_on():
        return None
    from kazma_core.spaces.scope import spaces_enforced

    subs = list_subscriptions()
    if spaces_enforced():
        person = _recipient(thread_id)
        subs = [s for s in subs if person and s.get("_account") == person]
    if not subs:
        return None
    keys = ensure_vapid_keys()
    if not keys:
        return None
    return keys, subs


def _approval_plan(card: dict[str, Any]) -> tuple[tuple[str, str], list[dict[str, Any]]] | None:
    """The keys and the devices a card waiting for an answer is pushed to
    (Spaces S2-05): only on an install that enforces Spaces, under the
    notifications switch, to the devices of the accounts the card names that
    may be asked now (:func:`_may_be_asked`). Settings-store reads: off the
    event loop. Raises ``IdentityUnavailable`` when who may be asked cannot
    be read (nothing is pushed)."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced() or not turn_complete_notifications_on():
        return None
    named = {str(a) for a in card.get("answered_by") or () if a}
    people = _may_be_asked(card, named) if named else set()
    subs = [s for s in list_subscriptions() if s.get("_account") in people] if people else []
    if not subs:
        return None
    keys = ensure_vapid_keys()
    return (keys, subs) if keys else None


def _may_be_asked(card: dict[str, Any], named: set[str]) -> set[str]:
    """Of the accounts *card* names, those it may still be pushed to
    (2026-12: a disabled account still got approval pushes): an enabled
    account, and the card's own asker only while they may act in the card's
    space (``identity._acts_in``; the space of its thread, when the card
    names one). An approver or the admin answers in the asker's place and
    need not be a member there. Blocking."""
    from kazma_core.spaces import identity, threads

    registry = identity.read_registry()
    asker = str(card.get("asker") or "")
    thread = str(card.get("thread_id") or "")
    space = threads.thread_home(thread) if thread else ""
    return {a for a in named if identity._enabled_account(registry, a)
            and (a != asker or not space or identity._acts_in(registry, a, space))}


async def notify_push_approval(card: dict[str, Any]) -> int:
    """Push "an approval is waiting" to the devices of the people *card*
    asks (:func:`_approval_plan`). Returns the delivered count; never
    raises. The text names the tool only: never its arguments."""
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        return 0
    from kazma_core.db.pg_helpers import store_errors

    try:
        plan = await asyncio.to_thread(_approval_plan, card)
    except (*store_errors(), OSError, RuntimeError, ValueError, TypeError):
        # The settings store or the identity store could not answer: nothing
        # is pushed, never a guess at whose devices.
        logger.warning("[Push] the devices for a waiting card could not be read", exc_info=True)
        return 0
    if plan is None:
        return 0
    (_pub, priv), subs = plan
    tool = str(card.get("tool") or "")[:80]
    session = _PinnedPushSession(asyncio.get_running_loop())

    def _send_one(sub: dict[str, Any]) -> bool:
        refusal = _endpoint_refusal(str(sub.get("endpoint") or ""))
        if refusal:
            logger.warning("[Push] subscription not sent: %s", refusal)
            return False
        try:
            webpush(
                subscription_info={"endpoint": sub.get("endpoint"), "keys": sub.get("keys") or {}},
                data=json.dumps({"title": "Kazma \u2014 approval waiting",
                                 "body": f"Kazma is waiting for your approval: {tool}" if tool
                                 else "Kazma is waiting for your approval."}),
                vapid_private_key=priv,
                vapid_claims={"sub": "mailto:admin@kazma.local"},
                ttl=_PUSH_TTL_SECONDS,
                requests_session=session,
            )
            return True
        except (WebPushException, OSError, ValueError, TypeError):
            logger.debug("[Push] approval push failed", exc_info=True)
            return False

    results = await asyncio.gather(*(asyncio.to_thread(_send_one, s) for s in subs))
    return sum(1 for ok in results if ok)


async def notify_push_turn_complete(summary: str, *, thread_id: str | None = None) -> int:
    """Fire-and-forget push of a finished turn of *thread_id* to the devices
    that may see it (:func:`_push_plan`). Returns delivered count.

    Dead subscriptions (410 Gone) are pruned. Never raises.
    """
    try:
        from pywebpush import webpush, WebPushException
    except Exception:
        return 0
    plan = await asyncio.to_thread(_push_plan, thread_id)
    if plan is None:
        return 0
    (pub, priv), subs = plan
    session = _PinnedPushSession(asyncio.get_running_loop())

    def _send_one(sub: dict[str, Any]) -> bool:
        # AUD-103: checked again at send time -- a stored endpoint from an
        # older build, or a name that now resolves to an internal address.
        refusal = _endpoint_refusal(str(sub.get("endpoint") or ""))
        if refusal:
            logger.warning("[Push] subscription not sent: %s", refusal)
            return False
        try:
            webpush(
                subscription_info={
                    "endpoint": sub.get("endpoint"),
                    "keys": sub.get("keys") or {},
                },
                data=json.dumps({"title": "Kazma \u2014 task finished",
                                 "body": summary[:300]}),
                vapid_private_key=priv,
                vapid_claims={"sub": "mailto:admin@kazma.local"},
                ttl=_PUSH_TTL_SECONDS,
                requests_session=session,
            )
            return True
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status == 410:
                try:
                    unsubscribe(str(sub.get("endpoint") or ""))
                except Exception:
                    # The dead device is tried (and pruned) again next turn.
                    logger.warning("[Push] could not prune a dead subscription", exc_info=True)
            logger.debug("[Push] send failed (%s)", status or "unknown")
            return False
        except Exception:
            logger.debug("[Push] send failed", exc_info=True)
            return False

    results = await asyncio.gather(*(asyncio.to_thread(_send_one, s) for s in subs))
    return sum(1 for ok in results if ok)
