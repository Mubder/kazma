"""Every tool a turn can show as a step is named in the reader's words.

A step read "schedule task": the chat page knew 23 tools, and every other one
showed its raw name with the underscores taken out, in the Arabic page too.
The words are the catalog's ``chat.step.<tool>``
(``kazma_ui/i18n/catalog/tool_steps.py``), one for each tool of
``TOOL_TIERS``: a tool added there needs its words here, or a reason in
:data:`UNWORDED`. A tool of an MCP server is not Kazma's to name: it keeps its
own name.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kazma_core.safety.hitl import TOOL_TIERS
from kazma_ui.i18n import TRANSLATIONS

CHAT = Path(__file__).resolve().parents[1] / "kazma-ui" / "kazma_ui" / "static" / "js" / "chat.js"
PREFIX = "chat.step."

#: Tools that show their own name on purpose: tool -> why.
UNWORDED: dict[str, str] = {}


def without_words(tools: set[str], catalog: dict[str, dict[str, str]], unworded: dict[str, str]) -> list[str]:
    """What is wrong with the step names of *tools*."""
    out = []
    for tool in sorted(tools - set(unworded)):
        entry = catalog.get(PREFIX + tool) or {}
        english, arabic = str(entry.get("en") or ""), str(entry.get("ar") or "")
        if not english or english.lower() == tool.replace("_", " "):
            out.append(f"{tool}: no English words")
        if not re.search("[ء-ي]", arabic):
            out.append(f"{tool}: no Arabic words")
    out += [f"{tool}: worded, and listed as unworded" for tool in sorted(unworded) if PREFIX + tool in catalog]
    out += [f"{tool}: unworded without a reason" for tool, why in sorted(unworded.items()) if not why.strip()]
    out += [f"{tool}: no such tool" for tool in sorted(
        ({key[len(PREFIX):] for key in catalog if key.startswith(PREFIX)} | set(unworded)) - tools)]
    return out


def test_every_tool_has_words_in_both_languages() -> None:
    assert len(TOOL_TIERS) > 150  # the registry is read
    assert without_words(set(TOOL_TIERS), TRANSLATIONS, UNWORDED) == []


def test_control_each_gap_is_caught() -> None:
    good = {PREFIX + "send_fax": {"en": "Sent a fax", "ar": "أرسل فاكسًا"}}
    assert without_words({"send_fax"}, good, {}) == []
    assert without_words({"send_fax", "read_fax"}, good, {}) == [
        "read_fax: no English words", "read_fax: no Arabic words"]
    assert without_words({"send_fax"}, {PREFIX + "send_fax": {"en": "Send fax", "ar": "Send fax"}}, {}) == [
        "send_fax: no English words", "send_fax: no Arabic words"]
    assert without_words({"send_fax", "read_fax"}, good, {"read_fax": "shown by its own card"}) == []
    assert without_words({"send_fax"}, good, {"send_fax": " "}) == [
        "send_fax: worded, and listed as unworded", "send_fax: unworded without a reason"]
    assert without_words(set(), good, {}) == ["send_fax: no such tool"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_chat_page_shows_the_words(lang) -> None:
    source = CHAT.read_text(encoding="utf-8").replace("\r\n", "\n")
    body = source[source.index("  // A step's tool"):source.index("  function _toolFamily(")]
    words = {key: entry.get(lang) or entry["en"] for key, entry in TRANSLATIONS.items() if key.startswith("chat.")}
    names = [*sorted(TOOL_TIERS), "mcp_weather_get_forecast"]
    script = f"""
    const words = {json.dumps(words)};
    const window = {{ kazmaT: (key, fallback) => words[key] || fallback }};
    const ti = (key, fallback) => words['chat.' + key] || fallback;
    {body}
    console.log(JSON.stringify({json.dumps(names)}.map(_friendlyToolName)));
    """
    run = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, encoding="utf-8", check=False)
    assert run.returncode == 0, run.stderr
    shown = dict(zip(names, json.loads(run.stdout), strict=True))
    assert shown.pop("mcp_weather_get_forecast") == "mcp weather get forecast"
    raw = [tool for tool, said in shown.items() if said == tool.replace("_", " ")]
    assert raw == [], "these steps show the tool's raw name"
    assert shown["schedule_task"] == TRANSLATIONS[PREFIX + "schedule_task"][lang]
