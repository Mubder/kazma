"""A merged name still said in another turn keeps its merge, in any spelling
(2026-12).

A forgotten turn takes the automatic merges of its names
(``entity_retire.retire_forgotten_merges``), unless a remembered memory still
says the name. That check looked for the letters inside the name's longest
word, folded, with ``instr()`` in the stored text as it was written: a name
with a hamza inside it ("مأمون", folded "مامون") was not found even where it
was written the same way, nor one a turn wrote with marks or the stretch, an
accented one ("Renée") or one the turn wrote in the other alphabet ("Ahmad",
"أحمد"). The merge of a name still said was undone. Now each remembered text
is folded once (``mention_match.look_text``) and every name is asked of it
(``entity_retire._unsaid``); a name no memory says is still undone
(controls).

Gates: the whole-text fold (``mention_match._loose_text``) is ``loose`` for
every character there is, and ``Needle.maybe``'s first look (each form's
parts in the text) never changes its answer; negative controls for both.
"""

from __future__ import annotations

import sys
import time
import unicodedata

import pytest
from kazma_core.memory import entity_retire, forget
from kazma_core.memory.mention_match import Needle, look_text, loose, _loose_text

from tests._memory_plant import open_mem


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    # Every name embeds to the plant's one vector, so each new name is the
    # nearest to the first entity: an automatic merge.
    yield from open_mem(tmp_path, monkeypatch)


def _turn(mem, session: str, question: str, facts: list[tuple[str, str, str]]) -> str:
    """One turn: its memory, and the deep pass's facts filed by the product's
    writer (entity resolution included)."""
    from kazma_core.memory.belief_extractor import _apply_beliefs_to_v2
    from kazma_core.memory.dual_write import mirror_episode

    eid = mirror_episode(session_id=session, turn_number=1, user_text=question, assistant_text="Noted.",
                         created_at=time.time() - 3600)
    raw = [{"subject": s, "predicate": p, "predicate_type": "functional", "object": o, "confidence": 0.9,
            "importance": 3} for s, p, o in facts]
    stats = {"source": "llm", "applied": 0, "rejected": 0, "actions": []}
    _apply_beliefs_to_v2(raw, mem.db, mem.ops, stats=stats, session_id=session, turn=1, tenant_id="default",
                         user_text=question, now=time.time() - 3600)
    mem.db.commit()
    assert stats["applied"] == len(facts), stats
    return eid


def _merged(mem) -> set[str]:
    return {str(r[0]) for r in mem.db.execute(
        "SELECT source_entity_id FROM entity_merges WHERE status = 'auto_merged' AND merge_tier = 'tier2_vector'")}


#: (the name a forgotten turn's fact used, that turn, a remembered turn that
#: still says the name -- in another spelling or the same one).
CASES = {
    "ar-hamza-same-spelling": ("مأمون", "مأمون من الكويت", "تغديت مع مأمون اليوم"),
    "ar-marks-and-stretch": ("مأمون", "مأمون من الكويت", "تغديت مع مَأمُـون اليوم"),
    "en-accent": ("Renée", "Renée is from Lyon", "I had lunch with Renée today"),
    "en-other-alphabet": ("Ahmad", "Ahmad is from Kuwait", "تغديت مع أحمد اليوم"),
}


def _plant(mem, key: str, name: str, told: str, still: str | None) -> tuple[str, str]:
    """The target, the forgotten-to-be turn whose fact merged *name* into it,
    and (when *still*) a remembered turn that says the name with no fact.
    Returns (the turn to forget, the merged shell)."""
    _turn(mem, "other", "Layla works at the bakery", [("layla", "works_at", "the bakery")])
    before = _merged(mem)
    told_id = _turn(mem, f"th-{key}", told, [(name, "hometown", "somewhere far")])
    [shell] = _merged(mem) - before
    if still is not None:
        _turn(mem, f"th-{key}-again", still, [])
    return told_id, shell


def _held(mem, shell: str) -> bool:
    return mem.db.execute("SELECT 1 FROM entity_merges WHERE source_entity_id = ?", (shell,)).fetchone() is not None \
        and mem.db.execute("SELECT 1 FROM entities WHERE id = ?", (shell,)).fetchone() is not None


@pytest.mark.parametrize("key", sorted(CASES))
def test_a_name_another_turn_still_says_keeps_its_merge(mem, key):
    name, told, still = CASES[key]
    told_id, shell = _plant(mem, key, name, told, still)
    assert forget.forget_episode(told_id, tenant_id="default").get("ok")
    assert _held(mem, shell), f"the merge of {name!r} was undone while {still!r} says it"


@pytest.mark.parametrize("key", ["ar-hamza-same-spelling", "en-accent"])
def test_control_a_name_no_remembered_turn_says_goes(mem, key):
    name, told, _still = CASES[key]
    told_id, shell = _plant(mem, key, name, told, None)
    assert forget.forget_episode(told_id, tenant_id="default").get("ok")
    assert not _held(mem, shell)


