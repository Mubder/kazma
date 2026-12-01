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
    describe_profiles,
    profile_of,
    profile_settings,
    rebuild_seconds,
    rows_to_rebuild,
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
    assert profile_of({"provider": "local", "model": "BAAI/bge-m3", "dim": 1024}) == "standard"
    assert profile_of({"provider": "local", "model": LIGHT, "dim": "384"}) == "light"
    # The right model at the wrong size, a model of the operator's own, a remote one.
    assert profile_of({"provider": "local", "model": LIGHT, "dim": 1024}) == ""
    assert profile_of({"provider": "local", "model": "intfloat/multilingual-e5-small", "dim": 384}) == ""
    assert profile_of({"provider": "openai-compatible", "model": "BAAI/bge-m3", "dim": 1024}) == ""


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
    hw = embedding_profiles.detect_hardware()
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


# ── what a switch re-embeds, said before it ───────────────────────────────


def test_a_switch_counts_the_memories_another_model_made():
    counts = {"episodes": {"BAAI/bge-m3": 1700, "(none)": 3, LIGHT: 20},
              "beliefs": {"BAAI/bge-m3": 300}}
    assert rows_to_rebuild("BAAI/bge-m3", counts) == 23
    assert rows_to_rebuild(LIGHT, counts) == 2003
    profiles = {p["name"]: p for p in describe_profiles(
        {"provider": "local", "model": "BAAI/bge-m3", "dim": 1024}, counts)}
    assert profiles["standard"]["current"] and not profiles["light"]["current"]
    assert profiles["light"]["rebuild_rows"] == 2003
    assert profiles["light"]["rebuild_s"] == rebuild_seconds("light", 2003)
    assert rebuild_seconds("standard", 0) == 0
    assert rebuild_seconds("standard", 1) == 1
    assert rebuild_seconds("standard", 2000) == round(PROFILES["standard"].rebuild_s_per_1000 * 2)


def test_the_embedder_page_lists_the_profiles_and_suggests_without_switching(store, tmp_path, monkeypatch):
    """GET /api/settings/embedder names both sizes, the one in use, what a
    switch re-embeds and the machine's suggestion -- and writes nothing: a
    PC that is suggested Light keeps bge-m3 until its operator switches."""
    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates
    from fastapi.testclient import TestClient
    from kazma_core.memory import reembed
    from kazma_ui.settings import create_settings_router

    monkeypatch.setattr(reembed, "embedding_version_counts",
                        lambda: {"episodes": {"BAAI/bge-m3": 40}, "beliefs": {"BAAI/bge-m3": 10}})
    monkeypatch.setattr(embedding_profiles, "detect_hardware",
                        lambda: Hardware(ram_gb=7.7, cpu_count=4, gpu=False))
    (tmp_path / "templates").mkdir()
    app = FastAPI()
    app.include_router(create_settings_router(MagicMock(), store, Jinja2Templates(directory=str(tmp_path / "templates"))))
    with TestClient(app) as client:
        body = client.get("/api/settings/embedder").json()
    profiles = {p["name"]: p for p in body["profiles"]}
    assert profiles["standard"]["current"] is True
    assert profiles["light"]["model"] == LIGHT and profiles["light"]["rebuild_rows"] == 50
    assert body["suggestion"]["profile"] == "light" and body["suggestion"]["reason"] == "low_ram"
    # No silent switch: the suggestion changed nothing.
    assert store.get("embedding.model") is None
    assert embedder.get_embedding_model_name() == "BAAI/bge-m3"


# ── a switch keeps the old vectors until each memory is re-embedded ───────


def _unit(seed: int, dim: int) -> list[float]:
    import random

    rnd = random.Random(seed)
    vec = [rnd.gauss(0.0, 1.0) for _ in range(dim)]
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec]


class _LightStub:
    """Stands in for the Light model: 384 numbers a text, no model."""

    dim = 384

    def encode(self, text: str) -> list[float]:
        return _unit(zlib.crc32(text.encode("utf-8")), self.dim)


def test_switching_to_light_keeps_old_rows_until_they_are_rebuilt(tmp_path, monkeypatch):
    from kazma_core.memory import reembed
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    monkeypatch.setattr(reembed, "_MODEL_DIMS", {})
    db = sqlite3.connect(str(tmp_path / "memory_state.db"))
    db.row_factory = sqlite3.Row
    ensure_primary_schema(db)
    old = struct.pack("1024f", *_unit(7, 1024))
    for i in range(3):
        db.execute(
            "INSERT INTO episodes (id, tenant_id, session_id, turn_number, user_text, assistant_text, "
            "summary_text, tier, structural_importance, created_at, embedding, embedding_model_version) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (f"e{i}", "default", "s", i, f"my cat is called {i}", "noted", "", "episodic", 1,
             time.time() + i, old, "BAAI/bge-m3"))
    db.commit()

    # The switch alone (and a pass with no time) moves nothing: every old
    # vector stays, stamped with the model that made it.
    reembed.repair_unsearchable_vectors(db, embedder=_LightStub(), model=LIGHT, time_budget_s=0)
    rows = db.execute("SELECT embedding, embedding_model_version FROM episodes").fetchall()
    assert all(bytes(r[0]) == old and r[1] == "BAAI/bge-m3" for r in rows)

    # The rebuild replaces each in place with the Light model's vector.
    out = reembed.repair_unsearchable_vectors(db, embedder=_LightStub(), model=LIGHT)
    assert out == {"episodes": 3, "beliefs": 0, "remaining": 0}
    rows = db.execute("SELECT length(embedding), embedding_model_version FROM episodes").fetchall()
    assert all(tuple(r) == (384 * 4, LIGHT) for r in rows)
    db.close()


# ── the pin covers the Light model ────────────────────────────────────────


def test_the_light_model_is_pinned_to_one_commit():
    import re

    assert embedder.LIGHT_MODEL == LIGHT
    assert re.fullmatch(r"[0-9a-f]{40}", embedder.LIGHT_MODEL_REVISION)
    assert embedder._model_revision(LIGHT) == embedder.LIGHT_MODEL_REVISION
    # Every profile's model is one Kazma ships, so none loads unpinned.
    assert all(embedder._model_revision(p.model) for p in PROFILES.values())


def test_the_measured_figures_are_the_published_ones():
    """The page and setup print these; the report publishes them
    (docs/plans/EMBEDDER_LIGHT_2026-12.md). A change to one without the
    other is caught here."""
    report = (Path(__file__).resolve().parents[1] / "docs" / "plans" / "EMBEDDER_LIGHT_2026-12.md").read_text(
        encoding="utf-8")
    for profile in PROFILES.values():
        assert f"`{profile.model}`" in report
        assert f"about {profile.ram_gb:g} GB of RAM" in report
        assert f"{profile.disk_gb:g} GB on disk" in report
        assert f"{profile.rebuild_s_per_1000:g} s a thousand memories" in report
