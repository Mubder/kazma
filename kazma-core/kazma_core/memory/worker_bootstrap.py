"""Registration of V2 memory task-queue handlers + boot wiring.

Registers handlers for the three task types on the durable queue and
provides :func:`start_memory_worker` to be called at app boot. The
handlers wrap the existing V2 modules so the queue drains real work:

  - ``macro_sleep``     → :func:`run_macro_sleep` (decay, demote, archive)
  - ``entity_merge``    → resolve a pending high-stakes merge candidate
  - ``micro_consolidation`` → re-extract beliefs from a stored episode

All handlers return ``True`` on success, ``False`` on failure (the queue
then retries up to ``max_attempts``).
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import sqlite3
import sys
import time
from collections.abc import Callable
from typing import Any

from kazma_core.background import spawn_background
from kazma_core.memory.task_queue import failed_because
from kazma_core.spaces.scope import space_of_record

logger = logging.getLogger(__name__)

__all__ = [
    "register_v2_handlers",
    "start_memory_worker",
    "register_backup_export_handlers",
    "background_schedulers_enabled",
]

_registered = False
# Separate guard so backup/export handlers can be registered independently
# of the core V2 handlers (e.g. by tests) without re-churning either set.
_backup_export_registered = False

# The background scheduler loops this module started (macro_sleep / backup /
# commitment-gc / reconsolidation ...). Each is a ``spawn_background`` task
# (2026-12: retained, named, cancelled by the stop's drain); this set is
# what the cadence test reads to find the one a starter started.
_scheduler_tasks: set = set()


def background_schedulers_enabled() -> bool:
    """False under pytest — the cadences below must not outlive their test.

    Every scheduler started by :func:`start_memory_worker` is a long-cadence
    loop (15 min to weekly) that reads process-wide stores from a thread the
    test that booted it does not know about. A test suite is exactly the
    environment those loops are unsafe in: the per-test fixtures tear the
    stores down underneath them, and no cadence measured in hours has anything
    to do in a run measured in minutes.

    This is one switch for all eight, not a patch over the one that was caught.
    The one that was caught was the session purge: it sleeps 120s after boot
    and then reads the ConfigStore on a pool thread, which on 2026-09-20 hit
    ``ConfigStore.close()`` from the per-test fixture and crashed the
    interpreter (a Windows access violation at 19% of a full run — see that
    method's docstring). The store is now safe to close under a reader, so
    this gate is the second of two independent fixes, not the only one: the
    same shape via any other scheduler would have crashed the same way.

    Set ``KAZMA_TEST_BACKGROUND_SCHEDULERS=1`` to start them anyway, for a
    test that genuinely wants to observe a cadence.
    """
    if os.environ.get("KAZMA_TEST_BACKGROUND_SCHEDULERS") == "1":
        return True
    return not ("pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"))


def _offload(fn: Callable[[dict[str, Any]], bool]) -> Callable[[dict[str, Any]], Any]:
    """Adapt a blocking handler into a coroutine that runs in a worker thread.

    Audit F-06: these handlers run long SQLite sweeps (macro sleep, entity
    reconciliation, global reconsolidation) with no await point, so awaiting
    them directly pinned the event loop that also serves every SSE and
    WebSocket stream.
    """

    @functools.wraps(fn)
    async def _wrapped(payload: dict[str, Any]) -> bool:
        return await asyncio.to_thread(fn, payload)

    return _wrapped


# The public handler names stay coroutines — the queue awaits them, and so do
# the tests that exercise a handler directly. Each delegates its blocking
# SQLite work to a worker thread (audit F-06); the `_sync` bodies below hold
# the actual logic and may be called directly from a thread context.
_handle_macro_sleep = _offload(lambda payload: _handle_macro_sleep_sync(payload))
_handle_entity_merge = _offload(lambda payload: _handle_entity_merge_sync(payload))
_handle_global_reconsolidation = _offload(
    lambda payload: _handle_global_reconsolidation_sync(payload)
)


def _handle_post_turn_memory_sync(payload: dict[str, Any]) -> bool:
    from kazma_core.memory.consolidator import run_deferred_turn_memory

    return run_deferred_turn_memory(payload)


_handle_post_turn_memory = _offload(lambda payload: _handle_post_turn_memory_sync(payload))


def register_v2_handlers() -> None:
    """Register all V2 task handlers on the durable queue (idempotent)."""
    global _registered
    if _registered:
        return
    from kazma_core.memory.task_queue import register_handler

    register_handler("macro_sleep", _handle_macro_sleep)
    register_handler("entity_merge", _handle_entity_merge)
    # micro_consolidation awaits an LLM call, so it cannot be offloaded
    # wholesale: its SQLite halves (prepare, apply) run in threads inside it.
    register_handler("micro_consolidation", _handle_micro_consolidation)
    register_handler("global_reconsolidation", _handle_global_reconsolidation)
    # A turn the post-turn pool could not take (Stage 2, W2).
    register_handler("post_turn_memory", _handle_post_turn_memory)
    # Weekly topic summaries (C2): each awaits model calls, and runs its
    # SQLite work in threads itself.
    register_handler("topic_summaries", _handle_topic_summaries)
    register_handler("topic_summary_rebuild", _handle_topic_summary_rebuild)
    _registered = True
    logger.info("[memory_worker] V2 task handlers registered")


def _handle_macro_sleep_sync(payload: dict[str, Any]) -> bool:
    """Run one macro-consolidation sweep (decay + tier transitions + archive)."""
    try:
        from kazma_core.memory.config import DEFAULT_MEMORY_CFG, read_memory_cfg
        from kazma_core.memory.macro_sleep import run_macro_sleep
        from kazma_core.memory.schema_v2 import ensure_primary_schema
        from kazma_core.paths import primary_memory_db

        tenant_id = payload.get("tenant_id", "default")
        cfg = read_memory_cfg() if payload.get("live_config") else DEFAULT_MEMORY_CFG
        conn = sqlite3.connect(primary_memory_db(), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            ensure_primary_schema(conn)
            stats = run_macro_sleep(conn, cfg=cfg, tenant_id=tenant_id)
            if stats.get("sweep_error"):
                # A failed sweep stops here: the later steps commit this
                # connection, and the queue retries the whole task (audit
                # 2026-10-26 AUD-046).
                logger.warning("[memory_worker] macro_sleep failed, later steps skipped: %s", stats)
                return False
            logger.info("[memory_worker] macro_sleep done: %s", stats)
            # Ego-graph integrity sweep: anchor leaf subjects whose beliefs
            # all carry payload objects (the disconnected-"orphan" class).
            # Idempotent — anchored subjects stop qualifying.
            try:
                from kazma_core.memory.ego_anchor import anchor_orphan_leaf_concepts

                anchor_stats = anchor_orphan_leaf_concepts(
                    conn, tenant_id=tenant_id, limit=200, cfg=cfg
                )
                if anchor_stats.get("anchored"):
                    logger.info(
                        "[memory_worker] ego anchor sweep: %s", anchor_stats
                    )
            except Exception:
                logger.debug("[memory_worker] ego anchor sweep skipped", exc_info=True)
            # M-10: partial FTS desync (some rows indexed, others not) never
            # trips the schema-ensure rebuild (empty-only). Cheap COUNT +
            # rebuild closes silent recall MISSES.
            try:
                from kazma_core.memory.fts_health import fts_drift_check

                fts_stats = fts_drift_check(conn, auto_heal=True)
                if fts_stats.get("healed") or fts_stats.get("drift"):
                    logger.info("[memory_worker] FTS drift check: %s", fts_stats)
            except Exception:
                logger.debug("[memory_worker] FTS drift check skipped", exc_info=True)
            # A sweep that flagged sweep_error returned False above —
            # run_macro_sleep never raises, so returning True unconditionally
            # marked broken sweeps as done and the queue never retried them.
            return True
        finally:
            conn.close()
    except Exception:
        logger.warning("[memory_worker] macro_sleep handler failed", exc_info=True)
        return False


def _handle_entity_merge_sync(payload: dict[str, Any]) -> bool:
    """Resolve a pending entity merge (approve/reject via configured policy).

    ``entity_merges`` lives on the primary memory DB (not ops). Auto-approves
    tier1_exact always and tier2_vector above 0.85; else leaves pending.
    """
    try:
        merge_id = payload.get("merge_id")
        if not merge_id:
            return False
        from kazma_core.memory.entity_resolution import decide_entity_merge
        from kazma_core.memory.schema_v2 import ensure_primary_schema
        from kazma_core.paths import primary_memory_db

        conn = sqlite3.connect(primary_memory_db(), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            ensure_primary_schema(conn)
            # The tenant the quarantine named when it queued the merge (None:
            # an older queue row, the install's own view).
            tenant = payload.get("tenant_id") or None
            row = conn.execute(
                "SELECT * FROM entity_merges WHERE id=? AND status='pending' AND (? IS NULL OR tenant_id = ?)",
                (merge_id, tenant, tenant),
            ).fetchone()
            if not row:
                return True  # already resolved / gone
            conf = float(row["confidence"])
            tier = row["merge_tier"]
            if tier == "tier1_exact" or (tier == "tier2_vector" and conf >= 0.85):
                result = decide_entity_merge(conn, merge_id, approve=True, tenant_id=tenant)
                logger.info(
                    "[memory_worker] auto-approved merge %s (conf=%.2f ok=%s)",
                    merge_id, conf, result.get("ok"),
                )
            else:
                logger.info(
                    "[memory_worker] merge %s left pending (tier=%s conf=%.2f < 0.85)",
                    merge_id, tier, conf,
                )
            return True
        finally:
            conn.close()
    except Exception:
        logger.warning("[memory_worker] entity_merge handler failed", exc_info=True)
        return False


def _handle_global_reconsolidation_sync(payload: dict[str, Any]) -> bool:
    """Nightly/global re-consolidation (dedupe beliefs + re-embed missing).

    Huge corpora auto-partition by subject hash; remaining shards are
    enqueued as follow-up ``global_reconsolidation`` tasks.
    """
    try:
        from kazma_core.memory.global_reconsolidation import run_global_reconsolidation
        from kazma_core.memory.schema_v2 import ensure_primary_schema
        from kazma_core.paths import primary_memory_db

        tenant_id = payload.get("tenant_id", "default")
        conn = sqlite3.connect(primary_memory_db(), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            ensure_primary_schema(conn)
            stats = run_global_reconsolidation(
                conn,
                tenant_id=tenant_id,
                max_merges=int(payload.get("max_merges") or 50),
                reembed_limit=int(payload.get("reembed_limit") or 100),
                partition_index=int(payload.get("partition_index") or 0),
                partition_count=int(payload.get("partition_count") or 1),
                auto_partition=bool(payload.get("auto_partition", True)),
            )
            logger.info("[memory_worker] global_reconsolidation: %s", stats)
            # Chain next subject-hash partition for huge corpora
            if stats.get("has_more") and stats.get("next_partition_index") is not None:
                try:
                    nxt = {
                        "tenant_id": tenant_id,
                        "max_merges": int(payload.get("max_merges") or 50),
                        "reembed_limit": int(payload.get("reembed_limit") or 100),
                        "partition_index": int(stats["next_partition_index"]),
                        "partition_count": int(
                            stats.get("partition_count")
                            or payload.get("partition_count")
                            or 1
                        ),
                        # Follow-up shards must not re-expand the grid
                        "auto_partition": False,
                    }
                    _enqueue_checked("global_reconsolidation", nxt)
                    logger.info(
                        "[memory_worker] enqueued reconsolidation partition %s/%s",
                        nxt["partition_index"],
                        nxt["partition_count"],
                    )
                except Exception:
                    logger.debug(
                        "[memory_worker] reconsolidation chain enqueue failed",
                        exc_info=True,
                    )
            return True
        finally:
            conn.close()
    except Exception:
        logger.warning("[memory_worker] global_reconsolidation failed", exc_info=True)
        return False


# (Removed) ``_apply_merge`` was dead code (zero callers). It closed a
# caller-owned connection in its finally, did an unscoped cross-tenant belief
# redirect (no tenant_id filter), and hard-deleted the source entity row
# instead of soft-retiring it. The live path is
# entity_resolution.decide_entity_merge. (audit finding)


def _micro_consolidation_prepare(episode_id: str) -> dict[str, Any] | None:
    """The synchronous half: open, check schema, read the episode, cost-gate.

    Returns ``None`` when there is nothing to do (connections closed), else a
    dict holding thread-safe connections the caller must close.
    """
    from kazma_core.memory.schema_v2 import ensure_ops_schema, ensure_primary_schema
    from kazma_core.paths import memory_ops_db, primary_memory_db

    primary = sqlite3.connect(primary_memory_db(), check_same_thread=False, isolation_level=None)
    primary.row_factory = sqlite3.Row
    ops = sqlite3.connect(memory_ops_db(), check_same_thread=False, isolation_level=None)
    keep = False
    try:
        ensure_primary_schema(primary)
        ensure_ops_schema(ops)
        row = primary.execute(
            "SELECT user_text, assistant_text, session_id, turn_number, tenant_id, created_at, "
            "embedding, embedding_model_version, "
            "json_extract(metadata_json, '$.deep_pass.version') AS deep_pass, "
            "json_extract(metadata_json, '$.said_by') AS said_by, "
            "json_extract(metadata_json, '$.outside') AS outside, "
            # The turn's id (2026-12): its facts carry it, and a forget of
            # the turn takes them by it.
            "COALESCE(json_extract(metadata_json, '$.turn_uid'), '') AS turn_uid "
            "FROM episodes WHERE id=?",
            (episode_id,),
        ).fetchone()
        if not row:
            return None  # episode gone
        if int(row["deep_pass"] or 0) >= _DEEP_PASS_VERSION:
            return None  # done already: a second task for it (a retry, reconcile) does nothing
        # ── Cost-gate (memory.v2.extraction_every_n_turns /
        #   skip_llm_if_heuristic_extracted) ─────────────────────
        from kazma_core.memory.config import extraction_policy, read_memory_cfg

        cfg = read_memory_cfg()
        v2cfg = cfg.get("v2") or {}
        use_llm, every_n = extraction_policy(cfg)
        turn_n = int(row["turn_number"] or 0)
        # Skip the LLM pass entirely on turns that don't fall on the cadence
        if every_n > 1 and (turn_n % every_n) != 0:
            logger.debug(
                "[memory_worker] skip LLM extraction for %s (turn %d, every_n=%d)",
                episode_id, turn_n, every_n,
            )
            return None
        # If the sync heuristic pass already extracted beliefs and the
        # skip flag is set, don't spend another LLM call on this turn.
        if use_llm and v2cfg.get("skip_llm_if_heuristic_extracted", False):
            try:
                from kazma_core.memory.belief_extractor import extract_and_apply_beliefs_sync

                sync_stats = extract_and_apply_beliefs_sync(
                    primary, ops,
                    row["user_text"] or "", row["assistant_text"] or "",
                    session_id=row["session_id"], turn=row["turn_number"],
                    tenant_id=row["tenant_id"], now=row["created_at"], said_by=row["said_by"],
                    turn_uid=row["turn_uid"],
                )
                if sync_stats.get("applied", 0) > 0:
                    logger.debug(
                        "[memory_worker] heuristic already extracted %d belief(s) for %s — skipping LLM",
                        sync_stats["applied"], episode_id,
                    )
                    use_llm = False
            except Exception:
                logger.debug("[memory_worker] heuristic pre-pass failed; using the LLM", exc_info=True)
        # The names already in use, for the extractor to reuse (W6).
        vocabulary: list[str] = []
        entities: list[str] = []
        if use_llm:
            from kazma_core.memory.entity_resolution import entity_vocabulary
            from kazma_core.memory.predicates import predicate_vocabulary

            vocabulary = predicate_vocabulary(primary, tenant_id=space_of_record(row["tenant_id"]))
            entities = entity_vocabulary(primary, tenant_id=space_of_record(row["tenant_id"]))
        prepared = {"primary": primary, "ops": ops, "row": dict(row), "use_llm": use_llm,
                    "vocabulary": vocabulary, "entities": entities, **_turn_context(primary, row)}
        keep = True  # only now: a failure above closes both connections
        return prepared
    finally:
        if not keep:
            primary.close()
            ops.close()


def _stored_vector(row: sqlite3.Row) -> list[float] | None:
    """The turn's own meaning vector, as memory stored it, when the embedding
    model in use made it. None: not stored yet (vector repair will), or
    another model's, which no fact's vector can be compared with, or no
    vector at all (a text, a number cut short): the list is still chosen."""
    import struct

    from kazma_core.memory.embedder import get_embedding_model_name

    blob = row["embedding"]
    if not blob or (row["embedding_model_version"] or "") not in ("", get_embedding_model_name()):
        return None
    if not isinstance(blob, (bytes, bytearray, memoryview)) or len(blob) % 4:
        logger.warning("[memory_worker] the stored vector of a turn could not be read; its nearest facts are not shown")
        return None
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def _turn_context(primary: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    """The turn's day in the operator's zone, the turn before it in the
    same chat and the facts held about its people and things (``said_on``,
    ``previous``, ``held``), for the deep pass's message (framework audit F2
    step 2, F4's second layer). A forgotten turn is never the one before:
    its text is gone, and its chat's next remembered turn is taken.

    The space is the episode's own (``tenant_id``, NOT NULL): the deep pass
    is a row-named task, bound to its row's space (``task_queue.ROW_NAMED_TASKS``)."""
    from kazma_core.memory.belief_extractor import _turn_zone, said_on_iso
    from kazma_core.memory.held_facts import held_facts

    space = row["tenant_id"]
    before = None
    if row["session_id"] and row["turn_number"] is not None:
        before = primary.execute(
            "SELECT user_text, assistant_text, metadata_json FROM episodes WHERE tenant_id = ? AND session_id = ? "
            "AND turn_number < ? AND tier != 'forgotten' "
            "AND (COALESCE(user_text, '') != '' OR COALESCE(assistant_text, '') != '') "
            "ORDER BY turn_number DESC, created_at DESC LIMIT 1",
            (space, row["session_id"], int(row["turn_number"])),
        ).fetchone()
    previous = (before[0] or "", before[1] or "") if before else None
    from kazma_core.memory.outside_source import episode_sources

    return {"said_on": said_on_iso(row["created_at"], _turn_zone()),
            "previous": previous,
            # The turn before is shown to the deep pass as context: when it
            # read outside text, this turn's facts are filed by route too
            # (the poisoning fix's re-review: one turn back, filing only).
            "previous_outside": episode_sources(before[2], before[0]) if before else [],
            "held": held_facts(primary, tenant_id=space, text=row["user_text"] or "",
                               answer=row["assistant_text"] or "", said_by=row["said_by"],
                               vector=_stored_vector(row), previous=previous)}


#: The deep pass's rules: an episode marked with this version (``metadata.
#: deep_pass``) is done, and a second task for it does nothing (Memory audit
#: M26 -- the only de-duplication was process-local).
_DEEP_PASS_VERSION = 1


def _mark_deep_pass(primary: sqlite3.Connection, episode_id: str) -> None:
    """Record the episode's deep pass as done (``metadata.deep_pass``)."""
    primary.execute(
        "UPDATE episodes SET metadata_json = json_set(COALESCE(metadata_json, '{}'), '$.deep_pass', "
        "json_object('version', ?, 'at', ?)) WHERE id = ?",
        (_DEEP_PASS_VERSION, time.time(), episode_id))
    if primary.in_transaction:
        primary.commit()


def _apply_if_still_remembered(raw, primary, ops, *, stats, episode_id: str, now: float,
                               **kw) -> dict[str, Any]:
    """``_apply_beliefs_to_v2`` for a deep pass whose turn is still remembered,
    stated at the turn's time *now*."""
    from kazma_core.memory.belief_extractor import _apply_beliefs_to_v2

    row = primary.execute(
        "SELECT tier, json_extract(metadata_json, '$.not_again') FROM episodes WHERE id = ?", (episode_id,)
    ).fetchone()
    if row is None or row[0] == "forgotten":
        logger.info("[memory_worker] micro_consolidation of %s skipped: forgotten meanwhile", episode_id)
        return {**stats, "applied": 0, "skipped_forgotten": True}
    # Facts a member forgot about themself, which another member's turn
    # stated: never filed from this turn again (Spaces S1-11, N33).
    try:
        not_again = {tuple(t) for t in json.loads(row[1] or "[]") if isinstance(t, list) and len(t) == 3}
    except (TypeError, ValueError):
        not_again = set()
    return _apply_beliefs_to_v2(raw, primary, ops, stats=stats, now=now, not_again=not_again, **kw)


async def _deep_pass_outcome(ok: bool, row: Any) -> None:
    """One model deep pass's outcome, for the extraction watch
    (``memory/quality_watch.py``). Off the loop; never raises."""
    from kazma_core.memory.quality_watch import deep_pass_outcome

    await asyncio.to_thread(deep_pass_outcome, ok, tenant_id=str(row["tenant_id"]))


def _stamp(row: Any) -> list[str]:
    """The outside sources a deep pass's episode was stamped with."""
    import json

    from kazma_core.memory.outside_source import STAMP_KEY, episode_sources

    try:
        raw = row["outside"]
    except (KeyError, IndexError, TypeError):
        raw = None
    try:
        stamp = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        stamp = []
    return episode_sources({STAMP_KEY: stamp}, row["user_text"] or "")


async def _handle_micro_consolidation(payload: dict[str, Any]) -> bool:
    """Re-extract beliefs from a stored episode (background deep-consolidation).

    Only the LLM call is awaited on the loop. Opening the databases, the
    schema check, the episode read, the heuristic pre-pass and applying the
    beliefs (entity resolution + mutations) are SQLite work and run in a
    thread -- they used to run inline, between awaits, on the loop that
    serves every chat stream.
    """
    try:
        episode_id = payload.get("episode_id")
        if not episode_id:
            return failed_because("The task names no memory to read (no episode id).")
        from kazma_core.memory.belief_extractor import extract_beliefs_for_turn

        prep = await asyncio.to_thread(_micro_consolidation_prepare, str(episode_id))
        if prep is None:
            return True
        primary, ops, row = prep["primary"], prep["ops"], prep["row"]
        try:
            raw, stats = await extract_beliefs_for_turn(
                row["user_text"] or "", row["assistant_text"] or "", use_llm=prep["use_llm"],
                vocabulary=prep.get("vocabulary"), entities=prep.get("entities"),
                said_on=prep.get("said_on"), previous=prep.get("previous"), held=prep.get("held"),
            )
            if prep["use_llm"]:
                # Every deep pass the model was asked for is one outcome of
                # the extraction watch (part H, F14): a week of failures is
                # one page, not one an hour.
                await _deep_pass_outcome(not stats.get("model_unavailable"), row)
            if prep["use_llm"] and stats.get("model_unavailable"):
                # The model could not be asked: the deep pass is retried with
                # backoff, never "done" with the heuristic facts the turn's
                # own pass already wrote (Memory audit M12).
                from kazma_core.memory.consolidator import note_deep_pass_failed

                note_deep_pass_failed("the model is unavailable")
                logger.warning(
                    "[memory_worker] micro_consolidation of %s: the model is unavailable -- retried later",
                    episode_id,
                )
                return failed_because("The model is unavailable; the deep pass runs again later.")
            if raw:
                # The facts were stated when the turn happened, not when this
                # deep pass got to it (minutes later, or after a restart): a
                # later turn's facts may already be written (W1). And only
                # while the turn is still remembered: a forget or a rewind
                # (undo, edit, replay) during the model call must not bring
                # its facts back (Memory audit M09).
                stats = await asyncio.to_thread(
                    _apply_if_still_remembered, raw, primary, ops, stats=stats, episode_id=str(episode_id),
                    session_id=row["session_id"], turn=row["turn_number"], turn_uid=row.get("turn_uid") or "",
                    tenant_id=row["tenant_id"], now=row["created_at"], user_text=row["user_text"] or "",
                    # The turn's author, kept on its episode (Spaces S1-11).
                    said_by=row.get("said_by"),
                    # The facts the model was shown, by number ("replaces").
                    held=prep.get("held"),
                    # What the turn read from outside, stamped on its episode
                    # (memory.outside_source): its facts are filed by route.
                    outside=sorted(set(_stamp(row)) | set(prep.get("previous_outside") or [])),
                    # The turn's reply and the turn before, which the model
                    # was shown: a fact about the user that only they hold,
                    # never the user's own words, is not filed (2026-12).
                    answer_text=row["assistant_text"] or "", previous=prep.get("previous"),
                )
            await asyncio.to_thread(_mark_deep_pass, primary, str(episode_id))
            logger.info(
                "[memory_worker] micro_consolidation of %s: applied=%d (llm=%s)",
                episode_id, stats.get("applied", 0), prep["use_llm"],
            )
            return True
        finally:
            await asyncio.to_thread(lambda: (primary.close(), ops.close()))
    except Exception as exc:
        logger.warning("[memory_worker] micro_consolidation handler failed", exc_info=True)
        return failed_because(f"The deep pass failed ({type(exc).__name__}); the details are in kazma.log.")


def start_memory_worker() -> None:
    """Register handlers + start the durable worker (call at app boot).

    Also starts two lightweight background schedulers:

      - a ``macro_sleep`` task every 6 hours (decay / tier-transitions /
        archival), and
      - a nightly backup + export sweep every 24 hours (native
        ``sqlite3.backup()`` copies of both memory DBs + JSONL/GraphML
        long-term exports), so recovery artefacts exist without manual
        intervention.

    Handler registration and the durable queue worker always start. The
    wall-clock schedulers are gated by :func:`background_schedulers_enabled`,
    which is False under pytest.
    """
    try:
        register_v2_handlers()
        from kazma_core.memory.task_queue import start_worker

        start_worker()
        if not background_schedulers_enabled():
            # Handlers are registered and the durable queue still drains —
            # only the wall-clock cadences are held back. See
            # background_schedulers_enabled().
            logger.info(
                "[memory_worker] background schedulers not started (pytest); "
                "set KAZMA_TEST_BACKGROUND_SCHEDULERS=1 to override"
            )
            return
        _start_macro_sleep_scheduler()
        _start_backup_export_scheduler()
        _start_reconsolidation_scheduler()
        _start_commitment_gc_scheduler()
        _start_session_purge_scheduler()
        _start_daily_digest_scheduler()
        _start_firing_ledger_scheduler()
        _start_restore_drill_scheduler()
    except Exception:
        logger.warning("[memory_worker] could not start worker", exc_info=True)


def _start_firing_ledger_scheduler() -> None:
    """Weekly count of which resilience mechanisms actually fired.

    Held in ``_scheduler_tasks`` like the rest: an unreferenced task can
    be garbage-collected mid-loop, and a silently-collected sweep would
    be this module's own finding happening to this module.
    """
    try:
        import asyncio

        from kazma_core.observability.firing_ledger import ledger_scheduler

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            logger.debug("[memory_worker] no loop - firing ledger deferred")
            return
        task = spawn_background(ledger_scheduler(), name="memory-scheduler:firing-ledger", never_completes=True)
        _scheduler_tasks.add(task)
        task.add_done_callback(_scheduler_tasks.discard)
        logger.info("[memory_worker] firing ledger scheduler started")
    except Exception:
        logger.warning("[memory_worker] firing ledger scheduler failed to start",
                       exc_info=True)


def _start_restore_drill_scheduler() -> None:
    """Weekly proof that the newest backup can actually be read back.

    Everything else in the backup path verifies that data was WRITTEN. Only
    the drill verifies it can be read: SQLite integrity on a scratch copy,
    the Postgres dump'''s table of contents, and that .env is present, without
    which the backed-up vault cannot be opened.

    It existed and was never scheduled -- referenced only by the resilience
    manifest, which listed it as a mechanism that protects this system. It
    also failed at its first check whenever it was run by hand, which is how
    unscheduled code stays broken.

    Held in ``_scheduler_tasks`` like the rest: an unreferenced task can be
    garbage-collected mid-loop, and a silently-collected drill would be
    exactly the failure this one exists to catch.
    """
    try:
        import asyncio

        from kazma_core.backup.restore_drill import drill_scheduler

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            logger.debug("[memory_worker] no loop - restore drill deferred")
            return
        task = spawn_background(drill_scheduler(), name="memory-scheduler:restore-drill", never_completes=True)
        _scheduler_tasks.add(task)
        task.add_done_callback(_scheduler_tasks.discard)
        logger.info("[memory_worker] restore drill scheduler started")
    except Exception:
        logger.warning("[memory_worker] restore drill scheduler failed to start",
                       exc_info=True)


def _start_daily_digest_scheduler() -> None:
    """Once-a-day operational summary (fire-and-forget).

    Incident alerts cannot distinguish "a quiet day" from "the alerting is
    broken". The digest makes silence meaningful: if it stops arriving,
    something is wrong even though nothing has alerted.

    Held in ``_scheduler_tasks`` for the same reason the others are -- an
    unreferenced task can be garbage-collected mid-loop, which is exactly
    the "scheduler existed but never ran" failure this codebase has hit
    before.
    """
    try:
        import asyncio

        from kazma_core.observability.daily_digest import (
            digest_enabled,
            digest_scheduler,
        )

        if not digest_enabled():
            logger.info("[memory_worker] daily digest disabled")
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            logger.debug("[memory_worker] no loop - daily digest deferred")
            return
        task = spawn_background(digest_scheduler(), name="memory-scheduler:daily-digest", never_completes=True)
        _scheduler_tasks.add(task)
        task.add_done_callback(_scheduler_tasks.discard)
        logger.info("[memory_worker] daily digest scheduler started")
    except Exception:
        logger.warning("[memory_worker] daily digest scheduler failed to start",
                       exc_info=True)


async def stop_memory_worker() -> None:
    """Stop the durable V2 memory worker + drain in-flight handler tasks.

    Call on shutdown so a handler mid-execution (e.g. an LLM belief extraction
    holding a SQLite transaction) is awaited/cancelled rather than abandoned
    when the loop closes. The schedulers, the queue's poll loop and its lease
    renewal are background tasks that never end (``spawn_background``,
    2026-12): the stop's ``drain_background`` cancels them before this runs.
    (audit finding: stop_worker existed but was unwired.)
    """
    try:
        from kazma_core.memory.task_queue import stop_worker

        await stop_worker()
    except Exception:
        logger.debug("[memory_worker] stop failed", exc_info=True)


_MACRO_SLEEP_INTERVAL_HOURS = 6
# Backup + export cadence: every 6 hours, so the recovery point objective is
# 6 hours rather than a day. Kept separate from the 6h macro_sleep loop --
# same period, deliberately its own timer -- so decay still runs on its own
# cycle even if the backup step stalls on a slow disk.
#
# Frequency alone would have bought nothing: restic's KEEP_POLICY had no
# --keep-hourly, so `forget --prune` collapsed every run to one snapshot per
# day and the extra dumps disappeared at the next maintenance pass. The
# policy gained --keep-hourly 24 in the same change. Do not raise this
# frequency without checking that retention still keeps what it produces.
#
# The storage cost is small because restic deduplicates: measured on the live
# repository, 43.1 GiB of logical content across 41 snapshots occupied
# 1.87 GiB, since consecutive Postgres dumps differ only in what changed.
_BACKUP_EXPORT_INTERVAL_HOURS = 6
# Global reconsolidation: once per day, offset from backup so they don't
# contend for the same disk I/O window.
_RECONSOLIDATION_INTERVAL_HOURS = 24
# Commitment TTL/GC cadence (plan §3.9): every 15 min, matching the shortest
# pending TTL (ready=15m) so orphans get swept promptly. Lightweight + idempotent.
_COMMITMENT_GC_INTERVAL_MINUTES = 15


#: The two enqueueing cadences' last-run stamps (2026-11, FA-149).
_MACRO_SLEEP_CADENCE_KEY = "system.cadence.macro_sleep"
_RECONSOLIDATION_CADENCE_KEY = "system.cadence.reconsolidation"


#: The memory tables whose rows name a tenant that maintenance must visit:
#: a tenant with facts, a summary or About me and no turn was never swept.
_TENANT_TABLES = ("episodes", "beliefs", "entities", "memory_summaries", "memory_profile",
                  "memory_member_profile")


def memory_tenants() -> list[str]:
    """Every tenant memory maintenance visits: each tenant that holds a row
    of memory, each space of this install, and the owner's (first).

    Blocking (the memory database, the settings store). **Raises** when the
    database or the spaces cannot be read: a sweep that cannot list its
    tenants has failed, and its runner says so. Until Spaces S1-09 the list
    came from turns alone and any error became ``["default"]`` at DEBUG, so
    a broken database swept the owner's tenant and called it done.
    """
    import sqlite3

    from kazma_core.paths import primary_memory_db
    from kazma_core.spaces import identity
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    found: list[str] = [OWNER_SPACE_ID]
    conn = sqlite3.connect(primary_memory_db(), check_same_thread=False)
    try:
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table in _TENANT_TABLES:
            if table in tables:
                found += [str(r[0]) for r in conn.execute(
                    f"SELECT DISTINCT tenant_id FROM {table}") if r[0]]  # nosec B608 - a fixed table name
    finally:
        conn.close()
    found += list(identity.read_registry().get("spaces") or {})
    return list(dict.fromkeys(found))


def _distinct_tenants() -> list[str]:
    """:func:`memory_tenants`, for the schedulers."""
    return memory_tenants()


#: How long a cadence waits after it could not list the memory tenants before
#: it tries again. Its stamp is not written, so it is still due; asked again
#: at once, a broken memory database would be said every minute.
_FANOUT_RETRY_S = 900


async def _queue_per_tenant(label: str, task_type: str, payload: dict[str, Any]) -> bool:
    """Queue *task_type* once for every memory tenant (:func:`memory_tenants`,
    off the loop). The one fan-out of the three cadences that visit every
    tenant: macro sleep, reconsolidation and the nightly export.

    False, with a WARNING naming *label*, when the tenants could not be
    listed: the cadence queued nothing, so it ran nothing, and it does not
    write its stamp (it is still due). A task the queue refuses is said by
    :func:`_enqueue_checked` (a WARNING and an ops alert) and does not stop
    the others. Until Spaces S1-09's review the reconsolidation cadence said
    a failed listing at DEBUG and was never seen.
    """
    try:
        tenants = await asyncio.to_thread(_distinct_tenants)
    except Exception:  # noqa: BLE001 - said here; the cadence tries again
        logger.warning("[memory_worker] %s was not queued: the memory tenants could not be listed",
                       label, exc_info=True)
        return False
    for tenant in tenants:
        await asyncio.to_thread(_enqueue_checked, task_type, {**payload, "tenant_id": tenant})
    return True


def _start_macro_sleep_scheduler() -> None:
    """Enqueue a macro_sleep task every N hours (fire-and-forget)."""
    try:
        import asyncio

        asyncio.get_running_loop()
    except RuntimeError:
        logger.debug("[memory_worker] no loop — macro_sleep scheduler deferred")
        return

    async def _loop() -> None:
        from kazma_core.db import availability
        from kazma_core.observability.cadence import seconds_until_due, stamp_run
        from kazma_core.shutdown import sleep_or_shutdown

        interval = _MACRO_SLEEP_INTERVAL_HOURS * 3600
        while True:
            # Before the stamp is read too: an unreadable stamp means "due".
            if await availability.wait_while_away():
                return
            # Counted from the last run, never from boot (2026-11, FA-149): it
            # ran 60 s after every boot, several times a day on the live install.
            wait = await asyncio.to_thread(seconds_until_due, _MACRO_SLEEP_CADENCE_KEY, interval, settle_s=60)
            if await sleep_or_shutdown(wait):
                return
            if await availability.wait_while_away():
                return
            # Fan out over every memory tenant, so decay/promotion/archival
            # runs for each, not just "default" (off the loop: FA-150).
            if await _queue_per_tenant("macro_sleep", "macro_sleep", {"live_config": True}):
                await asyncio.to_thread(stamp_run, _MACRO_SLEEP_CADENCE_KEY)
                logger.debug("[memory_worker] enqueued periodic macro_sleep")
            elif await sleep_or_shutdown(_FANOUT_RETRY_S):
                return

    try:
        _t = spawn_background(_loop(), name="memory-scheduler:macro-sleep", never_completes=True)
        _scheduler_tasks.add(_t)
        _t.add_done_callback(_scheduler_tasks.discard)
        logger.info(
            "[memory_worker] macro_sleep scheduler started (every %dh)",
            _MACRO_SLEEP_INTERVAL_HOURS,
        )
    except Exception:
        logger.debug("[memory_worker] could not start macro_sleep scheduler", exc_info=True)


def _start_backup_export_scheduler() -> None:
    """Run native DB backups + nightly exports once per day (fire-and-forget).

    The work itself is enqueued onto the durable task queue (so it inherits
    the queue's retry/dead-letter bounds) via two task handlers registered
    here, rather than performed inline. This keeps the scheduler loop
    trivial and crash-isolated: a failed ``enqueue_task`` cannot kill the
    24h cadence, and a failed handler is retried/bounded by the worker.
    """
    # Register the backup/export handlers (idempotent — safe to call each boot).
    register_backup_export_handlers()

    try:
        import asyncio

        asyncio.get_running_loop()
    except RuntimeError:
        logger.debug("[memory_worker] no loop — backup/export scheduler deferred")
        return

    async def _loop() -> None:
        # First sweep shortly after boot (skip the full day-long wait), then
        # repeat once per day. The body only enqueues; the durable worker
        # drains the actual backup/export work on its own loop.
        from kazma_core.db import availability
        from kazma_core.shutdown import sleep_or_shutdown

        if await sleep_or_shutdown(120):
            return
        if await availability.wait_while_away():
            return
        if _backup_ran_recently():
            # Skip the boot sweep when a backup is already fresh.
            #
            # "Run shortly after boot" is right for a machine that has been
            # off for a week and wrong for one restarted five times in an
            # evening: it produced 29 generations in two days, each a full
            # ~954 MB copy plus a 1.55 GB Postgres dump, and the operator
            # watched their disk fill up. Deduplication has since made each
            # one cheap, but churning them is still pointless work.
            logger.info(
                "[memory_worker] a backup is younger than %.0fh -- skipping "
                "the boot sweep, next run on the normal schedule",
                _FRESH_BACKUP_HOURS,
            )
            # ...except the Postgres dump, when IT is the stale one. The
            # universal backup does not need docker, so it stayed fresh while
            # every pg dump failed (2026-09-25: last good dump 20:27Z, the
            # boot after the fix would otherwise have waited another 6 h).
            try:
                if await asyncio.to_thread(_pg_dump_is_stale):
                    await asyncio.to_thread(_enqueue_checked, "native_pg_backup", {})
                    logger.info(
                        "[memory_worker] the Postgres dump is older than %.0fh -- "
                        "taking one now", _FRESH_BACKUP_HOURS,
                    )
            except (OSError, RuntimeError, ValueError):
                logger.warning("[memory_worker] pg dump freshness check failed", exc_info=True)
            if await sleep_or_shutdown(await asyncio.to_thread(_seconds_until_backup_due)):
                return
        while True:
            # A backup taken while the database is away holds no Postgres
            # dump and fails the restic run's settings reads: wait, then take
            # the whole one.
            if await availability.wait_while_away():
                return
            try:
                from kazma_core.db.pg_backup import pg_backup_enabled

                await asyncio.to_thread(_enqueue_checked, "native_backup", {"retention": 10})
                # Universal backup (all DBs + assets + PG) — separate task so
                # the native_backup handler stays fast (<300s) and doesn't
                # trigger the queue's processing-reclaim.
                await asyncio.to_thread(_enqueue_checked, "universal_backup", {})
                # Postgres shared-state dump (self-disables on SQLite installs
                # or the backups.pg.enabled kill-switch — checked live here).
                if await asyncio.to_thread(pg_backup_enabled):  # a settings read (audit 2026-10-26 AUD-111)
                    await asyncio.to_thread(_enqueue_checked, "native_pg_backup", {})
                # Retention + verification for the restic repositories. Kept
                # separate from the snapshot itself (which rides along with
                # universal_backup) because forget/prune rewrites the repo and
                # check reads it: neither belongs in the path that has to
                # finish before the next backup can start.
                await asyncio.to_thread(_enqueue_checked, "restic_maintenance", {})
                # Connector credentials. The Google grant expires every
                # 7 days on this install (OAuth status: Testing), so the
                # useful check is the one that warns a day early.
                await asyncio.to_thread(_enqueue_checked, "connector_health", {})
                # Export per-tenant so each tenant's beliefs/graph land in
                # their own file (not overwritten by "default"). A failed
                # tenant listing is said there; the backups above are queued.
                if await _queue_per_tenant("the nightly export", "nightly_export", {}):
                    logger.debug("[memory_worker] enqueued nightly backup + export")
            except Exception:
                logger.warning("[memory_worker] the backup and export were not queued", exc_info=True)
            if await sleep_or_shutdown(_BACKUP_EXPORT_INTERVAL_HOURS * 3600):
                return

    try:
        _t = spawn_background(_loop(), name="memory-scheduler:backup-export", never_completes=True)
        _scheduler_tasks.add(_t)
        _t.add_done_callback(_scheduler_tasks.discard)
        logger.info(
            "[memory_worker] backup/export scheduler started (every %dh)",
            _BACKUP_EXPORT_INTERVAL_HOURS,
        )
    except Exception:
        logger.debug("[memory_worker] could not start backup/export scheduler", exc_info=True)


#: How often expired web sessions are swept out of the ConfigStore.
_SESSION_PURGE_INTERVAL_MINUTES = 360  # 6h


def _start_session_purge_scheduler() -> None:
    """Sweep expired opaque web sessions on a slow cadence (audit F-11).

    Session records were only ever expired lazily, when the *same* session was
    presented again after its TTL, so a session never revisited stayed in the
    ConfigStore forever. One purge at boot plus a 6h cadence keeps the auth
    category bounded without any hot-path cost.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        logger.debug("[memory_worker] no loop — session purge scheduler deferred")
        return

    async def _loop() -> None:
        from kazma_core.db import availability
        from kazma_core.shutdown import sleep_or_shutdown

        if await sleep_or_shutdown(120):  # first sweep shortly after boot
            return
        while True:
            if await availability.wait_while_away():
                return
            try:
                from kazma_core.security.web_sessions import purge_expired_sessions

                await asyncio.to_thread(purge_expired_sessions)
            except Exception:
                logger.debug("[memory_worker] session purge failed", exc_info=True)
            if await sleep_or_shutdown(_SESSION_PURGE_INTERVAL_MINUTES * 60):
                return

    try:
        _t = spawn_background(_loop(), name="memory-scheduler:session-purge", never_completes=True)
        _scheduler_tasks.add(_t)
        _t.add_done_callback(_scheduler_tasks.discard)
        logger.info(
            "[memory_worker] session purge scheduler started (every %dm)",
            _SESSION_PURGE_INTERVAL_MINUTES,
        )
    except Exception:
        logger.debug("[memory_worker] could not start session purge scheduler", exc_info=True)


def _gc_commitments() -> None:
    from kazma_core.safety.commitment.store import run_gc_cycle

    summary = run_gc_cycle()
    if any(summary.values()):
        logger.info("[memory_worker] commitment GC: %s", summary)


def _gc_artifacts() -> None:
    # S1-2: the durable turn-artifact store (scratchpad findings + proposals):
    # per-thread cap + age-out. SQLite on both, so off the loop (a loop-stall
    # dump caught gc_sweep's connect holding it, 2026-09-23).
    from kazma_core.agent.artifacts import get_artifact_store

    art = get_artifact_store().gc_sweep()
    if art.get("evicted"):
        logger.info("[memory_worker] artifact GC: %s", art)


def _expire_gates() -> None:
    # HITL gate registry TTL (docs/plans/HITL_GATE_REGISTRY_PLAN.md): expired
    # live gates → `timeout` (auto-deny posture), emitted so every surface
    # shows the card timing out at once.
    from kazma_core.safety.hitl_gates import expire_due_gates, gate_registry_enabled

    if gate_registry_enabled():
        expired = expire_due_gates()
        if expired:
            logger.info("[memory_worker] gate TTL sweep: %d expired", len(expired))


def _prune_decided_gates() -> None:
    # Append-only store retention (2026-11, FA-141): decided approval gates.
    from kazma_core.safety.hitl_gates import gate_registry_enabled, prune_decided_gates

    if gate_registry_enabled():
        removed = prune_decided_gates()
        if removed:
            logger.info("[memory_worker] gate retention: %d decided gate(s) removed", removed)


def _prune_tool_receipts() -> None:
    # Append-only store retention (FA-141): completed tool receipts only.
    from kazma_core.agent.effect_journal import prune_completed_receipts

    removed = prune_completed_receipts()
    if removed:
        logger.info("[memory_worker] receipt retention: %d completed receipt(s) removed", removed)


def _prune_task_ledgers() -> None:
    # Append-only store retention (FA-141): done and superseded ledgers.
    from kazma_core.agent.task_ledger import FINISHED_RETENTION_DAYS, get_ledger_store

    removed = get_ledger_store().prune_finished(days=FINISHED_RETENTION_DAYS)
    if removed:
        logger.info("[memory_worker] task ledger retention: %d finished ledger(s) removed", removed)


def _prune_model_calls() -> None:
    # Append-only store retention (FA-141): the model-call ledger.
    from kazma_core.observability.llm_ledger import prune_old_calls

    removed = prune_old_calls()
    if removed:
        logger.info("[memory_worker] model-call retention: %d row(s) removed", removed)


def _purge_task_queue() -> None:
    # Memory task queue retention (audit M2): terminal rows older than 7 days.
    from kazma_core.memory.task_queue import purge_completed_tasks

    purged = purge_completed_tasks()
    if purged:
        logger.info("[memory_worker] task queue purge: %d deleted", purged)


def _prune_swarm_tasks() -> None:
    # Swarm task history, per Settings `swarm.task_retention_days` (default
    # 30, 0 keeps everything). TaskStore logs what it deletes.
    from kazma_core.swarm.task_store import prune_finished_tasks

    prune_finished_tasks()


def _prune_pipeline_logs() -> None:
    # Append-only store retention (FA-141): swarm pipeline telemetry, with
    # the swarm task retention's days.
    from kazma_core.swarm.memory.pipeline_logger import prune_pipeline_logs
    from kazma_core.swarm.task_store import task_retention_days

    removed = prune_pipeline_logs(days=task_retention_days())
    if removed:
        logger.info("[memory_worker] pipeline log retention: %d row(s) removed", removed)


def _purge_swarm_approvals() -> None:
    # A swarm-bus approval's shared row is deleted by its owner once read;
    # one its owner never closed (the process died mid-request) is removed
    # after a day (Swarm audit SW-S02: rows used to stay forever).
    from kazma_core.swarm.shared_approvals import purge_stale

    removed = purge_stale()
    if removed:
        logger.info("[memory_worker] removed %d unclosed swarm approval row(s)", removed)


def _prune_checkpoints() -> None:
    # LangGraph step history, per Settings `checkpoints.retention_days`
    # (default 30, 0 keeps everything): every chat keeps its newest 200
    # checkpoints, an idle one its newest 10 -- SQLite and, since 2026-09-27,
    # Postgres. It used to be a daily loop of its own that logged failures at
    # DEBUG. Logs what it removes.
    from kazma_core.checkpoint_retention import run_checkpoint_retention

    run_checkpoint_retention()


def _purge_ended_yolo() -> None:
    # YOLO windows (a chat's approval bypass) that have ended. yolo_status
    # removed one only when its own chat asked again, so the ended windows of
    # chats nobody reopened stayed in the settings for good -- 90 on the live
    # install on 2026-09-28, one of them a pre-TTL flag that still counted as
    # active. Logs what it removes.
    from kazma_core.safety.yolo import purge_expired_yolo

    purge_expired_yolo()


def _repair_memory_vectors() -> None:
    # Memories meaning search cannot compare -- no vector, another size,
    # another embedding model -- re-encoded in place, newest first, ~20 s a
    # pass (docs/plans/MEMORY_NOTHING_LOST_PLAN.md, item F). Until 2026-09-26
    # this ran once a day for 100 missing vectors, and a model switch waited
    # for someone to click Rebuild. Logs what it re-encodes.
    from kazma_core.memory.embedder import get_embedding_model_name
    from kazma_core.memory.reembed import run_vector_repair_pass
    from kazma_core.memory.sweep_cursors import idle_skip

    # Skipped while no memory row changed and the model is the same (part H).
    with idle_skip("memory vector repair", extra=str(get_embedding_model_name() or "")) as cursor:
        if cursor.skip:
            return
        out = run_vector_repair_pass()
        cursor.idle = (out.get("remaining", 0) == 0 and not out.get("episodes") and not out.get("beliefs")
                       and not out.get("entities"))


def _fill_vector_codes() -> None:
    # The approximate index meaning search narrows by past a size (part H,
    # F15, memory/vector_codes.py): a code for each vector that has none, a
    # budget a pass, skipped while no memory row changed.
    import sqlite3

    from kazma_core.config_store import apply_sqlite_pragmas
    from kazma_core.memory.sweep_cursors import idle_skip
    from kazma_core.memory.vector_codes import fill_codes
    from kazma_core.paths import primary_memory_db

    with idle_skip("memory vector codes") as cursor:
        if cursor.skip:
            return
        conn = sqlite3.connect(primary_memory_db(), timeout=30)
        try:
            apply_sqlite_pragmas(conn)
            out = fill_codes(conn)
        except sqlite3.OperationalError as exc:
            if "no such" not in str(exc).lower():
                raise
            return
        finally:
            conn.close()
        cursor.idle = not out["made"] and not out["waiting"]


def _repair_entity_counts() -> None:
    # The Memory page's fact and link counts are a cache on each entity row
    # (entity_counts); a writer that forgets one leaves it wrong for good (11
    # of 377 live entities on 2026-10-03, two since an August merge). Rows
    # whose stored counts differ from the live ones are recomputed, 500 a
    # pass; logs what it repairs. And an automatic merge no remembered
    # memory names any more is undone (2026-12, entity_retire): a forget
    # that emptied no fact of the target still takes the merged name.
    import sqlite3

    from kazma_core.config_store import apply_sqlite_pragmas
    from kazma_core.memory.entity_counts import repair_entity_counts
    from kazma_core.memory.entity_retire import retire_forgotten_merges
    from kazma_core.memory.sweep_cursors import idle_skip
    from kazma_core.paths import primary_memory_db

    with idle_skip("entity count repair") as cursor:
        if cursor.skip:
            return
        conn = sqlite3.connect(primary_memory_db(), timeout=30)
        try:
            apply_sqlite_pragmas(conn)
            with conn:
                undone = retire_forgotten_merges(conn)
                cursor.idle = not repair_entity_counts(conn) and not undone
        finally:
            conn.close()


def _embed_knowledge_chunks() -> None:
    # Each Knowledge Library's vectors made to match its chunks: missing ones
    # embedded, shortest first, those of retired chunks removed (AGENTS.md
    # §24F). The vector store's client module was deleted on 2026-07-31 and
    # the import that needed it sat in a try, so every library stayed
    # keyword-only until 2026-09-26: ~40 minutes of CPU to catch up on the
    # live install, so a pass may take 5; it is last in the cycle so the
    # memory sweeps never wait on it. With nothing to do it lists each
    # library's ids and returns; it logs what it changes. Its report is
    # kept for metrics, readiness and the digest, a vector store that stays
    # down raises an ops alert, the keyword index's coverage is checked too,
    # and a library that fails makes the pass raise -- the runner logs it at
    # WARNING (Knowledge audit KB-E11: the report used to be discarded).
    from kazma_core.stores.knowledge_index import run_repair_sweep

    _compact_knowledge_store()
    run_repair_sweep(time_budget_s=300.0)


def _compact_knowledge_store() -> None:
    # Freed pages of the Knowledge database go back to the file system
    # (incremental vacuum, never VACUUM: it renumbers the rowids the keyword
    # index is keyed by). KB-E10.
    from kazma_core.stores.knowledge import get_knowledge_store

    store = get_knowledge_store()
    status = store.storage_status()
    if status["free_bytes"] > max(64 * 1024**2, status["file_bytes"] // 5):
        store.compact()


def _recover_erased_memories() -> None:
    # Memories the pre-2026-09-26 archive rule erased, restored from the
    # sources that still hold them, verified (item D). Rows get one verdict
    # each, so once they have one this pass is a single SELECT. Logs its report.
    from kazma_core.memory.rehydrate import run_rehydrate_pass
    from kazma_core.memory.sweep_cursors import idle_skip

    with idle_skip("memory recovery") as cursor:
        if cursor.skip:
            return
        report = run_rehydrate_pass() or {}
        cursor.idle = bool(report) and not int(report.get("candidates") or 0) and not int(
            ((report.get("legacy_archive") or {}).get("restored")) or 0)


def _converge_forgets() -> None:
    # Forget converges (Memory audits M08/M10): the forget journal's entries
    # this memory database has not applied (a forget cut short, a restored
    # older copy), the ledger over rows a race let through, summaries still
    # active from a forgotten turn, remote deletes that failed. FIRST of the
    # memory sweeps: turn reconcile and the mirror sync must see the ledger.
    from kazma_core.memory.forget import converge

    converge()


def _retire_knowledge_promotions() -> None:
    # Knowledge Library excerpts the supervisor copied into chat memory until
    # 2026-10-13, as the user's words and on the loop (Memory audit M04): the
    # copy is gone, the library keeps the text. One SELECT once they are.
    from kazma_core.memory.forget import retire_knowledge_promotions
    from kazma_core.memory.sweep_cursors import idle_skip

    with idle_skip("retired knowledge promotions") as cursor:
        if cursor.skip:
            return
        cursor.idle = not (retire_knowledge_promotions() or {}).get("retired")


def _reconcile_memory_turns() -> None:
    # Every conversation turn in the chat store gets its episode (item H):
    # the web chat wrote none from 2026-08-08 to 2026-09-26, and a turn the
    # live pipeline misses for any reason is caught here. Episodes only,
    # with the turn's own time; resumable, ~60 s a pass. Logs what it adds.
    from kazma_core.memory.turn_reconcile import run_turn_reconcile_pass

    run_turn_reconcile_pass()


def _fill_cut_memory_text() -> None:
    # Memories written before 2026-11-19 kept 4,000 characters of a long
    # question or answer; this brings the rest back from the chat that still
    # holds the turn whole, verified, the forget ledger first, one write each
    # (memory/text_fill.py). After turn reconcile, so the rows it just wrote
    # are whole already; before the mirror sync, which pushes what changed.
    from kazma_core.memory.sweep_cursors import idle_skip
    from kazma_core.memory.text_fill import run_text_fill_pass

    with idle_skip("memory text fill") as cursor:
        if cursor.skip:
            return
        cursor.idle = not any(run_text_fill_pass().values())


def _key_old_file_copies() -> None:
    # A turn with a file said before turns had ids was written twice -- the
    # live copy with the file's text, turn reconcile's with the stored
    # message -- and a forget of one copy left the other (2026-12,
    # memory/file_turn_copies.py). Once per copy: tied to its stored turn by
    # its text, it gets the key forget follows to every copy, or is forgotten
    # with them when the ledger shows its turn forgotten; one that cannot be
    # tied with certainty is left and counted. After the text fill (rows
    # whole), before the mirror sync, which pushes what changed.
    from kazma_core.memory.file_turn_copies import run_file_copy_pass
    from kazma_core.memory.sweep_cursors import idle_skip

    with idle_skip("memory old file copies") as cursor:
        if cursor.skip:
            return
        report = run_file_copy_pass()
        cursor.idle = not (report["linked"] or report["purged"] or report["single"] or report["changed"]
                           or report["waiting"] or report["unrelated"] or report["stamped"] or report["stamp_left"]
                           or any(report["left"].values()))


def _repair_old_turn_damage() -> None:
    # Until turns had ids, a forget named a turn by its number, and the live
    # writer and turn reconcile numbered one turn two ways (2026-12,
    # memory/old_turn_damage.py): reconcile wrote forgotten turns back, and
    # the turns a chat said while kept out; a forget emptied the facts of
    # another remembered turn of its number. Once per memory: a written-back
    # copy the ledger or journal proves forgotten is forgotten again
    # (journaled), unless the chat remembers another turn of its number; the
    # rest is left and counted, and emptied facts are counted on their turn.
    # After the old file copies (which decide the turns with a file).
    from kazma_core.memory.old_turn_damage import run_old_damage_pass
    from kazma_core.memory.sweep_cursors import idle_skip

    with idle_skip("memory old turn damage") as cursor:
        if cursor.skip:
            return
        report = run_old_damage_pass()
        cursor.idle = not (report["written_back"] or report["kept_out"] or report["facts_turns"]
                           or report["kept"] or report["failed"] or report["waiting"]
                           or any(report["left"].values()))


def _sync_memory_mirror() -> None:
    # The Postgres mirror made whole again: every memory and fact it is
    # missing or holds stale is pushed, newest first (live on 2026-09-27: 116
    # turns still "working" there, 17 facts never mirrored). Nothing is
    # deleted from it. No mirror, nothing to do; logs what it pushes.
    import sqlite3

    from kazma_core.config_store import apply_sqlite_pragmas
    from kazma_core.memory.state_backend import sync_state_mirror
    from kazma_core.paths import primary_memory_db

    conn = sqlite3.connect(primary_memory_db(), timeout=30)
    try:
        apply_sqlite_pragmas(conn)
        sync_state_mirror(conn)
    finally:
        conn.close()


def _sync_memory_graph() -> None:
    # The Neo4j copy of the memory graph kept whole (graph_sync, 2026-11-13):
    # the facts changed since the last pass (the queue), and once a day every
    # current fact against every edge. A fact written or forgotten while Neo4j
    # was down reaches it here. Neo4j not chosen: nothing to do; away: waited
    # out (one WARNING when it stops answering, never a failed sweep).
    from kazma_core.memory.graph_sync import run_graph_sync

    run_graph_sync()


def _queue_topic_summaries() -> None:
    # Weekly topic summaries (plan C2): the weeks that ended over a day ago
    # (two a pass, oldest first) and the summaries a forgotten turn emptied.
    # Queues only; the model calls run on the durable queue.
    from datetime import UTC, datetime

    from kazma_core.memory.sweep_cursors import idle_skip
    from kazma_core.memory.topic_summaries import queue_due_work

    with idle_skip("memory topic summaries", extra=datetime.now(UTC).strftime("%Y-%m-%d %H")) as cursor:
        if cursor.skip:
            return
        queued = queue_due_work() or {}
        cursor.idle = not any(int(v or 0) for v in queued.values() if isinstance(v, (int, float)))


async def _handle_topic_summaries(payload: dict[str, Any]) -> bool:
    """Write one week's topic summaries (plan C2). False -- retried -- when
    the model could not be reached."""
    from kazma_core.memory.topic_summaries import summarize_period

    return await summarize_period(
        space_of_record(payload.get("tenant_id")), str(payload.get("period_key") or ""),
        float(payload.get("start") or 0), float(payload.get("end") or 0),
    )


async def _handle_topic_summary_rebuild(payload: dict[str, Any]) -> bool:
    """Write a summary again without the turn the user forgot (plan C2)."""
    from kazma_core.memory.topic_summaries import rebuild_summary

    return await rebuild_summary(str(payload.get("summary_id") or ""))


def _watch_supervisor() -> None:
    # Is the guard that started this server still alive? Its heartbeat is in
    # the state file named by KAZMA_GUARD_STATE_FILE. The guard died on
    # 2026-09-26 with exit code 1 and nothing said so; this pages.
    from kazma_core.observability.supervisor_watch import check_supervisor

    check_supervisor()


def _document_broker() -> None:
    # The guard runs the document worker broker when Kazma asks: the request
    # again (a write that failed is retried) and, once per build, an alert
    # when the worker image for this code is not built.
    from kazma_core.documents.broker_supervision import document_broker_sweep

    document_broker_sweep()


def _guard_dependencies() -> None:
    # The guard starts the Docker engine and Kazma's containers when they
    # stop (a Docker Desktop update left the database down for eleven hours,
    # 2026-11-03). Which containers those are, it learns from here: a
    # container recreated or a setting changed reaches it within 15 minutes.
    from kazma_core.guard_dependencies import guard_dependencies_sweep

    guard_dependencies_sweep()


def _malware_signatures() -> None:
    # Documents (FA-232): an ops alert when the ClamAV signatures intake
    # scans with are older than ClamAV's own seven days, once a day.
    from kazma_core.documents.malware import signature_alert_sweep

    signature_alert_sweep()


def _dependency_advisories() -> None:
    # Roadmap theme 11 (after FA-258): once a day, OSV asked about every
    # installed version; a new advisory is told in one ops alert.
    from kazma_core.security.advisory_watch import advisory_sweep

    advisory_sweep()


def _settings_snapshot() -> None:
    # Resilience plan A4: the settings' local copy, at most 15 minutes old,
    # for a start without the database.
    from kazma_core.settings_snapshot import snapshot_sweep

    snapshot_sweep()


def _destroy_erased_space_keys() -> None:
    # Spaces S4-07: a deleted space's key is destroyed. An erase takes it
    # itself; an older vault file restored over an identity store that
    # recorded the erase brings it back, and this destroys it again.
    from kazma_core.spaces.space_keys import destroy_erased_keys

    destroy_erased_keys()


def _settle_chat_moves() -> None:
    # Spaces S2-12: a chat move its own request could not finish is finished
    # (or put back) here, not at the next restart.
    from kazma_core.spaces.chat_moves import settle_unfinished

    settle_unfinished()


def _settle_file_moves() -> None:
    # Spaces S2-12: a file move that did not end is ended (or the file put
    # back), and the maker of a shared file that is gone is forgotten.
    from kazma_core.spaces.file_moves import sweep

    sweep()


def _keep_space_door_report() -> None:
    # Spaces S4-01 step 1: which door each checkout of Kazma's own Postgres
    # went through, counted in memory, is added to the report in the data
    # folder (at most 15 minutes of it is lost to a kill).
    from kazma_core.db import space_doors

    space_doors.flush()


def _check_second_lock_rules() -> None:
    # Spaces S4-01 step 6: while the second lock is armed, its rules are read
    # again: a role, policy, right or row security changed by hand (or taken
    # by a restore) is put back and said, or the alert and an open problem.
    # Never disarmed for it: what the rules no longer allow is refused.
    from kazma_core.db import second_lock

    second_lock.check_rules()


def _provider_health() -> None:
    # Providers stage 4: once an hour every switched-on chat provider is
    # asked for its model list (no tokens); unreachable twice is said, a
    # refused key gives way to the provider's next.
    from kazma_core.provider_health import health_sweep

    health_sweep()


def _model_failover_drill() -> None:
    # Resilience plan F2: once a month the failover chain is taken for real,
    # in a process of its own, and the result kept and logged for the weekly
    # report; a failure is an ops alert naming the step.
    from kazma_core.observability.failover_drill import drill_sweep

    drill_sweep()


def _wal_archive() -> None:
    # WAL archiving (kazma_core.backup.wal_archive, resilience plan A2): the
    # archiver's numbers, the weekly base backup, retention, offsite.
    from kazma_core.backup.wal_archive import wal_sweep

    wal_sweep()


def _prune_chat_outbox() -> None:
    # The chat outbox (kazma_gateway.chat_outbox, resilience plan F3): a
    # settled reply's row (its text already emptied) goes after seven days.
    from kazma_core.paths import data_dir

    path = data_dir() / "chat_outbox.db"
    if not path.exists():
        return
    from kazma_gateway.chat_outbox import ChatOutbox

    removed = ChatOutbox(path).prune()
    if removed:
        logger.info("[maintenance] chat outbox: %d settled reply row(s) purged", removed)


def _run_incident_retention() -> None:
    # Run supervision (kazma_core.runs): an incident nobody answered in a
    # week expires; finished ones are kept 30 days, then purged.
    from kazma_core.runs.incidents import get_incident_store

    store = get_incident_store()
    store.expire_old()
    store.purge()


def _sweep_invitations() -> None:
    # An invitation that ran out unused is told to the admin once; one closed
    # a month ago goes, with whom it was for (spaces/invitations).
    from kazma_core.spaces.invitations import sweep
    from kazma_core.spaces.scope import spaces_enforced

    if spaces_enforced():
        sweep()


def _check_install_changes() -> None:
    # Kazma's install compared with its deploy (safety/install_drift): a
    # change no check stopped is said, never undone.
    from kazma_core.safety.install_drift import maintenance_check

    maintenance_check()


#: Every sweep on the 15-minute maintenance cadence, in order. A cleanup that
#: exists but is on no cadence never runs: that is how backups once went inert
#: (§15) and how swarm task history went unpruned until 2026-09-25. Add a new
#: one HERE rather than a new loop.
_MAINTENANCE_SWEEPS: tuple[tuple[str, Callable[[], None]], ...] = (
    ("commitment GC cycle", _gc_commitments),
    ("artifact GC", _gc_artifacts),
    ("gate TTL sweep", _expire_gates),
    ("gate retention", _prune_decided_gates),
    ("tool receipt retention", _prune_tool_receipts),
    ("task ledger retention", _prune_task_ledgers),
    ("model-call retention", _prune_model_calls),
    ("ended YOLO windows", _purge_ended_yolo),
    ("task queue purge", _purge_task_queue),
    ("swarm task retention", _prune_swarm_tasks),
    ("pipeline log retention", _prune_pipeline_logs),
    ("swarm approval rows", _purge_swarm_approvals),
    ("run incident retention", _run_incident_retention),
    ("chat outbox retention", _prune_chat_outbox),
    ("WAL archive", _wal_archive),
    ("checkpoint retention", _prune_checkpoints),
    ("supervisor watch", _watch_supervisor),
    ("install changes", _check_install_changes),
    ("document worker broker", _document_broker),
    ("guard dependencies", _guard_dependencies),
    ("malware signatures", _malware_signatures),
    ("dependency advisories", _dependency_advisories),
    ("model failover drill", _model_failover_drill),
    ("provider health", _provider_health),
    ("settings snapshot", _settings_snapshot),
    ("erased space keys", _destroy_erased_space_keys),
    ("invitations", _sweep_invitations),
    ("chat moves", _settle_chat_moves),
    ("file moves", _settle_file_moves),
    ("space door report", _keep_space_door_report),
    ("second lock rules", _check_second_lock_rules),
    ("forget convergence", _converge_forgets),
    ("memory vector repair", _repair_memory_vectors),
    ("memory vector codes", _fill_vector_codes),
    ("memory recovery", _recover_erased_memories),
    ("retired knowledge promotions", _retire_knowledge_promotions),
    ("memory turn reconcile", _reconcile_memory_turns),
    ("memory text fill", _fill_cut_memory_text),
    ("memory old file copies", _key_old_file_copies),
    ("memory old turn damage", _repair_old_turn_damage),
    ("memory mirror sync", _sync_memory_mirror),
    ("memory graph sync", _sync_memory_graph),
    ("memory topic summaries", _queue_topic_summaries),
    ("entity count repair", _repair_entity_counts),
    ("knowledge vector repair", _embed_knowledge_chunks),
)


async def _run_maintenance_sweeps() -> None:
    """One pass of every maintenance sweep (:func:`_run_sweeps`)."""
    await _run_sweeps(_MAINTENANCE_SWEEPS)


def _enqueue_checked(task_type: str, payload: dict[str, Any], **kw: Any) -> str | None:
    """``enqueue_task`` for the schedulers: a refused task is a WARNING and an
    ops alert (Memory audit M20 -- the result was ignored, and a broken
    ``memory_ops.db`` stopped macro sleep, backups and reconsolidation while
    health showed an empty queue)."""
    from kazma_core.memory.task_queue import enqueue_task

    tid = enqueue_task(task_type, payload, **kw)
    if tid is None:
        logger.warning("[memory_worker] the memory queue refused %s: it does not run this pass", task_type)
        from kazma_core.observability.ops_alerts import alert  # never raises

        alert("memory.enqueue_failed", "The memory queue refused a task",
              f"{task_type} could not be queued and does not run this pass; memory health shows the queue.",
              severity="warn", cooldown_s=3600.0)
    return tid


#: Each maintenance sweep's last outcome (Memory audit M20): label ->
#: last_ok_at, last_failed_at, consecutive failures, last error. Health shows it.
_SWEEP_STATE: dict[str, dict[str, Any]] = {}
#: A locked or busy database is retried quietly this many passes, then WARNING.
_BUSY_PASSES_BEFORE_WARNING = 3


def sweep_health() -> dict[str, dict[str, Any]]:
    """The maintenance sweeps' last outcomes, for memory health."""
    return {label: dict(state) for label, state in _SWEEP_STATE.items()}


async def _run_sweeps(sweeps: tuple[tuple[str, Callable[[], None]], ...]) -> None:
    """Run each of *sweeps* once, each in a thread and isolated: one that
    fails is logged and the others still run.

    At WARNING: a sweep that fails every pass is a feature that is off, and
    at DEBUG nobody would see it (the lesson of the Knowledge Library's
    meaning search, off from 2026-07-31 to 2026-09-26 behind one debug line).
    A locked or busy database is INFO for its first passes and WARNING from
    the third in a row. Each outcome is recorded for health (``sweep_health``).

    The cadence keeps running while Postgres is away (most sweeps are SQLite,
    and the supervisor watch must not stop with the database). A sweep that
    fails then is waiting for the database: DEBUG, not counted against it,
    and recorded as ``waiting_for_database`` (plan A3: one WARNING for the
    outage, from ``db.availability``, never one per sweep per pass).
    """
    from kazma_core.db import availability
    from kazma_core.memory.sweep_cursors import SWEEPS as _BUDGETS

    for label, sweep in sweeps:
        state = _SWEEP_STATE.setdefault(label, {"last_ok_at": None, "last_failed_at": None,
                                                "consecutive_failures": 0, "last_error": None})
        started = time.monotonic()
        try:
            await asyncio.to_thread(sweep)
        except Exception as exc:
            if availability.note_failure("maintenance", exc) or availability.is_away():
                state["waiting_for_database"] = True
                state["last_failed_at"] = time.time()
                state["last_error"] = f"waits for the database: {type(exc).__name__}"
                logger.debug("[memory_worker] %s waits for the database", label, exc_info=True)
                continue
            state["consecutive_failures"] += 1
            state["last_failed_at"] = time.time()
            state["last_error"] = f"{type(exc).__name__}: {exc}"[:300]
            busy = isinstance(exc, sqlite3.OperationalError) and any(
                word in str(exc).lower() for word in ("locked", "busy"))
            if busy and state["consecutive_failures"] < _BUSY_PASSES_BEFORE_WARNING:
                logger.info("[memory_worker] %s: the database is busy (pass %d); retried next pass",
                            label, state["consecutive_failures"])
            else:
                logger.warning("[memory_worker] %s failed (%d pass(es) in a row)", label,
                               state["consecutive_failures"], exc_info=True)
        else:
            state["consecutive_failures"] = 0
            state["last_ok_at"] = time.time()
            state.pop("waiting_for_database", None)
        finally:
            # Each memory sweep's budget (part H, F15: memory/sweep_cursors.py):
            # the pass's time is kept, and a pass over it is said.
            took = round(time.monotonic() - started, 3)
            state["last_seconds"] = took
            budget = _BUDGETS.get(label)
            if budget is not None:
                state["budget_seconds"] = budget.seconds
                if took > budget.seconds:
                    state["over_budget"] = int(state.get("over_budget") or 0) + 1
                    logger.warning("[memory_worker] %s took %.1f s; its budget is %.0f s (%d time(s))",
                                   label, took, budget.seconds, state["over_budget"])


def _start_commitment_gc_scheduler() -> None:
    """Run the commitment TTL/GC cycle every ~15 min (plan §3.9).

    ``run_gc_cycle`` does sweep_expired (rule 1) + enforce_all_pending_caps
    (rule 6) + delete_retained (rules 3+4). All three are lightweight SQL
    passes on the ops DB and idempotent, so this runs in this loop (no
    durable-queue overhead, unlike the heavy backup/export path) -- each
    pass in a thread, never on the event loop itself. Without this scheduler,
    expired pending commitments would accumulate forever even though the sweep
    logic exists — the same "scheduler existed but nothing called it" gap that
    once left backups inert (AGENTS.md §15B). Failures are logged and the
    cadence continues. Every sweep on this cadence is in ``_MAINTENANCE_SWEEPS``.
    """
    try:
        import asyncio

        asyncio.get_running_loop()
    except RuntimeError:
        logger.debug("[memory_worker] no loop — commitment GC scheduler deferred")
        return

    async def _loop() -> None:
        # The forget journal at once: a memory database restored from an
        # older copy must not show forgotten turns until the first sweep
        # (Memory audit M10). The rest shortly after boot.
        from kazma_core.shutdown import sleep_or_shutdown

        await _run_sweeps((("forget convergence at boot", _converge_forgets),))
        if await sleep_or_shutdown(90):  # first sweep shortly after boot
            return
        while True:
            await _run_maintenance_sweeps()
            if await sleep_or_shutdown(_COMMITMENT_GC_INTERVAL_MINUTES * 60):
                return

    try:
        _t = spawn_background(_loop(), name="memory-scheduler:maintenance", never_completes=True)
        _scheduler_tasks.add(_t)
        _t.add_done_callback(_scheduler_tasks.discard)
        logger.info(
            "[memory_worker] commitment GC scheduler started (every %dm)",
            _COMMITMENT_GC_INTERVAL_MINUTES,
        )
    except Exception:
        logger.debug("[memory_worker] could not start commitment GC scheduler", exc_info=True)


def _start_reconsolidation_scheduler() -> None:
    """Enqueue global_reconsolidation every 24h (offset from backup)."""
    try:
        import asyncio

        asyncio.get_running_loop()
    except RuntimeError:
        logger.debug("[memory_worker] no loop — reconsolidation scheduler deferred")
        return

    async def _loop() -> None:
        from kazma_core.db import availability
        from kazma_core.observability.cadence import seconds_until_due, stamp_run
        from kazma_core.shutdown import sleep_or_shutdown

        interval = _RECONSOLIDATION_INTERVAL_HOURS * 3600
        while True:
            # Before the stamp is read too: an unreadable stamp means "due".
            if await availability.wait_while_away():
                return
            # Counted from the last run (FA-149); 180 s after boot when due,
            # offset from the backup so they don't stampede the disk.
            wait = await asyncio.to_thread(seconds_until_due, _RECONSOLIDATION_CADENCE_KEY, interval, settle_s=180)
            if await sleep_or_shutdown(wait):
                return
            if await availability.wait_while_away():
                return
            # Fan dedup/re-embed over every memory tenant (off the loop: FA-150).
            if await _queue_per_tenant("reconsolidation", "global_reconsolidation",
                                       {"max_merges": 50, "reembed_limit": 100}):
                await asyncio.to_thread(stamp_run, _RECONSOLIDATION_CADENCE_KEY)
                logger.debug("[memory_worker] enqueued global_reconsolidation")
            elif await sleep_or_shutdown(_FANOUT_RETRY_S):
                return

    try:
        _t = spawn_background(_loop(), name="memory-scheduler:reconsolidation", never_completes=True)
        _scheduler_tasks.add(_t)
        _t.add_done_callback(_scheduler_tasks.discard)
        logger.info(
            "[memory_worker] reconsolidation scheduler started (every %dh)",
            _RECONSOLIDATION_INTERVAL_HOURS,
        )
    except Exception:
        logger.debug(
            "[memory_worker] could not start reconsolidation scheduler", exc_info=True
        )


# A backup younger than this makes the boot-time sweep redundant.
_FRESH_BACKUP_HOURS = 6.0


def _pg_dump_is_stale() -> bool:
    """True when Postgres backups are on and the newest dump is missing or old.

    Separate from :func:`_backup_ran_recently` on purpose: that one reads the
    universal backup, which keeps succeeding when only the dump is broken.
    Blocking-free apart from a directory listing.
    """
    import time as _time

    from kazma_core.db.pg_backup import latest_pg_backup, pg_backup_enabled

    if not pg_backup_enabled():
        return False
    newest = latest_pg_backup()
    if newest is None:
        return True
    return (_time.time() - newest.stat().st_mtime) >= _FRESH_BACKUP_HOURS * 3600


def _newest_backup_age_s() -> float | None:
    """Seconds since the newest universal backup finished, or None when there
    is none -- or its age cannot be read (unknown age means "take one").

    Read from the newest generation directory on disk rather than tracked
    state, so it stays correct across restarts -- which is precisely the
    case it exists for.
    """
    try:
        import time as _time
        from pathlib import Path

        from kazma_core.paths import data_dir

        newest = 0.0
        base = Path(data_dir()) / "backups" / "universal"
        for child in base.glob("1*"):
            if child.is_dir():
                newest = max(newest, child.stat().st_mtime)
        if not newest:
            return None
        return max(0.0, _time.time() - newest)
    except Exception:
        return None  # unknown age -> take the backup; never skip on doubt


def _backup_ran_recently() -> bool:
    """True when a universal backup completed within _FRESH_BACKUP_HOURS."""
    age = _newest_backup_age_s()
    return age is not None and age < _FRESH_BACKUP_HOURS * 3600


def _seconds_until_backup_due() -> float:
    """After a skipped boot sweep: wait until the newest backup is one
    interval old, not a whole interval from boot.

    Waiting the whole interval from every boot meant a server reloaded more
    often than every six hours kept postponing its backup: on the live
    install the newest was over nine hours old on 2026-09-28.
    """
    age = _newest_backup_age_s()
    if age is None:
        return 60.0
    return max(60.0, _BACKUP_EXPORT_INTERVAL_HOURS * 3600 - age)


def register_backup_export_handlers() -> None:
    """Register the native-backup and nightly-export queue handlers (idempotent).

    Each handler wraps the corresponding best-effort routine in
    :mod:`kazma_core.memory.backup` / :mod:`kazma_core.memory.export` and
    returns ``True`` on success / ``False`` on failure so the durable queue
    retries up to ``max_attempts`` before dead-lettering.
    """
    global _backup_export_registered
    if _backup_export_registered:
        return
    from kazma_core.memory.task_queue import register_handler

    register_handler("native_backup", _handle_native_backup)
    register_handler("nightly_export", _handle_nightly_export)
    register_handler("native_pg_backup", _handle_native_pg_backup)
    register_handler("native_pg_offsite", _handle_native_pg_offsite)
    register_handler("restic_maintenance", _handle_restic_maintenance)
    register_handler("connector_health", _handle_connector_health)
    register_handler("universal_backup", _handle_universal_backup)
    _backup_export_registered = True
    logger.info("[memory_worker] backup/export task handlers registered")


async def _handle_native_backup(payload: dict[str, Any]) -> bool:
    """Run one native ``sqlite3.backup()`` sweep of both memory DBs.

    Also performs a consistent document-store backup (documents.db + the
    referenced content-addressed tree) so the document platform is covered by
    the same nightly cadence. The universal backup (ALL DBs + assets + PG)
    is a SEPARATE task (``universal_backup``) so this handler stays fast.
    """
    try:
        from kazma_core.memory.backup import perform_native_backups

        retention = int(payload.get("retention", 10))
        # sqlite3.backup() of both memory DBs: seconds of disk I/O, off the
        # loop (a loop-stall dump caught _backup_one on it, 2026-09-13).
        written = await asyncio.to_thread(perform_native_backups, retention=retention)
        logger.info("[memory_worker] native_backup done: %d file(s)", len(written))
    except Exception as exc:
        logger.warning("[memory_worker] native_backup handler failed", exc_info=True)
        return failed_because(f"The memory backup failed ({type(exc).__name__}); the details are in kazma.log.")
    # Document store backup is independent — a failure here must not fail the
    # memory backup that already succeeded.
    try:
        from kazma_core.documents.backup import perform_document_backup

        report = await asyncio.to_thread(
            perform_document_backup,
            retention=max(1, int(payload.get("retention", 10)) // 2),
        )
        if report.get("ok"):
            logger.info(
                "[memory_worker] document backup done: %s blob(s)",
                report.get("copied_blobs", report.get("skipped", 0)),
            )
        else:
            # A backup that ran and did not verify has no "error": say what
            # its verification found (a damaged or missing file by name).
            verification = report.get("verification") or {}
            logger.warning(
                "[memory_worker] document backup failed: %s",
                report.get("error") or {key: verification.get(key) for key in
                                        ("corrupt", "missing", "invalid_inventory") if verification.get(key)},
            )
    except Exception:
        logger.warning("[memory_worker] document backup failed", exc_info=True)
    return True


async def _handle_universal_backup(payload: dict[str, Any]) -> bool:
    """Run the universal backup (ALL DBs + assets + Postgres) as its own task.

    Separated from _handle_native_backup so the memory+document backup stays
    fast (<300s) and doesn't trigger the durable queue's processing-reclaim
    (which was re-enqueuing every 5 min and causing duplicate backups).
    """
    try:
        import asyncio as _aio

        from kazma_core.backup.universal import perform_universal_backup

        result = await _aio.to_thread(perform_universal_backup, trigger="auto")
        if result.get("ok"):
            logger.info(
                "[memory_worker] universal_backup done: %d DBs, %.1f MB",
                result.get("databases_ok", 0),
                result.get("total_size_mb", 0),
            )
        elif result.get("backup_dir"):
            # It ran and is incomplete (audit 2026-10-26 AUD-021): said, not
            # retried -- the copy and its alert already happened.
            logger.warning("[memory_worker] universal_backup incomplete: %s", result.get("error", ""))
        else:
            logger.debug("[memory_worker] universal_backup skipped: %s", result.get("error", ""))
        return True
    except Exception:
        logger.warning("[memory_worker] universal_backup failed", exc_info=True)
        return True  # never fail the queue on backup errors


async def _handle_nightly_export(payload: dict[str, Any]) -> bool:
    """Run one nightly JSONL + GraphML export of the cognitive state."""
    try:
        from kazma_core.memory.export import export_nightly_snapshots

        tenant_id = str(payload.get("tenant_id", "default"))
        written = await asyncio.to_thread(export_nightly_snapshots, tenant_id=tenant_id)
        failed = list(getattr(written, "failed", []))
        if failed:
            # A failed piece is a failed export (Memory audit M20): the queue
            # retries it, then keeps it as a dead letter.
            logger.warning("[memory_worker] nightly_export of %s incomplete: %s", tenant_id, ", ".join(failed))
            return failed_because(f"The nightly export left out: {', '.join(failed)}.")
        logger.info("[memory_worker] nightly_export done: %d file(s)", len(written))

        # M-04 guard: nightly mirror-drift assertion (audit
        # AUDIT_MEMORY_SYSTEM_2026-08-24). Tombstone propagation should keep
        # this at zero; a non-zero count means dead facts are live in the
        # shared-state mirror and role=primary cutover would resurrect them.
        try:
            import sqlite3 as _sq

            from kazma_core.memory.state_backend import mirror_drift_summary
            from kazma_core.paths import primary_memory_db

            def _drift() -> dict[str, Any]:
                conn = _sq.connect(primary_memory_db(), timeout=10)
                conn.row_factory = _sq.Row
                try:
                    return mirror_drift_summary(conn)
                finally:
                    conn.close()

            drift = await asyncio.to_thread(_drift)  # connect + scan: off the loop
            if drift.get("only_in_mirror") or drift.get("dead_mismatch"):
                logger.warning(
                    "[memory_worker] MIRROR DRIFT detected — run "
                    "scripts/reconcile_memory_mirror.py: %s", drift,
                )
        except Exception:
            logger.debug("[memory_worker] mirror drift check skipped", exc_info=True)
        return True
    except Exception as exc:
        logger.warning("[memory_worker] nightly_export handler failed", exc_info=True)
        return failed_because(f"The nightly export failed ({type(exc).__name__}); the details are in kazma.log.")


async def _handle_connector_health(payload: dict[str, Any]) -> bool:
    """Probe connector credentials and warn before they expire."""
    try:
        from kazma_core.observability.connector_health import check_connectors

        results = await check_connectors()
        logger.info(
            "[memory_worker] connector health: %s",
            [st.as_dict() for st in results],
        )
        return True
    except Exception:
        logger.warning("[memory_worker] connector health failed", exc_info=True)
        return True  # a health check must not retry-storm


async def _handle_restic_maintenance(payload: dict[str, Any]) -> bool:
    """Apply retention and verify the restic repositories.

    Retention here is time-based (24 hourly / 30 daily / 8 weekly / 12
    monthly, grouped by kind -- see restic_repo.FORGET_GROUP_BY) rather
    than the count-based rule the legacy generations use. "Keep the last
    30" is thirty days or thirty hours depending on how often the loop
    happened to run, which is not a recovery guarantee.

    ``check`` is metadata-only on this cadence. Reading every pack would
    verify against bit rot but costs a full read of the repository; that
    belongs on a slower schedule than nightly.

    Self-disabling and non-retrying: an install without restic, or without
    a passphrase, is not a failure the durable queue should keep retrying.
    """
    try:
        import asyncio

        from kazma_core.backup.restic_repo import (
            check,
            ensure_password,
            forget_prune,
            repo_paths,
            restic_available,
            unlock_stale,
        )

        # Each of these reads settings or the vault (a Postgres round trip)
        # and may run restic itself: off the loop. A read here on the loop,
        # waiting for a pool connection while Postgres was away (a Docker
        # Desktop update), was one of the stalls that restarted Kazma on
        # 2026-09-28.
        # A drill of the encrypted cloud copy that a stop cut short left a
        # whole restored backup (vault and .env) in the temp folder.
        from kazma_core.backup.restore_drill import sweep_drill_leftovers

        await asyncio.to_thread(sweep_drill_leftovers)
        if not await asyncio.to_thread(restic_available):
            return True
        password, _ = await asyncio.to_thread(ensure_password)
        if not password:
            return True

        for name, repo in (await asyncio.to_thread(repo_paths)).items():
            if not repo:
                continue
            # Clear locks whose owner is gone BEFORE anything else. A killed
            # restic leaves an exclusive lock, and every later backup then
            # fails with "repository is already locked" while the schedule
            # keeps reporting success -- silent, and worse than any disk leak.
            await asyncio.to_thread(unlock_stale, repo, password)
            if name == "folder":
                # The folder the owner chose keeps its own count
                # (backups.folder.keep: the newest N of each kind; 0 keeps all).
                from kazma_core.backup.folder_copy import keep_policy

                policy = await asyncio.to_thread(keep_policy)
                pruned = (await asyncio.to_thread(forget_prune, repo, password, policy)
                          if policy is not None else None)
            elif name == "cloud":
                # The encrypted cloud copy keeps the cloud copies' count
                # (backups.offsite.keep) of each kind, and always the newest
                # complete backup (encrypted_cloud.snapshots_to_forget).
                from kazma_core.backup.encrypted_cloud import apply_retention

                pruned = await asyncio.to_thread(apply_retention, repo, password)
            else:
                pruned = await asyncio.to_thread(forget_prune, repo, password)
            if pruned is not None and pruned.interrupted:
                logger.info("[memory_worker] restic %s: %s", name, pruned.error[:200])
                continue
            if pruned is not None and not pruned.ok:
                logger.warning("[memory_worker] restic forget %s: %s",
                               name, pruned.error[:200])
                continue
            verified = await asyncio.to_thread(check, repo, password)
            if verified.interrupted:
                # Kazma's own stop, not the repository: no alert (2026-11-12).
                logger.info("[memory_worker] restic %s: %s", name, verified.error[:200])
                continue
            if not verified.ok:
                logger.error("[memory_worker] restic check FAILED for %s: %s",
                             name, verified.error[:200])
                await asyncio.to_thread(_alert_repo_unhealthy, name, verified.error)
                continue
            # Logged on success on purpose (AGENTS.md §27C): this spoke only
            # on failure, so the weekly report could not tell a maintenance
            # that ran clean 23 times from one that never ran.
            logger.info("[restic] maintenance ok: %s (forget --prune, check)", name)
        return True
    except Exception:
        logger.warning("[memory_worker] restic maintenance failed", exc_info=True)
        return True  # never retry-storm on a maintenance task


def _enqueue_pg_offsite_retry(path: Any) -> None:
    """Queue another copy of an existing dump. Does not run pg_dump."""
    try:
        _enqueue_checked("native_pg_offsite", {"path": str(path)})
    except Exception:
        logger.warning("[memory_worker] could not queue pg offsite retry", exc_info=True)


def _alert_pg_offsite(failed: list[str]) -> None:
    """Say which copy of a Postgres dump failed. The offsite copy is the one
    that survives the machine: critical. The local copy alone is a warning,
    worded as local -- "Postgres offsite copy failed" for the local repository
    sent the owner looking at a copy that had succeeded (2026-11-20)."""
    try:
        from kazma_core.observability.ops_alerts import alert

        if any(name != "local" for name in failed):
            alert(
                "backup.pg_offsite",
                "Postgres offsite copy failed",
                "Destinations still missing this dump: " + ", ".join(failed)
                + ". The copy is tried again; restic's answer is in kazma.log.",
                severity="critical",
            )
        else:
            alert(
                "backup.pg_local_copy",
                "The Postgres dump was not copied into the local repository",
                "The offsite copy is not affected. The local restic repository refused the dump; "
                "the copy is tried again, and restic's answer is in kazma.log.",
                severity="warn",
            )
    except Exception:
        logger.debug("[memory_worker] pg offsite alert failed", exc_info=True)


async def _handle_native_pg_offsite(payload: dict[str, Any]) -> bool:
    """Retry restic copies of one dump file. False keeps the task pending."""
    from pathlib import Path

    from kazma_core.backup.restic_repo import configured_repos

    raw = str((payload or {}).get("path") or "")
    path = Path(raw)
    if not await asyncio.to_thread(configured_repos):
        # Nothing to copy into: restic is not set up here. A task queued
        # before that was known (or by an older build) ends, not retried.
        logger.info("[memory_worker] pg offsite copy: no restic repository is set up; "
                    "the dump stays in %s", path.parent)
        return True
    if not path.is_file():
        await asyncio.to_thread(_alert_pg_offsite, ["missing-file"])
        return failed_because(f"The Postgres dump {path.name} is no longer on disk, so it cannot be copied.")
    failed = await asyncio.to_thread(_snapshot_pg_to_restic, path)
    if failed:
        await asyncio.to_thread(_alert_pg_offsite, failed)
        return failed_because(f"The Postgres dump was not copied into: {', '.join(failed)}. restic's "
                              "answer is in kazma.log; the copy is tried again.")
    logger.info("[memory_worker] pg offsite copy done: %s", path.name)
    return True


def _alert_repo_unhealthy(name: str, error: str) -> None:
    """A repository that fails `check` is a backup you do not have."""
    try:
        from kazma_core.observability.ops_alerts import alert

        alert(
            "backup.restic_check_failed",
            f"The {name} backup repository failed verification.",
            f"{error[:250]} Snapshots in this repository may not restore. "
            "Investigate before relying on it.",
            severity="critical",
        )
    except Exception:
        logger.debug("[memory_worker] restic alert failed", exc_info=True)


def _snapshot_pg_to_restic(path: Any) -> list[str]:
    """Copy the dump into each configured restic repo.

    Returns the destination names that failed. An empty list means every
    configured destination accepted the file, or restic is not set up here
    (``restic_repo.configured_repos``: a fresh install's default local path
    is no destination). A missing password or a rejected upload is a
    failure. The caller retries those copies without running ``pg_dump``
    again.
    """
    failed: list[str] = []
    try:
        from kazma_core.backup.restic_repo import (
            backup,
            configured_repos,
            ensure_password,
            restic_available,
        )

        paths = configured_repos()
        if not paths:
            return []
        if not restic_available():
            logger.warning("[memory_worker] pg dump not copied: restic is not installed")
            return sorted(paths)
        password, _ = ensure_password()
        if not password:
            from kazma_core.backup.restic_repo import alert_missing_password

            alert_missing_password("memory worker pg dump")
            return sorted(paths)
        for name, repo in paths.items():
            res = backup(repo, password, [str(path)], tags=["kazma", "pg"])
            if res.ok:
                logger.info("[memory_worker] pg dump snapshotted to %s", name)
            else:
                logger.warning("[memory_worker] pg dump -> %s failed: %s",
                               name, res.error[:200])
                failed.append(name)
    except Exception:
        logger.warning("[memory_worker] pg restic snapshot failed", exc_info=True)
        return failed or ["snapshot"]
    return failed


async def _handle_native_pg_backup(payload: dict[str, Any]) -> bool:
    """Run one nightly pg_dump of the Postgres shared-state tables.

    Self-disabling: returns True (success/no-op) when Kazma is not on
    Postgres or the ``backups.pg.enabled`` kill-switch is off — the durable
    queue must not retry a deliberately-disabled task. The dump itself runs
    in a worker thread (pg_dump is a blocking subprocess).
    """
    try:
        import asyncio

        from kazma_core.db.pg_backup import perform_pg_backup, pg_backup_enabled

        if not await asyncio.to_thread(pg_backup_enabled):  # a settings read (audit 2026-10-26 AUD-111)
            return True  # not on Postgres / kill-switched — nothing to do
        path = await asyncio.to_thread(perform_pg_backup)
        if path is not None:
            failed = await asyncio.to_thread(_snapshot_pg_to_restic, path)
            if failed:
                await asyncio.to_thread(_enqueue_pg_offsite_retry, path)
                await asyncio.to_thread(_alert_pg_offsite, failed)
        if path is None:
            from kazma_core.db.pg_backup import last_pg_backup_failure, last_pg_backup_interrupted

            if last_pg_backup_interrupted():
                # Kazma's own stop ended pg_dump (a reload): nothing to page.
                logger.info("[memory_worker] native_pg_backup interrupted by Kazma's stop; it runs again")
                return failed_because("Kazma's own stop ended the Postgres dump; it runs again.")
            reason = last_pg_backup_failure()
            logger.warning("[memory_worker] native_pg_backup produced no dump: %s", reason)
            try:
                from kazma_core.observability.ops_alerts import alert

                # Say WHY. "produced no dump" alone sent the operator asking;
                # the cause was one line in a traceback in kazma.log.
                await asyncio.to_thread(
                    alert,
                    "backup.pg_dump",
                    "Postgres dump failed",
                    "native_pg_backup produced no dump"
                    + (f": {reason[:300]}" if reason else " (see kazma.log)"),
                    severity="critical",
                )
            except Exception:
                logger.debug("[memory_worker] pg dump alert failed", exc_info=True)
            # A real failure: the queue retries it.
            return failed_because("The Postgres dump was not made"
                                  + (f": {reason[:300]}" if reason else " (see kazma.log)"))
        logger.info("[memory_worker] native_pg_backup done: %s", path.name)
        return True
    except Exception as exc:
        logger.warning("[memory_worker] native_pg_backup handler failed", exc_info=True)
        try:
            from kazma_core.observability.ops_alerts import alert

            await asyncio.to_thread(
                alert,
                "backup.pg_dump",
                "Postgres dump failed",
                "native_pg_backup raised",
                severity="critical",
            )
        except Exception:
            logger.debug("[memory_worker] pg dump alert failed", exc_info=True)
        return failed_because(f"The Postgres dump failed ({type(exc).__name__}); the details are in kazma.log.")
