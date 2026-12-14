"""The chat owns the model picker. Settings owns the default."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_UI_DIR = Path(__file__).resolve().parent.parent / "kazma-ui" / "kazma_ui"
_TEMPLATES_DIR = _UI_DIR / "templates"
_STATIC_DIR = _UI_DIR / "static"
_JS_DIR = _STATIC_DIR / "js"


class TestStartupLlmHydration:
    """Startup runtime LLM settings should seed active provider profile via ModelRegistry."""

    def test_registry_active_profile_returns_model(self, tmp_path) -> None:
        """ModelRegistry.get_active_profile() returns the active model from config store."""
        from kazma_core.config_store import ConfigStore
        from kazma_core.model_registry import (
            initialize_model_registry,
            reset_model_registry,
        )

        db_path = str(tmp_path / "test.db")
        config_store = ConfigStore(db_path=db_path)
        config_store.set("llm.base_url", "https://api.deepseek.com/v1", category="model")
        config_store.set("llm.model", "deepseek-chat", category="model")
        config_store.set("llm.api_key", "test-api-key-placeholder", category="model")

        registry = initialize_model_registry(config_store)
        try:
            profile = registry.get_active_profile()
            assert profile["base_url"] == "https://api.deepseek.com/v1"
            assert profile["model"] == "deepseek-chat"
            assert profile["provider"] == "custom"  # no explicit provider set
        finally:
            reset_model_registry()

    def test_registry_set_active_provider(self, tmp_path) -> None:
        """ModelRegistry.set_active_provider() persists and returns normalized profile."""
        from kazma_core.config_store import ConfigStore
        from kazma_core.model_registry import (
            initialize_model_registry,
            reset_model_registry,
        )

        db_path = str(tmp_path / "test.db")
        config_store = ConfigStore(db_path=db_path)

        registry = initialize_model_registry(config_store)
        try:
            result = registry.set_active_provider(
                provider="openai",
                base_url="https://api.openai.com/v1",
                model="gpt-4o-mini",
                api_key="sk-test",
            )
            assert result["provider"] == "openai"
            assert result["model"] == "gpt-4o-mini"
            assert result["base_url"] == "https://api.openai.com/v1"
            assert result["api_key"] == "***"  # masked
        finally:
            reset_model_registry()


# ══════════════════════════════════════════════════════════════════════════
# Source-level checks: sidebar.html and app.js
# ══════════════════════════════════════════════════════════════════════════


def _template_owned(source: str) -> bool:
    import re

    shell = source.split("function installShell(app) {", 1)[1].split("export function kazmaApp", 1)[0]
    assert "function mount(" in shell
    return not re.search(r"\b(?:move|append|prepend|appendChild|insertBefore|replaceWith)\s*\(", shell)


def test_mount_never_reparents_controls():
    source = (_JS_DIR / "modules/components.js").read_text(encoding="utf-8")
    assert _template_owned(source)
    for operation in ("panels.push(move(model, target));", "target.appendChild(model);"):
        assert not _template_owned(source.replace("function mount(event) {", "function mount(event) {" + operation))


def test_model_ownership():
    sidebar = (_TEMPLATES_DIR / "components/sidebar.html").read_text(encoding="utf-8")
    chat = (_TEMPLATES_DIR / "chat.html").read_text(encoding="utf-8")
    source = (_JS_DIR / "modules/components.js").read_text(encoding="utf-8")
    assert "sidebar-model" not in sidebar and "install-default-model" not in sidebar
    assert "/api/provider/active" not in source and "/api/models/options" not in source
    assert chat.count('id="model-selector"') == chat.count('id="model-picker-btn"') == 1
    assert "model-picker-model" in chat and "is-backing" in chat


class TestProviderActiveEndpoint:
    """/api/provider/active must return a dict with a 'model' key."""

    @pytest.fixture
    def client(self) -> TestClient:
        from kazma_ui.app import create_app

        app = create_app()
        return TestClient(app)

    def test_provider_active_returns_200(self, client: TestClient) -> None:
        resp = client.get("/api/provider/active")
        assert resp.status_code == 200

    def test_provider_active_returns_model_key(self, client: TestClient) -> None:
        resp = client.get("/api/provider/active")
        data = resp.json()
        assert "model" in data, "/api/provider/active must return a 'model' key"


# ══════════════════════════════════════════════════════════════════════════
# Integration check: pages that include the sidebar return 200
# ══════════════════════════════════════════════════════════════════════════


class TestSidebarRendersOnPages:
    """Pages that include the sidebar must render successfully (200)."""

    @pytest.fixture
    def client(self) -> TestClient:
        from kazma_ui.app import create_app

        app = create_app()
        return TestClient(app)

    @pytest.mark.parametrize("route", ["/chat", "/settings", "/agents", "/dashboard"])
    def test_page_returns_200_with_sidebar(self, client: TestClient, route: str) -> None:
        resp = client.get(route)
        assert resp.status_code == 200
        # The sidebar component script must be loaded
        assert "sidebarComponent" in resp.text or "sidebar" in resp.text.lower()
