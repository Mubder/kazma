"""Reference documents for X post drafting.

The operator names up to three text files in Settings → X
(``connectors.x.drafting.reference_files``): what the account's posts are
about, in the operator's own words. X Studio's Generate reads them whole every
time it drafts. The drafter is given them as the facts its posts may state,
and the fact check as evidence a claim may cite, so a post about the product
says what the product's own page says and no more.

A named file that cannot be read stops the draft: posts written without the
facts the operator chose would look grounded and not be.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SETTING_KEY = "connectors.x.drafting.reference_files"
MAX_FILES = 3
MAX_PATH_CHARS = 500
#: All reference text together. The drafter and each fact-check call read
#: it, so this is a cost bound as much as a size one.
MAX_CHARS = 40_000


class ReferenceUnreadable(ValueError):
    """A configured reference document could not be used; nothing was drafted."""


@dataclass(frozen=True)
class ReferenceDocument:
    path: str
    text: str
    modified_at: float

    @property
    def name(self) -> str:
        return Path(self.path).name

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def evidence(self) -> dict[str, Any]:
        """The fact check's source record; ``evidence.source_hold`` reads it.

        Dated by the file's last change: a reference nobody has touched in
        longer than the subject's evidence age is held for review like any
        other old source.
        """
        digest = self.content_hash
        return {"source_id": f"reference:{digest[:12]}", "kind": "reference_file",
                "title": self.name, "path": self.path, "content": self.text,
                "content_hash": digest, "truncated": False,
                "published_at": self.modified_at, "retrieved_at": time.time()}

    def summary(self) -> dict[str, Any]:
        return {"name": self.name, "path": self.path, "chars": len(self.text),
                "content_hash": self.content_hash, "modified_at": self.modified_at}


def normalize_paths(raw: Any) -> tuple[str, ...]:
    """The saved value as paths: strings, stripped, no blanks or repeats."""
    if isinstance(raw, str):
        raw = raw.splitlines()
    if not isinstance(raw, (list, tuple)):
        return ()
    paths: list[str] = []
    for item in raw:
        text = item.strip() if isinstance(item, str) else ""
        if text and text not in paths:
            paths.append(text)
    return tuple(paths)


def validate_paths(raw: Any) -> tuple[str, ...]:
    """The paths to save, or ValueError naming what is wrong with them."""
    paths = normalize_paths(raw)
    if len(paths) > MAX_FILES:
        raise ValueError(f"Name at most {MAX_FILES} reference documents for X drafting.")
    for path in paths:
        if len(path) > MAX_PATH_CHARS:
            raise ValueError(f"A reference document path is longer than {MAX_PATH_CHARS} characters.")
    return paths


class _ReferenceLimitExceeded(ReferenceUnreadable):
    """The combined drafting budget was exceeded."""


def reference_warnings(paths: tuple[str, ...]) -> list[str]:
    """Check each file once and give Settings safe, actionable feedback."""
    warnings = []
    total = 0
    for raw in validate_paths(paths):
        try:
            document, = load_references((raw,))
        except _ReferenceLimitExceeded:
            total = MAX_CHARS + 1
        except ReferenceUnreadable:
            warnings.append(f"X Studio cannot draft. Check reference document {Path(raw).name}.")
        else:
            total += len(document.text)
    if total > MAX_CHARS:
        warnings.append(f"X Studio cannot draft with more than {MAX_CHARS:,} reference characters. Use fewer or shorter files.")
    return warnings


def load_references(paths: tuple[str, ...]) -> tuple[ReferenceDocument, ...]:
    """Read every reference whole, or raise ReferenceUnreadable.

    A relative path is read under the active workspace, like a path the
    agent's file tools are given. Once Spaces is enforced each is read only
    where the bound space's file tools read (``path_policy``), whoever set
    it: a space names no file of the machine its people may not open (the
    second review of S4-06). Blocking (workspace lookup and file reads):
    call it in a thread.
    """
    from kazma_core.spaces.scope import spaces_enforced
    from kazma_core.store_registry import is_kazma_store
    from kazma_core.workspace.binding import resolve_tool_path
    from kazma_core.workspace.path_policy import check_path_access

    documents: list[ReferenceDocument] = []
    total = 0
    for raw in validate_paths(paths):
        if spaces_enforced():
            access = check_path_access(raw, "read")
            if not access.allowed:
                raise ReferenceUnreadable(f"Reference document {raw} cannot be read in this space: {access.reason}")
        path = resolve_tool_path(raw)
        if is_kazma_store(path):
            raise ReferenceUnreadable(f"Reference document {raw} is one of Kazma's own databases, not a text file.")
        try:
            stat = path.stat()
            if not path.is_file():
                raise ReferenceUnreadable(f"Reference document {raw} is not a file.")
            if stat.st_size > MAX_CHARS * 4:
                raise ReferenceUnreadable(f"Reference document {raw} is larger than X drafting reads.")
            data = path.read_bytes()
        except OSError as exc:
            raise ReferenceUnreadable(
                f"Reference document {raw} cannot be read ({exc.strerror or type(exc).__name__}).") from exc
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ReferenceUnreadable(f"Reference document {raw} is not UTF-8 text.") from exc
        text = text.replace("\r\n", "\n").strip()
        if not text or "\x00" in text:
            raise ReferenceUnreadable(f"Reference document {raw} holds no text.")
        total += len(text)
        if total > MAX_CHARS:
            raise _ReferenceLimitExceeded(
                f"The reference documents hold more than {MAX_CHARS:,} characters, the most X drafting "
                "reads. Name fewer or shorter files.")
        documents.append(ReferenceDocument(str(path), text, stat.st_mtime))
    return tuple(documents)


def _manifest(entries: list[dict[str, Any]]) -> str:
    """Order is meaningful. Persist one digest in the ledger, never file contents or paths."""
    import json

    ordered = [(item["path"], item["content_hash"], item["modified_at"]) for item in entries]
    return hashlib.sha256(json.dumps(ordered, ensure_ascii=False).encode()).hexdigest()


def proposal_sources(ref: str, text: str) -> dict[str, Any] | None:
    """Bind only the saved review belonging to this exact artifact in this space."""
    from kazma_core.agent.artifacts import get_artifact_store
    from kazma_core.x_api.ownership import x_tenant_id

    if not ref.startswith("prop_"):
        return None
    proposal = get_artifact_store().resolve_proposal(ref, tenant_id=x_tenant_id())
    if not proposal or len(proposal["items"]) != 1:
        raise ReferenceUnreadable("The reviewed X draft is no longer available.")
    item = proposal["items"][0]
    if item.get("used_via") == "discarded" or item["text"].strip() != text:
        raise ReferenceUnreadable("The reviewed X draft changed or was discarded.")
    review = item.get("review") or {}
    refs = review.get("references") or []
    passages = review.get("passages") or []
    editorial = review.get("editorial") or []
    if not refs and not passages and not editorial:
        return None
    try:
        # Until 2026-12 a review kept the name, path and length of each
        # reference document and no version of it: there is nothing to compare.
        unrecorded = bool(refs) and not any({"content_hash", "modified_at"} & item.keys() for item in refs)
        return {"manifest": "" if unrecorded else _manifest(refs), "subject": review.get("subject_id", ""),
                **({"unrecorded": True} if unrecorded else {}),
                **({"passages": passages} if passages else {}),
                **({"editorial": editorial} if editorial else {}),
                "revision": review.get("subject_revision", 0)}
    except (AttributeError, KeyError, TypeError) as exc:
        raise ReferenceUnreadable("The draft lacks a source version. Generate a fresh draft.") from exc


@dataclass(frozen=True)
class _SourceReview:
    """The sources behind a reviewed draft, read again for one publication time.

    ``hold`` stops everyone: a source changed, or cannot be read. The rest is
    for a person to judge: the oldest source past the age ``limit`` will be
    ``days`` old, and ``unrecorded`` is a draft whose review kept no version
    of its reference documents.
    """

    hold: str = ""
    days: int = 0
    limit: int = 0
    unrecorded: bool = False

    def to_tell(self) -> dict[str, Any]:
        """What the person sending it is told; empty when there is nothing to say."""
        return {**({"days": self.days, "limit": self.limit} if self.days else {}),
                **({"unrecorded": True} if self.unrecorded else {})}

    def hold_unless(self, told: dict[str, Any] | None) -> str:
        """What stops a send by someone who was *told* this much; nobody, for an unattended one."""
        from kazma_core.x_api.governance import REASONS

        if self.hold:
            return self.hold
        told = told or {}
        if self.days and not told.get("days"):
            return REASONS["source_stale"]
        return REASONS["source_unrecorded"] if self.unrecorded and not told.get("unrecorded") else ""


def source_review_hold(basis: dict[str, Any] | None, *, due_at: float = 0) -> str:
    """Why the saved sources stop a send nobody is watching, or empty.

    What a person was told when they sent or booked the post is kept in
    *basis* (``told``, :func:`attended_review_hold`) and does not stop it again.
    """
    return _review_sources(basis, due_at=due_at).hold_unless((basis or {}).get("told"))


def attended_review_hold(basis: dict[str, Any], *, due_at: float = 0) -> str:
    """The same for a person sending or booking the draft now. Its age, or a
    version nobody recorded, is written in *basis* to be told to them; only a
    source that changed or cannot be read still stops it."""
    found = _review_sources(basis, due_at=due_at)
    basis.pop("told", None)
    if told := found.to_tell():
        basis["told"] = told
    return found.hold_unless(told)


def draft_notice(ref: str, text: str) -> dict[str, str]:
    """What a person is told before they send a saved draft: ``{"en", "ar"}``, or empty."""
    from kazma_core.x_api.governance import source_notice

    try:
        basis = proposal_sources(ref, text)
    except ReferenceUnreadable:
        return {}  # posting it says why it is refused
    found = _review_sources(basis)
    return {} if found.hold else source_notice(found.to_tell())


def _review_sources(basis: dict[str, Any] | None, *, due_at: float = 0) -> _SourceReview:
    """Read only currently approved paths, through the same workspace checks as drafting."""
    from kazma_core.x_api.evidence import source_age, source_hold
    from kazma_core.x_api.governance import REASONS
    from kazma_core.x_api.stance import get_reply_config

    if basis is None:
        return _SourceReview()
    cfg = get_reply_config()
    subject = cfg.subject_by_id(basis["subject"]) if basis["subject"] else None
    if basis["subject"] and (not subject or not subject.allow_draft or subject.revision != basis["revision"]):
        return _SourceReview(hold=REASONS["source_policy"])
    age = subject.evidence_max_age_days if subject else 30
    unrecorded = bool(basis.get("unrecorded"))
    aged: list[int] = []
    try:
        docs = () if unrecorded else load_references(cfg.drafting_references)
        if basis.get("editorial"):
            from kazma_core.x_api.editorial import NoteChoice, resolve

            resolve(tuple(NoteChoice.model_validate(item) for item in basis["editorial"]), age, due_at=due_at, aged=aged)
        if basis.get("passages"):
            from kazma_core.x_api.passages import PassageChoice, read_passages

            choices = [PassageChoice.model_validate(item) for item in basis["passages"]]
            read_passages(cfg, basis["subject"], choices, due_at=due_at, aged=aged)
    except (OSError, ValueError, PermissionError):
        return _SourceReview(hold=REASONS["source_access"])
    if not unrecorded and ((not docs and not basis.get("passages") and not basis.get("editorial"))
                           or _manifest([doc.summary() for doc in docs]) != basis["manifest"]):
        return _SourceReview(hold=REASONS["source_changed"])
    now = time.time()
    for doc in docs:
        evidence = doc.evidence()
        if source_hold(evidence, max_age_days=None, now=now):
            # No usable date (the file is dated in the future): there is no age to tell.
            return _SourceReview(hold=REASONS["source_stale"])
        if days := source_age(evidence, max_age_days=age, now=max(now, due_at)):
            aged.append(days)
    return _SourceReview(days=max(aged, default=0), limit=age, unrecorded=unrecorded)
