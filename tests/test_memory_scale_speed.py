"""The scale bench (``scripts/memory_scale_speed.py``, the memory plan's W8).

A private store is filled with the bench's own insert and recall is timed.
The embedder here is a stub. Nothing of an install is opened, and the real
model is not loaded.

* 1x is the episode count in ``live_lengths.json``. 10x and 100x are that
  count times the factor, in the counter and in the database.
* The report carries p50, p95, model calls and tokens, in English and Arabic.
  A report with Arabic removed is the control.
* One slow recall is the p95. The same questions, all fast, are the control.
"""

from __future__ import annotations

import ast
import json
import sqlite3
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def scale():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import memory_scale_speed as mod
    finally:
        sys.path.pop(0)
    return mod


def test_one_x_is_the_published_episode_count(scale):
    """1x is the file's episode count. A second hardcoded number would drift."""
    lengths = json.loads((REPO / "tests" / "fixtures" / "memory_bench" / "live_lengths.json").read_text(
        encoding="utf-8"))
    assert scale.ONE_X_EPISODES == int(lengths["episodes"]) == 1723
    assert scale.store_counts(1)["episodes"] == 1723
    assert scale.store_counts(10)["episodes"] == 17230
    assert scale.store_counts(100)["episodes"] == 172300
    with pytest.raises(ValueError):
        scale.store_counts(2)


def test_the_question_set_is_both_languages(scale):
    assert scale.question_set_problems(scale.QUESTIONS) == []
    english = [q for q in scale.QUESTIONS if q["lang"] == "en"]
    assert scale.question_set_problems(english)  # the control: one language is refused


def test_sizes_are_built_as_declared_and_filler_stores_no_fact(scale, tmp_path):
    """The database holds the declared rows. A store with no preference planted
    holds no belief: the Zipf filler is the control."""
    embedder = scale.StubEmbedder()
    path = tmp_path / "ten.db"
    held = scale.build_store(path, embedder, factor=10, episodes=2, fact_every=2)
    declared = scale.store_counts(10, episodes=2, fact_every=2)
    conn = sqlite3.connect(path)
    try:
        stored = int(conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0])
    finally:
        conn.close()
    assert stored == held["episodes"] == declared["episodes"] == 20
    assert held["facts_en"] > 0
    assert held["facts_ar"] > 0
    assert held["facts"] == held["facts_en"] + held["facts_ar"]

    plain = scale.build_store(tmp_path / "plain.db", scale.StubEmbedder(), factor=1, episodes=4, fact_every=0)
    assert plain["episodes"] == 4
    assert plain["facts"] == 0
    assert plain["fact_turns"] == 0


def test_recall_reports_times_calls_and_both_languages(scale, tmp_path):
    """Recall's paid calls and tokens are counted, and both languages are timed.
    The embedder is the stub the recall itself is given."""
    questions = ({"lang": "en", "text": "Where do I live?"}, {"lang": "ar", "text": "وين أسكن؟"})
    embedder = scale.CountingEmbedder(scale.StubEmbedder())
    report = scale.measure((1,), embedder, episodes=4, fact_every=25, questions=questions)
    row = report["sizes"]["1"]
    assert row["episodes"] == 4
    assert row["model_calls"] == 0
    assert row["prompt_tokens"] == 0
    assert row["completion_tokens"] == 0
    assert row["local_embeds"] == len(questions)
    assert row["warmup_s"] >= 0.0
    assert "local_only" in report["tokens_what"]
    assert "write_episode" in report["fill_what"]
    assert "p50" in row["recall_s"] and "p95" in row["recall_s"]
    assert "p50" in row["by_lang"]["en"] and "p50" in row["by_lang"]["ar"]
    assert scale.report_problems(report, questions, factors=(1,), episodes=4, fact_every=25) == []

    broken = json.loads(json.dumps(report))
    del broken["sizes"]["1"]["by_lang"]["ar"]
    problems = scale.report_problems(broken, questions, factors=(1,), episodes=4, fact_every=25)
    assert any(p.endswith("missing ar") for p in problems)  # the control


