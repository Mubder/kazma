"""Google Agent Platform (API key): one header, a built address, no AI Studio.

The key in these tests is planted. Nothing here reads a ``.env`` or the
network. The process environment's ``VERTEX_*`` values are replaced before
each test, so a real key is never the one a failure would print.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import httpx
import pytest

from kazma_core.llm_provider import LLMConfig, LLMError, LLMProvider
from kazma_core.provider_adapters import build_client
from kazma_core.providers import (
    GOOGLE_API_KEY_HEADER,
    apply_auth_headers,
    google_model_id,
    vertex_key_base_url,
    vertex_key_models,
)
from kazma_core.security.provider_mask import mask_provider_entry
from kazma_core.security.token_shapes import mask_tokens

ROOT = Path(__file__).resolve().parents[1]
PLANTED = "AQ." + "pLant" + "Ab3x" * 6
PROJECT = "my-project-123"
HEADER_LITERAL = "x-goog-api-key"

_OK = {
    "choices": [{"message": {"content": "ok-answer"}, "finish_reason": "stop"}],
    "model": "google/gemini-3.1-flash-lite",
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


@pytest.fixture(autouse=True)
def _planted_vertex_env(monkeypatch):
    """Replace any real ``VERTEX_*`` values before a test can read them."""
    monkeypatch.setenv("VERTEX_API_KEY", PLANTED)
    monkeypatch.setenv("VERTEX_PROJECT_ID", PROJECT)
    monkeypatch.setenv("VERTEX_LOCATION", "global")
    monkeypatch.setattr(LLMProvider, "_known_models_for", staticmethod(lambda _url: set()))


def _global(project: str = PROJECT) -> str:
    return (
        f"https://aiplatform.googleapis.com/v1/projects/{project}"
        "/locations/global/endpoints/openapi"
    )


def _regional(location: str, project: str = PROJECT) -> str:
    return (
        f"https://{location}-aiplatform.googleapis.com/v1/projects/{project}"
        f"/locations/{location}/endpoints/openapi"
    )


def test_the_address_is_global_or_a_region() -> None:
    assert vertex_key_base_url(PROJECT) == _global()
    assert vertex_key_base_url(PROJECT, "global") == _global()
    assert vertex_key_base_url(PROJECT, "europe-west1") == _regional("europe-west1")
    assert vertex_key_base_url("", "global") == ""
    assert vertex_key_base_url(PROJECT, "not a host") == ""
    assert vertex_key_base_url("../etc", "global") == ""
    assert "generativelanguage" not in vertex_key_base_url(PROJECT, "us-central1")


def test_a_model_id_is_prefixed_once() -> None:
    assert google_model_id("gemini-3.1-flash-lite") == "google/gemini-3.1-flash-lite"
    assert google_model_id("google/gemini-3.8-flash") == "google/gemini-3.8-flash"
    assert google_model_id("google/google/gemini-2.5-flash") == "google/google/gemini-2.5-flash"
    ids = vertex_key_models()
    assert "google/gemini-3.1-flash-lite" in ids
    assert "google/gemini-3.8-flash" in ids
    assert all(item.startswith("google/") and not item.startswith("google/google/") for item in ids)


def _stub_async(monkeypatch, status: int, body: dict, seen: list) -> None:
    real = httpx.AsyncClient

    def factory(**kwargs):
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(status, json=body)

        kwargs = dict(kwargs)
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(**kwargs)

    monkeypatch.setattr("kazma_core.llm_provider.httpx.AsyncClient", factory)


def _logs() -> tuple[list[str], logging.Handler]:
    found: list[str] = []

    class _Grab(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            found.append(record.getMessage())

    handler = _Grab()
    logger = logging.getLogger("kazma_core.llm_provider")
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    return found, handler


def _holds(text: str, secret: str) -> bool:
    return secret in text


@pytest.mark.asyncio
async def test_the_chat_sends_the_google_header_and_the_built_url(monkeypatch) -> None:
    seen: list[httpx.Request] = []
    _stub_async(monkeypatch, 200, _OK, seen)
    lines, handler = _logs()
    try:
        client = build_client("work", LLMConfig(
            model="gemini-3.1-flash-lite", api_key=PLANTED,
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            extra_headers={"Authorization": "Bearer sneaky", "X-Trace": "keep"},
        ), {
            "name": "work", "preset": "vertex_key", "project_id": PROJECT,
            "location": "europe-west1", "api_key": PLANTED,
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        })
        answer = await client.chat([{"role": "user", "content": "hi"}], model="google/gemini-3.1-flash-lite")
    finally:
        logging.getLogger("kazma_core.llm_provider").removeHandler(handler)
    request = seen[0]
    names = {name.lower() for name in request.headers}
    assert request.headers[GOOGLE_API_KEY_HEADER] == PLANTED
    assert "authorization" not in names
    assert str(request.url) == _regional("europe-west1") + "/chat/completions"
    assert "generativelanguage" not in str(request.url)
    assert json.loads(request.content)["model"] == "google/gemini-3.1-flash-lite"
    assert request.headers["x-trace"] == "keep"
    assert answer.content == "ok-answer"
    blob = "\n".join(lines) + answer.content + str(request.url)
    assert not _holds(blob, PLANTED)
    assert _holds("control " + PLANTED, PLANTED)


@pytest.mark.asyncio
async def test_a_global_call_and_a_refused_key_do_not_leak(monkeypatch) -> None:
    seen: list[httpx.Request] = []
    _stub_async(monkeypatch, 401, {"error": {"message": "Expected OAuth 2 access token"}}, seen)
    lines, handler = _logs()
    try:
        client = build_client("vertex_key", LLMConfig(model="gemini-3.8-flash", api_key=PLANTED), {
            "preset": "vertex_key", "project_id": PROJECT, "api_key": PLANTED,
        })
        with pytest.raises(LLMError) as caught:
            await client.chat([{"role": "user", "content": "hi"}])
    finally:
        logging.getLogger("kazma_core.llm_provider").removeHandler(handler)
    request = seen[0]
    assert str(request.url) == _global() + "/chat/completions"
    assert request.headers[GOOGLE_API_KEY_HEADER] == PLANTED
    assert "authorization" not in {name.lower() for name in request.headers}
    assert json.loads(request.content)["model"] == "google/gemini-3.8-flash"
    said = str(caught.value)
    blob = said + "\n" + "\n".join(lines)
    assert not _holds(blob, PLANTED)
    assert _holds(PLANTED, PLANTED)


def test_the_settings_read_back_masks_the_key_and_keeps_the_project() -> None:
    shown = mask_provider_entry({
        "name": "vertex_key", "api_key": PLANTED, "project_id": PROJECT,
        "location": "global", "base_url": _global(),
        "secret_headers": {"Authorization": "Bearer " + PLANTED},
    })
    blob = json.dumps(shown)
    assert not _holds(blob, PLANTED)
    assert PROJECT in blob and "global" in blob
    # The assertion can see a leak: the unmasked row still holds the key.
    assert _holds(json.dumps({"api_key": PLANTED}), PLANTED)
    assert not _holds(mask_tokens(f"log line {PLANTED} end"), PLANTED)


def test_another_space_never_reads_the_owners_environment(monkeypatch) -> None:
    from kazma_core.providers import vertex_key_from_environment
    from kazma_core.spaces.scope import OWNER_SPACE_ID, NoSpaceBound, as_if_enforced, bind_scope

    monkeypatch.setenv("VERTEX_LOCATION", "europe-west1")
    with as_if_enforced(), bind_scope("other-space", "someone"):
        assert vertex_key_from_environment() == ("", "", "")
    with as_if_enforced(), bind_scope(OWNER_SPACE_ID, "owner"):
        assert vertex_key_from_environment() == (PLANTED, PROJECT, "europe-west1")
    with as_if_enforced(), pytest.raises(NoSpaceBound):
        vertex_key_from_environment()
    assert vertex_key_from_environment() == (PLANTED, PROJECT, "europe-west1")


def test_the_provider_check_says_401_402_and_403_in_both_languages() -> None:
    from kazma_core.provider_check import _check_error
    from kazma_ui.i18n import t

    expected = {
        401: ("key_refused", "The provider refused the key (HTTP 401)."),
        402: ("no_credit", "This key has no credit left. Kazma does not try Google AI Studio instead (HTTP 402)."),
        403: ("forbidden", "The provider refused permission for this key (HTTP 403)."),
    }
    for status, (code, english) in expected.items():
        request = httpx.Request("POST", _global() + "/chat/completions")
        response = httpx.Response(status, request=request, json={"error": {"message": "no"}})
        try:
            raise LLMError(f"LLM call failed (HTTP {status})") from httpx.HTTPStatusError(
                "refused", request=request, response=response,
            )
        except LLMError as exc:
            got_code, sentence = _check_error(exc)
        assert got_code == code
        assert sentence == english
        assert t(f"settings.provider_check.{code}", "en") == english
        arabic = t(f"settings.provider_check.{code}", "ar")
        assert arabic and arabic != english
        assert f"HTTP {status}" in arabic
        assert not _holds(english + arabic, PLANTED)


@pytest.mark.asyncio
async def test_the_check_reports_no_credit_from_a_stubbed_402(monkeypatch) -> None:
    from kazma_core.provider_check import check_model
    from kazma_ui.i18n import t

    seen: list[httpx.Request] = []
    _stub_async(monkeypatch, 402, {"error": {"message": "empty prepaid balance"}}, seen)
    monkeypatch.setattr("kazma_core.provider_check.known_price", lambda *_a, **_k: None)
    result = await check_model({
        "name": "vertex_key", "preset": "vertex_key", "project_id": PROJECT,
        "location": "global", "api_key": PLANTED,
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
    }, "gemini-3.1-flash-lite")
    assert result["ok"] is False
    assert result["error_code"] == "no_credit"
    assert result["error"] == t("settings.provider_check.no_credit", "en")
    assert t("settings.provider_check.no_credit", "ar") != result["error"]
    assert "generativelanguage" not in str(seen[0].url)
    assert seen[0].headers[GOOGLE_API_KEY_HEADER] == PLANTED
    assert "authorization" not in {name.lower() for name in seen[0].headers}
    assert not _holds(result["error"], PLANTED)


@pytest.mark.asyncio
async def test_discovery_uses_the_built_in_list_and_does_not_call_http(monkeypatch) -> None:
    from kazma_core.model_registry import ModelRegistry

    def forbidden(*_a, **_k):
        raise AssertionError("discovery called HTTP")

    monkeypatch.setattr("kazma_core.model_registry.httpx.AsyncClient", forbidden)
    monkeypatch.setattr("kazma_core.llm_provider.httpx.AsyncClient", forbidden)
    registry = ModelRegistry.__new__(ModelRegistry)
    registry._discovered_models = {}
    registry._pending_details = {}
    found = await registry.discover("vertex_key", {
        "name": "vertex_key", "preset": "vertex_key", "api_key": PLANTED,
        "base_url": "https://generativelanguage.googleapis.com/v1beta/models",
    })
    assert found.ok and found.source == "built_in"
    assert "google/gemini-3.1-flash-lite" in found.models
    assert "google/gemini-3.8-flash" in found.models
    assert all(not item.startswith("google/google/") for item in found.models)


def test_the_bench_client_sends_the_google_header_and_bearer_does_not(monkeypatch) -> None:
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import longmemeval_bench as bench

    monkeypatch.setenv("VERTEX_LOCATION", "europe-west1")
    endpoint = bench.open_endpoint(provider="vertex-key", model="gemini-3.1-flash-lite")
    assert endpoint is not None
    assert endpoint.base_url == _regional("europe-west1")
    assert endpoint.model == "google/gemini-3.1-flash-lite"
    assert endpoint.headers[GOOGLE_API_KEY_HEADER] == PLANTED
    assert "authorization" not in {name.lower() for name in endpoint.headers}

    def post(chat: bench.Chat) -> httpx.Request:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json=_OK)

        chat.client = httpx.Client(transport=httpx.MockTransport(handler))
        text, usage = chat.ask("hi", max_tokens=8)
        assert text == "ok-answer" and "error" not in usage
        return seen[0]

    vertex = bench.Chat(
        model="gemini-3.1-flash-lite", base_url=endpoint.base_url, key=endpoint.key,
        headers=endpoint.headers,
    )
    sent = post(vertex)
    assert sent.headers[GOOGLE_API_KEY_HEADER] == PLANTED
    assert "authorization" not in {name.lower() for name in sent.headers}
    assert json.loads(sent.content)["model"] == "google/gemini-3.1-flash-lite"
    assert str(sent.url) == _regional("europe-west1") + "/chat/completions"

    again = bench.Chat(
        model="google/gemini-3.1-flash-lite", base_url=endpoint.base_url, key=endpoint.key,
        headers=endpoint.headers,
    )
    assert json.loads(post(again).content)["model"] == "google/gemini-3.1-flash-lite"

    # The old client: headers left unset is Bearer, which Vertex refuses.
    bearer = bench.Chat(model="gemini-3.1-flash-lite", base_url="https://api.example.com/v1", key=PLANTED)
    wrong = post(bearer)
    assert wrong.headers["authorization"] == f"Bearer {PLANTED}"
    assert GOOGLE_API_KEY_HEADER not in wrong.headers
    assert json.loads(wrong.content)["model"] == "gemini-3.1-flash-lite"


def test_a_missing_vertex_key_does_not_start_the_bench(monkeypatch, capsys) -> None:
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import longmemeval_bench as bench

    monkeypatch.delenv("VERTEX_API_KEY")
    assert bench.open_endpoint(provider="vertex-key", model="gemini-3.1-flash-lite") is None
    assert "set VERTEX_API_KEY" in capsys.readouterr().err
    monkeypatch.setenv("VERTEX_API_KEY", PLANTED)
    monkeypatch.delenv("VERTEX_PROJECT_ID")
    monkeypatch.delenv("VERTEX_LOCATION")
    assert bench.open_endpoint(provider="vertex-key", base_url="https://should-not-be-used.example/v1") is None
    assert "set VERTEX_PROJECT_ID" in capsys.readouterr().err
    assert bench.open_endpoint(provider="", base_url="", key_env="DASHSCOPE_API_KEY") is None
    assert "set DASHSCOPE_API_KEY" in capsys.readouterr().err


def test_the_google_header_is_declared_once() -> None:
    """One product file spells the header. A second file is the control."""
    roots = [ROOT / "kazma-core", ROOT / "kazma-ui", ROOT / "scripts"]
    found = sorted(
        path.relative_to(ROOT).as_posix()
        for root in roots for path in root.rglob("*.py")
        if HEADER_LITERAL in path.read_text(encoding="utf-8")
    )
    assert found == ["kazma-core/kazma_core/providers.py"]


def test_a_second_spelling_outside_the_declaration_is_caught(tmp_path) -> None:
    copy = tmp_path / "second.py"
    copy.write_text(f'headers["{HEADER_LITERAL}"] = key\n', encoding="utf-8")
    clean = tmp_path / "uses_the_constant.py"
    clean.write_text("headers[GOOGLE_API_KEY_HEADER] = key\n", encoding="utf-8")
    assert [path for path in (copy, clean) if HEADER_LITERAL in path.read_text(encoding="utf-8")] == [copy]


def test_apply_auth_headers_is_the_one_builder() -> None:
    needle = "apply_auth_headers("
    roots = [ROOT / "kazma-core", ROOT / "kazma-ui", ROOT / "scripts"]
    callers = sorted(
        path.relative_to(ROOT).as_posix()
        for root in roots for path in root.rglob("*.py")
        if path.name != "providers.py" and needle in path.read_text(encoding="utf-8")
    )
    assert callers == [
        "kazma-core/kazma_core/llm_provider.py",
        "kazma-core/kazma_core/model_registry.py",
        "scripts/longmemeval_bench.py",
    ]
    sent = apply_auth_headers({"Authorization": "Bearer leftover", "X-Trace": "1"}, GOOGLE_API_KEY_HEADER, PLANTED)
    assert sent[GOOGLE_API_KEY_HEADER] == PLANTED
    assert "Authorization" not in sent and sent["X-Trace"] == "1"
    bearer = apply_auth_headers({}, "", PLANTED)
    assert bearer["Authorization"] == f"Bearer {PLANTED}"
    assert GOOGLE_API_KEY_HEADER not in bearer


def test_the_settings_form_asks_for_the_key_the_project_and_the_location() -> None:
    page = (ROOT / "kazma-ui" / "kazma_ui" / "templates" / "settings.html").read_text(encoding="utf-8")
    setup = (ROOT / "kazma-ui" / "kazma_ui" / "templates" / "components" / "provider_setup.html").read_text(encoding="utf-8")
    assert 'id="vertex-key-api-key"' in page
    assert 'id="vertex-key-project"' in page
    assert 'id="vertex-key-location"' in page
    assert "settings.hub.vertex_key_hint" in page and "settings.hub.vertex_key_hint" in setup
    assert "settings.setup.field_project_id" in page
    assert "settings.setup.field_location" in page
    hub = (ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "settings_hub.js").read_text(encoding="utf-8")
    guide = (ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "settings_provider_setup.js").read_text(encoding="utf-8")
    assert "form === 'vertex_key' ? 'global'" in hub
    assert "form !== 'vertex_key'" in hub
    assert "preset.form === 'vertex_key'" in guide
