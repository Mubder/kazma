"""Where the Workspace GitHub token comes from (2026-11-30).

Disconnect deleted the saved PAT and said disconnected. The page's poll then
showed Connected again, because ``get_github_token`` falls through to
``GITHUB_TOKEN`` in the process environment, which Disconnect cannot remove.
The card hid Save a token behind that false Connected state.

``github_token_source`` is the only order. Status names it and never the
token. Revoke names whatever source is still in use.

HTTP is the route under test, on a stubbed settings store or an isolated
vault. Nothing here calls GitHub, and every token is a planted fake.
"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
from typing import Any

import pytest

_OAUTH = "planted-oauth-token-9f3c"
_PAT = "planted-pat-token-9f3c"
_APP = "planted-app-token-9f3c"
_ENV = "planted-env-token-9f3c"
_LABELS = {"oauth", "pat", "app", "environment", ""}

_CLIENT = Path("kazma-gateway/kazma_gateway/routers/github_client.py")

# The walker get_github_token was, before it called github_token_source.
# A second copy of this order is the finding.
_OLD_GET = '''
def get_github_token() -> str:
    oauth_key, pat_key = github_key("connectors.github.oauth_token"), github_key("connectors.github.token")
    try:
        from kazma_core.config_store import get_config_store
        store = get_config_store()
        oauth = store.get(oauth_key, "")
        if oauth:
            return oauth
        token = store.get(pat_key, "")
        if token:
            return token
    except Exception:
        pass
    if not in_the_owners_space():
        return ""
    try:
        from kazma_core.git_identity import get_app_installation_token
        app_token = get_app_installation_token()
        if app_token:
            return app_token
    except Exception:
        pass
    from kazma_core.spaces.connected_accounts import owners_environment
    return owners_environment("GITHUB_TOKEN") or owners_environment("GITHUB_PAT")
'''

_CATALOG = {
    "workspace.gh_source_oauth": "Connected with the GitHub sign-in.",
    "workspace.gh_source_pat": "Connected with a saved token.",
    "workspace.gh_source_app": "Connected with the GitHub App.",
    "workspace.gh_source_env": "Connected with the GITHUB_TOKEN in Kazma's .env file.",
    "workspace.gh_env_remove": "This token is set in Kazma's .env file. It is removed there, then reload Kazma.",
    "workspace.gh_env_pat_instead": "A saved token is used instead of the .env one.",
    "workspace.gh_save_token": "Save a token",
    "workspace.pat_follow_scopes": (
        "Following people needs a classic token with repo and user:follow, or a "
        "fine-grained token with Followers: Read and write (GitHub decides at the first follow)."
    ),
    "workspace.toast_gh_remains_env": (
        "The saved GitHub sign-in was removed. "
        "The GITHUB_TOKEN in Kazma's .env file is still used."
    ),
    "workspace.toast_gh_remains_app": "The saved GitHub sign-in was removed. The GitHub App is still used.",
    "workspace.toast_gh_remains_other": "The saved GitHub sign-in was removed. A token is still used.",
}


@pytest.fixture(autouse=True)
def _owners_space_and_no_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test here runs in the owner's space with Spaces off and no
    saved token bound to the process: a file run before this one may leave
    Spaces enforced or a binding recorded (prepush 2026-11-30: the revoke
    tests failed beside tests/test_github_account_spaces.py, alone they passed)."""
    from kazma_core.spaces import scope
    from kazma_gateway.routers import github

    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setattr(github, "_ENV_BEFORE_SAVE", None)
    monkeypatch.setattr(github, "_ENV_BOUND", "")


class _Settings:
    """The keys a token lookup reads, and nothing written anywhere."""

    def __init__(self, values: dict[str, str]) -> None:
        self.values = values

    def get(self, key: str, default: str = "") -> str:
        return self.values.get(key, default)


class _StoreDown:
    def get(self, key: str, default: str = "") -> str:
        raise RuntimeError("store down")


def _quiet(monkeypatch: pytest.MonkeyPatch, *, oauth: str = "", pat: str = "", app: str | None = None,
           env: str = "") -> _Settings:
    """No developer token, no App mint, settings that hold only what we pass."""
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_PAT", raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", env)
    monkeypatch.setenv("GITHUB_PAT", "")
    store = _Settings({
        "connectors.github.oauth_token": oauth,
        "connectors.github.token": pat,
    })
    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: store)
    monkeypatch.setattr("kazma_core.git_identity.get_app_installation_token", lambda: app)
    return store


