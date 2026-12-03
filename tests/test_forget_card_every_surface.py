"""A forget by text is approved only where its forms were shown.

The recall fixes' xhigh recheck (2026-12-03). The terminal UI, ``kazma ask``
and ACP showed a forget card's tool name, arguments and message alone -- and a
batch card's arguments name only the tools -- while ``/api/approve`` resumed
with the live card's fingerprint whoever answered: the forget ran with no form
seen. Now every surface renders the card's notes (``safety.card_notes``, with
the chat apps' fit check) and says what it showed
(``card_notes.forget_shown``); the fingerprint reaches the resume only from
that (``commitment.resume``'s ``shown_forget``); the approve route and the ask
resume refuse an approval that did not show it (``forget_not_shown``); and the
graph asks again when a resume carries none. The gate reads every resume
site from source: each passes what it showed, or only denies.

The high review (2026-12-03): the web route took the fingerprints a client
sent back, and every pending item carried them, so any signed-in client of the
asker could copy them and approve forms it never drew (M1). Now the pending
list issues a receipt where it renders the forms (``kazma_ui.forget_receipt``:
an HMAC of the chat, the card's calls and fingerprints, and the session), the
route takes the fingerprints from that alone, and no item carries them. The
gate accepted any ``shown_forget`` value, the old bug's
``forget_fingerprints(pending)`` too (M2): a site may pass only what its
surface reported showing. ``forget_shown`` reported a fingerprint no note drew
(L4). The approvals panel offers no Approve on a forget card (L3).
"""

from __future__ import annotations

import ast
import asyncio
import io
import secrets
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from kazma_core.memory import forget

from tests._memory_plant import open_mem

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    yield from open_mem(tmp_path, monkeypatch)


def _card(mem, *, forms: list[str] | None = None, lang: str = "en", memories: int = 1) -> dict:
    """A forget card as the graph makes it: its note and its fingerprint."""
    from kazma_core.memory.dual_write import mirror_episode

    for i in range(memories):
        mirror_episode(session_id=f"s{i}", turn_number=1, user_text=f"I wrote to Omar{i} and Omar today.",
                       assistant_text="Noted.")
    args = {"text": "Omar", **({"forms": forms} if forms else {})}
    note = forget.forget_mentions_note(args, tenant_id="default")
    return {"type": "hitl_approval", "kind": "security", "forget_fp": {"c1": note["fp"]},
            "tool": "2 tools", "args": {"tools": ["memory_forget_mentions", "file_write"]},
            "card_notes": [{**note, "call": "c1"}], "card_lang": lang}


# -- the one rule ---------------------------------------------------------------


@pytest.mark.parametrize(("lang", "words"), [("en", "Nothing was forgotten"), ("ar", "لم يُنسَ شيء"),
                                             ("", "Nothing was forgotten")])
def test_an_approval_that_did_not_show_the_forms_is_refused(mem, lang, words):
    from kazma_core.safety.card_notes import forget_not_shown

    card = _card(mem, lang=lang)
    assert words in forget_not_shown(card, None)
    assert words in forget_not_shown(card, {"c1": "fp:000000000000000000000000"})
    assert forget_not_shown(card, card["forget_fp"]) == ""
    assert forget_not_shown({"tool": "file_write"}, None) == ""  # control: no forget on the card


def test_a_batch_card_names_the_text_it_forgets(mem):
    """A batch card's arguments name only the tools: the note names the text."""
    from kazma_core.safety.card_notes import note_lines

    card = _card(mem)
    assert card["args"] == {"tools": ["memory_forget_mentions", "file_write"]}
    [line] = note_lines(card["card_notes"], "en")
    assert line.startswith("Forget everything that mentions “Omar”.")


# -- every resume site says what it showed, or only denies ----------------------


#: What a surface reports it showed: the notes it rendered
#: (``card_notes.forget_shown``), the receipt the pending list gave where it
#: drew them (``forget_receipt.shown_by_receipt``), or a decision that says so
#: (``decision.get("forget_shown")``, ``kazma ask`` and ACP).
_SHOWN_BY = frozenset({"forget_shown", "shown_by_receipt"})


def _nothing(value: ast.AST) -> bool:
    """``None`` or ``{}``: a surface that showed nothing."""
    return (isinstance(value, ast.Constant) and value.value is None) or (
        isinstance(value, ast.Dict) and not value.keys)


def _reports_shown(value: ast.AST, assigned: dict[str, list[ast.AST]], depth: int = 0) -> bool:
    if isinstance(value, ast.IfExp):  # what was shown, or nothing
        return (_reports_shown(value.body, assigned, depth) and _nothing(value.orelse)) or (
            _nothing(value.body) and _reports_shown(value.orelse, assigned, depth))
    if isinstance(value, ast.Call):
        name = getattr(value.func, "id", getattr(value.func, "attr", ""))
        if name in _SHOWN_BY:
            return True
        # A decision's own word for what its surface showed (kazma ask, ACP):
        # never a request body's, which a client writes (the recheck's Low),
        # and only a decision a decider returned, not any value so named (the
        # xhigh review's nit).
        return (name == "get" and getattr(value.func, "value", None) is not None
                and isinstance(value.func.value, ast.Name) and value.func.value.id == "decision"
                and bool(value.args) and isinstance(value.args[0], ast.Constant)
                and value.args[0].value == "forget_shown" and _decided(value.func.value, assigned))
    if isinstance(value, ast.Name) and depth < 3:
        given = assigned.get(value.id) or []
        return bool(given) and all(_reports_shown(v, assigned, depth + 1) for v in given)
    return False


