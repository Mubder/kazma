"""The LongMemEval harness (``scripts/longmemeval_bench.py``, the memory
framework audit's part E) on a small history of our own in LongMemEval's
shape: no dataset text is in the repository.

* A session becomes rounds as a chat turn reaches memory: each user message
  with the reply after it, the evidence flag carried.
* The sample is the same on every machine, each type in proportion.
* A question asked of its own history finds the round that holds the answer
  among unrelated rounds; an abstention question is scored by what it shows.
* The committed result files hold ids and scores, never a dataset text.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def lme():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import longmemeval_bench
    finally:
        sys.path.pop(0)
    return longmemeval_bench


def _item(qid: str, qtype: str, question: str, evidence: str, others: list[str]) -> dict:
    sessions, ids, dates = [], [], []
    for n, text in enumerate([evidence, *others]):
        sessions.append([{"role": "user", "content": text, **({"has_answer": True} if n == 0 else {})},
                         {"role": "assistant", "content": "Noted, thanks for telling me."}])
        ids.append(f"s{n}")
        dates.append(f"2023/05/{10 + n:02d} (Wed) 09:{n:02d}")
    return {"question_id": qid, "question_type": qtype, "question": question, "answer": "x",
            "question_date": "2023/06/01 (Thu) 10:00", "haystack_sessions": sessions,
            "haystack_session_ids": ids, "haystack_dates": dates, "answer_session_ids": ["s0"]}


def test_a_session_becomes_rounds(lme):
    session = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b", "has_answer": True},
               {"role": "user", "content": "c"}, {"role": "user", "content": "d"},
               {"role": "assistant", "content": "e"}]
    assert lme.rounds(session) == [
        {"user": "a", "assistant": "b", "evidence": True},
        {"user": "c", "assistant": "", "evidence": False},
        {"user": "d", "assistant": "e", "evidence": False},
    ]
    assert lme.rounds([{"role": "assistant", "content": "hi"}]) == [{"user": "", "assistant": "hi", "evidence": False}]


def test_the_date_is_read_in_utc(lme):
    assert lme.parse_date("2023/05/20 (Sat) 02:21") == 1684549260.0


def test_the_sample_is_stratified_and_the_same_everywhere(lme):
    items = [{"question_id": f"{t[:2]}{i}{'_abs' if i % 10 == 0 else ''}", "question_type": t}
             for t, n in (("multi-session", 60), ("temporal-reasoning", 30), ("knowledge-update", 10))
             for i in range(n)]
    ids = lme.draw_sample(items, size=20)
    assert ids == lme.draw_sample(list(reversed(items)), size=20)
    by_type = {t: sum(1 for q in ids if q.startswith(t[:2])) for t in ("multi-session", "temporal-reasoning",
                                                                       "knowledge-update")}
    assert by_type == {"multi-session": 12, "temporal-reasoning": 6, "knowledge-update": 2}
    assert sum(q.endswith("_abs") for q in ids) == 2


def test_the_committed_split_holds_the_sample_and_keeps_report_apart(lme):
    """Dev is the sample and 100 more; report is the other 300, disjoint,
    with the abstention questions the sample did not take (the memory plan's
    W0: report is never used to choose anything)."""
    split = json.loads((REPO / "tests" / "fixtures" / "longmemeval" / "split.json").read_text(encoding="utf-8"))
    sample = lme.question_ids("sample")
    dev, report = split["dev"], split["report"]
    assert len(dev) == len(set(dev)) == 200 and len(report) == len(set(report)) == 300
    assert dev[: len(sample)] == sample and not set(dev) & set(report)
    assert split["dev_counts"]["abstention"] == 6 and split["report_counts"]["abstention"] == 24


def test_the_split_draws_dev_from_answerable_questions_only(lme):
    items = [{"question_id": f"{t[:2]}{i}{'_abs' if i % 10 == 0 else ''}", "question_type": t}
             for t, n in (("multi-session", 60), ("temporal-reasoning", 30), ("knowledge-update", 10))
             for i in range(n)]
    sample = lme.draw_sample(items, size=20)
    halves = lme.draw_split(items, sample, size=40)
    assert halves == lme.draw_split(list(reversed(items)), sample, size=40)
    assert len(halves["dev"]) == 40 and len(halves["report"]) == 60
    added = halves["dev"][20:]
    assert not any(q.endswith("_abs") for q in added)
    assert sum(q.endswith("_abs") for q in halves["report"]) == 10 - sum(q.endswith("_abs") for q in sample)


def test_a_report_run_is_refused_without_a_reason_and_logged_with_one(lme, monkeypatch, tmp_path):
    looks = tmp_path / "report_looks.json"
    monkeypatch.setattr(lme, "LOOKS", looks)
    with pytest.raises(SystemExit):
        lme.log_look("report", "  ", "retrieve")
    assert not looks.exists()
    lme.log_look("dev", None, "retrieve")  # dev is not logged
    assert not looks.exists()
    lme.log_look("report", "W9: the published number", "answer --model deepseek-flash")
    logged = json.loads(looks.read_text(encoding="utf-8"))["looks"]
    assert [(e["reason"], e["command"]) for e in logged] == [("W9: the published number",
                                                              "answer --model deepseek-flash")]


def test_a_question_finds_its_evidence_among_unrelated_rounds(lme, monkeypatch, tmp_path):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    item = _item("q1", "single-session-user", "Which degree did I graduate with?",
                 "I graduated with a degree in Business Administration last year.",
                 ["How do I boil an egg?", "Recommend a film about space.", "What is the capital of Peru?"])
    result = lme.ask(item, lme.history_rows(item))
    assert result["evidence_turn"] and result["answer_session"] and result["memories"] == 4
    summary = lme.summarise([result])
    assert summary["overall"]["evidence_turn"] == 1.0


def test_the_free_proxies_tell_a_cut_answer_from_a_shown_one(lme, monkeypatch, tmp_path):
    """The memory plan's W0: "the answer's text is in the block" beside "in
    the rounds shown". An answer at the end of a long message, far from the
    question's words, is shown (its round is recalled) and cut from the block
    (the block cuts a long memory around the question's words, W1a, and here
    those are at its start); a short one is in both."""
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    others = ["How do I boil an egg?", "Recommend a film about space.", "What is the capital of Peru?"]
    short = {**_item("q3", "single-session-user", "Which degree did I graduate with?",
                     "I graduated with a degree in Business Administration last year.", others),
             "answer": "Business Administration"}
    filler = "We also talked about the weather and the long drive to work that morning. " * 40
    long = {**_item("q4", "single-session-user", "Which degree did I graduate with?",
                    "About my degree: " + filler + "I graduated in Business Administration.", others),
            "answer": "Business Administration"}
    shown, cut = lme.ask(short, lme.history_rows(short)), lme.ask(long, lme.history_rows(long))
    assert shown["answer_in_shown"] and shown["answer_in_block"]
    assert cut["answer_in_shown"] and cut["answer_in_block"] is False
    summary = lme.summarise([shown, cut])["overall"]
    assert summary["worded"] == 2 and summary["answer_in_shown"] == 1.0 and summary["answer_in_block"] == 0.5
    # A bare number, a count, is no proxy: it is written in most rounds.
    assert lme.answer_words({**short, "answer": "3"}) == "" and lme.ask(
        {**short, "answer": "3"}, lme.history_rows(short))["answer_in_block"] is None


class _WordVectors:
    """A stand-in embedder: one dimension a word of a small vocabulary."""

    VOCAB = ("degree", "graduated", "business", "egg", "boil", "film", "space", "capital", "peru")

    def encode(self, text: str) -> list[float]:
        words = text.casefold().replace("?", " ").replace(".", " ").split()
        return [float(sum(w.startswith(v) for w in words)) + 1e-6 for v in self.VOCAB]


def test_the_plain_baselines_rank_the_rounds_without_kazmas_ranking(lme):
    """The plan's W0 baselines: bge-m3's nearest rounds by plain cosine, and
    BM25's, each read whole, oldest first."""
    item = _item("q5", "single-session-user", "Which degree did I graduate with?",
                 "I graduated with a degree in Business Administration last year.",
                 ["How do I boil an egg?", "Recommend a film about space.", "What is the capital of Peru?"])
    rows = lme.history_rows(item)
    for how in ("bm25", "bge"):
        top = lme.plain_top(item["question"], rows, how, embedder=_WordVectors(), k=1)
        assert top[0]["evidence"], how
    # Control: a question sharing no word with the evidence round does not
    # find it first.
    assert not lme.plain_top("Where is the capital of Peru?", rows, "bm25", k=1)[0]["evidence"]
    scores = lme.plain_scores(item, rows, _WordVectors())
    assert scores["plain_bm25_evidence"] and scores["plain_bge_every_session"]
    whole = lme.read_whole(list(reversed(rows[:2])))
    assert whole.index("Business Administration") < whole.index("boil an egg")


def test_control_without_the_evidence_round_it_is_not_found(lme, monkeypatch, tmp_path):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: None)
    item = _item("q2", "single-session-user", "Which degree did I graduate with?",
                 "I graduated with a degree in Business Administration last year.",
                 ["How do I boil an egg?", "Recommend a film about space.", "What is the capital of Peru?"])
    rows = [r for r in lme.history_rows(item) if not r["evidence"]]
    result = lme.ask(item, rows)
    assert result["evidence_turn"] is False and result["answer_session"] is False


def test_result_files_hold_ids_and_scores_only():
    folder = REPO / "tests" / "fixtures" / "longmemeval"
    for path in folder.glob("*.json"):
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
        # No field of the dataset's text: question, answer, sessions, content.
        assert not {"question", "answer", "haystack_sessions", "content"} & _keys(data), path.name
        assert len(text) < 200_000, path.name


