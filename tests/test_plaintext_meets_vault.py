"""A plaintext secret meets the vault: one rule, tested by enumeration (Spaces S1-33).

A settings row (or ``kazma.yaml``) can still hold a secret as plaintext. The
move into the vault -- on read, and at boot -- is a migration, not a save,
and four review rounds of 2026-12-02 each found one more ordering it got
wrong: an older token over a newer copy, a migrated row outranking a real
save at settling, a member's read moving the owner's token into the member's
space, a copy that does not open counted as holding the secret, an older
plaintext overwriting a newer install-wide copy. The rule is now written
once (``kazma_core.security.plaintext_meets_vault``, applied by
``SecretVault.migrate_plaintext`` in one transaction; AGENTS.md section 70
(4) has the table), and this file checks it against every combination of its
inputs rather than one example at a time:

* the plaintext: absent (the row is already a pointer), or dated oldest, in
  between, newest, or unknown;
* the owner's row with no tenant and its ``default`` row: each absent, not
  opening, a save's copy (two dates), or a migrated copy (a date, or none);
* Spaces off (no tenant, the owner's, another tenant's work) or enforced
  (the owner's, a member's, no space bound);
* an install-wide name or the owner's twinned one;
* the read path or the boot path.

Invariants, for each combination: (1) the newest real value wins in every
copy; (2) nothing moves into another space, and a member never reads the
owner's value; (3) nothing readable is lost -- when nothing may move, nothing
changes; (4) a copy that does not open never blocks a working value.

Then the six cases the review proved, by name; the guard for a vault whose
key opens nothing; the one transaction; dates carried by settling and
consolidation; and the gate over every caller that writes as a migration.
"""

from __future__ import annotations

import ast
import contextlib
import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from kazma_core import config_store as config_store_mod
from kazma_core.config_store import ConfigStore, is_vault_ref
from kazma_core.security import vault as vault_mod
from kazma_core.security.vault import MIGRATED, SecretVault
from kazma_core.spaces import scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID, bind_scope
from kazma_core.tenant_context import tenant_scope

ROOT = Path(__file__).resolve().parents[1]

T0, T1, T2, T3, T4 = (f"2026-0{m}-01T00:00:00+00:00" for m in range(1, 6))

NAMES = {
    "owner": "connectors.github.oauth_token",  # the owner's two rows, a member's own copy beside them
    "install": "llm.api_key",                   # one value install-wide
}

PLAIN = "plain-value"
NONE_ROW = "none-row-value"
DEFAULT_ROW = "default-row-value"
MEMBER = "member-own-value"
PROOF = "cfg:proof.of.the.key"


