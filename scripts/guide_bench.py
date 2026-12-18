"""The Kazma Guide's routing benchmark: record it, run it, tune it, look at the sealed set.

  python scripts/guide_bench.py vectors --model standard          # record real vectors for CI (loads the model)
  python scripts/guide_bench.py vectors --model light --local-path DIR   # ... from a local copy of the pinned model
  python scripts/guide_bench.py run [--model standard|light] [--json]   # score from the recorded vectors
  python scripts/guide_bench.py sweep --model standard [--record "why"] # choose E and M on the tuning half
  python scripts/guide_bench.py sealed --model standard --look "why" [--decided] [--local-path DIR]
  python scripts/guide_bench.py gate                               # what release.suggestions_on says now

The router is ``kazma_core.guide.router`` as the product runs it (topic
scores, background, evidence and margin, ``topics.THRESHOLDS``). The
examples are ``kazma_core/guide/examples.json``; the development set
(``tests/fixtures/guide/second_set.json``) is Phase 0's 200 prompts and
developer-written questions, each labelled with its topic or null (not a
Help topic). It is split in two halves by scenario and style: ``sweep``
chooses each model's thresholds on the tuning half and judges them on the
other, and ``--record`` keeps the choice, its reason and both halves'
numbers in ``tests/fixtures/guide/thresholds.json``
(``tests/test_guide_router.py`` holds ``topics.THRESHOLDS`` and the replayed
numbers to it). A choice is robust: its four neighbours on the grid meet
the same constraints.

``vectors`` records every example's and development question's vector with
the real model, int8 per vector with its scale (``memory.benchmark``'s
recording), into ``tests/fixtures/guide/vectors-<model>.npz`` with a
provenance file beside it. A text the recording does not hold fails a run:
it is never guessed. It runs on this machine's CPU, below normal priority,
four threads at most; it downloads nothing (``HF_HUB_OFFLINE``).

``sealed --look`` is the only thing that scores the held-out questions
(``tests/fixtures/guide/sealed_questions.json``), with the real model:
their vectors go to ``sealed_vectors-<model>.npz``, the look (date, commit,
the sealed file's hash, the routing digest, the model and revision, each
style's counts with Wilson intervals, the confusions) is appended to
``kazma_core/guide/looks.json``. ``--decided`` makes it a release decision
and spends the set: another decision needs new questions.

Reads no install: no ``.env``, no settings, no database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
for _pkg in ("kazma-core",):
    _p = str(REPO / _pkg)
    if _p not in sys.path:
        sys.path.insert(0, _p)  # this checkout's package, whatever is installed

FIXTURES = REPO / "tests" / "fixtures" / "guide"
SECOND_SET = FIXTURES / "second_set.json"
SEALED = FIXTURES / "sealed_questions.json"
CHOICES = FIXTURES / "thresholds.json"
MODELS = {"standard": "BAAI/bge-m3", "light": "ibm-granite/granite-embedding-97m-multilingual-r2"}

#: The sweep's grid, per model: (evidence values, margin values). Light's
#: cosines sit in a narrower, higher band than bge-m3's (Phase 0: best scores
#: 0.81-0.96 against 0.53-0.91), so its steps are finer.
GRIDS = {
    "standard": ([round(0.0025 * i, 4) for i in range(0, 81)], [round(0.0025 * i, 4) for i in range(0, 41)]),
    "light": ([round(0.00125 * i, 5) for i in range(0, 81)], [round(0.00125 * i, 5) for i in range(0, 41)]),
}


def set_problems() -> list[str]:
    """What is wrong with the examples (too few in a style, a text equal to
    a development or sealed question): a recording, a sweep or a look of a
    catalog that is not whole measures nothing worth keeping."""
    from kazma_core.guide.topics import TOPICS, example_problems, examples

    others = [q["text"] for q in load_second_set()]
    others += [q["text"] for q in json.loads(SEALED.read_text(encoding="utf-8")).get("questions") or []]
    return example_problems(TOPICS, examples(), others=others)


def catalog_problems_here() -> list[str]:
    """The catalog validator against what a script can read without the web
    app (the words in both languages, the checks, docs ids, alerts, parts)."""
    from kazma_core.atomic_files import read_shared_text
    from kazma_core.guide.checks import CHECKS
    from kazma_core.guide.topics import TOPICS, CatalogSources, catalog_problems
    from kazma_core.install_components import COMPONENTS
    from kazma_core.observability.alert_catalog import CATALOG

    sys.path.insert(0, str(REPO / "kazma-ui"))
    from kazma_ui.i18n.catalog import merged

    pages = json.loads(read_shared_text(REPO / "docs" / "website-pages.json"))["pages"]
    sources = CatalogSources(translations=merged(), checks={n: s.codes for n, s in CHECKS.items()},
                             docs={p["site"] for p in pages if p.get("site")}, alerts={e.key for e in CATALOG},
                             parts=[c.id for c in COMPONENTS])
    return catalog_problems(TOPICS, sources)


def _refuse_if_not_whole() -> int:
    problems = set_problems()
    if problems:
        print("the examples are not whole: " + "; ".join(problems[:10]), file=sys.stderr)
        return 2
    return 0


def vectors_path(name: str) -> Path:
    return FIXTURES / f"vectors-{name}.npz"


def load_second_set(path: Path = SECOND_SET) -> list[dict[str, Any]]:
    return list(json.loads(path.read_text(encoding="utf-8"))["questions"])


def half(question: dict[str, Any]) -> str:
    """``tune`` or ``judge``: Phase 0's prompts alternate by scenario and
    style, so each half has every style and most topics; the developer's
    questions alternate by number."""
    from kazma_core.guide.topics import STYLES

    qid = str(question["id"])
    if qid.startswith("p"):
        scenario = int(qid[1:3])
        return "tune" if (scenario + STYLES.index(question["style"])) % 2 == 0 else "judge"
    return "tune" if int(qid[1:]) % 2 == 0 else "judge"


# ── routing over recorded vectors ─────────────────────────────────────────


def example_vectors(embedder: Any, rows: list[dict[str, str]] | None = None) -> Any:
    """The topics' examples as the product keeps them (``router.ExampleSet``),
    from *embedder*."""
    from kazma_core.guide.router import ExampleSet
    from kazma_core.guide.topics import examples

    out: dict[str, list[list[float]]] = {}
    for row in rows if rows is not None else examples():
        out.setdefault(row["topic"], []).append(embedder.encode(row["text"]))
    return ExampleSet(out)


def outcome(question: dict[str, Any], decision: Any) -> dict[str, Any]:
    """How one decision scores against its label."""
    from kazma_core.guide.topics import VAGUE

    expected = question.get("topic")
    in_scope = bool(expected) and expected != VAGUE
    answered = decision.kind == "answer"
    offered = decision.topic if answered else (decision.choices if decision.kind == "choose" else ())
    return {
        "id": question["id"], "style": question["style"], "expected": expected, "in_scope": in_scope,
        "kind": decision.kind, "got": decision.topic or ",".join(decision.choices) or decision.reason,
        "best": decision.best, "evidence": decision.evidence, "margin": decision.margin,
        "right": in_scope and (decision.topic == expected if answered else expected in offered),
        "top1": in_scope and decision.best == expected,
        "wrong": answered and decision.topic != expected,
        "direct": in_scope and answered and decision.topic == expected,
        "abstained": not in_scope and not answered,
        "menu": not in_scope and decision.kind == "menu",
    }


def route_all(embedder: Any, questions: list[dict[str, Any]], thresholds: Any,
              vectors: Any = None) -> list[dict[str, Any]]:
    from kazma_core.guide.router import decide, topic_scores

    vectors = vectors or example_vectors(embedder)
    return [outcome(q, decide(topic_scores(embedder.encode(q["text"]), vectors), thresholds)) for q in questions]


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Per style: right (answered or among the choices), top-1, confidently
    wrong (of the in-scope), vague or off-topic left without a confident
    answer; and the confusions."""
    from kazma_core.guide.release import wilson
    from kazma_core.guide.topics import STYLES

    out: dict[str, Any] = {"styles": {}}
    for style in STYLES:
        mine = [r for r in rows if r["style"] == style]
        scope = [r for r in mine if r["in_scope"]]
        off = [r for r in mine if not r["in_scope"]]
        right = sum(r["right"] for r in scope)
        out["styles"][style] = {
            "in_scope": len(scope), "right": right, "top1": sum(r["top1"] for r in scope),
            "wrong": sum(r["wrong"] for r in scope), "answered": sum(r["kind"] == "answer" for r in scope),
            "direct": sum(r["direct"] for r in scope),
            "off": len(off), "abstained": sum(r["abstained"] for r in off), "menu": sum(r["menu"] for r in off),
            "right_ci": [round(x, 4) for x in wilson(right, len(scope))],
        }
    confused = Counter((r["expected"] or "-", r["got"]) for r in rows
                       if (r["in_scope"] and not r["right"]) or (not r["in_scope"] and not r["abstained"]))
    out["confusions"] = [{"expected": e, "got": g, "count": n} for (e, g), n in confused.most_common(15)]
    return out


