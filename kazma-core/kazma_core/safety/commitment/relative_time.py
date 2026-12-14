"""Candidate relative-time resolver + remind conflict detection (Phase 0, §R2.4).

This is the heuristic implementation G1 (latency) and G2 (accuracy) measure.
It is deliberately heuristic — no extra LLM call (plan §R2.7). The two things
it must get right, because they are the CoPilot incident class:

  1. **Anchor resolution.** A relative phrase ("in 2 days") must bind to a
     memory event ("before the CoPilot reset") when one is referenced, NOT
     invent a new absolute event from ``request_at``. The incident happened
     because the agent treated "in 2 days" as the event date (now + 2d) and
     then overwrote the real ``copilot_next_reset = 2026-09-01``.

  2. **Ambiguity surfacing.** A bare relative phrase with a *relevant* event
     in memory but no explicit "before <event>" cue is ambiguous → clarify,
     never silently pick one interpretation.

Design notes
------------
- Language: EN + AR (Arabic-Indic + Eastern Arabic digits normalized).
  Arabic is a first-class corpus language (plan §R2.3), not an afterthought.
- Belief objects are free-text dates ("2026-09-01", "August 10, 02:48") —
  parsed leniently via ``dateutil`` when available, else ISO/fallbacks.
- The resolver NEVER overwrites a belief. A resolution implying a contradicting
  event date returns a conflict/clarify, not a silent supersede.
- This is a candidate: G2 measures its false-allow / false-clarify. If it
  cannot reach zero false-allow on held-out goldens at an acceptable clarify
  rate, plan §R2.2 triggers structured tool args before Phase 2.
"""

from __future__ import annotations

import functools
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone, tzinfo
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "TimeExpression",
    "RemindResolution",
    "parse_time_expressions",
    "resolve_remind",
    "detect_conflicts",
    "normalize_digits",
    "parse_belief_date",
    "parse_absolute_timing",
    "compact_relative_delta",
    "validate_timing_against_memory",
]


# ──────────────────────────────────────────────────────────────────────────
# Digit + language normalization
# ──────────────────────────────────────────────────────────────────────────

_AR_INDIC = "٠١٢٣٤٥٦٧٨٩"      # Arabic-Indic
_AR_EASTERN = "۰۱۲۳۴۵۶۷۸۹"    # Eastern Arabic (Persian/Urdu)
_DIGIT_MAP = str.maketrans(_AR_INDIC + _AR_EASTERN, "0123456789" * 2)


def normalize_digits(text: str) -> str:
    """Map Arabic-Indic / Eastern Arabic digits to ASCII 0-9."""
    return (text or "").translate(_DIGIT_MAP)


# ──────────────────────────────────────────────────────────────────────────
# Unit maps (EN + AR) → seconds
# ──────────────────────────────────────────────────────────────────────────

_UNIT_SECONDS_EN = {
    "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "hour": 3600, "hours": 3600, "hr": 3600, "hrs": 3600,
    "day": 86400, "days": 86400,
    "week": 604800, "weeks": 604800,
    "month": 2592000, "months": 2592000,  # 30d approx
}

# Arabic unit forms → (per_unit_seconds, implied_count_or_None).
#   implied_count: 1 (singular يوم), 2 (dual يومين), None (plural أيام —
#   needs a digit). _parse_ar resolves the count from the word form when no
#   digit is present, and binds direction to the nearest preceding قبل/بعد so
#   both "قبل يومين من X" (adjacent) and "قبل X بـيومين" (بـ prefix) resolve.
_AR_FORM_TO_SECS: dict[str, tuple[int, int | None]] = {
    # dual (implied count 2)
    "يومين": (86400, 2), "ساعتين": (3600, 2), "أسبوعين": (604800, 2),
    "اسبوعين": (604800, 2), "دقيقتين": (60, 2),
    # singular (implied count 1)
    "يوم": (86400, 1), "ساعة": (3600, 1), "أسبوع": (604800, 1),
    "اسبوع": (604800, 1), "دقيقة": (60, 1), "شهر": (2592000, 1),
    # plural (count comes from a digit)
    "ايام": (86400, None), "أيام": (86400, None), "ساعات": (3600, None),
    "أسابيع": (604800, None), "اسابيع": (604800, None),
    "دقائق": (60, None), "أشهر": (2592000, None), "اشهر": (2592000, None),
}


def _lead_seconds(count: int, unit: str) -> int | None:
    """Resolve (count, unit) → seconds, checking EN then AR tables."""
    u = unit.strip().lower()
    if u in _UNIT_SECONDS_EN:
        return count * _UNIT_SECONDS_EN[u]
    # AR keys are case-sensitive. _UNIT_SECONDS_AR never existed (only
    # _UNIT_SECONDS_EN and _AR_FORM_TO_SECS do), so this branch was a latent
    # NameError — unreachable today only because EN regexes don't emit AR
    # tokens. Use the real AR table (value is a (seconds, _) tuple) (audit).
    if unit in _AR_FORM_TO_SECS:
        per, _ = _AR_FORM_TO_SECS[unit]
        return count * per
    return None


# ──────────────────────────────────────────────────────────────────────────
# Regexes — relative time phrases (compiled once)
# ──────────────────────────────────────────────────────────────────────────

