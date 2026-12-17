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

* by its size: arguments too many to read (``outside_request.MAX_VALUES``)
  prove nothing -- the check fails closed.
* a command run for an external step whose title names an address or a page
  proves it only when the command names it too.

Everything else proves the step, as before: a step left open with its work
done stopped the task with "no_progress" (the run-2 review). Destinations are
read by ``outside_request``, the reader the effect receipts use.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from kazma_core.agent.outside_request import address, destinations, file_name, page, words

logger = logging.getLogger(__name__)

__all__ = ["call_arguments", "refusal"]

_COMMANDS = frozenset({"shell_exec", "code_exec", "python_exec"})


def _named_by_title(title: str) -> dict[str, set[Any]]:
    """The addresses, pages and files a step's title names
    (``outside_request.words``: brackets, quotes and punctuation trimmed)."""
    named: dict[str, set[Any]] = {"address": set(), "page": set(), "file": set()}
    for word in words(title):
        if (p := page(word)) is not None:
            named["page"].add(p)
        elif a := address(word):
            named["address"].add(a)
        elif not word.startswith("@") and (name := file_name(word)):
            named["file"].add(name)
    return named


def _same_page(named: tuple[str, str], called: tuple[str, str]) -> bool:
    """The page the step names, or one under it on the same host."""
    host, path = named
    return called[0] == host and (called[1] == path or called[1].startswith(path + "/"))


def _same_file(named: str, called: str) -> bool:
    """The file the step names: the same name, or a name whose last words it
    is (a title's "My Notes.md" reads as the word "notes.md")."""
    return called == named or called.endswith(" " + named)


def _wrong_destination(wanted: dict[str, set[Any]], called: dict[str, set[Any]]) -> str:
    """The sort of destination the call names and the step names otherwise, or ""."""
    if wanted["address"] and called["address"] and not wanted["address"] & called["address"]:
        return "address"
    if wanted["page"] and called["page"] and not any(
        _same_page(w, c) for w in wanted["page"] for c in called["page"]
    ):
        return "page"
    if wanted["file"] and called["file"] and not any(
        _same_file(w, c) for w in wanted["file"] for c in called["file"]
    ):
        return "file"
    return ""


def _command_misses(wanted: dict[str, set[Any]], arguments: Any) -> bool:
    """A command run for an external step whose title names an address or a
    page: the command must name it too (``curl`` to another host proves
    nothing)."""
    if not (wanted["address"] or wanted["page"]):
        return False
    text = " ".join(str(v) for v in (arguments or {}).values()) if isinstance(arguments, dict) else str(arguments)
    named = _named_by_title(text)
    return not (wanted["address"] & named["address"] or any(
        _same_page(w, c) for w in wanted["page"] for c in named["page"]))


def refusal(step: Any, tool: str, arguments: Any) -> str:
    """Why the successful call of *tool* with *arguments* cannot prove *step*,
    or "" when it can (module doc). Pure."""
    from kazma_core.safety.side_effects import Reach, reach

    kind = str(getattr(step, "kind", "") or "").strip().lower()
    how_far = reach(tool, step_kind=kind, arguments=arguments)
    if kind == "write" and how_far == Reach.READ:
        return f"{tool} only reads, and a write step needs the call that made the change."
    if kind == "external" and how_far in (Reach.READ, Reach.LOCAL):
        done = "only reads" if how_far == Reach.READ else "changes only this machine"
        return (f"{tool} {done}, and an external step needs the call that acted outside "
                "(a send, a post, a push).")
    wanted = _named_by_title(str(getattr(step, "title", "") or ""))
    called, cut = destinations(arguments)
    if cut:
        return f"{tool}'s arguments are too many to check against the step, so they prove nothing."
    if kind == "external" and tool in _COMMANDS and _command_misses(wanted, arguments):
        return f"the command {tool} ran does not name the address or page the step names."
    wrong = _wrong_destination(wanted, called)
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
