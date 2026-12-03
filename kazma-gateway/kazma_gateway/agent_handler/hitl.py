"""HITL submodule — graph interrupt detection and approval resume handlers."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from typing import Any

from kazma_core.english_count import count_noun

from kazma_gateway.gateway import IncomingMessage, OutboundMessage, SessionStore

from .store import _build_target_id

logger = logging.getLogger(__name__)

__all__: list[str] = []


def _minutes_ago(at: float | None) -> str:
    import time

    if not at:
        return "earlier"
    minutes = max(0, int((time.time() - float(at)) // 60))
    return "just now" if minutes < 1 else f"{count_noun(minutes, 'minute')} ago"


#: What became of a card's call when its chat went away
#: (``hitl_gates.CHAT_GONE_FATES``), as a chat app is told on a late tap.
_FATE_TEXT = {
    "not_needed": "it was never answered, and its call did not run",
    "not_run": "it was approved, but its call had not started and did not run",
    "cut": "it was approved and its call had started; whether it ran is not known",
    "denied": "it was denied, and its call did not run",
    "expired": "it expired unanswered, and its call did not run",
}


async def _decided_card_message(requested_gate: str) -> str | None:
    """What the registry recorded for the card that was tapped, or None.

    Live 2026-10-18: a card that had expired unanswered (the watchdog's
    timeout, recorded ``deny`` by ``watchdog:timeout``) was tapped twelve
    minutes later and answered "Already handled -- this approval was applied
    earlier": the old message judged by the turn having finished, never by
    the card's own decision.
    """
    if not requested_gate:
        return None
    try:
        from kazma_core.safety.hitl_gates import (
            ended_fate,
            expired_unanswered,
            gate_for_async,
            gate_registry_enabled,
        )

        if not gate_registry_enabled():
            return None
        gate = await gate_for_async(requested_gate)
    except (sqlite3.Error, OSError, ValueError):
        logger.debug("[HITL] gate lookup for a stale card failed", exc_info=True)
        return None
    if gate is None or gate.is_live:
        return None
    tool = gate.tool or "the tool"
    when = _minutes_ago(gate.settled_at or gate.claimed_at)
    fate = ended_fate(gate.state, gate.decision, gate.actor, gate.ended_reason)
    if fate:
        # Its chat went away (chat_runs_end): what became of the call, per
        # decision -- an approval whose call never ran is never "applied".
        return f"⚠️ This approval's chat went away {when}: {_FATE_TEXT.get(fate, fate)}."
    if expired_unanswered(gate.actor):
        return (
            f"⏱ This approval expired {when}: nobody answered in time, so "
            f"{tool} was not run. Send the request again if you still want it."
        )
    decision = (gate.decision or "").lower()
    if decision.startswith("approve") or decision in ("yolo", "tool"):
        return None  # the approve path below says it, with its debounce
    if decision.startswith("deny"):
        return f"🚫 This approval was denied {when}; {tool} was not run."
    if gate.state in ("superseded", "error") or decision:
        return (
            f"⚠️ This approval card is no longer active ({gate.state}); {tool} "
            "was not run from it. Send the request again if you still want it."
        )
    return None


async def _stale_approval_message(
    graph: Any,
    config: dict[str, Any],
    thread_id: str,
    *,
    action: str,
    approved: bool,
    requested_gate: str = "",
) -> str | None:
    """Human message for a late/duplicate approve, or None to stay silent.

    The tapped card's own recorded decision comes first (an expired or
    denied card says so). Otherwise: if we recently completed a resume for
    this thread, silence the second tap; if the graph already finished with
    an assistant answer, say so honestly — never claim "Nothing was
    executed" when work already completed.
    """
    import time

    decided = await _decided_card_message(requested_gate)
    if decided is not None:
        return decided

    try:
        from kazma_core.config_store import get_config_store

        last = await asyncio.to_thread(get_config_store().get, f"hitl.last_resume.{thread_id}")
        if isinstance(last, dict):
            at = float(last.get("at") or 0)
            if at and (time.time() - at) < 90:
                # Duplicate within 90s of a successful resume — no spam.
                return None
    except Exception:
        logger.debug(
            "[hitl] could not read the last resume time; a duplicate notice may follow", exc_info=True,
        )

    # Graph finished (no next nodes) — likely already approved and completed.
    try:
        snapshot = await graph.aget_state(config)
        next_nodes = getattr(snapshot, "next", None) or ()
        vals = getattr(snapshot, "values", None) or {}
        msgs = vals.get("messages") or []
        has_assistant = any(
            isinstance(m, dict)
            and m.get("role") in ("assistant", "ai")
            and str(m.get("content") or "").strip()
            and not m.get("tool_calls")
            for m in msgs[-6:]
        )
        if not next_nodes and has_assistant and approved:
            try:
                import time as _t

                from kazma_core.config_store import get_config_store

                def _first_notice() -> bool:
                    cs = get_config_store()
                    notice_key = f"hitl.last_stale_notice.{thread_id}"
                    prev = cs.get(notice_key)
                    if isinstance(prev, dict) and (_t.time() - float(prev.get("at") or 0)) < 90:
                        return False
                    cs.set(notice_key, {"at": _t.time()}, category="safety")
                    return True

                if not await asyncio.to_thread(_first_notice):
                    return None
            except Exception:
                pass
            return (
                "✅ Already handled — this approval was applied earlier and the "
                "turn finished. You can ignore this button (or send a new request)."
            )
        if not next_nodes and not approved:
            return (
                "ℹ️ No pending approval on this chat (already resolved or expired)."
            )
    except Exception:
        logger.debug("[HITL] stale-message state probe failed", exc_info=True)

    return (
        "⚠️ This approval card is no longer active "
        "(already resolved, or a newer turn replaced it).\n"
        "If you still need the action, send your request again."
    )


async def _check_graph_interrupt(graph: Any, config: dict[str, Any]) -> dict[str, Any] | None:
    """Return the hitl_approval interrupt payload if the graph is paused, else None.

    After ``graph.ainvoke()`` returns, an interrupt() in tool_worker_node
    leaves the graph paused at a checkpoint. This inspects the snapshot
    for a pending ``hitl_approval`` task and returns its payload.
    """
    from kazma_core.agent.turn import peek_interrupt

    return await peek_interrupt(graph, config)


#: Approval cards sent per thread, newest last:
#: (sent_at, fingerprint, counts_toward_burst).
_recent_cards: dict[str, list[tuple[float, str, bool]]] = {}

#: An identical request inside this window is a duplicate, not a new decision.
_DUPLICATE_WINDOW_S = 180.0

#: More than this many *retry-loop* cards in _BURST_WINDOW_S is a storm, not
#: a conversation. On 2026-08-30 nine shell_exec variants arrived in three
#: minutes after auto-deny. Distinct X posts / proposal_id cards are
#: separate human decisions and must not share that bucket.
_BURST_LIMIT = 3
_BURST_WINDOW_S = 240.0

#: Official X writes + any proposal-backed outbound. Each distinct text /
#: proposal_id is its own card; the 180s identical-fingerprint check still
#: covers true retry loops.
_BURST_EXEMPT_TOOLS = frozenset({
    "x_post",
    "x_delete_post",
    "x_schedule_post",
    "x_cancel_scheduled_post",
    "book_x_post",
})


def _counts_toward_burst(tool: str, args: Any) -> bool:
    """True for exec-style retry loops; False for distinct operator decisions."""
    if str(tool or "") in _BURST_EXEMPT_TOOLS:
        return False
    if isinstance(args, dict) and str(args.get("proposal_id") or "").strip():
        return False
    return True


def approval_card_suppressed(thread_id: str, tool: str, args: Any) -> str | None:
    """Should this card be withheld? Returns why, or None to send it.

    A short ``approval_timeout_seconds`` with ``auto_deny_on_timeout`` means an
    operator who steps away gets each request auto-denied -- and a model reads
    that denial as "that approach failed", so it tries another one, which
    raises another card. On 2026-08-30 that produced nine approval prompts in
    three minutes for the same underlying intent, at exactly the 60s cadence.

    The reason text in ``hitl_timeout`` now tells the model to stop, but a
    prompt is a request, not a guarantee. This is the mechanical half: after a
    burst of *retry-loop* cards (exec variants), further exec cards for that
    thread are withheld until the operator says something. Distinct X posts
    and proposal-backed cards always notify (identical fingerprints still
    collapse inside ``_DUPLICATE_WINDOW_S``). Withheld, never auto-approved
    -- the tool still does not run.
    """
    import hashlib
    import time

    now = time.time()

    # Prune stale threads when map grows to avoid slow memory leaks
    if len(_recent_cards) > 128:
        stale_threads = [
            tid
            for tid, hist in list(_recent_cards.items())
            if not hist or (now - max((float(r[0]) for r in hist), default=0)) >= _BURST_WINDOW_S
        ]
        for tid in stale_threads:
            _recent_cards.pop(tid, None)

    try:
        fingerprint = hashlib.sha256(
            f"{tool}:{args!r}".encode("utf-8", "replace")
        ).hexdigest()[:16]
    except Exception:  # noqa: BLE001
        fingerprint = str(tool)

    counts = _counts_toward_burst(tool, args)
    history: list[tuple[float, str, bool]] = []
    for row in _recent_cards.get(thread_id, []):
        ts = float(row[0])
        fp = str(row[1])
        c = True if len(row) < 3 else bool(row[2])
        if now - ts < _BURST_WINDOW_S:
            history.append((ts, fp, c))

    for ts, fp, _c in history:
        if fp == fingerprint and now - ts < _DUPLICATE_WINDOW_S:
            if not history:
                _recent_cards.pop(thread_id, None)
            else:
                _recent_cards[thread_id] = history
            return (
                f"identical {tool} approval already sent "
                f"{int(now - ts)}s ago — not repeating it"
            )

    if counts:
        storm = sum(1 for _ts, _fp, c in history if c)
        if storm >= _BURST_LIMIT:
            if not history:
                _recent_cards.pop(thread_id, None)
            else:
                _recent_cards[thread_id] = history
            return (
                f"{count_noun(storm, 'approval request')} already sent for this thread in "
                f"the last {count_noun(int(_BURST_WINDOW_S / 60), 'minute')} — muting further "
                "cards until you reply. Nothing has been approved or run."
            )

    # Hard ceiling on distinct threads
    if len(_recent_cards) >= 512 and thread_id not in _recent_cards:
        oldest_tid = min(
            _recent_cards.keys(),
            key=lambda k: max((float(r[0]) for r in _recent_cards[k]), default=0),
        )
        _recent_cards.pop(oldest_tid, None)

    history.append((now, fingerprint, counts))
    _recent_cards[thread_id] = history
    return None


def clear_approval_throttle(thread_id: str) -> None:
    """Forget a thread's card history — the operator engaged, so the mute lifts."""
    _recent_cards.pop(thread_id, None)


