"""Build the operator's daily view from local X receipts and active conversations."""

from __future__ import annotations

import logging
import sqlite3
import time
from collections import Counter
from contextlib import closing
from typing import Any

from kazma_core.x_api.ownership import x_tenant_id

logger = logging.getLogger(__name__)


def _editorial(conn: sqlite3.Connection, tenant: str, since: float, at: float) -> dict[str, Any]:
    """Count human decisions separately from the most recent draft of each visible interaction."""
    reviews = conn.execute(
        """SELECT COUNT(*) FILTER (WHERE h.event = 'approved') AS approved,
                  COUNT(*) FILTER (WHERE h.event = 'denied') AS denied,
                  COUNT(*) FILTER (WHERE h.event = 'retry_requested') AS retried,
                  COUNT(*) FILTER (WHERE h.event = 'resolved') AS resolved
             FROM x_reply_history AS h JOIN x_replies AS r
               ON r.tenant_id = h.tenant_id AND r.summon_id = h.summon_id
            WHERE h.tenant_id = ? AND h.created_at BETWEEN ? AND ? AND r.archived_at IS NULL""",
        (tenant, since, at),
    ).fetchone()
    drafts = conn.execute(
        """WITH decisions AS (
               SELECT CASE WHEN json_valid(decision_json) THEN decision_json ELSE '{}' END AS d,
                      status, created_at, updated_at
                 FROM x_replies WHERE tenant_id = ? AND archived_at IS NULL AND created_at BETWEEN ? AND ?
           )
           SELECT COUNT(*) FILTER (WHERE status = 'posted') AS answered,
                  ROUND(AVG(updated_at - created_at) FILTER (WHERE status = 'posted' AND updated_at >= created_at))
                      AS mean_seconds,
                  COUNT(*) FILTER (WHERE json_extract(d, '$.informative_miss') = 1) AS gaps,
                  COUNT(*) FILTER (WHERE length(json_extract(d, '$.auto_hold')) > 0) AS holds,
                  COALESCE(SUM(json_extract(d, '$.usage.calls')), 0) AS calls,
                  COALESCE(SUM(json_extract(d, '$.usage.output_tokens')), 0) AS tokens,
                  COALESCE(SUM(json_extract(d, '$.usage.missing_usage')), 0) AS missing_usage,
                  COALESCE(SUM(json_extract(d, '$.usage.known_cost_usd')), 0) AS known_cost_usd,
                  COALESCE(SUM(CASE WHEN json_type(d, '$.usage.known_cost_usd') IN ('integer', 'real')
                                    AND json_type(d, '$.usage.unpriced_calls') = 'integer'
                                    AND json_type(d, '$.usage.failed_calls') = 'integer'
                                    THEN json_extract(d, '$.usage.unpriced_calls') + json_extract(d, '$.usage.failed_calls')
                                    ELSE json_extract(d, '$.usage.calls') END), 0) AS unpriced
             FROM decisions""",
        (tenant, since, at),
    ).fetchone()
    data = {**dict(reviews), **dict(drafts)}
    if data["calls"] <= data["unpriced"]:
        data["known_cost_usd"] = None
    return data


def briefing(*, now: float | None = None) -> dict[str, Any]:
    """A rolling day. Counts cover the whole space, lists are bounded and never call X."""
    from kazma_core.x_api.publication_store import get_publication_store
    from kazma_core.x_api.reply_store import get_reply_store

    tenant = x_tenant_id()
    at = time.time() if now is None else now
    since = at - 86400
    store = get_reply_store()
    with store._lock, closing(store._connect()) as conn:
        editorial = _editorial(conn, tenant, since, at)
        counts = conn.execute(
            """SELECT COUNT(*) FILTER (WHERE created_at BETWEEN ? AND ?) AS received,
                      COUNT(*) FILTER (WHERE status = 'awaiting_approval') AS awaiting,
                      COUNT(*) FILTER (WHERE status = 'awaiting_approval' AND
                        CASE WHEN json_valid(decision_json) THEN json_type(decision_json, '$.escalation') END = 'object') AS escalations,
                      COUNT(*) FILTER (WHERE status = 'awaiting_approval' AND
                        CASE WHEN json_valid(decision_json) THEN json_extract(decision_json, '$.escalation.due_at') END <= ?) AS overdue
                 FROM x_replies WHERE tenant_id = ? AND archived_at IS NULL""",
            (since, at, at, tenant),
        ).fetchone()
        # Keep only a subject and count. Neither questions nor handles enter a briefing.
        misses = conn.execute(
            """SELECT subject_id, COUNT(*) AS n FROM x_replies
                 WHERE tenant_id = ? AND archived_at IS NULL AND created_at BETWEEN ? AND ?
                   AND CASE WHEN json_valid(decision_json) THEN json_extract(decision_json, '$.informative_miss') END = 1
                 GROUP BY subject_id ORDER BY n DESC, subject_id LIMIT 8""",
            (tenant, since, at),
        ).fetchall()
    with get_publication_store()._connection() as conn:
        outcomes = Counter({row["kind"]: row["n"] for row in conn.execute(
            """SELECT kind, COUNT(*) AS n FROM x_operations WHERE tenant_id = ?
                 AND state = 'published' AND published_at BETWEEN ? AND ? GROUP BY kind""",
            (tenant, since, at),
        )})
        pending = conn.execute(
            """SELECT COUNT(*) FILTER (WHERE state = 'outcome_unknown') AS uncertain,
                      COUNT(*) FILTER (WHERE origin = 'schedule' AND state = 'awaiting_approval') AS held,
                      COUNT(*) FILTER (WHERE origin = 'schedule' AND state IN ('scheduled','deferred')
                        AND due_at BETWEEN ? AND ?) AS upcoming
                 FROM x_operations WHERE tenant_id = ?""", (at, at + 86400, tenant),
        ).fetchone()
        next_due = conn.execute(
            """SELECT account_id, due_at, text, kind FROM x_operations
                 WHERE tenant_id = ? AND state IN ('scheduled','deferred') AND origin = 'schedule'
                   AND due_at BETWEEN ? AND ? ORDER BY due_at, id LIMIT 4""",
            (tenant, at, at + 86400),
        ).fetchall()
    return {"as_of": at, "since": since, "editorial": editorial, **dict(counts), **dict(pending),
            "published": outcomes["post"], "reposted": outcomes["repost"],
            "next_due": [dict(row) for row in next_due], "gaps": [dict(row) for row in misses]}
