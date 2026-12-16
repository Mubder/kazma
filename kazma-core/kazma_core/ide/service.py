"""IDE Service — transport-agnostic coding backend for Kazma.

This module is the single source of truth for all "IDE" capabilities
(file read/write, run/exec, diff, grep, git, swarm dispatch). It is
deliberately **transport-neutral**: it contains zero platform/UI logic
and never sees Telegram/Discord/Slack/Web/TUI identifiers. Every channel
(Web, TUI, Telegram, Slack, Discord) and the swarm drive the *same*
service, exactly like the supervisor graph and SwarmEngine stay
platform-neutral.

Safety model
-----------
All mutating/executing operations are delegated to the existing
``LocalToolRegistry`` tools (``file_write``, ``file_apply_patch``,
``shell_exec``, ``python_exec``). Those tools already enforce:

  * workspace scoping (fail-closed path-traversal guard in
    ``tool_registry._workspace_scope_error`` and ``tools/file_write``), and
  * the HITL danger-tool gate via ``kazma_core.swarm.safety.SafetyMiddleware``
    (which posts an approval request to the SwarmMessageBus and awaits the
    operator's decision).

So the IDE reuses the *exact same* safety layer the agent and swarm use —
no parallel, un-gated write/exec path is ever created.
"""

from __future__ import annotations

import asyncio
import difflib
import logging
from pathlib import Path
from typing import Any

#: Cap on what the web editor will open as text. CodeMirror bogs down long
#: before this, and a multi-MB buffer in a browser tab helps nobody.
MAX_EDITOR_FILE_BYTES = 2 * 1024 * 1024

__all__ = ["IdeService", "get_ide_service", "reset_ide_service"]

logger = logging.getLogger(__name__)


def _resolve_workspace_root() -> Path:
    """Resolve the active workspace root — **must match** ``file_write._get_workspace``.

    Single source of truth: ``kazma_core.tools.file_write._get_workspace``
    (scope → active WorkspaceStore → configure_workspace pin → env → default).
    Never invent a parallel precedence that can re-pin IDE to KAZMA_WORKSPACE
    while chat tools use ShipX after Switch Repo.
    """
    # No CWD fallback: the ladder ends in the data-dir sandbox, and a
    # `Path.cwd() / "kazma-data"` answer gave the IDE a different root from
    # the chat tools whenever it fired.
    from kazma_core.tools.file_write import _get_workspace

    return _get_workspace().resolve()


def _lang_for_path(path: Path) -> str:
    """Best-effort language hint for an editor (used by UI highlighting)."""
    ext = path.suffix.lower()
    return {
        ".py": "python",
        ".js": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".jsx": "javascript",
        ".html": "html",
        ".css": "css",
        ".json": "json",
        ".md": "markdown",
        ".sh": "bash",
        ".yml": "yaml",
        ".yaml": "yaml",
        ".toml": "toml",
        ".sql": "sql",
        ".rs": "rust",
        ".go": "go",
        ".java": "java",
        ".c": "c",
        ".cpp": "cpp",
        ".rb": "ruby",
        ".php": "php",
    }.get(ext, "plaintext")


def _kazma_file_refusal(target: Path, *, write: bool) -> str | None:
    """Why the IDE will not open *target*, when it is one of Kazma's own
    stores or secret files, or (with *write*) its configuration, which every
    door reads and none changes (``store_registry.is_kazma_store``, the one
    predicate every door asks), or (with *write*) a file in Kazma's own
    install (``safety/install_edits``); None for any other path."""
    from kazma_core.store_registry import is_kazma_store, store_refusal

    if is_kazma_store(target, write=write):
        return store_refusal(target, door="the IDE")
    if not write:
        return None
    # A save, patch or delete in Kazma's own install (safety/install_edits):
    # said before the write tool is asked, which refuses it too, in the
    # reader's language. The IDE's card is not a chat's: with the owner's
    # switch on, such a change is still asked for in a chat.
    from kazma_core.safety.install_edits import install_edits_allowed, install_refusal

    if install_refusal(target, door="the IDE", before_card=True, chat=False, tool="file_write") is None:
        return None
    key = "ide.install_change_chat_only" if install_edits_allowed() else "ide.install_change_refused"
    return _said(key, path=str(target))


def _said(key: str, **values: Any) -> str:
    """*key*'s sentence in the reader's language, *values* filled in; the
    key itself where the UI's catalog is not loaded (a code a page can word)."""
    try:
        from kazma_ui.i18n import current_language, t
    except ImportError:
        return key
    return t(key, current_language(), **values)


