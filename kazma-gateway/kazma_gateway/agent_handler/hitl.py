"""HITL submodule — graph interrupt detection and approval resume handlers."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Callable
from typing import Any

from kazma_core.english_count import count_noun
from kazma_core.security.approval_args import deny_only_when_cut

from kazma_gateway.approval_words import BOTH, LANGS, button_labels, count, lang_of, say, say_key, word
from kazma_gateway.gateway import IncomingMessage, OutboundMessage, SessionStore

from .store import _build_target_id

logger = logging.getLogger(__name__)

__all__: list[str] = []


def _minutes_ago(at: float | None) -> Callable[[str], str]:
    """When *at* was, worded per language (``approval_words``)."""
    import time

    if not at:
        return lambda lang: word("gateway.hitl.earlier", lang)
    minutes = max(0, int((time.time() - float(at)) // 60))
    if minutes < 1:
        return lambda lang: word("gateway.hitl.just_now", lang)
    return count("gateway.hitl.minutes_ago", minutes)


def _tool_named(tool: Any, unnamed: str = "gateway.hitl.the_tool") -> Any:
    """A card's tool as its words name it: the name, or the catalog's word
    for a tool with none (*unnamed*: "the tool", "unknown tool")."""
    return str(tool) if tool else (lambda lang: word(unnamed, lang))


#: The states a card that is no longer active can be in, each worded
#: (``gateway.hitl.state.<state>``): never the state's name in a sentence.
_CLOSED_STATES = ("settled", "timeout", "superseded", "error")


def _closed_because(state: str) -> Any:
    """Why a card is no longer active, per language."""
    key = f"gateway.hitl.state.{state}" if state in _CLOSED_STATES else "gateway.hitl.state.other"
    return lambda lang: word(key, lang)


async def _tapped_gate(requested_gate: str) -> Any:
    """The registry's row for the card that was tapped, or None."""
    if not requested_gate:
        return None
    try:
        from kazma_core.safety.hitl_gates import gate_for_async, gate_registry_enabled

        if not gate_registry_enabled():
            return None
        return await gate_for_async(requested_gate)
    except (sqlite3.Error, OSError, ValueError):
        logger.debug("[HITL] gate lookup for a stale card failed", exc_info=True)
        return None


def _decided_card_message(gate: Any, lang: str) -> str | None:
    """What the registry recorded for the card that was tapped (*gate*, its
    row), in *lang*, or None.

    Live 2026-10-18: a card that had expired unanswered (the watchdog's
    timeout, recorded ``deny`` by ``watchdog:timeout``) was tapped twelve
    minutes later and answered "Already handled -- this approval was applied
    earlier": the old message judged by the turn having finished, never by
    the card's own decision. No I/O.
    """
    if gate is None or gate.is_live:
        return None
    from kazma_core.safety.hitl_gates import ended_fate, expired_unanswered

    tool = _tool_named(gate.tool)
    when = _minutes_ago(gate.settled_at or gate.claimed_at)
    fate = ended_fate(gate.state, gate.decision, gate.actor, gate.ended_reason)
    if fate:
        # Its chat went away (chat_runs_end): what became of the call, per
        # decision -- an approval whose call never ran is never "applied".
        # The fate's words are the gate row's own (runs.text.gate_fate_word):
        # a call that may have run is named, with how to check it.
        from kazma_core.agent.unknown_outcome import step_target
        from kazma_core.runs.text import gate_fate_word

        target = step_target(gate.tool, getattr(gate, "args_json", "") or "{}")
        return say_key("gateway.hitl.late_chat_gone", lang, when=when,
                       fate=lambda each: gate_fate_word(fate, each, gate.tool, target))
    if expired_unanswered(gate.actor):
        return say_key("gateway.hitl.late_expired", lang, when=when, tool=tool)
    decision = (gate.decision or "").lower()
    if decision.startswith("approve") or decision in ("yolo", "tool"):
        return None  # the approve path below says it, with its debounce
    if decision.startswith("deny"):
        return say_key("gateway.hitl.late_denied", lang, when=when, tool=tool)
    if gate.state in ("superseded", "error") or decision:
        return say_key("gateway.hitl.late_inactive", lang, state=_closed_because(gate.state), tool=tool)
    return None


def _asker_language(messages: Any) -> str:
    """The language of the turn's last message from its person (``"ar"``,
    ``"en"``, or both when it does not say), for a press with no card to
    read it from. No I/O."""
    from kazma_core.safety.card_notes import card_language

    for m in reversed(list(messages or ())):
        if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), str):
            return card_language(m["content"])
    return BOTH


def _pressed_by_another(card: Any, whose: Any = None) -> bool:
    """Whether the person pressing is not the card's asker: Spaces is
    enforced and the account bound now (the presser, ``_decision_authorized``)
    is not whose card it is (*whose*, else the card's own ``asker``). Before
    Spaces the owner answers their own cards. No I/O."""
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    bound = current_scope()
    if not spaces_enforced() or bound is None or not bound.asker:
        return False
    asker = str(getattr(whose, "asker", "") or (card.get("asker") if isinstance(card, dict) else "") or "")
    return asker != bound.asker