def _decided(value: ast.AST, assigned: dict[str, list[ast.AST]], seen: frozenset[str] = frozenset()) -> bool:
    """*value* is a decision a surface's decider returned: a call whose name
    says it decides, through names and awaits; or one written out with no
    ``forget_shown`` in it (a denial). A name already being read adds
    nothing (``maybe = await maybe``)."""
    if isinstance(value, ast.Await):
        return _decided(value.value, assigned, seen)
    if isinstance(value, ast.Dict):
        return not any(isinstance(k, ast.Constant) and k.value == "forget_shown" for k in value.keys)
    if isinstance(value, ast.Call):
        return "decide" in getattr(value.func, "id", getattr(value.func, "attr", ""))
    if isinstance(value, ast.Name):
        if value.id in seen:
            return True
        given = assigned.get(value.id) or []
        return bool(given) and all(_decided(v, assigned, seen | {value.id}) for v in given)
    return False


def _assignments(scope: ast.AST) -> dict[str, list[ast.AST]]:
    out: dict[str, list[ast.AST]] = {}
    for node in ast.walk(scope):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(
            node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None else []
        for target in targets:
            if isinstance(target, ast.Name):
                out.setdefault(target.id, []).append(node.value)
    return out


def _resume_sites(source: str) -> list[tuple[int, str]]:
    """Each ``build_resume_command(...)`` call in *source* that may approve and
    passes no ``shown_forget``, or one no surface reported showing -- the
    card's own fingerprints were the old bug: (line, why)."""
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", ""))
                == "build_resume_command"):
            continue
        kw = {k.arg: k.value for k in node.keywords}
        if "action" in kw:
            continue
        approved = kw.get("approved")
        if isinstance(approved, ast.Constant) and approved.value is False:
            continue
        if "shown_forget" not in kw:
            found.append((node.lineno, "may approve and passes no shown_forget"))
            continue
        assigned: dict[str, list[ast.AST]] = {}
        scope: ast.AST = node
        while scope in parents:  # the call's function, then each enclosing one
            scope = parents[scope]
            if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for name, values in _assignments(scope).items():
                    assigned.setdefault(name, values)
        if not _reports_shown(kw["shown_forget"], assigned):
            found.append((node.lineno, "passes a shown_forget no surface reported showing"))
    return found


def _product_sources() -> dict[str, str]:
    files = subprocess.run(["git", "ls-files", "kazma-core/kazma_core", "kazma-ui/kazma_ui", "kazma-gateway/kazma_gateway",
                            "kazma-cli/kazma_cli", "kazma-tui/kazma_tui"], cwd=REPO, capture_output=True, text=True,
                           check=True).stdout.split()
    return {f: (REPO / f).read_text(encoding="utf-8") for f in files if f.endswith(".py")}


def test_every_resume_site_says_what_it_showed_or_only_denies():
    sources = _product_sources()
    sites = {rel: _resume_sites(src) for rel, src in sources.items() if "build_resume_command(" in src}
    assert set(sites) >= {"kazma-ui/kazma_ui/routes_direct/misc.py", "kazma-gateway/kazma_gateway/agent_handler/hitl.py",
                          "kazma-core/kazma_core/cli/ask.py"}, sorted(sites)
    assert {rel: bad for rel, bad in sites.items() if bad} == {}


def test_negative_control_a_resume_site_that_approves_unseen_is_found():
    planted = "cmd = build_resume_command(card, approved=ok, interrupt_id=iid)\n"
    assert _resume_sites(planted) == [(1, "may approve and passes no shown_forget")]
    assert _resume_sites("cmd = build_resume_command(card, approved=False)\n") == []


@pytest.mark.parametrize("planted", [
    # The old bug: the card's own fingerprints, whoever answered.
    "def approve(pending):\n    return build_resume_command(pending, approved=True, "
    "shown_forget=forget_fingerprints(pending))\n",
    "def approve(pending):\n    fp = forget_fingerprints(pending)\n"
    "    return build_resume_command(pending, approved=True, shown_forget=fp)\n",
    "def approve(pending, body):\n    return build_resume_command(pending, approved=True, "
    "shown_forget=body.get('forget_fp'))\n",
    "def approve(pending):\n    return build_resume_command(pending, approved=True, "
    "shown_forget=pending['forget_fp'])\n",
    "def approve(pending, ok):\n    return build_resume_command(pending, approved=True, "
    "shown_forget=forget_fingerprints(pending) if ok else None)\n",
    # What a client wrote in the body is not what a surface showed.
    "def approve(pending, body):\n    return build_resume_command(pending, approved=True, "
    "shown_forget=body.get('forget_shown'))\n",
    "def approve(pending, request):\n    seen = request.json().get('forget_shown')\n"
    "    return build_resume_command(pending, approved=True, shown_forget=seen)\n",
    # A value merely named "decision" is no decider's (the xhigh review's nit).
    "def approve(pending, decision):\n    return build_resume_command(pending, approved=True, "
    "shown_forget=decision.get('forget_shown'))\n",
    "def approve(pending, body):\n    decision = body\n"
    "    return build_resume_command(pending, approved=True, shown_forget=decision.get('forget_shown'))\n",
    "def approve(pending):\n    decision = {'forget_shown': forget_fingerprints(pending)}\n"
    "    return build_resume_command(pending, approved=True, shown_forget=decision.get('forget_shown'))\n",
])
def test_negative_control_a_site_passing_fingerprints_it_never_showed_is_found(planted):
    line = 3 if any(f"{name} = " in planted for name in ("fp", "seen", "decision")) else 2
    assert _resume_sites(planted) == [(line, "passes a shown_forget no surface reported showing")]