#: How much of git's own error text a log record keeps.
_GIT_ERR_LOGGED = 500


def _git_answer(parts: list[str], code: int, out: str, err: str) -> dict[str, Any]:
    """The IDE's answer to a card-less git read: what git printed on its
    output, and for a read that failed a sentence in the reader's language.

    Git's own error text is never in the answer: a repository's settings
    can make it quote a file. It goes to the log, masked by shape
    (``errors.redact_secrets``) and cut. A diff, show or log asked with
    ``--exit-code`` or ``--quiet`` that exits 1 found differences: that is
    an answer, said in a sentence, not a failure.
    """
    from kazma_core.errors import redact_secrets

    said = redact_secrets(err.strip())[:_GIT_ERR_LOGGED] if err.strip() else ""
    verb = parts[0] if parts else "?"
    if code == 0:
        if said:
            logger.debug("[IdeService] git %s wrote to its error output: %s", verb, said)
        return {"ok": True, "error": None, "output": out.strip()}
    if code == 1 and verb in ("diff", "show", "log") and {"--exit-code", "--quiet"} & set(parts):
        found = _said("ide.git_read_differences")
        return {"ok": True, "error": None, "exit_code": 1,
                "output": f"{out.strip()}\n{found}" if out.strip() else found}
    logger.info("[IdeService] git %s exited %d: %s", verb, code, said or "(no message)")
    if "unknown option" in err.lower() and "no-lazy-fetch" in err:
        return {"ok": False, "error": _said("ide.git_read_needs_newer_git"), "output": ""}
    return {"ok": False, "error": _said("ide.git_read_failed", code=code),
            "output": out.strip()}


def _is_readonly_git(subcommand: str) -> bool:
    """True when *subcommand* is one of the card-less git forms by its words
    (``git_policy.card_less_shape``): ``kazma_ui.ide_effects`` admits it as a
    read. The repository's own check comes after, in :meth:`IdeService.git`,
    and a read it sends to the card is answered ``needs_approval`` there."""
    from kazma_core.ide.git_policy import card_less_shape, split_git_command
    try:
        return card_less_shape(split_git_command(subcommand)) is not None
    except ValueError:
        return False


