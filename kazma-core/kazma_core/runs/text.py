"""Runs and incidents as text: ``/runs`` on every surface and the agent's tools.

One wording, in English and Arabic (the web chat answers in the page's
language; the chat apps' replies are English, AGENTS.md "UI Conventions").
A run's title and failure reason are its own data (a prompt, a file name, an
error text): the agent's tools fence them (``fence_untrusted``), the chat
replies show them as they are.
"""

from __future__ import annotations

import time
from typing import Any

from kazma_core.runs.contract import ACTIVE_STATES, Run, RunState, Verdict
from kazma_core.runs.kinds import KINDS

__all__ = ["ago", "attention", "describe_run", "ended_word", "format_listing", "gate_fate_word", "state_word"]

_STATE: dict[str, tuple[str, str]] = {
    RunState.QUEUED: ("Queued", "في الانتظار"),
    RunState.RUNNING: ("Running", "قيد التنفيذ"),
    RunState.WAITING_HUMAN: ("Waiting for you", "بانتظارك"),
    RunState.STALLED: ("Stalled", "متوقف بلا تقدم"),
    RunState.SLOW: ("Slow", "بطيء"),
    RunState.FAILED: ("Failed", "فشل"),
    RunState.DONE: ("Done", "اكتمل"),
    RunState.CANCELLED: ("Cancelled", "أُلغي"),
    RunState.UNKNOWN: ("Outcome unknown", "النتيجة غير معروفة"),
}
_DEAD = ("Stuck: nothing is running it", "عالق: لا شيء يشغّله")
_ICON = {
    RunState.STALLED: "⚠️", RunState.FAILED: "❌", RunState.UNKNOWN: "❓",
    RunState.WAITING_HUMAN: "✋", RunState.SLOW: "🐢", RunState.RUNNING: "▶️",
    RunState.QUEUED: "⏳", RunState.DONE: "✅", RunState.CANCELLED: "⏹️",
}
_WORDS = {
    "header": ("Running work", "الأعمال الجارية"),
    "none": ("Nothing is running, and nothing needs attention.", "لا يوجد عمل جارٍ ولا شيء يحتاج انتباهك."),
    "attention": ("need attention", "تحتاج انتباهك"),
    "active": ("active", "جارية"),
    "unreadable": ("Could not read", "تعذّرت قراءة"),
    "no_progress": ("no progress for", "بلا تقدم منذ"),
    "progress": ("last progress", "آخر تقدم"),
    "actions": ("Actions", "الإجراءات"),
    "page": ("Page", "الصفحة"),
    "effects_unknown": ("Its effects are unknown: check before you retry.",
                        "آثاره غير معروفة: تحقّق قبل إعادة المحاولة."),
    "more": ("Show one: /runs show <id>. Everything from the last day: /runs all.",
             "لعرض واحد: /runs show <id>. كل ما جرى خلال يوم: /runs all."),
    "more_all": ("Show one: /runs show <id>.", "لعرض واحد: /runs show <id>."),
    "finished": ("Finished in the last day:", "انتهى خلال آخر يوم:"),
    "handled": ("dealt with", "تم التعامل معه"),
}
_ACTION = {
    "cancel": ("Cancel", "إلغاء"), "retry": ("Retry", "إعادة المحاولة"),
    "retry_checked": ("Retry (I checked its effects)", "إعادة المحاولة (تحقّقت من آثاره)"),
    "close": ("Close the turn", "إغلاق الدورة"), "dismiss": ("Dismiss", "تجاهل"),
    "continue": ("Continue", "متابعة"),
    "diagnose": ("Ask Kazma to diagnose", "اطلب من كازما التشخيص"),
}


def _w(pair: tuple[str, str], lang: str) -> str:
    return pair[1] if lang == "ar" else pair[0]


def ago(seconds: float, lang: str = "en") -> str:
    """``12 min`` / ``3 h`` / ``40 s`` (Latin digits in both languages)."""
    s = max(0, int(seconds))
    if s < 90:
        return f"{s} {'ث' if lang == 'ar' else 's'}"
    if s < 90 * 60:
        return f"{s // 60} {'د' if lang == 'ar' else 'min'}"
    return f"{s // 3600} {'س' if lang == 'ar' else 'h'}"


def state_word(run: Run, lang: str = "en") -> str:
    if run.verdict == Verdict.DEAD:
        spec = KINDS.get(run.kind)
        said = _catalog(spec.dead_key, lang) if spec is not None and spec.dead_key else ""
        return said or _w(_DEAD, lang)
    return _w(_STATE.get(run.state, _STATE[RunState.UNKNOWN]), lang)


def _catalog(key: str, lang: str) -> str:
    """*key* in *lang* from the UI's catalog; "" where the catalog is not
    installed or has no such key."""
    try:
        from kazma_ui.i18n import TRANSLATIONS, t
    except ImportError:
        return ""
    return t(key, lang) if key in TRANSLATIONS else ""


def action_word(action: str, lang: str = "en") -> str:
    return _w(_ACTION.get(action, (action, action)), lang)


def gate_fate_word(fate: str, lang: str = "en", tool: str = "", target: str = "") -> str:
    """What became of an approval whose chat went away (*fate*,
    ``hitl_gates.CHAT_GONE_FATES``), in *lang*, from the UI's catalog
    (``runs.gate_fate.<fate>``): the one wording of every reader -- Running
    work, the gate's own record, a chat app's late press. A call that had
    started (``cut``: whether it ran is not known) is named, *tool* on
    *target* (``unknown_outcome.step_target``), with how to check it
    (``unknown_outcome.step_check``; it said neither, 2026-12). No closing
    stop: a reader's sentence ends it."""
    from kazma_ui.i18n import t

    said = t(f"runs.gate_fate.{fate}", lang)
    if fate != "cut":
        return said
    from kazma_core.agent.unknown_outcome import step_check

    return f"{said}. {step_check(tool, target, lang).rstrip('.')}"


