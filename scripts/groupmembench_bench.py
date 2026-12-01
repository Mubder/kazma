#!/usr/bin/env python3
"""GroupMemBench, measured the product's way (the memory plan's W9).

GroupMemBench (Yang, Lai, Wang, Chang, Harari and Gabrilovich, NeurIPS 2026,
"Benchmarking LLM Agent Memory in Multi-Party Conversations"; code
``UCSB-NLP-Chang/GroupMemBench`` at ``461f00c3e8a1``, MIT; data
``kimperyang/GroupMemBench`` at ``163516af2d5a``, CC BY 4.0) is multi-party
talk across channels. This run is the Healthcare domain: ten channels,
30,000 messages, 130 questions in six types. Nothing of it is in the
repository. The data lives in a folder outside it (``--data``), every pinned
file checked by its SHA-256, read as untrusted; the result file holds ids,
categories and scores only.

**The mapping, written down before the first run.** The questions do not
name a channel (no such field; 126 of 130 do not mention one, and each
asking user sits in several channels), so they are domain-wide. Kazma's
route for that is one shared space holding the whole domain (Spaces S1-11,
``memory/speakers``), not one space a channel:

* the space's members are every poster in the domain (account ``gmb_user_1``
  for ``User_1``, and so on, shown under the data's own id) and one asker
  who wrote nothing (``gmb_asker``, "Asker"). Recall prints that name with
  spaces (``User_1`` is shown as "User 1"). A role is not a name: two
  posters share "Nurse Leader", and two share "Health IT Specialist", so a
  role is never a name the room files under;
* each message is one turn by its poster (``said_by``), the message's
  content only, Kazma's reply empty (a ``reply_to`` is another poster, not
  Kazma). A dated message is written at its timestamp, read in UTC; when
  every message in a channel is dated the channel is written in timestamp
  order (the file has a few inversions). A message with no timestamp stays
  in file order, a minute after the one before it;
* the questions are asked by the asker, a day after the domain's last
  message. The reader is also told the question's ``asking_user_id``, in
  the benchmark's own prompt, which is what resolves a "my" question;
* stores are one a channel, written in parallel (``--workers``), each
  channel sequential, all of them that one space. A fact said in one
  channel is not seen by another's deep pass. When the questions are asked
  the channel stores are copied into one store and the real ``recall()``
  runs once.

Not written, said beside every number: the weekly summaries and the nightly
merge (``longmemeval_written.py`` writes them for LongMemEval's stores only).

The reader (``longmemeval_bench.Chat``, qwen3.7-plus, reasoning ``default``)
is shown, in turn: Kazma's recall block, and the ten messages bge-m3 and
BM25 put nearest the question (``longmemeval_bench.plain_top``). The plain
search string is the asking user's id plus the question, as the benchmark's
baselines search; Kazma's recall is asked the question alone. Kazma's BM25
tokenises with a word pattern (casefold); the benchmark's ranker keeps
only letters, digits and underscores. Passages for the baselines carry the
benchmark's header (author, role, channel, phase, topic, time). The judge
prompt is the benchmark's own
(``prompts/hipporag_judge_system.txt``), judge qwen3.8-flash and second
judge qwen3.7-plus. Abstention is scored as every other type: the judge
compares the answer with that question's gold (this drop has one distinct
gold for all 19). A ``Final: Incorrect`` is a miss. A call that never
returns is unanswered, never dropped.

``Chat`` sends one user message at temperature 0, so the benchmark's system
prompt is placed at the head of that message (the benchmark calls them at
0.2, system and user apart). The judge is given 256 tokens because its
prompt asks for a paragraph and then ``Final:``.

**What every run says it rests on** (the recall fixes plan's A0). Beside
the ten nearest messages, each plain method's nearest messages read whole
while they fit Kazma's block at its median and its 95th percentile over the
run's questions (``bge_p50``, ``bge_p95``, ``bm25_p50``, ``bm25_p95``); and
the free proxies on every row, with no model: the answer's text is in what
the reader reads (for an answer of at most :data:`PHRASE_WORDS` words). The
data names no evidence messages, so the evidence proxies do not apply here.
``extract --rounds N`` writes each channel's first N messages only (the
plan's G0, a priced slice).

**Written as the product writes** (the plan's D2): ``written`` merges the
channel stores into the domain's one store and adds the weekly summaries and
roll-ups and the nightly merge, with the product's own code as of the
question's time (``longmemeval_written.write_rest``; as after an import, said
beside every number), in the domain's shared space; ``answer --written``
reads that store.

Commands::

    python scripts/groupmembench_bench.py check --data DIR
    DASHSCOPE_API_KEY=... python scripts/groupmembench_bench.py extract --data DIR --base-url URL \\
        [--model qwen3.8-flash] [--prices HIT MISS OUT --stop-usd N]
    DASHSCOPE_API_KEY=... python scripts/groupmembench_bench.py answer --data DIR --base-url URL \\
        [--model qwen3.7-plus --judge qwen3.8-flash --judge2 qwen3.7-plus]
    # --provider vertex-key reads VERTEX_API_KEY, VERTEX_PROJECT_ID and VERTEX_LOCATION.
"""

from __future__ import annotations

import argparse
import html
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

