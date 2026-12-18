"""What a person is told when a step's effect is unknown (2026-12).

A step whose effect is unknown -- dispatched, then a timeout, a failure after
it started, a result that could not be saved, an earlier attempt never
confirmed -- ends its turn without being repeated (§30 G). The turn ended on
a note for the record ("The dispatch failed without a durable result...
This call must not be repeated"), in English whatever the person wrote:
live on 30 Nov a blocked browser fetch ended a turn with only that warning.

:func:`unknown_outcome_answer` is the one answer every path ends on: what was
tried (the tool and its target, shown as a card shows it), why the outcome is
not known, that it was not run again, how to check (by the tool's effect:
a file, a send, a command, an account, a schedule, a setting, memory, work it
started), and that the person may ask again -- in the language of the
message it answers (``language_lock.in_their_language``). A step withheld
before it was dispatched says that nothing was done. The words are the
catalog's (``task.unknown_outcome.*``, English and Arabic).

The answer never retries and never asks the model to: it is the turn's last
word, and the effect journal still refuses a repeat of the same call.

How to check is said the same way wherever an outcome is not known
(2026-12): :func:`check_line` is the sentence for a step already named
(the long task's question after a restart), :func:`step_check` names the
step first (a call whose chat went away after it started:
``runs.text.gate_fate_word``). ``tests/test_unknown_outcome_says_how_to_check.py``
reads the catalog: every entry that says an outcome is not known says how
to check, in its own words or through these.
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["CHECKS", "check_line", "step_check", "step_target", "unknown_outcome_answer"]

#: The longest target an answer shows, in characters.
_TARGET_MAX = 80

#: Arguments that name what a call acts on, the first present one shown.
_TARGET_FIELDS = (
    "url", "path", "file_path", "target_path", "to", "recipient", "recipient_id", "target_id",
    "channel", "command", "code", "repo", "users", "login", "name", "title", "query",
)

#: Effect (``side_effects.EffectKind`` value) -> how the person checks it
#: (catalog ``task.unknown_outcome.check.<key>``). Every other effect: "other".
CHECKS: dict[str, str] = {
    "write_fs": "write_fs",
    "outbound": "outbound",
    "exec": "exec",
    "identity": "identity",
    "schedule": "schedule",
    "config": "config",
    "write_memory": "write_memory",
    "delegate": "delegate",
}


def step_target(tool: str, arguments: Any) -> str:
    """What the call acts on, as an approval card may show it: secrets
    hidden, invisible characters marked, one line, bounded. *arguments* is a
    dict or its JSON (a gate row's ``args_json``). "" when no argument names
    it."""
    from kazma_core.security.approval_args import redact_arguments, visible_marks

    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except ValueError:
            return ""
    shown = redact_arguments(tool, arguments if isinstance(arguments, dict) else {})
    if not isinstance(shown, dict):
        return ""
    for field in _TARGET_FIELDS:
        value = shown.get(field)
        if value in (None, "", [], {}):
            continue
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
        text = visible_marks(" ".join(text.split()))[0]
        return text if len(text) <= _TARGET_MAX else text[:_TARGET_MAX] + "…"
    return ""


def _check(tool: str) -> str:
    """The catalog key of how to check *tool*'s effect."""
    from kazma_core.safety.side_effects import get_effect_profile

    try:
        effect = get_effect_profile(str(tool or "")).effect.value
    except (AttributeError, ValueError):
        return "other"
    return CHECKS.get(effect, "other")


def check_line(tool: str, lang: str) -> str:
    """How the person checks whether *tool*'s step happened, in *lang*: one
    catalog sentence by the step's effect (``task.unknown_outcome.check.<key>``),
    for an answer that already names the step."""
    from kazma_ui.i18n import t

    return t(f"task.unknown_outcome.check.{_check(tool)}", lang)


def step_check(tool: str, target: str, lang: str) -> str:
    """:func:`check_line` with the step named first, *target* as
    :func:`step_target` shows it ("The call was file_write (report.md). To
    check, ..."), for an answer that does not name it. With no tool, only
    the sentence for any step."""
    from kazma_ui.i18n import t

    if not tool:
        return check_line("", lang)
    shown = f" ({target})" if target else ""
    return t("task.unknown_outcome.check_step", lang, tool=tool, target=shown, check=check_line(tool, lang))


def _words(lang: str, tool: str, target: str, kind: str, reason: str, *, held: bool = False) -> str:
    from kazma_ui.i18n import t

    shown = f" ({target})" if target else ""
    name = tool or t("task.unknown_outcome.a_step", lang)
    if kind == "withheld":
        return t("task.unknown_outcome.withheld", lang, tool=name, target=shown)
    cause = t(f"task.unknown_outcome.cause.{kind}", lang)
    said = (t("task.unknown_outcome.reason", lang, reason=reason),) if reason else ()
    return " ".join((
        t("task.unknown_outcome.tried", lang, tool=name, target=shown, cause=cause),
        *said,
        t("task.unknown_outcome.unknown", lang),
        check_line(tool, lang),
        # An action outside asks before it runs again: a card with the
        # answers it takes (effect_journal.repeat_of); a local one is asked
        # for again.
        t("task.unknown_outcome.card_asks" if held else "task.unknown_outcome.ask_again", lang),
    ))


def unknown_outcome_answer(tool: str, arguments: Any, kind: str, *, user_text: str = "",
                           reason: str = "", step_kind: str = "") -> str:
    """The person's answer when *tool*'s effect is unknown for *kind*
    (``effect_journal.OUTCOME_KINDS``), in the language of *user_text* (the
    message the turn answers; both languages, Arabic first, when it says
    none). *reason* is the tool's own safe error line
    (``EffectUncertain.reason``), quoted as it said it.

    A call that reaches outside -- judged with the plan step it served
    (*step_kind*: a command of an ``external`` step sends), the way its
    receipts judge it -- is not run again until the person answers the card
    that asks when it is called again: the answer names that card's three
    answers. A local one is asked for again."""
    from kazma_core import language_lock
    from kazma_core.agent.effect_journal import OUTCOME_KINDS

    from kazma_core.safety.side_effects import Reach, reach

    kind = kind if kind in OUTCOME_KINDS else "dispatch"
    target = step_target(tool, arguments)
    line = " ".join(str(reason or "").split())[:300].rstrip(" .")
    held = kind != "withheld" and reach(tool, step_kind=step_kind, arguments=arguments) == Reach.OUTSIDE
    return language_lock.in_their_language(
        user_text, _words("en", tool, target, kind, line, held=held),
        _words("ar", tool, target, kind, line, held=held))
