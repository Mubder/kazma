"""A chat app's approval words, in the language of the person they answer.

Every word ``agent_handler/hitl.py`` sends a chat app -- the card, its
buttons, and what a press or a typed ``/hitl`` is told -- and every word the
adapters' approval builders and press answers show, comes from the
catalog (``kazma_ui/i18n/catalog/chat_app_approvals.py``, ``gateway.hitl.*``,
and the web card's own keys where it has the words already). They were
English for everyone (the delete-chat review, 2026-11-28: an Arabic card's
late tap was answered "This approval's chat went away").

The language is the card's (``card_lang``: the language of the message it
answers, ``safety.card_notes.card_language``). A card with none -- a photo,
a mix -- is answered in both, Arabic first, each language its own line, so
each line takes its own direction wherever it is shown (UI 1, "text follows
its own language"). A button holds one language: with none, the install's.
A press by someone other than the card's asker is answered in the presser's
own language (``agent_handler.hitl._presser_language``). An adapter's own
answer to a press (Telegram's pop-up, a refusal before the handler) is in
the install's language (:func:`install_word`): the adapter does not know who
the presser is.

A module of its own, beside the adapters and the handler: both read it, and
importing ``agent_handler`` from an adapter would load the whole handler.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

__all__ = [
    "BOTH",
    "LANGS",
    "button_labels",
    "button_words",
    "count",
    "install_word",
    "lang_of",
    "repeat_options",
    "say",
    "say_key",
    "word",
]

#: The languages a chat app's words are written in.
LANGS: tuple[str, ...] = ("ar", "en")
#: No language known: both, in this order, each its own line.
BOTH = ""

#: A value worded per language (``lambda lang: ...``) or the same in each.
Value = Any


def lang_of(card: Any) -> str:
    """``"ar"``, ``"en"``, or :data:`BOTH` for *card* (a card payload, a
    gate row's payload, or anything else). No I/O."""
    lang = str(card.get("card_lang") or "") if isinstance(card, dict) else ""
    return lang if lang in LANGS else BOTH


def _value(value: Value, lang: str) -> Any:
    return value(lang) if callable(value) else value


def word(key: str, lang: str, **values: Value) -> str:
    """The catalog's *key* in one language (*lang*), its values worded in it."""
    from kazma_ui.i18n import t

    return t(key, lang if lang in LANGS else "en", **{k: _value(v, lang) for k, v in values.items()})


def count(key: str, n: int) -> Callable[[str], str]:
    """*n* with its noun in each language (``<key>.<plural category>``),
    shown with thousands separators (``{shown}``; Latin digits in Arabic)."""
    from kazma_ui.i18n import t_plural

    return lambda lang: t_plural(key, n, lang if lang in LANGS else "en", shown=f"{n:,}")


def say(lang: str, render: Callable[[str], str]) -> str:
    """*render* in *lang*; with :data:`BOTH`, in each language, Arabic first,
    each its own line."""
    if lang in LANGS:
        return render(lang)
    return "\n".join(render(each) for each in LANGS)


def say_key(key: str, lang: str, **values: Value) -> str:
    """The catalog's *key* said in *lang* (:func:`say`)."""
    return say(lang, lambda each: word(key, each, **values))


def install_word(key: str, **values: Value) -> str:
    """The catalog's *key* in the install's language: words said where the
    person's language is not known (an adapter's own answer to a press, a
    builder given no labels)."""
    return word(key, _button_lang(BOTH), **values)


def _button_lang(lang: str) -> str:
    """The language of a card's buttons: the card's, else the install's."""
    if lang in LANGS:
        return lang
    from kazma_ui.i18n import install_language

    chosen = install_language()
    return chosen if chosen in LANGS else "en"


def button_labels(lang: str, public_tool: str = "") -> dict[str, str]:
    """The labels a card's buttons take (``adapters.markup.approval_markup``):
    Approve (or the public action's own, ``chat.hitl_public_<tool>_btn``),
    Deny, Approve for task, the question a list of buttons asks, a list's
    button, Slack's heading and its note on details cut. *lang* ``BOTH``
    (or a builder given none): the install's."""
    one = _button_lang(lang)
    approve = (word(f"chat.hitl_public_{public_tool}_btn", one) if public_tool
               else word("gateway.hitl.btn_approve", one))
    return {
        "approve_label": approve,
        "deny_label": word("gateway.hitl.btn_deny", one),
        "task_label": word("gateway.hitl.btn_task", one),
        "prompt_label": word("gateway.hitl.buttons_prompt", one),
        "options_label": word("gateway.hitl.options", one),
        "choose_label": word("gateway.hitl.choose_option", one),
        "heading_label": word("gateway.hitl.slack_heading", one),
        "details_cut_label": word("gateway.hitl.details_cut", one),
    }

#: A repeat card's answers and the words of their buttons (``chat.hitl_effect_*``,
#: the chat page's): "again" reads "Send it again" about an unknown outcome
#: and "Do this one too" about one done.
_REPEAT_WORDS = {"went_out": "chat.hitl_effect_went_out", "skip": "chat.hitl_effect_skip",
                 "no": "chat.hitl_effect_no"}


def repeat_options(lang: str, effect: dict[str, Any]) -> list[dict[str, str]]:
    """The option buttons of a repeat card (``effect_card``), in the card's
    language (the install's for a card with none)."""
    one = _button_lang(lang)
    again = "chat.hitl_effect_again" if effect.get("kind") == "unknown" else "chat.hitl_effect_too"
    out = []
    for answer in effect.get("answers") or ():
        key = again if answer == "again" else _REPEAT_WORDS.get(str(answer))
        if key:
            out.append({"id": str(answer), "label": word(key, one)})
    return out


def button_words(labels: dict[str, Any]) -> dict[str, str]:
    """*labels* as an adapter's builder reads them: each one given as it is,
    each one not given in the install's language (:func:`button_labels`).
    The builders' own English defaults were the words a card with no labels
    showed (the review of 699e2edc6, M2)."""
    out = button_labels(BOTH)
    out.update({key: str(value) for key, value in labels.items() if key in out and value})
    return out
