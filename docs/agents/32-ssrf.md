<!-- AGENTS.md, piece 32-ssrf. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 32. SSRF and address pinning

- Refuse embedded credentials. Connect direct scrapes only to public IPs returned by `validate_url`. Never fall back to DNS on invalid pins (`tests/test_web_acquisition_safety.py`).
- Validate peers before reading each hop via `assert_peer_public` and `peer_ip_from_response`. Preserve server-address evidence after closure. Require metadata or direct attestation (`tests/test_web_acquisition_safety.py`).
- Pin `connect_tcp` through `PinHostAsyncTransport`, retaining hostname in URL, pool, Host and SNI. Bind actual pins across TLS and reuse (`tests/test_ssrf_pin_authority.py`).
- Open scraping-proxy tunnels to the address Kazma checked; never hand the proxy a page's name. Reject private peers and use httpx >=0.27 (`web_acquire.endpoint_transport`, `tests/test_proxy_gets_the_checked_address.py`).
- Install CDP/HTTPX broker and deny proxy per context without ID deduplication. Contain native automation, bounding UTF-8 forms and keeping crawler read-only (`tests/test_browser_egress_every_context.py`).
- Require Linux namespace isolation for strict launches. Refuse strict Windows launches and avoid isolation claims in compatibility mode (`tests/test_browser_egress_every_context.py`).
- Fetch externally chosen files/pages through `web_acquire.http.fetch_public` or one `security.pinned_request.pinned_request` defaulting to HTTPS without redirects or proxies (`tests/test_chosen_urls_fetched_pinned.py`).
- Pin chat attachments, voice downloads and generated images. Restrict Slack credentials to `downloads.slack_owned_url` and provider keys to API hosts (`tests/test_chosen_urls_fetched_pinned.py`).
- Pin `mcp.oauth._oauth_request`. Require matching resource and listed issuer. Fetch issuer metadata via RFC 8414 then OpenID Connect, verifying issuer identity (`tests/test_mcp_oauth_pinned.py`).
- Keep token and registration endpoints on issuer origin. Contact owner-local MCP directly on its own origin only. Exclude response text from errors (`tests/test_mcp_oauth_pinned.py`).
- Block fec0::/10 via `ssrf._is_blocked_ip`. Justify dynamic unpinned URLs and redirect clients in `UNFIXED_URLS` and `REDIRECTS` (`tests/test_chosen_urls_fetched_pinned.py`).
- Check saves via `mail_host_refusal`. Resolve once through `ssrf.checked_mail_address`. Outside owner space allow only mail ports and unblocked addresses with uniform refusal (`tests/test_mail_sockets_checked.py`).
- Centralize IMAP, POP and SMTP in `security/ssrf_mail.py`, connecting to checked addresses with TLS hostname preserved. Justify all socket exceptions (`tests/test_mail_sockets_checked.py`).
- Limit pywebpush to encryption and signing. Post raw content through `push._PinnedPushSession` on push loop. Treat redirects as undelivered. Declare `LIBRARY_SENDERS` (`tests/test_push_sent_pinned.py`).

