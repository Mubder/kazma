"""A forget by text's receipt: the server delivered this card's forms to this session.

The approve route took a forget's fingerprints from the request body
(``forget_fp``) as the proof that its forms were shown, and every pending item
carried them: any signed-in client of the asker could copy them from
``GET /api/pending-approvals`` and approve a forget whose forms were never shown.
The check proved the card was not stale, not that its forms were seen (the
recall fixes' high review, 2026-12-03, M1).

Now the pending list issues a receipt where it delivers a forget card's forms
and their examples (``routes_direct.misc._with_forget_examples``): an HMAC,
under a key this process makes and never writes, of the chat, the card's
calls with their fingerprints (a call id names the interrupt's call), and
the session that asked -- a digest of the credential it carries. A pending
item carries no fingerprint. ``/api/approve`` takes the fingerprints only
from a receipt that matches the live card, the chat and the session
approving (:func:`shown_by_receipt`); anything else is refused before
anything is claimed (``card_notes.forget_not_shown``). A restart makes a new
key: a card shown again is given a new receipt. The receipt proves the forms
were delivered to this session, not that a person read them: the surfaces
that hold one draw every form before Approve (the chat card, the terminal
UI), and the approvals panel offers none.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
from typing import Any

from kazma_core.safety.card_notes import forget_fingerprints, forget_note_fingerprints
from kazma_core.security.secret_compare import same_secret

logger = logging.getLogger(__name__)

__all__ = ["issue_receipt", "session_of", "shown_by_receipt"]

#: This process's key: never written, so a receipt outlives no restart.
_KEY = secrets.token_bytes(32)


def session_of(request: Any) -> str:
    """Who asks, as a receipt binds it: a digest of the credential *request*
    carries (its session cookie, token or secret), never the credential;
    "" when it carries none (an install that signs nobody in)."""
    from kazma_ui.auth import extract_provided_credential

    credential = extract_provided_credential(request)
    return hashlib.sha256(credential.encode("utf-8")).hexdigest() if credential else ""


def _mac(thread_id: str, fingerprints: dict[str, str], session: str) -> str:
    message = json.dumps([str(thread_id), sorted(fingerprints.items()), session], ensure_ascii=False)
    return hmac.new(_KEY, message.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_receipt(thread_id: str, notes: Any, session: str) -> str:
    """The receipt for a forget card whose *notes* the pending list renders
    for *session* in chat *thread_id*: "" when the notes hold no forget."""
    fingerprints = forget_note_fingerprints(notes)
    return _mac(thread_id, fingerprints, session) if fingerprints else ""


def shown_by_receipt(receipt: Any, thread_id: str, card: Any, session: str) -> dict[str, str]:
    """The live *card*'s forget fingerprints when *receipt* is the one the
    pending list issued for this chat, these calls and fingerprints, and this
    session; {} otherwise (the approve route then refuses the forget)."""
    wanted = forget_fingerprints(card)
    if not wanted or not isinstance(receipt, str) or not receipt:
        return {}
    if same_secret(receipt, _mac(thread_id, wanted, session)):
        return wanted
    logger.info("[HITL] a forget card's receipt is not this card's, chat's or session's (thread=%s)",
                str(thread_id)[:64])
    return {}