@pytest.mark.parametrize("planted", [
    "def approve(pending, lang):\n    return build_resume_command(pending, approved=True, "
    "shown_forget=forget_shown(pending, lang))\n",
    "def approve(pending, decide):\n    decision = decide(pending)\n"
    "    return build_resume_command(pending, approved=True, shown_forget=decision.get('forget_shown'))\n",
    "async def approve(pending, hitl_decide):\n    decision = {'approved': False}\n"
    "    maybe = hitl_decide(pending)\n    maybe = await maybe\n    decision = maybe\n"
    "    return build_resume_command(pending, approved=True, shown_forget=decision.get('forget_shown'))\n",
    "def approve(pending, body, request):\n    seen = shown_by_receipt(body.get('forget_receipt'), 't', "
    "pending, session_of(request))\n    return build_resume_command(pending, approved=True, shown_forget=seen)\n",
    "def approve(pending, decide):\n    decision = decide(pending)\n    return build_resume_command("
    "pending, approved=True, shown_forget=decision.get('forget_shown') if decision else None)\n",
    "def route(pending, body, ok):\n    seen = shown_by_receipt(body, 't', pending, '') if ok else {}\n"
    "    async def resume():\n        return build_resume_command(pending, approved=True, shown_forget=seen)\n",
])
def test_a_site_passing_what_its_surface_showed_passes_the_gate(planted):
    assert _resume_sites(planted) == []


def test_the_web_route_refuses_before_it_decides_anything():
    route = (REPO / "kazma-ui/kazma_ui/routes_direct/misc.py").read_text(encoding="utf-8")
    route = route.split("async def approve_tool(", 1)[1]
    at = route.find("forget_not_shown(_live_payload")
    assert at != -1
    for later in ("await record_gate_decision(", "_apply_scope_grants, thread_id", "build_resume_command("):
        assert route.find(later) == -1 or route.find(later) > at, later


def test_the_chat_card_sends_its_receipt_and_the_panel_offers_no_approve():
    """The chat card lists every form and sends the receipt the pending list
    gave where it drew them (Approve waits for it); the approvals panel draws
    no forms, offers Deny alone on a forget card and says to answer in the
    chat; a refused forget is said, never read as "already resolved" (L3)."""
    chat = (REPO / "kazma-ui/kazma_ui/static/js/chat.js").read_text(encoding="utf-8")
    assert "payload.forget_receipt = data.forget_receipt" in chat and "payload.forget_fp" not in chat
    assert "_hitlForgetApprove(card, false)" in chat and "reason === 'forget_not_shown'" in chat
    panel = (REPO / "kazma-ui/kazma_ui/static/js/hitl_approval.js").read_text(encoding="utf-8")
    assert "forget_fp" not in panel and "forget_receipt" not in panel
    assert "(forgetCard ? '' :" in panel and "body.reason === 'forget_not_shown'" in panel
    from kazma_ui.i18n.catalog import merged

    words = merged()
    for key in ("dashboard.hitl_forget_in_chat", "chat.hitl_note_forget_unread"):
        assert words[key]["en"] and words[key]["ar"], key


def test_forget_shown_reports_only_what_a_note_draws(mem):
    """A fingerprint no forget note of the card draws -- the notes lost, or
    another call's -- is not shown (the high review's L4)."""
    from kazma_core.safety.card_notes import forget_shown

    card = _card(mem)
    assert forget_shown(card) == card["forget_fp"]  # control: its note draws it
    assert forget_shown({**card, "card_notes": None}) == {}
    assert forget_shown({**card, "card_notes": []}) == {}
    other = [{**card["card_notes"][0], "call": "c2"}]
    assert forget_shown({**card, "card_notes": other}) == {}
    stale = [{**card["card_notes"][0], "fp": "fp:000000000000000000000000"}]
    assert forget_shown({**card, "card_notes": stale}) == {}


def test_a_pending_card_carries_its_notes_and_no_fingerprint():
    """A client could copy a fingerprint and approve forms it never drew:
    the pending list issues a receipt where it renders them instead."""
    from kazma_ui.hitl_gate_bridge import gate_row_to_pending_item

    class Row:
        gate_id = "g1"
        thread_id = "t"
        tool = "memory_forget_mentions"

        def payload(self):
            return {"forget_fp": {"c1": "fp:x"}, "card_notes": [{"code": "forget_mentions_forms"}], "card_lang": "ar"}

        def args(self):
            return {"text": "Omar"}

    item = gate_row_to_pending_item(Row())
    assert "forget_fp" not in item and item["card_lang"] == "ar" and item["card_notes"]


# -- the terminal UI, kazma ask, ACP: each shows the forms ----------------------


def test_the_terminal_ui_shows_the_forms_and_says_what_it_showed(mem):
    from kazma_tui.widgets.hitl_modal import HitlApprovalScreen, card_notes_for

    card = {k: v for k, v in _card(mem).items() if k != "forget_fp"}  # as the pending list gives it
    lines, receipt = card_notes_for({**card, "forget_receipt": "r1"})
    assert receipt == "r1"
    assert any("✓ Omar" in line for line in lines), lines
    assert HitlApprovalScreen("t", "memory_forget_mentions", {}, notes=lines).notes == lines
    many = _card(mem, forms=[f"Omar{i}" for i in range(40)], memories=40)
    assert card_notes_for({**many, "forget_receipt": "r1"})[1] == ""  # too many to show: none sent
    source = (REPO / "kazma-tui/kazma_tui/app.py").read_text(encoding="utf-8")
    assert 'body["forget_receipt"] = forget_receipt' in source and "forget_fp" not in source