def _keys(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | set().union(*(_keys(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(_keys(v) for v in value)) if value else set()
    return set()


def _page():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import benchmarks_page
    finally:
        sys.path.pop(0)
    return benchmarks_page


def _answers(overall: dict) -> dict:
    return {"sample": 1, "reader": "m", "overall": overall, "types": {}}


def test_the_page_refuses_an_end_to_end_run_without_its_baselines(tmp_path):
    """The audit's part E: a score with no full-context and oracle run on
    the same reader proves nothing, so the page will not print one."""
    page = _page()
    (tmp_path / "answers.json").write_text(json.dumps(_answers({"kazma": 0.5})), encoding="utf-8")
    with pytest.raises(SystemExit):
        page._longmemeval(tmp_path)
    # Control: with both baselines the run is printed.
    (tmp_path / "answers.json").write_text(json.dumps(_answers(
        {"kazma": 0.5, "full": 0.6, "oracle": 0.8, "prompt_tokens_mean": {"kazma": 900, "full": 100000,
                                                                         "oracle": 9000}})), encoding="utf-8")
    text = "\n".join(page._longmemeval(tmp_path))
    assert "Whole history" in text and "80.0" in text


def test_a_history_cut_to_fit_is_never_called_whole(tmp_path):
    """The run of 21 Nov cut every history at 440,000 characters: the page
    names that column "History cut to fit" (the plan's W0); an uncut run
    keeps "Whole history"."""
    page = _page()
    run = _answers({"kazma": 0.5, "full": 0.6, "oracle": 0.8, "prompt_tokens_mean": {"full": 100000}})
    (tmp_path / "answers.json").write_text(json.dumps({**run, "full_max_chars": 440000}), encoding="utf-8")
    text = "\n".join(page._longmemeval(tmp_path))
    assert "History cut to fit" in text and "Whole history" not in text and "440,000" in text
    (tmp_path / "answers.json").write_text(json.dumps({**run, "full_max_chars": None}), encoding="utf-8")
    text = "\n".join(page._longmemeval(tmp_path))
    assert "Whole history" in text and "cut to fit" not in text


def test_the_whole_history_is_sent_uncut(lme):
    """The reader's window holds the longest history (115,818 tokens, 22 Nov):
    the full-context baseline is not cut."""
    assert lme.FULL_MAX_CHARS is None


def test_the_judge_prompt_is_longmemevals_for_each_kind(lme):
    item = {"question_id": "q", "question_type": "temporal-reasoning", "question": "When?", "answer": "May"}
    assert "off-by-one" in lme.judge_prompt(item, "in May")
    assert "updated answer" in lme.judge_prompt({**item, "question_type": "knowledge-update"}, "x")
    assert "Rubric" in lme.judge_prompt({**item, "question_type": "single-session-preference"}, "x")
    assert "unanswerable" in lme.judge_prompt({**item, "question_id": "q_abs"}, "x")
    assert "Correct Answer: May" in lme.judge_prompt({**item, "question_type": "multi-session"}, "x")


def test_the_whole_history_is_cut_from_its_oldest_session(lme):
    item = _item("q", "single-session-user", "?", "the answer is here", ["a" * 500, "b" * 500])
    whole, dropped = lme.history_string(item)
    assert dropped == 0 and whole.index("the answer") < whole.index("aaa")
    cut, dropped = lme.history_string(item, max_chars=len(whole) - 10)
    assert dropped == 1 and "the answer" not in cut and "bbb" in cut
    only, _ = lme.history_string(item, only={"s0"})
    assert "the answer" in only and "aaa" not in only


def test_translation_parts_and_replies(lme):
    messages = [{"role": "user", "content": "x" * 3000}, {"role": "assistant", "content": "y" * 3000},
                {"role": "user", "content": "z"}]
    assert lme._chunks(messages) == [[0], [1, 2]]
    assert lme._json_reply('```json\n{"messages": ["a", "b"]}\n```') == {"messages": ["a", "b"]}
    with pytest.raises(ValueError):
        lme._json_reply("no json here")


def test_the_parallel_set_leaves_out_abstention_and_preference(lme):
    oracle = {q: {"question_type": t} for q, t in (("a", "multi-session"), ("b_abs", "multi-session"),
                                                    ("c", "single-session-preference"), ("d", "temporal-reasoning"))}
    assert lme.parallel_ids(["a", "b_abs", "c", "d"], oracle) == ["a", "d"]


def _published_parallel_ids() -> list[str]:
    report = json.loads((REPO / "tests" / "fixtures" / "longmemeval" / "parallel.json").read_text(encoding="utf-8"))
    return [row["id"] for row in report["results"]]


def test_the_parallel_set_keeps_the_published_forty_and_names_the_shortfall(lme, capsys):
    """200, drawn as the 40 were. The published ids stay the prefix of the
    committed run and of a later draw. A set that cannot fill 200 says which
    questions were left out, and why."""
    measured = _published_parallel_ids()
    published = measured[:lme.PARALLEL_KEPT]
    assert len(published) == lme.PARALLEL_KEPT == 40 and lme.PARALLEL_SIZE == 200
    assert len(measured) == 181 and measured[:40] == published
    oracle = {q: {"question_type": "multi-session"} for q in published}
    oracle["pref"] = {"question_type": "single-session-preference"}
    oracle["new-one"] = {"question_type": "temporal-reasoning"}
    oracle["zz_abs"] = {"question_type": "multi-session"}
    ids = published + ["pref", "new-one", "zz_abs"]
    assert lme.parallel_ids(ids, oracle) == published + ["new-one"]
    report = lme.parallel_shortfall(ids, oracle)
    assert report["drawn"] == 41 and report["short"] == 159 and report["kept_prefix"] == 40
    assert report["abstention"] == 1 and report["preference"] == 1
    assert report["excluded"] == [{"id": "pref", "why": "preference"}, {"id": "zz_abs", "why": "abstention"}]
    lme._say_shortfall(report)
    said = capsys.readouterr().out
    assert "159 short of 200" in said and "left out pref (preference)" in said
    assert "left out zz_abs (abstention)" in said
    # Control: a set that fills says nothing.
    lme._say_shortfall({**report, "short": 0})
    assert capsys.readouterr().out == ""


def test_the_parallel_set_is_drawn_from_dev(lme, monkeypatch):
    """The same filter, on dev rather than the sample. A question stays
    unless its id ends in ``_abs`` or its type is a preference."""
    seen: dict[str, str] = {}

    def fake(split: str) -> list[str]:
        seen["split"] = split
        return ["keep", "gone_abs", "pref", "abstain", "also"]

    monkeypatch.setattr(lme, "question_ids", fake)
    oracle = {"keep": {"question_type": "multi-session"}, "gone_abs": {"question_type": "multi-session"},
              "pref": {"question_type": "single-session-preference"},
              "abstain": {"question_type": "knowledge-update"},
              "also": {"question_type": "temporal-reasoning"}}
    drawn, report = lme.parallel_pool(oracle)
    assert seen["split"] == "dev" and drawn == ["keep", "abstain", "also"]
    assert report["abstention"] == 1 and report["preference"] == 1 and report["short"] == 197
    assert [row["id"] for row in report["excluded"]] == ["gone_abs", "pref"]


class _Prompts:
    """A model that answers from a list and keeps the prompt it was shown."""

    def __init__(self, replies: list):
        self.replies = list(replies)
        self.prompts: list[str] = []

    def ask(self, prompt: str, *, max_tokens: int):
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, int):
            return "", {"error": reply}
        if isinstance(reply, tuple):
            return reply
        return reply, {"prompt_tokens": 2, "completion_tokens": 1}


def test_a_cached_translation_is_not_asked_again(lme):
    """The published cache holds a Gulf question and its answer, and the
    sessions. Those are kept. Only an MSA wording the cache lacks is asked,
    and the English answer is not sent again. A fresh cache is not labelled
    as the model that translated the published set."""
    oracle = {"q1": {"question": "Which degree?", "answer": "Business", "question_type": "multi-session"},
              "q2": {"question": "When was it?", "answer": "May", "question_type": "temporal-reasoning"}}
    held: dict = {"questions": {"q1": {"question": "اي درجة؟", "answer": "إدارة أعمال"}},
                  "sessions": {"s1": [{"role": "user", "content": "cached"}]}, "usage": {}}
    work = lme.translation_work(["q1", "q2"], ["s1", "s2"], held)
    assert work == {"questions": ["q2"], "questions_msa": ["q1"], "sessions": ["s2"]}
    gulf = _Prompts([json.dumps({"question_msa": "ما الدرجة؟"})])
    assert lme.translate_question("q1", oracle, held, gulf) is True
    assert "Which degree?" in gulf.prompts[0] and "Business" not in gulf.prompts[0]
    assert held["questions"]["q1"]["question"] == "اي درجة؟"
    assert held["questions"]["q1"]["question_msa"] == "ما الدرجة؟"
    assert lme.translate_question("q1", oracle, held, _Prompts([])) is False
    full = _Prompts([json.dumps({"question": "متى كان؟", "question_msa": "متى وقع ذلك؟", "answer": "مايو"})])
    assert lme.translate_question("q2", oracle, held, full) is True
    assert "When was it?" in full.prompts[0] and "May" in full.prompts[0]
    assert lme.translate_question("q2", oracle, held, _Prompts([])) is False
    # A Gulf wording that came back without MSA is kept, then asked on its own.
    oracle["q3"] = {"question": "Where?", "answer": "Kuwait", "question_type": "multi-session"}
    partial = _Prompts([json.dumps({"question": "وين؟", "answer": "الكويت"})])
    assert lme.translate_question("q3", oracle, held, partial) is True
    assert held["questions"]["q3"] == {"question": "وين؟", "answer": "الكويت"}
    assert lme.translation_work(["q3"], [], held)["questions_msa"] == ["q3"]
    again = _Prompts([json.dumps({"question_msa": "أين؟"})])
    assert lme.translate_question("q3", oracle, held, again) is True
    assert "Kuwait" not in again.prompts[0] and held["questions"]["q3"]["question"] == "وين؟"
    assert held["questions"]["q3"]["question_msa"] == "أين؟"
    # A cached session is not asked. A part whose JSON fails, and whose one
    # message comes back empty, leaves the session uncached.
    class _Boom:
        def ask(self, prompt, *, max_tokens):
            raise AssertionError("a cached session was asked")

    assert lme.translate_session("s1", [{"role": "user", "content": "x"}], held, _Boom()) is False
    broken = _Prompts(["not json", "still not", "no", ""])
    fresh: dict = {"sessions": {}, "usage": {}}
    assert lme.translate_session("s2", [{"role": "user", "content": "hello"}], fresh, broken) is True
    assert "s2" not in fresh["sessions"] and len(broken.prompts) == 4
    assert "Reply with the translation alone" in broken.prompts[-1] and "hello" in broken.prompts[-1]
    done = _Prompts([json.dumps({"messages": ["مرحبا"]})])
    assert lme.translate_session("s2", [{"role": "user", "content": "hello", "has_answer": True}], fresh, done) is True
    assert fresh["sessions"]["s2"] == [{"role": "user", "content": "مرحبا", "has_answer": True}]
    # Who translated: the published cache was deepseek-flash; a new cache is not.
    published: dict = {"questions": {"q1": {}}}
    lme.note_translator(published, "qwen3.7-plus", had_questions=True)
    assert published["translators"] == ["deepseek-flash", "qwen3.7-plus"]
    new_cache: dict = {}
    lme.note_translator(new_cache, "qwen3.7-plus", had_questions=False)
    lme.note_translator(new_cache, "qwen3.7-plus", had_questions=False)
    assert new_cache["translators"] == ["qwen3.7-plus"]
    usage: dict = {}
    lme._add_usage(usage, {"error": "transport", "prompt_tokens": 2, "ok": True})
    assert usage["usage"]["calls"] == 1 and usage["usage"]["prompt_tokens"] == 2
    assert usage["usage"]["errors"] == 1
    assert "error" not in usage["usage"] and "ok" not in usage["usage"]


def test_a_broken_json_part_is_translated_message_by_message(lme, capsys):
    """A part whose JSON carries an unescaped quote fails every try
    (``Expecting ',' delimiter``). Each message of that part is then
    translated on its own — a user message under the Gulf rule, an assistant
    message under the MSA rule — and the session is cached, the calls' usage
    included.

    Control: today's code stops after those JSON tries and leaves the session
    uncached. A later try that does come back whole is kept, and those
    messages are not asked alone. Only a part whose JSON failed is asked one
    message at a time. Nothing of the messages is printed.
    """
    messages = [
        {"role": "user", "content": "meet at five", "has_answer": True},
        {"role": "assistant", "content": "I will remember."},
    ]
    assert lme._chunks(messages) == [[0, 1]]
    broken = '{"messages": ["قال "خمسة"", "تم"]}'
    with pytest.raises(json.JSONDecodeError, match="Expecting ',' delimiter"):
        json.loads(broken)
    gulf, msa = "الساعة خمسة", "سأتذكر ذلك."
    chat = _Prompts([broken, broken, broken, gulf, msa])
    held: dict = {"sessions": {}, "usage": {}}
    assert lme.translate_session("s-quote", messages, held, chat) is True
    # Today's code leaves the session out of the cache here.
    assert "s-quote" in held["sessions"]
    assert held["sessions"]["s-quote"] == [
        {"role": "user", "content": gulf, "has_answer": True},
        {"role": "assistant", "content": msa},
    ]
    assert len(chat.prompts) == 5
    assert chat.prompts[0] == chat.prompts[1] == chat.prompts[2]
    assert "Reply with JSON only" in chat.prompts[0]
    assert "meet at five" in chat.prompts[0] and "I will remember." in chat.prompts[0]
    for prompt, role, text, other in (
        (chat.prompts[3], "user", "meet at five", "I will remember."),
        (chat.prompts[4], "assistant", "I will remember.", "meet at five"),
    ):
        assert "Reply with the translation alone" in prompt
        assert "Reply with JSON only" not in prompt
        assert "Gulf Arabic" in prompt and "Modern Standard Arabic" in prompt
        assert f'"role": "{role}"' in prompt
        assert text in prompt and other not in prompt
    assert held["usage"]["calls"] == 5
    assert held["usage"]["prompt_tokens"] == 10
    assert held["usage"]["completion_tokens"] == 5
    said = capsys.readouterr().out
    for private in ("meet at five", "I will remember.", gulf, msa, "خمسة", broken):
        assert private not in said

    parsed = json.dumps({"messages": [gulf, msa]}, ensure_ascii=False)
    retry = _Prompts([broken, parsed])
    again: dict = {"sessions": {}, "usage": {}}
    assert lme.translate_session("s-retry", messages, again, retry) is True
    assert again["sessions"]["s-retry"][0]["content"] == gulf
    assert again["sessions"]["s-retry"][1]["content"] == msa
    assert again["sessions"]["s-retry"][0]["has_answer"] is True
    assert len(retry.prompts) == 2
    assert all("Reply with the translation alone" not in prompt for prompt in retry.prompts)
    assert again["usage"]["calls"] == 2

    long = "m" * lme._CHUNK_CHARS
    split_messages = [
        {"role": "user", "content": long, "has_answer": True},
        {"role": "assistant", "content": "tail note"},
    ]
    assert lme._chunks(split_messages) == [[0], [1]]
    split = _Prompts([json.dumps({"messages": ["ألف"]}), broken, broken, broken, "ذيل"])
    split_held: dict = {"sessions": {}, "usage": {}}
    assert lme.translate_session("s-split", split_messages, split_held, split) is True
    assert split_held["sessions"]["s-split"] == [
        {"role": "user", "content": "ألف", "has_answer": True},
        {"role": "assistant", "content": "ذيل"},
    ]
    assert len(split.prompts) == 5
    assert "Reply with JSON only" in split.prompts[0] and "Reply with the translation alone" not in split.prompts[0]
    assert long in split.prompts[0] and "tail note" not in split.prompts[0]
    assert split.prompts[1] == split.prompts[2] == split.prompts[3]
    assert "tail note" in split.prompts[1] and long not in split.prompts[1]
    assert "Reply with the translation alone" in split.prompts[4]
    assert "tail note" in split.prompts[4] and long not in split.prompts[4]
    assert '"role": "assistant"' in split.prompts[4]
    assert split_held["usage"]["calls"] == 5
    said = capsys.readouterr().out
    for private in (long, "tail note", "ذيل", "ألف", "meet at five", gulf):
        assert private not in said


def test_a_cut_single_reply_leaves_the_session_uncached(lme, capsys):
    """Control: a part that does not come back whole leaves the session
    uncached, as today's code does when the JSON tries fail. A single reply
    cut at the limit, refused, or empty is that same outcome. A cut on the
    first message does not ask the rest. Nothing of the messages is printed.
    """
    messages = [
        {"role": "user", "content": "meet at five", "has_answer": True},
        {"role": "assistant", "content": "I will remember."},
    ]
    broken = '{"messages": ["قال "خمسة"", "تم"]}'
    gulf = "الساعة خمسة"
    bad_replies = (
        ("cut", ("نص مقطوع", {"prompt_tokens": 2, "completion_tokens": 1, "cut_at_limit": 1})),
        ("refused", 429),
        ("empty", "  "),
    )
    for name, bad in bad_replies:
        chat = _Prompts([broken, broken, broken, gulf, bad])
        held: dict = {"sessions": {}, "usage": {}}
        assert lme.translate_session("s-bad", messages, held, chat) is True, name
        assert "s-bad" not in held["sessions"], name
        assert len(chat.prompts) == 5, name
        assert "Reply with the translation alone" in chat.prompts[3], name
        assert "Reply with the translation alone" in chat.prompts[4], name
        assert "meet at five" in chat.prompts[3] and "I will remember." in chat.prompts[4]
        assert held["usage"]["calls"] == 5, name
        if name == "cut":
            assert held["usage"]["cut_at_limit"] == 1
        said = capsys.readouterr().out
        assert "a part did not come back whole" in said, name
        for private in ("meet at five", "I will remember.", gulf, "نص مقطوع", "خمسة"):
            assert private not in said, name

    chat = _Prompts([
        broken, broken, broken,
        ("نص مقطوع", {"prompt_tokens": 2, "completion_tokens": 1, "cut_at_limit": 1}),
        gulf,
    ])
    held = {"sessions": {}, "usage": {}}
    assert lme.translate_session("s-cut-first", messages, held, chat) is True
    assert "s-cut-first" not in held["sessions"]
    assert len(chat.prompts) == 4
    assert "Reply with the translation alone" in chat.prompts[3]
    assert held["usage"]["calls"] == 4
    assert held["usage"]["cut_at_limit"] == 1
    said = capsys.readouterr().out
    assert "meet at five" not in said and "نص مقطوع" not in said and gulf not in said

    # A part that parsed is not kept when a later part's single reply is cut.
    long = "m" * lme._CHUNK_CHARS
    split_messages = [
        {"role": "user", "content": long, "has_answer": True},
        {"role": "assistant", "content": "tail note"},
    ]
    chat = _Prompts([
        json.dumps({"messages": ["ألف"]}),
        broken, broken, broken,
        ("نص مقطوع", {"prompt_tokens": 2, "completion_tokens": 1, "cut_at_limit": 1}),
    ])
    held = {"sessions": {}, "usage": {}}
    assert lme.translate_session("s-split-cut", split_messages, held, chat) is True
    assert "s-split-cut" not in held["sessions"]
    assert len(chat.prompts) == 5
    assert "Reply with JSON only" in chat.prompts[0] and long in chat.prompts[0]
    assert "Reply with the translation alone" in chat.prompts[4] and "tail note" in chat.prompts[4]
    assert held["usage"]["calls"] == 5
    said = capsys.readouterr().out
    assert long not in said and "tail note" not in said and "ألف" not in said and "نص مقطوع" not in said


def _filter_body() -> dict:
    return {"error": {"code": "data_inspection_failed",
                      "message": "Input data may contain inappropriate content."}}


def _scope_question(qid: str, sessions: list[str]) -> dict:
    return {"question_id": qid, "question_type": "multi-session", "question": f"EN {qid}", "answer": f"A {qid}",
            "haystack_session_ids": list(sessions),
            "haystack_dates": ["2023/05/10 (Wed) 09:00"] * len(sessions),
            "haystack_sessions": [[{"role": "user", "content": "hello"}] for _ in sessions]}


def test_a_content_filter_refusal_leaves_its_question_out(lme, capsys, tmp_path, monkeypatch):
    """Chat reports a content filter's HTTP 400 with ``content_refused``
    (``content_refusal`` read the body). A scripted chat that reports the
    same, on every attempt of one part, records the session as refused. Each
    question that needs it is left out, named, and the rest are measured on
    their own denominator. The page says how many were left out and why.

    Control: a 400 the filter did not refuse leaves the session uncached, and
    an untranslated, unrefused session still refuses the run.
    """
    import httpx

    def refuse(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json=_filter_body())

    def other(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="parameter thinking is not supported")

    chat = lme.Chat(model="qwen3.7-plus", base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
                    key="k", reasoning="off")
    chat.client = httpx.Client(transport=httpx.MockTransport(refuse))
    text, usage = chat.ask("q", max_tokens=10)
    assert text == "" and usage["error"] == 400 and usage["content_refused"] is True
    chat.client = httpx.Client(transport=httpx.MockTransport(other))
    text, usage = chat.ask("q", max_tokens=10)
    assert usage["error"] == 400 and "content_refused" not in usage and text == ""

    long = "m" * lme._CHUNK_CHARS
    messages = [
        {"role": "user", "content": long, "has_answer": True},
        {"role": "assistant", "content": "tail note"},
    ]
    assert lme._chunks(messages) == [[0], [1]]
    refusal = ("", {"error": 400, "content_refused": True})
    scripted = _Prompts([json.dumps({"messages": ["ألف"]}), refusal, refusal, refusal, refusal])
    held: dict = {"sessions": {}, "questions": {}, "usage": {}}
    assert lme.translate_session("s_bad", messages, held, scripted) is True
    assert "s_bad" not in held["sessions"]
    assert held["refused"]["s_bad"] == lme.REFUSED_TRANSLATION
    assert len(scripted.prompts) == 5
    assert sum("Reply with JSON only" in prompt for prompt in scripted.prompts) == 4
    assert "Reply with the translation alone" in scripted.prompts[-1]
    assert "tail note" in scripted.prompts[-1] and long not in scripted.prompts[-1]
    said = capsys.readouterr().out
    assert lme.REFUSED_TRANSLATION in said and "s_bad" in said
    for private in (long, "tail note", "ألف"):
        assert private not in said and private not in json.dumps(held["refused"])

    class _Boom:
        def ask(self, prompt, *, max_tokens):
            raise AssertionError("a refused session was asked again")

    assert lme.translate_session("s_bad", messages, held, _Boom()) is False
    assert lme.translation_work(["q_bad"], ["s_bad", "s_ok"], held)["sessions"] == ["s_ok"]

    plain = _Prompts([("", {"error": 400})] * 4)
    plain_held: dict = {"sessions": {}, "usage": {}}
    assert lme.translate_session("s_plain", [{"role": "user", "content": "hello"}], plain_held, plain) is True
    assert "s_plain" not in plain_held.get("sessions", {})
    assert "s_plain" not in plain_held.get("refused", {})
    plain_said = capsys.readouterr().out
    assert "ask again later" in plain_said and "hello" not in plain_said

    oracle = {"q_ok": _scope_question("q_ok", ["s_ok"]), "q_bad": _scope_question("q_bad", ["s_bad"]),
              "q_both": _scope_question("q_both", ["s_ok", "s_bad"])}
    for q in oracle:
        held["questions"][q] = {"question": f"G {q}", "question_msa": f"M {q}", "answer": f"AR {q}"}
    held["sessions"]["s_ok"] = [{"role": "user", "content": "مرحبا"}]
    scope = lme.parallel_scope(["q_ok", "q_bad", "q_both"], oracle, held)
    assert scope["missing"] == [] and scope["missing_questions"] == []
    assert scope["kept"] == ["q_ok"]
    assert scope["left_out"] == [
        {"id": "q_bad", "why": lme.REFUSED_TRANSLATION},
        {"id": "q_both", "why": lme.REFUSED_TRANSLATION},
    ]
    lme._say_left_out(scope["left_out"])
    named = capsys.readouterr().out
    assert "q_bad" in named and "q_both" in named and "q_ok" not in named
    assert lme.REFUSED_TRANSLATION in named

    def ask_fn(item: dict, lang: str) -> dict:
        assert item["question_id"] == "q_ok"
        return {"evidence_turn": True, "answer_session": True, "shown": 1, "precision": 1.0}

    results = lme.score_parallel(scope["kept"], oracle, held, {}, {}, {}, ask_fn)
    summary = lme.summarise_parallel(results)
    assert summary["overall"]["n"] == 1 and summary["overall"]["en_n"] == 1
    assert [row["id"] for row in results] == ["q_ok"]
    doc = lme.parallel_document(scope["kept"], 1, "BAAI/bge-m3", held, summary, {"short": 0},
                                left_out=scope["left_out"])
    assert doc["questions"] == 1 and doc["sessions"] == 1
    assert doc["left_out"] == {"n": 2, "why": lme.REFUSED_TRANSLATION, "ids": ["q_bad", "q_both"]}
    assert "tail note" not in lme.dump_result({**doc, "results": results})
    page = _page()
    shown = "\n".join(page._parallel_lines(doc))
    assert f"2 questions were left out: {lme.REFUSED_TRANSLATION} (q_bad, q_both)." in shown
    assert "(of 1)" in shown
    quiet = {k: v for k, v in doc.items() if k != "left_out"}
    quiet_text = "\n".join(page._parallel_lines(quiet))
    assert lme.REFUSED_TRANSLATION not in quiet_text
    assert "were left out" not in quiet_text

    # Control: the same session, not recorded as refused, refuses the run.
    bare = {**held, "refused": {}}
    blocked = lme.parallel_scope(["q_ok", "q_bad", "q_both"], oracle, bare)
    assert blocked["missing"] == ["s_bad"] and blocked["kept"] == [] and blocked["left_out"] == []
    data = tmp_path / "data"
    (data / "arabic").mkdir(parents=True)
    (data / "arabic" / "translations.json").write_text(json.dumps(bare), encoding="utf-8")
    monkeypatch.setattr(lme, "_private_data_folder", lambda: None)
    monkeypatch.setattr(lme, "_limit_cpu_threads", lambda: None)
    monkeypatch.setattr(lme, "load", lambda *_a, **_k: list(oracle.values()))
    monkeypatch.setattr(lme, "parallel_pool", lambda _oracle: (["q_ok", "q_bad", "q_both"], {"short": 0}))
    assert lme._cmd_parallel(data) == 2
    err = capsys.readouterr()
    assert "not translated yet" in err.err and "s_bad" in err.err
    assert lme.REFUSED_TRANSLATION not in err.out and "left out" not in err.out


def _attempt_funcs(source: str) -> list[tuple[str, str]]:
    """Functions that send a session part to the translator, with their text."""
    import ast
    import re

    attempt = re.compile(r"\bTRANSLATE(?:_ONE)?\.format\(")
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        text = ast.unparse(node)
        if attempt.search(text):
            found.append((node.name, text))
    return found


def _gap_funcs(source: str) -> list[tuple[str, str]]:
    """Functions that treat a session absent from the cache as a gap."""
    import ast
    import re

    gap = re.compile(r"not in [^\n]*\bsessions\b")
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        text = ast.unparse(node)
        if gap.search(text):
            found.append((node.name, text))
    return found


def test_every_session_attempt_reads_the_content_filter_and_a_gap_reads_the_refusal(lme):
    """The JSON try and the one-message try both ask whether the provider's
    content filter refused. Every function that treats a session missing from
    the cache as a gap also reads the refused record. Controls: a planted
    attempt that only sees an error, and a planted gap that only sees the
    cache, are the ones the gate names."""
    source = Path(lme.__file__).read_text(encoding="utf-8")
    attempts = _attempt_funcs(source)
    assert [name for name, _text in attempts] == ["_translate_part_alone", "translate_session"]
    assert [name for name, text in attempts if "_usage_content_refused(" not in text] == []
    gaps = _gap_funcs(source)
    assert [name for name, _text in gaps] == ["translation_work", "parallel_scope"]
    assert [name for name, text in gaps if "refused" not in text] == []

    planted_attempt = (
        "def attempt(chat, usage):\n"
        "    chat.ask(TRANSLATE.format('{}'), max_tokens=8)\n"
        "    if 'error' in usage:\n"
        "        return None\n"
    )
    assert [name for name, text in _attempt_funcs(planted_attempt) if "_usage_content_refused(" not in text] == [
        "attempt"]
    asked = planted_attempt.replace("return None", "return _usage_content_refused(usage)")
    assert [name for name, text in _attempt_funcs(asked) if "_usage_content_refused(" not in text] == []
    # A question's prompt is not a session attempt.
    assert _attempt_funcs("def ask_question(chat):\n    chat.ask(TRANSLATE_QUESTION.format('{}'))\n") == []

    planted_gap = (
        "def gap(held, s):\n"
        "    sessions = held.get('sessions') or {}\n"
        "    if s not in sessions:\n"
        "        return s\n"
    )
    assert [name for name, text in _gap_funcs(planted_gap) if "refused" not in text] == ["gap"]
    closed = planted_gap.replace(
        "if s not in sessions:", "if s not in sessions and s not in held.get('refused', {}):")
    assert [name for name, text in _gap_funcs(closed) if "refused" not in text] == []


def test_qwen_turns_thinking_off_with_its_own_switch(lme):
    """Qwen has no effort and no ``thinking`` field. Off is ``enable_thinking``
    false. A 400 that mentions thinking is not asked again without that
    switch (that retry is DeepSeek's). DeepSeek off still sends ``thinking``
    disabled, and its retry still strips that field."""
    import httpx

    chat, sent = _chat(lme, "off", _ANSWER, "https://dashscope-intl.aliyuncs.com/compatible-mode/v1")
    chat.ask("q", max_tokens=10)
    assert sent[0]["enable_thinking"] is False
    assert "thinking" not in sent[0] and "reasoning_effort" not in sent[0]
    chat, sent = _chat(lme, "low", _ANSWER, "https://dashscope-intl.aliyuncs.com/compatible-mode/v1")
    chat.ask("q", max_tokens=10)
    assert "enable_thinking" not in sent[0] and "thinking" not in sent[0] and "reasoning_effort" not in sent[0]
    chat, sent = _chat(lme, "off", _ANSWER, "https://api.deepseek.com")
    chat.ask("q", max_tokens=10)
    assert sent[0]["thinking"] == {"type": "disabled"} and "enable_thinking" not in sent[0]
    seen: list[dict] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        if len(seen) == 1:
            return httpx.Response(400, text="parameter thinking is not supported")
        return httpx.Response(200, json=_ANSWER)

    qwen = lme.Chat(model="qwen3.7-plus", base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
                    key="k", reasoning="off")
    qwen.client = httpx.Client(transport=httpx.MockTransport(refuse))
    refused_usage = qwen.ask("q", max_tokens=10)[1]
    # A 400 that names the thinking field is not the content filter.
    assert refused_usage["error"] == 400 and "content_refused" not in refused_usage and len(seen) == 1
    assert seen[0]["enable_thinking"] is False
    seen.clear()
    deep = lme.Chat(model="deepseek-flash", base_url="https://api.deepseek.com", key="k", reasoning="off")
    deep.client = httpx.Client(transport=httpx.MockTransport(refuse))
    text, usage = deep.ask("q", max_tokens=10)
    assert text == "In May." and "error" not in usage and len(seen) == 2
    assert seen[0]["thinking"] == {"type": "disabled"} and "thinking" not in seen[1]


def _parallel_oracle(ids: list[str]) -> dict:
    return {q: {"question_id": q, "question_type": "multi-session", "question": f"EN {q}", "answer": f"A {q}",
                "haystack_session_ids": [], "haystack_dates": [], "haystack_sessions": []} for q in ids}


def test_a_recall_that_fails_is_unanswered_not_a_wrong_answer(lme):
    """Each wording is asked. A recall that raises is left out of that
    wording's rate (its denominator is the questions that were scored) and
    counted in unanswered. The other wordings of the same question stand.
    The result holds ids and scores, never the question."""
    ids = ["q1", "q2"]
    oracle = _parallel_oracle(ids)
    held = {"questions": {q: {"question": f"G {q}", "question_msa": f"M {q}", "answer": f"AR {q}"} for q in ids},
            "translators": ["deepseek-flash", "qwen3.7-plus"], "usage": {"calls": 1}}
    asked: list[tuple] = []

    def ask_fn(item: dict, lang: str) -> dict:
        asked.append((item["question_id"], lang, item["question"]))
        if item["question_id"] == "q2" and lang == "msa":
            raise RuntimeError("recall broke")
        return {"evidence_turn": lang != "ar" or item["question_id"] != "q2", "answer_session": True,
                "shown": 1, "precision": 1.0}

    results = lme.score_parallel(ids, oracle, held, {}, {}, {}, ask_fn)
    assert ("q1", "en", "EN q1") in asked and ("q1", "ar", "G q1") in asked and ("q1", "msa", "M q1") in asked
    assert ("q2", "msa", "M q2") in asked
    assert results[1]["msa_evidence_turn"] is None and results[1]["en_evidence_turn"] is True
    assert results[1]["ar_evidence_turn"] is False
    summary = lme.summarise_parallel(results)
    assert summary["unanswered"] == {"en": 0, "ar": 0, "msa": 1}
    assert summary["overall"]["n"] == 2 and summary["overall"]["en_n"] == 2 and summary["overall"]["msa_n"] == 1
    assert summary["overall"]["msa_evidence_turn"] == 1.0 and summary["overall"]["ar_evidence_turn"] == 0.5
    # The page's columns are this same list. A wording off it is not a rate.
    page = _page()
    assert [lang for lang, _name in page._PARALLEL_COLUMNS] == list(lme.PARALLEL_LANGS)
    assert "xx" not in summary["unanswered"] and all(lang != "xx" for lang, _name in page._PARALLEL_COLUMNS)
    stray = {**results[0], "xx_evidence_turn": None}
    assert "xx" not in lme.summarise_parallel([stray])["unanswered"]
    shortfall = {"wanted": 200, "eligible": 182, "drawn": 182, "short": 18, "abstention": 6,
                 "preference": 12, "excluded": [{"id": "pref", "why": "preference"}], "kept_prefix": 40}
    reading = {"read_by": "Grok", "n": 1, "ok": 1, "wrong": 0, "wrong_ids": []}
    doc = lme.parallel_document(ids, 3, "BAAI/bge-m3", held, summary, shortfall, reading=reading)
    text = lme.dump_result({**doc, "results": results})
    assert "EN q1" not in text and "G q1" not in text and "M q1" not in text and "AR q1" not in text
    assert not {"question", "answer", "haystack_sessions", "content"} & _keys(json.loads(text))
    loaded = json.loads(text)
    assert loaded["unanswered"]["msa"] == 1 and loaded["overall"]["en_n"] == 2
    assert loaded["translator"] == "qwen3.7-plus" and loaded["translators"] == ["deepseek-flash", "qwen3.7-plus"]
    assert loaded["reading"]["read_by"] == "Grok"
    bare = lme.parallel_document(ids, 3, "BAAI/bge-m3", {}, summary, shortfall)
    assert bare["translators"] == ["deepseek-flash"] and bare["translator"] == "deepseek-flash"
    assert "reading" not in bare


def test_the_reading_sheet_is_the_new_questions_and_labels_become_counts(lme, tmp_path, monkeypatch):
    """Each question after the published 40, in English and both Arabic
    wordings, with both answers. A missing translation writes nothing. Labels
    become counts named with who read them; the why, which can quote the
    question, stays out of the result. A sheet or a labels file inside the
    repository is refused."""
    ids = [f"k{i:02d}" for i in range(lme.PARALLEL_KEPT)] + ["new-q"]
    oracle = _parallel_oracle(ids)
    held = {"questions": {q: {"question": f"G {q}", "question_msa": f"M {q}", "answer": f"AR {q}"} for q in ids}}
    items, missing = lme.reading_items(oracle, held, ids)
    assert missing == [] and [item["id"] for item in items] == ["new-q"]
    sheet = lme.reading_sheet_text(items)
    assert "EN new-q" in sheet and "G new-q" in sheet and "M new-q" in sheet
    assert "A new-q" in sheet and "AR new-q" in sheet and "EN k00" not in sheet
    assert "read-by" in sheet and '"verdict": "ok"' in sheet
    bare, missing = lme.reading_items(oracle, {"questions": {q: held["questions"][q] for q in ids if q != "new-q"}},
                                      ids)
    assert bare == [] and missing == ["new-q"]
    with pytest.raises(ValueError, match="read_by"):
        lme.reading_counts(["new-q"], {"labels": {"new-q": {"verdict": "ok"}}}, "  ")
    with pytest.raises(KeyError):
        lme.reading_counts(["new-q", "other"], {"labels": {"new-q": {"verdict": "ok"}}}, "Grok")
    with pytest.raises(ValueError, match="verdict"):
        lme.reading_counts(["new-q"], {"labels": {"new-q": {"verdict": "maybe"}}}, "Grok")
    with pytest.raises(ValueError, match="why new-q"):
        lme.reading_counts(["new-q"], {"labels": {"new-q": {"verdict": "wrong", "why": "  "}}}, "Grok")
    with pytest.raises(ValueError, match="differs"):
        lme.reading_counts(["new-q"], {"read_by": "Other", "labels": {"new-q": {"verdict": "ok"}}}, "Grok")
    counts = lme.reading_counts(
        ["new-q"], {"read_by": "Grok", "labels": {"new-q": {"verdict": "wrong", "why": "SECRET-WHY the question"}}},
        "Grok")
    assert counts == {"read_by": "Grok", "n": 1, "ok": 0, "wrong": 1, "wrong_ids": ["new-q"]}
    assert "SECRET-WHY" not in json.dumps(counts)
    # The command writes outside the repository only, and folds labels onto
    # the result without the why. The committed file is not this one.
    inside = REPO / "tests" / "fixtures" / "longmemeval" / "sheet.md"
    assert lme._cmd_reading_check(tmp_path, inside, None, "") == 2 and not inside.exists()
    labels_inside = REPO / "tests" / "fixtures" / "longmemeval" / "labels.json"
    assert lme._cmd_reading_check(tmp_path, None, labels_inside, "Grok") == 2 and not labels_inside.exists()
    data = tmp_path / "data"
    (data / "arabic").mkdir(parents=True)
    (data / "arabic" / "translations.json").write_text(
        json.dumps({"questions": {q: held["questions"][q] for q in ids if q != "new-q"}}), encoding="utf-8")
    dest = tmp_path / "sheet.md"
    monkeypatch.setattr(lme, "load", lambda *_a, **_k: list(oracle.values()))
    monkeypatch.setattr(lme, "parallel_pool", lambda _oracle: (ids, {}))
    assert lme._cmd_reading_check(data, dest, None, "") == 2 and not dest.exists()
    (data / "arabic" / "translations.json").write_text(json.dumps(held), encoding="utf-8")
    assert lme._cmd_reading_check(data, dest, None, "") == 0
    written = dest.read_text(encoding="utf-8")
    assert "EN new-q" in written and "EN k00" not in written
    result = tmp_path / "parallel.json"
    monkeypatch.setattr(lme, "PARALLEL", result)
    legacy = {"questions": 40, "results": [
        {"id": "k00", "en_evidence_turn": True, "ar_evidence_turn": True},
        {"id": "new-q", "en_evidence_turn": True, "ar_evidence_turn": None}]}
    result.write_text(json.dumps(legacy), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"read_by": "Other", "labels": {
        "new-q": {"verdict": "wrong", "why": "SECRET-WHY the question"}}}), encoding="utf-8")
    before = result.read_text(encoding="utf-8")
    assert lme._cmd_reading_check(data, None, labels, "Grok") == 2
    assert result.read_text(encoding="utf-8") == before
    labels.write_text(json.dumps({"labels": {"new-q": {"verdict": "ok", "why": "SECRET-WHY the question"}}}),
                      encoding="utf-8")
    assert lme._cmd_reading_check(data, None, labels, "Grok") == 0
    folded = result.read_text(encoding="utf-8")
    assert "SECRET-WHY" not in folded and "EN new-q" not in folded
    got = json.loads(folded)
    assert got["reading"] == {"read_by": "Grok", "n": 1, "ok": 1, "wrong": 0, "wrong_ids": []}
    assert got["unanswered"] == {"en": 0, "ar": 1}


