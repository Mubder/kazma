"""Finding 23 (step C1 of ``docs/plans/MEMORY_RECALL_FIXES_PLAN.md``): a
member's turn with no reply was shown without its author.

``episode_text.display_parts`` labelled a line "User: ... / Assistant: ..."
only when both sides were there, and ``recall._for_asker`` named a member
only on a line starting "User: ". So a member's message Kazma did not answer
(its reply failed or was cut, one of many in a busy group) reached the model
as bare text, and in a personal space an unanswered message lost its
"User:". A line is now labelled by where its turn came from
(``episode_text.speakers``): a chat turn's one side carries its label -- in a
shared space another member's name --, a swarm result, a lesson and the
model's own note keep their bare line.

Behaviour, through the real post-turn pipeline and the real ``recall``,
with members named in English and in Arabic:

* another member's unanswered turn is shown under their name, in the block
  (room by rank included) and in ``memory_list``;
* the asker's own unanswered turn shows "User:"; a personal space's too;
* a swarm result stays bare, so the rule's reason still holds;
* the sibling the fix found: ``memory_search`` and ``memory_read`` read a
  memory again by its id, and showed another member's turn -- answered or
  not -- as "User:", which the model reads as the asker. They name it too;
* a follow-up joined to a turn is labelled as its own turn.

Gates, each with its negative control: no line in ``memory/`` (or the memory
tools) is labelled outside ``episode_text.labelled``; every renderer passes
the episode's ``who``; every episode writer's source is declared a chat
turn's or a bare line's.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.spaces import identity, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID

REPO = Path(__file__).resolve().parents[1]
MEMORY = REPO / "kazma-core" / "kazma_core" / "memory"
TOOLS = REPO / "kazma-core" / "kazma_core" / "agent" / "tool_builtins" / "memory.py"
TEAM = "team-c1"
NOURA, KHALID = "noura", "khalid"
AT = 1_780_000_000.0

#: The same group in two languages: the members' names, a message of
#: Noura's Kazma did not answer, Khalid's question about it, Khalid's own
#: unanswered message and his question about that.
GROUPS = {
    "en": SimpleNamespace(
        names={NOURA: "Noura", KHALID: "Khalid"},
        unanswered="The Salalah trip leaves on the ninth from the old harbour.",
        asked="When does the Salalah trip leave?",
        own="My passport renewal appointment is at the embassy on Tuesday.",
        own_asked="When is my passport renewal appointment?",
        follow="and the harbour hotel is booked",
    ),
    "ar": SimpleNamespace(
        names={NOURA: "نورة", KHALID: "خالد"},
        unanswered="رحلة صلالة تطلع يوم تسعة من الميناء القديم.",
        asked="متى تطلع رحلة صلالة؟",
        own="موعد تجديد جوازي في السفارة يوم الثلاثاء.",
        own_asked="متى موعد تجديد جوازي؟",
        follow="خلاص احجز الفندق",
    ),
}


class _Bag:
    """A stand-in embedder: word stems counted, folded, over a shared base
    every text holds (``tests/test_memory_speakers.py``'s), so recall finds
    by shared words with no model."""

    model = "bag-of-words"
    dim = 96

    def encode(self, text: str) -> list[float]:
        from kazma_core.documents.arabic import fold_for_search

        vec = [0.0] * self.dim
        vec[0] = 2.0
        for word in re.findall(r"[^\W\d_]+", fold_for_search(str(text)).lower()):
            vec[1 + int(hashlib.md5(word.encode(), usedforsecurity=False).hexdigest(), 16) % (self.dim - 1)] += 1.0
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]


@pytest.fixture(params=sorted(GROUPS))
def group(request, tmp_path, monkeypatch):
    """A private memory store and a shared space of Noura and Khalid, named
    in the parameter's language; Spaces enforced."""
    from kazma_core.config_store import get_config_store
    from kazma_core.memory import dual_write
    from kazma_core.memory.schema_v2 import ensure_ops_schema, ensure_primary_schema

    lang = GROUPS[request.param]
    for var in ("KAZMA_MEMORY_ENFORCE_TENANT", "KAZMA_PRODUCTION", "KAZMA_MULTI_USER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_MEMORY_STATE_DB", str(tmp_path / "memory_state.db"))
    monkeypatch.setenv("KAZMA_MEMORY_OPS_DB", str(tmp_path / "memory_ops.db"))
    bag = _Bag()
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: bag)
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedding_model_name", lambda: bag.model)
    monkeypatch.setattr("kazma_core.memory.forget.chat_keys", lambda key, **_: [key] if key else [])
    get_config_store().delete(identity.REGISTRY_KEY)

    def people(reg: dict[str, Any]) -> None:
        for account, name in lang.names.items():
            reg["accounts"][account] = {"id": account, "name": name, "role": "member", "enabled": True}

    identity.update_registry(people)
    identity.create_space("Team", created_by=OWNER_ACCOUNT_ID, space_id=TEAM)
    identity.add_member(TEAM, NOURA)
    identity.add_member(TEAM, KHALID)
    db = sqlite3.connect(str(tmp_path / "memory_state.db"), check_same_thread=False)
    db.row_factory = sqlite3.Row
    ensure_primary_schema(db)
    ops = sqlite3.connect(str(tmp_path / "memory_ops.db"))
    ensure_ops_schema(ops)
    ops.commit()
    dual_write._reset_mirror()
    monkeypatch.setattr(scope, "_enforced", True)
    yield SimpleNamespace(db=db, lang=lang, name=lang.names)
    dual_write._reset_mirror()
    ops.close()
    db.close()
    get_config_store().delete(identity.REGISTRY_KEY)


