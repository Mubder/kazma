"""The active model a provider's location does not serve, in every picker
and as a person's default (reviews of 73cb2effa and 2ebde9601).

``model_options`` keeps a Google Agent Platform row's active model with
``served`` False, so no picker is blank. The web chat's pickers marked it;
the terminal app's picker, ``/model set`` completion and ``/model`` list,
the chat apps' ``/model`` menu and Telegram's buttons, Settings -> People
and Settings -> X listed it unmarked, and the Swarm page's worker selects
read the provider rows' raw lists, which nothing asks the location about.
A person (Spaces S2-03) whose allowed list held only that model got it as
their default, and work chosen for them took the first of ``sorted(allowed)``
by another rule.

The gate at the end finds every model picker from source and requires it
to come from ``model_options`` (or the served-aware list it answers at
``/api/models/options``) and to read ``served``, with planted controls.

Every test stubs the model list: no registry, provider or network.
"""

from __future__ import annotations

import ast
import asyncio
import logging
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.models import options as options_mod
from kazma_core.spaces import person_models
from kazma_ui.i18n import t

ROOT = Path(__file__).resolve().parents[1]

_KEPT = "vx:gemini-3.8-flash"
_SERVED = "vx:gemini-2.5-flash"


def _listed(default: str = _KEPT, kept_first: bool = False) -> dict[str, Any]:
    """One Agent Platform row at a region: a model it serves and the active
    one it does not (listed last, as ``model_options`` lists it)."""
    rows = [("gemini-2.5-flash", True), ("gemini-3.8-flash", False)]
    if kept_first:
        rows.reverse()
    return {"default": default, "options": [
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


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_without_the_web_ui_the_mark_keeps_its_language(lang, monkeypatch) -> None:
    import builtins

    real_import = builtins.__import__

    def no_web_ui(name, *args, **kwargs):
        if name.startswith("kazma_ui"):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_web_ui)
    assert options_mod.not_served_mark(lang) == t("common.ui.model_not_served_here", lang)
    not_offered = getattr(options_mod, "not_offered_mark", lambda _lang: None)
    assert not_offered(lang) == t("common.ui.model_not_offered", lang)


def test_the_model_menu_says_when_no_provider_offers_the_model(stub_options, monkeypatch) -> None:
    """People said calls on a default no working provider offers fail; the
    /model head line named it unmarked (review of 5088c16fd)."""
    import kazma_core.chat_model_choice as chat_model_choice
    from kazma_gateway.agent_handler.commands import _try_model_command
    from kazma_gateway.gateway import IncomingMessage

    monkeypatch.setattr(person_models, "_models_here", lambda person=None: None)
    words = t("common.ui.model_not_offered", "en")
    for own, marked in (("gone:model", True), (_SERVED, False), ("gemini-2.5-flash", False)):
        monkeypatch.setattr(chat_model_choice, "chat_model_for", lambda thread_id, *, store=None, own=own: own)
        manager = _Manager()
        msg = IncomingMessage(platform="slack", sender_id="slack:u1", text="/model", context_metadata={"channel": "c1"})
        asyncio.run(_try_model_command(msg, _Store(), manager, "t-gone"))
        head = manager.said[-1].splitlines()[0]
        assert (words in head) is marked, (own, head)


# ── the terminal app ────────────────────────────────────────────────────


async def _picker(lang: str) -> tuple[list[str], list[str], str | None]:
    """The picker in *lang*: its model lines and header lines as on screen,
    and what choosing the line of the kept model returns."""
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
        statics = [item.query_one(Static) for item in lst.children]
        models = [str(s.render()) for s in statics if "model-provider" not in s.classes]
        headers = [str(s.render()) for s in statics if "model-provider" in s.classes]
        index = next((i for i, s in enumerate(statics) if _KEPT in str(s.render())), None)
        if index is not None:
            lst.index = index
            await pilot.pause()
            app.screen.action_select()
            await pilot.pause()
    return models, headers, (picked[0] if picked else None)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_terminal_picker_marks_the_unserved_model(stub_options, lang) -> None:
    models, _headers, _picked = asyncio.run(_picker(lang))
    mark = t("common.ui.model_not_served_here", lang)
    kept = [line for line in models if _KEPT in line]
    served = [line for line in models if _SERVED in line]
    assert kept and served, models
    assert mark in kept[0], models
    assert mark not in served[0], models


def test_choosing_the_marked_line_picks_the_model_alone(stub_options) -> None:
    _models, _headers, picked = asyncio.run(_picker("en"))
    assert picked == _KEPT


def test_the_terminal_pickers_headers_name_the_provider(stub_options) -> None:
    _models, headers, _picked = asyncio.run(_picker("en"))
    assert [h.strip() for h in headers] == ["Agent Platform"]


def test_the_terminal_completion_marks_the_unserved_model(stub_options) -> None:
    from kazma_tui.chat import ChatPanel

    panel = ChatPanel.__new__(ChatPanel)
    panel._model_cache, panel._model_marks = [], {}
    panel._interface_language = lambda: "ar"
    panel._refresh_model_cache()
    assert panel._model_cache == [_SERVED, _KEPT]
    assert panel._model_marks == {_KEPT: t("common.ui.model_not_served_here", "ar")}


def test_the_terminal_model_list_marks_it(stub_options) -> None:
    """The terminal app's /model and its command palette print this list."""
    from kazma_core.settings.model_registry import get_model_list_text

    text = get_model_list_text("tui")
    mark = t("common.ui.model_not_served_here", "en")
    kept = next(line for line in text.splitlines() if _KEPT in line)
    served = next(line for line in text.splitlines() if _SERVED in line)
    assert mark in kept and mark not in served, text
    assert "[Agent Platform]" in text, text
    assert t("common.ui.model_not_served_here", "ar") in get_model_list_text("tui", "ar")
    telegram = get_model_list_text("telegram")
    assert any(_KEPT in line and mark in line for line in telegram.splitlines()), telegram


def test_the_terminal_callers_pass_its_language() -> None:
    for path in ("kazma-tui/kazma_tui/app.py", "kazma-tui/kazma_tui/widgets/command_palette.py"):
        tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and getattr(n.func, "id", "") == "get_model_list_text"]
        assert calls and all(len(c.args) == 2 and "language" in ast.unparse(c.args[1]) for c in calls), path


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
    said = _model_command("/model", "slack", monkeypatch).said[-1]
    mark = t("common.ui.model_not_served_here", "en")
    listed = [line for line in said.splitlines() if line.strip()[:1].isdigit()]
    kept = next(line for line in listed if _KEPT in line)
    served = next(line for line in listed if _SERVED in line)
    assert mark in kept and mark not in served, said
    # The head line names the default in use, marked too.
    head = said.splitlines()[0]
    assert _KEPT in head and mark in head, head