def test_a_planted_slow_recall_shows_in_p95(scale):
    """p95 is the product measures' rank. Ten questions, one of them slow:
    that one is the p95. The same ten, all fast, stay fast: the control.
    The clock is injected, so the test does not sleep."""
    clock = {"t": 0.0}

    def now() -> float:
        return clock["t"]

    slow = "the slow question"
    questions = [{"lang": "en" if i % 2 == 0 else "ar", "text": f"q{i}"} for i in range(9)]
    questions.append({"lang": "en", "text": slow})

    def recall(text: str, _conn: object) -> None:
        clock["t"] += 0.4 if text == slow else 0.001

    timed = scale.time_recalls(None, questions, recall_fn=recall, clock=now)
    assert timed["recall_s"]["n"] == 10
    assert timed["recall_s"]["p50"] == pytest.approx(0.001)
    assert timed["recall_s"]["p95"] == pytest.approx(0.4)
    assert timed["slowest_question"] == slow
    # The untimed recall is outside the set. It is not one of the ten, and it
    # is not the planted slow question, so it cannot move p95.
    assert scale.WARMUP_TEXT not in {q["text"] for q in questions}
    assert scale.WARMUP_TEXT not in {q["text"] for q in scale.QUESTIONS}
    assert timed["warmup_s"] == pytest.approx(0.001)

    clock["t"] = 0.0

    def fast(text: str, _conn: object) -> None:
        del text
        clock["t"] += 0.001

    control = scale.time_recalls(None, questions, recall_fn=fast, clock=now)
    assert control["recall_s"]["p95"] == pytest.approx(0.001)
    assert control["recall_s"]["p50"] == pytest.approx(0.001)
    assert control["warmup_s"] == pytest.approx(0.001)
    assert control["recall_s"]["n"] == 10


def test_a_dead_embedder_does_not_start_the_bench(scale):
    """An embedder that returns nothing must not be timed as if it had worked."""

    class _Dead:
        def encode_batch(self, texts: list[str]) -> list[list[float]]:
            return [[] for _ in texts]

    with pytest.raises(SystemExit):
        scale._warm(_Dead())


def test_only_100x_is_refused_at_two_hours(scale, tmp_path):
    """100x runs only when the fill estimate is under two hours. 10x is not
    gated on that number. The sample is the fill, not the recall."""
    del tmp_path
    assert scale.within_two_hours(7199.9, factor=100) is True
    assert scale.within_two_hours(7200, factor=100) is False
    assert scale.within_two_hours(8000, factor=10) is True
    over = {"sizes": {"100": {"fill_s": 8000.0}}}
    under = {"sizes": {"100": {"fill_s": 1000.0}}}
    assert scale.hundred_x_block(over)
    assert scale.hundred_x_block(under) is None

    sized = scale.estimate_fill(scale.StubEmbedder(), sample=2, episodes=2)
    assert sized["recall_included"] is False
    assert sized["sample_n"] == 2
    assert sized["sizes"]["100"]["episodes"] == 200
    assert sized["sizes"]["1"]["episodes"] == 2
    assert sized["sizes"]["100"]["fill_s"] == pytest.approx(sized["per_episode_s"] * 200)
    assert "write_episode" in sized["fill_what"]


def test_each_size_embeds_its_questions(scale, tmp_path):
    """Every factor encodes the question set.

    One wrapper kept across two recalls is the control: recall's
    question-vector cache is keyed by the embedder's identity, the set fits
    in its 64 entries, and the second recall embeds nothing.
    """
    questions = ({"lang": "en", "text": "Where do I live?"}, {"lang": "ar", "text": "وين أسكن؟"})
    path = tmp_path / "one.db"
    embedder = scale.CountingEmbedder(scale.StubEmbedder())
    scale.build_store(path, embedder, factor=1, episodes=2, fact_every=0)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        embedder.reset()
        first = scale.time_recalls(conn, questions, recall_fn=scale._product_recall, embedder=embedder)
        embedder.reset()
        second = scale.time_recalls(conn, questions, recall_fn=scale._product_recall, embedder=embedder)
    finally:
        conn.close()
    assert first["local_embeds"] == len(questions)
    assert second["local_embeds"] == 0

    report = scale.measure((1, 10), scale.StubEmbedder(), episodes=2, fact_every=0, questions=questions)
    # The embed count for every size first. A run that reused one wrapper
    # leaves 10x at 0, and that is the failure. Reading warmup_s in the same
    # loop fails earlier, on a key the old report did not have.
    for key in ("1", "10"):
        assert report["sizes"][key]["local_embeds"] == len(questions)
    for key in ("1", "10"):
        assert report["sizes"][key]["warmup_s"] >= 0.0


