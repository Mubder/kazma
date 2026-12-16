<!-- AGENTS.md, piece 24c-csrf-research-sessions-ci. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**C. CSRF and rate limiting**

- For non-GET `/api/*`, compare Origin then Referer against served or configured scheme, host and port. Ignore forwarded headers (`csrf.py`, `browser_origins.configured_browser_origins()`).
- Return 403 on mismatch. Exempt Authorization and origin-less clients. Exercise real ASGI Requests (`tests/test_csrf.py`).
- Apply sliding windows per `rate_limit` bucket by cookie, Authorization then IP. Require enabled auth, honor `KAZMA_RATE_LIMIT_ENABLED=0` and live `api.rate_limit.<bucket>_per_minute` (`rate_limit.py`).
- Limit chat, uploads, voice, research, dispatch, approvals, schedules, runs, documents, IDE execution, skill installs, backups and administration (`rate_limit.py`).
- Key always-open routes solely by address. Share `rate_limit.address_key` with login, grouping IPv6 /64 (`tests/test_open_routes_rate_limit_per_address.py`).
- Isolate `_people_windows` from anonymous eviction, preserving live people and space windows. Reset both maps with `rate_limit.clear()` (`tests/test_rate_limit_before_sign_in.py`).

**D. Research sessions**

- Keep sessions cancelling until workers join. Return typed 409 on owned deletion without losing rows, owners or subscribers (`tests/test_research_cancel_truth.py`).
- Preserve cancelling and terminal states inside one `update_session` writer transaction. Transfer pre-start leases to joined terminal writers protected from deletion (`tests/test_research_cancel_truth.py`).
- Maintain and reconnect progress while cancelling (`tests/js/test_research_cancel.js`). Reconcile dead owners to interrupted and restore verified output on explicit linked resume (`tests/test_research_pipeline_recovery.py`).
- Count archives within 256 sessions/128 MiB. Reserve separate 1,024 rows/32 MiB for chat snapshots (`research_session.py`).
- Wrap both deep search gathers in `suppress_chat_recording()`. Retain chat searches, updating summaries only with longer snapshots up to `_CHAT_RESULT_MAX` (200K).
- Add `archived` idempotently. Exclude archives from `list_sessions` by default, using True for archived and None for all.
- Route `session:` deletes and archives to `/api/research/sessions/*` backed by `research_sessions.db` (`research_session.py`).
- Run synchronous routes and offload pipeline progress writes via `asyncio.to_thread`. Register subscriber loops under `_SUBS_LOCK` (`tests/test_research_session_threads.py`).
- Touch asyncio objects only on owning loops. Use `call_soon_threadsafe` across threads through `_deliver` and `_cancel_on_its_loop` (`tests/test_research_session_threads.py`).

**E. Deep canary and CI**

- Poll `/health/deep` for actual ConfigStore write/read/delete, recall, workspace binding, research readiness, brain imports and database ping. Cache 30 seconds, failing 503 (`kazma_ui/health.py`).
- Block merges pending required checks. Run twelve unit and eight Playwright smoke shards plus unified-turn acceptance with Mermaid (`.github/workflows/ci.yml`).
- Gate tracked JavaScript with `scripts/check_js_syntax.py` and `tests/test_js_suites.py`. Require Python compilation, blocking Ruff and Bandit HIGH at MEDIUM confidence or above (`.github/workflows/ci.yml`).
