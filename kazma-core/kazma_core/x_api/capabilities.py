"""What this account may attach, and how long a public post may be.

Separate from the entitlement probe. Media stays off until a check says
``allowed``. A public post may pass 280 characters once X says the connected
account has X Premium (``XConfig.long_posts``, read when the account is
verified). Production does not call X from here.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Any

logger = logging.getLogger(__name__)

CAPABILITIES_KEY = "connectors.x.capabilities"
MEDIA_PENDING = "disabled_pending_capability_verification"
_MEDIA_STATES = frozenset({MEDIA_PENDING, "allowed"})
_NOTE_STATES = frozenset({"unverified", "verified"})
_LENGTH_280 = "- 280 characters maximum. Shorter lands harder."
#: What a model is asked to stay within on a Premium account: X takes 25,000.
_LONG_DRAFT = 4000


def _empty() -> dict[str, Any]:
    return {"measured_at": None, "media": MEDIA_PENDING, "note_writes": "unverified"}


def normalize_capabilities(value: Any) -> dict[str, Any]:
    """The stored shape, or ``ValueError`` when it is not that shape."""
    if not isinstance(value, dict):
        raise ValueError("X capabilities are a record of media and note writes.")
    extra = set(value) - {"measured_at", "media", "note_writes", "media_binding"}
    if extra:
        raise ValueError("X capabilities have an unknown field.")
    measured = value.get("measured_at")
    if measured is not None and (type(measured) not in (int, float) or not 0 <= measured <= 253402300799 or not math.isfinite(measured)):
        raise ValueError("X capabilities need a measured_at time, or none.")
    media = value.get("media", MEDIA_PENDING)
    notes = value.get("note_writes", "unverified")
    if media not in _MEDIA_STATES:
        raise ValueError("X media capability is disabled_pending_capability_verification or allowed.")
    if notes not in _NOTE_STATES:
        raise ValueError("X note writes are unverified or verified.")
    binding = value.get("media_binding", "")
    if not isinstance(binding, str) or len(binding) > 90:
        raise ValueError("Invalid media capability binding.")
    return {
        "measured_at": None if measured is None else float(measured),
        "media": media,
        "note_writes": notes,
        **({"media_binding": binding} if binding else {}),
    }


def _load() -> dict[str, Any]:
    from kazma_core.config_store import get_config_store
    from kazma_core.x_api.ownership import x_config_key

    raw = get_config_store().get(x_config_key(CAPABILITIES_KEY))
    if raw is None:
        return _empty()
    try:
        record = normalize_capabilities(raw)
        if record["media"] == "allowed" and (record.get("media_binding") != _binding()
                                             or not 0 <= time.time() - (record["measured_at"] or 0) < 86400):
            record["media"] = MEDIA_PENDING
        return record
    except ValueError:
        logger.warning("X capabilities record is not usable; media stays off")
        return _empty()


def _store(result: dict[str, Any]) -> None:
    from kazma_core.config_store import get_config_store
    from kazma_core.x_api.ownership import x_config_key

    get_config_store().set(
        x_config_key(CAPABILITIES_KEY), normalize_capabilities(result), category="connectors",
    )


def _binding() -> str:
    from kazma_core.x_api.account_binding import credential_revision
    from kazma_core.x_api.config import get_x_config

    cfg = get_x_config()
    return cfg.account_id + "/" + credential_revision(cfg.credentials)


def media_capability() -> str:
    """``allowed`` or ``disabled_pending_capability_verification``."""
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.media_receipts import media_inventory

    if any(item["state"] == "ready" for item in media_inventory(get_x_config())):
        return "allowed"
    return str(_load()["media"])


def public_char_cap(maximum: int) -> int:
    """The owner's ceiling on an account with X Premium, otherwise 280 (X:
    "At most 280 characters unless the account has X Premium")."""
    from kazma_core.x_api.config import get_x_config

    if getattr(get_x_config(), "long_posts", False) or _load()["note_writes"] == "verified":
        return int(maximum)
    return min(int(maximum), 280)


def draft_char_cap() -> int:
    """The cap a drafter and ``screen_draft`` use. Reads settings.

    A config with no integer ``max_chars`` stays at 280.
    """
    from kazma_core.x_api.config import get_x_config

    raw = getattr(get_x_config(), "max_chars", 280)
    return public_char_cap(raw if type(raw) is int else 280)


def prompt_length_rule() -> str:
    """The length line in a drafting prompt: 280 without X Premium."""
    cap = min(draft_char_cap(), _LONG_DRAFT)
    if cap <= 280:
        return _LENGTH_280 if cap == 280 else f"- {cap} characters maximum. Shorter lands harder."
    return (f"- Follow the length choice. X shows the first 280 characters and hides the rest behind \"Show more\": "
            f"put the answer there. Never more than {cap} characters.")


def probe_media(client: Any = None) -> dict[str, Any]:
    """Record media ``allowed`` only when *client* says so.

    A missing client, or one with no probe, leaves the stored word alone.
    This does not upload a file and does not call X by itself.
    """
    record = _load()
    probe = getattr(client, "media_capability_probe", None) if client is not None else None
    if callable(probe) and probe() == "allowed":
        record["media"] = "allowed"
        record["media_binding"] = _binding()
        record["measured_at"] = time.time()
        _store(record)
        return _load()
    return record
