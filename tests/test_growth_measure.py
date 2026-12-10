"""The linear-pattern tests' growth measure is a count, the same on any machine (``tests/_growth.py``).

CI, 2026-11-26: the old ``dd`` pattern took sixteen times as long on four
times the input, yet a timed control read it as linear on a loaded runner;
2026-12-05 (run 47420775058): the old userinfo pattern, timed on its own,
took 2.3 times as long on twice the input, under a bar of 3. A timing input
is never certain (AGENTS.md section 28). The measure now counts the work:
the regex engine's steps, run by a matcher over ``re``'s own parse of the
pattern (``tests/_regex_work.py``), and the Python calls.

Held here: a quadratic pattern reads as growing and a linear one does not,
whatever the clock does (a burst of load, as the timed measure met it, is
the negative control); a count that does not repeat is refused; the
matcher answers as ``re`` does on every regex literal in the product, on
random texts made of each pattern's own characters (a matcher that read
``^`` as the text's start under ``re.MULTILINE`` is the control).

The gates: every growth helper asks ``tests/_growth.py`` and none times on
its own; and no test compares two timings by a ratio (``big > 6 * small``),
except where it declares why no count can measure what it holds.
"""

from __future__ import annotations

import ast
import random
import re
import subprocess
import sys
import threading
import time
import types
from collections.abc import Callable
from pathlib import Path

import pytest

from tests import _regex_work
from tests._growth import counted, growth_sizes, grows_faster_than_linear, stays_linear
from tests._regex_work import UnsupportedPattern, _Engine, _re_spans, work, work_detail

REPO = Path(__file__).resolve().parents[1]

#: The old userinfo pattern (CI, 2026-12-05): quadratic on a run of letters.
_OLD_USERINFO = re.compile(r"[a-z][a-z0-9+.-]*://[^/\s:@'\"]+:[^@\s/'\"]+@", re.IGNORECASE)
#: Linear: it starts only where a run of letters starts.
_LINEAR = re.compile(r"(?<![a-z])[a-z]+@")


def _letters(n: int) -> str:
    return "a" * n


# ── the measure ──────────────────────────────────────────────────────────────

def test_a_quadratic_pattern_reads_as_growing_and_a_linear_one_does_not():
    assert grows_faster_than_linear(_OLD_USERINFO.findall, _letters, 200)
    assert stays_linear(_LINEAR.findall, _letters, 200)
    assert not grows_faster_than_linear(_LINEAR.findall, _letters, 200)


def test_the_count_is_exact():
    """Twice the run, the old pattern's work: a start at each letter, each
    scanning the rest of the run -- four times the steps, give or take its
    edges; the linear pattern's, twice."""
    old_small, old_big = work(_OLD_USERINFO.findall, "a" * 200), work(_OLD_USERINFO.findall, "a" * 400)
    new_small, new_big = work(_LINEAR.findall, "a" * 200), work(_LINEAR.findall, "a" * 400)
    assert 3.9 < old_big / old_small < 4.1, (old_small, old_big)
    assert 1.9 < new_big / new_small < 2.1, (new_small, new_big)


class _BurstyClock:
    """A stand-in for ``time.perf_counter``: each reading a second later,
    ten seconds later inside a burst of load."""

    def __init__(self, burst_at: set[int]) -> None:
        self.now, self.readings, self.burst_at = 0.0, 0, burst_at

    def __call__(self) -> float:
        self.readings += 1
        self.now += 10.0 if self.readings in self.burst_at else 1.0
        return self.now


def _timed_growth(fn: Callable, make: Callable[[int], str], small: int, factor: int = 4) -> bool:
    """The measure as it was until 2026-12-05: the two inputs timed."""
    def timed(text: str) -> float:
        start = time.perf_counter()
        fn(text)
        return time.perf_counter() - start

    return timed(make(factor * small)) > 1.5 * factor * timed(make(small))


@pytest.mark.parametrize("burst_at", [set(), {1, 2}, {3, 4}, {1, 2, 3, 4}])
def test_no_clock_decides_the_count(monkeypatch, burst_at):
    monkeypatch.setattr(time, "perf_counter", _BurstyClock(burst_at))
    assert grows_faster_than_linear(_OLD_USERINFO.findall, _letters, 200)
    assert stays_linear(_LINEAR.findall, _letters, 200)


