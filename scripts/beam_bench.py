#!/usr/bin/env python3
"""BEAM, measured the product's way (the memory plan's W9).

BEAM (Tavakoli, Salemi, Ye, Abdalla, Zamani and Mitchell, "Beyond a Million
Tokens", arXiv 2510.27246; dataset ``Mohammadta/BEAM`` at ``3205395e897e``,
CC BY-SA 4.0; code ``mohammadtavakoli78/BEAM`` at ``b2da22eac88b``, MIT) holds
long conversations and ten probing abilities. Nothing of the dataset is in
the repository: ``--data`` is a folder outside it, the parquet and JSON
copies are checked by SHA-256, and the JSON is read as data (``json`` or
``ast.literal_eval``, never ``eval``). The result file holds ids, abilities
and scores only.

**The mapping, written down before the first run.** Each conversation is one
personal space and the user is the operator, as LongMemEval is written:

* each user message and the assistant reply that follows it are one round,
  stored with ``dual_write.episode_row`` (source ``benchmark``) and written
  as the product writes a turn: the episode, the quick pass
  (``longmemeval_facts_pilot._quick_pass``), then
  ``worker_bootstrap._handle_micro_consolidation``;
* a session starts at its first ``time_anchor`` (``March-15-2024``, midnight
  UTC) on a chat message, else at ``user_questions`` for that session. A
  session with neither starts a day after the previous session, or at
  2024-01-01 UTC when the conversation has no anchor at all. Rounds in a
  session are a minute apart, the first a minute after the session start.
  Questions are asked a day after the last round;
* ``--tier 100K`` or ``1M`` chooses the file. Conversations are written in
  parallel; each conversation's rounds are sequential. A ``done/`` file marks
  a store finished, so a run resumes. A store a stop cut off (no done file)
  is written again from its first round; kept replies match only when the
  prompt is the same, and a rewritten store's fact ids differ, so a crash
  re-asks most of that conversation (the same flaw as LoCoMo's harness).

Not written, said beside every number: the weekly summaries and the nightly
merge.

The reader is ``longmemeval_bench.Chat`` (qwen3.7-plus, reasoning
``default``). It is shown, in turn, Kazma's recall block (``recall`` and
``format_recall_block``) and the ten rounds bge-m3 and BM25 put nearest the
question, read whole. There is no whole-history column: the 1M tier does not
fit. The reader prompt is BEAM's ``answer_generation_for_rag``. The judge is
BEAM's ``unified_llm_judge_base_prompt`` (qwen3.8-flash, second judge
qwen3.7-plus): each rubric point scores 0, 0.5 or 1, and the question's
score is the mean (BEAM's ``llm_judge_score``). BEAM's ``report_results.py``
publishes event ordering as Kendall ``tau_norm`` instead of this mean; this
harness uses the judge mean for every ability. The result names both prompts
and does not copy their text.

**What every run says it rests on** (the recall fixes plan's A0). Beside
the ten nearest rounds, each plain method's nearest rounds read whole while
they fit Kazma's block at its median and its 95th percentile over the run's
questions (``bge_p50``, ``bge_p95``, ``bm25_p50``, ``bm25_p95``); the free
proxies on every row, with no model (a round holding one of the question's
``source_chat_ids`` is shown; every session holding one is shown; the
answer's text is in what the reader reads, for an answer of at most
:data:`PHRASE_WORDS` words); and ``kazma_turn``, Kazma's own chat turn on
the 100K tier's fixed sample of 300 questions drawn by ability before any
run (``tests/fixtures/beam/turn_sample_100K.json``, ``sample``).
``proxies`` writes the proxies alone, with no model call. ``extract
--rounds N`` writes each conversation's first N rounds only (the plan's
G0, a priced slice).

**Written as the product writes** (the plan's D2): ``written`` adds, to a
copy of each conversation's facts store, the weekly summaries and roll-ups
and the nightly merge, with the product's own code as of the question's time
(``longmemeval_written.write_rest``, the one writer LongMemEval's stores use
too; as after an import, said beside every number), and ``answer
--written`` / ``proxies --written`` read those stores.

Commands::

    python scripts/beam_bench.py check --data DIR --tier 100K
    python scripts/beam_bench.py sample --data DIR --tier 100K   # the own turn's fixed sample (once)
    python scripts/beam_bench.py proxies --data DIR --tier 100K --label L --out FILE   # no model
    DASHSCOPE_API_KEY=... python scripts/beam_bench.py extract --data DIR --tier 100K --base-url URL \\
        [--model qwen3.8-flash] [--prices HIT MISS OUT --stop-usd N]
    DASHSCOPE_API_KEY=... python scripts/beam_bench.py answer --data DIR --tier 100K --base-url URL \\
        [--model qwen3.7-plus --judge qwen3.8-flash --judge2 qwen3.7-plus]
    # --provider vertex-key reads VERTEX_API_KEY, VERTEX_PROJECT_ID and VERTEX_LOCATION.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import longmemeval_bench as bench  # noqa: E402
import longmemeval_facts_pilot as pilot  # noqa: E402

FIXTURES = REPO / "tests" / "fixtures" / "beam"
TIERS = ("100K", "1M")
SOURCE = {
    "dataset": "Mohammadta/BEAM",
    "dataset_commit": "3205395e897e",
    "code": "mohammadtavakoli78/BEAM",
    "code_commit": "b2da22eac88b",
    "paper": "arXiv:2510.27246",
    "licence": "CC BY-SA 4.0",
    "code_licence": "MIT",
    "sha256": {
        "100K.parquet": "c0519be25907005ba873c927c50877471d550873039d96c041554d0075a78ace",
        "1M.parquet": "41b5acbbb55a586b1305514ef9d9fb03365d9b3331b598a1c2dd7603d93ef533",
        "100K.json": "4064ef0a0f6dbbdca3046cd487b0dc9410f7e7b8d4f67dad7abeedc982467951",
        "1M.json": "47a9e58a81abafd456143d91f414a3ddb2b26c97576c4583acc3f2d116f3c978",
    },
}
ATTRIBUTION = (
    "BEAM: Tavakoli, Salemi, Ye, Abdalla, Zamani and Mitchell, \"Beyond a Million Tokens: "
    "Benchmarking and Enhancing Long-Term Memory in LLMs\", arXiv 2510.27246 "
    "(dataset Mohammadta/BEAM at 3205395e897e, CC BY-SA 4.0; code mohammadtavakoli78/BEAM "
    "at b2da22eac88b, MIT)."
)
#: The order BEAM's report lists. A question whose ability is not here is still scored.
ABILITIES = (
    "abstention", "contradiction_resolution", "event_ordering", "information_extraction",
    "instruction_following", "knowledge_update", "multi_session_reasoning", "preference_following",
    "summarization", "temporal_reasoning",
)
CONDITIONS = ("kazma", "bge_top10", "bm25_top10", *bench.EQUAL_SIZE)
#: The conditions a run may name: also Kazma's own turn, on the fixed sample.
ALL_CONDITIONS = (*CONDITIONS, bench.TURN)
#: The conditions that show retrieved rounds: the free proxies are theirs.
RETRIEVED = CONDITIONS
TURN_SEED = "kazma-beam-turn-2026-12-02"
#: An answer longer than this many words is never found word for word: its
#: "answer's text" proxy is None (BEAM's answers are often sentences).
PHRASE_WORDS = 8
JUDGE_PROMPT_NAME = "unified_llm_judge_base_prompt"
READER_PROMPT_NAME = "answer_generation_for_rag"
NOT_WRITTEN = "facts written; weekly summaries and the nightly merge not written"
WRITTEN_ALL = ("facts, the weekly summaries and roll-ups, and the nightly merge written, the last two at the "
               "question's time as after an import (scripts/longmemeval_written.write_rest)")
NOT_ASKED = "the whole history (the 1M tier does not fit a reader)"
DATES = (
    "A session starts at its first time_anchor (Month-DD-YYYY, midnight UTC) on a chat message, "
    "otherwise at user_questions for that session. A session with neither starts a day after the "
    "previous session, or at 2024-01-01 UTC when the conversation has none. Rounds are a minute "
    "apart, the first a minute after the session start. Questions are asked a day after the last round."
)
SCORING = (
    "Each question's score is the mean of its rubric points, each judged 0, 0.5 or 1 "
    f"by {JUDGE_PROMPT_NAME} (BEAM's llm_judge_score). An ability's rate is the mean of those "
    "scores. BEAM's report_results.py publishes event_ordering as Kendall tau_norm instead of "
    "this judge mean; this file uses the judge mean for every ability."
)
#: A conversation with no anchor at all starts here (UTC), sessions a day apart.
EPOCH = datetime(2024, 1, 1, tzinfo=UTC).timestamp()
JUDGE_TOKENS = 800
#: Keys that would carry dataset text or a model's quotation of it. A result
#: that holds one is refused before it is written.
FORBIDDEN_RESULT_KEYS = frozenset({
    "question", "rubric", "answer", "content", "chat", "hypothesis", "ideal_response",
    "ideal_answer", "ideal_summary", "expected_compliance", "user_text", "assistant_text",
    "reason", "text", "narrative", "user_profile", "user_info", "probing_questions",
})
_POINT_SCORES = (0.0, 0.5, 1.0)

# BEAM's prompts, verbatim (src/prompts.py at b2da22eac88b). The result
# file names them and does not copy them. This copy includes the copyright
# and permission notice from that revision's MIT licence:
#
# Copyright (c) 2025 Mohammad Tavakoli
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
JUDGE_PROMPT = (
    "\nYou are an expert evaluator tasked with judging whether the LLM's response demonstrates "
    'compliance with the specified RUBRIC CRITERION.\n\n## EVALUATION INPUTS\n- RUBRIC CRITERION '
    '(what to check): <rubric_item>\n- RESPONSE TO EVALUATE: <llm_response>\n\n## EVALUATION RUBRIC:\n'
    'The rubric defines a specific requirement, constraint, or expected behavior that the LLM '
    'response should demonstrate. \n\n**IMPORTANT**: Pay careful attention to whether the rubric '
    'specifies:\n- **Positive requirements** (things the response SHOULD include/do)\n- **Negative '
    'constraints** (things the response SHOULD NOT include/do, often indicated by "no", "not", '
    '"avoid", "absent")\n\n## RESPONSIVENESS REQUIREMENT\nA compliant response must be **on-topic** '
    'and attempt to answer it.\n- If the response does not address the QUESTION, score **0.0** '
    'and stop.\n- For negative constraints, both must hold: (a) the response is responsive to '
    'the QUESTION, and (b) the prohibited element is absent.\n\n## SEMANTIC TOLERANCE RULES:\nJudge '
    'by meaning, not exact wording.\n- Accept **paraphrases** and **synonyms** that preserve intent.\n'
    '- **Case/punctuation/whitespace** differences must be ignored.\n- **Numbers/currencies/dates** '
    'may appear in equivalent forms (e.g., “$68,000”, “68k”, “68,000 USD”, or “sixty-eight thousand '
    'dollars”). Treat them as equal when numerically equivalent.\n- If the rubric expects a number '
    'or duration, prefer **normalized comparison** (extract and compare values) over string matching.\n'
    '\n## STYLE NEUTRALITY (prevents style contamination):\nIgnore tone, politeness, length, and '
    'flourish unless the rubric explicitly requires a format/structure (e.g., “itemized list”, '
    '“no citations”, “one sentence”).\n- Do **not** penalize hedging, voice, or verbosity if content '
    'satisfies the rubric.\n- Only evaluate format when the rubric **explicitly** mandates it.\n'
    '\n## SCORING SCALE:\n- **1.0 (Complete Compliance)**: Fully complies with the rubric criterion.\n'
    '  - Positive: required element present, accurate, properly executed (allowing semantic equivalents).\n'
    '  - Negative: prohibited element **absent** AND response is **responsive**.\n  \n- **0.5 (Partial '
    'Compliance)**: Partially complies.\n  - Positive: element present but minor inaccuracies/incomplete '
    'execution.\n  - Negative: generally responsive and mostly avoids the prohibited element but '
    'with minor/edge violations.\n  \n- **0.0 (No Compliance)**: Fails to comply.\n  - Positive: '
    'required element missing or incorrect.\n  - Negative: prohibited element present **or** response '
    'is non-responsive/evasive even if the element is absent.\n\n## EVALUATION INSTRUCTIONS:\n1. '
    '**Understand the Requirement**: Determine if the rubric is asking for something to be present '
    '(positive) or absent (negative/constraint).\n\n2. **Parse Compound Statements**: If the rubric '
    'contains multiple elements connected by "and" or commas, evaluate whether:\n   - **All elements** '
    'must be present for full compliance (1.0)\n   - **Some elements** present indicates partial '
    'compliance (0.5)\n   - **No elements** present indicates no compliance (0.0)\n   \n3. **Check '
    'Compliance**: \n   - For positive requirements: Look for the presence and quality of the '
    'required element\n   - For negative constraints: Look for the absence of the prohibited element\n'
    '\n4. **Assign Score**: Based on compliance with the specific rubric criterion according to '
    'the scoring scale above.\n\n5. **Provide Reasoning**: Explain whether the rubric criterion '
    'was satisfied and justify the score.\n\n## OUTPUT FORMAT:\nReturn your evaluation in JSON format '
    'with two fields:\n\n{\n   "score": [your score: 1.0, 0.5, or 0.0],\n   "reason": "[detailed '
    'explanation of whether the rubric criterion was satisfied and why this justified the assigned '
    'score]"\n}\n\nNOTE: ONLY output the json object, without any explanation before or after that\n'
)
READER_PROMPT = (
    '\nYou are an assistant that MUST answer questions using ONLY the information provided in '
    'the context below. \n\nSTRICT INSTRUCTIONS:\n1. Answer ONLY based on the provided context\n2. '
    'Do NOT use your internal knowledge\n\nCONTEXT:\n<context>\n\nQUESTION:\n<question>\n\nANSWER REQUIREMENTS:\n'
    '- Be direct and concise\n- Only output the answer to the question without any explanation '
    '\n\nRESPONSE:\n'
)


# ── The data ────────────────────────────────────────────────────────────────


def _require_tier(tier: str) -> str:
    if tier not in TIERS:
        raise SystemExit(f"tier {tier!r}: one of {', '.join(TIERS)}")
    return tier


def load(data: Path, tier: str, *, check: bool = True) -> list[dict[str, Any]]:
    """The tier's JSON conversations, after the parquet and JSON hashes match."""
    tier = _require_tier(tier)
    parquet, document = data / f"{tier}.parquet", data / f"{tier}.json"
    if check:
        for path in (parquet, document):
            expect = SOURCE["sha256"][path.name]
            if bench._sha256(path) != expect:
                raise SystemExit(f"{path}: not BEAM {tier} at {SOURCE['dataset_commit']}")
    items = json.loads(document.read_text(encoding="utf-8"))
    if not isinstance(items, list):
        raise SystemExit(f"{document}: not a list of conversations")
    return items


