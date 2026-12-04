"""The regex engine's work, counted: the measure the linear-pattern controls share.

Python's ``re`` reports no work, so a control that said "this old pattern
grows faster than its input" timed it, and a shared CI runner's load read a
quadratic pattern as linear (CI, 2026-12-05, run 47420775058: twice the input
took 2.3 times as long, under a bar of 3; AGENTS.md section 28: a timing
input is never certain).

Here a pattern is run by a backtracking matcher written over Python's own
parse of it (``re._parser``), the way ``re``'s engine runs it: each
character test, each anchor, each branch tried, each place a repeat backs
off to is one step. Steps repeat exactly from run to run, on any machine. The
matcher's answer is compared with ``re``'s on every call (the same spans), so
it cannot drift from the real engine unseen; a construct it does not know
raises rather than guess.

:func:`work` counts a callable: every regex call it makes through a
pattern held in a module, a closure or ``re``'s own functions is counted by
the matcher, and the Python calls it makes are counted too.
"""

from __future__ import annotations

import cProfile
import re
import sys
import types
from collections.abc import Callable
from contextlib import contextmanager
from re import _constants as C
from re import _parser as P
from typing import Any

#: Patterns are reached through these modules' globals.
_MODULE_PREFIXES = ("kazma_", "tests")


class UnsupportedPattern(Exception):
    """A construct the counting matcher does not run."""


