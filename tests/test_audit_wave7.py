"""Wave 7: correctness hygiene (M-1/M-2, M-4..M-8, M-12/M-13, M-14 leftover)."""

from __future__ import annotations

import inspect
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kazma_core.llm_provider import (
    LLMError,
    _http_status_is_transient,
    _inband_stream_error_is_transient,
)


def test_retry_fallback_status_is_transient() -> None:
    """M-1: 429/5xx stay transient; 400 stays permanent."""
    assert _http_status_is_transient(503) is True
    assert _http_status_is_transient(429) is True
    assert _http_status_is_transient(400) is False
    assert _http_status_is_transient(None) is True


def test_inband_sse_error_parses_status() -> None:
    """M-2: LiteLLM-style in-band 429 is transient; 400 is not."""
    assert _inband_stream_error_is_transient({"status": 429, "message": "slow"}, "slow") is True
    assert _inband_stream_error_is_transient({"code": 503}, "overloaded") is True
    assert _inband_stream_error_is_transient({"status": 400, "message": "bad schema"}, "bad") is False
    err = LLMError("LLM stream error: rate limit", transient=True)
    assert err.transient is True


def test_snapshot_loop_uses_spawn_background() -> None:
    """M-4: callee retains the task so app.py can discard the return."""
    from kazma_core.time_travel import start_snapshot_maintenance_loop

    src = inspect.getsource(start_snapshot_maintenance_loop)
    assert "spawn_background" in src
    assert "asyncio.create_task(_loop())" not in src.replace(" ", "")


def test_kb_crawl_uses_spawn_background() -> None:
    """M-6: /kb crawl and refresh must not discard create_task. They start
    through ``crawl_jobs.run_in_background``, the one starter of a
    background crawl, which retains the task by ``spawn_background``."""
    from kazma_core.web_acquire import crawl_jobs

    src = Path("kazma-gateway/kazma_gateway/agent_handler/commands.py").read_text(
        encoding="utf-8"
    )
    assert 'run_in_background(prepared[0], _run(), name=f"kb-{verb}:{job_id}")' in src
    assert "spawn_background(coro, name=name)" in inspect.getsource(crawl_jobs.run_in_background)
    assert "create_task(" not in src.replace(" ", "")


def test_slack_and_discord_output_ids() -> None:
    """M-7: slack C… / discord snowflake; telegram still int-only."""
    from kazma_gateway.agent_handler.swarm_dispatch import _parse_output_target_suffix

    clean, ov = _parse_output_target_suffix("x -> slack:C0123ABC")
    assert clean == "x"
    assert ov == {"platform": "slack", "chat_id": "C0123ABC", "enabled": True}

    snow = "123456789012345678"
    clean, ov = _parse_output_target_suffix(f"x -> discord:{snow}")
    assert ov is not None
    assert ov["chat_id"] == snow

    clean, ov = _parse_output_target_suffix("x -> telegram:abc")
    assert ov is None
    assert clean == "x -> telegram:abc"


def test_fork_writes_full_state_not_just_messages() -> None:
    """M-8: fork persists the whole snapshot, and chat_id never enters it.

    The write lives in ``checkpoint_payload_from_snapshot``. Gateway fork
    calls ``apply_snapshot_to_thread`` with that payload. A messages-only
    dict is not the checkpoint update.
    """
    from kazma_core.time_travel import checkpoint_payload_from_snapshot

    src = Path("kazma-gateway/kazma_gateway/agent_handler/graph.py").read_text(
        encoding="utf-8"
    )
    fork = src.split("async def _handle_fork", 1)[1].split("async def ", 1)[0]
    # Re-pointed 2026-10-14 (Time Travel TT-07/TT-G1): the gateway fork is
    # the one fork routine every surface calls (``thread_rewind.fork_thread``),
    # which writes the whole snapshot through ``apply_snapshot_to_thread``.
    assert "fork_thread(" in fork and "new_thread_id=new_thread_id" in fork
    service = Path("kazma-ui/kazma_ui/thread_rewind.py").read_text(encoding="utf-8")
    service_fork = service.split("async def fork_thread", 1)[1].split("\nasync def ", 1)[0]
    assert "apply_snapshot_to_thread(graph, record.get_state(), new_id)" in service_fork
    assert 'aupdate_state(new_config, {"messages": state.get("messages", [])})' not in fork
    assert "active_thread" in fork  # comment: do not overwrite

    payload = checkpoint_payload_from_snapshot(
        {
            "thread_id": "source",
            "messages": [{"role": "user", "content": "hi"}],
            "scratchpad": {"draft": "kept"},
            "last_model": "model-a",
            "_gateway": {
                "thread_id": "source",
                "chat_id": "999",
                "user_id": "operator",
                "message_id": "7",
            },
        },
        "fork-thread",
    )
    assert payload["messages"][0]["content"] == "hi"
    assert payload["scratchpad"] == {"draft": "kept"}
    assert payload["last_model"] == "model-a"
    assert payload["thread_id"] == "fork-thread"
    assert set(payload) >= {"messages", "scratchpad", "last_model", "_gateway"}
    assert "chat_id" not in payload["_gateway"]
    assert "user_id" not in payload["_gateway"]
    assert "message_id" not in payload["_gateway"]
    assert payload["_gateway"]["thread_id"] == "fork-thread"


