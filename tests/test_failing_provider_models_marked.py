"""A model whose provider's last check failed is offered as unavailable, with why.

Live, 6 Dec 2026: Qwen's provider read "Chat failing" (the account Qwen
stopped serving on 1 Dec), yet its two models were offered in the chat's
model menus like any other. ``model_options`` now carries each option's
``failing`` (the provider's failed health: ``chat_failing``, ``down``), and
every picker says it in its language: the web chat's picker and menu and
the sidebar's (unavailable unless it is the default), the terminal app's
lists and the chat apps' ``/model``.

The gate: every product file and page script that marks an unserved option
also marks a failing one. Negative control: a picker marking only
``served`` (as every one did) is caught.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from kazma_core.models import options as options_mod
from kazma_ui.i18n import t

ROOT = Path(__file__).resolve().parents[1]

ROWS = [
    {"name": "openai", "base_url": "https://api.openai.com/v1", "api_key": "sk-openai-real-key",
     "enabled": True, "models": ["gpt-5-mini"]},
    {"name": "qwen", "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
     "api_key": "sk-qwen-real-key", "enabled": True, "models": ["qwen-max", "qwen-plus"]},
]


@pytest.fixture
def store(tmp_path, monkeypatch):
    from kazma_core.config_store import ConfigStore

    monkeypatch.setattr("kazma_core.model_registry_store.detect_gcp_project_id", lambda: "")
    s = ConfigStore(db_path=str(tmp_path / "settings.db"))
    yield s
    s.close()


def _registry(store, health: str):
    from kazma_core.model_registry import ModelRegistry

    store.set("providers.list", ROWS, category="providers")
    store.batch_set([("registry.active_provider", "openai", "registry"),
                     ("registry.active_model", "gpt-5-mini", "registry")])
    registry = ModelRegistry(store)
    registry._deserialize()
    registry.set_provider_health("qwen", health)
    return registry


@pytest.mark.parametrize("health,failing", [("chat_failing", "chat_failing"), ("down", "down"),
                                            ("healthy", ""), ("unknown", "")])
def test_each_option_says_whether_its_provider_failed(store, health, failing):
    listed = options_mod.model_options(_registry(store, health), details=False)["options"]
    qwen = [o for o in listed if o["provider"] == "qwen"]
    assert [o["model"] for o in qwen] == ["qwen-max", "qwen-plus"]  # still listed: said, not hidden
    assert {o["failing"] for o in qwen} == {failing}
    assert {o["failing"] for o in listed if o["provider"] == "openai"} == {""}


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_mark_is_the_catalogs_words_in_both_languages(lang):
    for why in ("chat_failing", "down"):
        assert options_mod.failing_mark(why, lang) == t(f"common.ui.model_provider_{why}", lang)
    assert options_mod.failing_mark("chat_failing", "ar") != options_mod.failing_mark("chat_failing", "en")
    assert options_mod.failing_mark("healthy", lang) == ""


def test_the_printed_list_marks_them(store, monkeypatch):
    from kazma_core.settings import model_registry as text_list

    registry = _registry(store, "chat_failing")
    monkeypatch.setattr("kazma_core.model_registry.get_model_registry", lambda: registry)
    printed = text_list.get_model_list_text("tui", "en")
    mark = options_mod.failing_mark("chat_failing", "en")
    assert f"qwen:qwen-max ({mark})" in printed, printed
    assert f"openai:gpt-5-mini ({mark})" not in printed


# ── the gate: every picker that marks `served` marks `failing` ───────────


def _git_files(*patterns: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", *patterns], cwd=ROOT, capture_output=True, text=True,
                         encoding="utf-8", check=True).stdout
    return [p for p in out.splitlines() if p]


#: A place that marks an option its location does not serve.
_MARKS_SERVED = re.compile(r"""not_served_mark\(|served\s*===\s*false|get\(["']served["']\)\s+is\s+False""")
#: ...and marks a failing provider's option.
_MARKS_FAILING = re.compile(r"""failing_mark\(|\.failing\b|get\(["']failing["']\)""")
#: Files that read ``served`` for something other than a picker's mark, with why.
_NOT_PICKERS = {
    "kazma-core/kazma_core/models/options.py": "the list and the marks themselves",
    "kazma-core/kazma_core/spaces/person_models.py": "a person's default: a served model, not a mark",
    "kazma-ui/kazma_ui/static/js/settings_ops.js": "People: which allowed models are unserved (Settings)",
    "kazma-ui/kazma_ui/static/js/swarm.js": "the Swarm page's worker models (Settings-like, not chat)",
}


def unmarked_pickers(sources: dict[str, str]) -> list[str]:
    return sorted(path for path, text in sources.items()
                  if path not in _NOT_PICKERS and _MARKS_SERVED.search(text) and not _MARKS_FAILING.search(text))


def _sources() -> dict[str, str]:
    paths = [p for p in _git_files("kazma-*/kazma_*/*.py", "kazma-*/kazma_*/**/*.py",
                                   "kazma-ui/kazma_ui/static/js/*.js", "kazma-ui/kazma_ui/static/js/**/*.js")
             if "/tests/" not in p and "_tests/" not in p]
    return {p: (ROOT / p).read_text(encoding="utf-8") for p in paths}


def test_every_picker_that_marks_served_marks_failing():
    sources = _sources()
    pickers = [p for p in sources if p not in _NOT_PICKERS and _MARKS_SERVED.search(sources[p])]
    # The gate sees the pickers it is about.
    # There is one chat model picker. The sidebar must never offer its own list.
    components = sources["kazma-ui/kazma_ui/static/js/modules/components.js"]
    assert "/api/models/options" not in components and "modelOptions" not in components
    for path in ("kazma-ui/kazma_ui/static/js/chat.js",
                 "kazma-tui/kazma_tui/widgets/model_picker.py",
                 "kazma-gateway/kazma_gateway/agent_handler/commands.py"):
        assert path in pickers, path
    assert unmarked_pickers(sources) == []
    for path in _NOT_PICKERS:
        assert _MARKS_SERVED.search(sources.get(path, "")), f"{path} no longer reads served: drop it"


def test_control_a_picker_marking_only_served_is_caught():
    old = {"kazma-tui/kazma_tui/x.py": 'if o.get("served") is False:\n    marks.add(o["ref"])\n',
           "kazma-ui/kazma_ui/static/js/y.js": "if (o.served === false) label += mark;"}
    assert unmarked_pickers(old) == sorted(old)


def test_the_chat_picker_disables_them_but_never_the_default_or_this_chats():
    chat = (ROOT / "kazma-ui/kazma_ui/static/js/chat.js").read_text(encoding="utf-8")
    body = chat[chat.index("function _modelUnavailable("):chat.index("function _buildModelMenu(")]
    assert "_modelOptions.default" in body and "_chatModelKey(chatSessionId)" in body
    menu = chat[chat.index("function _buildModelMenu("):chat.index("function _wireModelPicker(")]
    assert "aria-disabled" in menu
    side = (ROOT / "kazma-ui/kazma_ui/templates/components/sidebar.html").read_text(encoding="utf-8")
    assert "sidebar-model" not in side and "install-default-model" not in side
    # The visible menu and native backing select must both disable failed choices.
    assert "var off = _modelUnavailable(o);" in chat
    assert "(off ? ' disabled' : '')" in chat
    assert "if (o.failing) label +=" in chat
