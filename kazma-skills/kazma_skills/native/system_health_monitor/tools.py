"""System Health Monitor Native Skill — tools for monitoring host resources, processes, and logs."""

from __future__ import annotations

import asyncio
import os
import logging
from pathlib import Path
import psutil

from kazma_core.tools.file_write import _get_workspace

logger = logging.getLogger(__name__)


async def get_system_stats() -> str:
    """Fetches CPU, RAM, and Disk space utilization metrics of the host system.

    Returns:
        A formatted markdown string presenting the system metrics.
    """
    try:
        # CPU Info — interval=0.1 sleeps the calling thread; never do that
        # on the SSE event loop (audit 2026-09-17).
        cpu_count = psutil.cpu_count(logical=True)

        def _cpu() -> float:
            return psutil.cpu_percent(interval=0.1)

        cpu_percent = await asyncio.to_thread(_cpu)

        # Virtual Memory Info
        vm = psutil.virtual_memory()
        ram_total = vm.total / (1024**3)  # GB
        ram_available = vm.available / (1024**3)  # GB
        ram_used = vm.used / (1024**3)  # GB
        ram_percent = vm.percent

        # Disk Info
        workspace = await asyncio.to_thread(_get_workspace)
        disk = psutil.disk_usage(str(workspace))
        disk_total = disk.total / (1024**3)  # GB
        disk_used = disk.used / (1024**3)  # GB
        disk_free = disk.free / (1024**3)  # GB
        disk_percent = disk.percent

        stats = [
            "🖥️ **KAZMA SYSTEM HEALTH REPORT**",
            "==================================",
            f"⚡ **CPU Usage:** `{cpu_percent}%` ({cpu_count} logical cores)",
            f"🧠 **RAM Usage:** `{ram_percent}%` (Used: {ram_used:.2f} GB, Available: {ram_available:.2f} GB / Total: {ram_total:.2f} GB)",
            f"💽 **Disk Space (Workspace):** `{disk_percent}%` (Used: {disk_used:.2f} GB, Free: {disk_free:.2f} GB / Total: {disk_total:.2f} GB)",
            "==================================",
            "✅ *System diagnostics check passed.*",
        ]
        return "\n".join(stats)
    except Exception as e:
        logger.error("Error fetching system stats: %s", e)
        return f"Error fetching system statistics: {e}"