@pytest.fixture
def vault(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_VAULT_KEY", "c" * 64)
    v = SecretVault(db_path=str(tmp_path / "vault.db"))
    monkeypatch.setattr(vault_mod, "_vault", v)
    monkeypatch.setattr(vault_mod, "_vault_init_attempted", True)
    vault_mod.reset_posture_cache()
    yield v
    v.close()
    vault_mod.reset_posture_cache()


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DB_BACKEND", "sqlite")
    s = ConfigStore(db_path=str(tmp_path / "settings.db"), yaml_path=str(tmp_path / "none.yaml"))
    yield s
    s.close()


def _vname(key: str) -> str:
    return config_store_mod._secret_vault_name(key, "x") or config_store_mod._vault_secret_name(key)


# ── Planting ────────────────────────────────────────────────────────────

ABSENT = ("absent",)
UNREADABLE = ("unreadable",)


def _plant_row(vault: SecretVault, name: str, scope_id: str | None, state: tuple, value: str) -> None:
    """One vault row in *state*: a save's copy ``("saved", date)``, a
    migrated one ``("migrated", date or None)``, one that does not open, or
    none."""
    if state == ABSENT:
        return
    with vault._lock:
        if state == UNREADABLE:
            ct, nonce, key_id, meta, date = os.urandom(40), os.urandom(12), None, "{}", T1
        else:
            kind, date = state
            ct, nonce, key_id = vault._seal(name, value, scope_id)
            meta = json.dumps({MIGRATED: date or ""}) if kind == "migrated" else "{}"
            date = date or T4  # the column's date; a migrated copy's own is its mark
        vault._conn.execute(
            "INSERT INTO secrets (id, name, encrypted_value, nonce, category, metadata, tenant_id, "
            "created_at, updated_at, key_id) VALUES (?, ?, ?, ?, 'config', ?, ?, ?, ?, ?)",
            (os.urandom(8).hex(), name, ct, nonce, meta, scope_id, date, date, key_id))


def _plant_setting(settings: ConfigStore, key: str, value: object, date: str) -> None:
    with settings._lock:
        conn = settings._get_conn()
        conn.execute("INSERT OR REPLACE INTO settings (key, value, category, updated_at) VALUES (?, ?, ?, ?)",
                     (key, json.dumps(value), "connectors", date))
        conn.commit()
    settings._clear_cache()


def _setting(settings: ConfigStore, key: str):
    with settings._lock:
        row = settings._get_conn().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row is not None else None


def _rows(vault: SecretVault, name: str) -> dict:
    with vault._lock:
        rows = vault._conn.execute(
            "SELECT name, tenant_id, key_id, encrypted_value, nonce, metadata, updated_at FROM secrets "
            "WHERE name = ?", (name,)).fetchall()
    return {r["tenant_id"]: r for r in rows}


def _snapshot(vault: SecretVault, name: str) -> dict:
    return {t: (bytes(r["encrypted_value"]), bytes(r["nonce"]), r["metadata"], r["updated_at"])
            for t, r in _rows(vault, name).items()}


def _opens(vault: SecretVault, row) -> str | None:
    try:
        return vault._open_row(row)
    except Exception:  # noqa: BLE001 -- "does not open" is the answer
        return None


# ── The rule, as the test states it (independent of the code) ─────────

def _when(text: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(text) if text else None
    except ValueError:
        return None


def _rank(date: str | None, kind: int) -> tuple:
    """Known dates over unknown, newer over older, then a save's copy (2)
    over a migrated one (1) over the plaintext (0)."""
    when = _when(date)
    return (when is not None, when.timestamp() if when else 0.0, kind)


def _rank_of_row(row) -> tuple:
    meta = json.loads(row["metadata"] or "{}")
    if MIGRATED in meta:
        return _rank(meta[MIGRATED] or None, 1)
    return _rank(row["updated_at"], 2)


ROW_STATES = [ABSENT, UNREADABLE, ("saved", T1), ("saved", T3), ("migrated", T2), ("migrated", None)]
PLAINTEXTS = [None, T0, T2, T4, "unknown"]  # None: absent (the row is already a pointer)

READ_MODES = ["off-none", "off-owner", "off-other", "on-owner", "on-member", "on-none"]
BOOT_MODES = ["off-none", "on-none"]


def _bound(mode: str):
    if mode == "on-owner":
        return bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID)
    if mode == "on-member":
        return bind_scope("space-b", "someone")
    if mode == "off-owner":
        return tenant_scope(OWNER_SPACE_ID)
    if mode == "off-other":
        return tenant_scope("alice")
    return contextlib.nullcontext()


def _as_owner(mode: str):
    return bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID) if mode.startswith("on") else tenant_scope(OWNER_SPACE_ID)


