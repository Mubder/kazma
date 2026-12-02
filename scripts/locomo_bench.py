#!/usr/bin/env python3
"""LoCoMo, measured the product's way (the memory plan's W9, decision 1).

LoCoMo (Maharana et al., ACL 2024, "Evaluating Very Long-Term Conversational
Memory of LLM Agents"; ``snap-research/locomo``, CC BY-NC 4.0) holds ten long
conversations between two people and 1,986 questions about them. The audit
of its answers (``dial481/locomo-audit``, CC BY-NC 4.0) found 99 of the 1,540
scored answers wrong; Kazma is scored against both, the original answers and
the audited ones. Nothing of either is in the repository: the data lives in a
folder outside it (``--data``, checked by its SHA-256), read as untrusted;
the result file holds ids, categories and scores only.

**The speakers, written down before the first run** (decision 1). A LoCoMo
conversation is two people talking with each other, not with an assistant.
Kazma's route for that is a shared space (Spaces S1-11, ``memory/speakers``):

* each conversation is one shared space whose members are its two speakers
  (accounts ``locomo_a`` and ``locomo_b``, named as the data names them) and
  a third member who asks the questions (``locomo_asker``, "Asker"; ids
  shaped as an install's, with no hyphen), so that neither speaker is "user" to the reader: both are shown by name, as Kazma
  shows a space's other members (``Room.shown_subject``);
* each message is one turn by its speaker (``said_by``), written as the
  product writes a turn: the episode, the quick pass, then the deep-pass task
  (``worker_bootstrap._handle_micro_consolidation``), which files "I" under
  the speaker's own entry. Kazma's reply is empty: Kazma took no part;
* a shared photo is written as LoCoMo's caption of it, "[shares a photo:
  ...]" (the photo itself is not in the data);
* a session's turns are a minute apart from the session's date and time; the
  questions are asked a day after the last session (UTC);
* category 5 (adversarial: no answer to give, 446 questions) is left out,
  as the audit and the published numbers leave it out: 1,540 questions.

Not written, said beside every number: the weekly summaries and the nightly
merge (``longmemeval_written.py`` writes them for LongMemEval's stores only).

**What every run says it rests on** (the recall fixes plan's A0). Beside
the ten nearest messages, each plain method's nearest messages read whole
while they fit Kazma's block at its median and its 95th percentile over the
run's questions (``bge_p50``, ``bge_p95``, ``bm25_p50``, ``bm25_p95``); the
free proxies on every row, with no model (an evidence message is shown, from
LoCoMo's ``evidence`` ids; every evidence session is shown; the answer's
text is in what the reader reads); and ``kazma_turn``, Kazma's own chat turn
asked by the asker on the fixed sample of 300 questions drawn by category
before any run (``tests/fixtures/locomo/turn_sample.json``, ``sample``).
``proxies`` writes the proxies alone, with no model call.

Commands::

    python scripts/locomo_bench.py check --data DIR
    python scripts/locomo_bench.py sample --data DIR      # the own turn's fixed sample (once)
    python scripts/locomo_bench.py proxies --data DIR --label L --out FILE   # no model
    DASHSCOPE_API_KEY=... python scripts/locomo_bench.py extract --data DIR --base-url URL \\
        [--model qwen3.8-flash] [--prices HIT MISS OUT --stop-usd N]
    DASHSCOPE_API_KEY=... python scripts/locomo_bench.py answer --data DIR --base-url URL \\
        [--model qwen3.7-plus --judge qwen3.8-flash --judge2 qwen3.7-plus]
    # --provider vertex-key reads VERTEX_API_KEY, VERTEX_PROJECT_ID and VERTEX_LOCATION.

The reader is shown, in turn: Kazma's recall block (as a chat turn's model
sees it), the whole conversation, the sessions holding the evidence (the
oracle), and the ten messages bge-m3 and BM25 put nearest the question (the
plain baselines). Its prompt is the answer prompt the published LoCoMo
numbers use (``evaluation/config/prompts.yaml``'s ``answer_prompt_mem0``,
read from the audit's copy in the data folder, Apache 2.0); LongMemEval's
judge prompt scores each answer, as on Kazma's other pages.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import longmemeval_bench as bench  # noqa: E402
import longmemeval_facts_pilot as pilot  # noqa: E402

FIXTURES = REPO / "tests" / "fixtures" / "locomo"
ANSWERS = FIXTURES / "answers.json"
DATA_FILE = "locomo10.json"
AUDIT_DIR = "audit"
SOURCE = {
    "dataset": "snap-research/locomo",
    "commit": "3eb6f2c585f5",
    "sha256": {DATA_FILE: "79fa87e90f04081343b8c8debecb80a9a6842b76a7aa537dc9fdf651ea698ff4"},
    "licence": "CC BY-NC 4.0",
    "audit": "dial481/locomo-audit",
    "audit_commit": "9493fb4b4af4",
}
ATTRIBUTION = ("LoCoMo: Maharana, Lee, Tulyakov, Bansal, Barbieri and Fang, \"Evaluating Very Long-Term "
               "Conversational Memory of LLM Agents\", ACL 2024 (snap-research/locomo, CC BY-NC 4.0). Audited "
               "answers: dial481/locomo-audit (CC BY-NC 4.0). Reader prompt: EverMind-AI/EverMemOS (Apache 2.0).")
#: The members of each conversation's shared space (the mapping above).
SPEAKER_ACCOUNTS = ("locomo_a", "locomo_b")
ASKER = "locomo_asker"
ASKER_NAME = "Asker"
#: The adversarial category: no answer to score, left out.
LEFT_OUT_CATEGORY = 5
#: The audit's error types that change the answer (the others, a wrong
#: citation, change only the evidence).
ANSWER_ERRORS = ("HALLUCINATION", "TEMPORAL_ERROR", "ATTRIBUTION_ERROR", "AMBIGUOUS", "INCOMPLETE")
CONDITIONS = ("kazma", "full", "oracle", "bge_top10", "bm25_top10", *bench.EQUAL_SIZE)
#: The conditions a run may name: also Kazma's own turn, on the fixed sample.
ALL_CONDITIONS = (*CONDITIONS, bench.TURN)
#: The conditions that show retrieved messages: the free proxies are theirs.
RETRIEVED = ("kazma", "bge_top10", "bm25_top10", *bench.EQUAL_SIZE)
TURN_SAMPLE = FIXTURES / "turn_sample.json"
TURN_SEED = "kazma-locomo-turn-2026-12-02"
PROXIES = FIXTURES / "proxies.json"
GOLDS = ("original", "audited")
NOT_WRITTEN = "facts written; weekly summaries and the nightly merge not written"


# ── The data ────────────────────────────────────────────────────────────────


def load(data: Path, *, check: bool = True) -> list[dict[str, Any]]:
    path = data / DATA_FILE
    if check and bench._sha256(path) != SOURCE["sha256"][DATA_FILE]:
        raise SystemExit(f"{path}: not LoCoMo at {SOURCE['commit']}")
    items = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(items, list):
        raise SystemExit(f"{path}: not a list of conversations")
    return items


def parse_when(text: str) -> float:
    """LoCoMo's ``1:56 pm on 8 May, 2023`` as a Unix time (read in UTC)."""
    return datetime.strptime(str(text).strip(), "%I:%M %p on %d %B, %Y").replace(tzinfo=UTC).timestamp()


