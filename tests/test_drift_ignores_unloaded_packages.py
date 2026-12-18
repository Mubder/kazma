"""The install watcher does not page a change Kazma never loads.

Live 2026-12-18: the owner installed a package for his own work into the
Python the install's ``.venv`` is built on. The environment leaves the
system's packages out, so the server never loads them, yet the watcher
named every rewritten file as "Kazma's install was changed outside a
deploy". A change to the interpreter's own standard library is still named.
"""

from __future__ import annotations

import sys
import sysconfig
from pathlib import Path

import pytest


@pytest.fixture
def interpreter(tmp_path, monkeypatch):
    from kazma_core.safety import install_drift

    root = tmp_path / "interpreter"
    paths = sysconfig.get_paths(vars={"base": str(root), "platbase": str(root),
                                      "installed_base": str(root), "installed_platbase": str(root)})
    stdlib = Path(paths["stdlib"])
    packages = Path(paths["purelib"])
    scripts = Path(paths["scripts"])
    for folder in (stdlib, packages / "somepkg", scripts):
        folder.mkdir(parents=True, exist_ok=True)
    (stdlib / "site.py").write_text("# site\n", encoding="utf-8")
    (packages / "somepkg" / "__init__.py").write_text("VERSION = 1\n", encoding="utf-8")
    (scripts / "sometool.exe").write_bytes(b"one")
    monkeypatch.setattr(install_drift, "_interpreter_root", lambda: root)
    monkeypatch.setattr(install_drift, "_interpreter_seen", None)
    return {"stdlib": stdlib, "packages": packages, "scripts": scripts}


def _changed() -> set[str]:
    from kazma_core.safety import install_drift

    return install_drift._interpreter_changes()


def test_a_package_installed_into_a_python_the_server_never_loads_from_is_not_named(interpreter):
    assert _changed() == set()  # the first look is the baseline
    (interpreter["packages"] / "somepkg" / "__init__.py").write_text("VERSION = 2\n", encoding="utf-8")
    (interpreter["packages"] / "otherpkg").mkdir()
    (interpreter["packages"] / "otherpkg" / "__init__.py").write_text("", encoding="utf-8")
    (interpreter["scripts"] / "sometool.exe").write_bytes(b"two")
    assert _changed() == set()


def test_control_the_standard_library_is_still_watched(interpreter):
    assert _changed() == set()
    (interpreter["stdlib"] / "site.py").write_text("# changed\n", encoding="utf-8")
    named = _changed()
    assert len(named) == 1 and next(iter(named)).endswith("site.py")


def test_control_packages_the_server_does_load_are_still_watched(interpreter, monkeypatch):
    """With the interpreter's package folder on sys.path (an environment that
    includes the system's packages, or no environment), a change there is
    a change to what Kazma runs, and is named."""
    monkeypatch.setattr(sys, "path", [*sys.path, str(interpreter["packages"])])
    assert _changed() == set()
    (interpreter["packages"] / "somepkg" / "__init__.py").write_text("VERSION = 2\n", encoding="utf-8")
    named = _changed()
    assert any(n.endswith("__init__.py") for n in named), named