def _one_case(vault, settings, kind: str, mode: str, path: str, plaintext, none_state, default_state) -> list[str]:
    """Plant one combination, run the path, and return every invariant it breaks."""
    key = NAMES[kind]
    name = _vname(key)
    with vault._lock:
        vault._conn.execute("DELETE FROM secrets")
    with settings._lock:
        settings._get_conn().execute("DELETE FROM settings")
        settings._get_conn().commit()
    settings._clear_cache()
    vault._scoped_miss_warned.clear()
    _plant_row(vault, PROOF, None, ("saved", T1), "proof")  # the vault's key is proven
    if kind == "owner":
        with bind_scope("space-b", "someone") if mode.startswith("on") else contextlib.nullcontext():
            vault.store(name, MEMBER, category="config",
                        **({} if mode.startswith("on") else {"tenant_id": "space-b"}))
    _plant_row(vault, name, None, none_state, NONE_ROW)
    _plant_row(vault, name, OWNER_SPACE_ID, default_state, DEFAULT_ROW)
    if plaintext is None:
        _plant_setting(settings, key, f"vault://{name}", T0)
    else:
        _plant_setting(settings, key, PLAIN, plaintext)
    before = _snapshot(vault, name)
    owner_scopes = {None, OWNER_SPACE_ID} & set(before)

    answered = moved = None
    if path == "read":
        with _bound(mode):
            answered = settings.get(key)
    else:
        moved, left = settings.move_plaintext_secrets()
    settings._clear_cache()
    after = _rows(vault, name)
    problems: list[str] = []

    def problem(text: str) -> None:
        problems.append(f"{kind}/{mode}/{path} plaintext={plaintext} none={none_state} "
                        f"default={default_state}: {text}")

    if kind == "owner" and _snapshot(vault, name).get("space-b") != before.get("space-b"):
        problem("the member's own copy changed (invariant 2)")
    may_move = mode not in ("off-other", "on-member")

    if plaintext is None or not may_move:
        if _snapshot(vault, name) != before:
            problem("a copy changed though nothing may move (invariant 3)")
        expected_row = f"vault://{name}" if plaintext is None else PLAIN
        if _setting(settings, key) != expected_row:
            problem(f"the settings row is {_setting(settings, key)!r}")
        if plaintext is not None and path == "read":
            if mode == "on-member" and kind == "owner" and answered != MEMBER:
                problem(f"a member read {answered!r}, not the member's own copy (invariant 2)")
            if mode != "on-member" or kind == "install":
                if answered != PLAIN:
                    problem(f"the read answered {answered!r}, not the plaintext it left")
        return problems

    candidates = [(_rank(None if plaintext == "unknown" else plaintext, 0), PLAIN)]
    for state, value in ((none_state, NONE_ROW), (default_state, DEFAULT_ROW)):
        if state not in (ABSENT, UNREADABLE):
            kind_rank = 1 if state[0] == "migrated" else 2
            candidates.append((_rank(state[1], kind_rank), value))
    best = max(r for r, _ in candidates)
    winners = {v for r, v in candidates if r == best}

    copies = {t: r for t, r in after.items() if t in (None, OWNER_SPACE_ID)}
    expected_scopes = owner_scopes or {None}
    if set(copies) != expected_scopes:
        problem(f"copies at {sorted(map(str, copies))}, expected {sorted(map(str, expected_scopes))}")
    held = {t: _opens(vault, r) for t, r in copies.items()}
    if any(v is None for v in held.values()):
        problem("a copy still does not open (invariant 4)")
    values = set(held.values())
    if len(values) != 1 or not values <= winners:
        problem(f"copies hold {values}, the newest real value is one of {winners} (invariant 1)")
    # A copy written from the plaintext is a migrated copy with its date.
    written_rank = best if best[2] else (*best[:2], 1)
    for t, r in copies.items():
        changed = before.get(t) is None or _snapshot(vault, name)[t] != before[t]
        if changed and _rank_of_row(r) != written_rank:
            problem(f"the copy {t} was written without the winner's date and kind")
    if not is_vault_ref(_setting(settings, key)):
        problem("the settings row is still plaintext after the move")
    winner = next(iter(values)) if len(values) == 1 else None
    if path == "read":
        bound_owner = mode in ("off-owner", "on-owner")
        if bound_owner and answered != winner:
            problem(f"the owner's read answered {answered!r}, not {winner!r}")
        if not bound_owner and answered not in (winner, None):
            problem(f"unbound work read {answered!r}")
    elif moved != [key]:
        problem(f"the boot move said moved={moved}")
    with _as_owner(mode):
        if settings.get(key) != winner:
            problem("the owner's next read does not answer the winner")
    return problems


@pytest.mark.real_preconditions
@pytest.mark.parametrize("kind", sorted(NAMES))
@pytest.mark.parametrize("mode,path", [(m, "read") for m in READ_MODES] + [(m, "boot") for m in BOOT_MODES])
def test_every_combination_keeps_the_invariants(vault, settings, monkeypatch, kind, mode, path) -> None:
    monkeypatch.setattr(scope, "_enforced", mode.startswith("on"))
    problems: list[str] = []
    cases = 0
    for plaintext in PLAINTEXTS:
        for none_state in ROW_STATES:
            for default_state in ROW_STATES:
                problems += _one_case(vault, settings, kind, mode, path, plaintext, none_state, default_state)
                cases += 1
    assert cases == len(PLAINTEXTS) * len(ROW_STATES) ** 2
    assert problems == [], f"{len(problems)} broken of {cases}:\n" + "\n".join(problems[:25])


