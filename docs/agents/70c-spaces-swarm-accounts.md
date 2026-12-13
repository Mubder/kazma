<!-- AGENTS.md, piece 70c-spaces-swarm-accounts. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Swarm**

- Persist admissions, steps, endings, late outcomes and recovery through `statements_of(space_of_task(task))`. Run startup listings, retention and schema as install. Raise refused access (`tests/test_swarm_rows_in_their_space.py`).
- Resolve legacy unscoped tasks to owner for reads, actions, resumes and delivery. Never read raw tenant metadata. Refuse new unbound enforced work (`tests/test_swarm_rows_in_their_space.py`).
- Report nonretryable 403 `space_refused` or `approval_refused` distinctly from unavailable stores (`tests/test_swarm_rows_in_their_space.py`).
- Declare every task listing in TASK_LISTS. Reserve `*` for all-space install work regardless of tenant filters (`tests/test_row_work_gates.py`).
- Retain legacy multi-user refusal. Stamp space and asker at admission from enforced scope, overriding supplied identity (`tests/test_swarm_spaces.py`).
- Classify every metadata read in REQUEST_KEYS or KAZMA_KEYS. Reject protected dispatch metadata with 400 `metadata_set_by_kazma` before recording or executing (`tests/test_swarm_task_metadata.py`).
- Use `task_of_this_space` on lists, details, streams, actions and exports. Treat foreign tasks as unknown (`tests/test_swarm_spaces.py`).
- Bind each worker to task space and asker through `work_scope`, including resumes and handoffs. Subagents inherit spawner scope (`tests/test_swarm_spaces.py`).
- Resolve once before breaker admission. Refuse departed askers, missing spaces and unreadable identity without charging shared breakers. Report database failures (`tests/test_swarm_spaces.py`).
- Tag logs and latest tasks by space and filter display. Store `worker:<name>` lessons in each Soul. Limit legacy registry lessons to owner space (`tests/test_swarm_spaces.py`).
- Stamp bus approvals with space, asker and gate tenant. Show only within that space. Keep unreadable decisions pending with 503 (`tests/test_swarm_spaces.py`).
- Check caller and task space at every route and supervisor action before retry admission. Refuse unbound actions and unauthorized callers (`task_actions.task_refusal`).
- Apply research author or space owner permissions by task kind across pages. Keep other cancellations and retries personal. Apply approval policy to decisions (`task_actions.caller_may_act_on`).
- Keep others' approvals and results off owner buses, buttons, output targets and chats. Await decisions in their space (`single_operator.for_the_owner`).
- Hold results through identity outages up to OWNER_ANSWER_WAIT_S. Keep unresolved results in their space (`single_operator.wait_for_owner_answer`).
- Hand off results asynchronously when enforced and inline otherwise. Report safe dispatch and routing errors through `_reported` (`routes_tasks._hand_over_result`).
- Require admin swarm writes on signed-in installations, including enforced agent dispatch. Protect install totals, breakers and output targets via `INSTALL_READ` (`single_operator.swarm_write_refusal`).

**Research sessions and searches by space**

- Stamp session space and author. Refuse unbound enforced creation. List local sessions including owner legacy rows. Resolve requested IDs through `session_here` (`tests/test_research_spaces.py`).
- Use `session_to_change`, `_task_to_change` and `shared_work.may_change` for mutations. Members read. Only research author or space owner may change (`tests/test_research_spaces.py`).
- Store one search per space, person and question with private thread IDs. Keep owner 12-hex IDs. Prefix other composite hashes with s (`tests/test_research_spaces.py`).
- Treat foreign search ID collisions as misses without overwriting. Scope research tasks via `_find_task` and files through workspace folders (`tests/test_research_spaces.py`).
- On departure remove mover's chat-only searches. Preserve searches shared with other chats, unknown provenance and reports (`tests/test_chat_move_leftovers.py`).

**Connected accounts and sign-in**

