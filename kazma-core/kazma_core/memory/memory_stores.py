"""Every store that can hold memory: what Forget does there, and what Export says.

Memory audit M01 (2026-10-13). Forget reached the episode and the fact's
value column and nothing else: the fact's vector, its operator-edit history,
its archived copy, the audit log's copy of the value, a queued turn's text,
the legacy tables, and ``unified_items`` -- a copy of every fact and every
Knowledge chunk that federated search served, with no delete path at all.
"Forget removes the memory and the facts it learned from it" was true of one
row in each.

This is the one list. Each memory table of ``memory_state.db`` and
``memory_ops.db`` (and each store outside them that holds memory) declares:

- ``holds``: what kind of text it keeps;
- ``forget``: what Forget does there (the function), or why there is nothing;
- ``export``: the section of the memory export it appears in, or why not
  (M22 derives the export from this list);
- ``retention`` and ``bound``: how long it is kept and what limits its size.

``tests/test_memory_store_registry.py`` fails on a table the schema creates
that is not here, and on an entry no schema creates; the forget-completeness
test there plants a token through the product writers, forgets, and scans
every text column of both databases.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

__all__ = [
    "ERASURE_HORIZON",
    "EXTERNAL_SPACE_RULES",
    "EXTERNAL_STORES",
    "MEMORY_TABLES",
    "MemoryStore",
    "exported_sections",
]


@dataclass(frozen=True)
class MemoryStore:
    """One store that can hold memory, and how each promise reaches it."""

    name: str
    #: ``state`` (memory_state.db), ``ops`` (memory_ops.db), ``journal``
    #: (memory_forget_journal.db), ``legacy`` (a table only older installs
    #: have) or ``external``.
    where: str
    #: ``forget`` (Forget erases what the turn put there), ``index`` (a
    #: search index Forget rebuilds), ``no_turn_text`` (nothing a turn
    #: said), ``retention`` (kept for its retention, by design) or
    #: ``retired``.
    erase: str
    #: ``turn_text`` / ``fact_text`` / ``derived_text`` / ``user_text`` /
    #: ``operator_text`` / ``names_only`` / ``ids_only`` / ``retired``.
    holds: str
    forget: str
    #: The export section, or "" with ``excluded`` saying why.
    export: str
    excluded: str = ""
    retention: str = "kept"
    bound: str = ""


MEMORY_TABLES: tuple[MemoryStore, ...] = (
    # ── memory_state.db ────────────────────────────────────────────────────
    MemoryStore(
        "episodes", "state", "forget", "turn_text",
        forget="forget._tombstone: question, answer, summary emptied, vector dropped, tier "
               "'forgotten'; every copy of the turn and the agent's notes from it",
        export="memories", retention="kept (archival is cold storage, never deletion)",
        bound="one row per turn plus the agent's notes",
    ),
    MemoryStore(
        "episodes_fts", "state", "index", "derived_text",
        forget="the trigger re-indexes the emptied row; forget.purge_search_index merges the "
               "index so no deleted word stays in its segments",
        export="", excluded="search index over episodes, rebuilt from them",
        bound="as episodes",
    ),
    MemoryStore(
        "beliefs", "state", "forget", "fact_text",
        forget="forget._forget_fact_rows: no longer current; subject, predicate, value, vector and "
               "every metadata field but provenance emptied (subject and predicate since 2026-11-21; "
               "forget.finish_old_tombstones empties older ones); the remote vector deleted "
               "(forget._after_facts)",
        export="facts", retention="kept as history; superseded facts archived after 180 days",
        bound="facts per subject; history rows per functional (subject, predicate)",
    ),
    MemoryStore(
        "beliefs_fts", "state", "index", "derived_text",
        forget="the trigger re-indexes the emptied row; forget.purge_search_index merges the "
               "index so no deleted word stays in its segments",
        export="", excluded="search index over beliefs, rebuilt from them",
        bound="as beliefs",
    ),
    MemoryStore(
        "beliefs_archive", "state", "forget", "fact_text",
        forget="forget._scrub_archived_rows: the archived JSON keeps no subject, predicate, value, "
               "vector or metadata but provenance",
        export="archived_facts", retention="kept",
        bound="facts superseded more than 180 days ago, and the operator's archive of invalidated facts",
    ),
    MemoryStore(
        "entities", "state", "forget", "names_only",
        forget="an entity goes with its last fact (entity_retire); a name another fact still uses "
               "stays; forget_mentions removes one its text names, with its merges and groupings",
        export="entities", bound="one row per subject or object name",
    ),
    MemoryStore(
        "entities_fts", "state", "index", "derived_text",
        forget="the trigger drops a retired entity; forget.purge_search_index merges the index",
        export="", excluded="search index over entities, rebuilt from them",
        bound="as entities",
    ),
    MemoryStore(
        "entity_merges", "state", "no_turn_text", "ids_only",
        forget="nothing to forget: entity ids and the merge decision",
        export="entity_merges",
        bound="one row per merge candidate",
    ),
    MemoryStore(
        "entity_merges_archive", "state", "no_turn_text", "ids_only",
        forget="nothing to forget: entity ids and the merge decision",
        export="entity_merges",
        bound="one row per decided candidate",
    ),
    MemoryStore(
        "graph_associations", "state", "no_turn_text", "operator_text",
        forget="nothing a turn wrote: the operator's own groupings of entities",
        export="graph_groupings", bound="the operator's groupings",
    ),
    MemoryStore(
        "memory_forgotten", "state", "no_turn_text", "ids_only",
        forget="the ledger itself: chat keys, turn numbers and question hashes, never text",
        export="forgotten", bound="one row per forgotten turn per chat key",
    ),
    MemoryStore(
        "memory_fact_keepouts", "state", "no_turn_text", "ids_only",
        forget="written by a forget by text: for each turn it kept that taught a forgotten fact, the chosen "
               "forms as marks (an id's salted hash, or the number and hash of a form's words) with the turn's "
               "id (2026-12) and question hash, never text; mutate_belief asks it first by the turn's id "
               "(forget.fact_kept_out). Never the forget ledger: a row there is a forgotten turn",
        export="", excluded="hashes: what the export's 'forgotten' section would show adds nothing to read",
        bound="one row per forgotten fact per chat key",
    ),
    MemoryStore(
        "memory_mirror_outbox", "state", "no_turn_text", "ids_only",
        forget="nothing to forget: the kind and id of a row changed since the last mirror pass",
        export="", excluded="the Postgres mirror's change queue (state_backend.sync_state_mirror)",
        retention="until the mirror pass pushes the row (5 failed tries at most); emptied with no mirror",
        bound="rows changed since the last pass; while Postgres is away, every change since",
    ),
    MemoryStore(
        "memory_graph_outbox", "state", "no_turn_text", "ids_only",
        forget="nothing to forget: the id and tenant of a fact changed since the last graph sync pass",
        export="", excluded="the Neo4j graph copy's change queue (graph_sync.run_graph_sync)",
        retention="until the graph sync pass brings the fact's edge in step (5 failed passes at most); "
                  "emptied when Neo4j is not the graph store",
        bound="facts changed since the last pass; while Neo4j is away, every change since, at most "
              "100,000 (then a full comparison instead)",
    ),
    MemoryStore(
        "memory_forget_applied", "state", "no_turn_text", "ids_only",
        forget="the forget journal's bookkeeping: which journal entries this copy of the database applied",
        export="", excluded="bookkeeping of the forget journal (memory_forget_journal.db)",
        bound="one row per journal entry",
    ),
    MemoryStore(
        "memory_reconcile_state", "state", "no_turn_text", "ids_only",
        forget="turn reconcile's cursor: chat ids and times, no text",
        export="", excluded="bookkeeping of turn reconcile (where it has read the chat store up to)",
        bound="one row",
    ),
    MemoryStore(
        "memory_profile", "state", "no_turn_text", "user_text",
        forget="nothing to forget: the user's own 'About me', which they edit",
        export="about_me", bound="one row per tenant, 2,000 characters",
    ),
    MemoryStore(
        "memory_member_profile", "state", "no_turn_text", "user_text",
        forget="nothing to forget: a member's own 'About me' in a shared space, which they edit",
        export="about_me", bound="one row per member per shared space, 2,000 characters",
    ),
    MemoryStore(
        "memory_profile_suggestions", "state", "no_turn_text", "ids_only",
        forget="nothing to forget: a fact's id and whether the user added or dismissed the "
               "About-me line Kazma suggested from it (profile_suggestions); the value is never stored",
        export="", excluded="the user's answers to suggested About-me lines: fact ids only, and what was "
                            "added is in About me",
        bound="one row per suggested fact the user answered",
    ),
    MemoryStore(
        "memory_summaries", "state", "forget", "derived_text",
        forget="topic_summaries.on_turns_forgotten: emptied, written again without the turn; a month or "
               "project roll-up (level) also through its parts (topic_rollups.empty_rollups_of)",
        export="weekly_summaries", retention="kept; a forgotten summary stays a tombstone",
        bound="one per topic per week; one per month; one per project",
    ),
    MemoryStore(
        "memory_summary_periods", "state", "no_turn_text", "ids_only",
        forget="nothing to forget: a week's status and counts",
        export="", excluded="the summary pipeline's per-week bookkeeping",
        bound="one row per tenant per week",
    ),
    MemoryStore(
        "memory_summary_parts", "state", "no_turn_text", "ids_only",
        forget="nothing to forget: roll-up and weekly summary ids (topic_rollups.empty_rollups_of empties "
               "a roll-up whose weekly summary is forgotten, retired or emptied)",
        export="weekly_summaries", bound="one row per weekly summary a month or project roll-up stands on",
    ),
    MemoryStore(
        "memory_summary_sources", "state", "no_turn_text", "ids_only",
        forget="nothing to forget: summary and episode ids",
        export="weekly_summaries", bound="one row per summarized turn",
    ),
    MemoryStore(
        "memory_changes", "state", "forget", "fact_text",
        forget="changes.forget_facts (with the fact it names, from forget._forget_fact_rows), "
               "changes.forget_turn and changes.forget_chat: the row and the old and new values go; "
               "the user confirms (changes.confirm), dismisses (changes.dismiss) or undoes "
               "(changes.undo), listed by changes.list_changes, a refused decision a ChangeRefusedError",
        export="memory_changes",
        retention="an open pending change expires after 30 days; the newest 200 decided per tenant kept",
        bound="one row per replaced user fact or refused correction, pruned on write",
    ),
    MemoryStore(
        "memory_tidy_proposals", "state", "forget", "derived_text",
        forget="tidy_store.drop_after_forget, inside every journaled forget's transaction "
               "(forget_journal.mark_applied, on its own path and replayed over a restored copy): the "
               "forgetting space's open and accepted proposals go, the model's reasons with them; a run that "
               "read before a forget stores nothing (tidy_store.write_proposals). A proposal holds ids and a "
               "one-line reason, never a fact's text (the page reads facts by id); erased with its space "
               "(space_data walks every table by tenant)",
        export="", excluded="suggestions the model made from the memory, not memory: the person decides each "
                            "and what they accept is applied to the memory itself",
        retention="open until decided or replaced by the next review; decided ones 30 days, pruned "
                  "when a review starts (tidy_store.DECIDED_KEEP_S, tidy_store.prune)",
        bound="2,000 open per space (tidy_store.OPEN_MAX); one review's proposals",
    ),
    MemoryStore(
        "memory_tidy_rejections", "state", "no_turn_text", "ids_only",
        forget="nothing to forget: a salted hash of each proposal the person rejected "
               "(tidy_store.fingerprint), never its text, so no later review proposes it again",
        export="", excluded="hashes of rejected suggestions: nothing to read",
        bound="one row per rejected proposal",
    ),
    MemoryStore(
        "memory_vector_codes", "state", "forget", "ids_only",
        forget="triggers: a code goes with its vector (a forget drops the vector, and the code with it), "
               "its row and its move to another space (vector_codes.py, part H)",
        export="", excluded="an index rebuilt from the vectors: one sign bit per dimension",
        retention="kept while its vector is", bound="one per memory or fact with a vector",
    ),
    MemoryStore(
        "episode_passages", "state", "forget", "ids_only",
        forget="triggers (passages.ensure_passages_schema): a memory's passages go with its row, its "
               "forget (tier forgotten), a change of its text and its move to another space; a passage "
               "holds no text, only where it stands in its memory and its vector (the memory plan's W5)",
        export="", excluded="vectors rebuilt from the memories' own text: what each memory's own vector misses",
        retention="kept while its memory's text is", bound="about one per 256 tokens of what a memory's "
                                                          "own vector misses",
    ),
    MemoryStore(
        "episode_passage_state", "state", "no_turn_text", "ids_only",
        forget="triggers: goes with its memory's passages (a memory id, the model, a count, a time)",
        export="", excluded="the repair sweep's record of which memories have passages",
        bound="one row per memory with passages written",
    ),
    MemoryStore(
        "memory_change_seq", "state", "no_turn_text", "ids_only",
        forget="nothing a turn said: one counter of the changes the memory sweeps act on "
               "(sweep_cursors.py, part H)",
        export="", excluded="the install's own counter, not memory",
        bound="one row",
    ),
    MemoryStore(
        "memory_sweep_cursors", "state", "no_turn_text", "ids_only",
        forget="nothing a turn said: a sweep's name, the counter it last found nothing at, a time",
        export="", excluded="the install's own sweep cursors, not memory",
        bound="one row per memory sweep",
    ),
    MemoryStore(
        "procedural_dags", "state", "no_turn_text", "names_only",
        forget="nothing a turn wrote: tool names and argument NAMES (values were stripped "
               "2026-10-13, procedural.strip_argument_values)",
        export="procedures", bound="one row per tool and argument shape",
    ),
    # ── memory_ops.db ──────────────────────────────────────────────────────
    MemoryStore(
        "memory_audit_log", "ops", "forget", "fact_text",
        forget="forget._redact_audit: the event stays, the forgotten values become a hash",
        export="fact_changes",
        retention="kept", bound="one row per fact write",
    ),
    MemoryStore(
        "memory_recall_records", "ops", "no_turn_text", "ids_only",
        forget="nothing a turn said: the ids recall showed a turn, never their text, and flags "
               "(empty, degraded, failed, used) and a time (recall_records.py, part H)",
        export="", excluded="what recall showed each turn: memory ids and flags, an operational record",
        retention="30 days, at most 50,000 rows (recall_records.RETENTION_DAYS, MAX_ROWS)",
        bound="one row per turn that recalled",
    ),
    MemoryStore(
        "memory_deep_passes", "ops", "no_turn_text", "ids_only",
        forget="nothing a turn said: when a model deep pass ran and whether the model answered "
               "(quality_watch.py, part H)",
        export="", excluded="an outcome and a time per deep pass, for the extraction incident",
        retention="30 days (quality_watch.DEEP_PASS_RETENTION_S)", bound="one row per model deep pass",
    ),
    MemoryStore(
        "memory_incidents", "ops", "no_turn_text", "ids_only",
        forget="nothing a turn said: the name of an open memory incident, when it opened and its counts "
               "(quality_watch.py, part H)",
        export="", excluded="the install's own open incidents, not memory",
        retention="deleted when the incident ends", bound="at most one row per incident kind (three)",
    ),
    MemoryStore(
        "memory_tidy_runs", "ops", "no_turn_text", "ids_only",
        forget="nothing a turn said: a review's state, progress, spend, caps and a stop code",
        export="", excluded="the tidy-up's work records, not memory",
        retention="the newest 20 ended reviews per space, pruned when a review starts "
                  "(tidy_store.RUNS_KEPT, tidy_store.prune)",
        bound="one row per review",
    ),
    MemoryStore(
        "memory_task_queue", "ops", "forget", "turn_text",
        forget="forget._scrub_queue: a queued turn the user forgot loses its question and answer -- one of "
               "the forget's own space, by the tenant its payload names (2026-12)",
        export="", excluded="work in flight, not memory",
        retention="finished tasks purged after 7 days", bound="pending tasks plus 7 days of finished ones",
    ),
    MemoryStore(
        "commitments", "ops", "retention", "turn_text",
        forget="not reached: the safety layer's decision record (what was authorized, §20), "
               "kept for its retention like the chat keeps the conversation",
        export="", excluded="the commitment layer's decisions, not memory",
        retention="tiered commitment GC (§20)", bound="one row per gated act",
    ),
    MemoryStore(
        "commitment_events", "ops", "retention", "ids_only",
        forget="not reached: events of a commitment decision",
        export="", excluded="the commitment layer's decisions, not memory",
        retention="with their commitment", bound="events per commitment",
    ),
    MemoryStore(
        "unified_items", "ops", "retired", "retired",
        forget="retired 2026-10-13: dropped by schema_v2.ensure_ops_schema (it copied every fact "
               "and Knowledge chunk, had no delete path, and federated search served it)",
        export="", excluded="retired", retention="dropped", bound="none",
    ),
    # ── memory_forget_journal.db (memory/forget_journal.py) ────────────────
    MemoryStore(
        "forget_journal", "journal", "no_turn_text", "ids_only",
        forget="the journal itself: each forget, keep-out, forget by text and summary forget, in "
               "order -- chat keys, turn numbers, question hashes and ids (an entity's id hashed), "
               "never text",
        export="", excluded="the forget journal; the export's 'forgotten' section shows the ledger",
        retention="append-only", bound="one row per forget the user makes",
    ),
    MemoryStore(
        "forget_remote_pending", "journal", "no_turn_text", "ids_only",
        forget="remote vectors of forgotten memories still to delete, retried every pass",
        export="", excluded="work in flight", retention="until deleted",
        bound="memories forgotten while the remote index was unreachable",
    ),
    # ── tables only installs from before 2026-08 have ──────────────────────
    MemoryStore(
        "episodes_archive", "legacy", "forget", "turn_text",
        forget="forget._scrub_legacy_copies: by id, and by question under another id",
        export="", excluded="restored into 'episodes' by legacy_tables (a copy of what is there)",
        bound="329 rows on the one install that has it, never written",
    ),
    MemoryStore(
        "entities_archive", "legacy", "forget", "turn_text",
        forget="forget._scrub_legacy_copies: a 200-character truncation of a forgotten memory",
        export="", excluded="junk nodes and truncations of memories held in full",
        bound="326 rows on the one install that has it, never written",
    ),
)

#: Stores outside the two memory databases that hold memory.
EXTERNAL_STORES: tuple[MemoryStore, ...] = (
    MemoryStore(
        "forget journal (memory_forget_journal.db)", "external", "no_turn_text", "ids_only",
        forget="appended to first: each forget, keep-out and summary forget, replayed over a restored "
               "copy of the memory database (forget_journal.apply_pending)",
        export="", excluded="ids and question hashes; the export's 'forgotten' section shows the ledger",
    ),
    MemoryStore(
        "remote vector index", "external", "forget", "derived_text",
        forget="backend.delete for every forgotten memory and fact id (forget._delete_remote_vector)",
        export="", excluded="vectors, rebuilt from the memories",
    ),
    MemoryStore(
        "Postgres state mirror (kazma_episodes, kazma_beliefs)", "external", "forget", "turn_text",
        forget="state_backend.remirror_*: the tombstone is mirrored; the mirror sync repairs a miss",
        export="", excluded="a mirror of the local store",
    ),
    MemoryStore(
        "graph backend (Neo4j edges)", "external", "forget", "fact_text",
        forget="hygiene.invalidate_belief removes a forgotten fact's edge; the graph sync "
               "(graph_sync.run_graph_sync) removes one a Neo4j outage kept, and the value node "
               "left with no edge",
        export="", excluded="current facts as edges, rebuilt from them",
    ),
    MemoryStore(
        "time-travel snapshots (snapshots.db)", "external", "forget", "turn_text",
        forget="forget._forget_snapshots: forgetting a turn deletes the chat's steps from that turn "
               "on (each holds the conversation up to it), forgetting the chat all of them, under "
               "every key of the forget's own space (time_travel.forget_turn_snapshots / "
               "forget_thread_snapshots, TT-05; the store holds the keys to threads.keys_of_space, "
               "2026-12); a rewind drops the steps after the restored one (kazma_ui.thread_rewind). Not backed "
               "up or carried in a migration (store_registry), so no restore brings one back",
        export="", excluded="the chat's state, not memory",
        retention="time_travel.retention_days (30) and the per-chat and total budgets",
        bound="50 steps a chat, 2,000 and 512 MB in all (time_travel.DEFAULT_*)",
    ),
    MemoryStore(
        "self-improvement lessons (settings self_improvement.agent_evolution)", "external", "forget",
        "derived_text",
        forget="forget_mentions removes every lesson holding a chosen form of the text, read as every "
               "forget by text reads, from the Soul and its history (self_improvement.forget_lessons, by "
               "the ids the card's scan found); since 2026-10-19 a lesson no longer quotes the task; "
               "since 2026-11 forgetting a turn or a chat takes back the lessons it taught "
               "(self_improvement.forget_lessons_from, by the source each lesson records)",
        export="", excluded="the agent's own guidance, not the user's memory",
    ),
    MemoryStore(
        "forget-by-text approval cards (hitl_gates.db payload, the checkpoint's interrupt)", "external",
        "retention", "names_only",
        forget="a card holds the forms of the words (with a prefix; a name or id as a short hash), their "
               "counts and opaque references to its examples (store, rowid, a hash of the id, column, span), "
               "never a memory's text: the web "
               "renders the examples when it shows the card (forget_by_text.render_examples), and a chat "
               "app's card lists forms and counts only (the recall fixes' review, H3, 2026-12-02). The "
               "chat store and the turn journal keep each note as a reference (its code, a forget's call "
               "and fingerprint; card_notes.cards_for_storage), chats written before rewritten once "
               "(session_manager._rewrite_card_notes, again when a restored store brings them back): no "
               "third copy of the forms (the recheck of 6431a0629)",
        export="", excluded="approval records, not memory",
        retention="hitl_gates.db: 90 days after the decision; a checkpoint as its chat's",
    ),
    MemoryStore(
        "repeat cards (hitl_gates.db payload, the checkpoint's interrupt)", "external", "retention", "names_only",
        forget="a card that asks before an outside action might repeat an earlier one holds when that one "
               "ran, its tool and where it went (the call's destination fields) and the receipt ids it "
               "names -- never what that call returned (effect_journal.Repeat.note, the run-4 review). "
               "The chat store and the turn journal keep its note as a reference (its code; "
               "card_notes.cards_for_storage)",
        export="", excluded="approval records, not memory",
        retention="hitl_gates.db: 90 days after the decision; a checkpoint as its chat's",
    ),
    MemoryStore(
        "tool receipts (tool_effects.db)", "external", "forget", "turn_text",
        forget="effect_journal.forget_turn_receipts / forget_thread_receipts: forgetting a turn removes its "
               "receipts (each holds what its call returned, when and where it went) and the answers "
               "given about them; forgetting a chat on any path (the Forget button, /memory off confirm, "
               "the forget journal's replay after a restore) and deleting it remove all of the chat's. An "
               "unknown outcome no card answered -- started, or reported unknown by its tool -- stays as a "
               "tombstone with no words (tool, times, space, thread: effect_journal._tombstone): the same "
               "tool still asks first",
        export="", excluded="what Kazma's actions returned, kept to never repeat one unasked",
        retention="receipts 90 days (effect_journal.COMPLETED_RETENTION_DAYS); an unanswered unknown "
                  "outcome after it as a tombstone",
    ),
    MemoryStore(
        "task ledgers (task_ledgers.db)", "external", "forget", "turn_text",
        forget="task_ledger.scrub_ledger_for_forget: forgetting a turn, mentions (whatever memory holds: "
               "a record is read even when no memory holds the words), or a chat, or rewinding/aborting, "
               "blanks goal, next_action, superseded_by, steps, findings, open_questions, steer_inbox and "
               "waiting_on (a forget by text matches the record's words as written, task_ledger.record_text, "
               "never its stored JSON), stops any runtime task, asks each child run it still names as "
               "running to stop where it runs (task_stop.stop_children_soon) and bumps stop_gen -- for "
               "threads of the forget's own space (scrub_thread holds them to threads.keys_of_space, "
               "2026-12). A chat deleted, cleared, erased with its space or removed by the chat store's "
               "limit loses its whole record whatever ran (chat_runs_end.RECORD_GOES). A chat kept out of "
               "memory keeps its task record like its history and runs its tasks (owner, 2026-12-08); "
               "keeping it out with its past forgotten (forget_chat) clears the record",
        export="", excluded="the chat's task plan, not memory",
    ),
    MemoryStore(
        "chat store and checkpoints", "external", "retention", "turn_text",
        forget="not memory: forgetting a memory does not delete the conversation (§15I)",
        export="", excluded="the conversation itself",
    ),
    MemoryStore(
        "councils (council.db)", "external", "retention", "turn_text",
        forget="not memory: nothing from a council enters memory, and Forget does not search councils; "
               "deleting a council removes every row of it (kazma_core.council.store.delete_council)",
        export="", excluded="a council is not memory: it is kept with its space's stores",
    ),
)

def _external_space_rules() -> dict[str, Any]:
    from kazma_core.store_registry import SpaceRule

    return {
        "forget journal (memory_forget_journal.db)": ("memory_forget_journal.db",),
        "remote vector index": SpaceRule(
            "derived",
            why="the vectors of memories and facts: each is stored with its row's space, a search "
                "names one space, and a forget deletes by id and space",
            today="apart"),
        "Postgres state mirror (kazma_episodes, kazma_beliefs)": SpaceRule(
            "row",
            content={
                "kazma_episodes": ("user_text", "assistant_text", "summary_text", "metadata_json"),
                "kazma_beliefs": ("subject", "predicate", "object", "metadata_json"),
            },
            today="apart"),
        "graph backend (Neo4j edges)": SpaceRule(
            "derived",
            why="current facts as edges: every node and edge carries its fact's space, and a walk "
                "names one space",
            today="apart"),
        "time-travel snapshots (snapshots.db)": ("snapshots.db",),
        "self-improvement lessons (settings self_improvement.agent_evolution)": SpaceRule(
            "row",
            why="the owner's Soul under its own settings key, every other space's inside one "
                "document keyed by space (self_improvement.space_evolution); one Soul for an "
                "install that does not enforce Spaces",
            today="apart"),
        "forget-by-text approval cards (hitl_gates.db payload, the checkpoint's interrupt)":
            ("hitl_gates.db", "checkpoints.db"),
        "repeat cards (hitl_gates.db payload, the checkpoint's interrupt)": ("hitl_gates.db", "checkpoints.db"),
        "tool receipts (tool_effects.db)": ("tool_effects.db",),
        "task ledgers (task_ledgers.db)": ("task_ledgers.db",),
        "chat store and checkpoints": ("chat_sessions.db", "checkpoints.db"),
        "councils (council.db)": ("council.db",),
    }


#: The space rule of every :data:`EXTERNAL_STORES` entry (Spaces S1-09): a
#: ``store_registry.SpaceRule`` for a copy outside the data folder, or the
#: keys of ``store_registry.SPACE_RULES`` for one that is a store there.
#: ``tests/test_memory_spaces.py`` fails on an entry without one.
EXTERNAL_SPACE_RULES: dict[str, Any] = _external_space_rules()

#: Copies Forget cannot reach, said next to the Forget button and in the guide.
ERASURE_HORIZON: tuple[tuple[str, str], ...] = (
    ("native memory backups", "10 generations, every 6 hours"),
    ("universal backups", "7 generations"),
    ("offsite restic snapshots", "up to 12 monthly"),
    ("nightly memory exports (exports/)", "replaced every 6 hours"),
    ("the copy kept before an embedding rebuild (memory_state.db.pre_reembed)", "until the next rebuild"),
    ("the copies the operator's repair scripts keep before changing the database "
     "(memory_state.db.pre_entity_key, memory_state.db.pre_relabel, memory_state.db.pre_reopen); "
     "never carried by a migration", "until the operator removes them"),
    ("space SQLite freed in the memory databases and their write-ahead logs", "until SQLite reuses it"),
    ("approval records (hitl_gates.db): a decided card's tool arguments, which can quote a memory, "
     "a forget by text's forms (never an example of them), and a repeat card's time, tool and "
     "destination (never what the earlier call returned)", "90 days after the decision"),
    ("a chat app's approval card of a forget by text (Telegram, Discord, Slack, WhatsApp): the forms of "
     "the words the memory holds and their counts, never an example", "as the chat app keeps the message"),
    ("Kazma's Postgres dumps (backups/pg), which hold the memory mirror's tables when memory has a "
     "Postgres copy", "3 kept, one every 6 hours"),
    ("Postgres's archived write-ahead log and base backups, and their offsite copies",
     "until the base backup before them is pruned (two weekly base backups kept)"),
    ("Neo4j's own transaction logs, when Neo4j holds the memory graph", "as Neo4j keeps them (2 days by default)"),
    ("migration bundles (kazma migrate export)", "until the operator deletes them"),
    ("the backup copy in a folder the owner chose (Settings, Backup)", "the newest copies of each kind kept there"),
)

#: Tables SQLite keeps for itself.
_SQLITE_INTERNAL = ("sqlite_sequence", "sqlite_stat1", "sqlite_stat4")
#: An FTS5 table's shadow tables belong to it.
_FTS_SHADOW = ("_data", "_idx", "_config", "_docsize", "_content")


def _table_entry(name: str) -> MemoryStore | None:
    """The entry for a table of either memory database, an FTS shadow table
    under its index's entry; None when it is not declared."""
    if name in _SQLITE_INTERNAL:
        return MemoryStore(name, "state", "no_turn_text", "ids_only", forget="SQLite's own", export="",
                           excluded="SQLite's own")
    for entry in MEMORY_TABLES:
        if entry.name == name:
            return entry
    for suffix in _FTS_SHADOW:
        if name.endswith(suffix):
            return _table_entry(name[: -len(suffix)])
    return None


def exported_sections() -> set[str]:
    """Every section the memory export must have (M22)."""
    return {e.export for e in MEMORY_TABLES if e.export}