class _Tty(io.StringIO):
    def isatty(self):
        return True


def test_kazma_ask_shows_the_forms_and_says_what_it_showed(mem, monkeypatch, capsys):
    from kazma_cli.ask import _hitl_decide_tty

    card = _card(mem)
    monkeypatch.setattr("sys.stdin", _Tty("y\n"))
    decision = _hitl_decide_tty(card, stdin_consumed=False)
    assert decision == {"approved": True, "forget_shown": card["forget_fp"]}
    assert "✓ Omar" in capsys.readouterr().err


def test_kazma_ask_denies_a_card_too_big_to_show(mem, monkeypatch, capsys):
    from kazma_cli.ask import _hitl_decide_tty

    many = _card(mem, forms=[f"Omar{i}" for i in range(40)], memories=40)
    monkeypatch.setattr("sys.stdin", _Tty("y\n"))
    assert _hitl_decide_tty(many, stdin_consumed=False) == {"approved": False}
    assert "too many forms" in capsys.readouterr().err


def test_acp_shows_the_forms_and_says_what_it_showed(mem):
    from kazma_core.cli.ask import _acp_card_notes

    card = _card(mem)
    blocks, shown = _acp_card_notes(card)
    assert shown == card["forget_fp"]
    assert any("✓ Omar" in b["content"]["text"] for b in blocks)


def test_the_ask_resume_refuses_an_approval_that_did_not_show_the_forms():
    """``kazma ask`` and ACP decide through one loop: it asks
    ``forget_not_shown`` before it builds the resume, and passes what was
    shown."""
    source = (REPO / "kazma-core/kazma_core/cli/ask.py").read_text(encoding="utf-8")
    at = source.find('forget_not_shown(hitl_payload, decision.get("forget_shown"))')
    assert at != -1 and at < source.find("payload = build_resume_command(", at)
    assert 'shown_forget=decision.get("forget_shown")' in source


# -- the receipt (kazma_ui.forget_receipt) --------------------------------------


def test_a_receipt_is_this_chat_these_calls_and_this_session(mem):
    from kazma_ui import forget_receipt

    card = _card(mem)
    receipt = forget_receipt.issue_receipt("t1", card["card_notes"], "s1")
    assert forget_receipt.shown_by_receipt(receipt, "t1", card, "s1") == card["forget_fp"]
    assert forget_receipt.shown_by_receipt(receipt, "t1", card, "s2") == {}  # another client
    assert forget_receipt.shown_by_receipt(receipt, "t2", card, "s1") == {}  # another chat
    changed = {**card, "forget_fp": {"c1": "fp:000000000000000000000000"}}
    assert forget_receipt.shown_by_receipt(receipt, "t1", changed, "s1") == {}  # forms since changed
    assert forget_receipt.shown_by_receipt(None, "t1", card, "s1") == {}
    assert forget_receipt.shown_by_receipt({"c1": card["forget_fp"]["c1"]}, "t1", card, "s1") == {}
    assert forget_receipt.issue_receipt("t1", [{"code": "outside_memory"}], "s1") == ""


def test_a_receipt_outlives_no_restart(mem, monkeypatch):
    from kazma_ui import forget_receipt

    card = _card(mem)
    receipt = forget_receipt.issue_receipt("t1", card["card_notes"], "s1")
    monkeypatch.setattr(forget_receipt, "_KEY", secrets.token_bytes(32))
    assert forget_receipt.shown_by_receipt(receipt, "t1", card, "s1") == {}


def test_the_session_is_the_credential_digest_never_the_credential():
    from kazma_ui import forget_receipt

    def asking(cookies: dict[str, str]) -> SimpleNamespace:
        return SimpleNamespace(headers={}, cookies=cookies)

    one = forget_receipt.session_of(asking({"kazma-session": "abc"}))
    assert one and "abc" not in one
    assert one != forget_receipt.session_of(asking({"kazma-session": "abd"}))
    assert forget_receipt.session_of(asking({})) == ""


class _PausedGraph:
    def __init__(self, card: dict, interrupt_id: str) -> None:
        self.snapshot = SimpleNamespace(
            next=("tool_worker",),
            tasks=[SimpleNamespace(interrupts=[SimpleNamespace(id=interrupt_id, value=card)])], values={})

    async def aget_state(self, _config):
        return self.snapshot