def test_control_the_timed_measure_read_a_linear_pattern_as_growing_under_a_burst(monkeypatch):
    """What a loaded runner did to the timed control: a burst over the large
    input's reading made a linear pattern grow."""
    monkeypatch.setattr(time, "perf_counter", _BurstyClock({2}))  # the large input's end
    assert _timed_growth(_LINEAR.findall, _letters, 200)


def test_a_count_that_does_not_repeat_is_refused():
    readings = iter([10, 11])

    def drifting(fn, arg, mode="steps"):
        return next(readings)

    with pytest.raises(AssertionError, match="did not repeat"):
        counted(len, "x", measure=drifting)


# ── the matcher answers as re does ───────────────────────────────────────────

def _product_patterns() -> list[re.Pattern]:
    from tests.test_regex_sweep import product_files, regex_literals

    compiled = []
    for literal in regex_literals(product_files()):
        try:
            compiled.append(re.compile(literal.pattern, literal.flags))
        except (re.error, TypeError, ValueError):
            continue
    return compiled


def _disagreements(patterns: list[re.Pattern], texts_each: int = 12) -> list[str]:
    from tests.test_regex_sweep import _characters

    rng = random.Random(2026_12_05)
    found = []
    for compiled in patterns:
        engine = _Engine(compiled)
        chars, _head = _characters(compiled.pattern, compiled.flags)
        alphabet = list(dict.fromkeys([*chars, "\n", " ", "a", "A", "0", "_", "-", "ا"]))
        for _ in range(texts_each):
            text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24)))
            for how in ("all", "search", "match", "fullmatch"):
                mine = engine.spans(text, 0, len(text), how, 0)
                if mine != _re_spans(compiled, text, how, 0, len(text), 0):
                    found.append(f"{compiled.pattern[:60]!r} {how} {text!r}")
                    break
            else:
                continue
            break
    return found


@pytest.fixture(scope="module")
def product_patterns() -> list[re.Pattern]:
    patterns = _product_patterns()
    assert len(patterns) > 500, len(patterns)
    return patterns


def test_the_matcher_answers_as_re_on_every_product_pattern(product_patterns):
    unknown = []
    runnable = []
    for compiled in product_patterns:
        try:
            _Engine(compiled)
            runnable.append(compiled)
        except UnsupportedPattern as exc:
            unknown.append(f"{compiled.pattern[:60]!r}: {exc}")
    assert unknown == []
    assert _disagreements(runnable) == []


def test_control_a_matcher_that_reads_caret_as_the_texts_start_disagrees(monkeypatch, product_patterns):
    """The matcher before 2026-12-05 left ``^`` and ``$`` as the text's ends
    under ``re.MULTILINE`` (``re``'s compiler makes them a line's)."""
    real = _Engine._anchor

    def without_multiline(self, code, flags):
        return real(self, code, flags & ~re.MULTILINE)

    monkeypatch.setattr(_Engine, "_anchor", without_multiline)
    multiline = [p for p in product_patterns if p.flags & re.MULTILINE]
    assert multiline
    assert _disagreements(multiline)


def test_a_call_the_matcher_answers_otherwise_raises(monkeypatch):
    monkeypatch.setattr(_regex_work, "_COUNTED", {})
    monkeypatch.setattr(_regex_work, "_re_spans", lambda *args: [(0, 1)])
    with pytest.raises(AssertionError, match="answers"):
        _regex_work.steps(_LINEAR, "zzz")


# ── the gates ────────────────────────────────────────────────────────────────

_OWN_TIMING = {"perf_counter", "monotonic", "time", "_timed", "timed"}


