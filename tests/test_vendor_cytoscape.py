"""Cytoscape.js ships with Kazma, pinned and byte for byte as npm published it.

The Memory page's map (``static/js/memory_map.js``) draws with Cytoscape.js
3.35.1 (MIT), vendored by ``scripts/vendor_cytoscape.py`` like LiveKit
(``tests/test_vendor_livekit.py``): version, licence, npm's integrity for the
tarball and the SHA-256 of each file sit in
``static/vendor/cytoscape/vendored.json``, and this test holds the files to
that record. A changed byte, a second copy of the library elsewhere, or the
map loading it from anywhere but the vendored path fails here.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UI = REPO / "kazma-ui" / "kazma_ui"
VENDOR = UI / "static" / "vendor" / "cytoscape"
MEMORY_HTML = UI / "templates" / "memory.html"
MAP_JS = UI / "static" / "js" / "memory_map.js"


def _script():
    spec = importlib.util.spec_from_file_location("_vendor_cytoscape", REPO / "scripts" / "vendor_cytoscape.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _record() -> dict:
    return json.loads((VENDOR / "vendored.json").read_text(encoding="utf-8"))


def recorded_mismatches(record: dict, read) -> list[str]:
    """The files whose bytes are not the ones *record* names."""
    return [name for name, digest in record["sha256"].items()
            if hashlib.sha256(read(name)).hexdigest() != digest]


def test_the_vendored_files_are_the_ones_recorded() -> None:
    record = _record()
    script = _script()
    assert record["package"] == "cytoscape"
    assert record["version"] == script.CY_VERSION == "3.35.1"
    assert record["integrity"] == script.CY_INTEGRITY
    assert record["license"] == "MIT"
    assert set(record["sha256"]) == set(script.FILES.values())
    assert recorded_mismatches(record, lambda name: (VENDOR / name).read_bytes()) == []
    assert "Permission is hereby granted" in (VENDOR / "LICENSE").read_text(encoding="utf-8")


def test_negative_control_a_changed_byte_is_seen() -> None:
    record = _record()
    real = (VENDOR / "cytoscape.min.js").read_bytes()
    assert recorded_mismatches(record, lambda name: real + b";" if name == "cytoscape.min.js"
                               else (VENDOR / name).read_bytes()) == ["cytoscape.min.js"]


def test_the_files_stay_byte_for_byte_on_every_checkout() -> None:
    """``text=auto`` would turn LF into CRLF on a Windows checkout and change
    the recorded SHA-256: the vendored files are ``-text``."""
    for name in _record()["sha256"]:
        rel = f"kazma-ui/kazma_ui/static/vendor/cytoscape/{name}"
        out = subprocess.run(["git", "-C", str(REPO), "check-attr", "text", "--", rel],
                             capture_output=True, text=True, check=True).stdout
        assert out.strip().endswith(": text: unset"), out


def test_the_map_loads_the_vendored_build_at_its_version() -> None:
    """The map loads the library itself, once, from this server (a page
    reached by the sidebar runs its scripts again; the library stays)."""
    js = MAP_JS.read_text(encoding="utf-8")
    version = _record()["version"]
    assert f"'/static/vendor/cytoscape/cytoscape.min.js?v={version}'" in js
    assert "cdn.jsdelivr" not in js and "unpkg.com" not in js
    html = MEMORY_HTML.read_text(encoding="utf-8")
    assert html.index("/static/js/memory_map.js") < html.index("/static/js/memory_console.js")


def test_there_is_one_copy_of_the_library() -> None:
    out = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "--cached", "--others", "--exclude-standard", "kazma-ui"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.splitlines()
    copies = [rel for rel in out if rel.rsplit("/", 1)[-1].startswith("cytoscape") and rel.endswith(".js")]
    assert copies == ["kazma-ui/kazma_ui/static/vendor/cytoscape/cytoscape.min.js"], copies


def test_the_app_serves_it_as_a_script() -> None:
    from fastapi.testclient import TestClient

    from kazma_ui.app import create_app

    response = TestClient(create_app()).get("/static/vendor/cytoscape/cytoscape.min.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/javascript")
    assert hashlib.sha256(response.content).hexdigest() == _record()["sha256"]["cytoscape.min.js"]
