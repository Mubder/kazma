"""Graph submodule — contains create_graph_handler which bridges messages with LangGraph."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from kazma_core import language_lock
from kazma_gateway.gateway import Attachment, IncomingMessage, OutboundMessage, SessionStore
from kazma_gateway.telegram_format import md_to_tg_html
from kazma_gateway.slash_commands import (
    changes_global_config,
    decided_in_the_space,
    is_slash_command,
    resolve_slash_command,
)

if TYPE_CHECKING:
    from kazma_core.spaces.chat_apps import ChatPlace
from . import hitl as _hitl
from .store import (
    _InMemoryStore,
    _resolve_thread,
    _build_target_id,
    _build_initial_state,
    _MAX_DICT_ENTRIES,
)
from .hitl import (
    _check_graph_interrupt,
    _build_approval_prompt,
    approval_card_suppressed,
    _handle_hitl_resume,
)
from .commands import (
    _send_model_reply,
    _try_documents_command,
    _try_ide_command,
    _try_kb_command,
    _try_model_command,
    _try_research_command,
    _try_x_command,
    _try_skill_command,
    _try_swarm_command,
    _build_slash_ctx,
)
from .session_commands import try_session_command
from kazma_core.sessions.ttl import SESSION_TTL_SECONDS as _session_ttl_seconds

from kazma_core.spaces.scope import space_of_state

logger = logging.getLogger(__name__)

__all__ = [
    "SESSION_TTL_SECONDS",
    "create_graph_handler",
    "make_gateway_send_handler",
]

SESSION_TTL_SECONDS = _session_ttl_seconds


def _prepare_tg_outbound(
    msg: IncomingMessage,
    text: str,
    ctx: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Prepare text + context for a Telegram-bound OutboundMessage.

    Converts Markdown to Telegram HTML and tags ``parse_mode`` so the adapter
    renders ``<b>/<i>/<code>`` instead of showing literal markers. Non-Telegram
    platforms get the text unchanged. The returned context is a shallow copy so
    the caller's ``ctx`` is not mutated.
    """
    return _prepare_outbound(msg.platform, text, ctx)