async def _presser_language(card: Any, whose: Any = None) -> str:
    """The language a press is answered in: the card's when the presser is
    its asker; otherwise the language the presser chose for their account
    (``spaces.account_language``, kept since 5 Dec), both when they chose
    none or it cannot be read. An approver in a shared space was answered in
    the asker's language (the review of 699e2edc6, M1). What reaches the
    asker's chat stays in the card's."""
    if not _pressed_by_another(card, whose):
        return lang_of(card)
    from kazma_core.spaces.account_language import language_of
    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_core.spaces.scope import current_scope

    bound = current_scope()
    try:
        chosen = await asyncio.to_thread(language_of, bound.asker if bound is not None else "")
    except IdentityUnavailable:
        logger.warning("[HITL] a presser's language could not be read; answered in both")
        return BOTH
    return chosen if chosen in LANGS else BOTH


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

    In the presser's language (:func:`_presser_language`: the card's, its
    gate row's ``card_lang``, when they asked it), else the language of the
    turn's last message, else both.
    """
    import time

    gate = await _tapped_gate(requested_gate)
    payload = getattr(gate, "payload", None)
    card = payload() if callable(payload) else {}
    card = {**card, "asker": str(getattr(gate, "asker", "") or card.get("asker") or "")}
    lang = await _presser_language(card)
    decided = _decided_card_message(gate, lang)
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
        if lang == BOTH and not _pressed_by_another(card):
            lang = _asker_language(msgs)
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
            return say_key("gateway.hitl.already_handled", lang)
        if not next_nodes and not approved:
            return say_key("gateway.hitl.no_pending", lang)
    except Exception:
        logger.debug("[HITL] stale-message state probe failed", exc_info=True)

    return say_key("gateway.hitl.card_inactive", lang)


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
    "x_schedule_repost",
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


def _describe_noop(old: str, new: str, lang: str = "en") -> str | None:
    """Explain a hunk whose two sides look identical on screen, else None.

    A card showed ``- الصدق المدمج: …`` above ``+ الصدق المدمج: …``,
    character-for-character identical to the eye (2026-09-17). Something
    invisible differed -- bidi marks, a zero-width joiner, NBSP, CRLF, or
    NFC/NFD normalisation -- and the operator was asked to approve a change
    they had no way to see. Name the difference, or say there is none, in
    *lang* (``approval_words``).
    """
    o, n = str(old or ""), str(new or "")
    if o == n:
        return say_key("gateway.hitl.noop_identical", lang)
    import unicodedata

    if unicodedata.normalize("NFC", o) == unicodedata.normalize("NFC", n):
        return say_key("gateway.hitl.noop_nfc", lang)
    if o.replace("\r\n", "\n") == n.replace("\r\n", "\n"):
        return say_key("gateway.hitl.noop_crlf", lang)
    # Invisible formatting characters: bidi controls, zero-width marks,
    # and the non-breaking spaces that Arabic and French text collect.
    if o.translate(_INVISIBLE) == n.translate(_INVISIBLE):
        return say_key("gateway.hitl.noop_invisible", lang)
    if o.strip() == n.strip():
        return say_key("gateway.hitl.noop_whitespace", lang)
    return None


def _format_patch_preview(tool: str, args: Any, lang: str = "en") -> str | None:
    """Human diff for apply-patch tools, its words in *lang*. None → fall back to JSON."""
    if tool not in _PATCH_TOOLS or not isinstance(args, dict):
        return None
    patches = args.get("patches")
    if tool == "file_apply_patch":
        patches = [args]
    if not isinstance(patches, list) or not patches:
        return None
    out: list[str] = [say(lang, count("gateway.hitl.patch_files", len(patches)))]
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
            note = _describe_noop(old, new, lang=lang)
            if note:
                # Say it BEFORE the hunk. Printed after, it reads as a caption
                # on a diff the operator has already tried and failed to read.
                out.extend(f"  ⚠️ {line}" for line in note.splitlines())
            out.extend(_hunk_lines(old, new))
    return "\n".join(out)


def _format_content_preview(tool: str, args: Any, lang: str = "en") -> str | None:
    """Lead with the decision, then a readable excerpt, its words in *lang*.
    None → fall back.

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
    lines.append(say_key("gateway.hitl.content_size", lang, field=field,
                         chars=count("gateway.hitl.characters", len(body)),
                         lines=count("gateway.hitl.lines", len(all_lines))))

    # Any other arg is small and decision-relevant (encoding, mode) — keep it.
    for k, v in args.items():
        if k in fields or k == "path":
            continue
        lines.append(f"{k}: {v!r}")

    shown = all_lines[:_CONTENT_PREVIEW_LINES]
    lines.append("")
    lines.append(say_key("gateway.hitl.content_first", lang, shown=len(shown),
                         lines=count("gateway.hitl.lines", len(all_lines))))
    for ln in shown:
        lines.append(
            ln if len(ln) <= _CONTENT_LINE_CHARS
            else ln[:_CONTENT_LINE_CHARS] + " …"
        )
    remaining = len(all_lines) - len(shown)
    if remaining > 0:
        lines.append(say(lang, count("gateway.hitl.content_more", remaining)))
    return "\n".join(lines)


def _is_follow_tool(tool: str) -> bool:
    from kazma_core.safety.github_follow import FOLLOW_TOOLS

    return str(tool or "") in FOLLOW_TOOLS


#: What a card cut at its budget ends with: the clipped text is followed by
#: this marker and the warning (:func:`_clip_to_budget`). A zero-width mark
#: never typed into an argument, so a cut is told from the text in any
#: language (:func:`_follow_card_clipped`) -- the English warning was the
#: marker, and an Arabic card's cut would have read as whole.
_CLIP_MARK = chr(0x2060)  # WORD JOINER


def _clip_to_budget(tool: str, text: str, budget: int, lang: str = "en") -> str:
    """The card text, cut only when it does not fit, and the cut is said in *lang*."""
    if len(text) <= budget:
        return text
    hidden = len(text) - budget
    if tool in EXEC_TOOLS or deny_only_when_cut(tool):
        why = "gateway.hitl.clip_exec"
    elif _is_follow_tool(tool):
        why = "gateway.hitl.clip_follow"
    else:
        why = "gateway.hitl.clip_other"
    warning = say(lang, lambda each: word("gateway.hitl.clip_hidden", each, shown=f"{hidden:,}")
                  + "\n" + word(why, each))
    return text[:budget] + _CLIP_MARK + "\n\n" + warning


def _follow_card_clipped(tool: str, shown: str) -> bool:
    return _is_follow_tool(tool) and _CLIP_MARK in shown


