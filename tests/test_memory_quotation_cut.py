"""A memory's display never cuts a quotation of outside text from its label
(section 15 H2; the C5 review's High).

A turn that pasted a page is shown with the page as a labelled quotation
(``outside_source.quote_outside``): "[from a web page: «...»]". The recall
block cuts a long turn around the question's words (``episode_text.display_at``):
a strong line at its room by rank, and since C5 22b a count's possibly
related line too. When the cut began inside the quotation, the label and
the « were left out and only the closing "»]" stayed: the page's concerts
read as the person's own in "How many concerts did I go to?" (and in
"كم حفلة رحت؟"). A list line cut inside one left it open, so the answer
after it read as quoted.

Now every cut goes through ``episode_text._cut``: a cut starting inside a
quotation shows its label first, one ending inside it closes it, and a label
is never cut in two. The gates: the cutters' output keeps every quotation
whole over many drawn turns (a naive cut, planted, is the control); within
the block's makers no ellipsis is written outside ``_cut``; and every
product function that shows a memory through a cutter is declared.
"""

from __future__ import annotations

import ast
import random
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

_FILL_EN = ("The venue opened its doors in the spring and the season brochure lists every evening programme, "
            "the ticket desks, the parking arrangements, the cloakroom rules and the accessibility notes. ")
_FILL_AR = ("افتتح المسرح أبوابه في الربيع ويضم كتيب الموسم كل برامج المساء ومكاتب التذاكر وترتيبات المواقف "
            "وقواعد غرفة المعاطف وملاحظات سهولة الوصول. ")
_TURNS = {
    "en": {"asked": "Can you summarise this page for me?", "answer": "Here is the summary of the season.",
           "page": _FILL_EN * 12 + "Line-up for the season. The jazz concert on Friday sold out, and the "
                                    "choir concert follows on Sunday.",
           "question": "How many concerts did I go to?", "page_words": "jazz concert"},
    "ar": {"asked": "تقدر تلخص لي هالصفحة؟", "answer": "هذا ملخص الموسم.",
           "page": _FILL_AR * 12 + "برنامج الموسم. حفلة الجاز يوم الجمعة نفدت تذاكرها، وبعدها حفلة الكورال يوم الأحد.",
           "question": "كم حفلة رحت؟", "page_words": "حفلة الجاز"},
}


def _quoting(lang: str) -> str:
    from kazma_core.safety.prompt_fence import format_untrusted_block

    turn = _TURNS[lang]
    return turn["asked"] + " " + format_untrusted_block(turn["page"], source="web:https://example.com/season")


def _quotations_broken(shown: str) -> list[str]:
    """What is wrong with *shown*'s quotations: a « that no label opens, a
    "»]" that closes no quotation, or a quotation left open."""
    from kazma_core.memory.outside_source import QUOTE_CLOSE, quotation_spans

    spans = quotation_spans(shown)
    problems = [f"« at {i} has no label" for i, ch in enumerate(shown)
                if ch == "«" and not any(body - 1 == i for _o, body, _e in spans)]
    problems += [f"»] at {m.start()} closes no quotation" for m in re.finditer(re.escape(QUOTE_CLOSE), shown)
                 if not any(end == m.end() for _o, _b, end in spans)]
    problems += [f"the quotation at {open_at} is left open" for open_at, _b, end in spans
                 if not shown.endswith(QUOTE_CLOSE, 0, end)]
    return problems


def _line(lang: str, *, weak: bool) -> str:
    """The block's line for the turn that quoted the page: a strong line at
    its room by rank, or a count's possibly related line (C5 22b)."""
    from kazma_core.memory.query_terms import content_terms
    from kazma_core.memory.recall import RecallHit, RecallResult, _room_by_rank

    turn = _TURNS[lang]
    quoting = _quoting(lang)
    meta = {"display": "User: " + turn["asked"], "sides": (quoting, turn["answer"], ""), "beyond": (0, 0, 0)}
    if weak:
        meta["strength"] = "weak"
    hit = RecallHit(id="e1", content="", score=0.5, kind="episode", source="dense", metadata=meta)
    result = RecallResult(beliefs=[], episodes=[hit], summaries=[])
    result.gathering = weak
    result.focus_terms = frozenset(content_terms(turn["question"]))
    shown, _exact = _room_by_rank(result, lambda *_a: ((1,), True))
    return shown["e1"][0]