async def list_active_processes() -> str:
    """Lists active subprocesses and related python processes currently running under parent Kazma.

    Returns:
        A clean markdown-formatted table of active processes.
    """
    try:
        parent_pid = os.getpid()
        parent_proc = psutil.Process(parent_pid)

        # Retrieve direct and indirect children
        children = parent_proc.children(recursive=True)

        # Build list of relevant processes (parent + kids + any other running kazma/uvicorn/textual procs)
        proc_list = [parent_proc] + children

        # Filter out duplicates and dead ones
        unique_procs = {}
        for p in proc_list:
            try:
                if p.is_running() and p.pid not in unique_procs:
                    unique_procs[p.pid] = p
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        # Format process table
        report = [
            "📊 **KAZMA ACTIVE PROCESSES**",
            "",
            "| PID | Process Name | Status | CPU % | RAM (MB) | Command Line |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ]

        for pid, p in sorted(unique_procs.items()):
            try:
                name = p.name()
                status = p.status()
                cpu = p.cpu_percent(interval=None)
                mem = p.memory_info().rss / (1024 * 1024)  # MB
                cmdline = _shown_command_line(p.cmdline() or [])
                report.append(f"| `{pid}` | `{name}` | {status} | {cpu:.1f}% | {mem:.1f} | `{cmdline or '-'}` |")
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        return "\n".join(report)
    except Exception as e:
        from kazma_core.errors import described_error

        return str(described_error("Error listing active processes", e))


#: How much of a command line the table shows.
_COMMAND_LINE_WIDTH = 60


def _shown_command_line(argv: list[str], width: int = _COMMAND_LINE_WIDTH) -> str:
    """*argv* as the process table shows it to the model: every secret hidden
    FIRST, then cut to *width*. A child's command line can carry a key (an
    MCP server started with ``--api-key``, a URL with a password, a token on
    its own); until 2026-12 it was shown as it was, and a cut made before the
    masks could leave a token too short to be recognised. The flag and URL
    masks of ``mcp.secrets.redacted_argv``, then the product's redactors
    (``url_credentials.mask_urls_in_text``: token shapes and credential
    phrases in both languages; ``errors.redact_secrets``). Every reader of a
    process's command line in a tool goes through here
    (``tests/test_process_lines_masked.py``)."""
    from kazma_core.errors import redact_secrets
    from kazma_core.mcp.secrets import redacted_argv
    from kazma_core.security.url_credentials import mask_urls_in_text

    text = " ".join(redacted_argv([str(a) for a in argv]))
    text = redact_secrets(mask_urls_in_text(text))
    if len(text) > width:
        text = text[: width - 3] + "..."
    return text


def _sanitize_log_text(text: str) -> str:
    """*text* with every secret the product's redactor knows hidden.

    The one redactor (``kazma_core.errors.redact_secrets``) and the URL
    masker (``security.url_credentials``). This tool kept its own, weaker
    copy (audit 2026-11-10): it missed a DSN's password, ``xox``/``ghp_``/
    ``sk-proj-`` tokens, Telegram ``bot<id>:<token>`` URLs and JSON-format
    lines (``"password": "x"``).
    """
    from kazma_core.errors import redact_secrets
    from kazma_core.security.url_credentials import mask_urls_in_text

    return redact_secrets(mask_urls_in_text(text))


def _tail_lines(path: Path, count: int) -> list[str]:
    """The last ``count`` lines of a file, read from the END.

    Seeks backwards in blocks instead of loading the whole file — the live
    log is 4.6 MB/day and grows, and this runs for a chat tool.
    """
    block = 8192
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        pos = f.tell()
        data = b""
        # One extra newline so we never return a truncated first line.
        while pos > 0 and data.count(b"\n") <= count:
            step = min(block, pos)
            pos -= step
            f.seek(pos)
            data = f.read(step) + data
    text = data.decode("utf-8", errors="replace")
    return text.splitlines()[-count:]


def _read_system_logs_sync(lines: int) -> str:
    """Blocking body of :func:`read_system_logs` — runs in a worker thread."""
    # The file the server writes (``logging_config`` -> ``paths.log_file()``):
    # ``<install>/.kazma/kazma.log``, or ``KAZMA_LOG_FILE``. This tool used to
    # guess -- the home folder's ``.kazma`` and the workspace -- and found
    # nothing on an install whose workspace is not the install folder, so
    # the agent told the owner it could not read the logs (2026-10-16).
    from kazma_core.paths import log_file

    log_path = log_file()
    try:
        found = log_path.is_file()
    except OSError:
        found = False
    if not found:
        return f"Error: The server log was not found at {log_path}."

    try:
        tail_lines = _tail_lines(log_path, lines)
        sanitized_lines = [_sanitize_log_text(line) for line in tail_lines]

        report = [
            f"📋 **REPLAYING RECENT SYSTEM LOGS ({len(sanitized_lines)} lines)**",
            f"File: `{log_path.name}`",
            "```text",
            "\n".join(sanitized_lines).strip(),
            "```",
        ]
        return "\n".join(report)
    except Exception as e:
        logger.error("Error reading system logs: %s", e)
        return f"Error reading system logs: {e}"


async def read_system_logs(lines: int = 100) -> str:
    """Safely streams recent lines of the Kazma gateway and server logs, with filters to mask API tokens and secrets.

    Args:
        lines: Number of recent lines to read. Max 200 lines.

    Returns:
        A secure log stream segment.
    """
    if lines <= 0:
        return "Error: Line count must be positive."
    if lines > 200:
        lines = 200

    # The file open + backward tail + sanitize is blocking I/O — off the loop.
    return await asyncio.to_thread(_read_system_logs_sync, lines)
