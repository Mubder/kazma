"""The active model a provider's location does not serve, in every picker
and as a person's default (review of 73cb2effa).

``model_options`` keeps a Google Agent Platform row's active model with
``served`` False, so no picker is blank. The web pickers marked it; the
terminal app's picker and ``/model set`` completion, and the chat apps'
``/model`` menu and Telegram's buttons, listed it unmarked. A person
(Spaces S2-03) whose allowed list held only that model got it as their
default, and work chosen for them took the first they may use whatever the
location serves.

Every test stubs the model list: no registry, provider or network.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.models import options as options_mod
from kazma_core.spaces import person_models
from kazma_ui.i18n import t

_KEPT = "vx:gemini-3.8-flash"
_SERVED = "vx:gemini-2.5-flash"


def _listed() -> dict[str, Any]:
    """One Agent Platform row at a region: a model it serves and the active
    one it does not."""
    rows = [("gemini-2.5-flash", True), ("gemini-3.8-flash", False)]
    return {"default": _KEPT, "options": [
        {"ref": f"vx:{m}", "provider": "vx", "provider_label": "Agent Platform", "model": m,
         "local": False, "served": served} for m, served in rows]}


@pytest.fixture
def stub_options(monkeypatch):
    monkeypatch.setattr(options_mod, "model_options", lambda registry, details=True: _listed())
    import kazma_core.model_registry as model_registry

    monkeypatch.setattr(model_registry, "get_model_registry",
                        lambda: SimpleNamespace(get_active_profile=lambda: {"provider": "vx",
                                                                            "model": "gemini-3.8-flash"}))


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_mark_is_the_catalogs_words(lang) -> None:
    assert options_mod.not_served_mark(lang) == t("common.ui.model_not_served_here", lang)
    assert options_mod.not_served_mark("ar") != options_mod.not_served_mark("en")


# ── the terminal app ────────────────────────────────────────────────────


async def _picker_lines(lang: str) -> tuple[list[tuple[str, str]], str | None]:
    """The picker's model lines (item name, words on screen) in *lang*, and
    what choosing the marked line returns."""
    from kazma_tui.widgets.model_picker import ModelPicker
    from textual.app import App
    from textual.widgets import ListView, Static

    picked: list[str | None] = []

    class _Host(App):
        theme_manager = SimpleNamespace(language=lang)

        def on_mount(self) -> None:
            self.push_screen(ModelPicker(active_model=_KEPT), picked.append)

    app = _Host()
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        lst = app.screen.query_one("#model-list", ListView)
        lines = [(str(item.name or ""), str(item.query_one(Static).render()))
                 for item in lst.children if "model-provider" not in item.query_one(Static).classes]
        lst.index = next(i for i, item in enumerate(lst.children) if item.name == _KEPT)
        await pilot.pause()
        app.screen.action_select()
        await pilot.pause()
    return lines, (picked[0] if picked else None)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_terminal_picker_marks_the_unserved_model(stub_options, lang) -> None:
    lines, picked = asyncio.run(_picker_lines(lang))
    words = dict(lines)
    mark = t("common.ui.model_not_served_here", lang)
    assert mark in words[_KEPT], lines
    assert mark not in words[_SERVED], lines
    # The mark is words on screen: choosing the line picks the model alone.
    assert picked == _KEPT


def test_the_terminal_completion_marks_the_unserved_model(stub_options) -> None:
    from kazma_tui.chat import ChatPanel

    panel = ChatPanel.__new__(ChatPanel)
    panel._model_cache, panel._model_marks = [], {}
    panel._interface_language = lambda: "ar"
    panel._refresh_model_cache()
    assert panel._model_cache == [_SERVED, _KEPT]
    assert panel._model_marks == {_KEPT: t("common.ui.model_not_served_here", "ar")}


# ── the chat apps ───────────────────────────────────────────────────────


class _Manager:
    def __init__(self) -> None:
        self.said: list[str] = []
        self.markup: list[Any] = []

    async def send(self, outbound: Any) -> None:
        self.said.append(str(outbound.text))
        self.markup.append((outbound.context_metadata or {}).get("reply_markup"))


class _Store:
    async def get(self, _thread_id: str) -> dict[str, Any]:
        return {}


def _model_command(text: str, platform: str, monkeypatch) -> _Manager:
    import kazma_core.chat_model_choice as chat_model_choice
    from kazma_gateway.agent_handler.commands import _try_model_command
    from kazma_gateway.gateway import IncomingMessage

    monkeypatch.setattr(person_models, "_models_here", lambda person=None: None)
    monkeypatch.setattr(chat_model_choice, "chat_model_for", lambda thread_id, *, store=None: "")
    manager = _Manager()
    msg = IncomingMessage(platform=platform, sender_id=f"{platform}:u1", text=text,
                          context_metadata={"channel": "c1", "chat_id": "1"})
    asyncio.run(_try_model_command(msg, _Store(), manager, "t-unserved"))
    return manager


def test_the_model_menu_marks_the_unserved_model(stub_options, monkeypatch) -> None:
    from kazma_ui.i18n import set_install_language

    set_install_language("ar")  # the root conftest puts it back
    said = _model_command("/model", "slack", monkeypatch).said[-1]
    mark = t("common.ui.model_not_served_here", "ar")
    listed = [line for line in said.splitlines() if line.strip()[:1].isdigit()]
    kept = next(line for line in listed if _KEPT in line)
    served = next(line for line in listed if _SERVED in line)
    assert mark in kept and mark not in served, said


def test_the_providers_list_and_buttons_mark_it(stub_options, monkeypatch) -> None:
    mark = t("common.ui.model_not_served_here", "en")
    said = _model_command("/_models_provider vx", "slack", monkeypatch).said[-1]
    assert any(_KEPT in line and mark in line for line in said.splitlines()), said
    markup = _model_command("/_models_provider vx", "telegram", monkeypatch).markup[-1]
    buttons = {b["text"] for row in markup["inline_keyboard"] for b in row}
    assert f"gemini-3.8-flash ({mark})" in buttons and "gemini-2.5-flash" in buttons, buttons


def test_a_marked_button_still_picks_the_model_alone() -> None:
    from kazma_gateway.adapters.callback_store import decode_callback_data
    from kazma_gateway.adapters.telegram_keyboards import build_model_keyboard

    kb = build_model_keyboard("vx", ["gemini-3.8-flash"], {"gemini-3.8-flash": "(not served)"})
    button = kb["inline_keyboard"][0][0]
    assert button["text"] == "gemini-3.8-flash (not served)"
    assert decode_callback_data(button["callback_data"]) == f"model_select:{_KEPT}"


# ── a person's default ──────────────────────────────────────────────────


def _person(monkeypatch, allowed: list[str] | None, default: str = "") -> None:
    models = person_models._PersonModels(
        "acct-y", frozenset(allowed) if allowed is not None else None, default)
    monkeypatch.setattr(person_models, "_models_here", lambda person=None: models)


def test_a_persons_default_is_a_model_the_location_serves(monkeypatch) -> None:
    # The install's default is not theirs; of the two they may use, the
    # first listed is the one the location does not serve.
    _person(monkeypatch, [_KEPT, _SERVED])
    listed = _listed()
    listed = {**listed, "default": "other:model", "options": listed["options"][::-1]}
    answer = person_models.offered(listed)
    assert answer["default"] == _SERVED
    assert "default_served" not in answer


def test_none_served_keeps_the_first_and_says_so(monkeypatch, caplog) -> None:
    _person(monkeypatch, [_KEPT])
    listed = {**_listed(), "default": "other:model"}
    with caplog.at_level("WARNING", logger="kazma_core.spaces.person_models"):
        answer = person_models.offered(listed)
    assert answer["default"] == _KEPT
    assert answer["default_served"] is False
    assert any("not served" in r.getMessage() for r in caplog.records)


def test_control_a_served_default_says_nothing(monkeypatch) -> None:
    _person(monkeypatch, [_SERVED])
    answer = person_models.offered({**_listed(), "default": "other:model"})
    assert answer["default"] == _SERVED and "default_served" not in answer


def test_work_chosen_for_them_takes_a_served_model(monkeypatch) -> None:
    # Sorted, the unserved reference came first and work ran on it.
    unserved, served = "vx:a-unserved", "vx:b-served"
    models = person_models._PersonModels("acct-y", frozenset({unserved, served}))
    monkeypatch.setattr(person_models, "_install_default", lambda: "other:model")
    monkeypatch.setattr(person_models, "_served", lambda ref: ref == served)
    assert person_models._their_choice(models) == served
    monkeypatch.setattr(person_models, "_served", lambda ref: False)
    assert person_models._their_choice(models) == unserved  # none served: the first, refused honestly


def test_served_asks_the_rows_location(monkeypatch) -> None:
    import kazma_core.model_registry as model_registry

    row = {"name": "vx", "preset": "vertex_key", "location": "us-central1"}
    registry = SimpleNamespace(split_model_ref=lambda ref: tuple(ref.split(":", 1)),
                               get_provider=lambda name: row if name == "vx" else None)
    monkeypatch.setattr(model_registry, "get_model_registry", lambda: registry)
    assert person_models._served(_SERVED) is True
    assert person_models._served(_KEPT) is False
    assert person_models._served("openai:gpt-4o") is True
