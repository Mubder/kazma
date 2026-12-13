<!-- AGENTS.md, piece 13-proxy. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 13. Proxy Provider Addon (`kazma-core/kazma_core/proxy/`)

- Default to local acquisition. Require `KAZMA_ACQUISITION_MODE=local_first_with_remote_fallback` and proxy in `KAZMA_ACQUISITION_REMOTE_PROVIDERS`. Disable ambient HTTP proxies (`web_acquire.policy`).
- Share one live snapshot per resolution. Go direct only for absent or none settings. Raise `proxy_routing_error` for configuration, credentials, initialization or route failures (`proxy/config.py`).
- Resolve Settings Test once off-loop. Probe that URI under policy and admission within 15 seconds and 128 decoded bytes. Redact credentials (`tests/test_proxy_routing_safety.py`).
- Isolate DDGS with stripped proxy/account environment, stdin route, bounded memory/output and 30-second process-tree deadline. Never mutate parent environment (`web_acquire/search_sdk.py`).
- Retain admission through cancellation and cleanup. Never advance after cancellation. Bound whole synchronous requests (`tests/test_search_sdk_worker.py`).
- Inject proxies and rotate user agents only through the scraping factory. Keep LLM requests on `http_pool.py` (`get_scraping_client`).
- Register each `ProxyProvider` implementation in `_PROVIDERS` and Settings. Vault `proxy.password` via `is_sensitive_config_key` (`registry.py`).