- Keep owner vault names and environment. Store others under install-scoped `space:<id>:<name>` including `env.<VARIABLE>`. Reject missing enforced scope through `connected_space` (`spaces/connected_accounts.py`).
- Route mail and calendar secrets and environment through `email_manager.credentials`. Declare backup and restore exceptions. Keep provider registrations, tenant and server address install-wide (`tests/test_connected_accounts_spaces.py`).
- Keep owner `email.accounts` separate from credential-classified `email.accounts_by_space`. Key practice mail by space and ID, migrate existing messages to owner and separate calendars (`tests/test_connected_accounts_spaces.py`).
- Refresh each space's grants in scope. Raise owner alerts for owner connections only (`connector_health.check_connectors`).
- Check membership before admin prefixes for enforced mail, calendar, GitHub token and X credential connection, sign-in and disconnect. Otherwise require admin (`platform_rbac._connects_a_spaces_own_account`).
- Reserve presets, registrations, GitHub App, cloning, X reply policy and resumption for admin. Retain draft review and always-ask X publishing (`platform_rbac._connects_a_spaces_own_account`).
- Exercise middleware role checks before mail, GitHub and X matrix routers via `Matrix.role_checked` (`tests/_mail_space_cases.py`).
- Record starting space and person via `oauth_attempts.begin` or `device_attempt`. Bind every callback and Microsoft poll via `attempt_scope` (`tests/test_device_code_sign_in_space.py`).
- Refuse missing scope or departed membership with `no_space`, unavailable identity with `identity_unavailable` and mismatched pollers with `other_browser`. Localize refusals (`tests/test_device_code_sign_in_space.py`).
- Limit Microsoft flows to `oauth_ms.MAX_PENDING` and prune expired attempts on start (`tests/test_device_code_sign_in_space.py`).

**X**

- Use `x_config_key` for every X setting including account counts or declare INSTALL_X_KEYS (`tests/test_x_account_counts_per_space.py`).
- Resolve space through `ownership.x_tenant_id`. Reject unbound enforced calls. Scope keys and rows by tenant. Reserve legacy credentials and environment tokens for owner (`tests/test_x_account_spaces.py`).
- Read environment only via designated helpers or install switches. Bind posts, receipts, repairs, migration and scheduled fires through `x_work_scope` off-loop (`tests/test_x_account_spaces.py`).
- Run mention polling as owner. Hold spaceless bookings for review and fail spaceless legacy posts. Defer temporary identity failures. Refuse unbound cancellation (`tests/test_x_account_spaces.py`).
- Keep callbacks signed-in account routes bound to originating attempts. Save drafts in account space (`tests/test_x_account_spaces.py`).
- Use `kept_in_its_space` to withhold foreign health, publication and legacy schedule notices from owner channels and captured addresses (`tests/test_x_account_spaces.py`).

**GitHub**

- Resolve OAuth and PAT keys through `github_key`. Reserve legacy tokens, environment and GitHub App for owner space, including notes and skill searches (`tests/test_github_account_spaces.py`).
- Reject unconnected nonowner tools before requests. Use `_owners_app_token` for pushes and retries. Guard or declare every App token caller (`tests/test_github_account_spaces.py`).
- Limit process token binding to owner space. Refuse other App configuration with 409 `owners_space_only`. Bind open callbacks to originating attempts (`tests/test_github_account_spaces.py`).
- Delete credentials across every vault scope via `forget_github_keys`. Report 503 `disconnect_failed` on failure. Restore startup environment through `_unbind_github_token_from_process` (`tests/test_github_account_spaces.py`).
- Use `_token_and_source` once. Report status source without tokens. Return remaining_source and has_token on revoke, including surviving App or environment credentials (`tests/test_github_token_source.py`).
- Use `GitHubClient.of_this_space()` asynchronously and construct tool clients off-loop. Resolve repositories via `resolve_repo` and validate `git.bot_identity.` settings (`tests/test_github_account_spaces.py`).
