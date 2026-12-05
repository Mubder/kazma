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
import threading
import types
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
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


def largest_bound(pattern: str, flags: int) -> int:
    """The largest finite bound of a repeat in *pattern* (60 for ``{1,60}?``), or 0.

    Below twice it a bounded repeat's work at each start still grows with
    the input: ``event_text._NO_THEN`` read 7.9-fold at 46 and 187
    characters, linear past 250. A count reads a pattern past it."""
    def walk(items) -> int:
        most = 0
        for op, av in items:
            if op in (C.MAX_REPEAT, C.MIN_REPEAT, C.POSSESSIVE_REPEAT):
                most = max(most, 0 if av[1] == C.MAXREPEAT else av[1], walk(av[2]))
            elif op is C.SUBPATTERN:
                most = max(most, walk(av[3]))
            elif op is C.ATOMIC_GROUP:
                most = max(most, walk(av))
            elif op in (C.ASSERT, C.ASSERT_NOT):
                most = max(most, walk(av[1]))
            elif op is C.BRANCH:
                most = max(most, *(walk(branch) for branch in av[1]))
            elif op is C.GROUPREF_EXISTS:
                most = max(most, walk(av[1]), walk(av[2]) if av[2] else 0)
        return most

    try:
        return walk(P.parse(pattern, flags))
    except (re.error, ValueError, TypeError):
        return 0


@dataclass
class Work:
    """One counted call: ``total`` is what :func:`work` returns."""

    total: int
    mode: str
    regex: int = 0
    calls: int = 0
    chars: int = 0
    #: How many pattern calls were counted, and the largest finite bound of
    #: a repeat in the patterns they ran (:func:`largest_bound`).
    patterns: int = 0
    bound: int = 0


class _Tally:
    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.regex = 0
        self.calls = 0
        self.chars = 0
        self.patterns = 0
        self.bound = 0
        #: The thread being measured: a pattern another thread calls while a
        #: count runs answers as ever and is not counted.
        self.thread = threading.get_ident()
        #: Python's own profiler, in C: a profile function written in Python
        #: cost seconds on a scan that makes a million calls. It sees Python
        #: functions only -- not slicing, not a builtin method's own work.
        self.profiler = cProfile.Profile(builtins=False)


_TALLY: list[_Tally] = []


def _measuring() -> _Tally | None:
    """The tally of a count running on this thread, or None."""
    if _TALLY and _TALLY[-1].thread == threading.get_ident():
        return _TALLY[-1]
    return None


def _count(pattern: re.Pattern, text: Any, how: str, pos: int = 0, endpos: int = sys.maxsize,
           limit: int = 0) -> None:
    tally = _measuring()
    if tally is None or not isinstance(text, str):
        return
    profiled = tally.mode != "read"
    if profiled:
        tally.profiler.disable()  # the matcher's own calls are not the function's
    try:
        tally.patterns += 1
        tally.bound = max(tally.bound, largest_bound(pattern.pattern, pattern.flags))
        tally.chars += max(0, min(endpos, len(text)) - pos)
        if tally.mode == "steps":
            tally.regex += steps(pattern, text, how, pos=pos, endpos=endpos, limit=limit)
    finally:
        if profiled:
            tally.profiler.enable()


class CountingPattern:
    """A compiled pattern whose calls are counted, answering as the real one.

    It is not a ``re.Pattern`` (that type takes no subclass): while a count
    runs, ``isinstance(p, re.Pattern)`` is false for a pattern held in a
    module, a class or a default, on any thread. Its calls answer as the real
    pattern's on every thread, and only the measured thread's are counted."""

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


#: How deep a container is read for patterns (``((pattern, "x"),)`` is two).
_DEPTH = 3


def _counted(value: Any, depth: int = 0) -> Any:
    """*value* with each compiled pattern in it counted (a pattern, or a
    list, tuple or dict holding one, nested); ``None`` when it holds none."""
    if isinstance(value, re.Pattern):
        return CountingPattern(value) if isinstance(value.pattern, str) else None
    if depth >= _DEPTH:
        return None
    if type(value) in (list, tuple) and value:
        inner = [_counted(item, depth + 1) for item in value]
        if all(item is None for item in inner):
            return None
        return type(value)(new if new is not None else old for new, old in zip(inner, value, strict=True))
    if type(value) is dict and value:
        inner = {key: _counted(item, depth + 1) for key, item in value.items()}
        if all(item is None for item in inner.values()):
            return None
        return {key: inner[key] if inner[key] is not None else item for key, item in value.items()}
    return None


def _counted_defaults(function: Any, undo: list[Callable[[], None]]) -> None:
    """A function's default arguments (``def f(s, _rx=OLD)``) counted."""
    defaults = getattr(function, "__defaults__", None)
    if defaults:
        counted = _counted(defaults)
        if counted is not None:
            function.__defaults__ = counted
            undo.append(lambda f=function, d=defaults: setattr(f, "__defaults__", d))
    keywords = getattr(function, "__kwdefaults__", None)
    if keywords:
        counted = _counted(keywords)
        if counted is not None:
            function.__kwdefaults__ = counted
            undo.append(lambda f=function, d=keywords: setattr(f, "__kwdefaults__", d))


