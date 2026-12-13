<!-- AGENTS.md, piece 24b-web-acquisition. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**B. Web acquisition**

**Policy and accounting**

- Share `web_acquire` across research, Knowledge and readiness. Route `tools/read_url.fetch_result` through SSRF validation, HTTPX, local Chromium and permitted hosted recovery.
- Use `proxy.client.get_scraping_client` for proxy selection and user-agent rotation. Pin direct hops with `PinHostAsyncTransport` and reject private peers. Preserve proxy CONNECT.
- Default `web_acquire.policy` to `local_only`. Require `local_first_with_remote_fallback` and explicit allowlisting for Firecrawl, Jina and proxies. Keys and flags can only narrow permission.
- Discover Knowledge locally via sitemaps, llms.txt and BFS. Refuse hosted mapping and partition caches by policy and extraction profile (`tests/test_knowledge_acquisition_profile.py`).
- Bound the ladder to 90 seconds by default, configurable 1–300. Recover HTTPX network errors locally and bound redirects separately (`web_acquire.http.fetch_public`).
- Check live peers before `read_capped` body reads. Limit gzip/deflate expansion via zlib, refusing unsupported encodings. Default to 5 MB, maximum 20 MB.
- Apply the same bounded decoder to hosted replies via `read_response_capped` only after policy approval (`tests/test_web_acquisition_results.py`).
- Record actual final URL, status, backend, attempts, bytes, clipping and quality. Keep unknown provenance and usage null, cached attempts empty (`tests/test_web_acquisition_results.py`).
- Never cache, index or automatically publish partial bodies. Mark explicit partial chat saves visibly. Require password input and login title for `login_required` (`tests/test_web_acquisition_results.py`).
- Reserve remote requests through ConfigStore conditional batches before effects, including redirects, probes, mapping, hosted and proxy dispatch (`tests/test_acquisition_accounting.py`, `tests/test_acquisition_postgres.py`).
- Default `web_acquire.accounting` to 256 requests per job and 1,024 per UTC day. Zero refuses, active limits only narrow, failed/cancelled/uncertain reservations remain spent.
- Reserve six requests for fixed HTTP search. Skip opaque DDGS fanout. Bound Jina tokens and refuse unsupported monetary limits (`tests/test_acquisition_durable_controls.py`).
- Share explicit credit refresh across Settings, CLI and TUI. Meter Firecrawl team refresh, scoped per account with five-minute freshness and 60-second cadence (`web_acquire.credits`).
- Never refresh cached status implicitly. Leave unsupported balances and charges null. Distinguish reservations and tokens from payments (`tests/test_acquisition_credits.py`).
- Persist one valid Jina `X-Usage-Tokens` before body reads. Preserve zero, failure and cancellation observations. Add none on cache hits (`tests/test_acquisition_provider_usage.py`).
- Mark allowances, crawl journals and CAS revisions RUNTIME in `settings_restore.KEY_RULES` to prevent rewinding effects (`tests/test_settings_restore.py`).
- Check every acquisition `batch_set` with `durable_state.refuse_vaulted` using `config_store.vaulted_paths`. Avoid credential-shaped fields (`tests/test_acquisition_state_never_vaulted.py`).

**Durability**