def test_the_model_menu_is_one_language(stub_options, monkeypatch) -> None:
    """The /model reply is English; on an Arabic install the mark was the one
    Arabic phrase inside it."""
    from kazma_ui.i18n import set_install_language

    set_install_language("ar")  # the root conftest puts it back
    said = _model_command("/model", "slack", monkeypatch).said[-1]
    assert t("common.ui.model_not_served_here", "en") in said
    assert t("common.ui.model_not_served_here", "ar") not in said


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


# ── Settings -> X ───────────────────────────────────────────────────────


def test_settings_x_names_the_unserved_models(monkeypatch) -> None:
    import kazma_core.model_registry as model_registry
    from kazma_core.x_api.model_selection import model_options as x_options

    row = {"name": "vx", "preset": "vertex_key", "location": "us-central1", "enabled": True,
           "model": "gemini-3.8-flash", "base_url": "https://aiplatform.googleapis.com/v1"}
    registry = SimpleNamespace(list_providers=lambda: [row],
                               get_visible_models=lambda name: ["gemini-2.5-flash"])
    monkeypatch.setattr(model_registry, "get_model_registry", lambda: registry)
    [option] = x_options()
    assert option["models"] == ["gemini-3.8-flash", "gemini-2.5-flash"]
    assert option["unserved"] == ["gemini-3.8-flash"]


# ── a person's default: one rule ────────────────────────────────────────


def _person(allowed: list[str] | None, default: str = "") -> person_models._PersonModels:
    return person_models._PersonModels("acct-y", frozenset(allowed) if allowed is not None else None, default)


def _here(monkeypatch, models: person_models._PersonModels) -> None:
    monkeypatch.setattr(person_models, "_models_here", lambda person=None: models)


@pytest.fixture
def fresh_warnings(monkeypatch):
    # raising=False: the parent commits had no such set, and these tests
    # must fail there on what they check, not at setup.
    monkeypatch.setattr(person_models, "_WARNED", set(), raising=False)


def test_a_persons_default_is_a_model_the_location_serves(monkeypatch, fresh_warnings) -> None:
    # The install's default is not theirs; of the two they may use, the
    # first listed is the one the location does not serve.
    _here(monkeypatch, _person([_KEPT, _SERVED]))
    answer = person_models.offered(_listed("other:model", kept_first=True))
    assert answer["default"] == _SERVED
    assert "default_served" not in answer


