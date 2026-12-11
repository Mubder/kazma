#!/usr/bin/env python3
"""MemoryAgentBench's Accurate Retrieval and Conflict Resolution, the
product's way (the memory plan's W9).

MemoryAgentBench (Hu et al., "Evaluating Memory in LLM Agents via
Incremental Multi-Turn Interactions", 2025; Hugging Face
``ai-hyz/MemoryAgentBench``, MIT) feeds an agent long contexts a chunk at a
time and then asks about them. The data lives in a folder outside the
repository (``--data``: the two splits' parquet files, read once into JSON
by any parquet reader, see ``FILES``), read as untrusted; the result file
holds ids and scores only.

**How Kazma reads it, written down before the first run.** Each instance is
one personal space: the context is cut at line ends into chunks of at most
:data:`CHUNK_CHARS` characters, each chunk a turn of the user, written as the
product writes a turn (the episode, the quick pass, the deep-pass task), a
minute apart; Kazma's reply is empty (it took no part). The questions are
asked a day after the last chunk. Sets measured (named on the page, not the
whole splits): every Conflict Resolution instance, and of Accurate Retrieval
``ruler_qa1_197K`` and the five ``eventqa_65536``; the larger event sets and
the LongMemEval part (measured on its own page) are left out for their cost.

The reader is shown Kazma's recall block, and BM25's and bge-m3's ten chunks
nearest the question (the plain baselines; no oracle: the data marks no
evidence; no whole context: up to 1.1M characters). Scored as
MemoryAgentBench scores these splits: an answer is right when one of its
gold answers, normalised (lower case, no punctuation or articles), is in the
normalised reply (substring exact match). No judge model.

**What every run says it rests on** (the recall fixes plan's A0). Beside
the ten nearest chunks, each plain method's nearest chunks read whole while
they fit Kazma's block at its median and its 95th percentile over the run's
questions (``bge_p50``, ``bge_p95``, ``bm25_p50``, ``bm25_p95``); the free
proxies on every row, with no model (a chunk holding a gold answer is
shown, by the benchmark's own match; the answer is in what the reader
reads; "every conversation" does not apply: one text an instance); and
``kazma_turn``, Kazma's own chat turn on the fixed sample of 300 questions
drawn by set before any run (``tests/fixtures/memoryagentbench/turn_sample.json``,
``sample``). ``proxies`` writes the proxies alone, with no model call::

    python scripts/memoryagentbench_bench.py sample --data DIR
    python scripts/memoryagentbench_bench.py proxies --data DIR --out FILE
    python scripts/memoryagentbench_bench.py kept --data DIR --answers FIXTURE
        # what each block keeps of what recall returned, and the line of
        # each answer it cut (strong or weak, cut short or left out)

    DASHSCOPE_API_KEY=... python scripts/memoryagentbench_bench.py extract --data DIR --base-url URL
    DASHSCOPE_API_KEY=... python scripts/memoryagentbench_bench.py answer --data DIR --base-url URL
    # --provider vertex-key reads VERTEX_API_KEY, VERTEX_PROJECT_ID and VERTEX_LOCATION
    # and does not need --base-url.
"""

from __future__ import annotations

import argparse
import json
import os
import string
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import locomo_bench as locomo  # noqa: E402

bench, pilot = locomo.bench, locomo.pilot
ANSWERS = REPO / "tests" / "fixtures" / "memoryagentbench" / "answers.json"
KEPT = REPO / "tests" / "fixtures" / "memoryagentbench" / "kept.json"
SOURCE = {"dataset": "ai-hyz/MemoryAgentBench", "revision": "7ea066982b140a19337e17e60d45d4076e042faf",
          "licence": "MIT",
          "sha256": {"Accurate_Retrieval-00000-of-00001.parquet":
                     "56c3cd80fb6731a3e53cd1a6be3148f54df60ff2d290ee50e28f8acebf9655c1",
                     "Conflict_Resolution-00000-of-00001.parquet":
                     "24d5c3f09ce0ce15625cb9f8a98f44f0d864ca6c94d7b4ad04eb697ca3a5ff45"}}
ATTRIBUTION = ("MemoryAgentBench: Hu, Wang and McAuley, \"Evaluating Memory in LLM Agents via Incremental "
               "Multi-Turn Interactions\", 2025 (ai-hyz/MemoryAgentBench, MIT).")
