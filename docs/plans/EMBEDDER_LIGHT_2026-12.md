# A smaller embedding model for smaller PCs: Standard and Light (measured, 2026-12)

Status: **built, measured, for the owner's review.** The owner asked that
setup offer "the one we are using right now, or a smaller one in case their
PC can't handle this one". Kazma now names two local models:

- **Standard (best quality)**: `BAAI/bge-m3`, the model every install has
  used. 568M parameters, 1024 dimensions, about 2.4 GB of RAM, 4.6 GB on disk
  after the install (section 5 says why it is not 2.3).
- **Light (for smaller PCs)**: `ibm-granite/granite-embedding-97m-multilingual-r2`
  (IBM, Apache-2.0, Arabic among its 52 languages of full support). 97M
  parameters, 384 dimensions, about 1.2 GB of RAM, 0.22 GB on disk.

Nothing changed for an existing install: the default stays bge-m3, and a
model changes only when its operator picks the other size (Settings ->
Memory -> Model size; setup asks on a new install). This report is the
measurement behind the pick: five small candidates on Kazma's own memory
benchmarks and on LongMemEval's dev and English/Arabic parallel sets, every
number next to bge-m3's, with what Light loses.

- Script: `scripts/embedder_compare.py` (the November comparison's harness,
  `docs/plans/EMBEDDER_COMPARISON_2026-11.md` on branch
  `claude/charming-golick-6ef40e`, brought here with the small candidates, a
  `--product` run, a `download` probe and the rebuild's speed) and
  `scripts/longmemeval_bench.py` (`retrieve --split dev`, `parallel`).
- Measured on the owner's PC (Intel i9-14900K, 64 GB, no GPU used), four
  math threads, below normal priority, one model at a time, a model loaded
  only when the machine stays under 80 % of RAM in use (two candidates waited
  for that), while other sessions worked and live served.
- Raw results outside the repository: `G:\Tools\embedder-light`
  (`results/*.json`, `report-tables.md`, `lme-results/`, `logs/`). Models in
  `G:\Tools\hf-models`. $0 spent: no model was asked anything but embeddings.

## 1. The answer

**Light is Granite-97M-multilingual-R2, run as it is.** Of the five small
candidates it is the one that holds up in Arabic on real conversations
(LongMemEval's parallel set: within about a point of bge-m3 in English, Gulf
Arabic and MSA). Granite-107M (R1) was the close second: it finds more on
Kazma's short sets and in English, and falls 6 and 7 points below bge-m3 in
Gulf and MSA conversations (section 4.6). Light needs about half the RAM and
a twentieth of today's download, and embeds five to seven times as fast on
the CPU. It finds fewer memories than bge-m3, and loses more in Arabic than
in English:

| Through Kazma's recall (as Kazma runs each model) | bge-m3 (Standard) | Granite-97M (Light) |
|---|---|---|
| Retrieval benchmark, English questions: hit / MRR | 0.957 / 0.767 | 0.887 / 0.748 |
| Retrieval benchmark, Arabic questions: hit / MRR | 0.905 / 0.683 | 0.810 / 0.780 |
| Both sets' gated hit rate (set 1 / set 2) | 0.900 / 0.863 | 0.838 / 0.723 |
| Short personal facts found, EN / Gulf / MSA (of 276 each) | 275 / 274 / 275 | 272 / 265 / 270 |
| ... in a store of 30 facts, lost of 92: EN / Gulf / MSA | 0 / 0 / 0 | 4 / 11 / 6 |
| Unrelated fact shown, store of 5: EN / Gulf / MSA (of 78 / 70 / 68) | 37 / 18 / 22 | 74 / 68 / 67 |
| LongMemEval dev (200, English): the answer's round shown | 90.2 % | 88.1 % |
| LongMemEval parallel (181): English / Gulf / MSA | 91.7 / 89.5 / 85.6 % | 91.2 / 89.0 / 84.5 % |
| RAM at peak, a process holding only the model | 2.4 GB | 1.2 GB |
| On disk (what the install's own download leaves) | 4.6 GB | 0.22 GB |
| One short question / re-embedding 1,000 memories, one at a time | 45 ms / 75 s | 9 ms / 11 s |

**What Light loses, plainly:**

1. **Fewer memories found in a large store**, most of all in Arabic: the
   retrieval benchmark's answer is shown for 81 % of its Arabic questions
   against 90.5 %, and 89 % of its English ones against 96 %. When it does
   find the answer it ranks it as high or higher (MRR 0.78 against 0.68 in
   Arabic), but it finds it less often.
2. **Short personal facts in Gulf Arabic and MSA** in a store of 30 facts:
   11 and 6 of 92 lost where bge-m3 loses none; English 4. By meaning alone
   (no word tables) it puts the asked fact first less often: Gulf 0.57
   against 0.75, MSA 0.60 against 0.86, English 0.77 against 0.90.
3. **More unrelated memories shown in a small store.** Its similarities sit
   on a narrower, higher scale than bge-m3's (its unrelated memories score
   0.81 where bge-m3's score 0.52), and recall's thresholds were measured on
   bge-m3's. In a store of five facts it shows a fact for nearly every
   question that is not about it; bge-m3 does for about half of them in
   English and a quarter in Arabic. In a store of 30 it shows fewer than
   bge-m3 (41 / 21 / 19 against 51 / 41 / 40). The answer is still there:
   what grows is the noise beside it.
4. **Lists in Arabic**: of 76 list entries it shows 66 asked in Gulf and 60
   in MSA, against 76 and 76.

**What it keeps:** on real conversations it stays close. On LongMemEval's
dev set it shows the answer's round for 88.1 % of questions against 90.2 %,
and on the parallel set, the same 181 questions asked in English, Gulf Arabic
and MSA, for 91.2 / 89.0 / 84.5 % against 91.7 / 89.5 / 85.6 %. Also: the
fact kinds asked three ways (136 / 138 / 138 of 138),
facts told in one language and asked in the other (38 / 34 of 38 / 34, as
bge-m3), the shared-space speakers set (hit 1.0, MRR 0.969, as bge-m3), the
held pairs (all shown). Of the small models it is the best on Arabic
conversations and on the retrieval benchmark's Arabic questions.

**Why not the others** (sections 3 and 4): multilingual-e5-small, with its
documented prompts or with "query: " on every text, finds far less in the
large store (hit 0.70 and 0.75) and shows every fact in a store of five;
paraphrase-multilingual-MiniLM-L12-v2 is weak in Arabic (Arabic hit 0.64,
facts told in one language and asked in the other 30 / 25 of 38 / 34);
Granite-107M (R1) finds more than Granite-97M on Kazma's short sets and in
English but falls 6 and 7 points below bge-m3 on Arabic conversations
(section 4.6). EmbeddingGemma-300m, measured in
November, is under the Gemma Terms of Use, not an open licence.

## 2. What was measured, and how

**The memory benchmark sets**, as the November comparison ran them (its
section 2 has each set), through Kazma's real `recall()`, its thresholds and
word tables as they are: the retrieval benchmark (both sets, 183 questions,
about 1,400 memories) and its small stores; the speakers set; facts told in
one language and asked in another; the fact kinds asked in EN / Gulf / MSA
with the lists; the told run (W6 step 3: 23 kinds told as turns, stores of
1, 5 and 30, asked in EN / Gulf / MSA, first person and with the thing
asked, plus questions in another sense), with the word tables and without
them ("meaning alone"); and the held pairs.

**LongMemEval** (`scripts/longmemeval_bench.py`, no model call:
recall-only): `retrieve --split dev` (200 questions, each its own history of
about 250 rounds, 49,585 memories in all: is the answer's round shown?) and
`parallel` (181 questions of dev asked in English, Gulf Arabic and MSA of
one store, the answer sessions translated and cached in November). Each
model's vectors in a data folder of its own (`G:\Tools\embedder-light\lme`,
`lme-bge`), never the shared one.

**Three ways a model is run**, because recall's thresholds belong to bge-m3:

1. **As Kazma runs it** (`run --product`, the column every headline number
   uses): the model under its own name, so recall keeps nothing it holds for
   bge-m3 alone, and its vectors moved onto bge-m3's scale only where an
   embedder can do that by itself (the "vector squeeze", where the model's
   scale is wider than bge-m3's). Granite-97M and e5-small have narrower
   scales: they run as they are. This is what an install gets.
2. **Calibrated** (`--calibrated`): recall's values moved to the model's scale
   by one number from its own vectors. Only recall can do that; for
   Granite-97M it was worse overall (set 1 hit 0.823, MRR 0.632), so the
   product does not need it (section 7).
3. **Meaning only, no threshold**: the answer's rank by cosine alone.

**Instrument checks.** bge-m3's recorded vectors through the harness
reproduce its recorded results exactly (every set, every number). bge-m3's
LongMemEval runs today reproduce the published ones exactly: dev 90.2 %,
parallel 91.7 / 89.5 / 85.6 % of 181. The product's own load of
Granite-97M gives the harness's vector (cosine 0.9995, the harness keeping
one byte a number).

**One product finding on the way:** the Light model's weights are stored in
bfloat16, and sentence-transformers loads a model in the type its config
names. On a CPU that is emulated: slower, and not the float32 vectors
measured. Kazma loads it in float32 (`embedder._load_kwargs`, gated).

## 3. The candidates

Small (under 130M parameters), multilingual with Arabic, run on the CPU, no
remote code, MIT or Apache-2.0, each 384 dimensions:

| Model | Params | Licence | Prompts | Commit measured |
|---|---|---|---|---|
| `ibm-granite/granite-embedding-97m-multilingual-r2` | 97M | Apache-2.0 | none | `835ad140` |
| `ibm-granite/granite-embedding-107m-multilingual` (R1) | 107M | Apache-2.0 | none | `d6cffd33` |
| `intfloat/multilingual-e5-small` | 118M | MIT | `query: ` / `passage: ` | `614241f6` |
| `intfloat/multilingual-e5-small`, "query: " on every text | 118M | MIT | `query: ` / `query: ` | `614241f6` |
| `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | 118M | Apache-2.0 | none | `e8f8c211` |

e5-small's card documents a query and a passage prompt; Kazma's embedder has
one `encode(text)` for questions and stored texts alike, so it would run
with one prompt for both ("query: ", which its card gives for symmetric
tasks), and both ways were measured. Left out: EmbeddingGemma-300m (Gemma
Terms of Use, measured in November), Snowflake Arctic-M v2 and nomic v2
(remote code), jina v3/v5 (non-commercial), static embeddings (far below on
retrieval).

## 4. Results by language (as Kazma runs each model)

### 4.1 The retrieval benchmark

Hit / MRR / precision through recall:

| Model | Set 1 | Set 2 | English | Arabic | Small stores: answered / precision / abstained |
|---|---|---|---|---|---|
| bge-m3 | 0.900 / 0.749 / 0.487 | 0.863 / 0.735 / 0.405 | 0.957 / 0.767 / 0.477 | 0.905 / 0.683 / 0.428 | 0.964 / 0.677 / 0.04 |
| **Granite-97M R2** | 0.838 / 0.764 / 0.482 | 0.723 / 0.737 / 0.450 | 0.887 / 0.748 / 0.428 | 0.810 / 0.780 / 0.596 | 0.964 / 0.620 / 0.12 |
| Granite-107M R1 | 0.839 / 0.664 / 0.435 | 0.848 / 0.647 / 0.397 | 0.930 / 0.683 / 0.428 | 0.786 / 0.593 / 0.413 | 0.993 / 0.579 / 0.00 |
| e5-small | 0.696 / 0.711 / 0.458 | 0.647 / 0.638 / 0.372 | 0.757 / 0.695 / 0.390 | 0.714 / 0.679 / 0.556 | 0.928 / 0.633 / 0.62 |
| e5-small, query: both | 0.745 / 0.723 / 0.457 | 0.642 / 0.600 / 0.346 | 0.783 / 0.694 / 0.376 | 0.762 / 0.675 / 0.564 | 0.971 / 0.645 / 0.35 |
| MiniLM-L12 | 0.817 / 0.638 / 0.394 | 0.742 / 0.647 / 0.296 | 0.922 / 0.687 / 0.389 | 0.643 / 0.512 / 0.305 | 0.957 / 0.575 / 0.00 |

By meaning alone, the answer's rank among all the store's memories (top-1 /
top-5 / MRR; 109 English and 39 Arabic questions):

| Model | English | Arabic |
|---|---|---|
| bge-m3 | 0.61 / 0.90 / 0.73 | 0.62 / 0.74 / 0.68 |
| **Granite-97M R2** | 0.65 / 0.85 / 0.74 | 0.49 / 0.82 / 0.62 |
| Granite-107M R1 | 0.54 / 0.84 / 0.68 | 0.31 / 0.64 / 0.46 |
| e5-small | 0.56 / 0.82 / 0.67 | 0.36 / 0.59 / 0.47 |
| e5-small, query: both | 0.54 / 0.81 / 0.65 | 0.51 / 0.72 / 0.63 |
| MiniLM-L12 | 0.56 / 0.81 / 0.67 | 0.41 / 0.54 / 0.49 |

### 4.2 Short personal facts (the told run), English, Gulf Arabic and MSA

Lost of 138 each way and form (first person / with the thing asked; stores of
1, 5 and 30 together), with today's word tables and without them, and lost
in each store size:

| Model | With the tables: EN / Gulf / MSA | lost by store of 1 / 5 / 30 | Meaning alone: EN / Gulf / MSA | lost by store of 1 / 5 / 30 |
|---|---|---|---|---|
| bge-m3 | 0 / 1, 0 / 2, 0 / 1 | 1/0/0; 2/0/0; 1/0/0 | 14 / 5, 74 / 41, 57 / 27 | 10/6/3; 57/36/22; 44/28/12 |
| **Granite-97M R2** | 1 / 3, 0 / 11, 0 / 6 | 0/0/4; 0/0/11; 0/0/6 | 13 / 8, 32 / 26, 31 / 21 | 0/0/21; 0/0/58; 0/0/52 |
| Granite-107M R1 | 0 / 7, 0 / 5, 0 / 4 | 2/2/3; 0/1/4; 0/1/3 | 13 / 9, 44 / 27, 42 / 15 | 5/5/12; 8/15/48; 11/13/33 |
| e5-small | 2 / 10, 2 / 11, 2 / 12 | 0/0/12; 0/0/13; 0/0/14 | 22 / 16, 44 / 32, 43 / 29 | 0/0/38; 0/0/76; 0/0/72 |
| e5-small, query: both | 0 / 7, 2 / 8, 0 / 8 | 0/0/7; 0/0/10; 0/0/8 | 19 / 13, 41 / 30, 38 / 26 | 0/0/32; 0/0/71; 0/0/64 |
| MiniLM-L12 | 3 / 18, 5 / 23, 1 / 14 | 14/5/2; 17/7/4; 13/2/0 | 33 / 28, 69 / 49, 49 / 33 | 39/17/5; 64/32/22; 47/23/12 |

Read the small models' "0 lost in stores of 1 and 5" with 4.3: there their
similarities sit above recall's floors, so recall shows nearly every fact,
the asked one among them. The store of 30 is where a model's own ranking
shows.

### 4.3 Questions in another sense (precision)

A fact shown for a question that is not about it ("Are cats clever?" in a
store holding "My cat is called Simba"), with today's tables, of 78 / 70 / 68
(EN / Gulf / MSA):

| Model | Store of 5 | Store of 30 |
|---|---|---|
| bge-m3 | 37 / 18 / 22 | 51 / 41 / 40 |
| **Granite-97M R2** | 74 / 68 / 67 | 41 / 21 / 19 |
| Granite-107M R1 | 67 / 58 / 53 | 63 / 29 / 34 |
| e5-small | 78 / 70 / 68 | 24 / 9 / 5 |
| e5-small, query: both | 78 / 70 / 68 | 29 / 11 / 9 |
| MiniLM-L12 | 38 / 31 / 29 | 60 / 46 / 47 |

### 4.4 Meaning only, no threshold (the told run)

The asked fact first among its store's current facts (store of 5 / 30), and
the MRR in a store of 30 (EN / Gulf / MSA):

| Model | EN | Gulf | MSA | MRR at 30 |
|---|---|---|---|---|
| bge-m3 | 0.96 / 0.90 | 0.87 / 0.75 | 0.92 / 0.86 | 0.95 / 0.81 / 0.92 |
| **Granite-97M R2** | 0.89 / 0.77 | 0.78 / 0.57 | 0.83 / 0.60 | 0.83 / 0.64 / 0.67 |
| Granite-107M R1 | 0.96 / 0.85 | 0.83 / 0.50 | 0.83 / 0.61 | 0.88 / 0.61 / 0.71 |
| e5-small | 0.96 / 0.86 | 0.78 / 0.65 | 0.89 / 0.66 | 0.91 / 0.72 / 0.75 |
| e5-small, query: both | 0.97 / 0.91 | 0.72 / 0.58 | 0.91 / 0.70 | 0.95 / 0.68 / 0.78 |
| MiniLM-L12 | 0.96 / 0.86 | 0.84 / 0.73 | 0.92 / 0.82 | 0.91 / 0.77 / 0.86 |

By meaning alone some small models rank short facts better than Granite;
through recall, the number a user meets, Granite loses the least (4.1, 4.2).

### 4.5 The other sets

Speakers (hit / MRR / precision), fact languages (found, EN / AR, of 38 /
34), fact kinds (found of 138, EN / Gulf / MSA), a wrong fact shown for a
question in another sense, list entries shown (of 76), held pairs (shown):

| Model | Speakers | Fact languages | Fact kinds | Wrong, other sense | Lists | Held |
|---|---|---|---|---|---|---|
| bge-m3 | 1 / 0.969 / 0.613 | 38 / 34 | 138 / 138 / 138 | 5 / 2 / 3 | 76 / 76 / 76 | all |
| **Granite-97M R2** | 1 / 0.969 / 0.547 | 38 / 34 | 136 / 138 / 138 | 4 / 1 / 1 | 76 / 66 / 60 | all |
| Granite-107M R1 | 0.971 / 0.938 / 0.529 | 38 / 34 | 138 / 138 / 138 | 9 / 2 / 4 | 76 / 76 / 76 | all |
| e5-small | 1 / 0.984 / 0.538 | 38 / 34 | 136 / 134 / 136 | 1 / 0 / 0 | 51 / 44 / 44 | all |
| e5-small, query: both | 1 / 0.984 / 0.560 | 38 / 34 | 138 / 134 / 136 | 1 / 0 / 0 | 64 / 44 / 44 | all |
| MiniLM-L12 | 0.971 / 0.913 / 0.590 | 30 / 25 | 131 / 131 / 133 | 6 / 3 / 6 | 76 / 76 / 76 | all |

### 4.6 LongMemEval: dev and the English/Arabic parallel set

Recall-only, no model call; each question's own store (dev) or one shared
store (parallel), one memory a round, as `scripts/longmemeval_bench.py` seeds
it. "Shown" is the round that holds the answer among what recall shows.

| | bge-m3 | **Granite-97M R2** | Granite-107M R1 |
|---|---|---|---|
| Dev (200 questions, English): the answer's round shown | 90.2 % | 88.1 % | 92.8 % |
| ... an answer session shown / every answer session shown | 96.4 / 82.5 % | 95.9 / 82.5 % | 97.9 / 83.5 % |
| ... memories shown a question | 4.5 | 4.9 | 4.8 |
| Parallel (181), English: the answer's round shown | 91.7 % | 91.2 % | 91.2 % |
| Parallel, Gulf Arabic | 89.5 % | 89.0 % | 83.4 % |
| Parallel, MSA | 85.6 % | 84.5 % | 78.5 % |

By question type, dev (bge-m3 / R2 / R1): knowledge update 0.97 / 1.00 /
1.00, multi-session 0.94 / 0.90 / 0.98, single-session assistant 0.74 /
0.87 / 0.78, preference 0.92 / 0.75 / 0.92, user 1.00 / 0.96 / 0.96,
temporal 0.85 / 0.79 / 0.88. Parallel, multi-session in Gulf / MSA: 0.94 /
0.90, 0.90 / 0.86 and 0.74 / 0.70.

**R1 against R2, the closest call of the five.** Through recall on Kazma's
own sets R1 finds more: set 2 hit 0.848 against 0.723, English hit 0.930
against 0.887, short facts in a store of 30 (3 / 4 / 3 lost against 4 / 11 /
6), Arabic lists in full, and LongMemEval dev 92.8 % (above bge-m3's 90.2 %).
On real conversations in Arabic it falls 6 and 7 points below bge-m3 (Gulf
83.4 %, MSA 78.5 %), where R2 stays within about a point; and by meaning
alone it ranks Arabic answers far lower (MRR 0.46 against R2's 0.62 and
bge-m3's 0.68). R1 reads 512 tokens of a memory, R2 32,768 (Kazma embeds up
to 4,000 characters), and R1 needs more RAM (1.4 GB against 1.2). **R2 is the
pick** because the owner's condition was that the light model hold up in
Arabic, and on the parallel set only R2 does; its losses on Kazma's short sets
come from its scale against thresholds measured on bge-m3 (section 7), which a
calibration of its own can recover, while R1's Arabic loss is in its own
ranking. The owner may weigh it the other way: R1 is the better English
model here, and every number for both is above.

## 5. Cost on the CPU

Each model alone in a fresh process, four math threads, below normal
priority; "one short question" is the median of 30 (wall time), "a batch of
32" the median of five, "one at a time" re-embeds 200 of the benchmark's
stored texts one after another as the rebuild does (`reembed` encodes a row,
writes it, then the next), scaled to a thousand. "On disk" is what the
install's own download (`embedder.download_local_model`) put in an empty
cache.

| Model | Vector a memory | On disk | Peak RAM | Load | One short question (wall / CPU) | Batch of 32 | 1,000 memories one at a time (wall / CPU) | Machine busy |
|---|---|---|---|---|---|---|---|---|
| bge-m3 | 1024 (4 KB) | 4.56 GB | 2.43 GB | 1.5 s | 44.7 ms / 188 ms | 8.4 s | 75 s / 295 s | 9 % |
| **Granite-97M R2** | 384 (1.5 KB) | 0.22 GB | 1.15 GB | 0.8 s | 9.0 ms / 55 ms | 1.1 s | 11 s / 45 s | 10 % |
| Granite-107M R1 | 384 (1.5 KB) | 0.23 GB | 1.40 GB | 1.5 s | 3.6 ms / under 16 ms | 0.4 s | 6 s / 24 s | 14 % |
| e5-small | 384 (1.5 KB) | 0.51 GB | 1.47 GB | 1.8 s | 9.6 ms / 63 ms | 1.2 s | - | 19 % |
| MiniLM-L12 | 384 (1.5 KB) | 0.50 GB | 1.31 GB | 1.9 s | 13.6 ms / 63 ms | 1.0 s | - | 22 % |

- **RAM** is the peak working set of a process holding only the model, after
  a batch: PyTorch and sentence-transformers alone hold 0.46 GB of it. Each
  model was probed twice; the quieter probe is shown (bge-m3 2.41-2.43 GB,
  Granite-97M 1.15-1.20 GB). e5-small and MiniLM were probed once, while
  embedding (Windows' process clock steps by 16 ms, so R1's CPU time is below
  one step).
- **On disk, bge-m3 is 4.56 GB, not the 2.3 GB of its weights.** The install
  downloads the pinned commit's `pytorch_model.bin` (2.27 GB), and
  transformers, finding no safetensors file at that commit, fetches the
  repository's safetensors conversion (`refs/pr/130`, commit `9a0624b8`,
  another 2.27 GB) in a thread of its own. That is the 4.3 GB the clean
  Windows VM downloaded on 7 Nov, and the "about 4 GB" setup says. The
  Granite models ship safetensors: Granite-97M's download, at its pinned
  commit, leaves no other ref (R1, not shipped, was fetched from its main
  branch, 0.23 GB). Fetching a file outside the pin is a supply-chain
  question of its own, left for the owner (section 7).
- **Re-embedding a store:** live held 1,723 turns on 22 Nov, and facts add
  to them. At these speeds 2,500 memories take about 3 minutes with bge-m3
  and about half a minute with Light on this desktop; a slower PC takes
  longer. The Knowledge Library's chunks are longer and re-embed on their own.
- **Speed in a turn:** one question is embedded a turn (recall), so either
  model answers in well under a second here; Light's gain matters most on a
  slow CPU and in a history import or a rebuild.

## 6. What Kazma does with it

- **Two names, one setting.** `memory/embedding_profiles.py` names Standard
  and Light; choosing one writes the ordinary `embedding.*` keys through
  `SettingsManager.save_embedder_settings` (model and size; the pinned commit
  comes from `embedder._PINNED_REVISIONS`, never written to the settings).
  The Embedder form's own model field keeps working beside it.
- **Pinned and loaded as measured.** `embedder.LIGHT_MODEL_REVISION` pins
  the commit measured here; the model is loaded in float32. Gates:
  `tests/test_embedding_model_pinned.py`.
- **A suggestion, never a switch.** The page (and setup) reads the machine
  without importing torch: Light is suggested below 8.5 GB of RAM as the
  machine reports it (an 8 GB PC), or with no graphics card the embedder can
  use and fewer than four cores; Standard otherwise; and it says which and
  why, in English and Arabic. On Windows, Kazma's PyTorch is the CPU build,
  so a graphics card there does not count. Nothing switches until the
  operator confirms.
- **A switch says what it costs first.** Settings -> Memory -> Model size
  shows each size's measured RAM and download, the one in use, and before a
  switch how many memories it re-embeds and about how long that takes (this
  report's speed on the measuring desktop, "longer on a slower PC"). After
  the restart the operator presses Rebuild embeddings, or the 15-minute
  maintenance pass moves memories over a few at a time; until a memory is
  re-embedded, recall finds it by its words only (its old vector stays until
  the new one is written). The Knowledge Library re-embeds its own chunks.

The figures each path prints come from `embedding_profiles.PROFILES`, and
`tests/test_embedding_profiles.py` reads them from this report: Standard,
`BAAI/bge-m3`, about 2.4 GB of RAM, 4.6 GB on disk, 75 s a thousand memories;
Light, `ibm-granite/granite-embedding-97m-multilingual-r2`, about 1.2 GB of
RAM, 0.22 GB on disk, 11 s a thousand memories.

## 7. Not measured, and what would make Light better

- **A calibration of its own.** Granite's scale is narrower than bge-m3's,
  and recall's floors, gaps and small-store priors were measured on bge-m3.
  The November trial's floor sweep (`scripts/embedder_trial.py`) moves
  recall's values per model and would cut the unrelated facts it shows in
  small stores. That is a change in `memory/recall.py`, which another
  session holds; one number moved naively (the "calibrated" run) was worse,
  so it needs the sweep, held to bge-m3's unrelated rate, not a guess.
- **The word tables** were built on bge-m3's misses; a Light install keeps
  them, and they help it (with them it loses 4 / 11 / 6 short facts at 30,
  without them 21 / 58 / 52), but no table was built on Granite's.
- **The safetensors copy bge-m3's install fetches** from its conversion pull
  request (section 5): 2.27 GB on every Standard install, from a ref the pin
  does not name. Not changed here (it is Standard's download, as it has
  always been); the owner decides whether the install should stop it.
- **Not measured:** the reranker (off, as the gates run the benchmark),
  LongMemEval's reader answers (they need a paid model; recall-only here),
  the Knowledge Library's benchmark and the swarm router, whose margins were
  set on bge-m3.

## 8. Reproduce

```powershell
$env:PYTHONPATH = "kazma-core;kazma-gateway;kazma-ui;kazma-cli;kazma-tui;kazma-skills"
python scripts/embedder_compare.py texts --out G:/Tools/embedder-light
python scripts/embedder_compare.py embed --out G:/Tools/embedder-light --model ibm-granite/granite-embedding-97m-multilingual-r2 --hf-home G:/Tools/hf-models
python scripts/embedder_compare.py run --out G:/Tools/embedder-light --model ibm-granite/granite-embedding-97m-multilingual-r2 --product
python scripts/embedder_compare.py cost --out G:/Tools/embedder-light --model ibm-granite/granite-embedding-97m-multilingual-r2 --hf-home G:/Tools/hf-models
python scripts/embedder_compare.py download --out G:/Tools/embedder-light --model ibm-granite/granite-embedding-97m-multilingual-r2 --hf-home G:/Tools/embedder-light/dl/granite
python scripts/embedder_compare.py report --out G:/Tools/embedder-light
# LongMemEval, the Light model as Kazma loads it, in a data folder of its own:
$env:KAZMA_EMBED_MODEL = "ibm-granite/granite-embedding-97m-multilingual-r2"; $env:KAZMA_EMBED_DIM = "384"
python scripts/longmemeval_bench.py retrieve --data G:/Tools/embedder-light/lme --split dev --out G:/Tools/embedder-light/lme-results/retrieval-dev-granite97.json
python scripts/longmemeval_bench.py parallel --data G:/Tools/embedder-light/lme
```

`parallel` writes `tests/fixtures/longmemeval/parallel.json`: copy it out
and restore the recorded one.

## الخلاصة بالعربية

طلب المالك أن يعرض الإعداد نموذج التضمين المستخدم الآن أو نموذجًا أصغر
للأجهزة التي لا تحتمله. صار في Kazma حجمان: **القياسي** (`BAAI/bge-m3`،
نحو 2.4 غيغابايت من الذاكرة و4.6 غيغابايت على القرص بعد التثبيت) وهو الأفضل جودة،
و**الخفيف** (`ibm-granite/granite-embedding-97m-multilingual-r2`، نحو 1.2
غيغابايت من الذاكرة و0.22 غيغابايت على القرص، ترخيص Apache-2.0) للأجهزة
الأصغر. اختير الخفيف بالقياس لا بالاسم: خمسة نماذج صغيرة على اختبارات ذاكرة
Kazma وعلى LongMemEval بالإنجليزية والعربية الخليجية والفصحى، وكان الوحيد الذي
صمد بالعربية في المحادثات الحقيقية: في مجموعة LongMemEval الموازية أظهر جواب
91.2% من الأسئلة بالإنجليزية و89.0% بالخليجية و84.5% بالفصحى، مقابل 91.7% و89.5%
و85.6% للقياسي. أما أقرب منافسيه (Granite-107M) فوجد أكثر في اختبارات Kazma
القصيرة وبالإنجليزية، لكنه تراجع ست نقاط وسبعًا بالخليجية والفصحى.

ما يخسره الخفيف بصراحة: في المخزن الكبير يُظهر الجواب لـ 81% من الأسئلة
العربية مقابل 90.5% للقياسي، و89% من الإنجليزية مقابل 96%؛ وفي مخزن من 30
حقيقة شخصية يفقد 11 من 92 بالخليجية و6 بالفصحى و4 بالإنجليزية حيث لا يفقد
القياسي شيئًا؛ وفي المخزن الصغير يُظهر حقائق لا صلة لها بالسؤال أكثر بكثير.
وفي المقابل يحتاج نصف الذاكرة وجزءًا من عشرين من تنزيل اليوم، وهو أسرع بخمس إلى
سبع مرات على المعالج.

لا يتغير شيء في تثبيت قائم: يبقى القياسي افتراضيًا، ولا يتبدل النموذج إلا
باختيار المشغّل. يقترح الإعداد والإعدادات الحجم من الجهاز (الخفيف تحت 8
غيغابايت من الذاكرة، أو بلا بطاقة رسوميات يستخدمها النموذج مع أقل من أربع
أنوية) ويقول السبب. والتبديل يعيد تضمين الذكريات المحفوظة بعد إعادة التشغيل،
وإلى أن يتم ذلك تُوجد الذكرى بكلماتها وحدها.
