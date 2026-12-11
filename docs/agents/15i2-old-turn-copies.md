<!-- AGENTS.md, piece 15i2-old-turn-copies. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**I2. One turn, one forget: its copies, its steers, and what old forgets left (2026-12).**
A turn can sit in memory twice (the live write and turn reconcile's copy
of the stored rows), and a steer is part of its turn. These rules keep a
turn's copies one turn to forget, and find what the forgets by number left
before turns had ids. The forget rules themselves are in I.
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

