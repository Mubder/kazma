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
_STOP = frozenset(("stop", "unsubscribe"))
#: First in the message, these ask to stop when they stand alone or one of
#: ``_STOP_GOES_ON`` follows. Arabic puts the verb first, so before a noun they
#: say something else: "توقف التطبيق" is "the app stopped", "الغ الطلب" is
#: "cancel the order", "توقف عن العمل" is "it stopped working".
_STOP_ALONE = frozenset(("cancel", "توقف", "توقفي", "توقفوا", "التوقف", "وقف", "وقفي", "وقفوا", "اوقف", "اوقفي", "اوقفوا",
                         "الغاء", "الغ"))
_STOP_GOES_ON = frozenset(("لا", "ما", "الان", "فورا", "حالا", "خلاص", "بس", "كفاية", "هذا", "ارسال", "مراسلتي", "ازعاجي",
                           "عن الرد", "عن الردود", "عن ارسال", "عن الارسال", "عن مراسلتي", "عن التواصل",
                           "عن ازعاجي", "عن الكتابة", "الحين", "الرد", "الردود", "ردودك", "الرسائل", "رسائلك",
                           "المراسلة", "الازعاج", "السبام", "الاعلانات", "عن المراسلة", "عن الازعاج"))
_COURTESY = re.compile(r" (?:please|kindly|رجاء|الرجاء|فضلا|لطفا|بليز|ارجوك|ارجوكم|ارجو|نرجو|يرجي|من فضلك|من فضلكم"
                       r"|لو سمحت|لو سمحتم|لو سمحتوا|لوسمحت|اذا سمحت|اذا سمحتم)(?= )")
#: "لاترد" is "لا ترد" written as one word.
_JOINED_NOT = re.compile(r" لا(ترد|تردوا|تردون|تراسلني|تراسلوني|تتواصل|تتواصلوا)(?= )")
#: "Why don't you reply?" asks for an answer. English puts "you" between the
#: words of "don't reply"; Arabic keeps "لا ترد" together.
_WHY_NOT = re.compile(r" (?:لماذا|لم|ليش|ليه)(?: انت| انتم| انتو)? لا(?= )")
#: "How do I cancel my subscription?" asks for an answer too, in either language.
_HOW_TO = re.compile(r" (?:how to|how (?:do|can|could|would) (?:i|we)|كيف|كيف (?:يمكنني|اقدر|استطيع)|كيفية|كيفيه|طريقة|طريقه)"
                     r" (?:cancel|unsubscribe|الغاء|الغي)(?= )")
_REFUSALS = (
    "opt out", "no more replies", "stop responding", "stop replying", "stop messaging",
    "do not reply", "don t reply", "dont reply", "do not contact", "don t contact", "dont contact",
    "do not message", "don t message", "dont message", "do not want replies", "don t want replies", "dont want replies",
    "leave me alone", "do not respond", "don t respond", "dont respond", "no automated replies",
    "unsubscribe me", "want to unsubscribe", "like to unsubscribe", "cancel my subscription", "cancel the subscription",
    "cancel this subscription", "end my subscription",
    "لا ترد", "لا تردوا", "لا تردون", "لا تراسلني", "لا تراسلوني", "لا تتواصل", "لا تتواصلوا",
    "وقف الردود", "اوقف الردود", "اوقفوا الردود", "توقف عن الرد", "توقفوا عن الرد", "توقف عن مراسلتي",
    "توقفوا عن مراسلتي", "توقف عن التواصل", "الغاء الاشتراك", "الغ الاشتراك", "الغاء اشتراكي", "الغ اشتراكي",
    "الغي الاشتراك", "الغي اشتراكي", "الغوا الاشتراك", "الغوا اشتراكي", "انهاء اشتراكي",
    "ما ابي ردود", "لا اريد ردود", "لا اريد ردودا", "لا مزيد من الردود", "بدون ردود تلقائية", "لا ردود تلقائية",
    "اتركني وشاني", "اتركوني وشاني", "خلني بحالي", "خلوني بحالي",
)
_REQUESTS = (
    "please answer", "please explain", "please help", "please reply", "can you", "could you",
    "help me", "tell me", "answer me", "explain to me",
    "رجاء جاوب", "رجاء اشرح", "رجاء ساعدني", "رجاء رد", "من فضلك جاوب", "من فضلك اشرح", "من فضلك ساعدني", "من فضلك رد",
    "هل يمكنك", "هل تستطيع", "هل تقدر", "تقدر تساعدني", "تقدر تشرح", "ممكن تشرح", "ممكن تساعدني", "ممكن تجاوبني",
    "ساعدني", "اخبرني", "قل لي", "جاوبني", "اشرح لي", "وضح لي",
)


