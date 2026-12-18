from __future__ import annotations

from pathlib import Path

import pytest
from kazma_core.config_store import ConfigStore
from kazma_core.settings_restore import backup_text, restore


@pytest.mark.parametrize(
    "key,default,custom", [("skills.path", "kazma-skills/manifests/", "legacy"), ("skills.auto_discover", True, False)]
)
def test_retirement(tmp_path, key, default, custom):
    yaml = tmp_path / "kazma.yaml"
    yaml.write_text("{}", encoding="utf-8")
    cs = ConfigStore(db_path=str(tmp_path / "test.db"), yaml_path=str(yaml))
    try:
        cs.set(key, default, category=key.split(".")[0])
        backup = backup_text(cs, "json")
        cs.reconcile_from_yaml()
        assert cs.get(key) is None
        plan = restore(backup, cs, dry_run=True)
        restore(backup, cs, expect=plan["plan"]["digest"])
        assert cs.get(key) is None
    finally:
        cs.close()

    cs = ConfigStore(db_path=str(tmp_path / "custom.db"), yaml_path=str(yaml))
    try:
        cs.set(key, custom, category=key.split(".")[0])
        cs.reconcile_from_yaml()
        assert cs.get(key) == custom
    finally:
        cs.close()


def test_legacy_manifest_retired():
    root = Path(__file__).parents[1] / "kazma-skills"
    assert (root / "kazma_skills/native").is_dir()
    assert not (root / "manifests/filesystem_read.yaml").exists()
