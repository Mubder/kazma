#!/usr/bin/env python3
"""Which local embedding model serves Kazma's memory best, measured (2026-11).

Kazma embeds every memory and every question with ``BAAI/bge-m3``. The
memory plan's W6 measured that bge-m3 alone, without Kazma's word tables,
misses far more short personal facts asked in Gulf Arabic and MSA than in
English. This script asks the same six benchmark sets with other models'
vectors, so a model can be chosen on Kazma's own questions:

    python scripts/embedder_compare.py texts  --out DIR
    python scripts/embedder_compare.py embed  --out DIR --model ID --hf-home G:/Tools/hf-models
    python scripts/embedder_compare.py cost   --out DIR --model ID
    python scripts/embedder_compare.py download --out DIR --model ID --hf-home EMPTY_DIR
    python scripts/embedder_compare.py run    --out DIR --model ID [--plain-queries] [--calibrated [--by-values]]
    python scripts/embedder_compare.py run    --out DIR --model ID --product
    python scripts/embedder_compare.py report --out DIR

The light profile's round (2026-12, ``docs/plans/EMBEDDER_LIGHT_2026-12.md``)
added the small candidates, ``--product`` (the model as Kazma's own embedder
runs it: its own name, nothing of bge-m3's kept, its vectors squeezed onto
bge-m3's scale only where an embedder can do that alone), ``download`` (what
the install's own download puts on disk) and, in ``cost``, the rebuild's
speed (one stored text at a time, as ``reembed`` re-embeds a row). ``texts``
keeps bge-m3's recorded vectors as the reference the calibration reads.

``texts`` runs every set on its recorded bge-m3 vectors (the fixtures under
``tests/fixtures/memory_bench``) and keeps each text the run embeds, as a
question (``query``: recall's ``_encode_query``) or a stored text
(``passage``: everything else). Its results are the ``recorded`` baseline.
``embed`` embeds those texts with one model, with the prompts its card
documents for a query and for a passage, and measures what it costs on the
CPU: load time, peak RAM, one short text, a batch of 32, size on disk.
``cost`` measures that again in a fresh process (no download, no bulk work
before it), wall and CPU time. ``run`` asks every set with that model's
vectors: Kazma's recall, thresholds and word tables as they are, only the
vectors changed. A text the model has no vector for (a run that took another
path) is embedded then, and counted. ``--plain-queries`` asks with query
vectors made without the query prompt, which is how Kazma's one
``encode(text)`` would call a model today. ``report`` prints the tables as
Markdown.

The six sets: the retrieval benchmark and its small stores (``vectors.npz``),
the speakers set (``speakers_vectors.npz``), fact languages, fact kinds,
fact languages kinds (the told-and-asked run, with and without the word
tables: "meaning alone", as W6 step 3 measured it) and held pairs. Recall's
thresholds were chosen on bge-m3's scores; a model scoring on another scale
is judged by them unfairly. So each model is also asked ``--calibrated``
(its scale moved onto bge-m3's by one number from its own vectors:
:func:`calibration`), and two measures take no threshold at all: the rank of
the asked fact among its store's facts in the told run, and of the answer
among all the store's memories in the retrieval benchmark, by cosine alone.

Measures only. Nothing under ``tests/fixtures`` is written, no default
changes, no model is asked anything but embeddings. The process lowers its
own priority (below normal; never I/O priority: the live install shares the
machine) and uses ``--threads`` math threads.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import logging
import os
import re
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest import mock

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "memory_bench"
for _pkg in ("kazma-core", "kazma-gateway", "kazma-ui", "kazma-cli", "kazma-tui", "kazma-skills"):
    if str(ROOT / _pkg) not in sys.path:
        sys.path.insert(0, str(ROOT / _pkg))

#: The query instruction Qwen3-Embedding, Harrier and e5-instruct document
#: for retrieval (their cards' web-search task; Qwen3's ST prompt has no
#: space after "Query:", the others' do).
_WEB_TASK = "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:"

#: Each candidate: the commit measured, the weights fetched, the dtype on
#: the CPU, and the prompts its card documents for a query and a passage.
MODELS: dict[str, dict[str, Any]] = {
    "BAAI/bge-m3": {
        "revision": "5617a9f61b028005a4858fdac845db406aefb181",  # Kazma's pin (embedder.DEFAULT_MODEL_REVISION)
        "weights": ("pytorch_model.bin",), "dtype": "float32", "query": "", "passage": ""},
    "Qwen/Qwen3-Embedding-0.6B": {
        "revision": "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",
        "weights": ("*.safetensors",), "dtype": "float32", "query": _WEB_TASK, "passage": ""},
    "Qwen/Qwen3-Embedding-4B": {
        "revision": "5cf2132abc99cad020ac570b19d031efec650f2b",
        # Its weights are bfloat16 (8 GB, 8.6 GB peak), which a desktop CPU
        # without native bfloat16 emulates: 5.1-5.5 s a short question
        # (2026-11-26). float32 is 1.4 s and 17.5 GB: its quality run raised
        # live's RAM alert and was stopped. Neither fits a regular PC; the
        # free-RAM check (KEEP_FREE_BYTES) refuses it on a busy machine.
        "weights": ("*.safetensors",), "dtype": "float32", "query": _WEB_TASK, "passage": ""},
    "intfloat/multilingual-e5-large-instruct": {
        "revision": "274baa43b0e13e37fafa6428dbc7938e62e5c439",
        "weights": ("model.safetensors",), "dtype": "float32", "query": _WEB_TASK + " ", "passage": ""},
    "microsoft/harrier-oss-v1-0.6b": {
        "revision": "f9b9dc8d367d443f2479d27aa5d8d2850c0774ee",
        "weights": ("model.safetensors",), "dtype": "float32", "query": _WEB_TASK + " ", "passage": ""},
    "ibm-granite/granite-embedding-311m-multilingual-r2": {
        "revision": "44399559930365213510b1ee2eb15ded83374f0e",
        "weights": ("model.safetensors",), "dtype": "float32", "query": "", "passage": ""},
    "Snowflake/snowflake-arctic-embed-l-v2.0": {
        "revision": "ac6544c8a46e00af67e330e85a9028c66b8cfd9a",
        "weights": ("model.safetensors",), "dtype": "float32", "query": "query: ", "passage": ""},
    # The second round (27 Nov, the owner: "Why not test those variants?").
    # EmbeddingGemma's first release (google/embeddinggemma-300m) is gated
    # behind the Gemma Terms; its successor is Apache-2.0 and ungated.
    # The first EmbeddingGemma, under the Gemma Terms of Use (not an open
    # licence: use restrictions passed on, a notice file, Google may restrict
    # use); gated: fetched with the owner's Hugging Face sign-in after the
    # owner accepted those terms (27 Nov). Two dense layers follow its pooling.
    "google/embeddinggemma-300m": {
        "revision": "57c266a740f537b4dc058e1b0cda161fd15afa75",
        "weights": ("model.safetensors", "2_Dense/*", "3_Dense/*"), "dtype": "float32",
        "query": "task: search result | query: ", "passage": "title: none | text: "},
    "google/embeddinggemma-2": {
        "revision": "f9972ac22e696a105c482202646979e33e4b5a1e",
        "weights": ("model.safetensors",), "dtype": "float32",
        "query": "task: search result | query: ", "passage": "title: none | text: "},
    # Native in transformers since 5.18: no remote code (its card says so).
    "Alibaba-NLP/gte-multilingual-base": {
        "revision": "6dde5e2ebcac02a5459a3cf310346901fa1dc8ff",
        "weights": ("model.safetensors",), "dtype": "float32", "query": "", "passage": ""},
    "intfloat/multilingual-e5-base": {
        "revision": "d128750597153bb5987e10b1c3493a34e5a4502a",
        "weights": ("model.safetensors",), "dtype": "float32", "query": "query: ", "passage": "passage: "},
    # The ~1B text model (Nemotron-3.5-Embed-1B adds a vision encoder).
    "nvidia/Nemotron-3-Embed-1B-BF16": {
        "revision": "c0c9fea93ea424587517f2c59e20db9f1d6bf615",
        "weights": ("model.safetensors",), "dtype": "float32", "query": "query: ", "passage": "passage: "},
    # The light profile's candidates (2026-12, the owner: setup offers a
    # smaller model for a PC that cannot hold bge-m3): small multilingual
    # models with Arabic, run on the CPU, under MIT or Apache-2.0, no remote
    # code. Each is 384 dimensions.
    "ibm-granite/granite-embedding-97m-multilingual-r2": {
        "revision": "835ad14087e140460703cf0fae09f97d469d65c2",
        "weights": ("model.safetensors",), "dtype": "float32", "query": "", "passage": ""},
    "ibm-granite/granite-embedding-107m-multilingual": {
        "revision": "d6cffd338414d6a1c1f5decfad5fec62eebc90d5",
        "weights": ("model.safetensors",), "dtype": "float32", "query": "", "passage": ""},
    "intfloat/multilingual-e5-small": {
        "revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
        "weights": ("model.safetensors",), "dtype": "float32", "query": "query: ", "passage": "passage: "},
    # The same model with one prompt on every text, the way Kazma's one
    # ``encode(text)`` could run it (its card: "query: " for symmetric tasks).
    "intfloat/multilingual-e5-small@query-both": {
        "repo": "intfloat/multilingual-e5-small", "revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
        "weights": ("model.safetensors",), "dtype": "float32", "query": "query: ", "passage": "query: "},
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2": {
        "revision": "e8f8c211226b894fcb81acc59f3b34ba3efd5f42",
        "weights": ("model.safetensors",), "dtype": "float32", "query": "", "passage": ""},
    # Qwen's own quantized release, INT8, run by llama.cpp (llama-cpp-python,
    # built from PyPI's source into a venv of its own: it is not one of
    # Kazma's dependencies). Last-token pooling, as its card runs it.
    "Qwen/Qwen3-Embedding-4B-GGUF": {
        "revision": "f4602530db1d980e16da9d7d3a70294cf5c190be", "runtime": "llama.cpp",
        "file": "Qwen3-Embedding-4B-Q8_0.gguf", "weights": (), "dtype": "q8_0", "query": _WEB_TASK, "passage": ""},
    # The same release's 4-bit file: measured for its cost.
    "Qwen/Qwen3-Embedding-4B-GGUF@Q4_K_M": {
        "repo": "Qwen/Qwen3-Embedding-4B-GGUF", "revision": "f4602530db1d980e16da9d7d3a70294cf5c190be",
        "runtime": "llama.cpp", "file": "Qwen3-Embedding-4B-Q4_K_M.gguf", "weights": (), "dtype": "q4_k_m",
        "query": _WEB_TASK, "passage": ""},
}

#: Fetched beside the weights: configs, tokenizer, the pooling and
#: normalising modules, and a processor's chat template (EmbeddingGemma 2's
#: processor formats text through it). No ``*.py``: no model here runs
#: remote code.
_SIDE_FILES = ("*.json", "*.txt", "*.model", "*.jinja", "tokenizer*", "1_Pooling/*", "2_Normalize/*")

#: The short texts timed one at a time (recall embeds one question a turn).
_SHORT = ("What is my cat called?", "شنو اسم قطوتي؟", "ما اسم قطتي؟", "Which doctor do I see?",
          "منو الدكتور اللي أراجعه؟", "من الطبيب الذي أراجعه؟")

_ARABIC = re.compile("[\u0600-\u06ff]")


def slug(model: str) -> str:
    """A folder name for *model*."""
    return model.replace("/", "__")


def _key(role: str, text: str) -> str:
    return hashlib.sha256(f"{role}\x00{text}".encode()).hexdigest()[:32]


def lower_priority() -> None:
    """Below a normal program's CPU priority, memory priority 2; never I/O
    priority (it made ``import torch`` take minutes: ``scripts/fast_test.py``)."""
    if os.name != "nt":
        os.nice(10)
        return
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.SetPriorityClass.restype = wintypes.BOOL
    k.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.SetProcessInformation.restype = wintypes.BOOL
    me = k.GetCurrentProcess()
    memory_low = wintypes.ULONG(2)
    if not (k.SetPriorityClass(me, 0x4000) and k.SetProcessInformation(me, 0, ctypes.byref(memory_low), 4)):
        logger.warning("could not lower this process's priority")


# ── Which texts are questions ──────────────────────────────────────────────


class RoleTracker:
    """Says whether a text being embedded is a question: recall embeds every
    question through ``recall._encode_query`` (possibly in a worker thread),
    and nothing else goes through it."""

    def __init__(self) -> None:
        self._asking: Counter[str] = Counter()
        self._lock = threading.Lock()

    def wrap(self, original: Callable[[str], Any]) -> Callable[[str], Any]:
        def _encode_query(query: str) -> Any:
            with self._lock:
                self._asking[query] += 1
            try:
                return original(query)
            finally:
                with self._lock:
                    self._asking[query] -= 1
                    if self._asking[query] <= 0:
                        del self._asking[query]

        return _encode_query

    def role(self, text: str) -> str:
        with self._lock:
            return "query" if self._asking.get(text) else "passage"


class Collector:
    """Answers with the recorded vectors and keeps each text with its role."""

    def __init__(self, inner: Any, tracker: RoleTracker) -> None:
        self.inner, self.tracker = inner, tracker
        self.model, self.dim = inner.model, inner.dim
        self.seen: dict[str, set[str]] = {"query": set(), "passage": set()}
        #: Every recorded vector given, by (role, text): bge-m3's own, which
        #: the calibration reads as the reference (``cmd_texts``).
        self.table: dict[str, list[float]] = {}

    def vector(self, role: str, text: str) -> list[float]:
        self.seen[role].add(text)
        vec = self.inner.encode(text)
        self.table[_key(role, text)] = list(vec)
        return vec

    def encode(self, text: str) -> list[float]:
        return self.vector(self.tracker.role(text), text)


class ModelVectors:
    """One model's vectors by (role, text), kept as the fixtures keep bge-m3's
    (one byte a number, a scale a vector), so every model is judged at the
    same rounding. A text it lacks is embedded by *live* when one is given."""

    def __init__(self, path: Path, tracker: RoleTracker, *, plain_queries: bool = False,
                 live: Callable[[str, str], list[float]] | None = None, squeeze: float | None = None) -> None:
        import numpy as np

        data = np.load(path)
        self.model = str(data["model"])
        self._vecs, self._scale = data["vecs"], data["scale"]
        self._index = {str(k): i for i, k in enumerate(data["keys"])}
        self.squeeze = squeeze
        self.dim = int(self._vecs.shape[1]) + (1 if squeeze else 0)
        self.tracker, self.live, self.plain_queries = tracker, live, plain_queries
        self.late: dict[str, list[float]] = {}

    def vector(self, role: str, text: str) -> list[float]:
        stored = "query-plain" if role == "query" and self.plain_queries else role
        i = self._index.get(_key(stored, text))
        if i is not None:
            return self._squeezed((self._vecs[i].astype("float32") * self._scale[i]).tolist())
        late = self.late.get(_key(stored, text))
        if late is None:
            if self.live is None:
                raise KeyError(f"no {stored} vector for {text[:60]!r}: run embed again")
            late = self.late[_key(stored, text)] = self.live(stored, text)
        return self._squeezed(list(late))

    def _squeezed(self, vec: list[float]) -> list[float]:
        """With *squeeze* a: the unit vector times sqrt(a), and sqrt(1 - a)
        appended, so every cosine c becomes a*c + (1 - a) -- the same order,
        on another scale (``calibration``)."""
        if not self.squeeze:
            return vec
        norm = sum(x * x for x in vec) ** 0.5 or 1.0
        k = (self.squeeze ** 0.5) / norm
        return [x * k for x in vec] + [(1.0 - self.squeeze) ** 0.5]

    def encode(self, text: str) -> list[float]:
        return self.vector(self.tracker.role(text), text)


@contextlib.contextmanager
def embedding(embedder: Any, model: str, tracker: RoleTracker) -> Iterator[None]:
    """Kazma's memory with *embedder* as its embedder, every question marked,
    and no recall deadline (a slow machine must not change what is found)."""
    from kazma_core.memory import recall

    with mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
            mock.patch("kazma_core.memory.embedder.get_embedding_model_name", lambda: model), \
            mock.patch.object(recall, "_recall_deadline_s", lambda: 600.0), \
            mock.patch.object(recall, "_encode_query", tracker.wrap(recall._encode_query)):
        recall._QUERY_VECTORS.clear()
        try:
            yield
        finally:
            recall._QUERY_VECTORS.clear()


# ── The six sets ──────────────────────────────────────────────────────────


def _rate(n: int, of: int) -> float:
    return round(n / of, 4) if of else 0.0


def _store_vectors(conn: Any, tenant: str) -> tuple[list[str], Any]:
    """Every memory of the store with a vector: turns, facts, summaries."""
    import numpy as np

    ids, vecs = [], []
    for table in ("episodes", "beliefs", "memory_summaries"):
        for row in conn.execute(f"SELECT id, embedding FROM {table} WHERE tenant_id = ? "  # noqa: S608  # nosec B608 - a fixed table name
                                "AND embedding IS NOT NULL", (tenant,)):
            v = np.frombuffer(bytes(row[1]), dtype="<f4")
            ids.append(str(row[0]))
            vecs.append(v / (np.linalg.norm(v) or 1.0))
    return ids, np.stack(vecs) if vecs else np.zeros((0, 1), dtype=np.float32)


def _meaning_ranks(conn: Any, refs: dict[str, str], data: dict[str, Any], embedder: Any) -> dict[str, int]:
    """Each answerable question (not a follow-up: those are asked as rewritten)
    -> the best rank of any of its answers among all the store's memories,
    by cosine alone: meaning with no threshold and no words."""
    import numpy as np
    from kazma_core.memory.benchmark import BENCH_TENANT

    ids, matrix = _store_vectors(conn, BENCH_TENANT)
    place = {rid: i for i, rid in enumerate(ids)}
    ranks: dict[str, int] = {}
    for q in [*data["questions"], *(data.get("second") or [])]:
        if not q.get("gold") or q.get("context"):
            continue
        try:
            v = np.asarray(embedder.vector("query", q["text"]), dtype=np.float32)
        except KeyError:
            continue  # the recorded file holds only what recall asked
        if v.size != matrix.shape[1]:
            continue
        sims = matrix @ (v / (np.linalg.norm(v) or 1.0))
        order = np.argsort(-sims)
        rank_of = np.empty(len(order), dtype=np.int64)
        rank_of[order] = np.arange(1, len(order) + 1)
        wanted = [place[refs[alt]] for item in q["gold"] for alt in str(item).split("|")
                  if alt in refs and refs[alt] in place]
        if wanted:
            ranks[q["id"]] = int(min(rank_of[i] for i in wanted))
    return ranks


def _main_set(embedder: Any = None) -> dict[str, Any]:
    """The retrieval benchmark (both sets) and each question in a small store;
    and each question's answer ranked by meaning alone in the full store."""
    from kazma_core.memory import benchmark

    data = benchmark.load_dataset()
    texts = {q["id"]: q["text"] for q in [*data["questions"], *(data.get("second") or [])]}
    ranks: dict[str, int] = {}
    seeded = benchmark._seeded_store

    @contextlib.contextmanager
    def measured(dataset: dict[str, Any]) -> Iterator[Any]:
        with seeded(dataset) as (conn, refs, covers):
            yield conn, refs, covers
            if embedder is not None and len(dataset.get("sessions") or ()) == len(data["sessions"]):
                ranks.update(_meaning_ranks(conn, refs, data, embedder))

    with mock.patch.object(benchmark, "_seeded_store", measured):
        report = benchmark.run_benchmark(data, keep_results=True)
    meaning = {}
    for script in ("en", "ar"):
        got = [r for qid, r in ranks.items() if bool(_ARABIC.search(texts.get(qid, ""))) == (script == "ar")]
        meaning[script] = {"questions": len(got), "top1": _rate(sum(1 for r in got if r == 1), len(got)),
                           "top5": _rate(sum(1 for r in got if r <= 5), len(got)),
                           "mrr": round(statistics.fmean(1 / r for r in got), 4) if got else 0.0}
    small = benchmark.run_small_store_benchmark()
    by_script: dict[str, Any] = {}
    for script in ("en", "ar"):
        rows = [r for r in benchmark._all_results(report)
                if bool(_ARABIC.search(texts.get(r["id"], ""))) == (script == "ar")]
        answerable = [r for r in rows if "rr" in r]
        abstain = [r for r in rows if r["category"] == "abstain"]
        by_script[script] = {
            "answerable": len(answerable), "hit": _rate(sum(1 for r in answerable if r["hit"]), len(answerable)),
            "mrr": round(statistics.fmean(r["rr"] for r in answerable), 4) if answerable else 0.0,
            "precision": round(statistics.fmean(r["precision"] for r in answerable), 4) if answerable else 0.0,
            "abstain": len(abstain), "abstained": _rate(sum(1 for r in abstain if r["hit"]), len(abstain))}
    return {"overall": {k: report["overall"][k] for k in ("questions", "hit_rate", "mrr", "precision")},
            "second": {k: report["second"]["overall"][k] for k in ("questions", "hit_rate", "mrr", "precision")},
            "gated": benchmark.gated_scores(report), "by_script": by_script, "small": small["overall"],
            "meaning": meaning, "meaning_ranks": ranks,
            "questions": {str(r["id"]): {"hit": r["hit"], "rr": r.get("rr"), "precision": r.get("precision")}
                          for r in benchmark._all_results(report)}}


