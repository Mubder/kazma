"""Verified-account limits for the seven X reply jobs."""

from __future__ import annotations

from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kazma_core.x_api.ownership import x_config_key

JOBS_KEY = "connectors.x.jobs"
Job = Literal["personal", "brand", "support", "community", "research", "official", "custom"]
Limit = Literal["draft", "qualified"]


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    account: str = Field(pattern=r"^[0-9]{1,20}$")
    active: Job
    limits: dict[Job, Limit]
    approved: bool

    @model_validator(mode="after")
    def complete(self) -> Review:
        if not self.approved or set(self.limits) != set(get_args(Job)):
            raise ValueError("Review each X job limit.")
        return self


class Jobs(Review):
    revision: int = Field(gt=0)


def _saved() -> Jobs | None:
    from kazma_core.config_store import get_config_store

    raw = get_config_store().get(x_config_key(JOBS_KEY))
    return Jobs.model_validate(raw) if raw is not None else None


def current() -> tuple[str, str, int]:
    """An unconfigured install keeps the existing subject and global gates."""
    from kazma_core.x_api.config import get_x_config

    saved = _saved()
    if saved is None:
        return "", "qualified", 0
    if saved.account != get_x_config().account_id:
        return "", "draft", saved.revision
    return saved.active, saved.limits[saved.active], saved.revision


def presentation(account: str) -> dict[str, Any]:
    saved = _saved()
    if saved and saved.account == account:
        return saved.model_dump(exclude={"approved"})
    return {"account": account, "active": "", "revision": 0,
            "limits": {name: "draft" for name in get_args(Job)}, "rebind": bool(saved)}


def approve(review: Review, revision: int) -> dict[str, Any]:
    from kazma_core.x_api.config import get_x_config

    if review.account != get_x_config().account_id:
        raise ValueError("Verify and review the connected X account.")
    return Jobs(**review.model_dump(), revision=revision + 1).model_dump()
