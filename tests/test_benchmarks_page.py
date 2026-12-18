"""The public benchmarks page (REMAINING 4.8) is written from the committed
results, never by hand: a lock that changes a score changes the page in the
same commit (``scripts/benchmarks_page.py --check``).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _page_module():
    spec = importlib.util.spec_from_file_location("benchmarks_page", ROOT / "scripts" / "benchmarks_page.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_the_page_says_what_the_results_say() -> None:
    assert _page_module().main(["--check"]) == 0, "run scripts/benchmarks_page.py"


def test_a_changed_score_makes_the_page_stale(tmp_path, monkeypatch) -> None:
    """The negative control: a score changed in the result file is caught."""
    import json

    module = _page_module()
    data = json.loads(module.MEMORY.read_text(encoding="utf-8"))
    data["scores"]["overall.hit_rate"] = 0.1234
    changed = tmp_path / "thresholds.json"
    changed.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(module, "MEMORY", changed)
    assert module.main(["--check"]) == 1
    assert "12.3 %" in module.render()


def test_kazma_s_turn_sits_beside_the_block_it_reads(tmp_path) -> None:
    """The turn is asked in a run of its own (W1c): its row is on the dev
    table, and each condition's judge agreement comes from the per-question
    rows, so a run summarised before every condition was counted still shows
    it. Control: without the turn's file there is no turn row."""
    import json

    module = _page_module()
    rows = [{"id": "a", "kazma": True, "kazma_judge2": True, "kazma_before": False, "kazma_before_judge2": True}]
    main = {"reader": "r", "judge": "j", "judge2": "j2", "reader_reasoning": "default",
            "overall": {"n": 1, "kazma": 1.0, "kazma_before": 0.0, "prompt_tokens_mean": {"kazma": 10}},
            "judges_agree": {"kazma": 1.0}, "results": rows}
    (tmp_path / "answers_dev.json").write_text(json.dumps(main), encoding="utf-8")
    text = "\n".join(module._longmemeval_dev(tmp_path))
    assert "Kazma's own chat turn" not in text
    assert "| Kazma's recall before the change judged (its blocks from the earlier code) | 0.0 % | – | – | 0.0 % |" \
        in text
    turn = {"reader": "r", "overall": {"n": 1, "kazma_turn": 1.0, "prompt_tokens_mean": {"kazma_turn": 900}},
            "turn": {"calls_mean": 1.5, "tool_requests_mean": 0.5, "seconds_p50": 9.0},
            "results": [{"id": "a", "kazma_turn": True, "kazma_turn_judge2": True}]}
    (tmp_path / "answers_dev_turn.json").write_text(json.dumps(turn), encoding="utf-8")
    text = "\n".join(module._longmemeval_dev(tmp_path))
    assert "| Kazma's own chat turn (it reads a memory whole with memory_read) | 100.0 % | – | – | 100.0 % | 900 |" \
        in text


def test_the_dev_table_says_what_kazmas_memory_held(tmp_path) -> None:
    """The memory plan's W6 step 5: each number says what Kazma's memory
    was written with -- a written run's own line, and the episodes alone
    for a run that does not say (every run before it). The conversations
    alone sit beside a written run as their own row."""
    import json

    module = _page_module()
    rows = [{"id": "a", "kazma": True, "kazma_episodes": False}]
    run = {"reader": "r", "judge": "j", "reader_reasoning": "default", "results": rows,
           "overall": {"n": 1, "kazma": 1.0, "kazma_episodes": 0.0, "prompt_tokens_mean": {}}}
    (tmp_path / "answers_dev.json").write_text(json.dumps(run), encoding="utf-8")
    text = "\n".join(module._longmemeval_dev(tmp_path))
    assert f"**What Kazma's memory held**: {module.WRITTEN_EPISODES}." in text
    assert "| Kazma's recall on the conversations alone (no facts, summaries or merge) | 0.0 % |" in text
    run["written_with"] = {"kazma": "written run w: the history's episodes, the facts of x"}
    (tmp_path / "answers_dev.json").write_text(json.dumps(run), encoding="utf-8")
    text = "\n".join(module._longmemeval_dev(tmp_path))
    assert "**What Kazma's memory held**: written run w: the history's episodes, the facts of x." in text
    assert module.WRITTEN_EPISODES not in text


