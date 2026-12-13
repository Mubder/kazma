<!-- AGENTS.md, piece 11-self-improvement. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 11. Self-Improvement Soul Store + Prompt Fence (`kazma-core/kazma_core/skills/self_improvement.py`)

**A. Storage**

- Read and update `self_improvement.agent_evolution` inside `atomic_update` under `_agent_evo_lock`. Keep worker prompts on `WorkerRegistry` (`_update_soul`).
- Migrate legacy JSON once under lock and rename it with .migrated (`_migrate_legacy_evolution_if_present`).

**A2. Eligible turns**

- Learn only through `close_turn`. Skip failed, forgotten and excluded turns, unanswered refinements and oversized lessons. Retain whole lessons only (`tests/test_lessons_only_from_kept_turns.py`).
- Exclude turns stamped with outside reads including recalled external memory (`outside_source.turn_sources`).

**A3. Signals and merging**

- Require user correction, feedback or same-turn tool recovery before refinement. Check unquoted own words in English and folded Arabic without model calls (`skills/lesson_signal.py`).
- Fence turn and space lessons separately. Never search memory. Accept only one NOTHING, SAME n, REPLACE n or NEW line. Allow worker abstention (`_refiner_prompt`).
- Merge replacements, folded matches and 80% content-word overlaps. Preserve `also_from` so forgetting any contributor removes the whole lesson (`_same_lesson`).

**B. Injection**

- Reject `is_override_delta()` at creation and application. Wrap every delta with `format_untrusted_block` as self_improvement data (`safety/prompt_fence.py`).
- Strip baked and duplicate notes. Add one current fenced copy per turn only in supervisor. Workers fence their own (`graph_helpers._ensure_space_lessons`).
- Check `KAZMA_SELF_IMPROVEMENT=0` live for both chat and worker refinements (`tests/test_lessons_per_space.py`).

