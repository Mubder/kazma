"""Progressive-disclosure catalog for Agent Skills."""

from __future__ import annotations

import html
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from kazma_core.agent_skills.integrity import VerifyResult

from kazma_core.agent_skills.discovery import AgentSkill, discover_skills

logger = logging.getLogger(__name__)

__all__ = [
    "CATALOG_SOURCE",
    "SKILL_TOOLS",
    "activation_integrity",
    "build_catalog_prompt",
    "catalog_names",
    "format_skill_activation",
    "list_skill_summaries",
    "offers_skills",
    "skill_integrity",
    "without_catalog",
]

#: The data fence the agent's base prompt carries the catalog in
#: (``agent_runner``).
CATALOG_SOURCE = "agent_skills_catalog"

#: The tools that use what the catalog lists. A model call offered none of
#: them is not shown the catalog (:func:`offers_skills`).
SKILL_TOOLS = frozenset({"activate_skill", "list_agent_skills"})


def offers_skills(tool_definitions: list[dict[str, Any]] | None) -> bool:
    """Whether a model call offered *tool_definitions* can use a skill.

    The catalog names each skill's folder on the machine. A sandboxed space
    has no skill tool (``spaces.tools``: the skill folders are Development's)
    and reads no skill folder, yet every call carried the catalog, with the
    owner's absolute paths (2026-12). The supervisor cuts it from a call
    with no skill tool (:func:`without_catalog`)."""
    for definition in tool_definitions or []:
        if not isinstance(definition, dict):
            continue
        name = str((definition.get("function") or {}).get("name") or definition.get("name") or "")
        if name in SKILL_TOOLS:
            return True
    return False


#: A skill's name in the catalog (:func:`build_catalog_prompt` writes it escaped).
_CATALOG_NAME_RE = re.compile(r"<name>([^<\n]{1,200})</name>")


def catalog_names(prompt: str) -> list[str]:
    """The skill names the catalog in *prompt* lists (none when it holds no
    catalog). The tool offer reads them to offer the skills family -- and so
    the catalog -- on a message that names an installed skill
    (``agent.tool_offer``); read from the prompt, no skill folder is read on
    the turn's path."""
    from kazma_core.safety.prompt_fence import whole_fences

    text = str(prompt or "")
    names: list[str] = []
    for start, end in whole_fences(text, source=CATALOG_SOURCE):
        names += [html.unescape(m.group(1)).strip() for m in _CATALOG_NAME_RE.finditer(text, start, end)]
    return [n for n in names if n]


def without_catalog(prompt: str) -> str:
    """*prompt* without the fenced skill catalog (unchanged when it holds none)."""
    from kazma_core.safety.prompt_fence import without_whole_fences

    return without_whole_fences(prompt, source=CATALOG_SOURCE)


