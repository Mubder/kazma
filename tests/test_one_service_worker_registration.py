"""The page registers its service worker once, and a refusal is quiet.

Live, 11 Dec 2026: ``/sw.js``'s registration failed in the in-app browser
("An unknown error occurred when fetching the script"). In Chromium it
registers (``tests/e2e/test_service_worker_registers_browser.py``); a
browser or a gate that refuses it must not turn every page into an error.
The page registered it in two places (``base.html`` at load and Web Push's
``push_client.js``), each a fetch and a failure of its own. Now one
memoized ``window.kazmaServiceWorker()`` in ``base.html`` registers it, only
in a secure context, and notes a refusal with ``console.debug``.

The gate counts ``serviceWorker.register(`` across the page scripts and
templates. Negative control: the old ``push_client.js`` is caught.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_REGISTER = re.compile(r"serviceWorker\s*\.\s*register\s*\(")


def _sources() -> dict[str, str]:
    out = subprocess.run(["git", "ls-files", "kazma-ui/kazma_ui/static/js", "kazma-ui/kazma_ui/templates"],
                         cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True).stdout
    return {p: (ROOT / p).read_text(encoding="utf-8") for p in out.splitlines()
            if p.endswith((".js", ".html")) and not p.endswith(".min.js")}


def registrations(sources: dict[str, str]) -> list[str]:
    return sorted(f"{path}:{text[:m.start()].count(chr(10)) + 1}"
                  for path, text in sources.items() for m in _REGISTER.finditer(text))


def test_the_page_registers_its_service_worker_in_one_place():
    found = registrations(_sources())
    assert len(found) == 1 and found[0].startswith("kazma-ui/kazma_ui/templates/base.html:"), found


def test_the_one_registration_is_held_quiet_and_secure_only():
    base = (ROOT / "kazma-ui/kazma_ui/templates/base.html").read_text(encoding="utf-8")
    block = base[base.index("window.kazmaServiceWorker = "):base.index("</script>", base.index("window.kazmaServiceWorker = "))]
    assert "isSecureContext" in block and "console.debug" in block and "if (held) return held;" in block
    assert "console.error" not in block and "console.warn" not in block
    push = (ROOT / "kazma-ui/kazma_ui/static/js/modules/push_client.js").read_text(encoding="utf-8")
    assert "window.kazmaServiceWorker" in push


def test_control_the_old_second_registration_is_caught():
    old_push = "const reg = await navigator.serviceWorker.register('/sw.js');\nawait navigator.serviceWorker.ready;"
    old_base = "navigator.serviceWorker.register('/sw.js').catch(function () {});"
    assert len(registrations({"a.js": old_push, "b.html": old_base})) == 2