@contextmanager
def _paused(mem):
    """The approval routes over the real gate registry and chat store, a chat
    paused at a forget card; the resumed drive is recorded, and each request
    names its session (``x-test-session``)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.safety import hitl_gates
    from kazma_ui import auth
    from kazma_ui.hitl_gate_bridge import gate_pending_from_payload
    from kazma_ui.routes_direct import misc
    from kazma_ui.session_manager import get_session_manager
    from kazma_ui.sse_chat import _streaming

    card = _card(mem)
    thread_id, session_id = f"t{secrets.token_hex(8)}", f"s{secrets.token_hex(8)}"
    card.update(thread_id=thread_id, interrupt_id=f"i{secrets.token_hex(6)}", tool="memory_forget_mentions",
                args={"text": "Omar"}, tools=[{"name": "memory_forget_mentions", "args": {"text": "Omar"}}],
                message="Approve?")
    resumed: list[bool] = []

    async def _drive(*_a, **_k) -> None:
        resumed.append(True)

    async def _no_secret() -> str:
        return ""

    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        patch.setattr(auth, "aget_kazma_secret", _no_secret)
        try:
            from kazma_ui import forget_receipt
        except ImportError:  # before the receipt: the fingerprints a client sent were taken
            forget_receipt = None
        if forget_receipt is not None:
            patch.setattr(forget_receipt, "session_of", lambda request: request.headers.get("x-test-session", ""))
        patch.setattr(hitl_gates, "_db_path_override", str(Path(tmp) / "hitl_gates.db"))
        patch.setattr(hitl_gates, "_schema_ready", False)
        patch.setattr(_streaming, "_drive_graph_to_journal", _drive)
        store = get_session_manager()
        session = store.get_or_create(session_id, thread_id=thread_id)
        session.add_message("user", "forget Omar")
        store.put(session)
        asyncio.run(gate_pending_from_payload(card, session_id=session_id))
        holder = SimpleNamespace(
            app=FastAPI(), templates=None, agent=None, gateway=None, chat_adapters=None, _init_errors=[],
            session_store=None, _graph_holder={},
            _hitl_state={"graph": _PausedGraph(card, card["interrupt_id"]), "checkpointer": object()})
        holder.app.middleware("http")(auth.create_tenant_middleware())
        misc.register_misc_routes(holder)
        with TestClient(holder.app) as client:
            yield SimpleNamespace(client=client, card=card, thread=thread_id, gates=hitl_gates, resumed=resumed)


def _approve(world, session: str, receipt: str | None = None):
    body = {"action": "approve", "interrupt_id": world.card["interrupt_id"], "scope": "once",
            **({"forget_receipt": receipt} if receipt is not None else {}),
            "forget_fp": world.card["forget_fp"]}  # sent too: the route never reads it
    return world.client.post(f"/api/approve/{world.thread}", json=body,
                             headers={"x-test-session": session, "x-requested-with": "XMLHttpRequest"})


def _state(world) -> str:
    row = world.gates.gate_for(world.card["interrupt_id"])
    return row.state if row is not None else "missing"


def test_the_approve_route_resumes_a_forget_only_with_its_receipt(mem):
    with _paused(mem) as world:
        # Without a receipt -- the fingerprints alone, copied -- refused,
        # nothing claimed.
        refused = _approve(world, "s1")
        assert refused.status_code == 409, refused.text
        assert refused.json()["reason"] == "forget_not_shown"
        assert _state(world) == "pending" and world.resumed == []
        # The pending list draws the forms for this session and gives the
        # receipt; it gives no fingerprint.
        listed = world.client.get("/api/pending-approvals", headers={"x-test-session": "s1"})
        assert listed.status_code == 200, listed.text
        [item] = [i for i in listed.json()["pending"] if i.get("thread_id") == world.thread]
        assert "forget_fp" not in item and item["forget_receipt"]
        # Another client's receipt is not this one's.
        other = _approve(world, "s2", item["forget_receipt"])
        assert other.status_code == 409 and other.json()["reason"] == "forget_receipt_stale", other.text
        assert _state(world) == "pending" and world.resumed == []
        # With its receipt, the resume goes ahead.
        approved = _approve(world, "s1", item["forget_receipt"])
        assert approved.status_code == 200, approved.text
        assert _state(world) != "pending"
        for _ in range(100):
            if world.resumed:
                break
            asyncio.run(asyncio.sleep(0.01))
        assert world.resumed == [True]



def test_no_receipt_for_a_card_whose_examples_could_not_be_read(mem, monkeypatch):
    """A receipt says the card was delivered whole: a note whose examples
    could not be read gets none, and its approval is refused (the recheck's
    Low). The card read whole gets one: the control."""
    import sqlite3

    from kazma_core.memory import forget_by_text

    from kazma_ui.routes_direct.misc import _with_forget_examples

    card = {k: v for k, v in _card(mem).items() if k != "forget_fp"}
    card.update(thread_id="t1", interrupt_id="i1")
    [whole] = _with_forget_examples([card], "s1")
    assert whole.get("forget_receipt")

    def unreadable(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(forget_by_text, "render_examples", unreadable)
    [broken] = _with_forget_examples([card], "s1")
    assert "forget_receipt" not in broken and broken["card_notes"]


# -- every surface that carries a card carries its notes ------------------------
#
# The chat's live frame copied a fixed set of the interrupt's fields and
# dropped the card's notes: a forget card drew no form in the web chat, its
# Approve went without a receipt, and it could only be refused (the recheck,
# 2026-12-03). Every builder now carries ``card_notes.card_fields``.


def test_the_checkpoint_fallback_carries_the_cards_notes(mem):
    """``hitl_approval``'s reading of an interrupt (the pending list when the
    registry is off): the notes, their language, with the card."""
    from kazma_ui.hitl_approval import _extract_interrupt_info

    card = {**_card(mem), "type": "hitl_approval", "tool": "memory_forget_mentions", "args": {"text": "Omar"}}
    task = SimpleNamespace(interrupts=[SimpleNamespace(id="i1", value=card)])
    info = _extract_interrupt_info(task)
    assert info["card_notes"] == card["card_notes"] and info["card_lang"] == "en"
    untagged = {k: v for k, v in card.items() if k != "type"}
    assert _extract_interrupt_info(SimpleNamespace(interrupts=[SimpleNamespace(id="i1", value=untagged)]))[
        "card_notes"] == card["card_notes"]


def test_card_fields_carry_only_what_a_card_shows():
    from kazma_core.safety.card_notes import card_fields

    assert card_fields({"card_notes": [{"code": "outside_memory"}, "x"], "card_lang": "ar", "jail_note": "j",
                        "forget_fp": {"c1": "fp:x"}, "tool": "t"}) == {
        "card_notes": [{"code": "outside_memory"}], "card_lang": "ar", "jail_note": "j"}
    assert card_fields(None) == {} and card_fields({"tool": "t"}) == {}


def _builders_without_notes(source: str) -> list[str]:
    """Functions of *source* that build a card for a surface (they name who
    answers it, ``card_who``) and do not carry its notes (``card_fields``)."""
    out = []
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        called = {getattr(n.func, "id", getattr(n.func, "attr", "")) for n in ast.walk(fn) if isinstance(n, ast.Call)}
        inner = {id(n) for g in ast.walk(fn) if g is not fn and isinstance(g, (ast.FunctionDef, ast.AsyncFunctionDef))
                 for n in ast.walk(g)}
        own = {getattr(n.func, "id", getattr(n.func, "attr", "")) for n in ast.walk(fn)
               if isinstance(n, ast.Call) and id(n) not in inner}
        if "card_who" in own and "card_fields" not in called:
            out.append(fn.name)
            continue
        # card_fields of the card card_who reads, not of anything (the xhigh
        # review's nit).
        read = {ast.unparse(n.args[0]) for n in ast.walk(fn) if isinstance(n, ast.Call) and n.args
                and getattr(n.func, "id", getattr(n.func, "attr", "")) == "card_fields"}
        if "card_who" in own and any(ast.unparse(n.args[0]) not in read for n in ast.walk(fn)
                                     if isinstance(n, ast.Call) and n.args and id(n) not in inner
                                     and getattr(n.func, "id", getattr(n.func, "attr", "")) == "card_who"):
            out.append(fn.name)
    return out


def test_every_surface_that_carries_a_card_carries_its_notes():
    sources = _product_sources()
    found = {rel: bad for rel, src in sources.items()
             if "card_who(" in src and not rel.endswith("hitl_answerers.py") and (bad := _builders_without_notes(src))}
    assert {rel for rel, src in sources.items() if "card_who(" in src} >= {
        "kazma-ui/kazma_ui/sse_chat/_streaming.py", "kazma-ui/kazma_ui/hitl_approval.py"}
    assert found == {}, found
    bridge = sources["kazma-ui/kazma_ui/hitl_gate_bridge.py"]
    assert "**card_fields(payload)" in bridge.split("def gate_row_to_pending_item", 1)[1].split("\ndef ", 1)[0]


def test_negative_control_a_builder_that_drops_the_notes_is_found():
    planted = ("def frame(payload):\n    out = {'tool': payload.get('tool')}\n    out.update(card_who(payload))\n"
               "    return out\n"
               "def kept(payload):\n    return {**card_who(payload), **card_fields(payload)}\n"
               "def other(payload, frame):\n    return {**card_who(payload), **card_fields(frame)}\n")
    assert _builders_without_notes(planted) == ["frame", "other"]


# -- the page's sites carry a card's notes too ---------------------------------
#
# The xhigh review of c0e526477 (Medium): the socket's two pause frames
# (agentStore.js) and the chat's recovered card (recoverMissedApproval) built
# the card from a fixed field list with no notes: a forget card drew no form,
# fetched no receipt, and every Approve was refused. Each page site that
# writes a card's payload as a literal (it names ``always_ask``) now carries
# ``kazmaCardFields``, the page's one copy of ``card_fields``.

def _closing(text: str, start: int) -> int:
    """The index of the brace closing the one at *start* (strings and
    comments skipped: "the registry's view" in a comment is no string)."""
    depth, i, quote = 0, start, ""
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif text.startswith("//", i):
            i = text.find("\n", i)
            if i < 0:
                return -1
            continue
        elif text.startswith("/*", i):
            i = text.find("*/", i)
            if i < 0:
                return -1
            i += 2
            continue
        elif ch in "'\"`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _opening(text: str, at: int) -> int:
    """The brace that opens the object literal holding *at*."""
    depth, i = 0, at
    while i >= 0:
        if text[i] == "}":
            depth += 1
        elif text[i] == "{":
            if depth == 0:
                return i
            depth -= 1
        i -= 1
    return -1


def _without_comments(source: str) -> str:
    """*source* with every comment blanked, its lines kept (strings skipped)."""
    out, i, quote = list(source), 0, ""
    while i < len(source):
        ch = source[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif source.startswith("//", i):
            end = source.find("\n", i)
            end = len(source) if end < 0 else end
            out[i:end] = " " * (end - i)
            i = end
            continue
        elif source.startswith("/*", i):
            end = source.find("*/", i)
            end = len(source) if end < 0 else end + 2
            out[i:end] = ["\n" if c == "\n" else " " for c in source[i:end]]
            i = end
            continue
        elif ch in "'\"`":
            quote = ch
        i += 1
    return "".join(out)


def _cards_without_notes(source: str) -> list[int]:
    """Lines of *source* (a page script) where a card's payload literal --
    an object naming ``always_ask``, or naming both ``tool`` and ``args`` (a
    card's shape; the recheck: agentStore's ``pendingApproval`` named no
    ``always_ask``) -- is not merged with ``kazmaCardFields``: as the next
    argument (``Object.assign({...}, kazmaCardFields(...))``), or, held in a
    variable, merged into it before the function returns. Comments are read
    as blanks: a comment describing a card's shape is no card."""
    source = _without_comments(source)
    starts: dict[int, int] = {}
    for key in ("always_ask:", "args:"):
        for at in [i for i in range(len(source)) if source.startswith(key, i)]:
            start = _opening(source, at)
            if start < 0 or start in starts:
                continue
            end = _closing(source, start)
            body = source[start:end]
            if key == "always_ask:" or "tool:" in body:
                starts[start] = at
    out = []
    for start, at in sorted(starts.items()):
        end = _closing(source, start)
        after = source[end + 1:end + 200].lstrip() if end >= 0 else ""
        merged = after.startswith(", kazmaCardFields(") or after.startswith(", window.kazmaCardFields(")
        if not merged:
            held = source[max(0, start - 60):start].rstrip()
            name = held.rsplit("var ", 1)[-1].split("=")[0].strip() if held.endswith("=") else ""
            rest = source[end:end + 2000]
            merged = bool(name) and (f"Object.assign({name}, window.kazmaCardFields(" in rest
                                     or f"Object.assign({name}, kazmaCardFields(" in rest)
        if not merged:
            out.append(source.count("\n", 0, at) + 1)
    return out


