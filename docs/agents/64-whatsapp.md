<!-- AGENTS.md, piece 64-whatsapp. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 64. WhatsApp

- Build from stored settings only. Vault token, app secret and verification token at install scope. Never configure swarm sender (`chat_adapters.py`).
- Mount open webhook without polling. Return 503 without secret and 413 above 1 MiB. Compare verification tokens constant-time (`whatsapp_webhook_router`).
- Verify raw-body HMAC-SHA256 before parsing. Acknowledge promptly and process sequentially per sender. Count duplicates without redelivery or overwriting original outcomes (`whatsapp_parse.signature_ok`).
- Count every message before number, sender, type and download checks. Localize refusals and tell strangers once daily (`whatsapp_receive.WHATSAPP_REASONS`).
- Normalize numbers consistently across adapter, owner and admin checks via `allowlists._platform_user_id` (`wa_digits`).
- Use one client without redirects. Keep tokens in authorization headers. Retry sends only on 429 and reads also on 5xx. Cap downloads (`whatsapp_api.WhatsAppClient`).
- Catch only declared failures. Explain window, recipient and token errors (`_META_FAILURES`).
- Convert Markdown preserving code. Split at 4096 characters retaining fitting fences. Upload files as media. Report every part and disable previews (`split_for_whatsapp`).
- Register platform buttons through `MARKUP_KEYS` and shared builders across all cards and resumes. Exclude blocks and button markup from stored contexts (`adapters/markup.py`).
- Require gateway admins for approval, swarm and run buttons (`platform_callbacks.parse_callback_data`).
- Register gateway backend. Track inbound timestamps and statuses. Refuse expired 24-hour windows or 131047. Accept confirmed open-window sends. Require status within `CONFIRM_S` otherwise (`tests/test_whatsapp_send_backend.py`).
- Check number, secret, public endpoint, webhook receipt, message outcome, window, allowed numbers and connection. Provide titles and platform-specific allowlist terminology (`whatsapp_diagnose.diagnose`).