def _command_card_cut(tool: str, shown: str) -> bool:
    """A command or code the card cut: Deny only from chat (2026-12: the
    text said "Do NOT approve this from chat" and the button approved)."""
    return _CLIP_MARK in shown and (tool in EXEC_TOOLS or deny_only_when_cut(tool))


def _payload_command_cut(payload: dict[str, Any]) -> bool:
    """True when this card cut a command or code its call runs, at the
    budget the card uses (``_approval_prompt``): the card is drawn again
    from the payload, as every press is judged on the live card. Blocking
    (the card's code-exec note reads settings): run it in a thread."""
    from kazma_core.security.approval_args import redact_arguments

    lang = lang_of(payload)
    tools = payload.get("tools")
    if isinstance(tools, list) and len(tools) > 1:
        calls = [(str(t.get("name") or t.get("tool") or ""), t.get("args") or t.get("arguments") or {},
                  _MULTI_BUDGET) for t in tools if isinstance(t, dict)]
    else:
        calls = [(str(payload.get("tool") or ""), payload.get("args", {}), _ARGS_BUDGET)]
    return any(
        _command_card_cut(name, _format_args_for_approval(name, redact_arguments(name, args),
                                                          budget=budget, lang=lang))
        for name, args, budget in calls if name in EXEC_TOOLS or deny_only_when_cut(name))


def _decision_lines(request_id: str, *, approve: bool, why: str = "", lang: str = "en") -> list[str]:
    deny = say_key("gateway.hitl.reply_deny", lang, id=request_id).splitlines()
    if approve:
        return [*say_key("gateway.hitl.reply_approve", lang, id=request_id).splitlines(), *deny]
    return [*(why or say_key("gateway.hitl.login_list_cut", lang)).splitlines(), *deny]


