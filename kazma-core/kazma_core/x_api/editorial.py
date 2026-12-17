"""Public statements and style examples approved by a person for one X account."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kazma_core.security.token_shapes import has_token
from kazma_core.x_api.evidence import source_age, source_hold
from kazma_core.x_api.ownership import x_config_key
from kazma_core.x_api.references import ReferenceUnreadable

EDITORIAL_KEY = "connectors.x.drafting.editorial"
_ID = r"^[a-zA-Z0-9_-]{1,64}$"
_DAY = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"


class Note(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    id: str = Field(pattern=_ID)
    kind: Literal["fact", "release", "correction", "preference"]
    title: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=1200)
    day: str = Field(pattern=_DAY)
    through: str = Field(pattern=_DAY)

    @model_validator(mode="after")
    def valid(self) -> Note:
        start, end = date.fromisoformat(self.day), date.fromisoformat(self.through)
        if start.year < 1971 or end.year > 2099 or not 0 <= (end - start).days < 366:
            raise ValueError("Choose an end date within one year of the start.")
        for value in (self.title, self.text):
            if not value.strip() or value != value.strip() or "\x00" in value or has_token(value):
                raise ValueError("Use only nonempty public text.")
        return self


class Approval(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    account: str = Field(pattern=r"^[0-9]{1,20}$")
    approved: bool
    notes: list[Note] = Field(max_length=20)

    @model_validator(mode="after")
    def reviewed(self) -> Approval:
        if not self.approved or len({n.id for n in self.notes}) != len(self.notes):
            raise ValueError("Review each distinct entry before approving.")
        return self


class Register(Approval):
    revisions: dict[str, int]

    @model_validator(mode="after")
    def consistent(self) -> Register:
        if set(self.revisions) != {n.id for n in self.notes} or any(r <= 0 for r in self.revisions.values()):
            raise ValueError("Missing source revision.")
        return self

    def digest(self, note: Note) -> str:
        stamp = [self.account, self.revisions[note.id], note.model_dump()]
        return hashlib.sha256(json.dumps(stamp, sort_keys=True).encode()).hexdigest()


class NoteChoice(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    id: str = Field(pattern=_ID)
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


def _read(account: str) -> Register | None:
    from kazma_core.config_store import get_config_store

    if not account:
        return None
    raw = get_config_store().get(x_config_key(EDITORIAL_KEY))
    if raw is None:
        return None
    saved = Register.model_validate(raw)
    return saved if saved.account == account else None


def presentation(account: str) -> dict[str, Any]:
    register = _read(account)
    return {"account": account, "notes": [n.model_dump() | {"digest": register.digest(n)}
                                           for n in register.notes] if register else []}


def approve(change: Approval, revision: int) -> dict[str, Any]:
    """Prepare the settings CAS. Unchanged entries retain their reviewed version."""
    from kazma_core.x_api.config import get_x_config

    if change.account != get_x_config().account_id:
        raise ValueError("Review the current X account before approving sources.")
    saved = _read(change.account)
    versions = {n.id: saved.revisions[n.id] if saved and n in saved.notes else revision + 1
                for n in change.notes}
    return Register(**change.model_dump(), revisions=versions).model_dump()


def resolve(choices: tuple[NoteChoice, ...], max_age_days: int, *, due_at: float = 0,
            aged: list[int] | None = None) -> list[dict[str, Any]]:
    """Look up the exact approved statements now and at the intended publication time.

    The dates a person approved always hold. A statement past the subject's
    evidence age is refused too, unless the caller passes *aged*: its days are
    added there, to be told to the person sending the post.
    """
    from kazma_core.x_api.config import get_x_config

    if not choices:
        return []
    saved = _read(get_x_config().account_id)
    if not saved or len(choices) > 6 or len({c.id for c in choices}) != len(choices):
        raise ReferenceUnreadable("Review the selected X sources again.")
    records = {n.id: n for n in saved.notes}
    now = time.time()
    result = []
    for choice in choices:
        note = records.get(choice.id)
        if not note or saved.digest(note) != choice.digest:
            raise ReferenceUnreadable("An approved X source changed. Review a new draft.")
        start = datetime.fromisoformat(note.day).replace(tzinfo=UTC).timestamp()
        end = datetime.fromisoformat(note.through).replace(tzinfo=UTC).timestamp() + 86400
        if start > now or max(now, due_at) >= end:
            raise ReferenceUnreadable("The approved text is outside its publication dates.")
        source = {"source_id": "editorial:" + choice.digest, "kind": note.kind, "title": note.title,
                  "content": note.text, "content_hash": hashlib.sha256(note.text.encode()).hexdigest(),
                  "library_id": "operator", "document_id": note.id, "version_id": choice.digest,
                  "truncated": False, "published_at": start, "retrieved_at": now}
        if note.kind != "preference":
            at = max(now, due_at)
            days = 0 if aged is None else source_age(source, max_age_days=max_age_days, now=at)
            if aged is not None and days:
                aged.append(days)
            if source_hold(source, max_age_days=None if days else max_age_days, now=at):
                raise ReferenceUnreadable("The approved source exceeds the subject's evidence age.")
        result.append(source)
    return result
