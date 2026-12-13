<!-- AGENTS.md, piece 15m-running-it. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**M. Recall quality, sweeps and personal view**

- Log one iteration-zero recall off-loop via `recall_records.record_recall`. Keep tenant, shown IDs, latency and empty/degraded/failure flags without text. Record then propagate failures.
- Keep `memory_recall_records` for 30 days up to 50,000 rows. Count facts used when all value words appear in answer (`recall_records.judge_used`).
- Used turns and summaries share three answer words absent from question. Count personal corrections, removals or forgets within two days. `recall_records.py`
- Record attempted model calls only via `quality_watch.deep_pass_outcome`. Alert after three failures since last answer spanning at least ten minutes (`tests/test_memory_quality_signals.py`).
- Alert for degraded majority or slowest twentieth over eight seconds among last twenty recalls. Notify once on opening and recovery per incident (`memory/quality_watch.py`).
- Suppress deep-pass dead-letter notifications during extraction incidents via `task_queue._report_dead_letters`. Expose weekly signals and incidents in health and daily digest (`tests/test_memory_quality_signals.py`).
- Maintain sign codes through `vector_codes.fill_codes`. Invalidate on vector, model, space or row changes. Narrow only beyond 20,000 coded rows (`tests/test_memory_narrowing.py`).
- Filter by space, tier and model before Hamming selection. Include ties and uncoded rows. Recompute exact scores via `VectorEngine._rescore` (`tests/test_memory_narrowing.py`).
- Audit first and every `vector_engine.NARROW_AUDIT_EVERY` narrowed search against full results. Prefer full on mismatch and report through `vector_engine.narrowing_health`.
- Declare every sweep budget and cursor in `sweep_cursors.SWEEPS`. Time passes and warn on overruns. Preserve dedicated convergence, reconciliation and sync cursors (`tests/test_memory_sweep_budgets.py`).
- Skip idle change-driven sweeps only while transactional `memory_change_seq` and relevant model remain unchanged. Track episodes, facts, entities and summaries excluding access bumps (`tests/test_memory_sweep_budgets.py`).
- Show only asker's own `/memory/you` facts, sources, start dates and previous values. Write corrections as undoable `user_explicit`. Allow ending facts (`tests/test_memory_about_you.py`).
- Localize refusal codes and expose correction and ending controls from Memory in both languages (`tests/e2e/test_memory_about_you_browser.py`).
- Include twenty `eval_golden._distractors` per quick recall case. Require expected answer without any distractor. `kazma-core/tests/test_memory_eval_golden.py`
- Below `recall._DENSE_POOL` floor bge-m3 conversation background at mean plus `recall._TAIL_OFFSET` (0.093) with five memories beyond top three. Exclude lists and facts (`tests/test_memory_small_store.py`).

