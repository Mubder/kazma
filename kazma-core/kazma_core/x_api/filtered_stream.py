"""Filtered stream stays off.

The code that would hold a mention rule is here so it can be tested. Nothing
starts it. The entitlement probe does not turn it on, and a stored true is
rejected by settings validation and ignored if it is already stored.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

FILTERED_STREAM_KEY = "connectors.x.reply.filtered_stream"

_OFF = {"", "0", "false", "no", "off"}


def filtered_stream_status() -> str:
    """Always ``off``. The probe and the stored switch do not start a stream."""
    from kazma_core.config_store import get_config_store
    from kazma_core.x_api.entitlement import load_entitlements

    load_entitlements()
    raw = get_config_store().get(FILTERED_STREAM_KEY)
    if raw is not None and raw is not False and str(raw).strip().lower() not in _OFF:
        logger.warning("[x-stream] %s is set and ignored; filtered stream stays off", FILTERED_STREAM_KEY)
    return "off"


def _mention_rule(handle: str) -> dict[str, str]:
    """One rule: posts that mention this account. Nothing else."""
    name = str(handle or "").strip().lstrip("@")
    if not name:
        raise ValueError("A filtered-stream rule needs the account handle.")
    return {"value": f"@{name}", "tag": "mentions"}


async def _supervise(client: Any, *, handle: str) -> str:
    """Connect only when the status is on. Today that status is never on."""
    import asyncio

    if await asyncio.to_thread(filtered_stream_status) != "on":
        return "off"
    await client.add_stream_rule(_mention_rule(handle))
    return "connected"
