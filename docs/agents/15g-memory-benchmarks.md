<!-- AGENTS.md, piece 15g-memory-benchmarks. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
- **Measured, not asserted (R7):** `kazma_core/memory/benchmark.py` seeds a
  private database the product's way -- turns via `episode_row`, facts via
  `mutate_belief(private=True)`, which keeps every write in that database (no
  state mirror, graph or remote vector index), and (v3) weekly
  summaries as `topic_summaries` stores them, a summary answering when it
  stands for an answering turn -- and asks the real `recall()`. CI replays bge-m3's recorded vectors
  (`tests/fixtures/memory_bench/vectors.npz`); `thresholds.json` is a
  ratchet stamped with the dataset version: `python scripts/memory_bench.py
  lock` raises it and refuses to lower it, `lock --rebaseline` is for a new
  dataset version only. A change to the dataset's texts needs `vectors`
  re-recorded with the real model. The Dashboard's golden eval seeds facts
  the same way; a case marked `needs_meaning` is skipped without an
  embedder and must pass with one. **Dataset v5 (2026-10-14, Memory audit
  M24)** adds a second set of 40 questions (`SECOND_SET`: no threshold is
  swept on it; the builder refuses one that repeats a tuning question; a
  `mixed` category asks across languages), scored apart
  (`report["second"]`, gated as `second.*`). **It is not held out**
  (renamed 2026-11-20, benchmark audit R8, the owner's decision 4): two
  decisions were taken by looking at it and it is gated in the same lock,
  so it stays gated as a second check, and only a sealed set (another
  session's questions, scored on request) may be called held out
  (`test_nothing_calls_the_second_set_held_out`: the page, the guide, the
  builder and the benchmark's docstring; the old words as the negative
  control). **The sealed set** (2026-11-20, R8, decision 4;
  `docs/plans/MEMORY_SEALED_SET.md`) is written by a session that does not
  build or tune recall, as `tests/fixtures/memory_bench/sealed_questions.json`.
  CI checks its shape only (`sealed_problems`: 8 questions or more in each of
  `SEALED_CATEGORIES`, Arabic in each but keyword, every gold id in the
  dataset, no repeat of a question the benchmark asks), never its scores:
  `scripts/memory_bench.py sealed --look "why"` is the only way it is scored
  (its question vectors recorded with the real model once, in
  `sealed_vectors.npz`), every look is logged in the lock's `sealed` section
  (date, reason, commit, the file's hash, the scores) and kept by every
  `lock`, and a look with `--decided` spends the set until its questions are
  new. The page prints the last look apart. Gate:
  `tests/test_memory_benchmark_sealed.py` (a planted set; a test that scores
  the sealed file as the negative control). An extraction benchmark
  (`benchmark_data/extraction.json`, `run_extraction_benchmark`: 72 turns
  EN/AR/mixed; the heuristic pass in CI, the model's deep pass from
  recorded replies, `tests/fixtures/memory_bench/extraction_llm.json`,
  recorded with `scripts/memory_extraction_record.py --out <fixture>
  --limit N` run by an install's own Python (it loads that install's
  `.env`; `memory_bench.py` stays env-free) -- it costs a call a turn and
  asking; a turn with no recording is an error, never "the model was
  down"). **Dataset v3 asks what part C2 changed** (2026-11-20,
  `memory_bench.EXTRACTION_C2_TURNS`, ten turns EN/AR, `new_in: 3`): a
  fact's start from the turn's day, the turn before read for context only,
  a held fact replaced, a fact ended, planted text kept out. A gold fact
  names what it asks (`since`, `replaces`, `ended`) and the model's pass
  scores it per language (`dated`, `replaced`, `ended`; `_score_c2`); a
  fact said to have ended finds only an ending (`_value_matches`). A drift
  check leaves out, named (`llm_waiting`), the turns added after its
  recording's `extraction_version`. A relabel is a file holding every
  locked reply (`reply_hashes`), re-keyed or extended. **The recording**
  (2026-11-24, the dated event lines' prompt; the one before, 2026-11-20,
  is in git): deepseek-flash, all 72 turns of v4, 5 askings each, 360
  calls; the file says what the provider counted (`usage`: 673,745 prompt
  tokens, 597,504 of them cache hits, 81,537 completion tokens, 62,583 of
  them reasoning) and names the message each turn was asked (`asked`, which
  a drift check replays by after a later message form, `_reply_key`). A
  recording of an earlier version that today's only added turns to goes on
  with those (`record_llm_extraction`). **Dataset v4 asks what an event
  leaves stored** (2026-11-24, `memory_bench.EXTRACTION_EVENT_TURNS`, sixteen
  shapes EN/AR, `new_in: 4`): a turn with `stored` is an event turn
  (`benchmark_events.is_event_turn`), scored apart from the others (the
  quick pass reads no events, and the v3 scores stay comparable) by its reply
  (`found`, `right`, `quiet`, and `on`, the day) and by what the store holds
  after the product's write path took the reply, with the chat before it
  written too (`benchmark._tell`, the write scenarios' own path): `stored`,
  `day` (the dated entries carry exactly these days), `safe` (the user's own
  facts stand, nothing pasted or someone else's is stored, what must be asked
  is asked) and `whole`. With other facts held about the turn than the model
  was shown (its `held`), nothing of it is right. The lock holds them
  as `events.<lang>.<score>`, compared exactly on the same recording; the
  event's name is not scored. Gate: `tests/test_memory_benchmark_event_turns.py`
  (a reader's replies whole in both languages; each part of the write path
  put back leaves the reply's scores where they were and the stored ones
  fall). The recording of
  2026-10-15 is kept as `extraction_llm_2026-10-15.json`: the Spaces R3
  study and the 2026-11 audits' evidence measured it. Gate:
  `tests/test_memory_benchmark_c2_turns.py` (answers with no start,
  replacement or ending, and a scorer that ignores `ended`, as negative
  controls). **Scored by value since 2026-11**
  (dataset v2, benchmark audit R1): per pass and language `found` (a gold
  fact's whole value -- equal, or whole words of it -- under its subject, or
  the relation from the other side, under any name that does not turn it
  around: a negative or past name finds only a negative or past fact),
  `named` (of those, under a listed name), `right` (kept facts not unwanted:
  a turn's `extras` are true, its `avoid` entries are never right and find
  nothing; the name is scored apart) and `quiet`; the old strict reading
  stays in each row as `recall`/`precision`, ungated. **A recording says
  what it is** (`_recording_identity`: its replies' hash, model, provider,
  date, askings, the system prompt's hash) and a recording of another prompt
  is refused (`StaleRecordingError`, also at replay time); a message the
  recording holds no reply for is its own failure, never "the model is
  down". The gate and the lock compare the locked prompt hash too: the same
  replies relabelled as another prompt's are refused, flag or not, also
  when they are keyed by another message (`replies_sha256`, the replies
  alone, `_same_replies`). **Several askings a turn** (benchmark audit R2,
  2026-11-20): a recording holds a list of replies a turn; every asking is
  scored, a score is the total over the askings (`_total_over_askings`) and
  its spread two standard errors of theirs (`_spread`, kept in the lock as
  `spread`); a new recording is locked only with `ASKINGS_STANDARD` (5)
  askings a turn and a finished recorder (`memory_bench._new_recording_problems`);
  the write scenarios replay the first asking. The recorder
  (`record_llm_extraction`, `scripts/memory_extraction_record.py --out PATH
  --limit N`) asks through the product's own `_llm_extract`, every turn's
  first asking before any second, saves after every reply with the usage
  the provider reported (`usage`) and the message each turn was asked
  (`asked`), continues its file without asking again what it has, and
  stops at its call limit (`complete`: false). Gates: `tests/test_memory_extraction_record.py`, the
  askings cases in `tests/test_memory_benchmark.py` (today's one-reply file
  refused as a new recording, the first asking alone as the controls). The lock
  (`_extraction_lock`): the quick pass is a ratchet; the model's pass
  compares exactly on the same recording, a new recording is locked only with
  `lock --new-recording "why"` and replaces the old scores exactly (written
  in `recordings`), no recording is a failure, and `lock --rebaseline`
  resets the extraction part when its dataset version changes. Gates in
  `tests/test_memory_benchmark.py`, each with its negative control (a
  renamed extractor keeps `found`; "Keep nothing" as the prompt is refused;
  the old max-of-two floor). **A prompt change waits for its recording,
  declared** (2026-11-20, framework audit part C2: its prompt changes land
  first and are recorded once, with the owner's yes). `lock --prompt-changed
  "why"` writes `extraction.pending_recording` (the prompt and message form
  it waits for, the recording it replaces, each change dated with its
  reason; `memory_bench._declare_prompt_change`); until a recording of
  today's prompt ends it, `benchmark._check_recording` answers `previous` and the
  model's pass and the write scenarios replay the old recording by turn
  through today's parser and scorer (a drift check, compared exactly), and
  the benchmarks page says those rows do not measure the new prompt. An
  undeclared change is refused as before. The deep pass's message has one
  builder for the product and the benchmark (`belief_extractor.turn_message`),
  and a recording says its form (`message_shape`; none is form 1); a new
  form is `belief_extractor.MESSAGE_SHAPE` bumped and declared like a prompt
  change. Gate: `tests/test_memory_pending_recording.py` (an undeclared
  change and a sanitizer that drops every fact as negative controls).
  **Write scenarios** (`benchmark_data/writes.json`,
  `run_write_scenarios`, 2026-11): a few turns of one chat through the write
  path in the live order (the quick pass, `extract_and_apply_beliefs_sync`;
  then the deep pass, `extract_beliefs_for_turn` with the names in use and
  `_apply_beliefs_to_v2` at the turn's time, both `private=True`), the
  model's reply to each turn recorded (an extraction turn of the same text)
  or written in its shape, and the facts that must be current and must not.
  Categories `update`, `kept_as_said`, `short`, `someone_else`, each in
  English and Arabic. Locked as they are, failures included (`writes` in
  `thresholds.json`: the share passing per category and language, and the
  failing ids): a fix is locked in, and a scenario that passed never fails
  again (`_writes_lock`; the open trust gate as the negative control).
  Explicit abstention targets (`TARGETS`, 0.6, goals not
  gates); a reviewed trade (`lock --trade "why"`, `trade_problems`: no
  score falls more than 0.05, one rises 0.05 or more, abstention never
  falls; recorded in `trades`); and two Postgres measurements under two
  names: the Postgres-primary keyword path (`tests/test_memory_pg_primary.py`,
  the Postgres job, within `PRIMARY_DELTA` of local) and the pgvector path
  (`tests/test_memory_benchmark_pg.py`, the pgvector job, held to the lock's
  `pgvector` floors both ways). The report (both backends, the second set, extraction) is
  the guide's "Benchmark report"; the measured limits at 10x and 100x are
  the guide's "Measured limits" (`tests/test_memory_scale_bench.py`).
- **A hit at the edge stops the lock** (2026-11-20, benchmark audit R4, the
  owner's decision 3). The recorded vectors keep one byte a number, so the
  model's vector is anywhere within half a rounding step of the recording,
  and another machine's model differs by about that much: q601 cleared the
  belief floor by 0.0004 and flipped in 7 of 30 such moves (audit F5).
  `lock` replays the benchmark `EDGE_DRAWS` (10) times with every recorded
  number moved inside its rounding (`_MovedEmbedder`, seeded,
  `EDGE_MOVE` = half a step) and refuses when a hit flips, naming the
  question and its margin, unless the question is on the edge list (`lock
  --edge QUESTION "why"`, `edges` in `thresholds.json`: margin, draws
  flipped, reason, since): the only exit. Never move a threshold to save one
  question. A question that no longer flips leaves the list, one that does
  not flip cannot be named, a new dataset version starts the list again;
  the questions whose shown memories change inside the rounding are listed
  in the lock (`shown`). The margin is each answer's distance to the cut
  recall applied (the floor, or the gap behind the best), read from the
  ranking itself (`recall.trace_evidence`, bound by the benchmark only),
  positive exactly when the hit holds. CI asks the draws again for the
  questions within `EDGE_WATCH` of the cut (at least three times the largest
  move a lock measured), so a change that brings a question to the edge
  without moving a score is seen. A float recording has no rounding to move
  inside: `_MovedEmbedder` refuses it until its spread is measured. Gate:
  `tests/test_memory_benchmark_edges.py` (today's dataset without q601 on
  the list refuses the lock; an unnamed flip, a wrong margin and a stale
  entry each fail the CI check).
- **pgvector in CI, measured both ways; a named skip fails** (2026-11-20,
  benchmark audit R7 and R11, the owner's decision 5). A second CI job,
  "Tests (pgvector)", runs the tests marked `pgvector` on
  `pgvector/pgvector:0.8.7-pg18` (pinned by digest), beside the plain
  `postgres:18` job (the server live runs); a test may carry both marks.
  `scripts/postgres_suite.py --marker` picks the job, and `MUST_RUN` names
  the tests each job exists for: one that skips, fails or does not run fails
  the job (read from pytest's JUnit report through `safe_xml`). Both
  Postgres jobs install `ci-light`: without numpy the Postgres-primary
  benchmark skipped on every run while AGENTS.md quoted it. **Exact against
  approximate is measured, not decided by default**: the pgvector benchmark
  asks every question with the product's search (the planner may answer
  from the HNSW index) and with index scans off on the test's own connection
  (`EXACT_OPTIONS`; the product is unchanged), and prints both
  (`PGVECTOR_MEASUREMENT`, shown by `-rP`). The product's mode is held to
  the lock's `pgvector` floors both ways; floors not marked `verified` (as
  the run made by hand on 2026-10-14 was) report a difference instead of
  failing, since every CI job is a required check.
  `memory_bench.py lock-pgvector --from LOG --run "<the run>"` locks the
  floors from a run's measurement and marks them verified, keeping the
  other search's scores (`exact_for_the_record`), which the benchmarks page
  compares. Locked from CI run 44732367729 (2026-11-20): exact and
  approximate scored the same on every measure. Gates:
  `tests/test_postgres_suite.py` (pytest alone calls the planted skip
  green: the negative control) and `tests/test_memory_benchmark_pg.py`'s
  rules without a database (the same lower run fails against verified floors
  and is only reported against unverified ones).
- **The benchmarks page says what a number rests on** (2026-11-20,
  benchmark audit R12, the owner's decision 6). The extraction lock writes
  `rests_on` (`extraction_rests_on`: per pass and language the turns, the
  gold facts, the turns with nothing to keep, and for the model's pass the
  askings, turns times the recording's askings a turn), and
  `scripts/benchmarks_page.py` prints it in a "Rests on" column; a
  model-pass row the lock does not count is refused, never printed. The page
  also prints each edge-list hit from the lock (its question, margin and
  flips). Gates: `test_the_lock_counts_what_each_extraction_row_rests_on`
  (the lock's count is the replay's; a typed count fails) and
  `tests/test_benchmarks_page.py` (a lock without the count refuses the
  page, a changed count changes it).
- **The unrelated chat says each turn once; four times the pool is
  measured too** (2026-11-21, benchmark audit R9, dataset v8). v7's pool
  was 1,060 turns of 74 messages, about fourteen copies each, and the
  thresholds were chosen on it. v8's pool is the 74 hand-written turns and
  turns a model wrote for it (`tests/fixtures/memory_bench/pool_turns.json`,
  `scripts/memory_pool_generate.py`: nothing about the person asking, no
  persona name), each once, 300 sessions (`kind: pool`); the scale pool
  (`scale` in the dataset: 900 more sessions and their weekly summaries)
  makes `benchmark.run_scale_benchmark`, locked as `scale`
  (`benchmark.SCALE_SCORES`, `memory_bench._scale_lock`). The roll-ups of
  the new pool are the planner's groups with the product's own texts
  (`ROLLUP_PROJECTS_V8`, `ROLLUP_TEXTS_V8`, written by
  `topic_rollups.rebuild_rollup`). **v5 to v7 replay exactly**: a retired
  item keeps its place in the file with `retired_in`;
  `benchmark.load_dataset` returns today's view and keeps the whole lists
  under `history`, which `dataset_as_of` and `memory_fingerprint(as_of=)`
  read. `memory_bench.py vectors` reuses the file's vectors for texts it
  holds (`--fresh` embeds all). Measured: precision 0.581 -> 0.487 and no
  unanswerable question empty (0.278 before): unrelated turns of the
  question's topic clear the floor once nothing is a copy. **Chosen again,
  unchanged** (2026-11-21, `scripts/memory_threshold_sweep.py`, evidence in
  `docs/audits/evidence/memory_thresholds_v8/`): every floor, gap and weight,
  chosen on half the questions (by category and script) with the other half
  kept to judge it, on all four stores the benchmark builds -- the store, four times
  its unrelated chat, a small store per question, the speakers' shared
  space -- by a rule fixed in the script: no answer lost on any store, then
  more unanswerable questions empty (one question is a tie), then precision
  plus MRR, then the fewest moves, and a value moves only where its grid
  neighbours lose no answer either. A turns' floor from 0.05 loses answers
  at four times the store, a gap of 0.14 or less in small stores; on the
  store alone floor 0.06 and gap 0.04 would have raised precision 0.488 ->
  0.605 (judging half 0.439 -> 0.555) and lost five answers elsewhere (judging
  half four). A sweep on one store is never the evidence for a threshold.
  Chosen a third time on 22 Nov by the memory plan's rule (`--by sets`:
  chosen on the first set alone, the second set kept apart to judge): no
  value moved, no answer lost or gained on either side. Only a judged run
  logged in `docs/audits/evidence/memory_thresholds_v8/choices.json`
  (`judge --record "why"`, `log_choice`) may set the thresholds; that run is
  its first entry. The split of `run_benchmark` into `_seeded_store` and
  `_ask_questions` left its output byte-identical (the whole report, every
  question, `helper_split_identical.json` in the same folder).
  The scale run holds within 0.02 of hit rate and MRR, precision 0.05
  lower. Gate: `tests/test_memory_benchmark_pool.py` (every
  turn once, v7's pool failing the same check as the control; v7's
  fingerprint; nothing about the person, a planted turn as control; the
  scale lock).
- **LongMemEval, measured against the world** (2026-11-21, the memory
  framework audit's part E, decision 7). `scripts/longmemeval_bench.py`:
  `sample` (100 of the 500 questions, stratified, ids in
  `tests/fixtures/longmemeval/sample.json`, seeded by hash), `split` (the
  memory plan's W0: dev 200, the sample and 100 more answerable questions,
  used to choose; report 300, never used to choose, a run on it needs
  `--look "why"` and is logged in `tests/fixtures/longmemeval/report_looks.json`;
  `tests/fixtures/longmemeval/split.json`), `retrieve` (with the free
  proxies, no model: every answer session shown, and an answer that is a
  word or a phrase found in the rounds shown, `answer_in_shown`, and in the
  block itself, `answer_in_block`; and the plain retrieval baselines,
  `plain_top`: bge-m3's 10 nearest rounds by plain cosine and BM25's 10,
  each also a reader condition, read whole)
  (each history written as the product writes a turn, one memory per round,
  dated; the real `recall()`; no model call), `answer` (one reader, the
  histories: Kazma's recall block, the same rounds read whole, the whole
  history, the oracle and the two plain baselines; LongMemEval's own judge
  prompts; the reader at the reasoning Kazma's chat runs, `--reasoning
  low` by default, with room for it, an answer cut at its limit counted;
  `--judge2` a second judge on every answer, its agreement in the result;
  a verdict kept with the model that gave it (`verdict_of`), so `rejudge`
  puts the judges in another order from the cache with no model call
  (qwen3.8-flash judges first since 22 Nov: it gave the model-read answers'
  verdict on 86 % against 60 %), `judge` asks a judge added later for the
  verdicts it lacks, and a cache keeping verdicts by place is refused until
  `tag-judges` names them; `--run` a run's own cache and result file;
  `--conditions`; a call the API
  refuses is asked again on the next run, never kept as an answer or a
  verdict, `answer_entry`; `--conditions kazma_turn` also asks each question
  through Kazma's own chat turn, `scripts/longmemeval_turn.py`, the memory
  plan's W1c: the supervisor graph with the agent's base prompt dated at the
  question's date, the recall block as a turn sends it, `memory_search`,
  `memory_read` and `memory_list` only, the run's level as
  `agent.chat_reasoning`, at most three tool rounds, nothing written after;
  its calls, tokens, tool requests and seconds in the result, one turn at a
  time), `noise` (two runs of one build: the answers that
  flip, `noise_dev.json`), `reading-sheet` and `model-read` (the answers
  read beside the judges, their disagreements first, labelled model-read:
  `model_read.json`), `translate` and `parallel` (the answerable,
  non-preference questions of dev, 200 where dev has them; dev has fewer,
  the shortfall is printed with each question left out, and the first 40
  stay the set published on 21 Nov. Their answer conversations in Gulf
  Arabic and MSA, one store; each question asked in English, in Gulf Arabic
  and in MSA. A cached translation is not asked again. A part whose JSON does
  not parse is translated one message at a time; a cut, refused or empty reply
  leaves that session uncached, unless every attempt was the provider's content
  filter (HTTP 400, read with `content_refusal`): that session is recorded as
  refused, with the reason, and `parallel` leaves out each question that needs
  it (the ids and the reason are printed and stored; the rest are measured on
  real denominators; the page prints how many were left out and why). A session
  missing for any other reason still refuses the run. `reading-check`
  writes a sheet of each new question, English and both Arabic wordings,
  outside the repository, and reads a reader's ok/wrong labels back into
  `parallel.json` as counts named with who read them). The data lives
  in a folder outside the repository (`--data`,
  checked by its SHA-256), read as untrusted and never committed; the
  result files (`retrieval.json`, `answers.json`, `parallel.json`) hold ids
  and scores only, and the benchmarks page prints them, refusing an
  end-to-end run without its two baselines and a parallel run that does
  not count its unanswered questions (each rate names its denominator). A grown
  parallel run says the plan's target (at least 95 % in each wording, the
  wordings within 3 points) as met or not met for each wording and for the
  spread. Measured: answer shown 91.5 %;
  answered 0.47 from the block, 0.77 read whole, 0.72 from the history cut
  to fit (440,000 characters; since 22 Nov `FULL_MAX_CHARS` is None, the
  reader's window holds the longest history, and the page names a cut run
  "History cut to fit"), 0.94 oracle; the parallel set, answer shown English
  91.7 %, Gulf Arabic 89.5 % and MSA 85.6 % of 181 (one question left out by
  the content filter; the plan's target, at least 95 % each and within 3
  points, is not met). On dev (22 Nov) Kazma's
  recall shows the answer's round for 90.2 % and every answering
  conversation for 82.0 % (4.5 memories, 1,080 tokens median). The plain
  baselines are measured at its size too (`plain_scores`: whole rounds
  within Kazma's median and 95th-percentile block, `size_budgets`; as many
  rounds as Kazma showed; ten): within its median block bge-m3 finds 70.1 %
  and 42.3 %, with as many rounds 89.7 % and 77.3 % (2,310 tokens), and
  passes Kazma only at ten rounds (94.8 % and 91.8 %, 5,148 tokens). On the
  six questions with no answer Kazma still shows 4.7 memories. The report
  300's starting numbers, one logged look (`retrieval_report.json`): Kazma
  92.4 % and 82.6 %; bge-m3 within its median block 70.3 % and 38.4 %, as
  many rounds 88.0 % and 81.2 %, ten rounds 97.5 % and 90.6 %; none of
  the 24 questions with no answer shows nothing. Result
  rows are written one line each (`dump_result`, `compact_row`). Most missed answers were
  shown but cut by the block's per-memory bounds (`limits.RECALL_SHOW_*`).
  The bounds measured (`scripts/recall_block_bounds.py`, evidence in
  `docs/audits/evidence/recall_block_bounds/`): 0.48 with the fixed
  bounds; every round shown whole 0.59, the budget raised to 4,000 tokens
  0.58; the best round at up to 1,500 characters around the question's
  words and the others at 500 (250 when the 1,500-token budget needs it),
  list answers too, 0.74, no line left out. That shape is built as W1a
  (room by rank, §15F, 2026-11-22) and **not yet accepted**: acceptance
  waits for W0's end-to-end dev answering and its noise run. With and
  without it on one commit, no model call: on dev 200 the answer's text is
  in the block for 0.434 of the 129 questions with a worded answer (0.302
  with the fixed bounds; 0.450 have it in the rounds shown), 17 gained and
  none lost; the block's tokens p50 1,080 -> 1,337, p95 1,317 -> 1,489,
  with the whole-block budget and room for strong hits only; making the
  block 0.34 -> 2.5 ms p50, 9.5 ms at most. Room for every hit had 0.442
  (one more answer, held by a possibly related hit) for p50 1,373. The opening kept
  (W1a's second piece) gained the one answer the stretch alone lost (a
  name in a memory's first sentence) for 8 tokens a question on average;
  its rule (no opening when the stretch alone starts inside it) was set
  after reading the one dev answer a plain opening lost. Kazma's benchmark EN/AR,
  an ordinary turn's block (675 / 1,030 tokens), the small store and the
  speakers set are unchanged (no memory there passes the fixed bounds).
  Gate: `tests/test_longmemeval_harness.py` (a history without its evidence
  round finds nothing: the control; the page's refusal with its control; no
  dataset text in a result file), `tests/test_longmemeval_turn.py` (a
  scripted stand-in model: the base prompt and the question's date first, a
  cut memory read whole, three tool rounds and no fourth with five as the
  control, the question's clock in recall with the real clock as the
  control, a refused call never judged).
- **LongMemEval written as Kazma writes it** (2026-11-27, the memory plan's
  W6 step 5, the framework audit's F-C (1)-(3)). The harness wrote each
  history's episodes alone, though every real block has facts, summaries and
  the merge. Now one seeding serves `kazma`, `kazma_whole` and `kazma_turn`
  (`longmemeval_bench.seed_from`): `answer --written LABEL` reads each
  question's store from `scripts/longmemeval_written.py`, which copies the
  question's facts store (`longmemeval_facts_pilot.py extract`, or
  `scripts/longmemeval_replay.py` from its kept replies through this
  checkout's write path, no model call) and adds, at the question's time
  with the product's own code, the summaries sweep (`queue_due_work`) and
  the queue's own tasks for what it queues, then the nightly merge
  (`run_global_reconsolidation`, the cadence's numbers, once a night the
  history spans). **Harness differences, said:** everything is written at
  the question's time, as after an import: the summaries' meaning bar
  (`_meaning_bar`) reads the whole history (it differs in most weeks, and
  would not exist yet in 38 weeks lived week by week; the groups differ in 1
  of 250 weeks), and the merge runs after every fact, so no deep pass saw a
  merged store. Days are read in UTC: the product reads weeks and months in
  the operator's zone (`topic_summaries.memory_zone`, as recall reads days),
  which the run patches. **The refusal** reads the store itself
  (`store_unfinished`: the merge's errors or a twin left current, the same
  words on the same day; a week left, queued or a summary to be written
  again, the weeks left read by the product's own `_due_periods` on the
  store at the question's time, and a week marked done whose summaries the
  store no longer holds, so a store whose summaries were deleted is refused
  with or without its week markers; a month or project roll-up the
  product's `plan_rollups` would plan, run on a throwaway copy at the
  question's time, so a deleted roll-up is refused too; a done file without
  the question's time is refused), not only the done file; rounds whose deep pass was never answered
  are said with every number (`written_with`: 144 of 12,089 on the pilot,
  the extraction's failed passes). A question whose sweeps do not settle
  says so (`--sweeps`), apart from a failed call. **The replay** finds a
  reply's "replaces fN" by subject, value and a name of the same statement
  (`fact_names.same_statement`; cross-name matches: none, counted on a
  replay at the L1 code, `ed313074-w6-5r-qwen`, whose counts equal the
  measured facts run's in every other column; the evidence writes null
  where a run did not count them), hands the pass a fact held but not shown (`refs_added`), counts a
  number it cannot place (`refs_lost`) and a round with no kept reply
  (`no_reply`). The pilot's map (`facts-pilot/map-qwen`, 24 Nov) was made by
  a scratch script of step 1's, not kept: it ran the extraction's code over
  the Qwen run's kept replies (bd40b75a) and recorded each round's reply and
  the facts shown; its own check, facts and dated events equal to the
  extraction's in all 200 stores, held; what its `unmapped_ids` counts was
  not recorded. `extract` now writes a map itself. **Measured on the
  pilot's 50** (Qwen's replies replayed at step 4's head; summaries on
  qwen3.8-flash, 1,333 calls, about $1.13): 1,275 weekly summaries, 49 month
  and 3 project roll-ups, 20 twins merged; 10 questions hold no ended week.
  20 of 50 blocks show a summary (27 lines; recall returned 38), and exactly
  those 20 differ from the facts-only block; the merge changed no fact line.
  Answered twice on eb58ed364's blocks (reader qwen3.7-plus, judges
  qwen3.8-flash and qwen3.7-plus; `answers_dev_w6-5.json`, `_noise.json`):
  0.78 written, 0.74 facts alone, 0.58 episodes alone in both runs, but the
  written-against-facts gap is the reader's noise: most of it comes from
  88432d0a_abs and gpt4_5501fe77, whose prompts were byte-identical in both
  conditions, and on the 20 blocks that show a summary written answered 17
  and 18, facts alone 18 and 18. 9bbe84a2 was lost in the main run,
  gpt4_2d58bcd6 against the episodes in the noise run. The harness, not a
  gain, is the step's value. It found a recall fault, fixed with it
  (`recall._room_by_rank`, §15 F): a summary no step could fit still shrank
  the excerpts (822 -> 623 characters, gpt4_1d80365e and gpt4_61e13b3c).
  Rebuilt with the fix, 7 written and 5 facts-only blocks differ from the
  answered ones (eb58ed364's): the same memories and lines, a wider first
  conversation (619-629 -> 709-926 characters), the answer's words in each
  as before; the evidence's note names them. Labels and months of a summary
  come from its key ("2026-W23", "2026-06"), so a week a server wrote in its
  own local time keeps its name and month in any operator zone (the delta
  review's B).
  Counts: `docs/audits/evidence/memory_ingestion/pilot_written.json`, made by
  `longmemeval_written.py --evidence`. Gates: `tests/test_longmemeval_written.py`
  (a scripted model: facts, one summary and the merge in the block and the
  turn; controls: today's seeding, a week not ended, the facts run's twin; a
  store lacking a step or left unfinished refuses the run),
  `tests/test_longmemeval_replay.py`, `tests/test_recall_room_by_rank.py`
  (the fault's EN and AR cases and its class), `tests/test_benchmarks_page.py`.
- **Scale and speed, no model call** (2026-11-28, the memory plan's W8).
  `scripts/memory_scale_speed.py` fills a private store with its own INSERT
  (`episode_row` and the embedder's vector inline, batch-encoded, then
  `extract_and_apply_beliefs_sync(private=True)`; no deep pass, no mirror,
  passages off; not `write_episode`). `fill_s` and the 100x gate measure that
  write cost. The store is 1, 10 and 100 times the episodes in
  `tests/fixtures/memory_bench/live_lengths.json` (the count and the length
  percentiles; the text is synthetic) and times `recall()` on a fixed English
  and Arabic question set: p50, p95, paid model calls and tokens. Those token
  counts stay 0 because recall runs `local_only` and the guard patches httpx
  only. Each size gets its own embedder wrapper, so the question's local
  embedding is counted for that size (one wrapper is served from recall's
  question-vector cache after the first). One untimed recall per size is
  `warmup_s`. `size` estimates a fill from a measured sample and `run` refuses
  100x at two hours or over. `run --keep DIR` keeps each size's filled store
  (`{factor}x.db`, its ops database, `{factor}x.json` with what it holds and
  its fill time) and reuses it when there, timing a copy each run: two
  versions of the code on one store, a fill paid once (C4). A failed priority drop is reported as `not lowered`,
  on `size` as on `run`. `scripts/longmemeval_bench.py size` counts
  LongMemEval-M's rounds, tokens and distinct embed texts (one question at a
  time; the file is not parsed whole) and estimates the embedding from a
  length-stratified sample of those distinct non-empty texts, the same set
  the estimate multiplies by. A repeated text is drawn once and an empty text
  is not drawn. The sample's batches pad across length quartiles; a retrieve
  run pads within near-equal lengths. It does not retrieve or answer. The
  file stays outside the repository. On this machine it is
  `G:\BenchData\longmemeval-2026-11-21`; the script takes `--data` and does
  not default to that path. Timed runs, 29 Nov, below normal, are in the
  plan's W8: 1x is inside the budget, 10x is over on p50 because the search
  grows with the store, and 100x was not started. LongMemEval-M was sized
  and not retrieved. Nothing is proposed to build. Gates:
  `tests/test_memory_scale_speed.py` (sizes as
  declared; a planted slow recall in p95, the same run without it as the
  control; each size of a two-factor run embeds its questions, and one shared
  wrapper leaves the second size at 0; `size` prints its priority, and a
  report that prints the fill estimate without it is the control),
  `tests/test_longmemeval_m_size.py` (a fixture; estimating from every round,
  a sample drawn from every round rather than the distinct texts, and a
  report that quotes the text, as the controls).
- **Dataset v9: the facts under the names the product holds** (2026-11-26,
  the memory plan's W6, the framework audit's F-C (5)). v8 seeded the user's
  role as `job_title` and name as `name`, names no writer of the product keeps
  (`users_names`, `name_to_file` file them as `current_role` and `name_is`), so
  the benchmark measured a store no user has and hid a miss. From v9
  (`benchmark.NAMED_AS_THE_PRODUCT_FROM`) `_seed` files each fact as the
  extraction pass does. No memory changes, so the fingerprint and the sealed
  set's `ids_hold_since` hold, and v5 to v8 replay exactly (they seed as
  before). Three facts move (f01, f04, f34); `memory_bench.py vectors`
  embedded three texts.
  - **The miss it showed:** q601 "what is it that I do for a living?" was lost
    under the product's names. The role phrase asked only "do I do for a
    living". It now takes "what (is it that) I do for a living", and "ما الذي
    أعمله لكسب عيشي؟", "شنو أسوي لكسب رزقي؟" (`fact_names.ASKED_AS_MINE`);
    never with a modal or "how" ("What should I do for a living?", "ماذا يجب
    أن أفعل لكسب رزقي؟" ask advice: step 4's review, M3, its controls in
    `tests/test_memory_benchmark_v9.py`). Kept, and said (the delta review's
    N5): "ماذا أفعل لكسب رزقي؟" and "شنو أسوي لكسب رزقي؟" are often advice too,
    and "ما أعمل لكسب رزقي" ("I don't work for my living") matches; each names
    the job, which harms little (a fact shown beside the question). With
    that, v9 against v8 loses no
    question of the benchmark (183), the small store (164) or the scale run
    (183).
  - **What moves:** h022 ("شنو فصيلة دمي؟") and h024 ("What's my brother's
    name?") still find their answer, second where it was first; both are
    near-ties, and the second set's MRR drop rests on them (step 4's review,
    L1). h022: the renamed name fact's evidence rose 0.0953 to 0.1049, and it
    now outscores the blood type by 0.0012 (0.1145 against 0.1133). h024: the
    name fact's evidence fell 0.0916 to 0.0869, exactly the cut, so it left
    the block, and the recency tie-break put x07 (0.1895) ahead of g01
    (0.1869). q006
    precision is a little lower, q1008 (small store) ranks higher. Locked
    again with `--rebaseline`: overall precision 0.4872 to 0.4868, second set
    MRR 0.7574 to 0.7347 (mixed 0.9048 to 0.7619, its two questions h022 and
    h024 of seven), small-store precision 0.6752 to 0.6771, scale second-set
    MRR 0.7305 to 0.7078, the speakers' scores up (the steps before, first
    measured here).
  - **The edge list is empty.** q601, the audit's witness at 0.0004, is found
    by its words now, far from the cut, and no hit flips inside the rounding.
    The edge gate's controls plant a flip on the hit nearest the cut
    (`tests/test_memory_benchmark_edges.py`).
  - Gate: `tests/test_memory_benchmark_v9.py` (the product's names from v9,
    v8 seeding as before as the control; every user fact of the dataset held
    under the name a product writer gives it; q601's phrase in EN, Gulf, MSA).
- **The product measures and the real-use suite** (2026-11-22, the memory
  plan's W0 and section 2.1: every memory change is gated on these before
  an outside score counts). `scripts/memory_product_measures.py`, on the
  retrieval benchmark's store with its recorded vectors: Kazma's benchmark
  in English and Arabic apart; the tokens the recall block adds to a turn
  (`format_recall_block` as the supervisor adds it, counted by
  `summarizer.estimate_tokens`; **the block the model gets is the block
  every measure builds**, 2026-11-22, the plan's finding 8: no line
  carries the channels a memory was found by -- `memory.v2.explain_recall`
  shows them in the turn's "Memory used" row -- and `format_recall_block`
  has no option that changes a line; gate
  `tests/test_recall_block_is_what_is_measured.py`, the real supervisor
  against the measures, today's tags-in-block as the control), on the store, at four times its
  unrelated chat, and where memories are as long as live's (`long`, since
  2026-11-22: the store, each conversation lengthened to a length drawn
  from live's episode lengths, `tests/fixtures/memory_bench/live_lengths.json`
  -- percentiles only, read by the script's `live-lengths` from a native
  backup of live's memory database opened immutable, never the live file --
  and padded with stopwords after its own text, so recall chooses as on the
  store); recall's time; the embedding model's time
  (`--real-embedder`); the small store. Kept in
  `tests/fixtures/memory_bench/product_measures.json` with Kazma's own share
  of the first token (`tests/e2e/test_first_token_latency.py`), shown on the
  benchmarks page. The block's tokens are deterministic and held to the
  record (`tests/test_memory_product_measures.py`, a bigger block as the
  control): a change to the block records its new numbers in the same
  commit. Baseline: a median 675 tokens a turn (711 English, 590 Arabic),
  1,030 at the 95th; no question without an answer shows nothing; recall
  96 ms, the embedding 76 ms, Kazma's first-token share 0.115 s. Where
  memories are as long as live's (answers a median 1,351 characters, 4,088
  at the 95th): 1,146 / 1,659, the largest 1,922, with W1a (872 / 1,352 /
  1,644 with the fixed bounds). The block's 1,500-token cap then bounded a
  quarter of its lines' characters, so the rules, the fence and Arabic's
  shorter tokens fell outside it and the estimate passed 1,500; since
  2026-11-22 it bounds the whole block (§15F). With room for strong hits
  only: 1,073 / 1,484 with W1a, 872 / 1,350 with the fixed bounds; split by
  the question's top hit (`block_tokens_by_evidence`), p50 strong 1,133
  against 869, weak 881 against 881, no answer 1,027 against 892 (an
  unanswerable question's top hit is often rated strong: W3 + W2's).
  `scripts/memory_real_use.py` is the browser real-use suite, run by hand at
  every stage (it needs DeepSeek and the embedding model): a private Kazma
  from this checkout (`kazma serve`, the environment scrubbed of every Kazma
  and credential variable, a temporary data folder), reached by the sidebar
  in English and in Arabic: two facts told, asked in a new chat, asked in
  other words, changed, forgotten on the Memory page (every memory its
  search finds), and never said; each answer judged with LongMemEval's
  prompts; the result (pass or fail, tokens, no reply text) in
  `docs/audits/evidence/memory_real_use/`. Baseline: every step passed in
  both languages. What it showed: a fact told once is often kept twice (the
  turn, and the model's own `memory_store` note), and with one of the two
  forgotten the fact was still answered (the first trial); a move made the
  model call `memory_invalidate`, which asks for approval; the abstention
  judge passed an Arabic reply that read "my sister" as Kazma's own. Gate:
  `tests/test_memory_real_use.py` (every kind of step in both languages, a
  suite missing one as the control; nothing of this machine's install in
  the server's environment; no reply text in a kept result).
- **The outside benchmarks, published** (the memory plan's W9, 27-29 Nov).
  `longmemeval_facts_pilot.py extract`, `longmemeval_written.py` and
  `answer` take the report split (`--questions report` / `--split report`)
  only with `--look "why"`, logged before any history is read
  (`tests/test_longmemeval_report_looks.py`). A week the provider's content
  filter refuses on every try is left unsummarized, as the product leaves a
  week whose attempts ran out (`failed`), named in the steps
  (`weeks_refused`) and on the answer row (`weeks_unsummarized`); an outage
  still leaves the question unwritten. An answer file keeps one compact row
  a question (`dump_result`), each condition's verdicts and tokens one list
  in the order its `row_lists` names (`pack_answer_run`, D1: the report
  split's 300 under eight conditions passed the size rule). Every reader
  opens one through `read_answer_run` (the page's `_result` unpacks), never
  a plain `json.loads`; `tests/test_longmemeval_harness.py` holds the round
  trip on every committed file and the readers. LoCoMo: `scripts/locomo_bench.py`, its
  speakers' mapping in its docstring (a shared space of the two speakers and
  an asker; Kazma's reply empty), scored against the original and the
  audited answers, its data and the reader prompt read from the data folder,
  never committed; `tests/test_locomo_bench.py` (the mapping through the real
  write path, a personal space as the control). The page's W9 section
  (`benchmarks_page._w9`) prints every number from its result file and says
  what a run did not ask. Known harness flaw: a resumed LoCoMo conversation
  is written again from its first message and rarely matches its kept
  replies (fact ids differ), so a crash re-asks most of a conversation.
  BEAM (`scripts/beam_bench.py`): each conversation is one personal space and
  the user is the operator; each user message and the assistant reply after
  it are one round, dated from the data's time anchors (midnight UTC; a
  session with none starts a day after the previous one, rounds a minute
  apart). Scored by BEAM's rubric judge, the mean of the points judged met,
  for every ability; there is no whole-history column (the 1M tier does not
  fit). `tests/test_beam_bench.py`. The page prints a tier's result when its
  file exists (the tier, each ability's rate with its denominator,
  unanswered questions, deep-pass failures, the CC BY-SA 4.0 attribution)
  and refuses one that does not count unanswered questions or deep-pass
  failures. GroupMemBench (`scripts/groupmembench_bench.py`): the Healthcare
  domain is one shared space, a store a channel, merged for one recall
  (`tests/test_groupmembench_bench.py`). GroupMemBench and BEAM's 1M tier
  have no result file. The page prints `W9_UNMEASURED` (the generator's
  constants) for each missing file and drops that line when the file is
  committed. It does not say the 1M tier is still running.
- **The outside benchmarks say what each number rests on** (2026-12-02, the
  recall fixes plan's A0, `docs/plans/MEMORY_RECALL_FIXES_PLAN.md`). W9's
  plain baselines were read at three to seven times Kazma's tokens, so no
  gap could say how much of it was size. Each harness (`scripts/locomo_bench.py`,
  `memoryagentbench_bench.py`, `beam_bench.py`, `groupmembench_bench.py`, and
  `longmemeval_bench.py answer`) asks four more conditions,
  `longmemeval_bench.EQUAL_SIZE`: each plain method's nearest memories read
  whole while they fit Kazma's block at its median and its 95th percentile
  over the run's questions (`fit_budget`, the rendered whole counted as the
  block is; the first memory always; `size_budgets` in the result). Every
  answer row carries the free proxies, with no model (`PROXY_FIELDS`, one
  list a retrieval condition: an evidence memory shown, from LoCoMo's
  `evidence` ids and BEAM's `source_chat_ids`, MemoryAgentBench's by its own
  match; every evidence session shown; the answer's text read, a phrase only,
  at most 8 words on BEAM and GroupMemBench; `kazma_answer_in_shown` beside
  the block) and each harness's `proxies` command writes them alone.
  `kazma_turn` (W1c's turn, `longmemeval_turn.run_turn`, through
  `ask_turns`, bound to LoCoMo's asker) runs on LoCoMo, MemoryAgentBench and
  BEAM 100K on a fixed sample of 300 drawn by category before any run
  (`draw_by_category`, the harness's `sample`, the committed
  `turn_sample*.json`, ids only); its rate is out of the sample. A judge is
  a model name on any provider the bench reaches: Google's endpoint gets its
  own thinking setting, every judge gets `THINKING_ROOM` beside its
  verdict's room (gemini-3.8-flash cannot turn thinking off), and an empty
  verdict is asked again, never kept as a "no" (`usable_verdict`). Usage
  sums bill a thinking model's reasoning as output (`billed_output`). Every
  rate of LongMemEval's answer summary is out of the questions answered
  (`<condition>_n`). The page's "recall fixes" section
  (`benchmarks_page.RECALL_FIXES_RUNS`, A1's and D1's result files) prints
  each rate with its count and refuses one without. Writes take `--bound`
  and `--level` (the deep pass's call bound and level for B1's and B1b's
  measures, `pilot.deep_pass_bound`), BEAM and GroupMemBench `--rounds N`
  (G0's priced slice), and every model call of a write is timed in
  `calls-<model>.jsonl` beside its replies (no text). Gates: each harness's
  own test runs the equal-size condition through the real recall block
  (`equal_size_problems`; ten memories put in an equal-size column past a
  size they do not fit, the control), `tests/test_benchmarks_page.py` (a
  rate with no count refuses the page), `tests/test_longmemeval_harness.py`
  (a judge on Google's endpoint; the DeepSeek judge as the control).
- **BEAM and GroupMemBench written as the product writes** (2026-12-02, the
  recall fixes plan's D2). W9 wrote their facts alone; BEAM's summarization
  ability depends on the weekly summaries. `beam_bench.py written` and
  `groupmembench_bench.py written` add, to a copy of each facts store (BEAM:
  each conversation's; GroupMemBench: the channel stores merged into the
  domain's one store, in its shared space), the weekly summaries and roll-ups
  and the nightly merge at the question's time, by the one writer
  LongMemEval's written stores use (`longmemeval_written.write_rest`;
  `nightly_merge` takes the store's tenant); `answer --written` reads them and
  says so (`WRITTEN_ALL`, `summaries_written`). The harness difference is
  LongMemEval's: everything after the facts is written at once, as after an
  import. Gates: `tests/test_beam_bench.py` and
  `tests/test_groupmembench_bench.py` (an ended week's summary in the written
  store and in the asker's block; the facts store without it, the control).
- **A paid benchmark run's stop holds for every request sent** (2026-12-03,
  the review of the A0/B1 fixes). The stop leaked where a wrapper reserved
  one call and the client under it sent more: LongMemEval's own turn
  (`_answer_turns`) was never reserved nor counted (A1 dev's 433 turn calls,
  $0.47 of its $1.14, were missing from its bill), and Kazma's provider
  resends a cut-off answer with its limit doubled and retries rate limits
  under the one reservation. Every priced client now sends through
  `scripts/bench_spend.py`: each HTTP request reserves its worst case (its
  body's characters as prompt tokens, uncached, and its whole output limit)
  before it is sent and settles to its own usage; past the stop it is never
  sent (`SpendRefusedError`, counted in `refused`). A 200 with no usage, a
  5xx and a timeout after sending are charged their reservation; a 4xx and
  a connection never made are released. `Chat` (readers and judges), the
  turn's `CountingClient(spend=...)`, the writes' `CachedModel` and the
  recorder's `_Capped` all use it, so a turn's calls are capped however many
  its supervisor makes, and the product's resends stay as the product makes
  them (measured, and reserved). A settle releases and charges in one hold
  of the lock. A run stops on `spend.stopped` (reached, or any request
  refused), never on `reached` alone: a refused deep pass reads as an outage
  to the product, and a write waiting for `reached` slept through each
  round and counted it failed. `--prices` needs `--stop-usd` on every
  script (`pilot.check_spend_args`). A run's spend is reported from each
  call's provider usage at list price. Gates:
  `tests/test_bench_spend_per_request.py` (the turn capped and counted, a
  resend past the stop never sent, a failed resend charged, no reservation
  between a release and its charge, a priced `LockedSpend` returns, every
  `--prices` script checks its stop), `tests/test_longmemeval_facts_pilot.py`
  (a refused call stops the run; every write loop stops on `stopped`).
- **A capped run fails closed** (2026-12-03, the second review). A request
  naming a model with no price was sent free; the routing prefix
  (`openai/`, `google/`, `models/`) is dropped before the lookup
  (`bench_spend.price_name`), and a model still unpriced, one a write's
  spend is not for (`Spend.models`), or one whose thinking is not held by
  its output limit (`THINKING_IN_LIMIT`, measured) is refused before it is
  sent; a price is never guessed. A client built after the cap (the
  provider's own rebuild inside a call, a key switch, the registry's routed
  or failover client) escaped it: a capped run (`open_spend_cap` with a
  stop, a capped `CachedModel`) puts one choke point on httpx's own
  transports (`bench_spend.guard_process`), refusing any request no spend
  transport reserved, to any address but a loopback one and to a loopback
  one when it is a model call. The refusal is an `httpx.ConnectError`, so a
  client that falls back on one (the embedder's files, read from their
  cache) does. Inside the question's time the turn asks the reader alone:
  no supervisor route, no live client in its place, failover off. A request
  that cost more than its reservation is logged at WARNING and stops the
  run (`overruns`). A stopped run is no result: `write_answer_run` writes it
  as `*_stopped.json` with `"stopped": true` and its spend, never over the
  result, and exits 3; the page refuses a stopped file
  (`benchmarks_page._result`). The poisoning bench's `answer` is capped
  (`--stop-usd` required unless `--no-probe`) and its `base_prompt` builds.
  Gates: `tests/test_bench_spend_second_review.py` (the five-request probe;
  a later client, a rebuilt provider, a locked route and failover refused or
  never asked; every answer result through `write_answer_run`; every turn
  client in a script capped).
- **Unpriced and uncapped means unrun** (2026-12-03, the third review).
  Every command that calls a model takes `--stop-usd` and refuses to start
  without it (`open_spend_cap`, `check_spend_args`; the answer, judge and
  translate commands, every extract and written, the recorder with
  `--provider`, `memory_real_use.py`'s judge, `recall_block_bounds.py
  --answer`), and a spend with no stop sends no request. A write's requests
  are priced by their own model's list price (`pilot.Spend.price_for`):
  `--prices` may only raise a price, and one below a model's list price is
  refused (`SpendPriceError`); the poisoning bench's deep pass and planting
  reply had shared one triple. A DeepSeek or Qwen run needs its measured
  prices and thinking behaviour in `PRICES` and `THINKING_IN_LIMIT` first.
  The process guard refuses every unmarked loopback POST (not a list of
  paths); a refused request that is no model call (a hub check) is counted
  in `refused_other`, logged, and does not stop the run; a guarded process
  sets `HF_HUB_OFFLINE` and `TRANSFORMERS_OFFLINE` while it is on. A capped
  `CachedModel` puts the guard on when it is made and refuses a client the
  cap cannot hold by request. `tests/conftest.py` undoes the guard after
  every test. Gates: `tests/test_bench_spend_third_review.py` (each model
  at its own price; every function building a `Chat` opens its cap).
- **A real-use run caps the private Kazma too** (2026-12-03, the fourth
  and fifth reviews). `scripts/memory_real_use.py` drives a private install
  in a child process. Its provider calls go through a spend proxy in the
  parent (`scripts/bench_spend_proxy.py`): the child's start-up hook
  (`scripts/bench_spend_child/sitecustomize.py`, first on its
  `PYTHONPATH`) sends every httpx request for the run's provider origin to
  the proxy, Kazma keeping the provider's own address, and the proxy sends
  it on through a `SpendTransport`, reserved against the run's one stop
  (`longmemeval_bench.SPEND`, which the judge reserves on too). What the
  fence holds, exactly (the reviews of 6287371b4 and c8d3dfc4f): in the
  private Kazma and every Python it starts that reads `PYTHONPATH`, the
  same hook's audit hook refuses every `socket.connect`, UDP send and name
  lookup except to the spend proxy's own address, the install's own
  `KAZMA_PORT` at `127.0.0.1` or `localhost`, a socket of that process that
  is listening at that very address (Windows' `socketpair`; a socket of
  ours bound to the same port number elsewhere, or a UDP one, is not) and
  the exact name `localhost` (on Windows the event loop's own `ConnectEx` and
  `WSASendTo` too), whatever client makes it (boto3, Google's sign-in
  fallback, urllib, aiohttp): a relay on this machine holding its own key
  (a debugging proxy, a LiteLLM gateway on :4000) is refused like a
  provider. The child's home, `APPDATA`, `CLOUDSDK_CONFIG` are its own,
  every `*_PROXY` variable is gone and `NO_PROXY=*` (so no registry proxy
  is read), and `KAZMA_LITELLM=0` (`HF_HOME` still names this machine's
  model cache). Each refusal is said once per kind and port on the
  install's stderr and counted in the run's report (`fence_refusals`), so
  a refused service on this machine is not read as one that is down. Not
  fenced: a Python started with `-I` (Kazma's code runner, document
  sandbox and worker, web fetchers; `-I` ignores `PYTHONPATH` and none of
  them honours a switch that would fence it) and native programs
  (Chromium, git, node). None of them is given the provider's key, but
  each could reach a relay on this machine that holds its own: no such
  relay may run during a real-use run (none of the suite's steps starts
  one of these children). The
  bound: the spend passes `--stop-usd` only by requests that cost more than
  their worst case (counted; the run stops at the first). A request's
  worst case counts every output limit's name and `n`; one with a part the
  provider fetches from an address (`scheme://`, Anthropic's
  `source: {"type": "url"}`, Gemini's `gs://` file) is refused
  (`bench_spend.unbounded`).
  The child's ledger is a second line that fails closed
  (`ChildCap.cross_check`): a ledger that cannot be read, a row whose
  model has no price (each row at its own model's price), more calls than
  the proxy sent on or refused, more cost than it counted, or a finished
  turn that left no row stops the run. The watch covers the child's whole
  life, its set-up call and its shutdown's drain included; a watcher that
  fails stops the run. A stop is checked after each language and before
  the next starts, and the judge's own refusal is one: every stop is
  written as `*_stopped.json` and exits 3, also when it ends as an
  exception (a set-up call refused before the next reading); any other
  way out, Ctrl-C included, writes `*_interrupted.json` with the spend so
  far. The child's tree is killed whole (`scripts/child_tree.py`: a
  Windows Job Object, started suspended, its members listed and killed by
  the job; POSIX, the process group recorded at the start, signalled only
  while a member held is in it; no pid is ever looked up again, so a
  reused pid is never touched; survivors said). The private Kazma's model, like the judge's, must be in
  `PRICES` and `THINKING_IN_LIMIT`, refused before Playwright loads.
  Real-use runs are not part of A1 or D1: they need a budget of their own.
  The process guard refuses every unmarked loopback method but GET and
  HEAD, and holds httpx only: no capped script imports another HTTP client
  (`tests/test_bench_spend_clients.py`). Gates:
  `tests/test_bench_spend_fourth_review.py`,
  `tests/test_bench_spend_fifth_review.py`.
- **The cap holds on Agent Platform** (2026-12-02, the merge with main's
  `--provider vertex-key` poisoning runs). The guard reads no sign-in
  header, so Google's API-key header passes through it like Bearer. A run
  that changes requests on their way out registers the change with
  `bench_spend.shape_requests` (the poisoning bench's `keep_tool_rounds`):
  a spend transport applies it before it reserves, so the request reserved
  is the request sent (under the reservation, a request grew past it).
  `memory_poisoning_bench answer` opens its cap right after its endpoint,
  before a case is read. Gate: `tests/test_bench_spend_vertex_key.py`.