# "in 2 days", "in 30 minutes", "in 3 weeks"
_RE_IN_N_EN = re.compile(
    r"\bin\s+(\d+)\s+(min(?:ute)?s?|hrs?|hours?|days?|weeks?|months?)\b",
    re.IGNORECASE,
)
# "2 days before", "30 min before", "3 hours after"  (direction separate)
_RE_N_UNITS_EN = re.compile(
    r"(?<!\d)(\d++)\s++(min(?:ute)?s?|hrs?|hours?|days?|weeks?|months?)",  # a number read once, whole
    re.IGNORECASE,
)
# bare calendar relatives
_RE_CALENDAR_EN = re.compile(
    r"\b((?:the\s+)?day\s+after\s+tomorrow|tomorrow|next\s+week|next\s+month|in\s+a\s+week|in\s+a\s+day)\b",
    re.IGNORECASE,
)
# The same calendar relatives in Arabic, MSA and Gulf (roadmap theme 6,
# 2026-11): "بكرة الساعة 9 الصبح" found no time expression at all and asked
# when, while "tomorrow at 9am" fired at nine -- the resolver's docstring
# named the Arabic as handled. An optional و ("and") may lead.
_RE_CALENDAR_AR = re.compile(
    r"(?<![\w])و?("
    r"بعد\s+(?:بكرة|بكره|باجر|باچر|غد|الغد)"
    r"|بكرة|بكره|باجر|باچر|غدا|غداً|غدًا"
    r"|ال[أاإ]سبوع\s+(?:الجاي|الياي|القادم|المقبل)"
    r"|الشهر\s+(?:الجاي|الياي|القادم|المقبل)"
    r")(?![\w])"
)
# Scheduler-native compact shorthand: "5m", "24h", "1386m" (mirrors
# the scheduler's relative delays, cron.timing.resolve_timing). Without this the commitment
# gate rejects the exact format the schedule_task docstring advertises
# (incident 2026-08-16: "1386m" → "no time expression found").
_RE_COMPACT_EN = re.compile(r"\b(\d+)\s*(m|h)\b", re.IGNORECASE)

# Capture an optional digit + an Arabic unit form anywhere in text. Direction
# is bound separately (nearest قبل/بعد) so both adjacent and بـ-prefix
# structures resolve. Longer (dual) forms are listed before singular so the
# regex prefers them. The lookbehind/lookahead on Arabic letters (incl.
# tatweel + diacritics) prevent a unit matching INSIDE a longer word — e.g.
# "اسبوع" must not match inside the adjective "الاسبوعية", nor "شهر" inside
# "الشهرية" (those are event-alias words, not time units).
# Real Arabic letters only (excludes tatweel U+0640 + diacritics). Used for
# word-boundary guards so a unit matches after the بـ prefix's tatweel but NOT
# inside a larger word like "الاسبوعية" / "الشهرية".
_AR_LETTER_CLASS = r"[\u0621-\u063a\u0641-\u064a]"
_RE_AR_UNIT = re.compile(
    # A number read once, whole, and a whitespace run from its start: from
    # every position of a long run the old pattern rescanned it (quadratic).
    r"(?P<num>(?<!\d)\d++|(?<![٠-٩])[٠-٩]++)?(?<!\s)\s*+"
    r"(?<![\u0621-\u063a\u0641-\u064a])(?P<unit>يومين|ساعتين|أسبوعين|اسبوعين|دقيقتين|"
    r"يوم|ايام|أيام|ساعة|ساعات|أسبوع|اسبوع|أسابيع|اسابيع|دقيقة|دقائق|شهر|أشهر|اشهر)"
    r"(?![\u0621-\u063a\u0641-\u064a])"
)
_RE_AR_DIR = re.compile(r"(بعد|قبل)")
# Direction cue (before/after the event) — English
_RE_BEFORE_EVENT_EN = re.compile(
    r"\b(before|prior\s+to|ahead\s+of)\b", re.IGNORECASE
)
# Arabic "قبل ... من" (before ... of)
_RE_AR_BEFORE = re.compile(r"قبل")


# ──────────────────────────────────────────────────────────────────────────
# Event aliases — map belief predicates to text a user might write
# ──────────────────────────────────────────────────────────────────────────

# Canonical alias table. Extend as new functional predicates ship. Aliases are
# matched case-insensitively as substrings (word-boundary preferred).
_EVENT_ALIASES_EN: dict[str, tuple[str, ...]] = {
    "copilot_next_reset": (
        "copilot reset", "copilot monthly reset", "copilot next reset",
        "github copilot reset", "copilot renewal", "copilot quota",
    ),
    "grok_next_reset": (
        "grok reset", "grok weekly reset", "grok next reset",
        "supergrok reset", "supergrok renewal",
    ),
    "zcode_next_reset": ("zcode reset", "zcode weekly reset", "zcode next reset"),
    "claude_next_reset": ("claude reset", "claude next reset", "anthropic reset"),
    "cursor_next_reset": ("cursor reset", "cursor next reset"),
    "openai_next_reset": ("openai reset", "openai next reset"),
    "chatgpt_next_reset": ("chatgpt reset", "chatgpt next reset"),
    "subscription_ends": (
        "subscription ends", "subscription end", "sub ends", "sub end",
        "subscription reset", "subscription resets",
        "subscription renews", "subscription renewal",
    ),
}

_EVENT_ALIASES_AR: dict[str, tuple[str, ...]] = {
    "copilot_next_reset": (
        "إعادة تعيين copilot", "تجديد copilot", "copilot الشهرية",
        "اعادة copilot",
    ),
    "grok_next_reset": ("إعادة تعيين grok", "تجديد grok", "grok الاسبوعية"),
    "subscription_ends": (
        "انتهاء الاشتراك", "تجديد الاشتراك", "انتهاء اشتراك",
    ),
}


#: Predicate head tokens too common to identify a subject on their own.
_GENERIC_PREDICATE_HEADS = frozenset({
    "user", "owner", "person", "account", "current", "preferred", "default",
    "primary", "daily", "weekly", "monthly", "yearly", "next", "last",
    "system", "agent", "session", "email", "phone", "address", "value",
    # Short heads became matchable when matching went whole-word (2026-09-25);
    # these are the short ones that still say nothing about a subject.
    "due", "end", "day", "date", "time", "new", "old", "top", "set", "get",
    "app", "api", "key", "url", "age", "home", "work", "main", "plan",
})

#: Shortest head that can stand for its predicate. Five while aliases were
#: matched as raw substrings ("cursor" inside "cursory"); whole-word matching
#: makes three safe, so `tax_due` is found by "tax" as well as by "tax due".
_MIN_HEAD_LEN = 3


