"""A feature that is off is said, never stood in for (2026-12-05).

The owner turned Research off for a member and asked, as the member,
"Research the history of Muscat's port". The intent engine found the act
(``research``, 0.9 after its refinement step) and, with no handler to run,
added its plan note: "Use at least 2 web_search calls plus read_url_to_file
for depth". The member still had Web, so Kazma searched and read by hand for
~800k tokens, and the owner read that as Research still on.

Now (``features.intent_feature_plan``, applied by the supervisor's
``_feature_off_decision``), from the primary act only:

* the work would really start (deep research, an act at or above the
  intent engine's execute threshold, the feature's command): the model says
  it is off, first, in the person's language, and starts nothing in its
  place;
* plain research with Web on, below that threshold ("look up the weather"):
  the plan becomes "one quick search is fine" -- nobody is told anything is
  off;
* a loose word for another feature ("what is a multi-agent system?", "the
  bee swarm"): the plan is dropped and the question is answered (review of
  b8814f3ce, H1: these were told "Swarm is off for you ... Then stop.").

Arabic asks are found like English ones (M2), and the hints that pushed
manual research -- the R4 route hint, the pipeline and more-sources nudges
-- say nothing for a person without Research (M3, with a class gate on
their callers).

People says what each feature switch covers, in English and Arabic.

Through real turns of the supervisor graph with Spaces enforced and two
people (the Spaces matrix); the person with the feature and the supervisor
as it was are the controls.
"""

from __future__ import annotations

import ast
import asyncio
import json
import subprocess
import uuid
from pathlib import Path

import pytest
from kazma_core.spaces import features, people, scope, threads
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID
from kazma_ui.i18n import TRANSLATIONS

from tests._space_matrix import Matrix

pytestmark = pytest.mark.real_features

REPO = Path(__file__).resolve().parents[1]
ASKED = "Research the history of Muscat's port"
ASKED_AR = "ابحث في تاريخ ميناء مسقط"
DEEP_AR = "ابحث بعمق في تاريخ ميناء مسقط"
#: Live's refinement: the request read as research at 0.9.
SURE_RESEARCH = {"acts": [{"kind": "research", "confidence": 0.9}]}


@pytest.fixture(autouse=True)
def _no_real_models(monkeypatch):
    from tests._no_models import finish_turn_memory, keep_models_out

    keep_models_out(monkeypatch, llm=False)
    yield
    finish_turn_memory()


@pytest.fixture
def matrix(monkeypatch):
    monkeypatch.delenv("KAZMA_PRODUCTION", raising=False)
    monkeypatch.setattr(scope, "_enforced", True)
    with Matrix() as made:
        yield made


def _off(matrix: Matrix, *names: str) -> None:
    people.set_features(matrix.account_b, {name: False for name in names}, by=OWNER_ACCOUNT_ID)


# ── the plan, read directly ──────────────────────────────────────────────


def test_research_the_engine_is_sure_of_says_so_and_offers_a_quick_search(matrix) -> None:
    _off(matrix, "research")
    with matrix.as_b():
        kind, note = features.intent_feature_plan([("research", 0.9, "llm")], ASKED)
        deep_kind, deep = features.intent_feature_plan([("research_deep", 0.86, "heuristic")], ASKED)
        _ar, arabic = features.intent_feature_plan([("research", 0.9, "llm")], ASKED_AR)
    assert kind == deep_kind == features.SAY_OFF and note == deep
    assert note.startswith("INTENT ENGINE:")
    assert "Deep research is off for you on this Kazma. I can do a quick web search instead" in note
    assert "no run of web searches and page reads" in note
    assert "البحث المعمّق غير مفعّل لك" in arabic and "Deep research is off" not in arabic


def test_a_loose_research_word_with_web_on_allows_one_quick_search(matrix) -> None:
    _off(matrix, "research")
    with matrix.as_b():
        kind, note = features.intent_feature_plan([("research", 0.70, "heuristic")],
                                                  "Look up the weather in Muscat today")
    assert kind == features.QUICK_SEARCH
    assert "one quick web search is fine" in note and "is off for you" not in note


