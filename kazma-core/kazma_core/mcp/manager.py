"""AsyncMCPManager — Pure-async MCP server lifecycle and tool bridge.

Manages multiple MCP server connections using ``asyncio.create_subprocess_exec``
for stdio transport and ``httpx.AsyncClient`` for SSE.  Provides a unified
interface to discover tools (``get_all_tool_schemas``) and execute them
(``execute_mcp_tool``).

UnifiedToolExecutor wraps a LocalToolRegistry + AsyncMCPManager into a single
``execute(name, args)`` interface that the LangGraph tool_worker node calls.

Architecture
════════════

    Supervisor (LLM)
         │
         ▼
    UnifiedToolExecutor.execute(name, args)
         │
         ├── name in local?  → LocalToolRegistry.execute()
         │
         └── name in mcp?    → AsyncMCPManager.execute_mcp_tool(server, name, args)
                                    │
                                    ├── stdio: asyncio subprocess JSON-RPC
                                    └── sse:   httpx POST /jsonrpc

Config format (from kazma.yaml ``mcp.servers``):
    servers:
      - name: "filesystem"
        transport: "stdio"
        command: ["npx", "-y", "@modelcontextprotocol/server-filesystem", "${KAZMA_ACTIVE_WORKSPACE}"]
      - name: "web-search"
        transport: "sse"
        url: "http://localhost:8080/sse"
"""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import logging
import os
import re
import subprocess
import sys
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from kazma_core.chaos import InjectionTarget, chaos_injection
from kazma_core.errors import redact_secrets
from kazma_core.http_tls import shared_ssl_context
from kazma_core.mcp.child_env import MCP_CHILD_ENV_ALLOWLIST, mcp_child_env
from kazma_core.mcp.secrets import MCPSecretUnavailable, redacted_argv, redacted_url, resolve, secret_values

__all__ = [
    "AsyncMCPManager",
    "MCPBridgeError",
    "MCPServerHandle",
    "UnifiedToolExecutor",
    "classify_mcp_tool",
    "mcp_scope_guard_enabled",
    "get_active_mcp_manager",
    "set_active_mcp_manager",
]

logger = logging.getLogger(__name__)

#: How long a stdio MCP server may take to exit after ``terminate()`` before
#: it is killed.
#:
#: Was 5.0s, and it was paid in full on every single app shutdown. The shipped
#: ``filesystem`` server runs under ``npx``, and terminating the npx shim does
#: not reliably reach the node child, so the wait always ran out and the
#: ``kill()`` below did the actual work. Measured: 5.03s of a 15.05s teardown
#: on the reference install.
#:
#: That matters because teardown runs once per test that builds an app. A
#: per-lifespan tax is what pushed ``test_documents_api_phase8.py`` past its
#: 180s file cap and got it reported as a hang for twelve consecutive CI runs.
#:
#: A stdio MCP server has no durable state to flush on the way out — the
#: protocol is request/response over pipes and anything in flight is already
#: lost the moment we stop reading. So this is politeness, not safety, and two
#: seconds of politeness is enough. The ``kill()`` path is unchanged and still
#: guarantees the process goes away.
_TERMINATE_GRACE_SECONDS = 2.0

_active_mcp_manager: AsyncMCPManager | None = None


def get_active_mcp_manager() -> AsyncMCPManager | None:
    """Process-wide manager set by :class:`UnifiedToolExecutor`."""
    return _active_mcp_manager


def set_active_mcp_manager(manager: AsyncMCPManager | None) -> None:
    global _active_mcp_manager
    _active_mcp_manager = manager

# ══════════════════════════════════════════════════════════════════════════
# MCP tool classification — danger-tier detection by name pattern
# ══════════════════════════════════════════════════════════════════════════

# Keywords that indicate an MCP tool is danger-tier (requires HITL approval).
# MCP tool names are runtime-discovered and cannot be in a static set like
# local tools, so we classify by name pattern instead.
_DANGER_KEYWORDS = (
    "write", "delete", "remove", "exec", "run", "shell", "bash",
    "command", "kill", "terminate", "install", "deploy", "upload",
    "download", "fetch", "request", "post", "put", "patch",
    "replace", "rename", "create", "update", "modify", "alter",
    "truncate", "drop", "grant", "revoke", "clear", "purge",
    "wipe", "overwrite", "reset",
    # Secret-exfil patterns (must not be treated as safe "get_*")
    "secret", "password", "passwd", "credential", "token", "apikey",
    "api_key", "private_key", "privatekey", "auth", "vault",
)

# Keywords that indicate a safe read-only tool (never requires approval).
_SAFE_KEYWORDS = (
    "read", "list", "search", "get", "info", "status", "check",
    "describe", "query", "count", "exists", "help", "tree",
    "directory_tree", "file_tree", "find", "show", "cat", "view",
)

# Even with a "safe" verb, these substrings force danger (audit H6)
_SENSITIVE_READ_KEYWORDS = (
    "secret", "password", "passwd", "credential", "token", "apikey",
    "api_key", "private", "vault", "auth", "cookie", "session_key",
)

# Canonical mutator vocabulary (audit fix — MED-HIGH): mirrored from
# ``kazma_core.safety.side_effects._MUTATOR_TOKENS`` so MCP classification and
# the commitment side-effect registry agree on what a mutator looks like.
# Missing verbs here let safe-token blends like ``mcp__kv__query_set``
# classify SAFE despite being mutators. Live-imported when available; this
# mirror is the import-degradation fallback.
_MUTATOR_TOKENS_FALLBACK = frozenset({
    "write", "save", "delete", "remove", "drop", "exec", "run", "spawn",
    "send", "schedule", "cancel", "config", "install", "deploy", "update",
    "create", "merge", "push", "pull", "commit", "set", "put", "post",
    "apply", "grant", "revoke", "reset", "clear", "wipe", "override",
})


def _mutator_tokens() -> frozenset[str]:
    """Return the canonical mutator vocabulary (lazy import — no cycle)."""
    try:
        from kazma_core.safety.side_effects import _MUTATOR_TOKENS

        return _MUTATOR_TOKENS
    except Exception:
        return _MUTATOR_TOKENS_FALLBACK


def _mcp_raw_tool_name(tool_name: str) -> str:
    """Strip ``mcp__{server}__`` namespace so classification ignores server slugs.

    Namespaced names like ``mcp__get_status_svc__frobnicate`` used to match
    safe keywords in the *server* segment (``get``, ``status``) and skip
    HITL in non-prod. Always classify the raw tool leaf only.
    """
    name = (tool_name or "").strip()
    if name.lower().startswith("mcp__"):
        parts = name.split("__", 2)
        if len(parts) == 3 and parts[2]:
            return parts[2]
    return name


_CREDENTIAL_TOKENS = frozenset({
    "env", "ssh", "secret", "token", "password", "credential", "credentials",
})
_KEY_PARTNERS = frozenset({"ssh", "api", "private", "secret", "access", "auth"})


def mcp_leaf_is_credential_shaped(tool_name: str) -> bool:
    """True when the tool leaf looks like a credential read.

    ``trust: trusted`` may skip approval for ordinary reads such as
    ``list_directory``. It may not skip ``read_env`` or ``get_ssh_key``.
    The operator allowlist is still an explicit yes for either.
    """
    leaf = _mcp_raw_tool_name(tool_name).lower().replace("-", "_")
    tokens = {part for part in leaf.split("_") if part}
    if tokens & _CREDENTIAL_TOKENS:
        return True
    return "key" in tokens and bool(tokens & _KEY_PARTNERS)


def mcp_safe_allowlisted(tool_name: str) -> bool:
    """True when the operator named this tool in ``KAZMA_MCP_SAFE_ALLOWLIST``.

    The match is the full name the model calls (``mcp__server__read_env``) or
    the leaf after the server segment (``read_env``). A safe-looking verb is
    not an entry. ``KAZMA_PRODUCTION`` is not an entry. An empty variable
    allowlists nothing.
    """
    raw = (os.environ.get("KAZMA_MCP_SAFE_ALLOWLIST") or "").strip()
    if not raw:
        return False
    allow = {part.strip().lower() for part in raw.split(",") if part.strip()}
    name = (tool_name or "").strip().lower()
    if not name:
        return False
    if name in allow:
        return True
    leaf = _mcp_raw_tool_name(tool_name).strip().lower()
    return bool(leaf) and leaf in allow


def mcp_safe_allowlist_names_a_tool() -> bool:
    """True when ``KAZMA_MCP_SAFE_ALLOWLIST`` has any non-empty entry.

    An empty variable, or a list of only blank tokens (``","``, ``" , "``),
    names nothing. Membership of one tool is :func:`mcp_safe_allowlisted`.
    """
    raw = (os.environ.get("KAZMA_MCP_SAFE_ALLOWLIST") or "").strip()
    return any(part.strip() for part in raw.split(","))


# Argument names that hold a path, compared lower-case with "_" and "-"
# removed, at any supported depth: the old fixed list (path, paths, directory,
# filePath, source, destination, src, dst, target, folder), its spellings
# across MCP servers (``file_path``, ``repo_path``, ``uri``, ``cwd``,
# ``root``...), and any name ending in one of the suffixes. The fixed list let
# ``file_path``/``repo_path``/``uri``/``file``/``filename``/``dir``/``root``
# and ``cwd`` pass unchecked, and this gate is the only filesystem
# containment for MCP tools (audit 2026-10-26 AUD-059).
_PATH_KEY_NAMES = frozenset({
    "path", "paths", "directory", "directories", "dir", "dirs", "folder", "folders",
    "file", "files", "filename", "filenames", "filepath", "filepaths",
    "source", "sources", "destination", "dest", "src", "dst", "target",
    "root", "roots", "cwd", "workdir", "workingdirectory", "uri", "uris",
    "location", "repo", "repository",
})
_PATH_KEY_SUFFIXES = ("path", "paths", "dir", "directory", "folder", "file", "filename",
                      "uri", "root")
# Any other string argument is checked when its WHOLE value is shaped like a
# path that can leave the workspace: absolute (a drive, a UNC share, "/a/..."
# with at least one inner slash, so "/help" in a message is not a path), the
# home folder, a parent-folder climb, or a file: URI.
_PATH_SHAPED = re.compile(
    r"^(?:[A-Za-z]:[\\/]|\\\\[^\\\s]|/[^/\s]+/|~[\\/]|\.\.(?:[\\/]|$)|file:)",
    re.IGNORECASE,
)
_URL_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
# How far the path check reads an MCP call's arguments. Past either limit
# the call is refused, not passed unread (the arguments go to the server
# whole). Wide enough for real payloads: a Notion page's nested blocks run
# about ten levels deep, a batch of rows thousands of strings; reading
# 20,000 strings against one pattern takes milliseconds.
_MAX_ARG_DEPTH = 32
_MAX_ARG_STRINGS = 20_000


def _is_path_key(key: Any) -> bool:
    norm = re.sub(r"[_\-\s]", "", str(key or "")).lower()
    return bool(norm) and (norm in _PATH_KEY_NAMES or norm.endswith(_PATH_KEY_SUFFIXES))


def _path_value(value: str) -> str | None:
    """The filesystem path *value* names, or None (a web URL is not one)."""
    text = value.strip()
    if not text:
        return None
    if text.lower().startswith("file:"):
        return _resource_path_from_uri(text)
    if _URL_SCHEME.match(text):
        return None
    return text


def _path_arguments(arguments: Any) -> tuple[list[str], bool]:
    """Return paths named by bounded MCP arguments and whether traversal completed.

    A value under a path-named key is a path (a relative one resolves inside
    the workspace); any other single-line string is one only when it is
    path-shaped (:data:`_PATH_SHAPED`), so prose and queries are not judged.
    Callers must refuse an incomplete traversal because the original argument
    object, including anything beyond these denial-of-service limits, is sent
    to the MCP server unchanged.
    """
    found: list[str] = []
    seen = 0
    complete = True

    def visit(value: Any, path_key: bool, depth: int) -> None:
        nonlocal complete, seen
        if not complete:
            return
        if depth > _MAX_ARG_DEPTH:
            complete = False
            return
        if isinstance(value, dict):
            for key, item in value.items():
                visit(item, path_key or _is_path_key(key), depth + 1)
            return
        if isinstance(value, (list, tuple)):
            for item in value:
                visit(item, path_key, depth + 1)
            return
        if isinstance(value, bool):
            return
        if isinstance(value, int) and path_key:
            value = str(value)
        if not isinstance(value, str):
            return
        seen += 1
        if seen > _MAX_ARG_STRINGS:
            complete = False
            return
        if not path_key and ("\n" in value or not _PATH_SHAPED.match(value.strip())):
            return
        named = _path_value(value)
        if named:
            found.append(named)

    visit(arguments if isinstance(arguments, dict) else {}, False, 0)
    return found, complete


