"""Arabic verbs of saying and thinking, built from their roots.

``own_words`` keeps out what someone else said or thinks of the user ("Ali
thinks I live in Lyon", "Dana told me I live in Oslo"). Its Arabic lists
named a few written forms each: "علي يحسب إني أسكن في ليون"
(Ali reckons I live in Lyon), "أهلي يظنون أني ..." (my family think),
"دانة خبرتني / أخبرتني / قالتلي إني ..." (Dana told me) and "الموقع يذكر أني
..." (the site says) were each read as the user's own statement until
2026-12, where every English twin was refused.

Each verb here is declared once, by its forms that carry no person of the
user's own, and the written forms are built from them: past (he, she,
they), present (he, she or "you", they), "told me" with the object written
on, and the active participle (فاعل) with its feminine and plural. Every
form is written folded (``documents.arabic.fold_for_search``).

A form that is also the user's own, or another word, is never built:
"قلت" and "كتبت لك" (I said, I wrote), "اعتقد" (I think), "أخبرك" (I tell
you), bare "حسب" (according to), "تذكر" (remember!), bare "خبر" (news).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

__all__ = ["saying_forms", "thinking_forms"]


@dataclass(frozen=True)
class _Verb:
    """One verb, by the forms that say nothing of the user."""

    #: Past, he ("قال"); "" when that form is also another word ("حسب":
    #: according to; "خبر": news; "اعتقد": I think).
    he: str
    #: Past, she ("قالت"), when it is not also "I" or "you" ("كتبت" is all
    #: three: "" then). Its object forms are built whatever it is
    #: (``she_stem``).
    she: str
    #: Past, they ("قالوا").
    they: str
    #: The present after its prefix ("قول" for "يقول").
    present: str
    #: Whether the present with "ت" is built: "تقول" is she or you, but
    #: "تذكر" is also "remember!".
    t_present: bool = True
    #: How "me" is written onto the verb: "لي" ("قالي", "قالتلي"), "ني"
    #: ("خبرني", "خبرتني"), or "" for none.
    to_me: str = ""
    #: The past "she" stem the object is written onto ("خبرت" in
    #: "خبرتني"), when :attr:`she` is left out.
    she_stem: str = ""
    #: The active participle, masculine ("قايل", "كاتب"); "" for none.
    participle: str = ""


#: Verbs of saying, telling and writing.
_SAYING = (
    _Verb(he="قال", she="قالت", they="قالوا", present="قول", to_me="لي", participle="قايل"),
    # Gulf "خبّر" and Standard "أخبر": told. Bare "خبر" is news, bare "اخبر"
    # also "I inform"; only "told me" and the present are built.
    _Verb(he="", she="", they="خبروا", present="خبر", to_me="ني", she_stem="خبرت"),
    _Verb(he="", she="", they="اخبروا", present="خبر", to_me="ني", she_stem="اخبرت"),
    # "يذكر" (states); never "تذكر" (remember!), never "ذكرت" (I mentioned).
    _Verb(he="ذكر", she="", they="ذكروا", present="ذكر", t_present=False),
    _Verb(he="كتب", she="كتبت", they="كتبوا", present="كتب", to_me="لي", participle="كاتب"),
    _Verb(he="رد", she="ردت", they="ردوا", present=""),
    _Verb(he="سال", she="سالت", they="سالوا", present=""),
)
#: Verbs of thinking and claiming.
_THINKING = (
    _Verb(he="ظن", she="ظنت", they="ظنوا", present="ظن"),
    # "حسب" alone is "according to": the present and "took me for" only.
    _Verb(he="", she="", they="حسبوا", present="حسب", to_me="ني", she_stem="حسبت"),
    # "اعتقد" is "I think": the user's own.
    _Verb(he="", she="", they="اعتقدوا", present="عتقد"),
    _Verb(he="زعم", she="", they="زعموا", present="زعم"),
    # "ادّعى" folds as "أدّعي" (I claim): only she, they and the present.
    _Verb(he="", she="ادعت", they="ادعوا", present="دعي"),
)


def _to_me(stem: str, how: str) -> list[str]:
    """*stem* with "me" written onto it, as chat writes it: "قال" + "لي" is
    "قالي" and "قاللي", "قالوا" + "لي" is "قالولي", "خبروا" + "ني" is
    "خبروني"."""
    if stem.endswith("وا"):
        stem = stem[:-1]
    if how == "لي" and stem.endswith("ل"):
        return [stem + "ي", stem + "لي"]
    return [stem + how]


def _forms(verb: _Verb) -> set[str]:
    out = {w for w in (verb.he, verb.she, verb.they) if w}
    if verb.they.endswith("وا"):
        out.add(verb.they[:-1])  # chat drops the alef: "قالو"
    presents = []
    if verb.present:
        presents = ["ي" + verb.present] + (["ت" + verb.present] if verb.t_present else [])
        out.update(presents)
        # A stem that ends in ي drops it before the plural: "يدّعون".
        plural = verb.present[:-1] if verb.present.endswith("ي") else verb.present
        out.update({"ي" + plural + "ون", "ي" + plural + "و"})
    if verb.to_me:
        for stem in filter(None, (verb.he, verb.she or verb.she_stem, verb.they, *presents,
                                  "ي" + verb.present + "وا" if verb.present else "")):
            out.update(_to_me(stem, verb.to_me))
    if verb.participle:
        out.update({verb.participle, verb.participle + "ه", verb.participle + "ين"})
    return out


@lru_cache(maxsize=1)
def saying_forms() -> frozenset[str]:
    """Every written form, folded, of a verb of saying, telling or writing
    whose subject is someone else: "قال", "قالتلي", "يقولون", "خبرتني",
    "أخبروني", "يذكر", "كاتبة"."""
    return frozenset(w for verb in _SAYING for w in _forms(verb))


@lru_cache(maxsize=1)
def thinking_forms() -> frozenset[str]:
    """Every written form, folded, of a verb of thinking or claiming whose
    subject is someone else: "يظن", "يحسب", "حسبتني", "يعتقدون", "تزعم",
    "ادعت"."""
    return frozenset(w for verb in _THINKING for w in _forms(verb))