def test_the_research_command_is_sure(matrix) -> None:
    _off(matrix, "research")
    with matrix.as_b():
        kind, _note = features.intent_feature_plan([("research", 0.70, "heuristic")], "/research tides")
    assert kind == features.SAY_OFF


def test_research_and_web_off_says_both(matrix) -> None:
    _off(matrix, "research", "web")
    with matrix.as_b():
        _kind, note = features.intent_feature_plan([("research", 0.9, "llm")], ASKED)
        loose = features.intent_feature_plan([("research", 0.70, "heuristic")], "look up the weather")
    assert "and so is the web" in note and "quick web search instead" not in note
    assert loose == (features.DROP_PLAN, "")


def test_a_loose_swarm_word_drops_the_plan_and_refuses_nothing(matrix) -> None:
    with matrix.as_b():  # a new person has no Swarm (N18)
        loose = features.intent_feature_plan([("swarm", 0.80, "heuristic")], "What is a multi-agent system?")
        sure = features.intent_feature_plan([("swarm", 0.80, "heuristic")], "/swarm split this job")
    assert loose == (features.DROP_PLAN, "")
    assert sure[0] == features.SAY_OFF and "Swarm is off for you on this Kazma" in sure[1]


def test_control_no_change_with_the_feature_on_or_spaces_off(matrix, monkeypatch) -> None:
    with matrix.as_a():
        assert features.intent_feature_plan([("research", 0.9, "llm"), ("general", 0.35, "x")], ASKED) is None
        assert features.intent_feature_plan([("general", 0.35, "heuristic")], ASKED) is None
    _off(matrix, "research")
    monkeypatch.setattr(scope, "_enforced", False)
    with matrix.as_b():
        assert features.intent_feature_plan([("research", 0.9, "llm")], ASKED) is None


def test_every_intent_act_names_a_feature() -> None:
    from kazma_core.agent.intent.types import ActKind

    assert set(features.INTENT_ACTS) <= {kind.value for kind in ActKind}
    assert set(features.INTENT_ACTS.values()) <= set(features.FEATURES)
    assert {"research", "research_deep", "document_generate", "swarm"} <= set(features.INTENT_ACTS)


# ── real turns ───────────────────────────────────────────────────────────


class _Model:
    """A model that answers in one line and keeps what each call was sent.
    With *refine* it plays the intent engine's refinement step (the call
    that opens "Classify this user request") with that JSON, as live did."""

    def __init__(self, refine: dict | None = None) -> None:
        self.sent: list[list] = []
        self.refine = refine

    async def chat(self, *args, **kwargs):
        from kazma_core.llm_provider import LLMResponse

        messages = list(kwargs.get("messages") or (args[0] if args else []))
        asks_refinement = any(str((m or {}).get("content") or "").startswith("Classify this user request")
                              for m in messages if isinstance(m, dict))
        content = json.dumps(self.refine) if asks_refinement and self.refine else "An answer."
        if not asks_refinement:
            self.sent.append(messages)
        return LLMResponse(content=content, tool_calls=[], finish_reason="stop", model="stub",
                           usage={"total_tokens": 2}, cost_usd=0.0)


def _tool(name: str) -> dict:
    return {"type": "function", "function": {"name": name, "description": name,
                                             "parameters": {"type": "object", "properties": {}}}}


def _turn(space: str, account: str, text: str, *, refine: dict | None = None,
          tools: tuple[str, ...] = ()) -> list[str]:
    """A real supervisor turn; the system notes the model's answer call held."""
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.turn import run_agent_turn
    from kazma_core.authority import create_authority
    from kazma_core.cost_breaker import create_cost_breaker
    from kazma_core.tracing import KazmaTracer

    model = _Model(refine)
    graph = build_supervisor_graph(
        llm=model, system_prompt="You are Kazma.", tool_definitions=[_tool(n) for n in tools], tool_executor=None,
        cost_breaker=create_cost_breaker(), authority=create_authority(model="test", window=128000),
        tracer=KazmaTracer(backend="console"),
    )
    thread_id = f"t-off-{uuid.uuid4().hex[:8]}"
    threads.record_thread(thread_id, space, account)
    result = asyncio.run(run_agent_turn(graph=graph, thread_id=thread_id,
                                        state={"messages": [{"role": "user", "content": text}]}, persist=False))
    assert not result.error, result.error
    assert model.sent, "the model was called"
    return [str(m.get("content") or "") for m in model.sent[-1] if isinstance(m, dict) and m.get("role") == "system"]


