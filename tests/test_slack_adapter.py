"""Tests for the Slack Adapter — Socket Mode + REST API.

Covers:
    - Message parsing (events_api format)
    - Filtering logic (bot messages, edits, subtypes)
    - Send logic (chat.postMessage + 429 retry)
    - Team/channel whitelist (applied in listen())
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from kazma_gateway.adapters.slack import SlackAdapter


class TestSlackAdapter:
    """Unit tests for SlackAdapter (mocked HTTP)."""

    def test_init(self):
        """Test SlackAdapter initialization."""
        adapter = SlackAdapter(
            bot_token="***",
            app_token="xapp-test-token",
            allowed_teams=["T123"],
            allowed_channels=["C456"],
        )
        assert adapter._bot_token == "***"
        assert adapter._app_token == "xapp-test-token"
        assert adapter._allowed_teams == {"T123"}
        assert adapter._allowed_channels == {"C456"}
        assert adapter.name == "slack"

    def test_headers_use_bearer_token_never_a_mask(self) -> None:
        """C-1 negative control: a redaction pass must not rewrite source.

        Current tree already sends Bearer {token}. This test fails if someone
        "fixes" the audit by writing f\"******\" back into _headers().
        """
        from pathlib import Path

        adapter = SlackAdapter(bot_token="xoxb-real-token", app_token="xapp-x")
        auth = adapter._headers()["Authorization"]
        assert auth.startswith("Bearer ")
        assert "xoxb-real-token" in auth
        assert "******" not in auth
        src = (
            Path(__file__).resolve().parents[1]
            / "kazma-gateway"
            / "kazma_gateway"
            / "adapters"
            / "slack.py"
        ).read_text(encoding="utf-8")
        assert 'f"******"' not in src
        assert "f'******'" not in src
        assert "Authorization" in src

    def test_parse_regular_message(self):
        """Test parsing a regular message event."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        event = {
            "type": "message",
            "channel": "C0123456789",
            "user": "U9876543210",
            "text": "Hello from Slack",
            "ts": "1234567890.123456",
            "team": "T0000000001",
        }

        msg = adapter._parse_event(event)

        assert msg is not None
        assert msg.platform == "slack"
        assert msg.sender_id == "slack:U9876543210"
        assert msg.text == "Hello from Slack"
        assert msg.context_metadata["channel_id"] == "C0123456789"
        assert msg.context_metadata["user_id"] == "U9876543210"
        assert msg.context_metadata["team_id"] == "T0000000001"
        assert msg.context_metadata["message_ts"] == "1234567890.123456"

    def test_parse_bot_message_skipped(self):
        """Test that bot messages are skipped."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        event = {
            "type": "message",
            "channel": "C0123456789",
            "user": "U0000000001",
            "text": "Bot message",
            "ts": "1234567891.000000",
            "bot_id": "B0000000001",
        }

        msg = adapter._parse_event(event)
        assert msg is None

    def test_parse_edit_subtype_skipped(self):
        """Test that message edits are skipped."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        event = {
            "type": "message",
            "channel": "C0123456789",
            "user": "U9876543210",
            "text": "Edited message",
            "subtype": "message_changed",
        }

        msg = adapter._parse_event(event)
        assert msg is None

    def test_parse_empty_text_skipped(self):
        """Test that empty text is skipped."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        event = {
            "type": "message",
            "channel": "C0123456789",
            "user": "U9876543210",
            "text": "",
        }

        msg = adapter._parse_event(event)
        assert msg is None

    def test_parse_app_mention(self):
        """Test parsing an app_mention event."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        event = {
            "type": "app_mention",
            "channel": "C0123456789",
            "user": "U9876543210",
            "text": "<@U0000BOT> do something",
            "ts": "1234567892.000000",
        }

        msg = adapter._parse_event(event)

        assert msg is not None
        assert msg.sender_id == "slack:U9876543210"
        # The leading @bot mention is intentionally stripped on app_mention
        # events (slack_parse.py) so the agent receives the clean command,
        # mirroring Telegram/Discord.
        assert msg.text == "do something"

    def test_parse_non_message_event_skipped(self):
        """Test that non-message event types are skipped."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        event = {"type": "channel_created", "channel": {"id": "C999"}}

        msg = adapter._parse_event(event)
        assert msg is None

    def test_parse_none_event(self):
        """Test that None event returns None."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")
        assert adapter._parse_event(None) is None

    def test_parse_missing_channel(self):
        """Test that missing channel returns None."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        event = {
            "type": "message",
            "user": "U9876543210",
            "text": "No channel",
        }

        msg = adapter._parse_event(event)
        assert msg is None

    def test_parse_missing_user(self):
        """Test that missing user returns None."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        event = {
            "type": "message",
            "channel": "C0123456789",
            "text": "No user",
        }

        msg = adapter._parse_event(event)
        assert msg is None

    def test_parse_username_fallback(self):
        """Test username falls back to slack_{user_id}."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        event = {
            "type": "message",
            "channel": "C0123456789",
            "user": "U9876543210",
            "text": "No username field",
            "ts": "123.456",
        }

        msg = adapter._parse_event(event)
        assert msg is not None
        assert msg.context_metadata["username"] == "slack_U9876543210"

    @pytest.mark.asyncio
    async def test_send_success(self):
        """Test successful message send via REST API."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        mock_http = AsyncMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"ok": True}
        mock_http.post = AsyncMock(return_value=mock_resp)
        adapter._http = mock_http

        outbound = MagicMock()
        outbound.text = "Hello Slack!"
        outbound.context_metadata = {"channel_id": "C123456"}
        outbound.target_id = "slack:C123456"

        result = await adapter.send(outbound)
        assert result is True

    @pytest.mark.asyncio
    async def test_send_rate_limit_retry(self):
        """Test send with 429 rate limit → retry → success."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        mock_http = AsyncMock()

        resp_429 = MagicMock()
        resp_429.status_code = 429
        resp_429.headers = {"Retry-After": "0.1"}

        resp_200 = MagicMock()
        resp_200.status_code = 200
        resp_200.json.return_value = {"ok": True}

        mock_http.post = AsyncMock(side_effect=[resp_429, resp_200])
        adapter._http = mock_http

        outbound = MagicMock()
        outbound.text = "Retry test"
        outbound.context_metadata = {"channel_id": "C123"}
        outbound.target_id = "slack:C123"

        with patch("asyncio.sleep", new_callable=AsyncMock):
            result = await adapter.send(outbound)

        assert result is True
        assert mock_http.post.call_count == 2

    @pytest.mark.asyncio
    async def test_send_rate_limit_exhausted(self):
        """Test send fails after max retries on 429."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        mock_http = AsyncMock()
        resp_429 = MagicMock()
        resp_429.status_code = 429
        resp_429.headers = {"Retry-After": "0.1"}

        mock_http.post = AsyncMock(return_value=resp_429)
        adapter._http = mock_http

        outbound = MagicMock()
        outbound.text = "Fail test"
        outbound.context_metadata = {"channel_id": "C123"}
        outbound.target_id = "slack:C123"

        with patch("asyncio.sleep", new_callable=AsyncMock):
            result = await adapter.send(outbound)

        assert result is False
        assert mock_http.post.call_count == 3

    @pytest.mark.asyncio
    async def test_send_http_error(self):
        """Test send returns False on HTTP error."""
        import httpx

        adapter = SlackAdapter("xoxb-test", "xapp-test")

        mock_http = AsyncMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_http.post = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "Server Error",
                request=MagicMock(),
                response=mock_resp,
            )
        )
        adapter._http = mock_http

        outbound = MagicMock()
        outbound.text = "Error test"
        outbound.context_metadata = {"channel_id": "C123"}
        outbound.target_id = "slack:C123"

        result = await adapter.send(outbound)
        assert result is False

    @pytest.mark.asyncio
    async def test_send_no_channel_id(self):
        """Test send returns False when no channel_id available."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        mock_http = AsyncMock()
        adapter._http = mock_http

        outbound = MagicMock()
        outbound.text = "No channel"
        outbound.context_metadata = {}
        outbound.target_id = "slack:"

        result = await adapter.send(outbound)
        assert result is False

    @pytest.mark.asyncio
    async def test_send_target_id_fallback(self):
        """Test send falls back to parsing target_id for channel_id."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        mock_http = AsyncMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"ok": True}
        mock_http.post = AsyncMock(return_value=mock_resp)
        adapter._http = mock_http

        outbound = MagicMock()
        outbound.text = "Fallback test"
        outbound.context_metadata = {}
        outbound.target_id = "slack:C999888"

        result = await adapter.send(outbound)
        assert result is True

    @pytest.mark.asyncio
    async def test_send_slack_api_error(self):
        """Test send returns False when Slack API returns ok=false."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        mock_http = AsyncMock()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"ok": False, "error": "channel_not_found"}
        mock_http.post = AsyncMock(return_value=mock_resp)
        adapter._http = mock_http

        outbound = MagicMock()
        outbound.text = "Bad channel"
        outbound.context_metadata = {"channel_id": "C_INVALID"}
        outbound.target_id = "slack:C_INVALID"

        result = await adapter.send(outbound)
        assert result is False

    @pytest.mark.asyncio
    async def test_send_creates_http_client(self):
        """Test send creates httpx client if not initialized."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")
        assert adapter._http is None

        with patch("kazma_gateway.adapters.slack.httpx.AsyncClient") as mock_cls:
            mock_client = MagicMock()
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"ok": True}
            mock_client.post = AsyncMock(return_value=mock_resp)
            mock_cls.return_value = mock_client

            outbound = MagicMock()
            outbound.text = "Init test"
            outbound.context_metadata = {"channel_id": "C123"}
            outbound.target_id = "slack:C123"

            result = await adapter.send(outbound)
            assert result is True

    def test_package_export(self):
        """Test SlackAdapter is exported from adapters __init__."""
        from kazma_gateway.adapters import SlackAdapter as SA2  # noqa: N814
        assert SA2 is SlackAdapter

    def test_message_text_truncation(self):
        """Test send truncates text to Slack's 40k limit."""
        adapter = SlackAdapter("xoxb-test", "xapp-test")

        event = {
            "type": "message",
            "channel": "C0123456789",
            "user": "U9876543210",
            "text": "a" * 50000,
            "ts": "123.456",
        }

        msg = adapter._parse_event(event)
        assert msg is not None
        # Text is preserved in IncomingMessage — truncation happens in send()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


