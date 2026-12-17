"""Every failed chat-app Test row says why, as a code (2026-12, the Kazma Guide).

A connector Test row was ``{"key", "ok", "detail"}``: why a row failed was
only in its English detail. Phase 0 of the Kazma Guide had to match those
words (``data/MAPPING.md``: "TELEGRAM_SENDER_DENIED -- requires the latest
check detail as well as its boolean. No stable reason enum") to tell a
refused sender from a refused token, and a reworded detail would have
silently changed the diagnosis.

Now a failed row carries ``reason``, one of ``connector_test.REASONS``:
``Checks.add`` refuses a failed row without one, or with a code not in the
list. Proved here:

* each Test's failures, driven through the real ``diagnose`` functions with
  stubbed platforms, carry the reason that says what happened -- the
  Telegram allowlist refusal ``sender_not_allowed``, the token
  ``token_refused``, a stopped connection ``not_listening``, Discord's hidden
  channel ``channel_hidden``, Slack's refused token ``token_refused``;
* a gate over the source: every ``add`` whose ``ok`` may be False passes a
  reason or the result of one of the shared pieces that return one;
* negative controls: a row added with ``ok=False`` and no reason raises; the
  gate finds a planted ``add("x", False, "...")``.
"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest

from kazma_gateway.connector_test import REASONS, Checks, allowlist_check, judge_message, listening
from tests.test_discord_receive_and_test import _good_routes as _dc_routes
from tests.test_discord_receive_and_test import _live as _dc_live
from tests.test_discord_receive_and_test import _run as _run_discord
from tests.test_telegram_slack_receive_and_test import _run_slack, _run_tg, _slack_live, _slack_routes, _tg_live, \
    _tg_routes

REPO = Path(__file__).resolve().parents[1]
GATEWAY = REPO / "kazma-gateway" / "kazma_gateway"
TEST_SOURCES = [GATEWAY / "connector_test.py",
                *(GATEWAY / "adapters" / f"{name}_diagnose.py" for name in ("telegram", "discord", "slack", "whatsapp"))]

#: The shared pieces whose result is spread into ``add`` and carries a reason.
REASON_GIVERS = frozenset({"judge_message", "allowlist_check", "listening", "command_registration", "_judge",
                           "_chat_problem", "_check_group", "_with_connection_count", "_judge_direct_messages"})


def _failed(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in result["checks"] if c["ok"] is False]


def _reasons(result: dict[str, Any]) -> dict[str, str]:
    return {c["key"]: c.get("reason", "") for c in _failed(result)}


def _all_failed_rows_have_known_reasons(result: dict[str, Any]) -> None:
    for row in _failed(result):
        assert row.get("reason") in REASONS, row


# ── each Test, driven through its real diagnose ──────────────────────────


def test_the_telegram_allowlist_refusal_is_sender_not_allowed() -> None:
    """Phase 0 scenario 17: the sender is outside Allowed User IDs."""
    result = _run_tg(_tg_routes(), live=_tg_live(), allowed=("99",))
    _all_failed_rows_have_known_reasons(result)
    assert _reasons(result)["latest"] == "sender_not_allowed", result["checks"]


@pytest.mark.parametrize("routes, live, group, key, reason", [
    (_tg_routes(**{"123:abc:getMe": (401, {"ok": False})}), _tg_live(), None, "token", "token_refused"),
    (_tg_routes(**{"123:abc:getMe": (500, {"ok": False, "description": "Server"})}), _tg_live(), None,
     "token", "platform_error"),
    (_tg_routes(**{"123:abc:getWebhookInfo": (200, {"ok": True, "result": {"url": "https://x.example/hook"}})}),
     _tg_live(), None, "receiving", "webhook_conflict"),
    (_tg_routes(**{"123:abc:getChat:7": (400, {"ok": False, "description": "Bad Request: chat not found"})}),
     _tg_live(), None, "chat", "chat_unknown"),
    (_tg_routes(**{"123:abc:getChat:7": (403, {"ok": False, "description": "Forbidden: bot was blocked"})}),
     _tg_live(), None, "chat", "chat_blocked"),
    (_tg_routes(**{"123:abc:getChatMember:-100": (200, {"ok": True, "result": {"status": "left"}})}),
     _tg_live(), {"enabled": True, "chat_id": -100}, "group", "not_in_chat"),
    (_tg_routes(), _tg_live(recent={"7:1": "user_not_allowed"}), None, "latest", "message_not_answered"),
    (_tg_routes(), _tg_live(recent={}), None, "latest", "message_not_received"),
    (_tg_routes(), None, None, "listening", "not_listening"),
    (_tg_routes(), _tg_live(connected=False), None, "listening", "connection_down"),
    (_tg_routes(), _tg_live(command_menus={"private": "mismatch"}), None, "commands", "commands_not_registered"),
], ids=["token-refused", "token-error", "webhook", "chat-unknown", "blocked", "group-left", "not-answered",
        "never-received", "not-listening", "down", "commands"])
def test_each_telegram_failure_names_its_reason(routes, live, group, key, reason) -> None:
    result = _run_tg(routes, live=live, group=group)
    _all_failed_rows_have_known_reasons(result)
    assert _reasons(result).get(key) == reason, result["checks"]


def test_a_telegram_sign_in_that_passes_with_no_connection_is_not_listening() -> None:
    """Phase 0 scenario 19: the token passes, Kazma's receiver is not running."""
    result = _run_tg(_tg_routes(), live=None)
    assert "token" not in _reasons(result)
    assert _reasons(result)["listening"] == "not_listening"