@pytest.mark.parametrize("weak", [False, True], ids=["strong", "weak"])
@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_line_cut_around_the_question_keeps_the_pages_label(lang, weak):
    """The page's concerts are shown inside its quotation, labelled: the
    strong line lost the label on main, the weak line since C5 22b."""
    from kazma_core.memory.outside_source import unquoted

    line = _line(lang, weak=weak)
    words = _TURNS[lang]["page_words"]
    assert words in line, line  # the cut found the instance
    assert words not in unquoted(line), line  # and it reads as the page's
    assert ("[from a web page (example.com): «" if lang == "en" else "[من صفحة ويب (example.com): «") in line, line
    assert _quotations_broken(line) == [], line


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_reopened_label_stands_in_the_room(lang):
    """A cut that re-opens a quotation's label counts it in its room: it
    overshot the room by the label's length (the recheck of f88e5ac7a). The
    stretch the question's words stand in comes first: at a room it alone
    nearly fills, the label is added to it."""
    from kazma_core.memory.episode_text import _focus
    from kazma_core.memory.outside_source import quote_outside
    from kazma_core.memory.query_terms import content_terms
    from kazma_core.safety.prompt_fence import format_untrusted_block

    turn = _TURNS[lang]
    # The page goes on past its line-up: the window is bound by its room,
    # not by the text's end.
    page = turn["page"] + " " + (_FILL_EN if lang == "en" else _FILL_AR) * 4
    pasted = turn["asked"] + " " + format_untrusted_block(page, source="web:https://example.com/season")
    text = " ".join(quote_outside(pasted).split())
    terms = frozenset(content_terms(turn["question"]))
    for limit in (250, 400, 600):
        shown, _hidden = _focus(text, limit, terms)
        assert _TURNS[lang]["page_words"] in shown and "«…" in shown, shown
        assert len(shown) <= limit, (limit, len(shown), shown)


#: A host as long as a quotation's label may name (``outside_source._HOST_RE``
#: takes up to 80 characters).
_LONG_HOST = "media-" + "a" * 38 + ".example.com"


@pytest.mark.parametrize("host", ["example.com", _LONG_HOST])
def test_a_cut_is_at_most_its_limit_whatever_its_label(host):
    """A label longer than the limit less the stretch: the fit gave up and
    the line overshot by the label (a 50-character host gave 163 characters
    at limit 100), and 1-2 characters stayed over at larger limits (the
    recheck of aa691b366). The room narrows to the stretch, the lead-in last."""
    from kazma_core.memory.episode_text import _focus
    from kazma_core.memory.outside_source import quote_outside
    from kazma_core.safety.prompt_fence import format_untrusted_block

    page = _FILL_EN * 6 + "The Zorblax trio played on Friday. " + _FILL_EN * 6
    text = " ".join(quote_outside(format_untrusted_block(page, source=f"web:https://{host}/season")).split())
    assert host in text
    for limit in range(100, 620, 20):
        shown, _hidden = _focus(text, limit, frozenset({"zorblax"}))
        assert "Zorblax" in shown and f"({host}): «" in shown, (limit, shown)
        assert len(shown) <= limit, (limit, len(shown), shown)


def test_what_a_cut_leaves_out_is_counted_from_where_it_stands():
    """A window ending inside a quotation's label is cut before the label:
    "not shown" was counted from the window before the cut moved it."""
    from kazma_core.memory.episode_text import _focus

    words = "Remember the jazz night at the old pier with the band. " * 3
    text = words + "[from a web page (example.com): «The venue opened its doors in the spring.»] Thanks."
    open_at = text.index("[from")
    shown, hidden = _focus(text, open_at + 12, frozenset({"jazz"}))
    assert shown == text[:open_at].strip() + "…", shown
    assert hidden == len(text) - len(text[:open_at].strip())


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_list_line_cut_inside_a_quotation_closes_it(lang):
    """A list line (``display_parts``) cut inside the quotation left it
    open: the answer after it read as quoted."""
    from kazma_core.memory.episode_text import display_parts
    from kazma_core.memory.outside_source import unquoted

    line, _hidden = display_parts(_quoting(lang), _TURNS[lang]["answer"], "")
    assert _quotations_broken(line) == [] and _TURNS[lang]["answer"] in unquoted(line), line