def test_the_page_prints_the_published_forty_and_refuses_a_later_run_without_unanswered():
    """A report in the published forty's shape still prints the English and
    Arabic table, with no denominator and no target. A later run without an
    unanswered count is refused. With the count, every rate names how many it
    is out of, and the plan's target is met or not met for each wording."""
    page = _page()
    published = {"questions": 40, "sessions": 84, "overall": {
        "en_evidence_turn": 0.85, "en_answer_session": 0.975,
        "ar_evidence_turn": 0.875, "ar_answer_session": 0.975}}
    text = "\n".join(page._parallel_lines(published))
    assert "85.0 %" in text and "87.5 %" in text and "| | English | Arabic |" in text
    assert "(of " not in text and "sample's questions" in text and "not met" not in text
    assert "not yet read" not in text and "held-out" not in text
    grown = {**published, "questions": 182}
    with pytest.raises(SystemExit, match="unanswered"):
        page._parallel_lines(grown)
    # Control: the same numbers, once the file counts what recall did not score.
    report = {
        "questions": 182, "sessions": 359, "embedding_model": "BAAI/bge-m3",
        "translators": ["deepseek-flash", "qwen3.7-plus"],
        "overall": {"n": 182, "en_n": 3, "en_evidence_turn": 1.0, "en_answer_session": 0.5,
                    "ar_n": 3, "ar_evidence_turn": 1.0, "ar_answer_session": 1.0,
                    "msa_n": 2, "msa_evidence_turn": 0.5, "msa_answer_session": 0.5},
        "unanswered": {"en": 0, "ar": 1, "msa": 1},
        "types": {"multi-session": {"n": 3, "en_n": 3, "en_evidence_turn": 1.0, "ar_n": 3, "ar_evidence_turn": 1.0,
                                    "msa_n": 2, "msa_evidence_turn": 0.5}},
        "shortfall": {"wanted": 200, "eligible": 182, "short": 18, "abstention": 6, "preference": 12,
                      "kept_prefix": 40},
        "deep_failed": 2,
        "reading": {"read_by": "Grok", "ok": 2, "wrong": 1, "n": 3, "wrong_ids": ["new-q"]},
    }
    shown = "\n".join(page._parallel_lines(report))
    assert "| | English | Gulf Arabic | MSA |" in shown
    # A reading record is present, so the page does not say the translation is unread.
    assert "model translations (qwen3.7-plus; the first 40 deepseek-flash)" in shown
    assert "not yet read by a person" not in shown
    assert "the split used to choose settings, not a held-out one" in shown
    assert "100.0 % (of 3)" in shown and "50.0 % (of 2)" in shown
    assert "18 short of 200" in shown and "Gulf Arabic 1" in shown and "MSA 1" in shown
    assert "2 rounds' deep pass failed." in shown
    assert "Checked by reading (Grok): 2 ok, 1 wrong, of 3 new questions." in shown
    assert "Across several conversations (3)" in shown
    assert "English 100.0 % is met" in shown and "Gulf Arabic 100.0 % is met" in shown
    assert "MSA 50.0 % is not met" in shown and "within 3 points is not met" in shown
    # Control: every wording at the target, and within 3 points, is met.
    met = {**report, "overall": {**report["overall"], "en_evidence_turn": 0.96, "ar_evidence_turn": 0.97,
                                 "msa_evidence_turn": 0.95}}
    met_text = "\n".join(page._parallel_lines(met))
    assert "not met" not in met_text and "within 3 points is met" in met_text
    # One wording short of the target, the others inside 3 points: only that wording is not met.
    one = {**report, "overall": {**report["overall"], "en_evidence_turn": 0.96, "ar_evidence_turn": 0.96,
                                 "msa_evidence_turn": 0.94}}
    one_text = "\n".join(page._parallel_lines(one))
    assert "MSA 94.0 % is not met" in one_text and "within 3 points is met." in one_text
    assert "within 3 points is not met" not in one_text
    quiet = {**report, "unanswered": {"en": 0, "ar": 0, "msa": 0}, "deep_failed": 0}
    quiet_text = "\n".join(page._parallel_lines(quiet))
    assert "Every question was scored in every wording." in quiet_text and "deep pass" not in quiet_text
    # A column the run did not score is not printed. The unanswered line can
    # still name it: that count is not a rate.
    no_msa = {**report, "overall": {k: v for k, v in report["overall"].items() if not k.startswith("msa_")}}
    no_msa_text = "\n".join(page._parallel_lines(no_msa))
    assert "| | English | Gulf Arabic |" in no_msa_text and "| MSA |" not in no_msa_text


