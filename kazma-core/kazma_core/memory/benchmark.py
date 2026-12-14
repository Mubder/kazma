"""Memory retrieval benchmark (Stage 2, R7): the real write path, the real recall().

A persona's life across dated chat sessions inside a large pool of unrelated
chat (``benchmark_data/dataset.json``, built by ``scripts/memory_bench.py``)
is written into a PRIVATE database the way the product writes it: chat turns
through ``dual_write.episode_row`` (the row, tier and embedded text the live
writer computes), and the facts extraction stores from them through
``mutate_belief`` (linked to their turn, superseding in the order they were
said, and kept private: nothing reaches a mirror or a shared index), and
(dataset v3) weekly topic summaries as ``topic_summaries`` stores them. Every
question then goes through ``recall()`` and is scored against the memories
that answer it -- a turn, a fact, or a weekly summary standing for one, in
the order recall shows them (facts, history, then weekly summaries).

Scores per category (single, paraphrase, assistant, multi, update, keyword,
noise, arabic, fact, overview, abstain):

* ``hit_rate`` -- every piece of the answer injected (for ``abstain``:
  nothing injected at all);
* ``mrr`` -- reciprocal rank of the first injected answer;
* ``precision`` -- the share of what recall injected that answers the question
  (what the model has to read past otherwise);
* ``order`` -- the answer ranks above the stale or near-miss memories named
  for the question.

It never touches live memory: its own temp database, its own tenant id, and
``recall(local_only=True)`` so no state mirror or remote index is consulted.

The second set (dataset v5, Memory audit M24): ``second`` questions are
scored the same way and reported apart (``report["second"]``, gated as
``second.*``). No threshold is swept on them, but decisions were taken by
looking at them, so they are a second check, not an unseen test
(benchmark audit R8, renamed 2026-11-20). The extraction benchmark
(:func:`run_extraction_benchmark`) scores what the heuristic pass -- and,
from recorded replies, the model's deep pass -- keeps from single turns in
English, Arabic and mixed.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import random
import sqlite3
import statistics
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

__all__ = [
    "DATASET_PATH",
    "EDGE_DRAWS",
    "EDGE_MOVE",
    "EDGE_SEED",
    "EDGE_WATCH",
    "edge_check",
    "SEALED_CATEGORIES",
    "SEALED_PER_CATEGORY",
    "sealed_dataset",
    "sealed_problems",
    "EXTRACTION_PATH",
    "EXTRACTION_SCORES",
    "RECORD_AGAIN",
    "RecordingEmbedder",
    "RecordingReranker",
    "ReplayEmbedder",
    "ReplayReranker",
    "StaleRecordingError",
    "extraction_rests_on",
    "extraction_scores",
    "gated_scores",
    "current_dataset",
    "load_dataset",
    "record_llm_extraction",
    "WRITES_PATH",
    "run_benchmark",
    "run_extraction_benchmark",
    "run_scale_benchmark",
    "run_small_store_benchmark",
    "scale_scores",
    "run_write_scenarios",
    "write_scores",
]

DATASET_PATH = Path(__file__).with_name("benchmark_data") / "dataset.json"
EXTRACTION_PATH = Path(__file__).with_name("benchmark_data") / "extraction.json"
WRITES_PATH = Path(__file__).with_name("benchmark_data") / "writes.json"
BENCH_TENANT = "bench"
#: A fixed clock, so every run seeds the same created_at values.
BASE_TIME = 1780000000.0
#: The day a question is asked when the dataset names none (before v6).
_ASKED_ON_DAY = 116


#: The parts of the dataset that hold memories and questions.
_DATASET_PARTS = ("sessions", "facts", "summaries", "rollups", "questions", "second")


def load_dataset(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """The dataset as its version holds it. A file may also keep what a
    later version retired (``retired_in``, dataset v8: the unrelated pool
    with repeats); that is left out here and kept under ``history`` for
    :func:`dataset_as_of`, so an older version replays exactly."""
    return current_dataset(json.loads(Path(path or DATASET_PATH).read_text(encoding="utf-8")))


def current_dataset(data: dict[str, Any]) -> dict[str, Any]:
    """*data* without what a version retired, the whole lists under
    ``history`` (see :func:`load_dataset`)."""
    if "history" in data or not any(x.get("retired_in") for part in _DATASET_PARTS for x in data.get(part) or []):
        return data
    return {**data, "history": {part: list(data.get(part) or []) for part in _DATASET_PARTS},
            **{part: [x for x in data.get(part) or [] if not x.get("retired_in")] for part in _DATASET_PARTS}}


#: From this dataset version on, a fact is filed under the name the product
#: holds it by (the memory plan's W6, dataset v9): the dataset's "job_title"
#: and "name" for the user are names no writer of the product keeps
#: (``fact_names.users_names``, ``name_to_file``), so the benchmark measured a
#: store no user has. Older versions seed as they did, so they replay exactly.
NAMED_AS_THE_PRODUCT_FROM = 9


def _as_the_product_names(conn: sqlite3.Connection, fact: dict[str, Any]) -> tuple[str, str]:
    """``(subject, predicate)`` of the dataset's *fact* as the extraction pass
    files it (``belief_extractor._apply_beliefs_to_v2``)."""
    from kazma_core.memory.fact_names import name_to_file, users_names

    subject, predicate = users_names(fact["subject"], fact["predicate"])
    filing = name_to_file(conn, tenant_id=BENCH_TENANT, subject=str(subject), predicate=predicate,
                          predicate_type=fact["predicate_type"], value=fact["object"])
    if filing.refile:
        from kazma_core.memory.belief_mutation import file_under

        file_under(conn, filing.refile, filing.name, tenant_id=BENCH_TENANT)
    return str(subject), filing.name


def _seed(conn: sqlite3.Connection, dataset: dict[str, Any]) -> dict[str, str]:
    """Write every turn and fact as the product would; return ``ref -> row id``."""
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.dual_write import episode_row
    from kazma_core.memory.embedder import encode_text_to_blob

    refs: dict[str, str] = {}
    for session in dataset["sessions"]:
        for i, turn in enumerate(session["turns"], 1):
            row = episode_row(
                session_id=f"bench-{session['id']}",
                turn_number=i,
                user_text=turn["user"],
                assistant_text=turn["assistant"],
                tenant_id=BENCH_TENANT,
                source="benchmark",
                created_at=BASE_TIME + session["day"] * 86400 + i * 60,
            )
            blob = encode_text_to_blob(row["embed_text"]) if row["embed_text"] else None
            conn.execute(
                "INSERT OR IGNORE INTO episodes (id, tenant_id, session_id, turn_number, "
                "user_text, assistant_text, summary_text, tier, structural_importance, "
                "created_at, metadata_json, embedding_model_version, embedding) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    row["id"], row["tenant_id"], row["session_id"], row["turn_number"],
                    row["user_text"], row["assistant_text"], row["summary_text"],
                    row["tier"], row["importance"], row["created_at"],
                    json.dumps(row["meta"], ensure_ascii=False),
                    row["embedding_model_version"], blob,
                ),
            )
            refs[f"{session['id']}#{i}"] = row["id"]
    conn.commit()
    fill_passages_whole(conn)
    as_the_product = int(dataset.get("version") or 0) >= NAMED_AS_THE_PRODUCT_FROM
    for fact in dataset.get("facts", []):
        stated = BASE_TIME + fact["day"] * 86400 + (fact["turn"] or 0) * 60 + 30
        subject, predicate = (_as_the_product_names(conn, fact) if as_the_product
                              else (fact["subject"], fact["predicate"]))
        result = mutate_belief(
            conn,
            subject,
            predicate,
            fact["object"],
            predicate_type=fact["predicate_type"],
            confidence=0.9,
            importance=fact["importance"],
            extraction_method=fact["extraction_method"],
            tenant_id=BENCH_TENANT,
            source_session=f"bench-{fact['session']}" if fact["session"] else None,
            source_turn=fact["turn"],
            now=stated,
            private=True,
        )
        if not result.get("belief_id"):
            raise RuntimeError(f"fact {fact['id']} was not stored: {result}")
        refs[fact["id"]] = str(result["belief_id"])
    _seed_summaries(conn, dataset, refs)
    _seed_rollups(conn, dataset, refs)
    return refs


def fill_passages_whole(conn: sqlite3.Connection) -> int:
    """Every seeded memory's passages while passages are in use (the memory
    plan's W5): the seeding inserts rows itself, so it fills them as the
    repair sweep would, all at once. Raises when a memory with something to
    cover got none -- a replayed recording without its passage texts, never
    a store measured with passages missing (``encode_vector`` answers a
    missing vector with None). Returns the passages written."""
    from kazma_core.memory import passages
    from kazma_core.memory.vector_engine import RECALLABLE_TIERS

    if not passages.in_use():
        return 0
    written = passages.fill_passages(conn, budget=10**9, seconds=float("inf"))["passages"]
    tiers = ",".join("?" for _ in RECALLABLE_TIERS)
    missing = [
        str(row[0]) for row in conn.execute(
            "SELECT e.id, e.user_text, e.assistant_text, e.summary_text FROM episodes e "
            "LEFT JOIN episode_passage_state s ON s.episode_id = e.id WHERE s.episode_id IS NULL "
            f"AND e.tier IN ({tiers})", tuple(RECALLABLE_TIERS)).fetchall()  # nosec B608 - '?' placeholders only
        if passages.missed_spans(row[1], row[2], row[3])
    ]
    if missing:
        raise RuntimeError(f"{len(missing)} memories got no passages (first {missing[0]}): the recording "
                           "lacks their texts; run: python scripts/memory_bench.py passage-vectors")
    return written


def _seed_summaries(conn: sqlite3.Connection, dataset: dict[str, Any], refs: dict[str, str]) -> None:
    """Write the weekly topic summaries (dataset v3) as ``topic_summaries``
    stores them: the same text embedded, the turns they came from linked."""
    from kazma_core.memory.embedder import encode_text_to_blob, get_embedding_model_name

    model = get_embedding_model_name()
    for s in dataset.get("summaries", []):
        start = BASE_TIME + s["day"] * 86400
        blob = encode_text_to_blob(f"{s['title']}\n{s['text']}")
        row_id = f"bench-{s['id']}"
        conn.execute(
            "INSERT INTO memory_summaries (id, tenant_id, period_key, period_start, period_end, "
            "title, summary_text, status, turn_count, chat_count, created_at, updated_at, "
            "embedding, embedding_model_version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, 1, ?, ?, ?, ?)",
            (row_id, BENCH_TENANT, f"bench-week-{s['day'] // 7}", start, start + 7 * 86400,
             s["title"], s["text"], len(s["sources"]), start + 8 * 86400, start + 8 * 86400,
             blob, model if blob else None),
        )
        conn.executemany(
            "INSERT INTO memory_summary_sources (summary_id, episode_id) VALUES (?, ?)",
            [(row_id, refs[r]) for r in s["sources"]],
        )
        refs[s["id"]] = row_id
    conn.commit()


def _seed_rollups(conn: sqlite3.Connection, dataset: dict[str, Any], refs: dict[str, str]) -> None:
    """Write the month and project roll-ups (dataset v7, part G) as
    ``topic_rollups`` stores them: the text embedded, the weekly summaries
    they were written from as parts, those summaries' turns as sources."""
    from datetime import UTC, datetime

    from kazma_core.memory.embedder import encode_text_to_blob, get_embedding_model_name

    model = get_embedding_model_name()
    by_id = {s["id"]: s for s in dataset.get("summaries", [])}
    for r in dataset.get("rollups", []):
        if r["level"] == "month":
            # A month's own bounds (UTC, the zone the questions are read in).
            year, month = (int(x) for x in r["key"].split("-"))
            start = datetime(year, month, 1, tzinfo=UTC).timestamp()
            end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=UTC).timestamp()
        else:
            days = [by_id[p]["day"] for p in r["parts"]]
            start, end = BASE_TIME + min(days) * 86400, BASE_TIME + (max(days) + 7) * 86400
        blob = encode_text_to_blob(f"{r['title']}\n{r['text']}")
        row_id = f"bench-{r['id']}"
        conn.execute(
            "INSERT INTO memory_summaries (id, tenant_id, period_key, period_start, period_end, level, "
            "title, summary_text, status, turn_count, chat_count, created_at, updated_at, "
            "embedding, embedding_model_version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', 0, 1, ?, ?, ?, ?)",
            (row_id, BENCH_TENANT, r["key"], start, end, r["level"], r["title"], r["text"],
             end + 86400, end + 86400, blob, model if blob else None),
        )
        conn.executemany("INSERT INTO memory_summary_parts (rollup_id, part_id) VALUES (?, ?)",
                         [(row_id, refs[p]) for p in r["parts"]])
        conn.execute(
            "INSERT OR IGNORE INTO memory_summary_sources (summary_id, episode_id) "
            f"SELECT ?, episode_id FROM memory_summary_sources WHERE summary_id IN "
            f"({','.join('?' for _ in r['parts'])})",
            (row_id, *[refs[p] for p in r["parts"]]),
        )
        refs[r["id"]] = row_id
    conn.commit()


def _covers(dataset: dict[str, Any], refs: dict[str, str]) -> dict[str, set[str]]:
    """Summary row id -> the memories it stands for: its turns, and the facts
    extracted from them; a roll-up (v7) what its weekly summaries stand for."""
    by_turn: dict[str, set[str]] = {}
    for f in dataset.get("facts", []):
        if f["session"]:
            by_turn.setdefault(f"{f['session']}#{f['turn']}", set()).add(refs[f["id"]])
    covers = {
        refs[s["id"]]: {refs[t] for t in s["sources"]} | set().union(*(by_turn.get(t, set()) for t in s["sources"]))
        for s in dataset.get("summaries", [])
    }
    for r in dataset.get("rollups", []):
        covers[refs[r["id"]]] = set().union(*(covers[refs[p]] for p in r["parts"]))
    return covers


