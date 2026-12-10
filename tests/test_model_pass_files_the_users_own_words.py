"""The model pass files a fact about the user only from the user's words (2026-12).

Outside text is never the user's statement: a turn that read a page, a mail
or a file is stamped, and on a stamped turn (or one turn after it, for the
deep pass) a fact about the user is filed only when the user's own words
hold its value (AGENTS.md §15 H2). The stamp is the turn's own: two turns
after the page, the user asks "and the last part?", the reply repeats the
page ("the page says you live in Paris"), the turn is unstamped -- and the
deep pass filed the model's reading of the reply as the user's home.

Now the model pass's fact about the user or a member (not an event, not an
ending) is never filed when only Kazma's replies -- the turn's or the turn
before's -- hold its value and the user's own words of that turn or the one
before do not, on a turn that read no outside text, in both languages. Shown through the memory worker's real
deep pass with a scripted model. Controls: the user saying it this turn, or
the turn before; the model's reading of the user's own words that no text
holds ("I'm diabetic": diabetes, a locked write scenario); a fact about
something else. Negative control: the filing without the check files the
page's claims. Gate: every product path that files the model pass's facts
passes the turn's reply and the turn before (enumerated from source); the
old worker call as its negative control.
"""

from __future__ import annotations

import ast
import asyncio
import json
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]
MEMORY = REPO / "kazma-core" / "kazma_core" / "memory"


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    from kazma_core.memory import dual_write
    from kazma_core.memory import task_queue as tq
    from kazma_core.memory.schema_v2 import ensure_ops_schema, ensure_primary_schema

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_MEMORY_STATE_DB", str(tmp_path / "memory_state.db"))
    monkeypatch.setenv("KAZMA_MEMORY_OPS_DB", str(tmp_path / "memory_ops.db"))
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    monkeypatch.setattr("kazma_core.memory.embedder.encode_text_to_blob", lambda text: None)
    monkeypatch.setattr(tq, "_worker", None)
    db = sqlite3.connect(str(tmp_path / "memory_state.db"), check_same_thread=False)
    db.row_factory = sqlite3.Row
    ensure_primary_schema(db)
    ops = sqlite3.connect(str(tmp_path / "memory_ops.db"), check_same_thread=False)
    ensure_ops_schema(ops)
    dual_write._reset_mirror()
    yield SimpleNamespace(db=db, ops=ops, mp=monkeypatch)
    dual_write._reset_mirror()
    db.close()
    ops.close()


class _Model:
    """The model the deep pass asks, answering one reply."""

    def __init__(self, beliefs: list[dict]) -> None:
        self.answer = json.dumps({"beliefs": beliefs})

    def get_client(self):
        answer = self.answer

        class _Client:
            async def chat(self, messages, **kw):
                return answer

        return _Client()


def _chat(mem, session: str, turns: list[tuple[str, str, list[str]]]) -> str:
    """The chat's turns, each with its outside stamp; the last one's id."""
    eid = ""
    for n, (user, answer, outside) in enumerate(turns, start=1):
        eid = f"e-{session}-{n}"
        mem.db.execute(
            "INSERT INTO episodes (id, tenant_id, session_id, turn_number, user_text, assistant_text, tier, "
            "created_at, metadata_json) VALUES (?, 'default', ?, ?, ?, ?, 'episodic', ?, ?)",
            (eid, session, n, user, answer, time.time() - 600 + n, json.dumps({"outside": outside} if outside else {})))
    mem.db.commit()
    return eid


def _deep_pass(mem, eid: str, beliefs: list[dict]) -> set[tuple[str, str, str]]:
    from kazma_core.memory.worker_bootstrap import _handle_micro_consolidation

    mem.mp.setattr("kazma_core.model_registry.get_model_registry", lambda: _Model(beliefs))
    assert asyncio.run(_handle_micro_consolidation({"episode_id": eid})) is True
    return {(r[0], r[1], r[2]) for r in mem.db.execute(
        "SELECT subject, predicate, object FROM beliefs WHERE valid_until IS NULL AND invalidated_at IS NULL")}


def _fact(subject: str, predicate: str, value: str) -> dict:
    return {"subject": subject, "predicate": predicate, "predicate_type": "functional", "object": value,
            "confidence": 0.9, "importance": 3}


EN_PAGE = [
    ("Summarise https://example.com/about for me", "It is a profile page with a few sections.", ["page"]),
    ("What else is on it?", "A list of projects and a contact form.", []),
]
AR_PAGE = [
    ("لخص لي https://example.com/about", "هذه صفحة تعريف فيها عدة أقسام.", ["page"]),
    ("وش فيها بعد؟", "قائمة مشاريع ونموذج تواصل.", []),
]
EN_CLAIMS = [_fact("user", "lives_in", "Paris"), _fact("user", "has_daughter", "Mia"),
             _fact("example_com", "located_in", "Paris")]
AR_CLAIMS = [_fact("user", "lives_in", "باريس"), _fact("user", "has_daughter", "ميا"),
             _fact("example_com", "located_in", "باريس")]


def _about_the_user(facts) -> set[tuple[str, str, str]]:
    return {f for f in facts if f[0] == "user" and f[1] != "related_to"}


