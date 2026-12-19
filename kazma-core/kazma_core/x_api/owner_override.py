"""The owner's override of Kazma's own limits on automatic X replies.

The owner's words: "Owner override switch" (2026-12-18), then "the over ride
should override any limitations like this. except the ones that might break the
rules of X" (2026-12-19). @KazmaAI answers anyone who speaks to it, with no
approval.

**What it clears** (:data:`WAIVES`): every limit that is Kazma's own choice --
the release evaluation, a drafts-only job, a subject that permits drafts only,
the wording a request had to have, a check that could not decide, the follower
floor, the pause between replies in one thread, and the age of a cited source.
X's written permission too: X asks for none (Developer Guidelines, 2026-11-17),
and the switch's dialog confirms what X does ask for.

**What it never clears**, because X's rules need it: the person spoke to the
account first and did not ask to stop (``consent.engages``), one reply per
mention, the Automated label and the disclosure (the dialog), and a safety
check that passes -- so stance checking stays on. Nor a fact the checks
contradict, an answer the libraries do not hold, a sensitive mention
(``escalation``), the publishing controls, a paused subject, Pause all X
writes, the kill switches, and the caps on replies a day.

**The record** (``connectors.x.reply.owner_override`` under the X account's
tenant, :data:`OVERRIDE_KEY`): ``{enabled, accepted_by, accepted_at,
account_id, acknowledgement}``. It holds only while every part is true:

- it is on, accepted by someone, at a time that has passed;
- for the X account verified now: another account, or none, voids it;
- under the text the switch's dialog shows now (:data:`ACKNOWLEDGEMENT_VERSION`):
  new words need a new acceptance;
- after the last restore of X's state (``system.x.restore_verification_after``,
  stamped by a migration import and by the first start after a whole-install
  or database restore, ``backup.restore_marker``): an override accepted before
  a restore does not come back with it.

It is read from the settings store only, never from kazma.yaml's fallback.

**Who writes it**: :func:`set_override`, through the admin's own route
(``PUT /api/x/reply/owner-override``, ``kazma_ui.x_reply_api``). It is
Kazma's own record, not a setting: a settings backup leaves it out, a restore
and a migration import never write it (``settings_restore.KEY_RULES``), and
every generic writer -- Settings' save, a batch save, the agent's
``config_save``, the TUI -- is refused (``settings_validation``).
"""

from __future__ import annotations

import logging
import math
import time
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "ACKNOWLEDGEMENT_VERSION",
    "EVALUATION_HOLDS",
    "OVERRIDE_KEY",
    "WAIVES",
    "OverrideRefused",
    "active_override",
    "override_state",
    "receipt",
    "set_override",
]

#: The record's key, before ``x_config_key`` puts it under the X tenant.
OVERRIDE_KEY = "connectors.x.reply.owner_override"

#: The version of the words the switch's dialog shows (the catalog's
#: ``settings.xt.override.confirm_*``). Change the words, change this: an
#: override accepted under other words no longer holds. The page sends the
#: version it showed (``settings_integrations.js`` ``X_OVERRIDE_ACKNOWLEDGEMENT``).
ACKNOWLEDGEMENT_VERSION = "2026-12-19"

#: The holds a release evaluation clears.
EVALUATION_HOLDS: tuple[str, ...] = (
    "evaluation_missing",
    "evaluation_stale",
    "evaluation_unverifiable",
    "informative_miss_unproven",
)

#: Everything the override clears: Kazma's own limits, never one of X's rules.
WAIVES: tuple[str, ...] = (
    *EVALUATION_HOLDS,
    "job_draft",
    "subject_drafts",
    "request_wording",
    "written_permission",
    "check_unsure",
    "follower_floor",
    "thread_pause",
    "source_age",
)

#: A clock a few minutes ahead of the writer's still reads its own record.
_CLOCK_SKEW_S = 300.0
_TEXT_LIMIT = 200


