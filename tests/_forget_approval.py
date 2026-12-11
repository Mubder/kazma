"""A forget by text runs only under the card a person approved.

``memory_forget_mentions`` forgets nothing unless the chat graph set the
fingerprint of the approved card for the call (``forget.APPROVED_FORGET``,
the recall fixes' review, H4). A test that calls the tool directly approves
the card as it is now, inside :func:`approved_card`.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any


@contextmanager
def approved_card(name: str, kwargs: dict[str, Any], *, tenant_id: str) -> Iterator[None]:
    """Within: *name*'s card approved as it is now (a forget by text's
    fingerprint set); any other tool runs as it would."""
    if name != "memory_forget_mentions":
        yield
        return
    from kazma_core.memory.forget import APPROVED_FORGET, forget_mentions_note

    note = forget_mentions_note(kwargs, tenant_id=tenant_id) or {}
    token = APPROVED_FORGET.set(note.get("fp"))
    try:
        yield
    finally:
        APPROVED_FORGET.reset(token)