#: Tools where a hidden suffix is the difference between a copy and a wipe.
#: ``cp a b && rm -rf c`` truncated after the ``cp`` reads as harmless.
EXEC_TOOLS = frozenset({
    "shell_exec", "python_exec", "code_exec", "computer_use", "browser_eval_js",
})

#: Telegram caps a message at 4096 characters. Leave room for the header, the
#: reply instructions and the tool name.
_ARGS_BUDGET = 3200
_MULTI_BUDGET = 600
_PATCH_TOOLS = frozenset({"file_apply_patch", "file_apply_patch_set"})

#: Tools whose payload arg is a DOCUMENT, not a decision.
#:
#: ``EXEC_TOOLS`` must be shown whole because the dangerous half of a chained
#: command is at the end. That rule was written for ``shell_exec`` and then
#: applied to every tool, which is how a Telegram card came to be a 3,200-
#: character Arabic markdown file rendered as a single JSON line of literal
#: ``\n`` escapes, ending in "open the web UI to see the remaining 638
#: characters before approving" (2026-09-17).
#:
#: Nobody authorises a file write by reading the prose. The decision is
#: *this many bytes, to this path* -- so lead with that and show enough of the
#: body, with real line breaks, to recognise it.
_CONTENT_TOOLS: dict[str, tuple[str, ...]] = {
    "file_write": ("content",),
    "file_append": ("content",),
}

#: Rendered body lines to show for a content tool, and the cap per line.
_CONTENT_PREVIEW_LINES = 15
_CONTENT_LINE_CHARS = 110

#: Characters that can make two strings differ while looking identical.
#: Arabic and Hebrew text collects bidi controls; editors and copy-paste add
#: zero-width joiners, NBSP and BOMs.
#:
#: Zero-width and bidi marks are DELETED, but the space-like ones are folded
#: to an ordinary space rather than dropped: a NBSP swapped for a space is the
#: commonest invisible edit there is, and deleting both sides would also call
#: ``a b`` and ``ab`` identical.
#: Written as CODE POINTS, never as literal characters. A source file that
#: holds real bidi controls is the Trojan Source hazard (CVE-2021-42574):
#: it renders differently from how it compiles, which is exactly the
#: confusion this table exists to detect. Bandit B613 fails the build on it,
#: correctly, and the first version of this table tripped it.
_INVISIBLE: dict[int, str | None] = {
    # Deleted outright -- these have no width, so removing them from both
    # sides cannot merge two genuinely different strings.
    **dict.fromkeys(
        (
            0x200B, 0x200C, 0x200D, 0x200E, 0x200F,  # ZWSP ZWNJ ZWJ LRM RLM
            0x202A, 0x202B, 0x202C, 0x202D, 0x202E,  # LRE RLE PDF LRO RLO
            0x2066, 0x2067, 0x2068, 0x2069,          # LRI RLI FSI PDI
            0xFEFF,                                  # BOM / ZWNBSP
        ),
        None,
    ),
    # Folded to a space, NOT deleted: a NBSP swapped for a space is the
    # commonest invisible edit there is, and deleting both sides would also
    # call ``a b`` and ``ab`` identical.
    **dict.fromkeys(
        (
            0x00A0,  # NBSP
            0x202F,  # narrow NBSP
            0x2007,  # figure space
            0x2009,  # thin space
            0x200A,  # hair space
        ),
        " ",
    ),
}


def _hunk_lines(old: str, new: str, *, limit: int = 40) -> list[str]:
    lines: list[str] = []
    for ln in str(old or "").splitlines()[:limit]:
        lines.append(f"- {ln}")
    for ln in str(new or "").splitlines()[:limit]:
        lines.append(f"+ {ln}")
    return lines


def _describe_noop(old: str, new: str) -> str | None:
    """Explain a hunk whose two sides look identical on screen, else None.

    A card showed ``- الصدق المدمج: …`` above ``+ الصدق المدمج: …``,
    character-for-character identical to the eye (2026-09-17). Something
    invisible differed -- bidi marks, a zero-width joiner, NBSP, CRLF, or
    NFC/NFD normalisation -- and the operator was asked to approve a change
    they had no way to see. Name the difference, or say there is none.
    """
    o, n = str(old or ""), str(new or "")
    if o != n:
        import unicodedata

        if unicodedata.normalize("NFC", o) == unicodedata.normalize("NFC", n):
            return "the two sides differ only in Unicode normalisation (NFC/NFD)"
        if o.replace("\r\n", "\n") == n.replace("\r\n", "\n"):
            return "the two sides differ only in line endings (CRLF vs LF)"
        # Invisible formatting characters: bidi controls, zero-width marks,
        # and the non-breaking spaces that Arabic and French text collect.
        if o.translate(_INVISIBLE) == n.translate(_INVISIBLE):
            return (
                "the two sides differ only in invisible characters "
                "(bidi marks / zero-width / non-breaking spaces)"
            )
        if o.strip() == n.strip():
            return "the two sides differ only in leading/trailing whitespace"
        return None
    return "this patch changes NOTHING — the two sides are identical"


def _format_patch_preview(tool: str, args: Any) -> str | None:
    """Human diff for apply-patch tools. None → fall back to JSON."""
    if tool not in _PATCH_TOOLS or not isinstance(args, dict):
        return None
    patches = args.get("patches")
    if tool == "file_apply_patch":
        patches = [args]
    if not isinstance(patches, list) or not patches:
        return None
    out: list[str] = [f"{len(patches)} file(s):"]
    for i, item in enumerate(patches[:20], 1):
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or args.get("path") or "?")
        out.append(f"\n{i}. {path}")
        patch = str(item.get("patch") or "").strip()
        if patch:
            out.extend(patch.splitlines()[:80])
        else:
            old = str(item.get("old_string") or "")
            new = str(item.get("new_string") or "")
            note = _describe_noop(old, new)
            if note:
                # Say it BEFORE the hunk. Printed after, it reads as a caption
                # on a diff the operator has already tried and failed to read.
                out.append(f"  ⚠️ {note}")
            out.extend(_hunk_lines(old, new))
    return "\n".join(out)


