"""Values set on bge-m3's similarity scale are read on the running model's (2026-12 review).

The Light model's unrelated texts sit at a cosine of about 0.81 where
bge-m3's sit at 0.52. Three values outside recall were set on bge-m3's scale:
a topic shift at a cosine distance of 0.55 or more, an entity merged below an
L2 distance of 0.12, and the roll-ups' project bar floor of 0.65. Measured
with the Light model (``scripts/embedder_compare.py thresholds``,
``docs/plans/EMBEDDER_LIGHT_2026-12.md`` section 7): at bge-m3's values it
never found a topic shift and put 19 weekly summaries into one group; read on
its own scale (one number, ``embedder._SIMILARITY_SCALES``) it behaves as
bge-m3 does. bge-m3's values are unchanged (its scale is 1).

No model is loaded: the vectors are given and the running model is named.
"""

from __future__ import annotations

import ast
import json
import math
import re
import sqlite3
import struct
from pathlib import Path

import pytest
from kazma_core.memory import embedder

REPO = Path(__file__).resolve().parents[1]
LIGHT = "ibm-granite/granite-embedding-97m-multilingual-r2"
BGE = "BAAI/bge-m3"


@pytest.fixture()
def running(monkeypatch):
    """Name the running model: ``running(LIGHT)``."""
    def _set(model: str) -> None:
        monkeypatch.setattr(embedder, "get_embedding_model_name", lambda: model)
    return _set


def _pair(cos: float, dim: int = 8) -> tuple[list[float], list[float]]:
    """Two unit vectors whose cosine is *cos*."""
    a = [1.0] + [0.0] * (dim - 1)
    b = [cos, math.sqrt(max(0.0, 1.0 - cos * cos))] + [0.0] * (dim - 2)
    return a, b


def test_the_scale_is_measured_for_a_model_and_one_for_any_other():
    assert embedder._similarity_scale(BGE) == 1.0
    assert embedder._similarity_scale("intfloat/multilingual-e5-large") == 1.0
    a = embedder._similarity_scale(LIGHT)
    # Its unrelated memories at 0.8133 land on bge-m3's 0.515.
    assert a * 0.8133 + (1 - a) == pytest.approx(0.515, abs=1e-3)
    assert embedder.scaled_cosine_distance(0.55, BGE) == 0.55
    assert embedder.scaled_cosine_distance(0.55, "intfloat/multilingual-e5-large") == 0.55
    # Topic drift's own measured scale (the 7c0449138 review, Low 1): 0.25,
    # not the similarity scale's over-corrected 0.21.
    assert embedder.scaled_cosine_distance(0.55, LIGHT) == pytest.approx(0.2496, abs=1e-3)
    assert embedder.scaled_similarity(0.65, LIGHT) == pytest.approx(0.8653, abs=1e-3)
    assert embedder.scaled_unit_l2(0.12, LIGHT) == pytest.approx(0.0745, abs=1e-3)


THRESHOLDS = REPO / "docs" / "audits" / "evidence" / "embedder_light_2026-12" / "thresholds.json"
REPORT = REPO / "docs" / "plans" / "EMBEDDER_LIGHT_2026-12.md"


def _measured() -> dict:
    data = json.loads(THRESHOLDS.read_text(encoding="utf-8"))
    return data["ibm-granite__granite-embedding-97m-multilingual-r2-thresholds"]


def test_the_drift_scale_is_the_measured_one_and_flags_as_bge_m3_does():
    """The value topic drift reads with the Light model is the distance at
    which it flags as many of the benchmark's message pairs as bge-m3 does at
    0.55; each set then lands within 5 points of bge-m3's. The similarity
    scale's 0.21 flagged 4 to 12 points more (the 7c0449138 review, Low 1)."""
    m = _measured()
    light, bge = m[LIGHT]["drift"], m[BGE]["drift"]
    assert embedder._SIMILARITY_SCALES[LIGHT] == pytest.approx(m["scale"], abs=1e-4)
    assert embedder._DISTANCE_SCALES[LIGHT] == pytest.approx(light["all"]["drift_scale"], abs=1e-4)
    assert embedder.scaled_cosine_distance(0.55, LIGHT) == pytest.approx(light["all"]["fitted"], abs=1e-3)
    sets = [k for k in bge if k != "all"]
    assert len(sets) == 4
    for k in sets:
        assert abs(light[k]["shift_at_fitted"] - bge[k]["shift_at_bge"]) <= 0.05, k
    # The control: the one similarity number was further off.
    assert max(abs(light[k]["shift_on_scale"] - bge[k]["shift_at_bge"]) for k in sets) > 0.10