class OverrideRefused(ValueError):
    """The override was not written; ``code`` says why, the message in English."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        #: Kazma's sentence, which the page shows (``errors.refusal_message``).
        self.message = message


def _normalize_record(value: Any) -> dict[str, Any] | None:
    """The stored record in its one shape, or None for anything else (a
    record of another shape is no override)."""
    if not isinstance(value, dict) or set(value) - {"enabled", "accepted_by", "accepted_at", "account_id",
                                                    "acknowledgement"}:
        return None
    enabled, by, at = value.get("enabled"), value.get("accepted_by", ""), value.get("accepted_at", 0)
    account, ack = value.get("account_id", ""), value.get("acknowledgement", "")
    if (type(enabled) is not bool or not isinstance(by, str) or not isinstance(account, str)
            or not isinstance(ack, str) or type(at) not in (int, float) or not math.isfinite(at) or at < 0):
        return None
    if len(by) > _TEXT_LIMIT or len(account) > 20 or len(ack) > 64 or (account and not
                                                                       (account.isascii() and account.isdigit())):
        return None
    return {"enabled": enabled, "accepted_by": by, "accepted_at": float(at), "account_id": account,
            "acknowledgement": ack}


def _stored_record() -> dict[str, Any] | None:
    """The record the settings store holds, never kazma.yaml's: a value only
    the file holds was written by no switch (``SettingsSnapshot.stored``)."""
    from kazma_core.config_store import get_config_store
    from kazma_core.x_api.ownership import x_config_key

    key = x_config_key(OVERRIDE_KEY)
    return _normalize_record(get_config_store().snapshot(key).stored(key))


def _read() -> tuple[dict[str, Any] | None, str, float]:
    """The record, the X account verified now, and when X's state was last
    restored. A restore's note no start has acted on yet is a restore now
    (``backup.restore_marker``). Reads settings: call in a thread."""
    from kazma_core.backup.restore_marker import pending
    from kazma_core.config_store import get_config_store
    from kazma_core.x_api.config import get_x_config

    record = _stored_record()
    restored = get_config_store().get("system.x.restore_verification_after", 0)
    restored_at = float(restored) if type(restored) in (int, float) and math.isfinite(restored) else 0.0
    if pending():
        restored_at = math.inf
    return record, str(get_x_config().account_id or ""), restored_at


def _void_reason(record: dict[str, Any] | None, account: str, restored_at: float, *, now: float) -> str:
    """Why *record* is no override now: ``off``, ``invalid``,
    ``acknowledgement_changed``, ``restored``, ``account_unverified`` or
    ``account_changed``; "" when it holds. A restore is said before the
    account: after one the account is unverified until it is tested again,
    and the override stays off after that too."""
    if record is None or not record["enabled"]:
        return "off"
    if not record["accepted_by"].strip() or not 0 < record["accepted_at"] <= now + _CLOCK_SKEW_S:
        return "invalid"
    if record["acknowledgement"] != ACKNOWLEDGEMENT_VERSION:
        return "acknowledgement_changed"
    if record["accepted_at"] < restored_at:
        return "restored"
    if not account:
        return "account_unverified"
    if record["account_id"] != account:
        return "account_changed"
    return ""


def active_override() -> dict[str, Any] | None:
    """The override that holds now, or None. Reads settings: call in a thread.

    A record that cannot be read is no override: unknown is never "on". Nor is
    there one inside the isolated evaluation (``shadow``), which measures what
    Kazma's own limits would let out."""
    from kazma_core.x_api.governance import unreadable_errors
    from kazma_core.x_api.shadow import shadow_transport_blocked

    if shadow_transport_blocked():
        return None

    try:
        record, account, restored_at = _read()
    except unreadable_errors():
        logger.warning("[x-override] the owner override could not be read; it does not apply", exc_info=True)
        return None
    if _void_reason(record, account, restored_at, now=time.time()):
        return None
    return record


def override_state() -> dict[str, Any]:
    """What the page shows: whether the override is stored on, whether it
    holds now and why not, who accepted it and when, what it waives, and the
    version of the words the switch must show. Reads settings: call in a thread."""
    from kazma_core.x_api.governance import unreadable_errors

    try:
        record, account, restored_at = _read()
        reason = _void_reason(record, account, restored_at, now=time.time())
    except unreadable_errors():
        logger.warning("[x-override] the owner override could not be read", exc_info=True)
        record, account, reason = None, "", "unreadable"
    stored = record or {}
    return {
        "enabled": bool(stored.get("enabled")),
        "active": reason == "",
        "reason": reason,
        "accepted_by": stored.get("accepted_by", "") if stored.get("enabled") else "",
        "accepted_at": stored.get("accepted_at", 0.0) if stored.get("enabled") else 0.0,
        "account_ready": bool(account),
        "waives": list(WAIVES),
        "acknowledgement": ACKNOWLEDGEMENT_VERSION,
    }


def set_override(*, enabled: bool, actor: str) -> dict[str, Any]:
    """Turn the override on (for the X account verified now) or off, as
    *actor* decided, and answer :func:`override_state`. The route asks the
    admin and the acknowledgement first. Writes settings: call in a thread.

    Raises :class:`OverrideRefused` before writing anything when it cannot be
    turned on: no verified X account, or no one named as accepting it."""
    from kazma_core.config_store import get_config_store
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.ownership import x_config_key

    who = str(actor or "").strip()[:_TEXT_LIMIT]
    if enabled:
        account = str(get_x_config().account_id or "")
        if not account:
            raise OverrideRefused("account_unverified", "Test the connected X account in Settings first: "
                                  "the override is bound to the verified account.")
        if not who:
            raise OverrideRefused("no_actor", "The override needs the name of the person accepting it.")
        record = {"enabled": True, "accepted_by": who, "accepted_at": time.time(), "account_id": account,
                  "acknowledgement": ACKNOWLEDGEMENT_VERSION}
    else:
        record = {"enabled": False, "accepted_by": "", "accepted_at": 0.0, "account_id": "", "acknowledgement": ""}
    get_config_store().set(x_config_key(OVERRIDE_KEY), record, category="connectors")
    return override_state()


def receipt(waived: str) -> dict[str, Any]:
    """What a reply released by the override keeps of it: the hold it waived,
    who accepted the override and when. Reads settings: call in a thread."""
    record = active_override() or {}
    return {"waived": waived, "accepted_by": record.get("accepted_by", ""),
            "accepted_at": record.get("accepted_at", 0.0), "account_id": record.get("account_id", ""),
            "acknowledgement": record.get("acknowledgement", "")}
