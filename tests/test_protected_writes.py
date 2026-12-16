"""Install paths, relocated files and child process boundaries."""
from __future__ import annotations

import zipfile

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


@pytest.mark.parametrize("key", ["KAZMA_MEMORY_STATE_DB", "KAZMA_MEMORY_OPS_DB", "KAZMA_KNOWLEDGE_GRAPH_DB",
                                 "KAZMA_VECTOR_DB", "KAZMA_HUB_DB", "KAZMA_FTS5_PATH"])
def test_relocated_database_and_sidecars(tmp_path, monkeypatch, key):
    from kazma_core.store_registry import is_kazma_store

    path = tmp_path / "moved.db"
    assert not is_kazma_store(path)
    monkeypatch.setenv(key, str(path))
    for suffix in ("", "-wal", "-shm", "-journal"):
        assert is_kazma_store(str(path) + suffix)


@pytest.mark.parametrize("location", ["relative.db", "~/expanded.db", "nested/../normalized.db"])
def test_hub_override_and_sidecars_use_the_opened_path(tmp_path, monkeypatch, location):
    from pathlib import Path

    from kazma_core import paths, store_registry

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("KAZMA_HUB_DB", location)
    actual = Path(location).expanduser().resolve()
    assert Path(paths.hub_registry_db()) == actual
    for suffix in ("", "-wal", "-shm", "-journal"):
        assert store_registry.is_kazma_store(str(actual) + suffix, write=True)
    assert not store_registry.is_kazma_store(actual.with_name("neighbor.db"), write=True)


def test_unzip_never_checks_just_a_prefix(tmp_path):
    from kazma_core.safety import shell_paths

    with zipfile.ZipFile(tmp_path / "many.zip", "w") as archive:
        for i in range(512):
            archive.writestr(f"{i}.txt", "")
    assert isinstance(shell_paths._unzip_targets(["many.zip"], tmp_path), str)
    assert shell_paths._unzip_targets(["-l", "many.zip"], tmp_path) == []


def test_low_launch_checks_secret_labels(monkeypatch):
    from types import SimpleNamespace

    from kazma_core.security import low_integrity as low

    monkeypatch.setattr(low, "_low_wanted", lambda tool: True)
    monkeypatch.setattr(low, "status", lambda: SimpleNamespace(secrets_open=["private"]))
    with pytest.raises(low._LowIntegrityError, match="private"):
        low.low_command(["test"], tool="shell_exec")


def test_secret_replacement_labels_the_empty_sibling(tmp_path, monkeypatch):
    from kazma_core.env_files import write_env_text
    from kazma_core.security import integrity_labels, low_integrity

    seen = []
    monkeypatch.setattr(low_integrity, "armed", lambda: True)
    monkeypatch.setattr(low_integrity, "supported", lambda: True)
    monkeypatch.setattr(integrity_labels, "set_label", lambda p, label: seen.append((p.read_bytes(), label)))
    assert write_env_text(tmp_path / "test.env", "TEST=value")
    assert seen == [(b"", integrity_labels.NO_READ_UP_FILE)]


def test_docker_command_uses_safe_imports():
    import json
    from pathlib import Path

    def safe(line):
        argv = json.loads(line.removeprefix("CMD "))
        return argv[:2] == ["python", "-P"]

    dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(encoding="utf-8")
    assert not safe('CMD ["python", "-m", "uvicorn"]')
    assert safe(next(line for line in dockerfile.splitlines() if line.startswith("CMD ")))


def test_movable_store_register_has_every_database():
    import ast
    import inspect

    from kazma_core import paths, store_registry

    def missing(source):
        found = {(node.value, f.name) for f in ast.parse(source).body if isinstance(f, ast.FunctionDef)
                 for node in ast.walk(f) if isinstance(node, ast.Constant) and isinstance(node.value, str)
                 and node.value.startswith("KAZMA_") and node.value.endswith(("_DB", "_FTS5_PATH"))}
        return found - set(store_registry._MOVED_STORES.items())

    assert missing('def future_db(): return os.environ.get("KAZMA_FUTURE_DB")')
    assert not missing(inspect.getsource(paths))


def test_vector_store_follows_its_folder(tmp_path, monkeypatch):
    from kazma_core.store_registry import is_kazma_store

    path = tmp_path / "relocated" / "segment" / "vectors.bin"
    assert not is_kazma_store(path)
    monkeypatch.setenv("KAZMA_VECTOR_PATH", str(tmp_path / "relocated"))
    assert is_kazma_store(path)