def test_none_served_keeps_the_first_and_says_so_once(monkeypatch, caplog, fresh_warnings) -> None:
    _here(monkeypatch, _person([_KEPT]))
    with caplog.at_level(logging.WARNING, logger="kazma_core.spaces.person_models"):
        for _ in range(3):
            answer = person_models.offered(_listed("other:model"))
    assert answer["default"] == _KEPT
    assert answer["default_served"] is False
    said = [r for r in caplog.records if "not served" in r.getMessage()]
    assert len(said) == 1, [r.getMessage() for r in said]


def test_the_warned_set_is_bounded(monkeypatch, fresh_warnings) -> None:
    monkeypatch.setattr(person_models, "_WARNED_MAX", 3, raising=False)
    for n in range(10):
        _here(monkeypatch, person_models._PersonModels(f"acct-{n}", frozenset({_KEPT})))
        person_models.offered(_listed("other:model"))
    assert 0 < len(person_models._WARNED) <= 3


def test_control_a_served_default_says_nothing(monkeypatch, fresh_warnings) -> None:
    _here(monkeypatch, _person([_SERVED]))
    answer = person_models.offered(_listed("other:model"))
    assert answer["default"] == _SERVED and "default_served" not in answer


def test_an_install_default_the_location_does_not_serve_is_kept(monkeypatch, fresh_warnings) -> None:
    """By design (section 70 (7)): the install's choice, marked everywhere."""
    _here(monkeypatch, _person([_KEPT, _SERVED]))
    answer = person_models.offered(_listed(_KEPT))
    assert answer["default"] == _KEPT and answer["default_served"] is False


def test_a_default_no_provider_offers_is_said(monkeypatch, caplog, fresh_warnings) -> None:
    """Their own default on a removed provider read as served (review of
    3b2daaed2)."""
    gone = "removed:model"
    _here(monkeypatch, _person([gone, _SERVED], default=gone))
    with caplog.at_level(logging.WARNING, logger="kazma_core.spaces.person_models"):
        answer = person_models.offered(_listed("other:model"))
    assert answer["default"] == gone
    assert answer["default_served"] is False and answer["default_offered"] is False
    assert any("offered by no working provider" in r.getMessage() for r in caplog.records)


def _work_choice(monkeypatch, listed: dict[str, Any], models: person_models._PersonModels) -> str:
    """:func:`person_models._their_choice` over *listed* as the install's list."""
    monkeypatch.setattr(options_mod, "model_options", lambda registry, details=True: listed)
    import kazma_core.model_registry as model_registry

    monkeypatch.setattr(model_registry, "get_model_registry", lambda: SimpleNamespace())
    return person_models._their_choice(models)


def test_work_chosen_for_them_takes_a_served_model(monkeypatch) -> None:
    # Sorted, the unserved reference came first and work ran on it.
    unserved, served = "vx:a-unserved", "vx:b-served"
    listed = {"default": "other:model", "options": [
        {"ref": unserved, "provider": "vx", "model": "a-unserved", "served": False},
        {"ref": served, "provider": "vx", "model": "b-served", "served": True}]}
    models = _person([unserved, served])
    assert sorted(models.allowed)[0] == unserved  # what the old rule took
    assert _work_choice(monkeypatch, listed, models) == served


def test_work_and_pickers_agree(monkeypatch, fresh_warnings) -> None:
    for allowed, listed in (([_KEPT, _SERVED], _listed("other:model", kept_first=True)),
                            ([_KEPT], _listed("other:model")),
                            ([_SERVED, _KEPT], _listed(_KEPT))):
        models = _person(allowed)
        _here(monkeypatch, models)
        assert _work_choice(monkeypatch, listed, models) == person_models.offered(listed)["default"], allowed


def test_work_never_takes_a_model_no_provider_offers(monkeypatch) -> None:
    """``sorted(allowed)`` held references of removed or disabled providers."""
    gone = "aaa-removed:model"
    models = _person([gone, _SERVED])
    assert sorted(models.allowed)[0] == gone  # what the old rule took
    assert _work_choice(monkeypatch, _listed("other:model"), models) == _SERVED


def test_the_model_menu_names_the_default_the_person_has(stub_options, monkeypatch, fresh_warnings) -> None:
    """A member allowed only the served model was told the install's model
    (review of 3b2daaed2)."""
    import kazma_core.chat_model_choice as chat_model_choice
    from kazma_gateway.agent_handler.commands import _try_model_command
    from kazma_gateway.gateway import IncomingMessage

    _here(monkeypatch, _person([_SERVED]))
    monkeypatch.setattr(chat_model_choice, "chat_model_for", lambda thread_id, *, store=None: "")
    manager = _Manager()
    msg = IncomingMessage(platform="slack", sender_id="slack:u1", text="/model",
                          context_metadata={"channel": "c1"})
    asyncio.run(_try_model_command(msg, _Store(), manager, "t-member"))
    head = manager.said[-1].splitlines()[0]
    assert _SERVED in head and _KEPT not in head, head
    assert t("common.ui.model_not_served_here", "en") not in head