FIXTURES = REPO / "tests" / "fixtures" / "groupmembench"
ANSWERS = FIXTURES / "answers.json"
DATA_FILE = "Healthcare.json"
DOMAIN = "Healthcare"
SOURCE = {
    "dataset": "kimperyang/GroupMemBench",
    "dataset_commit": "163516af2d5a",
    "code": "UCSB-NLP-Chang/GroupMemBench",
    "code_commit": "461f00c3e8a1",
    "licence": "data CC BY 4.0; code MIT",
    "domain": DOMAIN,
    "sha256": {
        DATA_FILE: "bc665c792847bab5c5e8e35e4d5ce0489e0b1b8217d15dc8261d5f878155a7cf",
        "prompts/hipporag_agent_system.txt": "c2019778844ba90e854d80bf25a9a0a316c50538acb9c12ce6dd070b7013865d",
        "prompts/hipporag_judge_system.txt": "abcd96fd2df5eff8d4d32d516da7d84847478a03928d39456f54770657966fc1",
        "questions/abstention.jsonl": "8f47085bf1d5d36eb025317ae7d148f864e76d45511f86e259c3c6780ff9ee0a",
        "questions/knowledge_update.jsonl": "0e520375ed9c38f74b05d2e1448bf1e280e330dc3be54e6d2f5481da745bb141",
        "questions/multi_hop.jsonl": "2d26f763ee5fff6a168f47c8f9b1447f44c4296e8f725e57ac917576aa1d1e0f",
        "questions/temporal.jsonl": "b9939a1094c60f0ab637ef8d2b8b27840ce4ad5b996f01b86aaeb9cffafe8549",
        "questions/term_ambiguity.jsonl": "a2383a68b45372ea70c39987ccfa00adce294c1fdaf352bff6c509e044d5b4bd",
        "questions/user_implicit.jsonl": "baaa29b89afb87dd685b6f275651262be732d09bb88c610866e18d4c7e1cc35a",
    },
}
ATTRIBUTION = ("GroupMemBench: Yang, Lai, Wang, Chang, Harari and Gabrilovich, \"GroupMemBench: Benchmarking "
               "LLM Agent Memory in Multi-Party Conversations\", NeurIPS 2026 "
               "(UCSB-NLP-Chang/GroupMemBench, code MIT; kimperyang/GroupMemBench, data CC BY 4.0).")
#: One shared space for the whole domain (the mapping above).
TENANT = "groupmem-healthcare"
ASKER = "gmb_asker"
ASKER_NAME = "Asker"
#: The benchmark's six types, in its own order. Abstention is one of them.
QUESTION_TYPES = ("multi_hop", "knowledge_update", "temporal", "user_implicit", "term_ambiguity", "abstention")
CONDITIONS = ("kazma", "bge_top10", "bm25_top10", *bench.EQUAL_SIZE)
RETRIEVED = CONDITIONS
#: An answer longer than this many words is never found word for word.
PHRASE_WORDS = 8
NOT_WRITTEN = "facts written; weekly summaries and the nightly merge not written"
WRITTEN_ALL = ("facts, the weekly summaries and roll-ups, and the nightly merge written, the last two at the "
               "question's time as after an import, on the merged domain store (scripts/longmemeval_written.write_rest)")
#: The judge writes a paragraph and then ``Final:`` (the benchmark's max).
JUDGE_TOKENS = 256
#: Tables whose row counts the merge checks: a dropped row is a failed merge.
_MERGED = ("episodes", "beliefs", "episode_passages")
_SAFE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PASSAGE_TAGS = (
    ("role", "speaker_role"), ("channel", "channel"), ("phase", "phase_name"), ("topic", "topic"),
    ("timestamp", "timestamp"), ("reply_to", "reply_to"), ("msg_node", "msg_node"),
)


# ── The data ────────────────────────────────────────────────────────────────


def _check_hash(path: Path, rel: str) -> None:
    if bench._sha256(path) != SOURCE["sha256"][rel]:
        raise SystemExit(f"{path}: not GroupMemBench ({DOMAIN}) at {SOURCE['dataset_commit']}")


def load(data: Path, *, check: bool = True) -> dict[str, list[dict[str, Any]]]:
    """The domain's channels: name -> messages, in the file's order."""
    path = data / DATA_FILE
    if check:
        _check_hash(path, DATA_FILE)
    held = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(held, dict) or not all(isinstance(v, list) for v in held.values()):
        raise SystemExit(f"{path}: not a map of channel name to messages")
    return held


def _prompt(data: Path, name: str) -> str:
    rel = f"prompts/{name}"
    path = data / rel
    _check_hash(path, rel)
    return path.read_text(encoding="utf-8").strip()


def judge_system(data: Path) -> str:
    """The benchmark's judge prompt (its system text)."""
    text = _prompt(data, "hipporag_judge_system.txt")
    if "Final: Correct" not in text or "Final: Incorrect" not in text:
        raise SystemExit("the judge prompt has no Final: Correct / Incorrect line")
    return text


def agent_system(data: Path) -> str:
    """The benchmark's reader prompt (its system text)."""
    text = _prompt(data, "hipporag_agent_system.txt")
    if "Final:" not in text:
        raise SystemExit("the reader prompt has no Final: line")
    return text


def questions(data: Path, *, check: bool = True) -> list[dict[str, Any]]:
    """Every question, domain-wide. One that names a channel is refused:
    this harness's mapping is one space for the whole domain."""
    out = []
    seen: set[str] = set()
    for kind in QUESTION_TYPES:
        rel = f"questions/{kind}.jsonl"
        path = data / rel
        if check:
            _check_hash(path, rel)
        if not path.is_file():
            raise SystemExit(f"{path}: missing question file")
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            if any("channel" in str(key).lower() for key in obj):
                raise SystemExit(f"{path}: a question names a channel; this run's questions are domain-wide")
            qid = str(obj.get("id") or "")
            if not qid or qid in seen:
                raise SystemExit(f"question id {qid!r} is missing or repeated")
            seen.add(qid)
            out.append({"id": qid, "category": kind, "question": str(obj.get("question") or ""),
                        "answer": str(obj.get("answer") or ""),
                        "asking_user_id": str(obj.get("asking_user_id") or ""), "space": TENANT})
    return out


def parse_when(text: str) -> float | None:
    """An ISO timestamp as a Unix time, a naive one read in UTC."""
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.timestamp()


def message_text(message: dict[str, Any]) -> str:
    raw = message.get("content")
    return html.unescape(raw).strip() if isinstance(raw, str) else ""


def account_of(author: str) -> str:
    """The poster's account: an install's shape, no hyphen, shown later by name."""
    slug = re.sub(r"[^a-z0-9]+", "_", author.casefold()).strip("_") or "member"
    return f"gmb_{slug}"[:64]


