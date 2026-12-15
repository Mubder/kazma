"""Build the operator's daily view from local X receipts and active conversations."""

from __future__ import annotations

import logging
import time
from collections import Counter
from contextlib import closing
from typing import Any

from kazma_core.x_api.ownership import x_tenant_id

logger = logging.getLogger(__name__)


def briefing(*, now: float | None = None) -> dict[str, Any]:
    """A rolling day. Counts cover the whole space, lists are bounded and never call X."""
    from kazma_core.x_api.publication_store import get_publication_store
    from kazma_core.x_api.reply_store import get_reply_store

    tenant = x_tenant_id()
    at = time.time() if now is None else now
    since = at - 86400
    store = get_reply_store()
    with store._lock, closing(store._connect()) as conn:
        counts = conn.execute(
            """SELECT COUNT(*) FILTER (WHERE created_at >= ?) AS received,
                      COUNT(*) FILTER (WHERE status = 'awaiting_approval') AS awaiting,
                      COUNT(*) FILTER (WHERE status = 'awaiting_approval' AND
                        CASE WHEN json_valid(decision_json) THEN json_type(decision_json, '$.escalation') END = 'object') AS escalations,
                      COUNT(*) FILTER (WHERE status = 'awaiting_approval' AND
                        CASE WHEN json_valid(decision_json) THEN json_extract(decision_json, '$.escalation.due_at') END <= ?) AS overdue
                 FROM x_replies WHERE tenant_id = ? AND archived_at IS NULL""",
            (since, at, tenant),
        ).fetchone()
        # Keep only a subject and count. Neither questions nor handles enter a briefing.
        misses = conn.execute(
            """SELECT subject_id, COUNT(*) AS n FROM x_replies
                 WHERE tenant_id = ? AND archived_at IS NULL AND created_at >= ?
                   AND CASE WHEN json_valid(decision_json) THEN json_extract(decision_json, '$.informative_miss') END = 1
                 GROUP BY subject_id ORDER BY n DESC, subject_id LIMIT 8""",
            (tenant, since),
        ).fetchall()
    with get_publication_store()._connection() as conn:
        outcomes = Counter({row["kind"]: row["n"] for row in conn.execute(
            """SELECT kind, COUNT(*) AS n FROM x_operations WHERE tenant_id = ?
                 AND state = 'published' AND published_at >= ? GROUP BY kind""",
            (tenant, since),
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
    return {"as_of": at, "since": since, **dict(counts), **dict(pending),
            "published": outcomes["post"], "reposted": outcomes["repost"],
            "next_due": [dict(row) for row in next_due], "gaps": [dict(row) for row in misses]}