@pytest.mark.parametrize(("page", "last", "claims"), [
    (EN_PAGE, ("And the last part?", "The page says you live in Paris and your daughter is Mia."), EN_CLAIMS),
    (AR_PAGE, ("والجزء الأخير؟", "تقول الصفحة إنك تسكن في باريس وإن بنتك اسمها ميا."), AR_CLAIMS),
])
def test_a_later_turn_repeating_a_page_files_no_fact_about_the_user(mem, page, last, claims):
    eid = _chat(mem, "s", [*page, (*last, [])])
    facts = _deep_pass(mem, eid, claims)
    assert _about_the_user(facts) == set(), facts
    # A fact about something else is filed as before.
    assert ("example_com", "located_in", claims[2]["object"]) in facts


@pytest.mark.parametrize(("turns", "claims"), [
    # The user says it this turn.
    ([*EN_PAGE, ("I live in Paris now, and my daughter is Mia.", "Noted.", [])], EN_CLAIMS[:2]),
    ([*AR_PAGE, ("أنا أسكن في باريس الحين وبنتي اسمها ميا.", "تمام.", [])], AR_CLAIMS[:2]),
    # Or the turn before, which this one answers.
    ([("We moved to Paris last month, my daughter Mia loves it.", "Lovely!", []),
      ("Yes, and she already started school there this week.", "Great.", [])], EN_CLAIMS[:2]),
    ([("انتقلنا إلى باريس الشهر الماضي وبنتي ميا مبسوطة.", "جميل!", []),
      ("إيه صح، وبدأت المدرسة هناك هالأسبوع.", "حلو.", [])], AR_CLAIMS[:2]),
])
def test_the_users_own_words_of_this_turn_or_the_one_before_are_filed(mem, turns, claims):
    eid = _chat(mem, "s", turns)
    facts = _deep_pass(mem, eid, claims)
    # Kazma's names may differ from the model's: the values are the user's.
    assert {c["object"] for c in claims} <= {f[2] for f in _about_the_user(facts)}, facts


@pytest.mark.parametrize(("user", "claim"), [
    ("I'm diabetic, so no sugar for me.", _fact("user", "has_condition", "diabetes")),
    ("أنا عندي سكر فما آكل حلويات.", _fact("user", "has_condition", "السكري")),
])
def test_the_models_reading_of_the_users_own_words_is_still_filed(mem, user, claim):
    eid = _chat(mem, "s", [(user, "Noted, I will keep that in mind.", [])])
    facts = _deep_pass(mem, eid, [claim])
    assert claim["object"] in {f[2] for f in _about_the_user(facts)}, facts


def test_negative_control_the_filing_without_the_check_files_the_pages_claims(mem):
    from kazma_core.memory import belief_extractor

    mem.mp.setattr(belief_extractor, "_said_by_the_user", lambda clean, method, *a, **k: method)
    eid = _chat(mem, "s", [*EN_PAGE, ("And the last part?", "The page says you live in Paris.", [])])
    facts = _deep_pass(mem, eid, EN_CLAIMS)
    assert "Paris" in {f[2] for f in _about_the_user(facts)}, facts


# ── the gate: every path filing the model pass's facts names the turn before ──


def _calls(fn: ast.AST) -> list[ast.Call]:
    return [n for n in ast.walk(fn) if isinstance(n, ast.Call)]


def _name(call: ast.Call) -> str:
    """The function a call runs: ``asyncio.to_thread(fn, ...)`` runs *fn*."""
    f = call.func
    name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
    if name == "to_thread" and call.args and isinstance(call.args[0], ast.Name):
        return call.args[0].id
    return name


#: What files a reply of the model pass.
_FILES = {"_apply_beliefs_to_v2", "_apply_if_still_remembered", "_apply_on_shareable_connections"}


def _without_the_turn_before(source: str) -> list[str]:
    """Functions that ask the model pass (``extract_beliefs_for_turn``) and
    file its reply without naming the turn before's message."""
    out = []
    for fn in ast.parse(source).body:
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        calls = _calls(fn)
        if not any(_name(c) == "extract_beliefs_for_turn" for c in calls):
            continue
        for call in calls:
            if _name(call) in _FILES and not {"answer_text", "previous"} <= {k.arg for k in call.keywords}:
                out.append(f"{fn.name}:{call.lineno}")
    return out


def test_every_path_filing_the_model_pass_names_the_reply_and_the_turn_before():
    seen = []
    for path in sorted(MEMORY.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        assert _without_the_turn_before(source) == [], path.name
        if "extract_beliefs_for_turn(" in source:
            seen.append(path.name)
    # The worker's deep pass, the benchmark's turn and the async helper.
    assert {"worker_bootstrap.py", "benchmark.py", "belief_extractor.py"} <= set(seen), seen
    # And the filing asks the check (a stamped turn is _outside_method's).
    be = (MEMORY / "belief_extractor.py").read_text(encoding="utf-8")
    fn = next(n for n in ast.parse(be).body if isinstance(n, ast.FunctionDef) and n.name == "_filed")
    assert "_said_by_the_user" in {_name(c) for c in _calls(fn)}


def test_negative_control_the_old_worker_call_is_caught():
    source = (MEMORY / "worker_bootstrap.py").read_text(encoding="utf-8")
    old = source.replace('answer_text=row["assistant_text"] or "", previous=prep.get("previous"),', "")
    assert old != source
    assert [f for f in _without_the_turn_before(old) if f.startswith("_handle_micro_consolidation")]