def _say(account: str | None, session: str, text: str, *, n: int = 1, answer: str = "",
         space: str = TEAM) -> str:
    """One turn through the real post-turn pipeline; *answer* "" is a turn
    Kazma did not answer. Its episode's id."""
    from kazma_core.memory.consolidator import _run_turn_memory

    messages = [{"role": "user", "content": text}]
    if answer:
        messages.append({"role": "assistant", "content": answer})
    assert _run_turn_memory(messages, session_id=session, turn=n, tenant_id=space, at=AT + n * 60,
                            said_by=account)
    from kazma_core.paths import primary_memory_db

    with sqlite3.connect(primary_memory_db()) as conn:
        row = conn.execute("SELECT id FROM episodes WHERE session_id = ? AND turn_number = ?",
                           (session, n)).fetchone()
    assert row, "the turn was not written"
    return str(row[0])


def _recall(question: str, asker: str | None, space: str = TEAM) -> tuple[list[str], str]:
    """(each recalled turn's line, the block the model is given)."""
    from kazma_core.memory.recall import format_recall_block, recall

    res = recall(question, tenant_id=space, asker=asker, local_only=True, limit=5)
    assert not res.failed, res.degraded
    return [str(h.metadata.get("display") or "") for h in res.episodes], format_recall_block(res)


def _line_of(block: str, text: str) -> str:
    """The block's line that shows *text*'s first words."""
    head = " ".join(text.split()[:3])
    lines = [line for line in block.splitlines() if head in line]
    assert lines, f"{head!r} is not in the block:\n{block}"
    return lines[0]


# ── Behaviour ───────────────────────────────────────────────────────────────


def test_another_members_unanswered_turn_is_shown_under_their_name(group):
    _say(NOURA, "trip", group.lang.unanswered)
    shown, block = _recall(group.lang.asked, KHALID)
    assert any(line.startswith(f"{group.name[NOURA]}: ") and group.lang.unanswered[:20] in line
               for line in shown), shown
    line = _line_of(block, group.lang.unanswered)
    assert f"{group.name[NOURA]}: {group.lang.unanswered[:20]}" in line, line
    assert "User: " not in line


def test_the_askers_own_unanswered_turn_shows_user(group):
    _say(KHALID, "papers", group.lang.own)
    shown, block = _recall(group.lang.own_asked, KHALID)
    assert any(line.startswith("User: ") and group.lang.own[:20] in line for line in shown), shown
    assert f"User: {group.lang.own[:20]}" in _line_of(block, group.lang.own)


def test_a_personal_spaces_unanswered_turn_shows_user(group):
    _say(OWNER_ACCOUNT_ID, "own", group.lang.own, space=OWNER_SPACE_ID)
    shown, block = _recall(group.lang.own_asked, OWNER_ACCOUNT_ID, space=OWNER_SPACE_ID)
    assert any(line.startswith("User: ") for line in shown), shown
    assert f"User: {group.lang.own[:20]}" in _line_of(block, group.lang.own)


def test_a_swarm_result_stays_bare(group):
    from kazma_core.memory.swarm_bridge import store_swarm_result

    snippet = f"Task: check {group.lang.own_asked}\nResult: {group.lang.own}"
    assert store_swarm_result("researcher", "t-1", snippet, tenant_id=TEAM)
    shown, block = _recall(group.lang.own_asked, KHALID)
    swarm = [line for line in shown if "Task:" in line]
    assert swarm and all(line.startswith("Task:") for line in swarm), shown
    line = _line_of(block, group.lang.own)
    assert "User: " not in line and f"{group.name[KHALID]}: " not in line


