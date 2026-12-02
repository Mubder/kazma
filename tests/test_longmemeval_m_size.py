"""LongMemEval-M's sizing mode (``scripts/longmemeval_bench.py size``).

A small fixture in LongMemEval's shape. The real file stays outside the
repository, and the embedder is a stub: the mode embeds the sample, never
the whole file, and its report quotes none of the text.
"""

from __future__ import annotations

import ast
import hashlib
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
PLANTED = "ZEBRA-KEYS-PLANTED"


@pytest.fixture(scope="module")
def lme():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import longmemeval_bench as mod
    finally:
        sys.path.pop(0)
    return mod


class _Stub:
    """Counts texts. Never the real model."""

    def __init__(self) -> None:
        self.n = 0
        self.dim = 1024
        self.model = "stub"

    def encode(self, text: str) -> list[float]:
        del text
        self.n += 1
        return [0.0, 0.0, 0.0, 0.0]

    def encode_batch(self, texts: list[str]) -> list[list[float]]:
        return [self.encode(text) for text in texts]


def _item(qid: str, sentences: list[str]) -> dict:
    sessions = []
    for text in sentences:
        sessions.append([
            {"role": "user", "content": text},
            {"role": "assistant", "content": "Noted."},
        ])
    return {
        "question_id": qid, "question_type": "single-session-user", "question": "q", "answer": "a",
        "question_date": "2023/06/01 (Thu) 10:00", "answer_session_ids": ["s0"],
        "haystack_session_ids": [f"s{i}" for i in range(len(sessions))],
        "haystack_dates": ["2023/05/20 (Sat) 02:21"] * len(sessions),
        "haystack_sessions": sessions,
    }


def _fixture() -> list[dict]:
    return [_item("q1", [PLANTED, "a second round"]), _item("q2", ["third round", "fourth round"])]


def _clock():
    ticks = iter((0.0, 0.25))

    def now() -> float:
        return next(ticks)

    return now


def test_the_pin_is_the_downloaded_file(lme):
    assert lme.SOURCE["revision"].startswith("98d7416c24c7")
    digest = lme.SOURCE["sha256"][lme.M_FILE]
    assert digest.startswith("9d79e55247")
    assert len(digest) == 64


def test_a_wrong_file_is_refused(lme, tmp_path):
    (tmp_path / lme.M_FILE).write_text("[]", encoding="utf-8")
    with pytest.raises(SystemExit):
        lme.load_m(tmp_path)


def test_the_estimate_extrapolates_the_sample_and_quotes_nothing(lme):
    """Four rounds, each a different embed text, a sample of two. The estimate
    is the sample's rate times the distinct texts, not the sample's own
    seconds. These four texts are all distinct, so that count equals the
    rounds. Embedding all four, or printing the planted sentence, is the
    control."""
    stub = _Stub()
    report = lme.size_report(_fixture(), stub, sample=2, clock=_clock())
    assert report["questions"] == 2
    assert report["sessions"] == 4
    assert report["rounds"] == 4
    assert report["unique_texts"] == 4
    assert report["tokens"] > 0
    assert report["sample_n"] == 2
    assert report["sample_s"] == pytest.approx(0.25)
    assert report["encoded"] == stub.n == 2
    assert report["encoded"] != report["rounds"]
    assert report["estimate_s"] == pytest.approx(lme.embedding_estimate(report["unique_texts"], 0.25, 2))
    assert report["estimate_s"] != pytest.approx(report["sample_s"])
    assert report["estimate_s"] == pytest.approx(0.5)
    assert report["model_calls"] == 0
    assert report["retrieved"] is False and report["answered"] is False
    assert report["recall_included"] is False
    assert PLANTED not in json.dumps(report)

    whole = lme.size_report(_fixture(), _Stub(), sample=4, clock=_clock())
    assert whole["encoded"] == whole["rounds"] == 4
    assert whole["sampled_all"] is True


def test_embedding_estimate_is_not_the_raw_sample(lme):
    assert lme.embedding_estimate(100, 0.5, 10) == pytest.approx(5.0)
    assert lme.embedding_estimate(100, 0.5, 10) != pytest.approx(0.5)