def _source_and_token() -> tuple[str, str]:
    from kazma_gateway.routers.github_client import get_github_token, github_token_source

    source = github_token_source()
    return source, get_github_token()


def _assert_no_token(body: str, planted: str) -> None:
    """The answer names a source. The planted token itself is not in it."""
    if planted and planted in body:
        raise AssertionError("the answer carries the token")


# The two reads get_github_token made from 2026-11-30: one read chose the
# source, a second took its token, outside the first's try. A store that
# failed between them raised instead of falling through.
_TWO_READS = '''
def _token_of(source: str) -> str:
    if source == "oauth":
        return _saved(github_key("connectors.github.oauth_token"))
    if source == "pat":
        return _saved(github_key("connectors.github.token"))
    if source == "app":
        return _app_token()
    if source == "environment":
        return _environment_token()
    return ""


def get_github_token() -> str:
    source = github_token_source()
    if not source:
        return ""
    return _token_of(source) or ""
'''

#: The one walk of the order. Each source is read once, inside it.
_WALKER = "_token_and_source"
#: What reads a token source. Only the walk calls these.
_SOURCE_READERS = frozenset({"_saved", "_app_token", "_environment_token"})


def _called(node: ast.AST) -> list[str]:
    names: list[str] = []
    for item in ast.walk(node):
        if not isinstance(item, ast.Call):
            continue
        func = item.func
        if isinstance(func, ast.Name):
            names.append(func.id)
        elif isinstance(func, ast.Attribute):
            names.append(func.attr)
    return names


def _order_findings(source: str, name: str = "get_github_token") -> list[str]:
    """*name* takes its answer from the one walk of the order and reads
    nothing itself (no source, no second read of the one it was told)."""
    tree = ast.parse(source)
    functions = [node for node in ast.walk(tree)
                 if isinstance(node, ast.FunctionDef) and node.name == name]
    if len(functions) != 1:
        return [f"expected one {name}, found {len(functions)}"]
    calls = _called(functions[0])
    findings: list[str] = []
    if _WALKER not in calls:
        findings.append(f"{name} does not use {_WALKER}")
    extra = sorted({call for call in calls if call != _WALKER})
    if extra:
        findings.append(f"{name} reads the order itself: " + ", ".join(extra))
    return findings


def _reader_findings(source: str) -> list[str]:
    """Only the one walk reads a token source: no function beside it takes a
    token from a source another read chose."""
    findings: list[str] = []
    for node in ast.parse(source).body:
        if not isinstance(node, ast.FunctionDef) or node.name == _WALKER:
            continue
        used = sorted(set(_called(node)) & _SOURCE_READERS)
        if used:
            findings.append(f"{node.name} reads a token source: " + ", ".join(used))
    return findings


@pytest.mark.parametrize(
    ("source", "oauth", "pat", "app", "env"),
    [
        ("oauth", _OAUTH, "", None, ""),
        ("pat", "", _PAT, None, ""),
        ("app", "", "", _APP, ""),
        ("environment", "", "", None, _ENV),
        ("", "", "", None, ""),
    ],
)
def test_each_source_and_none(monkeypatch: pytest.MonkeyPatch, source: str, oauth: str, pat: str,
                              app: str | None, env: str) -> None:
    _quiet(monkeypatch, oauth=oauth, pat=pat, app=app, env=env)
    found, token = _source_and_token()
    assert found == source
    assert found in _LABELS
    planted = oauth or pat or app or env
    if planted:
        assert token == planted
        assert found != token and token not in found
    else:
        assert token == ""


def test_the_order_is_oauth_then_pat_then_app_then_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    _quiet(monkeypatch, oauth=_OAUTH, pat=_PAT, app=_APP, env=_ENV)
    assert _source_and_token() == ("oauth", _OAUTH)
    _quiet(monkeypatch, pat=_PAT, app=_APP, env=_ENV)
    assert _source_and_token() == ("pat", _PAT)
    _quiet(monkeypatch, app=_APP, env=_ENV)
    assert _source_and_token() == ("app", _APP)
    _quiet(monkeypatch, env=_ENV)
    assert _source_and_token() == ("environment", _ENV)
    _quiet(monkeypatch)
    assert _source_and_token() == ("", "")


def test_github_pat_in_the_environment_is_the_environment_source(monkeypatch: pytest.MonkeyPatch) -> None:
    _quiet(monkeypatch)
    monkeypatch.setenv("GITHUB_PAT", "planted-env-pat-9f3c")
    assert _source_and_token() == ("environment", "planted-env-pat-9f3c")


