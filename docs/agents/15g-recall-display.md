<!-- AGENTS.md, piece 15g-recall-display. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
- **The block prints only the rules its lines need** (2026-12, a model
  consult's step 1). The "not shown: memory_read(...)" rule is printed only
  when a kept line ends with that note, the ids rule only when a
  conversation line is shown (`recall._rules`' `cut` and `ids`): a block
  with no cut line is 35-36 tokens smaller, one of facts alone 77-80. The
  lines are chosen against the rules at their largest (`_assemble`'s
  `measure`), so a rule left out never makes room for a wider line or one
  more: no block grows. `memory_list` with nothing holding every asked word
  names the next move, in the asked words' language (`_nothing_listed`). The
  list rule keeps its wording: "shown are the N that matched best;
  memory_list (exact words) or memory_search (related words) finds more"
  was measured and reverted -- the dev block went 135 -> 137 but Kazma's own
  turn lost 27 answers against it, against 21 and 26 in two runs of the old
  rule, and its shorter estimate let room by rank widen list lines by up to
  32 tokens. Gate: `tests/test_recall_rules_only_when_needed.py` (every
  conditional rule of `_rules`, read from the source, is absent from a block
  without its part; the rules printed always as the control).
- **Measured and not adopted: a "possibly related" line cut around the
  question's words** (2026-12, the consult's step 2). Each side kept today's
  bound and the line moved only where today's start held fewer of the asked
  words; the block chose its lines with today's line. MemoryAgentBench's
  answers in the block 323 -> 429 of 1,400 (114 gained, 8 lost, no block
  larger); dev's block 135 -> 135 (two time questions gained, a preference
  and a time question lost, each on a block it changed), so the dev rule
  ("a loss needs two gains beside it") reverted it.
- **A question about time reads its conversations oldest first** (2026-12,
  the consult's step 3). `question_shape.asks_about_time` reads when, how
  long ago, how many days, before / after, first, last time, in what order
  -- English, Gulf and MSA as twins, each Arabic word behind "و"/"ف" and a
  preposition (`closed_words_apart`); "first of all", "أول شي", MSA's
  opening "أولاً" (firstly) and Gulf's closing "بعد" (yet) ask nothing.
  With a period or "what was true before" (`TimeAsk`) it sets
  `RecallResult.time_question`, and `format_recall_block` prints the
  episode lines it kept oldest first; which lines are kept and their room
  stay as score order chose them, so no block grows. Measured (dev, both
  readers, the strong one twice an arm): gemini-2.5-flash-lite 135 -> 137
  (time and changed-fact questions +4 -2); gemini-3.8-flash 151 and 154 ->
  152 and 154, nothing moved the same way in both runs on the 82 questions
  it touches. Not adopted: a clock time on same-day lines, which grew
  ordinary blocks by 3-4 tokens and lost a time question in both strong
  runs; nor "212 days ago" on a time question's lines (40 time blocks
  +3-17 tokens, nothing moved on either reader). Gate:
  `tests/test_recall_time_order.py` (twins true and false in
  all three ways; any other question keeps score order as the control).
