<!-- AGENTS.md, piece 70h-spaces-fairness-people-keys. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Fairness**

- Use `spaces/fairness.py` only under enforcement. Otherwise preserve queue order without extra reads, counts or thread hops (`tests/test_space_fairness.py`).
- Limit each person in multi-member shared spaces to half each share rounded up, otherwise full share. Check both at crawl, research and swarm admission (`tests/test_space_fairness.py`).
- Count process-local slots for turns and scheduled jobs. Expose defaults of eight and two respectively in People (`tests/test_space_fairness.py`).
- Wait up to TURN_WAIT_S in `turn_segment_budget`. On expiry set refused and expired, write localized end without failure, and never start graph (`tests/test_space_fairness.py`).
- Check `segment.refused` everywhere. Count approval resumes without refusal. Reuse held slots for nested turns (`tests/test_space_fairness.py`).
- Take scheduled slots before semaphore. Wait at most one poll holding nothing. Leave excess jobs unclaimed. Exempt reminders without model calls (`tests/test_space_fairness.py`).
- Rotate due jobs by space then person. Prefer document claimants with fewest running within tenant on both backends (`tests/test_space_fairness.py`).
- Rotate memory claims by `claim_space` from enqueue argument, payload tenant or bound space. Determine ownership independently from payload (`tests/test_space_fairness.py`).
- Limit uploads by tenant queue and rate. Count requests atomically against person and double-sized space windows. Keep anonymous maps separate (`tests/test_space_fairness.py`).

**Member code**

- Use `code_rule` under enforcement. Require Docker jail for nonadmins including linked chat senders. Forbid local fallback and E2B. Deny unassigned work network access (`tests/test_member_code_in_containers.py`).
- Refuse network on cloud profile, trusted LAN, external engines or missing setup stamp despite stored grants. Explain 409 refusal bilingually beside disabled switch (`tests/test_member_code_in_containers.py`).
- Allow network imports only for confirmed filtered access. Verify setup bridge and label before every run. Otherwise use no network, never default bridge (`tests/test_member_code_in_containers.py`).
- Install egress rules before Docker at distro startup. Reject nonpublic, carrier-grade, link-local, host, local and metadata destinations before Docker rules (`tests/test_engine_egress_filter.py`).
- Block distro input and bridge IPv6. Skip IPv6 rules on kernels without IPv6. Disclose public-address hairpin exposure in guide and bilingual confirmation (`tests/test_engine_egress_filter.py`).
- Check effective rules as root before networked runs and setup completion. Require first applicable jumps and refusals and exact canonical chain order (`tests/test_engine_egress_filter.py`).
- Parse whole interface names before match clauses. Count unconditional rules. Report preceding rules. Refuse failed checks without alternate networking or setup stamps (`tests/test_engine_egress_filter.py`).
- Swap populated replacement chains before removing old ones. Restore first-rule placement. Hold both address families during Docker startup until verified release (`tests/test_engine_egress_filter.py`).
- Let Docker start despite filter failure. Treat held bridges as unavailable. Remove failed networks via guard and report actual removal state (`tests/test_engine_egress_filter.py`).
- Record engine before filter. Check actual rules, replace mismatched networks and create only after successful installation. Keep readiness, guard and doctor independent (`tests/test_container_engine_setup.py`).
- Classify missing filter as waiting until a nonadmin holds network access. Treat unreadable grants as none. Explicit engine setup includes waiting steps (`tests/test_container_engine_setup.py`).
- Opt into isolated real-engine tests via `KAZMA_TEST_EGRESS_ENGINE=1`. Verify public access and immediate host and metadata refusal (`tests/test_member_code_egress_engine.py`).

**Cross-install moves**