def _words(text: str) -> list[str]:
    clean = unicodedata.normalize("NFKC", text).casefold().translate(_FOLD)
    clean = "".join(c for c in clean if c != "ـ" and unicodedata.category(c) not in ("Mn", "Cf"))
    return _WORDS.findall(clean)


def opts_out(text: str) -> bool:
    """Honor a refusal even if the account's normal trigger is missing."""
    message = " " + " ".join(word for word in _words(text) if not word.startswith("@")) + " "
    message = _HOW_TO.sub("", _WHY_NOT.sub("", _JOINED_NOT.sub(r" لا \1", message)))
    words = _COURTESY.sub("", message).split()
    if words and words[0] in _STOP_ALONE and (
            len(words) == 1 or words[1] in _STOP_GOES_ON or " ".join(words[1:3]) in _STOP_GOES_ON):
        return True
    return bool(words and words[0] in _STOP) or any(" " + phrase + " " in message for phrase in _REFUSALS)


def _asks_for_reply(text: str, handle: str) -> bool:
    """Conservative subset of summons. A tag, a quote or a bystander's request alone never qualifies."""
    account = "@" + handle.lstrip("@").casefold()
    words = _words(text)
    if (account == "@" or not words or words[0] != account or opts_out(text)
            or any(word.startswith("@") for word in words[1:])):
        return False
    request = " ".join(words[1:]) + " "
    return any(request.startswith(phrase + " ") for phrase in _REQUESTS)


def _recipient_key(account_id: str, author_id: str) -> str:
    """Account-specific suppression key with no handle or message content."""
    if not all(s.isascii() and s.isdigit() and len(s) <= 20 for s in (account_id, author_id)):
        return ""
    return hashlib.sha256(f"{account_id}/{author_id}".encode("ascii")).hexdigest()


def mention_facts(tweet: dict[str, Any], *, account_id: str, handle: str) -> dict[str, Any]:
    """Use only the inbound X resource, never the surrounding transcript."""
    from kazma_core.x_api.context import source_text

    key = _recipient_key(account_id, str(tweet.get("author_id") or ""))
    return {"account_id": account_id, "recipient": key,
            "requested": bool(key and _asks_for_reply(source_text(tweet), handle))}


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


#: Unread older mentions nobody worked on for this long are not being read.
_READING_STOPPED_S = 3600.0


def reading_state() -> str:
    """``reading`` while mentions of the connected account are left unread,
    ``reading_stopped`` once nobody has worked on them for over an hour (or
    for two polls, when the polls are further apart), else empty."""
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.reply_store import get_reply_store
    from kazma_core.x_api.stance import get_reply_config

    account = get_x_config().account_id
    idle = get_reply_store().unread_for(account_id=account) if account else None
    if idle is None:
        return ""
    return "reading_stopped" if idle > max(_READING_STOPPED_S, 2.0 * get_reply_config().poll_interval_s) else "reading"


def reading_hold() -> str:
    """Why no reply is approved yet: an older mention may hold a request to stop."""
    from kazma_core.x_api.governance import REASONS

    state = reading_state()
    return REASONS[state] if state else ""


def reply_hold(facts: dict[str, Any], *, automatic: bool) -> str:
    """Check at drafting and immediately before sending. Missing proof cannot allow
    auto, and a person's approval cannot stand in for a recipient nobody knows."""
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.governance import REASONS, load_policy, unreadable_errors
    from kazma_core.x_api.reply_store import get_reply_store

    try:
        key = facts.get("recipient")
        if key and get_reply_store().is_suppressed(key):
            return REASONS["opt_out"]
        if not automatic:
            return reading_hold() if knows_recipient(facts) else REASONS["recipient"]
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key) or facts.get("requested") is not True:
            return REASONS["intent"]
        account = get_x_config().account_id
        if not account or facts.get("account_id") != account:
            return REASONS["account"]
        policy = load_policy()
        if policy.permission_account != account or not policy.disclosure_confirmed:
            return REASONS["permission"]
        return reading_hold()
    except unreadable_errors():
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
    if not _asks_for_reply(record.summon_text, get_x_config().verified_username):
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
