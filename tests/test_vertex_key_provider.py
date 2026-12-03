"""Google Agent Platform (API key): one header, a built address, no AI Studio.

The key in these tests is planted. Nothing here reads a ``.env`` or the
network. The process environment's ``VERTEX_*`` values are replaced before
each test, so a real key is never the one a failure would print.
"""

from __future__ import annotations

import json
import logging
import subprocess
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


def _logs_see_a_planted_line(lines: list[str], handler: logging.Handler) -> bool:
    """The negative control of a "no key in the logs" assertion: a line that
    does carry the key, written through the same logger while the same
    handler listens, is seen. Without it a capture that heard nothing
    would pass every leak check."""
    logger = logging.getLogger("kazma_core.llm_provider")
    logger.addHandler(handler)
    try:
        logger.warning("planted control %s", PLANTED)
    finally:
        logger.removeHandler(handler)
    return _holds("\n".join(lines), PLANTED)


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
    assert _logs_see_a_planted_line(lines, handler)


@pytest.mark.asyncio
async def test_a_global_call_and_a_refused_key_do_not_leak(monkeypatch) -> None:
    seen: list[httpx.Request] = []
    refused = {"error": {"message": "Expected OAuth 2 access token"}}
    _stub_async(monkeypatch, 401, refused, seen)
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
    # Controls: the key was on the refused call, and the logs were heard.
    assert _holds(request.headers[GOOGLE_API_KEY_HEADER], PLANTED)
    assert _logs_see_a_planted_line(lines, handler)


def test_the_settings_read_back_masks_the_key_and_keeps_the_project() -> None:
    row = {
        "name": "vertex_key", "api_key": PLANTED, "project_id": PROJECT,
        "location": "global", "base_url": _global(),
        "secret_headers": {"Authorization": "Bearer " + PLANTED},
    }
    shown = mask_provider_entry(dict(row))
    blob = json.dumps(shown)
    assert not _holds(blob, PLANTED)
    assert PROJECT in blob and "global" in blob
    # Control: the row the mask was given held the key in two places.
    assert json.dumps(row).count(PLANTED) == 2
    line = f"log line {PLANTED} end"
    assert not _holds(mask_tokens(line), PLANTED)
    assert _holds(line, PLANTED)


def test_another_space_never_reads_the_owners_environment(monkeypatch) -> None:
    from kazma_core.providers import vertex_key_from_environment
    from kazma_core.spaces.scope import OWNER_SPACE_ID, NoSpaceBound, as_if_enforced, bind_scope

    monkeypatch.setenv("VERTEX_LOCATION", "europe-west1")
    with as_if_enforced(), bind_scope("other-space", "someone"):
        assert vertex_key_from_environment() == ("", "", "")
    with as_if_enforced(), bind_scope(OWNER_SPACE_ID, "owner"):
        assert vertex_key_from_environment() == (PLANTED, PROJECT, "europe-west1")
    # Bound to no space while Spaces is enforced (a loop over every
    # provider, a sweep): nothing is read, and nothing is refused.
    with as_if_enforced():
        assert vertex_key_from_environment() == ("", "", "")
    # Control: the owners_environment read under it does refuse there.
    from kazma_core.spaces.connected_accounts import owners_environment

    with as_if_enforced(), pytest.raises(NoSpaceBound):
        owners_environment("VERTEX_API_KEY")
    assert vertex_key_from_environment() == (PLANTED, PROJECT, "europe-west1")


def test_another_provider_keeps_the_generic_check_words() -> None:
    """The Agent Platform sentences are not every provider's. A 402 elsewhere
    stays no_credit: that row is the control."""
    from kazma_core.provider_check import _check_error
    from kazma_ui.i18n import t

    body = {"error": {"message": "prepayment credits depleted " + PLANTED}}
    request = httpx.Request("POST", "https://api.example/v1/chat/completions")
    response = httpx.Response(402, request=request, json=body)
    try:
        raise LLMError("LLM call failed (HTTP 402): " + json.dumps(body)) from httpx.HTTPStatusError(
            "refused", request=request, response=response,
        )
    except LLMError as exc:
        code, sentence = _check_error(exc, {"name": "deepseek", "preset": "deepseek"})
    assert code == "no_credit"
    assert sentence == t("settings.provider_check.no_credit", "en")
    assert not _holds(sentence, PLANTED)
    assert _holds(json.dumps(body), PLANTED)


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


_SCANNED = ("kazma-core", "kazma-ui", "kazma-gateway", "kazma-cli", "scripts")


