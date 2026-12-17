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
* A direct question reads as the store keeps it: one whose answer was cut
  by the person's daily limit waits, with its reason; one whose answer was
  cut when the council ended reads "Not answered: the council ended
  first" (control: one never started reads so too; one answered reads as
  answered).
* The costs table draws what is still kept back for the final views
  (``share_left_usd``), never the whole share on top of final views that
  counted it (control: before the closing it is the whole share).
* The cap panel says closing needs no more of the cap only while what is
  still kept back pays for every final view; otherwise it asks for a raise
  and offers no closing that Continue would refuse.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from kazma_core.council import store, view

from tests._council_page_js import me_note, needs_node, run_page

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


# ── A direct question reads as the store keeps it ──


def _question(cid: str) -> tuple[str, str]:
    token = store.new_driver_token()
    _council(cid, driver=token)
    q = store.add_me_message("default", "owner", cid, text="Why?", to="A", author="owner")
    return q["id"], token


def _page(cid: str) -> dict:
    return view.page_state(store.load_state("default", "owner", cid))


@needs_node
def test_a_question_whose_answer_the_daily_limit_refused_reads_as_waiting():
    qid, token = _question("cdl5")
    try:
        info = store.begin_turn("cdl5", token, kind="direct", round_no=1, seat="A", provider="p", model="m",
                                reserve_usd=0.3, reserve_tokens=9000, addressed_to=qid)
        # The engine's own path: the answer cut, then the question marked.
        store.cut_message("cdl5", info["id"], note="daily_limit")
        store.mark_waiting("cdl5", qid, "daily_limit")
        page = _page("cdl5")
        assert next(m for m in page["messages"] if m["id"] == qid)["notes"] == ["waiting_daily_limit"]
        assert me_note(page, qid) == "council.direct_waiting.daily_limit"
    finally:
        store.forget_token(token)


@needs_node
def test_a_question_whose_answer_was_cut_when_the_council_ended_reads_unanswered():
    qid, token = _question("cend5")
    try:
        store.begin_turn("cend5", token, kind="direct", round_no=1, seat="A", provider="p", model="m",
                         reserve_usd=0.3, reserve_tokens=9000, addressed_to=qid)
        assert store.finish_council("cend5", "cancelled", "ended_by_person", tenant="default", asker="owner")
        page = _page("cend5")
        assert [m["state"] for m in page["messages"] if m["kind"] == "direct"] == ["cut"]
        assert me_note(page, qid) == "council.direct_unanswered_ended"
    finally:
        store.forget_token(token)


@needs_node
def test_control_a_question_never_started_on_an_ended_council_reads_unanswered():
    qid, token = _question("cend6")
    store.forget_token(token)
    assert store.finish_council("cend6", "cancelled", "ended_by_person", tenant="default", asker="owner")
    assert me_note(_page("cend6"), qid) == "council.direct_unanswered_ended"


@needs_node
def test_control_a_question_answered_reads_as_answered_outside_the_round():
    qid, token = _question("cans6")
    try:
        info = store.begin_turn("cans6", token, kind="direct", round_no=1, seat="A", provider="p", model="m",
                                reserve_usd=0.3, reserve_tokens=9000, addressed_to=qid)
        store.finish_turn("cans6", info["id"], state="done", text="Because.", tokens_in=10, tokens_out=10,
                          cost_usd=0.001)
        assert store.finish_council("cans6", "cancelled", "ended_by_person", tenant="default", asker="owner")
        assert me_note(_page("cans6"), qid) == "council.me_direct_note"
    finally:
        store.forget_token(token)


# ── The costs table draws what is still kept back ──


def _table(page: dict) -> list[tuple[str, float]]:
    """The costs table's rows as the page draws them: (head, dollars)."""
    import re

    html = run_page(page, ("costs", "spentLine", "costsView"), "costsView()")
    rows = re.findall(r'<tr><th scope="row">(.*?)</th>.*?</td><td>(?:council\.up_to )?\$([0-9.]+)</td>', html)
    return [(head, float(amount)) for head, amount in rows]