def test_every_page_site_that_writes_a_card_carries_its_notes():
    listed = subprocess.run(["git", "ls-files", "kazma-ui/kazma_ui/static/js"], cwd=REPO, capture_output=True,
                            text=True, check=True).stdout.split()
    sources = {rel: (REPO / rel).read_text(encoding="utf-8") for rel in listed
               if rel.endswith(".js") and ".min." not in rel and "always_ask:" in (REPO / rel).read_text(encoding="utf-8")}
    assert {"kazma-ui/kazma_ui/static/js/chat.js", "kazma-ui/kazma_ui/static/js/stores/agentStore.js"} <= set(sources)
    assert sum(src.count("always_ask:") for src in sources.values()) >= 4
    assert {rel: lines for rel, src in sources.items() if (lines := _cards_without_notes(src))} == {}
    store = sources["kazma-ui/kazma_ui/static/js/stores/agentStore.js"]
    assert "window.kazmaCardFields = kazmaCardFields;" in store and "jail_note" in store


def test_control_a_page_card_without_its_notes_is_found():
    planted = (
        "function a(frame, data) {\n  this._pause({\n    tool: frame.tool,\n    always_ask: true,\n  });\n}\n"
        "function b(frame, data) {\n  this._pause(Object.assign({\n    always_ask: true,\n"
        "  }, kazmaCardFields(frame, data)));\n}\n"
        "function c(g) {\n  var out = {\n    tool: g.tool,  // the registry's tool\n    always_ask: false,\n  };\n"
        "  return Object.assign(out, window.kazmaCardFields(g));\n}\n"
        "function d(g) {\n  var out = {\n    always_ask: false,\n  };\n  return out;\n}\n"
        "function e(frame) {\n  this.pendingApproval = {\n    tool: frame.tool,\n    args: frame.args,\n  };\n}\n"
        "function f(frame) {\n  emit({ type: 'tool', name: frame.tool, args: frame.args });\n}\n"
        "function g() {\n  var held = null; // { tool: string, args: object }\n}\n")
    assert _cards_without_notes(planted) == [4, 21, 28]


