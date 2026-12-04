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
