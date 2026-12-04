"""A plaintext secret meets the vault: one rule, tested by enumeration (Spaces S1-33).

A settings row (or ``kazma.yaml``) can still hold a secret as plaintext. The
move into the vault -- on read, and at boot -- is a migration, not a save,
and the review rounds of 2026-12-02 each found one more ordering it got
wrong. The rule is written once (``kazma_core.security.plaintext_meets_vault``,
applied by ``SecretVault.migrate_plaintext`` in one transaction; AGENTS.md
section 70 (4) has the table), and this file checks it three ways:

* **every combination** of one call's inputs -- the plaintext absent or
  dated oldest, tied, newest, unknown or in the future; each of the owner's
  two rows absent, not opening (random bytes, or sealed under another key),
  a save's at three dates or in the future, or migrated with a date or none;
  Spaces off (no one, the owner, another tenant) or enforced (the owner, a
  member, no one); an install name or the owner's; read or boot -- against
  four invariants: (1) the newest real value wins everywhere; (2) nothing
  moves into another space; (3) nothing readable is lost; (4) a copy that
  does not open never blocks a working value;
* **every sequence** of up to three events -- a save, a save with no one
  bound, a save while the vault is off, a boot, a boot with the wrong key, a
  read, a save landing under another process's cached read -- judged by the
  test's own clock: the value saved last must be what the owner reads,
  whatever dates the product wrote;
* **the cases the reviews proved**, by name, each failing on the code before.

Then the key check, the compare-and-set of the settings row, settling and
consolidation by the same rule, and the gate over every migration write.
"""

from __future__ import annotations

import ast
import contextlib
import itertools
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from kazma_core import config_store as config_store_mod
from kazma_core.config_store import ConfigStore, is_vault_ref
from kazma_core.security import plaintext_meets_vault as rule_mod
from kazma_core.security import vault as vault_mod
from kazma_core.security.vault import MIGRATED, SecretVault
from kazma_core.spaces import scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID, bind_scope
from kazma_core.tenant_context import tenant_scope

ROOT = Path(__file__).resolve().parents[1]

KEY = "c" * 64
WRONG_KEY = "d" * 64
T0, T1, T2, T3, T4 = (f"2026-0{m}-01T00:00:00+00:00" for m in range(1, 6))
FUTURE = (datetime.now(UTC) + timedelta(days=30)).isoformat()  # a clock that jumped

NAMES = {
    "owner": "connectors.github.oauth_token",  # the owner's two rows, a member's own copy beside them
    "install": "llm.api_key",                   # one value install-wide
}

PLAIN = "plain-value"
NONE_ROW = "none-row-value"
DEFAULT_ROW = "default-row-value"
MEMBER = "member-own-value"
PROOF = "cfg:proof.of.the.key"

#: What a wrong key raises (the class is new here: before, nothing did).
KEY_MISMATCH = getattr(vault_mod, "VaultKeyMismatch", ValueError)


