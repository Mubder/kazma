"""Install paths, relocated files and child process boundaries."""
from __future__ import annotations

import pytest


@pytest.mark.parametrize("code", [
    "x, *items = ['a', target]; open(items[0], 'w')",
    "parts = ['C:', 'app', 'x.py']; open('/'.join(parts), 'w')",
    "Path(*['C:/', 'app', 'x.py']).write_text('a')",
    "try: raise ValueError(target)\nexcept ValueError as e: open(e.args[0], 'w')",
    "open(b'/'.join([b'C:', b'app', b'x.py']), 'wb')",
    """db.execute("VACUUM INTO 'C:/app/x.py'")""",
    "os.system('del C:/app/x.py')",
    "sqlite3.connect('file:C:/app/x.py?mode=rwc', uri=True)",
])
def test_composed_install_writes(code):
    from kazma_core.safety.python_writes import install_path_use

    def classify(text):
        return "code" if text.replace("\\", "/") == "C:/app/x.py" else None

    prefix = "target = 'C:/app/x.py'\n" if "target" in code else ""
    assert install_path_use(prefix + code, classify)
    assert not install_path_use("open('C:/app/x.py', 'r')", classify)


def test_device_names_never_reach_the_filesystem(monkeypatch):
    from pathlib import Path

    from kazma_core import store_registry as stores

    def unexpected(*args, **kwargs):
        pytest.fail("resolved an untrusted device name")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "resolve", unexpected)
        for root in (r"\\?\C:", r"\\localhost\C$", r"\\127.0.0.1\C$", r"\\?\UNC\localhost\C$",
                     r"\\?\Volume{00000000-0000-0000-0000-000000000000}", r"\\?\GLOBALROOT\??\C:"):
            for predicate in (stores.is_kazma_store, stores.is_kazma_secret_file, stores.is_kazma_install_path):
                assert predicate(root + r"\data\settings.db")