def ended_word(reason: str, lang: str = "en", gate: str = "", tool: str = "", target: str = "") -> str:
    """Why a run ended (its ``ended_reason``) and what became of the
    approval it waited on (its ``ended_gate``, on *tool* and *target*:
    :func:`gate_fate_word`), in *lang*, from the UI's catalog
    (``runs.ended.<reason>``); the codes themselves where the catalog is
    not installed (codes a page can word)."""
    if not reason:
        return ""
    try:
        from kazma_ui.i18n import t
    except ImportError:
        return f"{reason} ({gate})" if gate else reason
    said = t(f"runs.ended.{reason}", lang)
    if not gate:
        return said
    return f"{said}{'؛' if lang == 'ar' else ';'} {gate_fate_word(gate, lang, tool, target)}"


def attention(run: Run) -> bool:
    """Whether the run needs the owner: stalled, stuck, failed or unknown,
    and not already decided about (a retried or dismissed failure stays
    listed under ``/runs all``)."""
    return run.state in (RunState.STALLED, RunState.FAILED, RunState.UNKNOWN) and not run.handled


def _line(run: Run, now: float, lang: str) -> str:
    spec = KINDS.get(run.kind)
    label = (spec.label_ar if lang == "ar" else spec.label) if spec else run.kind
    parts = [f"{_ICON.get(run.state, '•')} {label}: {run.title}", state_word(run, lang)]
    last = run.progress_at or run.started_at
    if run.state == RunState.STALLED and last:
        parts.append(f"{_w(_WORDS['no_progress'], lang)} {ago(now - last, lang)}")
    elif run.state == RunState.FAILED and run.detail:
        # A failed run's reason, never its last step ("task_completed").
        parts.append(run.detail)
    elif run.ended_reason and run.state not in ACTIVE_STATES:
        # What ended it from outside: "The chat was deleted".
        parts.append(ended_word(run.ended_reason, lang, run.ended_gate, run.ended_tool, run.ended_target))
    elif run.progress_note and run.state in ACTIVE_STATES:
        parts.append(run.progress_note)
    if run.handled:
        parts.append(_w(_WORDS["handled"], lang))
    # In backticks: chat apps read ``_`` as italics ("swarmtask:").
    parts.append(f"`{run.run_id}`")
    return " · ".join(parts)


#: Run lines one ``/runs`` answer shows (a chat message stays readable).
_MAX_LINES = 40


def format_listing(runs: list[Run], errors: dict[str, str], *, lang: str = "en",
                   include_finished: bool = False, now: float | None = None) -> str:
    """The ``/runs`` answer: what needs attention first, then what runs."""
    stamp = time.time() if now is None else now
    needs = [r for r in runs if attention(r)]
    active = [r for r in runs if r.state in ACTIVE_STATES and not attention(r)]
    rest = [r for r in runs if r not in needs and r not in active] if include_finished else []
    lines: list[str] = []
    if needs or active:
        lines.append(f"{_w(_WORDS['header'], lang)} ({len(needs)} {_w(_WORDS['attention'], lang)}, "
                     f"{len(active)} {_w(_WORDS['active'], lang)})")
    else:
        lines.append(_w(_WORDS["none"], lang))
    shown = 0
    for group, heading in ((needs + active, ""), (rest, "finished")):
        if not group or shown >= _MAX_LINES:
            continue
        if heading:
            lines += ["", _w(_WORDS[heading], lang)]
        group = group[:_MAX_LINES - shown]
        lines += [_line(r, stamp, lang) for r in group]
        shown += len(group)
    for kind, reason in sorted(errors.items()):
        spec = KINDS.get(kind)
        label = (spec.label_ar if lang == "ar" else spec.label) if spec else kind
        lines.append(f"⚠️ {_w(_WORDS['unreadable'], lang)}: {label} ({reason})")
    if runs:
        # Already the whole day: no hint to ask for it.
        lines += ["", _w(_WORDS["more_all" if include_finished else "more"], lang)]
    return "\n".join(lines)


def describe_run(run: Run, *, lang: str = "en", now: float | None = None,
                 incident: dict[str, Any] | None = None) -> str:
    """One run in detail: ``/runs show`` and the ``run_status`` tool."""
    stamp = time.time() if now is None else now
    lines = [_line(run, stamp, lang)]
    last = run.progress_at or run.started_at
    if last:
        lines.append(f"{_w(_WORDS['progress'], lang)}: {ago(stamp - last, lang)}")
    if run.detail and run.state != RunState.FAILED:  # a failed run's line holds it
        lines.append(run.detail)
    if run.effects == "unknown":
        lines.append(_w(_WORDS["effects_unknown"], lang))
    offered = list(run.actions)
    if incident is not None:
        offered += [a for a in incident.get("actions", []) if a not in offered]
    if offered:
        lines.append(f"{_w(_WORDS['actions'], lang)}: " + ", ".join(action_word(a, lang) for a in offered))
    if run.link:
        lines.append(f"{_w(_WORDS['page'], lang)}: {run.link}")
    return "\n".join(lines)
