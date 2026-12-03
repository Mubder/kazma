"""The review of Google Agent Platform (API key), 2026-12-01.

Each test fails on e254db3d1 (``ext/vertex-key``): a save that wrote the
owner's ``VERTEX_*`` into the stored row (2), a gateway's own
``Authorization`` overwritten (3), a client built with the owner's
environment handed to another space (4), a vertex row that made every loop
over providers raise with no space bound (5), the bench's Kazma turn sent as
Bearer and its result naming the Cloud project (7), Google AI Studio named
in every provider's 402 (8), check codes the setup pages did not word (9),
two spellings of Google's header sent (10), an ``AQ.`` key matched to one
preset (11), the seeded Gemini list changed (12), ``us`` taken as a
location and a project change keeping the stored key (14).

Every key here is planted; nothing reads a ``.env`` or the network.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from kazma_core.llm_provider import LLMConfig, LLMError, LLMProvider
from kazma_core.provider_adapters import build_client
from kazma_core.providers import GOOGLE_API_KEY_HEADER

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
PLANTED = "AQ." + "rEvue" + "Kq7w" * 6
STORED = "AQ." + "stord" + "Pm3v" * 6
PROJECT = "env-project-123"
ROW_PROJECT = "row-project-456"
BEARER_KEY = "demo-key-bearer-row"

_OK = {
    "choices": [{"message": {"content": "ok-answer"}, "finish_reason": "stop"}],
    "model": "google/gemini-2.5-flash",
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


def _plant(monkeypatch) -> None:
    monkeypatch.setenv("VERTEX_API_KEY", PLANTED)
    monkeypatch.setenv("VERTEX_PROJECT_ID", PROJECT)
    monkeypatch.setenv("VERTEX_LOCATION", "global")


@pytest.fixture(autouse=True)
def _planted_vertex_env(monkeypatch):
    """Replace any real ``VERTEX_*`` values before a test can read them."""
    _plant(monkeypatch)
    monkeypatch.setattr(LLMProvider, "_known_models_for", staticmethod(lambda _url: set()))


@pytest.fixture
def registry(tmp_path, monkeypatch):
    from kazma_core.config_store import ConfigStore, set_config_store
    from kazma_core.model_registry import ModelRegistry

    for name in list(os.environ):
        if name.endswith("_API_KEY"):
            monkeypatch.delenv(name, raising=False)
    _plant(monkeypatch)
    store = ConfigStore(db_path=str(tmp_path / "settings.db"))
    set_config_store(store)
    yield ModelRegistry(store)
    store.close()


@pytest.fixture
def api(registry, monkeypatch):
    """The providers' own routes over the same registry."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui import providers

    monkeypatch.setattr("kazma_core.model_registry._registry", registry)
    app = FastAPI()
    app.include_router(providers.create_providers_router(registry.config_store))
    return TestClient(app)


def _row(registry, name: str) -> dict:
    return next((r for r in registry.list_providers() if r.get("name") == name), {})


def _address(project: str, location: str = "global") -> str:
    from kazma_core.providers import vertex_key_base_url

    return vertex_key_base_url(project, location)


def _stub_async(monkeypatch, seen: list, status: int = 200, body: dict | None = None) -> None:
    real = httpx.AsyncClient

    def factory(**kwargs):
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(status, json=body if body is not None else _OK)

        kwargs = dict(kwargs)
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(**kwargs)

    monkeypatch.setattr("kazma_core.llm_provider.httpx.AsyncClient", factory)


def _bench():
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    import longmemeval_bench
    import longmemeval_turn

    return longmemeval_bench, longmemeval_turn


# ── (2) the owner's environment never goes into a row ──────────────────────


def test_a_save_never_writes_the_owners_environment_into_the_row(api, registry) -> None:
    answer = api.post("/api/providers", json={
        "name": "vertex_key", "preset": "vertex_key", "api_key": "", "project_id": "",
        "location": "europe-west1", "enabled": True,
    })
    assert answer.status_code == 200, answer.text
    row = _row(registry, "vertex_key")
    assert str(row.get("api_key") or "") == ""
    assert str(row.get("project_id") or "") == ""
    assert row["location"] == "europe-west1"
    assert PLANTED not in json.dumps(row) and PROJECT not in json.dumps(row)
    assert PLANTED not in answer.text and PROJECT not in answer.text
    # Control: the owner's call does read them, at call time.
    url, key = registry.resolve_provider_credentials("vertex_key")
    assert key == PLANTED and url == _address(PROJECT, "europe-west1")


