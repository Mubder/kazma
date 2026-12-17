"""scripts/model_prices.py merges prices a person read, and refuses the ones
that cannot be right.

Each refusal has its control: the same row, right, is taken. Nothing is
written while one row is refused. A model a full reading does not name is
listed for a person and never removed.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "model_prices.py"


def _script() -> Any:
    spec = importlib.util.spec_from_file_location("model_prices_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = _script()
PRICES = script.prices.PRICE_FIELDS
PAGE = "https://openai.com/api/pricing/"


def _line(preset: str = "openai", model: str = "gpt-5", price: tuple = (1.25, 10.0, 0.125), **more: Any) -> dict[str, Any]:
    """A line of the price list."""
    return {"preset": preset, "model": model, **dict(zip(PRICES, price, strict=True)), "vision": True, "tools": True,
            "read_on": "2026-11-08", "source": PAGE, **more}


def _read(preset: str = "openai", model: str = "gpt-5", price: tuple = (1.25, 10.0, 0.125), **more: Any) -> dict[str, Any]:
    """A collected row, as the two collectors write it."""
    return {"preset": preset, "model": model, "also": [], **dict(zip(PRICES, price, strict=True)), "currency": "USD",
            "vision": None, "tools": None, "status": "current", "deprecated_on": None, "source": PAGE, "notes": "",
            "openrouter": None, "agrees": None, **more}


class Desk:
    """A price list and readings in one folder, and the commands over them."""

    def __init__(self, folder: Path, capsys: Any) -> None:
        self.folder, self.capsys = folder, capsys
        self.file = folder / "prices.json"

    def has(self, *rows: dict[str, Any]) -> None:
        self.file.write_text(script.render(rows), encoding="utf-8")

    def rows(self) -> dict[str, dict[str, Any]]:
        return {f"{r['preset']}:{r['model']}": r
                for r in script.prices.parse_price_list(self.file.read_text(encoding="utf-8"))}

    def take(self, *rows: dict[str, Any], allow: tuple[str, ...] = (), read_on: Any = "2026-12-17",
             not_read: list[Any] | None = None) -> tuple[int, str]:
        reading = self.folder / "reading.json"
        reading.write_text(json.dumps({"read_on": read_on, "models": list(rows), "not_read": not_read or []}),
                           encoding="utf-8")
        flags = [f for name in allow for f in ("--allow-big-change", name)]
        code = script.main(["import", str(reading), "--file", str(self.file), *flags])
        said = self.capsys.readouterr()
        return code, said.out + said.err


@pytest.fixture
def desk(tmp_path, capsys):
    desk = Desk(tmp_path, capsys)
    desk.has(_line(), _line(model="o3", price=(2.0, 8.0, 0.5)))
    return desk


# ── what is taken ───────────────────────────────────────────────────────


def test_a_reading_is_merged_with_its_day_and_its_page(desk):
    code, said = desk.take(
        _read(price=(1, 8, 0.1), source=f"https://developers.openai.com/api/docs/pricing ; {PAGE}", notes="Standard  tier."),
        _read(model="gpt-6", price=(2, 10, None), vision=True, also=["gpt-6-2026-10-01", "gpt-6-20261001"]))
    assert code == 0, said
    rows = desk.rows()
    assert rows["openai:gpt-5"] == _line(price=(1.0, 8.0, 0.1), read_on="2026-12-17", note="Standard tier.",
                                         source="https://developers.openai.com/api/docs/pricing")
    # What the reading did not say of images and tools stays as it was.
    assert (rows["openai:gpt-5"]["vision"], rows["openai:gpt-6"]["vision"], rows["openai:gpt-6"]["tools"]) == (
        True, True, None)
    # Another name at the same price has a line; a dated id the plain name
    # already answers for has none.
    assert rows["openai:gpt-6-2026-10-01"]["input_per_1m"] == 2.0 and "openai:gpt-6-20261001" not in rows
    assert "openai:gpt-5: input from $1.25 to $1 (20% less), output from $10 to $8 (20% less)" in said
    assert "openai:gpt-6: input $2, output $10" in said


def test_a_dated_id_the_list_already_has_is_kept_current(desk):
    """Left as it was, the line of the dated id would win over the plain
    name's new price."""
    desk.has(_line("anthropic", "claude-x-4", (15.0, 75.0, None), source="https://claude.com/pricing"),
             _line("anthropic", "claude-x-4-20250514", (15.0, 75.0, None), source="https://claude.com/pricing"))
    code, said = desk.take(_read("anthropic", "claude-x-4-20250514", (5, 25, 0.5), also=["claude-x-4"],
                                 source="https://platform.claude.com/docs/en/about-claude/pricing"))
    assert code == 0, said
    assert {r["input_per_1m"] for r in desk.rows().values()} == {5.0}


