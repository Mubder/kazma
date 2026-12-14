"""The browser libraries Kazma ships, from their records (``static/vendor/*/vendored.json``).

Each library a page loads is committed, never fetched from another host
(``docs/SUPPLY_CHAIN.md``), and each has a record beside it: the npm package,
version, licence, the tarball and npm's integrity for it, and the SHA-256 of
every file Kazma serves from it. Settings -> Packages lists them ("Browser
libraries"), and ``tests/test_browser_libraries_recorded.py`` holds every
page's library to a record and every record to its files.

A file in a record is named relative to the record's folder, or from the
static root when it starts with ``/static/`` (Alpine and Mermaid stay in
``static/js``, where the pages load them). A file's SHA-256 is taken with LF
line ends, the repository's form: a Windows checkout of a text file reads the
same.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

STATIC = Path(__file__).resolve().parent / "static"
VENDOR = STATIC / "vendor"


def _file_digest(path: Path) -> str:
    """The SHA-256 of *path* with LF line ends."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def record_file(record_dir: Path, name: str) -> Path:
    """Where a file a record names is on disk."""
    if name.startswith("/static/"):
        return STATIC / name[len("/static/"):]
    return record_dir / name


def _served_path(record_dir: Path, name: str) -> str:
    """The address a page loads a record's file from."""
    if name.startswith("/static/"):
        return name
    return "/static/" + record_file(record_dir, name).relative_to(STATIC).as_posix()


def _read_records(vendor: Path = VENDOR) -> list[dict]:
    """Every record, with its folder (``dir``), sorted by package name."""
    out = []
    for path in sorted(vendor.glob("*/vendored.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("A browser library record could not be read: %s (%s)", path.parent.name, type(exc).__name__)
            continue
        record["dir"] = path.parent
        out.append(record)
    return sorted(out, key=lambda r: str(r.get("package", "")).lower())


def mismatches(record: dict) -> list[str]:
    """The files of *record* that are missing or are not the bytes recorded."""
    bad = []
    for name, digest in (record.get("sha256") or {}).items():
        path = record_file(record["dir"], name)
        if not path.is_file():
            bad.append(f"{name}: missing")
        elif _file_digest(path) != digest:
            bad.append(f"{name}: not the file recorded")
    return bad


def library_rows(lang: str) -> list[dict]:
    """The libraries for Settings -> Packages, in *lang*: name, version,
    licence, what Kazma uses it for, and whether its files are the ones
    recorded."""
    from kazma_ui.i18n import t

    rows = []
    for record in _read_records():
        package = str(record.get("package", ""))
        key = "packages.browser.purpose_" + record["dir"].name
        purpose = t(key, lang=lang)
        rows.append({
            "package": package,
            "version": str(record.get("version", "")),
            "license": str(record.get("license", "")),
            "purpose": "" if purpose == key else purpose,
            "files": [_served_path(record["dir"], n) for n in (record.get("sha256") or {})],
            "intact": not mismatches(record),
        })
    return rows
