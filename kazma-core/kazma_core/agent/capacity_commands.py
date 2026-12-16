"""Slash-command SoT for /long, /mission, /unrestricted, and /long yolo.

YOLO (HITL bypass) and long-task (iteration budget) stay independent
primitives. This module is the one place that *combines* them so the
user can say “finish this, don’t ask, don’t stop early” without a
third flag that later drifts.

Surfaces (Web WS, SSE, Telegram/gateway) must call ``apply_capacity_command``
instead of re-implementing the parser.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

_LONG_CMDS = frozenset({"/long", "long"})
_MISSION_CMDS = frozenset({"/mission", "mission"})
_UNRESTRICTED_CMDS = frozenset({"/unrestricted", "unrestricted"})
_OFF = frozenset({"off", "disable", "0"})
_STATUS = frozenset({"status", "?", "info"})
_ON = frozenset({"on", "enable", "1"})
_MISSION_ALIASES = frozenset({"mission", "unlimited", "unbounded", "full", "auto"})
_PRESETS = frozenset({"research", "deep", "chat"})


@dataclass
class CapacityCommandResult:
    """Outcome of a capacity slash command."""

    handled: bool
    reply: str
    action: str = ""
    long_active: bool = False
    yolo_active: bool = False
    yolo_blocked: bool = False
    extra: dict[str, Any] = field(default_factory=dict)
    rewrite_user_text: str | None = None
    """When the user pasted a real task AFTER `/long mission`, this is that
    body — surfaces must fall through to the graph with it (audit 2026-09-17
    battery paste: the slash fast-path ate the whole message)."""


def is_capacity_command(text: str, *, require_slash: bool = True) -> bool:
    """True when *text* is /long, /mission, or /unrestricted (not sent to the LLM)."""
    parts = (text or "").strip().split()
    if not parts:
        return False
    cmd = parts[0].lower()
    if require_slash and not cmd.startswith("/"):
        return False
    bare = cmd.lstrip("/")
    return bare in ("long", "mission", "unrestricted")


def capacity_command_enables_yolo(text: str, *, require_slash: bool = True) -> bool:
    """Whether applying this command would increase approval-bypass privileges."""
    if not is_capacity_command(text, require_slash=require_slash):
        return False
    command, _body = _split_command_and_body(text)
    parsed = _parse(command)
    return bool(parsed and parsed.get("action") == "on" and parsed.get("yolo"))


def _command_arity(parts: list[str]) -> int:
    """How many leading tokens are the capacity command. 0 = do not split
    (unknown sub → help on the whole string)."""
    if not parts:
        return 0
    cmd = parts[0].lower().lstrip("/")
    rest = [p.lower() for p in parts[1:]]
    if cmd == "unrestricted":
        if rest and rest[0] in _OFF | _STATUS | _ON:
            return 2
        return 1
    if cmd == "mission":
        if rest and rest[0] in _OFF | _STATUS | _ON | _MISSION_ALIASES:
            return 2
        return 1
    if cmd != "long":
        return 0
    n = 1
    if rest and rest[0] == "yolo":
        n += 1
        rest = rest[1:]
    if not rest:
        return n
    if rest[0] in _STATUS | _OFF | _ON | _MISSION_ALIASES | _PRESETS or rest[0].isdigit():
        return n + 1
    return 0


def _split_command_and_body(text: str) -> tuple[str, str]:
    """Peel `/long mission` (etc.) off a pasted task body.

    `/long mission` → (\"/long mission\", \"\")
    `/long mission\\n\\nDo the battery` → (\"/long mission\", \"Do the battery\")
    `/long bananas` → whole string, empty body (help path).
    """
    stripped = (text or "").strip()
    first, _, body = stripped.replace("\r\n", "\n").replace("\r", "\n").partition("\n")
    parts = first.split()
    n = _command_arity(parts)
    if n <= 0:
        return stripped, ""
    rest = first
    for _ in range(n):
        rest = rest.lstrip()
        sp = rest.split(None, 1)
        rest = sp[1] if len(sp) > 1 else ""
    return " ".join(parts[:n]), "\n".join((rest, body)).strip()


def apply_capacity_command(
    thread_id: str,
    text: str,
    *,
    actor: str = "unknown",
    require_slash: bool = True,
) -> CapacityCommandResult:
    """Parse and apply a capacity command. Never raises to the caller."""
    if not thread_id or not is_capacity_command(text, require_slash=require_slash):
        return CapacityCommandResult(handled=False, reply="")

    cmd, body = _split_command_and_body(text)
    text = cmd

    def _out(result: CapacityCommandResult) -> CapacityCommandResult:
        if result.handled and body and result.action not in ("help", "error"):
            result.rewrite_user_text = body
        return result

    parsed = _parse(text)
    if parsed is None:
        return CapacityCommandResult(
            handled=True,
            action="help",
            reply=_help_text(),
        )

    action = parsed["action"]
    try:
        if action == "status":
            return _out(CapacityCommandResult(
                handled=True,
                action="status",
                reply=format_capacity_status(thread_id, text),
                **_flags(thread_id),
            ))
        if action == "off_long":
            from kazma_core.agent.task_preset import clear_chat_preset
            from kazma_core.language_lock import in_their_language

            clear_chat_preset(thread_id, actor=actor)
            return _out(CapacityCommandResult(
                handled=True,
                action="off_long",
                reply=in_their_language(
                    text,
                    "Preset: Standard. The next task uses the Standard budget. "
                    "Approvals are unchanged.",
                    "الإعداد: عادي. المهمة التالية تستخدم الميزانية العادية. "
                    "الموافقات كما هي.",
                ),
                **_flags(thread_id),
            ))
        if action == "off_both":
            from kazma_core.agent.task_preset import clear_chat_preset
            from kazma_core.language_lock import in_their_language
            from kazma_core.safety.yolo import disable_yolo

            clear_chat_preset(thread_id, actor=actor)
            disable_yolo(thread_id, actor=actor)
            return _out(CapacityCommandResult(
                handled=True,
                action="off_both",
                reply=in_their_language(
                    text,
                    "Preset: Standard. Approvals are required again for danger tools.",
                    "الإعداد: عادي. الأدوات الخطرة تحتاج موافقة من جديد.",
                ),
                **_flags(thread_id),
            ))
        if action == "on" and parsed.get("preset") == "unrestricted":
            # /unrestricted turns the person's approval cards off with the
            # mission: a person whose cards go to approvers does not (Spaces
            # S2-05, N4). Space owners only (Spec section 5). Refused whole,
            # nothing changed.
            from kazma_core.safety.yolo import standing_grant_reason
            from kazma_core.spaces.approvals import standing_grant_refusal

            refused = standing_grant_refusal()
            if refused:
                return CapacityCommandResult(
                    handled=True, action="error",
                    reply=f"🛡️ /unrestricted is not available: {standing_grant_reason(refused)}.",
                )

            if not _may_choose_unrestricted():
                return CapacityCommandResult(
                    handled=True,
                    action="error",
                    reply="🛡️ /unrestricted is only available to space owners.",
                )
        if action == "on":
            return _out(_enable(
                thread_id,
                actor=actor,
                preset=str(parsed.get("preset") or "long"),
                with_yolo=bool(parsed.get("yolo")),
                user_text=text,
            ))
    except Exception:
        logger.exception("[capacity] apply failed thread=%s action=%s", thread_id[:12], action)
        return CapacityCommandResult(
            handled=True,
            action="error",
            reply="⚠️ Could not change capacity. Try `/long status`.",
        )
    return CapacityCommandResult(handled=True, action="help", reply=_help_text())


def format_capacity_status(thread_id: str, user_text: str | None = None) -> str:
    """The chat's preset, its budget numbers, and whether YOLO is on."""
    from kazma_core.agent.task_preset import preset_status_reply
    from kazma_core.language_lock import in_their_language
    from kazma_core.safety.yolo import yolo_allowed, yolo_status

    yolo_st = yolo_status(thread_id)
    if yolo_st.get("active"):
        yolo_block = in_their_language(
            user_text,
            "YOLO is on. Danger tools run without approval. `/yolo off` restores it.",
            "YOLO مفعّل. الأدوات الخطرة تعمل بلا موافقة. `/yolo off` يعيد الموافقة.",
        )
    else:
        prod = ""
        if not yolo_allowed():
            prod = " Production blocks YOLO (`KAZMA_ALLOW_YOLO=1` to opt in)."
        yolo_block = in_their_language(
            user_text,
            "Approvals are on. Danger tools need approval." + prod,
            "الموافقات مفعّلة. الأدوات الخطرة تحتاج موافقة.",
        )
    return f"{preset_status_reply(thread_id, user_text)}\n\n{yolo_block}"


def _may_choose_unrestricted() -> bool:
    """The extra ownership check for this preset, shared with the command."""
    from kazma_core.spaces.identity import IdentityUnavailable, owns_space
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    if not spaces_enforced():
        return True
    scope = current_scope()
    try:
        return bool(scope and scope.asker and owns_space(scope.asker, scope.space_id))
    except IdentityUnavailable:
        return False


def snapshot_capacity(thread_id: str) -> dict[str, Any]:
    """JSON snapshot for the Web capacity bar / GET /api/chat/capacity.

    *thread_id* is a chat the caller owns (the route asks first). Blocking:
    settings reads."""
    from kazma_core.agent.long_task import resolve_turn_budgets
    from kazma_core.agent.task_preset import chat_preset
    from kazma_core.safety.yolo import yolo_status

    budgets = resolve_turn_budgets(thread_id)
    preset = chat_preset(thread_id)
    yolo_st = yolo_status(thread_id)
    plan_active = False
    try:
        from kazma_core.agent.plan_mode import is_plan_mode

        plan_active = is_plan_mode(thread_id)
    except Exception:
        plan_active = False
    fields = _capacity_fields(thread_id, budgets, preset, yolo_st, plan_active=plan_active, draft=False)
    fields["context"] = _context_size(thread_id)
    return fields


def _context_size(thread_id: str) -> dict[str, int] | None:
    """What the chat's last model call was sent: ``{"prompt_tokens",
    "cached_tokens"}`` as its provider counted them, the instructions, the
    tools and the memory included. The bar counted the visible text alone:
    760 for a chat whose calls sent 13,500 (2026-12-16).

    None when no call is known to be this conversation's: none was answered,
    the provider counted nothing, or the conversation was cleared since (its
    first message is newer than the call). Blocking: the ledger and the chat
    store."""
    from kazma_core.observability.llm_ledger import last_chat_prompt

    call = last_chat_prompt(thread_id)
    if call is None:
        return None
    from kazma_core.memory.chat_history import epoch_of
    from kazma_core.sessions.directory import chat_began

    began = chat_began(thread_id)
    if began is None or began > (epoch_of(call["at"]) or 0.0):
        return None
    return {"prompt_tokens": call["prompt_tokens"], "cached_tokens": call["cached_tokens"]}


def draft_capacity() -> dict[str, Any]:
    """The snapshot of a chat with nothing saved yet: what every new chat
    starts with -- the preset a chat with no record has, no plan, no YOLO
    window -- and the install's budgets.

    It names no chat and reads no chat's records, so it is the same answer
    for a chat not sent yet and for any id that is not the caller's: it
    says nothing of whether a chat exists, or whose it is. ``draft`` means
    only "nothing is saved here"; nothing decides memory, access or
    identity by it. Blocking: settings reads."""
    from kazma_core.agent.long_task import resolve_turn_budgets
    from kazma_core.agent.task_preset import chat_preset

    preset = chat_preset(None)
    budgets = resolve_turn_budgets(preset=preset)
    return _capacity_fields("", budgets, preset, {}, plan_active=False, draft=True)


def _capacity_fields(
    thread_id: str,
    budgets: dict[str, Any],
    preset: str,
    yolo_st: dict[str, Any],
    *,
    plan_active: bool,
    draft: bool,
) -> dict[str, Any]:
    """The capacity bar's keys: one copy, for a chat's snapshot and a draft's."""
    from kazma_core.agent.plan_mode import plan_mode_enabled
    from kazma_core.safety.hitl import yolo_holds
    from kazma_core.safety.yolo import yolo_allowed
    from kazma_core.spaces.approvals import standing_grant_refusal
    from kazma_core.spaces.features import feature_refusal
    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_core.spaces.scope import bound_asker, spaces_enforced

    # These are offers, never authorization. The command checks again when
    # used. An existing window can outlive permission to start another.
    personal = not spaces_enforced() or bool(bound_asker())
    try:
        voice_allowed = personal and not feature_refusal("images_voice")
    except IdentityUnavailable:
        voice_allowed = False
    can_grant = personal and yolo_allowed() and not standing_grant_refusal()
    active = bool(yolo_st.get("active")) and yolo_holds(thread_id)
    return {
        "thread_id": thread_id,
        "max_iterations": int(budgets.get("max_iterations") or 15),
        "recursion_limit": int(budgets.get("recursion_limit") or 100),
        "mode": preset if preset != "standard" else str(budgets.get("mode") or "budget"),
        "mission_hard_rounds": int(budgets.get("mission_hard_rounds") or 0),
        "long_active": preset != "standard",
        "preset": preset,
        "remaining_turns": None,
        "remaining_seconds": None,
        "voice_allowed": voice_allowed,
        "long_allowed": personal,
        "plan_allowed": plan_mode_enabled(),
        "unrestricted_allowed": can_grant and _may_choose_unrestricted(),
        "yolo_active": active,
        "yolo_allowed": can_grant,
        "yolo_remaining_seconds": yolo_st.get("remaining_seconds") if active else None,
        "plan_active": bool(plan_active),
        "context": None,
        "draft": draft,
    }


# ── internals ──────────────────────────────────────────────────────────


def _flags(thread_id: str) -> dict[str, Any]:
    from kazma_core.agent.task_preset import chat_preset
    from kazma_core.safety.yolo import is_yolo_active

    return {
        "long_active": chat_preset(thread_id) != "standard",
        "yolo_active": is_yolo_active(thread_id),
    }


def _parse(text: str) -> dict[str, Any] | None:
    parts = (text or "").strip().lower().split()
    if not parts:
        return None
    cmd = parts[0]
    rest = parts[1:]

    if cmd in _UNRESTRICTED_CMDS or cmd.lstrip("/") == "unrestricted":
        sub = rest[0] if rest else "on"
        if sub in _OFF:
            return {"action": "off_both"}
        if sub in _STATUS:
            return {"action": "status"}
        # /unrestricted chooses the Unrestricted task preset and arms YOLO.
        return {
            "action": "on",
            "preset": "unrestricted",
            "yolo": True,
        }

    if cmd in _MISSION_CMDS or cmd.lstrip("/") == "mission":
        sub = rest[0] if rest else "on"
        if sub in _STATUS:
            return {"action": "status"}
        if sub in _OFF:
            return {"action": "off_long"}
        return {"action": "on", "preset": "long", "yolo": False}

    if cmd not in _LONG_CMDS and cmd.lstrip("/") != "long":
        return None

    with_yolo = False
    if rest and rest[0] == "yolo":
        with_yolo = True
        rest = rest[1:]

    # Bare `/long` chooses Long. `/long status` still shows the preset.
    sub = rest[0] if rest else "on"
    if sub in _STATUS:
        return {"action": "status"}
    if sub in _OFF:
        return {"action": "off_both" if with_yolo else "off_long"}
    if sub in _MISSION_ALIASES or sub in _ON or sub in _PRESETS or sub.isdigit():
        return {"action": "on", "preset": "long", "yolo": with_yolo}
    return None


def _yolo_window_words(seconds: int) -> tuple[str, str]:
    """How long the grant lasts, in English and Arabic."""
    hours = seconds // 3600
    if seconds >= 3600 and seconds % 3600 == 0:
        if hours == 1:
            return "1 hour", "ساعة واحدة"
        if hours == 2:
            return "2 hours", "ساعتان"
        if hours <= 10:
            return f"{hours} hours", f"{hours} ساعات"
        return f"{hours} hours", f"{hours} ساعة"
    minutes = max(1, seconds // 60)
    if minutes == 1:
        return "1 minute", "دقيقة واحدة"
    if minutes == 2:
        return "2 minutes", "دقيقتان"
    if minutes <= 10:
        return f"{minutes} minutes", f"{minutes} دقائق"
    return f"{minutes} minutes", f"{minutes} دقيقة"


def _enable(
    thread_id: str,
    *,
    actor: str,
    preset: str,
    with_yolo: bool,
    user_text: str,
) -> CapacityCommandResult:
    from kazma_core.agent.task_preset import preset_status_reply, set_chat_preset
    from kazma_core.language_lock import in_their_language
    from kazma_core.safety.yolo import YoloDisabledError, enable_yolo

    chosen = set_chat_preset(thread_id, preset, actor=actor)
    yolo_blocked = False
    yolo_note = ""
    if with_yolo:
        try:
            from kazma_core.agent.task_runtime_config import get_task_budget

            window = int(get_task_budget(chosen)["max_active_s"])
            enable_yolo(thread_id, actor=actor, ttl_seconds=window)
            en_len, ar_len = _yolo_window_words(window)
            yolo_note = "\n" + in_their_language(
                user_text,
                f"YOLO is on for {en_len}. Danger tools run without approval until then, "
                "or until `/yolo off`.",
                f"YOLO مفعّل لمدة {ar_len}. الأدوات الخطرة تعمل بلا موافقة حتى ذلك، "
                "أو حتى `/yolo off`.",
            )
        except YoloDisabledError as yde:
            yolo_blocked = True
            yolo_note = "\n" + in_their_language(
                user_text,
                f"YOLO blocked: {yde}. The preset is still {chosen}. Approvals stay on.",
                f"YOLO مرفوض: {yde}. الإعداد ما زال {chosen}. الموافقات تبقى.",
            )
        except Exception:
            logger.exception("[capacity] enable_yolo failed thread=%s", thread_id[:12])
            yolo_note = "\n" + in_their_language(
                user_text,
                "Could not enable YOLO. The preset is still on.",
                "تعذّر تفعيل YOLO. الإعداد ما زال مفعّلًا.",
            )
    reply = preset_status_reply(thread_id, user_text) + yolo_note
    return CapacityCommandResult(
        handled=True,
        action="on",
        reply=reply,
        yolo_blocked=yolo_blocked,
        extra={"preset": chosen},
        **_flags(thread_id),
    )


def _help_text() -> str:
    return (
        "Usage:\n"
        "  `/long` · `/long on` · `/long mission` · `/mission` — Long budget for the next task\n"
        "  `/unrestricted` — Unrestricted budget, and YOLO\n"
        "  `/long yolo` — Long budget and YOLO\n"
        "  `/long off` — back to Standard (approvals unchanged)\n"
        "  `/unrestricted off` — Standard, and YOLO off\n"
        "  `/long status` — the preset and its budget numbers"
    )
