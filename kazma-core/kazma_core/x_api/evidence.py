"""Deterministic source timestamp and provenance checks before factual release."""

from __future__ import annotations

import hashlib
import math
import time
from datetime import UTC, datetime
from typing import Any

STALE_EVIDENCE = "Source exceeds this card's permitted factual evidence age."


def _publication_time(value: Any, *, now: float | None = None) -> float | None:
    """Accept a past finite epoch or an unambiguous ISO date/time, never truthiness."""
    now = time.time() if now is None else now
    if type(value) in (int, float):
        try:
            stamp = float(value)
        except OverflowError:
            return None
    elif isinstance(value, str):
        text = value.strip()
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if len(text) == 10:
                parsed = parsed.replace(tzinfo=UTC)
            elif parsed.tzinfo is None:
                return None
            stamp = parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            return None
    else:
        return None
    return stamp if math.isfinite(stamp) and 0 < stamp <= now else None


def source_age(source: dict[str, Any], *, max_age_days: int, now: float | None = None) -> int:
    """How many days old *source* is, once it is past *max_age_days*.

    0 while it is within them, and for a source with no usable date:
    ``source_hold`` refuses that one whatever the age allowed.
    """
    now = time.time() if now is None else now
    stamp = _publication_time(source.get("published_at"), now=now)
    if stamp is None or now - stamp <= max_age_days * 86400:
        return 0
    return max(int((now - stamp) // 86400), max_age_days + 1)


def source_hold(source: dict[str, Any], *, max_age_days: int | None = 30, now: float | None = None,
                dated: bool = True) -> str:
    """A stale, shortened or unverifiable passage needs attended factual review.

    ``max_age_days=None`` asks everything but the age: for a person who was
    told it (``source_age``). ``dated=False`` asks for no publication time
    either: a web page rarely says one (the owner's override, ``source_age``).
    """
    now = time.time() if now is None else now
    stamp = _publication_time(source.get("published_at"), now=now)
    if stamp is None and dated:
        return "Source publication time is missing, invalid or future-dated."
    if stamp is not None and dated and max_age_days is not None and now - stamp > max_age_days * 86400:
        return STALE_EVIDENCE
    content = source.get("content")
    if (source.get("truncated") is not False or not isinstance(content, str) or not content
            or source.get("content_hash") != hashlib.sha256(content.encode("utf-8")).hexdigest()):
        return "Source passage is incomplete or its content hash cannot be verified."
    if source.get("kind") == "reference_file":
        # The operator's reference document (x_api/references.py): bound to
        # its file and the exact text read, in place of a library's
        # document and version.
        return "" if isinstance(source.get("path"), str) and source["path"] else "Reference document lacks its file."
    if not all(isinstance(source.get(key), str) and source[key] for key in ("library_id", "document_id", "version_id")):
        return "Source lacks bound library, document or version provenance."
    return ""