def test_the_maintenance_pass_reads_once_for_every_name(mem):
    """Names said and unsaid in one tenant, asked together: the said ones
    stay, in both languages; the unsaid one goes."""
    _turn(mem, "other", "Layla works at the bakery", [("layla", "works_at", "the bakery")])
    told: dict[str, tuple[str, str]] = {}
    # Each its own kind of fact (all are filed under the one target): none
    # replaces another.
    kinds = iter(("hometown", "workplace", "school", "gym"))
    for key, (name, sentence, still) in CASES.items():
        if key == "ar-marks-and-stretch":
            continue  # the same name as the hamza case
        before = _merged(mem)
        eid = _turn(mem, f"th-{key}", sentence, [(name, next(kinds), f"place {key}")])
        [shell] = _merged(mem) - before
        told[key] = (eid, shell)
        _turn(mem, f"th-{key}-again", still, [])
    before = _merged(mem)
    gone_turn = _turn(mem, "th-gone", "Quillon is from Oslo", [("quillon", "gym", "Oslo")])
    [gone] = _merged(mem) - before
    for eid in [t for t, _s in told.values()] + [gone_turn]:
        mem.db.execute("UPDATE episodes SET user_text = '', assistant_text = '', tier = 'forgotten' WHERE id = ?",
                       (eid,))
    mem.db.commit()
    with mem.db:
        undone = entity_retire.retire_forgotten_merges(mem.db)
    assert undone == [gone]
    assert all(_held(mem, shell) for _t, shell in told.values())


# -- the gates: the fold is loose's, and maybe's first look changes nothing --


def _differs(fold) -> list[int]:
    """The characters *fold* reads otherwise than ``loose``."""
    return [code for code in range(sys.maxunicode + 1)
            if not 0xD800 <= code <= 0xDFFF and fold(chr(code)) != loose(chr(code))[0]]


SENTENCES = (
    "Renée met ZOË at the café", "Ahmad's car", "Mira_Okonkwo saw him", "a‌b", "İstanbul ﻻ ﷲ ß",
    "تغديت مع مَأمُـون اليوم", "قال أحمد إنه سيذهب إلى المستشفى", "بالعنود وللعنود وعنود", "عبد الله وعبدالله",
    "١٢٣ و۴۵۶", "مـحـمـد ومُحمّد", "ﺃﺣﻤﺪ", chr(0x202B) + "مأمون" + chr(0x202C),
)


def test_the_whole_text_fold_is_loose_for_every_character():
    assert _differs(_loose_text) == []
    for text in SENTENCES:
        assert _loose_text(text) == loose(text)[0], text


def test_control_a_fold_that_keeps_the_stretch_is_caught():
    def keeps_the_stretch(text: str) -> str:
        return unicodedata.normalize("NFKD", text).casefold()

    assert 0x640 in _differs(keeps_the_stretch)


NAMES = ("Renée", "Zoë", "Ahmad", "Mira Okonkwo", "مأمون", "العنود", "عبدالله", "محمد", "أحمد", "ab")


def _maybe_as_it_was(needle: Needle, value: str) -> bool:
    """``Needle.maybe`` before its first look: every pattern on the loose text."""
    from kazma_core.safety.prompt_fence import without_fence_wording

    text = loose(without_fence_wording(value))[0]
    return bool(needle.pattern.search(text)) or any(o.pattern and o.pattern.search(text) for o in needle.others)


CORPUS = SENTENCES + ("رحت مع عنود", "عبد الله جاء") + tuple(f"I saw {n} today" for n in NAMES) + tuple(
    f"شفت {n} اليوم" for n in NAMES)


def test_maybes_first_look_changes_no_answer():
    found = 0
    for name in NAMES:
        needle = Needle.of(name)
        for text in CORPUS:
            assert needle.maybe(text) == _maybe_as_it_was(needle, text), (name, text)
            assert needle.maybe_in(look_text(text)) == needle.maybe(text)
            found += needle.maybe(text)
    assert found > len(NAMES)  # the corpus holds most names


def _first_look_rejects_a_form(pieces_of) -> list[tuple[str, str]]:
    """(needle, text) where a form's pattern matches but the first look,
    by *pieces_of*, would not have asked it."""
    out = []
    for name in NAMES:
        root = Needle.of(name)
        for needle in (root, *root.others):
            for value in CORPUS:
                text = look_text(value)
                if needle.pattern is not None and needle.pattern.search(text) and not all(
                        p in text for p in pieces_of(needle)):
                    out.append((needle.text, value))
    return out


def test_a_form_the_pattern_finds_holds_every_part():
    assert _first_look_rejects_a_form(lambda needle: needle.parts) == []


def test_control_a_first_look_by_the_whole_words_is_caught():
    # The article and a compound written apart are forms of their own: the
    # name's whole words would turn them away.
    rejected = {text for _n, text in _first_look_rejects_a_form(lambda needle: tuple(needle.folded.split()))}
    assert {"رحت مع عنود", "عبد الله جاء"} <= rejected
