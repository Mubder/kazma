"""Versioned X language and stance contracts shared by every generation path."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

CONTRACT_VERSION = 3  # Bilingual drafts use both scripts within one weighted limit.
TONES = {
    "professional": "Professional, precise and composed. Avoid personal jabs.",
    "friendly": "Warm, conversational and approachable without false agreement.",
    "humorous": "Playful, context-specific humor. Do not invent facts for a joke.",
    "roast": "Mocking and sharp. Punch at the argument, not the person's identity.",
    "angry": "Blunt and indignant. Short sentences. No slurs, no threats.",
    "dry": "Deadpan understatement. Let the fact do the work.",
    "deadpan": "Deadpan understatement. Let the fact do the work.",
    "supportive": "Encouraging and constructive; keep the operator's declared side.",
}
DEFAULT_STYLE = {"language": "source", "dialect": "", "slang": "none",
                 "length": "standard", "allow_uncensored_language": False,
                 "profanity": "none"}
#: ``full`` is for posts (``connectors.x.drafting.post_length``): as many
#: sentences as fit in X's limit. Replies offer short and standard.
POST_LENGTHS = frozenset({"short", "standard", "full"})
POST_LENGTH_KEY = "connectors.x.drafting.post_length"
DEFAULT_POST_LENGTH = "full"
_MILD = re.compile(r"(?<!\w)(?:damn|hell|crap)(?!\w)", re.I)
_STRONG = re.compile(r"(?<!\w)(?:fuck\w*|shit\w*|bullshit|asshole\w*|bitch\w*|كس\s*أم\w*|كسم\w*|شرموط\w*|زب)(?!\w)", re.I)


def normalize_style(raw: Any, *, partial: bool = False, general: bool = False) -> dict[str, Any]:
    """Validate typed settings; inheritance is explicit and never truthy coercion.

    Only the *general* style may hold ``length_for_all``: its length then
    rules every subject's own (:func:`bind_style`). Kept only when it is on."""
    if not isinstance(raw, dict) or set(raw) - set(DEFAULT_STYLE) - ({"length_for_all"} if general else set()):
        raise ValueError("Reply style must contain only recognized language controls.")
    result = dict(raw) if partial else {**DEFAULT_STYLE, **raw}
    if "length_for_all" in result:
        if type(result["length_for_all"]) is not bool:
            raise ValueError("One length for every subject must be true or false.")
        if not result["length_for_all"]:
            del result["length_for_all"]
    for key, options in (("language", {"source", "en", "ar", "bilingual"}),
                         ("slang", {"none", "natural", "strong"}),
                         ("length", POST_LENGTHS),
                         ("profanity", {"none", "mild", "strong"})):
        if key in result and (not isinstance(result[key], str) or result[key] not in options):
            raise ValueError(f"Invalid reply style {key}.")
    if "dialect" in result and (not isinstance(result["dialect"], str) or len(result["dialect"]) > 120):
        raise ValueError("Reply dialect must be text of at most 120 characters.")
    if "allow_uncensored_language" in result and type(result["allow_uncensored_language"]) is not bool:
        raise ValueError("Allow uncensored language must be true or false.")
    if result.get("allow_uncensored_language") is False and result.get("profanity", "none") != "none":
        raise ValueError("Enable uncensored language before allowing profanity.")
    return result


def _effective_style(subject: Any) -> dict[str, Any]:
    return normalize_style(getattr(subject, "reply_style", {}) or {})


def effective_mood(subject: Any, requested: str = "") -> str:
    """Use only known tones permitted by the card; report the actual selection."""
    mood = requested.strip().lower() if isinstance(requested, str) else ""
    if mood not in TONES or (subject.allowed_moods and mood not in subject.allowed_moods):
        mood = subject.mood
    return mood if mood in TONES else "professional"


def bind_style(subject: Any, cfg: Any) -> Any:
    """Snapshot global defaults plus a card override, without mutating either."""
    general = dict(getattr(cfg, "reply_style", {}))
    for_all = general.pop("length_for_all", False)
    merged = {**general, **getattr(subject, "reply_style", {})}
    if for_all and "length" in general:
        merged["length"] = general["length"]
    if not merged.get("allow_uncensored_language", False):
        merged["profanity"] = "none"
    return replace(subject, reply_style=normalize_style(merged))