def authors_of(channels: dict[str, list[dict[str, Any]]]) -> dict[str, str]:
    """Poster id -> account, first seen first. Two ids that slug together are refused."""
    out: dict[str, str] = {}
    seen: dict[str, str] = {}
    for messages in channels.values():
        for message in messages:
            author = str(message.get("author") or "").strip()
            if not author:
                continue
            account = account_of(author)
            if account in seen and seen[account] != author:
                raise SystemExit(f"two posters share an account: {seen[account]} and {author}")
            seen[account] = author
            out.setdefault(author, account)
    return out


def channel_slugs(names: list[str]) -> dict[str, str]:
    """Channel name -> a file-safe slug, stable and unique."""
    used: set[str] = set()
    out: dict[str, str] = {}
    for name in names:
        base = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") or "channel"
        slug, n = base, 2
        while slug in used:
            slug = f"{base}-{n}"
            n += 1
        used.add(slug)
        out[name] = slug
    return out


def _ordered(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Timestamp order when every message is dated; otherwise the file's order."""
    if messages and all(parse_when(m.get("timestamp")) is not None for m in messages):
        return sorted(messages, key=lambda m: (str(m.get("timestamp") or ""), str(m.get("msg_node") or "")))
    return list(messages)


def _times(messages: list[dict[str, Any]]) -> list[float]:
    """Each message's time: its timestamp, or a minute after the one before it."""
    out: list[float] = []
    previous: float | None = None
    for message in messages:
        when = parse_when(message.get("timestamp"))
        if when is None:
            when = (previous if previous is not None else 0.0) + 60
        out.append(when)
        previous = when
    return out


def channel_rows(name: str, messages: list[dict[str, Any]], slug: str,
                 authors: dict[str, str]) -> list[dict[str, Any]]:
    """One channel's messages as the episode rows the writer stores."""
    from kazma_core.memory.dual_write import episode_row

    ordered = _ordered(messages)
    times = _times(ordered)
    rows = []
    turn = 0
    for message, when in zip(ordered, times, strict=True):
        text = message_text(message)
        if not text:
            continue
        author = str(message.get("author") or "").strip()
        account = authors.get(author)
        if account is None:
            continue  # no poster: not a member's turn
        turn += 1
        row = episode_row(session_id=f"gmb-{slug}", turn_number=turn, user_text=text, assistant_text="",
                          tenant_id=TENANT, source="benchmark", created_at=when,
                          metadata={"said_by": account})
        rows.append({"row": row, "channel": name, "slug": slug, "author": author, "account": account,
                     "role": str(message.get("role") or ""), "phase": str(message.get("phase_name") or ""),
                     "topic": str(message.get("topic") or ""), "timestamp": str(message.get("timestamp") or ""),
                     "reply_to": str(message.get("reply_to") or ""), "msg_node": str(message.get("msg_node") or "")})
    return rows


def history_rows(channels: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Every channel's turns, in the file's channel order."""
    authors, slugs = authors_of(channels), channel_slugs(list(channels))
    return [entry for name, messages in channels.items()
            for entry in channel_rows(name, messages, slugs[name], authors)]


def room_of(channels: dict[str, list[dict[str, Any]]]) -> Any:
    """The domain's one shared space, as ``speakers.room`` would read it."""
    from types import MappingProxyType

    from kazma_core.memory.speakers import Member, Room

    people = {account: Member(account=account, name=author, called=())
              for author, account in authors_of(channels).items()}
    people[ASKER] = Member(account=ASKER, name=ASKER_NAME, called=())
    return Room(space=TENANT, shared=True, members=MappingProxyType(people))


def asked_at(rows: list[dict[str, Any]]) -> float:
    times = [entry["row"]["created_at"] for entry in rows]
    return (max(times) if times else 0.0) + 86400


# ── What the reader is shown ────────────────────────────────────────────────


def format_message(entry: dict[str, Any]) -> str:
    """One message as the benchmark shows a retrieved passage."""
    tags = [f"user={entry['author']}"]
    for key, label in _PASSAGE_TAGS:
        value = entry.get(key)
        if value not in (None, ""):
            tags.append(f"{label}={value}")
    return f"[{' / '.join(tags)}]\n{entry['row']['user_text']}"


def read_messages(entries: list[dict[str, Any]]) -> str:
    """``plain_top``'s messages, best first, in the benchmark's passage shape."""
    return "\n\n".join(f"[{i}] {format_message(entry)}" for i, entry in enumerate(entries, 1))


def reader_prompt(system: str, q: dict[str, Any], passages: str) -> str:
    """The benchmark's reader prompt as the one message ``Chat`` sends."""
    who = f"Asking user: {q['asking_user_id']}\n\n" if q.get("asking_user_id") else ""
    user = (f"{who}Question:\n{q['question']}\n\nRetrieved passages:\n{passages}\n\n"
            "Answer the question using the retrieved passages.")
    return system.rstrip() + "\n\n" + user


def search_query(q: dict[str, Any]) -> str:
    """What the benchmark's baselines search: the asking user's id, then the question."""
    who = q.get("asking_user_id") or ""
    return f"{who} {q['question']}".strip() if who else q["question"]


def judge_prompt(system: str, q: dict[str, Any], response: str) -> str:
    """The benchmark's judge prompt: its system text, then question, gold and answer."""
    user = f"Question:\n{q['question']}\n\nGold Answer:\n{q['answer']}\n\nAgent Answer:\n{response}\n"
    return system.rstrip() + "\n\n" + user


def extract_final(text: str) -> str:
    """The benchmark's ``extract_final``: the last ``Final:`` line, else the last line."""
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    for line in reversed(lines):
        low = line.lower()
        if low.startswith("final:") or low.startswith("final answer:"):
            return line.split(":", 1)[1].strip()
    return lines[-1] if lines else str(text or "").strip()


def parse_judgment(text: str) -> bool | None:
    """The benchmark's reading of a verdict. ``incorrect`` is tested first, so it
    is never read as ``correct``."""
    final = extract_final(text).strip().lower()
    if "incorrect" in final or "wrong" in final or "not correct" in final:
        return False
    if "correct" in final:
        return True
    return None


def says_correct(verdict: str | None) -> bool | None:
    """True, False, or None when the judge never answered. An unclear verdict
    is a miss (False), as the benchmark counts it, and it stays in the rate."""
    if verdict is None or not str(verdict).strip():
        return None
    judgment = parse_judgment(verdict)
    return False if judgment is None else judgment


# ── Writing each channel the product's way ──────────────────────────────────


def work_folder(data: Path, label: str) -> Path:
    return data / "cache" / "kazma" / f"{pilot.prompt_tag()}-{label}"


def _quick_pass(db: str, ops: str, row: dict[str, Any], said_by: str) -> None:
    from kazma_core.memory.belief_extractor import extract_and_apply_beliefs_sync
    from kazma_core.memory.config import read_memory_cfg

    primary, ops_conn = pilot._connect(db), pilot._connect(ops)
    try:
        extract_and_apply_beliefs_sync(primary, ops_conn, row["user_text"] or "", "", session_id=row["session_id"],
                                       turn=row["turn_number"], tenant_id=row["tenant_id"], cfg=read_memory_cfg(),
                                       now=row["created_at"], said_by=said_by)
    finally:
        primary.close()
        ops_conn.close()


def _seed(rows: list[dict[str, Any]], db: Path, ops: Path) -> None:
    from kazma_core.memory.schema_v2 import ensure_ops_schema, ensure_primary_schema

    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        ensure_primary_schema(conn)
        bench._seed_history(conn, rows)
    finally:
        conn.close()
    ops_conn = sqlite3.connect(str(ops))
    try:
        ensure_ops_schema(ops_conn)
    finally:
        ops_conn.close()


async def write_channel(name: str, messages: list[dict[str, Any]], slug: str,
                        authors: dict[str, str], folder: Path, spend: Any,
                        rounds_limit: int | None = None) -> dict[str, Any]:
    """One channel's store, written message by message as a member's turn in the domain's space."""
    import asyncio

    from kazma_core.memory import worker_bootstrap
    from kazma_core.memory.belief_extractor import is_filler_turn

    done = folder / "done" / f"{slug}.json"
    if done.is_file():
        return json.loads(done.read_text(encoding="utf-8"))
    db, ops = folder / "stores" / f"{slug}.db", folder / "stores" / f"{slug}.ops.db"
    for path in (db, ops):
        for suffix in ("", "-wal", "-shm"):
            Path(str(path) + suffix).unlink(missing_ok=True)  # a store a stop cut off: written again
    pilot._STORE.set((str(db), str(ops)))
    rows = channel_rows(name, messages, slug, authors)[: rounds_limit or None]
    await asyncio.to_thread(_seed, rows, db, ops)
    stats: dict[str, Any] = {"channel": name, "slug": slug, "messages": len(messages), "turns": len(rows),
                             "quick": 0, "deep": 0, "deep_failed": 0}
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
                raise pilot.SpendLimitError(f"{name}: ${spend.usd:.2f} of ${spend.stop:.2f} spent")
            await asyncio.sleep(20 * (attempt + 1))
        else:
            stats["deep_failed"] += 1
    stats.update(await asyncio.to_thread(pilot.store_counts, db))
    stats["by_member"] = await asyncio.to_thread(facts_by_member, db, tuple(authors.values()))
    stats["seconds"] = round(time.monotonic() - started)
    done.write_text(json.dumps(stats) + "\n", encoding="utf-8")
    print(f"  {slug}: turns {stats['turns']}, deep {stats['deep']}, deep_failed {stats['deep_failed']}, "
          f"facts {stats.get('facts', 0)}", flush=True)
    return stats


def facts_by_member(db: Path, accounts: tuple[str, ...]) -> dict[str, int]:
    """Current facts filed under each member's entry (counts only)."""
    from kazma_core.memory.speakers import entry_id

    conn = sqlite3.connect(str(db))
    try:
        return {account: int(conn.execute(
            "SELECT COUNT(*) FROM beliefs WHERE subject = ? AND valid_until IS NULL AND invalidated_at IS NULL",
            (entry_id(account),)).fetchone()[0]) for account in (*accounts, ASKER)}
    finally:
        conn.close()


def private_rooms(channels: dict[str, list[dict[str, Any]]]) -> Iterator[None]:
    """The domain's shared space, answered with no identity store."""
    import contextlib

    from kazma_core.memory.speakers import private_room

    stack = contextlib.ExitStack()
    stack.enter_context(private_room(room_of(channels)))
    return stack  # type: ignore[return-value]


def _cols(conn: sqlite3.Connection, table: str, schema: str) -> list[str]:
    rows = conn.execute(f"PRAGMA {schema}.table_info({table})").fetchall()  # noqa: S608 - names are validated
    return [str(row[1]) for row in rows]


def _merge_one(conn: sqlite3.Connection, src: Path) -> None:
    """Copy one channel's rows into the open domain store. FTS stays the trigger's job."""
    conn.execute("ATTACH ? AS srcdb", (str(src),))
    try:
        tables = [str(row[0]) for row in conn.execute(
            "SELECT name FROM srcdb.sqlite_master WHERE type='table'").fetchall()]
        for name in tables:
            if not _SAFE.fullmatch(name) or "fts" in name:
                continue
            here = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
            if here is None:
                if name in _MERGED:
                    raise SystemExit(f"{src}: {name} is not in the merged store")
                continue
            dest_cols, src_cols = _cols(conn, name, "main"), _cols(conn, name, "srcdb")
            if name in _MERGED and dest_cols != src_cols:
                raise SystemExit(f"{src}: {name} columns differ from the merged store")
            common = [col for col in src_cols if col in dest_cols]
            if not common:
                continue
            cols = ", ".join(common)
            conn.execute(f"INSERT OR IGNORE INTO {name} ({cols}) SELECT {cols} FROM srcdb.{name}")  # noqa: S608
        # DETACH refuses while the copy's transaction still holds the channel store.
        conn.commit()
    finally:
        if conn.in_transaction:
            conn.rollback()
        conn.execute("DETACH srcdb")


def _table_count(path: Path, table: str) -> int:
    uri = path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # noqa: S608 - a fixed name
    finally:
        conn.close()


def merge_stores(folder: Path, slugs: list[str]) -> Path:
    """The channel stores as the one store ``recall`` reads. Rebuilt every time,
    so a channel written again is the one the questions see."""
    from kazma_core.db.sqlite_snapshot import snapshot_copy
    from kazma_core.memory.fts_health import fts_drift_check

    if not slugs:
        raise SystemExit("no channel stores to merge")
    stores = folder / "stores"
    dest = stores / "domain.db"
    for suffix in ("", "-wal", "-shm"):
        Path(str(dest) + suffix).unlink(missing_ok=True)
    snapshot_copy(stores / f"{slugs[0]}.db", dest)
    if slugs[1:]:
        conn = sqlite3.connect(str(dest))
        try:
            conn.execute("PRAGMA foreign_keys=OFF")
            for slug in slugs[1:]:
                _merge_one(conn, stores / f"{slug}.db")
            conn.commit()
            fts_drift_check(conn)
            conn.commit()
        finally:
            conn.close()
    for table in _MERGED:
        want = sum(_table_count(stores / f"{slug}.db", table) for slug in slugs)
        got = _table_count(dest, table)
        if got != want:
            raise SystemExit(f"merged {table}: {got} rows, the channels hold {want}")
    return dest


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

    channels = load(args.data)
    names = list(channels)
    if args.limit:
        names = names[: args.limit]
        channels = {name: channels[name] for name in names}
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
    authors, slugs = authors_of(channels), channel_slugs(names)
    texts = [entry["row"]["embed_text"] for entry in history_rows(channels) if entry["row"]["embed_text"]]
    embedder.fill(texts)
    registry = type("Registry", (), {"get_client": lambda self, *_a, **_k: model})()
    pilot._route_memory_paths()
    print(f"{len(names)} channels, one space {TENANT}, prompt {pilot.prompt_tag()}, {args.model}; "
          f"{len(model.replies)} replies held, ${spend.usd:.2f} spent", flush=True)

    async def run() -> list[dict[str, Any]]:
        gate = asyncio.Semaphore(args.workers)

        async def one(name: str) -> dict[str, Any]:
            async with gate:
                return await write_channel(name, channels[name], slugs[name], authors, folder, spend,
                                           rounds_limit=args.rounds)

        return await asyncio.gather(*(one(name) for name in names))

    try:
        with private_rooms(channels), \
                mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
                mock.patch("kazma_core.model_registry.get_model_registry", lambda: registry), \
                mock.patch("kazma_core.memory.belief_extractor._turn_zone", lambda: UTC), \
                pilot.deep_pass_bound(args.bound, args.level):
            stats = asyncio.run(run())
    except pilot.SpendLimitError as exc:
        print(f"stopped at the spend limit: {exc}; usage this run {model.usage}", file=sys.stderr)
        return 3
    finally:
        embedder.save()
    if args.rounds is None and all((folder / "done" / f"{slug}.json").is_file() for slug in slugs.values()):
        merge_stores(folder, [slugs[name] for name in names])
    keys = ("messages", "turns", "quick", "deep", "deep_failed", "facts")
    total = {key: sum(int(row.get(key, 0)) for row in stats) for key in keys}
    (folder / "usage.json").write_text(json.dumps({"model": args.model, "this_run": model.usage, "total": total,
                                                   "rounds_limit": args.rounds,
                                                   **pilot.bound_said(args.bound, args.level),
                                                   "usd_all_runs": round(spend.usd, 4)}, indent=1) + "\n",
                                       encoding="utf-8")
    print("totals", total, "usage this run", model.usage, f"${spend.usd:.2f} all runs")
    return 0


# ── Answering ───────────────────────────────────────────────────────────────


def kazma_block(q: dict[str, Any], store: Path, now: float) -> tuple[str, dict[str, int]]:
    """The recall block a chat turn's model is shown for *q*, asked by the asker."""
    block, shown, _ids = kazma_recall(q, store, now)
    return block, shown


def kazma_recall(q: dict[str, Any], store: Path, now: float) -> tuple[str, dict[str, int], list[str]]:
    """:func:`kazma_block`, and the ids of the messages recall showed."""
    from unittest import mock

    from kazma_core.db.sqlite_snapshot import snapshot_into
    from kazma_core.memory.recall import format_recall_block, recall
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    fd, path = tempfile.mkstemp(prefix="kazma-groupmem-", suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        ensure_primary_schema(conn)
        snapshot_into(store, conn)
        with mock.patch("kazma_core.memory.recall._memory_zone", lambda: UTC):
            result = recall(q["question"], conn=conn, tenant_id=TENANT, limit=bench.LIMIT, local_only=True,
                            now=now, asker=ASKER)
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


def contexts(q: dict[str, Any], rows: list[dict[str, Any]], store: Path, embedder: Any,
             now: float) -> dict[str, Any]:
    """What the reader is shown for *q* in each condition but the equal-size
    ones (:func:`fill_equal_size`), and the messages each showed."""
    block, shown, ids = kazma_recall(q, store, now)
    by_id = {e["row"]["id"]: e for e in rows}
    out: dict[str, Any] = {"kazma": block, "shown": shown, "block_tokens": bench.shown_tokens(block),
                           "entries": {"kazma": [by_id[i] for i in ids if i in by_id]}, "ranked": {}}
    query = search_query(q)
    for how in ("bge", "bm25"):
        ranked = bench.plain_top(query, rows, how, embedder=embedder, k=bench.RANK_DEPTH)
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
    """A result row's free proxies: no evidence ids in this data, so only
    whether the answer's text is in what each condition shows, and in the
    messages Kazma's recall showed, read whole."""
    words = bench.phrase_words(q.get("answer"), max_words=PHRASE_WORDS)
    shown_text = " ".join(e["row"]["user_text"] for e in ctx["entries"]["kazma"])
    return {"proxies": {c: [None, None, bench.holds_answer(ctx[c], words) if words else None]
                        for c in RETRIEVED if c in ctx["entries"]},
            "kazma_answer_in_shown": bench.holds_answer(shown_text, words) if words else None}


def judge_answer(entry: dict[str, Any], q: dict[str, Any], system: str, *, judges: list[Any]) -> None:
    """Judge the answer *entry* holds, asking only the verdicts it lacks.
    An empty answer is still judged: the benchmark sends it to the judge."""
    if "hypothesis" not in entry:
        return
    held = entry.setdefault("judged", {})
    for chat in judges:
        if chat is None or chat.model in held:
            continue
        verdict, usage = chat.ask(judge_prompt(system, q, entry["hypothesis"]),
                                  max_tokens=JUDGE_TOKENS + bench.THINKING_ROOM)
        if bench.usable_verdict(verdict, usage):
            held[chat.model] = {"verdict": verdict, "usage": usage}


def verdict(entry: dict[str, Any], model: str | None) -> bool | None:
    if not model:
        return None
    found = bench.judged_by(entry.get("judged"), model)
    return None if found is None else says_correct(found.get("verdict"))


def summarise(results: list[dict[str, Any]], conditions: tuple[str, ...], judge2: str | None) -> dict[str, Any]:
    def rate(rows: list[dict[str, Any]], key: str) -> float | None:
        held = [row[key] for row in rows if row.get(key) is not None]
        return round(sum(1 for value in held if value) / len(held), 4) if held else None

    def part(rows: list[dict[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {"n": len(rows)}
        for condition in conditions:
            # The questions each rate is out of. One the reader or the judge never
            # answered is counted apart, never dropped unsaid.
            out[f"{condition}_n"] = sum(1 for row in rows if row.get(condition) is not None)
            out[condition] = rate(rows, condition)
            if judge2:
                out[f"{condition}_judge2"] = rate(rows, f"{condition}_judge2")
                # The second judge's rate is out of its own verdicts.
                out[f"{condition}_judge2_n"] = sum(1 for row in rows if row.get(f"{condition}_judge2") is not None)
        return out

    kinds = [kind for kind in QUESTION_TYPES if any(row["category"] == kind for row in results)]
    kinds += sorted({row["category"] for row in results} - set(kinds))
    agree = [row[condition] == row[f"{condition}_judge2"] for row in results for condition in conditions
             if judge2 and row.get(condition) is not None and row.get(f"{condition}_judge2") is not None]
    sizes = sorted(int(row.get("block_tokens") or 0) for row in results)
    unanswered = {condition: sum(1 for row in results if row.get(condition) is None) for condition in conditions}
    return {"overall": part(results), "unanswered": unanswered,
            "categories": {kind: part([row for row in results if row["category"] == kind]) for kind in kinds},
            "judges_agree": round(sum(agree) / len(agree), 4) if agree else None, "judges_agree_n": len(agree),
            "kazma_block_tokens": {"p50": sizes[len(sizes) // 2] if sizes else 0,
                                   "p95": sizes[min(len(sizes) - 1, round(0.95 * (len(sizes) - 1)))] if sizes else 0}}


def usage_of(cache: dict[str, Any], ids: list[str], conditions: tuple[str, ...]) -> dict[str, Any]:
    out = {"reader_calls": 0, "reader_prompt": 0, "reader_completion": 0, "reader_cached": 0,
           "judge_calls": 0, "judge_prompt": 0, "judge_completion": 0}
    for qid in ids:
        for condition in conditions:
            entry = (cache.get(qid) or {}).get(condition) or {}
            used = entry.get("reader_usage") or {}
            if used:
                out["reader_calls"] += 1
                out["reader_prompt"] += int(used.get("prompt_tokens", 0))
                out["reader_completion"] += bench.billed_output(used)
                out["reader_cached"] += int(used.get("prompt_cache_hit_tokens", 0))
            for verdict_row in (entry.get("judged") or {}).values():
                out["judge_calls"] += 1
                out["judge_prompt"] += int((verdict_row.get("usage") or {}).get("prompt_tokens", 0))
                out["judge_completion"] += bench.billed_output(verdict_row.get("usage") or {})
    return out


def write_domain(folder: Path, slugs: list[str], now: float, model: str) -> Any:
    """The domain's store, merged from the channel stores and copied to
    ``written/``, with the rest of what the product writes as of *now*; its
    counts, or why it was not written. Runs in the domain's shared space."""
    import asyncio

    import longmemeval_written as written
    from kazma_core.db.sqlite_snapshot import snapshot_copy
    from kazma_core.memory.schema_v2 import ensure_ops_schema

    done = folder / "written" / "done" / "domain.json"
    if done.is_file():
        return json.loads(done.read_text(encoding="utf-8"))
    merged = merge_stores(folder, slugs)
    db, ops = folder / "written" / "stores" / "domain.db", folder / "written" / "stores" / "domain.ops.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    for path in (db, ops):
        for extra in ("", "-wal", "-shm"):
            Path(str(path) + extra).unlink(missing_ok=True)
    snapshot_copy(merged, db, read_only=True)
    conn = sqlite3.connect(str(ops))
    try:
        ensure_ops_schema(conn)
    finally:
        conn.close()
    async def rest_of_it() -> Any:
        # The store this task writes, set in its own context (never the caller's).
        pilot._STORE.set((str(db), str(ops)))
        return await written.write_rest(db, now, model, TENANT)

    rest = asyncio.run(rest_of_it())
    if isinstance(rest, str):
        return rest
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text(json.dumps(rest, ensure_ascii=False) + "\n", encoding="utf-8")
    print("  domain:", {k: v for k, v in rest.items() if k not in ("summaries", "merge")}, flush=True)
    return rest


def _cmd_written(args: argparse.Namespace) -> int:
    """The weekly summaries and roll-ups and the nightly merge, on the merged
    domain store, on the writer named (D2: as the product writes)."""
    endpoint = bench.open_endpoint(provider=getattr(args, "provider", ""), base_url=args.base_url,
                                   key_env=args.key_env, model=args.model)
    if endpoint is None:
        return 2
    bench._private_data_folder()
    bench._limit_cpu_threads()
    from unittest import mock

    import longmemeval_written as written
    from kazma_core.llm_provider import LLMConfig, LLMProvider
    from kazma_core.memory.embedder import get_embedder, get_embedding_model_name

    channels = load(args.data)
    names = list(channels)
    slugs = channel_slugs(names)
    folder = work_folder(args.data, args.label)
    lacking = [name for name in names if not (folder / "done" / f"{slugs[name]}.json").is_file()]
    if lacking:
        print(f"channels not written yet: {len(lacking)} (run extract first)", file=sys.stderr)
        return 2
    for sub_ in ("stores", "done"):
        (folder / "written" / sub_).mkdir(parents=True, exist_ok=True)
    spend = pilot.Spend(tuple(args.prices) if args.prices else None, args.stop_usd)
    model = pilot.CachedModel(LLMProvider(LLMConfig(
        base_url=endpoint.base_url, api_key=endpoint.key, model=endpoint.model, auth_header=endpoint.auth_header)),
        folder / "written" / f"replies-{bench.file_part(args.model)}.jsonl", spend)
    embedder = pilot.PilotEmbedder(get_embedder(), args.data / "cache" / "kazma_vectors.npz",
                                   get_embedding_model_name(), folder / "written" / "vectors-extra.npz")
    pilot._route_memory_paths()
    written.route_queue()
    written.in_utc()
    rows = history_rows(channels)
    try:
        with private_rooms(channels), mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
                written.as_the_active_model(model):
            outcome = write_domain(folder, [slugs[name] for name in names], asked_at(rows), endpoint.model)
    except pilot.SpendLimitError as exc:
        print(f"stopped at the spend limit: {exc}; usage this run {model.usage}", file=sys.stderr)
        return 3
    finally:
        embedder.save()
    if isinstance(outcome, str):
        print(f"not written: {outcome}", file=sys.stderr)
        return 1
    (folder / "written" / "usage.json").write_text(json.dumps({
        "model": args.model, "this_run": model.usage, "usd_all_runs": round(spend.usd, 4)}, indent=1) + "\n",
        encoding="utf-8")
    print("usage this run", model.usage, f"${spend.usd:.2f} all runs")
    return 0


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

    from kazma_core.memory.embedder import get_embedder, get_embedding_model_name

    channels = load(args.data)
    asked = questions(args.data)
    if args.limit:
        asked = asked[: args.limit]
    names = list(channels)
    slugs = channel_slugs(names)
    folder = work_folder(args.data, args.label)
    lacking = [name for name in names if not (folder / "done" / f"{slugs[name]}.json").is_file()]
    if lacking:
        print(f"channels not written yet: {len(lacking)} (run extract first)", file=sys.stderr)
        return 2
    conditions = tuple(args.conditions)
    system, judge_text = agent_system(args.data), judge_system(args.data)
    cache_path = args.data / "cache" / f"answers-{bench.file_part(args.model)}-{args.reasoning}-{args.label}{args.run}.json"
    cache: dict[str, Any] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
    embedder = bench.CachedEmbedder(get_embedder(), args.data / "cache" / "kazma_vectors.npz",
                                    get_embedding_model_name())
    authors = authors_of(channels)
    rows = [entry for name in names for entry in channel_rows(name, channels[name], slugs[name], authors)]
    embedder.fill([entry["row"]["embed_text"] for entry in rows if entry["row"]["embed_text"]]
                  + [search_query(q) for q in asked])
    if args.written:
        store = folder / "written" / "stores" / "domain.db"
        if not (folder / "written" / "done" / "domain.json").is_file():
            print("the domain store is not written yet (run written first)", file=sys.stderr)
            return 2
    else:
        store = merge_stores(folder, [slugs[name] for name in names])
    now = asked_at(rows)
    shown: dict[str, dict[str, Any]] = {}
    with private_rooms(channels), mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
            mock.patch("kazma_core.memory.recall._recall_deadline_s", lambda: 600.0):
        for n, q in enumerate(asked, 1):
            shown[q["id"]] = contexts(q, rows, store, embedder, now)
            if n % 20 == 0:
                print(f"  {n} of {len(asked)} contexts built", flush=True)
    budgets = bench.size_budgets([{"block_tokens": ctx["block_tokens"]} for ctx in shown.values()])
    fill_equal_size(shown, budgets)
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
        prompt = reader_prompt(system, q, shown[qid][condition])
        entry = cache.setdefault(qid, {}).setdefault(condition, {})
        bench._fresh_entry(entry, prompt)
        if "hypothesis" not in entry:
            text, used = reader.ask(prompt, max_tokens=bench.READER_TOKENS[args.reasoning])
            if "error" in used:
                entry["reader_error"] = used["error"]
                return
            entry.update({"hypothesis": extract_final(text), "reader_usage": used})
            entry.pop("reader_error", None)
        judge_answer(entry, q, judge_text, judges=judges)

    jobs = [(q["id"], condition) for q in asked for condition in conditions]
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for n, _done in enumerate(pool.map(lambda job: ask_one(*job), jobs), 1):
            if n % 50 == 0:
                cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
                print(f"  {n} of {len(jobs)} answered and judged", flush=True)
    cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    results = []
    for q in asked:
        row: dict[str, Any] = {"id": q["id"], "category": q["category"], "kazma_shown": shown[q["id"]]["shown"],
                               "block_tokens": shown[q["id"]]["block_tokens"], **row_proxies(q, shown[q["id"]])}
        for condition in conditions:
            entry = cache[q["id"]][condition]
            row[f"{condition}_prompt_tokens"] = int((entry.get("reader_usage") or {}).get("prompt_tokens", 0))
            if (entry.get("reader_usage") or {}).get("cut_at_limit"):
                row[f"{condition}_cut"] = True
            row[condition] = verdict(entry, args.judge)
            if args.judge2:
                row[f"{condition}_judge2"] = verdict(entry, args.judge2)
        results.append(row)
    writes = [json.loads((folder / "done" / f"{slugs[name]}.json").read_text(encoding="utf-8")) for name in names]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    summary = summarise(results, conditions, args.judge2)
    summary["prompt_tokens_mean"] = {condition: round(sum(row[f"{condition}_prompt_tokens"] for row in results)
                                                         / max(1, len(results))) for condition in conditions}
    summary["proxies"] = bench.proxy_rates(results, list(RETRIEVED))
    summary["size_budgets"] = budgets
    golds = {q["answer"] for q in asked if q["category"] == "abstention"}
    members: dict[str, int] = {}
    for write in writes:
        for account, count in (write.get("by_member") or {}).items():
            members[account] = members.get(account, 0) + int(count)
    out.write_text(bench.dump_result({
        "source": SOURCE, "attribution": ATTRIBUTION, "questions": len(asked), "reader": args.model,
        "reader_reasoning": args.reasoning, "judge": args.judge, "judge2": args.judge2,
        "conditions": list(conditions), "provider": endpoint.label,
        "made_on": datetime.now(UTC).date().isoformat(), "limit": bench.LIMIT,
        "written_with": WRITTEN_ALL if args.written else NOT_WRITTEN,
        **({"summaries_written": {k: v for k, v in json.loads((folder / "written" / "done" / "domain.json")
                                                             .read_text(encoding="utf-8")).items()
                                  if k in ("weekly", "month", "project", "merged")}} if args.written else {}),
        "speakers": "one shared space for the Healthcare domain: every poster and an asker "
                    "(scripts/groupmembench_bench.py). Questions name no channel.",
        "left_out": "nothing; abstention is judged against its gold like every other type",
        "abstention_golds": len(golds),
        "written": {"channels": len(writes), "messages": sum(w["messages"] for w in writes),
                    "turns": sum(w["turns"] for w in writes), "deep": sum(w["deep"] for w in writes),
                    "deep_failed": sum(w["deep_failed"] for w in writes),
                    "facts": sum(w.get("facts", 0) for w in writes), "by_member": members},
        "what": "One reader answers each GroupMemBench question from Kazma's recall block (the domain written "
                "as one shared space, each channel its own store and then read together), from the ten "
                "nearest messages by bge-m3 and BM25, and from each method's nearest messages that fit "
                "Kazma's median and 95th-percentile block (size_budgets). The benchmark's judge scores each "
                "answer, abstention included. The free proxies (no model) are on every row. Ids, categories "
                "and scores only.",
        "usage": usage_of(cache, [q["id"] for q in asked], conditions), "spend": bench.say_spend(), **summary,
        "results": [compact(row, conditions) for row in results],
    }), encoding="utf-8", newline="\n")
    print(json.dumps(summary["overall"], indent=1))
    print("unanswered", summary["unanswered"])
    return 0


def compact(row: dict[str, Any], conditions: tuple[str, ...]) -> dict[str, Any]:
    """A result row as the file keeps it: ``[verdict, verdict by judge2]`` a
    condition, and no question, answer or passage text."""
    out = {key: row[key] for key in ("id", "category", "kazma_shown", "block_tokens")}
    for key in ("proxies", "kazma_answer_in_shown"):
        if key in row:
            out[key] = row[key]
    for condition in conditions:
        out[condition] = [row.get(condition), row.get(f"{condition}_judge2")]
        if row.get(f"{condition}_cut"):
            out[f"{condition}_cut"] = True
    return out


def _cmd_check(args: argparse.Namespace) -> int:
    channels = load(args.data)
    asked = questions(args.data)
    golds = {q["answer"] for q in asked if q["category"] == "abstention"}
    judge_system(args.data)
    agent_system(args.data)
    print(json.dumps({"domain": DOMAIN, "space": TENANT, "channels": len(channels),
                      "messages": sum(len(messages) for messages in channels.values()),
                      "turns": len(history_rows(channels)), "authors": len(authors_of(channels)),
                      "questions": len(asked),
                      "by_type": {kind: sum(q["category"] == kind for q in asked) for kind in QUESTION_TYPES},
                      "abstention_golds": len(golds),
                      "mapping": "one shared space for the domain; questions name no channel"}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("check", "extract", "written", "answer"):
        command = sub.add_parser(name)
        command.add_argument("--data", required=True, type=Path, help="the folder GroupMemBench was put in")
        if name == "check":
            continue
        command.add_argument("--base-url", default="")
        command.add_argument("--key-env", default="DASHSCOPE_API_KEY")
        bench.add_bench_provider(command)
        command.add_argument("--label", default="qwen", help="the written run's name")
        command.add_argument("--limit", type=int, default=None)
        command.add_argument("--workers", type=int, default=4)
        if name == "written":
            command.add_argument("--model", default="gemini-3.1-flash-lite")
            command.add_argument("--prices", type=float, nargs=3, metavar=("HIT", "MISS", "OUT"))
            command.add_argument("--stop-usd", type=float)
            continue
        if name == "extract":
            command.add_argument("--model", default="qwen3.8-flash")
            command.add_argument("--prices", type=float, nargs=3, metavar=("HIT", "MISS", "OUT"))
            command.add_argument("--stop-usd", type=float)
            command.add_argument("--rounds", type=int, default=None,
                                 help="each channel's first N messages only (a priced slice; no merged store)")
            pilot.add_bound_options(command)
        else:
            command.add_argument("--model", default="qwen3.7-plus")
            command.add_argument("--reasoning", choices=bench.READER_REASONING, default="default")
            command.add_argument("--judge", default="qwen3.8-flash")
            command.add_argument("--judge2", default="qwen3.7-plus")
            command.add_argument("--conditions", nargs="+", choices=CONDITIONS, default=list(CONDITIONS))
            command.add_argument("--written", action="store_true",
                                 help="read the domain store `written` made (summaries, roll-ups, nightly merge)")
            command.add_argument("--run", default="", help="a run of its own (its cache is kept apart)")
            bench.add_spend_cap(command)
            command.add_argument("--out", default=str(ANSWERS))
    args = parser.parse_args(argv)
    if args.cmd in ("extract", "written") and args.stop_usd is not None and not args.prices:
        parser.error("--stop-usd needs --prices")
    return {"check": _cmd_check, "extract": _cmd_extract, "written": _cmd_written,
            "answer": _cmd_answer}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
