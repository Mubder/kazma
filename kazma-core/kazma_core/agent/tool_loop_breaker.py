"""Tool-loop circuit breaker — typed outcomes + per-round hard-failure credit.

Design goals:
  - Policy / user-deny / empty results do **not** trip the loop.
  - Parallel batch of N hard errors in one ToolWorker node credits **+1**,
    not +N (prevents instant trip on 3 sibling MCP path denials).
  - Shared by graph_builder and swarm InProcessWorker.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

__all__ = [
    "ToolOutcome",
    "BreakerState",
    "classify_tool_result",
    "classify_mcp_error",
    "count_recovery_probes",
    "detect_stagnation",
    "recovery_honest_message",
    "collapse_paging_digits",
    "detect_tool_loop",
    "normalized_tool_signature",
    "tool_signature",
    "update_breaker",
    "HARD_FAILURE_THRESHOLD",
    "REFUSAL_ALLOWANCE",
    "RECOVERY_SPIRAL_THRESHOLD",
    "STAGNATION_REPEAT_THRESHOLD",
    "STAGNATION_WINDOW",
    "STILL_RUNNING_PREFIX",
    "WAITING_TOOLS",
    "stagnation_signatures",
]

HARD_FAILURE_THRESHOLD = 3

# A refusal before effect (a wrong path, a missing argument, an unknown tool,
# ``RefusedBeforeEffect``) changed nothing: the model reads the refusal and
# corrects the call. It is not tool death, so it has its own allowance --
# rounds of refusals with no successful call in between -- instead of the
# three hard rounds that ended a turn after three honest typos (resilience
# plan D1, live 2026-11-04). The SAME call refused again with the same
# arguments is a loop, not a correction, and stops at once.
REFUSAL_ALLOWANCE = 6
_REFUSED_SIGNATURES_KEPT = 48

# S2-3 recovery spiral: the model hunting its own prior output through
# session/checkpoint/audit stores after a trim. Every query adds tool output
# to the very history that caused the trim — two turns of this burned the
# 2026-08-30 incident after the loss itself. At RECOVERY_SPIRAL_THRESHOLD
# probes in one turn the tool worker forces an honest RESPOND instead.
RECOVERY_SPIRAL_THRESHOLD = 3

# Tools whose subject is conversation/session STATE (not the world).
_RECOVERY_STORE_TOOL_RE = re.compile(
    r"(session|checkpoint|snapshot|audit|journal|transcript|history|"
    r"chat_log|messages?_search|recall|time.?travel|replay)",
    re.IGNORECASE,
)
# Evident purpose: hunting the assistant's own earlier output.
_RECOVERY_PURPOSE_RE = re.compile(
    r"(proposal|draft|tweet|earlier|previous|prior|assistant|said|wrote|"
    r"posted|last\s+(reply|answer|message|turn)|مسودة|منشور|تويت|السابق|ردك)",
    re.IGNORECASE,
)


def count_recovery_probes(
    tool_calls: list[dict[str, Any]],
    results: list[dict[str, Any]] | None = None,
) -> int:
    """Count this batch's calls that look like prior-output recovery hunts.

    A probe = a call to a session/checkpoint/audit-store tool whose serialized
    arguments reference the assistant's own prior output (drafts, earlier
    replies, what it said/wrote/posted). Result emptiness alone does not make
    a probe — a legit session lookup that names no prior output is not a hunt.
    """
    out_by_id: dict[str, str] = {}
    for r in results or []:
        if isinstance(r, dict):
            out_by_id[str(r.get("tool_call_id") or r.get("name") or "")] = str(
                r.get("content") or ""
            )
    n = 0
    for tc in tool_calls or []:
        if not isinstance(tc, dict):
            continue
        name = str(tc.get("name") or "")
        if not _RECOVERY_STORE_TOOL_RE.search(name):
            continue
        try:
            import json as _json

            args_blob = _json.dumps(tc.get("arguments") or {}, default=str)
        except Exception:
            args_blob = repr(tc.get("arguments") or {})
        if _RECOVERY_PURPOSE_RE.search(args_blob):
            n += 1
    return n


def recovery_honest_message(probes: int) -> str:
    """The forced-RESPOND message for a tripped recovery spiral (S2-3)."""
    return (
        f"SYSTEM OVERRIDE: {probes} searches of session/checkpoint stores for your own "
        "earlier output. Earlier context was likely trimmed — STOP searching; every "
        "query grows the history that caused the trim. Respond honestly NOW: "
        "(1) tell the user which earlier content you can no longer see (e.g. 'I can "
        "no longer see the 8 tweet drafts'), (2) ask ONE concrete question to "
        "recover it (e.g. 'should I re-propose the English ones?'), and (3) read "
        "the durable copies first: list_proposals returns every saved draft "
        "verbatim, and your scratchpad findings are already in your working "
        "memory. Never guess or fabricate the missing content."
    )

# Semantic stagnation: identical (tool, canonical-args) calls repeating without
# an OK outcome. Catches loops the hard-failure breaker misses — e.g. the model
# re-issuing the same no-op edit, or the same policy-denied path (policy/empty
# rounds never trip the hard breaker by design).
STAGNATION_WINDOW = 8
STAGNATION_REPEAT_THRESHOLD = 3

#: How a tool that WAITS says the thing it waited on is still going
#: (``check_swarm_task``). Such a call is progress, not a loop: it waited its
#: full time and was told to call again. Counted as stagnation, the third
#: wait on a 15-minute swarm task ended the turn "partial" while the worker
#: was healthy (live 2026-11-14). The waited-on work keeps its own deadline
#: (the task's time limit) and the turn its own (iterations, wall clock).
STILL_RUNNING_PREFIX = "[still running]"
#: The tools that wait and may answer :data:`STILL_RUNNING_PREFIX` (or, for
#: ``research_session_status``, a JSON session payload whose ``status`` is
#: still active). Only their answers count: another tool's text (a fetched
#: page) that happens to begin the same way is not a wait.
WAITING_TOOLS = frozenset({"check_swarm_task", "research_session_status", "wait_for_child_run"})
_ACTIVE_RESEARCH_STATUSES = frozenset({"pending", "running", "cancelling"})


def _is_progress_wait(content: Any, tool_name: str = "") -> bool:
    """*content* is a waiting tool's "still running" answer."""
    if tool_name not in WAITING_TOOLS or not isinstance(content, str):
        return False
    if content.startswith(STILL_RUNNING_PREFIX):
        return True
    if tool_name == "research_session_status" and content.lstrip().startswith("{"):
        import json as _json

        try:
            payload = _json.loads(content)
        except _json.JSONDecodeError:
            return False
        return (
            isinstance(payload, dict)
            and str(payload.get("status") or "").strip().lower() in _ACTIVE_RESEARCH_STATUSES
        )
    return False