def leave_one_out(embedder: Any) -> dict[str, Any]:
    """Each example routed against the others alone: the nearest topic's
    accuracy (no thresholds), by style. Cosines as the router takes them
    (unit vectors, one dot product each)."""
    from kazma_core.guide.topics import STYLES, examples
    from kazma_core.memory.meaning_match import dot, norm

    rows = list(examples())
    units = []
    for r in rows:
        vec = embedder.encode(r["text"])
        length = norm(vec)
        units.append((r["topic"], r["text"], [x / length for x in vec]))
    hits: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    misses = []
    for r, (_tp, _text, mine) in zip(rows, units):
        scores: dict[str, float] = {}
        for tp, text, unit in units:
            if text != r["text"]:
                c = dot(mine, unit)
                if c > scores.get(tp, -2.0):
                    scores[tp] = c
        best = max(scores, key=scores.__getitem__)
        totals[r["style"]] += 1
        hits[r["style"]] += best == r["topic"]
        if best != r["topic"]:
            misses.append({"topic": r["topic"], "got": best, "style": r["style"]})
    return {"styles": {s: {"examples": totals[s], "nearest_right": hits[s]} for s in STYLES},
            "misses": misses}


def _rates(summary: dict[str, Any]) -> dict[str, dict[str, float]]:
    """Each style's rates, and ``all`` (every style pooled)."""
    rows = dict(summary["styles"])
    rows["all"] = {k: sum(r[k] for r in summary["styles"].values())
                   for k in ("in_scope", "right", "wrong", "off", "abstained", "answered", "direct", "menu")}
    out = {}
    for style, row in rows.items():
        out[style] = {"right": row["right"] / row["in_scope"] if row["in_scope"] else 0.0,
                      "wrong": row["wrong"] / row["in_scope"] if row["in_scope"] else 0.0,
                      "abstain": row["abstained"] / row["off"] if row["off"] else 1.0,
                      "answered": row["answered"] / row["in_scope"] if row["in_scope"] else 0.0,
                      "useful": row["direct"] + row["menu"]}
    return out


