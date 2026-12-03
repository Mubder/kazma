"""Which model a turn runs on: the one answer for everything that tells a
turn, or the person in a chat, "which model am I".

Live 2026-12-02: a web chat set to ``ollama:SparkLLM/Spark-X2.6-4B`` asked
"And what model you are using?". Every reply's footer named that model, but
the ``context_info`` tool read the registry's active profile -- the
install's default, ``deepseek-flash`` on ``deepseek`` -- and the answer
named a model the turn never used. Each reader had a source of its own:
``context_info`` and the chat apps' ``/context`` and ``/config`` the active
profile, ``config_read``'s ``model`` aliases ``registry.active_model``.

:func:`running_model` answers, in order:

1. the model that answered this turn's latest call (the state's
   ``last_model``, bound by the tool worker for the tools it runs,
   :func:`kazma_core.runtime.turn_model.answered_turn_model`): the name the
   reply's footer shows;
2. the turn's pin (the web chat's picker, a chat app's ``/model``,
   :func:`~kazma_core.runtime.turn_model.current_turn_model`);
3. the chat's own model, for a command answered outside a turn
   (*chat_ref*, :func:`kazma_core.chat_model_choice.chat_model_for`);
4. otherwise the work's default (``spaces.person_models.model_for_work``:
   the person's own where Spaces is enforced, else the install's).

2 to 4 pass through ``model_for_work`` as the turn's own call does
(``runtime.live_llm.resolve_live_client``). The install's default rides
beside the answer, and :func:`running_model_lines` names it when the two
differ. ``tests/test_running_model.py`` enumerates every reader of the
install's model in the code a turn's tools, commands and notes are built
from, and runs each reporter with a chat on one model and an install on
another.

Blocking (the registry and settings): call it off the event loop.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["RunningModel", "running_client", "running_model", "running_model_lines"]


@dataclass(frozen=True)
class RunningModel:
    """The model a turn runs on, and the install's default beside it.

    ``provider`` is "" when no provider row claims the model (a provider
    that answered with its own spelling of the id): it is never guessed.
    """

    model: str
    provider: str
    default_model: str
    default_provider: str
    #: False when the install's default is not this person's to use (Spaces
    #: gives them another): the line naming it would then be untrue for them.
    default_applies: bool = True

    @property
    def ref(self) -> str:
        """``provider:model`` (the bare model when the provider is not known)."""
        from kazma_core.model_refs import format_ref

        return format_ref(self.provider, self.model)

    @property
    def is_default(self) -> bool:
        """True when the turn runs on the install's default. A provider that
        is not known on either side is judged by the model alone."""
        if not self.model or self.model != self.default_model:
            return not self.model
        if not self.provider or not self.default_provider:
            return True
        return self.provider.strip().lower() == self.default_provider.strip().lower()


def _split(registry: Any, ref: str) -> tuple[str, str]:
    """``(provider, model)`` of *ref* as the registry reads a reference."""
    split = getattr(registry, "split_model_ref", None)
    if callable(split):
        provider, model = split(ref)
        return str(provider or ""), str(model or ref)
    return "", str(ref)


def _owner(registry: Any, model: str) -> str:
    """The provider row that lists *model*, or ""."""
    find = getattr(registry, "find_provider_for_model", None)
    row = find(model) if callable(find) and model else None
    return str((row or {}).get("name") or "")


def _provider_of_answer(registry: Any, answered: str, asked: str | None,
                        default: tuple[str, str]) -> tuple[str, str]:
    """``(provider, model)`` of the model that answered: the provider the
    turn asked for when it answered as asked, else the row that lists the
    name, else the install's when it is the install's model, else ""."""
    named, model = _split(registry, answered)
    if named:
        return named, model
    if asked:
        asked_provider, asked_model = _split(registry, asked)
        if asked_provider and asked_model == model:
            return asked_provider, model
    owner = _owner(registry, model)
    if owner:
        return owner, model
    default_model, default_provider = default
    return (default_provider if model == default_model else ""), model


def running_model(*, chat_ref: str | None = None) -> RunningModel:
    """The model this turn runs on (see the module docstring for the order),
    with the install's default. *chat_ref*: the chat's own model, for a chat
    app's command answered outside a turn. Blocking: off the loop."""
    from kazma_core.model_registry import get_model_registry
    from kazma_core.runtime.turn_model import answered_turn_model, current_turn_model

    registry = get_model_registry()
    profile = registry.get_active_profile() or {}
    default = (str(profile.get("model") or ""), str(profile.get("provider") or ""))
    asked = current_turn_model() or str(chat_ref or "").strip() or None

    from kazma_core.spaces.person_models import model_for_work

    # None: a chat with no model of its own runs on the install's default.
    applies = model_for_work(None) is None
    answered = answered_turn_model()
    if answered:
        provider, model = _provider_of_answer(registry, answered, asked, default)
        return RunningModel(model, provider, default[0], default[1], applies)

    chosen = model_for_work(asked)
    if not chosen:
        return RunningModel(default[0], default[1], default[0], default[1], applies)
    provider, model = _split(registry, chosen)
    if not provider:
        provider = _owner(registry, model) or (default[1] if model == default[0] else "")
    return RunningModel(model, provider, default[0], default[1], applies)


