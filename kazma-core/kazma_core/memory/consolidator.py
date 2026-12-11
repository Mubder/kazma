"""V2 post-turn memory dispatch.

This module used to host the legacy V1 consolidator pipeline (heuristic +
LLM fact/triple extraction written into the old V1 storage layer and the
SQLite property graph). The V1 storage modules it depended on (the legacy
memory adapter, the knowledge graph, and the old auto-store / async
adapter modules) have been removed, and V2 is now the always-on write
path, so the legacy functions were deleted.

What remains is the V2 post-turn entry point and its helpers:

- :func:`remember_turn` — THE hand-over of a finished turn to long-term
  memory, called once per turn by ``kazma_ui.turn_runtime.close_turn`` (the
  closer every transport runs). It calls :func:`_schedule_post_turn_memory`,
  which spawns a dedicated OS thread for the V2 mirror + sync heuristic
  belief extraction and enqueues a deferred ``micro_consolidation`` task.
- :func:`extract_turn_texts` — the last question and ITS answer.
- :func:`user_turn_index` — which turn of the conversation that is.
- :func:`_mirror_turn_to_v2` / :func:`_v2_extract_sync` — V2 helpers.
- :func:`reset_turn_counter`, :func:`_bump_turn`, :func:`_cons_block`,
  :func:`_min_chars` — config/turn-counter helpers.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from typing import Any

from kazma_core.config_store import apply_sqlite_pragmas
from kazma_core.spaces.scope import space_named_or_bound, space_of_record

__all__ = [
    "reset_turn_counter",
    "remember_turn",
    "promote_working_memory",
    "extract_turn_texts",
    "get_post_turn_metrics",
    "message_text",
    "user_turn_index",
]

logger = logging.getLogger(__name__)

# Process-local turn counter for every_n_turns cost control
_turn_lock = threading.Lock()
_turn_counter = 0

# Bounded concurrency for V2 post-turn extraction. Previously every finalized
# turn spawned a fresh OS thread with no cap, so sustained multi-user load
# spawned hundreds of concurrent daemon threads — each opening 2 fresh SQLite
# connections — causing a thread/connection storm that hit "database is
# locked" and silently dropped beliefs (audit finding).
_V2_EXTRACT_CONCURRENCY = 4
_v2_extract_sem = threading.Semaphore(_V2_EXTRACT_CONCURRENCY)

# Phase A observability — process-local counters for Dashboard / health
_metrics_lock = threading.Lock()
_post_turn_metrics: dict[str, Any] = {
    "ok": 0,
    "mirror_fail": 0,
    "extract_fail": 0,
    "enqueue_fail": 0,
    "thread_fail": 0,
    "deferred": 0,  # turns sent to the durable queue (pool full / no thread / a failed write)
    # LLM deep passes the model could not run (provider down): retried by the
    # queue with backoff (Memory audit M12) -- never a heuristic-only "done".
    "deep_pass_failed": 0,
    "last_ok_at": None,
    "last_error": None,
    "last_error_at": None,
}


def get_post_turn_metrics() -> dict[str, Any]:
    """Snapshot of post-turn pipeline counters (for health/dashboard)."""
    with _metrics_lock:
        return dict(_post_turn_metrics)


def _metric_ok() -> None:
    import time

    with _metrics_lock:
        _post_turn_metrics["ok"] += 1
        _post_turn_metrics["last_ok_at"] = time.time()


def _metric_fail(kind: str, exc: BaseException | None = None) -> None:
    import time

    with _metrics_lock:
        key = f"{kind}_fail" if not kind.endswith("_fail") else kind
        if key in _post_turn_metrics:
            _post_turn_metrics[key] = int(_post_turn_metrics.get(key) or 0) + 1
        if exc is not None:
            _post_turn_metrics["last_error"] = f"{type(exc).__name__}: {exc}"[:400]
            _post_turn_metrics["last_error_at"] = time.time()


def note_deep_pass_failed(reason: str) -> None:
    """Count one LLM deep pass the model could not run (health shows it)."""
    with _metrics_lock:
        _post_turn_metrics["deep_pass_failed"] = int(_post_turn_metrics.get("deep_pass_failed") or 0) + 1
        _post_turn_metrics["last_error"] = f"deep pass: {reason}"[:400]
        _post_turn_metrics["last_error_at"] = time.time()


def reset_turn_counter() -> None:
    """Test helper: reset every_n_turns counter."""
    global _turn_counter
    with _turn_lock:
        _turn_counter = 0


def _bump_turn() -> int:
    global _turn_counter
    with _turn_lock:
        _turn_counter += 1
        return _turn_counter


def _cons_block(cfg: dict[str, Any]) -> dict[str, Any]:
    block = cfg.get("consolidation")
    return dict(block) if isinstance(block, dict) else {}


def _min_chars(cfg: dict[str, Any]) -> int:
    block = _cons_block(cfg)
    try:
        return max(12, int(block.get("min_user_chars", cfg.get("consolidation_min_chars", 24))))
    except (TypeError, ValueError):
        return 24


def _message(m: Any) -> dict[str, Any]:
    if isinstance(m, dict):
        return m
    from kazma_core.memory.chat_history import normalize_message

    return normalize_message(m)


def message_text(content: Any) -> str:
    """A message's text, stripped: the string, or a multimodal message's text
    parts joined."""
    if not isinstance(content, str):
        if isinstance(content, list):
            parts = [
                p.get("text", "")
                for p in content
                if isinstance(p, dict) and p.get("type") in (None, "text")
            ]
            content = " ".join(p for p in parts if p)
        else:
            content = ""
    return str(content or "").strip()


def extract_turn_texts(messages: list[dict[str, Any]]) -> tuple[str, str]:
    """The last question in *messages* and its answer: the last non-empty
    assistant message AFTER that question (empty when the turn produced none).

    Until 2026-09-26 the scan went on past the question, so a turn that
    produced no answer was stored with the previous turn's answer. Rows made
    that way are still reproduced by ``memory.rehydrate`` (its own copy of
    the old rule). Messages may be dicts or LangChain messages.
    """
    from kazma_core.agent.steer import is_steer_row, steer_row_words

    user = ""
    assistant = ""
    steers: list[str] = []
    for m in reversed(messages or []):
        m = _message(m)
        role = m.get("role")
        content = message_text(m.get("content"))
        if not content:
            continue
        if role == "user":
            if is_steer_row(m):
                # Added mid-turn (the graph's note, or the web's stored
                # "/steer" row): the turn's question is the one it steers,
                # and the steer's own words go with it (never its framing).
                steers.insert(0, steer_row_words(m))
                continue
            user = content
            break
        if role == "assistant" and not assistant:
            assistant = content
    if steers:
        user = (chr(10) * 2).join(part for part in (user, *steers) if part)
    return user, assistant


def user_turn_index(messages: list[Any]) -> int:
    """Which turn of the conversation *messages* ends on: its user messages,
    counted. ``respond_node`` stamps it on ``_post_turn_memory`` and
    :func:`remember_turn` recomputes it from the closing state -- one helper,
    so the two always count alike. As the episode's ``turn_number`` it keeps
    a question asked twice in one thread two memories (the iteration count
    used before made the second one's id collide with the first)."""
    return sum(1 for m in messages or [] if _message(m).get("role") == "user")


#: Turns already handed to memory in this process: close_turn runs after every
#: settlement of a turn (complete, disconnect, a late resume), and a turn is
#: remembered once.
_remembered: OrderedDict[tuple[str, int, str], None] = OrderedDict()
_remembered_lock = threading.Lock()
_REMEMBERED_MAX = 4096


def remember_turn(values: dict[str, Any] | None, *, thread_id: str = "") -> bool:
    """Hand a finished turn to long-term memory. True when it was scheduled.

    *values* is the graph's terminal state (``snapshot.values``); the caller
    has checked the run is finished, not paused. ``respond_node`` marks the
    turn it finalized with ``_post_turn_memory``; a record whose turn index
    is not the state's current one belongs to an earlier turn (this one
    ended some other way) and is ignored. Never raises.

    Called by ``kazma_ui.turn_runtime.close_turn`` alone. Until 2026-09-26
    the gateway handler was the only caller, so no web chat turn reached
    memory from 2026-08-08 (877 turns); tests/test_memory_every_turn.py holds
    the single call site.
    """
    values = values if isinstance(values, dict) else {}
    post = values.get("_post_turn_memory")
    if not isinstance(post, dict):
        return False
    messages = list(values.get("messages") or [])
    turn = user_turn_index(messages)
    try:
        if int(post.get("turn") or 0) != turn:
            return False
    except (TypeError, ValueError):
        return False
    session = str(post.get("session_id") or thread_id or "")
    question, _answer = extract_turn_texts(messages)
    # Which turn it is (2026-12): the id its user message was given when it
    # was accepted; "" for a checkpoint from before ids.
    turn_uid = str(post.get("turn_uid") or "")
    key = (session, turn, turn_uid or question[:512])
    with _remembered_lock:
        if key in _remembered:
            return False
        _remembered[key] = None
        while len(_remembered) > _REMEMBERED_MAX:
            _remembered.popitem(last=False)
    from kazma_core.memory.outside_source import turn_sources

    _schedule_post_turn_memory(
        messages,
        session_id=session or None,
        turn=turn,
        tenant_id=space_of_record(post.get("tenant_id")),
        # Who asked (Spaces S1-11): in a shared space "I" is that member.
        said_by=str(post.get("said_by") or "") or None,
        # What the turn read from outside, by route (the memory poisoning
        # fix): stamped on its episode, so its facts and its recall know.
        outside=turn_sources(messages, values.get("outside_text")),
        turn_uid=turn_uid,
    )
    return True


def _schedule_post_turn_memory(
    messages: list[dict[str, Any]],
    *,
    session_id: str | None = None,
    turn: int | None = None,
    tenant_id: str | None = None,
    said_by: str | None = None,
    outside: list[str] | None = None,
    turn_uid: str = "",
) -> None:
    """Run the V2 post-turn memory pipeline in a dedicated thread.

    Two things happen for each finalized turn:

    1. The turn is mirrored into the V2 schema via the dual-write bridge
       (:func:`_mirror_turn_to_v2`) so recall can find it.
    2. Sync heuristic belief extraction runs (:func:`_v2_extract_sync`)
       to catch name/location/preference/favorite patterns instantly.

    A ``micro_consolidation`` task is also enqueued so the LLM deep-pass
    can run later on the worker's own event loop (where the httpx client
    is valid). Provenance (``session_id`` / ``turn``) is nullable —
    populated when available so V2 beliefs/episodes carry source traces.

    Args:
        messages: The finalized conversation messages for this turn.
        session_id: The active conversation/session identifier (e.g. the
            LangGraph thread_id). None when unavailable — the V2 mirror
            writes NULL provenance, never fails.
        turn: The turn number within the session. None when unavailable.
    """
    tenant_id = space_named_or_bound(tenant_id)
    import asyncio

    # Confirm we're inside a running loop — the legacy path and the V2
    # thread both assume one exists. We don't actually use the loop here
    # anymore (V2 runs in a plain OS thread), but we preserve the
    # no-loop-early-return contract callers rely on.
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    # When the turn happened: its episode and every fact it states carry this
    # time, however long the pool or the queue takes to get to it (W1).
    at = time.time()

    # V2 path runs in a DEDICATED OS thread (not the loop's executor) so
    # blocking sync calls cannot starve or gate V2 writes. A plain Thread
    # is fully decoupled from the asyncio loop and runs even if the loop
    # freezes. Concurrency is bounded by _v2_extract_sem (audit: previously
    # unbounded → thread/connection storm).
    def _run_v2_bounded() -> None:
        done = False
        try:
            done = _run_turn_memory(messages, session_id=session_id, turn=turn, tenant_id=tenant_id, at=at,
                                    said_by=said_by, outside=outside, turn_uid=turn_uid)
        finally:
            _v2_extract_sem.release()
            if not done:
                # A failed write is retried by the durable queue, with backoff
                # (Memory audit M12) -- it used to wait for turn reconcile, and
                # the turn's facts were never extracted.
                _defer_turn_memory(messages, session_id=session_id, turn=turn, tenant_id=tenant_id,
                                   why="the memory write failed", at=at, said_by=said_by, outside=outside,
                                   turn_uid=turn_uid)

    # A full pool, or a thread that will not start, sends the turn to the
    # durable queue: the memory worker runs the same pipeline later, with
    # retries. It used to skip the turn for good -- its facts were never
    # extracted, and only turn reconcile brought the episode back (Stage 2, W2).
    if not _v2_extract_sem.acquire(blocking=False):
        _defer_turn_memory(messages, session_id=session_id, turn=turn, tenant_id=tenant_id,
                           why="extraction pool full", said_by=said_by, outside=outside, turn_uid=turn_uid)
        return
    try:
        t = threading.Thread(target=_run_v2_bounded, daemon=True, name="kazma-v2-extract")
        t.start()
    except Exception as exc:
        _v2_extract_sem.release()  # thread never started — free the slot
        logger.warning("[post_turn] could not start V2 thread: %s", exc, exc_info=True)
        _metric_fail("thread", exc)
        _defer_turn_memory(messages, session_id=session_id, turn=turn, tenant_id=tenant_id,
                           why="no thread", said_by=said_by, outside=outside, turn_uid=turn_uid)


def _defer_turn_memory(
    messages: list[dict[str, Any]],
    *,
    session_id: str | None,
    turn: int | None,
    tenant_id: str,
    why: str,
    at: float | None = None,
    said_by: str | None = None,
    outside: list[str] | None = None,
    turn_uid: str = "",
) -> None:
    """Hand one turn to the durable queue (``post_turn_memory``)."""
    from kazma_core.memory.limits import episode_text
    from kazma_core.memory.task_queue import enqueue_task

    user_text, assistant_text = extract_turn_texts(messages)
    if not user_text:
        return
    task_id = enqueue_task(
        "post_turn_memory",
        {
            # The whole turn, as the episode keeps it (memory/limits.py): it
            # carried 16,000 characters of each side until 2026-11-19.
            "user_text": episode_text(user_text, field="question"),
            "assistant_text": episode_text(assistant_text, field="answer"),
            "session_id": session_id,
            "turn": turn,
            "tenant_id": tenant_id,
            "at": time.time() if at is None else float(at),
            "said_by": said_by,
            # The turn's outside sources: the queue keeps only its two texts.
            "outside": list(outside or []),
            # The turn's id (2026-12): absent in a task queued before.
            "turn_uid": str(turn_uid or ""),
        },
    )
    if task_id:
        logger.info("[post_turn] %s -- turn %s of %s goes to the memory queue", why, turn, session_id)
        with _metrics_lock:
            _post_turn_metrics["deferred"] = int(_post_turn_metrics.get("deferred") or 0) + 1
    else:
        logger.warning(
            "[post_turn] %s and the memory queue refused turn %s of %s: its facts are not "
            "extracted (turn reconcile restores the episode)", why, turn, session_id,
        )
        _metric_fail("enqueue")


def run_deferred_turn_memory(payload: dict[str, Any]) -> bool:
    """The ``post_turn_memory`` queue task: one deferred turn, in a thread."""
    user_text = str(payload.get("user_text") or "")
    if not user_text:
        return True  # nothing to remember; not a failure to retry
    messages = [{"role": "user", "content": user_text}]
    if payload.get("assistant_text"):
        messages.append({"role": "assistant", "content": str(payload["assistant_text"])})
    turn = payload.get("turn")
    at = payload.get("at")  # absent in tasks queued before 2026-09-27
    return _run_turn_memory(
        messages,
        session_id=payload.get("session_id"),
        turn=int(turn) if turn is not None else None,
        tenant_id=space_of_record(payload.get("tenant_id")),
        at=float(at) if at is not None else None,
        # Absent in a task queued before Spaces S1-11: no speaker, so in a
        # shared space the turn is remembered and no first-person fact filed.
        said_by=str(payload.get("said_by") or "") or None,
        outside=[str(k) for k in (payload.get("outside") or []) if str(k)],
        turn_uid=str(payload.get("turn_uid") or ""),
    )


def _run_turn_memory(
    messages: list[dict[str, Any]],
    *,
    session_id: str | None,
    turn: int | None,
    tenant_id: str | None = None,
    at: float | None = None,
    said_by: str | None = None,
    outside: list[str] | None = None,
    turn_uid: str = "",
) -> bool:
    """Synchronous V2 mirror + heuristic belief extraction for one turn.

    *outside*: the kinds of outside text the turn read
    (``outside_source.turn_sources``), stamped on its episode. *turn_uid*:
    the turn's id (``agent/turn_identity.py``), on its episode and facts.

    *at* is when the turn happened (default: now). The episode is stamped
    with it and the facts are stated at it, so a turn run late -- from the
    queue after a full pool or a restart -- never overwrites what a later
    turn said (W1). The LLM deep pass uses the episode's time too.

    Runs in the post-turn thread, or in the memory worker's thread for a
    deferred turn. Deliberately SYNC and httpx-free: it never touches the
    loop-bound httpx client, so it cannot raise ``RuntimeError: ... bound to
    a different event loop`` (the bug that poisoned the LLM connection pool
    and caused V2 amnesia).

    Two-stage extraction:
      1. HERE: heuristic extraction + mutate_belief. Catches
         name/location/preference/favorite patterns instantly.
      2. DEFERRED (queue, worker loop): a ``micro_consolidation`` task runs
         the LLM extraction on the worker's own event loop where the httpx
         client is valid, so complex/nuanced beliefs that the heuristic
         misses still get extracted -- just not synchronously.

    Returns False when the episode or the facts could not be written (a
    deferred turn is then retried by the queue).
    """
    tenant_id = space_named_or_bound(tenant_id)
    ok = True
    at = time.time() if at is None else float(at)
    # ── A chat the user keeps out of memory (plan U1) ─────────────
    # No episode (the writer would refuse it anyway) and no facts: the
    # heuristic pass below would otherwise still read the turn.
    if session_id:
        from kazma_core.memory.forget import chat_remembered

        if not chat_remembered(session_id, tenant_id=tenant_id):
            return True
    # ── Phase C: promote prior working → episodic for this session ─
    try:
        promote_working_memory(session_id, tenant_id=tenant_id)
    except Exception:
        logger.debug("[post_turn] working→episodic promote failed", exc_info=True)
    # ── V2 dual-write mirror ─────────────────────────────────────
    written: str | None = None
    try:
        written = _mirror_turn_to_v2(messages, session_id=session_id, turn=turn, tenant_id=tenant_id,
                                     created_at=at, said_by=said_by, outside=outside, turn_uid=turn_uid)
    except Exception as exc:
        logger.warning("[post_turn] V2 mirror failed: %s", exc, exc_info=True)
        _metric_fail("mirror", exc)
        ok = False
    # ── Stage 1: sync heuristic extraction ───────────────────────
    try:
        _v2_extract_sync(messages, session_id=session_id, turn=turn, tenant_id=tenant_id, now=at,
                         said_by=said_by, outside=outside, turn_uid=turn_uid)
    except Exception as exc:
        logger.warning("[post_turn] V2 heuristic extraction failed: %s", exc, exc_info=True)
        _metric_fail("extract", exc)
        ok = False
    # ── Stage 2: enqueue LLM deep-pass on the worker loop ─────────
    # The micro_consolidation handler runs on the durable worker's event
    # loop (where httpx is valid), so it can safely call the LLM. It is
    # pointed at the episode the mirror wrote: the id the WRITER chose. A
    # turn of another space may be stored under either form of its id
    # (``dual_write.episode_ids``), so an id recomputed here could name a
    # missing row, or another tenant's (Spaces S1-09 review). No episode
    # written (a refusal, a failure, a slash command): no deep pass; a
    # failed turn is retried whole by the queue.
    try:
        from kazma_core.memory.belief_extractor import is_filler_turn

        user_text, _ = extract_turn_texts(messages)
        # Small talk queues no deep pass: it is one model call, and a reply
        # like "go ahead" or "نعم" holds nothing for it to find (the review
        # of the memory framework audit's F8).
        if written and not is_filler_turn(user_text or ""):
            from kazma_core.memory.task_queue import enqueue_task

            if enqueue_task(
                "micro_consolidation",
                # The handler reads the tenant from the episode ROW
                # (authoritative), and runs bound to it (task_queue._task_space),
                # as the person the turn was for (Spaces S2-07 second review).
                {"episode_id": written, **({"asker": said_by} if said_by else {})},
                space=tenant_id,  # the memory lane takes turns by space (Spaces S4-04, N37)
            ) is None:
                logger.warning("[post_turn] the deep pass of %s was not queued", written)
                _metric_fail("enqueue", RuntimeError("queue refused"))
    except Exception as exc:
        logger.warning(
            "[post_turn] could not enqueue micro_consolidation: %s",
            exc,
            exc_info=True,
        )
        _metric_fail("enqueue", exc)
    else:
        if ok:
            _metric_ok()
    return ok


def promote_working_memory(session_id: str | None, *, tenant_id: str | None = None) -> int:
    """A session's working-tier episodes become episodic. Returns rows moved.

    The working tier is a live session's buffer of its latest turn: each new
    turn promotes the previous one before it is written, and ending a
    conversation (``/new``) promotes the last. Nothing is deleted -- ``/new``
    used to DELETE the working turn, so the last thing said before a new
    conversation was gone from memory until turn reconcile re-added it
    (Stage 2, W3). ``tenant_id=None`` matches the session under any tenant
    (a thread id names one conversation whatever the tenant mode).
    """
    if not session_id:
        return 0
    import sqlite3

    from kazma_core.memory.schema_v2 import ensure_primary_schema
    from kazma_core.memory.state_backend import remirror_episodes
    from kazma_core.paths import primary_memory_db

    conn = sqlite3.connect(primary_memory_db(), check_same_thread=False)
    apply_sqlite_pragmas(conn)
    try:
        ensure_primary_schema(conn)
        where = "session_id = ? AND tier = 'working'"
        params: list[Any] = [session_id]
        if tenant_id is not None:
            where += " AND tenant_id = ?"
            params.append(tenant_id)
        ids = [str(r[0]) for r in conn.execute(f"SELECT id FROM episodes WHERE {where}", params)]
        if not ids:
            return 0
        marks = ",".join("?" for _ in ids)
        conn.execute(f"UPDATE episodes SET tier = 'episodic' WHERE id IN ({marks}) AND tier = 'working'", ids)
        conn.commit()
        # The mirror learns the move too: until 2026-09-27 it did not, and 116
        # promoted turns stayed "working" in the live Postgres mirror.
        remirror_episodes(conn, ids)
        return len(ids)
    finally:
        conn.close()


def _mirror_turn_to_v2(
    messages: list[dict[str, Any]],
    *,
    session_id: str | None,
    turn: int | None,
    tenant_id: str | None = None,
    created_at: float | None = None,
    said_by: str | None = None,
    outside: list[str] | None = None,
    turn_uid: str = "",
) -> str | None:
    """Best-effort mirror of the just-finished turn into the V2 schema.

    Extracts the last user/assistant pair and writes a V2 episode (working
    tier by default; explicit-remember → recall). Returns the id the episode
    is stored under (the writer's choice), or None when nothing was written.
    """
    tenant_id = space_named_or_bound(tenant_id)
    from kazma_core.memory.dual_write import EpisodeWriteFailed, write_episode

    user_text, assistant_text = extract_turn_texts(messages)
    if not (user_text or assistant_text):
        return None
    # Skip slash commands and trivial turns
    u = (user_text or "").strip()
    if not u or u.startswith("/"):
        return None
    from kazma_core.memory.forget import TURN_UID
    from kazma_core.memory.speakers import episode_metadata

    status, eid = write_episode(
        session_id=session_id or "unknown",
        turn_number=int(turn) if turn is not None else 0,
        user_text=user_text,
        assistant_text=assistant_text,
        tenant_id=tenant_id,
        created_at=created_at,
        # The turn's id names it to the ledger and every later pass.
        metadata={**_stamped(episode_metadata(tenant_id, said_by), outside), **({TURN_UID: turn_uid} if turn_uid else {})},
        asked=None if turn_uid else _times_asked(messages, user_text),
    )
    if status == "failed":
        # Not remembered: the caller counts it and the queue retries the turn
        # (Memory audit M12 -- the None was ignored and the turn counted "ok").
        raise EpisodeWriteFailed(f"episode of turn {turn} of {session_id} was not written")
    return eid if status == "written" else None


def _times_asked(messages: list[Any], question: str | None) -> int:
    """How many times the conversation *messages* asked *question* (by
    ``forget.question_sha``): the ledger refuses a question it holds while
    memory already holds that many of it (``forget.refuses_write``), so a
    question asked again after the first was forgotten is remembered. A
    trimmed state counts fewer, and refuses more."""
    from kazma_core.memory.forget import question_shas

    want = set(question_shas(question))
    return max(1, sum(1 for m in messages or [] if _message(m).get("role") == "user"
                      and want.intersection(question_shas(message_text(_message(m).get("content"))))))


def _stamped(metadata: dict[str, Any] | None, outside: list[str] | None) -> dict[str, Any]:
    """*metadata* with the turn's outside sources (``outside_source.STAMP_KEY``)."""
    from kazma_core.memory.outside_source import STAMP_KEY

    meta = dict(metadata or {})
    if outside:
        meta[STAMP_KEY] = sorted({str(k) for k in outside if str(k)})
    return meta


def _v2_extract_sync(
    messages: list[dict[str, Any]],
    *,
    session_id: str | None,
    turn: int | None,
    tenant_id: str,
    now: float | None = None,
    said_by: str | None = None,
    outside: list[str] | None = None,
    turn_uid: str = "",
) -> None:
    """SYNC heuristic belief extraction (runs in the V2 thread).

    *now* is when the turn's facts were stated (see mutate_belief).

    Uses :func:`extract_and_apply_beliefs_sync` which is heuristic-only —
    NO LLM call, NO httpx client, so it is safe to run from a worker
    thread without risking the ``bound to a different event loop``
    RuntimeError that poisoned the connection pool.

    The LLM deep-pass is deferred to the ``micro_consolidation`` queue
    task (enqueued by the caller), which runs on the worker's own event
    loop where the httpx client is valid.
    """
    import sqlite3

    from kazma_core.memory.belief_extractor import extract_and_apply_beliefs_sync
    from kazma_core.memory.config import read_memory_cfg
    from kazma_core.memory.schema_v2 import ensure_ops_schema, ensure_primary_schema
    from kazma_core.paths import memory_ops_db, primary_memory_db

    user_text, assistant_text = extract_turn_texts(messages)
    if not user_text or user_text.strip().startswith("/"):
        return
    cfg = read_memory_cfg()
    primary_conn = None
    ops_conn = None
    try:
        # isolation_level=None = autocommit mode, so Python's sqlite3 does
        # NOT open implicit transactions (which would hold a stale WAL
        # snapshot and miss concurrent supersede commits from other threads).
        # mutate_belief controls transactions explicitly via BEGIN IMMEDIATE.
        primary_conn = sqlite3.connect(
            primary_memory_db(), check_same_thread=False, isolation_level=None
        )
        primary_conn.row_factory = sqlite3.Row
        apply_sqlite_pragmas(primary_conn)
        ensure_primary_schema(primary_conn)
        # The user's decision first (§15 I): a turn the forget ledger keeps
        # out leaves no facts either. Only the episode writer asked it, so
        # "Please forget that I live in Paris" -- forgotten, and its own turn
        # kept out -- was read by this pass as a statement and stored
        # "lives_in Paris" at user trust (audit 2026-10-26 AUD-010).
        if session_id:
            from kazma_core.memory.forget import refuses_write

            if refuses_write(
                primary_conn, tenant_id=tenant_id, session_id=session_id,
                turn_number=int(turn or 0), user_text=user_text, asked=_times_asked(messages, user_text),
                turn_uid=turn_uid,
            ):
                logger.info("[post_turn] no facts from %s turn %s: kept out of memory",
                            session_id, turn)
                return
        ops_conn = sqlite3.connect(
            memory_ops_db(), check_same_thread=False, isolation_level=None
        )
        apply_sqlite_pragmas(ops_conn)
        ensure_ops_schema(ops_conn)
        stats = extract_and_apply_beliefs_sync(
            primary_conn,
            ops_conn,
            user_text,
            assistant_text,
            session_id=session_id,
            turn=turn,
            tenant_id=tenant_id,
            cfg=cfg,
            now=now,
            said_by=said_by,
            outside=outside,
            turn_uid=turn_uid,
        )
        if stats.get("applied"):
            logger.info(
                "[post_turn] V2 beliefs extracted (heuristic): source=%s applied=%d rejected=%d filler=%s",
                stats.get("source"),
                stats.get("applied", 0),
                stats.get("rejected", 0),
                stats.get("skipped_filler", False),
            )
    finally:
        for conn in (primary_conn, ops_conn):
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