def test_a_store_failure_falls_through_to_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """One try around both saved keys: a store that raises skips them both."""
    _quiet(monkeypatch, oauth=_OAUTH, pat=_PAT, env=_ENV)
    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: _StoreDown())
    assert _source_and_token() == ("environment", _ENV)


def test_a_store_down_for_the_whole_call_still_reaches_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """Section 54: with the store down throughout, the order is what it was."""
    _quiet(monkeypatch, oauth=_OAUTH, pat=_PAT, app=_APP, env=_ENV)
    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: _StoreDown())
    assert _source_and_token() == ("app", _APP)


class _DownAfterOneRead:
    """A settings store that answers its first read, then goes down."""

    def __init__(self, values: dict[str, str]) -> None:
        self.values = values
        self.reads = 0

    def get(self, key: str, default: str = "") -> str:
        self.reads += 1
        if self.reads > 1:
            raise RuntimeError("store went down")
        return self.values.get(key, default)


def test_a_store_that_fails_after_the_first_read_does_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    """The token is the one the first read found. It was chosen by one read
    and taken by a second, outside the first's try: the second raised out of
    get_github_token (the review of 2026-11-30)."""
    from kazma_gateway.routers.github_client import get_github_token

    _quiet(monkeypatch, env=_ENV)
    store = _DownAfterOneRead({"connectors.github.oauth_token": _OAUTH})
    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: store)
    assert get_github_token() == _OAUTH
    assert store.reads == 1


def test_a_store_that_fails_at_the_pat_read_falls_through(monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_gateway.routers.github_client import _token_and_source

    _quiet(monkeypatch, pat=_PAT, env=_ENV)
    store = _DownAfterOneRead({"connectors.github.token": _PAT})
    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: store)
    # The OAuth read answers (empty); the PAT read finds the store down and
    # both are skipped, as one failure always skipped them.
    assert _token_and_source() == (_ENV, "environment")
    assert store.reads == 2


def test_another_space_does_not_read_the_environment_or_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    _quiet(monkeypatch, app=_APP, env=_ENV)
    monkeypatch.setattr("kazma_gateway.routers.github_client.in_the_owners_space", lambda: False)
    assert _source_and_token() == ("", "")


def test_another_space_keeps_its_saved_token(monkeypatch: pytest.MonkeyPatch) -> None:
    _quiet(monkeypatch, pat=_PAT, env=_ENV, app=_APP)
    monkeypatch.setattr("kazma_gateway.routers.github_client.in_the_owners_space", lambda: False)
    assert _source_and_token() == ("pat", _PAT)


def test_get_github_token_uses_the_one_source() -> None:
    source = _CLIENT.read_text(encoding="utf-8")
    assert _order_findings(source) == []
    assert _order_findings(source, "github_token_source") == []
    assert _reader_findings(source) == []


def test_control_the_old_walker_is_rejected() -> None:
    """The order inlined in get_github_token, as it shipped, is a second copy."""
    findings = _order_findings(_OLD_GET)
    assert findings == [
        "get_github_token does not use _token_and_source",
        "get_github_token reads the order itself: "
        "get, get_app_installation_token, get_config_store, github_key, in_the_owners_space, owners_environment",
    ]


def test_control_the_two_reads_are_rejected() -> None:
    """A source chosen by one read and its token taken by a second."""
    assert _order_findings(_TWO_READS) == [
        "get_github_token does not use _token_and_source",
        "get_github_token reads the order itself: _token_of, github_token_source",
    ]
    assert _reader_findings(_TWO_READS) == [
        "_token_of reads a token source: _app_token, _environment_token, _saved",
    ]


def _status(monkeypatch: pytest.MonkeyPatch, **kwargs: Any) -> tuple[dict[str, Any], str]:
    _quiet(monkeypatch, **kwargs)
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_gateway.routers import github

    app = FastAPI()
    app.include_router(github.router)
    with TestClient(app) as client:
        response = client.get("/api/github/oauth/status")
    assert response.status_code == 200, response.text
    return response.json(), response.text