@pytest.fixture
def vault(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_VAULT_KEY", KEY)
    v = SecretVault(db_path=str(tmp_path / "vault.db"))
    monkeypatch.setattr(vault_mod, "_vault", v)
    monkeypatch.setattr(vault_mod, "_vault_init_attempted", True)
    vault_mod.reset_posture_cache()
    yield v
    v.close()
    vault_mod.reset_posture_cache()


def _settings_at(path: Path, monkeypatch) -> ConfigStore:
    monkeypatch.setenv("KAZMA_DB_BACKEND", "sqlite")
    return ConfigStore(db_path=str(path), yaml_path=str(path.parent / "none.yaml"))


@pytest.fixture
def settings(tmp_path, monkeypatch):
    s = _settings_at(tmp_path / "settings.db", monkeypatch)
    yield s
    s.close()


@pytest.fixture
def other_process(tmp_path, monkeypatch, settings):
    """A second settings store on the same database: the CLI or the TUI
    beside the server, with a read cache of its own."""
    s = _settings_at(tmp_path / "settings.db", monkeypatch)
    yield s
    s.close()


def _open_with(vault: SecretVault, key: str, monkeypatch) -> SecretVault:
    """The same vault file opened by another process with *key*."""
    monkeypatch.setenv("KAZMA_VAULT_KEY", key)
    try:
        return SecretVault(db_path=vault._db_path)
    finally:
        monkeypatch.setenv("KAZMA_VAULT_KEY", KEY)


def _vname(key: str) -> str:
    return config_store_mod._secret_vault_name(key, "x") or config_store_mod._vault_secret_name(key)


# ── Planting ────────────────────────────────────────────────────────────

ABSENT = ("absent",)
UNREADABLE = ("unreadable",)
OTHER_KEY = ("other-key",)


def _plant_row(vault: SecretVault, name: str, scope_id: str | None, state: tuple, value: str) -> None:
    """One vault row in *state*: a save's copy ``("saved", date)``, a
    migrated one ``("migrated", date or None)``, random bytes, a value
    sealed under another key, or none."""
    if state == ABSENT:
        return
    with vault._lock:
        if state in (UNREADABLE, OTHER_KEY):
            nonce = os.urandom(12)
            ct = os.urandom(40) if state == UNREADABLE else AESGCM(os.urandom(32)).encrypt(
                nonce, value.encode("utf-8"), None)
            key_id, meta, date = None, "{}", T1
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


def _setting_row(settings: ConfigStore, key: str):
    with settings._lock:
        return settings._get_conn().execute(
            "SELECT value, updated_at FROM settings WHERE key = ?", (key,)).fetchone()


def _setting(settings: ConfigStore, key: str):
    row = _setting_row(settings, key)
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
    if row is None:
        return None
    try:
        return vault._open_row(row)
    except Exception:  # noqa: BLE001 -- "does not open" is the answer
        return None


def _values(vault: SecretVault, name: str) -> dict:
    return {t: _opens(vault, r) for t, r in _rows(vault, name).items()}


# ── The rule, as the test states it (independent of the code) ─────────

def _when(text: object) -> datetime | None:
    """A known date: one that parses and is not later than now (five
    minutes' grace for another process's clock)."""
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    moment = moment if moment.tzinfo else moment.replace(tzinfo=UTC)
    return None if moment > datetime.now(UTC) + timedelta(minutes=5) else moment


def _rank(date: object, kind: int) -> tuple:
    """Known dates over unknown, newer over older, then a save's copy (2)
    over a migrated one (1) over the plaintext (0)."""
    when = _when(date)
    return (when is not None, when.timestamp() if when else 0.0, kind)


def _rank_of_row(row) -> tuple:
    meta = json.loads(row["metadata"] or "{}")
    if MIGRATED in meta:
        return _rank(meta[MIGRATED], 1)
    return _rank(row["updated_at"], 2)


ROW_STATES = [ABSENT, UNREADABLE, OTHER_KEY, ("saved", T1), ("saved", T2), ("saved", T3),
              ("migrated", T2), ("migrated", None), ("saved", FUTURE)]
PLAINTEXTS = [None, T0, T2, T4, "unknown", FUTURE]  # None: absent (the row is already a pointer)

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


def _reset(vault: SecretVault, settings: ConfigStore, kind: str, mode: str) -> str:
    """Empty both stores (the vault keeps its key check) and plant what every
    case has: a row of another name, and a member's own copy of the owner's
    name. Returns the vault name."""
    name = _vname(NAMES[kind])
    with vault._lock:
        vault._conn.execute("DELETE FROM secrets")
    with settings._lock:
        settings._get_conn().execute("DELETE FROM settings")
        settings._get_conn().commit()
    settings._clear_cache()
    vault._scoped_miss_warned.clear()
    _plant_row(vault, PROOF, None, ("saved", T1), "proof")
    if kind == "owner":
        with bind_scope("space-b", "someone") if mode.startswith("on") else contextlib.nullcontext():
            vault.store(name, MEMBER, category="config",
                        **({} if mode.startswith("on") else {"tenant_id": "space-b"}))
    return name


def _one_case(vault, settings, kind: str, mode: str, path: str, plaintext, none_state, default_state) -> list[str]:
    """Plant one combination, run the path, and return every invariant it breaks."""
    key = NAMES[kind]
    name = _reset(vault, settings, kind, mode)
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
        moved, _left = settings.move_plaintext_secrets()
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
            if (mode != "on-member" or kind == "install") and answered != PLAIN:
                problem(f"the read answered {answered!r}, not the plaintext it left")
        return problems

    candidates = [(_rank(plaintext, 0), PLAIN)]
    for state, value in ((none_state, NONE_ROW), (default_state, DEFAULT_ROW)):
        if state[0] in ("saved", "migrated"):
            candidates.append((_rank(state[1], 1 if state[0] == "migrated" else 2), value))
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
    def migrate_before(self, name, value, *, saved_at=None, category="config"):
        held = [r for r in _rows(vault, name).values() if r["tenant_id"] in (None, OWNER_SPACE_ID)]
        if held:
            return rule_mod.Move("kept", OWNER_SPACE_ID, ())
        self.store(name, value, category=category)
        return rule_mod.Move("moved", OWNER_SPACE_ID, ())

    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setattr(SecretVault, "migrate_plaintext", migrate_before)
    problems = []
    for none_state in ROW_STATES:
        problems += _one_case(vault, settings, "owner", "off-owner", "read", T4, none_state, ABSENT)
    assert any("invariant 4" in p for p in problems) and any("invariant 1" in p for p in problems)


# ── Sequences, judged by the test's own clock ──────────────────────────

EVENTS = ("save", "bg", "off", "boot", "wrong", "read", "interleave")


@pytest.fixture
def clock(monkeypatch):
    """The test's own clock: every event happens an hour after the last,
    and every reading of it is a second after the one before -- a save's
    vault copy and its settings row never share a time, as they never do."""
    now = {"t": datetime(2026, 6, 1, tzinfo=UTC)}

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            now["t"] += timedelta(seconds=1)
            moment = now["t"]
            return moment if tz is None else moment.astimezone(tz)

    for module in (vault_mod, config_store_mod, rule_mod):
        monkeypatch.setattr(module, "datetime", _Clock)
    return now


def _run_sequence(vault, wrong, settings, other, kind: str, mode: str, events: tuple[str, ...],
                  now: dict) -> list[str]:
    """Run *events*, then a boot with the right key and the owner's read.
    The value saved last -- by the test's own order of events, never by the
    dates the product wrote -- is what the owner must read."""
    key = NAMES[kind]
    name = _reset(vault, settings, kind, mode)
    other._clear_cache()
    truth = None
    problems: list[str] = []

    def problem(text: str) -> None:
        problems.append(f"{kind}/{mode} {'+'.join(events)}: {text}")

    for i, event in enumerate(events):
        now["t"] += timedelta(hours=1)
        value = f"v{i}-{event}"
        if event == "save":
            with _as_owner(mode):
                settings.set(key, value)
            truth = value
        elif event == "bg":  # work with no one bound: a space's secret is refused once enforced
            try:
                settings.set(key, value)
                truth = value
            except (scope.NoSpaceBound, vault_mod.VaultScopeError):
                pass
        elif event == "off":  # saved while the vault was off: a plaintext row
            with mock.patch.object(config_store_mod, "_try_get_vault", lambda: None):
                settings.set(key, value)
            truth = value
        elif event == "boot":
            settings.move_plaintext_secrets()
        elif event == "wrong":  # a boot with the wrong KAZMA_VAULT_KEY
            with mock.patch.object(vault_mod, "_vault", wrong):
                settings._clear_cache()
                settings.move_plaintext_secrets()
        elif event == "read":
            with _as_owner(mode):
                got = settings.get(key)
            if truth is not None and got != truth:
                problem(f"after {event} #{i} the owner read {got!r}, not {truth!r}")
        elif event == "interleave":  # another process caches, then a save lands, then it reads again
            with _as_owner(mode):
                with mock.patch.object(config_store_mod, "_try_get_vault", lambda: None):
                    other.get(key)  # cached as it is: a plaintext stays a plaintext in its cache
                settings.set(key, value)
                truth = value
                got = other.get(key)
            if got not in (truth, None):
                problem(f"another process's read answered {got!r} after the save of {truth!r}")
        settings._clear_cache()
    now["t"] += timedelta(hours=1)
    settings.move_plaintext_secrets()
    settings._clear_cache()
    with _as_owner(mode):
        got = settings.get(key)
    if truth is not None and got != truth:
        problem(f"the owner reads {got!r}, the value saved last was {truth!r} (invariants 1 and 3)")
    rows = _rows(vault, name)
    if any(_opens(vault, r) is None for r in rows.values()):
        problem("a copy does not open (invariant 4)")
    owners = {_opens(vault, r) for t, r in rows.items() if t in (None, OWNER_SPACE_ID)}
    if truth is not None and owners - {truth}:
        problem(f"the owner's copies hold {_values(vault, name)}, not only {truth!r}")
    if kind == "owner" and _opens(vault, rows.get("space-b")) != MEMBER:
        problem("the member's own copy changed (invariant 2)")
    return problems


@pytest.mark.real_preconditions
@pytest.mark.parametrize("kind", sorted(NAMES))
@pytest.mark.parametrize("mode", ["off", "on"])
def test_every_sequence_ends_on_the_value_saved_last(vault, settings, other_process, clock, monkeypatch,
                                                     kind, mode) -> None:
    _plant_row(vault, PROOF, None, ("saved", T1), "proof")  # the vault's key check is sealed
    wrong = _open_with(vault, WRONG_KEY, monkeypatch)
    monkeypatch.setattr(scope, "_enforced", mode == "on")
    problems: list[str] = []
    runs = 0
    try:
        for length in (1, 2, 3):
            for events in itertools.product(EVENTS, repeat=length):
                problems += _run_sequence(vault, wrong, settings, other_process, kind, mode, events, clock)
                runs += 1
    finally:
        wrong.close()
    assert runs == sum(len(EVENTS) ** n for n in (1, 2, 3))
    assert problems == [], f"{len(problems)} broken of {runs}:\n" + "\n".join(problems[:25])


# ── The key check (the xhigh review's first finding) ───────────────────

@pytest.mark.real_preconditions
def test_a_wrong_key_then_the_right_one_loses_nothing(vault, settings, monkeypatch) -> None:
    """A boot with the wrong key: the first plaintext with no copies was
    sealed with it, that row "proved" the key, and every copy that did not
    open with it was deleted for the older plaintext -- the newer saved
    GitHub token gone for good."""
    github = _vname(NAMES["owner"])
    _plant_row(vault, github, OWNER_SPACE_ID, ("saved", T3), "the-newer-saved-token")
    _plant_setting(settings, "connectors.discord.bot_token", "a-discord-token", T1)
    _plant_setting(settings, NAMES["owner"], "an-older-plaintext-token", T1)
    _plant_setting(settings, "connectors.x.credentials", {"username": "me", "password": "an-old-pass"}, T1)
    before = _snapshot(vault, github)
    wrong = _open_with(vault, WRONG_KEY, monkeypatch)
    try:
        with mock.patch.object(vault_mod, "_vault", wrong):
            settings.move_plaintext_secrets()
    finally:
        wrong.close()
    assert _snapshot(vault, github) == before
    assert _rows(vault, _vname("connectors.discord.bot_token")) == {}
    assert _setting(settings, NAMES["owner"]) == "an-older-plaintext-token"
    assert _setting_row(settings, "connectors.x.credentials")["updated_at"] == T1  # left as it was
    settings._clear_cache()
    settings.move_plaintext_secrets()  # the right key
    assert _values(vault, github) == {OWNER_SPACE_ID: "the-newer-saved-token"}
    assert set(_values(vault, _vname("connectors.discord.bot_token")).values()) == {"a-discord-token"}
    assert set(_values(vault, _vname("connectors.x.credentials.password")).values()) == {"an-old-pass"}


@pytest.mark.real_preconditions
def test_a_fresh_vault_seals_its_key_check_with_its_first_write(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("KAZMA_VAULT_KEY", KEY)
    fresh = SecretVault(db_path=str(tmp_path / "fresh.db"))
    try:
        check = "SELECT value FROM vault_meta WHERE key = 'key_check'"
        assert fresh._conn.execute(check).fetchone() is None and fresh.key_proven()
        fresh.store("a-name", "a-value")
        assert fresh._conn.execute(check).fetchone() is not None
        wrong = _open_with(fresh, WRONG_KEY, monkeypatch)
        try:
            assert not wrong.key_proven()
            with pytest.raises(KEY_MISMATCH):
                wrong.store("a-name", "overwritten-by-the-wrong-key")
            assert wrong.migrate_plaintext("cfg:connectors.discord.bot_token", "x").outcome == "skipped"
        finally:
            wrong.close()
        assert fresh.retrieve("a-name") == "a-value"
    finally:
        fresh.close()


@pytest.mark.real_preconditions
def test_a_key_check_that_does_not_open_refuses_every_write(vault, monkeypatch) -> None:
    name = _vname(NAMES["owner"])
    _plant_row(vault, name, None, ("saved", T1), "older")
    _plant_row(vault, name, OWNER_SPACE_ID, ("saved", T3), "newer")
    _plant_row(vault, "cfg:llm.api_key", OWNER_SPACE_ID, ("saved", T2), "a-key")
    with vault._lock:
        vault._conn.execute("UPDATE vault_meta SET value = ? WHERE key = 'key_check'",
                            (json.dumps({"nonce": "00" * 12, "ct": "00" * 40}),))
    before = {n: _snapshot(vault, n) for n in (name, "cfg:llm.api_key")}
    said = []
    with mock.patch("kazma_core.observability.ops_alerts.alert", lambda key, *a, **k: said.append(key)):
        reopened = _open_with(vault, KEY, monkeypatch)
        assert said == []  # never from inside the build: get_vault() raises it once the vault is out
        reopened.raise_key_alert()
        reopened.raise_key_alert()
    try:
        assert not reopened.key_proven() and said == ["security.vault_key_wrong"]
        with pytest.raises(KEY_MISMATCH):
            reopened.store(name, "x")
        with pytest.raises(KEY_MISMATCH):
            reopened.settle_copies()
        with pytest.raises(KEY_MISMATCH):
            reopened.consolidate_install_scoped()
        assert reopened.migrate_plaintext(name, "x", saved_at=T4).outcome == "skipped"
    finally:
        reopened.close()
    assert {n: _snapshot(vault, n) for n in (name, "cfg:llm.api_key")} == before


def _row_sealed_with(vault: SecretVault, name: str, key: bytes) -> None:
    """A row sealed with *key* (the install key of another time, say)."""
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, b"a-value-of-another-key", None)
    with vault._lock:
        vault._conn.execute(
            "INSERT INTO secrets (id, name, encrypted_value, nonce, category, metadata, tenant_id, "
            "created_at, updated_at, key_id) VALUES (?, ?, ?, ?, 'config', '{}', NULL, ?, ?, NULL)",
            (os.urandom(8).hex(), name, ct, nonce, T1, T1))


@pytest.mark.real_preconditions
def test_a_key_that_opens_some_rows_but_not_most_is_undecided(vault, monkeypatch) -> None:
    """The earlier review's probe -- 15 rows left under a past key, 10 the
    current key re-saved (re-saved rows take the newest rowids) -- re-pointed
    (2026-12-04): any one row that opens no longer proves a key, since one
    row a wrong key wrote under older code proved that key and let it
    overwrite newer copies. 10 of 25 is no clear majority: undecided, no
    check sealed, every write refused, until the operator forces it."""
    _plant_row(vault, PROOF, None, ("saved", T1), "proof")  # this process's key is proven
    past = os.urandom(32)
    for i in range(15):
        _row_sealed_with(vault, f"stale-{i}", past)
    for i in range(10):
        _plant_row(vault, f"current-{i}", None, ("saved", T2), f"value-{i}")
    with vault._lock:  # a vault from before the check
        vault._conn.execute("DELETE FROM secrets WHERE name = ?", (PROOF,))
        vault._conn.execute("DELETE FROM vault_meta WHERE key = 'key_check'")
    check = "SELECT 1 FROM vault_meta WHERE key = 'key_check'"
    right = _open_with(vault, KEY, monkeypatch)
    try:
        judged = right.key_judgement()
        assert judged.state == "undecided" and (judged.opened, judged.total) == (10, 25)
        assert not right.key_proven() and right._conn.execute(check).fetchone() is None
        with pytest.raises(KEY_MISMATCH):
            right.store("after-the-judgement", "refused")
        with pytest.raises(KEY_MISMATCH):
            right.reseal_key_check()  # no clear majority: not without the operator's force
        right.reseal_key_check(force=True)
        assert right.key_proven() and right._conn.execute(check).fetchone() is not None
        right.store("after-the-reseal", "kept")
    finally:
        right.close()
    with vault._lock:
        vault._conn.execute("DELETE FROM vault_meta WHERE key = 'key_check'")
    wrong = _open_with(vault, WRONG_KEY, monkeypatch)
    try:
        assert wrong.key_judgement().state == "wrong" and wrong.key_judgement().opened == 0
        assert wrong._conn.execute(check).fetchone() is None
        with pytest.raises(KEY_MISMATCH):
            wrong.reseal_key_check(force=True)  # never for a key that opens nothing
    finally:
        wrong.close()


NOVEMBER = "2026-11-20T09:00:00+00:00"
JULY = "2026-07-28T09:00:00+00:00"
TELEGRAM = "cfg:connectors.telegram.bot_token"


def _vault_with_one_stray_row(vault: SecretVault, monkeypatch) -> None:
    """The review's case: a vault from before the check, 11 rows sealed with
    the right key -- the November Telegram token among them, global -- and
    one sealed with a wrong key by an earlier boot under older code: the July
    copy of that token, under ``default``."""
    for i in range(10):
        _plant_row(vault, f"cfg:other.{i}.api_key", None, ("saved", T2), f"value-{i}")
    _plant_row(vault, TELEGRAM, None, ("saved", NOVEMBER), "the-november-token")
    wrong = _open_with(vault, WRONG_KEY, monkeypatch)
    try:
        nonce = os.urandom(12)
        ct = AESGCM(wrong._key).encrypt(nonce, b"the-july-token", None)
    finally:
        wrong.close()
    with vault._lock:
        vault._conn.execute(
            "INSERT INTO secrets (id, name, encrypted_value, nonce, category, metadata, tenant_id, created_at, "
            "updated_at, key_id) VALUES ('stray', ?, ?, ?, 'config', '{}', ?, ?, ?, NULL)",
            (TELEGRAM, ct, nonce, OWNER_SPACE_ID, JULY, JULY))
        vault._conn.execute("DELETE FROM vault_meta WHERE key = 'key_check'")


@pytest.mark.real_preconditions
def test_one_stray_row_proves_no_key(vault, monkeypatch) -> None:
    """Booting with the wrong key on that vault judged it proven (1 of 12
    opened), sealed the check with it for good, and consolidation let the
    older July copy it could open overwrite the newer November token it
    could not -- gone, with secure_delete on; the right key was then refused.
    Now 1 of 12 is undecided: no check sealed, nothing written."""
    _vault_with_one_stray_row(vault, monkeypatch)
    before = _snapshot(vault, TELEGRAM)
    check = "SELECT 1 FROM vault_meta WHERE key = 'key_check'"
    wrong = _open_with(vault, WRONG_KEY, monkeypatch)
    try:
        assert wrong.key_judgement().state == "undecided" and not wrong.key_proven()
        with pytest.raises(KEY_MISMATCH):
            wrong.consolidate_install_scoped()
        with pytest.raises(KEY_MISMATCH):
            wrong.settle_copies()
        assert wrong.migrate_plaintext(TELEGRAM, "a-plaintext", saved_at=T4).outcome == "skipped"
    finally:
        wrong.close()
    assert _snapshot(vault, TELEGRAM) == before
    assert vault._conn.execute(check).fetchone() is None
    right = _open_with(vault, KEY, monkeypatch)  # 11 of 12: a clear majority
    try:
        assert right.key_judgement().state == "proven" and right._conn.execute(check).fetchone() is not None
        assert right.consolidate_install_scoped() == [TELEGRAM]  # the July copy it cannot open is older
    finally:
        right.close()
    assert set(_values(vault, TELEGRAM).values()) == {"the-november-token"}


@pytest.mark.real_preconditions
def test_a_key_proven_by_rows_never_lets_an_older_copy_overwrite_a_newer_one_it_cannot_open(
        vault, monkeypatch) -> None:
    """A clear majority proves the key, but a copy that does not open may
    still be a real one: while the proof is the vault's rows and not a check
    that was there, the readable copy does not overwrite a newer one it
    cannot open -- not in consolidation, not in settling, not in the
    plaintext move. Once the check proves the key, a copy that does not open
    holds nothing."""
    for i in range(10):
        _plant_row(vault, f"cfg:other.{i}.api_key", None, ("saved", T2), f"value-{i}")
    _plant_row(vault, TELEGRAM, None, ("saved", JULY), "the-july-token")
    _row_sealed_with(vault, "placeholder", os.urandom(32))
    with vault._lock:  # the newer copy, sealed under a key this process does not hold
        vault._conn.execute("UPDATE secrets SET name = ?, tenant_id = ?, updated_at = ? WHERE name = 'placeholder'",
                            (TELEGRAM, OWNER_SPACE_ID, NOVEMBER))
        vault._conn.execute("DELETE FROM vault_meta WHERE key = 'key_check'")
    github = _vname(NAMES["owner"])
    _plant_row(vault, github, None, ("saved", T1), "an-older-github-token")
    _row_sealed_with(vault, "placeholder", os.urandom(32))
    with vault._lock:
        vault._conn.execute("UPDATE secrets SET name = ?, tenant_id = ?, updated_at = ? WHERE name = 'placeholder'",
                            (github, OWNER_SPACE_ID, NOVEMBER))
        vault._conn.execute("DELETE FROM vault_meta WHERE key = 'key_check'")
    before = {n: _snapshot(vault, n) for n in (TELEGRAM, github)}
    right = _open_with(vault, KEY, monkeypatch)
    try:
        assert right.key_judgement().state == "proven" and right._proven_by_rows()
        assert right.consolidate_install_scoped() == []
        assert right.settle_copies() == []
        assert right.migrate_plaintext(github, "a-plaintext", saved_at=T0).outcome == "skipped"
    finally:
        right.close()
    assert {n: _snapshot(vault, n) for n in (TELEGRAM, github)} == before
    again = _open_with(vault, KEY, monkeypatch)  # the check sealed above proves it now
    try:
        assert not again._proven_by_rows()
        assert again.consolidate_install_scoped() == [TELEGRAM]
    finally:
        again.close()


@pytest.mark.real_preconditions
def test_a_vault_like_live_still_proves_and_seals(vault, monkeypatch) -> None:
    """Live: every one of its 105 install-key rows opens with its key."""
    for i in range(105):
        _plant_row(vault, f"cfg:live.{i}.api_key", None, ("saved", T2), f"value-{i}")
    with vault._lock:
        vault._conn.execute("DELETE FROM vault_meta WHERE key = 'key_check'")
    live = _open_with(vault, KEY, monkeypatch)
    try:
        judged = live.key_judgement()
        assert (judged.state, judged.opened, judged.total) == ("proven", 105, 105)
        assert live._conn.execute("SELECT 1 FROM vault_meta WHERE key = 'key_check'").fetchone() is not None
        live.store("after-the-deploy", "kept")
    finally:
        live.close()


@pytest.mark.real_preconditions
def test_the_operator_reseals_an_undecided_key_only_with_force(vault, monkeypatch, capsys) -> None:
    from kazma_cli import vault_key

    _vault_with_one_stray_row(vault, monkeypatch)
    monkeypatch.setattr("kazma_core.paths.vault_db_path", lambda: vault._db_path)
    monkeypatch.setenv("KAZMA_VAULT_KEY", WRONG_KEY)
    assert vault_key.run(["check-key"]) == 1
    said = capsys.readouterr().out
    assert "opens 1 of 12 secrets" in said and "--force" in said and "يفتح المفتاح بعض" in said
    assert vault_key.run(["check-key", "--reseal", "--yes"]) == 1
    said = capsys.readouterr().out
    assert "not most" in said and "لا أكثرها" in said
    assert vault._conn.execute("SELECT 1 FROM vault_meta WHERE key = 'key_check'").fetchone() is None
    assert vault_key.run(["check-key", "--reseal", "--yes", "--force"]) == 0
    said = capsys.readouterr().out
    assert "sealed again" in said and "reloaded" in said and "يُعاد تحميله" in said


# ── A save with a key that is not the vault's ──────────────────────────

@pytest.mark.real_preconditions
@pytest.mark.parametrize("key,value", [
    ("slack.bot_token", "a-slack-token"),
    ("connectors.x.credentials", {"username": "me", "password": "an-x-password"}),
])
def test_a_save_with_the_wrong_key_is_refused_and_no_plaintext_lands(vault, settings, monkeypatch, key, value) -> None:
    """The save fell into the plaintext fallback: the token landed in the
    settings row -- and so in its dumps, WAL and offsite copy -- while the
    alert said nothing had changed."""
    _plant_row(vault, PROOF, None, ("saved", T1), "proof")
    wrong = _open_with(vault, WRONG_KEY, monkeypatch)
    try:
        monkeypatch.setattr(vault_mod, "_vault", wrong)
        with pytest.raises(KEY_MISMATCH), tenant_scope(OWNER_SPACE_ID):
            settings.set(key, value, category="connectors")
    finally:
        wrong.close()
    row = _setting_row(settings, key)
    assert row is None or "a-slack-token" not in row["value"] and "an-x-password" not in row["value"]


@pytest.mark.real_preconditions
def test_settings_says_why_a_wrong_key_save_was_refused(vault, settings, monkeypatch, tmp_path) -> None:
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates
    from fastapi.testclient import TestClient
    from kazma_ui import config_errors
    from kazma_ui.config_errors import install_config_error_handler
    from kazma_ui.settings import create_settings_router

    _plant_row(vault, PROOF, None, ("saved", T1), "proof")
    wrong = _open_with(vault, WRONG_KEY, monkeypatch)
    monkeypatch.setattr(vault_mod, "_vault", wrong)
    app = FastAPI()
    install_config_error_handler(app)
    app.include_router(create_settings_router(SimpleNamespace(), settings, Jinja2Templates(directory=str(tmp_path))))
    setting = {"key": "slack.bot_token", "value": "a-slack-token", "category": "connectors"}
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            said = client.put("/api/settings/single", json=setting)
            monkeypatch.setattr(config_errors, "current_language", lambda: "ar")
            said_ar = client.put("/api/settings/single", json=setting)
    finally:
        wrong.close()
    assert said.status_code == 503 and said.json()["code"] == "vault_key_wrong"
    assert "Not saved" in said.json()["detail"] and "لم يُحفظ" in said_ar.json()["detail"]
    row = _setting_row(settings, "slack.bot_token")
    assert row is None or "a-slack-token" not in row["value"]


def test_control_judging_the_oldest_rows_refused_the_right_key(vault) -> None:
    """The judge of e470aaef5 -- more than half of the oldest 25 -- on the
    probe's vault: the current key, which opens every row it wrote, wrong."""
    _plant_row(vault, PROOF, None, ("saved", T1), "proof")
    with vault._lock:
        vault._conn.execute("DELETE FROM secrets")
    past = os.urandom(32)
    for i in range(15):
        _row_sealed_with(vault, f"stale-{i}", past)
    for i in range(10):
        _plant_row(vault, f"current-{i}", None, ("saved", T2), f"value-{i}")
    oldest = vault._conn.execute("SELECT name, tenant_id, key_id, encrypted_value, nonce FROM secrets "
                                 "WHERE key_id IS NULL ORDER BY rowid LIMIT 25").fetchall()
    opened = [_opens(vault, r) is not None for r in oldest]
    assert not (2 * sum(opened) > len(opened) or (2 * sum(opened) == len(opened) and opened[0]))


@pytest.mark.real_preconditions
def test_a_vault_with_only_space_keys_is_judged_by_unwrapping_them(vault, monkeypatch) -> None:
    """No row sealed with the install's key: a wrong key could otherwise seal
    the check with the first write. The space keys it unwraps decide."""
    monkeypatch.setattr(scope, "_enforced", True)
    with bind_scope("space-b", "someone"):
        vault.store("a-space-secret", "theirs")
    with vault._lock:
        vault._conn.execute("DELETE FROM secrets WHERE key_id IS NULL")
        vault._conn.execute("DELETE FROM vault_meta WHERE key = 'key_check'")
    wrong = _open_with(vault, WRONG_KEY, monkeypatch)
    try:
        assert not wrong.key_proven() and wrong.key_judgement().space_total >= 1
        with pytest.raises(KEY_MISMATCH):
            wrong.store_install_scoped("cfg:llm.api_key", "x")
    finally:
        wrong.close()
    right = _open_with(vault, KEY, monkeypatch)
    try:
        assert right.key_proven() and right.key_judgement().space_opened >= 1
    finally:
        right.close()


@pytest.mark.real_preconditions
def test_a_check_another_process_sealed_first_decides(vault) -> None:
    """Two processes seal the check at once: the one whose row lost must
    read the winner's back, not take its own key as proven."""
    with vault._lock:
        vault._conn.execute("DELETE FROM vault_meta WHERE key = 'key_check'")
        other = os.urandom(32)
        nonce = os.urandom(12)
        ct = AESGCM(other).encrypt(nonce, vault_mod._KEY_CHECK_TEXT.encode(), None)
        vault._conn.execute("INSERT INTO vault_meta (key, value) VALUES ('key_check', ?)",
                            (json.dumps({"nonce": nonce.hex(), "ct": ct.hex()}),))
        assert vault._seal_key_check() is False


@pytest.mark.real_preconditions
def test_a_stale_check_is_sealed_again_by_the_operator_and_never_for_a_key_that_opens_nothing(
        vault, monkeypatch) -> None:
    _plant_row(vault, "a-name", None, ("saved", T1), "a-value")
    stale = os.urandom(32)
    nonce = os.urandom(12)
    ct = AESGCM(stale).encrypt(nonce, vault_mod._KEY_CHECK_TEXT.encode(), None)
    with vault._lock:
        vault._conn.execute("UPDATE vault_meta SET value = ? WHERE key = 'key_check'",
                            (json.dumps({"nonce": nonce.hex(), "ct": ct.hex()}),))
    wrong = _open_with(vault, WRONG_KEY, monkeypatch)
    try:
        with pytest.raises(KEY_MISMATCH):
            wrong.reseal_key_check()
    finally:
        wrong.close()
    right = _open_with(vault, KEY, monkeypatch)
    try:
        assert not right.key_proven()  # the check is stale
        assert right.reseal_key_check().opened == 1
        assert right.key_proven()
        right.store("after-the-reseal", "kept")
    finally:
        right.close()


@pytest.mark.real_preconditions
def test_a_wrong_key_never_hangs_the_process(vault, settings, monkeypatch) -> None:
    """The alert used to be raised inside the vault's build, under
    get_vault()'s lock; it reads the Telegram token, a vault pointer, through
    get_vault() -- the same lock, the same thread: blocked for good, and every
    later get_vault() with it. Driven as the product drives it, alerts on;
    the settings it reads are this test's own, so a hang fails the test
    instead of its teardown."""
    import threading

    _plant_row(vault, PROOF, None, ("saved", T1), "proof")
    _plant_setting(settings, "connectors.telegram.token", "vault://cfg:connectors.telegram.token", T1)
    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: settings)
    monkeypatch.setenv("KAZMA_OPS_ALERTS", "1")
    monkeypatch.setenv("KAZMA_VAULT_KEY", WRONG_KEY)
    monkeypatch.setattr("kazma_core.paths.vault_db_path", lambda: vault._db_path)
    monkeypatch.setattr(vault_mod, "_vault", None)
    monkeypatch.setattr(vault_mod, "_vault_init_attempted", False)
    monkeypatch.setattr(vault_mod, "_vault_retry_at", 0.0)
    built: dict = {}
    worker = threading.Thread(target=lambda: built.setdefault("vault", vault_mod.get_vault()), daemon=True)
    try:
        worker.start()
        worker.join(30)
        assert not worker.is_alive(), "get_vault() is waiting on itself"
        assert built["vault"] is not None and not built["vault"].key_proven()
        assert vault_mod.get_vault() is built["vault"]
    finally:
        if built.get("vault") is not None:
            built["vault"].close()


