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
does not.

What a count cannot see, it must not vouch for. A slice, a builtin method's
own scan (``str.find``) and a pattern held where the count does not reach
cost nothing in it: a quadratic slicing loop counted 1 at both sizes (the
review of 21948ad01). So every claim here refuses a count that reached no
pattern, and :func:`stays_linear` one that did not grow with its input,
unless the caller says so (``patterns=False``, ``flat=True``) -- and then a
coarse ceiling on the large input's time holds what the count cannot.

A "grows faster" claim reads a small input (the count is exact): at most
:data:`GROWTH_SMALL` units and :data:`GROWTH_CHARS` characters at the large
size, but past twice the largest bound of a repeat the function's patterns
hold, up to :data:`GROWTH_BOUND_CHARS` (below a bound ``{1,60}?`` reads as
growing), with twice the input in place of four times when that size is
long.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tests._regex_work import Work, work_detail

#: The most units a "grows faster" claim reads at its small size, and the
#: most characters at its large one: a cubic pattern (step 4's ``no then``)
#: costs 15 million of the matcher's steps at 200 characters.
GROWTH_SMALL = 200
GROWTH_CHARS = 200
#: The most characters a bound lifts the small size to. Past 1.17 times a
#: bound, a linear pattern's work on twice the input stays under the bar of 3
#: (2.74 at 600 and 1,200 characters for ``{0,512}``); twice the bound cost
#: the old bare-assignment control 25 s at 1,024 and 2,048 characters.
GROWTH_BOUND_CHARS = 600

Measure = Callable[..., Any]


def _detail(measure: Measure, fn: Callable[[Any], Any], arg: Any, mode: str) -> Work:
    got = measure(fn, arg, mode=mode)
    return got if isinstance(got, Work) else Work(int(got), mode, patterns=-1)


def counted_work(fn: Callable[[Any], Any], arg: Any, *, measure: Measure = work_detail,
                 mode: str = "steps") -> Work:
    """``fn(arg)``'s work, counted twice and the same both times, after a
    first call: what a first call imports (and the regexes a module runs as
    it loads) is not *arg*'s work."""
    fn(arg)
    first = _detail(measure, fn, arg, mode)
    second = _detail(measure, fn, arg, mode)
    assert first.total == second.total, \
        f"the count did not repeat ({first.total}, then {second.total}): not a measure"
    return first


def counted(fn: Callable[[Any], Any], arg: Any, *, measure: Measure = work_detail, mode: str = "steps") -> int:
    """:func:`counted_work`'s total."""
    return counted_work(fn, arg, measure=measure, mode=mode).total


def _reached(fn: Callable[[Any], Any], *works: Work, patterns: bool) -> None:
    if patterns and any(w.patterns == 0 for w in works):
        raise AssertionError(
            f"{fn!r} reached no pattern the count can see: its work is a slice, a builtin's scan or a "
            "pattern held out of reach, which the count reads as nothing. Pass patterns=False and hold "
            "it with a ceiling on the large input's time.")


def _pair(fn, make, small: int, factor: int, measure: Measure, mode: str) -> tuple[Work, Work]:
    small_input, large_input = make(small), make(factor * small)
    fn(small_input)  # warm: caches and imports are not the input's work
    fn(large_input)
    return (counted_work(fn, small_input, measure=measure, mode=mode),
            counted_work(fn, large_input, measure=measure, mode=mode))


def _size(value: Any) -> int:
    try:
        return len(value)
    except TypeError:
        return 0


def _past_the_bound(make: Callable[[int], Any], small: int, need: int) -> int:
    """The fewest units above *small* (whose input is under *need*
    characters) whose input is *need* characters or more."""
    low, high = small, small
    while _size(make(high)) < need:
        low, high = high, high * 2
    while low < high:
        middle = (low + high) // 2
        if _size(make(middle)) >= need:
            high = middle
        else:
            low = middle + 1
    return low


def growth_sizes(fn: Callable[[Any], Any], make: Callable[[int], Any], small: int, factor: int = 4,
                 *, measure: Measure = work_detail, mode: str = "steps") -> tuple[int, int]:
    """(units, factor) a "grows faster" claim reads: :data:`GROWTH_SMALL`
    units and :data:`GROWTH_CHARS` characters at most, past twice the largest
    bound of the patterns *fn* runs, at twice the input when four times is
    over :data:`GROWTH_CHARS`."""
    small = min(small, GROWTH_SMALL)
    fn(make(small))
    probe = _detail(measure, fn, make(small), "read")  # the bounds only: no matcher run
    need = min(2 * max(probe.bound, 0), GROWTH_BOUND_CHARS)
    while small > 1 and _size(make(factor * small)) > GROWTH_CHARS:
        small //= 2
    if _size(make(small)) < need:  # a bound raises the size, never lowers it
        small = _past_the_bound(make, small, need)
        if _size(make(factor * small)) > GROWTH_CHARS:
            factor = 2
    return small, factor


def grows_faster_than_linear(fn: Callable[[Any], Any], make: Callable[[int], Any], small: int,
                             factor: int = 4, *, measure: Measure = work_detail, mode: str = "steps",
                             patterns: bool = True) -> bool:
    """True when ``factor`` times the input costs more than 1.5 x ``factor``
    times the work, read at :func:`growth_sizes`."""
    small, factor = growth_sizes(fn, make, small, factor, measure=measure, mode=mode)
    low, high = _pair(fn, make, small, factor, measure, mode)
    _reached(fn, low, high, patterns=patterns)
    return high.total > 1.5 * factor * low.total


def stays_linear(fn: Callable[[Any], Any], make: Callable[[int], Any], small: int, factor: int = 4,
                 *, measure: Measure = work_detail, mode: str = "steps", patterns: bool = True,
                 flat: bool = False) -> bool:
    """True when ``factor`` times the input costs at most 1.5 x ``factor`` times the work.

    Read at *small* as given: a bounded repeat (``{1,200}``) costs its bound
    at each start below it, so the input must be past the bounds it holds.
    Refuses a count that reached no pattern (``patterns=False`` allows it)
    or did not grow at all (``flat=True`` allows it): either way the count
    saw none of the input's work, and "linear" would be a guess."""
    low, high = _pair(fn, make, small, factor, measure, mode)
    _reached(fn, low, high, patterns=patterns)
    if not flat and high.total <= low.total:
        raise AssertionError(
            f"{fn!r}'s count did not grow with its input ({low.total}, then {high.total}): it saw none of "
            "the input's work. Pass flat=True if the work is bounded, and hold it with a ceiling.")
    return high.total <= 1.5 * factor * low.total


def costs_no_more(fn: Callable[[Any], Any], text: Any, larger: Any, *, slack: float = 1.0,
                  measure: Measure = work_detail, mode: str = "steps",
                  patterns: bool = True) -> tuple[bool, int, int]:
    """Whether ``fn(larger)`` costs at most *slack* times ``fn(text)``: a
    bound holds (a scan capped at its first characters reads no more of a
    longer text). Refuses a count that reached no pattern (``patterns=False``
    allows it). Returns (holds, work on *text*, work on *larger*)."""
    fn(text)
    fn(larger)
    low = counted_work(fn, text, measure=measure, mode=mode)
    high = counted_work(fn, larger, measure=measure, mode=mode)
    _reached(fn, low, high, patterns=patterns)
    return high.total <= slack * low.total, low.total, high.total
