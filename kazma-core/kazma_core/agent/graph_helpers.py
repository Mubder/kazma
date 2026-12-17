"""Shared helpers for the supervisor graph (extracted from graph_builder)."""

from __future__ import annotations

import json
import logging
import os
import re
from contextvars import ContextVar
from typing import Any

from kazma_core.summarizer import _normalize_msg
from kazma_core.turn_notes import note_kind, opens_with

logger = logging.getLogger(__name__)

# Per-turn memory explain payload (chat UI panel). Set on iteration 0 inject;
# read by the thin ``_supervisor`` wrapper so every return path is covered.
_memory_explain_cv: ContextVar[dict[str, Any] | None] = ContextVar(
    "kazma_memory_explain", default=None
)

_PERSONALITY_MARKER = "[KAZMA_PERSONALITY]"

# Default cap for ordinary tools (env-overridable). 100,000 characters until
# 2026-12-11: a result that size is ~25,000-40,000 tokens, re-sent with every
# later call of the turn (the owner's live weather question: 140,416 tokens).
# What is cut is said in the result (truncate_tool_result), never silently.
TOOL_RESULT_MAX_CHARS = int(
    os.environ.get("KAZMA_TOOL_RESULT_MAX_CHARS", "32000") or "32000"
)

# Higher cap for research / crawl / exec tools so long pages reach the model
# (200,000 until 2026-12-11). read_url pages its window (16,000 by default),
# and read_url_to_file + the digest tools read a whole page a part at a time.
TOOL_RESULT_RESEARCH_MAX_CHARS = int(
    os.environ.get("KAZMA_TOOL_RESULT_RESEARCH_MAX_CHARS", "64000") or "64000"
)

# Workspace file tools used to inherit the research 200k cap via a
# `"file" in name` substring test — file_search/file_read then re-inflated
# a just-trimmed prompt to 45–51k tokens mid-turn. Keep a tighter dedicated
# cap; operators can raise KAZMA_TOOL_RESULT_FILE_MAX_CHARS.
TOOL_RESULT_FILE_MAX_CHARS = int(
    os.environ.get("KAZMA_TOOL_RESULT_FILE_MAX_CHARS", "32000") or "32000"
)
_FILE_TOOL_NAMES = frozenset(
    {
        "file_read",
        "file_search",
        "file_list",
        "file_view",
        "read_file_part",
        "codebase_search",
        "mcp__filesystem__read_text_file",
        "mcp__filesystem__read_multiple_files",
        "mcp__filesystem__read_file",
        "mcp__filesystem__directory_tree",
        "mcp__filesystem__list_directory",
    }
)
_RESEARCH_TOOL_NAMES = frozenset(
    {
        "read_url",
        "crawl_page",
        "crawl_site",
        "read_url_to_file",
        "list_research_chunks",
        "read_research_chunk",
        "summarize_research_file",
        "digest_research_file",
        "synthesize_from_digests",
        "run_research_pipeline",
        "web_search",
        "web_search_duckduckgo",
        "shell_exec",
        "python_exec",
        "run",
        "run_file",
    }
)


#: Tools whose work is long by design, and the least time a call of one gets
#: (seconds). The default bound (120 s) is for a hung tool; a deep research
#: run plans, searches, fetches and reads up to fifteen pages and writes and
#: checks a report, which takes minutes. Cut at 120 s it never finished from
#: chat: live 2026-10-31 a Kuwait history paper fell back to a page-by-page
#: search by the model. The turn's own wall-clock budget
#: (``agent/turn_budget.py``) still bounds the whole turn.
LONG_RUNNING_TOOLS: dict[str, float] = {
    "run_research_pipeline": 1500.0,
    "knowledge_ingest_site": 1500.0,
    "crawl_site": 900.0,
    # Fifty follow writes, at least 0.8 s apart, plus the reads between them.
    "github_follow": 900.0,
    "github_unfollow": 900.0,
}


def _resolve_tool_timeout(tool_name: str | None = None) -> float:
    """Per-tool wall-clock timeout in seconds (default 120, <=0 disables).

    Resolution order: ConfigStore ``agent.tool_timeout_seconds`` →
    ``KAZMA_TOOL_TIMEOUT_SECONDS`` env → 120.0. A tool in
    :data:`LONG_RUNNING_TOOLS` gets at least its own time (unless the bound is
    switched off). Never raises.
    """
    base = _configured_tool_timeout()
    if base > 0 and tool_name in LONG_RUNNING_TOOLS:
        return max(base, LONG_RUNNING_TOOLS[tool_name])
    return base