def sessions(conv: dict[str, Any]) -> list[tuple[int, float, list[dict[str, Any]]]]:
    """A conversation's sessions in order: number, start, messages."""
    c = conv["conversation"]
    out = []
    for key, value in c.items():
        m = re.fullmatch(r"session_(\d+)", key)
        if m and isinstance(value, list) and value:
            out.append((int(m.group(1)), parse_when(c[f"{key}_date_time"]), value))
    return sorted(out)


def message_text(message: dict[str, Any]) -> str:
    text = str(message.get("text") or "").strip()
    caption = str(message.get("blip_caption") or "").strip()
    return f"{text} [shares a photo: {caption}]".strip() if caption else text


def members(conv: dict[str, Any]) -> dict[str, str]:
    """Speaker name -> account (the mapping)."""
    c = conv["conversation"]
    return {str(c["speaker_a"]): SPEAKER_ACCOUNTS[0], str(c["speaker_b"]): SPEAKER_ACCOUNTS[1]}


def tenant_of(index: int) -> str:
    return f"locomo-{index}"


def room_of(conv: dict[str, Any], index: int) -> Any:
    """The conversation's shared space, as ``speakers.room`` would read it."""
    from types import MappingProxyType

    from kazma_core.memory.speakers import Member, Room

    people = {account: Member(account=account, name=name, called=())
              for name, account in members(conv).items()}
    people[ASKER] = Member(account=ASKER, name=ASKER_NAME, called=())
    return Room(space=tenant_of(index), shared=True, members=MappingProxyType(people))


def history_rows(conv: dict[str, Any], index: int) -> list[dict[str, Any]]:
    """Every message as the episode row the writer stores for its speaker's
    turn, with its session and dialogue id."""
    from kazma_core.memory.dual_write import episode_row

    who = members(conv)
    rows = []
    for number, start, messages in sessions(conv):
        for i, message in enumerate(messages, 1):
            row = episode_row(session_id=f"locomo-{index}-s{number}", turn_number=i,
                              user_text=message_text(message), assistant_text="", tenant_id=tenant_of(index),
                              source="benchmark", created_at=start + i * 60,
                              metadata={"said_by": who[str(message["speaker"])]})
            rows.append({"row": row, "session": str(number), "dia_id": str(message.get("dia_id") or ""),
                         "speaker": str(message["speaker"]), "evidence": False})
    return rows


def audited_answers(data: Path) -> dict[tuple[int, str], str]:
    """(conversation, question) -> the audit's answer, for the errors that
    change the answer."""
    path = data / AUDIT_DIR / "errors.json"
    out: dict[tuple[int, str], str] = {}
    for err in json.loads(path.read_text(encoding="utf-8")):
        if str(err.get("error_type")) not in ANSWER_ERRORS or not err.get("correct_answer"):
            continue
        m = re.fullmatch(r"locomo_(\d+)_qa\d+", str(err.get("question_id") or ""))
        if m:
            out[(int(m.group(1)), str(err["question"]).strip())] = str(err["correct_answer"])
    return out


def questions(items: list[dict[str, Any]], audited: dict[tuple[int, str], str]) -> list[dict[str, Any]]:
    """Every scored question: its id, conversation, category, both answers,
    and the sessions its evidence names."""
    out = []
    for index, conv in enumerate(items):
        for n, qa in enumerate(conv["qa"], 1):
            if int(qa.get("category") or 0) == LEFT_OUT_CATEGORY or "answer" not in qa:
                continue
            text = str(qa["question"]).strip()
            original = str(qa["answer"])
            out.append({"id": f"locomo_{index}_qa{n}", "conv": index, "category": int(qa["category"]),
                        "question": text, "original": original,
                        "audited": audited.get((index, text), original),
                        "changed": (index, text) in audited,
                        "evidence": [str(e) for e in qa.get("evidence") or []]})
    return out