# -- the chat keeps a card's notes as references -------------------------------
#
# The xhigh review of c0e526477 (Low, section 15 I): the chat's saved part
# and the turn journal took the live card whole, so a forget card's forms got
# a third copy -- one the forget never reached -- and a repository's settings
# landed there unmasked. Both now keep each note as a reference (its code, a
# forget's call and fingerprint); the page draws the notes from the pending
# list; the gate registry, declared in memory_stores, holds them whole.


def test_a_cards_notes_are_kept_as_references(mem):
    from kazma_core.safety.card_notes import cards_for_storage, forget_note_fingerprints

    card = _card(mem)
    card["card_notes"].append({"code": "git_programs", "items": ["core.pager = less -R"]})
    kept = cards_for_storage(card)
    assert kept["card_notes"] == [
        {"code": "forget_mentions_forms", "ref": True, "call": "c1", "fp": card["forget_fp"]["c1"]},
        {"code": "git_programs", "ref": True}]
    assert "Omar" not in repr(kept["card_notes"]) and "less -R" not in repr(kept["card_notes"])
    assert forget_note_fingerprints(kept["card_notes"]) == card["forget_fp"]
    assert cards_for_storage(kept) == kept and card["card_notes"][0]["forms"]
    assert cards_for_storage({"tool": "t"}) == {"tool": "t"} and cards_for_storage(None) is None


def _git_note() -> dict:
    return {"code": "git_programs", "items": ["core.pager = less -R"]}


