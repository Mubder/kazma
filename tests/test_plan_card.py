"""The plan card: one message, edited on a step change or a wait.

WhatsApp cannot edit, so it sends at a wait and at the end. With the
runtime switch off, no frame is produced. The catalog's status words and
these lines are the same words.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

from kazma_core.agent.plan_card import (
    PlanMouth,
    apply_plan,
    cli_event,
    _format_lines,
    frame_for,
)


def _step(sid: str, status: str, title: str = "Read the date") -> dict:
    return {"n": 1, "id": sid, "title": title, "status": status, "kind": "read"}


def test_an_edit_inside_the_interval_is_refused() -> None:
    mouth = PlanMouth(edits=True, interval_s=12)
    first = [_step("s1", "running")]
    assert mouth.consider(first, waiting=False, now=0) == "send"
    mouth.note("m1", 0, waiting=False, steps=first)
    later = [_step("s1", "done"), {**_step("s2", "running", "Read the time"), "n": 2}]
    assert mouth.consider(later, waiting=False, now=5) == "skip"
    assert mouth.consider(later, waiting=False, now=12) == "edit"


def test_negative_control_a_zero_interval_may_edit() -> None:
    """The skip above is the interval. With no interval the same change edits."""
    mouth = PlanMouth(edits=True, interval_s=0)
    first = [_step("s1", "running")]
    mouth.note("m1", 0, waiting=False, steps=first)
    later = [_step("s1", "done")]
    assert mouth.consider(later, waiting=False, now=0) == "edit"


def test_whatsapp_sends_at_a_wait_and_at_the_end_and_never_edits() -> None:
    mouth = PlanMouth(edits=False)
    steps = [_step("s1", "running")]
    assert mouth.consider(steps, waiting=False, now=0) == "skip"
    assert mouth.consider(steps, waiting=True, now=1) == "send"
    mouth.note("m1", 1, waiting=True, steps=steps)
    assert mouth.consider(steps, waiting=True, now=2, finished=True) == "skip"
    done = [_step("s1", "done")]
    assert mouth.consider(done, waiting=False, now=3, finished=True) == "send"
    assert mouth.consider(done, waiting=False, now=4) == "skip"


def test_the_end_publishes_a_change_the_interval_held_back() -> None:
    mouth = PlanMouth(edits=True, interval_s=12)
    first = [_step("s1", "running")]
    mouth.note("m1", 0, waiting=False, steps=first)
    later = [_step("s1", "done")]
    assert mouth.consider(later, waiting=False, now=2) == "skip"
    assert mouth.consider(later, waiting=False, now=2, finished=True) == "edit"


def test_a_wait_is_a_reason_to_edit_once_the_interval_has_passed() -> None:
    mouth = PlanMouth(edits=True, interval_s=12)
    steps = [_step("s1", "running")]
    mouth.note("m1", 0, waiting=False, steps=steps)
    assert mouth.consider(steps, waiting=True, now=3) == "skip"
    assert mouth.consider(steps, waiting=True, now=12) == "edit"


def test_lines_come_from_the_catalog_in_both_languages() -> None:
    """CLI and chat-app lines use ``chat.plan_*`` through ``t``, in en and ar."""
    from kazma_ui.i18n import t

    statuses = ("pending", "running", "done", "blocked", "failed")
    steps = [
        {"n": i + 1, "id": f"s{i}", "title": "Check", "status": status, "kind": "read"}
        for i, status in enumerate(statuses)
    ]
    for lang in ("en", "ar"):
        text = _format_lines(steps, lang=lang, waiting=True)
        for status in statuses:
            word = t(f"chat.plan_{status}", lang)
            assert word in text
            other = "ar" if lang == "en" else "en"
            if t(f"chat.plan_{status}", other) != word:
                assert t(f"chat.plan_{status}", other) not in text
        assert t("chat.plan_waiting", lang) in text


def test_negative_control_a_private_word_list_is_not_the_catalog() -> None:
    """The old second copy can say the English word in Arabic. ``t`` does not."""
    from kazma_ui.i18n import t

    second_copy = {"running": {"en": "Running", "ar": "Running"}}
    assert second_copy["running"]["ar"] != t("chat.plan_running", "ar")
    assert t("chat.plan_running", "ar") in _format_lines(
        [_step("s1", "running", "تحقق")], lang="ar"
    )


def test_runtime_off_sends_no_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "kazma_core.agent.plan_card.task_runtime_enabled",
        lambda: False,
        raising=False,
    )
    # frame_for imports the function inside the call.
    monkeypatch.setattr(
        "kazma_core.agent.task_runtime_config.task_runtime_enabled",
        lambda: False,
    )
    assert frame_for("any-thread") is None
    assert cli_event("any-thread", "en") is None


class _Box:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.edits: list[tuple[str, str]] = []

    async def send(self, text: str) -> str:
        self.sent.append(text)
        return "m1"

    async def edit(self, message_id: str, text: str) -> bool:
        self.edits.append((message_id, text))
        return True


@pytest.mark.asyncio
async def test_apply_plan_edits_the_same_message() -> None:
    mouth = PlanMouth(edits=True, interval_s=12)
    box = _Box()
    first = [_step("s1", "running", "Check the date")]
    assert await apply_plan(mouth, box, first, waiting=False, now=0, lang="en") == "send"
    later = [_step("s1", "done", "Check the date")]
    assert await apply_plan(mouth, box, later, waiting=False, now=12, lang="en") == "edit"
    assert box.sent and "Running" in box.sent[0]
    assert box.edits and box.edits[0][0] == "m1" and "Done" in box.edits[0][1]
    assert await apply_plan(mouth, box, later, waiting=False, now=13, lang="en") == "skip"


_PLAN_READS = frozenset({"frame_for", "cli_event"})
_PRODUCT = ("kazma-core/", "kazma-gateway/", "kazma-ui/", "kazma-cli/", "kazma-tui/")
_ROOT = Path(__file__).resolve().parents[1]

# The CLI listener before this fix: it called the ledger read on the loop.
_OLD_LISTENER = "def _on_plan(tid):\n    ev = cli_event(tid, 'en')\n    print(ev)\n"


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    found: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            found[child] = node
    return found


def plan_reads_on_the_caller(tree: ast.AST) -> list[str]:
    """Calls of ``frame_for`` or ``cli_event``.

    The call inside ``cli_event`` is that function. Every other call runs
    on the caller's thread. A plan listener runs on the event loop, so the
    read belongs in ``asyncio.to_thread`` (the name is passed, not called).
    """
    parents = _parents(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or _call_name(node.func) not in _PLAN_READS:
            continue
        owner: ast.AST | None = node
        name = ""
        while owner is not None:
            owner = parents.get(owner)
            if isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = owner.name
                break
        if name == "cli_event":
            continue
        found.append(f"{name or '<module>'}:{node.lineno}")
    return found


def _assigns(tree: ast.AST, name: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    return True
    return False


def _calls(fn: ast.AST, name: str) -> bool:
    return any(isinstance(node, ast.Call) and _call_name(node.func) == name for node in ast.walk(fn))


def test_plan_lines_read_the_catalog_not_a_second_copy() -> None:
    """``_format_lines`` asks the catalog. A private ``STATUS_WORD`` is the old copy."""
    planted = ast.parse(
        "STATUS_WORD = {'running': {'en': 'Running', 'ar': 'Running'}}\n"
        "def _format_lines(steps, *, lang, waiting=False):\n"
        "    return STATUS_WORD['running'][lang]\n"
        "def _plan_word(key, lang):\n"
        "    return STATUS_WORD['running'][lang]\n"
    )
    assert _assigns(planted, "STATUS_WORD")
    planted_lines = next(node for node in planted.body if isinstance(node, ast.FunctionDef) and node.name == "_format_lines")
    assert not _calls(planted_lines, "_plan_word")

    source = (_ROOT / "kazma-core" / "kazma_core" / "agent" / "plan_card.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert not _assigns(tree, "STATUS_WORD")
    assert not _assigns(tree, "WAITING_WORD")
    lines = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "_format_lines")
    word = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "_plan_word")
    assert _calls(lines, "_plan_word")
    assert _calls(word, "t")


def test_a_plan_read_is_not_handed_to_the_caller() -> None:
    """No product code calls the plan frame itself, except ``cli_event``.

    The old CLI listener did, on the event loop. That planted body is caught.
    """
    assert plan_reads_on_the_caller(ast.parse(_OLD_LISTENER)) == ["_on_plan:2"]

    raw = subprocess.check_output(["git", "ls-files", "-z", *_PRODUCT], cwd=_ROOT)
    bad: list[str] = []
    for name in raw.decode().split("\0"):
        if not name.endswith(".py"):
            continue
        tree = ast.parse((_ROOT / name).read_text(encoding="utf-8"), filename=name)
        bad.extend(f"{name}:{spot}" for spot in plan_reads_on_the_caller(tree))
    assert bad == []


def test_a2a_status_carries_steps_only_when_a_plan_exists() -> None:
    from kazma_ui.a2a_api import _Task

    task = _Task(id="t1", context="c1", request="hello")
    shown = task.view({"steps": [_step("s1", "running")], "waiting": True})
    assert shown["status"]["steps"][0]["status"] == "running"
    assert shown["status"]["waiting"] is True
    # No plan (the runtime is off, or the task has none): the status is unchanged.
    assert "steps" not in task.view()["status"]
    assert "steps" not in task.view(None)["status"]