def _configured_tool_timeout() -> float:
    try:
        from kazma_core.config_store import get_config_store

        val = get_config_store().get("agent.tool_timeout_seconds")
        if val is not None:
            return float(val)
    except Exception:
        pass
    raw = (os.environ.get("KAZMA_TOOL_TIMEOUT_SECONDS") or "").strip()
    if raw:
        try:
            return float(raw)
        except ValueError:
            pass
    return 120.0


def truncate_tool_result(
    content: str,
    max_chars: int | None = None,
    *,
    tool_name: str | None = None,
) -> str:
    """Keep the head of a long tool result and say what was cut.

    Ordinary tools keep 32,000 characters, research/crawl/exec tools 64,000,
    workspace file tools 32,000 (so a just-trimmed prompt cannot be
    re-inflated by file_read/file_search). The cut is said in the result --
    how much was shown and how much was not, and how to get the rest -- so
    the model never takes a head for the whole (§29). Set
    KAZMA_TOOL_RESULT_MAX_CHARS=0 or less for unlimited.
    """
    if TOOL_RESULT_MAX_CHARS <= 0 or os.environ.get("KAZMA_NO_TRUNCATE") == "1":
        return content

    if max_chars is None:
        name = (tool_name or "").strip()
        if name in _FILE_TOOL_NAMES:
            max_chars = max(1000, TOOL_RESULT_FILE_MAX_CHARS)
        elif name in _RESEARCH_TOOL_NAMES:
            max_chars = max(1000, TOOL_RESULT_RESEARCH_MAX_CHARS)
        else:
            max_chars = max(500, TOOL_RESULT_MAX_CHARS)
    if max_chars > 0 and len(content) > max_chars:
        original_len = len(content)
        return content[:max_chars] + (
            # The mark on its own line (a cut fence ends with the mark's
            # line, prompt_fence._CUT_MARK_RE); Kazma's words after it.
            f"\n[truncated {original_len - max_chars} chars]\nKazma showed the first {max_chars:,} "
            f"of {original_len:,} characters of this result. Ask the tool for the rest "
            "(its offset or page) or for a narrower read; do not treat this part as the whole."
        )
    return content


def is_unusable_assistant_content(text: str | None) -> bool:
    """True when *text* must not be shown as a final user-facing answer.

    DeepSeek and other models sometimes:
      - return empty content (handled separately), or
      - "recover" from empty via nudge with leaked tool-call markup
        (DSML / invoke XML / raw ``tool_calls``) instead of a real answer
        (2026-08-03: memory cleanup ended with 315 chars of DSML junk).
    """
    if text is None:
        return True
    s = str(text).strip()
    if not s:
        return True
    low = s.lower()
    # Leaked tool-call / protocol markup (structured, not prose "tool calls")
    leak_markers = (
        "dsml",
        "<|",
        "|>",
        "invoke name=",
        "</invoke",
        "function_call",
        "```tool",
        "<tool_call",
        "</tool_call",
        "arguments>{}",
        "tool_calls>",
        '"tool_calls"',
    )
    if any(m in low for m in leak_markers):
        return True
    if re.search(r"<\s*+\|?\s*+dsml", low) or re.search(r"invoke\s+name\s*=", low):
        return True
    # Mid-task planning with no substance (ends with open colon / "let me")
    if len(s) < 80 and any(
        s.rstrip().endswith(p)
        for p in (":", "…", "...", "—", "-")
    ):
        return True
    if re.search(
        r"\b(let me (probe|check|verify|look)|i(?:'ll| will) (?:now )?(?:call|use|run))\b"
        r".{0,80}$",
        low,
    ) and len(s) < 400:
        # Short "Let me probe whether tools are exposed:" style stubs
        if not re.search(r"\b(status:|summary:|result:|done|completed|found:)\b", low):
            return True
    return False