def test_the_model_menu_compares_references_as_references(monkeypatch) -> None:
    """The head line's mark compared raw strings: ``VX:m`` was not ``vx:m``."""
    import kazma_core.chat_model_choice as chat_model_choice
    from kazma_gateway.agent_handler import commands
    from kazma_gateway.gateway import IncomingMessage

    groups = [{"name": "vx", "display_name": "vx", "models": ["gemini-3.8-flash"], "refs": [_KEPT],
               "unserved": [_KEPT]}]
    monkeypatch.setattr(commands, "_model_menu", lambda: (groups, "VX:gemini-3.8-flash"), raising=False)
    monkeypatch.setattr(commands, "_get_visible_providers", lambda: groups)
    monkeypatch.setattr(chat_model_choice, "chat_model_for", lambda thread_id, *, store=None: "")
    manager = _Manager()
    msg = IncomingMessage(platform="slack", sender_id="slack:u1", text="/model", context_metadata={"channel": "c1"})
    asyncio.run(commands._try_model_command(msg, _Store(), manager, "t-key"))
    head = manager.said[-1].splitlines()[0]
    assert t("common.ui.model_not_served_here", "en") in head, head


def test_people_shows_each_persons_default_and_whether_it_is_served(monkeypatch) -> None:
    from kazma_core.spaces import member_code, people
    from kazma_ui import people_api

    # raising=False: on the parent the route runs its own code and this
    # test fails on the missing answer, not on the stub.
    monkeypatch.setattr(person_models, "listed_options", lambda: _listed("other:model"), raising=False)
    monkeypatch.setattr(options_mod, "model_options", lambda registry, details=True: _listed("other:model"))
    monkeypatch.setattr(people_api, "_not_admin", lambda request: None)
    monkeypatch.setattr(people_api, "_spent_today", lambda: ({}, "2026-12-02"))
    monkeypatch.setattr(member_code, "network_refusal", lambda: "")
    persons = [{"id": "acct-y", "models": {"allowed": [_KEPT], "default": "", "admin": False}},
               {"id": "acct-z", "models": {"allowed": [_SERVED, _KEPT], "default": "", "admin": False}},
               {"id": "acct-g", "models": {"allowed": ["gone:model", _SERVED], "default": "gone:model",
                                           "admin": False}},
               {"id": "owner", "models": {"allowed": None, "default": "", "admin": True}}]
    monkeypatch.setattr(people, "list_people", lambda: [dict(p, models=dict(p["models"])) for p in persons])
    for name in ("list_shared_spaces", "closed_spaces"):
        monkeypatch.setattr(people, name, lambda: [])
    monkeypatch.setattr(people, "broken_at", lambda: None)
    monkeypatch.setattr(people, "limits_for_people", lambda: {})
    router = people_api.create_people_router()
    route = next(r for r in router.routes if getattr(r, "path", "") == "/api/people" and "GET" in r.methods)
    import json

    body = json.loads(route.endpoint(request=None).body)
    shown = {p["id"]: p["models"].get("in_use") for p in body["people"]}
    assert shown == {
        "acct-y": {"ref": _KEPT, "state": "not_served", "served": False, "offered": True},
        "acct-z": {"ref": _SERVED, "state": "served", "served": True, "offered": True},
        "acct-g": {"ref": "gone:model", "state": "not_offered", "served": False, "offered": False},
        "owner": None}


@pytest.mark.parametrize("key", ["settings.people_models_default_not_served",
                                 "settings.people_models_default_not_offered"])
def test_people_words_are_in_both_languages(key) -> None:
    en, ar = t(key, "en", model="m"), t(key, "ar", model="m")
    assert en != key and ar != key and en != ar and "m" in en and "m" in ar


# ── the gate: every model picker reads the served-aware list ────────────


def _git_files(*patterns: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", *patterns], cwd=ROOT, capture_output=True, text=True,
                         encoding="utf-8", check=True).stdout
    return [p for p in out.splitlines() if p and "/vendor/" not in p]


def _read(paths: list[str]) -> dict[str, str]:
    return {p: (ROOT / p).read_text(encoding="utf-8") for p in paths if (ROOT / p).is_file()}


# -- browser files, per function --

#: A function reads a provider's model lists itself: the rows' raw lists,
#: the lists the swarm, the setup guide and the provider setup answer, or a
#: row's ``models``.
_RAW_LISTS = re.compile(
    r"\b(?:discovered_models|visible_models|all_models)\b"
    r"|/api/swarm/models|/api/setup/models|/api/providers/setup/models"
    r"|\b(?:p|provider|row|entry|prov)\.models\b")
