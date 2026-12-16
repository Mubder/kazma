"""Attended annotation API; this surface cannot install qualification or call X."""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from kazma_core.errors import validation_error
from kazma_core.x_api.datasets import DatasetStore, editorial_results
from pydantic import BaseModel, ConfigDict, Field, StrictBool

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/x/datasets", tags=["x-datasets"])


async def _csrf(request: Request) -> None:
    from kazma_ui.x_api import _verify_same_origin

    await _verify_same_origin(request)


class _CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    purpose: str = "collection"
    document: dict[str, Any] | None = None


class _RevisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1, strict=True)


class _CaseBody(_RevisionBody):
    case: dict[str, Any]
    editorial: dict[str, str] | None = None
    reviewed: StrictBool = False
    critical_violations: int | None = Field(default=None, ge=0, le=1000, strict=True)


def _actor(request: Request) -> str:
    from kazma_ui.auth import get_request_principal

    principal = get_request_principal(request) or {}
    return str(principal.get("user_id") or principal.get("username") or "local-operator")


def _call(action: Any) -> JSONResponse:
    try:
        data = action()
        if isinstance(data, dict) and data.get("purpose") == "release" and isinstance(data.get("cases"), list):
            cases = [c for c in data["cases"] if c.get("held_out") and not c.get("archived") and c.get("actual")]
            if cases:
                try:
                    DatasetStore().require_independent(cases)
                except (ValueError, sqlite3.Error, OSError, RuntimeError):
                    data["quality_unavailable"] = True
                else:
                    data["quality"] = editorial_results(cases)
        return JSONResponse({"ok": True, "dataset": data})
    except KeyError:
        return JSONResponse({"ok": False, "error": "Dataset not found."}, status_code=404)
    except ValueError as exc:  # the dataset store's own refusals
        message = validation_error(exc)
        return JSONResponse({"ok": False, "error": message}, status_code=409 if "another editor" in message else 422)
    except TypeError:
        # Python's words about a value of the wrong shape, not the store's.
        logger.warning("X dataset request had a value of the wrong type", exc_info=True)
        return JSONResponse({"ok": False, "error": "A value in the request has the wrong type."}, status_code=422)
    except (sqlite3.Error, OSError, RuntimeError):
        logger.exception("X dataset request failed")
        return JSONResponse({"ok": False, "error": "Dataset request failed. Check the server log."}, status_code=500)


@router.get("")
def list_datasets() -> JSONResponse:
    return _call(lambda: DatasetStore().list())


@router.get("/{ident}")
def get_dataset(ident: str, compare_to: str = "", revision: int = 0) -> JSONResponse:
    if compare_to:
        if compare_to == ident or len(compare_to) > 100 or revision < 1:
            return JSONResponse({"ok": False, "error": "Choose another tuning run."}, status_code=422)
        return _call(lambda: DatasetStore().compare(ident, compare_to, revision))
    return _call(lambda: DatasetStore().get(ident))


@router.post("", dependencies=[Depends(_csrf)])
def create_dataset(body: _CreateBody, request: Request) -> JSONResponse:
    return _call(lambda: DatasetStore().create(body.name, body.purpose, actor=_actor(request), document=body.document))


@router.put("/{ident}/case", dependencies=[Depends(_csrf)])
def save_case(ident: str, body: _CaseBody, request: Request) -> JSONResponse:
    return _call(lambda: DatasetStore().save_case(ident, body.case, revision=body.expected_revision,
                 actor=_actor(request), reviewed=body.reviewed, critical_violations=body.critical_violations,
                 editorial=body.editorial))


@router.post("/{ident}/collect", dependencies=[Depends(_csrf)])
def collect_dataset(ident: str, body: _RevisionBody, request: Request) -> JSONResponse:
    return _call(lambda: DatasetStore().collect(ident, revision=body.expected_revision, actor=_actor(request)))


@router.get("/{ident}/export")
def export_dataset(ident: str, report: bool = False) -> JSONResponse:
    return _call(lambda: DatasetStore().export(ident, report=report))