#: The JSON each split's parquet file was read into, beside it.
FILES = {"Accurate_Retrieval": "Accurate_Retrieval.json", "Conflict_Resolution": "Conflict_Resolution.json"}
#: The sets measured: every Conflict Resolution set, two Accurate Retrieval ones.
SETS = ("ruler_qa1_197K", "eventqa_65536", "factconsolidation_")
CHUNK_CHARS = 4000
TENANT = "mab"
BASE_TIME = datetime(2025, 1, 6, 9, 0, tzinfo=UTC).timestamp()
CONDITIONS = ("kazma", "bm25_top10", "bge_top10", *bench.EQUAL_SIZE)
#: The conditions a run may name: also Kazma's own turn, on the fixed sample.
ALL_CONDITIONS = (*CONDITIONS, bench.TURN)
RETRIEVED = CONDITIONS
TURN_SAMPLE = REPO / "tests" / "fixtures" / "memoryagentbench" / "turn_sample.json"
TURN_SEED = "kazma-mab-turn-2026-12-02"
READER = ("Below are memories of a long text the user gave you, a part at a time. Answer the question from them. "
          "Answer with the answer alone, briefly; if the question lists options, answer with the option's words."
          "\n\nMemories:\n{context}\n\nQuestion: {question}\nAnswer:")


def instances(data: Path) -> list[dict[str, Any]]:
    """The measured instances, in a fixed order, each with its id
    (``<split>_<index>``), set, context and questions."""
    for parquet, digest in SOURCE["sha256"].items():
        if bench._sha256(data / parquet) != digest:
            raise SystemExit(f"{data / parquet}: not MemoryAgentBench at {SOURCE['revision'][:12]}")
    out = []
    for split, name in FILES.items():
        rows = json.loads((data / name).read_text(encoding="utf-8"))
        for i, row in enumerate(rows):
            meta = row.get("metadata") or {}
            source = str(meta.get("source") if isinstance(meta, dict) else "")
            if not source.startswith(SETS):
                continue
            out.append({"id": f"{split}_{i}", "split": split, "set": source, "context": str(row["context"]),
                        "questions": [str(q) for q in row["questions"]],
                        "answers": [[str(a) for a in (golds if isinstance(golds, list) else [golds])]
                                    for golds in row["answers"]]})
    return out


def chunks(text: str, size: int = CHUNK_CHARS) -> list[str]:
    """*text* cut at line ends into pieces of at most *size* characters (a
    line longer than that is cut where it reaches it)."""
    out, cur = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > size:
            if cur:
                out.append(cur)
                cur = ""
            out.append(line[:size])
            line = line[size:]
        if len(cur) + len(line) > size:
            out.append(cur)
            cur = ""
        cur += line
    if cur.strip():
        out.append(cur)
    return [c for c in out if c.strip()]


def history_rows(inst: dict[str, Any]) -> list[dict[str, Any]]:
    from kazma_core.memory.dual_write import episode_row

    return [{"row": episode_row(session_id=f"mab-{inst['id']}", turn_number=i, user_text=c, assistant_text="",
                                tenant_id=TENANT, source="benchmark", created_at=BASE_TIME + i * 60),
             "session": inst["id"], "speaker": "User", "evidence": False}
            for i, c in enumerate(chunks(inst["context"]), 1)]


def asked_at(inst: dict[str, Any]) -> float:
    return BASE_TIME + (len(chunks(inst["context"])) + 1) * 60 + 86400


def _normal(text: str) -> str:
    text = "".join(ch for ch in str(text).lower() if ch not in set(string.punctuation))
    return " ".join(w for w in text.split() if w not in ("a", "an", "the"))


def right(reply: str, golds: list[str]) -> bool:
    """MemoryAgentBench's substring exact match."""
    said = _normal(reply)
    return any(_normal(g) and _normal(g) in said for g in golds)