def _format_content_preview(tool: str, args: Any) -> str | None:
    """Lead with the decision, then a readable excerpt. None → fall back.

    The decision for a write is *how much, to where*. The body is evidence you
    skim to recognise the document, so it is shown with real line breaks
    rather than JSON-escaped onto one line.
    """
    fields = _CONTENT_TOOLS.get(tool)
    if not fields or not isinstance(args, dict):
        return None
    field = next((f for f in fields if isinstance(args.get(f), str)), None)
    if field is None:
        return None

    body = args[field]
    lines: list[str] = []
    path = args.get("path")
    if path:
        lines.append(f"path: {path}")
    all_lines = body.splitlines()
    lines.append(
        f"{field}: {count_noun(len(body), 'character')}, {count_noun(len(all_lines), 'line')}"
    )

    # Any other arg is small and decision-relevant (encoding, mode) — keep it.
    for k, v in args.items():
        if k in fields or k == "path":
            continue
        lines.append(f"{k}: {v!r}")

    shown = all_lines[:_CONTENT_PREVIEW_LINES]
    lines.append("")
    lines.append(f"--- first {len(shown)} of {count_noun(len(all_lines), 'line')} ---")
    for ln in shown:
        lines.append(
            ln if len(ln) <= _CONTENT_LINE_CHARS
            else ln[:_CONTENT_LINE_CHARS] + " …"
        )
    remaining = len(all_lines) - len(shown)
    if remaining > 0:
        lines.append(f"--- {count_noun(remaining, 'more line')} not shown ---")
    return "\n".join(lines)


def _is_follow_tool(tool: str) -> bool:
    from kazma_core.safety.github_follow import FOLLOW_TOOLS

    return str(tool or "") in FOLLOW_TOOLS


def _clip_to_budget(tool: str, text: str, budget: int) -> str:
    """The card text, cut only when it does not fit, and the cut is said."""
    if len(text) <= budget:
        return text
    hidden = len(text) - budget
    warning = f"\n\n⚠️ {hidden} MORE CHARACTERS ARE NOT SHOWN."
    if tool in EXEC_TOOLS:
        warning += (
            "\nDo NOT approve this from chat — you would be authorising a "
            "command you cannot read. Open the web UI, which shows all of it."
        )
    elif _is_follow_tool(tool):
        warning += (
            "\nDo NOT approve this from chat — the login list is cut. "
            "Open the web UI, which shows all of it."
        )
    else:
        warning += "\nOpen the web UI to see the rest before approving."
    return text[:budget] + warning


def _follow_card_clipped(tool: str, shown: str) -> bool:
    return _is_follow_tool(tool) and "MORE CHARACTERS ARE NOT SHOWN" in shown


def _decision_lines(request_id: str, *, approve: bool, why: str = "") -> list[str]:
    if approve:
        return [
            f"Reply: hitl approve {request_id}",
            f"   or: hitl deny {request_id}",
        ]
    return [
        why or "The login list is cut. Open the web UI to approve it.",
        f"   or: hitl deny {request_id}",
    ]


def _forget_card_refusal(payload: dict[str, Any]) -> str:
    """Why a chat app cannot take this card's approval, or "": a forget by
    text whose chosen forms do not all fit the message (``card_notes.
    forget_card_fits``) -- a form it forgets is never left off its card."""
    from kazma_core.safety.card_notes import NOTE_TEXT, forget_card_fits

    lang = str(payload.get("card_lang") or "")
    if forget_card_fits(payload.get("card_notes"), lang):
        return ""
    words = NOTE_TEXT["forget_too_many"]
    return words[lang] if lang in ("ar", "en") else f"{words['ar']}\n{words['en']}"


def _follow_login_lines(name: str, args: Any, supplied: Any) -> str:
    """The login list the card was given, before the budget cut it.

    The list is plain text already on the card. This does not re-render the
    card (that path reads the code-exec note, a loop-stall helper).
    """
    if isinstance(supplied, str) and supplied.strip():
        return supplied
    from kazma_core.safety.github_follow import approval_text

    listed = approval_text(str(name or ""), args)
    return listed or ""


def _payload_follow_clipped(payload: dict[str, Any]) -> bool:
    """True when this card's follow list was cut at the budget the card uses.

    Only a batch card cuts one. A single follow card holds the longest list a
    call can carry (``FOLLOW_ACT_CAP`` logins of 39 characters and the count
    of the rest, about 2,200 characters) under ``_ARGS_BUDGET``; a batch card
    gives each call ``_MULTI_BUDGET``. So the chat-approval refusal
    (``_chat_approval_stopped``) is reached by batch cards alone.
    ``tests/test_github_follow.py`` renders the longest single card and
    fails when it would clip. The single-card check stays, so a larger cap or
    a smaller budget is still refused from chat rather than approved unread.
    """
    tools = payload.get("tools")
    if isinstance(tools, list) and len(tools) > 1:
        for item in tools:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("tool") or "")
            args = item.get("args")
            if args is None:
                args = item.get("arguments")
            lines = _follow_login_lines(name, args, item.get("login_lines"))
            if _is_follow_tool(name) and len(lines) > _MULTI_BUDGET:
                return True
        return False
    name = str(payload.get("tool") or "")
    lines = _follow_login_lines(name, payload.get("args"), payload.get("login_lines"))
    return _is_follow_tool(name) and len(lines) > _ARGS_BUDGET


def _format_args_for_approval(
    tool: str, args: Any, *, budget: int = _ARGS_BUDGET
) -> str:
    """Render args for a card that a human is about to authorise.

    This used to be ``str(args)[:300] + "…"``. On 2026-08-30 that produced a
    card asking approval for::

        shell_exec: 'cd ... && cp "a.jpg" "b.jpg" && cp "c.jpg" "d.jpg" && cp "phot…

    -- a chained shell command whose tail was invisible. The dangerous half of
    a command is usually at the end, so an approval prompt that elides it is
    asking for consent to something unread.

    Nothing is hidden silently now. Commands are shown whole when they fit,
    and when they genuinely cannot fit the card SAYS SO, in the imperative,
    rather than trailing off in an ellipsis that reads like formatting.
    """
    import json

    from kazma_core.safety.github_follow import approval_text

    listed = approval_text(str(tool or ""), args)
    if listed is not None:
        text = listed
    else:
        preview = _format_patch_preview(tool, args)
        if preview is None:
            preview = _format_content_preview(tool, args)
        if preview is not None:
            text = preview
        else:
            try:
                text = json.dumps(args, ensure_ascii=False, indent=2, default=str)
            except Exception:  # noqa: BLE001
                text = str(args)
    try:
        from kazma_core.tools.code_exec import jail_note_for_tool

        note = jail_note_for_tool(tool)
        if note:
            text = f"{text}\n\n{note}"
    except Exception:
        pass

    return _clip_to_budget(tool, text, budget)


def _gate_request_id(thread_id: str, payload: dict[str, Any]) -> str:
    """Bind a platform control to its checkpoint interrupt when available."""
    gate_id = str(payload.get("interrupt_id") or "")
    return f"{thread_id}~{gate_id}" if gate_id else thread_id


def _public_card(tool: Any, tools: Any) -> tuple[tuple[str, str] | None, dict[str, Any], int]:
    """``(public action, keyboard labels, draft clip)`` for a card.

    An always-ask tool (X writes) takes a one-time approval only, and its card
    names the public action it approves ("Post now") and shows the post whole,
    so it cannot be read as one more step of the work around it (2026-10-16:
    an x_post card was approved as part of "check the metrics").
    """
    from kazma_core.safety.hitl_grants import one_time_only
    from kazma_core.safety.public_actions import public_action

    one_time = one_time_only(tools if isinstance(tools, list) else [], str(tool or ""))
    public = public_action(*one_time) if one_time else None
    labels: dict[str, Any] = {"task": not one_time}
    if public:
        labels["approve_label"] = public[1]
    return public, labels, (600 if one_time else 240)


#: What a card for an always-ask tool that is not a public action says (a
#: folder-access request): the web card's ``chat.hitl_tip_always``.
ASKS_EVERY_TIME = "This tool asks you every time: YOLO and grants cannot skip it."