def _count_in(space: dict, set_item: Callable[[str, Any], None], undo: list[Callable[[], None]]) -> None:
    for attr, value in list(space.items()):
        counted = _counted(value)
        if counted is not None:
            set_item(attr, counted)
            undo.append(lambda a=attr, v=value: set_item(a, v))


@contextmanager
def _patterns_counted(fn: Callable[..., Any]):
    """Every pattern *fn* can reach answers through a :class:`CountingPattern`:
    held in a module's globals (a Kazma or test module), in a class of one,
    in a function's default arguments, in *fn*'s closure, or made by ``re``'s
    own functions on the measured thread. A pattern held elsewhere (a module
    outside Kazma, an instance, a cache filled before) is not counted:
    :mod:`tests._growth` refuses a count that reached no pattern."""
    undo: list[Callable[[], None]] = []
    for name, module in list(sys.modules.items()):
        if not isinstance(module, types.ModuleType) or not name.startswith(_MODULE_PREFIXES):
            continue
        space = vars(module)
        _count_in(space, space.__setitem__, undo)
        for value in list(space.values()):
            if isinstance(value, type) and getattr(value, "__module__", None) == name:
                _count_in(dict(vars(value)), lambda a, v, cls=value: setattr(cls, a, v), undo)
                for member in vars(value).values():
                    _counted_defaults(getattr(member, "__func__", member), undo)
            elif isinstance(value, types.FunctionType) and getattr(value, "__module__", None) == name:
                _counted_defaults(value, undo)
    _counted_defaults(fn, undo)
    for cell in getattr(fn, "__closure__", None) or ():
        try:
            value = cell.cell_contents
        except ValueError:
            continue
        counted = _counted(value)
        if counted is not None:
            cell.cell_contents = counted
            undo.append(lambda c=cell, v=value: setattr(c, "cell_contents", v))
    originals = {name: getattr(re, name) for name in _RE_FUNCTIONS}
    owner = threading.get_ident()

    def counted_compile(pattern, flags=0):
        if isinstance(pattern, CountingPattern):
            pattern = pattern._real
        real = originals["compile"](pattern, flags)
        if threading.get_ident() != owner or not isinstance(real.pattern, str):
            return real
        return CountingPattern(real)

    # re's own signatures, positional arguments as re takes them; another
    # thread gets re's own function.
    def search(pattern, string, flags=0):
        return counted_compile(pattern, flags).search(string)

    def match(pattern, string, flags=0):
        return counted_compile(pattern, flags).match(string)

    def fullmatch(pattern, string, flags=0):
        return counted_compile(pattern, flags).fullmatch(string)

    def findall(pattern, string, flags=0):
        return counted_compile(pattern, flags).findall(string)

    def finditer(pattern, string, flags=0):
        return counted_compile(pattern, flags).finditer(string)

    def sub(pattern, repl, string, count=0, flags=0):
        return counted_compile(pattern, flags).sub(repl, string, count)

    def subn(pattern, repl, string, count=0, flags=0):
        return counted_compile(pattern, flags).subn(repl, string, count)

    def split(pattern, string, maxsplit=0, flags=0):
        return counted_compile(pattern, flags).split(string, maxsplit)

    replacements = {"compile": counted_compile, "search": search, "match": match, "fullmatch": fullmatch,
                    "findall": findall, "finditer": finditer, "sub": sub, "subn": subn, "split": split}

    def on_this_thread(name: str) -> Callable[..., Any]:
        mine, theirs = replacements[name], originals[name]

        def call(*args, **kwargs):
            return (mine if threading.get_ident() == owner else theirs)(*args, **kwargs)
        call.__name__ = name
        return call

    for name in _RE_FUNCTIONS:
        setattr(re, name, on_this_thread(name))
    try:
        yield
    finally:
        for name, value in originals.items():
            setattr(re, name, value)
        for step in reversed(undo):
            step()


_RE_FUNCTIONS = ("compile", "search", "match", "fullmatch", "findall", "finditer", "sub", "subn", "split")


def _as_counted_callable(fn: Callable[..., Any]) -> Callable[..., Any]:
    """A pattern's bound method (``OLD.match``) as its counted twin."""
    owner = getattr(fn, "__self__", None)
    if isinstance(owner, re.Pattern):
        return getattr(CountingPattern(owner), fn.__name__)
    return fn


def work_detail(fn: Callable[..., Any], *args: Any, mode: str = "steps") -> Work:
    """:func:`work`, with what it counted."""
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
    total = (tally.regex if mode == "steps" else tally.chars) + tally.calls
    return Work(total, mode, tally.regex, tally.calls, tally.chars, tally.patterns, tally.bound)


def work(fn: Callable[..., Any], *args: Any, mode: str = "steps") -> int:
    """What ``fn(*args)`` costs, counted. *mode*:

    * ``steps``: the regex engine's steps for every pattern call it makes,
      plus the Python calls it makes;
    * ``chars``: the characters handed to the engine (for inputs too large
      to run through the matcher), plus the Python calls;
    * ``read``: the characters handed to the engine, no more -- what a cap
      on a scan bounds, without a profiler (a capped scanner makes 2.4
      million Python calls on its 2,000 characters: seconds under one).

    It cannot see work done outside a pattern and a Python call: a slice, a
    builtin method's scan (``str.find``), a pattern it cannot reach. Raises
    when it reached no pattern and made no call: a count of nothing measures
    nothing."""
    return work_detail(fn, *args, mode=mode).total
