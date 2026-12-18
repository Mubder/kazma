from __future__ import annotations

from kazma_core.failover_backup import backup_status, suggest_backups
from kazma_core.model_registry import ModelRegistry


def test_backup_shared_name():
    class Registry(ModelRegistry):
        def __init__(self):
            self._active_provider = "groq"
            self._discovered_models = {}

        def list_providers(self):
            return [
                {"name": p, "preset": p, "models": ["shared"], "base_url": base}
                for p, base in [
                    ("groq", "https://api.groq.com/openai/v1"),
                    ("openrouter", "https://openrouter.ai/api/v1"),
                ]
            ]

        def get_active_profile(self):
            return {"provider": "groq", "model": "shared"}

        def get_provider(self, name):
            return next(r for r in self.list_providers() if r["name"] == name)

        def get_visible_models(self, name):
            return ["shared"]

        def resolve_provider_credentials(self, name):
            return self.get_provider(name)["base_url"], "dummy"

    r = Registry()
    row = backup_status(r, ["openrouter:shared"])[0]
    assert row["usable"] and not row["same_vendor"]
    assert "openrouter:shared" in [v["model"] for v in suggest_backups(r)]
