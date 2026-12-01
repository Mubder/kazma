"""Deployment root confinement for workspace selection, creation and switching."""
from __future__ import annotations

import os
from pathlib import Path


def validate_root(path: Path, *, listing: bool = False) -> Path:
    """Validate a proposed root without changing the active workspace binding.

    Never a folder inside Kazma's own install, nor one that holds it
    (2026-12-01: the live workspace was the install folder, and Kazma's tools
    edited its running code): the projects folder's rule
    (``projects_folder.path_problem``). *listing* is the folder-name
    suggestions' check, which may pass through a folder holding the install
    (a user's home) on the way to a project, never into the install."""
    root = path.resolve()
    from kazma_core.workspace.projects_folder import path_problem, problem_words

    problem = path_problem(str(root))
    if problem == "inside_install" or (problem == "holds_install" and not listing):
        raise PermissionError(f"Workspace path cannot be used: {problem_words(problem)}.")
    allowed = os.environ.get("KAZMA_WORKSPACE_ROOT", "").strip()
    from kazma_core.safety.deployment_policy import configured_workspace_roots, policy_read_failures

    try:
        configured = configured_workspace_roots()
    except policy_read_failures() as exc:
        raise PermissionError("Workspace root policy is unavailable; access refused.") from exc
    from kazma_core.security.boot_guard import env_flag

    production = env_flag("KAZMA_PRODUCTION")
    if production and not allowed and not configured:
        raise PermissionError(
            "KAZMA_WORKSPACE_ROOT or Settings security.workspace_roots is required in production. "
            "Configure the allowed workspace directories."
        )
    if allowed:
        if not Path(allowed).is_absolute():
            raise PermissionError("KAZMA_WORKSPACE_ROOT must be absolute.")
        try:
            root.relative_to(Path(allowed).resolve())
        except ValueError:
            raise PermissionError("Workspace path is outside the allowed workspace root.") from None
    if configured and not any(root.is_relative_to(parent) for parent in configured):
        raise PermissionError("Workspace path is outside the configured workspace roots.")
    return root