#: A function turns a model option into words on screen.
_SHOWS_OPTION = re.compile(r"\b(?:o|option)\.model\b")
_SINK = re.compile(r"innerHTML|textContent|\blabel\b|x-text|<option")
_SERVED_WORD = re.compile(r"served", re.IGNORECASE)

#: (file, function) that read a provider's own lists, and why that is not a
#: picker of a model to use. ``<template>`` is a whole template.
_ROW_EDITORS = {
    ("kazma-ui/kazma_ui/templates/settings.html", "<template>"):
        "the provider editor's discovered list: which models the row shows (settings_hub.js)",
    ("kazma-ui/kazma_ui/static/js/settings_hub.js", "loadHubProviders"):
        "keeps the rows' discovered lists for the provider editor",
    ("kazma-ui/kazma_ui/static/js/settings_hub.js", "filteredDiscoveredModels"):
        "the provider editor: the row's discovered list, to choose which it shows",
    ("kazma-ui/kazma_ui/static/js/settings_hub.js", "toggleAllModels"):
        "the provider editor ticks all of the row's discovered list",
    ("kazma-ui/kazma_ui/static/js/settings_hub.js", "openHubProviderModal"):
        "the provider editor's typed models field",
    ("kazma-ui/kazma_ui/static/js/settings_hub.js", "providerFormBody"):
        "the provider editor's typed models, sent when it is saved",
    ("kazma-ui/kazma_ui/static/js/settings_hub.js", "testHubProviderFromModal"):
        "the provider editor's check of its typed models",
    ("kazma-ui/kazma_ui/static/js/settings_provider_setup.js", "_setupFind"):
        "the guided setup asks a new row's server for its list, before the row exists",
    ("kazma-ui/kazma_ui/static/js/settings_provider_setup.js", "setupShownList"):
        "the guided setup: a new row's discovered list, to tick the ones it shows",
    ("kazma-ui/kazma_ui/static/js/setup_guide.js", "list"):
        "the first-run guide lists what a server has before any row exists; the row it makes is at global, "
        "where every listed model is served",
    ("kazma-ui/kazma_ui/static/js/settings_integrations.js", "xReplyAIModels"):
        "Settings -> X's list (x_api model_options: get_visible_models, row_serves), marked by "
        "xReplyAIModelLabel",
}

_JS_HEAD = re.compile(
    r"(?:\bfunction\s*\*?\s*([A-Za-z_$][\w$]*)\s*\("
    r"|^[ \t]*(?:async\s+)?([A-Za-z_$][\w$]*)\s*\([^()]*\)\s*\{"
    r"|\b([A-Za-z_$][\w$]*)\s*[:=]\s*(?:async\s+)?(?:function\b|\([^()]*\)\s*=>\s*\{))",
    re.MULTILINE)
_NOT_NAMES = {"if", "for", "while", "switch", "catch", "function", "return", "with"}


def _js_close(text: str, start: int) -> int:
    """The index after the brace matching the ``{`` at *start* (strings,
    template literals and comments skipped)."""
    depth, i, n = 0, start, len(text)
    while i < n:
        c = text[i]
        if c in "\"'`":
            i += 1
            while i < n and text[i] != c:
                i += 2 if text[i] == "\\" else 1
        elif text.startswith("//", i):
            i = text.find("\n", i)
            i = n if i < 0 else i
        elif text.startswith("/*", i):
            i = text.find("*/", i + 2)
            i = n if i < 0 else i + 1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _blank_comments(text: str) -> str:
    """*text* with its comments blanked (positions kept): a comment naming
    an address is not a read of it."""
    out, i, n = list(text), 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'`":
            i += 1
            while i < n and text[i] != c:
                i += 2 if text[i] == "\\" else 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            end = n if end < 0 else end
            out[i:end] = " " * (end - i)
            i = end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            end = n if end < 0 else end + 2
            out[i:end] = [ch if ch == "\n" else " " for ch in text[i:end]]
            i = end - 1
        i += 1
    return "".join(out)


def js_functions(text: str) -> list[tuple[str, int, int]]:
    """``(name, start, end)`` of each named function in *text*."""
    found = []
    for m in _JS_HEAD.finditer(text):
        name = next(g for g in m.groups() if g)
        if name in _NOT_NAMES:
            continue
        brace = text.find("{", m.end() - 1 if text[m.end() - 1] == "{" else m.end())
        if brace < 0:
            continue
        found.append((name, m.start(), _js_close(text, brace)))
    return found


