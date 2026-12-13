<!-- AGENTS.md, piece 01-provider-model-resolution. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
## Critical Subsystems (READ BEFORE MODIFYING)

### 1. Provider/Model Resolution (`kazma-core/kazma_core/model_registry.py`)

- Correct mismatched providers, announce keyless provider substitutions and respect install key scope (§38) (`get_client(model)`).
- Switch provider and model together through `find_provider_for_model()` (`set_active_model`).
- Select by `api_style` from `providers.capabilities`. Register native Google, Anthropic, Azure and Bedrock protocols in `provider_adapters._ADAPTERS` (`provider_adapters.build_client`).
- Default to OpenAI format. Send Bearer authorization or `x-goog-api-key` exclusively as declared (`providers.apply_auth_headers`).
- Build the compatible endpoint from project and location. Never fall back to AI Studio or share owner-only `VERTEX_*` overrides or clients (`vertex_key_call`).
- Report `last_model`, then pin, chat model or work default alongside the install default in tools, commands, prompts and notes (`runtime/running_model.py`).
- Resolve tool calls through `live_llm.turn_registry_client` as the tenant, preferring the pin then answering model. Never construct clients from profiles (`running_model.running_client`).
- Use the client's own model through `resilient_chat` for mail, research and translation, enforcing daily limits and accounting (`tests/test_email_analysis_model.py`).
- Apply personal defaults in `get_client(None)` and `resolve_live_client` under Spaces (`spaces.person_models.model_for_work`).
- Before every provider chat or stream enforce model access and delegate the entire call to the personal-key client when present (`_person_call`).

