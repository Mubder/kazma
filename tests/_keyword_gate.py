"""Which calls of one function leave one keyword out: read from source.

The class gates that need a keyword at every call (``query_terms.coverage``'s
``asked=``, the checks of the user's words' ``names=``) read calls the same
way: however the function was imported (a name, an alias, the module, the
module under an alias, its dotted path, or -- in its own module -- its
definition), each name in its own scope (another function's local value of
the same name is not the function), and a function handed on as a value
(``partial``, a table, a default) is a call that cannot be read.
"""

from __future__ import annotations

import ast
import subprocess
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def product_sources() -> list[Path]:
    """The git-listed product and script files."""
    listed = subprocess.run(["git", "ls-files", "kazma-*/**/*.py", "scripts/*.py"], cwd=ROOT, capture_output=True,
                            text=True, check=True).stdout.split()
    return [ROOT / p for p in listed]


def _dotted(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return ""


def _own_nodes(scope: ast.AST) -> Iterator[ast.AST]:
    """The nodes of *scope*'s own body: a nested function or class is named
    here, its body is its own scope."""
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        node = todo.pop()
        yield node
        if not isinstance(node, _SCOPES):
            todo.extend(ast.iter_child_nodes(node))


def _bindings(scope: ast.AST, module: str, function: str, own: bool) -> dict[str, bool]:
    """The names *scope* binds, each True when it is *module*.*function*
    (imported under any name, or -- *own*, at the top of its own module --
    defined) and False when it is anything else: Python's rule, a name bound
    anywhere in a function is that function's own."""
    out: dict[str, bool] = {}
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        a = scope.args
        out |= {arg.arg: False for arg in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg) if arg}
    for node in _own_nodes(scope):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                name = alias.asname or alias.name
                out[name] = out.get(name, False) or (node.module == module and alias.name == function)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            out.setdefault(node.id, False)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined = own and isinstance(scope, ast.Module) and node.name == function
            out[node.name] = out.get(node.name, False) or defined
    return out


def _blank(value: ast.expr) -> bool:
    """A keyword given nothing: ``""``, ``()``, ``[]``, ``{}`` or ``set()``."""
    if isinstance(value, ast.Constant):
        return value.value in ("", None)
    if isinstance(value, (ast.Tuple, ast.List, ast.Set, ast.Dict)):
        return not (value.elts if not isinstance(value, ast.Dict) else value.keys)
    return isinstance(value, ast.Call) and _dotted(value.func) in ("set", "tuple", "list", "frozenset") \
        and not value.args


def calls_without(source: str, module: str, function: str, keyword: str, *, own: bool = False,
                  seen: list[int] | None = None) -> list[tuple[int, str]]:
    """Where *source* calls *module*.*function* with no *keyword*, or hands it
    on as a value: ``(line, "missing")``; where it gives *keyword* nothing
    (:func:`_blank`): ``(line, "blank")``. *own*: *source* is *module*'s own
    file, whose top-level definition is the function. *seen*: receives the
    line of every call read (a gate that reads none is looking elsewhere)."""
    tree = ast.parse(source)
    package, _, leaf = module.rpartition(".")
    modules = {module}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == package:
            modules |= {a.asname or a.name for a in node.names if a.name == leaf}
        elif isinstance(node, ast.Import):
            modules |= {a.asname for a in node.names if a.name == module and a.asname}

    def is_it(node: ast.AST, stack: list[dict[str, bool]]) -> bool:
        if isinstance(node, ast.Name):
            return next((scope[node.id] for scope in reversed(stack) if node.id in scope), False)
        return isinstance(node, ast.Attribute) and node.attr == function and _dotted(node.value) in modules

    out: list[tuple[int, str]] = []

    def visit(node: ast.AST, stack: list[dict[str, bool]]) -> None:
        if isinstance(node, _SCOPES):
            stack = [*stack, _bindings(node, module, function, own)]
        if isinstance(node, ast.Call) and is_it(node.func, stack):
            if seen is not None:
                seen.append(node.lineno)
            given = next((k.value for k in node.keywords if k.arg == keyword), None)
            if given is None:
                out.append((node.lineno, "missing"))
            elif _blank(given):
                out.append((node.lineno, "blank"))
            for child in (*node.args, *node.keywords):
                visit(child, stack)
            return
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load) and is_it(node, stack):
            out.append((node.lineno, "missing"))
            return
        for child in ast.iter_child_nodes(node):
            visit(child, stack)

    visit(tree, [_bindings(tree, module, function, own)])
    return sorted(out)
