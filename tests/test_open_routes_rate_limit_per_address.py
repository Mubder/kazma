"""Gate: every rate limit on a route open before sign-in keys by address
(2026-12).

Before sign-in a cookie or an ``Authorization`` header is whatever the
caller sends, and the limiter's per-principal key hashed it unchecked: the
invitation routes, open to anyone, were limited per made-up cookie, so never.
This reads the built app (``create_app``): every route
``kazma_ui.auth.is_always_open`` lets through, and every ``rate_limit``
dependency on it, at any depth, must be ``per_address=True``. A second gate:
an address is grouped (IPv6 by /64) in one function only,
``rate_limit.address_key``.

Negative controls: a planted open route limited per principal, and a planted
second copy of the /64 rule.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI

from tests._secured_app import secured_app

ROOT = Path(__file__).resolve().parents[1]


def _limits(dependant: Any) -> list[Any]:
    """Every rate_limit dependency under *dependant*, at any depth."""
    found = []
    for dep in getattr(dependant, "dependencies", []) or []:
        if getattr(dep.call, "_kazma_rate_limit", False):
            found.append(dep.call)
        found.extend(_limits(dep))
    return found


def _served(routes: Any) -> list[Any]:
    """Every route the app serves, with the path it is served at: FastAPI
    keeps an included router as one entry whose ``effective_candidates()``
    carry the include's prefix and dependencies (as
    ``tests/test_api_route_callers.py`` reads them)."""
    out: list[Any] = []
    for route in routes:
        effective = getattr(route, "effective_candidates", None)
        if callable(effective):
            out.extend(_served(effective()))
            continue
        inner = getattr(route, "original_router", None)
        out.extend(_served(inner.routes) if inner is not None else [route])
    return out


def open_limits_by_principal(app: Any) -> tuple[list[str], list[str]]:
    """(open routes limited per principal, open routes limited per address)."""
    from kazma_ui.auth import is_always_open

    wrong: list[str] = []
    right: list[str] = []
    for route in _served(app.routes):
        path = getattr(route, "path", "")
        dependant = getattr(route, "dependant", None)
        if not path or dependant is None or not is_always_open(path):
            continue
        for check in _limits(dependant):
            label = f"{sorted(getattr(route, 'methods', None) or ['WS'])} {path}"
            (right if getattr(check, "_kazma_rate_limit_per_address", False) else wrong).append(label)
    return wrong, right


def test_every_open_routes_rate_limit_is_per_address(monkeypatch) -> None:
    wrong, right = open_limits_by_principal(secured_app(monkeypatch))
    assert not wrong, f"open before sign-in and limited per caller-made cookie: {wrong}"
    # The gate sees what it guards: the invitations and the OIDC start.
    assert {"['POST'] /api/invitations/lookup", "['POST'] /api/invitations/accept",
            "['GET'] /api/auth/oidc/start"} <= set(right), right


def test_negative_control_an_open_route_limited_per_principal_is_caught() -> None:
    from kazma_ui.rate_limit import rate_limit

    planted = FastAPI()

    @planted.post("/api/invitations/lookup", dependencies=[Depends(rate_limit("invitation", 10))])
    def lookup() -> None:
        return None

    @planted.get("/api/auth/oidc/start", dependencies=[Depends(rate_limit("oidc_start", 10, per_address=True))])
    def start() -> None:
        return None

    wrong, right = open_limits_by_principal(planted)
    assert wrong == ["['POST'] /api/invitations/lookup"]
    assert right == ["['GET'] /api/auth/oidc/start"]


# -- one rule groups an address ---------------------------------------------------


def slash_64_sites(source: str, module: str) -> list[str]:
    """Every function of *source* that names a /64 network in a string."""
    sites = []

    def visit(node: ast.AST, function: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, child.name)
                continue
            if isinstance(child, ast.Expr) and isinstance(child.value, ast.Constant):
                continue  # a docstring says it, code does not
            if isinstance(child, ast.JoinedStr):
                if any(isinstance(v, ast.Constant) and "/64" in str(v.value) for v in child.values):
                    sites.append(f"{module}:{function}")
                continue
            if isinstance(child, ast.Constant) and isinstance(child.value, str) and "/64" in child.value:
                sites.append(f"{module}:{function}")
            visit(child, function)

    visit(ast.parse(source), "<module>")
    return sites


def _tracked_python(folder: str) -> list[Path]:
    listed = subprocess.run(["git", "ls-files", "--", f"{folder}/*.py"], cwd=ROOT, capture_output=True,
                            text=True, check=True).stdout.split()
    return [ROOT / name for name in listed]


def test_an_address_is_grouped_by_one_function() -> None:
    sites = []
    for path in _tracked_python("kazma-ui/kazma_ui"):
        sites += slash_64_sites(path.read_text(encoding="utf-8"), path.relative_to(ROOT).as_posix())
    assert sites == ["kazma-ui/kazma_ui/rate_limit.py:address_key"], sites


def test_negative_control_a_second_copy_of_the_64_rule_is_found() -> None:
    planted = 'def key(ip):\n    return str(ipaddress.ip_network(f"{ip}/64", strict=False))\n'
    assert slash_64_sites(planted, "x.py") == ["x.py:key"]