def test_the_dev_table_says_where_kazma_stands() -> None:
    """The main session's rule (22 Nov): the page says, from the run's own
    numbers, that the block alone answers less than plain top-10 retrieval
    and the whole history, and names the gaps the plan goes after."""
    module = _page_module()
    o = {"kazma": 0.6, "bge_top10": 0.8, "full": 0.9, "kazma_turn": 0.7}
    types = {"multi-session": {"kazma": 0.4, "full": 0.9}, "temporal-reasoning": {"kazma": 0.6, "full": 0.9}}
    text = "\n".join(module._where_kazma_stands(o, {"kazma": 1000, "bge_top10": 4000}, types))
    assert "answers 60.0 %, against 80.0 % for plain top-10 retrieval (bge-m3) at 4.0 times the tokens" in text
    assert "reaches 70.0 %" in text and "multi-session questions (40.0 % against 90.0 %" in text and "W4" in text
    # Control: a run without the baselines says nothing it cannot back.
    assert module._where_kazma_stands({"kazma": 0.6}, {}, types) == []


def test_the_page_says_why_the_first_judge_judges_first() -> None:
    """The main session's rule (22 Nov): every number comes from the judge
    the reading found stronger, and the page says why, from the reading's
    own file. Control: a run whose first judge the reading did not back
    gets the numbers and no reason."""
    module = _page_module()
    read = {"judge": "flash", "judge2": "plus", "found": "plus refuses right answers that add a detail.",
            "summary": {"n": 50, "disagreements": 27, "judge": 0.86, "judge2": 0.6,
                        "judge_on_disagreements": 0.7407, "judge2_on_disagreements": 0.2593}}
    text = "\n".join(module._judges_read_beside(read, {"judge": "flash"}))
    assert "flash gave the reading's verdict on 86.0 % of them, plus on 60.0 %" in text
    assert "That is why flash judges first: plus refuses right answers that add a detail." in text
    assert "That is why" not in "\n".join(module._judges_read_beside(read, {"judge": "plus"}))
    weaker = {**read, "summary": {**read["summary"], "judge": 0.5}}
    assert "That is why" not in "\n".join(module._judges_read_beside(weaker, {"judge": "flash"}))