def _listed_python() -> list[Path]:
    """The repository's Python files under :data:`_SCANNED`, as git lists them
    (tracked and staged): never a folder walk, which reads a nested worktree."""
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", *_SCANNED],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout
    return [ROOT / line for line in out.splitlines() if line.endswith(".py") and (ROOT / line).is_file()]


def _spelling(paths: list[Path], needle: str, root: Path = ROOT) -> list[str]:
    """The files among *paths* whose text holds *needle*, relative to *root*."""
    return sorted(
        path.relative_to(root).as_posix()
        for path in paths if needle in path.read_text(encoding="utf-8", errors="replace")
    )


def test_the_google_header_is_declared_once() -> None:
    """One product file spells the header; every other uses the constant."""
    assert _spelling(_listed_python(), HEADER_LITERAL) == ["kazma-core/kazma_core/providers.py"]


def test_a_second_spelling_outside_the_declaration_is_caught(tmp_path) -> None:
    """The scanner the gate runs finds a planted second spelling."""
    copy = tmp_path / "second.py"
    copy.write_text(f'headers["{HEADER_LITERAL}"] = key\n', encoding="utf-8")
    clean = tmp_path / "uses_the_constant.py"
    clean.write_text("headers[GOOGLE_API_KEY_HEADER] = key\n", encoding="utf-8")
    assert _spelling([copy, clean], HEADER_LITERAL, tmp_path) == ["second.py"]


_AUTH_BUILDERS = [
    "kazma-core/kazma_core/llm_provider.py",
    "kazma-core/kazma_core/model_registry.py",
    "scripts/longmemeval_bench.py",
]


def test_apply_auth_headers_is_the_one_builder(tmp_path) -> None:
    needle = "apply_auth_headers("
    callers = [p for p in _spelling(_listed_python(), needle) if not p.endswith("/providers.py")]
    assert callers == _AUTH_BUILDERS
    # Control: the same scan sees a planted caller.
    planted = tmp_path / "planted.py"
    planted.write_text("apply_auth_headers(headers, scheme, key)\n", encoding="utf-8")
    assert _spelling([planted], needle, tmp_path) == ["planted.py"]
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
    guide_html = (
        ROOT / "kazma-ui" / "kazma_ui" / "templates" / "components" / "vertex_key_guide.html"
    ).read_text(encoding="utf-8")
    assert '{% include "components/vertex_key_guide.html" %}' in page
    assert '{% include "components/vertex_key_guide.html" %}' in setup
    assert "google-cloud-credits" in guide_html
    assert "console.cloud.google.com/apis/library/aiplatform.googleapis.com" in guide_html
    assert "console.cloud.google.com/apis/credentials" in guide_html
    assert "openAgentPlatformForm" in guide
    assert "studio_use_agent" in page and "studio_use_agent" in setup
    assert "settings.hub.open_agent_platform" in page and "settings.hub.open_agent_platform" in setup


_GUIDE_KEYS = (
    "settings.hub.vertex_guide_1",
    "settings.hub.vertex_guide_2",
    "settings.hub.vertex_guide_3",
    "settings.hub.vertex_guide_4",
    "settings.hub.vertex_guide_header",
    "settings.hub.vertex_guide_studio",
    "settings.hub.vertex_guide_docs",
)
MEMBER = "AQ." + "membr" + "Zz9q" * 6
INSTALL_KEY = "AQ." + "instl" + "Qq1w" * 6
SPACE_PROJECT = "space-proj-1"
STUDIO = "AIza" + "Plant" + "Studio9"


def _quiet_retries(monkeypatch) -> None:
    async def _no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("kazma_core.llm_provider.asyncio.sleep", _no_sleep)


def _stub_status(monkeypatch, status: int, body: dict, seen: list) -> None:
    """HTTP stub for the check. Status 0 raises before an answer."""
    real = httpx.AsyncClient

    def factory(**kwargs):
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if status == 0:
                raise httpx.ConnectError(PLANTED)
            return httpx.Response(status, json=body)

        kwargs = dict(kwargs)
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(**kwargs)

    monkeypatch.setattr("kazma_core.llm_provider.httpx.AsyncClient", factory)
    monkeypatch.setattr("kazma_core.google_llm.httpx.AsyncClient", factory)


def _failure_body(status: int, reason: str) -> dict:
    message = "prepayment credits depleted " + PLANTED if status == 402 else PLANTED
    error: dict[str, str] = {"message": message}
    if reason:
        error["status"] = reason
    return {"error": error}