# Silent Windows SelectorEventLoop / Playwright deaths (AGENTS.md §23).
# These used to return is_error=False in 0ms and never trip the breaker.
_SILENT_DEATH = re.compile(
    r"NotImplementedError|"
    r"Future exception was never retrieved|"
    r"event loop (does not|cannot) implement|"
    r"SelectorEventLoop",
    re.IGNORECASE,
)

# Content patterns that indicate policy / sandbox (not tool death)
_POLICY_PATTERNS = re.compile(
    r"(outside\s+(the\s+)?(allowed|workspace)|"
    r"access\s+denied|"
    r"permission\s+denied|"
    r"not\s+allowed|"
    r"Safety:\s|"
    r"path\s+traversal|"
    r"reads?\s+outside|"
    r"writes?\s+outside|"
    r"EACCES|"
    r"ENOENT|"
    r"no\s+such\s+file|"
    r"does\s+not\s+exist|"
    r"invalid\s+path|"
    r"is\s+not\s+in\s+the\s+allowed)",
    re.IGNORECASE,
)

_USER_DENY_PATTERNS = re.compile(
    r"(denied\s+by\s+user|denied\s+by\s+hitl|hitl\s+approval\s+gate|"
    r"user\s+denied|approval\s+denied|not\s+approved)",
    re.IGNORECASE,
)