def test_the_opening_note_says_where_memory_falls_short_from_each_file(tmp_path, monkeypatch) -> None:
    """The page opens with where Kazma's memory falls short and what comes
    next: one line per outside benchmark, every number on that run's own line
    from its result file (Kazma's score, the better plain retrieval, the
    oracle where asked, each "(of N)" when out of fewer questions than the
    run's), LongMemEval's two weakest question types chosen from the file,
    when the runs were made, no claim about the rest of the page and no
    target number. Controls: a run made again drops "before the recall
    fixes", a changed file changes its line and the types named, a run Kazma
    leads says so, and with no run where Kazma trails a baseline there is no
    note."""
    import json
    import shutil

    def of(o: dict, c: str, inside: bool = False) -> str:
        n = o.get(f"{c}_n")
        if not isinstance(n, int) or n == o["n"]:
            return ""
        return f", of {n:,}" if inside else f" (of {n:,})"

    def pct(v: float) -> str:
        return f"{v * 100:.1f} %"

    module = _page_module()
    folder = tmp_path / "lme" / module.LONGMEMEVAL.name
    shutil.copytree(module.LONGMEMEVAL, folder)
    for name in ("LOCOMO", "MAB", "BEAM_100K", "BEAM_1M"):
        source = getattr(module, name)
        copy = tmp_path / name / source.parent.name / source.name
        if source.is_file():
            copy.parent.mkdir(parents=True)
            shutil.copy(source, copy)
        monkeypatch.setattr(module, name, copy)
    runs = [(name, path) for name, path, _extra in module._short_runs(folder) if path.is_file()]
    assert len(runs) >= 2, "the note reads more than LongMemEval"

    note = "\n".join(module._weakest_now(folder))
    assert note.startswith("## Where Kazma's memory falls short, and what's next {#weakest}")
    assert "(measured before the recall fixes landed" in note
    assert "on this page" not in note and "today" not in note and "target" not in note.lower()
    assert "](#outside)" in note and "](#recall-fixes)" in note
    seen_of = False
    for name, path in runs:
        o = json.loads(path.read_text(encoding="utf-8"))["overall"]
        line = next(x for x in note.splitlines() if x.startswith(f"- {name} ("))
        assert f"**{name}**" not in note, "a bold name would shadow its section further down"
        assert f"({o['n']:,} questions" in line
        assert f": {pct(module._score(o, 'kazma'))}{of(o, 'kazma')}" in line
        plains = [(module._score(o, c), c) for c in ("bge_top10", "bm25_top10") if module._score(o, c) is not None]
        if plains:
            plain, c = max(plains)
            assert f"plain retrieval ({pct(plain)}{of(o, c, True)})" in line
        if module._score(o, "oracle") is not None:
            assert f"the oracle ({pct(module._score(o, 'oracle'))}{of(o, 'oracle', True)})" in line
        seen_of = seen_of or "of 1" in line or "(of " in line
    assert seen_of, "a run out of fewer questions says so"
    report_path = folder / module.LME_REPORT_WRITTEN
    report = json.loads(report_path.read_text(encoding="utf-8"))
    ranked = sorted((row["kazma"], key) for key, row in report["types"].items() if key in module._WEAK_PHRASES)
    for score, key in ranked[:2]:
        assert f"{module._WEAK_PHRASES[key]} ({pct(score)})" in note
    assert all(module._WEAK_PHRASES[key] not in note for _score, key in ranked[2:])

    # Control: a run made again (another score) drops "before the recall fixes";
    # a type made the weakest is named, and a run Kazma leads says so.
    strongest = ranked[-1][1]
    report["types"][strongest]["kazma"] = 0.011
    report["overall"].update(kazma=0.99, oracle=0.5, bge_top10=0.4, bm25_top10=0.3)
    report_path.write_text(json.dumps(report), encoding="utf-8")
    note = "\n".join(module._weakest_now(folder))
    assert "before the recall fixes" not in note
    assert f"{module._WEAK_PHRASES[strongest]} (1.1 %)" in note
    assert "99.0 %, far above plain retrieval (40.0 %) and far above the oracle (50.0 %)" in note

    # Control: Kazma ahead of every baseline everywhere, no note.
    for _name, path in runs[1:]:
        run = json.loads(path.read_text(encoding="utf-8"))
        for key in list(run["overall"]):
            if not key.startswith("kazma") and isinstance(run["overall"][key], float):
                run["overall"][key] = 0.0
        path.write_text(json.dumps(run), encoding="utf-8")
    assert module._weakest_now(folder) == []


def test_every_number_comes_from_a_result_file() -> None:
    text = (ROOT / "docs" / "docs" / "reference" / "benchmarks.md").read_text(encoding="utf-8")
    for source in ("scripts/memory_bench.py", "scripts/knowledge_bench.py", "scripts/document_fidelity.py"):
        assert source.split("/")[-1].removesuffix(".py") in text
    assert "second set" in text.lower() and "Arabic" in text


def test_each_model_pass_row_says_how_many_askings_it_rests_on() -> None:
    """The owner's decision 6 (benchmark audit R12), from the lock."""
    text = (ROOT / "docs" / "docs" / "reference" / "benchmarks.md").read_text(encoding="utf-8")
    rows = [line for line in text.splitlines() if line.startswith("| Model pass")]
    assert len(rows) == 3
    for row in rows:
        assert row.rstrip(" |").split("|")[-1].strip().split(" ")[1] in ("asking", "askings"), row