async def write_instance(inst: dict[str, Any], folder: Path, spend: Any) -> dict[str, Any]:
    """One instance's store, chunk by chunk, as the product writes a turn."""
    import asyncio

    from kazma_core.memory import worker_bootstrap
    from kazma_core.memory.belief_extractor import is_filler_turn

    done = folder / "done" / f"{inst['id']}.json"
    if done.is_file():
        return json.loads(done.read_text(encoding="utf-8"))
    db, ops = folder / "stores" / f"{inst['id']}.db", folder / "stores" / f"{inst['id']}.ops.db"
    for path in (db, ops):
        for suffix in ("", "-wal", "-shm"):
            Path(str(path) + suffix).unlink(missing_ok=True)
    pilot._STORE.set((str(db), str(ops)))
    rows = history_rows(inst)
    await asyncio.to_thread(locomo._seed, rows, db, ops)
    stats = {"chunks": len(rows), "deep": 0, "deep_failed": 0}
    started = time.monotonic()
    for entry in rows:
        row = entry["row"]
        await asyncio.to_thread(pilot._quick_pass, str(db), str(ops), row)
        if is_filler_turn(row["user_text"]):
            continue
        for attempt in range(4):
            if await worker_bootstrap._handle_micro_consolidation({"episode_id": row["id"]}):
                stats["deep"] += 1
                break
            if spend.stopped:
                raise pilot.SpendLimitError(f"{inst['id']}: {spend.said} spent")
            await asyncio.sleep(20 * (attempt + 1))
        else:
            stats["deep_failed"] += 1
    stats.update(await asyncio.to_thread(pilot.store_counts, db))
    stats["seconds"] = round(time.monotonic() - started)
    done.write_text(json.dumps(stats) + "\n", encoding="utf-8")
    print(f"  {inst['id']} ({inst['set']}): {stats}", flush=True)
    return stats


def _cmd_extract(args: argparse.Namespace) -> int:
    endpoint = bench.open_endpoint(
        provider=getattr(args, "provider", ""), base_url=args.base_url,
        key_env=args.key_env, model=args.model,
    )
    if endpoint is None:
        return 2
    args.base_url, key = endpoint.base_url, endpoint.key
    bench._private_data_folder()
    bench._limit_cpu_threads()
    import asyncio
    from unittest import mock

    from kazma_core.llm_provider import LLMConfig, LLMProvider
    from kazma_core.memory.embedder import get_embedder, get_embedding_model_name

    items = instances(args.data)
    folder = locomo.work_folder(args.data, args.label)
    for sub in ("stores", "done"):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    spend = pilot.Spend(tuple(args.prices) if args.prices else None, args.stop_usd)
    model = pilot.CachedModel(LLMProvider(LLMConfig(
        base_url=endpoint.base_url, api_key=endpoint.key, model=endpoint.model,
        auth_header=endpoint.auth_header)),
                              folder / f"replies-{bench.file_part(args.model)}.jsonl", spend)
    vectors = bench.CachedEmbedder(get_embedder(), args.data / "cache" / "kazma_vectors.npz",
                                   get_embedding_model_name())
    vectors.fill([e["row"]["embed_text"] for i in items for e in history_rows(i) if e["row"]["embed_text"]])
    embedder = pilot.PilotEmbedder(get_embedder(), args.data / "cache" / "kazma_vectors.npz",
                                   get_embedding_model_name(), folder / "vectors-extra.npz")
    registry = type("Registry", (), {"get_client": lambda self, *_a, **_k: model})()
    pilot._route_memory_paths()
    print(f"{len(items)} instances, {sum(len(chunks(i['context'])) for i in items)} chunks, {args.model}; "
          f"${spend.usd:.2f} spent", flush=True)

    async def run() -> list[dict[str, Any]]:
        gate = asyncio.Semaphore(args.workers)

        async def one(inst: dict[str, Any]) -> dict[str, Any]:
            async with gate:
                return await write_instance(inst, folder, spend)

        return await asyncio.gather(*(one(i) for i in items))

    try:
        with mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
                mock.patch("kazma_core.model_registry.get_model_registry", lambda: registry), \
                mock.patch("kazma_core.memory.belief_extractor._turn_zone", lambda: UTC), \
                pilot.deep_pass_bound(args.bound, args.level):
            stats = asyncio.run(run())
    except pilot.SpendLimitError as exc:
        print(f"stopped at the spend limit: {exc}", file=sys.stderr)
        return 3
    finally:
        embedder.save()
    total = {k: sum(int(s.get(k, 0)) for s in stats) for k in ("chunks", "deep", "deep_failed", "facts")}
    (folder / "usage.json").write_text(json.dumps({"model": args.model, "this_run": model.usage, "total": total,
                                                   **pilot.bound_said(args.bound, args.level),
                                                   "usd_all_runs": round(spend.usd, 4)}, indent=1) + "\n",
                                       encoding="utf-8")
    print("totals", total, "usage this run", model.usage, f"${spend.usd:.2f} all runs")
    return 0