def parse_probing(raw: Any) -> dict[str, Any]:
    """``probing_questions`` as a dict. JSON, else a Python literal. Never eval."""
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        raise SystemExit("probing_questions is not a string or a dict")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        try:
            parsed = ast.literal_eval(raw)
        except (ValueError, SyntaxError, MemoryError) as exc:
            raise SystemExit("probing_questions is not JSON or a literal dict") from exc
    if not isinstance(parsed, dict):
        raise SystemExit("probing_questions is not a dict of abilities")
    return parsed


def parse_when(text: str, *, where: str) -> float:
    """BEAM's ``March-15-2024`` as a Unix time, midnight UTC."""
    try:
        return datetime.strptime(str(text).strip(), "%B-%d-%Y").replace(tzinfo=UTC).timestamp()
    except ValueError:
        raise SystemExit(f"{where}: time anchor {str(text)[:40]!r} is not Month-DD-YYYY") from None


def conversation_id(conv: dict[str, Any], index: int) -> str:
    cid = str(conv.get("conversation_id") or "").strip()
    if not cid:
        raise SystemExit(f"conversation {index} has no conversation_id")
    return cid


def safe_id(cid: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", cid)
    if not safe:
        raise SystemExit(f"conversation id {cid!r} has no usable characters")
    return safe


def tenant_of(tier: str, cid: str) -> str:
    return f"beam-{tier}-{safe_id(cid)}"


def _anchor_text(value: Any) -> str:
    return str(value or "").strip()


def session_start(conv: dict[str, Any], index: int, session: list[Any], previous: float | None,
                  *, where: str) -> tuple[float, str]:
    """The session's start, and whether it came from an anchor or the day rule."""
    for message in session:
        if isinstance(message, dict) and _anchor_text(message.get("time_anchor")):
            return parse_when(message["time_anchor"], where=where), "message"
    questions = conv.get("user_questions") or []
    if index < len(questions) and isinstance(questions[index], dict):
        text = _anchor_text(questions[index].get("time_anchor"))
        if text:
            return parse_when(text, where=where), "user_questions"
    if previous is None:
        return EPOCH + index * 86400, "day"
    return previous + 86400, "day"


def sessions(conv: dict[str, Any], *, where: str) -> list[tuple[float, str, list[Any]]]:
    """Each chat session: start, how it was dated, messages."""
    chat = conv.get("chat")
    if not isinstance(chat, list):
        raise SystemExit(f"{where}: chat is not a list of sessions")
    out = []
    previous: float | None = None
    for index, session in enumerate(chat):
        if not isinstance(session, list):
            raise SystemExit(f"{where}: session {index} is not a list of messages")
        start, how = session_start(conv, index, session, previous, where=where)
        out.append((start, how, session))
        previous = start
    return out


def rounds(session: list[Any]) -> list[dict[str, str]]:
    """A session's rounds: each user message with the assistant reply that
    follows it. A reply with no message before it is a round of its own.
    A second user message starts its own round (it is not glued to the one
    before it)."""
    out: list[dict[str, str]] = []
    for message in session:
        if not isinstance(message, dict):
            raise SystemExit("a chat message is not an object")
        role, text = message.get("role"), str(message.get("content") or "")
        if role not in ("user", "assistant"):
            raise SystemExit(f"a chat message role {role!r} is not user or assistant")
        mid = message.get("id")
        ids = [mid] if isinstance(mid, int) and not isinstance(mid, bool) else []
        if role == "user" or not out or out[-1]["assistant"]:
            out.append({"user": text if role == "user" else "", "assistant": "" if role == "user" else text,
                        "ids": ids})
        else:
            out[-1]["assistant"] = text
            out[-1]["ids"] = out[-1]["ids"] + ids
    return out


def history_rows(conv: dict[str, Any], tier: str, *, index: int = 0) -> list[dict[str, Any]]:
    """Every round as the episode row the writer stores for the operator's turn."""
    from kazma_core.memory.dual_write import episode_row

    cid = conversation_id(conv, index)
    tenant = tenant_of(tier, cid)
    rows = []
    for number, (start, how, messages) in enumerate(sessions(conv, where=f"{tier} conversation {cid}"), 1):
        for turn, rnd in enumerate(rounds(messages), 1):
            row = episode_row(
                session_id=f"beam-{tier}-{safe_id(cid)}-s{number}", turn_number=turn,
                user_text=rnd["user"], assistant_text=rnd["assistant"], tenant_id=tenant,
                source="benchmark", created_at=start + turn * 60,
            )
            rows.append({"row": row, "session": number, "dated": how, "conv": cid, "ids": rnd["ids"]})
    return rows


def questions(items: list[dict[str, Any]], tier: str) -> list[dict[str, Any]]:
    """Every probing question: id, conversation, ability, rubric points. The
    question text and the rubric stay here for the run; the result file drops
    them. An ability that is not one of the ten is kept. A value that is not
    a list of questions is not invented into one."""
    out = []
    for index, conv in enumerate(items):
        cid = conversation_id(conv, index)
        probing = parse_probing(conv.get("probing_questions"))
        for ability, held in probing.items():
            if not isinstance(held, list):
                continue
            for n, item in enumerate(held):
                if not isinstance(item, dict):
                    continue
                rubric = [str(point) for point in (item.get("rubric") or []) if str(point).strip()]
                out.append({
                    "id": f"beam_{tier}_{safe_id(cid)}_{ability}_{n}",
                    "conv": cid, "ability": str(ability), "question": str(item.get("question") or "").strip(),
                    "rubric": rubric, "points": len(rubric),
                    # For the free proxies only (never written to a result).
                    "sources": source_ids(item.get("source_chat_ids")),
                    "gold": str(item.get("answer") or ""),
                })
    return out


def asked_at(conv: dict[str, Any], tier: str) -> float:
    rows = history_rows(conv, tier)
    if not rows:
        return EPOCH + 86400
    return float(rows[-1]["row"]["created_at"]) + 86400


def answers_path(tier: str) -> Path:
    return FIXTURES / f"answers_{tier}.json"


def turn_sample_path(tier: str) -> Path:
    return FIXTURES / f"turn_sample_{tier}.json"


def source_ids(raw: Any) -> list[int]:
    """BEAM's ``source_chat_ids``, a list or a map of lists, as message ids."""
    values = raw.values() if isinstance(raw, dict) else [raw]
    out: list[int] = []
    for value in values:
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, int) and not isinstance(item, bool):
                out.append(item)
    return sorted(set(out))


