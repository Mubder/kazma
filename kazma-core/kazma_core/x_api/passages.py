"""Attended selection of complete, locally indexed passages for a Studio post."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from kazma_core.x_api.evidence import _publication_time, source_age, source_hold
from kazma_core.x_api.ownership import x_tenant_id
from kazma_core.x_api.references import ReferenceUnreadable

_UNAVAILABLE = "This passage is no longer available. Review the subject and its libraries."
_PAGE = 12


class PassageChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    library: str = Field(min_length=1, max_length=200)
    chunk: str = Field(min_length=1, max_length=300)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    publication_date: str = Field(default="", pattern=r"^([0-9]{4}-[0-9]{2}-[0-9]{2})?$")


def _access(cfg: Any, subject_id: str, library: str) -> tuple[Any, str]:
    from kazma_core.spaces.features import feature_refusal
    from kazma_core.stores.knowledge import get_knowledge_store
    from kazma_core.stores.knowledge_lifecycle import kb_refusal

    tenant = x_tenant_id()
    if kb_refusal() or feature_refusal("knowledge"):
        raise ReferenceUnreadable(_UNAVAILABLE)
    if subject_id:
        subject = cfg.subject_by_id(subject_id)
        permitted = subject.libraries if subject and subject.allow_draft else ()
    else:
        permitted = (cfg.knowledge_library,) if cfg.use_knowledge and cfg.knowledge_library else ()
    if library not in permitted:
        raise ReferenceUnreadable(_UNAVAILABLE)
    store = get_knowledge_store()
    if store.own_library_id(library) != library:
        raise ReferenceUnreadable(_UNAVAILABLE)
    bound = store.get_library_for_tenant(library, tenant)
    if not bound or bound.get("archived"):
        raise ReferenceUnreadable(_UNAVAILABLE)
    return store, tenant


def _passage(row: dict[str, Any], *, documents: bool) -> dict[str, Any] | None:
    text = row["content"]
    doc, version = row.get("document_id"), row.get("version_id")
    if not text.strip() or len(text) > 6000 or not row["active"] or row["tombstoned"]:
        return None
    if doc or version:
        if not documents or not (doc and version):
            return None
        kind = "document"
    elif row["source_url"].startswith(("https://", "http://")):
        kind = "website"
    else:
        return None
    date = row["metadata"].get("published_at")
    stamp = _publication_time(date)
    if date not in (None, "") and stamp is None:
        return None
    title = (row["document_title"] or row["section_header"] or row["library_id"])[:200]
    identity = [row["library_id"], row["id"], row["source_url"], doc, version, row["source_sha256"],
                title, row["chunk_index"], stamp, text]
    digest = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
    return {"kind": kind, "title": title, "text": text, "published_at": stamp, "position": row["chunk_index"],
            "library": row["library_id"], "chunk": row["id"], "digest": digest}


def browse(cfg: Any, subject_id: str, library: str, offset: int) -> dict[str, Any]:
    from kazma_core.spaces.features import feature_refusal

    if not 0 <= offset <= 10_000_000 or not 1 <= len(library) <= 200 or len(subject_id) > 80:
        raise ReferenceUnreadable(_UNAVAILABLE)
    store, tenant = _access(cfg, subject_id, library)
    documents = not feature_refusal("documents")
    rows = store.list_chunks(library, tenant_id=tenant, limit=_PAGE + 1, offset=offset)
    return {"passages": [entry for row in rows[:_PAGE] if (entry := _passage(row, documents=documents))],
            "more": len(rows) > _PAGE, "offset": offset, "page_size": _PAGE}


def read_passages(cfg: Any, subject_id: str, choices: list[PassageChoice], *, due_at: float = 0,
                  aged: list[int] | None = None) -> list[dict[str, Any]]:
    """Re-resolve every ID in the bound space. Never accept a browser-supplied passage or URL.

    A passage past its age is refused, unless the caller passes *aged*: its
    days are added there, to be told to the person sending the post.
    """
    from kazma_core.spaces.features import feature_refusal

    if len(choices) > 6 or len({s.chunk for s in choices}) != len(choices):
        raise ReferenceUnreadable("Choose up to six distinct passages.")
    subject = cfg.subject_by_id(subject_id) if subject_id else None
    age = subject.evidence_max_age_days if subject else 30
    documents = not feature_refusal("documents")
    sources = []
    for choice in choices:
        store, tenant = _access(cfg, subject_id, choice.library)
        rows = store.list_chunks(choice.library, tenant_id=tenant, chunk_id=choice.chunk, limit=1)
        entry = _passage(rows[0], documents=documents) if rows else None
        if not entry or entry["digest"] != choice.digest:
            raise ReferenceUnreadable(_UNAVAILABLE)
        row = rows[0]
        if entry["published_at"] and choice.publication_date:
            raise ReferenceUnreadable("The indexed publication date cannot be overridden.")
        stamp = entry["published_at"] or _publication_time(choice.publication_date)
        url_hash = hashlib.sha256(row["source_url"].encode()).hexdigest()
        source = {"source_id": "kb:" + choice.digest, "kind": entry["kind"], "title": entry["title"],
                  "library_id": choice.library, "document_id": row["document_id"] or "page:" + url_hash,
                  "version_id": row["version_id"] or entry["digest"], "content": entry["text"],
                  "content_hash": hashlib.sha256(entry["text"].encode()).hexdigest(), "truncated": False,
                  "published_at": stamp, "date_origin": "operator" if choice.publication_date else "index",
                  "retrieved_at": time.time()}
        days = 0 if aged is None else source_age(source, max_age_days=age, now=max(time.time(), due_at))
        if aged is not None and days:
            aged.append(days)
        limit = None if days else age
        if source_hold(source, max_age_days=limit) or (due_at and source_hold(source, max_age_days=limit, now=due_at)):
            raise ReferenceUnreadable("Check the original publication date and evidence age before drafting.")
        sources.append(source)
    return sources