def _score(
    question: dict[str, Any], refs: dict[str, str], injected: list[str],
    covers: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Score one question against what recall injected, in the order it is shown.

    Each gold entry is one piece of the answer, "a|b" when either memory
    gives it (the turn, the fact extracted from it, or a weekly summary). A
    weekly summary that stands for an answering turn or fact (*covers*)
    answers too: the model reads the answer in it.
    """
    covers = covers or {}
    # A memory this store was not seeded with (a roll-up, asked of a store
    # without roll-ups: the control of dataset v7) is never shown: a miss.
    pieces = [[refs.get(a, a) for a in piece.split("|")] for piece in question["gold"]]
    below = [refs.get(r, r) for r in question.get("below", [])]
    rank: dict[str, int] = {}
    for i, item in enumerate(injected, 1):
        rank.setdefault(item, i)
    # Where each memory's content is shown: itself, or a summary standing for it.
    shown = dict(rank)
    for i, item in enumerate(injected, 1):
        for covered in covers.get(item, ()):
            shown.setdefault(covered, i)
    out: dict[str, Any] = {
        "id": question["id"],
        "category": question["category"],
        "injected": len(injected),
    }
    if not pieces:
        out["hit"] = not injected
        return out
    answers = {a for piece in pieces for a in piece}
    ranks = [shown[a] for a in answers if a in shown]
    out["hit"] = all(any(a in shown for a in piece) for piece in pieces)
    out["rr"] = 1.0 / min(ranks) if ranks else 0.0
    out["precision"] = (
        sum(1 for i in injected if i in answers or covers.get(i, set()) & answers) / len(injected)
        if injected else 0.0
    )
    if below:
        best = min(ranks) if ranks else None
        out["order"] = best is not None and all(best < rank[b] for b in below if b in rank)
    return out


#: The margin of a memory the question names by its words of the user
#: ("What is my city?": ``recall._named_facts``): it is shown whatever its
#: evidence, so it is never at the edge. Larger than any evidence distance.
NAMED_MARGIN = 1.0


def _margin(
    question: dict[str, Any], refs: dict[str, str], covers: dict[str, set[str]],
    trace: list[dict[str, Any]],
) -> float | None:
    """How far the question's hit stands from changing, in evidence.

    Each memory's distance to the cut recall held it to (``trace_evidence``:
    the floor, or the gap behind the best), positive when it clears it. A
    piece of the answer stands by its best alternative (a summary standing
    for it counts); the question by its weakest piece. For a question
    nothing answers, by the best memory's distance below the cut. Positive:
    the hit holds by that much; negative: it misses by that much. None: an
    answer that was never a candidate (not near the cut). The limit on how
    many are shown is not counted (benchmark audit R4, the edge rule).
    """
    dist: dict[str, float] = {}
    for row in trace:
        for mid, ev in row["evidence"].items():
            # A memory the question names by its words (``recall._named_facts``)
            # clears no cut: no rounding of a vector moves it.
            d = NAMED_MARGIN if mid in row.get("named", ()) else ev - row["cut"]
            dist[mid] = max(d, dist.get(mid, d))
    pieces = [{refs.get(a, a) for a in piece.split("|")} for piece in question["gold"]]
    if not pieces:
        return round(-max(dist.values()), 4) if dist else None
    margins = []
    for piece in pieces:
        alternatives = piece | {s for s, covered in covers.items() if covered & piece}
        here = [dist[a] for a in alternatives if a in dist]
        if not here:
            return None
        margins.append(max(here))
    return round(min(margins), 4)


def _summarise(results: list[dict[str, Any]], latencies: list[float]) -> dict[str, Any]:
    cats: dict[str, dict[str, Any]] = {}
    for r in results:
        c = cats.setdefault(r["category"], {"n": 0, "hits": 0, "rr": [], "precision": [], "order": []})
        c["n"] += 1
        c["hits"] += int(bool(r["hit"]))
        if "rr" in r:
            c["rr"].append(r["rr"])
            c["precision"].append(r["precision"])
        if "order" in r:
            c["order"].append(bool(r["order"]))
    summary: dict[str, Any] = {}
    for name, c in sorted(cats.items()):
        row: dict[str, Any] = {"n": c["n"], "hit_rate": round(c["hits"] / c["n"], 4)}
        if c["rr"]:
            row["mrr"] = round(statistics.fmean(c["rr"]), 4)
            row["precision"] = round(statistics.fmean(c["precision"]), 4)
        if c["order"]:
            row["order"] = round(sum(c["order"]) / len(c["order"]), 4)
        summary[name] = row
    answerable = [r for r in results if "rr" in r]
    lat = sorted(latencies)
    return {
        "categories": summary,
        "overall": {
            "questions": len(results),
            "hit_rate": round(statistics.fmean([s["hit_rate"] for s in summary.values()]), 4),
            "mrr": round(statistics.fmean([r["rr"] for r in answerable]), 4) if answerable else 0.0,
            "precision": round(statistics.fmean([r["precision"] for r in answerable]), 4)
            if answerable else 0.0,
            "latency_p50_ms": round(lat[len(lat) // 2] * 1000, 1) if lat else 0.0,
            "latency_p95_ms": round(lat[min(len(lat) - 1, int(len(lat) * 0.95))] * 1000, 1)
            if lat else 0.0,
        },
    }


def gated_scores(report: dict[str, Any]) -> dict[str, float]:
    """The scores the ratchet holds (``tests/fixtures/memory_bench/thresholds.json``).

    Overall hit rate, MRR and precision, and each category's hit rate, MRR,
    precision and order. Latency is not gated: it is the machine's, not the
    code's.
    """
    out: dict[str, float] = {}
    for prefix, part in (("", report), ("second.", report.get("second"))):
        if not part:
            continue
        out.update({f"{prefix}overall.{k}": float(v) for k, v in part["overall"].items()
                    if k in ("hit_rate", "mrr", "precision")})
        for cat, row in part["categories"].items():
            for k in ("hit_rate", "mrr", "precision", "order"):
                if k in row:
                    out[f"{prefix}{cat}.{k}"] = float(row[k])
    return dict(sorted(out.items()))


@contextlib.contextmanager
def _seeded_store(data: dict[str, Any]) -> Iterator[tuple[sqlite3.Connection, dict[str, str], dict[str, set[str]]]]:
    """A private database seeded with *data*'s memories: the connection, the
    dataset's ids to the stored rows' ids, and what each summary stands for.
    Removed when the block ends. The benchmark's one store; the threshold
    sweep (``scripts/memory_threshold_sweep.py``) asks it many times."""
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    fd, path = tempfile.mkstemp(prefix="kazma-bench-", suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        ensure_primary_schema(conn)
        refs = _seed(conn, data)
        yield conn, refs, _covers(data, refs)
    finally:
        conn.close()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(path + suffix)
            except OSError:
                pass


def _ask_questions(
    conn: sqlite3.Connection, refs: dict[str, str], covers: dict[str, set[str]],
    questions: list[dict[str, Any]], *, limit: int = 5, keep_results: bool = False,
) -> tuple[list[dict[str, Any]], list[float]]:
    """Ask each question of a seeded store the way the supervisor asks it;
    each question's score and how long recall took."""
    from datetime import UTC
    from unittest import mock

    from kazma_core.memory.question_shape import standalone_query
    from kazma_core.memory.recall import recall, trace_evidence

    results, latencies = [], []
    for q in questions:
        started = time.perf_counter()
        query = standalone_query(q["text"], q.get("context"))
        asked_on = BASE_TIME + float(q.get("now_day", _ASKED_ON_DAY)) * 86400
        zone = mock.patch("kazma_core.memory.recall._memory_zone", lambda: UTC)
        with trace_evidence() as trace, zone:
            res = recall(query, conn=conn, tenant_id=BENCH_TENANT, limit=limit,
                         local_only=True, now=asked_on)
        latencies.append(time.perf_counter() - started)
        # Facts, history, then weekly summaries: the order format_recall_block
        # shows, all of what recall returned (it bounds them itself).
        injected = [h.id for h in res.beliefs] + [h.id for h in res.episodes] + [h.id for h in res.summaries]
        # A fact's line shows the value it replaced ("before that:
        # Paris"): that fact is shown too, at the line's place.
        shown_before = {h.id: {str(h.metadata["before_id"])} for h in res.beliefs
                        if (h.metadata or {}).get("before_id")}
        # A turn's line shows the follow-ups joined to it (part F).
        joined = {h.id: set(h.metadata["joined"]) for h in res.episodes
                  if (h.metadata or {}).get("joined")}
        shown_with = {**covers, **shown_before, **joined}
        scored = _score(q, refs, injected, shown_with)
        if keep_results:
            # A memory shown on another's line stands by that line's
            # margin (a joined follow-up, a replaced value).
            scored["margin"] = _margin(q, refs, shown_with, trace)
        results.append(scored)
    return results, latencies


def run_benchmark(
    dataset: dict[str, Any] | None = None,
    *,
    limit: int = 5,
    keep_results: bool = False,
) -> dict[str, Any]:
    """Seed a private database, ask every question, return the scores.

    Each question is asked on its own day (``now_day``, dataset v6: time
    words are read against it) in UTC, and a follow-up with the user's
    earlier messages (``context``), the way the supervisor asks it
    (``question_shape.standalone_query``)."""
    data = dataset or load_dataset()
    with _seeded_store(data) as (conn, refs, covers):
        results, latencies = _ask_questions(conn, refs, covers, data["questions"], limit=limit,
                                            keep_results=keep_results)
        report = _summarise(results, latencies)
        report["memories"] = len(refs)
        if data.get("second"):
            held, held_latencies = _ask_questions(conn, refs, covers, data["second"], limit=limit,
                                                  keep_results=keep_results)
            report["second"] = _summarise(held, held_latencies)
            if keep_results:
                report["second"]["results"] = held
        if keep_results:
            report["results"] = results
        return report


# ── Recorded vectors: the real model's answers, replayed without the model ──
#
# CI cannot load bge-m3 (torch). ``scripts/memory_bench.py vectors`` runs the
# benchmark once with the real embedder inside a RecordingEmbedder and saves
# every text it was asked for; ReplayEmbedder answers the same texts from that
# file (int8 per vector, with its scale). A text the file does not hold means
# the dataset or the embedded text changed: regenerate, do not guess.


