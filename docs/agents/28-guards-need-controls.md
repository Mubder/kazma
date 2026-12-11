<!-- AGENTS.md, piece 28-guards-need-controls. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 28. A guard nobody has seen fail (2026-08-30)

Every guard test needs a **negative control**: assert it FAILS on a
synthetic violation in the same file, or "passing" means nothing. Enumerate
inputs from the **same SoT the system uses** (CSS gate parses `base.html`
stylesheet list — `kazma.v5.css` loads second and last-wins). Prefer
measuring behaviour to grepping source. A guard can be wrong in the
direction of blocking good work (`ast.walk` flagged a correct lazy
`import fitz`). Runtime corollary: `start_stall_watchdog` must be
stoppable — cancelling the heartbeat must not leave a thread reporting
stalls forever. HITL card CSS: do not duplicate selectors in `kazma.css`
and `kazma.v5.css` (Wave 8 L-2: standalone `.metric-card` lives in v5).

**A source gate costs time linear in the source (2026-12-04).** A gate
reads a node's text with `source_segment()` from `tests/_source_segment.py`, never
`ast.get_source_segment`, which splits the whole module on every call (on
Python 3.11 one character at a time): the rollups gate asked it once per
call in memory/, 49 s on 3.11, past CI's 120 s per test, and shard 4 went
red (38bc9d102, aa4c9fb93). `tests/test_source_segment.py` holds the same
answer, one split per module, and refuses a direct call anywhere else.

**Growth is counted, never timed (2026-12-05).** A test that says a pattern
or a scan grows faster than its input, or does not, counts the work with
`tests/_growth.py`: the regex engine's steps, run by a matcher over `re`'s
own parse of the pattern (`tests/_regex_work.py`, checked against `re`'s
answers on every call and on every product regex literal), and the Python
calls. A count repeats exactly; `counted()` refuses one that does not. Count
a bounded repeat past twice its bound (below it, a linear `{1,60}?` reads
as growing). A cap is measured by the characters handed to the engine
(`mode="read"`). A count cannot see a slice, a builtin's own scan
(`str.find`) or a pattern held out of its reach (a module outside Kazma),
so every claim refuses a count that reached no pattern, and `stays_linear`
one that did not grow, unless the caller says so; a long input's read
keeps a coarse ceiling on its time beside the count (a deadline, not a
ratio). Patterns in a class, a nested tuple or a default argument are
counted; `re`'s functions keep their positional signatures, and another
thread gets `re` itself, uncounted. The regex sweep's clock only screens; the count names a
pattern. The old userinfo control, twice the input timed, read 2.3 times
under a bar of 3 on a shared runner (run 47420775058).
`tests/test_growth_measure.py` refuses two timings compared by a ratio in any
test, unless the test declares why no count can measure it (the session
list's ten readers against one: a wait behind a lock).
