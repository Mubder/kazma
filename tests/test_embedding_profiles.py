"""Standard and Light: the two local embedding models Kazma offers by name (2026-12).

The owner: setup offers "the one we are using right now, or a smaller one in
case their PC can't handle this one". A profile is the ordinary
``embedding.*`` setting (model and size) written through the one save path;
the machine suggests one and says why; nothing switches by itself; and a
switch keeps every old vector until its memory is re-embedded.

No model is loaded and nothing is downloaded: the encoder is a stub, and the
hardware is given.
"""

from __future__ import annotations

import math
import sqlite3
import struct
import sys
import time
import zlib
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from kazma_core.config_store import ConfigStore
from kazma_core.memory import embedder, embedding_profiles
from kazma_core.memory.embedding_profiles import (
    LIGHT_BELOW_CORES,
    LIGHT_BELOW_RAM_GB,
    PROFILES,
    Hardware,
    _profile_of,
    describe_profiles,
    profile_settings,
    rebuild_seconds,
    suggest_profile,
)

LIGHT = "ibm-granite/granite-embedding-97m-multilingual-r2"


@pytest.fixture()
def clean_env(monkeypatch):
    for name in ("KAZMA_EMBED_PROVIDER", "KAZMA_EMBED_MODEL", "KAZMA_VECTOR_MODEL", "KAZMA_EMBED_DIM",
                 "KAZMA_EMBED_REVISION", "KAZMA_EMBED_BASE_URL", "KAZMA_EMBED_FLEET"):
        monkeypatch.delenv(name, raising=False)
    embedder.reset_embedder()
    yield
    embedder.reset_embedder()


@pytest.fixture()
def store(tmp_path, monkeypatch, clean_env):
    """A settings store of its own, the one the embedder reads its overrides from."""
    import kazma_core.config_store as cs_mod

    cs = ConfigStore(db_path=str(tmp_path / "settings.db"))
    monkeypatch.setattr(cs_mod, "_config_store", cs)
    yield cs
    cs.close()


# ── profile -> settings ────────────────────────────────────────────────────


def test_each_profile_is_a_local_model_and_its_size():
    assert profile_settings("standard") == {
        "provider": "local", "model": "BAAI/bge-m3", "dim": 1024, "base_url": "",
        "api_key_env": "KAZMA_EMBED_API_KEY"}
    assert profile_settings("light") == {
        "provider": "local", "model": LIGHT, "dim": 384, "base_url": "", "api_key_env": "KAZMA_EMBED_API_KEY"}
    assert profile_settings(" Light ")["model"] == LIGHT
    with pytest.raises(ValueError, match="Unknown embedding profile"):
        profile_settings("tiny")


def test_standard_is_the_default_model_and_light_is_never_a_default():
    assert PROFILES["standard"].model == embedder.DEFAULT_MODEL
    assert PROFILES["standard"].dim == embedder.DEFAULT_DIM
    assert embedder.DEFAULT_MODEL == "BAAI/bge-m3"
    assert PROFILES["light"].ram_gb < PROFILES["standard"].ram_gb
    assert PROFILES["light"].disk_gb < PROFILES["standard"].disk_gb


def test_a_config_is_read_back_as_its_profile():
    assert _profile_of({"provider": "local", "model": "BAAI/bge-m3", "dim": 1024}) == "standard"
    assert _profile_of({"provider": "local", "model": LIGHT, "dim": "384"}) == "light"
    # The right model at the wrong size, a model of the operator's own, a remote one.
    assert _profile_of({"provider": "local", "model": LIGHT, "dim": 1024}) == ""
    assert _profile_of({"provider": "local", "model": "intfloat/multilingual-e5-small", "dim": 384}) == ""
    assert _profile_of({"provider": "openai-compatible", "model": "BAAI/bge-m3", "dim": 1024}) == ""