@pytest.mark.parametrize(
    ("source", "kwargs", "planted"),
    [
        ("oauth", {"oauth": _OAUTH}, _OAUTH),
        ("pat", {"pat": _PAT}, _PAT),
        ("app", {"app": _APP}, _APP),
        ("environment", {"env": _ENV}, _ENV),
        ("", {}, ""),
    ],
)
def test_status_carries_the_source_and_never_the_token(monkeypatch: pytest.MonkeyPatch, source: str,
                                                       kwargs: dict[str, Any], planted: str) -> None:
    body, text = _status(monkeypatch, **kwargs)
    assert body["source"] == source
    assert body["has_token"] is bool(source)
    assert "token" not in body
    _assert_no_token(text, planted)
    _assert_no_token(json.dumps(body), planted)


def test_control_a_body_that_carries_the_token_is_caught() -> None:
    with pytest.raises(AssertionError, match="carries the token"):
        _assert_no_token('{"source": "environment", "has_token": true, "token": "' + _ENV + '"}', _ENV)


def _revoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, pat: str = "", env: str = "",
            app: str | None = None) -> dict[str, Any]:
    """Disconnect against an isolated vault. The planted PAT is really deleted."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.config_store import get_config_store
    from kazma_core.security import vault as vault_mod
    from kazma_gateway.routers import github

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_PAT", raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", env)
    monkeypatch.setenv("GITHUB_PAT", "")
    monkeypatch.setenv("KAZMA_VAULT_KEY", "k" * 64)
    vault = vault_mod.SecretVault(db_path=str(tmp_path / "vault.db"))
    monkeypatch.setattr(vault_mod, "get_vault", lambda: vault)
    monkeypatch.setattr("kazma_core.git_identity.get_app_installation_token", lambda: app)
    store = get_config_store()
    api = FastAPI()
    api.include_router(github.router)
    try:
        if pat:
            store.set("connectors.github.token", pat, category="connectors")
            assert store.get("connectors.github.token") == pat
        with TestClient(api) as client:
            response = client.post("/api/github/oauth/revoke")
        return {"status": response.status_code, "text": response.text, "answer": response.json(),
                "pat": store.get("connectors.github.token")}
    finally:
        store.delete("connectors.github.token")
        vault.close()


def test_revoke_with_an_environment_token_says_it_remains(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    held = _revoke(tmp_path, monkeypatch, pat=_PAT, env=_ENV, app=None)
    answer = held["answer"]
    assert held["status"] == 200, held
    assert answer["remaining_source"] == "environment"
    assert answer["has_token"] is True
    assert answer["connected"] is False
    assert held["pat"] is None
    _assert_no_token(held["text"], _PAT)
    _assert_no_token(held["text"], _ENV)


def test_revoke_of_only_a_saved_token_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    held = _revoke(tmp_path, monkeypatch, pat=_PAT, env="", app=None)
    answer = held["answer"]
    assert held["status"] == 200, held
    assert answer["remaining_source"] == ""
    assert answer["has_token"] is False
    assert answer["connected"] is False
    assert held["pat"] is None
    _assert_no_token(held["text"], _PAT)


def test_revoke_with_an_app_token_says_the_app_remains(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    held = _revoke(tmp_path, monkeypatch, pat=_PAT, env="", app=_APP)
    answer = held["answer"]
    assert held["status"] == 200, held
    assert answer["remaining_source"] == "app"
    assert answer["has_token"] is True
    assert held["pat"] is None
    _assert_no_token(held["text"], _APP)
    _assert_no_token(held["text"], _PAT)


def test_the_catalog_names_the_source_in_both_languages() -> None:
    from kazma_ui.i18n import TRANSLATIONS

    for key, english in _CATALOG.items():
        entry = TRANSLATIONS[key]
        assert entry["en"] == english
        arabic = entry["ar"].strip()
        assert arabic and arabic != english
    assert "user:follow" in TRANSLATIONS["workspace.pat_follow_scopes"]["en"]
    assert "user:follow" in TRANSLATIONS["workspace.pat_follow_scopes"]["ar"]
    assert "repo" in TRANSLATIONS["workspace.pat_follow_scopes"]["ar"]
    assert "GITHUB_TOKEN" in TRANSLATIONS["workspace.gh_source_env"]["ar"]
    assert ".env" in TRANSLATIONS["workspace.gh_env_remove"]["ar"]


# ── save, then Disconnect, through the real routes ─────────────────────
# Live 2026-11-30 (the review of this branch): save_token also binds the PAT
# to this process's GITHUB_TOKEN / GITHUB_PAT. Disconnect deleted the saved
# key but left that binding, so the deleted token was still sent, and the
# card named it as the .env token. Disconnect now puts the environment back
# as it was before the save.


def _save_then_revoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, env: str) -> dict[str, Any]:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.config_store import get_config_store
    from kazma_core.security import vault as vault_mod
    from kazma_gateway.routers import github
    from kazma_gateway.routers.github_client import get_github_token

    monkeypatch.setattr(github, "_ENV_BEFORE_SAVE", None)
    monkeypatch.setattr(github, "_ENV_BOUND", "")
    monkeypatch.setenv("GITHUB_TOKEN", env)
    monkeypatch.setenv("GITHUB_PAT", "")
    monkeypatch.setenv("KAZMA_VAULT_KEY", "k" * 64)
    vault = vault_mod.SecretVault(db_path=str(tmp_path / "vault.db"))
    monkeypatch.setattr(vault_mod, "get_vault", lambda: vault)
    monkeypatch.setattr("kazma_core.git_identity.get_app_installation_token", lambda: None)
    store = get_config_store()
    api = FastAPI()
    api.include_router(github.router)
    try:
        with TestClient(api) as client:
            saved = client.post("/api/github/token", json={"token": _PAT})
            assert saved.status_code == 200, saved.text
            in_use_after_save = get_github_token()
            revoked = client.post("/api/github/oauth/revoke")
            status = client.get("/api/github/oauth/status")
        return {
            "in_use_after_save": in_use_after_save,
            "revoke": revoked.json(), "revoke_text": revoked.text,
            "status": status.json(),
            "in_use_after_revoke": get_github_token(),
            "env_after": (os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_PAT")),
        }
    finally:
        store.delete("connectors.github.token")
        vault.close()


def test_save_then_disconnect_with_an_env_token_goes_back_to_it(tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    held = _save_then_revoke(tmp_path, monkeypatch, env=_ENV)
    assert held["in_use_after_save"] == _PAT
    assert held["in_use_after_revoke"] == _ENV
    assert held["revoke"]["remaining_source"] == "environment"
    assert held["status"]["source"] == "environment"
    assert held["env_after"] == (_ENV, "")
    _assert_no_token(held["revoke_text"], _PAT)
    _assert_no_token(held["revoke_text"], _ENV)


def test_save_then_disconnect_without_an_env_token_leaves_none(tmp_path: Path,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    held = _save_then_revoke(tmp_path, monkeypatch, env="")
    assert held["in_use_after_save"] == _PAT
    assert held["in_use_after_revoke"] == ""
    assert held["revoke"]["remaining_source"] == ""
    assert held["revoke"]["has_token"] is False
    assert held["status"]["source"] == ""
    assert held["env_after"] == ("", "")


def test_control_without_the_unbind_the_deleted_token_stays_in_use(tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """Negative control: the binding left in place (the code before the fix)
    keeps sending the deleted PAT and calls it the environment's."""
    from kazma_gateway.routers import github

    monkeypatch.setattr(github, "_unbind_github_token_from_process", lambda: None)
    held = _save_then_revoke(tmp_path, monkeypatch, env="")
    assert held["in_use_after_revoke"] == _PAT
    assert held["revoke"]["remaining_source"] == "environment"


