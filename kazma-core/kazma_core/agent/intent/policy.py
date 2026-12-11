"""Policy — the ONLY place that sets route=execute.

Execute allowlist is job-starters only ({research_deep}). Document
generation is constrain so writes go through tool_worker + HITL.

An execute route ends the turn with the handler's answer, so it is taken
only when the handler does the WHOLE ask: never for a message with several
asks (2026-12-06: a seven-step long task was cut to its first step by the
research shortcut). The research-then-document composer is gone with that
rule: it started the research in the background and ended the turn with
the document never made.
"""
from __future__ import annotations

import logging
from typing import Any

from kazma_core.agent.intent.heuristics import has_several_asks
from kazma_core.agent.intent.types import (
    EXECUTE_MIN,
    ActKind,
    EntitySet,
    IntentAct,
    RouteKind,
)

__all__ = ["decide"]

logger = logging.getLogger(__name__)

# Execute only starts background jobs that already go through tools.
# document_generate is CONSTRAIN — writes must run in tool_worker so HITL
# interrupt() can fire (supervisor_node cannot pause for approval).
_PHASE_EXECUTE_ALLOWLIST: frozenset[str] = frozenset({
    ActKind.RESEARCH_DEEP,
})

_SOFT_KINDS = frozenset({
    ActKind.RESEARCH,
    ActKind.RESEARCH_DEEP,
    ActKind.SWARM,
    ActKind.DOCUMENT_GENERATE,
    ActKind.DOCUMENT_INTEL,
    ActKind.FILE_MGMT,
    ActKind.CODE_EXEC,
    ActKind.REMIND,
    ActKind.ANALYSIS,
})


def _plan_note_for(kind: str, slots: dict, entities: EntitySet) -> str:
    """Generate an INTENT ENGINE constrain plan note."""
    if kind == ActKind.RESEARCH_DEEP:
        return (
            "INTENT ENGINE: Deep research detected. Use `run_research_pipeline` "
            "once for a thorough multi-source report. Do not claim thorough "
            "research from snippets alone."
        )
    if kind == ActKind.RESEARCH:
        return (
            "INTENT ENGINE: Use at least 2 `web_search` calls plus `read_url_to_file` "
            "for depth. Do not claim thorough research from snippets."
        )
    if kind == ActKind.DOCUMENT_GENERATE:
        fmt = slots.get("format", "pdf")
        if entities.unresolved:
            return (
                f"INTENT ENGINE: Document generation ({fmt}) needs a source file. "
                "Ask the user which file to reproduce, or use the content they "
                "provided in their message."
            )
        if entities.files:
            fn = entities.files[0].filename
            return (
                f"INTENT ENGINE: Call `file_read` on {fn}, write structured markdown "
                f"via `file_write`, then `generate_{fmt}` with `markdown_path`. "
                "Do NOT write a Python PDF script."
            )
        return (
            f"INTENT ENGINE: Write the content to a markdown file via `file_write`, "
            f"then `generate_{fmt}` with `markdown_path`. Do NOT write Python code "
            "to build the document manually."
        )
    if kind == ActKind.SWARM:
        return (
            "INTENT ENGINE: If the user asked for parallel workers, dispatch via "
            "the swarm tools. Do not invent workers. Do not skip HITL."
        )
    if kind == ActKind.CODE_EXEC:
        return (
            "INTENT ENGINE: Prefer `file_apply_patch_set` (verify=true) for edits "
            "to existing files; `file_write` only for new files. The patch-set tool "
            "runs nearby pytest after apply — if TESTS FAILED, patch again. Do not "
            "rewrite whole files. Do not skip HITL. Stop when TESTS PASSED. "
            "Use `python_exec` only for short scripts."
        )
    if kind == ActKind.FILE_MGMT:
        return (
            "INTENT ENGINE: Use `file_list` to see what exists. Prefer "
            "`file_apply_patch_set` for multi-file edits. Confirm before bulk deletions."
        )
    if kind == ActKind.ANALYSIS:
        return (
            "INTENT ENGINE: Use `python_exec` with pandas/matplotlib for data "
            "analysis and charting. Save outputs via `file_write`."
        )
    if kind == ActKind.REMIND:
        return (
            "INTENT ENGINE: Use the `schedule_task` tool to set a reminder. "
            "Confirm the date/time with the user before scheduling."
        )
    if kind == ActKind.DOCUMENT_INTEL:
        return (
            "INTENT ENGINE: Use document_* tools (import, read, index, search) "
            "for ingestion and redaction. A document the person uploaded is read "
            "with document_read by its document_id (the turn's documents note, or "
            "document_status with no ids, lists them): never search folders for it. "
            "Do not send the user to a page."
        )
    return f"INTENT ENGINE: {kind} act detected."


def _multi_act_plan_note(acts: tuple[IntentAct, ...]) -> str:
    """Plan note for multi-act turns."""
    parts = []
    for i, a in enumerate(sorted(acts, key=lambda x: -x.confidence), 1):
        if a.kind == ActKind.GENERAL:
            continue
        if a.kind == ActKind.RESEARCH_DEEP:
            parts.append(f"{i}) Run research (`run_research_pipeline` if deep)")
        elif a.kind == ActKind.RESEARCH:
            parts.append(f"{i}) Use `web_search` + `read_url_to_file` for research")
        elif a.kind == ActKind.DOCUMENT_GENERATE:
            fmt = a.slots.get("format", "pdf")
            parts.append(f"{i}) Generate a {fmt.upper()} from the report via `generate_{fmt}(markdown_path=...)`")
        elif a.kind == ActKind.SWARM:
            parts.append(f"{i}) Dispatch swarm workers for the parallel part")
        else:
            parts.append(f"{i}) {a.kind}")
    return "INTENT ENGINE: " + " ".join(parts)