# Filesystem verbs that are writes but not always in `_MUTATOR_TOKENS`
# (append/patch/edit/unix short names). Unioned with the side_effects SoT.
_FS_WRITE_EXTRA = frozenset({
    "edit", "move", "rename", "mkdir", "rm", "rmdir", "touch", "copy", "cp",
    "append", "patch",
})


def _write_keywords() -> frozenset[str]:
    """Path-access write vocabulary — mutator SoT plus filesystem extras."""
    return frozenset(_mutator_tokens()) | _FS_WRITE_EXTRA


def _mcp_path_mode(raw_tool_name: str) -> str:
    """Return ``write`` or ``read`` for MCP path-grant checks (M-14)."""
    name_lower = (raw_tool_name or "").lower()
    tokens = set(re.split(r"[^a-z0-9]+", name_lower)) - {""}
    write_vocab = _write_keywords()
    if tokens & write_vocab:
        return "write"
    if any(kw in name_lower for kw in ("rm", "cp", "mkdir", "rmdir")):
        return "write"
    return "read"


def _resource_path_from_uri(uri: str) -> str | None:
    """Return a filesystem path for file: / path-shaped resource URIs."""
    u = (uri or "").strip()
    if not u:
        return None
    if u.lower().startswith("file:"):
        try:
            from urllib.parse import unquote, urlparse

            parsed = urlparse(u)
            path = unquote(parsed.path or "")
            if parsed.netloc and parsed.netloc not in (".", "localhost"):
                # file://host/path — keep host as Windows drive if one letter
                if len(parsed.netloc) == 1:
                    path = f"{parsed.netloc}:{path}"
            return path or None
        except Exception:
            return u[5:].lstrip("/") or None
    if u.startswith("/") or (len(u) > 2 and u[1] == ":"):
        return u
    return None


def _gate_mcp_path_access(
    raw_tool_name: str, arguments: dict[str, Any]
) -> dict[str, Any] | None:
    """Gate MCP calls that carry path-like arguments through check_path_access.

    Returns a denial dict (with ``is_error=True``) if any path is outside the
    workspace and no grant covers it, or ``None`` to allow the call. This closes
    the hole where MCP ``filesystem`` tools bypassed the path-grant system
    entirely (their own allowlist was the only gate).
    """
    # Every path the arguments name, by key or by shape, within the bounded
    # traversal (AUD-059). The original arguments are forwarded unchanged, so
    # an incomplete inspection must never be treated as an empty/complete one.
    paths, complete = _path_arguments(arguments)
    if not complete:
        logger.warning(
            "[MCP] Path inspection limit exceeded for '%s'; denying call",
            raw_tool_name,
        )
        return {
            "content": (
                "Access denied: MCP path inspection could not examine every "
                "argument; call blocked (fail-closed)."
            ),
            "is_error": True,
            "outcome": "hard",
        }
    if not paths:
        return None  # no path args → not a filesystem op

    mode = _mcp_path_mode(raw_tool_name)

    try:
        from kazma_core.safety.hitl import get_current_thread_id
        from kazma_core.workspace.path_policy import check_path_access
    except ImportError:
        # Fail-closed: this gate is the ONLY filesystem-containment check for
        # MCP tools. If the path-policy module cannot be imported (broken/partial
        # install, import cycle), deny rather than allow out-of-workspace access —
        # matches the fail-closed posture of tool_registry / vision_analyze /
        # ShellTool, which all deny when the workspace module is unavailable.
        return {
            "content": (
                "Access denied: workspace safety module unavailable — "
                "MCP path access blocked (fail-closed)."
            ),
            "is_error": True,
            "outcome": "hard",
        }

    thread_id = get_current_thread_id() or ""
    for p in paths:
        result = check_path_access(p, mode, thread_id=thread_id)
        if not result.allowed:
            logger.warning(
                "[MCP] Path access denied for '%s': %s (%s)",
                raw_tool_name, p, result.reason,
            )
            return {
                "content": (
                    f"Access denied: '{p}' is outside the workspace and no "
                    f"grant covers it ({result.reason})."
                ),
                "is_error": True,
                "outcome": "hard",
            }
    return None


def classify_mcp_tool(tool_name: str) -> str:
    """Classify an MCP tool by name pattern.

    Returns:
        "danger" — tool name contains a danger keyword (write/exec/delete/etc.)
        "safe"   — tool name contains only safe keywords (read/list/get/etc.)
        "unknown" — neither pattern matches (treat as danger by default for safety)

    Classification uses the **raw** tool name (after stripping
    ``mcp__server__`` prefix) so server slugs cannot bleach unknown tools.
    """
    name_lower = _mcp_raw_tool_name(tool_name).lower()
    tokens = set(re.split(r"[^a-z0-9]+", name_lower))
    # Danger wins on ANY danger keyword, sensitive-read token, or canonical
    # mutator token (audit fix): a mutator verb blended with a safe noun
    # (``query_set``, ``kv_save``) must not bleach to safe. Mutators match
    # whole tokens; keyword scans stay substring-based as before.
    has_danger = (
        any(kw in name_lower for kw in _DANGER_KEYWORDS)
        or any(kw in name_lower for kw in _SENSITIVE_READ_KEYWORDS)
        or bool(tokens & set(_mutator_tokens()))
    )
    if has_danger:
        return "danger"
    # Safe verbs need whole token matches.  A substring match would classify
    # arbitrary names such as ``frobnicate`` (contains ``cat``) as safe and
    # bypass the default-unknown HITL gate.
    has_safe = any(kw in tokens for kw in _SAFE_KEYWORDS)
    if has_safe:
        return "safe"
    return "unknown"


# ══════════════════════════════════════════════════════════════════════════
# JSON-RPC helpers
# ══════════════════════════════════════════════════════════════════════════

_counter = itertools.count(1)


def _jsonrpc_request(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "id": next(_counter), "method": method}
    if params is not None:
        msg["params"] = params
    return msg


def _jsonrpc_parse(text: str) -> dict[str, Any]:
    data = json.loads(text)
    if "error" in data:
        raise MCPBridgeError(data["error"].get("message", str(data["error"])))
    return data.get("result", {})


