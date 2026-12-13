<!-- AGENTS.md, piece 70g-spaces-approvals-tools-models. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Approval recipients**

- Preserve unenforced behavior. Route shared project members' Development always-ask and folder decisions to admin, including clarify and confirm item tools (`spaces/approvals.py`).
- Keep own-memory decisions with eligible askers. Otherwise use assigned enabled approvers, then admin if all disabled (`spaces/approvals.py`).
- Without configured approvers use asker, or space owners when unidentified. Check `answer_refusal` on display and decision (`spaces/approvals.py`).
- Stamp interrupts with asker, answerers and names. Preserve fields across stream, checkpoint, registry and pending cards. Register card askers independently of registrar (`tests/test_approvals_reach_the_asker.py`).
- Check approval and bridge routes before claims. Refuse unauthorized answers with 403 and identity failures with 503, leaving gates pending (`tests/test_approvals_reach_the_asker.py`).
- Enforce human answers centrally via `record_gate_decision`, including chat buttons. Filter pending lists and clear only threads entirely answerable by caller (`tests/test_approvals_reach_the_asker.py`).
- Show waiting tool names without arguments in bell. Push approval frames only to eligible named accounts under notification settings (`tests/test_approvals_reach_the_asker.py`).
- Show localized waiting names instead of buttons for other recipients using page account metadata (`tests/js/test_hitl_waiting_for.js`).
- Use live interrupt ID and payload for route and watchdog ownership. Prefer card asker over registry row, then opener. Ignore submitted IDs (`tests/test_approvals_review_fixes.py`).
- Stamp MCP sampling cards, scope pending requests by space and answerer, and check authority before resolution (`tests/test_approvals_review_fixes.py`).
- Read owner and chat routing before enforced timeout. Leave unreadable cards pending twice. On third failure record timeout, explain closure and never resume (`tests/test_approvals_review_fixes.py`).
- Keep unenforced timeout recording before routing. Close departed askers' turns without resuming (`tests/test_approvals_review_fixes.py`).
- Check `resume_refusal` before carrying out approval or denial through any channel, including bridge, sampling and swarm. Reject before claim or recording (`tests/test_departed_cards_close.py`).
- Localize 409 `asker_left` with person. Settle displayed cards as gone and close system decisions as denied (`tests/test_departed_cards_close.py`).

**Standing grants and task ownership**

- Key tool, task and YOLO grants by `grant_holder.holder` using thread and person under enforcement, thread alone otherwise. Default person to bound asker (`tests/test_grants_per_person.py`).
- Use `hitl.standing_approval` across graph, swarm and MCP. Grant nothing unbound. Apply card grants to asker regardless of answerer (`tests/test_grants_per_person.py`).
- End personal window and grants via `/yolo off`. Recover threads for erasure via `thread_of`. Log original thread only (`tests/test_grants_per_person.py`).
- Keep identical cards separate across askers during matching, claiming and supersession (`tests/test_standing_approvals_read_approvers.py`).
- Check `standing_grant_refusal` before granting tools, tasks, YOLO or unrestricted work. Require assigned approvers' decisions and record `granted_by` (`tests/test_standing_approvals_read_approvers.py`).
- Recheck current approvers on every use. Honor only approver-made grants when assigned. Refuse all grants on identity failure (`tests/test_standing_approvals_read_approvers.py`).
- Check owner swarm buttons against full approval policy. Separate task ownership for cancellation and retry from approval authority. Avoid unenforced request reads (`tests/test_approvals_review_fixes.py`).
- Wrap every resume in `as_the_asker` or `bind_scope` or declare its function. Include watchdog, approval and chat-app paths (`tests/test_resumes_run_as_the_asker.py`).
- Recover restart asker in chat scope from latest nonsteer user before open reply. Ignore later messages. Never resume departed people (`tests/test_resumes_run_as_the_asker.py`).
- Check `turn_control_refusal` before saving, queueing or cancelling. Refuse unreadable identity. Explain pending cards and running turns to other senders without saving (`tests/test_turn_control_per_person.py`).
- Reserve running and paused steers for asker. Allow stop and abort to asker or owner. Preserve same-person supersession (`tests/test_turn_control_per_person.py`).
- Allow reset and compact to opener or owner only outside another member's running or waiting turn. Localize every refusal (`tests/test_turn_control_per_person.py`).
- Stamp long tasks with bound maker, using opener for legacy tasks. Check `another_persons_task` before steering or consuming uncertain-effect and read-only answers (`tests/test_task_person_gates.py`).
- Catch `TaskOfAnotherPerson` on every gateway, voice and web path. Name task owner bilingually without starting another turn. Scope long presets by holder (`tests/test_task_person_gates.py`).

