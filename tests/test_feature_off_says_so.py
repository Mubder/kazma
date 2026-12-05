"""A feature that is off is said, never stood in for (2026-12-05).

The owner turned Research off for a member and asked, as the member,
"Research the history of Muscat's port". The intent engine found the act
(``research``, 0.9) and, with no handler to run, added its plan note: "Use at
least 2 web_search calls plus read_url_to_file for depth". The member still
had Web, so Kazma searched and read by hand for ~800k tokens, and the owner
read that as Research still on.

Now:

* a request whose work needs a feature that is off for the person gets a
  turn note telling the model to say so first, in the person's language,
  and to start nothing in its place (``features.intent_feature_note``, set
  by the supervisor in place of the plan note);
* People says what each feature switch covers, in English and Arabic --
  Web's says that turning Research off alone does not stop web lookups.

Through a real turn of the supervisor graph with Spaces enforced and two
people (the Spaces matrix): the person without Research gets the note and
no research tool; the person with it gets no note (the control); and the
supervisor as it was sent the manual-research plan note (the old code).
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from kazma_core.spaces import features, people, scope, threads
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID
from kazma_ui.i18n import TRANSLATIONS

from tests._space_matrix import Matrix

pytestmark = pytest.mark.real_features

ASKED = "Research the history of Muscat's port"
ASKED_AR = "ابحث في تاريخ ميناء مسقط"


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


# ── the note ─────────────────────────────────────────────────────────────


def test_research_off_with_web_on_says_so_and_offers_a_quick_search(matrix) -> None:
    _off(matrix, "research")
    with matrix.as_b():
        note = features.intent_feature_note(["research"], ASKED)
        deep = features.intent_feature_note(["research_deep"], ASKED)
        arabic = features.intent_feature_note(["research"], ASKED_AR)
    assert note.startswith("INTENT ENGINE:") and note == deep
    assert "Deep research is off for you on this Kazma. I can do a quick web search instead" in note
    assert "no run of web searches and page reads" in note
    assert "البحث المعمّق غير مفعّل لك" in arabic and "Deep research is off" not in arabic


def test_research_and_web_off_says_both(matrix) -> None:
    _off(matrix, "research", "web")
    with matrix.as_b():
        note = features.intent_feature_note(["research"], ASKED)
    assert "and so is the web" in note and "quick web search instead" not in note


def test_another_feature_is_named_in_the_persons_words(matrix) -> None:
    with matrix.as_b():  # a new person has no Swarm (N18)
        note = features.intent_feature_note(["swarm"], "send this to the swarm")
    assert "Swarm is off for you on this Kazma" in note


def test_control_no_note_with_the_feature_on_or_spaces_off(matrix, monkeypatch) -> None:
    with matrix.as_a():
        assert features.intent_feature_note(["research", "general"], ASKED) == ""
        assert features.intent_feature_note(["general"], ASKED) == ""
    _off(matrix, "research")
    monkeypatch.setattr(scope, "_enforced", False)
    with matrix.as_b():
        assert features.intent_feature_note(["research"], ASKED) == ""


def test_every_intent_act_names_a_feature() -> None:
    from kazma_core.agent.intent.types import ActKind

    assert set(features.INTENT_ACTS) <= {kind.value for kind in ActKind}
    assert set(features.INTENT_ACTS.values()) <= set(features.FEATURES)
    # Every act whose plan note sends the model to work names that work's feature.
    assert {"research", "research_deep", "document_generate", "swarm"} <= set(features.INTENT_ACTS)


# ── a real turn ──────────────────────────────────────────────────────────


class _Model:
    """A model that answers in one line and keeps what each call was sent."""

    def __init__(self) -> None:
        self.sent: list[list] = []

    async def chat(self, *args, **kwargs):
        from kazma_core.llm_provider import LLMResponse

        self.sent.append(list(kwargs.get("messages") or (args[0] if args else [])))
        return LLMResponse(content="An answer.", tool_calls=[], finish_reason="stop", model="stub",
                           usage={"total_tokens": 2}, cost_usd=0.0)


def _turn(space: str, account: str, text: str) -> list[str]:
    """A real supervisor turn; the system notes the model's first call held."""
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.turn import run_agent_turn
    from kazma_core.authority import create_authority
    from kazma_core.cost_breaker import create_cost_breaker
    from kazma_core.tracing import KazmaTracer

    model = _Model()
    graph = build_supervisor_graph(
        llm=model, system_prompt="You are Kazma.", tool_definitions=[], tool_executor=None,
        cost_breaker=create_cost_breaker(), authority=create_authority(model="test", window=128000),
        tracer=KazmaTracer(backend="console"),
    )
    thread_id = f"t-off-{uuid.uuid4().hex[:8]}"
    threads.record_thread(thread_id, space, account)
    result = asyncio.run(run_agent_turn(graph=graph, thread_id=thread_id,
                                        state={"messages": [{"role": "user", "content": text}]}, persist=False))
    assert not result.error, result.error
    assert model.sent, "the model was called"
    first = model.sent[-1]
    return [str(m.get("content") or "") for m in first if isinstance(m, dict) and m.get("role") == "system"]


def _intent_notes(notes: list[str]) -> list[str]:
    return [n for n in notes if n.startswith("INTENT ENGINE")]


def test_a_turn_asking_for_research_that_is_off_says_so(matrix) -> None:
    _off(matrix, "research")
    notes = _intent_notes(_turn(Matrix.SPACE_B, matrix.account_b, ASKED))
    assert len(notes) == 1, notes
    assert "Deep research is off for you" in notes[0]
    assert "web_search` calls" not in notes[0]
    # And no research tool is offered to them.
    with matrix.as_b():
        grants = features.grants_here()
    assert features.tool_refusal("run_research_pipeline", grants)
    assert features.tool_refusal("start_deep_research", grants)


def test_control_a_person_with_research_gets_no_such_note(matrix) -> None:
    notes = _intent_notes(_turn(Matrix.SPACE_A, matrix.account_a, ASKED))
    assert not any("is off for you" in n for n in notes), notes


def test_control_the_supervisor_as_it_was_sent_the_manual_research_plan(matrix, monkeypatch) -> None:
    """The old code: no feature note, so the plan note for a research act
    told the model to search and read by hand."""
    from kazma_core.agent import graph_supervisor

    async def as_before(decision, _text):
        return decision

    monkeypatch.setattr(graph_supervisor, "_feature_off_decision", as_before)
    _off(matrix, "research")
    notes = _intent_notes(_turn(Matrix.SPACE_B, matrix.account_b, ASKED))
    assert notes and "web_search" in notes[0], notes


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
    from pathlib import Path

    page = (Path(__file__).resolve().parents[1] / "kazma-ui/kazma_ui/templates/settings.html").read_text(
        encoding="utf-8")
    assert "window.t('settings.feature_means.' + f.id)" in page
    assert 'id="people-feature-means"' in page