def test_a_model_the_reading_does_not_name_is_listed_and_stays(desk):
    desk.has(_line(), _line(model="o3"), _line(model="gpt-4", retired=True),
             _line("xai", "grok-4", source="https://docs.x.ai/docs/models"))
    code, said = desk.take(_read())
    assert code == 0 and set(desk.rows()) == {"openai:gpt-5", "openai:o3", "openai:gpt-4", "xai:grok-4"}
    missing = said[said.index("Not named by this reading"):]
    # A retired model is expected to be gone, and xAI's page was not read.
    assert "openai:o3" in missing and "gpt-4 " not in missing and "grok-4" not in missing
    # The control: a reading that says it did not read all of OpenAI's.
    code, said = desk.take(_read(), not_read=[{"preset": "openai", "why": "the page was cut"}])
    assert code == 0 and "Not named by this reading" not in said and "openai: the page was cut" in said


def test_a_price_not_found_keeps_ours_with_its_own_day(desk):
    code, said = desk.take(_read(price=(None, None, None), currency=None, status="retired", tools=False),
                           _read(model="gpt-new", price=(None, None, None)))
    assert code == 0, said
    assert desk.rows()["openai:gpt-5"] == _line(tools=False, retired=True)
    assert "no price in the reading; ours is kept" in said and "gpt-new: the reading knows nothing" in said
    assert "Retired (1):" in said and "openai:gpt-new" not in desk.rows()


def test_an_announced_change_is_taken(desk):
    google = {"source": "https://aistudio.google.com/docs/pricing"}
    then = {"from": "2027-01-01", "input_per_1m": 1.5, "output_per_1m": 7.5, "cached_input_per_1m": 0.15}
    code, said = desk.take(
        _read("google", "gemini-3.6-flash", (0.75, 3.75, 0.075), valid_until="2026-12-31", then=then, **google),
        _read("google", "gemini-ends", (0.75, 3.75, 0.075), valid_until="2026-12-31", **google),
        _read("google", "gemini-plain", (0.75, 3.75, 0.075), valid_until=None, then=None, **google))
    assert code == 0, said
    rows = desk.rows()
    assert rows["google:gemini-3.6-flash"]["then"] == then and "valid_until" not in rows["google:gemini-3.6-flash"]
    assert rows["google:gemini-ends"]["valid_until"] == "2026-12-31" and "then" not in rows["google:gemini-ends"]
    assert not {"then", "valid_until"} & set(rows["google:gemini-plain"])
    assert "from 2027-01-01: input $1.5, output $7.5, cached input $0.15" in said
    # The next month's reading, after the change: the new price replaces the
    # old one and its announcement, with no word of a big change.
    code, said = desk.take(_read("google", "gemini-3.6-flash", (1.5, 7.5, 0.15), **google), read_on="2026-12-17")
    assert code == 0 and "then" not in desk.rows()["google:gemini-3.6-flash"], said


def test_what_the_reading_says_of_openrouter_is_told_and_changes_nothing(desk):
    code, said = desk.take(_read(agrees=False, openrouter={"input_per_1m": 9}), _read(model="o3", price=(2, 8, 0.5), agrees=True))
    assert code == 0 and "says the reading (1); the maker's page stands: openai:gpt-5" in said
    assert desk.rows()["openai:gpt-5"]["input_per_1m"] == 1.25


def test_an_update_reads_what_windows_wrote(desk):
    """PowerShell's ``>`` writes UTF-16; an editor may put a mark first."""
    for encoding in ("utf-16", "utf-8-sig"):
        (desk.folder / "r.json").write_bytes(
            json.dumps({"read_on": "2026-12-17", "models": [_read()]}).encode(encoding))
        assert script.main(["import", str(desk.folder / "r.json"), "--file", str(desk.file)]) == 0
        assert b"\r" not in desk.file.read_bytes()


# ── what is refused ─────────────────────────────────────────────────────

_THEN = {"from": "2027-01-01", "input_per_1m": 1.5, "output_per_1m": 12, "cached_input_per_1m": 0.15}


