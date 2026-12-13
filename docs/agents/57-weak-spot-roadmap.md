<!-- AGENTS.md, piece 57-weak-spot-roadmap. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 57. Reasoning, recovery, language parity and advisories

- Apply configured default, off, low, high or max across chat calls including failover, nudges and synthesis only for supporting clients (`chat_reasoning_kwargs`).
- Use DeepSeek thinking for off and effort otherwise. Qwen accepts off only. Retry refused fields without switches including stream fallback (`tests/test_chat_reasoning.py`).
- Display actual supported levels. Keep X drafting, research and intent refinement off via `tests/test_qwen_reasoning_off.py` (`chat_reasoning.levels_taken`).
- Mark only measured Model Studio families with one long system and one user message, no tools. Honor `KAZMA_PROMPT_CACHE=0` (`llm_provider._with_qwen_cache_marker`).
- Apply minimum length and single text-part cache control in both payloads. Charge writes at 125% via `cost_from_usage` (`tests/test_qwen_context_cache.py`).
- Read vault, chat, swarm and updater outcomes. Declare nonanswers. Report refused checkpoints, journals and research archives including 409 not_recorded (`tests/test_failure_results_are_used.py`).

**Recovery**

- Fail CI on skipped drills. Exercise real restic backup, restore and recall plus disposable PostgreSQL outage and memory recovery. Respect SQLite-only manifests (`tests/test_drill_restic_restore_recall.py`).
- Reload a private serving install through guard with streaming turn and OCR active. Use hard termination control. Test crawl recovery separately via `tests/test_crawl_auto_resume.py` (`tests/test_drill_graceful_reload.py`).
- Drain queued tail and deliver shared shutdown frame. End paused streams quietly (`tests/test_attached_stream_told_of_restart.py`).
- Bind cancellation through every document stage including sandbox workers (`cancellation.call_with_cancel`).
- Prepare stop signals, arm budget plus margin and bound exit handlers before process termination. Honor `KAZMA_PORT`. Escape unencodable console output via `logging_config._console_never_raises` (`tests/test_server_exit_after_stop.py`).
- Cover TUI writers and use web prompt precedence including agent.system_prompt (`tests/test_settings_keys_have_readers.py`).
- Call `self_improvement.forget_lessons_from` after forget commit before journal completion and on chat forget. Preserve independently supported lessons (`tests/test_forget_takes_back_lessons.py`).

**Language parity**

- Compare actual English and Arabic decisions. Pair modules or justify exceptions. Cover calendar times, document intents, approval phrases and localized fixed replies (`tests/test_paired_languages.py`).
- Pair EN tables and English-reading memory modules or declare `EN_WITHOUT_AR` and `ENGLISH_ONLY_MEMORY` exceptions (`tests/test_paired_languages.py`).
- Exercise `SHAPES` across fact, remember, forget and asker readers including tense, denial, ownership, wishes, questions, conjunctions, diacritics and Arabic digits (`tests/test_paired_languages.py`).
- Preserve `DECLINED_PARITY`. “How many recipes have I tried?” and “كم وصفة جربت؟” both count. Only English requests a list (`tests/test_memory_gathered_line.py`).

**Advisories**

- Check installed versions daily. Retry failures hourly without alerting. Notify once per new unreviewed advisory with package, fix and update command (`security/advisory_watch.py`).
- Store open advisories as runtime state. Recheck each against current versions (`advisory_watch._still_open`).
- Explain missing fixes, installed version and dependency chain from installed graph across every surface in both languages. Announce released fixes once and stamp `fix_released_at` (`tests/test_advisory_without_a_fix_says_so.py`).
- Persist boot requirement checks and clear when resolved. Include unmet requirements and open advisories in daily digests (`tests/test_dependency_notices_reach_the_owner.py`).