def test_a_failed_priority_drop_is_not_called_below_normal(scale, monkeypatch, caplog, capsys):
    """A report says below normal only when the drop happened."""
    monkeypatch.setattr(scale, "_priority_lowered", lambda: True)
    assert scale._below_normal() is True
    assert scale._machine(True)["priority"] == "below normal"
    assert "could not lower priority" not in caplog.text

    monkeypatch.setattr(scale, "_priority_lowered", lambda: False)
    with caplog.at_level("WARNING"):
        assert scale._below_normal() is False
    assert scale._machine(False)["priority"] == "not lowered"
    assert "could not lower priority" in caplog.text

    def boom():
        raise OSError("nice")

    monkeypatch.setattr(scale, "_priority_lowered", boom)
    assert scale._below_normal() is False

    monkeypatch.setattr(scale, "_below_normal", lambda: False)
    monkeypatch.setattr(scale, "_private_data_folder", lambda: None)
    monkeypatch.setattr(scale, "_limit_threads", lambda: None)
    monkeypatch.setattr(scale, "_real_embedder", lambda: scale.StubEmbedder())
    monkeypatch.setattr(scale, "_warm", lambda _embedder: None)
    monkeypatch.setattr(scale, "measure", lambda *_a, **_k: {"sizes": {}})
    assert scale.main(["run", "--factors", "1"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["machine"]["priority"] == "not lowered"


def _subcommands(tree: ast.AST) -> list[str]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "add_parser":
            arg = node.args[0] if node.args else None
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                found.append(arg.value)
    return found


def _function(tree: ast.AST, name: str) -> ast.FunctionDef | None:
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    return None


def _size_branch_names_priority(fn: ast.FunctionDef | None) -> bool:
    """The ``size`` branch of ``main`` sets the priority word before it prints."""
    if fn is None:
        return False
    for stmt in fn.body:
        if not isinstance(stmt, ast.If) or not isinstance(stmt.test, ast.Compare):
            continue
        compared = stmt.test.comparators
        if not compared or not isinstance(compared[0], ast.Constant) or compared[0].value != "size":
            continue
        named = False
        for node in ast.walk(stmt):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_priority_word":
                named = True
            if isinstance(node, ast.Constant) and node.value == "priority":
                named = True
        return named
    return False


def _run_branch_names_priority(fn: ast.FunctionDef | None) -> bool:
    """``run`` prints ``_machine``, which carries the priority word."""
    if fn is None:
        return False
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_machine":
            return True
    return False


def _priority_gaps(tree: ast.AST) -> list[str]:
    """Commands whose printed report does not name the priority.

    ``size`` and ``run`` are the commands this bench has. A further command
    is a gap until a report check names it. The word itself lives in one
    place (``_priority_word``); ``run`` reaches it through ``_machine``.
    """
    commands = _subcommands(tree)
    gaps = []
    main = _function(tree, "main")
    if "size" in commands and not _size_branch_names_priority(main):
        gaps.append("size")
    if "run" in commands and not _run_branch_names_priority(main):
        gaps.append("run")
    gaps.extend(cmd for cmd in commands if cmd not in {"size", "run"})
    return gaps


def test_size_prints_its_priority(scale, monkeypatch, capsys):
    """``size`` names the priority in the report it prints, as ``run`` does.

    The fill estimate on its own has no priority word: printing that dict is
    the control, and it is what ``size`` used to print. A ``size`` branch
    that prints the estimate and never names the priority is the source
    control. ``run`` is the other command; its report is checked above.
    """
    source = (REPO / "scripts" / "memory_scale_speed.py").read_text(encoding="utf-8")
    assert _priority_gaps(ast.parse(source)) == []
    # The size branch prints the fill and never names the priority.
    missing = ast.parse(
        "def main(args):\n"
        "    sub.add_parser('size')\n"
        "    sub.add_parser('run')\n"
        "    if args.cmd == 'size':\n"
        "        print(estimate_fill())\n"
        "        return 0\n"
        "    report['machine'] = _machine(lowered)\n"
    )
    extra = ast.parse(
        "def main(args):\n"
        "    sub.add_parser('size')\n"
        "    sub.add_parser('probe')\n"
        "    if args.cmd == 'size':\n"
        "        sized['priority'] = _priority_word(lowered)\n"
        "        print(sized)\n"
        "    report['machine'] = _machine(lowered)\n"
    )
    assert _priority_gaps(missing) == ["size"]
    assert _priority_gaps(extra) == ["probe"]

    monkeypatch.setattr(scale, "_private_data_folder", lambda: None)
    monkeypatch.setattr(scale, "_limit_threads", lambda: None)
    monkeypatch.setattr(scale, "_real_embedder", lambda: scale.StubEmbedder())
    monkeypatch.setattr(scale, "_warm", lambda _embedder: None)
    alone = scale.estimate_fill(scale.StubEmbedder(), sample=1, episodes=1)
    assert "priority" not in alone  # the control: the fill dict is not the report

    monkeypatch.setattr(scale, "_below_normal", lambda: False)
    assert scale.main(["size", "--sample", "1"]) == 0
    refused = json.loads(capsys.readouterr().out)
    assert refused["priority"] == "not lowered"

    monkeypatch.setattr(scale, "_below_normal", lambda: True)
    assert scale.main(["size", "--sample", "1"]) == 0
    lowered = json.loads(capsys.readouterr().out)
    assert lowered["priority"] == "below normal"


def _priority_lowered_fns(root: Path) -> list[tuple[str, ast.FunctionDef]]:
    """Every ``_priority_lowered`` under ``scripts/``. The benches each have one."""
    found = []
    for path in sorted((root / "scripts").glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_priority_lowered":
                found.append((path.relative_to(root).as_posix(), node))
    return found


def _handle_gaps(fn: ast.FunctionDef) -> list[str]:
    """A drop whose handle is not pointer-sized, or which uses ``ctypes.windll``.

    ``windll`` truncates ``GetCurrentProcess`` and ``SetPriorityClass`` fails
    with error 6. The class does not change.
    """
    has_handle = False
    has_windll = False
    for node in ast.walk(fn):
        if isinstance(node, ast.Attribute) and node.attr == "HANDLE":
            has_handle = True
        if isinstance(node, ast.Name) and node.id == "HANDLE":
            has_handle = True
        if isinstance(node, ast.Attribute) and node.attr == "windll":
            has_windll = True
    gaps = []
    if not has_handle:
        gaps.append("no HANDLE")
    if has_windll:
        gaps.append("windll")
    return gaps


def test_the_priority_drop_uses_a_pointer_handle(tmp_path):
    """Both benches lower priority with a pointer-sized handle.

    The truncated ``ctypes.windll`` call is the control: it returns false
    with error 6 and leaves the class alone, which is what a report used to
    call ``not lowered`` about a process that was already below normal.
    """
    import os
    import subprocess

    found = _priority_lowered_fns(REPO)
    assert [name for name, _fn in found] == [
        "scripts/longmemeval_bench.py",
        "scripts/memory_scale_speed.py",
    ]
    assert [_handle_gaps(fn) for _name, fn in found] == [[], []]
    broken = ast.parse(
        "def _priority_lowered():\n"
        "    import ctypes\n"
        "    kernel = ctypes.windll.kernel32\n"
        "    return bool(kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000))\n"
    )
    broken_fn = next(node for node in ast.walk(broken) if isinstance(node, ast.FunctionDef))
    assert _handle_gaps(broken_fn) == ["no HANDLE", "windll"]
    if os.name != "nt":
        return
    script = tmp_path / "drop_check.py"
    script.write_text(
        "import ctypes\n"
        "import sys\n"
        "from ctypes import wintypes\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import memory_scale_speed as scale\n"
        "import longmemeval_bench as lme\n"
        "kernel = ctypes.windll.kernel32\n"
        "kernel.GetLastError.restype = wintypes.DWORD\n"
        "bad = bool(kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x00004000))\n"
        "err = int(kernel.GetLastError())\n"
        "ok_scale = scale._priority_lowered()\n"
        "ok_lme = lme._priority_lowered()\n"
        "proper = ctypes.WinDLL('kernel32', use_last_error=True)\n"
        "proper.GetCurrentProcess.restype = wintypes.HANDLE\n"
        "proper.GetPriorityClass.argtypes = [wintypes.HANDLE]\n"
        "proper.GetPriorityClass.restype = wintypes.DWORD\n"
        "cls = int(proper.GetPriorityClass(proper.GetCurrentProcess()))\n"
        "print(f'{bad} {err} {ok_scale} {ok_lme} {cls}')\n",
        encoding="utf-8",
    )
    ran = subprocess.run(
        [sys.executable, str(script), str(REPO / "scripts")],
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert ran.returncode == 0, ran.stderr
    bad, err, ok_scale, ok_lme, cls = ran.stdout.strip().split()
    assert bad == "False" and err == "6"
    assert ok_scale == "True" and ok_lme == "True"
    assert cls == "16384"


def test_a_kept_store_is_filled_once_and_reused(scale, tmp_path, monkeypatch):
    """``run --keep``: the first run fills and keeps the store; the next times a
    copy of it and fills nothing (C4: two versions of the code on one store).
    A run without it fills every time: the control."""
    questions = ({"lang": "en", "text": "Where do I live?"}, {"lang": "ar", "text": "وين أسكن؟"})
    keep = tmp_path / "kept"
    first = scale.measure((1,), scale.StubEmbedder(), episodes=3, fact_every=0, questions=questions, keep=keep)
    assert (keep / "1x.db").is_file() and (keep / "1x-ops.db").is_file() and (keep / "1x.json").is_file()
    assert "reused_store" not in first["sizes"]["1"]
    filled = []
    real = scale.build_store
    monkeypatch.setattr(scale, "build_store", lambda *a, **k: filled.append(1) or real(*a, **k))
    again = scale.measure((1,), scale.StubEmbedder(), episodes=3, fact_every=0, questions=questions, keep=keep)
    assert filled == [] and again["sizes"]["1"]["reused_store"] == "1x.db"
    assert again["sizes"]["1"]["fill_s"] == first["sizes"]["1"]["fill_s"]
    assert again["sizes"]["1"]["episodes"] == first["sizes"]["1"]["episodes"] == 3
    scale.measure((1,), scale.StubEmbedder(), episodes=3, fact_every=0, questions=questions)
    assert filled == [1]


def test_a_kept_store_filled_otherwise_is_refused(scale, tmp_path):
    """A kept store is reused only when it was filled as the run asks: one of
    other episodes, facts or embedder is refused, never timed in its place
    (the C4 review). Control: the same settings reuse it."""
    questions = ({"lang": "en", "text": "Where do I live?"},)
    keep = tmp_path / "kept"
    scale.measure((1,), scale.StubEmbedder(), episodes=3, fact_every=0, questions=questions, keep=keep)

    class Other(scale.StubEmbedder):
        def __init__(self) -> None:
            super().__init__()
            self.model = "other"

    for asked in ({"episodes": 4, "fact_every": 0, "embedder": scale.StubEmbedder()},
                  {"episodes": 3, "fact_every": 2, "embedder": scale.StubEmbedder()},
                  {"episodes": 3, "fact_every": 0, "embedder": Other()}):
        embedder = asked.pop("embedder")
        with pytest.raises(ValueError, match="was filled with"):
            scale.measure((1,), embedder, questions=questions, keep=keep, **asked)
    again = scale.measure((1,), scale.StubEmbedder(), episodes=3, fact_every=0, questions=questions, keep=keep)
    assert again["sizes"]["1"]["reused_store"] == "1x.db"


def test_a_real_embedder_is_named_by_its_model(scale):
    """The counting wrapper named every real embedder "counting" (they keep
    their name in ``_model_name``), so a store a real model filled was reused
    for another (the recheck of cccccb651's nit)."""

    class Real:
        _model_name = "BAAI/bge-m3"

    class Other:
        _model_name = "intfloat/multilingual-e5-small"

    assert scale.CountingEmbedder(Real()).model == "BAAI/bge-m3"
    assert scale.CountingEmbedder(Other()).model != scale.CountingEmbedder(Real()).model
    assert scale.CountingEmbedder(scale.StubEmbedder()).model == "stub"


# ── a fill stopped halfway resumes (29 Nov: 7.5 hours of embedding at risk) ──

_CHILD = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
import memory_scale_speed as scale

class Slow(scale.StubEmbedder):
    def encode_batch(self, texts):
        time.sleep(0.02)
        return super().encode_batch(texts)

scale.build_store(scale.Path(sys.argv[2]), Slow(), factor=1, episodes=int(sys.argv[3]), fact_every=25)
print("FINISHED")
"""


def _store_state(path: Path) -> tuple[list[tuple], list[tuple]]:
    conn = sqlite3.connect(path)
    try:
        episodes = conn.execute("SELECT id, user_text, assistant_text, embedding FROM episodes ORDER BY id").fetchall()
        beliefs = conn.execute(
            "SELECT subject, predicate, object FROM beliefs WHERE valid_until IS NULL AND invalidated_at IS NULL "
            "ORDER BY subject, predicate, object").fetchall()
        return episodes, beliefs
    finally:
        conn.close()


def test_a_fill_killed_halfway_resumes_where_it_stopped(scale, tmp_path):
    """A fill in its own process is killed in its second chunk of turns (no
    clean exit: TerminateProcess). The next fill of that store resumes: the
    episodes already written are not embedded again, the quick pass runs
    from the first turn it had not finished, and the store ends as an
    uninterrupted fill's does. Control: the old fill wrote nothing it could
    resume from (no progress), and a store filled otherwise is refused."""
    import os
    import subprocess
    import time

    n = 600  # three chunks of 256
    whole = tmp_path / "whole.db"
    counted = scale.CountingEmbedder(scale.StubEmbedder())
    scale.build_store(whole, counted, factor=1, episodes=n, fact_every=25)
    full_encodes = counted.encodes

    stopped = tmp_path / "work" / "1x.filling.db"
    env = {**os.environ, "KAZMA_DATA_DIR": str(tmp_path / "data"), "KAZMA_USER_HOME": str(tmp_path / "data"),
           "KAZMA_EMBED_PROVIDER": "local", "KAZMA_OPS_ALERTS": "0", "KAZMA_EMBEDDER_PREWARM": "0"}
    child = subprocess.Popen([sys.executable, "-c", _CHILD, str(REPO / "scripts"), str(stopped), str(n)],
                             env=env, cwd=str(tmp_path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        until = time.monotonic() + 120
        while time.monotonic() < until and child.poll() is None:
            done = (scale.fill_progress(stopped) or {}).get("turns_done") or 0
            if done >= 300:
                break
            time.sleep(0.05)
        assert child.poll() is None, child.stdout.read().decode(errors="replace")[-2000:]
        child.kill()  # a crash: no cleanup runs
        child.wait(timeout=30)
    finally:
        if child.poll() is None:
            child.kill()
    # Windows lets go of a killed process's files a moment after it ends.
    left = None
    for _ in range(100):
        try:
            left = scale.fill_progress(stopped)
            break
        except sqlite3.OperationalError:
            time.sleep(0.1)
    assert left is not None and 256 < left["turns_done"] < n, left
    assert left["fill_s"] > 0

    counted = scale.CountingEmbedder(scale.StubEmbedder())
    held = scale.build_store(stopped, counted, factor=1, episodes=n, fact_every=25)
    assert held["resumed_at_turn"] >= left["turns_done"] and held["episodes"] == n
    assert counted.encodes < full_encodes / 2, (counted.encodes, full_encodes)
    assert _store_state(stopped) == _store_state(whole)
    done = scale.fill_progress(stopped)
    assert done["turns_done"] == n and done["fill_s"] >= left["fill_s"]

    # The controls: a store filled otherwise is refused; one with no
    # progress (what the old fill left) is never taken as this fill's.
    with pytest.raises(ValueError, match="was filled with"):
        scale.build_store(stopped, scale.StubEmbedder(), factor=1, episodes=n, fact_every=5)
    with pytest.raises(ValueError, match="no fill progress"):
        conn = sqlite3.connect(whole)
        conn.execute("DROP TABLE scale_fill_progress")
        conn.commit()
        conn.close()
        scale.build_store(whole, scale.StubEmbedder(), factor=1, episodes=n, fact_every=25)


def test_run_fills_in_its_work_folder_and_clears_it(scale, tmp_path):
    """``measure`` with a work folder fills there, reports the fill time
    counted over every start, and removes the filling store once copied."""
    questions = ({"lang": "en", "text": "Where do I live?"},)
    work = tmp_path / "work"
    report = scale.measure((1,), scale.StubEmbedder(), episodes=3, fact_every=0, questions=questions, work=work)
    assert report["sizes"]["1"]["episodes"] == 3 and report["sizes"]["1"]["fill_s"] > 0
    # The store goes; its lock file (one byte) stays for the next run.
    assert not [p for p in work.glob("1x.filling*") if p.suffix != ".lock"], list(work.iterdir())


def test_a_fill_resumed_by_other_code_is_refused(scale, tmp_path, monkeypatch):
    """A fill stopped at hour 5 and resumed after a pull that changed how a
    turn is written would mix rows of two versions: the store keeps the
    code's fingerprint and a resume by other code is refused (the review of
    2026-12-06, M3). Control: the same code resumes."""
    store = tmp_path / "1x.filling.db"
    scale.build_store(store, scale.StubEmbedder(), factor=1, episodes=6, fact_every=0)
    assert scale.fill_progress(store)["made_with"]["code"] == scale.fill_code_fingerprint()
    scale.build_store(store, scale.StubEmbedder(), factor=1, episodes=6, fact_every=0)  # same code
    monkeypatch.setattr(scale, "fill_code_fingerprint", lambda root=None: "another-version")
    with pytest.raises(ValueError, match="filled by other code"):
        scale.build_store(store, scale.StubEmbedder(), factor=1, episodes=6, fact_every=0)


def test_the_fingerprint_follows_the_code_that_writes_a_turn(scale, tmp_path):
    for name in scale.FILL_CODE:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"x = 1\n")
    before = scale.fill_code_fingerprint(tmp_path)
    assert scale.fill_code_fingerprint(tmp_path) == before
    (tmp_path / scale.FILL_CODE[1]).write_bytes(b"x = 1\r\n")  # line endings alone change nothing
    assert scale.fill_code_fingerprint(tmp_path) == before
    (tmp_path / scale.FILL_CODE[1]).write_bytes(b"x = 2\n")
    assert scale.fill_code_fingerprint(tmp_path) != before


def test_two_runs_never_fill_one_store_at_once(scale, tmp_path):
    """The default --work folder is one: a second run of the same size is
    refused while the first holds the fill, and takes it once it is free."""
    store = tmp_path / "work" / "1x.filling.db"
    with scale._fill_lock(store):
        with pytest.raises(ValueError, match="another run is filling"):
            with scale._fill_lock(store):
                pass
    with scale._fill_lock(store):
        pass


def test_a_store_with_no_progress_names_itself_and_the_way_out(scale, tmp_path):
    store = tmp_path / "1x.filling.db"
    sqlite3.connect(store).close()
    with pytest.raises(ValueError, match=r"no fill progress .*remove it"):
        scale.build_store(store, scale.StubEmbedder(), factor=1, episodes=2, fact_every=0)
