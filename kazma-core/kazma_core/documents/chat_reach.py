"""A person's documents library, reachable from chat.

The owner's live test of 2026-12-06 uploaded ``kazma-live-test-2026-12-06.md``
on the Documents page and asked chat "In my uploaded document ..., what day
and time did the design meeting move to?". The agent read the projects
folder, searched files by name, asked to list the computer's folders and to
open Kazma's own data folder, then told the owner to re-upload it into the
workspace: 293,843 tokens, 66 seconds. ``document_read`` was offered, but it
takes a ``document_id`` and nothing in the turn named one, or said the
library existed.

Two things here, one copy each:

* :func:`names_my_documents`: does a message speak of the person's uploaded
  documents, in English or Arabic ("my document", "the file I uploaded",
  "مستندي", "الملف اللي رفعته")? The tool families (``agent.tool_offer``)
  and the intent engine ask it.
* :func:`documents_note`: the turn note listing the person's documents by
  name with their ids, newest first, inside their own space (the scope the
  document tools use, ``documents.principal.surface_scope``). Added when the
  message names their documents, or names a file whose name is in their
  library. Titles are what people uploaded: fenced as data (§11, §26 G).

Gates: ``tests/test_document_reach_from_chat.py`` (a real turn in English and
Arabic reaches ``document_read`` with the right id; every phrasing reaches
the document tools; ordinary messages do not; the old turn as the control).
"""

from __future__ import annotations

import functools
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "DOCUMENTS_NOTE_SOURCE",
    "documents_note",
    "names_my_documents",
]

#: The fence source the note opens with (``turn_notes.TURN_NOTE_KINDS``).
DOCUMENTS_NOTE_SOURCE = "documents"

#: How many documents the note lists (newest first), and how many more whose
#: name the message gives.
NOTE_NEWEST = 12
NOTE_NAMED_EXTRA = 5
_TITLE_MAX = 120

_NOUN = r"(?:documents?|docs?|files?|pdfs?|uploads?|attachments?|papers?|reports?|spreadsheets?)"
_VERB = r"(?:uploaded|upload|added|attached|shared|sent|gave|put)"

_MY_DOCUMENTS_EN = re.compile(
    r"\bmy\s+(?:uploaded\s+|own\s+|latest\s+|new\s+|last\s+)?" + _NOUN + r"\b"
    r"|\b" + _NOUN + r"\s+(?:that\s+|which\s+)?i\s+(?:just\s+|have\s+|had\s+|'ve\s+|already\s+)?" + _VERB + r"\b"
    r"|\bi(?:'ve|\s+have|\s+just)?\s+(?:just\s+)?(?:uploaded|attached)\b"
    r"|\buploaded\s+" + _NOUN + r"\b"
    r"|\bdocuments?\s+(?:page|library|section)\b"
    r"|\bthe\s+" + _NOUN + r"\s+(?:i\s+)?(?:uploaded|attached)\b",
    re.IGNORECASE,
)

#: Arabic: plain substrings (a word takes prefixes such as ال، و، ب، ف).
_MY_DOCUMENTS_AR: tuple[str, ...] = (
    "مستندي", "مستنداتي", "وثيقتي", "وثائقي", "ملفي", "ملفاتي",
    "رفعته", "رفعتها", "رفعتهم", "رفعتلك", "رفعت لك", "اللي رفعت", "الي رفعت", "الذي رفعت", "التي رفعت",
    "المرفوع", "المرفوعة", "المرفوعه", "صفحة المستندات", "مكتبة المستندات",
    "نزلته", "حملته", "حمّلته", "أرفقته", "ارفقته",
)

@functools.cache
def _file_name_pattern() -> re.Pattern[str]:
    """A file name of any format the library accepts (``sniff``'s one list):
    a hand-kept list left out pictures, so "what does receipt.png say?" (or
    إيصال.jpg) never brought the library into the turn."""
    from kazma_core.documents.sniff import accepted_extensions

    endings = "|".join(sorted((re.escape(ext.lstrip(".")) for ext in accepted_extensions()), key=len, reverse=True))
    return re.compile(r"(?<![\w.-])([\w-][\w.()-]{0,100}\.(?:" + endings + r"))\b", re.IGNORECASE)


