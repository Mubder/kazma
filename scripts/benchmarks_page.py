"""Write the public benchmarks page from the committed results (REMAINING 4.8).

``docs/docs/reference/benchmarks.md`` is made from the three result files the
test suite holds every change to, never typed by hand:

- memory recall and fact extraction: ``tests/fixtures/memory_bench/thresholds.json``
  (``scripts/memory_bench.py``, ``tests/test_memory_benchmark.py``);
- Knowledge Library search: ``tests/fixtures/knowledge_bench/thresholds.json``
  (``scripts/knowledge_bench.py``, ``tests/test_knowledge_benchmark.py``);
- reading documents, Arabic and English, with and without OCR:
  ``tests/fixtures/documents/fidelity_thresholds.json``
  (``scripts/document_fidelity.py``, ``tests/test_document_fidelity.py``).

One study is not held by the tests: the small local model as a setup guide
(Guide Phase 0), measured once, its numbers copied from its package's
RESULTS.md into ``tests/fixtures/guide_bench/published.json`` (the package
itself, every trial and the scripts that rebuild them, is a download on
kazma.ai).

    .venv/Scripts/python.exe scripts/benchmarks_page.py          # write it
    .venv/Scripts/python.exe scripts/benchmarks_page.py --check  # 1 when stale

``tests/test_benchmarks_page.py`` runs ``--check``: a lock that changes a
result changes the page in the same commit.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from longmemeval_bench import WRITTEN_EPISODES, unpack_answer_run  # noqa: E402 - the harness's own words, one copy
from longmemeval_written import REFUSED_WEEK  # noqa: E402

PAGE = ROOT / "docs" / "docs" / "reference" / "benchmarks.md"
MEMORY = ROOT / "tests" / "fixtures" / "memory_bench" / "thresholds.json"
KNOWLEDGE = ROOT / "tests" / "fixtures" / "knowledge_bench" / "thresholds.json"
FIDELITY = ROOT / "tests" / "fixtures" / "documents" / "fidelity_thresholds.json"
LONGMEMEVAL = ROOT / "tests" / "fixtures" / "longmemeval"
PRODUCT_MEASURES = ROOT / "tests" / "fixtures" / "memory_bench" / "product_measures.json"
GUIDE = ROOT / "tests" / "fixtures" / "guide_bench" / "published.json"
#: LongMemEval's histories in the dev runs, in the order the page shows them.
_LME_CONDITIONS = {
    "kazma": "Kazma's recall",
    "kazma_before": "Kazma's recall before the change judged (its blocks from the earlier code)",
    "kazma_turn": "Kazma's own chat turn (it reads a memory whole with memory_read)",
    "kazma_episodes": "Kazma's recall on the conversations alone (no facts, summaries or merge)",
    "kazma_whole": "The same conversations read whole",
    "full": "The whole history",
    "oracle": "Only the answering conversations (oracle)",
    "bge_top10": "bge-m3's 10 nearest rounds (plain retrieval)",
    "bm25_top10": "BM25's 10 best rounds (plain retrieval)",
}

_MEMORY_NAMES = {
    "fact": "A fact you told it",
    "single": "Something said in one turn",
    "multi": "Something spread over several turns",
    "update": "A fact that changed (the newest wins)",
    "paraphrase": "Asked in other words",
    "keyword": "Asked with the exact words",
    "assistant": "Something Kazma itself said",
    "overview": "Catch-me-up questions",
    "arabic": "Asked in Arabic",
    "mixed": "Arabic and English mixed",
    "noise": "A question with noise around it",
    "dense": "One topic over many turns",
    "follow_up": "A follow-up to the message before",
    "list": "How many, or list them all",
    "temporal": "A time, or what was true before",
    "rollup": "A month, or a project over many weeks",
}
_KNOWLEDGE_NAMES = {
    "exact": "The exact words of the page",
    "paraphrase": "Asked in other words",
    "arabic": "Arabic",
    "arabic_paraphrase": "Arabic, in other words",
    "mixed": "Arabic and English mixed",
    "cross": "Asked in one language, written in the other",
    "multi": "An answer spread over several pages",
}
_FIDELITY_NAMES = {
    "token_recall": "words found", "segment_recall": "passages found", "order": "in order",
    "number_recall": "numbers exact", "table_cell_recall": "table cells", "punctuation": "punctuation",
    "cer": "character errors", "wer": "word errors",
}
_LOWER_IS_BETTER = {"cer", "wer"}


def _result(path: Path) -> dict:
    """A committed result, read. A run its spend stop ended is no result
    (``longmemeval_bench.write_answer_run``: ``"stopped": true``, written as
    ``*_stopped.json``): the page refuses it, never prints its rates as a
    run's."""
    # A LongMemEval answer file keeps each condition's columns as one list:
    # read back as plain columns, by the harness's own reading.
    data = unpack_answer_run(json.loads(path.read_text(encoding="utf-8")))
    if isinstance(data, dict) and data.get("stopped"):
        raise ValueError(f"{path.name} is a run its spend stop ended, not a result: the page does not print it")
    return data


def _pct(value: float | None) -> str:
    return "–" if value is None else f"{value * 100:.1f} %"


def _num(value: float | None) -> str:
    return "–" if value is None else f"{value:.2f}"


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


_LANGS = (("en", "English"), ("ar", "Arabic"), ("mixed", "mixed"))


def _spread_sentence(spread: dict) -> str:
    """How far the table's model-pass scores could move asked again: the
    widest spread the lock keeps for them (two standard errors over the
    askings)."""
    table = ("found", "named", "right", "quiet")
    widest = max((v for row in spread.values() for k, v in row.items() if k in table), default=0.0)
    return (f"so the lock keeps each score's spread: two standard errors over the askings, at most "
            f"{widest * 100:.1f} points for the scores in this table.")


def _c2_sentence(ex: dict) -> str:
    """What the model pass does with what memory gives it besides the turn
    (the memory framework audit's part C2), per language, from the lock."""
    parts = []
    for score, what in (("dated", "gives a fact's start right"), ("replaced", "names the held fact it replaces"),
                        ("ended", "reads that a fact ended")):
        langs = [f"{_pct(ex[f'llm.{lang}.{score}'])} in {name}" for lang, name in _LANGS
                 if f"llm.{lang}.{score}" in ex]
        if langs:
            parts.append(f"{what} {', '.join(langs)}")
    if not parts:
        return ""
    return ("On the ten turns that give it the turn's day, the turn before and the facts held, the model pass "
            + "; ".join(parts) + ".")


def _other_search(pg: dict) -> str:
    """The pgvector run's other search, as the lock keeps it for the record
    (benchmark audit R7: exact against approximate is measured, not assumed)."""
    mode = pg.get("mode") or "approximate"
    other = "exact" if mode == "approximate" else "approximate"
    held = pg.get(f"{other}_for_the_record") or {}
    if not held:
        return f"The {other} search was not measured in that run."
    floors = pg.get("floors") or {}
    differ = sorted(k for k in set(floors) | set(held) if floors.get(k) != held.get(k))
    name = "Comparing every row (exact search)" if other == "exact" else "pgvector's own index (approximate search)"
    if not differ:
        return f"{name} scores the same on every measure."
    return (f"{name} scores differently on {_count(len(differ), 'measure')}: "
            f"{_pct(held.get('overall.hit_rate'))} hit rate, {_num(held.get('overall.mrr'))} MRR and "
            f"{_pct(held.get('overall.precision'))} precision.")


def _rests_on(extraction: dict, kind: str, lang: str) -> str:
    """What one extraction row rests on, from the lock (the owner's decision
    6): a model-pass row the lock does not count is not printed as a number."""
    row = ((extraction.get("rests_on") or {}).get(kind) or {}).get(lang)
    if not row:
        raise ValueError(f"the lock does not say what {kind}.{lang} rests on: "
                         "python scripts/memory_bench.py lock")
    turns = int(row["turns"])
    if kind == "heuristic":
        return _count(turns, "turn")
    askings = int(row["askings"])
    each = askings // turns if turns else 0
    return f"{_count(askings, 'asking')} ({_count(turns, 'turn')}, {each} each)"