def _speakers_set() -> dict[str, Any]:
    """The speakers case set (a shared space), as its lock asks it."""
    from kazma_core.memory import benchmark

    cases = benchmark.load_speakers()
    lang = {q["id"]: q.get("lang") for q in cases["questions"]}
    report = benchmark.run_speaker_benchmark(keep_results=True)
    by_lang: dict[str, Any] = {}
    for way in sorted({str(v) for v in lang.values()}):
        rows = [r for r in report["results"] if str(lang.get(r["id"])) == way]
        answerable = [r for r in rows if "rr" in r]
        by_lang[way] = {"questions": len(rows),
                        "hit": _rate(sum(1 for r in answerable if r.get("hit")), len(answerable)),
                        "mrr": round(statistics.fmean(r["rr"] for r in answerable), 4) if answerable else 0.0,
                        "misattributed": sum(int(r.get("misattributed") or 0) for r in rows)}
    return {"scores": benchmark.speaker_scores(report), "by_lang": by_lang}


def _fact_languages_set() -> dict[str, Any]:
    """Facts told in English and Arabic, asked in each way (finding 10)."""
    from kazma_core.memory import benchmark

    rows = benchmark.run_fact_languages()
    out: dict[str, Any] = {}
    for way in sorted({r["asked"] for r in rows}):
        asked = [r for r in rows if r["asked"] == way and r["want"]]
        other = [r for r in rows if r["asked"] == way and not r["want"]]
        found = [r for r in asked if r["want"] in r["shown"]]
        out[way] = {"asked": len(asked), "found": len(found),
                    "precision": round(statistics.fmean(1 / len(r["shown"]) for r in found), 4) if found else 0.0,
                    "other": len(other), "other_shown": sum(1 for r in other if r["shown"])}
    return {"by_way": out, "rows": rows}


