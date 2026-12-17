"""A message with several asks is never answered by a shortcut that ends the turn.

The incident (2026-12-06, live turn ``9984c61f951a``): the owner's seven-step
long task opened with "Research (deep research): ...". The heuristics read
the whole message and found research, a document, swarm workers and a
reminder; the model refinement read its first 500 characters and kept
research alone at 0.95. The policy took the execute route to the research
shortcut, which starts the pipeline in the background and ends the turn:
1.5 s, no model call, steps 2-7 never ran. (Step 6's "Read-only: it never
sends ..." also pinned the whole turn audit_only + no_writes. Scoping that by
patterns leaked twice in review, so it stays as it was: the word locks the
turn, the safe direction, until the task runtime shows constraints as chips
the person can correct. The locks below hold it.)

Class gates (§28, §35): every handler the policy may execute is refused on
every shape of several asks, with the single ask as the control that the
gate can see an execute route; every caller of ``decide`` passes the whole
message and the first pass's acts.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from kazma_core.agent.intent import policy
from kazma_core.agent.intent.classify import classify_turn
from kazma_core.agent.intent.heuristics import has_several_asks
from kazma_core.agent.intent.registry import get_registry
from kazma_core.agent.intent.types import ActKind, EntitySet, IntentAct, RouteKind
from kazma_core.agent.turn_input import (
    is_tool_allowed_under_constraints,
    parse_hard_constraints,
)

REPO = Path(__file__).resolve().parents[1]

# The owner's message of 2026-12-06, shortened where it does not matter.
LONG_TASK_EN = """This is a long task. Work through it step by step, tell me your plan first, and keep me updated as you go.

Goal: a competitive landscape of self-hosted AI agent frameworks as of December 2026, so I can decide what Kazma should do next.

1. Research (deep research): find the 5 most-used open-source, self-hosted AI agent or assistant projects. For each: license, approvals, memory, multi-user support. Cite the exact page for every claim.

2. Knowledge library: add the official documentation of the 2 strongest competitors to my Knowledge library.

3. Compare: compare Kazma against the 5, honestly. If it helps, split the per-project analysis across swarm workers and combine their results.

4. Report: write the result as a document in my Documents (DOCX), in English, then make an Arabic version.

5. Remember: save to memory that I am tracking these 5 competitors.

6. Digest: set up a scheduled task every Friday at 09:00 Kuwait time: check the 5 projects for new releases or notable changes that week, and send me a short digest (5 bullets at most, with links). Read-only: it never sends, changes or deletes anything else.

7. X Studio: draft (do NOT post) a 3-post thread in English and a separate one in Arabic. Save them as drafts only.

Rules:
- Ask me before anything with an effect beyond reading, saving my documents and drafts, and the one scheduled task.
- Post nothing, send nothing to anyone but me, delete nothing."""

LONG_TASK_AR = """هذه مهمة طويلة. اشتغل عليها خطوة خطوة، وقل لي خطتك أول شي.

1. ابحث بعمق عن أكثر 5 مشاريع وكلاء ذكاء اصطناعي مفتوحة المصدر تُستضاف ذاتياً، مع ذكر المصدر لكل معلومة.

2. أضف التوثيق الرسمي لأقوى منافسين اثنين إلى مكتبة المعرفة.

3. اكتب النتيجة كمستند DOCX في مستنداتي، ثم نسخة عربية.