def test_size_does_not_retrieve_or_answer(lme, tmp_path, monkeypatch, capsys):
    """The command prints the counts. Retrieve, answer and ask are not called,
    and the planted sentence is not in what it prints."""
    items = _fixture()
    path = tmp_path / lme.M_FILE
    path.write_text(json.dumps(items), encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.setitem(lme.SOURCE["sha256"], lme.M_FILE, digest)

    def boom(*_a, **_k):
        raise AssertionError("size must not retrieve or answer")

    monkeypatch.setattr(lme, "_cmd_retrieve", boom)
    monkeypatch.setattr(lme, "_cmd_answer", boom)
    monkeypatch.setattr(lme, "ask", boom)
    monkeypatch.setattr(lme, "_below_normal", lambda: False)

    def refuse_load(*_a, **_k):
        raise AssertionError("size must not json.load the file")

    real_loads = lme.json.loads

    def refuse_whole_list(text, *a, **k):
        if isinstance(text, str) and PLANTED in text and text.lstrip().startswith("["):
            raise AssertionError("size parsed the question list as one string")
        return real_loads(text, *a, **k)

    monkeypatch.setattr(lme.json, "load", refuse_load)
    monkeypatch.setattr(lme.json, "loads", refuse_whole_list)
    monkeypatch.setattr(lme, "_limit_cpu_threads", lambda: None)
    monkeypatch.setattr(lme, "_private_data_folder", lambda: None)
    stub = _Stub()
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: stub)
    assert lme.main(["size", "--data", str(tmp_path), "--sample", "2"]) == 0
    out = capsys.readouterr().out
    assert PLANTED not in out
    report = json.loads(out)
    assert report["rounds"] == 4
    assert report["unique_texts"] == 4
    assert report["encoded"] == 2
    assert report["priority"] == "not lowered"
    assert "near-equal" in report["batch_what"]
    assert "the way a retrieve run batches" not in out
    # One warm-up encode so the sample's clock excludes the model load, then
    # the two sampled rounds. Not the other two rounds.
    assert stub.n == 3
    assert report["model_calls"] == 0


def test_the_estimate_counts_distinct_texts_not_every_round(lme):
    """Repeated and blank rounds are not embedded again. Multiplying by every
    round is the control."""
    items = [_item("q1", ["same", "same"]), _item("q2", ["same", "other"])]
    items[1]["haystack_sessions"].append([
        {"role": "user", "content": "   "},
        {"role": "assistant", "content": ""},
    ])
    report = lme.size_report(items, _Stub(), sample=2, clock=_clock())
    assert report["rounds"] == 5
    assert report["unique_texts"] == 2
    assert report["estimate_s"] == pytest.approx(lme.embedding_estimate(2, 0.25, 2))
    assert report["estimate_s"] == pytest.approx(0.25)
    assert report["estimate_s"] != pytest.approx(lme.embedding_estimate(report["rounds"], 0.25, 2))
    dumped = json.dumps(report)
    assert PLANTED not in dumped
    assert "the way a retrieve run batches" not in dumped
    assert "the way a retrieve run batches" not in (lme.measure_sample.__doc__ or "")
    assert "quartile" in report["batch_what"]
    assert "near-equal" in report["batch_what"]


