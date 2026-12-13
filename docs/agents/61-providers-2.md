<!-- AGENTS.md, piece 61-providers-2. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 61. Provider catalog, model choice, multiple keys and setup

**Stage 2. Provider data**

- Declare style, auth, form, kind, locality, defaults, listing endpoint and URL hints. Derive capabilities, setup, checks and Settings catalog from this list (`PROVIDER_PRESETS`).
- Explain billing, enabled API, restricted key, project and location bilingually. Give actionable Agent Platform failures. Reserve AI Studio guidance for its 402 responses (`tests/test_vertex_key_review.py`).
- Build compatible addresses from row project and location. Default global. Reject multiregion us and eu. Send only x-goog-api-key authentication (`prepare_vertex_key_entry`).
- Fill missing key and project from owner environment only at call time in owner space. Never persist overrides. Reserve VERTEX_LOCATION for benchmarks (`vertex_key_call`).
- Separate owner-environment client cache slots, invalidate on change and refuse cross-space reuse. Require reentry on project or location changes (`LLMProvider._person_call`).
- Discover location-specific `AGENT_PLATFORM_MODELS`. Preselect starter models. Restrict 3.x to global and omit retired models. Reserve us-central1 default for ADC (`tests/test_vertex_key_models.py`).
- Filter every model listing and fallback by location or declare exceptions. Keep unknown models eligible and preserve chosen models (`row_serves`).
- Test pinned then active provider model even if unavailable locally. Otherwise try first served selection then location default (`probe_model_for`).
- Use `model_options` across pickers. Localize unserved active defaults, distinguish unavailable personal defaults and compare `model_refs.ref_key`. Restrict shell completion to intact served references (`tests/test_unserved_model_marks.py`).
- Keep qualified worker references with served defaults. Declare raw provider list readers and passthroughs including editors and setup (`tests/test_unserved_model_marks.py`).
- For regional 404 retry once globally. Report model, location and outcome without switching rows. Distinguish global unknown and inconclusive tests (`_vertex_model_at_global`).
- Apply case-insensitive row overrides after chat credentials. Drop authorization for Google key headers. Prefer credentials during discovery (`add_row_headers`).
- Seed designated presets only. Record deletions atomically with rows, skip deleted defaults and clear removal markers on readdition (`model_registry_store.SEEDED_PRESETS`).
- Use preset identity independent of row name. Preserve kind, typed address, secret headers, Azure version, Bedrock region and credentials and extra keys (`tests/test_provider_catalog.py`).
- Vault and mask sensitive fields by name. Preserve masked submissions at unchanged destinations. Apply secret headers on every request (`provider_check.merge_typed_secrets`).
- Share exact-address preservation across normalizers including candidate checks (`url_utils.is_as_typed`).
- Share credential eligibility across testing, saving, toggles, backups, pickers and health. Respect AWS chain, Vertex projects, Agent Platform requirements and local exemptions (`provider_check.credentials_problem`).
- Classify speech endpoints before kind, then speech-only models including prefixed IDs. Exclude speech rows from chat, probes and backups. Allow saving without health changes (`models/modality.py`).
- Group defaults, profiles and responsive sortable details under Models. Fold unavailable disabled providers except open ones. Restrict details to selectable models (`tests/test_providers_page_short.py`).
- Start with default, last 30 days' usage, changes and current edit. Support search and filters. Indicate unsaved edits and enable saving only changes (`shownModelDetails`).
- Merge changed fields atomically. Materialize inherited fields for affected siblings before clearing. Keep prices whole. Enforce 500 limit only on additions (`model_details.apply_row_changes`).
- Migrate gateway voice keys into voice settings before YAML seeding (`config_store._MOVED_KEYS`).

**Stage 3. Model references**

- Split the first colon only for known providers. Prefer active provider for shared bare names. Accept references throughout registry operations (`model_refs.py`).
- Prefer owner details, discovery then vendor catalog. Keep prices whole. Restrict catalog pricing to vendor APIs. Exclude hardcoded context and output limits (`ModelDetails.fill`).
- Cap known windows and output. Prefer declared vision over name heuristics. Use listing details for pricing (`model_details.py`).
- List callable chat references with details and defaults. Resolve web chat by session override, run_model then default. Change install defaults only through designated controls (`models/options.py`).
- Bound runtime `chat.models` to 2000 chats. Allow chat selection and reset. Restrict default changes to admins. Pin around `run_agent_turn` (`chat_model_choice.py`).
- Pass references in Telegram buttons. Number every offered model elsewhere. Keep terminal duplicates distinct by provider (`tests/test_model_refs_and_details.py`).

**Stage 4. Key rotation and health**

- Try primary then unrested extras. Rest keys refused, exhausted or rate-limited after waits. Persist only fingerprints and runtime state (`provider_keys.py`).
- Switch inside calls including Anthropic, before any streaming text. Drop cached clients and alert via `switch_provider_key` (`LLMProvider._with_key_switches`).
- List callable chat models hourly without inference. Persist results. Mark down after two failures and unknown on recovery. Notify active provider changes once (`provider_health.py`).
- Rest refused keys with alternatives. Count active network endpoints in `setup_api.compute_setup_status` (`tests/test_provider_keys.py`).

**Stage 5. Guided setup**

- Define groups, preset-first endpoints, key pages, shapes and anchored linear fields preventing host changes. Supply bilingual endpoint and field catalog entries (`provider_endpoints.py`).
- Validate new fields at check and save. Identify rows by provider and address. Apply additions and cleanup atomically via `ModelRegistry.update_provider_rows` (`provider_setup.py`).
- Reread rows and vaulted keys inside updates. Refuse stale merges entirely. Preserve keys as extras and aliases across registry, references and exact X lookups (`tests/test_provider_setup_review.py`).
- Explain exclusions for personal lists, member-key eligibility, active environment credentials, inaccessible keys, custom headers or authentication. Copy prices before merging. Retire originals afterwards (`provider_setup.py`).
- Preselect unused disabled rows only without keys. Explain removals, first key precedence, empty selections and completed cleanup (`tests/js/test_provider_setup_logic.js`).
- Compare exact row names. Drop omitted secrets on address changes including AWS, headers and extra keys. Reject blank or masked key moves in UI (`ModelRegistry.upsert_provider`).
- Reject control characters and changed addresses on key addition. Refuse setup overwrites with 409. Never echo rejected bodies (`tests/test_provider_setup_review.py`).
- Clear credentials on host changes. Transfer only via search or explicit suggestion. Match keys locally. Require explicit discovery and testing (`settings_provider_setup.js`).
- Accept bounded thinking-only probes with explanation. Trap Tab, discard stale answers and persist only safe draft fields excluding secret-shaped values and sensitive addresses (`settings_provider_setup.js`).
- Confirm outside clicks and Escape on edited dialogs via `KazmaDialogGuard`. Declare exceptions (`tests/test_dialogs_keep_typed_input.py`).
- Derive origin from request.base_url excluding decoded paths (`tests/test_csrf.py`).
