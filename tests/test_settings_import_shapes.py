"""Scalar settings must survive malformed imports on every storage path."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import yaml
from kazma_core import config_store, settings_validation as validation
from kazma_core.migration import importer
from kazma_core.settings_restore import SETTING, classify
from tests.test_knowledge_crawl_journal import journal  # noqa: F401


@pytest.mark.parametrize("source", ["yaml", "memory", "legacy", "rows"])
@pytest.mark.parametrize("shape", ["mapping", "empty", "dotted"])
def test_import_keeps_scalars_and_unrelated_settings(source, shape, journal, tmp_path, caplog):
    store = config_store._InMemoryStore(writable=True) if source == "memory" else journal
    store.set("agent.max_iterations", 17)
    child = ".pages" if shape == "dotted" else ""
    bad = {"mapping": {"pages": 4}, "empty": {}, "dotted": 4}[shape]
    data = {"knowledge": {"max_pages" + child: bad},
            "agent": {"max_iterations" + child: bad, "language": "ar"}}
    errors = []
    if source in ("yaml", "memory"):
        assert store.import_yaml(yaml.safe_dump(data)) == 1
    else:
        if source == "legacy":
            (tmp_path / "config.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
        else:
            path = tmp_path / importer._SETTINGS_ROWS
            path.parent.mkdir(exist_ok=True)
            rows = [{"key": f"{group}.{name}", "value": value}
                    for group, settings in data.items() for name, value in settings.items()]
            path.write_text(json.dumps(rows), encoding="utf-8")
        importer._restore_settings(tmp_path, SimpleNamespace(has_file=lambda *_: False),
                                   SimpleNamespace(error=errors.append), lambda *_: None)

    assert store.get("knowledge.max_pages") is None
    assert store.get("agent.max_iterations") == 17
    assert store.get("agent.language") == "ar"
    for key in ("knowledge.max_pages", "agent.max_iterations"):
        assert store.get(key + ".pages") is None
        assert key in (caplog.text if source in ("yaml", "memory") else str(errors))


def test_import_refuses_descendants_of_declared_numbers_and_switches():
    keys = {key for key, value in validation.shipped_values().items()
            if isinstance(value, (int, float)) and classify(key) == SETTING}
    assert keys
    keys.update(("knowledge.max_pages", "agent.max_iterations", "tenant.alpha.knowledge.max_pages"))
    refused = []
    items = [(key + ".child", 4, "general") for key in keys]
    assert validation.validate_import_rows(items, refused.append) == []
    assert set(refused) == keys


def test_without_the_leaf_check_flattening_installs_a_child(journal, monkeypatch):
    # Simulate the old traversal and exact-key-only check.
    monkeypatch.setattr(validation, "_import_leaf_keys", set)
    journal.import_yaml("agent: {max_iterations: {pages: 4}}")
    assert journal.get("agent.max_iterations") == {"pages": 4}
