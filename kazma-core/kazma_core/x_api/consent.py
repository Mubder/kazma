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
_STOP = frozenset(("stop", "unsubscribe", "توقف", "توقفي", "توقفوا", "اوقف", "اوقفي", "اوقفوا", "الغاء", "الغ", "وقف"))
# Said before a request in either language: "please stop", "من فضلك توقف".
_COURTESY = frozenset(("please", "kindly", "رجاء", "الرجاء", "فضلا", "لطفا", "ارجوك", "ارجوكم", "ارجو", "نرجو", "يرجي",
                       "بليز", "لوسمحت"))
_COURTESY_PAIRS = frozenset((("من", "فضلك"), ("من", "فضلكم"), ("لو", "سمحت"), ("لو", "سمحتم"), ("لو", "سمحتوا"),
                             ("اذا", "سمحت"), ("اذا", "سمحتم")))
# Before a definite noun these speak of that noun: "توقف التطبيق" says the app stopped,
# "أوقف الموسيقى" asks for the music to stop. Only these still mean this account's replies,
# or are no noun at all ("توقف الآن" is "stop now").
_STOPS_ITS_NOUN = frozenset(("توقف", "توقفوا", "اوقف", "اوقفي", "اوقفوا"))
_STILL_US = frozenset((
    "الرد", "الردود", "الرسائل", "الرسايل", "المراسلة", "المراسله", "التعليق", "التعليقات", "السبام", "البوت",
    "التغريد", "التغريدات", "المنشن", "التواصل", "الازعاج", "الاعلان", "الاعلانات", "الهراء",
    "الان", "الحين", "اليوم", "الي", "الا", "اللي", "الله",
))
_REFUSALS = (
    "opt out", "no more replies", "stop responding", "stop replying", "stop messaging",
    "do not reply", "don t reply", "dont reply", "do not contact", "don t contact",
    "leave me alone", "do not respond", "don t respond", "no automated replies",
    "لا ترد", "لا تردون", "لا تراسلني", "لا تتواصل", "وقف الردود", "اوقف الردود",
    "الغاء الاشتراك", "الغ الاشتراك", "ما ابي ردود", "توقف عن الرد",
    "لاترد", "لاتردون", "لاتردوا", "لا تردوا", "لاتراسلني", "لاتتواصل",
)
_REQUESTS = (
    "please answer", "please explain", "please help", "please reply", "can you", "could you",
    "help me", "tell me", "اشرح لي", "جاوبني", "ممكن تشرح", "ساعدني", "وضح لي",
)


def _words(text: str) -> list[str]:
    clean = unicodedata.normalize("NFKC", text).casefold().translate(_FOLD)
    clean = "".join(c for c in clean if c != "ـ" and unicodedata.category(c) not in ("Mn", "Cf"))
    return _WORDS.findall(clean)


def _says_stop(words: list[str]) -> bool:
    """A leading "stop", after any courtesy words, that is not about something else."""
    at = 0
    while at < len(words):
        if words[at] in _COURTESY:
            at += 1
        elif tuple(words[at:at + 2]) in _COURTESY_PAIRS:
            at += 2
        else:
            break
    said, follows = " ".join(words[at:at + 1]), " ".join(words[at + 1:at + 2])
    if said not in _STOP and not (at and said == "التوقف"):
        return False
    return said not in _STOPS_ITS_NOUN or not follows.startswith("ال") or follows in _STILL_US | _COURTESY


def opts_out(text: str) -> bool:
    """Honor a refusal even if the account's normal trigger is missing."""
    words = [word for word in _words(text) if not word.startswith("@")]
    message = " " + " ".join(words) + " "
    return _says_stop(words) or any(" " + phrase + " " in message for phrase in _REFUSALS)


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
    from kazma_core.x_api.context import source_text

    key = recipient_key(account_id, str(tweet.get("author_id") or ""))
    return {"account_id": account_id, "recipient": key,
            "requested": bool(key and asks_for_reply(source_text(tweet), handle))}


def recipient_facts(record: Any) -> dict[str, Any]:
    """Who a stored reply goes to: kept with the claim, or with an older decision."""
    facts = getattr(record, "recipient", None) or (record.decision.get("summon_context") or {}).get("recipient_facts")
    return facts if isinstance(facts, dict) else {}


def knows_recipient(facts: dict[str, Any]) -> bool:
    """An opt-out is filed under this account and this person. Without both,
    nothing can be looked up, and nothing found is not consent."""
    from kazma_core.x_api.config import get_x_config

    key = facts.get("recipient")
    return (isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key) is not None
            and facts.get("account_id") == get_x_config().account_id)


def reply_hold(facts: dict[str, Any], *, automatic: bool) -> str:
    """Check at drafting and immediately before sending. Missing proof cannot allow
    auto, and a person's approval cannot stand in for a recipient nobody knows."""
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.governance import REASONS, load_policy
    from kazma_core.x_api.reply_store import get_reply_store

    try:
        key = facts.get("recipient")
        if key and get_reply_store().is_suppressed(key):
            return REASONS["opt_out"]
        if not automatic:
            return "" if knows_recipient(facts) else REASONS["recipient"]
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key) or facts.get("requested") is not True:
            return REASONS["intent"]
        account = get_x_config().account_id
        if not account or facts.get("account_id") != account:
            return REASONS["account"]
        policy = load_policy()
        if policy.permission_account != account or not policy.disclosure_confirmed:
            return REASONS["permission"]
        return ""
    except Exception:
        logger.warning("Could not check X reply permissions", exc_info=True)
        return REASONS["permission_unknown"]


def dispatch_hold(record: Any, *, automatic: bool) -> str:
    """Re-evaluate the stored interaction. A dry-run approval cannot substitute for auto permission."""
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.governance import REASONS, Action, hold_reason
    from kazma_core.x_api.qualification import qualification_hold
    from kazma_core.x_api.shadow import shadow_transport_blocked
    from kazma_core.x_api.stance import MODE_AUTO, _killed, get_reply_config
    from kazma_core.x_api.verification import CHECK_NAMES

    decision = record.decision
    reason = reply_hold(recipient_facts(record), automatic=automatic)
    if reason or not automatic:
        return reason
    if not asks_for_reply(record.summon_text, get_x_config().verified_username):
        return REASONS["intent"]
    ids = decision.get("subject_ids")
    held = hold_reason(Action(automatic_reply=True, subjects=tuple(ids) if isinstance(ids, list) else ()))
    if held:
        return held
    cfg = get_reply_config()
    shadow = shadow_transport_blocked()
    if cfg.job_limit != "qualified":
        return REASONS["job_draft"]
    if _killed() or cfg.config_errors or (not shadow and (not cfg.enabled or cfg.mode != MODE_AUTO)):
        return REASONS["disabled"]
    if not isinstance(ids, list) or not ids or any(
        not (subject := cfg.subject_by_id(sid)) or not subject.allow_draft or not subject.allow_auto
        for sid in ids
    ):
        return REASONS["subject"]
    checks = decision.get("checks", [])
    if (not cfg.stance_check or any(check.get("verdict") != "pass" for check in checks)
            or {check.get("check") for check in checks} != set(CHECK_NAMES)):
        return REASONS["verification"]
    # The isolated evaluator is producing the evidence needed for qualification.
    # It cannot dispatch. Production never takes this branch.
    return "" if shadow else qualification_hold(cfg)