def test_the_report_s_roll_up_project_is_the_recorded_one():
    """The size of the group holding the half-marathon weeks, and how many
    weeks in it are about something else, are recorded and are what the
    report says (the 7c0449138 review, Low 2: "one project of 14" was not)."""
    m = _measured()
    report = REPORT.read_text(encoding="utf-8")
    cells = {
        (BGE, "all/floor_at_bge"): "11 weeks, all of them training",
        (LIGHT, "all/floor_at_bge"): "14 weeks, 3 of them about something else",
        (LIGHT, "all/floor_on_scale"): "11 weeks, all of them training (at 0.865)",
    }
    for (model, key), words in cells.items():
        r = m[model]["rollups"]
        assert r["training_weeks"] == 11
        size, other = r[key]["training_group_size"], r[key]["training_group_other"]
        said = f"{size} weeks, all of them training" if other == 0 else (
            f"{size} weeks, {other} of them about something else")
        assert words.startswith(said), (model, key, said)
        assert words in report, words
    drift = m[LIGHT]["drift"]
    for label, a, b in (("same", "same_session/en", "same_session/ar"), ("other", "other_session/en", "other_session/ar")):
        pair = f"{round(drift[a]['shift_at_fitted'] * 100)} / {round(drift[b]['shift_at_fitted'] * 100)} %"
        assert pair in report, (label, pair)


def test_a_topic_shift_is_found_on_the_light_model_s_scale(monkeypatch, running):
    from kazma_core.agent import topic_drift

    current = "Let us plan the bakery's spring menu and its prices"
    reference = "Book the dentist appointment for next Tuesday morning"
    a, b = _pair(0.70)  # a distance of 0.30
    vectors = {current: a, reference: b}

    class _Emb:
        def encode(self, text):
            return vectors[text]

        def encode_batch(self, texts):
            return [vectors[t] for t in texts]

    monkeypatch.setattr(embedder, "get_embedder", lambda: _Emb())
    monkeypatch.setattr(topic_drift, "topic_drift_config", lambda: {"enabled": True, "threshold": 0.55})
    running(BGE)  # 0.30 is below bge-m3's 0.55: the same topic
    assert topic_drift.semantic_topic_drift(current, reference) is False
    running(LIGHT)  # on the Light model's drift scale 0.30 is past 0.25: a shift
    assert topic_drift.semantic_topic_drift(current, reference) is True
    # 0.23 is within one topic on the drift scale (0.25); the similarity
    # scale's 0.21 called it a shift (the 7c0449138 review, Low 1).
    a, b = _pair(0.77)
    vectors.update({current: a, reference: b})
    assert topic_drift.semantic_topic_drift(current, reference) is False


def test_an_entity_merge_is_judged_on_the_running_model_s_scale(tmp_path, running):
    from kazma_core.memory import entity_resolution
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    def blob(vec):
        return struct.pack(f"{len(vec)}f", *vec)

    a, b = _pair(1 - 0.1 ** 2 / 2)  # L2 distance 0.10
    for model, action in ((BGE, "auto_merge"), (LIGHT, "create")):
        running(model)
        conn = sqlite3.connect(str(tmp_path / f"{model.replace('/', '_')}.db"))
        conn.row_factory = sqlite3.Row
        ensure_primary_schema(conn)
        first = entity_resolution.resolve_entity(conn, "Aurelia Bridges", tenant_id="default",
                                                 query_vector=blob(a))
        out = entity_resolution.resolve_entity(conn, "Aurelia Bridge Works", tenant_id="default",
                                               query_vector=blob(b),
                                               candidate_vectors={first["canonical_id"]: blob(a)})
        conn.close()
        assert out["action"] == action, (model, out)


