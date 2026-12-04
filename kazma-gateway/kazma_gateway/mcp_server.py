"""Kazma IDE MCP Server — stdio-based JSON-RPC server for IDE integration.

Exposes code-search, file read/write, and test-running tools via the
Model Context Protocol so VS Code (or any MCP-capable IDE) can delegate
to a local Kazma agent.

Usage:
    python -m kazma_gateway.mcp_server          # stdio mode (default)
    from kazma_gateway.mcp_server import MCPServer
    server = MCPServer(root="/path/to/project")
    await server.run(reader, writer)

Config in kazma.yaml:
    mcp:
      ide_server:
        enabled: true
        root: .               # project root (defaults to cwd)
        max_file_size: 1048576 # 1 MB read limit

Security (post-audit / S0):
  - Danger tools (write_file, run_tests) ALWAYS require KAZMA_SECRET in env and
    matching ``_secret`` in tool arguments (fail-closed when secret unset).
  - Names map via MCP_TOOL_TO_SAFETY (write_file → file_write) before SafetyMiddleware.
  - Danger tools also route through SafetyMiddleware.check_sync() (fail-closed bus).
  - No full graph interrupt on stdio; use bus adapters for HITL UX.
  - Disable server with KAZMA_MCP_IDE_ENABLED=false.

Scope note (2026-09-11): this is the **narrow IDE** MCP server — seven
hand-written tools, shared-secret auth, ``check_sync()`` (which can only
block, never approve). ``kazma_core.mcp.server`` (``kazma mcp``) is the
**general** one: the whole tool registry routed through
``LocalToolRegistry.execute()``, where the async HITL path can actually queue
a call for operator approval instead of refusing it. Pick this module for an
IDE that wants a fixed, secret-gated file/test surface; pick that one to give
an arbitrary MCP client Kazma's tools behind the real gate.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from kazma_core.security.secret_compare import same_secret

logger = logging.getLogger("kazma.mcp.ide_server")

__all__ = [
    "DISPATCH",
    "MCPServer",
    "MCPRequest",
    "MCP_TOOL_TO_SAFETY",
    "TOOL_MAP",
    "TOOLS",
    "main",
    "make_error",
    "make_response",
    "parse_request",
]

# ═══════════════════════════════════════════════════════════════════
# Tool definitions
# ═══════════════════════════════════════════════════════════════════

TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_code",
        "description": "Search for a pattern in project files. Returns matching lines with file paths and line numbers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Regex pattern to search for",
                },
                "glob": {
                    "type": "string",
                    "description": "File glob filter (e.g. '*.py')",
                },
            },
            "required": ["pattern"],
        },
    },
    {
        "name": "read_file",
        "description": "Read the contents of a file. Returns the file text with line numbers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative or absolute file path",
                },
                "offset": {
                    "type": "integer",
                    "description": "Line number to start from (1-indexed)",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max lines to read",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Write content to a file. Creates parent directories if needed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative or absolute file path",
                },
                "content": {
                    "type": "string",
                    "description": "Content to write",
                },
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "run_tests",
        "description": "Run pytest on the project. Returns stdout/stderr and exit code.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Test path or file (default: tests/)",
                },
                "keyword": {
                    "type": "string",
                    "description": "-k expression for pytest",
                },
                "verbose": {
                    "type": "boolean",
                    "description": "Run with -v flag",
                },
            },
        },
    },
    {
        "name": "list_files",
        "description": "List files and directories in the workspace. Returns names with type (file/dir).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Directory path relative to workspace root (default: root)",
                },
            },
        },
    },
    {
        "name": "run_command",
        "description": "Run a shell command in the workspace (scoped + HITL-gated). Use for builds, linters, etc.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Shell command to execute",
                },
            },
            "required": ["command"],
        },
    },
    {
        "name": "git_status",
        "description": "Get the git repository status: current branch and changed files.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]

TOOL_MAP = {t["name"]: t for t in TOOLS}

# Map MCP tool names to safety danger tool names for HITL gating
MCP_TOOL_TO_SAFETY = {
    "search_code": "file_search",
    "read_file": "file_read",
    "write_file": "file_write",
    "run_tests": "run_unit_tests",
    "list_files": "file_list",
    "run_command": "shell_exec",
    "git_status": "file_read",
}

# ═══════════════════════════════════════════════════════════════════
# Tool implementations
# ═══════════════════════════════════════════════════════════════════


def _run_sync(coro):
    """Run a coroutine synchronously, creating a fresh loop when needed.

    asyncio.get_event_loop() fails with RuntimeError when no current loop
    exists (e.g. after pytest async tests tear down their loops). Use
    asyncio.run() which always creates a fresh loop.
    """
    return asyncio.run(coro)


def _resolve(root: Path, p: str, *, write: bool = False) -> Path:
    """Resolve a path relative to root, preventing escape. Kazma's own stores
    and secret files are refused; with *write*, its configuration too."""
    root_resolved = root.resolve()
    target = (root / p).resolve() if not os.path.isabs(p) else Path(p).resolve()
    # Use relative_to() instead of str.startswith() to avoid prefix bypass
    # (e.g. /home/user/project-evil starts with /home/user/project)
    try:
        target.relative_to(root_resolved)
    except ValueError:
        raise PermissionError(f"Path {p} escapes project root")
    # Inside the project too: Kazma's own stores and secret files are opened
    # by no door (store_registry.is_kazma_store); the project can be the
    # install folder (2026-11-26, tests/test_ide_reads_refuse_kazma_files.py).
    from kazma_core.store_registry import is_kazma_store, store_refusal

    if is_kazma_store(target, write=write):
        raise PermissionError(store_refusal(target, door="the IDE server"))
    if write:
        # Nor a write into Kazma's own install (safety/install_edits): the
        # write tool it hands the file to refuses it too.
        from kazma_core.safety.install_edits import install_refusal

        refused = install_refusal(target, door="the IDE server", before_card=True, chat=False,
                                  tool="file_write")
        if refused:
            raise PermissionError(refused)
    return target


def _tool_search_code(root: Path, args: dict[str, Any]) -> str:
    """Search for regex pattern in project files."""
    import re

    pattern = args["pattern"]
    glob = args.get("glob")
    # Validate regex complexity to prevent ReDoS
    if len(pattern) > 500:
        return "Error: pattern too long (max 500 chars)"
    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except re.error as e:
        return f"Error: invalid regex: {e}"
    matches: list[str] = []

    # The glob is the client's: `../**/.env` walked out of the project, and
    # the result's relative_to(root) is lexical, so it passed (audit
    # 2026-10-26 AUD-087). Refuse a glob that leaves the root, and keep only
    # files that resolve inside it (a link inside the project can point out).
    if glob and (os.path.isabs(glob) or ".." in Path(glob).parts or glob.startswith(("/", "\\"))):
        return "Error: glob must stay inside the project root (no '..' or absolute paths)"
    from kazma_core.store_registry import is_kazma_store

    root_resolved = root.resolve()
    search_files = root.rglob(glob) if glob else root.rglob("*")
    for fpath in search_files:
        if not fpath.is_file():
            continue
        try:
            fpath.resolve().relative_to(root_resolved)
        except (OSError, ValueError):
            continue
        # Kazma's own stores and secret files are searched by no door.
        if is_kazma_store(fpath):
            continue
        # Skip binary / large files
        if fpath.stat().st_size > 1_000_000:
            continue
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if regex.search(line):
                rel = fpath.relative_to(root)
                matches.append(f"{rel}:{i}: {line.rstrip()}")
            if len(matches) >= 50:
                break
        if len(matches) >= 50:
            break

    if not matches:
        return "No matches found."
    return "\n".join(matches)


def _tool_read_file(root: Path, args: dict[str, Any]) -> str:
    """Read a file with optional offset/limit."""
    fpath = _resolve(root, args["path"])
    if not fpath.exists():
        return f"Error: file not found: {args['path']}"
    if not fpath.is_file():
        return f"Error: not a file: {args['path']}"
    if fpath.stat().st_size > 1_048_576:
        return "Error: file exceeds 1 MB read limit"

    lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
    offset = max(args.get("offset", 1), 1)
    limit = args.get("limit", 500)
    slice_ = lines[offset - 1 : offset - 1 + limit]

    numbered = [f"{offset + i}|{line}" for i, line in enumerate(slice_)]
    return "\n".join(numbered) if numbered else "(empty file)"


def _tool_write_file(root: Path, args: dict[str, Any]) -> str:
    """Write content to a file via IdeService (HITL-gated).

    The path is resolved against *root* with escape prevention (_resolve).
    Previously the raw path went straight to IdeService, so relative paths
    resolved against the process CWD and the documented root confinement
    (including the ../../ traversal block) never fired (2026-08-15 audit).
    """

    from kazma_core.ide import get_ide_service

    target = _resolve(root, args["path"], write=True)

    async def _run() -> str:
        svc = get_ide_service()
        res = await svc.write_file(str(target), args["content"])
        if not res["ok"]:
            return res.get("error", "Write failed (approval may be required)")
        return res.get("output", f"Wrote {target}")

    return _run_sync(_run())


def _tool_run_tests(root: Path, args: dict[str, Any]) -> str:
    """Run pytest via IdeService.run (HITL-gated shell_exec)."""

    from kazma_core.ide import get_ide_service

    test_path = str(_resolve(root, args.get("path", "tests/")))

    async def _run() -> str:
        svc = get_ide_service()
        # `pytest`, not `{sys.executable} -m pytest`.
        #
        # shell_exec blocks interpreters outright ("NO interpreters
        # (python/node/bash/sh) — those are RCE vectors even after a single
        # HITL approval"), so the `-m` form was refused by policy on every
        # platform and could never have worked. `pytest` is in the allowlist
        # precisely so this call has a legal spelling.
        #
        # Every interpolated value is quoted. These are filesystem paths and
        # a user-supplied -k expression going into a string that is then
        # tokenised; unquoted, a path with a space split into two arguments
        # and a keyword could introduce its own.
        cmd = f"pytest {shlex.quote(test_path)}"
        if args.get("keyword"):
            cmd += f" -k {shlex.quote(str(args['keyword']))}"
        if args.get("verbose"):
            cmd += " -v"
        cmd += " --tb=short -q"
        res = await svc.run(cmd, timeout=120)
        if not res["ok"]:
            return res.get("error", "Tests failed (approval may be required)")
        return res.get("output", "(no output)")

    return _run_sync(_run())


def _tool_list_files(root: Path, args: dict[str, Any]) -> str:
    """List files/directories under this server's root via the IdeService."""

    from kazma_core.ide import get_ide_service

    async def _run() -> str:
        svc = get_ide_service()
        res = await svc.list_path(args.get("path", ""))
        if not res["ok"]:
            return res.get("error", "List failed")
        entries = res.get("entries", [])
        if not entries:
            return "(empty)"
        return "\n".join(
            f"{'📁' if e['is_dir'] else '📄'} {e['name']}" for e in entries
        )

    return _run_sync(_run())