def test_a_masked_key_posted_back_keeps_the_stored_key_not_the_environments(api, registry) -> None:
    registry.upsert_provider({
        "name": "vertex_key", "preset": "vertex_key", "api_key": STORED, "project_id": ROW_PROJECT,
        "location": "global", "base_url": _address(ROW_PROJECT), "enabled": True,
    })
    answer = api.post("/api/providers", json={
        "name": "vertex_key", "preset": "vertex_key", "api_key": "", "project_id": ROW_PROJECT,
        "location": "global", "enabled": True,
    })
    assert answer.status_code == 200, answer.text
    row = _row(registry, "vertex_key")
    assert row["api_key"] == STORED and PLANTED not in json.dumps(row)


@pytest.mark.parametrize("change", [{"location": "europe-west1"}, {"project_id": "another-project-9"}])
def test_another_project_or_location_is_another_address(api, registry, change) -> None:
    """The stored key stays with the project and location it was saved for
    (2026-11-15's rule for a typed address): posted masked beside another
    one, the save asks for the key again."""
    registry.upsert_provider({
        "name": "vertex_key", "preset": "vertex_key", "api_key": STORED, "project_id": ROW_PROJECT,
        "location": "global", "base_url": _address(ROW_PROJECT), "enabled": True,
    })
    posted = {"name": "vertex_key", "preset": "vertex_key", "api_key": "", "project_id": ROW_PROJECT,
              "location": "global", "enabled": True, **change}
    answer = api.post("/api/providers", json=posted)
    assert answer.status_code == 400 and "Enter the API key again" in answer.text
    row = _row(registry, "vertex_key")
    assert row["api_key"] == STORED and row["project_id"] == ROW_PROJECT and row["location"] == "global"
    # Control: the key typed again moves with it.
    again = api.post("/api/providers", json={**posted, "api_key": STORED})
    assert again.status_code == 200, again.text
    moved = _row(registry, "vertex_key")
    assert moved["api_key"] == STORED and moved["base_url"] == _address(
        change.get("project_id", ROW_PROJECT), change.get("location", "global"))


def test_the_setup_look_shows_only_what_was_typed(api) -> None:
    blank = api.post("/api/providers/setup/look", json={"preset": "vertex_key", "name": "vertex_key"}).json()
    assert PROJECT not in json.dumps(blank)
    assert blank["ok"] is False and {"field": "project_id", "code": "missing"} in blank["problems"]
    typed = api.post("/api/providers/setup/look", json={
        "preset": "vertex_key", "name": "vertex_key", "project_id": ROW_PROJECT}).json()
    assert typed["ok"] is True and typed["base_url"] == _address(ROW_PROJECT)


def test_the_checks_candidate_holds_no_environment_project(registry) -> None:
    from kazma_core.provider_check import candidate_entry

    registry.upsert_provider({"name": "vertex_key", "preset": "vertex_key", "api_key": STORED,
                              "project_id": "", "location": "global", "enabled": True})
    entry = candidate_entry(registry, "vertex_key", typed={"preset": "vertex_key"})
    assert str(entry.get("project_id") or "") == "" and entry["base_url"] == ""
    assert PROJECT not in json.dumps(entry)
    # Control: the check's call is the owner's project, read for the call.
    from kazma_core.providers import vertex_key_call

    assert vertex_key_call(entry).base_url == _address(PROJECT)


# ── (3) and (10) whose headers win ────────────────────────────────────────


