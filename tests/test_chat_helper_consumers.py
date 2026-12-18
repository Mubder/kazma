from __future__ import annotations

import re
from collections import Counter
from pathlib import Path


def unreferenced(js):
    counts = Counter(re.findall(r"\b\w+\b", js))
    return {name for name in re.findall(r"^\s*function\s+(\w+)\s*\(", js, re.M) if counts[name] == 1}


def test_private_chat_helpers_are_referenced():
    root = Path(__file__).parents[1] / "kazma-ui/kazma_ui"
    scripts = [root / "static/js/chat.js", root / "static/js/modules/turn_view.js"]
    source = "\n".join(p.read_text("utf8") for p in scripts)
    assert not unreferenced(source)


def test_negative_control_dangling_helper():
    assert unreferenced("function unused() {}\nfunction used() {}\nbutton.onclick=used;") == {"unused"}