def test_pg_dump_stale_hours_tracks_cadence() -> None:
    """M-14: stale threshold is cadence + slack, not a frozen 26h."""
    from kazma_core.backup.universal import _pg_dump_stale_hours
    from kazma_core.memory.worker_bootstrap import _BACKUP_EXPORT_INTERVAL_HOURS

    assert _pg_dump_stale_hours() == float(_BACKUP_EXPORT_INTERVAL_HOURS) + 2.0
    assert _pg_dump_stale_hours() < 26.0


def test_plain_log_unparseable_is_skipped() -> None:
    """M-13: undated lines must not count as in-window firings. The readers
    share one line reader since 2026-11-16 (observability.log_lines): a line
    with no time of its own is no record at all."""
    from kazma_core.observability.log_lines import read_app_line, read_guard_line

    assert read_app_line("not-a-date [universal-backup] restic local snapshot ok") is None
    assert read_guard_line('{"event": "guard.restarting"}') is None


def test_sensitive_shells_and_telegram_webhook_open() -> None:
    """M-14: /documents and /scheduled gated; telegram webhook open-prefix."""
    from kazma_ui.auth import ALWAYS_OPEN_PREFIXES, is_always_open, is_sensitive_path

    assert is_sensitive_path("/documents") is True
    assert is_sensitive_path("/scheduled") is True
    assert any(p.startswith("/api/webhooks/telegram") for p in ALWAYS_OPEN_PREFIXES)
    assert is_always_open("/api/webhooks/telegram") is True


def test_search_top_k_clamped() -> None:
    src = Path("kazma-ui/kazma_ui/documents_api.py").read_text(encoding="utf-8")
    assert "min(top_k, 50)" in src
    assert 'rate_limit("documents"' in src
    assert 'rate_limit("chat_upload"' in Path(
        "kazma-ui/kazma_ui/routes_chat_upload.py"
    ).read_text(encoding="utf-8")


def test_embedder_rebuild_spawn_background() -> None:
    src = Path("kazma-ui/kazma_ui/settings.py").read_text(encoding="utf-8")
    assert "spawn_background(_run()" in src
    assert "loop.create_task(_run())" not in src


def test_voice_uses_safe_error() -> None:
    src = Path("kazma-ui/kazma_ui/routes_voice.py").read_text(encoding="utf-8")
    assert "safe_error" in src
    ws = Path("kazma-ui/kazma_ui/routes_voice_ws.py").read_text(encoding="utf-8")
    assert "_cancel_utterance" in ws.split("finally:")[1]


@pytest.mark.asyncio
async def test_slack_prefetch_fills_bytes_without_token_in_meta() -> None:
    """M-5: adapter downloads url_private with bot token; token stays off the Attachment."""
    from kazma_gateway.adapters.slack import SlackAdapter
    from kazma_gateway.gateway import Attachment, IncomingMessage

    adapter = SlackAdapter(bot_token="xoxb-secret")

    # The adapter streams with a 20 MB cap instead of buffering a whole
    # response, so a mocked `http.get` is never called and the attachment came
    # back with data=None. Mock the API it actually uses: an async context
    # manager whose response yields chunks.
    class _Resp:
        headers = {"Content-Length": "7"}

        def raise_for_status(self):
            return None

        async def aiter_bytes(self, chunk_size=65536):
            yield b"PNG"
            yield b"DATA"

    class _Stream:
        def __init__(self, *a, **kw):
            captured["args"] = a
            captured["kwargs"] = kw

        async def __aenter__(self):
            return _Resp()

        async def __aexit__(self, *exc):
            return False

    captured: dict = {}
    http = MagicMock()
    http.stream = _Stream
    adapter._http = http

    msg = IncomingMessage(
        platform="slack",
        sender_id="slack:U1",
        text="pic",
        attachments=[
            Attachment(
                kind="image",
                mime="image/png",
                filename="x.png",
                url="https://files.slack.com/files-pri/x.png",
                meta={"source": "slack"},
            )
        ],
    )
    out = await adapter._prefetch_private_files(msg)
    assert out.attachments[0].data == b"PNGDATA"
    assert out.attachments[0].url is None
    assert "xoxb-secret" not in str(out.attachments[0].meta)
    headers = captured["kwargs"]["headers"]
    assert headers["Authorization"].startswith("Bearer xoxb-")
    assert captured["args"][0] == "GET"
