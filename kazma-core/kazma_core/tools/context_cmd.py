"""Context Window Indicator — the ``context_info`` tool and ``/context``.

Reports token usage, role breakdown, and summarization threshold. One report
for both: the tool (``context_cmd``) and a chat app's ``/context``
(``context_report``, which the gateway's resolver runs in a thread).

Usage:
    from kazma_core.tools.context_cmd import context_cmd
    result = await context_cmd(messages)
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

__all__ = ["context_cmd", "context_report"]

logger = logging.getLogger(__name__)


def _count_by_role(messages: list[dict[str, Any]]) -> dict[str, int]:
    """Estimate tokens per role."""

    role_counts: dict[str, int] = {}
    for msg in messages:
        role = msg.get("role", "unknown")
        # Estimate this single message's tokens
        content = msg.get("content", "")
        tool_calls = msg.get("tool_calls", [])
        chars = len(str(content))
        for tc in tool_calls:
            fn = tc.get("function", {})
            chars += len(str(fn.get("name", ""))) + len(str(fn.get("arguments", "")))
        tokens = chars // 4
        role_counts[role] = role_counts.get(role, 0) + tokens
    return role_counts


async def context_cmd(messages: list[dict[str, Any]], detailed: bool = False) -> str:
    """Report context window usage (the ``context_info`` tool).

    Off the event loop: the model, its window and the trim budget are
    settings reads, a round trip each on Postgres. The ContextVars the tool
    worker bound (the model that answered, the turn's pin) go with it
    (``asyncio.to_thread`` copies the context).

    Args:
        messages: Current session messages.
        detailed: If True, include per-role breakdown.

    Returns:
        Formatted context report.
    """
    return await asyncio.to_thread(context_report, messages, detailed)


def context_report(
    messages: list[dict[str, Any]], detailed: bool = False, *, chat_ref: str | None = None,
) -> str:
    """The context report, built where blocking reads are allowed: a thread,
    or a chat app's ``/context`` (the gateway runs its resolver in one).

    The model is the one the turn runs on (``runtime.running_model``), with
    the install's default when it is another; *chat_ref* is the chat's own
    model for ``/context``, which runs outside a turn. It read the active
    profile: a chat on a local model was told it ran on the install's
    deepseek-flash (live 2026-12-02), and its window was that model's."""
    from kazma_core.summarizer import estimate_tokens

    total_tokens = estimate_tokens(messages)

    model = "unknown"
    model_lines = ["Model: unknown  Provider: unknown"]
    try:
        from kazma_core.runtime.running_model import running_model, running_model_lines

        running = running_model(chat_ref=chat_ref)
        model = running.model or "unknown"
        model_lines = running_model_lines(running, "en")
    except Exception:  # noqa: BLE001 -- the report says the model is unknown
        logger.debug("[context_cmd] running model unavailable", exc_info=True)

    # Same window and trim budget the supervisor uses. The old meter
    # reported summarizer.TOKEN_THRESHOLD (a hardcoded 4,000) against a
    # million-token window, so a short turn looked 123% over budget.
    from kazma_core.agent.turn_input import resolve_trim_token_budget
    from kazma_core.token_counter import resolve_context_window

    named_model = None if model == "unknown" else model
    context_window = resolve_context_window(None, named_model)
    trim_budget = resolve_trim_token_budget(last_model=named_model)

    pct = (total_tokens / context_window * 100) if context_window > 0 else 0
    threshold_utilization = (total_tokens / trim_budget * 100) if trim_budget > 0 else 0

    lines: list[str] = [
        "📊 Context Window",
        f"Tokens: {total_tokens:,} / {context_window:,} ({pct:.0f}%)",
    ]

    if detailed:
        role_counts = _count_by_role(messages)
        if role_counts:
            parts = [f"{role}={count:,}" for role, count in sorted(role_counts.items())]
            lines.append(f"Role breakdown: {', '.join(parts)}")

    lines.append(
        f"Summarization threshold: {trim_budget:,} tokens ({threshold_utilization:.0f}% utilized)"
    )

    # Identity block — always emit these lines (even as "(unavailable)").
    # context_info used to return only the token bar, so Part A could not
    # verify workspace / active model in-process (2026-09-17).
    workspace = "(unavailable)"
    try:
        from kazma_core.workspace.binding import resolve_active_root

        workspace = str(resolve_active_root())
    except Exception:
        logger.debug("[context_cmd] workspace root unavailable", exc_info=True)
    lines.append(f"Workspace: {workspace}")
    lines.extend(model_lines)
    # The same two values the web sidebar shows (version, commit). Read
    # this before saying a restart is needed: the process may already be
    # running the code on disk (2026-12-07).
    import subprocess

    version, commit = "unknown", "unknown"
    try:
        from kazma_core.version import get_git_short_sha, get_public_version

        version = get_public_version() or "unknown"
        commit = get_git_short_sha() or "unknown"
    except (ImportError, OSError, subprocess.SubprocessError, RuntimeError, ValueError):
        logger.debug("[context_cmd] version unavailable", exc_info=True)
    try:
        from kazma_ui.health import get_build_info

        shown = str(get_build_info().get("commit") or "")
        if shown and shown != "unknown":
            commit = shown
    except (ImportError, OSError, RuntimeError, ValueError, AttributeError):
        logger.debug("[context_cmd] footer commit unavailable", exc_info=True)
    lines.append(f"Running build: {version} · commit {commit}")
    lines.append(
        "This is the build this process is running, the same commit the "
        "web sidebar shows. Read it before saying a restart is needed."
    )

    return "\n".join(lines)