class IdeService:
    """Transport-neutral coding backend.

    All methods are coroutines and return plain ``dict`` structures so they
    serialize cleanly to JSON (Web) and to markdown (chat platforms).
    """

    def __init__(self) -> None:
        self._root = _resolve_workspace_root()

    # ── Path helpers ───────────────────────────────────────────────────

    @property
    def root(self) -> Path:
        """The workspace root, re-resolved to honor any active workspace_scope."""
        self._root = _resolve_workspace_root()
        return self._root

    def refresh_root(self) -> Path:
        """Re-resolve the workspace root (call after a workspace switch).

        Kept for explicit callers (commands.py, mcp_server.py) that want
        to force a re-resolution. The ``root`` property also re-resolves
        automatically, so this is mainly for API compatibility.
        """
        self._root = _resolve_workspace_root()
        return self._root

    async def _aresolve(self, rel_path: str, *, write: bool = False) -> Path:
        """:meth:`resolve` in a thread.

        Resolving reads the workspace store (the root is re-resolved on every
        call) and the filesystem (``realpath``): every async method resolves
        through this, never on the event loop (2026-10-01).
        """
        return await asyncio.to_thread(self.resolve, rel_path, write=write)

    def resolve(self, rel_path: str, *, write: bool = False) -> Path:
        """Resolve a (possibly relative) path against the workspace root.

        Raises ``ValueError`` if the result escapes the workspace (path
        traversal protection), or names one of Kazma's own stores or secret
        files, wherever it is; with *write* (a save, a patch, a delete) also
        Kazma's configuration, which the IDE opens but never changes.
        Absolute paths inside the root are allowed.
        Uses ``os.path.realpath`` (fully symlink/junction aware) so the
        check is robust on Windows where ``%LOCALAPPDATA%\\Temp`` is often a
        junction.

        The root is re-resolved on each call so per-task ``workspace_scope``
        (Phase 3) is honored — the IDE layer no longer caches a stale root
        across workspace switches.
        """
        import os

        ws_root = self.root  # re-resolves, honoring workspace_scope
        if not rel_path:
            return ws_root
        # On the text, before anything below resolves it: resolving a
        # network path connects to its host (2026-11-14, the 2026-11-10 rule
        # this resolver missed; gate tests/test_remote_paths_refused_before_touching.py).
        from kazma_core.workspace.remote_paths import remote_path_reason, resolve_local_path

        remote = remote_path_reason(rel_path)
        if remote:
            raise ValueError(remote)
        rel = rel_path.strip()
        if not os.path.isabs(rel):
            # Root-relative inputs may carry leading separators — strip
            # them. Platform-ABSOLUTE inputs (POSIX "/etc/…" or Windows
            # "C:\\…") are kept so the absolute branch below resolves them
            # and containment decides: previously the unconditional lstrip
            # silently rebased POSIX-absolute paths INTO the workspace,
            # so the documented outside-root denial never fired on Linux
            # (deep-audit 2026-08-19 CI triage / test_resolve_blocks_…).
            rel = rel.lstrip("/\\")
        norm = os.path.normpath(rel)

        # A normalized relative path that still starts with ".." escapes the
        # workspace. This string-level check is immune to symlinks/junctions
        # (e.g. pytest's ``pytest-of-*`` temp dir on Windows), unlike a
        # symlink-aware ``realpath`` comparison which can be fooled by the
        # way ``..`` cancels a symlinked ancestor.
        if not os.path.isabs(rel) and (norm == ".." or norm.startswith(".." + os.path.sep)):
            raise ValueError(
                f"Path '{rel_path}' escapes the workspace root "
                f"({ws_root}); access denied."
            )

        try:
            if os.path.isabs(rel):
                # Absolute inputs are NOT blindly trusted; we resolve them and
                # let the containment check below decide whether they fall inside
                # the workspace root or a path grant.
                target = resolve_local_path(rel)
            else:
                # A drive or rooted segment can discard the join's left side.
                # Check the lexical path before following any link, then check
                # the real destination below as well.
                candidate = os.path.abspath(os.path.join(ws_root, norm))
                if candidate == str(ws_root):
                    target = ws_root
                elif candidate.startswith(str(ws_root).rstrip(os.sep) + os.sep):
                    target = resolve_local_path(candidate)
                else:
                    raise ValueError("Path escapes the workspace root.")
        except PermissionError:
            raise ValueError("This is not a local workspace path.") from None

        # Both paths are canonical. Compare path components, including at a
        # filesystem root, where appending another separator is incorrect.
        if not target.is_relative_to(ws_root):
            # Path grants / durable extra roots / allow_absolute (shared policy)
            try:
                from kazma_core.workspace.path_policy import check_path_access

                # In the caller's own mode: a save outside the workspace is a
                # write, and Kazma's configuration is readable but never
                # writable (2026-11-27); the write tools re-check anyway.
                access = check_path_access(target, "write" if write else "read")
                if access.allowed:
                    return target
            except Exception:
                pass
            raise ValueError(
                f"Path '{rel_path}' is outside the workspace root "
                f"({ws_root}); access denied. "
                "Use request_path_access to request a grant, or add an Extra "
                "folder in Settings → Workspace."
            )
        # Inside the workspace too, Kazma's own stores and secret files are
        # refused: the branch above asks check_path_access only for a path
        # outside it, and every IDE door (open, completion, hover, symbols,
        # diagnostics, run, save, delete) resolves through here. On an install
        # whose workspace is the install folder, code completion offered the
        # words of .env (2026-11-26; gate tests/test_ide_reads_refuse_kazma_files.py).
        refusal = _kazma_file_refusal(target, write=write)
        if refusal:
            raise ValueError(refusal)
        # Return the original (non-realpath) resolved path for display.
        return target

    # ── Tool delegation (safety reused) ───────────────────────────────

    async def _call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Execute a built-in tool through the shared registry.

        The registry enforces workspace scoping + HITL gating, so this is
        the ONLY execution path used by the IDE. Never call the underlying
        tool functions directly from the IDE layer.
        """
        import uuid

        from kazma_core.agent.effect_journal import EffectUncertain, execute_operation
        from kazma_core.agent.tool_registry import get_tool_registry

        try:
            result = await execute_operation(
                "ide-call", uuid.uuid4().hex, tool_name, arguments,
                lambda: get_tool_registry().execute(tool_name, arguments),
            )
        except EffectUncertain as exc:
            return {"ok": False, "tool": tool_name, "output": "", "error": str(exc),
                    "effect_uncertain": True}
        ok = bool(result.get("is_error")) is False
        return {
            "ok": ok,
            "tool": tool_name,
            "output": result.get("content", ""),
            "error": None if ok else result.get("content", "Tool execution failed"),
            "effect_uncertain": bool(result.get("effect_uncertain")),
        }

    # ── IDE operations ─────────────────────────────────────────────────

    async def read_file(self, rel_path: str) -> dict[str, Any]:
        """Read a file from the workspace. Returns raw content + language hint.

        **Not** via the ``file_read`` tool. That tool is LLM-facing and
        deliberately reformats: every line is prefixed ``"{LINE_NUM}|"`` so the
        model can cite lines, and a repeat read in the same turn is answered
        with an ``[ALREADY READ THIS TURN ...]`` banner instead of the bytes.
        Both are right for a model and catastrophic for an editor — the buffer
        showed numbered, banner-prefixed text, and saving it would have written
        that back over the user's file.

        So this reads bytes directly, while keeping every check the tool
        applied: :meth:`resolve` for symlink-aware containment, and
        ``check_path_access`` for workspace scope and path grants. Writes still
        go through ``file_write`` and its HITL gate — only the read shape
        changed.
        """
        return await asyncio.to_thread(self._read_file_sync, rel_path)

    def _read_file_sync(self, rel_path: str) -> dict[str, Any]:
        """Blocking half of :meth:`read_file` (store, path checks, bytes)."""
        try:
            target = self.resolve(rel_path)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "content": "", "lang": "plaintext", "lines": 0}
        if not target.exists() or not target.is_file():
            return {
                "ok": False,
                "error": f"File not found: {rel_path}",
                "content": "",
                "lang": _lang_for_path(target),
                "lines": 0,
            }

        def _fail(message: str) -> dict[str, Any]:
            return {
                "ok": False,
                "error": message,
                "content": "",
                "lang": _lang_for_path(target),
                "lines": 0,
            }

        # Workspace scope + path grants — the same gate file_read applies.
        try:
            from kazma_core.workspace.path_policy import check_path_access, denied_message

            access = check_path_access(target, "read")
            if not access.allowed:
                return _fail(denied_message(str(target), "read", result=access))
        except ImportError:  # pragma: no cover - policy module always ships
            pass

        try:
            size = target.stat().st_size
            if size > MAX_EDITOR_FILE_BYTES:
                return _fail(
                    f"File is too large to open in the editor "
                    f"({size // 1024} KB > {MAX_EDITOR_FILE_BYTES // 1024} KB)."
                )
            raw = target.read_bytes()
        except OSError as exc:
            return _fail(f"Could not read {rel_path}: {exc}")

        # A NUL byte in the first block is the usual binary tell. Showing a
        # decoded blob invites the user to "save" mojibake over a real binary.
        if b"\x00" in raw[:8192]:
            return _fail(f"{rel_path} looks like a binary file; not opening it as text.")

        # errors="replace" so one bad byte shows a glyph instead of failing the
        # whole open. Explicit encoding, never the platform locale.
        content = raw.decode("utf-8", errors="replace")
        return {
            "ok": True,
            "error": None,
            "path": rel_path,
            "content": content,
            "lang": _lang_for_path(target),
            "lines": content.count("\n") + (1 if content and not content.endswith("\n") else 0),
        }

    async def write_file(self, rel_path: str, content: str) -> dict[str, Any]:
        """Write content to a workspace file.

        Delegates to ``file_write`` -> triggers the HITL danger-tool gate when
        safety is enabled and no approval has been granted. Returns the tool's
        success/error message.
        """
        try:
            target = await self._aresolve(rel_path, write=True)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "path": rel_path}
        res = await self._call_tool("file_write", {"path": str(target), "content": content})
        res["path"] = rel_path
        return res

    async def apply_patch(
        self,
        rel_path: str,
        *,
        old_string: str = "",
        new_string: str = "",
        patch: str = "",
        replace_all: bool = False,
    ) -> dict[str, Any]:
        """Surgically edit a workspace file (search-replace or unified diff).

        Delegates to ``file_apply_patch`` so the HITL danger-tool gate applies.
        Prefer this over :meth:`write_file` for edits to existing files.
        """
        try:
            target = await self._aresolve(rel_path, write=True)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "path": rel_path}
        res = await self._call_tool(
            "file_apply_patch",
            {
                "path": str(target),
                "old_string": old_string,
                "new_string": new_string,
                "patch": patch,
                "replace_all": bool(replace_all),
            },
        )
        res["path"] = rel_path
        return res

    async def apply_patch_set(self, patches: list[dict[str, Any]]) -> dict[str, Any]:
        """Multi-file surgical edit — one HITL card via file_apply_patch_set."""
        resolved: list[dict[str, Any]] = []
        for item in patches or []:
            rel = str(item.get("path") or "")
            try:
                target = await self._aresolve(rel, write=True)
            except ValueError as exc:
                return {"ok": False, "error": str(exc), "path": rel}
            row = dict(item)
            row["path"] = str(target)
            resolved.append(row)
        return await self._call_tool("file_apply_patch_set", {"patches": resolved})

    async def restore_file_checkpoint(
        self, checkpoint_id: str, path: str = "", hunk_index: int = -1,
    ) -> dict[str, Any]:
        """Put a checkpoint's files back: all of them, one (*path*), or one
        change of it (*hunk_index*).

        Delegates to the ``file_restore`` tool, so one approval is asked for
        the whole restore, held to exactly what it changes. ``changes`` in the
        answer is that list; empty, with nothing asked, when every file is
        already as the checkpoint holds it. Raises ValueError (the checkpoint
        store's own words) for a checkpoint, file or change that is not there.
        """
        from kazma_core.tools.file_restore import planned_changes

        changes = await asyncio.to_thread(planned_changes, checkpoint_id, path, hunk_index)
        answer = {"checkpoint_id": checkpoint_id, "changes": changes}
        if not changes:
            return {"ok": True, "effect_uncertain": False, **answer}
        res = await self._call_tool("file_restore", {
            "checkpoint_id": checkpoint_id, "path": path, "hunk_index": hunk_index, "changes": changes,
        })
        return {**res, **answer}

    async def delete_file(self, rel_path: str) -> dict[str, Any]:
        """Delete a file or directory from the workspace.

        Delegates to the ``file_delete`` tool so the HITL danger-tool gate
        applies (deletion is in the danger tier). Directories are removed
        recursively. The path is traversal-checked via :meth:`resolve`.
        """
        try:
            target = await self._aresolve(rel_path, write=True)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "path": rel_path}
        if not await asyncio.to_thread(target.exists):
            return {"ok": False, "error": f"Path not found: {rel_path}", "path": rel_path}
        res = await self._call_tool("file_delete", {"path": str(target)})
        res["path"] = rel_path
        return res

    async def list_path(self, rel_path: str = "") -> dict[str, Any]:
        """List a directory inside the workspace.

        Returns ``files`` as a list of entry *names* (strings) for backward
        compatibility with the ``/ide ls`` chat command, plus an ``entries``
        key with structured ``{name, path, is_dir}`` objects for forward-
        compatible callers (TUI/Web). The path is resolved and
        traversal-checked via :meth:`resolve` first.
        """
        return await asyncio.to_thread(self._list_path_sync, rel_path)

    def _list_path_sync(self, rel_path: str) -> dict[str, Any]:
        """Blocking half of :meth:`list_path` (store, directory listing)."""
        try:
            target = self.resolve(rel_path)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "files": [], "entries": [], "path": rel_path}
        if not target.exists():
            return {"ok": False, "error": f"Path not found: {rel_path}", "files": [], "entries": [], "path": rel_path}
        if not target.is_dir():
            return {"ok": False, "error": f"Not a directory: {rel_path}", "files": [], "entries": [], "path": rel_path}
        entries: list[dict[str, Any]] = []
        try:
            for child in sorted(target.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower())):
                # Skip dotfiles/hidden and common noise at the root.
                if child.name.startswith("."):
                    continue
                try:
                    rel = str(child.relative_to(self._root)).replace("\\", "/")
                except ValueError:
                    rel = child.name
                entries.append({"name": child.name, "path": rel, "is_dir": child.is_dir()})
        except Exception as exc:
            return {"ok": False, "error": f"List failed: {exc}", "files": [], "entries": [], "path": rel_path}
        return {
            "ok": True,
            "error": None,
            "path": rel_path,
            "root": str(self._root),
            "files": [e["name"] for e in entries],
            "entries": entries,
        }

    async def search(self, pattern: str, glob: str = "*.py", limit: int = 50) -> dict[str, Any]:
        """Regex search across the workspace."""
        res = await self._call_tool(
            "file_search",
            {"pattern": pattern, "path": str(self._root), "glob": glob, "limit": limit},
        )
        if not res["ok"]:
            return {"ok": False, "error": res["error"], "matches": []}
        matches = [line for line in res["output"].splitlines() if line.strip()]
        return {"ok": True, "error": None, "pattern": pattern, "matches": matches}

    async def codebase_search(
        self,
        query: str,
        *,
        mode: str = "auto",
        glob: str = "",
        limit: int = 20,
    ) -> dict[str, Any]:
        """Symbol + text search via the workspace code index (read-only)."""
        res = await self._call_tool(
            "codebase_search",
            {"query": query, "mode": mode, "glob": glob, "limit": limit},
        )
        return {
            "ok": res["ok"],
            "error": res.get("error"),
            "output": res.get("output", ""),
            "query": query,
        }

    async def run(self, command: str, timeout: int = 60) -> dict[str, Any]:
        """Execute a shell command inside the workspace (scoped + HITL gated).

        Use this for running tests, linters, builds, or a script file, e.g.
        ``run("pytest -q")`` or ``run("python main.py")``.
        """
        if not command or not command.strip():
            return {"ok": False, "error": "Empty command", "output": ""}
        return await self._call_tool("shell_exec", {"command": command, "timeout": timeout})

    async def run_file(self, rel_path: str, timeout: int = 60) -> dict[str, Any]:
        """Run a script file via an allowlisted path (not shell interpreters).

        ``shell_exec`` deliberately bans ``python``/``node``/``bash`` (post-HITL
        RCE surface). Python files go through ``python_exec`` / code_exec.
        Other extensions use allowlisted build tools when possible (``pytest``
        not applicable for arbitrary files). Unsupported types return a clear
        error instead of a misleading allowlist failure after HITL.
        """
        try:
            target = await self._aresolve(rel_path)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "output": ""}
        if not await asyncio.to_thread(target.is_file):
            return {"ok": False, "error": f"File not found: {rel_path}", "output": ""}

        ext = target.suffix.lower()
        if ext == ".py":
            # Prefer reading source + python_exec (sandboxed / Docker-jail path).
            try:
                source = await asyncio.to_thread(target.read_text, encoding="utf-8")
            except OSError as exc:
                return {"ok": False, "error": f"Cannot read {rel_path}: {exc}", "output": ""}
            # Cap runaway files before shipping to the executor.
            if len(source) > 200_000:
                return {
                    "ok": False,
                    "error": f"File too large for python_exec ({len(source)} chars).",
                    "output": "",
                }
            return await self._call_tool(
                "python_exec",
                {"code": source, "timeout": timeout},
            )

        if ext in (".js", ".ts", ".mjs", ".cjs"):
            return {
                "ok": False,
                "error": (
                    f"Running {ext} files via shell is blocked (node/npx not in "
                    "shell_exec allowlist). Use shell_exec with an allowlisted "
                    "tool (e.g. pytest/ruff) or run via an external terminal."
                ),
                "output": "",
            }

        if ext in (".sh", ".bash", ".ps1", ".bat", ".cmd", ".rb", ".go"):
            return {
                "ok": False,
                "error": (
                    f"Running {ext} files via shell interpreters is blocked. "
                    "shell_exec only allows a fixed binary allowlist (no bash/"
                    "python/node). Open a system terminal or use an allowlisted "
                    "command (e.g. pytest, ruff, git)."
                ),
                "output": "",
            }

        return {
            "ok": False,
            "error": f"No safe runner for {ext} files.",
            "output": "",
        }

    async def diff(self, rel_path: str, old_content: str, new_content: str) -> dict[str, Any]:
        """Produce a unified diff between two versions of a file (no tool call).

        Lines are split without their endings: ``lineterm=""`` and the
        ``"\\n"`` join add one, and kept endings made every changed line end
        twice -- a blank line under each (2026-11, FA-244).
        """
        old_lines = old_content.splitlines()
        new_lines = new_content.splitlines()
        unified = difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"a/{rel_path}",
            tofile=f"b/{rel_path}",
            lineterm="",
        )
        text = "\n".join(unified)
        return {
            "ok": True,
            "error": None,
            "path": rel_path,
            "diff": text,
            "changed": bool(text),
        }

    async def git(self, subcommand: str, timeout: int = 60, *, admitted_as_read: bool = False) -> dict[str, Any]:
        """Run a git subcommand inside the workspace.

        A card-less form (``git_policy.CARD_LESS``: status, listings, names,
        and the contents reads ``safety.git_kazma_files`` judges in the
        repository) runs here via ``subprocess``, with no approval card: the
        IDE asks ``status -s`` on every start (Hands 0.11: through
        ``shell_exec`` it spammed Telegram REJECTED cards). Everything else
        goes to ``run()`` -> ``shell_exec``, whose approval card shows the
        exact command: an unknown verb or option, a tree, a blob, a note, a
        stash entry, a commit no ref holds, push, commit, clean.

        *admitted_as_read*: the caller let the request in as a read
        (``kazma_ui.ide_effects``), so it starts no effect here; a read the
        repository's check sends to the card is answered ``needs_approval``,
        with the command, for the caller to send through its effect route.
        """
        if not subcommand or not subcommand.strip():
            return {"ok": False, "error": "Empty git subcommand", "output": ""}
        sub = subcommand.strip()
        from kazma_core.ide.git_policy import card_less_shape, kazma_operand_refusal, split_git_command
        try:
            parts = split_git_command(sub)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "output": ""}
        root = await asyncio.to_thread(lambda: self.root)
        refusal = await asyncio.to_thread(kazma_operand_refusal, parts, root)
        if refusal:
            return {"ok": False, "error": refusal, "output": ""}
        if card_less_shape(parts) is not None:
            answer = await self._git_read(parts, timeout=timeout)
            if answer is not None:
                return answer
            if admitted_as_read:
                return {"ok": False, "needs_approval": True, "command": f"git {sub}",
                        "error": _said("ide.git_needs_approval"), "output": ""}
        return await self.run(f"git {sub}", timeout=timeout)

    async def _git_read(self, parts: list[str], timeout: int = 60) -> dict[str, Any] | None:
        """A card-less git read, with no approval card; None when it goes to
        the card instead.

        The form is checked in the workspace (``git_policy.card_less_form``)
        and judged, run and filtered by ``safety.git_kazma_files.
        run_card_less``, every question to git with this read's own argv
        (no pager, ``READ_GLOBALS``, the workspace as the work tree) and
        environment (git's own variables dropped; ``git_read.read_config_env``:
        the settings ``read_settings()`` lists and each filter driver key
        the configuration holds, emptied), through ``git_read.run_git``,
        whose bound holds for the programs git starts. The answer is what
        git printed on its output: a read that fails says so in a sentence
        of the reader's language, and git's own error text goes to the log
        only, masked by shape (it can quote what a file holds)."""
        import asyncio
        import os
        import subprocess
        from collections.abc import Sequence

        from kazma_core.ide.git_policy import card_less_form
        from kazma_core.safety.git_kazma_files import CardLessRead, run_card_less
        from kazma_core.safety.git_read import FILTER_KEYS, READ_GLOBALS, read_config_env, run_git
        from kazma_core.safety.post_hitl import resolve_shell_binary, system_path_dirs
        from kazma_core.security.child_env import tool_child_env

        root = await asyncio.to_thread(lambda: self.root)
        cwd = str(root)
        form = await asyncio.to_thread(card_less_form, parts, root)
        if form is None:
            return None
        binary = await asyncio.to_thread(
            resolve_shell_binary, "git",
            restricted_path=os.pathsep.join(system_path_dirs()),
        )
        if not binary:
            return {"ok": False, "error": _said("ide.git_read_not_found"), "output": ""}
        # --no-lazy-fetch (READ_GLOBALS) is also a capability requirement:
        # older Git must refuse before a read, rather than silently ignoring
        # a new environment key.
        base_argv = [binary, "--no-pager", *READ_GLOBALS, f"--work-tree={cwd}"]

        def _run() -> CardLessRead:
            import time

            deadline = time.monotonic() + max(1, int(timeout))
            # Keep operator newline configuration while dropping process-level
            # repo/config injections and trace paths from the scrubbed builder.
            env = tool_child_env()
            config_paths = {"GIT_CONFIG_SYSTEM", "GIT_CONFIG_GLOBAL"}
            for key in list(env):
                if key.upper().startswith("GIT_") and key.upper() not in config_paths:
                    env.pop(key)
            env.update({
                "GIT_OPTIONAL_LOCKS": "0",
                "GIT_CEILING_DIRECTORIES": str(root.parent),
                "GIT_NO_LAZY_FETCH": "1",
            })
            # The read's settings, in the environment (git_read.read_config_env):
            # first without the filter drivers, which git is asked for whole.
            asked_env = read_config_env(dict(env))

            def _ask(args: Sequence[str]) -> tuple[int, str, str]:
                return run_git([*base_argv, *args], cwd=cwd, env=asked_env,
                               timeout=deadline - time.monotonic())

            code, listed, err = _ask(FILTER_KEYS)
            if code not in (0, 1):
                return CardLessRead(code, listed, err)
            asked_env = read_config_env(dict(env), listed)
            return run_card_less(root, _ask, form)

        try:
            read = await asyncio.to_thread(_run)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": _said("ide.git_read_timed_out"), "output": ""}
        except OSError as exc:
            logger.warning("[IdeService] git could not start for a card-less read: %s", type(exc).__name__)
            return {"ok": False, "error": _said("ide.git_read_not_found"), "output": ""}
        if read.card is not None:
            return None
        return _git_answer(parts, read.code, read.out, read.err)

    async def send_to_swarm(
        self,
        instruction: str,
        workers: list[str] | None = None,
        pattern: str = "auto",
        context: str = "",
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """Dispatch a coding task to the swarm, reusing the existing engine.

        The swarm's workers already call the same file/exec tools over the
        workspace, so a dispatched agent can read/edit/run files seamlessly.
        Returns the created task id (or an error if the engine is unavailable).

        ``pattern`` is one of: ``auto``, ``dispatch``, ``pipeline``,
        ``consult``, ``fanout``, ``broadcast``.

        ``workspace_id`` (optional, Phase 3) targets a specific WorkspaceStore
        row so the dispatched workers operate on that repo rather than the
        process-wide active one.

        The workspace/repo/tool environment facts are attached to the task
        ``context`` so the worker's prompt-assembly path
        (``InProcessWorker.dispatch``) surfaces them — this closes the gap
        where ``IdeService`` knew the root but dropped it at the swarm
        boundary.
        """
        try:
            from kazma_core.swarm.engine import get_swarm_engine
            from kazma_core.swarm.task import SwarmTask, TaskType

            engine = get_swarm_engine()
        except Exception as exc:
            logger.debug("[IdeService] Swarm engine unavailable: %s", exc)
            return {
                "ok": False,
                "error": "Swarm engine is not available in this deployment.",
                "task_id": None,
            }

        type_map = {
            "auto": TaskType.DISPATCH,
            "dispatch": TaskType.DISPATCH,
            "pipeline": TaskType.PIPELINE,
            "consult": TaskType.CONSULT,
            "fanout": TaskType.FAN_OUT,
            "broadcast": TaskType.BROADCAST,
        }
        task_type = type_map.get(pattern, TaskType.DISPATCH)

        # Build the environment context block so the worker knows where it
        # is and what tools it has. Caller-supplied context (e.g. file
        # content from the Web IDE) is appended after the env block.
        full_context = ""
        try:
            from kazma_core.ide.env_context import build_env_context

            # In a thread: the builder probes git (up to 2 x 4 s) and reads
            # the workspace store. It ran on the loop "on purpose" from
            # 2026-08-27 (a test was unsteady with the thread), so an IDE or
            # chat `/ide` dispatch could freeze every open chat for seconds;
            # the store's threading has been fixed since (2026-10-02).
            full_context = await build_env_context(workspace_id=workspace_id)
        except Exception:
            logger.warning("[IdeService] env_context build failed — dispatched worker may lack workspace awareness", exc_info=True)
        if context:
            full_context = f"{full_context}\n\n--- Task context ---\n{context}"

        meta: dict[str, Any] = {"source": "ide"}
        if workspace_id:
            meta["workspace_id"] = workspace_id

        task = SwarmTask(
            prompt=instruction,
            type=task_type,
            workers=list(workers or []),
            context=full_context,
            timeout=300.0,
            metadata=meta,
            workspace_id=workspace_id,
        )
        try:
            await engine.dispatch(task)
        except Exception as exc:
            logger.warning("[IdeService] Swarm dispatch failed: %s", exc)
            return {"ok": False, "error": f"Swarm dispatch failed: {exc}", "task_id": None}
        return {"ok": True, "error": None, "task_id": task.id}


# ══════════════════════════════════════════════════════════════════════════
# Process-wide singleton
# ══════════════════════════════════════════════════════════════════════════

_ide_service: IdeService | None = None


def get_ide_service() -> IdeService:
    """Return the shared IdeService singleton.

    Use this instead of constructing ``IdeService()`` directly so the whole
    process shares one workspace-root resolution.
    """
    global _ide_service
    if _ide_service is None:
        _ide_service = IdeService()
    return _ide_service


def reset_ide_service() -> None:
    """Drop the singleton reference (used by test teardown)."""
    global _ide_service
    _ide_service = None