def test_the_discord_hidden_channel_is_channel_hidden() -> None:
    """Phase 0 scenario 20: the bot signs in and cannot see the channel."""
    routes = _dc_routes(**{"/channels/c1": (403, {"message": "Missing Access"})})
    result = _run_discord(routes, live=_dc_live())
    _all_failed_rows_have_known_reasons(result)
    assert _reasons(result)["channel"] == "channel_hidden", result["checks"]


@pytest.mark.parametrize("over, key, reason", [
    ({"/users/@me": (401, {"message": "401: Unauthorized"})}, "token", "token_refused"),
    ({"/channels/c1": (404, {"message": "Unknown Channel"})}, "channel", "channel_unknown"),
    ({"/applications/@me": (200, {"flags": 0})}, "message_text", "message_text_off"),
])
def test_each_discord_failure_names_its_reason(over, key, reason) -> None:
    result = _run_discord(_dc_routes(**over), live=_dc_live())
    _all_failed_rows_have_known_reasons(result)
    assert _reasons(result).get(key) == reason, result["checks"]


def test_the_slack_refused_token_is_token_refused() -> None:
    """Phase 0 scenario 21: Slack refuses the bot token."""
    result = _run_slack(_slack_routes(**{"auth.test": {"ok": False, "error": "invalid_auth"}}), live=_slack_live())
    _all_failed_rows_have_known_reasons(result)
    assert _reasons(result)["token"] == "token_refused", result["checks"]


@pytest.mark.parametrize("over, key, reason", [
    ({"apps.connections.open:": {"ok": False, "error": "not_allowed_token_type"}}, "app_token",
     "app_token_wrong_kind"),
    ({"apps.connections.open:": {"ok": False, "error": "invalid_auth"}}, "app_token", "app_token_refused"),
    ({"conversations.info:C1": {"ok": True, "channel": {"id": "C1", "name": "kazma", "is_member": False}}},
     "channel", "not_in_chat"),
    ({"conversations.info:C1": {"ok": False, "error": "channel_not_found"}}, "channel", "channel_unknown"),
])
def test_each_slack_failure_names_its_reason(over, key, reason) -> None:
    result = _run_slack(_slack_routes(**over), live=_slack_live())
    _all_failed_rows_have_known_reasons(result)
    assert _reasons(result).get(key) == reason, result["checks"]


def test_slack_could_not_be_reached_is_unreachable_not_refused() -> None:
    from kazma_gateway.adapters.slack_diagnose import diagnose

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no network")

    result = asyncio.run(diagnose("xoxb-t", allowed_users=["U1"], live=None, transport=httpx.MockTransport(down)))
    assert _reasons(result)["token"] == "unreachable", result["checks"]


