<!-- AGENTS.md, piece 70j-spaces-sign-in. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Boot and peer trust**

- Share OPEN_SWITCHES and `open_switches_on` with cloud profile. Include sign-in bypasses, peer trust, demo, gateway openness and takeover. Honor strict gateway override (`tests/test_open_switches_refused_with_members.py`).
- Skip identity reads without open switches. Otherwise check accounts including legacy users after settings startup. Refuse additional accounts or unreadable identity before serving (`tests/test_open_switches_refused_with_members.py`).
- Exit 1 and explain counted accounts and offending switches on stderr and in logs (`tests/test_open_switches_refused_with_members.py`).
- Require sign-in under enforcement with additional accounts. Refuse peer trust including loopback and bridges on HTTP and sockets. Explain on sign-in page (`tests/test_sign_in_hardening.py`).
- Expire existing peer-trust sessions on qualifying account creation or switch-on. Preserve secret sessions. Mark sign-in tests `real_sign_in` (`tests/test_sign_in_hardening.py`).

**Second factors**

- Offer RFC 6238 in My account in every mode. Store secret and recovery digests as install-scoped vault entries. Keep only nonsecret settings markers (`security/second_factor.py`).
- Require second factor after correct password or owner secret with 401 `second_factor_required`. Consume each step and recovery code once. Deny token-based changes (`security/second_factor.py`).
- Check vault when marker absent and repair recovered markers. Return 503 for unreadable marked factors. Treat unreadable unmarked or disabled vaults as absent (`security/second_factor.py`).
- End other sessions on enablement. Serialize consecutive failures across all addresses, including known ones. Double pauses from PAUSE_S through PAUSE_MAX_S after WRONG_CODES (`security/second_factor.py`).
- Return 429 `second_factor_paused` and show pause in My account. Notify under enforcement. Forget factors on deletion (`security/second_factor.py`).
- Require authenticated admin session to reset another person's factor through People and notify them. Use My account for self (`tests/test_sign_in_review_fixes.py`).
- Restrict no-code recovery to local `break_glass` holding runtime lock. Read vault directly, handle missing factors and audit removal (`kazma_cli/account.py`).
- With owner second factor, never mint browser sessions from install secret. Reject HTML, browser headers and legacy secret cookies including sockets with 401 `secret_in_browser` (`tests/test_sign_in_recheck.py`).
- Preserve CLI, guard and deployment access. Disable LAN auto-login. Explain secret and eligible local-machine exceptions (`tests/test_sign_in_recheck.py`).
- Under enforcement aggregate password failures per account across addresses. Pause at ACCOUNT_MAX_FAILS within ACCOUNT_WINDOW_S. Exempt hashed successful addresses from prior 30 days. Notify account (`routes_direct/auth.py`).

**Invitations and sessions**

- Let admins issue revocable, single-use invitations expiring within HOURS. Store only digests. Keep tokens in URL fragments and remove before POST lookup (`spaces/invitations.py`).
- Strip invitation tokens from logged paths. Keep invitation page, lookup and acceptance open before sign-in (`observability/log_noise.py`).
- Claim invitations before account creation through `people.create_person` including preconditions (`spaces/invitations.py`).
- List sessions by origin including every owner credential type. Allow individual termination through People with notice or personal My account. Test both languages (`tests/e2e/test_sign_in_hardening_browser.py`).

