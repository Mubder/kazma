"""PRs verify snapshot integrity. Daily verification compares with live inputs."""
from __future__ import annotations

import json
import re

from scripts import generate_metrics as generator


def test_shipped_collection_receipt_describes_the_published_snapshot():
    receipt = json.loads((generator.REPO_ROOT / generator.COLLECTION_RECEIPT).read_text(encoding="utf-8"))
    assert receipt["schema_version"] == 1
    assert type(receipt["collected_tests"]) is int and receipt["collected_tests"] > 0
    assert re.fullmatch("[0-9a-f]{64}", receipt["input_sha256"])
    snapshot = generator.snapshot_metrics(generator.METRICS_FILE.read_text(encoding="utf-8"))
    assert receipt["collected_tests"] == snapshot["tests"]["collected"]


def test_receipt_fingerprint_tracks_collection_inputs_only(tmp_path, monkeypatch):
    monkeypatch.setattr(generator, "REPO_ROOT", tmp_path)
    paths = ["pyproject.toml", "conftest.py", "tests/example.txt", "extra/test_extra.py",
             generator.COLLECTION_RECEIPT, "README.md"]
    monkeypatch.setattr(generator, "git_files", lambda pattern: paths)
    for name in paths:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    (tmp_path / paths[0]).write_text('[tool.pytest.ini_options]\ntestpaths = ["extra"]\n', encoding="utf-8")
    old = generator.collection_fingerprint()
    for name in paths:
        path = tmp_path / name
        path.write_text(path.read_text(encoding="utf-8") + "# changed\n", encoding="utf-8")
        current = generator.collection_fingerprint()
        assert (old != current) == (name in paths[:4]), name
        old = current