def _measures_on_their_own(source: str) -> list[str]:
    """Growth helpers in ``source`` that time calls themselves instead of asking ``tests/_growth.py``."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.FunctionDef) or "grows_faster" not in node.name:
            continue
        if node.name.startswith("test_"):  # a test that asks, not a helper that measures
            continue
        called = {
            (c.func.attr if isinstance(c.func, ast.Attribute) else getattr(c.func, "id", ""))
            for c in ast.walk(node) if isinstance(c, ast.Call)
        }
        if called & _OWN_TIMING or "grows_faster_than_linear" not in called:
            found.append(node.name)
    return found


def _test_files() -> list[Path]:
    listed = subprocess.run(["git", "ls-files", "tests"], cwd=REPO, capture_output=True, text=True, check=True)
    return [REPO / p for p in listed.stdout.split() if p.endswith(".py") and not p.endswith("_growth.py")
            and p != "tests/test_growth_measure.py"]


def test_every_growth_helper_asks_the_one_measure():
    found = {}
    for path in _test_files():
        source = path.read_text(encoding="utf-8")
        if "grows_faster" in source:
            names = _measures_on_their_own(source)
            if names:
                found[path.relative_to(REPO).as_posix()] = names
    assert found == {}, found


def test_the_gate_sees_both_regex_files():
    seen = [p.name for p in _test_files() if "def _grows_faster_than_linear" in p.read_text(encoding="utf-8")]
    assert sorted(seen) == ["test_regexes_stay_linear.py", "test_sonar_regexes_linear.py"]


def test_control_a_helper_that_times_on_its_own_is_found():
    old = (
        "def _grows_faster_than_linear(fn, make, small, factor=4):\n"
        "    t1 = min(_timed(fn, make(small)) for _ in range(3))\n"
        "    t2 = min(_timed(fn, make(factor * small)) for _ in range(3))\n"
        "    return t2 > 1.5 * factor * t1\n"
        "def _grows_faster_than_linear_too(fn):\n"
        "    return grows_faster_than_linear(fn, str, 1)\n"
        "def test_the_old_one_grows_faster():\n"
        "    assert _timed(len, 'x') >= 0\n"
    )
    assert _measures_on_their_own(old) == ["_grows_faster_than_linear"]


_CLOCKS = {"perf_counter", "perf_counter_ns", "monotonic", "monotonic_ns", "process_time", "time"}
#: The modules that read a clock, and their clock functions.
_CLOCK_MODULES = {"time": _CLOCKS, "timeit": {"default_timer"}}

#: Tests that compare two timings by a ratio, and why no count measures it.
TIMED_RATIOS_DECLARED = {
    "tests/test_session_list_concurrency.py":
        "ten readers against one: what it holds is that none waits behind a lock, a wait no count measures",
}


def _clock_names(tree: ast.AST) -> tuple[dict[str, str], set[str]]:
    """What the file's imports bind to a clock: names of a clock module
    (``import time as _t``: ``_t`` is ``time``), and names of a clock
    function (``from time import perf_counter as pc``: ``pc``)."""
    modules: dict[str, str] = {}
    functions: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in _CLOCK_MODULES:
                    modules[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in _CLOCK_MODULES:
            for alias in node.names:
                if alias.name in _CLOCK_MODULES[node.module]:
                    functions.add(alias.asname or alias.name)
    return modules, functions


def _reads_the_clock(node: ast.AST, modules: dict[str, str], functions: set[str]) -> bool:
    """A call of a clock, under whatever name the file's imports gave it."""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in modules:
        return func.attr in _CLOCK_MODULES[modules[func.value.id]]
    return isinstance(func, ast.Name) and func.id in functions


def timed_ratios(source: str) -> list[int]:
    """The lines of *source* that compare two timings and scale one of them
    (``big > 6 * small``, ``took(4 * x) < max(0.5, once * 3)``): a timing is
    a clock reading, a value made from one, or a call of a function of the
    file that reads the clock."""
    tree = ast.parse(source)
    modules, functions = _clock_names(tree)

    def clock(node: ast.AST) -> bool:
        return _reads_the_clock(node, modules, functions)

    timing_helpers = {fn.name for fn in ast.walk(tree) if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
                      and any(clock(n) for n in ast.walk(fn))} | {"timed", "_timed", "elapsed"}
    found = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        timed: set[str] = set()

        def is_timed(expr: ast.AST, timed=timed) -> bool:
            for n in ast.walk(expr):
                if clock(n) or (isinstance(n, ast.Name) and n.id in timed):
                    return True
                if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", None)) in timing_helpers:
                    return True
            return False

        for node in ast.walk(fn):
            if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)) and node.value is not None \
                    and is_timed(node.value):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                timed |= {n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)}
        for node in ast.walk(fn):
            if not isinstance(node, ast.Compare):
                continue
            sides = [node.left, *node.comparators]
            scaled = any(isinstance(b, ast.BinOp) and isinstance(b.op, (ast.Mult, ast.Div)) and is_timed(b)
                         for side in sides for b in ast.walk(side))
            if scaled and sum(1 for side in sides if is_timed(side)) >= 2:
                found.append(node.lineno)
    return sorted(set(found))


