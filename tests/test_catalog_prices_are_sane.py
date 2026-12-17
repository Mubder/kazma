"""Kazma's own price tables hold input, output and cached input in their places.

Live, 6 Dec 2026: Model details read deepseek-flash at input $0.006 and
output $1.2 per million, output 200 times input. DeepSeek's pricing page
(api-docs.deepseek.com/quick_start/pricing, read 2026-12-11) lists flash at
$0.30 input (cache miss), $0.006 cached input (cache hit) and $1.2 output,
at peak; the input field held the cached price. The catalog now carries
DeepSeek's prices, and this gate reads every price Kazma ships (the
price list as the catalog and the clients' tables read it, an announced next
price among them) for the same mistake:

* cached input never costs more than input;
* output is never more than 20 times input (vendors price it 1-8 times).

Negative control: the price as live showed it is caught.
"""

from __future__ import annotations

from kazma_core import model_details
from kazma_core.model_prices import SHIPPED_PRICES, VENDOR_TABLES

#: Output above this many times input is a price in the wrong field.
MAX_OUTPUT_RATIO = 20.0


def _shipped_prices() -> list[tuple[str, float, float, float | None]]:
    rows = []
    for preset, models in model_details.CATALOG.items():
        for model, entry in models.items():
            if entry.get("input_per_1m") is None:
                continue
            rows.append((f"{preset}:{model}", float(entry["input_per_1m"]),
                         float(entry["output_per_1m"]), entry.get("cached_input_per_1m")))
            then = entry.get("then")
            if then:
                rows.append((f"{preset}:{model} from {then['from']}", float(then["input_per_1m"]),
                             float(then["output_per_1m"]), then["cached_input_per_1m"]))
    for style, table in VENDOR_TABLES.items():
        for model, price in table.items():
            rows.append((f"{style} table:{model}", float(price[0]), float(price[1]), None))
    return rows


def _wrong(name: str, inp: float, out: float, cached: float | None) -> str | None:
    if cached is not None and float(cached) > inp:
        return f"{name}: cached input {cached} above input {inp}"
    if inp > 0 and out / inp > MAX_OUTPUT_RATIO:
        return f"{name}: output {out} is {out / inp:.0f} times input {inp}"
    return None


def test_deepseek_flash_has_its_published_price() -> None:
    entry = model_details.CATALOG["deepseek"]["deepseek-flash"]
    if entry["read_on"] <= "2026-12-17":  # a later reading of the page may find another price
        assert (entry["input_per_1m"], entry["output_per_1m"], entry["cached_input_per_1m"]) == (0.30, 1.2, 0.006)
    assert entry["cached_input_per_1m"] < entry["input_per_1m"] < entry["output_per_1m"]
    legacy = model_details.CATALOG["deepseek"]["deepseek-v4-flash"]
    assert legacy["input_per_1m"] == entry["input_per_1m"]


def test_the_gate_reads_every_shipped_price() -> None:
    names = [row[0] for row in _shipped_prices()]
    assert "deepseek:deepseek-flash" in names and "anthropic table:claude-opus-4" in names
    priced = [f"{row['preset']}:{row['model'].lower()}" for row in SHIPPED_PRICES if row["input_per_1m"] is not None]
    assert len(names) > 20 and set(priced) <= set(names), names


def test_every_shipped_price_holds_its_fields_in_place() -> None:
    wrong = [w for w in (_wrong(*row) for row in _shipped_prices()) if w]
    assert wrong == []


def test_an_announced_next_price_is_read_too(monkeypatch) -> None:
    then = {"from": "2027-01-01", "input_per_1m": 0.006, "output_per_1m": 1.2, "cached_input_per_1m": None}
    monkeypatch.setattr(model_details, "CATALOG", {"deepseek": {"deepseek-flash": {
        "input_per_1m": 0.30, "output_per_1m": 1.2, "then": then}}})
    wrong = [w for w in (_wrong(*row) for row in _shipped_prices()) if w]
    assert len(wrong) == 1 and wrong[0].startswith("deepseek:deepseek-flash from 2027-01-01"), wrong


def test_control_the_price_live_showed_is_caught() -> None:
    assert _wrong("deepseek:deepseek-flash", 0.006, 1.2, None) is not None
    assert _wrong("deepseek:deepseek-flash", 0.006, 1.2, 0.30) is not None