def test_the_memory_tools_name_another_members_turn(group):
    """The sibling: memory_search's preview, memory_read's page and
    memory_list read a memory by its id, and showed another member's turn
    as "User:" -- answered or not."""
    from kazma_core.memory.episode_read import preview_episode, read_episode
    from kazma_core.memory.memory_list import list_memories

    one = _say(NOURA, "trip", group.lang.unanswered)
    two = _say(NOURA, "trip", group.lang.asked, n=2, answer=group.lang.own)
    name = group.name[NOURA]
    for eid in (one, two):
        preview, _more = preview_episode(eid, tenant_id=TEAM, asker=KHALID)
        page = read_episode(eid, tenant_id=TEAM, asker=KHALID)
        assert preview.startswith(f"{name}: ") and page["text"].startswith(f"{name}: "), (preview, page)
        # Read by its author, it is theirs: "User:".
        assert preview_episode(eid, tenant_id=TEAM, asker=NOURA)[0].startswith("User: ")
    listed = list_memories(tenant_id=TEAM, about="", asker=KHALID)
    turns = [line["text"] for line in listed.lines if line["kind"] == "conversation"]
    assert turns and all(text.startswith(f"{name}: ") for text in turns), turns


def test_a_joined_follow_up_is_labelled_by_its_turn(group):
    """A follow-up Kazma did not answer, joined to the turn it goes on from:
    "User:" too. (In a shared space a joined turn may be another member's:
    each part is made under its own author, ``recall._who``;
    ``tests/test_recall_shared_neighbours.py``.)"""
    from kazma_core.memory.question_shape import is_follow_up

    assert is_follow_up(group.lang.follow)
    _say(OWNER_ACCOUNT_ID, "trip-chat", group.lang.asked, answer=group.lang.unanswered, space=OWNER_SPACE_ID)
    _say(OWNER_ACCOUNT_ID, "trip-chat", group.lang.follow, n=2, space=OWNER_SPACE_ID)
    shown, _block = _recall(group.lang.asked, OWNER_ACCOUNT_ID, space=OWNER_SPACE_ID)
    joined = [line for line in shown if "-> then:" in line]
    assert joined and f"-> then: User: {group.lang.follow[:10]}" in joined[0], shown


@pytest.mark.parametrize("answer", ["", "Noted."])
def test_a_turn_with_no_author_in_a_shared_space_is_never_the_askers(group, answer):
    """The stage 2 review's L3: a shared space's turn whose author was not
    recorded read as "User:", which the model reads as the asker. It is
    shown under a neutral label in its own language, answered or not."""
    from kazma_core.memory.episode_read import preview_episode, read_episode
    from kazma_core.memory.memory_list import list_memories
    from kazma_core.memory.speakers import _unknown_author

    eid = _say(None, "trip", group.lang.unanswered, answer=answer if group.lang.names[NOURA] == "Noura" else
               ("تمام." if answer else ""))
    label = _unknown_author(group.lang.unanswered)
    shown, block = _recall(group.lang.asked, KHALID)
    assert any(line.startswith(f"{label}: ") for line in shown), shown
    assert not any(line.startswith("User: ") for line in shown), shown
    assert f"{label}: {group.lang.unanswered[:20]}" in _line_of(block, group.lang.unanswered)
    assert preview_episode(eid, tenant_id=TEAM, asker=KHALID)[0].startswith(f"{label}: ")
    assert read_episode(eid, tenant_id=TEAM, asker=KHALID)["text"].startswith(f"{label}: ")
    listed = list_memories(tenant_id=TEAM, about="", asker=KHALID)
    assert all(line["text"].startswith(f"{label}: ") for line in listed.lines if line["kind"] == "conversation")


@pytest.mark.parametrize(("sample", "label"), [("The trip leaves on the ninth.", "Unknown member"),
                                               ("الرحلة تطلع يوم تسعة.", "عضو غير معروف")])