def sanitize_tool_chains(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Repair broken tool-call chains ANYWHERE in the message history.

    OpenAI-compatible providers reject a history in which an assistant
    message with ``tool_calls`` is not followed by a ``tool`` response for
    every ``tool_call_id`` (HTTP 400 "insufficient tool messages"). A chain
    can break mid-history when a HITL interrupt pauses a turn and the error
    turn is later committed on top of it, poisoning the thread permanently.

    Repairs applied:
      - assistant ``tool_calls`` entries with no later ``tool`` response are
        removed; if none remain, the message is kept as plain text (when it
        has content) or dropped entirely.
      - orphaned ``tool`` messages (no surviving matching assistant
        ``tool_calls``) are dropped.
    """
    msgs = [_normalize_msg(m) for m in messages]

    # tool_call_id → indices of every tool response (ids can repeat across turns)
    response_indices: dict[str, list[int]] = {}
    for i, m in enumerate(msgs):
        if isinstance(m, dict) and m.get("role") == "tool":
            tcid = m.get("tool_call_id") or ""
            if tcid:
                response_indices.setdefault(tcid, []).append(i)

    valid_ids: set[str] = set()
    out: list[dict[str, Any]] = []
    dropped = 0
    for i, m in enumerate(msgs):
        if not isinstance(m, dict):
            out.append(m)
            continue
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            kept = [
                tc for tc in m["tool_calls"]
                if any(j > i for j in response_indices.get(tc.get("id") or "", []))
            ]
            if kept:
                if len(kept) != len(m["tool_calls"]):
                    dropped += len(m["tool_calls"]) - len(kept)
                    m = {**m, "tool_calls": kept}
                valid_ids.update(tc.get("id") or "" for tc in kept)
                out.append(m)
            else:
                dropped += len(m["tool_calls"])
                content = m.get("content")
                has_text = bool(content.strip()) if isinstance(content, str) else bool(content)
                if has_text:
                    out.append({k: v for k, v in m.items() if k != "tool_calls"})
                # else: tool-calls-only message with no responses — drop
            continue
        if role == "tool":
            if (m.get("tool_call_id") or "") in valid_ids:
                out.append(m)
            else:
                dropped += 1
            continue
        out.append(m)

    if dropped:
        logger.warning(
            "[Sanitize] Repaired broken tool chains: removed %d dangling "
            "tool_calls/tool entries (%d → %d messages)",
            dropped, len(msgs), len(out),
        )
    return out


# ══════════════════════════════════════════════════════════════════════════
# HITL approval summary (compact, never dumps large blob args verbatim)
# ══════════════════════════════════════════════════════════════════════════

# Keys that typically carry large file/document BODIES. Showing these in the
# approval card is what produced the giant "file_write({...whole README...})"
# prompts. We summarise them as a length hint instead. Note: command/query/sql
# are intentionally NOT here — they are the exact content the user must see to
# approve a shell/db tool, so they're shown (truncated) via the hint path.
_HITL_BLOB_KEYS = frozenset(
    {
        "content", "code", "text", "source", "body", "data",
        "patch", "diff", "payload", "image", "images", "base64",
    }
)

# High-signal keys shown up-front (path/command/repo/branch/branch_name/etc.).
_HITL_HINT_KEYS = (
    "path", "file_path", "filename", "file", "directory", "dir",
    "repo", "repository", "owner",
    "branch", "branch_name", "head", "base",
    "message", "commit_message",
    "action", "subaction", "mode",
    "url", "endpoint",
    "name", "key",
)


def _summarize_args_for_hitl(args: Any, *, max_len: int = 240) -> str:
    """Render tool arguments as a short, approval-card-friendly summary.

    Large blob keys (``content``/``code``/``text``/…) are replaced by a
    ``<{len} chars>`` placeholder so a ``file_write`` of an entire README
    doesn't blow up the HITL card. High-signal keys (path/command/repo/…)
    are shown first. Anything else is shown as ``key=value`` truncated to
    ``max_len`` total.
    """
    if not args:
        return ""
    if not isinstance(args, dict):
        # Non-dict args (e.g. a bare string): truncate in place.
        s = str(args)
        return s if len(s) <= max_len else s[: max_len - 1] + "…"

    rest: list[str] = []
    for k, v in args.items():
        # Normalise values to a compact string form.
        if isinstance(v, str):
            val = v
        else:
            try:
                val = json.dumps(v, default=str, ensure_ascii=False)
            except Exception:
                val = str(v)
        # Mask blob fields entirely — only their length is useful in a prompt.
        if k in _HITL_BLOB_KEYS:
            val = f"<{len(val)} chars>" if val else "<empty>"
        rest.append(f"{k}={val}")
    # Promote high-signal keys to the front for at-a-glance readability.
    promoted = [k for k in _HITL_HINT_KEYS if k in args]
    promoted_set = set(promoted)
    ordered = [f"{k}={_compact_value(k, args[k])}" for k in promoted]
    ordered += [item for item in rest if item.split("=", 1)[0] not in promoted_set]
    summary = ", ".join(ordered)
    return summary if len(summary) <= max_len else summary[: max_len - 1] + "…"


def _compact_value(key: str, value: Any) -> str:
    """Compact a single hint value for the HITL summary (masks blob keys)."""
    if key in _HITL_BLOB_KEYS:
        if isinstance(value, str):
            return f"<{len(value)} chars>" if value else "<empty>"
        return "<blob>"
    if isinstance(value, str):
        return value if len(value) <= 80 else value[:79] + "…"
    try:
        s = json.dumps(value, default=str, ensure_ascii=False)
    except Exception:
        s = str(value)
    return s if len(s) <= 80 else s[:79] + "…"


def _hitl_message_parts(tool: str, args: Any) -> tuple[str, str]:
    """The ``Agent wants to run: <tool>(...)`` line and, apart from it, what
    Kazma adds about the call ("" for nothing).

    Apart, because the line holds the model's own words (its arguments): a
    card that shows the arguments may leave the line out, and one that worked
    out where the line ends by reading it could be left showing the rest of a
    two-line argument as if Kazma had said it.

    Kept compact (≈240 chars of args) so the approval card never shows the
    full body of e.g. a ``file_write`` ``content`` blob. Built from the
    arguments as an approval card shows them (``security.approval_args``):
    the message is on every card and in the approval record.
    """
    from kazma_core.security.approval_args import redact_arguments

    summary = _summarize_args_for_hitl(redact_arguments(tool, args))
    if summary:
        base = f"Agent wants to run: {tool}({summary})"
    else:
        base = f"Agent wants to run: {tool}()"
    try:
        from kazma_core.tools.code_exec import jail_note_for_tool

        note = jail_note_for_tool(tool)
    except Exception:
        note = ""
    return base, note


# ══════════════════════════════════════════════════════════════════════════
# Per-turn memory retrieval (RAG) helpers
# ══════════════════════════════════════════════════════════════════════════


def _rag_top_k() -> int:
    """Read per-turn retrieval top-k (ConfigStore ← yaml, default 5)."""
    try:
        from kazma_core.memory.config import memory_retrieval_top_k

        return memory_retrieval_top_k()
    except Exception:
        return 5


def _format_retrieved_memories(memories: list[dict[str, Any]]) -> str:
    """Render retrieved memories as a fenced untrusted system-message block.

    Per-turn RAG hits come from conversation-derived stores (auto_store /
    consolidator). Defense-in-depth (P4):
    * drop rows that look like prompt-injection overrides
    * wrap the rest in :func:`format_untrusted_block` so the model treats
      them as observation data, not instructions
    """
    if not memories:
        return ""
    try:
        from kazma_core.safety.prompt_fence import (
            format_untrusted_block,
            is_override_delta,
        )
    except Exception:  # pragma: no cover — fence always ships with core
        # Fence unavailable → fail CLOSED (deep-audit 2026-08-19, finding
        # #8): untrusted memory hits must not enter the system prompt raw,
        # with the injection filter also disabled.
        logger.warning(
            "[graph_builder] prompt_fence unavailable — dropping %d memory "
            "hits (fail-closed)",
            len(memories),
        )
        return ""

    lines: list[str] = []
    for mem in memories:
        content = mem.get("content", mem.get("text", ""))
        if not content:
            continue
        text = str(content).strip()
        if not text:
            continue
        if is_override_delta is not None and is_override_delta(text):
            logger.warning(
                "[graph_builder] dropped injection-like memory hit: %.80s", text
            )
            continue
        # Cap each memory at 300 chars so 5 memories ≤ ~1500 chars.
        if len(text) > 300:
            text = text[:300] + "…"
        lines.append(f"- {text}")
    if not lines:
        return ""
    body = "## Relevant context from memory\n" + "\n".join(lines)
    if format_untrusted_block is not None:
        return format_untrusted_block(body, source="memory_rag")
    return body


#: Marks the base system prompt, so each call replaces the copy a checkpoint
#: holds with today's.
_BASE_MARKER = "[KAZMA_BASE_PROMPT]"


def _ensure_base_prompt(
    messages: list[dict[str, Any]],
    base_system_prompt: str,
    *,
    daily_note: str = "",
) -> list[dict[str, Any]]:
    """Put this call's base system prompt first, in place of any earlier copy.

    The supervisor added it only when the call held NO system message, and
    every real turn carries system notes (working memory, the language lock,
    the Soul): from the web and every chat app the model never saw Kazma's
    identity, product knowledge, dialect directive or the date (2026-10-23,
    "today is 20-10-2026" read off an old abort note). *daily_note* is the
    day's date and cultural context (``daily_prompt_note``), changing once a
    day so the cacheable prefix holds for the rest of it.
    """
    msgs = [_normalize_msg(m) for m in messages]
    head = (base_system_prompt or "").strip()[:200]

    def _is_base(m: dict[str, Any]) -> bool:
        if m.get("role") != "system":
            return False
        text = str(m.get("content") or "")
        # A copy an older build left unmarked is the same prompt's start.
        return text.lstrip().startswith(_BASE_MARKER) or (bool(head) and text.strip().startswith(head))

    msgs = [m for m in msgs if not _is_base(m)]
    if not head and not daily_note:
        return msgs
    body = f"{_BASE_MARKER}\n{(base_system_prompt or '').strip()}"
    if daily_note:
        body += f"\n\n{daily_note.strip()}"
    msgs.insert(0, {"role": "system", "content": body})
    return msgs


def _ensure_personality(
    messages: list[dict[str, Any]],
    base_system_prompt: str,
    personality_prompt: str,
) -> list[dict[str, Any]]:
    """Inject personality system prompt, replacing any stale one.

    Layout after injection:
        [0] base system prompt  (Kazma identity)
        [1] personality system prompt  (tagged with _PERSONALITY_MARKER)
        [2+] conversation messages

    On subsequent calls (personality switch or re-entry), the old
    personality message is replaced in-place.
    """
    msgs = [_normalize_msg(m) for m in messages]

    # Remove any old personality-tagged system message
    msgs = [m for m in msgs if not opens_with(m, _PERSONALITY_MARKER)]

    # Ensure base system prompt at position 0
    has_base = any(m.get("role") == "system" and not opens_with(m, _PERSONALITY_MARKER) for m in msgs)
    if not has_base:
        msgs.insert(0, {"role": "system", "content": base_system_prompt})

    # Inject personality right after the base system prompt.
    # We tag it so we can find and replace it on the next switch.
    tagged = f"{_PERSONALITY_MARKER}\n{personality_prompt}"
    insert_at = 1 if msgs and msgs[0].get("role") == "system" else 0
    msgs.insert(insert_at, {"role": "system", "content": tagged})

    return msgs


def _ensure_about_user(messages: list[dict[str, Any]], block: str) -> list[dict[str, Any]]:
    """Place the user's "About me" (``memory/profile.py``, plan C1) right after
    the base system prompt and the personality, replacing any earlier copy;
    with an empty *block* the earlier copy goes. Every call of every turn gets
    the current text, so an edit in Settings takes effect on the next call.
    """
    from kazma_core.memory.profile import ABOUT_MARKER

    msgs = [m for m in messages if not opens_with(m, ABOUT_MARKER)]
    if not block:
        return msgs
    at = 0
    while (
        at < len(msgs)
        and msgs[at].get("role") == "system"
        and (at == 0 or opens_with(msgs[at], _PERSONALITY_MARKER))
    ):
        at += 1
    msgs.insert(at, {"role": "system", "content": block})
    return msgs


def _ensure_space_lessons(messages: list[dict[str, Any]], note: str) -> list[dict[str, Any]]:
    """Make the turn's lessons note (the ``self_improvement`` turn note) the
    one given: every copy the call holds is dropped, and *note* (when there is
    one) placed after the identity notes.

    The supervisor decides which Soul a turn reads, on every surface and
    every install (S1-10 and its review): the one Soul, or once Spaces is
    enforced its own space's; whatever another copy the call holds.
    """
    from kazma_core.memory.profile import ABOUT_MARKER

    msgs = [m for m in messages if note_kind(m) != "self_improvement"]
    if not note:
        return msgs
    at = 0
    while at < len(msgs) and opens_with(msgs[at], _BASE_MARKER, _PERSONALITY_MARKER, ABOUT_MARKER):
        at += 1
    msgs.insert(at, {"role": "system", "content": note})
    return msgs


def _ensure_environment_note(messages: list[dict[str, Any]], block: str) -> list[dict[str, Any]]:
    """Place the turn's workspace block (the ``environment`` turn note) after
    the identity notes -- the base prompt, the personality, "About me" -- when
    the call holds none. A call that already holds one keeps it: the web
    transport adds the turn's current block itself.
    """
    from kazma_core.memory.profile import ABOUT_MARKER

    if not block or any(note_kind(m) == "environment" for m in messages):
        return messages
    msgs = list(messages)
    at = 0
    while at < len(msgs) and opens_with(msgs[at], _BASE_MARKER, _PERSONALITY_MARKER, ABOUT_MARKER):
        at += 1
    msgs.insert(at, {"role": "system", "content": block})
    return msgs

