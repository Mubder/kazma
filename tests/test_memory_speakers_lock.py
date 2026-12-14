"""The speakers ratchet's rebaseline measures the old questions first (the
stage 2 review's M1, 2026-12-02).

Speakers set v2 added cases (finding 24's case, q38 and q39) and was locked
with ``--rebaseline``, which resets the speakers part. Its new averages hid a
drop on an old question: with the name left out of every turn's meaning,
q29 ("متى عيد ميلاد ليلى؟") fell from precision 1.0 to 0.667 on v1's own
cases, and the new q39 scoring 1.0 kept ``lang:ar.precision`` above its old
value. Now the case set records what each version added (``added``), and a
rebaseline first measures the old lock's version on its own cases
(``benchmark.speakers_as_of``); a score below the old lock refuses it.
Recorded vectors, no model.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
V5_VECTORS = REPO / "tests" / "fixtures" / "memory_bench" / "vectors.npz"
SPEAKER_VECTORS = REPO / "tests" / "fixtures" / "memory_bench" / "speakers_vectors.npz"
#: The speakers lock of version 1, as 4526ef22c held it (base code on v1's
#: cases gives exactly these).
V1_LOCK: dict[str, Any] = {"version": 1, "scores": {
    "overall.hit_rate": 1.0, "overall.fact_hit_rate": 0.9677, "overall.mrr": 0.9688, "overall.precision": 0.6125,
    "lang:ar.hit_rate": 1.0, "lang:ar.fact_hit_rate": 1.0, "lang:ar.mrr": 1.0, "lang:ar.precision": 0.6148,
    "lang:en.hit_rate": 1.0, "lang:en.fact_hit_rate": 1.0, "lang:en.mrr": 0.9688, "lang:en.precision": 0.5771,
    "lang:mixed.hit_rate": 1.0, "lang:mixed.fact_hit_rate": 0.8571, "lang:mixed.mrr": 0.9286,
    "lang:mixed.precision": 0.6905, "category:other.hit_rate": 1.0, "category:other.fact_hit_rate": 0.8333,
    "category:other.mrr": 0.9167, "category:other.precision": 0.6667, "category:self.hit_rate": 1.0,
    "category:self.fact_hit_rate": 1.0, "category:self.mrr": 1.0, "category:self.precision": 0.5696,
    "category:self_none.hit_rate": 1.0, "category:shared.hit_rate": 1.0, "category:shared.fact_hit_rate": 1.0,
    "category:shared.mrr": 0.8333, "category:shared.precision": 0.8333, "overall.misattributed": 0.0}}


@pytest.fixture()
def bench():
    spec = importlib.util.spec_from_file_location("_memory_bench_speakers_lock", REPO / "scripts" / "memory_bench.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_case_set_as_an_older_version_held_it():
    from kazma_core.memory.benchmark import load_speakers, speakers_as_of

    cases = load_speakers()
    v1 = speakers_as_of(cases, 1)
    assert v1["version"] == 1 and len(v1["questions"]) == len(cases["questions"]) - 2
    assert not {q["id"] for q in v1["questions"]} & {"q38", "q39"}
    assert not {s["id"] for s in v1["sessions"]} & {"e01", "r01"}
    assert speakers_as_of(cases, cases["version"]) is cases
    # Every case a version added is in the set.
    for part in cases["added"].values():
        assert set(part["sessions"]) <= {s["id"] for s in cases["sessions"]}
        assert set(part["questions"]) <= {q["id"] for q in cases["questions"]}


def test_a_rebaseline_passes_when_the_old_questions_hold(bench):
    lock, problems = bench._speakers_lock(V1_LOCK, fresh=True)
    assert problems == []
    assert lock["version"] == 2


def test_negative_control_an_old_score_above_its_cases_refuses_the_rebaseline(bench):
    old = json.loads(json.dumps(V1_LOCK))
    old["scores"]["lang:ar.precision"] = 0.99
    _lock, problems = bench._speakers_lock(old, fresh=True)
    assert problems and all("v1" in p and "own cases" in p for p in problems), problems


def test_the_drop_the_v2_lock_hid_refuses_it(bench, monkeypatch):
    """9c0dcec0f's design (every turn judged without the name) on v1's own
    cases: q29's drop now refuses the rebaseline."""
    from kazma_core.memory import recall

    def every_turn(query, sims, metadata, similar):
        held = recall._TURN_MEANING.get()
        if held is None:
            return
        qvec = recall._encode_query(held[1])
        sims.update({eid: float(sim) for eid, sim in (similar(list(metadata), qvec) or {}).items()
                     if sim is not None and sims.get(eid) is not None})

    monkeypatch.setattr(recall, "_member_meaning", every_turn)
    _lock, problems = bench._speakers_lock(V1_LOCK, fresh=True)
    assert any("lang:ar.precision" in p for p in problems), problems