def _closing(cid: str, token: str, *, counted: int) -> dict:
    store.create_council(tenant="default", asker="owner", council_id=cid, title="t", subject="s",
                         language="en", seats=[{"letter": x, "provider": "p", "model": "m"} for x in "AB"],
                         max_rounds=0, cap_usd=1.0, cap_tokens=1_000_000, close_reserve_usd=0.4,
                         close_reserve_tokens=10_000, sealed_view="", settings={}, driver=token)
    with store._connection() as conn:
        conn.execute("UPDATE councils SET status = 'closing', closing = 1 WHERE id = ?", (cid,))
    for x in "AB"[:counted]:
        info = store.begin_turn(cid, token, kind="close", round_no=2, seat=x, provider="p", model="m",
                                reserve_usd=0.2, reserve_tokens=5000, closing=True)
        store.finish_turn(cid, info["id"], state="done", text="Final.")  # no usage: counted at 0.2
    return view.page_state(store.load_state("default", "owner", cid))


@needs_node
def test_the_costs_table_never_draws_the_share_on_top_of_final_views_that_counted_it():
    token = store.new_driver_token()
    try:
        page = _closing("ckeep5", token, counted=2)
        c = page["council"]
        assert c["share_left_usd"] == 0 and c["spent_usd"] == pytest.approx(0.4)
        rows = _table(page)
        drawn = sum(v for _h, v in rows)
        # The table adds up to what the store holds: counted, held and kept back.
        assert drawn == pytest.approx(c["spent_usd"] + c["reserved_usd"] + c["share_left_usd"]), rows
        assert not [h for h, _v in rows if "council.kept_back" in h], rows
    finally:
        store.forget_token(token)


@needs_node
def test_control_before_the_final_views_the_whole_share_is_kept_back():
    token = store.new_driver_token()
    try:
        page = _closing("ckeep6", token, counted=0)
        kept = [v for h, v in _table(page) if "council.kept_back" in h]
        assert kept == [pytest.approx(0.4)] and page["council"]["share_left_usd"] == pytest.approx(0.4)
        # One final view counted: half of the share is still kept back.
        half = _closing("ckeep7", token, counted=1)
        assert [v for h, v in _table(half) if "council.kept_back" in h] == [pytest.approx(0.2)]
    finally:
        store.forget_token(token)


# ── The cap panel says what closing really needs ──


def _capped_page(*, spent: float, held: float, share_left: float, reason: str = "cap") -> dict:
    return {"council": {"status": "paused", "pause_reason": reason, "spent_usd": spent, "reserved_usd": held,
                        "cap_usd": 1.0, "close_reserve_usd": 0.3, "share_left_usd": share_left,
                        "at_least": False, "estimated": True, "spent_tokens": 0, "cap_tokens": 1_000_000},
            "seats": [{"letter": "A", "label": "m", "cost_known": True}], "messages": []}


@needs_node
def test_the_cap_panel_promises_closing_only_while_the_share_pays_for_it():
    lead = {"council.cap.lead": _words("council.cap.lead")["en"]}
    whole = run_page(_capped_page(spent=0.6, held=0.0, share_left=0.3), ("costs", "capped"), "capped()", words=lead)
    assert "council.cap.lead" in whole and "council.cap.lead_short" not in whole
    assert "$0.3000" in whole and "council.cap.close_go" in whole
    # A final view's first call was counted and it must be asked again.
    short = run_page(_capped_page(spent=0.85, held=0.0, share_left=0.3), ("costs", "capped"), "capped()",
                     words=lead)
    assert "council.cap.lead_short" in short and "council.cap.close_go" not in short
    assert "council.cap.raise_go" in short and "council.cap.end_go" in short
    for lang in ("en", "ar"):
        assert "{keep}" not in _words("council.cap.lead_short")[lang]
    assert "unless" in _words("council.cap.lead")["en"] and "إلا إذا" in _words("council.cap.lead")["ar"]