def test_choosing_a_profile_writes_the_ordinary_embedding_keys(store):
    from kazma_core.settings_manager import SettingsManager

    sm = SettingsManager(store)
    sm.save_embedder_settings({"profile": "light"})
    assert store.get("embedding.provider") == "local"
    assert store.get("embedding.model") == LIGHT
    assert int(store.get("embedding.dim")) == 384
    # The embedder resolves it like any saved model, at the Light pin.
    cfg = embedder.get_embedding_config()
    assert (cfg["model"], cfg["dim"]) == (LIGHT, 384)
    assert embedder._model_revision(cfg["model"], cfg.get("revision")) == embedder.LIGHT_MODEL_REVISION

    sm.save_embedder_settings({"profile": "standard"})
    assert (store.get("embedding.model"), int(store.get("embedding.dim"))) == ("BAAI/bge-m3", 1024)
    with pytest.raises(ValueError):
        sm.save_embedder_settings({"profile": "huge"})
    assert store.get("embedding.model") == "BAAI/bge-m3"


# ── the machine's suggestion ───────────────────────────────────────────────


@pytest.mark.parametrize(
    ("hardware", "profile", "reason"),
    [
        (Hardware(ram_gb=7.7, cpu_count=8, gpu=False), "light", "low_ram"),
        (Hardware(ram_gb=3.9, cpu_count=16, gpu=True), "light", "low_ram"),
        (Hardware(ram_gb=15.8, cpu_count=2, gpu=False), "light", "no_gpu_few_cores"),
        (Hardware(ram_gb=15.8, cpu_count=2, gpu=None), "light", "no_gpu_few_cores"),
        (Hardware(ram_gb=15.8, cpu_count=2, gpu=True), "standard", "enough"),
        (Hardware(ram_gb=15.8, cpu_count=8, gpu=False), "standard", "enough"),
        (Hardware(ram_gb=63.8, cpu_count=32, gpu=False), "standard", "enough"),
        (Hardware(ram_gb=0.0, cpu_count=4, gpu=False), "standard", "unknown"),
    ],
)
def test_the_suggestion_reads_memory_cores_and_gpu(hardware, profile, reason):
    out = suggest_profile(hardware)
    assert (out["profile"], out["reason"]) == (profile, reason)
    assert out["ram_gb"] == hardware.ram_gb and out["cpu_count"] == hardware.cpu_count
    assert out["standard_ram_gb"] == PROFILES["standard"].ram_gb


def test_the_thresholds_sit_at_an_8_gb_pc_and_four_cores():
    # An 8 GB PC reports a little under 8; a 12 GB one well over the line.
    assert suggest_profile(Hardware(ram_gb=7.9, cpu_count=8, gpu=False))["profile"] == "light"
    assert suggest_profile(Hardware(ram_gb=11.7, cpu_count=8, gpu=False))["profile"] == "standard"
    assert 8 < LIGHT_BELOW_RAM_GB < 11
    assert LIGHT_BELOW_CORES == 4
    assert suggest_profile(Hardware(ram_gb=16, cpu_count=LIGHT_BELOW_CORES, gpu=False))["profile"] == "standard"


def test_the_machine_is_read_without_loading_torch(monkeypatch):
    """Setup asks before anything is installed: reading the machine never
    imports torch (seconds and half a gigabyte)."""
    fake_psutil = MagicMock()
    fake_psutil.virtual_memory.return_value.total = 6 * 1024**3
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    monkeypatch.setattr(embedding_profiles.os, "cpu_count", lambda: 4)
    monkeypatch.setattr(embedding_profiles.sys, "platform", "win32")
    hw = embedding_profiles._detect_hardware()
    assert hw == Hardware(ram_gb=6.0, cpu_count=4, gpu=False)
    assert "torch" not in sys.modules
    assert suggest_profile(hw)["reason"] == "low_ram"