def test_the_committed_parallel_run_names_its_count_its_exclusion_and_the_missed_target():
    """The published parallel file is the dev run: 181 measured, one left out
    by the content filter, each wording out of 181, and the plan's target
    not met where the rate or the spread misses it."""
    page = _page()
    published = json.loads((REPO / "tests" / "fixtures" / "longmemeval" / "parallel.json").read_text(encoding="utf-8"))
    assert published["questions"] == 181 and len(published["results"]) == 181
    assert published["left_out"]["n"] == 1
    assert published["left_out"]["ids"] == ["561fabcd"]
    assert published["left_out"]["ids"][0] not in {row["id"] for row in published["results"]}
    text = "\n".join(page._parallel_lines(published))
    assert "181 of dev's answerable questions" in text
    assert "91.7 % (of 181)" in text and "89.5 % (of 181)" in text and "85.6 % (of 181)" in text
    assert ("1 question was left out: the provider's content filter refused to translate one of its "
            "conversations (561fabcd).") in text
    assert "English 91.7 % is not met" in text
    assert "Gulf Arabic 89.5 % is not met" in text
    assert "MSA 85.6 % is not met" in text
    assert "within 3 points is not met" in text
    assert "18 short of 200" in text and "6 with no answer" in text and "12 preferences" in text
    assert "reading" not in published
    assert ("The Arabic translations are model translations "
            "(qwen3.7-plus; the first 40 deepseek-flash), not yet read by a person") in text
    assert "The questions come from dev, the split used to choose settings, not a held-out one." in text
    usage = published["translation_usage"]
    assert usage["errors"] == 30 and "error" not in usage
    assert usage["calls"] == 6273 and usage["prompt_tokens"] == 5646970


