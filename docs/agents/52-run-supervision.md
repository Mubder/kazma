<!-- AGENTS.md, piece 52-run-supervision. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 52. Run supervision

- Register adapter, tables, budgets and existing announcements. Map all statuses. Justify nonrun tables in `NOT_RUNS`. Read stores off-loop without writing. Surface errors (`kinds.KINDS`).
- Supply `owner_alive` or justify exceptions. Use `task_liveness.task_is_driven` for immediate localized leftover status without duplicate pages (`tests/test_leftover_task_shown.py`).
- Classify dead, stalled, slow and failed by owner and progress without changing work. Never stall human waits. Stamp `runs.progress` from swarm events (`contract.judge`).
- Keep incidents separate from gates. Use short BEGIN IMMEDIATE compare-and-set transactions. Never reopen resolved run-condition versions (`incidents.py`).
- Commit pending with incident. Stamp sending before delivery. Recover pending once, sending as uncertain and acting as interrupted. Never replay uncertain sends or actions (`incidents.py`).
- Prefer captured chat destinations with action cards. Fall back to per-incident alerts. Include bell notifications. Suppress already-announced and prewatch failures. Announce recovery once (`notify.py`).
- Prefer recorded failures, then interruption, stage or counts. Offer Close for abandoned turns without duplicate `turn.stuck_open` alerts (`crawl_jobs.failure_reason`).

**Chat lifecycle**

- End runs before deletion, clearing, reset, moves and space erasure. End departing users' turns. Preserve other visible chats sharing threads (`chat_runs_end.py`).
- Cancel on owning loop with bounded waits. Archive only waiting and cut turns. Allow active replies to finish. End evictions outside store locks (`end_chat_runs`).
- Settle only graph and semantic gates atomically. Pending becomes unnecessary, claimed keeps decisions, interrupted resumes retain decisions with error (`hitl_gates.end_gate`).
- Settle cards, discard commitments, pause long tasks, close reply rows and forget cut turns. Record cancellation once with localized reason and approval fate (`tests/test_chat_gone_ends_runs.py`).
- Register drives atomically. Refuse and settle drives during removal. Explain archived cut turns including startup. Never resume abandoned turns or reopen deleted chats (`tests/test_chat_gone_race_lows.py`).
- Scrub entire task records on removal even when idle. Clear runtime records for ended work when chats remain (`chat_runs_end.RECORD_GOES`).
- Deny test approval cards before deleting their chat (`scripts/deploy_live.py`).

**Incident actions**

- Honor first claim, identify prior decisions and recheck current actions through native controls. Offer only `retry_checked` for uncertain effects (`registry.perform`).
- Require admin for chat actions and same-origin web POSTs. Attribute button decisions to pressers (`tests/test_run_decisions.py`).
- Default automation off. Limit to one first step per lineage daily. Forbid unknown outcomes and checked retries (`runbooks.py`).
- Fence incidents for one concurrent read-only diagnostic graph each. Never decide (`diagnose.py`).
- Run every 30 seconds outside pytest. Page after five minutes without a pass and once on recovery. Share dashboard, chat and fenced tool results (`supervisor.py`).

