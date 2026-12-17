"""Per-turn language lock — force reply language to match the **current** user message.

Cultural context, default ``agent.language``, and long Arabic (or English) history
bias models toward the first language of the session. This module detects the
*latest* user message script and emits a short system instruction that must
override history for that turn only.
"""

from __future__ import annotations

import re

__all__ = ["detect_user_language", "in_their_language", "language_lock_message", "operator_message"]

_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")
_LATIN_RE = re.compile(r"[A-Za-z]")

# Shared override so history cannot pin the session to the first language.
_HISTORY_OVERRIDE = (
    "HISTORY OVERRIDE: Earlier messages in this thread may be in another language. "
    "Ignore their language for *this* reply. Only the user's latest message "
    "determines the reply language. Switching when the user switches is required, "
    "not optional."
)

_name_ar = ("NAME: In Arabic refer to yourself only as كاظمه, and in the feminine: "
            "كاظمه تقترح، أنا جاهزة.")

# The lock governs the language of the reply's OWN words. It must never make
# the model withhold, translate or paraphrase stored content: on 2026-09-25 an
# English "list the posts we did not send" came back with every Arabic draft
# replaced by "I'm not printing the Arabic script this turn because the
# language lock ... is English-only". The operator's own drafts are data.
_QUOTED_MATERIAL = (
    "QUOTED MATERIAL IS EXEMPT: saved drafts, file contents, tool results, "
    "names and titles are reproduced exactly as stored, in their original "
    "script — never withheld, translated or paraphrased because of this lock. "
    "The lock applies to the words you write yourself."
)


def detect_user_language(text: str) -> str:
    """Return ``'ar'``, ``'en'``, ``'mixed'``, or ``'unknown'``.

    Uses script counts (Arabic vs Latin letters). Short pure-symbol messages
    are ``unknown``.
    """
    t = (text or "").strip()
    if not t:
        return "unknown"
    ar = len(_ARABIC_RE.findall(t))
    la = len(_LATIN_RE.findall(t))
    if ar == 0 and la == 0:
        return "unknown"
    if ar > 0 and la > 0:
        # Code-switch: whichever dominates; tie → mixed
        if ar >= la * 1.2:
            return "ar"
        if la >= ar * 1.2:
            return "en"
        return "mixed"
    if ar > 0:
        return "ar"
    return "en"


def in_their_language(user_text: str | None, english: str, arabic: str) -> str:
    """One of Kazma's fixed replies in the language of the message it answers.

    Arabic for an Arabic message, English for an English one, both (Arabic
    first) when the message does not say -- a photo, a code, a mix. Fixed
    replies were Arabic only, or Arabic with English in brackets, wherever
    they were written (roadmap theme 6, 2026-11): an English-speaking owner
    whose chat ran out of budget was told so in Arabic.
    """
    lang = detect_user_language(user_text or "")
    if lang == "ar":
        return arabic
    if lang == "en":
        return english
    return f"{arabic}\n{english}"


def operator_message(key: str, *, count: int | None = None, **values: object) -> str:
    """CLI and recovery reports have no incoming message to choose a language from."""
    from kazma_ui.i18n import t, t_plural

    def render(lang: str) -> str:
        if count is None:
            return t(key, lang, **values)
        return t_plural(key, count, lang, **values)

    return in_their_language(None, render("en"), render("ar"))


def language_lock_message(user_text: str) -> str:
    """System message enforcing reply language for this turn only."""
    lang = detect_user_language(user_text)
    if lang == "en":
        return (
            "LANGUAGE LOCK (this turn ONLY): The user's LATEST message is ENGLISH. "
            "You MUST write your reply in English only: no Arabic sentences, no "
            "Arabic greetings. Cultural context and agent.language do NOT override this. "
            f"{_HISTORY_OVERRIDE} "
            "Code, paths, and tool names stay as-is. "
            f"{_QUOTED_MATERIAL} "
            "Your English product name is Kazma."
        )
    if lang == "ar":
        return (
            "LANGUAGE LOCK (this turn ONLY): The user's LATEST message is ARABIC. "
            "You MUST reply in Arabic. English only for code/paths/identifiers. "
            f"{_HISTORY_OVERRIDE} "
            f"{_QUOTED_MATERIAL} "
            f"{_name_ar}"
        )
    if lang == "mixed":
        return (
            "LANGUAGE LOCK (this turn ONLY): The user mixed Arabic and English "
            "in their LATEST message. Mirror their mix; default the bulk of the "
            "reply to the language they used more. Do not force pure Arabic or pure English. "
            f"{_HISTORY_OVERRIDE} "
            f"{_QUOTED_MATERIAL} "
            f"{_name_ar}"
        )
    # Unclear script (emoji, numbers only): do NOT inherit session language —
    # that was the main cause of "stuck on first language". Prefer English
    # and wait for a clear next message.
    return (
        "LANGUAGE LOCK (this turn ONLY): User language is unclear from this message. "
        "Reply in English (short). Do not continue a previous Arabic (or other) "
        "session language just because history was Arabic. "
        f"{_HISTORY_OVERRIDE} "
        f"{_QUOTED_MATERIAL}"
    )