def test_a_refused_call_counts_once_and_its_status_is_not_summed(lme):
    """A translation call that came back with an error counts as one. Its
    HTTP status is not a token count: two 400s are 2, not 800.

    Control: a call with no error still adds today's token counts, and does
    not increment ``errors``.
    """
    held: dict = {}
    lme._add_usage(held, {"error": 400, "prompt_tokens": 10, "completion_tokens": 0})
    lme._add_usage(held, {"error": 400})
    usage = held["usage"]
    assert usage["errors"] == 2 and usage["calls"] == 2
    assert usage["prompt_tokens"] == 10 and usage["completion_tokens"] == 0
    assert "error" not in usage
    ok: dict = {}
    lme._add_usage(ok, {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7})
    assert ok["usage"] == {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7, "calls": 1}


_OLD_SUM = """
def _add_usage(held, usage):
    bucket = held.setdefault("usage", {})
    for key, value in usage.items():
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        bucket[key] = int(bucket.get(key, 0)) + int(value)
    bucket["calls"] = int(bucket.get("calls", 0)) + 1
"""


def _usage_adder_kind(fn: ast.AST) -> str:
    """How a ``_add_usage`` treats a call that came back with an error.

    ``counts-errors`` skips the status and counts the call. ``named-fields``
    adds only the token fields it names, so a status has nowhere to land.
    Anything else is the old summer.
    """
    skips_at: int | None = None
    counts_errors = False
    walks_items = False
    adds_by_key_at: int | None = None
    named: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "key":
            for op, comp in zip(node.ops, node.comparators):
                if isinstance(op, ast.Eq) and isinstance(comp, ast.Constant) and comp.value == "error":
                    skips_at = node.lineno if skips_at is None else min(skips_at, node.lineno)
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if not isinstance(target, ast.Subscript):
                    continue
                if isinstance(target.slice, ast.Constant) and target.slice.value == "errors":
                    counts_errors = True
                if isinstance(target.slice, ast.Name) and target.slice.id == "key":
                    adds_by_key_at = node.lineno
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "items":
                walks_items = True
            elif node.func.attr == "get" and node.args and isinstance(node.args[0], ast.Constant):
                if isinstance(node.args[0].value, str):
                    named.add(node.args[0].value)
    if skips_at is not None and counts_errors and (adds_by_key_at is None or skips_at <= adds_by_key_at):
        return "counts-errors"
    if not walks_items and "prompt_tokens" in named:
        return "named-fields"
    return "unsafe"