- Admit retained reports before rows or planning through `artifact_storage.admit`. Reserve 512 MiB per active run plus 1 GiB settled, returning 503 on exhaustion.
- Show reservations and settled storage separately. Bound legacy inventory without automatic deletion. Exclude vectors, WAL, temporary and unrelated files (`tests/test_research_storage_sized_with_admission.py`).
- Persist ownership before Web acceptance and bounded frontier and metadata effects before acquisition. Use one CAS row per job (`web_acquire.crawl_jobs`).
- Limit journals to four active jobs, 24 retained, 16 MiB total and 4 MiB each. Evict only finished jobs (`tests/test_knowledge_crawl_journal.py`).
- Identify owners by installation, host, PID and start via `kazma_core.process_start`. Renew 300-second leases on writes and never read other installations (`web_acquire.crawl_jobs`).
- Recover dead local owners and expired remote leases. Refuse displaced writes and simultaneous library crawls (`CrawlLibraryBusy`, `tests/test_knowledge_crawl_journal.py`).
- Serialize local writers through `_job_lock` and `_REGISTRY_LOCK`. Randomize pauses between eight interprocess CAS attempts (`tests/test_crawl_journal_concurrency.py`).
- Use only the crawl journal for recovery. Explicit Knowledge resume requires identical policy, refetches uncertain pages and skips completed pages (`tests/test_durable_crawls.py`).
- Preserve Markdown extensions, slashes, matrix parameters and query bytes. Infer aliases only from observed redirects and retain parsed links without bodies (`tests/test_kb_api_routes.py`).
- Expose errors and partial recovery accurately in both languages (`tests/test_kb_recovery_browser.py`, `tests/js/test_kb_recovery.js`).
- Journal `research_pipeline_job` stages before dispatch as `research_pipeline` effects. Avoid fake pages and raw bodies. Reserve retained bytes before acting (`tests/test_research_pipeline_recovery.py`).
- Limit pipeline jobs to 512 MiB, 128 effects, 512 KiB values and 24 MiB files. Verify completed sizes and SHA-256 (`tests/test_research_pipeline_recovery.py`).
- Join siblings and file workers before settlement. Mark interrupted stages uncertain. Commit evidence before source publication (`tests/test_research_pipeline_recovery.py`).
- Resume explicitly with identical scope. Skip uncertain sources as partial, refuse failed or uncertain required stages and prevent effect replay (`tests/test_research_pipeline_recovery.py`).
- Snapshot explicit-key/local clients and failovers. Refuse ambient AWS/Google credentials. Persist only configuration digests covering provider coordinates and environment, rechecking between stages (`tests/test_research_pipeline_recovery.py`).
- Extract links and text from one acquired snapshot. Carry `scope_check` through content fetch and navigation, bypassing scoped caches and incompatible readers (`tests/test_web_acquisition_scope.py`).

**Network and parsing**

- Intercept each Chromium HTTP hop through CDP Request-stage pauses in `web_acquire.browser_network`. Use bounded HTTPX, DNS checks, direct pins and peer verification.
- Fulfill real responses including redirects, relative URLs and repeated cookies. Never continue HTTP natively (`tests/test_browser_acquisition_broker.py`).
- Validate seeds, pages, redirects and browser assets via `web_acquire.dns_worker.validate_public_url`. Use four FIFO validators, 16 queued and ten-second admission (`tests/test_acquisition_dns.py`).
- Isolate credential-free resolver children within five seconds, 256 MiB and 16 KiB output. Reject over 128 unique addresses or 2,048 records (`tests/test_acquisition_dns.py`).
- Validate every returned address for SSRF. Require Windows kill-on-close or Linux parent-death and kernel wall timers. Join processes, pipes and executors (`tests/test_acquisition_dns.py`).
- Quarantine uncertain capacity and handles visibly. Start one retained cleanup thread on subsequent validation and join via `_drain_cleanup` (`tests/test_acquisition_dns.py`).
- Use owned DNS for sync/async proxies and hosted async connections. Preserve logical HTTP, CONNECT and verified TLS SNI (`web_acquire.endpoint_transport`).
- Allow private resolution only for operator-selected proxy endpoints. Reject bypass transports, mounts and event-loop synchronous proxy HTTP (`tests/test_endpoint_transport.py`).
- Parse HTML and sitemap XML through `web_acquire.parser` children within 15 seconds, 768 MiB, 24 MiB encoded input and 8 MiB output.
- Refuse DTDs and entities. Keep first 4,000 leaves or 64 indexes, marking discovery partial. Skip over-budget sitemaps (`tests/test_acquisition_parser.py`).
- Bound backend chains through `search_runtime` and HTTP/parsing through fixed `search_http` children. Share cleanup and quarantine (`tests/test_search_http_worker.py`, `tests/test_search_sdk_worker.py`).

**Browser containment**