@contextlib.contextmanager
def _asked_calls(calls: list[dict[str, Any]], embedder: Any) -> Iterator[None]:
    """Every ``benchmark_kinds._ask`` call, recorded in order: how many facts
    recall showed, and the store's current facts by cosine with the question
    (meaning alone: no words, no threshold)."""
    import numpy as np
    from kazma_core.memory import benchmark_kinds
    from kazma_core.memory.benchmark import BENCH_TENANT
    from kazma_core.memory.vector_engine import BELIEF_ACTIVE_SQL

    original = benchmark_kinds._ask

    def ask(conn: Any, question: str, **kw: Any) -> Any:
        result = original(conn, question, **kw)
        q = np.asarray(embedder.vector("query", question), dtype=np.float32)
        ranked = []
        for row in conn.execute(f"SELECT subject, predicate, object, embedding FROM beliefs "  # noqa: S608  # nosec B608 - a fixed predicate
                                f"WHERE tenant_id = ? AND {BELIEF_ACTIVE_SQL}", (BENCH_TENANT,)):
            blob = row["embedding"]
            if not blob or len(blob) != q.size * 4:
                continue
            v = np.frombuffer(bytes(blob), dtype="<f4")
            cos = float(v @ q / ((np.linalg.norm(v) * np.linalg.norm(q)) or 1.0))
            ranked.append((cos, f"{row['subject']} {row['predicate']} {row['object']}"))
        ranked.sort(key=lambda x: -x[0])
        calls.append({"question": question, "shown": len(result.beliefs), "ranked": ranked})
        return result

    with mock.patch.object(benchmark_kinds, "_ask", ask):
        yield


def _fact_kinds_set(embedder: Any) -> dict[str, Any]:
    """Facts as the deep pass names them, asked three ways; lists."""
    from kazma_core.memory import benchmark_kinds

    calls: list[dict[str, Any]] = []
    with _asked_calls(calls, embedder):
        rows = benchmark_kinds.run_fact_kinds()
    lists, narrow = benchmark_kinds.run_lists(), benchmark_kinds.run_narrow_lists()
    out: dict[str, Any] = {}
    for way in ("en", "gulf", "msa"):
        asked = [(r, c) for r, c in zip(rows, calls, strict=True) if r["asked"] == way and "want" in r]
        other = [r for r in rows if r["asked"] == way and "never" in r]
        found = [(r, c) for r, c in asked if r["found"]]
        ways_lists = [r for r in lists if r["asked"] == way]
        ways_narrow = [r for r in narrow if r["asked"] == way]
        out[way] = {"asked": len(asked), "found": len(found),
                    "precision": round(statistics.fmean(1 / max(1, c["shown"]) for _r, c in found), 4) if found else 0.0,
                    "other": len(other), "other_wrong": sum(1 for r in other if r["never"] in r["shown"]),
                    "list_entries": sum(r["of"] for r in ways_lists),
                    "list_shown": sum(min(r["shown"], r["of"]) for r in ways_lists),
                    "narrow_entries": sum(r["of"] for r in ways_narrow),
                    "narrow_own": sum(r["own"] for r in ways_narrow),
                    "narrow_other": sum(r["other"] for r in ways_narrow)}
    return {"by_way": out}


def _told_values() -> dict[tuple[str, str], str]:
    """(language told, question) -> the value the told run looks for."""
    from kazma_core.memory import benchmark_kinds as bk

    out: dict[tuple[str, str], str] = {}
    for kind in bk.TOLD:
        questions = [q for asked in kind["asked"].values() for q in asked]
        questions += [q for asked in bk.TOLD_ASKED_ALSO.get(kind["name"], {}).values() for q in asked]
        questions += [q for _way, q in bk._other_sense(kind)]
        for told in ("en", "ar"):
            for q in questions:
                out.setdefault((told, q), kind["told"][told][1])
    return out


def _told_summary(rows: list[dict[str, Any]], calls: list[dict[str, Any]]) -> dict[str, Any]:
    """The told run by way and form, as W6 step 3's analysis summarised it,
    with precision and the rank by meaning alone."""
    values = _told_values()
    lost: Counter[tuple[str, str]] = Counter()
    of: Counter[tuple[str, str]] = Counter()
    for r in rows:
        if r["form"] != "other":
            of[r["asked"], r["form"]] += 1
            lost[r["asked"], r["form"]] += 0 if r["found"] else 1
    shown = {f"{w}/{z}": [sum(1 for r in rows if r["form"] == "other" and r["asked"] == w and r["size"] == z
                              and r["shown"]),
                          sum(1 for r in rows if r["form"] == "other" and r["asked"] == w and r["size"] == z)]
             for w in ("en", "gulf", "msa") for z in (5, 30)}
    by_way: dict[str, Any] = {}
    for way in ("en", "gulf", "msa"):
        pairs = [(r, c) for r, c in zip(rows, calls, strict=True)
                 if r["asked"] == way and r["form"] in ("mine", "thing")]
        found = [(r, c) for r, c in pairs if r["found"]]
        ranks: dict[int, list[int]] = {5: [], 30: []}
        for r, c in pairs:
            if r["size"] not in ranks:
                continue
            value = values.get((r["told"], r["question"]))
            place = next((i + 1 for i, (_cos, text) in enumerate(c["ranked"]) if value and value in text), None)
            ranks[r["size"]].append(place or 999)
        by_way[way] = {
            "asked": len(pairs), "found": len(found),
            "precision": round(statistics.fmean(1 / max(1, c["shown"]) for _r, c in found), 4) if found else 0.0,
            **{f"meaning_top1_{z}": _rate(sum(1 for p in ranks[z] if p == 1), len(ranks[z])) for z in ranks},
            **{f"meaning_mrr_{z}": round(statistics.fmean(1 / p for p in ranks[z]), 4) if ranks[z] else 0.0
               for z in ranks}}
    by_size = {f"{w}/{z}": [sum(1 for r in rows if r["asked"] == w and r["size"] == z
                                and r["form"] in ("mine", "thing") and not r["found"]),
                            sum(1 for r in rows if r["asked"] == w and r["size"] == z and r["form"] in ("mine", "thing"))]
               for w in ("en", "gulf", "msa") for z in sorted({r["size"] for r in rows})}
    return {"lost": {f"{w}/{f}": [lost[w, f], of[w, f]] for (w, f) in sorted(of)}, "lost_by_size": by_size,
            "other_shown": shown, "by_way": by_way}