def test_no_test_compares_two_timings_by_a_ratio():
    found = {}
    for path in _test_files():
        rel = path.relative_to(REPO).as_posix()
        source = path.read_text(encoding="utf-8")
        if "import time" not in source and "from time import" not in source and "timeit" not in source:
            continue  # nothing here reads a clock
        lines = timed_ratios(source)
        if lines and rel not in TIMED_RATIOS_DECLARED:
            found[rel] = lines
    assert found == {}, (
        "A test compares two timings by a ratio: a loaded runner decides it. Count the work "
        f"(tests/_growth.py), or declare why no count can measure it: {found}")


def test_every_declared_timed_ratio_is_still_there():
    for rel in TIMED_RATIOS_DECLARED:
        assert timed_ratios((REPO / rel).read_text(encoding="utf-8")), rel


def test_control_each_timed_ratio_shape_is_found():
    planted = (
        "import time\n"
        "def _timed(fn, x):\n"
        "    start = time.perf_counter()\n"
        "    fn(x)\n"
        "    return time.perf_counter() - start\n"
        "def test_old():\n"
        "    short = _timed(len, 'a')\n"
        "    long = _timed(len, 'aa')\n"
        "    assert long > short * 3\n"
        "    assert _timed(len, 'b') > 6 * _timed(len, 'c')\n"
        "    started = time.perf_counter()\n"
        "    once = time.perf_counter() - started\n"
        "    assert time.perf_counter() - started < max(1.0, once * 12)\n"
        "def helper(fn):\n"
        "    t1, t2 = _timed(fn, 'a'), _timed(fn, 'aa')\n"
        "    return t2 > 1.5 * 4 * t1\n"
        "def test_a_deadline_is_no_ratio():\n"
        "    deadline = time.monotonic() + 5\n"
        "    assert time.monotonic() < deadline\n"
        "    assert _timed(len, 'a') < 1.0\n"
    )
    assert timed_ratios(planted) == [9, 10, 13, 16]


@pytest.mark.parametrize(("imports", "call"), [
    ("from time import perf_counter as pc", "pc()"),
    ("from time import monotonic", "monotonic()"),
    ("import time as _t", "_t.perf_counter()"),
    ("from timeit import default_timer", "default_timer()"),
    ("import timeit", "timeit.default_timer()"),
])
def test_a_clock_under_another_name_is_found(imports, call):
    planted = (
        f"{imports}\n"
        "def test_old(fn):\n"
        f"    start = {call}\n"
        "    fn('a')\n"
        f"    short = {call} - start\n"
        f"    start = {call}\n"
        "    fn('aa')\n"
        f"    long = {call} - start\n"
        "    assert long > short * 3\n"
    )
    assert timed_ratios(planted) == [9]


def test_control_a_name_that_is_no_clock_is_not_found():
    """``perf_counter`` defined here, ``time`` a local object: no clock is read."""
    planted = (
        "def perf_counter():\n"
        "    return 1.0\n"
        "def test_counts(time):\n"
        "    short = perf_counter()\n"
        "    long = time.perf_counter()\n"
        "    assert long > short * 3\n"
    )
    assert timed_ratios(planted) == []


# ── what a count cannot see, it does not vouch for (the review of 21948ad01) ──

class _HeldInAClass:
    OLD = _OLD_USERINFO


_HELD_IN_PAIRS = ((_OLD_USERINFO, "x"),)


def _slices(text: str) -> None:
    for i in range(len(text)):
        text[i:]  # noqa: B018 -- the copy is the work


def _finds(text: str) -> None:
    for i in range(len(text)):
        text.find("@", i)


def _class_attribute(text: str) -> list:
    return _HeldInAClass.OLD.findall(text)


def _tuple_of_tuples(text: str) -> list:
    return [pattern.sub(repl, text) for pattern, repl in _HELD_IN_PAIRS]


