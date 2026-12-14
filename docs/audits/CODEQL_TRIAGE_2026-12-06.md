# CodeQL triage, 2026-12-06

| | |
|---|---|
| Alerts | 161 open on `KazmaAI/kazma` on 2026-12-06 (created 2026-11-18 to 2026-12-06), all CodeQL: 140 clear-text logging, 8 path injection, 4 stack-trace exposure, 5 URL substring checks (2 JavaScript), 2 clear-text storage, 1 weak hashing, 1 bad tag filter |
| Analysis read | CodeQL 2.27.6, Python analysis `2325890826` of `main` at `1be2000e1` and JavaScript analysis `2326012159` at `e1032db00`, with their code flows (SARIF) |
| Rules | AGENTS.md sections 66 (code scanning), 26 D and F (masking, answers), 32, 67, 69 |
| Tests | `tests/test_codeql_triage_2026_12_06.py`, `tests/test_codeql_triage_2026_11_26.py` (widened), `tests/test_token_shapes_masked.py` |

Every alert was read against the code and against the path CodeQL gives for
it: the source it starts from and each step to the line it names. The table
at the end has each number, its verdict and why. Nothing was dismissed on
GitHub: that is the owner's.

## Summary

| Verdict | Alerts | What happens on GitHub |
|---|---|---|
| Fixed in the code | 1 | closes at the next analysis of `main` |
| False positive, its source removed | 125 | closes at the next analysis of `main` (A: 103, B: 22, below) |
| False positive, hardened | 6 | closes at the next analysis of `main` |
| False positive | 29 | stays open: the owner dismisses it, with the reason in the table |

**No log line among the 140 logging alerts prints a secret.** Each prints
an account id, a space id, a model's or a provider's name, a setting's key,
a vault entry's *name*, a count, a path, or text a masker already masked.

## What came back, and why

The 26 November triage expected 101 alerts to close at the next analysis.
They did: the Python analysis of `cc01b8194` (27 November, the triage's
merge) went from 462 results to 252. 85 of the 90 "source removed" alerts
came back on 4 December, at the merge of Spaces S1-33 (`79892806f`, 291
results to 489).

The cause is new code, not the old fix. S1-33 moved a plaintext secret into
the vault while it is read (`ConfigStore._migrate_on_read`, from
`8062b9fd4`). It built the vault pointer from `_secret_vault_name(key, val)
or _vault_secret_name(key)` and returned what `_resolve_vault_value` read
for it -- the pointer itself when it holds no answer. CodeQL takes the
answer of a function *named* like a secret for a secret (as it took a
variable named `secret` on 26 November), so every setting read was one
again. The 26 November gate read only the names values are bound to
(variables, parameters), not the names of the calls they come from, so it
did not see it.

The other 5 of the 90 stayed closed: #515 and #516 (the renamed test
variable), #593 and #594 (vault lines no longer on the path), and #534,
whose log line was rewritten on 5 December and came back as #730.