def _card_note_lines(payload: dict[str, Any]) -> list[str]:
    """The card's notes, worded: why a fetch asks, what a repository makes
    git run -- in the language of the message the card answers
    (``safety.card_notes``)."""
    from kazma_core.safety.card_notes import note_lines

    lang = str(payload.get("card_lang") or "")
    return [f"⚠️ {line}" for line in note_lines(payload.get("card_notes"), lang)]


def _single_tool_card_text(
    tool: Any, args_str: str, proposal_lines: list[str], request_id: str,
    public: tuple[str, str] | None, *, always: bool = False,
    notes: list[str] | None = None, approve: bool = True, why: str = "",
) -> str:
    """A one-tool card's text: a public action first names itself and shows
    exactly what it publishes, then the call. *notes* are the card's notes
    (``safety.card_notes``), worded."""
    drafts = "\n".join(proposal_lines) + "\n" if proposal_lines else ""
    noted = "".join(f"{line}\n\n" for line in (notes or []))
    reply = "\n".join(_decision_lines(request_id, approve=approve, why=why))
    if public:
        return (
            f"📢 {public[0]}\n\n{drafts}Tool: {tool}\nArgs: {args_str}\n\n{noted}"
            "This is a public action and asks you every time. Read the text "
            f"above before you answer.\n\n{reply}"
        )
    note = f"{ASKS_EVERY_TIME}\n\n" if always else ""
    return f"⚠️ Approval required\nTool: {tool}\nArgs: {args_str}\n\n{drafts}{noted}{note}{reply}"


def _build_approval_prompt(
    payload: dict[str, Any],
    thread_id: str,
    *,
    platform: str = "telegram",
) -> dict[str, Any]:
    """Build the approval prompt text + platform-specific interactive controls.

    All platforms share the ``hitl:approve|deny:<id>`` action vocabulary
    (Telegram keyboards, Discord components, Slack Block Kit).

    A card someone else answers (Spaces S3-04: N21's admin, N4's approvers
    -- the card names them, ``answered_by``) reaches the asker's chat
    without buttons, saying whom it waits for.
    """
    out = _approval_prompt(payload, thread_id, platform=platform)
    answerers = [str(a) for a in payload.get("answered_by") or () if a]
    asker = str(payload.get("asker") or "")
    if answerers and asker and asker not in answerers:
        names = ", ".join(str(n) for n in payload.get("answered_by_names") or () if n) or "someone else"
        out = {**out, "markup": None,
               "text": out["text"] + "\n\n⏳ Waiting for " + names + " to answer this approval."}
    return out


def _approval_prompt(
    payload: dict[str, Any],
    thread_id: str,
    *,
    platform: str = "telegram",
) -> dict[str, Any]:
    """The card's text and controls, as everyone who may answer sees it."""
    request_id = _gate_request_id(thread_id, payload)
    tool = payload.get("tool", "unknown")
    args = payload.get("args", {})
    # Credentials never reach the chat-visible card (http_request's
    # Authorization header, MCP env keys, git token URLs, vault_store's
    # value): the one approval-card redactor, shared with the swarm bus's card
    # (audit 2026-11-10: this card's own exact-name list missed access_token,
    # client_secret, bot_token...).
    from kazma_core.security.approval_args import redact_arguments

    supplied = payload.get("login_lines")
    if isinstance(supplied, str) and supplied.strip():
        args_str = _clip_to_budget(str(tool or ""), supplied, _ARGS_BUDGET)
    else:
        args_str = _format_args_for_approval(tool, redact_arguments(tool, args))
    tools = payload.get("tools") or []
    _public, _labels, _clip = _public_card(tool, tools)
    _note_lines = _card_note_lines(payload)
    _forget_refused = _forget_card_refusal(payload)
    # S1-3: proposal-backed posts — show the STORED drafts this approval
    # publishes, resolved server-side from the durable artifact store. The
    # user approves the stored text, not the model's memory.
    proposal_lines: list[str] = []
    try:
        _prop_sources: list[dict[str, Any]] = []
        if isinstance(payload.get("proposal"), dict):
            _prop_sources.append(payload["proposal"])
        if isinstance(tools, list):
            for _t in tools:
                if isinstance(_t, dict) and isinstance(_t.get("proposal"), dict):
                    _prop_sources.append(_t["proposal"])
        for _p in _prop_sources:
            _items = _p.get("items") or []
            if not isinstance(_items, list) or not _items:
                continue
            proposal_lines.append(
                f"📋 Content to publish — stored proposal "
                f"{_p.get('proposal_id', '')} (verified against your approval):"
            )
            for _item in _items[:8]:
                if isinstance(_item, dict):
                    proposal_lines.append(
                        f"  • {_item.get('id', '')}: "
                        f"{str(_item.get('text') or '')[:_clip]}"
                    )
        if proposal_lines:
            proposal_lines.append("")
    except Exception:
        proposal_lines = []
    if isinstance(tools, list) and len(tools) > 1:
        lines = [
            "⚠️ Approval required",
            f"{count_noun(len(tools), 'action')} in this turn:",
            "",
        ]
        chat_approve = not _forget_refused
        for i, item in enumerate(tools, 1):
            if not isinstance(item, dict):
                continue
            tname = str(item.get("name") or item.get("tool") or "tool")
            targs = redact_arguments(tname, item.get("args") or item.get("arguments") or {})
            supplied = item.get("login_lines")
            if isinstance(supplied, str) and supplied.strip():
                tstr = _clip_to_budget(tname, supplied, _MULTI_BUDGET)
            else:
                tstr = _format_args_for_approval(tname, targs, budget=_MULTI_BUDGET)
            if _follow_card_clipped(tname, tstr):
                chat_approve = False
            lines.append(f"{i}. {tname}: {tstr}")
        lines.extend(_note_lines)
        lines.extend(proposal_lines)
        if not _labels["task"] and not _public:
            lines.extend(["", ASKS_EVERY_TIME])
        lines.extend(["", *_decision_lines(request_id, approve=chat_approve, why=_forget_refused)])
        text_multi = "\n".join(lines)
        from kazma_gateway.adapters.markup import approval_markup

        plat_multi = (platform or "telegram").lower()
        labels_multi = dict(_labels)
        if not chat_approve:
            labels_multi["approve"] = False
            labels_multi["task"] = False
        markup_multi = approval_markup(
            plat_multi, request_id, details=text_multi, **labels_multi,
        )
        return {"text": text_multi, "markup": markup_multi, "platform": plat_multi}
    # Phase 3: semantic clarify/confirm → render question + per-option keyboard
    kind = payload.get("kind", "security")
    if kind in ("semantic_clarify", "semantic_confirm"):
        items = payload.get("items") or []
        question = ((items[0].get("question") if items else "")
                    or payload.get("message", "")) or "Needs clarification"
        options = (items[0].get("options") if items else []) or []
        text = f"❓ {question}\n\nChoose an option below."
        from kazma_gateway.adapters.markup import semantic_markup

        plat = (platform or "telegram").lower()
        markup = semantic_markup(plat, request_id, question, options)
        return {"text": text, "markup": markup, "platform": plat}
    # A single follow card holds its whole list at today's cap, so this stays
    # True for it; only the batch card above clips one (_payload_follow_clipped).
    chat_approve = not _follow_card_clipped(str(tool or ""), args_str) and not _forget_refused
    text = _single_tool_card_text(
        tool, args_str, proposal_lines, request_id, _public, always=not _labels["task"],
        notes=_note_lines, approve=chat_approve, why=_forget_refused,
    )
    from kazma_gateway.adapters.markup import approval_markup

    plat = (platform or "telegram").lower()
    labels = dict(_labels)
    if not chat_approve:
        labels["approve"] = False
        labels["task"] = False
    markup = approval_markup(plat, request_id, details=text, **labels)
    return {"text": text, "markup": markup, "platform": plat}


_SAID_BEFORE = "_kazma_said_before_resume"


def _turn_assistant_texts(messages: list[Any]) -> list[str]:
    """The assistant texts of the running turn: after its last user message."""
    start = 0
    for i, m in enumerate(messages):
        if isinstance(m, dict) and m.get("role") == "user":
            start = i + 1
    return [str(m["content"]) for m in messages[start:]
            if isinstance(m, dict) and m.get("role") == "assistant" and m.get("content")]


def _new_assistant_text(messages: list[Any], said_before: list[str]) -> str:
    """The newest text of the running turn that it had not said before."""
    earlier = list(said_before)
    for text in reversed(_turn_assistant_texts(messages)):
        if text in earlier:
            earlier.remove(text)
            continue
        return text
    return ""