def test_control_the_rule_of_f2dc415a9_breaks_the_invariants(vault, settings, monkeypatch) -> None:
    """The migration of f2dc415a9 -- keep any held copy, even one that does
    not open; write the caller's space -- run through the same enumeration:
    it breaks invariants 1 and 4 (the plaintext saved while the vault was
    off, and a copy that does not open)."""
    from kazma_core.security.plaintext_meets_vault import Move

    def migrate_before(self, name, value, *, saved_at=None, category="config"):
        held = vault._copy_rows(name, [None, OWNER_SPACE_ID])
        if held:
            return Move("kept", OWNER_SPACE_ID, ())
        self.store(name, value, category=category)
        return Move("moved", OWNER_SPACE_ID, ())

    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setattr(SecretVault, "migrate_plaintext", migrate_before)
    problems = []
    for none_state in ROW_STATES:
        problems += _one_case(vault, settings, "owner", "off-owner", "read", T4, none_state, ABSENT)
    assert any("invariant 4" in p for p in problems) and any("invariant 1" in p for p in problems)


# ── The six cases the review proved, by name ───────────────────────────

def _owner_rows(vault, name):
    return {t: _opens(vault, r) for t, r in _rows(vault, name).items()}


@pytest.mark.real_preconditions
def test_probe_1_a_copy_that_does_not_open_does_not_hold_the_secret(vault, settings) -> None:
    """f2dc415a9 counted the copy as held: the plaintext was dropped, the row
    became a pointer, and every read after the first answered None."""
    name = _vname(NAMES["owner"])
    _plant_row(vault, PROOF, None, ("saved", T1), "proof")
    _plant_row(vault, name, None, UNREADABLE, "")
    _plant_setting(settings, NAMES["owner"], PLAIN, T1)
    with tenant_scope(OWNER_SPACE_ID):
        assert settings.get(NAMES["owner"]) == PLAIN
        settings._clear_cache()
        assert settings.get(NAMES["owner"]) == PLAIN  # every later read too
    assert _owner_rows(vault, name) == {None: PLAIN}


@pytest.mark.real_preconditions
def test_probe_2_a_value_saved_while_the_vault_was_off_is_the_newer_one(vault, settings) -> None:
    """The vault's copy is from T1; the setting was saved again at T3 with
    the vault off (``_note_plaintext_fallback``). The move kept T1's copy."""
    name = _vname(NAMES["owner"])
    _plant_row(vault, name, OWNER_SPACE_ID, ("saved", T1), "saved-before-the-vault-went-off")
    _plant_setting(settings, NAMES["owner"], "saved-while-it-was-off", T3)
    with tenant_scope(OWNER_SPACE_ID):
        assert settings.get(NAMES["owner"]) == "saved-while-it-was-off"
    assert _owner_rows(vault, name) == {OWNER_SPACE_ID: "saved-while-it-was-off"}


@pytest.mark.real_preconditions
@pytest.mark.parametrize("key,enforced", [("voice.tts.api_key", True), ("llm.api_key", False)])
def test_probe_3_an_older_plaintext_never_overwrites_a_newer_install_copy(vault, settings, monkeypatch,
                                                                          key, enforced) -> None:
    monkeypatch.setattr(scope, "_enforced", enforced)
    name = _vname(key)
    _plant_row(vault, name, None, ("saved", T3), "the-newer-install-key")
    _plant_setting(settings, key, "an-older-plaintext-key", T1)
    settings.move_plaintext_secrets()
    assert set(_owner_rows(vault, name).values()) == {"the-newer-install-key"}
    assert is_vault_ref(_setting(settings, key))


