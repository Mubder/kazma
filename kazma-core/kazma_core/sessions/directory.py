"""Cross-platform conversation directory.

A *season* is one LangGraph ``thread_id``. Web sidebar rows, gateway
``active_thread.{sender}`` pointers, and SessionStore delivery context
all point at that id. Switching mouths updates the pointer + delivery
target; the checkpointed conversation is unchanged.

Platform IDs (chat_id / channel_id) never enter this module's public
records — only ``platform`` labels and titles.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "SessionEntry",
    "bind_sender_to_thread",
    "canonical_web_session",
    "chat_began",
    "create_named_session",
    "enrich_summary",
    "find_mouth_thread",
    "format_session_list",
    "infer_origin",
    "list_directory",
    "prune_twin_sessions",
    "remember_sender_thread",
    "resolve_session",
    "stamp_last_platform",
]

_LAST_PLATFORM_KEY = "session.last_platform.{tid}"
_MAX_LIST = 40


@dataclass(frozen=True)
class SessionEntry:
    """One row in the operator-wide session directory."""

    session_id: str
    thread_id: str
    title: str
    platform: str
    origin: str
    message_count: int
    updated_at: str
    pinned: bool = False
    archived: bool = False

    @property
    def short_id(self) -> str:
        src = self.thread_id or self.session_id
        return src[-8:] if len(src) >= 8 else src


def infer_origin(session_id: str, title: str = "") -> str:
    """Guess which mouth minted this row (not necessarily last used)."""
    sid = (session_id or "").lower()
    t_low = (title or "").lower()
    if sid.startswith("gw-telegram") or "telegram" in t_low:
        return "telegram"
    if sid.startswith("gw-discord") or "discord" in t_low:
        return "discord"
    if sid.startswith("gw-slack") or "slack" in t_low:
        return "slack"
    if sid.startswith("gw-"):
        return "gateway"
    return "web"


def _last_platform_stored(thread_id: str) -> str:
    if not thread_id:
        return ""
    try:
        from kazma_core.config_store import get_config_store

        v = get_config_store().get(_LAST_PLATFORM_KEY.format(tid=thread_id))
        if v:
            return str(v).strip().lower()
    except Exception:
        logger.debug("[sessions] last_platform read failed", exc_info=True)
    return ""


def remember_sender_thread(sender_id: str, thread_id: str) -> None:
    """Persist which season this mouth is on (ConfigStore)."""
    if not sender_id or not thread_id:
        return
    try:
        from kazma_core.config_store import get_config_store

        get_config_store().set(
            f"active_thread.{sender_id}",
            thread_id,
            category="session",
        )
    except Exception:
        logger.warning("[sessions] persist active_thread failed", exc_info=True)


_OWNER_KEY_PREFIX = "session.owner."
_OPEN_TAKEOVER_ENV = "KAZMA_SESSION_OPEN_TAKEOVER"


class ThreadOwnerUnavailable(RuntimeError):
    """A strict ownership lookup could not read its durable registry."""


def _open_takeover_enabled() -> bool:
    """Shared-team opt-in: any allowlisted sender may take over any season.
    One of the open switches (``boot_guard.OPEN_SWITCHES``), read as they
    all are."""
    from kazma_core.security.boot_guard import env_flag

    return env_flag(_OPEN_TAKEOVER_ENV)


def record_thread_owner(thread_id: str, sender_id: str) -> bool:
    """Record the owning sender of a thread — FIRST writer wins.

    Setdefault semantics: never overwritten, so a later ``/session``
    take-over cannot transfer ownership to the taking-over sender. Called
    at thread-creation sites (named seasons, forks, first bind). Blocking (a
    settings write): call it off the event loop.

    Returns False when the record could not be written, logged at WARNING:
    a chat nobody owns refuses every approval on the chat apps, and the
    failure was swallowed at DEBUG (Time Travel audit TT-07: a fork made
    that way could never be approved on).
    """
    if not thread_id or not sender_id:
        return False
    try:
        from kazma_core.config_store import get_config_store

        key = f"{_OWNER_KEY_PREFIX}{thread_id}"
        store = get_config_store()
        store.set_if_absent(key, sender_id, category="session")
        return True
    except Exception:
        logger.warning("[sessions] owner of %s NOT recorded: approvals on it will be refused",
                       thread_id, exc_info=True)
        return False


def thread_owner(thread_id: str, *, strict: bool = False) -> str:
    """The sender that owns *thread_id* ("" when unowned/derivable-none).

    Explicit registry first; deterministic per-DM ids (``gw-<plat>-<id>``
    with no minted uuid suffix) derive their owner from the id itself, so
    pre-ownership-registry threads keep working with no migration.
    Authorization callers use ``strict=True``: a failed registry read must
    raise rather than mask a stored owner with that legacy fallback.
    """
    if not thread_id:
        return ""
    try:
        from kazma_core.config_store import get_config_store

        owner = str(
            get_config_store().get(f"{_OWNER_KEY_PREFIX}{thread_id}", "") or ""
        ).strip()
        if owner:
            return owner
    except Exception as exc:
        logger.debug("[sessions] owner read failed", exc_info=True)
        if strict:
            raise ThreadOwnerUnavailable("Thread ownership storage is unavailable") from exc
    # Deterministic DM form: gw-<platform>-<tail>. The full match excludes
    # named/fork ids' extra '-<8 hex>' segment; an eight-digit sender is
    # itself valid and must not be confused with that suffix.
    m = re.match(r"^gw-([a-z0-9_]+)-([A-Za-z0-9_]+)$", thread_id)
    if m:
        return f"{m.group(1)}:{m.group(2)}"
    return ""


def sender_may_take_over(
    sender_id: str, thread_id: str, *, admin: bool = False,
) -> tuple[bool, str]:
    """Whether *sender_id* may bind their mouth to *thread_id*.

    Audit H-3: ``/session <id>`` used to let ANY allowlisted sender take
    over ANY season — including another user's — which also defeated the
    HITL cross-thread owner check (after take-over, the victim's gate is
    on the attacker's "own" thread). Now: the owner must match.

    A season with no owner on record (every chat started on the Web) is the
    operator's: only a gateway *admin* takes it over. It was open to any
    sender until 2026-11-10, and with an empty allowlist that is anyone who
    can message the bot: ``/sessions`` listed the operator's chats and
    ``/switch 1`` handed one over, history included (security audit
    SEC-04). Shared-team deployments can opt in via
    ``KAZMA_SESSION_OPEN_TAKEOVER=1``.
    """
    if not sender_id or not thread_id:
        return True, ""
    if _open_takeover_enabled():
        return True, ""
    owner = thread_owner(thread_id)
    if not owner:
        return bool(admin), ""
    if owner == sender_id:
        return True, ""
    logger.warning(
        "[sessions] take-over denied: sender=%s thread=%s owner=%s",
        sender_id, thread_id, owner,
    )
    return False, owner


def find_mouth_thread(
    sender_id: str,
    *,
    platform: str = "",
    username: str = "",
) -> str | None:
    """Return the season this mouth should continue (no minting).

    Order: ConfigStore pointer → deterministic ``gw-<platform>-<id>`` row
    → newest existing season for this platform+username. Never invents an id.
    """
    if sender_id:
        try:
            from kazma_core.config_store import get_config_store

            persisted = get_config_store().get(f"active_thread.{sender_id}")
            if persisted:
                return str(persisted)
        except Exception:
            logger.debug("[sessions] active_thread read failed", exc_info=True)

    plat = (platform or "").strip().lower()
    tail = ""
    if sender_id and ":" in sender_id:
        _p, tail = sender_id.split(":", 1)
        if not plat:
            plat = _p.strip().lower()
    elif sender_id:
        tail = sender_id
    det = f"gw-{plat}-{tail}" if plat and tail else ""

    try:
        from kazma_ui.session_manager import get_session_manager

        sm = get_session_manager()
        if det:
            sess = sm.get(det) or sm.get_by_thread_id(det)
            if sess is not None:
                return str(sess.thread_id or sess.session_id)
    except Exception:
        logger.debug("[sessions] mouth SM lookup failed", exc_info=True)
    return None


def canonical_web_session(thread_id: str) -> Any | None:
    """The one SessionManager row that should receive this thread's transcript.

    Prefer a named season with more history over an auto-titled twin
    (``Telegram · user``) so take-over cannot write the same turn twice.
    """
    if not thread_id:
        return None
    try:
        from kazma_ui.session_manager import get_session_manager

        store = get_session_manager()
    except Exception:
        return None
    seen: set[str] = set()
    candidates: list[Any] = []
    for sess in (store.get(thread_id), store.get_by_thread_id(thread_id)):
        if sess is None:
            continue
        sid = str(getattr(sess, "session_id", "") or "")
        if not sid or sid in seen:
            continue
        seen.add(sid)
        candidates.append(sess)
    if not candidates:
        return store.get_or_create(thread_id)

    def _score(sess: Any) -> tuple[int, int, int]:
        title = str(getattr(sess, "title", "") or "").strip()
        low = title.lower()
        auto = (not title) or low.startswith("linked ") or " · " in low
        return (
            0 if auto else 1,
            len(getattr(sess, "messages", None) or []),
            1 if sess.session_id == thread_id else 0,
        )

    return max(candidates, key=_score)


def _twin_score(sess: Any) -> tuple[int, int, int]:
    title = str(getattr(sess, "title", "") or "").strip()
    low = title.lower()
    auto = (not title) or low.startswith("linked ") or " · " in low
    return (
        0 if auto else 1,
        len(getattr(sess, "messages", None) or []),
        1 if getattr(sess, "session_id", "") == getattr(sess, "thread_id", "") else 0,
    )


def prune_twin_sessions(*, apply: bool = True) -> list[str]:
    """Archive extra sidebar rows that share one LangGraph thread.

    Keeps ``canonical_web_session`` (named / longer). Archives auto-titled
    twins such as ``Telegram · bAlfaris``. Never archives the last row.
    Returns archived session_ids (empty when nothing to do).
    """
    try:
        from kazma_ui.session_manager import get_session_manager

        store = get_session_manager()
        rows = store.list_all(
            include_archived=False, include_empty=True, prune_empty=False,
        )
    except Exception:
        logger.debug("[sessions] twin prune skipped", exc_info=True)
        return []

    by_thread: dict[str, list[Any]] = {}
    for sess in rows:
        tid = str(getattr(sess, "thread_id", "") or getattr(sess, "session_id", "") or "")
        if not tid:
            continue
        by_thread.setdefault(tid, []).append(sess)

    archived: list[str] = []
    for tid, group in by_thread.items():
        if len(group) < 2:
            continue
        keep = max(group, key=_twin_score)
        keep_id = str(getattr(keep, "session_id", "") or "")
        for sess in group:
            sid = str(getattr(sess, "session_id", "") or "")
            if not sid or sid == keep_id:
                continue
            if apply:
                try:
                    store.set_archived(sid, True)
                except Exception:
                    logger.debug("[sessions] archive twin %s failed", sid, exc_info=True)
                    continue
            archived.append(sid)
            logger.info(
                "[sessions] archived twin season %s (kept %s on thread %s)",
                sid[:12],
                keep_id[:12],
                tid[:12],
            )
    return archived


def stamp_last_platform(thread_id: str, platform: str) -> None:
    """Record which mouth last spoke on this season (ConfigStore, durable)."""
    if not thread_id or not platform:
        return
    plat = platform.strip().lower()
    try:
        from kazma_core.config_store import get_config_store

        get_config_store().set(
            _LAST_PLATFORM_KEY.format(tid=thread_id),
            plat,
            category="session",
        )
    except Exception:
        logger.debug("[sessions] last_platform stamp failed", exc_info=True)


def enrich_summary(summary: dict[str, Any]) -> dict[str, Any]:
    """Add origin / last-mouth fields to a ChatSession.to_summary() dict."""
    out = dict(summary)
    sid = str(out.get("session_id") or "")
    tid = str(out.get("thread_id") or sid)
    origin = infer_origin(sid, str(out.get("title") or ""))
    last = _last_platform_stored(tid) or origin
    out["origin"] = origin
    out["last_platform"] = last
    out["platform"] = last
    out["thread_id"] = tid
    out["short_id"] = tid[-8:] if len(tid) >= 8 else tid
    return out


def chat_began(thread_id: str) -> float | None:
    """When the first message a chat holds was written (epoch), 0.0 when the
    message does not say, None when the chat holds no message: a new one, or
    one whose history was cleared. Blocking: the chat store."""
    from kazma_core.memory.chat_history import epoch_of
    from kazma_ui.session_manager import get_session_manager

    session = get_session_manager().get_by_thread_id(thread_id)
    for row in list(getattr(session, "messages", None) or []):
        if isinstance(row, dict):
            return epoch_of(row.get("ts")) or 0.0
    return None


def _entry_from_chat_session(sess: Any) -> SessionEntry:
    sid = str(getattr(sess, "session_id", "") or "")
    tid = str(getattr(sess, "thread_id", "") or sid)
    title = str(getattr(sess, "title", "") or "") or sid[:8]
    origin = infer_origin(sid, title)
    last = _last_platform_stored(tid) or origin
    msgs = getattr(sess, "messages", None) or []
    return SessionEntry(
        session_id=sid,
        thread_id=tid,
        title=title,
        platform=last,
        origin=origin,
        message_count=len(msgs) if isinstance(msgs, list) else int(
            getattr(sess, "message_count", 0) or 0
        ),
        updated_at=str(getattr(sess, "updated_at", "") or getattr(sess, "created_at", "") or ""),
        pinned=bool(getattr(sess, "pinned", False)),
        archived=bool(getattr(sess, "archived", False)),
    )


def list_directory(
    *, include_archived: bool = False, limit: int = _MAX_LIST, only_for: str | None = None,
) -> list[SessionEntry]:
    """Newest-first operator session list (SessionManager is the SoT).

    *only_for* names a chat-app sender who is not a gateway admin: the list
    is then that sender's own seasons, never the operator's (SEC-04).
    """
    try:
        from kazma_ui.session_manager import get_session_manager

        store = get_session_manager()
        rows = store.list_all(include_archived=include_archived)
    except Exception:
        logger.debug("[sessions] SessionManager unavailable", exc_info=True)
        return []
    entries = [_entry_from_chat_session(s) for s in rows]
    if only_for is not None and not _open_takeover_enabled():
        entries = [e for e in entries if only_for and thread_owner(e.thread_id) == only_for]
    if limit and limit > 0:
        return entries[:limit]
    return entries


def resolve_session(
    query: str,
    *,
    current_thread_id: str | None = None,
    include_archived: bool = False,
    only_for: str | None = None,
) -> SessionEntry | None:
    """Resolve a user pick (index, id, suffix, or unique title).

    *only_for*: as :func:`list_directory`, so a number means the same season
    in the list a non-admin sender was shown.
    """
    raw = (query or "").strip()
    if not raw:
        return None
    if raw.startswith("#"):
        raw = raw[1:].strip()
        if not raw:
            return None
    q = raw.lower()
    if q in {"here", "current", ".", "this"}:
        if not current_thread_id:
            return None
        return resolve_session(current_thread_id, include_archived=True)

    entries = list_directory(include_archived=include_archived, limit=_MAX_LIST, only_for=only_for)

    # Stable identity first: full id, exact short_id, then unique suffix.
    # List index is last — numbers reshuffle as seasons update.
    for e in entries:
        if raw == e.session_id or raw == e.thread_id:
            return e
        if q == e.session_id.lower() or q == e.thread_id.lower():
            return e
        if q == e.short_id.lower():
            return e

    if len(raw) >= 4:
        suffix_hits = [
            e for e in entries
            if e.session_id.lower().endswith(q)
            or e.thread_id.lower().endswith(q)
            or e.short_id.lower().endswith(q)
        ]
        if len(suffix_hits) == 1:
            return suffix_hits[0]

    if q.isdigit():
        idx = int(q)
        if 1 <= idx <= len(entries):
            return entries[idx - 1]
        return None

    title_hits = [e for e in entries if q in e.title.lower()]
    if len(title_hits) == 1:
        return title_hits[0]
    return None


def _relative(iso: str) -> str:
    if not iso:
        return ""
    try:
        ts = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        sec = max(0, int((datetime.now(UTC) - ts).total_seconds()))
    except Exception:
        return ""
    if sec < 60:
        return "just now"
    if sec < 3600:
        return f"{sec // 60}m ago"
    if sec < 86400:
        return f"{sec // 3600}h ago"
    return f"{sec // 86400}d ago"


def format_session_list(
    entries: list[SessionEntry],
    *,
    current_thread_id: str | None = None,
) -> str:
    """Plain-text list safe for Telegram / Discord / Slack / TUI."""
    if not entries:
        return (
            "No seasons yet.\n"
            "Send a message or `/session new` to start one. "
            "The same list appears in the Web chat sidebar."
        )
    lines = [
        "Your seasons — pick any of these from Web, Telegram, Discord, or Slack.",
        "",
    ]
    for i, e in enumerate(entries, start=1):
        mark = " ← here" if current_thread_id and e.thread_id == current_thread_id else ""
        when = _relative(e.updated_at)
        meta = f"{e.platform} · {e.message_count} msgs"
        if when:
            meta += f" · {when}"
        # Avoid [id] / [name] — Rich markup and some chat clients eat those.
        lines.append(f"{i}. #{e.short_id}  {e.title} ({meta}){mark}")
    lines.extend(
        [
            "",
            "/session #short_id — continue that season here (stable id)",
            "/session 2 — list number (numbers move as you chat — prefer #id)",
            "/session new <name> — start a fresh season",
            "Web: open /chat?s=<id> or pick it in the sidebar.",
        ]
    )
    return "\n".join(lines)


def _ensure_web_row(*, session_id: str, thread_id: str, title: str, platform: str) -> None:
    try:
        from kazma_ui.session_manager import ChatSession, get_session_manager

        store = get_session_manager()
        sess = store.get(session_id) or store.get_by_thread_id(thread_id)
        if sess is None:
            sess = ChatSession(
                session_id=session_id,
                thread_id=thread_id,
                title=title,
            )
            store.put(sess)
        else:
            if not sess.thread_id:
                sess.thread_id = thread_id
            if title and (not sess.title or sess.title.startswith("Linked ")):
                sess.title = title
            store.put(sess)
    except Exception:
        logger.debug("[sessions] ensure web row failed", exc_info=True)
    stamp_last_platform(thread_id, platform)


async def bind_sender_to_thread(
    sender_id: str,
    thread_id: str,
    *,
    platform: str,
    delivery_ctx: dict[str, Any] | None = None,
    session_store: Any = None,
) -> SessionEntry | None:
    """Point this mouth at *thread_id* and move delivery here (take-over).

    Updates ConfigStore ``active_thread.{sender}``, merges current platform
    context into SessionStore (so replies go to this chat), and stamps
    last-mouth. Does not put chat_id into graph state.
    """
    if not sender_id or not thread_id:
        return None
    # Settings writes: off the event loop (AGENTS §35).
    await asyncio.to_thread(remember_sender_thread, sender_id, thread_id)
    # First binder becomes the owner of previously-unowned threads (web /
    # legacy); setdefault semantics — an existing owner is never replaced,
    # so a take-over cannot transfer ownership (audit H-3).
    await asyncio.to_thread(record_thread_owner, thread_id, sender_id)

    if session_store is not None and delivery_ctx is not None:
        try:
            existing = dict(await session_store.get(thread_id) or {})
            # Keep prior keys; overwrite delivery fields from this inbound.
            merged = {**existing, **dict(delivery_ctx)}
            merged["thread_id"] = thread_id
            merged.setdefault("sender_id", sender_id)
            await session_store.put(thread_id, merged)
        except Exception:
            logger.warning("[sessions] SessionStore take-over merge failed", exc_info=True)

    # A settings write and the whole chat list: off the loop (audit
    # 2026-10-26 INF-08).
    await asyncio.to_thread(stamp_last_platform, thread_id, platform)

    entry = await asyncio.to_thread(resolve_session, thread_id, include_archived=True)
    if entry is not None:
        return entry
    title = (delivery_ctx or {}).get("username") or thread_id[:8]
    await asyncio.to_thread(
        _ensure_web_row,
        session_id=thread_id,
        thread_id=thread_id,
        title=str(title),
        platform=platform,
    )
    return SessionEntry(
        session_id=thread_id,
        thread_id=thread_id,
        title=str(title),
        platform=platform,
        origin=infer_origin(thread_id),
        message_count=0,
        updated_at=datetime.now(UTC).isoformat(),
    )


def create_named_session(
    *,
    platform: str,
    sender_id: str = "",
    title: str = "",
) -> SessionEntry:
    """Mint a new season and register it in the directory."""
    plat = (platform or "web").strip().lower() or "web"
    if plat == "web":
        sid = str(uuid.uuid4())
    else:
        safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", sender_id or "user")[:40]
        sid = f"gw-{plat}-{safe}-{uuid.uuid4().hex[:8]}"
    nice = (title or "").strip()[:120]
    if not nice:
        nice = f"{plat.capitalize()} session"
    if sender_id:
        record_thread_owner(sid, sender_id)
    _ensure_web_row(session_id=sid, thread_id=sid, title=nice, platform=plat)
    return SessionEntry(
        session_id=sid,
        thread_id=sid,
        title=nice,
        platform=plat,
        origin=plat,
        message_count=0,
        updated_at=datetime.now(UTC).isoformat(),
    )