**Tool policy**

- Require enforcement for switches. Apply `tools_off` at offer and execution for chat, jobs, workers and MCP. Deny even always-on tools on unreadable grants (`tests/test_person_tool_policy.py`).
- Validate lists and switchable tools. Reject unknown, malformed and admin overrides. Audit full-list changes and show only tools from enabled features grouped by source (`tests/test_person_tool_policy.py`).
- Declare every mutating space route in TOOL_ROUTE_DOORS or justify NOT_A_TOOL_DOOR. Register TOOL_WORK_DOORS and check `tool_work_refusal` or `tool_door_refusal` (`tests/test_tool_doors.py`).
- Check account, feature and tool at X publish, thread, delete, booking, queue and fire. Wait on ToolOff. Return localized 403 `tool_off` for routes (`tests/test_tool_doors.py`).
- Check research intent, document format and Knowledge ingestion kind. Require approver-controlled X publication and deletion through chat cards. Explain `approvers_decide` with names (`tests/test_tool_doors.py`).
- Define Settings mixin names once. Present nonadmin tool switches in English and Arabic (`tests/js/test_settings_mixins.js`).

**Personal models**

- Use `spaces/person_models.py` for allowed and default provider:model references. Default missing lists to install offers. Skip extra reads for admin, install and unenforced work (`tests/test_person_models.py`).
- Name provider rows on clients. Check resolved references off-loop before every provider chat and stream. Raise localized `model_not_allowed` before sending unauthorized requests (`tests/test_person_models.py`).
- Use `model_for_work` for implicit clients and disallowed hints, stored choices or returned model names. Resolve clients off-loop. Restrict swarm selection and pickers (`tests/test_person_models.py`).
- Reject explicitly disallowed chat models before running with bilingual error frames. Treat unavailable command choices as unoffered (`tests/test_person_models.py`).
- Use `_default_for` for calls and offers. Prefer personal then allowed install defaults, then first served allowed option, first offered, then empty (`tests/test_unserved_model_marks.py`).
- Keep explicit unserved install choices marked. Match literal or registry-resolved references via `_option_for`. Distinguish unserved and unoffered defaults (`tests/test_unserved_model_marks.py`).
- Show effective default and state in People and pickers. Name personal defaults and unavailable providers in `/model`. Bound warnings by person, model and state (`tests/test_unserved_model_marks.py`).
- Audit model choices, expose bilingual allowed-list and default controls, and serialize personal model and tool changes via `_personChange` (`tests/e2e/test_person_models_browser.py`).

**Disabled accounts and queued work**

- Bind creators at execution. Recheck current features, tools, models and daily limits independently of booking. Refuse disabled work without deleting saved grants (`tests/test_background_uses_creator_policy.py`).
- Audit disablement and enablement. Never disable owner. End sessions and invoke departure cleanup across spaces on disablement (`tests/e2e/test_person_disable_browser.py`).
- Read disabled accounts once per poll. Skip claims, release in-flight occurrences without failure, record expired misses with reason and resume when enabled (`tests/test_background_uses_creator_policy.py`).
- Display disabled-creator pause reasons in English and Arabic (`tests/js/test_scheduled_page.js`).

**Space quotas**

- Apply installation ceilings first. Resolve space overrides, shared defaults then shipped limits. Without enforcement keep install limits and skip extra reads (`tests/test_space_quotas.py`).
- Default to 2 GiB files, install document quota, 256 MiB Knowledge, 100 libraries, two crawls, two research runs and five swarm tasks (`tests/test_space_quotas.py`).
- Exempt owner from disk limits. Use install library ceiling for owner unless explicitly overridden individually (`tests/test_space_quotas.py`).
- Count archived libraries at admission and transactionally during creation. Return localized 409 `kb_space_library_limit` with limit including late ingest races (`tests/test_space_quotas.py`).
- Check slots before taking capacity. Count earlier admitted local tasks while holding swarm admission. Return `space_limit` when denied (`tests/test_space_quotas.py`).
- Count research per process once per session including pipeline. Stamp crawl journals by space. Exclude research pipelines from crawl counts (`tests/test_space_quotas.py`).
- Check document bytes at intake and both repositories. Apply Knowledge share. Measure folder size at most once per minute (`tests/test_space_quotas.py`).
- Call `refuse_write_for_disk` before folder writes including uploads, copies, images and generated documents. Refuse uploads with 507. Recheck on next admission after overshoot (`tests/test_space_quotas.py`).
- Audit individual and default changes. Show usage counts and sizes only. Edit explicit overrides with blank inherited fields (`tests/e2e/test_space_limits_browser.py`).