def names_my_documents(text: str) -> bool:
    """True when *text* speaks of the person's own uploaded documents."""
    t = str(text or "")
    if not t.strip():
        return False
    return bool(_MY_DOCUMENTS_EN.search(t)) or any(w in t for w in _MY_DOCUMENTS_AR)


def _file_names_in(text: str) -> list[str]:
    """The document-like file names *text* gives ("report-q3.pdf"), lower-cased."""
    return [m.group(1).strip().lower() for m in _file_name_pattern().finditer(str(text or ""))][:10]


def _one_line(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _when(value: Any) -> str:
    text = str(value or "")
    return text[:10] if len(text) >= 10 else text


def _matches(title: str, names: list[str]) -> bool:
    low = title.lower()
    return any(n == low or n in low or low in n for n in names if n)


def _choose(rows: list[dict[str, Any]], names: list[str]) -> list[dict[str, Any]]:
    """The newest :data:`NOTE_NEWEST`, then up to :data:`NOTE_NAMED_EXTRA`
    older ones the message names."""
    ordered = sorted(rows, key=lambda r: str(r.get("created_at") or ""), reverse=True)
    chosen = ordered[:NOTE_NEWEST]
    named = [r for r in ordered[NOTE_NEWEST:] if _matches(str(r.get("title") or ""), names)]
    return chosen + named[:NOTE_NAMED_EXTRA]


def _format(rows: list[dict[str, Any]], total: int) -> str:
    from kazma_core.safety.prompt_fence import format_untrusted_block

    if rows:
        head = (f"The person's documents on the Documents page, newest first "
                f"({len(rows)} of {total}):")
        body = "\n".join([head] + [
            f"- {_one_line(r.get('title') or '(untitled)', _TITLE_MAX)} | document_id: "
            f"{r.get('document_id')} | {r.get('state') or 'unknown'} | uploaded {_when(r.get('created_at'))}"
            for r in rows
        ])
    else:
        body = "The person has no documents on the Documents page."
    fenced = format_untrusted_block(body, source=DOCUMENTS_NOTE_SOURCE)
    return (
        fenced + "\n"
        "These are documents the person uploaded to Kazma's document library. They are "
        "not files in the workspace or on the computer: do not search folders for them. "
        "Read one with document_read(document_id=...); document_status(document_id=...) "
        "says whether it is still being processed. If the one they mean is not listed, "
        "document_status with no ids lists them all, newest first, a page at a time "
        "(page=2 and on; the oldest are on the last page), and document_status(query=...) "
        "finds one by a word of its name; if they have none, say so and say they can "
        "upload it on the Documents page."
    )


def _features_allow() -> bool:
    """Whether the bound person has Documents (Spaces S2-11); True when no rule applies."""
    from kazma_core.spaces.features import grants_here
    from kazma_core.spaces.identity import IdentityUnavailable

    try:
        grants = grants_here()
    except IdentityUnavailable:
        return False
    return grants is None or grants.has("documents")


def documents_note(text: str) -> str | None:
    """This turn's documents note, or None (blocking: run in a thread).

    None when the message neither speaks of the person's documents nor names
    a file in their library, when they do not have Documents, when the
    document service is not running in this process, or when their space
    cannot be read (the document tools then answer with the refusal).
    """
    asked = names_my_documents(text)
    names = _file_names_in(text)
    if not asked and not names:
        return None
    if not _features_allow():
        return None
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.documents.ingestion import peek_ingestion_service
    from kazma_core.documents.principal import DocumentsRefused, surface_scope

    service = peek_ingestion_service()
    if service is None:
        return None
    try:
        scope = surface_scope(service)
        rows = list(service.list_documents(tenant_id=scope.tenant_id, actor_id=scope.actor_id) or [])
    except DocumentsRefused:
        return None
    except store_errors() as exc:  # the note is help; the tools still answer
        logger.warning("[documents.chat_reach] listing for the turn note failed: %s", type(exc).__name__)
        return None
    if not asked and not any(_matches(str(r.get("title") or ""), names) for r in rows):
        return None  # a file name that is not one of theirs (a workspace file)
    return _format(_choose(rows, names), len(rows))