def _tool_run_command(root: Path, args: dict[str, Any]) -> str:
    """Run a shell command in the workspace (HITL-gated via IdeService)."""

    from kazma_core.ide import get_ide_service

    async def _run() -> str:
        svc = get_ide_service()
        res = await svc.run(args["command"])
        if not res["ok"]:
            return res.get("error", "Command failed")
        return res.get("output", "(no output)")

    return _run_sync(_run())


def _tool_git_status(root: Path, args: dict[str, Any]) -> str:
    """Get git status via the IdeService."""

    from kazma_core.ide import get_ide_service

    async def _run() -> str:
        svc = get_ide_service()
        res = await svc.git("status --short")
        if not res["ok"]:
            return res.get("error", "git status failed")
        return res.get("output", "(clean)")

    return _run_sync(_run())


DISPATCH = {
    "search_code": _tool_search_code,
    "read_file": _tool_read_file,
    "write_file": _tool_write_file,
    "run_tests": _tool_run_tests,
    "list_files": _tool_list_files,
    "run_command": _tool_run_command,
    "git_status": _tool_git_status,
}

# ═══════════════════════════════════════════════════════════════════
# JSON-RPC protocol
# ═══════════════════════════════════════════════════════════════════


@dataclass
class MCPRequest:
    """Parsed JSON-RPC request."""

    jsonrpc: str
    method: str
    id: int | str | None = None
    params: dict[str, Any] = field(default_factory=dict)