@pytest.mark.parametrize(("wrong", "right", "why"), [
    ({"currency": "CNY"}, {"currency": "usd"}, "not in US dollars"),
    ({"currency": None}, {}, "no currency named"),
    ({"price": (1001, 2000, None)}, {"price": (1.3, 10, None)}, "not a price from 0 to 1000"),
    ({"price": (-1, 10, None)}, {}, "not a price from 0 to 1000"),
    ({"price": ("1.25", 10, None)}, {}, "not a price from 0 to 1000"),
    ({"price": (1.25, None, None)}, {}, "half a price"),
    ({"price": (1.25, 10, 1.5)}, {"price": (1.25, 10, 0.2)}, "cached input $1.5 is above input $1.25"),
    ({"price": (1.25, 1.0, None), "notes": "Batch.", "model": "x", "currency": "EUR"},
     {"price": (1.25, 1.0, None), "notes": "The page says so.", "model": "x"}, "not in US dollars"),
    ({"price": (1.25, 1.0, None), "model": "x"}, {"price": (1.25, 1.0, None), "model": "x", "notes": "The page says so."},
     "below input $1.25, with no note"),
    ({"price": (0.3, 10, None)}, {"price": (0.6, 10, None)}, "looks like the cached price"),
    ({"source": None}, {}, "no source page"),
    ({"source": "http://openai.com/api/pricing/"}, {}, "not a plain https page"),
    ({"source": "https://openrouter.ai/openai/gpt-5"}, {}, "not on openai's own site"),
    ({"source": "https://openai.com.prices.example/"}, {}, "not on openai's own site"),
    ({"source": "https://notopenai.com/"}, {}, "not on openai's own site"),
    ({"source": "https://openai.com@prices.example/"}, {}, "not a plain https page"),
    ({"source": f"{PAGE} ; https://blog.example/prices"}, {"source": f"{PAGE} ; https://platform.openai.com/docs"},
     "not on openai's own site"),
    ({"preset": "openai2"}, {}, "no provider preset 'openai2'"),
    ({"preset": "ollama"}, {}, "no provider preset 'ollama'"),
    ({"model": ""}, {}, "no model id"),
    ({"status": "gone?"}, {"status": "deprecated", "deprecated_on": "2026-11-23"}, "status 'gone?'"),
    ({"deprecated_on": "soon"}, {}, "deprecated_on"),
    ({"vision": "yes"}, {"vision": True}, "vision is 'yes'"),
    ({"input_price": 3}, {}, "fields nobody reads: input_price"),
    ({"price": (7, 40, None)}, {"price": (6, 45, None)}, "more than 5 times: input from $1.25 to $7"),
    ({"price": (0.2, 2.1, None)}, {"price": (0.25, 2.1, None)}, "more than 5 times: input from $1.25 to $0.2"),
    ({"price": (0, 0, None)}, {}, "more than 5 times"),
    ({"price": (1.25, 10, 0.01)}, {"price": (1.25, 10, 0.025)}, "more than 5 times: cached input"),
    ({"then": {**_THEN, "input_per_1m": 2000}}, {"then": _THEN}, "the price from 2027-01-01: input 2000"),
    ({"then": {**_THEN, "cached_input_per_1m": 2}}, {}, "the price from 2027-01-01: cached input $2"),
    ({"then": {**_THEN, "output_per_1m": 1}}, {}, "the price from 2027-01-01: output $1 is below"),
    ({"then": {**_THEN, "input_per_1m": 7}}, {}, "more than 5 times: from 2027-01-01, input from $1.25 to $7"),
    ({"then": {**_THEN, "from": "2026-12-01"}}, {}, "after the one it was read on"),
    ({"then": {"input": 3}}, {}, "then is not"),
    ({"then": _THEN, "valid_until": "2026-12-20"}, {"then": _THEN, "valid_until": "2026-12-31"},
     "ends on 2026-12-20 and the next one starts on 2027-01-01"),
    ({"valid_until": "2026-12-01"}, {"valid_until": "2026-12-31"}, "valid_until"),
    ({"price": (None, None, None), "valid_until": "2026-12-31"}, {}, "not known"),
])
def test_a_row_that_cannot_be_right_is_refused_and_nothing_is_written(desk, wrong, right, why):
    before = desk.file.read_bytes()
    good = _read(model="gpt-fine", price=(1, 5, None))
    code, said = desk.take(good, _read(**wrong))
    assert code == 1 and why in said and "Nothing was written" in said, said
    assert desk.file.read_bytes() == before
    # The control: the row as it should be.
    code, said = desk.take(good, _read(**right))
    assert code == 0, said


