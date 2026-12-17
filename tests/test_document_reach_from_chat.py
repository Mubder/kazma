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


def _turn(monkeypatch, question: str, llm: Any = None,
          described: dict[str, str] | None = None) -> tuple[dict[str, Any], Any]:
    """One turn through the real supervisor graph. *llm*: the model (a
    :class:`_Reader` by default); *described*: tool descriptions to put in
    place of the registry's (the control's old words)."""
    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.agent.tool_registry import LocalToolRegistry
    from kazma_core.authority import create_authority
    from kazma_core.cost_breaker import create_cost_breaker
    from kazma_core.runtime import live_llm
    from kazma_core.tracing import KazmaTracer

    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch, llm=False)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    llm = llm or _Reader()
    monkeypatch.setattr(live_llm, "resolve_live_client", lambda fallback, **kw: (llm, None))
    registry = LocalToolRegistry(include_builtins=True)
    definitions = registry.get_tool_definitions()
    for definition in definitions:
        function = definition.get("function") or {}
        if function.get("name") in (described or {}):
            function["description"] = described[function["name"]]
    graph = build_supervisor_graph(
        llm=llm, system_prompt="You are Kazma.", tool_definitions=definitions,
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


# ── the tool descriptions say what an uploaded document is (2026-12) ─────
#
# With no turn note -- a phrasing the note's words miss, the family loaded
# with use_tools, a listing that failed -- the model has only the tools'
# descriptions, and they said "tenant document-platform overview" and "an
# already-processed document by its opaque document_id": nothing said the
# person's uploads are there. Now document_status and document_read say they
# hold the documents uploaded on the Documents page, and how to list them.

#: The two descriptions as they were (the control).
OLD_DESCRIPTIONS = {
    "document_status": (
        "With no ids: tenant document-platform overview (enabled, workers, queue, catalog count, recent "
        "titles). With document_id or job_id: that job's stage, attempt count, OCR pages read so far for a "
        "scan, and any safe error diagnostics."),
    "document_read": (
        "Read paged, fenced content of an already-processed document by its opaque document_id, with "
        "page/offset/max_chars selectors and deterministic continuation."),
}


def _answer(text: str) -> LLMResponse:
    return LLMResponse(content=text, tool_calls=[], finish_reason="stop", model="stub",
                       usage={"total_tokens": 1}, cost_usd=0.0)


def _call(name: str, arguments: dict[str, Any]) -> LLMResponse:
    return LLMResponse(content="", finish_reason="tool_calls", model="stub", cost_usd=0.0,
                       usage={"total_tokens": 1}, tool_calls=[ToolCall(id=f"c-{name}", name=name,
                                                                       arguments=arguments)])


class _DescriptionReader:
    """A model with no note that follows the offered tools' descriptions
    honestly. Asked about a document the person uploaded, it uses only a
    tool whose description says the person's uploads are there: first one it
    can call knowing no id (no required argument), to list them; then, from
    the line that names the document, the one that takes just its
    document_id. With no such tool it gives up, as the live turn did."""

    def __init__(self) -> None:
        self.called: list[str] = []

    @staticmethod
    def _theirs(tools: Any) -> list[dict[str, Any]]:
        from kazma_core.agent.tool_offer import LOADER

        functions = [(t or {}).get("function") or {} for t in tools or []]
        return [f for f in functions
                if f.get("name") != LOADER and "uploaded" in str(f.get("description") or "").lower()]

    async def chat(self, *, messages, tools=None, model=None, **kwargs):
        theirs = self._theirs(tools)
        last = messages[-1]
        if last.get("role") == "tool":
            text = str(last.get("content") or "")
            if CONTENT in text:
                return _answer(f"From your document: {CONTENT}")
            line = next((row for row in text.splitlines() if TITLE in row), "")
            ids = [w for w in line.split() if w not in (TITLE, "-", "|") and "=" not in w and ":" not in w]
            reader = next((f for f in theirs if (f.get("parameters") or {}).get("required") == ["document_id"]),
                          None)
            if ids and reader:
                self.called.append(reader["name"])
                return _call(reader["name"], {"document_id": ids[0]})
            return _answer("I could not find it. Please re-upload it into the workspace.")
        lister = next((f for f in theirs if not (f.get("parameters") or {}).get("required")), None)
        if lister:
            self.called.append(lister["name"])
            return _call(lister["name"], {})
        return _answer("I could not find it. Please re-upload it into the workspace.")


@pytest.fixture
def no_note(monkeypatch, library):
    """The turn as it is when the note does not come: only the descriptions."""
    monkeypatch.setattr(chat_reach, "documents_note", lambda text: None)
    return library


@pytest.mark.parametrize("question", [MY_DOCUMENT_EN[0], MY_DOCUMENT_AR[0]], ids=["en", "ar"])
def test_with_no_note_the_descriptions_lead_to_the_uploaded_document(monkeypatch, no_note, question):
    model = _DescriptionReader()
    out, _llm = _turn(monkeypatch, question, llm=model)
    assert model.called == ["document_status", "document_read"]
    assert no_note.listed and no_note.read == [DOC_ID]
    assert CONTENT in str(out["messages"][-1]["content"])


@pytest.mark.parametrize("question", [MY_DOCUMENT_EN[0], MY_DOCUMENT_AR[0]], ids=["en", "ar"])
def test_control_the_old_descriptions_never_said_where_uploads_are(monkeypatch, no_note, question):
    model = _DescriptionReader()
    out, _llm = _turn(monkeypatch, question, llm=model, described=OLD_DESCRIPTIONS)
    assert model.called == [] and no_note.read == []
    assert "re-upload" in str(out["messages"][-1]["content"])


def test_the_listing_the_description_promises_names_each_document_with_its_id(no_note):
    """``document_status`` with no ids answers what its description says:
    the person's documents in their space, newest first, each with its id."""
    from kazma_skills.native.document_platform.tools import document_status

    text = asyncio.run(document_status())
    assert no_note.listed == [("space-a", "owner")]
    lines = text.splitlines()
    mine = next(i for i, row in enumerate(lines) if TITLE in row)
    older = next(i for i, row in enumerate(lines) if "groceries.txt" in row)
    assert DOC_ID in lines[mine] and mine < older
    assert "secret-plan.md" not in text


# ── the oldest of many, and a picture by its name (2026-12) ────────────────
#
# With 13 uploads the note names the newest 12 and sent the model to
# document_status "to list them all"; it listed the newest eight, with no way
# to the rest: the oldest was in neither answer. And a question naming
# receipt.png (or إيصال.jpg) never brought the note: the name matcher was a
# hand-kept list without pictures.


def _many(library, count: int) -> list[str]:
    rows = [{"document_id": f"doc-{n:02d}", "title": f"upload-{n:02d}.pdf", "state": "ready",
             "created_at": f"2026-11-{n + 1:02d}T09:00:00"} for n in range(count)]
    library.rows["space-a"] = rows
    return [row["document_id"] for row in rows]  # oldest first


@pytest.mark.parametrize("question", ["Of my documents, what deadline is in the oldest one?",
                                      "ما الموعد في أقدم ملف من ملفاتي؟"], ids=["en", "ar"])
def test_the_oldest_of_many_is_reached_the_way_the_note_says(library, question):
    from kazma_skills.native.document_platform.tools import document_status

    ids = _many(library, 13)
    note = chat_reach.documents_note(question)
    assert note and ids[0] not in note.split("</kazma:data>")[0]  # the note names the newest 12
    told = note.split("</kazma:data>")[-1]
    assert "page=" in told and "query=" in told
    pages = []
    text = asyncio.run(document_status())
    pages.append(text)
    while (more := re.search(r"document_status\(page=(\d+)\)", text)) is not None:
        text = asyncio.run(document_status(page=int(more.group(1))))
        pages.append(text)
    assert any(ids[0] in page for page in pages), "the oldest is listed on some page"
    assert ids[0] in pages[-1], "the oldest are on the last page"
    assert ids[0] in asyncio.run(document_status(query="upload-00"))


def test_control_one_page_lists_at_most_a_page(library):
    from kazma_skills.native.document_platform import tools

    ids = _many(library, tools.STATUS_PAGE + 5)
    first = asyncio.run(tools.document_status())
    assert ids[-1] in first and ids[0] not in first  # newest first; the oldest further on
    assert "page 1 of 2" in first


@pytest.mark.parametrize("name", ["receipt.png", "إيصال.jpg", "scan.tiff"])
def test_a_picture_named_by_its_file_name_brings_the_note(library, name):
    library.rows["space-a"].append({"document_id": "doc-pic", "title": name, "state": "ready",
                                    "created_at": "2026-12-08T00:00:00"})
    note = chat_reach.documents_note(f"what does {name} say?")
    assert note and "doc-pic" in note