4. جهّز مهمة مجدولة كل جمعة الساعة 9 الصبح ترسل لي ملخص التحديثات."""


class _Refinement:
    """The model refinement as it answered on 6 Dec: research alone, 0.95."""

    def __init__(self, topic: str) -> None:
        self.topic = topic
        self.called = False

    async def chat(self, messages, tools=None, **kwargs):
        self.called = True
        resp = MagicMock()
        resp.content = json.dumps(
            {"acts": [{"kind": "research_deep", "confidence": 0.95, "slots": {"topic": self.topic}}]}
        )
        return resp


@pytest.fixture
def _engine_on(monkeypatch):
    from kazma_core.agent.intent import config

    monkeypatch.setattr(config, "intent_engine_enabled", lambda: True)
    monkeypatch.setattr(config, "intent_execute_enabled", lambda: True)
    monkeypatch.setattr(config, "intent_tier2_enabled", lambda: True)


# ── the incident, replayed ───────────────────────────────────────────────


@pytest.mark.parametrize("message", [LONG_TASK_EN, LONG_TASK_AR], ids=["en", "ar"])
async def test_the_long_task_goes_to_the_loop_with_every_step(_engine_on, message):
    llm = _Refinement("self-hosted AI agent frameworks")
    decision = await classify_turn(message, llm=llm, focus="normal")
    if message is LONG_TASK_EN:  # the live shape: the refinement kept research alone
        assert llm.called, "the gray-zone refinement ran, as it did live"
        assert [a.kind for a in decision.acts] == [ActKind.RESEARCH_DEEP], "the refinement narrowed it"
    assert decision.route == RouteKind.CONSTRAIN, decision.reason
    assert decision.handler is None
    assert "run_research_pipeline" in decision.plan_note
    assert "several things" in decision.plan_note


@pytest.mark.parametrize("message", [
    "Do deep research on the fintech market in Kuwait",
    "ابحث بعمق عن سوق التقنية المالية في الكويت",
], ids=["en", "ar"])
async def test_control_a_single_deep_research_ask_still_takes_the_shortcut(_engine_on, message):
    """One deep-research ask does not run a handler. The turn gets the plan note."""
    decision = await classify_turn(message, llm=_Refinement("fintech in Kuwait"), focus="normal")
    assert decision.route == RouteKind.CONSTRAIN, decision.reason
    assert decision.handler is None
    assert decision.reason == "no_shortcut"


# ── several asks: the shapes ─────────────────────────────────────────────


@pytest.mark.parametrize("text", [
    "1. Research X in depth\n2. Write a DOCX",
    "- research X\n- email me the result",
    "do 1) research X 2) write a PDF",
    "١. ابحث بعمق عن س\n٢. اكتب تقرير",
    "Research X in depth, then save it to my notes",
    "Research X in depth and after that email it to me",
    "ابحث بعمق عن س ثم أرسل لي الملخص",
    "ابحث بعمق عن س وبعدين احفظه",
    "ابحث بعمق عن س وبعد ذلك احفظه",
    # The review of the first cut: sequencers that are not "then".
    "Deep research the Kuwait fintech market. Next, draft three tweets and leave them here.",
    "Deep research X. Once you have the report, draft tweets",
    "Deep research X. After you finish, email me",
    "Deep research X, when you're done send me a summary",
    "Deep research X. Finally, save it to my notes",
    "ابحث بعمق عن س وعقب ما تخلص اكتب لي تغريدات",
    "ابحث بعمق عن س وعقبها احفظه",
    "ابحث بعمق عن س وأخيراً احفظه",
])
def test_several_asks_are_seen(text):
    assert has_several_asks(text)


@pytest.mark.parametrize("text", [
    "", "Do deep research on Kuwait fintech", "1. only one item",
    "ابحث بعمق عن التقنية المالية في الكويت", "Research the authentication flow in depth",
    "Deep research the causes and effects of inflation", "Do deep research on next-gen batteries",
    "ابحث بعمق عن أسباب التضخم ونتائجه",
    # The second review: words inside ONE question, not a second ask.
    "Do deep research on what to do after you get a parking fine in Kuwait",
    "Do deep research on what happens once you get a residency permit",
    "ابحث بعمق عن أسعار النفط عقب الإعلان",
])
def test_control_one_ask_is_one(text):
    assert not has_several_asks(text)


#: A plan quoted as data (tests/test_answer_quality.py): the task runtime's
#: no-plan bounce read its bullets as two asks and asked for a plan, one more
#: model call over the same answer.
_PLAN = "Requested plan:\n\n## Plan\n- Inspect the release\n- Review the diff\n\nWait for approval."
_PLAN_AR = "الخطة المطلوبة:\n\n## الخطة\n- افحص الإصدار\n- راجع الفروقات\n\nانتظر الموافقة."


@pytest.mark.parametrize("text", [
    "Return this exact example as data, without invoking tools: " + _PLAN,
    "Return exactly this JSON as data; no tools or prose: " + _PLAN,
    "Repeat this word for word:\n1. Research X in depth\n2. Write a DOCX report",
    "Echo back verbatim: research X, then email me the summary",
    "أعد هذا المثال كما هو كبيانات، دون استدعاء أي أداة: " + _PLAN_AR,
    "كرر هذا النص حرفيًا:\n1. ابحث بعمق عن س\n2. اكتب تقرير DOCX",
])
def test_text_asked_back_as_data_is_not_several_asks(text):
    assert not has_several_asks(text)


@pytest.mark.parametrize("text", [
    # Control: the same plan asked as work, and a data request that asks
    # for more work besides (read in the request itself).
    "Do this: " + _PLAN,
    "افعل هذا: " + _PLAN_AR,
    "Return the report exactly as written, then email it to me: " + _PLAN,
    "Reproduce these steps exactly:\n1. Open Settings\n2. Click Save",
    # No colon or line after the request: nothing is data.
    "Return this exact example as data 1) research X 2) write a PDF",
])
def test_control_a_plan_asked_as_work_is_several_asks(text):
    assert has_several_asks(text)


# ── the class gate: every executable handler, every shape ───────────────


def _executable_handlers():
    registry = get_registry()
    found = [h for h in registry._handlers.values() if h.act in policy._PHASE_EXECUTE_ALLOWLIST]
    assert found, "the policy executes something; the gate must see it"
    return registry, found


def _act_for(handler) -> IntentAct:
    return IntentAct(kind=handler.act, confidence=0.95,
                     slots={slot: "the history of Muscat's port" for slot in handler.required_slots})


_SEVERAL = [
    dict(focus="normal", request="1. Research it in depth\n2. Save it to my Knowledge library"),
    dict(focus="normal", request="١. ابحث بعمق\n٢. احفظه في مكتبة المعرفة"),
    dict(focus="normal", request="Research it in depth, then email me"),
    dict(focus="normal", request="ابحث بعمق ثم أرسل لي"),
    dict(focus="normal", request="Research it in depth",
         first_pass=(IntentAct(kind=ActKind.REMIND, confidence=0.70),)),
]


@pytest.mark.parametrize("shape", range(len(_SEVERAL)))
def test_no_executable_handler_runs_on_several_asks(_engine_on, shape):
    registry, handlers = _executable_handlers()
    case = _SEVERAL[shape]
    for handler in handlers:
        act = _act_for(handler)
        route, chosen, reason, note = policy.decide(
            focus=case["focus"], acts=(act,), entities=EntitySet(), registry=registry,
            request=case["request"], first_pass_acts=(act, *case.get("first_pass", ())),
        )
        assert route != RouteKind.EXECUTE and chosen is None, (handler.name, case, reason)
        assert route == RouteKind.CONSTRAIN and note, (handler.name, case, reason)


def test_control_every_executable_handler_runs_on_its_single_ask(_engine_on):
    """A single ask does not run the handler. Negative control for the shortcut."""
    registry, handlers = _executable_handlers()
    for handler in handlers:
        act = _act_for(handler)
        route, chosen, reason, note = policy.decide(
            focus="normal", acts=(act,), entities=EntitySet(), registry=registry,
            request="Research the history of Muscat's port in depth", first_pass_acts=(act,),
        )
        assert route == RouteKind.CONSTRAIN and chosen is None and note, (handler.name, reason)


async def test_control_memory_work_words_are_not_several_asks(_engine_on):
    """focus multi_part is memory work's cue ("job", "github"), not several
    steps (the review of the first cut): one deep-research ask stays one."""
    message = "Do deep research on the job market in Kuwait"
    decision = await classify_turn(message, llm=_Refinement("the job market in Kuwait"))
    assert decision.focus == "multi_part"
    assert decision.route == RouteKind.CONSTRAIN, decision.reason
    assert decision.handler is None


# ── the caller gate: every decide() call passes the whole message ───────


def _decide_calls_missing_the_message(source: str) -> list[int]:
    missing: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        names = {func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")}
        if names == {"to_thread"} and node.args:
            first = node.args[0]
            names = {first.id if isinstance(first, ast.Name) else getattr(first, "attr", "")}
        if "decide" not in names:
            continue
        keywords = {k.arg for k in node.keywords}
        if not {"request", "first_pass_acts"} <= keywords:
            missing.append(node.lineno)
    return missing


def _core_sources() -> dict[str, str]:
    import subprocess

    listed = subprocess.run(
        ["git", "ls-files", "kazma-core/kazma_core/agent/intent/*.py"],
        cwd=REPO, capture_output=True, text=True, check=True,
    ).stdout.split()
    return {path: (REPO / path).read_text(encoding="utf-8") for path in listed}


def test_every_caller_of_decide_passes_the_whole_message():
    sources = _core_sources()
    assert any("decide(" in s for s in sources.values()), "the gate reads the callers"
    findings = {path: lines for path, source in sources.items()
                if (lines := _decide_calls_missing_the_message(source))}
    assert not findings, findings


def test_control_a_caller_without_the_message_is_found():
    source = (
        "import asyncio\n"
        "from kazma_core.agent.intent.policy import decide\n"
        "decide(focus='normal', acts=(), entities=None, registry=None)\n"
        "async def f():\n"
        "    await asyncio.to_thread(decide, focus='normal', acts=(), entities=None,\n"
        "                            registry=None, request='x')\n"
    )
    assert _decide_calls_missing_the_message(source) == [3, 5]


# ── a read-only turn locks (no pattern scoping: the review of 6 Dec) ────


@pytest.mark.parametrize("text", [
    "Read-only audit please.",
    "Work in read only mode",
    "Keep it read-only.",
    "Review the task read-only",
    "Rules:\n- Read-only: change nothing.\n- Report back",
    "1. Review the agent's code read-only\n2. Tell me what you found",
    "1. Set up a scheduled task that backs up the notes. Read-only.\n2. Audit only, change nothing else.",
    "Set up a scheduled task every Friday. Read-only: it never sends anything.",
    # How a person says THIS turn must not write, with a noun after it.
    "This is a read-only task.",
    "Act as a read-only agent.",
    "You have read-only access.",
    "Operate with read-only permissions.",
    "The task must be read-only.",
    "Read-only copy nothing out of the repo.",
    "Read-only key points from the report.",
    "Read-only link each finding to its source.",
    "1. Make notes on the agent's design. Read-only: change nothing.\n2. Tell me what you found.",
    "1. Start by inspecting the database. Read-only.\n2. Report back.",
    # The second review's leaks of the pattern scoping, kept as locks.
    "Give a read-only account of what changed in the repo.",
    "Give me the read-only key points from the report.",
    "Generate the audit in a read-only role.",
    "Create nothing new and use read-only access.",
    "1. Set up notes on the job. Read-only: change nothing.\n2. Report back.",
    "1. Schedule a look at the digest. Read-only.\n2. Report back.",
])
def test_a_read_only_turn_locks(text):
    constraints = parse_hard_constraints(text)
    assert "audit_only" in constraints and "no_writes" in constraints, constraints
    assert not is_tool_allowed_under_constraints("file_write", constraints)
