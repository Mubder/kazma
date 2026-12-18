from __future__ import annotations

import pytest


@pytest.mark.parametrize(
    "key,ident,encoded",
    [("providers.list", "name", False), ("email.accounts", "alias", False), ("mcp.servers", "name", True)],
)
def test_empty_list(tmp_path, key, ident, encoded):
    import json

    from kazma_core import settings_restore as sr
    from kazma_core.config_store import ConfigStore

    yaml = tmp_path / "kazma.yaml"
    yaml.write_text("{}", encoding="utf8")
    store = ConfigStore(db_path=str(tmp_path / "settings.db"), yaml_path=str(yaml))
    try:
        category = key.split(".")[0]
        store.set(key, "[]" if encoded else [], category=category)
        backup = sr.backup_text(store, "json")
        assert key in json.loads(backup)["settings"]
        current = [{ident: "local"}]
        value = json.dumps(current) if encoded else current
        store.set(key, value, category=category)
        assert store._stored_raw(key) == value
        preview = sr.restore(backup, store, dry_run=True, vault_has=lambda _: False)
        sr.restore(backup, store, expect=preview["plan"]["digest"], vault_has=lambda _: False)
        assert store._stored_raw(key) == value
    finally:
        store.close()