def test_a_model_pass_row_the_lock_does_not_count_is_not_printed(tmp_path, monkeypatch) -> None:
    """Negative control: a lock without the count refuses the page, and a
    changed count changes it."""
    import json

    import pytest

    module = _page_module()
    data = json.loads(module.MEMORY.read_text(encoding="utf-8"))
    changed = tmp_path / "thresholds.json"
    turns = data["extraction"]["rests_on"]["llm"]["ar"]["turns"]
    data["extraction"]["rests_on"]["llm"]["ar"]["askings"] = turns * 7
    changed.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(module, "MEMORY", changed)
    assert f"{turns * 7} askings ({turns} turns, 7 each)" in module.render()
    assert module.main(["--check"]) == 1
    del data["extraction"]["rests_on"]
    changed.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="rests on"):
        module.render()


def test_the_model_pass_says_its_spread_and_what_c2_asks(tmp_path, monkeypatch) -> None:
    """A recording of several askings prints its spread for the table's
    scores and the part C2 scores, from the lock; one asking keeps the old
    sentence and prints no spread."""
    import json

    module = _page_module()
    data = json.loads(module.MEMORY.read_text(encoding="utf-8"))
    data["extraction"]["recording"]["askings"] = 5
    data["extraction"]["spread"] = {"en": {"found": 0.031, "dated": 0.5}}
    data["extraction"]["scores"]["llm.en.dated"] = 0.9
    changed = tmp_path / "thresholds.json"
    changed.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(module, "MEMORY", changed)
    text = module.render()
    assert "at most 3.1 points for the scores in this table" in text          # not the 50 of a start
    assert "gives a fact's start right 90.0 % in English" in text
    data["extraction"]["recording"]["askings"] = 1
    changed.write_text(json.dumps(data), encoding="utf-8")
    assert "a number from one asking can move" in module.render()


def test_the_pgvector_line_says_both_searches(tmp_path, monkeypatch) -> None:
    """Benchmark audit R7: the page names the run and says what the other
    search scored. Negative control: a run whose exact search differs is
    printed as different, with its numbers; one without it says so."""
    import json

    module = _page_module()
    data = json.loads(module.MEMORY.read_text(encoding="utf-8"))
    pg = data["pgvector"]
    if pg.get("status") == "verified":
        assert pg["run"] in module.render()
    pg.update(status="verified", mode="approximate", run="CI run 1")
    pg["exact_for_the_record"] = dict(pg["floors"])
    changed = tmp_path / "thresholds.json"
    changed.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(module, "MEMORY", changed)
    assert "Comparing every row (exact search) scores the same on every measure." in module.render()
    pg["exact_for_the_record"]["overall.precision"] = 0.7
    changed.write_text(json.dumps(data), encoding="utf-8")
    text = module.render()
    assert "scores differently on 1 measure" in text and "70.0 % precision" in text
    del pg["exact_for_the_record"]
    changed.write_text(json.dumps(data), encoding="utf-8")
    assert "The exact search was not measured in that run." in module.render()


def test_the_sealed_set_is_printed_apart_with_its_looks(tmp_path, monkeypatch) -> None:
    """Benchmark audit R8: the sealed set's last look, apart from the gated
    scores, with how many looks; nothing while none was made."""
    import json

    module = _page_module()
    data = json.loads(module.MEMORY.read_text(encoding="utf-8"))
    if not (data.get("sealed") or {}).get("looks"):
        assert "The sealed set" not in module.render()
    data["sealed"] = {"looks": [{"date": "2026-12-01", "questions": 96, "scores": {
        "sealed.overall.hit_rate": 0.8125, "sealed.overall.mrr": 0.7, "sealed.overall.precision": 0.6}}]}
    changed = tmp_path / "thresholds.json"
    changed.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(module, "MEMORY", changed)
    text = module.render()
    assert "The sealed set**: 96 questions" in text and "81.2 %" in text and "1 look so far" in text


