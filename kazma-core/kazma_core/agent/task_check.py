"""``TASK_CHECK`` graph node — deterministic task completion & evidence gate.

Sits on every edge from ``SUPERVISOR`` and ``TOOL_WORKER`` to ``RESPOND``
(Spec section 4). When ``agent.task_runtime.enabled`` is off, returns
``{"next_node": NodeName.RESPOND}`` immediately without touching state or DB.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

from kazma_core.agent import task_runtime_config
from kazma_core.agent.state import NodeName, SupervisorState
from kazma_core.agent.task_ledger import (
    MAX_EVIDENCE_SUMMARY_CHARS,
    LedgerStep,
    TaskLedger,
    format_ledger_block,
    get_ledger_store,
)
from kazma_core.turn_notes import note_kind

logger = logging.getLogger(__name__)

__all__ = [
    "apply_read_only_answer",
    "format_stopped_task_summary",
    "format_unpriced_calls_note",
    "task_check_node",
]

_STOP_CAUSES = frozenset({"max_iter", "breaker", "budget", "failed", "terminal", "cancelled"})
_MAX_SYNTHESIS_STEPS = 2
#: A synthesis claim's least output. 200 refused a real three-sentence
#: summary (105 characters) and the task stopped (live burn-in, 2026-12-09);
#: a bare "done" is still refused.
_MIN_SYNTHESIS_CHARS = 60
_MAX_NO_PROGRESS = 3

_YES_RE = re.compile(
    r"^(?:yes|y|yeah|yep|keep(?: it)?(?: read[ -]?only)?|read[ -]?only|stay read[ -]?only|"
    r"نعم|أجل|اجل|اي|إي|ايه|خله|خليه|للقراءة فقط|للقراءه فقط)[.!؟?]*$",
    re.IGNORECASE,
)
_NO_RE = re.compile(
    r"^(?:no|n|nope|allow(?: writes?)?|unlock|go ahead|write|do it|"
    r"لا|اسمح|عدّل|عدل|اكتب|نفذ|نفّذ)[.!؟?]*$",
    re.IGNORECASE,
)


def _task_under_step_budget(ledger: TaskLedger | None) -> bool:
    """True when *ledger* is a live task that has not spent its steps.

    Settings ``max_iterations`` is not a stop while this is true. The
    task's own ``max_steps`` is the stop, in :func:`_budget_exceeded_reason`.
    """
    if ledger is None or not ledger.task_id or ledger.task_state in ("done", "stopped", "failed"):
        return False
    max_steps = int((ledger.budget or {}).get("max_steps") or 0)
    if max_steps <= 0:
        return False
    return int((ledger.spend or {}).get("steps") or 0) < max_steps


def _is_arabic_text(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06FF" for ch in str(text or ""))


def _latest_user_message(messages: list[dict[str, Any]]) -> str:
    """The person's latest message (``plan_fence.latest_person_text``)."""
    from kazma_core.agent.plan_fence import latest_person_text

    return latest_person_text(messages).strip()


def _latest_assistant_message(messages: list[dict[str, Any]]) -> str:
    for msg in reversed(messages or []):
        if isinstance(msg, dict) and msg.get("role") == "assistant":
            return str(msg.get("content") or "").strip()
    return ""


def _ends_with_question(text: str) -> bool:
    stripped = str(text or "").rstrip()
    return stripped.endswith("?") or stripped.endswith("؟")


def _resolve_exit_cause(state: dict[str, Any], *, ignore_settings_cap: bool = False) -> str:
    """Derive the canonical ``exit_cause`` from *state*.

    Honors explicit router/node ``exit_cause`` first, then failure/budget/breaker
    flags, and only infers ``model_done`` when the model actually ended with an
    assistant message carrying no tool calls (or ``force_synthesis``).
    """
    explicit = str(state.get("exit_cause") or "").strip().lower()
    if explicit in _STOP_CAUSES or explicit in ("model_done", "claim_check"):
        return explicit
    if state.get("turn_failed"):
        return "failed"
    if state.get("turn_budget_stopped"):
        return "budget"
    if state.get("circuit_breaker_tripped") or int(state.get("consecutive_tool_failures", 0) or 0) >= 3:
        return "breaker"
    for tr in state.get("tool_calls_done") or []:
        if isinstance(tr, dict) and tr.get("outcome") == "terminal":
            return "terminal"
    if not ignore_settings_cap:
        iteration = int(state.get("iteration", 0) or 0)
        max_iter = int(state.get("max_iterations", 15) or 15)
        if iteration >= max_iter:
            return "max_iter"
    if state.get("force_synthesis"):
        return "model_done"
    # Infer model_done ONLY when the latest non-system message is an assistant
    # reply without tool calls (or messages is empty in unit tests).
    msgs = [m for m in (state.get("messages") or []) if isinstance(m, dict) and m.get("role") != "system"]
    if msgs:
        last = msgs[-1]
        if last.get("role") == "assistant" and not last.get("tool_calls"):
            return "model_done"
        if last.get("role") == "assistant" and last.get("tool_calls"):
            return "max_iter"
        if last.get("role") == "tool":
            return "terminal"
    return "model_done"


