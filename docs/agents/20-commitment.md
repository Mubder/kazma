<!-- AGENTS.md, piece 20-commitment. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 20. Commitment Layer (`kazma-core/kazma_core/safety/commitment/`)

**A. Authorization**

- Run `authorize_effect` at `agent/graph_tool_worker.py:tool_worker_node` before security HITL via `_commitment_resolve_gate` and at `LocalToolRegistry.execute` for IDE and swarm.
- Enforce execution, outbound and configuration resolvers in registry. Resolve reminders and cancellations with graph context. Fail closed on semantic authorization exceptions at both sites (`authorize.py`).
- Keep independent source checks in `memory/belief_mutation.py:_mutate_functional` and history via `memory.provenance.may_overrule` (`tests/test_memory_provenance.py`).

**B. Decisions**

- Apply `rewritten_args` on allow. Resolve one-off reminders against memory into aware operator-zone instants. Preserve recurrence and refuse recurring requests booked once (`tests/test_cron_timing_model.py`).
- Restrict `edit_scheduled` to caller jobs and resolve changed timing identically (`_resolve_edit_job_act`).
- Send semantic clarify and confirm cards through unified HITL with discrete options on web, Telegram, Discord and Slack. Apply selected `slots_patch` via `resume.py`.
- Map Approve to best option and Deny to cancellation via `build_resume_value()` (`tests/test_commitment_*.py`).
- Return deny as clear policy refusal without interrupt or terminal outcome. Continue the turn (`tests/test_policy_deny_keeps_the_turn.py`).
- Audit reads, filesystem mutations and delegation via `authorize.py`. Preserve `IdeService.resolve` containment and skill-load HMAC validation.

**C. Invariants**

- Enforce `cfg.v2.functional_supersede_requires_user_assert` on present and historical facts. Only user sources supersede user statements, even within-turn (`tests/test_memory_provenance.py`).
- Reserve `user_explicit` for user channels. Require explicit personal remember request containing 80% of stored words for qualifying tool writes (`tests/test_memory_provenance.py`).
- Use `user_stated` for literal heuristic extraction. Rank `system_tool`, `agent_asserted` and `llm_inferred` below user sources in `memory/provenance.py`.
- Reject injections and overrides via `filter_injection` and `is_override_delta`. Protect personal statements with `user_fact_stands`. Declare explicit-source writers (`tests/test_memory_provenance.py`).
- Use `scripts/memory_relabel_provenance.py size` without values. Back up before `apply --db --yes`. Audit each relabel. Reserve live execution for owner (`tests/test_memory_relabel_provenance.py`).
- Reclassify legacy tool and chat-derived explicit claims as agent assertions except verified operator actions, edits, qualifying requests, page links and backfill (`memory/provenance_relabel.py`).
- Block catastrophic commands before approval via `_resolve_exec_act`. Retain cwd checks and HITL for permitted commands.
- Deny agent writes under `safety.*`, `agent.commitment.*` and `notifications.lifecycle.*` through `_resolve_config_change_act`.
- Clarify unlisted recipients against configured `agent.commitment.outbound_allowed_targets` via `_resolve_send_outbound_act`.
- Cap enforced swarm scope at HIGH. Deny critical execution, outbound, configuration and identity plus soul_delta, identity and config_change (`worker_dispatch._do_dispatch`).
- When confirmation applies, mint and hold soul changes from `apply_agent_mutation` and `_auto_apply` until operator confirmation via `POST /api/commitment/soul/{cid}/confirm`.

**D. Components**

- Register `ToolEffectProfile` in `safety/side_effects.py`. Fail closed on unregistered mutators and classify MCP via `classify_mcp_tool_effect` (`tests/test_side_effects.py`).
- Resolve English and Arabic reminders through `relative_time.py`. Measure one-offs via G2 and recurrence through `tests/test_cron_timing_model.py`.
- Use `constraints.py` for enablement, constraint beliefs and pending jobs. Check `ScopeToken` via `is_act_within_scope()` and `default_worker_scope()` in `scope.py`.
- Keep commitments and pending soul queue in operations SQLite. Enforce expiry, reject late approvals and apply tiered retention every 15 minutes (`commitment/store.py`).
- Expose pending soul decisions, confirmation and rejection through `kazma_ui/commitment_api.py`. Report `kazma_commitment_decisions_total` and `kazma_commitment_pending` via `kazma_ui/metrics.py`.

**E. Modes and switches**

- Resolve `agent.commitment.mode` and `KAZMA_COMMITMENT_MODE` via `get_commitment_config`. Support strict, balanced (default), autonomous and yolo.
- Default layer on. Bypass only on deliberate disablement (`KAZMA_COMMITMENT_ENABLED=0`) or unavailable imports. Never bypass semantic engine exceptions (`tests/test_commitment_*.py`).
- Default `KAZMA_COMMITMENT_SWARM_SCOPE_ENFORCE` on and `KAZMA_AUTO_STORE_BELIEFS` conservative. Default `KAZMA_COMMITMENT_SOUL_REQUIRES_CONFIRM` off except production or multi-user unless explicitly configured (`get_commitment_config`).