def _replay(name: str) -> Any:
    from kazma_core.memory.benchmark import ReplayEmbedder

    path = vectors_path(name)
    if not path.is_file():
        raise SystemExit(f"{path} is missing: record it with `python scripts/guide_bench.py vectors --model {name}`")
    return ReplayEmbedder(path)


# ── the sweep ─────────────────────────────────────────────────────────────


def _feasible(rates: dict[str, dict[str, float]]) -> bool:
    """Confidently wrong and vague or off-topic answered within the targets,
    every style pooled: a half of the development set holds about twenty
    in-scope questions a style, where one wrong answer is 5% -- a per-style
    constraint there is noise. The sealed look holds each style to them."""
    from kazma_core.guide.release import TARGETS

    pooled = rates["all"]
    return pooled["wrong"] <= TARGETS["en"]["wrong"] + 1e-9 and pooled["abstain"] >= TARGETS["en"]["abstain"] - 1e-9


def _slack(rates: dict[str, dict[str, float]]) -> float:
    from kazma_core.guide.release import TARGETS

    return min(r["right"] - TARGETS[s]["right"] for s, r in rates.items() if s in TARGETS)


def sweep(name: str, *, tune: list[dict[str, Any]], judge: list[dict[str, Any]]) -> dict[str, Any]:
    """Each grid point scored on the tuning half; the choice: feasible
    (confidently wrong and vague or off-topic answered within the targets,
    pooled: :func:`_feasible`), robust (its four neighbours feasible too),
    every style at its right-topic target if any point is, then the most
    questions settled without a choice, then the smallest values. Judged
    on the other half."""
    from kazma_core.guide.router import decide, topic_scores
    from kazma_core.guide.topics import Thresholds

    embedder = _replay(name)
    vectors = example_vectors(embedder)
    scored = {q["id"]: topic_scores(embedder.encode(q["text"]), vectors) for q in tune + judge}
    es, ms = GRIDS[name]

    def score(questions: list[dict[str, Any]], e: float, m: float) -> dict[str, Any]:
        th = Thresholds(e, m)
        return summarize([outcome(q, decide(scored[q["id"]], th)) for q in questions])

    table: dict[tuple[int, int], dict[str, Any]] = {}
    for i, e in enumerate(es):
        for j, m in enumerate(ms):
            rates = _rates(score(tune, e, m))
            table[(i, j)] = {"e": e, "m": m, "rates": rates, "feasible": _feasible(rates)}

    def robust(i: int, j: int) -> bool:
        return all(table.get((i + di, j + dj), {"feasible": True})["feasible"]
                   for di, dj in ((-1, 0), (1, 0), (0, -1), (0, 1)))

    candidates = [(k, v) for k, v in table.items() if v["feasible"] and robust(*k)]
    reason = "feasible and robust on the tuning half"
    if not candidates:
        candidates = [(k, v) for k, v in table.items() if v["feasible"]]
        reason = "feasible on the tuning half, but no point is robust (a neighbour breaks a constraint)"
    if not candidates:
        def violation(v: dict[str, Any]) -> float:
            from kazma_core.guide.release import TARGETS

            pooled = v["rates"]["all"]
            return (max(0.0, pooled["wrong"] - TARGETS["en"]["wrong"])
                    + max(0.0, TARGETS["en"]["abstain"] - pooled["abstain"]))
        best_v = min(violation(v) for v in table.values())
        candidates = [(k, v) for k, v in table.items() if violation(v) <= best_v + 1e-12]
        reason = "NO point meets the wrong-answer and off-topic targets on the tuning half (pooled): least violation"

    def key(item: tuple[tuple[int, int], dict[str, Any]]) -> tuple:
        # Every style at its right-topic target first (else the nearest);
        # then the most questions settled without a choice: in-scope ones
        # answered right, off-topic ones sent to the menu (a choice offered
        # for "tell me a joke" counts as no confident answer, but helps no
        # one); then the smallest values.
        _k, v = item
        slack = _slack(v["rates"])
        return (-(min(slack, 0.0)), -v["rates"]["all"]["useful"], v["e"], v["m"])

    (i, j), chosen = sorted(candidates, key=key)[0]
    return {"model": MODELS[name], "evidence": chosen["e"], "margin": chosen["m"], "how": reason,
            "tuning": score(tune, chosen["e"], chosen["m"]), "judging": score(judge, chosen["e"], chosen["m"]),
            "feasible_points": sum(v["feasible"] for v in table.values()), "grid_points": len(table)}