def test_an_environment_set_after_the_binding_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """A binding outlived by its environment (a restart, a reload, another
    writer): Disconnect does not put back stale values over what is there
    now. Found by prepush 2026-11-30: a test that saved a token left the
    record, and a later Disconnect restored an empty token over its .env one."""
    from kazma_gateway.routers import github

    monkeypatch.setattr(github, "_ENV_BEFORE_SAVE", None)
    monkeypatch.setattr(github, "_ENV_BOUND", "")
    monkeypatch.setenv("GITHUB_TOKEN", "")
    monkeypatch.setenv("GITHUB_PAT", "")
    github.bind_github_token_to_process(_PAT)
    monkeypatch.setenv("GITHUB_TOKEN", _ENV)
    monkeypatch.setenv("GITHUB_PAT", "")
    github._unbind_github_token_from_process()
    assert os.environ["GITHUB_TOKEN"] == _ENV
    assert github._ENV_BEFORE_SAVE is None
    # Control: the binding still in place is undone.
    github.bind_github_token_to_process(_PAT)
    github._unbind_github_token_from_process()
    assert os.environ["GITHUB_TOKEN"] == _ENV
    assert os.environ["GITHUB_PAT"] == ""
    github.bind_github_token_to_process(_OAUTH)
    assert os.environ["GITHUB_TOKEN"] == _OAUTH
    github._unbind_github_token_from_process()
    assert os.environ["GITHUB_TOKEN"] == _ENV
