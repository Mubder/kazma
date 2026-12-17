"""The models a person can choose, for every picker (providers stage 3).

The web chat's picker, the sidebar's, the chat apps' ``/model`` menu and the
terminal app each built their own list from the provider rows: bare names
(the same name under two providers could not be told apart), a keyless rule
of their own, five models per provider on Discord and Slack, duplicates
merged in the terminal app. They read this one list now: every model a
working chat provider offers, named ``provider:model``
(:mod:`kazma_core.model_refs`), with what is known about it
(:mod:`kazma_core.model_details`), and which one is the default.
"""

from __future__ import annotations

from typing import Any

__all__ = ["FAILING_HEALTH", "failing_mark", "model_options", "not_offered_mark", "not_served_mark"]

#: A provider's last check that failed (``ModelRegistry.set_provider_health``):
#: its models are listed as unavailable, with why. Live, 6 Dec 2026: Qwen's
#: provider read "Chat failing" and its two models were offered as usual.
FAILING_HEALTH = frozenset({"chat_failing", "down"})


def _offered(registry: Any, row: dict[str, Any]) -> list[str]:
    """A provider's chat models: those the owner picked, else every model it
    lists or found, each one its location serves
    (:func:`kazma_core.providers.row_serves`: a Google Agent Platform row in
    one region offers no 3.x model, and none offers a retired one)."""
    from kazma_core.models.modality import chat_models
    from kazma_core.providers import row_serves

    name = str(row.get("name") or "")
    visible = registry.get_visible_models(name) or []
    if visible:
        return chat_models(visible)
    found = registry.get_discovered_models(name) or []
    return chat_models([m for m in [*(row.get("models") or []), *found] if row_serves(row, str(m))])


def _active_not_served(registry: Any, row: dict[str, Any], offered: list[str]) -> str:
    """The active model when it is *row*'s, is not in *offered*, and the
    row's location does not serve it; else "".

    Chat still sends it (the default is what the owner chose), so the
    picker lists it, marked, rather than showing an empty choice: a Google
    Agent Platform row moved to ``us-central1`` with ``gemini-3.8-flash``
    active left every picker blank (review of 4aaef44d1)."""
    from kazma_core.providers import row_serves

    name = str(row.get("name") or "")
    owned = getattr(registry, "_active_model_if_owned_by", None)
    active = str(owned(name) if callable(owned) else "").strip()
    if not active or active in offered or row_serves(row, active):
        return ""
    return active


def model_options(registry: Any, *, details: bool = True) -> dict[str, Any]:
    """``{"default": ref, "options": [...]}``. Each option: ``ref``,
    ``provider``, ``provider_label``, ``model``, ``local``, ``served``,
    ``efforts`` (the thinking levels a chat can choose on it), and
    (with *details*) ``context_window``, ``vision``, ``tools``, ``priced``.
    Only providers that can answer a chat are offered: switched on, not a
    speech service, with what their sign-in needs.

    ``failing`` is the provider's last check when it failed
    (:data:`FAILING_HEALTH`: ``"chat_failing"``, ``"down"``), else "": the
    pickers show those models as unavailable, with why, and keep the
    default selectable.

    ``served`` is False for one option only: the active model of a row
    whose location does not serve it (:func:`_active_not_served`), listed
    so the picker shows the default, and marked by every page that words
    it ("not served at this location"). Blocking (settings and the vault):
    off the event loop."""
    from kazma_core.agent.chat_reasoning import chat_levels
    from kazma_core.model_details import catalog_preset, details_for
    from kazma_core.model_refs import format_ref
    from kazma_core.models.modality import row_is_speech
    from kazma_core.provider_check import credentials_problem
    from kazma_core.providers import is_local_preset
    from kazma_core.runtime.live_llm import url_is_local

    options: list[dict[str, Any]] = []
    for row in registry.list_providers() or []:
        name = str(row.get("name") or "")
        if not name or not row.get("enabled", True):
            continue
        if row_is_speech(row, registry.get_discovered_models(name) or []):
            continue
        if credentials_problem(registry, row) is not None:
            continue
        preset = str(row.get("preset") or "").strip().lower()
        local = is_local_preset(preset or name) or url_is_local(str(row.get("base_url") or ""))
        offered = _offered(registry, row)
        unserved = _active_not_served(registry, row, offered)
        health = str(row.get("health") or "").strip().lower()
        failing = health if health in FAILING_HEALTH else ""
        for model in [*offered, *([unserved] if unserved else [])]:
            option: dict[str, Any] = {
                "ref": format_ref(name, model), "provider": name,
                "provider_label": str(row.get("display_name") or name), "model": model, "local": local,
                "served": model != unserved,
                "failing": failing,
                # The thinking levels a chat can choose on it (UI note 3).
                "efforts": chat_levels(str(row.get("base_url") or "")),
            }
            if details:
                known = details_for(name, model, preset=catalog_preset(row),
                                    store=getattr(registry, "_config_store", None))
                option.update({
                    "context_window": known.context_window, "vision": known.vision, "tools": known.tools,
                    "priced": local or known.input_per_1m is not None,
                })
            options.append(option)
    profile = registry.get_active_profile() or {}
    default = format_ref(str(profile.get("provider") or ""), str(profile.get("model") or ""))
    return {"default": default, "options": options}


