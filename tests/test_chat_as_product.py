"""Chat-as-product UI overhaul — ID contract + chrome (no chat.js rewrite)."""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_CHAT = _ROOT / "kazma-ui" / "kazma_ui" / "templates" / "chat.html"
_BASE = _ROOT / "kazma-ui" / "kazma_ui" / "templates" / "base.html"
_SIDEBAR = _ROOT / "kazma-ui" / "kazma_ui" / "templates" / "components" / "sidebar.html"
_V5 = _ROOT / "kazma-ui" / "kazma_ui" / "static" / "css" / "kazma.v5.css"
_CHAT_JS = _ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "chat.js"

_IDS = (
    "chat-input",
    "send-btn",
    "chat-messages",
    "model-selector",
    "capacity-status",
    "session-cost",
    "session-tokens",
    "context-size",
    "capacity-bar",
    "voice-btn",
    "voice-live-btn",
    "attach-btn",
    "file-input",
    # "thinking-indicator" was here: the inert hidden node the Live
    # Task Card had already replaced. Both are gone
    # (docs/plans/UNIFIED_TURN_BLOCK.md §3) — the turn header is a
    # slot inside the assistant bubble, so it has no page-level id to
    # be unique about.
    # "new-session-btn" and "session-search" were here: one search and one
    # New Chat, both in the header (owner, 10 Dec). The header's search
    # narrows the list; this chip shows the words and clears them.
    "session-list",
    "session-filter",
)


def test_load_bearing_ids_unique() -> None:
    from tests._sidebar_markup import rendered_sidebar

    html = _CHAT.read_text(encoding="utf-8") + rendered_sidebar(active_page="chat")
    for eid in _IDS:
        needle = f'id="{eid}"'
        assert html.count(needle) == 1, f"{eid} must appear once (hidden OK)"
    assert 'data-cap="/yolo"' in html
    assert 'data-cap="/long on"' in html
    assert "chat-model-bar" in html
    assert 'class="composer-chrome"' in html
    assert 'class="capacity-group session-metrics"' in html


def test_capacity_row_visible_not_hidden_behind_popover() -> None:
    """Desktop from 821 px (12 Dec phone exception). Operator decision 2026-08-27: the FULL capacity row (budget status +
    mode pills + Reset + session usage) is a visible toolbar under the text
    field — the ⋯ composer-more popover that hid it is removed."""
    html = _CHAT.read_text(encoding="utf-8")
    assert 'class="composer-more"' not in html
    assert "composer-more-toggle" not in html
    assert 'id="capacity-bar"' in html
    chrome_at = html.find('class="composer-chrome"')
    cap_at = html.find('id="capacity-bar"')
    assert 0 <= chrome_at < cap_at, "capacity-bar must live inside .composer-chrome"


def test_immersive_chat_class_on_layout() -> None:
    base = _BASE.read_text(encoding="utf-8")
    v5 = _V5.read_text(encoding="utf-8")
    assert "is-chat" in base
    assert ".app-layout.is-chat .chat-container" in v5


def test_chat_keeps_page_header() -> None:
    """Operator decision 2026-08-27: chat shows the page header — it carries
    the language toggle and unifies the look across pages. The immersive
    hide rule must NOT come back."""
    v5 = _V5.read_text(encoding="utf-8")
    assert ".app-layout.is-chat .page-header { display: none; }" not in v5


def test_session_filter_contained() -> None:
    """RTL regression (2026-08-27): the sessions search input overflowed the
    sidebar in Arabic. The input is gone (owner, 10 Dec); the chip that
    shows the header search's words keeps the same containment: it never
    grows past the column, and a long query is cut with an ellipsis."""
    css = _V5.parent.joinpath("kazma.css").read_text(encoding="utf-8")
    chip = css.split(".session-filter {")[1].split("}")[0]
    assert "min-width: 0;" in chip and "max-width: 100%;" in chip
    text = css.split(".session-filter-text {")[1].split("}")[0]
    assert "text-overflow: ellipsis;" in text