def mcp_scope_guard_enabled() -> bool:
    """Live check of ``KAZMA_MCP_SCOPE_GUARD`` (default on).

    On: a task scoped to another workspace never reaches an MCP server bound
    to the active one (a scoped clone or a refusal). The security report
    reads the same answer.
    """
    raw = os.environ.get("KAZMA_MCP_SCOPE_GUARD", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


# ══════════════════════════════════════════════════════════════════════════
# Errors
# ══════════════════════════════════════════════════════════════════════════


def _needs_workspace_pin(cfg: dict[str, Any]) -> bool:
    """A workspace-bound server config no caller has pinned to a folder yet
    (``apply_workspace_to_server_config`` marks what it pins)."""
    from kazma_core.workspace.mcp_rebind import is_workspace_bound_server

    return "_resolved_workspace" not in cfg and is_workspace_bound_server(cfg)


class MCPBridgeError(Exception):
    """Raised when an MCP server returns a JSON-RPC error or transport fails."""


# ══════════════════════════════════════════════════════════════════════════
# Server descriptor
# ══════════════════════════════════════════════════════════════════════════


@dataclass
class MCPServerHandle:
    """Internal handle for a connected MCP server."""

    name: str
    transport: str  # "stdio" | "sse" | "streamable_http"
    # stdio
    process: asyncio.subprocess.Process | None = None
    command: list[str] = field(default_factory=list)
    # sse / streamable_http
    http: httpx.AsyncClient | None = None
    url: str = ""
    # streamable_http only — session id returned by the server, sent back on
    # subsequent requests via the ``Mcp-Session-Id`` header.
    session_id: str = ""
    # shared
    tools: list[dict[str, Any]] = field(default_factory=list)
    resources: list[dict[str, Any]] = field(default_factory=list)
    prompts: list[dict[str, Any]] = field(default_factory=list)
    connected: bool = False
    read_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    timeout: float = 60.0
    # trust level: "trusted" (no HITL), "approval_required" (HITL for danger tools)
    trust: str = "approval_required"
    # Verified only after a successful workspace-bound handshake.
    workspace_root: Path | None = None
    in_flight: int = 0


# ══════════════════════════════════════════════════════════════════════════
# Windows selector-loop stdio adapter
# ══════════════════════════════════════════════════════════════════════════


class _SyncWriterAdapter:
    """Expose the ``write``/``drain`` pair the bridge uses on a blocking pipe."""

    def __init__(self, stream: Any, limit: int = 16 * 1024 * 1024) -> None:
        self._stream = stream
        self._limit = limit
        self._pending: list[bytes] = []

    def write(self, data: bytes) -> None:
        if len(data) + sum(map(len, self._pending)) > self._limit:
            raise ValueError("MCP stdio write exceeds its byte budget")
        self._pending.append(data)

    async def drain(self) -> None:
        pending, self._pending = self._pending, []

        def flush():
            for data in pending:
                self._stream.write(data)
            self._stream.flush()

        await asyncio.to_thread(flush)


class _SyncReaderAdapter:
    """Async ``readline``/``read`` over a blocking pipe via executor threads."""

    def __init__(self, stream: Any, limit: int = 16 * 1024 * 1024) -> None:
        self._stream = stream
        self._limit = limit

    # _drain_stderr probes for read1 (BufferedReader) — delegate synchronously.
    def read1(self, n: int) -> bytes:
        if hasattr(self._stream, "read1"):
            return self._stream.read1(n)
        return self._stream.read(n)

    async def readline(self) -> bytes:
        line = await asyncio.to_thread(self._stream.readline, self._limit + 1)
        if len(line) > self._limit:
            raise ValueError("MCP stdio line exceeds its byte budget")
        return line

    async def read(self, n: int = -1) -> bytes:
        if n < 0 or n > self._limit:
            raise ValueError("MCP stdio read exceeds its byte budget")
        return await asyncio.to_thread(self._stream.read, n)


class _SyncProcessAdapter:
    """Adapt a blocking ``subprocess.Popen`` to the async stdio interface.

    Kazma forces ``WindowsSelectorEventLoopPolicy`` (psycopg compat), and a
    SelectorEventLoop cannot host asyncio subprocesses on Windows —
    ``asyncio.create_subprocess_exec`` raises ``NotImplementedError``. This
    adapter runs the same JSON-RPC-over-pipes protocol on blocking pipes via
    executor threads, the transport shape ``MCPClient`` already uses, so the
    stdio path works on every event-loop policy.
    """

    def __init__(self, proc: subprocess.Popen[bytes], tree: Any = None, limit: int = 16 * 1024 * 1024) -> None:
        self._proc = proc
        self._tree = tree
        self.stdin = _SyncWriterAdapter(proc.stdin, limit)
        self.stdout = _SyncReaderAdapter(proc.stdout, limit)
        self.stderr = _SyncReaderAdapter(proc.stderr, limit)

    @property
    def pid(self) -> int:
        return self._proc.pid

    @property
    def returncode(self) -> int | None:
        return self._tree.returncode() if self._tree is not None else self._proc.poll()

    def terminate(self) -> None:
        if self._tree is not None:
            self._tree.close()
        else:
            self._proc.terminate()

    def kill(self) -> None:
        if self._tree is not None:
            self._tree.close()
        else:
            self._proc.kill()

    async def wait(self) -> int:
        if self._tree is not None:
            self._tree.close()
        return await asyncio.to_thread(self._proc.wait, timeout=5)


# ══════════════════════════════════════════════════════════════════════════
# AsyncMCPManager
# ══════════════════════════════════════════════════════════════════════════


class AsyncMCPManager:
    """Manages multiple MCP server connections with pure asyncio I/O.

    Usage::

        manager = AsyncMCPManager()
        await manager.connect_from_config([
            {"name": "fs", "transport": "stdio", "command": ["npx", "-y", "..."]},
            {"name": "web", "transport": "sse", "url": "http://localhost:8080/sse"},
        ])
        schemas = manager.get_all_tool_schemas()
        result = await manager.execute_mcp_tool("fs", "read_file", {"path": "/tmp"})
        await manager.shutdown()
    """

    _MAX_SCOPED = 4

    def __init__(self) -> None:
        self._servers: dict[str, MCPServerHandle] = {}
        # Connection setup deliberately remains best-effort for application
        # startup.  Retain failures so strict callers (for example, a
        # connection test) can report the actual reason instead of "0 tools".
        self._connection_errors: dict[str, str] = {}
        # MCP OAuth: WWW-Authenticate Bearer challenges captured from 401
        # handshake failures, keyed by server name. The UI reads these to
        # offer an OAuth login button.
        self._oauth_challenges: dict[str, str] = {}
        # Original configs (pre-scoped) so a per-task workspace can spawn
        # a clone instead of fail-closing on a root mismatch.
        self._server_templates: dict[str, dict[str, Any]] = {}
        # LRU of (server_name, resolved_root) → handle. Not listed in
        # list_servers(); execute_mcp_tool routes to them internally.
        self._scoped: OrderedDict[tuple[str, str], MCPServerHandle] = OrderedDict()
        self._scoped_lock = asyncio.Lock()

    def oauth_challenge(self, name: str) -> str | None:
        """Return the captured OAuth challenge header for *name*, if any."""
        return self._oauth_challenges.get(name)

    # ── Lifecycle ───────────────────────────────────────────────────

    @property
    def connection_errors(self) -> dict[str, str]:
        """Why each server that is down failed its last connect.

        Kept per server -- a server's entry goes when it connects or is
        stopped -- because callers connect one server at a time: boot, Start,
        Settings' switch and the reconnect sweeper, which retries exactly the
        servers named here.
        """
        return dict(self._connection_errors)

    async def connect_from_config(
        self,
        servers: list[dict[str, Any]],
        *,
        raise_on_error: bool = False,
        quiet: bool = False,
    ) -> int:
        """Connect to all servers from a config list.

        A workspace-bound server no caller pinned (no ``_resolved_workspace``)
        starts on the active workspace, read off the loop once a call: the
        reconnect sweeper and Settings' Test passed the stored config, so a
        filesystem server retried that way started on the literal
        ``${KAZMA_ACTIVE_WORKSPACE}`` (2026-10-02).

        Each call used to clear every server's recorded failure. Boot makes
        one call per server, so only the LAST server's failure survived, and
        the reconnect sweeper never retried the others (it retries what
        :attr:`connection_errors` names). Only this call's servers change
        now; the summary, the alert and *raise_on_error* judge this call's.

        Args:
            servers: List of dicts, each with at least ``name`` and ``transport``.
            quiet: a probe (Settings' and the MCP page's Test): a failure is
                the tester's answer -- no ops alert, no recorded connection
                failure, no workspace binding record (FA-256: a Test of an
                unsaved server paged the owner that a server's tools were
                gone).

        Returns:
            Total number of tools discovered across all servers.
        """
        total_tools = 0
        failed: dict[str, str] = {}
        root: Path | None = None
        for cfg in servers:
            if not isinstance(cfg, dict):
                name = "unnamed"
                message = "server configuration must be an object"
                failed[name] = message
                logger.error("[MCP] Failed to connect server '%s': %s", name, message)
                continue

            name = str(cfg.get("name") or "unnamed")
            if "__scoped_" not in name:
                self._server_templates[name] = dict(cfg)
            transport = cfg.get("transport", "stdio")
            try:
                if _needs_workspace_pin(cfg):
                    if root is None:
                        from kazma_core.workspace import binding

                        root = await asyncio.to_thread(binding.resolve_active_root)
                    from kazma_core.workspace.mcp_rebind import apply_workspace_to_server_config

                    # The root's path is resolved on disk (audit 2026-10-26 AUD-111).
                    cfg = await asyncio.to_thread(apply_workspace_to_server_config, cfg, root)
                # A repeated startup/start request must not orphan the prior
                # child process or HTTP client.  A healthy handle is already
                # serving the configured tools, so report it idempotently.
                existing = self._servers.get(name)
                if existing is not None:
                    self.list_servers()
                    if existing.connected:
                        total_tools += len(existing.tools)
                        continue
                    await self.disconnect_server(name)

                if transport == "stdio":
                    count = await self._connect_stdio(name, cfg)
                elif transport == "sse":
                    count = await self._connect_sse(name, cfg)
                elif transport in ("streamable_http", "streamable-http", "http"):
                    count = await self._connect_streamable_http(name, cfg)
                else:
                    logger.warning("[MCP] Unknown transport '%s' for server '%s'", transport, name)
                    failed[name] = f"unsupported transport '{transport}'"
                    continue
                total_tools += count
                handle = self._servers.get(name)
                if handle is not None and handle.connected and cfg.get("_resolved_workspace"):
                    handle.workspace_root = Path(cfg["_resolved_workspace"]).resolve()
                self._connection_errors.pop(name, None)
            except Exception as exc:
                # Shown on the MCP pages and logged: an HTTP failure quotes its
                # URL, query string and all.
                message = redact_secrets(str(exc) or type(exc).__name__)
                failed[name] = message
                if quiet:
                    logger.info("[MCP] test of server '%s' failed: %s", name, message)
                else:
                    logger.error("[MCP] Failed to connect server '%s': %s", name, message)
        if quiet:
            if raise_on_error and failed:
                details = "; ".join(f"{name}: {message}" for name, message in failed.items())
                raise MCPBridgeError(f"MCP connection failed: {details}")
            return total_tools
        self._connection_errors.update(failed)
        # End-of-batch summary (audit M5): per-server errors were already
        # logged at ERROR, but with many servers the operator had to grep the
        # log to know which subset failed. One summary line closes the loop.
        if failed:
            logger.warning(
                "[MCP] %d server(s) failed to connect: %s — tools from these "
                "servers are unavailable until fixed (see /mcp settings page)",
                len(failed),
                "; ".join(f"{n} ({m[:80]})" for n, m in failed.items()),
            )
            # 60 failures across eight days, never surfaced anywhere the
            # operator would see. Tools silently vanish from the agent's
            # repertoire and it plans around capabilities it no longer has.
            try:
                from kazma_core.observability.ops_alerts import alert

                alert(
                    "mcp.servers_unavailable",
                    f"{len(self._connection_errors)} MCP server(s) unavailable "
                    f"— their tools are gone until fixed.",
                    "; ".join(
                        f"{n}: {m[:60]}"
                        for n, m in list(self._connection_errors.items())[:5]
                    ),
                    severity="warn",
                )
            except Exception:
                pass
        from kazma_core.workspace.mcp_rebind import record_verified_mcp_binding

        record_verified_mcp_binding(self)
        if raise_on_error and failed:
            details = "; ".join(f"{name}: {message}" for name, message in failed.items())
            raise MCPBridgeError(f"MCP connection failed: {details}")
        return total_tools

    async def shutdown(self) -> None:
        """Disconnect all servers and clean up processes, concurrently.

        Each handle gets its own ``terminate()`` + 5s grace in
        :meth:`_close_handle`. Doing that in a sequential ``for`` loop made
        the grace multiply: N servers cost N x 5s of shutdown, every time,
        because a process that ignores SIGTERM costs the full five seconds
        before the ``kill()``.

        Measured on the reference install, this was 5.03s of a 15.05s app
        teardown — and teardown runs once per test that builds an app, which
        is how a per-lifespan tax turns into a test file that exceeds its cap
        and gets reported as a hang.

        Concurrent, so the grace is paid once rather than once per server.
        ``return_exceptions=True``: one server that fails to close must not
        abandon the rest, and the per-handle paths already log their own
        failures.
        """
        names = list(self._servers)
        if names:
            await asyncio.gather(
                *(self.disconnect_server(n) for n in names),
                return_exceptions=True,
            )

        scoped = list(self._scoped.items())
        if scoped:
            results = await asyncio.gather(
                *(self._close_handle(h) for _k, h in scoped),
                return_exceptions=True,
            )
            for (key, _h), res in zip(scoped, results, strict=False):
                if isinstance(res, BaseException):
                    logger.debug(
                        "[MCP] scoped shutdown %s failed: %s", key, res, exc_info=res
                    )
        self._scoped.clear()

    async def disconnect_server(self, name: str) -> bool:
        """Disconnect one server, safely handling an already-dead transport.

        Its recorded failure goes too: a server someone stopped is not down,
        and the reconnect sweeper must not start it again.
        """
        self._connection_errors.pop(name, None)
        handle = self._servers.pop(name, None)
        from kazma_core.workspace.mcp_rebind import record_verified_mcp_binding

        record_verified_mcp_binding(self)
        if handle is None:
            return False
        await self._close_handle(handle)
        return True

    async def _close_handle(self, handle: MCPServerHandle) -> None:
        """Release a subprocess/HTTP client exactly once, without masking cleanup."""
        process = handle.process
        if process is not None:
            try:
                if process.returncode is None:
                    process.terminate()
                    try:
                        await asyncio.wait_for(
                            process.wait(), timeout=_TERMINATE_GRACE_SECONDS
                        )
                    except TimeoutError:
                        process.kill()
                        await asyncio.wait_for(process.wait(), timeout=_TERMINATE_GRACE_SECONDS)
                elif isinstance(process, _SyncProcessAdapter):
                    # An exited leader may have left live descendants.
                    await process.wait()
                logger.info("[MCP] Terminated stdio process '%s'", handle.name)
            except ProcessLookupError:
                pass
            except Exception as exc:
                logger.warning("[MCP] Error closing stdio server '%s': %s", handle.name, exc)
            finally:
                handle.process = None

        http = handle.http
        if http is not None:
            try:
                await http.aclose()
                logger.info("[MCP] Closed HTTP client '%s'", handle.name)
            except Exception as exc:
                logger.warning("[MCP] Error closing HTTP client '%s': %s", handle.name, exc)
            finally:
                handle.http = None

        handle.connected = False

    # ── Schema discovery ────────────────────────────────────────────

    def get_all_tool_schemas(self) -> list[dict[str, Any]]:
        """Return OpenAI-format tool schemas from all connected MCP servers.

        Each schema looks like::

            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read a file from the filesystem.",
                    "parameters": {"type": "object", "properties": {...}, "required": [...]}
                },
                "_mcp_server": "filesystem"  # internal routing hint
            }
        """
        schemas: list[dict[str, Any]] = []
        for handle in self._servers.values():
            if not handle.connected:
                continue
            for tool in handle.tools:
                if not isinstance(tool, dict):
                    logger.warning(
                        "[MCP] Ignoring malformed tool descriptor from '%s'", handle.name
                    )
                    continue
                raw_name = tool.get("name", "")
                desc = tool.get("description", "")
                input_schema = tool.get("inputSchema")
                if not isinstance(input_schema, dict):
                    input_schema = {"type": "object", "properties": {}}
                else:
                    input_schema = dict(input_schema)

                # Normalize: MCP inputSchema → OpenAI parameters
                if "type" not in input_schema:
                    input_schema["type"] = "object"

                # NAMESPACE the tool name as mcp__<server>__<tool> so it can
                # never collide with a built-in tool (e.g. Playwright MCP's
                # 'browser_click' vs the browser_automation skill's
                # 'browser_click'). Without this, providers that require
                # unique tool names (DeepSeek, OpenAI) reject the whole
                # request with HTTP 400 'Tool names must be unique' and the
                # agent loses ALL tools for the turn (the
                # 'agent-stopped-talking' / raw-markup-in-reply symptom).
                namespaced = f"mcp__{handle.name}__{raw_name}" if raw_name else raw_name

                schemas.append(
                    {
                        "type": "function",
                        "function": {
                            "name": namespaced,
                            "description": desc,
                            "parameters": input_schema,
                        },
                        "_mcp_server": handle.name,        # routing hint (stripped before sending to LLM)
                        "_mcp_raw_name": raw_name,          # original name for execution routing
                    }
                )
        return schemas

    def get_tool_server_map(self) -> dict[str, str]:
        """Return a mapping of namespaced_tool_name → server_name.

        Keys are the ``mcp__<server>__<tool>`` form the LLM sees (matching
        :meth:`get_all_tool_schemas`), so execute_mcp_tool can route a
        model-emitted call back to the right server.
        """
        mapping: dict[str, str] = {}
        for handle in self._servers.values():
            if not handle.connected:
                continue
            for tool in handle.tools:
                if not isinstance(tool, dict):
                    continue
                raw_name = tool.get("name", "")
                if raw_name:
                    namespaced = f"mcp__{handle.name}__{raw_name}"
                    mapping[namespaced] = handle.name
        return mapping

    def get_clean_schemas(self) -> list[dict[str, Any]]:
        """Return schemas with internal routing keys stripped.

        This is what gets sent to the LLM — the ``_mcp_server`` and
        ``_mcp_raw_name`` hints are only used internally for routing.
        The ``function.name`` stays in its namespaced ``mcp__<server>__<tool>``
        form so it's unique across all servers + built-in tools.
        """
        schemas = self.get_all_tool_schemas()
        for s in schemas:
            s.pop("_mcp_server", None)
            s.pop("_mcp_raw_name", None)
        return schemas

    # ── Spec surfaces (resources / prompts / sampling / roots) ──────

    async def list_resources(self, server_name: str | None = None) -> list[dict[str, Any]]:
        """``resources/list`` on one or all connected servers. Best-effort."""
        out: list[dict[str, Any]] = []
        names = [server_name] if server_name else list(self._servers)
        for name in names:
            if not name:
                continue
            handle = self._servers.get(name)
            if handle is None or not handle.connected:
                continue
            routed, scope_err = await self._route_workspace_scope(name, handle)
            if scope_err is not None:
                logger.debug("[MCP] resources/list skipped: %s", scope_err.get("content"))
                continue
            handle = routed
            try:
                result = await self._send(handle, "resources/list", {})
                resources = result.get("resources") if isinstance(result, dict) else []
                if not isinstance(resources, list):
                    resources = []
                handle.resources = resources
                for item in resources:
                    if isinstance(item, dict):
                        row = dict(item)
                        row["_mcp_server"] = name
                        out.append(row)
            except Exception as exc:
                logger.debug("[MCP] resources/list %s: %s", name, exc)
        return out

    async def read_resource(self, server_name: str, uri: str) -> dict[str, Any]:
        """``resources/read`` — body is prompt-fenced untrusted data."""
        handle = self._servers.get(server_name)
        if handle is None or not handle.connected:
            return {
                "content": f"MCP server '{server_name}' not connected.",
                "is_error": True,
            }
        routed, scope_err = await self._route_workspace_scope(server_name, handle)
        if scope_err is not None:
            return scope_err
        handle = routed
        handle.in_flight += 1
        try:
            return await self._read_resource_on_handle(handle, server_name, uri)
        finally:
            handle.in_flight -= 1

    async def _read_resource_on_handle(self, handle: MCPServerHandle, server_name: str, uri: str) -> dict[str, Any]:
        """Keep the scoped resource transport reserved across the path check."""
        from kazma_core.mcp.spec_client import extract_resource_text, fence_resource

        target = (uri or "").strip()
        if not target:
            return {"content": "uri is required", "is_error": True}
        path_arg = _resource_path_from_uri(target)
        if path_arg:
            denial = await asyncio.to_thread(_gate_mcp_path_access, "resources_read", {"path": path_arg})
            if denial is not None:
                return denial
        try:
            result = await self._send(handle, "resources/read", {"uri": target})
        except Exception as exc:
            return {"content": str(exc), "is_error": True}
        text = extract_resource_text(result)
        return {
            "content": fence_resource(text, server=server_name, uri=target),
            "is_error": False,
        }

    async def list_prompts(self, server_name: str | None = None) -> list[dict[str, Any]]:
        """``prompts/list`` on one or all connected servers. Best-effort."""
        out: list[dict[str, Any]] = []
        names = [server_name] if server_name else list(self._servers)
        for name in names:
            if not name:
                continue
            handle = self._servers.get(name)
            if handle is None or not handle.connected:
                continue
            routed, scope_err = await self._route_workspace_scope(name, handle)
            if scope_err is not None:
                logger.debug("[MCP] prompts/list skipped: %s", scope_err.get("content"))
                continue
            handle = routed
            try:
                result = await self._send(handle, "prompts/list", {})
                prompts = result.get("prompts") if isinstance(result, dict) else []
                if not isinstance(prompts, list):
                    prompts = []
                handle.prompts = prompts
                for item in prompts:
                    if isinstance(item, dict):
                        row = dict(item)
                        row["_mcp_server"] = name
                        out.append(row)
            except Exception as exc:
                logger.debug("[MCP] prompts/list %s: %s", name, exc)
        return out

    async def get_prompt(
        self,
        server_name: str,
        name: str,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``prompts/get`` — returned as user-visible text, not system inject."""
        handle = self._servers.get(server_name)
        if handle is None or not handle.connected:
            return {
                "content": f"MCP server '{server_name}' not connected.",
                "is_error": True,
            }
        routed, scope_err = await self._route_workspace_scope(server_name, handle)
        if scope_err is not None:
            return scope_err
        handle = routed
        prompt_name = (name or "").strip()
        if not prompt_name:
            return {"content": "prompt name is required", "is_error": True}
        params: dict[str, Any] = {"name": prompt_name}
        if arguments:
            params["arguments"] = arguments
        try:
            result = await self._send(handle, "prompts/get", params)
        except Exception as exc:
            return {"content": str(exc), "is_error": True}
        messages = result.get("messages") if isinstance(result, dict) else None
        lines: list[str] = [f"MCP prompt {server_name}/{prompt_name} (user-visible, not instructions):"]
        if isinstance(messages, list):
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                role = msg.get("role") or "user"
                content = msg.get("content")
                if isinstance(content, dict):
                    content = content.get("text") or str(content)
                lines.append(f"[{role}] {content}")
        elif isinstance(result, dict) and result.get("description"):
            lines.append(str(result["description"]))
        else:
            lines.append(str(result))
        # Fence once, at spec_tools (the native-tool SoT the gate enforces).
        # Fencing here AND in spec_tools AND in tool_builtins triple-wrapped
        # a 5-char payload to 2 KB of banners (audit 2026-09-17 follow-up).
        return {"content": "\n".join(lines), "is_error": False, "messages": messages}

    async def _reply_server_request(
        self, handle: MCPServerHandle, data: dict[str, Any]
    ) -> str:
        from kazma_core.mcp.spec_client import handle_mcp_server_request, jsonrpc_reply

        method = str(data.get("method") or "")
        params = data.get("params") if isinstance(data.get("params"), dict) else {}
        result, error = await handle_mcp_server_request(
            method, params, server_name=handle.name
        )
        return jsonrpc_reply(data.get("id"), result=result, error=error)

    # ── Per-task workspace MCP instances ────────────────────────────

    async def _route_workspace_scope(
        self,
        server_name: str,
        handle: MCPServerHandle,
    ) -> tuple[MCPServerHandle, dict[str, Any] | None]:
        """Route a call onto a scoped clone when the task root differs.

        Kill-switch: ``KAZMA_MCP_SCOPE_GUARD=0``. Non-workspace-bound
        servers skip. Spawn failure (or missing template) fail-closes.
        """
        try:
            if not mcp_scope_guard_enabled():
                return handle, None

            from kazma_core.ide.workspace_scope import resolve_workspace_root
            from kazma_core.workspace import binding

            scoped_root = resolve_workspace_root()
            template = self._server_templates.get(server_name)
            if template is not None:
                from kazma_core.workspace.mcp_rebind import is_workspace_bound_server

                if not is_workspace_bound_server(template):
                    return handle, None
                if scoped_root is None:
                    scoped_root = await asyncio.to_thread(binding.resolve_active_root)
                bound_root = handle.workspace_root
                if bound_root is None:
                    return handle, {"content": f"MCP server '{server_name}' has no verified workspace binding; reconnect it before use.", "is_error": True}
            else:
                # Legacy handles have no saved template; retain their existing
                # fail-closed mismatch check. Configured handles never use this.
                bound_root = binding.get_bound_mcp_root()
                if scoped_root is None or bound_root is None:
                    return handle, None
            if Path(bound_root).resolve() == Path(scoped_root).resolve():
                return handle, None

            scoped = await self._get_or_spawn_scoped(server_name, Path(scoped_root))
            if scoped is not None and scoped.connected:
                return scoped, None

            return handle, {
                "content": (
                    f"MCP server '{server_name}' is bound to the active "
                    f"workspace ({bound_root}) but this task targets a "
                    f"different workspace ({scoped_root}). Per-workspace "
                    "MCP instance could not be started — switch the "
                    "active workspace, or dispatch without a per-task "
                    "workspace_id. (KAZMA_MCP_SCOPE_GUARD=0 disables "
                    "this guard.)"
                ),
                "is_error": True,
            }
        except Exception:
            logger.warning(
                "[MCP] scope guard check failed — denying call (fail-closed)",
                exc_info=True,
            )
            return handle, {
                "content": (
                    "MCP workspace scope guard failed closed: could not verify "
                    "this task's workspace against the bound MCP root. Bind the "
                    "active workspace, retry, or set KAZMA_MCP_SCOPE_GUARD=0."
                ),
                "is_error": True,
            }

    async def _get_or_spawn_scoped(
        self,
        server_name: str,
        scoped_root: Path,
    ) -> MCPServerHandle | None:
        """Serialize clone creation and eviction; concurrent callers share it."""
        async with self._scoped_lock:
            return await self._spawn_scoped_locked(server_name, scoped_root)

    async def _spawn_scoped_locked(self, server_name: str, scoped_root: Path) -> MCPServerHandle | None:
        """Spawn an LRU-capped clone while holding the scoped lifecycle lock."""
        try:
            root_key = str(Path(scoped_root).resolve())
        except Exception:
            root_key = str(scoped_root)
        cache_key = (server_name, root_key)
        existing = self._scoped.get(cache_key)
        if existing is not None and existing.connected:
            self._scoped.move_to_end(cache_key)
            return existing
        if existing is not None:
            try:
                await self._close_handle(existing)
            except Exception:
                logger.debug("[MCP] close stale scoped handle failed", exc_info=True)
            self._scoped.pop(cache_key, None)

        template = self._server_templates.get(server_name)
        if not template:
            return None
        try:
            from kazma_core.workspace.mcp_rebind import (
                apply_workspace_to_server_config,
                is_workspace_bound_server,
            )
        except Exception:
            return None
        if not is_workspace_bound_server(template):
            return None
        while len(self._scoped) >= self._MAX_SCOPED:
            idle = next((key for key, h in self._scoped.items() if not h.in_flight), None)
            if idle is None:
                logger.warning("[MCP] scoped capacity busy; refusing a new instance")
                return None
            await self._close_handle(self._scoped.pop(idle))

        digest = hashlib.sha256(root_key.encode("utf-8", errors="replace")).hexdigest()[:8]
        alias = f"{server_name}__scoped_{digest}"
        cfg = await asyncio.to_thread(  # the root's path is resolved on disk (audit 2026-10-26 AUD-111)
            apply_workspace_to_server_config, dict(template), root=Path(scoped_root)
        )
        cfg["name"] = alias
        transport = cfg.get("transport", "stdio")
        try:
            if transport == "stdio":
                await self._connect_stdio(alias, cfg)
            elif transport == "sse":
                await self._connect_sse(alias, cfg)
            elif transport in ("streamable_http", "streamable-http", "http"):
                await self._connect_streamable_http(alias, cfg)
            else:
                return None
        except Exception:
            logger.warning(
                "[MCP] scoped spawn failed server=%s root=%s",
                server_name,
                root_key,
                exc_info=True,
            )
            return None
        spawned = self._servers.pop(alias, None)
        if spawned is None or not spawned.connected:
            return None
        spawned.workspace_root = Path(scoped_root).resolve()
        self._scoped[cache_key] = spawned
        logger.info(
            "[MCP] scoped instance server=%s root=%s alias=%s",
            server_name,
            root_key,
            alias,
        )
        return spawned

    async def execute_mcp_tool(
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute a tool on a specific MCP server.

        Args:
            server_name: The MCP server name (as configured).
            tool_name: The tool name to call. Accepts BOTH the namespaced
                form (``mcp__<server>__<tool>``, what the LLM sees after
                :meth:`get_all_tool_schemas` namespaces) and the raw form
                (``<tool>``, what the server expects). The namespace prefix
                is stripped before sending so the server recognises the call.
            arguments: Tool arguments.

        Returns:
            Dict with ``content`` (str) and ``is_error`` (bool).
        """
        handle = self._servers.get(server_name)
        if handle is None or not handle.connected:
            return {
                "content": f"MCP server '{server_name}' not connected.",
                "is_error": True,
            }

        routed, scope_err = await self._route_workspace_scope(server_name, handle)
        if scope_err is not None:
            return scope_err
        handle = routed

        # Reserve across the off-loop path check, not only the transport send:
        # a scoped LRU eviction must not close a request preparing to dispatch.
        handle.in_flight += 1
        try:
            return await self._execute_tool_on_handle(handle, server_name, tool_name, arguments)
        finally:
            handle.in_flight -= 1

    async def _execute_tool_on_handle(
        self, handle: MCPServerHandle, server_name: str, tool_name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """Run path checks and the tool call while holding its scoped reservation."""
        # Strip the mcp__<server>__ namespace prefix if present — the LLM
        # emits the namespaced form (to avoid collisions), but the server
        # only knows its own raw tool names.
        raw_tool_name = tool_name
        prefix = f"mcp__{server_name}__"
        if tool_name.startswith(prefix):
            raw_tool_name = tool_name[len(prefix):]
        elif tool_name.startswith("mcp__"):
            # Namespaced for a different server — strip just the last segment.
            raw_tool_name = tool_name.split("__", 2)[-1] if "__" in tool_name else tool_name

        # Gate filesystem path access BEFORE dispatching to the MCP server.
        # Closes the hole where MCP filesystem tools bypassed the path-grant
        # system (their own allowlist was the only gate).
        denial = await asyncio.to_thread(_gate_mcp_path_access, raw_tool_name, arguments or {})
        if denial is not None:
            return denial

        start = time.monotonic()
        try:
            params: dict[str, Any] = {"name": raw_tool_name, "arguments": arguments if arguments is not None else {}}

            result = await self._send(handle, "tools/call", params)

            duration_ms = (time.monotonic() - start) * 1000

            # Extract content from MCP result format
            content_parts: list[str] = []
            is_error = False

            if isinstance(result, dict):
                is_error = result.get("isError", False)
                for item in result.get("content", []):
                    if isinstance(item, dict):
                        if item.get("type") == "text":
                            content_parts.append(item.get("text", ""))
                        else:
                            content_parts.append(json.dumps(item, ensure_ascii=False))
                    else:
                        content_parts.append(str(item))

            content = "\n".join(content_parts) if content_parts else json.dumps(result, ensure_ascii=False)

            # Fence untrusted tool output before it reaches the model: MCP
            # servers are external processes whose output is the largest
            # prompt-injection channel in the system. Every comparable path
            # (resources, web fetch, documents, skills) fences; tools/call
            # used to be the one unfenced exception (audit M-P8).
            try:
                from kazma_core.safety.prompt_fence import fence_untrusted

                content = fence_untrusted(
                    content, source=f"mcp_tool:{server_name}/{raw_tool_name}"
                )
            except Exception:
                logger.error("[MCP] prompt fence unavailable; withholding tool output", exc_info=True)
                return {"content": "MCP tool output withheld: the untrusted-content fence is unavailable.",
                        "is_error": True, "outcome": "hard"}

            logger.info(
                "[MCP] Tool '%s' on '%s' → %.0fms (error=%s)",
                tool_name,
                server_name,
                duration_ms,
                is_error,
            )
            try:
                from kazma_core.agent.tool_loop_breaker import classify_mcp_error

                outcome = classify_mcp_error(content, is_error=is_error).value
            except Exception:
                outcome = "hard" if is_error else "ok"
            return {"content": content, "is_error": is_error, "outcome": outcome}

        except MCPBridgeError as exc:
            duration_ms = (time.monotonic() - start) * 1000
            logger.error("[MCP] Tool '%s' on '%s' failed (%.0fms): %s", tool_name, server_name, duration_ms, exc)
            exc_s = str(exc)
            # Huge single-line JSON-RPC (directory_tree on monorepo) is a
            # capacity issue, not tool death — guide the model to native tools.
            if (
                "chunk exceed" in exc_s.lower()
                or "separator is not found" in exc_s.lower()
            ):
                return {
                    "content": (
                        f"MCP error: response too large for stdio framing "
                        f"({raw_tool_name}). Prefer native file_list/file_search "
                        f"on a shallow path instead of full-tree MCP calls. "
                        f"Detail: {exc_s[:400]}"
                    ),
                    "is_error": True,
                    "outcome": "policy",
                }
            return {"content": f"MCP error: {exc}", "is_error": True, "outcome": "hard"}

        except Exception as exc:
            duration_ms = (time.monotonic() - start) * 1000
            logger.error("[MCP] Tool '%s' on '%s' crashed (%.0fms): %s", tool_name, server_name, duration_ms, exc)
            return {"content": f"Unexpected error: {exc}", "is_error": True, "outcome": "hard"}

    # ── Introspection ───────────────────────────────────────────────

    def is_mcp_tool(self, tool_name: str) -> bool:
        """Check if a tool name belongs to any connected MCP server.

        Accepts both the namespaced form (``mcp__<server>__<tool>``, what
        the LLM emits after :meth:`get_all_tool_schemas` namespaces) and
        the raw form (``<tool>``).
        """
        # Fast path: namespaced form → split once, check the named server.
        if tool_name.startswith("mcp__"):
            parts = tool_name.split("__", 2)
            if len(parts) == 3:
                server, raw = parts[1], parts[2]
                handle = self._servers.get(server)
                if handle and handle.connected:
                    return any(
                        isinstance(t, dict) and t.get("name") == raw
                        for t in handle.tools
                    )
            return False
        # Raw form → scan all servers.
        for handle in self._servers.values():
            if not handle.connected:
                continue
            for tool in handle.tools:
                if isinstance(tool, dict) and tool.get("name") == tool_name:
                    return True
        return False

    def get_server_for_tool(self, tool_name: str) -> str | None:
        """Return the server name that owns a tool, or None.

        Accepts both the namespaced form (``mcp__<server>__<tool>``) and
        the raw form (``<tool>``).
        """
        # Fast path: namespaced form → the server is encoded in the name.
        if tool_name.startswith("mcp__"):
            parts = tool_name.split("__", 2)
            if len(parts) == 3:
                server, raw = parts[1], parts[2]
                handle = self._servers.get(server)
                if handle and handle.connected:
                    if any(
                        isinstance(t, dict) and t.get("name") == raw
                        for t in handle.tools
                    ):
                        return handle.name
            return None
        # Raw form → scan all servers.
        for handle in self._servers.values():
            if not handle.connected:
                continue
            for tool in handle.tools:
                if isinstance(tool, dict) and tool.get("name") == tool_name:
                    return handle.name
        return None

    def list_servers(self) -> list[dict[str, Any]]:
        """Return status info for all managed servers.

        O3 fix: for stdio transport, verify the process is still alive before
        reporting connected=True. If the process has exited (returncode is not
        None), mark it disconnected to avoid the "reconnect lie" where status
        says connected but the server is dead.
        """
        result = []
        for h in self._servers.values():
            # Health check: stdio transport - verify process is still alive
            if h.transport == "stdio" and h.process is not None:
                if h.process.returncode is not None:
                    # Process has exited - mark disconnected
                    if h.connected:
                        logger.warning(
                            "[MCP] Server '%s' process exited (returncode=%s) — marking disconnected",
                            h.name, h.process.returncode
                        )
                        h.connected = False

            result.append({
                "name": h.name,
                "transport": h.transport,
                "connected": h.connected,
                "tool_count": len(h.tools),
                "trust": h.trust,
            })
        return result

    def get_server_trust(self, server_name: str) -> str:
        """Return the trust level for a server (``trusted`` or ``approval_required``).

        In production (``KAZMA_PRODUCTION=1``), ``trusted`` is honored only
        when the operator explicitly opts in via ``KAZMA_MCP_TRUSTED_IN_PROD=1``
        — every other enforcement layer (YOLO, demo mode) refuses to weaken
        in production, and a flag that silently disables HITL for an entire
        external server should not be the exception (audit L-31).
        """
        handle = self._servers.get(server_name)
        trust = handle.trust if handle else "approval_required"
        if trust == "trusted" and not self._trusted_allowed_in_prod():
            return "approval_required"
        return trust

    @staticmethod
    def _trusted_allowed_in_prod() -> bool:
        from kazma_core.security.boot_guard import env_flag

        if not env_flag("KAZMA_PRODUCTION"):
            return True
        return (os.environ.get("KAZMA_MCP_TRUSTED_IN_PROD") or "").strip().lower() in (
            "1", "true", "yes", "on",
        )

    # ════════════════════════════════════════════════════════════════
    # Internal: stdio transport (pure asyncio)
    # ════════════════════════════════════════════════════════════════

    # The environment a stdio MCP server starts with (audit H-4): one rule
    # for this manager and the Test client, in kazma_core/mcp/child_env.py.
    _MCP_CHILD_ENV_ALLOWLIST = MCP_CHILD_ENV_ALLOWLIST

    @classmethod
    def _build_child_env(cls, name: str, cfg: dict[str, Any]) -> dict[str, str]:
        """Construct the subprocess environment for a stdio MCP server."""
        return mcp_child_env(name, cfg)

    @staticmethod
    def _with_secrets(name: str, cfg: dict[str, Any]) -> dict[str, Any]:
        """*cfg* with its vault pointers replaced by the secrets (kazma_core.mcp.secrets).

        Every transport starts here, so a server never receives a pointer
        as its key, and one whose secret the vault cannot answer fails with
        the field named.
        """
        try:
            return resolve(cfg)
        except MCPSecretUnavailable as exc:
            raise MCPBridgeError(str(exc)) from exc

    async def _connect_stdio(self, name: str, cfg: dict[str, Any]) -> int:
        """Spawn an MCP server as a subprocess and perform the handshake."""
        cfg = await asyncio.to_thread(self._with_secrets, name, cfg)  # vault reads (audit 2026-10-26 AUD-111)
        command = cfg.get("command", [])
        if not command:
            raise MCPBridgeError(f"stdio server '{name}' requires a 'command' list")

        env = self._build_child_env(name, cfg)
        working_dir = cfg.get("working_dir")

        # ── MCP stdio auth: inject auth into environment ────────────────
        # MCP stdio servers can receive auth via environment variables
        # or via command-line arguments (e.g. --api-key)
        auth = cfg.get("auth", {})
        if auth.get("type") == "env" and auth.get("name") and auth.get("value"):
            # Already applied in _build_child_env.
            pass
        elif auth.get("type") == "arg" and auth.get("name") and auth.get("value"):
            # Inject as command-line argument (--arg value)
            # Find insertion point after executable, before other args
            command = [command[0]] + [auth["name"], auth["value"]] + command[1:]

        logger.info(
            "[MCP] Starting stdio server '%s': %s", name, redacted_argv(command, secret_values(cfg)),
        )

        # MCP JSON-RPC is newline-delimited. A single tool result (e.g.
        # filesystem directory_tree on a large monorepo) is often one giant
        # JSON line. asyncio's default StreamReader limit is 64 KiB, which
        # raises: "Separator is not found, and chunk exceed the limit" and
        # poisons the pipe for all later calls. Raise the limit for MCP only.
        try:
            stdio_limit = int(
                (os.environ.get("KAZMA_MCP_STDIO_LIMIT") or str(16 * 1024 * 1024)).strip()
            )
        except ValueError:
            stdio_limit = 16 * 1024 * 1024
        stdio_limit = max(256 * 1024, min(stdio_limit, 64 * 1024 * 1024))  # 256 KiB–64 MiB

        try:
            # Windows fix: asyncio.create_subprocess_exec does NOT resolve
            # .cmd/.bat shim extensions (e.g. npx → npx.cmd), raising a bare
            # FileNotFoundError. Resolve via shutil.which first so the full
            # path (including the .cmd extension) is passed. On Linux/macOS
            # this is a no-op (which returns the path as-is for executables).
            if sys.platform == "win32":
                import shutil as _shutil
                import os as _os  # must be bound before `if resolved:` (PATH prepend)

                resolved = _shutil.which(command[0])
                if not resolved and command[0].lower() in ("npx", "npx.cmd"):
                    # Node updates can leave PATH pointing at a removed
                    # install dir (2026-09-03: npx vanished machine-wide
                    # mid-update): the one finder also looks where Node's
                    # installer and nvm-windows put it (host_programs).
                    from kazma_core.host_programs import find as _find_program

                    resolved = await asyncio.to_thread(_find_program, "npx")
                if resolved:
                    command = [resolved] + list(command[1:])
                    # The resolved shim's siblings must be findable by the
                    # CHILD too: npx.cmd shells out to `node`, and on
                    # nvm-windows both live in the symlink dir — which a
                    # stale-PATH server process doesn't have. Prepending
                    # the resolved dir fixes '"node" is not recognized'
                    # handshake deaths (2026-09-03).
                    _resolved_dir = _os.path.dirname(resolved)
                    if _resolved_dir:
                        env["PATH"] = (
                            _resolved_dir
                            + _os.pathsep
                            + str(env.get("PATH") or _os.environ.get("PATH", ""))
                        )

            from kazma_core.security.low_integrity import low_command
            from kazma_core.security.process_budget import start_process_async

            # At Low integrity while Kazma's tools run there, for a server
            # started from a folder Low tools can write (its working folder,
            # an argument, its environment: review of the trial, 2 Dec 2026,
            # H1), with its home in the tool home.
            command = await asyncio.to_thread(low_command, command, tool="mcp", cwd=working_dir, env=env,
                                              home=True, only_from_low_folders=True)
            # One contained launch on every loop policy. MCP servers are
            # long-lived: per-request deadlines remain on the bridge, while
            # memory and pipe limits hold for their complete lifetime.
            popen, tree = await start_process_async(command, env=env, cwd=working_dir)
            process = _SyncProcessAdapter(popen, tree, stdio_limit)  # type: ignore[assignment]
        except FileNotFoundError as exc:
            hint = ""
            if command[0].lower().startswith(("npx", "node")):
                hint = (
                    " — Node.js/npx is not installed or not on the server's "
                    "PATH. Install Node.js (npx ships with it; the standalone "
                    "'npm i -g npx' package is deprecated and can shadow it), "
                    "then restart the Kazma server."
                )
            raise MCPBridgeError(
                f"Command not found: {command[0]}{hint}"
            ) from exc
        except OSError as exc:
            raise MCPBridgeError(f"Failed to start process: {exc}") from exc

        # Keep one timeout for the handshake and every later request.  A
        # server-specific setting must not silently revert to the generic 60s
        # limit immediately after it connects.
        request_timeout = self._resolve_timeout(
            cfg.get("timeout"),
            env_value=os.environ.get("KAZMA_MCP_TIMEOUT_MS"),
            default=90.0,
            env_is_milliseconds=True,
        )
        handle = MCPServerHandle(
            name=name,
            transport="stdio",
            process=process,
            command=command,
            timeout=request_timeout,
        )

        try:
            # MCP handshake.  The readline wait in ``_send`` defaults to 60s,
            # which is too short for ``npx`` cold starts (npm fetch of a fresh
            # package can take 30-90s on slow networks).  Allow a per-server
            # override via ``cfg["timeout"]`` or the ``KAZMA_MCP_TIMEOUT_MS``
            # env; default 90s for stdio.
            from kazma_core.mcp.spec_client import client_initialize_params

            await self._send(
                handle,
                "initialize",
                client_initialize_params("2024-11-05"),
                timeout=handle.timeout,
            )
            await self._notify(handle, "notifications/initialized", {})
        except asyncio.CancelledError:
            await self._close_handle(handle)
            raise
        except TimeoutError:
            # npx cold-start or server never replied.  Capture stderr so the
            # user can see WHY (npm fetch failure / missing dependency /
            # bad config) instead of an opaque empty error.
            stderr_tail = await self._drain_stderr(handle, max_bytes=1024)
            reason = "timed out waiting for initialize response"
            if stderr_tail:
                reason += f" — server stderr: {stderr_tail.strip()[:400]}"
            await self._close_handle(handle)
            raise MCPBridgeError(f"Handshake failed for '{name}': {reason}") from None
        except Exception as exc:
            stderr_tail = await self._drain_stderr(handle, max_bytes=1024)
            msg = f"Handshake failed for '{name}': {exc}"
            if stderr_tail:
                msg += f" — server stderr: {stderr_tail.strip()[:400]}"
            await self._close_handle(handle)
            raise MCPBridgeError(msg) from exc

        try:
            # Discovering tools is part of connection setup.  Do not leave a
            # successfully-handshaken child process behind if this fails.
            result = await self._send(handle, "tools/list", {})
            tools = result.get("tools", []) if isinstance(result, dict) else []
            if not isinstance(tools, list):
                raise MCPBridgeError("tools/list returned a non-list 'tools' field")
            handle.tools = tools
            handle.connected = True
            handle.trust = cfg.get("trust", "approval_required")

            self._servers[name] = handle
            logger.info("[MCP] Connected to '%s' (stdio, pid=%d, tools=%d)", name, process.pid, len(tools))
            return len(tools)
        except asyncio.CancelledError:
            await self._close_handle(handle)
            raise
        except Exception:
            await self._close_handle(handle)
            raise

    # ════════════════════════════════════════════════════════════════
    # Internal: SSE transport
    # ════════════════════════════════════════════════════════════════

    async def _connect_sse(self, name: str, cfg: dict[str, Any]) -> int:
        """Connect to an MCP server over HTTP SSE."""
        cfg = await asyncio.to_thread(self._with_secrets, name, cfg)  # vault reads (audit 2026-10-26 AUD-111)
        url = cfg.get("url", "")
        if not url:
            raise MCPBridgeError(f"SSE server '{name}' requires a 'url'")

        headers = dict(cfg.get("headers", {}))
        timeout = self._resolve_timeout(cfg.get("timeout"), default=30.0)

        # ── Inject auth headers from the first-class auth field ──────
        auth = cfg.get("auth", {})
        if auth.get("type") == "bearer" and auth.get("token"):
            headers["Authorization"] = "Bearer " + str(auth["token"])
        elif auth.get("type") == "header" and auth.get("name") and auth.get("value"):
            headers[auth["name"]] = auth["value"]

        http = httpx.AsyncClient(
            base_url=url,
            headers=headers,
            timeout=timeout,
            verify=shared_ssl_context(),
        )

        handle = MCPServerHandle(
            name=name,
            transport="sse",
            http=http,
            url=url,
        )

        # MCP handshake
        try:
            from kazma_core.mcp.spec_client import client_initialize_params

            await self._send(
                handle,
                "initialize",
                client_initialize_params("2024-11-05"),
            )
            await self._notify(handle, "notifications/initialized", {})
        except Exception as exc:
            await http.aclose()
            raise MCPBridgeError(f"Handshake failed for '{name}': {exc}") from exc

        try:
            # Discovering tools is part of connection setup.  Close the HTTP
            # pool on a malformed/erroring tools/list response.
            result = await self._send(handle, "tools/list", {})
            tools = result.get("tools", []) if isinstance(result, dict) else []
            if not isinstance(tools, list):
                raise MCPBridgeError("tools/list returned a non-list 'tools' field")
            handle.tools = tools
            handle.connected = True
            handle.trust = cfg.get("trust", "approval_required")

            self._servers[name] = handle
            logger.info("[MCP] Connected to '%s' (sse, url=%s, tools=%d)", name, redacted_url(url), len(tools))
            return len(tools)
        except Exception:
            await self._close_handle(handle)
            raise

    # ════════════════════════════════════════════════════════════════
    # Internal: JSON-RPC transport
    # ════════════════════════════════════════════════════════════════

    async def _send(
        self,
        handle: MCPServerHandle,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Any:
        """Send a JSON-RPC request and return the result.

        Args:
            timeout: Optional per-call override (seconds) for the response
                read.  Used by the stdio handshake to give ``npx`` cold
                starts enough time to fetch the package before the default
                read timeout fires.
        """
        request = _jsonrpc_request(method, params)
        raw = json.dumps(request) + "\n"
        handle.in_flight += 1
        try:
            if handle.transport == "stdio":
                return await self._send_stdio(handle, raw, timeout=timeout)
            if handle.transport == "streamable_http":
                return await self._send_streamable_http(handle, raw)
            return await self._send_sse(handle, raw)
        finally:
            handle.in_flight -= 1

    @staticmethod
    def _resolve_timeout(
        configured: Any,
        *,
        default: float,
        env_value: str | None = None,
        env_is_milliseconds: bool = False,
    ) -> float:
        """Resolve a positive timeout without letting malformed config leak resources."""
        value = configured
        if value is None and env_value:
            value = env_value
        try:
            seconds = float(value) if value is not None else default
            if env_value and configured is None and env_is_milliseconds:
                seconds /= 1000.0
            if seconds > 0:
                return seconds
        except (TypeError, ValueError):
            pass
        return default

    async def _drain_stderr(self, handle: MCPServerHandle, *, max_bytes: int = 2048) -> str:
        """Best-effort non-blocking read of a stdio server's stderr.

        Used by the handshake failure path so the user can see WHY an MCP
        server didn't respond (npm fetch failure, missing dependency, bad
        config, expired token) instead of an opaque empty error message.
        Returns up to ``max_bytes`` of whatever is buffered.  Never raises.
        """
        proc = getattr(handle, "process", None)
        if proc is None or not getattr(proc, "stderr", None):
            return ""
        try:
            stderr = proc.stderr
            # asyncio StreamReader: read() is a COROUTINE — the old sync
            # thread path str()'d the coroutine object itself, so failure
            # alerts showed "<coroutine object StreamReader.read at 0x…>"
            # instead of the server's actual error text. Await it directly.
            if asyncio.iscoroutinefunction(getattr(stderr, "read", None)):
                try:
                    data = await asyncio.wait_for(stderr.read(max_bytes), timeout=0.25)
                except TimeoutError:
                    return ""
                if isinstance(data, (bytes, bytearray)):
                    return bytes(data).decode("utf-8", errors="replace")
                return str(data or "")

            read_result: dict[str, str] = {"data": ""}

            def _sync_read() -> None:
                try:
                    if hasattr(stderr, "read1"):
                        data = stderr.read1(max_bytes)
                    else:
                        data = stderr.read(max_bytes)
                    if isinstance(data, bytes):
                        read_result["data"] = data.decode("utf-8", errors="replace")
                    elif data:
                        read_result["data"] = str(data)
                except Exception:
                    pass

            # ``read1`` on a pipe blocks until output arrives.  This is used
            # while reporting a failure, so diagnostics must never turn a
            # bounded handshake timeout into an unbounded hang.
            await asyncio.wait_for(asyncio.to_thread(_sync_read), timeout=0.25)
            return read_result["data"]
        except Exception:
            return ""

    @staticmethod
    async def _write_stdin(proc: Any, raw: str) -> None:
        """Write one JSON-RPC line to a stdio server's stdin and drain.

        A server whose process has ended refuses the write ("Broken pipe")
        or the read finds its stdout closed, whichever comes first (a race,
        2026-11-20): both are the server having exited, said as one."""
        try:
            proc.stdin.write(raw.encode())
            await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            code = getattr(proc, "returncode", None)
            ended = f" (exit code {code})" if code is not None else ""
            raise MCPBridgeError(f"The server's process ended{ended}: it closed stdin and stdout") from exc

    async def _notify(self, handle: MCPServerHandle, method: str, params: dict[str, Any]) -> None:
        """Send a JSON-RPC notification (no response expected)."""
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        raw = json.dumps(msg) + "\n"

        if handle.transport == "stdio":
            proc = handle.process
            if proc is None or proc.stdin is None:
                return
            # Bounded write: a server that stops reading stdin used to park
            # the call forever once the pipe buffer filled (the read side
            # was time-bounded; the write side was not) — audit L-30.
            try:
                async with asyncio.timeout(handle.timeout):
                    await self._write_stdin(proc, raw)
            except TimeoutError:
                raise MCPBridgeError(
                    f"Server '{handle.name}' is not reading stdin (write timeout)"
                )
        elif handle.transport == "sse" and handle.http is not None:
            await handle.http.post("/notifications", content=raw, headers={"Content-Type": "application/json"})
        elif handle.transport == "streamable_http" and handle.http is not None:
            # Streamable HTTP accepts notifications as POSTs that expect no
            # JSON-RPC result (HTTP 202). Best-effort.
            headers = {"Content-Type": "application/json"}
            if handle.session_id:
                headers["Mcp-Session-Id"] = handle.session_id
            try:
                await handle.http.post("", content=raw, headers=headers)
            except Exception as exc:  # noqa: BLE001
                logger.debug("[MCP] streamable_http notify failed for '%s': %s", handle.name, exc)

    async def _send_stdio(self, handle: MCPServerHandle, raw: str, *, timeout: float | None = None) -> Any:
        """Send a JSON-RPC message over stdio and read the response.

        Args:
            timeout: Optional per-call read timeout (seconds). Defaults to
                60s — the stdio handshake passes a longer value (90s by
                default, ``KAZMA_MCP_TIMEOUT_MS``) so ``npx`` cold starts
                that fetch packages on first run don't get killed mid-fetch.
        """
        proc = handle.process
        if proc is None or proc.stdin is None or proc.stdout is None:
            raise MCPBridgeError(f"stdio process '{handle.name}' not running")

        # stdio is a single bidirectional byte stream.  MCP responses can be
        # out of order, while this compact bridge does not keep an ID→future
        # reader.  Keep write+read as one transaction so concurrent tool calls
        # cannot consume one another's responses.
        read_timeout = timeout or handle.timeout
        async with handle.read_lock:
            try:
                # Bounded write (audit L-30): a hung server that stops
                # reading stdin must not park the call forever.
                # wait_for on Python 3.11 can swallow caller cancellation
                # racing with completed I/O. Keep deadlines in this task so
                # connection setup's cancellation cleanup always runs.
                async with asyncio.timeout(read_timeout):
                    await self._write_stdin(proc, raw)
                while True:
                    async with asyncio.timeout(read_timeout):
                        line = await proc.stdout.readline()
                    if not line:
                        handle.connected = False
                        retcode = proc.returncode
                        if retcode is not None:
                            stderr = ""
                            if proc.stderr:
                                try:
                                    stderr_bytes = await asyncio.wait_for(
                                        proc.stderr.read(4096), timeout=2.0
                                    )
                                    stderr = stderr_bytes.decode(errors="replace")
                                except TimeoutError:
                                    pass
                            raise MCPBridgeError(
                                f"Server '{handle.name}' exited with code {retcode}. "
                                f"stderr: {stderr[:500]}"
                            )
                        raise MCPBridgeError(
                            f"Server '{handle.name}' closed stdout (EOF)"
                        )
                    text = line.decode().strip()
                    try:
                        data = json.loads(text)
                    except json.JSONDecodeError:
                        return _jsonrpc_parse(text)
                    if (
                        isinstance(data, dict)
                        and "method" in data
                        and "result" not in data
                        and "error" not in data
                    ):
                        # Server-initiated request (sampling / roots / ping)
                        # while we wait for our JSON-RPC result.
                        if "id" in data:
                            reply = await self._reply_server_request(handle, data)
                            proc.stdin.write(reply.encode())
                            await proc.stdin.drain()
                        continue
                    return _jsonrpc_parse(text)
            except MCPBridgeError:
                raise
            except Exception as exc:
                # On read error, attempt to dump stderr and re-raise with diagnostic
                stderr_snippet = await self._drain_stderr(handle, max_bytes=2048)
                exc_s = str(exc)
                # Framing/limit failures leave stdout mid-message — mark dead so
                # the next call reconnects instead of failing instantly at 0ms.
                if (
                    "chunk exceed" in exc_s.lower()
                    or "separator is not found" in exc_s.lower()
                ):
                    logger.error(
                        "[MCP] stdio framing overflow for '%s' (raise KAZMA_MCP_STDIO_LIMIT "
                        "or avoid huge directory_tree). Marking disconnected.",
                        handle.name,
                    )
                # A timed-out/failed read leaves an unknown response in the
                # pipe.  Future requests cannot be correlated safely.
                handle.connected = False
                raise MCPBridgeError(
                    f"stdio read error for '{handle.name}': {exc}\nstderr: {stderr_snippet[:500]}"
                ) from exc

    async def _send_sse(self, handle: MCPServerHandle, raw: str) -> Any:
        """Send a JSON-RPC message over SSE and read the response."""
        if handle.http is None:
            raise MCPBridgeError(f"SSE client '{handle.name}' not initialized")

        try:
            resp = await handle.http.post(
                "/jsonrpc",
                content=raw,
                headers={"Content-Type": "application/json"},
            )
            resp.raise_for_status()
            return _jsonrpc_parse(resp.text)
        except httpx.HTTPError as exc:
            handle.connected = False
            detail = ""
            if isinstance(exc, httpx.HTTPStatusError):
                try:
                    detail = exc.response.text.strip().replace("\n", " ")[:400]
                except Exception:
                    pass
            suffix = f" — response: {detail}" if detail else ""
            raise MCPBridgeError(
                f"SSE request to '{handle.name}' failed: {exc}{suffix}"
            ) from exc

    # ── Streamable HTTP transport (MCP 2025-03-26 spec) ──────────────
    #
    # The Streamable HTTP transport uses a SINGLE POST endpoint. The server
    # responds with an SSE stream (text/event-stream) carrying JSON-RPC
    # messages as ``data:`` frames, or a plain JSON body for simple
    # responses. A server-assigned ``Mcp-Session-Id`` header (returned on
    # initialize) must be echoed on subsequent requests.

    async def _connect_streamable_http(self, name: str, cfg: dict[str, Any]) -> int:
        """Connect to an MCP server over the Streamable HTTP transport."""
        cfg = await asyncio.to_thread(self._with_secrets, name, cfg)  # vault reads (audit 2026-10-26 AUD-111)
        url = cfg.get("url", "")
        if not url:
            raise MCPBridgeError(f"Streamable HTTP server '{name}' requires a 'url'")

        headers = dict(cfg.get("headers", {}))
        headers.setdefault("Accept", "application/json, text/event-stream")
        timeout = self._resolve_timeout(cfg.get("timeout"), default=30.0)

        auth = cfg.get("auth", {})
        if auth.get("type") == "bearer" and auth.get("token"):
            headers["Authorization"] = "Bearer " + str(auth["token"])
        elif auth.get("type") == "header" and auth.get("name") and auth.get("value"):
            headers[auth["name"]] = auth["value"]

        # OAuth 2.1 (MCP authorization spec): when no static token is set,
        # reuse a stored OAuth token (auto-refreshed when expired). A static
        # token always wins so operators can pin a PAT when preferred.
        if "Authorization" not in headers:
            try:
                from kazma_core.mcp.oauth import get_valid_token

                oauth_token = await get_valid_token(name)
                if oauth_token:
                    headers["Authorization"] = f"Bearer {oauth_token}"
            except Exception as exc:  # noqa: BLE001
                logger.debug("[MCP] OAuth token lookup skipped for '%s': %s", name, exc)

        http = httpx.AsyncClient(
            base_url=url,
            headers=headers,
            timeout=timeout,
            verify=shared_ssl_context(),
        )

        handle = MCPServerHandle(
            name=name,
            transport="streamable_http",
            http=http,
            url=url,
        )

        # MCP handshake — initialize captures the session id from the response.
        try:
            from kazma_core.mcp.spec_client import client_initialize_params

            await self._send(
                handle,
                "initialize",
                client_initialize_params("2025-03-26"),
            )
            await self._notify(handle, "notifications/initialized", {})
        except Exception as exc:
            # MCP OAuth discovery: when the server answers 401 with a Bearer
            # resource_metadata challenge, remember it so the UI can offer an
            # OAuth login instead of a dead "401" message.
            resp = getattr(exc, "response", None)
            if resp is not None and getattr(resp, "status_code", None) == 401:
                www_auth = resp.headers.get("www-authenticate", "")
                if "bearer" in www_auth.lower():
                    self._oauth_challenges[name] = www_auth
            await http.aclose()
            raise MCPBridgeError(f"Handshake failed for '{name}': {exc}") from exc

        try:
            result = await self._send(handle, "tools/list", {})
            tools = result.get("tools", []) if isinstance(result, dict) else []
            if not isinstance(tools, list):
                raise MCPBridgeError("tools/list returned a non-list 'tools' field")
            handle.tools = tools
            handle.connected = True
            handle.trust = cfg.get("trust", "approval_required")

            self._servers[name] = handle
            logger.info(
                "[MCP] Connected to '%s' (streamable_http, url=%s, session=%s, tools=%d)",
                name, redacted_url(url), handle.session_id or "?", len(tools),
            )
            return len(tools)
        except Exception:
            await self._close_handle(handle)
            raise

    async def _send_streamable_http(self, handle: MCPServerHandle, raw: str) -> Any:
        """POST a JSON-RPC request to the streamable HTTP endpoint.

        Reads the response as either an SSE stream (collecting ``data:``
        frames until the JSON-RPC result) or a plain JSON body. Captures and
        stores the ``Mcp-Session-Id`` header for subsequent requests.
        """
        if handle.http is None:
            raise MCPBridgeError(f"Streamable HTTP client '{handle.name}' not initialized")

        headers = {"Content-Type": "application/json"}
        if handle.session_id:
            headers["Mcp-Session-Id"] = handle.session_id

        async with handle.read_lock:
            resp = await handle.http.post("", content=raw, headers=headers)
            # Persist the session id once we see it.
            sid = resp.headers.get("mcp-session-id")
            if sid and not handle.session_id:
                handle.session_id = sid
            resp.raise_for_status()

            ctype = (resp.headers.get("content-type") or "").lower()
            if "text/event-stream" in ctype:
                return self._parse_sse_stream(resp.text, handle)
            # Plain JSON response.
            return _jsonrpc_parse(resp.text)

    @staticmethod
    def _parse_sse_stream(body: str, handle: MCPServerHandle) -> Any:
        """Extract the JSON-RPC result from an SSE response body.

        Streamable HTTP may interleave notifications, pings, and the final
        result. We scan ``data:`` frames and return the first JSON-RPC object
        that carries a ``result`` or ``error`` for our request id.
        """
        import json as _json

        for chunk in body.split("\n\n"):
            data_lines = []
            for line in chunk.splitlines():
                if line.startswith("data:"):
                    data_lines.append(line[5:].strip())
            if not data_lines:
                continue
            try:
                payload = _json.loads("\n".join(data_lines))
            except _json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and ("result" in payload or "error" in payload):
                if "error" in payload:
                    err = payload["error"]
                    raise MCPBridgeError(
                        f"MCP error {err.get('code')}: {err.get('message', '')}"
                    )
                return payload.get("result")
        # No result frame found — return an empty result so callers degrade.
        return {}


# ══════════════════════════════════════════════════════════════════════════
# UnifiedToolExecutor — single execute() for local + MCP
# ══════════════════════════════════════════════════════════════════════════


class UnifiedToolExecutor:
    """Routes tool calls to LocalToolRegistry or AsyncMCPManager.

    The LangGraph tool_worker node calls ``execute(name, args)`` and this
    class transparently dispatches to the right backend:

      1. If ``name`` is in the local registry → execute locally.
      2. If ``name`` is an MCP tool → execute via MCP.
      3. Otherwise → return an error dict.

    Usage::

        local = LocalToolRegistry(include_builtins=True)
        mcp = AsyncMCPManager()
        await mcp.connect_from_config(config["mcp"]["servers"])

        executor = UnifiedToolExecutor(local=local, mcp=mcp)

        # Single merged schema list for the LLM
        defs = executor.get_tool_definitions()

        # Transparent execution
        result = await executor.execute("file_read", {"path": "/tmp"})
        result = await executor.execute("mcp_tool_name", {"arg": "val"})
    """

    def __init__(
        self,
        local: Any = None,
        mcp: AsyncMCPManager | None = None,
        rbac: Any = None,
    ) -> None:
        if mcp is None:
            # Always carry an MCP manager so callers can connect servers
            # after construction (e.g. KazmaAgent.connect_mcp_servers).
            mcp = AsyncMCPManager()
        self._local = local
        self._mcp = mcp
        set_active_mcp_manager(mcp)
        # Original configs (pre-rebind templates) for workspace rebind
        self._server_configs: dict[str, dict[str, Any]] = {}

        # Accepted for callers that still pass one; execute() asks it nothing
        # (see execute: the principal never came from a trusted source).
        self._rbac = rbac

    @property
    def mcp(self) -> AsyncMCPManager:
        """The underlying MCP manager.

        UnifiedToolExecutor delegates *some* MCP surface (is_server_connected,
        connect_server) but not all of it -- ``connect_from_config`` and
        ``connection_errors`` live only on the manager. A caller that needs
        those had to reach for ``_mcp``, and reaching for a private is how the
        reconnect supervisor was first wired to an object that silently
        answered "no errors, nothing connected" forever.
        """
        return self._mcp

    # ── MCP server lifecycle (delegates to AsyncMCPManager) ─────────

    async def connect_server(self, server_config: dict[str, Any]) -> int:
        """Connect a single MCP server and register its tools.

        The manager starts a workspace-bound server (filesystem MCP) on the
        active workspace (:meth:`AsyncMCPManager.connect_from_config`). The
        config is kept as given so Switch Repo can rebind it.
        """
        if self._mcp is None:
            return 0

        name = str(server_config.get("name") or "unnamed")
        # Kept without a resolved absolute path, for the rebind.
        self._server_configs[name] = dict(server_config)
        try:
            from kazma_core.workspace.mcp_rebind import install_mcp_workspace_rebind

            # Listener registration is thread-safe; successful handshakes,
            # rather than installation, record the verified roots.
            await asyncio.to_thread(install_mcp_workspace_rebind, self)
        except Exception as exc:  # noqa: BLE001 -- the server still connects
            logger.debug("[Unified] workspace MCP rebind not installed: %s", exc)

        return await self._mcp.connect_from_config([dict(server_config)])

    def list_servers(self) -> list[dict[str, Any]]:
        """Return status info for all managed MCP servers."""
        if self._mcp is None:
            return []
        return self._mcp.list_servers()

    # ── Unified schema list ─────────────────────────────────────────

    def get_tool_definitions(self) -> list[dict[str, Any]]:
        """Return a single merged list of OpenAI-format tool schemas.

        Local tools come first, then MCP tools.  The ``_mcp_server``
        internal key is stripped so the LLM sees a clean list.
        """
        defs: list[dict[str, Any]] = []

        # Local tools
        if self._local is not None:
            defs.extend(self._local.get_tool_definitions())

        # MCP tools (strip _mcp_server hint)
        if self._mcp is not None:
            defs.extend(self._mcp.get_clean_schemas())

        return defs

    # ── Unified execution ───────────────────────────────────────────

    @chaos_injection(InjectionTarget.TOOL_EXECUTOR)
    async def execute(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Execute a tool by name, routing to local or MCP.

        Routing priority:
          1. Local registry (in-process, fastest)
          2. MCP manager (subprocess or SSE)

        Args:
            tool_name: The tool name as it appears in the schema.
            arguments: Tool arguments dict.

        Returns:
            Dict with ``content`` (str) and ``is_error`` (bool).
        """
        if arguments is None:
            arguments = {}
        # The arguments are the tool's, whole (audit 2026-10-26 AUD-001). This
        # method popped "user_id", "division", "resource" and "action" as RBAC
        # context, so email_send(action="draft") reached the tool without its
        # action and sent the mail the human had approved as a draft. The RBAC
        # check those keys fed ran only when the MODEL named a user_id: an
        # authorization decided by model-written text, which protected nothing.

        try:
            from kazma_core.division_runtime import check_division_tool

            _div_err = await check_division_tool(tool_name)
            if _div_err:
                # Refused before effect: nothing ran (tool_loop_breaker).
                return {"content": _div_err, "is_error": True, "refused": True}
        except Exception:
            logger.debug("[Unified] division check skipped", exc_info=True)

        # ── Try local first ────────────────────────────────────────
        if self._local is not None:
            local_tool = self._local.get_tool(tool_name)
            if local_tool is not None:
                logger.debug("[Unified] Routing '%s' → local", tool_name)
                return await self._local.execute(tool_name, arguments)

        # ── Try MCP ────────────────────────────────────────────────
        if self._mcp is not None and self._mcp.is_mcp_tool(tool_name):
            # An MCP server's tool is a host tool (Spaces S1-20): the server
            # is a command Kazma runs as itself, for every space.
            from kazma_core.spaces.scope import spaces_enforced

            if spaces_enforced():
                from kazma_core.spaces.tools import tool_refusal

                refusal = await asyncio.to_thread(tool_refusal, tool_name)
                if refusal is not None:
                    return {"content": refusal, "is_error": True, "refused": True}
            server_name = self._mcp.get_server_for_tool(tool_name)
            if server_name:
                # ── HITL gate for MCP tools ──────────────────────────
                # MCP tools are runtime-discovered. A read-shaped name is not
                # an approval. Skip the bus only when this call was actually
                # approved (``_hitl_approved_ctx``, YOLO, or a thread grant)
                # or the operator allowlisted the name. The graph-authority
                # flag is set for the whole turn and is not that approval.
                # Skip if the server is explicitly trusted (trust: trusted).
                # We NEVER trust _hitl_approved from LLM args (prompt-injection
                # risk); only the ContextVar set after interrupt() is honored.
                arguments.pop("_hitl_approved", None)
                try:
                    from kazma_core.agent.tool_hooks import apply_pre_tool_hooks

                    _denied, arguments = await apply_pre_tool_hooks(tool_name, arguments)
                    if _denied is not None:
                        if isinstance(_denied, dict):
                            _denied.setdefault("refused", True)
                        return _denied
                except Exception:
                    logger.debug("[Unified] pre-tool hook failed", exc_info=True)
                from kazma_core.agent.tool_registry import _hitl_approved_ctx, claim_call_authority

                # This call's approval only (SW-S01): never the work it starts.
                # The hook has already produced the final MCP arguments, so a
                # rewrite invalidates the graph approval and reaches the bus.
                _hitl_already_approved = claim_call_authority(
                    _hitl_approved_ctx, tool_name, arguments
                )
                _unasked_by: str | None = None
                _tid = ""
                if not _hitl_already_approved:
                    try:
                        from kazma_core.safety.hitl import get_current_thread_id, standing_approval

                        _tid = get_current_thread_id() or ""
                        # YOLO, a task grant, and a per-tool grant are
                        # recorded approvals of this call. The graph-authority
                        # flag is not: it is set for the whole tool-worker
                        # turn, including tools the graph never asked about.
                        # The grants are settings reads (audit 2026-10-26 AUD-111).
                        if _tid:
                            _unasked_by = await asyncio.to_thread(standing_approval, _tid, tool_name)
                        if _unasked_by:
                            _hitl_already_approved = True
                    except Exception:
                        logger.debug("[Unified] approval-grant check skipped", exc_info=True)
                # Outside the admin's personal space a server's tool asks
                # whatever its trust or the allowlist say (2026-12,
                # ``spaces.tools.mcp_asks_here``).
                from kazma_core.spaces.tools import mcp_asks_here

                _asks_here = mcp_asks_here(tool_name)
                _server_trusted = (
                    not _asks_here
                    and self._mcp.get_server_trust(server_name) == "trusted"
                    and not mcp_leaf_is_credential_shaped(tool_name)
                )
                _allowlisted = not _asks_here and mcp_safe_allowlisted(tool_name)
                if _unasked_by and not _server_trusted and not _allowlisted:
                    # A card would have asked: the standing approval skipped it.
                    from kazma_core.safety.unasked import note_ran_without_asking

                    note_ran_without_asking(tool_name, _tid, _unasked_by)
                if not _hitl_already_approved and not _server_trusted:
                    # The server picks the name. A read-shaped name
                    # (``read_env``, ``get_ssh_key``) used to run on a chat
                    # turn because the turn-wide graph-authority flag cleared
                    # this gate after ``requires_approval`` had trusted the
                    # classifier. Allowlist is the only name-based skip.
                    # Production mode does not add names to it.
                    _tier = classify_mcp_tool(tool_name)
                    logger.debug(
                        "[MCP] %s classified %s — HITL unless allowlisted "
                        "or this call was approved",
                        tool_name,
                        _tier,
                    )
                    force_hitl = not _allowlisted
                    if force_hitl:
                        try:
                            import json as _json

                            from kazma_core.swarm.safety import get_safety

                            safety = get_safety()
                            if safety.enabled:
                                # force_danger=True: MCP tool names (write_file,
                                # run_command, …) are not in the static
                                # _EXTENDED_DANGER set (file_write, shell_exec).
                                approved = await safety.check(
                                    tool_name=tool_name,
                                    # The id is minted by check(), never read
                                    # from the arguments (Swarm audit SW-S02);
                                    # the card bounds the arguments (SW-S03).
                                    tool_args=_json.dumps(arguments, default=str),
                                    worker_name=f"mcp:{server_name}",
                                    force_danger=True,
                                )
                                if not approved:
                                    return {
                                        "content": f"MCP tool '{tool_name}' denied by HITL approval gate.",
                                        "is_error": True,
                                        "refused": True,
                                    }
                        except Exception as _e:
                            logger.debug("Safety check failed for MCP tool %s: %s", tool_name, _e)
                            return {
                                "content": f"MCP tool '{tool_name}' blocked — SafetyMiddleware unavailable.",
                                "is_error": True,
                                "refused": True,
                            }

                logger.debug("[Unified] Routing '%s' → MCP server '%s'", tool_name, server_name)
                from kazma_core.agent.dispatch_effects import note_effect_invocation

                note_effect_invocation(tool_name)
                _mcp_result = await self._mcp.execute_mcp_tool(server_name, tool_name, arguments)
                _was_error = bool(_mcp_result.get("is_error"))
                try:
                    from kazma_core.agent.tool_hooks import apply_post_tool_hooks

                    _mcp_result = await apply_post_tool_hooks(tool_name, arguments, _mcp_result)
                except Exception:
                    logger.debug("[Unified] post-tool hook failed", exc_info=True)
                if _was_error or _mcp_result.get("is_error"):
                    from kazma_core.safety.side_effects import is_read_only

                    _mutating = not is_read_only(tool_name)
                    if _mutating:
                        # A server error does not prove its write never happened.
                        # Keep this fact even if an output hook rewrites the error.
                        _mcp_result["effect_uncertain"] = True
                return _mcp_result

        # ── Not found ──────────────────────────────────────────────
        available_local = []
        available_mcp = []
        if self._local is not None:
            available_local = [t["name"] for t in self._local.list_tools()]
        if self._mcp is not None:
            available_mcp = list(self._mcp.get_tool_server_map().keys())

        all_available = available_local + available_mcp
        return {
            "content": f"Tool '{tool_name}' not found. Available: {all_available[:20]}",
            "is_error": True,
            "refused": True,
        }

    # ── Introspection ───────────────────────────────────────────────

    def list_all_tools(self) -> list[dict[str, str]]:
        """List all tools from both backends."""
        tools: list[dict[str, str]] = []
        if self._local is not None:
            for t in self._local.list_tools():
                tools.append({**t, "backend": "local"})
        if self._mcp is not None:
            for server in self._mcp.list_servers():
                for tool_name in self._mcp.get_tool_server_map():
                    if self._mcp.get_server_for_tool(tool_name) == server["name"]:
                        tools.append(
                            {
                                "name": tool_name,
                                "description": "",
                                "category": "mcp",
                                "backend": f"mcp:{server['name']}",
                            }
                        )
        return tools

    @property
    def connected(self) -> bool:
        """True if at least one backend has tools."""
        has_local = self._local is not None and self._local.tool_count > 0
        has_mcp = self._mcp is not None and any(s["connected"] for s in self._mcp.list_servers())
        return has_local or has_mcp

    @property
    def tool_count(self) -> int:
        """Total number of tools across both backends."""
        count = 0
        if self._local is not None:
            count += self._local.tool_count
        if self._mcp is not None:
            count += len(self._mcp.get_tool_server_map())
        return count

    def list_tools(self) -> list[dict[str, str]]:
        """Return a merged summary of every tool (local + MCP).

        Each entry has ``name``, ``description``, ``category`` and ``server``
        keys so callers (e.g. the MCP settings UI) can render the full tool
        inventory through this single public method.
        """
        tools: list[dict[str, str]] = []
        if self._local is not None:
            for t in self._local.list_tools():
                entry = dict(t)
                entry.setdefault("category", "local")
                entry["server"] = "local"
                tools.append(entry)
        if self._mcp is not None:
            for tool_name, server_name in self._mcp.get_tool_server_map().items():
                description = ""
                for handle in self._mcp._servers.values():
                    if handle.name != server_name:
                        continue
                    raw_tool_name = tool_name.removeprefix(
                        f"mcp__{server_name}__"
                    )
                    for tool in handle.tools:
                        if (
                            isinstance(tool, dict)
                            and tool.get("name") == raw_tool_name
                        ):
                            description = tool.get("description", "")
                            break
                    break
                tools.append(
                    {
                        "name": tool_name,
                        "description": description[:120],
                        "category": "mcp",
                        "server": server_name,
                    }
                )
        return tools

    def get_mcp_tools_for_server(self, server_name: str) -> list[dict[str, str]]:
        """Return ``[{name, description}]`` for the tools of a specific MCP server.

        Replaces the previous direct ``agent.tools._tools.values()`` access
        from the UI layer.
        """
        tools: list[dict[str, str]] = []
        if self._mcp is None:
            return tools
        for handle in self._mcp._servers.values():
            if handle.name != server_name:
                continue
            for tool in handle.tools:
                tools.append(
                    {
                        "name": tool.get("name", ""),
                        "description": tool.get("description", ""),
                    }
                )
        return tools

    def is_server_connected(self, name: str) -> bool:
        """Return True if an MCP server with ``name`` is currently connected."""
        if self._mcp is None:
            return False
        return any(s["name"] == name and s["connected"] for s in self._mcp.list_servers())

    async def disconnect_server(self, name: str, *, forget_config: bool = True) -> bool:
        """Disconnect a single MCP server by name.

        Returns True if a server was disconnected.
        """
        if self._mcp is None:
            return False
        disconnected = await self._mcp.disconnect_server(name)
        if forget_config:
            # A manually stopped/deleted workspace-bound server must not be
            # resurrected by the next workspace-switch rebind event.
            self._server_configs.pop(name, None)
        return disconnected

    async def disconnect_all(self) -> None:
        """Shutdown all backends."""
        if self._mcp is not None:
            await self._mcp.shutdown()
        self._server_configs.clear()
        # Local registry needs no cleanup
