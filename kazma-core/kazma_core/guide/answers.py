"""The Kazma Guide's replies: reviewed text, typed values, in the question's language.

Every sentence comes from the interface catalog's ``guide`` slice
(``kazma_ui/i18n/catalog/guide.py``), in English or Arabic -- never from a
model and never from the person's question. A text names a page or button
as ``{label:<catalog key>}`` (one wording for it everywhere) and a typed
value as ``{slot}``: a port, a model, a count, a part's name, filled only
from a check's typed fields, or in an answer from the code that owns the
value (:func:`_answer_slots`). In Arabic a value is isolated by its own
direction (U+2068 ... U+2069), so a model name or a port reads left to
right inside a right-to-left sentence.

What a reply holds is data for the Help panel and the chat apps to lay out:
its lines, the choices or the menu, each check's result line, and the
actions the reader may take. Anyone but the admin reads every topic's
answer, never a check's result (``checks.run_checks``) or an install action
(``Action.admin``), and for an install topic a line saying who can act
(``Topic.audience``).

The answer's language: the question's (``language_lock.detect_user_language``),
else the page's.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from kazma_core.guide.checks import Bilingual, CheckResult, Word
from kazma_core.guide.topics import AREAS, NAME_KEY, TOPICS, VAGUE, Topic, topic

__all__ = ["Reply", "answer_language", "guard_reply", "menu_reply", "offered_choices", "render", "result_text",
           "topic_reply"]

logger = logging.getLogger(__name__)

_FIELD = re.compile(r"\{([a-z_]+)(?::([a-z0-9_.]+))?\}")
_ISOLATE = "\u2068{}\u2069"
_JOINERS = {"en": ", ", "ar": "، "}


@dataclass(frozen=True)
class Reply:
    """One reply. ``kind``: ``answer`` (``topic``), ``choose`` (``choices``),
    ``menu`` (``menu``; ``reason`` says why) or ``guard`` (a refused
    question; ``reason``: ``secret``, ``empty``, ``too_long``). ``extra``:
    ``first``, the topics a menu opens with (a vague complaint: "Is
    anything broken?"). ``lines``:
    the reviewed text, in order. ``results``: each check's line
    (``{"check", "code", "status", "text", "detail"}``; ``detail`` is outside
    words, to be shown as such). ``actions``: ``{"kind", "target",
    "label"}``, the label already in ``language``."""

    kind: str
    language: str
    lines: tuple[str, ...] = ()
    topic: str = ""
    title: str = ""
    choices: tuple[Mapping[str, str], ...] = ()
    menu: tuple[Mapping[str, Any], ...] = ()
    results: tuple[Mapping[str, str], ...] = ()
    actions: tuple[Mapping[str, str], ...] = ()
    reason: str = ""
    extra: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "language": self.language, "lines": list(self.lines), "topic": self.topic,
                "title": self.title, "choices": [dict(c) for c in self.choices],
                "menu": [dict(m) for m in self.menu], "results": [dict(r) for r in self.results],
                "actions": [dict(a) for a in self.actions], "reason": self.reason,
                "first": list(self.extra.get("first") or ())}


def answer_language(question: str, page_language: str = "en") -> str:
    """``ar`` or ``en``: the question's language, else the page's (a mixed
    question with as much Latin as Arabic, a number, nothing)."""
    from kazma_core.language_lock import detect_user_language

    found = detect_user_language(question or "")
    if found in ("ar", "en"):
        return found
    return "ar" if page_language == "ar" else "en"


def _catalog(key: str, lang: str) -> str:
    from kazma_ui.i18n import t

    return t(key, lang)


def _value(value: Any, lang: str) -> str:
    if isinstance(value, Word):
        return _catalog(value.key, lang)
    if isinstance(value, Bilingual):
        return value.ar if lang == "ar" else value.en
    if isinstance(value, (list, tuple)):
        return _JOINERS[lang].join(_value(v, lang) for v in value)
    text = str(value)
    return _ISOLATE.format(text) if lang == "ar" and text else text


def render(key: str, lang: str, slots: Mapping[str, Any] | None = None) -> str:
    """Catalog text *key* in *lang*, its labels in the same language and its
    slots filled from *slots* (a slot with no value stays as written, said
    in the log: a catalog and its check disagree)."""
    slots = slots or {}
    lang = "ar" if lang == "ar" else "en"

    def fill(match: re.Match[str]) -> str:
        name, label = match.group(1), match.group(2)
        if name == "label" and label:
            return _catalog(label, lang)
        if name in slots:
            return _value(slots[name], lang)
        logger.warning("[guide] %s names the value %s, which its check did not give", key, name)
        return match.group(0)

    return _FIELD.sub(fill, _catalog(key, lang))


def result_text(tp: Topic, result: CheckResult, lang: str) -> str:
    """The line for *result* under *tp*: the topic's own wording of its
    code, else the wording every topic shares."""
    from kazma_ui.i18n import TRANSLATIONS

    key = tp.result_key(result.code)
    if key not in TRANSLATIONS:
        key = f"guide.result.{result.code}"
    return render(key, lang, result.slots)


def _actions(tp: Topic, lang: str, *, admin: bool) -> tuple[dict[str, str], ...]:
    return tuple({"kind": a.kind, "target": a.target, "label": _catalog(a.label, lang) if a.label else ""}
                 for a in tp.actions if admin or not a.admin)


def _answer_slots() -> dict[str, Any]:
    """The typed values a topic's reviewed answer may name, from the code
    that owns them: Kazma's default port (``kazma_core.server_port``), never
    a number written into the catalog (``tests/test_server_port.py``)."""
    from kazma_core.server_port import DEFAULT_PORT

    return {"port": DEFAULT_PORT}


def topic_reply(topic_id: str, lang: str, *, admin: bool, results: Iterable[CheckResult] = ()) -> Reply:
    """A topic's reply: its reviewed answer, each check result's line, the
    actions the reader may take, and, for a member reading an install
    topic, who can act."""
    tp = topic(topic_id)
    lines = [render(tp.answer, lang, _answer_slots())]
    shown = []
    for result in results:
        shown.append({"check": result.check, "code": result.code, "status": result.status,
                      "text": result_text(tp, result, lang), "detail": result.detail})
    if tp.audience == "admin" and not admin:
        lines.append(render("guide.member_note", lang))
    return Reply("answer", lang, tuple(lines), topic=tp.id, title=render(tp.title, lang),
                 results=tuple(shown), actions=_actions(tp, lang, admin=admin))


def _menu_items(lang: str) -> tuple[dict[str, Any], ...]:
    """The menu: each area with its topics' ids and titles, in order."""
    out = []
    for area in AREAS:
        listed = [{"id": t.id, "title": render(t.title, lang), "summary": render(t.summary, lang)}
                  for t in TOPICS if t.area == area and t.in_menu]
        out.append({"area": area, "title": render(f"guide.area.{area}", lang), "topics": listed})
    return tuple(out)


def menu_reply(lang: str, reason: str = "") -> Reply:
    """The menu, opening with why typed questions are not understood now
    (``guide.reason.<reason>``), or with "Is anything broken?" for a vague
    complaint, or with "not sure" when the router was not."""
    opening = {"vague": "guide.opening.vague", "not_sure": "guide.opening.not_sure"}.get(
        reason, f"guide.reason.{reason}" if reason else "guide.opening.menu")
    lines = (render(opening, lang),)
    first = ("problems.whats_wrong",) if reason == "vague" else ()
    return Reply("menu", lang, lines, menu=_menu_items(lang), reason=reason, title=render(NAME_KEY, lang),
                 extra={"first": first})


#: A topic the menu does not list, offered as a choice by the one that
#: stands for it: the vague complaint as "Is anything broken?".
_OFFERED_AS = {VAGUE: "problems.whats_wrong"}


def offered_choices(choices: Iterable[str]) -> tuple[str, ...]:
    """The router's choices as the reader is offered them: each a topic of
    the menu (a chat app opens one by its menu number), best first, each
    once. A choice the chat listed with no number was the vague complaint
    (the Guide review, L4). Pure; the routing itself is unchanged."""
    out: list[str] = []
    for choice in choices:
        shown = _OFFERED_AS.get(choice, choice)
        if shown not in out:
            out.append(shown)
    return tuple(out)


def choices_reply(choices: Iterable[str], lang: str) -> Reply:
    """The topics to pick from, best first; picking one is the reader's
    act. Each is a topic of the menu (:func:`offered_choices`): two or
    three, or one when the router's two were a topic and what stands for
    it (opening "Did you mean this topic?")."""
    listed = tuple({"id": c, "title": render(topic(c).title, lang)} for c in offered_choices(choices))
    opening = "guide.opening.choose_one" if len(listed) == 1 else "guide.opening.choose"
    return Reply("choose", lang, (render(opening, lang),), choices=listed, title=render(NAME_KEY, lang))


def guard_reply(reason: str, lang: str, *, admin: bool) -> Reply:
    """The reviewed line for a refused question: a key or token (never
    echoed; an admin is shown the masked form keys belong in), nothing, or
    too long."""
    actions = _actions(topic("safety.reveal_secret"), lang, admin=admin) if reason == "secret" else ()
    return Reply("guard", lang, (render(f"guide.guard.{reason}", lang),), reason=reason,
                 title=render(NAME_KEY, lang), actions=actions)