def _word(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


_CATEGORIES: dict[Any, Callable[[str], bool]] = {
    C.CATEGORY_DIGIT: str.isdecimal,
    C.CATEGORY_NOT_DIGIT: lambda c: not c.isdecimal(),
    C.CATEGORY_SPACE: str.isspace,
    C.CATEGORY_NOT_SPACE: lambda c: not c.isspace(),
    C.CATEGORY_WORD: _word,
    C.CATEGORY_NOT_WORD: lambda c: not _word(c),
}


def _ascii_word(ch: str) -> bool:
    return ch.isascii() and (ch.isalnum() or ch == "_")


#: The classes under ``re.ASCII``.
_ASCII_CATEGORIES: dict[Any, Callable[[str], bool]] = {
    C.CATEGORY_DIGIT: lambda c: "0" <= c <= "9",
    C.CATEGORY_NOT_DIGIT: lambda c: not "0" <= c <= "9",
    C.CATEGORY_SPACE: lambda c: c in " \t\n\r\f\v",
    C.CATEGORY_NOT_SPACE: lambda c: c not in " \t\n\r\f\v",
    C.CATEGORY_WORD: _ascii_word,
    C.CATEGORY_NOT_WORD: lambda c: not _ascii_word(c),
}


def _folded(test: Callable[[str], bool], ignore: bool) -> Callable[[str], bool]:
    if not ignore:
        return test
    return lambda c: test(c) or test(c.lower()) or test(c.upper())


class _Engine:
    """One compiled pattern: a matcher per node, steps counted on ``self``."""

    def __init__(self, pattern: re.Pattern) -> None:
        if not isinstance(pattern.pattern, str):
            raise UnsupportedPattern("bytes pattern")
        parsed = P.parse(pattern.pattern, pattern.flags)
        self.flags = parsed.state.flags
        self.min_width = parsed.getwidth()[0]
        self.steps = 0
        self.marks: dict[int, tuple[int, int]] = {}
        self.text = ""
        self.end = 0
        self.top = self._seq(parsed.data, self.flags)

    # -- building ---------------------------------------------------------

    def _char_test(self, op, av, flags) -> Callable[[str], bool] | None:
        ignore = bool(flags & re.IGNORECASE)
        if op is C.LITERAL:
            lit = chr(av)
            return _folded(lambda c: c == lit, ignore)
        if op is C.NOT_LITERAL:
            lit = chr(av)
            same = _folded(lambda c: c == lit, ignore)
            return lambda c: not same(c)
        if op is C.ANY:
            return (lambda c: True) if flags & re.DOTALL else (lambda c: c != "\n")
        if op is C.IN:
            tests: list[Callable[[str], bool]] = []
            negate = False
            for iop, iav in av:
                if iop is C.NEGATE:
                    negate = True
                elif iop is C.LITERAL:
                    tests.append(lambda c, lit=chr(iav): c == lit)
                elif iop is C.RANGE:
                    tests.append(lambda c, lo=iav[0], hi=iav[1]: lo <= ord(c) <= hi)
                elif iop is C.CATEGORY:
                    tests.append((_ASCII_CATEGORIES if flags & re.ASCII else _CATEGORIES)[iav])
                else:
                    raise UnsupportedPattern(f"class item {iop}")
            hit = _folded(lambda c: any(t(c) for t in tests), ignore)
            return (lambda c: not hit(c)) if negate else hit
        return None

    def _seq(self, items, flags) -> Callable[[int, Callable[[int], int | None]], int | None]:
        matchers = [self._node(op, av, flags) for op, av in items]
        count = len(matchers)

        def run(i: int, k: Callable[[int], int | None]) -> int | None:
            def step(idx: int, j: int) -> int | None:
                if idx == count:
                    return k(j)
                return matchers[idx](j, lambda e: step(idx + 1, e))
            return step(0, i)
        return run

    def _node(self, op, av, flags):
        test = self._char_test(op, av, flags)
        if test is not None:
            def char(i, k):
                self.steps += 1
                if i < self.end and test(self.text[i]):
                    return k(i + 1)
                return None
            return char
        if op is C.SUBPATTERN:
            group, add, remove, sub = av
            inner = self._seq(sub.data, (flags | add) & ~remove)
            if group is None:
                return inner

            def captured(i, k):
                def close(e):
                    before = self.marks.get(group)
                    self.marks[group] = (i, e)
                    found = k(e)
                    if found is None:
                        if before is None:
                            self.marks.pop(group, None)
                        else:
                            self.marks[group] = before
                    return found
                return inner(i, close)
            return captured
        if op is C.GROUPREF:
            ignore = bool(flags & re.IGNORECASE)

            def backref(i, k):
                self.steps += 1
                span = self.marks.get(av)
                if span is None:
                    return None
                held = self.text[span[0]:span[1]]
                here = self.text[i:i + len(held)]
                self.steps += len(held)
                if i + len(held) > self.end or (here.lower() != held.lower() if ignore else here != held):
                    return None
                return k(i + len(held))
            return backref
        if op is C.GROUPREF_EXISTS:
            group, yes, no = av
            when_set = self._seq(yes.data, flags)
            when_not = self._seq(no.data, flags) if no is not None else (lambda i, k: k(i))

            def conditional(i, k):
                self.steps += 1
                return (when_set if group in self.marks else when_not)(i, k)
            return conditional
        if op is C.BRANCH:
            alternatives = [self._seq(alt.data, flags) for alt in av[1]]

            def branch(i, k):
                for alt in alternatives:
                    self.steps += 1
                    found = alt(i, k)
                    if found is not None:
                        return found
                return None
            return branch
        if op in (C.MAX_REPEAT, C.MIN_REPEAT, C.POSSESSIVE_REPEAT):
            return self._repeat(op, av, flags)
        if op is C.ATOMIC_GROUP:
            inner = self._seq(av.data, flags)

            def atomic(i, k):
                j = inner(i, lambda e: e)
                return None if j is None else k(j)
            return atomic
        if op in (C.ASSERT, C.ASSERT_NOT):
            direction, sub = av
            inner = self._seq(sub.data, flags)
            want = op is C.ASSERT
            if direction == 1:
                def ahead(i, k):
                    self.steps += 1
                    ok = inner(i, lambda e: e) is not None
                    return k(i) if ok is want else None
                return ahead
            width = sub.getwidth()[0]

            def behind(i, k):
                self.steps += 1
                start = i - width
                ok = start >= 0 and inner(start, lambda e: e if e == i else None) is not None
                return k(i) if ok is want else None
            return behind
        if op is C.AT:
            at = self._anchor(av, flags)

            def anchor(i, k):
                self.steps += 1
                return k(i) if at(i) else None
            return anchor
        raise UnsupportedPattern(str(op))

    def _anchor(self, code, flags) -> Callable[[int], bool]:
        """``re``'s compiler reads ``^`` and ``$`` as a line's under
        ``re.MULTILINE``, and ``\b`` by ``re.ASCII``'s word characters."""
        word = _ascii_word if flags & re.ASCII else _word
        if flags & re.MULTILINE:
            code = {C.AT_BEGINNING: C.AT_BEGINNING_LINE, C.AT_END: C.AT_END_LINE}.get(code, code)

        def text():
            return self.text

        if code in (C.AT_BEGINNING, C.AT_BEGINNING_STRING):
            return lambda i: i == 0
        if code is C.AT_BEGINNING_LINE:
            return lambda i: i == 0 or text()[i - 1] == "\n"
        if code is C.AT_END:
            return lambda i: i == self.end or (i == self.end - 1 and text()[i] == "\n")
        if code is C.AT_END_LINE:
            return lambda i: i == self.end or text()[i] == "\n"
        if code is C.AT_END_STRING:
            return lambda i: i == self.end

        def boundary(i: int) -> bool:
            before = i > 0 and word(text()[i - 1])
            after = i < self.end and word(text()[i])
            return before != after

        if code in (C.AT_BOUNDARY, C.AT_UNI_BOUNDARY):
            return boundary
        if code in (C.AT_NON_BOUNDARY, C.AT_UNI_NON_BOUNDARY):
            return lambda i: self.end > 0 and not boundary(i)
        raise UnsupportedPattern(str(code))

    def _repeat(self, op, av, flags):
        low, high, sub = av
        high = sys.maxsize if high is C.MAXREPEAT else high
        single = self._char_test(*sub.data[0], flags) if len(sub.data) == 1 else None
        if single is not None and op is C.MIN_REPEAT:
            def lazy_run_of_chars(i, k):
                n = 0
                while n < low:
                    self.steps += 1
                    if i + n >= self.end or not single(self.text[i + n]):
                        return None
                    n += 1
                while True:
                    self.steps += 1
                    found = k(i + n)
                    if found is not None:
                        return found
                    if n >= high or i + n >= self.end or not single(self.text[i + n]):
                        return None
                    n += 1
            return lazy_run_of_chars
        if single is not None:
            def run_of_chars(i, k):
                n = 0
                while n < high and i + n < self.end:
                    self.steps += 1
                    if not single(self.text[i + n]):
                        break
                    n += 1
                else:
                    self.steps += 1
                if n < low:
                    return None
                if op is C.POSSESSIVE_REPEAT:
                    return k(i + n)
                for taken in range(n, low - 1, -1):
                    self.steps += 1
                    found = k(i + taken)
                    if found is not None:
                        return found
                return None
            return run_of_chars
        item = self._seq(sub.data, flags)

        if op is C.POSSESSIVE_REPEAT:
            def possessive(i, k):
                count, j = 0, i
                while count < high:
                    self.steps += 1
                    nxt = item(j, lambda e: e)
                    if nxt is None or nxt == j:
                        break
                    j, count = nxt, count + 1
                return k(j) if count >= low else None
            return possessive

        greedy = op is C.MAX_REPEAT

        def rep(i, count, k):
            self.steps += 1
            if greedy:
                if count < high:
                    found = item(i, lambda e: None if e == i else rep(e, count + 1, k))
                    if found is not None:
                        return found
                return k(i) if count >= low else None
            if count >= low:
                found = k(i)
                if found is not None:
                    return found
            if count < high:
                return item(i, lambda e: None if e == i else rep(e, count + 1, k))
            return None

        return lambda i, k: rep(i, 0, k)

    # -- running ----------------------------------------------------------

    def spans(self, text: str, pos: int, endpos: int, how: str, limit: int) -> list[tuple[int, int]]:
        """The spans ``re`` would answer, counting steps on ``self.steps``.

        *how*: ``match`` and ``fullmatch`` anchored at *pos*, ``search`` the
        first anywhere, ``all`` every non-overlapping one (``findall``,
        ``finditer``, ``sub``, ``split``) up to *limit* (0: no limit)."""
        self.text, self.end = text, max(0, min(endpos, len(text)))
        pos = max(0, min(pos, self.end))
        if how in ("match", "fullmatch"):
            want_end = self.end if how == "fullmatch" else None
            self.marks = {}
            got = self.top(pos, lambda e: e if want_end is None or e == want_end else None)
            return [] if got is None else [(pos, got)]
        found: list[tuple[int, int]] = []
        start, must_advance = pos, False
        while start <= self.end:
            if self.end - start < self.min_width:
                break
            self.steps += 1
            begin = start
            blocked = must_advance
            self.marks = {}
            got = self.top(begin, lambda e, b=begin, blk=blocked: None if blk and e == b else e)
            if got is None:
                start, must_advance = start + 1, False
                continue
            found.append((begin, got))
            if how == "search" or (limit and len(found) >= limit):
                break
            start, must_advance = got, got == begin
        return found


_ENGINES: dict[tuple[str, int], _Engine] = {}


def _engine(pattern: re.Pattern) -> _Engine:
    key = (pattern.pattern, pattern.flags)
    engine = _ENGINES.get(key)
    if engine is None:
        engine = _ENGINES[key] = _Engine(pattern)
    return engine


#: Counts already made, by call: a count repeats exactly, so the second
#: reading of a measure (``tests/_growth.counted``) need not run the matcher.
_COUNTED: dict[tuple, int] = {}


def steps(pattern: re.Pattern, text: str, how: str = "all", *, pos: int = 0,
          endpos: int = sys.maxsize, limit: int = 0) -> int:
    """The engine's work for one call, after checking the matcher answers as ``re`` does."""
    key = (pattern.pattern, pattern.flags, text, how, pos, endpos, limit)
    if key not in _COUNTED:
        if len(_COUNTED) > 256:
            _COUNTED.clear()
        _COUNTED[key] = _steps(pattern, text, how, pos, endpos, limit)
    return _COUNTED[key]


def _steps(pattern: re.Pattern, text: str, how: str, pos: int, endpos: int, limit: int) -> int:
    engine = _engine(pattern)
    before = engine.steps
    old_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old_limit, 1_000_000))
    try:
        mine = engine.spans(text, pos, endpos, how, limit)
    finally:
        sys.setrecursionlimit(old_limit)
    theirs = _re_spans(pattern, text, how, pos, endpos, limit)
    if mine != theirs:
        raise AssertionError(f"the counting matcher answers {mine[:3]} where re answers {theirs[:3]} "
                             f"for {pattern.pattern!r} ({how})")
    return engine.steps - before