#: The catalog's words for an unserved option, for an install without the
#: web UI's package (``common.ui.model_not_served_here``; a test holds them
#: equal). Arabic escaped: kept ASCII like the terminal app's sources.
_NOT_SERVED_FALLBACK = {
    "en": "not served at this provider's location",
    "ar": "\u0644\u0627 \u064a\u064f\u0642\u062f\u064e\u0651\u0645 \u0641\u064a "
          "\u0645\u0648\u0642\u0639 \u0647\u0630\u0627 \u0627\u0644\u0645\u0632\u0648\u0651\u062f",
}


def not_served_mark(lang: str | None = None) -> str:
    """The words every picker puts by an option whose ``served`` is False,
    in *lang* (the interface's language when None): the UI catalog's
    ``common.ui.model_not_served_here``, the one copy the web pickers read
    too (:data:`_NOT_SERVED_FALLBACK` without the web UI's package). The
    terminal app and the chat apps' ``/model`` menu listed that model
    unmarked (review of 73cb2effa)."""
    try:
        from kazma_ui.i18n import current_language, t
    except ImportError:  # the web UI's package is not installed
        return _NOT_SERVED_FALLBACK.get(str(lang or "en"), _NOT_SERVED_FALLBACK["en"])
    return t("common.ui.model_not_served_here", lang or current_language())


#: ``common.ui.model_not_offered`` for an install without the web UI's
#: package (a test holds them equal).
_NOT_OFFERED_FALLBACK = {
    "en": "offered by no working provider: calls on it fail",
    "ar": "\u0644\u0627 \u064a\u0642\u062f\u0651\u0645\u0647 \u0623\u064a \u0645\u0632\u0648\u0651\u062f \u0639\u0627\u0645\u0644: \u062a\u0641\u0634\u0644 \u0627\u0644\u0637\u0644\u0628\u0627\u062a \u0639\u0644\u064a\u0647",
}


def not_offered_mark(lang: str | None = None) -> str:
    """The words by a model no working provider offers (a default on a
    removed provider, a row with no key), in *lang*: the UI catalog's
    ``common.ui.model_not_offered`` (:data:`_NOT_OFFERED_FALLBACK` without
    the web UI's package). The chat apps' /model head line named such a
    default unmarked while People said calls on it fail (review of
    5088c16fd)."""
    try:
        from kazma_ui.i18n import current_language, t
    except ImportError:  # the web UI's package is not installed
        return _NOT_OFFERED_FALLBACK.get(str(lang or "en"), _NOT_OFFERED_FALLBACK["en"])
    return t("common.ui.model_not_offered", lang or current_language())


#: ``common.ui.model_provider_<failing>`` for an install without the web
#: UI's package (a test holds them equal). Arabic escaped, as above.
_FAILING_FALLBACK = {
    "chat_failing": {
        "en": "unavailable: its provider's last check failed to chat",
        "ar": "\u063a\u064a\u0631 \u0645\u062a\u0627\u062d: \u0622\u062e\u0631 \u0641\u062d\u0635 \u0644\u0644\u0645\u0632\u0648\u0651\u062f "
              "\u0641\u0634\u0644 \u0641\u064a \u0627\u0644\u0645\u062d\u0627\u062f\u062b\u0629",
    },
    "down": {
        "en": "unavailable: its provider could not be reached at the last check",
        "ar": "\u063a\u064a\u0631 \u0645\u062a\u0627\u062d: \u062a\u0639\u0630\u0651\u0631 \u0627\u0644\u0648\u0635\u0648\u0644 \u0625\u0644\u0649 "
              "\u0627\u0644\u0645\u0632\u0648\u0651\u062f \u0641\u064a \u0622\u062e\u0631 \u0641\u062d\u0635",
    },
}


def failing_mark(failing: str, lang: str | None = None) -> str:
    """The words every picker puts by an option whose provider's last check
    failed (its ``failing``: ``"chat_failing"``, ``"down"``), in *lang*:
    the UI catalog's ``common.ui.model_provider_<failing>``. "" when it did
    not fail."""
    if failing not in FAILING_HEALTH:
        return ""
    try:
        from kazma_ui.i18n import current_language, t
    except ImportError:  # the web UI's package is not installed
        words = _FAILING_FALLBACK[failing]
        return words.get(str(lang or "en"), words["en"])
    return t(f"common.ui.model_provider_{failing}", lang or current_language())
