<!-- AGENTS.md, piece 70i-spaces-chat-links. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Linking**

- Enable codes only under enforcement. Issue one displayed, hashed, ten-minute single-use code per person and platform. Replace earlier codes and exclude ambiguous characters (`tests/test_chat_link_flow.py`).
- Check `SenderGate.link_attempted` before every sender gate. Detect codes on-loop, consume off-loop, record `link_code` and never forward them. Reject forwarded messages and other bots (`tests/test_chat_link_flow.py`).
- Use direct Telegram `/link` or bare codes elsewhere. Atomically consume on first receipt. Burn group or wrong-platform codes without naming accounts (`tests/test_chat_link_flow.py`).
- Limit concurrent attempts to five per sender per ten minutes. Never transfer linked identities. Require existing accounts and record every link event (`tests/test_chat_link_flow.py`).
- Count linked senders' bare codes only when live. Catch whole live code words anywhere. Refresh live-code memory on issue, use and external change (`tests/test_chat_link_codes_review.py`).
- Attribute `chat_linked` to sending app account. Notify next page load with confirmation and unlink actions (`tests/test_chat_link_codes_review.py`).

**Senders and administrators**

- Require enabled links for enforced messages and buttons. Preserve unenforced allowlists. Refuse unknown snapshots silently and explain disabled accounts (`tests/test_chat_senders_are_linked.py`).
- Give unlinked senders daily direct-chat guidance including native commands. Load links at startup. Refresh committed registry changes in writer thread (`tests/test_chat_senders_are_linked.py`).
- Read links from memory. Refresh expired snapshots off-loop including admin lookups. Forget failed snapshots and queue outbound messages while links remain unknown (`tests/test_chat_link_codes_review.py`).
- Adopt owner IDs during migration and switch via `owner_link_plan` only after legacy sender and admin checks. Exclude Telegram groups and retired or occupied links (`tests/test_switch_on_adopts_the_owner_only.py`).
- Honor explicit sender lists before known IDs and open switches. Check admin lists before allowlists then known IDs. Report adopted, skipped and unlinked IDs (`tests/test_switch_on_adopts_the_owner_only.py`).
- Replace enforced allowlist fields with explanation. List links in People and counts in connector tests. Read list-valued allowlists through `split_ids` (`tests/e2e/test_chat_links_listed_browser.py`).
- Use `is_gateway_admin` with enabled admin link for install commands and buttons. Check Discord user independently of channel. Localize `admin_hint` by mode (`tests/test_chat_admin_is_an_account.py`).
- Require browser session or admin credential for chat links. Recheck notices and link routes locally (`tests/test_chat_links_own_sign_in.py`).
- Refuse subadmin API tokens on enforced ACCOUNT routes via `principal_allows` with 403 `own_sign_in_only`. Justify exceptions in TOKEN_MAY_ASK (`tests/test_account_routes_own_sign_in.py`).
- Apply same rule to SPACE routes and sockets. Declare A2A exception in TOKEN_MAY_ASK_IN_SPACE. Open shells must answer identically without credentials (`tests/test_space_routes_refuse_tokens.py`).

**Chat placement**

- Resolve `chat_place` before thread lookup. Start direct chats in personal space. Allow `/space` by number, name or bilingual personal keyword (`tests/test_chat_space_binding.py`).
- Bind groups exclusively to shared spaces. Require membership for binding, changing or clearing. Ignore nonmembers. Offer unbound groups only `/space` with ten-minute guidance limits (`tests/test_chat_space_binding.py`).
- Ignore unavailable, erasing or departed bindings. Preserve owner sender keys. Append `--in-<space>` elsewhere and use one group key per chat (`tests/test_chat_space_binding.py`).
- Check thread home via `chat_app_scope`. Classify BINDINGS_KEY as credential. Register `/space` as always-on in catalog, help and reference (`tests/test_chat_space_binding.py`).
- Require continued binder membership. Key forum topics by group and reset only the current space's chat pointer (`tests/test_chat_group_bindings_and_pointers.py`).

**Approvals and delivery**