def test_a_gpu_is_one_the_embedder_can_use(monkeypatch):
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    # Windows: PyPI's torch is the CPU build; a card there does not help.
    monkeypatch.setattr(embedding_profiles.sys, "platform", "win32")
    monkeypatch.setattr(embedding_profiles.shutil, "which", lambda name: "C:/nvidia-smi.exe")
    assert embedding_profiles._usable_gpu() is False
    # Linux with an NVIDIA driver: PyPI's torch uses it.
    monkeypatch.setattr(embedding_profiles.sys, "platform", "linux")
    assert embedding_profiles._usable_gpu() is True
    monkeypatch.setattr(embedding_profiles.shutil, "which", lambda name: None)
    assert embedding_profiles._usable_gpu() is False
    # Apple silicon.
    monkeypatch.setattr(embedding_profiles.sys, "platform", "darwin")
    monkeypatch.setattr(embedding_profiles.platform, "machine", lambda: "arm64")
    assert embedding_profiles._usable_gpu() is True
    # A process that has torch already asks it.
    torch = MagicMock()
    torch.cuda.is_available.return_value = False
    torch.backends.mps.is_available.return_value = False
    monkeypatch.setitem(sys.modules, "torch", torch)
    assert embedding_profiles._usable_gpu() is False


# ── a running model, a saved one, and the memory database ────────────────


def _unit(seed: int, dim: int) -> list[float]:
    import random

    rnd = random.Random(seed)
    vec = [rnd.gauss(0.0, 1.0) for _ in range(dim)]
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec]


class _Stub:
    """Stands in for a running model: its name and size, a vector a text, no
    model. *fail_on*: a text it gives no vector for."""

    def __init__(self, model: str, dim: int, *, fail_on: str = "") -> None:
        self.model_name, self.dim, self.fail_on = model, dim, fail_on
        self.texts: list[str] = []
        self.breaker = embedder._EmbedderBreaker()

    def encode(self, text: str) -> list[float]:
        self.texts.append(text)
        if self.fail_on and self.fail_on in text:
            return []
        return _unit(zlib.crc32(text.encode("utf-8")), self.dim)


@pytest.fixture()
def running(monkeypatch):
    """``running(model, dim)``: this process's embedder, as if the server had
    started with *model* (the singleton, set through monkeypatch)."""
    def _start(model: str, dim: int, **kw) -> _Stub:
        stub = _Stub(model, dim, **kw)
        monkeypatch.setattr(embedder, "_embedder", stub)
        return stub
    return _start


OLD_BGE = struct.pack("1024f", *_unit(7, 1024))


def _configured_light(monkeypatch) -> None:
    """The Light model configured (as after the switch and the restart)."""
    monkeypatch.setenv("KAZMA_EMBED_MODEL", LIGHT)
    monkeypatch.setenv("KAZMA_EMBED_DIM", "384")


@pytest.fixture()
def memdb(tmp_path, monkeypatch, clean_env):
    """A memory database of the test's own, no remote index."""
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    state = tmp_path / "memory_state.db"
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_MEMORY_STATE_DB", str(state))
    monkeypatch.setattr("kazma_core.memory.backends.get_remote_vector_backend", lambda: None)
    monkeypatch.setattr("kazma_core.memory.reembed._MODEL_DIMS", {})
    db = sqlite3.connect(str(state), isolation_level=None)
    db.row_factory = sqlite3.Row
    ensure_primary_schema(db)
    yield db
    db.close()


