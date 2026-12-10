"""Each space's X account keeps its own last reading (2026-12).

``x_account`` says how the account's counts changed since the last check and
marks the followers not seen last time. That last reading was one install
key, ``system.x.account_counts``, while every other X key is the space's own
(``x_api.ownership.x_config_key``): a member's account was compared with the
owner's reading ("followers -115 since ..."), and the follower ids another
space's account had were kept beside it.

Now the reading is kept under the space's own key. The class gate reads the
X code: every settings-store read or write there names its key through
``x_config_key``, or is declared install-wide in :data:`INSTALL_X_KEYS` with
why. The control is the tool of before, scanned the same way.
"""

from __future__ import annotations

import ast
import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from kazma_core.config_store import get_config_store
from kazma_core.spaces import scope
from kazma_core.spaces.scope import bind_scope
from kazma_skills.native.x_publisher import tools as t

ROOT = Path(__file__).resolve().parents[1]
SPACE_A, SPACE_B = "sp-x-counts-a", "sp-x-counts-b"

#: X keys that are the install's, not a space's, and why.
INSTALL_X_KEYS: dict[str, str] = {
    "system.x.restore_paused": "a settings restore pauses X publishing on the whole install until checked",
    "system.x.restore_verification_after": "when that restore happened: one moment for the install",
    "connectors.x.reply.filtered_stream": "a switch read only to warn that it is ignored: the stream stays off",
    "memory.embedding": "the install's embedder, named in a reply-qualification report",
    "knowledge.smart_search": "the install's Knowledge search setting, named in the same report",
}
STORE_CALLS = frozenset({"get", "set", "atomic_update", "delete"})
SCOPED_BY = frozenset({"x_config_key", "space_setting_key"})


class _Cfg:
    class credentials:  # noqa: N801 -- the shape get_x_config answers
        @staticmethod
        def complete() -> bool:
            return True

    handle = "KazmaAI"


def _client(counts: dict[str, int], followers: list[dict[str, Any]]):
    class FakeClient:
        def __init__(self, creds) -> None:
            pass

        async def get_account(self):
            return {"id": "42", "username": "acct", "name": "Acct", "public_metrics": dict(counts)}

        async def get_followers(self, user_id, *, max_results=20):
            return list(followers)

    return FakeClient


def _counts(followers: int) -> dict[str, int]:
    return {"followers_count": followers, "following_count": 1, "tweet_count": 1, "listed_count": 0}


@pytest.fixture
def x_spaces(monkeypatch):
    monkeypatch.setattr(scope, "_enforced", True)
    monkeypatch.setattr(t, "get_x_config", lambda: _Cfg())
    keys = [f"tenant.{s}.{t._ACCOUNT_KEY}" for s in (SPACE_A, SPACE_B)] + [t._ACCOUNT_KEY]

    def use(counts, followers=()):
        monkeypatch.setattr("kazma_core.x_api.client.XClient", _client(counts, list(followers)))

    yield use
    for key in keys:
        get_config_store().delete(key)


def _ask_in(space: str, **kw: Any) -> dict[str, Any]:
    async def _go() -> str:
        with bind_scope(space, "owner"):
            return await t.x_account(**kw)

    return json.loads(asyncio.run(_go()))


def test_each_space_compares_with_its_own_last_reading(x_spaces) -> None:
    x_spaces(_counts(120), [{"id": "1", "username": "a"}])
    assert _ask_in(SPACE_A, followers=True)["first_check"] is True
    x_spaces(_counts(5), [{"id": "9", "username": "z"}])
    other = _ask_in(SPACE_B, followers=True)
    assert other.get("first_check") is True and "changes" not in other, other
    assert "followers_note" in other  # no list seen before in this space
    x_spaces(_counts(121), [{"id": "2", "username": "b"}, {"id": "1", "username": "a"}])
    again = _ask_in(SPACE_A, followers=True)
    assert again["changes"]["followers"] == 1
    assert [(p["handle"], p["new"]) for p in again["newest_followers"]] == [("b", True), ("a", False)]
    assert get_config_store().get(t._ACCOUNT_KEY) is None  # no install-wide reading


def test_control_one_install_key_compared_one_space_with_another(x_spaces, monkeypatch) -> None:
    from kazma_core.x_api import ownership

    monkeypatch.setattr(ownership, "x_config_key", lambda key: key)  # the key of before
    x_spaces(_counts(120))
    _ask_in(SPACE_A)
    x_spaces(_counts(5))
    other = _ask_in(SPACE_B)
    assert other["changes"]["followers"] == -115


def test_not_enforced_the_owner_keeps_the_key_of_before(x_spaces, monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", False)
    x_spaces(_counts(7))
    assert json.loads(asyncio.run(t.x_account()))["first_check"] is True
    assert get_config_store().get(t._ACCOUNT_KEY)["followers_count"] == 7


# ── the class gate ─────────────────────────────────────────────────────────


def _constants(tree: ast.Module) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in tree.body:
        if (isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    out[target.id] = node.value.value
    return out


def _is_store(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and (
        (isinstance(node.func, ast.Name) and node.func.id == "get_config_store")
        or (isinstance(node.func, ast.Attribute) and node.func.attr == "get_config_store"))


def unscoped_x_keys(sources: dict[str, str]) -> list[str]:
    """Every settings-store call in *sources* whose key is not scoped to the
    space and not declared the install's."""
    found: list[str] = []
    for rel, text in sources.items():
        tree = ast.parse(text)
        consts = _constants(tree)
        for call in ast.walk(tree):
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and call.func.attr in STORE_CALLS and _is_store(call.func.value) and call.args):
                continue
            key = call.args[0]
            if isinstance(key, ast.Call) and isinstance(key.func, ast.Name) and key.func.id in SCOPED_BY:
                continue
            text_key = key.value if isinstance(key, ast.Constant) else consts.get(getattr(key, "id", ""), None)
            if text_key not in INSTALL_X_KEYS:
                found.append(f"{rel}:{call.lineno} {text_key or ast.unparse(key)}")
    return found


def _x_sources() -> dict[str, str]:
    listed = subprocess.run(
        ["git", "ls-files", "kazma-core/kazma_core/x_api/*.py", "kazma-skills/kazma_skills/native/x_publisher/*.py"],
        cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    return {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in listed if (ROOT / rel).exists()}


def test_every_x_setting_is_the_spaces_or_declared() -> None:
    sources = _x_sources()
    assert "kazma-skills/kazma_skills/native/x_publisher/tools.py" in sources, "the gate reads no X tool"
    assert unscoped_x_keys(sources) == []
    seen = {key for text in sources.values() for key in INSTALL_X_KEYS if f'"{key}"' in text}
    assert seen == set(INSTALL_X_KEYS), f"declared but no longer read: {sorted(set(INSTALL_X_KEYS) - seen)}"


_OLD_TOOL = '''
_ACCOUNT_KEY = "system.x.account_counts"

def _account_snapshot():
    from kazma_core.config_store import get_config_store

    found = get_config_store().get(_ACCOUNT_KEY, None)
    return found if isinstance(found, dict) else {}

def _save_account_snapshot(snapshot):
    from kazma_core.config_store import get_config_store

    get_config_store().set(_ACCOUNT_KEY, snapshot)
'''


def test_control_the_gate_finds_the_tool_of_before() -> None:
    assert unscoped_x_keys({"planted.py": _OLD_TOOL}) == [
        "planted.py:7 system.x.account_counts", "planted.py:13 system.x.account_counts"]