@pytest.mark.real_preconditions
def test_probe_4_a_members_read_moves_nothing_into_the_members_space(vault, settings, monkeypatch) -> None:
    """Spaces enforced; the owner's GitHub token still a plaintext row. A
    member's read of the plain key moved it into space-b: the owner then
    read None, the member the owner's token."""
    monkeypatch.setattr(scope, "_enforced", True)
    key, name = NAMES["owner"], _vname(NAMES["owner"])
    _plant_setting(settings, key, "the-owners-token", T1)
    with bind_scope("space-b", "someone"):
        assert settings.get(key) is None  # never the owner's plaintext
    assert _rows(vault, name) == {} and _setting(settings, key) == "the-owners-token"
    settings._clear_cache()
    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        assert settings.get(key) == "the-owners-token"
    assert _owner_rows(vault, name) == {None: "the-owners-token"}
    settings._clear_cache()
    with bind_scope("space-b", "someone"):
        assert settings.get(key) is None


@pytest.mark.real_preconditions
def test_probe_5_the_boot_move_goes_on_past_a_key_that_fails(vault, settings, monkeypatch) -> None:
    """Spaces enforced, no space bound: a ``connectors.x.`` structure raised
    NoSpaceBound out of the move and stopped every key after it. It now
    moves to the owner's copies by name; and a key that fails is listed as
    left while the keys after it still move."""
    monkeypatch.setattr(scope, "_enforced", True)
    _plant_setting(settings, "connectors.x.credentials", {"username": "me", "password": "x-pass"}, T1)
    _plant_setting(settings, "llm.api_key", "the-provider-key", T1)
    moved, left = settings.move_plaintext_secrets()
    assert sorted(moved) == ["connectors.x.credentials", "llm.api_key"] and left == []
    assert set(_owner_rows(vault, _vname("connectors.x.credentials.password")).values()) == {"x-pass"}

    real = ConfigStore._move_one_plaintext

    def first_fails(self, key, val, category):
        if key == "connectors.github.oauth_token":
            raise RuntimeError("disk I/O error")
        return real(self, key, val, category)

    _plant_setting(settings, "connectors.github.oauth_token", "a-token", T1)
    _plant_setting(settings, "voice.tts.api_key", "a-voice-key", T1)
    monkeypatch.setattr(ConfigStore, "_move_one_plaintext", first_fails)
    moved, left = settings.move_plaintext_secrets()
    assert left == ["connectors.github.oauth_token"] and "voice.tts.api_key" in moved


@pytest.mark.real_preconditions
def test_probe_6_a_save_of_the_value_a_migrated_copy_holds_makes_it_a_saves(vault) -> None:
    """The save read back the same value and was skipped as unchanged, so the
    copy kept the plaintext's old date and lost at settling to an older save."""
    from kazma_core.config_store import _store_config_secret

    name = _vname(NAMES["owner"])
    _plant_row(vault, name, None, ("migrated", T0), "the-value")
    with tenant_scope(OWNER_SPACE_ID):
        assert _store_config_secret(vault, name, "the-value") is True
    row = _rows(vault, name)[None]
    assert MIGRATED not in json.loads(row["metadata"]) and _when(row["updated_at"]) > _when(T4)
    # An install name, through its own writer.
    install = _vname(NAMES["install"])
    _plant_row(vault, install, None, ("migrated", T0), "the-key")
    assert vault.store_install_scoped(install, "the-key", category="config") == 1
    assert MIGRATED not in json.loads(_rows(vault, install)[None]["metadata"])


def test_control_probe_6_the_skip_of_before_kept_the_mark(vault) -> None:
    from unittest import mock

    from kazma_core.config_store import _store_config_secret

    name = _vname(NAMES["owner"])
    _plant_row(vault, name, None, ("migrated", T0), "the-value")
    with tenant_scope(OWNER_SPACE_ID), mock.patch.object(
            SecretVault, "owners_copies_hold", lambda self, n, v, tenant_id=None: True):
        assert _store_config_secret(vault, name, "the-value") is False
    assert MIGRATED in json.loads(_rows(vault, name)[None]["metadata"])


# ── The rest of the rule ────────────────────────────────────────────────

