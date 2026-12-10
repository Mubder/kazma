"""Every vault name Kazma itself keeps is refused to the agent's vault tools (2026-12).

The agent's ``vault_list`` / ``vault_retrieve`` / ``vault_store`` /
``vault_delete`` refuse Kazma's own rows (``vault.is_kazma_owned_secret``):
settings secrets (``cfg:``) and install-scoped names. The offsite backup's
passwords (``backups.offsite.webdav.password``, ``.ftp.password``,
``.s3.secret_key``) are neither: the backup route stores them under their
plain names, and the vault reads them as the install's
(``_INSTALL_NAMES_ONCE_ENFORCED``) -- but the predicate did not ask that
list, so the tools listed them and would hand them out, with only the
approval card between a planted instruction and the password.

Now the predicate asks that list too. The class gate reads the product
source: every literal vault name (or f-string with a literal start) handed
to a vault read, write or check -- any call whose function's name holds
``vault`` -- must be one the predicate calls Kazma's. The control is the
predicate of before, which leaves the three offsite names out.
"""

from __future__ import annotations

import ast
import asyncio
import json
import subprocess
from pathlib import Path

import pytest
from kazma_core.agent.tool_refusal import RefusedBeforeEffect
from kazma_core.security import vault as vault_mod

ROOT = Path(__file__).resolve().parents[1]

OFFSITE = ("backups.offsite.webdav.password", "backups.offsite.ftp.password", "backups.offsite.s3.secret_key")

#: Calls whose name holds "vault" but that take no vault name first.
NOT_A_NAME = frozenset({"VaultWriteFailed", "VaultScopeError", "VaultKeyMismatch", "VaultUnavailable"})


def _old_predicate(name: str) -> bool:
    """The predicate before 2026-12."""
    clean = str(name or "").strip()
    return clean.startswith(vault_mod.CONFIG_SECRET_PREFIX) or vault_mod.is_install_scoped_secret(clean)


def _literal_start(node: ast.expr) -> str | None:
    """A name's text, or the literal start of an f-string; None otherwise."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
        return str(node.values[0].value)
    return None


def vault_names(sources: dict[str, str]) -> dict[str, set[str]]:
    """Every literal vault name (or literal start) the product hands a vault
    call, with where."""
    found: dict[str, set[str]] = {}
    for rel, text in sources.items():
        if "vault" not in text.lower():
            continue
        for call in ast.walk(ast.parse(text)):
            if not (isinstance(call, ast.Call) and call.args):
                continue
            func = call.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            callee = ast.unparse(func)
            if "vault" not in callee.lower() or name in NOT_A_NAME or callee.startswith("os.environ"):
                continue
            literal = _literal_start(call.args[0])
            if literal and "." in literal and " " not in literal:
                found.setdefault(literal, set()).add(f"{rel}:{call.lineno}")
    return found


def _product_sources() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "kazma-*/**/*.py"], cwd=ROOT, capture_output=True,
                            text=True, check=True).stdout.split()
    return {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in listed
            if "/tests/" not in rel and (ROOT / rel).exists()}


def not_kazmas(names: dict[str, set[str]], predicate=vault_mod.is_kazma_owned_secret) -> list[str]:
    return sorted(f"{name} ({sorted(where)[0]})" for name, where in names.items() if not predicate(name))


def test_every_name_kazma_keeps_is_refused_to_the_agents_tools() -> None:
    names = vault_names(_product_sources())
    assert set(OFFSITE) <= set(names), "the gate reads no offsite name"
    assert any(n.startswith("email.") for n in names), "the gate reads no mail name"
    assert not_kazmas(names) == []


def test_control_the_predicate_of_before_left_the_offsite_passwords_out() -> None:
    left = not_kazmas(vault_names(_product_sources()), _old_predicate)
    assert {entry.split(" ")[0] for entry in left} == set(OFFSITE)


@pytest.fixture
def vault(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_VAULT_KEY", "v" * 64)
    v = vault_mod.SecretVault(db_path=str(tmp_path / "vault.db"))
    monkeypatch.setattr(vault_mod, "get_vault", lambda: v)
    for name in OFFSITE:
        v.store(name, f"secret-of-{name}", category="backups")
    v.store("my_weather_key", "weather-value", category="general")
    yield v
    v.close()


@pytest.mark.parametrize("name", OFFSITE)
def test_retrieve_refuses_an_offsite_password(vault, name, monkeypatch) -> None:
    from kazma_skills.native.secret_vault import tools

    with pytest.raises(RefusedBeforeEffect) as caught:
        asyncio.run(tools.vault_retrieve(name))
    assert f"secret-of-{name}" not in str(caught.value)
    monkeypatch.setattr(vault_mod, "is_kazma_owned_secret", _old_predicate)  # control
    assert f"secret-of-{name}" in asyncio.run(tools.vault_retrieve(name))


def test_store_cannot_replace_an_offsite_password(vault, monkeypatch) -> None:
    from kazma_skills.native.secret_vault import tools

    with pytest.raises(RefusedBeforeEffect):
        asyncio.run(tools.vault_store(OFFSITE[0], "attacker", "backups"))
    assert vault.retrieve(OFFSITE[0]) == f"secret-of-{OFFSITE[0]}"


def test_the_list_leaves_the_offsite_passwords_out(vault, monkeypatch) -> None:
    from kazma_skills.native.secret_vault import tools

    names = {row["name"] for row in json.loads(asyncio.run(tools.vault_list()))}
    assert names == {"my_weather_key"}
    monkeypatch.setattr(vault_mod, "is_kazma_owned_secret", _old_predicate)  # control
    names = {row["name"] for row in json.loads(asyncio.run(tools.vault_list()))}
    assert set(OFFSITE) <= names


def test_control_the_gate_finds_a_name_the_predicate_misses() -> None:
    planted = {"planted.py": 'def save(v):\n    _store_vault_global("backups.offsite.sftp.password", v)\n'}
    assert not_kazmas(vault_names(planted), _old_predicate) == [
        "backups.offsite.sftp.password (planted.py:2)"]
