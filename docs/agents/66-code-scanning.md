<!-- AGENTS.md, piece 66-code-scanning. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 66. Code scanning

- Review each alert against the named code. Gate genuine defect classes. Leave documented false-positive dismissals to the owner (`.github/workflows/codeql.yml`).
- Check every tracked JavaScript file. Parse separate script and module copies for .js files (`scripts/check_js_syntax.py`).
- Use `web_sessions.session_label` hash prefixes for session identity everywhere. Never expose cookie fragments (`web_actor.actor_for_session`).
- Mask addresses and bilingual credential phrases including JSON and multiline values before queueing messages and tracebacks. Preserve ordinary pin lines (`logging_config._LogQueueHandler.prepare`).
- Mask doctor and update output including standalone updater fallback. Apply `config_mask.mask_deep` to nested settings logs (`tests/test_logs_never_carry_url_passwords.py`).
- Reject network paths before resolution across IDE, listings, grants, approvals, skill installation and root policy. Skip stored unsafe roots (`tests/test_remote_paths_refused_before_touching.py`).
- Expose only redacted bounded refusal messages. Use `described_error` or `safe_error` otherwise. Validate intentional refusals except declared `put_extra_roots` folder handling (`errors.refusal_message`).
- Measure before rewriting flagged patterns. Preserve behavior and linear growth for graph, fence, provider, attachment, email and credential patterns. Redact incomplete fence openers (`tests/test_regexes_stay_linear.py`).
- Use prototype-free frame maps and cryptographic `window.kazmaRandomId` even on HTTP (`tests/js/test_turn_view.js`).
- Restrict Kuwaiti emoji classification to emoji blocks (`tests/test_tokenizers.py`).
- Restrict new passphrase files before writing. Sample Watch report letters uniformly via `newId` (`tests/test_restic_password_file_restricted.py`).
- Compare hosts exactly. Allocate test ports on loopback and skip hostless broker probes (`tests/test_url_host_checks.py`).
- Rebuild backup names from numeric identifiers before joining paths. Split key-suffix environment checks into nonoverlapping tests (`tests/test_codeql_followups_2026_11_16.py`).
- Keep secret-like bindings, calls, attributes and keys off generic settings read paths. Use `config_store._vault_entry_for`. Require message fields on refusal classes (`tests/test_codeql_triage_2026_11_26.py`).
- Rebuild backup paths from validated ASCII timestamps (`memory.backup.memory_backup_path`).
- Return localized sign-in refusals and token-check failures (`x_api._sign_in_error_word`).
- Salt entries independently. Use ECB only for WinZip counter blocks (`tests/test_sealed_zip.py`).
- Include redact in masker names. Never return exception text from backup write probes or restic tests (`tests/test_codeql_triage_2026_12_06.py`).

