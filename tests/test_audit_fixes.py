"""Tests for audit-fix regressions: self-improvement prompt cap and L4 vec0 schema."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kazma_core.skills.self_improvement import (
    _MAX_DELTA_CHARS,
    _MAX_EVOLUTION_BLOCKS,
    _MAX_SYSTEM_PROMPT_CHARS,
    _cap_evolution_prompt,
)


#: Lessons that say different things: two that say the same are merged
#: (decision 12), so "rule 1" and "rule 2" are one lesson now.
_WORDS = ("tables", "dates", "currency", "sources", "bullets", "arabic", "headings", "emoji",
          "units", "names", "links", "quotes", "summaries", "greetings", "numbers", "colours", "files")


class TestCapEvolutionPrompt:
    """Verify the self-improvement prompt cannot grow without bound."""

    def test_first_delta_appended(self) -> None:
        base = "You are a helpful worker."
        delta = "\n\n[SelfImprovement] Be concise."
        out = _cap_evolution_prompt(base, delta)
        assert out.startswith(base)
        assert out.count("[SelfImprovement]") == 1

    def test_multiple_deltas_accumulate(self) -> None:
        base = "Soul."
        out = base
        for i in range(3):
            out = _cap_evolution_prompt(out, f"\n\n[SelfImprovement] rule about {_WORDS[i]}")
        assert out.count("[SelfImprovement]") == 3

    def test_blocks_capped_at_max(self) -> None:
        base = "Soul."
        out = base
        for i in range(_MAX_EVOLUTION_BLOCKS + 5):
            out = _cap_evolution_prompt(out, f"\n\n[SelfImprovement] rule about {_WORDS[i]}")
        # Only the most recent _MAX_EVOLUTION_BLOCKS blocks are kept.
        assert out.count("[SelfImprovement]") == _MAX_EVOLUTION_BLOCKS

    def test_total_length_capped(self) -> None:
        base = "Soul."
        out = base
        for i in range(20):
            out = _cap_evolution_prompt(out, f"\n\n[SelfImprovement] {('y' * 500)}")
        assert len(out) <= _MAX_SYSTEM_PROMPT_CHARS + len(base) + _MAX_DELTA_CHARS

    def test_runaway_single_delta_refused_not_cut(self) -> None:
        """Re-pointed for FA-212 (2026-11): a lesson past the per-lesson cap is
        refused whole -- half a lesson in every prompt says something else."""
        base = "Soul."
        huge = "\n\n[SelfImprovement] " + ("x" * 9000)
        out = _cap_evolution_prompt(base, huge)
        assert out == base
        assert "[SelfImprovement]" not in out

    def test_no_marker_delta_wrapped(self) -> None:
        base = "Soul."
        out = _cap_evolution_prompt(base, "plain advice")
        assert out.count("[SelfImprovement]") == 1

    def test_empty_delta_noop(self) -> None:
        base = "Soul.\n\n[SelfImprovement] keep me"
        assert _cap_evolution_prompt(base, "") == base


class _Refiner:
    """A Meta-Refiner that answers one lesson (no lesson without one, FA-212)."""

    def __init__(self, lesson: str) -> None:
        self.lesson = lesson

    async def chat(self, messages):
        from types import SimpleNamespace

        return SimpleNamespace(content=self.lesson)


class TestSelfImprovementErrorStatus:
    """WorkerResult uses status='error'; SI must not skip failure analysis."""

    @pytest.mark.asyncio
    async def test_error_status_not_skipped(self) -> None:
        from kazma_core.skills.self_improvement import SelfImprovementSkill

        class Stage:
            def __init__(self) -> None:
                self.status = "error"
                self.role = "core"
                self.output = ""
                self.error = "boom"
                self.duration_ms = 10

        si = SelfImprovementSkill(enabled=True)

        # Stub memory + LLM so the test never touches network or HF
        with (
            patch(
                "kazma_core.memory.recall.search",
                side_effect=RuntimeError("no memory"),
            ),
            patch(
                "kazma_core.skills.self_improvement._llm_for_delta",
                return_value=_Refiner("Check the input before retrying."),
            ),
        ):
            result = await si.analyze(
                "core", "fix the bug", [Stage()], "failed"
            )

        # Must NOT be the old bug: skip / No failed stages
        assert result.get("action") == "mutate", result
        assert result.get("delta")
        assert "No failed stages" not in (result.get("reason") or "")
        # The failure analysis ran: a correction from the failed stage.
        assert "correction from 1 failures" in (result.get("reason") or "")

    @pytest.mark.asyncio
    async def test_success_path_still_mutates(self) -> None:
        from kazma_core.skills.self_improvement import SelfImprovementSkill

        class Stage:
            def __init__(self) -> None:
                self.status = "completed"
                self.role = "core"
                self.output = "done"
                self.error = ""
                self.duration_ms = 5

        si = SelfImprovementSkill(enabled=True)
        with (
            patch(
                "kazma_core.memory.recall.search",
                side_effect=RuntimeError("no memory"),
            ),
            patch(
                "kazma_core.skills.self_improvement._llm_for_delta",
                return_value=_Refiner("Keep the summary short."),
            ),
        ):
            result = await si.analyze(
                "core", "ship it", [Stage()], "completed"
            )
        assert result.get("action") == "mutate", result


class TestConfigReadAliases:
    """Verify config_read resolves alias keys like agent.model and agent.provider.

    Since aa866ae58 the aliases name the model the turn runs on
    (``runtime.running_model``), read from the model registry -- outside a
    turn, the install's default as the registry resolves it -- never the raw
    ``registry.active_model`` key (a chat on another model was told the
    install's). This test wrote only that key, into a registry already made
    on another profile, and failed on main from 7cac6143a on.
    ``tests/test_running_model.py`` holds the turn-pinned cases.
    """

    @pytest.mark.asyncio
    async def test_config_read_agent_model_alias(self, tmp_path, monkeypatch) -> None:
        import json
        from kazma_core.config_store import ConfigStore, set_config_store
        from kazma_core.model_registry import ModelRegistry
        from kazma_core.agent.tool_registry import LocalToolRegistry

        store = ConfigStore(db_path=str(tmp_path / "settings.db"))
        set_config_store(store)
        registry = ModelRegistry(store)
        registry.upsert_provider({"name": "deepseek", "base_url": "https://api.deepseek.com/v1",
                                  "models": ["deepseek-v4-flash"], "enabled": True})
        registry.set_active_provider("deepseek", model="deepseek-v4-flash")
        monkeypatch.setattr("kazma_core.model_registry._registry", registry)
        try:
            reg = LocalToolRegistry(include_builtins=True)
            answers = {}
            for key in ("agent.model", "agent.provider"):
                res_raw = await reg.execute("config_read", {"key": key})
                answers[key] = (json.loads(res_raw["content"])
                                if isinstance(res_raw, dict) and "content" in res_raw
                                else json.loads(res_raw))
        finally:
            store.close()
        assert answers["agent.model"].get("status") == "set"
        assert answers["agent.model"].get("value") == "deepseek-v4-flash"
        assert answers["agent.provider"].get("value") == "deepseek"
        assert answers["agent.model"].get("install_default") == "deepseek:deepseek-v4-flash"


class TestReadSystemLogsFallbacks:
    """read_system_logs reads the file the server writes (paths.log_file()).

    It used to guess (~/.kazma, the workspace) and found nothing on the live
    install (2026-10-16); tests/test_log_readers_read_the_written_log.py
    holds the rule.
    """

    @pytest.mark.asyncio
    async def test_read_system_logs_finds_file(self, tmp_path, monkeypatch) -> None:
        from kazma_skills.native.system_health_monitor.tools import read_system_logs

        log_file = tmp_path / "kazma.log"
        log_file.write_text("2026-07-28 [INFO] Test log line 1\n2026-07-28 [INFO] Test log line 2\n")
        monkeypatch.setenv("KAZMA_LOG_FILE", str(log_file))

        res = await read_system_logs(lines=10)
        assert "Test log line" in res


class TestWSChatConnectHitlScan:
    """Verify WebSocket connection handler scans graph checkpoint for pending HITL interrupts on connect."""

    @pytest.mark.asyncio
    async def test_ws_chat_scans_hitl_on_connect(self) -> None:
        from unittest.mock import AsyncMock, MagicMock
        from kazma_ui.routes.ws_chat import create_ws_chat_router

        mock_graph = MagicMock()
        mock_snapshot = MagicMock()
        mock_snapshot.next = ("ToolWorker",)
        mock_task = MagicMock()
        mock_intr = MagicMock()
        mock_intr.value = {"type": "hitl_approval", "tool": "file_delete", "args": {"path": "smoke"}}
        mock_task.interrupts = [mock_intr]
        mock_snapshot.tasks = [mock_task]
        mock_graph.aget_state = AsyncMock(return_value=mock_snapshot)

        mock_ws = AsyncMock()
        mock_ws.query_params = {}
        # A real handshake's headers: the socket's space is read from them
        # (Spaces S1-08), and a mock's attribute reads as a named space.
        mock_ws.headers = {}
        mock_ws.receive_text = AsyncMock(side_effect=Exception("Done"))

        router = create_ws_chat_router(graph_getter=lambda: mock_graph)
        endpoint = None
        for route in router.routes:
            if getattr(route, "path", "") == "/ws/chat/{session_id}":
                endpoint = route.endpoint
                break

        assert endpoint is not None

        mock_store = MagicMock()
        mock_sess = MagicMock()
        mock_sess.thread_id = "test-thread-123"
        mock_store.get.return_value = mock_sess
        mock_store.thread_is_exclusive.return_value = True

        with patch("kazma_ui.auth.get_websocket_principal", return_value={"tenant_id": "default"}), \
             patch("kazma_ui.routes.ws_chat.get_session_manager", return_value=mock_store):
            try:
                await endpoint(mock_ws, "test-session-123")
            except Exception:
                pass

            # Verify send_json was called with status_update (paused_for_approval) event on connect
            calls = [c.args[0] for c in mock_ws.send_json.call_args_list if isinstance(c.args[0], dict)]
            approval_calls = [c for c in calls if c.get("type") == "status_update" and c.get("data", {}).get("status") == "paused_for_approval"]
            assert len(approval_calls) >= 1
            assert approval_calls[0].get("data", {}).get("tool") == "file_delete"


class TestCostBreakerUserInteraction:
    """Verify CostCircuitBreaker unhalts and refreshes budget on user interaction."""

    def test_record_user_interaction_unhalts_and_refreshes(self) -> None:
        from kazma_core.cost_breaker import CostCircuitBreaker

        breaker = CostCircuitBreaker(max_cost=0.50, silence_window_seconds=300)
        breaker.record_cost(0.60)
        breaker.last_user_interaction = 0.0  # long ago
        assert breaker.should_halt() is True

        breaker.record_user_interaction()
        assert breaker.is_halted is False
        assert breaker.should_halt() is False
        assert breaker.current_cost == 0.0

