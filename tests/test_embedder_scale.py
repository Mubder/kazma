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
import math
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


def test_the_scale_is_one_number_a_model_measured_one_for_any_other():
    assert embedder._similarity_scale(BGE) == 1.0
    assert embedder._similarity_scale("intfloat/multilingual-e5-large") == 1.0
    a = embedder._similarity_scale(LIGHT)
    # Its unrelated memories at 0.8133 land on bge-m3's 0.515.
    assert a * 0.8133 + (1 - a) == pytest.approx(0.515, abs=1e-3)
    assert embedder.scaled_cosine_distance(0.55, BGE) == 0.55
    assert embedder.scaled_cosine_distance(0.55, LIGHT) == pytest.approx(0.2117, abs=1e-3)
    assert embedder.scaled_similarity(0.65, LIGHT) == pytest.approx(0.8653, abs=1e-3)
    assert embedder.scaled_unit_l2(0.12, LIGHT) == pytest.approx(0.0745, abs=1e-3)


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
    running(LIGHT)  # on the Light model's scale 0.30 is past 0.21: a shift
    assert topic_drift.semantic_topic_drift(current, reference) is True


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


# ── the gate: each value set on bge-m3's scale is read through the scale ──

#: Where a similarity value set on bge-m3's scale is compared outside recall
#: (the 2026-12 review's three), and the helper that reads it on the running
#: model's scale. Recall's own values, the Knowledge index's floors and the
#: swarm router's margin are bge-m3's still: the report's section 7 names them.
SCALED = {
    "kazma-core/kazma_core/agent/topic_drift.py": "scaled_cosine_distance",
    "kazma-core/kazma_core/memory/entity_resolution.py": "scaled_unit_l2",
    "kazma-core/kazma_core/memory/topic_rollups.py": "scaled_similarity",
}


def reads_through(source: str, helper: str) -> bool:
    """Whether *source* calls *helper* (a planted source without it is the control)."""
    return any(isinstance(n, ast.Call) and (getattr(n.func, "id", None) == helper
                                            or getattr(n.func, "attr", None) == helper)
               for n in ast.walk(ast.parse(source)))


def test_every_value_set_on_bge_m3_s_scale_is_read_on_the_running_model_s():
    for rel, helper in SCALED.items():
        assert reads_through((REPO / rel).read_text(encoding="utf-8"), helper), (rel, helper)


def test_negative_control_a_threshold_read_as_it_is_is_found():
    old = "threshold = float(cfg['threshold'])\nif dist >= threshold:\n    pass\n"
    assert not reads_through(old, "scaled_cosine_distance")
    assert reads_through("threshold = scaled_cosine_distance(threshold)\n", "scaled_cosine_distance")