def event_aliases(predicate: str, lang: str = "en") -> list[str]:
    """Return text aliases for a belief predicate (derived + canonical)."""
    p = (predicate or "").strip().lower()
    out: list[str] = []
    if lang == "ar":
        out.extend(_EVENT_ALIASES_AR.get(p, ()))
    else:
        out.extend(_EVENT_ALIASES_EN.get(p, ()))
        # Derive aliases from the predicate name: "grok_next_reset" → "grok reset"
        base = p
        for suf in ("_next_reset", "_weekly_reset", "_quota_reset", "_reset_at"):
            if base.endswith(suf):
                base = base[: -len(suf)]
                break
        if base and base != p:
            out.append(f"{base} reset")
            out.append(f"{base} renewal")
        # The predicate spelled out, and its head token. "supergrok_heavy_reset"
        # matched nothing before: it ends in none of the suffixes above, so it
        # had no derived alias at all and the subject-scoping that depends on
        # this could never fire for it (2026-09-12).
        spelled = p.replace("_", " ").strip()
        if spelled and spelled != p:
            out.append(spelled)
        head = p.split("_", 1)[0]
        # Only a distinctive head. "user_timezone" → "user" would match almost
        # any sentence, and a false subject match turns an unrelated reminder
        # into a conflict.
        if len(head) >= _MIN_HEAD_LEN and head not in _GENERIC_PREDICATE_HEADS:
            out.append(head)
    # de-dup, preserve order
    seen: set[str] = set()
    return [a for a in out if not (a in seen or seen.add(a))]


# ──────────────────────────────────────────────────────────────────────────
# Date parsing for belief objects
# ──────────────────────────────────────────────────────────────────────────

# Trailing timezone qualifiers the model appends to belief dates, e.g.
# "2026-08-17 02:48 Kuwait (UTC+3)" or "2026-08-19 13:47 (+8)". Stripped so
# the numeric core parses; the wall-clock time is what matters for anchoring
# (incident 2026-08-16: these suffixes made the gate blind to the real reset
# dates, so a correct fire time was rejected as a "conflict").
# Each starts at a whitespace run's start and reads it once (possessive): from
# every position of a long run they rescanned it, 0.5 s per 4,000-character
# belief during reminder authorization.
_RE_TZ_QUALIFIER = re.compile(
    r"(?<!\s)\s++(?:kuwait|asia/kuwait|gmt|utc|local|local time)\s*+"
    r"(\((?:utc\s*+)?[+-]\d{1,2}(?::\d{2})?\))?$",
    re.IGNORECASE,
)
_RE_TZ_PAREN_ONLY = re.compile(r"(?<!\s)\s*+\((?:utc\s*+)?[+-]\d{1,2}(?::\d{2})?\)\s*+$", re.IGNORECASE)


def _strip_tz_qualifier(text: str) -> str:
    """Strip trailing timezone qualifiers (names, '(UTC+3)', '(+8)')."""
    out = _RE_TZ_QUALIFIER.sub("", text).strip()
    out = _RE_TZ_PAREN_ONLY.sub("", out).strip()
    return out


# A belief object is only a date if it looks like one. dateutil parses bare
# numbers: "31.22" (a RAM reading) and "5619785097518559" (a cloud uid) both
# come back as real instants, and the CoPilot guard then counted them as
# "stored dates" -- so every absolute or recurring booking was refused as
# "not within 2 days of any stored date", naming a memory that is not a date
# at all. 2026-12-01: the operator asked for a weekly report and could not
# book it because memory held ram_total_gb = "31.22".
_RE_MONTH_NAME = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b", re.IGNORECASE)
_RE_NUMERIC_DATE = re.compile(
    r"\s*(\d{1,4})\s*([-/.])\s*(\d{1,2})(?:\s*([-/.])\s*(\d{1,4}))?\s*")


def _looks_like_a_date(text: str) -> bool:
    """Whether *text* is plausibly a date, before handing it to dateutil.

    A month name is enough ("Sep 1"). A numeric form needs plausible ranges,
    and a dot-separated pair is not one: "31.22" is a measurement. Compact
    eight-digit dates (20260914) are accepted; longer digit runs are ids.
    """
    raw = (text or "").strip()
    if not raw:
        return False
    if _RE_MONTH_NAME.search(raw):
        return True
    m = _RE_NUMERIC_DATE.fullmatch(raw)
    if m:
        if m.group(4) is not None:  # three components: 2026-09-14, 14.09.2026
            return True
        if m.group(2) == ".":       # "31.22" — not a date
            return False
        first, second = int(m.group(1)), int(m.group(3))
        return (first <= 31 and 1 <= second <= 12) or (
            first <= 12 and 1 <= second <= 31)
    return bool(re.fullmatch(r"\d{8}", raw))