def evidence_sessions(evidence: list[str]) -> set[str]:
    return {m.group(1) for e in evidence for m in re.finditer(r"D(\d+):", e)}


def evidence_ids(evidence: list[str]) -> set[str]:
    """The dialogue ids LoCoMo's ``evidence`` names (``D1:3``), however the
    field joins them."""
    return {m.group(0) for e in evidence for m in re.finditer(r"D\d+:\d+", e)}


def proxies(q: dict[str, Any], shown: list[dict[str, Any]], context: str) -> list[bool | None]:
    """The free proxies of one condition for *q* (``bench.PROXY_FIELDS``):
    an evidence message is among *shown*; every evidence session has a
    message among them; the answer's text is in *context*, what the reader
    reads. None where the question gives nothing to check."""
    wanted, sessions_ = evidence_ids(q["evidence"]), evidence_sessions(q["evidence"])
    words = bench.phrase_words(q["original"])
    return [any(e["dia_id"] in wanted for e in shown) if wanted else None,
            sessions_ <= {e["session"] for e in shown} if sessions_ else None,
            bench.holds_answer(context, words) if words else None]


def draw_turn_sample(asked: list[dict[str, Any]]) -> list[str]:
    """The own turn's fixed sample: 300 of the scored questions, by category."""
    by_cat: dict[str, list[str]] = {}
    for q in asked:
        by_cat.setdefault(str(q["category"]), []).append(q["id"])
    return bench.draw_by_category(by_cat, bench.TURN_SAMPLE_SIZE, TURN_SEED)


def asked_at(conv: dict[str, Any]) -> float:
    return sessions(conv)[-1][1] + 86400


# ── What the reader is shown ────────────────────────────────────────────────


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%d %B %Y, %H:%M")


def conversation_text(conv: dict[str, Any], *, only: set[str] | None = None) -> str:
    """The conversation as the published full-context baseline reads it:
    each session dated, each message under its speaker's name."""
    parts = []
    for number, start, messages in sessions(conv):
        if only is not None and str(number) not in only:
            continue
        lines = "\n".join(f"{m['speaker']}: {message_text(m)}" for m in messages)
        parts.append(f"Session {number} ({_when(start)}):\n{lines}")
    return "\n\n".join(parts)


def read_messages(entries: list[dict[str, Any]]) -> str:
    """Messages read whole, dated, under their speaker, oldest first."""
    shown = sorted(entries, key=lambda e: e["row"]["created_at"])
    return "\n".join(f"[{_when(e['row']['created_at'])}] {e['speaker']}: {e['row']['user_text']}" for e in shown)


def reader_template(data: Path) -> str:
    """The published LoCoMo answer prompt (``answer_prompt_mem0``), read from
    the audit's copy in the data folder."""
    import yaml

    held = yaml.safe_load((data / AUDIT_DIR / "evaluation" / "config" / "prompts.yaml").read_text(encoding="utf-8"))
    template = str(held["online_api"]["default"]["answer_prompt_mem0"])
    if "{context}" not in template or "{question}" not in template:
        raise SystemExit("prompts.yaml: the answer prompt has no {context} or {question}")
    return template


def judge_prompt(q: dict[str, Any], gold: str, response: str) -> str:
    """LongMemEval's judge prompt: plain, and with its off-by-one rule for
    LoCoMo's temporal category (2)."""
    kind = "temporal-reasoning" if q["category"] == 2 else "plain"
    return bench.JUDGE[kind].format(q["question"], q[gold], response)


# ── Writing each conversation the product's way ─────────────────────────────


def work_folder(data: Path, label: str) -> Path:
    return data / "cache" / "kazma" / f"{pilot.prompt_tag()}-{label}"


def _quick_pass(db: str, ops: str, row: dict[str, Any], said_by: str) -> None:
    from kazma_core.memory.belief_extractor import extract_and_apply_beliefs_sync
    from kazma_core.memory.config import read_memory_cfg

    primary, o = pilot._connect(db), pilot._connect(ops)
    try:
        extract_and_apply_beliefs_sync(primary, o, row["user_text"] or "", "", session_id=row["session_id"],
                                       turn=row["turn_number"], tenant_id=row["tenant_id"], cfg=read_memory_cfg(),
                                       now=row["created_at"], said_by=said_by)
    finally:
        primary.close()
        o.close()


def _seed(rows: list[dict[str, Any]], db: Path, ops: Path) -> None:
    from kazma_core.memory.schema_v2 import ensure_ops_schema, ensure_primary_schema

    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        ensure_primary_schema(conn)
        bench._seed_history(conn, rows)
    finally:
        conn.close()
    o = sqlite3.connect(str(ops))
    try:
        ensure_ops_schema(o)
    finally:
        o.close()


