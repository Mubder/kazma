<!-- AGENTS.md, piece 15i-forget. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**I. The user decides what is kept (U1, 2026-09-27, `memory/forget.py`).**
"Nothing lost" (F) guards against accidents; a user who takes a memory back
has decided otherwise, and every path that rebuilds memory must respect it.
- **Forgetting is a tombstone, never a delete.** The chat store still holds
  the conversation: a deleted episode would be re-created by turn reconcile,
  and one with its text gone looks erased to recovery. `forget_episode`
  empties question, answer and summary (`''`, never NULL -- NULL is what
  `rehydrate.ERASED_SQL` treats as erased, and it excludes tier `forgotten`
  too), drops the vector, sets tier `forgotten` (not in `RECALLABLE_TIERS`,
  no tier rule moves it), and does it to EVERY copy of the turn (the live
  write and reconcile use different keys of the chat).
- **The forget ledger** (`memory_forgotten`: tenant, chat key, turn number,
  question hash; turn 0 with no hash = the whole chat) is written under
  every key of the chat (`chat_keys`: session id and thread id, from the chat
  store). `dual_write.mirror_episode` asks it FIRST (`refuses_write`) -- it
  embeds, upserts the remote index and mirrors to Postgres even when its
  insert is ignored -- and so do the swarm bridge and the legacy restore.
  It asks under every id the chat has WHEN IT WRITES (2026-10-02): a web
  chat's thread id is saved with its first message, so a chat kept out
  before that has its row under the session id alone, and turn reconcile
  writes under the thread id; a test chat on live reached memory that way.
  Every product site that inserts an episode is declared in
  `tests/test_memory_forget.py`, and the live writers must ask the ledger.
- The facts a forgotten turn produced (`source_session`/`source_turn`) are
  invalidated and lose their subject, predicate, value, vector and every
  metadata field but where they came from (`forget._EMPTIED_FACT_COLUMNS`,
  `embedding = NULL`; an operator edit's `previous` goes with it; archived
  copies alike, `_scrub_archived_rows`). Subject and predicate were kept
  until 2026-11-21 (the memory framework audit's F5, part D: a forgotten
  "Sara was diagnosed with ..." read `sara` / `diagnosed_with` and the index
  answered "diagnosed"); `forget.finish_old_tombstones` empties older ones on
  the convergence pass. A forget cut short (`invalidate_belief` commits as
  it goes) is finished by asking again. The Postgres mirror gets the
  tombstones; the remote vector index loses the turn's AND its facts'
  vectors. Gate: `tests/test_forget_means_gone.py` (the word planted in a
  fact's subject, predicate and value; every kind of forget; restores;
  Arabic in two spellings; today's scrub, a case-only fold, an entry
  without ids or keys, and the old journal loop as negative controls).
- **Every copy is on one list** (`memory/memory_stores.py`, Memory audit
  M01, 2026-10-13): each table of `memory_state.db` and `memory_ops.db`,
  and each store outside them, with what Forget does there, its export
  section or why it has none, its retention and its bound. Forget reached
  the episode and the fact's value column only: the value stayed in the
  fact's vector and edit history, `beliefs_archive` (Hygiene and the
  180-day sweep), `memory_audit_log` (now redacted to a hash, the event
  kept), a queued turn's payload, the legacy tables, the full-text index
  segments (`purge_search_index`: FTS5 keeps a deleted row's words until a
  merge, and a merge on one level below the top keeps them too, so it
  goes through `db/fts5_purge.purge_deleted_rows`, §24 G) and
  `unified_items`, a copy of every fact and Knowledge chunk with
  no delete path that federated search served -- retired, dropped by
  `ensure_ops_schema`. A tool record keeps argument NAMES, never values
  (`procedural.strip_argument_values` rewrites older ones). What Forget
  cannot reach is the erasure horizon (`ERASURE_HORIZON`: backups, restic,
  exports, the pre-rebuild copy, freed SQLite pages, the Postgres dumps and
  WAL archive, Neo4j's transaction logs, migration bundles, the backup
  folder copy), said in the Forget dialog and the guide. Gates: `tests/test_memory_store_registry.py` (one
  word planted through every writer, forget, every column of every table of
  both databases read for it -- the forget of the day before and the
  missing purge as negative controls; every table declared, a planted one
  fails), `tests/test_memory_forget_witnesses.py` (the audit's witnesses,
  inverted).
