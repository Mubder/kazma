"""Shared Pydantic models for the Kazma WebUI API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

__all__ = [
    "AgentConfigUpdate",
    "AppearanceUpdate",
    "APITokenCreate",
    "ChatEvent",
    "ChatMessage",
    "ChatRequest",
    "ConnectorTestResponse",
    "ConnectorUpdateRequest",
    "ContextSettingsUpdate",
    "DashboardMetrics",
    "MaskedSecretResponse",
    "MCPServerAddRequest",
    "MCPServerTestRequest",
    "MCPServerToggleRequest",
    "ModelCompareRequest",
    "ModelDefaultUpdate",
    "ModelProfileUpdateRequest",
    "ModelTestRequest",
    "PasswordChange",
    "ProviderTestResponse",
    "ProviderToggleRequest",
    "ProviderUpdateRequest",
    "SafetySettingsUpdate",
    "SettingsUpdate",
    "ShortcutUpdate",
    "SkillConfigUpdate",
    "SkillInstallRequest",
    "SkillToggleRequest",
    "ToolTestRequest",
    "ToolToggleRequest",
    "VoiceSettingsUpdate",
]

# ── Chat ──────────────────────────────────────────────────────────────


class ChatMessage(BaseModel):
    """A single chat message."""

    role: str = Field(..., description="user | assistant | system | tool")
    content: str = ""
    timestamp: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)

class ChatRequest(BaseModel):
    """Incoming chat message from the WebSocket."""

    type: str = "message"
    content: str = ""
    session_id: str = ""


class ChatEvent(BaseModel):
    """Outgoing event over WebSocket."""

    type: str  # thinking | token | tool_call | tool_result | done | error
    content: str = ""
    name: str = ""
    args: dict[str, Any] = Field(default_factory=dict)
    result: str = ""
    message_id: str = ""
    cost: float = 0.0
    tokens: int = 0


# ── Settings (legacy) ─────────────────────────────────────────────────


class SettingsUpdate(BaseModel):
    """A single settings update."""

    key: str
    value: Any
    category: str = "general"


class _ModelDetailsChange(BaseModel):
    """One Model details row's changed fields: each a value, or None to
    clear it (kazma_core.model_details.apply_row_changes)."""

    provider: str = Field(min_length=1, max_length=200)
    model: str = Field(min_length=1, max_length=400)
    values: dict[str, Any]


class ModelDetailsChanges(BaseModel):
    """The rows a Model details save changed (PUT /api/settings/model-details)."""

    changes: list[_ModelDetailsChange] = Field(min_length=1, max_length=500)


class ModelTestRequest(BaseModel):
    """Request to test a model connection."""

    base_url: str
    api_key: str = ""
    model: str


class MCPServerTestRequest(BaseModel):
    """Request to test an MCP server connection."""

    name: str
    transport: str = "stdio"
    command: list[str] = Field(default_factory=list)
    url: str = ""
    env: dict[str, str] = Field(default_factory=dict)
    working_dir: str | None = None
    auth: dict[str, str] = Field(default_factory=dict)
    trust: Literal["trusted", "approval_required", "sandboxed"] = "approval_required"


# ── Skills ────────────────────────────────────────────────────────────


class SkillInstallRequest(BaseModel):
    """Request to install a skill from the hub."""

    skill_id: str


class SkillToggleRequest(BaseModel):
    """Request to enable/disable a skill."""

    skill_id: str
    enabled: bool


# ── MCP ───────────────────────────────────────────────────────────────


class MCPServerAddRequest(BaseModel):
    """Request to add an MCP server."""

    name: str
    transport: str = "stdio"
    command: list[str] = Field(default_factory=list)
    url: str = ""
    env: dict[str, str] = Field(default_factory=dict)
    working_dir: str | None = None
    # Auth: {"type": "bearer", "token": "..."} or {"type": "header", "name": "...", "value": "..."}
    auth: dict[str, str] = Field(default_factory=dict)
    # Trust level: "trusted" | "approval_required" | "sandboxed"
    trust: Literal["trusted", "approval_required", "sandboxed"] = "approval_required"


class MCPServerToggleRequest(BaseModel):
    """Toggle an MCP server enabled/disabled."""

    enabled: bool


# ── Dashboard ─────────────────────────────────────────────────────────


class DashboardMetrics(BaseModel):
    """Real-time dashboard metrics."""

    cost_current: float = 0.0
    cost_max: float = 0.50
    cost_headroom: float = 0.50
    breaker_status: str = "OK"
    breaker_color: str = "green"
    cost_color: str = "green"
    silence_info: str = ""
    tracing_backend: str = "console"
    active_sessions: int = 0
    mcp_servers_running: int = 0
    mcp_tools_available: int = 0


# ── Provider Models ───────────────────────────────────────────────────


# NOTE: ProviderAddRequest lived here, for POST /api/settings/providers. That
# route was a duplicate of POST /api/providers, which takes
# ProviderUpdateRequest below. Both are gone with it.


class ProviderToggleRequest(BaseModel):
    """Toggle a provider enabled/disabled."""

    enabled: bool


class ProviderUpdateRequest(BaseModel):
    """Request to add or update an LLM provider in the unified hub."""

    name: str
    #: A new provider: a name a provider that is set up has is refused (409).
    create: bool = False
    display_name: str = ""
    base_url: str = ""
    api_key: str = ""
    models: list[str] = Field(default_factory=list)
    enabled: bool = True
    google_mode: str = ""
    project_id: str = ""
    location: str = "us-central1"
    # Providers stage 2: the catalog entry it was made from, what it serves,
    # the address as typed, headers (every value a secret), Azure's API
    # version, Bedrock's region and AWS keys. Stage 4: extra keys.
    preset: str = ""
    kind: str = ""
    url_as_typed: bool = False
    headers: dict[str, str] = Field(default_factory=dict)
    api_version: str = ""
    region: str = ""
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_session_token: str = ""
    api_keys: list[dict[str, str]] | None = None


class ConnectorUpdateRequest(BaseModel):
    """Request to add or update a platform connector token."""

    name: str
    token: str = ""
    enabled: bool = True
    extras: dict[str, str] = Field(default_factory=dict)


class ProviderTestResponse(BaseModel):
    """Response from a non-destructive LLM provider health check.

    ``reachable`` and ``chat_ok`` are the two halves of the check and they are
    not the same question. A provider whose model list answers while a real
    completion 404s is reachable and not working, and the page has to be able
    to say so.

    These fields are declared here for a blunt reason: FastAPI serialises
    through this model and *drops* anything undeclared. The probe had been
    returning ``reachable``/``chat_ok`` for a while and none of it reached the
    browser, so the three-state UI could never have rendered.
    """

    success: bool
    latency_ms: int | None = None
    error: str | None = None
    #: The model list answered. Not a claim that the provider works.
    reachable: bool | None = None
    #: A real completion came back on the path the product uses.
    chat_ok: bool | None = None
    #: Round-trip of that completion, in ms.
    chat_ms: int | None = None
    #: The model the provider says it served, which need not be the one asked for.
    chat_model: str | None = None
    #: What failed, as a code the page words in its language
    #: (kazma_core.provider_check): api_key_required, key_refused, not_found,
    #: rate_limited, unreachable, empty, timeout, no_model, ...
    #: Agent Platform adds its own next steps (agent_key_refused, agent_api_off,
    #: agent_prepaid, agent_quota, agent_unreachable; a model's 404:
    #: agent_model_location, agent_model_unknown, agent_model_nowhere,
    #: agent_model_unchecked) and AI Studio's empty prepaid balance is
    #: studio_use_agent.
    error_code: str | None = None
    #: A success's code (agent_connected) and the English sentence, for the
    #: page to say in its language. ``project`` fills ``{project}``,
    #: ``location`` ``{location}`` (``chat_model`` is ``{model}``).
    message_code: str | None = None
    message: str | None = None
    project: str | None = None
    location: str | None = None
    #: An Agent Platform model's 404, checked once more at global: answered,
    #: not_found or failed. Nothing is switched by it.
    global_check: str | None = None
    #: The models the check listed when none was given to try.
    models: list[str] | None = None
    #: What the model said (a success only), and what it costs: the price per
    #: million tokens Kazma knows ({input, output, cached_input, source}), and
    #: this message's cost when it is known.
    answer: str | None = None
    #: It answered, and was still thinking when the check's own limit came.
    thinking: bool | None = None
    price: dict[str, Any] | None = None
    cost_usd: float | None = None


class ConnectorTestResponse(BaseModel):
    """Response from a platform connector health check."""

    success: bool
    bot_name: str | None = None
    error: str | None = None
    #: Each check a platform's Test made: ``{"key", "ok" (true / false /
    #: null = worth knowing), "detail"}`` -- Discord's since 2026-09-29.
    checks: list[dict[str, Any]] | None = None


class MaskedSecretResponse(BaseModel):
    """Generic masked secret representation returned by the secrets hub."""

    name: str
    type: str
    value: str
    masked: bool = True


class ModelProfileUpdateRequest(BaseModel):
    """Request to save a named model profile."""

    name: str
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    provider: str = "custom"


# ── Agent Models ──────────────────────────────────────────────────────


class AgentConfigUpdate(BaseModel):
    """Update agent configuration."""

    name: str | None = None
    language: str | None = None
    system_prompt: str | None = None
    personality: str | None = None
    # Supervisor ReAct tool-round ceiling (5–100). Default in ConfigStore: 15.
    max_iterations: int | None = Field(default=None, ge=5, le=100)


class SafetySettingsUpdate(BaseModel):
    """Update HITL safety settings."""

    hitl_enabled: bool = True
    require_approval_for: list[str] = Field(default_factory=list)
    approval_timeout: int = 300
    auto_deny_on_timeout: bool = True


class ContextSettingsUpdate(BaseModel):
    """Update context window settings."""

    max_context_tokens: int = 1_000_000  # token_counter.DEFAULT_CONTEXT_WINDOW


# ── Skill Models ──────────────────────────────────────────────────────


class SkillConfigUpdate(BaseModel):
    """Update skill-specific settings."""

    settings: dict[str, Any] = Field(default_factory=dict)


# ── Appearance Models ─────────────────────────────────────────────────


class AppearanceUpdate(BaseModel):
    """Update appearance settings."""

    theme: str | None = None
    accent_color: str | None = None
    font_size: int | None = None


# ── Shortcut Models ───────────────────────────────────────────────────


class ShortcutUpdate(BaseModel):
    """Update a keyboard shortcut."""

    action: str
    keys: str


# ── Account Models ────────────────────────────────────────────────────


class PasswordChange(BaseModel):
    """Change account password."""

    old_password: str
    new_password: str


class APITokenCreate(BaseModel):
    """Create a new API token."""

    name: str
    expires_days: int = 90


# ── Tool Models ───────────────────────────────────────────────────────


class ToolToggleRequest(BaseModel):
    """Toggle a tool enabled/disabled."""

    enabled: bool


class ToolTestRequest(BaseModel):
    """Test a tool with arguments."""

    arguments: dict[str, Any] = Field(default_factory=dict)


# ── Model Comparison ──────────────────────────────────────────────────


class ModelCompareRequest(BaseModel):
    """Compare multiple models with the same prompt."""

    prompt: str
    models: list[str]
    temperature: float = 0.7
    max_tokens: int = 256


class ModelDefaultUpdate(BaseModel):
    """Set default model for a task type."""

    task_type: str  # 'chat', 'code', 'summarize', 'translate'
    model_name: str


class VoiceSettingsUpdate(BaseModel):
    """Update Voice Subsystem settings."""

    enabled: bool = False
    # Auto voice-note replies on Telegram/Discord/Slack after a voice inbound.
    # Independent of STT: leave enabled + tts_reply=false for listen-only.
    tts_reply: bool = True
    stt_provider: str = "openai"
    stt_model: str = "default"
    stt_base_url: str = ""
    tts_provider: str = "edgetts"
    tts_voice: str = "default"
    # Per-language voices, used when tts_voice is "auto". A single voice
    # cannot serve a bilingual install: pinning one meant English replies
    # were read by an Arabic voice, letter by letter (2026-09-17).
    tts_voice_en: str = ""
    tts_voice_ar: str = ""
    # Read by /api/voice/stt since it shipped, but never settable from the
    # UI — the one field you could not configure was the credential.
    stt_api_key: str = ""
    stt_language: str = "auto"
    tts_output_format: str = "mp3"
    # Live duplex voice. Also used, also had no UI.
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
