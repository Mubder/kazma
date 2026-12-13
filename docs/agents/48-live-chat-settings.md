<!-- AGENTS.md, piece 48-live-chat-settings. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 48. Live chat settings

- Build all adapters and bus senders at startup, on forced refresh and after saves. Use stored switches with environment token fallback (`ChatAdapters`).
- Mark both stores' mutators with changed keys or wildcard. Notify after commit outside locks. Log listener failures without failing writes. Return unsubscribe handles (`_announces`).
- Declare unannounced exceptions. Debounce connector writes for half a second and apply on the loop in background (`tests/test_chat_adapters_follow_settings.py`).
- Halt only affected adapters before replacing switch, token or webhook changes. Update allowlists in place (`GatewayManager.replace_adapter`).
- Rebuild senders for changed switches, tokens or destinations. Preserve unchanged senders and pending approvals. Avoid full refresh after saving (`ChatAdapters`).
- Apply selected platform before testing. Wait up to ten seconds only for fresh adapters without connection or recorded failure (`first_outcome`).
- Always mount Telegram webhooks. Resolve current adapters per request. Return 503 when absent (`telegram_webhook_router`).