_EMPTY_PATTERNS = re.compile(
    r"(^\s*\[\]\s*$|no\s+results|no\s+matches|not\s+found\s*$|empty)",
    re.IGNORECASE,
)


class ToolOutcome(StrEnum):
    """Structured tool execution outcome for breaker policy."""

    OK = "ok"
    EMPTY = "empty"
    POLICY = "policy"
    USER_DENY = "user_deny"
    TRANSIENT = "transient"
    HARD = "hard"
    # Control-plane terminal: the gate ended the turn deliberately (e.g. an
    # unresolved/cancelled/denied commitment clarify). Not a tool death — must
    # NOT credit the hard-failure breaker (would poison the next turn) and the
    # orchestrator must route straight to RESPOND instead of handing the model
    # a retryable error. See PR3 (incident 2026-08-12 loop kill).
    TERMINAL = "terminal"
    # Refused before anything ran (``refused`` on the result): correctable,
    # counted against REFUSAL_ALLOWANCE, never against the hard breaker.
    REFUSED = "refused"


@dataclass
class BreakerState:
    consecutive_hard_rounds: int = 0
    tripped: bool = False
    last_round_hard: bool = False
    consecutive_refusal_rounds: int = 0
    refused_signatures: list[str] = field(default_factory=list)
    # Why it tripped: "hard" | "refusals" | "repeated_refusal" | "".
    tripped_by: str = ""


def classify_mcp_error(content: str, *, is_error: bool) -> ToolOutcome:
    """Map MCP isError + text into a ToolOutcome."""
    text = (content or "").strip()
    if not is_error:
        if not text or _EMPTY_PATTERNS.search(text):
            return ToolOutcome.EMPTY
        return ToolOutcome.OK
    if _USER_DENY_PATTERNS.search(text):
        return ToolOutcome.USER_DENY
    if _POLICY_PATTERNS.search(text):
        return ToolOutcome.POLICY
    # Default MCP isError → hard (transport / unknown failure)
    # But many filesystem MCP denials are policy-worded — already caught above.
    return ToolOutcome.HARD


def classify_tool_result(result: dict[str, Any]) -> ToolOutcome:
    """Classify a tool result dict into a ToolOutcome.

    Honors explicit ``outcome`` / ``tool_outcome`` if present; otherwise
    infers from ``is_error`` + content.
    """
    explicit = result.get("outcome") or result.get("tool_outcome")
    if explicit:
        try:
            return ToolOutcome(str(explicit))
        except ValueError:
            pass

    content = str(result.get("content", "") or "")
    is_error = bool(result.get("is_error", False))
    name = str(result.get("name") or result.get("tool_name") or "")
    try:
        duration_ms = float(result.get("duration_ms")) if result.get("duration_ms") is not None else None
    except (TypeError, ValueError):
        duration_ms = None

    # A call that worked is judged by its own words, never by the data it
    # quotes: a memory search whose recalled note said "does not exist" was
    # classed a policy refusal, so the task check refused it as evidence and
    # the task stopped with that step open (live burn-in, 2026-12-09). A page
    # or a file saying "approval denied" or "NotImplementedError" is the
    # same. A failed call keeps its whole text (an error page is the error).
    if is_error:
        words = content
    else:
        from kazma_core.safety.prompt_fence import outside_fences

        words = outside_fences(content)

    if _USER_DENY_PATTERNS.search(words) or "denied by user" in words.lower():
        return ToolOutcome.USER_DENY

    if _SILENT_DEATH.search(words):
        return ToolOutcome.HARD

    # Refused before anything ran (the registry marks it): correctable. A
    # result whose effects are unknown is never a refusal, whatever it says.
    if result.get("refused") and not result.get("effect_uncertain"):
        inferred = (
            classify_mcp_error(content, is_error=True) if is_error else ToolOutcome.HARD
        )
        # Policy-worded refusals keep their old, uncounted class; what used to
        # count as tool death is a refusal now.
        if inferred in (ToolOutcome.HARD, ToolOutcome.TRANSIENT):
            return ToolOutcome.REFUSED
        return inferred

    # Browser tools that no-op in 0ms (Playwright never spawned) used to
    # classify EMPTY and reset the breaker — a 70-round probe loop.
    if (
        name.startswith("browser_")
        and duration_ms is not None
        and duration_ms < 1.0
        and (
            is_error
            or not content.strip()
            or content.strip().lower() in ("none", "ok", "null")
        )
    ):
        return ToolOutcome.HARD

    if is_error:
        return classify_mcp_error(content, is_error=True)

    # Soft local failures often return is_error=False with Safety/Error text
    if words.startswith("Safety:") or _POLICY_PATTERNS.search(words):
        return ToolOutcome.POLICY

    if not content.strip() or content.strip() == "[]":
        return ToolOutcome.EMPTY

    return ToolOutcome.OK


