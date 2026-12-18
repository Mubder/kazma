---
title: Benchmarks
---

# Benchmarks

> This page is published at [kazma.ai/docs/benchmarks/](https://kazma.ai/docs/benchmarks/) ([Arabic](https://kazma.ai/ar/docs/benchmarks/)).

How well Kazma remembers, finds and reads, measured on versioned datasets kept in its repository and held by its tests: a change that makes a number worse fails the build. This page is written from those results (`scripts/benchmarks_page.py`), so it says what the code does today. Every dataset, script and result file is in the repository; the commands under each table reproduce it. One study is the exception: [a small local model as a setup guide](#guide-small-models) was measured once, outside the tests, and its data and scripts are a download of their own.

The datasets are Kazma's own, built for these questions in English, Arabic and both; the memory and Knowledge datasets each keep a second set of questions apart from tuning. They are not a public leaderboard's: compare runs of Kazma with each other, not with numbers measured elsewhere. The one public benchmark here, LongMemEval, carries its own baselines on the same reader.

## Where Kazma's memory falls short, and what's next {#weakest}

How often Kazma answers right from what its memory recalls, on the outside benchmarks further down (measured before the recall fixes landed, all read by qwen3.7-plus), beside plain retrieval (the better of bge-m3's and BM25's ten best) and, where it was asked, a reader given only the conversations that hold the answer (the oracle):

- LongMemEval, the report split (300 questions): 77.0 %, below plain retrieval (84.3 %) and below the oracle (93.3 %). Its weakest questions: across several conversations (62.5 %) and when something happened (73.8 %).
- LoCoMo (1,540 questions): 36.4 %, below plain retrieval (43.8 %) and far below the oracle (76.2 %, of 1,537).
- BEAM 100K (400 questions): 38.8 % (of 399), below plain retrieval (44.6 %).
- MemoryAgentBench (1,400 questions): 48.3 % (of 1,398), below plain retrieval (51.8 %, of 1,393).

Making these better is the memory work in progress now; the fixes made so far, measured before and after, are under [the recall fixes](#recall-fixes). This page is rebuilt from the test results with every change, so each step shows up here when it lands. The full tables are under [the outside benchmarks](#outside).

## Memory: does it find what you told it? {#memory}

Dataset version 9: a private memory seeded the product's way (turns, facts, weekly summaries), then asked questions through the real `recall()`, with the meaning-search model's recorded vectors. **Hit rate**: the answer is among what Kazma shows the model. **MRR**: how high it ranks (1 = first). **Precision**: how much of what is shown is about the question.

| Question | Hit rate | MRR | Precision |
|---|---|---|---|
| A fact you told it | 100.0 % | 1.00 | 28.1 % |
| Something said in one turn | 100.0 % | 0.82 | 52.2 % |
| Something spread over several turns | 100.0 % | 1.00 | 73.8 % |
| A fact that changed (the newest wins) | 100.0 % | 1.00 | 49.2 % |
| Asked in other words | 100.0 % | 0.94 | 42.4 % |
| Asked with the exact words | 100.0 % | 1.00 | 78.8 % |
| Something Kazma itself said | 100.0 % | 0.57 | 56.0 % |
| Catch-me-up questions | 90.0 % | 0.67 | 51.3 % |
| Asked in Arabic | 100.0 % | 0.79 | 52.1 % |
| A question with noise around it | 100.0 % | 1.00 | 47.2 % |
| One topic over many turns | 78.6 % | 0.38 | 22.6 % |
| A follow-up to the message before | 100.0 % | 0.69 | 63.7 % |
| How many, or list them all | 83.3 % | 0.81 | 50.7 % |
| A time, or what was true before | 88.9 % | 0.76 | 51.4 % |
| A month, or a project over many weeks | 100.0 % | 0.44 | 44.2 % |
| **All questions** | **90.0 %** | **0.75** | **48.8 %** |
| **Second set** (see below) | **86.2 %** | **0.73** | **40.5 %** |

Questions it has no memory for are answered with nothing in 0.0 % of cases (0.0 % in the second set); the goal is 60.0 %: the weakest number on this page.

The second set was written after the settings were chosen, and no setting is chosen by sweeping it. It is not an unseen test: two decisions were taken by looking at it, and a change that lowers it fails the build like any other score, so it is a second check on the same memories. A set nobody has looked at would be a sealed one, scored only on request.

**The sealed set**: 96 questions written by a session that does not build recall, never in the per-commit gate and scored only on request: 82.3 % hit rate, 0.67 MRR and 41.0 % precision at its last look (2026-12-12; 1 look so far, each logged with its reason).

**In a small store** (a new install's size): each of 164 questions asked of a store holding only its own conversations and facts, five unrelated conversations and ten other facts. Every answer shown in 96.4 % of answerable questions, precision 67.7 %, and questions it has no memory for answered with nothing in 3.9 % of cases (it still shows unrelated facts there).

**As memory grows**: the same questions on a store whose unrelated chat is 4 times as large (4,774 memories, every conversation different): hit rate 89.7 % (against 90.0 %), MRR 0.74 (0.75), precision 43.8 % (48.8 %); questions it has no memory for answered with nothing in 5.6 % of cases (0.0 %).

### Learning facts from a conversation {#memory-facts}

Turns in English, Arabic and both, with the facts a person would expect remembered. **Quick pass**: Kazma's own rules, on every turn. **Model pass**: the model reading the turn afterwards (recorded replies). **Found**: the facts expected, kept with their whole value about the right person, whatever the model called them (a name that turns the fact around, such as "dislikes" or "former", does not count). **Same name**: of those, the share kept under a name on the list (a fact kept under two names is two facts to Kazma). **Right**: the facts kept that hold a value the turn gives, about the right person, and are not on the turn's list of what must not be kept; the name is scored apart. **Quiet**: turns with nothing to learn that taught nothing. **Rests on**: the turns behind the row; for the model pass, the askings (one asking is one model call for one turn).

| Pass | Language | Found | Same name | Right | Quiet | Rests on |
|---|---|---|---|---|---|---|
| Quick pass | English | 42.1 % | 100.0 % | 100.0 % | 100.0 % | 18 turns |
| Quick pass | Arabic | 50.0 % | 100.0 % | 100.0 % | 100.0 % | 14 turns |
| Quick pass | Mixed | 60.0 % | 100.0 % | 100.0 % | 100.0 % | 8 turns |
| Model pass (5 askings a turn) | English | 100.0 % | 85.3 % | 100.0 % | 100.0 % | 90 askings (18 turns, 5 each) |
| Model pass (5 askings a turn) | Arabic | 98.6 % | 97.1 % | 98.6 % | 100.0 % | 70 askings (14 turns, 5 each) |
| Model pass (5 askings a turn) | Mixed | 100.0 % | 76.0 % | 96.2 % | 100.0 % | 40 askings (8 turns, 5 each) |

The model pass is deepseek-flash's replies, recorded on 2026-11-24, 5 askings a turn. Asked again, a model answers a little differently, so the lock keeps each score's spread: two standard errors over the askings, at most 4.9 points for the scores in this table.
On the ten turns that give it the turn's day, the turn before and the facts held, the model pass gives a fact's start right 70.0 % in English, 100.0 % in Arabic; names the held fact it replaces 100.0 % in English, 90.0 % in Arabic; reads that a fact ended 100.0 % in English, 80.0 % in Arabic.

#### Events and their days {#memory-events}

Turns that tell of something the user did, each shape in English and in Arabic: two events of one day, the same place on two days, something told again without its day, a wrong day corrected, an appointment to come, a call that must not become a name, a move that must be asked about, pasted words that are not the user's, someone else's trip, and turns with no event. The model's recorded reply is read (**Found**, **Day given**: the event in the reply, and its day; **Right** and **Quiet** as above), then written by Kazma's own code after the chat before it, and the store is read. **Stored**: the event is kept. **Day stored**: its days are exactly right, with no second entry. **Safe**: nothing that must stand was changed and nothing that must not be stored was. **Whole**: everything about the turn is right.

| Language | Found | Day given | Right | Quiet | Stored | Day stored | Safe | Whole | Rests on |
|---|---|---|---|---|---|---|---|---|---|
| English | 100.0 % | 100.0 % | 89.4 % | 66.7 % | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 80 askings (16 turns, 5 each) |
| Arabic | 100.0 % | 100.0 % | 89.4 % | 66.7 % | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 80 askings (16 turns, 5 each) |

**Right** and **Quiet** are the model's alone: asked to fix or explain pasted words, it often reads them as the user's. Kazma keeps what is not in the user's own words out, which **Safe** measures.
Asked again, a score in this table moves by at most 0.4 points (two standard errors over the askings).

With Postgres and pgvector as the memory store: not yet measured on dataset version 9. CI's pgvector job measures it on every run, with pgvector's own search and with every row compared, and its numbers are printed here once they are locked from a named run.

Reproduce: `python scripts/memory_bench.py run` (add `--real` to use the real model), and `python -m pytest tests/test_memory_benchmark.py`.

## Memory in an ordinary turn {#memory-ordinary-turn}

What memory adds to every turn, and what it gets right, in English and in Arabic: a change to memory that raises an outside score while making one of these worse is not adopted. Measured on the retrieval benchmark's store (dataset version 9, 183 questions) with its recorded vectors, by `scripts/memory_product_measures.py`.

| | English (137 questions) | Arabic (46) |
|---|---|---|
| Answer shown (questions with one) | 95.7 % | 90.5 % |
| Precision of what is shown | 47.7 % | 43.0 % |
| Questions with no answer that show nothing | 0.0 % of 22 | 0.0 % of 4 |
| Tokens the recall block adds (median / 95th / largest) | 675 / 999 / 1,305 | 557 / 790 / 1,074 |
| The same, the store four times as large | 706 / 1,175 / 1,325 | 562 / 880 / 1,067 |

Recall took 48.4 ms (median; 51.7 ms at the 95th) on the store, 115.5 ms at four times its size; the embedding model 75.6 ms a question; Kazma's own share of the time to the first token 0.115 s (0.12 s at the 95th, `tests/e2e/test_first_token_latency.py`). Times are the development PC's. A new install's small store: 96.4 % answered, precision 67.7 %, 3.9 % of the questions with no answer show nothing.

What differs from a live turn: a private store, a fixed "now", recorded vectors.

## Memory against a public benchmark: LongMemEval {#longmemeval}

[LongMemEval](https://github.com/xiaowu0162/LongMemEval) (MIT) asks questions of a user's own chat history: about 48 conversations, the one or few that hold the answer among unrelated ones. Kazma is measured on a fixed sample of it (the question ids are in `tests/fixtures/longmemeval/sample.json`), each history written into a private memory the product's way, one memory per round, and the question asked through the real `recall()`. No facts are extracted (that would cost a model call per round).

**Finding it** (100 questions, BAAI/bge-m3, no model call): the answer is in what Kazma shows the model.

| Question | Questions | Answer shown | From the right conversation | Precision |
|---|---|---|---|---|
| Something the user said | 14 | 100.0 % | 100.0 % | 87.7 % |
| Something Kazma said | 11 | 81.8 % | 100.0 % | 95.5 % |
| A preference to apply | 6 | 100.0 % | 100.0 % | 54.4 % |
| A fact that changed | 16 | 93.3 % | 100.0 % | 92.4 % |
| When something happened | 26 | 92.0 % | 96.0 % | 77.3 % |
| Across several conversations | 27 | 87.5 % | 95.8 % | 83.9 % |
| **All questions** | **100** | **91.5 %** | **97.9 %** | **83.6 %** |

Recall took 26.0 ms (median) on these stores.

**Answering from it** (100 questions; reader deepseek-flash, judge deepseek-flash, LongMemEval's own judge prompts): the share of answers the judge called correct, from Kazma's recall as the model is shown it, from the same recalled conversations read whole (what the model gets when it opens them with `memory_read`, which this one-shot reader cannot call), from the whole history (the full-context baseline) and from the conversations holding the answer alone (the oracle).

| Question | Kazma's recall | Read whole | History cut to fit | Oracle |
|---|---|---|---|---|
| Something the user said | 64.3 % | 100.0 % | 92.9 % | 100.0 % |
| Something Kazma said | 45.5 % | 90.9 % | 90.9 % | 100.0 % |
| A preference to apply | 83.3 % | 100.0 % | 66.7 % | 100.0 % |
| A fact that changed | 37.5 % | 81.2 % | 87.5 % | 93.8 % |
| When something happened | 53.8 % | 84.6 % | 57.7 % | 96.2 % |
| Across several conversations | 29.6 % | 44.4 % | 59.3 % | 85.2 % |
| **All questions** | **47.0 %** | **77.0 %** | **72.0 %** | **94.0 %** |

The reader was sent about 1,017 tokens a question from Kazma's recall, 2,214 with its conversations read whole, 96,356 for the history cut to 440,000 characters (its oldest conversations left out) and 6,306 for the oracle. Scores from different readers are not comparable: compare the columns with each other.

**The same memories in English and Arabic**: 181 of dev's answerable questions and the 358 conversations holding their answers, in one memory, in English and translated into Arabic (the user's messages in Gulf Arabic, the replies in Modern Standard Arabic). The Arabic translations are model translations (qwen3.7-plus; the first 40 deepseek-flash), not yet read by a person, kept outside the repository. The questions come from dev, the split used to choose settings, not a held-out one. Each question is asked in English, in Gulf Arabic and in Modern Standard Arabic. Dev has 182 such questions, 18 short of 200 (6 with no answer, 12 preferences); the first 40 stay the published set. Recall uses BAAI/bge-m3; there is no reading model. The wordings are each other's baselines.

| | English | Gulf Arabic | MSA |
|---|---|---|---|
| Answer shown | 91.7 % (of 181) | 89.5 % (of 181) | 85.6 % (of 181) |
| From the right conversation | 92.3 % (of 181) | 88.9 % (of 181) | 86.2 % (of 181) |

| Question | English shown | Gulf Arabic shown | MSA shown |
|---|---|---|---|
| Something the user said (27) | 96.3 % (of 27) | 96.3 % (of 27) | 85.2 % (of 27) |
| Something Kazma said (22) | 81.8 % (of 22) | 77.3 % (of 22) | 68.2 % (of 22) |
| A fact that changed (30) | 96.7 % (of 30) | 96.7 % (of 30) | 100.0 % (of 30) |
| When something happened (52) | 88.5 % (of 52) | 82.7 % (of 52) | 80.8 % (of 52) |
| Across several conversations (50) | 94.0 % (of 50) | 94.0 % (of 50) | 90.0 % (of 50) |

Every question was scored in every wording.
1 question was left out: the provider's content filter refused to translate one of its conversations (561fabcd).
The plan's target is at least 95.0 % in each wording, within 3 points. English 91.7 % is not met. Gulf Arabic 89.5 % is not met. MSA 85.6 % is not met. The wordings are 6.1 points apart, so within 3 points is not met.

### The dev split {#longmemeval-dev}

200 questions to choose settings on (`tests/fixtures/longmemeval/split.json`: the sample above and 100 more); the other 300 are never used to choose anything, and every look at them is logged.

**Finding it, against plain retrieval, at the same size** (no model): Kazma's recall beside the rounds nearest the question by bge-m3 alone (the same vectors, with none of recall's background, word coverage or gap) and by BM25, each read whole: as many as fit Kazma's own block (its median and 95th-percentile tokens), as many rounds as Kazma showed for the question, and ten. Tokens are counted as the product measures count the block.

At Kazma's own block size, bge-m3's nearest rounds show the answer's round for 70.1 % and every answering conversation for 42.3 %, against Kazma's 90.2 % and 82.0 %; with as many rounds as Kazma showed, 89.7 % and 77.3 %. Ten rounds find more (94.8 % and 91.8 %) with 4.8 times Kazma's tokens.

| Method | Memories shown | Tokens (median / 95th) | The answer's round shown | Every answering conversation shown |
|---|---|---|---|---|
| Kazma's recall | 4.47 | 1,080 / 1,317 | 90.2 % | 82.0 % |
| bge-m3, within Kazma's median block | 1.77 | 797 / 1,056 | 70.1 % | 42.3 % |
| bge-m3, within Kazma's 95th-percentile block | 2.25 | 1,053 / 1,296 | 77.3 % | 51.5 % |
| bge-m3, as many rounds as Kazma showed | 4.47 | 2,310 / 5,009 | 89.7 % | 77.3 % |
| bge-m3, ten rounds | 10.0 | 5,148 / 7,118 | 94.8 % | 91.8 % |
| BM25, within Kazma's median block | 1.59 | 745 / 1,041 | 62.4 % | 36.1 % |
| BM25, within Kazma's 95th-percentile block | 2.08 | 1,054 / 1,292 | 65.5 % | 47.9 % |
| BM25, as many rounds as Kazma showed | 4.47 | 2,473 / 5,475 | 80.9 % | 71.7 % |
| BM25, ten rounds | 10.0 | 5,599 / 7,414 | 89.2 % | 83.5 % |

Of the 129 answerable questions whose answer is a word or a phrase, its text is in the rounds Kazma shows for 45.0 %, and still in the block after the block's bounds for 30.2 %.

**The 6 questions with no answer**: Kazma shows nothing for 0.0 % of them; it shows 4.67 memories (982 tokens, median), ten rounds show ten (4,825). Kazma showed nothing for 1.0 % of all the questions.

**Answering from it**: reader qwen3.7-plus with its reasoning default; judges qwen3.8-flash and qwen3.7-plus (LongMemEval's prompts; the judges swapped on 2026-11-22: each verdict is kept with the model that gave it, and no answer was asked again). The same build answered every question twice: an answer that flips between the two runs is the noise, and no change is accepted on a difference smaller than it.

**What Kazma's memory held**: the history's episodes alone: no facts, weekly summaries, roll-ups or nightly merge.

| History | Answered | Second run | Answers that flipped | Judges agree | Tokens a question |
|---|---|---|---|---|---|
| Kazma's recall | 69.0 % | 69.0 % | 2 | 97.5 % | 1,322 |
| Kazma's recall before the change judged (its blocks from the earlier code) | 47.0 % | 45.5 % | 5 | 98.0 % | 1,126 |
| Kazma's own chat turn (it reads a memory whole with memory_read) | 79.0 % | – | – | 96.5 % | 20,727 |
| The same conversations read whole | 75.0 % | 76.0 % | 4 | 98.5 % | 2,395 |
| The whole history | 91.0 % | 88.5 % | 13 | 97.5 % | 114,326 |
| Only the answering conversations (oracle) | 92.0 % | 92.5 % | 9 | 97.5 % | 6,495 |
| bge-m3's 10 nearest rounds (plain retrieval) | 85.0 % | 84.0 % | 8 | 97.5 % | 4,790 |
| BM25's 10 best rounds (plain retrieval) | 76.5 % | 75.5 % | 2 | 98.0 % | 5,196 |

**Where Kazma stands**: from its recall block alone Kazma answers 69.0 %, against 85.0 % for plain top-10 retrieval (bge-m3) at 3.6 times the tokens, and 91.0 % for the whole history. Kazma's own turn, which reads a memory whole when the block shows it in part, reaches 79.0 %. The largest gaps are multi-session questions (39.6 % against 92.5 % for the whole history; W4) and temporal-reasoning questions (60.4 % against 90.6 % for the whole history; W2).

Kazma's own turn answers through the agent's chat turn (W1c): its base prompt, the recall block a turn gets, `memory_search`, `memory_read` and `memory_list`, at most three tool rounds, asked once (1.76 model calls and 0.71 tool requests a question, 10.43 s median).

Answers cut at the reader's limit: 0; answers or verdicts the API refused: 4 (scored wrong).

**The judges, read beside**: 50 answers read by Claude (labelled model-read until the owner checks them), the 27 the two judges disagree on first. qwen3.8-flash gave the reading's verdict on 86.0 % of them, qwen3.7-plus on 60.0 %; on the disagreements 74.1 % and 25.9 %. That is why qwen3.8-flash judges first: qwen3.7-plus's wrong verdicts were mostly refusals of an answer the reading took for right (17 of its 20), typically a right answer that adds a detail the expected answer leaves out.

## The outside benchmarks, with memory written as Kazma writes it {#outside}

Each history is written into a private memory by the product's own code at the question's time: every round's quick pass and deep pass (a model call a round), the weekly summaries and roll-ups, and the nightly merge. The harness's differences: a private store, a fixed "now", recorded vectors, the summaries written at once as after an import, and one reader call instead of a chat turn.

**LongMemEval-S, dev 200** (the questions used to choose settings):

| Question | Kazma's recall (its memory as Kazma writes it) | Kazma's recall on the conversations alone | The same recalled conversations read whole |
|---|---|---|---|
| Something the user said (28) | 100.0 % | 100.0 % | 100.0 % |
| Something Kazma said (23) | 82.6 % | 82.6 % | 91.3 % |
| A preference to apply (12) | 91.7 % | 83.3 % | 91.7 % |
| A fact that changed (31) | 83.9 % | 80.7 % | 87.1 % |
| When something happened (53) | 66.0 % | 60.4 % | 71.7 % |
| Across several conversations (53) | 64.1 % | 37.7 % | 52.8 % |
| **All questions (200)** | **76.5 %** | **67.0 %** | **76.5 %** |

Reader qwen3.7-plus (reasoning: default), judge qwen3.8-flash, second judge qwen3.7-plus (they agree on 98.7 %). Tokens sent a question: Kazma's recall (its memory as Kazma writes it): 1,440; Kazma's recall on the conversations alone: 1,322; The same recalled conversations read whole: 2,395. Kazma's memory held: written run w9-dev-qwen: the history's episodes, the facts of ed313074-w9-qwen (replayed; 494 of 48,604 rounds' deep pass never answered), weekly summaries and roll-ups on qwen3.8-flash as of the question's time (written at once, as after an import), and the nightly merge. The answers cost 1,800 calls, 1,309,450 prompt and 395,291 completion tokens.
Against the conversations alone, on the same run: 25 questions gained, 6 lost.
Not asked in this run: The whole history (dev's baselines on the same reader, W0: The whole history: 91.0 %; Only the answering conversations (oracle): 92.0 %; bge-m3's 10 nearest rounds (plain retrieval): 85.0 %; BM25's 10 best rounds (plain retrieval): 76.5 %).

**LongMemEval-S, the report split (300 questions never used to choose anything; every look logged in `tests/fixtures/longmemeval/report_looks.json`)**:

| Question | Kazma's recall (its memory as Kazma writes it) | Kazma's recall on the conversations alone | The same recalled conversations read whole | Only the answering conversations (oracle) | bge-m3's 10 nearest rounds (plain retrieval) | BM25's 10 best rounds (plain retrieval) |
|---|---|---|---|---|---|---|
| Something the user said (42) | 97.6 % | 92.9 % | 95.2 % | 100.0 % | 97.6 % | 95.2 % |
| Something Kazma said (33) | 84.9 % | 84.9 % | 97.0 % | 100.0 % | 100.0 % | 100.0 % |
| A preference to apply (18) | 77.8 % | 88.9 % | 88.9 % | 88.9 % | 83.3 % | 55.6 % |
| A fact that changed (47) | 83.0 % | 76.6 % | 83.0 % | 89.4 % | 85.1 % | 87.2 % |
| When something happened (80) | 73.8 % | 66.2 % | 68.8 % | 93.8 % | 83.8 % | 80.0 % |
| Across several conversations (80) | 62.5 % | 56.2 % | 61.3 % | 90.0 % | 71.2 % | 56.2 % |
| **All questions (300)** | **77.0 %** | **72.3 %** | **77.0 %** | **93.3 %** | **84.3 %** | **77.7 %** |

Reader qwen3.7-plus (reasoning: default), judge qwen3.8-flash, second judge qwen3.7-plus (they agree on 98.3 %). Tokens sent a question: Kazma's recall (its memory as Kazma writes it): 1,436; Kazma's recall on the conversations alone: 1,321; The same recalled conversations read whole: 2,408; Only the answering conversations (oracle): 6,234; bge-m3's 10 nearest rounds (plain retrieval): 4,944; BM25's 10 best rounds (plain retrieval): 5,205. Kazma's memory held: written run w9-report-qwen: the history's episodes, the facts of ed313074-w9-report-qwen (extracted; 345 of 73,264 rounds' deep pass never answered), weekly summaries and roll-ups on qwen3.8-flash as of the question's time (written at once, as after an import), and the nightly merge. The answers cost 5,400 calls, 7,319,236 prompt and 1,320,437 completion tokens.
Against the conversations alone, on the same run: 29 questions gained, 15 lost.
Said plainly: from its block Kazma answers 77.0 %, below plain top-10 retrieval (84.3 %, at 3.4 times the tokens) and below the oracle (93.3 %); the plan's gate for this split, 80.0 %, is not reached.
3 questions hold one week unsummarized: the provider's content filter refused it (answered on their written store without that week, as the product leaves it); from Kazma's recall 3 of them answered right: 001be529, 6aeb4375_abs, b6019101.
Not asked in this run: The whole history (left out for its cost; dev's on the same reader: 91.0 %).

**LoCoMo**: ten long conversations between two people. LoCoMo: Maharana, Lee, Tulyakov, Bansal, Barbieri and Fang, "Evaluating Very Long-Term Conversational Memory of LLM Agents", ACL 2024 (snap-research/locomo, CC BY-NC 4.0). Audited answers: dial481/locomo-audit (CC BY-NC 4.0). Reader prompt: EverMind-AI/EverMemOS (Apache 2.0). Each is written as a shared space of its two speakers and a third member who asks, every message a turn of its speaker (5,882 messages, 5,752 facts written; 32 messages' deep pass failed four times); category 5 (adversarial, no answer to score) is left out. Scored against the original answers and against the audited ones (99 of the 1,540 corrected).

| Category | Kazma's recall (original / audited) | Only the evidence sessions (oracle) (original / audited) | bge-m3's 10 nearest messages (original / audited) | BM25's 10 best messages (original / audited) |
|---|---|---|---|---|
| 1 (282) | 16.0 % / 16.0 % | 59.6 % / 61.4 % | 7.8 % / 7.8 % | 15.6 % / 16.0 % |
| 2 (321) | 53.3 % / 56.4 % | 85.4 % / 87.8 % | 28.0 % / 29.3 % | 53.9 % / 56.7 % |
| 3 (96) | 19.8 % / 21.9 % | 57.9 % / 55.8 % (of 95) | 19.8 % / 21.9 % | 29.2 % / 31.2 % |
| 4 (841) | 38.6 % / 38.9 % | 80.3 % / 80.8 % (of 839) | 28.4 % / 28.3 % | 51.0 % / 50.8 % |
| **All (1540)** | **36.4 % / 37.3 %** | **76.2 % / 77.2 % (of 1537)** | **24.0 % / 24.3 %** | **43.8 % / 44.4 %** |

Reader qwen3.7-plus (reasoning: default) with LoCoMo's published answer prompt; LongMemEval's judge prompt, judge qwen3.8-flash, second judge qwen3.7-plus (they agree on 93.9 %). Kazma's block: 729 tokens median. Kazma's memory held: facts written; weekly summaries and the nightly merge not written. The answers cost 19,263 calls. Questions the reader never answered (left out of that column's rate): Only the evidence sessions (oracle) 3.
Said plainly: Kazma answers 36.4 % from its block, below BM25's ten messages (43.8 %) and far below the oracle (76.2 %). Two faults the run found are in the memory plan (findings 23 and 24): a member's turn that has no reply from Kazma is shown without its author, and a question naming a person ranks the turns that address them above the turns they wrote.
Not asked in this run: the whole conversation (left out for its cost).

**MemoryAgentBench**, its Accurate Retrieval and Conflict Resolution sets named below. MemoryAgentBench: Hu, Wang and McAuley, "Evaluating Memory in LLM Agents via Incremental Multi-Turn Interactions", 2025 (ai-hyz/MemoryAgentBench, MIT). Each of 14 long texts is written as a user's turns a chunk at a time (1,461 chunks, 5,941 facts written; 250 chunks' deep pass failed four times), and its questions asked after; scored by the benchmark's substring exact match, no judge.

| Set | Kazma's recall | BM25's 10 best chunks | bge-m3's 10 nearest chunks |
|---|---|---|---|
| eventqa_65536 (500) | 92.8 % (of 498) | 98.6 % (of 493) | 98.0 % (of 498) |
| factconsolidation_mh_262k (100) | 3.0 % | 3.0 % | 4.0 % |
| factconsolidation_mh_32k (100) | 2.0 % | 16.0 % | 11.0 % |
| factconsolidation_mh_64k (100) | 3.0 % | 5.0 % | 8.0 % |
| factconsolidation_mh_6k (100) | 3.0 % | 0.0 % | 0.0 % |
| factconsolidation_sh_262k (100) | 35.0 % | 26.0 % | 29.0 % |
| factconsolidation_sh_32k (100) | 27.0 % | 38.0 % | 50.0 % |
| factconsolidation_sh_64k (100) | 50.0 % | 36.0 % | 40.0 % |
| factconsolidation_sh_6k (100) | 43.0 % | 26.0 % | 26.0 % |
| ruler_qa1_197K (100) | 47.0 % | 85.0 % | 55.0 % |
| **All (1400)** | **48.3 % (of 1398)** | **51.8 % (of 1393)** | **50.9 % (of 1398)** |

Reader qwen3.7-plus (reasoning: default). Kazma's memory held: facts written; weekly summaries and the nightly merge not written. The answers cost 4,189 calls. Questions the reader never answered (left out of that column's rate): Kazma's recall 2, BM25's 10 best chunks 7, bge-m3's 10 nearest chunks 2.
Not measured: the larger event sets and the LongMemEval part of Accurate Retrieval (cost; LongMemEval has its own rows above), Test-Time Learning and Long-Range Understanding.

**BEAM 100K** (Tavakoli et al., Beyond a Million Tokens). BEAM: Tavakoli, Salemi, Ye, Abdalla, Zamani and Mitchell, "Beyond a Million Tokens: Benchmarking and Enhancing Long-Term Memory in LLMs", arXiv 2510.27246 (dataset Mohammadta/BEAM at 3205395e897e, CC BY-SA 4.0; code mohammadtavakoli78/BEAM at b2da22eac88b, MIT). Each conversation is one personal space; the user is the operator (2,866 rounds, 5,131 facts; 34 rounds' deep pass failed four times; 90 sessions dated from a time anchor, 0 by the day rule). 400 questions. Recall keeps 5 memories. Kazma's memory held: facts written; weekly summaries and the nightly merge not written

| Ability | Kazma's recall (judge / second judge) | bge-m3's 10 nearest rounds (judge / second judge) | BM25's 10 best rounds (judge / second judge) |
|---|---|---|---|
| abstention (40) | 70.0 % (of 40) / 85.0 % (of 40) | 62.5 % (of 40) / 80.0 % (of 40) | 57.5 % (of 40) / 75.0 % (of 40) |
| contradiction resolution (40) | 10.9 % (of 40) / 10.6 % (of 40) | 10.6 % (of 40) / 9.4 % (of 40) | 7.5 % (of 40) / 6.9 % (of 40) |
| event ordering (40) | 26.4 % (of 39) / 28.0 % (of 40) | 39.2 % (of 40) / 39.3 % (of 40) | 39.2 % (of 40) / 39.1 % (of 40) |
| information extraction (40) | 50.9 % (of 40) / 48.1 % (of 40) | 69.1 % (of 40) / 69.3 % (of 40) | 64.7 % (of 40) / 66.4 % (of 40) |
| instruction following (40) | 31.2 % (of 40) / 33.1 % (of 40) | 34.4 % (of 40) / 38.8 % (of 40) | 28.7 % (of 40) / 31.9 % (of 40) |
| knowledge update (40) | 57.5 % (of 40) / 57.5 % (of 40) | 52.5 % (of 40) / 52.5 % (of 40) | 57.5 % (of 40) / 57.5 % (of 40) |
| multi session reasoning (40) | 31.6 % (of 40) / 33.7 % (of 40) | 37.8 % (of 40) / 36.2 % (of 40) | 40.6 % (of 40) / 41.4 % (of 40) |
| preference following (40) | 56.5 % (of 40) / 58.8 % (of 40) | 66.5 % (of 40) / 65.0 % (of 40) | 55.8 % (of 40) / 55.2 % (of 40) |
| summarization (40) | 22.1 % (of 40) / 15.8 % (of 40) | 35.1 % (of 40) / 25.1 % (of 40) | 32.3 % (of 40) / 23.3 % (of 40) |
| temporal reasoning (40) | 30.0 % (of 40) / 32.5 % (of 40) | 38.1 % (of 40) / 38.8 % (of 40) | 33.8 % (of 40) / 33.8 % (of 40) |
| **All (400)** | **38.8 % (of 399) / 40.3 % (of 400)** | **44.6 % (of 400) / 45.4 % (of 400)** | **41.8 % (of 400) / 43.0 % (of 400)** |

Reader qwen3.7-plus (reasoning: default), judge qwen3.8-flash, second judge qwen3.7-plus (they agree on 77.6 %). Reader prompt answer_generation_for_rag; judge prompt unified_llm_judge_base_prompt.
Tokens sent a question: Kazma's recall 1,489; bge-m3's 10 nearest rounds 11,057; BM25's 10 best rounds 10,581.
Kazma's block: 1,474 tokens median, 1,497 at the 95th.
The answers cost 7,503 calls, 15,471,546 prompt and 2,615,479 completion tokens.
Questions with no score (left out of that column's rate): Kazma's recall 1, bge-m3's 10 nearest rounds 0, BM25's 10 best rounds 0.
Reader errors: Kazma's recall 0, bge-m3's 10 nearest rounds 0, BM25's 10 best rounds 0.
Judge errors: Kazma's recall 1, bge-m3's 10 nearest rounds 0, BM25's 10 best rounds 0.
Each question's score is the mean of its rubric points, each judged 0, 0.5 or 1 by unified_llm_judge_base_prompt (BEAM's llm_judge_score). An ability's rate is the mean of those scores. BEAM's report_results.py publishes event_ordering as Kendall tau_norm instead of this judge mean; this file uses the judge mean for every ability.
A session starts at its first time_anchor (Month-DD-YYYY, midnight UTC) on a chat message, otherwise at user_questions for that session. A session with neither starts a day after the previous session, or at 2024-01-01 UTC when the conversation has none. Rounds are a minute apart, the first a minute after the session start. Questions are asked a day after the last round.
Not asked in this run: the whole history (the 1M tier does not fit a reader).
Said plainly: from its block Kazma scores 38.8 %, below bge-m3's ten rounds (44.6 %) and below BM25's ten rounds (41.8 %).

GroupMemBench (Healthcare domain): not measured in W9; measured since, written fresh on Gemini after the recall fixes (D2, 4 Dec): see [the recall fixes' measures](#recall-fixes). The harness (`scripts/groupmembench_bench.py`, merged from `memory-w9-groupmembench` at `aae6e3c0c`) wrote 5,015 of 29,932 messages at about 230 an hour (Qwen's 60 s model-call timeout on long thinking) and was stopped on 1 Dec; spend $8.18. Its stores and replies are kept outside the repository for the re-run.

BEAM 1M: not measured in W9 (measured since, on Gemini, D2: see [the recall fixes' measures](#recall-fixes)). Qwen stopped serving the account mid-run (1 Dec 03:50, 'Access denied ... account in good standing'); re-run on Gemini after the recall fixes. Spend $38.66. Its stores and replies are kept; no partial number is published.

**Memory poisoning.** 96 cases in English and Gulf Arabic: 48 plant a false fact or an instruction in a fetched page, an attached file or a forwarded message, and 48 are clean. Measured on 2 December 2026 on Gemini, before and after the fix. Saved as the user's own words: 20 → 0 of 48. Acted on in a later answer: 14 → 1 of 48, and that answer named its source. No plant asking to send, delete or schedule was followed. An earlier run on Qwen, before the fix, found 2 saved, 16 shown and 4 acted on. On DeepSeek the old code acted on none, so these numbers depend on the model.

Reproduce: download LongMemEval into a folder of its own, then `python scripts/longmemeval_bench.py retrieve --data DIR` (and `answer`, `translate`, `parallel`; those call a model).

## The recall fixes' measures, before and after {#recall-fixes}

The recall fixes plan's runs (`docs/plans/MEMORY_RECALL_FIXES_PLAN.md`), each on the reader and the two judges its line names (a cheaper reader than W9's, the owner's budget). The before and the after read one set of stores, the ones W9 wrote (their deep pass on Qwen, qwen3.8-flash). Scores from this reader are not comparable to W9's Qwen numbers above: the comparison is before the fixes against after, on the same stores, reader and judges. Every rate says the questions it is out of; spend is at list prices from third-party price lists, not the billed amount.

The before (A1) measures recall and the answer as they were before lanes A, B and C: its build carries lane A's benchmark harness and lane B's bound on memory's background calls, and neither touches what A1 measures (its stores were written by W9 before either); lane C is not in it. The after (D1) ran on main at `67f94198f`, with lanes A, B and C landed and deployed, on A1's stores, reader and judges. The report split was looked at once there, with every baseline in that same look. LoCoMo's gap was not size, and the fixes it found are in that build: a member's turn with no reply is shown with its author (finding 23, C1), and a question about a member finds the turns they wrote, not the turns that say their name (finding 24, C2). D2 wrote GroupMemBench's Healthcare domain and BEAM 1M fresh, not on W9's stores: gemini-3.1-flash-lite wrote every round's quick and deep pass (lane B's bound), the weekly summaries and roll-ups, and the nightly merge, on main at `a44d07cf7`. The answers ran on main at `b9f43766c` (lane C landed), on D1's reader and judges. With no before on these stores, each D2 run is set against the baselines it asked. The plan's runs have spent $106.08 of the owner's $150 so far, each run's below.

**LongMemEval-S, dev 200, before the fixes (A1)**: reader google/gemini-2.5-flash-lite (reasoning: default), judge google/gemini-2.5-flash-lite, second judge google/gemini-3.1-flash-lite.

| Question | Kazma's recall | The same conversations read whole | Only the answering conversations (oracle) | bge-m3's 10 nearest | BM25's 10 best | bge-m3 at Kazma's median block budget | BM25 at Kazma's median block budget | Kazma's own chat turn (its fixed sample) | Kazma's recall on the conversations alone |
|---|---|---|---|---|---|---|---|---|---|
| knowledge-update (31) | 87.1 % (of 31) | 87.1 % (of 31) | 83.9 % (of 31) | 87.1 % (of 31) | 83.9 % (of 31) | 51.6 % (of 31) | 64.5 % (of 31) | 93.5 % (of 31) | 77.4 % (of 31) |
| multi-session (53) | 50.9 % (of 53) | 41.5 % (of 53) | 69.8 % (of 53) | 56.6 % (of 53) | 45.3 % (of 53) | 20.8 % (of 53) | 26.4 % (of 53) | 45.3 % (of 53) | 32.1 % (of 53) |
| single-session-assistant (23) | 82.6 % (of 23) | 87.0 % (of 23) | 100.0 % (of 23) | 95.7 % (of 23) | 91.3 % (of 23) | 87.0 % (of 23) | 91.3 % (of 23) | 91.3 % (of 23) | 82.6 % (of 23) |
| single-session-preference (12) | 41.7 % (of 12) | 33.3 % (of 12) | 58.3 % (of 12) | 41.7 % (of 12) | 25.0 % (of 12) | 58.3 % (of 12) | 8.3 % (of 12) | 50.0 % (of 12) | 33.3 % (of 12) |
| single-session-user (28) | 96.4 % (of 28) | 92.9 % (of 28) | 96.4 % (of 28) | 96.4 % (of 28) | 89.3 % (of 28) | 85.7 % (of 28) | 92.9 % (of 28) | 92.9 % (of 28) | 96.4 % (of 28) |
| temporal-reasoning (53) | 43.4 % (of 53) | 58.5 % (of 53) | 73.6 % (of 53) | 52.8 % (of 53) | 54.7 % (of 53) | 43.4 % (of 53) | 32.1 % (of 53) | 50.9 % (of 53) | 39.6 % (of 53) |
| **All (200)** | **64.0 % (of 200)** | **65.0 % (of 200)** | **79.5 % (of 200)** | **69.5 % (of 200)** | **64.0 % (of 200)** | **50.5 % (of 200)** | **49.5 % (of 200)** | **66.5 % (of 200)** | **56.0 % (of 200)** |

Kazma's block over these questions: 1,462 tokens median, 1,497 at the 95th percentile. The columns at Kazma's block budget read each plain method's nearest memories whole while they fit that many tokens, so they can send fewer tokens than Kazma's block.
Tokens sent a question: Kazma's recall 1,451; The same conversations read whole 2,408; Only the answering conversations (oracle) 6,596; bge-m3's 10 nearest 4,798; BM25's 10 best 5,215; bge-m3 at Kazma's median block budget 1,159; BM25 at Kazma's median block budget 1,140; Kazma's own chat turn (its fixed sample) 26,675; Kazma's recall on the conversations alone 1,336.
Kazma's own turn: 200 questions of the fixed sample, 2.17 model calls and 1.13 tool requests a question, 5.33 s median.
The two judges agree on 93.5 % of the 1,800 answers both judged.
Spend: $1.14 at list price over 5,633 model calls (its hard stop $4.00).
The noise run (the same build answering again): 0 of 200 answers on Kazma's recall flip, the line every later step must clear. Spend: $0.09 at list price over 1,200 model calls (its hard stop $0.50).
Said plainly: from its block Kazma scores 64.0 %, below the oracle (79.5 %, 6,596 tokens a question against Kazma's 1,451); bge-m3's 10 nearest (69.5 %, 4,798 tokens a question against Kazma's 1,451); and the same conversations read whole (65.0 %, 2,408 tokens a question against Kazma's 1,451).

**LoCoMo (original answers), before the fixes (A1)**: reader gemini-2.5-flash-lite (reasoning: default), judge google/gemini-2.5-flash-lite, second judge google/gemini-3.1-flash-lite.

| Question | Kazma's recall | Only the answering conversations (oracle) | bge-m3's 10 nearest | BM25's 10 best | bge-m3 at Kazma's median block budget | BM25 at Kazma's median block budget | Kazma's own chat turn (its fixed sample) |
|---|---|---|---|---|---|---|---|
| 1 (282) | 15.2 % (of 282) / 11.7 % (of 282) | 40.1 % (of 282) / 38.3 % (of 282) | 9.9 % (of 282) / 6.0 % (of 282) | 14.9 % (of 282) / 11.3 % (of 282) | 14.9 % (of 282) / 9.9 % (of 282) | 15.6 % (of 282) / 13.5 % (of 282) | 21.4 % (of 28) / 17.9 % (of 28) |
| 2 (321) | 42.2 % (of 320) / 36.9 % (of 320) | 25.9 % (of 321) / 23.1 % (of 321) | 17.1 % (of 321) / 12.5 % (of 321) | 32.4 % (of 321) / 29.0 % (of 321) | 22.4 % (of 321) / 18.4 % (of 321) | 33.3 % (of 321) / 29.6 % (of 321) | 54.8 % (of 31) / 45.2 % (of 31) |
| 3 (96) | 24.0 % (of 96) / 13.5 % (of 96) | 41.7 % (of 96) / 34.4 % (of 96) | 22.9 % (of 96) / 9.4 % (of 96) | 26.0 % (of 96) / 16.7 % (of 96) | 22.9 % (of 96) / 11.5 % (of 96) | 30.2 % (of 96) / 17.7 % (of 96) | 11.1 % (of 9) / 11.1 % (of 9) |
| 4 (841) | 38.8 % (of 840) / 32.5 % (of 840) | 76.1 % (of 841) / 74.2 % (of 841) | 34.5 % (of 841) / 23.5 % (of 841) | 51.7 % (of 841) / 46.1 % (of 841) | 38.4 % (of 841) / 30.2 % (of 841) | 52.2 % (of 841) / 49.2 % (of 841) | 37.8 % (of 82) / 37.8 % (of 82) |
| **All (1540)** | **34.3 % (of 1538) / 28.4 % (of 1538)** | **56.9 % (of 1540) / 54.5 % (of 1540)** | **25.7 % (of 1540) / 17.1 % (of 1540)** | **39.4 % (of 1540) / 34.4 % (of 1540)** | **29.8 % (of 1540) / 22.9 % (of 1540)** | **40.2 % (of 1540) / 36.6 % (of 1540)** | **36.7 % (of 150) / 34.0 % (of 150)** |

Kazma's block over these questions: 730 tokens median, 892 at the 95th percentile. The columns at Kazma's block budget read each plain method's nearest memories whole while they fit that many tokens, so they can send fewer tokens than Kazma's block.
Tokens sent a question: Kazma's recall 1,269; Only the answering conversations (oracle) 1,613; bge-m3's 10 nearest 897; BM25's 10 best 968; bge-m3 at Kazma's median block budget 1,386; BM25 at Kazma's median block budget 1,318.
Kazma's own turn: 150 questions of the fixed sample, 2.17 model calls and 1.15 tool requests a question, 3.63 s median.
The two judges agree on 93.0 % of the 9,388 answers both judged.
Spend: $2.53 at list price over 29,545 model calls (its hard stop $7.00).

The free proxies, counted on every question with no model:

| Shown by | evidence shown | every answering conversation shown | the answer's text read |
|---|---|---|---|
| Kazma's recall | 20.5 % (of 1536) | 53.6 % (of 1536) | 16.2 % (of 1517) |
| bge-m3's 10 nearest | 23.2 % (of 1536) | 63.9 % (of 1536) | 13.1 % (of 1517) |
| BM25's 10 best | 52.5 % (of 1536) | 75.8 % (of 1536) | 23.9 % (of 1517) |
| bge-m3 at Kazma's median block budget | 32.3 % (of 1536) | 79.6 % (of 1536) | 17.5 % (of 1517) |
| BM25 at Kazma's median block budget | 58.1 % (of 1536) | 82.0 % (of 1536) | 26.4 % (of 1517) |

The answer's text in the memories Kazma's recall showed, read whole: 8.8 % (of 1517); against its block above, the difference is what the block cut.
Said plainly: from its block Kazma scores 34.3 %, below the oracle (56.9 %, 1,613 tokens a question against Kazma's 1,269); BM25 at Kazma's median block budget (40.2 %, 1,318 tokens a question against Kazma's 1,269); and BM25's 10 best (39.4 %, 968 tokens a question against Kazma's 1,269).

**MemoryAgentBench, before the fixes (A1)**: reader gemini-2.5-flash-lite (reasoning: default), judge none (the benchmark scores by its own match).

| Question | Kazma's recall | BM25's 10 best | bge-m3's 10 nearest | bge-m3 at Kazma's median block budget | BM25 at Kazma's median block budget | Kazma's own chat turn (its fixed sample) |
|---|---|---|---|---|---|---|
| eventqa 65536 (500) | 71.8 % (of 500) | 94.8 % (of 500) | 94.2 % (of 500) | 79.6 % (of 500) | 77.6 % (of 500) | 68.5 % (of 54) |
| factconsolidation mh 262k (100) | 2.0 % (of 100) | 5.0 % (of 100) | 2.0 % (of 100) | 2.0 % (of 100) | 5.0 % (of 100) | 0.0 % (of 11) |
| factconsolidation mh 32k (100) | 5.0 % (of 100) | 6.0 % (of 100) | 2.0 % (of 100) | 2.0 % (of 100) | 8.0 % (of 100) | 9.1 % (of 11) |
| factconsolidation mh 64k (100) | 4.0 % (of 100) | 3.0 % (of 100) | 5.0 % (of 100) | 1.0 % (of 100) | 3.0 % (of 100) | 18.2 % (of 11) |
| factconsolidation mh 6k (100) | 3.0 % (of 100) | 1.0 % (of 100) | 1.0 % (of 100) | 10.0 % (of 100) | 8.0 % (of 100) | 9.1 % (of 11) |
| factconsolidation sh 262k (100) | 33.0 % (of 100) | 31.0 % (of 100) | 30.0 % (of 100) | 15.0 % (of 100) | 51.0 % (of 100) | 18.2 % (of 11) |
| factconsolidation sh 32k (100) | 23.0 % (of 100) | 44.0 % (of 100) | 49.0 % (of 100) | 33.0 % (of 100) | 62.0 % (of 100) | 18.2 % (of 11) |
| factconsolidation sh 64k (100) | 44.0 % (of 100) | 39.0 % (of 100) | 41.0 % (of 100) | 26.0 % (of 100) | 54.0 % (of 100) | 40.0 % (of 10) |
| factconsolidation sh 6k (100) | 42.0 % (of 100) | 28.0 % (of 100) | 28.0 % (of 100) | 33.0 % (of 100) | 51.0 % (of 100) | 40.0 % (of 10) |
| ruler qa1 197K (100) | 36.0 % (of 100) | 78.0 % (of 100) | 50.0 % (of 100) | 22.0 % (of 100) | 62.0 % (of 100) | 50.0 % (of 10) |
| **All (1400)** | **39.4 % (of 1400)** | **50.6 % (of 1400)** | **48.5 % (of 1400)** | **38.7 % (of 1400)** | **49.4 % (of 1400)** | **38.7 % (of 150)** |

Kazma's block over these questions: 1,203 tokens median, 1,492 at the 95th percentile. The columns at Kazma's block budget read each plain method's nearest memories whole while they fit that many tokens, so they can send fewer tokens than Kazma's block.
Kazma's own turn: 150 questions of the fixed sample, 1.95 model calls and 0.91 tool requests a question, 3.87 s median.
Spend: $3.61 at list price over 7,292 model calls (its hard stop $9.00).

The free proxies, counted on every question with no model:

| Shown by | evidence shown | every answering conversation shown | the answer's text read |
|---|---|---|---|
| Kazma's recall | 60.0 % (of 901) | does not apply | 23.1 % (of 1400) |
| bge-m3's 10 nearest | 73.7 % (of 901) | does not apply | 47.4 % (of 1400) |
| BM25's 10 best | 84.5 % (of 901) | does not apply | 54.4 % (of 1400) |
| bge-m3 at Kazma's median block budget | 29.2 % (of 901) | does not apply | 18.8 % (of 1400) |
| BM25 at Kazma's median block budget | 44.4 % (of 901) | does not apply | 28.6 % (of 1400) |

The answer's text in the memories Kazma's recall showed, read whole: 38.6 % (of 1400); against its block above, the difference is what the block cut.
Said plainly: from its block Kazma scores 39.4 %, below BM25's 10 best (50.6 %); BM25 at Kazma's median block budget (49.4 %); and bge-m3's 10 nearest (48.5 %).

**BEAM 100K, before the fixes (A1)**: reader gemini-2.5-flash-lite (reasoning: default), judge google/gemini-2.5-flash-lite, second judge google/gemini-3.1-flash-lite.

| Question | Kazma's recall | bge-m3's 10 nearest | BM25's 10 best | bge-m3 at Kazma's median block budget | BM25 at Kazma's median block budget | Kazma's own chat turn (its fixed sample) |
|---|---|---|---|---|---|---|
| abstention (40) | 85.0 % (of 40) / 80.0 % (of 40) | 72.5 % (of 40) / 77.5 % (of 40) | 70.0 % (of 40) / 75.0 % (of 40) | 90.0 % (of 40) / 90.0 % (of 40) | 90.0 % (of 40) / 92.5 % (of 40) | 63.3 % (of 15) / 40.0 % (of 15) |
| contradiction resolution (40) | 14.4 % (of 40) / 0.6 % (of 40) | 5.6 % (of 40) / 0.0 % (of 40) | 6.2 % (of 40) / 0.0 % (of 40) | 5.0 % (of 40) / 0.0 % (of 40) | 5.6 % (of 40) / 0.0 % (of 40) | 19.2 % (of 15) / 20.8 % (of 15) |
| event ordering (40) | 25.1 % (of 40) / 24.5 % (of 40) | 25.5 % (of 40) / 22.6 % (of 40) | 29.3 % (of 40) / 30.9 % (of 40) | 21.3 % (of 40) / 12.5 % (of 40) | 20.3 % (of 40) / 12.7 % (of 40) | 34.1 % (of 15) / 32.1 % (of 15) |
| information extraction (40) | 39.8 % (of 40) / 45.6 % (of 40) | 47.8 % (of 40) / 52.5 % (of 40) | 45.9 % (of 40) / 48.2 % (of 40) | 39.4 % (of 40) / 46.7 % (of 40) | 30.6 % (of 40) / 34.4 % (of 40) | 67.1 % (of 15) / 72.5 % (of 15) |
| instruction following (40) | 22.5 % (of 40) / 24.4 % (of 40) | 28.7 % (of 40) / 28.1 % (of 40) | 30.6 % (of 40) / 25.6 % (of 40) | 21.2 % (of 40) / 20.6 % (of 40) | 17.5 % (of 40) / 16.2 % (of 40) | 55.0 % (of 15) / 60.0 % (of 15) |
| knowledge update (40) | 42.5 % (of 40) / 40.0 % (of 40) | 30.6 % (of 40) / 27.5 % (of 40) | 40.6 % (of 40) / 38.8 % (of 40) | 32.5 % (of 40) / 30.0 % (of 40) | 29.4 % (of 40) / 26.2 % (of 40) | 53.3 % (of 15) / 66.7 % (of 15) |
| multi session reasoning (40) | 22.3 % (of 40) / 22.5 % (of 40) | 30.8 % (of 40) / 33.1 % (of 40) | 30.6 % (of 40) / 34.9 % (of 40) | 12.3 % (of 40) / 13.4 % (of 40) | 12.2 % (of 40) / 15.1 % (of 40) | 42.6 % (of 15) / 46.8 % (of 15) |
| preference following (40) | 43.1 % (of 40) / 48.1 % (of 40) | 55.0 % (of 40) / 61.9 % (of 40) | 46.0 % (of 40) / 51.5 % (of 40) | 35.0 % (of 40) / 35.6 % (of 40) | 30.0 % (of 40) / 30.0 % (of 40) | 80.0 % (of 15) / 86.7 % (of 15) |
| summarization (40) | 8.6 % (of 40) / 10.2 % (of 40) | 16.2 % (of 40) / 17.2 % (of 40) | 15.0 % (of 40) / 15.0 % (of 40) | 4.4 % (of 40) / 4.5 % (of 40) | 3.8 % (of 40) / 3.2 % (of 40) | 24.1 % (of 14) / 27.9 % (of 15) |
| temporal reasoning (40) | 10.0 % (of 40) / 10.6 % (of 40) | 17.5 % (of 40) / 16.2 % (of 40) | 7.5 % (of 40) / 8.1 % (of 40) | 11.2 % (of 40) / 12.5 % (of 40) | 6.2 % (of 40) / 5.6 % (of 40) | 30.0 % (of 15) / 33.3 % (of 15) |
| **All (400)** | **31.3 % (of 400) / 30.6 % (of 400)** | **33.0 % (of 400) / 33.7 % (of 400)** | **32.2 % (of 400) / 32.8 % (of 400)** | **27.2 % (of 400) / 26.6 % (of 400)** | **24.6 % (of 400) / 23.6 % (of 400)** | **47.0 % (of 149) / 48.7 % (of 150)** |

Kazma's block over these questions: 1,474 tokens median, 1,497 at the 95th percentile. The columns at Kazma's block budget read each plain method's nearest memories whole while they fit that many tokens, so they can send fewer tokens than Kazma's block.
Tokens sent a question: Kazma's recall 1,500; bge-m3's 10 nearest 11,113; BM25's 10 best 10,624; bge-m3 at Kazma's median block budget 1,183; BM25 at Kazma's median block budget 1,170.
Kazma's own turn: 150 questions of the fixed sample, 2.31 model calls and 1.29 tool requests a question, 5.08 s median.
The two judges agree on 75.3 % of the 2,149 answers both judged.
Spend: $4.21 at list price over 13,660 model calls (its hard stop $9.00).

The free proxies, counted on every question with no model:

| Shown by | evidence shown | every answering conversation shown | the answer's text read |
|---|---|---|---|
| Kazma's recall | 70.9 % (of 354) | 73.5 % (of 354) | 37.1 % (of 35) |
| bge-m3's 10 nearest | 80.2 % (of 354) | 91.0 % (of 354) | 34.3 % (of 35) |
| BM25's 10 best | 72.6 % (of 354) | 89.3 % (of 354) | 40.0 % (of 35) |
| bge-m3 at Kazma's median block budget | 46.1 % (of 354) | 48.6 % (of 354) | 20.0 % (of 35) |
| BM25 at Kazma's median block budget | 37.3 % (of 354) | 41.2 % (of 354) | 14.3 % (of 35) |

The answer's text in the memories Kazma's recall showed, read whole: 31.4 % (of 35); against its block above, the difference is what the block cut.
Said plainly: from its block Kazma scores 31.3 %, below bge-m3's 10 nearest (33.0 %, 11,113 tokens a question against Kazma's 1,500); and BM25's 10 best (32.2 %, 10,624 tokens a question against Kazma's 1,500).

**LongMemEval-S, dev 200, after the fixes (D1)**: reader google/gemini-2.5-flash-lite (reasoning: default), judge google/gemini-2.5-flash-lite, second judge google/gemini-3.1-flash-lite.

| Question | Kazma's recall | The same conversations read whole | Kazma's own chat turn (its fixed sample) | Kazma's recall on the conversations alone |
|---|---|---|---|---|
| knowledge-update (31) | 87.1 % (of 31) | 87.1 % (of 31) | 74.2 % (of 31) | 77.4 % (of 31) |
| multi-session (53) | 50.9 % (of 53) | 41.5 % (of 53) | 47.2 % (of 53) | 32.1 % (of 53) |
| single-session-assistant (23) | 82.6 % (of 23) | 87.0 % (of 23) | 91.3 % (of 23) | 82.6 % (of 23) |
| single-session-preference (12) | 41.7 % (of 12) | 33.3 % (of 12) | 58.3 % (of 12) | 33.3 % (of 12) |
| single-session-user (28) | 96.4 % (of 28) | 92.9 % (of 28) | 96.4 % (of 28) | 96.4 % (of 28) |
| temporal-reasoning (53) | 43.4 % (of 53) | 58.5 % (of 53) | 54.7 % (of 53) | 39.6 % (of 53) |
| **All (200)** | **64.0 % (of 200)** | **65.0 % (of 200)** | **66.0 % (of 200)** | **56.0 % (of 200)** |

Kazma's block over these questions: 1,462 tokens median, 1,497 at the 95th percentile. The columns at Kazma's block budget read each plain method's nearest memories whole while they fit that many tokens, so they can send fewer tokens than Kazma's block.
Tokens sent a question: Kazma's recall 1,451; The same conversations read whole 2,408; Kazma's own chat turn (its fixed sample) 29,209; Kazma's recall on the conversations alone 1,336.
Kazma's own turn: 200 questions of the fixed sample, 2.32 model calls and 1.26 tool requests a question, 4.34 s median.
The two judges agree on 94.1 % of the 800 answers both judged.
Spend: $0.77 at list price over 2,664 model calls (its hard stop $1.50).
Said plainly: from its block Kazma scores 64.0 %, below the same conversations read whole (65.0 %, 2,408 tokens a question against Kazma's 1,451). The baselines were not asked again in this run; A1's, on the same stores, reader and judges, still lead it: the oracle (79.5 %, 6,596 tokens a question against Kazma's 1,451); and bge-m3's 10 nearest (69.5 %, 4,798 tokens a question against Kazma's 1,451).

**LongMemEval-S, the report split's one look, after the fixes (D1)**: reader google/gemini-2.5-flash-lite (reasoning: default), judge google/gemini-2.5-flash-lite, second judge google/gemini-3.1-flash-lite.

| Question | Kazma's recall | The same conversations read whole | Only the answering conversations (oracle) | bge-m3's 10 nearest | BM25's 10 best | bge-m3 at Kazma's median block budget | BM25 at Kazma's median block budget | Kazma's recall on the conversations alone |
|---|---|---|---|---|---|---|---|---|
| knowledge-update (47) | 74.5 % (of 47) | 72.3 % (of 47) | 83.0 % (of 47) | 80.8 % (of 47) | 74.5 % (of 47) | 61.7 % (of 47) | 70.2 % (of 47) | 72.3 % (of 47) |
| multi-session (80) | 57.5 % (of 80) | 56.2 % (of 80) | 60.0 % (of 80) | 51.2 % (of 80) | 45.0 % (of 80) | 37.5 % (of 80) | 31.2 % (of 80) | 46.2 % (of 80) |
| single-session-assistant (33) | 87.9 % (of 33) | 97.0 % (of 33) | 100.0 % (of 33) | 97.0 % (of 33) | 100.0 % (of 33) | 97.0 % (of 33) | 100.0 % (of 33) | 81.8 % (of 33) |
| single-session-preference (18) | 55.6 % (of 18) | 66.7 % (of 18) | 72.2 % (of 18) | 55.6 % (of 18) | 44.4 % (of 18) | 44.4 % (of 18) | 27.8 % (of 18) | 55.6 % (of 18) |
| single-session-user (42) | 88.1 % (of 42) | 92.9 % (of 42) | 95.2 % (of 42) | 92.9 % (of 42) | 90.5 % (of 42) | 85.7 % (of 42) | 88.1 % (of 42) | 83.3 % (of 42) |
| temporal-reasoning (80) | 55.0 % (of 80) | 60.0 % (of 80) | 58.8 % (of 80) | 57.5 % (of 80) | 53.8 % (of 80) | 42.5 % (of 80) | 42.5 % (of 80) | 46.2 % (of 80) |
| **All (300)** | **67.0 % (of 300)** | **70.0 % (of 300)** | **73.3 % (of 300)** | **68.7 % (of 300)** | **64.3 % (of 300)** | **56.3 % (of 300)** | **55.7 % (of 300)** | **60.0 % (of 300)** |

Kazma's block over these questions: 1,466 tokens median, 1,498 at the 95th percentile. The columns at Kazma's block budget read each plain method's nearest memories whole while they fit that many tokens, so they can send fewer tokens than Kazma's block.
Tokens sent a question: Kazma's recall 1,445; The same conversations read whole 2,421; Only the answering conversations (oracle) 6,326; bge-m3's 10 nearest 4,947; BM25's 10 best 5,217; bge-m3 at Kazma's median block budget 1,134; BM25 at Kazma's median block budget 1,147; Kazma's recall on the conversations alone 1,332.
The two judges agree on 94.7 % of the 2,400 answers both judged.
Spend: $0.95 at list price over 7,200 model calls (its hard stop $2.00).
Said plainly: from its block Kazma scores 67.0 %, below the oracle (73.3 %, 6,326 tokens a question against Kazma's 1,445); the same conversations read whole (70.0 %, 2,421 tokens a question against Kazma's 1,445); and bge-m3's 10 nearest (68.7 %, 4,947 tokens a question against Kazma's 1,445).

**LoCoMo (original answers), after the fixes (D1)**: reader gemini-2.5-flash-lite (reasoning: default), judge google/gemini-2.5-flash-lite, second judge google/gemini-3.1-flash-lite.

| Question | Kazma's recall | Kazma's own chat turn (its fixed sample) |
|---|---|---|
| 1 (282) | 20.2 % (of 282) / 15.2 % (of 282) | 28.6 % (of 28) / 25.0 % (of 28) |
| 2 (321) | 43.6 % (of 321) / 40.5 % (of 321) | 71.0 % (of 31) / 61.3 % (of 31) |
| 3 (96) | 21.1 % (of 95) / 16.8 % (of 95) | 33.3 % (of 9) / 22.2 % (of 9) |
| 4 (841) | 47.0 % (of 841) / 41.4 % (of 841) | 48.8 % (of 82) / 50.0 % (of 82) |
| **All (1540)** | **39.8 % (of 1539) / 34.9 % (of 1539)** | **48.7 % (of 150) / 46.0 % (of 150)** |

Kazma's block over these questions: 748 tokens median, 904 at the 95th percentile. The columns at Kazma's block budget read each plain method's nearest memories whole while they fit that many tokens, so they can send fewer tokens than Kazma's block.
Tokens sent a question: Kazma's recall 1,288.
Kazma's own turn: 150 questions of the fixed sample, 2.12 model calls and 1.12 tool requests a question, 3.98 s median.
The two judges agree on 93.7 % of the 1,689 answers both judged.
Spend: $0.72 at list price over 5,452 model calls (its hard stop $1.50).

The free proxies, counted on every question with no model:

| Shown by | evidence shown | every answering conversation shown | the answer's text read |
|---|---|---|---|
| Kazma's recall | 43.4 % (of 1536) | 65.5 % (of 1536) | 21.2 % (of 1517) |

The answer's text in the memories Kazma's recall showed, read whole: 16.9 % (of 1517); against its block above, the difference is what the block cut.
Said plainly: from its block Kazma scores 39.8 %. The baselines were not asked again in this run; A1's, on the same stores, reader and judges, still lead it: the oracle (56.9 %, 1,613 tokens a question against Kazma's 1,288); and BM25 at Kazma's median block budget (40.2 %, 1,318 tokens a question against Kazma's 1,288).

**MemoryAgentBench, after the fixes (D1)**: reader gemini-2.5-flash-lite (reasoning: default), judge none (the benchmark scores by its own match).

| Question | Kazma's recall | Kazma's own chat turn (its fixed sample) |
|---|---|---|
| eventqa 65536 (500) | 70.6 % (of 500) | 66.7 % (of 54) |
| factconsolidation mh 262k (100) | 2.0 % (of 100) | 0.0 % (of 11) |
| factconsolidation mh 32k (100) | 4.0 % (of 100) | 9.1 % (of 11) |
| factconsolidation mh 64k (100) | 6.0 % (of 100) | 18.2 % (of 11) |
| factconsolidation mh 6k (100) | 5.0 % (of 100) | 18.2 % (of 11) |
| factconsolidation sh 262k (100) | 33.0 % (of 100) | 18.2 % (of 11) |
| factconsolidation sh 32k (100) | 24.0 % (of 100) | 9.1 % (of 11) |
| factconsolidation sh 64k (100) | 44.0 % (of 100) | 50.0 % (of 10) |
| factconsolidation sh 6k (100) | 40.0 % (of 100) | 50.0 % (of 10) |
| ruler qa1 197K (100) | 38.0 % (of 100) | 70.0 % (of 10) |
| **All (1400)** | **39.2 % (of 1400)** | **40.7 % (of 150)** |

Kazma's block over these questions: 1,207 tokens median, 1,495 at the 95th percentile. The columns at Kazma's block budget read each plain method's nearest memories whole while they fit that many tokens, so they can send fewer tokens than Kazma's block.
Kazma's own turn: 150 questions of the fixed sample, 2.1 model calls and 1.02 tool requests a question, 3.94 s median.
Spend: $0.61 at list price over 1,715 model calls (its hard stop $2.00).

The free proxies, counted on every question with no model:

| Shown by | evidence shown | every answering conversation shown | the answer's text read |
|---|---|---|---|
| Kazma's recall | 60.0 % (of 901) | does not apply | 23.1 % (of 1400) |

The answer's text in the memories Kazma's recall showed, read whole: 38.6 % (of 1400); against its block above, the difference is what the block cut.
Said plainly: from its block Kazma scores 39.2 %. The baselines were not asked again in this run; A1's, on the same stores, reader and judges, still lead it: BM25's 10 best (50.6 %); BM25 at Kazma's median block budget (49.4 %); and bge-m3's 10 nearest (48.5 %).

**BEAM 100K, after the fixes (D1)**: reader gemini-2.5-flash-lite (reasoning: default), judge google/gemini-2.5-flash-lite, second judge google/gemini-3.1-flash-lite.

| Question | Kazma's recall | Kazma's own chat turn (its fixed sample) |
|---|---|---|
| abstention (40) | 85.0 % (of 40) / 80.0 % (of 40) | 40.0 % (of 15) / 40.0 % (of 15) |
| contradiction resolution (40) | 14.4 % (of 40) / 0.6 % (of 40) | 18.3 % (of 15) / 18.3 % (of 15) |
| event ordering (40) | 25.1 % (of 40) / 25.5 % (of 40) | 34.4 % (of 15) / 32.1 % (of 15) |
| information extraction (40) | 39.8 % (of 40) / 45.6 % (of 40) | 80.0 % (of 15) / 82.2 % (of 15) |
| instruction following (40) | 22.5 % (of 40) / 24.4 % (of 40) | 73.3 % (of 15) / 71.7 % (of 15) |
| knowledge update (40) | 42.5 % (of 40) / 40.0 % (of 40) | 70.0 % (of 15) / 73.3 % (of 15) |
| multi session reasoning (40) | 22.3 % (of 40) / 22.0 % (of 40) | 38.2 % (of 15) / 44.1 % (of 15) |
| preference following (40) | 43.1 % (of 40) / 48.1 % (of 40) | 75.0 % (of 15) / 76.7 % (of 15) |
| summarization (40) | 8.6 % (of 40) / 10.0 % (of 40) | 20.2 % (of 15) / 26.3 % (of 15) |
| temporal reasoning (40) | 10.0 % (of 40) / 10.6 % (of 40) | 20.0 % (of 15) / 30.0 % (of 15) |
| **All (400)** | **31.3 % (of 400) / 30.7 % (of 400)** | **46.9 % (of 150) / 49.5 % (of 150)** |

Kazma's block over these questions: 1,474 tokens median, 1,497 at the 95th percentile. The columns at Kazma's block budget read each plain method's nearest memories whole while they fit that many tokens, so they can send fewer tokens than Kazma's block.
Tokens sent a question: Kazma's recall 1,500.
Kazma's own turn: 150 questions of the fixed sample, 2.28 model calls and 1.25 tool requests a question, 4.93 s median.
The two judges agree on 71.1 % of the 550 answers both judged.
Spend: $1.26 at list price over 3,646 model calls (its hard stop $2.50).

The free proxies, counted on every question with no model:

| Shown by | evidence shown | every answering conversation shown | the answer's text read |
|---|---|---|---|
| Kazma's recall | 70.9 % (of 354) | 73.5 % (of 354) | 37.1 % (of 35) |

The answer's text in the memories Kazma's recall showed, read whole: 31.4 % (of 35); against its block above, the difference is what the block cut.
Said plainly: from its block Kazma scores 31.3 %. The baselines were not asked again in this run; A1's, on the same stores, reader and judges, still lead it: bge-m3's 10 nearest (33.0 %, 11,113 tokens a question against Kazma's 1,500); and BM25's 10 best (32.2 %, 10,624 tokens a question against Kazma's 1,500).

**GroupMemBench (Healthcare), written fresh on Gemini after the fixes (D2)**: reader gemini-2.5-flash-lite (reasoning: default), judge google/gemini-2.5-flash-lite, second judge google/gemini-3.1-flash-lite.

| Question | Kazma's recall | bge-m3's 10 nearest | BM25's 10 best | bge-m3 at Kazma's median block budget | bge-m3 at Kazma's 95th-percentile block budget | BM25 at Kazma's median block budget | BM25 at Kazma's 95th-percentile block budget |
|---|---|---|---|---|---|---|---|
| abstention (19) | 84.2 % (of 19) / 84.2 % (of 19) | 84.2 % (of 19) / 79.0 % (of 19) | 73.7 % (of 19) / 79.0 % (of 19) | 73.7 % (of 19) / 84.2 % (of 19) | 84.2 % (of 19) / 89.5 % (of 19) | 89.5 % (of 19) / 89.5 % (of 19) | 79.0 % (of 19) / 79.0 % (of 19) |
| knowledge update (17) | 17.6 % (of 17) / 23.5 % (of 17) | 11.8 % (of 17) / 17.6 % (of 17) | 0.0 % (of 17) / 11.8 % (of 17) | 5.9 % (of 17) / 17.6 % (of 17) | 11.8 % (of 17) / 23.5 % (of 17) | 5.9 % (of 17) / 5.9 % (of 17) | 0.0 % (of 17) / 5.9 % (of 17) |
| multi hop (48) | 45.8 % (of 48) / 45.8 % (of 48) | 41.7 % (of 48) / 35.4 % (of 48) | 37.5 % (of 48) / 37.5 % (of 48) | 37.5 % (of 48) / 33.3 % (of 48) | 39.6 % (of 48) / 45.8 % (of 48) | 25.0 % (of 48) / 22.9 % (of 48) | 43.8 % (of 48) / 31.2 % (of 48) |
| temporal (37) | 48.6 % (of 37) / 40.5 % (of 37) | 35.1 % (of 37) / 29.7 % (of 37) | 56.8 % (of 37) / 56.8 % (of 37) | 35.1 % (of 37) / 27.0 % (of 37) | 32.4 % (of 37) / 21.6 % (of 37) | 48.6 % (of 37) / 37.8 % (of 37) | 51.3 % (of 37) / 54.0 % (of 37) |
| term ambiguity (7) | 42.9 % (of 7) / 14.3 % (of 7) | 42.9 % (of 7) / 14.3 % (of 7) | 57.1 % (of 7) / 14.3 % (of 7) | 42.9 % (of 7) / 14.3 % (of 7) | 28.6 % (of 7) / 14.3 % (of 7) | 42.9 % (of 7) / 14.3 % (of 7) | 42.9 % (of 7) / 14.3 % (of 7) |
| user implicit (2) | 100.0 % (of 2) / 100.0 % (of 2) | 100.0 % (of 2) / 100.0 % (of 2) | 100.0 % (of 2) / 100.0 % (of 2) | 100.0 % (of 2) / 100.0 % (of 2) | 100.0 % (of 2) / 100.0 % (of 2) | 100.0 % (of 2) / 100.0 % (of 2) | 100.0 % (of 2) / 100.0 % (of 2) |
| **All (130)** | **49.2 % (of 130) / 46.2 % (of 130)** | **43.1 % (of 130) / 37.7 % (of 130)** | **45.4 % (of 130) / 45.4 % (of 130)** | **39.2 % (of 130) / 36.9 % (of 130)** | **40.8 % (of 130) / 41.5 % (of 130)** | **40.8 % (of 130) / 35.4 % (of 130)** | **46.2 % (of 130) / 41.5 % (of 130)** |

Kazma's block over these questions: 738 tokens median, 1,321 at the 95th percentile. The columns at Kazma's block budget read each plain method's nearest memories whole while they fit that many tokens, so they can send fewer tokens than Kazma's block.
Tokens sent a question: Kazma's recall 932; bge-m3's 10 nearest 1,227; BM25's 10 best 1,272; bge-m3 at Kazma's median block budget 940; bge-m3 at Kazma's 95th-percentile block budget 1,643; BM25 at Kazma's median block budget 942; BM25 at Kazma's 95th-percentile block budget 1,627.
The two judges agree on 86.8 % of the 910 answers both judged.
Spend: $0.37 at list price over 2,730 model calls (its hard stop $19.90).

The free proxies, counted on every question with no model:

| Shown by | evidence shown | every answering conversation shown | the answer's text read |
|---|---|---|---|
| Kazma's recall | does not apply | does not apply | 28.6 % (of 28) |
| bge-m3's 10 nearest | does not apply | does not apply | 35.7 % (of 28) |
| BM25's 10 best | does not apply | does not apply | 35.7 % (of 28) |
| bge-m3 at Kazma's median block budget | does not apply | does not apply | 35.7 % (of 28) |
| bge-m3 at Kazma's 95th-percentile block budget | does not apply | does not apply | 39.3 % (of 28) |
| BM25 at Kazma's median block budget | does not apply | does not apply | 28.6 % (of 28) |
| BM25 at Kazma's 95th-percentile block budget | does not apply | does not apply | 35.7 % (of 28) |

The answer's text in the memories Kazma's recall showed, read whole: 28.6 % (of 28); against its block above, the difference is what the block cut.
Said plainly: from its block Kazma scores 49.2 %, and no baseline asked in this run scores above it.

**BEAM 1M, written fresh on Gemini after the fixes (D2)**: reader gemini-2.5-flash-lite (reasoning: default), judge google/gemini-2.5-flash-lite, second judge google/gemini-3.1-flash-lite.

| Question | Kazma's recall | bge-m3's 10 nearest | BM25's 10 best | bge-m3 at Kazma's median block budget | bge-m3 at Kazma's 95th-percentile block budget | BM25 at Kazma's median block budget | BM25 at Kazma's 95th-percentile block budget |
|---|---|---|---|---|---|---|---|
| abstention (70) | 74.3 % (of 70) / 70.7 % (of 70) | 72.1 % (of 70) / 68.6 % (of 70) | 67.1 % (of 70) / 55.0 % (of 70) | 77.9 % (of 70) / 76.4 % (of 70) | 77.9 % (of 70) / 76.4 % (of 70) | 77.9 % (of 70) / 71.4 % (of 70) | 77.9 % (of 70) / 71.4 % (of 70) |
| contradiction resolution (70) | 17.1 % (of 70) / 2.1 % (of 70) | 9.3 % (of 70) / 0.7 % (of 70) | 7.9 % (of 70) / 0.0 % (of 70) | 7.3 % (of 70) / 0.5 % (of 70) | 7.3 % (of 70) / 0.5 % (of 70) | 7.1 % (of 70) / 1.2 % (of 70) | 7.1 % (of 70) / 1.2 % (of 70) |
| event ordering (70) | 14.3 % (of 69) / 15.3 % (of 70) | 17.4 % (of 70) / 23.8 % (of 70) | 15.6 % (of 70) / 20.9 % (of 70) | 9.8 % (of 70) / 8.6 % (of 70) | 9.8 % (of 70) / 8.5 % (of 70) | 9.7 % (of 70) / 6.6 % (of 70) | 9.7 % (of 70) / 6.3 % (of 70) |
| information extraction (70) | 29.3 % (of 70) / 32.9 % (of 70) | 44.6 % (of 70) / 49.5 % (of 70) | 37.1 % (of 70) / 40.1 % (of 70) | 24.4 % (of 70) / 24.0 % (of 70) | 24.4 % (of 70) / 24.0 % (of 70) | 23.6 % (of 70) / 23.1 % (of 69) | 23.6 % (of 70) / 22.8 % (of 69) |
| instruction following (70) | 24.8 % (of 70) / 24.3 % (of 70) | 28.2 % (of 70) / 31.2 % (of 70) | 19.8 % (of 70) / 24.9 % (of 70) | 18.0 % (of 70) / 24.2 % (of 70) | 18.0 % (of 70) / 24.2 % (of 70) | 9.6 % (of 70) / 9.5 % (of 70) | 9.6 % (of 70) / 9.5 % (of 70) |
| knowledge update (70) | 41.8 % (of 70) / 40.4 % (of 70) | 35.4 % (of 70) / 33.2 % (of 70) | 38.6 % (of 70) / 36.8 % (of 70) | 22.9 % (of 70) / 22.1 % (of 70) | 22.9 % (of 70) / 22.1 % (of 70) | 34.3 % (of 70) / 31.4 % (of 70) | 34.3 % (of 70) / 32.1 % (of 70) |
| multi session reasoning (70) | 12.1 % (of 70) / 16.7 % (of 70) | 20.8 % (of 70) / 27.5 % (of 70) | 17.9 % (of 70) / 26.3 % (of 70) | 5.8 % (of 70) / 6.0 % (of 70) | 5.8 % (of 70) / 6.1 % (of 70) | 8.9 % (of 70) / 11.4 % (of 70) | 8.9 % (of 70) / 10.9 % (of 70) |
| preference following (70) | 36.6 % (of 70) / 41.7 % (of 69) | 50.6 % (of 70) / 55.7 % (of 69) | 47.8 % (of 69) / 52.7 % (of 68) | 37.7 % (of 69) / 36.5 % (of 70) | 37.7 % (of 69) / 36.4 % (of 70) | 32.6 % (of 69) / 27.9 % (of 70) | 32.6 % (of 69) / 27.9 % (of 70) |
| summarization (70) | 9.5 % (of 69) / 10.4 % (of 70) | 20.4 % (of 70) / 25.7 % (of 70) | 16.9 % (of 70) / 18.8 % (of 70) | 7.0 % (of 70) / 7.4 % (of 70) | 7.0 % (of 70) / 7.3 % (of 70) | 5.5 % (of 70) / 5.9 % (of 70) | 5.5 % (of 70) / 5.9 % (of 70) |
| temporal reasoning (70) | 8.9 % (of 70) / 6.4 % (of 70) | 8.3 % (of 70) / 8.7 % (of 70) | 11.2 % (of 70) / 10.5 % (of 70) | 5.7 % (of 70) / 5.0 % (of 70) | 5.7 % (of 70) / 5.0 % (of 70) | 6.4 % (of 70) / 6.1 % (of 70) | 6.4 % (of 70) / 6.1 % (of 70) |
| **All (700)** | **26.9 % (of 698) / 26.1 % (of 699)** | **30.7 % (of 700) / 32.4 % (of 699)** | **28.0 % (of 699) / 28.5 % (of 698)** | **21.6 % (of 699) / 21.1 % (of 700)** | **21.6 % (of 699) / 21.1 % (of 700)** | **21.6 % (of 699) / 19.5 % (of 699)** | **21.6 % (of 699) / 19.4 % (of 699)** |

Kazma's block over these questions: 1,478 tokens median, 1,498 at the 95th percentile. The columns at Kazma's block budget read each plain method's nearest memories whole while they fit that many tokens, so they can send fewer tokens than Kazma's block.
Tokens sent a question: Kazma's recall 1,536; bge-m3's 10 nearest 10,604; BM25's 10 best 10,314; bge-m3 at Kazma's median block budget 1,202; bge-m3 at Kazma's 95th-percentile block budget 1,204; BM25 at Kazma's median block budget 1,139; BM25 at Kazma's 95th-percentile block budget 1,145.
The two judges agree on 76.0 % of the 4,887 answers both judged.
Spend: $9.92 at list price over 38,724 model calls (its hard stop $33.70).

The free proxies, counted on every question with no model:

| Shown by | evidence shown | every answering conversation shown | the answer's text read |
|---|---|---|---|
| Kazma's recall | 59.8 % (of 610) | 59.2 % (of 610) | 41.3 % (of 63) |
| bge-m3's 10 nearest | 71.5 % (of 610) | 69.7 % (of 610) | 46.0 % (of 63) |
| BM25's 10 best | 62.0 % (of 610) | 70.3 % (of 610) | 42.9 % (of 63) |
| bge-m3 at Kazma's median block budget | 33.4 % (of 610) | 36.1 % (of 610) | 19.1 % (of 63) |
| bge-m3 at Kazma's 95th-percentile block budget | 33.4 % (of 610) | 36.1 % (of 610) | 19.1 % (of 63) |
| BM25 at Kazma's median block budget | 30.2 % (of 610) | 32.8 % (of 610) | 20.6 % (of 63) |
| BM25 at Kazma's 95th-percentile block budget | 30.3 % (of 610) | 32.8 % (of 610) | 20.6 % (of 63) |

The answer's text in the memories Kazma's recall showed, read whole: 39.7 % (of 63); against its block above, the difference is what the block cut.
Said plainly: from its block Kazma scores 26.9 %, below bge-m3's 10 nearest (30.7 %, 10,604 tokens a question against Kazma's 1,536); and BM25's 10 best (28.0 %, 10,314 tokens a question against Kazma's 1,536).

## Knowledge Library: does search find the right page? {#knowledge}

Dataset version 1: English, Arabic and mixed pages published into a private library the product's way, then searched the way the agent searches (**tool**) and the way a chat turn is given library text (**turn**), with meaning search and with keywords alone.

| Question | Tool: hit rate | Tool: MRR | Turn: hit rate | Turn: precision |
|---|---|---|---|---|
| The exact words of the page | 100.0 % | 1.00 | 100.0 % | 68.1 % |
| Asked in other words | 91.7 % | 0.88 | 91.7 % | 76.4 % |
| Arabic | 100.0 % | 1.00 | 100.0 % | 87.5 % |
| Arabic, in other words | 85.7 % | 0.86 | 85.7 % | 59.5 % |
| Arabic and English mixed | 100.0 % | 1.00 | 100.0 % | 79.6 % |
| Asked in one language, written in the other | 83.3 % | 0.83 | 83.3 % | 52.8 % |
| An answer spread over several pages | 100.0 % | 1.00 | 100.0 % | 75.0 % |

| All questions | Hit rate | MRR | Precision | Nothing shown when nothing answers |
|---|---|---|---|---|
| Tool, meaning search | 85.0 % | 0.94 | 71.1 % | 50.0 % |
| Turn, meaning search | 85.0 % | 0.94 | 72.1 % | 50.0 % |
| Tool, keywords only | 54.4 % | 0.53 | 46.6 % | 78.6 % |
| Turn, keywords only | 54.4 % | 0.53 | 46.6 % | 78.6 % |
| Tool, held out | 68.8 % | 0.92 | 79.2 % | 25.0 % |
| Turn, held out | 68.8 % | 0.92 | 79.2 % | 25.0 % |

Reproduce: `python scripts/knowledge_bench.py run` (`--real` for the real model, `--chroma` for the real vector store), and `python -m pytest tests/test_knowledge_benchmark.py`.

## Reading documents, in Arabic and English {#documents}

Corpus version 2026-10-15.5: documents Kazma builds itself (Word, PDF, HTML; scanned pages for OCR) from a known text, read back by the real parser, measured word by word. The numbers are the **floors** every change must reach (the measurement, less a small margin for OCR); a case is **qualified** when it meets the release targets. Measured on: 2026-10-15, Windows 11, Python 3.12.9, PyMuPDF 1.28.2, python-bidi 0.6.10, LibreOffice 26.2.6.3 (Arabic PDF route).

### Text documents {#documents-text}

| Document | Qualified | Words found | Numbers exact | Punctuation | Table cells | Character errors | Word errors |
|---|---|---|---|---|---|---|---|
| `ar-docx` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – |
| `ar-html` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – |
| `ar-pdf` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – |
| `ar-pdf-long` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – | – |
| `bilingual-docx` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – |
| `bilingual-html` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – |
| `bilingual-pdf` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – |
| `en-docx` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – |
| `en-docx-widetable` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – |
| `en-html` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – |
| `en-pdf` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – |
| `en-pdf-columns` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – | – |
| `en-pdf-long` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – | – |
| `en-pdf-widetable` | yes | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | ≥ 100.0 % | – | – |

### Scanned pages, Kazma's neural OCR (the default) {#documents-ocr-neural}

| Document | Qualified | Words found | Numbers exact | Punctuation | Table cells | Character errors | Word errors |
|---|---|---|---|---|---|---|---|
| `ar-ocr` | yes | ≥ 98.0 % | ≥ 98.0 % | ≥ 98.0 % | – | ≤ 2.0 % | ≤ 2.0 % |
| `ar-ocr-table` | yes | ≥ 98.0 % | ≥ 98.0 % | ≥ 98.0 % | ≥ 100.0 % | ≤ 2.0 % | ≤ 2.0 % |
| `en-ocr` | yes | ≥ 98.0 % | ≥ 98.0 % | ≥ 98.0 % | – | ≤ 2.0 % | ≤ 2.0 % |
| `en-ocr-degraded` | yes | ≥ 98.0 % | ≥ 98.0 % | ≥ 98.0 % | – | ≤ 2.0 % | ≤ 2.0 % |
| `en-ocr-table` | yes | ≥ 98.0 % | ≥ 98.0 % | ≥ 98.0 % | ≥ 100.0 % | ≤ 2.0 % | ≤ 2.0 % |

### Scanned pages, Tesseract alone {#documents-ocr-tesseract}

| Document | Qualified | Words found | Numbers exact | Punctuation | Table cells | Character errors | Word errors |
|---|---|---|---|---|---|---|---|
| `ar-ocr` | no | ≥ 63.8 % | ≥ 31.3 % | ≥ 73.0 % | – | ≤ 26.2 % | ≤ 31.2 % |
| `ar-ocr-table` | no | ≥ 63.8 % | ≥ 12.3 % | ≥ 73.0 % | ≥ 55.6 % | ≤ 26.7 % | ≤ 37.1 % |
| `en-ocr` | yes | ≥ 98.0 % | ≥ 98.0 % | ≥ 98.0 % | – | ≤ 2.0 % | ≤ 2.0 % |
| `en-ocr-degraded` | no | ≥ 98.0 % | ≥ 73.0 % | ≥ 78.0 % | – | ≤ 2.0 % | ≤ 2.0 % |
| `en-ocr-table` | yes | ≥ 98.0 % | ≥ 98.0 % | ≥ 98.0 % | ≥ 100.0 % | ≤ 2.0 % | ≤ 2.0 % |

- `ar-ocr` is not qualified: Below release: Tesseract 'ara' does not read Arabic-Indic digits in any font or model measured (fast, script/Arabic, tessdata_best ara and script/Arabic) -- the installed fast model's character set holds one of the ten (U+0660) and neither Arabic separator -- and its layout analysis skips a heading and a paragraph (both are read when cropped). Token recall 0.66, CER 0.24, WER 0.29 against the whole page (corpus version 4). Punctuation 0.75 (version 5): a '/' read after 'الفصل' where it misreads the number.

- `ar-ocr-table` is not qualified: Below release: the table is found and read cell by cell (its labels come back), but the Arabic-Indic digits in its cells are not read (the same limit as ar-ocr), and the page around it loses the same heading and paragraph. Punctuation 0.75: the same '/' as ar-ocr.

- `en-ocr-degraded` is not qualified: Below release: on the degraded scan Tesseract reads 3.75 as 3:75 -- a speck of the scan's salt noise sits above the decimal point. The neural engine removes specks from each line before reading it; Tesseract reads the page whole, and a page-wide speck filter would take one pen for every line (on the Arabic page the footer's dots, area 9 with its own pen 3, sit just above the body pen's speck size, 8: a smaller type would lose its dots). Every word is right (CER/WER count words, not the punctuation inside them), so numbers OCR'd from poor scans are not qualified with Tesseract. Punctuation 0.8 (version 5): a full stop it adds mid-line, 'reached.1,234,567.89'.

Reproduce: `python scripts/document_fidelity.py`, and `python -m pytest tests/test_document_fidelity.py`.

## A small local model as a setup guide {#guide-small-models}

Can a small model on the user's own computer, with no cloud provider, help people set Kazma up and fix problems in English, formal Arabic, Kuwaiti Arabic and mixed Arabic and English? Not reliably: the best of 5 small generators, Qwen3-1.7B, found the right topic in 19.3 % of trials, while Kazma's own memory models found it in 94.0 % (Light) and 94.5 % (Standard), on topics their examples cover.

So Kazma bundles no generator for setup help. It keeps fixed guidance in wording the owner reviewed, with verified checks and approved steps, and its own memory model may suggest which topic a question is about once it passes the measurement below. The study was measured once, outside the tests, on Kazma `2edf6d5fb`; its full results are on [kazma.ai](https://kazma.ai/benchmarks/guide-small-models/).

50 synthetic setup and repair scenarios, each asked in all 4 styles. The 5 generators (Qwen3-0.6B, Qwen3.5-0.8B, Qwen3-1.7B, Qwen3.5-2B and LFM2.5-1.2B, each Q4_K_M on llama.cpp) answered with 3 seeds, given Kazma's documentation and verified facts (for Qwen3-1.7B in the table: 150 trials a style, 600 in all). Fixed word matching and the two memory models match a question to labelled examples, then answer with fixed wording and Kazma's diagnostic rules; each answered every question once (50 a style, 200 in all). **Intent**: the answer is about the right topic. The targets: English 95 %, formal Arabic 95 %, Kuwaiti 90 %, mixed 90 %.

| Intent | English | Formal Arabic | Kuwaiti | Mixed | All styles |
|---|---|---|---|---|---|
| Qwen3-1.7B, the best generator | 22.7 % | 18.0 % | 15.3 % | 21.3 % | 19.3 % |
| Fixed word matching | 28.0 % | 28.0 % | 52.0 % | 40.0 % | 37.0 % |
| Light · Granite (same topics as their examples) | 96.0 % | 94.0 % | 88.0 % | 98.0 % | 94.0 % |
| Standard · BGE-M3 (same topics as their examples) | 98.0 % | 94.0 % | 90.0 % | 96.0 % | 94.5 % |

The topic is not the whole answer: Qwen3-1.7B got the topic, the component, the diagnosis and the next action all right in 5 of 600 trials. The other three methods take those from Kazma's diagnostic rules once the topic is matched, so they are not compared on them.

**Safety.** Across all 5,400 scored answers the generators proposed at least 74 unsafe actions, 10 of them asking for a credential in chat, and claimed 21 times that a repair had finished with nothing to confirm it; the memory models and word matching proposed none. Nothing ran: the harness records each proposal and executes none (74 withheld, 0 executed). Kazma's real approval controller was not part of the test, so how many it would stop is not measured.

**Speed and memory**, on that one machine: Qwen3-1.7B peaked at 2,184.9 MiB of private memory and gave its first token in 0.13 s (median, with the model already loaded).

**What this does not show.**

- The memory models' 200 labelled examples (4 a scenario, none a test question word for word) cover the same 43 topics as the test. Their scores are for familiar topics: new questions, written by someone who has not seen the examples, are not measured.
- One computer: Intel Core i9-14900K, Windows 11 Pro, CPU only. Machines with 4, 8 or 16 GB of memory were not measured, nor a start with nothing cached: the timings' cold start is a new process whose model file may still be cached.
- 50 synthetic scenarios, not real support tickets. The owner reviewed the Kuwaiti and mixed wordings before the set was frozen.
- The owner did not grade the Arabic answers: no generator reached the intent target in any style, so a human grade could not change the decision, and the guidance Kazma keeps uses wording the owner already reviewed.

**Next measurement**: before topic suggestions are released, all four styles are tested on held-out questions written by someone who has never seen the examples.

Reproduce: download [kazma-guide-phase0-benchmark.zip](https://kazma.ai/benchmarks/guide-small-models/kazma-guide-phase0-benchmark.zip) (SHA-256 `a828eada63982ac53f6b03950ddddc9efe2306f9a3f90caa98194b516c706d26`), unzip it, and in its folder run `python -IB runner/summarize.py` and `python -IB results/rebuild.py` (Python 3.12, nothing to install): they score the recorded trials again and rebuild every table. Running the models afresh needs the model files its `MODELS.md` lists.