def _told_set(embedder: Any) -> dict[str, Any]:
    """The told-and-asked run (W6 step 3), with the word tables as they are
    (``now``) and taken away (``meaning_alone``, step 3's control)."""
    from kazma_core.memory import benchmark_kinds, fact_names

    out: dict[str, Any] = {}
    for variant in ("now", "meaning_alone"):
        off = {} if variant == "now" else {
            "asked_words": lambda _p: "", "kinds_asked": lambda _t: (),
            "kinds_said_of_the_user": lambda _q, _t=frozenset(): ()}
        calls: list[dict[str, Any]] = []
        with mock.patch.multiple(fact_names, **off) if off else contextlib.nullcontext(), \
                _asked_calls(calls, embedder):
            rows = benchmark_kinds.run_fact_languages_kinds()
        out[variant] = _told_summary(rows, calls)
        out[variant]["missed"] = [{k: r[k] for k in ("told", "size", "asked", "form", "question")}
                                  for r in rows if r["form"] != "other" and not r["found"]]
    return out


def _held_set() -> dict[str, Any]:
    """Held pairs (W6 step 1): the fact a turn changes is shown to the deep
    pass, and closed."""
    from kazma_core.memory import benchmark_held

    rows, crowds = benchmark_held.run_held_pairs(), benchmark_held.run_held_crowds()
    by_way = {way: {"pairs": len(of), "shown": sum(1 for r in of if r["shown"]),
                    "closed": sum(1 for r in of if r["closed"]),
                    "unrelated": sum(len(r["unrelated"]) for r in of)}
              for way in ("en", "gulf", "msa") for of in [[r for r in rows if r["dialect"] == way]]}
    crowd = {way: [sum(1 for r in of if r["shown"]), len(of)]
             for way in ("en", "gulf", "msa") for of in [[r for r in crowds if r["dialect"] == way]]}
    return {"by_way": by_way, "crowds": crowd}


#: Each set: the recorded file(s) its gate replays, and how it is asked.
SETS: dict[str, tuple[tuple[str, ...], Callable[[Any], dict[str, Any]]]] = {
    "main": (("vectors.npz",), _main_set),
    "speakers": (("vectors.npz", "speakers_vectors.npz"), lambda _e: _speakers_set()),
    "fact_languages": (("fact_languages_vectors.npz",), lambda _e: _fact_languages_set()),
    "fact_kinds": (("fact_kinds_vectors.npz",), _fact_kinds_set),
    "fact_languages_kinds": (("fact_languages_kinds_vectors.npz",), _told_set),
    "held_pairs": (("held_pairs_vectors.npz",), lambda _e: _held_set()),
}


def _recorded(files: tuple[str, ...]) -> Any:
    from kazma_core.memory import benchmark

    paths = [FIXTURES / f for f in files]
    return benchmark.ReplayEmbedder(paths[0]) if len(paths) == 1 else benchmark.SpeakerReplay(*paths)


def _git_head() -> str:
    try:
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def cmd_texts(out: Path) -> int:
    """Run every set on its recorded vectors; keep its texts and its results."""
    tracker = RoleTracker()
    texts: dict[str, dict[str, list[str]]] = {}
    results: dict[str, Any] = {}
    recorded: dict[str, list[float]] = {}
    for name, (files, run) in SETS.items():
        started = time.perf_counter()
        collector = Collector(_recorded(files), tracker)
        with embedding(collector, collector.model, tracker):
            results[name] = run(collector)
        texts[name] = {role: sorted(seen) for role, seen in collector.seen.items()}
        for key, vec in collector.table.items():
            recorded.setdefault(key, vec)
        print(f"{name}: {len(texts[name]['query'])} questions, {len(texts[name]['passage'])} stored texts, "
              f"{time.perf_counter() - started:.0f} s", flush=True)
    out.mkdir(parents=True, exist_ok=True)
    (out / "texts.json").write_text(json.dumps({"commit": _git_head(), "sets": texts}, ensure_ascii=False),
                                    encoding="utf-8", newline="\n")
    _write_result(out, "recorded", {"model": "BAAI/bge-m3 (recorded fixtures)", "sets": results})
    # bge-m3's recorded vectors, kept as a model's: the reference the
    # calibration reads (a fresh bge-m3 reproduces them exactly, 2026-11).
    reference = out / slug(REFERENCE)
    if not (reference / "vectors.npz").is_file():
        reference.mkdir(parents=True, exist_ok=True)
        _save(reference / "vectors.npz", REFERENCE, recorded)
    return 0


def _write_result(out: Path, name: str, data: dict[str, Any]) -> None:
    (out / "results").mkdir(parents=True, exist_ok=True)
    (out / "results" / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str),
                                                  encoding="utf-8", newline="\n")


# ── One model: load, cost, vectors ─────────────────────────────────────────


def _peak_ram_bytes() -> int:
    import psutil

    info = psutil.Process().memory_info()
    return int(getattr(info, "peak_wset", 0) or getattr(info, "rss", 0))


def _folder_bytes(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


#: What must stay free on the machine after a model is loaded: the live
#: install shares it and alerts at 90 % of RAM in use. Qwen3-Embedding-4B in
#: float32 (17.5 GB) raised that alert to 95 % on 2026-11-26 while other
#: sessions ran tests, and with 6 GB kept free use still reached 90 % at
#: 23:24 UTC; since then a load must leave the machine under 80 % in use.
KEEP_FREE_BYTES = 6 * 1024**3
MAX_USED_SHARE = 0.80
#: Working memory beyond the weights: activations, tokenizer, the runtime.
#: Importing torch and sentence-transformers alone holds 0.46 GB on this
#: machine (2026-12-01); a batch's activations come on top.
_RUNTIME_BYTES = int(1.0 * 1024**3)


def ram_needed(path: Path, dtype: str) -> int:
    """About how much RAM loading the weights in *path* as *dtype* takes:
    their size on disk, scaled from the dtype they are stored in."""
    stored = "float32"
    config = path / "config.json"
    if config.is_file():
        data = json.loads(config.read_text(encoding="utf-8"))
        stored = str(data.get("torch_dtype") or data.get("dtype") or "float32")
    width = {"float32": 4, "bfloat16": 2, "float16": 2}
    weights = sum(p.stat().st_size for p in path.rglob("*") if p.suffix in (".safetensors", ".bin"))
    return int(weights * width.get(dtype, 4) / width.get(stored, 4)) + _RUNTIME_BYTES


def check_free_ram(needed: int) -> None:
    """Refuse to load when the machine would keep less than
    :data:`KEEP_FREE_BYTES` free, or be more than :data:`MAX_USED_SHARE` in use."""
    import psutil

    memory = psutil.virtual_memory()
    keep = max(KEEP_FREE_BYTES, int(memory.total * (1 - MAX_USED_SHARE)))
    if memory.available - needed < keep:
        raise SystemExit(f"doesn't fit beside live: {needed / 1e9:.1f} GB needed, {memory.available / 1e9:.1f} GB "
                         f"free, and {keep / 1e9:.1f} GB must stay free (under {MAX_USED_SHARE:.0%} in use)")


class GgufModel:
    """A GGUF embedding model run by llama.cpp, answering ``encode`` as a
    SentenceTransformer does (the arguments this script passes)."""

    def __init__(self, path: Path, threads: int, *, context: int = 4096) -> None:
        from llama_cpp import LLAMA_POOLING_TYPE_LAST, Llama

        self._llm = Llama(model_path=str(path), embedding=True, pooling_type=LLAMA_POOLING_TYPE_LAST,
                          n_ctx=context, n_batch=context, n_ubatch=context, n_threads=threads,
                          n_threads_batch=threads, verbose=False)
        self.max_seq_length = context

    def get_sentence_embedding_dimension(self) -> int:
        return int(self._llm.n_embd())

    def encode(self, texts: list[str], *, prompt: str | None = None, batch_size: int = 16,
               normalize_embeddings: bool = True, **_ignored: Any) -> Any:
        import numpy as np

        out: list[list[float]] = []
        for start in range(0, len(texts), batch_size):
            chunk = [(prompt or "") + t for t in texts[start:start + batch_size]]
            out.extend(self._llm.embed(chunk, normalize=normalize_embeddings))
        return np.asarray(out, dtype=np.float32)


def _load_gguf(model: str, threads: int) -> tuple[Any, dict[str, Any]]:
    from huggingface_hub import hf_hub_download

    spec = MODELS[model]
    started = time.perf_counter()
    path = Path(hf_hub_download(spec.get("repo", model), spec["file"], revision=spec["revision"]))
    fetched = time.perf_counter() - started
    check_free_ram(path.stat().st_size + _RUNTIME_BYTES)
    before = _peak_ram_bytes()
    started = time.perf_counter()
    llm = GgufModel(path, threads)
    return llm, {"snapshot": str(path), "disk_bytes": path.stat().st_size, "fetch_s": round(fetched, 1),
                 "load_s": round(time.perf_counter() - started, 1), "ram_before_load": before,
                 "dim": llm.get_sentence_embedding_dimension(), "dtype": spec["dtype"], "threads": threads,
                 "max_seq_length": llm.max_seq_length, "runtime": spec["runtime"]}


def load_model(model: str, threads: int) -> tuple[Any, dict[str, Any]]:
    """The model, from its pinned commit, on the CPU, and what loading took;
    refused when the machine would keep less than 6 GB free."""
    if MODELS[model].get("runtime") == "llama.cpp":
        return _load_gguf(model, threads)
    import torch
    from huggingface_hub import snapshot_download
    from sentence_transformers import SentenceTransformer

    spec = MODELS[model]
    torch.set_num_threads(threads)
    started = time.perf_counter()
    path = Path(snapshot_download(spec.get("repo", model), revision=spec["revision"],
                                  allow_patterns=[*spec["weights"], *_SIDE_FILES]))
    fetched = time.perf_counter() - started
    check_free_ram(ram_needed(path, spec["dtype"]))
    before = _peak_ram_bytes()
    started = time.perf_counter()
    # The snapshot is the pinned commit's; the revision is named all the same
    # (tests/test_embedding_model_pinned.py).
    st = SentenceTransformer(str(path), revision=spec["revision"], device="cpu", trust_remote_code=False,
                             model_kwargs={"dtype": getattr(torch, spec["dtype"])})
    dim = getattr(st, "get_embedding_dimension", None) or st.get_sentence_embedding_dimension
    return st, {"snapshot": str(path), "disk_bytes": _folder_bytes(path), "fetch_s": round(fetched, 1),
                "load_s": round(time.perf_counter() - started, 1), "ram_before_load": before,
                "dim": int(dim() or 0), "dtype": spec["dtype"],
                "threads": threads, "max_seq_length": int(st.max_seq_length or 0)}


def _encode(st: Any, texts: list[str], prompt: str, *, batch_size: int = 16) -> Any:
    return st.encode(texts, prompt=prompt or None, batch_size=batch_size, normalize_embeddings=True,
                     convert_to_numpy=True, show_progress_bar=False)


def _timed(work: Callable[[], Any], times: int) -> tuple[float, float]:
    """The median wall seconds and median process CPU seconds of *work*: on a
    machine other work shares, the CPU seconds are what the model costs."""
    wall, cpu = [], []
    for _ in range(times):
        w, c = time.perf_counter(), time.process_time()
        work()
        wall.append(time.perf_counter() - w)
        cpu.append(time.process_time() - c)
    return statistics.median(wall), statistics.median(cpu)


def measure_cost(st: Any, model: str, passages: list[str]) -> dict[str, Any]:
    """One short question at a time (median of 30, after 3 to warm), a batch
    of 32 stored texts (median of 5), wall and CPU time, the machine's load
    just before, and the peak RAM so far."""
    import psutil

    spec = MODELS[model]
    busy = psutil.cpu_percent(interval=1.0)
    for text in _SHORT[:3]:
        _encode(st, [text], spec["query"])
    turn = iter(range(10_000))
    single_wall, single_cpu = _timed(lambda: _encode(st, [_SHORT[next(turn) % len(_SHORT)]], spec["query"]), 30)
    ordered = sorted(passages, key=lambda t: hashlib.sha256(t.encode()).hexdigest())
    batch = [t for t in ordered if 40 <= len(t) <= 600][:32]
    batch_wall, batch_cpu = _timed(lambda: _encode(st, batch, spec["passage"], batch_size=32), 5)
    # The rebuild's own path: one stored text at a time (reembed._reencode_row
    # encodes a row, writes it, then the next), 200 of the benchmark's stored
    # texts as they come, scaled to a thousand.
    rows = [t for t in ordered if t.strip()][:200]
    wall, cpu = time.perf_counter(), time.process_time()
    for text in rows:
        _encode(st, [text], spec["passage"])
    one_by_one_wall, one_by_one_cpu = time.perf_counter() - wall, time.process_time() - cpu
    return {"single_ms_median": round(single_wall * 1000, 1), "single_cpu_ms_median": round(single_cpu * 1000, 1),
            "batch32_s_median": round(batch_wall, 2), "batch32_cpu_s_median": round(batch_cpu, 2),
            "batch32_chars": sum(len(t) for t in batch),
            "rebuild_s_per_1000": round(one_by_one_wall * 1000 / max(1, len(rows)), 1),
            "rebuild_cpu_s_per_1000": round(one_by_one_cpu * 1000 / max(1, len(rows)), 1),
            "rebuild_chars_mean": round(statistics.fmean(len(t) for t in rows), 1) if rows else 0.0,
            "machine_busy_pct": busy,
            "machine_busy_after_pct": psutil.cpu_percent(interval=1.0), "peak_ram_bytes": _peak_ram_bytes(),
            "rss_bytes": int(psutil.Process().memory_info().rss)}


def cmd_cost(out: Path, model: str, threads: int) -> int:
    """Measure *model*'s cost alone, in a fresh process (no download, no bulk
    embedding before it): kept as ``probe`` in its cost file."""
    sets = json.loads((out / "texts.json").read_text(encoding="utf-8"))["sets"]
    passages = sorted({t for s in sets.values() for t in s["passage"]})
    st, loaded = load_model(model, threads)
    probe = {"load_s": loaded["load_s"], "ram_before_load": loaded["ram_before_load"], "threads": threads,
             **measure_cost(st, model, passages)}
    path = out / slug(model) / "cost.json"
    cost = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"model": model}
    for key in ("dim", "dtype", "disk_bytes"):
        cost.setdefault(key, loaded[key])
    cost.setdefault("revision", MODELS[model]["revision"])
    cost.setdefault("probes", []).append(probe)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cost, indent=1), encoding="utf-8", newline="\n")
    print(json.dumps(probe), flush=True)
    return 0