def _intent_notes(notes: list[str]) -> list[str]:
    return [n for n in notes if n.startswith("INTENT ENGINE")]


@pytest.mark.parametrize("text", [ASKED, ASKED_AR])
def test_a_turn_asking_for_research_that_is_off_says_so(matrix, text) -> None:
    _off(matrix, "research")
    notes = _intent_notes(_turn(Matrix.SPACE_B, matrix.account_b, text, refine=SURE_RESEARCH))
    assert len(notes) == 1, notes
    said = "البحث المعمّق غير مفعّل لك" if text == ASKED_AR else "Deep research is off for you"
    assert said in notes[0] and "web_search` calls" not in notes[0]
    with matrix.as_b():
        grants = features.grants_here()
    assert features.tool_refusal("run_research_pipeline", grants)
    assert features.tool_refusal("start_deep_research", grants)


def test_an_arabic_deep_research_ask_is_found_with_no_refinement(matrix) -> None:
    """M2: "ابحث بعمق في ..." was general chat; it is deep research now."""
    _off(matrix, "research")
    notes = _intent_notes(_turn(Matrix.SPACE_B, matrix.account_b, DEEP_AR))
    assert notes and "البحث المعمّق غير مفعّل لك" in notes[0], notes


@pytest.mark.parametrize("text", [
    "What is a multi-agent system?", "How do I fan out requests in Go?", "Tell me about the bee swarm",
    "اشرح كيف تعمل عدة وكلاء معا",
])
def test_a_question_that_only_names_the_swarm_is_answered(matrix, text) -> None:
    """H1: Swarm is off for every new member; a question about multi-agent
    systems is a question, not swarm work."""
    notes = _intent_notes(_turn(Matrix.SPACE_B, matrix.account_b, text))
    assert not any("is off for you" in n or "Then stop" in n for n in notes), notes


@pytest.mark.parametrize("text", ["Look up the weather in Muscat today", "Find out what time the match starts",
                                  "دوّر لي على حالة الطقس في مسقط اليوم"])
def test_a_quick_lookup_with_research_off_and_web_on_is_not_refused(matrix, text) -> None:
    """H1: with Research off and Web on, a lookup gets one quick search; the
    person is not told deep research is off (People's own words)."""
    _off(matrix, "research")
    notes = _intent_notes(_turn(Matrix.SPACE_B, matrix.account_b, text))
    assert len(notes) == 1 and "one quick web search is fine" in notes[0], notes
    assert "is off for you" not in notes[0]


def test_control_a_person_with_research_gets_no_such_note(matrix) -> None:
    notes = _intent_notes(_turn(Matrix.SPACE_A, matrix.account_a, ASKED, refine=SURE_RESEARCH))
    assert not any("is off for you" in n for n in notes), notes


def test_control_the_supervisor_as_it_was_sent_the_manual_research_plan(matrix, monkeypatch) -> None:
    """The old code: no feature plan, so the plan note for a research act
    told the model to search and read by hand."""
    from kazma_core.agent import graph_supervisor

    async def as_before(decision, _text):
        return decision

    monkeypatch.setattr(graph_supervisor, "_feature_off_decision", as_before)
    _off(matrix, "research")
    notes = _intent_notes(_turn(Matrix.SPACE_B, matrix.account_b, ASKED, refine=SURE_RESEARCH))
    assert notes and "web_search" in notes[0], notes


# ── the hints that pushed manual research (M3) ───────────────────────────

DEEP_ASK = "do a deep research on the history of Muscat's port"
RESEARCH_TOOLS = ("run_research_pipeline", "web_search", "read_url_to_file")