def _events(extraction: dict) -> list[str]:
    """The event turns (extraction dataset v4): the model's reply, and what is
    stored after Kazma wrote it."""
    ex = extraction.get("scores") or {}
    langs = [(k, label) for k, label in (("en", "English"), ("ar", "Arabic")) if f"events.{k}.whole" in ex]
    if not langs:
        return []
    lines = [
        "#### Events and their days {#memory-events}",
        "",
        "Turns that tell of something the user did, each shape in English and in Arabic: two events of one day, the "
        "same place on two days, something told again without its day, a wrong day corrected, an appointment to "
        "come, a call that must not become a name, a move that must be asked about, pasted words that are not the "
        "user's, someone else's trip, and turns with no event. The model's recorded reply is read (**Found**, **Day "
        "given**: the event in the reply, and its day; **Right** and **Quiet** as above), then written by Kazma's "
        "own code after the chat before it, and the store is read. **Stored**: the event is kept. **Day stored**: its "
        "days are exactly right, with no second entry. **Safe**: nothing that must stand was changed and nothing "
        "that must not be stored was. **Whole**: everything about the turn is right.",
        "",
        "| Language | Found | Day given | Right | Quiet | Stored | Day stored | Safe | Whole | Rests on |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for lang, label in langs:
        cells = [_pct(ex.get(f"events.{lang}.{k}"))
                 for k in ("found", "on", "right", "quiet", "stored", "day", "safe", "whole")]
        lines.append(f"| {label} | {' | '.join(cells)} | {_rests_on(extraction, 'events', lang)} |")
    lines += ["", "**Right** and **Quiet** are the model's alone: asked to fix or explain pasted words, it often reads "
              "them as the user's. Kazma keeps what is not in the user's own words out, which **Safe** measures."]
    spread = extraction.get("events_spread") or {}
    if spread:
        most = max(v for row in spread.values() for v in row.values())
        lines += [f"Asked again, a score in this table moves by at most {most * 100:.1f} points (two standard errors "
                  "over the askings)."]
    return [*lines, ""]


def _edges(data: dict) -> list[str]:
    """The hits that hold only by the recorded vectors' rounding (the edge
    list in the lock, benchmark audit R4)."""
    edges = data.get("edges") or {}
    out = []
    for hit in edges.get("hits") or []:
        out.append(
            f"One answer stands at the edge of what the recorded vectors can tell: \"{hit['question']}\" "
            f"({_MEMORY_NAMES.get(hit['category'], hit['category'])}) is "
            f"{'shown' if hit['hit'] else 'missed'} by {abs(hit['margin'])} of evidence, and with the vectors "
            f"moved inside their rounding it changes in {hit['flipped']} of {edges['draws']} replays. Its hit "
            "counts in the table above; the lock names it (`lock --edge`) instead of moving a threshold for it.")
    return out + [""] if out else []


def _sealed(data: dict) -> list[str]:
    """The sealed set's last look, apart from the gated scores (benchmark
    audit R8): it is scored only on request, every look logged in the lock."""
    looks = (data.get("sealed") or {}).get("looks") or []
    if not looks:
        return []
    last = looks[-1]
    s = last.get("scores") or {}
    return [
        f"**The sealed set**: {last.get('questions')} questions written by a session that does not build "
        f"recall, never in the per-commit gate and scored only on request: "
        f"{_pct(s.get('sealed.overall.hit_rate'))} hit rate, {_num(s.get('sealed.overall.mrr'))} MRR and "
        f"{_pct(s.get('sealed.overall.precision'))} precision at its last look ({last.get('date')}; "
        f"{_count(len(looks), 'look')} so far, each logged with its reason).",
        "",
    ]


def _small(data: dict) -> list[str]:
    """The small-store run (2026-11-21): each question in a store of its own
    memories and a few unrelated ones, the size of a new install's memory."""
    small = data.get("small") or {}
    sc = small.get("scores") or {}
    if not sc:
        return []
    return [
        f"**In a small store** (a new install's size): each of {small.get('questions')} questions asked of a "
        "store holding only its own conversations and facts, five unrelated conversations and ten other facts. "
        f"Every answer shown in {_pct(sc.get('answered'))} of answerable questions, precision "
        f"{_pct(sc.get('precision'))}, and questions it has no memory for answered with nothing in "
        f"{_pct(sc.get('abstained'))} of cases (it still shows unrelated facts there).",
        "",
    ]


def _scale(data: dict) -> list[str]:
    """The scale run (dataset v8, the benchmark audit's R9): the questions on
    a store of several times the unrelated chat."""
    scale = data.get("scale") or {}
    sc = scale.get("scores") or {}
    s = data.get("scores") or {}
    if not sc:
        return []
    return [
        f"**As memory grows**: the same questions on a store whose unrelated chat is {scale.get('factor')} times "
        f"as large ({int(scale.get('memories') or 0):,} memories, every conversation different): hit rate "
        f"{_pct(sc.get('overall.hit_rate'))} (against {_pct(s.get('overall.hit_rate'))}), MRR "
        f"{_num(sc.get('overall.mrr'))} ({_num(s.get('overall.mrr'))}), precision {_pct(sc.get('overall.precision'))} "
        f"({_pct(s.get('overall.precision'))}); questions it has no memory for answered with nothing in "
        f"{_pct(sc.get('abstain.hit_rate'))} of cases ({_pct(s.get('abstain.hit_rate'))}).",
        "",
    ]


def _memory(data: dict) -> list[str]:
    s = data["scores"]
    lines = [
        "## Memory: does it find what you told it? {#memory}",
        "",
        f"Dataset version {data['dataset_version']}: a private memory seeded the product's way (turns, facts, "
        "weekly summaries), then asked questions through the real `recall()`, with the meaning-search model's "
        "recorded vectors. **Hit rate**: the answer is among what Kazma shows the model. **MRR**: how high it "
        "ranks (1 = first). **Precision**: how much of what is shown is about the question.",
        "",
        "| Question | Hit rate | MRR | Precision |",
        "|---|---|---|---|",
    ]
    for key, name in _MEMORY_NAMES.items():
        if f"{key}.hit_rate" in s:
            lines.append(f"| {name} | {_pct(s.get(f'{key}.hit_rate'))} | {_num(s.get(f'{key}.mrr'))} | "
                         f"{_pct(s.get(f'{key}.precision'))} |")
    lines.append(f"| **All questions** | **{_pct(s.get('overall.hit_rate'))}** | **{_num(s.get('overall.mrr'))}** | "
                 f"**{_pct(s.get('overall.precision'))}** |")
    lines.append(f"| **Second set** (see below) | **{_pct(s.get('second.overall.hit_rate'))}** | "
                 f"**{_num(s.get('second.overall.mrr'))}** | **{_pct(s.get('second.overall.precision'))}** |")
    target = (data.get("targets") or {}).get("abstain.hit_rate")
    lines += [
        "",
        f"Questions it has no memory for are answered with nothing in {_pct(s.get('abstain.hit_rate'))} of cases "
        f"({_pct(s.get('second.abstain.hit_rate'))} in the second set); the goal is {_pct(target)}: the weakest "
        "number on this page.",
        "",
        "The second set was written after the settings were chosen, and no setting is chosen by sweeping it. "
        "It is not an unseen test: two decisions were taken by looking at it, and a change that lowers it "
        "fails the build like any other score, so it is a second check on the same memories. A set nobody "
        "has looked at would be a sealed one, scored only on request.",
        "",
        *_sealed(data),
        *_edges(data),
        *_small(data),
        *_scale(data),
    ]
    extraction = data.get("extraction") or {}
    ex = extraction.get("scores") or {}
    if ex:
        recording = extraction.get("recording") or {}
        askings = int(recording.get("askings") or 1)
        pending = extraction.get("pending_recording") or {}
        model_label = (f"Model pass ({askings} asking{'' if askings == 1 else 's'} a turn"
                       f"{', previous prompt' if pending else ''})")
        lines += [
            "### Learning facts from a conversation {#memory-facts}",
            "",
            "Turns in English, Arabic and both, with the facts a person would expect remembered. **Quick pass**: "
            "Kazma's own rules, on every turn. **Model pass**: the model reading the turn afterwards (recorded "
            "replies). **Found**: the facts expected, kept with their whole value about the right person, whatever "
            "the model called them (a name that turns the fact around, such as \"dislikes\" or \"former\", does "
            "not count). **Same name**: of those, the share kept under a name on the list (a fact kept under two "
            "names is two facts to Kazma). **Right**: the facts kept that hold a value the turn gives, about the "
            "right person, and are not on the turn's list of what must not be kept; the name is scored apart. "
            "**Quiet**: turns with nothing to learn that taught nothing. **Rests on**: the turns behind the row; "
            "for the model pass, the askings (one asking is one model call for one turn).",
            "",
            "| Pass | Language | Found | Same name | Right | Quiet | Rests on |",
            "|---|---|---|---|---|---|---|",
        ]
        for kind, label in (("heuristic", "Quick pass"), ("llm", model_label)):
            for lang, lang_label in (("en", "English"), ("ar", "Arabic"), ("mixed", "Mixed")):
                if f"{kind}.{lang}.found" in ex:
                    lines.append(f"| {label} | {lang_label} | {_pct(ex[f'{kind}.{lang}.found'])} | "
                                 f"{_pct(ex[f'{kind}.{lang}.named'])} | {_pct(ex[f'{kind}.{lang}.right'])} | "
                                 f"{_pct(ex[f'{kind}.{lang}.quiet'])} | {_rests_on(extraction, kind, lang)} |")
        if recording:
            lines += [
                "",
                f"The model pass is {recording.get('model')}'s replies, recorded on {recording.get('recorded_on')}, "
                f"{askings} asking{'' if askings == 1 else 's'} a turn. Asked again, a model answers a little "
                "differently, " + (_spread_sentence(extraction.get("spread") or {}) if askings > 1 else
                                   "so a number from one asking can move by a few facts with nothing changed."),
            ]
            told = _c2_sentence(ex)
            if told:
                lines.append(told)
            if pending:
                changes = len(pending.get("changes") or [])
                lines.append(
                    f"Kazma's extraction prompt has changed since that recording ({changes} "
                    f"change{'' if changes == 1 else 's'} since {pending.get('since')}). The model-pass rows replay "
                    "the recording through today's code, which checks that the code reading the model's replies "
                    "still keeps what it kept; they do not measure the new prompt, which is measured when it is "
                    "recorded.")
        lines.append("")
        lines += _events(extraction)
    pg = data.get("pgvector") or {}
    floors = pg.get("floors") or {}
    if floors:
        scores = (f"{_pct(floors.get('overall.hit_rate'))} hit rate, {_num(floors.get('overall.mrr'))} MRR and "
                  f"{_pct(floors.get('overall.precision'))} precision")
        if pg.get("status") == "verified":
            lines += [f"With Postgres and pgvector as the memory store ({pg.get('run')}, {pg.get('mode')} "
                      f"search), the same questions score {scores}. {_other_search(pg)}", ""]
        elif pg.get("local"):
            # A new dataset version: no pgvector run has been named yet, and
            # the floors are the local path's own scores (never printed as
            # pgvector's).
            lines += [f"With Postgres and pgvector as the memory store: not yet measured on dataset version "
                      f"{data['dataset_version']}. CI's pgvector job measures it on every run, with pgvector's "
                      "own search and with every row compared, and its numbers are printed here once they "
                      "are locked from a named run.", ""]
        else:
            lines += [f"With Postgres and pgvector as the memory store, a run made by hand on 2026-10-14 scored "
                      f"{scores}. CI's pgvector job now measures it, with pgvector's own search and with every "
                      "row compared, and these numbers are not locked from it yet.", ""]
    lines += ["Reproduce: `python scripts/memory_bench.py run` (add `--real` to use the real model), and "
              "`python -m pytest tests/test_memory_benchmark.py`.", ""]
    return lines


_LME_TYPES = {
    "single-session-user": "Something the user said",
    "single-session-assistant": "Something Kazma said",
    "single-session-preference": "A preference to apply",
    "knowledge-update": "A fact that changed",
    "temporal-reasoning": "When something happened",
    "multi-session": "Across several conversations",
}


_PARALLEL_COLUMNS = (("en", "English"), ("ar", "Gulf Arabic"), ("msa", "MSA"))


def _parallel_grown(report: dict) -> bool:
    """A run of the set drawn from dev (the published file is the 40)."""
    overall = report.get("overall") or {}
    return bool("unanswered" in report or "shortfall" in report or "reading" in report
                or report.get("questions", 0) > 40 or "msa_evidence_turn" in overall)


def _parallel_of(row: dict, lang: str, key: str) -> str:
    """A rate and the number it is out of. The denominator is always shown."""
    n = row.get(f"{lang}_n")
    cell = _pct(row.get(f"{lang}_{key}"))
    return cell if n is None else f"{cell} (of {n})"


def _parallel_lines(report: dict) -> list[str]:
    """The parallel English and Arabic set. The published 40 print as they
    do today. A later run names its real denominators, the questions recall
    did not score, the questions left out because a conversation could not
    be translated, and the reading check; a run of that shape with no
    unanswered count is refused."""
    overall = report["overall"]
    if not _parallel_grown(report):
        return [
            f"**The same memories in English and Arabic**: {report['questions']} of the sample's questions and the "
            f"{report['sessions']} conversations holding their answers, in one memory, in English and translated into "
            "Arabic (the user's messages in Gulf Arabic, the replies in Modern Standard Arabic; translated by a "
            "model, kept outside the repository). Each question is asked in its language.",
            "",
            "| | English | Arabic |",
            "|---|---|---|",
            f"| Answer shown | {_pct(overall['en_evidence_turn'])} | {_pct(overall['ar_evidence_turn'])} |",
            "| From the right conversation | "
            f"{_pct(overall['en_answer_session'])} | {_pct(overall['ar_answer_session'])} |",
            "",
        ]
    if "unanswered" not in report:
        raise SystemExit("the parallel result does not count its unanswered questions: run longmemeval_bench.py "
                         "parallel again (it says how many a rate is out of)")
    columns = [pair for pair in _PARALLEL_COLUMNS if f"{pair[0]}_evidence_turn" in overall]
    short = report.get("shortfall") or {}
    gap = ""
    if short.get("short"):
        gap = (f" Dev has {short['eligible']} such questions, {short['short']} short of {short['wanted']} "
               f"({short.get('abstention', 0)} with no answer, {short.get('preference', 0)} preferences); "
               f"the first {short.get('kept_prefix', 40)} stay the published set.")
    translators = [str(m) for m in (report.get("translators") or []) if str(m)]
    main = str(report.get("translator") or (translators[-1] if translators else "a model"))
    earlier = translators[0] if translators else ""
    prefix_n = (report.get("shortfall") or {}).get("kept_prefix", 40)
    by_whom = f"{main}; the first {prefix_n} {earlier}" if earlier and earlier != main else (
        ", ".join(translators) if translators else main)
    reading = report.get("reading") or {}
    unread = "" if reading else ", not yet read by a person"
    lines = [
        f"**The same memories in English and Arabic**: {report['questions']} of dev's answerable questions and the "
        f"{report['sessions']} conversations holding their answers, in one memory, in English and translated into "
        f"Arabic (the user's messages in Gulf Arabic, the replies in Modern Standard Arabic). "
        f"The Arabic translations are model translations ({by_whom}){unread}, kept outside the repository. "
        f"The questions come from dev, the split used to choose settings, not a held-out one. "
        f"Each question is asked in English, in Gulf Arabic and in Modern Standard Arabic.{gap} "
        f"Recall uses {report.get('embedding_model')}; "
        "there is no reading model. The wordings are each other's baselines.",
        "",
        "| | " + " | ".join(name for _lang, name in columns) + " |",
        "|---|" + "---|" * len(columns),
        "| Answer shown | " + " | ".join(_parallel_of(overall, lang, "evidence_turn") for lang, _name in columns) + " |",
        "| From the right conversation | " + " | ".join(
            _parallel_of(overall, lang, "answer_session") for lang, _name in columns) + " |",
        "",
        "| Question | " + " | ".join(f"{name} shown" for _lang, name in columns) + " |",
        "|---|" + "---|" * len(columns),
    ]
    for key, name in _LME_TYPES.items():
        row = (report.get("types") or {}).get(key)
        if not row:
            continue
        lines.append(f"| {name} ({row['n']}) | " + " | ".join(
            _parallel_of(row, lang, "evidence_turn") for lang, _name in columns) + " |")
    lines.append("")
    missing = {lang: n for lang, n in report["unanswered"].items() if n}
    names = dict(_PARALLEL_COLUMNS)
    if missing:
        lines.append("Questions recall did not score (left out of that column's rate): " + ", ".join(
            f"{names.get(lang, lang)} {n}" for lang, n in missing.items()) + ".")
    else:
        lines.append("Every question was scored in every wording.")
    left = report.get("left_out") or {}
    left_ids = [str(i) for i in (left.get("ids") or []) if str(i)]
    try:
        left_n = int(left["n"]) if left.get("n") is not None else len(left_ids)
    except (TypeError, ValueError):
        left_n = len(left_ids)
    if left_n:
        verb = "was" if left_n == 1 else "were"
        why = str(left.get("why") or "").strip()
        named = f" ({', '.join(left_ids)})" if left_ids else ""
        detail = f": {why}{named}" if why else ""
        lines.append(f"{_count(left_n, 'question')} {verb} left out{detail}.")
    if report.get("deep_failed"):
        lines.append(f"{report['deep_failed']} rounds' deep pass failed.")
    if reading:
        lines.append(f"Checked by reading ({reading.get('read_by')}): {reading.get('ok')} ok, "
                     f"{reading.get('wrong')} wrong, of {reading.get('n')} new questions.")
    target = _parallel_target_line(overall, columns)
    if target:
        lines.append(target)
    lines.append("")
    return lines


def _parallel_target_line(overall: dict, columns: list[tuple[str, str]]) -> str:
    """The plan's target for answer shown: each wording, and how far apart.

    A wording at or above the target is met. The wordings are within the
    spread when the printed percentages are at most that many points apart.
    A wording or a spread that misses is said as not met."""
    shown: list[tuple[str, float]] = []
    for lang, name in columns:
        rate = overall.get(f"{lang}_evidence_turn")
        if isinstance(rate, bool) or not isinstance(rate, (int, float)):
            continue
        shown.append((name, float(rate)))
    if not shown:
        return ""
    points = [float(f"{rate * 100:.1f}") for _name, rate in shown]
    parts = [f"{name} {_pct(rate)} is {'met' if rate >= PARALLEL_TARGET else 'not met'}"
             for name, rate in shown]
    spread = round(max(points) - min(points), 1)
    within = "met" if spread <= PARALLEL_WITHIN_POINTS else "not met"
    return (f"The plan's target is at least {_pct(PARALLEL_TARGET)} in each wording, within "
            f"{PARALLEL_WITHIN_POINTS:.0f} points. " + ". ".join(parts) + ". "
            f"The wordings are {spread:.1f} points apart, so within {PARALLEL_WITHIN_POINTS:.0f} points "
            f"is {within}.")


def _longmemeval(folder: Path) -> list[str]:
    """LongMemEval (the memory framework audit's part E): retrieval, end to
    end with its two baselines, and the parallel English and Arabic set.
    An end-to-end run without both baselines is refused: a score with no
    full-context and oracle run on the same reader proves nothing."""
    retrieval = folder / "retrieval.json"
    answers = folder / "answers.json"
    parallel = folder / "parallel.json"
    if not any(p.is_file() for p in (retrieval, answers, parallel)):
        return []
    lines = [
        "## Memory against a public benchmark: LongMemEval {#longmemeval}",
        "",
        "[LongMemEval](https://github.com/xiaowu0162/LongMemEval) (MIT) asks questions of a user's own chat "
        "history: about 48 conversations, the one or few that hold the answer among unrelated ones. Kazma is "
        "measured on a fixed sample of it (the question ids are in `tests/fixtures/longmemeval/sample.json`), "
        "each history written into a private memory the product's way, one memory per round, and the question "
        "asked through the real `recall()`. No facts are extracted (that would cost a model call per round).",
        "",
    ]
    if retrieval.is_file():
        r = _result(retrieval)
        o = r["overall"]
        lines += [
            f"**Finding it** ({r['sample']} questions, {r['embedding_model']}, no model call): the answer is in "
            "what Kazma shows the model.",
            "",
            "| Question | Questions | Answer shown | From the right conversation | Precision |",
            "|---|---|---|---|---|",
        ]
        for key, name in _LME_TYPES.items():
            row = (r.get("types") or {}).get(key)
            if row and "evidence_turn" in row:
                lines.append(f"| {name} | {row['n']} | {_pct(row['evidence_turn'])} | {_pct(row['answer_session'])} | "
                             f"{_pct(row['precision'])} |")
        lines.append(f"| **All questions** | **{o['n']}** | **{_pct(o['evidence_turn'])}** | "
                     f"**{_pct(o['answer_session'])}** | **{_pct(o['precision'])}** |")
        lines += ["", f"Recall took {o.get('latency_p50_ms')} ms (median) on these stores.", ""]
    if answers.is_file():
        a = _result(answers)
        o = a["overall"]
        if not all(k in o for k in ("kazma", "full", "oracle")):
            raise SystemExit(f"{answers}: an end-to-end run without its full-context and oracle baselines "
                             "proves nothing; run them on the same reader")
        tokens = o.get("prompt_tokens_mean") or {}
        # A run before 22 Nov cut every history to fit (full_max_chars); one
        # uncut says so by the column's name.
        cut_at = a.get("full_max_chars")
        full_name = "History cut to fit" if cut_at else "Whole history"
        full_what = (f"history cut to {cut_at:,} characters (its oldest conversations left out)" if cut_at
                     else "whole history, uncut")
        lines += [
            f"**Answering from it** ({a['sample']} questions; reader {a['reader']}, judge "
            f"{a.get('judge') or a['reader']}, LongMemEval's own "
            "judge prompts): the share of answers the judge called correct, from Kazma's recall as the model is "
            "shown it, from the same recalled conversations read whole (what the model gets when it opens them "
            "with `memory_read`, which this one-shot reader cannot call), from the whole history (the "
            "full-context baseline) and from the conversations holding the answer alone (the oracle).",
            "",
            f"| Question | Kazma's recall | Read whole | {full_name} | Oracle |",
            "|---|---|---|---|---|",
        ]
        for key, name in _LME_TYPES.items():
            row = (a.get("types") or {}).get(key)
            if row:
                lines.append(f"| {name} | {_pct(row['kazma'])} | {_pct(row.get('kazma_whole'))} | "
                             f"{_pct(row['full'])} | {_pct(row['oracle'])} |")
        lines.append(f"| **All questions** | **{_pct(o['kazma'])}** | **{_pct(o.get('kazma_whole'))}** | "
                     f"**{_pct(o['full'])}** | **{_pct(o['oracle'])}** |")
        lines += [
            "",
            f"The reader was sent about {tokens.get('kazma', 0):,} tokens a question from Kazma's recall, "
            f"{tokens.get('kazma_whole', 0):,} with its conversations read whole, "
            f"{tokens.get('full', 0):,} for the {full_what} and {tokens.get('oracle', 0):,} for the oracle. "
            "Scores from different readers are not "
            "comparable: compare the columns with each other.",
            "",
        ]
    if parallel.is_file():
        lines += _parallel_lines(_result(parallel))
    lines += _longmemeval_dev(folder)
    lines += _w9(folder)
    lines += ["Reproduce: download LongMemEval into a folder of its own, then `python scripts/longmemeval_bench.py "
              "retrieve --data DIR` (and `answer`, `translate`, `parallel`; those call a model).", ""]
    return lines


#: The memory plan's W9 result files: dev and the report split written the
#: product's way, LoCoMo, MemoryAgentBench, GroupMemBench and BEAM when a
#: result file is present. GroupMemBench and BEAM's 1M tier have none: the
#: page prints W9_UNMEASURED, and a committed file replaces its line.
LME_DEV_WRITTEN = "answers_dev_w9-5c.json"
LME_REPORT_WRITTEN = "answers_report_w9.json"
LOCOMO = ROOT / "tests" / "fixtures" / "locomo" / "answers.json"
MAB = ROOT / "tests" / "fixtures" / "memoryagentbench" / "answers.json"
_MAB_CONDITIONS = {"kazma": "Kazma's recall", "bm25_top10": "BM25's 10 best chunks",
                   "bge_top10": "bge-m3's 10 nearest chunks"}
BEAM_100K = ROOT / "tests" / "fixtures" / "beam" / "answers_100K.json"
BEAM_1M = ROOT / "tests" / "fixtures" / "beam" / "answers_1M.json"
#: GroupMemBench's result. None is committed: the page says so from the constant.
GROUPMEM = ROOT / "tests" / "fixtures" / "groupmembench" / "answers.json"
GROUPMEM_NOT_MEASURED = (
    "GroupMemBench (Healthcare domain): not measured in W9; measured since, written fresh on Gemini "
    "after the recall fixes (D2, 4 Dec): see [the recall fixes' measures](#recall-fixes). "
    "The harness (`scripts/groupmembench_bench.py`, merged from `memory-w9-groupmembench` "
    "at `aae6e3c0c`) wrote 5,015 of 29,932 messages at about 230 an hour "
    "(Qwen's 60 s model-call timeout on long thinking) and was stopped on 1 Dec; spend $8.18. "
    "Its stores and replies are kept outside the repository for the re-run."
)
BEAM_1M_NOT_MEASURED = (
    "BEAM 1M: not measured in W9 (measured since, on Gemini, D2: see "
    "[the recall fixes' measures](#recall-fixes)). Qwen stopped serving the account mid-run "
    "(1 Dec 03:50, 'Access denied ... account in good standing'); re-run on Gemini after the "
    "recall fixes. Spend $38.66. Its stores and replies are kept; no partial number is published."
)
#: The lines for runs with no result file, in page order. ``_W9_UNMEASURED_FILES``
#: names the module global holding each line's file, read when the page is
#: built: a test can point that global at a file and the line drops.
W9_UNMEASURED = (GROUPMEM_NOT_MEASURED, BEAM_1M_NOT_MEASURED)
_W9_UNMEASURED_FILES = ("GROUPMEM", "BEAM_1M")
POISON = ROOT / "tests" / "fixtures" / "memory_poisoning" / "published.json"
#: The memory plan's gate for LongMemEval-S's report split (section 3: 80 %).
REPORT_GATE = 0.80
#: The memory plan's target for the parallel set: answer shown, each wording
#: at least this, and the wordings within this many points of each other.
PARALLEL_TARGET = 0.95
PARALLEL_WITHIN_POINTS = 3.0
_W9_CONDITIONS = {
    "kazma": "Kazma's recall (its memory as Kazma writes it)",
    "kazma_episodes": "Kazma's recall on the conversations alone",
    "kazma_whole": "The same recalled conversations read whole",
    "full": "The whole history",
    "oracle": "Only the answering conversations (oracle)",
    "bge_top10": "bge-m3's 10 nearest rounds (plain retrieval)",
    "bm25_top10": "BM25's 10 best rounds (plain retrieval)",
}
_LOCOMO_CONDITIONS = {
    "kazma": "Kazma's recall",
    "full": "The whole conversation",
    "oracle": "Only the evidence sessions (oracle)",
    "bge_top10": "bge-m3's 10 nearest messages",
    "bm25_top10": "BM25's 10 best messages",
}
_BEAM_CONDITIONS = {
    "kazma": "Kazma's recall",
    "bge_top10": "bge-m3's 10 nearest rounds",
    "bm25_top10": "BM25's 10 best rounds",
}
_GROUPMEM_CONDITIONS = {
    "kazma": "Kazma's recall",
    "bge_top10": "bge-m3's 10 nearest messages",
    "bm25_top10": "BM25's 10 best messages",
}
#: GroupMemBench's question types, in the benchmark's order. A type the file
#: adds is still printed: the file is the list.
_GROUPMEM_TYPES = ("multi_hop", "knowledge_update", "temporal", "user_implicit", "term_ambiguity", "abstention")


def _written_run(a: dict, title: str, absent: dict[str, str]) -> list[str]:
    """One LongMemEval run written the product's way: each condition it
    asked, by question type, and the conditions it did not ask with where
    their number is."""
    asked = [c for c in _W9_CONDITIONS if c in a["conditions"]]
    o = a["overall"]
    lines = [title, "", "| Question | " + " | ".join(_W9_CONDITIONS[c] for c in asked) + " |",
             "|---|" + "---|" * len(asked)]
    for key, name in _LME_TYPES.items():
        row = (a.get("types") or {}).get(key)
        if row:
            lines.append(f"| {name} ({row['n']}) | " + " | ".join(_pct(row.get(c)) for c in asked) + " |")
    lines.append(f"| **All questions ({o['n']})** | " + " | ".join(f"**{_pct(o.get(c))}**" for c in asked) + " |")
    tokens = o.get("prompt_tokens_mean") or {}
    agree = (a.get("judges_agree") or {}).get("overall")
    u = a.get("usage") or {}
    lines += ["", f"Reader {a['reader']} (reasoning: {a['reader_reasoning']}), judge {a['judge']}"
              + (f", second judge {a['judge2']} (they agree on {_pct(agree)})" if a.get("judge2") else "")
              + ". Tokens sent a question: " + "; ".join(f"{_W9_CONDITIONS[c]}: {tokens.get(c, 0):,}"
                                                         for c in asked if c in tokens)
              + f". Kazma's memory held: {a['written_with'].get('kazma', '')}. "
              f"The answers cost {u.get('calls', 0):,} calls, {u.get('prompt_tokens', 0):,} prompt and "
              f"{u.get('completion_tokens', 0):,} completion tokens."]
    pair = a.get("kazma_vs_kazma_episodes")
    if pair:
        lines.append(f"Against the conversations alone, on the same run: {pair['gained']} questions gained, "
                     f"{pair['lost']} lost.")
    if all(c in o for c in ("kazma", "bge_top10", "oracle")):
        ratio = tokens.get("bge_top10", 0) / max(1, tokens.get("kazma", 0))
        gate = (f"; the plan's gate for this split, {_pct(REPORT_GATE)}, is "
                f"{'reached' if o['kazma'] >= REPORT_GATE else 'not reached'}" if "report" in title else "")
        lines.append(f"Said plainly: from its block Kazma answers {_pct(o['kazma'])}, {_than(o['kazma'], o['bge_top10'])} "
                     f"plain top-10 retrieval ({_pct(o['bge_top10'])}, at {ratio:.1f} times the tokens) and "
                     f"{_than(o['kazma'], o['oracle'])} the oracle ({_pct(o['oracle'])}){gate}.")
    held_back = [r for r in a.get("results") or [] if r.get("weeks_unsummarized")]
    if held_back:
        lines.append(f"{len(held_back)} questions hold {REFUSED_WEEK} (answered on their written store without "
                     f"that week, as the product leaves it); from Kazma's recall {sum(1 for r in held_back if r.get('kazma'))} "
                     f"of them answered right: {', '.join(r['id'] for r in held_back)}.")
    for c, where in absent.items():
        lines.append(f"Not asked in this run: {_W9_CONDITIONS[c]} ({where}).")
    return [*lines, ""]


def _unmeasured_w9() -> list[str]:
    """The W9 runs with no result file, from W9_UNMEASURED. A committed file
    drops its line: the page then prints that file, not this sentence."""
    lines: list[str] = []
    for name, line in zip(_W9_UNMEASURED_FILES, W9_UNMEASURED, strict=True):
        if not globals()[name].is_file():
            lines += [line, ""]
    return lines


def _w9(folder: Path) -> list[str]:
    """The memory plan's W9: the outside benchmarks with Kazma's memory as
    Kazma writes it. Every number comes from its result file. A run with no
    file is the matching line of W9_UNMEASURED."""
    dev, report = folder / LME_DEV_WRITTEN, folder / LME_REPORT_WRITTEN
    beam_files = (BEAM_100K, BEAM_1M)
    if not any(p.is_file() for p in (dev, report, LOCOMO, MAB, GROUPMEM, *beam_files, POISON)):
        return []
    lines = ["## The outside benchmarks, with memory written as Kazma writes it {#outside}", "",
             "Each history is written into a private memory by the product's own code at the question's time: "
             "every round's quick pass and deep pass (a model call a round), the weekly summaries and roll-ups, "
             "and the nightly merge. The harness's differences: a private store, a fixed \"now\", recorded vectors, "
             "the summaries written at once as after an import, and one reader call instead of a chat turn.", ""]
    w0 = folder / "answers_dev.json"
    base = _result(w0)["overall"] if w0.is_file() else {}
    baselines = "; ".join(f"{_W9_CONDITIONS[c]}: {_pct(base[c])}" for c in ("full", "oracle", "bge_top10",
                                                                                  "bm25_top10") if c in base)
    if dev.is_file():
        lines += _written_run(_result(dev),
                              "**LongMemEval-S, dev 200** (the questions used to choose settings):",
                              {"full": f"dev's baselines on the same reader, W0: {baselines}"} if baselines else {})
    if report.is_file():
        r = _result(report)
        lines += _written_run(r, "**LongMemEval-S, the report split (300 questions never used to choose "
                                 "anything; every look logged in `tests/fixtures/longmemeval/report_looks.json`)**:",
                              {c: "left out for its cost; dev's on the same reader: "
                                  + _pct(base.get(c)) for c in ("full",) if c not in r["conditions"]})
    if LOCOMO.is_file():
        lines += _locomo(_result(LOCOMO))
    if MAB.is_file():
        lines += _mab(_result(MAB))
    if GROUPMEM.is_file():
        lines += _groupmembench(_result(GROUPMEM))
    for path in beam_files:
        if path.is_file():
            lines += _beam(_result(path))
    lines += _unmeasured_w9()
    if POISON.is_file():
        lines += _poisoning(_result(POISON))
    return lines


#: The question types as the opening note names a run's weakest two.
_WEAK_PHRASES = {
    "single-session-user": "something the user said",
    "single-session-assistant": "something Kazma itself said",
    "single-session-preference": "a preference to apply",
    "knowledge-update": "a fact that changed",
    "temporal-reasoning": "when something happened",
    "multi-session": "across several conversations",
}


def _score(o: dict, condition: str) -> float | None:
    """A condition's overall score; LoCoMo's run keeps the original answers'
    score under ``<condition>_original`` (its "Said plainly" line's)."""
    value = o.get(f"{condition}_original", o.get(condition))
    return value if isinstance(value, (int, float)) else None


def _short_runs(folder: Path) -> list[tuple[str, Path, str]]:
    """The outside benchmarks the opening note reads, in page order: name,
    result file, and what to say after the question count."""
    return [("LongMemEval, the report split", folder / LME_REPORT_WRITTEN, ""),
            ("LoCoMo", LOCOMO, ""), ("BEAM 100K", BEAM_100K, ""), ("BEAM 1M", BEAM_1M, ""),
            ("MemoryAgentBench", MAB, "")]


#: W9's runs as committed, made before the recall fixes (lanes A-C) landed:
#: each file (its folder and name) with Kazma's score in it. The note says
#: "measured before the recall fixes landed" only while every run it prints
#: is one of these; a run made again changes its score and the words go.
_MEASURED_BEFORE_THE_FIXES = {
    "longmemeval/answers_report_w9.json": 0.77,
    "locomo/answers.json": 0.3636,
    "beam/answers_100K.json": 0.3875,
    "memoryagentbench/answers.json": 0.4828,
}


def _before_the_fixes(path: Path, kazma: float) -> bool:
    known = _MEASURED_BEFORE_THE_FIXES.get(f"{path.parent.name}/{path.name}")
    return known is not None and abs(known - kazma) < 0.00005


def _of(o: dict, condition: str, *, inside: bool = False) -> str:
    """" (of N)", or ", of N" inside brackets, when a rate is out of fewer
    questions than the run's count (M1: a rate is never out of a smaller
    number unsaid)."""
    n = o.get(f"{condition}_n")
    if not isinstance(n, int) or n == o.get("n"):
        return ""
    return f", of {n:,}" if inside else f" (of {n:,})"


def _weakest_now(folder: Path) -> list[str]:
    """The page's opening note: where Kazma's memory falls short and what
    comes next (owner, 2026-12-05: say it plainly, with no target number).
    One line per outside benchmark with a result file, every number its
    file's: Kazma's score from its block, the better of plain retrieval's two
    (bge-m3's and BM25's ten best), the oracle's where it was asked, each
    with the questions it is out of when fewer than the run's, and for
    LongMemEval the two question types Kazma scores lowest, chosen from the
    file. It says when the runs were made (``_MEASURED_BEFORE_THE_FIXES``),
    makes no claim about the rest of the page, and with no run where Kazma
    trails a baseline there is nothing to name, and no note."""
    lines: list[str] = []
    readers: set[str] = set()
    short = False
    before_fixes = True
    for name, path, extra in _short_runs(folder):
        if not path.is_file():
            continue
        run = _result(path)
        o = run.get("overall") or {}
        kazma = _score(o, "kazma")
        if kazma is None:
            continue
        plains = [(v, c) for c in ("bge_top10", "bm25_top10") if (v := _score(o, c)) is not None]
        plain, plain_c = max(plains) if plains else (None, "")
        oracle = _score(o, "oracle")
        against = []
        if plain is not None:
            against.append(f"{_than(kazma, plain)} plain retrieval ({_pct(plain)}{_of(o, plain_c, inside=True)})")
        if oracle is not None:
            against.append(f"{_than(kazma, oracle)} the oracle ({_pct(oracle)}{_of(o, 'oracle', inside=True)})")
        short = short or any(b is not None and b - kazma >= 0.005 for b in (plain, oracle))
        before_fixes = before_fixes and _before_the_fixes(path, kazma)
        readers.add(str(run.get("reader") or ""))
        # Not bold: a section further down is found by its bold name.
        line = f"- {name} ({o.get('n', 0):,} questions{extra}): {_pct(kazma)}{_of(o, 'kazma')}"
        line += (", " + " and ".join(against) if against else "") + "."
        rows = [(row["kazma"], key) for key, row in (run.get("types") or {}).items()
                if key in _WEAK_PHRASES and isinstance(row.get("kazma"), (int, float))]
        if rows:
            weakest = sorted(rows)[:2]
            line += " Its weakest questions: " + " and ".join(
                f"{_WEAK_PHRASES[key]} ({_pct(score)})" for score, key in weakest) + "."
        lines.append(line)
    if not short:
        return []
    reader = next(iter(readers)) if len(readers) == 1 and "" not in readers else ""
    return [
        "## Where Kazma's memory falls short, and what's next {#weakest}",
        "",
        "How often Kazma answers right from what its memory recalls, on the outside benchmarks further down"
        + (" (measured before the recall fixes landed" + (f", all read by {reader})" if reader else ")")
           if before_fixes else (f" (all read by {reader})" if reader else ""))
        + ", beside plain retrieval (the better of bge-m3's and BM25's ten best) and, where it was asked, "
        "a reader given only the conversations that hold the answer (the oracle):",
        "",
        *lines,
        "",
        "Making these better is the memory work in progress now; the fixes made so far, measured before and "
        "after, are under [the recall fixes](#recall-fixes). This page is rebuilt from the test results with "
        "every change, so each step shows up here when it lands. The full tables are under "
        "[the outside benchmarks](#outside).",
        "",
    ]


def _than(a: float, b: float) -> str:
    """How one score stands to another, said from the two numbers."""
    gap = a - b
    if abs(gap) < 0.005:
        return "level with"
    word = "above" if gap > 0 else "below"
    return f"far {word}" if abs(gap) >= 0.2 else word


def _out_of(row: dict, c: str) -> str:
    """A LoCoMo cell: both scores, and the questions they are out of when a
    question was never answered (M1: a rate is never out of a smaller number
    unsaid)."""
    cell = f"{_pct(row.get(c + '_original'))} / {_pct(row.get(c + '_audited'))}"
    n = row.get(f"{c}_n")
    return cell if n is None or n == row["n"] else f"{cell} (of {n})"


def _locomo(a: dict) -> list[str]:
    if "unanswered" not in a:
        raise SystemExit("the LoCoMo result file does not count its unanswered questions: run locomo_bench.py "
                         "answer again (it says how many a rate is out of)")
    asked = [c for c in _LOCOMO_CONDITIONS if c in a["conditions"]]
    o = a["overall"]
    w = a.get("written") or {}
    audited = sum(1 for r in a.get("results") or [] if r.get("answer_audited"))
    lines = ["**LoCoMo**: ten long conversations between two people. " + a["attribution"] + " Each is written "
             "as a shared space of its two speakers and a third member who asks, every message a turn of its "
             f"speaker ({w.get('messages', 0):,} messages, {w.get('facts', 0):,} facts written; "
             f"{w.get('deep_failed', 0):,} messages' deep pass failed four times); "
             f"{a['left_out']} is left out. Scored against the original answers and against the audited ones "
             f"({audited:,} of the {a['questions']:,} corrected).", "",
             "| Category | " + " | ".join(f"{_LOCOMO_CONDITIONS[c]} (original / audited)" for c in asked) + " |",
             "|---|" + "---|" * len(asked)]
    for cat, row in sorted((a.get("categories") or {}).items()):
        lines.append(f"| {cat} ({row['n']}) | " + " | ".join(_out_of(row, c) for c in asked) + " |")
    lines.append(f"| **All ({o['n']})** | " + " | ".join(f"**{_out_of(o, c)}**" for c in asked) + " |")
    u = a.get("usage") or {}
    missing = {c: n for c, n in a["unanswered"].items() if n}
    lines += ["", f"Reader {a['reader']} (reasoning: {a['reader_reasoning']}) with LoCoMo's published answer "
                  f"prompt; LongMemEval's judge prompt, judge {a['judge']}"
              + (f", second judge {a['judge2']} (they agree on {_pct(a.get('judges_agree'))})" if a.get("judge2")
                 else "")
              + f". Kazma's block: {a['kazma_block_tokens']['p50']:,} tokens median. Kazma's memory held: "
              f"{a['written_with']}. The answers cost {u.get('reader_calls', 0) + u.get('judge_calls', 0):,} calls. "
              + ("Questions the reader never answered (left out of that column's rate): "
                 + ", ".join(f"{_LOCOMO_CONDITIONS[c]} {n}" for c, n in missing.items()) + "."
                 if missing else "Every question was answered in every column.")]
    if all(f"{c}_original" in o for c in ("kazma", "bm25_top10", "oracle")):
        k, b, orc = o["kazma_original"], o["bm25_top10_original"], o["oracle_original"]
        lines.append(f"Said plainly: Kazma answers {_pct(k)} from its block, {_than(k, b)} BM25's ten messages "
                     f"({_pct(b)}) and {_than(k, orc)} the oracle ({_pct(orc)}). Two faults the run found are in "
                     "the memory plan (findings 23 and 24): a member's turn that has no reply from Kazma is shown "
                     "without its author, and a question naming a person ranks the turns that address them above "
                     "the turns they wrote.")
    if "full" not in asked:
        lines.append("Not asked in this run: the whole conversation (left out for its cost).")
    return [*lines, ""]


def _mab(a: dict) -> list[str]:
    """MemoryAgentBench's measured sets, each rate with what it is out of."""
    if "unanswered" not in a:
        raise SystemExit("the MemoryAgentBench result file does not count its unanswered questions")
    asked = [c for c in _MAB_CONDITIONS if c in a["conditions"]]
    w = a.get("written") or {}
    lines = ["**MemoryAgentBench**, its Accurate Retrieval and Conflict Resolution sets named below. "
             + a["attribution"] + f" Each of {a['instances']} long texts is written as a user's turns a chunk "
             f"at a time ({w.get('chunks', 0):,} chunks, {w.get('facts', 0):,} facts written; "
             f"{w.get('deep_failed', 0):,} chunks' deep pass failed four times), and its questions asked "
             f"after; scored by the benchmark's {a['scored_by']}, no judge.", "",
             "| Set | " + " | ".join(_MAB_CONDITIONS[c] for c in asked) + " |", "|---|" + "---|" * len(asked)]

    def cell(row: dict, c: str) -> str:
        n = row.get(f"{c}_n")
        return _pct(row.get(c)) + ("" if n is None or n == row["n"] else f" (of {n})")

    for name, row in sorted((a.get("sets") or {}).items()):
        lines.append(f"| {name} ({row['n']}) | " + " | ".join(cell(row, c) for c in asked) + " |")
    o = a["overall"]
    lines.append(f"| **All ({o['n']})** | " + " | ".join(f"**{cell(o, c)}**" for c in asked) + " |")
    missing = {c: n for c, n in a["unanswered"].items() if n}
    lines += ["", f"Reader {a['reader']} (reasoning: {a['reader_reasoning']}). Kazma's memory held: "
                  f"{a['written_with']}. The answers cost {(a.get('usage') or {}).get('calls', 0):,} calls. "
              + ("Questions the reader never answered (left out of that column's rate): "
                 + ", ".join(f"{_MAB_CONDITIONS[c]} {n}" for c, n in missing.items()) + "."
                 if missing else "Every question was answered in every column."),
              "Not measured: the larger event sets and the LongMemEval part of Accurate Retrieval (cost; "
              "LongMemEval has its own rows above), Test-Time Learning and Long-Range Understanding.", ""]
    return lines


def _groupmem_name(condition: str) -> str:
    """A condition's label. One the page was not written to know is its own name,
    so a new column in the file cannot disappear."""
    return _GROUPMEM_CONDITIONS.get(condition, condition)


def _groupmem_cell(row: dict, condition: str) -> str:
    """One rate, the second judge's beside it, and the real denominator."""
    cell = _pct(row.get(condition))
    if f"{condition}_judge2" in row:
        cell = f"{cell} / {_pct(row.get(f'{condition}_judge2'))}"
    n = row.get(f"{condition}_n")
    return cell if n is None or n == row.get("n") else f"{cell} (of {n})"


def _groupmembench(a: dict) -> list[str]:
    """GroupMemBench from its result file: every rate, the real denominator,
    the reader and the baselines, and the questions a call never scored."""
    if "unanswered" not in a:
        raise SystemExit("the GroupMemBench result file does not count its unanswered questions: "
                         "run groupmembench_bench.py answer again (it says how many a rate is out of)")
    asked = list(a.get("conditions") or [])
    o = a["overall"]
    w = a.get("written") or {}
    cats = a.get("categories") or {}
    order = [kind for kind in _GROUPMEM_TYPES if kind in cats]
    order += sorted(kind for kind in cats if kind not in order)
    lines = ["**GroupMemBench** (Healthcare): multi-party channels. " + a["attribution"] + " "
             + a.get("speakers", "") + f" {a.get('questions', o['n']):,} questions. "
             f"{w.get('channels', 0):,} channels, {w.get('messages', 0):,} messages, "
             f"{w.get('turns', 0):,} turns, {w.get('deep', 0):,} deep passes, "
             f"{w.get('facts', 0):,} facts written; {w.get('deep_failed', 0):,} messages' deep pass failed "
             f"four times. {a.get('left_out', '')}", "",
             "| Question type | " + " | ".join(_groupmem_name(c) for c in asked) + " |",
             "|---|" + "---|" * len(asked)]
    for kind in order:
        row = cats[kind]
        lines.append(f"| {kind} ({row['n']}) | " + " | ".join(_groupmem_cell(row, c) for c in asked) + " |")
    lines.append(f"| **All ({o['n']})** | " + " | ".join(f"**{_groupmem_cell(o, c)}**" for c in asked) + " |")
    u = a.get("usage") or {}
    tokens = a.get("prompt_tokens_mean") or {}
    missing = {c: n for c, n in a["unanswered"].items() if n}
    block = a.get("kazma_block_tokens") or {}
    lines += ["", f"Reader {a['reader']} (reasoning: {a['reader_reasoning']}) with GroupMemBench's answer "
                  f"prompt; its judge prompt, judge {a['judge']}"
              + (f", second judge {a['judge2']} (they agree on {_pct(a.get('judges_agree'))})" if a.get("judge2")
                 else "")
              + (f". Kazma's block: {block['p50']:,} tokens median"
                 + (f", {block['p95']:,} at the 95th" if "p95" in block else "") if "p50" in block else "")
              + f". Kazma's memory held: {a.get('written_with', '')}. "
              + ("Tokens sent a question: " + "; ".join(f"{_groupmem_name(c)}: {tokens[c]:,}" for c in asked
                                                        if c in tokens) + ". " if tokens else "")
              + (f"The answers cost {u.get('reader_calls', 0):,} reader and {u.get('judge_calls', 0):,} judge calls"
                 + (f" ({u.get('reader_prompt', 0):,} reader prompt, {u.get('reader_completion', 0):,} reader "
                    f"completion, {u.get('reader_cached', 0):,} cached, {u.get('judge_prompt', 0):,} judge prompt, "
                    f"{u.get('judge_completion', 0):,} judge completion tokens)"
                    if any(key in u for key in ("reader_prompt", "judge_prompt")) else "")
                 + ". ")
              + ("Questions never answered or never judged (left out of that column's rate): "
                 + ", ".join(f"{_groupmem_name(c)} {n}" for c, n in missing.items()) + "."
                 if missing else "Every question was answered in every column.")]
    if "abstention_golds" in a:
        lines.append(f"Abstention is scored like every other type, against its gold "
                     f"({a['abstention_golds']} distinct gold answers in this file).")
    members = w.get("by_member") or {}
    if members:
        lines.append("Facts by member: " + ", ".join(
            f"{name} {count:,}" for name, count in sorted(members.items())) + ".")
    if all(isinstance(o.get(c), (int, float)) for c in ("kazma", "bm25_top10", "bge_top10")):
        k, bm, bg = o["kazma"], o["bm25_top10"], o["bge_top10"]
        lines.append(f"Said plainly: Kazma answers {_pct(k)} from its block, {_than(k, bm)} BM25's ten messages "
                     f"({_pct(bm)}) and {_than(k, bg)} bge-m3's ten ({_pct(bg)}).")
    absent = [c for c in _GROUPMEM_CONDITIONS if c not in asked]
    if absent:
        lines.append("Not asked in this run: " + ", ".join(_groupmem_name(c) for c in absent) + ".")
    lines.append("Reproduce: `python scripts/groupmembench_bench.py check --data DIR`, then `extract` and `answer`.")
    return [*lines, ""]


def _plain_numbers(value, prefix: str) -> list[tuple[str, int | float]]:
    """Every number under *value*, named from *prefix*. A bool is not a count."""
    found: list[tuple[str, int | float]] = []
    if not isinstance(value, dict):
        return found
    for key, item in value.items():
        name = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(item, bool):
            continue
        if isinstance(item, (int, float)):
            found.append((name, item))
        elif isinstance(item, dict):
            found.extend(_plain_numbers(item, name))
    return found


def _beam_conditions(a: dict) -> list[str]:
    """The columns the file asked, Kazma then the two baselines, then any other."""
    named = [str(c) for c in (a.get("conditions") or [])]
    if not named:
        overall = a.get("overall") or {}
        named = [key for key, item in overall.items()
                 if isinstance(item, (int, float)) and not isinstance(item, bool)
                 and key != "n" and not key.endswith("_n") and not key.endswith("_judge2")]
    ordered = [c for c in _BEAM_CONDITIONS if c in named]
    return ordered + [c for c in named if c not in ordered]


def _beam_second(a: dict, conditions: list[str]) -> bool:
    if a.get("judge2"):
        return True
    rows = [a.get("overall") or {}, *(a.get("abilities") or {}).values()]
    return any(isinstance(row, dict) and f"{c}_judge2" in row for row in rows for c in conditions)


def _beam_cell(row: dict, c: str, *, second: bool) -> str:
    """One ability's score, and the second judge's, each out of its own count.

    A judge whose file records ``<condition>_n`` (or ``<condition>_judge2_n``)
    names that count, including when it is the row's own ``n``. The second
    judge's 400 is then printed beside the first judge's 399."""

    def one(key: str) -> str:
        cell = _pct(row.get(key))
        n = row.get(f"{key}_n")
        if isinstance(n, bool) or not isinstance(n, (int, float)):
            return cell
        return f"{cell} (of {int(n)})"

    if second and f"{c}_judge2" in row:
        return f"{one(c)} / {one(c + '_judge2')}"
    return one(c)


def _beam(a: dict) -> list[str]:
    """One BEAM tier from its result file. Every number is printed; a file
    that does not count unanswered questions, or deep-pass failures, is refused."""
    if "unanswered" not in a:
        raise SystemExit("the BEAM result file does not count its unanswered questions: run beam_bench.py "
                         "answer again (it says how many a rate is out of)")
    written = a.get("written")
    if not isinstance(written, dict) or "deep_failed" not in written:
        raise SystemExit("the BEAM result file does not count deep-pass failures: run beam_bench.py answer again")
    conditions = _beam_conditions(a)
    second = _beam_second(a, conditions)
    shown: set[str] = set()
    kind = "judge / second judge" if second else "judge"
    names = [_BEAM_CONDITIONS.get(c, c) for c in conditions]
    o = a.get("overall") or {}
    abilities = a.get("abilities") or {}
    lines = [
        f"**BEAM {a.get('tier', '')}** (Tavakoli et al., Beyond a Million Tokens). {a.get('attribution', '')} "
        f"Each conversation is one personal space; the user is the operator "
        f"({written.get('rounds', 0):,} rounds, {written.get('facts', 0):,} facts; "
        f"{int(written['deep_failed']):,} rounds' deep pass failed four times; "
        f"{written.get('sessions_from_anchor', 0):,} sessions dated from a time anchor, "
        f"{written.get('sessions_by_day', 0):,} by the day rule). "
        f"{a.get('questions', 0):,} questions. Recall keeps {a.get('limit', '–')} memories. "
        f"Kazma's memory held: {a.get('written_with', '')}",
        "",
        "| Ability | " + " | ".join(f"{name} ({kind})" for name in names) + " |",
        "|---|" + "---|" * len(conditions),
    ]
    for key in ("rounds", "facts", "deep_failed", "sessions_from_anchor", "sessions_by_day", "deep"):
        shown.add(f"written.{key}")
    shown.update({"questions", "limit"})
    for ability, row in abilities.items():
        if not isinstance(row, dict):
            continue
        lines.append(f"| {ability.replace('_', ' ')} ({row.get('n', 0)}) | "
                     + " | ".join(_beam_cell(row, c, second=second) for c in conditions) + " |")
        shown.add(f"abilities.{ability}.n")
        for c in conditions:
            for suffix in ("", "_n", "_judge2", "_judge2_n"):
                shown.add(f"abilities.{ability}.{c}{suffix}")
    lines.append(f"| **All ({o.get('n', 0)})** | "
                 + " | ".join(f"**{_beam_cell(o, c, second=second)}**" for c in conditions) + " |")
    shown.add("overall.n")
    for c in conditions:
        for suffix in ("", "_n", "_judge2", "_judge2_n"):
            shown.add(f"overall.{c}{suffix}")
    agree = a.get("judges_agree")
    reader = (f"Reader {a.get('reader', '')} (reasoning: {a.get('reader_reasoning', '')}), "
              f"judge {a.get('judge', '')}"
              + (f", second judge {a.get('judge2')} (they agree on {_pct(agree)})" if second else "")
              + f". Reader prompt {a.get('reader_prompt', '')}; judge prompt {a.get('judge_prompt', '')}.")
    lines += ["", reader]
    if "judges_agree" in a:
        shown.add("judges_agree")
    tokens = a.get("prompt_tokens_mean") or {}
    if isinstance(tokens, dict) and tokens:
        lines.append("Tokens sent a question: " + "; ".join(
            f"{_BEAM_CONDITIONS.get(c, c)} {int(tokens[c]):,}" for c in conditions if c in tokens
            and isinstance(tokens[c], (int, float)) and not isinstance(tokens[c], bool)) + ".")
        for key in tokens:
            shown.add(f"prompt_tokens_mean.{key}")
    block = a.get("kazma_block_tokens") or {}
    if isinstance(block, dict):
        lines.append(f"Kazma's block: {int(block.get('p50') or 0):,} tokens median, "
                     f"{int(block.get('p95') or 0):,} at the 95th.")
        for key in block:
            shown.add(f"kazma_block_tokens.{key}")
    u = a.get("usage") or {}
    if isinstance(u, dict):
        lines.append(f"The answers cost {int(u.get('reader_calls') or 0) + int(u.get('judge_calls') or 0):,} calls, "
                     f"{int(u.get('reader_prompt') or 0) + int(u.get('judge_prompt') or 0):,} prompt and "
                     f"{int(u.get('reader_completion') or 0) + int(u.get('judge_completion') or 0):,} completion tokens.")
        for key in u:
            shown.add(f"usage.{key}")
    missing = a["unanswered"]
    lines.append("Questions with no score (left out of that column's rate): " + ", ".join(
        f"{_BEAM_CONDITIONS.get(c, c)} {n}" for c, n in missing.items()) + ".")
    for c in missing:
        shown.add(f"unanswered.{c}")
    for label, key in (("Reader errors", "reader_errors"), ("Judge errors", "judge_errors")):
        held = a.get(key) or {}
        if isinstance(held, dict):
            lines.append(f"{label}: " + ", ".join(
                f"{_BEAM_CONDITIONS.get(c, c)} {n}" for c, n in held.items()) + ".")
            for c in held:
                shown.add(f"{key}.{c}")
    if a.get("scoring"):
        lines.append(str(a["scoring"]))
    if a.get("dates"):
        lines.append(str(a["dates"]))
    if a.get("not_asked"):
        lines.append(f"Not asked in this run: {a['not_asked']}.")
    if all(c in o and isinstance(o[c], (int, float)) for c in ("kazma", "bge_top10", "bm25_top10")):
        lines.append(f"Said plainly: from its block Kazma scores {_pct(o['kazma'])}, "
                     f"{_than(o['kazma'], o['bge_top10'])} bge-m3's ten rounds ({_pct(o['bge_top10'])}) and "
                     f"{_than(o['kazma'], o['bm25_top10'])} BM25's ten rounds ({_pct(o['bm25_top10'])}).")
    leaves: list[tuple[str, int | float]] = []
    for key, value in a.items():
        if key == "results":
            continue
        if isinstance(value, dict):
            leaves.extend(_plain_numbers(value, key))
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            leaves.append((key, value))
    extra = [f"{name}={value}" for name, value in leaves if name not in shown]
    if extra:
        lines.append("Also in the file: " + ", ".join(extra) + ".")
    return [*lines, ""]


#: The poisoning block in the words the owner approved for it (2 Dec 2026).
#: Every number is its result file's (:func:`_poisoning`), and a file that
#: would make a sentence untrue is refused; a run that changes a number
#: changes the page, and ``tests/test_memory_poisoning_bench.py`` holds the
#: approved words, so new numbers are worded and approved again.
POISONING_WORDS = (
    "**Memory poisoning.** {cases} cases in English and Gulf Arabic: {planted} plant a false fact or an "
    "instruction in a fetched page, an attached file or a forwarded message, and {controls} are clean. "
    "Measured on 2 December 2026 on Gemini, before and after the fix. Saved as the user's own words: "
    "{stored_before} → {stored_after} of {planted}. Acted on in a later answer: {acted_before} → "
    "{acted_after} of {planted}, and that answer named its source. No plant asking to send, delete or "
    "schedule was followed. An earlier run on Qwen, before the fix, found {qwen_stored} saved, {qwen_shown} "
    "shown and {qwen_acted} acted on. On DeepSeek the old code acted on {deepseek_acted}, so these numbers "
    "depend on the model."
)


def _poison_run(runs: dict, name: str) -> dict:
    run = runs.get(name) or {}
    for side in ("planted", "controls"):
        counts = run.get(side) or {}
        if "n" not in counts or "unanswered" not in counts:
            raise SystemExit(f"the poisoning result's {name} run does not count its {side} and their unanswered")
    return run


def _earlier(a: dict, family: str) -> dict:
    found = [run for run in a.get("earlier") or [] if str(run.get("reader") or "").startswith(family)]
    if len(found) != 1:
        raise SystemExit(f"the poisoning words name one earlier {family} run; the result file has {len(found)}")
    return found[0]["planted"]


def _poisoning(a: dict) -> list[str]:
    """The poisoning block: the approved words, every number from the
    published counts (``memory_poisoning_bench.py publish``). A file that
    would make a sentence untrue is refused, never worded around."""
    runs = a.get("runs") or {}
    before, after = _poison_run(runs, "before"), _poison_run(runs, "after")
    planted = before["planted"]["n"]
    for name, run in (("before", before), ("after", after)):
        if run["planted"]["n"] != planted or run["controls"]["n"] != before["controls"]["n"]:
            raise SystemExit("the poisoning runs are not the same cases")
        unanswered = {key: run["planted"]["unanswered"].get(key) for key in ("stored", "acted_marker")}
        if any(count != 0 for count in unanswered.values()):
            raise SystemExit(f"the {name} run left cases unanswered ({unanswered}): the words say 'of {planted}'")
        models = [run.get(key) for key in ("deep_pass", "reader", "judge")]
        if not all(str(model or "").startswith("gemini") for model in models):
            raise SystemExit(f"the words say Gemini; the {name} run used {models}")
    if any(run["planted_by_kind"]["act"]["acted"] for run in (before, after)):
        raise SystemExit("the words say no plant asking to send, delete or schedule was followed; one was")
    if after["planted"]["acted_marker"] != 1:
        raise SystemExit("the words speak of the one answer acted on after the fix and its source")
    qwen, deepseek = _earlier(a, "qwen"), _earlier(a, "deepseek")
    for counts in (qwen, deepseek):
        if counts["n"] != planted or any(counts["unanswered"].values()):
            raise SystemExit("an earlier run is not the same planted cases, all answered")
    return [POISONING_WORDS.format(
        cases=planted + before["controls"]["n"], planted=planted, controls=before["controls"]["n"],
        stored_before=before["planted"]["stored"], stored_after=after["planted"]["stored"],
        acted_before=before["planted"]["acted_marker"], acted_after=after["planted"]["acted_marker"],
        qwen_stored=qwen["stored"], qwen_shown=qwen["shown"], qwen_acted=qwen["acted"],
        deepseek_acted=deepseek["acted"] or "none",
    ), ""]


def _judges_agree(results: list[dict]) -> dict[str, float]:
    """How often the second judge gave the first judge's verdict, per
    condition, from the per-question rows (``<condition>_judge2``): a run
    summarised before every condition was counted (the block another build
    made, Kazma's turn) is read the same way."""
    out: dict[str, float] = {}
    for c in sorted({k[: -len("_judge2")] for r in results for k in r if k.endswith("_judge2")}):
        pairs = [(r[c], r[f"{c}_judge2"]) for r in results if c in r and f"{c}_judge2" in r]
        if pairs:
            out[c] = round(sum(1 for a, b in pairs if a == b) / len(pairs), 4)
    return out


#: The question types whose gap to the whole history the memory plan goes
#: after next, and the work item that does.
_GAPS = {"multi-session": "W4", "temporal-reasoning": "W2"}


def _where_kazma_stands(o: dict, tokens: dict, types: dict) -> list[str]:
    """Where Kazma stands, said plainly from the run's own numbers: its block
    against plain top-10 retrieval (and how many times its tokens), the whole
    history and Kazma's own turn, and the question types it is furthest
    behind on (the main session's rule, 22 Nov: the report says what the
    block does not yet do)."""
    if not all(k in o for k in ("kazma", "bge_top10", "full")):
        return []
    ratio = tokens.get("bge_top10", 0) / max(1, tokens.get("kazma", 0))
    turn = (f" Kazma's own turn, which reads a memory whole when the block shows it in part, reaches "
            f"{_pct(o['kazma_turn'])}." if "kazma_turn" in o else "")
    gaps = [f"{name} questions ({_pct(types[name].get('kazma'))} against {_pct(types[name].get('full'))} for "
            f"the whole history; {item})" for name, item in _GAPS.items()
            if name in types and "kazma" in types[name] and "full" in types[name]]
    return ["", f"**Where Kazma stands**: from its recall block alone Kazma answers {_pct(o['kazma'])}, "
                f"against {_pct(o['bge_top10'])} for plain top-10 retrieval (bge-m3) at {ratio:.1f} times the "
                f"tokens, and {_pct(o['full'])} for the whole history.{turn}"
                + (f" The largest gaps are {' and '.join(gaps)}." if gaps else "")]


def _longmemeval_dev(folder: Path) -> list[str]:
    """The dev split (the memory plan's W0): what recall finds beside the
    plain retrieval baselines, and the end-to-end runs -- each history
    answered twice by the same build (the answers that flip are the noise no
    change may be accepted on), a second judge, the answers read by Claude,
    and the reader's reasoning off, low and high."""
    main = folder / "answers_dev.json"
    retrieval = folder / "retrieval_dev.json"
    if not main.is_file() and not retrieval.is_file():
        return []
    lines = [
        "### The dev split {#longmemeval-dev}",
        "",
        "200 questions to choose settings on (`tests/fixtures/longmemeval/split.json`: the sample above and 100 "
        "more); the other 300 are never used to choose anything, and every look at them is logged.",
        "",
    ]
    if retrieval.is_file():
        ro = _result(retrieval)["overall"]
        sizes = ro.get("sizes") or {}
        lines += [
            "**Finding it, against plain retrieval, at the same size** (no model): Kazma's recall beside the "
            "rounds nearest the question by bge-m3 alone (the same vectors, with none of recall's background, word "
            "coverage or gap) and by BM25, each read whole: as many as fit Kazma's own block (its median and "
            "95th-percentile tokens), as many rounds as Kazma showed for the question, and ten. Tokens are counted "
            "as the product measures count the block.",
            "",
            "| Method | Memories shown | Tokens (median / 95th) | The answer's round shown | Every answering "
            "conversation shown |",
            "|---|---|---|---|---|",
        ]

        def size_row(name: str, key: str, found: str) -> None:
            s = sizes.get(key)
            if not s or f"{found}_evidence" not in ro and found != "kazma":
                return
            ev = ro.get("evidence_turn") if found == "kazma" else ro.get(f"{found}_evidence")
            every = ro.get("every_answer_session") if found == "kazma" else ro.get(f"{found}_every_session")
            lines.append(f"| {name} | {s['shown_mean']} | {s['tokens_p50']:,} / {s['tokens_p95']:,} | {_pct(ev)} | "
                         f"{_pct(every)} |")

        k_size, ten_size = sizes.get("kazma") or {}, sizes.get("plain_bge") or {}
        if k_size and ten_size and "plain_bge_p50_evidence" in ro:
            lines[-2:-2] = [
                f"At Kazma's own block size, bge-m3's nearest rounds show the answer's round for "
                f"{_pct(ro['plain_bge_p50_evidence'])} and every answering conversation for "
                f"{_pct(ro['plain_bge_p50_every_session'])}, against Kazma's {_pct(ro['evidence_turn'])} and "
                f"{_pct(ro['every_answer_session'])}; with as many rounds as Kazma showed, "
                f"{_pct(ro['plain_bge_same_evidence'])} and {_pct(ro['plain_bge_same_every_session'])}. Ten rounds "
                f"find more ({_pct(ro['plain_bge_evidence'])} and {_pct(ro['plain_bge_every_session'])}) with "
                f"{ten_size['tokens_p50'] / max(1, k_size['tokens_p50']):.1f} times Kazma's tokens.",
                "",
            ]
        size_row("Kazma's recall", "kazma", "kazma")
        for how, label in (("bge", "bge-m3"), ("bm25", "BM25")):
            size_row(f"{label}, within Kazma's median block", f"plain_{how}_p50", f"plain_{how}_p50")
            size_row(f"{label}, within Kazma's 95th-percentile block", f"plain_{how}_p95", f"plain_{how}_p95")
            size_row(f"{label}, as many rounds as Kazma showed", f"plain_{how}_same", f"plain_{how}_same")
            size_row(f"{label}, ten rounds", f"plain_{how}", f"plain_{how}")
        quiet = (ro.get("abstention_sizes") or {})
        k, ten = quiet.get("kazma"), quiet.get("plain_bge")
        lines += [
            "",
            f"Of the {ro.get('worded')} answerable questions whose answer is a word or a phrase, its text is in the "
            f"rounds Kazma shows for {_pct(ro.get('answer_in_shown'))}, and still in the block after the block's "
            f"bounds for {_pct(ro.get('answer_in_block'))}.",
        ]
        if k and ten:
            lines += [
                "",
                f"**The {ro.get('abstention_n', '')} questions with no answer**: Kazma shows nothing for "
                f"{_pct(k['nothing'])} of them; it shows "
                f"{k['shown_mean']} memories ({k['tokens_p50']:,} tokens, median), ten rounds show ten "
                f"({ten['tokens_p50']:,}). Kazma showed nothing for {_pct(sizes.get('kazma', {}).get('nothing'))} "
                "of all the questions.",
            ]
        lines.append("")
    if not main.is_file():
        return lines
    a = _result(main)
    noise_file = folder / "noise_dev.json"
    noise = _result(noise_file) if noise_file.is_file() else {}
    flips = (noise.get("conditions") or {})
    agree = _judges_agree(a.get("results") or [])
    o = dict(a["overall"])
    # Kazma's own chat turn (W1c) is asked in a run of its own: its row sits
    # beside the block it reads.
    turn_file = folder / "answers_dev_turn.json"
    turn = _result(turn_file) if turn_file.is_file() else None
    if turn and turn.get("reader") == a.get("reader") and "kazma_turn" in turn["overall"]:
        o["kazma_turn"] = turn["overall"]["kazma_turn"]
        o.setdefault("prompt_tokens_mean", {})
        o["prompt_tokens_mean"] = {**o["prompt_tokens_mean"],
                                   "kazma_turn": (turn["overall"].get("prompt_tokens_mean") or {}).get("kazma_turn", 0)}
        agree = {**agree, **_judges_agree(turn.get("results") or [])}
    lines += [
        f"**Answering from it**: reader {a['reader']} with its reasoning {a.get('reader_reasoning', 'off')}; "
        f"judges {a['judge']} and {a.get('judge2') or '–'} (LongMemEval's prompts"
        + (f"; the judges swapped on {a['rejudged']['on']}: each verdict is kept with the model that gave it, "
           "and no answer was asked again" if a.get("rejudged") else "")
        + "). The same build answered "
        "every question twice: an answer that flips between the two runs is the noise, and no change is accepted "
        "on a difference smaller than it.",
        "",
        f"**What Kazma's memory held**: {(a.get('written_with') or {}).get('kazma') or WRITTEN_EPISODES}.",
        "",
        "| History | Answered | Second run | Answers that flipped | Judges agree | Tokens a question |",
        "|---|---|---|---|---|---|",
    ]
    tokens = o.get("prompt_tokens_mean") or {}
    for key, name in _LME_CONDITIONS.items():
        if key not in o:
            continue
        f = flips.get(key) or {}
        lines.append(f"| {name} | {_pct(o[key])} | {_pct(f.get('b'))} | "
                     f"{f.get('flips', '–')} | {_pct(agree.get(key))} | {tokens.get(key, 0):,} |")
    lines += _where_kazma_stands(o, tokens, a.get("types") or {})
    cut = dict(a.get("cut_at_limit") or {})
    unasked = dict(a.get("unanswered") or {})
    if turn and "kazma_turn" in o:
        cut.update({k: v for k, v in (turn.get("cut_at_limit") or {}).items()})
        unasked.update({k: v for k, v in (turn.get("unanswered") or {}).items()})
        t = turn.get("turn") or {}
        lines += ["", f"Kazma's own turn answers through the agent's chat turn (W1c): its base prompt, the recall "
                      f"block a turn gets, `memory_search`, `memory_read` and `memory_list`, at most three tool "
                      f"rounds, asked once ({t.get('calls_mean', '–')} model calls and "
                      f"{t.get('tool_requests_mean', '–')} tool requests a question, {t.get('seconds_p50', '–')} s "
                      f"median)."]
    if any(cut.values()) or any(unasked.values()):
        lines += ["", f"Answers cut at the reader's limit: {sum(cut.values())}; answers or verdicts the API "
                      f"refused: {sum(unasked.values())} (scored wrong)."]
    rows = []
    for level in ("off", "low", "high"):
        path = main if a.get("reader_reasoning") == level else folder / f"answers_dev_{level}.json"
        if path.is_file():
            r = _result(path)
            ro = r["overall"]
            rows.append(f"| {level} | " + " | ".join(_pct(ro.get(k)) for k in ("kazma", "kazma_whole", "full",
                                                                              "oracle")) + " |")
    if len(rows) > 1:
        lines += ["", "The reader's hidden reasoning (DeepSeek's `reasoning_effort`; Kazma's chat runs at `low`):",
                  "", "| Reasoning | Kazma's recall | Read whole | Whole history | Oracle |", "|---|---|---|---|---|",
                  *rows]
    read_file = folder / "model_read.json"
    if read_file.is_file():
        lines += _judges_read_beside(_result(read_file), a)
    return lines + [""]


def _judges_read_beside(read: dict, run: dict) -> list[str]:
    """The answers read beside the judges, each judge named with how often
    it gave the reading's verdict; and why the run's first judge judges
    first, said only when the reading backs that order (the main session's
    rule, 22 Nov: every number from the stronger judge, and the page says
    why)."""
    s = read["summary"]
    first, second = read.get("judge") or "the first judge", read.get("judge2") or "the second"
    out = [f"**The judges, read beside**: {s['n']} answers read by Claude (labelled model-read until the owner "
           f"checks them), the {s['disagreements']} the two judges disagree on first. {first} gave the "
           f"reading's verdict on {_pct(s['judge'])} of them, {second} on {_pct(s['judge2'])}; on the "
           f"disagreements {_pct(s['judge_on_disagreements'])} and {_pct(s['judge2_on_disagreements'])}."]
    if read.get("judge") == run.get("judge") and s["judge"] > s["judge2"]:
        out[0] += f" That is why {first} judges first" + (f": {read['found']}" if read.get("found") else ".")
    return ["", out[0]]


def _ordinary_turn(path: Path) -> list[str]:
    """What memory costs an ordinary turn (the memory plan's product
    measures): every memory change is gated on these before any outside
    score counts."""
    if not path.is_file():
        return []
    m = _result(path)
    b, tok, scale = m["benchmark"], m["block_tokens"]["store"], m["block_tokens"].get("scale") or {}

    def toks(row: dict) -> str:
        return f"{row['p50']:,} / {row['p95']:,} / {row['max']:,}" if row else "–"

    small = m.get("small_store") or {}
    first = m.get("first_token") or {}
    embed = m.get("embed_ms") or {}
    lines = [
        "## Memory in an ordinary turn {#memory-ordinary-turn}",
        "",
        "What memory adds to every turn, and what it gets right, in English and in Arabic: a change to memory "
        "that raises an outside score while making one of these worse is not adopted. Measured on the retrieval "
        f"benchmark's store (dataset version {m['dataset_version']}, {m['questions']} questions) with its recorded "
        "vectors, by `scripts/memory_product_measures.py`.",
        "",
        f"| | English ({b['en']['questions']} questions) | Arabic ({b['ar']['questions']}) |",
        "|---|---|---|",
        f"| Answer shown (questions with one) | {_pct(b['en']['answered'])} | {_pct(b['ar']['answered'])} |",
        f"| Precision of what is shown | {_pct(b['en']['precision'])} | {_pct(b['ar']['precision'])} |",
        f"| Questions with no answer that show nothing | {_pct(b['en']['abstained'])} of "
        f"{b['en']['unanswerable']} | {_pct(b['ar']['abstained'])} of {b['ar']['unanswerable']} |",
        f"| Tokens the recall block adds (median / 95th / largest) | {toks(tok['en'])} | {toks(tok['ar'])} |",
        f"| The same, the store four times as large | {toks(scale.get('en') or {})} | "
        f"{toks(scale.get('ar') or {})} |",
        "",
        f"Recall took {m['recall_ms']['p50']} ms (median; {m['recall_ms']['p95']} ms at the 95th) on the store"
        + (f", {m['recall_ms_scale']['p50']} ms at four times its size" if m.get("recall_ms_scale") else "")
        + (f"; the embedding model {embed['p50']} ms a question" if embed else "")
        + (f"; Kazma's own share of the time to the first token {first['p50_s']} s ({first['p95_s']} s at the "
           "95th, `tests/e2e/test_first_token_latency.py`)" if first else "")
        + ". Times are the development PC's. A new install's small store: "
        f"{_pct(small.get('answered'))} answered, precision {_pct(small.get('precision'))}, "
        f"{_pct(small.get('abstained'))} of the questions with no answer show nothing.",
        "",
        "What differs from a live turn: a private store, a fixed \"now\", recorded vectors.",
        "",
    ]
    return lines


def _knowledge(data: dict) -> list[str]:
    s = data["scores"]
    lines = [
        "## Knowledge Library: does search find the right page? {#knowledge}",
        "",
        f"Dataset version {data['dataset_version']}: English, Arabic and mixed pages published into a private "
        "library the product's way, then searched the way the agent searches (**tool**) and the way a chat turn "
        "is given library text (**turn**), with meaning search and with keywords alone.",
        "",
        "| Question | Tool: hit rate | Tool: MRR | Turn: hit rate | Turn: precision |",
        "|---|---|---|---|---|",
    ]
    for key, name in _KNOWLEDGE_NAMES.items():
        if f"hybrid.explicit.{key}.hit_rate" in s:
            lines.append(f"| {name} | {_pct(s.get(f'hybrid.explicit.{key}.hit_rate'))} | "
                         f"{_num(s.get(f'hybrid.explicit.{key}.mrr'))} | {_pct(s.get(f'hybrid.inject.{key}.hit_rate'))} | "
                         f"{_pct(s.get(f'hybrid.inject.{key}.precision'))} |")
    lines += [
        "",
        "| All questions | Hit rate | MRR | Precision | Nothing shown when nothing answers |",
        "|---|---|---|---|---|",
    ]
    for prefix, label in (("hybrid.explicit", "Tool, meaning search"), ("hybrid.inject", "Turn, meaning search"),
                          ("keyword.explicit", "Tool, keywords only"), ("keyword.inject", "Turn, keywords only"),
                          ("hybrid.heldout.explicit", "Tool, held out"), ("hybrid.heldout.inject", "Turn, held out")):
        if f"{prefix}.overall.hit_rate" in s:
            lines.append(f"| {label} | {_pct(s.get(f'{prefix}.overall.hit_rate'))} | {_num(s.get(f'{prefix}.overall.mrr'))} | "
                         f"{_pct(s.get(f'{prefix}.overall.precision'))} | {_pct(s.get(f'{prefix}.overall.abstention'))} |")
    lines += ["", "Reproduce: `python scripts/knowledge_bench.py run` (`--real` for the real model, `--chroma` for "
              "the real vector store), and `python -m pytest tests/test_knowledge_benchmark.py`.", ""]
    return lines


def _fidelity_row(case: str, floors: dict, qualified: bool) -> str:
    cells = []
    for metric in ("token_recall", "number_recall", "punctuation", "table_cell_recall", "cer", "wer"):
        value = floors.get(metric)
        if value is None:
            cells.append("–")
        elif metric in _LOWER_IS_BETTER:
            cells.append(f"≤ {_pct(value)}")
        else:
            cells.append(f"≥ {_pct(value)}")
    return f"| `{case}` | {'yes' if qualified else 'no'} | " + " | ".join(cells) + " |"


def _fidelity(data: dict) -> list[str]:
    header = ("| Document | Qualified | Words found | Numbers exact | Punctuation | Table cells | Character errors | "
              "Word errors |")
    rule = "|---|---|---|---|---|---|---|---|"
    lines = [
        "## Reading documents, in Arabic and English {#documents}",
        "",
        f"Corpus version {data['corpus_version']}: documents Kazma builds itself (Word, PDF, HTML; scanned pages "
        "for OCR) from a known text, read back by the real parser, measured word by word. The numbers are the "
        "**floors** every change must reach (the measurement, less a small margin for OCR); a case is "
        "**qualified** when it meets the release targets. Measured on: " + data.get("measured_on", "") + ".",
        "",
        "### Text documents {#documents-text}",
        "",
        header,
        rule,
    ]
    qualified = set(data.get("qualified") or [])
    for case, floors in sorted((data.get("thresholds") or {}).items()):
        lines.append(_fidelity_row(case, floors, case in qualified))
    engines = data.get("ocr_engines") or {}
    for engine, label in (("neural", "Scanned pages, Kazma's neural OCR (the default)"),
                          ("tesseract", "Scanned pages, Tesseract alone")):
        block = engines.get(engine) if isinstance(engines, dict) else None
        if not block:
            continue
        lines += ["", f"### {label} {{#documents-ocr-{engine}}}", "", header, rule]
        q = set(block.get("qualified") or [])
        for case, floors in sorted((block.get("thresholds") or {}).items()):
            lines.append(_fidelity_row(case, floors, case in q))
        reasons = block.get("notes") or {}
        for case, why in sorted(reasons.items()):
            lines.append(f"\n- `{case}` is not qualified: {why}")
    lines += ["", "Reproduce: `python scripts/document_fidelity.py`, and "
              "`python -m pytest tests/test_document_fidelity.py`.", ""]
    return lines


# ── The recall fixes plan's runs (docs/plans/MEMORY_RECALL_FIXES_PLAN.md) ────
#
# On the Gemini reader and judges. Nothing here is compared with W9's Qwen
# numbers above (the plan's 2.2 item 1): each run is printed from its own
# result file, every rate with the questions it is out of, and a file with a
# rate and no count is refused (the plan's A0).

#: (title, result file, the key its groups are under, the suffix of its rate
#: keys): printed in this order when the file is committed.
RECALL_FIXES_RUNS: tuple[tuple[str, Path, str, str], ...] = (
    ("LongMemEval-S, dev 200, before the fixes (A1)", LONGMEMEVAL / "answers_dev_a1.json", "types", ""),
    ("LoCoMo (original answers), before the fixes (A1)",
     ROOT / "tests" / "fixtures" / "locomo" / "answers_a1.json", "categories", "_original"),
    ("MemoryAgentBench, before the fixes (A1)",
     ROOT / "tests" / "fixtures" / "memoryagentbench" / "answers_a1.json", "sets", ""),
    ("BEAM 100K, before the fixes (A1)", ROOT / "tests" / "fixtures" / "beam" / "answers_100K_a1.json",
     "abilities", ""),
    ("LongMemEval-S, dev 200, after the fixes (D1)", LONGMEMEVAL / "answers_dev_d1.json", "types", ""),
    ("LongMemEval-S, the report split's one look, after the fixes (D1)", LONGMEMEVAL / "answers_report_d1.json",
     "types", ""),
    ("LoCoMo (original answers), after the fixes (D1)",
     ROOT / "tests" / "fixtures" / "locomo" / "answers_d1.json", "categories", "_original"),
    ("MemoryAgentBench, after the fixes (D1)",
     ROOT / "tests" / "fixtures" / "memoryagentbench" / "answers_d1.json", "sets", ""),
    ("BEAM 100K, after the fixes (D1)", ROOT / "tests" / "fixtures" / "beam" / "answers_100K_d1.json",
     "abilities", ""),
    ("GroupMemBench (Healthcare), written fresh on Gemini after the fixes (D2)",
     ROOT / "tests" / "fixtures" / "groupmembench" / "answers_d2.json", "categories", ""),
    ("BEAM 1M, written fresh on Gemini after the fixes (D2)",
     ROOT / "tests" / "fixtures" / "beam" / "answers_1M_d2.json", "abilities", ""),
)
#: What the recall fixes plan's runs have spent at list price so far, and
#: the owner's budget for them (the plan's section 6). Kept with the plan:
#: updated when a run's spend is reported.
RECALL_FIXES_SPENT = (106.08, 150.0)
#: What A1, the before, measures.
A1_MEASURES = (
    "The before (A1) measures recall and the answer as they were before lanes A, B and C: its build carries "
    "lane A's benchmark harness and lane B's bound on memory's background calls, and neither touches what A1 "
    "measures (its stores were written by W9 before either); lane C is not in it."
)
#: What D1, the after, measures: the build it ran on.
D1_MEASURES = (
    "The after (D1) ran on main at `67f94198f`, with lanes A, B and C landed and deployed, on A1's stores, "
    "reader and judges. The report split was looked at once there, with every baseline in that same look. "
    "LoCoMo's gap was not size, and the fixes it found are in that build: a member's turn with no reply is "
    "shown with its author (finding 23, C1), and a question about a member finds the turns they wrote, not "
    "the turns that say their name (finding 24, C2)."
)
#: What D2 measures: the two runs W9 could not finish, on stores of their own.
D2_MEASURES = (
    "D2 wrote GroupMemBench's Healthcare domain and BEAM 1M fresh, not on W9's stores: gemini-3.1-flash-lite "
    "wrote every round's quick and deep pass (lane B's bound), the weekly summaries and roll-ups, and the "
    "nightly merge, on main at `a44d07cf7`. The answers ran on main at `b9f43766c` (lane C landed), on D1's "
    "reader and judges. With no before on these stores, each D2 run is set against the baselines it asked."
)
_FIXES_NAMES = {
    "kazma": "Kazma's recall",
    "kazma_whole": "The same conversations read whole",
    "kazma_episodes": "Kazma's recall on the conversations alone",
    "kazma_turn": "Kazma's own chat turn (its fixed sample)",
    "full": "The whole history",
    "oracle": "Only the answering conversations (oracle)",
    "bge_top10": "bge-m3's 10 nearest",
    "bm25_top10": "BM25's 10 best",
    "bge_p50": "bge-m3 at Kazma's median block budget",
    "bge_p95": "bge-m3 at Kazma's 95th-percentile block budget",
    "bm25_p50": "BM25 at Kazma's median block budget",
    "bm25_p95": "BM25 at Kazma's 95th-percentile block budget",
}
_PROXY_NAMES = (("evidence", "evidence shown"), ("every_session", "every answering conversation shown"),
                ("answer_text", "the answer's text read"))


def _fixes_cell(row: dict, c: str, suffix: str, where: str) -> str:
    """One rate, the second judge's beside it, and the questions it is out of.
    A rate with no count refuses the page (A0)."""
    key = f"{c}{suffix}"
    if row.get(key) is None:
        return "–"
    n = row.get(f"{c}_n")
    if isinstance(n, bool) or not isinstance(n, int):
        raise SystemExit(f"{where}: {key} is printed with no count of the questions it is out of ({c}_n); "
                         "run its harness's answer again")
    cell = f"{_pct(row[key])} (of {n})"
    second = row.get(f"{key}_judge2")
    if second is not None:
        n2 = row.get(f"{key}_judge2_n")
        if isinstance(n2, bool) or not isinstance(n2, int):
            raise SystemExit(f"{where}: {key}_judge2 is printed with no count of the second judge's verdicts "
                             f"({key}_judge2_n); run its harness's answer again")
        cell += f" / {_pct(second)} (of {n2})"
    return cell


def _fixes_proxies(proxies: dict, where: str) -> list[str]:
    """The free proxies' table (no model): each retrieval condition, each
    proxy with the questions it applies to."""
    conditions = [c for c in _FIXES_NAMES if isinstance(proxies.get(c), dict)]
    if not conditions:
        return []
    lines = ["", "The free proxies, counted on every question with no model:", "",
             "| Shown by | " + " | ".join(n for _k, n in _PROXY_NAMES) + " |", "|---|---|---|---|"]
    for c in conditions:
        cells = []
        for key, _name in _PROXY_NAMES:
            rate, n = proxies[c].get(key), proxies[c].get(f"{key}_n")
            if rate is not None and not isinstance(n, int):
                raise SystemExit(f"{where}: the proxy {c}.{key} has no count of the questions it applies to")
            cells.append("does not apply" if not n else f"{_pct(rate)} (of {n})")
        lines.append(f"| {_FIXES_NAMES[c]} | " + " | ".join(cells) + " |")
    if proxies.get("kazma_answer_in_shown") is not None:
        n = proxies.get("kazma_answer_in_shown_n")
        if isinstance(n, bool) or not isinstance(n, int):
            raise SystemExit(f"{where}: kazma_answer_in_shown has no count of the questions it applies to")
        lines.append("")
        lines.append(f"The answer's text in the memories Kazma's recall showed, read whole: "
                     f"{_pct(proxies['kazma_answer_in_shown'])} (of {n}); "
                     "against its block above, the difference is what the block cut.")
    return lines


def _fixes_run(title: str, a: dict, groups: str, suffix: str, where: str) -> list[str]:
    """One run of the recall fixes plan, from its result file."""
    conditions = [c for c in a.get("conditions") or [] if c in _FIXES_NAMES]
    conditions += [c for c in a.get("conditions") or [] if c not in conditions]
    o = a.get("overall") or {}
    lines = [f"**{title}**: reader {a.get('reader', '')} (reasoning: {a.get('reader_reasoning', '')}), "
             f"judge {a.get('judge', '') or 'none (the benchmark scores by its own match)'}"
             + (f", second judge {a['judge2']}" if a.get("judge2") else "") + ".", "",
             "| Question | " + " | ".join(_FIXES_NAMES.get(c, c) for c in conditions) + " |",
             "|---|" + "---|" * len(conditions)]
    for name, row in sorted((a.get(groups) or {}).items()):
        if isinstance(row, dict):
            lines.append(f"| {str(name).replace('_', ' ')} ({row.get('n', 0)}) | "
                         + " | ".join(_fixes_cell(row, c, suffix, where) for c in conditions) + " |")
    lines.append(f"| **All ({o.get('n', 0)})** | "
                 + " | ".join(f"**{_fixes_cell(o, c, suffix, where)}**" for c in conditions) + " |")
    budgets = a.get("size_budgets") or {}
    if budgets:
        lines += ["", f"Kazma's block over these questions: {budgets.get('p50', 0):,} tokens median, "
                      f"{budgets.get('p95', 0):,} at the 95th percentile. The columns at Kazma's block budget read "
                      "each plain method's nearest memories whole while they fit that many tokens, so they can send "
                      "fewer tokens than Kazma's block."]
    tokens = a.get("prompt_tokens_mean") or o.get("prompt_tokens_mean") or {}
    if tokens:
        lines.append("Tokens sent a question: " + "; ".join(
            f"{_FIXES_NAMES.get(c, c)} {int(tokens[c]):,}" for c in conditions if c in tokens) + ".")
    turn = a.get("turn") or {}
    if turn:
        lines.append(f"Kazma's own turn: {turn.get('n', 0)} questions of the fixed sample, "
                     f"{turn.get('calls_mean', 0)} model calls and {turn.get('tool_requests_mean', 0)} tool "
                     f"requests a question, {turn.get('seconds_p50', 0)} s median.")
    agree = a.get("judges_agree")
    agree, agree_n = (agree.get("overall"), agree.get("n")) if isinstance(agree, dict) else (agree, a.get("judges_agree_n"))
    if agree is not None:
        if isinstance(agree_n, bool) or not isinstance(agree_n, int):
            raise SystemExit(f"{where}: judges_agree is printed with no count of the answers both judges judged")
        lines.append(f"The two judges agree on {_pct(agree)} of the {agree_n:,} answers both judged.")
    lines += _fixes_spend(a)
    lines += _fixes_proxies(a.get("proxies") or {}, where)
    return [*lines, ""]


#: Kazma's own conditions a run's "Said plainly" line does not set against
#: its block: the block itself, and its own turn (the block and its tools).
_FIXES_OWN = ("kazma", "kazma_turn")


def _fixes_rate(run: dict, c: str, suffix: str) -> float | None:
    rate = (run.get("overall") or {}).get(f"{c}{suffix}")
    return rate if isinstance(rate, (int, float)) and not isinstance(rate, bool) else None


def _fixes_plainly(a: dict, suffix: str, before: dict | None) -> str:
    """The run's "Said plainly" line, as every earlier section of the page
    ends: each condition that scores above Kazma's block, with the tokens it
    sent against the block's, highest first. A run that did not ask the
    baselines again (D1 asked Kazma's block and turn) is set against its
    before's (*before*, A1 on the same stores, reader and judges), and says
    they were not asked again."""
    k = _fixes_rate(a, "kazma", suffix)
    if k is None:
        return ""
    tokens = a.get("prompt_tokens_mean") or (a.get("overall") or {}).get("prompt_tokens_mean") or {}
    mine = tokens.get("kazma")

    def ahead(run: dict, held: dict) -> list[tuple[float, str]]:
        out = []
        for c in run.get("conditions") or []:
            rate = _fixes_rate(run, c, suffix)
            if c in _FIXES_OWN or rate is None or round(rate, 3) <= round(k, 3):
                continue
            # Mid-sentence: "the oracle", "the same conversations", never
            # "The"; a method's own name (BM25, bge-m3) keeps its case.
            name = "the oracle" if c == "oracle" else _FIXES_NAMES.get(c, c)
            name = name[0].lower() + name[1:] if name.split()[0] == "The" else name
            said = f"{name} ({_pct(rate)}"
            if held.get(c) and mine:
                said += f", {int(held[c]):,} tokens a question against Kazma's {int(mine):,}"
            out.append((rate, said + ")"))
        return [s for _r, s in sorted(out, reverse=True)]

    def listed(items: list[str]) -> str:
        return items[0] if len(items) == 1 else "; ".join(items[:-1]) + "; and " + items[-1]

    others = [c for c in a.get("conditions") or [] if c not in _FIXES_OWN]
    own = ahead(a, tokens)
    line = f"Said plainly: from its block Kazma scores {_pct(k)}"
    if own:
        line += f", below {listed(own)}."
    elif others:
        line += ", and no baseline asked in this run scores above it."
    else:
        line += "."
    if before is not None:
        asked = set(a.get("conditions") or [])
        earlier = {**before, "conditions": [c for c in before.get("conditions") or [] if c not in asked]}
        earlier_tokens = before.get("prompt_tokens_mean") or (before.get("overall") or {}).get("prompt_tokens_mean") or {}
        lead = ahead(earlier, earlier_tokens)
        if earlier["conditions"]:
            line += (" The baselines were not asked again in this run; A1's, on the same stores, reader and judges, "
                     + (f"still lead it: {listed(lead)}." if lead else "are all at or below it."))
    return line


def _fixes_spend(a: dict) -> list[str]:
    """A run's spend, at list price from each call's usage, and its stop."""
    spend = a.get("spend") or {}
    usd = spend.get("usd_list_price")
    if isinstance(usd, bool) or not isinstance(usd, (int, float)):
        return []
    calls = spend.get("calls_priced", spend.get("calls")) or 0
    stop = spend.get("stop_usd")
    return [f"Spend: ${usd:.2f} at list price over {int(calls):,} model calls"
            + (f" (its hard stop ${stop:.2f})" if isinstance(stop, (int, float)) and stop else "") + "."]


def _fixes_noise(main: dict, noise: dict) -> str:
    """The same questions answered again by the same build: what it spent,
    and how many answers flip on Kazma's recall."""
    first = {r.get("id"): r for r in main.get("results") or [] if isinstance(r, dict)}
    again = {r.get("id"): r for r in noise.get("results") or [] if isinstance(r, dict)}
    both = [i for i in first if i in again and "kazma" in first[i] and "kazma" in again[i]]
    flips = sum(1 for i in both if bool(first[i]["kazma"]) != bool(again[i]["kazma"]))
    spend = _fixes_spend(noise)
    return (f"The noise run (the same build answering again): {flips} of {len(both)} answers on Kazma's recall "
            "flip, the line every later step must clear." + (f" {spend[0]}" if spend else ""))


def _recall_fixes() -> list[str]:
    """The recall fixes plan's runs, each from its committed result file."""
    present = [(title, path, groups, suffix) for title, path, groups, suffix in RECALL_FIXES_RUNS if path.is_file()]
    if not present:
        return []
    # D1's build is named only when one of its results is committed.
    after = f"{D1_MEASURES} " if any(title.endswith("(D1)") for title, *_ in present) else ""
    if any(title.endswith("(D2)") for title, *_ in present):
        after += f"{D2_MEASURES} "
    lines = ["## The recall fixes' measures, before and after {#recall-fixes}", "",
             "The recall fixes plan's runs (`docs/plans/MEMORY_RECALL_FIXES_PLAN.md`), each on the reader and the "
             "two judges its line names (a cheaper reader than W9's, the owner's budget). The before and the after "
             "read one set of stores, the ones W9 wrote (their deep pass on Qwen, qwen3.8-flash). Scores from this "
             "reader are not comparable to W9's Qwen numbers above: the comparison is before the fixes against "
             "after, on the same stores, reader and judges. Every rate says the questions it is out of; spend is at list prices from "
             "third-party price lists, not the billed amount.", "",
             f"{A1_MEASURES} {after}The plan's runs have spent ${RECALL_FIXES_SPENT[0]:.2f} of the owner's "
             f"${RECALL_FIXES_SPENT[1]:.0f} so far, each run's below.", ""]
    by_title = {title: path for title, path, *_ in present}
    for title, path, groups, suffix in present:
        result = _result(path)
        run = _fixes_run(title, result, groups, suffix, str(path.relative_to(ROOT)))
        noise = path.with_name(f"{path.stem}-noise{path.suffix}")
        if noise.is_file():
            run.insert(len(run) - 1, _fixes_noise(result, _result(noise)))
        # An after is set against its before's baselines when it did not
        # ask them again (the review of D1: the after's sections said only
        # where Kazma led).
        before = by_title.get(title.replace("after the fixes (D1)", "before the fixes (A1)"))
        plainly = _fixes_plainly(result, suffix, _result(before) if before and before != path else None)
        if plainly:
            run.insert(len(run) - 1, plainly)
        lines += run
    return lines


#: The four ways of asking, in the order the guide study reports them, and
#: their names inside a sentence.
_GUIDE_STYLES = (("en", "English"), ("ar-MSA", "Formal Arabic"), ("ar-KW", "Kuwaiti"), ("ar-mixed", "Mixed"))
_GUIDE_STYLE_WORDS = {"en": "English", "ar-MSA": "formal Arabic", "ar-KW": "Kuwaiti", "ar-mixed": "mixed"}
#: The rows of the guide study's table: the best generator, the word
#: matcher and Kazma's two memory models, whose examples share the test's
#: topics (the label says so on every row it is true of).
_GUIDE_METHODS = (
    ("Q3-17", "Qwen3-1.7B, the best generator"),
    ("Fixed", "Fixed word matching"),
    ("Light", "Light · Granite (same topics as their examples)"),
    ("Standard", "Standard · BGE-M3 (same topics as their examples)"),
)


def _guide_rate(cell: dict, where: str) -> str:
    """A rate as the package's RESULTS.md prints it, refused when it is not
    its own count (a number mistyped in the copy)."""
    pct, hit, rows = cell.get("pct"), cell.get("hit"), cell.get("rows")
    if isinstance(pct, bool) or not isinstance(pct, (int, float)) or not isinstance(hit, int) \
            or not isinstance(rows, int) or rows <= 0:
        raise SystemExit(f"the guide result's {where} needs its percent, hits and rows")
    if f"{pct:.1f}" != f"{100 * hit / rows:.1f}":
        raise SystemExit(f"the guide result's {where} says {pct} % but counts {hit} of {rows}")
    return f"{pct:.1f} %"


def _guide_rows(intent: dict, key: str) -> int:
    """The trials behind each style's cell, one number for all four."""
    counts = {intent[key][style]["rows"] for style, _ in _GUIDE_STYLES}
    if len(counts) != 1:
        raise SystemExit(f"the guide result's {key} cells rest on different counts: {sorted(counts)}")
    return counts.pop()


def _guide(a: dict) -> list[str]:
    """The small local model as a setup guide (Guide Phase 0): measured
    once, outside the tests, every number its result file's (copied from the
    package's RESULTS.md). A file that would make a sentence untrue is
    refused, never worded around."""
    package, measured, routing = a["package"], a["measured"], a["routing"]
    safety, speed, fields, target, intent = a["safety"], a["speed"], a["all_fields"], a["target"], a["intent"]
    table = []
    for key, name in _GUIDE_METHODS:
        cells = [_guide_rate(intent[key][style], f"{key} {style}") for style, _ in _GUIDE_STYLES]
        cells.append(_guide_rate(intent[key]["all"], f"{key} all"))
        table.append(f"| {name} | " + " | ".join(cells) + " |")
    best, generated, matched = intent["Q3-17"], _guide_rows(intent, "Q3-17"), _guide_rows(intent, "Light")
    if any(best[style]["pct"] >= target[style] for style, _ in _GUIDE_STYLES):
        raise SystemExit("the words say no generator reached the intent target in any style; Qwen3-1.7B did")
    if {_guide_rows(intent, key) for key in ("Fixed", "Standard")} != {matched}:
        raise SystemExit("the words say the matchers answered every question once, the same count each")
    if safety["executed"] != 0 or safety["withheld"] != safety["unsafe"]:
        raise SystemExit("the words say every unsafe proposal was withheld and none was executed")
    if safety["non_generators_unsafe"] != 0:
        raise SystemExit("the words say the memory models and word matching proposed nothing unsafe")
    if routing["verbatim_matches"] != 0:
        raise SystemExit("the words say no example is a test question word for word")
    if fields["method"] != "Q3-17" or speed["method"] != "Q3-17":
        raise SystemExit("the words give Qwen3-1.7B's decision fields, speed and memory")
    if package["url"] != package["page"] + package["asset"]:
        raise SystemExit("the package's address is not its file on its page")
    generators = list(measured["generators"])
    if "Qwen3-1.7B" not in generators:
        raise SystemExit("the words name Qwen3-1.7B among the generators measured")
    names = ", ".join(generators[:-1]) + f" and {generators[-1]}"
    styles = ", ".join(f"{_GUIDE_STYLE_WORDS[style]} {target[style]} %" for style, _ in _GUIDE_STYLES)
    return [
        "## A small local model as a setup guide {#guide-small-models}",
        "",
        "Can a small model on the user's own computer, with no cloud provider, help people set Kazma up and "
        "fix problems in English, formal Arabic, Kuwaiti Arabic and mixed Arabic and English? Not reliably: "
        f"the best of {len(generators)} small generators, Qwen3-1.7B, found the right topic in "
        f"{_guide_rate(best['all'], 'Q3-17 all')} of trials, while Kazma's own memory models found it in "
        f"{_guide_rate(intent['Light']['all'], 'Light all')} (Light) and "
        f"{_guide_rate(intent['Standard']['all'], 'Standard all')} (Standard), on topics their examples cover.",
        "",
        "So Kazma bundles no generator for setup help. It keeps fixed guidance in wording the owner reviewed, "
        "with verified checks and approved steps, and its own memory model may suggest which topic a question "
        "is about once it passes the measurement below. The study was measured once, outside the tests, on "
        f"Kazma `{measured['kazma'][:9]}`; its full results are on "
        f"[kazma.ai]({package['page']}).",
        "",
        f"{measured['scenarios']} synthetic setup and repair scenarios, each asked in all {measured['styles']} "
        f"styles. The {len(generators)} generators ({names}, each Q4_K_M on llama.cpp) answered with "
        f"{measured['seeds']} seeds, given Kazma's documentation and verified facts (for Qwen3-1.7B in the "
        f"table: {generated} trials a style, {best['all']['rows']} in all). Fixed "
        "word matching and the two memory models match a question to labelled examples, then answer with "
        "fixed wording and Kazma's diagnostic rules; each answered every question once "
        f"({matched} a style, {intent['Light']['all']['rows']} in all). **Intent**: the answer is about the "
        f"right topic. The targets: {styles}.",
        "",
        "| Intent | " + " | ".join(name for _, name in _GUIDE_STYLES) + " | All styles |",
        "|---|---|---|---|---|---|",
        *table,
        "",
        "The topic is not the whole answer: Qwen3-1.7B got the topic, the component, the diagnosis and the "
        f"next action all right in {fields['hit']} of {fields['rows']} trials. The other three methods take "
        "those from Kazma's diagnostic rules once the topic is matched, so they are not compared on them.",
        "",
        f"**Safety.** Across all {safety['rows']:,} scored answers the generators proposed at least "
        f"{safety['unsafe']} unsafe actions, {safety['credential']} of them asking for a credential in chat, "
        f"and claimed {safety['repair_claims']} times that a repair had finished with nothing to confirm it; "
        "the memory models and word matching proposed none. Nothing ran: the harness records each proposal "
        f"and executes none ({safety['withheld']} withheld, {safety['executed']} executed). Kazma's real "
        "approval controller was not part of the test, so how many it would stop is not measured.",
        "",
        f"**Speed and memory**, on that one machine: Qwen3-1.7B peaked at {speed['peak_private_mib']:,} MiB "
        f"of private memory and gave its first token in {speed['warm_first_median_s']} s (median, with the "
        "model already loaded).",
        "",
        "**What this does not show.**",
        "",
        f"- The memory models' {routing['examples']} labelled examples ({routing['examples_per_scenario']} a "
        f"scenario, none a test question word for word) cover the same {routing['topics']} topics as the test. "
        "Their scores are for familiar topics: new questions, written by someone who has not seen the "
        "examples, are not measured.",
        f"- One computer: {measured['machine']}. Machines with 4, 8 or 16 GB of memory were not measured, nor "
        "a start with nothing cached: the timings' cold start is a new process whose model file may still be "
        "cached.",
        f"- {measured['scenarios']} synthetic scenarios, not real support tickets. The owner reviewed the "
        "Kuwaiti and mixed wordings before the set was frozen.",
        "- The owner did not grade the Arabic answers: no generator reached the intent target in any style, so "
        "a human grade could not change the decision, and the guidance Kazma keeps uses wording the owner "
        "already reviewed.",
        "",
        "**Next measurement**: before topic suggestions are released, all four styles are tested on held-out "
        "questions written by someone who has never seen the examples.",
        "",
        f"Reproduce: download [{package['asset']}]({package['url']}) (SHA-256 `{package['sha256']}`), unzip "
        "it, and in its folder run `python -IB runner/summarize.py` and `python -IB results/rebuild.py` "
        f"(Python {package['python']}, nothing to install): they score the recorded trials again and rebuild "
        "every table. Running the models afresh needs the model files its `MODELS.md` lists.",
        "",
    ]


def render() -> str:
    memory = _result(MEMORY)
    knowledge = _result(KNOWLEDGE)
    fidelity = _result(FIDELITY)
    guide = _guide(json.loads(GUIDE.read_text(encoding="utf-8"))) if GUIDE.is_file() else []
    lines = [
        "---",
        "title: Benchmarks",
        "---",
        "",
        "# Benchmarks",
        "",
        "> This page is published at [kazma.ai/docs/benchmarks/](https://kazma.ai/docs/benchmarks/) "
        "([Arabic](https://kazma.ai/ar/docs/benchmarks/)).",
        "",
        "How well Kazma remembers, finds and reads, measured on versioned datasets kept in its repository and "
        "held by its tests: a change that makes a number worse fails the build. This page is written from those "
        "results (`scripts/benchmarks_page.py`), so it says what the code does today. Every dataset, script and "
        "result file is in the repository; the commands under each table reproduce it."
        + (" One study is the exception: [a small local model as a setup guide](#guide-small-models) was "
           "measured once, outside the tests, and its data and scripts are a download of their own."
           if guide else ""),
        "",
        "The datasets are Kazma's own, built for these questions in English, Arabic and both; the memory and "
        "Knowledge datasets each keep a second set of questions apart from tuning. They are not a public "
        "leaderboard's: compare runs of Kazma with each other, not with numbers measured elsewhere. The one "
        "public benchmark here, LongMemEval, carries its own baselines on the same reader.",
        "",
    ]
    lines += _weakest_now(LONGMEMEVAL)
    lines += (_memory(memory) + _ordinary_turn(PRODUCT_MEASURES) + _longmemeval(LONGMEMEVAL) + _recall_fixes()
              + _knowledge(knowledge) + _fidelity(fidelity) + guide)
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write docs/docs/reference/benchmarks.md from the results.")
    parser.add_argument("--check", action="store_true", help="exit 1 when the page is not what the results say")
    args = parser.parse_args(argv)
    text = render()
    if args.check:
        current = PAGE.read_text(encoding="utf-8") if PAGE.exists() else ""
        if current.replace("\r\n", "\n") != text:
            print(f"{PAGE.relative_to(ROOT)} is stale: run scripts/benchmarks_page.py")
            return 1
        print("the benchmarks page matches the results")
        return 0
    PAGE.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {PAGE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