async def _run_resume(
    graph: Any, resume_cmd: Any, resume_config: dict[str, Any], thread_id: str,
) -> tuple[Any, dict[str, Any] | None]:
    """Resume a paused turn and settle its gates; the caller holds the lock.

    Returns the turn's state and the interrupt it paused on next, if any.
    """
    from kazma_ui.turn_runtime import invoke_turn as _invoke_hitl

    # What the turn had already said before this resume, so the delivery
    # sends only what the resume added (``_new_assistant_text``).
    # The checkpoint the resume reads anyway: one that cannot be read fails
    # the resume as it would have.
    before = await graph.aget_state(resume_config)
    said_before = _turn_assistant_texts((getattr(before, "values", None) or {}).get("messages") or [])
    result_state = await _invoke_hitl(
        graph,
        resume_cmd,
        resume_config,
        thread_id=thread_id,
    )
    if isinstance(result_state, dict):
        result_state = {**result_state, _SAID_BEFORE: said_before}

    # Re-surface a chained interrupt (a second danger tool paused in
    # the same resumed turn). Without this the user sees "Approved —
    # continuing." while the graph is actually still paused on
    # another tool, so the agent appears to "do nothing".
    chained = await _check_graph_interrupt(graph, resume_config)
    # Gate registry (P3): the resume reached a terminal or a new
    # pause — settle the claimed gate; register the chained one so
    # every surface shows the second question immediately.
    try:
        from kazma_ui.hitl_gate_bridge import (
            gate_pending_from_payload,
            settle_thread_gates,
        )

        await settle_thread_gates(thread_id)
        if isinstance(chained, dict):
            _chained_payload = dict(chained)
            _chained_payload["thread_id"] = thread_id
            await gate_pending_from_payload(_chained_payload)
    except Exception:
        logger.debug("[HITL] gate settle/chain skipped", exc_info=True)
    return result_state, chained


async def _deliver_resume(
    manager: Any,
    *,
    platform: str,
    target_id: str,
    ctx: dict[str, Any],
    thread_id: str,
    result_state: Any,
    chained: dict[str, Any] | None,
    fallback_text: str,
) -> None:
    """Send a resumed turn's answer, then the card it paused on next, to the chat."""
    from .graph import _prepare_outbound

    # What the resume added: the newest assistant text of THIS turn that the
    # turn had not said before it. Searching the whole history sent the last
    # turn's failure ("generate_pdf: ... must not be repeated") again after
    # every approval of the next turn whose step said nothing (live 2026-10-20).
    messages = result_state.get("messages", []) if isinstance(result_state, dict) else []
    said_before = result_state.get(_SAID_BEFORE, []) if isinstance(result_state, dict) else []
    assistant_text = _new_assistant_text(messages, said_before)

    # If there is assistant text, send it first
    if assistant_text:
        out_text, out_ctx = _prepare_outbound(platform, assistant_text, ctx)
        await manager.send(
            OutboundMessage(
                target_id=target_id,
                text=out_text,
                context_metadata=out_ctx,
            )
        )

    if chained is not None:
        # The card reads the HITL settings and the gate registry (AUD-111).
        prompt = await asyncio.to_thread(_build_approval_prompt, chained, thread_id, platform=platform)
        prompt_text, send_ctx = _prepare_outbound(platform, prompt["text"], ctx)
        from kazma_gateway.adapters.markup import attach_markup

        attach_markup(send_ctx, platform, prompt.get("markup"))
        await manager.send(
            OutboundMessage(
                target_id=target_id,
                text=prompt_text,
                context_metadata=send_ctx,
            )
        )
        return

    if not assistant_text:
        await manager.send(
            OutboundMessage(
                target_id=target_id,
                text=fallback_text,
                context_metadata=ctx,
            )
        )


#: The chat apps whose turns the gateway delivers.
CHAT_APP_PLATFORMS = frozenset({"telegram", "discord", "slack"})


async def _resume_into_chat(
    graph: Any, manager: Any, lock_getter: Any, *, resume_cmd: Any, resume_config: dict[str, Any],
    thread_id: str, platform: str, target_id: str, notice: str, notice_first: bool,
    fallback_text: str, failed_text: str, label: str,
) -> None:
    """Resume a chat app's turn under its thread lock and deliver what it adds
    (and the card it pauses on next), with *notice* said before or after the
    resume. One rule for the approval watchdog's resume and the continue
    after a restart: a failure is logged and the chat is told to ask again;
    a notice the platform did not take is a WARNING."""
    import contextlib

    async def tell(text: str) -> None:
        if not await manager.send(OutboundMessage(target_id=target_id, text=text, context_metadata={})):
            logger.warning("[%s] a notice did not reach %s (thread=%s)", label, platform, thread_id[:12])

    try:
        if notice_first:
            await tell(notice)
        lock = await lock_getter(thread_id) if lock_getter is not None else None
        async with (lock if lock is not None else contextlib.AsyncExitStack()):
            result_state, chained = await _run_resume(graph, resume_cmd, resume_config, thread_id)
        if not notice_first:
            await tell(notice)
        await _deliver_resume(
            manager, platform=platform, target_id=target_id, ctx={}, thread_id=thread_id,
            result_state=result_state, chained=chained, fallback_text=fallback_text,
        )
    except Exception:
        logger.exception("[%s] resuming thread=%s failed", label, thread_id[:12])
        with contextlib.suppress(Exception):
            await tell(failed_text)


def make_timeout_resumer(graph: Any, manager: Any, lock_getter: Any):
    """The watchdog's way to finish a chat app's expired approval.

    Live 2026-10-18 (Telegram): an approval expired, the watchdog resumed the
    turn into the web journal only, and the turn's next card (``send_file``)
    and its answer never reached the chat -- the next card expired unseen
    five minutes later. A chat app's thread is resumed here instead, under
    its thread lock, and the outcome is delivered to the chat the turn's
    routing names (its ``delivery_target``, recorded in the checkpoint: a
    paused card outlives the session store's five minutes).
    """

    async def resume_after_timeout(
        *,
        thread_id: str,
        resume_cmd: Any,
        resume_config: dict[str, Any],
        platform: str,
        target_id: str,
        tool: str,
        timeout_s: float,
    ) -> None:
        notice = (
            f"⏱ The approval for {tool or 'the tool'} expired after "
            f"{count_noun(max(1, round(timeout_s / 60)), 'minute')} with no answer, "
            "so it was not run."
        )
        await _resume_into_chat(
            graph, manager, lock_getter, resume_cmd=resume_cmd, resume_config=resume_config,
            thread_id=thread_id, platform=platform, target_id=target_id,
            notice=notice, notice_first=False, fallback_text="Nothing else was run.",
            failed_text=notice + " Continuing the task failed; send your request again.",
            label="HITL timeout",
        )

    return resume_after_timeout


def make_continue_resumer(graph: Any, manager: Any, lock_getter: Any):
    """Continue a chat app's turn a restart cut off (resilience plan C1):
    say so in the chat (in their language), resume it from its checkpoint
    under its thread lock, and deliver what it adds (and the card it pauses
    on next) the way an approval's resume does."""

    async def continue_after_restart(
        *, thread_id: str, resume_config: dict[str, Any], platform: str, target_id: str, user_text: str = "",
    ) -> None:
        from kazma_core.language_lock import in_their_language

        await _resume_into_chat(
            graph, manager, lock_getter, resume_cmd=None, resume_config=resume_config,
            thread_id=thread_id, platform=platform, target_id=target_id,
            notice=in_their_language(
                user_text,
                "↻ Kazma restarted while it worked on your request; it continues now.",
                "↻ أُعيد تشغيل Kazma أثناء عمله على طلبك؛ يتابع الآن.",
            ),
            notice_first=True, fallback_text="",
            failed_text=in_their_language(user_text, "Continuing it failed; send your request again.",
                                          "تعذّرت المتابعة؛ أرسل طلبك مرة أخرى."),
            label="turn_resume",
        )

    return continue_after_restart


def _approval_card_is_stale(msg: IncomingMessage, requested_gate: str, pending: dict[str, Any]) -> bool:
    """An interactive decision must identify the currently paused interrupt."""
    context = msg.context_metadata or {}
    interactive = bool(context.get("callback_query_id") or context.get("interaction"))
    live_gate = str(pending.get("interrupt_id") or "")
    return bool((requested_gate and requested_gate != live_gate) or (interactive and not requested_gate))