def list_skill_summaries(
    *,
    project_root: Path | None = None,
    workspace_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Return summary dicts for all enabled skills (for UI / tools).

    Each carries ``integrity`` -- verified, unsigned, refused or unchecked, the
    answer activation gives -- and ``integrity_reason``.
    """
    skills = discover_skills(
        project_root=project_root,
        workspace_root=workspace_root,
    )
    out = []
    for skill in sorted(skills.values(), key=lambda s: s.name):
        state, reason = skill_integrity(skill)
        out.append({**skill.to_summary(), "integrity": state, "integrity_reason": reason})
    return out


def skill_integrity(skill: AgentSkill) -> tuple[str, str]:
    """``("verified" | "unsigned" | "refused" | "unchecked", reason)``.

    The catalog, the list tool, ``kazma agent-skills list`` and the Skills
    page show this. They showed "verified" whenever a checksum was recorded,
    so nine live skills activation refused (another key had signed them)
    were offered to the model as verified (2026-10-02). An error inside the
    check is ``unchecked``: the check did not finish, and the reason does not
    carry the exception's text. Activation has its own handler and still
    loads the body with the unsigned note.
    """
    try:
        verdict = activation_integrity(skill, warn=False)
    except Exception:
        logger.warning("[skills] the integrity check did not finish", exc_info=True)
        return "unchecked", "the integrity check did not finish"
    if not verdict.ok:
        return "refused", verdict.reason
    return ("verified" if verdict.signed else "unsigned"), verdict.reason


def build_catalog_prompt(
    *,
    project_root: Path | None = None,
    workspace_root: Path | None = None,
    max_skills: int = 80,
) -> str:
    """Build the system-prompt catalog block (tier-1 progressive disclosure).

    Returns empty string when no skills are installed — omit entirely so
    the model is not confused by an empty catalog.
    """
    skills = discover_skills(
        project_root=project_root,
        workspace_root=workspace_root,
    )
    if not skills:
        return ""

    states = {name: skill_integrity(skill) for name, skill in skills.items()}
    refused = sorted(name for name, (state, _why) in states.items() if state == "refused")
    usable = sorted((s for s in skills.values() if s.name not in refused), key=lambda s: s.name)
    items = usable[:max_skills]
    lines = [
        "## Available Agent Skills",
        "",
        "The following skills provide specialized instructions for specific tasks.",
        "When a task matches a skill's description, call `activate_skill` with the",
        "skill's name **before** proceeding. Do NOT re-implement a skill from memory",
        "if it is listed here.",
        "",
        "To install a skill from GitHub or agentskills.io, call `install_agent_skill`",
        "with the repo URL or `owner/repo` (e.g. `shadcn/improve`). Do **not** use",
        "`npx`, `npm`, or `shell_exec` for skill installs — node/npm are not allowed",
        "in the shell allowlist; `install_agent_skill` is the supported path and needs",
        "only one approval.",
        "",
        "<available_skills>",
    ]
    for skill in items:
        lines.append(f'  <skill integrity="{states[skill.name][0]}">')
        lines.append(f"    <name>{_xml_escape(skill.name)}</name>")
        lines.append(
            f"    <description>{_xml_escape(skill.description)}</description>"
        )
        lines.append(f"    <location>{_xml_escape(str(skill.location))}</location>")
        lines.append("  </skill>")
    lines.append("</available_skills>")

    if len(usable) > max_skills:
        lines.append(
            f"\n({len(usable) - max_skills} more skills omitted; "
            "use `list_agent_skills` to see all.)"
        )
    if refused:
        lines.append(
            f"\n(Installed but refused at activation, so not listed: {', '.join(refused)}. "
            "Their signatures do not match this install's key. If the user trusts one, "
            "they can re-sign it on the server: `kazma agent-skills sign <its folder>`.)"
        )

    return "\n".join(lines)


def format_skill_activation(skill: AgentSkill, *, max_resources: int = 40) -> str:
    """Format full skill body + resource listing for activation (tier 2).

    Integrity: verifies the SKILL.md against its stored install meta first.
    A **tampered** skill (checksum/signature mismatch) fails closed — the body
    is refused and an error is returned instead. An **unsigned** skill (no
    checksum stored) loads with a warning. The skill body is always wrapped in
    the untrusted-data prompt fence (it is arbitrary GitHub-sourced text).
    """
    # Integrity gate (fail-closed on tamper, warn on unsigned).
    vr = None  # stays None if the integrity check itself errors below
    try:
        vr = activation_integrity(skill)
        if not vr.ok:
            return (
                f"[Kazma] Skill '{skill.name}' failed integrity verification — "
                f"{vr.reason}. Refusing to load the skill body."
            )
    except Exception as exc:  # defensive: never crash activation
        logger.warning("[agent_skills] integrity check error for %s: %s", skill.name, exc)

    # Fence the body as untrusted data (defense-in-depth — the body is
    # arbitrary text from a GitHub repo and must not enter the model as
    # instructions). Mirrors the env_context / self-improvement fencing.
    from kazma_core.safety.prompt_fence import format_untrusted_block

    body = skill.parsed.body or "(no body content)"
    fenced_body = format_untrusted_block(body, source=f"agent_skill:{skill.name}")
    # vr is None only when the check itself errored — degrade to the
    # unsigned note instead of crashing on an unbound name (deep-audit
    # 2026-08-19, finding #2).
    integrity_note = "" if (vr is not None and vr.signed) else " (unsigned — not integrity-verified)"

    resources = _list_resources(skill.base_dir, max_resources=max_resources)

    parts = [
        f'<skill_content name="{_xml_escape(skill.name)}"{integrity_note}>',
        fenced_body,
        "",
        f"Skill directory: {skill.base_dir}",
        "Relative paths in this skill are relative to the skill directory.",
    ]
    if skill.parsed.compatibility:
        parts.append(f"Compatibility: {skill.parsed.compatibility}")
    if resources:
        parts.append("")
        parts.append("<skill_resources>")
        for rel in resources:
            parts.append(f"  <file>{_xml_escape(rel)}</file>")
        parts.append("</skill_resources>")
        parts.append(
            "Load resources with file_read using absolute paths under the skill directory."
        )
    parts.append("</skill_content>")
    return "\n".join(parts)


def activation_integrity(skill: AgentSkill, *, warn: bool = True) -> VerifyResult:
    """Whether *skill* may be activated: the check activation makes.

    Bundled skills ship with the distribution: their integrity is a SHA-256
    comparison against the committed ``bundled/checksums.json`` (there is no
    install-time signing event for them). Any other skill is checked against
    the checksum and signature written when it was installed. *warn* False
    keeps an unsigned skill's warning out of the log (the security report
    asks about every skill each time it runs).
    """
    if skill.scope == "bundled":
        return _verify_bundled_skill(skill)
    from kazma_core.agent_skills.integrity import verify_skill

    return verify_skill(skill.location) if warn else verify_skill(skill.location, warn=False)


def _verify_bundled_skill(skill: AgentSkill) -> VerifyResult:
    """Verify a bundled skill against the committed checksums manifest.

    Bundled skills have no install event to sign them, so their integrity is
    the SHA-256 comparison against ``bundled/checksums.json`` (committed with
    the skill). Missing manifest entry → fail closed, like a tampered file.
    """
    import hashlib
    import json

    from kazma_core.agent_skills.integrity import VerifyResult

    manifest_path = skill.base_dir.parent / "checksums.json"
    if not manifest_path.is_file():
        return VerifyResult(
            ok=False, reason="bundled checksums manifest missing", signed=False
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return VerifyResult(
            ok=False, reason="bundled checksums manifest unreadable", signed=False
        )
    expected = manifest.get(skill.name)
    if not expected:
        return VerifyResult(
            ok=False,
            reason=f"skill not listed in bundled checksums manifest: {skill.name}",
            signed=False,
        )
    try:
        text = skill.location.read_text(encoding="utf-8")
    except Exception as exc:
        return VerifyResult(ok=False, reason=f"unreadable: {exc}", signed=False)
    actual = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if actual != expected:
        return VerifyResult(
            ok=False, reason="SKILL.md does not match the committed checksum", signed=False
        )
    return VerifyResult(ok=True, reason="bundled checksum match", signed=True)


def _list_resources(base: Path, *, max_resources: int = 40) -> list[str]:
    """List bundled resource files (scripts/, references/, assets/)."""
    out: list[str] = []
    for sub in ("scripts", "references", "assets"):
        folder = base / sub
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*")):
            if path.is_file() and path.name != "SKILL.md":
                try:
                    rel = path.relative_to(base).as_posix()
                except ValueError:
                    continue
                out.append(rel)
                if len(out) >= max_resources:
                    out.append("… (truncated)")
                    return out
    return out


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
