<!-- AGENTS.md, piece 15g-recall-hot-path. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
- **Nothing on the hot path parses `kazma.yaml` (S4):**
  `config_loader.install_yaml_section` -- the install root's file, parsed
  once per file version (mtime + size). Gate: `tests/test_install_yaml.py`.
- **The FTS update triggers fire on indexed columns only (S5):** an access
  bump, archive move or re-embed used to rewrite the index rows it touched.
  `ensure_primary_schema` upgrades old triggers. `tests/test_memory_fts_triggers.py`.
  With S4, recall p50 on the benchmark went 27 ms -> 8 ms.
- **One recall normalises each text and word once, and its statements do
  not grow with what it shows (C4 of the recall fixes plan, 2026-12-03;
  finding 25: 10x p50 0.182 s, over its 0.15 s budget):**
  `recall` runs inside `query_terms.normalised_once` -- each distinct text's
  `content_terms` and each distinct word's `normalised_word` worked out once,
  held for the recall alone and dropped when it ends (nothing outlives it, a
  forgotten memory's words included); `normalised_word` tries the Arabic
  article forms only on a word whose first letter can begin one. The display
  reads the rows the ranking read (`_remember_rows`, `_display_rows`: one
  statement for any it did not), the turns around every hit are one
  statement a `recall._OR_TERMS` (200) of them (`_with_neighbours`), the
  access bumps one `UPDATE ... IN` per table and count
  (`flush_access_bumps`), and the memory config is read once per recall
  (`_memory_cfg`). A statement of one OR term per item reads its items
  `_or_chunks` at a time: SQLite refuses an expression tree past 1000 deep
  (999 terms), and with 1,000 hits every line lost its follow-ups, unsaid
  (the C4 review).
  - A read that fails is a WARNING and marks the result
    (`RecallResult.beside_unread`): `memory_search` says it, in the
    question's language.
  - A recall returns at most `limits.RECALL_LIMIT_MAX` (100) of each kind,
    and `memory_search` bounds the model's limit the same way: a recall's
    id lists fail past SQLite's 32,766 variables.
  - The keyword fallback reads at most `_FALLBACK_WORDS` (900) of the
    question's words and forms. At 200 a long question's Arabic forms, which
    come after all its words, were the first to go. A read of rows of an
  id-keyed memory table by an id list writes its tenant test
  `+tenant_id = ?`: with no statistics (no ANALYZE runs on these stores)
  SQLite otherwise read a tenant index from about ten ids on -- every row of
  the tenant -- and recall's own candidate check took 20 ms a call at 10x,
  0.05 ms by the key; the same rows either way. The `+` drops the column's
  TEXT affinity, so a tenant passed as a number now matches nothing (every
  caller passes text). Gates: `tests/test_or_terms_bounded.py`. Every
  `" OR ".join` in the product joins the chunk of an `_or_chunks` loop, or
  is declared, join by join, with its bound; planted joins over hits are
  the control. 1,100 hits keep their follow-ups. `tests/test_recall_statement_count.py`
  (a recall's statements are the same for 2 hits and 6, English and Arabic;
  each text and word normalised once; every benchmark store -- Kazma's, the
  speakers set, the small store and a scale store -- gives the same results
  with the memo and without it; no statement runs per candidate or hit in a
  loop of `recall.py`, read from source, but the declared bounded loops, a
  planted per-hit statement as the control; no read by ids beside a bare
  tenant test in any package, planted reads as the control, and recall's
  candidate check planned by the key).
- **`/new` promotes, never deletes (W3):** `consolidator.promote_working_memory`.
  Every hard delete of an episode, fact or entity is declared with why
  nothing is lost (`tests/test_memory_deletes.py`); the pattern-delete
  `POST /api/settings/memory/clean` (every tool fact, every entity id
  starting with four hex letters, every turn saying "retroactive") is gone.
- **Memory never runs on the event loop (S2):** `recall`,
  `federated_search`, `build_v2_health`, `build_memory_health`,
  `search_transcripts`, `promote_working_memory` and `run_golden_eval` are
  in `_LOOP_STALL_HELPERS` (`tests/test_static_gates.py`); the supervisor's
  knowledge search, the probe and federated-search routes and the packages
  page's health card call them through `asyncio.to_thread`. The
  `memory_search` tool did not until 2026-09-27: it imported `recall as
  v2_recall`, and the gate matched names (it resolves `import ... as` now,
  which also caught the tool worker's per-call `get_hitl_config`). Every
  `/api/memory` route and every agent memory tool is now checked by
  behaviour: `tests/test_memory_routes_tenant_scope.py` traces each SQLite
  statement (`set_trace_callback`) and fails one executed while an event
  loop runs on its thread -- which also catches a connection opened in a
  thread and then used on the loop, the memory admin API's shape in 17
  routes (each is now an async shell reading the body and a `_..._sync`
  body run with `to_thread`).
- **A busy extraction pool defers a turn, never drops it (W2):** the
  post-turn body is `consolidator._run_turn_memory`; with all four threads
  busy (or no thread) the turn's question and answer go to the durable queue
  as `post_turn_memory`, which the memory worker runs with retries. A queue
  that refuses too is a WARNING and a counted `enqueue_fail`.
- **Part F: the question's time, follow-ups, lists, ids** (2026-11-21,
  framework audit F9 and F2 step 3; dataset v6). No model on this path.
  - *Time* (`memory/time_words.py`, `read_time`, EN/AR): in a question
    about the past (a past verb) a period ("last week", "in August", "قبل
    أسبوعين", "قبل ثلاث أسابيع", "السنة هذي" / "هذه السنة" / "هذا العام",
    "past 10 days", "the last 3 weeks", "آخر عشر أيام", "آخر ثلاث أسابيع",
    "الأيام العشرة الماضية", "الأسابيع الثلاثة الماضية", "بداية أغسطس" and
    "بداية شهر أغسطس") is read in the operator's zone. A counted stretch
    includes today through now, as "this week" does. A word that says when
    it was said ("yesterday", "last week", "two weeks ago", "أمس",
    "الأسبوع الماضي", "قبل أسبوعين", "in August", "في أغسطس",
    "ذكرت في شهر أغسطس", "in 2025") wins over a stretch that is the topic;
    the stretch sets the window only when no when-said reader matched. A
    stretch tied to a month ("the last 3 days of August", "آخر ٣ أيام من
    أغسطس", "من الشهر الماضي", "of last month") is that month's last days,
    and the "last month" that only closes it is not a when-said of its own.
    A stretch that is not tied keeps its own window. A month or a year
    that says when it was said wins and is the period, so recall drops it.
    One after "about" / "عن", or after the stretch, is left out of the
    time words, so recall keeps it as a search word. "كم" and "how many" are questions, not counts. "كم"
    right after "آخر" ("آخر كم يوم", "هالكم يوم", "الكم يوم اللي فاتت") is
    a few, the last few days, the same three "قبل كم يوم" counts. A few
    tied to a noun that is not a time ("the last few weeks of school",
    "آخر كم أسبوع من المدرسة") is not a period; "the last few days" still
    is. A period's words are never content words
    (`recall._without_time_words`; every question-word reader
    in recall goes through it or `_search_words`, a gate). A word that only
    shares those letters ("the last 3 emails", "قبل ثلاث صفحات", "السنة
    الدراسية", "هذي السيارة") is not a period. What was SAID in
    a period keeps only that period's turns and facts (`_turns_in_time`,
    `_facts_in_time`); what was TRUE then keeps the facts that held then,
    an earlier value included (`_belief_history`, `_held_in`). "At first",
    "before we moved" (never "before work") show a fact's earlier values
    before its current one, dated "[May 2026 to Oct 2026]".
  - *Follow-ups* (`memory/question_shape.py`): the supervisor searches a
    follow-up with the user's message before it (`standalone_query`); a
    stored follow-up is joined to its turn's line (`_with_neighbours`:
    nothing copied, so a forgotten turn leaves its neighbour's line). In a
    shared space each part shows its author, and a question ending "?"/"؟"
    joins another member's answer within five minutes (`_answered`; gate
    `tests/test_recall_shared_neighbours.py`). The chat's own turns the
    model reads are left out (`turns_in_context`, `_not_in_context`).
  - *Lists*: a request for every memory (`asks_for_all`) gets up to
    `limits.LIST_LIMIT` of each, compact, twice the gap, and a rule naming
    `memory_list` (`memory/memory_list.py`, read tier, fenced, the caller's
    tenant, a forgotten memory never listed).
  - *A count's line holds its instance* (C5 22b of the recall fixes plan,
    2026-12-03).
    - What counts: a question asking how many, or a total
      (`question_shape.asks_how_many`).
      - English: "how many", "number of", "count of", "sum of", "in total",
        "totals", "total" as a question's noun ("the total cost", "what's
        my total?"), and "the combined". "altogether", "combined", "in all"
        and "overall" count only ending a question that asks an amount or a
        count ("How much did the trips cost altogether?").
      - Arabic: "(و|ف)كم مرة", "عدد" and "مجموع" with "ال" or an owner
        ("عددهم كم؟"), "الإجمالي", "إجمالاً", "الكلي" after the noun it
        totals ("المبلغ الكلي"; alone it is "الكلى"), and "كم" before a
        noun.
      - "كم" asks how much or how long before a verb, a measure, an amount
        or "من الوقت". A measure or an amount is read with its "ال" and its
        owner taken off ("كم السعر", "كم عمرك", "كم راتبي"). A past verb is
        read by its ending ("صرفت", "صرفوا", "دفعتها", "كلفتني"); a word so
        ending is still the noun counted before a verb or a holding ("كم
        تيشيرت اشتريت؟", "كم جاكيت عندي؟"), and "ات" is a plural ("كم
        مرات"). An amount verb is read bare or with its present prefix
        ("كم دفع أبوي؟", "كم أصرف؟"). "كم لي ما" asks how long; "كم من" +
        a noun counts (MSA), and "كم من الوقت" does not. Money that is also
        counted ("فاتورة", "حساب") counts only bare before a verb or a
        holding (the C5 review's Medium and Lows, 2026-12-03).
      - Its rechecks (2026-12-03):
        - "بال" is a rate only before a unit ("كم بالشهر؟"); "كم بالون"
          counts, and بالضبط, بالتحديد and بالتقريب are read through ("كم
          بالضبط كتاب قريت؟").
        - English totals count in money, time and distance alike: a bare
          "total" ending the question or before what it totals over ("How
          long did I practice piano total this week?"), "total running
          miles", "in all" but before what it ranges over, and "overall"
          attached to the amount.
        - Gates: every total word in each kind of amount, both languages
          (`TOTAL_CONTEXTS`, with `NOT_TOTALS`), and the positive side of
          "كم", each with a control.
      - One reading of "كم", by clause (the recheck of 25b85517d: three
        rounds of patterns each broke a reading that worked). The folded
        question is split into sentences, then words. A clause runs from
        "كم", "وكم" or "فكم" to the next of them or the sentence's end
        (`_kam_clauses`). Each clause is read by its first word, adverbs
        read through (`_kam_clause_counts`):
        - nothing after it ("كم؟", "كم بالضبط؟"): how much;
        - "من" + a noun counts, "من الوقت" does not;
        - "بال" + a unit, money or a share ("كم بالريال؟", "كم بالمية
          خصم؟"): a rate or a price;
        - a measure, an amount or a verb: how much or how long;
        - any other noun is counted.
        The question counts when any clause does: "كم دفعت أمس وكم كتاب
        اشتريت؟" counts by its second clause, which a window of three
        words after the first "كم" swallowed.
      - English: in a question that asks an amount ("how much", "how
        long", "how far", "how many"), a total word counts wherever it
        stands ("How much overall did I spend?", "Combined, how far did I
        run?"). Elsewhere it counts only in its own places, above.
        - Never as a word it qualifies (the recheck of 7edff6f32): "total"
          and "combined" count at the end, before a comma, before what
          they total over, or before the clause's verb or subject;
          "overall" right after or before the amount, set off by a comma,
          at the end, or before a time ("this month"). "How long was the
          total eclipse?", "How much is a total station survey?", "How far
          was the hotel overall from the beach?" read as no count. "The
          combined" counts only before what it totals ("the combined page
          count").
      - "كم" before a noun with the article, a holding, "حق" or a verb of
        how long or how far asks how much (the recheck of 7edff6f32):
        - "كم" counts an indefinite noun ("كم كتاب"). After the article it
          asks what the noun comes to: "كم النتيجة؟", "كم الحين الساعة؟",
          and "كم الكتب اللي قريت؟" (how much were the books). Words that
          start with "أل", folded the same ("ألف", "ألبوم"), are read as
          before.
        - "كم عندك؟", "كم معك؟", "كم حقه؟": how much.
        - "نمت", "رحت", "جيت", a third person's past ("استمر", "دام",
          "نام", "مشى", "سافر") and a present ("تبي", "يبي", "يطول",
          "بيطول"): "كم نمت أمس؟" reads as "How long did I sleep
          yesterday?" does. Other verbs are read by their ending or prefix.
        - A verb with neither is read by its subject after it (2026-12-04,
          `_kam_verb_by_its_subject`; it read as "how many" while its twin
          read "how long"): someone (`clause_subject.names_a_person`: a
          relative, a companion, a pronoun, never a reporting verb) or a
          name ("كم ركض أخوي؟", "كم اشتغل أحمد هناك؟"), after any bare word;
          a noun with the article only after a word shaped as a derived verb
          (`_verb_shaped`: است, ان, ت, ي, افتعل, but not the verbal nouns
          تفعيل and استفعال: "كم انتظر الولد؟", "كم تأخر الباص؟"; "كم تقرير
          الفريق؟" counts). After the subject only a time, a place or an
          adverb may follow ("كم ركض أخوي أمس؟", "هناك"); any other word is
          the counted noun's own verb ("كم كتاب أخوي قرأ؟", "كم سهم أبوي
          اشترى؟": the review of f26a7b86c found these read as no count).
          Still counts: a person counted ("كم ولد أخوك؟", "كم بنت أحمد؟"),
          a unit or a word in "ة" ("كم ساعة الرحلة؟", "كم صفحة الكتاب؟"), a
          time after the word ("كم كتاب اليوم؟"), a reporting verb ("كم كتاب
          قال أبوي إنه قرا؟"), and a part of a definite whole ("كم طابق
          الكيكة ومن وين؟", the benchmark's q1004). Known limits: a short
          verb before the article ("كم سهر الولد؟"), a verb alone ("كم
          ركض؟"), and a verb with more than a time or a place after its
          subject ("كم انتظر الولد في المطار؟") read as counts. Measured: of
          the 351 "كم" strings in the repository's text (both benchmarks, the
          fixtures, the tests), none outside the rule's own examples reads
          differently. Gate: the bare verbs, the subjects (with a time or a
          place after them) and the counts kept are the test's own words, at
          every place, each with an English twin; controls: the rule off,
          any word before the article, no units, anything after the subject,
          the verbal nouns as verbs, reporting verbs as people, people
          counted as verbs.
        - Measures added: "مرتب", "حرارة", "سرعة", "نتيجة", "معدل", "كمية",
          "فرق".
      - Gates (`tests/test_memory_gathered_line.py`), from word lists the
        test owns, not the module's: nouns, amounts, verbs, units and
        adverbs after "كم", at the start, mid-question, at the end and as
        a second clause. English total words, read from the patterns, in
        money, time and distance at the start, the middle, the end and
        after a comma, each with its Arabic twin. Each gate has controls
        (first clause only, no money units, no adverbs; total words only
        in their own places). A negative gate asks "كم" before words the
        module's lists do not hold: measures with the article and past
        verbs, at every place, with controls (no article rule, no verb
        endings). Every word "كم" reads as no count, the verbs and "حق"
        included, has an English twin.
      - Every count reading that changed from f88e5ac7a to the recheck's
        tip, with a verdict on each: 285, all on test questions and all
        right; LongMemEval's 864 questions read as before.
    - What changes: its possibly related lines are cut around the question's
      words, or the passage that brought them, at `RECALL_OTHER_LEAST`
      (`recall._gathered`, `RecallResult.gathering`), not from their start.
    - What does not: the count reading lists nothing and lowers no floor.
      Gathering below the floor (22a) cost locked precision and was
      declined, and so was a count read as a list, which showed a
      neighbour's wedding for "كم حفلة غنائية حضرت؟". Every other
      question's block is byte-identical.
    - Measured: dev answered 128 -> 135 of 200, none lost.
    - Gate: `tests/test_memory_gathered_line.py`. Every alternative of the
      count patterns is paired in English and Arabic, and every word "كم"
      reads as no count has an English twin, with its "ال" and owner forms;
      each with a planted control. The review's readings are paired rows.
  - *A list finds a word in any spelling* (`memory/word_search.py`, W6,
    2026-11-25): what was typed and memory's text are both folded and compared
    word by word, in `memory_list`, `memory_list_beliefs`,
    `memory_list_entities` and the Memory page's three searches; where the
    full-text index answers, beside it (`OR`), never instead. `memory_list`
    looked for the folded word in the unfolded text with `LIKE`: 8 of 8
    English words found, 0-1 of 8 Arabic ones in their own spelling. "My X" is
    one Arabic word and is taken off both what was typed and what was told
    ("سيارتي" and "سيارة"), except off a name (`name_alphabets.is_a_name`: "سامي"
    lists no "سام") and the few words whose ending is their own
    (`speakers._AR_NOT_MINE`: "عادي"). It was taken off only where no row held
    the word itself, and the user's own turns hold it: "سيارتي" lost the car
    (the review of step 2); a dual, a broken plural and "our" are other words.
    A typed letter and its mark are composed before marks are dropped ("café"),
    and a digit inside a Latin word is looked for in any script ("iphone١٥").
    Only a word that may be the one asked for is folded, and only for an
    Arabic word or a number: folding each turn whole took 24 s for "gpt5" in
    20,000 facts and 50,000 turns (0.3 s now; the share of letters folded is
    the gate). Columns go to the functions as bytes (`word_search.holds`): one
    row that is no text ended the search. A `LIKE`,
    `MATCH` or `instr` over memory's text in a page or tool is declared with
    why it may compare text as written. Gate:
    `tests/test_memory_lists_any_spelling.py` (English, Gulf, MSA; its
    controls lose the Arabic words and no English one).
  - *Ids*: every recalled conversation line ends "(memory e_...)", with the
    ids joined to it. A one-digit number is a word in recall's coverage
    (`content_terms(digits=True)`; off for every other reader).
  - *An incomplete recall is said*: `recall_incomplete_note` (turn note
    `memory_incomplete`); the Postgres-primary searches raise
    (`search_state_episodes(strict=True)`), so a failed mirror is a failed
    recall, never empty; every caller of `recall` / `search_with_status`
    reads `degraded` or `failed` or is declared, and `search` (empty on any
    failure) is for Kazma's own context only (gates in
    `tests/test_memory_recall_part_f.py`).
  - *Measured, not adopted*: the store's median (and 0.85-0.95 quantiles)
    as the background, word rarity, a number weight. The background is one
    number per question: it decides admission, never order, and no setting
    kept every earlier answer. The dense Gulf paraphrases need a reranker
    (decision 14).
  - *Benchmark v6*: `dense`, `follow_up`, `list`, `temporal`; each part F
    change taken out loses its category's answers
    (`tests/test_memory_benchmark_part_f.py`; `memory_bench.py vectors`
    records the raw follow-ups too, under a long recall deadline). The
    dataset records `ids_hold_since` (`benchmark.memory_fingerprint` of v5's
    own file): a sealed set written for v5 still holds, and
    `benchmark.dataset_as_of(data, 5)` is v5 exactly (what v6 added says
    `new_in`): the Spaces R3 study replays on it against the v5 lock's
    scores (`docs/audits/evidence/spaces_r3/locked_v5_scores.json`) and
    reproduces with part F's code. A memory shown on
    another's line (a joined follow-up, a replaced value) stands by that
    line's margin; a list question's margin describes no hit (siblings, the
    summary limit) and the edge test leaves it out. A new dataset version's
    pgvector floors start unverified, the local scores labelled `local`,
    until `lock-pgvector` names a CI run.