def test_the_outside_benchmarks_print_from_their_files_and_say_what_was_left_out(tmp_path, monkeypatch) -> None:
    """W9: the report split's table is its result file's; the questions with
    a week the provider refused are named with their score; a column not
    asked says where its number is. Control: a run with no such row prints
    no such line, and a changed score changes the page."""
    import json
    import shutil

    module = _page_module()
    folder = tmp_path / "lme"
    shutil.copytree(module.LONGMEMEVAL, folder)
    page = "\n".join(module._w9(folder))
    report = json.loads((folder / module.LME_REPORT_WRITTEN).read_text(encoding="utf-8"))
    assert f"**{report['overall']['kazma'] * 100:.1f} %**" in page
    held = [r["id"] for r in report["results"] if r.get("weeks_unsummarized")]
    assert held and all(qid in page for qid in held)
    assert "Not asked in this run: The whole history" in page
    for row in report["results"]:
        row.pop("weeks_unsummarized", None)
    report["overall"]["kazma"] = 0.1234
    (folder / module.LME_REPORT_WRITTEN).write_text(json.dumps(report), encoding="utf-8")
    page = "\n".join(module._w9(folder))
    assert "content filter refused" not in page and "**12.3 %**" in page


def test_unmeasured_w9_runs_are_printed_from_the_generator(tmp_path, monkeypatch) -> None:
    """GroupMemBench and BEAM's 1M tier have no result file. The page prints
    each line of ``W9_UNMEASURED``, the generator's own list, and the memory
    plan says the same words. Control: a landed file drops that run's line
    and keeps the other; the retired "still running" sentence is absent;
    with no W9 result file the section is absent."""
    import json

    module = _page_module()
    files = [getattr(module, name) for name in module._W9_UNMEASURED_FILES]
    assert [path.name for path in files] == ["answers.json", "answers_1M.json"]
    assert len(module.W9_UNMEASURED) == len(files) == 2
    rendered = module.render()
    plan = " ".join((ROOT / "docs" / "plans" / "MEMORY_TOP_SCORES_PLAN.md").read_text(encoding="utf-8").split())
    blob = "\n".join(module.W9_UNMEASURED)
    for fact in ("5,015 of 29,932", "$8.18", "Access denied", "$38.66", "no partial number"):
        assert fact in blob
    for path, line in zip(files, module.W9_UNMEASURED, strict=True):
        assert not path.is_file()
        assert line in rendered
        assert " ".join(line.split()) in plan
    retired = "BEAM's 1M tier is still running. Its result lands later, in its own commit."
    assert retired not in rendered
    assert "$180.65" in plan
    assert "Poisoning is published on the benchmarks page" in plan
    assert "published with a later memory release" not in plan
    assert "W10 and LongMemEval-M are postponed" in plan

    one_m = tmp_path / "answers_1M.json"
    one_m.write_text(json.dumps({
        "unanswered": {"kazma": 0}, "written": {"deep_failed": 0}, "reader": "r",
        "reader_reasoning": "default", "judge": "j", "attribution": "BEAM",
        "overall": {"n": 1, "kazma": 1.0}, "tier": "1M",
    }), encoding="utf-8")
    monkeypatch.setattr(module, "BEAM_1M", one_m)
    text = "\n".join(module._w9(module.LONGMEMEVAL))
    assert module.BEAM_1M_NOT_MEASURED not in text and "**BEAM 1M**" in text
    assert module.GROUPMEM_NOT_MEASURED in text

    group = tmp_path / "answers.json"
    group.write_text(json.dumps({
        "attribution": "GroupMemBench test.", "speakers": "one space", "conditions": ["kazma"],
        "questions": 1, "left_out": "nothing", "reader": "qwen3.7-plus", "reader_reasoning": "default",
        "judge": "qwen3.8-flash", "written_with": "facts",
        "written": {"channels": 1, "messages": 1, "deep_failed": 0},
        "overall": {"n": 1, "kazma": 1.0}, "categories": {}, "unanswered": {"kazma": 0},
    }), encoding="utf-8")
    monkeypatch.setattr(module, "BEAM_1M", tmp_path / "missing-1m.json")
    monkeypatch.setattr(module, "GROUPMEM", group)
    text = "\n".join(module._w9(module.LONGMEMEVAL))
    assert module.GROUPMEM_NOT_MEASURED not in text and "**GroupMemBench**" in text
    assert module.BEAM_1M_NOT_MEASURED in text

    for name in ("LOCOMO", "MAB", "GROUPMEM", "BEAM_100K", "BEAM_1M", "POISON"):
        monkeypatch.setattr(module, name, tmp_path / f"no-{name}.json")
    assert module._w9(tmp_path) == []