def test_one_search_and_one_new_chat() -> None:
    """Owner, 10 Dec: the Sessions panel's own search and New Chat are gone;
    the header's are the only ones."""
    from tests._sidebar_markup import rendered_sidebar

    html = _CHAT.read_text(encoding="utf-8") + rendered_sidebar(active_page="chat")
    assert 'id="session-search"' not in html
    assert 'id="new-session-btn"' not in html


def test_approval_card_never_eats_the_chat_pane() -> None:
    """2026-09-03: the approval card filled the whole chat.

    ``.hitl-approval-card { flex: 1 1 100% }`` was written for
    ``.message-content`` — a wrapping flex ROW, where the 100% basis is what
    puts the card on its own line instead of sharing it with the reasoning
    panel. The store-driven fallback card is a direct child of ``.chat-main``,
    a flex COLUMN: there ``flex-grow: 1`` means grow-to-fill, so the card took
    the entire pane and squeezed the transcript to a 24px sliver (measured in
    a real browser).
    """
    css = _V5.parent.joinpath("kazma.css").read_text(encoding="utf-8")
    # Anchor on the rule's own comment: ".hitl-approval-card {" also
    # matches earlier variant blocks.
    base = css.split("NEVER grow by default", 1)[1].split("}", 1)[0]
    assert "flex: 0 0 auto;" in base, "the card grows by default again"
    assert "flex: 1 1 100%;" not in base
    # ...but inside a bubble it must still claim the whole line.
    line = css.split(".message-content > .hitl-approval-card,", 1)[1].split("}", 1)[0]
    assert "flex: 1 1 100%;" in line
    # ...and the docked fallback strip is capped, so a long argument list
    # scrolls inside the card instead of pushing the transcript out.
    dock = css.split(".chat-main > .hitl-approval-card {", 1)[1].split("}", 1)[0]
    assert "max-height:" in dock
    assert "overflow-y: auto;" in dock


def test_transcript_wider_measure_small_side_margins() -> None:
    """Operator decision 2026-08-27: the inner chat column was too slim —
    message measure widened to 96ch and the 12vw side slab reduced to a
    small clamp() margin."""
    v5 = _V5.read_text(encoding="utf-8")
    css = _V5.parent.joinpath("kazma.css").read_text(encoding="utf-8")
    assert "max-width: min(100%, 96ch);" in v5
    assert "72ch" not in v5
    assert "clamp(16px, 3vw, 40px)" in css
    assert "clamp(64px, 12vw, 180px)" not in css


def test_sidebar_shows_every_destination_grouped() -> None:
    """Chat and Workspace lead; the others are visible under headings.

    This asserted the opposite until 2026-09-14: four links plus a
    `<details class="nav-more">` holding twelve. Two thirds of the product
    behind a click labelled "More". The operator asked for all of it shown and
    categorised.

    The 2026-08-26 lesson it also carried is kept: no inline display style
    inside the nav. That revert happened because `display:flex` on the
    `<details>` node beat the UA's closed-details hiding — a rule about how
    fragile display toggling in this nav is, which outlives the disclosure.
    """
    from kazma_ui.nav_menu import GROUPS

    from tests._sidebar_markup import nav_chunk, rendered_sidebar

    html = _SIDEBAR.read_text(encoding="utf-8")
    source = html.split("<nav")[1].split("</nav>")[0]
    assert "<details" not in source, "a disclosure is back in the nav"
    assert 'style="display:' not in source
    # Every destination, each under a heading: drawn from the one catalog
    # (kazma_ui/nav_menu.py) since 2026-12-04.
    assert GROUPS[0].title_key == "nav.primary"
    nav = nav_chunk(rendered_sidebar())
    assert nav.count('class="nav-link ') == 18  # Activity (Spaces S2-09), Council
    assert nav.count('class="nav-section-title"') >= 5


def test_reduced_motion_and_tap_target() -> None:
    v5 = _V5.read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in v5
    assert "var(--tap)" in v5
    assert "min-height: var(--tap)" in v5 or "min-height:var(--tap)" in v5.replace(" ", "")


def test_chat_js_untouched_by_overhaul_contract() -> None:
    """G10: this overhaul must not rewrite chat.js (IDs stay the contract)."""
    js = _CHAT_JS.read_text(encoding="utf-8")
    assert "model-selector" in js
    assert "capacity-bar" in js
    assert "data-cap" in js


