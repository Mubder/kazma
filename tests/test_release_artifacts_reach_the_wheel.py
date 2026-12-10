"""A git-ignored file the wheel must carry is in the source archive too.

The release workflow writes ``kazma-cli/kazma_cli/locked_versions.txt`` (the
versions a release was tested with) before it runs ``uv build``, and git
ignores it, so hatch takes it only as an ``artifact``. ``uv build`` makes the
source archive first and builds the wheel from that archive: an artifact
declared for the wheel alone never reaches it. The 0.22.0 release's wheel had
no locked versions, and the release workflow refused it (2026-12-04).
"""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _missing_from_sdist(pyproject: dict) -> list[str]:
    targets = pyproject.get("tool", {}).get("hatch", {}).get("build", {}).get("targets", {})
    wheel = set(targets.get("wheel", {}).get("artifacts", []))
    sdist = set(targets.get("sdist", {}).get("artifacts", []))
    return sorted(wheel - sdist)


def test_every_wheel_artifact_is_in_the_source_archive() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    wheel = data["tool"]["hatch"]["build"]["targets"]["wheel"]
    assert "kazma-cli/kazma_cli/locked_versions.txt" in wheel["artifacts"]
    assert _missing_from_sdist(data) == [], (
        "a wheel artifact the source archive lacks never reaches a wheel built from it")


def test_the_check_finds_an_artifact_only_the_wheel_names() -> None:
    """Negative control: the pyproject as it was for the 0.22.0 release."""
    planted = {"tool": {"hatch": {"build": {"targets": {
        "wheel": {"artifacts": ["kazma-cli/kazma_cli/locked_versions.txt"]}}}}}}
    assert _missing_from_sdist(planted) == ["kazma-cli/kazma_cli/locked_versions.txt"]


def test_the_release_checks_the_wheel_it_built() -> None:
    """The release workflow still refuses a wheel without its locked versions."""
    release = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "the wheel carries no locked versions" in release
