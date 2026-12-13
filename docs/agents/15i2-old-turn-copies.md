<!-- AGENTS.md, piece 15i2-old-turn-copies. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**I2. Copies, steering and legacy forgets**

**File and steered copies**

- Process each unmarked legacy file or steered copy once after text fill via `memory/file_turn_copies.py`. Read chats and journal before writes. Mirror afterwards without embedding.
- Match closest stored message exactly, stripped of fences or extended only by model additions. Resolve duplicates only by reconcile number (`tests/test_old_file_turn_copies.py`).
- Require post-statement journal or ledger evidence for the specific copy, stored turn, matching reconcile tombstone or unique in-window live tombstone (`tests/test_old_file_turn_copies.py`).
- Exclude rewinds, duplicate retirement and earlier forgets. Journal `forget_episode` for every proven copy using its own question and number (`tests/test_old_file_turn_copies.py`).
- Link surviving copies by `forget.TURN_COPY` with stable stored turn and chat aliases, retaining links on tombstones. Never synthesize IDs (`tests/test_old_file_turn_copies.py`).
- Follow links during direct forget, `_replay_turn` and `enforce_ledger` strictly within chat aliases. Mark and count uncertain copies without modifying content (`tests/test_old_file_turn_copies.py`).
- Include steer notes, separate steer replies and unanswered reconcile copies through `turn_reconcile.stored_steers` and `steer.turn_forms`. Mark unrelated unanswered rows once (`tests/test_old_steered_turn_copies.py`).
- Stamp legacy reconcile copies only when stored message, number, time and unfenced file stub agree (`STAMP_SQL`). Record and count unmatched reasons via `file_copy_counts`.
- Relabel matching current unidentified session facts through `outside_relabel.relabel_turn_facts` at exact turn time. Preserve personal wording, audit each change and mirror afterwards (`tests/test_old_file_turn_copies.py`).
- Require turn IDs from every current writer. Declare other episode inserts (`tests/test_file_turn_copy_writers.py`).

**Steering**

- Use `agent/steer.py` in every stored-row reader. Count steer rows for numbering without opening or closing turns. Preserve original question (`tests/test_steer_rows_join_their_turn.py`).
- Match legacy question, combined wording and each steer note via `steer.turn_forms`. Hide entire turn on any match. Declare exceptional role readers (`tests/test_steer_rows_join_their_turn.py`).

**Legacy damage**

- Run `memory/old_turn_damage.py` after copy repair. Match unmarked unidentified nonfile reconcile rows without copy links by stored number, user time and question.
- Journal verified reappearances via `forget_episode`. Require later chat forget, attributable question forget, exhaustive forget counts or proven exclusion covering statement time (`tests/test_old_turn_damage.py`).
- Spare numbers shared with other memories, notes or facts. Mark kept, unresolved and unavailable cases once with `old_damage`. Revisit unmarked restores (`tests/test_old_turn_damage.py`).
- Count wrongly emptied facts by surviving session, number, statement time and earlier different-question ledger evidence. Exclude individual, text and nearby member forgets (`facts_emptied_by_number`).
- Never reconstruct missing values. Require explicit `memory.v2.relearn_emptied_facts`, default off. Limit deep calls to `RELEARN_PER_PASS` (`tests/test_old_turn_damage.py`).
- Relearn only remembered chats without individual fact erasure, numbered keep-out or later text forget (`tests/test_old_turn_damage.py`).
- Report `old_damage_counts` in health. Log unresolved IDs once per pass, WARNING for forgets or queued work, INFO otherwise (`tests/test_forget_turn_uid_gates.py`).