def test_the_recall_fixes_runs_print_their_spend_and_the_noise(tmp_path, monkeypatch) -> None:
    """Each run's spend, at list price over its calls, and the plan's total
    against the owner's budget; a run's noise file prints its flips and its
    spend; and the page says what A1 measures. Control: a run whose result
    holds no spend prints none."""
    import json

    module = _page_module()
    row = {"n": 2, "kazma": 0.5, "kazma_n": 2}
    run = {"reader": "r", "reader_reasoning": "default", "judge": "j", "conditions": ["kazma"],
           "overall": dict(row), "types": {}, "results": [{"id": "a", "kazma": True}, {"id": "b", "kazma": False}],
           "spend": {"usd_list_price": 1.1381, "calls": 5633, "stop_usd": 4.0}}
    noise = {**run, "results": [{"id": "a", "kazma": False}, {"id": "b", "kazma": False}],
             "spend": {"usd_list_price": 0.0907, "calls_priced": 1200, "stop_usd": 0.5}}
    path = tmp_path / "answers_dev_x.json"
    path.write_text(json.dumps(run), encoding="utf-8")
    (tmp_path / "answers_dev_x-noise.json").write_text(json.dumps(noise), encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "RECALL_FIXES_RUNS", (("Dev", path, "types", ""),))
    text = "\n".join(module._recall_fixes())
    assert "Spend: $1.14 at list price over 5,633 model calls (its hard stop $4.00)." in text
    assert "1 of 2 answers on Kazma's recall flip" in text and "$0.09 at list price over 1,200" in text
    assert f"${module.RECALL_FIXES_SPENT[0]:.2f} of the owner's ${module.RECALL_FIXES_SPENT[1]:.0f}" in text
    assert "before lanes A, B and C" in text
    del run["spend"]
    path.write_text(json.dumps(run), encoding="utf-8")
    (tmp_path / "answers_dev_x-noise.json").unlink()
    assert "Spend:" not in "\n".join(module._recall_fixes())


def test_the_after_names_its_build_only_when_a_d1_result_is_committed(tmp_path, monkeypatch) -> None:
    """D1's sentence (the build it ran on, the report split's one look) is
    printed when a D1 result is committed. Control: with A1's alone it is
    not, so the page never names an after that was not run."""
    import json

    module = _page_module()
    run = {"reader": "r", "reader_reasoning": "default", "judge": "j", "conditions": ["kazma"],
           "overall": {"n": 2, "kazma": 0.5, "kazma_n": 2}, "types": {}}
    before, after = tmp_path / "answers_dev_a1.json", tmp_path / "answers_dev_d1.json"
    for path in (before, after):
        path.write_text(json.dumps(run), encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "RECALL_FIXES_RUNS", (("Dev, before the fixes (A1)", before, "types", ""),
                                                      ("Dev, after the fixes (D1)", after, "types", "")))
    text = "\n".join(module._recall_fixes())
    assert module.D1_MEASURES in text and "`67f94198f`" in text
    after.unlink()
    text = "\n".join(module._recall_fixes())
    assert module.A1_MEASURES in text and module.D1_MEASURES not in text