def test_the_live_frame_carries_the_notes_and_the_journal_keeps_references(mem, tmp_path):
    """Through ``TurnBroker.emit`` with a pending gate registered: the frame
    sent live carries the card's notes whole (section 7: a card shows its
    notes now, never only after a second request -- the recheck of
    6431a0629's Medium); the journal's copy, made after the gate view's
    stamp, holds no form in the card, its view or any view (the recheck's
    Low: the stamp added the views' payloads after the conversion)."""
    from kazma_core.safety import hitl_gates as hg
    from kazma_core.safety.hitl_gates import GateRow, register_gate
    from kazma_ui import delivery

    card = _card(mem)
    card["card_notes"].append(_git_note())
    card.update(thread_id="t-live", interrupt_id="g-live", tool="memory_forget_mentions")
    hg.set_db_path_for_tests(str(tmp_path / "gates.db"))
    try:
        register_gate(GateRow(gate_id="g-live", thread_id="t-live", tool="memory_forget_mentions", state="pending",
                              payload_json=__import__("json").dumps(card)))
        broker = delivery.TurnBroker()
        live = asyncio.run(broker.emit("t-live", {"type": "approval_required", "data": dict(card)}))
        frames, _gap = broker._journal.replay("t-live", 0)
    finally:
        hg.set_db_path_for_tests(None)
    assert "Omar0" in repr(live["data"]["card_notes"]) and "less -R" in repr(live["data"]["card_notes"])
    [kept] = frames
    assert kept["seq"] == live["seq"] and "view" in kept["data"] and kept["data"].get("gate_views")
    assert "Omar0" not in repr(kept) and "less -R" not in repr(kept), kept
    assert kept["data"]["card_notes"][0]["ref"] is True


def test_the_chat_store_writes_a_cards_notes_as_references(mem, tmp_path):
    """Every writer of a chat goes through ``SessionManager._upsert_db``: the
    stored row holds references, the session in hand its notes. And the
    reply sink's chaos decorator is on ``upsert_reply`` itself (the
    recheck's Low: a helper inserted between them took it)."""
    import sqlite3

    from kazma_ui.session_manager import ChatSession, SessionManager

    card = _card(mem)
    card["card_notes"].append(_git_note())
    path = tmp_path / "chats.db"
    manager = SessionManager(db_path=str(path), backend="sqlite")
    session = ChatSession(session_id="c1", tenant_id="default", messages=[
        {"role": "assistant", "content": "", "parts": [{"type": "hitl", "state": "pending", "payload": dict(card)}]}])
    manager._upsert_db(session)
    stored = sqlite3.connect(path).execute("SELECT messages FROM sessions").fetchone()[0]
    assert "Omar0" not in stored and "less -R" not in stored and '"ref": true' in stored
    assert "Omar0" in repr(session.messages)
    sink = (REPO / "kazma-ui/kazma_ui/reply_sink.py").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert "@chaos_injection(InjectionTarget.DATABASE)\ndef upsert_reply(" in sink
    assert "_parts_for_storage" not in sink


def test_chats_written_before_are_rewritten_once(mem, tmp_path, monkeypatch, caplog):
    """The one-time rewrite (``SessionManager.store_card_notes_as_references``,
    the recheck's Low): every stored chat whose cards kept their notes whole
    is rewritten to references, a chat without notes is left as it was, the
    chats in hand are rewritten too, the counts are logged, and a mark ends
    it -- a second run reads nothing. It is started once at the app's start,
    off the loop."""
    import json
    import sqlite3

    from kazma_core.store_registry import DATA_DIR_ENTRIES, SPACE_RULES
    from kazma_ui import session_manager as sm_mod
    from kazma_ui.session_manager import ChatSession, SessionManager

    card = _card(mem)
    card["card_notes"].append(_git_note())
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setenv("KAZMA_DATA_DIR", str(folder))
    path = folder / "chat_sessions.db"
    manager = SessionManager(db_path=str(path), backend="sqlite")
    whole = json.dumps([{"role": "assistant", "parts": [{"type": "hitl", "payload": card}]}])
    plain = json.dumps([{"role": "user", "content": "hello"}])
    with manager._conn:
        manager._conn.execute("INSERT INTO sessions (tenant_id, session_id, messages) VALUES ('default', 'a', ?)",
                              (whole,))
        manager._conn.execute("INSERT INTO sessions (tenant_id, session_id, messages) VALUES ('default', 'b', ?)",
                              (plain,))
    in_hand = ChatSession(session_id="c", tenant_id="default",
                          messages=[{"role": "assistant", "parts": [{"type": "hitl", "payload": dict(card)}]}])
    manager._sessions["default:c"] = in_hand
    with caplog.at_level("INFO", logger="kazma_ui.session_manager"):
        counts = manager.store_card_notes_as_references()
    assert counts == {"read": 1, "rewritten": 1}
    rows = dict(sqlite3.connect(path).execute("SELECT session_id, messages FROM sessions"))
    assert "Omar0" not in rows["a"] and "less -R" not in rows["a"] and rows["b"] == plain
    assert "Omar0" not in repr(in_hand.messages)
    assert (folder / sm_mod.CARD_NOTES_MARK).is_file()
    assert any("1 of 1 chats rewritten" in r.getMessage() for r in caplog.records)
    assert manager.store_card_notes_as_references() == {}
    assert sm_mod.CARD_NOTES_MARK in DATA_DIR_ENTRIES and sm_mod.CARD_NOTES_MARK in SPACE_RULES
    app = (REPO / "kazma-ui/kazma_ui/app.py").read_text(encoding="utf-8")
    assert "get_session_manager().store_card_notes_as_references()" in app


@pytest.mark.parametrize(("lang", "words"), [("en", "does not match this card"), ("ar", "لا يطابق هذه البطاقة")])
def test_a_stale_receipt_is_said_apart(mem, lang, words):
    from kazma_core.safety.card_notes import NOTE_TEXT, forget_receipt_stale

    card = _card(mem, lang=lang)
    assert words in forget_receipt_stale(card)
    both = forget_receipt_stale({**card, "card_lang": ""})
    assert NOTE_TEXT["forget_receipt_stale"]["en"] in both and NOTE_TEXT["forget_receipt_stale"]["ar"] in both
