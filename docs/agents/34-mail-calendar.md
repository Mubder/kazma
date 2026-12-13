<!-- AGENTS.md, piece 34-mail-calendar. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 34. Mail and calendar sign-in

- Store Google and Microsoft calendar tokens through `kazma_skills.native.calendar.credentials` with environment overrides. Reuse Gmail grants only with Calendar scope (`google_access_token`, `tests/test_calendar_connector.py`).
- Refuse disconnected providers selected explicitly or through `KAZMA_CALENDAR_PROVIDER` with `CalendarNotConnectedError`. Allow automatic sandbox only without accounts (`tests/test_calendar_connector.py`).
- Refuse unknown or disconnected email providers and aliases, including `EMAIL_DEFAULT_PROVIDER`, through `EmailNotConnectedError` with Settings guidance on every tool (`tests/test_email_fail_closed.py`).
- Restrict email sandbox to explicit sandbox providers/accounts or unconnected auto selection (`email_manager/router.py`).
- Request Gmail metadata headers separately via `gmail_api._LIST_HEADERS`. Preserve up to 150 subject and 80 sender characters (`tests/test_gmail_list_headers.py`).
- Request Calendar optionally on Gmail connect. Dispatch dedicated `google_calendar` grants through shared `/api/email/oauth/gmail/callback` by attempt provider (`tests/test_calendar_card_providers.py`).
- Request `Calendars.ReadWrite` with Microsoft mail, storing calendar copies when enabled. Read device-flow client IDs through `cred()` (`tests/test_calendar_connector.py`).
- Use `/api/calendar/oauth/microsoft/start` with calendar purpose and Microsoft callback. Store only calendar tokens via `store_microsoft_calendar_tokens` (`tests/test_calendar_card_providers.py`).
- Respect `calendar.<provider>.off` on reads, persistence and refresh. Clear only disconnected side. Require successful `turn_calendar_on` from dedicated calendar sign-in to reconnect (`tests/test_calendar_disconnect.py`).
- Probe Gmail and Calendar independently through `check_connectors`. Never substitute Drive (`tests/test_connector_health.py`).
- Carry extra OAuth aliases through start and state with account selection. Require trial login for IMAP/app passwords (`email_manager/accounts.py`, `tests/test_email_extra_accounts.py`).
- Resolve mail and calendar by name or address via `accounts.resolve_account`. List via `email_accounts`. Keep `email.accounts` rows and install-scoped `email.account.<name>.*` secrets together (`accounts._keep_with_the_row`).
- Require `account_alias` on refreshing backends. Suppress main-account persistence during extra refreshes. Write only matching keys via `persist_account_tokens(replaces=)` (`tests/test_email_extra_accounts.py::test_every_refreshing_backend_takes_an_account`).
- Compare current refresh tokens environment-first before updating any holder. Respect concurrent disconnects and replaced grants (`email_manager/refreshed_grants.py`, `tests/test_refreshed_grants.py`).
- Request Microsoft openid/profile on refresh, falling back to mail scopes. Record ID-token address and keep narrowed tokens mail-only (`tests/test_refreshed_grants.py`).
- Analyze mail through `runtime.running_model.running_client()` and `resilient_chat`. Fence input via `format_untrusted_block` and fence returned summaries and actions (`tests/test_model_input_fenced_and_keyed.py`).
- Report failed or unreadable analysis outside fences via localized `tool.email_analysis_model_failed` and log warning code (`tests/test_email_analysis_model.py`).
- Outside owner space, enforce `MAIL_PORTS` and public addresses via `ssrf.checked_mail_address`. Resolve once and return uniform `MAIL_HOST_REFUSED`. Preserve owner-local bridges (`tests/test_mail_host_refusal.py`).
- Check every server including SMTP before trial login and `connect_protocol` saves. Use `security.ssrf_mail.Checked*` clients with pinned sockets and TLS hostnames (`tests/test_mail_sockets_checked.py`).