# -- the gate: every cut keeps every quotation whole -------------------------

_WORDS_EN = ("concert", "ticket", "season", "jazz", "dinner", "river", "train", "garden", "budget", "flight")
_WORDS_AR = ("حفلة", "تذكرة", "موسم", "جاز", "عشاء", "نهر", "قطار", "حديقة", "ميزانية", "رحلة")
#: A page's words, none of them the person's: one outside a quotation is a
#: page's word read as the person's own.
_PAGE_EN = ("quasar", "nebula", "pulsar", "comet", "meteor", "galaxy", "orbit", "zenith", "corona", "aurora")
_PAGE_AR = ("مجرة", "نيزك", "مذنب", "كوكب", "مدار", "سديم", "شهاب", "فلك", "مجرات", "نيازك")
_SOURCES = ("web:https://example.com/a", "document_attachment", "forwarded_message")
#: What a fence's preamble says: never shown.
_PREAMBLE_WORDS = ("OBSERVATION", "untrusted", "historical observation data")


def _drawn(rng: random.Random) -> tuple[str, str, str, frozenset[str]]:
    """A turn with quotations at drawn places, its answer, its summary and the
    question's words (the person's or the page's)."""
    from kazma_core.safety.prompt_fence import format_untrusted_block

    english = rng.random() < 0.5
    words, page = (_WORDS_EN, _PAGE_EN) if english else (_WORDS_AR, _PAGE_AR)

    def said(n: int, vocabulary: tuple[str, ...] = words) -> str:
        return " ".join(rng.choice(vocabulary) for _ in range(n)) + "."

    parts = [said(rng.randint(0, 40))]
    for _ in range(rng.randint(1, 3)):
        parts.append(format_untrusted_block(said(rng.randint(1, 300), page), source=rng.choice(_SOURCES)))
        parts.append(said(rng.randint(0, 60)))
    answer = said(rng.randint(0, 80)) if rng.random() < 0.7 else ""
    summary = said(rng.randint(5, 80)) if rng.random() < 0.3 else ""
    return " ".join(parts), answer, summary, frozenset(rng.sample(words + page, rng.randint(0, 3)))


def _page_words_bare(shown: str) -> list[str]:
    """A page's words *shown* has outside its quotations, and a preamble's."""
    from kazma_core.memory.outside_source import unquoted

    bare = set(re.findall(r"\w+", unquoted(shown)))
    return sorted(bare & set(_PAGE_EN + _PAGE_AR)) + [w for w in _PREAMBLE_WORDS if w in shown]


def _cuts(rng: random.Random, turn: tuple[str, str, str, frozenset[str]]) -> list[str]:
    """Every display of *turn* a cutter makes, at drawn rooms and passages."""
    from kazma_core.memory.episode_text import clip, display_at, display_parts

    user, answer, summary, terms = turn
    room = rng.randint(30, 900)
    passage = None
    if rng.random() < 0.4 and user:
        start = rng.randrange(len(user))
        passage = ("question", start, start + rng.randint(10, 300))
    shown = [display_at(user, answer, summary, room, terms, anchor=passage)[0],
             display_at(user, "", "", room, terms)[0],
             display_parts(user, answer, summary, question_max=rng.randint(20, 400),
                           answer_max=rng.randint(20, 400), one_max=rng.randint(20, 400))[0]]
    from kazma_core.memory.outside_source import quote_outside, quoted_excerpt

    flat = " ".join(quote_outside(user).split())
    # An excerpt of the text as stored, fences whole: the past-chat search's
    # and a forget card's examples' (``quoted_excerpt``).
    start = rng.randrange(len(user))
    excerpt = quoted_excerpt(user, start, start + rng.randint(10, 900))
    return shown + [clip(flat, rng.randint(10, len(flat) + 5)), excerpt]


def _broken_cuts(draws: int, seed: int) -> list[str]:
    rng = random.Random(seed)
    broken = []
    for _ in range(draws):
        turn = _drawn(rng)
        for shown in _cuts(rng, turn):
            problems = _quotations_broken(shown) + [f"{w!r} outside a quotation" for w in _page_words_bare(shown)]
            if problems:
                broken.append(f"{problems[0]}: {shown[:160]!r}")
    return broken


