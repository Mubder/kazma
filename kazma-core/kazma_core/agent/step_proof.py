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
  proves it only when the command names it too -- a ``git push`` to a remote
  of the workspace's repository names that remote's address, read from the
  repository's own config (read-only, never git itself or the network).

Everything else proves the step, as before: a step left open with its work
done stopped the task with "no_progress" (the run-2 review). Destinations are
read by ``outside_request``, the reader the effect receipts use.
"""

from __future__ import annotations

import configparser
import json
import logging
import shlex
from pathlib import Path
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


def _pushed_remotes(text: str) -> list[str]:
    """The remotes a command's ``git push`` segments push to, as written (a
    name or an address; ``origin`` when a push names none)."""
    try:
        lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        tokens = text.split()
    remotes: list[str] = []
    segment: list[str] = []
    for token in [*tokens, ";"]:
        if token and set(token) <= set(";&|"):
            program = segment[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe") if segment else ""
            if program == "git" and "push" in segment[1:]:
                rest = [w for w in segment[segment.index("push") + 1:] if not w.startswith("-")]
                remotes.append(rest[0] if rest else "origin")
            segment = []
        else:
            segment.append(token)
    return remotes


def _git_config(root: Path) -> Path | None:
    """The config file of the repository at *root*: its ``.git`` folder's, or
    for a worktree or submodule (``.git`` a file naming the folder) the
    common folder's."""
    dot = root / ".git"
    if dot.is_dir():
        folder = dot
    elif dot.is_file():
        line = dot.read_text(encoding="utf-8", errors="replace").strip()
        if not line.startswith("gitdir:"):
            return None
        folder = (root / line[len("gitdir:"):].strip()).resolve()
        common = folder / "commondir"
        if common.is_file():
            folder = (folder / common.read_text(encoding="utf-8", errors="replace").strip()).resolve()
    else:
        return None
    config = folder / "config"
    return config if config.is_file() else None


def _remote_page(remote: str) -> tuple[str, str] | None:
    """The page an address of a git remote is (``git@host:owner/repo.git``
    and ``ssh://`` read as ``https://host/owner/repo``), or None."""
    url = remote.strip()
    if url.startswith("ssh://"):
        url = "https://" + url[len("ssh://"):].split("@", 1)[-1]
    elif "@" in url and ":" in url and "://" not in url:
        host_part, _, path = url.split("@", 1)[1].partition(":")
        url = f"https://{host_part}/{path}"
    found = page(url)
    if found is None:
        return None
    host, path = found
    return host.split(":", 1)[0], path.removesuffix(".git")


def _remote_pages(remotes: list[str]) -> set[tuple[str, str]]:
    """The pages the pushed *remotes* are: an address as written, a name by
    the workspace's repository config (read-only). Blocking (a file read)."""
    pages: set[tuple[str, str]] = set()
    named: list[str] = []
    for remote in remotes:
        found = _remote_page(remote)
        if found is not None:
            pages.add(found)
        else:
            named.append(remote)
    if not named:
        return pages
    try:
        from kazma_core.workspace.binding import resolve_active_root

        config_path = _git_config(Path(resolve_active_root()))
        if config_path is None:
            return pages
        config = configparser.ConfigParser(strict=False, interpolation=None)
        config.read(config_path, encoding="utf-8")
    except (OSError, configparser.Error, RuntimeError, ValueError):
        logger.warning("[step-proof] the workspace's git remotes could not be read", exc_info=True)
        return pages
    for name in named:
        url = config.get(f'remote "{name}"', "url", fallback="")
        if url and (found := _remote_page(url)) is not None:
            pages.add(found)
    return pages


def _command_misses(wanted: dict[str, set[Any]], arguments: Any) -> bool:
    """A command run for an external step whose title names an address or a
    page: the command must name it too (``curl`` to another host proves
    nothing). A ``git push`` names the address of the remote it pushes to
    (:func:`_remote_pages`). Blocking (the repository's config)."""
    if not (wanted["address"] or wanted["page"]):
        return False
    text = " ".join(str(v) for v in (arguments or {}).values()) if isinstance(arguments, dict) else str(arguments)
    named = _named_by_title(text)
    if wanted["address"] & named["address"] or any(
            _same_page(w, c) for w in wanted["page"] for c in named["page"]):
        return False
    pushed = _remote_pages(_pushed_remotes(text)) if wanted["page"] else set()
    return not any(_same_page(w, c) for w in wanted["page"] for c in pushed)


def refusal(step: Any, tool: str, arguments: Any) -> str:
    """Why the successful call of *tool* with *arguments* cannot prove *step*,
    or "" when it can (module doc). Blocking only for a pushing command (the
    repository's config)."""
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
