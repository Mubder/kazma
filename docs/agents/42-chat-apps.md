<!-- AGENTS.md, piece 42-chat-apps. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 42. Chat reception and connector diagnostics

**Receive records and tests**

- Give each adapter a `ReceiveLog` recording event types, connection, last problem and message fate by ID. Declare adapter-specific reasons alongside `COMMON_REASONS` (`kazma_gateway/receive_log.py`).
- Log setting problems as throttled warnings, bots at DEBUG and other drops at INFO via `ReceiveLog.log_drop`. Log accepted messages at INFO (`tests/test_telegram_slack_receive_and_test.py`).
- Expose `diagnostics()` through `providers._live_adapter_diagnostics`. Build each diagnosis via `connector_test` Checks, `judge_message` and `listening`.
- Render all checks through `connector_checks` and `connectorCheckTitle`. Validate platform links through `connectorLinkOk`, allowing only Discord and Slack domains (`tests/test_discord_receive_and_test.py`). A failed row names its reason from `connector_test.REASONS` (`tests/test_connector_reasons.py`).
- Test Telegram token, webhook/polling, queued updates, group privacy, delivery chat, group routing, last received human message, allowed users and connection (`tests/test_telegram_slack_receive_and_test.py`).
- Test Slack bot/app tokens, scopes, delivery membership, latest channel message and allowed users' DMs, allowlist and connection (`tests/test_telegram_slack_receive_and_test.py`).

**Slack**

- Route Socket Mode through `_accept_event` in deduplication, channel and allowlist order. Record polling outcomes too (`tests/test_telegram_slack_receive_and_test.py`).
- Log disconnect reason and host through `_on_disconnect`. Warn and diagnose `link_disabled` with repair guidance. Record connection counts via `_on_hello`.
- Retain counts after 15 seconds disconnected or above two during settling. Warn on extra connections, explaining competing programs and stale sockets (`tests/test_telegram_slack_receive_and_test.py`).
- Judge listening via `slack_diagnose._reached`. Flag missing messages as possible competing connections and explain stale connections when all arrived.
- Treat `too_many_websockets` as disconnected at ten slots. Warn and record first refusal, reporting total on next hello (`tests/test_telegram_slack_receive_and_test.py`).

**Discord**

- Close resumable op 7 and resumable op 9 sessions with 4000 via `_close_for_resume`. Use READY resume URL. Reserve 1000 for shutdown (`tests/test_discord_gateway_resume.py`).
- Route every MESSAGE_CREATE through `_accept_message`. Mirror every parser refusal via `drop_reason` and `discord_receive.DROP_REASONS` (`tests/test_discord_receive_and_test.py`).
- Check token, Message Content Intent, servers, delivery channel, latest human messages and receipt, allowed users and connection via `discord_diagnose.diagnose`. Expose author/time without text.
- Inspect newest DMs for each allowed user. Open channels without sending via `/users/@me/channels` as sole diagnostic write. Restrict links to HTTPS discord.com (`tests/test_discord_receive_and_test.py`).
- Apply `connectors.discord.guild_id` through `set_allowed_guilds` at startup and `apply_adapter_allowlists` on changes.

**Messages and sender policy**

- Enforce `gateway.rate_limits` per person per minute, default 30 per platform. Record `rate_limited` against `receive_key` via `BaseAdapter.note_left_unanswered` (`tests/test_chat_adapters_follow_settings.py`).
- Send `gateway._tool_hints` only with `gateway.suggestions.enabled` after tool-free turns recorded in `context_metadata["turn_tools"]` (`tests/test_gateway_tool_hints.py`).
- Leave example credentials empty. Read `env_files.CHAT_TOKEN_VARIABLES` only via `env_files.env_credential`, treating placeholders as absent and reporting once (`tests/test_env_placeholders.py`).
- Convert Markdown tables outside code fences to lines in `GatewayManager.send` across Telegram, Discord and Slack (`kazma_gateway/chat_tables.py`, `tests/test_chat_tables.py`).
- Process Telegram voice, then files/photos with captions, then text via `TelegramAdapter._read_message`. Share `telegram_parse.message_metadata` preserving forum threads. Classify edits duplicate (`tests/test_chat_files_reach_the_agent.py`).
- Recognize Slack `file_share` solely via `slack_parse.is_new_message` across parsing, receipt, polling and diagnostics (`tests/test_chat_files_reach_the_agent.py`).
- Apply `sender_rule.SenderGate` and `sender_refusal` to messages, polling, buttons and native commands. Read allowlists only there (`tests/test_chat_apps_private_by_default.py`).
- Honor configured allowlists exclusively. Empty lists admit only `allowlists.known_owner_ids` including positive Telegram owner IDs and platform-qualified `KAZMA_GATEWAY_ADMINS`. Treat known owners as admins (`is_gateway_admin`).
- Record others as `no_allowlist`. Tell refused direct senders privately with localized ID once daily per platform via `SenderGate.tell_refused_sender` and durable `sender_rule.NOTICE_KEY`.
- Warn each boot on `KAZMA_GATEWAY_OPEN_TO_EVERYONE`. Prioritize `KAZMA_GATEWAY_STRICT_ALLOWLIST`. Warn once per adapter build and diagnose empty allowlists (`connector_test.allowlist_check`).
- Watch owner settings through `chat_adapters._watched_key` and reapply in place (`tests/test_chat_apps_private_by_default.py`).