def test_a_big_change_is_taken_once_a_person_says_so(desk):
    row = _read(price=(7, 60, None), also=["gpt-5-chat"])
    code, said = desk.take(row)
    assert code == 1 and "--allow-big-change openai:gpt-5" in said
    assert desk.take(row, allow=("openai:o3",))[0] == 1
    assert desk.take(row, allow=("OpenAI:GPT-5",))[0] == 0
    assert desk.rows()["openai:gpt-5"]["input_per_1m"] == desk.rows()["openai:gpt-5-chat"]["input_per_1m"] == 7.0


def test_an_older_reading_and_two_prices_for_one_model_are_refused(desk):
    code, said = desk.take(_read(), read_on="2026-11-01")
    assert code == 1 and "ours is newer (2026-11-08)" in said
    code, said = desk.take(_read(), _read(price=(1.5, 10, None)))
    assert code == 1 and "read twice with two prices" in said
    # The controls: the same day again, and the same price twice.
    assert desk.take(_read(), read_on="2026-11-08")[0] == 0
    assert desk.take(_read(), _read())[0] == 0


@pytest.mark.parametrize("read_on", [None, "", "December", "2026-13-01", "20261217", "2999-01-01"])
def test_a_reading_without_its_day_is_refused(desk, read_on):
    before = desk.file.read_bytes()
    code, said = desk.take(_read(), read_on=read_on)
    assert code == 1 and "read_on is" in said and desk.file.read_bytes() == before


def test_every_provider_with_prices_has_its_own_sites():
    """A preset added to the catalog needs its sites here."""
    presets = {name for name, p in script.presets.items() if not p["local"] and name != "custom"}
    assert set(script.SITES) == presets
    assert set(script.OPENROUTER_MAKERS) <= presets


def test_the_import_and_the_gate_agree_on_the_output_ratio():
    from tests.test_catalog_prices_are_sane import MAX_OUTPUT_RATIO

    assert script.MAX_OUTPUT_RATIO == MAX_OUTPUT_RATIO


# ── check and diff ──────────────────────────────────────────────────────


def _theirs(name: str, *price: str) -> dict[str, Any]:
    return {"id": name, "pricing": dict(zip(("prompt", "completion", "input_cache_read"), price, strict=False))}


def test_check_says_where_openrouter_differs_and_changes_nothing(desk, capsys):
    desk.has(
        _line(), _line(model="gpt-5-mini", price=(0.25, 2.0, 0.025)), _line(model="o3", price=(2.0, 8.0, 0.5)),
        _line("anthropic", "claude-sonnet-4-5", (3.0, 15.0, None), source="https://claude.com/pricing"),
        _line("groq", "openai/gpt-oss-120b", (0.15, 0.6, None), source="https://groq.com/pricing"))
    before = desk.file.read_bytes()
    answer = {"data": [
        _theirs("openai/gpt-5", "0.0000015", "0.00001"), _theirs("openai/gpt-5:free", "0", "0"),
        _theirs("openai/gpt-5-mini", "0.00000025", "0.000002", "0.00000003"),  # rounded to the cent there
        _theirs("anthropic/claude-sonnet-4.5", "0.000003", "0.000015"),
        _theirs("openai/gpt-oss-120b", "0.00000003", "0.0000001"), {"id": 3}, "x",
    ]}
    args = script.argparse.Namespace(file=desk.file)
    assert script.cmd_check(args, fetch=lambda: answer) == 0
    said = capsys.readouterr().out
    assert "openai:gpt-5: ours input $1.25, output $10" in said and "there input $1.5, output $10" in said
    assert PAGE in said and "gpt-5-mini" not in said and "gpt-oss" not in said
    assert "The same price there: 2. Not listed there: 1." in said
    assert desk.file.read_bytes() == before