_CHECK_CASES = [
    (401, "", "agent_key_refused", False),
    (402, "", "agent_prepaid", False),
    (403, "PERMISSION_DENIED", "agent_api_off", True),
    (400, "SERVICE_DISABLED", "agent_api_off", True),
    # At global a 404 is a model Google does not serve there (a region's
    # 404 is tried at global once: tests/test_vertex_key_models.py).
    (404, "", "agent_model_unknown", False),
    (429, "", "agent_quota", False),
    (0, "", "agent_unreachable", False),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "reason", "code", "names_project"), _CHECK_CASES)
async def test_the_agent_platform_check_says_the_next_step(monkeypatch, status, reason, code, names_project) -> None:
    from kazma_core.provider_check import check_model
    from kazma_ui.i18n import t

    body = _failure_body(status, reason)
    seen: list[httpx.Request] = []
    _stub_status(monkeypatch, status, body, seen)
    _quiet_retries(monkeypatch)
    monkeypatch.setattr("kazma_core.provider_check.known_price", lambda *_a, **_k: None)
    result = await check_model({
        "name": "vertex_key", "preset": "vertex_key", "project_id": PROJECT,
        "location": "global", "api_key": PLANTED,
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
    }, "gemini-3.1-flash-lite")
    assert result["ok"] is False
    assert result["error_code"] == code
    filled = {"project": result.get("project") or "", "model": result.get("model") or "",
              "location": result.get("location") or ""}
    english = t(f"settings.provider_check.{code}", "en", **filled)
    arabic = t(f"settings.provider_check.{code}", "ar", **filled)
    assert result["error"] == english
    assert arabic and arabic != english
    if names_project:
        assert result["project"] == PROJECT
        assert PROJECT in english and PROJECT in arabic
    if code == "agent_unreachable":
        assert result["reachable"] is False
    blob = english + arabic + str(result.get("message") or "")
    assert not _holds(blob, PLANTED)
    # Control: what Google answered (or the error raised) held the key.
    assert _holds(json.dumps(body), PLANTED)
    assert seen, "the check made no call"
    assert "generativelanguage" not in str(seen[0].url)
    assert seen[0].headers[GOOGLE_API_KEY_HEADER] == PLANTED
    assert "authorization" not in {name.lower() for name in seen[0].headers}


@pytest.mark.asyncio
async def test_a_successful_check_says_the_model_answered(monkeypatch) -> None:
    from kazma_core.provider_check import check_model
    from kazma_ui.i18n import t

    seen: list[httpx.Request] = []
    _stub_async(monkeypatch, 200, _OK, seen)
    monkeypatch.setattr("kazma_core.provider_check.known_price", lambda *_a, **_k: None)
    result = await check_model({
        "name": "vertex_key", "preset": "vertex_key", "project_id": PROJECT,
        "location": "global", "api_key": PLANTED,
    }, "gemini-3.1-flash-lite")
    shown = "google/gemini-3.1-flash-lite"
    assert result["ok"] is True
    assert result["message_code"] == "agent_connected"
    assert result["model"] == shown
    assert result["message"] == t("settings.provider_check.agent_connected", "en", model=shown)
    arabic = t("settings.provider_check.agent_connected", "ar", model=shown)
    assert arabic != result["message"] and shown in arabic
    assert not _holds(result["message"] + arabic, PLANTED)
    # Control: the key was on the call the sentence describes.
    assert _holds(seen[0].headers[GOOGLE_API_KEY_HEADER], PLANTED)


@pytest.mark.asyncio
async def test_an_ai_studio_402_points_at_the_agent_platform_form(monkeypatch) -> None:
    from kazma_core.provider_check import check_model
    from kazma_ui.i18n import t

    body = {"error": {"message": "prepayment credits depleted " + STUDIO}}
    seen: list[httpx.Request] = []
    _stub_status(monkeypatch, 402, body, seen)
    _quiet_retries(monkeypatch)
    monkeypatch.setattr("kazma_core.provider_check.known_price", lambda *_a, **_k: None)
    result = await check_model({
        "name": "google", "preset": "google", "google_mode": "ai_studio",
        "api_key": STUDIO,
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
    }, "gemini-2.5-flash")
    assert result["error_code"] == "studio_use_agent"
    assert result["error"] == t("settings.provider_check.studio_use_agent", "en")
    arabic = t("settings.provider_check.studio_use_agent", "ar")
    assert arabic != result["error"]
    assert "Agent Platform" in result["error"] and "Agent Platform" in arabic
    assert "Cloud" in result["error"]
    assert not _holds(result["error"] + arabic, STUDIO)
    assert _holds(json.dumps(body), STUDIO)
    assert "generativelanguage" in str(seen[0].url)
    page = (ROOT / "kazma-ui" / "kazma_ui" / "templates" / "settings.html").read_text(encoding="utf-8")
    setup_js = (ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "settings_provider_setup.js").read_text(encoding="utf-8")
    assert "openAgentPlatformForm()" in page
    assert "chooseSetupProvider('vertex_key')" in setup_js