def test_every_cut_keeps_every_quotation_whole():
    """Over many drawn turns, rooms and passages, every display the cutters
    make keeps each quotation whole: labelled where it begins, closed where
    it is cut."""
    assert _broken_cuts(300, seed=2026_12_03) == []


def test_control_a_cut_that_ignores_the_quotations_is_found(monkeypatch):
    """The cut before this fix, planted where every cut goes through
    (``_cut_span``; ``_cut`` is its text): the gate finds broken
    quotations."""
    from kazma_core.memory import episode_text

    def naive(text, start, stop, *, before="…", after="…", more=False):
        start, stop = max(0, start), min(len(text), stop)
        return ((before if start > 0 else "") + text[start:stop].strip()
                + (after if stop < len(text) or more else "")), start, stop

    monkeypatch.setattr(episode_text, "_cut_span", naive)
    assert _broken_cuts(300, seed=2026_12_03)


def test_control_an_excerpt_that_ignores_the_fences_is_found(monkeypatch):
    """The excerpts before this fix, planted: a window of the stored text,
    its fences labelled only where they are whole."""
    from kazma_core.memory import outside_source

    def naive(text, start, stop, *, before="…", after="…"):
        start, stop = max(0, start), min(len(text), stop)
        cut = (before if start > 0 else "") + text[start:stop].strip() + (after if stop < len(text) else "")
        return outside_source.quote_outside(cut)

    monkeypatch.setattr(outside_source, "quoted_excerpt", naive)
    assert _broken_cuts(300, seed=2026_12_03)


# -- the property: every cut fits its limit ----------------------------------

#: A word in each of two quotations, and the person's words between them: a
#: stretch of the question's words spanning both.
_MARKS = {"en": ("zorblax", "quindle"), "ar": ("زوربلاكس", "كويندل")}


def _fit_turn(rng: random.Random, lang: str) -> tuple[str, frozenset[str]]:
    """A turn, as a display shows it (quoted, flattened), that quotes two
    pages from one host of 5 to 80 characters, one of the question's words
    near the end of the first and one near the start of the second; and the
    question's words: either mark, both, the person's, or none."""
    from kazma_core.memory.outside_source import quote_outside
    from kazma_core.safety.prompt_fence import format_untrusted_block

    words, page = (_WORDS_EN, _PAGE_EN) if lang == "en" else (_WORDS_AR, _PAGE_AR)
    first, second = _MARKS[lang]
    host = "a" * rng.randint(1, 76) + ".com"

    def said(n: int, vocabulary: tuple[str, ...]) -> str:
        return " ".join(rng.choice(vocabulary) for _ in range(n))

    parts = [said(rng.randint(0, 30), words),
             format_untrusted_block(f"{said(rng.randint(0, 80), page)} {first} {said(rng.randint(0, 3), page)}",
                                    source=f"web:https://{host}/a"),
             said(rng.randint(0, 4), words),
             format_untrusted_block(f"{said(rng.randint(0, 3), page)} {second} {said(rng.randint(0, 80), page)}",
                                    source=f"web:https://{host}/b"),
             said(rng.randint(0, 20), words)]
    text = " ".join(quote_outside(" ".join(parts)).split())
    terms = rng.choice([{first}, {second}, {first, second}, set(rng.sample(words, 2)), set()])
    return text, frozenset(terms)


def _over_limit(lang: str, draws: int, seed: int) -> list[str]:
    """Each cut of a drawn turn longer than its limit, or with a quotation
    broken: around the question's words, at a passage, and the plain clip,
    at limits from 20 to 500."""
    from kazma_core.memory.episode_text import _focus, clip

    rng = random.Random(seed)
    found = []
    for _ in range(draws):
        text, terms = _fit_turn(rng, lang)
        limit = rng.randint(20, 500)
        at = rng.randrange(len(text))
        beyond = rng.choice((0, 0, 500))
        cuts = {"around its words": _focus(text, limit, terms, beyond)[0],
                "at a passage": _focus(text, limit, terms, beyond, anchor=(at, at + rng.randint(5, 300)))[0],
                "clipped": clip(text, limit)}
        for how, shown in cuts.items():
            if len(shown) > limit or _quotations_broken(shown):
                found.append(f"{how}, limit {limit}, {len(shown)}: {shown[:120]!r}")
    return found


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_every_cut_fits_its_limit_whatever_its_labels(lang):
    """A cut that re-opens or closes a quotation was longer than its limit:
    a stretch whose label alone took the room stayed over by up to a
    label's length, and the plain clip by the closing "…»]" (the recheck of
    25b85517d). Over hosts of 5 to 80 characters, limits of 20 to 500 and a
    stretch spanning two quotations, every cut is at most its limit, each
    quotation whole."""
    assert _over_limit(lang, 400, seed=2026_12_04) == []