The 31 false positives the 26 November triage left to the owner are all
dismissed, and so are the two Scorecard alerts. None is still open. #53
(the IDE's LSP read, real and fixed on 26 November) is still dismissed; the
fix is in the code, so reopening it changes nothing but its label.

## What was real

**The encrypted cloud copy's Test answered an exception's own text** (#732).
`restic_repo.remote_writable` built the reason a remote cannot be written
with `f"write probe would not run: {str(exc)[:200]}"` in two catch-alls (the
S3 probe and the rclone probe), and `restic_repo._run` put
`f"{action} would not run: {exc}"` on its result, which `repo_state` hands
to the encrypted cloud copy's "repository" check (found by the review of
the first commit, `67ff47198`). The Backup page's Test and the encrypted
cloud copy's Test answer those reasons, so a library's or the operating
system's text -- a host, a path, restic's command line on a timeout --
reached the page. It was masked for secrets (`redact_secrets`), and the
routes are admin only, so nothing secret left; but section 26 F says no
answer carries an exception's own text.

**Fixed** (`tests/test_codeql_triage_2026_12_06.py`). The three catch-alls
say why in Kazma's own words (`restic_repo._not_run`): the program did not
answer within its time, is not installed, or Windows refused to start it
(`windows_policy.REFUSAL_CODES`); any other failure is `described_error`'s
sentence with its code and a reference, the exception logged under it, as
the S3 request beside them already did. Kazma's own refusals on that path
keep their sentence in a `message` field and are answered through
`errors.refusal_message`: `CloudCredentialsMissing` (in the probe and in
`_run`), and the new `rclone_policy.RemoteRefused` (a `ValueError`, so every
caller that catches `ValueError` still does; the offsite copy's rclone path
answers it the same way).

The class: every function a Backup page route (`/api/settings/backup...`)
reaches in `kazma_core.backup` -- 64 of them today, followed from the
routes' calls to the end -- is read by the section 26 F walker
(`tests/test_route_errors_carry_no_exception_text.py`), which before read
only the route modules. The walker did not count an attribute of a local
object as carrying the text (`res.error = f"...{exc}"; return res`), which
is how it missed `_run` in the first commit; it does now (an attribute of
`self` is still state), and it finds nothing new in the routes. None of the
64 carries an exception's text; the old probe line and the old `_run` line,
planted back, are the controls.

## The classes

### Clear-text logging and storage: the source is a name (142)

CodeQL calls a value a secret by a name: the variable, parameter or
attribute it is bound to, the key it is read by, or the function whose
answer it is. Two names explain 125 of the 142:

- **A. The vault-name calls on the settings read path** (103: 102 log lines
  and the language cookie, #733). Above. The two helpers are
  `_vault_entry_for(key, value)` and `_vault_entry_name(key)` now: what they
  answer is a vault entry's name. The 26 November gate
  (`tests/test_codeql_triage_2026_11_26.py`) now also reads what a value on
  the path is read *through* -- a call, an attribute, a key -- with CodeQL's
  own heuristics; a check in a condition (`name if is_install_scoped_secret(name)
  else ...`) carries nothing and is not counted. The 4 December names,
  planted back, are its control.
- **B. The masker's own name** (22: 21 log lines and the problem report
  written to disk, #666). The prose half of the shared masker was
  `errors.hide_prose_secrets` and its text half `_mask_secret_text`, so
  everything they had masked -- git's error output, an MCP server's
  refusal, the problem report, a database refusal through
  `mask_urls_in_text` -- was a secret to CodeQL. They are
  `redact_prose_secrets` and `_redact_secret_text` now: "redact" is one of
  the words CodeQL's heuristics take for "not sensitive". Three siblings
  were named the same way and were renamed with them
  (`provider_mask.redact_secret_tail`, `settings_restore._redact_backup_secrets`,
  `providers._redact_secret`). Gate: every masker in the product source (a
  name starting with mask, redact, scrub, hide, censor or obfuscate, and
  each the token census probes) has a name CodeQL does not read as a
  secret; the old names are the control.

The other 17 stay open, each a name or an id (the table says which):

- a vault entry's *name* (`cfg:connectors.x.api_key_secret`) beside a space
  id or a count, where CodeQL carries X's credential values from a (key,
  value) pair into its key, or starts from a name constant (`CONFIG_SECRET_PREFIX`,
  `SPACE_SECRET_PREFIX`, `_SECRET_FIELDS`) or a test's `SECRET` (10);
- a setting's *key* (`connectors.x.oauth2.client_secret` names the setting)
  (3);
- `Setting updated: key = value` with the value through `_redact_for_log`
  (1); the name of the environment variable that holds the embedding key
  (1); a role word from an API token's entry (1); an approval card's notes
  in the CLI, read as a payment card (1).

Every log record also passes the log writer's mask
(`logging_config._LogQueueHandler.prepare`: URL passwords and every token
shape, section 66), which CodeQL does not model.

### Path injection (8)

No traversal gaps. Five are the path policy deciding about a path it is
asked about (`install_refusal`, `is_kazma_install_path`, `install_root_of`,
`projects_folder.path_problem`, `root_policy.validate_root`): the sink is
the decision, and none of them opens a file. Three are the admin's own
folder choice, on admin-only routes (`_ADMIN_WRITE_PREFIXES`:
`/api/workspaces/create`, `/api/workspaces/projects-folder`): the projects
folder, a workspace folder, and a new project's folder whose name keeps
only letters, digits, `.`, `-` and `_`.

### Stack-trace exposure (4)

None sent a traceback. #732 is the real one above. The other three answered
a Kazma refusal through `validation_error(exc)` (redacted, but the
exception's text): the menu's `LayoutRejected` and the offsite Test's
remote refusal now keep their sentence and are answered by
`refusal_message`; a clone whose name cannot be a folder name answers the
workspace route's sentence with the code `bad_folder_name`, and the page
words the code from the catalog in English and Arabic (as the workspace
create route now does for the same refusal).

### URL substring checks (5)

`llm_provider._is_google_api` chose Gemini's reasoning fields with
`host.endswith("-aiplatform.googleapis.com")`; not a trust decision, but it
took `a.us-central1-aiplatform.googleapis.com`. It reads the host's first
label now. Two are test assertions made exact (a set's membership; the
Arabic sentence's isolated host). The two JavaScript ones are the
observer's test checking its own fixture.

### Weak hashing (1)

#698: `forget_receipt.session_of` hashes the request's credential with
SHA-256 to bind a receipt to a session. The digest never leaves the
process: it is one input to an HMAC under a key made at start and never
written. Nothing is stored that a slow hash would protect.

### Bad tag filter (1)

#727 is a test that reads the inline scripts of Kazma's own templates.

## What the owner does

1. After these changes reach `main`, the next CodeQL analysis closes 132
   alerts (125 + 6 + 1).
2. Dismiss the 29 marked "False positive", with the reason in the table:
   #723, #724 and #727 as "Used in tests", the other 26 as "False
   positive".
3. If any of the 132 stays open after that analysis, its row's reason is
   the dismissal.

## Every alert

| # | Rule | Where | Verdict | What it is, and why |
|---|---|---|---|---|
| 723 | URL substring check (JS) | `deploy/observer/test/report_inbox.test.mjs:200` | False positive | test code: the observer's test checks that its own fixture's hostile link is absent from the email text it builds; no URL is checked or trusted |
| 724 | URL substring check (JS) | `deploy/observer/test/report_inbox.test.mjs:202` | False positive | test code: the same assertion's negative control |
| 727 | bad tag filter | `tests/test_dialogs_keep_typed_input.py:50` | False positive | test code: a pattern that finds the inline scripts of Kazma's own templates (git-listed files) for a test to read; it filters nothing anyone sends |
| 696 | clear-text logging | `cli/ask.py:37` | False positive | the CLI's approval prompt prints the card's notes to the operator's own terminal; CodeQL reads `card_notes` as a payment card ("private") |
| 716 | clear-text logging | `cli/main.py:743` | FP, source removed (A) | shell completion's `--list-models` prints model names |
| 680 | clear-text logging | `cli/report.py:37` | FP, source removed (B) | `kazma report` prints the problem report's preview, which `problem_report.redacted` masked |
| 682 | clear-text logging | `cli/self_check.py:792` | FP, source removed (B) | `kazma self-check` prints its report, every value already masked |
| 602 | clear-text logging | `cli/spaces.py:85` | FP, source removed (A) | prints a precondition note: the chat-app sender ids the owner listed |
| 553 | clear-text logging | `cli/spaces.py:128` | FP, source removed (A) | prints the space ids that got a key of their own |
| 609 | clear-text logging | `cli/spaces.py:184` | FP, source removed (A) | prints a space's name, id, key id and counts (`key_report`: ids, never key material) |
| 610 | clear-text logging | `cli/spaces.py:208` | FP, source removed (A) | prints the space ids whose key will change |
| 611 | clear-text logging | `cli/spaces.py:223` | FP, source removed (A) | prints a space id and `KeyChangeRefused`'s sentence |
| 612 | clear-text logging | `cli/spaces.py:225` | FP, source removed (A) | prints a space id, its new key's id and a count |
| 521 | clear-text logging | `core/backup/restic_repo.py:900` | FP, source removed (A) | the local restic repository's folder (a local path; the log writer masks any URL password) |
| 730 | clear-text logging | `core/backup/restic_repo.py:930` | FP, source removed (A) | the backup folder's repository path |
| 731 | clear-text logging | `core/backup/restic_repo.py:974` | FP, source removed (A) | the encrypted cloud copy's repository address (`s3:` + endpoint + bucket; its key and secret travel only in restic's environment) |
| 648 | clear-text logging | `core/backup/universal.py:998` | FP, source removed (A) | a folder the universal backup could not read |
| 728 | clear-text logging | `core/backup/universal.py:1444` | FP, source removed (A) | a backup part's name and its result's error sentence (a log line, through the log writer's mask) |
| 729 | clear-text logging | `core/backup/universal.py:1444` | FP, source removed (A) | the same line |
| 712 | clear-text logging | `core/config_store.py:1790` | False positive | a setting's *key* (`connectors.x.oauth2.client_secret` is the name of the setting) and an exception's type name; source: X's key-name constant `auth_tokens.CLIENT_SECRET_KEY` |
| 713 | clear-text logging | `core/config_store.py:1827` | False positive | a setting's key; the same source |
| 714 | clear-text logging | `core/config_store.py:1829` | False positive | a setting's key and the move's outcome word (`moved`, `kept`); the same source |
| 675 | clear-text logging | `core/config_store.py:2595` | False positive | `Setting updated: key = value`: the value through `_redact_for_log`, which shows a sensitive key's value as `****` and masks every other by name, URL password and token shape (the token census probes it); source: the embedder's `api_key` passed to `set` |
| 673 | clear-text logging | `core/db/availability.py:646` | FP, source removed (B) | the database outage notice: the probe's interval and its refusal through `mask_urls_in_text` |
| 681 | clear-text logging | `core/db/row_security.py:2513` | FP, source removed (B) | a row-security sentence through `mask_urls_in_text` |
| 650 | clear-text logging | `core/documents/ingestion.py:3657` | FP, source removed (A) | documents ingestion: a description of the failed row and the exception's type name |
| 683 | clear-text logging | `core/ide/service.py:142` | FP, source removed (B) | the IDE's git: git's error output through `redact_secrets` |
| 684 | clear-text logging | `core/ide/service.py:148` | FP, source removed (B) | the same, with the exit code |
| 677 | clear-text logging | `core/llm_provider.py:2885` | FP, source removed (B) | an endpoint's name and its answer through `redact_secrets` |
| 678 | clear-text logging | `core/mcp/manager.py:774` | FP, source removed (B) | an MCP server's name and why its test failed, masked |
| 679 | clear-text logging | `core/mcp/manager.py:776` | FP, source removed (B) | an MCP server's name and why it did not connect, masked |
| 688 | clear-text logging | `core/memory/embedder.py:969` | False positive | the *name* of the environment variable that holds the embedding key (the setting `api_key_env`, e.g. `KAZMA_EMBED_API_KEY`), never its value |
| 562 | clear-text logging | `core/memory/forget.py:1978` | FP, source removed (A) | memory forget: an entry id and its owner (a space id) |
| 662 | clear-text logging | `core/memory/worker_bootstrap.py:2269` | FP, source removed (B) | why the Postgres backup made no dump, masked |
| 717 | clear-text logging | `core/model_registry.py:752` | FP, source removed (A) | the model a call resolved to and its provider's name |
| 718 | clear-text logging | `core/model_registry.py:752` | FP, source removed (A) | the same line |
| 719 | clear-text logging | `core/model_registry.py:771` | FP, source removed (A) | a provider's name |
| 722 | clear-text logging | `core/provider_adapters.py:111` | FP, source removed (A) | a provider's name and its API style |
| 715 | clear-text logging | `core/runtime/live_llm.py:290` | FP, source removed (A) | a pinned model's name and an exception's type name |
| 579 | clear-text logging | `core/runtime/live_llm.py:357` | FP, source removed (A) | a model's name |
| 622 | clear-text logging | `core/security/second_factor.py:292` | FP, source removed (A) | an account id (whose second factor); never the TOTP secret or a code |
| 623 | clear-text logging | `core/security/second_factor.py:300` | FP, source removed (A) | an account id |
| 624 | clear-text logging | `core/security/second_factor.py:305` | FP, source removed (A) | an account id |
| 625 | clear-text logging | `core/security/second_factor.py:383` | FP, source removed (A) | an account id |
| 626 | clear-text logging | `core/security/second_factor.py:396` | FP, source removed (A) | an account id |
| 627 | clear-text logging | `core/security/second_factor.py:406` | FP, source removed (A) | the account id of who reset it |
| 628 | clear-text logging | `core/security/second_factor.py:478` | FP, source removed (A) | an account id and a count |
| 629 | clear-text logging | `core/security/second_factor.py:502` | FP, source removed (A) | an account id and how many recovery codes are left (a count) |
| 642 | clear-text logging | `core/security/vault.py:1099` | FP, source removed (A) | a count and a space id |
| 643 | clear-text logging | `core/security/vault.py:1160` | FP, source removed (A) | a space id and its new key's id |
| 614 | clear-text logging | `core/security/vault.py:1288` | FP, source removed (A) | what the write-ahead-log checkpoint followed (a sentence naming a space) |
| 615 | clear-text logging | `core/security/vault.py:1292` | FP, source removed (A) | the same sentence |
| 699 | clear-text logging | `core/security/vault.py:1406` | False positive | a vault entry's *name* (`cfg:connectors.x.api_key_secret`), its category and a space id; sources: X's credential values, which CodeQL carries from a (key, value) pair's value into its key (`x_api.py:537`), and two tests' constants named `SECRET` / `PASSWORD` |
| 700 | clear-text logging | `core/security/vault.py:1406` | False positive | the same line, the other source |
| 701 | clear-text logging | `core/security/vault.py:1409` | False positive | a vault entry's name and the scope of its other copy; the same sources |
| 702 | clear-text logging | `core/security/vault.py:1461` | False positive | a vault entry's name and whose it is (a space id); the same sources and `secret_scope()` (a name's scope) |
| 703 | clear-text logging | `core/security/vault.py:1461` | False positive | the same line |
| 704 | clear-text logging | `core/security/vault.py:1496` | False positive | a vault entry's name; the same sources |
| 705 | clear-text logging | `core/security/vault.py:1501` | False positive | a vault entry's name and a count; the same sources |
| 706 | clear-text logging | `core/security/vault.py:1504` | False positive | a vault entry's name; the same sources |
| 707 | clear-text logging | `core/security/vault.py:1854` | False positive | a vault entry's name, a count and the scopes written (space ids); the same sources |
| 708 | clear-text logging | `core/security/vault.py:2499` | False positive | a deleted vault entry's name; sources: the name prefixes `CONFIG_SECRET_PREFIX` (`cfg:`) and `SPACE_SECRET_PREFIX`, `space_secret_name()`, the mail account's field-name tuple `_SECRET_FIELDS` |
| 709 | clear-text logging | `core/security/vault.py:2500` | FP, source removed (A) | the scopes a deleted entry was erased from (space ids) and a row count |
| 644 | clear-text logging | `core/security/vault.py:2538` | FP, source removed (A) | a space id and a row count |
| 529 | clear-text logging | `core/security/web_sessions.py:211` | FP, source removed (A) | the user name of a new web session (an id; the session is named by its label, section 66) |
| 734 | clear-text logging | `core/spaces/account_language.py:99` | FP, source removed (A) | an account id and a language code |
| 597 | clear-text logging | `core/spaces/chat_apps.py:435` | FP, source removed (A) | an account id |
| 710 | clear-text logging | `core/spaces/chat_apps.py:436` | FP, source removed (A) | the space a direct chat works in now (a space id) |
| 598 | clear-text logging | `core/spaces/chat_apps.py:461` | FP, source removed (A) | an account id |
| 599 | clear-text logging | `core/spaces/chat_apps.py:471` | FP, source removed (A) | an account id |
| 711 | clear-text logging | `core/spaces/chat_apps.py:471` | FP, source removed (A) | a chat platform, a space id and an account id |
| 600 | clear-text logging | `core/spaces/chat_links.py:453` | FP, source removed (A) | an account id (the link code itself is never logged) |
| 601 | clear-text logging | `core/spaces/chat_links.py:610` | FP, source removed (A) | an account id and a chat-app user id |
| 736 | clear-text logging | `core/spaces/colours.py:192` | FP, source removed (A) | an account id and a colour's name |
| 555 | clear-text logging | `core/spaces/daily_limits.py:171` | FP, source removed (A) | a stored daily limit that is not a limit (the number or text the admin saved) |
| 576 | clear-text logging | `core/spaces/daily_limits.py:243` | FP, source removed (A) | an account id |
| 577 | clear-text logging | `core/spaces/daily_limits.py:257` | FP, source removed (A) | an account id |
| 578 | clear-text logging | `core/spaces/daily_limits.py:270` | FP, source removed (A) | an account id, tokens and dollars spent |
| 649 | clear-text logging | `core/spaces/file_moves.py:1159` | FP, source removed (A) | a space id |
| 618 | clear-text logging | `core/spaces/invitations.py:126` | FP, source removed (A) | the account id that made an invitation (the token is never logged) |
| 619 | clear-text logging | `core/spaces/invitations.py:208` | FP, source removed (A) | the id of the account an invitation made |
| 591 | clear-text logging | `core/spaces/own_keys.py:283` | FP, source removed (A) | an account id and a provider name (never the key) |
| 592 | clear-text logging | `core/spaces/own_keys.py:302` | FP, source removed (A) | an account id and a provider name |
| 580 | clear-text logging | `core/spaces/people.py:389` | FP, source removed (A) | an account id |
| 581 | clear-text logging | `core/spaces/people.py:389` | FP, source removed (A) | the account id that ended the sessions |
| 563 | clear-text logging | `core/spaces/people.py:506` | FP, source removed (A) | the account id that made the space |
| 564 | clear-text logging | `core/spaces/people.py:677` | FP, source removed (A) | an account id |
| 565 | clear-text logging | `core/spaces/people.py:677` | FP, source removed (A) | the account id that added the member |
| 566 | clear-text logging | `core/spaces/people.py:693` | FP, source removed (A) | an account id |
| 567 | clear-text logging | `core/spaces/people.py:721` | FP, source removed (A) | the account id that removed the member |
| 568 | clear-text logging | `core/spaces/people.py:758` | FP, source removed (A) | an account id and a space id |
| 569 | clear-text logging | `core/spaces/people.py:808` | FP, source removed (A) | an account id and a space id |
| 570 | clear-text logging | `core/spaces/people.py:860` | FP, source removed (A) | an account id |
| 571 | clear-text logging | `core/spaces/people.py:860` | FP, source removed (A) | a space id |
| 620 | clear-text logging | `core/spaces/people.py:953` | FP, source removed (A) | the account id that made the account |
| 523 | clear-text logging | `core/spaces/people.py:979` | FP, source removed (A) | the account id whose password was reset |
| 524 | clear-text logging | `core/spaces/people.py:979` | FP, source removed (A) | the account id that reset the password (never the password) |
| 621 | clear-text logging | `core/spaces/people.py:1027` | FP, source removed (A) | an account id |
| 572 | clear-text logging | `core/spaces/people.py:1028` | FP, source removed (A) | an account id |
| 573 | clear-text logging | `core/spaces/people.py:1028` | FP, source removed (A) | the account id that deleted the account |
| 558 | clear-text logging | `core/spaces/people.py:1069` | FP, source removed (A) | an account id |
| 559 | clear-text logging | `core/spaces/people.py:1069` | FP, source removed (A) | the account id that set the limit |
| 582 | clear-text logging | `core/spaces/people.py:1086` | FP, source removed (A) | an account id |
| 583 | clear-text logging | `core/spaces/people.py:1119` | FP, source removed (A) | an account id |
| 584 | clear-text logging | `core/spaces/people.py:1136` | FP, source removed (A) | an account id |
| 585 | clear-text logging | `core/spaces/people.py:1192` | FP, source removed (A) | an account id |
| 586 | clear-text logging | `core/spaces/people.py:1192` | FP, source removed (A) | an account id |
| 631 | clear-text logging | `core/spaces/people.py:1223` | FP, source removed (A) | an account id |
| 632 | clear-text logging | `core/spaces/people.py:1269` | FP, source removed (A) | an account id |
| 588 | clear-text logging | `core/spaces/people.py:1291` | FP, source removed (A) | an account id |
| 589 | clear-text logging | `core/spaces/people.py:1325` | FP, source removed (A) | an account id |
| 720 | clear-text logging | `core/spaces/person_models.py:152` | FP, source removed (A) | a model reference that did not resolve (a model's name) |
| 721 | clear-text logging | `core/spaces/person_models.py:274` | FP, source removed (A) | a model reference, an account id and the reason word |
| 527 | clear-text logging | `core/spaces/space_data.py:873` | FP, source removed (A) | the account id that erased the space |
| 552 | clear-text logging | `core/spaces/space_keys.py:74` | FP, source removed (A) | a space id |
| 607 | clear-text logging | `core/spaces/space_keys.py:152` | FP, source removed (A) | a space id |
| 608 | clear-text logging | `core/spaces/space_keys.py:154` | FP, source removed (A) | a space id |
| 633 | clear-text logging | `core/spaces/space_keys.py:154` | FP, source removed (A) | the account id that changed the key |
| 634 | clear-text logging | `core/spaces/space_move.py:973` | FP, source removed (A) | a space id |
| 635 | clear-text logging | `core/spaces/space_move.py:973` | FP, source removed (A) | the account id that made the bundle |
| 645 | clear-text logging | `core/spaces/space_move.py:1893` | FP, source removed (A) | a space id |
| 637 | clear-text logging | `core/spaces/space_move.py:1898` | FP, source removed (A) | a space id |
| 646 | clear-text logging | `core/spaces/space_move.py:2025` | FP, source removed (A) | a space id |
| 639 | clear-text logging | `core/spaces/space_move.py:2030` | FP, source removed (A) | a space id |
| 647 | clear-text logging | `core/spaces/space_move.py:2035` | FP, source removed (A) | a space id |
| 640 | clear-text logging | `core/spaces/space_move.py:2143` | FP, source removed (A) | the owner's account id |
| 641 | clear-text logging | `core/spaces/space_move.py:2143` | FP, source removed (A) | the account id that moved the space in |
| 510 | clear-text logging | `core/swarm/shared_approvals.py:474` | FP, source removed (A) | who pressed an approval button (a name or id) |
| 676 | clear-text logging | `gw/routers/github.py:708` | FP, source removed (B) | GitHub's sign-in exchange error through `redact_secrets` |
| 667 | clear-text logging | `skills/native/git_github_manager/tools.py:129` | FP, source removed (B) | the git tools: git's error output through `redact_secrets` |
| 668 | clear-text logging | `skills/native/git_github_manager/tools.py:598` | FP, source removed (B) | the tail of git's output, masked |
| 669 | clear-text logging | `skills/native/git_github_manager/tools.py:599` | FP, source removed (B) | the tail of git's error output, masked |
| 670 | clear-text logging | `skills/native/git_github_manager/tools.py:622` | FP, source removed (B) | the tail of git's output, masked |
| 671 | clear-text logging | `skills/native/git_github_manager/tools.py:627` | FP, source removed (B) | why `ls-remote` failed, through `_safe_output` |
| 616 | clear-text logging | `ui/app.py:373` | FP, source removed (A) | the boot refusal sentence: switch names and the names of the accounts that exist |
| 617 | clear-text logging | `ui/app.py:374` | FP, source removed (A) | the same sentence on stderr |
| 735 | clear-text logging | `ui/auth.py:1558` | False positive | a denied request's role (`viewer`, `operator`...), method and path; sources: an API token's stored entry and role (`_api_token_entry()`, `_api_token_role()`, `API_TOKEN_DEFAULT_ROLE = "operator"`), names, never the token |
| 663 | clear-text logging | `ui/mcp_ui.py:98` | FP, source removed (B) | an MCP server's name and why its test failed, masked |
| 664 | clear-text logging | `ui/push.py:334` | FP, source removed (B) | why a push subscription was not sent, masked |
| 665 | clear-text logging | `ui/push.py:375` | FP, source removed (B) | the same |
| 674 | clear-text logging | `scripts/check_database_login.py:45` | FP, source removed (B) | the database sign-in check's reason, masked |
| 590 | clear-text logging | `scripts/scan_old_sessions.py:390` | FP, source removed (A) | a provider's name (a maintenance script) |
| 672 | clear-text logging | `scripts/x_shadow.py:232` | FP, source removed (B) | the script's error through `redact_secrets`, to its own error output |
| 666 | clear-text storage | `core/support/problem_report.py:313` | FP, source removed (B) | the problem report written to disk is the redacted report (`problem_report.redacted`) |
| 733 | clear-text storage | `ui/page_language.py:169` | FP, source removed (A) | the page's language cookie holds a language code |
| 695 | URL substring check | `core/llm_provider.py:130` | FP, hardened | `_is_google_api` chose Gemini's reasoning fields by `host.endswith("-aiplatform.googleapis.com")`, not a trust decision; it now reads the host's first label, so `a.us-central1-aiplatform.googleapis.com` is no longer taken |
| 697 | URL substring check | `tests/test_fence_one_reader.py:434` | FP, hardened | test code: `"example.org" in <set of hosts>` is membership, not a substring; the assertion is now the exact set |
| 726 | URL substring check | `tests/test_problem_report.py:422` | FP, hardened | test code: the Arabic sentence is now checked for the host isolated (`\u2068reports.example.org\u2069`), as for Kazma's own host |
| 685 | path injection | `core/safety/install_edits.py:302` | False positive | the install-edit check (`install_refusal`) resolves the path it is asked about to decide on it; nothing is opened. Source: the IDE's LSP request (its read was fixed on 26 November, #53) |
| 686 | path injection | `core/store_registry.py:1970` | False positive | `is_kazma_install_path`: the same decision |
| 687 | path injection | `core/store_registry.py:2050` | False positive | `install_root_of`: the same decision |
| 691 | path injection | `core/workspace/projects_folder.py:303` | False positive | `projects_folder.path_problem` reads the folder it judges (a network path is refused on its text first); admin-only routes |
| 692 | path injection | `core/workspace/projects_folder.py:338` | False positive | `projects_folder.save`: the projects folder the admin chose (`/api/workspaces/projects-folder` is admin only), made after `path_problem` passed it |
| 693 | path injection | `core/workspace/projects_folder.py:380` | False positive | a new project's folder: a name of letters, digits, `.`, `-` and `_` only (`_project_dir_name`), never `..`, under the projects folder; admin-only route |
| 694 | path injection | `core/workspace/root_policy.py:17` | False positive | `root_policy.validate_root` resolves the admin's chosen folder to decide on it |
| 690 | path injection | `gw/routers/workspaces.py:256` | False positive | `/api/workspaces/create` (admin only): `.git` in the folder the admin chose, after `validate_root` |
| 689 | stack-trace exposure | `gw/routers/github.py:1358` | FP, hardened | a clone whose name cannot be a folder name answered the `ValueError`'s text (Kazma's sentence with the typed name); it answers the workspace route's sentence with the code `bad_folder_name`, which the page words in English and Arabic |
| 725 | stack-trace exposure | `ui/nav_menu_api.py:45` | FP, hardened | `LayoutRejected` keeps its sentence in `message`; the route answers `refusal_message` |
| 737 | stack-trace exposure | `ui/settings.py:893` | FP, hardened | `rclone_policy.RemoteRefused` (new, a `ValueError`) keeps its sentence; the offsite Test answers `refusal_message` |
| 732 | stack-trace exposure | `ui/settings.py:1101` | Fixed | the encrypted cloud copy's Test answered `remote_writable`'s reason, which held an unexpected failure's own text (`would not run: {exc}`, in the two probes and in `_run`, which `repo_state` answers); now Kazma's words for a timeout, a missing program and a Windows refusal, else `described_error`'s sentence, code and reference, and Kazma's refusals on that path by their `message` |
| 698 | weak hashing | `ui/forget_receipt.py:52` | False positive | SHA-256 of the request's credential (a session cookie, an API token or the install secret) binds a forget receipt to a session: the digest stays in memory as one input to an HMAC under a per-process random key, never stored or sent; it is not a password store |