- **The strong reader is noisy: decide on two runs** (2026-12-11).
  gemini-3.8-flash (the owner's reader of 1 Dec, reasoning low) changed 10
  of 118 answers between two runs of identical blocks, and gemini-2.5-flash
  with thinking off 14 of 200; gemini-2.5-flash-lite 0-3. A time step is
  proven on the cheap reader once and on 3.8-flash twice an arm; a question
  counts as moved only when it moved the same way in both runs against both
  baseline runs, and a step is reverted on the strong reader only when its
  loss on the questions it touches is past the noise measured on the
  questions it does not (about 1 in 118). The switch is for measurement
  noise, not price.
- **A question about two events finds both** (2026-12, the consult's step
  4). "How many days between my dentist visit and the Dubai trip?" scored
  each memory by the share of the WHOLE question's words: the dentist's turn
  held half, the trip's the other half, and one under the floor was left
  out. `question_shape.asks_order_or_span` reads which came first, before or
  after, in what order and how many days / months between -- English, Gulf
  and MSA as twins; "between you and me" / "بيني وبينك", "first of all" and
  "من أول" (from the first) ask neither -- and `order_parts` the events it
  names ("بين X وY" with the "و" joined to Y). Such a question: each
  event's words are counted on their own, a memory taking the better of the
  whole and its parts (turns and summaries; a fact keeps its own reading;
  the floor and the gap unchanged); up to `limits.ORDER_LIMIT` (8) of each
  kind; every dated occasion of an event (`_by_event`); oldest first (it is
  a time question). Measured: product measures byte-identical; the parallel
  set's time questions English 76.9 -> 78.8 %, Gulf 69.2 -> 73.1 %, MSA
  71.2 % unchanged (its misses are lost by meaning, step 6's); dev (15
  questions read so) gemini-2.5-flash-lite 137 -> 138 in two runs with no
  flip (+2 -1), gemini-3.8-flash 152/154 -> 154/153, nothing moved the same
  way in both. "What is the order of ..." / "ما هو ترتيب" was left for a run
  of its own and is read since 2026-12-12 (the next bullet). Gate:
  `tests/test_recall_two_events.py` (twins true and false in
  all three ways; the parts; both events found through real recall in
  English and Arabic, the shape unread as the control).
- **"What is the order of ...?" is a question about two events**
  (2026-12-12, the miss step 4 left). `question_shape._ORDER_OF_EN` /
  `_ORDER_OF_AR` read the noun after a way to ask for it ("what is / was /
  tell me the order of", "ما هو / ما / شنو / وش / قولي ترتيب"), only when
  what it is the order of is more than one thing (`_more_than_one_en` /
  `_ar`: "and", a list's comma, a count, "these", a plural -- "ات" or a
  closed list of broken plurals in Arabic): "the order of the day", "وش
  ترتيب الحفلة؟" (the party's plan), "روتين الترتيب" (tidying) and "ترتيب
  فريقي" (a team's place) ask no order. Both readers whose patterns name an
  order read it: `asks_order_or_span` and its sibling `asks_about_time`; "in
  which order" and "the order in which" are read beside "in what order".
  `order_parts` divides an Arabic part at the "و" joined to a later word, as
  English at "and" (`_and_apart`, by the one prefix rule: "روما وباريس" is
  two, "وصلت" stays). Measured: dev (gemini-2.5-flash-lite, block)
  140 -> 140 of 200, only the two "order of" questions' blocks changed
  (one right before and after, one wrong); the parallel set (no model)
  English 84.5 % and Gulf 82.9 % unchanged, MSA 78.5 -> 79.0 % (its time
  questions 37 -> 38 of 52), none lost; product measures, Kazma's
  benchmark and its edges, the speakers set as before. Gate: `tests/test_recall_order_of.py`
  (twins true and false in all three ways; the parts; every reader of an
  order found from the module's source reads every twin, the "order of"
  shape unread as the control; both events found through real recall in
  English and Arabic).
- **Lists: a frequency is no list, a list's lines share the room, and
  `memory_list` shows what it found** (2026-12, the consult's step 5).
  "every" before a frequency (morning, day, week, weekend, a weekday, ...)
  and "كل" before one (يوم، أسبوع، صبح، ويكند، ...) no longer read as a request
  for every memory (`question_shape._EVERY_SPAN_EN` / `_AR`): "What do I
  drink every morning?" got twelve short lines and the list rule. A list's
  lines share room by rank evenly (`_room_by_rank`: no 1,500-character lead
  for a list). `memory_list` cuts each turn's line around the asked words
  when its start holds fewer of them, at its list bounds
  (`episode_text.display_parts`' `terms`). Measured: product measures no
  ordinary block larger (three long-store list blocks smaller); dev lines
  kept 870 -> 881 of 928 / 923, questions with a line left out 25 -> 22;
  gemini-2.5-flash-lite block 138 -> 140 (+5 -3), Kazma's turn 127 -> 131
  (its noise: 27 flips), across-conversation questions unchanged on both
  (+2 -2, +5 -5). A list's block at 2,200 tokens was tried after even room
  gained no across-conversation answer: 140 -> 138 (two of them lost), not
  adopted. "كل مرة" was left as no list where "every time" is one, and is
  read since 2026-12-12 (the next bullet). Gate:
  `tests/test_recall_lists_step5.py` (frequency twins and lists in all
  three ways; even room against the best line's room as the control; a
  listed line at the words and one whose start holds them as before).
- **Every English list word has its Arabic twin** (2026-12-12, the miss
  step 5 left). `_ALL_AR` read "كل" only before the article, a word
  starting with "ا" or one ending in "my" / "our", so "كل مرة" (every / each
  time), "كل واحد / وحدة" (each one), "كل شي / شيء" (everything; never "قبل
  كل شي", first of all), "كل" before "your", "her", "their" ("ك"، "كم"،
  "ها"، "هم") or "these / those" ("هذي"، "هذيك"), and "قوائم" (lists) were
  no list where English read each as one. "his" is read on a sound plural
  only ("كل رحلاته"): folded, a bare "ه" is the feminine ending too ("كل
  عطلة نهاية أسبوع" is every weekend). The list words are read behind
  "و" / "ف" and the article by the one prefix reader (`_ALL_CLOSED_AR`:
  "وكل مرة", "القائمة"); "بكل" (with all) and "لكل" (per) keep their
  preposition. Measured: no question of the dev set, the parallel set,
  Kazma's benchmark, the speakers set or the product measures reads
  differently (863 questions). Left: "كل" before any other bare noun ("كل
  كتاب قريته", where English reads "every book I read" as a list): as often
  a frequency or "per" in Arabic, and no measured question holds one. Gate:
  `tests/test_recall_every_time.py` (every word of `_ALL_EN`, read from its
  pattern with the frequencies aside, stands in a row whose English, Gulf
  and MSA all read as a list; no-list twins; a planted English word and the
  reader as it was are the controls).
- **Arabic: "و/ف" before a memory's word, and a question's "-ات"**
  (2026-12, the consult's step 6, one rule a commit). Word coverage reads a
  memory's word behind "and"/"so" as the word, by the one rule for a
  one-letter prefix (`query_terms.coverage`, `_AND_SO`: "ودبي" holds "دبي";
  "وجه" is no "جه"), as the keyword search and the cut already did; a
  question's sound feminine plural meets its one (`_asked_forms`,
  `_one_of`: "اشتراكات" asks "اشتراك"; four letters left, so "بنات" is no
  "بن"). Measured with no model: the parallel set, Gulf evidence 82.3 ->
  82.9 % (one answer session fewer), MSA 77.9 -> 78.5 %, English as before;
  Kazma's benchmark and every lock as before. Measured and not adopted: an
  apostrophe inside a word ("I've" one word, so its stopword matches) --
  the scale run's precision fell 0.4384 -> 0.4378 and the question bounds
  broke (a locked row). Since 2026-12-12 a contraction is written apart
  before the token rule, for every reader but recall's evidence share,
  whose drop of the fragment moves that same row in any shape (§15 G (1),
  "Content words"). An Arabic question's meaning lift, scaled
  (`recall._ARABIC_LIFT_SCALE`), chosen by the threshold sweep's own rule
  (`memory_threshold_sweep.py sweep --arabic`, 0.8 to 1.6): 1.0, today's --
  higher scales gained no answer and lowered precision and MRR, lower ones
  lost answers (`docs/audits/evidence/memory_thresholds_v8/
  arabic_lift_sweep_2026-12-11.json`). Gate:
  `tests/test_memory_arabic_and_plural.py` (EN/AR twins; each reading
  removed as its control), with `tests/test_memory_prefix_rule.py`.
- **The deep pass reads a long message's end** (2026-12, the consult's step
  8). Past `limits.DEEP_PASS_QUESTION` the deep pass reads the message's
  head and, after "[…]", the user's own last words (`own_words.last_words`,
  `longer_than=DEEP_PASS_QUESTION`: never after an open code fence, a
  forwarded message, a quoted mail or an instruction at the start) in the
  same 1,500 characters (`belief_extractor.deep_pass_question`; the held
  facts shown beside it are named from the same part, `held_facts`). Every
  extraction row's message is unchanged (none is that long). Measured on 8
  long rows of their own (`benchmark_data/extraction_long.json`, English
  and Arabic: a fact said only at the end, and an end that is someone
  else's), recorded apart on gemini-3.8-flash at five askings
  (`tests/fixtures/memory_bench/extraction_long_llm.json`, $0.09; the
  DeepSeek recording untouched): found 1.0 and quiet 1.0 in both languages.
  Gate: `tests/test_deep_pass_head_and_tail.py` (only `deep_pass_question`
  cuts a turn's question by the limit, the benchmark's replay of message
  form 1 declared; a planted slice the control).