def _preorder(fn: ast.FunctionDef):
    """Statements of *fn*, nested functions left for their own visit."""
    stack: list[ast.AST] = []
    for stmt in reversed(fn.body):
        stack.append(stmt)
    while stack:
        cur = stack.pop()
        yield cur
        children = [child for child in ast.iter_child_nodes(cur)
                    if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        stack.extend(reversed(children))


def _call_names(fn: ast.FunctionDef) -> list[str]:
    names = []
    for node in _preorder(fn):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if isinstance(name, str):
                names.append(name)
    return names


def _reads_embed_lengths(expr: ast.AST) -> bool:
    for node in ast.walk(expr):
        if isinstance(node, ast.Constant) and node.value == "embed_lengths":
            return True
        if isinstance(node, ast.Name) and node.id == "embed_lengths":
            return True
    return False


def _sample_plan_reads_every_round(fn: ast.FunctionDef) -> bool:
    """True when a ``_sample_plan`` call's lengths are the per-round list."""
    assigned: dict[str, ast.AST] = {}
    for node in _preorder(fn):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            assigned[node.targets[0].id] = node.value
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_sample_plan" and node.args):
            continue
        arg = node.args[0]
        expr = assigned.get(arg.id, arg) if isinstance(arg, ast.Name) else arg
        if _reads_embed_lengths(expr):
            return True
    return False


def _sample_callers(tree: ast.AST) -> list[str]:
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and any(
                isinstance(sub, ast.Call) and getattr(sub.func, "id", None) == "_sample_plan"
                for sub in _preorder(node)):
            names.append(node.name)
    return names


def _sample_population_gaps(tree: ast.AST) -> list[str]:
    """Functions that draw the embedding sample from every round.

    The population is the distinct non-empty texts. A caller that passes
    ``embed_lengths`` (every round, empties and repeats included) is a gap.
    No caller at all is a gap too: the sample would have nowhere to be drawn.
    """
    callers = _sample_callers(tree)
    if not callers:
        return ["no sample"]
    return [name for name in callers
            if _sample_plan_reads_every_round(_function(tree, name))]


def _function(tree: ast.AST, name: str) -> ast.FunctionDef:
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(name)


def test_the_sample_is_the_distinct_texts(lme, tmp_path, monkeypatch):
    """The sample is drawn from the distinct non-empty texts, the same set
    the estimate multiplies by.

    One long English text repeated, one Arabic text, and an empty round.
    Drawing from every round is the control: that draw's two shortest are
    the empty text and the Arabic one, and the English text is missing.
    The streamed count takes the same population.
    """
    from kazma_core.memory.episode_text import embed_text

    english = "alpha " * 40
    arabic = "انتقلت إلى بورتو الشهر الماضي وبقيت هناك"
    items = [_item("q1", [english, english]), _item("q2", [arabic])]
    items[1]["haystack_sessions"].append([
        {"role": "user", "content": "   "},
        {"role": "assistant", "content": ""},
    ])
    items[1]["haystack_session_ids"].append("s-empty")
    items[1]["haystack_dates"].append("2023/05/20 (Sat) 02:21")
    long_text = embed_text(english, "Noted.", "")
    arabic_text = embed_text(arabic, "Noted.", "")
    # Lengths the sample must be drawn from. Computed here, not read off a
    # new key: on the old count that key is missing and the failure would
    # be the key, not the population.
    distinct_lengths = [len(long_text), len(arabic_text)]
    counts = lme.corpus_counts(items)
    assert counts["rounds"] == 4
    assert counts["unique_texts"] == 2
    assert 0 in counts["embed_lengths"]
    # The control population. The empty round is one of the two drawn, and
    # the repeated English text is not.
    wrong = lme._sample_plan(list(counts["embed_lengths"]), 2)
    assert 0 in (counts["embed_lengths"][i] for i in wrong)
    assert len(long_text) not in (counts["embed_lengths"][i] for i in wrong)

    seen: list[list[int]] = []
    real_plan = lme._sample_plan

    def record(lengths, sample):
        seen.append(list(lengths))
        return real_plan(lengths, sample)

    monkeypatch.setattr(lme, "_sample_plan", record)

    class _Recording(_Stub):
        def __init__(self) -> None:
            super().__init__()
            self.batches: list[list[str]] = []

        def encode_batch(self, texts: list[str]) -> list[list[float]]:
            self.batches.append(list(texts))
            return super().encode_batch(texts)

    stub = _Recording()
    report = lme.size_report(items, stub, sample=2, clock=_clock())
    assert seen == [distinct_lengths]
    encoded = [text for batch in stub.batches for text in batch]
    assert set(encoded) == {long_text, arabic_text}
    assert encoded.count(long_text) == 1
    assert "" not in encoded
    assert report["sample_n"] == report["unique_texts"] == 2
    assert report["sampled_all"] is True
    assert report["rounds"] == 4
    assert long_text not in json.dumps(report)
    assert arabic_text not in json.dumps(report)
    assert "the sample is drawn from the distinct non-empty texts" in report["embed_what"]

    path = tmp_path / "m.json"
    path.write_text(json.dumps(items), encoding="utf-8")
    streamed = lme.stream_counts(path, chunk=3)
    assert [length for _digest, length in streamed["distinct"]] == distinct_lengths
    stream_stub = _Recording()
    streamed_report = lme._size_from_counts(
        streamed, lme.iter_m(path, chunk=3), stream_stub, sample=2, clock=_clock(), batch=32)
    assert seen[1] == distinct_lengths
    stream_encoded = [text for batch in stream_stub.batches for text in batch]
    assert set(stream_encoded) == {long_text, arabic_text}
    assert "" not in stream_encoded
    assert streamed_report["unique_texts"] == 2
    assert streamed_report["estimate_s"] == pytest.approx(
        lme.embedding_estimate(2, streamed_report["sample_s"], streamed_report["sample_n"]))

    source = (REPO / "scripts" / "longmemeval_bench.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert _sample_callers(tree) == ["_take_sample"]
    assert _sample_population_gaps(tree) == []
    # The digest list is dropped before the model loads. The control calls
    # the embedder first and would hold every digest beside the model.
    order = _call_names(_function(tree, "_cmd_size"))
    assert order.index("_take_sample") < order.index("get_embedder")
    early = ast.parse(
        "def _cmd_size():\n"
        "    embedder = get_embedder()\n"
        "    want = _take_sample(counted, sample)\n"
    )
    early_order = _call_names(_function(early, "_cmd_size"))
    assert early_order.index("_take_sample") > early_order.index("get_embedder")
    old = ast.parse(
        "def _size_from_counts(counted, sample):\n"
        "    lengths = list(counted['embed_lengths'])\n"
        "    return _sample_plan(lengths, sample)\n"
    )
    assert _sample_population_gaps(old) == ["_size_from_counts"]
    absent = ast.parse("def size_report():\n    return 0\n")
    assert _sample_population_gaps(absent) == ["no sample"]


def test_questions_are_read_one_at_a_time(lme, tmp_path, monkeypatch):
    """A handful of characters at a time still yields the questions. Parsing
    the file as one string is the control."""
    lme.corpus_counts(_fixture())
    path = tmp_path / "m.json"
    path.write_text(json.dumps(_fixture()), encoding="utf-8")

    def boom(*_a, **_k):
        raise AssertionError("the file was parsed as one string")

    monkeypatch.setattr(lme.json, "load", boom)
    monkeypatch.setattr(lme.json, "loads", boom)
    assert list(lme.iter_m(path, chunk=3)) == _fixture()
    streamed = lme.stream_counts(path, chunk=3)
    counted = lme.corpus_counts(_fixture())
    for key in ("questions", "sessions", "rounds", "tokens", "unique_texts", "embed_lengths", "distinct"):
        assert streamed[key] == counted[key]


def test_a_truncated_list_is_refused_without_the_question(lme, tmp_path):
    """A file that is not a finished list stops. The message does not carry
    the question, and the read does not hang."""
    cut = tmp_path / "cut.json"
    cut.write_text('[{"question": "' + PLANTED + '", "haystack_sessions": [', encoding="utf-8")
    bare = tmp_path / "bare.json"
    bare.write_text("[", encoding="utf-8")
    obj = tmp_path / "obj.json"
    obj.write_text("{}", encoding="utf-8")
    for path in (cut, bare, obj):
        with pytest.raises(SystemExit) as caught:
            list(lme.iter_m(path, chunk=3))
        assert PLANTED not in str(caught.value)


def test_load_m_checks_the_hash_and_does_not_parse(lme, tmp_path, monkeypatch):
    path = tmp_path / lme.M_FILE
    path.write_text(json.dumps(_fixture()), encoding="utf-8")
    monkeypatch.setitem(lme.SOURCE["sha256"], lme.M_FILE, hashlib.sha256(path.read_bytes()).hexdigest())

    def boom(*_a, **_k):
        raise AssertionError("load_m parsed the file")

    monkeypatch.setattr(lme.json, "load", boom)
    monkeypatch.setattr(lme.json, "loads", boom)
    assert lme.load_m(tmp_path) == path


def test_a_failed_priority_drop_is_said(lme, monkeypatch, caplog):
    monkeypatch.setattr(lme, "_priority_lowered", lambda: True)
    assert lme._below_normal() is True
    assert lme._priority_word(True) == "below normal"
    assert "could not lower priority" not in caplog.text

    monkeypatch.setattr(lme, "_priority_lowered", lambda: False)
    with caplog.at_level("WARNING"):
        assert lme._below_normal() is False
    assert lme._priority_word(False) == "not lowered"
    assert "could not lower priority" in caplog.text

    def boom():
        raise OSError("nice")

    monkeypatch.setattr(lme, "_priority_lowered", boom)
    assert lme._below_normal() is False