def test_approval_card_recovered_when_stream_dies() -> None:
    """Incident 2026-08-27 ("no response on schedule/permission tasks"): a
    client refresh/tab switch drops the SSE stream BEFORE the HITL interrupt
    arrives, so `interrupted` stays false and the pending approval is never
    rendered — it then silently hits the 60s auto-deny. Recovery of the missed
    approval card must therefore fire on a truncated stream AND on SSE final
    failure, not only on a clean `interrupted` terminal frame."""
    js = _CHAT_JS.read_text(encoding="utf-8")
    # HITL_VIEW_MODEL E: truncated/interrupted catch-up must run even when
    # a frozen card makes the bubble look settled. hasLiveGate() is no
    # longer a reason to skip recoverMissedApproval.
    assert "(interrupted || truncated) && !_serverGenerating" in js
    assert "setTimeout(recoverMissedApproval, 800)" in js
    assert "setTimeout(recoverMissedApproval, 1200)" in js


def test_voice_tts_latch_survives_reload() -> None:
    """The mid-turn flicker is a page refresh, which reset the in-memory TTS
    latch and re-fired the yellow 'TTS unavailable' toast on every response.
    The latch must persist across reloads via sessionStorage."""
    voice = _CHAT_JS.parent / "voice.js"
    src = voice.read_text(encoding="utf-8")
    assert "sessionStorage.getItem('kazma_tts_unavailable')" in src
    assert "sessionStorage.setItem('kazma_tts_unavailable', '1')" in src
    assert "sessionStorage.removeItem('kazma_tts_unavailable')" in src


def test_streaming_paint_throttled_not_per_token() -> None:
    """The 'double vision' flicker (2026-08-27): onToken replaced the FULL
    accumulated markdown innerHTML on EVERY token event — measured 5,311 DOM
    mutations for one 150-word reply. Live paints stay coalesced (one render
    per 150 ms window) and now render FULL markdown (always-formatted
    streaming — safe once the status strip stopped flapping and scrolling
    became pin-to-bottom); plan fences are stripped live; the terminal flush
    renders the final formatted text exactly once."""
    js = _CHAT_JS.read_text(encoding="utf-8")
    assert "_LIVE_RENDER_MIN_MS = 150" in js
    assert "function _scheduleLiveTextPaint(textEl)" in js
    assert "_scheduleLiveTextPaint(textEl)" in js
    assert "function applyTurnEvent(ev)" in js
    assert "transformRenderedForPlan(KS.markdown(liveParts.prose))" in js
    assert "kz-planning" in js  # plan-only hop stays visible, not a blank nbsp
    assert "kazma-cot-restored" in js
    assert "function isPlanOnlyMessage(text)" in js
    assert "isPlanOnlyMessage(content)" in js
    assert "tryIngestPlanFromText(content)" in js
    assert "function _flushLiveTextPaint()" in js
    # The flush releases its target BEFORE painting (duplicate-terminal
    # guard, 2026-09-02) — the old "_paintLiveTextNow(_liveRenderEl, true)"
    # shape let a second transport's done repaint a closed turn.
    assert "_liveRenderEl = null" in js
    assert "_paintLiveTextNow(el, true)" in js


def test_user_bubble_renders_markdown() -> None:
    """Operator decision 2026-08-27: pasted formatted text in the USER bubble
    must render with the same rich pipeline as assistant replies (bold, code,
    tables, identical paragraph spacing). mdRender escapes all HTML
    internally, so pasted markup can never inject."""
    js = _CHAT_JS.read_text(encoding="utf-8")
    body = js.split("function renderUserContentHtml(", 1)[1].split("\n  function ", 1)[0]
    assert "KS.markdown(s)" in body, "user bubbles must use the shared markdown renderer"


def test_scroll_is_pin_to_bottom_not_forced() -> None:
    """scrollToBottom is called from ~20 sites (every token batch). Snapping
    unconditionally while other turn elements change height made the view
    bounce up/down during streaming (measured: 13 direction reversals and 18
    >30px jumps in one 25s stream) — perceived as flicker — and it fought a
    reader who scrolled up. Auto-scroll must respect the pin state; only send
    and session load force the jump."""
    js = _CHAT_JS.read_text(encoding="utf-8")
    assert "function _installScrollPinTracker()" in js
    assert "var _userPinnedToBottom = true;" in js
    assert "if (!_userPinnedToBottom) return; // reader scrolled up — don't fight them" in js
    assert "function scrollToBottomForce()" in js
    assert js.count("scrollToBottomForce();") >= 2  # send + session load