def test_the_roll_up_floor_is_read_on_the_running_model_s_scale(running):
    from kazma_core.memory import topic_rollups

    # Three weekly summaries whose pairs reach 0.80: a project at bge-m3's
    # floor (0.65); on the Light model's scale 0.80 is below its floor (0.865).
    vecs = [[1.0, 0.0, 0.0], [0.8, 0.6, 0.0], [0.8, 0.0, 0.6]]
    rows = [{"id": f"w{i}", "embedding": struct.pack("3f", *v), "embedding_model_version": "",
             "period_key": f"2026-W0{i}", "period_start": float(i)} for i, v in enumerate(vecs)]
    running(BGE)
    assert [len(g) for g in topic_rollups._project_groups(rows)] == [3]
    running(LIGHT)
    assert topic_rollups._project_groups(rows) == []


# ── the gate: every bar in a module that works with embeddings, found from the source ──
#
# The 7c0449138 review (Low 3): the gate was a hand-written list of the three
# files, so a new similarity value elsewhere would not be caught. Now the
# source is read: every value between 0 and 1, named like a similarity or
# distance bar, in a module whose words say it works with embeddings, is
# either read on the running model's scale (SCALED, through its helper) or
# kept on bge-m3's with the reason (KEPT). A new one fails until it is one or
# the other.

#: A module that works with embeddings says so in its words.
_VECTOR_WORDS = re.compile(r"(?i)\b(embedder|embedding|embeddings|embed|cosine|vector|vectors|semantic|similarity)\b")
#: A name that reads as a similarity or distance bar.
_BAR_NAME = re.compile(r"(?i)(sim(il|\b|_)|cos(ine)?\b|cos_|dist|l2|threshold|floor|margin|(^|_)bar($|_)"
                       r"|min_score|cutoff)")


def _bars_in(tree: ast.Module) -> set[str]:
    """The names of a module's bars: a module-level constant, a parameter's
    default, or the default of a ``.get("name", value)`` (a setting read)."""
    named: list[tuple[str, object]] = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            named += [(t.id, node.value.value) for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) \
                and isinstance(node.value, ast.Constant):
            named.append((node.target.id, node.value.value))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = node.args
            positional = a.args[len(a.args) - len(a.defaults):]
            named += [(p.arg, d.value) for p, d in zip(positional, a.defaults, strict=True)
                      if isinstance(d, ast.Constant)]
            named += [(p.arg, d.value) for p, d in zip(a.kwonlyargs, a.kw_defaults, strict=True)
                      if isinstance(d, ast.Constant)]
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "get" and len(node.args) == 2 \
                and all(isinstance(x, ast.Constant) for x in node.args):
            named.append((str(node.args[0].value), node.args[1].value))
    return {name for name, value in named
            if type(value) is float and 0.0 < value < 1.0 and _BAR_NAME.search(name)}


def bar_sites(sources: dict[str, str]) -> set[str]:
    """``path:name`` of every bar in the modules of *sources* that work with embeddings."""
    out: set[str] = set()
    for rel, text in sources.items():
        if not _VECTOR_WORDS.search(text):
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        out |= {f"{rel}:{name}" for name in _bars_in(tree)}
    return out


def _product_bars() -> set[str]:
    from tests.test_debt_ratchet import _is_test_path, _tracked

    return bar_sites({f: t for f, t in _tracked(["*.py"]).items()
                      if f.startswith("kazma-") and not _is_test_path(f)})


#: Read on the running model's scale, and the helper that reads it there.
SCALED = {
    "kazma-core/kazma_core/agent/topic_drift.py:_DEFAULT_THRESHOLD": "scaled_cosine_distance",
    "kazma-core/kazma_core/memory/entity_resolution.py:entity_vector_merge_threshold": "scaled_unit_l2",
    "kazma-core/kazma_core/memory/topic_rollups.py:PROJECT_BAR_FLOOR": "scaled_similarity",
}