def cmd_download(out: Path, model: str) -> int:
    """What Kazma's own install puts on disk for *model*: the product's
    ``embedder.download_local_model`` (the call ``kazma setup install``
    makes) into the empty cache ``--hf-home`` names, then that folder's size.
    It loads the model as the server does, so the RAM check comes first."""
    from kazma_core.memory import embedder

    hf_home = Path(os.environ.get("HF_HOME") or "")
    if not str(hf_home) or any(hf_home.glob("hub/models--*")):
        raise SystemExit("--hf-home must name an empty cache of this download's own")
    path = out / slug(model) / "cost.json"
    cost = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"model": model}
    peak = max((p.get("peak_ram_bytes", 0) for p in cost.get("probes") or [cost]), default=0)
    check_free_ram(int(peak or 4 * 1024**3))
    started = time.perf_counter()
    embedder.download_local_model(model)
    # transformers fetches a repository's safetensors conversion (a pull
    # request's ref, refs/pr/N) in a thread of its own when the pinned commit
    # has only pytorch_model.bin: bge-m3's install put 4.6 GB on disk, not
    # 2.3 (2026-12-01). The size is read once every such thread has ended.
    for thread in threading.enumerate():
        if thread is not threading.current_thread() and not thread.daemon:
            thread.join(timeout=900)
    refs = sorted(str(p.relative_to(hf_home)) for p in hf_home.glob("hub/models--*/refs/**/*") if p.is_file())
    cost["install_download"] = {"disk_bytes": _folder_bytes(hf_home), "s": round(time.perf_counter() - started, 1),
                                "revision": embedder._model_revision(model), "refs": refs}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cost, indent=1), encoding="utf-8", newline="\n")
    print(json.dumps(cost["install_download"]), flush=True)
    return 0


def _save(path: Path, model: str, table: dict[str, Any]) -> None:
    """*table* (key -> float vector), one byte a number as the fixtures keep it."""
    import numpy as np

    keys = sorted(table)
    vecs = np.asarray([table[k] for k in keys], dtype=np.float32)
    scale = np.maximum(np.abs(vecs).max(axis=1), 1e-12) / 127.0
    quant = np.clip(np.rint(vecs / scale[:, None]), -127, 127).astype(np.int8)
    np.savez_compressed(path, keys=np.asarray(keys), vecs=quant, scale=scale.astype(np.float32),
                        model=np.asarray(model))


def cmd_embed(out: Path, model: str, threads: int) -> int:
    """Embed every set's texts with *model*; write its vectors and its cost."""
    sets = json.loads((out / "texts.json").read_text(encoding="utf-8"))["sets"]
    queries = sorted({t for s in sets.values() for t in s["query"]})
    passages = sorted({t for s in sets.values() for t in s["passage"]})
    st, cost = load_model(model, threads)
    cost.update(measure_cost(st, model, passages))
    print(json.dumps(cost), flush=True)
    spec = MODELS[model]
    table: dict[str, Any] = {}
    started = time.perf_counter()
    jobs = [("passage", passages, spec["passage"]), ("query", queries, spec["query"])]
    if spec["query"]:
        jobs.append(("query-plain", queries, ""))
    for role, texts, prompt in jobs:
        for text, vec in zip(texts, _encode(st, texts, prompt), strict=True):
            table[_key(role, text)] = vec
        print(f"{role}: {len(texts)} texts, {time.perf_counter() - started:.0f} s", flush=True)
    cost["bulk"] = {"texts": len(passages) + len(queries), "chars": sum(map(len, passages)) + sum(map(len, queries)),
                    "s": round(time.perf_counter() - started, 1)}
    cost["peak_ram_bytes_bulk"] = _peak_ram_bytes()
    folder = out / slug(model)
    folder.mkdir(parents=True, exist_ok=True)
    _save(folder / "vectors.npz", model, table)
    (folder / "cost.json").write_text(json.dumps({"model": model, "revision": spec["revision"], **cost}, indent=1),
                                      encoding="utf-8", newline="\n")
    print(f"{folder}: {len(table)} vectors", flush=True)
    return 0


#: The model recall's thresholds were chosen with (``embedder.DEFAULT_MODEL``).
REFERENCE = "BAAI/bge-m3"


def background_level(out: Path, model: str, *, plain_queries: bool = False) -> float:
    """What unrelated memories reach for a question with *model*: as recall
    estimates it (the mean of meaning ranks 4-15, ``recall._question_background``),
    for each of the retrieval benchmark's questions against its stored texts;
    the median over the questions."""
    import numpy as np

    sets = json.loads((out / "texts.json").read_text(encoding="utf-8"))["sets"]["main"]
    vectors = ModelVectors(out / slug(model) / "vectors.npz", RoleTracker(), plain_queries=plain_queries)

    def unit(role: str, texts: list[str]) -> Any:
        m = np.asarray([vectors.vector(role, t) for t in texts], dtype=np.float32)
        return m / np.linalg.norm(m, axis=1, keepdims=True)

    sims = unit("query", sets["query"]) @ unit("passage", sets["passage"]).T
    sims = -np.sort(-sims, axis=1)
    return float(np.median(sims[:, 3:15].mean(axis=1)))