def read_chunks(entries: list[dict[str, Any]]) -> str:
    """Chunks read whole, in the text's order (the plain baselines' shape)."""
    return "\n\n".join(e["row"]["user_text"] for e in sorted(entries, key=lambda e: e["row"]["created_at"]))


def proxies(golds: list[str], shown: list[dict[str, Any]], context: str, holding: bool) -> list[bool | None]:
    """The free proxies of one condition (``bench.PROXY_FIELDS``), by the
    benchmark's own match: a chunk holding a gold answer is among *shown*
    (None when no chunk of the text holds one: *holding*); one text an
    instance, so "every conversation" does not apply; a gold answer is in
    *context*."""
    return [any(right(e["row"]["user_text"], golds) for e in shown) if holding else None,
            None, right(context, golds)]


def kazma_block(inst: dict[str, Any], question: str, store: Path) -> str:
    return kazma_recall(inst, question, store)[0]


def kazma_recall(inst: dict[str, Any], question: str, store: Path) -> tuple[str, list[str]]:
    """The recall block for *question*, and the ids of the chunks it showed."""
    result, block = recall_on(inst, question, store)
    return block, [h.id for h in result.episodes]


def recall_on(inst: dict[str, Any], question: str, store: Path) -> tuple[Any, str]:
    """*question* through ``recall()`` on a copy of *inst*'s store: the
    result, and the block a chat turn's model is given."""
    import sqlite3
    import tempfile
    from unittest import mock

    from kazma_core.db.sqlite_snapshot import snapshot_into
    from kazma_core.memory.recall import format_recall_block, recall
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    fd, path = tempfile.mkstemp(prefix="kazma-mab-", suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        ensure_primary_schema(conn)
        snapshot_into(store, conn)
        with mock.patch("kazma_core.memory.recall._memory_zone", lambda: UTC):
            result = recall(question, conn=conn, tenant_id=TENANT, limit=bench.LIMIT, local_only=True,
                            now=asked_at(inst))
            block = (format_recall_block(result) if not result.empty else "") or bench.NO_MEMORIES
            return result, block
    finally:
        conn.close()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(path + suffix)
            except OSError:
                pass


def build_contexts(items: list[dict[str, Any]], folder: Path, data: Path
                   ) -> tuple[dict[str, dict[str, Any]], dict[str, int], Any]:
    """Every question's contexts (by id ``<instance>_q<n>``), Kazma's sizes and the embedder."""
    from unittest import mock

    from kazma_core.memory.embedder import get_embedder, get_embedding_model_name

    embedder = bench.CachedEmbedder(get_embedder(), data / "cache" / "kazma_vectors.npz",
                                    get_embedding_model_name())
    shown: dict[str, dict[str, Any]] = {}
    with mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
            mock.patch("kazma_core.memory.recall._recall_deadline_s", lambda: 600.0):
        for inst in items:
            rows = history_rows(inst)
            by_id = {e["row"]["id"]: e for e in rows}
            embedder.fill(inst["questions"])
            for n, question in enumerate(inst["questions"]):
                block, ids = kazma_recall(inst, question, folder / "stores" / f"{inst['id']}.db")
                ctx: dict[str, Any] = {"kazma": block, "block_tokens": bench.shown_tokens(block),
                                       "entries": {"kazma": [by_id[i] for i in ids if i in by_id]}, "ranked": {},
                                       "holding": any(right(e["row"]["user_text"], inst["answers"][n]) for e in rows)}
                for how in ("bge", "bm25"):
                    ranked = bench.plain_top(question, rows, how, embedder=embedder, k=bench.RANK_DEPTH)
                    ctx["ranked"][how] = ranked
                    ctx["entries"][f"{how}_top10"] = ranked[: bench.PLAIN_K]
                    ctx[f"{how}_top10"] = read_chunks(ranked[: bench.PLAIN_K]) or bench.NO_MEMORIES
                shown[f"{inst['id']}_q{n}"] = ctx
            print(f"  {inst['id']}: contexts built", flush=True)
    budgets = bench.size_budgets([{"block_tokens": c["block_tokens"]} for c in shown.values()])
    for ctx in shown.values():
        for name, entries in bench.equal_size(ctx.pop("ranked"), budgets, read_chunks).items():
            ctx["entries"][name] = entries
            ctx[name] = read_chunks(entries) or bench.NO_MEMORIES
    return shown, budgets, embedder


def row_proxies(golds: list[str], ctx: dict[str, Any]) -> dict[str, Any]:
    """A result row's free proxies, and whether a gold answer is in the
    chunks Kazma's recall showed, read whole (the block cut the rest)."""
    return {"proxies": {c: proxies(golds, ctx["entries"][c], ctx[c], ctx["holding"]) for c in RETRIEVED
                        if c in ctx["entries"]},
            "kazma_answer_in_shown": right(read_chunks(ctx["entries"]["kazma"]), golds)}


def block_lines(inst: dict[str, Any], n: int, store: Path, by_id: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """What question *n*'s block keeps of what recall returned (a model
    consult's step 0, 2026-12; ``bench.block_lines`` for LongMemEval): the
    chunks returned and the lines kept, by the ids in the block's text; a
    chunk holding a gold answer among each; a gold answer in the chunks
    returned and in the block; and, for an answer the block cut, the line its
    chunk had (``bench.cut_line``)."""
    golds = inst["answers"][n]
    result, block = recall_on(inst, inst["questions"][n], store)
    kept = bench.kept_ids(result, block)

    def text(hit_id: str) -> str:
        entry = by_id.get(hit_id)
        return entry["row"]["user_text"] if entry else ""

    returned = [h.id for h in result.episodes]
    in_shown = right(read_chunks([by_id[i] for i in returned if i in by_id]), golds)
    in_block = right(block, golds)
    row: dict[str, Any] = {
        "id": f"{inst['id']}_q{n}", "set": inst["set"], "listing": bool(result.listing),
        "returned": len(returned), "kept": len(kept), "facts": len(result.beliefs),
        "answer_chunk_returned": any(right(text(i), golds) for i in returned),
        "answer_chunk_kept": any(right(text(i), golds) for i in kept),
        "answer_in_shown": in_shown, "answer_in_block": in_block,
        "block_tokens": bench.shown_tokens(block),
    }
    if in_shown and not in_block:
        row["cut"] = bench.cut_line(result, kept, lambda h: right(text(h.id), golds))
    return row


def _cmd_kept(args: argparse.Namespace) -> int:
    """What every question's block keeps of what recall returned, and the
    line of each answer it cut, with no model call."""
    bench._private_data_folder()
    bench._limit_cpu_threads()
    from unittest import mock

    from kazma_core.memory.embedder import get_embedder, get_embedding_model_name

    items = instances(args.data)
    folder = locomo.work_folder(args.data, args.label)
    lacking = [i["id"] for i in items if not (folder / "done" / f"{i['id']}.json").is_file()]
    if lacking:
        print(f"instances not written yet: {lacking} (run extract first)", file=sys.stderr)
        return 2
    verdicts: dict[str, Any] = {}
    if args.answers:
        verdicts = {str(r["id"]): r.get("kazma") for r in bench.read_answer_run(Path(args.answers))["results"]}
    # The question vectors from the data folder's cache; a missing one is
    # embedded by the local model and not saved (no fill: other runs read it).
    embedder = bench.CachedEmbedder(get_embedder(), args.data / "cache" / "kazma_vectors.npz",
                                    get_embedding_model_name())
    rows = []
    with mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
            mock.patch("kazma_core.memory.recall._recall_deadline_s", lambda: 600.0):
        for inst in items:
            by_id = {e["row"]["id"]: e for e in history_rows(inst)}
            store = folder / "stores" / f"{inst['id']}.db"
            for n, _q in enumerate(inst["questions"]):
                row = block_lines(inst, n, store, by_id)
                if args.answers:
                    row["kazma"] = verdicts.get(row["id"])
                rows.append(row)
            print(f"  {inst['id']}: blocks read", flush=True)
    verdict = "kazma" if args.answers else None
    summary = bench.kept_summary(rows, verdict=verdict)
    sets = sorted({r["set"] for r in rows})
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(bench.dump_result({
        "source": SOURCE, "questions": len(rows), "label": args.label, "limit": bench.LIMIT,
        "chunk_chars": CHUNK_CHARS, "answers": Path(args.answers).name if args.answers else None,
        "made_on": datetime.now(UTC).date().isoformat(),
        "what": "What the recall block keeps of what recall returned (a model consult's step 0, 2026-12): the "
                "lines kept, by the ids in the block's text; a chunk holding a gold answer among the chunks "
                "returned and the lines kept; and each answer whose text recall returned and the block cut, by "
                "the line its chunk had (strong or weak, cut short or left out). No model call. Ids and counts "
                "only.",
        "cut_kinds": list(bench.CUT_KINDS), **summary,
        "sets": {s: bench.kept_summary([r for r in rows if r["set"] == s], verdict=verdict)["overall"]
                 for s in sets},
        "results": rows,
    }), encoding="utf-8", newline="\n")
    print(json.dumps(summary, indent=1))
    return 0


def draw_turn_sample(items: list[dict[str, Any]]) -> list[str]:
    """The own turn's fixed sample: 300 questions, by set."""
    by_set: dict[str, list[str]] = {}
    for inst in items:
        for n, _q in enumerate(inst["questions"]):
            by_set.setdefault(inst["set"], []).append(f"{inst['id']}_q{n}")
    return bench.draw_by_category(by_set, bench.TURN_SAMPLE_SIZE, TURN_SEED)


def summarise(rows: list[dict[str, Any]], conditions: tuple[str, ...]) -> dict[str, Any]:
    """Each condition's rate with what it is out of, overall and per set;
    a question the reader never answered is counted apart (``unanswered``)."""
    def part(held: list[dict[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {"n": len(held)}
        for c in conditions:
            got = [r[c] for r in held if r.get(c) is not None]
            out[f"{c}_n"] = len(got)
            out[c] = round(sum(got) / len(got), 4) if got else None
        return out

    sets = sorted({r["set"] for r in rows})
    return {"overall": part(rows), "sets": {s: part([r for r in rows if r["set"] == s]) for s in sets},
            "unanswered": {c: sum(1 for r in rows if r.get(c) is None) for c in conditions}}


def _cmd_answer(args: argparse.Namespace) -> int:
    endpoint = bench.open_endpoint(
        provider=getattr(args, "provider", ""), base_url=args.base_url,
        key_env=args.key_env, model=args.model,
    )
    if endpoint is None:
        return 2
    if not bench.open_spend_cap(args.stop_usd, [args.model, getattr(args, "judge", None),
                                                 getattr(args, "judge2", None)]):
        return 2
    args.base_url, key = endpoint.base_url, endpoint.key
    bench._private_data_folder()
    bench._limit_cpu_threads()
    from concurrent.futures import ThreadPoolExecutor
    from unittest import mock

    items = instances(args.data)
    folder = locomo.work_folder(args.data, args.label)
    lacking = [i["id"] for i in items if not (folder / "done" / f"{i['id']}.json").is_file()]
    if lacking:
        print(f"instances not written yet: {lacking} (run extract first)", file=sys.stderr)
        return 2
    conditions = tuple(args.conditions)
    in_set = {f"{i['id']}_q{n}": i["set"] for i in items for n, _q in enumerate(i["questions"])}
    sample = bench.turn_sample(TURN_SAMPLE, args.turn_size, in_set.__getitem__)         if bench.TURN in conditions else set()
    cache_path = args.data / "cache" / f"answers-{bench.file_part(args.model)}-{args.reasoning}-{args.label}{args.run}.json"
    cache: dict[str, Any] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
    shown, budgets, embedder = build_contexts(items, folder, args.data)
    asked = {f"{i['id']}_q{n}": (i, q, i["answers"][n]) for i in items for n, q in enumerate(i["questions"])}
    if bench.TURN in conditions:
        def save() -> None:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")

        asks = [{"id": qid, "question": q, "now": asked_at(inst), "tenant": TENANT,
                 "store": folder / "stores" / f"{inst['id']}.db", "block": shown[qid]["kazma"]}
                for qid, (inst, q, _g) in asked.items() if qid in sample]
        with mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
                mock.patch("kazma_core.memory.recall._recall_deadline_s", lambda: 600.0):
            bench.ask_turns(asks, cache, save, model=endpoint.model, endpoint=endpoint, reasoning=args.reasoning)
    reader = bench.Chat(model=endpoint.model, base_url=endpoint.base_url, key=endpoint.key,
                        reasoning=args.reasoning, headers=endpoint.headers)

    def ask_one(qid: str, condition: str) -> None:
        if condition == bench.TURN:
            return  # answered by Kazma's turn above, on the sample; scored by the benchmark's match
        _inst, question, _golds = asked[qid]
        prompt = READER.format(context=shown[qid][condition], question=question)
        entry = cache.setdefault(qid, {}).setdefault(condition, {})
        bench._fresh_entry(entry, prompt)
        if "hypothesis" in entry:
            return
        text, usage = reader.ask(prompt, max_tokens=bench.READER_TOKENS[args.reasoning])
        if "error" in usage:
            entry["reader_error"] = usage["error"]
            return
        entry.update({"hypothesis": text, "reader_usage": usage})
        entry.pop("reader_error", None)

    jobs = [(q, c) for q in asked for c in conditions]
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for n, _ in enumerate(pool.map(lambda job: ask_one(*job), jobs), 1):
            if n % 100 == 0:
                cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
                print(f"  {n} of {len(jobs)} answered", flush=True)
    cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    results, usage = [], {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
    for qid, (inst, _q, golds) in asked.items():
        row: dict[str, Any] = {"id": qid, "set": inst["set"], "block_tokens": shown[qid]["block_tokens"],
                               **row_proxies(golds, shown[qid])}
        for c in conditions:
            entry = (cache.get(qid) or {}).get(c) or {}
            if c == bench.TURN and qid not in sample:
                row[c] = None
                continue
            if c == bench.TURN:
                row.update(bench.turn_row(entry))
                row[f"{c}_prompt_tokens"] = int((entry.get("reader_usage") or {}).get("prompt_tokens", 0))
            row[c] = right(entry["hypothesis"], golds) if "hypothesis" in entry else None
            u = entry.get("reader_usage") or {}
            if u:
                usage["calls"] += int(u.get("calls", 1)) if c == bench.TURN else 1
                usage["prompt_tokens"] += int(u.get("prompt_tokens", 0))
                usage["completion_tokens"] += bench.billed_output(u)
        results.append(row)
    writes = [json.loads((folder / "done" / f"{i['id']}.json").read_text(encoding="utf-8")) for i in items]
    summary = summarise(results, conditions)
    if bench.TURN in conditions:
        summary["unanswered"][bench.TURN] = sum(1 for r in results if r["id"] in sample and r.get(bench.TURN) is None)
        summary["turn"] = bench.summarise_turns([r for r in results if r["id"] in sample])
    summary["proxies"] = bench.proxy_rates(results, [c for c in RETRIEVED if c in conditions or c == "kazma"])
    summary["size_budgets"] = budgets
    sizes = sorted(r["block_tokens"] for r in results)
    summary["kazma_block_tokens"] = {"p50": sizes[len(sizes) // 2] if sizes else 0,
                                     "p95": sizes[min(len(sizes) - 1, round(0.95 * (len(sizes) - 1)))] if sizes else 0}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    code = bench.write_answer_run(out, {
        "source": SOURCE, "attribution": ATTRIBUTION, "instances": len(items), "questions": len(results),
        "reader": args.model, "reader_reasoning": args.reasoning, "scored_by": "substring exact match",
        "conditions": list(conditions), "provider": endpoint.label,
        "made_on": datetime.now(UTC).date().isoformat(), "limit": bench.LIMIT, "chunk_chars": CHUNK_CHARS,
        "written": {k: sum(int(w.get(k, 0)) for w in writes) for k in ("chunks", "deep", "deep_failed", "facts")},
        "written_with": "facts written; weekly summaries and the nightly merge not written",
        "what": "One reader answers each question from Kazma's recall block (the context written a chunk a "
                "turn), from BM25's and bge-m3's ten nearest chunks and from each method's nearest chunks that "
                "fit Kazma's median and 95th-percentile block (size_budgets); kazma_turn asks Kazma's own chat "
                "turn on the fixed sample; MemoryAgentBench's substring exact match scores it. The free proxies "
                "(no model) are on every row. Ids, sets and scores only.",
        "turn_sample": len(sample) if bench.TURN in conditions else 0,
        "usage": usage, "spend": bench.say_spend(), **summary,
        "results": [{"id": r["id"], "set": r["set"], "block_tokens": r["block_tokens"], "proxies": r["proxies"],
                     "kazma_answer_in_shown": r["kazma_answer_in_shown"], **{c: r[c] for c in conditions}}
                    for r in results],
    })
    print(json.dumps(summary["overall"], indent=1))
    return code


def _cmd_sample(args: argparse.Namespace) -> int:
    """Draw the own turn's fixed sample (once, before any run) into its file."""
    items = instances(args.data)
    ids = draw_turn_sample(items)
    chosen = set(ids)
    counts: dict[str, int] = {}
    for inst in items:
        for n, _q in enumerate(inst["questions"]):
            if f"{inst['id']}_q{n}" in chosen:
                counts[inst["set"]] = counts.get(inst["set"], 0) + 1
    TURN_SAMPLE.parent.mkdir(parents=True, exist_ok=True)
    TURN_SAMPLE.write_text(json.dumps({"seed": TURN_SEED, "drawn_from": sum(len(i["questions"]) for i in items),
                                       "size": len(ids), "by_category": dict(sorted(counts.items())), "ids": ids},
                                      indent=1) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"size": len(ids), "by_category": counts}))
    return 0


def _cmd_proxies(args: argparse.Namespace) -> int:
    """The free proxies on every question, with no model call."""
    bench._private_data_folder()
    bench._limit_cpu_threads()
    items = instances(args.data)
    folder = locomo.work_folder(args.data, args.label)
    lacking = [i["id"] for i in items if not (folder / "done" / f"{i['id']}.json").is_file()]
    if lacking:
        print(f"instances not written yet: {lacking} (run extract first)", file=sys.stderr)
        return 2
    shown, budgets, _embedder = build_contexts(items, folder, args.data)
    rows = [{"id": f"{i['id']}_q{n}", "set": i["set"], "block_tokens": shown[f"{i['id']}_q{n}"]["block_tokens"],
             **row_proxies(i["answers"][n], shown[f"{i['id']}_q{n}"])}
            for i in items for n, _q in enumerate(i["questions"])]
    sets = sorted({r["set"] for r in rows})
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(bench.dump_result({
        "source": SOURCE, "questions": len(rows), "label": args.label, "limit": bench.LIMIT,
        "chunk_chars": CHUNK_CHARS, "made_on": datetime.now(UTC).date().isoformat(), "size_budgets": budgets,
        "what": "The free proxies (no model), by the benchmark's own match: a chunk holding a gold answer shown, "
                "a gold answer in what each condition shows; Kazma's recall and the plain methods at ten "
                "chunks and at Kazma's sizes. Ids and booleans only.",
        "overall": bench.proxy_rates(rows, list(RETRIEVED)),
        "sets": {s: bench.proxy_rates([r for r in rows if r["set"] == s], list(RETRIEVED)) for s in sets},
        "results": rows,
    }), encoding="utf-8", newline="\n")
    print(json.dumps(bench.proxy_rates(rows, list(RETRIEVED))["kazma"]))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--data", required=True, type=Path)
    s = sub.add_parser("proxies")
    s.add_argument("--data", required=True, type=Path)
    s.add_argument("--label", default="mab-qwen")
    s.add_argument("--out", required=True)
    s = sub.add_parser("kept", help="what each block keeps of what recall returned, and the line of each answer "
                                    "it cut (no model call)")
    s.add_argument("--data", required=True, type=Path)
    s.add_argument("--label", default="mab-qwen")
    s.add_argument("--answers", default="", help="a result file: its block verdicts on each row")
    s.add_argument("--out", default=str(KEPT))
    for name in ("extract", "answer"):
        s = sub.add_parser(name)
        s.add_argument("--data", required=True, type=Path)
        s.add_argument("--base-url", default="")
        s.add_argument("--key-env", default="DASHSCOPE_API_KEY")
        bench.add_bench_provider(s)
        s.add_argument("--label", default="mab-qwen")
        s.add_argument("--workers", type=int, default=8)
        if name == "extract":
            s.add_argument("--model", default="qwen3.8-flash")
            s.add_argument("--prices", type=float, nargs=3, metavar=("HIT", "MISS", "OUT"))
            s.add_argument("--stop-usd", type=float)
            pilot.add_bound_options(s)
        else:
            s.add_argument("--model", default="qwen3.7-plus")
            s.add_argument("--reasoning", choices=bench.READER_REASONING, default="default")
            s.add_argument("--conditions", nargs="+", choices=ALL_CONDITIONS, default=list(CONDITIONS))
            s.add_argument("--run", default="", help="a run of its own (its cache is kept apart)")
            bench.add_turn_size(s)
            bench.add_spend_cap(s)
            s.add_argument("--out", default=str(ANSWERS))
    args = p.parse_args(argv)
    if args.cmd == "extract":
        pilot.check_spend_args(p.error, args.prices, args.stop_usd)
    return {"sample": _cmd_sample, "proxies": _cmd_proxies, "kept": _cmd_kept, "extract": _cmd_extract,
            "answer": _cmd_answer}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