def test_a_row_is_filled_from_its_own_fields_and_the_call_from_the_owners_space() -> None:
    from kazma_core.providers import prepare_vertex_key_entry, vertex_key_call
    from kazma_core.spaces.scope import OWNER_SPACE_ID, as_if_enforced, bind_scope

    blank = {"preset": "vertex_key", "api_key": "", "project_id": "", "location": ""}
    with as_if_enforced(), bind_scope(OWNER_SPACE_ID, "owner"):
        prepare_vertex_key_entry(blank)
        owners = vertex_key_call(blank)
    # The row keeps what was typed: nothing of VERTEX_*, even in the owner's space.
    assert blank == {"preset": "vertex_key", "api_key": "", "project_id": "", "location": "global",
                     "base_url": ""}
    # The owner's call is filled from it, and says so.
    assert owners.api_key == PLANTED and owners.project_id == PROJECT
    assert owners.base_url == _global()
    assert owners.from_environment == ("api_key", "project_id") and owners.environment_print
    with as_if_enforced(), bind_scope("other-space", "member01"):
        members = vertex_key_call(blank)
    assert (members.api_key, members.project_id, members.base_url) == ("", "", "")
    assert members.from_environment == () and members.environment_print == ""
    # A row that holds its own key and project reads nothing.
    own = {"preset": "vertex_key", "api_key": INSTALL_KEY, "project_id": SPACE_PROJECT, "location": "global"}
    with as_if_enforced(), bind_scope(OWNER_SPACE_ID, "owner"):
        call = vertex_key_call(own)
    assert (call.api_key, call.project_id, call.from_environment) == (INSTALL_KEY, SPACE_PROJECT, ())
    assert not _holds(json.dumps(blank) + json.dumps(own), PLANTED)
    assert _holds(owners.api_key, PLANTED)


def test_a_member_cannot_bring_an_agent_platform_key_yet() -> None:
    """Only the key would be kept, and the row's project is the install's:
    a member's key would be sent to the owner's project. Not offered."""
    from kazma_core.spaces.own_keys import _takes_own_key

    assert _takes_own_key({"name": "vertex_key", "preset": "vertex_key", "base_url": _global()}) is False
    assert _takes_own_key({"name": "work", "preset": "vertex_key", "base_url": _global()}) is False
    # Control: a plain Bearer provider is offered.
    assert _takes_own_key({"name": "deepseek", "preset": "deepseek",
                           "base_url": "https://api.deepseek.com/v1"}) is True


def test_the_guide_matches_the_docs_in_both_languages() -> None:
    import json

    from kazma_ui.i18n import t

    english_page = (ROOT / "docs" / "docs" / "guide" / "google-cloud-credits.md").read_text(encoding="utf-8")
    arabic_page = (ROOT / "docs" / "docs" / "guide" / "google-cloud-credits-ar.md").read_text(encoding="utf-8")
    guide_html = (
        ROOT / "kazma-ui" / "kazma_ui" / "templates" / "components" / "vertex_key_guide.html"
    ).read_text(encoding="utf-8")
    for key in _GUIDE_KEYS:
        english = t(key, "en")
        arabic = t(key, "ar")
        assert english and arabic and english != arabic
        assert english in english_page
        assert arabic in arabic_page
        assert key in guide_html
    pages = json.loads((ROOT / "docs" / "website-pages.json").read_text(encoding="utf-8"))
    by_source = {item["source"]: item for item in pages["pages"]}
    assert by_source["docs/docs/guide/google-cloud-credits.md"]["site"] == "google-cloud-credits"
    arabic_entry = by_source["docs/docs/guide/google-cloud-credits-ar.md"]
    assert arabic_entry["site"] is None and arabic_entry["why"]
    sidebars = (ROOT / "docs" / "sidebars.js").read_text(encoding="utf-8")
    assert "guide/google-cloud-credits" in sidebars
    assert "guide/google-cloud-credits-ar" in sidebars
    assert not _holds(english_page + arabic_page + guide_html, PLANTED)
    # Control: the pages read are the guide's (they name Google's header).
    assert _holds(english_page, HEADER_LITERAL) and _holds(arabic_page, HEADER_LITERAL)
