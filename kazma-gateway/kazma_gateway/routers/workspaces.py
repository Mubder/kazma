"""Workspace Router — CRUD API for managing multiple project workspaces.

Endpoints
---------
GET    /api/workspaces              — list all registered workspaces
POST   /api/workspaces/create       — create a new workspace on the filesystem
POST   /api/workspaces/switch       — switch to a different workspace dynamically
POST   /api/workspaces/delete       — unregister (+ optional on-disk delete)
GET    /api/workspaces/projects-folder       — the projects folder and its repos
POST   /api/workspaces/projects-folder       — keep another projects folder
POST   /api/workspaces/projects-folder/move  — make it the workspace (one click)

The projects folder (``kazma_core.workspace.projects_folder``) is where Kazma
creates and clones projects; a new workspace with no path is a folder in it,
and no workspace is ever inside Kazma's own install (``root_policy``).
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from kazma_core.errors import described_error, refusal_message, validation_error

logger = logging.getLogger(__name__)

__all__ = [
    "WorkspaceCreateRequest",
    "WorkspaceDeleteRequest",
    "WorkspaceSwitchRequest",
    "create_workspaces_router",
]


# ── Pydantic models ────────────────────────────────────────────────────

class WorkspaceCreateRequest(BaseModel):
    """Request body for creating/registering a workspace. With no *path*, a
    new folder for *name* in the projects folder; *init_git* makes it a git
    repository (a new project)."""
    name: str
    path: str = ""
    init_git: bool = False


class _ProjectsFolderRequest(BaseModel):
    """The projects folder to keep (empty: the default)."""

    path: str = Field(default="", max_length=1024)


class WorkspaceSwitchRequest(BaseModel):
    """Request body for switching active workspace."""
    workspace_id: str


class WorkspaceDeleteRequest(BaseModel):
    """Unregister a workspace; optionally wipe its directory on disk."""

    workspace_id: str
    delete_files: bool = Field(
        default=False,
        description="If true, also delete the workspace root directory (safe paths only).",
    )


def _clone_base_dirs() -> list[Path]:
    """Directories where cloned/user workspaces are allowed to be wiped: the
    projects folder (where clones and new projects land), and where clones
    landed before it: ``~/kazma-repos`` and the folder the retired
    ``KAZMA_CLONE_DIR`` names (the 538b42073 review, L7)."""
    bases: list[Path] = []
    from kazma_core.workspace.projects_folder import ProjectsFolderRefused, projects_folder

    try:
        bases.append(projects_folder())
    except (OSError, RuntimeError, ProjectsFolderRefused) as exc:
        logger.warning("[workspaces] the projects folder could not be read: %s", type(exc).__name__)
    bases.append((Path.home() / "kazma-repos").resolve())
    retired = os.environ.get("KAZMA_CLONE_DIR", "").strip()
    if retired:
        bases.append(Path(retired).expanduser().resolve())
    # Optional extra allow-root for custom layouts
    allow = os.environ.get("KAZMA_WORKSPACE_ROOT", "").strip()
    if allow:
        bases.append(Path(allow).expanduser().resolve())
    return bases


def _is_safe_to_delete_files(root: Path) -> tuple[bool, str]:
    """Return (ok, reason). Refuse home, roots, and the Kazma monorepo."""
    try:
        resolved = root.expanduser().resolve()
    except Exception as exc:
        logger.warning("[workspaces] cannot resolve %s: %s", root, exc)
        return False, f"Cannot resolve the path ({type(exc).__name__})."

    if not resolved.exists():
        return True, "path already absent"  # registry delete still useful

    # Hard blocks
    home = Path.home().resolve()
    if resolved == home:
        return False, "refusing to delete home directory"
    if resolved == Path("/") or (
        len(str(resolved)) <= 3 and str(resolved)[1:3] in (":\\", ":/")
    ):
        return False, "refusing to delete filesystem root"
    # Never delete parent of home
    try:
        if home.parent.resolve() == resolved:
            return False, "refusing to delete parent of home"
    except Exception:
        pass

    # Never wipe the running Kazma monorepo (cwd or install root with our pyproject)
    try:
        cwd = Path.cwd().resolve()
        if resolved == cwd:
            return False, "refusing to delete process cwd (likely Kazma host)"
        pyproj = resolved / "pyproject.toml"
        if pyproj.is_file():
            text = pyproj.read_text(encoding="utf-8", errors="replace")[:2000]
            if 'name = "kazma"' in text or "name = 'kazma'" in text:
                return False, "refusing to delete Kazma monorepo (pyproject name=kazma)"
    except Exception:
        pass

    # Must live under an allowed clone/base directory
    for base in _clone_base_dirs():
        try:
            resolved.relative_to(base)
            # Also refuse deleting the base itself
            if resolved == base:
                return False, f"refusing to delete clone base {base}"
            return True, f"under {base}"
        except ValueError:
            continue

    return (
        False,
        "path is outside the projects folder (and ~/kazma-repos / KAZMA_WORKSPACE_ROOT); "
        "unregister without delete_files, or move the clone under the allowlist",
    )


# ── Router factory ─────────────────────────────────────────────────────

def create_workspaces_router() -> APIRouter:
    """Return an APIRouter providing endpoints for workspace management."""

    router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])

    # ------------------------------------------------------------------
    # GET /api/workspaces
    # ------------------------------------------------------------------

    @router.get("")
    def list_workspaces() -> JSONResponse:
        """Return all workspaces and indicate which one is currently active."""
        from kazma_core.stores import get_workspace_store

        try:
            ws_store = get_workspace_store()
            workspaces = ws_store.list_workspaces()
            active_ws = ws_store.get_active_workspace()
        except Exception as exc:
            logger.error("[workspaces] list_workspaces failed: %s", exc)
            raise HTTPException(status_code=500, detail="Failed to retrieve workspaces.") from exc

        return JSONResponse({
            "status": "ok",
            "workspaces": workspaces,
            "active_workspace_id": active_ws["id"] if active_ws else None,
            "count": len(workspaces)
        })

    # ------------------------------------------------------------------
    # POST /api/workspaces/create
    # ------------------------------------------------------------------

    @router.post("/create", status_code=201)
    def create_workspace(body: WorkspaceCreateRequest) -> JSONResponse:
        """Create a new workspace directory structure and register it in settings.db.

        Request body::

            {"name": "My New Project", "path": "g:/GitHubRepos/my-new-project"}
            {"name": "My New Project", "init_git": true}   # in the projects folder
        """
        raw_name = body.name.strip()
        raw_path = body.path.strip()

        if not raw_name:
            raise HTTPException(status_code=422, detail="Workspace name must not be empty.")
        if not raw_path:
            # A new project: a folder of its own in the projects folder.
            from kazma_core.workspace import projects_folder as pf

            try:
                raw_path = str(pf.new_project_dir(raw_name))
            except pf.ProjectsFolderRefused as exc:
                raise HTTPException(status_code=409, detail=refusal_message(exc)) from None
            except ValueError:
                # Its code lets the page word it in the reader's language
                # (``workspace.err_bad_folder_name``), as the clone's does.
                return JSONResponse({"detail": "That name cannot be a folder name.", "code": "bad_folder_name"},
                                    status_code=422)
            except OSError as exc:
                raise HTTPException(status_code=500, detail=described_error(
                    "The projects folder could not be made", exc)) from None
        # Before resolve()/makedirs(): each would connect to the host a
        # network path names (workspace/remote_paths).
        from kazma_core.workspace.remote_paths import remote_path_reason

        remote = remote_path_reason(raw_path)
        if remote:
            raise HTTPException(status_code=400, detail=remote)

        p = Path(raw_path)
        # Strict cross-platform root validation
        if not p.is_absolute():
            raise HTTPException(status_code=422, detail="Workspace path must be absolute.")

        resolved_path = p.resolve()

        # Prevent path-traversal exploits or suspicious references.
        # Block POSIX root and bare Windows drive roots (C:\, D:\, …).
        if (
            ".." in raw_path
            or ".." in str(resolved_path)
            or resolved_path == Path("/")
            or (len(str(resolved_path)) <= 3 and str(resolved_path)[1:3] == ":\\")
        ):
            raise HTTPException(status_code=403, detail="Suspicious path traversal attempt blocked.")

        from kazma_core.workspace import root_policy

        try:
            root_policy.validate_root(resolved_path)
        except PermissionError as exc:  # root_policy's own refusal
            raise HTTPException(status_code=403, detail=validation_error(exc)) from None

        try:
            # Safely generate the directory structure
            os.makedirs(resolved_path, exist_ok=True)
            logger.info("[workspaces] Safely created or confirmed folder: %s", resolved_path)
        except Exception as exc:
            logger.error("[workspaces] Failed to create workspace directory: %s", exc)
            raise HTTPException(status_code=500, detail="Failed to create workspace directory.") from exc

        if body.init_git and not (resolved_path / ".git").exists():
            from kazma_core.workspace.projects_folder import init_repository

            try:
                init_repository(resolved_path)
            except (OSError, subprocess.SubprocessError) as exc:
                raise HTTPException(status_code=500, detail=described_error(
                    "git init did not run in the new folder", exc)) from None

        from kazma_core.stores import get_workspace_store
        try:
            ws_store = get_workspace_store()
            record = ws_store.create_workspace(raw_name, str(resolved_path))
        except Exception as exc:
            logger.error("[workspaces] Failed to register workspace record: %s", exc)
            raise HTTPException(status_code=500, detail="Failed to save workspace registration.") from exc

        return JSONResponse({
            "status": "ok",
            "workspace": record
        }, status_code=201)

    # ------------------------------------------------------------------
    # POST /api/workspaces/switch
    # ------------------------------------------------------------------

    @router.post("/switch")
    def switch_workspace(body: WorkspaceSwitchRequest) -> JSONResponse:
        """Switch active workspace, reload configurations and align contexts."""
        ws_id = body.workspace_id.strip()
        if not ws_id:
            raise HTTPException(status_code=422, detail="Workspace ID must not be empty.")

        from kazma_core.stores import get_workspace_store
        from kazma_core.config_store import get_config_store

        ws_store = get_workspace_store()
        config_store = get_config_store()

        try:
            # Check the stored target before mutating the active binding: old
            # registrations must not bypass today's production confinement.
            proposed = ws_store.get_workspace(ws_id)
            if not proposed:
                raise HTTPException(status_code=404, detail="Workspace not found.")
            from kazma_core.workspace import root_policy

            try:
                root_policy.validate_root(Path(proposed["root_path"]))
            except PermissionError as exc:  # root_policy's own refusal
                raise HTTPException(status_code=403, detail=validation_error(exc)) from None
            # Activate the workspace in the database
            success = ws_store.set_active_workspace(ws_id)
            if not success:
                raise HTTPException(status_code=404, detail=f"Workspace with ID {ws_id} not found.")

            # Retrieve active workspace info
            active_ws = ws_store.get_active_workspace()
            if not active_ws:
                raise HTTPException(status_code=500, detail="Failed to retrieve active workspace after activation.")

            root_path = active_ws["root_path"]

            # Set workspace.selected_path in ConfigStore
            config_store.set("workspace.selected_path", root_path, category="workspace")

            logger.info("[workspaces] Successfully switched active workspace to %r at %s", active_ws["name"], root_path)

        except HTTPException:
            raise
        except Exception as exc:
            logger.error("[workspaces] Failed to switch workspace: %s", exc)
            raise HTTPException(status_code=500, detail="Failed to switch workspace.") from exc

        return JSONResponse({
            "status": "ok",
            "active_workspace": active_ws
        })

    # ------------------------------------------------------------------
    # POST /api/workspaces/delete
    # ------------------------------------------------------------------

    @router.post("/delete")
    def delete_workspace(body: WorkspaceDeleteRequest) -> JSONResponse:
        """Unregister a workspace; optionally delete files under clone dirs.

        Body::

            {"workspace_id": "...", "delete_files": true}

        Safety: on-disk delete is limited to paths inside the projects
        folder (or ``~/kazma-repos`` / ``KAZMA_WORKSPACE_ROOT``). Never deletes
        home, drive roots, process cwd, or a tree whose pyproject is Kazma.
        """
        ws_id = (body.workspace_id or "").strip()
        if not ws_id:
            raise HTTPException(status_code=422, detail="workspace_id is required.")

        from kazma_core.stores import get_workspace_store
        from kazma_core.config_store import get_config_store
        from kazma_core.tools.file_write import configure_workspace

        store = get_workspace_store()
        record = store.get_workspace(ws_id)
        if not record:
            raise HTTPException(status_code=404, detail="Workspace not found.")

        root = Path(record["root_path"])
        was_active = bool(record.get("is_active"))
        files_deleted = False
        files_error: str | None = None

        if body.delete_files:
            ok, reason = _is_safe_to_delete_files(root)
            if not ok:
                raise HTTPException(
                    status_code=403,
                    detail=f"Cannot delete files: {reason}",
                )
            try:
                if root.exists():
                    shutil.rmtree(root)
                    files_deleted = True
                    logger.warning(
                        "[workspaces] Deleted on-disk workspace tree %s (%s)",
                        root,
                        reason,
                    )
            except Exception as exc:
                logger.warning("[workspaces] rmtree failed for %s", root)
                files_error = described_error("Failed to delete the workspace's files", exc)
                raise HTTPException(status_code=500, detail=files_error) from exc

        deleted = store.delete_workspace(ws_id)
        if not deleted:
            raise HTTPException(status_code=500, detail="Failed to remove workspace record.")

        # If we removed the active workspace, activate another or clear pin
        active = store.get_active_workspace()
        if was_active:
            remaining = store.list_workspaces()
            if remaining:
                store.set_active_workspace(remaining[0]["id"])
                active = store.get_active_workspace()
                if active and active.get("root_path"):
                    try:
                        get_config_store().set(
                            "workspace.selected_path",
                            active["root_path"],
                            category="workspace",
                        )
                    except Exception:
                        logger.warning(
                            "[workspaces] could not record the new active workspace %s",
                            active["root_path"], exc_info=True,
                        )
            else:
                # No workspaces left — pin tools to the default sandbox, the
                # binding ladder's last rung (never a path under the CWD).
                from kazma_core.workspace.binding import default_sandbox_root

                fallback = default_sandbox_root()
                try:
                    configure_workspace(workspace=str(fallback))
                    get_config_store().set(
                        "workspace.selected_path",
                        str(fallback),
                        category="workspace",
                    )
                except Exception:
                    logger.warning(
                        "[workspaces] could not pin the tools to the default sandbox %s",
                        fallback, exc_info=True,
                    )
                active = None

        logger.info(
            "[workspaces] Deleted workspace id=%s name=%s files=%s",
            ws_id,
            record.get("name"),
            files_deleted,
        )
        return JSONResponse({
            "status": "ok",
            "deleted": deleted,
            "files_deleted": files_deleted,
            "active_workspace": active,
            "active_workspace_id": active["id"] if active else None,
        })

    # ------------------------------------------------------------------
    # The projects folder (kazma_core.workspace.projects_folder)
    # ------------------------------------------------------------------

    @router.get("/projects-folder")
    def get_projects_folder() -> JSONResponse:
        """The projects folder: where it is, the default, its problem (a code
        the page words), the repos in it, the other registered workspaces,
        and whether the active workspace is inside Kazma's install."""
        from kazma_core.workspace.projects_folder import describe

        try:
            return JSONResponse({"status": "ok", **describe()})
        except (OSError, RuntimeError) as exc:
            raise HTTPException(status_code=500, detail=described_error(
                "The projects folder could not be read", exc)) from None

    @router.post("/projects-folder")
    def set_projects_folder(body: _ProjectsFolderRequest) -> JSONResponse:
        """Keep another projects folder (empty: the default). Refused, with
        the reason's code, for a folder inside Kazma's install, one holding
        it, or Kazma's data folder. The active workspace stays as it is."""
        from kazma_core.workspace import projects_folder as pf

        try:
            folder = pf.save(body.path.strip() or str(pf.default_folder()))
        except pf.ProjectsFolderRefused as exc:
            return JSONResponse({"status": "refused", "problem": exc.code,
                                 "error": refusal_message(exc)}, status_code=422)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=described_error(
                "The projects folder could not be made", exc)) from None
        return JSONResponse({"status": "ok", **pf.describe(), "folder": str(folder)})

    @router.post("/projects-folder/move")
    def move_projects_folder(body: _ProjectsFolderRequest) -> JSONResponse:
        """The one-click move: the projects folder (*path*, else the default)
        becomes the active workspace, and the workspaces inside Kazma's install
        are unregistered. Never moves or deletes a file."""
        from kazma_core.workspace import projects_folder as pf

        try:
            moved = pf.move_to(body.path.strip() or None)
        except pf.ProjectsFolderRefused as exc:
            return JSONResponse({"status": "refused", "problem": exc.code,
                                 "error": refusal_message(exc)}, status_code=422)
        except (OSError, RuntimeError) as exc:
            raise HTTPException(status_code=500, detail=described_error(
                "The workspace could not be moved", exc)) from None
        # The IDE re-resolves its root on every read (IdeService.root), and
        # the binding bus moved the pin and the MCP servers.
        return JSONResponse({
            "status": "ok",
            "folder": moved.folder,
            "workspace_id": moved.workspace_id,
            "unregistered": [{"name": name, "path": path} for name, path in moved.unregistered],
        })

    return router