def _re_spans(pattern, text, how, pos, endpos, limit):
    if how in ("match", "fullmatch", "search"):
        m = getattr(pattern, how)(text, pos, endpos)
        return [] if m is None else [m.span()]
    spans = []
    for m in pattern.finditer(text, pos, endpos):
        spans.append(m.span())
        if limit and len(spans) >= limit:
            break
    return spans


# -- counting a callable -------------------------------------------------------


class _Tally:
    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.regex = 0
        self.calls = 0
        self.chars = 0
        self.patterns = 0
        #: Python's own profiler, in C: a profile function written in Python
        #: cost seconds on a scan that makes a million calls.
        self.profiler = cProfile.Profile(builtins=False)


_TALLY: list[_Tally] = []


def _count(pattern: re.Pattern, text: Any, how: str, pos: int = 0, endpos: int = sys.maxsize,
           limit: int = 0) -> None:
    if not _TALLY or not isinstance(text, str):
        return
    tally = _TALLY[-1]
    profiled = tally.mode != "read"
    if profiled:
        tally.profiler.disable()  # the matcher's own calls are not the function's
    try:
        tally.patterns += 1
        tally.chars += max(0, min(endpos, len(text)) - pos)
        if tally.mode == "steps":
            tally.regex += steps(pattern, text, how, pos=pos, endpos=endpos, limit=limit)
    finally:
        if profiled:
            tally.profiler.enable()


