from __future__ import annotations

import re
from pathlib import Path


def missing(js, html):
    scheduled = set(
        re.findall(r"\b(loadV2\w+)\(\)", "\n".join(line for line in js.splitlines() if "_memEvery(" in line))
    )
    targets = re.findall(
        r"""function (loadV2\w+)\(\)\s*\{\s*const \w+ = document.getElementById\(['"]([\w-]+)['"]""", js
    )
    return {target for fn, target in targets if fn in scheduled and target not in html}


def test_periodic_loaders_have_a_container():
    ui = Path(__file__).parents[1] / "kazma-ui/kazma_ui"
    html = "\n".join(p.read_text("utf8") for p in (ui / "templates").rglob("*.html"))
    assert not missing((ui / "static/js/memory_console.js").read_text("utf8"), html)


def test_control_removed_panel():
    js = "function loadV2Jobs() {const el = document.getElementById('jobs');}\n_memEvery(1,()=>loadV2Jobs());"
    assert missing(js, "") == {"jobs"}
    assert not missing(js, '<div id="jobs">')
