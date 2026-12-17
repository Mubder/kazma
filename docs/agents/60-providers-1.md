<!-- AGENTS.md, piece 60-providers-1. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 60. Pricing, provider checks and backups

- Resolve provider-specific prices with bare defaults. Share `price_for` across page and billing. Preserve whole prices through restore, merge and save (`model_details.owner_details`).
- Fold retired prices into details once at boot and during restore. Warn on invalid or conflicting entries. Reject writes to retired keys (`tests/test_retired_prices_key_gate.py`).
- Prefer OpenRouter usage cost, then owner price, local free, matching list or table price, otherwise unknown. Default client prices to None (`model_prices.py`).
- Keep built-in prices in `model_prices.json`, one dated row per model with its source page, imported by `scripts/model_prices.py`. Match dated ids, never newer versions (`tests/test_catalog_prices_are_sane.py`).
- Every preset's default model is served, calls tools and has not reached its end date (`tests/test_default_models_are_served.py`).
- Record provider, known-price flag and unpriced counts. Clear synthetic legacy prices once. Invalidate clients on every model details write (`tests/test_model_prices.py`).
- Display unknown or lower bounds consistently across traces, chat, dashboard, limits, research and replay. Suppress unverified saved costs (`tests/test_dashboard_total_cost.py`).
- Pass cached prices through every `cost_from_usage` caller. Use shared cache read and write counts. Default cached input to one tenth (`tests/test_cached_input_price.py`).
- Include separately billed reasoning only when totals establish exclusion. Use everywhere including benchmarks. Reserve raw counts for labeled output detail (`token_usage.token_counts`).
- Use max_completion_tokens for OpenAI. Retry rejected token or temperature parameters once without them. Cache fixes per endpoint and model (`_retry_refused_parameters`).
- Send kazma.ai referer and Kazma title only to OpenRouter itself unless `KAZMA_OPENROUTER_ATTRIBUTION=0`. Prefer row headers (`llm_provider._attribution_headers`).
- Strip vendor prefix. Check explicit vision names and configured models, text-only families, allowlist then instruct heuristic (`vision_capability.classify`).
- Append /v1 only to paths without versions. Migrate moved preset addresses through `providers.RETIRED_PRESET_URLS` at boot (`tests/test_provider_addresses.py`).
- Allow keyless loopback, private, shared and local hostnames excluding link-local and metadata. Share locality across pickers (`url_is_local`).
- Require every resolved address on own network for discovery. Never bypass checks with allow_private (`resolves_to_own_network`).
- Overlay edits on stored fields preserving blank or masked keys. Discover candidates without caching or pruning (`candidate_entry`).
- Use chat's `build_client` for one bounded 160-token message. Reject empty answers. Report only failure code and HTTP status (`check_model`).
- Keep dialog tests unsaved. Record saved provider health and keep typed keys only after success. Require confirmation after failure. Retest key or address edits (`tests/test_provider_check.py`).
- Show actual routing and usability. Suggest served alternatives per usable provider of different vendors excluding failed checks. Reject unserved saves with 400 (`failover_backup.py`).
- Distinguish disabled failover from unusable backups (`tests/test_model_failover_drill.py`).
- Save missing-key cloud rows disabled. Refuse enabling with 409. Flag duplicate addresses without rejecting them (`tests/test_provider_list_hygiene.py`).
- Restrict llm.model to custom profiles. Retire unused prices and router defaults via `RetiredDefault`. Activate profiles on Use (`tests/test_dead_model_settings.py`).