def calibration(out: Path, model: str, *, plain_queries: bool = False) -> dict[str, float]:
    """The map c -> a*c + (1 - a) that puts *model*'s background where
    bge-m3's is: one number from its own vectors, chosen before any question
    is scored. Recall's floors, gaps and priors were measured on bge-m3's
    scale; a model whose unrelated memories sit elsewhere is otherwise
    judged on a scale not its own."""
    own = background_level(out, model, plain_queries=plain_queries)
    ref = background_level(out, REFERENCE)
    return {"background": round(own, 4), "reference_background": round(ref, 4), "a": round((1 - ref) / (1 - own), 4)}


#: Recall's values added to or compared with a similarity's lift (divided by
#: a), and its levels of similarity itself (mapped back through the map).
_LIFT_VALUES = ("_COVERAGE_WEIGHT", "_EVIDENCE_FLOOR", "_EVIDENCE_STRONG", "_EVIDENCE_GAP", "_RECENCY_WEIGHT",
                "_BELIEF_COVERAGE_WEIGHT", "_BELIEF_FLOOR", "_BELIEF_STRONG", "_BELIEF_GAP", "_BELIEF_RECENCY_WEIGHT",
                "_BELIEF_STANDING_WEIGHT", "_SUMMARY_COVERAGE_WEIGHT", "_SUMMARY_FLOOR", "_SUMMARY_STRONG",
                "_SUMMARY_GAP", "_SUMMARY_RECENCY_WEIGHT")
_LEVELS = ("_BACKGROUND_PRIOR", "_SUMMARY_BACKGROUND_PRIOR")


@contextlib.contextmanager
def recall_on_scale(a: float) -> Iterator[None]:
    """Recall's evidence values moved to a model's own scale: deciding on the
    model's similarities with these is deciding on a*c + (1 - a) with
    today's. Recall's evidence ranker only: a write's own similarity rules
    stay bge-m3's (the vector squeeze, used where a <= 1, moves those too)."""
    from kazma_core.memory import recall

    moved: dict[str, Any] = {n: getattr(recall, n) / a for n in _LIFT_VALUES}
    moved.update({n: (getattr(recall, n) - (1 - a)) / a for n in _LEVELS})
    moved["_TAIL_OFFSET"] = {k: v / a for k, v in recall._TAIL_OFFSET.items()}
    with mock.patch.multiple(recall, **moved):
        yield


def cmd_run(out: Path, model: str, threads: int, plain_queries: bool, calibrated: bool = False,
            by_values: bool = False, product: bool = False) -> int:
    """Ask every set with *model*'s vectors (*calibrated*: on bge-m3's scale,
    and named bge-m3, so the values recall keeps for bge-m3 apply; by
    squeezing the vectors where a <= 1, else -- or with *by_values* -- by
    moving recall's values to the model's scale). *product*: as Kazma's own
    embedder runs the model (``embedder.MODEL_PROFILES``): named as itself,
    so recall keeps nothing it holds for bge-m3 alone, and its vectors
    squeezed onto bge-m3's scale where a <= 1, the one move an embedder can
    make on its own; a model whose scale is narrower runs as it is."""
    tracker = RoleTracker()
    loaded: dict[str, Any] = {}

    def live(role: str, text: str) -> list[float]:
        if "st" not in loaded:
            loaded["st"] = load_model(model, threads)[0]
        prompt = "" if role == "query-plain" else MODELS[model][role]
        return _encode(loaded["st"], [text], prompt)[0].tolist()

    scale: dict[str, Any] | None = (calibration(out, model, plain_queries=plain_queries)
                                    if calibrated or product else None)
    squeeze = values = None
    if scale is not None and product:
        if scale["a"] <= 1.0:
            squeeze, scale["by"] = scale["a"], "vector squeeze, in the embedder"
        else:
            scale["by"] = "none: only recall's values could move a narrower scale"
        print(json.dumps(scale), flush=True)
    elif scale is not None:
        if scale["a"] <= 1.0 and not by_values:
            squeeze, scale["by"] = scale["a"], "vector squeeze"
        else:
            values, scale["by"] = scale["a"], "recall's values"
        print(json.dumps(scale), flush=True)
    vectors = ModelVectors(out / slug(model) / "vectors.npz", tracker, plain_queries=plain_queries, live=live,
                           squeeze=squeeze)
    results: dict[str, Any] = {}
    for name, (_files, run) in SETS.items():
        started = time.perf_counter()
        with embedding(vectors, REFERENCE if calibrated and not product else model, tracker), \
                recall_on_scale(values) if values else contextlib.nullcontext():
            results[name] = run(vectors)
        print(f"{name}: {time.perf_counter() - started:.0f} s, {len(vectors.late)} texts embedded late so far",
              flush=True)
    name = (slug(model) + ("-plain" if plain_queries else "") + ("-product" if product else "")
            + ("-calibrated" if calibrated and not product else "") + ("-values" if by_values else ""))
    _write_result(out, name, {"model": model, "plain_queries": plain_queries, "product": product,
                              "calibration": scale,
                              "late": len(vectors.late), "sets": results})
    return 0


# ── Thresholds outside recall (2026-12 review) ────────────────────────────

#: The three similarity values outside recall that were set on bge-m3's
#: scale, in bge-m3's units: a topic shift at this cosine distance or more
#: (``agent/topic_drift._DEFAULT_THRESHOLD``), an entity merged below this L2
#: distance of unit vectors (``entity_resolution``'s
#: ``entity_vector_merge_threshold``), and the roll-ups' project bar floor
#: (``topic_rollups.PROJECT_BAR_FLOOR``).
_DRIFT_DISTANCE = 0.55
_MERGE_L2 = 0.12
_ROLLUP_FLOOR = 0.65


def _unit_rows(vectors: Any, texts: list[str]) -> tuple[list[str], Any]:
    """The texts *vectors* holds as stored texts, and their unit vectors."""
    import numpy as np

    kept, rows = [], []
    for text in texts:
        try:
            v = np.asarray(vectors.vector("passage", text), dtype=np.float64)
        except KeyError:
            continue
        kept.append(text)
        rows.append(v / (np.linalg.norm(v) or 1.0))
    return kept, (np.stack(rows) if rows else np.zeros((0, 1)))


def _drift(st: Any, scale: float, match_rate: float | None = None) -> dict[str, Any]:
    """Topic shifts as a turn asks for them (``turn_input``: the user's new
    message against the last substantive one), on the retrieval benchmark's
    own sessions: the previous message of the same session (one topic: a
    shift there is a false one) and the first message of a session far
    apart in the list (another topic: a shift there is caught), English and
    Arabic apart, through the product's own gates (length, check-ins, a
    content word); at bge-m3's distance and at that distance on the model's
    scale (divided by *scale*). The messages are embedded by the model.

    With *match_rate* (bge-m3's share of all these pairs at its distance):
    the distance at which this model flags the same share (``fitted``), and
    each set at it. The similarity scale reads unrelated memories; these
    pairs sit elsewhere on the model's scale, so one number over-corrects
    the drift distance (the 7c0449138 review, Low 1: medians 0.29 against
    0.64, a ratio near 2.2, not 2.6)."""
    import numpy as np
    from kazma_core.agent import topic_drift
    from kazma_core.memory import benchmark

    def asked(text: str) -> bool:
        return (len(text.strip()) >= topic_drift._MIN_CHARS and not topic_drift.is_interrogative_checkin(text)
                and topic_drift._has_content_word(text))

    sessions = benchmark.load_dataset()["sessions"]
    users = [[t["user"] for t in s["turns"]] for s in sessions]
    same = [(u[i], u[i - 1]) for u in users for i in range(1, len(u)) if asked(u[i]) and asked(u[i - 1])]
    other = [(users[i][-1], users[(i + 97) % len(users)][0]) for i in range(len(users))
             if asked(users[i][-1]) and asked(users[(i + 97) % len(users)][0])]
    texts = sorted({t for pair in same + other for t in pair})
    vecs = dict(zip(texts, _encode(st, texts, ""), strict=True))
    sets = {}
    for label, pairs in (("same_session", same), ("other_session", other)):
        for way in ("en", "ar"):
            sets[f"{label}/{way}"] = [1.0 - float(np.dot(vecs[a], vecs[b])) for a, b in pairs
                                      if bool(_ARABIC.search(a + b)) == (way == "ar")]
    pooled = [d for dists in sets.values() for d in dists]
    fitted = None
    if match_rate is not None and pooled:
        # The share flagged is the share at or past the distance: its quantile.
        fitted = float(np.quantile(pooled, 1.0 - match_rate))
    out: dict[str, Any] = {"all": {
        "pairs": len(pooled), "median_distance": round(float(np.median(pooled)), 4) if pooled else None,
        "shift_at_bge": _rate(sum(1 for d in pooled if d >= _DRIFT_DISTANCE), len(pooled)),
        "fitted": round(fitted, 4) if fitted is not None else None,
        "drift_scale": round(_DRIFT_DISTANCE / fitted, 4) if fitted else None}}
    for label, dists in sets.items():
        out[label] = {
            "pairs": len(dists),
            "shift_at_bge": _rate(sum(1 for d in dists if d >= _DRIFT_DISTANCE), len(dists)),
            "shift_on_scale": _rate(sum(1 for d in dists if d >= _DRIFT_DISTANCE / scale), len(dists)),
            "shift_at_fitted": (_rate(sum(1 for d in dists if d >= round(fitted, 4)), len(dists))
                                if fitted is not None else None),
            "median_distance": round(float(np.median(dists)), 4) if dists else None}
    return out