def test_check_lists_the_default_models_about_to_stop(desk, capsys, monkeypatch):
    today = script.datetime.now(script.UTC).date()
    day = lambda n: (today + script.timedelta(days=n)).isoformat()  # noqa: E731
    monkeypatch.setattr(script, "presets", {
        name: {"default_model": model} for name, model in (
            ("openai", "gpt-5"), ("xai", "grok-4-latest"), ("zai", "glm-4.6"), ("groq", "gone"), ("mistral", "open"),
            ("openrouter", "openai/gpt-5"), ("azure", ""))})
    rows = [_line(deprecated_on=day(89)), _line("xai", "grok-4", deprecated_on=day(0)), _line("zai", "glm-4.6", deprecated_on=day(91)),
            _line("groq", "gone", retired=True), _line("mistral", "open")]
    assert script.defaults_that_end(rows, today.isoformat()) == [
        f"openai: gpt-5, still served; last day {day(89)}", f"xai: grok-4-latest, no longer served; last day {day(0)}",
        "groq: gone, no longer served; last day not given"]
    desk.has(*rows)
    args = script.argparse.Namespace(file=desk.file)
    assert script.cmd_check(args, fetch=lambda: {"data": [_theirs("openai/gpt-6", "0.000001", "0.000002")]}) == 0
    said = capsys.readouterr().out
    assert "stop within 90 days (3)" in said and "no longer lists its preset's default model, openai/gpt-5" in said
    # The control: nothing near its end, and the router lists its default.
    desk.has(_line(), _line("mistral", "open"))
    assert script.cmd_check(args, fetch=lambda: {"data": [_theirs("openai/gpt-5", "0.00000125", "0.00001", "0.000000125")]}) == 0
    said = capsys.readouterr().out
    assert "No preset's default model stops within 90 days." in said and "no longer lists" not in said


def test_check_that_gets_no_list_says_so(desk, capsys):
    def away() -> Any:
        raise OSError("no route")

    args = script.argparse.Namespace(file=desk.file)
    assert script.cmd_check(args, fetch=away) == 1
    assert "Nothing was compared: no route" in capsys.readouterr().err
    assert script.cmd_check(args, fetch=lambda: {"error": "x"}) == 1


def test_check_asks_with_no_key_and_names_only_the_script(monkeypatch):
    asked = []

    class Answer:
        def __enter__(self): return self
        def __exit__(self, *_a): return None
        def geturl(self): return "https://openrouter.ai/api/v1/models"
        def read(self, _n): return b'{"data": []}'

    monkeypatch.setattr(script.urllib.request, "urlopen", lambda request, timeout: asked.append(request) or Answer())
    assert script.fetch_openrouter() == {"data": []}
    assert asked[0].full_url == "https://openrouter.ai/api/v1/models"
    assert {k.lower(): v for k, v in asked[0].header_items()} == {
        "accept": "application/json", "user-agent": "model_prices.py"}
    monkeypatch.setattr(Answer, "geturl", lambda self: "https://elsewhere.example/models")
    with pytest.raises(ValueError, match="another site"):
        script.fetch_openrouter()


def test_diff_says_what_changed_in_plain_words(tmp_path, capsys):
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    then = {"from": "2027-01-01", **dict(zip(PRICES, (2.0, 12.0, None), strict=True))}
    old.write_text(script.render([
        _line(), _line(model="gone"), _line(model="same"), _line(model="stops"), _line(model="blind"),
        _line(model="cache", price=(1.0, 5.0, None)), _line(model="soon"), _line(model="ends")]), encoding="utf-8")
    new.write_text(script.render([
        _line(price=(1.0, 10.0, 0.125)), _line(model="same", read_on="2026-12-17"), _line(model="stops", retired=True),
        _line(model="blind", vision=False), _line(model="cache", price=(1.0, 5.0, 0.1)), _line(model="soon", then=then),
        _line(model="ends", deprecated_on="2027-01-14"),
        _line(model="added", price=(None, None, None))]), encoding="utf-8")
    assert script.main(["diff", str(old), str(new)]) == 0
    said = capsys.readouterr().out
    assert said.splitlines() == [
        "New (1):", "- openai:added: price not known", "",
        "Price changed (2):", "- openai:cache: cached input from not known to $0.1",
        "- openai:gpt-5: input from $1.25 to $1 (20% less)", "",
        "Announced change (1):", "- openai:soon: from 2027-01-01: input $2, output $12", "",
        "Last day (1):", "- openai:ends: 2027-01-14", "",
        "Retired (1):", "- openai:stops", "",
        "No longer listed (1):", "- openai:gone (it was input $1.25, output $10, cached input $0.125)", "",
        "Other facts (1):", "- openai:blind: does not see images", "",
        "Read again, the same price: 1.", ""]
    assert script.main(["diff", str(new), str(new)]) == 0
    assert capsys.readouterr().out.strip() == "Nothing changed."
    assert script.main(["diff", str(old), str(tmp_path / "none.json")]) == 1


def test_the_script_needs_the_standard_library_only(tmp_path):
    """Run with no site packages and no environment: what a person has before
    they set Kazma up."""
    ran = subprocess.run(
        [sys.executable, "-I", "-S", str(SCRIPT), "diff", str(script.prices.PRICE_FILE), str(script.prices.PRICE_FILE)],
        cwd=tmp_path, capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stderr
    assert re.search("Nothing changed", ran.stdout)