- Require enforced SQLite installations including memory copies. Restrict moves to shared-space owners and imports to admins selecting destination owner. Localize refusals (`tests/test_space_bundle_round_trip.py`).
- Derive password keys via scrypt. Authenticate every AES-256-GCM chunk with header, file prefix, position and finality. Distinguish wrong passwords from modified files (`security/sealed_file.py`).
- Stream sealed partial archives without plaintext disk copies. Recheck chunks on every read. Require exact manifest entries and sizes (`tests/test_space_bundle_round_trip.py`).
- Bound JSON entries and streamed rows by MAX_JSON_BYTES. Reject oversized exports before writing via MAX_BUNDLE_BYTES. Preserve separate password ZIP data exports (`tests/test_space_bundle_round_trip.py`).
- Seal space secrets first. Transfer only space keys inside seal. Rotate source keys during export. Refuse unreadable secrets (`tests/test_space_move_review.py`).
- Rewrap with target vault key and verify every secret before transaction commit. Map exporting owner to chosen owner only (`tests/test_space_move_review.py`).
- Exclude others' memory entries, profiles, suggestions, changes, work, document shares and connected accounts. Preserve their contributions as `DEPARTED_ACCOUNT` unable to act (`tests/test_space_move_review.py`).
- Record first bound writer in STORED_BY. Reassign only on explicit reconnection. Preserve missing attribution through refresh. Transfer unattributed credentials only from owner-only history (`tests/test_space_move_third_review.py`).
- Bind `connecting` for account routes, callbacks and vault tool. Enumerate CONNECT_ROUTES exactly and classify remaining account routes (`tests/test_space_move_third_review.py`).
- Rewrite checkpoint authors and approval identities. Reject destination people, excessive nesting, nonfinite numbers and unsupported state formats. Count omitted invalid export rows (`tests/test_space_move_second_review.py`).
- Declare MoveRule for every retained table, naming ownership columns, stopped state or exclusion reason. Refuse unclassified tables (`tests/test_space_move_second_review.py`).
- Exclude ledgers, audits, outboxes, alerts, routing, approval rows, saved steps, rebuilt data, grants, YOLO and pointers (`tests/test_space_move_second_review.py`).
- Declare X and GitHub settings individually in `_MOVED_SETTINGS` or justified `_STAYING_SETTINGS`. Validate both directions. Apply path policy to drafting references (`tests/test_space_move_second_review.py`).
- Cancel arriving scheduled jobs, swarm tasks and X threads. Interrupt research. Hold pending posts, preserve uncertain sends and omit crawls (`spaces/space_move.py`).
- Expire pending chat cards without resuming. Restore jobs only to new owner's chat. Leave project files on source machine (`spaces/space_move.py`).
- Use one CHECKPOINTS entry and `space_checkpoints_db` preserving exact IDs. Accept only generated space IDs and reject occupied files except verified locally emptied copies (`spaces/space_move.py`).
- Validate before writing. Reject existing spaces, unsupported schemas, foreign rows, members, work, settings and secret references. Renumber only integer row IDs (`spaces/space_move.py`).
- Check collisions across stores including legacy unrecorded chats and reserved future gateway or library IDs. Reject reserved arrival markers in both directions (`tests/test_space_move_fourth_review.py`).
- Initialize row stores via product code. Journal before writes. Claim thread records first and revalidate. Roll back claiming by releasing records without ending chats (`tests/test_space_move_ends_no_chat.py`).
- Roll back by recorded ownership through erase walks, never submitted IDs. Remove only marked folders and checkpoint files. Preserve concurrent creations (`tests/test_space_move_review.py`).
- Use nonreplacing claims. Clean failed claims. Retry held staging cleanup without reversing successful imports. Process checkpoint files last and retain unresolved journal entries (`tests/test_space_move_review.py`).
- Settle at startup and next import under lock. Preserve completed imports and report closure. Record space and `space_imported` in identity last (`tests/test_space_move_review.py`).
- Check `importing_spaces` after stored data and before identity in sweeps and workers. Skip imported entries and keys. Return document jobs unchanged for 30 seconds (`tests/test_space_move_review.py`).

**Activity and People**

- Run ActivityRecorder outside tenant middleware. Under enforcement record each routed mutation by bound account and space only while space exists and survives (`tests/test_actions_name_the_person.py`).
- Record time, method, template, path IDs and response status. Exclude body, query and supplied identity. Prefer account over session labels in memory trails (`tests/test_actions_name_the_person.py`).
- Prune on write after 90 days and MAX_ROWS_PER_SPACE. Include activity in exports and erasure (`tests/test_actions_name_the_person.py`).
- Show Activity only under enforcement. Require membership including admin. List newest actions first with names (`tests/e2e/test_activity_page_browser.py`).
- Show admins policies, memberships, roles, session counts and latest login or session start. Never expose session IDs. Allow login through recording failures (`tests/test_people_sign_ins_and_sessions.py`).
- Audit session endings and notify at next sign-in. End owner sessions through My account (`tests/test_people_sign_ins_and_sessions.py`).

**Personal provider keys**

- Only enforced nonadmins use personal keys. Seal under personal space via `_secret_name`. Retrieve with `for_space` exclusively for bound person across shared work (`tests/test_member_own_keys.py`).
- Accept plain Bearer, x-api-key or api-key providers. Exclude local servers, AWS, Google sign-in and project-bound Agent Platform keys (`tests/test_member_own_keys.py`).
- Check `_person_call` before every provider chat or stream. Validate model first. Delegate entire call with row pricing and model but only personal credentials (`tests/test_member_own_keys.py`).
- Pin original provider address before client construction. Exclude proxy, secret headers and key substitution. Preserve typed test keys. Refuse unreadable or rejected personal credentials (`tests/test_member_own_keys.py`).
- Mark actual responses and stream deltas. Record `answered_with_own_key` and answering provider for every usage write. Exclude personal charges from both limits and spend summaries (`tests/test_member_own_keys.py`).
- List eligible providers and ownership flags only. Limit checks to six/minute. Save only after direct typed-key answer, ledger actual payer and return reply (`own_keys_api.py`).
- Show members key pages, shape guidance, replies and deletion in both languages. Never display keys. Keep over-limit turns exclusively on personal keys (`tests/e2e/test_member_own_keys_browser.py`).

**Member pages and cloud profile**

- Derive `install_settings_here` from loaded principal without I/O. Guard every shell install request via `kazmaInstallSettings`. Keep member themes local and restrict install model picker (`tests/e2e/test_member_settings_asks_nothing_refused.py`).
- Omit disabled feature tabs and initialization via `_tabShown`. Check every visible tab and theme switching in both languages (`tests/e2e/test_member_settings_asks_nothing_refused.py`).
- Read `KAZMA_CLOUD_PROFILE` via `env_flag`. Skip disabled boot checks. Declare each CHECKS row with severity and BREAKS control. Treat unverifiable checks as missing (`tests/test_cloud_profile.py`).
- Check environment before app construction and database waits. Check settings when store answers. Explain blocking failures with remedies (`tests/test_cloud_profile.py`).
- Require public HTTPS URL via DNS-free `public_host_problem`. Reject wildcard, zero-length or excessively broad trusted proxy ranges (`tests/test_cloud_profile.py`).
- Require sign-in, reject OPEN_SWITCHES and weak manual secrets. Require container execution and block contrary Settings writes (`tests/test_cloud_profile.py`).
- Warn on missing production mode, loopback binding, container engine or offsite backup. Show all doctor checks, informational when disabled and blocking on enforced refusals (`tests/test_cloud_profile.py`).