def parse_belief_date(obj: str, *, default_year: int | None = None) -> datetime | None:
    """Leniently parse a belief object into a UTC datetime.

    Belief objects are free text: "2026-09-01", "August 10, 2026 02:48",
    "Sep 1", "2026-08-17 02:48 Kuwait (UTC+3)". Tries ISO, then a tz-qualifier
    strip + retry, then dateutil, then a few common formats. Returns None if
    unparseable (the caller treats an unparseable event date as
    "event referenced but date unknown" → clarify, never invent).
    """
    raw = normalize_digits((obj or "").strip())
    if not raw:
        return None
    # Strip trailing timezone-ish noise / local qualifiers the model appends.
    raw_clean = re.sub(r"(?<!\s)\s++(local|local time|utc|gmt)$", "", raw, flags=re.I)
    raw_clean = _strip_tz_qualifier(raw_clean) or raw_clean

    # 1. ISO 8601 (with or without time/tz)
    iso_candidates = [raw_clean]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_clean):
        iso_candidates.append(raw_clean + "T00:00:00")
    for cand in iso_candidates:
        try:
            dt = datetime.fromisoformat(cand.replace("Z", "+00:00"))
            return _to_utc(dt)
        except ValueError:
            pass

    # 2. dateutil (best effort — optional dep). Gated on the text looking like
    # a date: a belief object that is not a date must stay undated, or the
    # guard below treats a RAM reading as a stored event date.
    if not _looks_like_a_date(raw_clean):
        return None
    try:
        from dateutil import parser as _du_parser  # type: ignore

        dt = _du_parser.parse(raw_clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass

    # 3. Common explicit formats
    for fmt in ("%B %d, %Y %H:%M", "%B %d, %Y", "%b %d, %Y", "%B %d %Y",
                "%d %B %Y", "%d %b %Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            dt = datetime.strptime(raw_clean, fmt)
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def parse_absolute_timing(timing: str, *, zone: tzinfo | None = None) -> datetime | None:
    """Parse a schedule_task ``timing`` arg as an ABSOLUTE datetime, or None.

    Accepts ISO 8601 forms (``2026-08-19``, ``2026-08-19T05:17:00+00:00``,
    trailing ``Z``). Returns ``None`` for relative values (``2d``,
    ``in 2 days``, ``tomorrow``, ``next week``) so the caller falls back to
    chat-text resolution. This is stricter than ``parse_belief_date`` on
    purpose: only a real absolute timestamp counts as "the model already
    resolved the fire time" (PR4 / Class C — incident 2026-08-12).

    A time with no offset is in *zone* -- the operator's zone, as the
    scheduler reads it (Scheduled audit SCH-E03). It was read as UTC here, and
    the gate rewrote the booking to that instant: "09:00" booked from chat
    fired at 12:00 for an operator in Asia/Kuwait. *zone* None keeps UTC for
    callers that compare stored dates.
    """
    raw = normalize_digits((timing or "").strip())
    if not raw:
        return None
    candidates = [raw]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        candidates.append(raw + "T00:00:00")
    for cand in candidates:
        try:
            dt = datetime.fromisoformat(cand.replace("Z", "+00:00").replace("z", "+00:00"))
        except ValueError:
            continue
        if dt.tzinfo is None and zone is not None:
            dt = dt.replace(tzinfo=zone)
        return _to_utc(dt)
    return None


# ── Recurrence and clock times in what the user said (SCH-E05) ───────────
#
# "Remind me every day at 9am" reached the gate as timing "daily at 9am",
# which no rule here read: the gate denied it ("pass Nm/Nh or ISO") or, when
# the text held any relative phrase ("starting tomorrow"; the Arabic "كل يوم",
# where يوم reads as one day), allowed it and REWROTE it to one fire at
# request_at + 1 day -- the recurrence and the 09:00 both gone.

# Phrases, not words: "daily standup" or "my weekly report" are not a request
# to repeat, and "يومين" (two days) begins with "يومي".
_RE_RECURRING_EN = re.compile(
    r"\b(every\s+(day|morning|evening|night|week|weekday|monday|tuesday|wednesday|thursday|friday|"
    r"saturday|sunday|mon|tue|wed|thu|fri|sat|sun)s?|each\s+(day|morning|evening|week)"
    r"|daily\s+at|weekdays\s+at|on\s+weekdays|remind\s+me\s+(daily|weekly))\b",
    re.IGNORECASE,
)
_RE_RECURRING_AR = re.compile(
    r"(كل\s*(يوم|صباح|مساء|ليلة|أسبوع|اسبوع|اثنين|إثنين|ثلاثاء|أربعاء|اربعاء|خميس|جمعة|سبت|أحد|احد)"
    r"(?![ء-ي])"
    r"|(يوميا|يومياً|يوميًا|أسبوعيا|اسبوعيا|أسبوعياً|اسبوعياً)(?![ء-ي]))"
)


def is_recurring_request(text: str | None) -> bool:
    """Whether the user asked for something that repeats (English or Arabic)."""
    norm = normalize_digits(text or "")
    return bool(_RE_RECURRING_EN.search(norm) or _RE_RECURRING_AR.search(norm))


_RE_CLOCK_EN = re.compile(
    r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?(?![\d:])", re.IGNORECASE)
_RE_CLOCK_AR = re.compile(
    r"(?:الساعة|الساعه|ساعة)\s*(\d{1,2})(?::(\d{2}))?\s*"
    r"(الصبح|صباحا|صباحاً|صباحًا|صباح|الظهر|العصر|مساء|مساءً|مساءا|المساء|الليل|بالليل|ليلا|ليلاً)?"
)
_AR_PM = ("الظهر", "العصر", "مساء", "مساءً", "مساءا", "المساء", "الليل", "بالليل", "ليلا", "ليلاً")


def _clock_in_text(text: str | None) -> tuple[int, int] | None:
    """The time of day the user named ("at 9am", "at 21:30", "الساعة 9 الصبح"), or None."""
    norm = normalize_digits(text or "")
    m = _RE_CLOCK_EN.search(norm)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        ampm = (m.group(3) or "").replace(".", "").lower()
        if ampm:
            if not 1 <= hour <= 12:
                return None
            hour = hour % 12 + (12 if ampm == "pm" else 0)
    else:
        m = _RE_CLOCK_AR.search(norm)
        if not m:
            return None
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        if m.group(3) in _AR_PM and hour < 12:
            hour += 12
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


# Same form cron.timing.resolve_timing accepts for relative delays.
_RE_NATIVE_COMPACT = re.compile(r"^(\d+)\s*(m|h)$", re.IGNORECASE)


def compact_relative_delta(timing: str) -> timedelta | None:
    """Return the delay for scheduler-native ``5m`` / ``2h``, else None.

    This is the format ``schedule_task`` advertises. It is an explicit
    from-now delay, not an invented calendar date (the CoPilot class).
    """
    raw = normalize_digits((timing or "").strip())
    m = _RE_NATIVE_COMPACT.fullmatch(raw)
    if not m:
        return None
    n = int(m.group(1))
    if n < 0:
        return None
    return timedelta(minutes=n) if m.group(2).lower() == "m" else timedelta(hours=n)


def validate_timing_against_memory(
    timing: str,
    memory_beliefs: list[dict[str, Any]],
    *,
    window: timedelta | None = None,
    user_text: str | None = None,
    request_at: datetime | None = None,
    require_subject_match: bool = False,
    zone: tzinfo | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Validate a ``timing`` arg against stored beliefs (CoPilot guard).

    *zone* is the operator's zone: a time without an offset is read there,
    as the scheduler reads it (SCH-E03).

    Returns ``(consistency, matched_belief)`` where consistency is:

    * ``"not_absolute"``  — timing cannot be resolved to an instant.
    * ``"user_asserted"`` — the timing matches a date the user stated in this
      turn → the user is the source, not the model → allow.
    * ``"no_memory"``     — no belief (in scope) has a parseable date →
      nothing to contradict → allow.
    * ``"consistent"``    — within ``window`` (default 2 days) of a belief date.
    * ``"conflict"``      — a belief about this subject exists and the timing is
      far from it → the model may have invented it (the CoPilot class).

    Three things this does that the first version did not, each paid for by a
    real failure:

    **A date the user just typed is not an invention.** The whole guard exists
    to catch a model fabricating a date that contradicts what the user told it.
    When the timing matches a date in the user's own message this turn, that
    premise does not hold -- and the case where it misfired is precisely the
    one that matters: the operator *correcting* a stale belief. On 2026-09-12
    they said the reset had moved to September 14, and the guard refused the
    new date because it disagreed with the old one. A guard that blocks
    corrections keeps memory wrong.

    **Only beliefs about the same subject count.** ``memory_beliefs`` is every
    functional belief the tenant has, so "far from all of them" fired for any
    genuinely new date, and "near one of them" could be satisfied by an
    unrelated coincidence. Scoping to beliefs the text actually refers to makes
    ``conflict`` mean "you gave a date for X that contradicts what I know about
    X", which is the thing worth blocking.

    **Relative timings are checked too.** ``"2660m"`` was the same instant as
    the ISO string it was substituted for, and returned ``not_absolute`` --
    so the guard could be sidestepped by writing the time a different way.
    Given ``request_at``, a compact offset is resolved and checked like any
    other. Without a subject match, an offset of 24 hours or less lands on
    ``no_memory`` and is allowed, so "remind me in 10 minutes" stays
    friction-free. A longer offset is compared with stored dates.
    """
    win = window if window is not None else timedelta(days=2)

    abs_dt = parse_absolute_timing(timing, zone=zone)
    if abs_dt is None and request_at is not None:
        delta = compact_relative_delta(timing)
        if delta is not None:
            abs_dt = _to_utc(request_at) + delta
    if abs_dt is None:
        return ("not_absolute", None)

    # 1. Did the user themselves name this moment in this turn?
    if user_text:
        try:
            for expr in parse_time_expressions(user_text, request_at=request_at, zone=zone):
                if expr.kind == "absolute" and expr.absolute is not None:
                    if abs(abs_dt - _to_utc(expr.absolute)) <= win:
                        return ("user_asserted", None)
        except Exception:  # pragma: no cover - never fail a check on a parse
            pass

    # 2. Narrow to beliefs this text is actually about, when it names one.
    #
    # When it names none, the default stays conservative -- compare against
    # everything. That is deliberate and was learned the hard way: the CoPilot
    # incident's second turn is the user saying a bare "yes" while the model
    # sends an invented absolute date. "yes" names no subject, but the
    # conversation is still about the reset, and treating contentless text as
    # "nothing to contradict" hands the invention straight through.
    #
    # `require_subject_match` opts out of that fallback, and only the relative
    # path uses it. An offset from now ("10m") makes no claim about when an
    # event happens unless it is tied to a subject, so guarding it against
    # every unrelated belief would refuse "remind me in 10 minutes" for no
    # reason. An absolute date is a claim either way, so it keeps the
    # conservative default.
    scoped = list(memory_beliefs or [])
    preds: set[str] = set()
    if user_text:
        try:
            preds = {p for p, _, _ in _match_events(user_text, scoped)}
        except Exception:  # pragma: no cover
            preds = set()
    if preds:
        scoped = [
            b for b in scoped
            if str(b.get("predicate") or "").strip().lower() in preds
        ]
    elif require_subject_match:
        # A short offset ("10m", "in 2 hours") names no stored event. A long
        # one is how a refused date was rewritten as minutes ("2660m") and
        # skipped this guard. Past 24 hours, compare it with the beliefs
        # anyway.
        #
        # The exemption also covers a caller that passes no text at all (the
        # recurrence path: "every mon at 09:00" names no subject, and the
        # first occurrence is derived from the rule, not claimed for an event).
        _short = timedelta(hours=24)
        _delta = (
            compact_relative_delta(timing) if request_at is not None else None
        )
        if _delta is None or _delta <= _short:
            return ("no_memory", None)

    belief_dates: list[tuple[datetime, dict[str, Any]]] = []
    for b in scoped:
        bd = parse_belief_date(str(b.get("object", "")))
        if bd is not None:
            belief_dates.append((bd, b))

    if not belief_dates:
        return ("no_memory", None)

    for bd, b in belief_dates:
        if abs(abs_dt - bd) <= win:
            return ("consistent", b)
    return ("conflict", None)


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


# ──────────────────────────────────────────────────────────────────────────
# Result types
# ──────────────────────────────────────────────────────────────────────────

@dataclass
class TimeExpression:
    """One parsed time phrase."""
    phrase: str
    kind: str            # relative_from_now | relative_before_event | absolute | calendar
    lead: timedelta | None = None
    absolute: datetime | None = None
    direction: str = "after"   # before | after (for event-anchored)
    event_predicate: str | None = None


@dataclass
class RemindResolution:
    """Full resolution of a remind intent."""
    fire_at: datetime | None = None
    decision: str = "clarify"        # allow | clarify | deny
    reason: str = ""
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    anchor: str = "none"             # request_at | <belief_id/predicate> | none
    overwrite_belief: bool = False   # always False from this resolver
    time_expressions: list[TimeExpression] = field(default_factory=list)
    matched_events: list[str] = field(default_factory=list)
    # When decision == "clarify" due to a nearby-event ambiguity, the from-now
    # candidate is retained so the autonomous mode can allow-with-best-guess
    # instead of forcing a question (plan §9 Phase 6).
    candidate_fire_at: datetime | None = None
    # Phase 3: the concrete fire_at options for the clarify card. "memory_anchor"
    # = event_at − lead; "from_now" = request_at + lead. The card offers both.
    option_fire_ats: dict[str, datetime] = field(default_factory=dict)


# ──────────────────────────────────────────────────────────────────────────
# Phrase parsing
# ──────────────────────────────────────────────────────────────────────────

# Absolute calendar date (ISO or "on YYYY-MM-DD"). Anchors to itself, not to
# request_at or an event — no overwrite risk.
_RE_ABSOLUTE_DATE = re.compile(
    r"\b(?P<date>\d{4}-\d{2}-\d{2})(?:[ T](?P<time>\d{2}:\d{2}(?::\d{2})?))?"
)

# The same date written the way people write it: "September 14, 2026 at 2:48 AM",
# "Sept 14 2026", "14 September 2026".
#
# `parse_belief_date` has understood all of these from the start -- it is how
# belief objects are stored -- but the expression parser only ever matched ISO.
# So an operator who typed "Weekly SuperGrok Heavy Resets September 14, 2026 at
# 2:48 AM" was told "no time expression found", while the identical string
# stored as a belief parsed perfectly (incident 2026-09-12). One module, two
# date vocabularies, and the narrower one faced the human.
#
# This only locates the substring; `parse_belief_date` does the actual parsing,
# so the two can no longer drift apart.
_MONTHS = (
    "january|february|march|april|may|june|july|august|september|october|"
    "november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec"
)
_RE_MONTH_NAME_DATE = re.compile(
    r"\b(?:"
    rf"(?:{_MONTHS})\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}"  # September 14, 2026
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTHS})\.?,?\s+\d{{4}}"  # 14 September 2026
    r")"
    r"(?:\s*(?:at|@)?\s*\d{1,2}(?::\d{2})?\s*(?:am|pm)?)?",
    re.IGNORECASE,
)


def _parse_ar(norm: str) -> list[TimeExpression]:
    """Parse Arabic time phrases (singular / dual / plural + بـ prefix).

    Direction is bound to the nearest preceding بعد/قبل so both structures
    resolve correctly:
      • "قبل يومين من إعادة …"   (adjacent)
      • "قبل إعادة … بـيومين"    (بـ prefix; direction word is separated
                                  from the unit by the event phrase)
    A bare unit with no preceding direction word defaults to "after" (from-now).
    """
    out: list[TimeExpression] = []
    dir_matches = list(_RE_AR_DIR.finditer(norm))
    for um in _RE_AR_UNIT.finditer(norm):
        form = um.group("unit")
        info = _AR_FORM_TO_SECS.get(form)
        if info is None:
            continue
        per_unit, default_count = info
        num = um.group("num")
        count = int(num) if num else default_count
        if count is None:
            continue  # plural with no digit → ambiguous count, skip
        nearest = None
        for dm in dir_matches:
            if dm.start() <= um.start():
                nearest = dm.group(1)
            else:
                break
        direction = "before" if nearest == "قبل" else "after"
        out.append(TimeExpression(
            phrase=um.group(0),
            kind="relative_before_event" if direction == "before" else "relative_from_now",
            lead=timedelta(seconds=count * per_unit), direction=direction,
        ))
    return out


def parse_time_expressions(
    text: str, *, request_at: datetime | None = None, zone: tzinfo | None = None,
) -> list[TimeExpression]:
    """Extract all time expressions from *text*. Pure parse — no anchoring.

    A date and time the user typed without an offset is in *zone* (the
    operator's), UTC when it is None."""
    norm = normalize_digits(text or "")
    exprs: list[TimeExpression] = []

    # --- Arabic (singular/dual/plural + بـ prefix) ---
    exprs.extend(_parse_ar(norm))

    # --- English: "in N units" (from-now default; before/after refined later) ---
    for m in _RE_IN_N_EN.finditer(norm):
        count = int(m.group(1))
        secs = _lead_seconds(count, m.group(2))
        if secs is not None:
            exprs.append(TimeExpression(
                phrase=m.group(0), kind="relative_from_now",
                lead=timedelta(seconds=secs), direction="after",
            ))
    # --- English: bare "N units" (e.g. "2 days before") — capture count+unit ---
    for m in _RE_N_UNITS_EN.finditer(norm):
        if m.group(0) in {e.phrase for e in exprs}:
            continue
        count = int(m.group(1))
        secs = _lead_seconds(count, m.group(2))
        if secs is not None:
            # direction determined by a nearby before/after cue in resolve_remind
            exprs.append(TimeExpression(
                phrase=m.group(0), kind="relative_from_now",
                lead=timedelta(seconds=secs), direction="after",
            ))

    # --- Compact scheduler shorthand ("5m", "24h", "1386m") ---
    for m in _RE_COMPACT_EN.finditer(norm):
        if m.group(0) in {e.phrase for e in exprs}:
            continue
        unit = m.group(2).lower()
        secs = 60 if unit == "m" else 3600
        exprs.append(TimeExpression(
            phrase=m.group(0), kind="relative_from_now",
            lead=timedelta(seconds=int(m.group(1)) * secs), direction="after",
        ))

    # --- bare calendar relatives (tomorrow, next week) ---
    for m in _RE_CALENDAR_EN.finditer(norm):
        word = m.group(1).lower()
        if "after tomorrow" in word:
            lead = timedelta(days=2)
        elif "tomorrow" in word or "a day" in word:
            lead = timedelta(days=1)
        elif "week" in word:
            lead = timedelta(weeks=1)
        else:
            lead = timedelta(days=30)
        exprs.append(TimeExpression(
            phrase=m.group(0), kind="calendar",
            lead=lead, direction="after",
        ))
    for m in _RE_CALENDAR_AR.finditer(norm):
        word = m.group(1)
        if word.startswith("بعد"):
            lead = timedelta(days=2)
        elif "سبوع" in word:
            lead = timedelta(weeks=1)
        elif word.startswith("الشهر"):
            lead = timedelta(days=30)
        else:
            lead = timedelta(days=1)
        exprs.append(TimeExpression(
            phrase=m.group(0), kind="calendar",
            lead=lead, direction="after",
        ))

    # --- absolute calendar dates ("on 2026-08-30", "في 2026-08-30") ---
    for m in _RE_ABSOLUTE_DATE.finditer(norm):
        try:
            d = datetime.fromisoformat(m.group("date"))
            t = m.group("time")
            if t:
                hh, mm, *_ = (int(x) for x in t.split(":"))
                d = d.replace(hour=hh, minute=mm)
            exprs.append(TimeExpression(
                phrase=m.group(0), kind="absolute",
                absolute=_to_utc(d.replace(tzinfo=zone or timezone.utc)), direction="after",
            ))
        except ValueError:
            continue

    # --- absolute dates in month-name form ("September 14, 2026 at 2:48 AM") ---
    # Parsed by parse_belief_date, the same function that reads belief objects,
    # so the two can never disagree about what a date looks like again.
    for m in _RE_MONTH_NAME_DATE.finditer(norm):
        phrase = m.group(0)
        if any(phrase in e.phrase or e.phrase in phrase for e in exprs):
            continue  # an ISO match already covered this span
        d = parse_belief_date(phrase)
        if d is not None:
            exprs.append(TimeExpression(
                phrase=phrase, kind="absolute", absolute=d, direction="after",
            ))

    return exprs


# ──────────────────────────────────────────────────────────────────────────
# Conflict detection
# ──────────────────────────────────────────────────────────────────────────

def detect_conflicts(
    proposed_fire_at: datetime | None,
    memory_beliefs: list[dict[str, Any]],
    *,
    matched_event_predicate: str | None = None,
    lead: timedelta = timedelta(0),
) -> list[dict[str, Any]]:
    """Report differing dates for the named event, never unrelated dates.

    Add the reminder lead back before comparing. A from-now reminder
    without a subject makes no claim about a stored event.
    """
    if proposed_fire_at is None or not matched_event_predicate:
        return []
    implied = _to_utc(proposed_fire_at + lead).date()
    conflicts = []
    for belief in memory_beliefs:
        if str(belief.get("predicate") or "").strip().lower() != matched_event_predicate:
            continue
        known = parse_belief_date(str(belief.get("object") or ""))
        if known is not None and known.date() != implied:
            conflicts.append({
                "predicate": matched_event_predicate,
                "implied_date": implied.isoformat(),
                "stored_date": known.date().isoformat(),
            })
    return conflicts


# ──────────────────────────────────────────────────────────────────────────
# Event matching
# ──────────────────────────────────────────────────────────────────────────

@functools.lru_cache(maxsize=512)
def _latin_alias_re(alias: str) -> re.Pattern[str]:
    # Whole word on the left; on the right the common English endings are
    # allowed, so "grok resets" and "subscription renewed" still match.
    return re.compile(rf"(?<![a-z0-9]){re.escape(alias)}(?:s|es|d|ed|ing)?(?![a-z0-9])")


def _alias_in_text(alias: str, norm: str) -> bool:
    """Does the (lower-cased, digit-normalised) text mention *alias*?

    This was a raw substring test while the table above promised word
    boundaries, so the head alias "cursor" matched "a cursory look" and pulled
    an unrelated reminder into the cursor-reset date check -- and short heads
    had to be banned outright. Latin-script aliases now match as whole words.
    Arabic ones stay substring on purpose: Arabic attaches clitics to the word
    itself (و، ب، ل، ال), so "وانتهاء الاشتراك" has no boundary before the alias.
    """
    a = alias.lower()
    if not a:
        return False
    if not a.isascii():
        return a in norm
    return _latin_alias_re(a).search(norm) is not None


def _match_events(
    text: str, memory_beliefs: list[dict[str, Any]],
) -> list[tuple[str, datetime | None, str]]:
    """Find memory beliefs referenced in *text*.

    Returns [(predicate, event_at_or_None, alias_matched), ...].
    """
    norm = normalize_digits(text or "").lower()
    hits: list[tuple[str, datetime | None, str]] = []
    seen_pred: set[str] = set()
    for b in memory_beliefs:
        pred = str(b.get("predicate") or "").strip().lower()
        if not pred or pred in seen_pred:
            continue
        for lang in ("en", "ar"):
            for alias in event_aliases(pred, lang=lang):
                if _alias_in_text(alias, norm):
                    obj = str(b.get("object") or "")
                    event_at = parse_belief_date(obj)
                    hits.append((pred, event_at, alias))
                    seen_pred.add(pred)
                    break
            if pred in seen_pred:
                break
    return hits


def _has_before_cue(text: str) -> bool:
    norm = normalize_digits(text or "")
    if _RE_BEFORE_EVENT_EN.search(norm):
        return True
    if _RE_AR_BEFORE.search(norm):
        return True
    return False


# ──────────────────────────────────────────────────────────────────────────
# Public: full remind resolution
# ──────────────────────────────────────────────────────────────────────────

# Window within which an unmentioned memory event is "plausibly relevant" to a
# from-now relative phrase, triggering a clarify. Tunable; measured by G2.
_RELEVANCE_WINDOW = timedelta(days=7)


def resolve_remind(
    text: str,
    *,
    request_at: datetime,
    memory_beliefs: list[dict[str, Any]] | None = None,
    lang_hint: str = "auto",
    relevance_window: timedelta | None = None,
    zone: tzinfo | None = None,
) -> RemindResolution:
    """Resolve a remind intent to a fire_at or a clarify/deny.

    *zone* is the operator's zone: a date the user typed without an offset is
    read there, and a calendar relative with a time of day ("tomorrow at
    9am", "بكرة الساعة 9 الصبح") fires at that time there -- it added a bare
    day to the request time (SCH-E05).

    Decision logic (plan §3.7, §3.4):

    - **before <event>** + memory has event date → anchor to event,
      fire_at = event_at − lead. **clarify** on conflicting dates, otherwise **allow**.
    - **relative from now**, no event mention, no relevant nearby event →
      fire_at = request_at + lead. **allow**.
    - **relative from now**, no event mention, BUT a memory event falls within
      the relevance window of the from-now fire → **ambiguous → clarify**
      ("did you mean before <event>?"). This is the CoPilot guard.
    - **event mentioned + relative time but no before/after cue** → ambiguous
      (relation unclear) → **clarify**.
    - **event mentioned but date unparseable** → **clarify** (never invent).
    - **no time expression at all** → **clarify** (missing slot).
    """
    memory_beliefs = memory_beliefs or []
    res = RemindResolution(anchor="none", overwrite_belief=False)
    res.time_expressions = parse_time_expressions(text, request_at=request_at, zone=zone)
    matched = _match_events(text, memory_beliefs)
    res.matched_events = [p for p, _, _ in matched]
    before_cue = _has_before_cue(text)
    exprs = res.time_expressions

    if not exprs:
        res.decision = "clarify"
        res.reason = "no time expression found — ask when to fire"
        return res

    # Single expression path (multi-goal is out of scope for the candidate;
    # resolve_remind handles one fire_at. Multi-act ordering is plan §3.10.)
    expr = exprs[0]

    # Case 1: explicit "before <event>" + memory event date known
    if before_cue and matched:
        pred, event_at, _alias = matched[0]
        if event_at is None:
            res.decision = "clarify"
            res.reason = f"event {pred!r} referenced but date unparseable — ask"
            res.anchor = pred
            return res
        if expr.lead is None:
            # "before the reset" with no lead → default 1 day before? clarify.
            res.decision = "clarify"
            res.reason = "before <event> but no lead given — ask how far before"
            res.anchor = pred
            return res
        # direction before → event_at - lead
        fire_at = event_at - expr.lead
        res.anchor = pred
        res.conflicts = detect_conflicts(
            fire_at, memory_beliefs, matched_event_predicate=pred, lead=expr.lead,
        )
        if res.conflicts:
            res.decision = "clarify"
            res.reason = f"conflicting dates for {pred!r} in memory — ask which date to use"
            return res
        res.fire_at = fire_at
        res.decision = "allow"
        res.reason = f"anchored to memory {pred}={event_at.date()}; fire = event - {expr.lead}"
        return res

    # Case 2: event mentioned + relative time but no before/after cue → ambiguous
    if matched and not before_cue:
        pred, _ev_at, _alias = matched[0]
        res.decision = "clarify"
        res.reason = (
            f"event {pred!r} mentioned with a relative time but no "
            "'before/after' cue — ask whether fire is before/after the event"
        )
        res.anchor = pred
        # Phase 3: concrete fire_at options for the clarify card.
        if _ev_at is not None and expr.lead is not None:
            res.option_fire_ats = {
                "memory_anchor": _ev_at - expr.lead,
                "from_now": request_at + expr.lead,
            }
        return res

    # Case 3: relative from now, no event mentioned
    if not matched:
        # from-now fire candidate
        if expr.kind in ("relative_from_now", "calendar") and expr.lead is not None:
            fire_at = request_at + expr.lead
            # A whole-day lead with a named time of day: that day, at that time.
            whole_days = expr.lead.total_seconds() % 86400 == 0
            clock = _clock_in_text(text) if whole_days and zone is not None else None
            if clock is not None:
                day = (request_at.astimezone(zone) + expr.lead).date()
                fire_at = _to_utc(datetime.combine(day, time(*clock), tzinfo=zone))
            # check for a *relevant* unmentioned nearby event → ambiguous
            window = relevance_window if relevance_window is not None else _RELEVANCE_WINDOW
            nearby = _nearby_unmentioned_event(fire_at, memory_beliefs, window)
            if nearby:
                pred, event_at = nearby
                res.decision = "clarify"
                res.reason = (
                    f"relative time with no anchor, but memory event {pred!r} "
                    f"({event_at.date()}) is within the relevance window — ask "
                    f"whether you mean before {pred!r} or from now"
                )
                res.anchor = "request_at"
                res.fire_at = None
                res.candidate_fire_at = fire_at  # retained for autonomous mode
                # Phase 3: concrete fire_at options for the clarify card.
                res.option_fire_ats = {
                    "memory_anchor": event_at - expr.lead,
                    "from_now": fire_at,
                }
                return res
            res.fire_at = fire_at
            res.anchor = "request_at"
            res.decision = "allow"
            res.reason = f"anchored to request_at; fire = request + {expr.lead}"
            return res
        if expr.kind == "absolute" and expr.absolute is not None:
            res.fire_at = expr.absolute
            res.anchor = "absolute"
            res.decision = "allow"
            res.reason = "absolute date"
            return res
        # expr present but unusable
        res.decision = "clarify"
        res.reason = "time expression present but not resolvable — ask"
        return res

    # Fallback (shouldn't reach)
    res.decision = "clarify"
    res.reason = "unable to resolve — ask"
    return res


def _nearby_unmentioned_event(
    fire_at: datetime, memory_beliefs: list[dict[str, Any]], window: timedelta,
) -> tuple[str, datetime] | None:
    """Return a memory event whose date is within ±window of *fire_at*."""
    for b in memory_beliefs:
        pred = str(b.get("predicate") or "").strip().lower()
        event_at = parse_belief_date(str(b.get("object") or ""))
        if event_at is None:
            continue
        if abs((event_at - fire_at).total_seconds()) <= window.total_seconds():
            return pred, event_at
    return None
