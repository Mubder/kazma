"""The Dashboard says what is left of the budget once, under Total cost.

The Uptime card's small line said "$4.9718 headroom remaining" while the Total
cost card beside it said "$4.9409 headroom": one counted what the budget had
seen, the other what the cards show. The headroom now stands under Total cost
alone and is that card's own cost against the budget, on the server
(``dashboard._budget_line``) and in the page (``dashboard.js`` ``budgetLine``),
held to the same cases.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from kazma_ui import dashboard
from kazma_ui.i18n import TRANSLATIONS, make_translator

REPO = Path(__file__).resolve().parents[1]
UI = REPO / "kazma-ui" / "kazma_ui"
SCRIPT = UI / "static" / "js" / "dashboard.js"


class _Breaker:
    """A budget of $5 that has counted *seen* dollars."""

    def __init__(self, seen: float, *, halted: bool = False, left: float = float("inf")) -> None:
        self.seen, self.halted, self.left = seen, halted, left

    def status(self) -> dict[str, Any]:
        return {"current_cost": self.seen, "max_cost": 5.0, "cost_headroom": max(0.0, 5.0 - self.seen),
                "is_halted": self.halted, "seconds_since_user": 3.0, "silence_remaining": self.left}


#: What the trace store holds, the budget's breaker, and what is said of it.
CASES = {
    "the store holds more than the budget counted": (0.0591, _Breaker(0.0282), "$4.9409 headroom remaining"),
    "the budget counted more": (0.01, _Breaker(0.5), "$4.5000 headroom remaining"),
    "over": (0.0, _Breaker(5.2, left=42.0), "Over budget — 42s until halt"),
    "halted": (0.0, _Breaker(5.2, halted=True, left=0.0), "Halted — $5.2000 spent, user silence exceeded"),
    "no budget": (0.0591, None, ""),
}


@pytest.fixture
def read(monkeypatch: pytest.MonkeyPatch):
    """The status route's answer for (total, breaker), as the admin."""
    monkeypatch.setattr(dashboard, "require_admin", lambda request: None)
    monkeypatch.setattr(dashboard, "_get_trace_data", list)
    metrics = {**dashboard._get_metrics(), "unpriced_llm_calls": 0}

    def answer(total: float, breaker: Any) -> dict[str, Any]:
        monkeypatch.setattr(dashboard, "_get_metrics", lambda: {**metrics, "total_cost": total})
        monkeypatch.setattr(dashboard, "_cost_breaker", breaker)
        return json.loads(dashboard.dashboard_status(SimpleNamespace()).body)

    return answer


@pytest.mark.parametrize("case", CASES)
def test_the_server_says_it_of_the_cost_it_shows(case, read, monkeypatch) -> None:
    total, breaker, line = CASES[case]
    answer = read(total, breaker)
    shown = {}
    monkeypatch.setattr(dashboard, "templates", SimpleNamespace(
        TemplateResponse=lambda _request, _name, context: shown.update(context)))
    dashboard.dashboard(SimpleNamespace(query_params={}))
    assert shown["budget_line"] == line
    if breaker is None:
        assert answer["cost"] == {"current": total}  # nothing made up beside it
        return
    cost = answer["cost"]
    assert shown["cost_text"] == f"${cost['current']:.4f}"
    assert cost["headroom"] == pytest.approx(max(0.0, cost["max"] - cost["current"]))


def test_a_member_is_shown_no_budget(read, monkeypatch) -> None:
    monkeypatch.setattr(dashboard, "require_admin", lambda request: object())
    answer = read(0.4, _Breaker(0.4))
    assert answer["cost"] == {"current": 0.4} and answer["circuit_breaker"] == {}


# ── the page ─────────────────────────────────────────────────────────────


def _page(statuses: list[dict[str, Any]], lang: str = "en") -> list[str]:
    """The headroom line of the real dashboard.js after each of *statuses*."""
    source = SCRIPT.read_text(encoding="utf-8").replace("\r\n", "\n")
    body = source[source.index("  function parseMetricNumber("):source.index("  function updateFromTrace(")]
    words = {k: v[lang] for k, v in TRANSLATIONS.items() if k.startswith("dashboard.")}
    script = f"""
    const words = {json.dumps(words)};
    const els = {{}};
    const $ = (id) => els[id] || (els[id] = {{ textContent: '', style: {{}} }});
    const setMetric = (id, text) => {{ $(id).textContent = text; }};
    const setTileTone = () => {{}}, dashT = (k, f) => f, dashCount = (k, n) => String(n);
    const KS = {{ formatTokens: String }};
    const window = {{ kazmaT: (key, fallback, vars) => Object.keys(vars || {{}}).reduce(
      (s, k) => s.split('{{' + k + '}}').join(String(vars[k])), words[key] || fallback) }};
    {body}
    const out = [];
    for (const status of {json.dumps(statuses)}) {{ updateMetrics(status); out.push($('metric-headroom').textContent); }}
    console.log(JSON.stringify(out));
    """
    run = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, encoding="utf-8", check=False)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("case", CASES)
def test_the_page_says_the_same(case, read) -> None:
    total, breaker, line = CASES[case]
    assert _page([read(total, breaker)]) == [line]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_live_trace_moves_the_headroom_with_the_cost(read) -> None:
    """A trace brings the metrics alone: the line said "$0.0000" from then
    until the next full read."""
    full = read(1.0, _Breaker(1.0))
    trace = {"metrics": {**full["metrics"], "total_cost": 1.5}}
    assert _page([full, trace]) == ["$4.0000 headroom remaining", "$3.5000 headroom remaining"]
    arabic = make_translator("ar")("dashboard.headroom_remaining", amount="3.5000")
    assert _page([full, trace], "ar")[1] == arabic


def test_the_uptime_card_says_nothing_of_the_budget() -> None:
    html = (UI / "templates" / "dashboard.html").read_text(encoding="utf-8")
    tiles = re.split(r'<div class="stat-tile[ "]', html)
    uptime = next(tile for tile in tiles if 'id="metric-uptime"' in tile)
    cost = next(tile for tile in tiles if 'id="metric-cost"' in tile)
    assert "budget_line" in cost and "dash-tile-sub" not in uptime.split("</div>\n    </div>")[0]
