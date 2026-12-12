"""Record the configured model's replies for the memory extraction benchmark.

Memory audit M24, the benchmark audit's R2. The extraction benchmark scores
the model's deep pass from recorded replies
(``tests/fixtures/memory_bench/extraction_llm.json``), so CI never calls a
model. This asks the model of the install whose ``.env`` it loads the deep
pass's own question for every benchmark turn, ``--askings`` times (5 by
default: asked again, a model answers a little differently, and one asking
has no spread), and writes the replies to ``--out``.

Usage (with the install's own Python, in that install):
    python scripts/memory_extraction_record.py --out PATH --limit 150

Or with a named model on Google Agent Platform (the recall fixes plan's G0
and B1b: two writers side by side, and the deep pass at a reasoning level),
reading ``VERTEX_API_KEY``, ``VERTEX_PROJECT_ID`` and ``VERTEX_LOCATION``
from the environment, never printing them:
    python scripts/memory_extraction_record.py --out PATH --limit 360         --provider vertex-key --model gemini-3.1-flash-lite [--level low]

It makes at most ``--limit`` model calls (turns times askings for a whole
recording; the turns of ``kazma_core/memory/benchmark_data/extraction.json``).
Every turn's first asking comes before any turn's second. The file is
written after every reply, and a file already at ``--out`` that answered the
same prompt, message form and dataset is continued: what it holds is never
asked again, so a run cut short or stopped at its limit goes on where it
stopped, and a recording of an earlier dataset version is asked the turns
added since. It writes nothing but ``--out``; name a checkout's fixture there,
then score and lock in that checkout (``python scripts/memory_bench.py
extraction``, then ``lock --new-recording "why"``: a new recording replaces
the model pass's scores only on purpose, and only with
``benchmark.ASKINGS_STANDARD`` askings a turn). The file says what it is:
the model, the provider, the date, the askings a turn, whether it is
complete, the hash of the system prompt it answered and the form of the
message it was asked (``message_shape``); a later change to either makes the
benchmark refuse it, unless the change is declared in the lock until it is
recorded (``memory_bench.py lock --prompt-changed "why"``). ``--out`` is
required so a run inside an install never writes into the install's own
checkout. ``scripts/memory_bench.py`` stays env-free: it builds its
benchmarks on temporary databases, and an install's ``.env`` would point
them at the install.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any


def _write(out: Path, recording: dict[str, Any]) -> None:
    """*recording* at *out*, whole or not at all."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(recording, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, out)


def record_to(out: Path, *, limit: int, askings: int | None = None,
              dataset: dict[str, Any] | None = None) -> dict[str, Any]:
    """Ask the configured model every turn of *dataset* (default: the shipped
    extraction dataset) *askings* times, at most *limit* calls, continuing the
    recording at *out*, and write it after every reply."""
    from kazma_core.memory.benchmark import ASKINGS_STANDARD, record_llm_extraction

    held = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else None
    recording = asyncio.run(record_llm_extraction(
        dataset, limit=limit, askings=askings or ASKINGS_STANDARD, held=held,
        save=lambda now: _write(out, now)))
    _write(out, recording)
    return recording


class _Capped:
    """The named model's client, its calls priced at ``longmemeval_bench.PRICES``:
    every HTTP request it sends, its resends of a cut-off answer and its
    retries included, reserves its worst case first (``bench_spend``, the
    review of 2 Dec); past the run's ``--stop-usd`` no request is sent (the
    turn counts as the model not answering, asked again by a later run)."""

    def __init__(self, inner: object) -> None:
        self.inner = inner
        self.config = getattr(inner, "config", None)
        self.provider_name = getattr(inner, "provider_name", "")

    async def chat(self, messages: object, **kwargs: object) -> object:
        import longmemeval_bench as bench
        from bench_spend import cap_provider, refused_by_cap

        if not await cap_provider(self.inner, bench.SPEND):
            raise RuntimeError("this model's client sends no request a spend cap can hold")
        try:
            return await self.inner.chat(messages, **kwargs)
        except Exception as exc:
            if refused_by_cap(exc):
                raise RuntimeError(f"stopped at the spend limit: {bench.SPEND.said}") from exc
            raise


