"""What the Council page says about money agrees with the store.

* After a restart the page reads the cut call at its worst case at once,
  exactly as the next write will count it, and the saved list agrees.
* Every place the page shows money marks a total counted at its worst
  case: the saved list ("up to", "about"), a message, the work panel and
  the costs table; a message counted at its reservation shows the tokens
  counted, never "0 tokens"; a turn refused before it was sent never says
  it was counted. In English and Arabic.
* A reservation let go leaves nothing behind: no float residue that a move
  then counts as an estimate.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from kazma_core.council import store, view

ROOT = Path(__file__).resolve().parents[1]


def _page_js() -> str:
    return (ROOT / "kazma-ui/kazma_ui/static/js/council.js").read_text(encoding="utf-8")


def _words(key: str) -> dict[str, str]:
    from kazma_ui.i18n.catalog.council import TRANSLATIONS

    return TRANSLATIONS[key]


def _council(cid: str, *, driver: str = "tok", cap: float = 1.0, keep: float = 0.0) -> None:
    store.create_council(tenant="default", asker="owner", council_id=cid, title="t", subject="s",
                         language="en", seats=[{"letter": x, "provider": "p", "model": "m"} for x in "AB"],
                         max_rounds=0, cap_usd=cap, cap_tokens=1_000_000, close_reserve_usd=keep,
                         close_reserve_tokens=0, sealed_view="", settings={}, driver=driver)


def _money(page: dict) -> tuple:
    c = page["council"]
    cut = [(m["id"], round(m["cost_usd"], 9), m["estimated"], m["counted_tokens"]) for m in page["messages"]
           if m["state"] == "cut"]
    seats = [(s["letter"], round(s["cost_usd"], 9), s["estimated"], s["tokens"]) for s in page["seats"]]
    return (round(c["spent_usd"], 9), c["spent_tokens"], c["estimated"], round(c["reserved_usd"], 9), cut, seats)


# ── A restart: the read agrees with the next write ──


def test_after_a_restart_the_page_reads_the_cut_call_as_the_next_write_counts_it():
    _council("corph", driver="deadboot:1234", keep=0.1)
    info = store.begin_turn("corph", "deadboot:1234", kind="opening", round_no=1, seat="A", provider="p",
                            model="m", reserve_usd=0.4, reserve_tokens=9000)
    assert info is not None
    page = view.page_state(store.load_state("default", "owner", "corph"))
    assert page["council"]["status"] == "paused" and page["council"]["pause_reason"] == "interrupted"
    assert page["council"]["spent_usd"] == pytest.approx(0.4) and page["council"]["estimated"] is True
    cut = [m for m in page["messages"] if m["state"] == "cut"]
    assert len(cut) == 1 and cut[0]["cost_usd"] == pytest.approx(0.4) and cut[0]["estimated"] is True
    before = _money(page)
    listed = next(r for r in store.list_councils("default", "owner") if r["id"] == "corph")
    assert listed["spent_usd"] == pytest.approx(0.4) and listed["estimated"]
    assert store.settle_orphans("default", "owner", "corph")
    after = view.page_state(store.load_state("default", "owner", "corph"))
    assert _money(after) == before


def test_a_dead_drivers_final_views_read_as_the_next_write_counts_them():
    _council("cshorph", driver="deadboot:1", keep=0.3)
    with store._connection() as conn:
        conn.execute("UPDATE councils SET status = 'closing', closing = 1 WHERE id = 'cshorph'")
    for seat in "AB":
        store.begin_turn("cshorph", "deadboot:1", kind="close", round_no=1, seat=seat, provider="p", model="m",
                         reserve_usd=0.15, reserve_tokens=400, closing=True)
    read = store.load_state("default", "owner", "cshorph")["council"]
    assert store.settle_orphans("default", "owner", "cshorph")
    written = store.load_state("default", "owner", "cshorph")["council"]
    for key in ("spent_usd", "reserved_usd", "share_left_usd", "share_left_tokens", "estimated"):
        assert read[key] == pytest.approx(written[key]), key
    assert written["share_left_usd"] == pytest.approx(0.3)


def test_control_a_live_driver_reads_its_call_in_flight_as_held_not_spent():
    _council("clive")
    store.begin_turn("clive", "tok", kind="opening", round_no=1, seat="A", provider="p", model="m",
                     reserve_usd=0.4, reserve_tokens=9000)
    token = store.new_driver_token()
    try:
        with store._connection() as conn:
            conn.execute("UPDATE councils SET driver = ? WHERE id = 'clive'", (token,))
        page = view.page_state(store.load_state("default", "owner", "clive"))
    finally:
        store.forget_token(token)
    assert page["council"]["spent_usd"] == 0 and page["council"]["reserved_usd"] == pytest.approx(0.4)


# ── The page's labels ──


def test_the_saved_list_reads_up_to_and_about():
    row = view.list_row({"id": "c1", "status": "done", "spent_usd": 0.4, "unpriced": 0, "estimated": 1,
                         "seats": [], "points": [], "positions": []})
    assert row["estimated"] is True
    js = _page_js()
    line = next(x for x in js.splitlines() if "sv-meta" in x and "r.spent_usd" in x)
    assert "r.estimated" in line, line
    for key in ("council.cost_up_to", "council.about", "council.at_least"):
        assert _words(key)["en"] and _words(key)["ar"]


def test_a_message_the_work_panel_and_the_costs_table_read_an_estimate_as_one():
    js = _page_js()
    assert "function msgMoney(m)" in js
    body = js[js.index("function msgMoney(m)"):]
    body = body[:body.index("\n  }\n")]
    assert "m.estimated" in body and "counted_tokens" in body, body
    panel = next(x for x in js.splitlines() if "council.no_price_on_record" in x and "s.cost_usd" in x)
    assert "s.estimated" in panel, panel
    table = js[js.index("function costsView()"):js.index("function result()")]
    assert "s.estimated" in table


def test_a_message_counted_at_its_reservation_has_its_tokens_counted():
    _council("clab")
    info = store.begin_turn("clab", "tok", kind="opening", round_no=1, seat="A", provider="p", model="m",
                            reserve_usd=0.3, reserve_tokens=9000)
    store.finish_turn("clab", info["id"], state="done", text="An answer.")  # the reply had no usage
    page = view.page_state(store.load_state("default", "owner", "clab"))
    m = next(x for x in page["messages"] if x["id"] == info["id"])
    assert m["state"] == "done" and m["estimated"] is True and m["cost_usd"] == pytest.approx(0.3)
    assert m["counted_tokens"] == 9000
    js = _page_js()
    body = js[js.index("function msgMoney(m)"):]
    assert "counted_tokens" in body[:body.index("\n  }\n")]


def test_a_turn_refused_before_it_was_sent_never_reads_as_counted():
    _council("cday")
    info = store.begin_turn("cday", "tok", kind="opening", round_no=1, seat="A", provider="p", model="m",
                            reserve_usd=0.3, reserve_tokens=9000)
    store.cut_message("cday", info["id"], note="daily_limit")  # refused before it was sent
    m = next(x for x in store.load_state("default", "owner", "cday")["messages"] if x["id"] == info["id"])
    assert m["state"] == "cut" and m["cost_usd"] == 0 and not m["estimated"]
    js = _page_js()
    cut = js[js.index("function cutWords(m)"):]
    cut = cut[:cut.index("\n  }\n")]
    assert "council.cut_unsent" in cut and "m.estimated" in cut, cut
    for lang in ("en", "ar"):
        assert _words("council.cut_unsent")[lang] and _words("council.cut_ended")[lang]
    assert "counted at the most" not in _words("council.cut_unsent")["en"]
    assert "بأقصى" not in _words("council.cut_unsent")["ar"]


# ── No residue ──


def test_released_reservations_leave_nothing_held():
    from kazma_core.spaces import space_move

    _council("cfloat", cap=2.0)
    a = store.begin_turn("cfloat", "tok", kind="opening", round_no=1, seat="A", provider="p", model="m",
                         reserve_usd=0.1, reserve_tokens=100)
    b = store.begin_turn("cfloat", "tok", kind="opening", round_no=1, seat="B", provider="p", model="m",
                         reserve_usd=0.2, reserve_tokens=100)
    for info in (a, b):  # both settled exactly, with a usage report
        store.finish_turn("cfloat", info["id"], state="done", text="x", tokens_in=10, tokens_out=10, cost_usd=0.01)
    c = store.load_state("default", "owner", "cfloat")["council"]
    assert not c["estimated"]
    assert c["reserved_usd"] == 0, repr(c["reserved_usd"])
    moved = space_move._STOPS[("council.db", "councils")](dict(c), {})
    assert moved["estimated"] == 0


def test_a_move_counts_a_residue_below_a_cent_fraction_as_nothing():
    from kazma_core.spaces import space_move

    row = {"status": "paused", "spent_usd": 0.02, "spent_tokens": 40, "reserved_usd": 2.7e-17,
           "reserved_tokens": 0, "estimated": 0}
    moved = space_move._STOPS[("council.db", "councils")](dict(row), {})
    assert moved["estimated"] == 0 and moved["spent_usd"] == pytest.approx(0.02)