def _merges(st: Any, scale: float) -> dict[str, Any]:
    """False entity merges: every pair of two different names among the
    benchmark's short fact values (aliases Kazma's first tier already joins
    left out), at bge-m3's L2 distance and at that distance on the model's
    scale (L2 squared is twice the cosine distance: divided by sqrt(scale)).
    Names are not stored texts: the model is loaded to embed them."""
    import numpy as np
    from kazma_core.memory import benchmark
    from kazma_core.memory.entity_resolution import alias_hash

    facts = benchmark.load_dataset()["facts"]
    names = sorted({str(f["object"]).strip() for f in facts
                    if 0 < len(str(f["object"]).split()) <= 4 and not str(f["object"]).strip().isdigit()})
    vecs = _encode(st, [n.replace("_", " ") for n in names], "")
    pairs = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            if alias_hash(names[i].replace("_", " ")) == alias_hash(names[j].replace("_", " ")):
                continue
            pairs.append((float(np.linalg.norm(vecs[i] - vecs[j])), names[i], names[j]))
    pairs.sort()
    bar_scaled = _MERGE_L2 / scale ** 0.5
    return {"names": len(names), "pairs": len(pairs),
            "merged_at_bge": sum(1 for d, _a, _b in pairs if d < _MERGE_L2),
            "merged_on_scale": sum(1 for d, _a, _b in pairs if d < bar_scaled),
            "closest": [{"l2": round(d, 4), "a": a, "b": b} for d, a, b in pairs[:5]],
            "bar_on_scale": round(bar_scaled, 4)}