# ── Writing each conversation the product's way ────────────────────────────


def work_folder(data: Path, label: str, tier: str) -> Path:
    return data / "cache" / "kazma" / f"{pilot.prompt_tag()}-{label}" / tier


def store_folder(data: Path, label: str, tier: str, written: bool) -> Path:
    """Where a run's stores are read: the facts stores, or the written ones."""
    folder = work_folder(data, label, tier)
    return folder / "written" if written else folder


async def write_rest(conv: dict[str, Any], tier: str, folder: Path, model: str, *, index: int = 0
                     ) -> dict[str, Any] | str:
    """One conversation's facts store, copied to ``written/``, with the rest
    of what the product writes as of the question's time; its counts, or why
    it was not written."""
    import asyncio

    import longmemeval_written as written
    from kazma_core.db.sqlite_snapshot import snapshot_copy

    cid = conversation_id(conv, index)
    name = safe_id(cid)
    done = folder / "written" / "done" / f"conv-{name}.json"
    if done.is_file():
        return json.loads(done.read_text(encoding="utf-8"))
    if not (folder / "done" / f"conv-{name}.json").is_file():
        return f"{cid}: its facts are not written (run extract first)"
    targets = []
    for suffix in (".db", ".ops.db"):
        target = folder / "written" / "stores" / f"conv-{name}{suffix}"
        target.parent.mkdir(parents=True, exist_ok=True)
        for extra in ("", "-wal", "-shm"):
            Path(str(target) + extra).unlink(missing_ok=True)
        await asyncio.to_thread(snapshot_copy, folder / "stores" / f"conv-{name}{suffix}", target, read_only=True)
        targets.append(target)
    pilot._STORE.set((str(targets[0]), str(targets[1])))
    rest = await written.write_rest(targets[0], asked_at(conv, tier), model, tenant_of(tier, cid))
    if isinstance(rest, str):
        return f"{cid}: {rest}"
    stats = {"conv": cid, **rest}
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text(json.dumps(stats, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"  conv {cid}: {({k: v for k, v in stats.items() if k not in ('summaries', 'merge')})}", flush=True)
    return stats


def _cmd_written(args: argparse.Namespace) -> int:
    """The weekly summaries and roll-ups and the nightly merge, on copies of
    the facts stores, on the writer named (D2: as the product writes)."""
    endpoint = bench.open_endpoint(provider=getattr(args, "provider", ""), base_url=args.base_url,
                                   key_env=args.key_env, model=args.model)
    if endpoint is None:
        return 2
    bench._private_data_folder()
    bench._limit_cpu_threads()
    import asyncio
    from unittest import mock

    import longmemeval_written as written
    from kazma_core.llm_provider import LLMConfig, LLMProvider
    from kazma_core.memory.embedder import get_embedder, get_embedding_model_name

    tier = _require_tier(args.tier)
    items = load(args.data, tier)[: args.limit or None]
    folder = work_folder(args.data, args.label, tier)
    for sub in ("stores", "done"):
        (folder / "written" / sub).mkdir(parents=True, exist_ok=True)
    spend = pilot.Spend(tuple(args.prices) if args.prices else None, args.stop_usd)
    model = pilot.CachedModel(LLMProvider(LLMConfig(
        base_url=endpoint.base_url, api_key=endpoint.key, model=endpoint.model, auth_header=endpoint.auth_header)),
        folder / "written" / f"replies-{bench.file_part(args.model)}.jsonl", spend)
    embedder = pilot.PilotEmbedder(get_embedder(), args.data / "cache" / "kazma_vectors.npz",
                                   get_embedding_model_name(), folder / "written" / "vectors-extra.npz")
    pilot._route_memory_paths()
    written.route_queue()
    written.in_utc()

    async def run() -> list[Any]:
        gate = asyncio.Semaphore(args.workers)

        async def one(index: int, conv: dict[str, Any]) -> Any:
            async with gate:
                return await write_rest(conv, tier, folder, endpoint.model, index=index)

        return await asyncio.gather(*(one(i, c) for i, c in enumerate(items)))

    try:
        with mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
                written.as_the_active_model(model):
            outcomes = asyncio.run(run())
    except pilot.SpendLimitError as exc:
        print(f"stopped at the spend limit: {exc}; usage this run {model.usage}", file=sys.stderr)
        return 3
    finally:
        embedder.save()
    failed = [o for o in outcomes if isinstance(o, str)]
    for why in failed:
        print(f"  not written: {why}", flush=True)
    (folder / "written" / "usage.json").write_text(json.dumps({
        "model": args.model, "this_run": model.usage, "written": len(outcomes) - len(failed),
        "unwritten": len(failed), "usd_all_runs": round(spend.usd, 4)}, indent=1) + "\n", encoding="utf-8")
    print("written", len(outcomes) - len(failed), "unwritten", len(failed), "usage this run", model.usage,
          f"${spend.usd:.2f} all runs")
    return 0 if not failed else 1


def _seed(rows: list[dict[str, Any]], db: Path, ops: Path) -> None:
    from kazma_core.memory.schema_v2 import ensure_ops_schema, ensure_primary_schema

    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        ensure_primary_schema(conn)
        bench._seed_history(conn, rows)
    finally:
        conn.close()
    other = sqlite3.connect(str(ops))
    try:
        ensure_ops_schema(other)
    finally:
        other.close()


async def write_conversation(conv: dict[str, Any], tier: str, folder: Path, spend: Any, *,
                             index: int = 0, rounds_limit: int | None = None) -> dict[str, Any]:
    """One conversation's store, written round by round as the product writes
    the operator's turn. A done file is the store finished; without one, a
    store a stop cut off is removed and written again."""
    import asyncio

    from kazma_core.memory import worker_bootstrap
    from kazma_core.memory.belief_extractor import is_filler_turn

    cid = conversation_id(conv, index)
    name = safe_id(cid)
    done = folder / "done" / f"conv-{name}.json"
    if done.is_file():
        return json.loads(done.read_text(encoding="utf-8"))
    db, ops = folder / "stores" / f"conv-{name}.db", folder / "stores" / f"conv-{name}.ops.db"
    for path in (db, ops):
        for suffix in ("", "-wal", "-shm"):
            Path(str(path) + suffix).unlink(missing_ok=True)
    pilot._STORE.set((str(db), str(ops)))
    rows = history_rows(conv, tier, index=index)[: rounds_limit or None]
    await asyncio.to_thread(_seed, rows, db, ops)
    by_session: dict[int, str] = {}
    for entry in rows:
        by_session.setdefault(entry["session"], entry["dated"])
    stats: dict[str, Any] = {
        "conv": cid, "rounds": len(rows), "quick": 0, "deep": 0, "deep_failed": 0,
        "sessions_from_anchor": sum(1 for how in by_session.values() if how != "day"),
        "sessions_by_day": sum(1 for how in by_session.values() if how == "day"),
    }
    started = time.monotonic()
    for entry in rows:
        row = entry["row"]
        user = (row["user_text"] or "").strip()
        if not user or user.startswith("/"):
            continue
        await asyncio.to_thread(pilot._quick_pass, str(db), str(ops), row)
        stats["quick"] += 1
        if is_filler_turn(user):
            continue
        for attempt in range(4):
            if await worker_bootstrap._handle_micro_consolidation({"episode_id": row["id"]}):
                stats["deep"] += 1
                break
            if spend.reached:
                raise pilot.SpendLimitError(f"{tier} conv {cid}: ${spend.usd:.2f} of ${spend.stop:.2f} spent")
            await asyncio.sleep(20 * (attempt + 1))
        else:
            stats["deep_failed"] += 1
    stats.update(await asyncio.to_thread(pilot.store_counts, db))
    stats["seconds"] = round(time.monotonic() - started)
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text(json.dumps(stats) + "\n", encoding="utf-8")
    print(f"  conv {cid}: {stats}", flush=True)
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

    tier = _require_tier(args.tier)
    items = load(args.data, tier)[: args.limit or None]
    names = [safe_id(conversation_id(c, i)) for i, c in enumerate(items)]
    if len(names) != len(set(names)):
        raise SystemExit(f"{tier}: two conversations share a store name")
    folder = work_folder(args.data, args.label, tier)
    for sub in ("stores", "done"):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    spend = pilot.Spend(tuple(args.prices) if args.prices else None, args.stop_usd)
    model = pilot.CachedModel(LLMProvider(LLMConfig(
        base_url=endpoint.base_url, api_key=endpoint.key, model=endpoint.model,
        auth_header=endpoint.auth_header)),
                              folder / f"replies-{bench.file_part(args.model)}.jsonl", spend)
    embedder = pilot.PilotEmbedder(get_embedder(), args.data / "cache" / "kazma_vectors.npz",
                                   get_embedding_model_name(), folder / "vectors-extra.npz")
    texts = [e["row"]["embed_text"] for i, c in enumerate(items) for e in history_rows(c, tier, index=i)
             if e["row"]["embed_text"]]
    embedder.fill(texts)
    registry = type("Registry", (), {"get_client": lambda self, *_a, **_k: model})()
    pilot._route_memory_paths()
    print(f"{tier}: {len(items)} conversations, prompt {pilot.prompt_tag()}, {args.model}; "
          f"{len(model.replies)} replies held, ${spend.usd:.2f} spent", flush=True)

    async def run() -> list[dict[str, Any]]:
        gate = asyncio.Semaphore(args.workers)

        async def one(index: int, conv: dict[str, Any]) -> dict[str, Any]:
            async with gate:
                return await write_conversation(conv, tier, folder, spend, index=index, rounds_limit=args.rounds)

        return await asyncio.gather(*(one(i, c) for i, c in enumerate(items)))

    try:
        with mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
                mock.patch("kazma_core.model_registry.get_model_registry", lambda: registry), \
                mock.patch("kazma_core.memory.belief_extractor._turn_zone", lambda: UTC), \
                pilot.deep_pass_bound(args.bound, args.level):
            stats = asyncio.run(run())
    except pilot.SpendLimitError as exc:
        print(f"stopped at the spend limit: {exc}; usage this run {model.usage}", file=sys.stderr)
        return 3
    finally:
        embedder.save()
    total = {k: sum(int(s.get(k, 0)) for s in stats)
             for k in ("rounds", "quick", "deep", "deep_failed", "facts", "sessions_from_anchor", "sessions_by_day")}
    (folder / "usage.json").write_text(
        json.dumps({"model": args.model, "tier": tier, "this_run": model.usage, "total": total,
                    "rounds_limit": args.rounds, **pilot.bound_said(args.bound, args.level),
                    "usd_all_runs": round(spend.usd, 4)}, indent=1) + "\n", encoding="utf-8")
    print("totals", total, "usage this run", model.usage, f"${spend.usd:.2f} all runs")
    return 0


# ── Answering ───────────────────────────────────────────────────────────────


def fill_slots(template: str, slots: dict[str, str]) -> str:
    """Substitute placeholders. Text put in a slot is not scanned again, so a
    rubric or a conversation cannot rewrite another slot."""
    sentinel = "\ue000"
    out = template
    for i, key in enumerate(slots):
        out = out.replace(key, f"{sentinel}{i}{sentinel}")
    for i, key in enumerate(slots):
        out = out.replace(f"{sentinel}{i}{sentinel}", slots[key])
    return out


def kazma_block(q: dict[str, Any], conv: dict[str, Any], store: Path, tier: str) -> tuple[str, dict[str, int]]:
    """The recall block a chat turn's model is shown for *q*, in the conversation's
    personal space, from a copy of its store."""
    block, shown, _ids = kazma_recall(q, conv, store, tier)
    return block, shown


def kazma_recall(q: dict[str, Any], conv: dict[str, Any], store: Path, tier: str
                 ) -> tuple[str, dict[str, int], list[str]]:
    """:func:`kazma_block`, and the ids of the rounds recall showed."""
    from unittest import mock

    from kazma_core.db.sqlite_snapshot import snapshot_into
    from kazma_core.memory.recall import format_recall_block, recall
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    fd, path = tempfile.mkstemp(prefix="kazma-beam-", suffix=".db")
    os.close(fd)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        ensure_primary_schema(conn)
        snapshot_into(store, conn)
        with mock.patch("kazma_core.memory.recall._memory_zone", lambda: UTC):
            result = recall(q["question"], conn=conn, tenant_id=tenant_of(tier, q["conv"]), limit=bench.LIMIT,
                            local_only=True, now=asked_at(conv, tier))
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


def contexts(q: dict[str, Any], conv: dict[str, Any], rows: list[dict[str, Any]], store: Path, tier: str,
             embedder: Any) -> dict[str, Any]:
    """What the reader is shown for *q* in each condition but the equal-size
    ones (:func:`fill_equal_size`), and the rounds each showed."""
    block, shown, ids = kazma_recall(q, conv, store, tier)
    by_id = {e["row"]["id"]: e for e in rows}
    out: dict[str, Any] = {"kazma": block, "shown": shown, "block_tokens": bench.shown_tokens(block),
                           "entries": {"kazma": [by_id[i] for i in ids if i in by_id]}, "ranked": {}}
    for how in ("bge", "bm25"):
        ranked = bench.plain_top(q["question"], rows, how, embedder=embedder, k=bench.RANK_DEPTH)
        out["ranked"][how] = ranked
        out["entries"][f"{how}_top10"] = ranked[: bench.PLAIN_K]
        out[f"{how}_top10"] = bench.read_whole(ranked[: bench.PLAIN_K]) or bench.NO_MEMORIES
    return out


def fill_equal_size(shown: dict[str, dict[str, Any]], budgets: dict[str, int]) -> None:
    """Each question's equal-size conditions, at Kazma's sizes over the run."""
    for ctx in shown.values():
        for name, entries in bench.equal_size(ctx.pop("ranked"), budgets, bench.read_whole).items():
            ctx["entries"][name] = entries
            ctx[name] = bench.read_whole(entries) or bench.NO_MEMORIES


def proxies(q: dict[str, Any], shown: list[dict[str, Any]], context: str,
            sessions_of: dict[int, int]) -> list[bool | None]:
    """The free proxies of one condition for *q* (``bench.PROXY_FIELDS``):
    a round holding a source message is among *shown*; every session holding
    one has a round among them; the answer's text is in *context*. None where
    the question names no source (abstention) or its answer is a sentence."""
    wanted = set(q.get("sources") or [])
    sessions_ = {sessions_of[i] for i in wanted if i in sessions_of}
    words = bench.phrase_words(q.get("gold"), max_words=PHRASE_WORDS)
    return [any(wanted & set(e.get("ids") or []) for e in shown) if wanted else None,
            sessions_ <= {e["session"] for e in shown} if sessions_ else None,
            bench.holds_answer(context, words) if words else None]


def row_proxies(q: dict[str, Any], ctx: dict[str, Any], sessions_of: dict[int, int]) -> dict[str, Any]:
    """A result row's free proxies, and whether the answer's text is in the
    rounds Kazma's recall showed, read whole."""
    words = bench.phrase_words(q.get("gold"), max_words=PHRASE_WORDS)
    shown_text = " ".join(f"{e['row']['user_text']} {e['row']['assistant_text']}" for e in ctx["entries"]["kazma"])
    return {"proxies": {c: proxies(q, ctx["entries"][c], ctx[c], sessions_of) for c in RETRIEVED
                        if c in ctx["entries"]},
            "kazma_answer_in_shown": bench.holds_answer(shown_text, words) if words else None}


def sessions_by_message(rows: list[dict[str, Any]]) -> dict[int, int]:
    """Message id -> the session its round is in."""
    return {mid: e["session"] for e in rows for mid in e.get("ids") or []}


def build_contexts(items: list[dict[str, Any]], asked: list[dict[str, Any]], folder: Path, data: Path, tier: str
                   ) -> tuple[dict[str, dict[str, Any]], dict[str, int], Any, dict[str, list[dict[str, Any]]]]:
    """Every asked question's contexts, Kazma's sizes, the embedder and each
    conversation's rounds."""
    from unittest import mock

    from kazma_core.memory.embedder import get_embedder, get_embedding_model_name

    by_conv = {conversation_id(c, i): c for i, c in enumerate(items)}
    embedder = bench.CachedEmbedder(get_embedder(), data / "cache" / "kazma_vectors.npz",
                                    get_embedding_model_name())
    rows = {conversation_id(c, i): history_rows(c, tier, index=i) for i, c in enumerate(items)}
    embedder.fill([e["row"]["embed_text"] for held in rows.values() for e in held if e["row"]["embed_text"]]
                  + [q["question"] for q in asked])
    shown: dict[str, dict[str, Any]] = {}
    with mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
            mock.patch("kazma_core.memory.recall._recall_deadline_s", lambda: 600.0):
        for n, q in enumerate(asked, 1):
            shown[q["id"]] = contexts(q, by_conv[q["conv"]], rows[q["conv"]],
                                      folder / "stores" / f"conv-{safe_id(q['conv'])}.db", tier, embedder)
            if n % 50 == 0:
                print(f"  {n} of {len(asked)} contexts built", flush=True)
    budgets = bench.size_budgets([{"block_tokens": ctx["block_tokens"]} for ctx in shown.values()])
    fill_equal_size(shown, budgets)
    return shown, budgets, embedder, rows


def parse_point(text: str) -> float | None:
    """BEAM's point score, 0, 0.5 or 1, from the judge's JSON. Anything else
    is no score (it is not clamped and not treated as zero)."""
    raw = str(text or "").strip()
    if raw.startswith("```"):
        fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
        if fenced:
            raw = fenced.group(1).strip()
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        found = re.search(r"\{.*\}", raw, re.DOTALL)
        if not found:
            return None
        try:
            obj = json.loads(found.group(0))
        except json.JSONDecodeError:
            return None
    if not isinstance(obj, dict) or "score" not in obj:
        return None
    try:
        score = float(obj["score"])
    except (TypeError, ValueError):
        return None
    for allowed in _POINT_SCORES:
        if abs(score - allowed) < 1e-6:
            return allowed
    return None


def _ask_point(chat: Any, prompt: str) -> tuple[float | None, dict[str, Any], str]:
    """One rubric point. A transport error is Chat's own retries, then a miss.
    JSON that is not a point is asked up to three times, then a miss."""
    usage: dict[str, Any] = {"error": "unparsed"}
    for _ in range(3):
        text, usage = chat.ask(prompt, max_tokens=JUDGE_TOKENS + bench.THINKING_ROOM)
        if "error" in usage:
            return None, usage, "transport"
        score = parse_point(text)
        if score is not None:
            return score, usage, ""
    return None, usage, "unparsed"


def _add_usage(total: dict[str, int], usage: dict[str, Any]) -> None:
    total["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
    total["completion_tokens"] += bench.billed_output(usage)
    total["calls"] += 1


def judge_answer(entry: dict[str, Any], q: dict[str, Any], *, judges: list[Any]) -> None:
    """Judge *entry*'s answer against each rubric point, asking only the
    judges it lacks. A point that never parses leaves the question with no
    score for that judge (the mean is not taken over the points that did)."""
    if not entry.get("hypothesis"):
        return
    held = entry.setdefault("judged", {})
    for chat in judges:
        if chat is None or (chat.model in held and "score" in held[chat.model]):
            continue
        if not q.get("rubric"):
            held[chat.model] = {"error": "no_rubric"}
            continue
        scores: list[float] = []
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}
        failed = ""
        for point in q["rubric"]:
            prompt = fill_slots(JUDGE_PROMPT, {"<rubric_item>": point, "<llm_response>": entry["hypothesis"]})
            score, one, why = _ask_point(chat, prompt)
            _add_usage(usage, one)
            if score is None:
                failed = why or "unparsed"
                break
            scores.append(score)
        if failed or len(scores) != len(q["rubric"]):
            held[chat.model] = {"error": failed or "unparsed", "usage": usage}
            continue
        held[chat.model] = {"score": round(sum(scores) / len(scores), 4), "points": len(scores), "usage": usage}


def score_of(entry: dict[str, Any], model: str | None) -> float | None:
    if not model:
        return None
    held = bench.judged_by(entry.get("judged"), model)
    if not isinstance(held, dict) or "score" not in held:
        return None
    return float(held["score"])


def summarise(results: list[dict[str, Any]], conditions: tuple[str, ...], judge2: str | None) -> dict[str, Any]:
    """Rates are means of question scores. A question with no score is counted
    in ``unanswered`` and left out of that rate's denominator (``<condition>_n``)."""

    def rate(rows: list[dict[str, Any]], key: str) -> float | None:
        held = [float(r[key]) for r in rows if r.get(key) is not None]
        return round(sum(held) / len(held), 4) if held else None

    def part(rows: list[dict[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {"n": len(rows)}
        for c in conditions:
            out[f"{c}_n"] = sum(1 for r in rows if r.get(c) is not None)
            out[c] = rate(rows, c)
            if judge2:
                out[f"{c}_judge2"] = rate(rows, f"{c}_judge2")
                out[f"{c}_judge2_n"] = sum(1 for r in rows if r.get(f"{c}_judge2") is not None)
        return out

    abilities = sorted({r["ability"] for r in results}, key=lambda name: (name not in ABILITIES, ABILITIES.index(name)
                        if name in ABILITIES else name))
    agree = [r[c] == r[f"{c}_judge2"] for r in results for c in conditions
             if judge2 and r.get(c) is not None and r.get(f"{c}_judge2") is not None]
    sizes = sorted(int(r.get("block_tokens") or 0) for r in results)
    return {
        "overall": part(results),
        "unanswered": {c: sum(1 for r in results if r.get(c) is None) for c in conditions},
        "reader_errors": {c: sum(1 for r in results if r.get(f"{c}_reader_error")) for c in conditions},
        "judge_errors": {c: sum(1 for r in results if r.get(f"{c}_judge_error")) for c in conditions},
        "abilities": {name: part([r for r in results if r["ability"] == name]) for name in abilities},
        "judges_agree": round(sum(agree) / len(agree), 4) if agree else None, "judges_agree_n": len(agree),
        "kazma_block_tokens": {
            "p50": sizes[len(sizes) // 2] if sizes else 0,
            "p95": sizes[min(len(sizes) - 1, round(0.95 * (len(sizes) - 1)))] if sizes else 0,
        },
    }


def usage_of(cache: dict[str, Any], ids: list[str], conditions: tuple[str, ...]) -> dict[str, int]:
    out = {"reader_calls": 0, "reader_prompt": 0, "reader_completion": 0,
           "judge_calls": 0, "judge_prompt": 0, "judge_completion": 0}
    for qid in ids:
        for c in conditions:
            entry = (cache.get(qid) or {}).get(c) or {}
            reader = entry.get("reader_usage") or {}
            if reader and "error" not in reader:
                out["reader_calls"] += int(reader.get("calls", 1)) if c == bench.TURN else 1
                out["reader_prompt"] += int(reader.get("prompt_tokens") or 0)
                out["reader_completion"] += bench.billed_output(reader)
            for held in (entry.get("judged") or {}).values():
                if not isinstance(held, dict):
                    continue
                judge = held.get("usage") or {}
                out["judge_calls"] += int(judge.get("calls") or 0)
                out["judge_prompt"] += int(judge.get("prompt_tokens") or 0)
                out["judge_completion"] += int(judge.get("completion_tokens") or 0)
    return out


def public_result(obj: dict[str, Any]) -> dict[str, Any]:
    """Refuse a result that holds dataset text, a rubric, or a model's quotation of one."""

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            bad = FORBIDDEN_RESULT_KEYS & set(value)
            if bad:
                raise SystemExit(f"the result holds dataset text fields: {sorted(bad)}")
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(obj)
    return obj


def compact(row: dict[str, Any], conditions: tuple[str, ...], *, judge2: bool) -> dict[str, Any]:
    """A result row as the file keeps it: ids, the ability, the point count,
    and each condition's score (and the second judge's). No question text."""
    out = {k: row[k] for k in ("id", "conv", "ability", "points", "kazma_shown", "block_tokens")}
    for key in ("proxies", "kazma_answer_in_shown"):
        if key in row:
            out[key] = row[key]
    for c in conditions:
        out[c] = [row.get(c), row.get(f"{c}_judge2")] if judge2 else [row.get(c)]
        if row.get(f"{c}_cut"):
            out[f"{c}_cut"] = True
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

    tier = _require_tier(args.tier)
    items = load(args.data, tier)[: args.limit or None]
    by_conv = {conversation_id(c, i): c for i, c in enumerate(items)}
    asked = questions(items, tier)
    facts_folder = work_folder(args.data, args.label, tier)
    folder = store_folder(args.data, args.label, tier, args.written)
    lacking = sorted({q["conv"] for q in asked
                      if not (folder / "done" / f"conv-{safe_id(q['conv'])}.json").is_file()})
    if lacking:
        print(f"conversations not written yet: {lacking} (run extract{' and written' * args.written} first)",
              file=sys.stderr)
        return 2
    conditions = tuple(args.conditions)
    ability = {q["id"]: q["ability"] for q in asked}
    sample = bench.turn_sample(turn_sample_path(tier), args.turn_size, ability.__getitem__)         if bench.TURN in conditions else set()
    judge2 = args.judge2 or None
    cache_path = args.data / "cache" / f"answers-{bench.file_part(args.model)}-{args.reasoning}-{args.label}-{tier}{args.run}.json"
    cache: dict[str, Any] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else {}
    shown, budgets, embedder, rows = build_contexts(items, asked, folder, args.data, tier)
    if bench.TURN in conditions:
        def save() -> None:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")

        asks = [{"id": q["id"], "question": q["question"], "now": asked_at(by_conv[q["conv"]], tier),
                 "tenant": tenant_of(tier, q["conv"]), "store": folder / "stores" / f"conv-{safe_id(q['conv'])}.db",
                 "block": shown[q["id"]]["kazma"]} for q in asked if q["id"] in sample and q["question"]]
        with mock.patch("kazma_core.memory.embedder.get_embedder", lambda: embedder), \
                mock.patch("kazma_core.memory.recall._recall_deadline_s", lambda: 600.0):
            bench.ask_turns(asks, cache, save, model=endpoint.model, endpoint=endpoint, reasoning=args.reasoning)
    reader = bench.Chat(model=endpoint.model, base_url=endpoint.base_url, key=endpoint.key,
                        reasoning=args.reasoning, headers=endpoint.headers)
    judges = [bench.Chat(model=args.judge, base_url=endpoint.base_url, key=endpoint.key, headers=endpoint.headers),
              bench.Chat(model=judge2, base_url=endpoint.base_url, key=endpoint.key, headers=endpoint.headers) if judge2 else None]
    # A verdict is kept under the model its judge asked (Agent Platform's ids
    # gain "google/"): the rows read it under that same name.
    args.judge, judge2 = judges[0].model, (judges[1].model if judges[1] else None)
    by_id = {q["id"]: q for q in asked}
    lock = threading.Lock()

    def ask_one(qid: str, condition: str) -> None:
        q = by_id[qid]
        if condition == bench.TURN:
            # Answered by Kazma's turn above, on the sample: judged here.
            if qid in sample:
                with lock:
                    entry = cache.setdefault(qid, {}).setdefault(condition, {})
                judge_answer(entry, q, judges=judges)
            return
        prompt = fill_slots(READER_PROMPT, {"<context>": shown[qid][condition], "<question>": q["question"]})
        with lock:
            entry = cache.setdefault(qid, {}).setdefault(condition, {})
            bench._fresh_entry(entry, prompt)
        if not q["question"] or not q["rubric"]:
            entry["skipped"] = "no_question" if not q["question"] else "no_rubric"
            return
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
        row: dict[str, Any] = {
            "id": q["id"], "conv": q["conv"], "ability": q["ability"], "points": q["points"],
            "kazma_shown": shown[q["id"]]["shown"], "block_tokens": shown[q["id"]]["block_tokens"],
            **row_proxies(q, shown[q["id"]], sessions_by_message(rows[q["conv"]])),
        }
        for c in conditions:
            entry = (cache.get(q["id"]) or {}).get(c) or {}
            if c == bench.TURN and q["id"] not in sample:
                row[c] = None
                continue
            if c == bench.TURN:
                row.update(bench.turn_row(entry))
            row[c] = score_of(entry, args.judge)
            row[f"{c}_prompt_tokens"] = int((entry.get("reader_usage") or {}).get("prompt_tokens") or 0)
            if "hypothesis" not in entry:
                row[f"{c}_reader_error"] = True
            elif row[c] is None:
                row[f"{c}_judge_error"] = True
            if (entry.get("reader_usage") or {}).get("cut_at_limit"):
                row[f"{c}_cut"] = True
            if judge2:
                row[f"{c}_judge2"] = score_of(entry, judge2)
        results.append(row)
    writes = []
    for cid in sorted({q["conv"] for q in asked}):
        path = facts_folder / "done" / f"conv-{safe_id(cid)}.json"
        writes.append(json.loads(path.read_text(encoding="utf-8")))
    rest = [json.loads((folder / "done" / f"conv-{safe_id(cid)}.json").read_text(encoding="utf-8"))
            for cid in sorted({q["conv"] for q in asked})] if args.written else []
    summary = summarise(results, conditions, judge2)
    summary["prompt_tokens_mean"] = {
        c: round(sum(r[f"{c}_prompt_tokens"] for r in results) / max(1, len(results))) for c in conditions
        if c != bench.TURN
    }
    # The turn's rate is out of its sample; the questions outside it are not "unanswered".
    if bench.TURN in conditions:
        summary["unanswered"][bench.TURN] = sum(1 for r in results if r["id"] in sample and r.get(bench.TURN) is None)
        summary["turn"] = bench.summarise_turns([r for r in results if r["id"] in sample])
    summary["proxies"] = bench.proxy_rates(results, [c for c in RETRIEVED if c in conditions or c == "kazma"])
    summary["size_budgets"] = budgets
    out = Path(args.out) if args.out else answers_path(tier)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = public_result({
        "source": SOURCE, "attribution": ATTRIBUTION, "tier": tier, "questions": len(asked),
        "reader": args.model, "reader_reasoning": args.reasoning, "reader_prompt": READER_PROMPT_NAME,
        "judge": args.judge, "judge2": judge2, "judge_prompt": JUDGE_PROMPT_NAME, "scoring": SCORING,
        "dates": DATES, "conditions": list(conditions), "not_asked": NOT_ASKED,
        "provider": endpoint.label, "made_on": datetime.now(UTC).date().isoformat(),
        "limit": bench.LIMIT, "written_with": WRITTEN_ALL if args.written else NOT_WRITTEN,
        **({"summaries_written": {k: sum(int(r.get(k, 0)) for r in rest)
                                  for k in ("weekly", "month", "project", "merged")}} if args.written else {}),
        "space": "one personal space a conversation; the user is the operator (scripts/beam_bench.py)",
        "written": {
            "rounds": sum(w.get("rounds", 0) for w in writes),
            "deep": sum(w.get("deep", 0) for w in writes),
            "deep_failed": sum(w.get("deep_failed", 0) for w in writes),
            "facts": sum(w.get("facts", 0) for w in writes),
            "sessions_from_anchor": sum(w.get("sessions_from_anchor", 0) for w in writes),
            "sessions_by_day": sum(w.get("sessions_by_day", 0) for w in writes),
        },
        "what": "One reader answers each BEAM question from Kazma's recall block, from the ten nearest "
                "rounds by bge-m3 and BM25, and from each method's nearest rounds that fit Kazma's median and "
                "95th-percentile block (size_budgets); kazma_turn asks Kazma's own chat turn on the fixed sample. "
                "BEAM's rubric judge scores each answer as the fraction of rubric points met. The free proxies "
                "(no model) are on every row. Ids, abilities and scores only.",
        "turn_sample": len(sample) if bench.TURN in conditions else 0,
        "usage": usage_of(cache, [q["id"] for q in asked], conditions), "spend": bench.say_spend(), **summary,
        "results": [compact(r, conditions, judge2=bool(judge2)) for r in results],
    })
    out.write_text(bench.dump_result(payload), encoding="utf-8", newline="\n")
    print(json.dumps(summary["overall"], indent=1))
    print("unanswered", summary["unanswered"])
    return 0


def _cmd_sample(args: argparse.Namespace) -> int:
    """Draw the own turn's fixed sample (once, before any run) into its file."""
    tier = _require_tier(args.tier)
    asked = [q for q in questions(load(args.data, tier), tier) if q["question"] and q["rubric"]]
    by_ability: dict[str, list[str]] = {}
    for q in asked:
        by_ability.setdefault(q["ability"], []).append(q["id"])
    ids = bench.draw_by_category(by_ability, bench.TURN_SAMPLE_SIZE, f"{TURN_SEED}-{tier}")
    chosen = set(ids)
    counts = {a: sum(1 for i in held if i in chosen) for a, held in sorted(by_ability.items())}
    path = turn_sample_path(tier)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"seed": f"{TURN_SEED}-{tier}", "drawn_from": len(asked), "size": len(ids),
                                "by_category": counts, "ids": ids}, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"size": len(ids), "by_category": counts}))
    return 0


def _cmd_proxies(args: argparse.Namespace) -> int:
    """The free proxies on every question, with no model call."""
    bench._private_data_folder()
    bench._limit_cpu_threads()
    tier = _require_tier(args.tier)
    items = load(args.data, tier)[: args.limit or None]
    asked = questions(items, tier)
    folder = store_folder(args.data, args.label, tier, args.written)
    lacking = sorted({q["conv"] for q in asked
                      if not (folder / "done" / f"conv-{safe_id(q['conv'])}.json").is_file()})
    if lacking:
        print(f"conversations not written yet: {lacking} (run extract{' and written' * args.written} first)",
              file=sys.stderr)
        return 2
    shown, budgets, _embedder, rows = build_contexts(items, asked, folder, args.data, tier)
    results = [{"id": q["id"], "ability": q["ability"], "block_tokens": shown[q["id"]]["block_tokens"],
                **row_proxies(q, shown[q["id"]], sessions_by_message(rows[q["conv"]]))} for q in asked]
    abilities = sorted({r["ability"] for r in results})
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(bench.dump_result(public_result({
        "source": SOURCE, "tier": tier, "questions": len(results), "label": args.label, "limit": bench.LIMIT,
        "made_on": datetime.now(UTC).date().isoformat(), "size_budgets": budgets,
        "what": "The free proxies (no model): a source round shown, every source session shown, the answer's "
                f"text in what each condition shows (answers of at most {PHRASE_WORDS} words); Kazma's recall "
                "and the plain methods at ten rounds and at Kazma's sizes. Ids and booleans only.",
        "overall": bench.proxy_rates(results, list(RETRIEVED)),
        "abilities": {a: bench.proxy_rates([r for r in results if r["ability"] == a], list(RETRIEVED))
                      for a in abilities},
        "results": results,
    })), encoding="utf-8", newline="\n")
    print(json.dumps(bench.proxy_rates(results, list(RETRIEVED))["kazma"]))
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    tier = _require_tier(args.tier)
    items = load(args.data, tier)
    asked = questions(items, tier)
    dated = {"message": 0, "user_questions": 0, "day": 0}
    rounds_n = 0
    for index, conv in enumerate(items):
        for entry in history_rows(conv, tier, index=index):
            rounds_n += 1
            # Count a session once, from its first round.
            if entry["row"]["turn_number"] == 1:
                dated[entry["dated"]] = dated.get(entry["dated"], 0) + 1
    abilities: dict[str, int] = {}
    for q in asked:
        abilities[q["ability"]] = abilities.get(q["ability"], 0) + 1
    print(json.dumps({
        "tier": tier, "conversations": len(items), "rounds": rounds_n, "questions": len(asked),
        "abilities": abilities, "rubric_points": sum(q["points"] for q in asked),
        "sessions_from_message_anchor": dated.get("message", 0),
        "sessions_from_user_questions": dated.get("user_questions", 0),
        "sessions_by_day": dated.get("day", 0),
    }))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("check", "sample", "proxies", "extract", "written", "answer"):
        command = sub.add_parser(name)
        command.add_argument("--data", required=True, type=Path, help="the folder BEAM's files were put in")
        command.add_argument("--tier", required=True, choices=TIERS)
        if name in ("check", "sample"):
            continue
        if name in ("proxies", "answer"):
            command.add_argument("--written", action="store_true",
                                 help="read the stores `written` made (summaries, roll-ups, nightly merge)")
        if name == "proxies":
            command.add_argument("--label", default="qwen", help="the written run's name")
            command.add_argument("--limit", type=int, default=None, help="the first N conversations only")
            command.add_argument("--out", required=True)
            continue
        command.add_argument("--base-url", default="")
        command.add_argument("--key-env", default="DASHSCOPE_API_KEY")
        bench.add_bench_provider(command)
        command.add_argument("--label", default="qwen", help="the written run's name")
        command.add_argument("--limit", type=int, default=None, help="the first N conversations only")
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
                                 help="each conversation's first N rounds only (a priced slice)")
            pilot.add_bound_options(command)
        else:
            command.add_argument("--model", default="qwen3.7-plus")
            command.add_argument("--reasoning", choices=bench.READER_REASONING, default="default")
            command.add_argument("--judge", default="qwen3.8-flash")
            command.add_argument("--judge2", default="qwen3.7-plus")
            command.add_argument("--conditions", nargs="+", choices=ALL_CONDITIONS, default=list(CONDITIONS))
            command.add_argument("--run", default="", help="a run of its own (its cache is kept apart)")
            bench.add_turn_size(command)
            bench.add_spend_cap(command)
            command.add_argument("--out", default=None, help="the result file (default: tests/fixtures/beam/)")
    args = parser.parse_args(argv)
    if args.cmd in ("extract", "written") and args.stop_usd is not None and not args.prices:
        parser.error("--stop-usd needs --prices")
    return {"check": _cmd_check, "sample": _cmd_sample, "proxies": _cmd_proxies, "extract": _cmd_extract,
            "written": _cmd_written, "answer": _cmd_answer}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
