<!-- AGENTS.md, piece 51-send-results. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 51. Delivery results

- Return `sent:<target>` only on acceptance and `Error:` on absence, refusal or timeout. Return results or check `send_failed` everywhere (`make_gateway_send_handler`).
- Acknowledge cron only on success. Retry then alert. Fall back to notice fan-out and warn on failures. Propagate tool errors (`tests/test_send_results_read.py`).
- Require observed open 24-hour window or confirmed delivery before reporting success (`whatsapp_send.py`).
- Resolve and read up to 50 MB off-loop. Offload Telegram auto-attachments too. Require bytes. Warn and drop path-only attachments (`_file_attachment`).
- Persist durable replies as sending before immediate attempts. Exclude expiring interactions and backend sends with independent retries (`GatewayManager.send`).
- Report each accepted or failed part. Distinguish definitive failure from uncertain arrival. Never resend partial or unknown replies (`send_report.py`).
- Retry definite nondelivery after 30 seconds doubling to 15 minutes for two hours. Then mark undeliverable and alert once without text (`chat_outbox.py`).
- Recover abandoned sending as unknown. Warn in the next localized reply about partial or uncertain delivery. Mark deliveries over one minute late (`chat_outbox.py`).
- Clear settled content and purge after seven days (`tests/test_chat_outbox.py`).