- Share the contained owner and broker with native automation. Bind workspace and tenant, join cancellation, bound form mutations and refuse uploads (`tests/test_browser_acquisition_broker.py`).
- Default to strict verified Linux network namespaces and cgroups. Refuse strict Windows launch. Label compatibility weaker without isolation claims (`tests/test_browser_acquisition_broker.py`).
- Sandbox `BrowserJob` contexts, block service workers, suppress DNS/UDP and run a native deny proxy independently of OS isolation.
- Cap `BrowserJob` pages at 128 requests, four concurrent, 5 MB per response, 32 MB decoded aggregate, five redirects and five million DOM characters.
- Limit links to 2,000 and lazy tabs to 12. Keep HTTP and browser page text within `document.PAGE_TEXT_MAX` (one million characters).
- Window `read_url` at 16K by default, 100K maximum. Bound synthesis to 16K per source (`tests/test_web_acquisition_results.py`).
- Use whole readings of at least 50K when article extraction covers under 10% (`document.article_or_whole`).
- Type failed resources or mark partial. Share scoped acquisition for Knowledge text and BFS. Keep metadata redirects on seed host (`tests/test_knowledge_acquisition_profile.py`).
- Share FIFO admission across threads and loops through `web_acquire.resources`. Allow two browser owners, six acquisitions and two reserved owner acquisitions.
- Queue eight owners, 24 acquisitions and eight reserved. Cap waits at 30 seconds within deadline, bypass hits and return `resource_limit` before dispatch (`tests/test_acquisition_resources.py`).
- Join actual Windows tasks and finalizers through repeated cancellation and timeout. Quarantine failed teardown capacity and deny endpoints visibly (`tests/test_acquisition_resources.py`).
- Limit deny handlers to 16 per owner and join before release. Close owned pages before CDP detach (`tests/test_browser_acquisition_broker.py`).
- Contain Node and Chromium together before untrusted code runs via `web_acquire.browser_driver`. Limit Windows Jobs to 2 GiB, 32 processes and approximately two CPUs.
- Require delegated Linux cgroup v2 memory, PID, CPU and group-kill controls. Cap 2 GiB, zero swap, 256 tasks and two CPUs (`tests/test_browser_driver_budget.py`).
- Refuse missing controls, including under `KAZMA_BROWSER_CGROUP_ROOT`. Strip credentials, proxy variables and NODE_OPTIONS. Limit frames/queues to 32 MiB and traffic to 512 MiB (`web_acquire.browser_driver`).
- End trees through independent watchdog on cancellation, 30-minute lifetime or five-second cleanup grace. Enforce parent-death cleanup via Job or pidfd (`tests/test_browser_driver_budget.py`).
- Release capacity only after verifying no descendants. Isolate Playwright connection and stdio wiring in `BrowserDriver.start`. Qualify each minor with real Chromium and `tests/test_browser_driver_budget.py`.
- Relaunch between pages on tree failure, disconnection, 150 renders, under 128 MiB traffic remaining or lifetime margin below 180 seconds capped at one-third (`BrowserJob._relaunch_reason`).
- Retain capacity while retiring before replacement. Quarantine uncertain cleanup until another page retries. Retry lost renders exactly once (`tests/test_browser_relaunch.py`).

**Origins and robots**

- Share `web_acquire.origins` across jobs and loops. Limit two live and 32 queued per origin, 512 origins and 30-second admission/spacing.
- Space crawl, Knowledge and metadata starts at least 300 ms apart. Propagate longer delays into rendering. Hold leases through stream closure (`tests/test_origin_scheduler.py`).
- Apply integer or HTTP-date Retry-After at headers, including redirect destinations. Never shorten cooldowns through stale successes or evict active/cooling origins (`tests/test_origin_scheduler.py`).
- Stop recovery on `origin_throttled`. Reserve hosted source and service origins in stable deduplicated order (`tests/test_origin_scheduler.py`).
- Persist finite origin and robots state through ConfigStore CAS across processes including sync search and native HTTP. Fail closed on clock/storage errors (`tests/test_acquisition_durable_controls.py`).
- Serialize local writers through `durable_state._table_lock`, pause between CAS retries and skip unchanged polling writes. Isolate tests, retain production cooldowns (`tests/test_origin_scheduler.py`).
- Warn without raising on `origin_state.release` failure. Reclaim locally abandoned leases at next admission through `origin_state._HELD` (`tests/test_origin_leases_under_contention.py`).
- Default automated crawls, Knowledge and research saves to KazmaBot enforcement. Check before cache reuse and every hop including assets (`web_acquire.robots`).
- Bound robots metadata separately to 500 KiB, 15 seconds and five public redirects across hosts. Apply results to original origin (`tests/test_web_robots.py`).
- Treat 4xx except 429 as unrestricted. Refuse on 429, 5xx, network errors, malformed or clipped responses (`tests/test_web_robots.py`).
- Include contact in `robots.USER_AGENT`. Show opt-outs, refuse incompatible hosted recovery and cache by origin, policy and route. Separate manual and crawler caches (`web_acquire.robots`).
- Freeze job policy, releasing ContextVars before progress yields. Keep receipts call-local, proxy reservations durable and interrupted lookups persistently refused (`tests/test_web_robots.py`).