_SECTION_7 = "stays on bge-m3's scale, not measured with the Light model (the report's section 7 says so)"
#: Kept as it is, and why. ``path:*`` keeps every bar of that module.
KEPT = {
    "kazma-core/kazma_core/memory/recall.py:*": (
        "recall's own floors are measured as they are: they make the report's headline numbers, and "
        "moving them per model needs the floor sweep held to bge-m3's unrelated rate"),
    "kazma-core/kazma_core/stores/knowledge_index.py:_EVIDENCE_FLOOR": f"the Knowledge index's evidence floor {_SECTION_7}",
    "kazma-core/kazma_core/stores/knowledge_index.py:_WORDS_ONLY_FLOOR": (
        "the floor of a words-only search, when meaning search is off: no embedding is compared"),
    "kazma-core/kazma_core/swarm/semantic_router.py:MATCH_FLOOR": f"the swarm router's match floor {_SECTION_7}",
    "kazma-core/kazma_core/documents/arabic.py:threshold": (
        "the share of right-to-left letters that makes a text read right to left, not a similarity"),
    "kazma-core/kazma_core/memory/belief_extractor.py:_CONSERVATIVE_CONF_THRESHOLD": (
        "the extracting model's own confidence in a fact, below which a careful pass drops it; not a similarity"),
}


def _declared(site: str) -> bool:
    return site in SCALED or site in KEPT or f"{site.split(':', 1)[0]}:*" in KEPT


def test_every_bar_in_a_module_with_embeddings_is_read_on_the_model_s_scale_or_kept_with_a_reason():
    undeclared = sorted(s for s in _product_bars() if not _declared(s))
    assert not undeclared, (
        "These values look like similarity or distance bars in modules that work with embeddings. A value "
        "set on bge-m3's scale means something else on another model's (the Light model's unrelated "
        "texts sit at 0.81 where bge-m3's sit at 0.52). Read it through embedder.scaled_similarity / "
        "scaled_cosine_distance / scaled_unit_l2 and add it to SCALED, or add it to KEPT with the reason:"
        "\n  " + "\n  ".join(undeclared))


def test_no_declaration_is_stale():
    found = _product_bars()
    files = {s.split(":", 1)[0] for s in found}
    stale = sorted([s for s in [*SCALED, *KEPT] if not s.endswith(":*") and s not in found]
                   + [s for s in KEPT if s.endswith(":*") and s.split(":", 1)[0] not in files])
    assert not stale, f"Not found in the source any more; remove them: {stale}"


def test_every_reason_says_something():
    thin = [k for k, why in KEPT.items() if len(re.findall(r"\w+", why)) < 8]
    assert not thin, thin


def reads_through(source: str, helper: str) -> bool:
    """Whether *source* calls *helper* (a planted source without it is the control)."""
    return any(isinstance(n, ast.Call) and (getattr(n.func, "id", None) == helper
                                            or getattr(n.func, "attr", None) == helper)
               for n in ast.walk(ast.parse(source)))


def test_every_scaled_bar_s_module_reads_it_through_its_helper():
    for site, helper in SCALED.items():
        rel = site.split(":", 1)[0]
        assert reads_through((REPO / rel).read_text(encoding="utf-8"), helper), (site, helper)


def test_negative_control_the_detector_finds_a_planted_bar():
    planted = {
        "kazma-core/kazma_core/memory/planted.py": (
            "from kazma_core.memory.embedder import get_embedder\n"
            "MATCH_BAR = 0.7\n"
            "TIMEOUT_S = 0.5\n"
            "def dedupe(texts, *, min_similarity=0.4, limit=0.9):\n"
            "    sim = 0.99\n"
            "    return cfg.get('near_duplicate_threshold', 0.92)\n"),
        # The same bar in a module that never speaks of embeddings is not one.
        "kazma-core/kazma_core/other.py": "RETRY_THRESHOLD = 0.7\n",
    }
    found = bar_sites(planted)
    assert found == {"kazma-core/kazma_core/memory/planted.py:MATCH_BAR",
                     "kazma-core/kazma_core/memory/planted.py:min_similarity",
                     "kazma-core/kazma_core/memory/planted.py:near_duplicate_threshold"}
    assert not any(_declared(s) for s in found)


def test_negative_control_a_threshold_read_as_it_is_is_found():
    old = "threshold = float(cfg['threshold'])\nif dist >= threshold:\n    pass\n"
    assert not reads_through(old, "scaled_cosine_distance")
    assert reads_through("threshold = scaled_cosine_distance(threshold)\n", "scaled_cosine_distance")
