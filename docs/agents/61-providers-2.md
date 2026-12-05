<!-- AGENTS.md, piece 61-providers-2. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 61. Providers, stages 2-4: one list, model choice, several keys (2026-11-08)

The rest of the plan in §60, done the same day.

**Stage 2: one provider list, kept as data** (`kazma_core/providers.py`).
- **The catalog is the one list.** `PROVIDER_PRESETS` is it: 35 providers
  on 2026-11-08, each with `api_style`, `auth`, `form`, `kind`, `local`,
  `default_model`, `models_endpoint` and `url_hint`. `capabilities()`,
  `DEFAULT_MODEL_FOR`, the setup guide (`_guided`, `_LOCAL`) and
  `provider_check.LOCAL_NAMES` read it. The Settings dialog reads
  `GET /api/providers/catalog`; the page's own ten presets
  (`providers.js` `PRESETS`) are gone. `vertex_key` (Google Agent
  Platform, an API key) was added 2026-12-01: OpenAI wire, the key only
  in `x-goog-api-key`, the address built from the project and the
  location (default `global`). It does not call Google AI Studio.
  The Settings form and the guide
  (`docs/docs/guide/google-cloud-credits.md`, both languages, the same
  catalog sentences) say the steps: the Cloud project whose billing
  holds the credits, Agent Platform API enabled (Google's new name for
  Vertex AI), an API key restricted to that API, then the key, the
  project id from the project picker, and the location. The check turns
  a failure into a next step (`agent_key_refused`, `agent_api_off`,
  a model's 404 (below), `agent_prepaid`, `agent_quota`,
  `agent_unreachable`) and a success says the model answered
  (`agent_connected`). An AI Studio 402 (`studio_use_agent`) points at
  this form; any other provider's 402 is `no_credit`, which names no
  Google product, and a 403 stays `key_refused`. The setup pages word a
  code they have no words of their own for from
  `settings.provider_check.<code>` (`tests/test_vertex_key_review.py`
  enumerates the codes from `provider_check`'s source).
- **The owner's `VERTEX_*` is read at call time, never stored**
  (2026-12-01 review). `prepare_vertex_key_entry` fills a row from its own
  fields only (location `global`, the built address); `vertex_key_call`
  is the one reader that fills a blank key or project from `VERTEX_API_KEY` /
  `VERTEX_PROJECT_ID`, in the owner's space alone
  (`vertex_key_from_environment`: another space and work bound to no
  space read `""` and are never refused for it). The location is always
  the row's, `global` when blank, as the save writes it;
  `VERTEX_LOCATION` is read only by the bench scripts (review of
  4aaef44d1: every row is saved or read with a location, so a fill from
  it was never reached, and the pages promised one). `build_client`,
  `_resolve_provider_config` and `credentials_problem` call it; the save,
  the setup look and the check's candidate never do. A client built with
  those values carries `_owner_environment`: the registry keeps it apart
  (`_client_slot`, invalidated by `forget_client`), and
  `LLMProvider._person_call` refuses it outside the owner's space
  (`kind="owner_environment"`), whatever cache handed it out. A project
  or location change is an address change: the stored key is asked for
  again. A location is `global` or one region (`vertex_key_location_ok`);
  `us` and `eu` are refused. Members do not bring their own Agent
  Platform key yet (§70 (8)).
- **An Agent Platform row is checked and called with a model its location
  serves** (2026-12-01: the owner's first row was at `us-central1` and its
  check tried a retired model). `AGENT_PLATFORM_MODELS` says which models
  one region serves too: the 3.x ones answer at `global` only, and
  `gemini-2.0-flash` (404 everywhere) is not listed. Discovery lists
  `vertex_key_models(location)`; a new row ticks
  `AGENT_PLATFORM_STARTER_MODELS` (`starter_models` in the catalog,
  `ProviderSetup.shownAtFirst`). A row without a location reads back
  `global` (`default_location` in `normalize_provider_entry`):
  `us-central1` is the default of Vertex AI through Application Default
  Credentials only. `row_serves` leaves out a model Kazma knows a row's
  location does not serve (a retired one, a 3.x one in a region; one the
  list has no word on is offered, Google says). `get_visible_models` asks
  it, so the dropdowns, the first-model picks and the backup do; a chosen
  model left out stays chosen. The fallbacks that read the row's own
  list when nothing chosen is left (`_first_ready_provider`,
  `model_switch._first_model_for`, `models/options._offered`,
  `UniversalModelRegistry.get_models`) ask it too. `probe_model_for` (the
  check's model, and `get_client_by_provider`'s) takes the row's pinned
  model, then the active model when it is the row's -- both whatever the
  location serves, since chat sends them (review of 4aaef44d1: the check
  said "Connected" on another model while chat got a 404) -- then the
  first chosen one it serves, then `vertex_key_default_model(location)`.
  `model_options` keeps that active model in the pickers with
  `served: False`, worded `common.ui.model_not_served_here`, so no picker
  shows a blank default. Every picker reads that one list (or
  `/api/models/options`) and marks it with those words
  (`models.options.not_served_mark`, in its interface's language; its own
  EN/AR copy without the web UI): the web chat's pickers, Settings ->
  People (boxes, "their default", and a note when a person's default in
  use is not served: `/api/people` `models.in_use`), Settings -> X (its
  list's `unserved`), the Swarm page's worker selects (each option a
  `provider:model` reference the worker's provider is read from -- a bare
  name went to the first provider listing it -- and a served default), the
  terminal app's picker, `/model set` completion and `/model` list
  (`settings.model_registry.get_model_list_text`), `kazma completion
  --list-models` (served references only; the bash and zsh scripts read a
  reference's colon whole), the chat apps' `/model` lists, head line (the
  person's own default, `offered`'s; one no working provider offers says
  so, `common.ui.model_not_offered`) and Telegram's buttons
  (English, as the rest of that reply), each still picking the model alone
  (reviews of 73cb2effa, 2ebde9601, 3b2daaed2). References are compared
  by `model_refs.ref_key`. Gate: `tests/test_unserved_model_marks.py`
  finds every picker from source, per function -- browser functions
  reading a provider's own lists (raw lists, `/api/swarm/models`,
  `/api/setup/models`, a row's `models`; only the provider editors and
  setup guides, declared), browser functions showing an option without
  `served`, product functions calling `model_options` without `served`
  (declared pass-ons), and terminal, chat-app and command-line functions
  and the core functions they call, three deep -- with planted controls
  for each form and the old Swarm page, settings store, `/model` list and
  completion. Every function that reads a row's chosen,
  listed or discovered models (`get_selected_models`, `["models"]`,
  `get_discovered_models`, `_discovered_models`) asks `row_serves` or is
  declared with what it does instead: keeps or shows the list, finds a
  model's owner, judges the row's kind, or reads no provider row (the
  gate enumerates them, with a planted control). A 404 names the model and the
  location: at `global` it is `agent_model_unknown`; in one region the
  same model is tried once at `global` (`_vertex_model_at_global`) and the
  answer says what that found (`agent_model_location`: it answered there;
  `agent_model_nowhere`: 404 there too; `agent_model_unchecked`: no
  answer either way). The row's location and model are never switched by
  it (`tests/test_vertex_key_models.py`).
- **A row's own headers win, in any case spelling** (providers stage 2):
  the chat client sets the key (`apply_auth_headers`), then the row's
  headers (`add_row_headers`); only Google's API-key header drops
  `Authorization`. Discovery keeps the key over a row header of the same
  name, also in any spelling.
- **Seeding.** Only the presets an install had before are seeded as rows
  (`model_registry_store.SEEDED_PRESETS`). The new ones are offered by the
  dialog and the guide.
- **A row says which preset it was made from** (`preset`). `build_client`,
  discovery and the credentials rule read the preset, so a row named
  "Work Azure" speaks Azure.
- **A row keeps the dialog's other fields**
  (`model_registry_store.OPTIONAL_FIELDS`):
  - `kind` (`chat` or `speech`);
  - `url_as_typed`;
  - `secret_headers`, sent on every request (`LLMConfig.extra_headers`);
  - Azure's `api_version`;
  - Bedrock's `region` and `aws_*` keys (`provider_adapters._bedrock_kwargs`);
  - extra keys (`api_keys`, stage 4).

  Every secret among them is vaulted by its name: a field called `headers`
  would not have been, so it is `secret_headers`. The API masks them all
  (`_mask_provider_entry`), and a masked value posted back keeps the stored
  one (`provider_check.merge_typed_secrets`).
- **An address kept as typed** is one set every normalizer asks
  (`url_utils.is_as_typed`). The registry fills it from the rows, and a
  check adds the address it is checking.
- **One rule for whether a provider has what its sign-in needs**
  (`provider_check.credentials_problem`): a key, Bedrock's AWS keys or the
  AWS chain, a Vertex project, a Google Agent Platform key and project
  (the owner's `VERTEX_API_KEY` / `VERTEX_PROJECT_ID` may fill them in
  the owner's space; another space's work, or work bound
  to no space, reads nothing and is not refused for it), or nothing
  for this network. The check, the
  save, the toggle (`_can_be_called`), the backup (`failover_backup._usable`),
  the pickers and the background check all use it.
- **Speech is not chat** (`models/modality.row_is_speech`). A row whose
  address is a speech endpoint (`_is_speech_address`: a path with an `audio`
  part or ending at a speech endpoint, `SPEECH_PATH_ENDS`, or a speech-only
  host, `SPEECH_HOSTS`; it wins over `kind: chat`), whose `kind` is speech,
  or whose every model is a speech model, is kept out of model lookup, the
  fallback choice, the pickers and backups, and is listed under Speech
  services. `is_speech_model` also matches a vendor-prefixed id
  (`nvidia/parakeet-...`). Test sends a speech row no chat message (code
  `speech_provider`, health untouched) and the dialog's Save opens without
  it. Live's "Cohere Transcriptions" (`/v2/audio/transcriptions`, no models,
  no kind) passed the model rule as chat (2026-11-08). Gate:
  `tests/test_speech_address_and_deleted_presets.py` (the model-only rule as
  the control).
- **A deleted catalog provider stays deleted**
  (`model_registry_store.REMOVED_PRESETS_KEY`, a list of the deleted names).
  `list_providers` merges every missing seeded preset in and every start
  seeds them, so Delete did nothing for `zai`, `cohere` and the rest. Deleting
  a `SEEDED_PRESETS` row records it in the same `batch_set` as the list; the
  list and `seed_missing_presets` skip it; adding it again takes it off.
  Same gate (no record as the control).
- **The providers page stays short** (2026-11-08, the owner: "why the
  providers page is too long"; live's ran to ~2,000 lines). The default
  model, Model details (a model's price among its details since
  2026-12-05) and saved profiles are the Models
  sub-tab (`hubSubtab` `models`, deep link `?tab=models`), styled as the
  provider control plane (`.mc-*` in kazma.css, 21c): four counts, the
  default model's panel, and Model details as one table that scrolls under
  its own header and becomes labelled cards on a narrow panel. The table
  lists `shownModelDetails()`: In use is the default, models with calls in
  the last 30 days (`llm_ledger.used_models`, the route's `used`), the ones
  you changed and the one being edited; All models, a provider or words
  for the rest; a header sorts (`sortModelDetails`); unsaved edits are
  said and Save opens only then (`modelDetailsDirty`).
  A provider that is off and cannot be called (`callable`, from
  `provider_check.credentials_problem`) folds away (`providerFoldedAway`)
  unless it is the one open. Model details lists only the models a person
  can choose, each with its price or none (the Model prices card, gone since
  2026-12-05, offered the ledger's unpriced models and listed the 1 November
  audit's `fault-*` drill models until it was narrowed). A save sends only
  the changed rows' changed fields (`PUT /api/settings/model-details`), and
  the server merges them into what is stored inside one `atomic_update`
  (`model_details.apply_row_changes`): another tab's save, a restore since
  the page loaded and an entry no row shows are never undone by it. What a
  row shows is what its save changes: the fields it inherited from the bare
  model name move under `provider:model`, each other row that inherited them
  keeping them as its own, so an inherited price can be cleared; a price is
  one unit. More than 500 models is refused only when a save adds one. Gates: `tests/test_providers_page_short.py`, the browser case in
  `tests/e2e/test_provider_settings_browser.py`.
- **Voice is one setting, `voice.*`.** `gateway.voice.*` is moved by
  `config_store._MOVED_KEYS`. `reconcile_from_yaml` now moves keys BEFORE it
  seeds: kazma.yaml's `voice.enabled: false` would otherwise win over an
  owner's stored `gateway.voice.enabled: true`.

Gates: `tests/test_provider_catalog.py`, with the old behaviours as
controls.

**Stage 3: per-model details and model choice.**
- **References** (`kazma_core/model_refs.py`): `provider:model`. The part
  before the first `:` is a provider only when a row has that name, so
  Ollama's `llama3:8b` stays bare. The registry's `find_provider_for_model`,
  `get_client`, `get_model` and `set_active_model` take one. A bare name
  that two providers list goes to the provider in use.
- **Details** (`kazma_core/model_details.py`), the first that says wins:
  1. the owner's (`models.details`, validated whole; its price is one fact,
     input and output together, never mixed with another source's cached
     price: `ModelDetails.fill`);
  2. what the provider's model list stated: OpenRouter, Groq, Mistral, vLLM
     and Gemini fields, `from_listing`, kept by discovery in
     `registry.model_details.<name>` (runtime);
  3. `CATALOG`: vision, tools and the vendor's own list price, on its own
     API only, dated `CATALOG_AS_OF`.

  The catalog holds no window or output limit: the owner's 2026-10-18 rule
  (§29D). The details are used for:
  - the context window, capped at a known size (`token_counter`);
  - the request's output limit;
  - vision, which a known value decides before the name rules;
  - the price, after the owner's price and before unknown.
- **One list for every picker** (`kazma_core/models/options.py`,
  `GET /api/models/options`): every model a provider that can answer a chat
  offers, by reference, with its details and the default.
  - The web chat's picker sets that chat's model: localStorage
    `kazma.chatModel.<session>`, else the chat's `run_model`, which is now a
    client row field, else the default. It never changes the install's model.
  - The sidebar and Settings → Model details set the default
    (`PUT /api/settings/active_model`).
  - The terminal app's picker lists references (it merged duplicates).
- **The chat apps' `/model` is the chat's**
  (`kazma_core/chat_model_choice.py`: `chat.models`, runtime, at most 2,000
  chats).
  - `/model <n|ref|name>` sets the chat's model, and `/model reset` clears
    it. Any allowed user may do either.
  - `/model default ...` changes the install's default. It is admin-only:
    `slash_commands.changes_global_config` lists it, and `/_models_select`
    is no longer listed.
  - The gateway pins the chat's model around `run_agent_turn`.
  - Telegram's buttons carry references; elsewhere the list shows every
    model, numbered (it showed five per provider).

Gates: `tests/test_model_refs_and_details.py`.

**Stage 4: several keys, checked in the background.**
- **Extra keys** (`kazma_core/provider_keys.py`): a row's `api_keys` are
  tried after its own key. `current_key` gives the first key not resting;
  `key_failure` reads why a call failed (refused 401/403, no credit 402 or a
  "no balance" answer, or out of requests after the client's waits).
  `next_key` rests the failed key (`REST_SECONDS`) and returns the next. The
  state is `registry.key_state.<name>` (runtime) and names keys by
  fingerprint only.
- **The switch happens inside the call.** `LLMProvider._with_key_switches`
  wraps `chat`, and `chat_stream` switches before any text has streamed;
  Anthropic's `chat` does the same. The registry's `switch_provider_key`
  drops the cached client and raises `llm.key_switched.<name>`.
- **The background check** (`kazma_core/provider_health.py`, maintenance
  entry "provider health") runs hourly. It lists each callable chat
  provider's models: no tokens, results in `registry.provider_check.<name>`.
  - Unreachable twice in a row: `health: down`, and when it is the provider
    in use, one `llm.provider_unreachable.<name>`.
  - An answer again: Not tested (`unknown`), and for the provider in use one
    recovery note.
  - A refused key rests when the provider has another.

Gates: `tests/test_provider_keys.py`, and in a browser (by the sidebar)
`tests/e2e/test_provider_settings_browser.py`. The browser test found that
the setup wall stayed up over a network server in use: readiness now
counts the active provider's address (`setup_api.compute_setup_status`).


**Stage 5: the guided setup** (2026-11-25; the owner: "the add provider tab
is so basic ... if I clicked outside the card the card gone").
- **The data is `kazma_core/provider_endpoints.py`**: groups, each provider's
  endpoints (the first is the preset's own address), the fields an address or
  a row is made of (anchored, linear patterns: a typed value cannot name
  another host), key pages, key shapes. `providers.catalog()` serves it;
  `GET /api/providers/setup` the rest. A new provider takes its group and
  endpoints there, and its words `settings.setup.endpoint_<id>` /
  `field_<id>` in `i18n/catalog/provider_setup.py`.
- **The rules are `kazma_core/provider_setup.py`**: `endpoint_address`,
  `field_problems` (asked by the check and the save; a value a row already
  has is never judged), `rows_at` (one row per provider and
  address), `add_key` and `tidy`. Both writers go through
  `ModelRegistry.update_provider_rows` (one `atomic_update` of the rows as
  stored). A merge keeps every key as an extra key, records the merged names
  as the kept row's `aliases` (`get_provider`, `split_model_ref` and X's exact
  lookup answer them) and is refused whole when a row, or a key in it, changed
  meanwhile (with the vault on a new key leaves the stored row as it was, so
  the keys are read again inside the update); a row a person's list names, a
  member may hold a key for (Spaces on), that is on and lives on a key of the
  environment (`env_key`; an off row sends nothing, so it lives on none), or
  with a key that does not open, its own headers
  or sign-in, stays with the reason. The owner's prices are copied before the
  rows are written and dropped from the old name after. A row that is off and
  holds a key is not ticked, and the confirm says whose key is used first. A
  row that is off with no key (`unused`) is ticked to go, the dialog says what
  removing it does, and says when nothing is ticked or left to tidy: nothing
  ticked opened the owner's three Qwen rows as a list whose Tidy could not be
  pressed (2026-12-04; `tests/js/test_provider_setup_logic.js`, the browser
  file's `test_the_owners_unused_qwen_rows_are_tidied`).
- **A secret goes to the address it was saved with, and a typed key to the
  provider it was typed for** (the review, 2026-11-26): a save that moves a
  row and names no key, extra keys, headers or AWS fields drops them
  (`ModelRegistry.upsert_provider`, every writer), the page's save of one with
  the key left empty is refused as a masked one is, and a save is checked
  against the row it writes, by its exact name (`ModelRegistry.provider_row`,
  never `get_provider`'s fuzzy match: a new `router` is not `openrouter`; the
  review of d3ae5b2c8, N1, N3); `add_key` refuses a key with a line break or
  another control character; a setup never writes over a set-up row
  (`create`, 409 `name_taken`), `add_key` checks the row is still at the
  address it was offered for, and the page carries a key to another provider
  only from the search box or the "looks like a key from" button and clears
  key and headers when the host changes. A refused body is not answered back
  (`no_echo_route.NoEchoRoute`).
- **The page** (`settings_provider_setup.js`,
  `components/provider_setup.html`): a key is matched to a provider in the
  page; nothing is sent to a provider before **Find the models**, and the one
  test message only when it is pressed (a model still thinking at the test's
  limit works, and the page says so); Tab stays in the dialog; a late answer about an earlier key is
  dropped; the resumable draft (`localStorage`) holds only `DRAFT_FIELDS`,
  never a key, a secret, a header, an address that can hold one, or a value
  of a key's shape put in another box.
- **A dialog typed into asks before a click outside or Escape closes it**
  (`modules/dialog_guard.js`, `KazmaDialogGuard`): every overlay a click
  outside closes carries the guard or is declared in
  `tests/test_dialogs_keep_typed_input.py` with its reason.
- **An origin is read from `request.base_url`, never `request.url`**
  (`csrf.py`, `same_origin.py`): the whole URL holds the decoded path, and a
  space in it (a provider named "Qwen 1") made every browser write to that
  provider's routes a cross-origin one. Gate: `tests/test_csrf.py`.

Gates: `tests/test_provider_setup.py`, `tests/test_provider_setup_review.py`, `tests/js/test_provider_setup_logic.js`,
and in a browser (by the sidebar, EN/AR)
`tests/e2e/test_provider_setup_browser.py`.