def collapse_paging_digits(blob: str) -> str:
    """Collapse paging offsets, and leave platform ids whole.

    A run of 4 to 14 digits is a paging offset (``40001`` → ``80001`` →
    ``120001``, the 2026-08-27 checkpoints loop) and becomes ``#``. A run of
    15 or more digits is an id (an X post id is 17–19 digits). Collapsing
    those made four deletes of four different posts one signature, and the
    next call — the re-post — was stopped as that loop (2026-12-07).

    A cursor is a paging offset even when it is 15 digits or longer
    (``max_id``, ``since_id``, ``pagination_token``). The id a delete, a
    post or a repost names stays whole.
    """
    def _hash_value(match: re.Match[str]) -> str:
        return match.group(1) + "#"

    blob = re.sub(
        r'("(?:max_id|since_id|pagination_token)"\s*:\s*"?)\d{4,}',
        _hash_value,
        blob,
    )
    blob = re.sub(
        r"((?<![A-Za-z0-9_])(?:max_id|since_id|pagination_token)=)\d{4,}",
        _hash_value,
        blob,
    )

    def _keep_ids(match: re.Match[str]) -> str:
        return match.group(0) if len(match.group(0)) >= 15 else "#"

    return re.sub(r"\d{4,}", _keep_ids, blob)


def normalized_tool_signature(name: str, arguments: Any) -> str:
    """Digit-normalized signature — repetition detector for PAGING loops.

    Exact arg hashing allows a model that pages through
    a blob in slices (``substr(hex(checkpoint), 40001, 40000)`` → ``80001``
    → ``120001`` …) to never repeat. Collapsing digits to ``#`` makes every
    page of the same query shape identical, which is exactly the pathology
    the loop breaker must catch (2026-08-27 live incident: 26+ iterations
    of one-python_exec-per-page on checkpoints.db, no final answer).
    """
    import json as _json
    import re as _re

    try:
        blob = _json.dumps(arguments, sort_keys=True, default=str, ensure_ascii=False)
    except Exception:
        blob = str(arguments)
    # Long digit runs only. Collapsing EVERY digit also collapses
    # "/src/module_0.py" and "/src/module_8.py" into one signature, so
    # reading nine numbered files tripped the breaker as a paging loop --
    # while the call site's own comment promised "distinct real work
    # (different files, different tweet bodies) does not" count. A breaker
    # that stops legitimate numbered iteration is worse than no breaker,
    # because it fails exactly the long multi-step tasks it exists to
    # protect, and it does so silently.
    #
    # Paging offsets are large by nature (40001 -> 80001 -> 120001); index
    # numbers in real work are small. Four digits separates them cleanly.
    # The residual gap is a paging loop with small offsets, which produces
    # distinct signatures and is left to the iteration-budget divert.
    #
    # A platform id is longer than a paging offset (an X post id is 17-19
    # digits). Those stay, or four deletes of four posts are one loop and
    # the next call is refused (2026-12-07). The rule lives in
    # collapse_paging_digits.
    blob = collapse_paging_digits(blob)
    blob = _re.sub(r"\s+", " ", blob).strip()
    return f"{name}:{blob[:140]}"