# ── The lock knows its cases (the stage 2 re-review's Low) ───────────────────

THRESHOLDS = REPO / "tests" / "fixtures" / "memory_bench" / "thresholds.json"


def test_every_later_version_records_what_it_added():
    from kazma_core.memory.benchmark import load_speakers, speakers_history_gaps

    assert speakers_history_gaps(load_speakers()) == []


def test_negative_control_a_version_that_records_nothing_refuses_the_lock(bench, monkeypatch):
    """Left out, ``added`` let a rebaseline measure the old questions on the
    new cases: a later version with no record of what it added is refused
    before anything is measured."""
    from kazma_core.memory import benchmark

    planted = {**benchmark.load_speakers(), "version": 3}
    assert benchmark.speakers_history_gaps(planted) == ["speakers v3 records nothing it added (added['3'])"]
    monkeypatch.setattr(benchmark, "load_speakers", lambda: planted)
    assert bench._speakers_lock(V1_LOCK, fresh=True) == ({}, ["speakers v3 records nothing it added (added['3'])"])


def test_the_lock_names_the_questions_and_the_cases_it_was_measured_on():
    from kazma_core.memory.benchmark import load_speakers, speakers_as_of, speakers_case_digests, speakers_edited

    lock = json.loads(THRESHOLDS.read_text(encoding="utf-8"))["speakers"]
    cases = speakers_as_of(load_speakers(), lock["version"])
    assert lock["questions"] == sorted(str(q["id"]) for q in cases["questions"])
    assert lock["cases"] == speakers_case_digests(cases)
    assert speakers_edited(load_speakers(), lock) == []


def test_negative_control_an_old_case_edited_in_place_refuses_the_lock(bench, monkeypatch):
    import copy

    from kazma_core.memory import benchmark

    lock = json.loads(THRESHOLDS.read_text(encoding="utf-8"))["speakers"]
    edited = copy.deepcopy(benchmark.load_speakers())
    first = edited["questions"][0]
    first["text"] += " (asked again)"
    gone = edited["questions"].pop()
    found = benchmark.speakers_edited(edited, lock)
    assert found == [f"speakers case question:{first['id']} was edited in place (a new version adds cases, never "
                     f"edits one)", f"speakers case question:{gone['id']} of the lock is gone",
                     f"speakers question {gone['id']} the lock scored is gone"]
    monkeypatch.setattr(benchmark, "load_speakers", lambda: edited)
    assert bench._speakers_lock(lock) == ({}, found)


def _with_a_member_added(cases: dict, *, recorded: bool) -> dict:
    """*cases* as a version 3 that adds a member (and nothing else edited)."""
    import copy

    later = copy.deepcopy(cases)
    later["version"] = 3
    later["members"]["hessa"] = {"account": "hessa", "name": "Hessa"}
    later["added"]["3"] = {"sessions": [], "questions": [], "facts": [], **({"members": ["hessa"]} if recorded else {})}
    return later


def test_a_member_a_later_version_added_is_no_edit():
    """The stage 2 second review's Low: the members' digest read every
    member, so a version that added one refused the lock as "edited in
    place". The lock is read against the set as its own version held it."""
    from kazma_core.memory.benchmark import load_speakers, speakers_as_of, speakers_edited

    lock = json.loads(THRESHOLDS.read_text(encoding="utf-8"))["speakers"]
    later = _with_a_member_added(load_speakers(), recorded=True)
    assert "hessa" not in speakers_as_of(later, lock["version"])["members"]
    assert speakers_edited(later, lock) == []


def test_negative_control_a_member_added_without_its_record_is_an_edit():
    from kazma_core.memory.benchmark import load_speakers, speakers_edited

    lock = json.loads(THRESHOLDS.read_text(encoding="utf-8"))["speakers"]
    later = _with_a_member_added(load_speakers(), recorded=False)
    assert speakers_edited(later, lock) == [
        "speakers case members was edited in place (a new version adds cases, never edits one)"]


def test_speakers_refuses_unbounded_history(monkeypatch):
    from kazma_core.memory import benchmark

    def bounded_range(start, stop):
        assert stop <= benchmark._SEALED_VERSION_SPAN + 1
        return range(start, stop)

    monkeypatch.setattr(benchmark, "range", bounded_range, raising=False)
    for version in (10**9, 0, -1, True, "bad"):
        assert benchmark.speakers_history_gaps({"version": version, "added": {}}) == [
            "speakers version out of range"
        ]
