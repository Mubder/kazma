"""Skills management UI routes for the Kazma WebUI.

Provides a visual interface for browsing, installing, enabling/disabling,
and validating skills from the Kazma Hub.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from kazma_ui.models import SkillInstallRequest, SkillToggleRequest
from kazma_ui.rate_limit import rate_limit
from kazma_core.errors import safe_error, validation_error
from kazma_core.http_tls import shared_ssl_context
from kazma_ui.json_body import InvalidJsonBody, invalid_json_response, read_json

if TYPE_CHECKING:
    from kazma_core.agent import KazmaAgent

logger = logging.getLogger(__name__)

__all__ = ["create_skills_router"]


def _host_path(text: str) -> bool:
    """Whether *text* names a place on the machine (an absolute path)."""
    from pathlib import PurePosixPath, PureWindowsPath

    text = (text or "").strip()
    return bool(text) and (PureWindowsPath(text).is_absolute() or PurePosixPath(text).is_absolute()
                           or text.startswith("~"))


def _without_host_paths(entry: dict[str, Any]) -> dict[str, Any]:
    """*entry* as a person other than the admin sees it: the skill's name and
    state, never where it is on the machine (2026-12: a member read the
    absolute skill paths here and opened them with ``file_read``). The
    folder, an install source that is a local folder, and any text that
    quotes the folder are left out."""
    shown = dict(entry)
    where = str(shown.pop("location", "") or "")
    if _host_path(str(shown.get("source") or "")):
        shown.pop("source", None)
    if _host_path(str(shown.get("author") or "")):
        shown["author"] = "agent-skills"
    if not where:
        return shown
    folder = where[: -len("SKILL.md")].rstrip("\\/") if where.endswith("SKILL.md") else where
    name = str(shown.get("name") or "")

    def scrub(value: Any) -> Any:
        if isinstance(value, str):
            return value.replace(where, name).replace(folder, name) if folder else value
        if isinstance(value, list):
            return [scrub(item) for item in value]
        return value

    return {key: scrub(value) for key, value in shown.items()}


def _plain_skill_name(ref: str) -> bool:
    """A skill's name (or ``native:<name>``), never a path: what a person
    other than the admin may check. A path made Validate answer 404 or 400
    by whether a folder of the machine exists (2026-12)."""
    name = ref.removeprefix("native:").strip()
    return bool(name) and not any(ch in name for ch in "/\\:") and not name.startswith((".", "~"))


def create_skills_router(agent: KazmaAgent, templates: Jinja2Templates) -> APIRouter:
    """Create the skills management router."""

    router = APIRouter(tags=["skills"])

    def _require_admin(request: Request) -> JSONResponse | None:
        """Admin/operator gate for skill modification operations."""
        from kazma_ui.auth import admin_decision

        decision = admin_decision(request)
        if decision == "ok":
            return None
        if decision == "unauthorized":
            return JSONResponse({"status": "error", "error": "Unauthorized"}, status_code=401)
        return JSONResponse({"status": "error", "error": "Admin role required"}, status_code=403)

    def _is_admin(request: Request) -> bool:
        """Whether the caller is the admin, who sees where each skill is on
        the machine (blocking: the sign-in settings)."""
        from kazma_ui.auth import admin_decision

        return admin_decision(request) == "ok"

    def _localize_skill_desc(name: str, description: str, lang: str) -> str:
        """Prefer skill.desc.{name} i18n when present."""
        try:
            from kazma_ui.i18n import t as i18n_t

            for key in (
                f"skill.desc.{name}",
                f"skill.desc.{name.replace('_', '-')}",
                f"skill.desc.{name.replace('-', '_')}",
            ):
                loc = i18n_t(key, lang=lang)
                if loc and loc != key:
                    return loc
        except Exception:
            pass
        return description or ""

    def _native_skill_entries(lang: str) -> list[dict[str, Any]]:
        """The built-in skills (kazma_skills/native/*), from their manifests."""
        from pathlib import Path

        import yaml

        from kazma_core.skills.switches import is_skill_enabled

        entries: list[dict[str, Any]] = []
        try:
            import kazma_skills.native_loader as _nsm

            native_dir = Path(_nsm.__file__).resolve().parent / "native"
        except ImportError:
            logger.warning("Native skills package missing", exc_info=True)
            return entries
        if not native_dir.is_dir():
            return entries
        for skill_dir in sorted(native_dir.iterdir()):
            if not skill_dir.is_dir() or skill_dir.name.startswith("_"):
                continue
            manifest_path = skill_dir / "skill_manifest.yaml"
            if not manifest_path.exists():
                continue
            try:
                manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
            except (OSError, yaml.YAMLError):
                logger.warning("Native skill manifest unreadable: %s", manifest_path, exc_info=True)
                continue
            name = manifest.get("name", skill_dir.name)
            skill_id = f"native:{skill_dir.name}"
            entries.append({
                "id": skill_id,
                "name": name,
                "version": manifest.get("version", ""),
                "description": _localize_skill_desc(name, manifest.get("description", ""), lang),
                "author": manifest.get("author", "kazma"),
                # The saved switch (it read True whatever was saved).
                "enabled": is_skill_enabled(skill_id),
                # Ships with Kazma: switched off, never uninstalled.
                "builtin": True,
                # A score only where a manifest declares one: none does, and
                # the page showed an invented "100/100" on every skill.
                "security_score": manifest.get("security_score"),
                "certification_level": manifest.get("certification_level", "native"),
                "capabilities": manifest.get("capabilities", []),
                "tags": manifest.get("tags", ["native"]),
                "icon": manifest.get("icon", ""),
                "arabic_name": manifest.get("arabic_name", ""),
            })
        return entries

    def _agent_skill_entries(lang: str) -> list[dict[str, Any]]:
        """Agent Skills (agentskills.io SKILL.md) with what activation does with each."""
        from kazma_core.agent_skills.catalog import skill_integrity
        from kazma_core.agent_skills.discovery import discover_skills

        entries: list[dict[str, Any]] = []
        for skill in discover_skills(include_disabled=True).values():
            integrity, reason = skill_integrity(skill)
            entries.append({
                "id": f"agent-skill:{skill.name}",
                "name": skill.name,
                # None declared: shown as no version, never "v—" (most agent
                # skills declare none; the spec makes it optional).
                "version": skill.version or "",
                "description": _localize_skill_desc(skill.name, skill.description or "", lang),
                "author": skill.author or skill.source or "agent-skills",
                "enabled": skill.enabled,
                # Verified, unsigned or refused: what activation does with it.
                "integrity": integrity,
                "integrity_reason": reason,
                "security_score": None,
                "certification_level": "agent-skills",
                "capabilities": [],
                "tags": ["agent-skills", skill.scope],
                "location": str(skill.location),
                "source": skill.source,
            })
        return entries

    async def _hub_skill_entries(lang: str) -> list[dict[str, Any]]:
        """Skills installed from the Kazma Hub (remote marketplace installs)."""
        from kazma_core.hub.registry import KazmaHub

        hub = KazmaHub()
        try:
            manifests = await hub.list_installed()
        finally:
            await hub.close()
        return [
            {
                "id": f"kazma-hub://{m.data.get('author', '')}/{m.data.get('name', '')}@{m.data.get('version', '')}",
                "name": m.data.get("name", ""),
                "version": m.data.get("version", ""),
                "description": _localize_skill_desc(m.data.get("name", ""), m.data.get("description", ""), lang),
                "author": m.data.get("author", ""),
                "enabled": True,
                "security_score": m.data.get("security_score"),
                "certification_level": "basic",
                "capabilities": m.data.get("capabilities", []),
                "tags": m.data.get("tags", ["hub"]),
            }
            for m in manifests
        ]

    async def _get_installed_skills(lang: str = "en", *, admin: bool = False) -> list[dict[str, Any]]:
        """Get list of installed skills: built-in, from the hub, Agent Skills.

        Only real skill bundles are shown -- low-level built-in tools
        (file_read, shell_exec, etc.) are implementation details that belong
        to the agent's base toolset, not user-facing skills. A name already
        shown by an earlier source is not repeated. The manifests, the
        switches and the integrity checks read files and settings: in threads
        (they ran on the server's loop until 2026-10-02). Only the *admin*
        sees where an Agent Skill is on the machine (:func:`_without_host_paths`).
        """
        sources: list[list[dict[str, Any]]] = []
        try:
            sources.append(await asyncio.to_thread(_native_skill_entries, lang))
        except Exception as exc:
            logger.warning("Native skills scan failed: %s", exc)
        try:
            sources.append(await _hub_skill_entries(lang))
        except Exception as exc:
            logger.debug("Hub skills load failed: %s", exc)
        try:
            sources.append(await asyncio.to_thread(_agent_skill_entries, lang))
        except Exception as exc:
            logger.warning("Agent Skills scan failed: %s", exc)

        skills: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        for entries in sources:
            for entry in entries:
                if entry["name"] in seen_names:
                    continue
                seen_names.add(entry["name"])
                skills.append(entry if admin else _without_host_paths(entry))
        return skills

    async def _search_hub(query: str = "") -> list[dict[str, Any]]:
        """Search the Kazma Hub for skills."""
        try:
            from kazma_core.hub.registry import KazmaHub

            hub = KazmaHub()
            manifests = await hub.search(query=query if query else None)
            await hub.close()
            return [
                {
                    "id": f"kazma-hub://{m.data.get('author', '')}/{m.data.get('name', '')}@{m.data.get('version', '')}",
                    "name": m.data.get("name", ""),
                    "version": m.data.get("version", ""),
                    "description": m.data.get("description", ""),
                    "author": m.data.get("author", ""),
                    "capabilities": m.data.get("capabilities", []),
                }
                for m in manifests
            ]
        except Exception as e:
            logger.warning("Failed to search hub: %s", e)
            return []

    def _request_lang(request: Request) -> str:
        from kazma_ui.i18n import current_language

        return current_language()

    @router.get("/skills", response_class=HTMLResponse)
    async def skills_page(request: Request) -> HTMLResponse:
        """Render the skills management page."""
        installed = await _get_installed_skills(
            lang=_request_lang(request), admin=await asyncio.to_thread(_is_admin, request))
        return templates.TemplateResponse(
            request,
            "skills.html",
            {
                "installed_skills": installed,
                "hub_results": [],
                "config": agent.config,
                "active_page": "skills",
            },
        )

    @router.get("/api/skills")
    async def api_list_skills(request: Request) -> list[dict[str, Any]]:
        """List installed skills (descriptions localized to UI language); the
        folder each is in for the admin only."""
        return await _get_installed_skills(
            lang=_request_lang(request), admin=await asyncio.to_thread(_is_admin, request))

    @router.get("/api/skills/hub/search")
    async def api_search_hub(request: Request, q: str = "") -> list[dict[str, Any]]:
        """Search the Kazma Hub."""
        results = await _search_hub(q)
        lang = _request_lang(request)
        for r in results:
            if isinstance(r, dict):
                r["description"] = _localize_skill_desc(
                    str(r.get("name") or ""),
                    str(r.get("description") or ""),
                    lang,
                )
        return results

    @router.get("/api/skills/marketplace/search")
    async def api_search_marketplace(
        request: Request, q: str = "", limit: int = 10
    ) -> list[dict[str, Any]]:
        """Search the open Agent Skills marketplace (GitHub topic:agent-skills).

        Returns repos with full_name, stars, description, html_url. Uses
        GITHUB_TOKEN when present for higher rate limits. This is the public
        ecosystem index (anthropics/skills, addyosmani/agent-skills, …) that
        ``install_agent_skill`` can install from directly.
        """
        query = (q or "").strip()
        if not query:
            return []
        lim = max(1, min(int(limit or 10), 30))
        import httpx
        from kazma_core.spaces.connected_accounts import owners_environment
        from kazma_core.spaces.scope import NoSpaceBound

        headers = {"Accept": "application/vnd.github+json", "User-Agent": "kazma"}
        # The environment's token is the owner's sign-in: the owner's space's
        # only (Spaces S1-17 part c); elsewhere the search goes out without it.
        try:
            token = owners_environment("GITHUB_TOKEN").strip()
        except NoSpaceBound:
            token = ""
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            async with httpx.AsyncClient(timeout=15.0, verify=shared_ssl_context()) as client:
                resp = await client.get(
                    "https://api.github.com/search/repositories",
                    params={
                        "q": f"topic:agent-skills {query}",
                        "sort": "stars",
                        "order": "desc",
                        "per_page": lim,
                    },
                    headers=headers,
                )
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            logger.warning("[skills] marketplace search failed: %s", exc)
            return []
        out: list[dict[str, Any]] = []
        for it in (data.get("items") or [])[:lim]:
            full = it.get("full_name", "")
            out.append(
                {
                    "id": full,
                    "name": full,
                    "stars": it.get("stargazers_count", 0),
                    "description": (it.get("description") or "").strip(),
                    "html_url": it.get("html_url", ""),
                    "source": full,
                }
            )
        return out

    @router.post("/api/skills/install", dependencies=[Depends(rate_limit("skills_install", 5))])
    async def api_install_skill(req: SkillInstallRequest, request: Request) -> JSONResponse:
        """Install a skill from the Kazma hub or Agent Skills (GitHub / path).

        * ``kazma-hub://author/name@version`` → hub registry install
        * ``owner/repo``, GitHub URL, or local path → Agent Skills installer
        """
        auth_err = await asyncio.to_thread(_require_admin, request)
        if auth_err:
            return auth_err

        skill_id = (req.skill_id or "").strip()
        if not skill_id:
            return JSONResponse({"status": "error", "error": "skill_id is required"}, status_code=400)

        # Path traversal guard for file/relative paths
        if ".." in skill_id or "\0" in skill_id:
            return JSONResponse(
                {"status": "error", "error": "Directory traversal not allowed in skill_id"},
                status_code=400,
            )

        # Agent Skills path (agentskills.io)
        if not skill_id.startswith("kazma-hub://"):
            try:
                from kazma_core.agent_skills.installer import install_from_any

                result = await install_from_any(skill_id, scope="user")
                if result.success:
                    paths = ", ".join(i.get("path", "") for i in result.installed)
                    return JSONResponse({
                        "status": "ok",
                        "path": paths,
                        "message": result.message,
                        "installed": str(len(result.installed)),
                    })
                return JSONResponse({
                    "status": "error",
                    "error": "; ".join(result.errors) or result.message,
                }, status_code=400)
            except Exception as exc:
                logger.exception("Agent skill install failed")
                return JSONResponse({"status": "error", "error": safe_error(exc)}, status_code=500)

        from kazma_core.hub.registry import HubInstallNotImplemented, KazmaHub

        try:
            hub = KazmaHub()
            try:
                await hub.install(skill_id)
            finally:
                await hub.close()
        except HubInstallNotImplemented as exc:
            # The hub registry installs nothing (AGENTS.md §22G); this answered
            # "ok" over an empty folder (audit 2026-10-26 AUD-074).
            return JSONResponse({"status": "error", "error": validation_error(exc)}, status_code=501)
        except ValueError as exc:
            return JSONResponse({"status": "error", "error": validation_error(exc)}, status_code=400)
        except Exception as exc:
            logger.exception("Hub skill install failed")
            return JSONResponse({"status": "error", "error": safe_error(exc)}, status_code=500)

    @router.post("/api/skills/uninstall")
    async def api_uninstall_skill(req: SkillInstallRequest, request: Request) -> JSONResponse:
        """Uninstall a hub skill or Agent Skill."""
        auth_err = await asyncio.to_thread(_require_admin, request)
        if auth_err:
            return auth_err

        skill_id = (req.skill_id or "").strip()
        if not skill_id:
            return JSONResponse({"status": "error", "error": "skill_id is required"}, status_code=400)
        if ".." in skill_id or "\0" in skill_id:
            return JSONResponse(
                {"status": "error", "error": "Directory traversal not allowed in skill_id"},
                status_code=400,
            )
        if skill_id.startswith("native:"):
            # A built-in skill ships with Kazma. This answered 200
            # "not_found" and the page said "Skill uninstalled" over a skill
            # that was still there (2026-09-28).
            return JSONResponse(
                {"status": "error", "error": "Built-in skills ship with Kazma and cannot be uninstalled; switch the skill off instead."},
                status_code=400,
            )

        try:
            if skill_id.startswith("agent-skill:"):
                name = skill_id.split(":", 1)[1]
                from kazma_core.agent_skills.installer import uninstall_skill

                result = uninstall_skill(name)
                return JSONResponse({"status": "ok" if result.success else "not_found"})

            from kazma_core.hub.registry import KazmaHub

            hub = KazmaHub()
            removed = await hub.unregister(skill_id)
            await hub.close()
            return JSONResponse({"status": "ok" if removed else "not_found"})
        except Exception as exc:
            logger.exception("Skill uninstall failed")
            return JSONResponse({"status": "error", "error": safe_error(exc)}, status_code=500)

    @router.post("/api/skills/toggle", response_model=None)
    def api_toggle_skill(req: SkillToggleRequest, request: Request) -> dict[str, str] | JSONResponse:
        """Enable or disable a skill.

        Admin only, like install and uninstall: a switched-off skill's tools
        leave the agent for every chat. A failure answers 500 -- it answered
        200 with ``"status": "error"``.
        """
        auth_err = _require_admin(request)
        if auth_err:
            return auth_err
        try:
            from kazma_core.config_store import get_config_store

            store = get_config_store()
            skill_id = req.skill_id
            # Agent Skills use agent_skills.enabled.<name>
            if skill_id.startswith("agent-skill:"):
                name = skill_id.split(":", 1)[1]
                store.set(
                    f"agent_skills.enabled.{name}",
                    req.enabled,
                    category="skills",
                )
            else:
                # Saved AND applied to this process: the tools of a skill
                # switched off here are no longer offered or run. The key was
                # written and never read until 2026-09-28.
                from kazma_core.skills.switches import set_skill_enabled

                set_skill_enabled(skill_id, bool(req.enabled))
            return {"status": "ok", "enabled": str(req.enabled)}
        except Exception as exc:
            logger.exception("Skill toggle failed for %s", req.skill_id)
            return JSONResponse({"status": "error", "error": safe_error(exc)}, status_code=500)

    @router.post("/api/skills/validate", response_model=None)
    async def api_validate_skill(request: Request) -> dict[str, Any] | JSONResponse:
        """Check one skill the way Kazma loads it (FA-249): by name,
        ``native:<folder>`` or a folder inside Kazma's skill folders.

        It ran the retired hub validator on a path read against the server's
        working directory: every skill the install had failed or was refused,
        a missing folder scored 70/100, and the refusals came back 200 with a
        field the page did not show. A refusal is a 4xx with a code now.

        A person other than the admin checks a skill by its name only, and
        is not told where it is (2026-12): a path answered 404 or 400 by
        whether that folder of the machine exists.
        """
        from kazma_core.agent_skills.checkup import SkillNotFound, check_skill

        try:
            body = await read_json(request, allow_empty=True)
        except InvalidJsonBody:
            return invalid_json_response()
        ref = str((body or {}).get("path") or (body or {}).get("name") or "").strip() \
            if isinstance(body, dict) else ""
        if not ref:
            return JSONResponse({"ok": False, "error": "no_skill"}, status_code=400)
        admin = await asyncio.to_thread(_is_admin, request)
        if not admin and not _plain_skill_name(ref):
            return JSONResponse({"ok": False, "error": "not_found"}, status_code=404)
        try:
            # Discovery walks the skill folders and reads files: off the loop.
            found = await asyncio.to_thread(check_skill, ref)
        except SkillNotFound:
            return JSONResponse({"ok": False, "error": "not_found"}, status_code=404)
        except ValueError:
            return JSONResponse({"ok": False, "error": "outside_skill_folders"}, status_code=400)
        return {"ok": True, **(found if admin else _without_host_paths(found))}

    return router
