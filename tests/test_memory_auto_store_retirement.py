from __future__ import annotations

import pytest
from kazma_core.config_store import ConfigStore
from kazma_core.settings_restore import backup_text, restore


@pytest.mark.parametrize(
    "key,default,custom",
    [
        ("memory.consolidation.skip_adapter_if_auto_stored", True, False),
        ("memory.consolidation.skip_llm_if_auto_stored", True, False),
    ],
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