def _default_argument(text: str, _pattern=_OLD_USERINFO) -> list:
    return _pattern.findall(text)


@pytest.mark.parametrize("quadratic", [_slices, _finds], ids=["a slicing loop", "a str.find loop"])
def test_a_quadratic_loop_the_count_cannot_see_is_refused(quadratic):
    """Counted as nothing at both sizes, they read as linear; now refused."""
    with pytest.raises(AssertionError, match="reached no pattern"):
        stays_linear(quadratic, _letters, 200)
    with pytest.raises(AssertionError, match="did not grow"):
        stays_linear(quadratic, _letters, 200, patterns=False)


@pytest.mark.parametrize("quadratic", [_class_attribute, _tuple_of_tuples, _default_argument],
                         ids=["a class attribute", "a tuple of tuples", "a default argument"])
def test_a_quadratic_pattern_held_out_of_the_way_is_counted(quadratic):
    assert not stays_linear(quadratic, _letters, 200)
    assert grows_faster_than_linear(quadratic, _letters, 200)


def test_a_pattern_held_outside_kazma_is_refused(monkeypatch):
    elsewhere = types.ModuleType("elsewhere_patterns")
    elsewhere.OLD = _OLD_USERINFO
    monkeypatch.setitem(sys.modules, "elsewhere_patterns", elsewhere)

    def held_elsewhere(text: str) -> list:
        return sys.modules["elsewhere_patterns"].OLD.findall(text)

    with pytest.raises(AssertionError, match="reached no pattern"):
        stays_linear(held_elsewhere, _letters, 200)


def test_a_bound_raises_the_size_a_growth_is_read_at():
    """``(?:a{1,60})`` below twice its bound read as growing; the size is lifted past it."""
    bounded = re.compile(r"a{1,60}@")
    small, factor = growth_sizes(bounded.findall, _letters, 200)
    assert len(_letters(small)) >= 120 and factor == 2, (small, factor)
    assert not grows_faster_than_linear(bounded.findall, _letters, 200)


def test_control_below_its_bound_a_linear_pattern_reads_as_growing(monkeypatch):
    bounded = re.compile(r"a{1,60}@")
    monkeypatch.setattr("tests._growth.GROWTH_BOUND_CHARS", 0)
    assert grows_faster_than_linear(bounded.findall, _letters, 200)


# ── re's functions while a count runs ────────────────────────────────────────

def _positional(text: str) -> tuple:
    return (re.sub("a", "b", text, 1, re.IGNORECASE), re.subn("a", "b", text, 2, re.IGNORECASE),
            re.split("a", text, 1, re.IGNORECASE), re.search("A", text, re.IGNORECASE),
            re.findall("A", text, re.IGNORECASE))


def test_re_functions_take_their_arguments_by_position_while_counted():
    text = "aaaa"
    assert work(_positional, text) > 0
    assert repr(_positional(text)) == repr((re.sub("a", "b", text, 1, re.IGNORECASE),
                                            re.subn("a", "b", text, 2, re.IGNORECASE),
                                            re.split("a", text, 1, re.IGNORECASE),
                                            re.search("A", text, re.IGNORECASE),
                                            re.findall("A", text, re.IGNORECASE)))


def test_another_thread_gets_re_itself_and_is_not_counted():
    seen: dict[str, object] = {}
    started, release = threading.Event(), threading.Event()

    def other_thread() -> None:
        started.set()
        release.wait(5)
        seen["compiled"] = re.compile("a+")
        seen["held"] = _OLD_USERINFO.findall("a" * 400)  # held in this module: counted on the owner only

    def measured(text: str) -> list:
        worker = threading.Thread(target=other_thread)
        worker.start()
        started.wait(5)
        release.set()
        worker.join(5)
        return _OLD_USERINFO.findall(text)

    alone = work_detail(lambda text: _OLD_USERINFO.findall(text), "a" * 20)
    with_thread = work_detail(measured, "a" * 20)
    assert isinstance(seen["compiled"], re.Pattern)
    assert seen["held"] == []
    # The engine's steps are the measured thread's alone: the other thread's
    # run of 400 letters (about 240,000 steps) is not in them.
    assert (with_thread.regex, with_thread.patterns) == (alone.regex, alone.patterns), (alone, with_thread)