def test_whatsapp_missing_settings_are_not_configured() -> None:
    from kazma_gateway.adapters.whatsapp_diagnose import diagnose

    result = asyncio.run(diagnose("token", phone_number_id="", app_secret="", verify_token="", public_url="",
                                  allowed_users=["96599991234"], live=None))
    _all_failed_rows_have_known_reasons(result)
    reasons = _reasons(result)
    assert reasons["token"] == "not_configured" and reasons["app_secret"] == "not_configured"
    assert reasons["webhook"] == "no_public_address" and reasons["listening"] == "not_listening"


@pytest.mark.parametrize("kw, reason", [
    ({"owner_ids": ["7"]}, "allowlist_empty"),
    ({}, "allowlist_empty"),
    ({"open_to_everyone": True}, "open_to_everyone"),
])
def test_the_allowlist_failures_name_their_reasons(kw, reason) -> None:
    ok, _detail, said = allowlist_check([], platform="Telegram", find_id="x", **kw)
    assert ok is False and said == reason


def test_the_shared_pieces_give_no_reason_when_nothing_failed() -> None:
    assert allowlist_check(["7"], platform="Telegram", find_id="x")[2] == ""
    assert listening(None, "Telegram", not_running="off")[2] == "not_listening"
    ok, _detail, reason = judge_message(message_id="1", author_id="7", who="u", stamp=None, live=None,
                                        allowed=["7"], place="p", platform="Telegram", never_hint="")
    assert ok is None and reason == ""


# ── the rule itself ─────────────────────────────────────────────────────


def test_a_failed_row_without_a_reason_raises() -> None:
    """Negative control: the row Phase 0 had to read by its words."""
    with pytest.raises(ValueError, match="without a reason"):
        Checks().add("latest", False, "is from someone not in Allowed User IDs")


def test_a_row_with_an_unknown_reason_raises() -> None:
    with pytest.raises(ValueError, match="unknown reason"):
        Checks().add("latest", False, "detail", "not_a_reason")


def test_a_failed_row_keeps_its_reason_and_link() -> None:
    checks = Checks()
    checks.add("direct_message", False, "detail", "sender_not_allowed", link="https://slack.com/x")
    checks.add("window", None, "worth knowing")
    assert checks.items == [
        {"key": "direct_message", "ok": False, "detail": "detail", "reason": "sender_not_allowed",
         "link": "https://slack.com/x"},
        {"key": "window", "ok": None, "detail": "worth knowing"},
    ]


def _unexplained_adds(source: str) -> list[int]:
    """Lines of ``add(...)`` calls whose ``ok`` may be False and that pass no
    reason: neither a fourth argument, a ``reason=`` keyword, nor the spread
    result of a piece that returns one."""
    out = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "add"):
            continue
        spread = [a for a in node.args if isinstance(a, ast.Starred)]
        if spread:
            inner = spread[0].value
            if isinstance(inner, ast.Await):
                inner = inner.value
            name = getattr(getattr(inner, "func", None), "id", "") or getattr(getattr(inner, "func", None), "attr", "")
            if name not in REASON_GIVERS:
                out.append(node.lineno)
            continue
        if len(node.args) < 2:
            continue
        ok = node.args[1]
        if isinstance(ok, ast.Constant) and ok.value is not False:
            continue  # True or None: worth knowing, nothing to explain
        if len(node.args) >= 4 or any(k.arg == "reason" for k in node.keywords):
            continue
        out.append(node.lineno)
    return out


def test_every_failed_row_in_the_source_names_a_reason() -> None:
    """The class gate: a branch no scenario above reaches is held too."""
    offenders = {str(path.relative_to(REPO)): lines for path in TEST_SOURCES
                 if (lines := _unexplained_adds(path.read_text(encoding="utf-8")))}
    assert not offenders, f"a Test row that may fail names no reason: {offenders}"
    adds = sum(source.count("add(") for source in (p.read_text(encoding="utf-8") for p in TEST_SOURCES))
    assert adds >= 40, "the gate reads no Test rows: is the source where it looks?"


def test_the_gate_finds_a_planted_row_without_a_reason() -> None:
    """Negative control (§28)."""
    planted = ("def t(checks, ok):\n"
               "    checks.add('token', False, 'refused')\n"
               "    checks.add('token', ok, 'maybe')\n"
               "    checks.add('fine', True, 'yes')\n"
               "    checks.add('x', *other(1))\n"
               "    checks.add('y', False, 'no', 'token_refused')\n")
    assert _unexplained_adds(planted) == [2, 3, 5]