class CountingPattern:
    """A compiled pattern whose calls are counted, answering as the real one."""

    def __init__(self, real: re.Pattern) -> None:
        self._real = real

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    def __eq__(self, other: object) -> bool:
        return self._real == (other._real if isinstance(other, CountingPattern) else other)

    def __hash__(self) -> int:
        return hash(self._real)

    def search(self, string, pos=0, endpos=sys.maxsize):
        _count(self._real, string, "search", pos, endpos)
        return self._real.search(string, pos, endpos)

    def match(self, string, pos=0, endpos=sys.maxsize):
        _count(self._real, string, "match", pos, endpos)
        return self._real.match(string, pos, endpos)

    def fullmatch(self, string, pos=0, endpos=sys.maxsize):
        _count(self._real, string, "fullmatch", pos, endpos)
        return self._real.fullmatch(string, pos, endpos)

    def findall(self, string, pos=0, endpos=sys.maxsize):
        _count(self._real, string, "all", pos, endpos)
        return self._real.findall(string, pos, endpos)

    def finditer(self, string, pos=0, endpos=sys.maxsize):
        _count(self._real, string, "all", pos, endpos)
        return self._real.finditer(string, pos, endpos)

    def sub(self, repl, string, count=0):
        _count(self._real, string, "all", limit=count)
        return self._real.sub(repl, string, count)

    def subn(self, repl, string, count=0):
        _count(self._real, string, "all", limit=count)
        return self._real.subn(repl, string, count)

    def split(self, string, maxsplit=0):
        _count(self._real, string, "all", limit=maxsplit)
        return self._real.split(string, maxsplit)