- **A forget by text forgets the exact form; the person sees every other
  one** (`memory/mention_match.py`, `memory/forget_by_text.py`; the recall
  fixes' stage 2 reviews and xhigh review, 2026-12-02). It matched the
  search fold's text as a substring ("forget سارة" forgot every "خسارة"),
  then forgot every prefixed form by default: "سام" took "بسام" and "وسام",
  "ريم" "كريم", "أمل" "بشكل كامل", "دينا" "لدينا اجتماع", "علي" "لعلي أشوفك
  بكرة", "حسن" "لحسن الحظ", "عمر" "توفي بعمر ثمانين"; "Will" took "I will
  go" -- for good. Now:
  - **The exact form alone by default** (`Form.default`): the words as
    written, marks and the stretch aside; a bare alef stands for a hamza
    alef, and two different hamza forms are two forms ("آمل", I hope, is a
    spelling of "أمل"; `mention_match.same_letters`); a needle typed with a
    bare alef is the one hamza spelling memory holds, and when memory holds
    two each is a form of its own (`forget_by_text._settle_alefs`). Every
    other form is listed with its kind (`mention_match.KINDS`): a prefix,
    the article added or dropped ("للعنود", "للكويت": the "ل" drops the
    alef), another spelling (ى/ي, the Persian ya "علی", ة/ه, Latin accents
    "Jose"), joined or apart ("عبدالله"), another case class ("will" beside
    "Will"; a capital mid-sentence -- a name, a codeword -- is one class,
    "ZORBLAXQUINT" and "Zorblaxquint" alike), a capital that only starts a
    sentence in prose ("^Will": read as the class of case the rest of memory
    writes the word in, a form of its own only when memory writes both --
    `forget_by_text._settle_starts`), a handle or digits ("@omar_99",
    "Omar2"), an id holding it among other words (keyed by a hash of the id
    salted with the space, `mention_match.id_key`, never the slug; a card
    reads it by the needle's words alone, "omar_…", `Needle.label`), the name
    in the
    other alphabet (the name table only: `name_alphabets.forget_spellings`,
    read with forget's own fold, never the search fold). Case separates
    forms only of a word of letters: "BLUE-HERON-42" is no word.
  - **Names and ids match exactly**: an id is the exact form when its
    words are the needle's, case aside; anything else is a form of its own.
    There is no list of "other words" (a closed one kept "علي" while
    "Ali" was forgotten; a shipped frequency list would mix a share-alike
    licence into the MIT package, the main session's call): every form,
    the exact one included, shows up to three examples, each from another
    memory and first from different neighbouring words
    (`forget_by_text.EXAMPLES`, `_pick`), so "بشكل كامل" and "اتصل علي" read
    as what they are before anything is approved.
  - **One scan, every column** (`forget_by_text.scan`): each store's rows
    that may hold a form (`kazma_maybe`), then every column of each read in
    Python -- SQLite's `OR` stopped at the first column that matched, and a
    form only a later column held was never seen. `Needle.maybe` reads a
    text once with `mention_match.look_text` (`_loose_text`: `loose`'s steps
    over the whole text, held to `loose` for every character there is) and
    asks a form's pattern only where the text holds each of its `parts`
    (2026-12; the same answers, fifty times faster on a long turn;
    `tests/test_forgotten_name_said_in_any_spelling.py`). Lessons are read without
    the legacy migration (`self_improvement.lesson_items`; a write on a read
    path), and forgotten by id (`forget_lessons`).
  - **The card holds references, never text** (H3): each form with its
    kind, count (a kept form's: what it alone would add), ✓/○, and opaque
    references (`[store, rowid, hash of the id, column, start, end]`, the
    row checked when read); the web renders the examples when the card is
    shown (`forget_by_text.render_examples` through
    `/api/pending-approvals`, both codes), in the card's own space and for
    its asker alone, so the approval record and the checkpoint's interrupt
    keep no memory's words. A chat app's card lists forms and counts only
    and says the examples are on the web card: a message there is a copy
    Kazma cannot take back. Both copies are declared (`memory_stores`: the
    forget-by-text approval cards, and `ERASURE_HORIZON`). **Every chosen
    form is listed, never cut** ("none now" included); kept forms fill the
    card to twelve and the rest are counted. A chat app's card that cannot
    list every chosen form within its message says so and offers no
    approve, and an approve typed there is refused
    (`card_notes.forget_card_fits`, `agent_handler.hitl._forget_card_refusal`):
    the web card lists them all. The card says each memory forgotten takes
    its message's facts. A forget card is its asker's: neither N21's admin
    nor N4's approvers answer it (`approvals._own_memory`).
  - **What ran is what the card showed** (H4): the note's fingerprint
    (`forget_by_text.fingerprint`: the chosen forms and every row they
    reach, `fp:`, early in the payload as `forget_fp`) rides the resume
    from the pending card (`commitment.resume`, never the answer). On
    resume the worker makes the card again and asks again when it changed
    (`graph_tool_worker._forget_changed`, three times at most); the
    approved fingerprint reaches the tool through `forget.APPROVED_FORGET`,
    beside `call_authority`, never a model argument; `forget_mentions`
    checks it against a fresh scan before the journal and raises
    `RefusedBeforeEffect` when it differs, then forgets by the ids found. A
    call with no approved card forgets nothing.
  - **A forgotten fact is not learned again from a kept turn**: each
    forgotten fact's turn gets a keep-out of the chosen forms that reached it
    (`memory_fact_keepouts`: chat key, turn, the turn's question hash, and a
    mark of each form -- an id's salted hash, or the number and hash of a
    text form's words, `forget_by_text.form_mark`; under every key of its
    chat, journaled, a fork inherits it). `mutate_belief` asks it first
    (`forget.fact_kept_out`): any fact from that turn holding a chosen form,
    in its subject, name or value, is not written; a turn number an undo
    reused holds another question and is another turn. The turn itself stays when it holds the words
    in a form not chosen. **Never a row of the forget ledger**: every reader
    of that one takes a row for a forgotten turn, and the convergence
    emptied the kept turn's other facts (the xhigh review's High 1). Every
    reader of the ledger and of the keep-outs is declared in the gate, read
    from source.
  - **Every approval surface shows the forms, or refuses** (the xhigh
    recheck, 2026-12-03: the terminal UI, `kazma ask` and ACP approved a
    forget card showing the word alone, and a batch card's arguments name
    only the tools). The web chat, the chat apps, the terminal UI, `kazma
    ask` and ACP render the card's notes (the header names the text;
    `card_notes.forget_card_fits` on each) and say what they showed
    (`card_notes.forget_shown`); the fingerprint reaches the resume only
    from that (`commitment.resume` `shown_forget`), so the graph asks again
    when it is missing; the approve route and the ask resume refuse an
    approval that did not show it (`card_notes.forget_not_shown`).
    `forget_shown` reports a fingerprint only where a forget note of that
    call draws it (`card_notes.forget_note_fingerprints`; the high review's
    L4). On the web no client names a fingerprint (the high review, M1: any
    signed-in client of the asker copied them from the pending list and
    approved): the pending list issues a receipt where it delivers the forms
    and examples (`kazma_ui.forget_receipt`: an HMAC, under a key the
    process never writes, of the chat, the card's calls and fingerprints and
    a digest of the session's credential), no pending item carries a
    fingerprint, and `/api/approve` takes them from a receipt that matches
    the live card, the chat and the session alone (`shown_by_receipt`). A
    receipt proves the forms were delivered to that session, not that a
    person read them; a card whose examples could not be read gets none.
    The chat card's Approve waits for the receipt.
    - Refused, the card stays pending: it is rebuilt with a new receipt, and
      the turn is paused again.
    - It is never stamped "error", which the server's "pending" cannot undo
      (the recheck's Medium).
    - It is never frozen at "Sending decision..." when the answer's view is
      not interactive (the registry unread, or its kill-switch on). The card
      is then rebuilt from its part as pending (the xhigh review's L2).
    - A receipt sent that does not match the card now (the card was
      refreshed, a restart made a new key, or the receipt was another
      session's) is refused apart, as `forget_receipt_stale`: check the forms
      here and approve again (L3). The refused receipt is dropped with the
      refusal.
    Every surface that carries a card carries its notes, their language and
    the jail note:
    - `card_notes.card_fields`: the live chat frame, the pending list and its
      checkpoint fallback;
    - on the page, `kazmaCardFields` (agentStore.js) at every site that
      writes a card: the socket's two pause frames, the recovered card and
      `_payloadFromGate`.
    The live frame and those sites copied a fixed set of fields, so a forget
    card drew no form and every approval of it was refused (found by
    `tests/e2e/test_forget_card_stale_receipt.py`). Gates: every builder that
    names who answers a card (`card_who`) carries `card_fields` of that card,
    and every page site that writes a card's payload carries
    `kazmaCardFields`.
    The chat store and the turn journal keep each note as a reference
    (`card_notes.cards_for_storage`): its code, and a forget's call and
    fingerprint.
    - The chat store writes it where it writes any chat
      (`SessionManager._upsert_db`, and its spool).
    - The journal keeps it after the gate view's stamp, so the views' payloads
      hold no form either (the recheck of 6431a0629).
    - A forget's forms and a repository's settings stay in the gate registry
      alone, which `memory_stores` declares. The chat kept a third copy of the
      forms that no forget reached (the xhigh review's section 15 I Low).
    - Chats written before were rewritten once
      (`session_manager._rewrite_card_notes`; the chat store alone writes
      chats, `test_chat_saves_go_through_the_spool`). The past-chat search
      reads a chat's whole stored text, so it found the forms there. Nothing
      else reads a card from the chat store: `outside_source` and
      `turn_reconcile` read tool and memory parts, and `history_import`
      reads other assistants' exports.
    - How the rewrite runs (the recheck of 2081c77fa; gates
      `tests/test_chat_card_notes_rewrite.py` and, armed on Postgres,
      `tests/test_pg_armed_flows.py`):
      - It reads a batch of 200 past the last key (rowid; tenant and chat on
        Postgres, through `install_statements`: every space's chats). It
        writes a row only if the row still holds what was read, and it
        counts only what a write changed (`RETURNING` on Postgres).
      - It never touches a chat in hand. Replacing one under the store's
        lock but not the chat's dropped a reply written meanwhile. The next
        save of a chat stores references.
      - The start (`store_card_notes_at_start`) runs it off the loop,
        through the chat store only when this process built it. Otherwise
        it runs on a connection of its own, so a server nobody opened a chat
        on builds no store. `get_session_manager` builds the store once,
        under a module lock.
      - A database that is away is a WARNING and no try. A failure is tried
        three times, a minute apart, then alerted
        ("chat.card_notes_unrewritten" in the catalog). A store closing
        mid-pass stops it, said, with no mark.
      - The store's own mark ends it: the SQLite chat file's `user_version`
        (`CARD_NOTES_VERSION`, declared in `store_registry.STORES`), and on
        Postgres the settings row `CARD_NOTES_KEY` in the same database.
        A restored file or dump brings back its own "not yet", so the
        rewrite runs again. A mark in the data dir survived a restore, and
        a sample of the newest chats could miss older ones for good (the
        recheck of f14852a7d). The old data-dir file is removed at a start.
      - A writer that brings chat rows in keeps the mark honest (the
        recheck of aa691b366; `CHAT_ROW_WRITERS` in
        `tests/test_chat_card_notes_rewrite.py`, with a control):
        - `scripts/migrate_sqlite_to_postgres.py` clears the Postgres row
          unless the file's `user_version` says its notes are references.
          It is cleared first, in the chats' own transaction: cleared after
          their commit, a stop in between left whole notes under the mark
          (the recheck of 25b85517d; the statements' order is tested).
        - A space brought in stores each chat's and spooled save's notes as
          references (`space_move._ON_ARRIVAL`, `chat_rows_as_references`).
        - The gate reads the SQLite chat table and the spool too
          (`sessions`, `spool`; the recheck of 25b85517d). The spool is
          given a chat as stored. The chat apps' routing table, also named
          `sessions`, holds no messages.
      - A chat that holds a card's notes and does not read as JSON was kept
        in silence (the recheck of 25b85517d), then alerted at every start
        for good: the store stayed unmarked (the recheck of 7edff6f32).
        - The rewrite says each one (a WARNING) and counts it. It records
          them beside the mark by space and chat id
          (`card_notes.CHAT_NOTES_UNREADABLE_KEY`, an install setting) and
          marks the store as done but for them.
        - Each is alerted once ("chat.card_notes_unrewritten",
          `card_notes.note_unreadable_chats`). The alert names the chats
          and says what to do: the chat opens empty, so delete it from the
          chat list, or restore it from a backup made before it broke.
        - A start that reads the store again (a restore cleared its mark)
          alerts only a chat not recorded before. One that finds none
          clears the record.
        - A space import that brings one in says it, records and alerts
          it, chat row or spooled save alike; a chat file also loses its
          `user_version` in the same transaction.
      - A forget never reaches a data fence's own wording: the preamble
        says "colleague" and "administrator", and a forget of "colleague"
        reached every turn that pasted a page (`mention_match`, through
        `prompt_fence.without_fence_wording`).
        - Only Kazma's exact layout is a fence (`prompt_fence.fence_spans`):
          the opening line, one of the preambles and the BEGIN line,
          through the END line and closing tag. A tag a person typed, or
          an answer quoting one, read loosely as a fence and hid every word
          after it from a forget (the recheck of 25b85517d's High).
        - It is the one reader of a fence (section 35; the recheck of
          7edff6f32). `outside_fences`, `holds_fence`, `observation_text`,
          the gateway's transcript strip (`prompt_fence.without_fences`)
          and the Soul cut (`prompt_fence.whole_fences`) read through it;
          they kept loose copies, and a typed tag hid a person's words
          there. No other module reads a fence's markers.
        - Both preambles a stored fence may hold are written out in the
          gate: the July 2026 one (before 2026-09-12) and today's. Planted
          away, every test passed.
        - A fence cut off by a bounded read is one. Past its BEGIN line it
          holds what follows. Inside its head, at any offset, it holds
          nothing and runs to the end of the text, or through the line of
          the mark the read wrote there. The marks are read from the
          writers in the source (`prompt_fence._CUT_MARK_RE`): the tool
          result bound, code_exec, the swarm, file_read, the sandbox,
          research, Time Travel, a card, the git tools, a mail.
        - Linear: an opening is read where it stands (40,000 typed opening
          lines took 4 s).
        - Blanked wording keeps its line breaks: the first word after a
          BEGIN line still starts a line, so a form keeps its kind.
        - Gates (`tests/test_memory_excerpt_quotation.py`): typed and
          quoted tags in EN and AR, and a property over drawn tag-like text
          and fences of either preamble (the person's words around it are
          always found). `tests/test_fence_one_reader.py`: the reader
          against an independent reference, linear time, both preambles,
          every cut of each head with each writer's mark, every reader in
          both directions, and no module but `prompt_fence` reading a
          fence; each with a control.
    The frame sent live carries the notes whole: a card shows its notes now,
    never only after a second request (section 7; the recheck's Medium). A
    card that holds references -- a reload, a replay, a recovered card --
    draws them from the pending list. Until they are drawn its Approve waits,
    and when they cannot be drawn it stays disabled and the card says why,
    whatever the note's kind. A settled card in the history looks nothing up.
    The approvals panel draws no
    forms, offers Deny alone on a forget card and says to answer it in the
    chat, and a refused forget is said, never read as answered (L3). Gate:
    `tests/test_forget_card_every_surface.py` (every resume site read from
    source passes what its surface reported showing -- `forget_shown`,
    `shown_by_receipt` or a decision's `forget_shown` -- or only denies; the
    card's own `forget_fingerprints`, the old bug, planted as the control; the
    route through a TestClient: refused without the receipt or with another
    session's, nothing claimed, resumed with it).
  - **A shared space** (N32): someone who does not own it forgets only
    their own messages and the facts filed under them or said by them; the
    card says so.
  - **Three letters or digits, read loosely, in either language**
    (`forget.mention_too_short`): "عمر", "Ali", "Sam"; "فِي" is two.
  Gate: `tests/test_forget_means_gone.py` (the review's probes both ways,
  every missed form, a name and its fact alike in both languages, a
  generated EN/AR table, the card on every surface with no memory's words,
  the fingerprint and the asking again, one scan and no write, the search
  fold raising while a forget reads with the readers enumerated from
  source; negative controls: a substring forget, a stale approval run, a
  first-match read, the keep-out missing, a reader of the search fold).
- **Forget converges, and a restore does not undo it** (Memory audits
  M08/M10, 2026-10-13; `memory/forget_journal.py`). Every forget, keep-out,
  "remember again" and summary forget is appended to the forget journal
  (`<data dir>/memory_forget_journal.db`, its own file) BEFORE it changes
  anything -- a forget by text (`mentions`) and a turn kept out
  (`keep_turn_out`, a `turn` entry naming no memory) too since 2026-11-21 --
  and an entry of a chat records the chat's keys (`keys_detail`; a replay
  reads them with `entry_keys`: a chat forgotten and then deleted came back
  under its other key, since the store no longer named it); a summary
  forget or a forget by text records each forgotten PROJECT roll-up's parts
  (`project_parts`, never a month's), and older entries are filled from the
  rows once a process while they hold them (`backfill_project_parts`), so a
  restore that loses a project's row still knows it (§15 J; W6 step 5's
  follow-up reviews); the memory
  database records what it applied
  (`memory_forget_applied`, inside it, so a restored older copy lacks the
  marks of later forgets). `forget_episode` runs EVERY step every time (the
  "already" path finished the facts only; summaries stayed active) and
  marks its entry applied only after the last one. The maintenance entry
  "forget convergence" (first of the memory sweeps, and at boot) applies
  pending entries in order; one that fails stays pending with every later
  entry of the same chat (a keep-out then "remember" must keep their order),
  and other chats' entries go on (it stopped at the first failure); memory
  health's "Forgets applied" check (`forget_journal.health`) warns when one
  fails or waits past a pass. It enforces the ledger on stored rows
  (`forget.enforce_ledger`: a forgotten turn's copy, a row written into a
  kept-out chat after the keep-out, a chat's past forgotten in the last day,
  an active summary from a forgotten turn) and retries remote deletes that
  failed (`forget_remote_pending`, also in the journal file). The writer's
  ledger check and insert are one `BEGIN IMMEDIATE`, and it pushes the row
  as it is now to the mirror and the remote index, never its arguments.
  **One pass applies every pending entry, and no older copy of the journal
  takes back a newer one** (2026-12): `apply_pending` tried 200 a pass, so a
  restored copy answered with what the user had taken back for a 15-minute
  pass per 200 forgets, and a universal restore or a migration import put
  the backup's or bundle's journal in place, without every forget made since
  -- the memory restored with it held those turns whole, and nothing said
  so. Both now keep in the older journal what the one in place holds beyond
  it (`forget_journal.keep_later_forgets`, asked through `backup.newer_kept`
  for every store `store_registry` marks `newer_kept`), in order and with
  their numbers when the copy is the journal's own beginning; the restore's
  step "newer entries kept" and the import's report say how many, and a
  journal that cannot be kept fails the restore and installs nothing in the
  import. Gate: `tests/test_forget_journal_outlives_restores.py` (EN/AR
  turns; the old pass limit, restore and import as negative controls; the
  registry and the keepers both ways; every path that lays out or swaps
  stores asks the keeper).
  Recovery and `scripts/scan_old_sessions.py` ask the ledger. The scan files
  a chat's facts in the chat's own space, under its speaker (2026-11-25: it
  put every space's under one `--tenant-id`, the owner's): the chats through
  `chat_history.sessions_changed_since`, a saved step by its thread's record,
  each turn bound as the live extraction binds it (a person who left gives
  none); gate `tests/test_scan_old_sessions_spaces.py`. A tombstone
  keeps a note's chat and turn (provenance, not content). The restore drill
  reports the forgets a backup would replay. Gate:
  `tests/test_memory_forget_converges.py` (a fault after each of ten steps,
  then one pass -> the M01 completeness scan passes; without the pass each
  leaves something; the three L05 witnesses inverted; a keep-out racing the
  writer on another thread; a pre-forget copy restored -> forgotten again,
  reconcile does not rebuild; negative control without the replay; only the
  forget code may pass `journal=False`).
- **A turn number the ledger holds may be a newer turn's** (2026-11-24).
  After an undo the chat's next turn has the same number, and the pass took
  every fact and given day of a ledgered number: what was said instead was
  forgotten within 15 minutes. `forget._ledger_until` says how far the
  ledger's word reaches: what was written by the time of the forget, and --
  while no other question is remembered under that number -- what was stated
  by then and written after it (a fact pass that had read the turn, AUD-010).
  `enforce_ledger`'s facts, `_ledgered_days` and a forget asked again of a
  ledgered turn (`_forget_turn`: the facts, archived copies, notes, days and
  changes) keep to it; `replay_rewind` binds `_TAKEN_BEFORE` as before. Gate:
  `tests/test_memory_undo_reuses_the_turn_number.py` (EN/AR, the real rewind;
  the pass by the number as the negative control).
- **A turn is named by its question, never by its number alone** (2026-12).
  A turn number counts the user messages of the list a writer holds: the
  live writer counts the graph's state (trimmed, a continue message added,
  a chat app's message of a file alone kept), turn reconcile the stored
  chat, so one turn had two numbers and a number repeated in one chat. So:
  - one key for "the same turn" (`limits.turn_key` / `question_key`): the
    user's own words outside data fences and attachment stubs
    (`own_words.message_words`); a web turn with a file held the fenced text
    live and the stub in the chat store, and reconcile wrote an unstamped
    second copy a forget did not name. Reconcile stamps a stored message
    with a file stub `file` (`outside_source.turn_sources`).
    `forget.question_shas` also names the key of a row from before;
    compare a ledger hash only with `forget._names_question` / `held_question`;
  - `refuses_write` refuses a forgotten question under ANY number of the
    chat; with `asked` (how many times the chat asked it: the live writer
    counts its conversation, reconcile the stored chat) it writes while
    memory and the ledger hold fewer of it than that, so a question asked
    again after its forget is remembered. Reconcile counts ledgered turns
    as held (`_in_memory`);
  - a fact, a note and a day's source keep their turn's question hash
    (`forget.TURN_SHA`, from `mutate_belief(source_question=)`, else the
    newest memory of the number); a forget of one turn spares the facts,
    archived facts, notes, changes and remote vectors of the OTHER
    remembered turns of its number (`_SPARED`: a row stamped with one of
    their questions stays; any other row of the number goes, so a stamp
    that names no remembered turn fails closed), and "forget where this
    came from" takes only the turn that told the fact: two turns numbered 9
    lost each other's facts. A row from before has no hash and goes by its
    number.
  This is the rule for a turn from before ids (below). Gates:
  `tests/test_forget_one_turn_one_name.py` (each probe EN/AR, the count, a
  row from before), `tests/test_forget_turn_identity_gates.py` (no hash
  compared by one key; every take of one turn keeps to its question; each
  with today's code as the control).
- **A turn has an id, and memory and forgetting key on it** (2026-12;
  `agent/turn_identity.py`). The question rule above
  still lost a turn asked twice (the ledger counted questions, so reconcile
  wrote the forgotten one back), took the facts of another turn of the same
  number AND words, refused a later turn asking a forgotten question, and a
  restore brought back a forgotten chat's turns the copy never held. Now:
  - **Minted once, where a message is accepted.** The web chat and voice
    mint it (the reply row's `turn_id` is the same value) and stamp their
    stored user row and the graph's message; `task_driver.drive_turn`, the
    one function that runs the graph, names any new turn that reaches it
    without one (`open_turn`: a chat app, the CLI, A2A, a scheduled task).
    It is `turn_uid` everywhere: the user message dict, the `turn_uid`
    state field (`respond_node` puts it on `_post_turn_memory`), the stored
    user row (the gateway's rows take it from the state's messages,
    `_convert_messages_to_dicts`; the history, the trim's skeleton and the
    web's hydrate keep it). Never `turn_id` (the reply row's and a log
    line's). It never reaches a model: `llm_provider._chat_payload` strips
    it (`without_uids`); Anthropic and Bedrock rebuild each message.
  - **Every memory row of the turn carries it**: the episode
    (`metadata.turn_uid`, and in its id: two turns of one number and words
    were one id), facts (`mutate_belief(source_turn_uid=)`, also on their
    `closed_by` and day sources), changes (`memory_changes.source_turn_uid`
    and the new fact's), the memory tools' notes and facts (`_turn_uid`, the
    newest user message with one), lessons (`source.turn_uid`), the deep
    pass and reconcile's facts (from the episode), the queue's payload, a
    tombstone and a forgotten fact's provenance. A Time Travel step holds it
    in its state: a forget deletes every step holding the id too.
  - **The ledger keys on it**: `memory_forgotten.turn_uid`, in its primary
    key (`schema_v2._ledger_keyed_by_turn_uid` rebuilt an older ledger
    once, rows kept with `''`). `refuses_write(turn_uid=)` refuses a turn
    with an id by its id alone; one without (a stored row from before ids)
    by the question rule against every row. Every writer of a ledger row
    names the id: `forget_episode` (from the memory), `keep_turn_out` (the
    running turn's), `set_chat_remembered` (each stored turn kept out),
    `inherit_ledger` (a fork keeps the source's ids), a rewind (the old
    state's messages), the journal and its replay (`Entry.turn_uid`).
  - **A forget of a turn with an id takes by it alone** (`_OF_TURN`): its
    memories, facts, archived facts, notes, changes, days, lessons and
    remote vectors, whatever number each was written under, and nothing of
    another turn; a take by number (a turn from before ids) leaves every
    row that has an id (`_NO_UID_SQL`). `enforce_ledger` joins ids to ids,
    and numbers and questions to rows with none.
  - **Turn reconcile**: a stored turn with an id is in memory when memory or
    the ledger holds the id (`_held_uids`); it is written with it. The
    count by question is for stored turns without one, over the memories no
    stored id claims. The past-chats search and recovery leave a forgotten
    id out too.
  - **A chat's past forgotten is every stored turn ledgered** (2026-12):
    `forget_chat` reads the chat store's turns (id and question) before its
    journal entry, ledgers them all and records them in the entry
    (`forget_journal.chat_detail`); the replay ledgers them whether or not
    the restored copy held their memories. It raises when the chat store
    cannot be read.
  Gates: `tests/test_forget_by_turn_identity.py` (each probe EN/AR, failing
  on the question rule: a question asked twice, in the chat and a fork; the
  same number and words; a later turn after a trim; a restore past the
  race window; the ledger rebuild), `tests/test_turn_identity.py` (the
  surfaces, the driver, the wire, the trim, the gateway's rows),
  `tests/test_forget_turn_uid_gates.py` (every ledger row written with its
  id, every ledger read and take of one turn names the id, every writer
  call that hands memory a turn's number hands its id; each with the
  question rule as the negative control).
  - **The fact keep-outs of a forget by text key on it too** (2026-12):
    `memory_fact_keepouts.turn_uid`, in its primary key
    (`schema_v2._keepouts_keyed_by_turn_uid` rebuilt an older table once,
    rows kept with `''`). `_keep_outs` writes the forgotten fact's own id
    (an archived fact's copy's); the journal's entry and its replay carry
    it (five items; an entry from before has four), and a fork inherits
    it. `fact_kept_out(turn_uid=)`: a keep-out of that id holds the write
    whatever number either was counted under, one of another id is another
    turn's; a keep-out from before ids, and any keep-out asked by a write
    with no id, go by number and question (such a turn may be one of them).
    The old-session scan and the live cleanup script ask the ledger and the
    fact writers by each stored turn's id like every writer (only the
    benchmarks' synthetic turns are exempt). Gates: the turn-id gates read
    the keep-outs as they read the ledger (rows written with the id, every
    reader names it, `fact_kept_out` is a writer call that hands the id);
    `tests/test_fact_keepouts_by_turn_id.py` (EN/AR: the kept turn under
    another number, another turn of the same number and words, the replay,
    a fork, the rebuild, the scan; the number rule for rows from before).
- **The two copies of an old turn with a file are one turn to forget**
  (2026-12; `memory/file_turn_copies.py`, the maintenance entry "memory old
  file copies", after the text fill). A web text file, a web upload or a
  chat app's file, said before ids, was written twice: the live copy (the
  file's text in a fence, the graph's number, the session key) and turn
  reconcile's (`source: turn_reconcile`, the stored message -- `[Attached
  file: name]`, an upload's bare words, a chat app's row unfenced -- the
  stored chat's number, the thread id, no stamp). Neither, nor the stored
  row, has an id, and before the one key their hashes differed too: a
  forget of one copy left the other, recallable. The pass, once per copy:
  - **ties** a copy to its stored turn by its text alone (exactly the stored
    message; with its fences taken out, the message; or the message then
    only what the model's message adds -- never the web's own stub), the
    closest form first; a copy two stored turns hold is tied by a reconcile
    copy's own number or not at all;
  - **forgets every copy of a turn the ledger or the journal shows
    forgotten** (`forget_episode`, journaled): a forget after the turn was
    said that names a copy, the exact text of its file copy, the stored turn
    by its number (a turn said while kept out), its reconcile copy's
    tombstone (number, time, question), or a live tombstone written inside
    the turn with its words (no other stored turn has them, the one live
    memory of that window). A rewind, a retired duplicate, or a forget
    before the turn was said is never its forget;
  - **keys the copies of a turn not forgotten** with one key of the stored
    turn and the chat's ids (`forget.TURN_COPY`, `copy_of_turn: {turn,
    chat}`, the same whenever made; the ids because a chat deleted with its
    memory kept no longer names its thread id): `forget_episode` forgets
    every copy of the chat holding it, each by its own number and question
    and journaled (a restored copy from before the key still loses both),
    `_replay_turn` follows it, `enforce_ledger` finishes a turn one copy of
    which is forgotten, never outside the chat's ids, and a tombstone keeps
    it. Not `turn_uid`: a forget by id takes only rows carrying it, and an
    old turn's facts, notes and changes carry none;
  - **leaves, marked and counted, what it cannot tie** (`file_copy` in the
    copy's metadata: `chat_not_stored`, `no_stored_turn`,
    `asked_more_than_once`, `forget_unverified` -- the turn's live copy
    forgotten under its fenced text's hash, which no stored message names).
    Nothing else changes; a marked copy is never read again, and a restored
    older memory, holding no marks, is swept again.
  - **a steered turn from before ids is one such turn too** (2026-12): its
    live copy held the question with the steers' words (since 2026-12-01) or
    a steer's note (its question before), reconcile's the question alone (no
    answer: the stored steer closed it) and, in a chat app, the steer read as
    a turn of its own (its words and the final answer, at the steer's number
    and time). Candidates add a question that is a steer's note and a
    reconcile copy with no answer; each is tied to the stored turn its steers
    belong to (`turn_reconcile.stored_steers`, `steer.turn_forms`), a forget
    of any of its forms or of a steer's copy names the turn, and the same
    verdicts follow (keyed, forgotten when the records show it, single,
    left). A copy with no answer of a turn neither carried a file nor
    steered is marked `unrelated`, once.
  - **a reconcile copy of a file turn written before its stamp is stamped**
    (2026-12; `STAMP_SQL`, `file_stamp`): turn reconcile stamped a stored
    file turn `file` only from 2026-12-09, so the facts its passes read
    were filed as the user's own. Where the stored turn proves it (the same
    message at the copy's number and time, holding a file's stub and no
    fence) the pass adds `file` to the copy's stamp and relabels its facts
    -- current, filed under its session and number, stated at its time, no
    id -- through `outside_relabel.relabel_turn_facts`, the one decision the
    owner's relabel script also asks (`_from_outside`: the user's own typed
    words keep theirs), one audit row each, the mirror told after. A copy
    whose chat is gone or no longer holds it is left (`file_stamp` left,
    with its reason) and counted; each copy once (`file_copy_counts`:
    `stamped`, `facts_relabelled`, `stamp_left:<reason>`, `stamp_waiting`).
  No embedding (no text changes); the chat store and the journal are read
  before the write, the mirror told after it (§15 D2). Gates:
  `tests/test_old_file_turn_copies.py` (EN/AR names and contents: keyed
  and a later forget of either takes both, facts and vectors; the pass
  over each forgotten shape, everywhere, reconcile writes nothing back;
  each unmatched case left, nothing deleted; a second run changes nothing;
  the restore; a chat deleted after the pass; the key kept to its chat;
  no write lock across the mirror call, with the probe's
  control), `tests/test_old_steered_turn_copies.py` (EN/AR, chat app and
  web, both old shapes: keyed and one forget takes all; the pass over a turn
  already forgotten through its live copy or a steer's copy; an unsteered
  copy with no answer decided once; a second run; the gap as the negative
  control), `tests/test_file_turn_copy_writers.py` (every writer of a
  turn's memory hands it the turn's id, every other episode insert is
  declared; the writers as they were before ids, and a planted insert, as
  the negative controls).
- **A steer is part of the turn it steers, in every reader of stored rows**
  (2026-12; `agent/steer.py` `is_steer_row`, `opens_turn`, `turn_forms`). A
  chat app stores the graph's note ("[KAZMA STEER] ..."), the web its
  "/steer ..." row (marked `steer`). Turn reconcile opened a turn on any user
  row, so a chat app's steer was written as a turn of its own -- its words and
  the turn's final answer, with NO turn id -- and a forget of the steered turn
  by its id did not reach it; the past chats' excerpt showed a forgotten
  steered turn's final answer under the steer's number. Now a steer row
  neither opens nor closes a turn (`turn_reconcile._read_turns`,
  `transcript_recall._without_turns` and `_chat_turns`,
  `chat_history.said_since`, `outside_source._this_turn`,
  `consolidator.extract_turn_texts`, `scripts/scan_old_sessions.py`); it is
  still counted in the stored numbering (later turns keep their numbers), and
  the steered turn keeps its own question. A turn from before ids is held and
  hidden under every form a copy or a forget may name it by
  (`steer.turn_forms`: the question, the question with the steers' words --
  the live writer's since 2026-12-01 --, and each steer's note -- its
  question before that), and the excerpt hides the turn whole when its row or
  any steer of it matches. Gate: `tests/test_steer_rows_join_their_turn.py`
  (each probe EN/AR, failing on the old readers: reconcile with ids and
  before them, soft and hard, chat app and web; the excerpt; a moved chat;
  the stamp; the old-session scan; every reader in the memory package and the
  scripts that read stored chats that compares a row's role to "user" asks
  the rule or is declared, the old splitter as the negative control).
- **What the forgets by number left is found, counted and, on proof,
  repaired** (2026-12; `memory/old_turn_damage.py`, the maintenance entry
  "memory old turn damage", after "memory old file copies"). Before ids the
  ledger named a turn by number, and the live writer and reconcile numbered
  one turn two ways, so three kinds stayed on installs: a forgotten turn
  reconcile wrote back under the stored chat's number; a turn said while the
  chat was kept out, written back after "remember"; facts a forget of
  another turn of their number emptied while their own turn is remembered.
  The pass, once per memory:
  - **candidates from the memory database alone**: reconcile's copies with
    no id, no file (the old file copies' turns), no `copy_of_turn` and no
    mark; each tied to its stored turn by the stored chat's number and the
    user message's own time (reconcile stamps both) and its question;
  - **forgets on proof alone** (`forget_episode`, journaled, by
    `old_written_back` / `old_kept_out`): a journal `chat` entry after the
    copy's time; a forget of its question tied to that stored turn (a
    reconcile tombstone at its number and time, a live one written inside
    the turn, a row with no memory at the stored number), said before the
    forget; or forgets with no tombstone that every turn of the question said
    before them must account for (a question asked twice and forgotten once
    is `forget_unverified`, left); a `keep_out` .. `remember` span of the
    journal, or the ledger's whole-chat row, around the stored time;
  - **never another turn's**: a forget of a turn from before ids takes its
    facts, notes, changes and lessons by number, so a copy whose chat still
    holds another memory, note or fact of its number is left
    (`number_shared`);
  - **left, marked and counted** (`old_damage` in the memory's metadata:
    `forget_unverified`, `keep_out_unproven` -- a "remember" with no
    journaled keep-out before it --, `no_stored_turn`, `chat_not_stored`,
    `number_shared`), or `kept` when no record names it;
  - **emptied facts counted on their turn** (`facts_emptied_by_number`: the
    fact's own memory by session, number and the time it was stated at,
    remembered; a ledger row of that number names another question, made by
    the time it was emptied; never a fact a forget by text or by its id
    named, nor one a member's entry forget near its time). Nothing invents
    their data. `memory.v2.relearn_emptied_facts` (off; a strict switch)
    queues the deep pass again, `RELEARN_PER_PASS` a pass, one model call
    each -- only where no fact of the turn was forgotten by id or text, no
    keep-out names its number, its chat is remembered and no forget by text
    came after it (before 2026-12-03 none left a keep-out);
  - one log line a pass (`[memory] old turn damage:` -- WARNING when it forgot
    or queued, INFO otherwise, the ids left listed) and the totals from the
    database (`old_damage_counts`; memory health's findability
    `old_turn_damage`). A second pass changes nothing; a restored
    older memory holds no marks and is swept again.
  Gates: `tests/test_old_turn_damage.py` (each kind EN/AR on the old shapes,
  the gap as the negative control; asked twice and forgotten once; asked
  again after its forget; the shared number; the keep-out from before the
  journal; a fact forgotten by its id; the switch; the restore; the chat
  store away), `tests/test_forget_turn_uid_gates.py` (the sweep among the
  modules whose reads by number name the id; the old join on the number as
  the control).
- **A forget touches what is kept by chat only for its own space's chats**
  (2026-12). The Time Travel steps, the task record and the memory queue
  keep a chat by its id, and they acted on any id a caller handed them: a
  member forgetting the owner's chat-app chat by its id (or a note filed
  under it) deleted its steps, stopped and emptied its running task and
  blanked its queued turn. Now each store holds its keys to the thread's
  space itself, through one helper, `spaces.threads.keys_of_space`
  (`thread_refusal` per key; the work's space is `acting_space`: the one a
  forget names, else the bound one): `SnapshotStore.clear_threads`,
  `delete_turns_from`, `delete_after`, `TaskLedgerStore.scrub_thread`,
  `save` (a whole-row write), and the scrub entry point
  `scrub_ledger_for_forget(tenant_id=)`; a forget by text's task records
  are matched in its own space's rows and as the forget reads text
  (`Needle.in_text`: the bare pattern missed a capital, a vowel mark or a
  taa marbuta, and took forms not chosen). The memory queue keeps to the
  tenant a queued turn's payload names (`_scrub_queue`, `_scrub_ops_ids`).
  Every forget names its space to them (a journal replay binds nothing),
  and reads only its own space's copies of a chat's ids
  (`chat_history.ids_of(tenant_id=)`, `conversations_for(tenant_id=)`):
  another space's chat under the same id adds none of its ids to the
  answer. With Spaces off nothing is held back. Gates:
  `tests/test_forget_store_space_gates.py` (every write of steps or a task
  record by thread holds it, every queued-turn scrub keeps to its space,
  every core call names its space, every forget reads its own space's keys;
  each with yesterday's code planted as the control),
  `tests/test_forget_stores_keep_to_their_space.py` (two spaces behind the
  real tenant middleware: each store and forget path called as the other
  space leaves the chat's step, task and queued turn; called as its own
  space takes them; Spaces off as before).
- **A forget reaches every task record, and its work stops** (2026-12).
  A forget by text reads the task records whatever memory holds ("nothing
  holds it" returned first, and the record kept the words). It reads each
  record's words as written (`task_ledger.record_text`): decoded from its
  JSON (a line break or a tab before a word was stored as `\n` and read as
  a letter of it), every value an item and not prose (a finding that was
  the name alone read as a sentence's start, a form no default forget
  chose), Kazma's own codes (a step's id, kind, status) left out, and
  `superseded_by` -- the first words of the message that replaced the task
  -- read, and emptied by every scrub. A scrubbed record is a stopped task
  and its work stops: each child run it still names as running is
  cancelled on the loop it runs on (`task_stop.stop_children_soon`, never
  waited for; a research session with nothing here is ended in its row).
  A save the store refuses after a forget is said: the plan tool refuses
  (`RefusedBeforeEffect`), and the task check ends without routing on the
  copy it read (it put the forgotten goal back as the task note). Gate:
  `tests/test_task_record_ends_with_its_chat.py` (each probe EN/AR; every
  write that marks a record forgotten stops its work, every save of a
  record reads its result, each with yesterday's code as the control).
- **A fact forgotten by its id leaves every copy** (2026-12). "Forget this
  fact" in chat (`memory_invalidate` with `forget_source_turn`) forgets the
  fact itself whatever its turn (`forget.forget_fact`, journaled as a
  forget by ids): it only ended a fact with no source turn, so its value,
  vector, index words and audit rows stayed. The facts the convergence pass
  sweeps late, a member's entry forgotten and old tombstones finished reach
  the mirror, the remote vector index and the audit log after the commit
  (`_facts_gone_everywhere`); each emptied the row alone. Gate:
  `tests/test_forgotten_fact_leaves_every_copy.py` (every function of
  `forget.py` that empties facts reaches them; every chat tool that forgets
  a fact's turn forgets the fact; yesterday's code planted as the control).
- **What a chat said while kept out stays out** (2026-12): "remember again"
  writes a ledger row for every stored turn asked from the keep-out's time
  to now before the whole-chat row goes (`set_chat_remembered`,
  `_said_while_kept_out`; a replay uses the journal's time); reconcile wrote
  them all back, facts and all.
- **An approved forget by text keeps its turn out whatever words asked**
  (2026-12): `memory_forget_mentions` runs only on an approved card, so its
  turn is kept out without asking the phrase reader; the phrase reader
  stays for `memory_invalidate` (the update-turn exception, finding 16).
  Arabic requests are read by word shape (`forget_request`: the imperative
  "انس" with its endings and objects, a request word then "you forget" or
  "نسيان", erasing verbs and nouns with Kazma's memory named, "stop
  remembering", "don't keep"), never a list of spellings; "لو سمحت" is
  courtesy, not a hypothetical (`own_words`). Pairs in
  `tests/test_paired_languages.py`.
- **"Don't remember this chat"** is the whole-chat ledger row: the writer
  refuses its turns, the post-turn worker (`_run_turn_memory`) extracts no
  facts, the past-chats search skips the chat -- and reads other chats
  without their forgotten turns. Web: the chat's menu (Memory...); chat
  apps: `/memory off` / `/memory on`. Turning it off also forgets what the
  chat left (`forget_past`). **A chat kept out recalls nothing** (2026-12;
  live, such a chat still recalled, and a recalled page made its every
  action ask): no recall note and no past chats' excerpt
  (`graph_supervisor._chat_kept_out_of_memory`, off the loop; a keep-out
  that cannot be read is taken as one), and `memory_search`,
  `memory_read` and `memory_list` answer that memory is not read there
  (`tool_builtins.memory._recall_kept_out`). The task record and the
  Knowledge Library are the chat's own working state and stay. Gate:
  `tests/test_outside_notes.py` (EN/AR, through the real supervisor node).
- **What the agent stores with its memory tools belongs to the chat**
  (2026-09-27). `memory_store` and `memory_link_entities` name the chat and
  turn they run in (`tool_builtins/memory._chat_of_call`: the bound thread
  and `user_turn_index` of the turn's messages) -- on the note
  (`metadata.chat` / `chat_turn`) and on every fact (`source_session` /
  `source_turn`) -- and refuse in a chat kept out of memory. Forgetting a
  turn takes that turn's notes with it; forgetting a chat takes every note
  and every fact naming it (`_chat_notes`, `_forget_chat_facts`). Before,
  a test chat's token ("pebble-live") outlived the chat as a current fact.
  Gate: `tests/test_memory_tool_provenance.py` (every memory write in the
  agent's tool code names its chat).
- **`memory_store` writes only when the user asks to remember** (2026-11-22,
  the memory plan's finding 1, the main session's decision A). Its
  description opened "Use when the user shares personal info", so a fact the
  user simply told was kept twice -- the turn, which Kazma keeps and learns
  from, and the model's note -- and forgetting one copy left the other
  answering. Now it stores a note only when the running turn's latest user
  message, in the user's own words, asks to remember
  (`tool_builtins.memory._asked_to_remember`: `remember_request` through
  `own_words`, English and Arabic); anything else is refused before any
  store opens (`RefusedBeforeEffect`: "this turn is already remembered"). A
  swarm worker (no user message) is refused; a scheduled task's stored
  prompt is its turn's user message. Notes stored before are untouched.
  `memory_invalidate`'s description says to use it only when the user asks
  to forget or says a fact is wrong, never to record a change they told
  (finding 2). Gate: `tests/test_memory_store_only_when_asked.py` (EN/AR;
  today's tool as the control).
- **A swarm task's result follows the chat that started it** (2026-11-20,
  the framework audit's F10, part C2). The dispatch hands the task's
  conversation (`source_thread_id`, `worker_dispatch._source_chat`) and its
  space to `swarm_bridge.store_swarm_result(chat=)`: the result names its
  chat (`metadata.chat`), a chat kept out of memory stores nothing (the
  forget ledger asked for the chat too), and forgetting the chat takes it
  (`forget._chat_notes`, with no turn; a turn forgotten alone leaves it).
  A task no chat started is the worker's alone. Gate:
  `tests/test_swarm_results_follow_their_chat.py` (the dispatch without
  the chat, and a forget that does not look for results, as negative
  controls).
- **Compaction stores nothing in memory** (2026-09-27). Its summary was a
  second record of the chat under the session "compaction" and the tenant
  "default", out of reach of both controls above; every turn already
  reaches memory (F) and the weekly summaries hold the gist (J).
- **"About me" (C1, `memory/profile.py`)** is the user's own text (Settings
  → Memory, `GET/PUT /api/memory/v2/profile`, 2,000 characters, refused --
  never cut -- past that), one row per tenant in `memory_profile`, in the
  export. The supervisor reads it on every call (`get_about`, off the loop)
  and `graph_helpers._ensure_about_user` places it right after the system
  prompt and personality, replacing an earlier copy. Never inferred: a
  profile built from facts would have shown 4 past reset dates every turn.
  Changing it is admin-only under RBAC (`platform_rbac.role_allows`, Memory
  audit M11): it is guidance for every user of the tenant, like the
  personality. `tests/test_memory_about_me.py`, `tests/test_memory_tools_fenced.py`.
- **Kazma suggests About-me lines; the user decides** (2026-11, the memory
  framework audit's F13, decision 10; `memory/profile_suggestions.py`). A
  line ("I live in Porto.", "أسكن في الكويت.") is made only from a current
  fact the user stated themself (`provenance.USER_SOURCES`), never from
  Kazma's reading of a turn, a tool's fact or another member's words; in a
  shared space only from the asker's own entry, into the asker's own About
  me. It is written in the language the user said it in (the fact's turn,
  else the value's script), from a short table (`_LINES`). Nothing joins
  About me without the user's Add (`add_suggestion`: the line at the end,
  refused past the limit, never cut); Dismiss keeps it from coming back; a
  line already there is not offered. A decision is kept by the fact's id in
  `memory_profile_suggestions` (no value stored, so a forgotten fact leaves
  nothing to read). Routes: `GET /api/memory/v2/profile/suggestions`,
  `POST .../{belief_id}/add`, `.../dismiss`; the Memory page's card
  "Suggested for About me" (EN/AR). No model call. Gates:
  `tests/test_about_me_suggestions.py` (a suggester taking every source as
  the control), `tests/e2e/test_about_me_suggestions_browser.py` (by the
  sidebar, EN/AR).
- **Deleting a chat keeps its memories (S3, the owner's rule)** unless the
  dialog's "Also forget what Kazma learned from this chat" is ticked: then
  the page asks `PUT .../chats/{id}/memory {remember: false, forget_past:
  true}` FIRST (the forget finds the chat's other key through the chat
  store, which the delete empties) and deletes only if that succeeded.
  `tests/e2e/test_chat_delete_forget.py` (unticked makes no forget request).
- **Export** (`GET /api/memory/v2/export`, M22 2026-10-13): one section
  per `memory_stores` export section (`memory_api._EXPORT_QUERIES`; the
  export refuses to run when the two disagree) -- About me, facts, archived
  facts, every change to a fact, memories, weekly summaries, entities,
  entity merges, graph groupings, tool procedures, what was forgotten --
  and `not_included`, each table left out with why. A forgotten fact shows
  when, never what (no subject, predicate, chat or turn). Streamed, 500
  rows at a time, never built in memory. Gates in
  `tests/test_memory_store_registry.py` (every table with a tenant names
  its section or why not; a planted table and a section without a reader
  fail). The Memory page's "Memories of conversations" panel forgets one.
  **Every memory and weekly summary is reachable there** (Memory audit M23,
  2026-10-14): the panel listed the newest 30 memories and 40 summaries, and
  an older one could be forgotten only through the API. Both routes page
  (`offset`, `total`; the page shows "1–30 of N"), the memories route takes
  `q` (`routes_direct/memory._every_word_match`: every content word, each in
  any of its search forms -- recall's OR expression, newest first, filled the
  page with any memory sharing one word), and the probe's and "Search both
  stores" memory and summary hits carry Forget (`_forgetEpisode`,
  `_forgetSummary`, one dialog each). Gates:
  `tests/test_memory_forget_reachable.py` (every row reached page by page,
  the first page alone as the negative control; a list with Forget that
  loads without an offset fails), `tests/e2e/test_memory_forget_older.py`
  (the oldest of 35 forgotten through the page, English by paging, Arabic by
  search; ledger and tier checked).

