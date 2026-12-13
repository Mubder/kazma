<!-- AGENTS.md, piece 12-time-travel. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 12. Time Travel Replay (`kazma-core/kazma_core/time_travel.py`)

**A. Recorder wiring**

- Share one recorder per agent across run, streaming, child, startup rebuild and CLI graphs. Register `process_recorder()` for chat, slash and forget paths (`create_recorder`).
- Use real graph and saver for restore, fork and approval tests (`tests/_tt_graph.py`).

**B. Identity**

- Use only data-directory SQLite WAL. Backfill turn key, turn index, sequence, message count, size and truncation from stored JSON (`SnapshotStore`).
- Address snapshots by ID across surfaces. Accept chat prefixes of eight or more characters. Group by turn then iteration. Evict by capture order (`resolve_ref`).

**C. Capture**

- Capture off-loop without failing turns. Record first 20 steps, every tenth thereafter and final step. Count outcomes and stamp IDs only after persistence (`time_travel.capture_after_supervisor`).
- Insert and evict atomically. Retain first and newest within turn, enforce chat and global count and byte caps oldest first (`SnapshotStore.enforce_bounds`).
- Mark oversized snapshots `_time_travel_truncated` at 2 MB. Permit inspection only. Reserve standalone saves for tests (`tests/test_time_travel_capture_atomic.py`).
- Report read failures as 503 `store_unavailable` or explicit chat errors (`SnapshotStoreError`).
- Vacuum only with 25% and 8 MB free. Truncate WAL. Include WAL and shared memory in sizes. Alert `time_travel.prune_not_sticking` with ledger signature (`maintain_snapshots`).
- Check budgets after private restart cycles, long turns, restores, forks, forgetting, faults and kills. Measure own peak via `soak_report.peak_rss_bytes` (`scripts/time_travel_soak.py`).

**D. Restore and fork**

- Route every surface through `rewind_thread` or `fork_thread`. Under mutation lock refuse running or locked turns and pending approvals with 409 naming cards (`thread_rewind.py`).
- Sanitize tool chains, clear scratchpad first and remove pending work. Write as respond with empty next state (`turn_boundary_payload`).
- Locate cuts backwards by step time then content. Keep uncertain transcripts and report `transcript_kept` across surfaces (`_transcript_cut`).
- Remove later steps, increment generation and journal `thread_rewound` for tab reload without replay. Audit successes and refusals (`thread_rewind.py`).
- Record chat owner off-loop before forking or refuse. Save new boundary and localized question/answer projection. Preserve active thread and original memory (`_fork_rows`).
- Carry authors through fork, synchronization and hydration. Use source rows up to step time. Infer unmatched authors only from single-author chats (`reply_sink.carry_authors`).
- Match repeated text only from aligned starts with equal counts. Leave ambiguity and internal nudges unattributed. Omit nudges on forks. Attribute pauses to askers (`tests/test_chat_authors_carried.py`).
- Declare whole-session replacements. Compact graph state only. Never recover hidden compaction answers as replies (`tests/test_chat_authors_carried.py`).

**D2. Memory**

- After undo, edit, restore or abort journal and forget reverted episodes, notes and facts under every key. Ledger original questions to block deferred writes (`memory.forget.rewind_memory`).
- Limit enforced rewinds to their space. Otherwise cover every tenant. Apply deep facts only for remembered turns (`forget.replay_rewind`).

**E. Mutation lock**

- Use bounded task-reentrant per-loop locks for gateway work, approvals, abort, reset, deletes and web starts. Declare exceptions for state updates and deletes (`thread_locks.thread_mutation`).
- Apply snapshots only through thread_rewind. Recheck generation under lock before streaming. Refuse changed turns with `replay.turn_after_restore` (`tests/test_time_travel_rewind.py`).

**F. Approval**

- Require live matching gates and interrupt IDs on all resumes including denials. Return 409 for mismatched cards or next state without interrupt (`test_every_approval_resume_is_keyed_by_its_interrupt`).

**G. Forgetting**

- Scope deletes and clears by space. Forget steps across keys from forgotten turns onward. Defer rewinds to restore. Preserve steps on reset (`forget_thread_snapshots`).
- Register snapshots as machine-only and `NOT_BACKED_UP`. Exclude from migration (`memory_stores.EXTERNAL_STORES`).

**H. Web commands**

- Handle replay, clear and fork without model calls. Localize plurals and link the thread timeline (`sse_chat/_time_travel.py`).

**I. Routes**

- Mount at app construction. Fetch graph and recorder per request. Return 503 `time_travel_unavailable` before readiness (`create_replay_router`).

**J. Settings and migration**

- Report live recorder limits and retention. Rewrite escaped paths and separators both ways. Preserve JSON rows when replacements invalidate them (`tests/test_time_travel_bounds.py`).

**K. Loop safety and surfaces**

- Offload recorder creation, process recorder, deletes, owner and fork writes, web replies and audit storage. Register cross-module coverage (`_LOOP_STALL_HELPERS`).
- Drive app and TUI commands on fixture graphs. Run `tests/e2e/test_time_travel_page.py` explicitly for bilingual navigation, restore and errors (`tests/test_time_travel_surfaces.py`).