async def _remember_resume(thread_id: str, action: str, approved: bool) -> None:
    """The thread's last resume, so a late second callback stays quiet."""
    try:
        import time as _time

        from kazma_core.config_store import get_config_store

        await asyncio.to_thread(
            get_config_store().set,
            f"hitl.last_resume.{thread_id}",
            {
                "at": _time.time(),
                "action": action,
                "approved": approved,
            },
            category="safety",
        )
    except Exception:
        pass


async def _drive_decision(graph: Any, resume_cmd: Any, resume_config: dict[str, Any], thread_id: str,
                          gate: str, *, since: float, whose: Any) -> tuple[Any, dict[str, Any] | None] | None:
    """Carry out a chat app's recorded decision (``_run_resume``), as the
    card's asker (S3-04, as S2-05 on the web), only while its chat is there.

    The drive asks ``chat_runs_end.begin_drive`` and registers this task as
    the thread's running turn in the same step, so a chat that goes away
    either took the gate first -- nothing runs, the card is stamped settled,
    and None is returned -- or finds this drive and cancels it (its call is
    recorded as possibly run). Before, the turn was registered only inside
    ``invoke_turn``, after the checkpoint read and two hops off the loop: a
    delete in between found nothing to cancel and the approved call ran on the
    deleted chat (review of e916a8f96, M1). The caller holds the thread's
    lock, so the drive runs in this task (a task of its own would wait on
    that lock when the turn's budget writes its end)."""
    from kazma_ui.active_turns import register_turn, unregister_turn
    from kazma_ui.chat_runs_end import begin_drive, real_gate_id, refused_drive
    from kazma_ui.hitl_answerers import as_the_asker

    drive_gate = await asyncio.to_thread(real_gate_id, gate)
    task = asyncio.current_task()
    if not begin_drive(thread_id, drive_gate, since=since):
        await asyncio.to_thread(refused_drive, thread_id, drive_gate)
        return None
    register_turn(thread_id, task)
    try:
        with as_the_asker(whose):
            return await _run_resume(graph, resume_cmd, resume_config, thread_id)
    except asyncio.CancelledError:
        logger.warning("[HITL] thread=%s: the drive of its decision was cancelled (its chat went away, or "
                       "Kazma stops)", thread_id)
        raise
    finally:
        unregister_turn(thread_id, task)


async def _say_chat_gone(manager: Any, msg: Any, ctx: Any, thread_id: str, approved: bool) -> bool:
    """A decision whose chat went away before it was carried out
    (``chat_runs_end.begin_drive`` refused): nothing runs, and the chat app
    is told so. True (the callback was handled)."""
    logger.warning("[HITL] thread=%s: its chat went away before the %s was carried out; nothing runs",
                   thread_id, "approval" if approved else "denial")
    await manager.send(OutboundMessage(
        target_id=_build_target_id(msg.platform, ctx),
        text=("This chat went away before the approval was carried out; nothing was run."
              if approved else "This chat went away; nothing was run."),
        context_metadata=ctx,
    ))
    return True


async def _not_recorded(recording: Any) -> tuple[str | None, str]:
    """Await *recording* (``record_gate_decision(...)``): ``(text, "")`` --
    the text to send instead when nothing was recorded: not this person's
    card (Spaces S2-05: it waits for whoever it asks), or decision storage
    unavailable (the graph stays paused) -- or ``(None, gate)`` with the gate
    the decision was recorded under, when it was."""
    from kazma_ui.hitl_decision import GateNotYours

    try:
        gate = await recording
    except GateNotYours:
        return "This approval is not yours to answer; it waits for the person it asks.", ""
    except Exception:
        logger.warning("[HITL] decision storage unavailable; graph remains paused", exc_info=True)
        return "Approval remains paused: decision storage is unavailable. Retry after storage recovers.", ""
    return None, str(gate or "")


#: What a press on someone else's card is told (S3-04).
_NOT_YOURS_TEXT = "This approval is not yours to answer; it waits for the person it asks."


def _not_yours_text(card: dict[str, Any], refusal: str) -> str:
    """What another person's press is told: whose answer the card waits for
    (the names the card carries), or that it cannot be read now. No I/O."""
    from kazma_core.spaces.approvals import IDENTITY_UNAVAILABLE

    if refusal == IDENTITY_UNAVAILABLE:
        return "Approval remains paused: who answers it cannot be read right now. Try again in a moment."
    names = [str(n) for n in card.get("answered_by_names") or () if n]
    if names:
        return f"This approval is not yours to answer; it waits for {', '.join(names)}."
    return _NOT_YOURS_TEXT


def _asker_route(state: Any) -> tuple[str, str] | None:
    """(platform, target id) of the chat the turn belongs to, from its own
    routing block (``_gateway``), when that is a chat app's. No I/O."""
    routing = (state.get("_gateway") if isinstance(state, dict) else None) or {}
    platform = str(routing.get("platform") or "").strip().lower()
    target = str(routing.get("delivery_target") or "").strip()
    if platform not in CHAT_APP_PLATFORMS | {"whatsapp"}:
        return None
    if not target.startswith(f"{platform}:") or target.endswith(":unknown"):
        return None
    return platform, target


async def _decision_authorized(msg: IncomingMessage, target_thread: str, *,
                               enforced: bool) -> tuple[bool, str]:
    """(may decide, actor) for a ``/hitl`` decision. Before Spaces: a
    gateway admin who owns the thread. Once Spaces is enforced: a sender the
    handler bound to their linked account; the card's own rule is asked on
    the live card (S3-04)."""
    from kazma_core.sessions.directory import ThreadOwnerUnavailable, thread_owner
    from kazma_core.spaces.scope import current_scope

    from kazma_gateway.allowlists import is_gateway_admin

    current_sender = (msg.sender_id or "").strip()
    platform = (msg.platform or "").strip().lower()
    actor = current_sender if ":" in current_sender or not current_sender else f"{platform}:{current_sender}"
    same_platform = bool(current_sender and platform and actor.split(":", 1)[0] == platform)
    if enforced:
        bound = current_scope()
        return bool(bound is not None and bound.asker and same_platform), actor
    try:
        if same_platform and await asyncio.to_thread(is_gateway_admin, actor, platform):
            owner = await asyncio.to_thread(thread_owner, target_thread, strict=True)
            owner = owner if ":" in owner or not owner else f"{platform}:{owner}"
            return bool(owner and owner == actor), actor
    except (ThreadOwnerUnavailable, OSError, ValueError, TypeError):
        logger.warning("[HITL] authorization unavailable; refusing decision", exc_info=True)
    return False, actor


async def _resume_destination(manager: Any, msg: IncomingMessage, ctx: dict[str, Any],
                              result_state: Any, *, whose: Any = None, thread: str = "",
                              answered_elsewhere: bool,
                              approved: bool) -> tuple[str, str, dict[str, Any]] | None:
    """Where a resumed turn's answer and next card go: the chat that pressed,
    unless the card was answered from another chat (an approver's, the
    asker's other chat) -- then the chat that asked, never the one that
    pressed, which is told so (S3-04).

    Once Spaces is enforced and the presser is not the card's asker (an
    approver, the admin answering an N21 card): the asker's own chat-app
    route when the turn has one and it is the asker's
    (``chat_apps.chat_is_the_askers``), else nowhere -- a web or voice turn
    keeps its answer there -- and the presser is told only that it was
    answered (the stage 3 review, M2: Dana's web turn answered by Rami from
    his DM sent her answer to Rami's Telegram). None: deliver nothing."""
    here = _build_target_id(msg.platform, ctx)
    other = await _answered_for_someone_else(manager, msg, ctx, result_state, whose, here,
                                             thread=thread, approved=approved)
    if other is not False:
        return other
    route = _asker_route(result_state) if answered_elsewhere else None
    if route is None or route[1] == here:
        return msg.platform, here, ctx
    if not await manager.send(OutboundMessage(
            target_id=here,
            text=("✅ Approved" if approved else "🚫 Denied") + " -- the rest goes to the chat that asked.",
            context_metadata=ctx)):
        logger.warning("[HITL] the answer's receipt did not reach %s", msg.platform)
    return route[0], route[1], {}