def _rollups(vectors: Any, scale: float) -> dict[str, Any]:
    """Project roll-ups on the benchmark's weekly summaries (title and text,
    as they are embedded): the bar from all of them (the 90th percentile of
    their pairs, at least the floor), and from the first 19 (fewer than
    twenty: the bar is the floor alone); whether the half-marathon topic's
    weeks are one group, and how many groups span three weeks."""
    import numpy as np
    from kazma_core.memory import benchmark
    from kazma_core.memory.topic_summaries import _average_linkage

    summaries = sorted(benchmark.load_dataset()["summaries"], key=lambda x: (x["day"], x["id"]))
    texts = [f"{x['title']}\n{x['text']}" for x in summaries]
    kept, mat = _unit_rows(vectors, texts)
    by_text = {t: x for t, x in zip(texts, summaries, strict=True)}
    rows = [by_text[t] for t in kept]
    training = {x["id"] for x in rows if "half marathon" in x["title"].lower()}
    out: dict[str, Any] = {"summaries": len(rows), "training_weeks": len(training)}
    for label, count in (("all", len(rows)), ("first_19", 19)):
        sub, sub_rows = mat[:count], rows[:count]
        sims = (sub @ sub.T)[np.triu_indices(len(sub_rows), 1)]
        p90 = float(np.percentile(sims, 90))
        for floor_label, floor in (("floor_at_bge", _ROLLUP_FLOOR), ("floor_on_scale", 1 - (1 - _ROLLUP_FLOOR) / scale)):
            bar = max(floor, p90) if len(sub_rows) >= 20 else floor
            groups = [[sub_rows[i] for i in idx] for idx in _average_linkage(sub, bar)]
            projects = [g for g in groups if len({x["day"] // 7 for x in g}) >= 3]
            mine = {x["id"] for x in sub_rows if x["id"] in training}
            holding = [len({x["id"] for x in g} & mine) for g in groups]
            # The group holding most training weeks: how many weeks it has,
            # and how many of them are about something else (the 7c0449138
            # review, Low 2: the report's size of that project was not recorded).
            home = max(range(len(groups)), key=lambda i: holding[i]) if groups and mine else None
            out[f"{label}/{floor_label}"] = {
                "bar": round(bar, 4), "p90": round(p90, 4), "groups": len(groups), "projects": len(projects),
                "largest_project": max((len(g) for g in projects), default=0),
                "training_in_one_group": bool(mine) and max(holding, default=0) == len(mine),
                "training_largest_share": round(max(holding, default=0) / len(mine), 3) if mine else None,
                "training_group_size": len(groups[home]) if home is not None else None,
                "training_group_other": (len(groups[home]) - holding[home]) if home is not None else None}
    return out


def cmd_thresholds(out: Path, model: str, threads: int) -> int:
    """The three thresholds outside recall, measured with bge-m3 (its
    recorded vectors; messages and names embedded by loading it) and with *model*, at
    bge-m3's values and at those values on *model*'s scale (its calibration
    a: ``calibration``)."""
    scale = calibration(out, model)["a"]
    result: dict[str, Any] = {"model": model, "scale": scale}
    match = None
    for name, a in ((REFERENCE, 1.0), (model, scale)):
        vectors = ModelVectors(out / slug(name) / "vectors.npz", RoleTracker())
        st = load_model(name, threads)[0]
        drift = _drift(st, a, match)
        match = drift["all"]["shift_at_bge"]  # bge-m3's share, for the model to match
        result[name] = {"drift": drift, "merges": _merges(st, a), "rollups": _rollups(vectors, a)}
        del st
        print(json.dumps({name: result[name]}, ensure_ascii=False)[:2400], flush=True)
    _write_result(out, f"{slug(model)}-thresholds", result)
    return 0


# ── Evidence (score-only, committed) ──────────────────────────────────────

#: The rows the report publishes, in its order: a label and the result file.
_EVIDENCE_RUNS = (
    ("bge-m3", "BAAI__bge-m3"),
    ("granite-97m-r2", "ibm-granite__granite-embedding-97m-multilingual-r2-product"),
    ("granite-107m-r1", "ibm-granite__granite-embedding-107m-multilingual-product"),
    ("e5-small", "intfloat__multilingual-e5-small-product"),
    ("e5-small-query-both", "intfloat__multilingual-e5-small@query-both-product"),
    ("minilm-l12", "sentence-transformers__paraphrase-multilingual-MiniLM-L12-v2-product"),
)


def _summary(r: dict[str, Any]) -> dict[str, Any]:
    """A run's published numbers: scores and counts, no text."""
    sets = r["sets"]
    m, told = sets["main"], sets["fact_languages_kinds"]["now"]
    lost30 = {w: told["lost_by_size"][f"{w}/30"][0] for w in _WAYS}
    return {
        "main": {"set1": m["overall"], "set2": m["second"], "en": m["by_script"]["en"], "ar": m["by_script"]["ar"],
                 "small": m["small"], "meaning": m["meaning"]},
        "told_found": {w: told["by_way"][w]["found"] for w in _WAYS},
        "told_lost_store_30": lost30,
        "other_sense_shown": told["other_shown"],
        "fact_kinds_found": {w: sets["fact_kinds"]["by_way"][w]["found"] for w in _WAYS},
        "lists_shown": {w: sets["fact_kinds"]["by_way"][w]["list_shown"] for w in _WAYS},
        "fact_languages": sets["fact_languages"]["by_way"] and {
            w: {k: v[k] for k in ("asked", "found", "other", "other_shown")}
            for w, v in sets["fact_languages"]["by_way"].items()},
        "held_pairs": sets["held_pairs"]["by_way"],
        "speakers": sets["speakers"]["scores"],
    }


def _quietest(cost: dict[str, Any]) -> dict[str, Any]:
    probes = cost.get("probes") or [cost]
    return min(probes, key=lambda x: x.get("machine_busy_pct", 100.0))


def cmd_evidence(out: Path, dest: Path) -> int:
    """Write the score-only evidence the report publishes into *dest*
    (``docs/audits/evidence/embedder_light_2026-12``): each run's numbers,
    each model's cost (the quietest probe and the install's download),
    LongMemEval's overall and per-type scores, and the thresholds measure.
    No benchmark text, no LongMemEval data: ids are not needed either."""
    dest.mkdir(parents=True, exist_ok=True)
    runs = {label: _summary(json.loads((out / "results" / f"{name}.json").read_text(encoding="utf-8")))
            for label, name in _EVIDENCE_RUNS if (out / "results" / f"{name}.json").is_file()}
    cost = {}
    for path in sorted(out.glob("*/cost.json")):
        c = json.loads(path.read_text(encoding="utf-8"))
        q = _quietest(c)
        cost[c["model"]] = {"dim": c["dim"], "revision": c.get("revision"), "quietest_probe": q,
                            # The figure published is the highest of the probes.
                            "peak_ram_bytes_max": max(int(p.get("peak_ram_bytes", 0))
                                                      for p in (c.get("probes") or [c])),
                            "install_download": c.get("install_download"),
                            "snapshot_bytes": c.get("disk_bytes")}
    lme: dict[str, Any] = {}
    lme_dir = out / "lme-results"
    for path in sorted(lme_dir.glob("retrieval-dev-*.json")):
        d = json.loads(path.read_text(encoding="utf-8"))
        lme[f"dev/{path.stem.removeprefix('retrieval-dev-')}"] = {
            "model": d.get("embedding_model"), "split": d.get("split"), "made_on": d.get("made_on"),
            "overall": {k: v for k, v in d["overall"].items() if not isinstance(v, dict)},
            "types": {t: {k: v for k, v in row.items() if not isinstance(v, dict)} for t, row in d["types"].items()}}
    for path in sorted(lme_dir.glob("parallel-*.json")):
        d = json.loads(path.read_text(encoding="utf-8"))
        lme[f"parallel/{path.stem.removeprefix('parallel-')}"] = {
            k: d[k] for k in ("embedding_model", "made_on", "overall", "types") if k in d}
    thresholds = {p.stem: json.loads(p.read_text(encoding="utf-8"))
                  for p in sorted((out / "results").glob("*-thresholds.json"))}
    for name, data in (("runs", runs), ("cost", cost), ("longmemeval", lme), ("thresholds", thresholds)):
        (dest / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                                           encoding="utf-8", newline="\n")
    print(f"{dest}: {len(runs)} runs, {len(cost)} costs, {len(lme)} LongMemEval results", flush=True)
    return 0


# ── Report ────────────────────────────────────────────────────────────────


_WAYS = ("en", "gulf", "msa")
_VARIANTS = (("", ""), ("-plain", " (plain queries)"), ("-calibrated", " (calibrated)"),
             ("-plain-calibrated", " (plain, calibrated)"), ("-product", " (as Kazma runs it)"))


def _results(out: Path) -> dict[str, Any]:
    """Every result, in the candidates' order: label -> result."""
    found: dict[str, Any] = {}
    recorded = out / "results" / "recorded.json"
    if recorded.is_file():
        found["bge-m3 (recorded fixtures)"] = json.loads(recorded.read_text(encoding="utf-8"))
    for model in MODELS:
        for suffix, label in _VARIANTS:
            path = out / "results" / f"{slug(model)}{suffix}.json"
            if path.is_file():
                found[model.split("/")[1] + label] = json.loads(path.read_text(encoding="utf-8"))
    return found


def _told_rows(add: Callable[[str], None], results: dict[str, Any], variant: str) -> None:
    add("| model | EN | Gulf | MSA | lost by store of 1 / 5 / 30 (EN; Gulf; MSA) | "
        "other sense shown, store of 5 (EN/Gulf/MSA) | of 30 |")
    add("|---|---|---|---|---|---|---|")
    for name, r in results.items():
        told = r["sets"]["fact_languages_kinds"][variant]
        cells = [f"{told['lost'][f'{w}/mine'][0]} / {told['lost'][f'{w}/thing'][0]}" for w in _WAYS]
        sizes = "; ".join("/".join(str(told["lost_by_size"][f"{w}/{z}"][0]) for z in (1, 5, 30)) for w in _WAYS) \
            if "lost_by_size" in told else "-"
        other = [("/".join(str(told["other_shown"][f"{w}/{z}"][0]) for w in _WAYS)
                  + f" of {'/'.join(str(told['other_shown'][f'{w}/{z}'][1]) for w in _WAYS)}") for z in (5, 30)]
        add(f"| {name} | {' | '.join(cells)} | {sizes} | {other[0]} | {other[1]} |")


def cmd_report(out: Path) -> int:
    """The tables, as Markdown, to stdout."""
    results = _results(out)
    lines: list[str] = []
    add = lines.append
    add("### Calibration: each model's background and the map a*c + (1 - a) onto bge-m3's\n")
    add("| model | background | a | by |")
    add("|---|---|---|---|")
    for name, r in results.items():
        if r.get("calibration"):
            c = r["calibration"]
            add(f"| {name} | {c['background']} | {c['a']} | {c.get('by', '-')} |")
    any_told = next(iter(results.values()))["sets"]["fact_languages_kinds"]["meaning_alone"]
    add(f"\n### Meaning alone (told run, word tables off): lost of {any_told['lost']['en/mine'][1]}, "
        "first person / with the thing asked\n")
    _told_rows(add, results, "meaning_alone")
    add("\n### With today's word tables (told run)\n")
    _told_rows(add, results, "now")
    add("\n### Meaning only, no threshold (told run): the asked fact first among its store's facts\n")
    add("| model | EN top-1, store of 5 / 30 | Gulf | MSA | MRR, store of 30 (EN/Gulf/MSA) |")
    add("|---|---|---|---|---|")
    for name, r in results.items():
        bw = r["sets"]["fact_languages_kinds"]["meaning_alone"]["by_way"]
        add(f"| {name} | " + " | ".join(f"{bw[w]['meaning_top1_5']:.2f} / {bw[w]['meaning_top1_30']:.2f}"
                                        for w in _WAYS)
            + " | " + "/".join(f"{bw[w]['meaning_mrr_30']:.2f}" for w in _WAYS) + " |")
    add("\n### Meaning only, no threshold (retrieval benchmark): the answer's rank among all the store's memories\n")
    add("| model | EN top-1 / top-5 / MRR | AR top-1 / top-5 / MRR |")
    add("|---|---|---|")
    for name, r in results.items():
        mm = r["sets"]["main"].get("meaning")
        if mm and mm["en"]["questions"]:
            add(f"| {name} | " + " | ".join(f"{mm[s]['top1']:.2f} / {mm[s]['top5']:.2f} / {mm[s]['mrr']:.2f} "
                                            f"(n={mm[s]['questions']})" for s in ("en", "ar")) + " |")
    add("\n### Retrieval benchmark (both sets) and small stores\n")
    add("| model | hit | MRR | precision | 2nd hit | 2nd MRR | 2nd prec | EN hit/MRR/prec | AR hit/MRR/prec | "
        "abstained EN/AR | small answered/prec/abstained |")
    add("|---|---|---|---|---|---|---|---|---|---|---|")
    for name, r in results.items():
        m = r["sets"]["main"]
        o, s, en, ar, sm = m["overall"], m["second"], m["by_script"]["en"], m["by_script"]["ar"], m["small"]
        add(f"| {name} | {o['hit_rate']} | {o['mrr']} | {o['precision']} | {s['hit_rate']} | {s['mrr']} | "
            f"{s['precision']} | {en['hit']}/{en['mrr']}/{en['precision']} | {ar['hit']}/{ar['mrr']}/{ar['precision']} | "
            f"{en['abstained']}/{ar['abstained']} | {sm['answered']}/{sm['precision']}/{sm['abstained']} |")
    add("\n### Speakers, fact languages, fact kinds, held pairs (EN / Gulf / MSA where the set has them)\n")
    add("| model | speakers hit/MRR/prec | fact languages found | fact kinds found | kinds other-sense wrong | "
        "lists shown | held shown |")
    add("|---|---|---|---|---|---|---|")
    for name, r in results.items():
        sp = r["sets"]["speakers"]["scores"]
        fl = r["sets"]["fact_languages"]["by_way"]
        fk = r["sets"]["fact_kinds"]["by_way"]
        hp = r["sets"]["held_pairs"]["by_way"]
        add(f"| {name} | {sp.get('overall.hit_rate')}/{sp.get('overall.mrr')}/{sp.get('overall.precision')} | "
            + "/".join(f"{fl[w]['found']}" for w in fl) + f" of {'/'.join(str(fl[w]['asked']) for w in fl)} | "
            + "/".join(f"{fk[w]['found']}" for w in fk) + f" of {fk['en']['asked']} | "
            + "/".join(f"{fk[w]['other_wrong']}" for w in fk) + " | "
            + "/".join(f"{fk[w]['list_shown']}" for w in fk) + f" of {fk['en']['list_entries']} | "
            + "/".join(f"{hp[w]['shown']}" for w in hp) + f" of {'/'.join(str(hp[w]['pairs']) for w in hp)} |")
    add("\n### Cost on this CPU (the probe taken on the quietest machine; wall / process CPU time)\n")
    add("| model | dim | dtype | disk | load s | one short text, ms | batch of 32, s | one at a time, s a 1,000 | "
        "peak RAM | machine busy | all texts, s |")
    add("|---|---|---|---|---|---|---|---|---|---|---|")
    for path in sorted(out.glob("*/cost.json")):
        c = json.loads(path.read_text(encoding="utf-8"))
        p = min(c.get("probes") or [c], key=lambda x: x.get("machine_busy_pct", 100.0))
        add(f"| {c['model']} | {c['dim']} | {c['dtype']} | {c['disk_bytes'] / 1e9:.2f} GB | {p['load_s']} | "
            f"{p['single_ms_median']} / {p.get('single_cpu_ms_median', '-')} | "
            f"{p['batch32_s_median']} / {p.get('batch32_cpu_s_median', '-')} | "
            f"{p.get('rebuild_s_per_1000', '-')} / {p.get('rebuild_cpu_s_per_1000', '-')} | "
            f"{p['peak_ram_bytes'] / 1e9:.2f} GB | {p.get('machine_busy_pct', '-')} % | "
            + (f"{c['bulk']['s']} ({c['bulk']['texts']})" if c.get("bulk") else "-") + " |")
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(lines))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("texts", "embed", "cost", "download", "run", "thresholds", "evidence",
                                            "report"))
    parser.add_argument("--dest", type=Path, help="evidence: the folder to write (in the repository)")
    parser.add_argument("--out", type=Path, required=True, help="this comparison's own folder")
    parser.add_argument("--model", choices=sorted(MODELS), help="the model to embed with or to ask with")
    parser.add_argument("--threads", type=int, default=4, help="math threads (default 4)")
    parser.add_argument("--hf-home", help="the Hugging Face cache to download into (sets HF_HOME)")
    parser.add_argument("--plain-queries", action="store_true",
                        help="ask with query vectors made without the query prompt")
    parser.add_argument("--calibrated", action="store_true",
                        help="ask on bge-m3's score scale (one number from the model's own background level)")
    parser.add_argument("--by-values", action="store_true",
                        help="with --calibrated: move recall's values, not the vectors (the squeeze's control)")
    parser.add_argument("--product", action="store_true",
                        help="as Kazma's embedder runs the model: its own name, squeezed where a <= 1")
    args = parser.parse_args(argv)
    from kazma_core.logging_config import StdStreamHandler
    logging.basicConfig(level=logging.WARNING, handlers=[StdStreamHandler("stderr")])
    if args.hf_home:
        os.environ["HF_HOME"] = args.hf_home
    for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ.setdefault(var, str(args.threads))
    lower_priority()
    if args.command in ("embed", "cost", "download", "run", "thresholds") and not args.model:
        parser.error(f"{args.command} needs --model")
    if args.command == "texts":
        return cmd_texts(args.out)
    if args.command == "embed":
        return cmd_embed(args.out, args.model, args.threads)
    if args.command == "cost":
        return cmd_cost(args.out, args.model, args.threads)
    if args.command == "download":
        return cmd_download(args.out, args.model)
    if args.command == "thresholds":
        return cmd_thresholds(args.out, args.model, args.threads)
    if args.command == "evidence":
        if not args.dest:
            parser.error("evidence needs --dest")
        return cmd_evidence(args.out, args.dest)
    if args.command == "run":
        return cmd_run(args.out, args.model, args.threads, args.plain_queries, args.calibrated, args.by_values,
                       args.product)
    return cmd_report(args.out)


if __name__ == "__main__":
    sys.exit(main())