def test_a_turn_with_no_author_is_not_the_readers_when_the_people_cannot_be_read(monkeypatch, sample, label):
    """The stage 2 re-review's Low: with the space's people unreadable,
    ``episode_read`` showed a turn with no recorded author as "User:", the
    reader. It is the neutral label, in the line's language; the reader's
    own turn is still theirs, another member's under its account."""
    from kazma_core.memory import episode_read, speakers
    from kazma_core.spaces.identity import IdentityUnavailable

    def unreadable(_space):
        raise IdentityUnavailable("the identity store is locked")

    monkeypatch.setattr(speakers, "room", unreadable)

    def row(said_by: str | None) -> dict:
        meta = {"source": "dual_write_mirror", **({"said_by": said_by} if said_by else {})}
        return {"metadata_json": json.dumps(meta), "user_text": sample, "assistant_text": "", "tenant_id": TEAM}

    assert episode_read._who(row(None), KHALID) == (label, "Assistant")
    assert episode_read._who(row(KHALID), KHALID) == ("User", "Assistant")
    assert episode_read._who(row(NOURA), KHALID) == (NOURA, "Assistant")


def test_a_personal_spaces_turn_with_no_author_is_still_user(group):
    _say(None, "own", group.lang.own, space=OWNER_SPACE_ID)
    shown, _block = _recall(group.lang.own_asked, OWNER_ACCOUNT_ID, space=OWNER_SPACE_ID)
    assert any(line.startswith("User: ") for line in shown), shown


# ── The gates ───────────────────────────────────────────────────────────────

#: Where a "User:" / "Assistant:" label may be written outside
#: ``episode_text.labelled``, and why: none of these is a memory shown to
#: whoever reads it.
LABEL_DECLARED = {
    "belief_extractor.py": "the deep pass's own message (the benchmark's recordings replay it as it is)",
    "benchmark.py": "an older recording's message form, rebuilt to replay it",
    "topic_summaries.py": "the summary writer's input, which names each turn's author itself",
    "legacy_tables.py": "the V1 turn text's own shape, parsed",
}
_LABEL = re.compile(r"(?:^|[\s\"'(\[{])(?:User|Assistant):")


def _docstrings(tree: ast.AST) -> set[int]:
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                out.add(id(body[0].value))
    return out


def _labels_written(source: str) -> list[int]:
    """Lines of *source* whose string literals (not docstrings) write a
    "User:" or "Assistant:" label."""
    tree = ast.parse(source)
    skip = _docstrings(tree)
    lines: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            if _LABEL.search(node.value):
                lines.append(node.lineno)
    return sorted(set(lines))


def _sources() -> dict[str, str]:
    files = sorted(MEMORY.glob("*.py")) + [TOOLS]
    return {f.name if f.parent == MEMORY else "tool_builtins/memory.py": f.read_text(encoding="utf-8")
            for f in files}


def _unlabelled_elsewhere(sources: dict[str, str]) -> dict[str, list[int]]:
    return {name: found for name, text in sources.items()
            if name not in LABEL_DECLARED and (found := _labels_written(text))}


def test_no_line_is_labelled_outside_the_one_helper():
    assert _unlabelled_elsewhere(_sources()) == {}


def test_negative_control_a_second_copy_of_the_label_is_found():
    planted = {"new_view.py": 'def show(q, a):\n    return f"User: {q} / Assistant: {a}"\n',
               "check.py": 'def mine(line):\n    return line.startswith("User: ")\n'}
    assert _unlabelled_elsewhere(planted) == {"new_view.py": [2], "check.py": [2]}


#: The renderers: every call names whose sides it shows (``who``), or, for
#: recall's own display builders, the episode's metadata it is read from.
_RENDERERS = {"display_parts": "who", "display_at": "who", "display_text": "who", "episode_full_text": "who",
              "_shown": "metadata", "_candidate_shown": "metadata"}


def _calls_without_who(sources: dict[str, str]) -> list[str]:
    found = []
    for name, text in sources.items():
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Call):
                continue
            callee = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            # The memory tools' own ``_shown`` (a hit's display) is not recall's.
            if callee == "_shown" and name == "tool_builtins/memory.py":
                continue
            if callee in _RENDERERS and not any(k.arg == _RENDERERS[callee] for k in node.keywords):
                found.append(f"{name}:{node.lineno}:{callee}")
    return found


def test_every_renderer_names_whose_sides_it_shows():
    assert _calls_without_who(_sources()) == []


def test_negative_control_a_renderer_with_no_who_is_found():
    planted = {"new_view.py": "def show(r):\n    return display_parts(r[0], r[1], r[2])\n",
               "recall.py": "def hit(r):\n    return _shown(r[0], r[1], r[2], compact=True)\n"}
    assert _calls_without_who(planted) == ["new_view.py:2:display_parts", "recall.py:2:_shown"]