def _forget_card_refusal(payload: dict[str, Any], lang: str = BOTH) -> str:
    """Why a chat app cannot take this card's approval, or "": a forget by
    text whose chosen forms do not all fit the message (``card_notes.
    forget_card_fits``, measured in the card's language) -- a form it
    forgets is never left off its card. Said in *lang*: the card's on the
    card, the presser's to a press."""
    from kazma_core.safety.card_notes import NOTE_TEXT, forget_card_fits

    if forget_card_fits(payload.get("card_notes"), lang_of(payload)):
        return ""
    words = NOTE_TEXT["forget_too_many"]
    return say(lang, lambda each: words[each])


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
    tool: str, args: Any, *, budget: int = _ARGS_BUDGET, lang: str = "en"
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
    The card's own words are in *lang* (``approval_words``).
    """
    import json

    from kazma_core.safety.github_follow import approval_text
    from kazma_core.security.approval_args import visible_marks

    listed = approval_text(str(tool or ""), args)
    if listed is not None:
        text = listed
    else:
        preview = _format_patch_preview(tool, args, lang=lang)
        if preview is None:
            preview = _format_content_preview(tool, args, lang=lang)
        if preview is not None:
            text = preview
        else:
            try:
                text = json.dumps(args, ensure_ascii=False, indent=2, default=str)
            except Exception:  # noqa: BLE001
                text = str(args)
    # A character the chat app would not draw, or would draw in another
    # order (a right-to-left override), is shown as a mark, and the card
    # says so first (2026-12: "~/<RLO>txt.sh" read "~/hs.txt").
    text, marked = visible_marks(text)
    if marked:
        text = say_key("chat.hitl_hidden_marks", lang) + "\n" + text
    try:
        from kazma_core.tools.code_exec import jail_note_for_tool

        note = jail_note_for_tool(tool)
        if note:
            text = f"{text}\n\n{note}"
    except Exception:
        pass

    return _clip_to_budget(tool, text, budget, lang=lang)


def _gate_request_id(thread_id: str, payload: dict[str, Any]) -> str:
    """Bind a platform control to its checkpoint interrupt when available."""
    gate_id = str(payload.get("interrupt_id") or "")
    return f"{thread_id}~{gate_id}" if gate_id else thread_id


def _public_card(tool: Any, tools: Any, lang: str, card: Any = None) -> tuple[str | None, dict[str, Any], int]:
    """``(public action's header, keyboard labels, draft clip)`` for a card,
    its words in *lang* (the header) and the buttons' language.

    An always-ask tool (X writes) takes a one-time approval only, and its card
    names the public action it approves ("Post now") and shows the post whole,
    so it cannot be read as one more step of the work around it (2026-10-16:
    an x_post card was approved as part of "check the metrics"). The words
    are the web card's (``chat.hitl_public_<tool>`` and ``_btn``). A card
    whose payload (*card*) says ``always_ask`` -- memory that quotes outside
    text, a possible repeat, a git write -- offers no task approval either
    (``hitl_grants.one_time_only``, 2026-12-18).
    """
    from kazma_core.safety.hitl_grants import one_time_only
    from kazma_core.safety.public_actions import PUBLIC_ACTIONS

    one_time = one_time_only(tools if isinstance(tools, list) else [], str(tool or ""), card=card)
    public_tool = next((str(t) for t in one_time if str(t or "").strip() in PUBLIC_ACTIONS), "")
    header = say_key(f"chat.hitl_public_{public_tool.strip()}", lang) if public_tool else None
    labels: dict[str, Any] = {"task": not one_time, **button_labels(lang, public_tool.strip())}
    return header, labels, (600 if one_time else 240)


def _always_asks_tool(tool: Any, tools: Any) -> bool:
    """Whether the card asks about an always-ask tool (``ALWAYS_HITL_TOOLS``),
    the one card the chat apps' own "asks you every time" line is true of: a
    one-time card for another reason says its reason instead."""
    from kazma_core.safety.hitl_grants import one_time_only

    return bool(one_time_only(tools if isinstance(tools, list) else [], str(tool or "")))


def _asks_every_time(lang: str) -> str:
    """What a card for an always-ask tool that is not a public action says (a
    folder-access request), in *lang*: the web card's ``chat.hitl_tip_always``."""
    return say_key("gateway.hitl.asks_every_time", lang)


def _card_note_lines(payload: dict[str, Any], *, public: bool = False) -> list[str]:
    """The card's notes, worded: first why it asked, then what a repository
    makes git run and what a forget forgets -- in the language of the
    message the card answers (``safety.card_notes``). A public action's card
    (*public*) says itself that it asks every time."""
    from kazma_core.safety.card_notes import note_lines

    lang = str(payload.get("card_lang") or "")
    return [f"⚠️ {line}" for line in note_lines(payload.get("card_notes"), lang, public=public)]


def _says_it_always_asks(payload: dict[str, Any]) -> bool:
    """Whether the card's own reasons say its tool asks every time (the
    ``always_ask`` note, ``gateway.hitl.asks_every_time``'s words): the line
    is then not said twice. A card with no reasons (an older one) says it."""
    return any(isinstance(n, dict) and n.get("code") == "always_ask" for n in payload.get("card_notes") or ())


def _call_lines(tool: Any, args_str: str, lang: str) -> str:
    """The card's call: its tool, then its arguments, labelled in *lang*. In
    both languages the two labels come first, each its own line, and the
    arguments after them: "المعطيات:" stood alone above "Args: {...}"."""
    named = say_key("gateway.hitl.card_tool", lang, tool=_tool_named(tool, "gateway.hitl.unknown_tool"))
    labels = say_key("gateway.hitl.card_args", lang)
    return named + "\n" + labels + ("\n" if lang == BOTH else " ") + args_str


def _single_tool_card_text(
    tool: Any, args_str: str, proposal_lines: list[str], request_id: str,
    public: str | None, *, always: bool = False,
    notes: list[str] | None = None, approve: bool = True, why: str = "", lang: str = "en",
) -> str:
    """A one-tool card's text in *lang*: a public action (*public*, its
    header) first names itself and shows exactly what it publishes, then
    the call. *notes* are the card's notes (``safety.card_notes``), worded."""
    drafts = "\n".join(proposal_lines) + "\n" if proposal_lines else ""
    noted = "".join(f"{line}\n\n" for line in (notes or []))
    reply = "\n".join(_decision_lines(request_id, approve=approve, why=why, lang=lang))
    call = _call_lines(tool, args_str, lang)
    if public:
        headed = "\n".join(f"📢 {line}" for line in public.splitlines())
        return (f"{headed}\n\n{drafts}{call}\n\n{noted}"
                f"{say_key('chat.hitl_public_note', lang)}\n\n{reply}")
    note = f"{_asks_every_time(lang)}\n\n" if always else ""
    return f"{say_key('gateway.hitl.approval_required', lang)}\n{call}\n\n{drafts}{noted}{note}{reply}"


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

    Its words are in the language of the message it answers (``card_lang``),
    both when it has none (``approval_words``).
    """
    out = _approval_prompt(payload, thread_id, platform=platform)
    answerers = [str(a) for a in payload.get("answered_by") or () if a]
    asker = str(payload.get("asker") or "")
    if answerers and asker and asker not in answerers:
        named = ", ".join(str(n) for n in payload.get("answered_by_names") or () if n)
        names = named or (lambda lang: word("gateway.hitl.someone_else", lang))
        out = {**out, "markup": None,
               "text": out["text"] + "\n\n" + say_key("gateway.hitl.waiting_for", lang_of(payload), names=names)}
    return out


def _proposal_lines(payload: dict[str, Any], tools: Any, lang: str, clip: int) -> list[str]:
    """S1-3: proposal-backed posts -- the STORED drafts this approval
    publishes, resolved server-side from the durable artifact store, each
    cut at *clip* and its invisible characters shown as marks (2026-12). The
    user approves the stored text, not the model's memory."""
    from kazma_core.security.approval_args import visible_marks

    lines: list[str] = []
    try:
        sources: list[dict[str, Any]] = []
        if isinstance(payload.get("proposal"), dict):
            sources.append(payload["proposal"])
        if isinstance(tools, list):
            sources.extend(t["proposal"] for t in tools if isinstance(t, dict) and isinstance(t.get("proposal"), dict))
        for proposal in sources:
            items = proposal.get("items") or []
            if not isinstance(items, list) or not items:
                continue
            lines.extend(say_key("gateway.hitl.proposal", lang,
                                 id=str(proposal.get("proposal_id", ""))).splitlines())
            lines.extend(f"  • {item.get('id', '')}: {visible_marks(str(item.get('text') or '')[:clip])[0]}"
                         for item in items[:8] if isinstance(item, dict))
        if lines:
            lines.append("")
    except Exception:
        lines = []
    return lines


def _approval_prompt(
    payload: dict[str, Any],
    thread_id: str,
    *,
    platform: str = "telegram",
) -> dict[str, Any]:
    """The card's text and controls, as everyone who may answer sees it."""
    request_id = _gate_request_id(thread_id, payload)
    lang = lang_of(payload)
    tool = str(payload.get("tool") or "")
    args = payload.get("args", {})
    # Credentials never reach the chat-visible card (http_request's
    # Authorization header, MCP env keys, git token URLs, vault_store's
    # value): the one approval-card redactor, shared with the swarm bus's card
    # (audit 2026-11-10: this card's own exact-name list missed access_token,
    # client_secret, bot_token...).
    from kazma_core.security.approval_args import redact_arguments

    supplied = payload.get("login_lines")
    if isinstance(supplied, str) and supplied.strip():
        args_str = _clip_to_budget(str(tool or ""), supplied, _ARGS_BUDGET, lang=lang)
    else:
        args_str = _format_args_for_approval(tool, redact_arguments(tool, args), lang=lang)
    tools = payload.get("tools") or []
    _public, _labels, _clip = _public_card(tool, tools, lang, card=payload)
    # "Asks you every time" is an always-ask tool's line; a card one-time
    # for another reason (its reasons say which) has no task button only.
    _always_tool = _always_asks_tool(tool, tools)
    _note_lines = _card_note_lines(payload, public=bool(_public))
    _always_said = _says_it_always_asks(payload)
    _forget_refused = _forget_card_refusal(payload, lang)
    proposal_lines = _proposal_lines(payload, tools, lang, _clip)
    if isinstance(tools, list) and len(tools) > 1:
        lines = [
            *say_key("gateway.hitl.approval_required", lang).splitlines(),
            *say(lang, count("gateway.hitl.actions_in_turn", len(tools))).splitlines(),
            "",
        ]
        chat_approve = not _forget_refused
        why_multi = _forget_refused
        for i, item in enumerate(tools, 1):
            if not isinstance(item, dict):
                continue
            tname = str(item.get("name") or item.get("tool") or "")
            targs = redact_arguments(tname, item.get("args") or item.get("arguments") or {})
            supplied = item.get("login_lines")
            if isinstance(supplied, str) and supplied.strip():
                tstr = _clip_to_budget(tname, supplied, _MULTI_BUDGET, lang=lang)
            else:
                tstr = _format_args_for_approval(tname, targs, budget=_MULTI_BUDGET, lang=lang)
            if _follow_card_clipped(tname, tstr):
                chat_approve = False
            elif _command_card_cut(tname, tstr):
                # A cut command is approved where it is read whole (2026-12).
                chat_approve = False
                why_multi = why_multi or say_key("gateway.hitl.command_cut", lang)
            if tname:
                lines.append(f"{i}. {tname}: {tstr}")
            else:   # no name: the catalog's word, a line per language
                *heads, last = say(lang, lambda each: f"{i}. {word('gateway.hitl.unknown_tool', each)}:").splitlines()
                lines.extend([*heads, f"{last} {tstr}"])
        lines.extend(_note_lines)
        lines.extend(proposal_lines)
        if _always_tool and not _public and not _always_said:
            lines.extend(["", _asks_every_time(lang)])
        lines.extend(["", *_decision_lines(request_id, approve=chat_approve, why=why_multi, lang=lang)])
        text_multi = "\n".join(lines)
        from kazma_gateway.adapters.markup import approval_markup

        plat_multi = (platform or "telegram").lower()
        labels_multi = dict(_labels)
        if not chat_approve:
            labels_multi["approve"] = False
            labels_multi["task"] = False
        markup_multi = _repeat_markup(plat_multi, request_id, text_multi, payload, labels_multi) or approval_markup(
            plat_multi, request_id, details=text_multi, **labels_multi,
        )
        return {"text": text_multi, "markup": markup_multi, "platform": plat_multi}
    # Phase 3: semantic clarify/confirm → render question + per-option keyboard
    kind = payload.get("kind", "security")
    if kind in ("semantic_clarify", "semantic_confirm"):
        items = payload.get("items") or []
        question = ((items[0].get("question") if items else "")
                    or payload.get("message", "")) or say_key("chat.needs_clarification", lang)
        options = (items[0].get("options") if items else []) or []
        text = f"❓ {question}\n\n{say_key('gateway.hitl.choose_option', lang)}"
        from kazma_gateway.adapters.markup import semantic_markup

        plat = (platform or "telegram").lower()
        markup = semantic_markup(plat, request_id, question, options, **button_labels(lang))
        return {"text": text, "markup": markup, "platform": plat}
    # A single follow card holds its whole list at today's cap, so this stays
    # True for it; only the batch card above clips one (_payload_follow_clipped).
    # A command or code the card cut is Deny only here too (2026-12).
    _command_cut = _command_card_cut(str(tool or ""), args_str)
    chat_approve = (not _follow_card_clipped(str(tool or ""), args_str) and not _forget_refused
                    and not _command_cut)
    _why = _forget_refused or (say_key("gateway.hitl.command_cut", lang) if _command_cut else "")
    text = _single_tool_card_text(
        tool, args_str, proposal_lines, request_id, _public, always=_always_tool and not _always_said,
        notes=_note_lines, approve=chat_approve, why=_why, lang=lang,
    )
    from kazma_gateway.adapters.markup import approval_markup

    plat = (platform or "telegram").lower()
    labels = dict(_labels)
    if not chat_approve:
        labels["approve"] = False
        labels["task"] = False
    markup = _repeat_markup(plat, request_id, text, payload, labels) or approval_markup(
        plat, request_id, details=text, **labels)
    return {"text": text, "markup": markup, "platform": plat}


def _repeat_markup(platform: str, request_id: str, text: str, payload: dict[str, Any],
                   labels: dict[str, Any]) -> Any:
    """A repeat card's buttons (``effect_journal.repeat_of``): one per answer
    it takes -- Send it again / It went out / Skip, or Do this one too / No --
    each sent as ``hitl opt <card> <answer>`` and read by the resume
    (``commitment.resume.build_resume_command``). None for any other card. A
    card whose approve the chat cannot show (a cut command) offers the other
    answers only."""
    effect = payload.get("effect_card")
    if not isinstance(effect, dict):
        return None
    from kazma_gateway.adapters.markup import semantic_markup
    from kazma_gateway.approval_words import repeat_options

    options = [o for o in repeat_options(lang_of(payload), effect)
               if o["id"] != "again" or labels.get("approve", True) is not False]
    return semantic_markup(platform, request_id, text, options, **button_labels(lang_of(payload))) if options else None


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
    # The paused turn's plan message goes on with the turn (plan_message).
    from kazma_core.agent.plan_card import reset_plan_listener

    from .plan_message import parked_plan

    _plan = parked_plan(thread_id)
    _plan_tokens = _plan.listen() if _plan is not None else None
    try:
        result_state = await _invoke_hitl(
            graph,
            resume_cmd,
            resume_config,
            thread_id=thread_id,
        )
    finally:
        reset_plan_listener(_plan_tokens)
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

    # The plan message the paused turn left gets its state now: done at the
    # turn's end, waiting again at a second pause (plan_message).
    from .plan_message import park_plan, take_plan

    plan = take_plan(thread_id)
    if plan is not None:
        try:
            await plan.push(finished=True, waiting=chained is not None)
        except (RuntimeError, ValueError, LookupError, TypeError, OSError):
            logger.warning("[HITL] the plan card's update after the resume failed", exc_info=True)
        if chained is not None:
            park_plan(plan)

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
        lang: str = BOTH,
    ) -> None:
        # In the expired card's language (its ``card_lang``), both without one.
        def notice_in(each: str) -> str:
            return word("gateway.hitl.expired_after", each, tool=_tool_named(tool),
                        minutes=count("gateway.hitl.minutes", max(1, round(timeout_s / 60))))

        notice = say(lang, notice_in)
        await _resume_into_chat(
            graph, manager, lock_getter, resume_cmd=resume_cmd, resume_config=resume_config,
            thread_id=thread_id, platform=platform, target_id=target_id,
            notice=notice, notice_first=False, fallback_text=say_key("gateway.hitl.nothing_else_run", lang),
            failed_text=say(lang, lambda each: notice_in(each) + " " + word("gateway.hitl.task_continue_failed", each)),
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
        from kazma_core.safety.card_notes import card_language

        # In the language of the request it continues, both when it does
        # not say (as ``language_lock.in_their_language`` chooses).
        lang = card_language(user_text)
        await _resume_into_chat(
            graph, manager, lock_getter, resume_cmd=None, resume_config=resume_config,
            thread_id=thread_id, platform=platform, target_id=target_id,
            notice=say_key("gateway.hitl.restart_continues", lang),
            notice_first=True, fallback_text="",
            failed_text=say_key("gateway.hitl.continue_failed", lang),
            label="turn_resume",
        )

    return continue_after_restart


def _approval_card_is_stale(msg: IncomingMessage, requested_gate: str, pending: dict[str, Any]) -> bool:
    """An interactive decision must identify the currently paused interrupt."""
    context = msg.context_metadata or {}
    interactive = bool(context.get("callback_query_id") or context.get("interaction"))
    live_gate = str(pending.get("interrupt_id") or "")
    return bool((requested_gate and requested_gate != live_gate) or (interactive and not requested_gate))


def _repeat_choice(pending: Any, option: str | None, approved: bool) -> tuple[bool, dict[str, Any] | None]:
    """A repeat card's answer from a chat app (``effect_journal.repeat_of``):
    ``(approved, the resume's extra)``. Its option "again" is its approve and
    every other its no, recorded as said by who pressed -- the linked account
    bound here: only the person whose task it is, or the space's owner,
    answers it. Any other card: *approved* as it was, no extra."""
    effect = pending.get("effect_card") if isinstance(pending, dict) else None
    if not isinstance(effect, dict):
        return approved, None
    from kazma_core.spaces.scope import bound_asker

    chosen = option in (effect.get("answers") or ())
    return (option == "again") if chosen else approved, {"answered_by": bound_asker() or ""}


def _approves_no_named_card(approved: bool, semantic_option: str | None, requested_gate: str) -> bool:
    """No id, no approve (2026-12): a typed ``/hitl approve`` naming no card
    answered whatever card was live, so a repeat approved the next one. A
    Deny -- or a choice to cancel -- may name none: it runs nothing."""
    chooses = bool(semantic_option) and semantic_option != "cancel"
    return (approved or chooses) and not requested_gate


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


async def _say_chat_gone(manager: Any, msg: Any, ctx: Any, thread_id: str, approved: bool,
                         lang: str = BOTH) -> bool:
    """A decision whose chat went away before it was carried out
    (``chat_runs_end.begin_drive`` refused): nothing runs, and the chat app
    is told so, in the card's language (*lang*) -- the words the web's 409
    ``chat_gone`` says (``chat.decision_chat_gone``). True (the callback was
    handled)."""
    logger.warning("[HITL] thread=%s: its chat went away before the %s was carried out; nothing runs",
                   thread_id, "approval" if approved else "denial")
    await manager.send(OutboundMessage(
        target_id=_build_target_id(msg.platform, ctx),
        text=say_key("chat.decision_chat_gone", lang),
        context_metadata=ctx,
    ))
    return True


async def _not_recorded(recording: Any, lang: str = BOTH) -> tuple[str | None, str]:
    """Await *recording* (``record_gate_decision(...)``): ``(text, "")`` --
    the text to send instead when nothing was recorded, in *lang*: not this
    person's card (Spaces S2-05: it waits for whoever it asks), or decision
    storage unavailable (the graph stays paused) -- or ``(None, gate)`` with
    the gate the decision was recorded under, when it was."""
    from kazma_ui.hitl_decision import GateAskerLeft, GateNotYours

    try:
        gate = await recording
    except GateAskerLeft as departed:
        # The card's person may no longer act in its space (2026-12):
        # nothing recorded; the watchdog closes it as denied.
        return await _asker_left_words(departed.whose, "asker_left", lang), ""
    except GateNotYours:
        return say_key("gateway.hitl.not_yours", lang), ""
    except Exception:
        logger.warning("[HITL] decision storage unavailable; graph remains paused", exc_info=True)
        return say_key("gateway.hitl.storage_unavailable", lang), ""
    return None, str(gate or "")


async def _departed_refusal(whose: Any) -> str | None:
    """Why no press may be carried out on this card (2026-12,
    ``spaces.approvals.resume_refusal``): ``asker_left`` when its asker may no
    longer act in its space, ``identity_unavailable`` when that cannot be
    read, None when it may (always while Spaces is not enforced)."""
    if whose is None:
        return None
    from kazma_core.spaces.approvals import resume_refusal

    return await asyncio.to_thread(resume_refusal, whose.space_id, whose.asker)


async def _asker_left_words(whose: Any, refusal: str, lang: str = BOTH) -> str:
    """What a press on such a card is told, in *lang*: the card's person can
    no longer act here and Kazma closes it as denied (the catalog's
    ``gateway.hitl.asker_left``, naming them), or that it cannot be read."""
    from kazma_core.spaces.approvals import IDENTITY_UNAVAILABLE

    if refusal == IDENTITY_UNAVAILABLE:
        return say_key("gateway.hitl.identity_unavailable", lang)
    from kazma_ui.departed_cards import asker_name

    name = await asyncio.to_thread(asker_name, str(getattr(whose, "asker", "") or ""))
    return say_key("gateway.hitl.asker_left", lang, name=name)


async def _press_refused_on_card(manager: Any, msg: Any, ctx: dict[str, Any], graph: Any,
                                 target_thread: str, pending: Any, platform: str) -> tuple[bool, Any, str]:
    """Whose card a chat app's press is on, asked on the LIVE interrupt
    before anything is recorded or resumed (S3-04), with Spaces enforced:
    ``(refused, whose, lang)``. Another person's press -- a member of a
    group's space who is not the asker -- changes nothing and is told so;
    nobody's press resumes the turn of an asker who may no longer act in its
    space (2026-12): it is refused in the presser's words, and Kazma closes
    the card as denied now. *lang* is the presser's language."""
    from kazma_ui.hitl_answerers import refusal_for_card

    live = pending if isinstance(pending, dict) else {}
    card_id = str(live.get("interrupt_id") or "")
    refused_by_rule, whose = await asyncio.to_thread(refusal_for_card, target_thread, card_id, live)
    lang = await _presser_language(live, whose)
    if refused_by_rule:
        logger.warning("[HITL] %s's press on thread=%s refused: %s", platform,
                       target_thread[:12], refused_by_rule)
        text = _not_yours_text(live, refused_by_rule, lang)
    else:
        departed = await _departed_refusal(whose)
        if not departed:
            return False, whose, lang
        logger.warning("[HITL] %s's press on thread=%s refused: %s", platform, target_thread[:12], departed)
        if departed == "asker_left":
            from kazma_ui.hitl_timeout import close_departed_card_now

            await close_departed_card_now(graph, target_thread, whose, live, card_id)
        text = await _asker_left_words(whose, departed, lang)
    await manager.send(OutboundMessage(
        target_id=_build_target_id(msg.platform, ctx), text=text, context_metadata=ctx))
    return True, whose, lang


def _not_yours_text(card: dict[str, Any], refusal: str, lang: str = BOTH) -> str:
    """What another person's press is told, in *lang* (theirs,
    :func:`_presser_language`): whose answer the card waits for (the names
    the card carries), or that it cannot be read now. No I/O."""
    from kazma_core.spaces.approvals import IDENTITY_UNAVAILABLE

    if refusal == IDENTITY_UNAVAILABLE:
        return say_key("gateway.hitl.identity_unavailable", lang)
    names = [str(n) for n in card.get("answered_by_names") or () if n]
    if names:
        return say_key("gateway.hitl.not_yours_names", lang, names=", ".join(names))
    return say_key("gateway.hitl.not_yours", lang)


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


def _decision_mark(approved: bool) -> Callable[[str], str]:
    """"✅ Approved" or "🚫 Denied", per language."""
    key = "gateway.hitl.approved_mark" if approved else "gateway.hitl.denied_mark"
    return lambda lang: word(key, lang)


async def _resume_destination(manager: Any, msg: IncomingMessage, ctx: dict[str, Any],
                              result_state: Any, *, whose: Any = None, thread: str = "",
                              answered_elsewhere: bool,
                              approved: bool, lang: str = BOTH) -> tuple[str, str, dict[str, Any]] | None:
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
    his DM sent her answer to Rami's Telegram). None: deliver nothing.
    What the presser is told is in the card's language (*lang*)."""
    here = _build_target_id(msg.platform, ctx)
    other = await _answered_for_someone_else(manager, msg, ctx, result_state, whose, here,
                                             thread=thread, approved=approved, lang=lang)
    if other is not False:
        return other
    route = _asker_route(result_state) if answered_elsewhere else None
    if route is None or route[1] == here:
        return msg.platform, here, ctx
    if not await manager.send(OutboundMessage(
            target_id=here,
            text=say_key("gateway.hitl.rest_to_asker_chat", lang, decision=_decision_mark(approved)),
            context_metadata=ctx)):
        logger.warning("[HITL] the answer's receipt did not reach %s", msg.platform)
    return route[0], route[1], {}


async def _answered_for_someone_else(manager: Any, msg: IncomingMessage, ctx: dict[str, Any],
                                     result_state: Any, whose: Any, here: str, *,
                                     thread: str, approved: bool, lang: str = BOTH) -> Any:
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
    told = ("gateway.hitl.answered_rest_to_asker_chat" if deliver is not None
            else "gateway.hitl.answered_rest_with_asker")
    if not await manager.send(OutboundMessage(
            target_id=here, text=say_key(told, lang, decision=_decision_mark(approved)),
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
        return home if identity.may_act_here(bound.asker, home) else ""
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
    lang: str = BOTH,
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
    Said in *lang*, the presser's (``_presser_language``).
    """
    refusal = _forget_card_refusal(pending, lang) if approved and isinstance(pending, dict) else ""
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
            text=say_key("gateway.hitl.follow_cut_refused", lang),
            context_metadata=ctx,
        ))
        return True
    # A command or code its card cut: approved where it is read whole, never
    # from the chat card -- judged on the live card, whatever the press
    # carries (2026-12: the card said "Do NOT approve" and the button did).
    if approved and isinstance(pending, dict) and await asyncio.to_thread(_payload_command_cut, pending):
        logger.warning("[HITL] a cut command refused from chat thread=%s", target_thread)
        await manager.send(OutboundMessage(
            target_id=_build_target_id(msg.platform, ctx),
            text=say_key("gateway.hitl.command_cut_refused", lang),
            context_metadata=ctx,
        ))
        return True
    if is_task_grant and isinstance(pending, dict) and isinstance(pending.get("effect_card"), dict):
        # A repeat card (effect_journal.repeat_of) is answered by its own
        # answers alone, as on the web (routes_direct.misc._repeat_answer): a
        # task grant -- every danger tool of the thread -- is no answer to it.
        logger.warning("[HITL] a task approval refused on a repeat card thread=%s", target_thread)
        await manager.send(OutboundMessage(
            target_id=_build_target_id(msg.platform, ctx),
            text=say_key("gateway.hitl.repeat_card_own_answers", lang),
            context_metadata=ctx,
        ))
        return True
    if is_task_grant and isinstance(pending, dict):
        from kazma_core.safety.hitl_grants import one_time_only, tools_to_grant

        if not tools_to_grant(list(pending.get("tools") or []), str(pending.get("tool") or "")):
            # A question that asks about no tool (a scheduling card) takes
            # no standing approval (2026-12).
            logger.warning("[HITL] a task approval refused on a card asking about no tool thread=%s",
                           target_thread)
            await manager.send(OutboundMessage(
                target_id=_build_target_id(msg.platform, ctx),
                text=say_key("gateway.hitl.no_tool_to_grant", lang),
                context_metadata=ctx,
            ))
            return True
        # The live card's own word too (always_ask: memory that quotes
        # outside text, a repeat, a git write): a stale button or a typed
        # approve_task grants nothing on a one-time card (2026-12-18).
        always = one_time_only(
            list(pending.get("tools") or []), str(pending.get("tool") or ""), card=pending
        )
        if always:
            logger.warning(
                "[HITL] task approval refused for one-time tool(s) %s thread=%s",
                ",".join(always), target_thread,
            )
            await manager.send(OutboundMessage(
                target_id=_build_target_id(msg.platform, ctx),
                text=say_key("gateway.hitl.one_time_only", lang, tool=", ".join(always)),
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
    # What the presser is told is in the card's language once the card is
    # read (``card_lang``); before that, and for a card with none, in both.
    lang = BOTH
    authorized, actor = await _decision_authorized(msg, target_thread, enforced=enforced)
    if not authorized and enforced:
        logger.warning("[HITL] a decision from a sender with no account was refused for thread=%s",
                       target_thread)
        await manager.send(OutboundMessage(
            target_id=_build_target_id(msg.platform, ctx),
            text=say_key("gateway.hitl.not_yours", lang),
            context_metadata=ctx,
        ))
        return True
    if not authorized:
        logger.warning("[HITL] unauthorized decision refused for thread=%s", target_thread)
        await manager.send(OutboundMessage(
            target_id=_build_target_id(msg.platform, ctx),
            text=say_key("gateway.hitl.not_authorized", lang),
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

            # The presser's language (the card's, when they asked it).
            lang = await _presser_language(pending)
            card_lang = lang_of(pending)
            if _approval_card_is_stale(msg, requested_gate, pending):
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=say_key("gateway.hitl.card_stale", lang),
                    context_metadata=ctx,
                ))
                return True
            # A repeat card's option is its approve ("again") or its no.
            approved, _repeat_extra = _repeat_choice(pending, semantic_option, approved)
            if _approves_no_named_card(approved, semantic_option, requested_gate):
                logger.warning("[HITL] an approve naming no card refused for thread=%s", target_thread[:12])
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=say_key("gateway.hitl.approve_names_no_card", lang),
                    context_metadata=ctx,
                ))
                return True

            # Whose card it is (S3-04): asked on the LIVE interrupt, before
            # anything is recorded or resumed. Another person's press -- a
            # member of a group's space who is not the asker -- changes
            # nothing and is told so.
            whose = None
            if enforced:
                refused, whose, lang = await _press_refused_on_card(
                    manager, msg, ctx, graph, target_thread, pending, platform)
                if refused:
                    return True

            if await _chat_approval_stopped(
                msg, manager, ctx, target_thread, pending,
                approved=approved, is_task_grant=is_task_grant, lang=lang,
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
            ), lang)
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
                extra=_repeat_extra,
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
                    text=say_key("gateway.hitl.card_stale", lang),
                    context_metadata=ctx,
                ))
                return True
            # Carried out only while its chat is there, as its asker
            # (_drive_decision): a chat that went away since took its gate.
            outcome = await _drive_decision(graph, _resume_cmd, resume_config, target_thread,
                                            recorded_gate, since=decided_at, whose=whose)
            if outcome is None:
                return await _say_chat_gone(manager, msg, ctx, target_thread, approved, lang)
            result_state, chained = outcome

        destination = await _resume_destination(
            manager, msg, ctx, result_state, whose=whose, thread=target_thread, answered_elsewhere=(
                whose is not None and target_thread != thread_id), approved=approved, lang=lang)
        if destination is not None:
            deliver_platform, deliver_target, deliver_ctx = destination
            # The presser's chat hears it in theirs; the asker's in the card's.
            told = lang if deliver_target == _build_target_id(msg.platform, ctx) else card_lang
            await _deliver_resume(
                manager,
                platform=deliver_platform,
                target_id=deliver_target,
                ctx=deliver_ctx,
                thread_id=target_thread,
                result_state=result_state,
                chained=chained,
                fallback_text=say_key("gateway.hitl.approved_continuing" if approved
                                      else "gateway.hitl.denied_done", told),
            )
    except Exception:
        logger.exception("[HITL] Resume failed for thread=%s", target_thread)
        await manager.send(
            OutboundMessage(
                target_id=_build_target_id(msg.platform, ctx),
                text=say_key("gateway.hitl.resume_failed", lang),
                context_metadata=ctx,
            )
        )

    return True