async def _answered_for_someone_else(manager: Any, msg: IncomingMessage, ctx: dict[str, Any],
                                     result_state: Any, whose: Any, here: str, *,
                                     thread: str, approved: bool) -> Any:
    """The destination when the presser answered someone else's card once
    Spaces is enforced (:func:`_resume_destination`), or False when they did
    not. Never the presser's chat."""
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    asker = str(getattr(whose, "asker", "") or "")
    bound = current_scope()
    if not spaces_enforced() or not asker or bound is None or bound.asker == asker:
        return False
    route = _asker_route(result_state)
    deliver = None
    if route is not None:
        from kazma_core.spaces.chat_apps import chat_is_the_askers
        from kazma_core.spaces.identity import IdentityUnavailable

        try:
            if await asyncio.to_thread(chat_is_the_askers, whose.space_id, asker, route[0], route[1],
                                       thread):
                deliver = (route[0], route[1], {} if route[1] != here else ctx)
        except IdentityUnavailable:
            logger.warning("[HITL] whose chat the answer goes to cannot be read; it goes nowhere")
    if deliver is not None and deliver[1] == here:
        return deliver
    if not await manager.send(OutboundMessage(
            target_id=here,
            text=("✅ Approved" if approved else "🚫 Denied") + " -- answered. "
            + ("The rest goes to the chat that asked." if deliver is not None
               else "The rest stays with the person who asked, not here."),
            context_metadata=ctx)):
        logger.warning("[HITL] the answer's receipt did not reach %s", msg.platform)
    return deliver


def _named_thread(text: str, thread_id: str) -> str:
    """The thread a ``/hitl`` decision names (its third word, or the
    chat's own), without its gate. Pure."""
    parts = (text or "").strip().split()
    named = parts[2] if len(parts) >= 3 else thread_id
    return named.partition("~")[0]


def _card_space_for_presser(thread: str) -> str:
    """The space *thread*'s card lives in, when it is not the space bound now
    and the presser is a member of it; "" otherwise. Blocking (the thread
    record, the identity store)."""
    from kazma_core.spaces import identity, threads
    from kazma_core.spaces.scope import current_scope

    bound = current_scope()
    if bound is None or not bound.asker or not thread:
        return ""
    home = threads.thread_home(thread)
    if not home or home == bound.space_id:
        return ""
    try:
        return home if identity.is_member(bound.asker, home) else ""
    except identity.IdentityUnavailable:
        return ""


async def _handle_hitl_resume(
    msg: IncomingMessage,
    graph: Any,
    config: dict[str, Any],
    thread_id: str,
    store: SessionStore,
    manager: Any,
    lock_getter: Any = None,
) -> bool:
    """Process a ``hitl approve|deny <thread_id>`` message in the space its
    card lives in (the stage 3 review, L7): a ``/space`` switch moves the
    chat, never the card it left waiting, so a press names a thread of the
    space the card was asked in. When the presser is a member of that space
    the decision is taken there, as them; whose card it is is still asked
    on the live card (S3-04). Not a member: the space bound now, which reads
    no such thread (the card is stale to them)."""
    from kazma_core.spaces.scope import bind_scope, current_scope, spaces_enforced

    if spaces_enforced() and current_scope() is not None:
        home = await asyncio.to_thread(_card_space_for_presser, _named_thread(msg.text, thread_id))
        if home:
            with bind_scope(home, current_scope().asker):
                return await _handle_hitl_resume_here(
                    msg, graph, config, thread_id, store, manager, lock_getter)
    return await _handle_hitl_resume_here(msg, graph, config, thread_id, store, manager, lock_getter)


async def _chat_approval_stopped(
    msg: IncomingMessage,
    manager: Any,
    ctx: dict[str, Any],
    target_thread: str,
    pending: Any,
    *,
    approved: bool,
    is_task_grant: bool,
) -> bool:
    """True when this chat press must not approve. Deny still answers the card.

    A follow list cut at the card budget cannot be approved from chat: the
    web UI shows the whole list. An always-ask tool (X writes) takes a
    one-time approval only: "Approve for task" approved THIS call while
    reading as "allow the task, it will still ask me" -- the web route's
    "Allow tool" published a post that way on 2026-10-16. Both are refused
    before anything is recorded; a one-time card stays answerable with
    Approve or Deny. A forget by text whose chosen forms the chat card could
    not all list is refused too: a form it forgets is never approved unseen.
    """
    refusal = _forget_card_refusal(pending) if approved and isinstance(pending, dict) else ""
    if refusal:
        logger.warning("[HITL] a forget by text with too many forms to show refused from chat thread=%s",
                       target_thread)
        await manager.send(OutboundMessage(
            target_id=_build_target_id(msg.platform, ctx), text=refusal,
            context_metadata=ctx))
        return True
    if approved and isinstance(pending, dict) and _payload_follow_clipped(pending):
        logger.warning(
            "[HITL] clipped follow list refused from chat thread=%s",
            target_thread,
        )
        await manager.send(OutboundMessage(
            target_id=_build_target_id(msg.platform, ctx),
            text=(
                "Nothing was approved: the login list is cut. "
                "Open the web UI to approve it."
            ),
            context_metadata=ctx,
        ))
        return True
    if is_task_grant and isinstance(pending, dict):
        from kazma_core.safety.hitl_grants import one_time_only

        always = one_time_only(
            list(pending.get("tools") or []), str(pending.get("tool") or "")
        )
        if always:
            logger.warning(
                "[HITL] task approval refused for one-time tool(s) %s thread=%s",
                ",".join(always), target_thread,
            )
            await manager.send(OutboundMessage(
                target_id=_build_target_id(msg.platform, ctx),
                text=(
                    "Nothing was approved: "
                    + ", ".join(always)
                    + " takes a one-time approval only. Use the card's "
                    "Post now / Approve or Deny."
                ),
                context_metadata=ctx,
            ))
            return True
    return False