def test_every_usage_adder_counts_an_error_or_names_its_fields():
    """Every ``_add_usage`` in ``scripts/`` either counts a failed call and
    does not add its status, or adds named token fields only.

    Control: the old summer, which adds every integer including an HTTP
    status, is refused. ``beam_bench._add_usage`` is the named-field case.
    """
    found: dict[str, str] = {}
    for path in sorted((REPO / "scripts").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_add_usage":
                found[f"{path.name}:{node.lineno}"] = _usage_adder_kind(node)
    assert any(key.startswith("longmemeval_bench.py:") and kind == "counts-errors" for key, kind in found.items())
    assert any(key.startswith("beam_bench.py:") and kind == "named-fields" for key, kind in found.items())
    assert found, "no _add_usage was found: the gate is not looking"
    assert set(found.values()) <= {"counts-errors", "named-fields"}, found
    old = ast.parse(_OLD_SUM).body[0]
    assert _usage_adder_kind(old) == "unsafe"


# ── The instrument checked (the memory plan's W0) ───────────────────────────


def _chat(lme, reasoning: str, answer: dict, base_url: str = "https://api.example"):
    import httpx

    sent: list[dict] = []

    def reply(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=answer)

    chat = lme.Chat(model="m", base_url=base_url, key="k", reasoning=reasoning)
    chat.client = httpx.Client(transport=httpx.MockTransport(reply))
    return chat, sent


_ANSWER = {"choices": [{"message": {"content": "In May."}, "finish_reason": "stop"}],
           "usage": {"prompt_tokens": 10, "completion_tokens": 40,
                     "completion_tokens_details": {"reasoning_tokens": 30}}}


def test_the_reader_reasons_at_the_shipped_level(lme):
    chat, sent = _chat(lme, "low", _ANSWER)
    text, usage = chat.ask("q", max_tokens=4000)
    assert text == "In May." and usage["reasoning_tokens"] == 30
    assert sent[0]["reasoning_effort"] == "low" and "thinking" not in sent[0]
    # Control: the judge asks with reasoning off, as before.
    chat, sent = _chat(lme, "off", _ANSWER)
    chat.ask("q", max_tokens=10)
    assert sent[0]["thinking"] == {"type": "disabled"} and "reasoning_effort" not in sent[0]
    with pytest.raises(ValueError):
        lme.Chat(model="m", base_url="https://api.example", key="k", reasoning="max")


def test_a_dropped_connection_is_tried_again_and_never_ends_the_run(lme, monkeypatch):
    """Qwen dropped a connection in a judge call (23 Nov, RemoteProtocolError)
    and the whole 200-question run ended. A dropped connection is tried again;
    past the tries it is a refused call (asked again on the next run).
    Control: a client that raises is what the run met."""
    import httpx

    monkeypatch.setattr(lme.time, "sleep", lambda _s: None)
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        return httpx.Response(200, json=_ANSWER)

    chat = lme.Chat(model="m", base_url="https://api.example", key="k", reasoning="off")
    chat.client = httpx.Client(transport=httpx.MockTransport(flaky))
    assert chat.ask("q", max_tokens=10)[0] == "In May." and calls["n"] == 2

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.RemoteProtocolError("Server disconnected without sending a response.")

    chat.client = httpx.Client(transport=httpx.MockTransport(down))
    assert chat.ask("q", max_tokens=10) == ("", {"error": "transport"})
    with pytest.raises(httpx.RemoteProtocolError):
        chat.client.post("https://api.example/chat/completions", json={})


def test_an_answer_cut_at_its_limit_is_said(lme):
    cut = {**_ANSWER, "choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
    chat, _ = _chat(lme, "low", cut)
    _text, usage = chat.ask("q", max_tokens=4000)
    assert usage["cut_at_limit"] == 1


def _row(qid: str, verdicts: dict[str, bool], second: dict[str, bool] | None = None) -> dict:
    row = {"id": qid, "type": "multi-session"}
    for c, v in verdicts.items():
        row[c] = v
        if second is not None:
            row[f"{c}_judge2"] = second[c]
    return row


def test_the_second_judge_is_compared_with_the_first(lme):
    rows = [_row("a", {"kazma": True, "full": False}, {"kazma": True, "full": True}),
            _row("b", {"kazma": False, "full": False}, {"kazma": False, "full": False})]
    agree = lme.judges_agree(rows)
    assert agree["kazma"] == 1.0 and agree["full"] == 0.5 and agree["overall"] == 0.75 and agree["n"] == 4
    # Control: with no second judge there is nothing to compare.
    assert lme.judges_agree([_row("a", {"kazma": True})]) == {}


def test_the_second_judge_is_compared_on_every_condition_it_read(lme):
    """Kazma's turn and another build's block are judged twice too: the
    agreement names them (it read only the six base conditions)."""
    rows = [_row("a", {lme.TURN: True, "kazma_before": True}, {lme.TURN: False, "kazma_before": True})]
    agree = lme.judges_agree(rows)
    assert agree == {lme.TURN: 0.0, "kazma_before": 1.0, "overall": 0.5, "n": 2}
    # Control: the base conditions alone find nothing in this run.
    assert not [c for c in lme.CONDITIONS if f"{c}_judge2" in rows[0]]


def test_the_noise_run_counts_the_answers_that_flip(lme):
    a = {"results": [_row("a", {"kazma": True}), _row("b", {"kazma": False}), _row("c", {"kazma": True})]}
    b = {"results": [_row("a", {"kazma": True}), _row("b", {"kazma": True}), _row("c", {"kazma": False})]}
    report = lme.noise(a, b)
    assert report["questions"] == 3
    assert report["conditions"]["kazma"]["flips"] == 2
    assert report["conditions"]["kazma"]["flipped"] == ["b", "c"]
    # Control: a run compared with itself flips nothing.
    assert lme.noise(a, a)["conditions"]["kazma"]["flips"] == 0


def test_the_noise_run_counts_another_builds_block_too(lme):
    """The block another build made (``--blocks``) flips like any condition:
    W1a's before-and-after is read against both sides' noise."""
    a = {"conditions": ["kazma"], "blocks_from": {"kazma_before": "abc"},
         "results": [_row("a", {"kazma": True, "kazma_before": True}),
                     _row("b", {"kazma": True, "kazma_before": False})]}
    b = {"conditions": ["kazma"], "blocks_from": {"kazma_before": "abc"},
         "results": [_row("a", {"kazma": True, "kazma_before": False}),
                     _row("b", {"kazma": True, "kazma_before": False})]}
    report = lme.noise(a, b)
    assert report["conditions"]["kazma_before"]["flipped"] == ["a"]
    # Control: a run that did not ask for that block compares none.
    assert "kazma_before" not in lme.noise(a, {**b, "blocks_from": {}})["conditions"]


def test_the_answers_read_by_hand_start_with_the_judges_disagreements(lme):
    rows = [_row(f"q{n}", {"kazma": True, "full": n % 7 != 0}, {"kazma": True, "full": True}) for n in range(40)]
    picked = lme.pick_model_read(rows, size=10)
    split = [p for p in picked if p["condition"] == "full" and int(p["id"][1:]) % 7 == 0]
    assert len(picked) == 10 and len(split) == 6  # every disagreement (q0, q7, ..., q35), then the rest
    assert picked == lme.pick_model_read(rows, size=10)  # the same pick on every run
    labels = [{"judge": True, "judge2": False, "read": False}, {"judge": True, "judge2": True, "read": True}]
    summary = lme.model_read_summary(labels)
    assert summary["judge"] == 0.5 and summary["judge2"] == 1.0 and summary["judge2_on_disagreements"] == 1.0


def test_the_reading_sheet_stays_outside_the_repository(lme, tmp_path):
    assert lme._cmd_reading_sheet(tmp_path, tmp_path / "a.json", tmp_path / "c.json",
                                  REPO / "tests" / "fixtures" / "longmemeval" / "sheet.md") == 2
    assert not (REPO / "tests" / "fixtures" / "longmemeval" / "sheet.md").exists()


def test_a_cache_with_nothing_new_is_not_rewritten(lme, tmp_path):
    """Several runs read the vector cache at once: a run that embeds nothing
    leaves the file alone (rewritten under a reader, Windows refuses the
    replace)."""
    pytest.importorskip("numpy")

    class _Words:
        dim = 3

        def encode_batch(self, texts):
            return [[1.0, float(len(t)), 0.0] for t in texts]

    path = tmp_path / "vectors.npz"
    first = lme.CachedEmbedder(_Words(), path, "m")
    assert first.fill(["a", "bb"]) == 2 and path.is_file()
    stamp = path.stat().st_mtime_ns
    again = lme.CachedEmbedder(_Words(), path, "m")
    assert again.fill(["a", "bb"]) == 0
    assert path.stat().st_mtime_ns == stamp


class _Scripted:
    """A model that answers from a list: text, or a refusal (HTTP 402)."""

    def __init__(self, replies, model="judge"):
        self.replies = list(replies)
        self.asked = 0
        self.model = model

    def ask(self, prompt, *, max_tokens):
        self.asked += 1
        reply = self.replies.pop(0)
        return ("", {"error": reply}) if isinstance(reply, int) else (reply, {"prompt_tokens": 1})


def test_a_refused_call_is_asked_again_never_kept_as_wrong(lme):
    """The account ran out of balance mid-run (22 Nov, HTTP 402): a refused
    reader or judge call is asked again on the next run. Kept, a refused
    judge call read as "no" for good."""
    item = {"question_id": "q", "question_type": "single-session-user", "question": "?", "answer": "May"}
    entry: dict = {}
    reader, judge = _Scripted([402, "In May."]), _Scripted([402, "yes"])
    lme.answer_entry(entry, item, "prompt", reader=reader, judge=judge)
    assert "hypothesis" not in entry and entry["reader_error"] == 402 and judge.asked == 0
    lme.answer_entry(entry, item, "prompt", reader=reader, judge=judge)
    assert entry["hypothesis"] == "In May." and lme.verdict_of(entry, "judge") is None
    lme.answer_entry(entry, item, "prompt", reader=reader, judge=judge)
    assert lme.verdict_of(entry, "judge") == "yes" and reader.asked == 2 and judge.asked == 2
    # Another prompt is another question: asked afresh.
    lme.answer_entry(entry, item, "another prompt", reader=_Scripted(["June"]), judge=_Scripted(["no"]))
    assert entry["hypothesis"] == "June" and lme.verdict_of(entry, "judge") == "no"


def test_the_plain_baselines_are_also_measured_at_kazmas_size(lme):
    """Ten rounds always show ten (main session, 22 Nov): each baseline is
    also cut to Kazma's own size -- the rounds that fit its block's token
    budget, and as many rounds as Kazma showed -- with the tokens shown.
    Control: at Kazma's count of none, a baseline shows nothing."""
    item = _item("q6", "single-session-user", "Which degree did I graduate with?",
                 "I graduated with a degree in Business Administration last year.",
                 ["How do I boil an egg? " * 40, "Recommend a film about space. " * 40,
                  "What is the capital of Peru? " * 40])
    rows = lme.history_rows(item)
    one = lme.shown_tokens(lme.read_whole(rows[:1]))
    scores = lme.plain_scores(item, rows, _WordVectors(), budgets={"p50": one}, same_count=2)
    for how in ("bge", "bm25"):
        assert scores[f"plain_{how}_shown"] == len(rows) and scores[f"plain_{how}_tokens"] > one
        assert scores[f"plain_{how}_p50_shown"] == 1 and scores[f"plain_{how}_p50_evidence"]
        assert scores[f"plain_{how}_p50_tokens"] <= one
        assert scores[f"plain_{how}_same_shown"] == 2
    none = lme.plain_scores(item, rows, _WordVectors(), same_count=0)
    assert none["plain_bm25_same_shown"] == 0 and none["plain_bm25_same_tokens"] == 0
    assert not none["plain_bm25_same_evidence"]
    # A budget below one round still shows the best round, as a block would.
    assert len(lme.within_budget(rows, 1)) == 1
    assert lme.size_budgets([{"block_tokens": n} for n in (0, 10, 20, 30, 1000)]) == {"p50": 20, "p95": 1000}


def test_the_sizes_and_the_no_answer_side_are_summarised(lme):
    def row(qid: str, abstention: bool, shown: int, tokens: int, plain_tokens: int) -> dict:
        return {"id": qid, "type": "multi-session", "abstention": abstention, "shown": shown, "precision": 1.0,
                "evidence_turn": not abstention, "answer_session": True, "every_answer_session": True,
                "block_tokens": tokens, "latency_ms": 1.0, "plain_bge_evidence": True,
                "plain_bge_every_session": True, "plain_bge_shown": 10, "plain_bge_tokens": plain_tokens,
                "plain_bge_same_evidence": True, "plain_bge_same_every_session": True,
                "plain_bge_same_shown": shown, "plain_bge_same_tokens": tokens}

    rows = [row("a", False, 3, 600, 3000), row("b", False, 4, 700, 3200), row("c_abs", True, 0, 0, 2900)]
    overall = lme.summarise(rows)["overall"]
    assert overall["plain_bge_same_evidence"] == 1.0
    assert overall["sizes"]["kazma"]["tokens_p50"] == 600 and overall["sizes"]["plain_bge"]["shown_mean"] == 10
    assert overall["abstention_sizes"]["kazma"]["nothing"] == 1.0
    assert overall["abstention_sizes"]["plain_bge"]["nothing"] == 0.0


def test_a_result_file_keeps_each_row_on_one_line(lme):
    row = {"id": "a", "shown": 3, "plain_bge_evidence": True, "plain_bge_every_session": False,
           "plain_bge_shown": 10, "plain_bge_tokens": 5000, "plain_bge_same_evidence": True,
           "plain_bge_same_every_session": True, "plain_bge_same_shown": 3, "plain_bge_same_tokens": 900}
    compact = lme.compact_row(row)
    assert compact == {"id": "a", "shown": 3, "plain": {"bge_10": [True, False, 10, 5000],
                                                        "bge_same": [True, True, 3, 900]}}
    text = lme.dump_result({"what": "x", "overall": {"n": 2}, "results": [compact, compact]})
    assert json.loads(text)["results"] == [compact, compact]
    assert text.count("\n") < 12  # one line a row, not one a value


def _old_form_run() -> dict:
    """An answer run as the harness wrote it before its rows were packed:
    every kind of column a row holds (verdicts, a second verdict never given,
    tokens, a turn's own counts, unasked and cut), a block another build made,
    and a row whose condition lacks its second verdict."""
    first = {"id": "q1", "type": "multi-session", "abstention": False, "kazma_shown": 5,
             "full_sessions_dropped": 0, "kazma": True, "kazma_prompt_tokens": 1500, "kazma_judge2": None,
             "kazma_turn": False, "kazma_turn_prompt_tokens": 24000, "kazma_turn_judge2": True,
             "kazma_turn_calls": 2, "kazma_turn_tool_requests": 1, "kazma_turn_tools": 1,
             "kazma_turn_cache_hit_tokens": 0, "kazma_turn_seconds": 3.5, "kazma_turn_same_block": True,
             "kazma_before": True, "kazma_before_prompt_tokens": 1400, "kazma_before_judge2": True,
             "weeks_unsummarized": ["2023-W01"]}
    second = {"id": "q2_abs", "type": "temporal-reasoning", "abstention": True, "kazma_shown": 0,
              "full_sessions_dropped": 1, "kazma": False, "kazma_prompt_tokens": 900, "kazma_unasked": True,
              "kazma_turn": True, "kazma_turn_prompt_tokens": 20000, "kazma_turn_judge2": False,
              "kazma_turn_cut": True, "kazma_before": False, "kazma_before_prompt_tokens": 800,
              "kazma_before_judge2": False}
    return {"split": "dev", "judge": "j", "judge2": "j2", "conditions": ["kazma", "kazma_turn"],
            "blocks_from": {"kazma_before": "abc1234"}, "overall": {"n": 2}, "results": [first, second]}


def test_an_answer_run_packs_its_rows_and_reads_back_every_column(lme):
    """D1: each condition's verdicts and tokens are one list a row, in the
    order the file names, and read back as the same columns, a second
    verdict never given (None) included. A condition lacking one of the
    named columns (q2's kazma: no second verdict) keeps its plain columns.
    Control: a list of the wrong length is refused, never read short."""
    old = _old_form_run()
    packed = lme.pack_answer_run(old)
    assert packed[lme.ROW_LISTS] == {"fields": ["", "_judge2", "_prompt_tokens"],
                                     "conditions": ["kazma", "kazma_turn", "kazma_before"]}
    q1, q2 = packed["results"]
    assert q1["kazma"] == [True, None, 1500] and "kazma_judge2" not in q1
    assert q1["kazma_turn"] == [False, True, 24000] and q1["kazma_turn_calls"] == 2
    assert q1["kazma_before"] == [True, True, 1400]
    assert q2["kazma"] is False and q2["kazma_prompt_tokens"] == 900 and q2["kazma_unasked"] is True
    assert q2["kazma_turn"] == [True, False, 20000] and q2["kazma_turn_cut"] is True
    assert lme.unpack_answer_run(packed) == old
    assert lme.unpack_answer_run(json.loads(lme.answer_run_text(old))) == old
    assert lme.pack_answer_run(packed) is packed  # packed once, never twice
    assert lme.unpack_answer_run(old) is old  # an older file reads as it is
    broken = json.loads(json.dumps(packed))
    broken["results"][0]["kazma"] = [True, None]
    with pytest.raises(ValueError, match="kazma holds 2 values"):
        lme.unpack_answer_run(broken)


def _answer_files() -> list[Path]:
    return sorted((REPO / "tests" / "fixtures" / "longmemeval").glob("answers*.json"))


def test_every_committed_answer_file_reads_the_same_in_both_forms(lme, tmp_path):
    """Each committed LongMemEval answer file read back (``read_answer_run``)
    is the run its writer was given: written again it is the same file, and
    its rows hold no list. Every one with conditions is kept packed, under
    the result file's size. Control: the same run written unpacked (the old
    form) reads the same, so a file of either form is read alike."""
    files = _answer_files()
    assert any(p.name == "answers_dev_a1.json" for p in files)
    packed_files = 0
    for path in files:
        raw = json.loads(path.read_text(encoding="utf-8"))
        run = lme.read_answer_run(path)
        assert lme.unpack_answer_run(lme.pack_answer_run(run)) == run, path.name
        if raw.get("conditions"):
            packed_files += 1
            assert lme.ROW_LISTS in raw, f"{path.name} is not written by answer_run_text"
            assert json.loads(lme.answer_run_text(run)) == raw, path.name
        lists = {f"{c}" for c in (raw.get(lme.ROW_LISTS) or {}).get("conditions", [])}
        assert not any(isinstance(row.get(c), list) for row in run["results"] for c in lists), path.name
        old_form = tmp_path / path.name
        old_form.write_text(json.dumps(run), encoding="utf-8")
        assert lme.read_answer_run(old_form) == run, path.name
    assert packed_files >= 10


def test_no_reader_opens_an_answer_file_but_through_its_reading(lme):
    """Every LongMemEval answer file the scripts open is read through
    ``read_answer_run`` (or the page's ``_result``, which unpacks): a plain
    ``json.loads`` of one would read a packed condition as a list. Control:
    the pattern finds a planted plain read."""
    import re

    plain_read = re.compile(r"json\.loads\(\s*(answers|first|second|run_path|answer_path)\.read_text")
    # Whatever the variable is called: a plain read on a line that names an
    # answer file (``answers_*.json``) or the harness's ``ANSWERS`` (the
    # review of D1: the names above are not every name).
    named = re.compile(r"json\.loads?\(.*(answers_|ANSWERS)")

    def plain(line: str) -> bool:
        return bool(plain_read.search(line) or named.search(line))

    assert plain('    run = json.loads(answers.read_text(encoding="utf-8"))')
    assert plain('    held = json.loads((folder / "answers_dev_d1.json").read_text(encoding="utf-8"))')
    assert plain("    held = json.loads(lme.result_path(ANSWERS, split).read_text())")
    assert not plain('    held = json.loads(LOOKS.read_text(encoding="utf-8"))')
    found = [f"{path.name}:{n}" for path in sorted((REPO / "scripts").glob("*.py"))
             for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
             if plain(line)]
    assert found == []
    page = (REPO / "scripts" / "benchmarks_page.py").read_text(encoding="utf-8")
    assert "unpack_answer_run(json.loads(path.read_text" in page


# ── Another provider (Qwen), its judges, and a change judged in one run ────


_QWEN_ANSWER = {"choices": [{"message": {"content": "In May.", "reasoning_content": "thinking..."},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 11909, "completion_tokens": 120,
                          "prompt_tokens_details": {"cached_tokens": 11520, "text_tokens": 11909},
                          "completion_tokens_details": {"reasoning_tokens": 93, "text_tokens": 120}}}


def test_the_default_level_sends_nothing_and_qwens_cache_is_counted(lme):
    """Kazma sends a provider whose reasoning switch it does not know nothing
    (Qwen then thinks by its own default): ``default`` does the same. Qwen
    says the cache's share the OpenAI way; it is counted under one name."""
    chat, sent = _chat(lme, "default", _QWEN_ANSWER)
    text, usage = chat.ask("q", max_tokens=lme.READER_TOKENS["default"])
    assert "reasoning_effort" not in sent[0] and "thinking" not in sent[0]
    assert sent[0]["max_tokens"] == 16384 and text == "In May."
    assert usage["prompt_cache_hit_tokens"] == 11520 and usage["reasoning_tokens"] == 93
    # DeepSeek's own field, when there, is kept as it is.
    chat, _ = _chat(lme, "off", {**_ANSWER, "usage": {**_ANSWER["usage"], "prompt_cache_hit_tokens": 7}})
    assert chat.ask("q", max_tokens=10)[1]["prompt_cache_hit_tokens"] == 7


def test_blocks_from_another_checkout_cover_every_question(lme, tmp_path):
    path = tmp_path / "blocks.json"
    path.write_text(json.dumps({"commit": "064dfec3b", "blocks": {"q1": "block one", "q2": "block two"}}),
                    encoding="utf-8")
    held = lme.load_blocks(path, ["q1", "q2"])
    assert held == {"commit": "064dfec3b", "blocks": {"q1": "block one", "q2": "block two"}}
    with pytest.raises(SystemExit):
        lme.load_blocks(path, ["q1", "q3"])


def test_a_change_is_judged_question_by_question_and_against_the_noise(lme):
    rows = [_row("a", {"kazma": True, "kazma_before": False}), _row("b", {"kazma": False, "kazma_before": True}),
            _row("c", {"kazma": True, "kazma_before": True}), _row("d", {"kazma": True, "kazma_before": False})]
    pair = lme.pair_changes(rows, "kazma", "kazma_before")
    assert (pair["gained"], pair["lost"], pair["net"]) == (2, 1, 1)
    assert pair["gained_ids"] == ["a", "d"] and pair["lost_ids"] == ["b"]
    # The noise run reads every condition both runs answered, the blocks'
    # and the turn's too.
    a = {"conditions": ["kazma", "kazma_before", "kazma_turn"], "results": rows}
    b = {"conditions": ["kazma", "kazma_before"], "results": [{**r, "kazma_before": not r["kazma_before"]}
                                                              for r in rows]}
    out = lme.noise(a, b)
    assert set(out["conditions"]) == {"kazma", "kazma_before"}
    assert out["conditions"]["kazma_before"]["flips"] == 4 and out["conditions"]["kazma"]["flips"] == 0


def test_the_blocks_are_built_by_the_checkout_named(tmp_path):
    """The export loads the named checkout's harness and memory code, and
    refuses to write the dataset's text into a checkout."""
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import longmemeval_blocks
    finally:
        sys.path.pop(0)
    bench = longmemeval_blocks.use_checkout(REPO)
    assert Path(bench.__file__).resolve().parent == REPO / "scripts"
    assert longmemeval_blocks.main(["--checkout", str(REPO), "--data", str(tmp_path),
                                    "--out", str(REPO / "blocks.json")]) == 2
    assert not (REPO / "blocks.json").exists()


# ── Verdicts kept by the model that gave them (the judges swapped, 22 Nov) ──


def _old_judge_entry(entry, item, *, judge, second=None, lme):
    """The judging as it was before 22 Nov: verdicts kept by place."""
    if "verdict" not in entry:
        verdict, usage = judge.ask(lme.judge_prompt(item, entry["hypothesis"]), max_tokens=10)
        entry.update({"verdict": verdict, "judge_usage": usage})
    if second is not None and "verdict2" not in entry:
        verdict, usage = second.ask(lme.judge_prompt(item, entry["hypothesis"]), max_tokens=10)
        entry.update({"verdict2": verdict, "judge2_usage": usage})


_ITEM = {"question_id": "q", "question_type": "single-session-user", "question": "?", "answer": "May"}


def test_a_verdict_stays_with_the_model_that_gave_it(lme):
    """The main session swapped the judges (22 Nov): the stronger judge
    first, from the cached verdicts. Kept by model, the run with the judges
    in the other order asks nothing again and reads each judge's own verdict.
    Control: kept by place, the swapped run asks nothing either, and hands
    the old first judge's verdict to the new first judge."""
    plus, flash = _Scripted(["no"], model="plus"), _Scripted(["yes"], model="flash")
    entry = {"hypothesis": "In May, and it rained."}
    lme.judge_entry(entry, _ITEM, judge=plus, second=flash)
    lme.judge_entry(entry, _ITEM, judge=flash, second=plus)
    assert (plus.asked, flash.asked) == (1, 1)
    columns = lme.condition_columns(entry, "kazma", "flash", "plus")
    assert columns["kazma"] is True and columns["kazma_judge2"] is False
    # Control: the old storage gives flash plus's "no".
    old = {"hypothesis": "In May, and it rained."}
    plus, flash = _Scripted(["no"], model="plus"), _Scripted(["yes"], model="flash")
    _old_judge_entry(old, _ITEM, judge=plus, second=flash, lme=lme)
    _old_judge_entry(old, _ITEM, judge=flash, second=plus, lme=lme)
    assert (plus.asked, flash.asked) == (1, 1) and old["verdict"] == "no"


def test_a_cache_kept_by_place_is_refused_until_its_judges_are_named(lme):
    entry = {"hypothesis": "May", "verdict": "yes", "judge_usage": {"prompt_tokens": 3},
             "verdict2": "no", "judge2_usage": {"prompt_tokens": 4}}
    cache = {"q": {"kazma": entry, "full": {"reader_error": 402}}}
    with pytest.raises(ValueError, match="tag-judges"):
        lme.judge_entry(entry, _ITEM, judge=_Scripted([], model="plus"))
    assert lme._untagged_in(cache) == 1
    assert lme.tag_judges(cache, "plus", "flash") == 2
    assert lme._untagged_in(cache) == 0 and "verdict" not in entry and "judge_usage" not in entry
    assert lme.verdict_of(entry, "plus") == "yes" and lme.verdict_of(entry, "flash") == "no"
    assert entry["judged"]["flash"]["usage"] == {"prompt_tokens": 4}
    # A model already holding another verdict for the answer is refused.
    entry["verdict"] = "no"
    with pytest.raises(ValueError, match="already holds"):
        lme.tag_judges(cache, "plus", "flash")
    with pytest.raises(ValueError, match="two models"):
        lme.tag_judges({}, "plus", "plus")


def _judged_run(lme):
    """A small run as ``answer`` writes it: two questions, two histories,
    judged by plus first and flash second."""
    verdicts = {("a", "kazma"): ("no", "yes"), ("a", "full"): ("yes", "yes"),
                ("b", "kazma"): ("yes", "no"), ("b", "full"): ("no", "yes")}
    cache = {qid: {c: {"prompt_sha": "x", "hypothesis": "h", "reader_usage": {"prompt_tokens": 100},
                       "judged": {"plus": {"verdict": verdicts[qid, c][0], "usage": {"prompt_tokens": 5}},
                                  "flash": {"verdict": verdicts[qid, c][1], "usage": {"prompt_tokens": 6}}}}
                   for c in ("kazma", "full")} for qid in ("a", "b")}
    conditions = ("kazma", "full")
    results = []
    for qid in ("a", "b"):
        row = {"id": qid, "type": "multi-session", "abstention": False, "kazma_shown": 3,
               "full_sessions_dropped": 0}
        for c in conditions:
            row.update(lme.condition_columns(cache[qid][c], c, "plus", "flash"))
        results.append(row)
    summary = lme.run_summary(results, conditions, judge2="flash")
    run = {"split": "dev", "reader": "plus", "judge": "plus", "judge2": "flash", "conditions": list(conditions),
           "blocks_from": {}, "made_on": "2026-11-22", "usage": lme.run_usage(cache, ["a", "b"], conditions,
                                                                             ("plus", "flash")),
           **summary, "results": results}
    return run, cache


def test_rejudge_reorders_the_judges_from_the_cache_alone(lme):
    """``rejudge`` rebuilds a result file with the judges in another order,
    from the cache, asking no model. In the same order it gives the file
    back exactly (the control that it rebuilds what ``answer`` wrote)."""
    run, cache = _judged_run(lme)
    assert json.dumps(lme.rejudge(run, cache, "plus", "flash")) == json.dumps(run)
    swapped = lme.rejudge(run, cache, "flash", "plus")
    assert (swapped["judge"], swapped["judge2"]) == ("flash", "plus")
    assert swapped["rejudged"]["judges_before"] == ["plus", "flash"]
    assert swapped["overall"]["kazma"] == 0.5 and swapped["overall"]["full"] == 1.0
    assert run["overall"]["kazma"] == 0.5 and run["overall"]["full"] == 0.5
    row = swapped["results"][0]
    assert row["kazma"] is True and row["kazma_judge2"] is False and row["kazma_shown"] == 3
    assert swapped["usage"] == run["usage"] and swapped["judges_agree"]["overall"] == run["judges_agree"]["overall"]
    # A judge with no verdict on an answer is refused, never counted wrong.
    with pytest.raises(ValueError, match="other holds no verdict on 4"):
        lme.rejudge(run, cache, "other", "plus")
    del cache["b"]["full"]["judged"]["flash"]
    with pytest.raises(ValueError, match="flash holds no verdict on 1"):
        lme.rejudge(run, cache, "flash", "plus")
    # A judge asked for the verdict it lacks (``judge``) fills it.
    flash = _Scripted(["no"], model="flash")
    lme.judge_entry(cache["b"]["full"], _ITEM, judge=flash, second=_Scripted([], model="plus"))
    assert flash.asked == 1 and lme.rejudge(run, cache, "flash", "plus")["overall"]["full"] == 0.5


def test_the_reading_s_finding_is_kept_beside_its_labels(lme, tmp_path, monkeypatch):
    run, _cache = _judged_run(lme)
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps(run), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({f"{p['id']}|{p['condition']}": True
                                  for p in lme.pick_model_read(run["results"])}), encoding="utf-8")
    out = tmp_path / "model_read.json"
    monkeypatch.setattr(lme, "MODEL_READ", out)
    assert lme._cmd_model_read(answers, labels, "The first judge refuses answers that add a detail.") == 0
    held = json.loads(out.read_text(encoding="utf-8"))
    assert held["found"] == "The first judge refuses answers that add a detail." and held["judge"] == "plus"
    assert lme._cmd_model_read(answers, labels) == 0 and "found" not in json.loads(out.read_text(encoding="utf-8"))


# ── The recall fixes plan's A0: judges on any provider, samples ────────────


def test_a_judge_on_googles_endpoint_gets_its_own_switch_and_room(lme, monkeypatch):
    """Measured 2026-12-02 on Agent Platform: a thinking judge given 10
    tokens came back with a choice and no message, and DeepSeek's
    ``thinking`` field is not Google's. The judge sends Google's thinking
    budget, gets room for the thinking it cannot turn off, and an empty
    verdict is never kept as a "no". Control: a DeepSeek judge keeps its
    own switch."""
    import httpx

    sent: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent.append(body)
        if body["max_tokens"] < 100:
            return httpx.Response(200, json={"choices": [{"index": 0, "finish_reason": "length"}],
                                             "usage": {"prompt_tokens": 9, "completion_tokens": 0,
                                                       "total_tokens": 49,
                                                       "completion_tokens_details": {"reasoning_tokens": 40}}})
        return httpx.Response(200, json={"choices": [{"index": 0, "finish_reason": "stop",
                                                      "message": {"content": "yes"}}],
                                         "usage": {"prompt_tokens": 9, "completion_tokens": 1, "total_tokens": 50,
                                                   "completion_tokens_details": {"reasoning_tokens": 40}}})

    def chat(base_url: str, headers: dict) -> object:
        made = lme.Chat(model="gemini-3.8-flash", base_url=base_url, key="demo-provider-key", headers=headers)
        made.client = httpx.Client(transport=httpx.MockTransport(handle))
        return made

    google = chat("https://aiplatform.googleapis.com/v1/projects/demo-project/locations/global/endpoints/openapi",
                  {"x-goog-api-key": "demo-provider-key"})
    text, usage = google.ask("q", max_tokens=10)
    assert (text, usage.get("cut_at_limit")) == ("", 1) and not lme.usable_verdict(text, usage)
    assert sent[-1]["extra_body"] == {"google": {"thinking_config": {"thinking_budget": 0}}}
    assert "thinking" not in sent[-1]
    entry = {"hypothesis": "Lisbon"}
    lme.judge_entry(entry, {"question_id": "q1", "question_type": "single-session-user", "question": "Where?",
                            "answer": "Lisbon"}, judge=google)
    assert entry["judged"]["google/gemini-3.8-flash"]["verdict"] == "yes"
    assert sent[-1]["max_tokens"] == lme.VERDICT_TOKENS + lme.THINKING_ROOM
    assert lme.billed_output(usage) == 40
    deepseek = chat("https://api.deepseek.com", None)
    deepseek.ask("q", max_tokens=500)
    assert sent[-1]["thinking"] == {"type": "disabled"} and "extra_body" not in sent[-1]


def test_a_sample_is_drawn_by_category_in_proportion_and_fixed_by_its_seed(lme):
    ids = {"a": [f"a{i}" for i in range(60)], "b": [f"b{i}" for i in range(30)], "c": [f"c{i}" for i in range(10)]}
    drawn = lme.draw_by_category(ids, 50, "seed")
    assert len(drawn) == len(set(drawn)) == 50
    assert [sum(1 for i in drawn if i[0] == cat) for cat in "abc"] == [30, 15, 5]
    assert drawn == lme.draw_by_category(ids, 50, "seed") != lme.draw_by_category(ids, 50, "another")
    assert lme.draw_by_category({"a": ["x", "y"]}, 5, "seed") == ["x", "y"]


def test_a_rate_is_out_of_the_questions_answered(lme):
    rows = [{"type": "t", "kazma": True, "kazma_prompt_tokens": 1},
            {"type": "t", "kazma": False, "kazma_unasked": True, "kazma_prompt_tokens": 1}]
    o = lme.summarise_answers(rows, ("kazma",))["overall"]
    assert (o["kazma"], o["kazma_n"], o["n"]) == (1.0, 1, 2)


def test_a_verdict_is_read_under_the_name_its_judge_asked(lme):
    """Agent Platform's judge asks ``google/gemini-3.8-flash`` and keeps its
    verdict under that name; a run names ``gemini-3.8-flash`` (G0's first
    table read every rate "of 0"). Every harness reads a verdict by
    ``judged_by``. Control: a plain lookup of the run's name finds nothing."""
    import sys

    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import beam_bench
        import groupmembench_bench
        import locomo_bench
    finally:
        sys.path.pop(0)
    held = {"google/gemini-3.8-flash": {"verdict": "yes", "score": 1.0}}
    entry = {"hypothesis": "Lisbon", "judged": held}
    assert held.get("gemini-3.8-flash") is None
    assert lme.verdict_of(entry, "gemini-3.8-flash") == "yes"
    assert lme.verdict_of(entry, "gemini-2.5-flash") is None
    assert groupmembench_bench.verdict({"judged": {"google/gemini-3.8-flash": {"verdict": "Final: Correct"}}},
                                       "gemini-3.8-flash") is True
    assert beam_bench.score_of(entry, "gemini-3.8-flash") == 1.0
    q = {"changed": False}
    assert locomo_bench.verdict({"judged": {"original": held}}, q, "original", "gemini-3.8-flash") is True


def test_a_missing_second_verdict_is_left_out_of_the_agreement(lme):
    """A run capped by --stop-usd can leave an answer with no second
    verdict: it is no verdict, never a "no" counted as a disagreement.
    Control: two given verdicts that differ are a disagreement."""
    entry = {"hypothesis": "h", "judged": {"plus": {"verdict": "yes"}}}
    row = lme.condition_columns(entry, "kazma", "plus", "flash")
    assert row["kazma"] is True and row["kazma_judge2"] is None
    agree = lme.judges_agree([{"kazma": True, **{k: v for k, v in row.items() if k != "kazma"}},
                              {"kazma": True, "kazma_judge2": False}])
    assert (agree["overall"], agree["n"]) == (0.0, 1)


def test_the_spend_stop_is_hard_for_calls_in_flight(lme, monkeypatch):
    """--stop-usd is the owner's hard cap (the review of A0). Every attempt
    reserves its worst case before it is sent: a second call in flight past
    the stop is never sent; a dropped connection (maybe billed) is charged its
    reservation; a refused request is not. Control: checking the spend only
    after a call, as before, sends both."""
    import httpx

    cap = lme.SpendCap(stop=0.01)
    worst = cap.worst("gemini-2.5-flash-lite", 2_000, 16_384)
    assert 0.006 < worst < 0.01
    assert cap.reserve(worst) is True and cap.reserve(worst) is False  # the second call in flight
    cap.settle(worst, "gemini-2.5-flash-lite", {"prompt_tokens": 1000, "completion_tokens": 10, "total_tokens": 1010})
    assert abs(cap.usd - (1000 * 0.10 + 10 * 0.40) / 1e6) < 1e-12 and cap.reserved == 0.0
    assert cap.reserve(worst) is True
    cap.settle(worst, "gemini-2.5-flash-lite", None, billed_unknown=True)
    assert cap.usd > worst and cap.reached is False

    monkeypatch.setattr(lme, "SPEND", lme.SpendCap(stop=1.0))
    sent: list[int] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(len(request.content))
        if len(sent) == 1:
            raise httpx.ReadTimeout("dropped", request=request)
        return httpx.Response(400, json={"error": {"message": "bad request"}})

    chat = lme.Chat(model="gemini-2.5-flash-lite", base_url="https://aiplatform.googleapis.com/v1/projects/p/"
                    "locations/global/endpoints/openapi", key="demo-provider-key",
                    headers={"x-goog-api-key": "demo-provider-key"})
    # The stand-in provider sits under the client's own spend transport.
    chat.client = httpx.Client(transport=lme.bench_spend.SpendTransport(httpx.MockTransport(handle), lme.SPEND))
    monkeypatch.setattr(lme.time, "sleep", lambda _s: None)
    text, usage = chat.ask("q" * 200, max_tokens=50)
    one = lme.SPEND.worst("gemini-2.5-flash-lite", sent[0], 50)  # the request's body, as sent
    assert usage == {"error": 400} and len(sent) == 2
    assert abs(lme.SPEND.usd - one) < 1e-12 and lme.SPEND.reserved == 0.0  # the drop charged, the 400 not


def test_a_writes_spend_stop_is_hard_for_calls_in_flight(lme, tmp_path):
    """The writes' cap (``pilot.Spend`` through ``CachedModel``): a call
    reserves its worst case before it is sent, so two workers' calls never
    pass the stop together. Control: the second call is refused before the
    provider is asked."""
    import asyncio
    import sys

    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import longmemeval_facts_pilot as pilot
    finally:
        sys.path.pop(0)
    import httpx
    from kazma_core.llm_provider import LLMConfig, LLMProvider

    asked: list[int] = []
    gate = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        # Kazma's own provider over a slow stand-in: a capped write's
        # requests go through the spend guard (a double that sends none is
        # refused in a capped run, the third review).
        asked.append(1)
        await gate.wait()
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "model": "gemini-2.5-flash-lite",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "{}"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2}})

    provider = LLMProvider(LLMConfig(base_url="https://llm.example.test/v1", api_key="demo-provider-key",
                                     model="gemini-2.5-flash-lite"))
    provider._http = httpx.AsyncClient(base_url="https://llm.example.test/v1", transport=httpx.MockTransport(slow))
    spend = pilot.Spend((0.025, 0.25, 1.50), stop=0.03)
    model = pilot.CachedModel(provider, tmp_path / "replies-m.jsonl", spend)

    async def two() -> list:
        first = asyncio.ensure_future(model.chat([{"role": "user", "content": "a"}], max_tokens=16384))
        while not asked:
            await asyncio.sleep(0)
        second = asyncio.ensure_future(model.chat([{"role": "user", "content": "b"}], max_tokens=16384))
        await asyncio.sleep(0.05)
        gate.set()
        return await asyncio.gather(first, second, return_exceptions=True)

    first, second = asyncio.run(two())
    assert isinstance(second, pilot.SpendLimitError) and len(asked) == 1
    assert first.content == "{}" and spend.reserved == 0.0


def test_a_smaller_own_turn_sample_is_part_of_the_fixed_one(lme, tmp_path):
    """The owner's budget (2 Dec) asks Kazma's own turn on 150 a set: drawn
    from the committed 300 by category with the file's own seed, so every
    one of the 150 is in the 300 and each category keeps its share. Control:
    a smaller sample with no categories is refused."""
    ids = {"a": [f"a{i}" for i in range(200)], "b": [f"b{i}" for i in range(100)]}
    path = tmp_path / "turn_sample.json"
    drawn = lme.draw_by_category(ids, 60, "seed")
    path.write_text(json.dumps({"seed": "seed", "ids": drawn}), encoding="utf-8")
    full = lme.turn_sample(path)
    half = lme.turn_sample(path, 30, lambda qid: qid[0])
    assert full == set(drawn) and half <= full and len(half) == 30
    assert sum(1 for q in half if q[0] == "a") == 20
    assert lme.turn_sample(path, 30, lambda qid: qid[0]) == half
    import pytest

    with pytest.raises(SystemExit, match="category"):
        lme.turn_sample(path, 30)