def _innermost(spans: list[tuple[str, int, int]], at: int) -> tuple[str, int, int] | None:
    inside = [s for s in spans if s[1] <= at < s[2]]
    return min(inside, key=lambda s: s[2] - s[1]) if inside else None


def browser_pickers_off_the_list(sources: dict[str, str]) -> list[str]:
    """Per function of each browser file: one that reads a provider's own
    lists (:data:`_RAW_LISTS`) and is not a declared row editor, and one
    that turns a model option into words on screen and never reads
    ``served``. A template is one unit."""
    found: set[str] = set()
    for path, text in sources.items():
        if not path.endswith(".html"):
            text = _blank_comments(text)
        spans = [("<template>", 0, len(text))] if path.endswith(".html") else js_functions(text)
        for m in _RAW_LISTS.finditer(text):
            fn = _innermost(spans, m.start())
            name = fn[0] if fn else "<top>"
            if (path, name) not in _ROW_EDITORS:
                found.add(f"{path}::{name}: reads a provider's own model lists")
        if path.endswith(".html"):
            continue
        for m in _SHOWS_OPTION.finditer(text):
            fn = _innermost(spans, m.start())
            if fn is None:
                continue
            body = text[fn[1]:fn[2]]
            if _SINK.search(body) and not _SERVED_WORD.search(body):
                found.add(f"{path}::{fn[0]}: shows a model option and never reads served")
    return sorted(found)


# -- Python --

#: Product functions that call ``model_options`` and do not show a model
#: list, and what they do with it.
_PASSES_ON = {
    "kazma-ui/kazma_ui/providers.py::model_choice_options": "the /api/models/options route: the pages mark it",
    "kazma-core/kazma_core/spaces/own_keys.py::providers_of": "the providers a person may bring a key for",
    "kazma-core/kazma_core/spaces/person_models.py::listed_options": "reads the list for the default's rule",
    "kazma-ui/kazma_ui/settings.py::api_put_model_details":
        "a Model details save: every row the page shows, served or not, keeps the values it inherited",
}
_OPTIONS_MODULE = "kazma_core.models.options"


def _functions_calling(tree: ast.AST, wanted: Any) -> dict[str, ast.AST]:
    """``{name: innermost function}`` for each call *wanted* accepts."""
    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    found: dict[str, ast.AST] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and wanted(node.func):
            fn = parents.get(node)
            while fn is not None and not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn = parents.get(fn)
            if fn is not None:
                found[fn.name] = fn
    return found


def _reads_served(fn: ast.AST) -> bool:
    return any((isinstance(n, ast.Constant) and n.value == "served")
               or (isinstance(n, ast.Name) and n.id in ("not_served_mark", "_default_for"))
               for n in ast.walk(fn))


def option_readers_without_served(sources: dict[str, str]) -> list[str]:
    """Product functions that call :func:`kazma_core.models.options.model_options`
    and neither read ``served`` nor are declared in :data:`_PASSES_ON`."""
    found = []
    for path, text in sources.items():
        if "model_options" not in text:
            continue
        tree = ast.parse(text)
        if not any(isinstance(n, ast.ImportFrom) and n.module == _OPTIONS_MODULE
                   and any(a.name == "model_options" for a in n.names) for n in ast.walk(tree)):
            continue
        calls = _functions_calling(tree, lambda f: isinstance(f, ast.Name) and f.id == "model_options")
        for name, fn in calls.items():
            if not _reads_served(fn) and f"{path}::{name}" not in _PASSES_ON:
                found.append(f"{path}::{name}")
    return found


#: What reads a provider's own model lists, unfiltered or unmarked.
_RAW_READERS = {"get_visible_models", "get_discovered_models", "get_selected_models",
                "list_unified_options", "get_universal_models", "format_for_interface"}
#: The front ends whose model lists the gate follows: the terminal app, the
#: chat apps and the command line.
_FRONTS = ("kazma-tui/", "kazma-gateway/", "kazma-cli/")
#: How many calls deep into ``kazma_core`` a front end's function is followed.
_DEPTH = 3
#: Front-end functions (or core functions they reach) that read a row's
#: own lists and list no models to choose from, and why.
_TEXT_DECLARED: dict[str, str] = {}


def _raw_reader(func: ast.expr) -> bool:
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    if name in _RAW_READERS:
        return True
    return (name == "get_models" and isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name) and func.value.id == "UniversalModelRegistry")


def _module_path(module: str) -> str:
    return module.split(".")[0].replace("_", "-") + "/" + module.replace(".", "/") + ".py"