def _prepare_outbound(
    platform: str,
    text: str,
    ctx: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """``_prepare_tg_outbound`` for a send with no inbound message (a resume
    the approval watchdog runs)."""
    if platform != "telegram":
        return text, ctx
    out_ctx = dict(ctx)
    out_ctx["parse_mode"] = "HTML"
    return md_to_tg_html(text), out_ctx


#: A message the handler answered (or left) before any thread was found.
_ANSWERED = object()


def _is_hitl_decision(text: Any) -> bool:
    """Whether *text* answers an approval card (``/hitl ...``: a button press
    or the typed command). Pure."""
    low = str(text or "").strip().lower()
    return low.startswith(("/hitl ", "hitl "))


def _resolve_thread_in_place(msg: IncomingMessage, sender_key: str) -> str:
    """The thread of *msg* as it is found by *sender_key* (S3-03): the
    platform sender for the owner's space, as before; a key that carries a
    space finds that space's own chat, a native thread (a forum topic, a
    Slack or Discord thread) included. Blocking (the sessions directory)."""
    if sender_key == msg.sender_id:
        return _resolve_thread(msg)
    from dataclasses import replace

    ctx = {**(msg.context_metadata or {}), "username": "", "display_name": ""}
    local = sender_key.split(":", 1)[-1].rsplit("--in-", 1)[0]
    if local.startswith("grp"):
        # A group's topic or thread is one chat for the group (the stage 3
        # review, L11): the platform's hint names the member who wrote
        # (``gw-<platform>-<user>-topic-<n>``), so two members of one topic
        # had two chats, and one member's topic of the same number in two
        # groups bound to one space was one. Named by the group instead.
        hint = str(ctx.get("thread_hint") or "")
        own = msg.sender_id.split(":", 1)[-1] if ":" in (msg.sender_id or "") else ""
        for who in (own, str(ctx.get("user_id") or ""), str(ctx.get("chat_id") or "")):
            prefix = f"gw-{msg.platform}-{who}-"
            if who and hint.startswith(prefix):
                ctx["thread_hint"] = f"gw-{msg.platform}-{local}-{hint[len(prefix):]}"
                break
    found = _resolve_thread(replace(msg, sender_id=sender_key, context_metadata=ctx))
    suffix = "--in-" + sender_key.rsplit("--in-", 1)[-1]
    return found if found.endswith(suffix) else found + suffix


def _chat_was_deleted(thread_id: str) -> bool:
    """Whether the chat *thread_id* -- a web chat a chat app had taken over --
    was deleted (or moved to another space) in this process: nothing brings
    it back. Memory only."""
    from kazma_core.spaces.threads import thread_ended

    return thread_ended(thread_id)


def _begin_again(thread_id: str) -> None:
    """A chat app's own chat, named by its sender, starts again with the
    message that came in: a delete on the web takes the chat that was."""
    from kazma_core.spaces.threads import begin_again
    from kazma_ui.session_manager import peek_session_manager

    begin_again(thread_id)
    store = peek_session_manager()
    if store is not None:
        store.begin_again(thread_id)


def _clear_web_chat(thread_id: str) -> None:
    """/reset: the web chat of the thread is emptied. Blocking (the chat
    store: a list and a save)."""
    from kazma_ui.session_manager import get_session_manager

    store = get_session_manager()
    for sess in store.list_all(include_archived=True):
        if thread_id in (sess.thread_id, sess.session_id):
            sess.messages = []
            sess.title = ""
            store.put(sess)
            break


def _forget_mouth(sender: str) -> None:
    """*sender*'s pointer to a chat that is gone. Blocking (settings)."""
    from kazma_core.config_store import get_config_store

    get_config_store().delete(f"active_thread.{sender}")


def _admin_only_text(user_text: Any) -> str:
    """What a sender who is not the admin is told for a command that changes
    Kazma for everyone, in their language, saying how one becomes able to
    (``allowlists.admin_hint``: once Spaces is enforced, the admin's linked
    chat app, S3-08). No I/O."""
    from kazma_core.spaces.scope import spaces_enforced

    from kazma_gateway.allowlists import admin_hint

    arabic = ("⛔ هذا يغيّر Kazma لكل المستخدمين والمنصات، فهو للمسؤول وحده"
              + ("، من تطبيق محادثة مربوط بحساب المسؤول في Kazma (الإعدادات ← حسابي ← تطبيقات الدردشة)."
                 if spaces_enforced() else "."))
    return language_lock.in_their_language(
        str(user_text or ""),
        "⛔ This changes Kazma for every user and platform, so it is admin-only. " + admin_hint(),
        arabic,
    )


def _sender_is_gateway_admin(msg: Any) -> bool:
    """Whether the inbound sender may run admin-grade gateway commands.

    Delegates to :func:`kazma_gateway.allowlists.is_gateway_admin`
    (env ``KAZMA_GATEWAY_ADMINS`` or the platform user allowlist). Never
    raises — on failure, NOT admin (fail-closed).
    """
    try:
        from kazma_gateway.allowlists import is_gateway_admin

        return is_gateway_admin(
            str(getattr(msg, "sender_id", "") or ""),
            str(getattr(msg, "platform", "") or ""),
        )
    except Exception:
        logger.debug("[agent-handler] gateway admin check failed", exc_info=True)
        return False


def _is_internal_prompt_inject(content: str) -> bool:
    """True for system injects that must never appear as chat bubbles."""
    c = (content or "").strip()
    if not c:
        return True
    # Fenced observation blocks (Soul / knowledge / memory)
    if "<kazma:data" in c and "untrusted" in c:
        return True
    if c.startswith("CONTINUITY:") or c.startswith("LATEST USER MESSAGE"):
        return True
    if c.startswith("MEMORY STORE TASK:") or c.startswith("MEMORY GRAPH CLEANUP"):
        return True
    if "[SelfImprovement]" in c and "BEGIN OBSERVATION" in c:
        return True
    return False


def _without_fenced_blocks(text: str) -> str:
    """*text* without its data fences, as Kazma writes them
    (``prompt_fence.without_fences``, the one reader of a fence). Its own
    scan took any ``<kazma:data ...>`` through the next closer, so a tag a
    person typed hid their words up to a fence after it (the recheck of
    7edff6f32); it was linear (the regex sweep, 2026-11-16), and so is the
    one reader.
    """
    from kazma_core.safety.prompt_fence import without_fences

    return without_fences(text)


def _convert_messages_to_dicts(langgraph_messages) -> list[dict[str, Any]]:
    """Project graph messages to a Web UI transcript (user/assistant only).

    System injects (self-improvement Soul, knowledge, priority notes) stay in
    the checkpointer for the model but must not surface as "You" bubbles when
    a Telegram season is opened in the Web UI.

    A user message keeps its row with its fenced blocks taken out: a file or
    an image sent on a chat app carries its parsed excerpt in a fence, and the
    whole message was dropped as an inject (2026-10-23). With no user row
    between them, the next turn's approval card made the previous answer look
    unfinished, and that turn's answer was written over it.
    """
    dicts = []
    for m in langgraph_messages:
        role = "user"
        content = ""
        if isinstance(m, dict):
            role = m.get("role") or "user"
            content = m.get("content") or ""
        else:
            cls_name = m.__class__.__name__
            if cls_name == "AIMessage":
                role = "assistant"
            elif cls_name == "SystemMessage":
                role = "system"
            elif cls_name == "HumanMessage":
                role = "user"
            elif cls_name == "ToolMessage":
                role = "tool"
            else:
                role = "user"
            content = getattr(m, "content", "")

        if isinstance(content, list):
            content = " ".join(
                b.get("text", "") if isinstance(b, dict) else str(b)
                for b in content
            )
        text = str(content or "").strip()
        if role == "user" and "<kazma:data" in text:
            text = _without_fenced_blocks(text).strip()
        if not text:
            continue
        # Never put system/tool injects in the human-readable transcript
        if role in ("system", "tool"):
            continue
        if role not in ("user", "assistant"):
            continue
        if _is_internal_prompt_inject(text):
            continue
        dicts.append({"role": role, "content": text})
    return dicts


_WEB_EXTRAS = (
    "turn_id",
    "parts",
    "activity",
    "open",
    "pending",
    "model",
    "ts",
    "tokens",
    "cost",
)


def _merge_transcript(existing: list, converted: list) -> list:
    """Checkpoint text for new rows; parts/turn_id from the web row survive.

    A wholesale replace with converted dicts used to strip CoT from a
    finished Telegram turn the moment it landed in the sidebar.
    """
    existing = [m for m in (existing or []) if isinstance(m, dict)]
    converted = [m for m in (converted or []) if isinstance(m, dict)]
    by_turn: dict[str, dict[str, Any]] = {}
    by_key: dict[tuple[Any, str], dict[str, Any]] = {}
    for m in existing:
        tid = str(m.get("turn_id") or "")
        if tid:
            by_turn[tid] = m
        by_key[(m.get("role"), str(m.get("content") or ""))] = m

    out: list[dict[str, Any]] = []
    used_turns: set[str] = set()
    used_keys: set[tuple[Any, str]] = set()
    for m in converted:
        row = dict(m)
        tid = str(row.get("turn_id") or "")
        prev = by_turn.get(tid) if tid else None
        if prev is None:
            prev = by_key.get((row.get("role"), str(row.get("content") or "")))
        if prev is not None:
            for key in _WEB_EXTRAS:
                if not row.get(key) and prev.get(key) not in (None, "", []):
                    row[key] = prev[key]
            prev_tid = str(prev.get("turn_id") or "")
            if prev_tid:
                used_turns.add(prev_tid)
        used_keys.add((row.get("role"), str(row.get("content") or "")))
        if tid:
            used_turns.add(tid)
        out.append(row)

    for m in existing:
        if m.get("role") != "assistant":
            continue
        tid = str(m.get("turn_id") or "")
        key = (m.get("role"), str(m.get("content") or ""))
        if tid and tid in used_turns:
            continue
        if key in used_keys:
            continue
        if m.get("open") or m.get("pending") or m.get("parts") or m.get("activity"):
            out.append(m)
            if tid:
                used_turns.add(tid)
    return out


def _sync_platform_session_to_web(thread_id: str, platform: str, metadata: dict[str, Any], messages: list,
                                  *, author: str = "", at_pause: bool = False) -> None:
    """Synchronize platform session to Web UI for seamless season takeover.

    The web session_id **is** the gateway thread_id (``gw-telegram-…``), so
    opening that season in the chat sidebar continues the same LangGraph
    checkpointer used by Telegram/Discord/Slack.

    *author* is the account that sent the message the turn opened with (the
    bound asker: the newest one at its start, and at its pause the one it is
    by then); every user row keeps its author
    (``reply_sink.carry_authors``), so whose turn it is reads the same as on the
    web (S3-06 follow-up: a group's member could steer or stop another
    member's turn).
    """
    try:
        from kazma_core.sessions.directory import canonical_web_session
        from kazma_ui.reply_sink import carry_authors
        from kazma_ui.session_manager import get_session_manager
        store = get_session_manager()
        session = canonical_web_session(thread_id) or store.get_or_create(thread_id)
        session.thread_id = thread_id
        converted = _convert_messages_to_dicts(messages)
        existing = list(session.messages or [])
        # Prefer richer checkpoint-derived history when available; never wipe
        # a longer UI transcript with an empty convert. Extras (parts, turn_id)
        # always ride over from the web row so a finished platform turn does
        # not land in the sidebar as text-only.
        if converted:
            session.messages = carry_authors(existing, _merge_transcript(existing, converted), author, at_pause=at_pause)

        username = metadata.get("username") or metadata.get("display_name") or "user"
        plat = (platform or "chat").capitalize()
        if not session.title or session.title.startswith("Linked "):
            session.title = f"{plat} · {username}"
        store.put(session)
        try:
            from kazma_core.sessions.directory import stamp_last_platform

            stamp_last_platform(thread_id, platform)
        except Exception:
            pass
        logger.info(
            "[agent-handler] Synced platform season %s → web (platform=%s msgs=%d)",
            thread_id,
            platform,
            len(session.messages),
        )
    except Exception as exc:
        if _not_saved_to_the_web(thread_id, exc):
            return
        logger.debug("[agent-handler] Failed to sync session to Web UI: %s", exc)


def _not_saved_to_the_web(thread_id: str, exc: BaseException) -> bool:
    """Say a refused save of a chat app's turn (Spaces enforced): True when
    it was one. The chat's row was read as none before, and made anew; read
    as refused, the save is lost, so it is said as every lost save is."""
    from kazma_core.db.pg_helpers import is_space_refusal

    if not is_space_refusal(exc):
        return False
    logger.warning("[agent-handler] thread=%s: the chat's row is refused, so this turn is not saved to the "
                   "transcript (%s)", thread_id[:12], type(exc).__name__)
    from kazma_core.observability.ops_alerts import alert

    try:
        alert(
            "reply.persist_failed",
            "A reply was produced but NOT saved to the transcript.",
            f"thread={thread_id[:12]}: the database refused the chat's row for its space. The reply is in the "
            "chat app and in the checkpoint; the transcript does not have it.",
            severity="error",
        )
    except (RuntimeError, OSError, ValueError):
        logger.warning("[agent-handler] thread=%s: the alert was not sent", thread_id[:12], exc_info=True)
    return True



def _rewind_memory_note(memory: Any, what: str) -> str:
    """The rest of a /undo or /edit reply: what happened to memory (FA-102).

    It said "and what Kazma remembered from it" whatever the rewind's answer,
    and a locked memory database journaled nothing."""
    answer = memory if isinstance(memory, dict) else {}
    if answer.get("ok"):
        return f", and forgot what Kazma remembered from {what}."
    if answer.get("error") == "chat required":  # no chat to rewind in memory
        return "."
    if answer.get("pending"):
        return (f". Memory could not be updated yet: Kazma will forget what it remembered "
                f"from {what} within a few minutes.")
    return (f". Kazma could not take back what it remembered from {what}: forget it on the "
            "Memory page if it matters.")


def _turn_tool_names(messages: list) -> list[str]:
    """The tools the running turn called: after its last user message."""
    start = 0
    for i, m in enumerate(messages):
        if isinstance(m, dict) and m.get("role") in ("user", "human"):
            start = i + 1
    names: list[str] = []
    for m in messages[start:]:
        if not isinstance(m, dict):
            continue
        for call in m.get("tool_calls") or []:
            if isinstance(call, dict):
                fn = call.get("function") if isinstance(call.get("function"), dict) else {}
                name = call.get("name") or fn.get("name")
                if name:
                    names.append(str(name))
        if m.get("role") == "tool" and m.get("name"):
            names.append(str(m["name"]))
    return list(dict.fromkeys(names))


def _settle_recursion_partial(thread_id: str, partial: str) -> bool:
    """A turn hit the recursion limit with salvaged progress (AGENTS.md §25).

    Keeps the Partial as the thread's continue context, so a reply of
    "Proceed" resumes from it, and pauses a running long task: the next
    message is a fresh command, not a mission follow-up (the 2026-08-19
    Telegram desync). Returns whether a long task was running.

    This ran inline behind ``except Exception: pass``, importing a name
    removed on 2026-09-04 (``record_budget_exhausted``): the import failed
    every time, so from then until 2026-09-26 no Partial was kept and no
    long task paused. ``tests/test_imports.py`` checks every imported name.
    """
    from kazma_core.agent.long_task import (
        is_long_task_active,
        pause_long_task,
        record_long_task_event,
        store_continue_context,
    )

    was_long = is_long_task_active(thread_id)
    store_continue_context(thread_id, summary=partial, reason="recursion")
    if was_long:
        pause_long_task(thread_id, reason="recursion")
    record_long_task_event("budget_recursion")
    return was_long

async def _persist_hitl_pause(
    graph: Any,
    config: dict[str, Any],
    *,
    thread_id: str,
    platform: str,
    metadata: dict[str, Any],
    messages: list,
    streamed_text: str = "",
) -> None:
    """Bind the platform season and persist open narration on HITL pause.

    Resume already runs through ``invoke_turn``. Pause used to return after
    the approval prompt with nothing written, so a web takeover (or a later
    approve with no session) lost the pre-approval notes. Does not put
    ``chat_id`` into graph state (AGENTS.md §2).
    """
    from kazma_core.spaces.scope import bound_asker

    # The turn stays its asker's: from a state it trimmed, "yes" of two people
    # named nobody, and the paused turn passed to the chat's opener.
    await asyncio.to_thread(_sync_platform_session_to_web, thread_id, platform, metadata, messages,
                            author=bound_asker() or "", at_pause=True)
    try:
        from kazma_ui.turn_runtime import close_turn

        await close_turn(
            graph,
            config,
            thread_id=thread_id,
            interrupted=True,
            streamed_text=streamed_text or "",
        )
    except Exception:
        logger.debug(
            "[agent-handler] HITL pause persist skipped thread=%s",
            thread_id[:12],
            exc_info=True,
        )


async def _rebuild_turn_messages(
    graph: Any,
    config: dict[str, Any],
    turn_messages: list[Any],
    fallback_text: str,
) -> list[dict[str, Any]]:
    """This turn's messages on the chat's history (the checkpoint).

    ``SupervisorState.messages`` has no reducer: the input replaces the
    checkpoint's list, so the turn is rebuilt on its history. Two things the
    turn already holds go through the rebuild:

    - its notes (the long-task continue context, §25). Passed as ``None``
      until 2026-09-29, the rebuilt list replaced the state and dropped the
      "Proceed" directive whenever the chat had history;
    - its message's parts. The question used to be ``str(content)``: a photo
      for a vision model (``build_user_content`` returns text + ``image_url``
      parts) reached the model as the printed list, base64 and all, and no
      image. The text parts are the question; the parts go back on it.
    """
    from kazma_core.agent.turn_input import build_turn_messages

    content: Any = ""
    for m in reversed(turn_messages):
        if isinstance(m, dict) and m.get("role") == "user":
            content = m.get("content") or ""
            break
    if isinstance(content, list):
        user_text = " ".join(
            str(part.get("text") or "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        ).strip()
    else:
        user_text = str(content or "")
    if not user_text and not isinstance(content, list):
        user_text = (fallback_text or "").strip()
    turn_system = [
        m for m in turn_messages if isinstance(m, dict) and m.get("role") == "system"
    ]
    rebuilt = await build_turn_messages(
        graph,
        config,
        user_text=user_text,
        system_messages=turn_system or None,
        fallback_history=None,
    )
    if isinstance(content, list) and rebuilt and rebuilt[-1].get("role") == "user":
        rebuilt[-1] = {**rebuilt[-1], "content": content}
    return rebuilt


def _clean_prior_messages(prior: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Repair incomplete tool-call chains in the loaded checkpoint history.

    A checkpoint saved mid-interrupt (graph paused at HITL gate) contains an
    assistant message with ``tool_calls`` but no corresponding ``tool``
    messages.  Sending such a sequence to the LLM provider raises HTTP 400:
    ``"An assistant message with 'toolcalls' must be followed by tool messages"``.

    Dangling chains can also sit MID-history: before full sanitization, a 400
    error turn was committed on top of the broken chain, poisoning the thread
    permanently (tail-only cleaning never reached it). Prefer the core
    full-history sanitizer; fall back to tail-only cleaning if kazma_core is
    unavailable.
    """
    try:
        from kazma_core.agent.graph_builder import sanitize_tool_chains

        return sanitize_tool_chains(prior)
    except ImportError:
        pass

    # Fallback: walk backwards from the end and remove trailing assistant
    # tool-call messages that lack their tool responses.
    result = list(prior)
    while result:
        last = result[-1]
        role = last.get("role")
        # If last message is an assistant with tool_calls, check if all
        # tool_call_ids have matching tool responses in the NEXT message(s).
        if role == "assistant" and last.get("tool_calls"):
            # Check next messages (they would follow this assistant msg)
            # But since this is the LAST message, there ARE no next messages.
            # This means tool responses are missing — drop this message.
            result.pop()
            continue
        # If last message is a tool response, verify the preceding assistant
        # message's tool_calls are all accounted for.
        if role == "tool":
            # Walk backwards to find the preceding assistant tool_calls message
            # and verify all its tool_call_ids have responses.
            idx = len(result) - 2
            pending_ids: set[str] = set()
            while idx >= 0:
                m = result[idx]
                if m.get("role") == "assistant" and m.get("tool_calls"):
                    pending_ids = {tc.get("id") for tc in m["tool_calls"]}
                    break
                idx -= 1
            if pending_ids:
                # Collect all tool_call_ids that have responses AFTER the assistant msg
                responded: set[str] = set()
                for m in result[idx + 1:]:
                    if m.get("role") == "tool":
                        responded.add(m.get("tool_call_id", ""))
                missing = pending_ids - responded
                if missing:
                    # Incomplete chain — truncate from the assistant message onward
                    result = result[:idx]
                    continue
            break  # Last message is a complete tool response
        break  # Last message is user or plain assistant — clean
    return result


# F7: cap for the Majlis fast-path. A greeting/farewell longer than this is
# assumed to carry a real request after the pleasantry and must reach the graph.
_MAJLIS_FAST_PATH_MAX_LEN = 60


async def _majlis_fast_path_reply(text: str, *, sender_id: str = "") -> str | None:
    """Return a canned cultural reply iff *text* is a SHORT pure greeting/farewell.

    Uses the live :class:`MajlisProtocol` orchestrator (per-sender phase
    machine). F7: only short-circuit when the message is ONLY a
    greeting/farewell. Fail-open: any error returns None.
    """
    if len((text or "").strip()) > _MAJLIS_FAST_PATH_MAX_LEN:
        return None
    try:
        from kazma_core.majlis_runtime import maybe_majlis_short_circuit

        return await maybe_majlis_short_circuit(text, sender_id=sender_id)
    except Exception:
        return None


def _outbound_attachments(text: str, platform: str, raw_attachments: Any) -> list[Attachment]:
    """The files a send carries: those handed in, and for Telegram the files
    its text names under the auto-attach roots. Reads files: run in a thread.

    An attachment carries its bytes (``send_file_message`` resolves a path
    with the tool's own path rules). A ``path`` entry used to be read here
    with no check at all; nothing passed one.
    """
    attachments: list[Attachment] = []
    if raw_attachments and isinstance(raw_attachments, list):
        for att in raw_attachments:
            if not isinstance(att, dict):
                continue
            if not att.get("data"):
                logger.warning("[gateway-send] attachment %r has no data; not sent", att.get("filename"))
                continue
            attachments.append(Attachment(
                kind=att.get("kind", "file"),
                filename=att.get("filename", "file"),
                mime=att.get("mime", "application/octet-stream"),
                data=att["data"],
            ))
    if platform == "telegram":
        from kazma_gateway.agent_handler.attachments import find_auto_attach_paths

        for fpath in find_auto_attach_paths(text):
            if any(a.filename == fpath.name for a in attachments):
                continue
            try:
                attachments.append(Attachment(
                    kind="document",
                    filename=fpath.name,
                    mime="application/pdf" if fpath.suffix.lower() == ".pdf" else "application/octet-stream",
                    data=fpath.read_bytes(),
                ))
            except OSError as exc:
                logger.warning("[telegram] auto-attach file failed: %s", exc)
    return attachments


def make_gateway_send_handler(manager: Any, store: Any):
    """send_message backend: parse platform: off target_id, GatewayManager.send.

    Used for telegram, discord, and slack so cron delivery_target fires
    on every configured platform (audit H-2). SessionStore is keyed by
    thread ids (gw-…), never by platform-prefixed target ids.

    Answers ``sent:<target>`` when the platform took the message and an
    ``Error: ...`` when it did not (``send_message.send_failed`` reads it).
    It answered "sent" whatever ``GatewayManager.send`` said, so a reminder a
    platform refused, and the agent's own sends, were reported delivered
    (2026-10-02).
    """

    async def _handler(target_id: str, text: str, **kwargs: Any) -> str:
        platform = "telegram"
        raw = str(target_id)
        if ":" in raw:
            platform = raw.split(":", 1)[0].lower() or "telegram"
        ctx = None
        if raw.startswith("gw-"):
            ctx = await store.get(target_id)
        if not ctx:
            ctx = {"thread_id": target_id}
        out_ctx = dict(ctx)
        if platform == "telegram":
            out_ctx["parse_mode"] = "HTML"
            out_text: str = md_to_tg_html(text)
        else:
            out_text = text
        # No send carries HITL approval buttons: an approval card is the
        # gate's own (§7, §30), bound to its interrupt. The agent's
        # send_approval_request put the real card's buttons on a message
        # bound to none (audit 2026-10-26 AUD-060).
        if kwargs.get("reply_markup"):
            out_ctx["reply_markup"] = kwargs["reply_markup"]
        if isinstance(kwargs.get("run_card"), dict):
            # The run supervisor's incident card: one button per action
            # (kazma_core.runs.notify, kazma_gateway.run_cards).
            from kazma_gateway.run_cards import apply_run_card_markup

            out_ctx = apply_run_card_markup(out_ctx, platform=platform, run_card=kwargs["run_card"], text=text)
        outbound_attachments = await asyncio.to_thread(
            _outbound_attachments, text, platform, kwargs.get("attachments"),
        )

        # Not durable in the chat outbox: the caller reads this answer and
        # keeps its own retries (the scheduled jobs' outbox, the agent's
        # tool); two outboxes would deliver it twice (resilience plan F3).
        outbound = OutboundMessage(
            target_id=target_id, text=out_text, context_metadata=out_ctx,
            attachments=outbound_attachments, durable=False,
        )
        if not await manager.send(outbound):
            return f"Error: {platform} did not take the message for {target_id}"
        return f"sent:{target_id}"

    return _handler


def create_graph_handler(
    graph: Any = None,
    manager: Any = None,  # GatewayManager (avoid circular import)
    system_prompt: str = "",
    cost_breaker: Any = None,
    store: SessionStore | None = None,
    graph_getter: Callable[[], Any] | None = None,
) -> Callable[[IncomingMessage], Awaitable[None]]:
    """Create an async handler that processes messages through LangGraph.

    Args:
        graph:          Compiled LangGraph supervisor graph (snapshot; prefer
                        *graph_getter* so model switches rebind live).
        manager:        GatewayManager instance (for send() routing).
        system_prompt:  System prompt for the agent.
        cost_breaker:   Optional CostCircuitBreaker for budget control.
        store:          SessionStore for platform context persistence.
                        Falls back to in-memory store if not provided.
        graph_getter:   Optional callable returning the live compiled graph
                        (e.g. ``lambda: holder["graph"]``). When set, every
                        turn resolves the graph fresh so web UI model switches
                        apply to Telegram/Discord/Slack without re-registering
                        the handler.

    Returns:
        Async handler function compatible with manager.on_message().
    """
    # Use provided store or fall back to in-memory
    _store = store or _InMemoryStore()
    _fallback_graph = graph
    _graph_getter = graph_getter

    def _resolve_graph() -> Any:
        if _graph_getter is not None:
            try:
                g = _graph_getter()
                if g is not None:
                    return g
            except Exception as exc:
                logger.debug("[agent-handler] graph_getter failed: %s", exc)
        return _fallback_graph

    class _LiveGraph:
        """Proxy so nested helpers always hit the live holder graph."""

        def __getattr__(self, name: str) -> Any:
            g = _resolve_graph()
            if g is None:
                raise RuntimeError("Agent graph execution engine not initialized")
            return getattr(g, name)

        def __bool__(self) -> bool:
            return _resolve_graph() is not None

    # Shadow the snapshot with a live proxy — existing graph.ainvoke / aget_state
    # call sites keep working and follow model rebinds.
    graph = _LiveGraph()

    # Per-sender session tracking (sender_id → thread_id).
    # Guarded by _sessions_lock because concurrent handler invocations for
    # different senders read/write this shared dict.
    #
    # Bounded LRU: evicts the least-recently-used sender when the store
    # exceeds _MAX_DICT_ENTRIES (default 10 000).
    _sessions: OrderedDict[str, str] = OrderedDict()
    _sessions_lock = asyncio.Lock()

    # Session TTL: entries survive agent replies (for crash-recovery routing)
    # and are evicted lazily by this many seconds of inactivity.
    # FOOTGUN: do NOT look up chat_id / user_id here for jobs older than
    # this TTL (reminders, HITL cards, cron). Cron captures delivery_target
    # at schedule time. Helper:
    # kazma_core.sessions.ttl.refuse_session_lookup_for_durable_job
    from kazma_core.sessions.ttl import SESSION_TTL_SECONDS as _session_ttl_seconds

    async def _get_thread_lock(thread_id: str) -> asyncio.Lock:
        """The thread's checkpoint-mutation lock, shared with every transport.

        Two concurrent messages for the same thread_id must not interleave
        graph.ainvoke() / checkpoint writes. This was a lock of the gateway's
        own, so a web restore, fork or approval on the same thread did not
        wait for a gateway turn (Time Travel audit TT-04). It is now
        ``kazma_ui.thread_locks.thread_mutation`` (bounded, per event loop,
        reentrant for the task that holds it).
        """
        from kazma_ui.thread_locks import thread_mutation

        return thread_mutation(thread_id)

    # An approval that expires on a chat app's turn is finished here, and its
    # answer and next card go back to the chat (the watchdog's own resume
    # reaches only the web journal).
    if manager is not None:
        try:
            from kazma_ui.hitl_timeout import register_chat_app_resumer

            from .hitl import CHAT_APP_PLATFORMS, make_timeout_resumer

            register_chat_app_resumer(
                CHAT_APP_PLATFORMS, make_timeout_resumer(graph, manager, _get_thread_lock),
            )
            # A turn a restart cut off goes back to its chat (resilience plan C1).
            from kazma_ui.turn_resume import register_chat_app_continuer

            from .hitl import make_continue_resumer

            register_chat_app_continuer(make_continue_resumer(graph, manager, _get_thread_lock))
        except ImportError:
            logger.warning("[agent-handler] chat-app timeout resume not registered", exc_info=True)

    async def handler(msg: IncomingMessage) -> None:
        """Process a single IncomingMessage through the agent graph."""
        from kazma_core.agent.command_catalog import normalize_telegram_command

        if msg.platform == "telegram":
            normalized = normalize_telegram_command(msg.text or "", (msg.context_metadata or {}).get("bot_username", ""))
            if normalized is None:
                return
            msg.text = normalized
        sender = msg.sender_id

        # Where the message works once Spaces is enforced (S3-03): the
        # sender's linked account, in the space their direct chat chose or the
        # shared space the group is bound to. Its chat is that space's alone
        # (a sender key that carries the space), so the thread is found by it.
        place = await _chat_place_or_answer(msg)
        if place is _ANSWERED:
            return
        if place is not None:
            sender = place.sender_key
        qualified = sender != msg.sender_id

        # Resolve thread_id using standardized resolver (synchronized).
        # ConfigStore / existing seasons win over the in-memory cache so a
        # /session take-over (or a restart) cannot mint a twin Telegram row.
        async with _sessions_lock:
            found = None
            try:
                from kazma_core.sessions.directory import find_mouth_thread

                # The sessions directory is a settings read (audit 2026-10-26 AUD-111).
                # A space's own chat is never found by the person's name: the
                # newest season of that name may be another space's.
                found = await asyncio.to_thread(
                    find_mouth_thread,
                    sender,
                    platform=msg.platform,
                    username="" if qualified else str(
                        (msg.context_metadata or {}).get("username")
                        or (msg.context_metadata or {}).get("display_name")
                        or ""
                    ),
                )
            except Exception:
                logger.debug("[agent-handler] find_mouth_thread failed", exc_info=True)
            if found:
                _sessions[sender] = found
                _sessions.move_to_end(sender)
                thread_id = found
            elif sender in _sessions:
                _sessions.move_to_end(sender)
                thread_id = _sessions[sender]
            else:
                _sessions[sender] = await asyncio.to_thread(_resolve_thread_in_place, msg, sender)
                while len(_sessions) > _MAX_DICT_ENTRIES:
                    _sessions.popitem(last=False)
                thread_id = _sessions[sender]
            if thread_id.startswith("gw-"):
                _begin_again(thread_id)
            elif _chat_was_deleted(thread_id):
                # The web chat this sender had taken over is gone: their
                # message starts the chat app's own.
                _sessions.pop(sender, None)
                await asyncio.to_thread(_forget_mouth, sender)
                thread_id = await asyncio.to_thread(_resolve_thread_in_place, msg, sender)
                _begin_again(thread_id)
                _sessions[sender] = thread_id
            try:
                from kazma_core.sessions.directory import remember_sender_thread

                await asyncio.to_thread(remember_sender_thread, sender, thread_id)
            except Exception:
                logger.debug("[agent-handler] remember_sender_thread failed", exc_info=True)

        # Inject the resolved thread_id into context_metadata
        # so _build_initial_state can pick it up
        msg.context_metadata["thread_id"] = thread_id

        # ── Typing keepalive (native "…typing" while the agent works) ──
        # Reactions (👀) are secondary; Telegram typing expires ~5s without refresh.
        typing_target = _build_target_id(msg.platform, msg.context_metadata)
        try:
            from kazma_gateway.typing_keepalive import get_typing_keepalive

            adapter = None
            for a in getattr(manager, "adapters", []) or []:
                if getattr(a, "name", None) == msg.platform:
                    adapter = a
                    break
            typing_fn = getattr(adapter, "_trigger_typing", None) if adapter else None
            if typing_fn is not None:
                await get_typing_keepalive().start(typing_target, typing_fn)
        except Exception:
            logger.debug("[agent-handler] typing keepalive start skipped", exc_info=True)

        # ── Bind delivery target for this turn ──────────────────────
        # Best-effort transport-layer bind so tools (schedule_task) can capture
        # the chat the reminder should return to. The authoritative bind lives
        # in the tool-worker node (graph_builder.py), which re-sets this from
        # the state's `_gateway` block — transport-layer ContextVars do not
        # reliably cross into LangGraph node execution (same caveat as the
        # thread_id bind above). Reuses the already-computed typing_target.
        _delivery_token = None
        try:
            from kazma_core.tools.send_message import set_current_delivery_target

            _delivery_token = set_current_delivery_target(typing_target)
        except Exception:
            logger.debug("[agent-handler] delivery-target bind skipped", exc_info=True)

        try:
            await _handler_body_in_its_space(msg, thread_id, place)
        finally:
            try:
                from kazma_gateway.typing_keepalive import get_typing_keepalive

                await get_typing_keepalive().stop(typing_target)
            except Exception:
                pass
            # Restore the delivery-target ContextVar (best-effort transport
            # bind; the authoritative bind lives in the tool-worker node).
            if _delivery_token is not None:
                try:
                    from kazma_core.tools.send_message import reset_current_delivery_target

                    reset_current_delivery_target(_delivery_token)
                except Exception:
                    pass

    async def _chat_place_or_answer(msg: IncomingMessage) -> Any:
        """Once Spaces is enforced (S3-03): ``/space`` is answered here
        (:data:`_ANSWERED`), and every other message gets its place
        (``chat_apps.chat_place``) -- or is answered or left when it has none
        (an unbound group, a sender who is not a member of the group's space,
        a sender with no link). None before Spaces: nothing changes."""
        from kazma_core.spaces.scope import spaces_enforced

        if not spaces_enforced():
            return None
        from kazma_core.spaces import chat_apps
        from kazma_core.spaces.identity import IdentityUnavailable

        meta = dict(msg.context_metadata or {})
        target = _build_target_id(msg.platform, msg.context_metadata)
        try:
            if chat_apps.is_space_command(msg.text):
                said = await asyncio.to_thread(
                    chat_apps.space_command, msg.platform, meta, msg.sender_id or "", msg.text or "")
                if said:
                    await manager.send(OutboundMessage(target_id=target, text=said,
                                                       context_metadata=msg.context_metadata))
                return _ANSWERED
            place = await asyncio.to_thread(
                chat_apps.chat_place, msg.platform, meta, msg.sender_id or "", msg.text)
        except IdentityUnavailable:
            logger.warning("[agent-handler] a %s message was not run: accounts cannot be read",
                           msg.platform)
            await manager.send(OutboundMessage(
                target_id=target,
                text=language_lock.in_their_language(
                    msg.text, "Kazma cannot read its accounts right now, so the message was not run. "
                    "Send it again in a moment.",
                    "لا يستطيع Kazma قراءة حساباته الآن، فلم تُنفَّذ الرسالة. أرسلها مرة أخرى بعد قليل."),
                context_metadata=msg.context_metadata,
            ))
            return _ANSWERED
        if place.scope is None:
            logger.info("[agent-handler] a %s message was not run: %s", msg.platform, place.refusal)
            if place.group and place.refusal == "not_a_member" and _is_hitl_decision(msg.text):
                # A press on a card in a group by someone outside its space
                # (S3-04): told it is not theirs, nothing changed -- in both
                # languages, as no card of theirs says which.
                await manager.send(OutboundMessage(target_id=target, text=_hitl._not_yours_text({}, ""),
                                                   context_metadata=msg.context_metadata))
                return _ANSWERED
            if place.reply:
                await manager.send(OutboundMessage(target_id=target, text=place.reply,
                                                   context_metadata=msg.context_metadata))
            return _ANSWERED
        return place

    async def _handler_body_in_its_space(msg: IncomingMessage, thread_id: str,
                                         place: ChatPlace | None = None) -> None:
        """Run the message in the space a chat app works in
        (``kazma_core.spaces.chat_apps``): nothing bound before Spaces; once
        enforced, as the sender's linked account in the place the message
        works in (S3-03), and a chat of another space is refused with a
        reply -- before anything of the chat is read or built."""
        from kazma_core.spaces.chat_apps import (
            ChatInAnotherSpace,
            ChatRecordUnreadable,
            chat_app_scope,
        )
        from kazma_core.spaces.scope import bind_scope

        try:
            # The thread record store, on a first asking (off the loop).
            bound = await asyncio.to_thread(chat_app_scope, thread_id, place)
        except ChatInAnotherSpace as exc:
            unreadable = isinstance(exc, ChatRecordUnreadable)
            logger.info("[agent-handler] a %s message refused: %s", msg.platform,
                        "the chat's record cannot be read" if unreadable
                        else "it reached a chat of another space")
            if unreadable:
                # Said for what it is: the record store failed, and a retry
                # may work. Never "another space" over a chat that may be
                # this sender's own.
                reply = language_lock.in_their_language(
                    msg.text,
                    "Kazma cannot read this chat's record right now, so the message was not "
                    "run. Send it again in a moment.",
                    "لا يستطيع Kazma قراءة سجل هذه المحادثة الآن، فلم تُنفَّذ الرسالة. "
                    "أرسلها مرة أخرى بعد قليل.",
                )
            else:
                reply = language_lock.in_their_language(
                    msg.text,
                    "This chat belongs to another space than the one this chat works in: send /new "
                    "to start a chat here, or /space to see where it works.",
                    "هذه المحادثة تخص مساحة غير التي تعمل فيها هذه الدردشة: أرسل /new لبدء محادثة هنا، "
                    "أو /space لترى أين تعمل.",
                )
            await manager.send(OutboundMessage(
                target_id=_build_target_id(msg.platform, msg.context_metadata),
                text=reply,
                context_metadata=msg.context_metadata,
            ))
            return
        if bound is None:
            await _handler_body(msg, thread_id)
            return
        with bind_scope(bound.space_id, bound.asker):
            if not _is_hitl_decision(msg.text):
                # A paused card is its asker's (S3-04): another member's
                # message -- a new request, a steer, an abort -- would
                # discard it (LangGraph drops a pending interrupt when a new
                # turn starts), so it waits for them. In every chat: a
                # direct chat switched to another member's chat too (the
                # stage 3 review, M3). Asked again under the thread lock
                # (``_handler_body``): a message queued behind the turn that
                # paused passed this check before the card existed.
                waiting = await _waits_on_someone_else(thread_id)
                if waiting:
                    await _say_card_waits(msg, waiting)
                    return
            await _handler_body(msg, thread_id, place.sender_key if place is not None else "")

    async def _say_card_waits(msg: IncomingMessage, waiting: str) -> None:
        """Tell the sender their message waits: the chat's card is *waiting*'s."""
        logger.info("[agent-handler] a %s message waits: a card there is someone else's", msg.platform)
        if not await manager.send(OutboundMessage(
            target_id=_build_target_id(msg.platform, msg.context_metadata),
            text=language_lock.in_their_language(
                msg.text,
                f"An approval in this chat waits for {waiting}; send your message "
                "after they answer it.",
                f"هناك موافقة في هذه المحادثة بانتظار {waiting}؛ أرسل رسالتك بعد أن "
                "يجيب عليها.",
            ),
            context_metadata=msg.context_metadata,
        )):
            logger.warning("[agent-handler] the %s sender was not told their message waits", msg.platform)

    async def _say_chat_gone(msg: IncomingMessage) -> None:
        """Tell the sender the chat they had taken over is gone."""
        logger.info("[agent-handler] a %s message was not run: its chat was deleted", msg.platform)
        if not await manager.send(OutboundMessage(
            target_id=_build_target_id(msg.platform, msg.context_metadata),
            text=language_lock.in_their_language(
                msg.text,
                "This chat was deleted or moved to another space, so your message was not run. "
                "Send it again to start a new chat.",
                "حُذفت هذه المحادثة أو نُقلت إلى مساحة أخرى، فلم تُنفَّذ رسالتك. "
                "أرسلها مرة أخرى لتبدأ محادثة جديدة.",
            ),
            context_metadata=msg.context_metadata,
        )):
            logger.warning("[agent-handler] the %s sender was not told their chat is gone", msg.platform)

    async def _waits_on_someone_else(thread_id: str) -> str:
        """The name of the person the thread's paused card waits on, when that
        is not the sender bound now; "" when none does (or no card waits).
        Reads nothing while the install does not enforce Spaces."""
        from kazma_core.spaces.scope import spaces_enforced
        from kazma_ui.hitl_answerers import waiting_for_someone_else

        if not spaces_enforced():
            return ""
        pending = await _check_graph_interrupt(
            graph, {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
        if not isinstance(pending, dict):
            return ""
        name = await asyncio.to_thread(
            waiting_for_someone_else, thread_id, pending, str(pending.get("interrupt_id") or ""))
        return name or ""

    async def _turn_control_refused(msg: IncomingMessage, thread_id: str, action: str,
                                    *, active: bool | None = None) -> bool:
        """Whether the sender may not do *action* to the chat's turn, and was
        told why (S3-06 follow-up): the web chat's rule,
        ``hitl_answerers.turn_control_refusal``, for ``/steer`` and ``/steer!``
        (``steer``: only the turn's asker), ``/abort`` and ``/stop``
        (``stop``: its asker or an owner of the space), ``/reset`` and
        ``/compact`` (``reset``: the chat's opener or an owner, never while
        another member's turn runs or waits). *active* (a turn runs or
        waits) is read when not given. Who it is that cannot be read
        refuses. Reads nothing while the install does not enforce Spaces."""
        from kazma_core.spaces.scope import spaces_enforced

        if not spaces_enforced() or not thread_id:
            return False
        import sqlite3

        from kazma_core.spaces.identity import IdentityUnavailable
        from kazma_ui.active_turns import is_turn_running
        from kazma_ui.hitl_answerers import turn_control_refusal, turn_lines

        if active is None:
            active = is_turn_running(thread_id) or isinstance(await _check_graph_interrupt(
                graph, {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}), dict)
        try:
            refusal = await asyncio.to_thread(turn_control_refusal, thread_id, action, active=bool(active))
        except (sqlite3.Error, OSError, IdentityUnavailable):
            logger.warning("[agent-handler] whose turn thread=%s is cannot be read; %s refused",
                           thread_id[:12], action, exc_info=True)
            refusal = ("identity_unavailable", "")
        if refusal is None:
            return False
        code, name = refusal
        logger.info("[agent-handler] %s on thread=%s refused: %s", action, thread_id[:12], code)
        english, arabic = turn_lines(action, code, name)
        ctx = msg.context_metadata
        out_text, out_ctx = _prepare_tg_outbound(
            msg, "⛔ " + language_lock.in_their_language(msg.text or "", english, arabic), ctx)
        await manager.send(OutboundMessage(
            target_id=_build_target_id(msg.platform, ctx), text=out_text, context_metadata=out_ctx))
        return True

    async def _handler_body(msg: IncomingMessage, thread_id: str, chat_key: str = "") -> None:
        """Inner handler body (typing keepalive wraps this). *chat_key* is the
        key the chat's season pointer is kept under in its space (S3-03,
        ``ChatPlace.sender_key``); "" before Spaces."""
        sender = msg.sender_id or "unknown"
        from kazma_core.agent.command_catalog import BY_NAME, INTERNAL_COMMANDS, command_name

        name = command_name(msg.text or "")
        if name and name.rstrip("!") not in BY_NAME and name not in INTERNAL_COMMANDS:
            await manager.send(OutboundMessage(
                target_id=_build_target_id(msg.platform, msg.context_metadata),
                text=f"Unknown command /{name}. Use /help to see the supported commands.",
                context_metadata=msg.context_metadata,
            ))
            return
        # Work slashes become graph turns (research / swarm dispatch / …).
        # Control slashes (help/list/status) stay on the intercepts below.
        try:
            from kazma_core.agent.slash_turns import rewrite_work_slash

            _rewritten = rewrite_work_slash(msg.text or "")
            if _rewritten:
                msg.text = _rewritten
        except Exception:
            logger.debug("[agent-handler] slash rewrite skipped", exc_info=True)
        # Cost breaker gate. Order matters: record the interaction FIRST —
        # record_user_interaction() un-halts a tripped breaker and refreshes
        # the budget by design. With the gate first, a tripped breaker
        # short-circuited every message (including /reset and /hitl approve)
        # before the reset could ever run — a permanent process-lifetime
        # lockout (audit 2026-08-26).
        if cost_breaker:
            cost_breaker.record_user_interaction()
        if cost_breaker and cost_breaker.should_halt():
            # Restore platform context for the reply
            ctx = await _store.get(thread_id)
            if not ctx:
                ctx = msg.context_metadata
            budget_text, budget_ctx = _prepare_tg_outbound(
                msg,
                language_lock.in_their_language(msg.text, "⚠️ This chat's budget is spent.",
                                  "⚠️ ميزانية الجلسة انتهت."),
                ctx,
            )
            await manager.send(
                OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=budget_text,
                    context_metadata=budget_ctx,
                )
            )
            return

        # Approval is a decision on existing work, never a new user turn.
        # Authorize BEFORE building state or refreshing its owner/context.
        text = (msg.text or "").strip().lower()
        if text.startswith("/hitl ") or text.startswith("hitl "):
            if await _handle_hitl_resume(
                msg, graph, {}, thread_id, _store, manager,
                lock_getter=_get_thread_lock,
            ):
                return

        from kazma_core.agent.capacity_commands import capacity_command_enables_yolo

        enables_yolo = text in ("/yolo", "/yolo on") or capacity_command_enables_yolo(
            msg.text or "", require_slash=False,
        )
        if enables_yolo and not await asyncio.to_thread(_sender_is_gateway_admin, msg):
            await manager.send(OutboundMessage(
                target_id=_build_target_id(msg.platform, msg.context_metadata),
                text="Not authorized: enabling YOLO requires a gateway admin.",
                context_metadata=msg.context_metadata,
            ))
            return

        # ── Build platform-agnostic state ──────────────────────────
        # A new operator request is a new decision, even when its args match
        # a recent failed/expired action. Keep throttling autonomous retries
        # within that turn; approval resumes above do not lift the throttle.
        _hitl.clear_approval_throttle(thread_id)
        state = await _build_initial_state(msg, _store)

        # §17: pin working memory (attachments, constraints) so the intent
        # engine sees them at iteration 0. No platform IDs enter _wm.
        try:
            from kazma_core.agent.turn_input import build_turn_working_memory

            # Derive the turn text the same way as the history restore below:
            # last user message in state, falling back to the raw platform
            # text. (Deep-audit 2026-08-19: `user_text` was referenced here
            # before its first assignment, so the NameError was swallowed and
            # this pin silently never ran on the gateway path.)
            _wm_text = ""
            for _m in reversed(list(state.get("messages") or [])):
                if isinstance(_m, dict) and _m.get("role") == "user":
                    _wm_text = str(_m.get("content") or "")
                    break
            if not _wm_text:
                _wm_text = (msg.text or "").strip()
            _wm = build_turn_working_memory(
                _wm_text,
                messages=state.get("messages"),
                client_attachments=msg.attachments or [],
            )
            if _wm:
                state.update(_wm)
        except Exception as _wm_exc:
            logger.debug("[agent-handler] WM pin skipped: %s", _wm_exc)

        try:
            from kazma_core.agent.long_task import resolve_turn_budgets

            _budgets = await asyncio.to_thread(resolve_turn_budgets, thread_id)  # audit 2026-10-26 AUD-111
            _recursion_limit = int(_budgets["recursion_limit"])
        except Exception:
            _recursion_limit = 100
        config = {
            "configurable": {"thread_id": thread_id, "checkpoint_ns": ""},
            "recursion_limit": _recursion_limit,
        }

        # ── Interactive model selector (/models, /_models_provider, /_models_select) ──
        model_handled = await _try_model_command(msg, _store, manager, thread_id)
        if model_handled:
            return

        # ── Clear task grant on new user message ──────────────────
        # The user sent a real message (not an HITL approval callback,
        # which returned above). This is the natural task boundary —
        # the previous task is done, safety re-engages.
        try:
            from kazma_core.safety.task_grants import clear_task_grant

            if clear_task_grant(thread_id):
                logger.info("[agent-handler] Task grant cleared (new user message) thread=%s", thread_id)
        except Exception:
            pass

        # ── /sessions /session /switch /new — pick or mint a season ─
        # Same directory as the Web sidebar. Switching binds this mouth
        # to an existing thread_id and moves delivery here (take-over).
        async with _sessions_lock:
            session_handled = await try_session_command(
                msg,
                thread_id=thread_id,
                sender=sender,
                store=_store,
                manager=manager,
                sessions_map=_sessions,
                prepare_outbound=_prepare_tg_outbound,
                chat_key=chat_key,
            )
        if session_handled:
            return

        # ── Checkpoint-mutating commands serialize per thread ─────
        # /reset, /compact, /undo, /edit, /replay, /fork all write the
        # LangGraph checkpointer. The main turn below acquires the same
        # per-thread lock -- the one every transport shares (TT-04); without
        # it, a command racing a running turn (or another command) corrupts
        # checkpoints/messages.
        from kazma_ui.thread_locks import thread_mutation

        cmd_lock = thread_mutation(thread_id)

        # ── /reset: Clear conversation checkpoints and settings ───
        if msg.text and msg.text.strip().lower() == "/reset":
            if await _turn_control_refused(msg, thread_id, "reset"):
                return
            # What the chat had running or waiting ends first, outside the
            # thread's lock a running turn holds (chat_runs_end: a turn
            # waiting on an approval stayed open with nothing running it).
            from kazma_ui.chat_runs_end import end_chat_runs

            await end_chat_runs(thread_id, reason="chat_cleared")
            async with cmd_lock:
                # 1. Delete checkpoints
                if hasattr(graph, "checkpointer") and graph.checkpointer:
                    try:
                        await graph.checkpointer.adelete_thread(thread_id)
                    except Exception as exc:
                        logger.error("[agent-handler] Failed to delete checkpoints on /reset: %s", exc)

                # 2. Delete ConfigStore active mapping. The chat's own key
                # in its space (S3-03), never the platform sender's: in a
                # space that pointer is another chat (the stage 3 review, L10).
                pointer = chat_key or sender
                try:
                    from kazma_core.config_store import get_config_store
                    await asyncio.to_thread(get_config_store().delete, f"active_thread.{pointer}")
                except Exception as exc:
                    logger.debug("[agent-handler] ConfigStore delete active_thread failed: %s", exc)

                # 3. Clear in-memory session cache
                async with _sessions_lock:
                    _sessions.pop(pointer, None)

                # 4. Delete from Web UI SessionManager
                try:
                    await asyncio.to_thread(_clear_web_chat, thread_id)
                except Exception as exc:
                    logger.debug("[agent-handler] Web UI session clear failed on /reset: %s", exc)

                # 5. Delete from platform session store
                try:
                    await _store.delete(thread_id)
                except Exception as exc:
                    logger.debug("[agent-handler] _store.delete failed: %s", exc)

                reply_msg = "🔄 Conversation cleared and reset to default. Starting fresh!"
                ctx = msg.context_metadata
                out_text, out_ctx = _prepare_tg_outbound(msg, reply_msg, ctx)
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=out_text,
                    context_metadata=out_ctx,
                ))
                logger.info("[agent-handler] /reset completed for thread=%s", thread_id)
            return

        # ── /compact: Force manually triggered context compaction ─
        if msg.text and msg.text.strip().lower() == "/compact":
            if await _turn_control_refused(msg, thread_id, "reset"):
                return
            async with cmd_lock:
                try:
                    state_obj = await graph.aget_state(config)
                    if state_obj and state_obj.values:
                        current_values = dict(state_obj.values)
                        current_values["needs_compaction"] = True
                        from kazma_ui.turn_runtime import invoke_turn as _invoke_compact

                        await _invoke_compact(
                            graph,
                            current_values,
                            config,
                            thread_id=thread_id,
                            persist=False,
                            budget=False,
                        )
                        reply_msg = "🗜️ Context compaction completed successfully! Your conversation history has been summarized and compressed."
                    else:
                        reply_msg = "🗜️ No conversation history found to compact yet."
                except Exception as exc:
                    logger.error("[agent-handler] /compact failed for thread=%s: %s", thread_id, exc)
                    reply_msg = "⚠️ Failed to compact context. (Compaction error)"

                ctx = await _store.get(thread_id) or msg.context_metadata
                out_text, out_ctx = _prepare_tg_outbound(msg, reply_msg, ctx)
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=out_text,
                    context_metadata=out_ctx,
                ))
                logger.info("[agent-handler] /compact completed for thread=%s", thread_id)
            return

        # ── /yolo: Toggle session YOLO safety bypass (TTL + audit) ─
        if msg.text and msg.text.strip().lower() in (
            "/yolo", "/yolo on", "/yolo off", "/yolo status",
        ):
            from kazma_core.safety.yolo import disable_yolo, enable_yolo, yolo_status

            cmd = msg.text.strip().lower()
            actor = msg.sender_id or "gateway"
            if cmd == "/yolo status":
                # The YOLO window is settings state (audit 2026-10-26 AUD-111).
                st = await asyncio.to_thread(yolo_status, thread_id)
                if st.get("active"):
                    rem = st.get("remaining_seconds")
                    ttl_note = f"Expires in ~{rem // 60}m." if rem is not None else "No auto-expiry."
                    reply_msg = f"🚀 YOLO is **ON**. {ttl_note}\nDisable: `/yolo off`"
                else:
                    reply_msg = "🛡️ YOLO is **OFF**. HITL is required for danger tools."
            elif cmd == "/yolo off":
                await asyncio.to_thread(disable_yolo, thread_id, actor=actor)
                reply_msg = "🛡️ YOLO deactivated. Safety gates are active again."
            else:
                from kazma_core.safety.yolo import YoloDisabledError

                try:
                    st = await asyncio.to_thread(enable_yolo, thread_id, actor=actor)
                except YoloDisabledError as exc:
                    # Policy-blocked (KAZMA_ALLOW_YOLO=0 / production) —
                    # tell the operator instead of letting the exception
                    # vanish into the gateway log ("no reply to /yolo").
                    reply_msg = f"🛡️ YOLO is blocked: {exc}"
                    ctx = await _store.get(thread_id) or msg.context_metadata
                    out_text, out_ctx = _prepare_tg_outbound(msg, reply_msg, ctx)
                    await manager.send(OutboundMessage(
                        target_id=_build_target_id(msg.platform, ctx),
                        text=out_text,
                        context_metadata=out_ctx,
                    ))
                    logger.warning(
                        "[agent-handler] /yolo blocked thread=%s", thread_id,
                    )
                    return
                rem = st.get("remaining_seconds")
                ttl_note = (
                    f"Auto-expires in ~{rem // 60}m."
                    if rem is not None
                    else "No auto-expiry."
                )
                reply_msg = (
                    "🚀 **YOLO ON** for this chat only.\n"
                    "Danger tools run without approval until `/yolo off` or TTL ends.\n"
                    f"{ttl_note}\n"
                    "⚠️ Use only when you fully trust this session."
                )

            ctx = await _store.get(thread_id) or msg.context_metadata
            out_text, out_ctx = _prepare_tg_outbound(msg, reply_msg, ctx)
            await manager.send(OutboundMessage(
                target_id=_build_target_id(msg.platform, ctx),
                text=out_text,
                context_metadata=out_ctx,
            ))
            logger.info("[agent-handler] /yolo cmd=%s thread=%s", cmd, thread_id)
            return

        # ── /long + /mission + /unrestricted + /long yolo ───────────
        # Capacity (rounds) and YOLO (HITL) stay independent primitives;
        # apply_capacity_command is the one combiner (Web/SSE/gateway).
        if msg.text:
            from kazma_core.agent.capacity_commands import (
                apply_capacity_command,
                is_capacity_command,
            )

            if is_capacity_command(msg.text, require_slash=False):
                actor = msg.sender_id or "gateway"
                # The chat's /long and /yolo records are settings (audit 2026-10-26 AUD-111).
                _cap = await asyncio.to_thread(
                    apply_capacity_command,
                    thread_id, msg.text, actor=actor, require_slash=False,
                )
                if _cap.rewrite_user_text:
                    msg.text = _cap.rewrite_user_text
                    logger.info(
                        "[agent-handler] /long action=%s thread=%s yolo=%s "
                        "(body falls through to graph)",
                        _cap.action, thread_id, _cap.yolo_active,
                    )
                else:
                    ctx = await _store.get(thread_id) or msg.context_metadata
                    out_text, out_ctx = _prepare_tg_outbound(msg, _cap.reply, ctx)
                    await manager.send(OutboundMessage(
                        target_id=_build_target_id(msg.platform, ctx),
                        text=out_text,
                        context_metadata=out_ctx,
                    ))
                    logger.info(
                        "[agent-handler] /long action=%s thread=%s yolo=%s",
                        _cap.action, thread_id, _cap.yolo_active,
                    )
                    return

        if msg.text:
            from kazma_core.agent.plan_mode import apply_plan_command, is_plan_command

            if is_plan_command(msg.text, require_slash=False):
                actor = msg.sender_id or "gateway"
                _pl = await asyncio.to_thread(
                    apply_plan_command,
                    thread_id, msg.text, actor=actor, require_slash=False,
                )
                if _pl.rewrite_user_text:
                    msg.text = _pl.rewrite_user_text
                elif _pl.handled:
                    ctx = await _store.get(thread_id) or msg.context_metadata
                    out_text, out_ctx = _prepare_tg_outbound(msg, _pl.reply, ctx)
                    await manager.send(OutboundMessage(
                        target_id=_build_target_id(msg.platform, ctx),
                        text=out_text,
                        context_metadata=out_ctx,
                    ))
                    logger.info(
                        "[agent-handler] /plan action=%s thread=%s",
                        _pl.action, thread_id,
                    )
                    return

        # ── /undo: Remove last assistant response ──────────────────
        if msg.text and msg.text.strip().lower() == "/undo":
            if await _turn_control_refused(msg, thread_id, "rewind"):
                return
            async with cmd_lock:
                undo_result = await _handle_undo(thread_id, config)
                ctx = await _store.get(thread_id) or msg.context_metadata
                undo_text, undo_ctx = _prepare_tg_outbound(msg, undo_result, ctx)
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=undo_text,
                    context_metadata=undo_ctx,
                ))
            return

        # ── /edit: Correct last assistant response ─────────────────
        # None = not an /edit command; "" = bare /edit (show usage)
        edit_match = _extract_edit_command(msg.text)
        if edit_match is not None:
            if edit_match.strip() and await _turn_control_refused(msg, thread_id, "rewind"):
                return
            async with cmd_lock:
                corrected_text, edit_result = await _handle_edit(thread_id, config, edit_match)
                ctx = await _store.get(thread_id) or msg.context_metadata
                edit_text, edit_ctx = _prepare_tg_outbound(msg, edit_result, ctx)
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=edit_text,
                    context_metadata=edit_ctx,
                ))
            return

        # ── /replay <n>: Restore from a snapshot (rewind in-place) ──
        replay_match = _extract_replay_command(msg.text)
        if replay_match is not None:
            if await _turn_control_refused(msg, thread_id, "rewind"):
                return
            async with cmd_lock:
                replay_result = await _handle_replay(thread_id, config, replay_match, msg)
                ctx = await _store.get(thread_id) or msg.context_metadata
                replay_text, replay_ctx = _prepare_tg_outbound(msg, replay_result, ctx)
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=replay_text,
                    context_metadata=replay_ctx,
                ))
            return

        # ── /fork <n>: Branch from a snapshot into a new thread ────
        fork_match = _extract_fork_command(msg.text)
        if fork_match is not None:
            async with cmd_lock:
                fork_result = await _handle_fork(thread_id, config, fork_match, msg, _store, sender)
                ctx = await _store.get(thread_id) or msg.context_metadata
                fork_text, fork_ctx = _prepare_tg_outbound(msg, fork_result, ctx)
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=fork_text,
                    context_metadata=fork_ctx,
                ))
            return

        # ── /steer <text> (soft) / /steer! <text> (hard) / /abort ────
        # Out-of-band signals to a RUNNING turn. These intercept BEFORE the
        # real turn's thread_lock so they don't queue behind the in-flight
        # ainvoke. Soft push + abort cancel are lock-free; hard resume and
        # the abort marker take cmd_lock (free: the turn is paused/cancelled).
        _steer_kind: str | None = None
        _steer_text = ""
        if msg.text:
            _st = msg.text.strip()
            _low = _st.lower()
            if _low == "/steer" or _low.startswith("/steer "):
                _steer_kind = "soft"
                _steer_text = _st.split(maxsplit=1)[1].strip() if " " in _st else ""
            elif _low == "/steer!" or _low.startswith("/steer! "):
                _steer_kind = "hard"
                _steer_text = _st.split(maxsplit=1)[1].strip() if " " in _st else ""

        if _steer_kind is not None:
            from kazma_core.agent.steer import (
                clear_all_steers,
                is_hard_steer_interrupt,
                push_hard_steer,
                push_soft_steer,
            )

            ctx = await _store.get(thread_id) or msg.context_metadata

            if not _steer_text:
                _usage = (
                    "🧭 *Steer a running task*\n\n"
                    "• `/steer <extra context>` — add info; I fold it into the next step.\n"
                    "• `/steer! <requirement>` — pause the task, inject it, then resume.\n\n"
                    "Use either while a task is running."
                )
                _u_text, _u_ctx = _prepare_tg_outbound(msg, _usage, ctx)
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=_u_text, context_metadata=_u_ctx,
                ))
                return

            # Only the turn's asker steers it (S3-06 follow-up, as on the web).
            if await _turn_control_refused(msg, thread_id, "steer", active=True):
                return

            if _steer_kind == "soft":
                from kazma_core.agent.task_ledger import steer_running_task

                if not (await asyncio.to_thread(steer_running_task, thread_id, _steer_text)):
                    push_soft_steer(thread_id, _steer_text)
                logger.info("[agent-handler] /steer soft thread=%s", thread_id[:12])
                _ok, _ok_ctx = _prepare_tg_outbound(
                    msg, "🧭 Steer noted — I'll fold it into the next step.", ctx,
                )
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=_ok, context_metadata=_ok_ctx,
                ))
                return

            # ── hard steer: queue, wait for the interrupt, resume ──
            push_hard_steer(thread_id, _steer_text)
            _p_text, _p_ctx = _prepare_tg_outbound(
                msg, "⏸️ Pausing the task to apply your steer…", ctx,
            )
            await manager.send(OutboundMessage(
                target_id=_build_target_id(msg.platform, ctx),
                text=_p_text, context_metadata=_p_ctx,
            ))
            _paused = None
            _deadline = time.monotonic() + 12.0
            while time.monotonic() < _deadline:
                try:
                    _snap = await graph.aget_state(config)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("[agent-handler] steer poll aget_state failed: %s", exc)
                    break
                _paused = is_hard_steer_interrupt(_snap)
                if _paused is not None or not getattr(_snap, "next", None):
                    break
                await asyncio.sleep(0.2)

            if _paused is None:
                # Turn never paused (finalizing) — demote to soft.
                clear_all_steers(thread_id)
                push_soft_steer(thread_id, _steer_text)
                logger.info("[agent-handler] /steer! demoted to soft thread=%s", thread_id[:12])
                _d_text, _d_ctx = _prepare_tg_outbound(
                    msg,
                    "⚠️ The task was finalizing, so I noted your steer for the "
                    "next step instead of pausing.",
                    ctx,
                )
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=_d_text, context_metadata=_d_ctx,
                ))
                return

            # Resume under cmd_lock (free: the paused turn released it).
            from kazma_core.safety.commitment.resume import build_resume_command

            try:
                async with cmd_lock:
                    from kazma_ui.turn_runtime import invoke_turn as _invoke_steer

                    _rs = await _invoke_steer(
                        graph,
                        build_resume_command(action="apply"),
                        config,
                        thread_id=thread_id,
                    )
                _asst = ""
                for _m in reversed((_rs.get("messages") if isinstance(_rs, dict) else []) or []):
                    if isinstance(_m, dict) and _m.get("role") == "assistant" and _m.get("content"):
                        _asst = _m["content"]
                        break
                if _asst:
                    _a_text, _a_ctx = _prepare_tg_outbound(msg, _asst, ctx)
                    await manager.send(OutboundMessage(
                        target_id=_build_target_id(msg.platform, ctx),
                        text=_a_text, context_metadata=_a_ctx,
                    ))
                else:
                    _c_text, _c_ctx = _prepare_tg_outbound(
                        msg, "✅ Steer applied — continuing.", ctx,
                    )
                    await manager.send(OutboundMessage(
                        target_id=_build_target_id(msg.platform, ctx),
                        text=_c_text, context_metadata=_c_ctx,
                    ))
            except Exception:
                logger.exception("[agent-handler] /steer! resume failed thread=%s", thread_id[:12])
                _e_text, _e_ctx = _prepare_tg_outbound(
                    msg, "⚠️ Could not resume the task after steering.", ctx,
                )
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=_e_text, context_metadata=_e_ctx,
                ))
            return

        # ── /abort (or /stop): cancel + abandon the running task ────
        if msg.text and msg.text.strip().lower() in ("/abort", "/stop"):
            # Only the turn's asker or an owner of the space stops it (S3-06
            # follow-up, as on the web).
            if await _turn_control_refused(msg, thread_id, "stop"):
                return
            from kazma_core.agent.steer import abort_messages, clear_all_steers

            ctx = await _store.get(thread_id) or msg.context_metadata
            clear_all_steers(thread_id)
            _ab_cancelled = False
            try:
                from kazma_ui.active_turns import cancel_turn as _gw_cancel

                _ab_cancelled = _gw_cancel(thread_id) is not None
            except Exception:
                pass
            try:
                from kazma_core.agent.task_stop import stop_task_and_children

                await stop_task_and_children(thread_id, reason="cancelled")
            except (RuntimeError, ValueError, OSError, LookupError):
                logger.debug("[AgentHandler] stop_task_and_children skipped", exc_info=True)
            try:
                async with cmd_lock:
                    _snap = await graph.aget_state(config)
                    _msgs = list(
                        (_snap.values if _snap and _snap.values else {}).get("messages") or []
                    )
                    _before = list(_msgs)
                    _msgs = abort_messages(_msgs)
                    await graph.aupdate_state(config, {
                        "messages": _msgs,
                        "task_status": "abandoned",
                        "auto_continue": False,
                    })
                    # A turn aborted before its answer leaves memory too (M09).
                    from kazma_core.memory.forget import rewind_memory

                    await rewind_memory(thread_id, _before, _msgs, tenant_id=space_of_state(
                        _snap.values if _snap and _snap.values else {}))
                from kazma_ui.turn_runtime import close_aborted_turn

                await close_aborted_turn(thread_id)  # never raises
                from kazma_core.agent.long_task import pause_long_task_for_abort
                from kazma_core.agent.task_ledger import scrub_ledger_for_forget

                await pause_long_task_for_abort(thread_id)  # never raises
                await asyncio.to_thread(
                    scrub_ledger_for_forget,
                    thread_ids=[thread_id],
                    reason="aborted",
                    runtime_only=True,
                )
                try:
                    from kazma_ui.hitl_gate_bridge import abort_thread_hitl

                    await abort_thread_hitl(thread_id)
                except Exception:
                    logger.debug("[agent-handler] abort HITL release skipped", exc_info=True)
                logger.info(
                    "[agent-handler] /abort thread=%s cancelled=%s",
                    thread_id[:12], _ab_cancelled,
                )
                _ab_text, _ab_ctx = _prepare_tg_outbound(
                    msg,
                    "⛔ Task aborted — I won't continue it unless you ask me "
                    "to redo it.",
                    ctx,
                )
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=_ab_text, context_metadata=_ab_ctx,
                ))
            except Exception:
                logger.exception("[agent-handler] /abort marker failed thread=%s", thread_id[:12])
                _x_text, _x_ctx = _prepare_tg_outbound(
                    msg, "⚠️ Could not abort the task.", ctx,
                )
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=_x_text, context_metadata=_x_ctx,
                ))
            return

        # ── Slash-command intercept (/model, /help, /reset, etc.) ──
        # Resolve common commands without an LLM call. This keeps
        # responses instant and saves tokens.
        if is_slash_command(msg.text):
            # Admin gate (audit H-8): a command that changes what every user
            # and platform gets -- the model, memory, MCP servers, the
            # personality -- must not be reachable by anyone a chat app lets
            # in (with KAZMA_GATEWAY_OPEN_TO_EVERYONE, everyone).
            # The admin allowlist is a settings read (audit 2026-10-26 AUD-111).
            if changes_global_config(msg.text) and not decided_in_the_space(
                msg.text
            ) and not await asyncio.to_thread(
                _sender_is_gateway_admin, msg
            ):
                ctx = await _store.get(thread_id) or msg.context_metadata
                await manager.send(
                    OutboundMessage(
                        target_id=_build_target_id(msg.platform, ctx),
                        text=_admin_only_text(msg.text),
                        context_metadata=ctx,
                    )
                )
                return
            # A command of a feature that is off for the person refuses
            # (Spaces S2-11): only where Spaces is enforced and a person is
            # bound -- a chat app acts as the owner, who has every feature,
            # until chat apps are linked to accounts (stage 3).
            from kazma_core.spaces.scope import bound_asker, spaces_enforced

            if spaces_enforced() and bound_asker():
                from kazma_core.spaces.features import command_refusal

                refused = await asyncio.to_thread(command_refusal, msg.text)
                if refused:
                    ctx = await _store.get(thread_id) or msg.context_metadata
                    await manager.send(OutboundMessage(target_id=_build_target_id(msg.platform, ctx),
                                                       text="⛔ " + refused, context_metadata=ctx))
                    return
            # Build context for the command resolver with real data
            slash_ctx = await _build_slash_ctx(
                thread_id, msg, manager=manager, graph=graph, config=config
            )

            # Off the loop: the resolver is sync and some commands do real
            # I/O — `/replay list` reads SQLite and decodes every snapshot
            # (audit 2026-09-22). It uses no asyncio, and to_thread copies
            # the context, so the tenant travels with it.
            reply = await asyncio.to_thread(
                resolve_slash_command, msg.text, context=slash_ctx
            )
            if reply is not None:
                # Command was recognised — send the response and skip graph
                ctx = await _store.get(thread_id)
                if not ctx:
                    ctx = msg.context_metadata
                await manager.send(
                    OutboundMessage(
                        target_id=_build_target_id(msg.platform, ctx),
                        text=reply,
                        context_metadata=ctx,
                    )
                )
                logger.info(
                    "[agent-handler] Slash command resolved (cmd=%s, thread=%s)",
                    msg.text.strip().split()[0] if msg.text else "?",
                    thread_id,
                )
                return

        # ── Swarm slash-command intercept ──────────────────────────
        # If the message starts with /swarm, dispatch to the swarm engine
        # instead of the single-agent graph.
        swarm_handled = await _try_swarm_command(
            msg, state, _store, manager, thread_id,
        )
        if swarm_handled:
            return  # swarm dispatched, skip graph

        # ── IDE slash-command intercept ─────────────────────────────
        # /ide ... drives the transport-neutral IdeService. Placed after the
        # swarm intercept so /swarm keeps precedence; both skip the graph.
        ide_handled = await _try_ide_command(
            msg, _store, manager, thread_id,
        )
        if ide_handled:
            return  # IDE command handled, skip graph

        # ── Running work (/runs) ──────────────────────────────────────
        # The run supervisor's view, and an incident card's button
        # ("/runs act <incident> <action>", admin-gated above).
        from .runs_command import try_runs_command

        async def _runs_reply(text: str) -> None:
            await _send_model_reply(msg, _store, manager, thread_id, text)

        if await try_runs_command(msg, _runs_reply):
            return  # /runs handled, skip graph

        # ── A problem report (/report), seen before it is sent ──────
        from .report_command import try_report_command

        if await try_report_command(msg, _runs_reply):
            return  # /report handled, skip graph

        # ── Knowledge Library slash-command intercept ───────────────
        # /kb list|add|crawl|search|status|delete manages Knowledge
        # Libraries (ingested doc corpora used by the knowledge_search
        # tool). Skip the graph on any /kb command.
        kb_handled = await _try_kb_command(
            msg, _store, manager, thread_id,
        )
        if kb_handled:
            return  # /kb command handled, skip graph

        # ── Documents slash-command intercept ───────────────────────
        # /documents list|status|read|search|health surfaces the shared
        # DocumentIngestionService. Reads are opaque-ID based; no bytes are
        # parsed on the adapter and platform isolation is preserved.
        documents_handled = await _try_documents_command(
            msg, _store, manager, thread_id,
        )
        if documents_handled:
            return  # /documents command handled, skip graph

        research_handled = await _try_research_command(
            msg, _store, manager, thread_id,
        )
        if research_handled:
            return

        # ── X auto-reply slash-command intercept ──────────────────
        # /x roast|approve|list|subjects|poll. Intercepted before the graph
        # because drafting a reply is a deterministic pipeline with its own
        # allowlist, caps and content screen — routing it through the agent
        # would let the model decide whether the rails applied.
        x_handled = await _try_x_command(
            msg, _store, manager, thread_id,
        )
        if x_handled:
            return

        # ── Agent Skills slash-command intercept ──────────────────
        # /skill install|list|… installs SKILL.md skills without LLM thrash.
        skill_handled = await _try_skill_command(
            msg, _store, manager, thread_id,
        )
        if skill_handled:
            return

        # ── Mid-task steering (Spec section 7) ────────────────────
        # When the long-task runtime is on and this chat has a running task,
        # append the message (including short greetings) to durable steer_inbox
        # instead of answering via Majlis fast-path or blocking on thread_lock.
        if msg.text and not _is_hitl_decision(msg.text):
            from kazma_core.agent.task_ledger import steer_running_task, steered_ack_text

            if await asyncio.to_thread(steer_running_task, thread_id, msg.text):
                ctx = await _store.get(thread_id) or msg.context_metadata
                _ack_txt, _ack_ctx = _prepare_tg_outbound(msg, steered_ack_text(msg.text), ctx)
                await manager.send(
                    OutboundMessage(
                        target_id=_build_target_id(msg.platform, ctx),
                        text=_ack_txt,
                        context_metadata=_ack_ctx,
                    )
                )
                logger.info("[agent-handler] Steered running task (thread=%s)", thread_id)
                return

        # ── Majlis cultural fast-path ─────────────────────────────
        # Detect pure greetings/farewells before invoking the LLM.
        # Instant (< 50ms), zero token cost, culturally aware. F7: only
        # short pure greetings short-circuit (see _majlis_fast_path_reply).
        _majlis_reply = await _majlis_fast_path_reply(msg.text, sender_id=msg.sender_id)
        if _majlis_reply is not None:
            ctx = msg.context_metadata
            tg_text, tg_ctx = _prepare_tg_outbound(msg, _majlis_reply, ctx)
            await manager.send(
                OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=tg_text,
                    context_metadata=tg_ctx,
                )
            )
            logger.info("[agent-handler] Majlis fast-path (thread=%s)", thread_id)
            return  # skip LLM — instant cultural greeting/farewell

        # ── Serialize per thread_id ────────────────────────────────
        # Two concurrent messages for the same thread_id must NOT interleave
        # graph.ainvoke() calls, or LangGraph checkpoints and messages will
        # corrupt. Different thread_ids use different locks and stay parallel.
        thread_lock = thread_mutation(thread_id)

        async with thread_lock:
            # ── Someone else's card waits: never dropped (M3) ────────
            # Asked again here: a message that waited on this lock behind
            # the turn that paused passed the check before the card existed.
            if msg.text and not _is_hitl_decision(msg.text):
                waiting = await _waits_on_someone_else(thread_id)
                if waiting:
                    await _say_card_waits(msg, waiting)
                    return
            if _chat_was_deleted(thread_id):
                # Deleted, or moved to another space, while this message
                # waited on the lock: never brought back.
                await _say_chat_gone(msg)
                return
            # ── Cancel stale HITL if user sent a new normal message ──
            # Without this, LangGraph discards the interrupt silently and
            # incomplete tool_calls get stripped — agent amnesia.
            if msg.text and not (msg.text or "").strip().lower().startswith(
                ("/hitl", "hitl ", "hitl\t")
            ):
                try:
                    from kazma_core.agent.hitl_supersede import cancel_pending_hitl

                    await cancel_pending_hitl(
                        graph,
                        config,
                        reason="superseded by new user message",
                    )
                except Exception:
                    logger.debug(
                        "[agent-handler] HITL supersede cancel skipped",
                        exc_info=True,
                    )

            # ── Restore conversation history ─────────────────────
            # SupervisorState has NO add_messages reducer — input replaces
            # checkpoint messages. Checkpointer is the sole agent transcript;
            # shared helper matches the Web SSE path.
            try:
                from kazma_core.agent.long_task import consume_long_task_turn

                # Consume long_task turn-budget at the start of each new
                # message. A unified /unrestricted record that JUST expired
                # (idle TTL) returns a loud-once notice — surface it to the
                # user instead of silently degrading to a normal turn.
                _unrestricted_notice = await asyncio.to_thread(consume_long_task_turn, thread_id)  # audit 2026-10-26 AUD-111
                if _unrestricted_notice:
                    try:
                        _n_ctx = await _store.get(thread_id) or msg.context_metadata
                        _n_out, _n_out_ctx = _prepare_tg_outbound(
                            msg, _unrestricted_notice, _n_ctx
                        )
                        await manager.send(OutboundMessage(
                            target_id=_build_target_id(msg.platform, _n_ctx),
                            text=_n_out,
                            context_metadata=_n_out_ctx,
                        ))
                    except Exception:
                        logger.debug(
                            "[agent-handler] unrestricted expiry notice send failed",
                            exc_info=True,
                        )

                rebuilt = await _rebuild_turn_messages(
                    graph, config, list(state.get("messages") or []), msg.text or ""
                )
                if rebuilt:
                    state = {**state, "messages": rebuilt}
            except Exception as _e:
                logger.debug("[agent-handler] history restore skipped: %s", _e)
                # Legacy fallback
                if graph is not None and getattr(graph, "checkpointer", None) is not None:
                    try:
                        snap = await graph.aget_state(config)
                        prior = list((snap.values or {}).get("messages") or []) if snap else []
                        if prior:
                            prior = _clean_prior_messages(prior)
                            state = {
                                **state,
                                "messages": prior + list(state.get("messages", [])),
                            }
                    except Exception:
                        pass

            # ── Active Agent Skill injection (/skill activate) ─────
            # If the user armed a skill via slash command, load its full
            # SKILL.md body into this turn so the agent follows it without
            # needing a separate tool call.
            try:
                sess = await _store.get(thread_id) or {}
                active_skill = sess.get("active_agent_skill")
                if active_skill:
                    from kazma_core.agent_skills.tools import activate_skill

                    skill_body = await activate_skill(name=str(active_skill))
                    if skill_body and not str(skill_body).startswith("Error:"):
                        msgs = list(state.get("messages") or [])
                        skill_sys = {
                            "role": "system",
                            "content": (
                                f"[ACTIVE AGENT SKILL: {active_skill}]\n"
                                f"{skill_body}\n"
                                f"[/ACTIVE AGENT SKILL]\n"
                                "Follow this skill's instructions for the "
                                "current user request. Prefer its workflow "
                                "over generic defaults."
                            ),
                        }
                        # Insert before the latest user message when possible
                        insert_at = len(msgs)
                        for i in range(len(msgs) - 1, -1, -1):
                            if isinstance(msgs[i], dict) and msgs[i].get("role") == "user":
                                insert_at = i
                                break
                        msgs.insert(insert_at, skill_sys)
                        state = {**state, "messages": msgs}
                        logger.info(
                            "[agent-handler] injected active skill=%s thread=%s",
                            active_skill,
                            thread_id,
                        )
            except Exception as _skill_exc:
                logger.debug(
                    "[agent-handler] active skill inject skipped: %s",
                    _skill_exc,
                )

            # The self-improvement lessons are the supervisor's, fenced,
            # once per turn (S1-10 review: this handler added a second copy).

            # The Knowledge Library block is the supervisor's, once per
            # turn (Knowledge audit KB-S08: this handler injected the same
            # chunks a second time).

            # Sync turn start to Web UI so the session appears immediately in
            # sidebar, the message the turn opens with naming its sender.
            from kazma_core.spaces.scope import bound_asker

            await asyncio.to_thread(
                _sync_platform_session_to_web,
                thread_id,
                msg.platform,
                msg.context_metadata,
                list(state.get("messages") or []),
                author=bound_asker() or "",
            )

            # ── Invoke graph ───────────────────────────────────────
            # Long-task progress heartbeats: supervisor can send mid-turn
            # status via this sender (ContextVar).
            _lt_progress_token = None
            _plan_tokens = None
            try:
                from kazma_core.agent.long_task import (
                    reset_progress_sender,
                    set_progress_sender,
                )

                async def _long_progress(text: str) -> None:
                    try:
                        pctx = await _store.get(thread_id) or msg.context_metadata
                        ptext, pctx2 = _prepare_tg_outbound(msg, text, pctx)
                        await manager.send(
                            OutboundMessage(
                                target_id=_build_target_id(msg.platform, pctx2),
                                text=ptext,
                                context_metadata=pctx2,
                            )
                        )
                    except Exception:
                        logger.debug(
                            "[agent-handler] long-task progress send failed",
                            exc_info=True,
                        )

                _lt_progress_token = set_progress_sender(_long_progress)
            except Exception:
                _lt_progress_token = None

            try:
                from kazma_core.agent.plan_card import (
                    PlanMouth,
                    apply_plan,
                    frame_for,
                    reset_plan_listener,
                    set_plan_listener,
                )
                from kazma_core.background import spawn_background
                from kazma_core.language_lock import detect_user_language

                _plan_mouth = PlanMouth(edits=msg.platform != "whatsapp")
                _plan_lang = "ar" if detect_user_language(getattr(msg, "text", "") or "") == "ar" else "en"
                _plan_ctx = msg.context_metadata or {}
                _plan_target = str(_plan_ctx.get("chat_id") or _plan_ctx.get("channel_id") or "")
                _plan_lock = asyncio.Lock()
                # The card also shows a task that finished in this turn.
                _plan_since = time.time()

                async def _push_plan(finished: bool = False) -> None:
                    async with _plan_lock:
                        frame = await asyncio.to_thread(frame_for, thread_id, since=_plan_since)
                        if not frame:
                            return
                        adapter = manager.adapter_named(msg.platform)

                        class _Carry:
                            async def send(self, text: str) -> str:
                                if (
                                    msg.platform != "whatsapp"
                                    and adapter is not None
                                    and hasattr(adapter, "plan_send")
                                ):
                                    sent = str(await adapter.plan_send(_plan_target, text) or "")
                                    if sent:
                                        return sent
                                delivered = await manager.send(OutboundMessage(
                                    target_id=_build_target_id(msg.platform, _plan_ctx),
                                    text=text,
                                    context_metadata=dict(_plan_ctx),
                                ))
                                if not delivered:
                                    # The card is the person's view of the plan:
                                    # a refused send is said, not dropped.
                                    logger.warning(
                                        "[agent-handler] the plan card was not delivered on %s",
                                        msg.platform,
                                    )
                                return ""

                            async def edit(self, message_id: str, text: str) -> bool:
                                if adapter is None or not hasattr(adapter, "plan_edit"):
                                    return False
                                return bool(await adapter.plan_edit(_plan_target, message_id, text))

                        await apply_plan(
                            _plan_mouth, _Carry(), list(frame["steps"]),
                            waiting=bool(frame["waiting"]), now=time.monotonic(),
                            lang=_plan_lang, finished=finished,
                        )

                def _on_plan(_tid: str) -> None:
                    spawn_background(_push_plan(), name=f"plan-card:{thread_id[:12]}")

                _plan_tokens = set_plan_listener(_on_plan)
            except (ImportError, RuntimeError, ValueError, LookupError):
                logger.debug("[agent-handler] plan card listener skipped", exc_info=True)
                _plan_tokens = None

            start = time.monotonic()
            # Register the running turn in the shared active_turns registry so
            # /abort can cancel it and is_turn_running() reflects gateway turns
            # (same registry the Web UI uses). Scoped to the ainvoke only.
            _gw_registered = False
            try:
                from kazma_ui.active_turns import register_turn as _gw_reg

                _gw_reg(thread_id, asyncio.current_task())
                _gw_registered = True
            except Exception:
                pass
            try:
                try:
                    from kazma_core.agent.turn import run_agent_turn
                    from kazma_core.chat_model_choice import chat_model_for
                    from kazma_core.runtime.turn_model import pin_turn_model, reset_turn_model

                    # This chat's own model (providers stage 3: /model), as
                    # the web chat pins the one its picker shows. None: the
                    # default.
                    _chat_ref = await asyncio.to_thread(chat_model_for, thread_id)
                    _model_pin = pin_turn_model(_chat_ref)
                    try:
                        _turn = await run_agent_turn(
                            graph=graph,
                            thread_id=thread_id,
                            state=state,
                            config=config,
                        )
                    finally:
                        reset_turn_model(_model_pin)
                    result_state = _turn.state or {}
                    # What the agent did, for the gateway's tool hints: a
                    # turn that used a tool needs no "I can read that URL".
                    msg.context_metadata["turn_tools"] = _turn_tool_names(
                        result_state.get("messages") or [])
                    if _turn.error and not _turn.interrupted and not result_state.get("messages"):
                        raise RuntimeError(_turn.error)
                finally:
                    if _gw_registered:
                        try:
                            from kazma_ui.active_turns import unregister_turn as _gw_unreg

                            _gw_unreg(thread_id)
                        except Exception:
                            pass
                duration_ms = (time.monotonic() - start) * 1000

                # ── HITL: detect interrupt() pause ──────────────────
                # When tool_worker_node calls interrupt() for a danger
                # tool, ainvoke returns a partial state and the graph is
                # paused at the checkpoint. Surface an approval prompt so
                # the user can resume via /hitl approve {thread_id}.
                hitl_payload = _turn.interrupt_payload if _turn.interrupted else None
                if hitl_payload is None:
                    hitl_payload = await _check_graph_interrupt(graph, config)
                if hitl_payload is not None:
                    # Gate registry (P3): the gateway pause is a gate row too
                    # — chat, dashboard and platform now share one truth.
                    try:
                        from kazma_ui.hitl_gate_bridge import (
                            gate_pending_from_payload,
                        )

                        _gate_payload = dict(hitl_payload)
                        _gate_payload["thread_id"] = thread_id
                        await gate_pending_from_payload(_gate_payload)
                    except Exception:
                        logger.debug(
                            "[agent-handler] gate register skipped",
                            exc_info=True,
                        )
                    ctx = await _store.get(thread_id)
                    if not ctx:
                        ctx = msg.context_metadata
                    # A 60s approval timeout that auto-denies makes a model
                    # retry variants of the same intent, each raising a fresh
                    # card. Nine arrived in three minutes on 2026-08-30. The
                    # tool is still gated when a card is withheld -- this
                    # suppresses the NOTIFICATION, never the approval.
                    _suppressed = approval_card_suppressed(
                        thread_id,
                        str(hitl_payload.get("tool") or "unknown"),
                        hitl_payload.get("args") or {},
                    )
                    if _suppressed:
                        logger.warning(
                            "[agent-handler] approval card withheld: thread=%s %s",
                            thread_id, _suppressed,
                        )
                        # Same exit as a sent card: the graph is paused on the
                        # interrupt either way and resumes on /hitl. Only the
                        # notification is withheld, never the gate.
                        await _persist_hitl_pause(
                            graph,
                            config,
                            thread_id=thread_id,
                            platform=msg.platform,
                            metadata=msg.context_metadata,
                            messages=result_state.get("messages", []),
                            streamed_text=_turn.text or "",
                        )
                        return
                    # The card reads the HITL settings and the gate registry (audit 2026-10-26 AUD-111).
                    prompt = await asyncio.to_thread(
                        _build_approval_prompt, hitl_payload, thread_id, platform=msg.platform
                    )
                    # Interactive controls travel in context_metadata, in the
                    # platform's own field (adapters.markup.MARKUP_KEYS).
                    from kazma_gateway.adapters.markup import attach_markup

                    prompt_text, send_ctx = _prepare_tg_outbound(msg, prompt["text"], ctx)
                    attach_markup(send_ctx, msg.platform, prompt.get("markup"))
                    card_sent = await manager.send(
                        OutboundMessage(
                            target_id=_build_target_id(msg.platform, ctx),
                            text=prompt_text,
                            context_metadata=send_ctx,
                        )
                    )
                    if card_sent:
                        logger.info(
                            "[agent-handler] HITL interrupt surfaced: thread=%s tool=%s",
                            thread_id, hitl_payload.get("tool"),
                        )
                    else:
                        # "Surfaced" was logged over a card the platform
                        # refused (audit 2026-10-26, result-must-be-used
                        # gate). The gate stays registered and the turn
                        # paused either way; the card is just not in the chat.
                        logger.warning(
                            "[agent-handler] approval card NOT delivered on %s: thread=%s tool=%s; "
                            "the turn stays paused -- decide it on the Web approvals panel or "
                            "with /hitl, or it expires unanswered",
                            msg.platform, thread_id, hitl_payload.get("tool"),
                        )
                    await _persist_hitl_pause(
                        graph,
                        config,
                        thread_id=thread_id,
                        platform=msg.platform,
                        metadata=msg.context_metadata,
                        messages=result_state.get("messages", []),
                        streamed_text=_turn.text or "",
                    )
                    return  # graph paused; resume on /hitl response

                messages = result_state.get("messages", [])
                assistant_text = ""
                for m in reversed(messages):
                    if not isinstance(m, dict) or m.get("role") != "assistant":
                        continue
                    content = m.get("content")
                    if content and str(content).strip():
                        assistant_text = str(content).strip()
                        break

                if not assistant_text:
                    # Last resort: check if there's an assistant message
                    # with tool_calls but empty content — the LLM routed
                    # through tools but never produced a final text answer.
                    # Give a helpful fallback instead of "(No response generated)".
                    has_tool_msgs = any(
                        isinstance(m, dict)
                        and m.get("role") == "assistant"
                        and m.get("tool_calls")
                        for m in messages
                    )
                    if has_tool_msgs:
                        assistant_text = (
                            "I looked into that but couldn't formulate a clear response. "
                            "Could you rephrase your question?"
                        )
                    else:
                        assistant_text = "(No response generated)"

                # ── Plan fence: platform chats have no workbench — strip
                # the ```plan checklist from the outbound reply (Telegram
                # rendered it as a raw code block glued to every tool turn).
                try:
                    from kazma_core.agent.plan_fence import user_reply_text

                    assistant_text = user_reply_text(assistant_text)
                except Exception:
                    logger.debug(
                        "[agent-handler] plan-fence strip skipped", exc_info=True
                    )

                # The graph has already finalized format, language and memory.
                # Deliver that answer unchanged; cultural guidance belongs in
                # the prompt, not a transport-only prefix/suffix rewrite.

                logger.info(
                    "[agent-handler] Graph completed in %.0fms (thread=%s, platform=%s)",
                    duration_ms,
                    thread_id,
                    msg.platform,
                )

                # Self-improvement learns from the finished turn in
                # close_turn (run_agent_turn closes it), FA-212.

                # run_agent_turn already closes and persists this terminal
                # reply, including post-turn memory. A second close can mint
                # another reply identity; re-syncing raw checkpoint messages
                # can duplicate the answer and discard its presentation parts.

                # ── Restore platform IDs from SessionStore ─────────
                # The entry is intentionally NOT deleted here. It must persist
                # so crash-recovery routing can rehydrate the platform context
                # (chat_id, user_id) on the next inbound message. Stale
                # entries are evicted lazily by TTL below.
                ctx = dict(await _store.get(thread_id) or {})
                # Turn-scoped voice flag: only this inbound may request TTS.
                # Prefer live msg.metadata over a sticky store value.
                if msg.context_metadata.get("voice_transcribed"):
                    ctx["voice_transcribed"] = True
                else:
                    ctx.pop("voice_transcribed", None)

                # Convert Markdown → Telegram HTML so bold/code/etc. render
                # instead of showing literal ** markers (which legacy Markdown
                # parse_mode would 400-reject and strip to plain text).
                if _plan_tokens is not None:
                    try:
                        await _push_plan(True)
                    except (RuntimeError, ValueError, LookupError, TypeError, OSError, sqlite3.Error):
                        logger.warning("[agent-handler] the plan card's last update failed", exc_info=True)
                tg_text, tg_ctx = _prepare_tg_outbound(msg, assistant_text, ctx)
                delivered = await manager.send(
                    OutboundMessage(
                        target_id=_build_target_id(msg.platform, ctx),
                        text=tg_text,
                        context_metadata=tg_ctx,
                    )
                )
                if delivered is False:
                    # Part of the answer did not arrive (FA-140: Telegram
                    # refused a chunk over its limit, and the user saw half an
                    # answer with nothing to say so). The whole answer is saved.
                    logger.warning("[agent-handler] the reply to %s did not fully reach %s; "
                                   "it is saved in the chat", sender, msg.platform)
                    await manager.send(OutboundMessage(
                        target_id=_build_target_id(msg.platform, ctx),
                        text=language_lock.in_their_language(
                            msg.text,
                            "⚠️ Part of my reply did not arrive here; the whole answer is saved in "
                            "this chat on the web (/sessions).",
                            "⚠️ لم يصل جزء من ردّي هنا؛ الرد كاملاً محفوظ في هذه المحادثة على الويب (/sessions).",
                        ),
                        context_metadata=dict(ctx),
                    ))

            except Exception as inv_exc:
                logger.exception("[agent-handler] Graph invocation failed for %s", sender)
                # Use msg.context_metadata directly instead of re-accessing
                # the store (which may be the source of the original exception)
                ctx = msg.context_metadata
                err_msg = language_lock.in_their_language(
                    msg.text, "⚠️ Something went wrong while handling your message.",
                    "⚠️ حدث خطأ أثناء معالجة رسالتك.",
                )
                # LangGraph tool-loop cap — salvage partial work + guide recovery
                _exc_name = type(inv_exc).__name__
                _exc_s = str(inv_exc or "")
                if (
                    "GraphRecursionError" in _exc_name
                    or "Recursion limit" in _exc_s
                    or "recursion_limit" in _exc_s.lower()
                ):
                    partial = ""
                    try:
                        snap = await graph.aget_state(config)
                        vals = getattr(snap, "values", None) or {}
                        msgs = vals.get("messages") or []
                        for m in reversed(list(msgs)):
                            if not isinstance(m, dict):
                                continue
                            if m.get("role") not in ("assistant", "ai"):
                                continue
                            if m.get("tool_calls"):
                                continue
                            content = m.get("content") or ""
                            if isinstance(content, str) and content.strip():
                                partial = content.strip()
                                break
                        if not partial:
                            # Summarize last tool results for a usable footer
                            tool_bits: list[str] = []
                            for m in reversed(list(msgs)):
                                if not isinstance(m, dict) or m.get("role") != "tool":
                                    continue
                                tc = str(m.get("content") or "").strip()
                                if tc:
                                    tool_bits.append(tc[:400])
                                if len(tool_bits) >= 3:
                                    break
                            if tool_bits:
                                partial = (
                                    "(Partial tool findings before budget hit)\n\n"
                                    + "\n---\n".join(reversed(tool_bits))
                                )
                    except Exception:
                        logger.debug(
                            "[agent-handler] recursion salvage failed",
                            exc_info=True,
                        )
                    long_hint = ""
                    try:
                        from kazma_core.agent.long_task import (
                            is_long_task_active,
                            is_mission_mode,
                        )

                        # Settings reads (audit 2026-10-26 AUD-111).
                        if not await asyncio.to_thread(is_long_task_active, thread_id):
                            long_hint = (
                                "\n\n💡 Tip: `/long mission` for a real long run "
                                "(~500 tool rounds hard wall), or `/long on` for a "
                                "soft Research budget — then continue with "
                                "*only remaining steps*."
                            )
                        elif not await asyncio.to_thread(is_mission_mode, thread_id):
                            long_hint = (
                                "\n\n💡 Budget mode hit a soft wall. "
                                "Reply **Proceed**, or enable `/long mission` "
                                "for run-until-done (hard wall ~500 rounds)."
                            )
                    except Exception:
                        pass
                    if partial:
                        _was_long = False
                        try:
                            _was_long = await asyncio.to_thread(_settle_recursion_partial, thread_id, partial)
                        except Exception:
                            # Never silent: this swallow hid a dead import for
                            # three weeks (see _settle_recursion_partial).
                            logger.warning(
                                "[agent-handler] could not keep the Partial of %s for "
                                "Proceed or pause its long task",
                                thread_id,
                                exc_info=True,
                            )
                        err_msg = (
                            partial[:3500]
                            + "\n\n---\n"
                            "⚠️ Budget reached (graph recursion limit). "
                            "Above is salvaged progress — reply with *remaining steps only* "
                            "(or just **Proceed** — prior findings are remembered)."
                            + long_hint
                        )
                        if _was_long:
                            err_msg += (
                                "\n\n⏸️ Long task paused after this Partial — reply "
                                "**Proceed** to finish the remaining steps with the "
                                "salvaged context, or send a new task and it runs fresh."
                            )
                    else:
                        try:
                            from kazma_core.agent.long_task import record_long_task_event

                            record_long_task_event("budget_recursion")
                        except Exception:
                            logger.debug(
                                "[agent-handler] recursion budget counter failed", exc_info=True
                            )
                        err_msg = language_lock.in_their_language(
                            msg.text,
                            "⚠️ Turn stopped: tool loop hit the recursion limit before finishing.\n"
                            "Reply with the *remaining* steps only so we continue "
                            "without re-doing graph cleanup.",
                            "⚠️ توقفت المهمة بعد حلقات أدوات كثيرة (حد التكرار).\n"
                            "أرسل *الخطوات المتبقية* فقط لنكمل بدون إعادة ما تم.",
                        ) + long_hint
                err_text, err_ctx = _prepare_tg_outbound(msg, err_msg, ctx)
                await manager.send(
                    OutboundMessage(
                        target_id=_build_target_id(msg.platform, ctx),
                        text=err_text,
                        context_metadata=err_ctx,
                    )
                )
            finally:
                if _plan_tokens is not None:
                    try:
                        reset_plan_listener(_plan_tokens)
                    except (ValueError, RuntimeError):
                        logger.debug("[agent-handler] plan listener reset skipped", exc_info=True)
                if _lt_progress_token is not None:
                    try:
                        from kazma_core.agent.long_task import reset_progress_sender

                        reset_progress_sender(_lt_progress_token)
                    except Exception:
                        pass

        # ── Lazy TTL eviction ──────────────────────────────────────
        # Opportunistically prune sessions that have been inactive longer than
        # the TTL. This bounds the store size over time without deleting live
        # entries that crash recovery still needs.
        try:
            await _store.evict_older_than(_session_ttl_seconds)
        except Exception:
            logger.debug("[agent-handler] TTL eviction skipped (store may not support it)", exc_info=True)

    # ── /undo and /edit helpers (LangGraph aget_state / aupdate_state) ──

    async def _handle_undo(thread_id: str, config: dict[str, Any]) -> str:
        """Remove the last assistant turn (and trailing tool msgs) from checkpoint."""
        try:
            snap = await graph.aget_state(config)
            if snap is None or not getattr(snap, "values", None):
                return "↩️ No conversation history to undo."

            messages = list(snap.values.get("messages") or [])
            if not messages:
                return "↩️ No messages in conversation."
            before = list(messages)
            # The last answer, and its turn's tool calls and results.
            from kazma_core.agent.rewind import drop_last_answer

            dropped = drop_last_answer(messages)
            if dropped is None:
                return "↩️ No assistant response to undo."
            messages = dropped

            # The thread's checkpoint-mutation lock (TT-04; the handler
            # already holds it, and it is reentrant for this task).
            from kazma_ui.thread_locks import thread_mutation

            async with thread_mutation(thread_id):
                await graph.aupdate_state(config, {"messages": messages})
                logger.info("[agent-handler] /undo thread=%s msgs_left=%d", thread_id, len(messages))
                # The undone answer leaves memory too (Memory audit M09).
                from kazma_core.memory.forget import rewind_memory

                memory = await rewind_memory(thread_id, before, messages,
                                             tenant_id=space_of_state(snap.values))
            return (
                "✅ Removed last assistant response" + _rewind_memory_note(memory, "it")
                + " You can continue the conversation."
            )
        except Exception as exc:
            logger.warning("[agent-handler] /undo failed: %s", exc, exc_info=True)
            return "⚠️ Could not undo the last response: the chat could not be changed. Try again."

    def _extract_edit_command(text: str | None) -> str | None:
        """Extract corrected text from ``/edit …``, or empty string if bare ``/edit``."""
        if not text:
            return None
        stripped = text.strip()
        if not stripped.lower().startswith("/edit"):
            return None
        # Bare "/edit" → empty string (show usage); "/edit foo" → "foo"
        parts = stripped.split(maxsplit=1)
        if len(parts) < 2:
            return ""
        return parts[1]

    async def _handle_edit(
        thread_id: str, config: dict[str, Any], corrected_text: str
    ) -> tuple[str, str]:
        """Replace the last assistant response with *corrected_text*.

        Returns ``(corrected_text, status_message)``.
        """
        if not (corrected_text or "").strip():
            return (
                corrected_text,
                "✏️ *Usage:* `/edit <corrected text>`\n\n"
                "Replaces the last assistant message in conversation history.",
            )
        try:
            snap = await graph.aget_state(config)
            if snap is None or not getattr(snap, "values", None):
                return corrected_text, "✏️ No conversation history to edit."

            messages = list(snap.values.get("messages") or [])
            if not messages:
                return corrected_text, "✏️ No messages in conversation."

            from kazma_core.agent.rewind import replace_last_answer

            before = list(messages)
            messages, edited = replace_last_answer(messages, corrected_text)
            # The thread's checkpoint-mutation lock (TT-04; reentrant here).
            from kazma_ui.thread_locks import thread_mutation

            async with thread_mutation(thread_id):
                await graph.aupdate_state(config, {"messages": messages})
                if edited is None:
                    return corrected_text, "✅ Added corrected text as new message."
                # The replaced answer leaves memory: its turn is forgotten, never
                # kept beside the correction (Memory audit M09).
                from kazma_core.memory.consolidator import user_turn_index
                from kazma_core.memory.forget import rewind_memory

                memory = await rewind_memory(
                    thread_id, before, messages,
                    tenant_id=space_of_state(snap.values),
                    from_turn=max(1, user_turn_index(messages[: edited + 1])))
            logger.info("[agent-handler] /edit thread=%s len=%d", thread_id, len(corrected_text))
            return (
                corrected_text,
                "✅ Replaced last response" + _rewind_memory_note(memory, "the old one")
                + " You can continue the conversation.",
            )
        except Exception as exc:
            logger.warning("[agent-handler] /edit failed: %s", exc, exc_info=True)
            return corrected_text, "⚠️ Could not edit the last response: the chat could not be changed. Try again."

    # ── /replay <step> + /fork <step>: Time-travel restore + branch ──
    #
    # A step is named by its id as `/replay list` shows it (the first eight
    # characters are enough); an iteration number is no address, it restarts
    # every turn (Time Travel audit TT-01). Both go through
    # kazma_ui.thread_rewind, the one service every surface calls.

    _REPLAY_SUBCOMMANDS = ("list", "compare", "clear")

    def _extract_replay_command(text: str | None) -> str | None:
        """The step named by ``/replay <step>``; None for anything else
        (bare ``/replay`` and ``/replay list|compare|clear`` are the slash
        resolver's)."""
        if not text:
            return None
        parts = text.strip().split()
        if len(parts) != 2 or parts[0].lower() != "/replay":
            return None
        if parts[1].lower() in _REPLAY_SUBCOMMANDS:
            return None
        return parts[1]

    def _extract_fork_command(text: str | None) -> str | None:
        """The step named by ``/fork <step>``; ``""`` for a bare ``/fork``."""
        if not text:
            return None
        parts = text.strip().split()
        if not parts or parts[0].lower() != "/fork":
            return None
        return parts[1] if len(parts) >= 2 else ""

    _REFUSAL_TEXT = {
        "turn_running": "⏳ A turn is running in this chat. Try again when it ends.",
        "not_found": "📭 No such step in this chat. `/replay list` shows each step's id.",
        "snapshot_truncated": (
            "⚠️ That step was too large to keep whole. It can be read on the Time Travel page, "
            "but not restored or forked."
        ),
        "store_unavailable": "⚠️ The saved steps could not be read (the server log says why).",
        "owner_unavailable": "⚠️ The new chat's owner could not be recorded, so nothing was forked.",
        "memory_ledger_unavailable": (
            "⚠️ What this chat keeps out of memory could not be copied to the fork, "
            "so nothing was forked."
        ),
        "thread_record_unavailable": (
            "⚠️ Where this chat lives could not be read or recorded, so nothing was changed "
            "(the server log says why)."
        ),
        "no_space": "⚠️ This chat is not tied to a space yet, so nothing was forked.",
        "not_your_chat": "⛔ Only the person who started this chat, or an owner of this space, "
                         "can restore it, fork it or delete its steps.",
        "identity_unavailable": "⚠️ Whose chat this is could not be read right now, so nothing "
                                "was changed. Try again in a moment.",
    }

    def _refusal_text(refused: Any) -> str:
        if refused.code == "approval_pending":
            tools = ", ".join(sorted({g.get("tool") or "a tool" for g in refused.gates})) or "a tool"
            return (
                f"⏸️ An approval is waiting in this chat ({tools}). "
                "Approve or deny it first, then restore."
            )
        return _REFUSAL_TEXT.get(refused.code, f"⚠️ {refused.detail}")

    async def _resolve_step(thread_id: str, ref: str) -> str | None:
        from kazma_core.time_travel import process_recorder

        recorder = await asyncio.to_thread(process_recorder)
        return await asyncio.to_thread(recorder.resolve_ref, thread_id, ref)

    async def _handle_replay(thread_id: str, config: dict[str, Any], ref: str, msg: Any = None) -> str:
        """Restore this chat to the step *ref* names."""
        from kazma_core.time_travel import SnapshotStoreError
        from kazma_ui.thread_rewind import RewindRefused, rewind_thread

        try:
            snapshot_id = await _resolve_step(thread_id, ref)
            if snapshot_id is None:
                return _REFUSAL_TEXT["not_found"]
            platform = str(getattr(msg, "platform", "") or "gateway")
            out = await rewind_thread(
                graph, thread_id, snapshot_id,
                actor=f"{platform}:{getattr(msg, 'sender_id', '') or ''}", surface=platform,
            )
        except RewindRefused as refused:
            return _refusal_text(refused)
        except SnapshotStoreError:
            return _REFUSAL_TEXT["store_unavailable"]
        except Exception as exc:
            logger.warning("[agent-handler] /replay failed: %s", exc, exc_info=True)
            return f"⚠️ Could not restore step `{ref}`: {exc}"
        return (
            f"🕰️ *Restored this chat to step `{snapshot_id[:8]}` (turn {out['turn_index']}).*\n\n"
            "The later turns were taken back: from this chat, from what Kazma remembered of "
            "them, and from its saved steps. Files written, commands run and messages sent "
            "are not undone.\n\n"
            + ("The web page still shows this chat's later messages: where this step sits among "
               "them is not known, so none was removed.\n\n" if out.get("transcript_kept") else "")
            + "Your next message continues from here."
        )

    async def _handle_fork(
        thread_id: str, config: dict[str, Any], ref: str,
        msg: Any, _store: Any, sender: str,
    ) -> str:
        """Fork the step *ref* names into a NEW thread (original stays intact)."""
        if not ref:
            return (
                "✏️ *Usage:* `/fork <step>` — branches that step into a new chat.\n\n"
                "`/replay list` shows each step's id."
            )
        import uuid

        from kazma_core.time_travel import SnapshotStoreError
        from kazma_ui.thread_rewind import RewindRefused, fork_thread

        try:
            snapshot_id = await _resolve_step(thread_id, ref)
            if snapshot_id is None:
                return _REFUSAL_TEXT["not_found"]
            # Mint a new thread id (copy /new pattern). The forking sender owns
            # it (ownership gate, audit H-3): the service records the owner
            # first, off the loop, and refuses when it cannot.
            new_thread_id = f"gw-{msg.platform}-{sender.replace(':', '_')}-{uuid.uuid4().hex[:8]}"
            # chat_id/user_id/message_id stay out of graph state (AGENTS.md §2).
            # Do not touch active_thread.{sender}.
            out = await fork_thread(
                graph, thread_id, snapshot_id,
                actor=f"{msg.platform}:{sender}", surface=str(msg.platform or "gateway"),
                new_thread_id=new_thread_id, owner=sender,
            )
        except RewindRefused as refused:
            return _refusal_text(refused)
        except SnapshotStoreError:
            return _REFUSAL_TEXT["store_unavailable"]
        except Exception as exc:
            logger.warning("[agent-handler] /fork failed: %s", exc, exc_info=True)
            return f"⚠️ Could not fork step `{ref}`: {exc}"

        # Copy platform context so the fork can route replies. Override the
        # source thread_id (injected at handler entry) so consumers reading
        # ctx["thread_id"] on the fork's row get the fork id, not the original
        # thread (deep-audit 2026-08-19, finding #6).
        try:
            src_ctx = await _store.get(thread_id)
            if src_ctx:
                fork_ctx = dict(src_ctx)
                fork_ctx["thread_id"] = new_thread_id
                await _store.put(new_thread_id, fork_ctx)
        except Exception:
            logger.warning("[agent-handler] /fork: could not copy session context", exc_info=True)

        listed = (
            "The fork is in the Web UI sidebar."
            if out.get("chat_saved")
            else "Its chat could not be saved, so it is not in the Web UI sidebar."
        )
        return (
            f"🌿 *Forked step `{snapshot_id[:8]}` into a new chat.*\n\n"
            f"  New thread: `{new_thread_id}`\n"
            f"  Title: {out.get('title')}\n\n"
            f"The original chat is unchanged. {listed}"
        )

    # ── Register send_message backends (telegram + discord + slack) ──
    # Cron captures delivery_target as "discord:…" / "slack:…" at schedule
    # time (AGENTS.md §16B). Only telegram was registered, so those fires
    # returned "no backend" (audit H-2). One handler: parse platform: off
    # target_id and route through GatewayManager.send. chat_id stays out of
    # graph state.
    try:
        from kazma_core.tools.send_message import register_message_backend

        # NOTE (2026-09-03): this MUST NOT be named `handler` — it shadowed
        # the incoming-message closure defined above, so `return handler`
        # handed the gateway the SEND backend instead of the message
        # processor. Every inbound platform message died with
        # ``_handler() missing 1 required positional argument: 'text'``
        # (Telegram /sessions silently dropped). Distinct name, distinct
        # role: send_backend routes OUTBOUND deliveries only.
        send_backend = make_gateway_send_handler(manager, _store)
        for name in ("telegram", "discord", "slack"):
            register_message_backend(name, send_backend)
    except ImportError:
        logger.debug("[agent-handler] kazma_core not available — backend registration skipped")

    return handler