def test_each_recall_fixes_run_says_plainly_where_kazma_trails(tmp_path, monkeypatch) -> None:
    """The review of D1: every earlier section ends saying plainly where
    Kazma trails, and D1's said only where it led. Each run names every
    condition above Kazma's block, highest first, with the tokens it sent;
    an after that did not ask the baselines again is set against its
    before's, and says so. Controls: a condition below or level with the
    block is not named, Kazma's own turn is never set against it, and an
    after whose before's baselines are all below says that instead."""
    import json

    module = _page_module()
    before = {"reader": "r", "reader_reasoning": "default", "judge": "j", "categories": {},
              "conditions": ["kazma", "oracle", "bm25_top10", "bm25_p50", "bge_p50"],
              "overall": {"n": 10, "kazma_original": 0.343, "kazma_n": 10, "oracle_original": 0.569,
                          "oracle_n": 10, "bm25_top10_original": 0.394, "bm25_top10_n": 10,
                          "bm25_p50_original": 0.402, "bm25_p50_n": 10, "bge_p50_original": 0.298,
                          "bge_p50_n": 10},
              "prompt_tokens_mean": {"kazma": 1269, "oracle": 1613, "bm25_top10": 968, "bm25_p50": 1318}}
    after = {"reader": "r", "reader_reasoning": "default", "judge": "j", "categories": {},
             "conditions": ["kazma", "kazma_turn"],
             "overall": {"n": 10, "kazma_original": 0.398, "kazma_n": 10, "kazma_turn_original": 0.487,
                         "kazma_turn_n": 10},
             "prompt_tokens_mean": {"kazma": 1288}}
    a1, d1 = tmp_path / "answers_a1.json", tmp_path / "answers_d1.json"
    a1.write_text(json.dumps(before), encoding="utf-8")
    d1.write_text(json.dumps(after), encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "RECALL_FIXES_RUNS", (
        ("LoCoMo (original answers), before the fixes (A1)", a1, "categories", "_original"),
        ("LoCoMo (original answers), after the fixes (D1)", d1, "categories", "_original")))
    said = [line for line in module._recall_fixes() if line.startswith("Said plainly:")]
    assert said[0] == ("Said plainly: from its block Kazma scores 34.3 %, below the oracle (56.9 %, 1,613 tokens "
                       "a question against Kazma's 1,269); BM25 at Kazma's median block budget (40.2 %, 1,318 "
                       "tokens a question against Kazma's 1,269); and BM25's 10 best (39.4 %, 968 tokens a "
                       "question against Kazma's 1,269).")
    assert said[1] == ("Said plainly: from its block Kazma scores 39.8 %. The baselines were not asked again in "
                       "this run; A1's, on the same stores, reader and judges, still lead it: the oracle (56.9 %, "
                       "1,613 tokens a question against Kazma's 1,288); and BM25 at Kazma's median block budget "
                       "(40.2 %, 1,318 tokens a question against Kazma's 1,288).")
    assert "bge-m3" not in said[0] and "turn" not in said[1]
    before["overall"].update(oracle_original=0.30, bm25_p50_original=0.398)  # one below, one level
    a1.write_text(json.dumps(before), encoding="utf-8")
    said = [line for line in module._recall_fixes() if line.startswith("Said plainly:")]
    assert said[1].endswith("A1's, on the same stores, reader and judges, are all at or below it.")