@pytest.mark.real_preconditions
def test_a_vault_whose_key_opens_nothing_is_not_overwritten(vault, settings, caplog) -> None:
    """A wrong KAZMA_VAULT_KEY reads every row as not opening: the plaintext
    must not overwrite them all. Nothing moves, and the WARNING says why."""
    import logging

    name = _vname(NAMES["owner"])
    _plant_row(vault, name, None, UNREADABLE, "")
    _plant_row(vault, name, OWNER_SPACE_ID, UNREADABLE, "")
    before = _snapshot(vault, name)
    _plant_setting(settings, NAMES["owner"], PLAIN, T1)
    with caplog.at_level(logging.WARNING, logger="kazma_core.security.vault"), tenant_scope(OWNER_SPACE_ID):
        assert settings.get(NAMES["owner"]) == PLAIN
    assert _snapshot(vault, name) == before and _setting(settings, NAMES["owner"]) == PLAIN
    assert any("KAZMA_VAULT_KEY" in r.getMessage() for r in caplog.records)


def test_the_check_and_the_writes_are_one_transaction(vault) -> None:
    """``BEGIN IMMEDIATE`` before the copies are read, ``COMMIT`` after the
    last write: the server and the CLI can both migrate."""
    statements: list[str] = []
    vault._conn.set_trace_callback(statements.append)
    try:
        vault.migrate_plaintext(_vname(NAMES["owner"]), "a-value", saved_at=T1)
    finally:
        vault._conn.set_trace_callback(None)
    begin = next(i for i, s in enumerate(statements) if s.startswith("BEGIN IMMEDIATE"))
    read = next(i for i, s in enumerate(statements) if s.startswith("SELECT id, name, tenant_id"))
    write = max(i for i, s in enumerate(statements) if s.startswith("INSERT INTO secrets"))
    commit = max(i for i, s in enumerate(statements) if s == "COMMIT")
    assert begin < read < write < commit


@pytest.mark.real_preconditions
def test_settling_and_consolidation_carry_each_copys_real_date(vault, settings) -> None:
    """``settle_copies`` stamped the copies it gave a value with the day it
    ran, and consolidation rewrote install copies as saves made that day: a
    plaintext saved in between then lost to them."""
    name = _vname(NAMES["owner"])
    _plant_row(vault, name, None, ("migrated", T3), "moved-at-boot")
    _plant_row(vault, name, OWNER_SPACE_ID, ("saved", T1), "an-older-save")
    assert vault.settle_copies() == [name]
    for row in _rows(vault, name).values():
        assert _rank_of_row(row) == _rank(T3, 1) and _opens(vault, row) == "moved-at-boot"
    install = _vname(NAMES["install"])
    _plant_row(vault, install, OWNER_SPACE_ID, ("saved", T2), "the-key")
    _plant_row(vault, install, None, ("migrated", T1), "an-older-key")
    assert vault.consolidate_install_scoped() == [install]
    for row in _rows(vault, install).values():
        assert _rank_of_row(row) == _rank(T2, 2) and _opens(vault, row) == "the-key"
    # So a plaintext saved after the winning copy, before the settling ran, still wins.
    _plant_setting(settings, NAMES["owner"], "saved-at-T4", T4)
    with tenant_scope(OWNER_SPACE_ID):
        assert settings.get(NAMES["owner"]) == "saved-at-T4"


@pytest.mark.real_preconditions
def test_control_copies_dated_the_day_they_were_settled_beat_a_newer_plaintext(vault, settings) -> None:
    name = _vname(NAMES["owner"])
    _plant_row(vault, name, None, ("migrated", T3), "moved-at-boot")
    _plant_row(vault, name, OWNER_SPACE_ID, ("saved", T1), "an-older-save")
    vault.settle_copies()
    with vault._lock:  # the stamp of before: today's date, a save's copy
        vault._conn.execute("UPDATE secrets SET updated_at = ?, metadata = '{}' WHERE name = ?",
                            (datetime.now().astimezone().isoformat(), name))
    _plant_setting(settings, NAMES["owner"], "saved-at-T4", T4)
    with tenant_scope(OWNER_SPACE_ID):
        assert settings.get(NAMES["owner"]) == "moved-at-boot"