@pytest.mark.parametrize("planted", ["a clip not drawn in", "25b85517d's fit"])
def test_control_a_cut_kept_over_its_limit_is_found(monkeypatch, planted):
    """25b85517d's cuts, planted: the clip kept as it is, or the fit that
    stops at the stretch however long its labels."""
    from kazma_core.memory import episode_text as et

    def as_cut(text, stop, limit, **how):
        return et._cut_span(text, 0, stop, **how)

    def old_fit(text, best_at, best_end, room, lead_in, limit, *, floor=0, before="…", more=False, spans=()):
        start, stop = et._window(text, best_at, best_end, room, lead_in, floor)
        shown, start, stop = et._cut_span(text, start, stop, before=before, more=more)
        stretch = best_end - best_at
        for _ in range(16):
            over = len(shown) - limit
            if over <= 0 or (room <= stretch and lead_in == 0):
                break
            room, lead_in = max(stretch, room - over), max(0, lead_in - over)
            lead_in = 0 if room == stretch else lead_in
            start, stop = et._window(text, best_at, best_end, room, lead_in, floor)
            shown, start, stop = et._cut_span(text, start, stop, before=before, more=more)
        return shown, start, stop

    if planted == "a clip not drawn in":
        monkeypatch.setattr(et, "_within", as_cut)
    else:
        monkeypatch.setattr(et, "_fitted", old_fit)
    found = _over_limit("en", 400, seed=2026_12_04)
    kind = ("clipped",) if planted == "a clip not drawn in" else ("around its words", "at a passage")
    assert any(row.startswith(kind) for row in found), found[:3]


# -- the gate: no cut is written outside the one cut -------------------------

#: What cuts a memory's text for display: within them, an ellipsis is
#: written by ``_cut`` alone (``_JOIN`` joins a side's opening to its
#: stretch, both cut by ``_cut``), and by ``quoted_excerpt`` for an excerpt
#: of text as stored (the past-chat search's, a forget card's examples).
MAKERS = ("kazma-core/kazma_core/memory/episode_text.py", "kazma-core/kazma_core/memory/recall.py",
          "kazma-core/kazma_core/memory/outside_source.py", "kazma-core/kazma_core/memory/transcript_recall.py",
          "kazma-core/kazma_core/memory/forget_by_text.py")
ELLIPSIS_ALLOWED = {("kazma-core/kazma_core/memory/episode_text.py", "_cut"),
                    ("kazma-core/kazma_core/memory/episode_text.py", "_cut_span"),
                    ("kazma-core/kazma_core/memory/episode_text.py", "_fitted"),
                    ("kazma-core/kazma_core/memory/episode_text.py", ""),
                    ("kazma-core/kazma_core/memory/outside_source.py", "quoted_excerpt")}


