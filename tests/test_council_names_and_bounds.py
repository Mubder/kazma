"""What one seat reads of the others, and the closing's bound.

* A seat that names itself or its maker ("As Grok, built by xAI", "I'm
  Claude", "أنا جيميني") never reaches the others by that name: the rules
  tell every seat not to name itself, and the names of every seat's model
  family and maker are replaced, as whole words, in both languages
  (control: with no family table the names come through).
* A maker's name is a seat's only where that maker makes one of the seats:
  "Google Docs" stays "Google Docs" in a council with no Google model, and
  is hidden in one with Gemini (both decided and tested). A word that only
  contains a name ("Claudette", "Geminids") stays.
* A final view's prompt stays within the bound the closing's share was
  kept for, even when a model's answer is full of role tokens the fence
  lengthens (control: fencing such text grows it past its own length).
* A council moved mid-turn arrives with nothing held: its turn's
  reservation is counted, at its worst case, and the council holds none.
"""

from __future__ import annotations

import pytest
from kazma_core.council import points, prompts, spend, store


def _seats(*, google: bool = True):
    seats = [
        {"letter": "A", "provider": "openai", "model": "gpt-5.1", "label": "gpt-5.1", "status": "active"},
        {"letter": "B", "provider": "xai", "model": "grok-4.7", "label": "grok-4.7", "status": "active"},
        {"letter": "C", "provider": "anthropic", "model": "claude-opus-5-5", "label": "claude-opus-5-5",
         "status": "active"},
    ]
    if google:
        seats.append({"letter": "D", "provider": "google", "model": "gemini-3.8-flash",
                      "label": "gemini-3.8-flash", "status": "active"})
    return seats


def _read_by_a(said: dict[str, str], *, language: str = "en", google: bool = True) -> str:
    seats = _seats(google=google)
    letters = {s["letter"] for s in seats}
    state = {
        "council": {"subject": "Cloud booking?", "language": language},
        "seats": seats,
        "messages": [
            {"id": f"m{i}", "seq": i, "round": 1, "kind": "opening", "seat": k, "state": "done", "text": v,
             "gist": v, "addressed_to": "", "author": ""}
            for i, (k, v) in enumerate(said.items(), start=1) if k in letters],
    }
    return prompts.turn_messages(state, [], "A", 2, read_up_to=10)[-1]["content"]


def test_a_seat_naming_itself_or_its_maker_reaches_the_others_as_a_letter():
    prompt = _read_by_a({
        "B": "As Grok, built by xAI, I think the clinic should wait.",
        "C": "I'm Claude, made by Anthropic, and I disagree.",
        "D": "Speaking as Gemini, a Google model: the cloud is fine.",
    })
    for leaked in ("Grok", "xAI", "Claude", "Anthropic", "Gemini", "Google", "grok-4.7"):
        assert leaked not in prompt, leaked
    assert "As Seat B" in prompt and "I'm Seat C" in prompt and "as Seat D" in prompt


def test_arabic_self_names_are_hidden_too():
    prompt = _read_by_a({
        "B": "بصفتي غروك من إكس إيه آي أرى أن ننتظر.",
        "C": "أنا كلود، وأخالف الانتقال.",
        "D": "وجيميني يرى أن السحابة مناسبة.",
    }, language="ar")
    for leaked in ("غروك", "كلود", "جيميني"):
        assert leaked not in prompt, leaked
    assert "المقعد B" in prompt and "المقعد C" in prompt


def test_google_docs_stays_unless_google_makes_a_seat():
    said = {"B": "They already use Google Docs and a Claudette font; the Geminids are tonight."}
    without = _read_by_a(said, google=False)
    assert "Google Docs" in without and "Claudette" in without and "Geminids" in without
    with_gemini = _read_by_a(said, google=True)
    assert "Google Docs" not in with_gemini and "Docs" in with_gemini
    assert "Claudette" in with_gemini and "Geminids" in with_gemini


def test_control_with_no_family_table_the_names_come_through(monkeypatch):
    monkeypatch.setattr(prompts, "FAMILIES", ())
    prompt = _read_by_a({"B": "As Grok, I think the clinic should wait."})
    assert "Grok" in prompt


def test_every_seat_is_told_not_to_name_itself_in_both_languages():
    for lang, words in (("en", "Never name yourself"), ("ar", "لا تذكر اسمك")):
        system = prompts.opening_messages({"language": lang, "subject": "x"}, "A", 3)[0]["content"]
        assert words in system, lang