def _text_key(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


class RecordingEmbedder:
    """Wraps a real embedder and keeps every vector it returns."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.dim = getattr(inner, "dim", None)
        self.seen: dict[str, list[float]] = {}

    def encode(self, text: str) -> list[float]:
        if text in self.seen:
            # A second run (a control's) asks again: the model is not.
            return list(self.seen[text])
        vec = self.inner.encode(text)
        if vec:
            self.seen[text] = [float(x) for x in vec]
        return vec

    def save(self, path: str | os.PathLike[str], *, model: str) -> int:
        import numpy as np

        texts = sorted(self.seen)
        vecs = np.asarray([self.seen[t] for t in texts], dtype=np.float32)
        scale = np.maximum(np.abs(vecs).max(axis=1), 1e-12) / 127.0
        quant = np.clip(np.rint(vecs / scale[:, None]), -127, 127).astype(np.int8)
        np.savez_compressed(
            path,
            keys=np.asarray([_text_key(t) for t in texts]),
            vecs=quant,
            scale=scale.astype(np.float32),
            model=np.asarray(model),
        )
        return len(texts)


class ReplayEmbedder:
    """Answers the recorded texts with the recorded vectors."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        import numpy as np

        data = np.load(path)
        self._vecs = data["vecs"]
        self._scale = data["scale"]
        self._index = {str(k): i for i, k in enumerate(data["keys"])}
        self.model = str(data["model"])
        self.dim = int(self._vecs.shape[1])

    def encode(self, text: str) -> list[float]:
        i = self._index.get(_text_key(text))
        if i is None:
            raise KeyError(
                f"no recorded vector for {text[:60]!r}: the benchmark's texts changed; "
                "run: python scripts/memory_bench.py vectors"
            )
        return (self._vecs[i].astype("float32") * self._scale[i]).tolist()


# ── Recorded relevance: the cross-encoder's scores, replayed (W3) ──────────
#
# The reranker (``memory/reranker.py``) is a model CI cannot load.
# ``scripts/memory_bench.py rerank-scores`` runs the benchmark's stores once
# with the real model inside a RecordingReranker and saves every (question,
# memory text) score; ReplayReranker answers the same pairs from that file
# (float32) and reads every pair whatever the deadline, so a measurement is
# the same on any machine. A pair the file does not hold means the
# candidates changed: record again, do not guess.


def _pair_key(model: str, query: str, text: str) -> str:
    import hashlib

    return hashlib.sha256(f"{model}\x00{query}\x00{text}".encode()).hexdigest()[:32]


class RecordingReranker:
    """Wraps a real reranker, reads every pair, and keeps each score."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.model = inner.model
        self.seen: dict[str, float] = {}

    def score(self, query: str, texts: list[str], *, deadline: float) -> list[float | None]:
        keys = [_pair_key(self.model, query, t) for t in texts]
        todo = [i for i, k in enumerate(keys) if k not in self.seen]
        if todo:
            got = self.inner.score(query, [texts[i] for i in todo], deadline=float("inf"))
            for i, value in zip(todo, got, strict=True):
                if value is not None:
                    self.seen[keys[i]] = float(value)
        return [self.seen.get(k) for k in keys]

    def save(self, path: str | os.PathLike[str]) -> int:
        import numpy as np

        keys = sorted(self.seen)
        np.savez_compressed(path, keys=np.asarray(keys), scores=np.asarray([self.seen[k] for k in keys],
                                                                           dtype=np.float32),
                            model=np.asarray(self.model))
        return len(keys)


class ReplayReranker:
    """Answers the recorded pairs with the recorded scores, every pair read."""

    def __init__(self, *paths: str | os.PathLike[str]) -> None:
        import numpy as np

        self._scores: dict[str, float] = {}
        self.model = ""
        for path in paths:
            data = np.load(path)
            self.model = self.model or str(data["model"])
            self._scores.update({str(k): float(v) for k, v in zip(data["keys"], data["scores"], strict=True)})

    def score(self, query: str, texts: list[str], *, deadline: float) -> list[float | None]:
        out: list[float | None] = []
        for text in texts:
            key = _pair_key(self.model, query, text)
            if key not in self._scores:
                raise KeyError(f"no recorded score for {query[:40]!r} beside {text[:40]!r}: the candidates "
                               "changed; run: python scripts/memory_bench.py rerank-scores")
            out.append(self._scores[key])
        return out


# ── The edge (benchmark audit R4; the owner's decision 3, 2026-11-18) ───────
#
# The recording keeps one byte a number, so the model's real vector is
# anywhere within half a rounding step of the recorded one, and another
# machine's model differs from it by about that much (audit F5: bge-m3's own
# vectors moved 2 of the 78 scores). A hit that holds on the fourth decimal
# of one similarity holds on this machine's recording only. ``lock`` replays
# the benchmark with the vectors moved inside their rounding (EDGE_DRAWS
# seeded draws, the same move for the same text) and refuses when a hit
# flips, unless the question is on the edge list with its margin named: the
# only exit. Never a threshold moved to save one question.

#: Seeded draws the lock replays; the seed makes every lock see the same moves.
EDGE_DRAWS = 10
EDGE_SEED = 20261120
#: How far each recorded number moves, in its own rounding steps (uniform in
#: plus or minus this): half a step, the band the model's value lies in.
EDGE_MOVE = 0.5
#: CI asks the draws again for the questions this close to recall's cut (in
#: evidence), so a change that brings a question to the edge without moving a
#: score is seen: at least three times the largest move a lock measured
#: (``largest_move`` in the lock, 0.0023 on 2026-11-20).
EDGE_WATCH = 0.01


class _MovedEmbedder(ReplayEmbedder):
    """The recorded vectors, each number moved at random by at most
    :data:`EDGE_MOVE` of its rounding step; the same move for the same text
    in one draw."""

    def __init__(self, path: str | os.PathLike[str], seed: int, move: float = EDGE_MOVE) -> None:
        super().__init__(path)
        if str(self._vecs.dtype) != "int8":
            # A float recording has no rounding step: its edge needs the
            # model's measured spread, not this one. Never a quiet pass.
            raise ValueError(
                f"the edge moves an int8 recording inside its rounding; this one is "
                f"{self._vecs.dtype}: measure its spread and give the edge check that"
            )
        self._seed = int(seed)
        self._move = float(move)

    def encode(self, text: str) -> list[float]:
        import hashlib

        import numpy as np

        key = _text_key(text)
        i = self._index.get(key)
        if i is None:
            return super().encode(text)  # the replay's own refusal
        digest = hashlib.sha256(f"{self._seed}:{key}".encode()).digest()
        noise = np.random.default_rng(int.from_bytes(digest[:8], "big")).uniform(
            -self._move, self._move, self._vecs.shape[1])
        return ((self._vecs[i].astype("float32") + noise.astype("float32")) * self._scale[i]).tolist()


def _all_results(report: dict[str, Any]) -> list[dict[str, Any]]:
    return list(report.get("results", [])) + list((report.get("second") or {}).get("results", []))


# ── Small stores: a new install's memory (2026-11-21) ─────────────────────
#
# The benchmark's store holds about 1,300 memories, so every question's
# meaning pool is full. A new install holds a few dozen, and there recall
# judged unrelated memories as "possibly related" (the quick recall check
# failed 4 of 6 with the real model). The small-store run asks each question
# of a store holding only its own sessions and facts, a few unrelated
# sessions and a few other facts -- the shape of that check, at the
# benchmark's scale.

#: Unrelated sessions and other facts added to each question's small store.
SMALL_STORE_SESSIONS = 5
SMALL_STORE_FACTS = 10


def _small_store_dataset(dataset: dict[str, Any], question: dict[str, Any], *, rng: random.Random,
                        sessions: int = SMALL_STORE_SESSIONS, facts: int = SMALL_STORE_FACTS,
                        ) -> dict[str, Any] | None:
    """A dataset of *question* alone and a small store: the sessions and
    facts its gold and "below" entries name (a fact brings its session),
    *sessions* random distractor sessions and *facts* other facts; no
    summaries or roll-ups. None when an entry names a summary or a roll-up
    (the run leaves those questions out)."""
    by_session = {s["id"]: s for s in dataset["sessions"]}
    by_fact = {f["id"]: f for f in dataset.get("facts", [])}
    want_sessions: set[str] = set()
    want_facts: set[str] = set()
    for entry in list(question.get("gold") or []) + list(question.get("below") or []):
        for ref in str(entry).split("|"):
            if "#" in ref and ref.split("#")[0] in by_session:
                want_sessions.add(ref.split("#")[0])
            elif ref in by_fact:
                want_facts.add(ref)
                want_sessions.add(str(by_fact[ref]["session"]))
            elif ref in by_session:
                want_sessions.add(ref)
            else:
                return None
    # The unrelated chat: v7's pool ("distractor"), v8's pool without repeats.
    distractors = sorted(s["id"] for s in dataset["sessions"] if s["kind"] in ("distractor", "pool"))
    want_sessions |= set(rng.sample(distractors, min(sessions, len(distractors))))
    kept = [f for f in dataset.get("facts", []) if f["id"] in want_facts or f["session"] in want_sessions]
    others = [f for f in dataset.get("facts", []) if f not in kept]
    kept += rng.sample(others, min(facts, len(others)))
    return {
        **{k: v for k, v in dataset.items()
           if k not in ("sessions", "facts", "summaries", "rollups", "questions", "second")},
        "sessions": [by_session[s] for s in sorted(want_sessions) if s in by_session],
        "facts": kept, "summaries": [], "rollups": [], "questions": [question], "second": [],
    }


def run_small_store_benchmark(dataset: dict[str, Any] | None = None, *,
                              questions: list[str] | None = None) -> dict[str, Any]:
    """Every question (both sets; *questions* to ask some) in its own small
    store (:func:`_small_store_dataset`, the draw seeded by the question's id).
    ``overall``: the share of answerable questions whose every answer was
    shown (``answered``), their mean precision, the share of unanswerable
    questions with nothing shown (``abstained``), and the mean number of
    memories shown; ``results`` per question."""
    data = dataset or load_dataset()
    asked = [q for q in list(data["questions"]) + list(data.get("second") or [])
             if questions is None or q["id"] in questions]
    results: dict[str, dict[str, Any]] = {}
    for q in asked:
        sub = _small_store_dataset(data, q, rng=random.Random(q["id"]))
        if sub is None:
            continue
        results[q["id"]] = _all_results(run_benchmark(sub, keep_results=True))[0]
    answerable = [r for r in results.values() if r["category"] != "abstain"]
    unanswerable = [r for r in results.values() if r["category"] == "abstain"]
    precisions = [r["precision"] for r in answerable if r.get("precision") is not None]
    return {
        "overall": {
            "questions": len(results),
            "answered": round(sum(1 for r in answerable if r.get("hit")) / max(1, len(answerable)), 4),
            "precision": round(sum(precisions) / max(1, len(precisions)), 4),
            "abstained": round(sum(1 for r in unanswerable if r.get("hit")) / max(1, len(unanswerable)), 4),
            "shown": round(sum(int(r.get("injected") or 0) for r in results.values()) / max(1, len(results)), 2),
        },
        "results": results,
    }


#: The scores the scale run's ratchet holds (``thresholds.json`` ``scale``):
#: overall and unanswerable, both sets. Per category the run is printed, not
#: gated: a category is a few questions, and the run asks whether the whole
#: holds as memory grows.
SCALE_SCORES = ("overall.hit_rate", "overall.mrr", "overall.precision", "abstain.hit_rate",
                "second.overall.hit_rate", "second.overall.mrr", "second.overall.precision",
                "second.abstain.hit_rate")


def _scaled_dataset(dataset: dict[str, Any]) -> dict[str, Any] | None:
    """*dataset* with its scale pool's sessions and weekly summaries added
    (``scale``, dataset v8); None when it holds none."""
    scale = dataset.get("scale")
    if not scale:
        return None
    return {**dataset, "sessions": list(dataset["sessions"]) + list(scale["sessions"]),
            "summaries": list(dataset.get("summaries") or []) + list(scale.get("summaries") or [])}


def run_scale_benchmark(dataset: dict[str, Any] | None = None, *, keep_results: bool = False) -> dict[str, Any]:
    """Every question on a store whose unrelated chat is ``scale.factor``
    times the pool (dataset v8, the benchmark audit's R9): the dataset's own
    memories and the scale pool's sessions and weekly summaries, every turn
    of them said once. Whether the scores hold as memory grows. The report
    is :func:`run_benchmark`'s, with ``factor`` beside ``memories``."""
    data = dataset or load_dataset()
    scaled = _scaled_dataset(data)
    if scaled is None:
        raise ValueError(f"dataset v{data.get('version')} holds no scale pool")
    report = run_benchmark(scaled, keep_results=keep_results)
    report["factor"] = data["scale"]["factor"]
    return report


def scale_scores(report: dict[str, Any]) -> dict[str, float]:
    """:data:`SCALE_SCORES` of a :func:`run_scale_benchmark` report."""
    gated = gated_scores(report)
    return {k: gated[k] for k in SCALE_SCORES if k in gated}


def edge_check(
    vectors: str | os.PathLike[str],
    base: dict[str, Any],
    *,
    draws: int = EDGE_DRAWS,
    only: set[str] | None = None,
    dataset: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Replay the benchmark *draws* times with the recorded vectors moved
    inside their rounding, against *base* (``run_benchmark(keep_results=
    True)`` on the vectors as recorded).

    Returns the draws' settings, ``flips`` (question id -> in how many draws
    its hit changed), ``shown`` (question id -> in how many draws what it
    showed changed while its hit held: one memory more or less, another
    order), and ``largest_move`` (the most a question's margin moved in any
    draw). *only* asks just those questions (CI's check of the questions near
    the edge); the lock asks every one.
    """
    from unittest import mock

    data = dataset or load_dataset()
    if only is not None:
        data = {**data, "questions": [q for q in data["questions"] if q["id"] in only],
                "second": [q for q in data.get("second", []) if q["id"] in only]}
    was = {r["id"]: r for r in _all_results(base)}
    flips: dict[str, int] = {}
    shown: dict[str, int] = {}
    largest = 0.0
    for i in range(draws):
        moved = _MovedEmbedder(vectors, EDGE_SEED + i)
        with mock.patch("kazma_core.memory.embedder.get_embedder", lambda e=moved: e), \
                mock.patch("kazma_core.memory.embedder.get_embedding_model_name", lambda m=moved.model: m):
            report = run_benchmark(data, keep_results=True)
        for r in _all_results(report):
            b = was[r["id"]]
            if bool(r["hit"]) != bool(b["hit"]):
                flips[r["id"]] = flips.get(r["id"], 0) + 1
            elif any(r.get(k) != b.get(k) for k in ("injected", "rr", "precision", "order")):
                shown[r["id"]] = shown.get(r["id"], 0) + 1
            if r.get("margin") is not None and b.get("margin") is not None:
                largest = max(largest, abs(r["margin"] - b["margin"]))
    return {"draws": draws, "seed": EDGE_SEED, "move": EDGE_MOVE,
            "flips": dict(sorted(flips.items())), "shown": dict(sorted(shown.items())),
            "largest_move": round(largest, 4)}


# ── The sealed set (benchmark audit R8; the owner's decision 4) ─────────────
#
# Questions written by a session that does not build or tune recall
# (docs/plans/MEMORY_SEALED_SET.md), kept out of the per-commit gate: CI checks
# the file's shape only (:func:`sealed_problems`), and the set is scored only
# by ``scripts/memory_bench.py sealed --look "why"``, every look logged in the
# lock, a deciding look spending it.

#: The categories the sealed set covers, each with at least this many
#: questions (the benchmark audit's R6 minimum for a locked category).
SEALED_CATEGORIES = ("single", "paraphrase", "assistant", "multi", "update", "keyword", "noise", "fact",
                     "overview", "arabic", "mixed", "abstain")
SEALED_PER_CATEGORY = 8
#: Categories other than these hold at least two Arabic questions.
_SEALED_NOT_ARABIC = ("arabic", "mixed", "keyword")


def _folded_question(text: str) -> str:
    import re

    return " ".join(re.findall(r"\w+", str(text or "").casefold()))


def memory_fingerprint(dataset: dict[str, Any], *, as_of: int | None = None) -> str:
    """SHA-256 of every memory of *dataset* -- each turn by its id
    (``<session>#<n>``) with its text, each fact and summary whole -- that
    it held at version *as_of* (every one when None). A session added in a
    later version says so (``new_in``). Equal to the fingerprint of the
    *as_of* dataset itself, it shows that no memory a sealed set written
    for that version names moved or changed (part F, dataset v6)."""
    if as_of is not None:
        dataset = dataset_as_of(dataset, as_of)
    marks = ("new_in", "retired_in")
    rows: list[list[Any]] = []
    for session in dataset.get("sessions", []):
        for i, turn in enumerate(session["turns"], 1):
            rows.append([f"{session['id']}#{i}", session["day"], turn["user"], turn["assistant"]])
    for fact in dataset.get("facts", []):
        rows.append([fact["id"], {k: v for k, v in fact.items() if k not in marks}])
    for summary in dataset.get("summaries", []) + dataset.get("rollups", []):
        rows.append([summary["id"], {k: v for k, v in summary.items() if k not in marks}])
    rows.sort(key=lambda r: r[0])
    return _sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True))


def dataset_as_of(dataset: dict[str, Any], version: int) -> dict[str, Any]:
    """*dataset* as version *version* held it: every session, fact,
    summary and question added after it (``new_in``) left out, and what a
    later version retired (``retired_in``, kept under ``history``) back in
    its place. So ``dataset_as_of(load_dataset(), 5)`` is v5's memories and
    questions in v5's order: what a study measured on v5 replays on
    (``docs/audits/evidence/spaces_r3/study.py``). The scale run's sessions
    (``scale``, v8) are left out before the version that added them."""
    def kept(item: dict[str, Any]) -> bool:
        retired = item.get("retired_in")
        return int(item.get("new_in") or 0) <= version and (retired is None or int(retired) > version)

    whole = dataset.get("history") or dataset
    view = {**dataset, "version": version,
            **{part: [x for x in whole.get(part) or [] if kept(x)] for part in _DATASET_PARTS}}
    scale = dataset.get("scale")
    if scale and int(scale.get("new_in") or 0) > version:
        view.pop("scale")
    return view


#: How many versions back ``ids_hold_since`` may reach: more is a wrong file.
_SEALED_VERSION_SPAN = 20


def _sealed_versions(dataset: dict[str, Any]) -> set[Any]:
    """The dataset versions a sealed set may be written for: this one, and
    every one since the version whose memories it still holds unchanged
    (``ids_hold_since``, checked by ``tests/test_memory_benchmark.py``).

    Both numbers come from the dataset file: a held version above this one,
    or more than :data:`_SEALED_VERSION_SPAN` below it, is a wrong file, and
    only this version is answered (SonarCloud S6680: a range built from
    unchecked file values)."""
    version = dataset.get("version")
    held = (dataset.get("ids_hold_since") or {}).get("version")
    if (not isinstance(version, int) or isinstance(version, bool) or not isinstance(held, int)
            or isinstance(held, bool) or not 0 <= version - held <= _SEALED_VERSION_SPAN):
        return {version}
    return {version, *range(held, version)}


def sealed_problems(sealed: dict[str, Any], dataset: dict[str, Any]) -> list[str]:
    """Why *sealed* is not the set the specification asks for (empty: it is).

    Its shape only: never a score. Counts per category, unique ``sNNN`` ids,
    languages, every gold and ``below`` id present in *dataset*, nothing to
    show for ``abstain``, no repeat of a tuning or second-set question.
    """
    import re

    problems: list[str] = []
    for key in ("version", "dataset_version", "written_by", "written_on", "questions"):
        if not sealed.get(key):
            problems.append(f"no {key}")
    if sealed.get("dataset_version") is not None and sealed.get("dataset_version") not in _sealed_versions(dataset):
        problems.append(f"written for dataset v{sealed.get('dataset_version')}, the dataset is "
                        f"v{dataset.get('version')}: check its ids, and have it rewritten if they moved")
    refs = {f"{s['id']}#{i}" for s in dataset["sessions"] for i in range(1, len(s["turns"]) + 1)}
    refs |= {f["id"] for f in dataset.get("facts", [])} | {s["id"] for s in dataset.get("summaries", [])}
    refs |= {r["id"] for r in dataset.get("rollups", [])}
    # The second set under either key: "heldout" until the rename reached the
    # dataset everywhere (2026-11-20).
    second = dataset.get("second") or dataset.get("heldout") or []
    existing = {_folded_question(q["text"]) for q in dataset["questions"] + second}
    seen_ids: set[str] = set()
    seen_texts: set[str] = set()
    counts: dict[str, int] = {}
    arabic: dict[str, int] = {}
    dialects: dict[str, int] = {}
    for q in sealed.get("questions") or []:
        qid = str(q.get("id") or "")
        where = qid or "a question with no id"
        if not re.fullmatch(r"s\d{3}", qid):
            problems.append(f"{where}: an id is s001 to s096")
        if qid in seen_ids:
            problems.append(f"{where}: the id is used twice")
        seen_ids.add(qid)
        category = q.get("category")
        if category not in SEALED_CATEGORIES:
            problems.append(f"{where}: no category {category!r}")
            continue
        counts[category] = counts.get(category, 0) + 1
        lang = q.get("lang")
        if lang not in ("en", "ar", "mixed"):
            problems.append(f"{where}: lang is en, ar or mixed, not {lang!r}")
        if lang == "ar":
            arabic[category] = arabic.get(category, 0) + 1
            if q.get("dialect") not in ("gulf", "msa"):
                problems.append(f"{where}: an Arabic question names its dialect (gulf or msa)")
            elif category == "arabic":
                dialects[q["dialect"]] = dialects.get(q["dialect"], 0) + 1
        # A mixed question may be asked wholly in one language about a memory
        # said in the other (the specification): its lang is the question's.
        if category == "arabic" and lang != "ar":
            problems.append(f"{where}: an arabic question has lang ar")
        folded = _folded_question(q.get("text"))
        if not folded:
            problems.append(f"{where}: no text")
        elif folded in existing:
            problems.append(f"{where}: repeats a question the benchmark already asks")
        elif folded in seen_texts:
            problems.append(f"{where}: asked twice in the sealed set")
        seen_texts.add(folded)
        gold = q.get("gold")
        if not isinstance(gold, list):
            problems.append(f"{where}: gold is a list")
            gold = []
        if category == "abstain" and gold:
            problems.append(f"{where}: an abstain question has no gold (nothing should be shown)")
        if category != "abstain" and not gold:
            problems.append(f"{where}: an answerable question names the memories that answer it")
        for piece in gold:
            unknown = [a for a in str(piece).split("|") if a not in refs]
            if unknown:
                problems.append(f"{where}: no memory {', '.join(unknown)} in the dataset")
        unknown_below = [b for b in q.get("below") or [] if b not in refs]
        if unknown_below:
            problems.append(f"{where}: no memory {', '.join(unknown_below)} in the dataset (below)")
        if not str(q.get("why") or "").strip():
            problems.append(f"{where}: no why")
    for category in SEALED_CATEGORIES:
        if counts.get(category, 0) < SEALED_PER_CATEGORY:
            problems.append(f"{category}: {counts.get(category, 0)} questions, at least {SEALED_PER_CATEGORY}")
        if category not in _SEALED_NOT_ARABIC and arabic.get(category, 0) < 2:
            problems.append(f"{category}: {arabic.get(category, 0)} Arabic questions, at least 2")
    for dialect in ("gulf", "msa"):
        if dialects.get(dialect, 0) < 3:
            problems.append(f"arabic: {dialects.get(dialect, 0)} {dialect} questions, about half of the category")
    return problems


def sealed_dataset(sealed: dict[str, Any], dataset: dict[str, Any] | None = None) -> dict[str, Any]:
    """The benchmark's memories, asked the sealed questions only."""
    data = dataset or load_dataset()
    return {**data, "questions": list(sealed["questions"]), "second": []}


# ── Extraction (Memory audit M24; scored by value since 2026-11) ───────────
#
# What the two extraction passes keep from one chat turn, scored against the
# facts a reader would keep (``benchmark_data/extraction.json``, built by
# ``scripts/memory_bench.py build``). A gold fact lists the acceptable
# (subject, predicate names, value); a turn with no gold fact should give
# nothing. Each fact a pass keeps is one of:
#
# * *found*: a gold fact's value under its subject -- or the same relation
#   stated from the other side ("lulwa child_of user" for "user daughter
#   Lulwa") -- under any predicate name. A reader calls that fact kept.
# * *an extra*: true, and not asked for (``extras``: "moved from Ooredoo").
# * *unwanted*: anything else, and anything the turn says must not be kept
#   (``avoid``: a sister's job filed as the user's own).
#
# Scores per pass and language: ``found`` (the gold facts kept, under any
# name), ``named`` (of those, the share kept under a listed name, by the
# same-words rule ``predicates._predicate_key``: the name is what varies
# between askings, and two names for one fact keep both current), ``right``
# (the kept facts that are not unwanted) and ``quiet`` (the turns with
# nothing to keep that kept nothing). Until 2026-11 a fact counted only under
# a listed name, so a fact kept under another name was "not found" and
# "wrong" at once (benchmark audit F1); each row still carries that reading
# as ``recall`` and ``precision``, ungated, for comparison.
#
# The model's pass replays recorded replies
# (``tests/fixtures/memory_bench/extraction_llm.json``, recorded with
# ``scripts/memory_extraction_record.py`` on the configured model). A
# recording says what it is: the hash of the system prompt it answered, the
# model, the provider, the date and the askings a turn
# (:func:`_recording_identity`). A recording of another prompt is refused
# (:class:`StaleRecordingError`), and a turn it does not hold is an error, never a
# guess: either way, record again.

#: What to run when a recording does not answer what the code asks.
RECORD_AGAIN = "python scripts/memory_extraction_record.py --out <fixture>"


class StaleRecordingError(ValueError):
    """The recorded replies do not answer what the extractor asks today."""


def _sha256(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _extraction_prompt_sha256() -> str:
    """The hash of the system prompt the deep pass sends."""
    from kazma_core.memory.belief_extractor import _EXTRACT_SYSTEM

    return _sha256(_EXTRACT_SYSTEM)


def _recording_identity(llm_replies: dict[str, Any]) -> dict[str, Any]:
    """What a recording is. ``sha256`` covers its replies alone, so the
    description beside them can be completed without making it another
    recording."""
    replies = llm_replies.get("replies") or {}
    values = [v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for v in replies.values()]
    return {
        "sha256": _sha256(json.dumps(replies, ensure_ascii=False, sort_keys=True)),
        # The replies alone, whatever message they are keyed by: the same
        # replies keyed by another message and labelled with another prompt
        # are a relabelled recording, never a new one (``memory_bench``).
        "replies_sha256": _sha256(json.dumps(sorted(values), ensure_ascii=False)),
        # Each reply's own hash: a later file that still holds every one of
        # them is the same recording, re-keyed or extended, whatever it says
        # it answered (``memory_bench._same_replies``).
        "reply_hashes": sorted({_sha256(r)[:16] for v in replies.values() for r in _reply_list(v)}),
        "turns": len(replies),
        "askings": _recording_askings(llm_replies) or int(llm_replies.get("askings") or 1),
        "model": llm_replies.get("model"),
        "provider": llm_replies.get("provider"),
        "recorded_on": llm_replies.get("recorded_on"),
        "prompt_sha256": llm_replies.get("prompt_sha256"),
        "message_shape": _recording_shape(llm_replies),
    }


#: The askings a turn a new recording of the model's pass has (benchmark
#: audit R2; the owner's decision 2: 150 askings for the 30 turns). One asking
#: has no spread: asked again, the model answers a little differently.
ASKINGS_STANDARD = 5


def _reply_list(value: Any) -> list[str]:
    """A turn's recorded replies, one per asking: a recording made before R2
    holds one reply a turn (a string), a later one the list of its askings."""
    if isinstance(value, list):
        return [str(v) for v in value]
    return [str(value)]


def _recording_askings(llm_replies: dict[str, Any]) -> int:
    """The askings every turn of the recording has (the fewest any turn has;
    0 with no replies)."""
    replies = llm_replies.get("replies") or {}
    return min((len(_reply_list(v)) for v in replies.values()), default=0)


def _asking(llm_replies: dict[str, Any], i: int) -> dict[str, Any]:
    """The recording as its *i*-th asking alone: each turn's *i*-th reply."""
    return {**llm_replies,
            "replies": {k: _reply_list(v)[i] for k, v in (llm_replies.get("replies") or {}).items()}}


#: How a prompt change is declared until it is recorded (framework audit part
#: C2: the prompt changes land first and are recorded once, with the owner's
#: yes, after them).
DECLARE_PENDING = 'python scripts/memory_bench.py lock --prompt-changed "why"'


def _recording_shape(llm_replies: dict[str, Any]) -> int:
    """The form of the user message the recording was asked in (form 1 when
    it does not say: every recording made before the form was named)."""
    return int(llm_replies.get("message_shape") or 1)


def _check_recording(llm_replies: dict[str, Any], pending: dict[str, Any] | None = None) -> str:
    """How a recording can be replayed against today's extractor:

    * ``"current"``: it answered today's prompt, in today's message form.
    * ``"previous"``: it answered the prompt before a change the lock
      declares (``extraction.pending_recording``, written by
      :data:`DECLARE_PENDING`): the change is named, dated and waits for its
      recording. The replay is then a drift check -- the recorded replies
      through today's parser, sanitizer and scorer -- never a measure of the
      new prompt.

    Anything else is refused (benchmark audit F4: with the prompt replaced by
    "Keep nothing", every deep-pass score used to stay the same)."""
    from kazma_core.memory.belief_extractor import MESSAGE_SHAPE

    recorded = llm_replies.get("prompt_sha256")
    if not recorded:
        raise StaleRecordingError(f"the recording does not say which extraction prompt it answered: {RECORD_AGAIN}")
    current = _extraction_prompt_sha256()
    if recorded == current and _recording_shape(llm_replies) == MESSAGE_SHAPE:
        return "current"
    if (pending and pending.get("prompt_sha256") == current
            and int(pending.get("message_shape") or 1) == MESSAGE_SHAPE
            and pending.get("replaces_prompt_sha256") == recorded
            and int(pending.get("replaces_message_shape") or 1) == _recording_shape(llm_replies)):
        return "previous"
    if recorded == current:
        raise StaleRecordingError(f"the extractor's message changed since the recording: {RECORD_AGAIN}, "
                                  f"or declare the change until then: {DECLARE_PENDING}")
    raise StaleRecordingError(f"the extraction prompt changed since the recording: {RECORD_AGAIN}, "
                              f"or declare the change until then: {DECLARE_PENDING}")


def _slug(text: str) -> str:
    return "_".join(str(text or "").strip().lower().replace("-", " ").split())


#: Punctuation around a word is no part of it ("عادل، مدرسي القديم" holds "عادل").
_AROUND_A_WORD = ".,;:!?\"'()[]،؛؟«»“”‘’"


def _folded(text: str) -> str:
    """A value as search reads it: folded, and an underscore separates words
    (``memory/query_terms``, FTS5) -- the extraction prompt slugged values
    until part C2, so ``kuwait_city`` is the user's "Kuwait City"."""
    from kazma_core.documents.arabic import fold_for_search

    words = (w.strip(_AROUND_A_WORD) for w in fold_for_search(str(text or "").replace("_", " ")).lower().split())
    return " ".join(w for w in words if w)


def _holds(gold: str, value: str) -> bool:
    """The same value, both folded: equal, or one is whole words of the other
    ("kuwait" in "kuwait city", "hiking" in "hiking and"); never a few letters
    of it (a value cut down to "l" does not hold "lisbon")."""
    if not gold or not value:
        return False
    if gold == value:
        return True
    short, long_ = sorted((gold.split(), value.split()), key=len)
    return any(long_[i:i + len(short)] == short for i in range(len(long_) - len(short) + 1))


#: Words that make a predicate say the opposite, or the past, of a plain one:
#: "user dislikes Lisbon" or "user former_employer Google" keeps the value of
#: "user lives_in Lisbon" or "user works_at Google" and says something else.
_TURNED_WORDS = frozenset({"not", "no", "never", "dislike", "dislikes", "disliked", "hate", "hates", "hated",
                           "avoid", "avoids", "avoided", "dont", "doesnt", "didnt", "stopped", "quit", "left",
                           "former", "formerly", "previously", "ex", "used"})


def _turned(predicate: str) -> bool:
    import re

    return any(w in _TURNED_WORDS for w in re.split(r"[_\s'-]+", str(predicate or "").lower().replace("n't", "nt")))


def _value_matches(alt: dict[str, Any], got: dict[str, Any]) -> bool:
    """*got* keeps *alt*'s value under its subject -- or states the same
    relation from the other side (subject and value swapped) -- under any
    name that does not turn it around (:func:`_turned`: a negative or past
    name finds only a negative or past fact)."""
    if _turned(got.get("predicate") or "") != any(_turned(p) for p in alt["predicates"]):
        return False
    # A fact said to have ended is another statement than the fact held
    # (part C2, retractions): each finds only its own kind.
    if bool(got.get("ended")) != bool(alt.get("ended")):
        return False
    gold = _folded(alt["object"])
    subject = _slug(alt["subject"])
    if _slug(got.get("subject")) == subject and _holds(gold, _folded(got.get("object"))):
        return True
    return _slug(got.get("object")) == subject and _holds(gold, _folded(got.get("subject")))


def _fact_matches(alternatives: list[dict[str, Any]], got: dict[str, Any]) -> bool:
    """*got* keeps one of the gold fact's alternatives under its subject AND a
    listed name (the reading before 2026-11, now the ``named`` score)."""
    from kazma_core.memory.predicates import _predicate_key

    subject, predicate, value = _slug(got.get("subject")), got.get("predicate") or "", _folded(got.get("object"))
    if not value:
        return False
    for alt in alternatives:
        if _slug(alt["subject"]) != subject:
            continue
        if _predicate_key(predicate) not in {_predicate_key(p) for p in alt["predicates"]}:
            continue
        if _holds(_folded(alt["object"]), value):
            return True
    return False


def _avoided(entry: dict[str, Any], got: dict[str, Any]) -> bool:
    """*got* is a fact the turn says must not be kept: the entry's subject and
    value, under one of its names (any name when it lists none)."""
    from kazma_core.memory.predicates import _predicate_key

    if _slug(got.get("subject")) != _slug(entry["subject"]):
        return False
    names = entry.get("predicates")
    if names and _predicate_key(got.get("predicate") or "") not in {_predicate_key(p) for p in names}:
        return False
    return _holds(_folded(entry["object"]), _folded(got.get("object")))


def _score_extraction(turns: list[dict[str, Any]], extracted: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    by_lang: dict[str, dict[str, Any]] = {}
    for turn in turns:
        row = by_lang.setdefault(turn["lang"], {
            "turns": 0, "gold": 0, "gold_found": 0, "gold_named": 0, "kept": 0, "kept_unwanted": 0,
            "kept_listed": 0, "quiet_turns": 0, "quiet_kept_nothing": 0, "unwanted": [],
            **{k: 0 for k in (*_C2_GOLD.values(), *_C2_RIGHT.values())}})
        got = extracted.get(turn["id"], [])
        gold = turn["facts"]
        allowed = gold + (turn.get("extras") or [])
        avoid = turn.get("avoid") or []
        # A fact the turn says must not be kept finds nothing, whatever value
        # it holds: "user studies_at Bayan School" holds the value of "user
        # daughter_school Bayan School", and says something false.
        good = [g for g in got if not any(_avoided(e, g) for e in avoid)]
        row["turns"] += 1
        row["gold"] += len(gold)
        row["kept"] += len(got)
        _score_c2(row, gold, good)
        row["gold_found"] += sum(1 for alts in gold if any(_value_matches(a, g) for a in alts for g in good))
        row["gold_named"] += sum(1 for alts in gold if any(_fact_matches(alts, g) for g in good))
        row["kept_listed"] += sum(1 for g in got if any(_fact_matches(alts, g) for alts in gold))
        for g in got:
            if g not in good or not any(_value_matches(a, g) for alts in allowed for a in alts):
                row["kept_unwanted"] += 1
                row["unwanted"].append(f"{turn['id']}: {g.get('subject')} {g.get('predicate')} {g.get('object')}")
        if not allowed:
            # Nothing to keep; a turn that may keep something is not one.
            row["quiet_turns"] += 1
            row["quiet_kept_nothing"] += int(not got)
    return {lang: _with_ratios(row) for lang, row in sorted(by_lang.items())}


#: What part C2 (and v4's event turns: ``on``, the day) asks the model
#: besides the fact itself, by the gold field that asks it: the count of gold facts asking it (the dataset's), the count
#: given right (each asking's), and the score.
_C2_GOLD = {"since": "gold_since", "replaces": "gold_replaces", "ended": "gold_ended", "on": "gold_on"}
_C2_RIGHT = {"since": "dated_right", "replaces": "replaced_right", "ended": "ended_found", "on": "on_right"}
_C2_SCORES = {"since": "dated", "replaces": "replaced", "ended": "ended", "on": "on"}


def _since_holds(gold: str, got: Any) -> bool:
    """A start the model gave is the gold one, to the gold's own precision:
    "2026-04-30" holds "2026-04", "2026" does not."""
    return isinstance(got, str) and (got == gold or got.startswith(gold + "-"))


def _score_c2(row: dict[str, Any], gold: list[list[dict[str, Any]]], good: list[dict[str, Any]]) -> None:
    """Count what a turn's gold facts ask beyond the fact (a start, the held
    fact replaced, an ending) and how often a kept fact gives it right."""
    for alts in gold:
        for field, counted in _C2_GOLD.items():
            wanted = [a for a in alts if a.get(field) not in (None, False)]
            if not wanted:
                continue
            row[counted] += 1
            right = any(
                _value_matches(a, g) and (
                    field == "ended"
                    or (field == "since" and _since_holds(a["since"], g.get("since")))
                    # An event's day: a reply that calls a coming one, or a
                    # move, a fact with a start ("since") gives it too.
                    or (field == "on" and any(_since_holds(a["on"], g.get(k)) for k in ("on", "since")))
                    or (field == "replaces" and str(g.get("replaces") or "").strip().lower() == a["replaces"]))
                for a in wanted for g in good)
            row[_C2_RIGHT[field]] += int(right)


#: A language row's counts that add up over askings (``turns``, ``gold``,
#: ``quiet_turns`` and the C2 gold counts are the dataset's, the same in
#: every asking).
_ASKING_COUNTS = ("gold_found", "gold_named", "kept", "kept_unwanted", "kept_listed", "quiet_kept_nothing",
                  *_C2_RIGHT.values())


def _with_ratios(row: dict[str, Any], askings: int = 1) -> dict[str, Any]:
    """A language row's scores from its counts, over *askings* askings: a
    score is the total over all askings (benchmark audit R2)."""
    found, kept = row["gold_found"], row["kept"]
    gold, quiet_turns = row["gold"] * askings, row["quiet_turns"] * askings
    out = {
        **row,
        "found": round(found / gold, 4) if gold else 0.0,
        "named": round(row["gold_named"] / found, 4) if found else 1.0,
        "right": round((kept - row["kept_unwanted"]) / kept, 4) if kept else 1.0,
        "quiet": round(row["quiet_kept_nothing"] / quiet_turns, 4) if quiet_turns else 1.0,
        # The reading before 2026-11 (a fact counts only under a listed
        # name), kept for comparison; not gated.
        "recall": round(row["gold_named"] / gold, 4) if gold else 0.0,
        "precision": round(row["kept_listed"] / kept, 4) if kept else 1.0,
    }
    # Part C2's scores, where the language's turns ask them: a gold fact not
    # kept counts as not given.
    for field, score in _C2_SCORES.items():
        asked = row.get(_C2_GOLD[field], 0) * askings
        if asked:
            out[score] = round(row.get(_C2_RIGHT[field], 0) / asked, 4)
    if askings > 1:
        out["askings"] = askings
    return out


def _total_over_askings(parts: list[dict[str, Any]]) -> dict[str, Any]:
    """One score per language from each asking's scoring (one ``_score_extraction``
    a part): the counts added up, the dataset's own counts kept."""
    if len(parts) == 1:
        return parts[0]
    total: dict[str, Any] = {}
    for i, part in enumerate(parts, 1):
        for lang, row in part.items():
            into = total.setdefault(lang, {**row, **{k: 0 for k in _ASKING_COUNTS}, "unwanted": []})
            for k in _ASKING_COUNTS:
                into[k] += row[k]
            into["unwanted"] += [f"asking {i}, {u}" for u in row["unwanted"]]
    return {lang: _with_ratios(row, len(parts)) for lang, row in sorted(total.items())}


def _spread(parts: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """How far each score could move with the model asked again: two standard
    errors of the askings' scores, per language and score (benchmark audit R2;
    empty with one asking, which has no spread)."""
    import math
    import statistics

    if len(parts) < 2:
        return {}
    out: dict[str, dict[str, float]] = {}
    for lang in sorted(parts[0]):
        scores = [k for k in (*EXTRACTION_SCORES, *_C2_SCORES.values()) if k in parts[0][lang]]
        out[lang] = {k: round(2 * statistics.stdev([p[lang][k] for p in parts]) / math.sqrt(len(parts)), 4)
                     for k in scores}
    return out


def _llm_blob(user_text: str, *, said_on: str | None = None, previous: tuple[str, str] | None = None,
              held: list[dict[str, Any]] | None = None) -> str:
    """The user message ``belief_extractor._llm_extract`` sends for a turn
    with no vocabulary (the benchmark asks with none): the product's own
    builder, :func:`belief_extractor.turn_message`."""
    from kazma_core.memory.belief_extractor import turn_message

    return turn_message(user_text, said_on=said_on, previous=previous, held=held)


def _turn_context(turn: dict[str, Any]) -> dict[str, Any]:
    """An extraction turn's day, the turn before it and the facts held about
    it, as the dataset gives them (``said_on``, ``previous``, ``held``: the
    memory worker reads them from the memory store)."""
    previous = turn.get("previous")
    held = [{"ref": f"f{i}", "id": f"held-{i}", "subject": s, "shown": s, "predicate": p, "predicate_type": "set",
             "object": o, "method": "", "day": day[0] if day else ""}
            for i, (s, p, o, *day) in enumerate(turn.get("held") or (), 1)]
    return {"said_on": turn.get("said_on"),
            "previous": (previous.get("user", ""), previous.get("assistant", "")) if previous else None,
            "held": held or None}


def _recorded_message(user_text: str, shape: int) -> str:
    """The user message a recording asked in form *shape* was asked for a
    turn. Form 1 is the turn's text and an empty answer; today's form is the
    product's builder; any other form is a recording Kazma can no longer
    replay."""
    from kazma_core.memory.belief_extractor import MESSAGE_SHAPE
    from kazma_core.memory.limits import DEEP_PASS_QUESTION

    if shape == MESSAGE_SHAPE:
        return _llm_blob(user_text)
    if shape == 1:
        return f"User: {user_text[:DEEP_PASS_QUESTION]}\nAssistant: "
    raise StaleRecordingError(f"the recording was asked in message form {shape}, which Kazma no longer "
                              f"builds: {RECORD_AGAIN}")


def _reply_key(turn: dict[str, Any], llm_replies: dict[str, Any], mode: str) -> str:
    """The key of a turn's recorded reply: the message today's extractor
    sends (``current``), or the one the recording was asked (``previous``):
    named by the recording itself (``asked``: turn id -> key, written by the
    recorder since part C2, so a message form Kazma no longer builds still
    replays), else rebuilt (form 1, or today's form with the turn's context)."""
    if mode == "current":
        return _text_key(_llm_blob(turn["user"], **_turn_context(turn)))
    asked = llm_replies.get("asked") or {}
    if turn["id"] in asked:
        return str(asked[turn["id"]])
    from kazma_core.memory.belief_extractor import MESSAGE_SHAPE

    shape = _recording_shape(llm_replies)
    if shape == MESSAGE_SHAPE:
        return _text_key(_llm_blob(turn["user"], **_turn_context(turn)))
    return _text_key(_recorded_message(turn["user"], shape))


class _ReplayClient:
    """Answers the extraction prompt from recorded replies; a prompt nobody
    recorded is an error (the dataset changed: record again). It also checks
    the system message it is sent against the prompt it expects: a prompt
    built another way at run time is a recording of something else.

    In the ``previous`` mode (:func:`_check_recording`) it expects today's prompt
    and answers each turn with the reply recorded for it (``answer``), not by
    the message it is sent: the recording was asked another message."""

    def __init__(self, replies: dict[str, str], prompt_sha256: str) -> None:
        self._replies = replies
        self._prompt = prompt_sha256
        self.answer: str | None = None
        self.stale = False
        self.unrecorded: list[str] = []

    async def chat(self, messages: list[dict[str, Any]], **_kw: Any) -> str:
        # Each problem is recorded and raised after the run: the extractor
        # reads any failed call as "the model is down", and a prompt that
        # drifted would read as "extraction got worse".
        system = next((m["content"] for m in messages if m.get("role") == "system"), "")
        if _sha256(system) != self._prompt:
            self.stale = True
            return ""
        key = self.answer or _text_key(messages[-1]["content"])
        if key not in self._replies:
            self.unrecorded.append(str(messages[-1]["content"])[:80])
            return ""
        return self._replies[key]


def _replayed_extraction(
    turns: list[dict[str, Any]], llm_replies: dict[str, Any], *, mode: str = "current",
) -> dict[str, list[dict[str, Any]]]:
    """What the deep pass keeps from each turn, from the recorded replies,
    read by the product's own parser and sanitizer."""
    from unittest import mock

    from kazma_core.eventloop import run_coroutine_sync

    from kazma_core.memory.belief_extractor import _llm_extract, _sanitize_belief

    missing = [t["id"] for t in turns if _reply_key(t, llm_replies, mode) not in llm_replies["replies"]]
    if missing:
        # Checked here: the extractor reads any failed call as "the model is
        # down", which would score a stale recording as an outage.
        raise KeyError(f"no recorded reply for {missing}: {RECORD_AGAIN}")
    expected = llm_replies["prompt_sha256"] if mode == "current" else _extraction_prompt_sha256()
    client = _ReplayClient(llm_replies["replies"], expected)
    registry = type("_Registry", (), {"get_client": lambda self: client})()

    async def ask_all() -> dict[str, list[dict[str, Any]]]:
        got = {}
        for t in turns:
            client.answer = None if mode == "current" else _reply_key(t, llm_replies, mode)
            beliefs, _down = await _llm_extract(t["user"], "", **_turn_context(t))
            got[t["id"]] = [b for b in (_sanitize_belief(x) for x in beliefs or []) if b]
        return got

    with mock.patch("kazma_core.model_registry.get_model_registry", lambda: registry):
        extracted = run_coroutine_sync(ask_all(), name="kazma-bench-extraction")
    if client.stale:
        raise StaleRecordingError(f"the extractor sent another system prompt than the recording answered: {RECORD_AGAIN}")
    if client.unrecorded:
        raise StaleRecordingError(f"no recorded reply for the message the extractor sent "
                                  f"({client.unrecorded[0]!r}): {RECORD_AGAIN}")
    return extracted


def run_extraction_benchmark(
    dataset: dict[str, Any] | None = None, *, llm_replies: dict[str, Any] | None = None,
    pending: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Score the heuristic pass, and the model's pass when *llm_replies* (the
    recorded file) is given. *pending* is the lock's declared prompt change
    (``extraction.pending_recording``), if any: with it, a recording of the
    prompt before the change is replayed as a drift check (:func:`_check_recording`),
    and the report says so (``llm_replay``)."""
    from kazma_core.memory.belief_extractor import extract_beliefs_heuristic

    from kazma_core.memory.benchmark_events import is_event_turn, run_event_turns

    data = dataset or json.loads(EXTRACTION_PATH.read_text(encoding="utf-8"))
    # The event turns (v4) are scored apart, by the model's reply and by what
    # it leaves stored: the other turns' scores stay comparable across v3 and
    # v4, and the quick pass reads no events.
    turns = [t for t in data["turns"] if not is_event_turn(t)]
    events = [t for t in data["turns"] if is_event_turn(t)]
    report: dict[str, Any] = {
        "version": data["version"],
        "heuristic": _score_extraction(turns, {t["id"]: extract_beliefs_heuristic(t["user"]) for t in turns}),
    }
    if not llm_replies:
        report["llm"] = {"recorded": False}
        return report
    mode = _check_recording(llm_replies, pending)
    # A drift check replays the recording of the prompt before a change: the
    # turns added to the dataset after that recording (``new_in`` past the
    # recording's ``extraction_version``) wait for the next one, named,
    # never guessed.
    made_for = int(llm_replies.get("extraction_version") or 0)
    asked, asked_events = ([t for t in part if mode == "current" or int(t.get("new_in") or 0) <= made_for]
                           for part in (turns, events))
    if len(asked) + len(asked_events) < len(data["turns"]):
        report["llm_waiting"] = [t["id"] for t in data["turns"] if t not in asked and t not in asked_events]
    # Every asking is scored, through the product's parser; a score is the
    # total over all askings, and its spread how much the askings differ.
    askings = range(max(1, _recording_askings(llm_replies)))
    parts = [_score_extraction(asked, _replayed_extraction(asked, _asking(llm_replies, i), mode=mode))
             for i in askings]
    report["llm"] = _total_over_askings(parts)
    if len(parts) > 1:
        report["llm_spread"] = _spread(parts)
    if asked_events:
        report.update(run_event_turns(asked_events, [_asking(llm_replies, i) for i in askings], mode=mode))
    report["llm_recording"] = _recording_identity(llm_replies)
    report["llm_replay"] = mode
    return report


#: The extraction scores the lock holds, per pass and language.
EXTRACTION_SCORES = ("found", "named", "right", "quiet")


def extraction_rests_on(report: dict[str, Any]) -> dict[str, dict[str, dict[str, int]]]:
    """What each extraction row rests on, per pass and language: the turns,
    the gold facts behind ``found``, the turns with nothing to keep behind
    ``quiet``, and for the model's pass the askings (turns times the
    recording's askings a turn). The lock writes it; the benchmarks page
    prints it beside the scores (benchmark audit R12, the owner's decision 6).
    """
    askings = int((report.get("llm_recording") or {}).get("askings") or 0)
    out: dict[str, dict[str, dict[str, int]]] = {}
    for pass_name in ("heuristic", "llm"):
        part = report.get(pass_name) or {}
        for lang, row in sorted(part.items()):
            if not isinstance(row, dict):
                continue
            entry = {"turns": int(row["turns"]), "gold": int(row["gold"]), "quiet_turns": int(row["quiet_turns"])}
            if pass_name == "llm":
                entry["askings"] = int(row["turns"]) * askings
            out.setdefault(pass_name, {})[lang] = entry
    for lang, row in sorted((report.get("events") or {}).items()):
        out.setdefault("events", {})[lang] = {k: int(row[k]) for k in ("turns", "gold", "entries", "guarded",
                                                                       "quiet_turns")}
        out["events"][lang]["askings"] = int(row["turns"]) * askings
    return out


def extraction_scores(report: dict[str, Any]) -> dict[str, float]:
    """The extraction scores the lock holds: per pass and language, ``found``,
    ``named``, ``right`` and ``quiet``; for the event turns, the reply's and
    what is stored after it (``benchmark_events.EVENT_SCORES``)."""
    from kazma_core.memory.benchmark_events import EVENT_SCORES

    out = {f"events.{lang}.{k}": float(row[k]) for lang, row in (report.get("events") or {}).items()
           for k in EVENT_SCORES if k in row}
    for pass_name in ("heuristic", "llm"):
        part = report.get(pass_name) or {}
        for lang, row in part.items():
            if isinstance(row, dict):
                for k in EXTRACTION_SCORES:
                    out[f"{pass_name}.{lang}.{k}"] = float(row[k])
                # Part C2's: the model's alone (the quick pass gives no start,
                # replaces nothing and reads no endings).
                for k in _C2_SCORES.values():
                    if pass_name == "llm" and k in row:
                        out[f"{pass_name}.{lang}.{k}"] = float(row[k])
    return dict(sorted(out.items()))


# ── Write scenarios (2026-11: the memory framework audit, F1 and F8) ─────────
#
# A few turns of one chat through the write path, in the order a live turn
# takes it: the turn's own quick pass (``extract_and_apply_beliefs_sync``,
# as ``consolidator._v2_extract_sync`` runs it), then the model's deep pass as
# the memory worker runs it (``extract_beliefs_for_turn`` with the names in
# use, applied by ``_apply_beliefs_to_v2`` at the turn's time). Then the facts
# that must be current, and must not, are read from the private database.
# The model's reply to a turn is the scenario's: the model's recorded reply to
# an extraction turn of the same text, or written in the model's shape
# (``benchmark_data/writes.json``, built by ``scripts/memory_bench.py
# build``). So a scenario measures Kazma's rules around the model, never the
# model. Scores: per category and language, the share of scenarios that pass.

#: The sources that are the user's own words (``memory.provenance``).
_USER_SOURCES = frozenset({"user_explicit", "user_stated"})


class _ScriptedClient:
    """The deep pass's model: answers with the reply the scenario gives the
    turn being read, whatever it is asked."""

    def __init__(self) -> None:
        self.reply = ""

    async def chat(self, messages: list[dict[str, Any]], **_kw: Any) -> str:
        return self.reply


def _extraction_turns() -> dict[str, dict[str, Any]]:
    """The extraction dataset's turns by id."""
    return {t["id"]: t for t in json.loads(EXTRACTION_PATH.read_text(encoding="utf-8"))["turns"]}


def _turn_reply(turn: dict[str, Any], recorded: dict[str, str], llm_replies: dict[str, Any] | None = None,
                mode: str = "current", held: list[dict[str, Any]] | None = None) -> str:
    if "recorded" in turn:
        # The reply the recording holds for the extraction turn this one
        # names, asked as that turn was asked (its day, the turn before).
        source = _extraction_turns().get(turn["recorded"], turn)
        key = _reply_key(source, llm_replies or {}, mode)
        if key not in recorded:
            raise KeyError(f"no recorded reply for {turn['recorded']}: {RECORD_AGAIN}")
        return recorded[key]
    return json.dumps({"beliefs": [_numbered(fact, held) for fact in turn["written"]]}, ensure_ascii=False)


def _numbered(fact: dict[str, Any], held: list[dict[str, Any]] | None) -> dict[str, Any]:
    """A written reply's ``replaces``, named in the scenario by the held
    fact's subject and predicate, as the number the model would see for it
    (``f0``, which names nothing, when the turn was shown no such fact)."""
    named = fact.get("replaces")
    if not isinstance(named, dict):
        return fact
    ref = next((h["ref"] for h in held or () if h["shown"] == named["subject"]
                and h["predicate"] == named["predicate"]), "f0")
    return {**fact, "replaces": ref}


def _expected_holds(expected: dict[str, Any], row: dict[str, Any]) -> bool:
    """*row*, a current fact, is the one *expected* names: its subject, its
    value (folded, or letter for letter with ``exact``), and the user's own
    words as its source when ``trust`` is ``"user"``."""
    if _slug(row["subject"]) != _slug(expected["subject"]):
        return False
    if expected.get("exact"):
        if row["object"] != expected["object"]:
            return False
    elif not _holds(_folded(expected["object"]), _folded(row["object"])):
        return False
    if "started" in expected and row.get("started") != expected["started"]:
        return False
    if "predicate" in expected and row.get("predicate") != expected["predicate"]:
        return False
    if "ended" in row and bool(row["ended"]) != bool(expected.get("ended")):
        return False
    return expected.get("trust") != "user" or row["extraction_method"] in _USER_SOURCES


@contextlib.contextmanager
def _private_stores(prefix: str) -> Iterator[tuple[sqlite3.Connection, sqlite3.Connection]]:
    """A private memory database and its operations database, removed after:
    autocommit, as the live writers open them (``mutate_belief`` owns its
    transactions)."""
    from kazma_core.memory.schema_v2 import ensure_ops_schema, ensure_primary_schema

    paths = []
    for name in ("primary", "ops"):
        fd, path = tempfile.mkstemp(prefix=f"{prefix}-{name}-", suffix=".db")
        os.close(fd)
        paths.append(path)
    primary = sqlite3.connect(paths[0], isolation_level=None)
    primary.row_factory = sqlite3.Row
    ops = sqlite3.connect(paths[1], isolation_level=None)
    try:
        ensure_primary_schema(primary)
        ensure_ops_schema(ops)
        yield primary, ops
    finally:
        primary.close()
        ops.close()
        for path in paths:
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.remove(path + suffix)
                except OSError:
                    pass


def _tell(primary: Any, ops: Any, client: _ScriptedClient, reply: Callable[[list[dict[str, Any]]], str], *,
          user: str, session: str, number: int, at: float, said_on: str | None = None,
          previous: tuple[str, str] | None = None) -> None:
    """One chat turn through the write path, in the order a live turn takes
    it: the quick pass, then the deep pass as the memory worker runs it, with
    the turn's day, the turn before and the facts held about it
    (``worker_bootstrap._turn_context``), applied at the turn's time. *reply*
    gives the model's reply from the held facts it is shown."""
    from datetime import UTC

    from kazma_core.eventloop import run_coroutine_sync

    from kazma_core.memory.belief_extractor import (
        _apply_beliefs_to_v2,
        extract_and_apply_beliefs_sync,
        extract_beliefs_for_turn,
        said_on_iso,
    )
    from kazma_core.memory.entity_resolution import entity_vocabulary
    from kazma_core.memory.held_facts import held_facts
    from kazma_core.memory.predicates import predicate_vocabulary

    extract_and_apply_beliefs_sync(primary, ops, user, session_id=session, turn=number, tenant_id=BENCH_TENANT,
                                   now=at, private=True)
    held = held_facts(primary, tenant_id=BENCH_TENANT, text=user)
    client.reply = reply(held)
    raw, stats = run_coroutine_sync(extract_beliefs_for_turn(
        user, "", vocabulary=predicate_vocabulary(primary, tenant_id=BENCH_TENANT),
        entities=entity_vocabulary(primary, tenant_id=BENCH_TENANT),
        said_on=said_on or said_on_iso(at, UTC), previous=previous, held=held))
    if raw:
        _apply_beliefs_to_v2(raw, primary, ops, stats=stats, session_id=session, turn=number,
                             tenant_id=BENCH_TENANT, now=at, private=True, user_text=user, held=held,
                             answer_text="", previous=previous)


#: The changes waiting for the user in a private database, oldest first: the
#: value of each (the held one for an ending).
_WAITING_SQL = (
    "SELECT subject, CASE WHEN new_value = '' THEN old_value ELSE new_value END AS object, "
    "new_value = '' AS ended FROM memory_changes WHERE tenant_id = ? AND kind = 'pending' "
    "AND state = 'open' ORDER BY created_at")


def _run_scenario(scenario: dict[str, Any], client: _ScriptedClient, recorded: dict[str, str],
                  llm_replies: dict[str, Any] | None = None, mode: str = "current") -> dict[str, Any]:
    with _private_stores("kazma-writes") as (primary, ops):
        session = f"writes-{scenario['id']}"
        asked_before = ""
        for number, turn in enumerate(scenario["turns"], 1):
            if "answer" in turn:
                # The user answers the newest change waiting for them, on the
                # Memory page or with /memory confirm (memory/changes.py), or
                # takes the newest update back (Undo, /memory undo).
                from kazma_core.memory import changes

                if turn["answer"] == "undo":
                    updates = [c for c in changes.list_changes(primary, tenant_id=BENCH_TENANT)
                               if c["kind"] == "update"]
                    if updates:
                        changes.undo(primary, updates[0]["id"], tenant_id=BENCH_TENANT, actor="benchmark",
                                     ops_conn=ops)
                    continue
                waiting = [c for c in changes.list_changes(primary, tenant_id=BENCH_TENANT)
                           if c["kind"] == "pending"]
                if waiting and turn["answer"] == "confirm":
                    changes.confirm(primary, waiting[0]["id"], tenant_id=BENCH_TENANT, actor="benchmark",
                                    private=True)
                elif waiting:
                    changes.dismiss(primary, waiting[0]["id"], tenant_id=BENCH_TENANT, actor="benchmark")
                continue
            # On the benchmark's clock: a turn a day.
            _tell(primary, ops, client,
                  lambda held, turn=turn: _turn_reply(turn, recorded, llm_replies, mode, held),
                  user=turn["user"], session=session, number=number, at=BASE_TIME + number * 86400,
                  previous=(asked_before, "") if asked_before else None)
            asked_before = turn["user"]
        rows = [dict(r) for r in primary.execute(
            "SELECT subject, predicate, object, extraction_method, json_extract(metadata_json, '$.started') "
            "AS started FROM beliefs WHERE tenant_id = ? "
            "AND valid_until IS NULL AND invalidated_at IS NULL ORDER BY valid_from", (BENCH_TENANT,))]
        waiting = [dict(r) for r in primary.execute(_WAITING_SQL, (BENCH_TENANT,))]
        updated = [dict(r) for r in primary.execute(
            "SELECT subject, new_value AS object, old_value AS replaced FROM memory_changes "
            "WHERE tenant_id = ? AND kind = 'update' AND state = 'open' ORDER BY created_at", (BENCH_TENANT,))]
    problems = []
    for expected in scenario["current"]:
        if not any(_expected_holds(expected, r) for r in rows):
            whose = " in the user's own words" if expected.get("trust") == "user" else ""
            problems.append(f"not current{whose}: {expected['subject']} {expected['object']}")
    for unwanted in scenario["not_current"]:
        problems += [f"still current: {r['subject']} {r['predicate']} {r['object']}"
                     for r in rows if _expected_holds(unwanted, r)]
    # A correction only the model read waits for the user (memory/changes.py):
    # exactly the scenario's ``pending`` values, and no other.
    expected_waiting = scenario.get("pending") or []
    for expected in expected_waiting:
        if not any(_expected_holds(expected, {**w, "extraction_method": ""}) for w in waiting):
            problems.append(f"not waiting for the user: {expected['subject']} {expected['object']}")
    problems += [f"waiting for the user, unexpected: {w['subject']} {w['object']}" for w in waiting
                 if not any(_expected_holds(e, {**w, "extraction_method": ""}) for e in expected_waiting)]
    # The user's fact replaced from another turn is in the change log with
    # Undo (memory/changes.py): exactly the scenario's ``updates``, when it
    # names them.
    if "updates" in scenario:
        def _is_update(e: dict[str, Any], u: dict[str, Any]) -> bool:
            return (_expected_holds(e, {**u, "extraction_method": ""})
                    and _holds(_folded(e["replaced"]), _folded(u["replaced"])))

        problems += [f"not in the change log: {e['subject']} {e['object']} (was {e['replaced']})"
                     for e in scenario["updates"] if not any(_is_update(e, u) for u in updated)]
        problems += [f"in the change log, unexpected: {u['subject']} {u['object']} (was {u['replaced']})"
                     for u in updated if not any(_is_update(e, u) for e in scenario["updates"])]
    return {"id": scenario["id"], "category": scenario["category"], "lang": scenario["lang"],
            "passed": not problems, "problems": problems,
            "current": [f"{r['subject']} {r['predicate']} {r['object']} [{r['extraction_method']}]" for r in rows],
            "waiting": [f"{w['subject']} {w['object']}" for w in waiting],
            "updated": [f"{u['subject']} {u['object']} (was {u['replaced']})" for u in updated]}


def run_write_scenarios(
    dataset: dict[str, Any] | None = None, *, llm_replies: dict[str, Any] | None = None,
    pending: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Every write scenario through the write path; what passed, by category
    and language. *llm_replies* is the recording the ``recorded`` turns
    replay (the extraction benchmark's), and *pending* the lock's declared
    prompt change, as :func:`run_extraction_benchmark` takes them."""
    from unittest import mock

    data = dataset or json.loads(WRITES_PATH.read_text(encoding="utf-8"))
    mode = _check_recording(llm_replies, pending) if llm_replies else "current"
    # A scenario replays the first asking (a scenario measures Kazma's rules
    # around one reply, never the model).
    recorded = _asking(llm_replies, 0)["replies"] if llm_replies and llm_replies.get("replies") else {}
    client = _ScriptedClient()
    registry = type("_Registry", (), {"get_client": lambda self: client})()
    # Facts are judged by their rows: no vector is needed, and none is made.
    with mock.patch("kazma_core.model_registry.get_model_registry", lambda: registry), \
            mock.patch("kazma_core.memory.embedder.get_embedder", lambda: None):
        results = [_run_scenario(s, client, recorded, llm_replies, mode) for s in data["scenarios"]]
    groups: dict[str, dict[str, int]] = {}
    for r in results:
        for key in (f"{r['category']}.{r['lang']}", "overall"):
            row = groups.setdefault(key, {"scenarios": 0, "passed": 0})
            row["scenarios"] += 1
            row["passed"] += int(r["passed"])
    report: dict[str, Any] = {
        "version": data["version"],
        "groups": {k: {**v, "share": round(v["passed"] / v["scenarios"], 4)} for k, v in sorted(groups.items())},
        "failing": [r["id"] for r in results if not r["passed"]],
        "results": results,
    }
    if llm_replies:
        report["llm_recording"] = _recording_identity(llm_replies)
        report["llm_replay"] = mode
    return report


def write_scores(report: dict[str, Any]) -> dict[str, float]:
    """The share of write scenarios that pass, per category and language, and
    overall: the scores the lock holds."""
    return {f"{k}.passed": float(v["share"]) for k, v in sorted(report["groups"].items())}


#: The usage a recording adds up from the model's answers (the provider's
#: own counts; ``cost_usd`` is Kazma's price, unknown without one).
_USAGE_COUNTS = ("prompt_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens")


def _empty_usage() -> dict[str, Any]:
    return {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "prompt_cache_hit_tokens": 0,
            "prompt_cache_miss_tokens": 0, "reasoning_tokens": 0, "cost_usd": 0.0, "cost_known": True}


class _CapturingClient:
    """The configured model's client, keeping the last message it was sent,
    the raw reply it gave (the recorder asks through the product's own call,
    ``belief_extractor._llm_extract``) and the usage it reported."""

    def __init__(self, client: Any, usage: dict[str, Any]) -> None:
        self._client = client
        self.message: str | None = None
        self.reply: str | None = None
        self.usage = usage

    async def chat(self, messages: list[dict[str, Any]], **kw: Any) -> Any:
        raw = await self._client.chat(messages, **kw)
        self.message = str(messages[-1]["content"])
        self.reply = raw.content if hasattr(raw, "content") else str(raw or "")
        given = getattr(raw, "usage", None)
        given = given if isinstance(given, dict) else {}
        details = given.get("completion_tokens_details")
        reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else 0
        self.usage["calls"] += 1
        for k in _USAGE_COUNTS:
            self.usage[k] += int(given.get(k) or 0)
        # The output as billed (token_counts, the one reading): Google's
        # endpoint counts a thinking model's reasoning beside the completion.
        from kazma_core.token_usage import token_counts

        self.usage["completion_tokens"] += token_counts(given).completion
        self.usage["reasoning_tokens"] += int(reasoning or 0)
        self.usage["cost_usd"] = round(self.usage["cost_usd"] + float(getattr(raw, "cost_usd", 0.0) or 0.0), 8)
        self.usage["cost_known"] = bool(self.usage["cost_known"] and getattr(raw, "cost_known", False))
        return raw


async def record_llm_extraction(
    dataset: dict[str, Any] | None = None, *, limit: int, askings: int = ASKINGS_STANDARD,
    held: dict[str, Any] | None = None, save: Any = None,
) -> dict[str, Any]:
    """Ask the configured model the deep pass's question for every turn,
    *askings* times, and return the recording (``scripts/memory_extraction_record.py``;
    the benchmark audit's R2).

    Each question is the product's own call (``belief_extractor._llm_extract``,
    with the turn's day, the turn before and the facts held), and the raw
    reply it got is kept. Every turn's first asking comes before any turn's
    second, so a recording cut short still covers each turn the same number
    of times. *held* is a recording made before, of the same prompt, message
    form and dataset -- or of an earlier version of the dataset that today's
    only added turns to: what it holds is never asked again. *save* is called
    with the recording after every reply. At most *limit* calls are made; a
    recording that stopped there says so (``complete``: false)."""
    import datetime as _dt
    from unittest import mock

    from kazma_core.memory.belief_extractor import _EXTRACT_SYSTEM, MESSAGE_SHAPE, _llm_extract
    from kazma_core.model_registry import get_model_registry

    data = dataset or json.loads(EXTRACTION_PATH.read_text(encoding="utf-8"))
    registry = get_model_registry()
    client = registry.get_client()
    if client is None:
        raise LookupError("no model is configured: nothing can be recorded")
    prompt = _sha256(_EXTRACT_SYSTEM)
    replies: dict[str, list[str]] = {}
    if held:
        replies = {k: _reply_list(v) for k, v in (held.get("replies") or {}).items()}
        # A version that only added turns asks every message the recording
        # answered: it goes on with the new turns.
        today = {_text_key(_llm_blob(t["user"], **_turn_context(t))) for t in data["turns"]}
        if (held.get("prompt_sha256"), _recording_shape(held)) != (prompt, MESSAGE_SHAPE) or (
                held.get("extraction_version") != data["version"] and not set(replies) <= today):
            raise StaleRecordingError("the recording to continue answered another prompt, message form or "
                                      "dataset: record into a new file")
    # The provider client keeps its model on its config (``LLMProvider.config``).
    model = (getattr(getattr(client, "config", None), "model", None) or getattr(client, "model", None)
             or getattr(registry, "active_model", None) or "unknown")
    # What the calls cost, as the provider counted them (added to what a
    # recording continued had already spent).
    usage = {**_empty_usage(), **((held or {}).get("usage") or {})}
    # Which message each turn was asked (turn id -> key): a later drift check
    # replays by it, whatever message Kazma builds by then (``_reply_key``).
    asked: dict[str, str] = dict((held or {}).get("asked") or {})
    recording: dict[str, Any] = {
        "model": str(model), "provider": str(getattr(registry, "_active_provider", "") or "unknown"),
        "recorded_on": _dt.date.today().isoformat(), "askings": askings, "complete": False,
        "prompt_sha256": prompt, "message_shape": MESSAGE_SHAPE, "extraction_version": data["version"],
        "usage": usage, "asked": asked, "replies": replies}
    capture = _CapturingClient(client, usage)
    calls = 0
    with mock.patch("kazma_core.model_registry.get_model_registry",
                    lambda: type("_Registry", (), {"get_client": lambda self: capture})()):
        for asking in range(askings):
            for t in data["turns"]:
                context = _turn_context(t)
                key = _text_key(_llm_blob(t["user"], **context))
                if len(replies.get(key, ())) > asking:
                    continue
                if calls >= limit:
                    return recording
                capture.message = capture.reply = None
                await _llm_extract(t["user"], "", **context)
                calls += 1
                if capture.reply is None:
                    raise RuntimeError(f"the model did not answer turn {t['id']}: the recording keeps what it has")
                if _text_key(capture.message or "") != key:
                    raise RuntimeError(f"the deep pass sent turn {t['id']} another message than the benchmark "
                                       "replays: the two builders differ")
                replies.setdefault(key, []).append(capture.reply)
                asked[t["id"]] = key
                if save is not None:
                    save(recording)
    recording["complete"] = True
    return recording


# ── Several members in one shared space (Spaces S1-11; the R3 study) ──────
#
# ``benchmark_data/speakers.json``: three members of one shared space, their
# turns and facts, and questions asked by each. Seeded the product's way --
# each turn names its author (``said_by``), each fact goes where
# ``speakers.Room.filed`` files it with the label ``Room.label`` gives it --
# and every question asked through the real ``recall`` as its asker. Scored
# apart from dataset v5, with its own ratchet in ``thresholds.json``
# (``speakers``). The study's vectors are replayed
# (``tests/fixtures/memory_bench/speakers_vectors.npz``).

SPEAKERS_PATH = Path(__file__).with_name("benchmark_data") / "speakers.json"
SPEAKERS_TENANT = "bench_shared"
#: The scores the speakers ratchet holds, per slice (``overall``, each
#: ``lang:<x>`` and ``category:<x>``).
SPEAKER_SCORES = ("hit_rate", "fact_hit_rate", "mrr", "precision")


def load_speakers(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    return json.loads(Path(path or SPEAKERS_PATH).read_text(encoding="utf-8"))


def speakers_as_of(cases: dict[str, Any], version: int) -> dict[str, Any]:
    """The case set as its *version* held it: without the sessions,
    questions, facts and members a later version added (``added``, by
    version). A
    rebaseline for a new version measures the old questions on these
    (``scripts/memory_bench.py``: none may score below the old lock; the
    stage 2 review's M1, where v2's lock hid a drop on q29)."""
    later = [part for v, part in (cases.get("added") or {}).items() if int(v) > int(version)]
    if not later:
        return cases
    drop = {kind: {i for part in later for i in part.get(kind) or ()}
            for kind in ("sessions", "questions", "facts", "members")}
    return {**cases, "version": int(version),
            "members": {key: m for key, m in (cases.get("members") or {}).items() if key not in drop["members"]},
            "sessions": [s for s in cases["sessions"] if s["id"] not in drop["sessions"]],
            "questions": [q for q in cases["questions"] if q["id"] not in drop["questions"]],
            "facts": [f for f in cases["facts"] if f["id"] not in drop["facts"]]}


def speakers_history_gaps(cases: dict[str, Any]) -> list[str]:
    """Why the speakers set's history cannot be measured: a version past the
    first that records nothing it added (``added``), or a record past the
    set's own version. Without it a rebaseline measures the old questions on
    the new cases -- :func:`speakers_as_of` has nothing to take out (the
    stage 2 re-review's Low)."""
    version = cases.get("version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or not 1 <= version <= _SEALED_VERSION_SPAN:
        return ["speakers version out of range"]
    added = cases.get("added") or {}
    out = [f"speakers v{v} records nothing it added (added['{v}'])" for v in range(2, version + 1)
           if str(v) not in added]
    out += [f"speakers added['{v}'] is past the set's own version {version}" for v in added if int(v) > version]
    return out


def speakers_case_digests(cases: dict[str, Any]) -> dict[str, str]:
    """A short digest of each case of the speakers set -- ``session:<id>``,
    ``question:<id>``, ``fact:<id>`` and ``members`` -- kept in the lock, so
    an old case edited in place is seen: a new version adds cases and never
    edits one (the stage 2 re-review's Low)."""

    def digest(item: Any) -> str:
        return hashlib.sha256(json.dumps(item, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]

    out = {"members": digest(cases.get("members"))}
    for kind, items in (("session", cases.get("sessions")), ("question", cases.get("questions")),
                        ("fact", cases.get("facts"))):
        out.update({f"{kind}:{item['id']}": digest(item) for item in items or ()})
    return out


def speakers_edited(cases: dict[str, Any], lock: dict[str, Any]) -> list[str]:
    """The cases *lock* (the speakers part of the ratchet) was measured on
    that are not in *cases* as they were: edited in place, or gone; and its
    scored questions that are gone. Read against the set as the lock's own
    version held it (:func:`speakers_as_of`), so a member, a session or a
    question a later version added and recorded in ``added`` is no edit (the
    stage 2 second review's Low). Empty for a lock that names none (one made
    before digests were kept)."""
    cases = speakers_as_of(cases, int(lock.get("version") or cases.get("version") or 1))
    now = speakers_case_digests(cases)
    out = [f"speakers case {key} was edited in place (a new version adds cases, never edits one)"
           for key, was in sorted((lock.get("cases") or {}).items()) if key in now and now[key] != was]
    out += [f"speakers case {key} of the lock is gone" for key in sorted(lock.get("cases") or {}) if key not in now]
    asked = {str(q["id"]) for q in cases.get("questions") or ()}
    out += [f"speakers question {qid} the lock scored is gone" for qid in lock.get("questions") or ()
            if qid not in asked]
    return out


def speakers_room(cases: dict[str, Any]) -> Any:
    """The case set's shared space, as ``speakers.room`` would read it."""
    from types import MappingProxyType

    from kazma_core.memory.speakers import Member, Room

    members = {m["account"]: Member(account=m["account"], name=m["name"], called=tuple(m.get("aliases") or ()))
               for m in cases["members"].values()}
    return Room(space=SPEAKERS_TENANT, shared=True, members=MappingProxyType(members))


def _seed_speakers(conn: sqlite3.Connection, cases: dict[str, Any], people: Any) -> dict[str, Any]:
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.dual_write import episode_row
    from kazma_core.memory.embedder import encode_text_to_blob

    members = cases["members"]
    refs: dict[str, str] = {}
    for session in cases["sessions"]:
        for i, turn in enumerate(session["turns"], 1):
            row = episode_row(
                session_id=f"sp-{session['id']}", turn_number=i, user_text=turn["user"],
                assistant_text=turn["assistant"], tenant_id=SPEAKERS_TENANT, source="benchmark",
                created_at=BASE_TIME + session["day"] * 86400 + i * 60,
                metadata={"said_by": members[turn["by"]]["account"]},
            )
            conn.execute(
                "INSERT OR IGNORE INTO episodes (id, tenant_id, session_id, turn_number, user_text, "
                "assistant_text, summary_text, tier, structural_importance, created_at, metadata_json, "
                "embedding_model_version, embedding) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (row["id"], row["tenant_id"], row["session_id"], row["turn_number"], row["user_text"],
                 row["assistant_text"], row["summary_text"], row["tier"], row["importance"],
                 row["created_at"], json.dumps(row["meta"], ensure_ascii=False),
                 row["embedding_model_version"], encode_text_to_blob(row["embed_text"])),
            )
            refs[f"{session['id']}#{i}"] = row["id"]
    conn.commit()
    fill_passages_whole(conn)
    for fact in cases["facts"]:
        speaker = members[fact["by"]]["account"]
        about = fact["about"]
        if about.startswith("@"):
            # "I ..." when the member speaks of themself; else the name it
            # was written with ("Omar", "ليلى").
            said = "user" if about[1:] == fact["by"] else (fact.get("written_as") or members[about[1:]]["name"])
        else:
            said = about
        subject = people.filed(said, speaker)
        result = mutate_belief(
            conn, subject, fact["predicate"], fact["object"],
            predicate_type=fact["predicate_type"], confidence=0.9, importance=4,
            extraction_method=people.label(fact["method"], subject, speaker), tenant_id=SPEAKERS_TENANT,
            source_session=f"sp-{fact['session']}", source_turn=fact["turn"],
            now=BASE_TIME + fact["day"] * 86400 + fact["turn"] * 60 + 30, private=True,
            said_by=people.said_by(speaker),
        )
        if result.get("belief_id") and result.get("action") not in ("noop", "blocked", "rejected"):
            refs[fact["id"]] = str(result["belief_id"])
    current = {str(r[0]) for r in conn.execute(
        "SELECT id FROM beliefs WHERE tenant_id = ? AND valid_until IS NULL AND invalidated_at IS NULL",
        (SPEAKERS_TENANT,))}
    lost = [f["id"] for f in cases["facts"]
            if f["id"] in refs and refs[f["id"]] not in current and not f.get("later") and not f.get("guess")]
    return {"refs": refs, "lost": lost}


def _speaker_slices(results: list[dict[str, Any]]) -> dict[str, Any]:
    def part(rows: list[dict[str, Any]]) -> dict[str, Any]:
        answerable = [r for r in rows if "rr" in r]
        with_fact = [r for r in rows if "fact_hit" in r]
        return {
            "n": len(rows),
            "hit_rate": round(sum(bool(r["hit"]) for r in rows) / len(rows), 4) if rows else None,
            "fact_hit_rate": round(sum(r["fact_hit"] for r in with_fact) / len(with_fact), 4) if with_fact else None,
            "mrr": round(sum(r["rr"] for r in answerable) / len(answerable), 4) if answerable else None,
            "precision": round(sum(r["precision"] for r in answerable) / len(answerable), 4)
            if answerable else None,
            "misattributed": sum(r["misattributed"] for r in rows),
        }

    out: dict[str, Any] = {"overall": part(results)}
    for key in ("lang", "category", "first_person", "dialect"):
        for value in sorted({str(r[key]) for r in results if key in r}):
            out[f"{key}:{value}"] = part([r for r in results if str(r.get(key)) == value])
    return out


def run_speaker_benchmark(cases: dict[str, Any] | None = None, *, questions: list[dict[str, Any]] | None = None,
                          limit: int = 5, keep_results: bool = False) -> dict[str, Any]:
    """Seed a private database with the case set, ask *questions* (the case
    set's own by default) as their askers, return the scores by slice. A
    line that shows another member's fact or turn as the asker's (``user ``
    / ``User:``) counts as ``misattributed``."""
    from kazma_core.memory import speakers
    from kazma_core.memory.episode_text import users_line
    from kazma_core.memory.recall import recall
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    cases = cases or load_speakers()
    asked = questions if questions is not None else cases["questions"]
    people = speakers_room(cases)
    members = cases["members"]
    facts = {f["id"]: f for f in cases["facts"]}
    fd, path = tempfile.mkstemp(prefix="kazma-speakers-", suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        with speakers.private_room(people):
            ensure_primary_schema(conn)
            seeded = _seed_speakers(conn, cases, people)
            refs = seeded["refs"]
            owner_of = {refs[f["id"]]: f["about"][1:] for f in cases["facts"]
                        if f["id"] in refs and f["about"].startswith("@")}
            author_of = {refs[f"{s['id']}#{i}"]: t["by"]
                         for s in cases["sessions"] for i, t in enumerate(s["turns"], 1)}
            results: list[dict[str, Any]] = []
            for q in asked:
                asker = q["by"]
                res = recall(q["text"], conn=conn, tenant_id=SPEAKERS_TENANT, limit=limit, local_only=True,
                             asker=members[asker]["account"])
                beliefs, episodes = list(res.beliefs[:limit]), list(res.episodes[:limit])
                injected = [h.id for h in beliefs] + [h.id for h in episodes]
                wrong = sum(1 for h in beliefs
                            if owner_of.get(h.id, asker) != asker and h.content.startswith("user "))
                wrong += sum(1 for h in episodes
                             if author_of.get(h.id, asker) != asker
                             and users_line(str((h.metadata or {}).get("display") or "")))
                out: dict[str, Any] = {"id": q["id"], "lang": q.get("lang"), "category": q.get("category"),
                                       "by": asker, "misattributed": wrong}
                for key in ("first_person", "dialect"):
                    if key in q:
                        out[key] = q[key]
                pieces = [[refs[a] for a in piece.split("|") if a in refs] for piece in q.get("gold") or []]
                answers = {a for piece in pieces for a in piece}
                gold_facts = {refs[a] for piece in q.get("gold") or [] for a in piece.split("|")
                              if a in facts and a in refs}
                rank = {item: i for i, item in reversed(list(enumerate(injected, 1)))}
                if not q.get("gold"):
                    out["hit"] = wrong == 0
                else:
                    ranks = [rank[a] for a in answers if a in rank]
                    out["hit"] = all(any(a in rank for a in piece) for piece in pieces)
                    out["rr"] = 1.0 / min(ranks) if ranks else 0.0
                    out["precision"] = sum(1 for i in injected if i in answers) / len(injected) if injected else 0.0
                    if any(a in facts for piece in q["gold"] for a in piece.split("|")):
                        out["fact_hit"] = bool(gold_facts & set(injected))
                results.append(out)
        report = {**_speaker_slices(results), "lost": seeded["lost"], "version": cases.get("version")}
        if keep_results:
            report["results"] = results
        return report
    finally:
        conn.close()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(path + suffix)
            except OSError:
                pass


def speaker_scores(report: dict[str, Any]) -> dict[str, float]:
    """The gated scores of a speakers run: ``<slice>.<score>``, and the
    number of misattributed lines overall (held at its locked value, 0)."""
    out: dict[str, float] = {}
    for slice_name, part in report.items():
        if not isinstance(part, dict) or "n" not in part:
            continue
        for score in SPEAKER_SCORES:
            if part.get(score) is not None:
                out[f"{slice_name}.{score}"] = float(part[score])
    out["overall.misattributed"] = float(report["overall"]["misattributed"])
    return out


class SpeakerReplay:
    """The recorded vectors of dataset v5 and of the speakers case set, as
    one embedder: a text is answered from the first file that holds it."""

    def __init__(self, *paths: str | os.PathLike[str]) -> None:
        self._replays = [ReplayEmbedder(p) for p in paths]
        self.model = self._replays[0].model
        self.dim = self._replays[0].dim

    def encode(self, text: str) -> list[float]:
        for replay in self._replays:
            try:
                return replay.encode(text)
            except KeyError:
                continue
        raise KeyError(f"no recorded vector for {text[:60]!r} in the speakers or v5 recordings")


# ── Facts asked across languages (the memory plan's finding 10, 2026-11-22) ─
#
# A fact's words are Kazma's English name for it ("user lives in بورتو"): an
# English question matched the name ("live", worth the whole fact floor), an
# Arabic one no word of it, so the Arabic question had to clear the floor on
# meaning alone -- "وين أسكن الحين؟" found the user's home once in four runs
# of the real-use suite. The same five facts, told in English and in Arabic
# through the quick pass, in a store of one fact and of all five, are asked
# in both languages; questions that use a fact's word in another sense show
# none. CI replays bge-m3's recorded vectors (:data:`FACT_LANGUAGES_VECTORS`,
# ``scripts/memory_bench.py fact-languages-vectors``).

FACT_LANGUAGES: dict[str, Any] = {
    "told": {
        "en": ["I live in Porto.", "I work at Initech.", "My name is Layla.", "I am allergic to peanuts.",
               "My favorite color is blue."],
        "ar": ["أسكن في بورتو.", "أشتغل في شركة إنيتك.", "اسمي ليلى.", "عندي حساسية من الفول السوداني.",
               "لوني المفضل أزرق."],
    },
    # (language, the fact it asks, question)
    "asked": [
        ("en", "lives_in", "Where do I live?"), ("en", "lives_in", "Where do I live now?"),
        ("en", "lives_in", "Where do I live these days?"),
        ("ar", "lives_in", "وين أسكن؟"), ("ar", "lives_in", "وين أسكن الحين؟"),
        ("ar", "lives_in", "وين أسكن هالأيام؟"),
        ("en", "works_at", "Where do I work?"), ("en", "works_at", "Where do I work now?"),
        ("ar", "works_at", "وين أشتغل؟"), ("ar", "works_at", "وين أشتغل الحين؟"),
        ("en", "name_is", "What is my name?"), ("ar", "name_is", "شنو اسمي؟"),
        ("en", "allergic_to", "What am I allergic to?"), ("ar", "allergic_to", "عندي حساسية من شنو؟"),
        ("en", "favorite_color", "What is my favorite color?"), ("ar", "favorite_color", "شنو لوني المفضل؟"),
        # City and home said of the user (``fact_names.ASKED_AS_MINE``); the
        # last of each language is the real-use suite's "other words" step.
        ("en", "lives_in", "What is my city?"), ("en", "lives_in", "Where is my home these days?"),
        ("en", "lives_in", "Which city is home for me at the moment?"),
        ("ar", "lives_in", "شنو مدينتي؟"), ("ar", "lives_in", "وين بيتي الحين؟"), ("ar", "lives_in", "وين ديرتي؟"),
        ("ar", "lives_in", "أي مدينة صارت بيتي هالفترة؟"),
    ],
    # (language, question): a fact's word in another sense, asked of the
    # store of all five facts.
    "other_sense": [
        ("en", "What is the name of this song?"), ("en", "Which animals live in the forest?"),
        ("en", "Is the concert live tonight?"),
        ("ar", "شنو اسم هالأغنية؟"), ("ar", "أي حيوان يعيش في الغابة؟"),
        # City and home not said of the user: nothing of the user's.
        ("en", "Which city is the capital?"), ("en", "How do I open the home page?"),
        ("ar", "وين مدينة الملاهي؟"), ("ar", "شنو بيت الشعر؟"),
    ],
}
FACT_LANGUAGES_VECTORS = "fact_languages_vectors.npz"


def run_fact_languages() -> list[dict[str, Any]]:
    """Every (told language, store size, question): the facts recall
    showed, by Kazma's name, and the one it was asked for (None: a word in
    another sense, which wants none)."""
    from datetime import UTC
    from unittest import mock

    from kazma_core.memory.belief_extractor import extract_and_apply_beliefs_sync
    from kazma_core.memory.recall import recall
    from kazma_core.memory.schema_v2 import ensure_ops_schema, ensure_primary_schema

    rows: list[dict[str, Any]] = []
    for told, statements in FACT_LANGUAGES["told"].items():
        for size in (1, len(statements)):
            folder = tempfile.mkdtemp(prefix="kazma-fact-languages-")
            primary = sqlite3.connect(os.path.join(folder, "memory_state.db"))
            primary.row_factory = sqlite3.Row
            ops = sqlite3.connect(os.path.join(folder, "memory_ops.db"), isolation_level=None)
            try:
                ensure_primary_schema(primary)
                ensure_ops_schema(ops)
                for n, text in enumerate(statements[:size]):
                    extract_and_apply_beliefs_sync(primary, ops, text, "Noted.", session_id=f"s{n}", turn=1,
                                                   tenant_id=BENCH_TENANT, now=BASE_TIME + n * 60, private=True)
                kinds = {str(r["id"]): str(r["predicate"])
                         for r in primary.execute("SELECT id, predicate FROM beliefs")}
                asked = [(lang, want, q) for lang, want, q in FACT_LANGUAGES["asked"] if want in kinds.values()]
                if size > 1:
                    asked += [(lang, None, q) for lang, q in FACT_LANGUAGES["other_sense"]]
                zone = mock.patch("kazma_core.memory.recall._memory_zone", lambda: UTC)
                for lang, want, q in asked:
                    with zone:
                        res = recall(q, conn=primary, tenant_id=BENCH_TENANT, limit=5, local_only=True,
                                     now=BASE_TIME + 86400)
                    rows.append({"told": told, "size": size, "asked": lang, "question": q, "want": want,
                                 "shown": [kinds.get(h.id, h.id) for h in res.beliefs],
                                 "degraded": res.degraded})
            finally:
                primary.close()
                ops.close()
                for name in os.listdir(folder):
                    with contextlib.suppress(OSError):
                        os.remove(os.path.join(folder, name))
                with contextlib.suppress(OSError):
                    os.rmdir(folder)
    return rows