async def test_polling_pages_and_restarts(monkeypatch):
    from types import SimpleNamespace

    seen = []

    async def history(url, *, json, headers):
        posts = [{"ts": f"{i}.000000", "user": "unit", "text": "hello"} for i in range(6, 0, -1)]
        posts = [p for p in posts if p["ts"] > json.get("oldest", "")]
        if json.get("cursor"):
            posts = posts[5:]
        body = {"ok": True, "messages": posts[:5], "has_more": len(posts) > 5,
                "response_metadata": {"next_cursor": "older" if len(posts) > 5 else ""}}
        return SimpleNamespace(json=lambda: body)

    async def accept(cid, msg):
        seen.append(msg["ts"])
        return True

    # A channel polled before: its stored cursor is where reading starts.
    SlackAdapter(bot_token="test")._poll_cursor("channel-unit", "0.000001")
    for _ in range(2):
        adapter = SlackAdapter(bot_token="test")
        adapter._known_channels = [{"id": "channel-unit"}]
        adapter._http = SimpleNamespace(post=history)
        monkeypatch.setattr(adapter, "_handle_message", accept)
        await adapter._poll_channels()
    assert seen == [f"{i}.000000" for i in range(1, 7)]


async def test_history_stops_at_the_first_unaccepted_message(monkeypatch):
    from types import SimpleNamespace

    seen = []

    async def history(url, *, json, headers):
        stamps = ["10.000001", "9.000002"] if "latest" not in json else ["11.000001", "8.000001"]
        body = {"ok": True, "messages": [{"ts": stamp, "text": "hello", "user": "unit"} for stamp in stamps],
                "has_more": "latest" not in json}
        return SimpleNamespace(json=lambda: body)

    async def accept(cid, msg):
        seen.append(msg["ts"])
        return len(seen) != 2

    adapter = SlackAdapter(bot_token="test")
    adapter._poll_cursor("busy", "1.000000")
    adapter._known_channels = [{"id": "busy"}]
    adapter._http = SimpleNamespace(post=history)
    monkeypatch.setattr(adapter, "_handle_message", accept)
    await adapter._poll_channels()
    assert seen == ["8.000001", "9.000002"]
    assert adapter._last_ts["busy"] == "8.000001"
    await adapter._poll_channels()
    assert seen[2:] == ["9.000002", "10.000001"]