def test_no_deep_research_route_for_a_person_without_research(matrix) -> None:
    _off(matrix, "research")
    notes = _turn(Matrix.SPACE_B, matrix.account_b, DEEP_ASK, tools=RESEARCH_TOOLS)
    assert not any(n.startswith("DEEP RESEARCH ROUTE") for n in notes), notes
    # Control: the person with Research is routed to the pipeline.
    notes = _turn(Matrix.SPACE_A, matrix.account_a, DEEP_ASK, tools=RESEARCH_TOOLS)
    assert any(n.startswith("DEEP RESEARCH ROUTE") for n in notes), notes


def test_the_tool_worker_nudges_only_where_research_is_on(matrix) -> None:
    from kazma_core.agent.research_policy import research_on_here, should_nudge_more_sources, should_prefer_pipeline

    _off(matrix, "research")
    msgs = [{"role": "user", "content": "Deep research on solid state batteries"}]
    with matrix.as_b():
        on_b = research_on_here()
    with matrix.as_a():
        on_a = research_on_here()
    assert on_b is False and on_a is True
    assert should_prefer_pipeline(msgs, ["web_search"], research_on=on_b) is None
    assert should_nudge_more_sources(msgs, ["web_search"], research_on=on_b) is None
    assert should_prefer_pipeline(msgs, ["web_search"], research_on=on_a)  # control
    assert should_nudge_more_sources(msgs, ["web_search"], research_on=on_a)


#: The functions whose words push research on; every product caller says
#: whether Research is on for the person (``research_on=``).
RESEARCH_PUSHERS = ("deep_research_route_hint", "should_prefer_pipeline", "should_nudge_more_sources")


def _callers_without_the_flag(sources: dict[str, str]) -> list[str]:
    out = []
    for path, text in sorted(sources.items()):
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name in RESEARCH_PUSHERS and not any(k.arg == "research_on" for k in node.keywords):
                out.append(f"{path}:{node.lineno} {name}")
    return out


def _product_sources() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "kazma-core", "kazma-ui", "kazma-gateway", "kazma-skills",
                             "kazma-cli", "kazma-tui"], cwd=REPO, capture_output=True, text=True,
                            check=True).stdout.split()
    return {p: (REPO / p).read_text(encoding="utf-8") for p in listed
            if p.endswith(".py") and "/tests/" not in p}


def test_every_research_push_asks_whether_research_is_on() -> None:
    sources = _product_sources()
    assert _callers_without_the_flag(sources) == []
    called = sum(text.count(name + "(") for text in sources.values() for name in RESEARCH_PUSHERS)
    assert called >= 6, "the definitions and their callers are read"


def test_control_a_caller_without_the_flag_is_found() -> None:
    planted = {"kazma-core/kazma_core/planted.py": "hint = deep_research_route_hint(text)\n"}
    assert _callers_without_the_flag(planted) == ["kazma-core/kazma_core/planted.py:1 deep_research_route_hint"]


# ── People says what each switch covers ──────────────────────────────────


def _means_missing(feature_ids) -> list[str]:
    out = []
    for fid in feature_ids:
        entry = TRANSLATIONS.get(f"settings.feature_means.{fid}") or {}
        if not entry.get("en") or not entry.get("ar") or entry["en"] == entry["ar"]:
            out.append(fid)
    return out


def test_every_feature_says_what_it_covers_in_both_languages() -> None:
    assert _means_missing(features.FEATURES) == []
    means = {fid: TRANSLATIONS[f"settings.feature_means.{fid}"] for fid in ("research", "web")}
    assert "Web" in means["research"]["en"] and "الويب" in means["research"]["ar"]
    assert "Research off" in means["web"]["en"] and "تعطيل البحث" in means["web"]["ar"]


def test_control_a_feature_without_its_words_is_found() -> None:
    assert _means_missing([*features.FEATURES, "planted"]) == ["planted"]


def test_the_people_page_shows_the_words() -> None:
    page = (REPO / "kazma-ui/kazma_ui/templates/settings.html").read_text(encoding="utf-8")
    assert "window.t('settings.feature_means.' + f.id)" in page
    assert 'id="people-feature-means"' in page
