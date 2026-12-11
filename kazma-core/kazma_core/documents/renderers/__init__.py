"""Generation and conversion plugin registry with live runtime readiness."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from kazma_core.host_programs import locate

from kazma_core.documents.binaries import find_soffice

__all__ = [
    "RendererCapability",
    "RendererPlugin",
    "RendererReadiness",
    "RendererRegistry",
    "get_renderer_registry",
]


class RendererReadiness(StrEnum):
    READY = "ready"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class RendererPlugin:
    renderer_id: str
    renderer_version: str
    operations: tuple[str, ...]
    formats: tuple[str, ...]
    features: tuple[str, ...]
    dependencies: tuple[str, ...] = ()
    system_binaries: tuple[str, ...] = ()
    health_probe: Callable[[], tuple[RendererReadiness, str | None]] | None = None


@dataclass(frozen=True, slots=True)
class RendererCapability:
    renderer_id: str
    renderer_version: str
    operations: tuple[str, ...]
    formats: tuple[str, ...]
    features: tuple[str, ...]
    readiness: RendererReadiness
    reason: str | None
    dependencies: dict[str, str | None]
    system_binaries: dict[str, str | None]

    @property
    def available(self) -> bool:
        return self.readiness is not RendererReadiness.UNAVAILABLE


def _module_versions(names: tuple[str, ...]) -> tuple[dict[str, str | None], str | None]:
    versions: dict[str, str | None] = {}
    for value in names:
        module, _, distribution = value.partition(":")
        try:
            spec = importlib.util.find_spec(module)
        except (ImportError, ValueError):
            spec = None
        if spec is None:
            versions[module] = None
            return versions, f"required dependency {module} was not found"
        package = distribution or module.split(".", 1)[0]
        try:
            versions[module] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[module] = "present"
    return versions, None


@lru_cache(maxsize=16)
def _probe_binary_version(
    executable: str, modified_ns: int
) -> tuple[str | None, str | None]:
    del modified_ns
    from kazma_core.documents.binaries import run_soffice_cli, windows_no_window_flags

    is_lo = Path(executable).name.lower() in {
        "soffice",
        "soffice.exe",
        "soffice.com",
        "libreoffice",
    } or "libreoffice" in executable.lower()
    try:
        if is_lo:
            result = run_soffice_cli(
                ("--headless", "--version", "--nolockcheck", "--nodefault", "--norestore"),
                timeout=8,
            )
        else:
            result = subprocess.run(
                [executable, "--version"],
                capture_output=True,
                check=False,
                timeout=5,
                text=True,
                stdin=subprocess.DEVNULL,
                creationflags=windows_no_window_flags(),
            )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"health probe failed ({type(exc).__name__})"
    if result.returncode:
        return None, "headless health probe failed"
    lines = (result.stdout or result.stderr or "").strip().splitlines()
    return (lines[0][:200] if lines else "present"), None


def _binary_versions(names: tuple[str, ...]) -> tuple[dict[str, str | None], str | None]:
    versions: dict[str, str | None] = {}
    for name in names:
        executable = locate(name)  # the program's one finder (host_programs)
        if not executable and name in {
            "soffice",
            "soffice.exe",
            "soffice.com",
            "libreoffice",
        }:
            executable = find_soffice()
        if not executable and Path(name).is_file():
            executable = str(Path(name))
        if not executable:
            versions[name] = None
            hint = ""
            if name in {"soffice", "soffice.exe", "soffice.com", "libreoffice"}:
                hint = (
                    " (install LibreOffice and ensure soffice is on PATH, "
                    "or under Program Files\\LibreOffice on Windows)"
                )
            return versions, f"required system binary {name} was not found{hint}"
        try:
            modified_ns = Path(executable).stat().st_mtime_ns
        except OSError:
            modified_ns = 0
        version, error = _probe_binary_version(executable, modified_ns)
        versions[name] = version
        if error:
            return versions, f"{name} {error}"
    return versions, None


def _weasyprint_health() -> tuple[RendererReadiness, str | None]:
    """Import exactly what the renderer worker uses.

    An installed package is not a working renderer: WeasyPrint 70 removed
    ``default_url_fetcher`` and the renderer failed every HTML->PDF job with
    an ImportError while this plugin read "ready" (found 2026-10-13, first
    run where WeasyPrint's native libraries were present). Importing also
    loads Pango, so a host without it reads unavailable here, not at render.
    """

    from kazma_core.documents.weasyprint_log import quiet_own_stylesheet_warnings

    quiet_own_stylesheet_warnings()
    try:
        from weasyprint import HTML  # noqa: F401
        from weasyprint.urls import FatalURLFetchingError, URLFetcher  # noqa: F401
    except (ImportError, OSError) as exc:
        return RendererReadiness.UNAVAILABLE, f"WeasyPrint cannot be used ({type(exc).__name__}: {exc})"[:300]
    return RendererReadiness.READY, None


def builtin_plugins() -> tuple[RendererPlugin, ...]:
    return (
        RendererPlugin(
            "markdown",
            "1",
            ("generate:markdown", "generate:html", "convert:markdown:html"),
            ("markdown", "html"),
            ("unicode", "mixed-direction", "headings", "tables", "citations"),
        ),
        RendererPlugin(
            "reportlab",
            "1",
            ("generate:pdf",),
            ("pdf",),
            ("unicode", "headers", "footers", "page-numbers", "tables", "citations"),
            ("reportlab",),
        ),
        RendererPlugin(
            "python-docx",
            "1",
            ("generate:docx", "convert:markdown:docx"),
            ("docx",),
            ("unicode", "headings", "headers", "footers", "basic-toc", "citations"),
            ("docx:python-docx",),
        ),
        RendererPlugin(
            "openpyxl",
            "1",
            ("generate:xlsx",),
            ("xlsx",),
            ("unicode", "multiple-sheets", "styles"),
            ("openpyxl",),
        ),
        RendererPlugin(
            "python-pptx",
            "1",
            ("generate:pptx",),
            ("pptx",),
            ("unicode", "slides", "headings", "footers"),
            ("pptx:python-pptx",),
        ),
        RendererPlugin(
            "weasyprint",
            "1",
            ("convert:html:pdf", "convert:markdown:pdf"),
            ("html", "markdown", "pdf"),
            ("unicode", "mixed-direction", "local-approved-assets", "no-network"),
            ("weasyprint",),
            health_probe=_weasyprint_health,
        ),
        RendererPlugin(
            "libreoffice",
            "1",
            (
                "convert:doc:pdf",
                "convert:xls:xlsx",
                "convert:ppt:pptx",
                "convert:docx:pdf",
                "convert:xlsx:pdf",
                "convert:pptx:pdf",
            ),
            ("doc", "xls", "ppt", "docx", "xlsx", "pptx", "pdf"),
            ("headless", "isolated-profile", "no-network", "high-fidelity"),
            system_binaries=("soffice",),
        ),
        # Pure-Python text extraction → PDF when LibreOffice / WeasyPrint are absent.
        # Layout/images/styles are lossy; prefer LibreOffice for Office fidelity.
        RendererPlugin(
            "reportlab-office",
            "1",
            (
                "convert:docx:pdf",
                "convert:txt:pdf",
                "convert:text:pdf",
                "convert:md:pdf",
                "convert:markdown:pdf",
            ),
            ("docx", "txt", "md", "markdown", "pdf"),
            ("text-extract", "layout-lossy", "no-libreoffice"),
            # reportlab only at probe time; python-docx is imported on-demand for DOCX.
            ("reportlab",),
        ),
    )


class RendererRegistry:
    def __init__(self, plugins: tuple[RendererPlugin, ...] | None = None) -> None:
        self._plugins = plugins or builtin_plugins()
        self._capabilities = tuple(self._probe(item) for item in self._plugins)

    @staticmethod
    def _probe(plugin: RendererPlugin) -> RendererCapability:
        dependencies, dep_error = _module_versions(plugin.dependencies)
        binaries, binary_error = _binary_versions(plugin.system_binaries)
        readiness = RendererReadiness.READY
        reason = dep_error or binary_error
        if reason:
            readiness = RendererReadiness.UNAVAILABLE
        elif plugin.health_probe is not None:
            try:
                readiness, reason = plugin.health_probe()
            except Exception as exc:
                readiness = RendererReadiness.UNAVAILABLE
                reason = f"renderer health probe failed ({type(exc).__name__})"
        detected_version = next(
            (
                value
                for value in (*dependencies.values(), *binaries.values())
                if value is not None
            ),
            plugin.renderer_version,
        )
        return RendererCapability(
            plugin.renderer_id,
            detected_version,
            plugin.operations,
            plugin.formats,
            plugin.features,
            readiness,
            reason,
            dependencies,
            binaries,
        )

    def capabilities(self) -> tuple[RendererCapability, ...]:
        return self._capabilities

    def resolve_all(self, operation: str) -> tuple[RendererCapability, ...]:
        """Return every engine that claims ``operation`` (ready first)."""

        matches = [
            capability
            for capability in self._capabilities
            if operation in capability.operations
        ]
        if not matches:
            raise ValueError(f"unsupported document operation: {operation}")
        available = tuple(item for item in matches if item.available)
        unavailable = tuple(item for item in matches if not item.available)
        return available + unavailable if available else tuple(matches)

    def resolve(self, operation: str) -> RendererCapability:
        """Return the best engine for ``operation``.

        When multiple plugins claim the same op (e.g. LibreOffice + reportlab
        fallback for ``convert:docx:pdf``), prefer a **ready** engine. If all
        matches are unavailable, return the first so the caller can surface its
        reason.
        """

        return self.resolve_all(operation)[0]


def get_renderer_registry() -> RendererRegistry:
    """Live renderer readiness; the worker image's in the container profile."""

    from kazma_core.documents.worker_container import image_renderer_registry, uses_worker_image

    if uses_worker_image():
        return image_renderer_registry("renderers", builtin_plugins())
    return RendererRegistry()