def _asked_acts(
    acts: tuple[IntentAct, ...], first_pass_acts: tuple[IntentAct, ...],
) -> tuple[IntentAct, ...]:
    """Every kind of work found, by this decision's acts or the first pass.

    The first pass reads the WHOLE message; the model's refinement reads its
    first 500 characters and may keep one act of several (the 2026-12-06
    long task: the first pass found research, a document, swarm workers and
    a reminder; the refinement kept research alone).
    """
    seen: dict[str, IntentAct] = {}
    for a in (*acts, *first_pass_acts):
        # Research and deep research are one piece of work at two depths:
        # the first pass's "research" refined to "research_deep" is one ask.
        kind = ActKind.RESEARCH_DEEP if a.kind == ActKind.RESEARCH else a.kind
        if a.kind != ActKind.GENERAL and kind not in seen:
            seen[kind] = a
    return tuple(seen.values())


def _several_asks_plan_note(acts: tuple[IntentAct, ...]) -> str:
    """The plan for a message with several asks: every step, in this turn."""
    return (
        _multi_act_plan_note(acts)
        + " The message asks for several things: do every one of them in this"
        " turn, in the order asked. `run_research_pipeline` waits for its report,"
        " so the steps after it use the report."
    )


def decide(
    *,
    focus: str,
    acts: tuple[IntentAct, ...],
    entities: EntitySet,
    registry: Any,
    request: str = "",
    first_pass_acts: tuple[IntentAct, ...] = (),
) -> tuple[RouteKind, str | None, str, str]:
    """Returns (route, handler_name, reason, plan_note).

    *request* is the user's whole message and *first_pass_acts* the acts the
    heuristics found on it before any model refinement; every caller passes
    both (``tests/test_intent_several_asks.py`` reads the callers).
    """
    from kazma_core.agent.intent.config import intent_engine_enabled, intent_execute_enabled

    # 1. Engine disabled
    if not intent_engine_enabled():
        return RouteKind.LOOP, None, "engine_disabled", ""

    # 2. Focus gates — never execute on continue/cleanup/shift (S2-1 split:
    #    explicit and inferred pivots both loop — neither executes handlers)
    if focus in ("continue", "cleanup", "shift", "shift_explicit", "shift_inferred"):
        return RouteKind.LOOP, None, f"focus_{focus}", ""

    # 3. Drop GENERAL acts; if none left → loop
    non_general = tuple(a for a in acts if a.kind != ActKind.GENERAL)
    if not non_general:
        return RouteKind.LOOP, None, "no_act", ""

    # 4. Several asks: the normal loop does them all. No shortcut that ends
    #    the turn answers a message asking for more than that shortcut does.
    #    The plan names this decision's own acts: an act only the first
    #    pass saw may be one the refinement rightly dropped; the message
    #    itself is in front of the model.
    if len(non_general) > 1:
        return RouteKind.CONSTRAIN, None, "multi_act", _several_asks_plan_note(non_general)
    #    (Not focus "multi_part": that is memory work's cue, "job" or "github"
    #    in the text, and "deep research the job market" is one ask.)
    if len(_asked_acts(non_general, first_pass_acts)) > 1 or has_several_asks(request):
        return RouteKind.CONSTRAIN, None, "several_asks", _several_asks_plan_note(non_general)

    # 5. Unresolved/ambiguous entities → constrain
    if entities.unresolved or entities.ambiguous:
        primary = max(non_general, key=lambda a: a.confidence)
        note = _plan_note_for(primary.kind, primary.slots, entities)
        reason = "unresolved" if entities.unresolved else "ambiguous"
        return RouteKind.CONSTRAIN, None, reason, note

    # 6. Primary act
    primary = max(non_general, key=lambda a: a.confidence)

    # 7. Execute disabled → constrain
    if not intent_execute_enabled():
        if primary.kind in _SOFT_KINDS:
            return RouteKind.CONSTRAIN, None, "execute_disabled", _plan_note_for(primary.kind, primary.slots, entities)
        return RouteKind.LOOP, None, "execute_disabled", ""

    # 8. Confidence below threshold
    if primary.confidence < EXECUTE_MIN:
        if primary.kind in _SOFT_KINDS:
            return RouteKind.CONSTRAIN, None, "low_confidence", _plan_note_for(primary.kind, primary.slots, entities)
        return RouteKind.LOOP, None, "low_confidence", ""

    # 9. No handler
    handler = registry.get_for_act(primary.kind)
    if handler is None:
        if primary.kind in _SOFT_KINDS:
            return RouteKind.CONSTRAIN, None, "no_handler", _plan_note_for(primary.kind, primary.slots, entities)
        return RouteKind.LOOP, None, "no_handler", ""

    # 10. Required slots
    slot_sources = {**primary.slots}
    if entities.files:
        slot_sources["source_file"] = entities.files[0].path
    for req in handler.required_slots:
        if req not in slot_sources:
            return RouteKind.CONSTRAIN, None, "missing_slot", _plan_note_for(primary.kind, primary.slots, entities)

    # 11. Unsafe handler
    if handler.mutating and not handler.uses_execute:
        return RouteKind.LOOP, None, "handler_unsafe", ""

    # 12. No execute shortcut. A clear ask still gets its plan note and the
    #     turn runs in the loop. A handler used to end the turn here.
    if primary.kind not in _PHASE_EXECUTE_ALLOWLIST:
        if primary.kind in _SOFT_KINDS:
            return RouteKind.CONSTRAIN, None, "phase_allowlist", _plan_note_for(primary.kind, primary.slots, entities)
        return RouteKind.LOOP, None, "phase_allowlist", ""

    return RouteKind.CONSTRAIN, None, "no_shortcut", _plan_note_for(primary.kind, primary.slots, entities)
