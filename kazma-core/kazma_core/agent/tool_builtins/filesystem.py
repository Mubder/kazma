"""File read/write/search/patch tools and workspace path grants.

Extracted from the former ``tool_builtins.py`` god module (2,833
lines) — audit O5. Tool bodies are unchanged; registration order
within this group is preserved.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from collections.abc import Iterator
from fnmatch import fnmatchcase
from pathlib import Path, PurePath
from typing import Any

from kazma_core.agent.tool_scope import resolve_in_scope
from kazma_core.tools.file_apply_patch import PatchItem
from kazma_core.workspace.binding import resolve_tool_path
from kazma_core.workspace.project_files import GENERATED_DIRS
from kazma_core.agent.tool_refusal import RefusedBeforeEffect, effect_unknown

logger = logging.getLogger(__name__)

# ── Walking and matching for file_search / file_list ────────────────────
#
# Directories a walk never enters. rglob used to descend into all of them
# and the skip test ran on what came back, so one file_search on the live
# install spent 19 s walking a 1.6 GB .venv (2026-09-23). They are pruned
# during the walk now, and only BELOW the root being walked: the old test
# looked at the absolute path, so a search inside kazma-data, or in any repo
# that sits under a folder named "build" or "dist", always found nothing.
#: The folders no project walk enters (``workspace.project_files``, the one list).
_WALK_SKIP_DIRS = GENERATED_DIRS
_SEARCH_MAX_FILES = 5000  # hard cap so a huge tree can't run for minutes
_SEARCH_MAX_FILE_BYTES = 500_000
_LIST_MAX_ENTRIES = 200
_MAX_GLOB_ALTERNATIVES = 64
# Windows paths are case-insensitive, and rglob matched them that way.
_FOLD_CASE = os.name == "nt"


def _expand_braces(pattern: str) -> list[str]:
    """``*.{js,ts}`` -> ``["*.js", "*.ts"]`` (nested braces too).

    Models write brace globs constantly and pathlib has no braces: the glob
    matched nothing and the search answered "No matches", which the model
    could not tell apart from a real miss.
    """
    out: list[str] = []
    todo = [pattern]
    while todo:
        pat = todo.pop(0)
        m = re.search(r"\{([^{},]*,[^{}]*)\}", pat)  # to the first comma: linear
        if m is None:
            if pat not in out:
                out.append(pat)
            continue
        todo.extend(pat[: m.start()] + alt + pat[m.end():] for alt in m.group(1).split(","))
        if len(todo) + len(out) > _MAX_GLOB_ALTERNATIVES:
            raise ValueError(
                f"glob {pattern!r} expands to more than {_MAX_GLOB_ALTERNATIVES} patterns"
            )
    return out


def _glob_segments(pattern: str) -> list[str]:
    """A glob split into path segments.

    ``**`` inside a segment (``kazma-**``) means ``*`` -- Python 3.13's rule.
    3.12's pathlib raised "'**' can only be an entire path component" and the
    tool failed (live 2026-09-24, ``glob=kazma-**/*.py``).
    """
    pat = pattern.strip()
    if os.name == "nt":
        pat = pat.replace("\\", "/")
    segs: list[str] = []
    for seg in pat.split("/"):
        if seg in ("", "."):
            continue
        if seg != "**" and "**" in seg:
            seg = re.sub(r"\*{2,}", "*", seg)
        if seg == "**" and segs and segs[-1] == "**":
            continue
        segs.append(seg.casefold() if _FOLD_CASE else seg)
    return segs


def _parts_match(parts: tuple[str, ...], segs: list[str]) -> bool:
    """Whether path *parts* match glob *segs* (``**`` spans zero or more parts)."""
    if not segs:
        return not parts
    head, rest = segs[0], segs[1:]
    if head == "**":
        return any(_parts_match(parts[i:], rest) for i in range(len(parts) + 1))
    return bool(parts) and fnmatchcase(parts[0], head) and _parts_match(parts[1:], rest)


class _Glob:
    """One glob, matched against paths relative to the root being walked.

    ``anywhere=True`` is rglob's reading (``*.py`` matches at any depth: the
    file_search contract); ``anywhere=False`` is Path.glob's (``*.py`` means
    the root's own children: file_list).
    """

    def __init__(self, pattern: str, *, anywhere: bool) -> None:
        text = (pattern or "*").strip() or "*"
        if PurePath(text).is_absolute() or text.startswith(("/", "\\")):
            raise ValueError(f"glob must be relative (got {pattern!r}); put the folder in path")
        self.alternatives: list[list[str]] = []
        for alt in _expand_braces(text):
            segs = _glob_segments(alt) or ["*"]
            if anywhere and segs[0] != "**":
                segs.insert(0, "**")
            self.alternatives.append(segs)
        self.recursive = any("**" in segs for segs in self.alternatives)
        self.depth = max(len(segs) for segs in self.alternatives)

    def matches(self, rel_parts: tuple[str, ...]) -> bool:
        if _FOLD_CASE:
            rel_parts = tuple(p.casefold() for p in rel_parts)
        return any(_parts_match(rel_parts, segs) for segs in self.alternatives)


def _is_linked_dir(path: str) -> bool:
    """A symlinked or junctioned directory: a walk that follows it can leave the root.

    ``workspace.real_paths.is_linked``: Python 3.11 has no
    ``os.path.isjunction``, and the walk entered junctions there.
    """
    from kazma_core.workspace.real_paths import is_linked

    return is_linked(path)


def _walk(root: Path, *, max_depth: int | None = None) -> Iterator[tuple[Path, bool]]:
    """``(path, is_dir)`` under *root*, sorted.

    Every directory is reported; a skipped or linked one is not entered, and
    nothing deeper than *max_depth* levels is.
    """
    base_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root):
        names = sorted(dirnames)
        for d in names:
            yield Path(dirpath, d), True
        descend = max_depth is None or len(Path(dirpath).parts) - base_depth + 1 < max_depth
        dirnames[:] = [
            d for d in names
            if descend
            and d not in _WALK_SKIP_DIRS
            and not _is_linked_dir(os.path.join(dirpath, d))
        ]
        for name in sorted(filenames):
            yield Path(dirpath, name), False


#: A query that reads like a file name: one token of letters, digits and
#: ``-._`` with at least one of those separators ("backup-benefits",
#: "report_v2", "notes.md"). Live, file_search("backup-benefits") searched
#: the text of *.py files and answered "No matches" over docs/backup-benefits.md.
_FILE_NAME_LIKE = re.compile(r"^[\w\u0600-\u06FF][\w\u0600-\u06FF.\-]*[\w\u0600-\u06FF]$")


def _named_like(root: Path, pattern: str, cap: int) -> list[str]:
    """Files under *root* (any extension) whose name holds *pattern*, when
    *pattern* reads like a file name; [] otherwise."""
    if not (_FILE_NAME_LIKE.match(pattern) and any(sep in pattern for sep in "-._")):
        return []
    needle = pattern.lower()
    found: list[str] = []
    for seen, file_path in enumerate(_search_candidates(root, _Glob("*", anywhere=True))):
        if seen >= _SEARCH_MAX_FILES or len(found) >= cap:
            break
        if needle in file_path.name.lower():
            found.append(str(file_path))
    return found


def _search_candidates(root: Path, matcher: _Glob) -> Iterator[Path]:
    """The files under *root* a search reads, in a stable order.

    The project's own files when git knows the folder
    (``workspace.project_files``): a repository's ignored trees are not part
    of the project -- on the live install a 4.7 GB clone inside the workspace
    took a search 13.9 s and returned its matches. A folder git cannot
    answer for (none, or the folder itself is ignored and was asked for by
    name) is walked. Skipped folders are skipped either way.
    """
    from kazma_core.workspace import project_files

    listed = project_files.git_project_files(root)
    if listed is None:
        for entry, is_dir in _walk(root):
            if not is_dir and matcher.matches(entry.relative_to(root).parts):
                yield entry
        return
    for entry in sorted(listed):
        try:
            parts = entry.relative_to(root).parts
        except ValueError:
            continue
        if any(part in _WALK_SKIP_DIRS for part in parts[:-1]) or not matcher.matches(parts):
            continue
        if entry.is_file():
            yield entry


def _searchable_text(path: Path, root: Path) -> str | None:
    """A file's text for searching, or None to skip it.

    Skipped: a link that leads out of *root*, files over the size cap,
    binary files (a NUL in the first 8 KB) -- a database or an image read as
    text only ever produced noise lines -- and Kazma's own stores and secret
    files (``.env``, ``restic.pass``): a search of the install folder printed
    their lines (audit 2026-11, FA-001).
    """
    from kazma_core.store_registry import is_kazma_store
    from kazma_core.workspace.real_paths import inside, is_linked

    try:
        if is_linked(path) and not inside(path, root):
            return None
        if is_kazma_store(path):
            return None
        if path.stat().st_size > _SEARCH_MAX_FILE_BYTES:
            return None
        data = path.read_bytes()
    except OSError as exc:
        logger.debug("[ToolRegistry] Failed to read %s in search: %s", path, exc)
        return None
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")




def _fallback_telegram_target() -> str:
    """``telegram:<id>`` for a send with no bound chat, else ``""``.

    The configured Telegram swarm chat, else the first allowed user. Once
    Spaces is enforced: the bound person's own address
    (``send_message.own_address``), never the owner's chat for someone else
    (the stage 3 review, M6). Blocking (settings reads): ``send_file`` runs
    it with ``to_thread``.
    """
    from kazma_core.spaces.scope import spaces_enforced

    if spaces_enforced():
        from kazma_core.tools.send_message import own_address

        return own_address()
    from kazma_core.config_store import get_config_store

    store = get_config_store()
    tg_id = store.get("connectors.telegram.swarm_chat_id")
    if not tg_id:
        allowed = store.get("connectors.telegram.allowed_users")
        # ConfigStore may return a string ("1804015016" or "123,456") or a
        # list -- normalize. The old code did allowed[0] on a string, taking
        # the FIRST CHARACTER ("1") -> chat_id 1 -> "chat not found" 400.
        if isinstance(allowed, str):
            allowed = [u.strip() for u in allowed.replace(",", " ").split() if u.strip()]
        elif not isinstance(allowed, list):
            allowed = []
        if allowed:
            tg_id = str(allowed[0])
    return f"telegram:{tg_id}" if tg_id else ""


def _request_path_access_sync(path: str, mode: str, scope: str, label: str) -> str:
    """``request_path_access``'s body: stores read and written, so it runs in a thread."""
    from kazma_core.safety.hitl import get_current_thread_id
    from kazma_core.workspace.path_grants import (
        grant_refusal,
        grant_session_path,
        list_durable_roots,
        set_durable_roots,
    )
    from kazma_core.workspace.path_policy import check_path_access

    if not path or not str(path).strip():
        raise RefusedBeforeEffect("Error: path is required.")
    # Outside the owner's own space no grant opens anything (the file tools
    # work in the space's own folder), and a durable one was written into the
    # owner's install-wide list (2026-12).
    from kazma_core.workspace.path_grants import machine_folders_refusal

    elsewhere = machine_folders_refusal()
    if elsewhere:
        raise RefusedBeforeEffect(f"Error: {elsewhere}. No folder grant is made here; tell the user.")
    # Kazma's own folders: no grant, and no card (asked before it too,
    # safety.call_preflight; live 2026-12-06).
    refused = grant_refusal(str(path), str(mode))
    if refused:
        raise RefusedBeforeEffect(f"Error: {refused}")
    mode_n = "write" if str(mode).lower() in ("write", "rw", "readwrite") else "read"
    scope_n = "durable" if str(scope).lower() in ("durable", "permanent", "always") else "session"
    # Resolved once, here, the way every file tool resolves it -- so the
    # folder granted is the folder the retried tool will ask about.
    try:
        path = str(resolve_tool_path(path))
    except OSError as exc:
        return f"Error: invalid path: {exc}"

    # Already allowed?
    existing = check_path_access(path, mode_n)
    if existing.via in ("store", "git", "install"):
        # No grant opens a Kazma store, nor a repository's .git folder to a
        # person other than the admin, nor Kazma's own install to a write;
        # granting one would change nothing.
        raise RefusedBeforeEffect(f"Error: {existing.reason}")
    if existing.allowed and existing.via != "absolute":
        return (
            f"Already allowed via {existing.via}: {existing.grant_path or existing.resolved} "
            f"(mode ≥ {mode_n}). Retry your file tool."
        )

    if scope_n == "durable":
        roots = [g.to_dict() for g in list_durable_roots()]
        resolved = path
        p = Path(resolved)
        root = resolved if p.is_dir() or not p.suffix else str(p.parent)
        # Upsert
        roots = [r for r in roots if r.get("path") != root]
        roots.append(
            {
                "path": root,
                "mode": mode_n,
                "label": label or Path(root).name,
            }
        )
        try:
            set_durable_roots(roots)
        except ValueError as exc:
            return f"Error: {exc}"
        return (
            f"Durable extra root granted: {root} (mode={mode_n}). "
            "Retry file_read / file_list / file_write as needed."
        )

    tid = get_current_thread_id()
    if not tid:
        raise RefusedBeforeEffect("Error: no active chat thread for a session grant. "
            "Use scope='durable' or open this from a chat turn.")
    try:
        grant = grant_session_path(
            tid,
            path,
            mode=mode_n,
            label=label,
            actor="hitl",
        )
    except ValueError as exc:
        return f"Error: {exc}"
    return (
        f"Session path grant active: {grant.path} (mode={grant.mode}, "
        f"id={grant.grant_id}). Retry the file tool now. "
        "Grant expires in ~1 hour or when the process clears safety keys."
    )


def register_filesystem_tools(registry: Any) -> None:
    """Register the filesystem tools onto *registry*."""

    @registry.register(
        description=(
            "Read a file from the local filesystem. Returns line-numbered text. "
            "Supports line range slicing via start_line/end_line or offset/limit."
        ),
        category="filesystem",
    )
    async def file_read(
        path: str,
        offset: int = 0,
        limit: int = 2000,
        start_line: int | None = None,
        end_line: int | None = None,
        encoding: str = "utf-8",
    ) -> str:
        from kazma_core.tools.file_read import file_read as _fr_tool

        if start_line is not None:
            offset = start_line
        if end_line is not None:
            start = start_line if start_line is not None else offset
            limit = max(1, end_line - start + 1)
        return await _fr_tool(path, offset=offset, limit=limit)
    @registry.register(
        description=(
            "Write content to a local file (full overwrite). Creates parent directories "
            "if needed. Prefer file_apply_patch for edits to files that already exist."
        ),
        category="filesystem",
    )
    async def file_write(path: str, content: str, encoding: str = "utf-8") -> str:
        from kazma_core.tools.file_write import file_write as _fw_tool
        return await _fw_tool(path, content)
    @registry.register(
        description=(
            "Surgically edit an existing workspace file. Prefer this over file_write "
            "for changes to files that already exist — send a unique old_string plus "
            "new_string (Aider-style), or a unified diff / Morph Begin Patch in "
            "patch=. HITL danger-tier like file_write."
        ),
        category="filesystem",
    )
    async def file_apply_patch(
        path: str,
        old_string: str = "",
        new_string: str = "",
        patch: str = "",
        replace_all: bool = False,
    ) -> str:
        from kazma_core.tools.file_apply_patch import file_apply_patch as _fp_tool

        return await _fp_tool(
            path,
            old_string=old_string,
            new_string=new_string,
            patch=patch,
            replace_all=replace_all,
        )
    @registry.register(
        description=(
            "Apply several surgical edits in one step (one HITL card). Each item "
            "is {path, old_string, new_string} or {path, patch}; a top-level path is "
            "the file of every patch that names none. Prefer this over "
            "N× file_apply_patch / file_write for a multi-file fix. Max 20 hunks. "
            "Failed hunks restore a workspace checkpoint. After a successful apply, "
            "runs nearby pytest files (verify=true, default) so you stop when tests pass."
        ),
        category="filesystem",
    )
    async def file_apply_patch_set(
        patches: list[PatchItem] | None = None,
        verify: bool = True,
        path: str = "",
    ) -> str:
        from kazma_core.tools.file_apply_patch import (
            file_apply_patch_set as _set_tool,
        )

        return await _set_tool(patches, verify=verify, path=path)
    @registry.register(
        description=(
            "Put files back as a checkpoint holds them (file_apply_patch_set answers "
            "checkpoint=<id>). All its files, or one with path, or one change of that "
            "file with hunk_index. Call it once without changes to be told the lines "
            "it would do, then again with exactly those lines in changes."
        ),
        category="filesystem",
    )
    async def file_restore(
        checkpoint_id: str, path: str = "", hunk_index: int = -1, changes: list[str] | None = None,
    ) -> str:
        from kazma_core.tools.file_restore import file_restore as _restore_tool

        return await _restore_tool(checkpoint_id, path=path, hunk_index=hunk_index, changes=changes)
    @registry.register(
        description=(
            "Append content to the end of a local file. Creates the file and parent "
            "directories if needed. Use this to build LARGE files in chunks — one "
            "file_write to create, then file_append for each subsequent section — "
            "instead of one giant write that can exceed the model's output limit."
        ),
        category="filesystem",
    )
    async def file_append(path: str, content: str, encoding: str = "utf-8") -> str:
        p, scope_err = await resolve_in_scope(path, "writes")
        if scope_err:
            raise RefusedBeforeEffect(scope_err)

        def _run() -> str:
            from kazma_core.tools.text_newlines import existing_newline, in_newline_style

            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                # Appended lines take the file's own line endings; text mode
                # wrote CRLF lines onto the end of an LF file on Windows.
                nl = existing_newline(p)
                if nl is None:
                    with open(p, "a", encoding=encoding) as f:
                        f.write(content)
                else:
                    with open(p, "a", encoding=encoding, newline="") as f:
                        f.write(in_newline_style(content, nl))
                try:
                    from kazma_core.code_index.indexer import notify_file_changed

                    notify_file_changed(p)
                except Exception:
                    pass
                return f"Appended {len(content)} chars to: {path}"
            except Exception as exc:
                return f"Error appending to {path}: {exc}"

        return await asyncio.to_thread(_run)
    @registry.register(
        description=(
            "Delete a file or directory. Directories are removed recursively. "
            "Restricted to the workspace. Danger-tier (requires HITL approval)."
        ),
        category="filesystem",
    )
    async def file_delete(path: str) -> str:
        import shutil as _shutil

        p, scope_err = await resolve_in_scope(path, "deletions")
        if scope_err:
            raise RefusedBeforeEffect(scope_err)
        # "." is the workspace root now that relative paths mean the
        # workspace; removing the root, or a folder that holds it, is never
        # one file operation, whatever an approval card says.
        from kazma_core.workspace.binding import resolve_active_root

        root = await asyncio.to_thread(resolve_active_root)
        if p == root or root.is_relative_to(p):
            raise RefusedBeforeEffect(f"Error: refusing to delete {path}: it is the workspace root"
                + ("" if p == root else " or a folder containing it")
                + ". Delete the files inside it instead.")
        if not p.exists():
            raise RefusedBeforeEffect(f"Error: Path not found: {path}")

        def _run() -> str:
            try:
                if p.is_dir():
                    _shutil.rmtree(p)
                else:
                    p.unlink()
                try:
                    from kazma_core.code_index.indexer import notify_file_changed

                    notify_file_changed(p, deleted=True)
                except Exception:
                    pass
                return f"Deleted: {path}"
            except Exception as exc:
                return f"Error deleting {path}: {exc}"

        return await asyncio.to_thread(_run)
    @registry.register(
        description="List files and directories at a path. Returns names sorted alphabetically.",
        category="filesystem",
    )
    async def file_list(path: str = ".", pattern: str = "*") -> str:
        # Workspace scoping — block listing outside workspace (fail-closed)
        p, scope_err = await resolve_in_scope(path, "listings")
        if scope_err:
            return scope_err
        if not p.exists():
            return f"Error: Path not found: {path}"
        if not p.is_dir():
            return f"Error: Not a directory: {path}"
        try:
            glob = _Glob(pattern, anywhere=False)
        except ValueError as exc:
            return f"Error: {exc}"

        def _run() -> str:
            # A pattern that reaches into subfolders lists paths relative to
            # *path*: bare names from different folders were ambiguous.
            nested = glob.recursive or glob.depth > 1
            entries: list[str] = []
            more = 0
            for entry, _is_dir in _walk(p, max_depth=None if glob.recursive else glob.depth):
                rel = entry.relative_to(p).parts
                if not glob.matches(rel):
                    continue
                if len(entries) >= _LIST_MAX_ENTRIES:
                    more += 1
                    continue
                entries.append("/".join(rel) if nested else entry.name)
            if not entries:
                return f"No files matching '{pattern}' in {path}"
            if not nested:
                entries.sort()
            if more:
                entries.append(f"... ({more} more; narrow the pattern)")
            return "\n".join(entries)

        return await asyncio.to_thread(_run)
    @registry.register(
        description=(
            "Request permission to read or write a path OUTSIDE the active "
            "workspace. Requires human approval (HITL). On approve, grants "
            "session access to that folder (or parent of a file) so "
            "file_read/file_list/file_search (and write tools if mode=write) "
            "can use it. Prefer durable Extra folders in Settings for "
            "permanent access. Args: path (required), mode='read'|'write', "
            "scope='session' (default) or 'durable' (adds to Settings "
            "extra roots — write mode needs write grant)."
        ),
        category="filesystem",
    )
    async def request_path_access(
        path: str,
        mode: str = "read",
        scope: str = "session",
        label: str = "",
    ) -> str:
        """HITL-gated path grant for external folders/files."""
        # Settings and grant stores, read and written: in a worker thread (it
        # ran on the event loop until 2026-10-02). The thread carries the
        # turn's context, so the chat's thread id reaches the session grant.
        return await asyncio.to_thread(_request_path_access_sync, path, mode, scope, label)
    @registry.register(
        description=(
            "Search for text inside files using regex. Returns matching lines with file paths and line numbers."
        ),
        category="filesystem",
    )
    async def file_search(
        pattern: str,
        path: str = ".",
        glob: str = "*.py",
        limit: int = 20,
    ) -> str:
        # Topic-shift / audit quarantine: block broad documents/ gold corpus
        try:
            from kazma_core.agent.turn_input import filter_file_search_path

            qerr = filter_file_search_path(path)
            if qerr:
                return qerr
        except Exception:
            pass

        # Workspace scoping FIRST — block searches outside workspace
        # (fail-closed), and never answer "not found" about a path the
        # tool may not look at.
        root, scope_err = await resolve_in_scope(path, "searches")
        if scope_err:
            return scope_err
        if not root.exists():
            return f"Error: Path not found: {path}"
        try:
            regex = re.compile(pattern)
        except re.error as exc:
            return (
                f"Error: {pattern!r} is not a valid regular expression ({exc}). "
                "Escape special characters (\\( \\[ \\. \\*) to search for them literally."
            )
        try:
            matcher = _Glob(glob, anywhere=True)
        except ValueError as exc:
            return f"Error: {exc}"
        cap = max(1, min(int(limit or 20), 500))

        def _run() -> str:
            # A file-name-like query is matched as a name first, whatever
            # the glob (the default *.py hid every other file).
            named = _named_like(root, pattern, cap) if root.is_dir() else []
            text = _search_text()
            if not named:
                return text
            head = f"Files named like '{pattern}':\n" + "\n".join(named)
            return head if text.startswith("No matches") else head + "\n\nLines that contain it:\n" + text

        def _search_text() -> str:
            # Lines from a file Kazma saved from the web are the page's text:
            # the answer holding one is fenced (safety.outside_text_fetch).
            from kazma_core.tools.research_files import text_saved_from_web

            results: list[str] = []
            from_web = False

            def _answer() -> str:
                out = "\n".join(results)
                if not from_web:
                    return out
                from kazma_core.safety.prompt_fence import fence_untrusted

                return fence_untrusted(out, source="file_search:saved_web_extract")

            searched = 0
            if root.is_file():
                candidates: Iterator[Path] = iter([root])
                base = root.parent
            else:
                candidates = _search_candidates(root, matcher)
                base = root
            for file_path in candidates:
                if searched >= _SEARCH_MAX_FILES:
                    results.append(
                        f"... (search stopped after scanning {_SEARCH_MAX_FILES} files; "
                        f"narrow the path or glob to find more matches)"
                    )
                    break
                searched += 1
                text = _searchable_text(file_path, base)
                if text is None:
                    continue
                web_file = text_saved_from_web(text)
                for i, line in enumerate(text.splitlines(), 1):
                    if regex.search(line):
                        results.append(f"{file_path}:{i}: {line.strip()}")
                        from_web = from_web or web_file
                        if len(results) >= cap:
                            return _answer()
            if results:
                return _answer()
            if not searched:
                # Not the same answer as a miss: the glob selected nothing,
                # so the text was never looked for.
                return (
                    f"No matches for '{pattern}': no file under {root} matches "
                    f"glob '{glob}'. Widen the glob (e.g. '*' or '**/*.js')."
                )
            return f"No matches for '{pattern}' in {path}/{glob} ({searched} files searched)"

        # The walk, stat and reads must not run on the asyncio selector
        # loop — a large tree freezes SSE/WS/health for tens of seconds.
        # codebase_search already offloads; keep the two siblings aligned.
        return await asyncio.to_thread(_run)
    @registry.register(
        description=(
            "Search the workspace codebase by symbol name and/or text. "
            "Uses a tree-sitter/regex definition index plus live ripgrep. "
            "Prefer this over file_search when looking for a function, class, "
            "or identifier. mode: auto | symbol | text."
        ),
        category="filesystem",
    )
    async def codebase_search(
        query: str,
        mode: str = "auto",
        glob: str = "",
        limit: int = 20,
    ) -> str:
        from kazma_core.code_index.search import format_search, search_codebase

        def _run() -> str:
            return format_search(
                search_codebase(query, mode=mode, glob=glob, limit=int(limit or 20))
            )

        return await asyncio.to_thread(_run)
    @registry.register(
        description=(
            "Codebase index health: files/symbols indexed, whether ripgrep and "
            "tree-sitter are available. Read-only."
        ),
        category="filesystem",
    )
    async def codebase_status() -> str:
        import json

        from kazma_core.code_index.indexer import ensure_index, status

        def _run() -> str:
            ensure_index()
            return json.dumps(status(), ensure_ascii=False)

        return await asyncio.to_thread(_run)
    @registry.register(
        description=(
            "Send a file from the workspace to the user's chat (Telegram/Discord/Slack), "
            "or show it in the web chat. "
            "Use this when the user asks for a file, document, PDF, or download. "
            "The file is delivered as an attachment alongside the text caption; in "
            "the web chat the result gives a line to put in your answer, which "
            "shows the file there. "
            "After calling send_file, ALWAYS output a clear confirmation message "
            "in your final text response in the active chat session."
        ),
        category="filesystem",
    )
    async def send_file(
        file_path: str,
        caption: str = "",
    ) -> str:
        # Workspace scoping FIRST — block sends outside workspace
        # (fail-closed); "not found" about an out-of-scope path told the
        # model which files exist there.
        p, scope_err = await resolve_in_scope(file_path, "file sends")
        if scope_err:
            raise RefusedBeforeEffect(scope_err)
        if not p.exists():
            raise RefusedBeforeEffect(f"Error: file not found: {file_path}")
        if not p.is_file():
            raise RefusedBeforeEffect(f"Error: not a file: {file_path}")
        if p.stat().st_size > 50 * 1024 * 1024:
            raise RefusedBeforeEffect(f"Error: file too large ({p.stat().st_size // 1024 // 1024} MB; max 50 MB)")

        # A web conversation gets the file in the chat itself. Its delivery
        # target is the operator's Telegram (where reminders booked there
        # ring), and a file asked for on the web went there while the answer
        # said "sent to this chat" (2026-09-28).
        from kazma_core.tools.send_message import get_current_platform

        if get_current_platform() == "web":
            from kazma_core.chat_files import share_file, web_chat_thread

            thread = web_chat_thread()
            if not thread:
                raise RefusedBeforeEffect("Error: this web chat has no conversation to share the file into.")
            try:
                shared = await asyncio.to_thread(share_file, p, thread_id=thread)
            except ValueError as exc:
                # Refused before the copy (no chat, too large, the space's
                # disk limit -- share_file's ValueError): nothing was shared.
                raise RefusedBeforeEffect(f"Error sharing file: {exc}") from exc
            except OSError as exc:
                return f"Error sharing file: {exc}"
            return (
                f"File shared in this chat: {shared.name} ({max(1, shared.size // 1024)} KB). "
                "The user sees it only where your answer shows it: include this "
                f"line exactly as it is: {shared.markdown()}"
            )

        # Resolve the target chat from the gateway ContextVar (set by the
        # agent handler on every turn from the inbound message's sender).
        from kazma_core.tools.send_message import SendResult, get_current_delivery_target, send_failed, send_file_message

        target_id = get_current_delivery_target()
        backend = "telegram"
        if target_id:
            # Respect the session's platform: the gateway binds
            # delivery_target per platform (discord:/slack:/telegram:), so
            # route to that backend. Previously ANY non-telegram target
            # was discarded and rerouted to the configured Telegram chat,
            # delivering files to the wrong platform's users.
            backend = str(target_id).split(":", 1)[0].strip().lower() or "telegram"
        else:
            # No bound target (e.g. cron/CLI context) — fall back to the
            # configured Telegram swarm chat / first allowed user. Settings
            # reads are database round trips: off the loop.
            try:
                target_id = await asyncio.to_thread(_fallback_telegram_target)
            except Exception as exc:
                # DEBUG until 2026-10-02, which hid an UnboundLocalError here
                # for two days: every send_file without a bound chat failed.
                logger.warning("[ToolRegistry] Telegram chat target fallback failed: %s", exc)

        if not target_id:
            return f"File saved in workspace at {p}. (No active Telegram/chat channel configured)"

        try:
            answer = await send_file_message(
                target_id=target_id,
                text=caption or f"📎 {p.name}",
                file_path=str(p),
                backend=backend,
            )
            result = SendResult.from_backend(answer, target_id, caption or p.name)
            if send_failed(result):
                if SendResult(result).unconfirmed:
                    return effect_unknown(str(result))
                # "File sent: ... -> Error: ..." until 2026-10-02: the model
                # told the user a file went out that never did.
                return effect_unknown(f"Error: {p.name} was not sent: {result}")
            size = (await asyncio.to_thread(p.stat)).st_size
            return f"File sent: {p.name} ({size // 1024} KB) → {result}"
        except Exception as exc:
            logger.warning("[ToolRegistry] send_file failed: %s", exc)
            return f"Error sending file: {exc}"
