"""One envelope for a route's refusal: ``{"ok": false, "error", "code"}``.

2026-11 functional audit, FA-234 and FA-241. The Documents and Scheduled
routes answer their own refusals in this envelope, but what they RAISE -- a
body reader's 413/422, the rate limiter's 429, a request FastAPI could not
validate -- left as FastAPI's ``{"detail": ...}``, mostly with no code, and
FastAPI's validation answer echoed the input back (an 8,001-character
prompt came back whole). A route class calls these two to answer it in the
envelope instead.
"""

from __future__ import annotations

import re
from typing import Any

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

#: The code a raised refusal carries when it names none.
CODE_BY_STATUS: dict[int, str] = {
    400: "invalid_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "request_too_large",
    422: "invalid_request",
    429: "rate_limited",
    503: "unavailable",
}


def http_envelope(exc: HTTPException) -> JSONResponse:
    """A raised ``HTTPException`` in the envelope, its headers kept."""
    detail: Any = exc.detail
    if isinstance(detail, dict) and detail.get("error"):
        content = {key: value for key, value in detail.items() if key != "ok"}
    else:
        content = {"error": str(detail or "Request refused")}
    content.setdefault("code", CODE_BY_STATUS.get(exc.status_code, "refused"))
    return JSONResponse(status_code=exc.status_code, content={"ok": False, **content},
                        headers=getattr(exc, "headers", None))


def validation_envelope(exc: RequestValidationError) -> JSONResponse:
    """A request FastAPI could not validate: which fields, never their values."""
    fields = sorted({".".join(str(part) for part in err.get("loc", ())) for err in exc.errors()})
    return JSONResponse(status_code=422, content={
        "ok": False, "error": "The request is not valid", "code": "invalid_request", "fields": fields,
    })


# ── A refused body in plain words (static/js/error_words.js, the same rules) ──

#: Where FastAPI says a value came from; not part of the field's name.
_PLACES = frozenset({"body", "query", "path", "header", "cookie"})
#: The bounds a problem may name, kept from pydantic's ``ctx``.
_BOUNDS = ("ge", "gt", "le", "lt", "min_length", "max_length")
#: Pydantic's kinds that read the same as another's.
_SAME_KIND = {
    "int_parsing": "int_type", "int_from_float": "int_type",
    "float_parsing": "float_type", "decimal_parsing": "float_type", "decimal_type": "float_type",
    "bool_parsing": "bool_type",
    "enum": "literal_error",
    "tuple_type": "list_type", "set_type": "list_type",
    "model_type": "dict_type", "model_attributes_type": "dict_type", "dataclass_type": "dict_type",
    "date_parsing": "string_pattern_mismatch", "date_from_datetime_parsing": "string_pattern_mismatch",
    "datetime_parsing": "string_pattern_mismatch", "url_parsing": "string_pattern_mismatch",
    "uuid_parsing": "string_pattern_mismatch", "json_invalid": "string_pattern_mismatch",
}
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_POSITION = re.compile(r"[0-9]+")


def _english(key: str, **values: Any) -> str:
    """The catalog's English for *key* ("" when it has none), filled."""
    from kazma_ui.i18n import TRANSLATIONS

    text = (TRANSLATIONS.get(key) or {}).get("en", "")
    for name, value in values.items():
        text = text.replace("{" + name + "}", str(value))
    return text


def _server_sentence(item: dict[str, Any]) -> str:
    msg = item.get("msg")
    return re.sub(r"^(Value error|Assertion failed), *", "", msg.strip()) if isinstance(msg, str) else ""


def _nearest(names: list[str], end: int) -> tuple[str, int]:
    """The nearest labelled path within ``names[:end]``: its label and length."""
    for length in range(end, 0, -1):
        label = _english("common.answer.field." + ".".join(names[:length]))
        if label:
            return label, length
    return "", 0


def _named(names: list[str]) -> str:
    shown = " › ".join(name.replace("_", " ") for name in names if not name.startswith("["))
    return _english("common.answer.field_named", name=shown) if shown else ""


def _field_words(loc: list[Any]) -> str:
    """A field in plain words, e.g. "Subject 2 › Maximum evidence age (days)"."""
    parts = [part for part in loc if part not in (None, "")]
    if parts and str(parts[0]) in _PLACES:
        parts = parts[1:]
    names: list[str] = []
    index: int | None = None
    at = 0
    for part in parts:
        if (isinstance(part, int) and not isinstance(part, bool)) or _POSITION.fullmatch(str(part)):
            if index is None:
                index, at = int(part), len(names)
        else:
            names.append(str(part))
    if not names:
        return ""
    whole, depth = _nearest(names, len(names))
    if index is None:
        return whole or _named(names)
    head = _nearest(names, at)[0] or _named(names[:at])
    item = _english("common.answer.field_item", field=head, n=index + 1) if head else ""
    inner = whole if depth > at else _named(names[at:])
    if item and inner:
        return _english("common.answer.field_path", parent=item, field=inner)
    return item or inner


def _problem_words(item: dict[str, Any]) -> str:
    kind = str(item.get("type") or "")
    kind = _SAME_KIND.get(kind, kind)
    ctx = item.get("ctx") if isinstance(item.get("ctx"), dict) else {}
    bounds = {name: ctx[name] for name in _BOUNDS
              if isinstance(ctx.get(name), (int, float, str)) and not isinstance(ctx.get(name), bool)}
    if kind == "string_too_short":
        try:
            longer = float(bounds.get("min_length", 0)) > 1
        except ValueError:
            longer = False
        kind = kind if longer else "empty"
    template = _english("common.answer.problem." + kind) if kind else ""
    if template and all(name in bounds for name in _PLACEHOLDER.findall(template)):
        return _english("common.answer.problem." + kind, **bounds)
    return _server_sentence(item) or _english("common.answer.problem.invalid")


def worded_validation(exc: RequestValidationError, *, error: str) -> JSONResponse:
    """A body a route could not validate, as its other refusals read.

    ``problems`` holds one English line per problem, the field named from
    the catalog (``common.answer.field.<path>``); ``detail`` keeps FastAPI's
    list -- where, which kind and pydantic's sentence, with the bounds it
    names -- for a page to word in its reader's language
    (static/js/error_words.js). The values posted are never answered back.
    """
    detail: list[dict[str, Any]] = []
    for err in exc.errors():
        item: dict[str, Any] = {"loc": list(err.get("loc", ())), "type": str(err.get("type", "")),
                                "msg": str(err.get("msg", ""))}
        ctx = err.get("ctx") if isinstance(err.get("ctx"), dict) else {}
        bounds = {name: ctx[name] for name in _BOUNDS
                  if isinstance(ctx.get(name), (int, float, str)) and not isinstance(ctx.get(name), bool)}
        if bounds:
            item["ctx"] = bounds
        detail.append(item)
    problems: list[str] = []
    for item in detail:
        field = _field_words(item["loc"])
        line = (_english("common.answer.field_problem", field=field, problem=_problem_words(item)) if field
                else _server_sentence(item) or _english("common.answer.whole_request"))
        if line not in problems:
            problems.append(line)
    return JSONResponse(status_code=422, content={
        "ok": False, "code": "invalid_request", "error": error, "problems": problems, "detail": detail,
    })