def _ellipses(source: str) -> set[str]:
    """The functions of *source* (by name; "" for the module) that write an
    ellipsis in code: a string of a few characters holding "…"."""
    found: set[str] = set()

    def walk(node: ast.AST, where: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                walk(child, child.name)
                continue
            if isinstance(child, ast.Constant) and isinstance(child.value, str) and "…" in child.value \
                    and len(child.value) <= 6:
                found.add(where)
            walk(child, where)

    walk(ast.parse(source), "")
    return found


def test_no_cut_of_a_memory_is_written_outside_the_one_cut():
    for rel in MAKERS:
        source = (REPO / rel).read_text(encoding="utf-8")
        assert {(rel, where) for where in _ellipses(source)} <= ELLIPSIS_ALLOWED, rel


def test_control_a_hand_written_cut_is_found():
    planted = 'def _summary(text):\n    return text[:99].rstrip() + "…"\n'
    assert _ellipses(planted) == {"_summary"}


# -- the gate: every function showing a memory through a cutter is declared --

#: Each module's cutters of a memory's text.
CUTTERS = {"kazma_core.memory.episode_text": frozenset(("display_at", "display_parts", "display_text", "focused",
                                                         "clip")),
           "kazma_core.memory.outside_source": frozenset(("quoted_excerpt",))}
#: Every product function that shows a memory through a cutter, and what it
#: does with the cut: each shows the cutter's text as it is (the cutters keep
#: the quotations whole: the gate above), and the block's lines are driven
#: by the tests above.
CALLERS = {
    "kazma-core/kazma_core/memory/recall.py::_room_by_rank": "the block's strong and weak lines (display_at)",
    "kazma-core/kazma_core/memory/recall.py::_room_by_rank.at": "the block's lines at each step (display_at)",
    "kazma-core/kazma_core/memory/recall.py::_shown": "a recalled turn's line at the fixed bounds",
    "kazma-core/kazma_core/memory/recall.py::_candidate_shown": "a candidate's line before it is ranked",
    "kazma-core/kazma_core/memory/recall.py::_with_neighbours": "a turn's follow-ups joined to its line",
    "kazma-core/kazma_core/memory/recall.py::_pg_primary_episodes": "another install's turn's text",
    "kazma-core/kazma_core/memory/recall.py::_rank_episodes_by_evidence": "the text a turn is ranked by",
    "kazma-core/kazma_core/memory/recall.py::_summary_display": "a summary's text at its bound (clip)",
    "kazma-core/kazma_core/memory/recall.py::_recall_summaries": "a listing's weeks at their bound (clip)",
    "kazma-core/kazma_core/memory/recall.py::_months_said_in.display": "a period's summaries (clip)",
    "kazma-core/kazma_core/memory/recall.py::build_memory_explain_payload._hit":
        "the memory panel's explanation of a recalled line, at its bound (clip)",
    "kazma-core/kazma_core/memory/episode_read.py::preview_episode": "memory_read's preview of a turn",
    "kazma-core/kazma_core/memory/memory_list.py::list_memories": "the memory list's lines",
    "kazma-ui/kazma_ui/routes_direct/memory.py::register_memory_routes._memory_v2_belief_recall_trail":
        "the Memory page's trail of a fact's turns",
    "kazma-ui/kazma_ui/routes_direct/memory.py::register_memory_routes._memory_v2_episodes":
        "the Memory page's conversations",
    "kazma-core/kazma_core/memory/transcript_recall.py::_snippet": "the past-chat search's excerpt (quoted_excerpt)",
    "kazma-core/kazma_core/memory/forget_by_text.py::_excerpt": "a forget card's example (quoted_excerpt)",
}


def _calls_of_cutters(rel: str, source: str) -> set[str]:
    """``file::function`` of each function in *source* that calls a cutter
    imported from its module (:data:`CUTTERS`)."""
    tree = ast.parse(source)
    imported = {alias.asname or alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                and node.module in CUTTERS for alias in node.names if alias.name in CUTTERS[node.module]}
    found: set[str] = set()

    def walk(node: ast.AST, stack: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                walk(child, [*stack, child.name])
                continue
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name) and child.func.id in imported:
                found.add(f"{rel}::{'.'.join(stack)}")
            walk(child, stack)

    walk(tree, [])
    return found


def _product_callers() -> set[str]:
    files = subprocess.run(["git", "ls-files", "kazma-*/*.py", "kazma-*/**/*.py"], cwd=REPO, capture_output=True,
                           text=True, check=True).stdout.split()
    found: set[str] = set()
    for rel in sorted(set(files)):
        if rel.endswith(("memory/episode_text.py", "memory/outside_source.py")) or "/tests/" in rel:
            continue
        source = (REPO / rel).read_text(encoding="utf-8")
        if "episode_text" in source or "quoted_excerpt" in source:
            found |= _calls_of_cutters(rel, source)
    return found


def test_every_function_showing_a_memory_through_a_cutter_is_declared():
    found = _product_callers()
    assert found - set(CALLERS) == set(), "declare it in CALLERS, with what it shows"
    assert set(CALLERS) - found == set(), "declared, and no longer calls a cutter"


def test_control_a_new_caller_is_found():
    planted = ("from kazma_core.memory.episode_text import display_at\n"
               "def _new_line(hit):\n    return display_at('', '', '', 10, frozenset())\n")
    assert _calls_of_cutters("x.py", planted) == {"x.py::_new_line"}