async def write_conversation(index: int, conv: dict[str, Any], folder: Path, spend: Any) -> dict[str, Any]:
    """One conversation's store, written message by message as the product
    writes a member's turn in a shared space."""
    import asyncio

    from kazma_core.memory import worker_bootstrap
    from kazma_core.memory.belief_extractor import is_filler_turn

    done = folder / "done" / f"conv-{index}.json"
    if done.is_file():
        return json.loads(done.read_text(encoding="utf-8"))
    db, ops = folder / "stores" / f"conv-{index}.db", folder / "stores" / f"conv-{index}.ops.db"
    for path in (db, ops):
        for suffix in ("", "-wal", "-shm"):
            Path(str(path) + suffix).unlink(missing_ok=True)  # a store a stop cut off: written again
    pilot._STORE.set((str(db), str(ops)))
    rows = history_rows(conv, index)
    await asyncio.to_thread(_seed, rows, db, ops)
    stats = {"messages": len(rows), "quick": 0, "deep": 0, "deep_failed": 0}
    started = time.monotonic()
    for entry in rows:
        row = entry["row"]
        user = (row["user_text"] or "").strip()
        if not user:
            continue
        await asyncio.to_thread(_quick_pass, str(db), str(ops), row, row["meta"]["said_by"])
        stats["quick"] += 1
        if is_filler_turn(user):
            continue  # small talk queues no deep pass
        for attempt in range(4):
            if await worker_bootstrap._handle_micro_consolidation({"episode_id": row["id"]}):
                stats["deep"] += 1
                break
            if spend.reached:
                raise pilot.SpendLimitError(f"conv {index}: ${spend.usd:.2f} of ${spend.stop:.2f} spent")
            await asyncio.sleep(20 * (attempt + 1))
        else:
            stats["deep_failed"] += 1
    stats.update(await asyncio.to_thread(pilot.store_counts, db))
    stats["by_member"] = await asyncio.to_thread(facts_by_member, db)
    stats["seconds"] = round(time.monotonic() - started)
    done.write_text(json.dumps(stats) + "\n", encoding="utf-8")
    print(f"  conv {index}: {stats}", flush=True)
    return stats


def facts_by_member(db: Path) -> dict[str, int]:
    """Current facts filed under each member's entry (counts only)."""
    from kazma_core.memory.speakers import entry_id

    conn = sqlite3.connect(str(db))
    try:
        return {account: int(conn.execute(
            "SELECT COUNT(*) FROM beliefs WHERE subject = ? AND valid_until IS NULL AND invalidated_at IS NULL",
            (entry_id(account),)).fetchone()[0]) for account in (*SPEAKER_ACCOUNTS, ASKER)}
    finally:
        conn.close()


def private_rooms(items: list[dict[str, Any]]) -> Iterator[None]:
    """Every conversation's shared space, answered with no identity store."""
    import contextlib

    from kazma_core.memory.speakers import private_room

    stack = contextlib.ExitStack()
    for index, conv in enumerate(items):
        stack.enter_context(private_room(room_of(conv, index)))
    return stack  # type: ignore[return-value]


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

    items = load(args.data)[: args.limit or None]
    folder = work_folder(args.data, args.label)
    for sub in ("stores", "done"):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    spend = pilot.Spend(tuple(args.prices) if args.prices else None, args.stop_usd)
    model = pilot.CachedModel(LLMProvider(LLMConfig(
        base_url=endpoint.base_url, api_key=endpoint.key, model=endpoint.model,
        auth_header=endpoint.auth_header)),
                              folder / f"replies-{bench.file_part(args.model)}.jsonl", spend)
    embedder = pilot.PilotEmbedder(get_embedder(), args.data / "cache" / "kazma_vectors.npz",
                                   get_embedding_model_name(), folder / "vectors-extra.npz")
    texts = [e["row"]["embed_text"] for i, c in enumerate(items) for e in history_rows(c, i) if e["row"]["embed_text"]]
    embedder.fill(texts)
    registry = type("Registry", (), {"get_client": lambda self, *_a, **_k: model})()
    pilot._route_memory_paths()
    print(f"{len(items)} conversations, prompt {pilot.prompt_tag()}, {args.model}; {len(model.replies)} replies "
          f"held, ${spend.usd:.2f} spent", flush=True)

    async def run() -> list[dict[str, Any]]:
        gate = asyncio.Semaphore(args.workers)

        async def one(index: int, conv: dict[str, Any]) -> dict[str, Any]:
            async with gate:
                return await write_conversation(index, conv, folder, spend)

        return await asyncio.gather(*(one(i, c) for i, c in enumerate(items)))

    try:
        with private_rooms(items), \
                mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
                mock.patch("kazma_core.model_registry.get_model_registry", lambda: registry), \
                mock.patch("kazma_core.memory.belief_extractor._turn_zone", lambda: UTC):
            stats = asyncio.run(run())
    except pilot.SpendLimitError as exc:
        print(f"stopped at the spend limit: {exc}; usage this run {model.usage}", file=sys.stderr)
        return 3
    finally:
        embedder.save()
    total = {k: sum(int(s.get(k, 0)) for s in stats) for k in ("messages", "quick", "deep", "deep_failed", "facts")}
    (folder / "usage.json").write_text(json.dumps({"model": args.model, "this_run": model.usage, "total": total,
                                                   "usd_all_runs": round(spend.usd, 4)}, indent=1) + "\n",
                                       encoding="utf-8")
    print("totals", total, "usage this run", model.usage, f"${spend.usd:.2f} all runs")
    return 0


# ── Answering ───────────────────────────────────────────────────────────────


def kazma_block(q: dict[str, Any], conv: dict[str, Any], store: Path) -> tuple[str, dict[str, int]]:
    """The recall block a chat turn's model is shown for *q*, asked in the
    conversation's shared space by its asker, from a copy of its store."""
    block, shown, _ids = kazma_recall(q, conv, store)
    return block, shown