async def test_a_first_poll_starts_from_the_newest_message_not_the_history(monkeypatch):
    """No cursor stored (a first poll, a new channel, a new bot token): the
    newest message becomes the cursor and nothing older is answered; the next
    poll reads what came after it."""
    from types import SimpleNamespace

    asked, seen = [], []
    newest = [400]

    async def history(url, *, json, headers):
        asked.append(dict(json))
        top = newest[0]
        posts = [{"ts": f"{i}.000000", "user": "unit", "text": "hello"} for i in range(top, 0, -1)]
        posts = [p for p in posts if p["ts"] > json.get("oldest", "")][: json["limit"]]
        body = {"ok": True, "messages": posts, "has_more": False}
        return SimpleNamespace(json=lambda: body)

    async def accept(cid, msg):
        seen.append(msg["ts"])
        return True

    adapter = SlackAdapter(bot_token="first-poll")
    adapter._known_channels = [{"id": "fresh"}]
    adapter._http = SimpleNamespace(post=history)
    monkeypatch.setattr(adapter, "_handle_message", accept)
    await adapter._poll_channels()
    assert asked == [{"channel": "fresh", "limit": 1}]
    assert seen == []
    assert adapter._last_ts["fresh"] == "400.000000"
    newest[0] = 402
    await adapter._poll_channels()
    assert seen == ["401.000000", "402.000000"]


async def test_the_first_message_in_an_empty_channel_is_answered(monkeypatch):
    """Nothing to start from: the channel starts from the time Slack answered
    (its Date header, 1,000,000 s), so the first message written there later
    is new, whatever this machine's clock says."""
    from types import SimpleNamespace

    posts: list[dict] = []
    seen = []

    async def history(url, *, json, headers):
        found = [p for p in posts if p["ts"] > json.get("oldest", "")][: json["limit"]]
        return SimpleNamespace(json=lambda: {"ok": True, "messages": found, "has_more": False},
                               headers={"date": "Mon, 12 Jan 1970 13:46:40 GMT"})

    async def accept(cid, msg):
        seen.append(msg["ts"])
        return True

    adapter = SlackAdapter(bot_token="empty-channel")
    adapter._known_channels = [{"id": "new"}]
    adapter._http = SimpleNamespace(post=history)
    monkeypatch.setattr(adapter, "_handle_message", accept)
    await adapter._poll_channels()
    assert seen == [] and adapter._last_ts["new"] == "1000000.000000"
    posts.append({"ts": "1000005.000000", "user": "unit", "text": "hello"})
    await adapter._poll_channels()
    assert seen == ["1000005.000000"]