# ── recording real vectors ────────────────────────────────────────────────


class _PathEmbedder:
    """The pinned model loaded from a local copy of its files (no hub)."""

    def __init__(self, path: Path, model: str) -> None:
        from sentence_transformers import SentenceTransformer

        light = model == MODELS["light"]
        kwargs = {"model_kwargs": {"dtype": "float32"}} if light else {}
        self.model_name = model
        # A folder of the pinned model's files: no hub, so no branch to
        # follow (revision None, said for tests/test_embedding_model_pinned.py).
        self._model = SentenceTransformer(str(path), revision=None, local_files_only=True, **kwargs)
        self.dim = int(self._model.get_sentence_embedding_dimension() or 0)

    def encode(self, text: str) -> list[float]:
        return self._model.encode(text, convert_to_numpy=False).tolist()


def _real_embedder(name: str, local_path: str | None) -> Any:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    _be_gentle()
    if local_path:
        return _PathEmbedder(Path(local_path), MODELS[name])
    from kazma_core.memory.embedder import DEFAULT_DIM, LIGHT_DIM, LocalSentenceTransformerEmbedder

    return LocalSentenceTransformerEmbedder(MODELS[name], DEFAULT_DIM if name == "standard" else LIGHT_DIM,
                                            allow_download=False)


