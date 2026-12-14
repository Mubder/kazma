"""Every browser library a page loads has a record, and every record its files.

Kazma ships its browser libraries (Cytoscape, LiveKit, CodeMirror, Alpine,
Mermaid) and lists them in Settings -> Packages from their records,
``static/vendor/*/vendored.json`` (``kazma_ui.browser_libraries``): package,
version, licence, npm's tarball and integrity, and the SHA-256 of each file.
A library a template or a page script loads with no record would be shipped
unlisted and unpinned; a record whose file is gone or changed would list
what is not served. Both fail here, each with a negative control.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from kazma_ui import browser_libraries as bl

REPO = Path(__file__).resolve().parents[1]
UI = "kazma-ui/kazma_ui"

#: A library loaded today with no record, with why it has none.
NOT_RECORDED = {
    "/static/js/htmx.min.js": (
        "being removed from Kazma (the deps-cleanup work deletes the file and every "
        "reference to it); drop this line when that lands"
    ),
}

#: Where a page names a library: a <script src>, a <link href>, or an
#: address a script loads (voice.js, memory_map.js).
_LOAD = re.compile(r"""(/static/(?:vendor/[^"'?\s]+|js/[^"'?\s/]+\.min\.js))""")


def _pages() -> dict[str, str]:
    out = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "--cached", "--others", "--exclude-standard",
         f"{UI}/templates", f"{UI}/static/js"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.splitlines()
    return {rel: (REPO / rel).read_text(encoding="utf-8", errors="replace") for rel in out
            if rel.endswith((".html", ".js")) and not rel.endswith(".min.js")}


def loaded_libraries(pages: dict[str, str]) -> set[str]:
    found = set()
    for text in pages.values():
        found |= {m.group(1) for m in _LOAD.finditer(text)}
    return found


def recorded_paths(records: list[dict]) -> set[str]:
    return {bl._served_path(r["dir"], name) for r in records for name in (r.get("sha256") or {})}


def unrecorded(loaded: set[str], recorded: set[str]) -> list[str]:
    return sorted(p for p in loaded if p not in recorded and p not in NOT_RECORDED)


def test_every_library_a_page_loads_has_a_record() -> None:
    loaded = loaded_libraries(_pages())
    assert {"/static/vendor/cytoscape/cytoscape.min.js", "/static/js/alpine.min.js",
            "/static/js/mermaid.min.js"} <= loaded, loaded
    assert unrecorded(loaded, recorded_paths(bl._read_records())) == []


def test_negative_control_an_unrecorded_library_is_seen() -> None:
    planted = {"kazma-ui/kazma_ui/templates/x.html": '<script src="/static/js/chart.min.js?v=1"></script>',
               "kazma-ui/kazma_ui/static/js/y.js": "s.src = '/static/vendor/plotly/plotly.js';"}
    assert unrecorded(loaded_libraries(planted), recorded_paths(bl._read_records())) == [
        "/static/js/chart.min.js", "/static/vendor/plotly/plotly.js"]


def test_every_record_lists_files_that_are_the_ones_recorded() -> None:
    records = bl._read_records()
    assert sorted(r["package"] for r in records) == ["alpinejs", "codemirror", "cytoscape", "livekit-client", "mermaid"]
    for r in records:
        assert r.get("version") and r.get("license") and r.get("source") and r.get("integrity"), r["package"]
        assert r.get("sha256"), r["package"]
        assert bl.mismatches(r) == [], (r["package"], bl.mismatches(r))


def test_negative_control_a_missing_or_changed_file_is_seen(tmp_path: Path) -> None:
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "a.js").write_text("one\n", encoding="utf-8")
    record = {"package": "x", "dir": tmp_path / "lib",
              "sha256": {"a.js": bl._file_digest(tmp_path / "lib" / "a.js"), "gone.js": "0" * 64}}
    assert bl.mismatches(record) == ["gone.js: missing"]
    (tmp_path / "lib" / "a.js").write_text("two\n", encoding="utf-8")
    assert bl.mismatches(record) == ["a.js: not the file recorded", "gone.js: missing"]


def test_a_windows_checkout_reads_the_same_digest(tmp_path: Path) -> None:
    (tmp_path / "lf.js").write_bytes(b"a\nb\n")
    (tmp_path / "crlf.js").write_bytes(b"a\r\nb\r\n")
    assert bl._file_digest(tmp_path / "lf.js") == bl._file_digest(tmp_path / "crlf.js")


def test_every_exemption_is_still_loaded() -> None:
    loaded = loaded_libraries(_pages())
    for path, why in NOT_RECORDED.items():
        assert why and path in loaded, f"{path} is no longer loaded: drop its NOT_RECORDED line"


def test_packages_lists_each_library_in_both_languages() -> None:
    for lang in ("en", "ar"):
        rows = bl.library_rows(lang)
        assert [r["package"] for r in rows] == ["alpinejs", "codemirror", "cytoscape", "livekit-client", "mermaid"]
        assert all(r["purpose"] and r["intact"] and r["license"] and r["version"] for r in rows), rows
    assert bl.library_rows("ar")[2]["purpose"] == "يرسم خريطة الذاكرة"


def test_the_packages_route_returns_them() -> None:
    from fastapi.testclient import TestClient

    from kazma_ui.app import create_app

    data = TestClient(create_app()).get("/api/system/packages").json()
    assert [r["package"] for r in data["browser"]] == [
        "alpinejs", "codemirror", "cytoscape", "livekit-client", "mermaid"]