def test_no_in_flow_status_element_above_the_composer() -> None:
    """The composer must not be shoved down by a status element.

    The original contract was "toggle a class, never x-show": #thinking-
    indicator sat IN FLOW between the transcript and the composer, so
    x-show's display:none jumped the composer ~33px every time the strip
    appeared or vanished, and the streaming text bounced. The Live Task
    Card inherited the slot and the problem; docs/plans/UNIFIED_TURN_BLOCK.md
    §3 removes the slot itself.

    Nothing to toggle means nothing to jump — so what is asserted now is
    that neither element came back and that no Alpine display toggle is
    bound to a thinking flag anywhere in the page.
    """
    html = _CHAT.read_text(encoding="utf-8")
    assert 'id="thinking-indicator"' not in html
    assert 'id="live-task-card"' not in html
    assert 'x-show="$store.agent && $store.agent.isThinking"' not in html
    assert "isThinking" not in html, (
        "a status element is bound to the thinking flag again; if it sits "
        "above the composer it will jump on every toggle"
    )
    # The status line the reader actually sees is a slot in the turn.
    assert "modules/turn_presentation.js" in html


def test_status_strip_never_toggles_per_token() -> None:
    """#thinking-indicator sits IN-FLOW between transcript and composer: every
    hide/show shifts the composer ~33px and makes the streaming text bounce.
    onToken used to clear it on every token batch while heartbeats/plan
    events re-set it — constant flapping, perceived as the flicker. The strip
    must stay steady for the whole stream; only terminal paths may hide it."""
    js = _CHAT_JS.read_text(encoding="utf-8")
    on_token_body = js.split("onToken: function(data) {", 1)[1].split("onToolCall:", 1)[0]
    assert "_clearStatusStrip" not in on_token_body


def test_live_assistant_bubble_is_pinned_not_minted() -> None:
    """CoT ladder (2026-09-02): plan/status hops called createAssistantMessage
    whenever currentMsgEl was null, stacking one bubble per hop.

    Law: the only mint is _assistantBubbleForOpenTurn (reuse last assistant
    after the last user). Progress/HITL/token/error pin that bubble.
    """
    js = _CHAT_JS.read_text(encoding="utf-8")
    assert "function _pinLiveAssistantBubble(create)" in js
    assert "function _assistantBubbleForOpenTurn(create)" in js
    assert "if (!currentMsgEl) currentMsgEl = createAssistantMessage()" not in js
    # `create: false` looks only. A progress-only frame that minted a bubble
    # left a bare avatar + timestamp + reaction buttons with nothing in it —
    # the empty bubble every turn opened with.
    assert "return mayCreate ? createAssistantMessage() : null;" in js
    # The mint site moved. It was `ensureProgressPanel`, the pre-V2 progress
    # painter, removed in Phase 5 of UNIFIED_TURN_BLOCK.md as the last second
    # DOM writer. `renderTurn` owns the rule now and states it the same way:
    # a document with nothing to show does not get a bubble.
    assert "function ensureProgressPanel()" not in js, (
        "the legacy progress painter is back; it is a second DOM writer "
        "(plan §14.4) and this incident's rule would then live in two places"
    )
    body = js.split("function renderTurn(doc, meta)", 1)[1].split("\n  function ", 1)[0]
    assert "_bubbleForTurn(turnId, paintable)" in body, (
        "renderTurn no longer gates bubble creation on there being "
        "something to paint"
    )
    assert "createAssistantMessage()" not in body, (
        "renderTurn mints a bubble directly, bypassing the one mint site"
    )
    # Semantic HITL must send interrupt_id (registry claim) and not stick
    # on Resolving… after a 409.
    sem = js.split("Clarification Needed", 1)[1].split("function setCardState", 1)[0]
    assert "interrupt_id: data.interrupt_id" in sem
    assert "res.status === 409" in sem