@pytest.mark.real_preconditions
def test_a_stored_structures_leaf_meets_the_owners_newer_copy(vault, settings) -> None:
    """The boot move re-writes a ``connectors.x.credentials`` structure with
    ``set()``; its password leaf has the owner's other copy even with Spaces
    off. The older plaintext leaf does not overwrite the newer copy."""
    leaf = _vname("connectors.x.credentials.password")
    assert leaf.startswith("cfg:connectors.x.") and vault_mod._owners_twin(leaf, None) == OWNER_SPACE_ID
    _plant_row(vault, leaf, OWNER_SPACE_ID, ("saved", T3), "the-newer-password")
    _plant_setting(settings, "connectors.x.credentials", {"username": "me", "password": "an-older-one"}, T1)
    moved, left = settings.move_plaintext_secrets()
    assert moved == ["connectors.x.credentials"] and left == []
    assert _owner_rows(vault, leaf) == {OWNER_SPACE_ID: "the-newer-password"}


# ── Gate: who writes as a migration ─────────────────────────────────────

#: Every call that writes a secret as a migration -- a ``migration=`` that
#: is not the literal None, or a call of the migration's own functions:
#: (file, function) -> why it is one.
MIGRATION_CALLS = frozenset({"migrate_plaintext", "_migrate_config_secret", "_secret_to_vault"})
MIGRATION_WRITERS = {
    ("kazma-core/kazma_core/config_store.py", "_migrate_config_secret"):
        "the one door into the vault's rule (migrate_plaintext)",
    ("kazma-core/kazma_core/config_store.py", "_migrate_on_read"):
        "the lazy migration of a plaintext row on read",
    ("kazma-core/kazma_core/config_store.py", "_move_one_plaintext"):
        "the boot's move of a stored structure's plaintext leaves (set(migration=...))",
    ("kazma-core/kazma_core/config_store.py", "set"):
        "passes the boot's migration to _prepare_value_for_storage (None for every save)",
    ("kazma-core/kazma_core/config_store.py", "_prepare_value_for_storage"):
        "passes it on to the nested walk and _secret_to_vault",
    ("kazma-core/kazma_core/config_store.py", "_encrypt_nested_sensitive"):
        "passes it on to each leaf, and to _secret_to_vault",
    ("kazma-core/kazma_core/config_store.py", "_secret_to_vault"):
        "a save without one, the migration's rule with one",
}


def _migration_writes(files: dict[str, str]) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()

    def visit(rel: str, node: ast.AST, function: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(rel, child, child.name)
                continue
            if isinstance(child, ast.Call) and (
                    (getattr(child.func, "attr", None) or getattr(child.func, "id", None)) in MIGRATION_CALLS
                    or any(k.arg == "migration" and not (isinstance(k.value, ast.Constant)
                                                          and k.value.value is None)
                           for k in child.keywords)):
                found.add((rel, function))
            visit(rel, child, function)

    for rel, source in files.items():
        visit(rel, ast.parse(source), "<module>")
    return found


def _migration_files() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "--", "kazma-*/*.py"], cwd=ROOT, capture_output=True,
                            text=True, check=True).stdout.split()
    files = {}
    for rel in listed:
        if "/tests/" in rel:
            continue
        text = (ROOT / rel).read_text(encoding="utf-8", errors="replace")
        if "migration" in text or any(call in text for call in MIGRATION_CALLS):
            files[rel] = text
    return files


def test_every_migration_write_is_declared() -> None:
    """A migration never overwrites a newer copy and never moves a value into
    another space: a save passed off as one, or a migration passed off as a
    save, would break that. The files are the git-listed ones."""
    files = _migration_files()
    assert "kazma-core/kazma_core/config_store.py" in files, "the gate must read the git-listed files"
    assert _migration_writes(files) == set(MIGRATION_WRITERS)


def test_control_a_planted_migration_write_is_found() -> None:
    planted = {"kazma-ui/kazma_ui/planted.py": (
        "def save(store, key, value, how):\n    store.set(key, value, migration=how)\n"
        "def save_too(store, vault, name, value):\n    store._secret_to_vault(vault, name, value, None)\n"
        "def save_three(vault, name, value):\n    vault.migrate_plaintext(name, value)\n"
        "def save_four(store, key, value):\n    store.set(key, value, migration=None)\n")}
    assert _migration_writes({**_migration_files(), **planted}) - set(MIGRATION_WRITERS) == {
        ("kazma-ui/kazma_ui/planted.py", "save"), ("kazma-ui/kazma_ui/planted.py", "save_too"),
        ("kazma-ui/kazma_ui/planted.py", "save_three")}