def _named_model(provider: str, model: str) -> object:
    """A registry whose client is *model* on *provider* (``vertex-key``),
    built as the product builds a provider's client; the key is passed in,
    never stored or printed. Its calls are priced and capped (``--stop-usd``)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import longmemeval_bench as bench
    from longmemeval_turn import reader_client

    endpoint = bench.open_endpoint(provider=provider, model=model)
    if endpoint is None:
        raise SystemExit(2)
    client = reader_client(model=endpoint.model, base_url=endpoint.base_url, key=endpoint.key,
                           auth_header=endpoint.auth_header, project_id=endpoint.project_id,
                           location=endpoint.location)
    capped = _Capped(client)
    return type("Registry", (), {"get_client": lambda self, *_a, **_k: capped,
                                 "active_model": endpoint.model})()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, type=Path, help="where to write the replies (JSON)")
    parser.add_argument("--limit", required=True, type=int, help="the most model calls this run may make")
    parser.add_argument("--askings", type=int, help="askings a turn (default: benchmark.ASKINGS_STANDARD)")
    parser.add_argument("--provider", choices=("", "vertex-key"), default="",
                        help="ask a named model there instead of the install's configured one")
    parser.add_argument("--model", default="", help="the model --provider asks")
    parser.add_argument("--stop-usd", type=float, default=None,
                        help="with --provider: stop asking once the calls cost this much (list prices)")
    parser.add_argument("--dataset", type=Path, default=None,
                        help="another extraction dataset (JSON of turns) to record, e.g. "
                             "benchmark_data/extraction_long.json; default: the shipped one")
    parser.add_argument("--level", default=None,
                        help="the deep pass's reasoning level (kazma_core.call_bounds.LEVELS); "
                             "default: the product's table")
    args = parser.parse_args(argv)
    if args.limit < 0 or (args.askings is not None and args.askings < 1):
        parser.error("--limit is 0 or more, --askings 1 or more")
    if args.limit and (not args.provider or args.stop_usd is None):
        # It calls a model: a named, priced one under a hard stop (the third
        # review). The install's own configured model is not capped here.
        parser.error("recording calls a model: --provider and --stop-usd are required")

    from kazma_core.env_files import load_env_files

    load_env_files()
    import contextlib
    from unittest import mock

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from longmemeval_facts_pilot import deep_pass_bound

    if args.provider:
        import longmemeval_bench as bench

        if not bench.open_spend_cap(args.stop_usd, [args.model]):
            return 2
    registry = _named_model(args.provider, args.model) if args.provider else None
    named = mock.patch("kazma_core.model_registry.get_model_registry", lambda *a, **k: registry)         if args.provider else contextlib.nullcontext()
    dataset = json.loads(args.dataset.read_text(encoding="utf-8")) if args.dataset else None
    with named, deep_pass_bound(level=args.level):
        recording = record_to(args.out, limit=args.limit, askings=args.askings, dataset=dataset)
    if args.dataset:
        # What the recording is of and how it was asked, in its own header
        # (2026-12: the long-message rows are recorded apart from the rest).
        recording["dataset"] = args.dataset.name
        recording["settings"] = {"provider": args.provider or "configured", "model": args.model or recording["model"],
                                 "askings": recording.get("askings"), "level": args.level or "the product's table"}
        _write(args.out, recording)
    stopped = False
    if args.provider:
        import longmemeval_bench as bench

        bench.say_spend()
        stopped = bench.SPEND.stopped
    replies = sum(len(v) if isinstance(v, list) else 1 for v in recording["replies"].values())
    print(f"{args.out}: {replies} replies from {recording['model']} for {len(recording['replies'])} turns "
          f"(extraction dataset {recording['extraction_version']}); "
          + ("complete" if recording.get("complete") else "not complete: run it again to go on"))
    # A run its stop ended is not finished: said by its exit code too.
    return 3 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