async def _sent(monkeypatch, name: str, config: LLMConfig, entry: dict) -> httpx.Request:
    seen: list[httpx.Request] = []
    _stub_async(monkeypatch, seen)
    client = build_client(name, config, entry)
    await client.chat([{"role": "user", "content": "hi"}])
    return seen[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("spelling", ["Authorization", "authorization"])
async def test_a_gateways_own_authorization_header_wins(monkeypatch, spelling) -> None:
    request = await _sent(monkeypatch, "gw", LLMConfig(
        model="m", api_key=BEARER_KEY, base_url="https://gw.example/v1",
        extra_headers={spelling: "Bearer gateway-own"},
    ), {"name": "gw", "preset": "custom"})
    assert request.headers.get_list("authorization") == ["Bearer gateway-own"]


@pytest.mark.asyncio
async def test_a_bearer_provider_without_its_own_header_sends_its_key(monkeypatch) -> None:
    """The control of the test above: the key is sent when no row header is."""
    request = await _sent(monkeypatch, "gw", LLMConfig(
        model="m", api_key=BEARER_KEY, base_url="https://gw.example/v1"), {"name": "gw", "preset": "custom"})
    assert request.headers.get_list("authorization") == [f"Bearer {BEARER_KEY}"]


@pytest.mark.asyncio
async def test_google_never_gets_authorization_and_one_api_key_header(monkeypatch) -> None:
    request = await _sent(monkeypatch, "vertex_key", LLMConfig(
        model="gemini-2.5-flash", api_key=STORED,
        extra_headers={"authorization": "Bearer sneaky", "X-Goog-Api-Key": STORED, "X-Trace": "keep"},
    ), {"name": "vertex_key", "preset": "vertex_key", "api_key": STORED, "project_id": ROW_PROJECT})
    assert request.headers.get_list("authorization") == []
    assert request.headers.get_list(GOOGLE_API_KEY_HEADER) == [STORED]
    assert request.headers["x-trace"] == "keep"


# ── (4) a client built with the owner's environment stays the owner's ─────


def test_the_registry_does_not_hand_the_owners_client_to_another_space(registry) -> None:
    from kazma_core.spaces.scope import OWNER_SPACE_ID, as_if_enforced, bind_scope

    registry.upsert_provider({"name": "vertex_key", "preset": "vertex_key", "api_key": "",
                              "project_id": "", "location": "global", "enabled": True})
    registry._active_provider, registry._active_model = "vertex_key", "google/gemini-2.5-flash"
    with as_if_enforced(), bind_scope(OWNER_SPACE_ID, "owner"):
        owners, _ = registry._build_client(None)
        again, _ = registry._build_client(None)
    assert owners.config.api_key == PLANTED and again is owners
    with as_if_enforced(), bind_scope("other-space", "member01"):
        members, _ = registry._build_client(None)
    assert members is not owners
    assert members.config.api_key != PLANTED and PROJECT not in str(members.config.base_url)
    # A row change drops every kept client of the row.
    registry.forget_client("vertex_key")
    assert not [slot for slot in registry._clients if slot.startswith("vertex_key")]


def _pass_person_checks(monkeypatch) -> None:
    monkeypatch.setattr("kazma_core.spaces.person_models.call_refusal", lambda *_a, **_k: None)
    monkeypatch.setattr("kazma_core.spaces.own_keys.key_for_call", lambda *_a, **_k: None)
    monkeypatch.setattr("kazma_core.spaces.daily_limits.own_keys_only", lambda *_a, **_k: False)


@pytest.mark.asyncio
async def test_a_kept_owners_client_refuses_another_spaces_call(monkeypatch) -> None:
    """A cache the registry does not key (a failover chain's) may still hand
    it out: the call itself refuses, and nothing is sent."""
    from kazma_core.spaces.scope import OWNER_SPACE_ID, as_if_enforced, bind_scope

    seen: list[httpx.Request] = []
    _stub_async(monkeypatch, seen)
    _pass_person_checks(monkeypatch)
    blank = {"name": "vertex_key", "preset": "vertex_key", "api_key": "", "project_id": "", "location": "global"}
    with as_if_enforced(), bind_scope(OWNER_SPACE_ID, "owner"):
        client = build_client("vertex_key", LLMConfig(model="gemini-2.5-flash"), blank)
    for scope in (bind_scope("other-space", "member01"), None):
        with as_if_enforced():
            if scope is None:
                with pytest.raises(LLMError) as caught:
                    await client.chat([{"role": "user", "content": "hi"}])
            else:
                with scope, pytest.raises(LLMError) as caught:
                    await client.chat([{"role": "user", "content": "hi"}])
        assert caught.value.kind == "owner_environment" and PLANTED not in str(caught.value)
    assert seen == []
    # Control: the owner's own call goes out, with the owner's key.
    with as_if_enforced(), bind_scope(OWNER_SPACE_ID, "owner"):
        await client.chat([{"role": "user", "content": "hi"}])
    assert seen[0].headers[GOOGLE_API_KEY_HEADER] == PLANTED and PROJECT in str(seen[0].url)


# ── (5) no space bound: nothing read, nothing raised ──────────────────────


def test_work_bound_to_no_space_reads_nothing_and_is_not_refused(registry) -> None:
    from kazma_core.provider_check import credentials_problem
    from kazma_core.spaces.scope import as_if_enforced

    registry.upsert_provider({"name": "vertex_key", "preset": "vertex_key", "api_key": "",
                              "project_id": "", "location": "global", "enabled": True})
    row = _row(registry, "vertex_key")
    with as_if_enforced():
        assert credentials_problem(registry, row) == "project_required"
        _name, url, key, _model = registry._resolve_provider_config("vertex_key", "")
        assert (url, key) == ("", "")
        assert registry._first_ready_provider() is None
    # Control: the owner's space has what the environment holds.
    assert credentials_problem(registry, row) is None


# ── (7) the bench signs every client in as its endpoint ───────────────────


@pytest.mark.asyncio
async def test_the_bench_turn_reader_sends_googles_header(monkeypatch) -> None:
    bench, turn = _bench()
    monkeypatch.setenv("VERTEX_LOCATION", "europe-west1")
    endpoint = bench.open_endpoint(provider="vertex-key", model="gemini-2.5-flash")
    seen: list[httpx.Request] = []
    _stub_async(monkeypatch, seen)
    client = turn.reader_client(model=endpoint.model, base_url=endpoint.base_url, key=endpoint.key,
                                auth_header=endpoint.auth_header, project_id=endpoint.project_id,
                                location=endpoint.location)
    await client.chat([{"role": "user", "content": "hi"}])
    assert seen[0].headers[GOOGLE_API_KEY_HEADER] == PLANTED
    assert seen[0].headers.get_list("authorization") == []
    assert str(seen[0].url) == _address(PROJECT, "europe-west1") + "/chat/completions"
    # Control: a Bearer endpoint's reader is Bearer.
    seen.clear()
    bearer = turn.reader_client(model="m", base_url="https://api.example/v1", key=BEARER_KEY)
    await bearer.chat([{"role": "user", "content": "hi"}])
    assert seen[0].headers["authorization"] == f"Bearer {BEARER_KEY}"


def test_a_bench_result_names_the_host_not_the_project() -> None:
    bench, _turn = _bench()
    endpoint = bench.open_endpoint(provider="vertex-key", model="gemini-2.5-flash")
    assert endpoint.label == "aiplatform.googleapis.com"
    assert PROJECT not in endpoint.label and PROJECT in endpoint.base_url
    plain = bench.BenchEndpoint(base_url="https://api.deepseek.com", key="k", headers={}, auth_header="", model="m")
    assert plain.label == "api.deepseek.com"
    # One file a reader, never a folder; an id with no slash keeps its name.
    assert bench.answers_stem("google/gemini-2.5-flash", "off") == "answers-google_gemini-2.5-flash"
    assert bench.answers_stem("deepseek-flash", "low") == "answers-deepseek-flash-low"


#: What a bench builds a model client with, and the keyword that carries the
#: endpoint's sign-in into it.
_SIGN_IN = {"Chat": "headers", "LLMConfig": "auth_header", "reader_client": "auth_header"}


def _unsigned_clients(path: Path) -> list[str]:
    """In a script that opens a bench endpoint: each client built without
    its sign-in, and each result naming the provider by its address."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    if not any(isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) == "open_endpoint"
               for n in ast.walk(tree)):
        return []
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            needed = _SIGN_IN.get(name)
            if needed and needed not in {k.arg for k in node.keywords}:
                found.append(f"{path.name}:{node.lineno} {name}")
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value == "provider" and "split" in ast.dump(value):
                    found.append(f"{path.name}:{node.lineno} provider")
    return found


def _git_listed(*paths: str) -> list[Path]:
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", *paths],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [ROOT / line for line in out.splitlines() if line.endswith(".py") and (ROOT / line).is_file()]


def test_every_bench_client_signs_in_as_its_endpoint() -> None:
    scripts = _git_listed("scripts")
    opened = [p for p in scripts if "open_endpoint(" in p.read_text(encoding="utf-8")]
    assert len(opened) >= 5, "the benches that take --provider were not found"
    assert [hit for p in opened for hit in _unsigned_clients(p)] == []


def test_the_bench_gate_sees_a_client_without_its_sign_in(tmp_path) -> None:
    planted = tmp_path / "planted_bench.py"
    planted.write_text(
        "endpoint = bench.open_endpoint(provider=p)\n"
        "reader = bench.Chat(model=m, base_url=endpoint.base_url, key=endpoint.key)\n"
        "client = reader_client(model=m, base_url=u, key=k)\n"
        "ok = bench.Chat(model=m, base_url=u, key=k, headers=endpoint.headers)\n"
        "out = {'provider': args.base_url.split('//')[-1]}\n",
        encoding="utf-8",
    )
    assert _unsigned_clients(planted) == [
        "planted_bench.py:2 Chat", "planted_bench.py:3 reader_client", "planted_bench.py:5 provider"]


# ── (8) and (9) the check's words ─────────────────────────────────────────


def _http_error(status: int, body: dict) -> LLMError:
    request = httpx.Request("POST", "https://api.example/v1/chat/completions")
    response = httpx.Response(status, request=request, json=body)
    try:
        raise LLMError(f"LLM call failed (HTTP {status})") from httpx.HTTPStatusError(
            "refused", request=request, response=response)
    except LLMError as exc:
        return exc


def test_another_providers_402_does_not_name_google_ai_studio() -> None:
    from kazma_core.provider_check import _check_error
    from kazma_ui.i18n import t

    code, sentence = _check_error(_http_error(402, {"error": {"message": "no balance"}}),
                                  {"name": "deepseek", "preset": "deepseek"})
    assert code == "no_credit"
    for text in (sentence, t("settings.provider_check.no_credit", "en"), t("settings.provider_check.no_credit", "ar")):
        assert "AI Studio" not in text and "Google" not in text
    # Control: Google AI Studio's own 402 names Agent Platform.
    studio, _ = _check_error(_http_error(402, {"error": {"message": "no balance"}}),
                             {"name": "google", "preset": "google", "google_mode": "ai_studio"})
    assert studio == "studio_use_agent"


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_is_key_refused_outside_agent_platform(status) -> None:
    from kazma_core.provider_check import _check_error

    code, sentence = _check_error(_http_error(status, {}), {"name": "deepseek", "preset": "deepseek"})
    assert code == "key_refused" and f"HTTP {status}" in sentence
    agent, _ = _check_error(_http_error(status, {}), {"name": "vertex_key", "preset": "vertex_key"}, project="p-1")
    assert agent.startswith("agent_")


_CHECK_FUNCTIONS = ("_check_error", "_vertex_check_error", "_studio_check_error")


def _check_codes(source: str) -> set[str]:
    """Every code the provider check can answer with, read from its source:
    the first item of each returned pair, and each worded status code."""
    tree = ast.parse(source)
    codes: set[str] = set()
    for fn in ast.walk(tree):
        if not (isinstance(fn, ast.FunctionDef) and fn.name in _CHECK_FUNCTIONS):
            continue
        for node in ast.walk(fn):
            if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple) and node.value.elts:
                first = node.value.elts[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    codes.add(first.value)
            if isinstance(node, ast.Dict) and node.keys and all(
                    isinstance(k, ast.Constant) and isinstance(k.value, str) for k in node.keys):
                codes.update(k.value for k in node.keys)  # the status words, by code
    return codes


def test_every_check_code_is_worded_in_both_languages() -> None:
    from kazma_ui.i18n import TRANSLATIONS

    source = (ROOT / "kazma-core" / "kazma_core" / "provider_check.py").read_text(encoding="utf-8")
    codes = _check_codes(source)
    assert {"key_refused", "no_credit", "agent_api_off", "studio_use_agent", "unreachable"} <= codes
    missing = sorted(c for c in codes if not all(
        (TRANSLATIONS.get(f"settings.provider_check.{c}") or {}).get(lang) for lang in ("en", "ar")))
    assert missing == []
    # Control: a code the catalog does not have is caught.
    planted = 'def _check_error(exc):\n    return ("planted_code_xyz", "words")\n'
    assert "planted_code_xyz" in _check_codes(planted)
    assert "settings.provider_check.planted_code_xyz" not in TRANSLATIONS


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("code", ["agent_api_off", "no_credit", "studio_use_agent", "http_402"])
def test_the_setup_page_words_every_check_code_in_arabic(code) -> None:
    """The /setup page (setup_guide.js) on an Arabic page: a check code
    with no ``setup.err`` words of its own is said in the check's catalog
    words, never the server's English."""
    from kazma_ui.i18n import t

    wanted = "no_credit" if code == "http_402" else code
    arabic = t(f"settings.provider_check.{wanted}", "ar", project="p-1")
    path = (ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "setup_guide.js").as_posix()
    script = (
        "const words = " + json.dumps({f"settings.provider_check.{wanted}": arabic}) + ";\n"
        "global.window = {kazmaT: (k, f) => (k in words ? words[k] : f)};\n"
        "global.document = {documentElement: {lang: 'ar'}};\n"
        f"require({json.dumps(path)});\n"
        f"process.stdout.write(window.setupGuide().codeText({json.dumps(code)}, 'English from the server'));\n"
    )
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    assert out.stdout == arabic


def test_the_own_key_page_words_a_check_code_from_the_checks_catalog() -> None:
    js = (ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "settings_ops.js").read_text(encoding="utf-8")
    body = js[js.index("_ownKeyWords(code) {"):js.index("async saveOwnKey(")]
    assert "_t('settings.provider_check.' + code, failed)" in body


# ── (11), (12), (14) shapes, lists, locations, spelling ───────────────────


def test_an_aq_key_belongs_to_both_google_presets() -> None:
    import re

    from kazma_core.provider_endpoints import KEY_SHAPES

    matched = [ids for pattern, ids in KEY_SHAPES if re.search(pattern, PLANTED)]
    assert matched == [("google", "vertex_key")]


def test_the_seeded_gemini_list_is_unchanged_and_agent_platform_has_its_own() -> None:
    """Agent Platform's list is its own (``AGENT_PLATFORM_MODELS``, by
    location since 2026-12-01: ``tests/test_vertex_key_models.py``); the
    seeded Gemini list is not touched by it."""
    from kazma_core.providers import AGENT_PLATFORM_MODELS, GEMINI_MODELS, vertex_key_models

    assert GEMINI_MODELS == ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.5-flash-lite", "gemini-2.0-flash"]
    listed = vertex_key_models()
    assert listed == [f"google/{model}" for model, _regional in AGENT_PLATFORM_MODELS]
    for model in ("gemini-3.1-flash-lite", "gemini-3.8-flash"):
        assert f"google/{model}" in listed and model not in GEMINI_MODELS


@pytest.mark.parametrize("location", ["us", "eu", "asia", "US-central1"])
def test_a_multi_region_is_refused_not_sent_to_a_host_that_does_not_exist(location) -> None:
    from kazma_core.provider_setup import field_problems
    from kazma_core.providers import vertex_key_base_url

    assert vertex_key_base_url(ROW_PROJECT, location) == ""
    problems = field_problems({"preset": "vertex_key", "project_id": ROW_PROJECT, "location": location})
    assert {"field": "location", "code": "malformed"} in problems
    # Control: global and a region are addresses.
    assert vertex_key_base_url(ROW_PROJECT, "us-central1").startswith("https://us-central1-aiplatform.")
    assert field_problems({"preset": "vertex_key", "project_id": ROW_PROJECT, "location": "global"}) == []


def test_kazma_is_spelled_as_the_catalog_spells_it() -> None:
    from kazma_ui.i18n.catalog import settings as catalog

    own, other = "كاظمه", "كاظمة"
    arabic = [words.get("ar", "") for key, words in catalog.TRANSLATIONS.items()
              if key.startswith(("settings.provider_check.", "settings.hub.vertex", "settings.hub.open_agent"))]
    assert not [text for text in arabic if other in text]
    assert any(own in text for text in arabic)
    page = (ROOT / "docs" / "docs" / "guide" / "google-cloud-credits-ar.md").read_text(encoding="utf-8")
    assert other not in page and own in page


# ── (6) what the guide says is true ───────────────────────────────────────


def test_the_guide_says_a_member_cannot_bring_an_agent_platform_key_yet() -> None:
    english = (ROOT / "docs" / "docs" / "guide" / "google-cloud-credits.md").read_text(encoding="utf-8")
    arabic = (ROOT / "docs" / "docs" / "guide" / "google-cloud-credits-ar.md").read_text(encoding="utf-8")
    assert "cannot bring their own Agent Platform key yet" in english
    assert "can keep their own Agent Platform key" not in english
    assert "لا يستطيع عضو" in arabic  # "a member cannot"
