"""Recipient eligibility for X replies. Only the original mention can opt in."""

from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from typing import Any

logger = logging.getLogger(__name__)

_WORDS = re.compile(r"@[a-z0-9_]{1,15}|[\w]+", re.IGNORECASE)
_FOLD = str.maketrans("أإآى", "اااي")
_STOP = frozenset(("stop", "unsubscribe", "توقف", "الغاء", "الغ", "وقف"))
_REFUSALS = (
    "opt out", "no more replies", "stop responding", "stop replying", "stop messaging",
    "do not reply", "don t reply", "dont reply", "do not contact", "don t contact",
    "leave me alone", "do not respond", "don t respond", "no automated replies",
    "لا ترد", "لا تردون", "لا تراسلني", "لا تتواصل", "وقف الردود", "اوقف الردود",
    "الغاء الاشتراك", "الغ الاشتراك", "ما ابي ردود", "توقف عن الرد",
)
_REQUESTS = (
    "please answer", "please explain", "please help", "please reply", "can you", "could you",
    "help me", "tell me", "اشرح لي", "جاوبني", "ممكن تشرح", "ساعدني", "وضح لي",
)


def _words(text: str) -> list[str]:
    clean = unicodedata.normalize("NFKC", text).casefold().translate(_FOLD)
    clean = "".join(c for c in clean if c != "ـ" and unicodedata.category(c) not in ("Mn", "Cf"))
    return _WORDS.findall(clean)


def opts_out(text: str) -> bool:
    """Honor a refusal even if the account's normal trigger is missing."""
    words = [word for word in _words(text) if not word.startswith("@")]
    message = " " + " ".join(words) + " "
    if words and words[0] in {"please", "kindly", "رجاء", "فضلا"}:
        words = words[1:]
    return (bool(words and words[0] in _STOP)
            or any(" " + phrase + " " in message for phrase in _REFUSALS))


def asks_for_reply(text: str, handle: str) -> bool:
    """Conservative subset of summons. A tag, a quote or a bystander's request alone never qualifies."""
    account = "@" + handle.lstrip("@").casefold()
    words = _words(text)
    if (account == "@" or not words or words[0] != account or opts_out(text)
            or any(word.startswith("@") for word in words[1:])):
        return False
    request = " ".join(words[1:]) + " "
    return any(request.startswith(phrase + " ") for phrase in _REQUESTS)


def recipient_key(account_id: str, author_id: str) -> str:
    """Account-specific suppression key with no handle or message content."""
    if not all(s.isascii() and s.isdigit() and len(s) <= 20 for s in (account_id, author_id)):
        return ""
    return hashlib.sha256(f"{account_id}/{author_id}".encode("ascii")).hexdigest()


def mention_facts(tweet: dict[str, Any], *, account_id: str, handle: str) -> dict[str, Any]:
    """Use only the inbound X resource, never the surrounding transcript."""
    key = recipient_key(account_id, str(tweet.get("author_id") or ""))
    return {"account_id": account_id, "recipient": key,
            "requested": bool(key and asks_for_reply(str(tweet.get("text") or ""), handle))}


def reply_hold(facts: dict[str, Any], *, automatic: bool) -> str:
    """Check at drafting and immediately before sending. Missing proof cannot allow auto."""
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.governance import load_policy
    from kazma_core.x_api.reply_store import get_reply_store

    try:
        key = facts.get("recipient")
        if key and get_reply_store().is_suppressed(key):
            return "This person opted out of replies."
        if not automatic:
            return ""
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key) or facts.get("requested") is not True:
            return "No direct request for an automated reply was verified."
        account = get_x_config().account_id
        if not account or facts.get("account_id") != account:
            return "The mention belongs to a different or unverified X account."
        policy = load_policy()
        if policy.permission_account != account or not policy.disclosure_confirmed:
            return "Record written X approval and confirm the disclosure and opt-out instructions first."
        return ""
    except Exception:
        logger.warning("Could not check X reply permissions", exc_info=True)
        return "X reply permissions could not be verified."


def dispatch_hold(record: Any, *, automatic: bool) -> str:
    """Re-evaluate the stored interaction. A dry-run approval cannot substitute for auto permission."""
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.governance import Action, hold_reason
    from kazma_core.x_api.qualification import qualification_hold
    from kazma_core.x_api.shadow import shadow_transport_blocked
    from kazma_core.x_api.stance import MODE_AUTO, _killed, get_reply_config
    from kazma_core.x_api.verification import CHECK_NAMES

    decision = record.decision
    facts = decision.get("summon_context", {}).get("recipient_facts", {})
    reason = reply_hold(facts, automatic=automatic)
    if reason or not automatic:
        return reason
    if not asks_for_reply(record.summon_text, get_x_config().handle):
        return "No direct request for an automated reply was verified."
    ids = decision.get("subject_ids")
    held = hold_reason(Action(automatic_reply=True, subjects=tuple(ids) if isinstance(ids, list) else ()))
    if held:
        return held
    cfg = get_reply_config()
    shadow = shadow_transport_blocked()
    if _killed() or cfg.config_errors or (not shadow and (not cfg.enabled or cfg.mode != MODE_AUTO)):
        return "Automatic replies are disabled."
    if not isinstance(ids, list) or not ids or any(
        not (subject := cfg.subject_by_id(sid)) or not subject.allow_draft or not subject.allow_auto
        for sid in ids
    ):
        return "Every matched subject must permit automatic replies."
    checks = decision.get("checks", [])
    if (not cfg.stance_check or any(check.get("verdict") != "pass" for check in checks)
            or {check.get("check") for check in checks} != set(CHECK_NAMES)):
        return "Every required verification must pass before an automatic reply."
    # The isolated evaluator is producing the evidence needed for qualification.
    # It cannot dispatch. Production never takes this branch.
    return "" if shadow else qualification_hold(cfg)