#: Calls that write an episode, and the keyword that names its source.
_WRITERS = {"episode_row", "mirror_episode", "write_episode", "_insert_episode"}


def _tracked_python() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "*.py"], cwd=REPO, capture_output=True, text=True, check=True)
    return [REPO / line for line in out.stdout.splitlines() if line.strip()]


def _module_constants(tree: ast.AST) -> dict[str, str]:
    return {t.id: node.value.value for node in getattr(tree, "body", [])
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str) for t in node.targets if isinstance(t, ast.Name)}


def _enclosing_functions(tree: ast.AST) -> dict[int, ast.FunctionDef | ast.AsyncFunctionDef]:
    """``id(call) -> the function it is written in`` (the innermost)."""
    out: dict[int, ast.FunctionDef | ast.AsyncFunctionDef] = {}

    def walk(node: ast.AST, fn: ast.FunctionDef | ast.AsyncFunctionDef | None) -> None:
        for child in ast.iter_child_nodes(node):
            inner = child if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
            if isinstance(child, ast.Call) and fn is not None:
                out[id(child)] = fn
            walk(child, inner)

    walk(tree, None)
    return out


def _parameter_default(fn: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> tuple[bool, ast.AST | None]:
    """(whether *fn* takes a parameter *name*, its default when it has one)."""
    args = fn.args
    positional = [*args.posonlyargs, *args.args]
    defaults = dict(zip([a.arg for a in positional][len(positional) - len(args.defaults):], args.defaults,
                        strict=True))
    defaults.update({a.arg: d for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True) if d is not None})
    taken = any(a.arg == name for a in [*positional, *args.kwonlyargs])
    return taken, defaults.get(name)


#: A module that writes episodes by hand ("INSERT OR IGNORE INTO episodes").
_INSERTS_EPISODES = re.compile(r"INSERT\s+(?:OR\s+\w+\s+)?INTO\s+episodes\b")


def _sources_written(files: dict[str, str]) -> dict[str, set[str]]:
    """``source -> where`` for every episode writer call's ``source=``, and
    every ``"source"`` an episode's metadata is given by hand
    (``setdefault("source", ...)``, a ``{"source": ...}`` literal in a
    module that writes episodes).

    A ``source=`` given as a variable is followed (the stage 2 review's L5):
    a module constant is its value; a parameter of the function the call is
    written in makes that function a writer too -- its default is a source,
    and its own callers' ``source=`` are read the same way, to a fixed
    point; any other variable cannot be read here and is reported as
    ``<variable name>``, never passed over."""
    writers = set(_WRITERS)
    found: dict[str, set[str]] = {}
    parsed = {name: ast.parse(text) for name, text in files.items()}
    while True:
        added: set[str] = set()
        for name, tree in parsed.items():
            consts = _module_constants(tree)
            enclosing = _enclosing_functions(tree)
            text = files[name]
            writes = any(w in text for w in writers) or _INSERTS_EPISODES.search(text) is not None
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    callee = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                    values = []
                    if callee in writers:
                        values = [k.value for k in node.keywords if k.arg == "source"]
                    elif writes and callee == "setdefault" and node.args and isinstance(node.args[0], ast.Constant) \
                            and node.args[0].value == "source" and len(node.args) > 1:
                        values = [node.args[1]]
                    for value in values:
                        where = f"{name}:{node.lineno}"
                        if isinstance(value, ast.Constant) and isinstance(value.value, str):
                            found.setdefault(value.value, set()).add(where)
                        elif isinstance(value, ast.Name) and value.id in consts:
                            found.setdefault(consts[value.id], set()).add(where)
                        elif isinstance(value, ast.Name) and id(node) in enclosing and \
                                _parameter_default(enclosing[id(node)], value.id)[0]:
                            fn = enclosing[id(node)]
                            if fn.name not in writers:
                                added.add(fn.name)
                            default = _parameter_default(fn, value.id)[1]
                            if isinstance(default, ast.Constant) and isinstance(default.value, str):
                                found.setdefault(default.value, set()).add(f"{name}:{fn.lineno}")
                        else:
                            found.setdefault(f"<{ast.unparse(value)}>", set()).add(where)
                elif writes and isinstance(node, ast.Dict):
                    for key, value in zip(node.keys, node.values, strict=True):
                        if isinstance(key, ast.Constant) and key.value == "source" and isinstance(value, ast.Constant) \
                                and isinstance(value.value, str) and value.value.startswith(("backfill_", "swarm_")):
                            found.setdefault(value.value, set()).add(f"{name}:{node.lineno}")
        if not added:
            return found
        writers |= added


