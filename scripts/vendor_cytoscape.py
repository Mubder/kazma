#!/usr/bin/env python
"""Vendor Cytoscape.js into ``kazma-ui/kazma_ui/static/vendor/cytoscape/``.

The Memory page draws its map with Cytoscape.js (``static/js/memory_map.js``,
queue item 27: the owner chose it after it alone passed the Arabic checks).
It ships with Kazma, pinned, like LiveKit (``scripts/vendor_livekit.py``):
this script takes the pinned version from npm, checks the tarball against
the integrity npm published for it (:data:`CY_INTEGRITY`), and writes the
minified build byte for byte as npm ships it, its LICENSE (MIT), and
``vendored.json``: the package, version, licence, source, integrity and the
SHA-256 of every file written. ``tests/test_vendor_cytoscape.py`` holds the
files to that record.

Run it only when bumping :data:`CY_VERSION` (and :data:`CY_INTEGRITY`, from
``npm view cytoscape@<version> dist.integrity``); the output is committed.
Pick a version published at least two weeks earlier.

    python scripts/vendor_cytoscape.py
"""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

CY_PACKAGE = "cytoscape"
CY_VERSION = "3.35.1"
#: npm's own record of the tarball (``npm view cytoscape@3.35.1 dist.integrity``).
CY_INTEGRITY = (
    "sha512-Eq7vF+RzjDVmUrfm/FpgVHHhnHKEjHLhbLlvbLfsUnDYgQHZ3WoQzMUWPz5F5OCDSBmoobMmL5xGqvrPOmzcAg=="
)
CY_LICENSE = "MIT"

REPO = Path(__file__).resolve().parent.parent
OUT_DIR = REPO / "kazma-ui" / "kazma_ui" / "static" / "vendor" / "cytoscape"

#: package path -> the name it is served under.
FILES = {
    "dist/cytoscape.min.js": "cytoscape.min.js",
    "LICENSE": "LICENSE",
}


def _integrity_of(path: Path) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(path.read_bytes()).digest()).decode("ascii")


def _fetch(workdir: Path) -> Path:
    """npm pack the pinned version, check it, and return the extracted package."""
    npm = shutil.which("npm")  # the full path: no shell (bandit B602)
    if npm is None:
        raise SystemExit("npm not found on PATH -- install Node.js to vendor cytoscape")
    print(f"npm pack {CY_PACKAGE}@{CY_VERSION} ...")
    proc = subprocess.run(
        [npm, "pack", f"{CY_PACKAGE}@{CY_VERSION}", "--silent", "--prefer-offline"],
        cwd=str(workdir), capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        raise SystemExit(f"npm pack failed:\n{proc.stdout}\n{proc.stderr}")
    tarballs = list(workdir.glob(f"{CY_PACKAGE}-*.tgz"))
    if len(tarballs) != 1:
        raise SystemExit(f"npm pack produced {len(tarballs)} tarballs")
    got = _integrity_of(tarballs[0])
    if got != CY_INTEGRITY:
        raise SystemExit(f"the tarball is not the one npm published:\n  expected {CY_INTEGRITY}\n  got      {got}")
    with tarfile.open(tarballs[0]) as tf:
        tf.extractall(workdir, filter="data")  # noqa: S202 - checked npm registry tarball
    pkg = workdir / "package"
    meta = json.loads((pkg / "package.json").read_text(encoding="utf-8"))
    if meta.get("version") != CY_VERSION or meta.get("license") != CY_LICENSE:
        raise SystemExit(f"unexpected package.json: {meta.get('version')!r} {meta.get('license')!r}")
    return pkg


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        pkg = _fetch(Path(tmp))
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        hashes: dict[str, str] = {}
        for source, name in FILES.items():
            data = (pkg / source).read_bytes()
            (OUT_DIR / name).write_bytes(data)
            hashes[name] = hashlib.sha256(data).hexdigest()
            print(f"  {name}: {len(data) // 1024} KB")
    record = {
        "package": CY_PACKAGE,
        "version": CY_VERSION,
        "license": CY_LICENSE,
        "source": f"https://registry.npmjs.org/{CY_PACKAGE}/-/{CY_PACKAGE}-{CY_VERSION}.tgz",
        "integrity": CY_INTEGRITY,
        "sha256": hashes,
        "rebuild": "python scripts/vendor_cytoscape.py",
    }
    (OUT_DIR / "vendored.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {OUT_DIR.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
