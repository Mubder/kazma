<!-- AGENTS.md, piece 01-provider-model-resolution. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
## Critical Subsystems (READ BEFORE MODIFYING)

### 1. Provider/Model Resolution (`kazma-core/kazma_core/model_registry.py`)
- `get_client(model)` auto-corrects provider/model mismatches at runtime
- `set_active_model()` switches BOTH model AND provider via `find_provider_for_model()`
- Never change one without the other or the LLM call goes to the wrong API endpoint
- **The client class comes from the provider's declared `api_style`**
  (`kazma_core/provider_adapters.py`, `build_client`, the one constructor
  every `ModelRegistry` path calls): `google`→`GeminiProvider`, `anthropic`→
  `AnthropicProvider`, `azure`→`AzureProvider`, `bedrock`→`BedrockProvider`,
  else (`openai`) the generic `LLMProvider`; a provider's style is in
  `providers.capabilities`. The generic client sends the header the preset
  declares (`providers.apply_auth_headers`, the one copy): Bearer is
  `Authorization: Bearer`, and `x-goog-api-key` is that header with no
  `Authorization` at all. A different wire format still needs a class and a
  row in `provider_adapters._ADAPTERS`: Anthropic-native (`/messages`),
  Azure (`api-key` header + `api-version`), Bedrock (SigV4). Google Agent
  Platform (`vertex_key`, added 2026-12-01) stays `api_style` openai; only
  the header and the address (built from the project and the location)
  differ. It never falls back to Google AI Studio. The owner's `VERTEX_*`
  fills a row's blanks at call time only, in the owner's space only, and a
  client built with it is the owner's alone (§61).
- A provider with no usable key is replaced by one that has a key in
  `get_client()` — and that is announced, never silent; provider keys are
  install-scoped so it does not happen for a key that is there. Both in §38.
- **Which model a turn runs on is one answer**
  (`kazma_core/runtime/running_model.py`, 2026-12-03): the model that
  answered the turn's latest call (the tool worker binds the state's
  `last_model`, the name the reply's footer shows), else the turn's pin,
  else the chat's own `/model`, else `model_for_work`'s default -- with the
  install's default beside it. Live 2026-12-02 a chat on a local Ollama
  model was told "deepseek-flash" by `context_info`, which read the active
  profile. Every tool, chat command, base prompt and note that tells a turn
  its model asks it. Gate: `tests/test_running_model.py` (the real tool
  worker and the chat apps' commands with a chat on one model and an
  install on another; every reader of the install's model in the
  turn-facing code declared; a planted tool and the old readers as
  controls).
- **A tool's own model call asks `running_model.running_client()`**
  (2026-12-03): mail analysis, research's planner, gap critic and
  synthesis, the Arabic translation. It asks the chat's own decision,
  `live_llm.turn_registry_client` (the one `resolve_live_client` asks): the
  turn's pin, then the model that answered (a swarm worker's own), all
  through `model_for_work`, the client built as the turn's tenant. Never a
  client of its own, never one from `get_active_profile()` (its key is
  masked, `***`), and never `get_client()` of a name decided apart from
  the chat's: a member allowed `openai:gpt-4o` whose provider answers
  `gpt-4o-2024-08-06` would be refused. The call asks for the client's own
  model and goes through `resilient_chat` (the daily limit, the ledger).
  Gates: `tests/test_email_analysis_model.py`,
  `tests/test_model_input_fenced_and_keyed.py` (no client from a profile's
  key, no `LLMConfig` outside the client layer).
- **Where Spaces is enforced, a model is also the person's** (S2-03, §70):
  `get_client(None)` and `resolve_live_client` give work for a person their
  own model (`spaces.person_models.model_for_work`), and every provider
  class's `chat`/`chat_stream` asks `_person_call` first: it refuses a model
  the person may not use (`_refuse_a_model_not_allowed`) and returns the
  client carrying the person's own key, when they keep one (S2-04), to
  which the method hands the whole call. A new provider class does the
  same (or hands the call to `super()`).