def kazma_recall(q: dict[str, Any], conv: dict[str, Any], store: Path) -> tuple[str, dict[str, int], list[str]]:
    """:func:`kazma_block`, and the ids of the messages recall showed."""
    from unittest import mock

    from kazma_core.db.sqlite_snapshot import snapshot_into
    from kazma_core.memory.recall import format_recall_block, recall
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    fd, path = tempfile.mkstemp(prefix="kazma-locomo-", suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        ensure_primary_schema(conn)
        snapshot_into(store, conn)
        with mock.patch("kazma_core.memory.recall._memory_zone", lambda: UTC):
            result = recall(q["question"], conn=conn, tenant_id=tenant_of(q["conv"]), limit=bench.LIMIT,
                            local_only=True, now=asked_at(conv), asker=ASKER)
            block = format_recall_block(result) if not result.empty else ""
        shown = {"turns": len(result.episodes), "facts": len(result.beliefs)}
        ids = [h.id for h in result.episodes]
    finally:
        conn.close()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(path + suffix)
            except OSError:
                pass
    return block or bench.NO_MEMORIES, shown, ids


def contexts(q: dict[str, Any], conv: dict[str, Any], rows: list[dict[str, Any]], store: Path,
             embedder: Any) -> dict[str, Any]:
    """What the reader is shown for *q* in each condition but the equal-size
    ones (:func:`fill_equal_size` adds them once Kazma's sizes are known),
    and the messages each retrieval condition showed."""
    block, shown, ids = kazma_recall(q, conv, store)
    by_id = {e["row"]["id"]: e for e in rows}
    out: dict[str, Any] = {"kazma": block, "shown": shown, "block_tokens": bench.shown_tokens(block),
                           "full": conversation_text(conv),
                           "oracle": conversation_text(conv, only=evidence_sessions(q["evidence"]))
                           or bench.NO_MEMORIES,
                           "entries": {"kazma": [by_id[i] for i in ids if i in by_id]}, "ranked": {}}
    for how in ("bge", "bm25"):
        ranked = bench.plain_top(q["question"], rows, how, embedder=embedder, k=bench.RANK_DEPTH)
        out["ranked"][how] = ranked
        out["entries"][f"{how}_top10"] = ranked[: bench.PLAIN_K]
        out[f"{how}_top10"] = read_messages(ranked[: bench.PLAIN_K]) or bench.NO_MEMORIES
    return out


def fill_equal_size(shown: dict[str, dict[str, Any]], budgets: dict[str, int]) -> None:
    """Each question's equal-size conditions, at Kazma's sizes over the run."""
    for ctx in shown.values():
        for name, entries in bench.equal_size(ctx.pop("ranked"), budgets, read_messages).items():
            ctx["entries"][name] = entries
            ctx[name] = read_messages(entries) or bench.NO_MEMORIES


def row_proxies(q: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    """A result row's free proxies: each retrieval condition's, and whether
    the answer's text is in the messages Kazma's recall showed, read whole
    (against the block, the difference is what the block cut)."""
    words = bench.phrase_words(q["original"])
    shown_text = " ".join(e["row"]["user_text"] for e in ctx["entries"]["kazma"])
    return {"proxies": {c: proxies(q, ctx["entries"][c], ctx[c]) for c in RETRIEVED if c in ctx["entries"]},
            "kazma_answer_in_shown": bench.holds_answer(shown_text, words) if words else None}


def build_contexts(items: list[dict[str, Any]], asked: list[dict[str, Any]], folder: Path, data: Path
                   ) -> tuple[dict[str, dict[str, Any]], dict[str, int], Any]:
    """Every asked question's contexts, Kazma's sizes and the embedder."""
    from unittest import mock

    from kazma_core.memory.embedder import get_embedder, get_embedding_model_name

    embedder = bench.CachedEmbedder(get_embedder(), data / "cache" / "kazma_vectors.npz",
                                    get_embedding_model_name())
    rows = {i: history_rows(c, i) for i, c in enumerate(items)}
    embedder.fill([e["row"]["embed_text"] for r in rows.values() for e in r if e["row"]["embed_text"]]
                  + [q["question"] for q in asked])
    shown: dict[str, dict[str, Any]] = {}
    with private_rooms(items), mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
            mock.patch("kazma_core.memory.recall._recall_deadline_s", lambda: 600.0):
        for n, q in enumerate(asked, 1):
            shown[q["id"]] = contexts(q, items[q["conv"]], rows[q["conv"]],
                                      folder / "stores" / f"conv-{q['conv']}.db", embedder)
            if n % 100 == 0:
                print(f"  {n} of {len(asked)} contexts built", flush=True)
    budgets = bench.size_budgets([{"block_tokens": ctx["block_tokens"]} for ctx in shown.values()])
    fill_equal_size(shown, budgets)
    return shown, budgets, embedder


def judge_answer(entry: dict[str, Any], q: dict[str, Any], *, judges: list[Any]) -> None:
    """Judge the answer *entry* holds against both answers, asking only the
    verdicts it lacks; each verdict kept under its answer and its model."""
    if not entry.get("hypothesis"):
        return
    for gold in GOLDS:
        if gold == "audited" and not q["changed"]:
            continue  # the same answer: its verdict is the original's
        held = entry.setdefault("judged", {}).setdefault(gold, {})
        for chat in judges:
            if chat is None or chat.model in held:
                continue
            verdict, usage = chat.ask(judge_prompt(q, gold, entry["hypothesis"]),
                                      max_tokens=bench.VERDICT_TOKENS + bench.THINKING_ROOM)
            if bench.usable_verdict(verdict, usage):
                held[chat.model] = {"verdict": verdict, "usage": usage}


def verdict(entry: dict[str, Any], q: dict[str, Any], gold: str, model: str | None) -> bool | None:
    if not model:
        return None
    held = (entry.get("judged") or {}).get(gold if gold == "original" or q["changed"] else "original") or {}
    found = bench.judged_by(held, model)
    return None if found is None else bench._says_yes(found.get("verdict"))


def summarise(results: list[dict[str, Any]], conditions: tuple[str, ...], judge2: str | None) -> dict[str, Any]:
    def rate(rows: list[dict[str, Any]], key: str) -> float | None:
        held = [r[key] for r in rows if r.get(key) is not None]
        return round(sum(1 for v in held if v) / len(held), 4) if held else None

    def part(rows: list[dict[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {"n": len(rows)}
        for c in conditions:
            # The questions each rate is out of: one the reader never answered
            # (an error past its tries) is counted apart, never dropped unsaid.
            out[f"{c}_n"] = sum(1 for r in rows if r.get(f"{c}_original") is not None)
            for gold in GOLDS:
                out[f"{c}_{gold}"] = rate(rows, f"{c}_{gold}")
                if judge2:
                    out[f"{c}_{gold}_judge2"] = rate(rows, f"{c}_{gold}_judge2")
                    # The second judge's rate is out of its own verdicts.
                    out[f"{c}_{gold}_judge2_n"] = sum(1 for r in rows if r.get(f"{c}_{gold}_judge2") is not None)
        return out

    cats = sorted({r["category"] for r in results})
    agree = [r[f"{c}_original"] == r[f"{c}_original_judge2"] for r in results for c in conditions
             if judge2 and r.get(f"{c}_original") is not None and r.get(f"{c}_original_judge2") is not None]
    sizes = sorted(int(r.get("block_tokens") or 0) for r in results)
    unanswered = {c: sum(1 for r in results if r.get(f"{c}_original") is None) for c in conditions}
    return {"overall": part(results), "unanswered": unanswered, "categories": {str(c): part([r for r in results if r["category"] == c])
                                                     for c in cats},
            "judges_agree": round(sum(agree) / len(agree), 4) if agree else None, "judges_agree_n": len(agree),
            "kazma_block_tokens": {"p50": sizes[len(sizes) // 2] if sizes else 0,
                                   "p95": sizes[min(len(sizes) - 1, round(0.95 * (len(sizes) - 1)))] if sizes else 0}}


def usage_of(cache: dict[str, Any], ids: list[str], conditions: tuple[str, ...]) -> dict[str, Any]:
    out = {"reader_calls": 0, "reader_prompt": 0, "reader_completion": 0, "reader_cached": 0,
           "judge_calls": 0, "judge_prompt": 0, "judge_completion": 0}
    for qid in ids:
        for c in conditions:
            entry = (cache.get(qid) or {}).get(c) or {}
            u = entry.get("reader_usage") or {}
            if u:
                out["reader_calls"] += int(u.get("calls", 1)) if c == bench.TURN else 1
                out["reader_prompt"] += int(u.get("prompt_tokens", 0))
                out["reader_completion"] += bench.billed_output(u)
                out["reader_cached"] += int(u.get("prompt_cache_hit_tokens", 0))
            for held in (entry.get("judged") or {}).values():
                for v in held.values():
                    out["judge_calls"] += 1
                    out["judge_prompt"] += int((v.get("usage") or {}).get("prompt_tokens", 0))
                    out["judge_completion"] += bench.billed_output(v.get("usage") or {})
    return out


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

    items = load(args.data)
    asked = questions(items, audited_answers(args.data))
    if args.limit:
        asked = asked[: args.limit]
    folder = work_folder(args.data, args.label)
    lacking = sorted({q["conv"] for q in asked if not (folder / "done" / f"conv-{q['conv']}.json").is_file()})
    if lacking:
        print(f"conversations not written yet: {lacking} (run extract first)", file=sys.stderr)
        return 2
    conditions = tuple(args.conditions)
    category = {q["id"]: str(q["category"]) for q in asked}
    sample = bench.turn_sample(TURN_SAMPLE, args.turn_size, category.__getitem__)         if bench.TURN in conditions else set()
    template = reader_template(args.data)
    cache_path = args.data / "cache" / f"answers-{bench.file_part(args.model)}-{args.reasoning}-{args.label}{args.run}.json"
    cache: dict[str, Any] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
    shown, budgets, embedder = build_contexts(items, asked, folder, args.data)
    if bench.TURN in conditions:
        # Kazma's own turn, asked by the conversation's asker, one at a time,
        # on the fixed sample only (A0).
        def save() -> None:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")

        asks = [{"id": q["id"], "question": q["question"], "now": asked_at(items[q["conv"]]),
                 "tenant": tenant_of(q["conv"]), "store": folder / "stores" / f"conv-{q['conv']}.db",
                 "block": shown[q["id"]]["kazma"], "asker": ASKER} for q in asked if q["id"] in sample]
        with mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
                mock.patch("kazma_core.memory.recall._recall_deadline_s", lambda: 600.0):
            bench.ask_turns(asks, cache, save, model=endpoint.model, endpoint=endpoint, reasoning=args.reasoning,
                            rooms=private_rooms(items))
    reader = bench.Chat(model=endpoint.model, base_url=endpoint.base_url, key=endpoint.key,
                        reasoning=args.reasoning, headers=endpoint.headers)
    judges = [bench.Chat(model=args.judge, base_url=endpoint.base_url, key=endpoint.key, headers=endpoint.headers),
              bench.Chat(model=args.judge2, base_url=endpoint.base_url, key=endpoint.key, headers=endpoint.headers) if args.judge2 else None]
    # A verdict is kept under the model its judge asked (Agent Platform's ids
    # gain "google/"): the rows read it under that same name.
    args.judge, args.judge2 = judges[0].model, (judges[1].model if judges[1] else None)
    by_id = {q["id"]: q for q in asked}

    def ask_one(qid: str, condition: str) -> None:
        q = by_id[qid]
        if condition == bench.TURN:
            # Answered by Kazma's turn above, on the sample: judged here.
            if qid in sample:
                judge_answer(cache.setdefault(qid, {}).setdefault(condition, {}), q, judges=judges)
            return
        prompt = template.replace("{context}", shown[qid][condition]).replace("{question}", q["question"])
        entry = cache.setdefault(qid, {}).setdefault(condition, {})
        bench._fresh_entry(entry, prompt)
        if "hypothesis" not in entry:
            text, usage = reader.ask(prompt, max_tokens=bench.READER_TOKENS[args.reasoning])
            if "error" in usage:
                entry["reader_error"] = usage["error"]
                return
            entry.update({"hypothesis": text, "reader_usage": usage})
            entry.pop("reader_error", None)
        judge_answer(entry, q, judges=judges)

    jobs = [(q["id"], c) for q in asked for c in conditions]
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for n, _ in enumerate(pool.map(lambda job: ask_one(*job), jobs), 1):
            if n % 50 == 0:
                cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
                print(f"  {n} of {len(jobs)} answered and judged", flush=True)
    cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    results = []
    for q in asked:
        row: dict[str, Any] = {"id": q["id"], "conv": q["conv"], "category": q["category"],
                               "answer_audited": q["changed"], "kazma_shown": shown[q["id"]]["shown"],
                               "block_tokens": shown[q["id"]]["block_tokens"],
                               **row_proxies(q, shown[q["id"]])}
        for c in conditions:
            entry = (cache.get(q["id"]) or {}).get(c) or {}
            if c == bench.TURN and q["id"] in sample:
                row.update(bench.turn_row(entry))
            row[f"{c}_prompt_tokens"] = int((entry.get("reader_usage") or {}).get("prompt_tokens", 0))
            if (entry.get("reader_usage") or {}).get("cut_at_limit"):
                row[f"{c}_cut"] = True
            for gold in GOLDS:
                row[f"{c}_{gold}"] = verdict(entry, q, gold, args.judge)
                if args.judge2:
                    row[f"{c}_{gold}_judge2"] = verdict(entry, q, gold, args.judge2)
        results.append(row)
    writes = [json.loads((folder / "done" / f"conv-{i}.json").read_text(encoding="utf-8"))
              for i in sorted({q["conv"] for q in asked})]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    summary = summarise(results, conditions, args.judge2)
    summary["prompt_tokens_mean"] = {c: round(sum(r[f"{c}_prompt_tokens"] for r in results) / max(1, len(results)))
                                     for c in conditions if c != bench.TURN}
    if bench.TURN in conditions:
        summary["turn"] = bench.summarise_turns([r for r in results if r["id"] in sample])
    summary["proxies"] = bench.proxy_rates(results, [c for c in RETRIEVED if c in conditions or c == "kazma"])
    summary["size_budgets"] = budgets
    out.write_text(bench.dump_result({
        "source": SOURCE, "attribution": ATTRIBUTION, "questions": len(asked), "reader": args.model,
        "reader_reasoning": args.reasoning, "judge": args.judge, "judge2": args.judge2,
        "conditions": list(conditions), "provider": endpoint.label,
        "made_on": datetime.now(UTC).date().isoformat(), "limit": bench.LIMIT, "written_with": NOT_WRITTEN,
        "speakers": "a shared space of the two speakers and an asker (scripts/locomo_bench.py)",
        "left_out": f"category {LEFT_OUT_CATEGORY} (adversarial, no answer to score)",
        "written": {"messages": sum(w["messages"] for w in writes), "deep": sum(w["deep"] for w in writes),
                    "deep_failed": sum(w["deep_failed"] for w in writes), "facts": sum(w.get("facts", 0) for w in writes),
                    "by_member": {a: sum((w.get("by_member") or {}).get(a, 0) for w in writes)
                                  for a in (*SPEAKER_ACCOUNTS, ASKER)}},
        "what": "One reader answers each LoCoMo question from Kazma's recall block (the conversation written as a "
                "shared space of its two speakers), the whole conversation, the evidence sessions (oracle) and "
                "the ten nearest messages by bge-m3 and BM25, and from each method's nearest messages that fit "
                "Kazma's median and 95th-percentile block (size_budgets); kazma_turn asks Kazma's own chat turn "
                "on the fixed sample. LongMemEval's judge scores each answer against the original and the "
                "audited answer. The free proxies (no model) are on every row. Ids, categories and scores only.",
        "turn_sample": len(sample) if bench.TURN in conditions else 0,
        "usage": usage_of(cache, [q["id"] for q in asked], conditions), "spend": bench.say_spend(), **summary,
        "results": [compact(r, conditions) for r in results],
    }), encoding="utf-8", newline="\n")
    print(json.dumps(summary["overall"], indent=1))
    return 0


def compact(row: dict[str, Any], conditions: tuple[str, ...]) -> dict[str, Any]:
    """A result row as the file keeps it: a verdict list a condition
    (``[original, audited, original by judge2, audited by judge2]``, the
    audited ones the original's when the audit changed nothing), without
    the per-question token counts (their means are in the summary); the free
    proxies, a ``bench.PROXY_FIELDS`` list a retrieval condition."""
    out = {k: row[k] for k in ("id", "conv", "category", "answer_audited", "kazma_shown", "block_tokens")}
    for key in ("proxies", "kazma_answer_in_shown"):
        if key in row:
            out[key] = row[key]
    for c in conditions:
        out[c] = [row.get(f"{c}_{g}{j}") for j in ("", "_judge2") for g in GOLDS]
        if row.get(f"{c}_cut"):
            out[f"{c}_cut"] = True
    return out


def _cmd_sample(args: argparse.Namespace) -> int:
    """Draw the own turn's fixed sample (once, before any run) into its file."""
    items = load(args.data)
    asked = questions(items, audited_answers(args.data))
    ids = draw_turn_sample(asked)
    by_cat: dict[str, int] = {}
    for q in asked:
        if q["id"] in set(ids):
            by_cat[str(q["category"])] = by_cat.get(str(q["category"]), 0) + 1
    TURN_SAMPLE.parent.mkdir(parents=True, exist_ok=True)
    TURN_SAMPLE.write_text(json.dumps({"seed": TURN_SEED, "drawn_from": len(asked), "size": len(ids),
                                       "by_category": by_cat, "ids": ids}, indent=1) + "\n",
                           encoding="utf-8", newline="\n")
    print(json.dumps({"size": len(ids), "by_category": by_cat}))
    return 0


def _cmd_proxies(args: argparse.Namespace) -> int:
    """The free proxies on every question, with no model call."""
    bench._private_data_folder()
    bench._limit_cpu_threads()
    items = load(args.data)
    asked = questions(items, audited_answers(args.data))[: args.limit or None]
    folder = work_folder(args.data, args.label)
    lacking = sorted({q["conv"] for q in asked if not (folder / "done" / f"conv-{q['conv']}.json").is_file()})
    if lacking:
        print(f"conversations not written yet: {lacking} (run extract first)", file=sys.stderr)
        return 2
    shown, budgets, _embedder = build_contexts(items, asked, folder, args.data)
    rows = [{"id": q["id"], "category": q["category"], "block_tokens": shown[q["id"]]["block_tokens"],
             **row_proxies(q, shown[q["id"]])} for q in asked]
    cats = sorted({str(r["category"]) for r in rows})
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(bench.dump_result({
        "source": SOURCE, "questions": len(rows), "label": args.label, "limit": bench.LIMIT,
        "made_on": datetime.now(UTC).date().isoformat(), "size_budgets": budgets,
        "what": "The free proxies (no model): an evidence message shown, every evidence session shown, the "
                "answer's text in what each condition shows; Kazma's recall and the plain methods at ten "
                "messages and at Kazma's sizes. Ids and booleans only.",
        "overall": bench.proxy_rates(rows, list(RETRIEVED)),
        "categories": {c: bench.proxy_rates([r for r in rows if str(r["category"]) == c], list(RETRIEVED))
                       for c in cats},
        "results": rows,
    }), encoding="utf-8", newline="\n")
    print(json.dumps(bench.proxy_rates(rows, list(RETRIEVED))["kazma"]))
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    items = load(args.data)
    asked = questions(items, audited_answers(args.data))
    print(json.dumps({"conversations": len(items), "messages": sum(len(history_rows(c, i)) for i, c in enumerate(items)),
                      "questions": len(asked), "answers_audited": sum(q["changed"] for q in asked)}))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("check", "sample", "proxies", "extract", "answer"):
        s = sub.add_parser(name)
        s.add_argument("--data", required=True, type=Path, help="the folder LoCoMo and its audit were put in")
        if name in ("check", "sample"):
            continue
        if name == "proxies":
            s.add_argument("--label", default="qwen", help="the written run's name")
            s.add_argument("--limit", type=int, default=None)
            s.add_argument("--out", default=str(PROXIES))
            continue
        s.add_argument("--base-url", default="")
        s.add_argument("--key-env", default="DASHSCOPE_API_KEY")
        bench.add_bench_provider(s)
        s.add_argument("--label", default="qwen", help="the written run's name")
        s.add_argument("--limit", type=int, default=None)
        s.add_argument("--workers", type=int, default=4)
        if name == "extract":
            s.add_argument("--model", default="qwen3.8-flash")
            s.add_argument("--prices", type=float, nargs=3, metavar=("HIT", "MISS", "OUT"))
            s.add_argument("--stop-usd", type=float)
        else:
            s.add_argument("--model", default="qwen3.7-plus")
            s.add_argument("--reasoning", choices=bench.READER_REASONING, default="default")
            s.add_argument("--judge", default="qwen3.8-flash")
            s.add_argument("--judge2", default="qwen3.7-plus")
            s.add_argument("--conditions", nargs="+", choices=ALL_CONDITIONS, default=list(CONDITIONS))
            s.add_argument("--run", default="", help="a run of its own (its cache is kept apart)")
            bench.add_turn_size(s)
            bench.add_spend_cap(s)
            s.add_argument("--out", default=str(ANSWERS))
    args = p.parse_args(argv)
    if args.cmd == "extract" and args.stop_usd is not None and not args.prices:
        p.error("--stop-usd needs --prices")
    return {"check": _cmd_check, "sample": _cmd_sample, "proxies": _cmd_proxies, "extract": _cmd_extract,
            "answer": _cmd_answer}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
