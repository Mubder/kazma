"""Choosing Kazma's memory model at install: Standard or Light.

The owner (2026-12-01): setup lets people "choose the one we are using right
now, or a smaller one in case their PC can't handle this one". The two are
``kazma_core.memory.embedding_profiles``' profiles; this module asks for one
and keeps it as the ordinary ``embedding.*`` setting (``keep_profile``, the
Embedder page's own write).

* A model chosen before is kept and never asked about again: one saved in
  Settings or by an earlier setup, one the ``KAZMA_EMBED_*`` variables or
  kazma.yaml choose (a remote embedder among them), or memories already
  embedded. ``--memory-model`` does not replace it; the
  install says where it is changed (Settings -> Memory -> Model size, which
  says what the switch redoes).
* ``--memory-model standard|light`` is kept as it is.
* Otherwise the install says the paragraph (what each costs and loses, the
  suggestion for this machine and why, where to change it), in English and
  Arabic, and asks once; Enter takes the suggestion. An install that asks
  nothing (``-y``, no terminal) says the same paragraph and keeps Standard:
  only the flag chooses Light without a person.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kazma_core.memory.embedding_profiles import ChosenBefore

__all__ = ["MemoryModelChoice", "choose_for_install", "keep", "say_no_download"]

#: What a person may type for each profile (Enter takes the suggestion).
_ANSWERS = {
    "standard": ("s", "standard", "1", "قياسي", "القياسي"),
    "light": ("l", "light", "2", "خفيف", "الخفيف"),
}


@dataclass(frozen=True)
class MemoryModelChoice:
    """The memory model this install run uses, and whether to keep it now."""

    #: ``"standard"``, ``"light"``, or ``""`` for a model of the operator's own.
    profile: str
    #: The model the meaning-search part downloads (``""``: none to download).
    model: str
    needs_writing: bool
    #: The settings could not tell whether a model was chosen: nothing is
    #: kept, and the install downloads no model (kazma.yaml's would stand in).
    unread: bool = False

    @property
    def plan_model(self) -> str | None:
        """The model the install's plan downloads: :attr:`model` (``""``: the
        one the settings name), or None when the settings could not be read
        and no model is downloaded."""
        return None if self.unread else self.model


def _profiles() -> ModuleType:
    from kazma_core.memory import embedding_profiles

    return embedding_profiles


def _say_paragraph(profiles: ModuleType, suggestion: dict, say: Callable[..., None]) -> None:
    say(profiles.explanation("en", suggestion), "brand")
    say(profiles.explanation("ar", suggestion), "brand")


def choose_for_install(requested: str | None, *, interactive: bool, ask: Callable[[str], str],
                       say: Callable[..., None], profiles: ModuleType | None = None) -> MemoryModelChoice:
    """The memory model for this install run. Reads the settings and the
    memory database (blocking); never writes (:func:`keep` does, after the
    go-ahead)."""
    profiles = profiles or _profiles()
    wanted = str(requested or "").strip().lower()
    if wanted:
        profiles.get_profile(wanted)  # ValueError for another name (argparse refuses it first)
    try:
        before: ChosenBefore | None = profiles.chosen_before()
    except (OSError, RuntimeError) as exc:  # the settings store may be away
        say(f"Kazma's memory model could not be read ({type(exc).__name__}); setup leaves it as it is.", "warn")
        say(f"تعذّرت قراءة نموذج ذاكرة كاظمه ({type(exc).__name__})، فيتركه الإعداد كما هو.", "warn")
        return MemoryModelChoice("", "", False, unread=True)
    if before is not None:
        if wanted and wanted != before.profile:
            # A remote embedder has no profile and no local model: it is
            # named by the model it runs (the 947b806b0 review: "stays  ").
            named = before.running or before.model
            en = profiles.NAMES[before.profile]["en"] if before.profile else named
            ar = profiles.NAMES[before.profile]["ar"] if before.profile else named
            why = _WHY.get(before.why, _WHY["setting"])
            say(f"Kazma's memory model stays {en} ({why['en']}); --memory-model {wanted} was not "
                f"applied. To change it: {profiles.CHANGE_LATER['en']}, which says what the switch redoes.",
                "warn")
            say(f"يبقى نموذج ذاكرة كاظمه {ar} ({why['ar']})، ولم يُطبَّق --memory-model {wanted}. "
                f"لتغييره: {profiles.CHANGE_LATER['ar']}، وهناك يُقال ما يعيده التبديل.", "warn")
        return MemoryModelChoice(before.profile, before.model, False)
    if wanted:
        profile = profiles.get_profile(wanted)
        return MemoryModelChoice(profile.name, profile.model, True)
    suggestion = profiles.suggest_profile()
    _say_paragraph(profiles, suggestion, say)
    standard = profiles.get_profile("standard")
    if not interactive:
        # Nobody to ask: Standard, the model every install has had. Only the
        # flag picks Light without a person (the owner, 2026-12-02).
        say(f"Kazma's memory model: {profiles.NAMES['standard']['en']}. For Light, run setup with "
            f"--memory-model light, or change it later in {profiles.CHANGE_LATER['en']}.")
        return MemoryModelChoice(standard.name, standard.model, True)
    suggested = profiles.get_profile(suggestion["profile"])
    label = profiles.NAMES[suggested.name]
    while True:
        # The question in English only: a console's prompt may not show Arabic
        # (the paragraph above, printed, does), as the port's and the folder's.
        answer = ask(f"Memory model, Standard or Light [{label['en'].split(' (', 1)[0]}]: ").strip().lower()
        if not answer:
            return MemoryModelChoice(suggested.name, suggested.model, True)
        for name, words in _ANSWERS.items():
            if answer in words:
                profile = profiles.get_profile(name)
                return MemoryModelChoice(profile.name, profile.model, True)
        say(f"  Type Standard or Light, or press Enter for {label['en']}. / "
            f"اكتب قياسي أو خفيف، أو اضغط Enter لـ{label['ar']}.", "warn")


def say_no_download(choice: MemoryModelChoice, todo: list, say: Callable[..., None]) -> None:
    """Say, in both languages, that the meaning-search part downloads no
    model this run because the settings could not tell which one was chosen
    (kazma.yaml's bge-m3 would have stood in for a Light install's model)."""
    if not choice.unread or not any(getattr(part, "id", "") == "meaning_search" for part in todo):
        return
    say("The memory model is not downloaded: the settings could not tell which one this install "
        "chose. Run setup again when they can be read.", "warn")
    say("لم يُنزَّل نموذج الذاكرة: تعذّر أن تُعرف من الإعدادات أيّ نموذج اختاره هذا التثبيت. "
        "شغّل الإعداد مرة أخرى حين يمكن قراءتها.", "warn")


#: Why a model chosen before is kept (``ChosenBefore.why``), in both languages.
_WHY = {
    "setting": {"en": "chosen before", "ar": "اختير من قبل"},
    "variable": {"en": "set by Kazma's KAZMA_EMBED_* environment variables",
                 "ar": "تحدّده متغيرات البيئة KAZMA_EMBED_*"},
    "file": {"en": "named in kazma.yaml", "ar": "مذكور في kazma.yaml"},
    "memories": {"en": "the memories kept so far were made with it",
                 "ar": "صُنعت به الذكريات المحفوظة حتى الآن"},
}


def keep(choice: MemoryModelChoice, say: Callable[..., None], profiles: ModuleType | None = None) -> bool:
    """Keep the chosen memory model (the ``embedding.*`` setting). True when
    kept; one that cannot be kept is said, never fatal to the install."""
    if not choice.needs_writing or not choice.profile:
        return False
    profiles = profiles or _profiles()
    try:
        profile = profiles.keep_profile(choice.profile)
    except (OSError, RuntimeError, ValueError) as exc:
        say(f"Kazma's memory model was not kept ({type(exc).__name__}): choose it later in "
            f"{profiles.CHANGE_LATER['en']}.", "warn")
        return False
    say(f"Kazma's memory model: {profiles.NAMES[profile.name]['en']}, {profile.label} ({profile.model})")
    return True
