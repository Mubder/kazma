"""What a document's read left out, said wherever the read is used.

A scan with no text layer, read with OCR unavailable, became a ready
document of empty pages: its content read as page headings and nothing
else, and indexing published nothing, with no word of why. A sheet cut at
the row limit, a slide table cut short, pages OCR could not read or did not
reach: each was a warning in the parse that no answer carried.

One reading of the parsed IR for every surface: :func:`read_gaps` for the
job's status, the content and the indexing answers; :func:`unreadable_scan`
for the parse stage, which fails a scan with no text at all (an outage:
retried, then a failure on the Dashboard with Retry), never "ready" with
nothing in it.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from .models import DocumentIR

logger = logging.getLogger(__name__)

__all__ = ["read_gaps", "unreadable_scan"]

#: The most warnings an answer carries.
_MAX_WARNINGS = 20


def _ocr(ir: DocumentIR) -> Mapping[str, Any]:
    value = (ir.metadata or {}).get("ocr")
    return value if isinstance(value, Mapping) else {}


def _pages(value: Any) -> set[int]:
    try:
        return {int(n) for n in value or ()}
    except (TypeError, ValueError):
        return set()


def _has_text(ir: DocumentIR) -> bool:
    return any(str(block.text or "").strip() for page in ir.pages for block in page.blocks)


def read_gaps(ir: DocumentIR) -> dict[str, Any]:
    """``complete`` (nothing left out, nothing warned), ``has_text``,
    ``unread_pages`` (OCR failed on them or did not reach them), ``ocr`` (its
    status, when it ran or was needed) and ``warnings`` (the parse's own:
    truncated sheets and tables, OCR fallbacks, formulas with no saved
    value)."""
    ocr = _ocr(ir)
    warnings = [str(item) for item in (ir.metadata or {}).get("warnings") or []]
    unread = sorted(_pages(ocr.get("failed_pages")) | _pages(ocr.get("deferred_pages")))
    status = str(ocr.get("status") or "") or None
    text = _has_text(ir)
    return {
        "complete": not warnings and not unread and status not in {"unavailable", "failed", "partial"}
        and (text or not ir.pages),
        "has_text": text,
        "unread_pages": unread,
        "ocr": status,
        "warnings": warnings[:_MAX_WARNINGS],
    }


def unreadable_scan(ir: DocumentIR) -> str | None:
    """Why a parse found no text at all in pages that needed OCR, or None.

    OCR unavailable (no engine), OCR that failed on every page, or an
    image-only document read with OCR turned off. A document whose OCR ran
    and found no words (a photograph) is not unreadable: it was read.
    """
    if not ir.pages or _has_text(ir):
        return None
    ocr = _ocr(ir)
    status = str(ocr.get("status") or "")
    if status == "unavailable":
        return f"OCR is unavailable ({str(ocr.get('reason') or 'no engine')[:200]})"
    if status == "failed":
        return "OCR could not read any page"
    if not ocr and any((page.metadata or {}).get("image_only") for page in ir.pages):
        return "OCR is turned off"
    return None