async def _handle_hitl_resume_here(
    msg: IncomingMessage,
    graph: Any,
    config: dict[str, Any],
    thread_id: str,
    store: SessionStore,
    manager: Any,
    lock_getter: Any = None,
) -> bool:
    """Process a ``hitl approve|deny <thread_id>`` message.

    The leading ``/`` is optional — platforms that block slash-commands
    (Slack) use the bare ``hitl`` prefix.

    Resumes the paused graph with ``Command(resume=...)`` and sends the
    resulting assistant reply back to the platform.

    ``lock_getter`` is the handler's per-thread lock factory. The resume
    MUST serialize against regular turns on the same thread: a concurrent
    ``graph.ainvoke()`` would interleave checkpoint writes and corrupt the
    message history.

    Stale cards: on langgraph >= 1.x, a new user message on a paused thread
    silently discards the pending interrupt, and a later ``Command(resume=)``
    is a silent no-op that replays old state. We therefore verify a pending
    ``hitl_approval`` interrupt actually exists before resuming, and tell
    the user when their card has expired instead of pretending to approve.

    Returns True if the message was handled (always, for hitl commands).
    """
    parts = msg.text.strip().split()
    # Expected: [hitl|/hitl] <action> <thread_id>
    if len(parts) < 2:
        return False

    cmd = parts[0].lower().lstrip("/")
    if cmd != "hitl":
        return False

    action = parts[1].lower()
    approved = action in ("approve", "yes", "y", "allow", "approve_task")
    is_task_grant = action == "approve_task"
    # Phase 3: semantic option — /hitl opt <thread> <option_id>
    semantic_option = None
    if action == "opt" and len(parts) >= 4:
        semantic_option = parts[3]
        target_thread = parts[2]
    else:
        # The target thread_id defaults to the current sender's thread but can
        # be overridden by the third argument (for cross-thread approvals).
        target_thread = parts[2] if len(parts) >= 3 else thread_id
    target_thread, _separator, requested_gate = target_thread.partition("~")
    resume_config = {"configurable": {"thread_id": target_thread, "checkpoint_ns": ""}}

    # Delivery MUST come from the inbound message. SessionStore TTL is 5 min
    # (AGENTS.md §16 / sessions.ttl) — a paused HITL card outlives that row.
    ctx = dict(msg.context_metadata or {})
    stored = await store.get(thread_id)
    if stored:
        for _k, _v in stored.items():
            ctx.setdefault(_k, _v)

    # Buttons and text decisions require the same policy. Before Spaces: a
    # gateway admin who owns the thread (ownership from the durable
    # directory, not a delivery cache that expires or changes on /session
    # take-over). Once Spaces is enforced (S3-04): the card's own rule
    # (``hitl_answerers.refusal_for_card``), asked on the live card below --
    # the sender is the linked account the handler bound, and only the
    # card's asker (or the people the rule names) answers it, in a group too.
    # Never infer identity from the command.
    from kazma_core.spaces.scope import spaces_enforced

    enforced = spaces_enforced()
    platform = (msg.platform or "").strip().lower()
    authorized, actor = await _decision_authorized(msg, target_thread, enforced=enforced)
    if not authorized and enforced:
        logger.warning("[HITL] a decision from a sender with no account was refused for thread=%s",
                       target_thread)
        await manager.send(OutboundMessage(
            target_id=_build_target_id(msg.platform, ctx),
            text=_NOT_YOURS_TEXT,
            context_metadata=ctx,
        ))
        return True
    if not authorized:
        logger.warning("[HITL] unauthorized decision refused for thread=%s", target_thread)
        await manager.send(OutboundMessage(
            target_id=_build_target_id(msg.platform, ctx),
            text="⚠️ Not authorized: a gateway admin who owns this thread must decide this task. Thread ownership must be verifiable.",
            context_metadata=ctx,
        ))
        return True

    try:
        import contextlib


        lock = await lock_getter(target_thread) if lock_getter is not None else None
        async with (lock if lock is not None else contextlib.AsyncExitStack()):
            # ── Stale-card guard ────────────────────────────────────
            # Verify the graph is actually paused on a hitl_approval
            # interrupt. If not (a newer message superseded the card, or
            # it was already resolved), Command(resume=...) would be a
            # silent no-op replaying old state — the "approve did nothing"
            # bug. Fail loudly instead.
            pending = await _check_graph_interrupt(graph, resume_config)
            if pending is None:
                # Stale/duplicate callback after a successful resume is common
                # (double-tap, Telegram retries). Prefer a calm message — and
                # suppress spam within a short debounce window.
                soft = await _stale_approval_message(
                    graph, resume_config, target_thread, action=action, approved=approved,
                    requested_gate=requested_gate,
                )
                logger.info(
                    "[HITL] Stale approval ignored: thread=%s action=%s "
                    "(no pending interrupt) soft=%s",
                    target_thread,
                    action,
                    soft is not None,
                )
                if soft:
                    await manager.send(
                        OutboundMessage(
                            target_id=_build_target_id(msg.platform, ctx),
                            text=soft,
                            context_metadata=ctx,
                        )
                    )
                return True

            if _approval_card_is_stale(msg, requested_gate, pending):
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text="This approval card is stale. Use the current card or a new /hitl command for the pending request.",
                    context_metadata=ctx,
                ))
                return True

            # Whose card it is (S3-04): asked on the LIVE interrupt, before
            # anything is recorded or resumed. Another person's press -- a
            # member of a group's space who is not the asker -- changes
            # nothing and is told so.
            whose = None
            if enforced:
                from kazma_ui.hitl_answerers import refusal_for_card

                _live = pending if isinstance(pending, dict) else {}
                refused_by_rule, whose = await asyncio.to_thread(
                    refusal_for_card, target_thread, str(_live.get("interrupt_id") or ""), _live)
                if refused_by_rule:
                    logger.warning("[HITL] %s's press on thread=%s refused: %s", platform,
                                   target_thread[:12], refused_by_rule)
                    await manager.send(OutboundMessage(
                        target_id=_build_target_id(msg.platform, ctx),
                        text=_not_yours_text(_live, refused_by_rule),
                        context_metadata=ctx,
                    ))
                    return True

            if await _chat_approval_stopped(
                msg, manager, ctx, target_thread, pending,
                approved=approved, is_task_grant=is_task_grant,
            ):
                return True

            logger.info(
                "[HITL] Resume: thread=%s approved=%s action=%s",
                target_thread, approved, action,
            )
            # Record the decision the way every surface does: registry CAS,
            # the transcript part a browser on this thread paints, and the
            # journal frame that tells open tabs it was decided here.
            from kazma_ui.chat_runs_end import drive_clock
            from kazma_ui.hitl_decision import record_gate_decision

            _pending = pending if isinstance(pending, dict) else {}
            decided_at = drive_clock()
            refused, recorded_gate = await _not_recorded(record_gate_decision(
                target_thread,
                decision="approved" if approved else "denied",
                actor=actor,
                tool=str(_pending.get("tool") or ""),
                payload=_pending,
                interrupt_id=str(_pending.get("interrupt_id") or ""),
                require_durable=True,
            ))
            if refused:
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=refused,
                    context_metadata=ctx,
                ))
                return True
            # Mark successful resume so a late second callback stays quiet.
            await _remember_resume(target_thread, action, approved)

            # ── Task grant: auto-approve all danger tools until next message ──
            # When the user clicks "Approve for task", grant ALL danger tools
            # for this thread so subsequent turns skip the approval card
            # entirely. The grant auto-clears on the next user message (not
            # a callback) or after the TTL (default 10 min).
            if is_task_grant and approved:
                try:
                    from kazma_core.safety.task_grants import grant_task

                    # IncomingMessage has no user_id attribute — the `or
                    # msg.user_id` would AttributeError if sender_id was ever
                    # empty (caught by the surrounding try, silently dropping
                    # the actor from the grant audit) (audit finding).
                    actor = msg.sender_id or "unknown"
                    # A settings write and the identity store (N4's grant
                    # rule): off the loop. The grant is the card's asker's
                    # (S3-04), whoever pressed: an approver's answer grants
                    # the person whose turn it is, never the approver.
                    await asyncio.to_thread(
                        grant_task, target_thread, actor=actor,
                        person=(whose.asker or None) if whose is not None else None)
                    logger.info(
                        "[HITL] Task grant activated for thread=%s actor=%s",
                        target_thread, actor,
                    )
                    # The card's own calls run under it: they were asked.
                    from kazma_core.safety.unasked import card_answered

                    _card = pending if isinstance(pending, dict) else {}
                    card_answered(
                        target_thread, list(_card.get("tools") or []), str(_card.get("tool") or ""),
                    )
                except Exception as exc:
                    logger.warning("[HITL] Task grant failed: %s — continuing with single approve", exc)

            # Phase 3/§4.3: semantic interrupts need {tcid: option_id}; security
            # needs {approved: bool}. Routed through the single chokepoint
            # (build_resume_command) so transports cannot drift again.
            from kazma_core.safety.commitment.resume import build_resume_command

            # Keyed by the interrupt this card names (TT-02): the decision
            # answers that interrupt and no other. ``pending`` is never None
            # here (checked above), so there is no gate-less fallback: a
            # resume that names no interrupt is not an answer to the card.
            from kazma_core.safety.card_notes import forget_shown

            _resume_cmd = build_resume_command(
                pending,
                approved=approved,
                semantic_option=semantic_option,
                scope="task" if is_task_grant else "once",
                reason=action,
                interrupt_id=str((pending or {}).get("interrupt_id") or ""),
                # The card this chat app showed lists every form, or it was
                # refused above (_forget_card_refusal).
                shown_forget=forget_shown(pending, str((pending or {}).get("card_lang") or "")),
            )
            if _resume_cmd is None:
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text="This approval card is stale. Use the current card or a new /hitl command for the pending request.",
                    context_metadata=ctx,
                ))
                return True
            # Carried out only while its chat is there, as its asker
            # (_drive_decision): a chat that went away since took its gate.
            outcome = await _drive_decision(graph, _resume_cmd, resume_config, target_thread,
                                            recorded_gate, since=decided_at, whose=whose)
            if outcome is None:
                return await _say_chat_gone(manager, msg, ctx, target_thread, approved)
            result_state, chained = outcome

        destination = await _resume_destination(
            manager, msg, ctx, result_state, whose=whose, thread=target_thread, answered_elsewhere=(
                whose is not None and target_thread != thread_id), approved=approved)
        if destination is not None:
            deliver_platform, deliver_target, deliver_ctx = destination
            await _deliver_resume(
                manager,
                platform=deliver_platform,
                target_id=deliver_target,
                ctx=deliver_ctx,
                thread_id=target_thread,
                result_state=result_state,
                chained=chained,
                fallback_text="✅ Approved — continuing." if approved else "🚫 Denied.",
            )
    except Exception:
        logger.exception("[HITL] Resume failed for thread=%s", target_thread)
        await manager.send(
            OutboundMessage(
                target_id=_build_target_id(msg.platform, ctx),
                text="⚠️ HITL resume failed — no paused task found for that session.",
                context_metadata=ctx,
            )
        )

    return True