# ── The closing's bound ─────────────────────────────────────────────────


def _role_token_close_prompt() -> tuple[int, int]:
    seats = _seats()
    marker = "<|a|>"  # a role token a model may write; the fence redacts it longer
    pts, pos = [], []
    for n in range(1, store.MAX_POINTS + 1):
        pts.append({"number": n, "version": 1, "name": (marker * 6)[:store.NAME_CHARS], "statement": "s",
                    "opened_by": "B", "round": 1, "message_id": "m1"})
        for s in seats:
            pos.append({"point": n, "version": 1, "seat": s["letter"], "stance": "agree", "why": "",
                        "round": 2, "message_id": "m2", "kind": "open"})
    own = (marker * 400)[:prompts.OWN_CHARS_CLOSE]
    state = {
        "council": {"subject": "x" * 4000, "language": "en"},
        "seats": seats,
        "messages": [{"id": "m9", "seq": 9, "round": 2, "kind": "full", "seat": "A", "state": "done",
                      "text": own, "gist": "", "addressed_to": "", "author": ""}],
    }
    summaries = points.point_summaries(pts, pos, seats)
    return prompts.prompt_chars(prompts.close_messages(state, summaries, "A")), prompts.close_prompt_bound()


def test_a_closing_prompt_full_of_role_tokens_stays_within_its_bound():
    chars, bound = _role_token_close_prompt()
    assert chars <= bound, (chars, bound)
    price = spend.Price(10.0, 40.0)
    keep_usd, keep_tokens = spend.close_reserve([price] * 4, bound)
    one_usd, one_tokens = spend.reservation(price, chars, spend.CLOSE_MAX_TOKENS)
    assert 4 * one_usd <= keep_usd + 1e-12 and 4 * one_tokens <= keep_tokens


def test_control_the_fence_lengthens_role_tokens():
    from kazma_core.safety.prompt_fence import format_untrusted_block

    text = "<|a|>" * 300
    overhead = len(format_untrusted_block("x", source="council:own")) - 1
    assert len(format_untrusted_block(text, source="council:own")) > len(text) + overhead


# ── A council moved mid-turn ────────────────────────────────────────────


def test_a_council_moved_mid_turn_arrives_holding_nothing():
    from kazma_core.spaces import space_move

    store.create_council(tenant="default", asker="owner", council_id="cmovetest01", title="t", subject="s",
                         language="en", seats=[{"letter": x, "provider": "p", "model": "m"} for x in "AB"],
                         max_rounds=0, cap_usd=1.0, cap_tokens=1_000_000, close_reserve_usd=0.0,
                         close_reserve_tokens=0, sealed_view="", settings={}, driver="tok")
    info = store.begin_turn("cmovetest01", "tok", kind="opening", round_no=1, seat="A", provider="p", model="m",
                            reserve_usd=0.6, reserve_tokens=10_000)
    with store._connection() as conn:
        council = dict(conn.execute("SELECT * FROM councils WHERE id='cmovetest01'").fetchone())
        msg = dict(conn.execute("SELECT * FROM council_messages WHERE id=?", (info["id"],)).fetchone())
    council = space_move._STOPS[("council.db", "councils")](council, {})
    msg = space_move._STOPS[("council.db", "council_messages")](msg, {})
    with store._connection() as conn:
        cols = [c for c in council if c != "id"]
        conn.execute(f"UPDATE councils SET {', '.join(f'{c} = ?' for c in cols)} WHERE id = 'cmovetest01'",
                     [council[c] for c in cols])
        cols = [c for c in msg if c != "id"]
        conn.execute(f"UPDATE council_messages SET {', '.join(f'{c} = ?' for c in cols)} WHERE id = ?",
                     [msg[c] for c in cols] + [info["id"]])
    state = store.load_state("default", "owner", "cmovetest01")
    c = state["council"]
    cut = next(m for m in state["messages"] if m["id"] == info["id"])
    assert cut["state"] == "cut" and cut["estimated"] and cut["cost_usd"] == pytest.approx(0.6)
    assert c["reserved_usd"] == 0 and c["reserved_tokens"] == 0
    assert c["spent_usd"] == pytest.approx(0.6) and c["estimated"]
    # Its person continues it here: what is left of the cap is usable.
    assert store.resume("default", "owner", "cmovetest01", "tok2")
    assert store.begin_turn("cmovetest01", "tok2", kind="opening", round_no=1, seat="A", provider="p", model="m",
                            reserve_usd=0.39, reserve_tokens=1000) is not None