def _collect_tool_results(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Map ``tool_call_id -> ToolResult dict`` from state."""
    out: dict[str, dict[str, Any]] = dict(state.get("task_proofs") or {})
    raw_map = state.get("tool_results")
    if isinstance(raw_map, dict):
        for cid, tr in raw_map.items():
            if isinstance(tr, dict):
                out[str(cid)] = tr
    for tr in state.get("tool_calls_done") or []:
        if isinstance(tr, dict) and tr.get("tool_call_id"):
            out[str(tr["tool_call_id"])] = tr
    return out


def _is_successful_tool_result(tr: dict[str, Any]) -> bool:
    if tr.get("is_error") or tr.get("effect_uncertain"):
        return False
    if tr.get("refused"):
        return False
    outcome = str(tr.get("outcome") or "").strip().lower()
    if outcome in ("hard", "terminal", "refused", "user_deny", "policy"):
        return False
    from kazma_core.safety.prompt_fence import outside_fences

    # The tool's own words: a file or page it read may quote the name
    # (tool_loop_breaker.classify_tool_result, live burn-in, 2026-12-09).
    content = outside_fences(str(tr.get("content") or ""))
    if content.startswith("Error:") or "RefusedBeforeEffect" in content:
        return False
    return True


_LEADING_NAME = re.compile(r"[a-z_][a-z0-9_]*")


def _planned_this_turn(messages: list[dict[str, Any]]) -> bool:
    """Whether the model called ``task_plan`` in the running turn.

    A task that finished in this turn leaves no active record, and the
    no-plan bounce read that as "no plan": the model, told to plan a task it
    had just finished, answered a second time that all its steps were done
    (live burn-in, 2026-12-09).
    """
    from kazma_core.agent.plan_fence import running_turn

    for m in running_turn(messages):
        if not isinstance(m, dict):
            continue
        for tc in m.get("tool_calls") or []:
            if isinstance(tc, dict) and str((tc.get("function") or {}).get("name") or tc.get("name") or "") == "task_plan":
                return True
    return False


async def _save_ledger(ledger: TaskLedger) -> bool:
    """Save the task's record and redraw its plan card. Every save of the
    check comes here: it marks steps done when it verifies them, and only the
    plan tool's own saves redrew the card, so a finished task showed its
    first step still running (live burn-in, 2026-12-09).

    False when the store refused it: the task was forgotten, stopped or
    aborted after the check read it (``TaskLedgerStore.save``). The caller
    then ends the check with :func:`_gone_meanwhile` -- it never routes on
    the copy it read, whose goal and steps went back into the prompt as the
    task note when the record had been forgotten (2026-12)."""
    saved = bool(await asyncio.to_thread(get_ledger_store().save, ledger))
    from kazma_core.agent.plan_card import notify_plan

    notify_plan(ledger.thread_id)
    return saved


async def _steers_that_came(ledger: TaskLedger) -> list[str] | None:
    """Save what the check verified, then take the messages waiting in the
    task's inbox (``TaskLedgerStore.take_steers``, one transaction): the
    turn reads them before the task may end. None when the save was refused
    (the task was forgotten or stopped meanwhile: :func:`_gone_meanwhile`)."""
    if not await _save_ledger(ledger):
        return None
    store = get_ledger_store()
    return await asyncio.to_thread(store.take_steers, ledger.thread_id, ledger.task_id)


def _gone_meanwhile(ledger: TaskLedger) -> dict[str, Any]:
    """The check's end when its save was refused (:func:`_save_ledger`):
    the task was forgotten or stopped while the check ran. Nothing of the
    copy it read is said or routed on: the answer goes out."""
    logger.info("[task_check] thread=%s task=%s was forgotten or stopped while it was checked: "
                "nothing written, the turn answers", str(ledger.thread_id)[:12], str(ledger.task_id)[:8])
    return {"next_node": NodeName.RESPOND, "task_check_nudge": False}


def _call_named(name: str, tool_results: dict[str, dict[str, Any]], used: set[str], step: LedgerStep) -> str:
    """The earliest successful call of tool *name* this turn that no step used.

    Models name the tool, not the provider's call id: deepseek-flash closed
    its steps with ``call_id="web_search"``, every claim was "not found" and
    the task stopped with nothing done (live burn-in, 2026-12-09). Each call
    still closes one step.
    """
    want = str(name or "").strip().lower()
    if not want:
        return ""
    # Models also write the name with a label after it, as in
    # "web_search:latest_python_release" or "functions.web_search:0" (live
    # burn-in, 2026-12-09): the leading tool name is what names the call.
    want = want.removeprefix("functions.")
    lead = _LEADING_NAME.match(want)
    want = lead.group(0) if lead else want
    found = [
        (float(tr.get("completed_at") or 0.0), cid)
        for cid, tr in tool_results.items()
        if isinstance(tr, dict) and str(tr.get("name") or "").lower() == want
        and cid not in used and _is_successful_tool_result(tr) and _matches_step(step, tr)
    ]
    return min(found)[1] if found else ""


def target_digest(value: Any) -> str:
    """Compare destinations without copying arguments into the ledger."""
    import hashlib

    target = str(value or "").strip()
    if target.lower().startswith(("http://", "https://")):
        from urllib.parse import urlsplit

        try:
            parts = urlsplit(target)
            target = parts._replace(path=parts.path.removesuffix("/")).geturl()
        except ValueError:
            return hashlib.sha256(target.encode()).hexdigest()  # Compare malformed destinations literally.
    return hashlib.sha256(target.encode()).hexdigest() if target else ""


def _proof_kinds(name: str) -> set[str]:
    """Approval risk and what a successful call proves are different questions."""
    from kazma_core.safety.side_effects import EffectKind, get_effect_profile, is_read_only, write_targets

    if not name or name == "task_plan":
        return set()
    targets = write_targets(name)
    if targets == {"none"} or name in ("browser_navigate", "wait_for_child_run"):
        return {"read"}
    effect = get_effect_profile(name).effect
    kinds = set()
    if ((not targets and is_read_only(name)) or effect in (EffectKind.READ, EffectKind.EXEC)
            or "external:web" in targets):
        kinds.add("read")
    if effect == EffectKind.OUTBOUND or any(t.startswith("external:") for t in targets):
        kinds.add("external")
    mutates = bool(targets) or effect not in (EffectKind.NONE, EffectKind.READ)
    if "workspace" in targets or (mutates and "external" not in kinds):
        kinds.add("write")
    return kinds


def call_targets(arguments: Any, name: str, content: str = "") -> dict[str, str]:
    """Keep a full digest and, for inferred file names only, a leaf digest."""
    from kazma_core.agent.unknown_outcome import _TARGET_FIELDS
    from kazma_core.safety.side_effects import write_targets

    args = arguments if isinstance(arguments, dict) else {}
    fields = ("to", "recipient", "recipient_id", "target_id", "output_path", "output_name",
              "destination", "target_path", "path", "remote", *_TARGET_FIELDS)
    key = next((k for k in fields if args.get(k)), "")
    value = args.get(key)
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    if "workspace" in write_targets(name) and key not in ("path", "target_path", "output_path", "remote"):
        # Generators report the actual exported file, which can differ
        # from the source file, title or suggested output name.
        saved = next((line.strip().removeprefix("Saved to: ") for line in str(content).splitlines()
                      if line.strip().startswith("Saved to: ")), "")
        if saved:
            value, key = saved, "output_path"
        elif name == "convert_document" and key == "file_path":
            return {}
    if not value:
        return {}
    proof = {"target_digest": target_digest(value)}
    if key in ("path", "target_path", "file_path", "output_path", "output_name", "destination"):
        proof["leaf_digest"] = target_digest(str(value).replace("\\", "/").rsplit("/", 1)[-1])
    return proof


def _matches_step(step: LedgerStep, result: dict[str, Any]) -> bool:
    name = str(result.get("name") or "")
    if not name or name == "task_plan" or (step.expected_tool and name != step.expected_tool):
        return False
    if step.kind != "legacy" and step.kind not in _proof_kinds(name):
        return False
    proof = result if result.get("target_digest") else call_targets(
        result.get("arguments"), name, result.get("content", ""))
    if step.target_digest:
        return step.target_digest == proof.get("target_digest")
    # Titles can identify a bare filename, but a directory or address
    # supplied by the planner must still match in full.
    targets = [w.strip(".,،:;()[]<>\"'`") for w in step.title.split()]
    named = [w for w in targets if "@" in w or w.startswith(("https://", "http://"))
             or w.lower().endswith((".md", ".txt", ".pdf", ".docx", ".xlsx", ".pptx", ".json", ".csv", ".py"))]
    if len(named) != 1:
        return True
    return target_digest(named[0]) in (proof.get("target_digest"), proof.get("leaf_digest"))


def _names_created_artifact(ledger: TaskLedger, tool_results: dict[str, dict[str, Any]], out_text: str) -> bool:
    from kazma_core.safety.side_effects import EffectKind, get_effect_profile, write_targets

    # Spec 4.3: an artifact reference only counts when a write/external
    # tool call from THIS task actually created/wrote that artifact.
    created_artifacts: set[str] = set()
    for _tr in tool_results.values():
        if not isinstance(_tr, dict) or not _is_successful_tool_result(_tr):
            continue
        if ledger.task_created_at > 0:
            _ts = _tr.get("completed_at")
            if _ts is None or float(_ts) < float(ledger.task_created_at):
                continue
        _tname = str(_tr.get("name") or "").lower()

        if "workspace" in write_targets(_tname) or get_effect_profile(_tname).effect == EffectKind.WRITE_FS:
            _blob = str(_tr.get("content") or "")
            for _m in re.findall(r"\b[\w\-/\\]+\.(?:md|txt|pdf|docx|xlsx|pptx|json|csv|py)\b", _blob):
                created_artifacts.add(_m.lower())
                created_artifacts.add(_m.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].lower())
    mentioned = re.findall(r"\b[\w\-/\\]+\.(?:md|txt|pdf|docx|xlsx|pptx|json|csv|py)\b", out_text)
    return any(
        m.lower() in created_artifacts or m.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].lower() in created_artifacts
        for m in mentioned
    )


def _verify_pending_claims(
    ledger: TaskLedger,
    state: dict[str, Any],
) -> tuple[bool, list[str]]:
    """Verify every ``pending_claim`` on *ledger*'s steps (Spec section 4.3).

    Returns ``(any_accepted, refusal_notes)``.
    """
    tool_results = _collect_tool_results(state)
    current_iter = int(state.get("iteration", 0) or 0)
    used_call_ids = {
        str(s.evidence.get("call_id"))
        for s in ledger.steps
        if s.status == "done" and isinstance(s.evidence, dict) and s.evidence.get("call_id")
    }
    synthesis_done = sum(1 for s in ledger.steps if s.status == "done" and s.kind == "synthesis")
    any_accepted = False
    refusals: list[str] = []

    for step in ledger.steps:
        if step.status == "done" or not step.pending_claim:
            continue
        claim = dict(step.pending_claim)
        step.pending_claim = {}

        if step.status not in ("running", "pending"):
            refusals.append(
                f"Step {step.id} refused: step is {step.status!r}."
            )
            continue

        if step.kind == "synthesis":
            out_text = str(claim.get("output") or "").strip()
            if synthesis_done >= _MAX_SYNTHESIS_STEPS:
                refusals.append(
                    f"Step {step.id} refused: at most {_MAX_SYNTHESIS_STEPS} synthesis steps allowed per plan."
                )
                continue
            has_created_artifact = _names_created_artifact(ledger, tool_results, out_text)
            tokens = re.findall(r"\w+", out_text.casefold())
            if not has_created_artifact and (len(out_text) < _MIN_SYNTHESIS_CHARS or len(set(tokens)) < 4):
                refusals.append(
                    f"Step {step.id} refused: synthesis output must be at least {_MIN_SYNTHESIS_CHARS} chars or name an artifact created by this task."
                )
                continue
            step.status = "done"
            step.evidence = {
                "call_id": "",
                "tool": "synthesis",
                "summary": f"synthesis completed ({len(out_text)} chars)",
            }
            synthesis_done += 1
            any_accepted = True
            continue

        # read / write / external
        cid = str(claim.get("call_id") or "").strip()
        if not cid:
            refusals.append(f"Step {step.id} refused: missing tool call_id.")
            continue
        if cid not in tool_results:
            cid = _call_named(cid, tool_results, used_call_ids, step) or cid
        if cid in used_call_ids:
            refusals.append(f"Step {step.id} refused: call_id '{cid}' was already used by another step.")
            continue
        tr = tool_results.get(cid)
        if tr is None:
            refusals.append(f"Step {step.id} refused: call_id '{cid}' was not found in this task's tool results.")
            continue
        effect_id = tr.get("effect_id")
        if effect_id and any(s.evidence.get("effect_id") == effect_id for s in ledger.steps):
            refusals.append(f"Step {step.id} refused: that operation was already used by another step.")
            continue
        if not _is_successful_tool_result(tr):
            refusals.append(f"Step {step.id} refused: call_id '{cid}' failed or was refused.")
            continue
        if not _matches_step(step, tr):
            refusals.append(f"Step {step.id} refused: the call does not match the planned operation or target.")
            continue
        tr_iter = tr.get("iteration")
        if tr_iter is None:
            refusals.append(f"Step {step.id} refused: call_id '{cid}' is missing iteration metadata.")
            continue
        # The evidence is a call of THIS turn (the turn's tool results start
        # empty), used once. When it ran does not matter: a model that searched
        # first and planned after, or ran its steps side by side, had every
        # claim refused as "before the step opened" or "before this task was
        # created", and the breaker stopped the task (live burn-in, 2026-12-09).

        tool_name = str(tr.get("name") or "tool")
        # Spec 4.3: never store raw tool output as evidence summary.
        step.status = "done"
        step.evidence = {
            "call_id": cid,
            "tool": tool_name,
            "summary": f"{tool_name} succeeded (iter {int(tr_iter)})"[:MAX_EVIDENCE_SUMMARY_CHARS],
        }
        if effect_id:
            step.evidence["effect_id"] = effect_id
        used_call_ids.add(cid)
        any_accepted = True

    if any_accepted and not any(s.status == "running" for s in ledger.steps):
        for nxt in ledger.steps:
            if nxt.status == "pending":
                nxt.status = "running"
                nxt.opened_at_iter = current_iter
                ledger.declare_next(nxt.title)
                break

    return any_accepted, refusals


#: A task the person's "no" ended (:func:`_check_live_task`):
#: ``declined:<tool>[,<tool>...]``, the tools they declined in its turn.
DECLINED = "declined"


def _declined_calls(state: dict[str, Any]) -> list[tuple[int, str, str]]:
    """This turn's calls the person declined on their approval card,
    ``(iteration, call_id, tool)`` in the order they were asked. The tool
    worker's own class of the result (``classify_tool_result``): a call
    whose approval expired unanswered is ``terminal``, never a decline."""
    from kazma_core.agent.tool_loop_breaker import ToolOutcome, classify_tool_result

    found = [
        (int(tr.get("iteration") or 0), cid, str(tr.get("name") or "tool"))
        for cid, tr in _collect_tool_results(state).items()
        if classify_tool_result(tr) == ToolOutcome.USER_DENY
    ]
    return sorted(found)


def _block_declined_steps(ledger: TaskLedger, state: dict[str, Any]) -> bool:
    """A call the person declined blocks the step it was asked for: the
    running step that needs a tool and opened at or before the call. The
    step had only that call; nothing closes it, and the check sent the
    model back for it until the task stopped "no_progress" with the step
    still running under a finished turn (live 2026-12-15). Each declined
    call blocks one step once (its id is the step's evidence)."""
    accounted = {
        str(s.evidence.get("declined_call"))
        for s in ledger.steps
        if isinstance(s.evidence, dict) and s.evidence.get("declined_call")
    }
    blocked = False
    for iteration, cid, tool in _declined_calls(state):
        if cid in accounted:
            continue
        step = next((s for s in ledger.steps if s.status == "running"), None)
        if step is None or step.kind == "synthesis" or int(step.opened_at_iter or 0) > iteration:
            continue
        step.status = "blocked"
        step.settled_by_user = True
        step.blocked_reason = f"the person declined {tool}"
        step.evidence = {"declined_call": cid, "tool": tool}
        step.pending_claim = {}
        accounted.add(cid)
        blocked = True
        nxt = next((s for s in ledger.steps if s.status == "pending"), None)
        if nxt is not None:
            nxt.status = "running"
            nxt.opened_at_iter = int(state.get("iteration", 0) or 0)
            ledger.declare_next(nxt.title)
    if blocked:
        ledger.touch()
    return blocked


def declined_tools(ledger: TaskLedger) -> list[str]:
    """The tools named by a ``declined:`` stop reason, in order."""
    reason = str(ledger.stop_reason or "")
    if not reason.startswith(DECLINED + ":"):
        return []
    return [t for t in reason.split(":", 1)[1].split(",") if t]


def _budget_exceeded_reason(ledger: TaskLedger) -> str:
    budget = ledger.budget or {}
    spend = ledger.spend or {}
    if not budget:
        return ""
    max_steps = int(budget.get("max_steps") or 0)
    if max_steps > 0 and int(spend.get("steps") or 0) >= max_steps:
        return f"budget:max_steps ({spend.get('steps')}/{max_steps})"
    max_tokens = int(budget.get("max_tokens") or 0)
    if max_tokens > 0 and int(spend.get("tokens") or 0) >= max_tokens:
        return f"budget:max_tokens ({spend.get('tokens')}/{max_tokens})"
    max_active_s = float(budget.get("max_active_s") or 0)
    if max_active_s > 0 and float(spend.get("active_s") or 0.0) >= max_active_s:
        return f"budget:max_active_s ({spend.get('active_s'):.0f}/{max_active_s:.0f}s)"
    max_cost = float(budget.get("max_cost_usd") or 0.0)
    if max_cost > 0 and float(spend.get("cost_usd") or 0.0) >= max_cost:
        return f"budget:max_cost_usd (${float(spend.get('cost_usd') or 0):.2f}/${max_cost:.2f})"
    return ""


def _word(lang: str, key: str, *, count: int | None = None, **values: Any) -> str:
    """Catalog entry *key* in *lang* (``t_plural`` when *count* is given)."""
    from kazma_ui.i18n import t, t_plural

    return t(key, lang, **values) if count is None else t_plural(key, count, lang, **values)


def _said(user_text: str, say: Any) -> str:
    """``say(lang)`` in the language of the person's message, as
    ``turn_tasks`` says a task's end (``language_lock.in_their_language``).
    The words are the catalog's ``task.*``: they were written here in both
    languages (UI 1)."""
    from kazma_core.language_lock import in_their_language

    return in_their_language(user_text, say("en"), say("ar"))


def _read_only_question(user_text: str, write_steps: list[LedgerStep]) -> str:
    names = ", ".join(s.title[:80] for s in write_steps[:5])
    return _said(user_text, lambda lang: _word(lang, "task.read_only_question", names=names))


def _accrue_active_time(
    ledger: TaskLedger,
    *,
    now: float | None = None,
    freeze: bool = False,
) -> None:
    """Accumulate ``spend['active_s']`` only while ``task_state == 'running'``.

    Freezes the clock (``running_since = 0.0``) while ``waiting`` or when
    transitioning out of ``running``.
    """
    t = float(now if now is not None else time.time())
    if not isinstance(ledger.spend, dict):
        ledger.spend = {}
    if ledger.task_state != "running":
        ledger.spend["running_since"] = 0.0
        return
    since = float(ledger.spend.get("running_since") or 0.0)
    if since > 0.0 and t > since:
        ledger.spend["active_s"] = float(ledger.spend.get("active_s") or 0.0) + (t - since)
    ledger.spend["running_since"] = 0.0 if freeze else t


def _read_only_question_due(state: dict[str, Any], ledger: TaskLedger) -> bool:
    """True when TASK_CHECK should ask about write steps under a read-only lock.

    The Read-only switch sets ``read_only_pinned`` and does not ask.
    """
    constraints = ledger.constraints or {}
    read_only = bool(
        constraints.get("read_only")
        or state.get("read_only")
        or "read_only" in (state.get("hard_constraints") or [])
    )
    if not read_only or constraints.get("asked") or state.get("read_only_pinned"):
        return False
    return any(
        s.kind in ("write", "external") and s.status not in ("done", "blocked")
        for s in ledger.steps
    )


def apply_read_only_answer(ledger: TaskLedger, user_text: str, *, caller: str | None = None) -> str:
    """Apply the user's answer when ``waiting_on.ref == 'read_only'``.

    Returns ``"keep_read_only"``, ``"clear_read_only"``, or ``"steer"`` (the
    text is not an answer: the caller hands it to the turn as a steer, it is
    not written into the inbox, which only the store changes); or
    ``"another_persons"``, the ledger untouched, when *caller* (the account
    bound now when None) is not the task's person: only they answer it or
    add to it (2026-12: another member's yes/no in a shared chat answered
    it). Blocking (the thread record, for a task made before its person was
    recorded).
    """
    from kazma_core.agent.task_ledger import another_persons_task

    if another_persons_task(ledger, caller):
        return "another_persons"
    text = str(user_text or "").strip()
    if _YES_RE.match(text):
        ledger.constraints["read_only"] = True
        ledger.constraints["asked"] = True
        for step in ledger.steps:
            if step.kind in ("write", "external") and step.status in ("pending", "running"):
                step.status = "blocked"
                step.settled_by_user = True
                step.pending_claim = {}
                step.blocked_reason = "read-only lock kept by user"
        ledger.waiting_on = {}
        ledger.task_state = "running"
        ledger.spend["running_since"] = time.time()
        ledger.touch()
        return "keep_read_only"
    if _NO_RE.match(text):
        ledger.constraints["read_only"] = False
        ledger.constraints["asked"] = True
        ledger.waiting_on = {}
        ledger.task_state = "running"
        ledger.spend["running_since"] = time.time()
        ledger.touch()
        return "clear_read_only"
    return "steer"


def _unpriced_line(lang: str, unpriced: int) -> str:
    return _word(lang, "task.unpriced_calls", count=unpriced)


def format_unpriced_calls_note(ledger: TaskLedger, *, user_text: str = "") -> str:
    """Return the unpriced-calls sentence when ``spend['unpriced_calls'] > 0``, else ``""``."""
    unpriced = int((ledger.spend or {}).get("unpriced_calls") or 0)
    if unpriced <= 0:
        return ""
    return _said(user_text or ledger.goal, lambda lang: _unpriced_line(lang, unpriced))


def _unfinished_step(ledger: TaskLedger) -> LedgerStep | None:
    return next((s for status in ("running", "pending", "blocked") for s in ledger.steps
                 if s.status == status and not s.settled_by_user), None)


def _resumable(ledger: TaskLedger) -> bool:
    reason = ledger.stop_reason.partition(":")[0]
    return bool(ledger.task_id and ledger.task_state == "stopped"
                and reason in ("budget", "no_progress", "max_iter", "blocked")
                and not ledger.waiting_on and _unfinished_step(ledger) is not None)


def resume_stopped_plan(store: Any, ledger: TaskLedger, text: str) -> bool:
    """Resume the same plan on an explicit instruction from its person. Blocking."""
    import time

    from kazma_core.agent.effect_journal import pending_receipts
    from kazma_core.agent.task_ledger import another_persons_task
    from kazma_core.agent.turn_input import is_short_continuation

    command = text.strip().casefold().rstrip(".!،")
    if not _resumable(ledger) or another_persons_task(ledger):
        return False
    if not is_short_continuation(command) or command not in (
        "continue", "resume", "proceed", "كمل", "كمّل", "تابع", "استمر", "أكمل",
    ):
        return False
    step = _unfinished_step(ledger)
    if step is None:
        return False
    receipts = pending_receipts(ledger, ledger.task_created_at)
    # Keep the original allowance. Adding the current ceiling would double it
    # on every extension. Never clear the spend or extend an unspent limit.
    allowance = ledger.counters.setdefault("allowance", dict(ledger.budget))
    for key in ("steps", "tokens", "active_s", "cost_usd"):
        cap = "max_" + key
        used = ledger.spend.get(key, 0)
        if 0 < ledger.budget.get(cap, 0) <= used:
            ledger.budget[cap] = used + allowance[cap]
    ledger.counters["no_progress"] = 0
    ledger.stop_reason = ""
    ledger.clarify_pending = False
    step.status, step.blocked_reason = "running", ""
    ledger.declare_next(step.title)
    ledger.task_state = "running"
    ledger.spend["running_since"] = time.time()
    if receipts:
        from kazma_core.agent.task_parking import wait_for_receipts

        wait_for_receipts(ledger, receipts)
    return store.save(ledger)


def _stopped_summary_in(lang: str, ledger: TaskLedger) -> str:
    """The stopped summary in *lang*. A step is said with the plan card's
    word for it (``plan_card.step_status``): a step left open is "Not done",
    never "[running]" under a finished turn."""
    from kazma_core.agent.plan_card import step_status

    sep = _word(lang, "task.stopped.list_sep")

    def _steps(steps: list[LedgerStep]) -> str:
        return sep.join(
            _word(lang, "task.stopped.step", id=s.id, title=s.title,
                  status=_word(lang, f"chat.plan_{step_status(ledger, s)}"))
            for s in steps
        )

    done_steps = [s for s in ledger.steps if s.status == "done"]
    open_steps = [s for s in ledger.steps if s.status != "done" and not s.settled_by_user]
    tools = declined_tools(ledger)
    if tools:
        head = _word(lang, "task.stopped.declined", count=len(tools), tools=sep.join(tools))
    else:
        head = _word(lang, "task.stopped.head", reason=ledger.stop_reason or "stopped")
    lines = [head]
    # Each line only with steps in it: "Completed steps (0/3): none" under
    # an answer that did the work by hand read as the opposite of it.
    if done_steps:
        lines.append(_word(lang, "task.stopped.done", done=len(done_steps), total=len(ledger.steps),
                           steps=_steps(done_steps)))
    if open_steps:
        lines.append(_word(lang, "task.stopped.open", n=len(open_steps), steps=_steps(open_steps)))
    unpriced = int((ledger.spend or {}).get("unpriced_calls") or 0)
    if unpriced > 0:
        lines.append("- " + _unpriced_line(lang, unpriced))
    lines.append(_word(lang, "task.stopped.extend" if _resumable(ledger) else "task.stopped.continue"))
    return "\n".join(lines)


def format_stopped_task_summary(ledger: TaskLedger, *, user_text: str = "") -> str:
    """Honest status block for a ``stopped`` task (never reports ``done``),
    in the language of the person's message. A task the person's "no" ended
    (``declined:<tools>``) says which tools they declined and that what is
    above was written without them (``graph_respond._say_task`` keeps the
    answer above it)."""
    return _said(user_text or ledger.goal, lambda lang: _stopped_summary_in(lang, ledger))


def _no_plan_bounce_note(user_text: str) -> str:
    """Bilingual no-plan bounce note (EN/AR) matching the user's language."""
    if _is_arabic_text(user_text):
        return (
            "[KAZMA:TASK-LEDGER]\n"
            "يحتوي هذا الطلب على عدة أجزاء ولم تُسجَّل خطة بعد: "
            "سجّل الخطوات باستخدام task_plan، أو أكّد أن جميع الأجزاء مُجاب عنها أعلاه."
        )
    return (
        "[KAZMA:TASK-LEDGER]\n"
        "This request has several parts and no plan was recorded: "
        "record the steps with task_plan, or confirm every part is answered above."
    )


def plan_first_note(user_text: str) -> str:
    """The turn's first note for a request with several parts and no task yet,
    in the person's language: record the steps with task_plan before any
    other work. Told only after the answer (the no-plan bounce), the model
    answered, then sent a second answer saying it was all done (live burn-in,
    2026-12-09)."""
    if _is_arabic_text(user_text):
        return (
            "[KAZMA:TASK-LEDGER]\n"
            "يتكوّن هذا الطلب من عدة أجزاء. قبل أي عمل آخر سجّلها خطواتٍ باستخدام task_plan "
            "(action \"create\")، ثم نفّذها بالترتيب وأغلق كل خطوة باستخدام task_plan (action \"done\")."
        )
    return (
        "[KAZMA:TASK-LEDGER]\n"
        "This request has several parts. Before any other work, record them as steps with "
        "task_plan (action \"create\"), then work through them in order and close each step "
        "with task_plan (action \"done\")."
    )


def _replace_task_ledger_note(messages: list[dict[str, Any]], note_text: str) -> list[dict[str, Any]]:
    kept = [m for m in messages if note_kind(m) != "task_ledger"]
    return kept + [{"role": "system", "content": note_text}]


#: The graph's own prompt (``plan_fence.is_graph_nudge``: a user-role message
#: that opens with ``[KAZMA_``, never the person's words) after the model's
#: answer when the check sends the model back.
TASK_CHECK_CONTINUE = "[KAZMA_TASK_CHECK] Continue the task as the task note says."


def _back_to_supervisor(messages: list[dict[str, Any]], **patch: Any) -> dict[str, Any]:
    """Route back to the supervisor; every such route of the check comes here.

    When the model's own answer is the last message, the graph's prompt
    follows it. The task note is a system note, and the provider moves system
    notes to the head (``hoist_system_messages``), so the request ended with
    the assistant's answer: for DeepSeek's thinking mode a continuation that
    needs that answer's reasoning sent back, which Kazma does not keep. It
    refused the call (HTTP 400) and the turn failed (live burn-in, 2026-12-08).
    """
    out = list(messages)
    tail = next((m for m in reversed(out) if isinstance(m, dict) and m.get("role") != "system"), None)
    if tail is not None and tail.get("role") == "assistant" and not tail.get("tool_calls"):
        out.append({"role": "user", "content": TASK_CHECK_CONTINUE})
    return {"messages": out, "next_node": NodeName.SUPERVISOR, **patch}


async def task_check_node(state: SupervisorState) -> dict[str, Any]:
    """``TASK_CHECK`` node: verify claims, enforce budgets, nudge or finish."""
    from kazma_core.spaces.daily_limits import hold_to_own_keys

    hold_to_own_keys(state)
    if not (await asyncio.to_thread(task_runtime_config.task_runtime_enabled)):
        return {"next_node": NodeName.RESPOND}

    thread_id = str(state.get("thread_id") or "").strip()
    messages = list(state.get("messages") or [])
    exit_cause = _resolve_exit_cause(state)
    user_text = _latest_user_message(messages)
    assistant_text = _latest_assistant_message(messages)

    # A chat kept out of memory still runs its tasks: the record is the chat's
    # working state, cleared when the chat (or its past) is forgotten (owner,
    # 2026-12-08). Only memory writes check "Don't remember this chat".

    def _load() -> TaskLedger | None:
        return get_ledger_store().active_for(thread_id) if thread_id else None

    ledger = await asyncio.to_thread(_load)

    # No active task on this thread.
    if ledger is None or not ledger.task_id or ledger.task_state in ("done", "stopped", "failed"):
        return await _route_without_task(ledger, state, messages, exit_cause, user_text, assistant_text)

    # The task is this turn's: its end is said in this turn's answer, and in
    # no later one (agent/turn_tasks.py).
    from kazma_core.agent.turn_tasks import KEY as _TURN_TASKS, with_live

    seen = {_TURN_TASKS: with_live(state, ledger.task_id)}
    return {**(await _check_live_task(ledger, state, thread_id, messages, exit_cause)), **seen}


async def _settle_plan(ledger: TaskLedger, state: SupervisorState, messages: list[dict[str, Any]],
                       exit_cause: str) -> dict[str, Any]:
    """Drain steering and distinguish a successful plan from one with blockers."""
    # Messages the person added since the supervisor last read the inbox
    # reach this turn before the task ends: they were kept in a finished
    # task's inbox, read by nothing, after "Added to the running task"
    # (2026-12). One that comes after this is told as not read
    # (graph_respond), and once the task is done none is taken.
    came = await _steers_that_came(ledger)
    if came is None:
        return _gone_meanwhile(ledger)
    if came:
        from kazma_core.agent.steer import soft_steer_note

        notes = [{"role": "user", "content": soft_steer_note(text)} for text in came]
        return _back_to_supervisor([*messages, *notes], task_check_nudge=False, exit_cause="")
    ledger.spend["running_since"] = 0.0
    blocked = next((s for s in ledger.steps if s.status == "blocked" and not s.settled_by_user), None)
    if blocked:
        tools = list(dict.fromkeys(tool for _i, _c, tool in _declined_calls(state)))
        ledger.task_state = "stopped"
        ledger.stop_reason = (f"{DECLINED}:{','.join(tools)}" if tools else
                              _budget_exceeded_reason(ledger) or "blocked")
        ledger.declare_next(blocked.title)
    else:
        ledger.task_state = "done"
        ledger.stop_reason = ""
        ledger.complete()
    if not await _save_ledger(ledger):
        return _gone_meanwhile(ledger)
    if not blocked and exit_cause == "claim_check":
        # Let the supervisor write the final user-facing answer now that all steps are verified done.
        return _back_to_supervisor(messages, task_check_nudge=False, exit_cause="")
    return {"next_node": NodeName.RESPOND, "task_check_nudge": False}


async def _check_live_task(
    ledger: TaskLedger,
    state: SupervisorState,
    thread_id: str,
    messages: list[dict[str, Any]],
    exit_cause: str,
) -> dict[str, Any]:
    """The check of a running or waiting task: claims, budgets, the
    read-only question, progress, the nudge."""
    user_text = _latest_user_message(messages)
    assistant_text = _latest_assistant_message(messages)
    # Settings' iteration count is not this task's stop while steps remain.
    # A real answer is still model_done, so the summary step can close.
    if (
        exit_cause == "max_iter"
        and not str(state.get("exit_cause") or "").strip()
        and _task_under_step_budget(ledger)
    ):
        exit_cause = _resolve_exit_cause(state, ignore_settings_cap=True)

    # Verify any pending completion claims.
    any_accepted, refusal_notes = _verify_pending_claims(ledger, state)
    if exit_cause == "model_done":
        _accepted, _notes = _close_summary_with_answer(ledger, state, assistant_text)
        any_accepted = any_accepted or _accepted
        refusal_notes = [*refusal_notes, *_notes]
    for _note in refusal_notes:
        # What the model is told, in the log too: a task that stops with
        # nothing done says why (live burn-in, 2026-12-09).
        logger.info("[task_check] thread=%s task=%s claim refused: %s",
                    thread_id[:12], str(ledger.task_id)[:8], _note[:300])

    # A call the person declined blocks the step it was for.
    _block_declined_steps(ledger, state)

    # Active time accounting: accumulate only while running; freeze while waiting.
    _accrue_active_time(ledger)

    # Drain late steering before deciding whether a settled plan succeeded.
    if ledger.steps and all(s.status in ("done", "blocked") for s in ledger.steps):
        return await _settle_plan(ledger, state, messages, exit_cause)

    # Immediate claim verification from TOOL_WORKER (task_plan(action='done')):
    # once verified and the next step is promoted to running, return to SUPERVISOR
    # so the model can continue without counting a no_progress hop.
    if exit_cause == "claim_check" and any_accepted:
        ledger.counters["no_progress"] = 0
        if not await _save_ledger(ledger):
            return _gone_meanwhile(ledger)
        return _back_to_supervisor(messages, task_check_nudge=False, exit_cause="")

    # The person declined a call in this turn and the model then wrote its
    # answer: the task ends there, with that answer. Sent back, the model
    # asked for the declined tool again or repeated its answer until the
    # task stopped "no_progress" (live 2026-12-15).
    declined = list(dict.fromkeys(tool for _i, _c, tool in _declined_calls(state)))
    if exit_cause == "model_done" and declined:
        ledger.spend["running_since"] = 0.0
        ledger.task_state = "stopped"
        ledger.stop_reason = f"{DECLINED}:{','.join(declined)}"
        ledger.touch()
        if not await _save_ledger(ledger):
            return _gone_meanwhile(ledger)
        return {"next_node": NodeName.RESPOND, "task_check_nudge": False}

    # Hard exit causes stop the task honestly. Settings' iteration cap and
    # a turn that ended on a tool result are not that stop while the task
    # has its own step budget: under the budget the task continues, and at
    # the budget the reason below is the step budget.
    _owns_step_stop = exit_cause in ("max_iter", "terminal") and (
        _task_under_step_budget(ledger) or bool(_budget_exceeded_reason(ledger))
    )
    if exit_cause in _STOP_CAUSES and not _owns_step_stop:
        ledger.spend["running_since"] = 0.0
        ledger.task_state = "stopped"
        ledger.stop_reason = exit_cause
        ledger.touch()
        if not await _save_ledger(ledger):
            return _gone_meanwhile(ledger)
        return {"next_node": NodeName.RESPOND, "task_check_nudge": False}

    # Task budget caps stop the task honestly.
    budget_hit = _budget_exceeded_reason(ledger)
    if budget_hit:
        ledger.spend["running_since"] = 0.0
        ledger.task_state = "stopped"
        ledger.stop_reason = budget_hit
        ledger.touch()
        if not await _save_ledger(ledger):
            return _gone_meanwhile(ledger)
        return {"next_node": NodeName.RESPOND, "task_check_nudge": False}

    # Read-only conflict question (Spec section 4.2 & 13).
    # The switch pins the lock and does not ask.
    constraints = ledger.constraints or {}
    read_only = bool(
        constraints.get("read_only")
        or state.get("read_only")
        or "read_only" in (state.get("hard_constraints") or [])
    )
    if state.get("read_only_pinned") and read_only and not constraints.get("asked"):
        ledger.constraints["read_only"] = True
        ledger.constraints["asked"] = True
    elif _read_only_question_due(state, ledger):
        write_steps = [s for s in ledger.steps if s.kind in ("write", "external") and s.status not in ("done", "blocked")]
        if write_steps:
            ledger.constraints["read_only"] = True
            ledger.constraints["asked"] = True
            ledger.task_state = "waiting"
            ledger.spend["running_since"] = 0.0
            ledger.waiting_on = {"kind": "answer", "ref": "read_only"}
            ledger.touch()
            if not await _save_ledger(ledger):
                return _gone_meanwhile(ledger)
            from kazma_core.agent.plan_card import notify_plan

            notify_plan(ledger.thread_id)
            q_text = _read_only_question(user_text, write_steps)
            return {
                "messages": messages + [{"role": "assistant", "content": q_text}],
                "next_node": NodeName.RESPOND,
                "task_check_nudge": False,
            }

    # No-progress counter.
    no_prog = 0 if any_accepted else int(ledger.counters.get("no_progress", 0) or 0) + 1
    ledger.counters["no_progress"] = no_prog
    if no_prog >= _MAX_NO_PROGRESS:
        ledger.spend["running_since"] = 0.0
        ledger.task_state = "stopped"
        ledger.stop_reason = "no_progress"
        ledger.touch()
        if not await _save_ledger(ledger):
            return _gone_meanwhile(ledger)
        return {"next_node": NodeName.RESPOND, "task_check_nudge": False}

    if not await _save_ledger(ledger):
        return _gone_meanwhile(ledger)
    return _nudge_open_step(ledger, messages, refusal_notes)


async def _route_without_task(
    ledger: TaskLedger | None,
    state: SupervisorState,
    messages: list[dict[str, Any]],
    exit_cause: str,
    user_text: str,
    assistant_text: str,
) -> dict[str, Any]:
    """The check's route when the thread has no active task: the answer goes
    out, unless a request with several parts was answered with no plan (the
    no-plan bounce, once)."""
    if exit_cause == "model_done" and not _ends_with_question(assistant_text):
        from kazma_core.agent.intent.heuristics import has_several_asks

        bounced = int((ledger.counters or {}).get("no_plan_bounce", 0) if ledger is not None else 0)
        bounced = max(bounced, int(state.get("no_plan_bounce", 0) or 0))
        if bounced == 0 and has_several_asks(user_text) and not _planned_this_turn(messages):
            if ledger is not None:
                ledger.counters["no_plan_bounce"] = 1
                if not await _save_ledger(ledger):
                    return _gone_meanwhile(ledger)
            note = _no_plan_bounce_note(user_text)
            return _back_to_supervisor(
                _replace_task_ledger_note(messages, note),
                no_plan_bounce=1,
                task_check_nudge=True,
                exit_cause="",
            )
    return {"next_node": NodeName.RESPOND, "task_check_nudge": False}


def _close_summary_with_answer(
    ledger: TaskLedger, state: SupervisorState, assistant_text: str,
) -> tuple[bool, list[str]]:
    """The model's own answer closes the summary step it writes.

    It ended with no tool call while that step was the running one; asked to
    close the step, it sent a second answer saying the summary was "in the
    previous reply" (live burn-in, 2026-12-09). The answer is the step's
    output, and is verified as any synthesis claim is.
    """
    open_step = next((s for s in ledger.steps if s.status == "running"), None)
    answer = (assistant_text or "").strip()
    if open_step is None or open_step.kind != "synthesis" or open_step.pending_claim or not answer:
        return False, []
    open_step.pending_claim = {"kind": "synthesis", "output": answer[:4000]}
    return _verify_pending_claims(ledger, state)


def _nudge_open_step(
    ledger: TaskLedger, messages: list[dict[str, Any]], refusal_notes: list[str],
) -> dict[str, Any]:
    """Back to the supervisor, naming the open step (never stacking notes)."""
    open_step = next((s for s in ledger.steps if s.status == "running"), None) or next(
        (s for s in ledger.steps if s.status == "pending"), None
    )
    block = format_ledger_block(ledger)
    extra: list[str] = []
    if refusal_notes:
        extra.append("Claim verification failed: " + " | ".join(refusal_notes))
    if open_step is not None:
        extra.append(
            f"Open step: {open_step.id} ({open_step.kind}) — {open_step.title}. "
            "Continue executing this step and close it via task_plan(action='done', ...)."
        )
    note_text = (block + "\n" + "\n".join(extra)).strip() if block else ("[KAZMA:TASK-LEDGER]\n" + "\n".join(extra))
    return _back_to_supervisor(
        _replace_task_ledger_note(messages, note_text),
        task_check_nudge=True,
        exit_cause="",
    )