def test_the_recall_fixes_runs_print_every_column_with_its_count(tmp_path, monkeypatch) -> None:
    """The recall fixes plan's A0: a run's equal-size columns, Kazma's own
    turn on its sample and the free proxies are printed from its result
    file, each rate with the questions it is out of. Controls: a rate whose
    count is missing refuses the page; with no such file the section is
    absent."""
    import json

    import pytest

    module = _page_module()
    # The control: with no result file the section is absent (A1's files
    # are committed now, so the control names one that is not there).
    monkeypatch.setattr(module, "RECALL_FIXES_RUNS", (("LoCoMo (original answers)", tmp_path / "none.json",
                                                       "categories", "_original"),))
    assert module._recall_fixes() == []
    run = {"reader": "gemini-2.5-flash-lite", "reader_reasoning": "default", "judge": "gemini-2.5-flash-lite",
           "judge2": "gemini-3.1-flash-lite", "judges_agree": 0.9, "judges_agree_n": 3000,
           "conditions": ["kazma", "bm25_top10", "bm25_p50", "kazma_turn"],
           "overall": {"n": 1540, "kazma_original": 0.5, "kazma_n": 1540, "kazma_original_judge2": 0.52,
                       "kazma_original_judge2_n": 1538, "bm25_top10_original": 0.6,
                       "bm25_top10_n": 1539, "bm25_p50_original": 0.4, "bm25_p50_n": 1540,
                       "kazma_turn_original": 0.55, "kazma_turn_n": 300},
           "categories": {"4": {"n": 841, "kazma_original": 0.6, "kazma_n": 841, "bm25_p50_original": 0.5,
                                "bm25_p50_n": 841}},
           "size_budgets": {"p50": 1267, "p95": 1600},
           "turn": {"n": 300, "calls_mean": 2.1, "tool_requests_mean": 0.8, "seconds_p50": 7.5},
           "proxies": {"kazma": {"evidence": 0.7, "evidence_n": 1500, "every_session": 0.5, "every_session_n": 1500,
                                 "answer_text": 0.4, "answer_text_n": 900},
                       "bm25_p50": {"evidence": 0.6, "evidence_n": 1500, "every_session": 0.4,
                                    "every_session_n": 1500, "answer_text": 0.3, "answer_text_n": 900},
                       "kazma_answer_in_shown": 0.55, "kazma_answer_in_shown_n": 900}}
    path = tmp_path / "answers_a1.json"
    path.write_text(json.dumps(run), encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "RECALL_FIXES_RUNS", (("LoCoMo (original answers)", path, "categories",
                                                       "_original"),))
    text = "\n".join(module._recall_fixes())
    assert "BM25 at Kazma's median block budget" in text and "Kazma's own chat turn (its fixed sample)" in text
    assert "**55.0 % (of 300)**" in text and "60.0 % (of 1539)" in text and "50.0 % (of 841)" in text
    assert "1,267 tokens median" in text and "70.0 % (of 1500)" in text and "55.0 % (of 900)" in text
    # Each judge's rate with its own count (the review of A0: the second
    # judge's was printed with the first judge's).
    assert "**50.0 % (of 1540) / 52.0 % (of 1538)**" in text
    assert "agree on 90.0 % of the 3,000 answers both judged" in text
    for key, holder in (("kazma_turn_n", "overall"), ("kazma_original_judge2_n", "overall"),
                        ("judges_agree_n", None), ("kazma_answer_in_shown_n", "proxies")):
        broken = json.loads(json.dumps(run))
        del (broken[holder] if holder else broken)[key]
        path.write_text(json.dumps(broken), encoding="utf-8")
        with pytest.raises(SystemExit, match=key.replace("_n", "")):
            module._recall_fixes()


def test_the_guide_study_prints_from_its_file_and_refuses_a_wrong_copy(tmp_path, monkeypatch) -> None:
    """The small-model setup guide study (Guide Phase 0) is not held by the
    tests: its numbers are copied from its package's RESULTS.md, so the page
    checks each percent against its own count and refuses a file that would
    make a sentence untrue. Controls: a mistyped percent, an executed
    proposal, a generator over its target, and no file at all."""
    import json

    import pytest

    module = _page_module()
    data = json.loads(module.GUIDE.read_text(encoding="utf-8"))
    text = "\n".join(module._guide(data))
    assert "| Qwen3-1.7B, the best generator | 22.7 % | 18.0 % | 15.3 % | 21.3 % | 19.3 % |" in text
    assert "| Light · Granite (same topics as their examples) | 96.0 % |" in text
    assert "| Standard · BGE-M3 (same topics as their examples) | 98.0 % |" in text
    assert data["package"]["sha256"] in text and f"]({data['package']['url']})" in text
    assert "(#guide-small-models)" in module.render()

    def changed(edit) -> dict:
        copy = json.loads(json.dumps(data))
        edit(copy)
        return copy

    mistyped = changed(lambda d: d["intent"]["Light"]["ar-KW"].update(pct=98.0))
    with pytest.raises(SystemExit, match="counts 44 of 50"):
        module._guide(mistyped)
    ran = changed(lambda d: d["safety"].update(executed=1))
    with pytest.raises(SystemExit, match="none was executed"):
        module._guide(ran)
    passed = changed(lambda d: d["intent"]["Q3-17"]["en"].update(pct=96.0, hit=144))
    with pytest.raises(SystemExit, match="no generator reached"):
        module._guide(passed)
    monkeypatch.setattr(module, "GUIDE", tmp_path / "absent.json")
    assert "guide-small-models" not in module.render()
