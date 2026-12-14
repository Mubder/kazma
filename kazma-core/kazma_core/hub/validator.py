"""Kazma Hub — skill validator with security scoring."""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

from kazma_core.hub.manifest_schema import SkillManifest, ValidationResult

__all__ = ["SkillValidator"]

# Allowed permission names
_ALLOWED_PERMISSIONS = frozenset(
    {
        "file_read",
        "file_write",
        "network_outbound",
        "network_inbound",
        "camera_access",
        "mqtt_broker",
        "database_read",
        "database_write",
    }
)

# Allowed MCP server types
_ALLOWED_MCP_TYPES = frozenset({"stdio", "sse", "streamable-http"})


def _ok(score: float = 0.0) -> ValidationResult:
    """Shorthand for a passing check with a score delta."""
    return ValidationResult(passed=True, errors=[], warnings=[], score=score)


def _fail(errors: list[str], warnings: list[str] | None = None, score: float = 0.0) -> ValidationResult:
    """Shorthand for a failing check."""
    return ValidationResult(passed=False, errors=errors, warnings=warnings or [], score=score)


class SkillValidator:
    """Validate a skill directory: manifest, entry point, permissions, MCP servers, security."""

    async def validate(self, skill_path: Path) -> ValidationResult:
        """Run all checks, aggregate into a single ValidationResult.

        Each check returns a ``ValidationResult`` whose ``score`` field is a
        *delta* (zero or negative).  The base score is 100; deltas are summed
        and clamped to [0, 100].
        """
        return await asyncio.to_thread(self._validate, skill_path)

    def _validate(self, skill_path: Path) -> ValidationResult:
        data, manifest_result = self._read_manifest(skill_path)
        results = [manifest_result]
        if data is not None:
            results.extend((
                self._validate_entry_point(skill_path, data),
                self._validate_permissions(data),
                self._validate_mcp_servers(data),
            ))
        results.append(self._scan_for_security_issues(skill_path))
        errors: list[str] = []
        warnings: list[str] = []
        delta = 0.0
        for result in results:
            errors.extend(result.errors)
            warnings.extend(result.warnings)
            delta += result.score

        score = max(0.0, min(100.0, 100.0 + delta))
        passed = len(errors) == 0
        return ValidationResult(passed=passed, errors=errors, warnings=warnings, score=score)

    # ------------------------------------------------------------------
    # Individual checks (score field = delta, 0 = clean)
    # ------------------------------------------------------------------

    def _read_manifest(self, path: Path) -> tuple[dict | None, ValidationResult]:
        """Check skill_manifest.yaml exists and is valid."""
        manifest_path = path / "skill_manifest.yaml"

        if not manifest_path.exists():
            return None, _fail(["Missing skill_manifest.yaml"], score=-30)

        try:
            with open(manifest_path) as f:
                data = yaml.safe_load(f)
            if not isinstance(data, dict):
                return None, _fail(["skill_manifest.yaml is not a valid YAML mapping"], score=-30)
        except yaml.YAMLError as exc:
            return None, _fail([f"Invalid YAML in skill_manifest.yaml: {exc}"], score=-30)

        # Validate via SkillManifest
        try:
            manifest = SkillManifest.from_dict(data)
            vr = manifest.validate()
            if not vr.passed:
                return data, _fail(vr.errors, vr.warnings, score=-30)
            return data, _ok(score=0)
        except Exception as exc:
            return data, _fail([f"Manifest validation error: {exc}"], score=-30)

    def _validate_entry_point(self, path: Path, data: dict) -> ValidationResult:
        """If entry_point is declared, ensure the .py file exists."""
        entry_point = data.get("entry_point")
        if not entry_point:
            return _ok()

        # Handle 'module:ClassName' format — only check the module part
        module_path = entry_point.split(":")[0] if ":" in entry_point else entry_point
        ep_file = path / f"{module_path}.py"
        if not ep_file.exists():
            return _fail([f"entry_point file not found: {module_path}.py"])

        return _ok()

    def _validate_permissions(self, data: dict) -> ValidationResult:
        """Check permissions against the known allowlist."""
        permissions = data.get("permissions")
        if not permissions or not isinstance(permissions, list):
            return _ok()

        warnings: list[str] = []
        delta = 0.0
        for perm in permissions:
            if perm not in _ALLOWED_PERMISSIONS:
                warnings.append(f"Unknown permission: {perm}")
                delta -= 5.0

        return ValidationResult(passed=True, errors=[], warnings=warnings, score=delta)

    def _validate_mcp_servers(self, data: dict) -> ValidationResult:
        """Validate MCP server configurations."""
        mcp_servers = data.get("mcp_servers")
        if not mcp_servers or not isinstance(mcp_servers, list):
            return _ok()

        errors: list[str] = []
        for i, server in enumerate(mcp_servers):
            if not isinstance(server, dict):
                errors.append(f"mcp_servers[{i}] must be a dict")
                continue
            if "name" not in server:
                errors.append(f"mcp_servers[{i}] missing 'name'")
            if "type" not in server:
                errors.append(f"mcp_servers[{i}] missing 'type'")
            elif server["type"] not in _ALLOWED_MCP_TYPES:
                errors.append(
                    f"mcp_servers[{i}] invalid type: {server['type']!r} "
                    f"(allowed: {', '.join(sorted(_ALLOWED_MCP_TYPES))})"
                )

        if errors:
            return ValidationResult(passed=False, errors=errors, warnings=[], score=0)
        return _ok()

    def _scan_for_security_issues(self, path: Path) -> ValidationResult:
        """Scan .py files for dangerous patterns."""
        warnings: list[str] = []
        delta = 0.0

        py_files = list(path.glob("**/*.py"))
        for py_file in py_files:
            try:
                content = py_file.read_text(encoding="utf-8", errors="replace")
            except OSError as read_err:
                logger.debug(
                    "[Validator] Failed to read python file %s for security scanning: %s",
                    py_file,
                    read_err,
                    exc_info=True,
                )
                continue

            # eval(
            if re.search(r"\beval\s*\(", content):
                delta -= 20.0
                warnings.append(f"{py_file.name}: eval() detected")

            # exec(
            if re.search(r"\bexec\s*\(", content):
                delta -= 20.0
                warnings.append(f"{py_file.name}: exec() detected")

            # __import__  (Unicode-aware word boundary)
            if re.search(r"(?<!\w)__import__(?!\w)", content):
                delta -= 15.0
                warnings.append(f"{py_file.name}: __import__ detected")

            # os.system
            if re.search(r"\bos\.system\s*\(", content):
                delta -= 25.0
                warnings.append(f"{py_file.name}: os.system() detected")

            # Hardcoded secrets patterns
            secret_patterns = [
                r"(?:api_key|api_secret)\s*=\s*['\"]",
                r"(?:password|passwd)\s*=\s*['\"]",
                r"(?:secret|secret_key)\s*=\s*['\"]",
                r"(?:token|access_token)\s*=\s*['\"]",
            ]
            for pat in secret_patterns:
                if re.search(pat, content, re.IGNORECASE):
                    delta -= 10.0
                    warnings.append(f"{py_file.name}: possible hardcoded secret")
                    break  # count once per file

        return ValidationResult(passed=True, errors=[], warnings=warnings, score=delta)