**Crawl outcomes**

- Record ingested, unchanged, excluded, removed or failed outcomes with localized reasons and hints. Exclude policy, login, size and scope violations (`tests/test_crawl_outcomes.py`).
- Count failures or uncertainty as partial, limits and exclusions as notes. Report empty success as `nothing_stored` (`crawl_verdict`).
- Retry network, 408/425/429/5xx and outage-related private DNS failures after five and 30 seconds, maximum 20 retries per crawl (`_fetch_with_retries`).
- Interrupt after ten same-class bot, refusal, server or network failures without storage. Ignore unrelated failures. Leave remaining pages pending for explicit resume (`page_outcome.RefusalStreak`, `tests/test_crawl_refusing_site.py`).
- Auto-resume only restart interruptions within one day, three times daily, requiring further settlement between attempts. Respect owner stops (`kb_api.resume_interrupted_crawls`, `tests/test_crawl_auto_resume.py`).
- Revisit up to 200 stored URLs absent from discovery, missing first. Never remove from discovery absence alone (`_pages_to_revisit`).
- Remove on 410 immediately or repeat 404 in another crawl after one hour. Clear missing records upon successful publication (`tests/test_crawl_removed_pages.py`).
- Atomically remove page chunks, keywords, vectors and fetched copy, preserving Document chunks. Count removals separately (`KnowledgeStore.page_gone`, `KnowledgeIndex.page_gone`).
- Journal whitespace-folded text digests across resumes. Exclude duplicates and cap query variants at five per path in frontier and walks (`tests/test_crawl_duplicates.py`).
- Preview actual discovery without storage. Save section, site or page scope per library for refresh. Preserve resumed scope (`knowledge_ingest.preview_site`, `tests/test_crawl_preview.py`).
- Follow single-page redirects within site. Exclude version segments from section topics. Discard parsed sitemaps after discovery, retaining latest receipt (`tests/test_crawl_preview.py`, `web_acquire.crawl_jobs`).
- Report retained outcomes and reasons via `/api/kb/outcomes`, metrics and weekly reports against 99% handled including removals (`tests/test_crawl_report.py`, `tests/js/test_kb_crawl_report.js`).
- Replay recorded HTTP in `tests/_crawl_replay.py` through `proxy.client.get_scraping_client` with robots, vault, Chroma and Postgres coverage. Review `scripts/crawl_corpus.py` outcome lock changes (`tests/test_crawl_corpus.py`).
- Crawl a known page daily into private canary storage. Remove journal rows afterward. Expect seven runs weekly (`web_acquire/canary.py`, `tests/test_crawl_canary.py`).
- Fail canaries on render failures. Skip unavailable browsers with reasons via `browser_isolation.browser_unavailable`. Emit `acquisition.canary_failed` immediately and `acquisition.canary_recovered` after recovery (`canary._render_leg`).
- Apply `crawl_site` presets `research_brief`, `research_deep`, `kb_site` or `single_page`, then explicit arguments and hard environment ceilings (`tests/test_research_crawl_bounds.py`).
- Deduplicate research frontier URLs. Cap at four times page limit and 8,192 characters each. Expose incomplete coverage and typed validation failures (`tests/test_research_crawl_bounds.py`).
- Freeze workspace, output options, acquisition/robots policy and limits in `research_crawl` jobs. Claim before fetch/publication and persist receipts before saving (`tests/test_research_crawl_recovery.py`).
- Atomically settle frontier and summary. Resume only interrupted identical scopes, skipping completed, failed or ambiguous pages. Keep uncertainty and capped coverage partial (`tests/test_research_crawl_recovery.py`).
- Join publication and terminal commits during cancellation. Preserve terminal outcomes. Filter research jobs from Knowledge, allowing readiness by ID (`tests/test_research_crawl_recovery.py`).
