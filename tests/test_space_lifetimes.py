"""Scope and cleanup checks across settings and background work."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from kazma_core.spaces import scope


def test_unbound_workspace():
    from kazma_core.stores.workspaces import WorkspaceStore

    with scope.as_if_enforced(), pytest.raises(scope.NoSpaceBound):
        WorkspaceStore._space()


def test_member_dashboard_hides_global_breaker(monkeypatch):
    from kazma_ui import dashboard

    monkeypatch.setattr(dashboard, "require_admin", lambda request: object())
    monkeypatch.setattr(dashboard, "_cost_breaker", SimpleNamespace(
        status=lambda: {"current_cost": 91, "seconds_since_user": 45}))
    monkeypatch.setattr(dashboard, "_get_metrics", lambda: {"total_cost": 3})
    monkeypatch.setattr(dashboard, "_get_trace_data", lambda: [])
    with scope.as_if_enforced(), scope.bind_scope("team", "member"):
        body = json.loads(dashboard.dashboard_status(SimpleNamespace()).body)
    assert body["cost"]["current"] == 3
    assert "seconds_since_user" not in body["circuit_breaker"]