def _top_functions(tree: ast.AST) -> dict[str, ast.AST]:
    return {n.name: n for n in getattr(tree, "body", []) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _imported(tree: ast.AST) -> dict[str, tuple[str, str]]:
    """``{local name: (module path, name)}`` for every ``from kazma_core... import``."""
    names: dict[str, tuple[str, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("kazma_core."):
            for a in node.names:
                names[a.asname or a.name] = (_module_path(node.module), a.name)
    return names


def _reaches_raw(sources: dict[str, str], path: str, name: str, depth: int, seen: set[tuple[str, str]],
                 trees: dict[str, Any]) -> bool:
    """Whether *path*'s top-level function *name*, or a ``kazma_core``
    function it calls (*depth* deep), reads a provider's own lists."""
    if (path, name) in seen or path not in sources or path == _module_path(_OPTIONS_MODULE):
        return False
    seen.add((path, name))
    tree = trees.setdefault(path, ast.parse(sources[path]))
    fn = _top_functions(tree).get(name)
    if fn is None:
        return False
    if any(isinstance(n, ast.Call) and _raw_reader(n.func) for n in ast.walk(fn)):
        return True
    if depth == 0:
        return False
    imported, local = _imported(tree), _top_functions(tree)
    for n in ast.walk(fn):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            callee = n.func.id
            if callee in imported and _reaches_raw(sources, *imported[callee], depth - 1, seen, trees):
                return True
            if callee in local and _reaches_raw(sources, path, callee, depth - 1, seen, trees):
                return True
    return False


def text_pickers_off_the_list(sources: dict[str, str]) -> list[str]:
    """Functions the terminal app, the chat apps and the command line run --
    their own, and the ``kazma_core`` functions they call, :data:`_DEPTH`
    deep -- that read a provider's model lists themselves rather than
    ``model_options``."""
    found: set[str] = set()
    trees: dict[str, Any] = {}
    for path, text in sources.items():
        if not path.startswith(_FRONTS):
            continue
        tree = trees.setdefault(path, ast.parse(text))
        found.update(f"{path}::{name}" for name in _functions_calling(tree, _raw_reader))
        imported = _imported(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in imported:
                core, name = imported[node.func.id]
                if _reaches_raw(sources, core, name, _DEPTH - 1, set(), trees):
                    found.add(f"{core}::{name} (from {path})")
    return sorted(f for f in found if f.split(" ")[0] not in _TEXT_DECLARED)


def _browser_sources() -> dict[str, str]:
    return _read(_git_files("kazma-ui/kazma_ui/static/js/*.js", "kazma-ui/kazma_ui/static/js/**/*.js",
                            "kazma-ui/kazma_ui/templates/*.html", "kazma-ui/kazma_ui/templates/**/*.html"))


def _product_sources() -> dict[str, str]:
    paths = [p for p in _git_files("kazma-*/kazma_*/*.py", "kazma-*/kazma_*/**/*.py") if "/tests/" not in p]
    return _read(paths)


def test_every_model_picker_reads_the_served_aware_list() -> None:
    browser, product = _browser_sources(), _product_sources()
    assert browser_pickers_off_the_list(browser) == []
    assert option_readers_without_served(product) == []
    assert text_pickers_off_the_list(product) == []
    # Every declaration still names something that is there.
    for path, name in _ROW_EDITORS:
        text = browser.get(path, "")
        text = text if path.endswith(".html") else _blank_comments(text)
        spans = [("<template>", 0, len(text))] if path.endswith(".html") else js_functions(text)
        assert any(_innermost(spans, m.start()) and _innermost(spans, m.start())[0] == name
                   for m in _RAW_LISTS.finditer(text)), f"{path}::{name} no longer reads a row's lists"
    for key in _PASSES_ON:
        path, name = key.split("::")
        tree = ast.parse(product[path])
        assert name in _functions_calling(tree, lambda f: isinstance(f, ast.Name) and f.id == "model_options"), key
    # The scanner sees the pickers it is about.
    named = {(p, n) for p, t in browser.items() if p.endswith(".js") for n, _, _ in js_functions(t)}
    for picker in (("kazma-ui/kazma_ui/static/js/swarm.js", "renderSwarmModelSelect"),
                   ("kazma-ui/kazma_ui/static/js/chat.js", "populateModelSelector"),
                   ("kazma-ui/kazma_ui/static/js/settings_ops.js", "peopleModelLabel")):
        assert picker in named, picker


def _at(commit: str, path: str) -> str:
    return subprocess.run(["git", "show", f"{commit}:{path}"], cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", check=True).stdout


def test_control_the_gate_finds_planted_and_old_pickers() -> None:
    # Browser: the old Swarm page and the old settings store.
    swarm, stores = "kazma-ui/kazma_ui/static/js/swarm.js", "kazma-ui/kazma_ui/static/js/modules/stores.js"
    old = browser_pickers_off_the_list({swarm: _at("2ebde9601", swarm), stores: _at("2ebde9601", stores)})
    assert f"{swarm}::populateSwarmModelSelects: reads a provider's own model lists" in old, old
    assert f"{stores}::_loadModelOptions: reads a provider's own model lists" in old, old
    # One function that marks does not clear another in the same file that
    # does not (a whole-file check cleared both).
    path = "kazma-ui/kazma_ui/static/js/planted.js"
    two = ("function marked(o) { var label = o.model; if (o.served === false) label += ' *'; return label; }\n"
           "function bare(o) { el.innerHTML = '<option>' + o.model + '</option>'; }\n")
    assert browser_pickers_off_the_list({path: two}) == [f"{path}::bare: shows a model option and never reads served"]
    # Each new raw form.
    for form in ("fetch('/api/swarm/models')", "fetch('/api/setup/models')", "p.models.forEach(add)",
                 "row.discovered_models.map(add)"):
        planted = {path: "function pick() { " + form + "; }\n"}
        assert browser_pickers_off_the_list(planted) == [f"{path}::pick: reads a provider's own model lists"], form
    # Method shorthand and arrow functions are functions too.
    shorthand = {path: "const m = {\n    listIt(p) {\n        return p.models;\n    },\n};\n"}
    assert browser_pickers_off_the_list(shorthand) == [f"{path}::listIt: reads a provider's own model lists"]
    arrow = {path: "const listIt = (row) => { return row.models; };\n"}
    assert browser_pickers_off_the_list(arrow) == [f"{path}::listIt: reads a provider's own model lists"]

    # Python: a planted picker on model_options that never reads served,
    # and the same reading it.
    py = "kazma-tui/kazma_tui/planted.py"
    blind = ("from kazma_core.models.options import model_options\n"
             "def pick(registry):\n    return [o['ref'] for o in model_options(registry)['options']]\n")
    assert option_readers_without_served({py: blind}) == [f"{py}::pick"]
    marked = blind.replace("o['ref'] for o", "o['ref'] + ('*' if o.get('served') is False else '') for o")
    assert option_readers_without_served({py: marked}) == []

    # Text pickers: the old /model list (core, imported by the terminal
    # app); the old command-line completion; a planted terminal function;
    # and a core function two calls deep from a front end.
    core = "kazma-core/kazma_core/settings/model_registry.py"
    app = "kazma-tui/kazma_tui/app.py"
    old_list = {core: _at("2ebde9601", core), app: (ROOT / app).read_text(encoding="utf-8")}
    assert f"{core}::get_model_list_text (from {app})" in text_pickers_off_the_list(old_list)
    cli = "kazma-cli/kazma_cli/completions.py"
    assert f"{cli}::list_available_models" in text_pickers_off_the_list({cli: _at("3b2daaed2", cli)})
    raw = {py: "def listing(registry):\n    return registry.get_visible_models('vx')\n"}
    assert text_pickers_off_the_list(raw) == [f"{py}::listing"]
    deep = {
        "kazma-cli/kazma_cli/planted.py": "from kazma_core.planted_a import outer\ndef run():\n    return outer()\n",
        "kazma-core/kazma_core/planted_a.py": "from kazma_core.planted_b import inner\ndef outer():\n    return inner()\n",
        "kazma-core/kazma_core/planted_b.py": "def inner(registry=None):\n    return registry.get_discovered_models()\n",
    }
    assert text_pickers_off_the_list(deep) == [
        "kazma-core/kazma_core/planted_a.py::outer (from kazma-cli/kazma_cli/planted.py)"]


def test_a_default_named_as_the_registry_resolves_it_is_offered(monkeypatch, fresh_warnings) -> None:
    """A default stored as a bare model name, or under a merged provider's
    old name, never matched as written: People said no provider offers it
    (review of 5088c16fd)."""
    import kazma_core.model_registry as model_registry

    registry = SimpleNamespace(
        split_model_ref=lambda ref: ("vx", ref.split(":", 1)[1]) if ref.startswith("old-vx:") else ("", ref),
        find_provider_for_model=lambda model: {"name": "vx"} if model == "gemini-2.5-flash" else None,
        get_active_profile=lambda: {})
    monkeypatch.setattr(model_registry, "get_model_registry", lambda: registry)
    for stored in ("gemini-2.5-flash", "old-vx:gemini-2.5-flash"):
        shown = person_models.default_shown({"allowed": None, "default": stored, "admin": False},
                                            _listed("other:model"))
        assert shown["state"] == "served", (stored, shown)
    gone = person_models.default_shown({"allowed": None, "default": "gone:model", "admin": False},
                                       _listed("other:model"))
    assert gone["state"] == "not_offered"
