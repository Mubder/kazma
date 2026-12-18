from __future__ import annotations

from pathlib import Path

import yaml


def test_documented_agent_defaults():
    root = Path(__file__).parents[1]
    agent = yaml.safe_load((root / "kazma.yaml").read_text("utf8"))["agent"]
    doc = (root / "docs/docs/guide/architecture.md").read_text("utf8")
    for key in ("language", "rtl"):
        assert f"`agent.{key}: {str(agent[key]).lower()}`" in doc