@pytest.mark.real_preconditions
def test_the_operators_command_says_what_the_key_opens(vault, monkeypatch, capsys) -> None:
    from kazma_cli import vault_key

    _plant_row(vault, "a-name", None, ("saved", T1), "a-value")
    monkeypatch.setattr("kazma_core.paths.vault_db_path", lambda: vault._db_path)
    monkeypatch.setenv("KAZMA_VAULT_KEY", KEY)
    assert vault_key.run(["check-key"]) == 0
    said = capsys.readouterr().out
    assert "opens 1 of 1 secrets" in said and "يفتح" in said and "a-value" not in said
    monkeypatch.setenv("KAZMA_VAULT_KEY", WRONG_KEY)
    assert vault_key.run(["check-key"]) == 1
    assert "opens 0 of 1 secrets" in capsys.readouterr().out
    assert vault_key.run(["check-key", "--reseal", "--yes"]) == 1  # refused: it opens nothing


@pytest.mark.real_preconditions
def test_the_judge_script_reads_a_vault_file_and_never_writes_it(vault, monkeypatch, capsys) -> None:
    import importlib.util
    import shutil

    _plant_row(vault, "a-name", None, ("saved", T1), "a-value")
    copy = Path(vault._db_path).with_name("scratch-copy.db")
    with vault._lock:
        vault._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    shutil.copyfile(vault._db_path, copy)
    before = copy.read_bytes()
    spec = importlib.util.spec_from_file_location("vault_key_judge", ROOT / "scripts" / "vault_key_judge.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setenv("KAZMA_VAULT_KEY", KEY)
    assert script.main([str(copy)]) == 0
    said = capsys.readouterr().out
    assert "1 of 1 open" in said and "verdict:          proven" in said and "a-value" not in said
    monkeypatch.setenv("KAZMA_VAULT_KEY", WRONG_KEY)
    assert script.main([str(copy)]) == 1
    assert copy.read_bytes() == before


@pytest.mark.real_preconditions
def test_a_deleted_plaintext_held_in_another_processes_cache_does_not_come_back(
        vault, settings, other_process) -> None:
    """The owner deletes a plaintext secret; another process still holds it
    in its cache and reads it: with no row, it was taken for a kazma.yaml
    value and moved -- the deleted token came back."""
    key = NAMES["owner"]
    _plant_setting(settings, key, "a-token-to-delete", T1)
    with mock.patch.object(config_store_mod, "_try_get_vault", lambda: None):
        assert other_process.get(key) == "a-token-to-delete"  # cached there
    settings.delete(key)
    with tenant_scope(OWNER_SPACE_ID):
        assert other_process.get(key) is None
    assert _rows(vault, _vname(key)) == {} and _setting(settings, key) is None


@pytest.mark.real_preconditions
def test_a_saves_copy_with_an_unknown_date_keeps_it_unknown(vault, settings) -> None:
    """A save's copy whose date does not parse won, and was written into the
    other copy dated now: an unknown date became the newest known one."""
    name = _vname(NAMES["owner"])
    _plant_row(vault, name, OWNER_SPACE_ID, ("saved", T1), "the-winner")
    with vault._lock:
        vault._conn.execute("UPDATE secrets SET updated_at = 'not a date' WHERE name = ?", (name,))
    _plant_row(vault, name, None, UNREADABLE, "")
    _plant_setting(settings, NAMES["owner"], "unknown-plaintext", "unknown")
    with tenant_scope(OWNER_SPACE_ID):
        assert settings.get(NAMES["owner"]) == "the-winner"
    assert _rank_of_row(_rows(vault, name)[None]) == _rank(None, 2)


@pytest.mark.real_preconditions
def test_a_key_that_now_reads_the_vaults_newer_copy_is_announced(vault, settings) -> None:
    """A chat app's token read from a plaintext row: when the vault's newer
    copy wins, the key reads another value from then on, and what applies a
    setting at run time must hear it (§48). A plaintext that simply moves
    reads the same value: nothing to announce."""
    heard: list = []
    settings.add_change_listener(heard.append)
    key = NAMES["owner"]
    _plant_row(vault, _vname(key), OWNER_SPACE_ID, ("saved", T3), "the-newer-token")
    _plant_setting(settings, key, "an-older-token", T1)
    with tenant_scope(OWNER_SPACE_ID):
        assert settings.get(key) == "the-newer-token"
    assert heard == [frozenset({key})]
    heard.clear()
    _plant_setting(settings, NAMES["install"], "a-key-that-only-moves", T1)
    assert settings.get(NAMES["install"]) == "a-key-that-only-moves"
    assert heard == []


# ── The settings row: read with its date, written by compare-and-set ───

@pytest.mark.real_preconditions
def test_an_old_plaintext_read_before_a_save_never_beats_it(vault, settings) -> None:
    """The review's repro: plaintext old at T1, the owner's set(new), then a
    read still holding old. It was dated by the row the save wrote, beat the
    save, and the owner read old from then on."""
    key = NAMES["owner"]
    _plant_setting(settings, key, "old", T1)
    with tenant_scope(OWNER_SPACE_ID):
        settings.set(key, "new")
        with settings._lock:  # the row is written after the vault's copy, always
            settings._get_conn().execute("UPDATE settings SET updated_at = ? WHERE key = ?",
                                         ((datetime.now(UTC) + timedelta(seconds=1)).isoformat(), key))
            settings._get_conn().commit()
        assert settings._resolve_vault_value(key, "old") == "new"  # the read in flight
        settings._clear_cache()
        assert settings.get(key) == "new"
    assert set(_values(vault, _vname(key)).values()) == {"new"}


@pytest.mark.real_preconditions
def test_another_processes_cached_plaintext_never_rolls_back_a_save(vault, settings, other_process) -> None:
    key = NAMES["owner"]
    _plant_setting(settings, key, "old", T1)
    with tenant_scope(OWNER_SPACE_ID):
        with mock.patch.object(config_store_mod, "_try_get_vault", lambda: None):
            assert other_process.get(key) == "old"  # cached there, with the vault off for it
        settings.set(key, "new")
        with settings._lock:  # the row is written after the vault's copy, always
            settings._get_conn().execute("UPDATE settings SET updated_at = ? WHERE key = ?",
                                         ((datetime.now(UTC) + timedelta(seconds=1)).isoformat(), key))
            settings._get_conn().commit()
        assert other_process.get(key) == "new"  # its cache still says old
        settings._clear_cache()
        assert settings.get(key) == "new"
    assert set(_values(vault, _vname(key)).values()) == {"new"}


@pytest.mark.real_preconditions
def test_the_pointer_is_written_only_over_the_plaintext_in_hand(vault, settings, monkeypatch) -> None:
    """A save landing between the vault's move and the pointer's write
    stands: the pointer goes in only over the very text that was moved."""
    key = NAMES["owner"]
    _plant_setting(settings, key, "old", T1)
    real = config_store_mod._migrate_config_secret

    def a_save_lands(*args, **kwargs):
        move = real(*args, **kwargs)
        settings._write_db_value(key, "saved-meanwhile", category="connectors")
        return move

    monkeypatch.setattr(config_store_mod, "_migrate_config_secret", a_save_lands)
    with tenant_scope(OWNER_SPACE_ID):
        assert settings.get(key) == "saved-meanwhile"
    assert _setting(settings, key) == "saved-meanwhile"


@pytest.mark.real_preconditions
def test_a_structure_left_in_place_keeps_its_date(vault, settings, monkeypatch) -> None:
    """The boot re-wrote a structure whose leaf could not move with today's
    date; at the next boot the older leaf outranked a newer save."""
    _plant_row(vault, PROOF, None, ("saved", T1), "proof")  # the vault has sealed with its own key
    _plant_setting(settings, "connectors.x.credentials", {"username": "me", "password": "an-old-pass"}, T1)
    wrong = _open_with(vault, WRONG_KEY, monkeypatch)
    try:
        with mock.patch.object(vault_mod, "_vault", wrong):
            assert settings.move_plaintext_secrets()[1] == ["connectors.x.credentials"]
    finally:
        wrong.close()
    assert _setting_row(settings, "connectors.x.credentials")["updated_at"] == T1


@pytest.mark.real_preconditions
def test_a_structures_leaves_each_meet_their_own_copies(vault, settings) -> None:
    """Three credential leaves: one with a newer saved copy (kept), two with
    none (moved). The row keeps its own date; no plaintext is left."""
    password = _vname("connectors.x.credentials.password")
    _plant_row(vault, password, OWNER_SPACE_ID, ("saved", T3), "the-newer-password")
    _plant_setting(settings, "connectors.x.credentials",
                   {"username": "me", "password": "an-older-one", "api_secret": "a-secret"}, T1)
    moved, left = settings.move_plaintext_secrets()
    assert moved == ["connectors.x.credentials"] and left == []
    assert _values(vault, password) == {OWNER_SPACE_ID: "the-newer-password"}
    assert set(_values(vault, _vname("connectors.x.credentials.api_secret")).values()) == {"a-secret"}
    row = _setting_row(settings, "connectors.x.credentials")
    assert row["updated_at"] == T1
    assert not config_store_mod.vaulted_paths("connectors.x.credentials", json.loads(row["value"]))


@pytest.mark.real_preconditions
def test_a_structure_that_changes_while_it_moves_is_left_to_the_save(vault, settings, monkeypatch) -> None:
    _plant_setting(settings, "connectors.x.credentials", {"username": "me", "password": "an-old-pass"}, T1)
    real = ConfigStore._encrypt_nested_sensitive

    def a_save_lands(self, value, path, existing=None, **kwargs):
        out = real(self, value, path, existing, **kwargs)
        if path == "connectors.x.credentials":
            self._write_db_value(path, {"username": "me", "password": "saved-meanwhile"}, category="connectors")
        return out

    monkeypatch.setattr(ConfigStore, "_encrypt_nested_sensitive", a_save_lands)
    settings.move_plaintext_secrets()
    assert _setting(settings, "connectors.x.credentials")["password"] == "saved-meanwhile"


@pytest.mark.real_preconditions
def test_a_structure_with_nothing_to_move_is_not_written(vault, settings) -> None:
    _plant_setting(settings, "connectors.x.credentials", {"username": "me", "password": "vault://cfg:x"}, T1)
    settings.move_plaintext_secrets()
    assert _setting_row(settings, "connectors.x.credentials")["updated_at"] == T1


# ── The six cases the first review proved, by name ─────────────────────

@pytest.mark.real_preconditions
def test_probe_1_a_copy_that_does_not_open_does_not_hold_the_secret(vault, settings) -> None:
    name = _vname(NAMES["owner"])
    _plant_row(vault, PROOF, None, ("saved", T1), "proof")
    _plant_row(vault, name, None, OTHER_KEY, "sealed-under-another-key")
    _plant_setting(settings, NAMES["owner"], PLAIN, T1)
    with tenant_scope(OWNER_SPACE_ID):
        assert settings.get(NAMES["owner"]) == PLAIN
        settings._clear_cache()
        assert settings.get(NAMES["owner"]) == PLAIN  # every later read too
    assert _values(vault, name) == {None: PLAIN}


@pytest.mark.real_preconditions
def test_probe_2_a_value_saved_while_the_vault_was_off_is_the_newer_one(vault, settings) -> None:
    name = _vname(NAMES["owner"])
    _plant_row(vault, name, OWNER_SPACE_ID, ("saved", T1), "saved-before-the-vault-went-off")
    _plant_setting(settings, NAMES["owner"], "saved-while-it-was-off", T3)
    with tenant_scope(OWNER_SPACE_ID):
        assert settings.get(NAMES["owner"]) == "saved-while-it-was-off"
    assert _values(vault, name) == {OWNER_SPACE_ID: "saved-while-it-was-off"}


@pytest.mark.real_preconditions
@pytest.mark.parametrize("key,enforced", [("voice.tts.api_key", True), ("llm.api_key", False)])
def test_probe_3_an_older_plaintext_never_overwrites_a_newer_install_copy(vault, settings, monkeypatch,
                                                                          key, enforced) -> None:
    monkeypatch.setattr(scope, "_enforced", enforced)
    name = _vname(key)
    _plant_row(vault, name, None, ("saved", T3), "the-newer-install-key")
    _plant_setting(settings, key, "an-older-plaintext-key", T1)
    settings.move_plaintext_secrets()
    assert set(_values(vault, name).values()) == {"the-newer-install-key"}
    assert is_vault_ref(_setting(settings, key))


@pytest.mark.real_preconditions
def test_probe_4_a_members_read_moves_nothing_into_the_members_space(vault, settings, monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", True)
    key, name = NAMES["owner"], _vname(NAMES["owner"])
    _plant_setting(settings, key, "the-owners-token", T1)
    with bind_scope("space-b", "someone"):
        assert settings.get(key) is None  # never the owner's plaintext
    assert _rows(vault, name) == {} and _setting(settings, key) == "the-owners-token"
    settings._clear_cache()
    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        assert settings.get(key) == "the-owners-token"
    assert _values(vault, name) == {None: "the-owners-token"}
    settings._clear_cache()
    with bind_scope("space-b", "someone"):
        assert settings.get(key) is None


@pytest.mark.real_preconditions
def test_probe_5_the_boot_move_goes_on_past_a_key_that_fails(vault, settings, monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", True)
    _plant_setting(settings, "connectors.x.credentials", {"username": "me", "password": "x-pass"}, T1)
    _plant_setting(settings, "llm.api_key", "the-provider-key", T1)
    moved, left = settings.move_plaintext_secrets()
    assert sorted(moved) == ["connectors.x.credentials", "llm.api_key"] and left == []
    assert set(_values(vault, _vname("connectors.x.credentials.password")).values()) == {"x-pass"}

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
    from kazma_core.config_store import _store_config_secret

    name = _vname(NAMES["owner"])
    _plant_row(vault, name, None, ("migrated", T0), "the-value")
    with tenant_scope(OWNER_SPACE_ID):
        assert _store_config_secret(vault, name, "the-value") is True
    row = _rows(vault, name)[None]
    assert MIGRATED not in json.loads(row["metadata"]) and _when(row["updated_at"]) > _when(T4)
    install = _vname(NAMES["install"])
    _plant_row(vault, install, None, ("migrated", T0), "the-key")
    assert vault.store_install_scoped(install, "the-key", category="config") == 1
    assert MIGRATED not in json.loads(_rows(vault, install)[None]["metadata"])


def test_control_probe_6_the_skip_of_before_kept_the_mark(vault) -> None:
    from kazma_core.config_store import _store_config_secret

    name = _vname(NAMES["owner"])
    _plant_row(vault, name, None, ("migrated", T0), "the-value")
    with tenant_scope(OWNER_SPACE_ID), mock.patch.object(
            SecretVault, "owners_copies_hold", lambda self, n, v, tenant_id=None: True):
        assert _store_config_secret(vault, name, "the-value") is False
    assert MIGRATED in json.loads(_rows(vault, name)[None]["metadata"])


# ── One transaction; settling and consolidation by the same rule ───────

@pytest.mark.real_preconditions
def test_the_check_and_the_writes_are_one_transaction(vault, settings) -> None:
    """``BEGIN IMMEDIATE`` before the copies are read, ``COMMIT`` after the
    last write -- the read path's move, driven as the product drives it."""
    _plant_setting(settings, NAMES["owner"], "a-value", T1)
    statements: list[str] = []
    vault._conn.set_trace_callback(statements.append)
    try:
        with tenant_scope(OWNER_SPACE_ID):
            settings.get(NAMES["owner"])
    finally:
        vault._conn.set_trace_callback(None)
    begin = next((i for i, s in enumerate(statements) if s.startswith("BEGIN IMMEDIATE")), None)
    assert begin is not None, statements
    read = next(i for i, s in enumerate(statements) if s.startswith("SELECT") and "FROM secrets" in s)
    write = max(i for i, s in enumerate(statements) if s.startswith("INSERT INTO secrets"))
    commit = max(i for i, s in enumerate(statements) if s == "COMMIT")
    assert begin < read < write < commit


@pytest.mark.real_preconditions
def test_consolidation_reads_and_writes_in_one_transaction(vault) -> None:
    install = _vname(NAMES["install"])
    _plant_row(vault, install, OWNER_SPACE_ID, ("saved", T2), "the-key")
    statements: list[str] = []
    vault._conn.set_trace_callback(statements.append)
    try:
        assert vault.consolidate_install_scoped() == [install]
    finally:
        vault._conn.set_trace_callback(None)
    begins = [i for i, s in enumerate(statements) if s.startswith("BEGIN")]
    read = next(i for i, s in enumerate(statements) if s.startswith("SELECT rowid, name, tenant_id"))
    write = max(i for i, s in enumerate(statements) if s.startswith("INSERT INTO secrets"))
    commit = max(i for i, s in enumerate(statements) if s == "COMMIT")
    assert len(begins) == 1 and statements[begins[0]] == "BEGIN IMMEDIATE"
    assert begins[0] < read < write < commit


@pytest.mark.real_preconditions
def test_settling_lets_no_copy_that_does_not_open_block_a_working_one(vault) -> None:
    """The newest copy sealed under another key held up the readable ones:
    ``kazma spaces migrate`` left them split, with only a WARNING."""
    name = _vname(NAMES["owner"])
    _plant_row(vault, name, None, ("saved", T1), "the-readable-token")
    _plant_row(vault, name, OWNER_SPACE_ID, OTHER_KEY, "sealed-elsewhere")
    with vault._lock:
        vault._conn.execute("UPDATE secrets SET updated_at = ? WHERE tenant_id = ?", (T4, OWNER_SPACE_ID))
    assert vault.settle_copies() == [name]
    assert _values(vault, name) == {None: "the-readable-token", OWNER_SPACE_ID: "the-readable-token"}


@pytest.mark.real_preconditions
def test_settling_and_consolidation_carry_each_copys_real_date(vault, settings) -> None:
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
                            (datetime.now(UTC).isoformat(), name))
    _plant_setting(settings, NAMES["owner"], "saved-at-T4", T4)
    with tenant_scope(OWNER_SPACE_ID):
        assert settings.get(NAMES["owner"]) == "moved-at-boot"


@pytest.mark.real_preconditions
def test_a_date_later_than_now_counts_as_unknown(vault, settings, caplog, monkeypatch) -> None:
    """A clock that jumped forward dated a plaintext ahead of time: it won
    over every save until real time passed it."""
    import logging

    monkeypatch.setattr(rule_mod, "_future_said", set())  # said once per process: the enumeration said it
    name = _vname(NAMES["owner"])
    _plant_row(vault, name, OWNER_SPACE_ID, ("saved", T3), "a-real-save")
    _plant_setting(settings, NAMES["owner"], "dated-in-the-future", FUTURE)
    with caplog.at_level(logging.WARNING, logger=rule_mod.__name__), tenant_scope(OWNER_SPACE_ID):
        assert settings.get(NAMES["owner"]) == "a-real-save"
    assert any("later than now" in r.getMessage() for r in caplog.records)


def test_a_candidate_never_shows_its_value() -> None:
    shown = repr(rule_mod.Candidate("s3cr3t-value", None, rule_mod.PLAINTEXT)) + repr(
        rule_mod.Copy(None, "s3cr3t-value", None, False))
    assert "s3cr3t-value" not in shown


# ── Gate: who writes as a migration ─────────────────────────────────────

#: Every call that writes a secret as a migration -- a ``migration=`` that
#: is not the literal None, or a call of the migration's own functions:
#: (file, function) -> why it is one.
MIGRATION_CALLS = frozenset({"migrate_plaintext", "_migrate_config_secret", "_secret_to_vault"})
MIGRATION_WRITERS = {
    ("kazma-core/kazma_core/config_store.py", "_migrate_config_secret"):
        "the one door into the vault's rule (migrate_plaintext)",
    ("kazma-core/kazma_core/config_store.py", "_migrate_on_read"):
        "the lazy migration of a plaintext row on read, dated by that row, written by compare-and-set",
    ("kazma-core/kazma_core/config_store.py", "_move_structure"):
        "the boot's move of a stored structure's plaintext leaves, dated by the row, which keeps its date",
    ("kazma-core/kazma_core/config_store.py", "_encrypt_nested_sensitive"):
        "passes the migration on to each leaf, and to _secret_to_vault (None for every save)",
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
        "def save(store, key, value, how):\n    store._encrypt_nested_sensitive(value, key, migration=how)\n"
        "def save_too(store, vault, name, value):\n    store._secret_to_vault(vault, name, value, None)\n"
        "def save_three(vault, name, value):\n    vault.migrate_plaintext(name, value)\n"
        "def save_four(store, key, value):\n    store._encrypt_nested_sensitive(value, key, migration=None)\n")}
    assert _migration_writes({**_migration_files(), **planted}) - set(MIGRATION_WRITERS) == {
        ("kazma-ui/kazma_ui/planted.py", "save"), ("kazma-ui/kazma_ui/planted.py", "save_too"),
        ("kazma-ui/kazma_ui/planted.py", "save_three")}