def _undeclared(found: dict[str, set[str]]) -> dict[str, set[str]]:
    from kazma_core.memory.episode_text import BARE_SOURCES, CHAT_SOURCES

    return {src: where for src, where in found.items() if src not in CHAT_SOURCES | BARE_SOURCES}


def test_every_episode_writers_source_is_declared():
    from kazma_core.memory.episode_text import BARE_SOURCES, CHAT_SOURCES

    files = {str(p.relative_to(REPO)): p.read_text(encoding="utf-8") for p in _tracked_python()
             if p.parts[len(REPO.parts)] in ("kazma-core", "kazma-ui", "kazma-gateway", "kazma-skills", "scripts")
             and "tests" not in p.parts}
    found = _sources_written(files)
    assert _undeclared(found) == {}
    assert not CHAT_SOURCES & BARE_SOURCES
    # The writers' default is a chat turn's: the live turn passes none.
    import inspect

    from kazma_core.memory.dual_write import episode_row

    assert inspect.signature(episode_row).parameters["source"].default in CHAT_SOURCES
    # The enumeration finds what is there (else an empty scan passes).
    for source in ("dual_write_mirror", "turn_reconcile", "swarm_result", "soul_evolution", "memory_store_tool",
                   "history_import", "benchmark", "backfill_memories"):
        assert source in found or source == "dual_write_mirror", (source, sorted(found))


def test_negative_control_an_undeclared_writer_is_found():
    planted = {"new_writer.py": "def write(t):\n    return mirror_episode(session_id='s', turn_number=1, "
                                "user_text=t, source='calendar_digest')\n"}
    assert _undeclared(_sources_written(planted)) == {"calendar_digest": {"new_writer.py:2"}}


def test_negative_control_a_source_passed_as_a_variable_is_followed():
    """The stage 2 review's L5: a source given as a variable was passed over.
    Through a writer of one's own, to its callers and its default; and a
    variable the gate cannot read is reported, never passed over."""
    planted = {
        "digest.py": ("def keep(text, source='calendar_digest'):\n"
                      "    return mirror_episode(session_id='s', turn_number=1, user_text=text, source=source)\n"
                      "def nightly(text):\n"
                      "    return keep(text, source='nightly_digest')\n"),
        "picked.py": ("def write(text, kind):\n"
                      "    chosen = pick(kind)\n"
                      "    return episode_row(session_id='s', turn_number=1, user_text=text, source=chosen)\n"),
    }
    assert _undeclared(_sources_written(planted)) == {
        "calendar_digest": {"digest.py:1"}, "nightly_digest": {"digest.py:4"}, "<chosen>": {"picked.py:3"}}


def test_an_unknown_source_is_shown_bare_and_two_sides_stay_labelled():
    """The default for a source no one declared: bare, as every one-sided
    line was before C1 -- never "User:" for what may be no one's words."""
    from kazma_core.memory.episode_text import display_parts, speakers

    assert speakers({"source": "calendar_digest"}) is None
    assert display_parts("A digest line.", "", who=speakers({"source": "calendar_digest"}))[0] == "A digest line."
    assert display_parts("q?", "a.", who=None)[0] == "User: q? / Assistant: a."
    assert display_parts("", "Reminder sent.", who=speakers({"source": "dual_write_mirror"}))[0] == (
        "Assistant: Reminder sent.")
    assert display_parts("I'm home.", "", who=speakers('{"source": "turn_reconcile"}', "Noura"))[0] == (
        "Noura: I'm home.")


def _authors_named(sources: dict[str, str]) -> list[str]:
    """Where a renderer names a turn's author past ``Room.line_author``."""
    found = []
    for name, text in sources.items():
        for fn in ast.walk(ast.parse(text)):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or fn.name == "line_author":
                continue
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "shown_author":
                    found.append(f"{name}:{node.lineno}")
    return sorted(set(found))


def test_every_renderer_names_an_author_through_line_author():
    sources = {**_sources(), "speakers.py": (MEMORY / "speakers.py").read_text(encoding="utf-8")}
    assert _authors_named(sources) == []


def test_negative_control_an_author_named_past_line_author_is_found():
    planted = {"new_view.py": "def show(people, said_by, asker):\n    return people.shown_author(said_by, asker)\n"}
    assert _authors_named(planted) == ["new_view.py:2"]
