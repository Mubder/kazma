"""What this X account may call, measured, not inferred from a plan name.

Three cheap reads, each through ``XClient.request_operation`` (one unit of
the shared read budget): mentions, recent search, and the stream-rules
GET. The stored word is ``allowed``, ``403``, ``429``, ``error`` or
``not_run``. The health page shows the last result. It does not call X.
"""

from __future__ import annotations

import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "ENTITLEMENTS_KEY",
    "PROBE_NAMES",
    "STATUSES",
    "load_entitlements",
    "normalize_entitlements",
    "run_probe",
]

ENTITLEMENTS_KEY = "connectors.x.entitlements"
PROBE_NAMES = ("mentions", "recent_search", "stream_rules")
STATUSES = frozenset({"allowed", "403", "429", "error", "not_run"})

#: Operation id, and whether it needs the bound account id.
_PROBES = (
    ("mentions", "getUsersMentions", True),
    ("recent_search", "searchPostsRecent", False),
    ("stream_rules", "getRules", False),
)


def _empty() -> dict[str, Any]:
    out: dict[str, Any] = {"measured_at": None}
    for name in PROBE_NAMES:
        out[name] = "not_run"
    return out


def normalize_entitlements(value: Any) -> dict[str, Any]:
    """The stored shape, or ``ValueError`` when it is not that shape."""
    if not isinstance(value, dict):
        raise ValueError("X entitlements are a record of allowed, 403, 429 or error.")
    extra = set(value) - {"measured_at", *PROBE_NAMES}
    if extra:
        raise ValueError("X entitlements have an unknown field.")
    measured = value.get("measured_at")
    if measured is not None and (type(measured) not in (int, float) or measured < 0):
        raise ValueError("X entitlements need a measured_at time, or none.")
    out = _empty()
    out["measured_at"] = None if measured is None else float(measured)
    for name in PROBE_NAMES:
        status = value.get(name, "not_run")
        if status not in STATUSES:
            raise ValueError("X entitlements status must be allowed, 403, 429, error or not_run.")
        out[name] = status
    return out


def load_entitlements() -> dict[str, Any]:
    """The last probe, or ``not_run`` for each route. A bad stored value
    does not take the health page down."""
    from kazma_core.config_store import get_config_store
    from kazma_core.x_api.ownership import x_config_key

    raw = get_config_store().get(x_config_key(ENTITLEMENTS_KEY))
    if raw is None:
        return _empty()
    try:
        return normalize_entitlements(raw)
    except ValueError:
        logger.warning("X entitlements record is not usable; showing not_run")
        return _empty()


def _store(result: dict[str, Any]) -> None:
    from kazma_core.config_store import get_config_store
    from kazma_core.x_api.ownership import x_config_key

    get_config_store().set(
        x_config_key(ENTITLEMENTS_KEY), normalize_entitlements(result), category="connectors",
    )


def _status_of(exc: BaseException) -> str:
    from kazma_core.x_api.client import XApiError

    if isinstance(exc, XApiError) and exc.status == 403:
        return "403"
    if isinstance(exc, XApiError) and exc.status == 429:
        return "429"
    return "error"


def _auth_for(op: Any, have: dict[str, bool]) -> str:
    """The same order the generic X tools use: first authentication the
    operation accepts that this install has."""
    for name in op.auth:
        if have.get(name):
            return name
    return ""


async def run_probe(*, account_id: str = "") -> dict[str, Any]:
    """Probe the three routes and store the result. Never raises for an
    HTTP refusal: that refusal is the result. A missing authentication
    is ``error`` and spends no read."""
    import asyncio

    from kazma_core.x_api.api_call import prepare
    from kazma_core.x_api.auth_tokens import available_auth
    from kazma_core.x_api.client import XApiError, XClient
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.operations import operation

    cfg = await asyncio.to_thread(get_x_config)
    have = await asyncio.to_thread(available_auth)
    account = str(account_id or cfg.account_id or "")
    client = XClient(cfg.credentials)
    result = _empty()
    result["measured_at"] = time.time()
    for name, op_id, needs_account in _PROBES:
        op = operation(op_id)
        if op is None or op.kind == "refused":
            result[name] = "error"
            continue
        auth = _auth_for(op, have)
        if not auth or (needs_account and not account.isdigit()):
            result[name] = "error"
            continue
        path_params = {"id": account} if needs_account else {}
        query: dict[str, Any] = {}
        if name == "mentions":
            query = {"max_results": 5}
        elif name == "recent_search":
            query = {"query": "kazma", "max_results": 10}
        elif name == "stream_rules":
            query = {"max_results": 1}
        try:
            call = prepare(op, path_params, query)
        except ValueError:
            result[name] = "error"
            continue
        try:
            await client.request_operation(call, auth=auth)
        except XApiError as exc:
            result[name] = _status_of(exc)
        else:
            result[name] = "allowed"
    stored = normalize_entitlements(result)
    await asyncio.to_thread(_store, stored)
    return stored
