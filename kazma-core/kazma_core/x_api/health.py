"""Bounded, text-free X health and acknowledged incident transition notices."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)
_lock = threading.Lock()
_cycles: dict[str, dict[str, Any]] = {}


#: What each loop is called in its notice.
_LOOP_NAMES = {"mentions": "mentions polling", "scheduler": "post scheduler"}

#: The outage mark of a loop paged "is failing" (``x.loop:<name>``). The page
#: promises one message when the loop recovers; the mark keeps that promise
#: across a restart (:mod:`kazma_core.observability.outage_pages`).
_PAGE_PREFIX = "x.loop:"


def _health_card(name: str, transition: str, failures: int, error: str) -> str:
    """The [Ops] card for a loop that started failing or recovered.

    It said "X mentions loop failed. Inspect X Studio health and the X
    operations runbook." -- no heading, no severity, no cause; live
    2026-10-28 the cause was X's API not answering.
    """
    from kazma_core.observability.alert_card import format_operator_card

    what = _LOOP_NAMES[name]
    if transition == "recovered":
        return format_operator_card("Ops", "success", f"X {what} recovered", "It works again; no action needed.")
    cause = f"Last error: {error[:300]}" if error else "The error is in Kazma's log."
    return format_operator_card(
        "Ops", "warn", f"X {what} is failing",
        f"{failures} runs in a row failed. {cause}\n"
        "Kazma keeps trying and sends one message when it recovers. Details: X Studio health.")


def record_cycle(
    name: str, *, success: bool, interval: float, error: str = "",
    pages: int | None = None, rate_limited: bool = False,
) -> None:
    """Run off-loop. Three consecutive failures alert once, recovery once.

    ``error`` is the failed run's cause, one line; the failure notice names it.
    A rate limit is recorded and does not count toward that incident.
    """
    if name not in ("mentions", "scheduler"):
        raise ValueError("Unknown X loop.")
    from kazma_core.observability.outage_pages import (
        note_outage_page,
        outage_page_owed,
        settle_outage_page,
    )

    now = time.time()
    if rate_limited:
        with _lock:
            previous = _cycles.get(name) or {}
            kept_pages = previous.get("pages_read", 0) if pages is None else pages
            _cycles[name] = {
                "last_cycle_at": now,
                "last_success_at": previous.get("last_success_at"),
                "failures": previous.get("failures", 0),
                "incident": bool(previous.get("incident", False)),
                "last_monotonic": time.monotonic(),
                "interval": interval,
                "successful_cycles": previous.get("successful_cycles", 0),
                "last_error": str(error or "")[:300],
                "last_429_at": now,
                "pages_read": kept_pages,
            }
        return
    with _lock:
        first = name not in _cycles
    # The first run of this process takes over a page an earlier one sent and
    # never followed with its recovery: still failing pages nothing, and the
    # next success says the loop recovered.
    owed = outage_page_owed(_PAGE_PREFIX + name) if first else None
    with _lock:
        previous = _cycles.get(name) or ({"incident": True} if owed else {})
        failures = 0 if success else previous.get("failures", 0) + 1
        incident = previous.get("incident", False)
        transition = ("recovered" if success else "failed") if (success and incident) or (failures >= 3 and not incident) else ""
        kept_pages = previous.get("pages_read", 0) if pages is None else pages
        _cycles[name] = {"last_cycle_at": now, "last_success_at": now if success else previous.get("last_success_at"),
                         "failures": failures, "incident": failures >= 3 or (incident and not success),
                         "last_monotonic": time.monotonic(), "interval": interval,
                         "successful_cycles": previous.get("successful_cycles", 0) + int(success),
                         "last_error": "" if success else str(error or "")[:300],
                         "last_429_at": previous.get("last_429_at"),
                         "pages_read": kept_pages}
    if transition:
        from kazma_core.x_api.notifications import enqueue
        from kazma_core.x_api.publication_store import get_publication_store

        try:
            with get_publication_store()._connection(transaction=True) as conn:
                enqueue(conn, tenant="default", key=f"health:{name}:{transition}:{now}",
                        message=_health_card(name, transition, failures, error))
        except (sqlite3.Error, OSError, RuntimeError):
            logger.exception("X health incident notice could not be persisted")
            return
        if transition == "failed":
            note_outage_page(_PAGE_PREFIX + name, since=now, cause=str(error or "")[:300])
        else:
            settle_outage_page(_PAGE_PREFIX + name)


def _loop_health(name: str, task: Any) -> dict[str, Any]:
    with _lock:
        result = dict(_cycles.get(name, {}))
    running = task is not None and not task.done()
    mark = result.pop("last_monotonic", None)
    result["running"] = running
    result["stale"] = bool(running and mark is not None and time.monotonic() - mark > max(120, result.get("interval", 30) * 2))
    result["observed"] = mark is not None
    return result


#: Skip reasons that are a routing hold, not a rail. Counted apart so the
#: next change can see them. The text is Kazma's own sentence, truncated.
_NEEDS_REVIEW_PREFIXES = (
    "A matching subject excludes",
    "Multiple subject cards match",
    "This subject has contextual scope",
)
_HISTOGRAM_STATUSES = ("skipped", "failed", "awaiting_approval")
_REASON_CAP = 12
_REASON_CHARS = 160


def _skip_histogram(tenant: str) -> dict[str, Any]:
    """Counts of the skip classes in ``x_replies``. Not a new store.

    Reasons are Kazma's own sentences, truncated. Draft text is not read.
    """
    from kazma_core.x_api.reply_store import get_reply_store

    store = get_reply_store()
    with store._lock:
        conn = store._connect()
        try:
            rows = conn.execute(
                "SELECT status, reason, COUNT(*) AS n FROM x_replies "
                "WHERE tenant_id = ? AND status IN ('skipped', 'failed', 'awaiting_approval') "
                "GROUP BY status, reason",
                (tenant,),
            ).fetchall()
        finally:
            conn.close()
    statuses = {name: 0 for name in _HISTOGRAM_STATUSES}
    needs_review = 0
    reasons: dict[str, int] = {}
    for row in rows:
        status = str(row["status"])
        count = int(row["n"])
        if status in statuses:
            statuses[status] += count
        reason = str(row["reason"] or "").strip()
        if not reason:
            continue
        if reason.startswith(_NEEDS_REVIEW_PREFIXES):
            needs_review += count
        short = reason[:_REASON_CHARS]
        reasons[short] = reasons.get(short, 0) + count
    top = sorted(reasons.items(), key=lambda item: (-item[1], item[0]))[:_REASON_CAP]
    return {
        "statuses": statuses,
        "needs_review": needs_review,
        "reasons": [{"reason": reason, "count": count} for reason, count in top],
    }


def _reply_metrics(tenant: str) -> dict[str, Any]:
    from kazma_core.x_api.reply_store import get_reply_store

    store = get_reply_store()
    with store._lock:
        conn = store._connect()
        try:
            states = {row["status"]: row["n"] for row in conn.execute("SELECT status, COUNT(*) AS n FROM x_replies WHERE tenant_id = ? GROUP BY status", (tenant,))}
            notices = conn.execute("SELECT COUNT(*) AS n, MIN(created_at) AS oldest FROM x_notification_outbox WHERE tenant_id = ? AND delivered_at IS NULL AND next_attempt < 1000000000000", (tenant,)).fetchone()
            usage = conn.execute("SELECT SUM(json_extract(decision_json, '$.usage.calls')) AS calls, SUM(json_extract(decision_json, '$.usage.output_tokens')) AS tokens, "
                                 "SUM(json_extract(decision_json, '$.usage.missing_usage')) AS missing, SUM(json_extract(decision_json, '$.usage.failed_calls')) AS failures "
                                 "FROM x_replies WHERE tenant_id = ? AND json_valid(decision_json)", (tenant,)).fetchone()
            checks = {row["verdict"]: row["n"] for row in conn.execute("SELECT json_extract(checks.value, '$.verdict') AS verdict, COUNT(*) AS n "
                       "FROM x_replies, json_each(CASE WHEN json_valid(decision_json) THEN json_extract(decision_json, '$.checks') ELSE '[]' END) AS checks "
                       "WHERE tenant_id = ? AND checks.type = 'object' GROUP BY verdict", (tenant,)) if row["verdict"] in ("pass", "fail", "unknown")}
            return {"states": states, "pending_notifications": notices["n"], "oldest_notification_at": notices["oldest"],
                    "model_calls": usage["calls"] or 0, "output_tokens": usage["tokens"] or 0,
                    "missing_usage": usage["missing"] or 0, "failed_calls": usage["failures"] or 0, "verification_verdicts": checks}
        finally:
            conn.close()


def health_snapshot() -> dict[str, Any]:
    from kazma_core.x_api.acceptance import BEHAVIORS
    from kazma_core.x_api.capabilities import media_capability
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.entitlement import load_entitlements
    from kazma_core.x_api.filtered_stream import filtered_stream_status
    from kazma_core.x_api.mentions_fire import get_mentions_task
    from kazma_core.x_api.ownership import x_tenant_id
    from kazma_core.x_api.publication_store import get_publication_store
    from kazma_core.x_api.scheduled_fire import get_scheduled_x_task

    cfg, tenant = get_x_config(), x_tenant_id()
    replies = _reply_metrics(tenant)
    replies["skip_histogram"] = _skip_histogram(tenant)
    store = get_publication_store()
    publication = store.summary(tenant_id=tenant, account_id=cfg.account_id)
    with store._connection() as conn:
        repairs = conn.execute("SELECT MIN(created_at) FROM x_projection_outbox WHERE tenant_id = ? AND done_at IS NULL", (tenant,)).fetchone()[0]
        lag = conn.execute("SELECT MAX(published_at - due_at) FROM x_operations WHERE tenant_id = ? AND origin = 'schedule' AND state = 'published'", (tenant,)).fetchone()[0]
    return {"measured_at": time.time(), "loops": {"mentions": _loop_health("mentions", get_mentions_task()),
                "scheduler": _loop_health("scheduler", get_scheduled_x_task())},
            "publication": {**publication, "oldest_repair_at": repairs, "max_schedule_lateness_s": lag},
            "replies": replies,
            "capabilities": {"account_verified": bool(cfg.account_id), "transport_enabled": cfg.can_post(),
                             "write_access": "not_attested_by_account_read", "media": media_capability(),
                             "analytics": "disabled_pending_capability_verification"},
            "entitlements": load_entitlements(),
            "filtered_stream": filtered_stream_status(),
            "reply_behaviors": list(BEHAVIORS),
            "scope": "tenant counters; process loop heartbeats; mentions loop serves default tenant"}