def _be_gentle() -> None:
    """Below-normal priority and at most four threads: a live Kazma may run
    on this machine (two embedding runs at torch's default once starved it)."""
    try:
        import psutil

        if os.name == "nt":
            psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        else:
            psutil.Process().nice(10)
    except (ImportError, OSError, AttributeError):
        pass  # not lowered: the thread cap below still holds
    try:
        import torch
    except ImportError:
        return
    torch.set_num_threads(max(1, min(4, (os.cpu_count() or 2) // 4)))


def _revision(name: str) -> str:
    from kazma_core.memory import embedder as emb

    return emb.DEFAULT_MODEL_REVISION if name == "standard" else emb.LIGHT_MODEL_REVISION


def _commit() -> str:
    done = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=REPO, capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else ""


def _record(embedder: Any, texts: list[str], path: Path, name: str, source: str) -> dict[str, Any]:
    from kazma_core.memory.benchmark import RecordingEmbedder

    recorder = RecordingEmbedder(embedder)
    single = []
    for text in texts:
        began = time.perf_counter()
        recorder.encode(text)
        single.append((time.perf_counter() - began) * 1000)
    recorder.save(path, model=MODELS[name])
    warm = sorted(single[5:]) or sorted(single)
    meta = {"model": MODELS[name], "revision": _revision(name), "source": source, "texts": len(recorder.seen),
            "recorded": datetime.now(UTC).strftime("%Y-%m-%d"), "commit": _commit(),
            "one_question_ms": {"p50": round(warm[len(warm) // 2], 1),
                                "p95": round(warm[min(len(warm) - 1, int(len(warm) * 0.95))], 1)}}
    path.with_suffix(".json").write_bytes((json.dumps(meta, indent=1) + "\n").encode("utf-8"))
    return meta


def _cmd_vectors(name: str, local_path: str | None) -> int:
    from kazma_core.guide.topics import examples

    if _refuse_if_not_whole():
        return 2
    embedder = _real_embedder(name, local_path)
    texts = sorted({r["text"] for r in examples()} | {q["text"] for q in load_second_set()})
    FIXTURES.mkdir(parents=True, exist_ok=True)
    source = f"local copy {Path(local_path).name}" if local_path else "Hugging Face cache (offline)"
    meta = _record(embedder, texts, vectors_path(name), name, source)
    print(f"{vectors_path(name)}: {meta['texts']} vectors from {meta['model']}@{meta['revision'][:8]} ({source}); "
          f"one question {meta['one_question_ms']['p50']} ms (p50), {meta['one_question_ms']['p95']} ms (p95)")
    return 0


# ── commands ─────────────────────────────────────────────────────────────


def _cmd_run(names: list[str], as_json: bool) -> int:
    from kazma_core.guide.topics import THRESHOLDS

    report: dict[str, Any] = {}
    questions = load_second_set()
    for name in names:
        embedder = _replay(name)
        model = MODELS[name]
        entry: dict[str, Any] = {"leave_one_out": leave_one_out(embedder)}
        if model in THRESHOLDS:
            rows = route_all(embedder, questions, THRESHOLDS[model])
            entry["all"] = summarize(rows)
            entry["judging_half"] = summarize([r for r, q in zip(rows, questions) if half(q) == "judge"])
        report[name] = entry
    if as_json:
        print(json.dumps(report, ensure_ascii=True, indent=1))  # any console encoding reads ASCII
        return 0
    for name, entry in report.items():
        loo = entry["leave_one_out"]["styles"]
        print(f"{name}: examples, nearest of the others: "
              + ", ".join(f"{s} {v['nearest_right']}/{v['examples']}" for s, v in loo.items()))
        for part in ("all", "judging_half"):
            if part in entry:
                _print_summary(f"  {part}", entry[part])
    return 0


def _print_summary(label: str, summary: dict[str, Any]) -> None:
    print(label)
    for style, row in summary["styles"].items():
        print(f"    {style:<7} right {row['right']}/{row['in_scope']} (answered right {row['direct']}, top-1 "
              f"{row['top1']}), confidently wrong {row['wrong']}; vague or off-topic left unanswered "
              f"{row['abstained']}/{row['off']} (to the menu {row['menu']})")
    for c in summary["confusions"][:8]:
        print(f"      {c['expected']} -> {c['got']} x{c['count']}")


def _cmd_sweep(name: str, record: str | None) -> int:
    if _refuse_if_not_whole():
        return 2
    questions = load_second_set()
    tune = [q for q in questions if half(q) == "tune"]
    judge = [q for q in questions if half(q) == "judge"]
    found = sweep(name, tune=tune, judge=judge)
    print(f"{name}: E={found['evidence']} M={found['margin']} ({found['how']}; "
          f"{found['feasible_points']} of {found['grid_points']} grid points feasible)")
    _print_summary("  tuning half", found["tuning"])
    _print_summary("  judging half", found["judging"])
    if record:
        from kazma_core.guide.topics import EXAMPLES_PATH, ROUTER_VERSION, examples

        data = json.loads(CHOICES.read_text(encoding="utf-8")) if CHOICES.is_file() else {"version": 1, "choices": []}
        data["choices"].append({
            "model": found["model"], "evidence": found["evidence"], "margin": found["margin"], "why": record,
            "how": found["how"], "date": datetime.now(UTC).strftime("%Y-%m-%d"), "commit": _commit(),
            "router_version": ROUTER_VERSION, "examples": len(examples()),
            "second_set_sha256": hashlib.sha256(SECOND_SET.read_bytes()).hexdigest(),
            "examples_sha256": hashlib.sha256(EXAMPLES_PATH.read_bytes()).hexdigest(),
            "tuning": found["tuning"], "judging": found["judging"],
        })
        CHOICES.write_bytes((json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
        print(f"recorded in {CHOICES}. In kazma_core/guide/topics.py THRESHOLDS: "
              f"{found['model']!r}: Thresholds({found['evidence']}, {found['margin']}, \"{record}\")")
    return 0


def _cmd_sealed(name: str, look: str, decided: bool, local_path: str | None) -> int:
    from kazma_core.guide.release import LOOKS_PATH, routing_digest, sealed_problems, wilson
    from kazma_core.guide.router import decide, topic_scores
    from kazma_core.guide.topics import THRESHOLDS, TOPICS, examples

    data = json.loads(SEALED.read_text(encoding="utf-8"))
    questions = list(data.get("questions") or [])
    problems = sealed_problems(data, examples(), load_second_set(), [t.id for t in TOPICS])
    problems += set_problems() + catalog_problems_here()
    if not questions or problems:
        print("the sealed set cannot be looked at: " + ("; ".join(problems) or "no questions written yet"),
              file=sys.stderr)
        return 2
    model = MODELS[name]
    if model not in THRESHOLDS:
        print(f"{model} has no thresholds: run sweep --record first", file=sys.stderr)
        return 2
    sealed_hash = hashlib.sha256(SEALED.read_bytes()).hexdigest()
    looks = json.loads(LOOKS_PATH.read_text(encoding="utf-8"))
    if any(row.get("decided") and row.get("sealed_sha256") == sealed_hash and row.get("model") == model
           for row in looks["looks"]):
        print("a decided look already spent this sealed set for this model: write new questions", file=sys.stderr)
        return 2
    embedder = _real_embedder(name, local_path)
    from kazma_core.memory.benchmark import RecordingEmbedder

    recorder = RecordingEmbedder(embedder)
    vectors = example_vectors(recorder)
    rows = [outcome(q, decide(topic_scores(recorder.encode(q["text"]), vectors), THRESHOLDS[model]))
            for q in questions]
    recorder.save(FIXTURES / f"sealed_vectors-{name}.npz", model=model)
    near = []
    for q in questions:
        scores = topic_scores(recorder.encode(q["text"]), vectors)
        top = max(scores, key=scores.__getitem__)
        if scores[top] >= 0.97:  # the question nearly repeats an example
            near.append({"id": q["id"], "cosine": round(scores[top], 4), "topic": top})
    summary = summarize(rows)
    for row in summary["styles"].values():
        row["abstained_ci"] = [round(x, 4) for x in wilson(row["abstained"], row["off"])]
    entry = {"date": datetime.now(UTC).strftime("%Y-%m-%d"), "commit": _commit(), "reason": look,
             "decided": decided, "sealed_sha256": sealed_hash, "routing_digest": routing_digest(),
             "model": model, "revision": _revision(name), "styles": summary["styles"],
             "confusions": summary["confusions"], "near_duplicates": near}
    from kazma_core.guide.release import look_shape_problems

    malformed = look_shape_problems(entry)
    if malformed:  # a look the release gate could not read: never recorded
        print("the look is not whole: " + "; ".join(malformed), file=sys.stderr)
        return 2
    looks["looks"].append(entry)
    LOOKS_PATH.write_bytes((json.dumps(looks, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    from kazma_core.guide.release import look_problems

    missed = look_problems(entry)
    _print_summary(f"{name}: sealed look ({'decided' if decided else 'not decided'})", summary)
    print("passed every target" if not missed else "missed: " + "; ".join(missed))
    return 0


def _cmd_gate() -> int:
    from kazma_core.guide.release import routing_digest, suggestions_on

    problems = set_problems() + catalog_problems_here()
    print(f"routing digest {routing_digest()[:16]}; catalog "
          + ("whole" if not problems else f"NOT whole: {'; '.join(problems[:10])}"))
    for name, model in MODELS.items():
        print(f"  {name:<8} {model}: suggestions {'ON' if suggestions_on(model) else 'off (menu)'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    vec = sub.add_parser("vectors", help="record the real model's vectors (loads it)")
    vec.add_argument("--model", choices=sorted(MODELS), required=True)
    vec.add_argument("--local-path", help="a local folder holding the pinned model's files (no hub)")
    run = sub.add_parser("run", help="score from the recorded vectors")
    run.add_argument("--model", choices=sorted(MODELS), action="append")
    run.add_argument("--json", action="store_true")
    sw = sub.add_parser("sweep", help="choose E and M on the tuning half, judge on the other")
    sw.add_argument("--model", choices=sorted(MODELS), required=True)
    sw.add_argument("--record", metavar="WHY", help="keep the choice in tests/fixtures/guide/thresholds.json")
    sealed = sub.add_parser("sealed", help="score the held-out questions with the real model")
    sealed.add_argument("--model", choices=sorted(MODELS), required=True)
    sealed.add_argument("--look", metavar="WHY", required=True)
    sealed.add_argument("--decided", action="store_true", help="a release decision: spends the set")
    sealed.add_argument("--local-path")
    sub.add_parser("gate", help="whether suggestions are on for each model now")
    args = parser.parse_args(argv)
    if args.cmd == "vectors":
        return _cmd_vectors(args.model, args.local_path)
    if args.cmd == "run":
        return _cmd_run(args.model or sorted(MODELS), args.json)
    if args.cmd == "sweep":
        return _cmd_sweep(args.model, args.record)
    if args.cmd == "sealed":
        return _cmd_sealed(args.model, args.look, args.decided, args.local_path)
    return _cmd_gate()


if __name__ == "__main__":
    sys.exit(main())