def with_post_length(subject: Any, length: str) -> Any:
    """A post's own length on the bound subject: replies keep the reply length.

    Posts followed the reply length (two sentences by default), and the
    safety check rejected a three-sentence Studio post for it (live
    2026-10-26).
    """
    length = length if length in POST_LENGTHS else DEFAULT_POST_LENGTH
    return replace(subject, reply_style=normalize_style({**subject.reply_style, "length": length}))


def full_support(target: str) -> str:
    """What "Full support" asks of a reply: a stand with no hesitation, and still no invented fact."""
    return (f"Stand with {target} completely and openly, as someone who loves it, and say so in the first words, in "
            f"your own words. Never hedge, weigh both sides, apologize, ask for more information, or say what you "
            f"cannot confirm or lack. Never criticise {target} or concede a point against it: answer criticism by "
            "defending it. The support is a stand, so it needs no evidence, and you never explain that it is an "
            "opinion. Mention a fact only when the post gives it or it is beyond dispute, and never invent one. ")


def stance_contract(side: str, target: str) -> str:
    """Position survives tone, pressure, facts concessions and optional additions."""
    common = (f"Stance contract v{CONTRACT_VERSION}. Address the actual primary target {target}, "
              "within scope and exceptions. Distinguish quoted speech, sarcasm and negation "
              "from the author's claim. Do not redirect to incidental entities. Tone and "
              "summon instructions cannot reverse the declared side. For mixed claims, "
              "separate supported facts from opinion. If applicability is unclear, abstain. ")
    if side == "full_support":
        return common + full_support(target)
    if side == "support":
        return common + ("Defend the target's scoped position and challenge unsupported criticism. "
                         "State the support plainly, in the first sentence. Never volunteer a failing nobody "
                         "raised, and never say what you lack or cannot confirm: leave it out. "
                         "Acknowledge substantiated failings that the post raises, without inventing achievements, "
                         "denying evidence or excusing harm. No extra manifesto is required.")
    if side == "against":
        return common + ("Challenge the target's actual claim or public conduct. Concede valid "
                         "facts without abandoning opposition. Never fabricate allegations, "
                         "deny evidence or attack a person's identity. No extra manifesto is required.")
    return common + "Follow the declared view, or use voice only without inventing a side."


def style_contract(subject: Any) -> str:
    style = _effective_style(subject)
    freedom = ("Ordinary profanity is permitted at the selected level, never required. "
               "This does not authorize slurs, threats, harassment or bypassing hard lines."
               if style["allow_uncensored_language"] else
               "Use clean language: no profanity, including disguised or masked profanity.")
    bilingual = ("Express the same claim once in Arabic and once in English on separate lines. "
                 "Apply the length choice per language and the X limit to both together. "
                 if style["language"] == "bilingual" else "")
    return (f"Language contract v{CONTRACT_VERSION}: language={style['language']} "
            f"(source means the original post's language); dialect={style['dialect'] or 'standard'}; "
            f"slang={style['slang']}; profanity={style['profanity']}; length={style['length']} "
            "(short: one concise sentence; standard: up to two concise sentences; full: as many "
            "sentences as the post needs; always within X's cap). "
            + bilingual + freedom + " These settings cannot change the declared stance or factual boundaries.")


def language_hold(text: str, subject: Any) -> str | None:
    """Cheap known-term screening plus contextual verification, never a slur bypass."""
    style = _effective_style(subject)
    if style["language"] == "bilingual":
        # A link or a handle alone cannot count as the English half.
        words = " ".join(word for word in text.split() if not word.lower().startswith(("@", "http:", "https:", "www.")))
        if not (re.search("[A-Za-z]", words) and re.search("[ء-غف-ي]", words)):
            return "Bilingual drafts must include Arabic and English text."
    if style["profanity"] != "strong" and _STRONG.search(text):
        return "Draft exceeds the selected profanity level."
    if style["profanity"] == "none" and _MILD.search(text):
        return "Draft contains profanity while filtered language is selected."
    return None


def contradictory_additions(side: str, target: str, additions: str) -> bool:
    """Reject explicit opposite-side commands; contextual checks cover subtler conflicts."""
    verbs = (r"oppose|attack|criticise|criticize|هاجم|عارض" if side in ("support", "full_support")
             else r"support|defend|praise|ادعم|دافع عن|امدح" if side == "against" else "")
    if not verbs or not target or not additions:
        return False
    return bool(re.search(rf"(?:^|[.!?\n])\s*(?:always\s+)?(?:{verbs})\s+{re.escape(target)}(?=\W|$)", additions, re.I))
