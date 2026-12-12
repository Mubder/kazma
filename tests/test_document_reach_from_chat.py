"""Chat reaches a person's uploaded documents (the owner's live test, 2026-12-06).

Asked "In my uploaded document kazma-live-test-2026-12-06.md, what day and
time did the design meeting move to?", the agent read the projects folder,
searched files by name, asked to list the computer's folders and to open
Kazma's own data folder, then said "re-upload it into the workspace"
(293,843 tokens, 66 s). ``document_read`` was offered, but it takes a
``document_id`` and nothing in the turn named one or said the library existed.

Now a message that speaks of the person's documents gets a turn note listing
them by name and id, inside their space (``documents.chat_reach``), and the
document tools with it (``agent.tool_offer``). Through the real supervisor
graph in English and Arabic, a model that reads only what the call carries
finds the id and calls ``document_read``; with the note taken away (the old
turn) the id is nowhere in the call. The phrasings a person uses, in both
languages, each reach the document tools; ordinary messages do not.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import pytest
from kazma_core.documents import chat_reach
from kazma_core.documents.chat_reach import names_my_documents
from kazma_core.llm_provider import LLMResponse, ToolCall

DOC_ID = "doc-7f3a9c"
TITLE = "kazma-live-test-2026-12-06.md"
CONTENT = "Design meeting moved to Thursday at 3 pm (was Tuesday 10 am)."

#: How people speak of a document they uploaded. Each must reach the tools.
MY_DOCUMENT_EN = (
    "In my uploaded document kazma-live-test-2026-12-06.md, what day did the meeting move to?",
    "What does my document say about the budget?",
    "Summarise the file I uploaded yesterday",
    "In the PDF I just uploaded, who signed?",
    "I uploaded a report, can you read it?",
    "Check my documents for the contract",
    "Open the document I added on the documents page",
    "what's in my uploads",
    "The doc I shared earlier - what's the deadline?",
)
MY_DOCUMENT_AR = (
    "في مستندي kazma-live-test-2026-12-06.md، متى صار اجتماع التصميم؟",
    "شنو مكتوب في الملف اللي رفعته؟",
    "لخص لي المستند اللي رفعته أمس",
    "اقرأ ملفي وقل لي الموعد",
    "في مستنداتي فيه عقد، شنو مدته؟",
    "الوثيقة التي رفعتها، ما هو التاريخ فيها؟",
    "شوف المستند المرفوع وقول لي الخلاصة",
    "افتح صفحة المستندات وشوف آخر ملف",
)
#: Ordinary messages: no note, no document tools.
NOT_MY_DOCUMENT = (
    "Thanks! Can you explain what a budget is?",
    "شكراً، شنو هي الميزانية؟",
    "Write me a short poem about the sea",
    "اكتب لي قصيدة قصيرة عن البحر",
    "What's the weather in Kuwait City?",
    "كم درجة الحرارة في الكويت؟",
)


# ── the one decision: does a message speak of the person's documents ────


@pytest.mark.parametrize("text", MY_DOCUMENT_EN + MY_DOCUMENT_AR)
def test_every_phrasing_reaches_the_document_tools(text):
    from kazma_core.agent.tool_offer import offer_for_turn
    from kazma_core.agent.tool_registry import LocalToolRegistry

    assert names_my_documents(text), text
    offered = {(d.get("function") or {}).get("name") for d in offer_for_turn(
        LocalToolRegistry(include_builtins=True).get_tool_definitions(), user_text=text).definitions}
    assert {"document_read", "document_status"} <= offered, text


@pytest.mark.parametrize("text", NOT_MY_DOCUMENT)
def test_an_ordinary_message_is_not_about_their_documents(text):
    from kazma_core.agent.tool_offer import offer_for_turn
    from kazma_core.agent.tool_registry import LocalToolRegistry

    assert not names_my_documents(text)
    offered = {(d.get("function") or {}).get("name") for d in offer_for_turn(
        LocalToolRegistry(include_builtins=True).get_tool_definitions(), user_text=text).definitions}
    assert "document_read" not in offered


def test_the_intent_engine_asks_the_same_decision():
    from kazma_core.agent.intent.heuristics import detect_acts

    for text in (MY_DOCUMENT_EN[0], MY_DOCUMENT_AR[1]):
        kinds = {a.kind for a in detect_acts(text)}
        assert "document_intel" in kinds, text


# ── the note: their documents, in their space ─────────────────────────────


class _Service:
    """The document service as the chat sees it: one space's documents."""

    worker_running = True

    def __init__(self) -> None:
        self.listed: list[tuple[str, str]] = []
        self.read: list[str] = []
        self.rows = {
            "space-a": [
                {"document_id": "doc-old", "title": "groceries.txt", "state": "ready",
                 "created_at": "2026-11-01T09:00:00"},
                {"document_id": DOC_ID, "title": TITLE, "state": "ready",
                 "created_at": "2026-12-06T04:10:00"},
            ],
            "space-b": [
                {"document_id": "doc-b", "title": "secret-plan.md", "state": "ready",
                 "created_at": "2026-12-07T00:00:00"},
            ],
        }

    def list_documents(self, *, tenant_id: str, actor_id: str) -> list[dict[str, Any]]:
        self.listed.append((tenant_id, actor_id))
        return list(self.rows.get(tenant_id, []))

    def get_content(self, *, tenant_id, actor_id, document_id, page=None, offset=0, max_chars=0):
        self.read.append(document_id)
        assert tenant_id == "space-a" and document_id == DOC_ID
        return {"text": CONTENT, "continuation": {"has_more": False}}

    async def start_workers(self) -> None:  # pragma: no cover - running already
        return None


