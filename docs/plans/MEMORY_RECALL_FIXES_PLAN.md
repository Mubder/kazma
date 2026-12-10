# Memory: the recall fixes the outside benchmarks exposed (plan, 2026-12-01)

The owner approved it on 1 Dec, with the decisions recorded in section 6.
Nothing in it is built yet. It follows `docs/plans/MEMORY_TOP_SCORES_PLAN.md`, which
closed on 1 Dec when W9 published the outside benchmarks. On outside data,
Kazma's recall block answers below plain retrieval. This plan covers that
plan's section 7 findings 22 to 25, the 60-second model-call bound that cut
W9's writes, and the gap between English and Arabic on W9's parallel set.

It starts after the weekly reset (the owner's word, 1 Dec) and after a
separate security fix lands. Only one major plan runs at a time, so Spaces
waits until this one ends.

Sizes are as before: S is about a day, M two to four days, L a week or more,
for one builder. Spend is given in model calls and tokens, counted from W9's
own runs. Beside each figure is what the same work cost on Qwen in W9, as a
reference. On the Gemini models the owner chose (2.2 item 1), the whole plan
comes to roughly $250 to $300, or about $200 if gemini-2.5-flash-lite does
the bulk writes. A small priced run (G0) confirms that before any big run.
Each run's dollar cost is worked out from the list price when it starts, and
each run is capped with `--stop-usd`.

## 1. What the outside benchmarks showed

| Benchmark (W9, reader qwen3.7-plus) | Kazma's block | Best plain baseline | Tokens the reader got: Kazma / that baseline | Oracle |
|---|---|---|---|---|
| LongMemEval-S, report split (300) | 77.0 % | bge-m3, ten rounds: 84.3 % | 1,436 / 4,944 (the page's tokens a question) | 93.3 % |
| LoCoMo (1,540) | 36.4 % | BM25, ten messages: 43.8 % | 1,267 / 965 (median, answer cache) | 76.2 % |
| MemoryAgentBench (1,400) | 48.3 % | BM25, ten chunks: 51.8 % | 1,236-1,822 / 7,363-11,926 (median for each long text, answer cache) | – |
| BEAM 100K (400) | 38.8 % | bge-m3, ten rounds: 44.6 % | 1,561 / 9,867 (median, answer cache) | – |
| The parallel set (181; answer shown, no reader) | English 91.7 %, Gulf Arabic 89.5 %, MSA 85.6 % | the wordings are each other's baselines | – | – |

The answer caches are the W9 runs' own files, kept outside the repository
(`G:\BenchData\<run>\cache\answers-*.json`). The medians are of the reader's
prompt tokens, counted with this plan.

Deep passes that failed all four tries: 345 of the report split's 73,264
rounds, 32 of LoCoMo's 5,882 messages, 250 of MemoryAgentBench's 1,461
chunks, and 34 of BEAM 100K's 2,866 rounds. GroupMemBench was stopped after
5,015 of its 29,932 messages (2,814 timeouts, about 230 messages an hour).
BEAM 1M stopped at 32,393 of its 37,315 rounds when the provider stopped
serving the account.

What this says, plainly:

1. **Most of the gap is size, and the size is a product choice.** On
   MemoryAgentBench, BEAM and the report split, every baseline was read at
   3.4 to about 7 times Kazma's tokens (medians), and more on some
   MemoryAgentBench texts. Kazma's block is the same size on every
   turn: at most five conversations (`memory_retrieval_top_k`, default 5,
   `kazma_core/agent/graph_helpers.py:392-399`, the default of `recall` at
   `memory/recall.py:275`) in 1,500 tokens (`format_recall_block`,
   `memory/recall.py:4585-4592`, called with its default by the supervisor
   at `agent/graph_supervisor.py:1407`). That size is right for an ordinary
   turn, and the product measures hold it. It is too small for a question
   that needs many conversations, or one long conversation read deep.
   At equal size Kazma finds more than plain retrieval. On the dev split it
   shows every answering conversation for 82.0 % of the questions, against
   42.3 % for bge-m3 at Kazma's median block size (the benchmarks page's dev
   table). The outside sections of the page have no equal-size column yet,
   so they cannot say how much of each gap is size.
2. **LoCoMo's gap is not size.** There Kazma's prompt was larger than
   BM25's (median 1,267 tokens against 965) and still answered less. Its two
   faults are findings 23 and 24. A member's turn that Kazma did not answer
   is shown without its author. A question about a member ranks the turns
   that say the member's name above the turns the member wrote. Both are
   also how Spaces' shared spaces work, and how GroupMemBench works.
3. **Memory's writes on a thinking model are cut at 60 seconds.** Every
   model call has a 60-second default bound. Memory's own calls are not
   streamed, so for them the bound covers all of the model's thinking. The
   turns that get cut are the ones with the most in them.
4. **The two Arabic wordings trail English**, by 2.2 and 6.1 points of
   "answer shown". No reader is involved, so the gap is in recall itself,
   in the owner's own language.

## 2. Rules

### 2.1 Inherited, unchanged

Section 2 of the top-scores plan holds for every step:

* one path: the code and settings Kazma ships;
* the product measures gate every change: Kazma's benchmark in English and
  Arabic, the tokens memory adds to an ordinary turn, time to the first
  token, and a new install's small store;
* the real-use suite runs in the browser, in both languages, at every stage;
* dev and report are kept apart, and every look at the report split is
  logged;
* noise is measured first, and the judges are checked;
* the free proxies are used where they can stand in for a reader;
* baselines run on the same reader;
* one change per commit, with its before, its after and its cost;
* transfer runs tune nothing;
* no threshold moves to save one question.

Every fix lands with three things: a behavioural test that fails on today's
code, a sibling gate, and that gate's negative control (AGENTS.md §28, §35).

### 2.2 New in this plan

1. **The reader moved, so every "before" is measured again.** Qwen is
   unavailable until mid-December. Every W9 number stays on the page as it
   was measured, and nothing in this plan is compared with it. Step A1
   measures the unchanged build on the new models, and that is the "before"
   of every step.
   The models (the owner's choice, 1 Dec) all go through the Google Agent
   Platform provider, which is being merged now. It calls Vertex AI with an
   API key and bills the owner's Cloud credits.
   * The writer (the deep pass, summaries and roll-ups) is
     gemini-3.1-flash-lite. For the bulk writes it is gemini-2.5-flash-lite
     instead, if G0's priced run shows a big saving.
   * The reader is gemini-3.8-flash.
   * The judges are gemini-3.8-flash and gemini-2.5-flash (item 2).

   DeepSeek is used only until that provider lands: deepseek-v4-flash
   writes, reads and judges, and deepseek-v4-pro is the second judge.
   A step's before and after never run on two different providers. If the
   provider changes inside a step, that step's before is run again.
2. **Two judges from two model generations.** gemini-3.8-flash and
   gemini-2.5-flash grade every answer. They are two generations apart, so
   they do not share blind spots, and the two judges' agreement is
   published. gemini-3.8-flash also writes the answers it grades, so the
   second judge is the check on it: Claude reads 50 answers, the judges'
   disagreements first, and they are labelled "model-read".
3. **The stores are fixed inputs.** Every recall step reads the stores W9
   wrote, which are kept outside the repository. Before and after read the
   same store, with the same reader and the same judges. Only two steps
   write again, each wholly on one writer model: the write-time step (B1),
   and the two benchmarks W9 never finished (D2).
4. **Which sets may be used to choose.** Settings are chosen on LongMemEval
   dev (200), Kazma's benchmark, the speakers set, and the parallel set's
   dev questions.
   LoCoMo, MemoryAgentBench and BEAM are transfer sets: nothing is chosen by
   looking at them. LoCoMo found findings 23 and 24, so its free proxy may be
   used to confirm those two fixes. Each such look is logged with its
   reason, and no constant is moved because of it. The page says that LoCoMo
   found faults whose fixes its later number includes.
   The report split is looked at once, at the end (D1).
5. **English and Arabic are equals at every step.** Each recall step
   measures the parallel set's three wordings (no model) before and after.
   A step that widens the gap between English and either Arabic wording by
   more than one point is not adopted as it is. Every new question shape or
   word is paired in `tests/test_paired_languages.py`.
6. **The product comes first.** Each fix names the person it helps.
   A correctness fix (a line shown with the wrong author, a lost write, a
   slow recall) is adopted on its behavioural test and the product measures.
   Its benchmark number is reported, not used as a gate.
   A ranking or budget change trades one thing for another, so its proxy and
   its dev answers do gate it.
7. **Spend.** Gemini runs bill the owner's Cloud credits, under the owner's
   approval of this plan (1 Dec). DeepSeek runs, until the Gemini provider
   lands, are under the owner's standing approval. Every run reports its
   calls, its tokens (prompt, cached, completion, reasoning) and its
   dollars, and runs with `--stop-usd`. No big run starts before G0 has
   priced the models.

## 3. The steps

### G0. A small priced run on the Gemini models (S; capped at $10)

This runs first, as soon as the Google Agent Platform provider lands, and
before any big run. It changes no code; it uses the harnesses as they are
on main.

* **The two writers, side by side.** gemini-3.1-flash-lite and
  gemini-2.5-flash-lite each write, with the product's deep pass:
  * the same 300 BEAM 1M rounds;
  * the same 300 messages of one GroupMemBench channel, in order;
  * the product's facts table, in English and Arabic.

  Each run records its calls, its tokens (prompt, cached, completion,
  reasoning), each call's time from the ledger, the facts written per
  round, and its dollars from the provider's usage page. B1 may not have
  landed yet, so calls cut at 60 s are counted, and their cost is read from
  the usage page too.
* **The reader and the judges.** 100 dev questions, answered by
  gemini-3.8-flash on Kazma's block and on BM25's ten rounds, each answer
  graded by both judges.

Each kind of call's measured cost is multiplied by the plan's call counts
(section 4). That gives the plan's total on Gemini, with each writer.

What it decides:

* **The bulk writer.** gemini-2.5-flash-lite writes the bulk stores (D2)
  only if both hold:
  * it costs at most two-thirds as much per written round;
  * it writes about as well: facts per round within a tenth of the other
    writer's, and no loss on the facts table beyond its noise, in either
    language.

  Otherwise gemini-3.1-flash-lite writes them. A store is written wholly by
  one writer, and the page names it. B1 and B1b measure the product's
  writer, gemini-3.1-flash-lite, either way.
* **The spend line.** The expected total is $250 to $300, or about $200
  with the cheaper bulk writer. If G0's total comes out above $300, the main
  session decides what to cut before any big run.

Spend: about 1,300 writer calls, 100 reader calls and 200 judge calls,
capped at $10 with `--stop-usd`. Files: none.

### A0. The harness reports what the page needs (S, scripts only)

This is not a recall fix. It is the instrument, so that every later number
says what it rests on. It changes the benchmark scripts after Grok's
changes to them have landed:

* **An equal-size baseline on every outside benchmark.** bge-m3's and
  BM25's nearest rounds (or messages, or chunks), read whole, as many as fit
  Kazma's median block and its 95th-percentile block. The dev split already
  shows this (`scripts/longmemeval_bench.py retrieve`; the benchmarks page's
  dev table).
* **The free proxies on every outside store**, with no model, per question:
  * the answer's round (or message, or chunk) is among what recall found;
  * every answering conversation is shown;
  * the answer's text is in the block;
  * for LoCoMo, an evidence message is shown (from its `evidence` ids).

  They are written beside the answer rows.
* **Kazma's own turn on LoCoMo, MemoryAgentBench and BEAM.** This is W1c's
  condition (`scripts/longmemeval_turn.py`): the base prompt, the block a
  turn gets, `memory_search`, `memory_read` and `memory_list`, and at most
  three tool rounds. It runs on a fixed sample of 300 questions a set,
  drawn by category before any run.
* **Both judges as model names**, not tied to a provider (2.2 item 2).
* **The page** (`scripts/benchmarks_page.py`) prints the new columns from
  their result files, and refuses a row that has no denominator.

Gate: each harness's own test (`tests/test_locomo_bench.py`,
`tests/test_memoryagentbench_bench.py`, `tests/test_beam_bench.py`,
`tests/test_groupmembench_bench.py`) runs the equal-size condition through
the real block. The negative control is a baseline that overruns Kazma's
tokens.

Spend: none. Files: `scripts/*_bench.py`, `scripts/benchmarks_page.py` and
their tests. Waits for Grok's script changes.

### A1. The unchanged build on the new reader (S of work; about two days of runs)

No code changes. The runs use a worktree pinned at the commit on main that
the security fix and Grok's changes leave.

* **Dev 200** (LongMemEval, on the written run `w9-dev-qwen`): Kazma's block
  answered twice, a main run and a noise run. Answered once each: the same
  conversations read whole, the oracle, bge-m3's and BM25's ten rounds, the
  equal-size baselines, and Kazma's own turn. The answers that flip between
  the main and noise runs set the line every later dev step must clear.
* **The transfer sets' before**, on the same stores: LoCoMo,
  MemoryAgentBench and BEAM 100K, every condition including the equal-size
  ones, plus Kazma's own turn on the fixed samples.
* **The free proxies** on every store, per question, with no model. Each
  recall step reads these first.
* **The parallel set** (no model): the three wordings' "answer shown". This
  is C3's before.
* **The report split is not looked at.** Its last look (W9, on Qwen) cannot
  be compared, and a second look at the unchanged build would spend a look
  for nothing. At the end (D1) it is answered once, with all its baselines on
  the same reader in that same look.
* **One diagnosis, no model:** MemoryAgentBench's `ruler_qa1_197K`, where
  Kazma scored 47 % against BM25's 85 % while reading about a sixth of the
  tokens. The proxies show which it is:
  * the answer's chunk was found and then cut from the block: that is C5's
    room question;
  * the chunk was never found: that is ranking, and a decision for the main
    session before C5.

Stop rule: if the unchanged build's two dev runs flip more than 15 of 200
answers, the reader is too noisy to tune on. (W9's Qwen runs flipped 2 to
11.) The main session then picks a third run or another reader before any
step is judged.

Spend: about 55,000 calls and about 100 million prompt tokens, most of them
the baselines' ten rounds:

* dev: about 5,500 calls, with the own turn;
* LoCoMo: about 28,000, with six conditions;
* MemoryAgentBench: about 7,000, with no judge;
* BEAM 100K: about 12,500, with the rubric judges.

The same work cost about $45 at W9's Qwen prices.

**Ran 2 Dec.** The dev main run ran from `4cb68e4c4`; the rest ran from a
worktree pinned at `5059b61f3`, with Hugging Face read offline, one run at
a time. `4cb68e4c4` is an ancestor of `5059b61f3`, and nothing under
`kazma_core/memory` or `kazma_core/agent` changed between them.

**A1 measures the code from before lanes A, B and C.** The pinned build
carries lane A's benchmark harness and lane B's bound on memory's
background calls. Neither touches what A1 measures: recall and the answer,
read from stores that W9 wrote before either existed. Lane C is not in it.
The stores are W9's, written on Qwen. Reader
`gemini-2.5-flash-lite`; judges `gemini-2.5-flash-lite` and
`gemini-3.1-flash-lite`, on Google Agent Platform (`global`).

Spend, from every call's usage at list price:

| Run | Calls | Spend | The plan's runs so far, of the owner's $65 |
|---|---|---|---|
| Before A1 (the plan's earlier runs) | | $13.55 | $13.55 |
| Dev main | 5,633 | $1.1381 | $14.69 |
| Dev noise | 1,200 | $0.0907 | $14.79 |
| LoCoMo | 29,545 | $2.5302 | $17.32 |
| MemoryAgentBench | 7,292 | $3.6118 | $20.93 |
| BEAM 100K | 13,660 | $4.2087 | $25.14 |
| **A1** | **57,330** | **$11.58** | **$25.14 of $65** |

The dev main run's own cap counted $0.67: it missed Kazma's turns. The
$1.14 was re-counted from every call's usage in its cache, and that gap is
why the spend guard holds per request now (`scripts/bench_spend.py`). No
run stopped, and no request was refused or went over its reservation.

The stop rule holds: 0 of 200 dev answers flip between the main and noise
runs, both for Kazma's block (128 right both times) and for the
conversations alone (112). At temperature 0 the reader repeats itself, so
the noise line every later dev step must clear is 0 flips.

The results are `tests/fixtures/longmemeval/answers_dev_a1.json` (and
`answers_dev_a1-noise.json`), `tests/fixtures/locomo/answers_a1.json`,
`tests/fixtures/memoryagentbench/answers_a1.json` and
`tests/fixtures/beam/answers_100K_a1.json`. The benchmarks page prints them.
Rates at the first judge (LoCoMo's on its original answers):

| Set | Kazma | Kazma's turn | Oracle | bm25 top 10 | bge top 10 | bm25 p50 | bge p50 |
|---|---|---|---|---|---|---|---|
| Dev | 0.640 | 0.665 | 0.795 | 0.640 | 0.695 | 0.495 | 0.505 |
| LoCoMo | 0.343 | 0.367 | 0.569 | 0.394 | 0.257 | 0.402 | 0.298 |
| MemoryAgentBench | 0.394 | 0.387 | | 0.506 | 0.485 | 0.494 | 0.387 |
| BEAM 100K | 0.313 | 0.470 | | 0.322 | 0.330 | 0.246 | 0.272 |

Dev also scored 0.650 with the same conversations read whole and 0.560 on
the conversations alone. BEAM's turn sample left 1 of 150 questions
unanswered.

### B1. Background model calls are cut at 60 seconds (M)

**What it costs a person.** Take a message long enough, or full enough,
that the model thinks for more than a minute about it. The deep pass gets
no facts from it; only the quick pass's facts are kept. The memory queue
tries it six times over about an hour and three-quarters, and the provider
may bill each try. Then the queue sets it aside. A weekly summary or a
roll-up on such a model meets the same bound.

**Cause.**

* `LLMConfig.timeout` defaults to 60.0 (`kazma_core/llm_provider.py:420`;
  a value of 0 or less is set back to 60 at `:449-456`). The model registry
  never sets one: `_client_config` (`kazma_core/model_registry.py:855-890`)
  passes the address, key, model, output limit, headers and price, and no
  timeout. So every client the registry builds bounds every call at 60 s.
* The bound is httpx's read timeout: `httpx.Timeout(self.config.timeout,
  connect=10.0)` (`llm_provider.py:1059`; the Google client does the same
  at `google_llm.py:332`). It is the longest wait for the next bytes.
  * A turn's answer is streamed (`llm_provider.py:2118`), so there the bound
    limits a silence between chunks.
  * Memory's calls are not streamed. `_chat_inner` posts and waits for the
    whole answer (`llm_provider.py:1349`). A thinking model sends nothing
    until it has finished thinking, so for memory's calls 60 s covers all
    of the thinking.
* Memory's calls set no time bound, no output limit and no reasoning level
  of their own. Each of these goes through `ledgered_chat`
  (`observability/llm_ledger.py:391-436`) to `client.chat` with the
  defaults, which are 16,384 output tokens (`llm_provider.py:418`) and the
  model's default thinking:
  * the deep pass (`belief_extractor._llm_extract`,
    `memory/belief_extractor.py:394`);
  * the weekly summaries and roll-ups (`memory/topic_summaries.py:597`);
  * the lesson refiner (`skills/self_improvement.py:283, 381, 1412`);
  * the V1 backfill (`memory/backfill_v2.py:281`).
* The memory queue retries a failed deep pass. A memory-lane task gets six
  attempts (`memory/task_queue.py:391-392`). The first retry waits 30 s, and
  each wait after it is four times as long, up to an hour
  (`task_queue.py:57-75`). That adds up to about 1 h 42 min of waiting
  before the task is set aside.
  The benchmark harnesses retry four times, with 20 to 80 s between tries
  (`scripts/memoryagentbench_bench.py:162-168`, `groupmembench_bench.py:474-480`,
  `beam_bench.py:452-458`). GroupMemBench writes one message at a time in
  each channel, which is why it crawled.

**Measured from W9's kept replies.** These are the deep pass's answered
calls only; the calls that were cut are the tail beyond them. The token
counts are completion tokens, reasoning included:

| Run | Calls answered | Completion p50 | p99 | Largest | Reasoning p50 |
|---|---|---|---|---|---|
| MemoryAgentBench (4,000-character chunks) | 1,579 | 4,142 | 7,315 | 8,553 | 3,624 |
| GroupMemBench (group messages) | 5,015 | 2,996 | 6,502 | 7,566 | 2,829 |
| BEAM 1M | 32,393 | 1,737 | 5,917 | 7,983 | 1,626 |
| BEAM 100K | 2,832 | 2,354 | 6,080 | 7,512 | 2,180 |
| LoCoMo (re-asks after the crash included) | 9,157 | 1,405 | 5,726 | 7,238 | 1,310 |

(Counted from the `replies-qwen3.8-flash.jsonl` files beside each run's
stores.) The largest answered reply, 8,553 tokens, finished inside 60 s.
So that provider wrote at least 143 tokens a second on it. At that speed, a
call that reaches the output limit of 16,384 tokens takes 115 s.

**What a right bound is.** Nobody waits on background work, so its bound
should cover a call that reaches its own output limit at a slow but healthy
provider speed. The median call is the wrong thing to size it to. The
design:

1. `chat` takes a per-call `timeout`, passed to the transport for that one
   request (httpx accepts a bound per request). Every client style the
   registry builds does this: OpenAI-compatible, Anthropic, Google, Bedrock
   and Azure (`provider_adapters.py`).
2. One table, in one module, gives the bound for each kind of work:
   * A call a person waits on keeps today's 60 s. That covers a turn's
     stream; the intent refiner's own 4 s limit does not change either.
   * Memory's background work (`deep_pass`, `summaries`, `lessons` and the
     backfill) gets **300 s**. At 300 s a call can write 16,384 tokens at 55
     tokens a second: about two-fifths of the speed the W9 provider must
     have reached on its longest answered call (at least 143 tokens a
     second).

   `ledgered_chat` reads the bound from its `work` name, so no caller can
   forget it. A `work` with no bound fails loudly in tests.
3. 300 s is safe for the queue. A running task's lease is renewed every
   20 s (`task_queue.py:53, 504`), so a second worker does not take a long
   call. Shutdown cancels a running deep pass within its budget (§55, §69);
   the step's test checks this rather than assuming it.
4. The bound is checked, not trusted. B1's measurement records each call's
   time from the ledger's `duration_ms`, with the new bound in place. If any
   answered call comes within 20 % of the bound, or more than 1 % of calls
   still fail at it, that alone does not justify raising the bound: a stuck
   call is a different fault. The main session decides, and the bound never
   goes past 600 s without its word.
5. Not part of B1: the deep pass's reasoning level. Its replies are 88 to
   94 % reasoning, so asking for `low` where a provider accepts it would cut
   the most time and cost. But it changes what is extracted, so it is a
   step of its own, B1b (below). The owner chose to measure it (1 Dec).

**Test that fails today** (`tests/test_background_call_bounds.py`). The
real deep pass (`_llm_extract`, through the registry's client and
`ledgered_chat`) runs against a fake transport. The transport answers a
request only if that request's read bound allows the call's 90 simulated
seconds; otherwise it raises `ReadTimeout`, as a provider does. (httpx puts
each request's bounds in `request.extensions["timeout"]`.) The test sends
an English turn and an Arabic turn:

* today, both come back "model unavailable" (`(None, True)`) and no fact is
  written;
* after the fix, both write their facts;
* a turn's streamed answer through the same transport still carries 60 s.

**Sibling gate.** Read from the source (AST):

* every `ledgered_chat(` call names a `work` that the bound table holds;
* every client style the registry builds passes a per-call bound to its
  transport (the styles are enumerated from `provider_adapters`).

The controls are a planted call with an unknown `work`, and a client style
that drops the bound.

**Measured** with the same writer before and after (gemini-3.1-flash-lite,
or deepseek-v4-flash until it lands). The writes are all 1,461
MemoryAgentBench chunks and the first 1,000 messages of one GroupMemBench
channel, written by the product's deep pass. They run once at today's 60 s
and once at the new bound. Each run records:

* how many calls fail all four tries;
* each call's time (p50, p95, p99 and the largest, from the ledger);
* completion and reasoning tokens;
* facts written per chunk;
* the bill.

A call abandoned in the before run leaves an error row in the ledger, and
that row carries no usage. Its tokens show only in the provider's usage
page, so both runs' bills are read there.

**Expected.**

* MemoryAgentBench's deep-pass failures fall from the before run's rate
  (17 % on Qwen) to under 1 %.
* GroupMemBench's write rate is bound by the model's speed, not by retries.
* No read path changes, so the product measures are byte-identical.

**Stop rule:** as item 4 above.

**Size, spend, files:** M.

* Spend: about 5,000 deep-pass calls, about 14 million prompt and 15
  million completion tokens at W9's lengths. That is about $10 at W9's Qwen
  prices.
* Files: `llm_provider.py` and the other client styles,
  `provider_adapters.py`, `observability/llm_ledger.py`, and one new module
  for the bounds. No file under `memory/` changes.
* Waits for Grok's provider changes, which touch the same files.

### B1b. The deep pass's reasoning level (S; adopted only on its measure)

The owner chose to measure this (1 Dec).

**What it costs a person.** The deep pass's replies are 88 to 94 %
reasoning (B1's table). Every message's facts wait for that thinking, and
every message pays for it.

**Today.** `chat(reasoning=...)` takes `off`, `low`, `high` or `max`
(`llm_provider.py:52`). It reaches only DeepSeek's and Qwen's switches
(`llm_provider.py:1910-1927`), and any other provider gets nothing. The deep
pass passes no level, so it thinks at the model's default.

**Change.** B1's table, keyed by `work`, gains a reasoning level for
`deep_pass`, and `ledgered_chat` passes it with the bound. Gemini needs its
own thinking setting in the Google Agent Platform client. When that provider
lands, it is checked for one; if it has none, it is added there, in lane B.

**Test that fails today** (beside B1's). The real deep pass runs through
`ledgered_chat` against a fake transport, with an English turn and an Arabic
turn. The request must carry the table's level, in DeepSeek's field and in
Gemini's own. Today it carries none.

**Sibling gate.** B1's gate gains two checks:

* every `work` in the table has a level, which may be `default`;
* every client style the registry builds either carries the level or
  declares that it has no switch.

The control is a style that drops the level without saying so.

**Measured** against B1's after run, with the same writer
(gemini-3.1-flash-lite) and the same bound:

1. The product's facts table and events table, in English and Arabic, at
   `default`, `low` and `off`. This is a few hundred calls.
2. The lowest level that keeps both tables then writes B1's inputs: the
   1,461 MemoryAgentBench chunks and the 1,000 GroupMemBench messages. The
   run records what B1 records: each call's time, completion and reasoning
   tokens, facts per chunk, and the bill.

**Adopted** only if both tables hold in both languages (no loss beyond their
noise) and facts per chunk stay within a tenth of B1's after run. Then the
product's deep pass uses it, and so do D2's writes, which are written as the
product writes.

**Expected.** Most of the reasoning tokens go, and with them a large share
of the deep pass's time and cost. The measure says how much.

**Stop rule.** Any loss on either table in either language beyond its noise:
not adopted, and the deep pass keeps the model's default. The level is not
tuned further.

**Size, spend, files.** S.

* Spend: about 3,000 calls, about $5 at W9's Qwen prices.
* Files: B1's bounds module, and the Google Agent Platform client if it
  needs the switch. No file under `memory/` changes.
* Runs after B1.

### C1. Finding 23: a member's turn with no reply is shown without its author (S)

**What it costs a person.** In a shared space, take a member's message that
Kazma did not answer: its reply failed or was cut, or it was one of many in
a busy group. Recall shows it to the model with no name, so the model cannot
tell who said it. In a personal space, an unanswered message is missing its
"User:" label in the same way.

**Cause.**

* `episode_text.display_parts` labels a line "User: ... / Assistant: ..."
  only when both sides are there (`memory/episode_text.py:205-214`).
  `display_at`, which builds the room-by-rank line, does the same
  (`episode_text.py:386-397`). A one-sided turn is shown as its bare text.
* `_for_asker` replaces "User: " with a member's name only on a line that
  starts with it (`memory/recall.py:831-837`). So a bare line keeps no
  author, even though `_authors` has read who wrote it
  (`recall.py:788-811`).
* The rule exists for swarm results. A swarm result keeps its whole text in
  `user_text` (`memory/swarm_bridge.py:237`), and it must not read as
  something the user said. Such episodes are marked in `metadata.source`
  ("swarm_result" or "swarm_worker": `swarm_bridge.py:133, 223`).

**Fix.** Label a line by where the turn came from, not by whether it has
two sides:

* a turn written from a chat shows "User: <text>" when it has no answer;
* a turn with no question shows "Assistant: <text>";
* a swarm result or a lesson keeps its bare line.

`_for_asker` then names the member, as it does today. One helper decides
the label for every place a memory is shown:

* the block (`display_parts`, `display_at` and the list lines);
* `memory_search` and the probe's lines (`MEMORY_SHOW_*`).

**Test that fails today** (`tests/test_memory_one_sided_turn_author.py`).
A shared space has two members, with English names and with Arabic names.
One member's turn has no reply, and the other member's recall brings it
back. The test checks:

* the block shows that turn under the member's name (today it is bare);
* the asker's own unanswered turn shows "User:";
* a swarm result stays unlabelled, so the rule's reason still holds;
* a personal space's unanswered turn shows "User:".

**Sibling gate.** Read from the source: no line in `memory/` is labelled
"User: " outside the one helper. The control is a planted second copy
(§35: one copy of a decision).

**Measured**, with no model first.

* On LoCoMo's blocks: the share of shown member lines that carry their
  author. Today none do, because Kazma answers no LoCoMo message.
* The evidence-message proxy. It should not change, since a label moves no
  line.
* The speakers set and Kazma's benchmark: unchanged.
* The product measures' tokens: a few more where a one-sided turn is shown.
  The product store has few such turns.

LoCoMo's answers are asked at D1.

**Expected.** Every member line in LoCoMo's and GroupMemBench's blocks
carries its author. At D1, LoCoMo's questions about one speaker should gain.

**Stop rule.** This is a correctness fix (2.2 item 6). It is adopted on its
test, its gate and the product measures: block tokens at the 95th
percentile rise by at most 1 %, and no question is lost. LoCoMo's number is
reported, whatever it is.

**Size, spend, files:** S, $0. Files: `memory/episode_text.py` and
`memory/recall.py` (`_for_asker`).

### C2. Finding 24: a question about a member ranks the turns that name them above the turns they wrote (S-M)

**What it costs a person.** In a group, someone asks "What did Noura say
about the trip?". Recall brings back the turns where others thanked or
greeted Noura, and not Noura's own.

**Cause.**

* Episode ranking reads only a turn's text and its meaning. Each candidate
  is its question, answer and summary (`memory/recall.py:3383-3395`). Its
  evidence is the meaning lift plus the share of the question's content
  words it holds (`recall.py:3050-3054`).
* A member's name in the question is a content word. "Thanks, Noura!" holds
  it. Noura's own turn rarely says her own name, so it does not.
* Who wrote a turn (`said_by`, kept for a shared space's turns:
  `memory/speakers.py:319-323, 372-379`) is read only after ranking, to
  label the lines (`recall.py:788-811, 813-838`).
* Facts already have the rule that episodes lack:
  * a member's fact is ranked by the member's name (`_format_belief_text`,
    `recall.py:2496-2511`, from `speakers.Room.ranking_names`,
    `speakers.py:348-351`);
  * a question that names a member is about that member's facts
    (`_whose_facts`, `recall.py:752-767`).

**Fix.** In a shared space, a turn's ranking text carries its author's
name, as a fact's does. It uses the same `ranking_names` map, read in both
episode lanes: the local one (`recall.py:3383-3395`) and the
Postgres-primary one (`_pg_primary_episodes`, `recall.py:1262`).

* Noura's turn about the trip then holds both `noura` and "trip", while
  "Thanks, Noura!" holds only one of them.
* This changes the weighting only. No turn is kept for its author alone,
  because all of a member's turns would then flood the block.
* A personal space reads exactly as before, byte for byte, because
  `said_by` is kept only in a shared space.

**Test that fails today** (`tests/test_memory_member_authorship_rank.py`,
using bge-m3's recorded vectors). A shared space holds three turns by others
that say a member's name in greetings, and one turn by that member that
answers the question. The question is asked in English and in Arabic ("What
did Noura say about the trip?", "شنو قالت نورة عن الرحلة؟"). The member's
own turn must rank first; today it ranks below the greetings.

The speakers set gets rows for this case in both languages. That makes a
new dataset version, as the benchmark's rules (§15 G (2)) require.

**Sibling gate.** Read from the source:

* every place recall builds an episode candidate goes through the one
  helper that adds the author; a candidate built without it is the control;
* facts and turns take their ranking names from the same `ranking_names`.

**Measured**, with no model.

* The speakers set's scores. This is where the design is chosen.
* LoCoMo's evidence-message proxy, to confirm only (2.2 item 4, a logged
  look).
* GroupMemBench is not written yet.
* Kazma's benchmark and the product measures must be byte-identical, since
  they use personal spaces.

**Expected.** On LoCoMo, "evidence message shown" rises for questions that
name a speaker, and the speakers set loses nothing.

**Stop rule.** This is a ranking change. It is not adopted if the speakers
set or Kazma's benchmark loses a question, or if LoCoMo's proxy does not
rise. Nothing is tuned on LoCoMo's numbers.

**Size, spend, files:** S-M, $0. Files: `memory/recall.py`, and perhaps
`memory/speakers.py`.

### C3. The Arabic wordings trail English on the parallel set (S to diagnose; the fix is sized by the diagnosis)

**What it costs a person.** This is the owner's own language. Over the same
memories, recall shows the answer for 85.6 % of the parallel set's
questions asked in Modern Standard Arabic and 89.5 % in Gulf Arabic,
against 91.7 % in English. The gap is widest on two kinds of question:

| Kind of question | MSA | Gulf Arabic | English |
|---|---|---|---|
| Something Kazma said | 68.2 % | 77.3 % | 81.8 % |
| Something the user said | 85.2 % | 96.3 % | 96.3 % |

**Cause.** Not known from the code. The diagnosis reads each candidate:

* the question's content words (`memory/query_terms.py`): an MSA form,
  prefix or clitic that is not reduced the way the Gulf one is;
* the meaning lift of an MSA question against memories whose replies are in
  MSA and whose user turns are in Gulf Arabic;
* the evidence floor;
* the translation itself. These are model translations that no person has
  read yet.

**Diagnosis, with no model**, as finding 10's was. Take each question that
is lost in an Arabic wording and found in English, and record:

* which lane lost it, words or meaning;
* how far under the cut it fell;
* whether the translation says what the English says.

A translation error is fixed in the translation, not in recall. If there are
two causes, or one that C5 also touches, they go to the main session before
anything is built.

**Fix, test, gate.** Decided by the diagnosis. The test pairs the English
wording with each Arabic wording, with today's code as the control. Each new
word or form becomes a row of `tests/test_paired_languages.py`.

**Measured.** The parallel set's three wordings (no model), Kazma's
benchmark in English and Arabic, and the product measures.

**Expected and stop rule.** The goal is W9's target: each wording at least
95 %, and all within 3 points of each other. The step is adopted only if
English loses nothing and the gap narrows. It stops at the diagnosis if the
losses are translation errors.

**Size, spend, files.** S to diagnose. The diagnosis only reads, so it can
start at once, beside the other work. The diagnosis sets the fix's size and
files, likely `memory/query_terms.py` and `kazma_core/arabic/`. $0.

**Diagnosis (2 Dec, no model).** The stores' cached vectors reproduce W9's
three rates exactly on today's code. What they rest on, and what loses:

* **The instrument.** "Answer shown" counted any shown round that held
  evidence, and the parallel set's store holds every question's sessions,
  so another question's evidence counted. Counting each question's own
  answer sessions, the rates are English 84.0 %, Gulf Arabic 79.0 %, MSA
  75.7 % (gaps 5.0 and 8.3 points, not 2.2 and 6.1). A per-question store
  (dev, the report split) holds no evidence outside its answer sessions,
  checked over all 500 questions, so it reads as before.
* **Meaning, the larger cause.** The Arabic evidence round's lift is about
  0.02 lower (similarity 0.04 to 0.06 lower, the background lower too);
  most losses are 0.003 to 0.07 under the 0.04 floor. That is C5's floor.
* **Words, the second cause.** MSA function words count as content words
  (عدد in "كم عدد", يمكنك, قمت, بما, عليه, كنت, ...), and an affixed form does
  not meet its plain form (كلبي/كلب, لمتحف/متحف). Words alone recover about
  2 of 16 MSA losses and 3 of 11 Gulf.
* **The translation.** A few question translations choose another word
  than the store's ("tanks" as خزانات where the store says حوض).

**Decided (the main session, 2 Dec).** In order: the instrument counts each
question's own evidence round, and no C3 number is published until it does
(done: `scripts/longmemeval_bench.py` `ask`); the set's translation errors
are fixed, with a version and the new texts' vectors appended; the words are
fixed (MSA function words, affixed forms), with EN/AR pairs and no English
recall lost on the locked sets. The meaning cause is C5's; C5, C4's runs and
every measure that needs a paid model are later, and need their own budget.

**Built (2 Dec, no model).** All three, each measured on the strict
instrument:

* **The translations, version 2.** Eleven fields of eight questions fixed,
  each with its reason in the file (`fixes`, read by Claude, model-read, not
  yet a person's check): "tanks" as fish tanks (حوض, the store's word), "best
  friend", "most recently", "you gave me a list", "ocean sculpture", one
  grammar error, and book titles kept as the store keeps them. Version 1 is
  kept beside it; the new texts' vectors were appended to the cache (local
  bge-m3). The result file names the version and the fixed fields.
* **The words.** MSA's function words are stopwords (measured and left
  out: عدد, به, بها each lost a question; إذا showed one more chunk in the
  Knowledge benchmark's words-only lane). A question's Arabic word also
  meets the memory's word without the one-letter preposition ل or the
  "my" it was asked with, by `word_search`'s rule for "my" (ب stays on: in
  Gulf Arabic it is also the future, "بنبات" is no "نبات"; measured without
  it, every number read the same -- the stage 2 second review); every caller of
  `coverage` passes the question as written, except a fact's, whose "my"
  its own tables read (with both, the fact kinds' told set showed a fact
  in another sense more often). One way only: read on the memory's side
  too, the speakers set's Arabic precision fell (another member's "سيارتي"
  for "Omar's car") and dataset v9's dense precision fell, so the memory's
  side stays as written. That leaves one difference with English open (a
  memory's "my car" meets "car" in English; "سيارتي" does not meet
  "سيارة"): a decision for parity against the locked precision.

| Answer shown (of 181) | English | Gulf Arabic | MSA |
|---|---|---|---|
| Old instrument, translations v1 (the page) | 91.7 % | 89.5 % | 85.6 % |
| Each question's own evidence, translations v1 | 84.0 % | 79.0 % | 75.7 % |
| Each question's own evidence, translations v2 | 84.0 % | 81.2 % | 77.3 % |
| ... and the words | 84.0 % | 81.2 % | 77.9 % |

The locked sets: nothing fell; dataset v9's Arabic precision 0.5065 ->
0.5214 and overall precision 0.4868 -> 0.4878 (the lock raised, no
rebaseline). English lost nothing. The gap is 2.8 points to Gulf and 6.1 to
MSA; W9's target is not met, and what is left is the meaning cause (C5's).
The published page still shows the old instrument's numbers: its result file
also carries the model reader's answers, a paid run, so it is regenerated
with C5's budget, not from this lane. Not measured, not changed: the
keyword query, `mentions` and the block's focus do not read the question's
"my" and preposition forms (built 3 Dec, below).

**Tried and declined (the main session, 3 Dec): the memory's side.** Read
on the memory's side as well (a memory's "my" and ل off too), MSA rose
77.90 -> 79.01 % but Gulf Arabic fell 81.22 -> 80.66 % (one question), and
locked precision fell: the speakers set's overall precision 0.6167 ->
0.6069, its Arabic precision 0.62 -> 0.5867 (q28 "شنو سيارة عمر؟" showed
another member's "سيارتي") and its "another member" precision 0.6708 ->
0.6292, and the benchmark's dense precision 0.2259 -> 0.2223 (q1006, a
memory's preposition). Read on the memory's side alone, the same losses.
Not now: a memory's "سيارتي" still does not meet a question's "سيارة".

**Built (3 Dec, no model): the rest.** The keyword index, its confirm and
the block's cut read the question's forms too:

* `query_terms.search_terms(asked=)` follows each Arabic word with its
  forms, in the question's spelling and folded: the full-text index holds a
  memory as written and folds no Arabic letter, so "اطروحه" finds no
  "أطروحة" (`_as_written`). Recall's turn lanes ask with them (the FTS
  query, the word fallback's LIKE and its `mentions` confirm, the words the
  Postgres mirror searches and confirms by); a fact's lanes keep the words
  as asked, as `coverage`'s fact lane does.
* The block's cut centres on a form as on the word, and counts the
  question's word once whichever form a memory says it in (`word_spans`'
  *forms*), the space's names only themselves.
* Left as they were, declared in the gate: the past-chat fallback (no
  locked set measures it) and the memory panel's search box (an operator's
  typed words).

**Measured (3 Dec, no model, two cores).** The parallel set reads the same,
question by question: English 83.98 %, Gulf Arabic 81.22 %, MSA 77.90 %, with
the same rounds shown and the same precision. The questions it still loses
are lost by meaning (C5). Every locked set reads the same too:
* all 111 of the benchmark's gated scores (overall hit rate 0.9005,
  precision 0.4878);
* all 30 of the speakers set's (overall precision 0.6167, nothing
  misattributed);
* the small store's.

Latency is within run-to-run noise: over two alternating pairs, the main
set's p50 was 119.7 and 123.4 ms on the parent and 114.0 and 110.9 ms here.
The sets do not hold what the change earns: a question whose only shared
word is affixed (the tests' pairs). No set measures the block's cut either:
the parallel set counts the rounds shown, not their text. No lock was
raised, because nothing rose.

### C4. Finding 25: at ten times the store, recall is over its time budget (M)

**What it costs a person.** A year of daily use makes a store about ten
times today's. At that size recall's median time is 0.182 s, over its budget
of 0.15 s. Recall is part of every turn's wait before the first token.

**Cause.** From W8's profile of the slowest 10x question (finding 25),
which took 0.493 s in all:

* 0.476 s was in episode recall, 0.227 s of that ranking by evidence;
* SQLite statements took 0.206 s over 31 calls;
* word normalisation took 0.124 s over 44,090 calls;
* the exact vector scan took 0.091 s over 3 calls.

In the code:

* Each candidate's text is normalised for its word coverage in every lane
  that reads it (`coverage(terms, cand.text, ...)`, `recall.py:3053`). It is
  normalised again for the block's focus (`_spans_of`, a 64-entry cache,
  `episode_text.py:227-233`).
* One candidate's row is read by several statements:
  * ranking (`recall.py:3373-3380`);
  * the display, per hit (`_episode_texts`, `recall.py:2607` and `:4469`);
  * the owner checks, the authors, the sides and the dates.

**Fix.**

* (a) Normalise each candidate's text once per recall, in a memo held in
  the recall's own context (`_QUERY_MEMO`, `recall.py:178`).
* (b) Read each candidate's row once per recall, and use it for ranking,
  display and dates.

The vector scan stays: it takes 0.091 s at 10x, and a vector index is a
decision of its own, for the main session.

**Test that fails today** (`tests/test_recall_statement_count.py`). One
recall, in English and in Arabic, on a fixed store with a known number of
candidates:

* issues at most a fixed number of SQLite statements, counted with the
  connection's trace callback;
* normalises each distinct text once.

Today's 31 statements and repeated normalisations fail it.

**Sibling gate.**

* The same counts hold on every recall path that reads the local database:
  local recall, and the Postgres-primary path's local reads. The control is
  a planted per-candidate statement inside a loop.
* Recall's results do not move: every benchmark store's `RecallResult` is
  identical before and after. This determinism check runs on Kazma's store,
  the small store and the scale store.

**Measured.** No model, at below-normal priority, on this PC:
`scripts/memory_scale_speed.py` at 1x and 10x, before and after.

**Expected.** At 10x, p50 falls from 0.182 s to 0.15 s or less. At 1x it
falls below today's 0.091 s.

**Stop rule.** Any change in any recall result is a bug, not a trade. If
10x p50 stays over 0.15 s after (a) and (b), the vector scan is the next
decision, for the main session; nothing more is built here.

**Size, spend, files.** M, $0. Files: `memory/recall.py`,
`memory/query_terms.py` and `memory/episode_text.py`.

C4 comes before C5 because C5 adds gathered candidates. C5's time cost is
then measured on the faster recall.

**Built (3 Dec, no model).** Measured first, the cause was not where the plan
put it. On Kazma's benchmark store a recall's distinct texts were 258 of its 263
`content_terms` calls, so a memo of texts alone saved little. The cost was in
each word: 16,000 `normalised_word` calls a recall, the same few thousand words
over and over, each trying 15 Arabic article forms, an English word too. At
10x, recall's own tenant check of its candidates read every row of the store,
twice a recall.

* (a) A recall runs inside `query_terms.normalised_once`: each distinct
  text's content words and each distinct word's normal form are worked out
  once, held for the recall alone and dropped when it ends. `normalised_word`
  tries the article forms only on a word whose first letter can begin one.
* (b) The display reads the rows the ranking read, plus one statement for
  any it did not (it read each hit's row again). The turns around every hit
  are one statement (one each). The access bumps are one `UPDATE ... IN`
  per table and count (one per row). The memory config is read once (five
  times). With no ANALYZE on the memory stores, SQLite read
  `tenant_id = ? AND id IN (...)` through a tenant index from about ten
  ids on: every row of the tenant. Recall's candidate check took 20 ms a
  call at 10x, against 0.05 ms by the key. Every such read of an id-keyed
  memory table now writes `+tenant_id = ?`, which gives the same rows (recall
  5, and forget, the graph copy, history import, recall records and
  roll-ups 7).
* Nothing a recall returns moved. All 384 results of Kazma's store (both
  sets), the speakers set and the small store were identical, before and
  after, with each seeded fact id by its order. The gate keeps this: memo
  on against memo off, on those stores and a scale store.

**Measured (no model, two cores, below normal).** The real-vector fill
takes 1.1 s an episode on this PC (the 10x took 7.5 hours on 29 Nov), so
the scale bench's stores were filled with its stand-in embedder: the same
17,230 turns and 672 facts at 10x, filled in 20 s. The parent and C4 were
timed on copies of the same store, three rounds each, in both orders:

| | 1x p50 | 1x p95 | 10x p50 | 10x p95 |
|---|---|---|---|---|
| Before (dca845247) | 0.042-0.043 s | 0.070 s | 0.147-0.148 s | 0.204 s |
| After | 0.035-0.039 s | 0.056 s | 0.119 s | 0.155 s |

These are recall without the question's real embedding, which takes about
0.043 s (W8). The W8 real-vector 10x p50 of 0.182 s less the 0.028 s saved
gives about 0.154 s, at the budget and not proven under it: no real 10x
store was timed. The exact vector scan is now the largest part of a 10x
recall (0.087 s of 0.156 s profiled), the evidence ranking 0.042 s, the
keyword index 0.006 s. Per the stop rule, nothing more is built here: the
vector index is the main session's decision.

**Found, not changed.** On Kazma's store the weekly summaries cost 35 ms a
recall in a pure-Python cosine (`_cosines`, 10 million multiplications for
60 questions). numpy would be faster but could move a tie by rounding, so
it waits for its own measurement. Of one recall's 208 statements, 151 ran
inside the full-text index (segment reads of the prefix query), which an
`optimize` or a prefix index would cut: a schema decision.

### C6. The MAB reading: the words lane's best match, and a long question's cut (S; tried and declined)

**Where it came from.** This lane's reading of MemoryAgentBench (2 Dec),
with no model, on the stores and cached vectors of the run whose answers
it read: the questions BM25 answers and Kazma misses, and where the
answer's chunk stands in recall. Of the 74 whose answer chunk BM25 ranked
first:

* Kazma showed the chunk for 46, and the answer was cut from its line;
* 24 sat under the evidence floor (0.026 to 0.039 against 0.04);
* only 4 cleared the floor and were cut behind the best.

In `ruler_qa1_197K` alone the counts are 25 shown, 12 under the floor, 7 cut
behind the best and 1 never a candidate. On eventqa a question lists its
options before it asks. Its median question has 77 content words, against
LongMemEval dev's 7 (7 of 200 over 15) and at most 9 in Kazma's benchmark.

**Two candidates** (agreed with the main session, 3 Dec). Each was chosen on
dev and the locked sets, because MAB is a transfer set: it measures and
never chooses.

* (a) The words lane's best match (the full-text index's first hit) is kept
  when it clears the floor, even where the gap behind the best meaning would
  cut it.
* (b) A long question (over 15 content words) has its lines cut around its
  six words that the fewest of the recall's candidates hold, not around all
  of its words.

**Measured (3 Dec, no model, four cores at below normal),** each against
the parent (c0e526477):

* **(a) on dev.** Every answering conversation was shown for 0.8247 -> 0.8299:
  one question gained (852ce960) and none was lost. Every other measure read
  the same.
* **(a) on the locked sets.** Every hit rate read the same, but precision
  fell:
  * the speakers set's overall precision went 0.6167 -> 0.6069, below its
    lock. q13 ("What is Sara allergic to?") showed one more line, which did
    not answer it. The set's "another member" precision went 0.6708 ->
    0.6292 and its English precision 0.5843 -> 0.5647, both below their
    locks too;
  * Kazma's benchmark (dataset v9) went 0.4878 -> 0.4890 in overall
    precision. Two
    questions gained an answering line (q957, q1305 in Arabic) and two gained
    one that does not answer (q003, q101). Its single precision went
    0.5217 -> 0.5125 and its paraphrase precision 0.4236 -> 0.4206, both
    below their locks;
  * the small store read the same, with 2.76 -> 2.77 lines shown;
  * the parallel set read the same in every wording and every kind of
    question.
* **(a) on MAB.** The gold answer was in the block for 323 of 1,400 before
  and after, the gold chunk was shown for the same questions, and no eventqa
  block changed.
* **(b) on dev.** No question moved. No locked question is long enough for
  (b) to touch.
* **(b) on MAB.** It changed 197 of eventqa's 500 blocks, and it cut the gold
  option's own words out of them: the share of those words in the block went
  0.4404 -> 0.4136 (14 up, 63 down), and 11 blocks held them all, against 17.
  The densest stretch around the rarest words is not where the answer is.

**Declined (3 Dec), by the plan's rule.**

* (a) earns one dev question and nothing on MAB, and the locks refuse five
  of its precisions (three of the speakers set's, two of the benchmark's).
  The gap is what drops only 4 of the 74. MAB
  loses at the floor and at the line's cut, and both are C5's.
* (b) loses more of eventqa than it finds.

No paid run was made. With nothing moved on MAB and one question moved on
dev, the reader run planned for C6 (about 1,400 calls, about $0.30) would
have measured noise. Spend: $0. The code is unchanged.

C5's 22b cuts a weak line around the question's words, or around the
passage that brought it, as its own section says. It does not build on (b).

### C5. Finding 22: questions across conversations or over time see too few of them (M-L)

**What it costs a person.** Questions like "How many ... have I ...", "what
did I spend in total" or "which came first" have answers spread over several
conversations. Recall shows the one or two most like the question, and the
person gets a confident count of what happened to be shown.

**Cause.**

* Recall shows at most five conversations. The default is at
  `recall.py:275`; the turn's `memory_retrieval_top_k`
  (`agent/graph_helpers.py:392-399`) is passed at
  `agent/graph_supervisor.py:1381-1384`; and `_recall_episodes` keeps
  `[:limit]` (`recall.py:2623`).
* Of the candidates, recall keeps only those within a gap behind the best
  (`recall.py:3062-3069`). Each conversation behind a count names one
  instance ("we ordered from Uber Eats") of the kind the question names
  ("food delivery services"), so they fall under the cut. On dev, 60 of the
  71 missed answering conversations fell under it, most with evidence of
  0.01 to 0.04 against a floor of 0.04 (W4).
* W4's gathering kept those conversations but answered no better. It raised
  "every answering conversation shown" on dev from 0.820 to 0.876 (12
  gained, none lost). But a gathered line is "weak", and a weak line gets no
  room by rank (`_roomy`, `recall.py:355-367`). It keeps the fixed 200 + 300
  characters cut from its start (`limits.py:137-139`,
  `episode_text.py:205-214`), and the instance a count needs is usually
  further in.
* The block holds 1,500 tokens (`recall.py:4592`). At room by rank that is
  about five lines: 1,500 characters for the best line and 500 for each
  other (`limits.py:148-151`; `_room_by_rank`, `recall.py:418-461`).
* On the report split, the same conversations read whole score exactly as
  the block does (0.770 each), so there the loss is in which conversations
  recall shows.
  On dev, the answer's text is in the rounds shown for 45.0 % of the
  answerable questions, and still in the block for only 30.2 % (the
  benchmarks page's dev split). There the loss is also in how much of each
  conversation is shown.

**Fix:** four commits, each measured on its own.

* **22a. Gathering.** W4's patch, kept with the memory sessions' hand-over
  notes (`memory-w4/gathering.patch`) along with its test. It applies to a
  count or a total: "how many", "in total", "altogether", "كم مرة", "عدد",
  "المجموع", "الإجمالي".
  * Once one conversation clears the floor, it keeps every conversation that
    is more about the question than the question's background. If none
    clears it, it keeps nothing.
  * Lists keep the floor: W4 found that gathering for lists cost precision
    (0.507 to 0.385).
* **22b. A gathered line holds its instance.** A gathered or weak line is
  cut around the question's words, or around the passage that brought it
  (`display_at` with its anchor), at the least room (`RECALL_OTHER_LEAST`),
  instead of from its start. It is still marked "possibly related". W4 named
  this as the change that would reopen gathering.
* **22c. Time order.** Questions such as "which came first", "in what
  order", "how many days between", "أيهما أول", "بأي ترتيب" and "كم يوم
  بين" gather the conversations of each event named, using the dated event
  lines that W4 and W6 already write. Each form gets paired rows, and there
  are precision rows for phrases that ask nothing ("first of all",
  "أول شي").
* **22d. A block that grows only when asked.** For a gathering question,
  and only for one, the block's budget rises from 1,500 tokens to a size
  chosen on dev's proxy curve (2,000, 2,500 or 3,000). It never grows for an
  ordinary turn. It is built only if 22a to 22c gain answers in both dev
  runs, because more room without the right lines buys nothing.

**Tests that fail today.**

* `tests/test_memory_gathering.py` (W4's, kept with its patch), in English
  and Arabic: a count
  whose conversations each name an instance shows every one of them, and
  each line holds its instance. Today it shows fewer, and cuts the instance
  off.
* A time-order twin of that test.
* `tests/test_memory_block_grows_only_when_asked.py`: a gathering
  question's block may pass 1,500 tokens, and an ordinary question's block
  is byte-identical to today's.

**Sibling gates.**

* Every gathering shape is paired in English and Arabic
  (`tests/test_paired_languages.py`).
* The budget rises only through the gathering shape. The control is a
  planted ordinary question given the larger budget.
* The product measures' token record (`tests/test_memory_product_measures.py`)
  is unchanged for ordinary turns.

**Measured**, at each sub-step, in this order:

1. The free proxies on dev, with no model: every answering conversation
   shown, and the answer's text in the block.
2. Dev answered twice, main and noise, on the same reader, against A1's
   before.
3. Kazma's benchmark in English and Arabic (its "How many, or list them all"
   rows are reported), the small store, the scale store, the product
   measures, recall's time (on C4's faster recall), and the parallel set's
   three wordings.
4. At the end, Kazma's own turn on dev.

Before 22d ships, the recall records (counts only) show what share of live
turns would get the larger block.

**Expected.**

* On dev, every answering conversation is shown for at least 0.876 of the
  questions (W4's gathering), and the share with the instance's text in the
  block rises with it.
* Multi-session and temporal answers on dev rise beyond the noise, in both
  runs.
* The report split's gate (80 %) is the measure at D1. It is not a promise.

**Stop rule.** A sub-step is adopted only if all of these hold:

* it gains on dev, in both runs, by more than the noise run's flips;
* it loses no question of Kazma's benchmark in either language;
* it leaves an ordinary turn's block unchanged.

If 22a and 22b together gain nothing in both runs, 22c and 22d are not
built, and the main session decides what follows.

**Size, spend, files.** M-L.

* Spend: dev's reader runs are about 1,200 calls a sub-step (about $0.60 at
  W9's Qwen prices). Kazma's own turn runs once, about 750 calls and 4
  million prompt tokens. The proxies cost $0.
* Files: `memory/recall.py`, `memory/question_shape.py`,
  `memory/episode_text.py` and `memory/limits.py`.

**Built (3 Dec): 22b alone, on Kazma's dev answers.**

* **What changed.** A question asking how many, or a total
  (`question_shape.asks_how_many`), has its possibly related lines cut
  around the question's words, or around the passage that brought them.
  The cut is at the least room (`RECALL_OTHER_LEAST`, 250 characters), not
  from the line's start (200 + 300; a list's 120 + 160). That is where a
  count's instance usually stands: "By the way, my weekends have been all
  about Uber Eats" after a talk about recipes.
* **What did not change.**
  * The count reading lists nothing and lowers no floor: `asks_for_all`
    reads as before.
  * Every other question's line is made exactly as before. All 183 of the
    product measures' blocks are byte-identical, the benchmark's 5 count
    questions included: none of them shows a possibly related line.
* **The question shapes.**
  * English: "how many", "total", "altogether", "combined", "sum of".
  * Arabic, folded: "كم مرة", "عدد", "المجموع", "الإجمالي" and
    "الإجمالية", "إجمالاً", "الكلي", and "كم" before a noun ("كم وصفة
    جربت؟").
  * "كم" before a verb ("كم صرفت", "كم صرفنا"), a measure ("كم سعر",
    "كم رقم") or "من الوقت" is "how much" or "how long", as English's "how
    much" is.
  * On the LongMemEval translations, 73 of the 77 English count questions
    read as one in Gulf Arabic and 74 in MSA. The plan's Arabic list alone
    gave 12 and 43.
  * Every alternative of both patterns is paired in English and Arabic
    (`tests/test_memory_gathered_line.py`, a planted alternative as the
    control).
* **Measured: Kazma's block, dev 200 answered.** Reader
  gemini-2.5-flash-lite; judges gemini-2.5-flash-lite and
  gemini-3.1-flash-lite; the w9-dev-qwen written stores.

  | | judge 1 right | up / down | judge 2 right | prompt tokens, mean | spend |
  |---|---|---|---|---|---|
  | before | 128 (0.64) | | 132 | 1,451 | $0.09 |
  | 22b | 135 (0.675) | 7 / 0 | 134 | 1,448 | $0.09 |
  | 22b, noise run | 135 | 0 flips | 134 | | $0.09 |

  * The 7 gained are 4 multi-session questions and 3 temporal ones.
  * This reader gives the same answer to the same block (A1's main and
    noise runs: 0 flips in 200).
* **Measured: no model.**
  * Every locked set reads the same as a plain lock: the benchmark's 111
    gated scores, the speakers set, the small store, the fact kinds'
    lists and the product measures.
  * The parallel set reads the same in every wording.
  * Dev's free proxies read the same but the block: p50 5,347 -> 5,300
    characters, tokens p50 1,337 -> 1,325 and p95 1,489 -> 1,493.

**Reviewed (3 Dec, xhigh) and fixed.**

* **High: a cut took a quotation's label away.**
  * A line cut around the question's words could begin inside a page's
    quotation and keep only its closing "»]". "How many concerts did I go
    to?" then read a page's line-up as the person's concerts.
  * It hit the strong lines (on main) and, since 22b, a count's weak
    lines, in both languages.
  * Every cut now goes through `episode_text._cut`, which re-opens the
    label or closes the quotation. Gates:
    `tests/test_memory_quotation_cut.py`.
* **Medium and Lows: the count shape.**
  * "كم" before a measure, an amount, a verb, "لي ما" or a pronoun reads
    as how much or how long, with "ال" and the owner taken off.
  * "total", "altogether", "combined", "in all" and "overall" count only
    in a question that asks an amount or a count.
  * "وكم", "كم من", "عددهم" and "مجموعهم" count; so do a noun ending as a
    verb before a verb or a holding, and "the number of" in a question.
  * Over the 500 English questions and their 182 Gulf and 182 MSA
    translations, the count reading changed for one: "What was the page
    count of the two novels…" now counts. A draft changed 6 more, each
    wrong, and was fixed before this commit: "total weight" lost, "the
    phone number of" and "the number of cups" read as counts, "مجموعة"
    read as "مجموعه" (twice), and "نبتة" read as a verb.
* **Low: "كم وصفة جربت؟" against "How many recipes have I tried?"** The
  Arabic read as a list too was measured on the locks:
  * dense gated precision went 0.2259 -> 0.2199;
  * overall gated precision went 0.4878 -> 0.4871;
  * the small store went 0.6771 -> 0.6712;
  * the fact kinds' lock failed.

  Declined, and recorded in AGENTS.md section 57 (`DECLINED_PARITY`).
* **Measured, no model, against 22b.** All read the same:
  * the benchmark's 111 gated scores;
  * the speakers set and the small store;
  * the fact kinds' lists;
  * all 183 product-measure blocks, byte-identical;
  * dev's free proxies, every field of all 200 questions;
  * the parallel set in every wording.
* **Dev answered** (the same reader and judges, written run
  `w9-dev-qwen`): **135 of 200 holds**.
  * All 400 prompts were the same as 22b's run, so every answer and
    verdict came from its cache.
  * Spend: $0.00 (hard stop $0.50). Lane C's spend is still $0.54.

**Tried and declined (3 Dec): 22a, gathering, with 22b.** A count kept
every conversation above the question's background, and a count was read
as a list.

| | before | 22a | 22a + 22b |
|---|---|---|---|
| dev: right (judge 1) | 128 | 127 (3 up, 4 down) | 135 (9 up, 2 down) |
| dev: every answering conversation shown (no model) | 0.8247 | 0.8763 | 0.8763 |
| dev: precision of the shown | 0.828 | 0.7859 | 0.7859 |
| parallel set, evidence turn EN / Gulf / MSA | 83.98 / 81.22 / 77.90 | | 86.19 / 84.53 / 81.77 |

* **Five gated precisions fell:**
  * dense 0.2259 -> 0.2092;
  * list 0.5071 -> 0.5002;
  * overall 0.4878 -> 0.4854;
  * second.dense 0.2732 -> 0.2420;
  * second.overall 0.4050 -> 0.4022.
* **Elsewhere:**
  * the small store's precision went 0.6771 -> 0.6699;
  * the product measures' token maximum went 1,341 -> 1,487;
  * the fact kinds' lock failed: "كم حفلة غنائية حضرت؟", read as a list,
    showed a neighbour's wedding as possibly related.
* **Why declined.** The trade rule refuses this trade: nothing gated rises by
  0.05. The main session declined to lock it outside the rule, since that
  would be editing a gate to pass. The owner may overrule.
* **What follows.** 22b alone gains as much as 22a + 22b, with no lock
  moved. By the stop rule, 22c and 22d are for the main session to decide.
* **For the owner's memory audit (after 8 Dec).** Gathering showed 10 more
  dev questions with every answering conversation, and raised the parallel
  set by 2 to 4 points. Its cost fell on locked precision, and its answers
  came only with 22b. A measured dev gain cannot pay for a trade today.
  Whether it should is the audit's question.

Spend (lane C): $0.54 at list prices. That is six dev runs of $0.09,
each with a hard $0.30 stop:

* before;
* 22a;
* 22a + 22b and its noise run;
* 22b and its noise run.

### D1. The transfer sets again, and the report split's one look (S of work; about two days of runs)

This runs after lane C has landed on main and been deployed. B1 changes no
read, so D1 does not wait for it. It uses the same stores, reader and judges
as A1.

* **LoCoMo, MemoryAgentBench and BEAM 100K:** Kazma's block, and Kazma's
  own turn on the fixed samples, each against A1's before. The baselines
  have not changed, so A1's stand.
* **The report split, looked at once (logged).** In that one look, on the
  new reader: Kazma's block, its conversations alone, read whole, the
  oracle, bge-m3's and BM25's ten rounds, and the equal-size baselines.
* **The benchmarks page**, regenerated from the result files. Every number
  carries its reader and baselines, the equal-size columns are shown, and
  the page names the fixes that LoCoMo found.

Spend: about 18,000 calls, about $15 at W9's Qwen prices. That is LoCoMo
4,620, MemoryAgentBench 1,400, BEAM 100K about 2,500, the report split about
6,300, and the own turn about 3,000.

**Ran 2-3 Dec.** D1 ran from a worktree pinned at `67f94198f`, main with
lane C landed and deployed, with Hugging Face read offline, one run at a
time on four cores at below-normal priority. The order was LoCoMo,
MemoryAgentBench, BEAM 100K, dev, then the report split once those three
were read. It used A1's stores (W9's, written on Qwen), A1's reader
`gemini-2.5-flash-lite`, and A1's judges `gemini-2.5-flash-lite` and
`gemini-3.1-flash-lite`, on Google Agent Platform (`global`).

Spend, from every call's usage at list price, each run under its own hard
stop:

| Run | Calls | Spend | Stop | The plan's runs so far, of the owner's $65 |
|---|---|---|---|---|
| Before D1 (through A1) | | | | $25.14 |
| LoCoMo | 5,452 | $0.7196 | $1.50 | $25.86 |
| MemoryAgentBench | 1,715 | $0.6084 | $2.00 | $26.47 |
| BEAM 100K | 3,646 | $1.2598 | $2.50 | $27.73 |
| Dev | 2,664 | $0.7697 | $1.50 | $28.50 |
| The report split's one look | 7,200 | $0.9459 | $2.00 | $29.44 |
| **D1** | **20,677** | **$4.30** | **$9.50** | **$29.44 of $65** |

No run stopped, and no request was refused or went over its reservation.

Each run's log, A1's and D1's alike, has one line: "Model 'gpt-4o-mini'
not found in any configured provider". It is the registry building a client
at start. No request ever named that model, since the cap prices only the
Gemini models and refuses any other before it is sent. Kazma's own turn
answers through the run's one reader client (`longmemeval_turn` patches
the live client, failover off). So the turn's columns are comparable
between A1 and D1.

Rates at the first judge (LoCoMo's on its original answers), A1 → D1:

| Set | Kazma | Kazma's turn |
|---|---|---|
| Dev | 0.640 → 0.640 | 0.665 → 0.660 |
| LoCoMo | 0.343 → 0.398 | 0.367 → 0.487 |
| MemoryAgentBench | 0.394 → 0.392 | 0.387 → 0.407 |
| BEAM 100K | 0.313 → 0.313 | 0.470 → 0.470 |

* **LoCoMo gains**, at both judges. Kazma's recall went from 0.343 to 0.398
  (second judge 0.284 to 0.349), and its own turn on the fixed 150 went from
  0.367 to 0.487. C1 and C2 said LoCoMo's questions about one speaker
  should gain here. This run does not split the gain by fix.
* **MemoryAgentBench and BEAM 100K hold.** BEAM's turn now answers all 150
  of its sample (A1 left one).
* **Dev's blocks are unchanged.** Kazma's block, the conversations read
  whole and the conversations alone flip 0 of 200 answers against A1, and
  only one question's prompt changed size. Kazma's turn flips 29 answers in
  all, 14 gained and 15 lost (net one fewer right). It now makes more calls (464 against 433) and
  tool requests (253 against 226), reading 29.2K tokens a question against
  26.7K. A1's noise run measured only the blocks, so the turn's own repeat
  noise is not known: the turn is unchanged within its flips, not down.

**The report split, looked at once** (logged in
`tests/fixtures/longmemeval/report_looks.json`), 300 questions, first judge
and second:

| Condition | Rate | Second judge | Tokens a question |
|---|---|---|---|
| Kazma's recall | 0.670 | 0.660 | 1,445 |
| The conversations alone | 0.600 | 0.583 | 1,332 |
| The same conversations read whole | 0.700 | 0.690 | 2,421 |
| Oracle | 0.733 | 0.727 | 6,326 |
| bge-m3's 10 nearest | 0.687 | 0.677 | 4,947 |
| BM25's 10 best | 0.643 | 0.630 | 5,217 |
| bge-m3 at Kazma's median block budget | 0.563 | 0.513 | 1,134 |
| BM25 at Kazma's median block budget | 0.557 | 0.530 | 1,147 |

The judges agree on 94.7 % of its answers.

Kazma's recall scores 0.670 on the report split. That is below the oracle's
0.733, the same conversations read whole at 0.700, and bge-m3's ten nearest
at 0.687. bge-m3's ten read about 3.4 times Kazma's tokens (4,947 against
1,445).

At Kazma's median block budget, Kazma beats both plain methods by about 11
points (0.670 against 0.563 and 0.557). That budget is not equal tokens: the
plain methods sent 1,134 and 1,147 tokens a question against Kazma's 1,445.
On MemoryAgentBench it goes the other way at the same budget. A1's BM25 at
Kazma's median block budget scores 0.494, against D1's 0.392 for Kazma, about
10 points ahead, and BM25's ten best score 0.506. D1 did not ask the
baselines again there, so A1's stand. On LoCoMo, A1's BM25 at Kazma's median
block budget (0.402) is still just above D1's 0.398.

Kazma is lowest on two types: multi-session 0.575 (of 80) and temporal
reasoning 0.550 (of 80). Those are C5's targets: questions across
conversations and over time (finding 22). The report split's gate (80 %)
is not met.

**The free runs** (no model) ran after the paid ones, on the same build.
Their files are the transfer sets' `proxies_d1.json` /
`proxies_100K_d1.json` and `tests/fixtures/longmemeval/parallel_d1.json`.

* **LoCoMo's proxies say why it gained.** Kazma's block now shows the
  evidence message for 43.4 % of questions (A1 20.5 %, of 1,536), and every
  answering session for 65.5 % (53.6 %). The answer's text is in its block
  for 21.2 % (16.2 %, of 1,517), and in the memories it showed, read whole,
  for 16.9 % (8.8 %). The plain baselines' columns did not
  move. Their columns at Kazma's block budget moved by under a point,
  because Kazma's block sizes changed.
* **MemoryAgentBench's and BEAM 100K's proxies hold**, as their answers
  did. BEAM's are A1's to the fourth decimal. MemoryAgentBench's differ only
  in the answer's text in Kazma's block, 23.07 % against 23.14 %.
* **The parallel set**, each question's own evidence round, translations
  version 2. Answer shown (of 181): English 84.0 %, Gulf Arabic 81.2 %, MSA
  77.9 %. These are exactly C3's last measured row, so C3's after holds on
  the deployed build: 2.8 points to Gulf and 6.1 to MSA. On the old instrument
  (any answer session shown), English holds at 92.3 %, Gulf goes from
  88.9 % to 90.6 %, and MSA from 86.2 % to 87.9 %.
* **The page's parallel section is not changed.** It still reads
  `parallel.json`, on the old instrument and translations version 1. C3's
  decision publishes the parallel set's new numbers with C5's run. D1's run
  is kept beside it, unpublished.

The report split's file holds 300 questions under eight conditions. That
passed the result files' size rule (under 200,000 characters), so
LongMemEval's answer files now keep each condition's verdicts and tokens as
one list a row, as BEAM's do. They are read back as the same columns
(`longmemeval_bench.pack_answer_run` and `read_answer_run`). The 11
committed answer files that have a conditions list were re-encoded
losslessly.

Each run's section on the benchmarks page ends with a "Said plainly" line,
as the page's earlier sections do. It names every condition above Kazma's
block, with its tokens. An after that did not ask the baselines again is
set against A1's and says so (the review of D1).

### D2. BEAM 1M and GroupMemBench, measured on Gemini (L of running; S of work)

These are the two runs W9 could not finish; the page marks both "not
measured".

* **Written fresh on one writer**, not on W9's kept Qwen stores (the owner's
  decision, 1 Dec). The writer is gemini-3.1-flash-lite, or
  gemini-2.5-flash-lite if G0 chose it for the bulk writes; the page names
  it. A store written half by each model would have a mixed writer. The
  kept stores stay as they are, unpublished.
* **Written as the product writes:** the quick pass; the deep pass at B1's
  bound, and at B1b's level if it was adopted; the weekly summaries and
  roll-ups; and the nightly merge. W9 wrote BEAM 100K, LoCoMo and
  MemoryAgentBench without the summaries, and BEAM's summarization ability
  depends on them.
* **When.** The writes need G0, B1 and B1b, and nothing from lane C,
  because no C step changes what is written. (C3's diagnosis will say if
  its fix would.) So the writes start as soon as B1b is decided, while lane
  C is being built. The answers wait for C5.
* **Answered** on gemini-2.5-flash-lite, with gemini-2.5-flash-lite and
  gemini-3.1-flash-lite as judges: D1's reader and judges, decided 2 Dec
  (this line first said gemini-3.8-flash). The conditions are
  Kazma's block, bge-m3's and BM25's ten rounds, and the equal-size
  baselines. BEAM 1M has no whole-history column, because it fits no reader.

The sizes, from W9:

* **BEAM 1M:** 35 conversations, 37,315 user rounds and 700 questions.
  Qwen's deep pass averaged 3,165 prompt tokens a round (1,711 of them the
  cached system prompt) and 2,017 completion tokens. The 32,393 rounds it
  wrote cost $38.66.
* **GroupMemBench's Healthcare domain:** 29,932 messages and 130 questions,
  at 2,749 prompt and 3,080 completion tokens a round. Its 5,015 messages
  written cost $8.18, timeouts included.

Spend:

* BEAM 1M: about 37,000 deep-pass calls to write, about 118 million prompt
  tokens, half of them cacheable. Completion tokens depend on how long the
  writer thinks. The summaries come on top. Its answers are about 3,500
  reader calls and 18,000 judge calls.
* GroupMemBench: about 30,000 calls to write, about 82 million prompt
  tokens. Its answers are about 2,500 calls.

At W9's Qwen prices the two would cost about $120. D2 is most of the
plan's Gemini spend, and the writer G0 picks moves it most: G0's priced
rounds give the figure before the writes start.

Wall clock:

* BEAM 1M: about seven hours at 32 rounds at once. (The report split's
  74,781 rounds took about 13 hours.)
* GroupMemBench is written in order within each channel, with its ten
  channels at once, so it takes as long as its slowest channel: about 14
  hours if a message takes 17 s.

**Ran 3-4 Dec.** The owner raised the plan's budget to $150 for D2 on 3 Dec,
with a call at $127.50 (85 %). The writes ran from a worktree pinned at
`a44d07cf7` (main), on gemini-3.1-flash-lite (G0's pick), on Google Agent
Platform (`global`), at below-normal priority: BEAM 1M eight conversations
at once, GroupMemBench its ten channels at once. Each wrote the quick pass,
the deep pass at B1's 300 s bound and the default level, then `written`:
the weekly summaries and roll-ups and the nightly merge. The project's
shared quota answered with 429s throughout (about 1,200 on BEAM, 1,400 on
GroupMemBench, each waited out 30 s); a 429 is not billed and none was
lost. The answers ran from a worktree pinned at `b9f43766c` (main, lane C
landed), on the conditions above.

| Run | Calls | Spend | Stop | The plan's runs so far, of the owner's $150 |
|---|---|---|---|---|
| Before D2 (through D1) | | | | $29.44 |
| BEAM 1M, quick and deep pass (22:04-03:53) | 37,313 | $35.82 | $66 | $65.26 |
| GroupMemBench, quick and deep pass (22:04-02:55) | 29,995 | $29.95 | $47 | $95.21 |
| BEAM 1M, summaries, roll-ups and merge | 444 | $0.50 | $4 | $95.71 |
| GroupMemBench, summaries, roll-ups and merge | 57 | $0.08 | $3 | $95.79 |
| GroupMemBench answers (130 questions) | 2,730 | $0.37 | $19.90 | $96.16 |
| BEAM 1M answers (700 questions) | 38,724 | $9.92 | $33.70 | $106.08 |
| **D2** | **109,263** | **$76.64** | **$173.60** | **$106.08 of $150** |

No run stopped, and none was refused or went over its reservation. Each
benchmark stayed inside the owner's hard stop for it, writes and answers
together: BEAM 1M $46.24 of $70, GroupMemBench $30.40 of $50. One deep pass
failed on each.

Rates at the first judge, then the second (the page has every type):

| Set | Kazma | bge-m3 top 10 | BM25 top 10 | Best plain method at Kazma's block budget |
|---|---|---|---|---|
| GroupMemBench (130) | 0.492 / 0.462 | 0.431 / 0.377 | 0.454 / 0.454 | BM25 95th 0.462 / 0.415 |
| BEAM 1M (700) | 0.269 / 0.261 | 0.307 / 0.324 | 0.280 / 0.285 | 0.216 / 0.211 |

* **GroupMemBench:** Kazma's block leads every baseline at both judges,
  with 932 tokens a question against the top-10's 1,227 and 1,272.
* **BEAM 1M:** Kazma's block is above every plain method at its own block
  budget, and below both top-10s, which send about 10,500 tokens a question
  against its 1,536. It trails most on summarization (0.095 against
  bge-m3's 0.204), multi-session reasoning (0.121 against 0.208) and
  information extraction (0.293 against 0.446).

## 4. Order, lanes and spend

**Preconditions (P0):**

* the weekly reset has passed (the owner's word);
* the separate security fix has landed on main, since it changes files
  under `memory/`;
* Grok's provider and benchmark-script changes have landed, since they
  change the files B1 and A0 touch;
* for every model run: the Google Agent Platform provider has landed
  (DeepSeek only until then), and G0 has priced it.

| Step | Size | Spend (calls; at W9's Qwen prices) | Files | After | Can run beside |
|---|---|---|---|---|---|
| G0 Priced run on Gemini | S | ~1,600 calls; capped at $10 | none | the Gemini provider | A0, the lane C builds, the C3 diagnosis |
| A0 Harness columns and proxies | S | none | `scripts/*_bench.py`, `scripts/benchmarks_page.py`, their tests | P0 (Grok's scripts) | B1; the C1-C2 builds; the C3 diagnosis |
| A1 The before, on the new reader | S + 2 days of runs | ~55,000 calls, ~100M prompt tokens; ~$45 | none (a pinned worktree) | A0, G0 | B1; the lane C builds |
| B1 Background call bounds | M | ~5,000 calls; ~$10 | `llm_provider.py`, the client styles, `provider_adapters.py`, `observability/llm_ledger.py`, a new bounds module | P0 (Grok's provider); its measure: G0 | lane A, lane C |
| B1b Deep pass reasoning level | S | ~3,000 calls; ~$5 | B1's bounds module; the Google Agent Platform client if it needs the switch | B1 | lane A, lane C |
| C1 Finding 23 | S | $0 | `memory/episode_text.py`, `memory/recall.py` | its measure needs A1 | B1, lane A |
| C2 Finding 24 | S-M | $0 | `memory/recall.py`, `memory/speakers.py` | C1 | B1, D2's writes |
| C3 The Arabic gap | S diagnosis; fix sized by it | $0 | diagnosis: none; fix: likely `memory/query_terms.py`, `arabic/` | diagnosis: P0; fix: C2 | the diagnosis runs beside everything |
| C4 Finding 25 | M | $0 | `memory/recall.py`, `memory/query_terms.py`, `memory/episode_text.py` | C3 | B1, D2's writes |
| C6 The MAB reading (two candidates) | S | $0 (its ~$0.30 reader run was not needed) | none: both declined | C4 | B1, D2's writes |
| C5 Finding 22 (22a to 22d) | M-L | ~6,000 calls; ~$5 | `memory/recall.py`, `memory/question_shape.py`, `memory/episode_text.py`, `memory/limits.py` | C4 | D2's writes |
| D1 Transfer sets, report look | S + 2 days of runs | ~18,000 calls; ~$15 | none | lane C on main | D2 |
| D2 BEAM 1M and GroupMemBench | L of running | ~95,000 calls, ~240M prompt tokens; ~$120 | none | writes: B1b; answers: C5 | lane C |

In all, about 185,000 model calls, about $200 at W9's Qwen prices. (W9
itself cost $180.65.) On the Gemini models chosen (2.2 item 1), the plan
comes to roughly $250 to $300, or about $200 with gemini-2.5-flash-lite for
the bulk writes. G0 confirms that figure with a small priced run before any
big run, and a figure above $300 goes back to the main session first.

**Lanes.** Three lanes share no file:

* lane A touches scripts only;
* lane B (B1, then B1b) touches the provider layer and the ledger, and
  nothing under `memory/`;
* lane C touches `memory/` only. It has one builder at a time, as the
  top-scores plan's section 5 says, because C1 to C5 all touch
  `memory/recall.py`.

G0 and the C3 diagnosis only run and read. D2's writes run beside lane C's
builds, because no C step changes what is written. Every step ends at a commit, so a usage
reset falls between steps, not inside one.

**Stages**, each deployed only when complete (G0 deploys nothing; it runs
first, as soon as the Gemini provider lands):

1. B1, and B1b if it is adopted;
2. C1 and C2 (shared spaces);
3. C3, C4 and C6 (C6 built nothing: both candidates were declined);
4. C5;
5. D1, D2 and the page.

Each stage ends as the top-scores plan's section 5 says: the full suite,
the browser tests near the change, the real-use suite in English and
Arabic, a push and a deploy by the main session, and the live alarm read a
day later.

## 5. Seen while planning, not in this plan

* **The deep pass reads only the start of a long message.** It reads the
  first 1,500 characters of a message and 800 of its answer
  (`DEEP_PASS_QUESTION`, `DEEP_PASS_ANSWER`, `memory/limits.py:194-195`),
  and keeps at most 8 facts a reply (`belief_extractor.py:364`). So a long
  pasted text's later facts reach memory as its text and passages, never as
  facts. MemoryAgentBench's 4,000-character chunks are read only to 1,500.
  Whether this costs answers can be measured on its fact-consolidation sets.
  Kazma already leads three of the four single-hop sets there, so it may
  not. Nothing is built without that measure.
* **Multi-hop fact consolidation is near zero for every method.** Those
  sets are at 16 % or below for Kazma, BM25 and bge-m3 alike, so there is
  nothing in recall to fix there.
* **A slow local model server.** One slower than 55 tokens a second needs a
  longer bound than B1 gives. If one is seen in use, the fix is a bound on
  the provider row, along with its setting's declarations.
* **A resumed LoCoMo conversation is written again from its first
  message.** That is the harness's known flaw, for the harness's owner.

## 6. Decided by the owner (1 Dec 2026)

1. **Models.**
   * Judges: gemini-3.8-flash and gemini-2.5-flash. They are two
     generations apart, so they do not share blind spots.
   * Reader: gemini-3.8-flash.
   * Writer: gemini-3.1-flash-lite, or gemini-2.5-flash-lite for the bulk
     writes if G0's priced run shows a big saving.

   All go through the Google Agent Platform provider. It calls Vertex AI
   with an API key and bills the owner's Cloud credits. DeepSeek is used
   only until it lands. Qwen is unavailable until mid-December. (2.2 items
   1 and 2, G0.)
2. **D2** (BEAM 1M and GroupMemBench) is written fresh on Gemini.
3. **B1b**, the deep pass's reasoning level, is measured.
4. **Kazma's own turn on the transfer sets** (A0, A1, D1) is included:
   about 1,800 own-turn questions and about 36 million prompt tokens.
5. **Spend.** On these Gemini models the plan comes to roughly $250 to
   $300, or about $200 with gemini-2.5-flash-lite for the bulk writes. G0's
   small priced run confirms that before the big ones (section 4).

### Decided by the owner (2 Dec 2026): the budget and the scope

These replace the spend line of item 5 and the models of item 1 above.

1. **Budget.** $65 for every run of this plan, the poisoning measurement's
   $2.90 included. $100 is an absolute ceiling that only the owner opens,
   and only if $65 truly is not enough. Every run has its own `--stop-usd`,
   a hard stop (each call reserves its worst case before it is sent), and
   the stops together never pass what is left. Spend is counted at list
   prices from third-party price lists, not the billed amount; the measured
   spend is used wherever there is one.
2. **Models.** The reader is gemini-2.5-flash-lite; the first judge is
   gemini-2.5-flash-lite; the second judge is gemini-3.1-flash-lite.
   gemini-3.8-flash is used nowhere (it always thinks, about 18 times a
   reader call's cost). Scores from this reader are not comparable to W9's
   Qwen numbers: the comparison is before (A1) against after (D1) on the
   same reader and judges, and the page says so. The writer, when a write
   is funded, is gemini-3.1-flash-lite: G0 measured gemini-2.5-flash-lite
   below it on the facts table beyond its noise.
3. **Scope.** A0 and B1 (built); G0 (run: $2.49); A1's "before" and D1's
   "after", on LongMemEval (dev, and the report split's one look at D1),
   LoCoMo, MemoryAgentBench, BEAM 100K and the English and Arabic parallel
   set. A1 and D1 read the same stores: the ones W9 wrote, their deep pass on
   Qwen (qwen3.8-flash; 2.2 item 3). They make no writer call and are priced
   as the reader and the two judges only, and the page says the before and
   the after share one set of stores. Cuts: LoCoMo's whole conversation is not asked, the
   equal-size columns are at Kazma's median size only, and Kazma's own turn
   is asked on 150 questions a set.
4. **Not run now, each needing a budget of its own:** D2 (BEAM 1M and
   GroupMemBench stay "not measured" on the page; GroupMemBench is planned
   for just before Spaces is switched on, BEAM 1M is for the Fable audit to
   decide; the harness's `written` step is built); B1b (the deep pass's
   level stays `default`; the live DeepSeek deep pass's level is
   unmeasured); B1's 60 s against 300 s measure beyond the run already
   made; C5's dev answer runs; the real-use runs (`scripts/memory_real_use.py`,
   later, needing a budget of their own: not part of A1 or D1). A real-use
   run needs a required `--stop-usd` that caps the private Kazma's own
   calls too (`ChildCap` reads its ledger as the run goes and kills its
   process tree past the stop; a stop reached exits 3), and every model it
   uses in `PRICES` and `THINKING_IN_LIMIT` from a measurement; DeepSeek has
   the owner's standing yes for credit, and still a hard stop.
5. `can_turn_off_reasoning` stays False for Google's endpoint, so a turn on
   Gemini sends no reasoning level and turns do not change.
## 7. Decided while building (lane C)

1. **"And" before a short value: security first, not parity** (the main
   session, on the stage 2 re-review's M3, 2 Dec 2026). When a turn read
   outside text, a fact is the user's only when the user's own words hold
   its value (`outside_source.users_words_hold`). Arabic "و" ("and") is set
   aside there only before four letters or more. So "سكنت الكويت وقطر" does
   not hold "قطر", where "I lived in Kuwait and Qatar" holds "Qatar": beside
   a file or a page, that Arabic fact is not filed as the user's (the turn
   itself is kept and recalled). Why: set aside before three letters, a
   personal space, which knows only its owner's name, filed a planted "سام"
   beside "صديقي وسام" ("وجدي" held "جدي", "وهبة" held "هبة"). This is a
   deliberate exception to §57's parity. The test asserts both outcomes
   (`tests/test_paired_languages.py`), and §15 H records it. Reversible if
   the owner prefers recall over safety.
2. **One rule for a one-letter prefix: four letters left** (the main
   session, on the stage 2 third review's M2 and Low, 2 Dec 2026). The
   question's forms (`query_terms._asked_forms`, ل only) and the user's own
   words beside outside text (`outside_source._word_forms`, و ب ل ك ف) both
   ask `query_terms.without_prefix`: a prefix comes off only when four
   letters or more are left, and never off one of the space's people's
   names. Three letters were too few on both sides: "لطيف" read as "طيف",
   "اللجنة" as "جنه"; "بكرة" held a planted "كرة", "بسام" a planted "سام".
   Measured without a model: ل earns one MSA question of the parallel set
   ("لمتحف", 77.35 -> 77.90 %), which the rule keeps; the locked sets read
   the same with or without it. The cost, the same exception as item 1,
   kept small by a closed list (the fourth review, 2 Dec 2026): a prefix
   still comes off a three-letter word on `query_terms.SHORT_PLACES`, so
   "ساكن بدبي" holds "دبي" as "I live in Dubai" holds "Dubai"; a
   three-letter word off it does not ("بصور", in Tyre -- صور is as often
   "pictures"). The fifth review cut the list to دبي and مكة: folded, "وجده"
   (he found it) held a planted "جدة", and "بقطر" (with a diameter), "ومصر"
   (and insisting), "وعدن" (they promised) are words of their own -- so
   "and Qatar" is the exception again. The memory's side reads the same rule
   (`query_terms.proclitic`: a memory's "بكرة" no longer holds a question's
   "كرة"). Still open: a word or a stranger's name that leaves four
   letters ("بطاقة", a card, holds "طاقة", energy; "بدرية" holds "درية").
   Not on the rule yet: `event_text._forms` (an event value's words, two
   letters left), declared in the gate and left as a follow-up that needs
   its own measurement on the fact sets; and `forget_mentions`, which
   matches by substring (`mention_match.Needle.in_text`: "forget كرة"
   forgets "بكرة", as "forget art" forgets "party") -- its own rule
   (§15 I), a follow-up.

## 8. Later, each with what starts it

1. **A vector index for recall** (the main session, 3 Dec 2026: not now).
   * Why not now:
     * today's store recalls at a p50 of 0.035 to 0.039 s, far under the
       0.15 s budget;
     * ten times today's store is a future size;
     * an index means a new dependency and approximate search, which risks
       the nothing-lost rule (§15 F).
   * What starts it: a real store passes about 5 times today's size, or a
     10x timing with the real embedder goes over 0.15 s.
   * At 10x, C4 measured the exact scan at 0.087 s of a 0.156 s recall.
2. **The weekly summaries' cosine** (found in C4, not changed).
   * `_cosines` (`memory/recall.py`) multiplies in pure Python. On Kazma's
     store it takes 35 ms a recall (10 million multiplications for 60
     questions).
   * numpy would be faster, but rounding could move a tie, so the change
     needs a measurement of its own: every benchmark result identical, or
     the tie's order pinned.
   * What starts it: the next step on recall's time.
3. **The full-text index's prefix reads** (found in C4, not changed).
   * Of one recall's 208 statements on Kazma's store, 151 ran inside the
     FTS5 index, reading segments for the prefix query. An `optimize` after
     a fill, or a prefix index on the table, would cut them.
   * Either is a schema decision for every store.
   * What starts it: the keyword lane showing in recall's profile. At 10x it
     took 0.006 s of 0.156 s.
4. **One statement for each event among the ranked facts** (found in C4, not
   changed).
   * `_by_event` reads each event's latest occasions by a per-event order
     and LIMIT, which one statement does not keep.
   * It is declared in `tests/test_recall_statement_count.py`
     (`DECLARED_LOOPS`). A question names few events.
   * What starts it: a store whose recalls rank many events at once (a habit
     logged daily), seen in a recall's statement count.