def detect_tool_loop(
    signatures: list[str],
    *,
    window: int = 12,
    max_repeats: int = 3,
) -> str | None:
    """If the same tool+args signature repeats too often, return that signature."""
    if not signatures:
        return None
    recent = signatures[-window:]
    counts: dict[str, int] = {}
    for sig in recent:
        counts[sig] = counts.get(sig, 0) + 1
        if counts[sig] >= max_repeats:
            return sig
    return None


def tool_signature(name: str, arguments: Any) -> str:
    """Canonical signature for a tool call (name + normalized arguments).

    Arguments are JSON-serialized with sorted keys so semantically identical
    calls with different key order produce the same signature. Serialization
    failures degrade to a repr — a unique-ish string is fine (it just won't
    match anything).
    """
    import hashlib
    import json as _json

    try:
        canon = _json.dumps(arguments or {}, sort_keys=True, default=str)
    except Exception:
        canon = repr(arguments)
    digest = hashlib.sha1(f"{name}:{canon}".encode("utf-8", "replace"), usedforsecurity=False).hexdigest()
    return digest[:16]


#: Outcomes that are control-plane signals, never the model looping:
#: repeating a denied call is the model being correctly blocked.
_NOT_STAGNATION = ("policy", "user_deny", "empty", "refused")


def stagnation_signatures(
    previous: list[str] | tuple[str, ...],
    calls: list[dict[str, Any]],
    results: list[dict[str, Any]],
    *,
    keep: int = 24,
) -> list[str]:
    """The stagnation window after this round: *previous* plus a signature
    for each of *calls* that is real model behaviour -- neither a
    control-plane outcome nor a wait that ended "still running"
    (:func:`_is_progress_wait`)."""
    outcome = {str(r.get("tool_call_id")): str(r.get("outcome", "")) for r in results}
    waits = {str(r.get("tool_call_id")) for r in results
             if _is_progress_wait(r.get("content"), str(r.get("name") or ""))}
    sigs = list(previous)
    for call in calls:
        call_id = str(call.get("id"))
        if outcome.get(call_id, "") in _NOT_STAGNATION or call_id in waits:
            continue
        sigs.append(tool_signature(call["name"], call.get("arguments") or {}))
    return sigs[-keep:]


def detect_stagnation(
    signatures: list[str],
    *,
    window: int = STAGNATION_WINDOW,
    threshold: int = STAGNATION_REPEAT_THRESHOLD,
) -> str | None:
    """Detect a repeated-identical-call loop within the recent window.

    Args:
        signatures: Most recent per-call signatures (oldest → newest).
        window:     How many trailing signatures to inspect.
        threshold:  A signature occurring >= threshold times within the
                    window counts as stagnation.

    Returns:
        The offending signature if stagnant, else ``None``.
    """
    if len(signatures) < threshold:
        return None
    tail = signatures[-window:]
    counts: dict[str, int] = {}
    for sig in tail:
        counts[sig] = counts.get(sig, 0) + 1
        if counts[sig] >= threshold:
            return sig
    return None


_REFUSAL_STOP = (
    "SYSTEM OVERRIDE: {why} STOP calling tools. Answer the user now with what "
    "you have: say which step could not be done and why, in one or two "
    "sentences, and ask them for what is missing (the right path, name or "
    "value)."
)