@pytest.fixture
def library(monkeypatch):
    from kazma_core.documents import ingestion, principal

    service = _Service()
    monkeypatch.setattr(ingestion, "_singleton", service)
    monkeypatch.setattr(principal, "surface_scope",
                        lambda svc, **kw: principal.DocumentScope(tenant_id="space-a", actor_id="owner"))
    return service


def test_the_note_lists_their_documents_by_name_and_id_in_their_space(library):
    note = chat_reach.documents_note(MY_DOCUMENT_EN[0])
    assert note and note.startswith('<kazma:data source="documents"')
    assert TITLE in note and DOC_ID in note and "groceries.txt" in note
    assert "secret-plan.md" not in note, "another space's document"
    assert library.listed == [("space-a", "owner")]
    assert note.index(TITLE) < note.index("groceries.txt"), "newest first"
    assert "document_read" in note.split("</kazma:data>")[-1], "the instruction is outside the fence"


def test_a_file_name_of_theirs_brings_the_note_and_one_not_theirs_does_not(library):
    assert chat_reach.documents_note(f"what's in {TITLE}?")
    assert chat_reach.documents_note("fix the bug in setup.md") is None


def test_no_note_without_the_document_service(monkeypatch):
    from kazma_core.documents import ingestion

    monkeypatch.setattr(ingestion, "_singleton", None)
    assert chat_reach.documents_note(MY_DOCUMENT_EN[1]) is None


def test_a_person_without_documents_gets_no_note(library, monkeypatch):
    monkeypatch.setattr(chat_reach, "_features_allow", lambda: False)
    assert chat_reach.documents_note(MY_DOCUMENT_EN[1]) is None


def test_no_documents_says_so(library):
    library.rows["space-a"] = []
    note = chat_reach.documents_note(MY_DOCUMENT_AR[1])
    assert note and "no documents" in note


# ── the real turn, in English and Arabic ──────────────────────────────────


class _Reader:
    """A model that knows only what the call carries: it reads the id of the
    document the question names from the call, or gives up."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[dict[str, Any]], set[str]]] = []

    async def chat(self, *, messages, tools=None, model=None, **kwargs):
        offered = {(t.get("function") or {}).get("name") for t in tools or []}
        self.calls.append(([dict(m) for m in messages], offered))
        last = messages[-1]
        if last.get("role") == "tool":
            return LLMResponse(content=f"From your document: {last.get('content')}", tool_calls=[],
                               finish_reason="stop", model="stub", usage={"total_tokens": 1}, cost_usd=0.0)
        carried = "\n".join(str(m.get("content") or "") for m in messages)
        found = re.search(re.escape(TITLE) + r" \| document_id: (\S+)", carried)
        if found and "document_read" in offered:
            return LLMResponse(content="", finish_reason="tool_calls", model="stub", cost_usd=0.0,
                               usage={"total_tokens": 1},
                               tool_calls=[ToolCall(id="r1", name="document_read",
                                                    arguments={"document_id": found.group(1)})])
        return LLMResponse(content="Please re-upload it into the workspace.", tool_calls=[],
                           finish_reason="stop", model="stub", usage={"total_tokens": 1}, cost_usd=0.0)


def _turn(monkeypatch, question: str) -> tuple[dict[str, Any], _Reader]:
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.tool_registry import LocalToolRegistry
    from kazma_core.authority import create_authority
    from kazma_core.cost_breaker import create_cost_breaker
    from kazma_core.runtime import live_llm
    from kazma_core.tracing import KazmaTracer

    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch, llm=False)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    llm = _Reader()
    monkeypatch.setattr(live_llm, "resolve_live_client", lambda fallback, **kw: (llm, None))
    registry = LocalToolRegistry(include_builtins=True)
    graph = build_supervisor_graph(
        llm=llm, system_prompt="You are Kazma.", tool_definitions=registry.get_tool_definitions(),
        tool_executor=registry, cost_breaker=create_cost_breaker(),
        authority=create_authority(model="test", window=128000), tracer=KazmaTracer(backend="console"),
    )
    out = asyncio.run(graph.ainvoke({"messages": [{"role": "user", "content": question}], "iteration": 0},
                                    {"configurable": {"thread_id": f"docs-{abs(hash(question)) % 10**8}"},
                                     "recursion_limit": 40}))
    return out, llm


@pytest.mark.parametrize("question", [MY_DOCUMENT_EN[0], MY_DOCUMENT_AR[0]], ids=["en", "ar"])
def test_a_real_turn_reads_the_uploaded_document(monkeypatch, library, question):
    out, llm = _turn(monkeypatch, question)
    first_messages, first_tools = llm.calls[0]
    assert {"document_read", "document_status"} <= first_tools
    assert library.read == [DOC_ID], "document_read with the id the note gave"
    assert CONTENT in str(out["messages"][-1]["content"])


@pytest.mark.parametrize("question", [MY_DOCUMENT_EN[0], MY_DOCUMENT_AR[0]], ids=["en", "ar"])
def test_control_without_the_note_the_turn_cannot_find_it(monkeypatch, library, question):
    monkeypatch.setattr(chat_reach, "documents_note", lambda text: None)
    out, llm = _turn(monkeypatch, question)
    first_messages, _tools = llm.calls[0]
    assert DOC_ID not in "\n".join(str(m.get("content") or "") for m in first_messages)
    assert library.read == []
    assert "re-upload" in str(out["messages"][-1]["content"])