def running_client() -> Any:
    """The registry's client for a tool's own model call, with the key the
    registry resolves (the vault, never the active profile's masked ``***``).

    The chat's own decision, asked, never a second one
    (``live_llm.turn_registry_client``): the turn's pin first, then the
    model that answered the turn's latest call (bound by the tool worker,
    as the supervisor's ``last_model``; a swarm worker's own), all through
    ``model_for_work`` -- so a member allowed ``openai:gpt-4o`` whose
    provider answers ``gpt-4o-2024-08-06`` gets the model they may use, as
    their chat does. Raises when the registry gives no client (the caller
    says the failure). Blocking (the registry, settings and the vault):
    call it off the loop."""
    from kazma_core.runtime.live_llm import turn_registry_client
    from kazma_core.runtime.turn_model import answered_turn_model

    client, _pinned, _model = turn_registry_client(state={"last_model": answered_turn_model()})
    if client is None:
        raise RuntimeError("no model client for this turn")
    return client


#: The catalog's words for an install without the web UI's package (a test
#: holds them equal to ``common.ui.model_*``). Arabic escaped: kept ASCII,
#: like ``kazma_core.models.options``.
_FALLBACK: dict[str, dict[str, str]] = {
    "common.ui.model_running_line": {
        "en": "Model: {model}  Provider: {provider}",
        "ar": "\u0627\u0644\u0646\u0645\u0648\u0630\u062c: {model}  "
              "\u0627\u0644\u0645\u0632\u0648\u0651\u062f: {provider}",
    },
    "common.ui.model_install_default_line": {
        "en": "Install default: {model}  Provider: {provider} (a chat with no model of its own uses it)",
        "ar": "\u0627\u0644\u0646\u0645\u0648\u0630\u062c \u0627\u0644\u0627\u0641\u062a\u0631\u0627\u0636\u064a "
              "\u0644\u0644\u062a\u062b\u0628\u064a\u062a: {model}  "
              "\u0627\u0644\u0645\u0632\u0648\u0651\u062f: {provider} "
              "(\u062a\u0633\u062a\u062e\u062f\u0645\u0647 \u0643\u0644 \u0645\u062d\u0627\u062f\u062b\u0629 "
              "\u0644\u064a\u0633 \u0644\u0647\u0627 \u0646\u0645\u0648\u0630\u062c \u062e\u0627\u0635)",
    },
    "common.ui.model_provider_unknown": {
        "en": "unknown",
        "ar": "\u063a\u064a\u0631 \u0645\u0639\u0631\u0648\u0641",
    },
}


def _words(key: str, lang: str | None, **values: str) -> str:
    """*key* in *lang* (the interface's language when None): the UI
    catalog, else :data:`_FALLBACK`."""
    try:
        from kazma_ui.i18n import current_language, t
    except ImportError:  # the web UI's package is not installed
        entry = _FALLBACK[key]
        return entry.get(str(lang or "en"), entry["en"]).format(**values)
    return t(key, lang or current_language(), **values)


def running_model_lines(running: RunningModel, lang: str | None = "en") -> list[str]:
    """The model the turn runs on, and the install's default when it is
    another and a chat with no model of its own would run on it for this
    person (:attr:`RunningModel.default_applies`), in *lang*:
    ``["Model: X  Provider: P", "Install default: ..."]``. English by
    default, as the reports these lines sit in are."""
    unknown = _words("common.ui.model_provider_unknown", lang)
    lines = [_words("common.ui.model_running_line", lang,
                    model=running.model or unknown, provider=running.provider or unknown)]
    if not running.is_default and running.default_model and running.default_applies:
        lines.append(_words("common.ui.model_install_default_line", lang,
                            model=running.default_model, provider=running.default_provider or unknown))
    return lines
