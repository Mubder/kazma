"""Whether a successful call can prove a plan step (2026-12).

The task check closes a step on the call the model names (``task_check``).
A call is refused only on what shows it did not do the step:

* by its reach (``side_effects.reach``): a call that only reads proves no
  ``write`` step, and an ``external`` step needs a call that may have acted
  outside -- a send, a post, a push, an MCP or plugin write, a command run
  for that step. A tool nothing classifies is taken at its word.
* by its destination: when the step's title names an address, a page or a
  file, and the call names one of the same sort, one must be the step's.
  A title naming only a handle (``@sara``) or nothing is never compared.

Everything else proves the step, as before: a step left open with its work
done stopped the task with "no_progress" (the run-2 review).
"""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

__all__ = ["call_arguments", "refusal"]

#: File endings a step title names a file by.
_FILE_ENDINGS = frozenset({
    "md", "txt", "pdf", "docx", "doc", "xlsx", "xls", "pptx", "ppt", "csv", "tsv", "json", "jsonl", "yaml",
    "yml", "toml", "ini", "cfg", "xml", "html", "htm", "css", "js", "jsx", "ts", "tsx", "py", "ipynb", "sql",
    "sh", "ps1", "bat", "rs", "go", "java", "kt", "swift", "c", "h", "cpp", "hpp", "cs", "rb", "php", "log",
    "png", "jpg", "jpeg", "gif", "svg", "webp", "mp3", "mp4", "wav", "zip", "gz", "tar", "env", "lock",
})
#: Argument names whose values are a message's recipients.
_ADDRESS_KEYS = frozenset({"to", "cc", "bcc", "recipient", "recipients", "email", "emails", "address", "addresses"})
#: Argument names whose values are pages.
_PAGE_KEYS = frozenset({"url", "urls", "link", "links", "href", "page", "endpoint"})
#: Argument names (besides any naming a path or file) whose values are files.
_FILE_KEYS = frozenset({"output", "dest", "destination", "filename"})
_TRIM = "\"'`()[]{}<>,;!?،؛«»"
_MAX_VALUES = 200


def _words(text: str) -> list[str]:
    return [w.strip(_TRIM).rstrip(".:") for w in str(text or "").split()]


def _is_page(word: str) -> bool:
    return word.lower().startswith(("http://", "https://"))


def _is_address(word: str) -> bool:
    name, _, host = word.partition("@")
    return bool(name) and "." in host and not _is_page(word)


def _file_name(value: str) -> str:
    """The file name *value* names (its last part, folded), or ""."""
    base = str(value or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    stem, dot, ending = base.rpartition(".")
    if not dot or not stem or ending.lower() not in _FILE_ENDINGS or "@" in base:
        return ""
    return base.casefold()


def _page(value: str) -> tuple[str, str]:
    """A page as compared: host and path, without query or fragment."""
    parts = urlsplit(str(value or "").strip())
    return parts.netloc.lower(), parts.path.rstrip("/")


def _named_by_title(title: str) -> dict[str, set[Any]]:
    named: dict[str, set[Any]] = {"address": set(), "page": set(), "file": set()}
    for word in _words(title):
        if _is_page(word):
            named["page"].add(_page(word))
        elif _is_address(word):
            named["address"].add(word.casefold())
        elif not word.startswith("@") and (name := _file_name(word)):
            named["file"].add(name)
    return named


def _named_by_call(arguments: Any) -> dict[str, set[Any]]:
    named: dict[str, set[Any]] = {"address": set(), "page": set(), "file": set()}
    stack: list[tuple[str, Any, int]] = [("", arguments, 0)]
    seen = 0
    while stack and seen < _MAX_VALUES:
        key, value, depth = stack.pop()
        seen += 1
        if isinstance(value, dict) and depth < 4:
            stack.extend((str(k).lower(), v, depth + 1) for k, v in value.items())
        elif isinstance(value, (list, tuple)) and depth < 4:
            stack.extend((key, v, depth + 1) for v in value)
        elif isinstance(value, str):
            if key in _ADDRESS_KEYS:
                named["address"].update(w.casefold() for w in _words(value.replace(",", " ").replace(";", " "))
                                        if _is_address(w))
            elif key in _PAGE_KEYS and _is_page(value.strip()):
                named["page"].add(_page(value))
            elif ("path" in key or "file" in key or key in _FILE_KEYS) and (name := _file_name(value)):
                named["file"].add(name)
    return named


def _same_page(named: tuple[str, str], called: tuple[str, str]) -> bool:
    """The page the step names, or one under it on the same host."""
    host, path = named
    return called[0] == host and (called[1] == path or called[1].startswith(path + "/"))


def _wrong_destination(title: str, arguments: Any) -> str:
    """The sort of destination the call names and the step names otherwise, or ""."""
    wanted, called = _named_by_title(title), _named_by_call(arguments)
    if wanted["address"] and called["address"] and not wanted["address"] & called["address"]:
        return "address"
    if wanted["page"] and called["page"] and not any(
        _same_page(w, c) for w in wanted["page"] for c in called["page"]
    ):
        return "page"
    if wanted["file"] and called["file"] and not wanted["file"] & called["file"]:
        return "file"
    return ""


def refusal(step: Any, tool: str, arguments: Any) -> str:
    """Why the successful call of *tool* with *arguments* cannot prove *step*,
    or "" when it can (module doc). Pure."""
    from kazma_core.safety.side_effects import Reach, reach

    kind = str(getattr(step, "kind", "") or "").strip().lower()
    how_far = reach(tool, step_kind=kind)
    if kind == "write" and how_far == Reach.READ:
        return f"{tool} only reads, and a write step needs the call that made the change."
    if kind == "external" and how_far in (Reach.READ, Reach.LOCAL):
        done = "only reads" if how_far == Reach.READ else "changes only this machine"
        return (f"{tool} {done}, and an external step needs the call that acted outside "
                "(a send, a post, a push).")
    wrong = _wrong_destination(str(getattr(step, "title", "") or ""), arguments)
    if wrong:
        return f"the {wrong} {tool} used is not the {wrong} the step names."
    return ""


def call_arguments(messages: list[Any] | None, call_id: str) -> Any:
    """The arguments the model gave call *call_id*, from its tool-call
    message; None when no message of the turn has it (then no destination is
    compared)."""
    want = str(call_id or "")
    for message in reversed(messages or []):
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or ():
            if not isinstance(call, dict) or str(call.get("id") or "") != want:
                continue
            function = call.get("function") if isinstance(call.get("function"), dict) else {}
            raw = function.get("arguments", call.get("arguments"))
            if isinstance(raw, str):
                try:
                    return json.loads(raw)
                except ValueError:
                    return None
            return raw
    return None
