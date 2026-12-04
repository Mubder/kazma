"""How a function's work grows with its input: the one measure the linear-pattern tests share.

The regex tests claim "this old pattern grows faster than its input" (their
negative controls) and "this new one does not". The claim was timed: the
fastest of three turns, the majority of three comparisons. A shared CI
runner's load still decided it (2026-11-26: the old ``dd`` pattern read as
linear; 2026-12-05, run 47420775058: the old userinfo pattern, timed on its
own, took 2.3 times as long on twice the input). AGENTS.md section 28: a
timing input is never certain.

So the work is counted, never timed (``tests/_regex_work.py``): the regex
engine's steps for every pattern call the function makes, run by a matcher
checked against ``re``'s answers, plus the Python calls it makes. The count
repeats exactly; :func:`counted` measures twice and refuses a count that
does not. Counts are exact, so a small input shows a pattern's growth: a
"grows faster" claim reads at most :data:`GROWTH_SMALL` units (a quadratic
pattern at four thousand characters cost seconds through the matcher).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tests._regex_work import work

#: The most units a "grows faster" claim reads at its small size, and the
#: most characters at its large one: a cubic pattern (step 4's ``no then``)
#: costs 15 million of the matcher's steps at 200 characters.
GROWTH_SMALL = 200
GROWTH_CHARS = 200

Measure = Callable[..., int]


def counted(fn: Callable[[Any], Any], arg: Any, *, measure: Measure = work, mode: str = "steps") -> int:
    """``fn(arg)``'s work, counted twice and the same both times, after a
    first call: what a first call imports (and the regexes a module runs as
    it loads) is not *arg*'s work."""
    fn(arg)
    first = measure(fn, arg, mode=mode)
    second = measure(fn, arg, mode=mode)
    assert first == second, f"the count did not repeat ({first}, then {second}): not a measure"
    return first


def _ratio_above(fn, make, small: int, factor: int, measure: Measure, mode: str) -> tuple[bool, int, int]:
    small_input, large_input = make(small), make(factor * small)
    fn(small_input)  # warm: caches and imports are not the input's work
    fn(large_input)
    low = counted(fn, small_input, measure=measure, mode=mode)
    high = counted(fn, large_input, measure=measure, mode=mode)
    return high > 1.5 * factor * low, low, high


def grows_faster_than_linear(fn: Callable[[Any], Any], make: Callable[[int], Any], small: int,
                             factor: int = 4, *, measure: Measure = work, mode: str = "steps") -> bool:
    """True when ``factor`` times the input costs more than 1.5 x ``factor`` times the work.

    *small* is read at most :data:`GROWTH_SMALL` units, and smaller still
    while the large input is over :data:`GROWTH_CHARS` characters."""
    small = min(small, GROWTH_SMALL)
    while small > 1 and _size(make(factor * small)) > GROWTH_CHARS:
        small //= 2
    return _ratio_above(fn, make, small, factor, measure, mode)[0]


def _size(value: Any) -> int:
    try:
        return len(value)
    except TypeError:
        return 0


def stays_linear(fn: Callable[[Any], Any], make: Callable[[int], Any], small: int, factor: int = 4,
                 *, measure: Measure = work, mode: str = "steps") -> bool:
    """True when ``factor`` times the input costs at most 1.5 x ``factor`` times the work.

    Read at *small* as given: a bounded repeat (``{1,200}``) costs its bound
    at each start below it, so the input must be past the bounds it holds."""
    return not _ratio_above(fn, make, small, factor, measure, mode)[0]


def costs_no_more(fn: Callable[[Any], Any], text: Any, larger: Any, *, slack: float = 1.0,
                  measure: Measure = work, mode: str = "steps") -> tuple[bool, int, int]:
    """Whether ``fn(larger)`` costs at most *slack* times ``fn(text)``: a
    bound holds (a scan capped at its first characters reads no more of a
    longer text). Returns (holds, work on *text*, work on *larger*)."""
    fn(text)
    fn(larger)
    low = counted(fn, text, measure=measure, mode=mode)
    high = counted(fn, larger, measure=measure, mode=mode)
    return high <= slack * low, low, high