- Check linked sender on live interrupt through `refusal_for_card` before recording or resuming. Without enforcement require thread-owning gateway admin (`tests/test_chat_approvals_asker.py`).
- Name waiting answerers without buttons for delegated cards. Preserve cards on unauthorized presses and other members' messages. Resume and grant tasks as asker (`tests/test_chat_approvals_asker.py`).
- Deliver swarm results only to eligible asker chats. Keep other people's bus approvals in their space (`tests/test_chat_approvals_asker.py`).
- Clear platform and destination when rebinding. Send resumed answers and cards only to verified asker routes. Give outside pressers receipts only (`tests/test_hitl_resume_never_reaches_the_presser.py`).
- Resolve decisions in the card's own space after switches. Recheck membership and live card as presser (`tests/test_card_press_after_a_space_switch.py`).
- Preserve originating chat kind on every adapter press, including Discord guild ID (`tests/test_press_keeps_its_chat.py`).
- Store direct link targets. Prefer Telegram, WhatsApp, Slack then Discord. Require recorded direct Slack and Discord chats (`tests/test_web_turn_delivery_target.py`).
- Use `own_address` for web, voice and booking fallbacks. Reserve operator Telegram fallback for owner or unenforced work. Otherwise return empty when unavailable (`tests/test_web_turn_delivery_target.py`).
- Check nonowner addresses at booking and fire. Require personal links or member groups bound to job space. Localize `no_own_address` with linking guidance (`tests/test_web_turn_delivery_target.py`).
- Use `own_address` for file and document fallbacks. Declare every other configured chat ID reader (`tests/test_chat_fallbacks_ask_the_person.py`).
- Check OUTBOUND_TARGET_FIELDS before cards and execution except declared OUTBOUND_NOT_CHECKED. Restrict members to own or current chats. Preserve admin allowlists (`tests/test_member_outbound_targets.py`).

**Commands, removal and control**

- Bind linked account and place before commands except `/space`. Add every catalog command to SAMPLES. Scope season pointers, listings and takeovers by place (`tests/test_chat_commands_act_as_the_account.py`).
- Decide `/runs act` and memory changes in space. Keep global changes admin-only. Use `press_needs_admin` on every adapter. Preserve group controls via `press_keeps_card` (`tests/test_chat_commands_act_as_the_account.py`).
- Retain gateway admin approval, swarm and run requirements without enforcement. Keep enforced swarm bus presses admin-only (`tests/test_press_gate_before_spaces.py`).
- Use `turn_control_refusal` for steers, stop, abort, reset and compact. Localize `turn_lines`. Preserve authors by reverse occurrence and stamp opening messages (`tests/test_chat_turn_control_per_person.py`).
- Recheck `_waits_on_someone_else` before locking and again before cancelling pending approvals (`tests/test_card_wait_checked_under_the_lock.py`).
- Retire links with targets on unlink or deletion. Audit unlink. Clear retirement only on relink. Refuse queued and new messages and presses immediately (`tests/test_unlink_stops_everything.py`).
- Drop immediate and queued deliveries to revoked or disabled chats without notice unless still linked to an enabled account. Resume eligibility on reenablement (`tests/test_unlink_stops_everything.py`).
- Check `address_revoked` before scheduler delivery. Settle dropped reminders without retries or alerts. Count separately in digest (`tests/test_cron_dropped_reminder_ends_quietly.py`).
- Apply rewind ownership checks to undo, edit and replay across direct and group chats (`tests/test_chat_rewind_per_person.py`).
- Require subject member or space owner for confirmation, undo or dismissal on Memory page and commands (`tests/test_memory_changes_decided_by_their_person.py`).
- Resolve identity before memory mutation lock. Return 503 `identity_unavailable` with Retry-After on failure (`tests/test_memory_change_decided_before_the_lock.py`).
- Check opener or space owner for restore, fork and snapshot clearing through `_theirs_to_change` across clients. Localize 403 `not_your_chat` (`tests/test_time_travel_restore_per_person.py`).
- Apply reset permissions to chat edits, archive, pin and deletion including Dashboard. Block during others' running or waiting turns. Return 503 with Retry-After (`tests/test_whole_chat_routes_per_person.py`).
- Require space ownership for Dashboard bulk step clearing. Use `may_keep_chat_out` for memory exclusions (`tests/test_whole_chat_routes_per_person.py`).
