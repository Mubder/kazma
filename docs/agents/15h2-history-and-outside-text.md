<!-- AGENTS.md, piece 15h2-history-and-outside-text. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**H2. Bring your history** (2026-11-14, REMAINING 4.2,
`memory/history_import.py`): a ChatGPT or Claude export (`.zip` or
`conversations.json`, read at most `MAX_JSON_BYTES`) becomes episodes through
`dual_write.write_episode` -- the ledger asked first, one vector, each turn at
its own time (`_LATE_WRITERS`), source `history_import` (after the fact:
episodic, never the working buffer), chat `import-<source>-<id>`. ChatGPT: the
`current_node` branch only, visible text only (no tool calls or output, hidden
instructions, images); Claude: `chat_messages` text. A turn already held is
skipped before it is embedded (re-import goes on where it stopped). No facts
(the deep pass calls the model). Surfaces: `kazma import` and the Memory
page's card (`kazma_ui/history_import_api.py`, admin, single-operator, one
import at a time, the upload deleted when it ends). Gates:
`tests/test_history_import.py` (real writer, recall after),
`tests/e2e/test_history_import_browser.py`.

**Outside text is never the user's statement** (2026-12-01, the memory
poisoning fix and its review: a planted claim about the user in outside text
was filed as the user's fact). Provenance is by ROUTE, stamped when the
episode is written: `remember_turn` asks `memory/outside_source.py`
`turn_sources(messages, state)` what the turn ITSELF read -- its last user
message on, never the conversation before it (the re-review's M-new1): a
fenced tool result or user message, an image, a fetch call, and the turn's
own recall note or Knowledge block (`OutsideText.noted`) -- and the episode
keeps the kinds in `metadata_json["outside"]`. A steer row (the note, or
the web's stored "/steer" row: `steer.is_steer_row`, §15 I) or a steer note
(`agent/steer.is_steer_note`) is part of the turn it steers: the turn starts
at its last user message that is not one, and the stored question is the
original with the steer's own words after it (`consolidator.extract_turn_texts`)
(`STAMP_KEY`), through the live, deferred (queue payload) and reconcile
paths, and on a `memory_store` note. Reconcile reads the stored chat: a
fence, the tool calls a web reply's `parts` / `activity` rows name
(`outside_source._saved_tool_rows`), and its "Memory used" part
(`_saved_memory_lines`: each line's first 120-220 characters, no tag, so a
quoted outside part stamps "memory" and a route-stamped line quoting nothing
there does not); a chat app's stored chat keeps no tool rows, so a turn
there the live write lost is written unstamped (the limits are in
`turn_reconcile`'s docstring). The deep pass, shown the turn before as
context, files by that turn's stamp too (one turn back, filing only).
Every fact of the turn's passes goes
through `belief_extractor._filed` -> `_outside_method(..., outside)`: on a
stamped turn (or a question holding a fence) a fact is the user's only when
the user's own words hold its value (`users_words_hold`: own_words, whole
words with spaces and marks dropped, a one-letter Arabic prefix set aside on
the user's side -- "ساكن بالكويت" holds الكويت -- by
`query_terms.without_prefix`, the one rule every reader of such a prefix
asks (`tests/test_memory_prefix_rule.py`): four letters or more left, or a
place of the one closed list `query_terms.SHORT_PLACES` (دبي مكة: "ساكن
بدبي" holds دبي as "I live in Dubai" holds Dubai; the fourth review -- a
place whose prefixed form, folded, is as often a word is not on it: "وجده"
is "he found it", "لجده" "to his grandfather", "بقطر" "with a diameter",
"ومصر" "and insisting", "وعدن" "they promised"; the fifth review), so
"كريم" does not hold ريم, "وسام" سام, "بسام" سام, "بكرة"
(tomorrow) كرة, "لحية" (a beard) حية; a form that is one of the space's people's names
(`names=`, `speakers.Room.all_names`, passed by the deep pass's filing,
the memory tools and the relabel) is the last form at every step, so a
member "بدرية" never holds درية, nor "وبدرية" (`_word_forms`,
`_name_words`; the reviews of 2026-12-02; a stranger's name, or a word,
that leaves four letters is not known: بدرية/درية, بطاقة/طاقة) -- or 60 %
of its content words). **A deliberate exception to §57's parity, security
first** (the main session's decisions on the stage 2 re-review, M3, and
its third, fourth and fifth reviews): a prefix before a value of three
letters that is no place of the list is not set aside, so "عشت بصور" does
not hold صور, "سكنت الكويت وقطر" قطر, "أنا وعمر" عمر, where "I lived in
Tyre", "Kuwait and Qatar" and "Omar and I" hold them; on a turn that read
outside text that fact of the user's is not filed (the turn itself is
kept). Setting it aside let a personal space, which knows only its owner's
name, file a planted سام beside "صديقي وسام" or "بسام", a planted كرة beside
"بكرة", and a planted جدة beside "وجده"; صور (pictures) and حمص (chickpeas)
are left off the list as often words too. Reversible if the owner wants
recall over safety;
`tests/test_paired_languages.py::test_a_prefix_before_a_short_place_is_a_deliberate_exception_to_parity`
asserts both outcomes, not parity. **A one-word Arabic value keeps its
last letter** (2026-12): it is compared with
`documents.arabic.fold_keeping_word_ends` as well, so "على" (on) never
holds a planted "علي", "مني" (from me) never "منى", "رحمه" (his mercy)
never "رحمة", and a function word of `outside_source._NEVER_HOLD_WORDS`
("أبي": I want) holds nothing. The decided cost, security first: a user
who types a final ة as ه ("اسمي نوره") does not hold the model's "نورة"
on a turn that read outside text
(`tests/test_paired_languages.py::test_a_final_taa_written_as_haa_is_a_deliberate_exception_to_parity`;
gate: `tests/test_memory_word_ends.py`). A fact about the user or a
member they do not hold is not filed (`stats["outside_text"]`), any other is
`outside_text` (`provenance.OUTSIDE_TEXT`, trust 0.5, under `llm_inferred`).
`agent_write_source(..., read_outside=)` labels a tool write by the running
turn's state (`outside_text_fetch.current_outside`); `memory_link_entities`
refuses one about the user. **The model pass on an unstamped turn**
(2026-12, `belief_extractor._said_by_the_user`): the stamp is the turn's
own, so a later turn whose reply repeated a page ("the page says you live in
Paris") filed the model's reading of the reply as the user's fact. Now the
model pass's fact about the user or a member (not an event, not an ending)
is not filed when only Kazma's replies -- the turn's or the turn before's
(`outside_source.text_holds`) -- hold its value and the user's own words of
the turn or the one before do not; a value neither holds is the model's
reading of the user's words ("I'm diabetic": diabetes) and is filed as
before (a stamped turn keeps its own rule above). The worker
and the benchmark's turn pass the reply and the turn before. Gate:
`tests/test_model_pass_files_the_users_own_words.py` (EN/AR through the real
deep pass; the filing without the check as the negative control; every
path that files the model pass names the reply and the turn before). **Kazma's own records are
not outside text by their fence** (2026-12): `turn_sources` (and every
writer that asks it: the turn's episode, a `memory_store` note, reconcile,
the past chats' excerpt) reads a whole fence of the record a tool of
`outside_source.PROVENANCE_CARRIED` reads back -- memory through
`memory_search`/`memory_read`/`memory_list`, the drafts through
`list_proposals` -- by the tags it carries (`_outside_parts`); a turn that
only read its own clean memory is stamped `[]`, one whose memory tool
showed a page, file or forward `memory`. The agent's notes for a later turn
carry their turn's stamp (`note_stamp`, `note_tag`; §7, §29), and a note
of the read level shown to a later turn reads as a page in its history: it
does not stamp that turn. Every writer is declared in `NOTE_WRITERS`
(`tests/test_outside_notes.py`). Facts filed before the fix:
`scripts/memory_relabel_provenance.py --outside` (`memory/outside_relabel.py`;
the live run is the owner's). Turn reconcile's copies of a stored file turn
written before 2026-12-09 had no stamp at all; the "memory old file copies"
sweep stamps them where the stored turn proves the file and relabels their
facts through the same decision (`relabel_turn_facts`, §15 I). The deep pass's prompt and message are
unchanged (the benchmark's recordings stay valid). A new fact writer is
declared in `tests/test_memory_outside_source.py` `FACT_WRITERS`.