def parse_request(line: str) -> MCPRequest:
    """Parse a JSON-RPC 2.0 request from a single line."""
    data = json.loads(line)
    if data.get("jsonrpc") != "2.0":
        raise ValueError("Invalid JSON-RPC version")
    return MCPRequest(
        jsonrpc=data["jsonrpc"],
        method=data["method"],
        id=data.get("id"),
        params=data.get("params", {}),
    )


def make_response(req_id: int | str | None, result: Any) -> str:
    """Build a JSON-RPC success response."""
    return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result})


def make_error(req_id: int | str | None, code: int, message: str) -> str:
    """Build a JSON-RPC error response."""
    return json.dumps(
        {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}
    )


# ═══════════════════════════════════════════════════════════════════
# MCP Server
# ═══════════════════════════════════════════════════════════════════


class MCPServer:
    """Stdio-based MCP server for IDE integration."""

    def __init__(self, root: str | Path = ".", max_file_size: int = 1_048_576):
        self.root = Path(root).resolve()
        self.max_file_size = max_file_size
        self._running = False

    def handle_request(self, line: str) -> str | None:
        """Process a single JSON-RPC line. Returns response string or None for notifications."""
        try:
            req = parse_request(line)
        except (json.JSONDecodeError, ValueError, KeyError) as exc:
            return make_error(None, -32700, f"Parse error: {exc}")

        # Notifications (no id) get no response
        if req.id is None:
            return None

        if req.method == "initialize":
            return make_response(req.id, self._handle_initialize(req.params))
        if req.method == "tools/list":
            return make_response(req.id, self._handle_tools_list())
        if req.method == "tools/call":
            return self._handle_tools_call(req.id, req.params)
        if req.method == "shutdown":
            self._running = False
            return make_response(req.id, None)

        return make_error(req.id, -32601, f"Method not found: {req.method}")

    def _handle_initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        """Handle MCP initialize handshake."""
        return {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "kazma-ide", "version": "0.1.0"},
        }

    def _handle_tools_list(self) -> dict[str, Any]:
        """Return available tools."""
        return {"tools": TOOLS}

    def _handle_tools_call(self, req_id: int | str, params: dict[str, Any]) -> str:
        """Execute a tool and return the result."""
        tool_name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict):
            return make_error(req_id, -32602, "Tool arguments must be an object")
        arguments = dict(arguments)

        if tool_name not in DISPATCH:
            return make_error(req_id, -32602, f"Unknown tool: {tool_name}")

        # PHASE 1: Strict KAZMA_SECRET enforcement, compared in constant time.
        # Route danger tools (write_file, run_tests) through SafetyMiddleware.check_sync().
        # Activation controlled by env KAZMA_MCP_IDE_ENABLED (maps to mcp.ide_server.enabled).
        mcp_enabled = os.environ.get("KAZMA_MCP_IDE_ENABLED", "true").lower() in ("1", "true", "yes")
        if not mcp_enabled:
            return make_error(req_id, -32603, "MCP IDE server is disabled via configuration")

        # Map MCP tool names to safety danger tool names
        from kazma_core.safety.hitl import get_tool_tier

        safety_tool_name = MCP_TOOL_TO_SAFETY.get(tool_name, tool_name)
        # Secret authentication is independent of standing HITL grants.
        # Unknown names default to danger in the canonical tier registry.
        is_danger_tool = get_tool_tier(safety_tool_name) != "read"

        # Strict KAZMA_SECRET enforcement: require secret for ALL danger tools
        kazma_secret = os.environ.get("KAZMA_SECRET", "").strip()
        if is_danger_tool:
            # Fail-closed: require secret for danger tools
            if not kazma_secret:
                return make_error(req_id, -32603, "KAZMA_SECRET required for danger tool (set env KAZMA_SECRET)")
            provided = ""
            if isinstance(arguments, dict):
                provided = arguments.pop("_secret", "") or ""
            if not isinstance(provided, str):
                provided = str(provided)
            if not same_secret(provided, kazma_secret):
                return make_error(req_id, -32603, "Invalid KAZMA_SECRET for danger tool")

        # Safety middleware gate (fail-closed bus gate)
        if is_danger_tool:
            try:
                from kazma_core.swarm.safety import get_safety
                safety = get_safety()
                if getattr(safety, "enabled", True) and safety.is_danger_tool(safety_tool_name):
                    if not safety.check_sync(safety_tool_name):
                        return make_error(req_id, -32603, f"MCP danger tool '{tool_name}' blocked by safety (HITL required)")
            except Exception as _safety_exc:
                logger.debug("MCP safety gate unavailable: %s", _safety_exc)
                # Fail closed if secret was required but safety unavailable
                return make_error(req_id, -32603, "Safety gate unavailable for privileged MCP tool")

        try:
            # Pin THIS server's root for the whole tool call.
            #
            # `MCPServer(root=...)` is documented as confinement, and until now
            # it was not. Every tool here dispatches through `IdeService`,
            # whose `root` is a property that re-resolves from the process-wide
            # active workspace on every access — and four of these tools called
            # `svc.refresh_root()` to adopt it explicitly. So `list_files`,
            # `run_command` and `git_status` ignored the `root` parameter
            # entirely (it was an unused argument), while `read_file`,
            # `write_file` and `run_tests` resolved the path against `root` and
            # then handed it to a service rooted somewhere else. Two
            # confinement tests were marked xfail over this and shipped that
            # way — a broken isolation contract with a green test next to it.
            #
            # `pin_workspace_path` puts the root at precedence 1 of
            # `resolve_active_root`, the same rung the swarm's per-task
            # `workspace_scope` uses, so IdeService resolves to it by its own
            # normal rules. A parallel check inside this module would have been
            # the second precedence ladder that `_resolve_workspace_root`
            # exists to prevent.
            from kazma_core.ide.workspace_scope import (
                pin_workspace_path,
                reset_workspace_path,
            )

            _ws_token = pin_workspace_path(self.root)
            try:
                result = DISPATCH[tool_name](self.root, arguments)
            finally:
                reset_workspace_path(_ws_token)
            return make_response(
                req_id,
                {"content": [{"type": "text", "text": result}], "isError": False},
            )
        except PermissionError as exc:
            return make_response(
                req_id,
                {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            )
        except Exception as exc:
            logger.exception("Tool %s failed", tool_name)
            return make_response(
                req_id,
                {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            )

    async def run(
        self,
        reader: asyncio.StreamReader | None = None,
        writer: asyncio.StreamWriter | None = None,
    ) -> None:
        """Run the server loop reading from stdin (or provided streams)."""
        self._running = True

        if reader is None:
            protocol = asyncio.StreamReaderProtocol(asyncio.StreamReader())
            transport, _ = await asyncio.get_event_loop().connect_read_pipe(
                lambda: protocol, sys.stdin
            )
            reader = protocol._stream_reader  # type: ignore[attr-defined]
        if writer is None:
            transport, protocol = await asyncio.get_event_loop().connect_write_pipe(
                asyncio.streams.FlowControlMixin, sys.stdout
            )
            writer = asyncio.StreamWriter(transport, protocol, None, asyncio.get_event_loop())  # type: ignore[arg-type]

        while self._running:
            line = await reader.readline()
            if not line:
                break  # stdin closed
            text = line.decode("utf-8").strip()
            if not text:
                continue

            response = self.handle_request(text)
            if response is not None:
                writer.write((response + "\n").encode("utf-8"))
                await writer.drain()

    def run_sync(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        """Synchronous blocking run — reads line by line from stdin."""
        self._running = True
        inp = stdin or sys.stdin
        out = stdout or sys.stdout

        for line in inp:
            text = line.strip()
            if not text:
                continue
            response = self.handle_request(text)
            if response is not None:
                out.write(response + "\n")
                out.flush()

        self._running = False


# ═══════════════════════════════════════════════════════════════════
# CLI entrypoint
# ═══════════════════════════════════════════════════════════════════


def main() -> None:
    """Run the MCP server on stdio."""
    import argparse

    parser = argparse.ArgumentParser(description="Kazma IDE MCP Server")
    parser.add_argument("--root", default=".", help="Project root directory")
    parser.add_argument(
        "--max-file-size", type=int, default=1_048_576, help="Max file read size in bytes"
    )
    args = parser.parse_args()

    from kazma_core.logging_config import StdStreamHandler
    logging.basicConfig(level=logging.INFO, handlers=[StdStreamHandler("stderr")])

    server = MCPServer(root=args.root, max_file_size=args.max_file_size)
    logger.info("Kazma IDE MCP server starting (root=%s)", server.root)
    server.run_sync()


if __name__ == "__main__":
    main()