def _episode(db, eid: str, text: str, *, blob: bytes | None = OLD_BGE, version: str | None = "BAAI/bge-m3",
             tier: str = "episodic") -> None:
    db.execute(
        "INSERT INTO episodes (id, tenant_id, session_id, turn_number, user_text, assistant_text, summary_text, "
        "tier, structural_importance, created_at, embedding, embedding_model_version) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (eid, "default", "s", 0, text, "noted" if text else "", "", tier, 1, time.time(), blob, version))


def _belief(db, bid: str, obj: str, *, version: str = "BAAI/bge-m3") -> None:
    now = time.time()
    db.execute(
        "INSERT INTO beliefs (id, tenant_id, subject, predicate, predicate_type, object, confidence, "
        "structural_importance, source_trust_weight, valid_from, ingested_at, embedding, embedding_model_version) "
        "VALUES (?,?,?,?,'set',?,0.9,3,1.0,?,?,?,?)",
        (bid, "default", "user", "cat_name", obj, now, now, OLD_BGE, version))


def _rows(db) -> dict[str, tuple[int, str]]:
    return {r[0]: (r[1], r[2]) for r in db.execute(
        "SELECT id, length(embedding), embedding_model_version FROM episodes")}


# ── what a switch re-embeds, said before it ───────────────────────────────


def test_a_switch_counts_what_the_rebuild_would_re_embed(memdb):
    """The rebuild's own filter, read only: forgotten rows, rows with no text
    and facts with no value are not counted (2026-12 review)."""
    from kazma_core.memory.reembed import rebuild_counts

    for i in range(3):
        _episode(memdb, f"e{i}", f"my cat is called {i}")
    _episode(memdb, "forgotten", "gone", tier="forgotten")
    _episode(memdb, "empty", "")
    _episode(memdb, "legacy", "an old turn", version=None)
    _belief(memdb, "b1", "Simba")
    _belief(memdb, "b-forgotten", "")
    assert rebuild_counts(LIGHT, 384) == {"episodes": 4, "beliefs": 1}
    # Staying on bge-m3 re-embeds only the row no model is named for.
    assert rebuild_counts("BAAI/bge-m3", 1024) == {"episodes": 1, "beliefs": 0}
    assert rebuild_seconds("standard", 0) == 0
    assert rebuild_seconds("standard", 1) == 1
    assert rebuild_seconds("standard", 2000) == round(PROFILES["standard"].rebuild_s_per_1000 * 2)


def test_in_use_is_the_running_model_and_a_saved_size_waits_for_the_restart():
    """A size saved but not yet running is "saved", not "in use" (2026-12
    review: the page said in use before the restart)."""
    saved_light = {"provider": "local", "model": LIGHT, "dim": 384}
    running_bge = {"class": "LocalSentenceTransformerEmbedder", "model": "BAAI/bge-m3", "dim": 1024}
    profiles = {p["name"]: p for p in describe_profiles(
        saved_light, {"standard": 0, "light": 2003}, active=running_bge, downloaded={"light": False})}
    assert profiles["standard"]["current"] and not profiles["standard"]["saved"]
    assert profiles["light"]["saved"] and not profiles["light"]["current"]
    assert profiles["light"]["rebuild_rows"] == 2003
    assert profiles["light"]["rebuild_s"] == rebuild_seconds("light", 2003)
    assert profiles["light"]["downloaded"] is False
    # After the restart: Light runs, nothing waits; an uncounted store says so.
    running_light = {"class": "LocalSentenceTransformerEmbedder", "model": LIGHT, "dim": 384}
    after = {p["name"]: p for p in describe_profiles(saved_light, {"standard": None}, active=running_light)}
    assert after["light"]["current"] and not after["light"]["saved"]
    assert after["standard"]["rebuild_rows"] is None and after["standard"]["rebuild_s"] is None
    # Before any embedder is built, the saved size is the one that will run.
    assert {p["name"] for p in describe_profiles(saved_light) if p["current"]} == {"light"}


def test_the_embedder_page_lists_the_profiles_and_suggests_without_switching(store, memdb, tmp_path, monkeypatch):
    """GET /api/settings/embedder names both sizes, the one in use, what a
    switch re-embeds and the machine's suggestion -- and writes nothing: a
    PC that is suggested Light keeps bge-m3 until its operator switches."""
    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates
    from fastapi.testclient import TestClient
    from kazma_ui.settings import create_settings_router

    for i in range(4):
        _episode(memdb, f"e{i}", f"turn {i}")
    _belief(memdb, "b1", "Simba")
    monkeypatch.setattr(embedder, "local_model_downloaded", lambda model=embedder.DEFAULT_MODEL: model != LIGHT)
    monkeypatch.setattr(embedding_profiles, "_detect_hardware",
                        lambda: Hardware(ram_gb=7.7, cpu_count=4, gpu=False))
    (tmp_path / "templates").mkdir()
    app = FastAPI()
    app.include_router(create_settings_router(MagicMock(), store, Jinja2Templates(directory=str(tmp_path / "templates"))))
    with TestClient(app) as client:
        body = client.get("/api/settings/embedder").json()
    profiles = {p["name"]: p for p in body["profiles"]}
    assert profiles["standard"]["current"] is True
    assert profiles["light"]["model"] == LIGHT and profiles["light"]["rebuild_rows"] == 5
    assert profiles["light"]["downloaded"] is False and profiles["standard"]["downloaded"] is True
    assert body["pgvector_table"] is None
    assert body["suggestion"]["profile"] == "light" and body["suggestion"]["reason"] == "low_ram"
    # No silent switch: the suggestion changed nothing.
    assert store.get("embedding.model") is None
    assert embedder.get_embedding_model_name() == "BAAI/bge-m3"


# ── a switch waits for the restart (2026-12 review) ──────────────────────


def test_rows_written_between_save_and_restart_name_the_model_that_made_them(store, running):
    """Saved Light, still running bge-m3: every new row, recall's filter and
    the repair name bge-m3 -- the model making the vectors -- until the
    restart. They named the saved model, so recall compared none of the old
    rows and the repair re-stamped them all with bge-m3's vectors."""
    from kazma_core.settings_manager import SettingsManager

    SettingsManager(store).save_embedder_settings({"profile": "light"})
    assert embedder.get_embedding_model_name() == LIGHT  # nothing built yet: what will run
    running("BAAI/bge-m3", 1024)
    assert embedder.get_embedding_model_name() == "BAAI/bge-m3"
    assert embedder.get_embedding_dim() == 1024
    assert embedder.pending_model_switch() == {"running": "BAAI/bge-m3", "saved": LIGHT}
    embedder.reset_embedder()  # the restart
    running(LIGHT, 384)
    assert embedder.get_embedding_model_name() == LIGHT and embedder.get_embedding_dim() == 384
    assert embedder.pending_model_switch() is None


def test_a_rebuild_before_the_restart_is_refused(store, memdb, tmp_path, running):
    """Pressing Rebuild between Save and the restart re-embedded with the
    running bge-m3 and stamped the Light model's name; the rebuild after the
    restart found nothing to do. Refused now, on the route and in the
    function every caller uses."""
    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates
    from fastapi.testclient import TestClient
    from kazma_core.memory import reembed
    from kazma_core.settings_manager import SettingsManager
    from kazma_ui.settings import create_settings_router

    _episode(memdb, "e1", "my cat is called Simba")
    SettingsManager(store).save_embedder_settings({"profile": "light"})
    stub = running("BAAI/bge-m3", 1024)
    with pytest.raises(reembed.RestartFirst):
        reembed.rebuild_embeddings()
    assert stub.texts == [] and _rows(memdb)["e1"] == (4096, "BAAI/bge-m3")

    (tmp_path / "templates").mkdir()
    app = FastAPI()
    app.include_router(create_settings_router(MagicMock(), store, Jinja2Templates(directory=str(tmp_path / "templates"))))
    with TestClient(app) as client:
        answer = client.post("/api/settings/embedder/rebuild", headers={"X-Requested-With": "XMLHttpRequest"}).json()
    assert answer == {"status": "restart_first", "running": "BAAI/bge-m3", "saved": LIGHT}
    assert store.get(reembed.REBUILD_STATUS_KEY) is None  # nothing claimed "running"

    # After the restart the same rebuild runs, and moves the row.
    embedder.reset_embedder()
    running(LIGHT, 384)
    out = reembed.rebuild_embeddings()
    assert out["episodes"] == 1 and out["dim"] == 384
    assert _rows(memdb)["e1"] == (384 * 4, LIGHT)


def test_a_row_named_for_the_model_but_of_another_size_is_rebuilt(memdb, monkeypatch, running):
    """Rows the old order left behind -- bge-m3's 1,024 numbers stamped with
    the Light model's name -- are rebuilt by size, not skipped by name."""
    from kazma_core.memory import reembed

    _episode(memdb, "stuck", "my cat is called Simba", version=LIGHT)
    _episode(memdb, "fine", "my dog is called Rex", blob=struct.pack("384f", *_unit(3, 384)), version=LIGHT)
    _configured_light(monkeypatch)
    running(LIGHT, 384)
    # Negative control: the filter by name alone -- the old rebuild's -- sees
    # nothing to do.
    old_filter = ("SELECT count(*) FROM episodes WHERE embedding IS NULL OR embedding_model_version IS NULL "
                  "OR embedding_model_version != ?")
    assert memdb.execute(old_filter, (LIGHT,)).fetchone()[0] == 0
    out = reembed.rebuild_embeddings()
    assert out["episodes"] == 1
    assert _rows(memdb) == {"stuck": (384 * 4, LIGHT), "fine": (384 * 4, LIGHT)}


def test_the_rebuild_keeps_a_row_s_old_vector_until_its_new_one_is_written(memdb, monkeypatch, running):
    """rebuild_embeddings itself (the repair pass has its own test below): a
    row the model gives no vector for keeps bge-m3's, and its name; the
    others move to the Light model's space."""
    from kazma_core.memory import reembed

    _episode(memdb, "ok", "my cat is called Simba")
    _episode(memdb, "no-vector", "my locker code is 4471")
    _configured_light(monkeypatch)
    running(LIGHT, 384, fail_on="4471")
    out = reembed.rebuild_embeddings()
    assert out["episodes"] == 2 and out["skipped_rows"] == 1
    rows = _rows(memdb)
    assert rows["ok"] == (384 * 4, LIGHT)
    assert rows["no-vector"] == (4096, "BAAI/bge-m3")
    kept = memdb.execute("SELECT embedding FROM episodes WHERE id = 'no-vector'").fetchone()[0]
    assert bytes(kept) == OLD_BGE


def test_switching_to_light_keeps_old_rows_until_the_repair_moves_them(memdb):
    from kazma_core.memory import reembed

    for i in range(3):
        _episode(memdb, f"e{i}", f"my cat is called {i}")
    stub = _Stub(LIGHT, 384)
    # A pass with no time moves nothing: every old vector stays, stamped
    # with the model that made it.
    reembed.repair_unsearchable_vectors(memdb, embedder=stub, model=LIGHT, time_budget_s=0)
    assert all(v == (4096, "BAAI/bge-m3") for v in _rows(memdb).values())
    out = reembed.repair_unsearchable_vectors(memdb, embedder=stub, model=LIGHT)
    assert out == {"episodes": 3, "beliefs": 0, "remaining": 0}
    assert all(v == (384 * 4, LIGHT) for v in _rows(memdb).values())


# ── a revision goes with the model it was given for (2026-12 review) ─────


def test_a_revision_is_not_carried_to_a_model_named_elsewhere(store, monkeypatch):
    from kazma_core.settings_manager import SettingsManager

    yaml = {"model": "BAAI/bge-m3", "dim": 1024, "revision": "bge-commit-from-yaml"}
    monkeypatch.setattr("kazma_core.config_loader.install_yaml_section", lambda *_a: dict(yaml))
    # kazma.yaml's revision goes with kazma.yaml's model ...
    assert embedder.get_embedding_config()["revision"] == "bge-commit-from-yaml"
    # ... and not with the Light model chosen in Settings, which loads at its pin.
    store.set("embedding.revision", "a-stale-custom-commit", category="embedding")
    SettingsManager(store).save_embedder_settings({"profile": "light"})
    cfg = embedder.get_embedding_config()
    assert (cfg["model"], cfg["revision"]) == (LIGHT, "")
    assert embedder._model_revision(cfg["model"], cfg["revision"]) == embedder.LIGHT_MODEL_REVISION
    # The variable goes with the variable's model, never with Settings' one.
    monkeypatch.setenv("KAZMA_EMBED_REVISION", "env-commit")
    assert embedder.get_embedding_config()["revision"] == ""
    monkeypatch.setenv("KAZMA_EMBED_MODEL", "intfloat/multilingual-e5-large")
    assert embedder.get_embedding_config()["revision"] == "env-commit"
    # Negative control: Settings naming its own revision keeps it.
    monkeypatch.delenv("KAZMA_EMBED_MODEL")
    monkeypatch.delenv("KAZMA_EMBED_REVISION")
    store.set("embedding.revision", "settings-commit", category="embedding")
    assert embedder.get_embedding_config()["revision"] == "settings-commit"


# ── the pin covers the Light model ────────────────────────────────────────


def test_the_light_model_is_pinned_to_one_commit():
    import re

    assert embedder.LIGHT_MODEL == LIGHT
    assert re.fullmatch(r"[0-9a-f]{40}", embedder.LIGHT_MODEL_REVISION)
    assert embedder._model_revision(LIGHT) == embedder.LIGHT_MODEL_REVISION
    # Every profile's model is one Kazma ships, so none loads unpinned.
    assert all(embedder._model_revision(p.model) for p in PROFILES.values())


EVIDENCE = Path(__file__).resolve().parents[1] / "docs" / "audits" / "evidence" / "embedder_light_2026-12"
REPORT = Path(__file__).resolve().parents[1] / "docs" / "plans" / "EMBEDDER_LIGHT_2026-12.md"


def _gb(n: int) -> float:
    """As the page prints it: one decimal from 1 GB up, two below."""
    gb = n / 1e9
    return round(gb, 1) if gb >= 1 else round(gb, 2)


def test_the_measured_figures_are_the_published_ones():
    """The page and setup print each profile's figures; they are the measured
    ones (the score-only evidence written by ``scripts/embedder_compare.py
    evidence``), and the report says them. A figure changed in one place
    without the others is caught here (2026-12 review: it read the report
    only)."""
    import json

    cost = json.loads((EVIDENCE / "cost.json").read_text(encoding="utf-8"))
    report = REPORT.read_text(encoding="utf-8")
    for profile in PROFILES.values():
        measured = cost[profile.model]
        assert measured["dim"] == profile.dim
        assert measured["revision"] == embedder._model_revision(profile.model)
        assert profile.ram_gb == _gb(measured["peak_ram_bytes_max"]), profile.name
        assert profile.disk_gb == _gb(measured["install_download"]["disk_bytes"]), profile.name
        assert profile.rebuild_s_per_1000 == round(measured["quietest_probe"]["rebuild_s_per_1000"]), profile.name
        assert measured["quietest_probe"]["machine_busy_pct"] < 20  # a quiet machine, or the speed is not its own
        assert f"`{profile.model}`" in report
        assert f"about {profile.ram_gb:g} GB of RAM" in report
        assert f"{profile.disk_gb:g} GB on disk" in report
        assert f"{profile.rebuild_s_per_1000:g} s a thousand memories" in report


def _r3(x: float) -> str:
    """Three decimals, half up, as the report writes them (0.8095 is 0.810)."""
    from decimal import ROUND_HALF_UP, Decimal

    return str(Decimal(str(x)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def _pct(x: float) -> str:
    """A share as a percentage with one decimal, half up (0.8895 is 89.0)."""
    from decimal import ROUND_HALF_UP, Decimal

    return str((Decimal(str(x)) * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def test_the_report_s_headline_numbers_are_the_measured_ones():
    """The headline table's quality rows, read from the score-only runs."""
    import json

    runs = json.loads((EVIDENCE / "runs.json").read_text(encoding="utf-8"))
    lme = json.loads((EVIDENCE / "longmemeval.json").read_text(encoding="utf-8"))
    report = REPORT.read_text(encoding="utf-8")
    for label in ("bge-m3", "granite-97m-r2"):
        run = runs[label]["main"]
        assert f"{_r3(run['en']['hit'])} / {_r3(run['en']['mrr'])}" in report, label
        assert f"{_r3(run['ar']['hit'])} / {_r3(run['ar']['mrr'])}" in report, label
        held = runs[label]["held_pairs"]
        assert " / ".join(str(held[w]["unrelated"]) for w in ("en", "gulf", "msa")) in report, label
    for name in ("bge-m3", "granite97"):
        par = lme[f"parallel/{name}"]["overall"]
        turns = " / ".join(_pct(par[f"{w}_evidence_turn"]) for w in ("en", "ar", "msa"))
        sessions = " / ".join(_pct(par[f"{w}_answer_session"]) for w in ("en", "ar", "msa"))
        assert turns in report and sessions in report, (name, turns, sessions)
        assert f"{_pct(lme[f'dev/{name}']['overall']['evidence_turn'])} %" in report, name


@pytest.mark.parametrize("before, said", [
    (None, None),
    (("light", LIGHT, "variable"), {"profile": "light", "model": LIGHT, "why": "variable"}),
    (RuntimeError("store away"), {"profile": "", "model": "", "why": "unread"}),
])
def test_the_page_is_told_whether_a_model_was_chosen_before(store, tmp_path, monkeypatch, before, said):
    """The guide picks this PC's suggestion only on a first choice, and asks
    setup's own answer for it (the 36be7d968 review, §35: the page decided
    again from the store and a row count, missing KAZMA_EMBED_MODEL and
    reading an uncounted store as empty). One that cannot be read is said."""
    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates
    from fastapi.testclient import TestClient
    from kazma_ui.settings import create_settings_router

    def chosen():
        if isinstance(before, Exception):
            raise before
        return embedding_profiles.ChosenBefore(*before) if before else None

    monkeypatch.setattr(embedding_profiles, "chosen_before", chosen)
    monkeypatch.setattr(embedder, "local_model_downloaded", lambda model=embedder.DEFAULT_MODEL: True)
    (tmp_path / "templates").mkdir()
    app = FastAPI()
    app.include_router(create_settings_router(MagicMock(), store, Jinja2Templates(directory=str(tmp_path / "templates"))))
    with TestClient(app) as client:
        body = client.get("/api/settings/embedder").json()
    assert body["chosen_before"] == said
    js = (Path(__file__).resolve().parents[1] / "kazma-ui/kazma_ui/static/js/memory_model.js").read_text(encoding="utf-8")
    assert "this.firstChoice = data.chosen_before === null;" in js


def test_a_saved_model_that_does_not_exist_is_said_and_kept(store, memdb, tmp_path, monkeypatch):
    """Settings offered ``sentence-transformers/paraphrase-multilingual-mistral``,
    which Hugging Face does not have (2026-12-17): the list offers a model
    that exists, and a saved one stays the owner's while the page says it
    makes no vectors."""
    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates
    from fastapi.testclient import TestClient
    from kazma_ui.settings import create_settings_router

    gone = "sentence-transformers/paraphrase-multilingual-mistral"
    store.set("embedding.provider", "local")
    store.set("embedding.model", gone)
    store.set("embedding.dim", 768)
    monkeypatch.setattr(embedding_profiles, "_detect_hardware", lambda: Hardware(ram_gb=32, cpu_count=8, gpu=False))
    (tmp_path / "templates").mkdir()
    app = FastAPI()
    app.include_router(create_settings_router(MagicMock(), store, Jinja2Templates(directory=str(tmp_path / "templates"))))
    with TestClient(app) as client:
        body = client.get("/api/settings/embedder").json()
    offered = [p["model"] for p in body["presets"]]
    assert gone not in offered and "sentence-transformers/paraphrase-multilingual-mpnet-base-v2" in offered
    assert body["missing_models"] == [gone] and body["store"]["model"] == gone
    assert store.get("embedding.model") == gone  # never changed
    script = (Path(__file__).resolve().parents[1] / "kazma-ui/kazma_ui/static/js/settings_core.js").read_text(
        encoding="utf-8")
    assert gone not in script and "sentence-transformers/paraphrase-multilingual-mpnet-base-v2" in script