def update_breaker(
    previous_consecutive: int,
    results: list[dict[str, Any]],
    *,
    threshold: int = HARD_FAILURE_THRESHOLD,
    previous_refusals: int = 0,
    previous_refused_signatures: list[str] | tuple[str, ...] = (),
    signatures_by_id: dict[str, str] | None = None,
    refusal_allowance: int = REFUSAL_ALLOWANCE,
) -> tuple[BreakerState, list[dict[str, Any]]]:
    """Update breaker from one ToolWorker batch (one round).

    Returns:
        (new_state, results_with_outcome_stamped)

    Credit rules:
      - Stamp each result with ``outcome``.
      - If **any** result is HARD and **no** result is OK → +1 hard round.
      - If any OK → reset consecutive to 0.
      - Pure policy / empty / user_deny rounds → reset consecutive to 0
        (control-plane signals, not tool health death).
      - Cap +1 per call regardless of parallel sibling count.
      - REFUSED (refused before anything ran) never credits the hard counter
        and never resets it: a round with a refusal and no OK adds 1 to its
        own count, which trips at ``refusal_allowance``; an OK resets it. A
        call refused again with the same arguments (``signatures_by_id``:
        tool_call_id -> ``tool_signature``, kept across the turn in
        ``previous_refused_signatures``) trips at once.
    """
    stamped: list[dict[str, Any]] = []
    outcomes: list[ToolOutcome] = []
    for tr in results:
        tr2 = dict(tr)
        outcome = classify_tool_result(tr2)
        tr2["outcome"] = outcome.value
        stamped.append(tr2)
        outcomes.append(outcome)

    has_ok = ToolOutcome.OK in outcomes
    has_hard = ToolOutcome.HARD in outcomes
    has_refused = ToolOutcome.REFUSED in outcomes

    consecutive = previous_consecutive
    last_hard = False

    if has_ok:
        consecutive = 0
    elif has_hard:
        consecutive = previous_consecutive + 1
        last_hard = True
    elif has_refused:
        # A refusal is not tool death, and it is no sign of recovery either:
        # a dying tool on both sides of a refusal still counts.
        consecutive = previous_consecutive
    else:
        # policy / empty / user_deny only — not tool death
        consecutive = 0

    refusals = 0 if has_ok else previous_refusals + (1 if has_refused else 0)
    known = list(previous_refused_signatures or ())
    repeated: list[str] = []
    for tr2, outcome in zip(stamped, outcomes, strict=True):
        if outcome != ToolOutcome.REFUSED:
            continue
        sig = (signatures_by_id or {}).get(str(tr2.get("tool_call_id") or ""))
        if not sig:
            continue
        if sig in known:
            repeated.append(str(tr2.get("name") or "a tool"))
        else:
            known.append(sig)
    known = known[-_REFUSED_SIGNATURES_KEPT:]

    tripped_by = ""
    if consecutive >= threshold:
        tripped_by = "hard"
    elif repeated:
        tripped_by = "repeated_refusal"
    elif refusals >= refusal_allowance:
        tripped_by = "refusals"
    tripped = bool(tripped_by)

    if tripped_by in ("repeated_refusal", "refusals"):
        why = (
            "You repeated a call that was already refused "
            f"({', '.join(sorted(set(repeated)))}) with the same arguments."
            if tripped_by == "repeated_refusal"
            else f"{refusals} rounds of tool calls in a row were refused."
        )
        stop = _REFUSAL_STOP.format(why=why)
        for tr2 in stamped:
            if tr2.get("outcome") == ToolOutcome.REFUSED.value or tr2.get("is_error"):
                # Keep the refusal: it says what was wrong.
                before = str(tr2.get("content") or "").rstrip()
                tr2["content"] = f"{before}\n\n{stop}" if before else stop
                tr2["is_error"] = True
    elif tripped:
        # Rewrite remaining messaging for the model (schema-valid tool msgs)
        for tr2 in stamped:
            if classify_tool_result(tr2) == ToolOutcome.HARD or tr2.get("is_error"):
                tr2["content"] = (
                    "SYSTEM OVERRIDE: Tool blocked due to consecutive hard tool "
                    "failures. Synthesize final answer now."
                )
                tr2["is_error"] = True
                tr2["outcome"] = ToolOutcome.HARD.value

    return (
        BreakerState(
            consecutive_hard_rounds=consecutive,
            tripped=tripped,
            last_round_hard=last_hard,
            consecutive_refusal_rounds=refusals,
            refused_signatures=known,
            tripped_by=tripped_by,
        ),
        stamped,
    )