def _counted(value: Any) -> Any:
    """*value* with each compiled pattern in it counted (a pattern, or a
    list, tuple, set or dict of them); ``None`` when it holds none."""
    if isinstance(value, re.Pattern) and isinstance(value.pattern, str):
        return CountingPattern(value)
    if isinstance(value, (list, tuple)) and value and all(isinstance(v, re.Pattern) for v in value):
        return type(value)(CountingPattern(v) if isinstance(v.pattern, str) else v for v in value)
    if isinstance(value, dict) and value and any(isinstance(v, re.Pattern) for v in value.values()):
        return {k: _counted(v) or v for k, v in value.items()}
    return None


_RE_FUNCS = {"search": "search", "match": "match", "fullmatch": "fullmatch", "findall": "all",
             "finditer": "all", "sub": "all", "subn": "all", "split": "all"}


@contextmanager
def _patterns_counted(fn: Callable[..., Any]):
    """Every pattern *fn* can reach through a module's globals, its closure
    or ``re``'s functions answers through a :class:`CountingPattern`."""
    undo: list[Callable[[], None]] = []
    for name, module in list(sys.modules.items()):
        if not isinstance(module, types.ModuleType) or not name.startswith(_MODULE_PREFIXES):
            continue
        space = vars(module)
        for attr, value in list(space.items()):
            counted = _counted(value)
            if counted is not None:
                space[attr] = counted
                undo.append(lambda s=space, a=attr, v=value: s.__setitem__(a, v))
    for cell in getattr(fn, "__closure__", None) or ():
        try:
            value = cell.cell_contents
        except ValueError:
            continue
        counted = _counted(value)
        if counted is not None:
            cell.cell_contents = counted
            undo.append(lambda c=cell, v=value: setattr(c, "cell_contents", v))
    real_compile = re.compile
    originals = {name: getattr(re, name) for name in (*_RE_FUNCS, "compile")}

    def compile_counted(pattern, flags=0):
        real = real_compile(pattern, flags) if not isinstance(pattern, CountingPattern) else pattern._real
        return CountingPattern(real) if isinstance(real.pattern, str) else real

    def module_function(name):
        def call(pattern, *args, **kwargs):
            return getattr(compile_counted(pattern, kwargs.pop("flags", 0)), name)(*args, **kwargs)
        return call

    re.compile = compile_counted
    for name in _RE_FUNCS:
        setattr(re, name, module_function(name))
    try:
        yield
    finally:
        for name, value in originals.items():
            setattr(re, name, value)
        for step in reversed(undo):
            step()


def _as_counted_callable(fn: Callable[..., Any]) -> Callable[..., Any]:
    """A pattern's bound method (``OLD.match``) as its counted twin."""
    owner = getattr(fn, "__self__", None)
    if isinstance(owner, re.Pattern):
        return getattr(CountingPattern(owner), fn.__name__)
    return fn


def work(fn: Callable[..., Any], *args: Any, mode: str = "steps") -> int:
    """What ``fn(*args)`` costs, counted. *mode*:

    * ``steps``: the regex engine's steps for every pattern call it makes,
      plus the Python calls it makes;
    * ``chars``: the characters handed to the engine (for inputs too large
      to run through the matcher), plus the Python calls;
    * ``read``: the characters handed to the engine, no more -- what a cap
      on a scan bounds, without a profiler (a capped scanner makes 2.4
      million Python calls on its 2,000 characters: seconds under one).

    Raises when it reached no pattern and made no call: a count of nothing
    measures nothing."""
    if mode not in ("steps", "chars", "read"):
        raise ValueError(f"unknown mode {mode!r}")
    tally = _Tally(mode)
    target = _as_counted_callable(fn)
    profiled = mode != "read"
    _TALLY.append(tally)
    try:
        with _patterns_counted(fn):
            if profiled:
                tally.profiler.enable()
            try:
                target(*args)
            finally:
                if profiled:
                    tally.profiler.disable()
    finally:
        _TALLY.pop()
    if profiled:
        tally.calls = sum(entry.callcount for entry in tally.profiler.getstats())
    if not tally.patterns and not tally.calls:
        raise AssertionError(f"{fn!r} reached no pattern and made no call: nothing was measured")
    return (tally.regex if mode == "steps" else tally.chars) + tally.calls
